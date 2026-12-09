from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from psycopg import sql
from psycopg.errors import CheckViolation

from app.database.postgres import PostgresDatabase
from app.modules.dispatch.service import (
    CuttingDispatchError,
    DispatchConflictError,
    DuplicateDispatchError,
)
from app.services.file_source import FileSourceError
from app.modules.dispatch.magic_box import MagicBoxError
from tests.dispatch_fixtures import RecordingMagicClient
from tests.dispatch_fixtures import push_service as _push_service


def test_execution_and_cancellation_share_one_atomic_claim(state_database, tmp_path):
    client = RecordingMagicClient(fail_assign=True)
    service, dispatches, admin = _push_service(state_database, tmp_path, client)
    draft = service.create_dispatch(document_id=service.pdm.files[0]["document_id"],
        machine_ip="10.1.133.197", material=None, thickness=None, quantity=1, user=admin)
    with pytest.raises(MagicBoxError):
        service.execute_dispatch(draft["dispatch_id"], user=admin)
    client.fail_assign = False
    barrier = Barrier(2)
    client.sync_time = lambda: barrier.wait(timeout=5)
    cancellations = []
    client.cancel_assignment = lambda **kwargs: cancellations.append(kwargs)

    def operate(cancel):
        try:
            result = (service.cancel_dispatch(draft["dispatch_id"]) if cancel else
                service.execute_dispatch(draft["dispatch_id"], user=admin))
            return result["status"]
        except DispatchConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(operate, [False, True]))
    assert results.count("conflict") == 1
    assert len(client.assignments) - 1 + len(cancellations) == 1
    assert len(client.uploads) == 1


@pytest.mark.parametrize("operation", ["assign", "cancel"])
def test_lost_remote_response_disables_retry_and_replacement(state_database, tmp_path, operation):
    client = RecordingMagicClient()
    service, dispatches, admin = _push_service(state_database, tmp_path, client)
    arguments = dict(document_id=service.pdm.files[0]["document_id"],
        machine_ip="10.1.133.197", material=None, thickness=None, quantity=1, user=admin)
    draft = service.create_dispatch(**arguments)
    if operation == "cancel":
        service.execute_dispatch(draft["dispatch_id"], user=admin)

    def lost(**_kwargs):
        raise MagicBoxError("响应丢失", outcome_unknown=True)

    setattr(client, "assign_task" if operation == "assign" else "cancel_assignment", lost)
    with pytest.raises(MagicBoxError):
        if operation == "cancel":
            service.cancel_dispatch(draft["dispatch_id"])
        else:
            service.execute_dispatch(draft["dispatch_id"], user=admin)
    assert dispatches.get(draft["dispatch_id"])["stage"] == operation + "_unknown"
    with pytest.raises(DispatchConflictError):
        service.execute_dispatch(draft["dispatch_id"], user=admin)
    with pytest.raises(DuplicateDispatchError):
        service.create_dispatch(**arguments)


def test_rejected_cancellation_preserves_original_state_and_can_retry(state_database, tmp_path):
    client = RecordingMagicClient()
    service, dispatches, admin = _push_service(state_database, tmp_path, client)
    draft = service.create_dispatch(document_id=service.pdm.files[0]["document_id"],
        machine_ip="10.1.133.197", material=None, thickness=None, quantity=1, user=admin)
    service.execute_dispatch(draft["dispatch_id"], user=admin)

    def reject(**_kwargs):
        raise MagicBoxError("明确拒绝取消")

    client.cancel_assignment = reject
    with pytest.raises(MagicBoxError):
        service.cancel_dispatch(draft["dispatch_id"])
    current = dispatches.get(draft["dispatch_id"])
    assert (current["status"], current["stage"]) == ("sent", "complete")
    client.cancel_assignment = lambda **_: None
    assert service.cancel_dispatch(draft["dispatch_id"])["status"] == "cancelled"


def test_concurrent_file_preparation_failure_has_one_executor(state_database, tmp_path):
    service, dispatches, admin = _push_service(state_database, tmp_path, RecordingMagicClient())
    draft = service.create_dispatch(document_id=service.pdm.files[0]["document_id"],
        machine_ip="10.1.133.197", material=None, thickness=None, quantity=1, user=admin)
    started = Event()
    competing_claim_rejected = Event()
    calls = []

    def fail(relative_path, target):
        calls.append(True)
        started.set()
        assert competing_claim_rejected.wait(timeout=5)
        raise FileSourceError("文件来源不可用")

    service.downloads.source.download = fail

    def execute():
        try:
            service.execute_dispatch(draft["dispatch_id"], user=admin)
        except DispatchConflictError:
            competing_claim_rejected.set()
            return "conflict"
        except CuttingDispatchError:
            return "failed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(execute)
        assert started.wait(timeout=5)
        second = pool.submit(execute)
        results = [first.result(timeout=10), second.result(timeout=10)]
    assert sorted(results) == ["conflict", "failed"]
    assert len(calls) == 1
    assert dispatches.get(draft["dispatch_id"])["attempt_count"] == 1


@pytest.mark.parametrize("failed_stage,recovered_stage", [
    ("uploaded", "upload_unknown"), ("complete", "assign_unknown"),
])
def test_remote_success_with_local_commit_failure_cannot_be_repeated(postgres_state, tmp_path, failed_stage, recovered_stage):
    client = RecordingMagicClient()
    database, _, migrator = postgres_state
    service, dispatches, admin = _push_service(database, tmp_path, client)
    arguments = dict(document_id=service.pdm.files[0]["document_id"],
        machine_ip="10.1.133.197", material=None, thickness=None, quantity=1, user=admin)
    draft = service.create_dispatch(**arguments)
    with PostgresDatabase(migrator) as schema, schema.connect() as connection:
        connection.execute(sql.SQL(
            "ALTER TABLE cutting_dispatches ADD CONSTRAINT test_persistence_failure CHECK (stage <> {})"
        ).format(sql.Literal(failed_stage)))
    with pytest.raises(CheckViolation, match="test_persistence_failure"):
        service.execute_dispatch(draft["dispatch_id"], user=admin)
    assert len(client.uploads) == 1
    assert len(client.assignments) == (1 if failed_stage == "complete" else 0)
    with pytest.raises(DuplicateDispatchError):
        service.create_dispatch(**arguments)
    with pytest.raises(DispatchConflictError):
        service.execute_dispatch(draft["dispatch_id"], user=admin)
    dispatches.recover_interrupted(service._now())
    assert dispatches.get(draft["dispatch_id"])["stage"] == recovered_stage
    with pytest.raises(DuplicateDispatchError):
        service.create_dispatch(**arguments)
    with pytest.raises(DispatchConflictError):
        service.execute_dispatch(draft["dispatch_id"], user=admin)
    assert len(client.uploads) == 1

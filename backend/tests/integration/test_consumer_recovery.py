import pytest

from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.database.postgres import ExecutionLeaseLost
from app.runtime.application import build_runtime
from app.worker import WorkerProcess
from tests.site import Site


def test_lost_consumer_cannot_commit_after_another_consumer_recovers_task(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    old = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert old and queue.acquire(CONSUMER_LEASE, ttl=30) is None
    queue.request_refresh("Cutter01", "2026-09", source_fingerprint="source-a")
    interrupted = queue.claim_task(old, analysis=False)
    queue.release(CONSUMER_LEASE, old)

    current = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert current
    queue.recover_tasks(current)
    queue.admit_deferred()
    retry = queue.claim_task(current, analysis=False)
    assert retry["task_id"] == interrupted["task_id"]
    with pytest.raises(ExecutionLeaseLost):
        queue.finish_task(interrupted, old)
    assert queue.finish_task(interrupted, current) is None
    assert queue.task_counts() == {"running": 1}
    queue.finish_task(retry, current)
    assert queue.task_counts() == {"completed": 1}


def test_changed_source_needs_its_own_refresh_but_same_line_runs_serially(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert owner
    assert queue.request_refresh("Cutter01", "2026-09", source_fingerprint="first")
    first = queue.claim_task(owner, analysis=False)
    assert not queue.request_refresh("Cutter01", "2026-09", source_fingerprint="first")
    assert queue.request_refresh("Cutter01", "2026-09", source_fingerprint="replacement")
    assert queue.claim_task(owner, analysis=False) is None
    queue.finish_task(first, owner)
    second = queue.claim_task(owner, analysis=False)
    assert second["payload"]["source_fingerprint"] == "replacement"
    queue.finish_task(second, owner, error="SOURCE_UNVERIFIED")
    assert queue.task_counts() == {"completed": 1, "blocked": 1}


def test_capacity_defers_work_without_losing_or_duplicating_it(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert owner
    for device in ("Cutter01", "Cutter02"):
        queue.enqueue("leadership_refresh", device, {"date": "2026-10"}, key=device, capacity=1)
    queue.admit_deferred(capacity=1)
    assert queue.task_counts() == {"pending": 1, "deferred": 1}
    first = queue.claim_task(owner, analysis=False)
    queue.finish_task(first, owner)
    queue.admit_deferred(capacity=1)
    second = queue.claim_task(owner, analysis=False)
    assert [first["device_id"], second["device_id"]] == ["Cutter01", "Cutter02"]
    queue.finish_task(second, owner)
    assert queue.task_counts() == {"completed": 2}


def test_claimed_task_returns_to_queue_if_configuration_closes_before_execution(site: Site) -> None:
    runtime = build_runtime(site.deployment, role="worker")
    worker = WorkerProcess(runtime)
    with runtime.configuration_runtime.operation():
        try:
            owner = worker.acquire()
            worker.repository.request_refresh("Cutter01", "2026-09", source_fingerprint="source-a")
            task = worker.repository.claim_task(owner, analysis=False)
            runtime.close()
            worker._execute(task)
        finally:
            worker.stop()
            runtime.close()
    assert CoordinationRepository(site.db).task_counts() == {"deferred": 1}

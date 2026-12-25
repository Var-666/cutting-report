from datetime import datetime
from unittest.mock import Mock

from app.modules.dispatch.processing_status import query_processing_status

import pytest
from fastapi.testclient import TestClient

from app.database.business_configuration import BusinessConfigurationRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.main import create_app
from app.modules.dispatch.repository import (
    DispatchChange, DispatchDownload, DispatchGuard, DispatchRepository, DispatchUpload, dispatch_retry_safe,
)
from app.modules.dispatch.service import CuttingDispatchService, DispatchConflictError
from tests.site import Site

SENT = "2026-10-08T23:59:00+08:00"
FINISHED = "2026-10-09T00:01:00+08:00"
ORDER = dict(
    document_id="plate",
    version_id="v2",
    document_no="A.GEN",
    project_id="P1",
    relative_path="P1/A.GEN",
    quantity=12,
    machine_ip="192.0.2.10",
    source_mode="sqlserver",
    status="pushing",
    stage="uploading",
)


def test_dispatch_rejects_stale_claims_and_preserves_download_and_upload_metadata(site: Site) -> None:
    orders = DispatchRepository(site.db)
    order = orders.create({**ORDER, "status": "downloading", "stage": "downloading"},
                          user=site.account("operator", "admin"), now=SENT)
    key = order["dispatch_id"]
    ready = orders.transition(
        key, DispatchGuard(("downloading",)),
        DispatchChange(status="downloaded", stage="file_ready", download=DispatchDownload("local", 123, "a" * 64)),
        now=SENT,
    )
    assert ready is not None
    attempt = ready["attempt_count"]
    upload = DispatchChange(status="pushing", stage="uploading", increment_attempt=True,
                            upload=DispatchUpload("ship", "block", "ship-block.GEN"))
    for stage, count in (("downloading", attempt), ("file_ready", attempt + 1)):
        guard = DispatchGuard(("downloaded",), stage, count)
        assert orders.transition(key, guard, upload, now=SENT) is None
    guard = DispatchGuard(("downloaded",), "file_ready", attempt, claim_exclusive=True)
    claimed = orders.transition(key, guard, upload, now=SENT)
    assert claimed is not None and claimed["attempt_count"] == attempt + 1
    assert (claimed["download_id"], claimed["file_size"], claimed["file_sha256"]) == ("local", 123, "a" * 64)
    assert (claimed["ship_no"], claimed["segment_name"], claimed["uploaded_file_name"]) == ("ship", "block", "ship-block.GEN")
    assert orders.transition(key, guard, upload, now=SENT) is None


@pytest.mark.parametrize(
    "stage,remote,expected,safe",
    [
        pytest.param("uploading", None, "upload_unknown", False, id="upload-may-have-succeeded"),
        pytest.param("uploaded", "123", "assign_failed", True, id="only-assignment-remains"),
        pytest.param("assigning", "123", "assign_unknown", False, id="assignment-may-have-succeeded"),
    ],
)
def test_restart_never_creates_a_second_upload_for_unresolved_order(
    site: Site,
    stage: str,
    remote: str | None,
    expected: str,
    safe: bool,
) -> None:
    operator = site.account("operator", "admin")
    orders = DispatchRepository(site.db)
    order = orders.create({**ORDER, "status": "downloaded"}, user=operator, now=SENT)
    orders.transition(
        order["dispatch_id"],
        DispatchGuard(statuses=("downloaded",)),
        DispatchChange(status="pushing", stage=stage, remote_task_id=remote),
        now=SENT,
    )
    orders.recover_interrupted(FINISHED)
    existing, created = orders.create_unless_active(ORDER, user=operator, now=FINISHED)
    assert not created and existing["dispatch_id"] == order["dispatch_id"]
    assert (existing["stage"], existing["remote_task_id"]) == (expected, remote)
    assert dispatch_retry_safe(existing) is safe
    _, created = orders.create_unless_active(
        {**ORDER, "machine_ip": "192.0.2.11"}, user=operator, now=FINISHED
    )
    assert created


def test_first_real_completion_survives_duplicate_callback_and_counts_once_on_finish_day(
    site: Site,
) -> None:
    operator = site.account("operator", "admin")
    orders = DispatchRepository(site.db)
    order = orders.create(ORDER, user=operator, now=SENT)

    def complete(when: str, machine: str) -> bool:
        return orders.record_completion(
            task_identifier=order["task_identifier"], finished_at=when, finish_by=machine, received_at=when
        )

    assert not complete(SENT, "192.0.2.10")
    orders.transition(
        order["dispatch_id"],
        DispatchGuard(statuses=("pushing",)),
        DispatchChange(status="sent", remote_task_id="123", stage="sent"),
        now=SENT,
    )
    for invalid in ("2026-10-05T23:59:00+08:00", "2026-10-20T00:00:00+08:00"):
        assert not orders.record_completion(task_identifier=order["task_identifier"], finished_at=invalid,
                                            finish_by="192.0.2.10", received_at=FINISHED)
    assert orders.get(order["dispatch_id"])["processing_finished_at"] is None
    assert complete(FINISHED, "192.0.2.11")
    assert complete("2026-10-10T08:30:00+08:00", "192.0.2.12")
    saved = orders.get(order["dispatch_id"])
    assert saved["processing_finish_by"] == "192.0.2.11"
    sent, completed, _ = orders.daily_dispatch_counts(
        sent_start="2026-10-08T00:00:00+08:00",
        sent_end="2026-10-11T00:00:00+08:00",
        timezone="Asia/Shanghai",
        machine_ip="192.0.2.10",
    )
    assert sent == {"2026-10-08": 1}
    assert completed == {"2026-10-09": 1}

    with TestClient(create_app(site.deployment)) as client:
        url = "/api/v1/integrations/pdm/processing-status"
        result = client.post(url, json={"file_names": ["unknown.gen", "a.gen", "A.GEN"]})
        result.raise_for_status()
        assert result.json()["data"] == [
            {"file_name": "unknown.gen", "status": 0},
            {"file_name": "a.gen", "status": 3},
            {"file_name": "A.GEN", "status": 3},
        ]
        assert client.post(url, json={"file_names": ["P1/A.GEN"]}).status_code == 422


def test_only_allowed_peer_can_report_completion_and_malformed_callbacks_leave_order_open(
    site: Site,
) -> None:
    url = "/api/v1/magic-box/callbacks/task-finished"
    allowed = "192.0.2.12"
    orders = DispatchRepository(site.db)
    order = orders.create(ORDER, user=site.account("operator", "admin"), now=SENT)
    key = order["dispatch_id"]
    orders.transition(
        key,
        DispatchGuard(statuses=("pushing",)),
        DispatchChange(status="sent", remote_task_id="42"),
        now=SENT,
    )
    payload = dict(
        taskIdentifier=order["task_identifier"],
        FinishBy="实际机床(192.0.2.11)",
        finishTime="2026-10-09 00:01:00",
        taskName="A.GEN",
        material="A0",
        thickness=12,
    )
    with TestClient(create_app(site.deployment), client=(allowed, 50000)) as client:
        assert client.post(url, json=payload).status_code == 404
    BusinessConfigurationRepository(site.db, deployment=site.deployment).update(
        {"magic_box_callback_enabled": True, "magic_box_callback_allowed_ips": [allowed]},
        updated_by="admin",
    )
    with TestClient(create_app(site.deployment), client=("192.0.2.99", 50000)) as client:
        assert client.post(url, json=payload, headers={"X-Forwarded-For": allowed}).status_code == 403
    with TestClient(create_app(site.deployment), client=(allowed, 50000)) as client:
        assert client.post(url, json={**payload, "finishTime": "bad"}).status_code == 422
        assert client.post(url, json={**payload, "taskIdentifier": "unrelated"}).status_code == 200
        assert orders.get(key)["processing_finished_at"] is None
        response = client.post(url, json=payload)
        assert response.status_code == 200 and response.json() == {"status": 0, "msg": "OK"}
        assert orders.get(key)["processing_finished_at"] == FINISHED


@pytest.mark.parametrize("stored,requested,filename,allowed", [
    (None, "", "ship_V2_A.GEN", True),
    (None, "404P", "ship_V2_A.GEN", False),
    ("404P", "", "ship_404P_V2_A.GEN", False),
    ("404P", "405P", "ship_404P_V2_A.GEN", False),
    ("404P", "404P", "ship_404P_V2_A.GEN", True),
    ("404P", None, "ship_404P_V2_A.GEN", True),
    # A historical upload name need not follow today's naming convention.
    (None, "", "ship_404P_V2_A.GEN", True),
])
def test_reassign_checks_uploaded_segment_without_reupload(site: Site, stored, requested, filename, allowed):
    operator = site.account("operator", "admin")
    orders = DispatchRepository(site.db)
    key = orders.create({**ORDER, "catalog_revision": 1}, user=operator, now=SENT)["dispatch_id"]
    orders.transition(key, DispatchGuard(("pushing",)), DispatchChange(
        status="pushing", stage="uploaded", remote_task_id="123",
        upload=DispatchUpload("ship", stored, filename),
    ), now=SENT)
    orders.recover_interrupted(FINISHED)
    config, client = Mock(), Mock()
    config.get.return_value.machine_ips = [ORDER["machine_ip"]]
    pdm = PostgresPdmCatalogRepository(site.settings, site.db)
    pdm.publish("shift", 1, "a" * 64, [dict(project_id="P1", project_name="船体", ship_no="ship")],
                [dict(project_id="P1", catalog_id="D1", title="加工")],
                [dict(document_id="plate", document_no="A.GEN", project_id="P1", catalog_id="D1",
                      version_id="v2", file_path="P1/A.GEN")])
    service = CuttingDispatchService(site.settings, pdm, orders, Mock(),
                                     magic_config=config, magic_client_factory=lambda _: client)
    if allowed:
        result = service.execute_dispatch(key, user=operator, segment_name=requested)
        assert result["status"] == "sent" and result["uploaded_file_name"] == filename
        client.assign_task.assert_called_once_with(task_identifier=result["task_identifier"], machine_ip=ORDER["machine_ip"])
    else:
        with pytest.raises(DispatchConflictError):
            service.execute_dispatch(key, user=operator, segment_name=requested)
        client.assign_task.assert_not_called()
        assert orders.get(key)["stage"] == "assign_failed"
    client.upload_task.assert_not_called()


@pytest.mark.parametrize("field", ["StartTime", "EndTime"])
def test_future_machine_history_cannot_prove_processing(site: Site, field):
    orders = DispatchRepository(site.db)
    order = orders.create(ORDER, user=site.account("operator", "admin"), now=SENT)
    orders.transition(order["dispatch_id"], DispatchGuard(statuses=("pushing",)),
                      DispatchChange(status="sent", remote_task_id="123", stage="sent"), now=SENT)
    record = dict(FileName="A.GEN", StartTime=SENT, EndTime=FINISHED)
    client = Mock()
    client.machine_history.return_value = [{**record, field: "2026-10-17T00:01:00+08:00"}]
    def query():
        return query_processing_status(["A.GEN"], dispatches=orders, magic_config=Mock(),
                                       client_factory=lambda _: client, now=datetime.fromisoformat(FINISHED), timeout=5)[0]
    result = query()
    assert result.status is None and result.error == "HISTORY_INCOMPLETE"
    client.machine_history.return_value = [record]
    assert query().status == 3

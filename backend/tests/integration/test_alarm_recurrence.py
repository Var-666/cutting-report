from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from queue import Queue
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from app.database.retention import RetentionRepository
from app.modules.alarms.leases import AlarmLeaseLostError
from app.modules.alarms.repository import AlarmRepository
from app.main import create_app
from tests.site import PASSWORD, SHANGHAI, Site


def test_center_shows_the_same_monitor_state_as_the_device(site: Site) -> None:
    site.account("manager", "admin")
    with TestClient(create_app(site.deployment)) as client:
        client.post("/api/v1/auth/login", json={"username": "manager", "password": PASSWORD}).raise_for_status()
        center = client.get("/api/v1/alarm-center")
        center.raise_for_status()
        status = client.get("/api/v1/alarms/status?device_id=Cutter01")
        status.raise_for_status()
        monitor = next(m for m in center.json()["data"]["monitors"] if m["device_id"] == "Cutter01")
        assert monitor["status"] == status.json()["data"]
        assert monitor["status"]["worker_running"] is False


@pytest.mark.parametrize(
    "seconds,same_incident",
    [
        pytest.param(600, True, id="within-ten-minutes"),
        pytest.param(601, False, id="after-ten-minutes"),
    ],
)
def test_recurrence_window_starts_at_resolution(site: Site, seconds: int, same_incident: bool) -> None:
    alarms = AlarmRepository(site.db, source_name="line-1", machine_no="Cutter01")
    alarms.initialize()
    resolved = datetime(2026, 10, 8, 8, 30, tzinfo=SHANGHAI)
    event = dict(machine_no="Cutter01", alarm_code="P12", alarm_class="压力", alarm_desc="低气压")
    closed = dict(
        event,
        alarm_info_id=1,
        start_time=(resolved - timedelta(hours=1)).isoformat(),
        remove_time=resolved.isoformat(),
    )
    alarms.ingest([closed], now=resolved, cursor=1, debounce_minutes=10)
    (initial,) = alarms.list_incidents("closed")
    repeat = resolved + timedelta(seconds=seconds)
    reopened = dict(event, alarm_info_id=2, start_time=repeat.isoformat())
    alarms.ingest([reopened], now=repeat, cursor=2, debounce_minutes=10)
    (active,) = alarms.list_incidents("open")
    assert (active["incident_id"] == initial["incident_id"]) is same_incident
    assert len(alarms.list_incidents(None)) == (1 if same_incident else 2)


STAMP = "2026-11-01T08:00:00+08:00"
NOW = datetime.fromisoformat(STAMP)


def record(machine="Cutter01"):
    return dict(
        alarm_info_id=1,
        machine_no=machine,
        alarm_type="PLC",
        alarm_code="A01",
        alarm_class="fault",
        alarm_desc="故障",
        start_time=STAMP,
        remove_time=None,
    )


def test_report_lifecycle_stays_with_its_original_source(site: Site) -> None:

    original, switched = (
        AlarmRepository(site.db, machine_no="Cutter01", source_name=source) for source in ("old", "new")
    )
    for repo in (original, switched):
        repo.initialize()
        repo.ingest([record()], cursor=1, now=NOW, debounce_minutes=10)
    (event,) = original.reports.list_unreported_incidents()
    reservation = dict(machine_no="Cutter01", incident_ids=[event["incident_id"]], now=STAMP)
    with pytest.raises(ValueError):
        switched.reports.reserve_report(proposed_report_id="wrong", emission_key="wrong", **reservation)
    original.reports.reserve_report(proposed_report_id="one", emission_key="one", **reservation)
    assert switched.try_acquire_lease("new-owner", NOW)
    assert switched.reports.recover_interrupted_reports("new-owner", NOW) == 0
    assert switched.reports.get_report("one") is None
    assert original.reports.list_unreported_incidents() == []
    with pytest.raises(AlarmLeaseLostError):
        switched.reports.fail_report("one", "offline")
    artifact = dict(
        analysis={},
        html_relative_path="one.html",
        pdf_relative_path="one.pdf",
        pdf_filename="one.pdf",
        file_size=1,
        sha256="hash",
        model_status="model",
        completed_at=STAMP,
    )
    with pytest.raises(AlarmLeaseLostError):
        switched.reports.complete_report("one", **artifact)
    original.reports.complete_report("one", **artifact)
    assert switched.reports.list_reports() == []
    retention = RetentionRepository(site.db)
    assert (
        retention.delete_alarm_report("one", machine_no="Cutter01", source_name="new", queued_at=STAMP)
        is None
    )
    assert original.reports.get_report("one")["status"] == "completed"
    assert retention.delete_alarm_report(
        "one", machine_no="Cutter01", source_name="old", queued_at=STAMP
    ) == [
        "one.html",
        "one.pdf",
    ]


def test_cleanup_preserves_concurrently_reopened_incident(site: Site) -> None:
    scope = dict(source_name="line-1", machine_no="Cutter01")
    alarms = AlarmRepository(site.db, **scope)
    alarms.initialize()
    closed = dict(record(), start_time=(NOW - timedelta(days=32)).isoformat(), remove_time=STAMP)
    alarms.ingest([closed], now=NOW, cursor=1, debounce_minutes=10)
    (initial,) = alarms.list_incidents("closed")
    pids = Queue()

    def cleanup():
        with site.db.connect() as conn:
            pids.put(conn.info.backend_pid)
            return RetentionRepository(site.db, connection=conn).cleanup_expired_records(
                report_cutoff=None, alarm_cutoff=(NOW - timedelta(days=30)).isoformat(), analysis_cutoff=None,
                dispatch_cutoff=None, audit_cutoff=None, queued_at=STAMP, batch_size=10,
            )

    with ThreadPoolExecutor(1) as pool:
        with site.db.connect() as writer:
            repeat = NOW + timedelta(seconds=30)
            AlarmRepository(site.db, connection=writer, **scope).ingest(
                [dict(record(), alarm_info_id=2, start_time=repeat.isoformat())],
                now=repeat, cursor=2, debounce_minutes=10,
            )
            result = pool.submit(cleanup)
            pid = pids.get(timeout=5)
            deadline = monotonic() + 5
            while not result.done():
                if writer.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s)) AS blocked", (pid,)).fetchone()["blocked"]:
                    break
                assert monotonic() < deadline
                sleep(0.01)
        assert result.result()["alarm_incidents"] == 0
    (active,) = alarms.list_incidents("open")
    assert active["incident_id"] == initial["incident_id"]

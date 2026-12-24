from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.database.postgres import ExecutionLeaseLost, execution_scope
from app.main import create_app
from app.models.database_sources import DatabaseSourceConfig
from app.modules.reports.analysis.execution import AnalysisUnavailableError
from app.modules.reports.periods import recent_twelve_month_start
from app.runtime.application import build_runtime
from app.modules.reports.snapshot_repository import (
    ReportKey,
    ReportSnapshot,
    ReportSnapshotRepository,
    fingerprint,
)
from app.modules.reports.snapshots import ReportSnapshotService, SnapshotRefreshBusy
from app.worker import WorkerProcess
from tests.site import PASSWORD, Site, isolated_site
from tests.welding_source import welding_source


def key(**changes):
    return replace(
        ReportKey("welding", "statistics", "2026-10-01", "2026-10-27", {"device_no": 0}, "source"),
        **changes,
    )


def record(**changes):
    now = datetime.now(timezone.utc)
    payload = {"count": 3}
    return replace(
        ReportSnapshot(key(), payload, fingerprint(payload), now, now, now + timedelta(seconds=300)),
        **changes,
    )


# A valid empty summary reaches model execution, which is disabled on this site.
@pytest.mark.parametrize(("payload", "error"), [({}, KeyError), ({"rows": []}, AnalysisUnavailableError)])
def test_equipment_analysis_distinguishes_missing_monthly_summary_from_empty_rows(
    site: Site, payload: dict, error: type[Exception],
) -> None:
    selected = date(2026, 10, 27)
    query = {"start": recent_twelve_month_start(selected).isoformat(), "end": selected.isoformat()}
    with closing(build_runtime(site.deployment, role="worker")) as runtime, runtime.configuration_runtime.operation():
        device = runtime.database_runtime.current_context.lines["Cutter01"].cutting()
        monthly = ReportKey(
            "Cutter01", "energy:monthly-range", query["start"], query["end"],
            {"payload": query}, device.report_provider.source_identity(), schema_version=2,
        )
        snapshots = ReportSnapshotRepository(site.db)
        snapshots.save(record(key=monthly, payload=payload, data_version=fingerprint(payload)))
        with pytest.raises(error, match="rows" if error is KeyError else None):
            device.handle_background("analysis_equipment", {"date": query["end"]})


def test_snapshot_key_isolates_every_data_boundary(site: Site) -> None:
    repo = ReportSnapshotRepository(site.db)
    repo.save(record())
    assert repo.get(key()).payload == {"count": 3}
    for changes in (
        {"line_id": "Cutter01"},
        {"report_type": "parts"},
        {"period_end": "2026-10-26"},
        {"filters": {"device_no": 1}},
        {"source_fingerprint": "other"},
        {"schema_version": 2},
        {"access_scope": "worker:7"},
    ):
        assert repo.get(key(**changes)) is None, changes


def test_expired_snapshot_serves_last_good_data_and_queues_a_single_refresh(site: Site) -> None:
    cfg = replace(site.settings, device_id="welding")
    queue = CoordinationRepository(site.db)
    snapshots = ReportSnapshotRepository(site.db)
    expired = record(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
    snapshots.save(expired)
    web = ReportSnapshotService(cfg, snapshots, queue)
    for _ in range(2):
        page = web.read(key(), lambda: pytest.fail("过期页面不应同步访问源库"), ttl=300)
        assert page.payload == {"count": 3}
        assert page.meta["stale"] and page.meta["refreshing"]
    assert queue.task_counts() == {"pending": 1}

    def unavailable():
        raise ConnectionError("upstream disconnected")

    failed = web.read(key(), unavailable, ttl=300, force=True)
    assert failed.meta["refresh_failed"] and failed.payload == {"count": 3}
    with pytest.raises(ConnectionError):
        web.read(key(), unavailable, ttl=300, force=True, background=True)
    assert snapshots.get(key()).data_version == expired.data_version
    worker = ReportSnapshotService(cfg, snapshots, queue)
    worker.read(key(), lambda: {"count": 7}, ttl=300, force=True, background=True)
    fresh = web.read(key(), lambda: pytest.fail("应复用 Worker 已发布的结果"), ttl=300)
    assert fresh.payload == {"count": 7} and not fresh.meta["stale"]


def test_replaced_consumer_cannot_overwrite_the_new_workers_result(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    snapshots = ReportSnapshotRepository(site.db)
    old = queue.acquire(CONSUMER_LEASE, ttl=30)
    pending = record()
    queue.release(CONSUMER_LEASE, old)
    new = queue.acquire(CONSUMER_LEASE, ttl=30)
    payload = {"count": 8}
    with execution_scope(site.db, CONSUMER_LEASE, new):
        snapshots.save(record(payload=payload, data_version=fingerprint(payload)))
    with pytest.raises(ExecutionLeaseLost), execution_scope(site.db, CONSUMER_LEASE, old):
        snapshots.save(pending)
    assert snapshots.get(key()).payload == payload


def test_cold_range_queries_retry_early_without_duplicating_work(tmp_path: Path) -> None:
    profile = DatabaseSourceConfig(
        id='profile-cutting-production', engine='sqlserver', name='型材库', host='profile.invalid',
        port=1433, database='sc_ODS_xingcai', username='reader', password='test-only',
    )
    with welding_source() as welding, isolated_site(tmp_path, welding, profile=profile) as site:
        site.account('range-admin', 'admin')
        with TestClient(create_app(site.deployment)) as client:
            client.post('/api/v1/auth/login', json={'username': 'range-admin', 'password': PASSWORD}).raise_for_status()
            paths = [
                ('Cutter01', 'leadership-report?device_id=Cutter01&start_date=2026-08-01&end_date=2026-08-18'),
                ('Cutter01', 'workshop/range?device_id=Cutter01&start_date=2026-08-01&end_date=2026-08-18'),
                ('welding', 'welding/statistics/daily?start=2026-08-01&end=2026-08-18'),
                ('profile-cutting', 'profile-cutting/report?start=2026-08-01&end=2026-08-18'),
            ]
            for line, path in paths:
                for _ in range(2):
                    response = client.get('/api/v1/' + path, headers={'X-Production-Line': line})
                    assert response.status_code == 503
                    assert response.headers['X-Report-Error'] == 'snapshot_refresh_busy'
                    assert response.headers['Retry-After'] == '1'
                    if line == 'welding':
                        assert response.headers['X-Welding-Error'] == 'snapshot_refresh_busy'
            assert CoordinationRepository(site.db).task_counts() == {'pending': len(paths)}


def test_cold_range_and_requested_prewarm_run_before_unattended_work(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert owner
    web = ReportSnapshotService(replace(site.settings, device_id="welding"), ReportSnapshotRepository(site.db), queue)
    unattended, requested, custom = [key(period_end=f"2026-10-{day}") for day in (25, 26, 27)]
    for report in (unattended, requested):
        assert queue.request_snapshot_refresh("welding", web.task_payload(report), interval=300)
    for report in (requested, custom, requested, custom):
        with pytest.raises(SnapshotRefreshBusy):
            web.read(report, lambda: pytest.fail("Web must not query the source"), background_only=True)
    assert queue.task_counts() == {"pending": 3}
    for report in (requested, custom, unattended):
        task = queue.claim_task(owner, analysis=False)
        assert task["payload"]["query"] == web.task_payload(report)["query"]
        assert queue.claim_task(owner, analysis=False) is None
        queue.finish_task(task, owner)
    assert queue.task_counts() == {"completed": 3}


def test_prewarm_keeps_its_turn_ahead_of_later_queries_after_one_interval(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert owner
    scheduled = ReportSnapshotService.task_payload(key())
    assert queue.request_snapshot_refresh("welding", scheduled, interval=0.05)
    sleep(0.1)
    later = ReportSnapshotService.task_payload(key(period_end="2026-10-28"))
    assert queue.request_snapshot_refresh("welding", later)
    task = queue.claim_task(owner, analysis=False)
    assert task["payload"]["query"] == scheduled["query"]


def test_same_line_short_ranges_do_not_wait_an_idle_tick_per_result(site: Site) -> None:
    site.account('range-admin', 'admin')
    with TestClient(create_app(site.deployment)) as client, closing(build_runtime(site.deployment, role='worker')) as runtime:
        client.post('/api/v1/auth/login', json={'username': 'range-admin', 'password': PASSWORD}).raise_for_status()
        paths = [
            f'/api/v1/leadership-report?device_id=Cutter01&start_date=2026-08-01&end_date=2026-08-{day}'
            for day in range(10, 18)
        ]
        for path in paths:
            assert client.get(path).headers['X-Report-Error'] == 'snapshot_refresh_busy'
        worker = WorkerProcess(runtime)
        thread = Thread(target=worker.run)
        thread.start()
        try:
            # Eight serial reads used to require eight idle ticks even with the local demo provider.
            deadline = monotonic() + 5
            while worker.repository.task_counts().get('completed', 0) < len(paths) and monotonic() < deadline:
                sleep(0.05)
            assert worker.repository.task_counts() == {'completed': len(paths)}
            for path in paths:
                response = client.get(path).raise_for_status().json()['data']
                assert not response['meta']['report_data']['refreshing']
        finally:
            worker.request_stop()
            thread.join()


def test_cold_pdm_report_retries_sooner_than_options_and_overview(tmp_path: Path) -> None:
    source = DatabaseSourceConfig(id="pdm", name="PDM", engine="sqlserver", host="pdm.invalid",
                                  port=1433, database="demo", username="reader", password="test", enabled=True)
    with isolated_site(tmp_path, pdm=source) as site, TestClient(create_app(site.deployment)) as client:
        site.account("manager", "admin")
        client.post("/api/v1/auth/login", json={"username": "manager", "password": PASSWORD}).raise_for_status()
        path = "/api/v1/pdm-statistics"
        for response, delay in (
            (client.post(f"{path}/report", json={"document_kinds": ["drawing"],
                                                "start_date": "2026-08-01", "end_date": "2026-08-31"}), "1"),
            (client.post(f"{path}/options", json={"kind": "drawing"}), "5"),
            (client.get(f"{path}/overview"), "5"),
        ):
            assert response.status_code == 503
            assert response.headers["X-Report-Error"] == "snapshot_refresh_busy"
            assert response.headers["Retry-After"] == delay

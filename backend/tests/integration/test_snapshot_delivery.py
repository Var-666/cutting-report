from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.database.postgres import ExecutionLeaseLost, execution_scope
from app.modules.reports.analysis.execution import AnalysisUnavailableError
from app.modules.reports.periods import recent_twelve_month_start
from app.runtime.application import build_runtime
from app.modules.reports.snapshot_repository import (
    ReportKey,
    ReportSnapshot,
    ReportSnapshotRepository,
    fingerprint,
)
from app.modules.reports.snapshots import ReportSnapshotService
from tests.site import Site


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
            {"payload": query}, device.report_provider.source_identity(),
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

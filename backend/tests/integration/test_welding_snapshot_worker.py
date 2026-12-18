from calendar import monthrange
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.database.postgres import execution_scope
from app.modules.reports.provider import report_provider
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import (
    WeldingService,
)
from tests.verified_role_fixtures import build_domain_runtime
from tests.verified_role_fixtures import current_services
from app.worker import WorkerProcess
from tests.welding_snapshot_fixtures import (
    Source,
    expire,
    query,
    welding_only_scheduler,
)
from tests.welding_snapshot_fixtures import configured as configured


@pytest.mark.parametrize('selected', [date(2026, 10, 28), date(2026, 11, 1)])
def test_refresh_plan_warms_each_default_page_with_homepage_first(configured, monkeypatch, selected):
    cfg, snapshots, queue, source, service = configured
    class Clock(datetime):
        @staticmethod
        def now(zone):
            return datetime(selected.year, selected.month, selected.day, tzinfo=zone)
    monkeypatch.setattr('app.modules.welding.service.datetime', Clock)
    source.workpiece_rows = [{'serial_number': 'A', 'job_count': 2}, {'serial_number': 'B', 'job_count': 1}]
    source.workpiece_job_rows = [{'id': i, 'serial_number': serial, 'workpiece_serial': serial}
                                 for i, serial in enumerate(('A', 'A', 'B'), 1)]
    plan = service.refresh_plan()
    month_start = selected.replace(day=1)
    month_end = selected.replace(day=monthrange(selected.year, selected.month)[1])
    periods = [(payload['query']['start'], payload['query']['end']) for payload, _ in plan]
    year, month = divmod(selected.year * 12 + selected.month - 12, 12)
    assert periods == [((selected - timedelta(days=6)).isoformat(), selected.isoformat()),
                       (month_start.isoformat(), month_end.isoformat()),
                       (selected.isoformat(), selected.isoformat()), (selected.isoformat(), selected.isoformat()),
                       (date(year, month + 1, 1).isoformat(), selected.isoformat()),
                       (selected.isoformat(), selected.isoformat())]
    assert [payload['report_type'] for payload, _ in plan] == [
        'dashboard', 'page:daily', 'page:workpieces', 'page:jobs', 'page:monthly', 'page:daily-wait']
    assert 'page_size' not in plan[3][0]['query'] and 'page' not in plan[3][0]['query']
    assert all(interval == max(30, cfg.report_background_refresh_seconds) for _, interval in plan)
    owner = queue.acquire('worker:consumer', ttl=30)
    for payload, interval in plan:
        assert queue.request_snapshot_refresh(cfg.device_id, payload, interval=interval)
        task = queue.claim_task(owner, analysis=False)
        service.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
        queue.finish_task(task, owner)

    before = source.calls.copy()
    source.down = True
    restarted = WeldingService(cfg, source, snapshots=snapshots, coordination=queue)
    overview = restarted.page('daily', WeldingQuery(start=month_start, end=month_end, page_size=10))
    assert overview['summary']['job_count'] == 3
    assert overview['meta']['report_data']['source'] == 'snapshot'
    assert not overview['meta']['report_data']['stale']
    for kind in ('dashboard', 'jobs'):
        current = WeldingQuery(start=selected - timedelta(days=6) if kind == 'dashboard' else selected,
                               end=selected, page_size=10)
        result = restarted.dashboard(current) if kind == 'dashboard' else restarted.page(kind, current)
        assert result['query'] == current.model_dump(mode='json')
        assert result['summary']['job_count'] == 3
        assert result['meta']['report_data']['data_as_of']
        assert result['meta']['report_data']['refreshed_at']
        assert result['meta']['report_data']['source'] in ('snapshot', 'cache')
        assert not result['meta']['report_data']['refreshing']
    default_page = WeldingQuery(start=selected, end=selected, page=1, page_size=10, sort_by='time', descending=True)
    report = restarted.workpieces_page(default_page)
    assert report['items'] == source.workpiece_rows
    assert report['meta']['report_data']['source'] == 'snapshot'
    assert not report['meta']['report_data']['refreshing']
    monthly = restarted.monthly_page(WeldingQuery(start=selected, end=selected))
    assert monthly['totals']['job_count'] == sum(row['job_count'] for row in monthly['rows'])
    assert len(monthly['rows']) == 12 and monthly['meta']['report_data']['source'] == 'snapshot'
    waiting = restarted.daily_wait(selected, None)
    assert waiting.production_date == selected and waiting.rows == []
    assert waiting.meta.report_data.source == 'snapshot' and not waiting.meta.report_data.refreshing
    expire(restarted, snapshots, default_page, 'page:workpieces')
    stale = restarted.workpieces_page(default_page)
    assert stale['meta']['report_data']['stale'] and stale['meta']['report_data']['refreshing']
    manual = restarted.workpieces_page(default_page, force=True)
    assert manual['items'] == stale['items'] == report['items']
    assert manual['meta']['report_data']['refreshing']
    pending = queue.claim_task(owner, analysis=False)
    assert pending['payload']['report_type'] == 'page:workpieces'
    assert queue.claim_task(owner, analysis=False) is None
    assert source.calls == before, 'default pages must reuse scheduled snapshots even after service restart'


def test_worker_uses_registry_dedup_capacity_and_current_database_context(configured):
    cfg, _, _, _, _ = configured
    runtime = build_domain_runtime(cfg, role='worker')
    current = current_services(runtime)
    current.lines['welding'].service.repository = Source()
    scheduler = welding_only_scheduler(runtime, current)
    process = WorkerProcess(runtime)
    try:
        with scheduler.runtime.configuration_runtime.operation():
            scheduler._schedule()
        with scheduler.runtime.configuration_runtime.operation():
            scheduler._schedule()
        queue = runtime.coordination
        with queue.connect() as connection:
            tasks = connection.execute("SELECT * FROM background_tasks WHERE kind='report_snapshot_refresh'").fetchall()
        assert len(tasks) == len(current.lines['welding'].service.refresh_plan())
        assert {task['device_id'] for task in tasks} == {'welding'}
        owner = queue.acquire('worker:consumer', ttl=30)
        for _ in tasks:
            task = queue.claim_task(owner, analysis=False)
            assert task['kind'] == 'report_snapshot_refresh'
            with execution_scope(runtime.database, 'worker:consumer', owner):
                with process.runtime.configuration_runtime.operation():
                    process._handle(task)
                queue.finish_task(task, owner)
        service = current.lines['welding'].service
        assert service.repository.calls['summary'] == 4, 'dashboard reads two summaries, daily and the paired views one each'
        today = datetime.now(ZoneInfo(service.settings.weld_db_timezone)).date()
        query = WeldingQuery(start=today, end=today, page_size=10)
        service.repository.down = True
        jobs = service.page('jobs', query)
        pieces = service.workpieces_page(query)
        assert jobs['total'] == 3 and pieces['total'] == 2
        assert jobs['data_version'] == pieces['data_version']
        assert jobs['meta']['report_data']['data_as_of'] == pieces['meta']['report_data']['data_as_of']
        assert 'workpiece_jobs_limited' not in jobs
        assert report_provider(current, 'Cutter01').source_identity()
        # An old task is harmless after hot configuration replaces the service.
        old = tasks[0]
        import json
        task = {**dict(old), 'payload': json.loads(old['payload'])}
        from app.models.database_sources import DatabaseSourceRequest
        entry = current.database_sources.get('welding-production')
        runtime.configuration_writer.save_source(DatabaseSourceRequest.model_validate(
            {**entry.model_dump(), 'host': 'new-source.test'}), updated_by='fixture')
        updated = current_services(runtime).lines['welding'].service
        updated.repository = Source()
        with pytest.raises(RuntimeError, match='来源'):
            with process.runtime.configuration_runtime.operation():
                process._handle(task)
        assert updated.repository.calls == Counter()
        with pytest.raises(ValueError, match='未登记'):
            report_provider(current, 'missing')
    finally:
        process.stop()


def test_hot_configuration_never_reuses_previous_source_snapshots(configured):
    from app.api import database
    from tests.web_fixtures import line_request
    cfg, _, _, _, _ = configured
    runtime = build_domain_runtime(cfg, role='web')
    old = current_services(runtime).lines['welding'].service
    old.repository = Source()
    expected = old.report('daily', query())
    body = database.WeldingConnectionRequest(enabled=True, host='new-source', database='new-db', username='reader', password='changed-test-only')
    database.save_welding_configuration(body, line_request(runtime, 'welding'), {'user_id': 'fixture'})
    new = current_services(runtime).lines['welding'].service
    assert old.source_identity() != new.source_identity()
    new.repository = Source()
    assert new.report('daily', query())['meta']['report_data']['source'] == 'database'
    assert old.report('daily', query())['data_version'] == expected['data_version']


@pytest.mark.parametrize('current_seconds, history_seconds', [(600, 86400), (73, 119), (0, 0)])
def test_existing_configuration_controls_current_history_and_filtered_freshness(configured, current_seconds, history_seconds):
    cfg, _, _, _, service = configured
    from app.modules.cutting.leadership import LeadershipReportService
    from app.modules.reports.cache_policy import report_ttl
    cfg = replace(cfg, leadership_report_cache_seconds=current_seconds,
                  leadership_report_history_cache_seconds=history_seconds, report_background_refresh_seconds=317)
    service = WeldingService(cfg, Source())
    cutting = LeadershipReportService(cfg)
    today = datetime.now(ZoneInfo(cfg.timezone)).date()
    assert report_ttl(service.settings, today) == cutting.current_refresh_seconds == (current_seconds or 300)
    previous = today.replace(day=1) - timedelta(days=1)
    assert report_ttl(service.settings, previous) == cutting.history_refresh_seconds == (history_seconds or 86400)
    for field, value in [('source_fingerprint', 'another-user'), ('source_fingerprint', 'rotated-test-only'), ('weld_db_timezone', 'UTC')]:
        changed = WeldingService(replace(cfg, **{field: value}), Source())
        assert changed.source_identity() != service.source_identity()


def test_obsolete_worker_statistics_do_not_recompute_but_direct_manual_refresh_still_does(configured):
    _, snapshots, _, source, service = configured
    from time import time
    service.report('daily', query())
    assert source.calls['summary'] == 1
    service.refresh_summary('statistics', query().model_dump(mode='json'), requested_at=time())
    assert source.calls['summary'] == 1
    expire(service, snapshots, query())
    service.refresh_summary('statistics', query().model_dump(mode='json'), requested_at=time())
    assert source.calls['summary'] == 1
    service.report('daily', query(), force=True)
    assert source.calls['summary'] == 2


@pytest.mark.parametrize('kind', ['statistics', 'daily', 'jobs', 'parts', 'equipment'])
def test_legacy_refresh_tasks_are_skipped_before_opening_mysql(configured, kind, caplog):
    from time import time
    _, snapshots, _, source, service = configured
    source.down = True
    with caplog.at_level('INFO', logger='app.services.welding_service'):
        service.refresh_summary(kind, query().model_dump(mode='json'), requested_at=time())
    assert not source.calls
    assert snapshots.get(service._snapshot_key(query(), kind)) is None
    assert f'skipping superseded welding statistics refresh: report_type={kind}' in caplog.text


def test_upgrade_drains_old_aggregate_tasks_before_building_the_new_homepage(configured, caplog):
    cfg, _, _, _, _ = configured
    runtime = build_domain_runtime(cfg, role='worker')
    current = current_services(runtime)
    source = Source()
    current.lines['welding'].service.repository = source
    service = current.lines['welding'].service
    queue = runtime.coordination
    for start in (date(2026, 10, 1), date(2026, 10, 22), date(2026, 10, 28)):
        selected = WeldingQuery(start=start, end=date(2026, 10, 28))
        queue.request_snapshot_refresh('welding', service.snapshot_service.task_payload(service._snapshot_key(selected)))
    process = WorkerProcess(runtime)
    process.owner = queue.acquire('worker:consumer', ttl=30)
    try:
        with process.runtime.configuration_runtime.operation():
            welding_only_scheduler(runtime, current)._schedule()
        with caplog.at_level('INFO'), process.scope():
            for _ in range(3):
                task = queue.claim_task(process.owner, analysis=False)
                assert task['payload']['report_type'] == 'statistics'
                process._execute(task)
                process._flush_completions()
                assert not source.calls, 'old month/week/today packs must not delay page snapshots with source queries'
            task = queue.claim_task(process.owner, analysis=False)
            assert task['payload']['report_type'] == 'dashboard'
            process._execute(task)
            process._flush_completions()
        assert source.calls['sessions'] == 1 and source.calls['summary'] == 2
        report = service.dashboard(WeldingQuery.model_validate(task['payload']['query']))
        assert report['today']['job_count'] == 3
        assert report['meta']['report_data']['source'] == 'snapshot'
        with queue.connect() as connection:
            completed = connection.execute("SELECT COUNT(*) AS count FROM background_tasks WHERE kind='report_snapshot_refresh' AND status='completed'").fetchone()['count']
        assert completed == 4
        assert 'report_type=dashboard outcome=completed elapsed_ms=' in caplog.text
        assert caplog.text.count('skipping superseded welding statistics refresh') == 3
    finally:
        process.stop()


def test_jobs_first_pairs_only_matching_workpieces_and_keeps_drilldown(configured):
    from app.modules.reports.snapshots import SnapshotRefreshBusy
    _, _, queue, source, service = configured
    selected = query(page_size=10)
    different = query(page_size=10, device_no=7)
    source.workpiece_rows = [{'serial_number': 'A', 'job_count': 1}]
    source.workpiece_job_rows = [{'id': 91, 'serial_number': 'A', 'workpiece_serial': 'A'}]
    with pytest.raises(SnapshotRefreshBusy):
        service.page('jobs', selected)
    with pytest.raises(SnapshotRefreshBusy):
        service.workpieces_page(selected)
    with pytest.raises(SnapshotRefreshBusy):
        service.workpieces_page(different)
    owner = queue.acquire('worker:test-weld-pair', ttl=30)
    for _ in range(3):
        task = queue.claim_task(owner, analysis=False)
        service.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
        assert queue.finish_task(task, owner)
    assert source.calls['sessions'] == source.calls['summary'] == 2
    source.down = True
    report = service.workpieces_page(selected)
    other = service.workpieces_page(different)
    assert report['data_version'] != other['data_version']
    assert 'workpiece_jobs' not in report
    jobs = service.page('jobs', selected)
    assert report['data_version'] == jobs['data_version']
    assert [row['id'] for row in jobs['items']] == [3, 2, 1]
    detail = service.workpiece_jobs_from_snapshot(selected, 'A', report['workpiece_snapshot_version'], 1, 10)
    assert [row['id'] for row in detail['items']] == [91]

from collections import Counter
from calendar import monthrange
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import logging
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from tests.line_fixtures import welding_settings
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.database.postgres import execution_scope
from tests.postgres_fixtures import state_settings
from app.database.coordination import CoordinationRepository
from app.database.mysql import MySqlUnavailable
from app.modules.welding.export import WeldingExport
from app.modules.welding.repository import JOB_FIELDS, PART_FIELDS, WeldingRepository, job_rows
from app.modules.welding.models import WeldingQuery
from app.runtime.application import build_runtime
from app.runtime.database import database_context
from app.modules.reports.provider import report_provider
from app.modules.welding.service import JOB_SNAPSHOT_LIMIT, WeldingService, WorkpieceSnapshotChanged
from app.modules.reports.snapshots import SnapshotRefreshBusy, SnapshotRefreshRejected
from app.worker import WorkerProcess
from app.scheduler import SchedulerProcess
from test_welding_statistics_cache import Repository, aggregate_groups


class Source(Repository):
    def __init__(self):
        super().__init__()
        self.down = False
        self.count = 3

    def close(self):
        self.closed = True

    @contextmanager
    def snapshot(self):
        self.calls['sessions'] += 1
        if self.down:
            raise MySqlUnavailable('源库暂不可用')
        yield self

    def summary(self, session, query):
        return {**super().summary(session, query), 'source_rows': self.count, 'job_count': self.count,
                'weld_length_m': 6, 'working_hours': 2, 'involved_part_count': 2, 'flat_length_m': 6}

    def jobs(self, session, query, *, limit, total):
        self.calls['jobs'] += 1
        total = self.count if total is None else total
        if limit == JOB_SNAPSHOT_LIMIT:
            ids = range(total, 0, -1) if total < limit else []
        else:
            ids = [query.page]
        return [{'id': job_id, 'serial_number': 'part', 'project_no': 'P01', 'project_name': '演示项目',
                 'project_status': 'linked'} for job_id in ids], total

    def parts(self, session, query, *, limit, total):
        self.calls['parts'] += 1
        return [{'id': query.page, 'serial_number': 'part'}], self.count if total is None else total

    def daily_by_project(self, session, query, *, limit=None):
        self.calls['daily_by_project'] += 1
        return [{'production_date': query.start.isoformat(), 'project_no': f'P{query.page}'}], self.count


@pytest.mark.parametrize('kind', ['jobs', 'parts'])
def test_paging_uses_one_live_count_with_identical_predicates_and_keeps_cached_statistics(configured, kind):
    _, _, _, source, service = configured
    sql_calls = []
    original_fetch = source.fetch
    def fetch(sql, values=(), **kwargs):
        sql_calls.append((sql, values))
        if sql.startswith('SELECT COUNT(*) AS total FROM ') or '\nSELECT COUNT(*) AS total FROM ' in sql:
            return [{'total': source.count}]
        if f'SELECT {JOB_FIELDS} FROM scoped_jobs' in sql:
            return [{'id': values[-1] + 1, 'serial_number': 'part', 'stations': '[[0,0]]'}]
        if f'\nSELECT {PART_FIELDS} FROM ' in sql:
            return [{'id': values[-1] + 1, 'serial_number': 'part'}]
        return original_fetch(sql, values, **kwargs)
    source.fetch = fetch
    source.jobs = lambda session, selected, **kwargs: WeldingRepository.jobs(source, session, selected, **kwargs)
    source.parts = lambda session, selected, **kwargs: WeldingRepository.parts(source, session, selected, **kwargs)
    # Real repository predicates, including zero state, are shared by COUNT and page rows.
    selected = query(device_no=0, state=0, serial_number='part', page_size=1)
    first = service.report(kind, selected)
    statistics_reads = source.calls['summary']
    source.count = 7
    sql_calls.clear()
    second = service.report(kind, selected.model_copy(update={'page': 2, 'sort_by': 'length'}))
    assert source.calls['summary'] == statistics_reads == 1
    assert second['data_version'] == first['data_version']
    assert second['total'] == 7, 'live detail totals cannot reuse an older statistics snapshot count'
    assert len(sql_calls) == 2
    count_sql, count_values = sql_calls[0]
    rows_sql, row_values = sql_calls[1]
    if kind == 'jobs':
        scoped_jobs, _ = job_rows(selected)
        assert count_sql == f'SELECT COUNT(*) AS total FROM ({scoped_jobs}) j WHERE id = task_id'
        assert rows_sql.startswith(f'WITH scoped_jobs AS ({scoped_jobs}), selected_jobs AS (')
        assert 'FROM scoped_jobs WHERE id = task_id' in rows_sql
    else:
        assert count_sql.split('\nSELECT', 1)[0] == rows_sql.split('\nSELECT', 1)[0]
        assert count_sql.rsplit(' WHERE ', 1)[1] == rows_sql.rsplit(' WHERE ', 1)[1].rsplit(' ORDER BY ', 1)[0]
    assert row_values[:-2] == count_values
    assert row_values[-2:] == (1, 1)
    assert ('j.state = %s' if kind == 'jobs' else 'p.state = %s') in rows_sql
    assert 'LIMIT %s OFFSET %s' in rows_sql and ', id DESC' in rows_sql
    assert second['meta']['report_data']['details_source'] == 'database'


def test_welding_report_distinguishes_zero_activity_from_unusable_source_records(configured, monkeypatch, caplog):
    _, _, _, source, service = configured
    caplog.set_level(logging.INFO, logger='app.services.welding_service')
    statistics = source.statistics
    invalid_rows = 0

    def stub(session, selected):
        summary, _, _, _, association = statistics(session, selected)
        return {**summary, 'job_count': 0, 'source_rows': invalid_rows, 'invalid_time_rows': invalid_rows}, [], [], [], association

    monkeypatch.setattr(source, 'statistics', stub)
    assert service._read_report('daily', query(), mode='snapshot')['summary']['job_count'] == 0
    invalid_rows = 4
    assert service._read_report('daily', query(), mode='snapshot')['summary']['job_count'] == 0
    verified, invalid = [record for record in caplog.records if hasattr(record, 'operations_quality')]
    assert verified.levelno == logging.INFO and verified.operations_quality['state'] == 'verified'
    assert invalid.levelno == logging.ERROR and invalid.operations_quality['missing_count'] == 4


@pytest.mark.parametrize(('legacy', 'part_state', 'expected'), [(0, None, 0), (3, None, 3), (4, 0, 0), (4, 3, 3), (None, None, None)])
def test_parts_state_response_keeps_legacy_compatibility_and_canonical_precedence(configured, legacy, part_state, expected):
    _, _, _, _, service = configured
    result = service.report('parts', query(state=legacy, part_state=part_state))
    assert result['query']['state'] is None
    assert result['query']['part_state'] == expected


def query(**changes):
    return WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 27), **changes)


@pytest.mark.parametrize('kind, sort_by', [('equipment', 'time'), ('equipment', 'length'), ('daily', 'length')])
@pytest.mark.parametrize('descending', [False, True])
def test_snapshot_sort_and_paging_match_live_aggregates(configured, aggregate_groups, monkeypatch, kind, sort_by, descending):
    cfg, snapshots, _, source, service = configured
    daily, equipment = aggregate_groups
    monkeypatch.setattr(source, 'daily', lambda *args: [dict(row) for row in reversed(daily)])
    monkeypatch.setattr(source, 'equipment', lambda *args: [dict(row) for row in reversed(equipment)])
    selected = query(sort_by=sort_by, descending=descending, page_size=2)
    service.refresh_summary('page:daily', selected.model_dump(mode='json'))
    stored = snapshots.get(service._snapshot_key(selected, 'page:daily'))
    live = WeldingService(cfg, source)
    count = len(equipment if kind == 'equipment' else daily)
    expected = [live._read_report(kind, selected.model_copy(update={'page': page}), mode='snapshot')
                for page in range(1, count // 2 + 1)]
    before = source.calls.copy()
    source.down = True
    for page, report in enumerate(expected, 1):
        current = selected.model_copy(update={'page': page})
        actual = service.page(kind, current)
        for field in ('items', 'total', 'summary', 'daily', 'equipment', 'data_version'):
            assert actual[field] == report[field], field
        assert service._snapshot_key(current, f'page:{kind}') == stored.key
        assert actual['data_version'] == stored.payload['data_version'] == service.version(actual)
        assert actual['meta']['report_data']['data_as_of'] == stored.data_as_of.isoformat()
        assert actual['meta']['report_data']['refreshed_at'] == stored.refreshed_at.isoformat()
    assert source.calls == before


@pytest.fixture
def configured(tmp_path, postgres_state):
    cfg = welding_settings(project_root=tmp_path, data_source_mode='demo', weld_enabled=True,
                   worker_database_auth_enabled=False, file_database_enabled=False, llm_enabled=False,
                   alarm_monitor_enabled=False, energy_api_enabled=False)
    cfg = state_settings(cfg, postgres_state)
    database = postgres_state[0]
    snapshots = ReportSnapshotRepository(database)
    queue = CoordinationRepository(database)
    source = Source()
    service = WeldingService(cfg, source, snapshots=snapshots, coordination=queue)
    return cfg, snapshots, queue, source, service


def expire(service, snapshots, selected, report_type='daily'):
    key = service._snapshot_key(selected, report_type)
    old = snapshots.get(key)
    snapshots.save(replace(old, expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    service.snapshot_service.revision.publish()
    return old


def test_four_reports_keep_statistics_and_analysis_versions_and_share_persistent_aggregates(configured):
    cfg, snapshots, queue, source, service = configured
    live = WeldingService(cfg, Source())
    for kind in ('daily', 'equipment', 'jobs', 'parts'):
        expected = live.report(kind, query())
        actual = service.report(kind, query())
        for field in ('summary', 'daily', 'equipment', 'device_distribution', 'projects', 'speed_distribution', 'items', 'total', 'data_version'):
            assert actual[field] == expected[field], (kind, field)
        assert actual['meta']['report_data']['line_id'] == 'welding'
        assert actual['meta']['report_data']['data_version'] == actual['data_version']
    assert source.calls['summary'] == source.calls['daily'] == source.calls['equipment'] == 1
    count = source.calls.copy()
    restarted = WeldingService(cfg, source, snapshots=snapshots, coordination=queue)
    assert restarted.report('daily', query())['meta']['report_data']['source'] == 'snapshot'
    assert restarted.report('equipment', query())['items'] == []
    assert source.calls == count, 'L2 aggregate hits must not even open MySQL'
    for kind in ('jobs', 'parts'):
        first = restarted.report(kind, query(page_size=1))
        source.count = 7
        second = restarted.report(kind, query(page=2, page_size=1, sort_by='length'))
        assert second['items'][0]['id'] == 2 and second['total'] == 7
        assert first['data_version'] == second['data_version']
    assert source.calls['summary'] == 1
    assert 'items' not in snapshots.get(service._snapshot_key(query())).payload


def test_zero_filters_report_types_and_source_changes_are_isolated(configured):
    cfg, snapshots, queue, source, service = configured
    service.report('daily', query())
    selected = query(device_no=0, robot_no=0, weld_type=0)
    service.report('jobs', selected)
    assert service._snapshot_key(selected, 'jobs') != service._snapshot_key(selected, 'parts')
    service.report('jobs', selected.model_copy(update={'page': 2}))
    assert source.calls['summary'] == 2
    service.report('jobs', query(device_no=1))
    assert source.calls['summary'] == 3
    changed = WeldingService(replace(cfg, source_fingerprint='another-source'), Source(), snapshots=snapshots, coordination=queue)
    assert changed.source_identity() != service.source_identity()
    assert changed.report('daily', query())['meta']['report_data']['source'] == 'database'
    service.report('daily', query(), force=True)
    assert source.calls['summary'] == 4


def test_stale_aggregate_survives_outage_and_failed_worker_refresh(configured):
    _, snapshots, queue, source, service = configured
    first = service.report('daily', query())
    old = expire(service, snapshots, query())
    source.down = True
    stale = service.report('daily', query())
    assert stale['data_version'] == first['data_version']
    assert stale['meta']['report_data']['stale'] and stale['meta']['report_data']['refreshing']
    assert service.report('equipment', query())['meta']['report_data']['stale']
    forced = service.report('daily', query(), force=True)
    assert forced['meta']['report_data']['refresh_failed']
    with pytest.raises(MySqlUnavailable):
        service.fetch_summary('statistics', query(), force=True, requested_at=old.refreshed_at.timestamp() + 1)
    assert snapshots.get(service._snapshot_key(query())).data_version == old.data_version
    # Never disguise a failed live detail query as a successful empty table.
    with pytest.raises(MySqlUnavailable):
        service.report('jobs', query())


def test_precomputed_dashboard_opens_no_mysql_and_does_not_compute_part_statistics(configured, monkeypatch):
    cfg, snapshots, queue, source, service = configured
    report_statistics = service._report_statistics
    def statistics(session, kind, selected):
        assert kind == 'jobs', 'homepage must not wait for part statistics'
        return report_statistics(session, kind, selected)
    monkeypatch.setattr(service, '_report_statistics', statistics)
    payload, _ = service.refresh_plan()[0]
    assert payload['report_type'] == 'dashboard'
    service.refresh_summary(payload['report_type'], payload['query'])
    before = source.calls.copy()
    today = datetime.now(ZoneInfo(service.settings.weld_db_timezone)).date()
    result = service.dashboard(WeldingQuery(start=today-timedelta(days=6), end=today))
    assert source.calls == before
    assert result['today']['job_count'] == 3
    assert result['query']['page_size'] == 10
    assert result['meta']['report_data']['details_source'] == 'snapshot'
    source.down = True
    restarted = WeldingService(cfg, source, snapshots=snapshots, coordination=queue)
    assert restarted.dashboard(WeldingQuery.model_validate(payload['query']))['items'] == result['items']
    assert source.calls == before


def test_cold_dashboard_only_enqueues_one_background_refresh(configured):
    _, _, queue, source, service = configured
    for _ in range(2):
        with pytest.raises(SnapshotRefreshBusy, match='后台准备'):
            service.dashboard(query())
    assert not source.calls
    with queue.connect() as connection:
        tasks = connection.execute('SELECT * FROM background_tasks').fetchall()
    assert len(tasks) == 1
    assert 'dashboard' in tasks[0]['payload']


def test_dashboard_keeps_latest_ten_jobs_when_the_source_contains_more_than_ten(configured):
    _, _, _, source, service = configured
    source.count = 100
    queries = []
    original = source.fetch
    def fetch(sql, values=(), **kwargs):
        if f'SELECT {JOB_FIELDS} FROM scoped_jobs' in sql:
            queries.append((sql, values))
            assert values[-2:] == (10, 0)
            return [{'id': index, 'serial_number': 'part', 'stations': '[[0,0]]'} for index in range(100, 90, -1)]
        return original(sql, values, **kwargs)
    source.fetch = fetch
    source.jobs = lambda session, selected, **kwargs: WeldingRepository.jobs(source, session, selected, **kwargs)
    service.refresh_summary('dashboard', query().model_dump(mode='json'))
    report = service.dashboard(query())
    assert len(queries) == 1
    assert report['total'] == 100 and len(report['items']) == 10
    assert report['items'][0]['id'] == 100 and report['items'][-1]['id'] == 91


def test_dashboard_keeps_expired_snapshot_and_manual_refresh_is_background_only(configured):
    _, snapshots, queue, source, service = configured
    service.refresh_summary('dashboard', query().model_dump(mode='json'))
    first = service.dashboard(query())
    before = source.calls.copy()
    # Even an explicit refresh returns the existing complete page immediately.
    result = service.dashboard(query(), force=True)
    assert source.calls == before
    assert result['data_version'] == first['data_version']
    assert result['meta']['report_data']['refreshing']
    owner = queue.acquire('worker:test-consumer', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    source.count = 9
    service.refresh_summary('dashboard', task['payload']['query'], requested_at=task['created_at'])
    queue.finish_task(task, owner)
    fresh = service.dashboard(query())
    assert fresh['summary']['job_count'] == fresh['today']['job_count'] == 9
    assert fresh['data_version'] != first['data_version']
    assert not fresh['meta']['report_data']['refreshing']
    old = expire(service, snapshots, query(), 'dashboard')
    snapshots.save(replace(old, expires_at=datetime.now(timezone.utc) - timedelta(days=2)))
    service.snapshot_service.revision.publish()
    before = source.calls.copy()
    source.down = True
    stale = service.dashboard(query())
    assert source.calls == before
    assert stale['data_version'] == fresh['data_version']
    assert stale['meta']['report_data']['stale'] and stale['meta']['report_data']['refreshing']
    with pytest.raises(MySqlUnavailable):
        service.refresh_summary('dashboard', query().model_dump(mode='json'))
    assert service.dashboard(query())['data_version'] == fresh['data_version']


@pytest.mark.parametrize('selected', [date(2026, 10, 28), date(2026, 11, 1)])
def test_refresh_plan_warms_each_default_page_with_homepage_first(configured, monkeypatch, selected):
    cfg, snapshots, queue, source, service = configured
    class Clock(datetime):
        @staticmethod
        def now(zone):
            return datetime(selected.year, selected.month, selected.day, tzinfo=zone)
    monkeypatch.setattr('app.modules.welding.service.datetime', Clock)
    plan = service.refresh_plan()
    month_start = selected.replace(day=1)
    month_end = selected.replace(day=monthrange(selected.year, selected.month)[1])
    periods = [(payload['query']['start'], payload['query']['end']) for payload, _ in plan]
    year, month = divmod(selected.year * 12 + selected.month - 12, 12)
    assert periods == [((selected - timedelta(days=6)).isoformat(), selected.isoformat()),
                       (month_start.isoformat(), month_end.isoformat()), (selected.isoformat(), selected.isoformat()),
                       (date(year, month + 1, 1).isoformat(), selected.isoformat())]
    assert [payload['report_type'] for payload, _ in plan] == ['dashboard', 'page:daily', 'page:jobs', 'page:monthly']
    assert 'page_size' not in plan[2][0]['query'] and 'page' not in plan[2][0]['query']
    assert all(interval == max(30, cfg.report_background_refresh_seconds) for _, interval in plan)
    owner = queue.acquire('worker:test-consumer', ttl=30)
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
    monthly = restarted.monthly_page(WeldingQuery(start=selected, end=selected))
    assert len(monthly['rows']) == 12 and monthly['meta']['report_data']['source'] == 'snapshot'
    assert source.calls == before, 'default pages must reuse scheduled snapshots even after service restart'


@pytest.mark.parametrize('kind', ['daily', 'jobs', 'parts', 'equipment'])
def test_every_page_reads_one_coherent_snapshot_and_refreshes_only_its_own_statistics(configured, monkeypatch, kind):
    cfg, snapshots, queue, source, service = configured
    selected = query(page=2, page_size=1, device_no=0, state=0 if kind in ('jobs', 'parts') else None)
    original = service._report_statistics
    computed = []
    def statistics(session, current_kind, current_query):
        computed.append(current_kind)
        return original(session, current_kind, current_query)
    monkeypatch.setattr(service, '_report_statistics', statistics)
    with pytest.raises(SnapshotRefreshBusy):
        service.page(kind, selected)
    assert not source.calls
    owner = queue.acquire('worker:test-consumer', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    service.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
    queue.finish_task(task, owner)
    first = service.page(kind, selected)
    assert computed == ['daily' if kind == 'equipment' else kind]
    assert source.calls['sessions'] == 1, 'statistics, total and rows must share one source transaction'
    assert first['query']['page'] == 2 and first['query']['device_no'] == 0
    if kind == 'parts':
        assert first['query']['state'] is None and first['query']['part_state'] == 0
    if kind in ('jobs', 'parts'):
        assert first['items'][0]['id'] == 2 and first['total'] == 3
    if kind == 'jobs':
        assert first['monthly'][0]['involved_part_count'] == 2
        assert first['monthly'][0]['period_end'] == selected.end.isoformat()
    before = source.calls.copy()
    source.count = 9
    source.down = True
    restarted = WeldingService(cfg, source, snapshots=snapshots, coordination=queue)
    cached = restarted.page(kind, selected, force=True)
    assert source.calls == before
    assert cached['data_version'] == first['data_version']
    assert cached['total'] == first['total'] and cached['items'] == first['items']
    if kind == 'jobs':
        assert cached['monthly'] == first['monthly']
    assert cached['meta']['report_data']['refreshing']
    assert cached['meta']['report_data']['details_source'] in ('snapshot', 'cache')
    task = queue.claim_task(owner, analysis=False)
    with pytest.raises(MySqlUnavailable):
        restarted.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
    assert snapshots.get(restarted._snapshot_key(WeldingQuery.model_validate(task['payload']['query']), f'page:{kind}'))


def test_daily_equipment_paging_and_sort_share_one_coherent_snapshot(configured, monkeypatch, caplog):
    cfg, snapshots, queue, source, service = configured
    caplog.set_level('INFO')
    monkeypatch.setattr(source, 'daily', lambda *_: [
        {'production_date': f'2026-10-0{i}', 'weld_length_m': length, 'job_count': 1} for i, length in [(1, 4), (2, 2), (3, 6)]])
    monkeypatch.setattr(source, 'equipment', lambda *_: [
        {'device_no': i, 'robot_no': 0, 'weld_length_m': length, 'job_count': 1} for i, length in [(0, 4), (1, 2), (2, 6)]])
    selected = WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 3), serial_number='PRIVATE-SERIAL')
    service.refresh_summary('page:daily', selected.model_dump(mode='json'))
    key = service._snapshot_key(selected, 'page:daily')
    stored = snapshots.get(key)
    before = source.calls.copy()
    source.down = True
    pages = [('daily', selected.model_copy(update={'page': 2, 'page_size': 1, 'sort_by': 'length'})),
             ('equipment', selected.model_copy(update={'page': 2, 'page_size': 2, 'sort_by': 'length', 'descending': False}))]
    results = [service.page(kind, selection) for kind, selection in pages]
    assert results[0]['items'][0]['production_date'] == '2026-10-01'
    assert results[1]['items'] == [results[1]['equipment'][2]]
    for (kind, selection), result in zip(pages, results):
        assert service._snapshot_key(selection, f'page:{kind}') == key
        assert result['report_type'] == kind and result['query'] == selection.model_dump(mode='json')
        assert result['total'] == 3
        assert result['data_version'] == stored.payload['data_version'] == service.version(result)
        assert result['meta']['report_data']['data_as_of'] == stored.data_as_of.isoformat()
        assert result['meta']['report_data']['refreshed_at'] == stored.refreshed_at.isoformat()
    results[0]['summary']['job_count'] = -1
    assert service.page('daily', selected)['summary']['job_count'] == 3
    assert source.calls == before and source.calls['summary'] == 1
    service.page('equipment', selected, force=True)
    service.page('daily', selected, force=True)
    with queue.connect() as connection:
        assert connection.execute("SELECT COUNT(*) AS count FROM background_tasks WHERE kind='report_snapshot_refresh' AND status='pending'").fetchone()['count'] == 1
    assert source.calls == before
    with pytest.raises(SnapshotRefreshBusy):
        service.page('equipment', selected.model_copy(update={'device_no': 0}))
    assert 'report snapshot lookup' in caplog.text and 'hit=True' in caplog.text
    assert 'welding common statistics line=welding' in caplog.text and 'elapsed_ms=' in caplog.text
    assert 'PRIVATE-SERIAL' not in caplog.text


def test_jobs_reuse_whole_range_snapshot_for_sort_and_paging_and_isolate_filters(configured):
    cfg, snapshots, queue, source, service = configured
    service.refresh_summary('page:jobs', query(page_size=1).model_dump(mode='json'))
    before = source.calls.copy()
    source.down = True
    for changes, expected in (({'page': 2}, [2]), ({'page_size': 20}, [3, 2, 1]),
                              ({'sort_by': 'length'}, [3]), ({'descending': False}, [1])):
        result = service.page('jobs', query(**({'page_size': 1} | changes)))
        assert [row['id'] for row in result['items']] == expected
        assert result['total'] == 3
    with pytest.raises(SnapshotRefreshBusy):
        service.page('jobs', query(device_no=0, page_size=1))
    changed = WeldingService(replace(cfg, source_fingerprint='new-source'), source, snapshots=snapshots, coordination=queue)
    with pytest.raises(SnapshotRefreshBusy):
        changed.page('jobs', query(page_size=1))
    assert source.calls == before


def test_page_queue_rejection_is_distinct_from_preparation_and_retains_available_data(configured, monkeypatch):
    _, _, queue, source, service = configured
    monkeypatch.setattr(queue, 'request_snapshot_refresh', lambda *args, **kwargs: False)
    with pytest.raises(SnapshotRefreshRejected, match='队列已满'):
        service.page('jobs', query())
    assert not source.calls
    service.refresh_summary('page:jobs', query().model_dump(mode='json'))
    before = source.calls.copy()
    report = service.page('jobs', query(), force=True)
    assert source.calls == before
    assert report['meta']['report_data']['refresh_failed']
    assert not report['meta']['report_data']['refreshing']


@pytest.mark.parametrize('kind', ['dashboard', 'daily', 'jobs', 'parts', 'equipment'])
def test_background_query_failure_is_visible_and_recovery_replaces_retained_snapshot(configured, kind):
    cfg, snapshots, queue, source, service = configured
    selected = query(page_size=10)
    report_type = 'dashboard' if kind == 'dashboard' else f'page:{kind}'
    service.refresh_summary(report_type, selected.model_dump(mode='json'))
    first = service.fetch_detail(kind, selected)
    payload = service.snapshot_service.task_payload(service._snapshot_key(selected, report_type))
    before = source.calls.copy()
    service.fetch_summary(report_type, selected, force=True)
    assert source.calls == before
    owner = queue.acquire('worker:test-consumer', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    source.down = True
    with pytest.raises(MySqlUnavailable):
        service.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
    assert queue.finish_task(task, owner, error='WeldingUnavailable')
    assert queue.snapshot_refresh_status(cfg.device_id, payload) == (True, True)
    restarted = WeldingService(cfg, source, snapshots=snapshots, coordination=queue)
    retained = restarted.fetch_detail(kind, selected)
    assert retained['items'] == first['items'] and retained['total'] == first['total']
    assert retained['data_version'] == first['data_version']
    assert retained['meta']['report_data']['data_as_of'] == first['meta']['report_data']['data_as_of']
    assert retained['meta']['report_data']['refreshing'] and retained['meta']['report_data']['refresh_failed']

    with queue.connect() as connection:
        connection.execute('UPDATE background_tasks SET next_attempt=0 WHERE task_id=%s', (task['task_id'],))
    queue.admit_deferred()
    task = queue.claim_task(owner, analysis=False)
    source.down = False
    source.count = 9
    restarted.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
    assert queue.finish_task(task, owner)
    updated = service.fetch_detail(kind, selected)
    assert updated['summary']['job_count'] == 9
    assert updated['data_version'] != first['data_version']
    assert not updated['meta']['report_data']['refreshing']
    assert not updated['meta']['report_data']['refresh_failed']


def test_page_refreshes_share_sampled_source_info_without_reusing_old_business_statistics(configured, monkeypatch):
    cfg, _, _, source, service = configured
    clock = [0]
    monkeypatch.setattr('app.modules.reports.query_cache.monotonic', lambda: clock[0])
    service.refresh_summary('page:daily', query().model_dump(mode='json'))
    first = service.page('daily', query())
    source.count = 9
    source.revision = '2026-10-28 10:00:00'
    service.refresh_summary('page:jobs', query().model_dump(mode='json'))
    second = service.page('jobs', query())
    assert source.calls['source'] == 1, 'global watermarks and catalog are shared across page refreshes'
    assert second['summary']['job_count'] == 9 and first['summary']['job_count'] == 3
    assert second['meta']['source_info_as_of'] == first['meta']['source_info_as_of']
    assert second['meta']['data_updated_at']['jobs'] != source.revision
    clock[0] = max(30, cfg.report_background_refresh_seconds)
    service.refresh_summary('page:equipment', query().model_dump(mode='json'))
    third = service.page('equipment', query())
    assert source.calls['source'] == 2
    assert third['meta']['data_updated_at']['jobs'] == source.revision
    # Export remains a new source read and never consumes sampled page metadata.
    service.read_for_export('daily', query(), row_limit=100)
    assert source.calls['source'] == 3


def test_export_reads_the_source_independently_of_a_ready_page_snapshot(tmp_path):
    settings = welding_settings(project_root=tmp_path)
    source = Source()
    snapshots = Mock(spec=ReportSnapshotRepository)
    snapshots.get.return_value = None

    def save(snapshot):
        snapshots.get.return_value = snapshot

    snapshots.save.side_effect = save
    service = WeldingService(settings, source, snapshots=snapshots)
    exporter = WeldingExport(settings, service)
    selected = query()
    page = service.page('jobs', selected)
    assert exporter.read_report('jobs', selected, 'csv')['data_version'] == page['data_version']

    source.count = 9
    exported = exporter.read_report('jobs', selected, 'csv')
    assert exported['summary']['job_count'] == 9
    assert exported['data_version'] != page['data_version']
    assert 'report_data' not in exported['meta']

    source.down = True
    assert service.page('jobs', selected)['data_version'] == page['data_version']
    with pytest.raises(MySqlUnavailable, match='源库暂不可用'):
        exporter.read_report('jobs', selected, 'csv')
    snapshots.save.assert_called_once()


def test_exports_bypass_snapshots_and_do_not_replace_current_page_version(configured):
    _, snapshots, _, source, service = configured
    service.refresh_summary('page:jobs', query().model_dump(mode='json'))
    first = service.page('jobs', query())
    stored = snapshots.get(service._snapshot_key(query(), 'page:jobs'))
    internal = service.fetch_summary('page:jobs', query())
    assert internal.meta['data_version'] == stored.data_version
    assert stored.data_version != first['data_version'], 'storage checksum is not the public business/AI version'
    assert first['meta']['report_data']['data_version'] == first['data_version']
    before = source.calls['summary']
    for kind in ('jobs', 'parts', 'daily', 'equipment'):
        report = service.read_for_export(kind, query(), row_limit=100)
        assert 'report_data' not in report['meta']
        if kind == 'jobs':
            assert report['data_version'] == first['data_version']
    assert source.calls['summary'] == before + 4
    source.count = 9
    assert service.read_for_export('jobs', query(), row_limit=100)['data_version'] != first['data_version']
    assert service.page('jobs', query())['data_version'] == first['data_version']
    assert snapshots.get(service._snapshot_key(query(), 'page:jobs')).data_version == stored.data_version


def test_worker_uses_registry_dedup_capacity_and_current_database_context(configured, monkeypatch):
    cfg, _, _, _, _ = configured
    runtime = build_runtime(cfg, role='worker')
    current = database_context(runtime)
    current.lines['welding'].service.repository = Source()
    for line in current.lines.values():
        if line.config.type != 'welding':
            monkeypatch.setattr(line.report_provider, 'refresh_plan', lambda: [])
    process = WorkerProcess(cfg, runtime)
    try:
        SchedulerProcess(cfg, runtime)._schedule()
        SchedulerProcess(cfg, runtime)._schedule()
        queue = runtime.coordination
        with queue.connect() as connection:
            tasks = connection.execute("SELECT * FROM background_tasks WHERE kind='report_snapshot_refresh'").fetchall()
        assert len(tasks) == len(current.lines['welding'].service.refresh_plan())
        assert {task['device_id'] for task in tasks} == {'welding'}
        owner = queue.acquire('worker:test-consumer', ttl=30)
        for _ in tasks:
            task = queue.claim_task(owner, analysis=False)
            assert task['kind'] == 'report_snapshot_refresh'
            with execution_scope(runtime.database, 'worker:test-consumer', owner):
                process._handle(task)
                queue.finish_task(task, owner)
        assert current.lines['welding'].service.repository.calls['summary'] == len(tasks), 'homepage also computes today, while monthly reads grouped totals'
        assert report_provider(current, 'Cutter01').source_identity()
        # An old task is harmless after hot configuration replaces the service.
        old = tasks[0]
        import json
        task = {**dict(old), 'payload': json.loads(old['payload'])}
        updated = WeldingService(replace(cfg, source_fingerprint='new-source'), Source(), snapshots=runtime.report_snapshots, coordination=queue)
        runtime.database_runtime.publish(replace(current, lines={**current.lines, 'welding': replace(current.lines['welding'], service=updated)}), {})
        with pytest.raises(RuntimeError, match='来源'):
            process._handle(task)
        assert updated.repository.calls == Counter()
        with pytest.raises(ValueError, match='未登记'):
            report_provider(current, 'missing')
    finally:
        process.stop()


def test_hot_configuration_never_reuses_previous_source_snapshots(configured, monkeypatch):
    from app.api import database
    from test_database_runtime import request
    cfg, _, _, _, _ = configured
    runtime = build_runtime(cfg, role='web')
    old = database_context(runtime).lines['welding'].service
    old.repository = Source()
    expected = old.report('daily', query())
    body = database.WeldingConnectionRequest(enabled=True, host='new-source', database='new-db', username='reader', password='changed-test-only')
    database.save_welding_configuration(body, request(runtime, 'welding'))
    new = database_context(runtime).lines['welding'].service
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


def test_upgrade_drains_old_aggregate_tasks_before_building_the_new_homepage(configured, caplog, monkeypatch):
    cfg, _, _, _, _ = configured
    runtime = build_runtime(cfg, role='worker')
    current = database_context(runtime)
    source = Source()
    for line in current.lines.values():
        if line.config.type != 'welding':
            monkeypatch.setattr(line.report_provider, 'refresh_plan', lambda: [])
    current.lines['welding'].service.repository = source
    service = current.lines['welding'].service
    queue = runtime.coordination
    for start in (date(2026, 10, 1), date(2026, 10, 22), date(2026, 10, 28)):
        selected = WeldingQuery(start=start, end=date(2026, 10, 28))
        queue.request_snapshot_refresh('welding', service.snapshot_service.task_payload(service._snapshot_key(selected)))
    process = WorkerProcess(cfg, runtime)
    process.owner = queue.acquire('worker:test-consumer', ttl=30)
    try:
        SchedulerProcess(cfg, runtime)._schedule()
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


def test_large_jobs_scope_retains_bounded_paging_and_same_scope_totals(configured):
    cfg, _, queue, source, service = configured
    source.count = JOB_SNAPSHOT_LIMIT
    selected = query(page=2, page_size=1)
    service.refresh_summary('page:jobs', selected.model_dump(mode='json'))
    with pytest.raises(SnapshotRefreshBusy):
        service.page('jobs', selected)
    owner = queue.acquire('worker:test-consumer', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    assert task['payload']['report_type'] == 'page:jobs-overflow'
    service.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
    queue.finish_task(task, owner)
    assert service.page('jobs', selected)['items'][0]['id'] == 2
    assert service.page('jobs', selected)['total'] == JOB_SNAPSHOT_LIMIT


def test_workpiece_snapshot_keeps_complete_details_within_page_budget(tmp_path, monkeypatch):
    monkeypatch.setattr('app.modules.welding.service.WORKPIECE_PAGE_JOB_BUDGET', 5)
    records = {}
    snapshots = SimpleNamespace(get=lambda key: records.get(key.values),
                                save=lambda snapshot: records.update({snapshot.key.values: snapshot}))
    source = Source()
    workpieces = [{'serial_number': serial, 'job_count': count}
                  for serial, count in [('large', 100_000), ('skipped', 4), ('fits', 3), ('small', 2)]]
    monkeypatch.setattr(source, 'workpieces', lambda session, selected: workpieces, raising=False)

    jobs_read = []

    def jobs(session, selected, *, limit, total, workpiece_only, workpiece_serials):
        assert session is source and workpiece_only
        jobs_read.append((workpiece_serials, total, limit))
        return [{'id': row_id, 'serial_number': serial, 'workpiece_serial': serial}
                for serial, count in [('small', 2), ('fits', 3)] for row_id in range(1, count + 1)], total

    monkeypatch.setattr(source, 'jobs', jobs)
    service = WeldingService(welding_settings(project_root=tmp_path), source, snapshots=snapshots)
    selected = query()
    report = service.workpieces_page(selected)
    assert report['items'] == workpieces
    assert report['workpiece_jobs_limited'] is True
    assert 'workpiece_jobs' not in report
    assert jobs_read == [(('small', 'fits'), 5, 6)]

    source.down = True
    version = report['workpiece_snapshot_version']
    detail = service.workpiece_jobs_from_snapshot(selected, 'fits', version, 2, 2)
    assert detail['total'] == 3 and [job['id'] for job in detail['items']] == [3]
    assert detail['report_data']['data_as_of'] == report['meta']['report_data']['data_as_of']
    with pytest.raises(ValueError, match='未纳入明细快照'):
        service.workpiece_jobs_from_snapshot(selected, 'large', version, 1, 2)
    with pytest.raises(WorkpieceSnapshotChanged, match='当前工件不在这版报表'):
        service.workpiece_jobs_from_snapshot(selected, 'absent', version, 1, 2)
    assert len(jobs_read) == 1


def test_default_snapshot_queues_analysis_separately_and_uses_visible_version(configured, monkeypatch):
    _, _, queue, source, service = configured
    service.settings = replace(service.settings, llm_enabled=True)
    launched = []
    monkeypatch.setattr(service, 'analyze_report', lambda kind, selected, report, version: launched.append((kind, selected.start, version)))
    today = datetime.now(ZoneInfo(service.settings.weld_db_timezone)).date()
    selected = WeldingQuery(start=today, end=today)
    service.refresh_summary('page:jobs', selected.model_dump(mode='json'))
    assert launched == []
    owner = queue.acquire('worker:test-consumer', ttl=30)
    task = queue.claim_task(owner, analysis=True)
    assert task['kind'] == 'analysis_welding'
    service.refresh_analysis(date.fromisoformat(task['payload']['date']))
    assert launched == [('jobs', today, service.page('jobs', selected)['data_version'])]
    assert source.calls['jobs'] == 1


def test_welding_report_creation_and_worker_archive_are_isolated_by_line(configured, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.auth import require_admin
    from app.models.domain import AnalysisResult
    from app.modules.reports import routes
    from app.modules.reports.service import archived_report_path
    from tests.web_fixtures import embedded_app, replace_database_services

    cfg, _, _, source, _ = configured
    runtime = build_runtime(cfg, role='worker')
    context = database_context(runtime)
    line = context.lines['welding']
    pipeline = line.welding_pipeline
    line.service.repository = source
    pipeline.settings.ensure_runtime_dirs()
    monkeypatch.setattr(line.service, 'analyze_report', lambda kind, selected, report, version:
        AnalysisResult('success', '本次焊接分析结果', '', '', '', data_version=version))
    clone = embedded_app(cfg)
    clone.state.runtime.pdf_service = runtime.pdf_service
    replace_database_services(clone, lines=context.lines)
    clone.include_router(routes.router)
    clone.include_router(routes.view_router)
    clone.dependency_overrides[require_admin] = lambda: {'user_id': 'weld-admin', 'role': 'admin'}

    @clone.middleware('http')
    async def request_context(request, call_next):
        request.state.request_id = 'welding-archive'
        return await call_next(request)

    with TestClient(clone) as client:
        url = '/api/v1/reports?device_id=welding'
        body = {'report_type': 'welding', 'period_start': '2026-10-01', 'period_end': '2026-10-02',
                'parameters': {'device_no': 0, 'project_no': 'P01'}}
        assert client.post(url, json={**body, 'report_type': 'workshop'}).status_code == 403
        assert client.post(url, json={**body, 'parameters': {'comprehensive_devices': 'other'}}).status_code == 422
        response = client.post(url, json=body)
        assert response.status_code == 202, response.text
        queued = response.json()['data']
        worker = WorkerProcess(cfg, runtime)
        worker.owner = runtime.coordination.acquire(worker.lease_name, ttl=30)
        try:
            with worker.scope():
                job = pipeline.metadata.claim_next_job(datetime.now(ZoneInfo(cfg.timezone)).isoformat())
                worker._welding_pipeline('welding').run(job, cancellation_check=lambda: False)
            result = client.get(queued['status_url'])
            assert result.status_code == 200 and result.json()['data']['status'] == 'completed'
            archived = result.json()['data']
            assert archived['ai_status'] == 'success'
            assert archived['period_end'] == body['period_end']
            assert client.get(archived['view_url']).status_code == 200
            html = client.get(archived['download_url']).text
            assert '本次焊接分析结果' in html and '等待时长' in html
            assert '项目：P01' in html and '设备：0' in html
            assert '<th>设备号</th>' in html
            pdf = client.get(archived['download_url'] + '&format=pdf')
            assert pdf.status_code == 200 and pdf.headers['content-type'] == 'application/pdf'
            assert pdf.content.startswith(b'%PDF-')
            assert client.get(url).json()['data']['total'] == 1
            assert client.get(queued['status_url'].replace('device_id=welding', 'device_id=Cutter01')).status_code == 404
            stored = pipeline.metadata.get_job(queued['report_id'])
            assert archived_report_path(cfg.reports_dir, stored, verify_hash=True).exists()
        finally:
            worker.stop()

from dataclasses import replace
from datetime import date

import pytest

from app.database.mysql import MySqlUnavailable
from app.modules.reports.snapshots import SnapshotRefreshBusy
from app.modules.welding.models import WeldingQuery
from app.modules.welding.repository import (
    JOB_FIELDS,
    PART_FIELDS,
    WeldingRepository,
    job_rows,
)
from app.modules.welding.service import (
    JOB_SNAPSHOT_LIMIT,
    WeldingService,
    WorkpieceSnapshotChanged,
)
from tests.unit.test_welding_statistics_cache import aggregate_groups as aggregate_groups
from tests.welding_snapshot_fixtures import configured as configured
from tests.welding_snapshot_fixtures import (
    query,
)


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


@pytest.mark.parametrize('kind, sort_by', [('equipment', 'time'), ('equipment', 'length'), ('daily', 'length')])
@pytest.mark.parametrize('descending', [False, True])
def test_snapshot_sort_and_paging_match_live_aggregates(configured, aggregate_groups, kind, sort_by, descending):
    cfg, snapshots, _, source, service = configured
    daily, equipment = aggregate_groups
    source.daily_rows = list(reversed(daily))
    source.equipment_rows = list(reversed(equipment))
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


@pytest.mark.parametrize('kind', ['daily', 'jobs', 'parts', 'equipment'])
def test_every_page_reads_one_coherent_snapshot_and_refreshes_only_its_own_statistics(configured, kind):
    cfg, snapshots, queue, source, service = configured
    selected = query(page=2, page_size=1, device_no=0, state=0 if kind in ('jobs', 'parts') else None)
    with pytest.raises(SnapshotRefreshBusy):
        service.page(kind, selected)
    assert not source.calls
    owner = queue.acquire('worker:test-consumer', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    service.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
    queue.finish_task(task, owner)
    first = service.page(kind, selected)
    assert task['payload']['report_type'] == f"page:{'daily' if kind == 'equipment' else kind}"
    assert source.calls['part_statistics'] == int(kind == 'parts')
    assert source.calls['speed_distribution'] == int(kind == 'jobs')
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


def test_daily_equipment_paging_and_sort_share_one_coherent_snapshot(configured, caplog):
    cfg, snapshots, queue, source, service = configured
    caplog.set_level('INFO')
    source.daily_rows = [
        {'production_date': f'2026-10-0{i}', 'weld_length_m': length, 'job_count': 1} for i, length in [(1, 4), (2, 2), (3, 6)]]
    source.equipment_rows = [
        {'device_no': i, 'robot_no': 0, 'weld_length_m': length, 'job_count': 1} for i, length in [(0, 4), (1, 2), (2, 6)]]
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


def test_workpiece_snapshot_keeps_complete_details_within_page_budget(configured, monkeypatch):
    monkeypatch.setattr('app.modules.welding.service.WORKPIECE_PAGE_JOB_BUDGET', 5)
    cfg, snapshots, _, source, _ = configured
    workpieces = [{'serial_number': serial, 'job_count': count}
                  for serial, count in [('large', 100_000), ('skipped', 4), ('fits', 3), ('small', 2)]]
    source.workpiece_rows = workpieces
    source.workpiece_job_rows = [
        {'id': row_id, 'serial_number': serial, 'workpiece_serial': serial}
        for serial, count in [('small', 2), ('fits', 3)] for row_id in range(1, count + 1)
    ]
    service = WeldingService(cfg, source, snapshots=snapshots)
    selected = query()
    report = service.workpieces_page(selected)
    assert report['items'] == workpieces
    assert report['workpiece_jobs_limited'] is True
    assert 'workpiece_jobs' not in report
    assert source.workpiece_reads == [(('small', 'fits'), 5, 6)]

    source.down = True
    version = report['workpiece_snapshot_version']
    detail = service.workpiece_jobs_from_snapshot(selected, 'fits', version, 2, 2)
    assert detail['total'] == 3 and [job['id'] for job in detail['items']] == [3]
    assert detail['report_data']['data_as_of'] == report['meta']['report_data']['data_as_of']
    with pytest.raises(ValueError, match='未纳入明细快照'):
        service.workpiece_jobs_from_snapshot(selected, 'large', version, 1, 2)
    with pytest.raises(WorkpieceSnapshotChanged, match='当前工件不在这版报表'):
        service.workpiece_jobs_from_snapshot(selected, 'absent', version, 1, 2)
    assert len(source.workpiece_reads) == 1

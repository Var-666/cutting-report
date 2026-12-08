import logging
from dataclasses import replace

import pytest

from app.database.mysql import MySqlUnavailable
from app.modules.reports.snapshots import SnapshotRefreshRejected
from app.modules.welding.service import WeldingService
from tests.welding_snapshot_fixtures import (
    Source,
    expire,
    query,
)
from tests.welding_snapshot_fixtures import configured as configured


def test_welding_report_distinguishes_zero_activity_from_unusable_source_records(configured, caplog):
    _, _, _, source, service = configured
    caplog.set_level(logging.INFO, logger='app.services.welding_service')
    source.count = 0
    assert service._read_report('daily', query(), mode='snapshot')['summary']['job_count'] == 0
    source.invalid_rows = 4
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


def test_page_queue_rejection_is_distinct_from_preparation_and_retains_available_data(configured):
    _, _, queue, source, service = configured
    for index in range(64):
        assert queue.request_snapshot_refresh('welding', {
            'report_type': 'page:daily', 'query': {'page': index}, 'source_fingerprint': 'fixture',
        })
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

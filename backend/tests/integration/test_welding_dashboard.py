from dataclasses import replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.database.mysql import MySqlUnavailable
from app.modules.reports.snapshots import SnapshotRefreshBusy
from app.modules.welding.models import WeldingQuery
from app.modules.welding.repository import JOB_FIELDS, WeldingRepository
from app.modules.welding.service import (
    WeldingService,
)
from tests.welding_snapshot_fixtures import configured as configured
from tests.welding_snapshot_fixtures import (
    expire,
    query,
)


def test_precomputed_dashboard_opens_no_mysql_and_does_not_compute_part_statistics(configured):
    cfg, snapshots, queue, source, service = configured
    payload, _ = service.refresh_plan()[0]
    assert payload['report_type'] == 'dashboard'
    service.refresh_summary(payload['report_type'], payload['query'])
    assert source.calls['part_statistics'] == 0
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

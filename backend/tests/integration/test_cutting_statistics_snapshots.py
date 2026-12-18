from fastapi import FastAPI
from tests.runtime_factories import install_runtime
from tests.web_fixtures import request_for
from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.modules.cutting.report_reads import statistics_page
from tests.cutting_snapshot_fixtures import configured as configured, forbid_source_reads
from tests.verified_role_fixtures import current_services
from app.modules.reports.snapshots import SnapshotRefreshBusy


@pytest.mark.parametrize('kind', ['leadership', 'leadership-range', 'equipment', 'workshop:source',
                                 'energy:day', 'energy:tasks', 'energy:range', 'energy:month', 'energy:monthly-range'])
def test_cutting_and_energy_pages_share_background_reads_and_persistent_results(configured, monkeypatch, kind):
    runtime, provider = configured
    today = datetime.now(ZoneInfo(provider.settings.timezone)).date()
    query = {'report_month': today} if kind in ('leadership', 'energy:month') else {'start': today, 'end': today}
    for _ in range(2):
        with pytest.raises(SnapshotRefreshBusy):
            provider.fetch_summary(kind, query)
    assert runtime.coordination.task_counts() == {'pending': 1}
    owner = runtime.coordination.acquire('worker:test-statistics', ttl=30)
    task = runtime.coordination.claim_task(owner, analysis=False)
    provider.refresh_summary(kind, task['payload']['query'], requested_at=task['created_at'])
    runtime.coordination.finish_task(task, owner)
    first = provider.page(kind, query)
    assert first['meta']['report_data']['refreshing'] is False
    assert first['meta']['report_data']['line_id'] == 'Cutter01'
    forbid_source_reads(provider, monkeypatch)
    cached = provider.page(kind, query)
    assert cached['meta']['report_data']['source'] == 'cache'
    assert cached == {**first, 'meta': {'report_data': {**first['meta']['report_data'], 'source': 'cache'}}}
    if kind == 'workshop:source':
        bundle, meta = provider.workshop_source(today, today)
        assert isinstance(bundle.workshop_records, list)
        assert meta['data_as_of'] == first['meta']['report_data']['data_as_of']
    if kind == 'leadership':
        assert date.fromisoformat(first['report_month']).day == 1


def test_cutting_http_reader_reports_cold_preparation_instead_of_zero(configured):
    from fastapi import HTTPException
    runtime, _ = configured
    app = FastAPI()
    install_runtime(app, runtime)
    request = request_for(app, request_id='cache', headers={'X-Production-Line': 'Cutter01'},
                          params={'device_id': 'Cutter01'})
    with pytest.raises(HTTPException) as error:
        statistics_page(request, 'leadership', {'report_month': date(2026, 11, 1)})
    assert error.value.status_code == 503
    assert error.value.headers['X-Report-Error'] == 'snapshot_refresh_busy'


def test_workshop_overlays_current_confirmations_without_refreshing_the_source(configured, state_database, monkeypatch):
    from app.modules.cutting.workshop import WorkshopService
    _, provider = configured
    selected = date(2026, 11, 19)
    provider.refresh_summary('workshop:source', {'report_date': selected})
    bundle, _ = provider.workshop_source(selected, selected)
    assert bundle.workshop_records
    from app.database.users import UserRepository
    now = '2026-11-19T10:00:00+08:00'
    user = UserRepository(state_database).upsert_external_worker(
        external_id='worker', display_name='工人', company_no='001', group_no='G1', now=now)
    ranges = provider.pipeline.range_service
    service = WorkshopService(None, None, provider.settings, range_report_service=ranges, report_provider=provider)
    def read():
        return service.list_range_tasks(selected, selected, None, 'all', 1, 100)
    first = read()
    assert first['confirmed_count'] == 0
    task = bundle.workshop_records[0].task_id
    ranges.confirmations.confirm_task(task_id=task, user=user, now=now)
    forbid_source_reads(provider, monkeypatch)
    updated = read()
    assert updated['confirmed_count'] == 1
    assert updated['meta']['report_data']['data_as_of'] == first['meta']['report_data']['data_as_of']


def test_energy_changes_invalidate_overlapping_views_without_touching_other_scopes(configured):
    from datetime import timedelta, timezone
    from app.modules.reports.snapshot_repository import ReportSnapshot, fingerprint
    _, provider = configured
    selected = date(2026, 11, 19)
    now = datetime.now(timezone.utc)
    current = provider._snapshot_key('energy:day', provider._query('energy:day', {'report_date': selected}))
    previous = provider._snapshot_key('energy:day', provider._query('energy:day', {'report_date': date(2026, 10, 1)}))
    month = provider._snapshot_key('energy:month', provider._query('energy:month', {'report_month': selected}))
    other = replace(current, line_id='Cutter02')
    changed_source = replace(current, source_fingerprint='another-source')
    payload = {'value': 7}
    repo = provider.snapshot_service.repository
    for key in (current, previous, month, other, changed_source):
        repo.save(ReportSnapshot(key, payload, fingerprint(payload), now, now, now + timedelta(seconds=600)))
    provider.page('energy:day', {'report_date': selected})
    provider.invalidate_energy(selected, selected)
    for key in (current, month):
        result = repo.get(key)
        assert result.expires_at < result.refreshed_at
    for key in (previous, other, changed_source):
        assert repo.get(key).expires_at > now
    stale = provider.page('energy:day', {'report_date': selected})
    assert stale['meta']['report_data']['stale'] and stale['meta']['report_data']['refreshing']
    assert stale['meta']['report_data']['data_as_of'] == now.isoformat()


def test_legacy_periodic_jobs_reuse_the_same_snapshots_as_default_prewarming(configured, monkeypatch):
    from time import time
    runtime, provider = configured
    submitted = time() - 1
    today = datetime.now(ZoneInfo(provider.settings.timezone)).date()
    snapshots = provider.snapshot_service.repository
    saved = {}
    for kind, query in [('leadership', {'report_month': today}), ('workshop:source', {'report_date': today}),
                        ('energy:tasks', {'report_date': today})]:
        provider.refresh_summary(kind, query, requested_at=submitted)
        key = provider._snapshot_key(kind, provider._query(kind, query))
        saved[kind] = (key, snapshots.get(key))
    forbid_source_reads(provider, monkeypatch)
    current = current_services(runtime).lines['Cutter01'].cutting()
    current.leadership_refresh_worker.refresh(today.replace(day=1), False, requested_at=submitted)
    current.current_report_refresh_worker._refresh_workshop(today, requested_at=submitted)
    current.current_report_refresh_worker._refresh_equipment(today, requested_at=submitted)
    for key, snapshot in saved.values():
        assert snapshot is not None and snapshots.get(key) == snapshot


def test_energy_snapshot_cannot_hide_cross_day_finalization(configured, monkeypatch):
    from datetime import timedelta, timezone
    from app.modules.reports.snapshot_repository import ReportSnapshot, fingerprint
    _, provider = configured
    zone = ZoneInfo(provider.settings.timezone)
    now = datetime.now(zone)
    yesterday = now.date() - timedelta(days=1)
    completed = datetime.combine(yesterday, datetime.max.time(), tzinfo=zone)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (midnight + timedelta(minutes=1)).astimezone(tz or timezone.utc)
    monkeypatch.setattr('app.modules.reports.snapshots.datetime', Clock)
    key = provider._snapshot_key('energy:day', provider._query('energy:day', {'report_date': yesterday}))
    payload = {'is_today': True, 'value': 7}
    provider.snapshot_service.repository.save(ReportSnapshot(key, payload, fingerprint(payload), completed, completed,
        completed + timedelta(days=1)))
    forbid_source_reads(provider, monkeypatch)
    result = provider.page('energy:day', {'report_date': yesterday})
    assert result['value'] == 7
    assert result['meta']['report_data']['stale'] and result['meta']['report_data']['refreshing']
    assert datetime.fromisoformat(result['meta']['report_data']['expires_at']) == midnight
    assert provider.snapshot_service.coordination.task_counts() == {'pending': 1}


@pytest.mark.parametrize('configured', [True], indirect=True)
@pytest.mark.parametrize('kind', ['energy:day', 'energy:tasks', 'energy:range', 'equipment'])
def test_energy_source_outages_do_not_replace_successful_statistics(configured, kind):
    from datetime import timedelta, timezone
    from app.modules.reports.snapshot_repository import ReportSnapshot, fingerprint
    runtime, provider = configured
    selected = date(2026, 11, 19)
    query = {'report_date': selected}
    key = provider._snapshot_key(kind, provider._query(kind, query))
    now = datetime.now(timezone.utc)
    payload = {'retained': 7}
    snapshots = provider.snapshot_service.repository
    snapshots.save(ReportSnapshot(key, payload, fingerprint(payload), now, now, now + timedelta(seconds=600)))
    assert provider.page(kind, query, force=True)['retained'] == 7
    queue = runtime.coordination
    owner = queue.acquire('worker:test-outage', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    with pytest.raises(ConnectionError):
        provider.refresh_summary(kind, task['payload']['query'], requested_at=task['created_at'])
    assert provider.pipeline.energy_period_service.client.calls
    queue.finish_task(task, owner, 'ConnectionError')
    retained = provider.page(kind, query)
    assert retained['retained'] == 7
    assert retained['meta']['report_data']['refresh_failed']
    assert retained['meta']['report_data']['data_as_of'] == now.isoformat()
    assert snapshots.get(key).payload == payload


@pytest.mark.parametrize('path,kind,rows,expected', [
    ('options/projects?report_date=', 'options:projects', [{'project_code': 'P1'}], {'items': ['P1']}),
    ('options/ships?project_code=P1&report_date=', 'options:ships', [{'project_name': 'P1'}], {'items': ['P1']}),
    ('workshop/latest-date?on_or_before=', 'workshop:latest-date', [{'latest_date': date(2026, 9, 1)}],
     {'report_date': '2026-09-01'}),
    ('workshop/latest-date?on_or_before=', 'workshop:latest-date', [], {'report_date': None}),
])
def test_cutting_lookup_routes_queue_once_and_reuse_the_exact_scope(configured, monkeypatch, path, kind, rows, expected):
    from fastapi.testclient import TestClient
    from app.api.auth import require_admin, require_user
    from app.modules.cutting import options_routes, workshop_routes
    from tests.web_fixtures import embedded_app

    runtime, provider = configured
    app = embedded_app(provider.settings)
    install_runtime(app, runtime)
    app.include_router(options_routes.router)
    app.include_router(workshop_routes.router)
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
    app.dependency_overrides[require_user] = lambda: {'role': 'worker'}

    @app.middleware('http')
    async def identify(request, call_next):
        request.state.request_id = 'lookup'
        return await call_next(request)

    reads = []
    monkeypatch.setattr(provider.pipeline.query_service.repository.client, 'fetch_all',
                        lambda sql, params: reads.append(params) or rows)
    endpoint = '/api/v1/' + path + '2026-09-02&device_id=Cutter01'
    queue = runtime.coordination
    owner = queue.acquire('worker:lookup', ttl=30)
    with TestClient(app) as client:
        for _ in range(2):
            response = client.get(endpoint)
            assert response.status_code == 503 and response.headers['X-Report-Error'] == 'snapshot_refresh_busy'
        assert reads == [] and queue.task_counts() == {'pending': 1}
        task = queue.claim_task(owner, analysis=False)
        assert task['payload']['report_type'] == kind
        provider.refresh_summary(kind, task['payload']['query'], requested_at=task['created_at'])
        assert queue.finish_task(task, owner)
        assert len(reads) == 1
        if kind == 'options:ships':
            assert reads[0][-2:] == ('P1', 'P1')
        forbid_source_reads(provider, monkeypatch)
        for source in ('snapshot', 'cache'):
            data = client.get(endpoint).json()['data']
            meta = data.pop('meta')['report_data']
            assert data == expected
            assert meta['source'] == source and not meta['refreshing']
        assert client.get(endpoint + '&refresh=true').json()['data']['meta']['report_data']['refreshing']
        assert client.get(endpoint.replace('09-02', '09-03')).status_code == 503
        if kind == 'options:ships':
            assert client.get(endpoint.replace('P1', 'P2')).status_code == 503
            assert client.get(endpoint.replace('project_code=P1&', '')).status_code == 503


def test_failed_bm_lookup_retains_ship_options_and_does_not_block_projects(configured, monkeypatch):
    from types import SimpleNamespace
    from app.database.bm_projects import BmProjectRepository
    from app.services.ship_name_service import ShipNameService

    runtime, provider = configured
    service = provider.pipeline.query_service
    monkeypatch.setattr(service.repository.client, 'fetch_all',
                        lambda *_: [{'project_name': 'P1', 'project_code': 'P1'}])
    offline = False

    def read_names(sql, params):
        if offline:
            raise ConnectionError('unavailable')
        return [{'project_number': 'P1', 'ship_name': 'Ship 1'}]

    service.ship_names = ShipNameService(BmProjectRepository(SimpleNamespace(fetch_all=read_names)), cache_seconds=600)
    query = {'report_date': date(2026, 9, 2)}
    provider.refresh_summary('options:ships', query)
    first = provider.page('options:ships', query, force=True)
    assert first['items'] == ['Ship 1']
    offline = True
    queue = runtime.coordination
    owner = queue.acquire('worker:bm', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    with pytest.raises(ConnectionError):
        provider.refresh_summary('options:ships', task['payload']['query'], requested_at=task['created_at'])
    assert queue.finish_task(task, owner, error='ConnectionError')
    retained = provider.page('options:ships', query)
    assert retained['items'] == first['items']
    assert retained['meta']['report_data']['refresh_failed']
    assert retained['meta']['report_data']['refreshed_at'] == first['meta']['report_data']['refreshed_at']
    provider.refresh_summary('options:projects', query)
    assert provider.page('options:projects', query)['items'] == ['P1']


def test_current_refresh_publishes_latest_date_once_for_workers(configured, monkeypatch):
    from time import time
    from datetime import timedelta

    runtime, provider = configured
    today = datetime.now(ZoneInfo(provider.settings.timezone)).date()
    latest = today - timedelta(days=1)
    client = provider.pipeline.query_service.repository.client
    others = client.fetch_all
    reads = []

    def read(sql, params):
        if len(params) == 2:
            reads.append(params)
            return [{'latest_date': latest}]
        return others(sql, params)

    monkeypatch.setattr(client, 'fetch_all', read)
    worker = current_services(runtime).lines['Cutter01'].cutting().current_report_refresh_worker
    submitted = time()
    worker.run_once(today, requested_at=submitted)
    assert reads == [(provider.settings.report_machine_no, today)]
    forbid_source_reads(provider, monkeypatch)
    assert provider.page('workshop:latest-date', {'report_date': today})['report_date'] == latest.isoformat()
    assert provider.page('workshop:source', {'report_date': latest})['meta']['report_data']['source'] == 'snapshot'
    provider.refresh_summary('workshop:latest-date', {'report_date': today}, requested_at=submitted)

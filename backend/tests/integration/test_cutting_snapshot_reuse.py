from datetime import date
from time import time
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from app.database.bm_projects import BmProjectRepository
from app.database.users import UserRepository
from app.models.workshop_requests import ConfirmTaskRequest
from app.modules.cutting.analysis_routes import AnalysisRequest, analyze_report
from app.modules.cutting.workshop import WorkshopService
from app.services.ship_name_service import ShipNameService
from tests.analysis_fakes import model_analysis
from tests.cutting_snapshot_fixtures import configured as configured, forbid_source_reads
from tests.verified_role_fixtures import current_services
from tests.web_fixtures import cutting_request


DAY = date(2026, 8, 18)


def prepare(runtime, provider):
    queue = runtime.coordination
    owner = queue.acquire('worker:test-preparation', ttl=60)
    tasks = []
    while task := queue.claim_task(owner, analysis=False):
        payload = task['payload']
        tasks.append(payload['report_type'])
        provider.refresh_summary(payload['report_type'], payload['query'], requested_at=task['created_at'])
        assert queue.finish_task(task, owner)
    return tasks


@pytest.mark.parametrize('configured', ['analysis'], indirect=True)
@pytest.mark.parametrize('kind, ranged, expected', [
    ('leadership', False, ['leadership', 'leadership:source']),
    ('leadership', True, ['leadership', 'leadership-range']),
    ('workshop', True, ['workshop:source'] * 3),
    ('equipment', True, ['energy:range', 'energy:monthly-range', 'equipment:source', 'equipment:source']),
    ('equipment', False, ['energy:tasks', 'energy:monthly-range', 'equipment:source', 'equipment:source']),
])
def test_analysis_queues_all_inputs_and_reuses_them_with_sources_offline(configured, monkeypatch, kind, ranged, expected):
    runtime, provider = configured
    device = current_services(runtime).lines['Cutter01'].cutting()
    request = cutting_request(device)
    calls = []

    def model(report_type, context):
        calls.append(report_type)
        return model_analysis(report_type, context)

    monkeypatch.setattr(device.report_analysis_service.llm, 'analyze_context', model)
    payload = AnalysisRequest(report_type=kind, report_date=DAY, period_start=DAY if ranged else None,
                              period_end=DAY if ranged else None, force=True)
    with monkeypatch.context() as blocked:
        forbid_source_reads(provider, blocked)
        for _ in range(2):
            with pytest.raises(HTTPException) as busy:
                analyze_report(payload, request)
            assert busy.value.status_code == 503 and busy.value.headers['X-Report-Error'] == 'snapshot_refresh_busy'
        assert calls == []
    assert sorted(prepare(runtime, provider)) == sorted(expected)
    forbid_source_reads(provider, monkeypatch)
    if kind == 'leadership' and ranged:
        page = provider.page('leadership-range', {'report_date': DAY})
        assert '_analysis_records' not in page and page['comparison_total'] is not None
    result = analyze_report(payload, request)['data']
    assert result['data_version'] and calls == [kind]
    with pytest.raises(HTTPException) as mismatch:
        analyze_report(payload.model_copy(update={'data_version': '0' * 64 + '.' + '0' * 64}), request)
    assert mismatch.value.status_code == 409 and calls == [kind]
    if not ranged or kind == 'workshop':
        device.handle_background('analysis_' + kind, {'date': DAY.isoformat()})
        assert calls == [kind, kind]


def test_disabled_analysis_does_not_queue_or_read_data(configured, monkeypatch):
    runtime, provider = configured
    request = cutting_request(current_services(runtime).lines['Cutter01'].cutting())
    forbid_source_reads(provider, monkeypatch)
    for kind in ('workshop', 'leadership', 'equipment'):
        with pytest.raises(HTTPException) as disabled:
            analyze_report(AnalysisRequest(report_type=kind, report_date=DAY), request)
        assert disabled.value.status_code == 503 and 'X-Report-Error' not in disabled.value.headers
    assert runtime.coordination.task_counts() == {}


@pytest.mark.parametrize('first,second', [('equipment', 'energy:tasks'), ('energy:tasks', 'equipment')])
def test_equipment_and_task_energy_share_only_production_rows_in_one_round(configured, monkeypatch, first, second):
    _, provider = configured
    query = {'report_date': DAY}
    submitted = time()
    client = provider.pipeline.query_service.repository.client
    reads = []
    fetch = client.fetch_all

    def read(sql, parameters):
        reads.append(parameters)
        return fetch(sql, parameters)

    monkeypatch.setattr(client, 'fetch_all', read)
    provider.refresh_summary(first, query, requested_at=submitted)
    provider.refresh_summary(second, query, requested_at=submitted)
    assert len(reads) == 1
    for kind in (first, second):
        assert provider.page(kind, query)['records'][0]['task_id'] == 'one'
    provider.refresh_summary(second, query)
    assert len(reads) == 2


def test_workshop_warmup_and_worker_poll_never_query_live_sql_or_bm(configured, monkeypatch, state_database):
    runtime, provider = configured
    device = current_services(runtime).lines['Cutter01'].cutting()
    user = UserRepository(state_database).upsert_external_worker(
        external_id='poll', display_name='工人', company_no='001', group_no='G1', now='2026-08-18T10:00:00+08:00')
    calls = []

    def names(sql, parameters):
        calls.append(parameters)
        return [{'project_number': 'P1', 'ship_name': 'Ship 1'}]

    device.query_service.ship_names = ShipNameService(BmProjectRepository(SimpleNamespace(fetch_all=names)), cache_seconds=0)
    service = WorkshopService(device.workshop, device.confirmations, device.settings, query_service=device.query_service,
                              report_provider=provider)

    def tasks(warmup=False):
        return service.list_tasks(DAY, None, 'all', 'worker', 1, 10, warmup, user)

    with monkeypatch.context() as blocked:
        forbid_source_reads(provider, blocked)
        assert tasks(True)['report'] is None and not calls
    assert prepare(runtime, provider) == ['workshop:source']
    assert len(calls) == 1
    forbid_source_reads(provider, monkeypatch)
    assert tasks(True)['report'] is None
    report = service.generate_daily_report(ConfirmTaskRequest(report_date=DAY), user)
    assert report['item_count'] == 1
    for _ in range(2):
        item = tasks()['items'][0]
        assert item['ship_no'] == 'Ship 1' and not item['confirmed_by']
    assert len(calls) == 1

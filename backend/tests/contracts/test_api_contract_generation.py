"""Exercise published HTTP responses and schema generation."""

from tests.runtime_factories import make_device_runtime, make_pipeline_stub
from tests.web_fixtures import database_services, replace_database_services
from tests.line_fixtures import as_line_services, runtime_line
from pathlib import Path
import importlib.util

import pytest

from tests.dispatch_fixtures import dispatch_service as _service


def test_alarm_contract_export_has_typed_json_responses_and_no_database_side_effects(tmp_path, monkeypatch):
    from psycopg_pool import ConnectionPool
    def forbidden(*args, **kwargs):
        raise AssertionError("Schema export must not access databases")
    monkeypatch.setattr(ConnectionPool, "open", forbidden)
    monkeypatch.setattr(ConnectionPool, "getconn", forbidden)
    path = Path(__file__).resolve().parents[3] / 'scripts/export_api_contracts.py'
    spec = importlib.util.spec_from_file_location('export_api_contracts', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    schema = module.api_schema()
    for url, methods in schema['paths'].items():
        for method, operation in methods.items():
            if method not in {'get', 'post', 'put', 'delete'} or '/pdf' in url or url.endswith('/view'):
                continue
            success = next(value for code, value in operation['responses'].items() if code.startswith('2'))
            if 'application/json' not in success.get('content', {}):
                continue
            assert '$ref' in success['content']['application/json']['schema'], url
    assert 'AlarmIncidentPage' in schema['components']['schemas']
    assert 'WorkshopResult' in schema['components']['schemas']
    assert 'CuttingDispatch' in schema['components']['schemas']
    query = schema['paths']['/api/v1/welding/jobs']['get']['parameters']
    assert {item['name'] for item in query if item.get('required')} == {'start', 'end'}
    assert not schema['components']['schemas']['ConfigurationDiagnostics']['properties']['items'] == {}
    assert schema['components']['schemas']['LeadershipPeriodRecord']['properties']['cut_length_m']['type'] == 'number'
    download = schema['paths']['/api/v1/welding/export']['get']['responses']['200']['content']
    assert set(download) == {'text/csv', 'text/html', 'application/pdf'}


@pytest.fixture
def contract_http(tmp_path, postgres_state):
    from tests.web_fixtures import embedded_app
    from fastapi.testclient import TestClient
    from app.modules.alarms import routes as alarms
    from app.modules.automation import routes as automation
    from app.api import configuration, database
    from app.modules.reports import routes as reports
    from app.modules.cutting import analysis_routes as analysis
    from app.modules.cutting import leadership_routes as leadership, equipment_routes as equipment
    from app.modules.energy import routes as energy
    from app.api.auth import require_admin
    from tests.line_fixtures import configuration as line_configuration
    from tests.verified_role_fixtures import build_domain_runtime

    from tests.postgres_fixtures import state_settings
    runtime = build_domain_runtime(state_settings(line_configuration(tmp_path), postgres_state), role='web')
    admin = runtime.users.bootstrap_admin(username='contract-admin', display_name='管理员',
        password='test-password', now='2026-11-02T10:00:00+08:00')
    app = embedded_app(runtime.database_runtime.current_context.settings)
    app.state.runtime = runtime
    app.dependency_overrides[require_admin] = lambda: admin
    for router in (database.router, alarms.router, automation.router, configuration.router, leadership.router, equipment.router, energy.router, reports.router, analysis.router):
        app.include_router(router)

    @app.middleware('http')
    async def context(request, call_next):
        request.state.request_id = 'configuration-contract'
        return await call_next(request)

    with TestClient(app) as client:
        yield client


def check_contract(response, model):
    from app.models.contracts import ApiEnvelope
    assert response.status_code in (200, 201, 202), response.text
    raw = response.json()
    contract = ApiEnvelope[model].model_validate(raw)
    assert contract.model_dump(mode='json', exclude_unset=True) == raw
    return raw['data']


def test_alarm_report_switch_persists_and_refreshes_cutters_at_operation_boundaries(contract_http):
    from app.models.configuration_contracts import AlarmReportConfiguration
    from tests.admin_configuration_fixtures import observe

    client = contract_http
    runtime = client.app.state.runtime
    path = '/api/v1/configuration/alarm-reports'
    assert check_contract(client.get(path), AlarmReportConfiguration) == {'enabled': True}
    assert client.put(path, json={'enabled': 'false'}).status_code == 422
    with runtime.configuration_runtime.acquire() as held:
        for enabled in (False, True):
            saved = client.put(path, json={'enabled': enabled})
            assert check_contract(saved, AlarmReportConfiguration) == {'enabled': enabled}
            assert check_contract(client.get(path), AlarmReportConfiguration) == {'enabled': enabled}
            current = observe(runtime)
            for key in ('Cutter01', 'Cutter02'):
                monitor = current.lines[key].cutting().alarm_monitor_service
                assert monitor.settings.alarm_report_enabled is enabled
                assert held.services.lines[key].cutting().alarm_monitor_service.settings.alarm_report_enabled is True


def test_delete_completed_alarm_report_is_device_scoped_and_keeps_incidents(contract_http):
    from datetime import datetime
    from tests.alarm_fixtures import TZ, alarm

    client = contract_http
    runtime = client.app.state.runtime
    device = runtime.database_runtime.current_context.lines['Cutter01'].cutting()
    repo = device.alarm_repository
    now = datetime(2026, 10, 7, 9, tzinfo=TZ)
    repo.initialize()
    repo.ingest([{**alarm(1, start_time='2026-10-07 08:00:00'), 'machine_no': 'Cutter01'}],
                now=now, cursor=1, debounce_minutes=10)
    incident = repo.reports.list_unreported_incidents()[0]
    repo.reports.reserve_report(proposed_report_id='r1', emission_key='key', machine_no='Cutter01',
                                incident_ids=[incident['incident_id']], now=now.isoformat())
    path = '/api/v1/alarms/reports/r1'
    params = {'device_id': 'Cutter01'}
    assert client.delete(path, params=params).status_code == 404
    folder = device.settings.reports_dir / 'alarms'
    folder.mkdir(parents=True, exist_ok=True)
    for name in ('r1.pdf', 'r1.html', 'other.pdf'):
        (folder / name).write_bytes(b'test')
    repo.reports.complete_report('r1', analysis={}, html_relative_path='alarms/r1.html',
                                 pdf_relative_path='alarms/r1.pdf', pdf_filename='r1.pdf', file_size=4,
                                 sha256='test', model_status='model', completed_at=now.isoformat())
    assert client.delete(path, params={'device_id': 'Cutter02'}).status_code == 404
    assert client.get(path + '/pdf', params=params).content == b'test'
    assert check_contract(client.delete(path, params=params), bool) is True
    assert client.get(path + '/view', params=params).status_code == 404
    assert {file.name for file in folder.iterdir()} == {'other.pdf'}
    assert not repo.reports.list_reports() and not repo.reports.list_unreported_incidents()
    assert repo.list_incidents(None)[0]['status'] == 'open'
    assert not runtime.retention_service.has_pending_file_deletions()


def test_configuration_and_automation_documented_responses_match_http_payloads(contract_http):
    from app.models.contracts import Items, Page
    from app.models.configuration_contracts import DatabaseConfiguration, DatabaseStatus, ConfigurationSaved, ConfigurationDiagnostics, LlmConfiguration
    from app.modules.automation.contracts import AutomationConfiguration, AutomationStatus, AutomationSchedule, EmailDelivery, ScheduledRun
    client = contract_http
    check_contract(client.get('/api/v1/database/status'), DatabaseStatus)
    check_contract(client.get('/api/v1/database/configuration'), DatabaseConfiguration)
    check_contract(client.put('/api/v1/database/configuration', json={
        'data_source_mode': 'demo', 'production': {}, 'worker': {}, 'file': {},
    }), ConfigurationSaved)
    check_contract(client.get('/api/v1/automation/configuration'), AutomationConfiguration)
    check_contract(client.put('/api/v1/automation/configuration', json={'smtp_enabled': False}), ConfigurationSaved)
    check_contract(client.get('/api/v1/automation/status'), AutomationStatus)
    schedule = check_contract(client.post('/api/v1/automation/schedules', json={
        'device_id': 'Cutter01', 'name': '契约测试', 'report_type': 'workshop',
        'recipients': ['contract@example.com'],
    }), AutomationSchedule)
    check_contract(client.get('/api/v1/automation/schedules'), Items[AutomationSchedule])
    schedule_path = f"/api/v1/automation/schedules/{schedule['schedule_id']}"
    assert check_contract(client.patch(schedule_path, json={'enabled': False}), AutomationSchedule)['enabled'] is False
    assert check_contract(client.patch(schedule_path, json={'enabled': True}), AutomationSchedule)['enabled'] is True
    run = check_contract(client.post(f"/api/v1/automation/schedules/{schedule['schedule_id']}/run"), ScheduledRun)
    assert check_contract(client.get(f"/api/v1/automation/runs/{run['run_id']}"), ScheduledRun) == run
    assert client.get('/api/v1/automation/runs/missing').status_code == 404
    check_contract(client.get('/api/v1/automation/deliveries?page=1&page_size=5'), Page[EmailDelivery])
    check_contract(client.get('/api/v1/configuration/diagnostics'), ConfigurationDiagnostics)
    check_contract(client.get('/api/v1/configuration/llm'), LlmConfiguration)
    check_contract(client.put('/api/v1/configuration/llm', json={
        'enabled': False, 'base_url': 'https://maas-api.cmhk.com/v1', 'model': 'configured-model',
    }), LlmConfiguration)


def test_cutting_reports_and_state_dependent_job_responses_match_contracts(contract_http):
    from app.models.contracts import Page
    from app.models.report_contracts import LeadershipReport, ReportAccepted, ReportJob
    from app.modules.energy.contracts import EquipmentReport, TaskEnergyReport, EnergyRangeReport, EnergyPeriodReport, EnergyDayReport, EnergyMonthReport
    client = contract_http
    params = {'device_id': 'Cutter01'}
    for path, query, model in [
        ('leadership-report', {'report_month': '2026-08'}, LeadershipReport),
        ('leadership-report', {'start_date': '2026-08-18', 'end_date': '2026-08-20'}, LeadershipReport),
        ('equipment-report', {'report_date': '2026-08-18'}, EquipmentReport),
        ('energy-report/tasks', {'report_date': '2026-08-18'}, TaskEnergyReport),
        ('energy-report/range', {'start_date': '2026-08-18', 'end_date': '2026-08-20'}, EnergyRangeReport),
        ('energy-report/day', {'report_date': '2026-08-18'}, EnergyDayReport),
        ('energy-report/month', {'report_month': '2026-08'}, EnergyMonthReport),
        ('energy-report/monthly-range', {'start_date': '2026-08-01', 'end_date': '2026-08-20'}, EnergyPeriodReport),
    ]:
        response = client.get(f'/api/v1/{path}', params={**params, **query})
        assert response.status_code == 503 and response.headers['X-Report-Error'] == 'snapshot_refresh_busy'
        from tests.verified_role_fixtures import current_services
        from app.modules.reports.provider import report_provider
        runtime = client.app.state.runtime
        owner = runtime.coordination.acquire('worker:contract', ttl=30)
        task = runtime.coordination.claim_task(owner, analysis=False)
        provider = report_provider(current_services(runtime), task['device_id'])
        provider.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
        runtime.coordination.finish_task(task, owner)
        runtime.coordination.release('worker:contract', owner)
        check_contract(client.get(f'/api/v1/{path}', params={**params, **query}), model)
    accepted = check_contract(client.post('/api/v1/reports', params=params, json={
        'report_type': 'workshop', 'report_date': '2026-08-18',
    }), ReportAccepted)
    assert set(accepted) == {'report_id', 'status', 'status_url'}
    url = f"/api/v1/reports/{accepted['report_id']}/status"
    pending = check_contract(client.get(url, params=params), ReportJob)
    assert 'download_url' not in pending and pending['error'] is None
    metadata = client.app.state.runtime.database_runtime.current_context.lines['Cutter01'].service.metadata
    metadata.update_status(accepted['report_id'], status='failed', stage_message='契约测试失败状态')
    failed = check_contract(client.get(url, params=params), ReportJob)
    assert failed['error']['message'] == '契约测试失败状态'
    check_contract(client.get('/api/v1/reports', params=params), Page[ReportJob])


@pytest.mark.parametrize('file_type', [0, 1, '0', 'GEN', None])
def test_file_list_and_search_preserve_pdm_file_type(state_database, tmp_path, file_type):
    from tests.web_fixtures import embedded_app
    from fastapi.testclient import TestClient
    from app.modules.dispatch import routes as cutting
    from app.api.auth import require_user

    service, _, admin = _service(state_database, tmp_path)
    raw = service.pdm.files[0]
    raw['physical_file_type'] = file_type
    app = embedded_app(service.settings)
    app.include_router(cutting.router)
    replace_database_services(app, cutting_dispatch=service)
    app.dependency_overrides[require_user] = lambda: admin

    @app.middleware('http')
    async def context(request, call_next):
        request.state.request_id = 'pdm-file-type-contract'
        return await call_next(request)

    with TestClient(app) as client:
        files = client.get('/api/v1/cutting/files', params={
            'project_id': raw['project_id'], 'catalog_id': raw['catalog_id'], 'file_format': '.GEN',
        })
        assert files.status_code == 200, files.text
        assert files.json()['data']['file_formats'] == ['.gen']
        responses = [
            files,
            client.post('/api/v1/cutting/files/search', json={
                'filters': {'rules': [{'field': 'document_id', 'operator': 'eq', 'value': raw['document_id']}]},
            }),
        ]
        for response in responses:
            assert response.status_code == 200, response.text
            item = next(item for item in response.json()['data']['items'] if item['document_id'] == raw['document_id'])
            assert item['physical_file_type'] == file_type
            assert type(item['physical_file_type']) is type(file_type)


def test_http_response_validation_matches_workshop_and_dispatch_records(state_database, tmp_path):
    from datetime import datetime
    from decimal import Decimal
    from types import SimpleNamespace
    from tests.web_fixtures import embedded_app
    from fastapi.testclient import TestClient
    from app.modules.cutting import workshop_routes as workshop
    from app.modules.dispatch import routes as cutting
    from app.api.auth import require_admin, require_user, require_worker
    from app.models.domain import WorkshopRecord

    service, dispatches, admin = _service(state_database, tmp_path)
    from app.modules.cutting.confirmations import ConfirmationRepository
    from app.database.users import UserRepository
    from app.modules.cutting.workshop_repository import WorkshopReportRepository
    repository = WorkshopReportRepository(dispatches.database, scope_machine_no='Cutter01')
    confirmations = ConfirmationRepository(dispatches.database, scope_machine_no='Cutter01')
    worker = UserRepository(dispatches.database).create_user(username='worker', display_name='工人', password='worker-password', role='worker', now='2026-10-01T08:00:00')
    records = [WorkshopRecord(task_id='task1', project_code='SHIP', ship_no='SHIP', segment_name='P1', program_no='p.gen', cut_length=Decimal('1.2'), groove_length=Decimal('0.1'), work_time=Decimal('120'), production_time=datetime(2026, 10, 1, 8))]
    repository.sync_daily_report(report_date='2026-10-01', source_mode='demo', records=records, user=admin, now='2026-10-01T09:00:00', scope_machine_no='Cutter01')
    app = embedded_app(service.settings)
    app.include_router(workshop.router)
    app.include_router(cutting.router)
    replace_database_services(app, lines=as_line_services({'Cutter01': make_device_runtime(settings=service.settings,
        workshop=repository, confirmations=confirmations, report_provider=SimpleNamespace(snapshot_service=None),
        pipeline=make_pipeline_stub(query_service=SimpleNamespace(enrich_ship_names=lambda rows: rows)))}))
    app.dependency_overrides[require_user] = lambda: admin
    app.dependency_overrides[require_admin] = lambda: admin
    replace_database_services(app, settings=service.settings, cutting_dispatch=service)
    app.dependency_overrides[require_worker] = lambda: worker

    @app.middleware('http')
    async def attach_context(request, call_next):
        request.state.request_id = 'contract-test'
        return await call_next(request)

    with TestClient(app) as client:
        for url in ['/api/v1/workshop/tasks?device_id=Cutter01&report_date=2026-10-01', '/api/v1/cutting/status', '/api/v1/cutting/projects', '/api/v1/cutting/dispatches']:
            response = client.get(url)
            assert response.status_code == 200, response.text
        response = client.post('/api/v1/workshop/tasks/task1/confirm?device_id=Cutter01', json={'report_date': '2026-10-01', 'snapshot_revision': 1})
        assert response.status_code == 200, response.text
        assert response.json()['data']['worker_id'] == worker['user_id']
        response = client.post('/api/v1/cutting/dispatches', json={'document_id': service.pdm.files[0]['document_id'], 'machine_ip': '10.1.133.197', 'material': 'A0', 'thickness': 12, 'quantity': 1, 'name_check_confirmed': True})
        assert response.status_code == 201, response.text
        result = response.json()['data']
        response = client.get(f"/api/v1/cutting/dispatches/{result['dispatch_id']}")
        assert response.status_code == 200, response.text
        assert response.json()['data']['ship_no'] == 'CMYZ0177'


@pytest.mark.parametrize('priority', [1, 'high', 'medium', 'low'])
def test_alarm_http_contracts_cover_empty_and_populated_reports(state_database, tmp_path, priority):
    from datetime import datetime
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo
    from tests.web_fixtures import embedded_app
    from fastapi.testclient import TestClient
    from app.modules.alarms import routes as alarms
    from app.api.auth import require_admin
    from app.config import Settings
    from app.modules.alarms.repository import AlarmRepository
    from app.modules.alarms.analysis import AlarmAnalysisService
    from tests.alarm_fixtures import alarm

    repository = AlarmRepository(state_database, source_name='production')
    repository.initialize()
    cfg = Settings(project_root=tmp_path, device_id='Cutter01')
    runtime = make_device_runtime(settings=cfg, alarm_repository=repository, alarm_worker=SimpleNamespace(enabled=False, thread=None))
    app = embedded_app()
    app.include_router(alarms.router)
    replace_database_services(app, lines=as_line_services({'Cutter01': runtime}))
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}

    @app.middleware('http')
    async def context(request, call_next):
        request.state.request_id = 'alarm-contract'
        return await call_next(request)

    with TestClient(app) as client:
        for suffix in ['status', 'incidents', 'incidents/page', 'reports', 'reports/page']:
            response = client.get(f'/api/v1/alarms/{suffix}?device_id=Cutter01')
            assert response.status_code == 200, response.text
        repository.ingest([alarm(1, start_time='2026-10-28 08:00:00')], now=datetime(2026, 10, 28, 9, tzinfo=ZoneInfo('Asia/Shanghai')), cursor=1, debounce_minutes=10)
        incident = repository.list_incidents(None)[0]
        facts = AlarmAnalysisService._facts([incident])
        analysis = {
            'summary': 'model [E001]',
            'facts': facts,
            'findings': [{
                'title': '设备告警', 'analysis': '需要现场核查 [E001]',
                'possible_causes': ['可能存在设备异常'], 'confidence': 0.6,
                'evidence_ids': ['E001'],
            }],
            'actions': [{'priority': priority, 'action': '按规程核查 [E001]', 'evidence_ids': ['E001']}],
            'limitations': ['仅依据告警记录'],
        }
        AlarmAnalysisService._validate(analysis, facts)
        repository.reports.reserve_report(proposed_report_id='report', emission_key='report', machine_no='Cutter01', incident_ids=[incident['incident_id']], now='2026-10-28T09:00:00+08:00')
        repository.reports.complete_report('report', analysis=analysis, html_relative_path='alarms/a.html', pdf_relative_path='alarms/a.pdf', pdf_filename='a.pdf', file_size=10, sha256='sha', model_status='model', completed_at='2026-10-28T09:01:00+08:00')
        response = client.get('/api/v1/alarms/incidents/page?device_id=Cutter01')
        assert response.status_code == 200, response.text
        assert response.json()['data']['total'] == 1
        assert response.json()['data']['items'][0]['report_status'] == 'completed'
        for suffix in ['reports', 'reports/page']:
            response = client.get(f'/api/v1/alarms/{suffix}?device_id=Cutter01')
            assert response.status_code == 200, response.text
            data = response.json()['data']
            item = data[0] if isinstance(data, list) else data['items'][0]
            original = repository.reports.get_report('report')
            assert original.keys() <= item.keys()
            assert item['analysis'] == analysis
            assert type(item['analysis']['actions'][0]['priority']) is type(priority)

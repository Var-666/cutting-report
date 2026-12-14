from tests.runtime_factories import make_database_services
from tests.verified_role_fixtures import verified_deployment
from tests.postgres_fixtures import state_settings

import pytest
from fastapi import Request
from tests.web_fixtures import embedded_app
from fastapi.testclient import TestClient

from app.modules.welding.routes import service
from app.device_config import load_line_catalog
from app.runtime.application import build_runtime
from app.runtime.production_lines import registered_lines, supports_path
from tests.line_fixtures import configuration


def test_public_line_homes_are_distinct_from_the_shared_home(tmp_path):
    catalog = load_line_catalog(configuration(tmp_path, welding=True).production_lines_json)
    items = registered_lines(make_database_services(catalog=catalog))
    assert {item['home_path'] for item in items if item['type'] == 'cutting'} == {'/admin/cutting/home'}
    assert {item['home_path'] for item in items if item['type'] == 'welding'} == {'/admin/welding/reports'}
    assert all(item['home_path'] != '/admin/home' for item in items)


@pytest.mark.parametrize('line,path,allowed', [
    ('welding', '/api/v1/welding/jobs', True), ('welding', '/api/v1/cutting/dispatch', False),
    ('welding', '/api/v1/reports', True), ('Cutter01', '/api/v1/reports', True),
    ('Cutter01', '/api/v1/welding/jobs', False), ('unknown', '/api/v1/reports', False),
    ('welding', '/api/v1/reportsettings', True), ('welding', '/api/v1/database/configuration', True),
])
def test_capability_scope_matches_registered_instance_and_whole_modules(tmp_path, line, path, allowed):
    context = make_database_services(catalog=load_line_catalog(configuration(tmp_path, welding=True).production_lines_json))
    assert supports_path(context, line, path) is allowed


def test_api_resolves_explicit_instances_and_public_metadata_has_no_credentials(postgres_state, tmp_path):
    cfg = configuration(tmp_path, welding=True)
    runtime = build_runtime(verified_deployment(state_settings(cfg,postgres_state)), role='web')
    context = runtime.database_runtime.current_context
    app = embedded_app()
    app.state.runtime = runtime
    selected = Request({'type': 'http', 'app': app, 'headers': [(b'x-production-line', b'welding')]})
    selected.state.configuration_lease = runtime.configuration_runtime.reserve()
    assert service(selected) is context.lines['welding'].service
    selected.state.configuration_lease.release()
    with pytest.raises(Exception) as missing:
        service(Request({'type': 'http', 'app': app, 'headers': []}))
    assert missing.value.status_code == 422
    items = registered_lines(context)
    assert {item['id'] for item in items} == {'Cutter01', 'Cutter02', 'welding'}
    assert 'private' not in str(items)
    assert all({'id', 'name', 'source_key', 'enabled', 'type', 'capabilities'} <= item.keys() for item in items)
    runtime.close()


@pytest.mark.parametrize('headers', [{}, {'X-Production-Line': 'welding'}, {'X-Production-Line': 'Cutter01'}])
def test_client_scope_never_grants_authenticated_access(postgres_state, headers, tmp_path, monkeypatch):
    from tests.web_fixtures import app
    runtime = build_runtime(verified_deployment(state_settings(configuration(tmp_path, welding=True),postgres_state)), role='web')
    monkeypatch.setattr(app.state, 'runtime', runtime, raising=False)
    path = '/api/v1/welding/health' if headers.get('X-Production-Line') != 'Cutter01' else '/api/v1/alarms/status?device_id=Cutter01'
    assert TestClient(app).get(path, headers=headers).status_code == 401
    runtime.close()


def test_cutter03_registration_keeps_shared_pages_and_isolates_device_data(postgres_state, tmp_path):
    from app.api.auth import require_user
    from app.api.devices import router as devices
    from app.api.production_lines import router as lines
    from tests.admin_configuration_fixtures import role_runtime, observe
    from tests.line_fixtures import EXAMPLE

    cfg = configuration(tmp_path, real=True)
    runtime = role_runtime(state_settings(cfg, postgres_state))
    app = embedded_app()
    app.state.runtime = runtime
    app.include_router(lines)
    app.include_router(devices)
    app.dependency_overrides[require_user] = lambda: {'role': 'admin', 'user_id': 'line-admin'}
    try:
        with TestClient(app) as client:
            saved = client.get('/api/v1/production-lines').json()['data']
            assert [line['id'] for line in saved['items'] if line['enabled']] == ['Cutter01', 'Cutter02']
            catalog = load_line_catalog(EXAMPLE.read_text())
            body = saved['catalog']
            body['lines'].insert(2, catalog.get('Cutter03').model_dump(mode='json'))
            result = client.put('/api/v1/production-lines', params={'expected_revision': saved['revision']}, json=body)
            assert result.status_code == 200
            assert result.json()['data']['catalog'] == catalog.model_dump(mode='json')
            context = observe(runtime)
            data = client.get('/api/v1/devices').json()['data']
            assert data['default_device_id'] == 'Cutter01'
            one, two, three = data['items']
            assert [one['id'], two['id'], three['id']] == ['Cutter01', 'Cutter02', 'Cutter03']
            assert three['name'] == '40KW切割机'
            assert three['home_path'] == two['home_path'] == one['home_path'] == '/admin/cutting/home'
            assert three['capabilities'] == two['capabilities'] == one['capabilities']
            assert three['alarm_start_at'] == two['alarm_start_at'] == '2026-10-12 00:00:00'
            assert not three['energy_connected']
            device = context.lines['Cutter03'].cutting()
            assert device.settings.production_line_id == device.settings.report_machine_no == 'Cutter03'
            assert device.settings.alarm_monitor_machine_nos == ('Cutter03',)
            assert device.settings.energy_report_equipment_ids == ('Cutter03',)
            assert device.settings.production_data_source == context.lines['Cutter02'].settings.production_data_source
            assert len({context.lines[line['id']].cutting().report_provider.source_identity()
                        for line in data['items']}) == 3
    finally:
        runtime.close()

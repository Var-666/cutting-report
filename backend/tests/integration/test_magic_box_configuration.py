from unittest.mock import patch

from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from app.api.auth import require_user
from app.api.configuration import router
from app.database.sqlserver import SqlServerClient
from app.main import safe_connection_validation
from tests.admin_configuration_fixtures import mount_lease, observe, role_runtime
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.web_fixtures import embedded_app


URL = '/api/v1/configuration/magic-box'


def test_import_edit_and_publish_without_external_reads(postgres_state, tmp_path) -> None:
    cfg = state_settings(configuration(tmp_path, real=True, dispatch_source_key='cutting-production'), postgres_state)
    runtime = role_runtime(cfg)
    app = embedded_app()
    app.state.runtime = runtime
    app.include_router(router)
    mount_lease(app, runtime)
    app.add_exception_handler(RequestValidationError, safe_connection_validation)
    user = {'user_id': 'admin-test', 'role': 'worker'}
    app.dependency_overrides[require_user] = lambda: user

    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'test-box'
        return await call_next(request)

    rows = dict(CUTTER_GATEWAY='http://gateway.test:8080', CUTTER_TOKEN='private-token',
                CUTTER_SECRET='private-secret', CUTTER01_IP='10.0.0.1', CUTTER02_IP='10.0.0.2',
                CUTTER03_IP='10.0.0.3')
    try:
        with TestClient(app) as client, patch.object(SqlServerClient, 'fetch_all', return_value=[
            {'CONFIG_NAME': key, 'CONFIG_VALUE': value} for key, value in rows.items()
        ]) as sql:
            for method, path in [('GET', URL), ('PUT', URL), ('POST', URL + '/import?revision=1')]:
                assert client.request(method, path, json={}).status_code == 403
            user['role'] = 'admin'
            before = client.get(URL).json()['data']
            assert before['can_import'] and not before['configured']
            sql.assert_not_called()
            result = client.post(URL + '/import', params={'revision': before['revision']})
            assert result.status_code == 200 and 'private-' not in result.text
            saved = result.json()['data']
            assert saved['machine_ips'] == ['10.0.0.1', '10.0.0.2', '10.0.0.3']
            old = observe(runtime).cutting_dispatch
            assert old.status()['magic_box']['machine_ips'] == saved['machine_ips']
            assert not old.settings.dispatch_source_key
            assert client.post(URL + '/import', params={'revision': saved['revision']}).status_code == 409
            update = dict(gateway=saved['gateway'], machine_ips=['10.0.0.4'], revision=saved['revision'])
            for bad in [dict(gateway='http://other.test'), dict(machine_ips=['invalid'], token='private-input'),
                        dict(machine_ips=['10.0.0.1'] * 2), dict(gateway='http://user:private-input@host')]:
                invalid = client.put(URL, json={**update, **bad})
                assert invalid.status_code == 422 and 'private-' not in invalid.text
            result = client.put(URL, json={**update, 'token': '', 'secret': ''})
            assert result.status_code == 200 and 'private-' not in result.text
            assert client.put(URL, json=update).status_code == 409
            current = observe(runtime).cutting_dispatch
            assert old.status()['magic_box']['machine_ips'] == saved['machine_ips']
            assert current.status()['magic_box']['machine_ips'] == ['10.0.0.4']
            box = current.magic_config.get()
            assert box.token == rows['CUTTER_TOKEN'] and box.secret == rows['CUTTER_SECRET']
            assert 'private-' not in client.get(URL).text
            sql.assert_called_once()
    finally:
        runtime.close()


def test_manual_setup_survives_restart_and_limits_online_machines(postgres_state, tmp_path) -> None:
    import httpx
    from app.models.magic_box import MagicBoxUpdate

    cfg = state_settings(configuration(tmp_path), postgres_state)
    runtime = role_runtime(cfg)
    try:
        writer = runtime.configuration_writer
        initial = writer.repository.read()
        assert not initial.configuration.dispatch_source_key
        payload = MagicBoxUpdate.model_validate({
            'gateway': 'http://gateway.test:8080/', 'token': 'fixture-token', 'secret': 'fixture-key',
            'machine_ips': ['10.0.0.3', '10.0.0.4'], 'revision': initial.revision,
        })
        writer.save_magic_box(payload, updated_by='admin-test')
    finally:
        runtime.close()

    def reply(request: httpx.Request) -> httpx.Response:
        assert request.url.host == 'gateway.test'
        if request.url.path == '/api/time':
            return httpx.Response(200, json={'status': 0, 'data': '2026-12-14 08:00:00'})
        assert request.url.path == '/api/datacenter/list'
        assert request.headers['token'] == 'fixture-token'
        return httpx.Response(200, json={'status': 0, 'data': [
            {'serverIP': '10.0.0.3', 'serverName': 'Cutter03'}, {'serverIP': '10.0.0.9'},
        ]})

    with patch.object(SqlServerClient, 'fetch_all', side_effect=AssertionError('unexpected SQL Server read')):
        runtime = role_runtime(cfg)
        try:
            service = observe(runtime).cutting_dispatch
            with patch.object(httpx.HTTPTransport, 'handle_request', side_effect=reply):
                items = service.list_machines()['items']
            assert [(row['machine_ip'], row['online']) for row in items] == [('10.0.0.3', True), ('10.0.0.4', False)]
            assert items[0]['server_name'] == 'Cutter03'
        finally:
            runtime.close()

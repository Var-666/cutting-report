from tests.runtime_factories import make_application_runtime
from tests.web_fixtures import request_for
from tests.web_fixtures import embedded_app
import json
from dataclasses import fields, replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.auth import require_user
from app.api.configuration import router
from app.config import Settings
from app.configuration_loader import load_settings
from tests.line_fixtures import configuration
from app.services.runtime_settings_store import write_runtime_env


@pytest.fixture
def configured(tmp_path, postgres_state):
    from tests.admin_configuration_fixtures import role_runtime
    from tests.postgres_fixtures import state_settings
    runtimes = []
    def create(process=None):
        cfg = configuration(tmp_path)
        if process:
            from app.configuration_loader import ENV_FIELDS
            lookup = {f.metadata['env']: name for name, f in ENV_FIELDS.items()}
            cfg = replace(cfg, **{lookup[k]:v for k,v in process.items()})
        runtime = role_runtime(state_settings(cfg, postgres_state))
        runtimes.append(runtime)
        return runtime.configuration_diagnostics
    yield create
    for role in runtimes:
        role.close()


def settings(web):
    return web.runtime.inspect()[0].services.settings


def worker(diagnostics, owner='test-worker'):
    return {'state': 'running', 'owner': owner, 'configuration': diagnostics.observed()}


def item(report, key):
    return next(row for row in report['items'] if row['key'] == key)


def test_diagnostics_does_not_reload_hot_settings_or_write_files(configured, tmp_path):
    web, background = configured(), configured()
    path = settings(web).runtime_settings_env_path
    write_runtime_env(path, {'SMTP_HOST':'legacy', 'SMTP_PASSWORD':'legacy-secret'})
    before = path.read_bytes()
    web.repository.update({'smtp_password':'new-password'}, updated_by='admin')
    previous = web.runtime.inspect()
    row = item(web.report(worker(background)), 'SMTP_PASSWORD')
    assert row['processes']['web']['status'] == 'pending'
    assert web.runtime.inspect() == previous and path.read_bytes() == before
    background.runtime.poll()
    web.runtime.poll()
    result = item(web.report(worker(background)), 'SMTP_PASSWORD')
    assert result['processes']['worker']['status'] == 'effective'
    assert result['processes']['worker']['source'].startswith('PostgreSQL')


def test_worker_versions_are_independent_and_missing_stale_is_not_effective(configured):
    web, background = configured(), configured()
    web.repository.update({'auth_session_hours':3}, updated_by='admin')
    background.runtime.poll()
    result = web.report(worker(background))
    row = item(result, 'AUTH_SESSION_HOURS')
    assert row['processes']['web']['status'] == row['processes']['worker']['status'] == 'pending'
    assert row['restart_required'] and not row['processes']['worker']['matches_saved']
    assert result['processes']['web']['version'] != result['processes']['worker']['version']
    for state in ['missing', 'lost', 'stopped', 'unavailable']:
        report = web.report({**worker(background), 'state': state})
        assert not report['processes']['worker']['available']
        assert item(report, 'AUTH_SESSION_HOURS')['processes']['worker']['value'] == '未知'


def test_recreated_consumer_history_does_not_add_cards_or_configuration_errors(configured):
    web = configured()
    current = {**worker(web), 'instance_id':'current'}
    historical = [{**worker(web, state), 'state':state, 'instance_id':state} for state in ('lost', 'stopped')]
    status = {**worker(web), 'consumer_instances':[*historical, current],
              'consumer_expected_count':1, 'consumer_running_count':1, 'consumer_capacity_shortfall':0}
    report = web.report(status)
    assert set(report['processes']['consumers']) == {'current'}
    assert report['processes']['consumers']['current']['available']
    assert all(set(row['processes']['consumers']) == {'current'} for row in report['items'])
    assert not report['errors'] and not report['consistent']  # missing scheduler/automation must stay unknown
    assert all(row['processes']['scheduler']['status'] == 'error' for row in report['items'])
    assert len(status['consumer_instances']) == 3


@pytest.mark.parametrize('state', ['lost', 'stopped'])
def test_only_historical_consumers_still_report_missing_capacity(configured, state):
    web = configured()
    previous = {**worker(web), 'state':state, 'instance_id':'previous'}
    report = web.report({**previous, 'state':'unavailable', 'consumer_instances':[previous],
        'consumer_expected_count':1, 'consumer_running_count':0, 'consumer_capacity_shortfall':1})
    assert report['processes']['consumers'] == {}
    assert not report['processes']['worker']['available']
    assert report['processes']['worker']['state'] == 'unavailable'
    assert report['errors'] and 'Consumer' in report['errors'][0]
    assert not report['consistent']


def test_stalled_consumer_remains_visible_and_abnormal(configured):
    web = configured()
    stalled = {**worker(web), 'state':'stalled', 'instance_id':'stalled'}
    report = web.report({**worker(web), 'state':'degraded', 'consumer_instances':[stalled]})
    assert report['processes']['consumers']['stalled']['state'] == 'stalled'
    assert not report['processes']['worker']['available']
    assert report['errors'] and 'Consumer' in report['errors'][0]
    assert not report['consistent']




def test_invalid_hot_configuration_keeps_last_usable_runtime(configured):
    web = configured()
    previous = web.runtime.inspect()[0]
    with pytest.raises(ValueError):
        web.repository.update({'smtp_port':70000}, updated_by='admin')
    web.runtime.poll()
    assert web.runtime.inspect()[0] is previous
    web.repository.update({'smtp_port':465}, updated_by='admin')
    web.runtime.poll()
    assert settings(web).smtp_port == 465 and not web.runtime.inspect()[1].error


def test_sensitive_values_urls_and_digests_never_leave_api(configured):
    secrets = {'DATABASE_SOURCES_JSON': configuration(Path('/tmp/diagnostic-test')).database_sources_json,
               'LLM_API_KEY': 'secret-key', 'LLM_BASE_URL': 'https://secret-server.invalid/v1',
               'FILE_HTTP_COOKIE': 'secret-cookie', 'FILE_HTTP_AUTHORIZATION': 'secret-auth',
               'SMTP_PASSWORD': 'secret-smtp'}
    web = configured(secrets)
    assert 'digest' not in json.dumps(web.observed())
    app = embedded_app()
    app.include_router(router)
    app.dependency_overrides[require_user] = lambda: {'role': 'admin'}
    app.state.runtime.sessions = SimpleNamespace(user_for_session=lambda *_, **__: None)
    app.state.runtime.configuration_diagnostics = web
    app.state.runtime.worker_status_reader = SimpleNamespace(status=lambda: worker(web))

    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'test'
        return await call_next(request)

    with TestClient(app) as client:
        response = client.get('/api/v1/configuration/diagnostics')
        assert response.status_code == 200
        assert 'digest' not in response.text and 'owner' not in response.text
        for value in secrets.values():
            assert value not in response.text
        for key in secrets:
            assert item(response.json()['data'], key)['processes']['web']['value'] == '已配置'
        app.dependency_overrides[require_user] = lambda: {'role': 'worker'}
        assert client.get('/api/v1/configuration/diagnostics').status_code == 403
        app.dependency_overrides.clear()
        assert client.get('/api/v1/configuration/diagnostics').status_code in {401, 503}
        assert client.put('/api/v1/configuration/diagnostics', json={}).status_code == 405


def test_diagnostic_failure_is_sanitized(configured):
    from app.api.configuration import configuration_diagnostics
    from fastapi import HTTPException
    app = embedded_app()
    app.state.runtime.worker_status_reader = SimpleNamespace(
        status=lambda: (_ for _ in ()).throw(ValueError('secret')))
    request = request_for(app)
    with pytest.raises(HTTPException) as error:
        configuration_diagnostics(request)
    assert error.value.status_code == 503 and 'secret' not in error.value.detail




def test_health_never_exposes_internal_configuration_fingerprints(configured):
    import anyio
    from app.main import health
    web = configured()
    app = embedded_app(settings(web))
    app.state.runtime.worker_status_reader = SimpleNamespace(status=lambda: worker(web))
    request = request_for(app, request_id='health')
    request.state.configuration_lease = web.runtime.reserve()
    try:
        response = anyio.run(health, request)
    finally:
        request.state.configuration_lease.release()
    assert 'configuration' not in response['data']['workers']
    assert 'digest' not in json.dumps(response)


def test_worker_heartbeat_uses_its_own_snapshot_and_diagnostic_failure_is_isolated(configured, monkeypatch):
    from app.worker import WorkerProcess
    web, background = configured(), configured()
    saved = []
    runtime = make_application_runtime(coordination=SimpleNamespace(
        task_counts=lambda: {}, renew=lambda *args, **kwargs: saved.append(kwargs['status']) or True),
        configuration_runtime=background.runtime, configuration_diagnostics=background)
    process = WorkerProcess(runtime)
    process.owner = 'test-worker'
    process._heartbeat()
    assert saved[-1]['configuration']['version'] == background.observed()['version']
    assert saved[-1]['configuration']['version'] != web.observed()['version']
    def unavailable(*args):
        raise ValueError('secret-diagnostic-error')

    monkeypatch.setattr('app.services.configuration_diagnostics.re', SimpleNamespace(fullmatch=unavailable))
    process._heartbeat()
    assert saved[-1]['configuration'] == {'error': '配置快照暂不可用'}


def test_example_defaults_only_choose_demo_mode_explicitly(tmp_path):
    from app.configuration_sources import read_env_file
    example = Path(__file__).resolve().parents[3] / '.env.example'
    values, errors = read_env_file(example, environment={}, interpolate=True)
    assert not errors
    assert len(values) <= 30
    defaults = Settings()
    settings = load_settings(tmp_path, {key: value for key, value in values.items() if value is not None})
    differences = {item.metadata['env'] for item in fields(Settings)
                   if 'env' in item.metadata and getattr(defaults, item.name) != getattr(settings, item.name)}
    assert differences == {'APP_DATA_SOURCE_MODE', 'PRODUCTION_LINES_JSON', 'DATABASE_SOURCES_JSON',
                           'WORKER_SOURCE_KEY', 'FILE_SOURCE_KEY', 'DISPATCH_SOURCE_KEY'}
    assert load_settings(tmp_path, {'ALARM_RETENTION_DAYS': '1'}).alarm_retention_days == 30


def test_invalid_hot_boolean_never_silently_disables_automation(configured):
    web = configured()
    before = web.runtime.inspect()[0]
    with pytest.raises(ValueError):
        web.repository.update({'automation_enabled':'wrong'}, updated_by='admin')
    web.runtime.poll()
    assert web.runtime.inspect()[0] is before


def test_unified_catalog_and_sources_are_compared_without_returning_raw_configuration(configured):
    from app.services.business_configuration_writer import BusinessConfigurationWriter
    web = configured()
    row = item(web.report(worker(web)), 'PRODUCTION_LINES_JSON')
    assert row['processes']['web']['status'] == 'effective' and row['saved_value'] == '已配置'
    record = web.repository.read()
    catalog = record.configuration.production_lines
    second = catalog.lines[1].model_copy(update={'name':'改名产线'})
    candidate = catalog.model_copy(update={'lines':(catalog.lines[0], second, *catalog.lines[2:])})
    BusinessConfigurationWriter(web.repository).save_lines(candidate, expected_revision=record.revision, updated_by='admin')
    row = item(web.report(worker(web)), 'PRODUCTION_LINES_JSON')
    assert row['processes']['web']['status'] == 'pending' and not row['restart_required']
    assert '改名产线' not in json.dumps(row, ensure_ascii=False)


def test_operations_target_validity_checks_verified_row_without_publishing(configured, postgres_state, monkeypatch):
    from psycopg import OperationalError
    from psycopg_pool import ConnectionPool
    from app.database.postgres import PostgresDatabase

    web = configured()
    previous = web.runtime.inspect()
    with PostgresDatabase(postgres_state[2]) as owner:
        with owner.connect() as conn:
            conn.execute('UPDATE business_configuration SET verified_at=NULL')
        assert not web.target_valid()
        with owner.connect() as conn:
            conn.execute("UPDATE business_configuration SET verified_at=now(), "
                         "configuration=configuration || jsonb_build_object('invalid', 'private-invalid-value')")
        assert not web.target_valid()
        with owner.connect() as conn:
            conn.execute("UPDATE business_configuration SET configuration=configuration - 'invalid', revision=revision+1")
    with monkeypatch.context() as patch:
        def unavailable(*args, **kwargs):
            raise OperationalError('unavailable')
        patch.setattr(ConnectionPool, 'getconn', unavailable)
        with pytest.raises(OperationalError):
            web.target_valid()
    assert web.target_valid() and web.runtime.inspect() == previous
    assert web.runtime.poll() == 2

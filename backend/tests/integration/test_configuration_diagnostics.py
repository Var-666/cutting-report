from tests.runtime_factories import make_application_runtime
from tests.web_fixtures import request_for
from tests.web_fixtures import embedded_app
import json
import os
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
from app.configuration_sources import load_environment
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
    return {'state': 'running', 'owner': owner, 'configuration': diagnostics.observed(owner)}


def item(report, key):
    return next(row for row in report['items'] if row['key'] == key)


def test_priority_interpolation_null_empty_and_no_environment_mutation(tmp_path, monkeypatch):
    (tmp_path / 'data').mkdir()
    (tmp_path / '.env').write_text('VALUE=base\nBASE=base\nDERIVED=${BASE}\nONLY_BASE=yes\nNULL\n')
    (tmp_path / 'data/settings.env').write_text("VALUE='saved'\nLITERAL='${BASE}'\nEMPTY=''\nNULL\n")
    before = dict(os.environ)
    values, sources, errors = load_environment(tmp_path, {'VALUE': 'process', 'BASE': 'process'})
    assert not errors
    assert values['VALUE'] == 'saved' and sources['VALUE'] == 'data/settings.env'
    assert values['BASE'] == values['DERIVED'] == 'process'
    assert sources['BASE'] == 'process' and sources['DERIVED'] == '.env'
    assert values['LITERAL'] == '${BASE}' and values['EMPTY'] == '' and 'NULL' not in values
    assert os.environ == before




def test_diagnostics_does_not_reload_hot_settings_or_write_files(configured, tmp_path, monkeypatch):
    web, background = configured(), configured()
    path = settings(web).runtime_settings_env_path
    write_runtime_env(path, {'SMTP_HOST':'legacy', 'SMTP_PASSWORD':'legacy-secret'})
    before = path.read_bytes()
    web.repository.update({'smtp_password':'new-password'}, updated_by='admin')
    previous = web.runtime.inspect()
    with monkeypatch.context() as patch:
        patch.setattr(web.runtime, 'poll', lambda: pytest.fail('diagnostics must not reload'))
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




@pytest.mark.parametrize(('key', 'value'), [('APP_TIMEZONE', 'bad-zone'), ('POSTGRES_PORT', 'bad-secret'),
    ('SMTP_PORT', 'nan'), ('SMTP_ENABLED', 'invalid-secret'), ('SMTP_PORT', '70000'),
    ('SMTP_TIMEOUT_SECONDS', 'nan'), ('ENERGY_MAX_GAP_SECONDS', 'inf'), ('APP_DATA_SOURCE_MODE', 'excel')])
def test_invalid_parameters_are_reported_without_raw_input(configured, key, value):
    web = configured()
    # Retired settings.env is not a source of deploy or business values.
    before = web.report(worker(web))
    write_runtime_env(settings(web).runtime_settings_env_path, {key:value})
    assert web.report(worker(web)) == before
    assert 'bad-secret' not in json.dumps(before) and 'invalid-secret' not in json.dumps(before)


def test_malformed_file_and_legacy_conflict_never_log_values(configured, caplog):
    web = configured()
    path = settings(web).runtime_settings_env_path
    write_runtime_env(path, {'PRODUCTION_LINES_JSON':'secret-conflict'})
    assert item(web.report(worker(web)), 'PRODUCTION_LINES_JSON')['valid']
    path.write_text('SMTP_PASSWORD="secret-unclosed\n')
    web.runtime.poll()
    report = web.report(worker(web))
    assert not web.runtime.inspect()[1].error
    assert 'secret-unclosed' not in json.dumps(report) + caplog.text
    assert 'secret-conflict' not in json.dumps(report) + caplog.text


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
    assert 'digest' not in json.dumps(web.observed('heartbeat-owner'))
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




def test_loader_preserves_dotenv_disable_switch(tmp_path):
    (tmp_path / 'data').mkdir()
    (tmp_path / '.env').write_text('VALUE=base\n')
    (tmp_path / 'data/settings.env').write_text('VALUE=saved\n')
    values, sources, errors = load_environment(tmp_path, {'PYTHON_DOTENV_DISABLED': 'true', 'VALUE': 'process'})
    assert values['VALUE'] == 'process' and sources['VALUE'] == 'process' and not errors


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


def test_worker_heartbeat_uses_its_own_snapshot_and_diagnostic_failure_is_isolated(configured):
    from app.worker import WorkerProcess
    web, background = configured(), configured()
    saved = []
    runtime = make_application_runtime(coordination=SimpleNamespace(
        task_counts=lambda: {}, renew=lambda *args, **kwargs: saved.append(kwargs['status']) or True),
        configuration_runtime=background.runtime, configuration_diagnostics=background)
    process = WorkerProcess(background.repository.deployment, runtime=runtime)
    process.owner = 'test-worker'
    process._heartbeat()
    assert saved[-1]['configuration']['version'] == background.observed(process.owner)['version']
    assert saved[-1]['configuration']['version'] != web.observed(process.owner)['version']
    background.observed = lambda _: (_ for _ in ()).throw(ValueError('secret-diagnostic-error'))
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


def test_empty_numeric_values_use_default_source_including_inherited_connections(configured):
    web = configured()
    write_runtime_env(settings(web).runtime_settings_env_path, {'SMTP_PORT':''})
    row = item(web.report(worker(web)), 'SMTP_PORT')
    assert row['saved_source'].startswith('PostgreSQL')
    assert row['processes']['web']['value'] == settings(web).smtp_port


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


def test_operations_target_validity_checks_verified_row_without_publishing(configured, monkeypatch):
    from psycopg import OperationalError
    from app.database.business_configuration import ConfigurationNotVerified
    web = configured()
    previous = web.runtime.inspect()
    monkeypatch.setattr(web.runtime, 'poll', lambda: pytest.fail('validation must not publish'))
    for failure in (ConfigurationNotVerified('pending'), ValueError('private-invalid-value'),
                    OperationalError('unavailable')):
        with monkeypatch.context() as patch:
            def unavailable():
                raise failure
            patch.setattr(web.repository, 'read_verified_settings', unavailable)
            if isinstance(failure, OperationalError):
                with pytest.raises(OperationalError):
                    web.target_valid()
            else:
                assert not web.target_valid()
    assert web.target_valid() and web.runtime.inspect() == previous

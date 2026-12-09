from tests.runtime_factories import make_application_runtime, make_database_services
from tests.web_fixtures import FixedDatabaseRuntime, request_for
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
from app.config import Settings, _environment
from app.database.source_registry import DatabaseSourceRegistry
from tests.line_fixtures import configuration
from app.configuration_sources import load_environment
from app.modules.automation.runtime import AutomationRuntime
from app.services.configuration_diagnostics import ConfigurationDiagnostics
from app.services.runtime_settings_store import write_runtime_env


@pytest.fixture
def configured(tmp_path):
    defaults = configuration(tmp_path)
    def create(process=None):
        process = {'PRODUCTION_LINES_JSON': defaults.production_lines_json, 'DATABASE_SOURCES_JSON': defaults.database_sources_json,
                   'APP_DATA_SOURCE_MODE': 'demo', 'MAGIC_BOX_ENABLED': 'false', **(process or {})}
        values, sources, _ = load_environment(tmp_path, process or {})
        token = _environment.set(values)
        try:
            settings = Settings(project_root=tmp_path)
        finally:
            _environment.reset(token)
        runtime = AutomationRuntime(settings)
        runtime._sources = {item.name: sources.get(item.metadata['env'], 'default')
                            for item in fields(Settings) if 'env' in item.metadata}
        diagnostics = ConfigurationDiagnostics(settings, runtime, process=process or {}, sources=sources)
        return diagnostics
    return create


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
    path = web.settings.runtime_settings_env_path
    write_runtime_env(path, {'SMTP_HOST': 'new-smtp', 'SMTP_PASSWORD': 'new-password'})
    previous = web.runtime.inspect()
    before = {path: path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()}
    monkeypatch.setattr(web.runtime, 'snapshot', lambda: pytest.fail('diagnostics must not reload'))
    assert item(web.report(worker(background)), 'SMTP_PASSWORD')['status'] == 'error'
    assert web.runtime.inspect() == previous
    assert before == {path: path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()}
    background.runtime.snapshot()
    web.runtime.apply(source='data/settings.env', smtp_host='new-smtp', smtp_password='new-password')
    result = item(web.report(worker(background)), 'SMTP_PASSWORD')
    assert result['status'] == 'effective'
    assert result['processes']['worker']['source'].startswith('data/settings.env')


def test_worker_versions_are_independent_and_missing_stale_is_not_effective(configured):
    web, background = configured(), configured()
    background.settings = replace(background.settings, auth_session_hours=3)
    result = web.report(worker(background))
    row = item(result, 'AUTH_SESSION_HOURS')
    assert row['status'] == 'error' and row['process_mismatch']
    assert row['processes']['web']['status'] == 'effective'
    assert row['processes']['worker']['status'] == 'pending'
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
    assert not report['errors'] and report['consistent']
    assert not any(row['status'] == 'error' for row in report['items'])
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
    assert report['errors'] == ['Consumer运行数量不足：期望1个，当前正常0个，请检查进程与心跳。']
    assert not report['consistent']


def test_stalled_consumer_remains_visible_and_abnormal(configured):
    web = configured()
    stalled = {**worker(web), 'state':'stalled', 'instance_id':'stalled'}
    report = web.report({**worker(web), 'state':'degraded', 'consumer_instances':[stalled]})
    assert report['processes']['consumers']['stalled']['state'] == 'stalled'
    assert report['processes']['worker']['state'] == 'degraded'
    assert report['errors'] == ['Consumer运行异常，请检查当前实例与心跳。']
    assert not report['consistent']




@pytest.mark.parametrize(('key', 'value'), [('APP_TIMEZONE', 'bad-zone'), ('POSTGRES_PORT', 'bad-secret'),
    ('SMTP_PORT', 'nan'), ('SMTP_ENABLED', 'invalid-secret'), ('SMTP_PORT', '70000'),
    ('SMTP_TIMEOUT_SECONDS', 'nan'), ('ENERGY_MAX_GAP_SECONDS', 'inf'), ('APP_DATA_SOURCE_MODE', 'excel')])
def test_invalid_parameters_are_reported_without_raw_input(configured, key, value):
    web = configured()
    write_runtime_env(web.settings.runtime_settings_env_path, {key: value})
    report = web.report(worker(web))
    assert item(report, key)['status'] == 'error'
    assert not item(report, key)['valid']
    assert 'bad-secret' not in json.dumps(report) and 'invalid-secret' not in json.dumps(report)


def test_malformed_file_and_legacy_conflict_never_log_values(configured, caplog, tmp_path):
    web = configured()
    write_runtime_env(web.settings.runtime_settings_env_path, {'PRODUCTION_LINES_JSON': 'secret-conflict'})
    assert not item(web.report(worker(web)), 'PRODUCTION_LINES_JSON')['valid']
    web.settings.runtime_settings_env_path.write_text('SMTP_PASSWORD="secret-unclosed\n')
    report = web.report(worker(web))
    web.runtime.snapshot()
    assert report['errors'] and web.runtime.inspect()['error']
    assert 'secret-unclosed' not in json.dumps(report) + caplog.text
    assert 'secret-conflict' not in json.dumps(report) + caplog.text


def test_invalid_hot_configuration_keeps_last_usable_runtime(configured):
    web = configured()
    write_runtime_env(web.settings.runtime_settings_env_path, {'SMTP_PORT': '70000'})
    previous = web.runtime.inspect()['settings']
    assert web.runtime.snapshot()[0] == previous
    assert web.runtime.inspect()['error']
    write_runtime_env(web.settings.runtime_settings_env_path, {'SMTP_PORT': '465'})
    assert web.runtime.snapshot()[0].smtp_port == 465
    assert web.runtime.inspect()['error'] is None


def test_sensitive_values_urls_and_digests_never_leave_api(configured):
    secrets = {'DATABASE_SOURCES_JSON': configuration(Path('/tmp/diagnostic-test')).database_sources_json,
               'LLM_API_KEY': 'secret-key', 'LLM_BASE_URL': 'https://secret-user:secret-pass@server/?token=secret-query',
               'FILE_HTTP_COOKIE': 'secret-cookie', 'FILE_HTTP_AUTHORIZATION': 'secret-auth',
               'SMTP_PASSWORD': 'secret-smtp', 'SQL_WORKBENCH_ADMIN_TOKEN': 'secret-token'}
    web = configured(secrets)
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
    app = embedded_app(web.settings)
    app.state.runtime.worker_status_reader = SimpleNamespace(status=lambda: worker(web))
    request = request_for(app, request_id='health')
    response = anyio.run(health, request)
    assert 'configuration' not in response['data']['workers']
    assert 'digest' not in json.dumps(response)


def test_worker_heartbeat_uses_its_own_snapshot_and_diagnostic_failure_is_isolated(configured):
    from app.core.sql_capacity import SqlCapacity
    from app.worker import WorkerProcess
    web, background = configured(), configured()
    saved = []
    context = make_database_services(settings=background.settings, lines={},
        database_sources=DatabaseSourceRegistry(capacity=SqlCapacity(background.settings)))
    runtime = make_application_runtime(coordination=SimpleNamespace(
        task_counts=lambda: {}, renew=lambda *args, **kwargs: saved.append(kwargs['status']) or True),
        database_runtime=FixedDatabaseRuntime(context), configuration_diagnostics=background)
    process = WorkerProcess(background.settings, runtime=runtime)
    process.owner = 'test-worker'
    process._heartbeat()
    assert saved[-1]['configuration']['version'] == background.observed(process.owner)['version']
    assert saved[-1]['configuration']['version'] != web.observed(process.owner)['version']
    background.observed = lambda _: (_ for _ in ()).throw(ValueError('secret-diagnostic-error'))
    process._heartbeat()
    assert saved[-1]['configuration'] == {'error': '配置快照暂不可用'}


def test_example_defaults_only_choose_demo_mode_explicitly():
    from app.configuration_sources import read_env_file
    example = Path(__file__).resolve().parents[3] / '.env.example'
    values, errors = read_env_file(example, environment={}, interpolate=True)
    assert not errors
    assert len(values) <= 30
    differences = set()
    for field in fields(Settings):
        if 'env' not in field.metadata or field.metadata['env'] not in values:
            continue
        token = _environment.set({})
        try:
            default = field.default_factory()
        finally:
            _environment.reset(token)
        token = _environment.set(values)
        try:
            configured = field.default_factory()
        finally:
            _environment.reset(token)
        if default != configured:
            differences.add(field.metadata['env'])
    assert differences == {'APP_DATA_SOURCE_MODE', 'PRODUCTION_LINES_JSON', 'DATABASE_SOURCES_JSON',
                           'WORKER_SOURCE_KEY', 'FILE_SOURCE_KEY', 'DISPATCH_SOURCE_KEY'}
    token = _environment.set({**values, 'ALARM_RETENTION_DAYS': '1'})
    try:
        assert Settings().alarm_retention_days == 30
    finally:
        _environment.reset(token)


def test_invalid_hot_boolean_never_silently_disables_automation(configured):
    web = configured()
    write_runtime_env(web.settings.runtime_settings_env_path, {'AUTOMATION_ENABLED': 'wrong'})
    current, revision = web.runtime.snapshot()
    assert current.automation_enabled is True and revision == 0
    assert web.runtime.inspect()['error']


def test_empty_numeric_values_use_default_source_including_inherited_connections(configured, monkeypatch):
    from app.modules.automation import runtime as automation_runtime
    process = {'SQLSERVER_PORT': '', 'SMTP_PORT': ''}
    web = configured(process)
    monkeypatch.setattr(automation_runtime, 'LOADED_ENVIRONMENT', process)
    monkeypatch.setattr(automation_runtime, 'LOADED_SOURCES', dict.fromkeys(process, 'process'))
    web.runtime = AutomationRuntime(web.settings)
    report = web.report(worker(web))
    for key in ['SMTP_PORT']:
        row = item(report, key)
        assert row['processes']['web']['source'] == '程序默认值'
        assert row['saved_source'] == '程序默认值'


def test_unified_catalog_and_sources_are_compared_without_returning_raw_configuration(configured):
    web = configured()
    row = item(web.report(worker(web)), 'PRODUCTION_LINES_JSON')
    assert row['status'] == 'effective' and row['saved_value'] == '已配置'
    value = json.loads(web.settings.production_lines_json)
    value['lines'][1]['name'] = '改名产线'
    write_runtime_env(web.settings.runtime_settings_env_path, {'PRODUCTION_LINES_JSON': json.dumps(value)})
    row = item(web.report(worker(web)), 'PRODUCTION_LINES_JSON')
    assert row['status'] == 'pending' and row['restart_required']
    assert '改名产线' not in json.dumps(row)

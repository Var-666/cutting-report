"""P13 uses fake drivers and isolated files; never connect to a site database."""


from tests.admin_configuration_fixtures import observe, role_runtime
from tests.postgres_fixtures import state_settings
import json
import multiprocessing
import pytest
from app.core.sql_capacity import SqlCapacity
from app.database.mysql import MySqlClient, MySqlUnavailable
from app.database.sqlserver import SqlServerClient
from app.database.source_registry import DatabaseSourceRegistry, SourceConflict
from app.services.runtime_settings_store import read_runtime_env, write_runtime_env


from tests.line_fixtures import configuration
from tests.database_source_fixtures import _save_process
from tests.database_source_fixtures import config
from tests.database_source_fixtures import settings
from tests.database_source_fixtures import source
from tests.database_source_fixtures import update


@pytest.fixture
def runtime(postgres_state, tmp_path):
    role = role_runtime(state_settings(configuration(tmp_path), postgres_state))
    yield role
    role.close()


def test_registry_isolates_configs_dispatches_clients_and_is_lazy():
    sql = config(source())
    mysql = config(source('inspection', 'mysql'))
    registry = DatabaseSourceRegistry([sql, mysql], capacity=SqlCapacity(settings))
    sql_client = registry.client('quality')
    mysql_client = registry.client('inspection')
    assert isinstance(sql_client, SqlServerClient)
    assert isinstance(mysql_client, MySqlClient) and mysql_client._pool is None
    assert registry.client('quality') is sql_client
    assert sql_client.connection_config()['port'] == 1433
    assert mysql_client.config.port == 3306
    assert 'private-password' not in repr(registry.get('quality'))
    assert 'password' not in registry.view('quality').model_dump()
    with pytest.raises(ValueError):
        DatabaseSourceRegistry([sql, sql])
    with pytest.raises(ValueError):
        DatabaseSourceRegistry([sql.model_copy(update={'id': 'production'})])
    with pytest.raises(ValueError):
        DatabaseSourceRegistry.from_json('[{}]')


def test_save_restart_hot_reload_and_old_request_config(postgres_state, runtime):
    manager = runtime.database_runtime
    initial = observe(runtime)
    runtime.configuration_writer.save_source(source(), create=True, updated_by='test')
    first = observe(runtime)
    old = first.database_sources.client('quality')
    runtime.configuration_writer.save_source(source('inspection', 'mysql'), create=True, updated_by='test')
    second = observe(runtime)
    assert second.database_sources.client('quality') is old
    runtime.configuration_writer.save_source(update(source(), host='new-host', password=''), updated_by='test')
    third = observe(runtime)
    assert old.connection_config()['host'] == 'isolated-host'
    assert third.database_sources.client('quality').connection_config()['host'] == 'new-host'
    assert third.database_sources.get('quality').password.get_secret_value() == 'private-password'
    assert all(third.lines[key] is line for key, line in initial.lines.items())
    worker = role_runtime(state_settings(manager.current_context.settings,postgres_state), role='worker')
    assert observe(worker).database_sources.get('quality').host == 'new-host'
    runtime.configuration_writer.set_source_enabled('inspection', False, updated_by='test')
    assert not observe(worker).database_sources.get('inspection').enabled
    with pytest.raises(MySqlUnavailable):
        with observe(runtime).database_sources.client('inspection').snapshot():
            pass
    assert runtime.database.identity == worker.database.identity
    worker.close()
    assert not manager.current_context.settings.runtime_settings_env_path.exists()


def test_legacy_tls_is_opt_in_hot_loaded_and_preserves_existing_client_and_password(runtime):
    manager = runtime.database_runtime
    runtime.configuration_writer.save_source(source(), create=True, updated_by='test')
    first = observe(runtime).database_sources
    old = first.client('quality')
    runtime.configuration_writer.save_source(update(source(), password='', legacy_tls=True), updated_by='test')
    latest = observe(runtime).database_sources
    assert not old.settings.legacy_tls and first.get('quality').legacy_tls is False
    assert latest.client('quality') is not old and latest.get('quality').legacy_tls is True
    assert latest.get('quality').password.get_secret_value() == 'private-password'
    assert latest.view('quality').legacy_tls is True
    assert 'password' not in latest.view('quality').model_dump()


def test_atomic_save_failure_bad_file_and_diagnostics_keep_published_snapshot(runtime, monkeypatch):
    manager = runtime.database_runtime
    runtime.configuration_writer.save_source(source(), create=True, updated_by='test')
    current = observe(runtime)
    repository = runtime.configuration_writer.repository
    before = repository.read()
    with pytest.raises(ValueError):
        runtime.configuration_writer.save_source(update(source(), engine='mysql', legacy_tls=True), updated_by='test')
    assert repository.read().revision == before.revision
    assert manager.current_context is current
    write_runtime_env(current.settings.runtime_settings_env_path, {'DATABASE_SOURCES_JSON': '{bad-private-json'})
    assert observe(runtime) is current
    observed = runtime.configuration_diagnostics.observed('test-key')
    assert 'private' not in json.dumps(observed) and 'digest' not in json.dumps(observed)
    assert observed['items']['DATABASE_SOURCES_JSON']['value'] == '已配置'
    assert manager.current_context is current


def test_bindings_prevent_delete_and_engine_change(runtime):
    manager = runtime.database_runtime
    runtime.configuration_writer.save_source(source(), create=True, updated_by='test')
    catalog = observe(runtime).catalog
    catalog = catalog.model_copy(update={"lines": tuple(line.model_copy(update={"source_key": "quality"}) if line.id == "Cutter02" else line for line in catalog.lines)})
    runtime.configuration_writer.save_lines(catalog, expected_revision=runtime.configuration_writer.repository.read().revision, updated_by='test')
    assert observe(runtime).database_sources.view('quality').references == ['产线:Cutter02']
    with pytest.raises(SourceConflict):
        runtime.configuration_writer.delete_source('quality', updated_by='test')
    with pytest.raises(SourceConflict):
        runtime.configuration_writer.save_source(update(source(), engine='mysql', port=3306), updated_by='test')


def test_concurrent_process_saves_preserve_other_sources_passwords_and_env(runtime, postgres_state):
    manager = runtime.database_runtime
    runtime.configuration_writer.save_source(source(), create=True, updated_by='test')
    write_runtime_env(manager.current_context.settings.runtime_settings_env_path, {'CUSTOM_KEY': 'preserved'})
    context = multiprocessing.get_context('spawn')
    ready, go = context.Queue(), context.Event()
    processes = [context.Process(target=_save_process, args=(state_settings(configuration(manager.current_context.settings.project_root),
        postgres_state),
        source(f'source_{index}').model_dump(mode='json') | {'password': f'private-{index}'}, ready, go)) for index in range(2)]
    for process in processes:
        process.start()
    try:
        for _ in processes:
            assert ready.get(timeout=20)
        go.set()
        for process in processes:
            process.join(20)
            assert process.exitcode == 0
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
    registry = observe(runtime).database_sources
    assert {item.id for item in registry.configs()} >= {'quality', 'source_0', 'source_1'}
    assert registry.get('quality').password.get_secret_value() == 'private-password'
    assert read_runtime_env(manager.current_context.settings.runtime_settings_env_path)['CUSTOM_KEY'] == 'preserved'

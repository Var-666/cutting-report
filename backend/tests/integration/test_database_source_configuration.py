"""P13 uses fake drivers and isolated files; never connect to a site database."""


from tests.postgres_fixtures import state_settings
import json
import multiprocessing
import pytest
from app.core.sql_capacity import SqlCapacity
from app.database.mysql import MySqlClient, MySqlUnavailable
from app.database.sqlserver import SqlServerClient
from app.database.source_registry import DatabaseSourceRegistry, SourceConflict
from app.runtime.application import build_runtime
from app.services.runtime_settings_store import read_runtime_env, write_runtime_env, RuntimeSettingsSaveError


from tests.database_source_fixtures import _save_process
from tests.database_source_fixtures import config
from tests.database_source_fixtures import runtime as runtime
from tests.database_source_fixtures import settings
from tests.database_source_fixtures import source
from tests.database_source_fixtures import update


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
    initial = manager.snapshot()
    manager.save_source(source(), create=True)
    first = manager.snapshot()
    old = first.database_sources.client('quality')
    manager.save_source(source('inspection', 'mysql'), create=True)
    second = manager.snapshot()
    assert second.database_sources.client('quality') is old
    manager.save_source(update(source(), host='new-host', password=''))
    third = manager.snapshot()
    assert old.connection_config()['host'] == 'isolated-host'
    assert third.database_sources.client('quality').connection_config()['host'] == 'new-host'
    assert third.database_sources.get('quality').password.get_secret_value() == 'private-password'
    assert all(third.lines[key] is line for key, line in initial.lines.items())
    worker = build_runtime(state_settings(runtime.database_runtime.inspect()['settings'],postgres_state), role='worker')
    assert worker.database_runtime.snapshot().database_sources.get('quality').host == 'new-host'
    manager.set_source_enabled('inspection', False)
    assert not worker.database_runtime.snapshot().database_sources.get('inspection').enabled
    with pytest.raises(MySqlUnavailable):
        with manager.snapshot().database_sources.client('inspection').snapshot():
            pass
    assert runtime.database.identity == worker.database.identity
    worker.database_runtime.close()
    assert manager._base.runtime_settings_env_path.stat().st_mode & 0o777 == 0o600


def test_legacy_tls_is_opt_in_hot_loaded_and_preserves_existing_client_and_password(runtime):
    manager = runtime.database_runtime
    manager.save_source(source(), create=True)
    first = manager.snapshot().database_sources
    old = first.client('quality')
    manager.save_source(update(source(), password='', legacy_tls=True))
    latest = manager.snapshot().database_sources
    assert not old.settings.legacy_tls and first.get('quality').legacy_tls is False
    assert latest.client('quality') is not old and latest.get('quality').legacy_tls is True
    assert latest.get('quality').password.get_secret_value() == 'private-password'
    assert latest.view('quality').legacy_tls is True
    assert 'password' not in latest.view('quality').model_dump()


def test_atomic_save_failure_bad_file_and_diagnostics_keep_published_snapshot(runtime, monkeypatch):
    manager = runtime.database_runtime
    manager.save_source(source(), create=True)
    current = manager.snapshot()
    before = manager._base.runtime_settings_env_path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr('app.runtime.database.write_runtime_env', lambda *_: (_ for _ in ()).throw(OSError('secret')))
        with pytest.raises(RuntimeSettingsSaveError):
            manager.save_source(update(source(), host='other-host'))
    assert manager.current_context is current
    assert manager._base.runtime_settings_env_path.read_bytes() == before
    write_runtime_env(manager._base.runtime_settings_env_path, {'DATABASE_SOURCES_JSON': '{bad-private-json'})
    assert manager.snapshot() is current and manager.inspect()['error']
    observed = runtime.configuration_diagnostics.observed('test-key')
    assert 'private' not in json.dumps(observed)
    assert observed['items']['DATABASE_SOURCES_JSON']['value'] == '已配置'
    targets, invalid, _ = runtime.configuration_diagnostics.target()
    assert 'DATABASE_SOURCES_JSON' in invalid
    assert manager.current_context is current


def test_bindings_prevent_delete_and_engine_change(runtime):
    manager = runtime.database_runtime
    manager.save_source(source(), create=True)
    catalog = manager.snapshot().catalog
    catalog = catalog.model_copy(update={"lines": tuple(line.model_copy(update={"source_key": "quality"}) if line.id == "Cutter02" else line for line in catalog.lines)})
    manager.save_lines(catalog)
    assert manager.snapshot().database_sources.view('quality').references == ['产线:Cutter02']
    with pytest.raises(SourceConflict):
        manager.delete_source('quality')
    with pytest.raises(SourceConflict):
        manager.save_source(update(source(), engine='mysql', port=3306))


def test_concurrent_process_saves_preserve_other_sources_passwords_and_env(runtime):
    manager = runtime.database_runtime
    manager.save_source(source(), create=True)
    write_runtime_env(manager._base.runtime_settings_env_path, {'CUSTOM_KEY': 'preserved'})
    context = multiprocessing.get_context('spawn')
    ready, go = context.Queue(), context.Event()
    processes = [context.Process(target=_save_process, args=(manager._base,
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
    registry = manager.snapshot().database_sources
    assert {item.id for item in registry.configs()} >= {'quality', 'source_0', 'source_1'}
    assert registry.get('quality').password.get_secret_value() == 'private-password'
    assert read_runtime_env(manager._base.runtime_settings_env_path)['CUSTOM_KEY'] == 'preserved'

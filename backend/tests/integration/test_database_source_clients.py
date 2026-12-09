"""P13 uses fake drivers and isolated files; never connect to a site database."""


import gc
import weakref
import pytest
from app.core.sql_capacity import SqlCapacity
from app.database.mysql import MySqlClient, MySqlUnavailable
from app.database.sqlserver import SqlServerClient
from app.database.source_registry import source_configs_json
from app.runtime.application import build_runtime
from app.services.database_configuration import test_source_connection as probe, SourceConnectionError
from app.services.runtime_settings_store import read_runtime_env, write_runtime_env


from tests.database_source_fixtures import config
from tests.database_source_fixtures import http as http
from tests.database_source_fixtures import pools as pools
from tests.database_source_fixtures import runtime as runtime
from tests.database_source_fixtures import settings
from tests.database_source_fixtures import source
from tests.database_source_fixtures import update


def test_mysql_close_defers_drain_until_all_inflight_sessions_return(pools):
    client = MySqlClient(config(source('inspection', 'mysql')), capacity=SqlCapacity(settings))
    with client.snapshot() as first:
        with client.snapshot() as second:
            first.fetch('SELECT %s AS value', ('a',))
            client.close()
            assert pools[0].drained == 0
            second.fetch('SELECT %s AS value', ('b',))
        assert pools[0].drained == 0
    assert pools[0].returns == 2 and pools[0].drained == 1
    assert pools[0].transactions == [dict(isolation_level='REPEATABLE READ', consistent_snapshot=True, readonly=True)] * 2
    with pytest.raises(MySqlUnavailable):
        with client.snapshot():
            pass


def test_repeated_runtime_updates_release_old_pools_and_keep_retained_requests(runtime, pools):
    manager = runtime.database_runtime
    payload = source('inspection', 'mysql')
    manager.save_source(payload, create=True)
    old_context = manager.snapshot()
    old_client = old_context.database_sources.client('inspection')
    with old_client.snapshot():
        pass
    for index in range(4):
        manager.save_source(update(payload, host=f'new-{index}'))
        client = manager.snapshot().database_sources.client('inspection')
        with client.snapshot():
            pass
        del client
        gc.collect()
    assert pools[0].drained == 0  # retained request can still begin using its selected client
    with old_client.snapshot():
        pass
    reference = weakref.ref(old_client)
    del old_context, old_client
    gc.collect()
    assert reference() is None and pools[0].drained == 1
    assert [pool.drained for pool in pools[1:]] == [1, 1, 1, 0]
    manager.close()
    assert all(pool.drained == 1 for pool in pools)


@pytest.mark.parametrize('engine', ['sqlserver', 'mysql'])
def test_probe_is_readonly_redacted_unsaved_and_releases_resources(runtime, monkeypatch, pools, engine):
    manager = runtime.database_runtime
    payload = source(engine=engine)
    manager.save_source(payload, create=True)
    before = manager._base.runtime_settings_env_path.read_bytes()
    seen = []
    def query(self, sql, values):
        seen.append((self.connection_config(), sql, values))
        return [{'connected': 1}]
    monkeypatch.setattr(SqlServerClient, 'fetch_all', query)
    candidate = manager.source_for_test(update(payload, password='', enabled=False))
    result = probe(candidate, capacity=manager.current_context.database_sources.capacity)
    assert result['connected'] and not result['saved']
    assert manager._base.runtime_settings_env_path.read_bytes() == before
    if engine == 'sqlserver':
        assert seen[0][1:] == ('SELECT 1 AS connected', ())
    else:
        assert pools[0].drained == 1 and pools[0].values['pool_size'] == 1
        assert pools[0].queries[0][0] == 'SELECT 1 AS connected'
    monkeypatch.setattr(SqlServerClient, 'fetch_all', lambda *_: (_ for _ in ()).throw(RuntimeError('private-password')))
    with pytest.raises(SourceConnectionError) as error:
        probe(config(source()), capacity=manager.current_context.database_sources.capacity)
    assert 'private-password' not in str(error.value)


def test_admin_crud_contracts_secret_redaction_and_no_arbitrary_sql(http, monkeypatch):
    app, client = http
    body = source().model_dump(mode='json') | {'password': 'private-password'}
    response = client.post('/api/v1/database/sources', json=body)
    assert response.status_code == 201, response.text
    data = response.json()['data']
    assert 'password' not in data and data['password_configured']
    assert data in client.get('/api/v1/database/sources').json()['data']['items']
    assert client.get('/api/v1/database/sources/quality').json()['data'] == data
    assert client.post('/api/v1/database/sources', json=body).status_code == 409
    body['password'] = ''
    body['host'] = 'changed'
    assert client.put('/api/v1/database/sources/quality', json=body).status_code == 200
    assert client.patch('/api/v1/database/sources/quality/enabled', json={'enabled': False}).json()['data']['enabled'] is False
    invalid = client.post('/api/v1/database/sources/test-connection', json={**body, 'query_timeout': -1, 'password': 'private-password'})
    assert invalid.status_code == 422 and 'private-password' not in invalid.text
    assert client.post('/api/v1/database/sources/test-connection', json={**body, 'sql': 'DELETE FROM task'}).status_code == 422
    assert client.get('/api/v1/database/sources/missing').status_code == 404
    assert client.delete('/api/v1/database/sources/quality').json()['data']['deleted']
    assert not any(item['id'] == 'quality' for item in client.get('/api/v1/database/sources').json()['data']['items'])
    app.dependency_overrides.clear()
    for method, path, body in [('get', '/sources', None), ('get', '/sources/quality', None),
            ('post', '/sources', body), ('put', '/sources/quality', body),
            ('patch', '/sources/quality/enabled', {'enabled': False}),
            ('delete', '/sources/quality', None), ('post', '/sources/test-connection', body)]:
        response = client.request(method, '/api/v1/database' + path, json=body)
        assert response.status_code in (401, 403)


def test_saved_profile_cutting_database_activates_the_report_on_save_and_startup(http):
    app, client = http
    manager = app.state.runtime.database_runtime
    initial = manager.current_context
    payload = update(source('profile-cutting-production'), database='sc_ODS_xingcai', name='型材切割生产库')
    result = client.post('/api/v1/database/sources', json=payload.model_dump(mode='json') | {'password': 'private'})
    assert result.status_code == 201, result.text
    assert result.json()['data']['references'] == ['产线:profile-cutting']
    current = manager.current_context
    line = current.catalog.get('profile-cutting')
    assert line.enabled and line.device_nos == ()
    assert current.lines[line.id].report_provider is not None
    assert current.catalog.default_line_id == initial.catalog.default_line_id
    assert all(current.lines[key] is value for key, value in initial.lines.items())
    assert 'PRODUCTION_LINES_JSON' not in read_runtime_env(current.settings.runtime_settings_env_path)

    worker = build_runtime(current.settings, role='worker')
    try:
        assert worker.database_runtime.current_context.catalog.get(line.id) == line
        url = '/api/v1/database/sources/profile-cutting-production/enabled'
        assert client.patch(url, json={'enabled': False}).status_code == 200
        assert not worker.database_runtime.snapshot().catalog.get(line.id).enabled
        assert client.patch(url, json={'enabled': True}).status_code == 200
        assert worker.database_runtime.snapshot().catalog.get(line.id) == line
    finally:
        worker.database_runtime.close()
        worker.database.close()


def test_sqlserver_independent_config_keeps_parameters_deadline_and_cleanup(monkeypatch):
    import sys
    from types import SimpleNamespace
    from app.core.report_deadline import operation_deadline
    calls = []
    class Connection:
        timeout = 0
        def close(self):
            calls.append('closed')
    connection = Connection()
    def connect(value, **options):
        calls.append((value, options))
        return connection
    monkeypatch.setitem(sys.modules, 'pyodbc', SimpleNamespace(connect=connect))
    sql = config(update(source(), password='semi;brace}secret'))
    client = SqlServerClient(sql, capacity=SqlCapacity(settings))
    with operation_deadline(8):
        with client.connect() as selected:
            assert selected is connection and 1 <= selected.timeout <= 8
    assert calls[-1] == 'closed'
    assert calls[0][1] == {'readonly': True}
    assert 'PWD={semi;brace}}secret}' in calls[0][0]
    assert 'DATABASE=isolated-db' in calls[0][0]


def test_api_contracts_and_worker_role_cannot_manage_sources(http):
    from app.api.auth import require_user
    from app.models.contracts import ApiEnvelope, Items
    from app.models.database_sources import DatabaseSourceView
    app, client = http
    response = client.post('/api/v1/database/sources', json=source().model_dump(mode='json') | {'password': 'private'})
    ApiEnvelope[DatabaseSourceView].model_validate(response.json())
    ApiEnvelope[Items[DatabaseSourceView]].model_validate(client.get('/api/v1/database/sources').json())
    app.dependency_overrides.clear()
    app.dependency_overrides[require_user] = lambda: {'role': 'worker'}
    for method, path in [('get', ''), ('get', '/quality'), ('post', ''), ('put', '/quality'),
            ('patch', '/quality/enabled'), ('delete', '/quality'), ('post', '/test-connection')]:
        assert client.request(method, '/api/v1/database/sources' + path, json={}).status_code == 403


def test_blank_password_preserves_latest_file_then_current_snapshot_and_literal_secrets(runtime):
    manager = runtime.database_runtime
    secret = "private'\\${UNCHANGED};}"
    manager.save_source(update(source(), password=secret), create=True)
    assert manager.snapshot().database_sources.get('quality').password.get_secret_value() == secret
    # Another completed save is authoritative even when this process has an older snapshot.
    latest = config(update(source(), password='latest-private'))
    write_runtime_env(manager._base.runtime_settings_env_path, {'DATABASE_SOURCES_JSON': source_configs_json([x for x in manager.current_context.database_sources.configs() if x.id != 'quality'] + [latest])})
    manager.save_source(update(source(), password=''))
    assert manager.snapshot().database_sources.get('quality').password.get_secret_value() == 'latest-private'
    # An empty saved password on a disabled profile must not erase the published password.
    empty = config(update(source(), password='', enabled=False))
    write_runtime_env(manager._base.runtime_settings_env_path, {'DATABASE_SOURCES_JSON': source_configs_json([x for x in manager.current_context.database_sources.configs() if x.id != 'quality'] + [empty])})
    manager.save_source(update(source(), password=''))
    assert manager.snapshot().database_sources.get('quality').password.get_secret_value() == 'latest-private'

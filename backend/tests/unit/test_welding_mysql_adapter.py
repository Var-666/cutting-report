from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.operations_logging import safe_record
from app.core.sql_capacity import SqlCapacity
from app.database.mysql import MySqlClient, MySqlSession, MySqlUnavailable
from app.database.source_registry import DatabaseSourceRegistry
from tests.line_fixtures import welding_settings
from tests.welding_report_fixtures import mysql_client


def test_connection_is_lazy_and_disabled_does_not_import_or_connect():
    client = mysql_client(welding_settings(weld_enabled=False))
    assert client._pool is None
    with pytest.raises(MySqlUnavailable, match='尚未启用'):
        with client.snapshot():
            pytest.fail('disabled client must not yield')


def test_outer_query_budget_exhaustion_does_not_start_another_sql():
    from app.core.report_deadline import operation_deadline
    from app.database.mysql import MySqlSession
    session = MySqlSession(SimpleNamespace())
    with operation_deadline(-1):
        with pytest.raises(MySqlUnavailable, match='超时'):
            session.fetch('SELECT 1')


def test_mysql_query_timeout_defaults_and_explicit_source_override():
    config = DatabaseSourceRegistry.from_json(welding_settings().database_sources_json).get('welding-production')
    assert config.query_timeout == 120 and config.connect_timeout == 5
    assert MySqlClient(config.model_copy(update={'query_timeout': 30}), capacity=SqlCapacity(welding_settings())).query_timeout == 30


def test_each_welding_query_gets_full_timeout_unless_outer_budget_is_shorter(monkeypatch):
    from app.core.report_deadline import operation_deadline
    clock = [0]
    timeouts = []
    class Cursor:
        def execute(self, *args):
            clock[0] += 90
        def fetchmany(self, limit):
            return [{'healthy': 1}]
        def close(self):
            pass
    def cursor(**kwargs):
        timeouts.append((kwargs['read_timeout'], kwargs['write_timeout']))
        return Cursor()
    monkeypatch.setattr('app.database.mysql.monotonic', lambda: clock[0])
    session = MySqlSession(SimpleNamespace(cursor=cursor))
    assert session.fetch('SELECT 1') == [{'healthy': 1}]
    assert session.fetch('SELECT 1') == [{'healthy': 1}]
    assert timeouts == [(120, 120), (120, 120)]
    with operation_deadline(9.2):
        session.fetch('SELECT 1')
    assert timeouts[-1] == (10, 10)


def test_cursor_cleanup_does_not_mask_cancelled_query(caplog):
    from app.core.request_cancellation import (
        SqlRequestCancelled,
        bind_request_id,
        reset_request_id,
        sql_request_cancellations,
    )
    from app.database.mysql import MySqlSession

    execution = sql_request_cancellations.activate('welding-cursor-cancellation')

    class Cursor:
        def execute(self, *args):
            sql_request_cancellations.cancel(execution)
        def fetchmany(self, limit):
            return []
        def close(self):
            raise RuntimeError('private-cleanup-secret')
    session = MySqlSession(SimpleNamespace(cursor=lambda **kwargs: Cursor()))
    token = bind_request_id(execution)
    try:
        with pytest.raises(SqlRequestCancelled):
            session.fetch('SELECT 1')
    finally:
        reset_request_id(token)
        sql_request_cancellations.finish(execution)
    assert 'private-cleanup-secret' not in caplog.text


def test_failed_rollback_still_closes_and_discards_pool():
    from app.core.request_cancellation import SqlRequestCancelled
    calls = []
    class Connection:
        def start_transaction(self, **kwargs):
            pass
        def rollback(self):
            calls.append('rollback')
            raise RuntimeError('broken protocol')
        def close(self):
            calls.append('close')
    client = mysql_client(welding_settings())
    client._pool = SimpleNamespace(get_connection=Connection)
    with pytest.raises(SqlRequestCancelled):
        with client.snapshot():
            raise SqlRequestCancelled('cancelled')
    assert calls == ['rollback', 'close']
    assert client._pool is None


def test_failed_pool_checkout_does_not_poison_later_requests():
    def broken():
        raise RuntimeError('broken protocol')
    client = mysql_client(welding_settings())
    client._pool = SimpleNamespace(get_connection=broken)
    with pytest.raises(MySqlUnavailable):
        with client.snapshot():
            pytest.fail('broken pool must not yield')
    assert client._pool is None


def test_readonly_repeatable_snapshot_rollback_and_secret_redaction(caplog):
    calls = []
    class Connection:
        def start_transaction(self, **kwargs):
            calls.append(kwargs)
        def rollback(self):
            calls.append('rollback')
        def close(self):
            calls.append('close')
    client = mysql_client(welding_settings())
    client._pool = SimpleNamespace(get_connection=Connection)
    with pytest.raises(MySqlUnavailable):
        with client.snapshot():
            raise RuntimeError('password=secret@10.0.0.1')
    assert calls == [{'isolation_level': 'REPEATABLE READ', 'consistent_snapshot': True, 'readonly': True}, 'rollback', 'close']
    records = [safe_record(record, 'web', 'test') for record in caplog.records]
    assert any('exception' in record for record in records)
    assert 'secret@10.0.0.1' not in repr(records)


@pytest.mark.parametrize('code,message', [(1045, '认证失败'), (1142, '权限不足'), (1054, '表结构')])
def test_source_failures_explain_safe_error_category(code, message):
    class DriverError(RuntimeError):
        errno = code
    def unavailable():
        raise DriverError('private-password@private-host')
    client = mysql_client(welding_settings())
    client._pool = SimpleNamespace(get_connection=unavailable)
    with pytest.raises(MySqlUnavailable, match=message) as error:
        with client.snapshot():
            pass
    assert 'private' not in str(error.value)


def test_welding_connection_boundary_validates_timezone_without_echoing_secrets():
    from app.services.database_configuration import WeldingConnectionRequest
    with pytest.raises(ValidationError):
        WeldingConnectionRequest(timezone='invalid')
    from app.services.configuration_diagnostics import safe_value
    assert safe_value('private', 'DATABASE_SOURCES_JSON') == '已配置'


def test_source_audit_keeps_core_results_when_optional_tables_are_not_authorized():
    import json
    import runpy
    from pathlib import Path

    from mysql.connector.errors import ProgrammingError
    class Session:
        def fetch(self, sql, *args, **kwargs):
            if 'production_stats' in sql or 'weld_plan_info_table' in sql:
                raise ProgrammingError(msg='private-driver-details', errno=1142)
            if 'SHOW GRANTS' in sql:
                return [{'grant': 'GRANT SELECT ON test.* TO reader'}]
            if sql.startswith('SHOW'):
                return []
            return [{'total': 0, 'updated_at': None}]
    class Client:
        @contextmanager
        def snapshot(self):
            yield Session()
    script = runpy.run_path(str(Path(__file__).resolve().parents[3] / 'scripts' / 'check_welding.py'))
    result = script['inspect_source'](Client())
    assert result['tables']['weld_info_table']['total'] == 0
    assert result['tables']['production_stats']['error_code'] == 1142
    assert 'private-driver-details' not in json.dumps(result)


def test_connection_pool_default_matches_execution_capacity_and_remains_readonly(monkeypatch):
    from contextvars import ContextVar

    import mysql.connector.pooling

    from app import config
    from app.api.workloads import build_workloads
    monkeypatch.setattr(config, '_environment', ContextVar('test-welding-config', default={}))
    captured = {}
    class Connection:
        def start_transaction(self, **values):
            captured['transaction'] = values
        def rollback(self):
            captured['rollback'] = True
        def close(self):
            captured['closed'] = True
    def pool(**values):
        captured.update(values)
        return SimpleNamespace(get_connection=Connection)
    monkeypatch.setattr(mysql.connector.pooling, 'MySQLConnectionPool', pool)
    cfg = welding_settings()
    query_pool = build_workloads(cfg, SqlCapacity(cfg))['query']
    assert query_pool._threads.total_tokens == cfg.http_query_max_concurrent
    assert query_pool.max_waiters == cfg.http_max_waiters and query_pool.queue_timeout_seconds == cfg.sql_queue_timeout_seconds
    with mysql_client(cfg).snapshot() as session:
        assert session.timeout == 120
    assert captured['pool_size'] == 4 and captured['use_pure']
    assert captured['transaction'] == {'isolation_level': 'REPEATABLE READ', 'consistent_snapshot': True, 'readonly': True}
    assert captured['rollback'] and captured['closed']


@pytest.mark.parametrize('name,code,category', [
    ('PoolError', None, 'connection_pool_exhausted'),
    ('ReadTimeoutError', None, 'query_timeout'),
    ('DriverError', 3024, 'query_timeout'),
    ('DriverError', 1064, 'sql_error'),
    ('DriverError', 2003, 'connection_failed'),
    ('DriverError', 1054, 'schema_mismatch'),
])
def test_source_capacity_timeout_sql_and_connection_errors_remain_distinct(name, code, category, caplog):
    error = type(name, (RuntimeError,), {'errno': code})('private-credentials-and-SQL')
    def broken():
        raise error
    client = mysql_client(welding_settings())
    pool = SimpleNamespace(get_connection=broken)
    client._pool = pool
    client._pool = pool
    with pytest.raises(MySqlUnavailable) as caught:
        with client.snapshot():
            pytest.fail('broken source must not yield')
    assert caught.value.category == category
    records = [safe_record(record, 'web', 'test') for record in caplog.records]
    assert any(record.get('exception', {}).get('type') == name for record in records)
    assert 'private' not in str(caught.value) + repr(records)
    assert (client._pool is pool) == (category == 'connection_pool_exhausted')

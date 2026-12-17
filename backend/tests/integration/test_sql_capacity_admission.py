"""Offline SQL boundary/load checks: real lock files, blocking driver substitutes."""


from concurrent.futures import ThreadPoolExecutor
import multiprocessing as mp
from threading import Event, Lock
from time import sleep
from types import SimpleNamespace
import sys
import pytest
from app.core.sql_capacity import SqlCapacityError, sql_identity
from app.core.report_deadline import operation_deadline, remaining_seconds, ReportOperationTimeout
from app.core.request_cancellation import bind_request_id, reset_request_id, sql_request_cancellations, SqlRequestCancelled
from app.database.sqlserver import SqlServerClient
from app.database.mysql import MySqlClient, MySqlUnavailable


from tests.sql_capacity_fixtures import OdbcConnection
from tests.sql_capacity_fixtures import _process_slot
from tests.sql_capacity_fixtures import capacity
from tests.sql_capacity_fixtures import source
from tests.sql_capacity_fixtures import usage
from tests.sql_capacity_fixtures import wait_until


def test_twenty_arrivals_obey_all_three_limits_and_lock_files_do_not_grow_per_query(tmp_path):
    resource = capacity(tmp_path)
    configs = [source('a'), source('b')]
    resource.register_sources(configs)
    guard = Lock()
    active, peaks = {}, {}
    def query(index):
        config = configs[index % 2]
        line = f'line-{index % 4}'
        with sql_identity(line), resource.slot(config):
            keys = ('global', f'source:{config.id}', line)
            with guard:
                for key in keys:
                    active[key] = active.get(key, 0) + 1
                    peaks[key] = max(peaks.get(key, 0), active[key])
            sleep(.01)
            with guard:
                for key in keys: active[key] -= 1
        return index
    with ThreadPoolExecutor(max_workers=20) as pool:
        assert sorted(pool.map(query, range(20))) == list(range(20))
    assert peaks['global'] <= 3
    assert all(value <= (2 if key.startswith('source:') else 1) for key, value in peaks.items() if key != 'global')
    files = set(resource.directory.glob('*.lock'))
    for index in range(100): query(index)
    assert set(resource.directory.glob('*.lock')) == files
    assert all(row['executing'] == row['waiting'] == 0 for row in resource.status()['items'])


def test_saturated_source_and_full_waiting_queue_do_not_reserve_unrelated_permits(tmp_path):
    resource = capacity(tmp_path)
    a, b = source('a', sql_max_concurrent=1), source('b')
    resource.register_sources([a, b])
    resource.wait_limit = 2
    entered = Event()
    def blocked():
        entered.set()
        with resource.slot(a): pass
    with ThreadPoolExecutor(max_workers=2) as pool, resource.slot(a):
        jobs = [pool.submit(blocked) for _ in range(2)]
        wait_until(lambda: usage(resource)['waiting'] == 2)
        with pytest.raises(SqlCapacityError) as busy:
            with resource.slot(a): pass
        assert busy.value.reason == 'queue_full'
        with resource.slot(b):
            assert usage(resource)['executing'] == 2
    for job in jobs: job.result()
    assert usage(resource)['rejected'] == 1


@pytest.mark.parametrize('action', ['timeout', 'cancel', 'deadline'])
def test_waiting_timeout_cancellation_and_total_deadline_release_tickets(tmp_path, action):
    resource = capacity(tmp_path)
    resource.timeout = .05 if action == 'timeout' else 1
    config = source(sql_max_concurrent=1)
    resource.register_sources([config])
    request = sql_request_cancellations.activate('sql-wait-test')
    def waiting():
        token = bind_request_id(request)
        try:
            with operation_deadline(.05 if action == 'deadline' else 2), resource.slot(config): pass
        finally:
            reset_request_id(token)
    with ThreadPoolExecutor(max_workers=1) as pool, resource.slot(config):
        job = pool.submit(waiting)
        wait_until(lambda: usage(resource)['waiting'] == 1)
        if action == 'cancel': sql_request_cancellations.cancel(request)
        with pytest.raises(SqlRequestCancelled if action == 'cancel' else ReportOperationTimeout if action == 'deadline' else SqlCapacityError):
            job.result(timeout=2)
        assert usage(resource)['waiting'] == 0
        assert usage(resource)['timeouts'] == (0 if action == 'cancel' else 1)
    sql_request_cancellations.finish(request)
    with resource.slot(config): pass
    assert usage(resource)['executing'] == 0


def test_nested_deadlines_cannot_extend_the_outer_operation():
    with operation_deadline(.1):
        before = remaining_seconds()
        with operation_deadline(10):
            assert 0 < remaining_seconds() <= before


@pytest.mark.parametrize('mode', ['fetch', 'stream', 'result_sets', 'connect_failure', 'query_failure'])
def test_sqlserver_holds_one_permit_until_the_connection_or_stream_closes(tmp_path, monkeypatch, mode):
    resource = capacity(tmp_path)
    config = source()
    resource.register_sources([config])
    connection = OdbcConnection(resource, failure=mode == 'query_failure')
    def connect(*args, **kwargs):
        assert kwargs == {'readonly': True}
        if mode == 'connect_failure': raise TimeoutError('connect timeout')
        return connection
    monkeypatch.setitem(sys.modules, 'pyodbc', SimpleNamespace(connect=connect, Error=TimeoutError))
    client = SqlServerClient(config, capacity=resource)
    with sql_identity('line-a'):
        if mode == 'stream':
            rows = client.iter_rows('SELECT value', ())
            assert next(rows) == {'value': 1}
            assert usage(resource)['executing'] == 1
            rows.close()
        elif mode in ('connect_failure', 'query_failure'):
            with pytest.raises(TimeoutError): client.fetch_all('SELECT value', ())
        elif mode == 'result_sets':
            assert client.fetch_result_sets('SELECT value', ()) == [[{'value': 1}]]
        else:
            assert client.fetch_all('SELECT value', ()) == [{'value': 1}]
    assert usage(resource)['executing'] == usage(resource)['waiting'] == 0


@pytest.mark.parametrize('source_limit', [2, 3])
def test_mysql_admits_before_pool_checkout_and_returns_each_independent_transaction(tmp_path, monkeypatch, source_limit):
    resource = capacity(tmp_path)
    config = source('mysql', 'mysql', pool_size=2, sql_max_concurrent=source_limit)
    resource.register_sources([config])
    client = MySqlClient(config, capacity=resource)
    active = [0, 0]
    guard = Lock()
    transactions = []
    class Connection:
        def start_transaction(self, **options): transactions.append((id(self), options))
        def rollback(self): assert usage(resource)['executing'] > 0
        def close(self):
            assert usage(resource)['executing'] > 0
            with guard: active[0] -= 1
    def checkout():
        with guard:
            active[0] += 1
            active[1] = max(active)
            assert active[0] <= 2, 'pool exhausted before admission'
        return Connection()
    monkeypatch.setattr('mysql.connector.pooling.MySQLConnectionPool', lambda **kw: SimpleNamespace(get_connection=checkout))
    def query(_):
        with client.snapshot(): sleep(.01)
    with ThreadPoolExecutor(max_workers=20) as pool: list(pool.map(query, range(20)))
    assert active[0] == 0 and active[1] <= 2
    assert len(transactions) == 20
    assert all(options == dict(isolation_level='REPEATABLE READ', consistent_snapshot=True, readonly=True) for _, options in transactions)
    assert usage(resource)['executing'] == usage(resource)['waiting'] == 0


@pytest.mark.parametrize('failure', ['checkout', 'begin', 'query', 'cancel'])
def test_mysql_failure_and_cancellation_restore_shared_and_local_pool_slots(tmp_path, monkeypatch, failure):
    resource = capacity(tmp_path)
    client = MySqlClient(source('mysql', 'mysql', pool_size=1, sql_max_concurrent=1), capacity=resource)
    failing = [True]
    cleanup = []
    class Connection:
        def start_transaction(self, **options):
            if failing[0] and failure == 'begin': raise TimeoutError('transaction timeout')
        def rollback(self): cleanup.append('rollback')
        def close(self): cleanup.append('close')
    def checkout():
        if failing[0] and failure == 'checkout': raise TimeoutError('connection timeout')
        return Connection()
    monkeypatch.setattr('mysql.connector.pooling.MySQLConnectionPool', lambda **kw: SimpleNamespace(get_connection=checkout))
    with pytest.raises(SqlRequestCancelled if failure == 'cancel' else MySqlUnavailable):
        with client.snapshot():
            if failure == 'cancel': raise SqlRequestCancelled('cancelled')
            raise TimeoutError('query timeout')
    assert usage(resource)['executing'] == usage(resource)['waiting'] == 0
    assert cleanup == ([] if failure == 'checkout' else ['rollback', 'close'])
    failing[0] = False
    with client.snapshot():
        assert usage(resource)['executing'] == 1
    assert usage(resource)['executing'] == 0


def test_web_and_worker_processes_share_source_capacity_and_crash_releases_it(tmp_path):
    resource = capacity(tmp_path)
    config = source(sql_max_concurrent=1)
    resource.register_sources([config])
    ctx = mp.get_context('spawn')
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_process_slot, args=(str(tmp_path), child))
    try:
        with resource.slot(config):
            process.start()
            assert parent.poll(5) and parent.recv() == 'waiting'
            assert not parent.poll(.1)
        assert parent.poll(5) and parent.recv() == 'entered'
        resource.timeout = .05
        with pytest.raises(SqlCapacityError):
            with resource.slot(config): pass
        process.terminate()
        process.join(5)
        assert not process.is_alive()
        with resource.slot(config): pass
    finally:
        if process.is_alive(): process.kill(); process.join(5)
        parent.close(); child.close()

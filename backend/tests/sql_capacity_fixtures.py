from pathlib import Path
from time import monotonic, sleep
from app.core.sql_capacity import SqlCapacity
from app.models.database_sources import DatabaseSourceConfig
from tests.line_fixtures import configuration


def source(key='a', engine='sqlserver', **changes):
    values = dict(id=key, name=key, engine=engine, host='offline.test', port=3306 if engine == 'mysql' else 1433,
                  database='offline', username='reader', password='test-only')
    return DatabaseSourceConfig(**(values | changes))


def capacity(root, **changes):
    return SqlCapacity(configuration(root, sql_global_max_concurrent=3, sqlserver_default_max_concurrent=2,
        sql_line_max_concurrent=1, sql_global_max_waiters=32, sql_queue_timeout_seconds=2, **changes))


def wait_until(condition):
    until = monotonic() + 3
    while not condition():
        assert monotonic() < until, 'resource state did not settle'
        sleep(.005)


def usage(resource, kind='global'):
    return next(row for row in resource.status()['items'] if row['resource_type'] == kind)


class OdbcConnection:
    timeout = 0
    def __init__(self, resource, *, failure=False):
        self.resource = resource
        self.failure = failure
        self.description = [('value',)]
        self.batches = [[(1,)], []]
        self.closed = False
    def cursor(self): return self
    def execute(self, sql, values):
        assert usage(self.resource)['executing'] >= 1
        if self.failure: raise TimeoutError('driver test failure')
    def fetchall(self): return [(1,)]
    def fetchmany(self, size): return self.batches.pop(0)
    def nextset(self): return False
    def close(self):
        assert usage(self.resource)['executing'] >= 1
        self.closed = True
    def cancel(self): pass


def _process_slot(root, channel):
    resource = capacity(Path(root))
    config = source(sql_max_concurrent=1)
    resource.register_sources([config])
    channel.send('waiting')
    with resource.slot(config):
        channel.send('entered')
        sleep(20)

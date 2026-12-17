from datetime import datetime
from contextlib import contextmanager
from zoneinfo import ZoneInfo
import pytest
from app.modules.reports.provider import report_providers
from app.runtime.database import database_context
from app.scheduler import SchedulerProcess


@pytest.fixture
def clock(monkeypatch):
    value = [datetime(2026, 11, 3, 12, tzinfo=ZoneInfo('Asia/Shanghai')).timestamp(), 0.0]
    class ClockDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(value[0], tz)
    monkeypatch.setattr('app.scheduler.datetime', ClockDateTime)
    monkeypatch.setattr('app.modules.welding.service.datetime', ClockDateTime)
    monkeypatch.setattr('app.modules.cutting.reports.datetime', ClockDateTime)
    monkeypatch.setattr('app.scheduler.time', lambda: value[0])
    monkeypatch.setattr('app.scheduler.monotonic', lambda: value[1])
    monkeypatch.setattr('app.worker.monotonic', lambda: value[1])
    monkeypatch.setattr('app.worker.time', lambda: value[0])
    monkeypatch.setattr('app.database.coordination.time', lambda: value[0])
    return value


def advance(clock, seconds):
    clock[0] += seconds
    clock[1] += seconds


def trace_sql(database, monkeypatch):
    from psycopg import Cursor
    statements = []
    class ObservedCursor(Cursor):
        def execute(self, query, *args, **kwargs):
            statements.append(query if isinstance(query,str) else query.as_string(self.connection))
            return super().execute(query,*args,**kwargs)
    original = database.pool.connection
    @contextmanager
    def connect(**options):
        with original(**options) as connection:
            before = connection.cursor_factory
            connection.cursor_factory = ObservedCursor
            try:
                yield connection
            finally:
                connection.cursor_factory = before
    monkeypatch.setattr(database.pool, 'connection', connect)
    return statements


def snapshot_plan_keys(process: SchedulerProcess) -> set[str]:
    return {process.repository.snapshot_task_key(line_id, payload)
            for line_id, provider in report_providers(database_context(process.runtime))
            for payload, _ in provider.refresh_plan()}

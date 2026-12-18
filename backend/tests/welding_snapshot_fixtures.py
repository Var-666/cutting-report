from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from app.database.coordination import CoordinationRepository
from app.database.mysql import MySqlUnavailable
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import (
    JOB_SNAPSHOT_LIMIT,
    WeldingService,
)
from app.scheduler import SchedulerProcess
from tests.line_fixtures import welding_settings
from tests.postgres_fixtures import state_settings
from tests.welding_statistics_fixtures import Repository


class Source(Repository):
    def __init__(self):
        super().__init__()
        self.down = False
        self.count = 3
        self.invalid_rows = 0
        self.daily_rows = []
        self.equipment_rows = []
        self.workpiece_rows = []
        self.workpiece_job_rows = []
        self.workpiece_reads = []

    def close(self):
        self.closed = True

    @contextmanager
    def snapshot(self):
        self.calls['sessions'] += 1
        if self.down:
            raise MySqlUnavailable('源库暂不可用')
        yield self

    def summary(self, session, query):
        return {**super().summary(session, query), 'source_rows': self.count + self.invalid_rows,
                'invalid_time_rows': self.invalid_rows, 'job_count': self.count,
                'weld_length_m': 6, 'working_hours': 2, 'involved_part_count': 2, 'flat_length_m': 6}

    def daily(self, *args):
        super().daily(*args)
        return [dict(row) for row in self.daily_rows]

    def equipment(self, *args):
        super().equipment(*args)
        return [dict(row) for row in self.equipment_rows]

    def part_statistics(self, session, query):
        self.calls['part_statistics'] += 1
        return super().part_statistics(session, query)

    def speed_distribution(self, session, query):
        self.calls['speed_distribution'] += 1
        return super().speed_distribution(session, query)

    def workpieces(self, session, query):
        return [dict(row) for row in self.workpiece_rows]

    def jobs(self, session, query, *, limit, total, workpiece_only=False, workpiece_serials=()):
        self.calls['jobs'] += 1
        if workpiece_only:
            self.workpiece_reads.append((workpiece_serials, total, limit))
            return [dict(row) for row in self.workpiece_job_rows], total
        total = self.count if total is None else total
        if limit == JOB_SNAPSHOT_LIMIT:
            ids = range(total, 0, -1) if total < limit else []
        else:
            ids = [query.page]
        start = datetime.combine(query.start, datetime.min.time())
        return [{'id': job_id, 'serial_number': 'part', 'project_no': 'P01', 'project_name': '演示项目',
                 'weld_lenght': (2000, 1000, 3000)[(job_id - 1) % 3], 'used_time': 2400,
                 'start_time': str(start + timedelta(hours=job_id - 1)),
                 'end_time': str(start + timedelta(hours=job_id - 1, minutes=40)),
                 'project_status': 'linked'} for job_id in ids], total

    def parts(self, session, query, *, limit, total):
        self.calls['parts'] += 1
        return [{'id': query.page, 'serial_number': 'part'}], self.count if total is None else total

    def daily_by_project(self, session, query, *, limit=None):
        self.calls['daily_by_project'] += 1
        return [{'production_date': query.start.isoformat(), 'project_no': f'P{query.page}'}], self.count


def query(**changes):
    return WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 27), **changes)


@pytest.fixture
def configured(tmp_path, postgres_state):
    cfg = welding_settings(project_root=tmp_path, data_source_mode='demo', weld_enabled=True,
                   worker_database_auth_enabled=False, file_database_enabled=False, llm_enabled=False,
                   alarm_monitor_enabled=False, energy_api_enabled=False)
    cfg = state_settings(cfg, postgres_state)
    database = postgres_state[0]
    snapshots = ReportSnapshotRepository(database)
    queue = CoordinationRepository(database)
    source = Source()
    service = WeldingService(cfg, source, snapshots=snapshots, coordination=queue)
    return cfg, snapshots, queue, source, service


def expire(service, snapshots, selected, report_type='daily'):
    key = service._snapshot_key(selected, report_type)
    old = snapshots.get(key)
    snapshots.save(replace(old, expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    service.snapshot_service.revision.publish()
    return old


def welding_only_scheduler(runtime, context):
    from tests.web_fixtures import FixedDatabaseRuntime

    lines = {'welding': context.lines['welding']}
    return SchedulerProcess(replace(runtime, database_runtime=FixedDatabaseRuntime(replace(context, lines=lines))))

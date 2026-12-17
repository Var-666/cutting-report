from collections import Counter
from contextlib import contextmanager

import pytest

from app.modules.welding.repository import WeldingRepository


class Repository(WeldingRepository):
    def __init__(self):
        self.device_nos = ()
        self.client = self
        self.calls = Counter()
        self.revision = '2026-10-27 10:00:00'
        self.fail = False

    @contextmanager
    def snapshot(self):
        yield self

    def fetch(self, sql, *args, **kwargs):
        self.calls['sql'] += 1
        if 'AS unlinked' in sql:
            return [{'unlinked': 0, 'ambiguous': 0}]
        if 'AS part_row_count' in sql:
            return [{'part_row_count': 3, 'ambiguous_part_rows': 0, 'invalid_part_rows': 0, 'part_actual_length_m': 2}]
        return []

    def source_info(self, session):
        self.calls['source'] += 1
        return {'devices': [0], 'updated_at': {'jobs': self.revision, 'empty_seams': None}}

    def summary(self, session, query):
        self.calls['summary'] += 1
        if self.fail:
            raise ValueError('source failed')
        return {'source_rows': 3, 'job_count': 3, **dict.fromkeys([
            'invalid_time_rows', 'invalid_serial_rows', 'invalid_length_rows',
            'invalid_duration_rows', 'unverified_state_rows'], 0)}

    def daily(self, *args):
        self.calls['daily'] += 1
        return []

    def equipment(self, *args):
        self.calls['equipment'] += 1
        return []

    def statistics(self, session, query):
        return self.summary(session, query), self.daily(session, query), self.equipment(session, query), [], {'unlinked': 0, 'ambiguous': 0}

    def part_statistics(self, session, query):
        return [], {'part_row_count': 3, 'ambiguous_part_rows': 0, 'invalid_part_rows': 0, 'part_actual_length_m': 2}

    def jobs(self, session, query, *, limit, total):
        self.calls['jobs'] += 1
        assert total == 3
        return [{'id': query.page, 'serial_number': 'part'}], total

    def parts(self, session, query, *, limit, total):
        self.calls['parts'] += 1
        assert total == 3
        return [{'id': query.page, 'serial_number': 'part'}], total


@pytest.fixture
def aggregate_groups():
    daily = [{'production_date': f'2026-10-0{day}', 'weld_length_m': length, 'job_count': int(day <= 3)}
             for day, length in ((1, 4), (2, None), (3, 0), (4, 4))]
    equipment = [{'device_no': device, 'robot_no': robot, 'weld_length_m': length, 'job_count': int(index < 3)}
                 for index, (device, robot, length) in enumerate(((None, None, 4), (None, 0, 4), (0, None, 4), (0, 0, 4),
                                                                 (0, 2, None), (2, None, 0), (2, 0, 4), (2, 3, 4)))]
    return daily, equipment

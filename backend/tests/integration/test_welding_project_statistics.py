"""Exercise the generated SELECTs on isolated data; not a MySQL performance benchmark."""
import calendar
import re
import sqlite3
from contextlib import nullcontext
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from tests.line_fixtures import welding_settings
from app.modules.welding.repository import WeldingRepository
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import WeldingService


@pytest.fixture
def project_statistics(tmp_path):
    connection = sqlite3.connect(':memory:')
    connection.row_factory = sqlite3.Row
    connection.create_function('CHAR_LENGTH', 1, lambda value: len(value) if value is not None else None)
    connection.create_function('regexp', 2, lambda pattern, value: bool(re.search(pattern, value)) if value is not None else None)
    connection.create_function('LEFT', 2, lambda value, length: value[:length] if value is not None else None)
    connection.create_function('CONCAT', -1, lambda *values: ''.join(map(str, values)) if None not in values else None)
    connection.create_function('SUBSTRING_INDEX', 3, lambda value, separator, count: separator.join(value.split(separator)[:count]))
    def last_day(value):
        parsed = date.fromisoformat(value)
        return parsed.replace(day=calendar.monthrange(parsed.year, parsed.month)[1]).isoformat()
    connection.create_function('LAST_DAY', 1, last_day)
    connection.create_function('DAY', 1, lambda value: int(value[-2:]))
    connection.executescript('''
        CREATE TABLE weld_info_table (
            serial_number TEXT COLLATE NOCASE, device_no INT, robot_no INT, weld_type INT,
            state INT, end_time TEXT, weld_lenght REAL, used_time REAL, id INTEGER PRIMARY KEY,
            riser_no INT, welding_seam_no INT, weld_task_serial_number INT, weld_speed REAL,
            wrap_angle_lenght REAL, start_time TEXT, update_date TEXT);
        CREATE TABLE weld_part_info_table (
            id INT, serial_number TEXT COLLATE NOCASE, project_no TEXT, project_name TEXT,
            section_no TEXT, part_no TEXT, state INT, reality_lenght REAL,
            used_time REAL, weld_used_time REAL, weld_rate REAL, arc_rate REAL,
            device_no INT, theory_lenght REAL, start_time TEXT, end_time TEXT, update_date TEXT);
    ''')
    parts = [('A', 'P1', 2000, 0), ('B', 'P1', 3000, 3), ('C', 'P2', 4000, 0),
             ('D', 'P2', 1000, 0), ('D', 'P3', 2000, 3), ('unknown', 'P1', 100000, 0),
             ('E', 'P4', 10000, 0), ('F', 'P5', 5000, 0), ('G', 'P6', -1000, 0)]
    connection.executemany('INSERT INTO weld_part_info_table (id, serial_number, project_no, project_name, section_no, part_no, state, reality_lenght, used_time, weld_used_time, weld_rate, arc_rate) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        [(index, serial, project, project, 'section', f'part-{index}', state, length,
          -1 if serial == 'G' else 10, 5, .5, .5) for index, (serial, project, length, state) in enumerate(parts, 1)])
    jobs = [('A', 0, '2026-10-28 10:00:00'), ('A', 0, '2026-10-28 11:00:00'),
            ('B', 1, '2026-10-28 10:00:00'), ('C', 1, '2026-10-28 10:00:00'),
            ('D', 0, '2026-10-28 10:00:00'), ('unknown', 0, '2026-10-28 10:00:00'),
            ('E', 0, '2026-10-28 25:00:00'), ('F', 0, '2026-10-27 10:00:00'),
            ('G', 0, '2026-10-28 10:00:00')]
    connection.executemany('INSERT INTO weld_info_table (serial_number, device_no, robot_no, weld_type, state, end_time, weld_lenght, used_time) VALUES (?, ?, 0, 1, 0, ?, 1000, 10)', jobs)
    class Session:
        queries = []
        def fetch(self, sql, values=(), **kwargs):
            self.queries.append(sql)
            # SQLite needs quoted LEFT and positional placeholders; all joins/predicates are unchanged.
            sql = sql.replace('LEFT(', '"LEFT"(').replace('%s', '?').replace('LIMIT 18446744073709551615', 'LIMIT -1')
            return [dict(row) for row in connection.execute(sql, values).fetchall()]
    session = Session()
    service = WeldingService(welding_settings(project_root=tmp_path), WeldingRepository(None))
    try:
        yield service, session
    finally:
        connection.close()


@pytest.mark.parametrize(('filters', 'expected_projects', 'count', 'ambiguous', 'length', 'invalid'), [
    ({}, [('P1', 2, 5), ('P2', 1, 4), ('P6', 1, 0)], 7, 2, None, 1),
    ({'project_no': 'P1'}, [('P1', 2, 5)], 2, 0, 5, 0),
    ({'project_no': 'P2'}, [('P2', 1, 4)], 2, 1, None, 0),
    ({'part_state': 0, 'device_no': 0}, [('P1', 1, 2), ('P6', 1, 0)], 4, 1, None, 1),
    ({'serial_number': 'absent'}, [], 0, 0, 0, 0),
])
def test_project_statistics_preserve_unique_ownership_filters_and_units(project_statistics, filters, expected_projects, count, ambiguous, length, invalid):
    service, session = project_statistics
    query = WeldingQuery(start=date(2026, 10, 28), end=date(2026, 10, 28), **filters)
    projects, speeds, totals = service._report_statistics(session, 'parts', query)
    assert [(row['project_no'], row['part_count'], row['cumulative_actual_length_m']) for row in projects] == expected_projects
    assert totals == {'part_row_count': count, 'ambiguous_part_rows': ambiguous, 'part_actual_length_m': length, 'invalid_part_rows': invalid}
    assert speeds == []
    assert len(session.queries) == 1
    assert all('FROM weld_part_info_table owner WHERE' not in sql for sql in session.queries)
    assert 'FROM weld_info_table part_job' in session.queries[0]


def test_daily_by_project_deduplicates_counts_and_keeps_unassigned_length(project_statistics):
    service, session = project_statistics
    query = WeldingQuery(start=date(2026, 10, 27), end=date(2026, 10, 28), group_by_project=True)
    rows, total = service.repository.daily_by_project(session, query)
    assert total == 6
    assert [(row['production_date'], row['project_no'], row['project_status'], row['weld_length_m'], row['involved_part_count']) for row in rows] == [
        ('2026-10-28', None, 'ambiguous', 1, 1),
        ('2026-10-28', None, 'unassigned', 1, 0),
        ('2026-10-28', 'P1', 'linked', 3, 2),
        ('2026-10-28', 'P2', 'linked', 1, 1),
        ('2026-10-28', 'P6', 'linked', 1, 1),
        ('2026-10-27', 'P5', 'linked', 1, 1),
    ]
    assert [row['welding_time'] for row in rows] == pytest.approx([10 / 3600, 10 / 3600, 30 / 3600, 10 / 3600, 10 / 3600, 10 / 3600])
    assert all(row['waiting_time'] is None for row in rows)
    filtered = query.model_copy(update={'project_no': 'P2', 'page_size': 1, 'page': 2})
    matched, total = service.repository.daily_by_project(session, filtered)
    assert total == 2
    assert [row['project_no'] for row in matched] == ['P2']
    assert service.repository.daily_by_project(session, query, limit=6) == ([], 6)


def test_daily_wait_uses_each_device_cutoff_and_preserves_unknowns(project_statistics, monkeypatch):
    service, session = project_statistics
    service.repository = WeldingRepository(SimpleNamespace(snapshot=lambda: nullcontext(session)), device_nos=(0, 1, 2, 3, 4, 5))

    class CurrentTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 10, 28, 17, 30, tzinfo=tz)

    monkeypatch.setattr('app.modules.welding.service.datetime', CurrentTime)
    session.fetch("ATTACH DATABASE ':memory:' AS xirobot")
    session.fetch('CREATE TABLE xirobot.common_para_table_production_data_magnet_server '
                  '(id INTEGER PRIMARY KEY, para_station TEXT, para_name TEXT, para_0 TEXT)')
    for station, name, value in [
        ('设备0-2026.10.28-运行时间', 'dTime', '3600'),
        ('设备0-2026.10.28-运行时间', 'strTime', '10:00:00'),
        ('设备0-2026.10.28-运行时间', 'dTime', '36000.000000'),
        ('设备0-2026.10.28-更新时间', 'strUpdateTime', '2026-10-28 17:00:00'),
        ('设备0-2026.10.28-线扫时间', 'dTime', '600'),
        ('设备0-2026.10.27-运行时间', 'dTime', '70000'),
        ('设备1-2026.10.28-运行时间', 'dTime', '18000'),
        ('设备1-2026.10.28-更新时间', 'strUpdateTime', '2026-10-28 17:30:00'),
        ('设备2-2026.10.28-运行时间', 'dTime', '7200'),
        ('设备3-2026.10.28-运行时间', 'dTime', '600'),
        ('设备3-2026.10.28-更新时间', 'strUpdateTime', '2026-10-28 17:00:00'),
        ('设备4-2026.10.28-运行时间', 'dTime', '3600'),
        ('设备4-2026.10.28-更新时间', 'strUpdateTime', '2026-10-28 17:00:00'),
        ('设备5-2026.10.28-运行时间', 'dTime', '7200'),
        ('设备5-2026.10.28-更新时间', 'strUpdateTime', '2026-10-28 17:00:00'),
        ('设备6-2026.10.28-运行时间', 'dTime', '600'),
    ]:
        session.fetch('INSERT INTO xirobot.common_para_table_production_data_magnet_server '
                      '(para_station, para_name, para_0) VALUES (%s,%s,%s)', (station, name, value))
    session.fetch('DELETE FROM weld_info_table')
    for values in [
        ('previous-day', 0, 0, '2026-10-27 23:59:59', 3600),
        ('weld-a', 0, 0, '2026-10-28 16:30:00', 3600),
        ('weld-a', 0, 1, '2026-10-28 16:30:00', 3600),
        ('weld-b', 0, 0, '2026-10-28 17:00:00', 1800),
        ('weld-c', 0, 0, '2026-10-28 17:00:01', 3600),
        ('weld-c', 1, 0, '2026-10-28 17:00:01', 3600),
        ('invalid-duration', 3, 0, '2026-10-28 16:00:00', None),
        ('longer-than-power', 4, 0, '2026-10-28 16:00:00', 7200),
    ]:
        session.fetch('INSERT INTO weld_info_table (serial_number,device_no,robot_no,end_time,used_time,weld_lenght,weld_type) '
                      'VALUES (%s,%s,%s,%s,%s,1000,1)', values)

    day = date(2026, 10, 28)
    rows = service.daily_wait(day, None).rows
    assert [(row.device_no, row.power_on_hours, row.welding_hours, row.waiting_hours) for row in rows] == [
        (0, 10, 1.5, 8.5), (1, 5, 1, 4), (2, 2, None, None), (3, 600 / 3600, None, None),
        (4, 1, 2, None), (5, 2, 0, 2),
    ]
    assert rows[0].data_as_of.isoformat() == '2026-10-28T17:00:00+08:00'
    assert rows[2].data_as_of is None
    assert service.daily_wait(day, 0).rows == rows[:1]
    assert not service.daily_wait(day, 6).rows


def test_shared_source_scope_applies_to_parts_seams_and_direct_drilldown(project_statistics):
    from app.modules.welding.repository import SEAM_FIELDS
    _, session = project_statistics
    session.fetch("UPDATE weld_part_info_table SET device_no=CASE WHEN serial_number IN ('B','C') THEN 1 ELSE 0 END")
    columns = ','.join(f'{name} ' + ('INTEGER' if name in ('id', 'device_no', 'robot_no') else 'TEXT') for name in SEAM_FIELDS.split(', '))
    session.fetch(f'CREATE TABLE welding_seam_info_table ({columns})')
    session.fetch("INSERT INTO welding_seam_info_table(id, serial_number, device_no, robot_no) VALUES (1,'A',0,2),(2,'A',1,3)")
    repository = WeldingRepository(None, device_nos=(0,))
    selected = WeldingQuery(start=date(2026, 10, 28), end=date(2026, 10, 28))
    projects, totals = repository.part_statistics(session, selected)
    p1 = next(row for row in projects if row['project_no'] == 'P1')
    assert p1['part_count'] == 1 and p1['cumulative_actual_length_m'] == 2
    part = repository.part(session, 1)
    assert part['serial_number'] == 'A'
    assert repository.part(session, 2) is None
    rows, total, ambiguous = repository.seams(session, part, 1, 10)
    assert not ambiguous and total == 1
    assert [row['id'] for row in rows] == [1]
    assert rows[0]['robot_no'] == 2, 'device scope must not impose an unverified robot mapping'

from contextlib import contextmanager
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.database.mysql import MySqlSession
from app.modules.welding.models import WeldingQuery
from app.modules.welding.repository import WeldingRepository, job_conditions
from app.modules.welding.service import WeldingService
from tests.line_fixtures import welding_settings
from tests.welding_report_fixtures import query


def test_closing_job_aggregation_keeps_midnight_and_17_buckets_separate():
    import mysql.connector

    from tests.database_test_config import database_test_port
    from tests.welding_mysql_fixtures import create_welding_tables

    stamps = ['2026-10-31 23:59:59', '2026-11-01 00:00:00', '2026-11-01 23:59:59',
              '2026-11-02 00:00:00', '2026-11-02 17:00:00', '2026-11-03 16:59:59', '2026-11-03 17:00:00']
    selected = WeldingQuery(start=date(2026, 11, 3), end=date(2026, 11, 3), device_no=0)
    port = database_test_port('TEST_MYSQL_PORT')
    with mysql.connector.connect(host='127.0.0.1', port=port, user='root', password='weld-local-test-only') as db:
        with db.cursor() as cursor:
            cursor.execute('CREATE DATABASE welding_closing_test')
            try:
                cursor.execute('USE welding_closing_test')
                create_welding_tables(cursor)
                cursor.executemany("""
                    INSERT INTO weld_info_table (id, serial_number, device_no, robot_no, weld_lenght, used_time, end_time)
                    VALUES (%s, %s, 0, 0, 1000, 3600, %s)
                """, [(index, f'closing-{index}', stamp) for index, stamp in enumerate(stamps, 1)])

                service = WeldingService(welding_settings(), WeldingRepository(None))
                now = datetime(2026, 11, 3, 18, tzinfo=ZoneInfo('Asia/Shanghai'))
                for kind in ['daily', 'jobs', 'equipment']:
                    columns = service._closing_comparison(MySqlSession(db), kind, selected, now)
                    assert [column['totals']['job_count'] for column in columns] == [2, 2, 4]
                    assert [column['totals']['weld_length_m'] for column in columns] == [2, 2, 4]
                    assert [column['totals']['working_hours'] for column in columns] == [2, 2, 4]
                    assert columns[1]['start'].isoformat() == '2026-11-02T00:00:00+08:00'
                    assert columns[2]['start'].isoformat() == '2026-11-01T00:00:00+08:00'
                    assert columns[1]['end'] == columns[2]['end'] == datetime(2026, 11, 3, tzinfo=now.tzinfo)
            finally:
                cursor.execute('DROP DATABASE welding_closing_test')


def test_report_passes_the_same_snapshot_count_to_paginated_jobs():
    class Session:
        def fetch(self, sql, *args, **kwargs):
            return [{'unlinked': 0, 'ambiguous': 0}] if 'AS unlinked' in sql else []
    class Client:
        @contextmanager
        def snapshot(self):
            yield Session()
    class Repository:
        device_nos = ()
        conditions = staticmethod(job_conditions)
        speed_distribution = WeldingRepository.speed_distribution
        client = Client()
        def summary(self, session, selected):
            return {'source_rows': 3, 'job_count': 2, **dict.fromkeys([
                'invalid_time_rows', 'invalid_serial_rows', 'invalid_length_rows',
                'invalid_duration_rows', 'unverified_state_rows'], 0)}
        def daily(self, *args):
            return []
        def equipment(self, *args):
            return []
        def statistics(self, session, selected):
            return self.summary(session, selected), [], [], [], {'unlinked': 0, 'ambiguous': 0}
        def source_info(self, *args):
            return {'devices': [], 'updated_at': {}}
        def jobs(self, session, selected, *, limit, total):
            assert total == 3 and selected.page == 2 and limit is None
            return [{'id': 2, 'serial_number': 'part'}], total
    report = WeldingService(welding_settings(), Repository()).report('jobs', query(page=2, page_size=1))
    assert report['total'] == 3 and report['summary']['job_count'] == 2
    assert report['items'][0]['id'] == 2 and report['data_version']


def test_oversized_welding_groups_preserve_daily_totals_and_limit_equipment_exports():
    class Session:
        def fetch(self, sql, *args, **kwargs):
            if "'summary' AS bucket" in sql:
                return [
                    {'bucket': 'summary', **summary},
                    {'bucket': 'daily', 'production_date': '2026-10-31', 'job_count': 10001},
                    *({'bucket': 'equipment', 'device_no': 0, 'robot_no': number, 'job_count': 1}
                      for number in range(10001)),
                    *({'bucket': 'devices', 'device_no': number, 'job_count': 1} for number in range(1001)),
                    {'bucket': 'association', 'unlinked': 0, 'ambiguous': 0},
                ]
            if 'GROUP BY device_no' in sql:
                return [{'device_no': number} for number in range(1001)]
            assert 'MAX(update_date)' in sql
            return [{'updated_at': None}]

    @contextmanager
    def snapshot():
        yield Session()

    repository = WeldingRepository(SimpleNamespace(snapshot=snapshot))
    summary = dict.fromkeys(('invalid_time_rows', 'invalid_serial_rows', 'invalid_length_rows',
                             'invalid_duration_rows', 'unverified_state_rows'), 0)
    summary.update(job_count=10001)
    service = WeldingService(welding_settings(), repository)

    report = service.report('daily', query())
    assert report['summary']['job_count'] == report['items'][0]['job_count'] == 10001
    assert len(report['meta']['devices']) == len(report['device_distribution']) == 1000
    assert {'device_directory', 'device_distribution', 'equipment_groups'} <= report['meta']['pending_metrics'].keys()
    assert service.report('equipment', query())['total'] == 10000
    with pytest.raises(ValueError, match='缩小筛选范围后导出'):
        service.read_for_export('equipment', query(), row_limit=100000)

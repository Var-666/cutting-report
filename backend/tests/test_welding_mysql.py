from tests.web_fixtures import embedded_app
from tests.postgres_fixtures import state_settings
"""Opt-in integration against an isolated MySQL fixture; never a production host.

Run with WELD_TEST_MYSQL_PORT=<local-test-port> pytest backend/tests/test_welding_mysql.py.
"""
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from dataclasses import replace
from app.config import Settings
from app.database.source_registry import DatabaseSourceRegistry, source_configs_json
from tests.line_fixtures import line_settings
from app.runtime.application import build_runtime
from app.core.sql_capacity import SqlCapacity
from app.database.mysql import MySqlClient
from app.models.database_sources import DatabaseSourceConfig
from tests.line_fixtures import welding_settings
from app.database.mysql import MySqlUnavailable
from app.modules.welding.contracts import WeldingJobRow, WeldingJobsReport, WeldingMonthlyReport, WeldingWorkpieceJobs, WeldingWorkpiecesReport
from app.modules.welding.export import WeldingExport
from app.modules.welding.repository import WeldingRepository, job_source, job_aggregate, job_conditions, valid_serial, valid_time
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import WeldingService


@pytest.fixture(scope='module')
def weld_mysql():
    port = os.environ.get('WELD_TEST_MYSQL_PORT')
    if not port:
        pytest.skip('requires an explicitly started local MySQL test container')
    import mysql.connector
    # Fixed local credentials deliberately identify the disposable test instance.
    root = mysql.connector.connect(host='127.0.0.1', port=int(port), user='root', password='weld-local-test-only')
    cursor = root.cursor()
    cursor.execute('CREATE DATABASE codex_welding_test')
    cursor.execute("CREATE USER 'codex_weld_reader'@'%' IDENTIFIED BY 'weld-readonly-test-only'")
    cursor.execute('GRANT SELECT ON codex_welding_test.* TO codex_weld_reader@\'%\'')
    cursor.execute('USE codex_welding_test')
    cursor.execute('''CREATE TABLE weld_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), device_no INT, robot_no INT, riser_no INT,
        welding_seam_no INT, weld_task_serial_number INT, weld_type INT, weld_speed DOUBLE,
        weld_lenght DOUBLE, wrap_angle_lenght DOUBLE, used_time DOUBLE, start_time CHAR(255),
        end_time CHAR(255), state INT, update_date DATETIME,
        INDEX(end_time), INDEX(serial_number), INDEX(update_date))''')
    cursor.execute('''CREATE TABLE weld_part_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), project_no CHAR(255), project_name CHAR(255),
        section_no CHAR(255), part_no CHAR(255), device_no INT, theory_lenght DOUBLE,
        reality_lenght DOUBLE, weld_rate DOUBLE, arc_rate DOUBLE, used_time DOUBLE, weld_used_time DOUBLE,
        start_time CHAR(255), end_time CHAR(255), state INT, update_date DATETIME,
        INDEX(serial_number), INDEX(update_date))''')
    cursor.execute('''CREATE TABLE welding_seam_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), device_no INT, robot_no INT, riser_no INT,
        welding_seam_no INT, theory_lenght DOUBLE, reality_lenght DOUBLE, used_time DOUBLE,
        start_time CHAR(255), end_time CHAR(255), state INT, update_date DATETIME,
        INDEX(serial_number), INDEX(update_date))''')
    cursor.execute('CREATE TABLE production_stats (id INT PRIMARY KEY, update_date DATETIME)')
    cursor.execute('CREATE TABLE weld_plan_info_table (id INT PRIMARY KEY, update_date DATETIME)')
    values = [
        (1, 'p-A', 0, 0, 1, 1000, 3600, '2026-10-02 00:00:00'),
        (2, 'p-A', 0, 1, 1, 2000, 1800, '2026-10-01 23:59:59'),
        (3, 'p-B', 1, 0, 3, -50, 3600, '2026-10-01 12:00:00'),
        (4, 'Unknown', 1, 0, 99, 3000, 0, '2026-10-01 11:00:00'),
        (5, 'p-C', 1, 2, 1, 0, -1, '2026-10-01 25:00:00'),
        (6, 'p-A', 0, 0, 0, 4000, 3600, '2026-10-01 13:00:00'),
        (7, 'p-D', 1, 0, 3, None, 1800, '2026-10-01 14:00:00'),
        (8, 'p-dup', 1, 1, 2, 1000, 3600, '2026-10-01 15:00:00'),
        (9, 'bad-date', 1, 1, 1, 50000, 3600, '2026-10-32 12:00:00'),
        (10, 'bad-leap-date', 1, 1, 1, 50000, 3600, '2026-02-29 12:00:00'),
        (11, 'P-A', None, None, 1, 3000, 3600, '2026-09-30 12:00:00'),
    ]
    cursor.executemany('INSERT INTO weld_info_table (id,serial_number,device_no,robot_no,weld_type,weld_lenght,used_time,end_time,wrap_angle_lenght,state,update_date) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,500000,0,\'2026-10-02 01:00:00\')', values)
    cursor.executemany('INSERT INTO weld_part_info_table (id,serial_number,project_no,project_name,reality_lenght,state,update_date) VALUES (%s,%s,%s,%s,%s,%s,\'2026-10-02 01:00:00\')', [(1, 'p-A', 'P1', '项目1', 10000, 3), (2, 'p-B', 'P1', '项目1', 2000, 0), (3, 'p-dup', 'P2', '项目2', 1000, 0), (4, 'p-dup', 'P3', '项目3', 1000, 0)])
    cursor.executemany('INSERT INTO welding_seam_info_table (id,serial_number,robot_no,reality_lenght,update_date) VALUES (%s,%s,%s,%s,\'2026-10-02 01:00:00\')', [(1, 'p-A', 2, 2000), (2, 'p-A', 2, 4000), (3, 'p-dup', 2, 1000)])
    root.commit()
    cfg = welding_settings()
    source = DatabaseSourceConfig(id='mysql-test', name='测试库', engine='mysql', host='127.0.0.1', port=int(port),
        database='codex_welding_test', username='codex_weld_reader', password='weld-readonly-test-only', pool_size=2)
    configs = DatabaseSourceRegistry.from_json(cfg.database_sources_json).configs()
    configs = [item if item.id != 'welding-production' else source.model_copy(update={'id': item.id}) for item in configs]
    cfg = line_settings(replace(cfg, database_sources_json=source_configs_json(configs)), 'welding')
    service = WeldingService(cfg, WeldingRepository(MySqlClient(source, capacity=SqlCapacity(cfg))))
    yield service
    service.repository.client.close()
    cursor.execute('DROP DATABASE codex_welding_test')
    cursor.execute("DROP USER 'codex_weld_reader'@'%'")
    cursor.close()
    root.close()


def period(**changes):
    return WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 1), **changes)


def test_real_mysql_metrics_boundaries_and_invalid_dates(weld_mysql):
    report = weld_mysql.report('daily', period())
    summary = report['summary']
    assert summary['source_rows'] == 7 and summary['job_count'] == 6
    assert summary['weld_length_m'] == 10
    assert summary['working_hours'] == 4
    assert summary['output_per_hour'] == pytest.approx(2.8)
    assert summary['involved_part_count'] == 4
    assert summary['device_count'] == 2 and summary['robot_station_count'] == 4
    assert summary['invalid_time_rows'] == 1
    assert summary['invalid_length_rows'] == 3 and summary['invalid_duration_rows'] == 2
    assert summary['wrap_length_m'] == 5 and summary['unknown_length_m'] == 3
    assert summary['completed_part_count'] is None
    assert report['items'][0]['production_date'] == '2026-10-01'
    assert sum(row['weld_length_m'] for row in report['equipment']) == 10
    month = weld_mysql.report('daily', WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 31)))
    assert month['summary']['weld_length_m'] == 11
    assert month['summary']['invalid_time_rows'] == 2
    february = weld_mysql.report('daily', WeldingQuery(start=date(2026, 2, 1), end=date(2026, 2, 28)))
    assert february['summary']['job_count'] == 0 and february['summary']['invalid_time_rows'] == 1


def test_real_mysql_production_report_groups_by_project_without_double_counting(weld_mysql):
    report = weld_mysql.page('daily', period(group_by_project=True))
    assert report['total'] == 3
    assert [(row['project_no'], row['project_status'], row['weld_length_m'], row['involved_part_count']) for row in report['items']] == [
        (None, 'ambiguous', 1, 1), (None, 'unassigned', 3, 1), ('P1', 'linked', 6, 2),
    ]
    assert [row['welding_time'] for row in report['items']] == [1, .5, 2.5]
    assert all(row['waiting_time'] is None for row in report['items'])


def test_real_mysql_project_output_uses_full_interval_and_deduplicates_pieces_across_days(weld_mysql):
    selected = WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 2), page_size=1)
    first = weld_mysql.page('jobs', selected)
    second = weld_mysql.page('jobs', selected.model_copy(update={'page': 2}))
    assert first['project_output'] == second['project_output']
    rows = WeldingJobsReport.model_validate(first).project_output
    assert rows is not None
    assert [(row.project_no, row.project_status, row.weld_length_m, row.welding_time, row.involved_part_count) for row in rows] == [
        ('P1', 'linked', 7, 3.5, 2), (None, 'unassigned', 3, .5, 1), (None, 'ambiguous', 1, 1, 1),
    ]
    filtered = weld_mysql.page('jobs', selected.model_copy(update={'device_no': 0, 'project_no': 'P1'}))
    assert filtered['project_output'] == [{
        'project_no': 'P1', 'project_name': '项目1', 'project_status': 'linked',
        'weld_length_m': 7, 'welding_time': 2.5, 'involved_part_count': 1,
    }]


def test_real_mysql_production_details_keep_jobs_and_export_the_same_scope(weld_mysql):
    from csv import DictReader

    selected = period(project_no='P1', page_size=2)
    first = weld_mysql.page('jobs', selected)
    second = weld_mysql.page('jobs', selected.model_copy(update={'page': 2}))
    rows = [WeldingJobRow.model_validate(row) for row in first['items'] + second['items']]
    assert first['total'] == second['total'] == len(rows) == 3
    assert first['summary']['involved_part_count'] == 2
    assert [(row.id, row.project_no, row.project_name, row.weld_length_m) for row in rows] == [
        (2, 'P1', '项目1', 2), (6, 'P1', '项目1', 4), (3, 'P1', '项目1', None),
    ]
    assert first['daily'][0]['weld_length_m'] == 6
    unfiltered = weld_mysql.page('jobs', period())
    assert unfiltered['total'] == len({row['id'] for row in unfiltered['items']}) == 7
    assert {row['id']: (row['project_no'], row['project_status']) for row in unfiltered['items']}[8] == (None, 'ambiguous')

    exporter = WeldingExport(weld_mysql.settings, weld_mysql, None)
    content, _ = exporter.generate('production', selected, 'csv')
    lines = content.decode('utf-8-sig').splitlines()
    exported = list(DictReader(lines[7:]))
    assert '焊接件数：2 件' in lines[6]
    assert lines[7].split(',') == ['项目号', '项目名称', '工件流水号', '开始时间', '结束时间', '焊接长度(m)', '焊接时间(h)', '设备号', '焊接类型']
    assert [row['开始时间'] for row in exported] == [row.start_time or '待核实/未记录' for row in rows]
    assert [row['结束时间'] for row in exported] == [row.end_time for row in rows]
    assert [float(row['焊接时间(h)']) for row in exported] == [.5, 1, 1]
    html, _ = exporter.generate('production', selected, 'html')
    assert html.count(b'<table>') == 1
    assert '项目1' in html.decode() and '焊接件数：2 件' in html.decode()
    assert '等待时长' not in html.decode()


def test_real_mysql_monthly_report_deduplicates_per_month_and_keeps_applied_scope(weld_mysql):
    selected = WeldingQuery(start=date(2026, 8, 31), end=date(2026, 10, 2), project_no='P1', page_size=1)
    first = weld_mysql.page('jobs', selected)
    second = weld_mysql.page('jobs', selected.model_copy(update={'page': 2, 'sort_by': 'length'}))
    assert first['monthly'] == second['monthly']
    assert first['summary']['involved_part_count'] == 2
    validated = WeldingJobsReport.model_validate(first)
    assert [(row.production_month, row.period_start.isoformat(), row.period_end.isoformat(),
             row.weld_length_m, row.involved_part_count, row.working_hours, row.job_count) for row in validated.monthly or []] == [
        ('2026-10', '2026-10-01', '2026-10-02', 7, 2, 3.5, 4),
        ('2026-09', '2026-09-01', '2026-09-30', 3, 1, 1, 1),
        ('2026-08', '2026-08-31', '2026-08-31', 0, 0, 0, 0),
    ]
    assert [row['welding_time'] for row in first['monthly']] == [3.5, 1, 0]
    assert all(row['waiting_time'] is None for row in first['monthly'])
    filtered = weld_mysql.page('jobs', selected.model_copy(update={'device_no': 0}))
    assert [row['involved_part_count'] for row in filtered['monthly']] == [1, 0, 0]
    assert weld_mysql.page('jobs', period(device_no=0))['monthly'] == [
        {'production_month': '2026-10', 'period_start': '2026-10-01', 'period_end': '2026-10-01',
         'weld_length_m': 6, 'involved_part_count': 1, 'working_hours': 1.5, 'job_count': 2,
         'welding_time': 1.5, 'waiting_time': None},
    ]
    empty = weld_mysql.page('jobs', period(project_no='不存在的项目'))
    assert empty['total'] == empty['monthly'][0]['involved_part_count'] == empty['monthly'][0]['weld_length_m'] == 0
    invalid_only = weld_mysql.page('jobs', WeldingQuery(start=date(2026, 2, 1), end=date(2026, 3, 1)))
    assert invalid_only['summary']['invalid_time_rows'] == 1 and invalid_only['monthly'] == []


def test_real_mysql_recent_months_ignore_detail_dates_and_page(weld_mysql, monkeypatch):
    class LocalDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 10, 15, 12, tzinfo=tz)

    monkeypatch.setattr('app.modules.welding.service.datetime', LocalDateTime)
    detail = WeldingQuery(start=date(2026, 10, 2), end=date(2026, 10, 2), project_no='P1', page=2)
    monthly = WeldingMonthlyReport.model_validate(weld_mysql.monthly_page(detail)).rows
    assert len(monthly) == 12
    assert (monthly[0].production_month, monthly[0].period_end, monthly[-1].production_month) == (
        '2026-10', date(2026, 10, 15), '2025-11',
    )
    assert [(row.weld_length_m, row.involved_part_count, row.welding_time, row.job_count) for row in monthly[:2]] == [
        (7, 2, 3.5, 4), (3, 1, 1, 1),
    ]
    assert monthly[-1].weld_length_m == monthly[-1].involved_part_count == 0
    filtered = weld_mysql.monthly_page(detail.model_copy(update={'device_no': 0}))['rows']
    assert [row['involved_part_count'] for row in filtered[:2]] == [1, 0]


@pytest.fixture
def collaborative_weld_mysql(weld_mysql):
    import mysql.connector

    with mysql.connector.connect(host='127.0.0.1', port=int(os.environ['WELD_TEST_MYSQL_PORT']), user='root',
                                 password='weld-local-test-only', database='codex_welding_test') as root, root.cursor() as cursor:
        cursor.executemany('''INSERT INTO weld_info_table
            (id, serial_number, device_no, robot_no, weld_task_serial_number, welding_seam_no, weld_type, weld_lenght, used_time, start_time, end_time, state, update_date)
            VALUES (%s, 'p-A', %s, %s, %s, %s, 1, %s, %s, %s, '2026-12-19 15:42:13', %s, '2026-12-19 15:45:00')''',
            [(21, 0, 0, 901, 1, 2000, 1800, '2026-12-19 15:12:13', 0),
             (22, 1, 1, 902, 2, 2000, 1800, '2026-12-19 15:12:14', 1),
             (23, 0, 0, 903, 2, 2000, 1800, '2026-12-19 15:12:13', 0),
             (24, 1, 0, 904, 3, 905, 162, '2026-12-19 15:39:31', 0),
             (25, 1, 2, 905, 4, 905, 162, '2026-12-19 15:39:30', 1)])
        root.commit()
        try:
            yield weld_mysql
        finally:
            cursor.execute('DELETE FROM weld_info_table WHERE id BETWEEN 21 AND 25')
            root.commit()


def test_real_mysql_collaborative_welding_is_one_task_before_filtering_paging_and_export(collaborative_weld_mysql):
    from csv import DictReader

    weld_mysql = collaborative_weld_mysql
    day = date(2026, 12, 19)
    selected = WeldingQuery(start=day, end=day, page_size=1, descending=False)
    report = weld_mysql.page('jobs', selected)
    second = weld_mysql.page('jobs', selected.model_copy(update={'page': 2}))
    assert report['total'] == report['summary']['job_count'] == report['daily'][0]['job_count'] == report['monthly'][0]['job_count'] == 2
    assert report['summary']['weld_length_m'] == pytest.approx(2.905)
    assert report['monthly'][0]['welding_time'] == pytest.approx(.545)
    assert report['summary']['involved_part_count'] == 1
    assert (report['summary']['device_count'], report['summary']['robot_station_count']) == (2, 4)
    assert [(row['device_no'], row['robot_no'], row['job_count']) for row in report['equipment']] == [
        (None, None, 1), (1, None, 1),
    ]
    assert [row['device_no'] for row in report['device_distribution']] == [None, 1]
    assert [row['weld_length_m'] for row in report['device_distribution']] == pytest.approx([2, .905])
    rows = [WeldingJobRow.model_validate(row) for row in report['items'] + second['items']]
    assert [row.id for row in rows] == [21, 24]
    assert [(station.device_no, station.robot_no) for station in rows[0].stations or []] == [(0, 0), (1, 1)]
    assert [(station.device_no, station.robot_no) for station in rows[1].stations or []] == [(1, 0), (1, 2)]

    filtered = weld_mysql.page('jobs', selected.model_copy(update={'device_no': 1, 'robot_no': 1, 'project_no': 'P1'}))
    assert filtered['total'] == 1 and filtered['items'] == [report['items'][0]]
    unmatched_pair = weld_mysql.page('jobs', selected.model_copy(update={'device_no': 0, 'robot_no': 1}))
    assert unmatched_pair['total'] == 0
    project = weld_mysql.page('daily', selected.model_copy(update={'group_by_project': True}))['items'][0]
    assert (project['weld_length_m'], project['welding_time']) == pytest.approx((2.905, .545))

    content, _ = WeldingExport(weld_mysql.settings, weld_mysql, None).generate('production', selected, 'csv')
    exported = list(DictReader(content.decode('utf-8-sig').splitlines()[7:]))
    assert len(exported) == 2
    assert {'设备', '机器人', '等待时长(h)'}.isdisjoint(exported[0])
    assert [row['设备号'] for row in exported] == ['0、1', '1']
    assert [row['开始时间'] for row in exported] == ['2026-12-19 15:12:13', '2026-12-19 15:39:31']
    assert [float(row['焊接长度(m)']) for row in exported] == pytest.approx([2, .905])


def test_real_mysql_workpiece_page_groups_before_pagination_and_drills_into_matching_jobs(collaborative_weld_mysql):
    service = collaborative_weld_mysql
    query = WeldingQuery(start=date(2026, 10, 1), end=date(2026, 12, 19), page_size=1)
    first = WeldingWorkpiecesReport.model_validate(service.workpieces_page(query))
    second = WeldingWorkpiecesReport.model_validate(service.workpieces_page(query.model_copy(update={'page': 2})))
    assert first.total == second.total == first.summary.involved_part_count
    assert first.total > 1 and first.summary.job_count > first.total
    row = first.items[0]
    assert row.serial_number == 'p-A'
    assert second.items[0].serial_number != row.serial_number
    assert service.page('jobs', query)['data_version'] == first.data_version

    selected = query.model_copy(update={'start': query.end, 'device_no': 1, 'project_no': 'P1'})
    filtered = WeldingWorkpiecesReport.model_validate(service.workpieces_page(selected))
    assert filtered.total == 1
    workpiece = filtered.items[0]
    assert workpiece.serial_number == row.serial_number and workpiece.job_count == 2
    assert (workpiece.weld_length_m, workpiece.working_hours) == pytest.approx((2.905, .545))
    details = selected.model_copy(update={'serial_number': workpiece.serial_number})
    jobs = [WeldingWorkpieceJobs.model_validate(service.workpiece_jobs(details.model_copy(update={'page': page})))
            for page in (1, 2)]
    assert [page.total for page in jobs] == [2, 2]
    assert [page.items[0].id for page in jobs] == [24, 21]
    assert {station.device_no for station in jobs[1].items[0].stations or []} == {0, 1}


def test_workpiece_api_reads_pinned_postgres_pages_after_mysql_refresh_fails(
    collaborative_weld_mysql, postgres_state, tmp_path, monkeypatch,
):
    from fastapi.testclient import TestClient
    from app.api.auth import require_admin
    from app.modules.welding.routes import router

    cfg = state_settings(replace(collaborative_weld_mysql.settings, project_root=tmp_path), postgres_state)
    app = embedded_app(cfg)
    app.include_router(router)
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
    runtime = build_runtime(cfg, role='web')
    app.state.runtime = runtime
    service = runtime.database_runtime.current_context.lines['welding'].service
    queue = service.snapshot_service.coordination
    client = TestClient(app, headers={'X-Production-Line': 'welding'})
    path = '/api/v1/welding/workpieces'
    filters = {'start': '2026-12-19', 'end': '2026-12-19', 'device_no': 1, 'project_no': 'P1', 'page_size': 1}

    cold = client.get(path, params=filters)
    assert cold.status_code == 503 and cold.headers['X-Report-Error'] == 'snapshot_refresh_busy'
    owner = queue.acquire('worker:workpiece-test', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    service.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
    assert queue.finish_task(task, owner)

    def unavailable():
        raise MySqlUnavailable('isolated MySQL failure')

    monkeypatch.setattr(service.repository.client, 'snapshot', unavailable)
    refresh = client.get(path, params={**filters, 'refresh': 'true'})
    assert refresh.status_code == 200, refresh.text
    failed = queue.claim_task(owner, analysis=False)
    with pytest.raises(MySqlUnavailable):
        service.refresh_summary(failed['payload']['report_type'], failed['payload']['query'], requested_at=failed['created_at'])
    assert queue.finish_task(failed, owner, error='WeldingUnavailable')

    result = client.get(path, params=filters)
    assert result.status_code == 200, result.text
    data = result.json()['data']
    assert 'workpiece_jobs' not in data and not data['workpiece_jobs_limited']
    report = WeldingWorkpiecesReport.model_validate(data)
    selected = report.items[0]
    detail = {**filters, 'snapshot_version': report.workpiece_snapshot_version,
              'workpiece_serial': selected.serial_number, 'detail_page_size': 1}
    for page, job_id in ((1, 24), (2, 21)):
        reply = client.get(f'{path}/jobs', params={**detail, 'detail_page': page})
        assert reply.status_code == 200, reply.text
        jobs = WeldingWorkpieceJobs.model_validate(reply.json()['data'])
        assert jobs.total == selected.job_count == 2
        assert [job.id for job in jobs.items] == [job_id]
        assert jobs.report_data.refresh_failed
        assert jobs.report_data.data_as_of == report.meta.report_data.data_as_of
    conflict = client.get(f'{path}/jobs', params={**detail, 'page': 2})
    assert conflict.status_code == 409 and conflict.headers['X-Report-Error'] == 'workpiece_snapshot_changed'


def test_real_mysql_export_closes_at_17_and_counts_parts_per_window(weld_mysql, monkeypatch):

    jobs = weld_mysql.read_for_export('jobs', period(), row_limit=5001, include_closing_comparison=True)
    today = jobs['closing_comparison'][0]
    assert today['end'].isoformat(timespec='minutes') == '2026-10-01T17:00+08:00'
    assert today['totals']['job_count'] == 5
    assert jobs['summary']['job_count'] == 6
    device = weld_mysql.read_for_export('equipment', period(device_no=0), row_limit=5001, include_closing_comparison=True)
    assert device['closing_comparison'][0]['totals']['weld_length_m'] == 4
    parts = weld_mysql.read_for_export('parts', WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 2), state=3),
                                      row_limit=5001, include_closing_comparison=True)
    assert [column['totals'] for column in parts['closing_comparison']] == [{'part_row_count': 1}] * 3
    monkeypatch.setattr(weld_mysql, 'analyze_report', lambda *args: None)
    content, media = WeldingExport(weld_mysql.settings, weld_mysql, None).generate('jobs', period(), 'html')
    assert media.startswith('text/html')
    html = content.decode('utf-8')
    assert '日、周、月同期对比' in html and '2026-10-01 17:00' in html


def test_real_mysql_week_and_month_use_complete_calendar_days(weld_mysql):
    import mysql.connector

    stamps = ['2026-10-31 23:59:59', '2026-11-01 00:00:00', '2026-11-15 23:59:59',
              '2026-11-16 00:00:00', '2026-11-17 17:00:00', '2026-11-18 16:59:59', '2026-11-18 17:00:00']
    root = mysql.connector.connect(host='127.0.0.1', port=int(os.environ['WELD_TEST_MYSQL_PORT']), user='root',
                                   password='weld-local-test-only', database='codex_welding_test')
    cursor = root.cursor()
    try:
        cursor.executemany('''INSERT INTO weld_info_table
            (id,serial_number,device_no,weld_type,weld_lenght,used_time,end_time)
            VALUES (%s,%s,0,1,1000,3600,%s)''', [(200 + i, f'boundary-{i}', stamp) for i, stamp in enumerate(stamps)])
        cursor.executemany('INSERT INTO weld_part_info_table (id,serial_number,device_no) VALUES (%s,%s,0)',
                           [(200 + i, f'boundary-{i}') for i in range(len(stamps))])
        root.commit()
        selected = WeldingQuery(start=date(2026, 11, 18), end=date(2026, 11, 18), device_no=0)
        now = datetime(2026, 11, 18, 18, tzinfo=ZoneInfo('Asia/Shanghai'))
        with weld_mysql.repository.client.snapshot() as session:
            for kind in ['daily', 'jobs', 'equipment', 'parts']:
                columns = weld_mysql._closing_comparison(session, kind, selected, now)
                metric = 'part_row_count' if kind == 'parts' else 'job_count'
                assert [column['totals'][metric] for column in columns] == [2, 2, 4]
                assert columns[1]['start'].isoformat() == '2026-11-16T00:00:00+08:00'
                assert columns[2]['start'].isoformat() == '2026-11-01T00:00:00+08:00'
                assert columns[1]['end'] == columns[2]['end'] == datetime(2026, 11, 18, tzinfo=now.tzinfo)
    finally:
        cursor.execute('DELETE FROM weld_info_table WHERE id >= 200')
        cursor.execute('DELETE FROM weld_part_info_table WHERE id >= 200')
        root.commit()
        cursor.close()
        root.close()


def test_real_mysql_filters_page_state_and_association(weld_mysql):
    report = weld_mysql.report('jobs', period(device_no=0, robot_no=0, page_size=1))
    assert report['total'] == 1 and report['items'][0]['id'] == 6
    assert report['items'][0]['weld_length_m'] == 4
    assert weld_mysql.report('jobs', period(page_size=1, page=2))['items'][0]['id'] != weld_mysql.report('jobs', period(page_size=1))['items'][0]['id']
    parts = weld_mysql.report('parts', period(state=3))
    assert parts['total'] == 1 and parts['items'][0]['id'] == 1
    assert parts['summary']['weld_length_m'] == 6
    assert parts['summary']['part_actual_length_m'] == 10
    all_parts = weld_mysql.report('parts', period())
    assert all_parts['summary']['part_actual_length_m'] is None
    assert all_parts['meta']['ambiguous_part_count'] == 1
    assert all_parts['meta']['unlinked_part_count'] == 1
    assert all(row['project_no'] != 'P2' for row in all_parts['projects'])
    assert weld_mysql.part(1)['total'] == 2
    assert weld_mysql.part(1)['items'][0]['robot_no'] == 2
    assert weld_mysql.part(3)['association_status'] == 'pending_verification'
    assert weld_mysql.part(9999) is None
    empty = weld_mysql.report('jobs', period(device_no=999))
    assert empty['total'] == 0 and empty['summary']['job_count'] == 0
    assert empty['summary']['output_per_hour'] is None


def reference_common_statistics(repository, session, query):
    """The five original SELECTs are the semantic reference for the combined query."""
    source, source_values = job_source(query)
    where, values = job_conditions(query)
    return (repository.summary(session, query), repository.daily(session, query), repository.equipment(session, query),
        session.fetch(f'SELECT j.group_device_no AS device_no, {job_aggregate()} FROM {source} GROUP BY j.group_device_no ORDER BY j.group_device_no LIMIT 1001', source_values),
        session.fetch(f'SELECT COUNT(CASE WHEN p.owners IS NULL THEN 1 END) AS unlinked, '
            f'COUNT(CASE WHEN p.owners > 1 THEN 1 END) AS ambiguous '
            f'FROM (SELECT DISTINCT j.serial_number FROM weld_info_table j WHERE {where} '
            f'AND {valid_serial("j.serial_number")} AND {valid_time("j.end_time")}) involved '
            f'LEFT JOIN (SELECT serial_number, COUNT(*) AS owners FROM weld_part_info_table GROUP BY serial_number) p '
            f'ON p.serial_number = involved.serial_number', values)[0])


@pytest.mark.parametrize('changes', [{}, {'device_no': 0}, {'device_no': 0, 'robot_no': 0, 'weld_type': 0},
    {'anomalies_only': True}, {'serial_number': 'p-A'}, {'state': 0}, {'project_no': 'P2', 'part_state': 0},
    {'device_no': 999}, {'end': date(2026, 10, 31)}, {'start': date(2026, 2, 1), 'end': date(2026, 2, 28)},
    pytest.param({'start': date(2026, 9, 30), 'end': date(2026, 9, 30)}, id='null-dimensions')])
def test_combined_statistics_match_original_queries_and_materialize_the_source_once(weld_mysql, changes):
    import json
    from decimal import Decimal
    repository = weld_mysql.repository
    query = WeldingQuery.model_validate({**period().model_dump(), **changes})
    with repository.client.snapshot() as session:
        expected = reference_common_statistics(repository, session, query)
        captured = []
        class RecordingSession:
            def fetch(self, sql, values=(), **kwargs):
                captured.append((sql, values))
                return session.fetch(sql, values, **kwargs)
        actual = repository.statistics(RecordingSession(), query)
        assert len(captured) == 1
        for old, new in zip(expected, actual, strict=True):
            old_rows, new_rows = ([old], [new]) if isinstance(old, dict) else (old, new)
            assert len(old_rows) == len(new_rows)
            for old_row, new_row in zip(old_rows, new_rows, strict=True):
                assert old_row.keys() == new_row.keys()
                for key, value in old_row.items():
                    if isinstance(value, (int, float, Decimal)):
                        assert float(new_row[key]) == pytest.approx(float(value)), key
                    else:
                        assert new_row[key] == value, key
        sql, values = captured[0]
        plan = json.loads(session.fetch('EXPLAIN FORMAT=JSON ' + sql, values)[0]['EXPLAIN'])
        def source_nodes(node):
            if isinstance(node, dict):
                return int(node.get('table_name') == 'source_job') + sum(source_nodes(value) for value in node.values())
            return sum(source_nodes(value) for value in node) if isinstance(node, list) else 0
        assert source_nodes(plan) == 1, 'all aggregates must share one materialization of the source interval'


@pytest.mark.parametrize('changes', [{}, {'device_no': 0}, {'part_state': 0}, {'part_state': 3},
    {'project_no': 'P2'}, {'project_no': 'P3'}, {'serial_number': 'p-A', 'page': 2, 'page_size': 1},
    {'serial_number': 'absent'}, {'sort_by': 'length', 'descending': False},
    {'end': date(2026, 10, 31)}, {'start': date(2026, 2, 1), 'end': date(2026, 2, 28)}])
def test_part_scope_matches_original_project_totals_and_page_queries(weld_mysql, changes):
    import json
    from app.modules.welding.repository import PART_FIELDS
    repository = weld_mysql.repository
    query = WeldingQuery.model_validate({**period().model_dump(), **changes})
    where, values = job_conditions(query)
    conditions, part_values = repository.part_conditions(query)
    with repository.client.snapshot() as session:
        projects = session.fetch(f'SELECT p.project_no, MIN(p.project_name) AS project_name, COUNT(*) AS part_count, '
            f'SUM(CASE WHEN p.reality_lenght >= 0 THEN p.reality_lenght ELSE 0 END) / 1000 AS cumulative_actual_length_m '
            f'FROM weld_part_info_table p WHERE {valid_serial("p.serial_number")} '
            f'AND (SELECT COUNT(*) FROM weld_part_info_table owner WHERE owner.serial_number=p.serial_number)=1 '
            f'AND EXISTS (SELECT 1 FROM weld_info_table j WHERE {where} AND {valid_time("j.end_time")} AND j.serial_number=p.serial_number) '
            f'GROUP BY p.project_no ORDER BY part_count DESC,p.project_no LIMIT 101', values)
        totals = session.fetch(f'SELECT COUNT(*) AS part_row_count, '
            f'COALESCE(SUM(CASE WHEN p.reality_lenght >= 0 THEN p.reality_lenght ELSE 0 END),0)/1000 AS part_actual_length_m, '
            f'COALESCE(SUM((SELECT COUNT(*) FROM weld_part_info_table owner WHERE owner.serial_number=p.serial_number)>1),0) AS ambiguous_part_rows, '
            f'COALESCE(SUM(CASE WHEN p.used_time<0 OR p.weld_used_time<0 OR p.weld_used_time>p.used_time OR p.weld_rate<0 '
            f'OR p.weld_rate>1 OR p.arc_rate<0 OR p.arc_rate>1 THEN 1 ELSE 0 END),0) AS invalid_part_rows '
            f'FROM weld_part_info_table p WHERE {conditions}', part_values)[0]
        if totals['ambiguous_part_rows']:
            totals['part_actual_length_m'] = None
        captured = []
        class RecordingSession:
            def fetch(self, sql, values=(), **kwargs):
                captured.append((sql, values))
                return session.fetch(sql, values, **kwargs)
        actual_projects, actual_totals = repository.part_statistics(RecordingSession(), query)
        assert actual_projects == projects
        assert actual_totals == totals
        assert len(captured) == 1
        sql, bound = captured[0]
        plan = json.loads(session.fetch('EXPLAIN FORMAT=JSON '+sql, bound)[0]['EXPLAIN'])
        def physical_nodes(node, alias):
            if isinstance(node, dict):
                return int(node.get('table_name') == alias) + sum(physical_nodes(value, alias) for value in node.values())
            return sum(physical_nodes(value, alias) for value in node) if isinstance(node, list) else 0
        visits = (physical_nodes(plan, 'part_job'), physical_nodes(plan, 'source_part'))
        assert all(count <= 1 for count in visits)
        if totals['part_row_count']:
            assert visits == (1, 1)
        column = {'time': 'end_time', 'length': 'reality_lenght', 'id': 'id'}[query.sort_by]
        direction = 'DESC' if query.descending else 'ASC'
        expected = session.fetch(f'SELECT {PART_FIELDS} FROM weld_part_info_table p WHERE {conditions} '
            f'ORDER BY {column} {direction},id {direction} LIMIT %s OFFSET %s',
            (*part_values, query.page_size, (query.page-1)*query.page_size))
        rows, total = repository.parts(session, query, total=totals['part_row_count'])
        assert rows == expected and total == totals['part_row_count']


def test_real_mysql_snapshot_is_repeatable_and_account_is_readonly(weld_mysql):
    import mysql.connector
    writer = mysql.connector.connect(host='127.0.0.1', port=weld_mysql.repository.client.config.port, user='root', password='weld-local-test-only', database='codex_welding_test')
    cursor = writer.cursor()
    try:
        with weld_mysql.repository.client.snapshot() as session:
            before = session.fetch('SELECT weld_lenght FROM weld_info_table WHERE id=1', limit=1)[0]['weld_lenght']
            cursor.execute('UPDATE weld_info_table SET weld_lenght=1500 WHERE id=1')
            writer.commit()
            assert session.fetch('SELECT weld_lenght FROM weld_info_table WHERE id=1', limit=1)[0]['weld_lenght'] == before
        with weld_mysql.repository.client.snapshot() as session:
            assert session.fetch('SELECT weld_lenght FROM weld_info_table WHERE id=1', limit=1)[0]['weld_lenght'] == 1500
    finally:
        cursor.execute('UPDATE weld_info_table SET weld_lenght=1000 WHERE id=1')
        writer.commit()
        cursor.close()
        writer.close()
    with weld_mysql.repository.client.snapshot() as session:
        with pytest.raises(mysql.connector.Error) as denied:
            session.fetch('DELETE FROM weld_info_table WHERE id=1')
        assert denied.value.errno in (1142, 1792)
    assert weld_mysql.report('jobs', period())['total'] == 7


def test_real_mysql_timeout_recovers_for_next_request(weld_mysql, caplog):
    from mysql.connector.errors import ReadTimeoutError

    client = MySqlClient(weld_mysql.repository.client.config.model_copy(update={'query_timeout': 1}), capacity=weld_mysql.repository.client.capacity)
    previous_pool = client._get_pool()
    with pytest.raises(MySqlUnavailable):
        with client.snapshot() as session:
            session.fetch('SELECT SLEEP(2) AS wait_result', limit=1)
    assert any(record.exc_info and isinstance(record.exc_info[1], ReadTimeoutError) for record in caplog.records)
    assert client._pool is None
    with client.snapshot() as session:
        assert session.fetch('SELECT 1 AS healthy', limit=1) == [{'healthy': 1}]
    assert client._pool is not previous_pool
    service = WeldingService(weld_mysql.settings, WeldingRepository(client))
    assert service.report('daily', period())['summary']['weld_length_m'] == 10


def test_real_mysql_api_exports_and_pdf(postgres_state, weld_mysql, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.auth import require_admin
    from app.modules.welding.routes import router
    from app.api.database import router as database_router
    from app.modules.reports.analysis.llm import LlmService
    from tests.analysis_fakes import model_analysis

    cfg = state_settings(replace(weld_mysql.settings, llm_enabled=True), postgres_state)
    monkeypatch.setattr(LlmService, 'analyze_context', lambda _self, kind, context: model_analysis(kind, context))
    app = embedded_app(cfg)
    app.include_router(router)
    app.include_router(database_router)
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
    runtime = build_runtime(cfg, role="web")
    app.state.runtime = runtime
    service = runtime.database_runtime.current_context.lines['welding'].service
    for kind in ('daily', 'parts', 'jobs'):
        service.refresh_summary(f'page:{kind}', period().model_dump(mode='json'))
    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'welding-mysql-test'
        return await call_next(request)
    client = TestClient(app, headers={"X-Production-Line": "welding"})
    tested = client.post('/api/v1/database/welding/test-connection', json={'host': '127.0.0.1', 'port': weld_mysql.repository.client.config.port, 'database': 'codex_welding_test', 'username': 'codex_weld_reader'})
    assert tested.status_code == 200, tested.text
    for path in ('statistics/daily', 'parts', 'jobs', 'equipment/summary'):
        response = client.get(f'/api/v1/welding/{path}?start=2026-10-01&end=2026-10-01')
        assert response.status_code == 200, response.text
        assert response.json()['data']['summary']['weld_length_m'] == 10
    for format in ('csv', 'html', 'pdf'):
        result = client.get(f'/api/v1/welding/export?report_type=daily&format={format}&start=2026-10-01&end=2026-10-01')
        assert result.status_code == 200, result.text[:500]
        assert 'attachment' in result.headers['content-disposition']
        if format == 'pdf':
            assert result.content.startswith(b'%PDF')
        else:
            assert '每日生产统计' in result.content.decode('utf-8-sig')
    for format in ('csv', 'html', 'pdf'):
        result = client.get(f'/api/v1/welding/export?report_type=production&format={format}&start=2026-10-01&end=2026-10-01&project_no=P1')
        assert result.status_code == 200, result.text[:500]
        assert f'filename="welding-production-2026-10-01-2026-10-01.{format}"' in result.headers['content-disposition']
        if format == 'pdf':
            assert result.content.startswith(b'%PDF')
        else:
            text = result.content.decode('utf-8-sig')
            assert '生产统计报表' in text and '项目1' in text and '焊接件数：2 件' in text


def test_source_audit_and_timing_script_against_local_fixture(weld_mysql, monkeypatch, capsys):
    import json
    from pathlib import Path
    import runpy
    import sys
    script = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'scripts' / 'check_welding.py'))
    main = script['main']
    monkeypatch.setitem(main.__globals__, 'Settings', lambda: weld_mysql.settings)
    monkeypatch.setattr(sys, 'argv', ['check_welding.py', '--line-id', weld_mysql.settings.device_id,
                                     '--end', '2026-10-01', '--runs', '1'])
    assert main() == 0
    output = capsys.readouterr().out
    audit = json.loads(output)
    assert len(audit['timing']) == 12
    assert audit['duplicate_part_serial_groups'] == 1
    assert not audit['account_requires_grant_review']
    assert audit['tables']['weld_info_table']['total'] == 11
    assert 'weld-readonly-test-only' not in output and 'codex_weld_reader' not in output

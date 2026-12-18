"""Integration against an isolated MySQL fixture; never a production host.

Run with TEST_MYSQL_PORT=<local-test-port> pytest backend/tests/integration/test_welding_mysql_production.py.
"""


from tests.web_fixtures import embedded_app
from tests.postgres_fixtures import state_settings
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import pytest
from dataclasses import replace
from tests.verified_role_fixtures import build_domain_runtime
from app.database.mysql import MySqlUnavailable
from app.modules.welding.contracts import WeldingJobRow, WeldingJobsReport, WeldingMonthlyReport, WeldingWorkpieceJobs, WeldingWorkpiecesReport
from app.modules.welding.export import WeldingExport
from app.modules.welding.models import WeldingQuery
from app.modules.welding.production_report import read_production_welding


from tests.welding_mysql_integration_fixtures import collaborative_weld_mysql as collaborative_weld_mysql
from tests.welding_mysql_integration_fixtures import period
from tests.welding_mysql_integration_fixtures import weld_mysql as weld_mysql


# These modules create and drop the same MySQL database and read-only account.
pytestmark = pytest.mark.xdist_group('welding-mysql')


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


def test_production_shift_and_job_details_keep_independent_length_and_duration(weld_mysql):
    start = datetime(2026, 10, 1, tzinfo=ZoneInfo(weld_mysql.settings.weld_db_timezone))
    report = read_production_welding(weld_mysql, (start, start + timedelta(days=1)), [], timedelta(hours=1), 100)
    details = {row['id']: row for row in weld_mysql.page('jobs', period())['items']}
    jobs = {row['id']: row for row in report['jobs']}
    assert 5 in details and 5 not in jobs
    assert (report['length'], report['hours']) == (10, 4)
    assert (jobs[4]['length'], jobs[4]['seconds']) == (3, None)
    assert (jobs[7]['length'], jobs[7]['seconds']) == (None, 1800)
    impacts = {item['task_id']: item['impact'] for item in report['issues']}
    assert impacts['4'] == '焊接用时、焊接件数、作业起止记录'
    assert impacts['7'] == '焊接长度、作业起止记录'
    for key, job in jobs.items():
        row = details[key]
        assert job['length'] == row['weld_length_m']
        assert (job['seconds'] / 3600 if job['seconds'] is not None else None) == row['working_hours']
        assert job['quality_reasons'] == row['quality_reasons']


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
    report = WeldingMonthlyReport.model_validate(weld_mysql.monthly_page(detail))
    assert report.totals.model_dump() == dict(weld_length_m=10, involved_part_count=3, working_hours=4.5, job_count=5)
    monthly = report.rows
    assert len(monthly) == 12
    assert (monthly[0].production_month, monthly[0].period_end, monthly[-1].production_month) == (
        '2026-10', date(2026, 10, 15), '2025-11',
    )
    assert [(row.weld_length_m, row.involved_part_count, row.welding_time, row.job_count) for row in monthly[:2]] == [
        (7, 2, 3.5, 4), (3, 1, 1, 1),
    ]
    assert monthly[-1].weld_length_m == monthly[-1].involved_part_count == 0
    filtered = weld_mysql.monthly_page(detail.model_copy(update={'device_no': 0}))
    assert filtered['totals']['involved_part_count'] == 1
    assert [row['involved_part_count'] for row in filtered['rows'][:2]] == [1, 0]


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
    runtime = build_domain_runtime(cfg, role='web')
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

    def unavailable(self):
        raise TimeoutError('isolated MySQL failure')

    monkeypatch.setattr('mysql.connector.pooling.MySQLConnectionPool.get_connection', unavailable)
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

from datetime import datetime, timedelta
from decimal import Decimal
import json
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from pydantic import ValidationError
import pytest

from app.models.api import ReportCreateRequest
from app.models.domain import AnalysisResult, ReportFilter
from app.modules.automation.routes import SchedulePayload
from app.modules.automation.schedules import query_window_for
from app.modules.cutting.range_reports import RangeReportService
from app.modules.cutting.service import QueryService
from app.modules.cutting.statistics import StatisticsService
from app.modules.reports.charts import ChartService
from app.modules.reports.generation.common import job_parameters
from app.modules.reports.generation.workshop import prepare_report
from app.modules.reports.service import ReportService
from tests.automation_fixtures import complete_report
from tests.line_fixtures import cutting_settings


TZ = ZoneInfo('Asia/Shanghai')
NIGHT = {'start_day': -1, 'start_time': '17:00', 'end_day': 0, 'end_time': '07:00'}


def test_query_window_and_body_validate_at_schedule_boundary():
    data = dict(device_id='Cutter01', name='跨夜报表', report_type='workshop', report_period='custom_time',
                run_time='07:10', recipients=['manager@example.com'], query_window=NIGHT, message_body=' 请核对\r\n谢谢 ')
    schedule = SchedulePayload.model_validate(data)
    assert schedule.message_body == '请核对\n谢谢'
    with pytest.raises(ValidationError, match='查询结束时间不能晚于执行时间'):
        SchedulePayload.model_validate({**data, 'run_time': '06:59'})
    with pytest.raises(ValidationError, match='开始时间必须早于结束时间'):
        SchedulePayload.model_validate({**data, 'query_window': {**NIGHT, 'start_day': 0}})
    with pytest.raises(ValidationError, match='自定义时段需要选择车间报表'):
        SchedulePayload.model_validate({**data, 'report_type': 'equipment'})
    with pytest.raises(ValidationError, match='自定义时段由邮件计划生成'):
        ReportCreateRequest(report_date=datetime(2026, 11, 25).date(), parameters={'query_start': '2026-11-24'})
    anchor = datetime(2026, 11, 25, 6, tzinfo=TZ)
    assert query_window_for(schedule.model_dump(), anchor) == (
        datetime(2026, 11, 23, 17, tzinfo=TZ), datetime(2026, 11, 24, 7, tzinfo=TZ))


@pytest.mark.parametrize("layout", ["standard", "production"])
def test_run_preserves_window_and_body_across_schedule_edits_and_mail_retry(workflow, layout):
    repository, metadata, service, old_run = workflow
    service.line_services["welding"] = SimpleNamespace(
        config=SimpleNamespace(enabled=True, type="welding"),
        report_provider=SimpleNamespace(source_identity=lambda: "weld-source"),
        pipeline=None,
    )
    old_schedule = repository.get_schedule(old_run['schedule_id'])
    now = datetime(2026, 11, 25, 6, tzinfo=TZ)
    stamp = now.isoformat()
    data = {**old_schedule, 'report_type': 'workshop', 'report_period': 'custom_time',
            'run_time': '07:10', 'query_window': {**NIGHT, 'layout': layout}, 'message_body': '原始正文'}
    schedule = repository.create_schedule(service.enrich_schedule(data, now),
        user={'user_id': old_schedule['created_by_id'], 'display_name': old_schedule['created_by_name']}, now=stamp)
    run = service.run_now(schedule['schedule_id'], now)
    assert run['query_start'] == '2026-11-23T17:00:00+08:00'
    assert run['query_end'] == '2026-11-24T07:00:00+08:00'
    repository.update_schedule(schedule['schedule_id'], {**schedule, 'message_body': '后来修改',
        'query_window': {**NIGHT, 'end_time': '00:00'}}, now=stamp)
    service.line_services["welding"].report_provider = SimpleNamespace(source_identity=lambda: "replacement")
    assert service._create_report_job(repository.get_run(run["run_id"]), now)
    report_id = repository.get_run(run['run_id'])['report_id']
    job = metadata.get_job(report_id)
    assert (job['period_start'], job['period_end']) == ('2026-11-23', '2026-11-24')
    options = job_parameters(job)
    assert options['query_start'] == run['query_start'] and options['query_end'] == run['query_end']
    assert options['comprehensive_timezone'] == TZ.key
    assert [item['id'] for item in options['comprehensive_devices']] == ['Cutter01']
    assert bool(options.get('production_layout')) == (layout == 'production')
    assert job['report_type'] == 'workshop'
    if layout == 'production':
        assert options['comprehensive_welding'] == [{'id': 'welding', 'source': 'weld-source'}]
        for invalid in (dict(options, production_layout="false"), {k: v for k, v in options.items() if k != 'production_layout'}):
            with pytest.raises(ValueError):
                job_parameters(dict(job, parameters_json=json.dumps(invalid)))
    else:
        assert 'comprehensive_welding' not in options

    complete_report(metadata, report_id)
    service.report_completed(report_id, now)
    delivery = repository.deliveries.claim_delivery(stamp)
    assert delivery['message_body'] == '原始正文'
    repository.deliveries.mark_delivery_failed(delivery, error='retry', next_attempt_at=stamp, now=stamp)
    retried = repository.deliveries.claim_delivery(stamp)
    assert retried['message_body'] == '原始正文' and retried['query_end'] == run['query_end']
    rows, _ = repository.deliveries.list_deliveries(page=1, page_size=10)
    assert rows[0]['query_start'] == run['query_start']

    # Delayed automation uses the originally scheduled day to resolve the edited plan.
    assert service.process_due_schedules(datetime(2026, 11, 26, 1, tzinfo=TZ))
    with repository.connect() as connection:
        item = connection.execute(
            "SELECT run_id FROM scheduled_report_runs WHERE schedule_id=%s AND trigger_type='scheduled'",
            (schedule['schedule_id'],),
        ).fetchone()
    automatic = repository.get_run(item['run_id'])
    assert automatic['query_start'] == '2026-11-24T17:00:00+08:00'
    assert automatic['query_end'] == '2026-11-25T00:00:00+08:00'
    assert automatic['report_date'] == '2026-11-24'
    automatic_job = metadata.get_job(automatic['report_id'])
    assert automatic_job['period_end'] == automatic['report_date']
    assert 'production_layout' not in json.loads(automatic_job['parameters_json'])
    assert automatic['message_body'] == '后来修改'


def test_production_layout_keeps_shift_run_queued_during_ending_sample(workflow):
    repository, _, service, old_run = workflow
    service.line_services["welding"] = SimpleNamespace(
        config=SimpleNamespace(enabled=True, type="welding"),
        report_provider=SimpleNamespace(source_identity=lambda: "weld-source"),
        pipeline=None,
    )
    old = repository.get_schedule(old_run["schedule_id"])
    now = datetime(2026, 11, 25, 7, tzinfo=TZ)
    schedule = repository.create_schedule(service.enrich_schedule({
        **old, "report_type": "workshop", "report_period": "custom_time", "run_time": "07:00",
        "query_window": {**NIGHT, "layout": "production"},
    }, now), user={"user_id": old["created_by_id"], "display_name": old["created_by_name"]}, now=now.isoformat())
    run = service.run_now(schedule["schedule_id"], now)
    assert not service._create_report_job(run, now)
    assert repository.get_run(run["run_id"])["status"] == "queued"
    assert service._create_report_job(run, now + timedelta(seconds=11))
    assert repository.get_run(run["run_id"])["report_id"]


def test_custom_report_uses_exact_windows_for_data_comparison_and_analysis(tmp_path):
    cfg = cutting_settings(project_root=tmp_path, data_source_mode='sqlserver')
    start = datetime(2026, 11, 24, 17, tzinfo=TZ)
    end = datetime(2026, 11, 25, 7, tzinfo=TZ)
    task = dict(task_id='work', cut_length=Decimal('18.5'), groove_length=Decimal('2.5'),
                work_time=Decimal('120'), source_updated_at=end.replace(tzinfo=None) - timedelta(seconds=1))
    calls = []

    def report_rows(name, parameters):
        assert name == 'workshop.sql'
        calls.append(parameters[1:3])
        return [{**task, 'production_date': task['source_updated_at'].date()}] if len(calls) == 1 else []

    query = QueryService(cfg, repository=SimpleNamespace(report_rows=report_rows))
    range_service = RangeReportService(cfg, query, SimpleNamespace(get_confirmations=lambda tasks: {}), None)

    def analyze_workshop(label, records, **kwargs):
        assert [row.task_id for row in records] == ['work']
        assert kwargs['business_window'] == (start, end)
        assert kwargs['comparison_date'] == '2026-11-23 17:00 至 2026-11-24 07:00'
        return AnalysisResult(status='success', mode='model', overview='', features='', alerts='', suggestions='')

    prepared = prepare_report(
        dict(report_id='custom-window', report_type='workshop', report_date='2026-11-25',
             period_start='2026-11-24', period_end='2026-11-25', project_code=None, ship_no=None,
             parameters={'query_start': start.isoformat(), 'query_end': end.isoformat()}),
        'workshop', settings=cfg, workshop_repository=None, range_service=range_service, query_service=query,
        statistics_service=StatisticsService(), chart_service=ChartService(),
        analysis_service=SimpleNamespace(analyze_workshop=analyze_workshop),
        ensure_active=lambda: None, update_status=lambda *args: None, analyze=lambda run, **kwargs: run(),
    )
    assert calls == [
        (start.replace(tzinfo=None), end.replace(tzinfo=None)),
        (datetime(2026, 11, 23, 17), datetime(2026, 11, 24, 7)),
        (datetime(2025, 11, 24, 17), datetime(2025, 11, 25, 7)),
    ]
    assert prepared.task_count == 1
    assert prepared.report['summary']['total_cut_length'] == 18.5
    assert prepared.report['closing_comparison'][0]['totals']['task_count'] == 1
    rendered = ReportService(cfg).environment.get_template('report.html.j2').render(
        report=prepared.report, demo_mode=False, echarts_source='', device_name='切割机')
    assert '时段同期对比' in rendered
    assert '2026-11-24 17:00' in rendered and '2026-11-25 07:00' in rendered


def test_demo_window_includes_start_and_excludes_end(tmp_path):
    cfg = cutting_settings(project_root=tmp_path, data_source_mode='demo')
    query = QueryService(cfg)
    date = datetime(2026, 11, 24, tzinfo=TZ).date()
    sample = query.fetch_report_data(ReportFilter(date))
    first, second = sample.equipment_records[:2]
    result = query.fetch_workshop_window((first.production_end_time, second.production_end_time))
    assert [record.task_id for record in result.workshop_records] == [first.task_id]

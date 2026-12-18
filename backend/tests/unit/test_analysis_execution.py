from tests.runtime_factories import make_device_runtime, make_pipeline_stub
from tests.web_fixtures import cutting_request
from tests.line_fixtures import cutting_settings
import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.modules.cutting import analysis_routes as analysis_api
from app.config import Settings
from app.models.domain import AnalysisResult, WorkshopRecord
from app.modules.reports.analysis import execution as analysis_execution, llm as llm_service
from app.core import report_deadline
from app.modules.reports.analysis.execution import (
    analysis_observation, analysis_operation, analysis_prepared, analysis_queue_remaining, analysis_stage,
)


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    for module in (analysis_execution, llm_service, report_deadline):
        monkeypatch.setattr(module, "monotonic", lambda: clock.now)
    return clock


def test_preparation_and_both_queues_reduce_one_total_response_budget(tmp_path, clock):
    settings = Settings(project_root=tmp_path, llm_queue_timeout_seconds=120, llm_timeout=90)
    with analysis_operation(settings, "leadership", "2026-10"):
        clock.now += 30  # Data preparation counts toward the end-to-end deadline.
        analysis_prepared()
        with analysis_stage("same_version_wait"):
            clock.now += 80
        assert analysis_queue_remaining(settings) == 40
        with analysis_stage("capacity_wait"):
            clock.now += 30
        assert analysis_queue_remaining(settings) == 10

        def respond(request):
            # No fresh 90-second allowance after spending 140 seconds.
            assert request.extensions["timeout"]["read"] == 70
            assert request.extensions["timeout"]["connect"] == 10
            return httpx.Response(200, json={})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            llm_service.post_llm_json(client, "http://llm.test", headers={}, payload={},
                                      timeout_seconds=90, max_response_bytes=100)
    assert report_deadline.remaining_seconds() is None


def test_exhausted_shared_queue_budget_never_starts_another_model(tmp_path, clock):
    settings = Settings(project_root=tmp_path, llm_queue_timeout_seconds=120)
    with analysis_operation(settings, "leadership", "2026-10"):
        with analysis_stage("same_version_wait"):
            clock.now += 120
        # The expired budget must fail before contacting the state database.
        with pytest.raises(llm_service.AnalysisCapacityError):
            with llm_service.llm_capacity(settings, database=object()):
                pytest.fail("expired work must not take a model slot")


def test_nested_analysis_preserves_shorter_export_deadline(tmp_path, clock):
    settings = Settings(project_root=tmp_path)
    with report_deadline.report_deadline(5):
        with analysis_operation(settings, "leadership", "2026-10"):
            clock.now += 3
            with analysis_operation(settings, "leadership", "2026-10"):
                assert report_deadline.remaining_seconds() == 2
        assert report_deadline.remaining_seconds() == 2
    assert report_deadline.remaining_seconds() is None


@pytest.mark.parametrize("fails", [False, True])
def test_timing_log_accounts_for_waits_on_success_and_failure(tmp_path, clock, caplog, fails):
    settings = Settings(project_root=tmp_path, device_id="Cutter01")
    caplog.set_level(logging.INFO, logger="app.services.analysis_execution")
    try:
        with analysis_operation(settings, "leadership", "2026-10", request_id="timing-request"):
            clock.now += 2
            analysis_prepared()
            for stage, seconds in (("cache", 1), ("same_version_wait", 3), ("capacity_wait", 4), ("model", 5)):
                with analysis_stage(stage):
                    clock.now += seconds
            analysis_observation(cache="generated", promoted=True, input_chars=123)
            if fails:
                raise ValueError("sensitive model content must not be logged")
    except ValueError:
        pass
    timing, = [record for record in caplog.records if record.msg.startswith('report analysis timing:')]
    message = timing.getMessage()
    for field in ("request_id=timing-request", "device=Cutter01", "total_ms=15000", "prepare_ms=2000",
                  "cache_ms=1000", "same_version_wait_ms=3000", "capacity_wait_ms=4000", "model_ms=5000",
                  "finalize_ms=0", "promoted=True", "input_chars=123"):
        assert field in message
    assert f"outcome={'ValueError' if fails else 'success'}" in message
    assert "sensitive" not in message


def test_analysis_api_includes_data_preparation_in_deadline_and_reports_timeout(tmp_path, clock):
    settings = cutting_settings(project_root=tmp_path, llm_queue_timeout_seconds=120, llm_timeout=90)
    from app.modules.cutting.leadership import LeadershipReportService
    from dataclasses import replace
    settings = replace(settings, data_source_mode='sqlserver', llm_enabled=True)

    def read(sql, parameters):
        assert report_deadline.remaining_seconds() == 210
        clock.now += 211
        report_deadline.ensure_time_remaining()

    leader = LeadershipReportService(settings, client=SimpleNamespace(fetch_result_sets=read))
    device = make_device_runtime(report_provider=SimpleNamespace(snapshot_service=None), settings=settings, report_analysis_service=SimpleNamespace(settings=settings),
                                 leadership_report_service=leader, pipeline=make_pipeline_stub())
    payload = analysis_api.AnalysisRequest(report_type="leadership", report_date="2026-10-01")
    with pytest.raises(HTTPException) as error:
        analysis_api.analyze_report(payload, cutting_request(device, request_id="api-request"))
    assert error.value.status_code == 503
    assert "智能分析处理超时" in error.value.detail
    assert "数据准备、排队和模型调用" in error.value.detail
    assert error.value.headers['Retry-After'] == '60'
    assert report_deadline.remaining_seconds() is None


@pytest.mark.parametrize('kind', ['leadership', 'workshop', 'equipment'])
@pytest.mark.parametrize('message', ['模型响应超时，请稍后重试。', '模型接口限流，请稍后重试。',
                                  '模型接口认证失败，请管理员检查密钥和访问权限。',
                                  '模型返回的分析未通过格式或数据校验，请重试。'])
def test_analysis_api_preserves_failure_reason_and_retry_header(monkeypatch, kind, message):
    from app.modules.reports.analysis.execution import AnalysisUnavailableError

    def fail(*args, **kwargs):
        raise AnalysisUnavailableError(message)

    device = make_device_runtime(report_provider=SimpleNamespace(snapshot_service=None), settings=cutting_settings(llm_enabled=True), report_analysis_service=SimpleNamespace(
        analyze_leadership=fail, analyze_workshop=fail, analyze_equipment=fail),
        leadership_report_service=SimpleNamespace(fetch=fail),
        workshop=SimpleNamespace(get_daily_report_records=fail),
        pipeline=make_pipeline_stub(query_service=SimpleNamespace(fetch_equipment_data=fail)))
    payload = analysis_api.AnalysisRequest(report_type=kind, report_date='2026-11-12')
    with pytest.raises(HTTPException) as error:
        analysis_api._analyze_report(payload, cutting_request(device))
    assert error.value.status_code == 503
    assert error.value.detail == message
    assert error.value.headers['Retry-After'] == '60'


def test_workshop_analysis_filters_each_period_and_does_not_publish_filtered_results(monkeypatch):
    def row(task_id, project, worker):
        return WorkshopRecord(task_id, project, None, None, None, None, None, None, confirmed_by=worker)

    selected = row('T-8', 'P1', 'W1')
    rows = [selected, row('T-9', 'P1', None), row('T-10', 'P2', 'W1')]
    def analyze(period, records, **options):
        assert period == '2026-11-12'
        assert records == options['comparison_records'] == options['year_ago_records'] == [selected]
        assert options['cache_filters'] == {'project_code': 'P1', 'task_id': 'T-8', 'confirmation_status': 'confirmed'}
        assert options['publish_latest'] is False
        return AnalysisResult(status='success', overview='已确认任务', features='', alerts='', suggestions='')

    device = make_device_runtime(report_provider=SimpleNamespace(snapshot_service=None), settings=cutting_settings(llm_enabled=True),
        report_analysis_service=SimpleNamespace(analyze_workshop=analyze),
        pipeline=make_pipeline_stub(range_service=SimpleNamespace(workshop_records=lambda *_: (None, rows))))
    payload = analysis_api.AnalysisRequest(report_type='workshop', report_date='2026-11-12',
        period_start='2026-11-12', period_end='2026-11-12',
        workshop_scope={'project_code': 'P1', 'task_id': 'T-8', 'confirmation_status': 'confirmed'})
    request = cutting_request(device, request_id='scoped-workshop')
    assert analysis_api._analyze_report(payload, request)['data']['overview'] == '已确认任务'

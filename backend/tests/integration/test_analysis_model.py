import json
import logging
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.modules.cutting.leadership import LeadershipReportService
from app.modules.reports.analysis.execution import (
    AnalysisUnavailableError,
)
from app.modules.reports.analysis.llm import (
    AnalysisCapacityError,
    AnalysisInputTooLarge,
    AnalysisOutputValidationError,
    LlmRequestTimeout,
    LlmService,
)
from app.modules.reports.analysis.service import (
    ReportAnalysisService,
    analysis_table_source_version,
    combined_analysis_source_version,
    leadership_analysis_source_version,
)
from app.modules.reports.analysis.workshop import (
    build_context as build_workshop_context,
)
from app.modules.reports.repository import MetadataRepository
from tests.analysis_fakes import model_analysis
from tests.line_fixtures import cutting_settings, source_client
from tests.report_analysis_fixtures import analysis_services as _services
from tests.report_analysis_fixtures import use_model_fixture


def test_disabled_model_does_not_generate_report_data_analysis(state_database, tmp_path: Path) -> None:
    settings = cutting_settings(
        project_root=tmp_path,
        demo_mode=True,
        data_source_mode="demo",
        llm_enabled=False,
    )
    settings.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    service = ReportAnalysisService(settings, metadata)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))

    with pytest.raises(AnalysisUnavailableError, match="未启用"):
        service.analyze_leadership(report)

    with state_database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM report_analyses").fetchone()['count'] == 0


def test_failed_model_call_is_not_cached_and_next_request_retries(state_database, tmp_path):
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    calls = 0

    def model(_report_type, context):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("model temporarily unavailable")
        return model_analysis(_report_type, context)

    use_model_fixture(service, model)
    with pytest.raises(AnalysisUnavailableError, match="暂不可用"):
        service.analyze_leadership(report)

    with state_database.connect() as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM report_analyses WHERE report_type = 'leadership'"
        ).fetchone()['count']
    assert count == 0
    assert service.metadata.get_analysis_source_version(
        report_type="leadership",
        report_date="2026-08",
    )["data_version"] == combined_analysis_source_version(
        leadership_analysis_source_version(report),
        analysis_table_source_version(report.monthly_records),
    )

    recovered = service.analyze_leadership(report)
    assert recovered.mode == "model"
    assert recovered.cached is False
    assert calls == 2


def test_analysis_output_quality_recovers_after_publishing_validated_same_version(state_database, tmp_path, caplog):
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    caplog.set_level(logging.INFO, logger='app.services.analysis_execution')

    def invalid(*args):
        raise AnalysisOutputValidationError('报表中没有这个数字')

    use_model_fixture(service, invalid)
    with pytest.raises(AnalysisUnavailableError):
        service.analyze_leadership(report, publish_latest=True)
    assert service.latest_default_analysis('leadership', date(2026, 8, 1)) is None
    use_model_fixture(service, model_analysis)
    result = service.analyze_leadership(report, publish_latest=True)
    failed, recovered = [record for record in caplog.records if hasattr(record, 'operations_quality')]
    assert failed.operations_quality['state'] == 'output_rejected'
    assert recovered.operations_quality['state'] == 'verified'
    assert failed.operations_quality['data_version'] == recovered.operations_quality['data_version'] == result.data_version
    assert failed.operations_fields['resource_id'] == recovered.operations_fields['resource_id']


@pytest.mark.parametrize('error, message', [
    (AnalysisCapacityError('智能分析排队超时，请稍后重试。'), '排队超时'),
    (LlmRequestTimeout('deadline'), '模型响应超时'),
    (httpx.ReadTimeout('read'), '模型响应超时'),
    (httpx.ConnectError('connect'), '无法连接模型接口'),
    *[(httpx.HTTPStatusError('provider error', request=httpx.Request('POST', 'http://llm.local'),
                            response=httpx.Response(status)), message)
      for status, message in [(429, '限流'), (401, '认证失败'), (403, '认证失败'), (503, 'HTTP 503')]],
])
def test_model_failure_explains_recovery_action_and_does_not_poison_cache(state_database, tmp_path, caplog, error, message):
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))

    def fail(*args, **kwargs):
        raise error

    use_model_fixture(service, fail)
    with pytest.raises(AnalysisUnavailableError, match=message):
        service.analyze_leadership(report)
    assert 'device=Cutter01' in caplog.text
    assert 'report_type=leadership' in caplog.text
    use_model_fixture(service, model_analysis)
    assert service.analyze_leadership(report).cached is False
    assert service.analyze_leadership(report).cached is True


def test_oversized_report_explains_input_problem_instead_of_model_outage(state_database, tmp_path):
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))

    def fail(*args, **kwargs):
        raise AnalysisInputTooLarge('智能分析输入超过配置容量，请缩小报表范围后重试。')

    use_model_fixture(service, fail)
    with pytest.raises(AnalysisUnavailableError, match='缩小报表范围'):
        service.analyze_leadership(report)


@pytest.mark.parametrize('report_type', ['leadership', 'workshop', 'equipment'])
def test_response_header_timeout_is_explained_and_all_report_types_can_recover(state_database, tmp_path, monkeypatch, report_type):
    settings, service = _services(state_database, tmp_path)
    service.llm = LlmService(replace(settings, llm_api_key='test-key', llm_base_url='http://llm.test', llm_timeout=90), database=state_database)
    original_client = httpx.Client
    attempts = []

    def respond(request):
        attempts.append(request)
        assert request.extensions['timeout']['read'] > 30
        if len(attempts) == 1:
            # The deployed failure occurs before any response headers arrive.
            raise httpx.ReadTimeout('The read operation timed out', request=request)
        content = dict(headline='连接恢复后的分析', summary='本期暂无任务。', key_metric_ids=[], findings=[], actions=[])
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(content)}}]})

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr('app.modules.reports.analysis.llm.httpx.Client',
                        lambda **kwargs: original_client(transport=transport, **kwargs))
    parameters = dict(report_type=report_type, report_date='2026-10-13',
                      context=build_workshop_context('2026-10-13', []), force=False)
    with pytest.raises(AnalysisUnavailableError, match='模型响应超时'):
        service._analyze(**parameters)
    assert service._analyze(**parameters).cached is False
    assert service._analyze(**parameters).cached is True
    assert len(attempts) == 2


def test_model_output_with_fabricated_statistics_is_rejected(state_database, tmp_path, monkeypatch, caplog):
    settings, service = _services(state_database, tmp_path)
    model_settings = replace(
        settings,
        llm_enabled=True,
        llm_api_key="test-key",
        llm_base_url="http://llm.test",
    )
    service.settings = model_settings
    service.llm = LlmService(model_settings, database=state_database)

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            content = {
                "headline": "本期生产任务已汇总",
                "summary": "本期完成 999999 项任务。",
                "key_metric_ids": [], "findings": [], "actions": [],
            }
            return {"choices": [{"message": {"content": json.dumps(content)}}]}

    calls = 0

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def post(self, *_args, **_kwargs):
            nonlocal calls
            calls += 1
            return FakeResponse()

    monkeypatch.setattr("app.modules.reports.analysis.llm.httpx.Client", FakeClient)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))

    with pytest.raises(AnalysisUnavailableError, match='未通过格式或数据校验'):
        service.analyze_leadership(report)
    assert calls == 2
    assert 'device=Cutter01 report_type=leadership report_date=2026-08 analysis_id=' in caplog.text
    assert '分析包含输入中不存在的数量' in caplog.text
    assert model_settings.llm_api_key not in caplog.text

    with state_database.connect() as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM report_analyses WHERE report_type = 'leadership'"
        ).fetchone()['count']
    assert count == 0

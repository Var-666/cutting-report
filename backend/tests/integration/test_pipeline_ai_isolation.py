from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from tests.line_fixtures import cutting_settings
from datetime import datetime, timedelta
from tests.report_pipeline_fixtures import REPORT_DATE, pipeline_job as create_pipeline_job, rendered_reports
from app.modules.reports.generation.common import cutting_report_identity
from app.modules.reports.analysis.execution import AnalysisUnavailableError
from app.modules.reports.analysis.llm import AnalysisOutputValidationError, LlmRequestTimeout
from app.modules.cutting.pipeline import ReportPipeline, ReportPipelineCancelled, ReportAnalysisPendingError
from app.core.report_deadline import ReportOperationTimeout
from app.core.request_cancellation import SqlRequestCancelled
from tests.analysis_fakes import model_analysis


def test_unavailable_analysis_log_identifies_the_report_and_reason(tmp_path, caplog):
    pipeline = ReportPipeline.__new__(ReportPipeline)
    pipeline.settings = cutting_settings(project_root=tmp_path, llm_enabled=True)
    pipeline._cancellation_check = None
    def unavailable():
        raise AnalysisUnavailableError('模型响应超时')
    with pytest.raises(ReportAnalysisPendingError):
        pipeline._analyze_or_wait(unavailable, report_id='report-to-diagnose', report_type='leadership')
    assert 'report_id=report-to-diagnose report_type=leadership reason=模型响应超时' in caplog.text


SCENARIOS = [(kind, interval) for kind in ("leadership", "workshop", "equipment")
             for interval in (False, True)]


class ReportSource:
    """SQL Server day rows and monthly result sets with independently interruptible reads."""
    def __init__(self):
        self.failures = []
        self.error = None
        self.fail_primary = False

    def fetch_all(self, sql, parameters):
        if len(parameters) == 3:
            return []
        start = parameters[1]
        day = start.date() + timedelta(days=int(start.hour == 17))
        if self.error and (self.fail_primary or (day < REPORT_DATE and parameters[2].date() <= REPORT_DATE)):
            self.failures.append(day)
            raise self.error("source unavailable")
        stamp = datetime.combine(day, datetime.min.time())
        return [dict(task_id=day.isoformat(), production_date=day, production_time=stamp,
                     production_end_time=stamp + timedelta(hours=1), source_updated_at=stamp + timedelta(hours=1),
                     equipment_id='Cutter01', project_code='A', ship_no='A', cut_length=10, groove_length=1,
                     work_time=3600, program_no='P', segment_name='S')]

    def fetch_result_sets(self, sql, parameters):
        if self.error and self.fail_primary:
            raise self.error("source unavailable")
        total = dict(task_count=1, cut_length_m=10, work_time_seconds=3600)
        return [[dict(total, period_start=REPORT_DATE, groove_length_m=1, remark_count=0)],
                [dict(total, period_start=REPORT_DATE.replace(day=1), project_name='A')]]


def pipeline_job(*args, **kwargs):
    return create_pipeline_job(*args, source=ReportSource(), **kwargs)


def intercept_history(pipeline, error, *, fail_primary=False):
    source = pipeline.query_service.repository.client
    source.error = error
    source.fail_primary = fail_primary
    return source.failures


def facts(report):
    captured = {key: report[key] for key in (
        "filters", "units", "charts", "leadership", "summary", "data_quality", "attention_items",
        "workshop_records", "worker_summaries", "equipment_summary", "equipment_records", "energy_notice"
    ) if key in report}
    if "leadership" in captured:
        leadership = dict(captured["leadership"])
        if leadership.get("snapshot"):
            leadership["snapshot"] = {key: value for key, value in leadership["snapshot"].items()
                                      if key != "data_as_of"}
        captured["leadership"] = leadership
    if "energy_month" in report:
        captured["energy_month_rows"] = report["energy_month"]["rows"]
    return captured


@pytest.mark.parametrize(("report_type", "interval"), SCENARIOS)
@pytest.mark.parametrize("failure", ["disabled", "model_timeout", "model_invalid"])
def test_unavailable_model_keeps_report_unpublished(state_database, tmp_path, report_type, interval, failure):
    pipeline, job = pipeline_job(state_database, tmp_path, report_type, interval, llm_enabled=failure != "disabled")
    error = LlmRequestTimeout("slow model") if failure == "model_timeout" else AnalysisOutputValidationError("invalid model output")
    model = Mock(side_effect=error)
    pipeline.analysis_service.llm.analyze_context = model
    reports = rendered_reports(pipeline)
    with pytest.raises(ReportAnalysisPendingError) as pending:
        pipeline.run(job)
    assert pipeline.metadata.get_job(job["report_id"])["relative_path"] is None
    assert not reports
    if failure == "disabled":
        assert isinstance(pending.value.__cause__, AnalysisUnavailableError)
        model.assert_not_called()
    else:
        model.assert_called()


@pytest.mark.parametrize(("report_type", "interval"), [case for case in SCENARIOS if case != ("leadership", False)])
def test_missing_comparison_history_keeps_report_unpublished(state_database, tmp_path, report_type, interval):
    pipeline, job = pipeline_job(state_database, tmp_path, report_type, interval)
    model = Mock(side_effect=model_analysis)
    pipeline.analysis_service.llm.analyze_context = model
    reports = rendered_reports(pipeline)
    historical = intercept_history(pipeline, OSError)
    with pytest.raises(ReportAnalysisPendingError):
        pipeline.run(job)
    assert pipeline.metadata.get_job(job["report_id"])["relative_path"] is None
    assert not reports and len(historical) == 1
    model.assert_not_called()


def test_monthly_leadership_report_needs_no_comparison_query(state_database, baseline_state, tmp_path):
    baseline, baseline_job = pipeline_job(baseline_state[0], tmp_path / "baseline", "leadership", False)
    baseline.analysis_service.llm.analyze_context = model_analysis
    expected_reports = rendered_reports(baseline)
    baseline.run(baseline_job)

    pipeline, job = pipeline_job(state_database, tmp_path, "leadership", False)
    model = Mock(side_effect=model_analysis)
    pipeline.analysis_service.llm.analyze_context = model
    actual_reports = rendered_reports(pipeline)
    historical = intercept_history(pipeline, OSError)
    pipeline.run(job)
    completed = pipeline.metadata.get_job(job["report_id"])
    assert completed["status"] == "completed"
    assert completed["task_count"] > 0
    html = (pipeline.settings.reports_dir / completed["relative_path"]).read_text()
    assert completed["ai_status"] == 'success'
    assert "报告结束" in html
    assert facts(actual_reports[0]) == facts(expected_reports[0])
    model.assert_called()
    assert not historical


@pytest.mark.parametrize(("report_type", "interval"), SCENARIOS)
def test_required_source_failure_still_prevents_report_publication(state_database, tmp_path, report_type, interval):
    pipeline, job = pipeline_job(state_database, tmp_path, report_type, interval)
    intercept_history(pipeline, OSError, fail_primary=True)
    with pytest.raises(OSError, match="source unavailable"):
        pipeline.run(job)
    assert pipeline.metadata.get_job(job["report_id"])["status"] != "completed"
    assert list(pipeline.settings.reports_dir.rglob("*.html")) == []


@pytest.mark.parametrize("error", [SqlRequestCancelled, ReportOperationTimeout, ReportPipelineCancelled])
def test_control_signals_in_ai_preparation_are_not_degraded(state_database, tmp_path, error):
    pipeline, job = pipeline_job(state_database, tmp_path, "equipment", False)
    intercept_history(pipeline, error)
    with pytest.raises(ReportAnalysisPendingError if error is ReportOperationTimeout else error, match="source unavailable"):
        pipeline.run(job)
    assert pipeline.metadata.get_job(job["report_id"])["status"] != "completed"


@pytest.mark.parametrize(('report_type', 'interval'), SCENARIOS)
def test_report_reuses_current_analysis_and_omits_it_when_history_changes(state_database, tmp_path, monkeypatch, report_type, interval):
    pipeline, job = pipeline_job(state_database, tmp_path, report_type, interval)
    if report_type == 'leadership' and not interval:
        from pathlib import Path
        pipeline.settings.echarts_vendor_path.write_text((Path(__file__).parents[3] / 'vendor/echarts.min.js').read_text())
    pipeline.analysis_service.llm.analyze_context = model_analysis
    pipeline.run(job)
    original = pipeline.metadata.get_job(job['report_id'])
    original_html = (pipeline.settings.reports_dir / original['relative_path']).read_text()
    monkeypatch.setattr(pipeline.analysis_service.llm, 'analyze_context', lambda *_: pytest.fail('cached report must not wait on a model'))
    # The second export must observe the source outage even if the first populated the SQL cache.
    pipeline.query_service.cache_revision.publish()
    history_calls = intercept_history(pipeline, OSError)
    reports = rendered_reports(pipeline)
    pipeline.metadata.create_job(report_id='cached-report', device_id='Cutter01', report_type=report_type,
        parameters={"source_fingerprint": cutting_report_identity(pipeline.settings)},
        report_date=job['report_date'], project_code=None, ship_no=None, request_id='cached-report',
        created_at=job['created_at'], period_start=job.get('period_start'), period_end=job.get('period_end'))
    retry = pipeline.metadata.claim_next_job(job['created_at'])
    pipeline.run(retry)
    completed = pipeline.metadata.get_job('cached-report')
    assert completed['status'] == 'completed'
    analysis = reports[0]['analysis']
    html = (pipeline.settings.reports_dir / completed['relative_path']).read_text()
    has_optional_history = report_type != 'leadership' or interval
    assert len(history_calls) == (1 if has_optional_history else 0)
    assert '本期生产记录已整理' in original_html
    if has_optional_history:
        assert completed['ai_status'] == analysis['status'] == 'unavailable'
        assert '历史分析与本次导出统计不匹配' in analysis['overview']
        assert '历史分析与本次导出统计不匹配' in html
        assert '本期生产记录已整理' not in html
    else:
        assert completed['ai_status'] == 'success'
        assert analysis['cached']
        assert '本期生产记录已整理' in html
        assert '智能分析暂不可用' not in html
    assert 'class="analysis-sparkline"' not in html
    if report_type == 'leadership' and not interval:
        from app.modules.reports.pdf import PdfService
        email = PdfService(operation_timeout_seconds=30).render_email(pipeline.settings.reports_dir / completed['relative_path'])
        assert email.images
        assert all(f'src="cid:{cid}"' in email.html for cid in email.images)
        assert all(image.startswith(b'\x89PNG\r\n\x1a\n') for image in email.images.values())


def test_waiting_report_survives_consumer_restart_and_publishes_only_after_model_recovers(state_database, tmp_path):
    from app.workers.report_worker import ReportWorker
    pipeline, job = pipeline_job(state_database, tmp_path, 'workshop', False)
    metadata = pipeline.metadata
    automation = Mock()
    def unavailable(*_):
        raise LlmRequestTimeout('fixture model outage')
    pipeline.analysis_service.llm.analyze_context = unavailable
    worker = ReportWorker(pipeline.settings, metadata, pipeline=pipeline, automation_service=automation)
    worker._process_report(job, ZoneInfo(pipeline.settings.timezone))
    waiting = metadata.get_job(job['report_id'])
    assert waiting['status'] == 'pending' and waiting['ai_status'] == 'waiting'
    assert list(pipeline.settings.reports_dir.rglob('*.html')) == []
    automation.report_completed.assert_not_called()
    automation.report_failed.assert_not_called()
    with metadata.connect() as connection:
        connection.execute('UPDATE report_jobs SET analysis_next_attempt=0 WHERE report_id=%s', (job['report_id'],))
    pipeline.analysis_service.llm.analyze_context = model_analysis
    restarted = ReportWorker(pipeline.settings, metadata, pipeline=pipeline, automation_service=automation)
    restarted._process_report(metadata.claim_next_job(job['created_at']), ZoneInfo(pipeline.settings.timezone))
    completed = metadata.get_job(job['report_id'])
    assert completed['status'] == 'completed' and completed['ai_status'] == 'success'
    html = (pipeline.settings.reports_dir / completed['relative_path']).read_text()
    assert '本期生产记录已整理' in html and '智能分析暂不可用' not in html
    automation.report_completed.assert_called_once()
    automation.report_failed.assert_not_called()

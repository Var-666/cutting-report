"""Leadership report content preparation using the pipeline's existing dependencies."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import Settings
from app.models.domain import AnalysisResult, LeadershipReportResult, to_primitive
from app.modules.reports.charts import ChartService
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.range_reports import RangeReportService
from app.modules.reports.analysis.service import ReportAnalysisService
from app.modules.reports.periods import summary_filters
from app.modules.reports.generation.common import (
    report_analysis_payload,
    PreparedReport,
    job_chart_type,
    is_range_job,
    job_period,
    recent_twelve_month_period,
    report_meta,
    report_reference_at,
)


def _leadership_data(
    period_start: date, period_end: date, summary_end: date, *, range_job: bool,
    leadership_service: LeadershipReportService, range_service: RangeReportService
) -> LeadershipReportResult:
    """Adapt the legacy month query to the common period report shape."""
    if range_job:
        primary = range_service.leadership(period_start, period_end, force=True)
        monthly_leadership = leadership_service.fetch(summary_end, force=True)
    else:
        # Keep the aggregated month query and its natural-month comparisons.
        monthly_leadership = leadership_service.fetch(period_start, force=True)
        primary = monthly_leadership
    return replace(
        primary,
        period_start=period_start,
        period_end=period_end,
        monthly_records=monthly_leadership.monthly_records,
        twelve_month_total=monthly_leadership.twelve_month_total,
    )


def prepare_report(
    job: dict, *,
    settings: Settings,
    leadership_service: LeadershipReportService,
    range_service: RangeReportService,
    chart_service: ChartService,
    analysis_service: ReportAnalysisService,
    ensure_active: Callable[[], None],
    update_status: Callable[[str, str], None],
    analyze: Callable[..., AnalysisResult],
) -> PreparedReport:
    ensure_active()
    timezone = ZoneInfo(settings.timezone)
    period_start, period_end = job_period(job)
    range_job = is_range_job(job)
    summary_start, summary_end = recent_twelve_month_period(job, period_end)
    cache_filters = summary_filters(summary_start, summary_end)
    leadership = _leadership_data(
        period_start, period_end, summary_end, range_job=range_job,
        leadership_service=leadership_service, range_service=range_service,
    )
    chart_type = job_chart_type(job)
    charts = chart_service.build_leadership(leadership, chart_type)
    ensure_active()

    update_status("calculating", "正在计算生产指标和月季年同期对比")
    comparison = range_service.cutting_closing_comparison(
        period_start, period_end, report_reference_at(job, settings.timezone), grouping="month_quarter_year",
    )
    ensure_active()
    update_status("analyzing", "正在生成智能分析")

    # Legacy jobs use the monthly cache identity. Load comparisons only on a cache miss.
    cache_report = leadership if range_job else replace(leadership, period_start=None, period_end=None)

    def analyze_leadership() -> AnalysisResult:
        report = (range_service.attach_leadership_comparison(leadership, period_start, period_end)
                  if range_job else cache_report)
        return analysis_service.analyze_leadership(
            report, monthly_records=leadership.monthly_records, cache_filters=cache_filters,
        )

    analysis = analyze(analyze_leadership, cached=lambda: analysis_service.cached_analysis(
        'leadership', cache_report, monthly_records=leadership.monthly_records, cache_filters=cache_filters,
    ))
    generated_at = datetime.now(timezone)
    report = {
        "meta": report_meta(
            settings=settings,
            job=job,
            report_type="leadership",
            generated_at=generated_at,
            data_updated_at=None,
        ),
        "filters": {
            "report_date": period_start.isoformat(),
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "project_code": None,
            "ship_no": None,
        },
        "units": {
            "length": "米",
            "work_time": "HH:mm:ss",
            "gas": "数据库原始单位",
            "electricity": "数据库原始单位",
        },
        "leadership": to_primitive(leadership),
        "daily_production": comparison[0] if comparison else None,
        "closing_comparison": comparison[1:],
        "charts": charts,
        "visualization": {"chart_type": chart_type},
        "analysis": report_analysis_payload(analysis),
    }
    return PreparedReport(
        report=report,
        generated_at=generated_at,
        task_count=leadership.current_month_total.task_count,
        analysis_status=analysis.status,
    )

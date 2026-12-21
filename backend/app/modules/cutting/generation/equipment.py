"""Equipment report content preparation using the pipeline's existing dependencies."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import Settings
from app.models.domain import AnalysisResult, ReportFilter, to_primitive
from app.modules.reports.charts import ChartService
from app.modules.energy.periods import EnergyPeriodService
from app.modules.cutting.analysis.inputs import task_energy_inputs
from app.modules.cutting.service import QueryService
from app.modules.cutting.range_reports import RangeReportService
from app.modules.cutting.analysis.service import ReportAnalysisService
from app.modules.reports.periods import period_label, previous_equal_range, previous_year_date, summary_filters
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


def prepare_report(
    job: dict, *,
    settings: Settings,
    range_service: RangeReportService,
    query_service: QueryService,
    energy_period_service: EnergyPeriodService,
    chart_service: ChartService,
    analysis_service: ReportAnalysisService,
    ensure_active: Callable[[], None],
    update_status: Callable[[str, str], None],
    analyze: Callable[..., AnalysisResult],
) -> PreparedReport:
    ensure_active()
    timezone = ZoneInfo(settings.timezone)
    period_start, period_end = job_period(job)
    legacy_day = not is_range_job(job)
    report_month = None
    if legacy_day:
        report_month = str(
            job["parameters"].get("report_month") or period_start.isoformat()[:7]
        )
        try:
            month_date = date.fromisoformat(report_month + "-01")
            if not 1900 <= month_date.year <= 2100:
                raise ValueError()
        except ValueError:
            raise ValueError("设备报表导出月份无效") from None

    update_status("calculating", "正在计算任务与能耗")
    tasks = range_service.equipment_tasks(period_start, period_end, force=True)
    task_report = to_primitive(tasks)
    closing_comparison = range_service.cutting_closing_comparison(
        period_start, period_end, report_reference_at(job, settings.timezone), include_meter_energy=True,
    )
    if legacy_day:
        # The old daily format includes daily totals for one selected month.
        month_report = energy_period_service.get_month(report_month, force=True)
        cache_filters = {"daily_summary_month": report_month}
    else:
        summary_start, summary_end = recent_twelve_month_period(job, period_end)
        cache_filters = summary_filters(summary_start, summary_end)
        month_report = energy_period_service.get_monthly_range(summary_start, summary_end, force=True)
    chart_type = job_chart_type(job)
    charts = chart_service.build_energy_period(task_report, month_report, chart_type)
    summary = task_report["summary"]
    update_status("analyzing", "正在生成智能分析")

    def analyze_equipment() -> AnalysisResult:
        inputs = task_energy_inputs(tasks)
        comparison_start, comparison_end = previous_equal_range(period_start, period_end)
        comparison_records = query_service.fetch_equipment_data(
            ReportFilter(
                report_date=comparison_start,
                period_start=comparison_start,
                period_end=comparison_end,
            )
        ).records
        year_ago_date = None
        year_ago_records = None
        comparison_records = energy_period_service.filter_task_records(comparison_records)
        if legacy_day:
            year_ago_date = previous_year_date(period_start)
            year_ago_records = energy_period_service.filter_task_records(
                query_service.fetch_equipment_data(
                    ReportFilter(report_date=year_ago_date)
                ).records
            )
        return analysis_service.analyze_equipment(
            period_label(period_start, period_end),
            inputs, energy_units=tasks["units"],
            energy_summary_rows=month_report["rows"],
            cache_filters=cache_filters,
            comparison={
                "comparison_records": comparison_records,
                "comparison_date": period_label(comparison_start, comparison_end),
                "year_ago_records": year_ago_records,
                "year_ago_date": year_ago_date.isoformat() if year_ago_date else None,
            },
        )

    analysis = analyze(analyze_equipment, cached=lambda: analysis_service.cached_analysis('equipment',
        period_label(period_start, period_end), energy_units=task_report['units'], energy_summary_rows=month_report['rows'],
        cache_filters=cache_filters))
    ensure_active()
    generated_at = datetime.now(timezone)
    filters = {
        "report_date": period_start.isoformat(),
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "project_code": None,
        "ship_no": None,
    }
    if legacy_day:
        filters["report_month"] = report_month
    report = {
        "meta": report_meta(
            settings=settings,
            job=job,
            report_type="equipment",
            generated_at=generated_at,
            data_updated_at=tasks.get("data_updated_at"),
        ),
        "filters": filters,
        "units": task_report["units"],
        "energy_notice": task_report["energy_notice"],
        "closing_comparison": closing_comparison,
        "equipment_summary": summary,
        "equipment_records": task_report["records"],
        "energy_month": month_report,
        "charts": charts,
        "visualization": {"chart_type": chart_type},
        "analysis": report_analysis_payload(analysis),
    }
    return PreparedReport(
        report=report,
        generated_at=generated_at,
        task_count=summary["task_count"],
        analysis_status=analysis.status,
    )

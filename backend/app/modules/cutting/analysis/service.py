"""Cutting-specific analysis preparation and validation of displayed report versions."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from app.config import Settings
from app.models.domain import (
    AnalysisResult, EquipmentRecord, LeadershipReportResult, ReportFilter,
    SummaryBaseRecord, SummaryMetrics, WorkshopRecord, to_primitive,
)
from app.modules.cutting.analysis.equipment import build_context as build_equipment_context
from app.modules.cutting.analysis.insights import comparison_insights
from app.modules.cutting.analysis.leadership import build_context as build_leadership_context
from app.modules.cutting.analysis.workshop import build_context as build_workshop_context
from app.modules.cutting.service import QueryService
from app.modules.reports.analysis.brief import period_scope
from app.modules.reports.analysis.engine import AnalysisEngine, report_analysis_operation
from app.modules.reports.analysis.execution import AnalysisDataVersionMismatch
from app.modules.reports.analysis.source_versions import analysis_table_source_version, combined_analysis_source_version
from app.modules.reports.closing_comparison import Window
from app.modules.reports.periods import period_label
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.snapshot_repository import fingerprint


def leadership_analysis_source_version(report: LeadershipReportResult | dict) -> str:
    data = to_primitive(report)
    relevant = {
        key: data.get(key)
        for key in (
            "report_month",
            "period_start",
            "period_end",
            "daily_records",
            "monthly_records",
            "current_month_total",
            "comparison_total",
            "comparison_start",
            "comparison_end",
            "year_ago_total",
            "project_distribution",
        )
    }
    for field in ("daily_records", "monthly_records"):
        relevant[field].sort(key=lambda row: row["period_start"])
    relevant["project_distribution"].sort(key=lambda row: row["project_name"])
    return fingerprint(relevant)


def workshop_analysis_source_version(report_date: str, records: Sequence[WorkshopRecord | dict]) -> str:
    rows = sorted(to_primitive(records), key=lambda row: row["task_id"])
    return fingerprint({"report_date": report_date, "records": rows})


def _require_current_data_version(expected: str | None, actual: str) -> None:
    if expected and expected != actual:
        raise AnalysisDataVersionMismatch(
            "报表数据已更新，请刷新当前报表后重新生成智能分析。"
        )


class ReportAnalysisService(AnalysisEngine):
    def __init__(self, settings: Settings, metadata: MetadataRepository, *, query_service: QueryService | None = None) -> None:
        super().__init__(settings, metadata)
        self.query_service = query_service

    @report_analysis_operation("leadership")
    def analyze_leadership(
        self,
        report: LeadershipReportResult,
        *,
        monthly_records: list | None = None,
        records: list[SummaryBaseRecord] | None = None,
        expected_data_version: str | None = None,
        force: bool = False,
        publish_latest: bool = False,
        cache_filters: dict | None = None,
        _reuse_key: str | None = None,
    ) -> AnalysisResult:
        summary_rows = report.monthly_records if monthly_records is None else monthly_records
        source_data_version = combined_analysis_source_version(
            leadership_analysis_source_version(report),
            analysis_table_source_version(summary_rows),
        )
        _require_current_data_version(expected_data_version, source_data_version)
        if records is None and self.query_service is not None:
            scope = period_scope('leadership', period_label(report.period_start, report.period_end)
                                 if report.period_start and report.period_end else report.report_month.strftime('%Y-%m'))
            records = self.query_service.fetch_summary_data(ReportFilter(report_date=date.fromisoformat(scope['period_start']),
                period_start=date.fromisoformat(scope['period_start']), period_end=date.fromisoformat(scope['period_end'])), force=force).summary_records
        context = build_leadership_context(report, summary_rows, records)
        return self.analyze_context(
            finalize=comparison_insights,
            report_type="leadership",
            report_date=context["report_month"],
            context=context,
            force=force,
            source_data_version=source_data_version,
            publish_latest=publish_latest,
            record_source_version=publish_latest or not cache_filters,
            reuse_key=_reuse_key,
        )

    @report_analysis_operation("workshop")
    def analyze_workshop(
        self,
        report_date: str,
        records: list[WorkshopRecord],
        *,
        summary: SummaryMetrics | None = None,
        comparison_records: list[WorkshopRecord] | None = None,
        comparison_date: str | None = None,
        year_ago_records: list[WorkshopRecord] | None = None,
        year_ago_date: str | None = None,
        expected_data_version: str | None = None,
        force: bool = False,
        publish_latest: bool = False,
        cache_filters: dict | None = None,
        business_window: Window | None = None,
        _reuse_key: str | None = None,
    ) -> AnalysisResult:
        source_data_version = combined_analysis_source_version(
            workshop_analysis_source_version(report_date, records)
        )
        _require_current_data_version(expected_data_version, source_data_version)
        context = build_workshop_context(
            report_date, records, summary=summary,
            comparison_records=comparison_records,
            comparison_date=comparison_date,
            year_ago_records=year_ago_records,
            year_ago_date=year_ago_date,
        )
        if business_window is not None:
            start, end = business_window
            context['scope'].update(window_start=start.isoformat(), window_end=end.isoformat())
        return self.analyze_context(
            finalize=comparison_insights,
            report_type="workshop",
            report_date=report_date,
            context=context,
            force=force,
            source_data_version=source_data_version,
            publish_latest=publish_latest,
            reuse_key=_reuse_key,
            record_source_version=business_window is None and not any(
                value and (key != 'confirmation_status' or value != 'all')
                for key, value in (cache_filters or {}).items()
            ),
            ongoing_until=business_window[1] if business_window is not None else None,
        )

    @report_analysis_operation("equipment")
    def analyze_equipment(
        self,
        report_date: str,
        records: list[EquipmentRecord],
        *,
        equipment_summary: dict | None = None,
        energy_units: dict[str, str] | None = None,
        energy_notice: str = "",
        energy_summary_rows: list[dict] | None = None,
        comparison_records: list[EquipmentRecord] | None = None,
        comparison_date: str | None = None,
        year_ago_records: list[EquipmentRecord] | None = None,
        year_ago_date: str | None = None,
        source_data_version: str | None = None,
        expected_data_version: str | None = None,
        force: bool = False,
        publish_latest: bool = False,
        cache_filters: dict | None = None,
        _reuse_key: str | None = None,
    ) -> AnalysisResult:
        if source_data_version is not None:
            source_data_version = combined_analysis_source_version(
                source_data_version,
                analysis_table_source_version(energy_summary_rows or []),
            )
            _require_current_data_version(expected_data_version, source_data_version)
        context = build_equipment_context(
            report_date, records,
            equipment_summary=equipment_summary,
            energy_connected=self.settings.energy_connected,
            energy_units=energy_units,
            energy_notice=energy_notice,
            energy_summary_rows=energy_summary_rows,
            comparison_records=comparison_records,
            comparison_date=comparison_date,
            year_ago_records=year_ago_records,
            year_ago_date=year_ago_date,
        )
        return self.analyze_context(
            finalize=comparison_insights,
            report_type="equipment",
            report_date=report_date,
            context=context,
            force=force,
            source_data_version=source_data_version,
            publish_latest=publish_latest,
            record_source_version=publish_latest or not cache_filters,
            reuse_key=_reuse_key,
        )

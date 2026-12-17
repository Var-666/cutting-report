"""Prepare cutting report inputs for interactive and scheduled analysis."""
from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from app.models.domain import AnalysisResult, EquipmentRecord, ReportFilter, WorkshopRecord
from app.models.report_contracts import WorkshopAnalysisScope
from app.modules.cutting.range_reports import filter_workshop_records
from app.modules.energy.periods import restore_task_energy_records
from app.modules.reports.analysis.service import equipment_analysis_source_version
from app.modules.reports.periods import comparison_inputs, period_label, recent_twelve_month_start, summary_filters

if TYPE_CHECKING:
    from app.modules.cutting.leadership import LeadershipReportService
    from app.modules.cutting.range_reports import RangeReportService
    from app.modules.cutting.service import QueryService
    from app.modules.cutting.workshop_repository import WorkshopReportRepository
    from app.modules.energy.periods import EnergyPeriodService
    from app.modules.reports.analysis.service import ReportAnalysisService

ANALYSIS_DATA_VERSION_PATTERN = r"^[0-9a-f]{64}\.[0-9a-f]{64}$"


class AnalysisRequest(BaseModel):
    report_type: Literal["leadership", "workshop", "equipment"]
    report_date: date
    period_start: date | None = None
    period_end: date | None = None
    summary_period_start: date | None = None
    summary_period_end: date | None = None
    workshop_scope: WorkshopAnalysisScope | None = None
    data_version: str | None = Field(
        default=None,
        pattern=ANALYSIS_DATA_VERSION_PATTERN,
    )
    force: bool = False

    def summary_period(self) -> tuple[date, date]:
        end = self.summary_period_end or self.period_end or self.report_date
        return self.summary_period_start or recent_twelve_month_start(end), end

    def is_default_view(self) -> bool:
        if self.report_type == "workshop":
            return not (self.workshop_scope and self.workshop_scope.model_dump(exclude_defaults=True)) and (
                self.period_start is None or self.period_start == self.period_end == self.report_date)
        if self.period_start is not None:
            return False
        summary_start, summary_end = self.summary_period()
        if summary_start != recent_twelve_month_start(summary_end):
            return False
        if self.report_type == "leadership":
            return summary_end.replace(day=1) == self.report_date.replace(day=1)
        return summary_end == self.report_date

    def analysis_options(self) -> dict:
        return {
            "expected_data_version": self.data_version,
            "force": self.force,
            "publish_latest": self.is_default_view(),
        }


def analyze_leadership(
    payload: AnalysisRequest, service: ReportAnalysisService,
    leadership: LeadershipReportService, ranges: RangeReportService,
) -> AnalysisResult:
    if payload.period_start and payload.period_end:
        report = ranges.leadership_with_comparison(payload.period_start, payload.period_end)
    else:
        month = payload.report_date.replace(day=1)
        report = leadership.fetch(month)
        # Never analyze a placeholder while the first page snapshot is warming.
        if report.source_mode == "sqlserver" and report.snapshot.data_as_of is None:
            report = leadership.fetch(month, force=True)
    start, end = payload.summary_period()
    monthly_report = leadership.fetch(end.replace(day=1))
    first_month = start.replace(day=1)
    return service.analyze_leadership(
        report,
        monthly_records=[row for row in monthly_report.monthly_records if first_month <= row.period_start <= end],
        cache_filters=summary_filters(start, end), **payload.analysis_options(),
    )


def analyze_workshop(
    payload: AnalysisRequest, service: ReportAnalysisService, workshop: WorkshopReportRepository,
    query: QueryService, ranges: RangeReportService, filters: dict,
) -> AnalysisResult | None:
    if payload.period_start and payload.period_end:
        def load(start: date, end: date) -> list[WorkshopRecord]:
            _, rows = ranges.workshop_records(start, end)
            return filter_workshop_records(rows, **filters)

        start, end = payload.period_start, payload.period_end
        return service.analyze_workshop(
            period_label(start, end), load(start, end), cache_filters=filters,
            **comparison_inputs(start, end, load), **payload.analysis_options(),
        )

    day = payload.report_date
    report, rows = workshop.get_daily_report_records(day.isoformat())
    if report is None:
        return None

    def history(selected: date, _end: date) -> list[WorkshopRecord] | None:
        previous, records = workshop.get_daily_report_records(selected.isoformat())
        return query.enrich_ship_names(records) if previous else None

    return service.analyze_workshop(
        day.isoformat(), query.enrich_ship_names(rows),
        **comparison_inputs(day, day, history), **payload.analysis_options(),
    )


def task_energy_inputs(records: list[EquipmentRecord], task_report: dict) -> dict:
    return {
        "records": restore_task_energy_records(records, task_report),
        "energy_data_mode": task_report["summary"].get("energy_data_mode") or "unavailable",
        "energy_units": task_report["units"],
        "energy_notice": task_report.get("energy_notice") or "",
    }


def equipment_inputs(
    query: QueryService, energy: EnergyPeriodService, records: list[EquipmentRecord],
    task_report: dict, start: date, end: date | None = None,
) -> dict:
    def load(first: date, last: date) -> list[EquipmentRecord]:
        filters = (ReportFilter(report_date=first, period_start=first, period_end=last)
                   if end is not None else ReportFilter(report_date=first))
        return energy.filter_task_records(query.fetch_equipment_data(filters).records)

    return {
        **task_energy_inputs(records, task_report),
        **comparison_inputs(start, end or start, load),
        "source_data_version": equipment_analysis_source_version(task_report),
    }


def analyze_equipment(
    payload: AnalysisRequest, service: ReportAnalysisService, query: QueryService,
    energy: EnergyPeriodService, ranges: RangeReportService,
) -> AnalysisResult:
    if payload.period_start and payload.period_end:
        equipment, tasks = ranges.equipment_tasks(payload.period_start, payload.period_end)
    else:
        equipment = query.fetch_equipment_data(ReportFilter(report_date=payload.report_date))
        tasks = energy.get_task_day(payload.report_date, equipment.records)
    start = payload.period_start or payload.report_date
    inputs = equipment_inputs(query, energy, equipment.records, tasks, start, payload.period_end)
    summary = payload.summary_period()
    return service.analyze_equipment(
        period_label(start, payload.period_end or start),
        energy_summary_rows=energy.get_monthly_range(*summary)["rows"],
        cache_filters=summary_filters(*summary), **inputs, **payload.analysis_options(),
    )

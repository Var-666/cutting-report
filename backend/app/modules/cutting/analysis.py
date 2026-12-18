"""Prepare cutting report inputs for interactive and scheduled analysis."""
from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from app.models.domain import (
    AnalysisResult, EquipmentRecord, LeadershipReportResult, QueryBundle, ReportFilter, SummaryBaseRecord, WorkshopRecord,
)
from app.modules.reports.snapshots import SnapshotRefreshBusy, SnapshotRefreshFailed
from app.models.report_contracts import WorkshopAnalysisScope
from app.modules.cutting.range_reports import filter_workshop_records
from app.modules.energy.periods import restore_task_energy_records
from app.modules.reports.analysis.service import equipment_analysis_source_version
from app.modules.reports.periods import comparison_inputs, comparison_periods, period_label, recent_twelve_month_start, summary_filters

if TYPE_CHECKING:
    from app.modules.cutting.leadership import LeadershipReportService
    from app.modules.cutting.range_reports import RangeReportService
    from app.modules.cutting.reports import CuttingReportProvider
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


SnapshotScope = tuple[str, date, date]


def analysis_snapshots(provider: CuttingReportProvider, scopes: list[SnapshotScope], *,
                       requested_at: float | None = None, retry_failed: bool = False) -> dict[SnapshotScope, Any]:
    """Queue all missing periods on the first request, before invoking the model."""
    results = {}
    pending = None
    for scope in dict.fromkeys(scopes):
        kind, start, end = scope
        query = {'report_month': start} if kind == 'leadership' else {'start': start, 'end': end}
        try:
            try:
                data = provider.fetch_summary(kind, query, requested_at=requested_at, include_analysis_records=True)
            except SnapshotRefreshFailed:
                if not retry_failed:
                    raise
                data = provider.fetch_summary(kind, query, force=True, include_analysis_records=True)
            results[scope] = data.payload
        except SnapshotRefreshBusy as exc:
            pending = exc
    if pending:
        raise pending
    return results


def leadership_month(month: date) -> SnapshotScope:
    first = month.replace(day=1)
    return 'leadership', first, first.replace(day=monthrange(first.year, first.month)[1])


def analyze_leadership(
    payload: AnalysisRequest, service: ReportAnalysisService,
    leadership: LeadershipReportService, ranges: RangeReportService,
    provider: CuttingReportProvider | None = None,
) -> AnalysisResult:
    start, end = payload.summary_period()
    records = None
    if provider is not None:
        summary = leadership_month(end)
        if payload.period_start and payload.period_end:
            period = ('leadership-range', payload.period_start, payload.period_end)
            views = analysis_snapshots(provider, [summary, period], retry_failed=payload.force)
            report = TypeAdapter(LeadershipReportResult).validate_python(views[period])
            raw = views[period]['_analysis_records']
        else:
            month_scope = leadership_month(payload.report_date)
            details = ('leadership:source', month_scope[1], month_scope[2])
            views = analysis_snapshots(provider, [month_scope, summary, details], retry_failed=payload.force)
            report = views[month_scope]
            raw = views[details]['records']
        records = TypeAdapter(list[SummaryBaseRecord]).validate_python(raw)
        monthly_report = views[summary]
    elif payload.period_start and payload.period_end:
        report = ranges.leadership_with_comparison(payload.period_start, payload.period_end)
    else:
        month = payload.report_date.replace(day=1)
        report = leadership.fetch(month)
        # Never analyze a placeholder while the first page snapshot is warming.
        if report.source_mode == "sqlserver" and report.snapshot.data_as_of is None:
            report = leadership.fetch(month, force=True)
    if provider is None:
        monthly_report = leadership.fetch(end.replace(day=1))
    first_month = start.replace(day=1)
    return service.analyze_leadership(
        report, records=records,
        monthly_records=[row for row in monthly_report.monthly_records if first_month <= row.period_start <= end],
        cache_filters=summary_filters(start, end), **payload.analysis_options(),
    )


def analyze_workshop(
    payload: AnalysisRequest, service: ReportAnalysisService, workshop: WorkshopReportRepository,
    query: QueryService, ranges: RangeReportService, filters: dict,
    provider: CuttingReportProvider | None = None,
) -> AnalysisResult | None:
    if payload.period_start and payload.period_end:
        start, end = payload.period_start, payload.period_end
        scopes = [('workshop:source', first, last) for first, last in ((start, end), *comparison_periods(start, end))]
        views = analysis_snapshots(provider, scopes, retry_failed=payload.force) if provider is not None else {}

        def load(first: date, last: date) -> list[WorkshopRecord]:
            if provider is not None:
                bundle = TypeAdapter(QueryBundle).validate_python(views['workshop:source', first, last])
                rows = ranges.with_workshop_confirmations(bundle.workshop_records)
            else:
                _, rows = ranges.workshop_records(first, last)
            return filter_workshop_records(rows, **filters)

        return service.analyze_workshop(
            period_label(start, end), load(start, end), cache_filters=filters,
            **comparison_inputs(start, end, load), **payload.analysis_options(),
        )

    day = payload.report_date
    report, rows = workshop.get_daily_report_records(day.isoformat())
    if report is None:
        return None

    def saved(selected: date, records: list[WorkshopRecord]) -> list[WorkshopRecord]:
        if provider is not None:
            return provider.saved_workshop_rows(selected, records)
        return query.enrich_ship_names(records)

    def history(selected: date, _end: date) -> list[WorkshopRecord] | None:
        previous, records = workshop.get_daily_report_records(selected.isoformat())
        return saved(selected, records) if previous else None

    return service.analyze_workshop(
        day.isoformat(), saved(day, rows),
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
    task_report: dict, start: date, end: date | None = None, *,
    snapshots: dict[SnapshotScope, Any] | None = None,
) -> dict:
    def load(first: date, last: date) -> list[EquipmentRecord]:
        if snapshots is not None:
            rows = snapshots['equipment:source', first, last]['records']
            return energy.filter_task_records(TypeAdapter(list[EquipmentRecord]).validate_python(rows))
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
    provider: CuttingReportProvider | None = None,
) -> AnalysisResult:
    start = payload.period_start or payload.report_date
    end = payload.period_end or start
    summary = payload.summary_period()
    views = None
    if provider is not None:
        period = ('energy:range' if payload.period_start else 'energy:tasks', start, end)
        monthly = ('energy:monthly-range', *summary)
        scopes = [('equipment:source', first, last) for first, last in comparison_periods(start, end)]
        views = analysis_snapshots(provider, [period, monthly, *scopes], retry_failed=payload.force)
        tasks = views[period]['task_report'] if payload.period_start else views[period]
        records = TypeAdapter(list[EquipmentRecord]).validate_python(tasks['records'])
    elif payload.period_start and payload.period_end:
        equipment, tasks = ranges.equipment_tasks(start, end)
        records = equipment.records
    else:
        records = query.fetch_equipment_data(ReportFilter(report_date=start)).records
        tasks = energy.get_task_day(start, records)
    inputs = equipment_inputs(query, energy, records, tasks, start, payload.period_end, snapshots=views)
    totals = views['energy:monthly-range', *summary] if views is not None else energy.get_monthly_range(*summary)
    return service.analyze_equipment(
        period_label(start, end), energy_summary_rows=totals["rows"],
        cache_filters=summary_filters(*summary), **inputs, **payload.analysis_options(),
    )

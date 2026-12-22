from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, TypedDict


@dataclass(slots=True)
class ReportFilter:
    report_date: date
    project_code: str | None = None
    ship_no: str | None = None
    period_start: date | None = None
    period_end: date | None = None

    @property
    def start_date(self) -> date:
        return self.period_start or self.report_date

    @property
    def end_date(self) -> date:
        return self.period_end or self.report_date

    @property
    def end_exclusive(self) -> date:
        return self.end_date + timedelta(days=1)


@dataclass(slots=True)
class SummaryBaseRecord:
    task_id: str
    project_code: str | None
    ship_no: str | None
    segment_name: str | None
    program_no: str | None
    cut_length: Decimal | None
    groove_length: Decimal | None
    work_time: Decimal | None
    production_time: datetime | None = None
    source_updated_at: datetime | None = None
    production_date: date | None = None


def confirmation_rate(confirmed: int, total: int) -> float | None:
    return round(confirmed / total * 100, 1) if total else None


@dataclass(slots=True)
class WorkshopRecord:
    task_id: str
    project_code: str | None
    ship_no: str | None
    segment_name: str | None
    program_no: str | None
    cut_length: Decimal | None
    groove_length: Decimal | None
    work_time: Decimal | None
    remark: str | None = None
    production_time: datetime | None = None
    confirmed_by_id: str | None = None
    confirmed_by: str | None = None
    confirmed_by_company_no: str | None = None
    confirmed_at: datetime | None = None
    production_date: date | None = None
    snapshot_revision: int = 1


class DailyEquipmentMetrics(TypedDict):
    task_count: int
    work_time_seconds: Decimal | None


@dataclass(slots=True)
class EquipmentRecord:
    task_id: str
    equipment_id: str | None
    project_code: str | None
    ship_no: str | None
    segment_name: str | None
    cut_length: Decimal | None
    work_time: Decimal | None
    gas_consumption: Decimal | None
    electricity_consumption: Decimal | None
    production_time: datetime | None = None
    remark: str | None = None
    production_end_time: datetime | None = None
    gas_data_status: str = "missing"
    electricity_data_status: str = "missing"
    energy_note: str | None = None
    energy_details: dict[str, Any] = field(default_factory=dict)
    production_date: date | None = None


def production_day(record: SummaryBaseRecord | WorkshopRecord | EquipmentRecord) -> date | None:
    """Source queries supply the completion date; start-time fallback is for legacy records only."""
    stamp = record.production_date
    if stamp is not None:
        return stamp
    event_time = record.production_time
    return event_time.date() if event_time is not None else None


@dataclass(slots=True)
class QueryBundle:
    summary_records: list[SummaryBaseRecord]
    workshop_records: list[WorkshopRecord]
    equipment_records: list[EquipmentRecord]
    data_updated_at: datetime | None = None


@dataclass(slots=True)
class LeadershipPeriodRecord:
    period_start: date
    task_count: int
    cut_length_m: Decimal | None
    groove_length_m: Decimal | None
    work_time_seconds: int | None
    remark: str | None = None
    missing_cut_length_count: int = 0
    missing_groove_length_count: int = 0


@dataclass(slots=True)
class ProjectDistributionRecord:
    project_name: str
    task_count: int
    cut_length_m: Decimal | None
    work_time_seconds: int | None


@dataclass(slots=True)
class LeadershipSnapshotState:
    data_as_of: datetime | None = None
    stale: bool = False
    refreshing: bool = False
    cached: bool = False
    source: str = "database"
    query_duration_ms: int | None = None


@dataclass(slots=True)
class LeadershipReportResult:
    report_month: date
    source_mode: str
    daily_records: list[LeadershipPeriodRecord]
    monthly_records: list[LeadershipPeriodRecord]
    current_month_total: LeadershipPeriodRecord
    twelve_month_total: LeadershipPeriodRecord
    year_ago_total: LeadershipPeriodRecord | None = None
    project_distribution: list[ProjectDistributionRecord] = field(default_factory=list)
    snapshot: LeadershipSnapshotState = field(default_factory=LeadershipSnapshotState)
    period_start: date | None = None
    period_end: date | None = None
    comparison_total: LeadershipPeriodRecord | None = None
    comparison_start: date | None = None
    comparison_end: date | None = None
    year_ago_to_date_cut_length_m: Decimal | None = None
    year_ago_to_date_task_count: int | None = None


@dataclass(slots=True)
class SummaryMetrics:
    task_count: int = 0
    total_cut_length: Decimal | None = Decimal("0")
    total_groove_length: Decimal | None = Decimal("0")
    total_work_time: Decimal | None = Decimal("0")
    avg_cut_length: Decimal | None = None
    avg_groove_length: Decimal | None = None
    avg_work_time: Decimal | None = None
    max_cut_length: Decimal | None = None
    min_cut_length: Decimal | None = None
    max_groove_length: Decimal | None = None
    min_groove_length: Decimal | None = None
    max_work_time: Decimal | None = None
    min_work_time: Decimal | None = None


@dataclass(slots=True)
class AttentionItem:
    level: str
    category: str
    task_id: str | None
    message: str


@dataclass(slots=True)
class AnalysisResult:
    status: str
    overview: str
    features: str
    alerts: str
    suggestions: str
    mode: str = "model"
    facts: list[dict[str, Any]] = field(default_factory=list)
    data_version: str | None = None
    generated_at: str | None = None
    cached: bool = False
    brief: dict[str, Any] | None = None
    cache_note: str | None = None
    display: dict[str, Any] | None = None


@dataclass(slots=True)
class StatisticsResult:
    summary: SummaryMetrics
    valid_summary_records: list[SummaryBaseRecord]
    data_quality: list[AttentionItem] = field(default_factory=list)
    attention_items: list[AttentionItem] = field(default_factory=list)


def to_primitive(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {key: to_primitive(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {key: to_primitive(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_primitive(item) for item in value]
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import partial
import logging
from threading import Lock
from time import monotonic
from typing import Any, SupportsInt, TypedDict
from zoneinfo import ZoneInfo

from app.config import Settings
from app.core.operations_logging import data_quality
from app.modules.cutting.statistics import measured_task, task_totals
from app.modules.cutting.repository import CuttingQueryRepository, decimal_value
from app.services.ship_name_service import ShipNameService
from app.modules.reports.cache_revision import CacheRevision
from app.modules.reports.query_cache import QueryCache, QueryResults
from app.modules.reports.closing_comparison import CUTOFF, Totals, Window, business_day_window, closing_bucket
from app.database.sqlserver import SqlServerClient
from app.models.domain import (
    DailyEquipmentMetrics,
    EquipmentRecord,
    QueryBundle,
    ReportFilter,
    SummaryBaseRecord,
    WorkshopRecord,
    production_day,
)

# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.query_service')


@dataclass(frozen=True, slots=True)
class EquipmentQueryResult:
    records: list[EquipmentRecord]
    data_updated_at: datetime | None = None


def _date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


class _TaskFields(TypedDict):
    task_id: str
    project_code: str | None
    ship_no: str | None
    segment_name: str | None
    cut_length: Decimal | None
    work_time: Decimal | None
    production_time: datetime | None


def _task_fields(row: dict[str, Any]) -> _TaskFields:
    return {
        "task_id": str(row["task_id"]),
        "project_code": row.get("project_code"),
        "ship_no": row.get("ship_no"),
        "segment_name": row.get("segment_name"),
        "cut_length": decimal_value(row.get("cut_length")),
        "work_time": decimal_value(row.get("work_time")),
        "production_time": row.get("production_time"),
    }


def _latest_update(rows: list[dict[str, Any]]) -> datetime | None:
    return max((stamp for row in rows if (stamp := row.get("source_updated_at"))), default=None)


class QueryService:
    def __init__(self, settings: Settings, *, client: SqlServerClient | None = None, ship_names: ShipNameService | None = None, repository: CuttingQueryRepository | None = None) -> None:
        self.settings = settings
        self.ship_names = ship_names
        self.cache_revision = CacheRevision(settings, "production")
        self.repository = repository or CuttingQueryRepository(client, settings.report_machine_no)
        self._equipment_cache = QueryCache[EquipmentQueryResult]()
        self._bundle_cache = QueryCache[QueryBundle]()
        self._equipment_metrics_cache = QueryCache[dict[str, DailyEquipmentMetrics]](limit=32)
        self._latest_date_lock = Lock()
        self._latest_date_cache = QueryResults[date | None]()
        self._workshop_prepare_locks = [Lock() for _ in range(16)]
        self._workshop_cache = QueryResults[QueryBundle](limit=32)

    def enrich_ship_names(self, records: list, *, force: bool = False) -> list:
        return self.ship_names.enrich(records, force=force) if self.ship_names else records

    def _ship_records(self, records: list, filters: ReportFilter, *, force: bool = False) -> list:
        records = self.enrich_ship_names(records, force=force)
        if self.ship_names and filters.ship_no:
            records = [row for row in records if row.ship_no == filters.ship_no]
        return records

    def prepare_workshop_data(self, report_date: date) -> QueryBundle:
        """Read-only, short-lived warmup; does not create reports or confirmations."""
        prepare_lock = self._workshop_prepare_locks[hash(report_date) % len(self._workshop_prepare_locks)]
        with prepare_lock:
            cache_key = (report_date, self.cache_revision.version())
            cached = self._workshop_cache.get(cache_key)
            if cached and cached.expires_at > monotonic():
                return cached.value
            bundle = self.fetch_workshop_data(ReportFilter(report_date=report_date))
            ttl = min(60, self.settings.report_data_cache_seconds)
            if ttl > 0 and bundle.workshop_records:
                self._workshop_cache.put(cache_key, bundle, ttl=ttl, now=monotonic())
            return bundle

    def fetch_report_data(self, filters: ReportFilter) -> QueryBundle:
        if self.settings.effective_data_source_mode == "demo":
            return self._demo_data(filters)
        summary = self.fetch_summary_data(filters)
        workshop = self.fetch_workshop_data(filters)
        equipment = self.fetch_equipment_data(filters)
        updated = [
            value
            for value in (
                summary.data_updated_at,
                workshop.data_updated_at,
                equipment.data_updated_at,
            )
            if value is not None
        ]
        return QueryBundle(
            summary.summary_records,
            workshop.workshop_records,
            equipment.records,
            max(updated) if updated else None,
        )

    def _cache_key(self, kind: str, filters: ReportFilter) -> tuple:
        return (
            kind,
            filters.start_date,
            filters.end_date,
            filters.project_code,
            filters.ship_no,
            self.cache_revision.version(),
        )

    def _fetch_cached_bundle(
        self,
        kind: str,
        filters: ReportFilter,
        loader: Callable[[ReportFilter], QueryBundle],
        *,
        force: bool = False,
    ) -> QueryBundle:
        return self._bundle_cache.read(
            self._cache_key(kind, filters), lambda: loader(filters),
            ttl=self.settings.report_data_cache_seconds, force=force,
        )

    def fetch_summary_data(
        self, filters: ReportFilter, *, force: bool = False
    ) -> QueryBundle:
        if self.settings.effective_data_source_mode == "sqlserver":
            bundle = self._fetch_cached_bundle(
                "summary", filters, self._sqlserver_summary_data, force=force
            )
            return replace(bundle, summary_records=self._ship_records(bundle.summary_records, filters, force=force))
        bundle = self.fetch_report_data(filters)
        return QueryBundle(bundle.summary_records, [], [], bundle.data_updated_at)

    def fetch_summary_periods(
        self, current: ReportFilter, previous: ReportFilter, *, force: bool = False,
    ) -> tuple[QueryBundle, list[SummaryBaseRecord]]:
        """Read adjacent leadership periods once. Only current tasks need ship names."""
        if self.settings.effective_data_source_mode == "demo":
            return self.fetch_summary_data(current), self.fetch_summary_data(previous).summary_records
        combined = replace(current, report_date=previous.start_date, period_start=previous.start_date)
        bundle = self._fetch_cached_bundle("summary", combined, self._sqlserver_summary_data, force=force)
        rows: list[SummaryBaseRecord] = []
        prior: list[SummaryBaseRecord] = []
        for row in bundle.summary_records:
            stamp = production_day(row)
            if stamp is not None and stamp < current.start_date:
                prior.append(row)
            else:
                rows.append(row)
        updated = max((row.source_updated_at for row in rows if row.source_updated_at), default=None)
        return QueryBundle(self._ship_records(rows, current, force=force), [], [], updated), prior

    def fetch_workshop_data(
        self, filters: ReportFilter, *, force: bool = False, business_days: bool = False
    ) -> QueryBundle:
        if self.settings.effective_data_source_mode == "sqlserver":
            loader = partial(self._sqlserver_workshop_data, business_days=True) if business_days else self._sqlserver_workshop_data
            kind = "workshop:business_days" if business_days else "workshop"
            bundle = self._fetch_cached_bundle(kind, filters, loader, force=force)
            return replace(bundle, workshop_records=self._ship_records(bundle.workshop_records, filters, force=force))
        if business_days:
            window = business_day_window(filters.start_date, filters.end_date, ZoneInfo(self.settings.timezone))
            return self._demo_workshop_window(filters, window, business_days=True)
        bundle = self.fetch_report_data(filters)
        return QueryBundle([], bundle.workshop_records, [], bundle.data_updated_at)

    def fetch_workshop_window(self, window: Window, *, include_equipment: bool = False) -> QueryBundle:
        start, end = (stamp.astimezone(ZoneInfo(self.settings.timezone)) for stamp in window)
        filters = ReportFilter(start.date(), period_end=(end - timedelta(microseconds=1)).date())
        if self.settings.effective_data_source_mode == "sqlserver":
            bundle = self._sqlserver_workshop_data(filters, window=(start, end), include_equipment=include_equipment)
            return replace(bundle, workshop_records=self._ship_records(bundle.workshop_records, filters, force=True))
        return self._demo_workshop_window(filters, (start, end), include_equipment=include_equipment)

    def _demo_workshop_window(self, filters: ReportFilter, window: Window, *, business_days: bool = False,
                              include_equipment: bool = False) -> QueryBundle:
        start, end = window
        bundle = self._demo_data(replace(filters, report_date=start.date(), period_start=start.date(), period_end=end.date()))
        completed = {row.task_id: row.production_end_time for row in bundle.equipment_records
                     if row.production_end_time is not None and start <= row.production_end_time < end}
        records = [replace(row, production_date=self._workshop_business_date(completed[row.task_id])
                           if business_days else completed[row.task_id].date())
                   for row in bundle.workshop_records if row.task_id in completed]
        equipment = [row for row in bundle.equipment_records if row.task_id in completed] if include_equipment else []
        return QueryBundle([], records, equipment, max(completed.values(), default=None))

    def fetch_equipment_data(
        self, filters: ReportFilter, *, force: bool = False
    ) -> EquipmentQueryResult:
        """Fetch only equipment rows and coalesce repeated per-day requests."""
        result = self._equipment_cache.read(
            self._cache_key("equipment", filters), lambda: self._fetch_equipment_uncached(filters),
            ttl=self.settings.report_data_cache_seconds, force=force,
        )
        return replace(result, records=self._ship_records(result.records, filters, force=force))

    def fetch_equipment_month_metrics(
        self, report_month: date, *, force: bool = False
    ) -> dict[str, DailyEquipmentMetrics]:
        """Return configured-machine task counts and cutting seconds by day."""
        month_start = report_month.replace(day=1)
        month_end = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
        return self.fetch_equipment_range_metrics(month_start, month_end, force=force)

    def fetch_equipment_range_metrics(
        self, start_date: date, end_exclusive: date, *, force: bool = False
    ) -> dict[str, DailyEquipmentMetrics]:
        """Return cached daily equipment metrics for a range."""
        if end_exclusive <= start_date:
            return {}
        return self._equipment_metrics_cache.read_serialized(
            (start_date, end_exclusive, self.cache_revision.version()),
            lambda: self._fetch_equipment_range_metrics_uncached(start_date, end_exclusive),
            ttl=self.settings.report_data_cache_seconds, force=force,
        )

    def _fetch_equipment_range_metrics_uncached(
        self, start_date: date, end_exclusive: date
    ) -> dict[str, DailyEquipmentMetrics]:
        """Return daily equipment metrics for a range using one source query."""
        allowed = {
            value.strip().casefold()
            for value in self.settings.energy_report_equipment_ids
            if value and value.strip()
        }
        allowed &= {self.settings.report_machine_no.casefold()}
        if not allowed:
            return {}

        totals: dict[str, DailyEquipmentMetrics] = {}

        def add(
            report_date: object,
            equipment_id: object,
            work_time: object,
            task_count: SupportsInt | str | None = 1,
        ) -> None:
            if not equipment_id or str(equipment_id).strip().casefold() not in allowed:
                return
            try:
                stamp = _date(report_date)
            except ValueError:
                return
            if stamp is None:
                return
            value = decimal_value(work_time)
            if value is not None and value < 0:
                return
            key = stamp.isoformat()
            bucket = totals.setdefault(
                key, {"work_time_seconds": Decimal("0"), "task_count": 0}
            )
            seconds = bucket["work_time_seconds"]
            bucket["work_time_seconds"] = seconds + value if seconds is not None and value is not None else None
            bucket["task_count"] += int(task_count or 0)

        if self.settings.effective_data_source_mode == "demo":
            stamp = start_date
            while stamp < end_exclusive:
                for row in self._demo_data(ReportFilter(report_date=stamp)).equipment_records:
                    add(stamp, row.equipment_id, row.work_time)
                stamp += timedelta(days=1)
            return totals

        rows = self.repository.report_rows(
            "equipment_month_work_time.sql",
            (self.settings.report_machine_no, start_date, end_exclusive),
        )
        for row in rows:
            add(
                row.get("report_date"),
                row.get("equipment_id"),
                row.get("work_time_seconds"),
                row.get("task_count"),
            )
        return totals

    def _fetch_equipment_uncached(self, filters: ReportFilter) -> EquipmentQueryResult:
        if self.settings.effective_data_source_mode == "demo":
            bundle = self._demo_data(filters)
            return EquipmentQueryResult(bundle.equipment_records, bundle.data_updated_at)
        return self._sqlserver_equipment_data(filters)

    def _report_rows(
        self, name: str, filters: ReportFilter, window: Window | None = None,
    ) -> list[dict[str, Any]]:
        if window is None:
            start = datetime.combine(filters.start_date, time.min)
            end = datetime.combine(filters.end_exclusive, time.min)
        else:
            start, end = (stamp.replace(tzinfo=None) for stamp in window)
        ship = None if self.ship_names else filters.ship_no
        return self.repository.report_rows(name, (
            self.settings.report_machine_no, start, end, filters.project_code, filters.project_code, ship, ship,
        ))

    def _sqlserver_equipment_data(self, filters: ReportFilter) -> EquipmentQueryResult:
        rows = self._report_rows("equipment.sql", filters)
        records = [
            EquipmentRecord(
                **_task_fields(row),
                equipment_id=row.get("equipment_id"),
                gas_consumption=decimal_value(row.get("gas_consumption")),
                electricity_consumption=decimal_value(row.get("electricity_consumption")),
                production_date=_date(row.get("production_date")),
                production_end_time=row.get("production_end_time"),
                remark=row.get("remark"),
            )
            for row in rows
        ]
        latest_update = _latest_update(rows)
        self._observe_query_quality('equipment', filters, rows, records, latest_update)
        return EquipmentQueryResult([measured_task(row) for row in records], latest_update)

    def list_projects(self, filters: ReportFilter) -> list[str]:
        if self.settings.effective_data_source_mode == "demo":
            return ["A001", "A002", "B101"]
        rows = self.repository.list_projects(filters)
        return [str(row["project_code"]) for row in rows]

    def list_ships(self, filters: ReportFilter, *, force: bool = False) -> list[str]:
        if self.settings.effective_data_source_mode == "demo":
            names = ["A001", "A002", "B101"]
            return [filters.project_code] if filters.project_code in names else names
        rows = self.repository.list_ships(filters)
        if self.ship_names:
            names = self.ship_names.names_for([str(row['project_name']) for row in rows], force=force)
            if names is None:
                if force:
                    raise ConnectionError('BM 船名查询失败，保留上次筛选结果')
                return []
            return sorted({name for name in names.values() if name})
        return [str(row["project_name"]) for row in rows]

    def latest_production_date(
        self, on_or_before: date, *, force: bool = False
    ) -> date | None:
        cache_seconds = self.settings.report_data_cache_seconds
        if cache_seconds <= 0:
            return self._latest_production_date_uncached(on_or_before)

        now = monotonic()
        cache_key = (on_or_before, self.cache_revision.version())
        with self._latest_date_lock:
            cached = self._latest_date_cache.get(cache_key)
            if not force and cached and cached.expires_at > now:
                return cached.value
            result = self._latest_production_date_uncached(on_or_before)
            self._latest_date_cache.put(cache_key, result, ttl=cache_seconds, now=now)
            return result

    def _latest_production_date_uncached(self, on_or_before: date) -> date | None:
        if self.settings.effective_data_source_mode == "demo":
            return on_or_before
        return self.repository.latest_production_date(on_or_before)

    def fetch_cutting_closing_totals(
        self, start: datetime, end: datetime, *, project_code: str | None = None, ship_no: str | None = None,
    ) -> dict[datetime, Totals]:
        sqlserver = self.settings.effective_data_source_mode == "sqlserver"
        if sqlserver and not (project_code or ship_no):
            return {
                datetime.fromisoformat(str(row["bucket_start"])).replace(tzinfo=start.tzinfo): dict(
                    task_count=int(row["task_count"]),
                    cut_length_m=decimal_value(row["cut_length_m"]),
                    groove_length_m=decimal_value(row["groove_length_m"]),
                    work_time_seconds=int(row["work_time_seconds"]) if row["work_time_seconds"] is not None else None,
                )
                for row in self.repository.cutting_closing_totals(start, end)
            }
        filters = ReportFilter(
            report_date=start.date(), period_end=(end - timedelta(microseconds=1)).date(),
            project_code=project_code, ship_no=ship_no,
        )
        bundle = self.fetch_summary_data(filters, force=True)
        buckets: dict[datetime, list[SummaryBaseRecord]] = {}
        for row in bundle.summary_records:
            if project_code and row.project_code != project_code:
                continue
            # summary_base.sql reads END_TIME into source_updated_at.
            completed_at = row.source_updated_at if sqlserver else (
                row.production_time + timedelta(seconds=float(row.work_time or 0)) if row.production_time else None
            )
            if completed_at is None:
                continue
            try:
                stamp = datetime.fromisoformat(str(completed_at))
            except ValueError:
                continue
            stamp = stamp.astimezone(start.tzinfo) if stamp.tzinfo else stamp.replace(tzinfo=start.tzinfo)
            if not start <= stamp < end:
                continue
            buckets.setdefault(closing_bucket(stamp), []).append(row)
        return {stamp: task_totals(rows) for stamp, rows in buckets.items()}

    def _observe_query_quality(self, kind: str, filters: ReportFilter, rows, records, latest_update):
        seen = set()
        invalid = 0
        for raw, record in zip(rows, records, strict=True):
            task_id = record.task_id.strip()
            day = record.production_date
            if raw['task_id'] is None or not task_id or task_id in seen or day is None or not filters.start_date <= day <= filters.end_date:
                invalid += 1
            seen.add(task_id)
        start, end = filters.start_date.isoformat(), filters.end_date.isoformat()
        message = '报表源数据含缺失或重复任务编号、无效统计日期' if invalid else '报表源任务编号和统计日期校验通过'
        data_quality(logger, 'REPORT_QUERY_DATA_QUALITY', message,
                     scope=(kind, start, end, filters.project_code, filters.ship_no, self.settings.report_machine_no),
                     level=logging.ERROR if invalid else logging.INFO, state='invalid_report_rows' if invalid else 'verified',
                     line_id=self.settings.device_id, source_id=self.settings.source_fingerprint, stage=kind,
                     period_start=start, period_end=end, summary_count=len(records), missing_count=invalid,
                     data_as_of=latest_update.isoformat() if isinstance(latest_update, datetime) else None)

    def _sqlserver_summary_data(self, filters: ReportFilter) -> QueryBundle:
        rows = self._report_rows("summary_base.sql", filters)
        records = [
            SummaryBaseRecord(
                **_task_fields(row),
                program_no=row.get("program_no"),
                groove_length=decimal_value(row.get("groove_length")),
                production_date=_date(row.get("production_date")),
                source_updated_at=row.get("source_updated_at"),
            )
            for row in rows
        ]
        return QueryBundle([measured_task(row) for row in records], [], [], _latest_update(rows))

    @staticmethod
    def _workshop_business_date(completed_at: datetime) -> date:
        return completed_at.date() + timedelta(days=completed_at.time() >= CUTOFF)

    def _sqlserver_workshop_data(self, filters: ReportFilter, *, business_days: bool = False,
                                 window: Window | None = None, include_equipment: bool = False) -> QueryBundle:
        if window is None and business_days:
            window = business_day_window(filters.start_date, filters.end_date, ZoneInfo(self.settings.timezone))
        rows = self._report_rows("workshop.sql", filters, window)
        records = [
            WorkshopRecord(
                **_task_fields(row),
                program_no=row.get("program_no"),
                groove_length=decimal_value(row.get("groove_length")),
                remark=row.get("remark"),
                production_date=(self._workshop_business_date(row["source_updated_at"]) if business_days
                                 else _date(row.get("production_date"))),
            )
            for row in rows
        ]
        latest_update = _latest_update(rows)
        self._observe_query_quality('workshop', filters, rows, records, latest_update)
        equipment = [
            EquipmentRecord(
                task_id=row.task_id, equipment_id=self.settings.report_machine_no,
                project_code=row.project_code, ship_no=row.ship_no, segment_name=row.segment_name,
                cut_length=row.cut_length, work_time=row.work_time, production_time=row.production_time,
                production_end_time=source.get("source_updated_at"), production_date=row.production_date,
                gas_consumption=None, electricity_consumption=None,
            )
            for row, source in zip(records, rows, strict=True)
        ] if include_equipment else []
        # Window queries retain raw readings for comprehensive report detail tooltips.
        if window is None or business_days:
            records = [measured_task(row) for row in records]
        return QueryBundle([], records, equipment, latest_update)

    def _demo_data(self, filters: ReportFilter) -> QueryBundle:
        project_names = ["A001", "A001", "A002", "B101"]
        summaries: list[SummaryBaseRecord] = []
        workshops: list[WorkshopRecord] = []
        equipment: list[EquipmentRecord] = []
        timezone = ZoneInfo(self.settings.timezone)
        stamp = filters.start_date
        latest_update = None
        while stamp <= filters.end_date:
            base_time = datetime.combine(stamp, time(8), tzinfo=timezone)
            for index in range(1, 29):
                project_name = project_names[(index - 1) % len(project_names)]
                equipment_id = f"Cutter{((index - 1) % 2) + 1:02d}"
                if equipment_id.casefold() != self.settings.report_machine_no.casefold():
                    continue
                if filters.project_code and filters.project_code != project_name:
                    continue
                if filters.ship_no and filters.ship_no != project_name:
                    continue
                task_id = f"{stamp:%Y%m%d}-{index:03d}"
                cut_length = Decimal("42") + Decimal(index) * Decimal("3.650")
                groove_length = Decimal("3.5") + Decimal(index % 7) * Decimal("1.650")
                work_time = Decimal(95 + index * 13)
                production_time = base_time + timedelta(minutes=index * 21)
                task = _TaskFields(
                    task_id=task_id, project_code=project_name, ship_no=project_name,
                    segment_name=f"P{((index - 1) % 8) + 1:02d}", cut_length=cut_length,
                    work_time=work_time, production_time=production_time,
                )
                program_no = f"OP-{index:03d}"
                summaries.append(SummaryBaseRecord(
                    **task, production_date=stamp, program_no=program_no, groove_length=groove_length,
                    source_updated_at=base_time + timedelta(hours=10),
                ))
                workshops.append(WorkshopRecord(
                    **task, production_date=stamp, program_no=program_no, groove_length=groove_length, remark="演示数据",
                ))
                equipment.append(
                    EquipmentRecord(
                        **task, production_date=stamp, equipment_id=equipment_id,
                        gas_consumption=Decimal("8.5") + Decimal(index) * Decimal("0.42"),
                        electricity_consumption=Decimal("14.2")
                        + Decimal(index) * Decimal("0.61"),
                        production_end_time=production_time + timedelta(seconds=float(work_time)),
                        remark="演示数据",
                    )
                )
            latest_update = base_time + timedelta(hours=10)
            stamp += timedelta(days=1)
        return QueryBundle(
            summary_records=summaries,
            workshop_records=workshops,
            equipment_records=equipment,
            data_updated_at=latest_update,
        )

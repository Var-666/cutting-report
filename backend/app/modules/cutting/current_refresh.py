from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from time import monotonic, time
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo
from pydantic import TypeAdapter

from app.config import Settings
from app.models.domain import EquipmentRecord, ReportFilter
from app.modules.energy.periods import EnergyPeriodService, restore_task_energy_records
from app.modules.cutting.service import QueryService
from app.modules.reports.analysis.llm import background_llm_work
from app.modules.cutting.range_reports import RangeReportService
from app.modules.reports.analysis.service import (
    ReportAnalysisService,
    equipment_analysis_source_version,
)
from app.workers.parallel_analysis import ParallelAnalysisTasks
from app.workers.bounded_executor import ExecutionQueueFull

if TYPE_CHECKING:
    from app.database.coordination import CoordinationRepository
    from app.modules.cutting.reports import CuttingReportProvider


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.workers.current_report_refresh_worker')


def _year_ago(value: date) -> date:
    try:
        return value.replace(year=value.year - 1)
    except ValueError:
        return value.replace(year=value.year - 1, day=28)


def _recent_twelve_month_start(end: date) -> date:
    absolute_month = end.year * 12 + end.month - 1 - 11
    return date(absolute_month // 12, absolute_month % 12 + 1, 1)


@dataclass
class CurrentReportRefreshWorker:
    settings: Settings
    query_service: QueryService
    range_service: RangeReportService
    energy_service: EnergyPeriodService
    analysis_service: ReportAnalysisService
    task_queue: CoordinationRepository | None = None
    report_provider: CuttingReportProvider | None = None

    def __post_init__(self) -> None:
        self.stop_event = threading.Event()
        self._analysis_lock = threading.Lock()
        self._analysis_wake = threading.Event()
        self._analysis_pending: deque[tuple[str, tuple]] = deque()
        self._analysis_tasks = ParallelAnalysisTasks() if self.task_queue is None else None
        self.analysis_thread = threading.Thread(
            target=self._analysis_loop, name="current-report-analysis-worker", daemon=True
        ) if self.task_queue is None else None
        self.thread = threading.Thread(
            target=self._run_loop, name="current-report-refresh-worker", daemon=True
        ) if self.task_queue is None else None

    @property
    def enabled(self) -> bool:
        return self.settings.effective_data_source_mode == "sqlserver"

    def start(self) -> None:
        if self.enabled and self.thread is not None and self.analysis_thread is not None:
            self.analysis_thread.start()
            self.thread.start()

    def stop(self) -> None:
        deadline = monotonic() + 5
        self.stop_event.set()
        if self._analysis_tasks is None:
            return
        self._analysis_tasks.stop(timeout=0)
        self._analysis_wake.set()
        with self._analysis_lock:
            self._analysis_pending.clear()
        for thread in (self.thread, self.analysis_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=max(0, deadline - monotonic()))
        self._analysis_tasks.stop(timeout=max(0, deadline - monotonic()))

    def _run_loop(self) -> None:
        interval = max(30, self.settings.report_background_refresh_seconds)
        timezone = ZoneInfo(self.settings.timezone)
        while not self.stop_event.is_set():
            started = monotonic()
            try:
                self.run_once(datetime.now(timezone).date())
            except Exception:
                logger.exception("current report background refresh failed")
            self.stop_event.wait(max(1, interval - (monotonic() - started)))

    @background_llm_work()
    def run_once(self, today: date, *, requested_at: float | None = None) -> None:
        latest = self.query_service.latest_production_date(today, force=True) or today
        for name, refresh in (
            ("workshop", self._refresh_workshop),
            ("equipment", self._refresh_equipment),
        ):
            if self.stop_event.is_set():
                break
            try:
                refresh(latest, requested_at=requested_at)
            except Exception:
                logger.exception("%s background refresh failed", name)

    def _refresh_workshop(self, selected: date, *, requested_at: float | None = None) -> None:
        if self.report_provider is not None and self.report_provider.snapshot_service is not None:
            self.report_provider.refresh_summary('workshop:source', {'report_date': selected}, requested_at=requested_at)
        else:
            self.query_service.fetch_workshop_data(ReportFilter(report_date=selected), force=True)
        self._schedule_analysis("workshop", (selected,))

    def _analyze_workshop(self, selected: date) -> None:
        def records_for(day):
            if self.report_provider is not None and self.report_provider.snapshot_service is not None:
                bundle, _ = self.report_provider.workshop_source(day, day, requested_at=time())
                return self.range_service.with_workshop_confirmations(bundle.workshop_records)
            return self.range_service.workshop_records(day, day)[1]
        records = records_for(selected)
        previous = selected - timedelta(days=1)
        year_ago = _year_ago(selected)
        previous_records = records_for(previous)
        year_ago_records = records_for(year_ago)
        self.analysis_service.analyze_workshop(
            selected.isoformat(),
            records,
            comparison_records=previous_records,
            comparison_date=previous.isoformat(),
            year_ago_records=year_ago_records,
            year_ago_date=year_ago.isoformat(),
            force=True,
            publish_latest=True,
        )

    def _refresh_equipment(self, selected: date, *, requested_at: float | None = None) -> None:
        if self.report_provider is not None and self.report_provider.snapshot_service is not None:
            query = {'report_date': selected}
            self.report_provider.refresh_summary('energy:tasks', query, requested_at=requested_at)
            task_report = self.report_provider.fetch_summary('energy:tasks', query).payload
            records = TypeAdapter(list[EquipmentRecord]).validate_python(task_report['records'])
            self._schedule_analysis('equipment', (selected, records, task_report))
            return
        equipment = self.query_service.fetch_equipment_data(
            ReportFilter(report_date=selected), force=True
        )
        task_report = self.energy_service.get_task_day(
            selected, equipment.records, force=True
        )
        try:
            self.energy_service.get_day(selected, force=True)
        except Exception:
            logger.exception("equipment daily energy snapshot refresh failed")
        self._schedule_analysis("equipment", (selected, equipment.records, task_report))

    def _analyze_equipment(self, selected: date, source_records: list, task_report: dict) -> None:
        records = restore_task_energy_records(source_records, task_report)
        previous = selected - timedelta(days=1)
        year_ago = _year_ago(selected)
        previous_records = self.query_service.fetch_equipment_data(
            ReportFilter(report_date=previous)
        ).records
        year_ago_records = self.query_service.fetch_equipment_data(
            ReportFilter(report_date=year_ago)
        ).records
        try:
            energy_summary_rows = self.energy_service.get_monthly_range(
                _recent_twelve_month_start(selected), selected
            )["rows"]
        except Exception:
            logger.exception("equipment monthly summary refresh failed")
            energy_summary_rows = []
        self.analysis_service.analyze_equipment(
            selected.isoformat(),
            records,
            energy_data_mode=task_report["summary"].get("energy_data_mode") or "unavailable",
            energy_units=task_report["units"],
            energy_notice=task_report.get("energy_notice") or "",
            energy_summary_rows=energy_summary_rows,
            comparison_records=self.energy_service.filter_task_records(previous_records),
            comparison_date=previous.isoformat(),
            year_ago_records=self.energy_service.filter_task_records(year_ago_records),
            year_ago_date=year_ago.isoformat(),
            source_data_version=equipment_analysis_source_version(task_report),
            force=True,
            publish_latest=True,
        )

    def _schedule_analysis(self, report_type: str, args: tuple) -> None:
        if not self.settings.llm_enabled:
            return
        if self.task_queue is not None:
            self.task_queue.enqueue(f"analysis_{report_type}", self.settings.device_id,
                                    {"date": args[0].isoformat(), "source_fingerprint": self.settings.source_fingerprint})
            return
        with self._analysis_lock:
            if self.stop_event.is_set():
                return
            self._analysis_pending.append((report_type, args))
        self._analysis_wake.set()

    @background_llm_work()
    def _analysis_loop(self) -> None:
        assert self._analysis_tasks is not None
        handlers = {"workshop": self._analyze_workshop, "equipment": self._analyze_equipment}
        while not self.stop_event.is_set():
            self._analysis_wake.wait(1)
            self._analysis_wake.clear()
            with self._analysis_lock:
                if not self._analysis_pending or self.stop_event.is_set():
                    continue
                report_type, args = self._analysis_pending.popleft()
                if self._analysis_pending:
                    self._analysis_wake.set()
            try:
                self._analysis_tasks.start(handlers[report_type], *args)
            except ExecutionQueueFull:
                logger.warning("periodic analysis capacity full; retaining pending %s task", report_type)
                with self._analysis_lock:
                    self._analysis_pending.appendleft((report_type, args))
                self.stop_event.wait(1)
                self._analysis_wake.set()

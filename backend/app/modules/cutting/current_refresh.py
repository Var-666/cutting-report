from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime
from time import monotonic, time
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo
from pydantic import TypeAdapter

from app.config import Settings
from app.models.domain import EquipmentRecord, ReportFilter
from app.modules.energy.periods import EnergyPeriodService
from app.modules.cutting.analysis import analysis_snapshots, equipment_inputs
from app.modules.cutting.service import QueryService
from app.modules.reports.periods import comparison_inputs, comparison_periods, recent_twelve_month_start
from app.modules.reports.analysis.llm import background_llm_work
from app.modules.cutting.range_reports import RangeReportService
from app.modules.reports.analysis.service import ReportAnalysisService
from app.workers.parallel_analysis import ParallelAnalysisTasks
from app.workers.bounded_executor import ExecutionQueueFull

if TYPE_CHECKING:
    from app.database.coordination import CoordinationRepository
    from app.modules.cutting.reports import CuttingReportProvider


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.workers.current_report_refresh_worker')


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
        if self.report_provider is not None and self.report_provider.snapshot_service is not None:
            result = self.report_provider.fetch_summary('workshop:latest-date', {'report_date': today},
                force=True, requested_at=requested_at if requested_at is not None else time())
            selected = result.payload['report_date']
            latest = date.fromisoformat(selected) if selected else today
        else:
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

    def analyze_workshop(self, selected: date) -> None:
        def records_for(day: date, end: date) -> list:
            if self.report_provider is not None and self.report_provider.snapshot_service is not None:
                bundle, _ = self.report_provider.workshop_source(day, end, requested_at=time())
                return self.range_service.with_workshop_confirmations(bundle.workshop_records)
            return self.range_service.workshop_records(day, end)[1]

        self.analysis_service.analyze_workshop(
            selected.isoformat(), records_for(selected, selected),
            **comparison_inputs(selected, selected, records_for), force=True, publish_latest=True,
        )

    def _equipment_tasks(
        self, selected: date, *, force: bool = False, requested_at: float | None = None,
    ) -> tuple[list[EquipmentRecord], dict]:
        if self.report_provider is not None and self.report_provider.snapshot_service is not None:
            query = {'report_date': selected}
            if force:
                self.report_provider.refresh_summary('energy:tasks', query, requested_at=requested_at)
            tasks = self.report_provider.fetch_summary('energy:tasks', query, requested_at=time()).payload
            return TypeAdapter(list[EquipmentRecord]).validate_python(tasks['records']), tasks

        equipment = self.query_service.fetch_equipment_data(ReportFilter(report_date=selected), force=force)
        tasks = self.energy_service.get_task_day(selected, equipment.records, force=force)
        if force:
            try:
                self.energy_service.get_day(selected, force=True)
            except Exception:
                logger.exception("equipment daily energy snapshot refresh failed")
        return equipment.records, tasks

    def _refresh_equipment(self, selected: date, *, requested_at: float | None = None) -> None:
        tasks = self._equipment_tasks(selected, force=True, requested_at=requested_at)
        self._schedule_analysis("equipment", (selected, *tasks))

    def analyze_current_equipment(self, selected: date) -> None:
        self.analyze_equipment(selected, *self._equipment_tasks(selected))

    def analyze_equipment(self, selected: date, source_records: list[EquipmentRecord], task_report: dict) -> None:
        snapshots = None
        provider = self.report_provider
        if provider is not None and provider.snapshot_service is not None:
            scopes = [('equipment:source', first, last) for first, last in comparison_periods(selected, selected)]
            snapshots = analysis_snapshots(provider, scopes, requested_at=time())
        inputs = equipment_inputs(self.query_service, self.energy_service, source_records, task_report, selected,
                                  snapshots=snapshots)
        try:
            start = recent_twelve_month_start(selected)
            if provider is not None and provider.snapshot_service is not None:
                energy_summary_rows = provider.fetch_summary('energy:monthly-range',
                    {'start': start, 'end': selected}, requested_at=time()).payload['rows']
            else:
                energy_summary_rows = self.energy_service.get_monthly_range(start, selected)["rows"]
        except Exception:
            logger.exception("equipment monthly summary refresh failed")
            energy_summary_rows = []
        self.analysis_service.analyze_equipment(
            selected.isoformat(), **inputs, energy_summary_rows=energy_summary_rows, force=True, publish_latest=True,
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
        handlers = {"workshop": self.analyze_workshop, "equipment": self.analyze_equipment}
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

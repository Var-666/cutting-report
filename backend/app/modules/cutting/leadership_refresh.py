from __future__ import annotations

import logging
import threading
from collections import deque
from datetime import date, datetime
from time import monotonic, time
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from app.config import Settings
from app.models.domain import SummaryBaseRecord
from app.modules.cutting.analysis.inputs import AnalysisOptions, analysis_snapshots, leadership_month
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.reports.periods import previous_month
from app.modules.cutting.analysis.service import ReportAnalysisService
from app.modules.reports.analysis.llm import background_llm_work
from app.workers.parallel_analysis import ParallelAnalysisTasks
from app.workers.bounded_executor import ExecutionQueueFull


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.workers.leadership_refresh_worker')


class LeadershipRefreshWorker:
    """Refresh SQL Server leadership snapshots without blocking HTTP requests."""

    def __init__(
        self,
        settings: Settings,
        service: LeadershipReportService,
        analysis_service: ReportAnalysisService | None = None,
        task_queue=None,
        report_provider=None,
    ) -> None:
        self.settings = settings
        self.service = service
        self.analysis_service = analysis_service
        self.task_queue = task_queue
        self.report_provider = report_provider
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self._lock = threading.Lock()
        self._requests: dict[date, bool] = {}
        self._running: set[date] = set()
        self._analysis_pending: deque[date] = deque()
        self._analysis_tasks = ParallelAnalysisTasks() if task_queue is None else None
        self._analysis_wake = threading.Event()
        self.analysis_thread = threading.Thread(target=self._analysis_loop, name="leadership-analysis-worker", daemon=True) if task_queue is None else None
        self._last_reconcile_date: date | None = None
        self._next_current_refresh = 0.0
        self.thread = threading.Thread(
            target=self._run_loop,
            name="leadership-refresh-worker",
            daemon=True,
        ) if task_queue is None else None

    @property
    def enabled(self) -> bool:
        return (
            self.service.snapshots is not None
            and self.settings.effective_data_source_mode == "sqlserver"
        )

    def start(self) -> None:
        if not self.enabled or self.thread is None or self.analysis_thread is None:
            return
        today = self._now().date()
        current_month = today.replace(day=1)
        self.schedule(
            current_month,
            bootstrap=self.service.needs_bootstrap(current_month),
        )
        # The startup bootstrap already covers the reconciliation window.
        self._last_reconcile_date = today
        self.analysis_thread.start()
        self.thread.start()

    def stop(self) -> None:
        deadline = monotonic() + 5
        self.stop_event.set()
        if self._analysis_tasks is None:
            return
        self._analysis_tasks.stop(timeout=0)
        self._analysis_wake.set()
        self.wake_event.set()
        with self._lock:
            self._analysis_pending.clear()
        for thread in (self.thread, self.analysis_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=max(0, deadline - monotonic()))
        self._analysis_tasks.stop(timeout=max(0, deadline - monotonic()))

    def schedule(self, report_month: date, *, bootstrap: bool = False) -> bool:
        if not self.enabled:
            return False
        month_start = report_month.replace(day=1)
        if self.task_queue is not None:
            return self.task_queue.request_refresh(self.settings.device_id, month_start.isoformat(), bootstrap=bootstrap, source_fingerprint=self.settings.source_fingerprint)
        with self._lock:
            already_scheduled = month_start in self._requests or month_start in self._running
            if month_start in self._running:
                return False
            self._requests[month_start] = (
                bootstrap or self._requests.get(month_start, False)
            )
        self.wake_event.set()
        return not already_scheduled

    def is_refreshing(self, report_month: date) -> bool:
        month_start = report_month.replace(day=1)
        if self.task_queue is not None:
            return self.task_queue.refresh_active(self.settings.device_id, month_start.isoformat(), source_fingerprint=self.settings.source_fingerprint)
        with self._lock:
            return month_start in self._requests or month_start in self._running

    def _run_loop(self) -> None:
        while not self.stop_event.is_set():
            self._schedule_periodic_work()
            request = self._claim()
            if request is None:
                self.wake_event.wait(1)
                self.wake_event.clear()
                continue
            report_month, bootstrap = request
            try:
                self.refresh(report_month, bootstrap)
            except Exception:
                logger.exception(
                    "leadership snapshot refresh failed",
                    extra={"report_month": report_month.isoformat()},
                )
            finally:
                with self._lock:
                    self._running.discard(report_month)

    @background_llm_work()
    def refresh(self, report_month: date, bootstrap: bool, *, requested_at: float | None = None) -> None:
        if self.report_provider is not None and self.report_provider.snapshot_service is not None:
            self.report_provider.refresh_summary('leadership', {'report_month': report_month}, requested_at=requested_at)
            count = len(self.service.fetch(report_month).monthly_records)
        else:
            count = self.service.refresh(report_month, bootstrap=bootstrap)
        logger.info(
            "leadership snapshots refreshed",
            extra={
                "report_month": report_month.isoformat(),
                "bootstrap": bootstrap,
                "snapshot_count": count,
            },
        )
        if (
            self.analysis_service is not None
            and self.settings.llm_enabled
            and report_month == self._now().date().replace(day=1)
        ):
            if self.task_queue is not None:
                self.task_queue.enqueue("analysis_leadership", self.settings.device_id, {"date": report_month.isoformat(), "source_fingerprint": self.settings.source_fingerprint})
                return
            with self._lock:
                self._analysis_pending.append(report_month)
            self._analysis_wake.set()

    @background_llm_work()
    def _analysis_loop(self) -> None:
        assert self._analysis_tasks is not None
        while not self.stop_event.is_set():
            self._analysis_wake.wait(1)
            self._analysis_wake.clear()
            with self._lock:
                if not self._analysis_pending or self.stop_event.is_set():
                    continue
                report_month = self._analysis_pending.popleft()
                if self._analysis_pending:
                    self._analysis_wake.set()
            try:
                self._analysis_tasks.start(self.analyze, report_month)
            except ExecutionQueueFull:
                logger.warning("periodic leadership analysis capacity full; retaining pending task")
                with self._lock:
                    self._analysis_pending.appendleft(report_month)
                self.stop_event.wait(1)
                self._analysis_wake.set()

    def analyze(self, report_month: date) -> None:
        assert self.analysis_service is not None
        if self.report_provider is not None and self.report_provider.snapshot_service is not None:
            month = leadership_month(report_month)
            details = ('leadership:source', month[1], month[2])
            views = analysis_snapshots(self.report_provider, [month, details], requested_at=time())
            records = TypeAdapter(list[SummaryBaseRecord]).validate_python(views[details]['records'])
            self.analysis_service.analyze_leadership(views[month], records=records, options=AnalysisOptions(force=True, publish_latest=True))
        else:
            self.analysis_service.analyze_leadership(self.service.fetch(report_month), options=AnalysisOptions(force=True, publish_latest=True))

    def _claim(self) -> tuple[date, bool] | None:
        with self._lock:
            if not self._requests:
                return None
            report_month = next(iter(self._requests))
            bootstrap = self._requests.pop(report_month)
            self._running.add(report_month)
            return report_month, bootstrap

    def _schedule_periodic_work(self) -> None:
        now = self._now()
        current_month = now.date().replace(day=1)
        now_tick = monotonic()
        if now_tick >= self._next_current_refresh:
            self.schedule(current_month)
            self._next_current_refresh = (
                now_tick + max(30, self.settings.report_background_refresh_seconds)
            )

        reconcile_hour = min(
            23, max(0, self.settings.leadership_report_reconcile_hour)
        )
        if now.hour >= reconcile_hour and self._last_reconcile_date != now.date():
            for offset in range(3):
                self.schedule(previous_month(current_month, offset))
            self._last_reconcile_date = now.date()

    def _now(self) -> datetime:
        return datetime.now(ZoneInfo(self.settings.timezone))

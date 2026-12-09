from __future__ import annotations

import logging
import threading
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from app.config import Settings
from app.core.operations_logging import event
from app.modules.energy.periods import EnergyPeriodService
from app.modules.reports.cache_policy import report_ttl, report_refresh_seconds


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.workers.energy_history_worker')


def _shift_month(month_start: date, offset: int) -> date:
    absolute = month_start.year * 12 + month_start.month - 1 + offset
    return date(absolute // 12, absolute % 12 + 1, 1)


class EnergyHistoryWorker:
    """Fill persisted daily energy snapshots outside user-facing requests."""

    def __init__(self, settings: Settings, service: EnergyPeriodService, *, managed: bool = False) -> None:
        self.settings = settings
        self.service = service
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.repository = service.repository
        self.source_key = service.history_source_key
        self._completion = {'pending': None, 'lock': threading.RLock()}
        self.thread = threading.Thread(
            target=self._run_loop,
            name="energy-history-worker",
            daemon=True,
        ) if not managed else None

    @property
    def _pending_finish(self) -> tuple | None:
        with self._completion['lock']:
            return self._completion['pending']

    @_pending_finish.setter
    def _pending_finish(self, value: tuple | None) -> None:
        with self._completion['lock']:
            self._completion['pending'] = value

    @property
    def enabled(self) -> bool:
        return (
            self.settings.effective_data_source_mode == "sqlserver"
            and self.settings.energy_api_enabled
        )

    def start(self) -> None:
        thread = self.thread
        if not self.enabled or thread is None:
            return
        self.prepare()
        thread.start()

    def prepare(self) -> None:
        self.recover()
        today = self.service.now().date()
        self.schedule_range(_shift_month(today.replace(day=1), -11), today)

    def recover(self) -> None:
        self.repository.recover_history_queue(self.source_key, self._now())

    def ready(self) -> bool:
        return self.enabled and self.repository.history_ready(self.source_key, self._now())

    def reuse_pending(self, previous: EnergyHistoryWorker) -> None:
        self._completion = previous._completion

    def stop(self) -> None:
        self.stop_event.set()
        self.wake_event.set()
        thread = self.thread
        if thread is None:
            return
        if thread.ident is not None:
            thread.join(timeout=5)
        if thread.is_alive():
            logger.warning("energy history worker still running after shutdown timeout")

    def schedule_range(self, start_date: date, end_date: date) -> bool:
        if not self.enabled or end_date < start_date:
            return False
        first = start_date.replace(day=1)
        last = min(end_date, self.service.now().date()).replace(day=1)
        months = []
        current = last
        while current >= first:
            months.append(current)
            current = _shift_month(current, -1)
        added = self.repository.enqueue_months(
            self.source_key, [month.isoformat() for month in months], self._now(),
        ) > 0
        if added:
            self.wake_event.set()
        return added

    def _now(self) -> str:
        return self.service.now().isoformat(timespec="seconds")

    def is_syncing_range(self, start_date: date, end_date: date) -> bool:
        return self.repository.history_range_active(
            self.source_key, start_date.replace(day=1).isoformat(),
            end_date.replace(day=1).isoformat(), self._now(),
        )

    def _claim(self) -> dict | None:
        return self.repository.claim_history_month(self.source_key, self._now())

    def _process(self, claim: dict) -> None:
        month = date.fromisoformat(claim["report_month"])
        error_code = None
        try:
            saved = self.service.sync_month(month)
            logger.info("energy history month synchronized",
                        extra={"report_month": month.isoformat(), "saved_days": saved})
            delay = report_ttl(self.settings, month, today=self.service.now().date())
            if month == self.service.now().date().replace(day=1):
                delay = report_refresh_seconds(self.settings)
        # Every failed claimed sync must be rescheduled, including unexpected service errors.
        except Exception as exc:  # noqa: BLE001
            repeated = claim["attempt_count"] >= 2
            event(logger, logging.ERROR if repeated else logging.WARNING, '能耗历史同步失败',
                  error_code='ENERGY_HISTORY_SYNC_FAILED', incident=repeated, exc_info=True,
                  line_id=self.settings.device_id, source_id=f'energy:{self.source_key}',
                  resource_id=month.isoformat(), stage='energy_sync')
            error_code = type(exc).__name__[:80]
            delay = min(30 * 2 ** min(max(claim["attempt_count"] - 1, 0), 7), 3600)
        now = self.service.now()
        # Queue deadlines stay in application-local time. Completion evidence must survive cross-role reads in UTC.
        completed_at = now.replace(tzinfo=ZoneInfo(self.settings.timezone))
        self._pending_finish = (
            claim, (now + timedelta(seconds=delay)).isoformat(timespec="seconds"),
            completed_at.isoformat(timespec="seconds"), error_code,
        )
        self.flush_pending_finish()

    def flush_pending_finish(self) -> None:
        with self._completion['lock']:
            if self._pending_finish is None:
                return
            claim, next_attempt, now, error_code = self._pending_finish
            if not self.repository.reschedule_history_month(claim, next_attempt, now, error_code):
                logger.warning("energy history claim no longer owned: %s", claim["report_month"])
            self._pending_finish = None

    def run_once(self) -> bool:
        self.flush_pending_finish()
        claim = self._claim()
        if claim is None:
            return False
        self._process(claim)
        return True

    def _run_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                if self.run_once():
                    continue
            except Exception:
                # Retry completion writes without repeating the external query.
                # A crash leaves the durable claim for startup recovery.
                logger.exception("energy history queue processing failed")
            self.wake_event.wait(1)
            self.wake_event.clear()

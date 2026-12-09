from __future__ import annotations

import logging
import threading
from datetime import datetime
from time import monotonic
from zoneinfo import ZoneInfo

from app.config import Settings
from app.modules.alarms.monitoring import AlarmMonitorService
from app.modules.reports.analysis.llm import background_llm_work


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.workers.alarm_worker')


class AlarmWorker:
    def __init__(self, settings: Settings, service: AlarmMonitorService, *, managed: bool = False) -> None:
        self.settings = settings
        self.service = service
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=self._run_loop, name="alarm-monitor-worker", daemon=True
        ) if not managed else None

    @property
    def enabled(self) -> bool:
        return (
            self.settings.alarm_monitor_enabled
            and self.settings.effective_data_source_mode == "sqlserver"
            and bool(self.settings.alarm_monitor_machine_nos)
        )

    def start(self) -> None:
        thread = self.thread
        if self.enabled and thread is not None:
            thread.start()

    def stop(self) -> None:
        thread = self.thread
        if thread is None or not thread.is_alive():
            return
        self.stop_event.set()
        thread.join(timeout=5)

    @background_llm_work()
    def _run_loop(self) -> None:
        timezone = ZoneInfo(self.settings.timezone)
        interval = max(30, self.settings.alarm_monitor_interval_seconds)
        while not self.stop_event.is_set():
            started = monotonic()
            try:
                self.service.run_once(datetime.now(timezone))
            except Exception:
                logger.exception("alarm synchronization failed")
            elapsed = monotonic() - started
            self.stop_event.wait(max(1, interval - elapsed))

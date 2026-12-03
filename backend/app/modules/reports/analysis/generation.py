from __future__ import annotations

from contextlib import contextmanager
import threading
from time import monotonic, time
from uuid import uuid4

from app.config import Settings
from app.core.process_lock import FileLock
from app.core.report_deadline import ReportOperationTimeout, ensure_time_remaining, remaining_seconds
from app.core.request_cancellation import SqlRequestCancelled, current_request_id, sql_request_cancellations
from app.modules.reports.analysis.execution import AnalysisUnavailableError, analysis_queue_remaining, analysis_stage
from app.modules.reports.analysis.llm import generation_priority, is_background_llm_work
from app.modules.reports.repository import MetadataRepository


class AnalysisGeneration:
    def __init__(self, settings: Settings, metadata: MetadataRepository | None) -> None:
        self.settings = settings
        self.metadata = metadata
        self._generation_guard = threading.Lock()
        self._generation_locks: dict[str, dict] = {}

    @contextmanager
    def _process_generation(self, cache_key: str, priority):
        if self.metadata is None:
            yield False
            return
        lock = FileLock(self.settings.data_dir / ".coordination" / f"analysis-{cache_key}.lock")
        priority_path = lock.path.with_suffix(".foreground.lock")
        foreground_lock = FileLock(priority_path) if not is_background_llm_work() else None

        class SharedPriority:
            def is_set(self):
                if priority.is_set():
                    return True
                probe = FileLock(priority_path)
                if probe.acquire(blocking=False):
                    probe.release()
                    return False
                return True

        deadline = monotonic() + analysis_queue_remaining(self.settings)
        waited = False
        try:
            if foreground_lock:
                foreground_lock.acquire(blocking=False)
            with analysis_stage("same_version_wait"):
                while not lock.acquire(blocking=False):
                    waited = True
                    if foreground_lock and foreground_lock.handle is None:
                        foreground_lock.acquire(blocking=False)
                    ensure_time_remaining()
                    if sql_request_cancellations.is_cancelled(current_request_id.get()):
                        raise SqlRequestCancelled("智能分析请求已取消")
                    if monotonic() >= deadline:
                        raise AnalysisUnavailableError("智能分析排队超时，请稍后重试。")
                    threading.Event().wait(0.05)
            previous = self.metadata.generation(cache_key) if waited else None
            if previous and previous["status"] == "failed":
                error_type = {"AnalysisUnavailableError": AnalysisUnavailableError,
                              "ReportOperationTimeout": ReportOperationTimeout}[previous["error_type"]]
                raise error_type(previous["error_message"])
            shared = bool(previous and previous["status"] == "completed")
            attempt = uuid4().hex
            if not shared:
                self.metadata.start_generation(cache_key, attempt, time())
            status, error_type, message = "completed", None, None
            try:
                with generation_priority(SharedPriority()):
                    yield shared
            except (AnalysisUnavailableError, ReportOperationTimeout) as exc:
                status, error_type, message = "failed", type(exc).__name__, str(exc)
                raise
            except BaseException:
                status = "interrupted"
                raise
            finally:
                if not shared:
                    self.metadata.finish_generation(cache_key, attempt, status, time(), error_type, message)
        finally:
            lock.release()
            if foreground_lock:
                foreground_lock.release()

    @contextmanager
    def run(self, cache_key: str):
        """Coalesce concurrent generation for one version inside this process."""
        with self._generation_guard:
            state = self._generation_locks.get(cache_key)
            if state is None:
                state = {"lock": threading.Lock(), "users": 0, "foreground_users": 0,
                         "priority": threading.Event(), "error": None}
                self._generation_locks[cache_key] = state
            was_inflight = state["users"] > 0
            state["users"] += 1
            foreground = not is_background_llm_work()
            if foreground:
                state["foreground_users"] += 1
                state["priority"].set()
            # Reserve the first producer while registering it, so a later forced
            # caller cannot overtake it and cause two generations of one version.
            acquired = state["lock"].acquire(blocking=False)
        deadline = monotonic() + analysis_queue_remaining(self.settings)
        try:
            with analysis_stage("same_version_wait"):
                while not acquired:
                    ensure_time_remaining()
                    if sql_request_cancellations.is_cancelled(current_request_id.get()):
                        raise SqlRequestCancelled("智能分析请求已取消")
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise AnalysisUnavailableError("智能分析排队超时，请稍后重试。")
                    report_remaining = remaining_seconds()
                    if report_remaining is not None:
                        remaining = min(remaining, max(0.001, report_remaining))
                    acquired = state["lock"].acquire(timeout=min(0.1, remaining))
            ensure_time_remaining()
            if sql_request_cancellations.is_cancelled(current_request_id.get()):
                raise SqlRequestCancelled("智能分析请求已取消")
            if was_inflight and state["error"] is not None:
                # Share this attempt's failure only with its current waiters.
                # Once they leave, a later explicit retry creates a fresh state.
                error_type, message = state["error"]
                raise error_type(message)
            with self._process_generation(cache_key, state["priority"]) as cross_process_wait:
                try:
                    yield was_inflight or cross_process_wait
                except (AnalysisUnavailableError, ReportOperationTimeout) as exc:
                    state["error"] = (type(exc), str(exc))
                    raise
        finally:
            if acquired:
                state["lock"].release()
            with self._generation_guard:
                if foreground:
                    state["foreground_users"] -= 1
                    if state["foreground_users"] == 0:
                        state["priority"].clear()
                state["users"] -= 1
                if state["users"] == 0:
                    self._generation_locks.pop(cache_key, None)

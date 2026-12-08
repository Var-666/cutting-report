"""Independent background process: PYTHONPATH=backend python -m app.worker."""
from __future__ import annotations

import argparse
from collections import deque
from datetime import date, datetime
import logging
import signal
from threading import Event, Lock
from time import monotonic, time
from zoneinfo import ZoneInfo

from app.config import Settings, consumer_identity
from app.core.sql_capacity import sql_identity
from app.database.coordination import periodic_analysis_task
from app.modules.welding.service import WeldingService
from app.modules.welding.pipeline import WeldingReportPipeline
from app.database.postgres import ExecutionLeaseLost, execution_scope
from psycopg import Error as PostgresError

from app.core.operations_logging import configured_logging, event, operation_context
from app.runtime.application import ApplicationRuntime, build_runtime
from app.runtime.database import database_context
from app.modules.reports.analysis.llm import background_llm_work, generation_priority
from app.services.worker_status import role_health
from app.modules.reports.provider import report_provider
from app.modules.welding.shift_readings import capture_shift_reading
from app.workers.bounded_executor import BoundedExecutor
from app.workers.report_worker import ReportWorker


logger = logging.getLogger(__name__)


class TaskSourceUnavailable(RuntimeError):
    pass


class WorkerProcess:
    LEASE_SECONDS = 30
    DEFERRED_SCAN_SECONDS = 5

    def __init__(self, configuration: Settings, runtime: ApplicationRuntime | None = None) -> None:
        self.settings = configuration
        self.instance_id = consumer_identity(configuration)
        self.lease_name = f'worker:{self.instance_id}'
        self.runtime = runtime or build_runtime(configuration, role="worker")
        self.repository = self.runtime.coordination
        self.owner = None
        self._closed = False
        self.operations_collector = None
        self.stop_event = Event()
        self.analysis = BoundedExecutor(configuration.consumer_analysis_concurrency, 0, "background-analysis")
        self.operations = BoundedExecutor(configuration.consumer_operation_concurrency, 0, "background-operation")
        self._lock = Lock()
        self._running = {}
        self._completed = deque()
        self.report_worker = None
        self._next_heartbeat = 0.0
        self._next_admission = 0.0
        self._next_recovery = 0.0
        self._initialized_lines = {}

    def scope(self):
        return execution_scope(self.runtime.database, self.lease_name, self.owner)

    def start(self) -> None:
        try:
            self.owner = self.repository.acquire(self.lease_name, ttl=self.LEASE_SECONDS)
            if self.owner is None:
                raise RuntimeError(f"已有有效 Consumer 实例租约：{self.instance_id}")
            with self.scope():
                self.repository.recover_tasks(self.owner)
                self._initialize_lines()
                self.report_worker = ReportWorker(
                    self.settings, self.runtime.metadata,
                    automation_service=self.runtime.automation_service,
                    pipelines=lambda: {key: value.pipeline for key, value in database_context(self.runtime).lines.items() if value.config.enabled and value.pipeline is not None},
                    execution_context=self.scope,
                    welding_pipeline=self._welding_pipeline,
                    welding_services=lambda: {
                        key: line.service for key, line in database_context(self.runtime).lines.items()
                        if line.config.enabled and isinstance(line.service, WeldingService)
                    },
                )
                self.report_worker.start()
            self._heartbeat()
            self._next_recovery = monotonic() + 5
        except BaseException:
            self.stop()
            raise

    def _welding_pipeline(self, line_id: str) -> WeldingReportPipeline:
        line = database_context(self.runtime).lines.get(line_id)
        if line is None or not line.config.enabled or line.welding_pipeline is None:
            raise TaskSourceUnavailable('焊接报告产线已停用或移除')
        return line.welding_pipeline

    def _heartbeat(self) -> None:
        status = self.report_worker.status() if self.report_worker else {"report_alive": False}
        with self._lock:
            running = list(self._running.values())
        stalled = [f"{task['kind']}:{task['device_id']}" for task, started in running
                   if time() - started >= self.settings.worker_stall_timeout_seconds]
        status["stalled_workers"] = [*status.get("stalled_workers", []), *stalled]
        status["background_queue"] = self.repository.task_counts()
        status["active_tasks"] = len(running)
        status['instance_id'] = self.instance_id
        status['lease_name'] = self.lease_name
        status['operation_capacity'] = self.settings.consumer_operation_concurrency
        status['analysis_capacity'] = self.settings.consumer_analysis_concurrency
        context = database_context(self.runtime)
        status["device_ids"] = list(context.lines)
        status["sql_resources"] = context.database_sources.capacity.status(context.database_sources.configs())
        try:
            status["configuration"] = self.runtime.configuration_diagnostics.observed(self.owner)
        except (OSError, ValueError, RuntimeError):
            status["configuration"] = {"error": "配置快照暂不可用"}
        if not self.repository.renew(self.lease_name, self.owner, ttl=self.LEASE_SECONDS, status=status):
            raise ExecutionLeaseLost("Worker 租约失效，停止提交新任务")
        self._next_heartbeat = monotonic() + 5

    def tick(self) -> None:
        if monotonic() >= self._next_heartbeat:
            self._heartbeat()
        with self.scope():
            completed = self._flush_completions()
            self._initialize_lines()
            if monotonic() >= self._next_recovery:
                self.repository.recover_tasks(self.owner)
                self.runtime.metadata.recover_interrupted_jobs()
                for line in database_context(self.runtime).lines.values():
                    if line.config.enabled and line.background is not None:
                        line.background.recover_background()
                self._next_recovery = monotonic() + 5
            if completed or monotonic() >= self._next_admission:
                self.repository.admit_deferred()
                self._next_admission = monotonic() + self.DEFERRED_SCAN_SECONDS
            for is_analysis, executor in ((False, self.operations), (True, self.analysis)):
                while executor.available() and not self.stop_event.is_set():
                    task = self.repository.claim_task(self.owner, analysis=is_analysis)
                    if task is None:
                        break
                    self._next_admission = 0.0  # Claiming releases pending-queue capacity.
                    with self._lock:
                        self._running[task["task_id"]] = (task, time())
                    try:
                        executor.submit(self._execute, task)
                    except Exception:
                        logger.exception("background executor admission failed: task=%s", task["task_id"])
                        with self._lock:
                            self._completed.append((task, "EXECUTOR_ADMISSION"))
                        break

    @background_llm_work()
    def _execute(self, task: dict) -> None:
        with operation_context(task_id=task['task_id'], line_id=task['device_id'],
                               resource_id=task['task_id'], related_kind='background'):
            error = None
            started = monotonic()
            snapshot = task['kind'] == 'report_snapshot_refresh'
            report_type = None
            stage = task['kind']
            try:
                if snapshot:
                    report_type = task['payload'].get('report_type')
                    stage = report_type or stage
                event(logger, logging.INFO, '后台任务开始', stage=stage)
                if snapshot:
                    query = task['payload'].get('query') or {}
                    logger.info('report snapshot refresh started: task=%s device=%s report_type=%s start=%s end=%s',
                                task['task_id'], task['device_id'], report_type,
                                query.get('start'), query.get('end'))
                if task["kind"].startswith("analysis_"):
                    priority = Event()
                    priority.set()
                    with generation_priority(priority):
                        self._handle(task)
                else:
                    self._handle(task)
            # Every claimed job failure must be recorded for its persisted retry policy.
            except Exception as exc:  # noqa: BLE001
                error = 'SOURCE_UNVERIFIED' if isinstance(exc, TaskSourceUnavailable) else type(exc).__name__
                event(logger, logging.ERROR, '后台任务执行失败', error_code='TASK_ATTEMPT_FAILED',
                      stage=stage, exc_info=True, duration_ms=(monotonic() - started) * 1000)
            finally:
                if snapshot:
                    logger.info('report snapshot refresh finished: task=%s device=%s report_type=%s outcome=%s elapsed_ms=%s',
                                task['task_id'], task['device_id'], report_type,
                                'failed' if error else 'completed', round((monotonic() - started) * 1000))
                if not error:
                    event(logger, logging.INFO, '后台任务完成', stage=stage, duration_ms=(monotonic() - started) * 1000)
                with self._lock:
                    self._completed.append((task, error))

    def _flush_completions(self) -> int:
        completed = 0
        while True:
            with self._lock:
                item = self._completed[0] if self._completed else None
            if item is None:
                return completed
            task, error = item
            self.repository.finish_task(task, self.owner, error)
            with self._lock:
                self._completed.popleft()
                self._running.pop(task["task_id"], None)
            completed += 1

    def _initialize_lines(self):
        context = database_context(self.runtime)
        active = {}
        for line_id, line in context.lines.items():
            if line.config.enabled and line.background is not None:
                if self._initialized_lines.get(line_id) is not line.background:
                    line.background.start_background()
                line.background.flush_background_results()
                active[line_id] = line.background
        self._initialized_lines = active

    def _handle(self, task: dict) -> None:
        with sql_identity(task["device_id"] or None):
            kind, payload = task["kind"], task["payload"]
            if kind == 'database_monitor':
                if time() - task['created_at'] < self.runtime.database_monitor.INTERVAL:
                    self.runtime.database_monitor.run_once(task['created_at'])
                return
            if kind == "retention":
                if self.runtime.retention_worker.enabled:
                    self.runtime.retention_service.cleanup_expired()
                self.repository.cleanup_completed()
                try:
                    self.runtime.operations.cleanup(datetime.now(ZoneInfo(self.settings.timezone)), self.settings.retention_cleanup_batch_size)
                except (PostgresError, OSError):
                    event(logger, logging.WARNING, '运维历史清理失败', error_code='OPERATIONS_RETENTION', exc_info=True)
                return
            if kind == "download_cleanup":
                database_context(self.runtime).file_downloads.cleanup_expired()
                return
            if kind == 'report_snapshot_refresh':
                context = database_context(self.runtime)
                try:
                    provider = report_provider(context, task['device_id'])
                except (KeyError, ValueError):
                    return
                # Queued work from an old connection must not populate the new source's snapshots.
                if not payload.get('source_fingerprint') or payload['source_fingerprint'] != provider.source_identity():
                    raise TaskSourceUnavailable('快照任务来源缺失或已变化，必须重新入队')
                provider.refresh_summary(payload['report_type'], payload['query'], requested_at=task['created_at'])
                return
            line = database_context(self.runtime).lines.get(task["device_id"])
            if line is None or not line.config.enabled:
                return  # Retired instance: keep historical work, never redirect it to another line.
            fingerprint = payload.get("source_fingerprint")
            if not fingerprint or fingerprint != line.settings.source_fingerprint:
                raise TaskSourceUnavailable('任务来源缺失或已变化，必须核对后重新入队')
            periodic = periodic_analysis_task(kind, payload) or (
                kind in {'current_refresh', 'leadership_refresh'}
                and task['dedup_key'].startswith(f'{kind}:{task["device_id"]}:'))
            if periodic and time() - task['created_at'] >= max(30, line.settings.report_background_refresh_seconds):
                logger.info('expired periodic task skipped: task=%s kind=%s device=%s',
                            task['task_id'], kind, task['device_id'])
                return
            if kind == 'analysis_welding' and isinstance(line.service, WeldingService):
                line.service.refresh_analysis(date.fromisoformat(payload['date']))
                return
            if kind == 'welding_shift_counter' and isinstance(line.service, WeldingService):
                if payload['scope'] != line.service.source_identity():
                    raise TaskSourceUnavailable('焊接换班读数来源已变化')
                capture_shift_reading(line.service, datetime.fromisoformat(payload['at']), closing=payload['closing'])
                return
            if line.background is None:
                raise ValueError("产线不支持此后台任务")
            line.background.handle_background(kind, {**payload, 'requested_at': task['created_at']})

    def run(self) -> None:
        try:
            self.start()
            while not self.stop_event.is_set():
                try:
                    self.tick()
                except ExecutionLeaseLost:
                    event(logging.getLogger('app.leases'), logging.ERROR, 'Consumer 执行租约失效', error_code='EXECUTION_LEASE_LOST',
                          resource_id=self.instance_id, incident=True, exc_info=True)
                    break
                except Exception:
                    logger.exception("Worker consumer cycle failed")
                self.stop_event.wait(1)
        finally:
            self.stop()

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.stop_event.set()
        deadline = monotonic() + 5
        if self.report_worker:
            self.report_worker.stop()
        operations_stopped = self.operations.stop(max(0, deadline - monotonic()))
        analysis_stopped = self.analysis.stop(max(0, deadline - monotonic()))
        try:
            self.runtime.database_runtime.close()
            report_stopped = not self.report_worker or not any(thread.is_alive() for thread in self.report_worker._threads())
            if self.owner and operations_stopped and analysis_stopped and report_stopped:
                try:
                    with self.scope():
                        self._flush_completions()
                    self.repository.release(self.lease_name, self.owner)
                except ExecutionLeaseLost:
                    pass
        finally:
            if self.operations_collector:
                self.operations_collector.stop()
            self.runtime.database.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--health", action="store_true")
    parser.add_argument("--instance-id", help="Consumer instance ID for a supervised process")
    args = parser.parse_args()
    settings = Settings(consumer_instance_id=args.instance_id) if args.instance_id is not None else Settings()
    if args.health:
        return role_health(settings, f'worker:{consumer_identity(settings)}')
    with configured_logging(settings.logs_dir, 'worker', consumer_identity(settings), settings.operations_log_retention_days) as logs:
        process = WorkerProcess(settings)
        process.operations_collector = process.runtime.operations.collect(logs)
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, lambda *_: process.stop_event.set())
        with process.operations_collector:
            process.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

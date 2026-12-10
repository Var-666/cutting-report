"""Own the shared resources and supervise all three logical Worker duties."""
from __future__ import annotations

import logging
from threading import Event, Thread
from time import monotonic

from psycopg import Error as PostgresError

from app.automation_worker import AutomationProcess
from app.core.operations_logging import configured_logging, event, operation_context
from app.database.coordination import CONSUMER_INSTANCE, CONSUMER_LEASE
from app.deployment_configuration import DeploymentConfiguration
from app.runtime.application import build_runtime
from app.scheduler import SchedulerProcess
from app.worker import WorkerProcess

logger = logging.getLogger(__name__)
Component = SchedulerProcess | WorkerProcess | AutomationProcess


class BackgroundWorker:
    def __init__(self, deployment: DeploymentConfiguration, stop: Event) -> None:
        self.runtime = build_runtime(deployment, role='worker')
        self.stop = stop
        self.scheduler = SchedulerProcess(deployment, self.runtime)
        self.consumer = WorkerProcess(deployment, self.runtime)
        self.automation = AutomationProcess(deployment, self.runtime)
        self.components: tuple[tuple[str, Component], ...] = (
            ('scheduler', self.scheduler), (CONSUMER_LEASE, self.consumer), ('automation', self.automation),
        )

    @staticmethod
    def _serve(role: str, component: Component) -> None:
        with operation_context(role=role if role != CONSUMER_LEASE else 'worker'):
            try:
                if not component.stop_event.is_set():
                    component.run()
                else:
                    component.stop()
            except Exception:
                logger.exception('后台职责退出：%s', role)

    def _failed(self, threads: dict[str, Thread]) -> bool:
        report = self.consumer.report_worker
        children = (*self.automation.threads, *((report.thread,) if report else ()))
        return (any(c.stop_event.is_set() or not threads[role].is_alive() for role, c in self.components)
                or any(t.ident is not None and not t.is_alive() for t in children))

    def _drain(self, threads: dict[str, Thread]) -> None:
        self.consumer.request_stop()
        self.scheduler.stop_event.set()
        self.automation.stop_event.set()
        self.runtime.configuration_runtime.stop_polling()
        for role, component in self.components:
            if role not in threads:
                with operation_context(role=role if role != CONSUMER_LEASE else 'worker'):
                    try:
                        component.stop()
                    except (PostgresError, OSError, RuntimeError):
                        event(logger, logging.ERROR, '未启动职责的租约释放失败', error_code='BACKGROUND_DRAIN_RELEASE',
                              resource_id=role, incident=True, exc_info=True)

        # The supervisor still owns the hard deadline. Keep live operations fenced while they drain.
        next_renewal = 0.0
        while live := tuple(thread for thread in threads.values() if thread.is_alive()):
            if monotonic() >= next_renewal:
                next_renewal = monotonic() + 5
                for role, component in self.components:
                    if component.owner is None or role not in threads or not threads[role].is_alive():
                        continue
                    try:
                        self.runtime.coordination.renew(role, component.owner, ttl=component.LEASE_SECONDS,
                                                        status={'draining': True})
                    except (PostgresError, OSError):
                        event(logger, logging.WARNING, '后台职责停机续约失败', error_code='BACKGROUND_DRAIN_RENEW',
                              resource_id=role, exc_info=True)
            live[0].join(0.2)

    def run(self) -> int:
        threads: dict[str, Thread] = {}
        collector = None
        settings = self.runtime.configuration_runtime.inspect()[0].services.settings
        try:
            with configured_logging(settings.logs_dir, 'worker', CONSUMER_INSTANCE, settings.operations_log_retention_days) as logs:
                collector = self.runtime.operations.collect(logs)
                with collector:
                    try:
                        # Reserve all legacy fences before any role may enqueue or claim work.
                        for role, component in self.components:
                            if self.stop.is_set():
                                return 0
                            with operation_context(role=role if role != CONSUMER_LEASE else 'worker'):
                                component.acquire()
                        for role, component in self.components:
                            if self.stop.is_set():
                                return 0
                            thread = Thread(target=self._serve, args=(role, component), name=role, daemon=True)
                            thread.start()
                            threads[role] = thread
                        while not self.stop.wait(0.2):
                            if self._failed(threads):
                                event(logger, logging.ERROR, '后台职责停止，退出 Worker',
                                      error_code='BACKGROUND_WORKER_EXIT', incident=True)
                                return 1
                        return 0
                    except (PostgresError, OSError, RuntimeError, ValueError):
                        event(logger, logging.ERROR, '后台 Worker 启动失败', error_code='BACKGROUND_START_FAILED',
                              incident=True, exc_info=True)
                        return 1
                    finally:
                        self._drain(threads)
        finally:
            if collector is not None and collector.thread.ident is not None:
                collector.thread.join()
            self.runtime.close()

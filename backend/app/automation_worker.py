"""Automation plans, reconciliation and SMTP delivery component."""
from __future__ import annotations
import argparse
from datetime import datetime
import logging
import threading
from time import monotonic
from zoneinfo import ZoneInfo

from app.runtime.configuration_operations import process_deployment
from app.deployment_configuration import DeploymentConfiguration
from app.database.postgres import execution_scope, ExecutionLeaseLost
from app.core.operations_logging import event, operation_context
from app.runtime.application import ApplicationRuntime, build_runtime
from app.services.worker_status import role_health

logger = logging.getLogger(__name__)


class AutomationProcess:
    LEASE_SECONDS = 30

    def __init__(self, configuration, runtime: ApplicationRuntime | None = None):
        self._owns_runtime = runtime is None
        self.runtime = runtime or build_runtime(configuration, role='automation')
        self.settings = self.runtime.configuration_runtime.inspect()[0].services.settings
        self.repository = self.runtime.coordination
        self.automation_service = self.runtime.automation_service
        self.automation_runtime = self.runtime.automation_runtime
        self.owner = None
        self.stop_event = threading.Event()
        self._closed = False
        self._status_lock = threading.Lock()
        self._progress = {}
        self.threads = [threading.Thread(target=self._owned, args=(handler,), name=name, daemon=True)
                        for name,handler in [('automation-worker',self._automation_loop),('email-worker',self._email_loop)]]

    def scope(self):
        owner = self.owner
        if owner is None:
            raise ExecutionLeaseLost('Automation 未持有执行租约')
        return execution_scope(self.runtime.database, 'automation', owner)

    def _owned(self, handler):
        try:
            with operation_context(role='automation'), self.scope():
                handler()
        except ExecutionLeaseLost:
            self.stop_event.set()

    def _checkpoint(self, name, stage):
        with self._status_lock: self._progress[name] = (stage, monotonic())

    def status(self):
        with self._status_lock: progress = dict(self._progress)
        details = {}
        for name,thread in zip(('automation','email'),self.threads):
            stage,stamp = progress.get(name,('starting',monotonic()))
            age = monotonic()-stamp
            details[name] = {'stage':stage,'progress_age_seconds':round(age,1),
                'stalled':thread.is_alive() and age >= self.settings.worker_stall_timeout_seconds}
        return {'automation_alive':self.threads[0].is_alive(),'email_alive':self.threads[1].is_alive(),
                'progress':details,'stalled_workers':[k for k,v in details.items() if v['stalled']]}

    def acquire(self) -> None:
        self.owner = self.repository.acquire('automation', ttl=self.LEASE_SECONDS)
        if self.owner is None:
            raise RuntimeError('已有有效 Automation 租约')

    def start(self):
        if self.owner is None:
            self.acquire()
        try:
            with self.scope(): self.runtime.automation.deliveries.recover_interrupted_deliveries()
            for thread in self.threads: thread.start()
            self._heartbeat()
        except BaseException:
            self.stop()
            raise

    def _heartbeat(self):
        owner = self.owner
        if owner is None:
            raise ExecutionLeaseLost('Automation 未持有执行租约')
        status = {**self.status(), 'draining': self.stop_event.is_set()}
        try:
            status['configuration'] = self.runtime.configuration_diagnostics.observed(owner)
        except (OSError, ValueError, RuntimeError):
            status['configuration'] = {'error': '配置快照暂不可用'}
        if not self.repository.renew('automation',owner,ttl=self.LEASE_SECONDS,status=status):
            raise ExecutionLeaseLost('Automation 租约失效')

    def run(self):
        try:
            self.start()
            while not self.stop_event.wait(5):
                try: self._heartbeat()
                except ExecutionLeaseLost:
                    event(logging.getLogger('app.leases'), logging.ERROR, 'automation 执行租约失效',
                          error_code='EXECUTION_LEASE_LOST', incident=True)
                    break
                except Exception: logger.exception('Automation heartbeat failed')
        finally: self.stop()

    def stop(self):
        if self._closed: return
        self._closed = True
        self.stop_event.set()
        deadline = monotonic() + 5
        for thread in self.threads:
            if thread.ident is not None:
                thread.join(max(0, deadline - monotonic()) if self._owns_runtime else None)
        try:
            if self.owner and not any(t.is_alive() for t in self.threads): self.repository.release('automation',self.owner)
        finally:
            if self._owns_runtime:
                self.runtime.close(after=tuple(self.threads))

    def _automation_loop(self) -> None:
        timezone = ZoneInfo(self.settings.timezone)
        next_scan = 0.0
        seen_revision = -1
        while not self.stop_event.is_set():
            try:
                self._checkpoint("automation", "configuration")
                with self.runtime.configuration_runtime.operation():
                    runtime_settings, revision = self.automation_runtime.snapshot()
                    if revision != seen_revision:
                        next_scan = 0.0
                        seen_revision = revision
                    now = datetime.now(timezone)
                    if monotonic() >= next_scan:
                        try:
                            self._checkpoint("automation", "recovering")
                            self.automation_service.reconcile_runs(now)
                        except ExecutionLeaseLost:
                            raise
                        except Exception:
                            logger.exception("automation recovery scan failed")
                        try:
                            self._checkpoint("automation", "scheduling")
                            self.automation_service.process_due_schedules(now)
                        except ExecutionLeaseLost:
                            raise
                        except Exception:
                            logger.exception("automation schedule scan failed")
                        next_scan = monotonic() + runtime_settings.automation_scan_seconds
            except ExecutionLeaseLost:
                raise
            except Exception:
                logger.exception("automation scheduler processing failed")
            finally:
                self._checkpoint("automation", "idle")
            self.stop_event.wait(self.settings.worker_poll_seconds)

    def _email_loop(self) -> None:
        timezone = ZoneInfo(self.settings.timezone)
        reconcile = False
        while not self.stop_event.is_set():
            try:
                if reconcile:
                    # This thread is the only SMTP consumer under the lease.
                    self._checkpoint("email", "recovering")
                    self.runtime.automation.deliveries.recover_interrupted_deliveries()
                    reconcile = False
                self._checkpoint("email", "delivery")
                with self.runtime.configuration_runtime.operation():
                    if self.automation_service.delivery.process_next_email(datetime.now(timezone)):
                        continue
            except ExecutionLeaseLost:
                raise
            except Exception:
                reconcile = True
                logger.exception("email queue processing failed")
            finally:
                self._checkpoint("email", "idle")
            self.stop_event.wait(self.settings.worker_poll_seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description='检查 Automation 逻辑职责的租约及工作状态')
    parser.add_argument('--health', action='store_true', required=True)
    parser.parse_args()
    return role_health(process_deployment(), 'automation')


if __name__ == '__main__':
    raise SystemExit(main())

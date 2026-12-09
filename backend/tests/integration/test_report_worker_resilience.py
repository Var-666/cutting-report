from tests.web_fixtures import embedded_app, request_for
from tests.automation_process_helpers import automation_process
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
import json

import anyio
import pytest
from psycopg import OperationalError

from app.config import Settings
from app.workers.report_worker import ReportWorker


settings = Settings()


def test_queue_observation_distinguishes_database_outages_from_programming_errors():
    def observe():
        raise error

    error = OperationalError("database unavailable")
    worker = ReportWorker(settings, SimpleNamespace(queue_observation=observe))
    worker._observe_queue()
    assert worker.status()["queue"]["available"] is False

    error = TypeError("unexpected queue observation shape")
    worker = ReportWorker(settings, SimpleNamespace(queue_observation=observe))
    with pytest.raises(TypeError, match="unexpected queue observation shape"):
        worker._observe_queue()


def test_claim_and_failure_record_errors_do_not_kill_report_worker():
    finished = Event()
    calls = []
    writes, generated = [], []

    class Metadata:
        def queue_observation(self):
            return {"queued_count": 0, "oldest_queued_at": None, "running_count": 0}

        def recover_interrupted_jobs(self):
            pass

        def claim_next_job(self, now):
            calls.append(now)
            if len(calls) == 1:
                raise RuntimeError("temporary database failure")
            if len(calls) <= 3:
                return {"report_id": str(len(calls)), "device_id":"Cutter01"}
            return None

        def update_status(self, *args, **kwargs):
            writes.append(args)
            if len(writes) == 1:
                raise OperationalError("temporary failure status write outage")

    class Pipeline:
        def run(self, job, *, cancellation_check=None):
            generated.append(job['report_id'])
            if job["report_id"] == "2":
                raise RuntimeError("bad report")
            finished.set()

    worker = ReportWorker(replace(settings, worker_poll_seconds=0.01), Metadata(), Pipeline())
    try:
        worker.start()
        assert finished.wait(2), "one broken report must not stop later reports"
        assert [args[0] for args in writes] == ['2', '2']
        assert generated.count('2') == 1, 'retry the status write, never repeat external report generation'
        assert worker.thread.is_alive()
    finally:
        worker.stop()


def test_slow_report_cannot_starve_email_and_callback_cannot_fail_completed_report():
    generating, release, emailed, completed = (Event() for _ in range(4))
    failed = []

    class Metadata:
        claimed = False

        def queue_observation(self):
            return {"queued_count": 0, "oldest_queued_at": None, "running_count": 0}

        def recover_interrupted_jobs(self):
            pass

        def claim_next_job(self, now):
            if self.claimed:
                return None
            self.claimed = True
            return {"report_id": "rpt_slow", "device_id":"Cutter01"}

        def update_status(self, *args, **kwargs):
            failed.append(args)

    class Pipeline:
        def run(self, job, *, cancellation_check=None):
            generating.set()
            assert release.wait(3)

    class Automation:
        def reconcile_runs(self, now):
            pass

        def process_due_schedules(self, now):
            pass

        def process_next_email(self, now):
            if generating.is_set():
                emailed.set()
            return False

        def report_completed(self, report_id, now):
            completed.set()
            raise RuntimeError("outbox unavailable")

        def report_failed(self, *args):
            failed.append(args)

    worker = ReportWorker(replace(settings, worker_poll_seconds=0.01), Metadata(), Pipeline(), Automation())
    independent = automation_process(replace(settings, worker_poll_seconds=0.01),Automation())
    try:
        worker.start()
        independent.start()
        assert generating.wait(1)
        assert emailed.wait(1), "email must proceed while report generation is blocked"
        release.set()
        assert completed.wait(1)
    finally:
        release.set()
        worker.stop()
        independent.stop()
    assert not failed, "a delivery callback failure must not corrupt a completed report"


@pytest.mark.parametrize("stopped", ["report_alive", "automation_alive", "email_alive"])
def test_health_is_degraded_when_background_thread_stopped(stopped):
    from app.main import health

    app = embedded_app(settings)
    app.state.runtime.worker_status_reader = SimpleNamespace(
        status=lambda: {key: key != stopped for key in ("report_alive", "automation_alive", "email_alive")})
    request = request_for(app, request_id="test-health")
    response = anyio.run(health, request)
    assert response["success"] is True
    assert response["data"]["status"] == "ok"
    assert response["data"]["background_ready"] is False
    assert response["data"]["workers"][stopped] is False


class IdleMetadata:
    def queue_observation(self):
        return {"queued_count": 0, "oldest_queued_at": None, "running_count": 0}

    def recover_interrupted_jobs(self):
        pass

    def claim_next_job(self, now):
        return None


@pytest.mark.parametrize("phase", ["recovery", "schedule"])
def test_slow_scheduler_preparation_cannot_starve_email(phase):
    blocked, release, emailed = (Event() for _ in range(3))

    class Automation:
        def _prepare(self):
            blocked.set()
            release.wait(3)

        def reconcile_runs(self, now):
            if phase == "recovery":
                self._prepare()

        def process_due_schedules(self, now):
            if phase == "schedule":
                self._prepare()

        def process_next_email(self, now):
            if blocked.is_set():
                emailed.set()
            return False

    worker = automation_process(replace(settings, worker_poll_seconds=0.01), Automation())
    try:
        worker.start()
        assert blocked.wait(1)
        assert emailed.wait(1), "persisted email must proceed during slow source preparation"
        assert worker.status()["email_alive"] is True
    finally:
        release.set()
        worker.stop()
    assert all(not thread.is_alive() for thread in worker.threads)


def test_slow_smtp_cannot_starve_next_schedule_scan():
    sending, release, scanned_again = (Event() for _ in range(3))

    class Automation:
        def reconcile_runs(self, now):
            pass

        def process_due_schedules(self, now):
            if sending.is_set():
                scanned_again.set()

        def process_next_email(self, now):
            sending.set()
            release.wait(3)
            return False

    worker = automation_process(replace(settings, worker_poll_seconds=0.01, automation_scan_seconds=0.01), Automation())
    try:
        worker.start()
        assert sending.wait(1)
        assert scanned_again.wait(1), "a blocked SMTP exchange must not delay schedule scans"
    finally:
        release.set()
        worker.stop()


def test_email_consumer_recovers_after_one_claim_error():
    recovered = Event()
    calls = []
    reconciliations = []

    class Automation:
        def reconcile_runs(self, now):
            pass

        def process_due_schedules(self, now):
            pass

        def process_next_email(self, now):
            calls.append(now)
            if len(calls) == 1:
                raise RuntimeError("temporary outbox fault")
            assert len(reconciliations) == 2
            recovered.set()
            return False

    worker = automation_process(replace(settings, worker_poll_seconds=0.01), Automation())
    worker.runtime.automation.deliveries.recover_interrupted_deliveries = lambda: reconciliations.append(True)
    try:
        worker.start()
        assert recovered.wait(1), "one outbox fault must not permanently stop delivery"
        assert worker.threads[1].is_alive()
    finally:
        worker.stop()


def test_partial_thread_start_failure_stops_already_started_workers(monkeypatch):
    automation = SimpleNamespace(reconcile_runs=lambda now: None,
                                 process_due_schedules=lambda now: None,
                                 process_next_email=lambda now: pytest.fail("mail consumer did not start"))
    worker = automation_process(replace(settings, worker_poll_seconds=0.01), automation)

    def fail_start():
        raise RuntimeError("cannot start mail consumer")

    monkeypatch.setattr(worker.threads[1], "start", fail_start)
    with pytest.raises(RuntimeError, match="cannot start mail consumer"):
        worker.start()
    assert worker.stop_event.is_set()
    assert all(not thread.is_alive() for thread in worker.threads)
    worker.stop()  # An unstarted thread must not make cleanup raise.

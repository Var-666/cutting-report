from tests.web_fixtures import embedded_app, request_for
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import anyio
from psycopg import OperationalError
import pytest

from app.config import Settings
from app.modules.reports.repository import MetadataRepository
from app.main import health
from app.workers.report_worker import ReportWorker


settings = Settings()


class IdleMetadata:
    def queue_observation(self):
        return {"queued_count": 0, "oldest_queued_at": None, "running_count": 0}

    def recover_interrupted_jobs(self):
        pass

    def claim_next_job(self, now):
        return None


def health_request(worker):
    app = embedded_app(settings)
    app.state.runtime.worker_status_reader = worker
    return request_for(app, request_id="health-test")


@pytest.mark.parametrize("blocked_worker", ["report", "automation", "email"])
def test_live_but_blocked_consumer_degrades_health_and_recovers(monkeypatch, blocked_worker):
    stamp = [100.0]
    monkeypatch.setattr("app.workers.report_worker.monotonic", lambda: stamp[0])
    monkeypatch.setattr("app.automation_worker.monotonic", lambda: stamp[0])
    from tests.sql_capacity_fixtures import wait_until
    entered, release = Event(), Event()

    def block():
        entered.set()
        release.wait(3)

    class Metadata(IdleMetadata):
        claimed = False

        def claim_next_job(self, now):
            if blocked_worker == "report" and not self.claimed:
                self.claimed = True
                return {"report_id": "blocked", "device_id": "Cutter01"}
            return None

    class Pipeline:
        def run(self, job, *, cancellation_check=None):
            block()

    class Automation:
        def reconcile_runs(self, now):
            if blocked_worker == "automation":
                block()

        def process_due_schedules(self, now):
            pass

        def process_next_email(self, now):
            if blocked_worker == "email":
                block()
            return False

        def report_completed(self, *args):
            pass

    worker = ReportWorker(replace(settings, worker_poll_seconds=0.01,
                                  worker_stall_timeout_seconds=60), Metadata(), Pipeline(), Automation())
    if blocked_worker != 'report':
        from tests.automation_process_helpers import automation_process
        worker = automation_process(replace(settings, worker_poll_seconds=0.01,worker_stall_timeout_seconds=60),Automation())
    try:
        worker.start()
        assert entered.wait(1)
        stamp[0] += 61
        status = worker.status()
        assert status[f"{blocked_worker}_alive"] is True
        assert blocked_worker in status["stalled_workers"]
        health_result = anyio.run(health, health_request(worker))
        assert health_result["success"] is True
        assert health_result["data"]["background_ready"] is False
        assert blocked_worker in health_result["data"]["workers"]["stalled_workers"]
        release.set()
        wait_until(lambda: blocked_worker not in worker.status()['stalled_workers'])
        assert blocked_worker not in worker.status()["stalled_workers"]
    finally:
        release.set()
        worker.stop()


def test_queue_observation_counts_only_nonterminal_jobs(state_database, tmp_path):
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    for index in range(4):
        metadata.create_job(report_id=f"r{index}", report_date="2026-09-30",
                            project_code=None, ship_no=None, request_id=f"req{index}",
                            created_at=f"2026-09-{26 + index}T09:00:00+08:00")
    metadata.update_status("r0", "completed", "done")
    metadata.update_status("r1", "querying", "querying")
    assert metadata.queue_observation() == {
        "queued_count": 2, "running_count": 1,
        "oldest_queued_at": "2026-09-28T09:00:00+08:00",
    }


def test_health_uses_cached_queue_observation_and_db_failure_is_visible():
    class Metadata(IdleMetadata):
        calls = 0

        def queue_observation(self):
            self.calls += 1
            raise OperationalError("temporary database failure")

    metadata = Metadata()
    worker = ReportWorker(settings, metadata, SimpleNamespace())
    worker._observe_queue()
    assert worker.status()["queue"]["available"] is False
    worker.status()
    assert metadata.calls == 1, "health reads must not issue blocking database calls"
    worker._observe_queue()
    assert metadata.calls == 1, "database failure observations need a bounded scan interval"


def test_programming_errors_in_queue_observation_are_not_treated_as_database_outages():
    def observe():
        raise TypeError("unexpected queue observation shape")

    worker = ReportWorker(settings, SimpleNamespace(queue_observation=observe))
    with pytest.raises(TypeError, match="unexpected queue observation shape"):
        worker._observe_queue()


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf"), 86401])
def test_stall_timeout_rejects_invalid_monitoring_limits(value):
    with pytest.raises(ValueError, match="REPORT_WORKER_STALL_TIMEOUT_SECONDS"):
        replace(settings, worker_stall_timeout_seconds=value)

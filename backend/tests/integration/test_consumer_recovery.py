from contextlib import closing

import pytest

from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.database.postgres import ExecutionLeaseLost
from app.runtime.application import build_runtime
from app.worker import WorkerProcess
from tests.site import Site


def test_lost_consumer_cannot_commit_after_another_consumer_recovers_task(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    old = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert old and queue.acquire(CONSUMER_LEASE, ttl=30) is None
    queue.request_refresh("Cutter01", "2026-09", source_fingerprint="source-a")
    interrupted = queue.claim_task(old, analysis=False)
    queue.release(CONSUMER_LEASE, old)

    current = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert current
    queue.recover_tasks(current)
    queue.admit_deferred()
    retry = queue.claim_task(current, analysis=False)
    assert retry["task_id"] == interrupted["task_id"]
    with pytest.raises(ExecutionLeaseLost):
        queue.finish_task(interrupted, old)
    assert queue.finish_task(interrupted, current) is None
    assert queue.task_counts() == {"running": 1}
    queue.finish_task(retry, current)
    assert queue.task_counts() == {"completed": 1}


def test_changed_source_needs_its_own_refresh_but_same_line_runs_serially(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert owner
    assert queue.request_refresh("Cutter01", "2026-09", source_fingerprint="first")
    first = queue.claim_task(owner, analysis=False)
    assert not queue.request_refresh("Cutter01", "2026-09", source_fingerprint="first")
    assert queue.request_refresh("Cutter01", "2026-09", source_fingerprint="replacement")
    assert queue.claim_task(owner, analysis=False) is None
    queue.finish_task(first, owner)
    second = queue.claim_task(owner, analysis=False)
    assert second["payload"]["source_fingerprint"] == "replacement"
    queue.finish_task(second, owner, error="SOURCE_UNVERIFIED")
    assert queue.task_counts() == {"completed": 1, "blocked": 1}


def test_capacity_defers_work_without_losing_or_duplicating_it(site: Site) -> None:
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    assert owner
    for device in ("Cutter01", "Cutter02"):
        queue.enqueue("leadership_refresh", device, {"date": "2026-10"}, key=device, capacity=1)
    queue.admit_deferred(capacity=1)
    assert queue.task_counts() == {"pending": 1, "deferred": 1}
    first = queue.claim_task(owner, analysis=False)
    queue.finish_task(first, owner)
    queue.admit_deferred(capacity=1)
    second = queue.claim_task(owner, analysis=False)
    assert [first["device_id"], second["device_id"]] == ["Cutter01", "Cutter02"]
    queue.finish_task(second, owner)
    assert queue.task_counts() == {"completed": 2}


def test_claimed_task_returns_to_queue_if_configuration_closes_before_execution(site: Site) -> None:
    runtime = build_runtime(site.deployment, role="worker")
    worker = WorkerProcess(runtime)
    with runtime.configuration_runtime.operation():
        try:
            owner = worker.acquire()
            worker.repository.request_refresh("Cutter01", "2026-09", source_fingerprint="source-a")
            task = worker.repository.claim_task(owner, analysis=False)
            runtime.close()
            worker._execute(task)
        finally:
            worker.stop()
            runtime.close()
    assert CoordinationRepository(site.db).task_counts() == {"deferred": 1}


@pytest.mark.parametrize("reject_workshop", [True, False])
def test_current_refresh_records_failure_without_skipping_equipment(site: Site, maintenance, reject_workshop):
    with closing(build_runtime(site.deployment, role="worker")) as runtime:
        if reject_workshop:
            with maintenance.connect() as connection:
                connection.execute("ALTER TABLE report_snapshots ADD CHECK (report_type <> 'workshop:source')")
        worker = WorkerProcess(runtime)
        try:
            owner = worker.acquire()
            with worker.scope(), runtime.configuration_runtime.operation():
                line = runtime.database_runtime.current_context.lines["Cutter01"]
                payload = {"date": "2026-08-18", "source_fingerprint": line.settings.source_fingerprint}
                worker.repository.schedule("current_refresh", "Cutter01", payload, 60)
                task = worker.repository.claim_task(owner, analysis=False)
                worker._execute(task)
        finally:
            worker.stop()

    with site.db.connect() as connection:
        saved = {row["report_type"] for row in connection.execute(
            "SELECT report_type FROM report_snapshots WHERE line_id='Cutter01' AND period_start='2026-08-18'"
        )}
        outcome = connection.execute(
            "SELECT status, last_error FROM background_tasks WHERE task_id=%s", (task["task_id"],)
        ).fetchone()
    assert "energy:tasks" in saved
    assert ("workshop:source" in saved) == (not reject_workshop)
    if reject_workshop:
        assert outcome == {"status": "blocked", "last_error": "CheckViolation"}
    else:
        assert outcome == {"status": "completed", "last_error": None}


def test_expired_refresh_history_is_cleaned_without_losing_unverified_or_active_work(site: Site):
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    payload = {"date": "2026-08-18", "source_fingerprint": "source-a"}
    for device, error in (("done", None), ("failed", "CheckViolation"), ("old-source", "SOURCE_UNVERIFIED"),
                          ("waiting", "EXECUTOR_ADMISSION"), ("in-flight", None)):
        queue.schedule("current_refresh", device, payload, 60)
        task = queue.claim_task(owner, analysis=False)
        if device != "in-flight":
            queue.finish_task(task, owner, error)
    with site.db.connect() as connection:
        connection.execute("UPDATE background_tasks SET updated_at=updated_at-31*86400")
    queue.schedule("current_refresh", "recent", payload, 60)
    recent = queue.claim_task(owner, analysis=False)
    queue.finish_task(recent, owner, "CheckViolation")
    queue.schedule("current_refresh", "queued", payload, 60)
    with site.db.connect() as connection:
        connection.execute("UPDATE background_tasks SET updated_at=updated_at-31*86400 WHERE device_id='queued'")
    queue.cleanup_completed()
    with site.db.connect() as connection:
        remaining = {r["device_id"]: r["status"] for r in connection.execute(
            "SELECT device_id, status FROM background_tasks"
        )}
    assert remaining == {"old-source": "blocked", "waiting": "deferred", "in-flight": "running",
                         "queued": "pending", "recent": "blocked"}


def test_failed_refresh_is_replaced_by_next_cycle_without_replaying_the_old_one(site: Site, monkeypatch):
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    payload = {"date": "2026-08-18", "source_fingerprint": "source-a"}
    next_due = queue.schedule("current_refresh", "Cutter01", payload, 300)
    first = queue.claim_task(owner, analysis=False)
    queue.finish_task(first, owner, "KeyError")
    monkeypatch.setattr("app.database.coordination.time", lambda: next_due + 1)
    queue.admit_deferred()
    assert queue.claim_task(owner, analysis=False) is None
    queue.schedule("current_refresh", "Cutter01", payload, 300)
    current = queue.claim_task(owner, analysis=False)
    assert current is not None and current["task_id"] != first["task_id"]
    queue.finish_task(current, owner)
    assert queue.task_counts() == {"blocked": 1, "completed": 1}


def test_leadership_manual_refresh_and_reconciliation_keep_their_own_retry(site: Site):
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    payload = {"date": "2026-08-01", "source_fingerprint": "source-a", "bootstrap": False}
    queue.schedule("leadership_refresh", "Cutter01", payload, 300)
    queue.finish_task(queue.claim_task(owner, analysis=False), owner, "ConnectionError")
    assert queue.task_counts() == {"blocked": 1}
    assert queue.request_refresh("Cutter01", "2026-08-01", source_fingerprint="source-a")
    queue.enqueue("leadership_refresh", "Cutter01", payload, key="reconcile:Cutter01:2026-09-01:2026-08-01")
    for _ in range(2):
        queue.finish_task(queue.claim_task(owner, analysis=False), owner, "ConnectionError")
    assert queue.task_counts() == {"blocked": 1, "deferred": 2}


@pytest.mark.parametrize("deferred_errors", [
    ("ConnectionError",),
    ("EXECUTOR_ADMISSION", "EXECUTOR_ADMISSION", "ConnectionError"),
    ("ConnectionError", "EXECUTOR_ADMISSION"),
])
def test_periodic_analysis_retries_once_before_waiting_for_a_new_round(site: Site, monkeypatch, deferred_errors):
    queue = CoordinationRepository(site.db)
    owner = queue.acquire(CONSUMER_LEASE, ttl=30)
    payload = {"date": "2026-08-18", "source_fingerprint": "source-a"}
    queue.enqueue("analysis_equipment", "Cutter01", payload)
    task = queue.claim_task(owner, analysis=True)
    for error in deferred_errors:
        previous = task
        finished_at = queue.finish_task(previous, owner, error)
        assert queue.task_counts() == {"deferred": 1}
        monkeypatch.setattr("app.database.coordination.time", lambda: finished_at + 61)
        queue.admit_deferred()
        task = queue.claim_task(owner, analysis=True)
        assert task["task_id"] == previous["task_id"]
        assert queue.finish_task(previous, owner) is None
    queue.finish_task(task, owner, "ConnectionError")
    assert queue.task_counts() == {"blocked": 1}

from tests.postgres_consumer_fixtures import fixture_process, schedule_round
from tests.verified_role_fixtures import verified_deployment
from tests.web_fixtures import embedded_app, request_for
from collections import Counter
from dataclasses import replace
from unittest.mock import Mock
import sqlite3
import pytest
from app.config import Settings
from app.database.postgres import ExecutionLeaseLost
from tests.postgres_fixtures import state_settings
from app.runtime.application import build_runtime
from app.worker import WorkerProcess
from app.scheduler import SchedulerProcess
from tests.web_worker_fixtures import configuration


from tests.scheduler_fixtures import clock as clock
from tests.scheduler_fixtures import snapshot_plan_keys
from tests.scheduler_fixtures import trace_sql


def test_periodic_rounds_are_durable_device_scoped_and_do_not_duplicate_reconciliation(postgres_state, tmp_path, monkeypatch):
    from app.database import coordination
    now = [coordination.time()]
    monkeypatch.setattr(coordination, "time", lambda: now[0])
    monkeypatch.setattr('app.scheduler.time', lambda: now[0])
    monkeypatch.setattr('app.scheduler.monotonic', lambda: now[0])
    from tests.line_fixtures import configuration as line_configuration
    configured = replace(state_settings(line_configuration(tmp_path, real=True),postgres_state), llm_enabled=True, llm_api_key="fixture", llm_model="test-model", llm_base_url="https://offline.invalid/v1",
                         leadership_report_reconcile_hour=0)
    process = fixture_process(SchedulerProcess, configured)
    schedule_round(process)
    with process.repository.connect() as connection:
        rows = [dict(row) for row in connection.execute("SELECT kind,device_id,payload FROM background_tasks")]
    for device_id, line in process.runtime.database_runtime.current_context.lines.items():
        if not line.config.enabled or line.background is None:
            continue
        assert Counter(row["kind"] for row in rows if row["device_id"] == device_id) == {
            "current_refresh": 1, "leadership_refresh": 3,
            "report_snapshot_refresh": 6 if line.settings.energy_connected else 3,
        }
        current = process.runtime.database_runtime.current_context.lines[device_id].service.current_report_refresh_worker
        from datetime import date
        current._schedule_analysis("workshop", (date(2026, 10, 24),))
        current._schedule_analysis("workshop", (date(2026, 10, 24),))
    assert process.repository.task_counts() == {"pending": len(rows) + 2, "completed": 2}
    replacement = fixture_process(SchedulerProcess, configured)
    schedule_round(replacement)
    assert replacement.repository.task_counts() == process.repository.task_counts()
    assert replacement.repository.task_counts()["pending"] == len(rows) + 2
    now[0] += 301
    schedule_round(replacement)
    with process.repository.connect() as connection:
        rounds = connection.execute("SELECT device_id, COUNT(*) AS count FROM background_tasks WHERE kind='current_refresh' GROUP BY device_id").fetchall()
    assert {row["device_id"]:row["count"] for row in rounds} == {key: 2 for key, line in process.runtime.database_runtime.current_context.lines.items() if line.config.enabled and line.background is not None}
    assert not hasattr(process, "operations") and not hasattr(process, "analysis")


def test_task_failure_retries_after_backoff_and_stale_owner_cannot_finish(postgres_state, tmp_path, monkeypatch):
    process = fixture_process(WorkerProcess, state_settings(configuration(tmp_path),postgres_state))
    repository = process.repository
    process.owner = repository.acquire("worker:consumer", ttl=30)
    repository.enqueue("analysis_workshop", "Cutter02", {"date": "2026-10-24"})
    task = repository.claim_task(process.owner, analysis=True)
    monkeypatch.setattr(process, "_handle", lambda _: (_ for _ in ()).throw(TimeoutError("model fixture")))
    with process.scope():
        process._execute(task)
        process._flush_completions()
    assert repository.task_counts() == {"deferred": 1}
    repository.admit_deferred()
    assert repository.claim_task(process.owner, analysis=True) is None
    with repository.connect() as connection:
        row = connection.execute("SELECT * FROM background_tasks").fetchone()
        assert row["last_error"] == "TimeoutError"
        assert row["next_attempt"] > row["updated_at"]
        connection.execute("UPDATE background_tasks SET next_attempt=0")
    repository.admit_deferred()
    retry = repository.claim_task(process.owner, analysis=True)
    assert retry["attempts"] == 2 and retry["device_id"] == "Cutter02"
    old = process.owner
    with repository.connect() as connection:
        connection.execute("UPDATE process_leases SET expires_at=0")
    process.owner = repository.acquire("worker:consumer", ttl=30)
    with process.scope():
        repository.recover_tasks(process.owner)
        repository.admit_deferred()
        current = repository.claim_task(process.owner, analysis=True)
        assert current["task_id"] == retry["task_id"]
        with pytest.raises(ExecutionLeaseLost):
            repository.finish_task(retry, old)
        repository.finish_task(current, process.owner)
    assert repository.task_counts() == {"completed": 1}


@pytest.mark.parametrize('payload', [{}, {'report_type': 'dashboard', 'query': None}])
def test_malformed_snapshot_task_is_recorded_as_failed_without_breaking_completion(postgres_state, tmp_path, payload, caplog):
    from tests.line_fixtures import configuration as line_configuration
    process = fixture_process(WorkerProcess, state_settings(line_configuration(tmp_path, welding=True),postgres_state))
    queue = process.repository
    process.owner = queue.acquire('worker:consumer', ttl=30)
    queue.enqueue('report_snapshot_refresh', 'welding', payload)
    try:
        task = queue.claim_task(process.owner, analysis=False)
        with caplog.at_level('INFO'), process.scope():
            process._execute(task)
            process._flush_completions()
        assert queue.task_counts() == {'blocked': 1}
        assert 'outcome=failed elapsed_ms=' in caplog.text
        with queue.connect() as connection:
            assert connection.execute('SELECT last_error FROM background_tasks').fetchone()['last_error']
    finally:
        process.stop()


def test_runtime_startup_preserves_existing_business_state(tmp_path, postgres_state):
    configured = configuration(tmp_path, postgres_state)
    legacy = build_runtime(verified_deployment(configured), role='web')
    legacy.metadata.create_job(report_id='legacy',report_type='equipment',report_date='2026-11-04',
        project_code=None,ship_no=None,request_id='legacy',created_at='2026-11-04T08:00:00+08:00',device_id='Cutter01')
    legacy.metadata.update_status('legacy','analyzing','saved state')
    before = legacy.metadata.get_job('legacy')
    legacy.close()
    upgraded = build_runtime(verified_deployment(configured), role='worker')
    try:
        assert upgraded.metadata.get_job('legacy') == before
        assert not list(configured.data_dir.rglob('*.db'))
    finally:
        upgraded.close()


@pytest.mark.parametrize(("database_available", "worker_state", "expected_status"), [
    (True, "stopped", 200), (True, "lost", 200), (False, "unavailable", 503),
])
def test_web_health_distinguishes_worker_failure_from_database_failure(database_available, worker_state, expected_status):
    import anyio
    from types import SimpleNamespace
    from app.main import health
    status = {"state": worker_state, "report_alive": False, "database_available": database_available}
    app = embedded_app(Settings())
    app.state.runtime.worker_status_reader = SimpleNamespace(status=lambda: status)
    request = request_for(app, request_id="health-test")
    response = anyio.run(health, request)
    if expected_status == 503:
        assert response.status_code == expected_status
    else:
        assert response["success"]
        assert response["data"]["background_ready"] is False
        assert response["data"]["background_status"] == worker_state


def test_idle_schedule_stays_in_memory_and_due_rounds_keep_the_same_cadence(postgres_state, tmp_path, monkeypatch, clock):
    from tests.line_fixtures import configuration
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, real=True, welding=True, alarm_monitor_enabled=True,
                                          leadership_report_reconcile_hour=0),postgres_state))
    calls = {}
    for name in ('schedule', 'next_due', 'enqueue', 'request_snapshot_refresh', 'snapshot_refresh_due'):
        calls[name] = Mock(wraps=getattr(process.repository, name))
        monkeypatch.setattr(process.repository, name, calls[name])
    bootstraps = []
    for line in process.runtime.database_runtime.current_context.lines.values():
        if line.config.type == 'cutting':
            probe = Mock(return_value=True)
            monkeypatch.setattr(line.cutting().leadership_report_service, 'needs_bootstrap', probe)
            bootstraps.append(probe)
    with process.runtime.configuration_runtime.operation():
        snapshots_per_round = len(snapshot_plan_keys(process))
    schedule_round(process)
    assert calls['schedule'].call_count == 9
    assert calls['enqueue'].call_count == 4
    assert calls['request_snapshot_refresh'].call_count == snapshots_per_round
    with process.repository.connect() as connection:
        connection.execute("UPDATE background_tasks SET status='completed'")
    before = {key: value.call_count for key, value in calls.items()}
    statements = trace_sql(process.repository.database, monkeypatch)
    for second in range(1, 300):
        statements.clear()
        clock[0] += 1
        clock[1] += 1
        schedule_round(process)
        if second % 60:
            assert not statements  # Only the one-minute monitor is due before report refresh.
    assert calls['schedule'].call_count == before['schedule'] + 4
    assert all(calls[key].call_count == before[key] for key in ('enqueue', 'request_snapshot_refresh', 'snapshot_refresh_due'))
    clock[0] += 1
    clock[1] += 1
    schedule_round(process)
    assert calls['schedule'].call_count == 20
    assert calls['request_snapshot_refresh'].call_count == 2 * snapshots_per_round
    assert calls['enqueue'].call_count == 4
    assert all(probe.call_count == 2 for probe in bootstraps)


@pytest.mark.parametrize('restart_after', [150, 301])
def test_restart_recovers_persisted_deadline_and_pending_reconciliation(postgres_state, tmp_path, clock, restart_after):
    from tests.line_fixtures import configuration
    cfg = state_settings(configuration(tmp_path, real=True, leadership_report_reconcile_hour=0),postgres_state)
    first = fixture_process(SchedulerProcess, cfg)
    schedule_round(first)
    clock[0] += restart_after
    clock[1] += restart_after
    replacement = fixture_process(SchedulerProcess, cfg)
    schedule_round(replacement)
    with replacement.repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM background_tasks WHERE kind='current_refresh'").fetchone()['count'] == (2 if restart_after < 300 else 4)
        assert connection.execute("SELECT COUNT(*) FROM background_tasks WHERE dedup_key LIKE 'reconcile:%'").fetchone()['count'] == 4
        assert connection.execute("SELECT next_due FROM background_schedules WHERE schedule_key='current_refresh:Cutter01'").fetchone()['next_due'] == clock[0] + (300 - restart_after if restart_after < 300 else 300)
    if restart_after < 300:
        clock[0] += 300 - restart_after
        clock[1] += 300 - restart_after
        schedule_round(replacement)
        with replacement.repository.connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM background_tasks WHERE kind='current_refresh'").fetchone()['count'] == 4
    counts = replacement.repository.task_counts()
    schedule_round(fixture_process(SchedulerProcess, cfg))
    assert replacement.repository.task_counts() == counts


@pytest.mark.parametrize('failure', ['exception', 'not-persisted'])
def test_enqueue_failure_rolls_back_due_and_leaves_a_retry(postgres_state, tmp_path, monkeypatch, clock, failure):
    from tests.line_fixtures import configuration
    from app.database.coordination import CoordinationRepository
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, real=True),postgres_state))
    original = CoordinationRepository.enqueue
    def fail(*args, **kwargs):
        if failure == 'exception':
            raise sqlite3.OperationalError('test write failure')
        return False
    monkeypatch.setattr(CoordinationRepository, 'enqueue', fail)
    with pytest.raises((sqlite3.OperationalError, RuntimeError)):
        schedule_round(process)
    with process.repository.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM background_schedules').fetchone()['count'] == 0
        assert connection.execute('SELECT COUNT(*) FROM background_tasks').fetchone()['count'] == 0
    monkeypatch.setattr(CoordinationRepository, 'enqueue', original)
    schedule_round(process)
    assert process.repository.task_counts()['pending'] >= 4


def test_daily_reconciliation_tracks_each_month_retries_and_resets_on_the_next_day(postgres_state, tmp_path, monkeypatch, clock):
    from tests.line_fixtures import configuration
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, real=True, leadership_report_reconcile_hour=13),postgres_state))
    original = process.repository.enqueue
    attempts = Counter()
    def enqueue(kind, line, payload, *, key):
        attempts[key] += 1
        if line == 'Cutter01' and payload['date'] == '2026-10-01' and '2026-11-03' in key and attempts[key] == 1:
            return False
        return original(kind, line, payload, key=key)
    monkeypatch.setattr(process.repository, 'enqueue', enqueue)
    schedule_round(process)
    assert not attempts
    clock[0] += 3600
    clock[1] += 3600
    schedule_round(process)
    assert sum(attempts.values()) == 4
    schedule_round(process)
    assert sum(attempts.values()) == 5
    for _ in range(10):
        schedule_round(process)
    assert sum(attempts.values()) == 5
    assert len(process._reconciled) == 4
    clock[0] += 86400
    clock[1] += 86400
    schedule_round(process)
    assert sum(attempts.values()) == 9
    assert len(process._reconciled) == 4
    assert all('2026-11-04' in key for key in process._reconciled)


def test_interval_hotload_recalculates_from_the_last_persisted_round_and_survives_restart(postgres_state, tmp_path, clock):
    from tests.line_fixtures import configuration
    from app.runtime.database import database_context
    from app.services.runtime_settings_store import write_runtime_env
    cfg = state_settings(configuration(tmp_path, real=True, welding=True),postgres_state)
    process = fixture_process(SchedulerProcess, cfg, clock=lambda: clock[1])
    schedule_round(process)
    with process.repository.connect() as connection:
        connection.execute("UPDATE background_tasks SET status='completed'")
    start = clock[0]
    clock[0] += 20
    clock[1] += 20
    process.runtime.configuration_writer.repository.update({'report_background_refresh_seconds': 60}, updated_by='test-user')
    schedule_round(process)
    context = process.runtime.database_runtime.current_context
    assert context.settings.report_background_refresh_seconds == 60
    assert all(line.settings.report_background_refresh_seconds == 60 for line in context.lines.values())
    clock[0] += 40
    clock[1] += 40
    schedule_round(process)
    with process.repository.connect() as connection:
        assert tuple(connection.execute("SELECT next_due, interval FROM background_schedules WHERE schedule_key='current_refresh:Cutter01'").fetchone().values()) == (start + 120, 60)
        assert connection.execute("SELECT COUNT(*) FROM background_tasks WHERE kind='current_refresh'").fetchone()['count'] == 4
    process.runtime.configuration_writer.repository.update({'report_background_refresh_seconds': 600}, updated_by='test-user')
    schedule_round(process)
    replacement = fixture_process(SchedulerProcess, cfg, clock=lambda: clock[1])
    schedule_round(replacement)
    assert replacement._next_due['current_refresh:Cutter01'].deadline == 660
    clock[0] += 600
    clock[1] += 600
    schedule_round(replacement)
    with process.repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM background_tasks WHERE kind='current_refresh'").fetchone()['count'] == 6
    before = replacement.runtime.database_runtime.current_context
    for invalid in ('-1', 'not-an-integer'):
        with pytest.raises(ValueError):
            replacement.runtime.configuration_writer.repository.update({'report_background_refresh_seconds': invalid}, updated_by='test-user')
        schedule_round(replacement)
        assert replacement.runtime.database_runtime.current_context is before
        assert not replacement.runtime.configuration_runtime.inspect()[1].error

"""P7 ownership and recovery contracts against real, isolated PostgreSQL."""


from tests.postgres_consumer_fixtures import fixture_process, schedule_round
from concurrent.futures import ThreadPoolExecutor
from time import sleep
import pytest
from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.modules.energy.repository import EnergyReportRepository
from app.modules.reports.repository import MetadataRepository
from app.services.worker_status import WorkerStatusReader, background_ready
from app.worker import WorkerProcess


from tests.consumer_scaling_fixtures import consumers
from tests.consumer_scaling_fixtures import create_report
from tests.consumer_scaling_fixtures import expire
from tests.consumer_scaling_fixtures import scope


@pytest.mark.parametrize('changes', [
    {'consumer_operation_concurrency':0}, {'consumer_operation_concurrency':33},
    {'consumer_analysis_concurrency':0}, {'consumer_analysis_concurrency':33},
])
def test_consumer_local_capacity_is_validated(changes):
    from app.config import Settings
    with pytest.raises(ValueError):
        Settings(**changes)


def test_repeated_energy_initialization_is_idempotent_and_alarm_energy_tasks_have_sources(postgres_state, tmp_path):
    from app.scheduler import SchedulerProcess
    from tests.line_fixtures import configuration
    from tests.postgres_fixtures import state_settings
    cfg = state_settings(configuration(tmp_path, real=True, energy_api_username="fixture", energy_api_password="offline-test", alarm_monitor_enabled=True), postgres_state)
    worker = fixture_process(WorkerProcess, cfg)
    scheduler = fixture_process(SchedulerProcess, cfg)
    try:
        worker.owner = worker.repository.acquire(CONSUMER_LEASE, ttl=30)
        with worker.scope(), worker.runtime.configuration_runtime.operation():
            worker._initialize_lines()
        with postgres_state[0].connect() as connection:
            before = connection.execute('SELECT source_key,report_month FROM energy_history_queue ORDER BY source_key,report_month').fetchall()
        assert before and len({(row['source_key'], row['report_month']) for row in before}) == len(before)
        with worker.scope(), worker.runtime.configuration_runtime.operation():
            worker._initialize_lines()
        with postgres_state[0].connect() as connection:
            after = connection.execute('SELECT source_key,report_month FROM energy_history_queue ORDER BY source_key,report_month').fetchall()
        assert before == after
        scheduler.owner = scheduler.repository.acquire('scheduler', ttl=30)
        with scheduler.scope():
            schedule_round(scheduler)
        import json
        with postgres_state[0].connect() as connection:
            tasks = connection.execute("SELECT kind,device_id,payload FROM background_tasks WHERE kind IN ('alarm','energy_sync')").fetchall()
        assert {task['kind'] for task in tasks} == {'alarm', 'energy_sync'}
        lines = scheduler.runtime.database_runtime.current_context.lines
        assert all(json.loads(task['payload'])['source_fingerprint'] == lines[task['device_id']].settings.source_fingerprint for task in tasks)
    finally:
        worker.stop()
        scheduler.stop()


@pytest.mark.parametrize('kind', ['background', 'report', 'energy'])
def test_uncommitted_renewal_cannot_be_mistaken_for_an_abandoned_owner(postgres_state, kind):
    from threading import Event
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    first, recoverer, unused, expired = consumers(database, 4)
    metadata, energy = MetadataRepository(database), EnergyReportRepository(database)
    if kind == 'background':
        for line in ('Cutter01', 'Cutter02'):
            queue.enqueue('current_refresh', line, {'source_fingerprint':line})
        old = queue.claim_task(first[1], analysis=False)
        abandoned = queue.claim_task(expired[1], analysis=False)
        table, field, old_key, abandoned_key = 'background_tasks', 'task_id', old['task_id'], abandoned['task_id']
        old_status, recovered_status = 'running', 'deferred'
    elif kind == 'report':
        for report_id in ('renew-a', 'renew-b'):
            create_report(metadata, report_id)
        with scope(database, first):
            old = metadata.claim_next_job('start')
        with scope(database, expired):
            abandoned = metadata.claim_next_job('start')
        table, field, old_key, abandoned_key = 'report_jobs', 'report_id', old['report_id'], abandoned['report_id']
        old_status, recovered_status = 'querying', 'pending'
    else:
        energy.enqueue_months('renew-source', ['2026-09-01', '2026-10-01'], 'now')
        with scope(database, first):
            old = energy.claim_history_month('renew-source', 'now')
        with scope(database, expired):
            abandoned = energy.claim_history_month('renew-source', 'now')
        table, field, old_key, abandoned_key = 'energy_history_queue', 'report_month', old['report_month'], abandoned['report_month']
        old_status, recovered_status = 'running', 'pending'
    expire(database, expired)
    with database.connect() as connection:
        connection.execute('UPDATE process_leases SET expires_at=EXTRACT(EPOCH FROM clock_timestamp())+.4 WHERE name=%s', (first[0],))
    entered, release = Event(), Event()
    def renewing():
        with database.connect() as connection:
            connection.execute('SELECT name FROM process_leases WHERE name=%s FOR UPDATE', (first[0],))
            connection.execute('UPDATE process_leases SET expires_at=EXTRACT(EPOCH FROM clock_timestamp())+60 WHERE name=%s', (first[0],))
            entered.set()
            assert release.wait(8)
    def recover():
        with scope(database, recoverer):
            if kind == 'background':
                queue.recover_tasks(recoverer[1])
            elif kind == 'report':
                metadata.recover_interrupted_jobs()
            else:
                energy.recover_history_queue('renew-source', 'now')
    def status(key):
        with database.connect() as connection:
            return connection.execute(f'SELECT status FROM {table} WHERE {field}=%s', (key,)).fetchone()['status']
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(renewing)
        try:
            assert entered.wait(2)
            sleep(.45)
            recover()
            assert status(old_key) == old_status
            assert status(abandoned_key) == recovered_status, 'a locked renewal must not block another abandoned owner'
        finally:
            release.set()
        future.result(timeout=3)
    recover()
    assert status(old_key) == old_status


def test_consumer_probe_reports_stalled_and_ready_on_the_fixed_lease(postgres_state):
    from app.services.worker_status import role_health
    database, cfg, _ = postgres_state
    queue = CoordinationRepository(database)
    for name in ('scheduler', 'automation', CONSUMER_LEASE):
        owner = queue.acquire(name, ttl=30)
        queue.renew(name, owner, ttl=30, status={'scheduler_alive': True, 'automation_alive': True,
            'email_alive': True, 'report_alive': True, 'queue': {'available': True},
            'stalled_workers': ['report'] if name == CONSUMER_LEASE else []})
    assert not background_ready(WorkerStatusReader(database).status())
    assert role_health(cfg, CONSUMER_LEASE) == 1
    assert queue.renew(CONSUMER_LEASE, owner, ttl=30, status={'report_alive': True})
    status = WorkerStatusReader(database).status()
    assert background_ready(status) and status['consumer_running_count'] == 1
    assert status['stalled_workers'] == []
    assert role_health(cfg, CONSUMER_LEASE) == 0


@pytest.mark.parametrize('kind', ['background', 'report', 'energy'])
def test_old_instance_records_are_kept_until_their_running_tasks_are_recovered(postgres_state, kind):
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    old, live, unreferenced = consumers(database)
    metadata, energy = MetadataRepository(database), EnergyReportRepository(database)
    if kind == 'background':
        queue.enqueue('current_refresh', 'Cutter01', {'source_fingerprint':'source'})
        assert queue.claim_task(old[1], analysis=False)
    elif kind == 'report':
        create_report(metadata, 'retained-owner-report')
        with scope(database, old):
            assert metadata.claim_next_job('start')
    else:
        energy.enqueue_months('retained-source', ['2026-09-01'], 'now')
        with scope(database, old):
            assert energy.claim_history_month('retained-source', 'now')
    with database.connect() as connection:
        connection.execute("""UPDATE process_leases SET heartbeat_at=EXTRACT(EPOCH FROM clock_timestamp())-31*86400,
            expires_at=EXTRACT(EPOCH FROM clock_timestamp())-31*86400 WHERE name=ANY(%s)""", ([old[0], unreferenced[0]],))
    with scope(database, live):
        queue.cleanup_completed()
    assert queue.worker_status(old[0])['state'] == 'lost'
    assert queue.worker_status(unreferenced[0])['state'] == 'missing'
    with scope(database, live):
        if kind == 'background':
            queue.recover_tasks(live[1])
        elif kind == 'report':
            metadata.recover_interrupted_jobs()
        else:
            energy.recover_history_queue('retained-source', 'now')
        queue.cleanup_completed()
    assert queue.worker_status(old[0])['state'] == 'missing'


def test_snapshot_round_claim_token_rejects_old_completion_even_with_same_owner_and_attempt(postgres_state):
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    consumer = consumers(database, 1)[0]
    payload = {'report_type':'daily', 'query':{}, 'source_fingerprint':'source'}
    assert queue.request_snapshot_refresh('welding', payload)
    old = queue.claim_task(consumer[1], analysis=False)
    assert queue.finish_task(old, consumer[1])
    assert queue.request_snapshot_refresh('welding', payload)
    current = queue.claim_task(consumer[1], analysis=False)
    assert current['task_id'] == old['task_id'] and current['attempts'] == old['attempts'] == 1
    assert current['claim_token'] != old['claim_token']
    assert queue.finish_task(old, consumer[1]) is None
    assert queue.task_counts() == {'running':1}
    assert queue.finish_task(current, consumer[1])


def test_blocked_source_snapshots_do_not_fill_active_capacity_and_current_plan_can_resume(postgres_state):
    from time import time
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    consumer = consumers(database, 1)[0]
    old = {'report_type':'daily', 'query':{}, 'source_fingerprint':'old-source'}
    assert queue.request_snapshot_refresh('welding', old)
    task = queue.claim_task(consumer[1], analysis=False)
    assert queue.finish_task(task, consumer[1], 'SOURCE_UNVERIFIED')
    for index in range(64):
        queue.enqueue('report_snapshot_refresh', 'welding', {**old, 'query':{'page':index}})
    with database.connect() as connection:
        connection.execute("UPDATE background_tasks SET status='blocked',last_error='SOURCE_UNVERIFIED',updated_at=%s", (time()-60,))
    assert queue.request_snapshot_refresh('welding', {**old, 'source_fingerprint':'current-source'})
    assert queue.snapshot_refresh_due('welding', old, 30) <= time()
    current_plan = {**old, 'schema_version':'current'}
    assert queue.request_snapshot_refresh('welding', current_plan, interval=30)
    with database.connect() as connection:
        row = connection.execute('SELECT status,payload FROM background_tasks WHERE task_id=%s', (task['task_id'],)).fetchone()
    import json
    assert row['status'] == 'pending' and json.loads(row['payload']) == current_plan


def test_busy_shutdown_keeps_lease_until_expiry_and_fences_the_late_thread(postgres_state, monkeypatch):
    from threading import Event
    database, cfg, _ = postgres_state
    worker = fixture_process(WorkerProcess, cfg)
    queue = CoordinationRepository(database)
    worker.owner = queue.acquire(worker.lease_name, ttl=30)
    entered, release = Event(), Event()
    def late_write(task):
        entered.set()
        assert release.wait(15)
        with database.connect() as connection:
            connection.execute("INSERT INTO llm_waiters VALUES('stale-draining-thread',0)")
    monkeypatch.setattr(worker, '_handle', late_write)
    queue.enqueue('current_refresh', 'Cutter01', {'source_fingerprint':'source'}, key='draining-task')
    task = queue.claim_task(worker.owner, analysis=False)
    future = None
    try:
        with worker.scope():
            future = worker.operations.submit(worker._execute, task)
        assert entered.wait(2)
        worker.stop()
        with database.connect() as connection:
            lease = connection.execute('SELECT owner,expires_at FROM process_leases WHERE name=%s', (worker.lease_name,)).fetchone()
            assert lease['owner'] == worker.owner and lease['expires_at'] > 0, 'unfinished execution cannot release its lease'
        assert queue.acquire(CONSUMER_LEASE, ttl=30) is None
        assert queue.task_counts() == {'running':1}
        expire(database, (worker.lease_name, worker.owner))
        survivor = queue.acquire(CONSUMER_LEASE, ttl=30)
        assert survivor and survivor != worker.owner
        queue.recover_tasks(survivor)
        queue.admit_deferred()
        current = queue.claim_task(survivor, analysis=False)
        assert current['task_id'] == task['task_id'] and current['claim_token'] != task['claim_token']
        release.set()
        future.result(timeout=3)
        with database.connect() as connection:
            assert connection.execute("SELECT 1 FROM llm_waiters WHERE waiter_id='stale-draining-thread'").fetchone() is None
        assert queue.finish_task(current, survivor)
    finally:
        release.set()
        if future is not None:
            future.result(timeout=3)
        worker.stop()


def test_existing_consumer_history_is_not_counted_as_a_live_instance(postgres_state):
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    old = queue.acquire('worker:old', ttl=60)
    queue.release('worker:old', old)
    for name in ('scheduler', 'automation', CONSUMER_LEASE):
        owner = queue.acquire(name, ttl=60)
        queue.renew(name, owner, ttl=60, status={'report_alive': True, 'scheduler_alive': True,
            'automation_alive': True, 'email_alive': True, 'queue': {'available': True}})
    status = WorkerStatusReader(database).status()
    assert status['consumer_running_count'] == status['consumer_expected_count'] == 1
    assert status['consumer_lost_count'] == status['consumer_capacity_shortfall'] == 0
    assert background_ready(status)
    assert [item['lease_name'] for item in status['consumer_instances']] == [CONSUMER_LEASE]

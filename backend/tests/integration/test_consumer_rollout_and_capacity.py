"""P7 ownership and recovery contracts against real, isolated PostgreSQL."""


from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from time import sleep
import pytest
from app.database.coordination import CoordinationRepository
from app.modules.energy.repository import EnergyReportRepository
from app.modules.reports.repository import MetadataRepository
from app.services.worker_status import WorkerStatusReader, background_ready
from app.worker import WorkerProcess


from tests.consumer_scaling_fixtures import consumers
from tests.consumer_scaling_fixtures import create_report
from tests.consumer_scaling_fixtures import expire
from tests.consumer_scaling_fixtures import scope


@pytest.mark.parametrize('changes', [
    {'consumer_instance_id':'../unsafe'}, {'consumer_instance_id':'a'*65},
    {'consumer_operation_concurrency':0}, {'consumer_operation_concurrency':33},
    {'consumer_analysis_concurrency':0}, {'consumer_analysis_concurrency':33},
])
def test_consumer_identity_and_local_capacity_are_validated(changes):
    from app.config import Settings
    with pytest.raises(ValueError):
        Settings(**changes)


def test_concurrent_energy_initialization_is_idempotent_and_alarm_energy_tasks_have_sources(postgres_state, tmp_path):
    from app.scheduler import SchedulerProcess
    from tests.line_fixtures import configuration
    from tests.postgres_fixtures import state_settings
    cfg = state_settings(configuration(tmp_path, real=True, energy_api_enabled=True, alarm_monitor_enabled=True), postgres_state)
    workers = [WorkerProcess(replace(cfg, consumer_instance_id=f'initialize-{i}')) for i in range(2)]
    scheduler = SchedulerProcess(cfg)
    try:
        for worker in workers:
            worker.owner = worker.repository.acquire(worker.lease_name, ttl=30)
        def initialize(worker):
            with worker.scope():
                worker._initialize_lines()
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(initialize, workers))
        with postgres_state[0].connect() as connection:
            before = connection.execute('SELECT source_key,report_month FROM energy_history_queue ORDER BY source_key,report_month').fetchall()
        assert before and len({(row['source_key'], row['report_month']) for row in before}) == len(before)
        initialize(workers[0])
        with postgres_state[0].connect() as connection:
            after = connection.execute('SELECT source_key,report_month FROM energy_history_queue ORDER BY source_key,report_month').fetchall()
        assert before == after
        scheduler.owner = scheduler.repository.acquire('scheduler', ttl=30)
        with scheduler.scope():
            scheduler._schedule()
        import json
        with postgres_state[0].connect() as connection:
            tasks = connection.execute("SELECT kind,device_id,payload FROM background_tasks WHERE kind IN ('alarm','energy_sync')").fetchall()
        assert {task['kind'] for task in tasks} == {'alarm', 'energy_sync'}
        lines = scheduler.runtime.database_runtime.snapshot().lines
        assert all(json.loads(task['payload'])['source_fingerprint'] == lines[task['device_id']].settings.source_fingerprint for task in tasks)
    finally:
        for worker in workers:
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


def test_stopped_consumer_does_not_keep_the_live_cluster_stalled(postgres_state):
    from app.services.worker_status import role_health
    database, cfg, _ = postgres_state
    queue = CoordinationRepository(database)
    owners = {}
    for name in ('scheduler', 'automation', 'worker:healthy', 'worker:stalled'):
        owners[name] = queue.acquire(name, ttl=30)
        queue.renew(name, owners[name], ttl=30, status={'scheduler_alive':True, 'automation_alive':True,
            'email_alive':True, 'report_alive':True, 'queue':{'available':True},
            'stalled_workers':['report'] if name == 'worker:stalled' else []})
    assert not background_ready(WorkerStatusReader(database).status())
    assert role_health(cfg, 'worker:healthy') == 0
    assert role_health(cfg, 'worker:stalled') == 1
    queue.release('worker:stalled', owners['worker:stalled'])
    status = WorkerStatusReader(database).status()
    assert background_ready(status) and status['consumer_running_count'] == 1
    assert status['stalled_workers'] == []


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


def test_busy_scale_down_keeps_lease_until_expiry_and_fences_the_late_thread(postgres_state, monkeypatch):
    from threading import Event
    database, cfg, _ = postgres_state
    worker = WorkerProcess(replace(cfg, consumer_instance_id='draining'))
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
        survivor = queue.acquire('worker:survivor', ttl=30)
        queue.recover_tasks(survivor)
        assert queue.task_counts() == {'running':1}
        expire(database, (worker.lease_name, worker.owner))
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


def test_replaced_consumer_history_does_not_reduce_current_capacity(postgres_state):
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    for name in ('scheduler', 'automation', 'worker:old', 'worker:current-1', 'worker:current-2'):
        owner = queue.acquire(name, ttl=60)
        queue.renew(name, owner, ttl=60, status={'report_alive': True, 'scheduler_alive': True,
            'automation_alive': True, 'email_alive': True, 'queue': {'available': True}})
    with database.connect() as connection:
        connection.execute("UPDATE process_leases SET expires_at=EXTRACT(EPOCH FROM clock_timestamp())-1 WHERE name='worker:old'")
    status = WorkerStatusReader(database).status()
    assert status['consumer_running_count'] == 2 and status['consumer_lost_count'] == 1
    assert background_ready(status), 'a replaced historical instance must not keep healthy Consumers degraded'

    assert status['consumer_expected_count'] == 1 and status['consumer_capacity_shortfall'] == 0
    assert {item['instance_id']: item['state'] for item in status['consumer_instances']} == {
        'old': 'lost', 'current-1': 'running', 'current-2': 'running',
    }
    from app.runtime.application import build_runtime
    runtime = build_runtime(replace(postgres_state[1], consumer_replicas=3), role='web')
    try:
        limited = runtime.worker_status_reader.status()
        assert not background_ready(limited) and limited['roles']['worker']['state'] == 'degraded'
        assert limited['consumer_expected_count'] == 3 and limited['consumer_capacity_shortfall'] == 1
        assert limited['scheduler_alive'] and limited['automation_alive'] and limited['email_alive']
        owner = queue.acquire('worker:current-3', ttl=60)
        queue.renew('worker:current-3', owner, ttl=60, status={'report_alive': True, 'queue': {'available': True}})
        assert background_ready(WorkerStatusReader(database, expected_consumers=3).status())
        with database.connect() as connection:
            connection.execute("UPDATE process_leases SET expires_at=EXTRACT(EPOCH FROM clock_timestamp())-1 WHERE name LIKE 'worker:current-%'")
        empty = WorkerStatusReader(database).status()
        assert not background_ready(empty) and empty['roles']['worker']['state'] == 'unavailable'
        assert empty['consumer_running_count'] == 0 and empty['consumer_lost_count'] == 4
    finally:
        runtime.database_runtime.close()
        runtime.database.close()


def test_consumer_expected_capacity_must_be_positive(tmp_path):
    from tests.line_fixtures import configuration
    with pytest.raises(ValueError, match='CONSUMER_REPLICAS'):
        configuration(tmp_path, consumer_replicas=0)

"""Isolated PG18 observations; timed external substitutes are not production load."""


from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import multiprocessing as mp
import shutil
from threading import Event
from time import monotonic, sleep
import pytest
from psycopg_pool import PoolTimeout
from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.database.postgres import PostgresDatabase, ExecutionLeaseLost, execution_scope
from app.modules.reports.repository import MetadataRepository
from tests.consumer_scaling_fixtures import create_report
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings


from tests.postgres_consumer_fixtures import _save_metrics
from tests.postgres_consumer_fixtures import _stress_consumer, stop_consumer, verified_consumer_deployment


@pytest.mark.parametrize('expires', [False, True])
def test_observed_lease_row_wait_and_commit_fence(postgres_state, tmp_path, expires):
    observer, cfg, _ = postgres_state
    with PostgresDatabase(replace(cfg, postgres_pool_max_size=4, postgres_connect_timeout_seconds=5)) as database:
        queue = CoordinationRepository(database)
        name = 'worker:row-lock'
        owner = queue.acquire(name, ttl=1 if expires else 30)
        entered, release = Event(), Event()
        pids = {}
        def protected():
            try:
                with execution_scope(database,name,owner), database.connect() as conn:
                    pids['holder'] = conn.info.backend_pid
                    conn.execute("INSERT INTO llm_waiters VALUES ('must-fence',0)")
                    entered.set()
                    assert release.wait(8)
                return 'committed'
            except ExecutionLeaseLost:
                return 'fenced'
        def renew():
            start = monotonic()
            result = queue.renew(name,owner,ttl=30)
            return result,monotonic()-start
        with ThreadPoolExecutor(2) as pool:
            writer=pool.submit(protected)
            try:
                assert entered.wait(3)
                renewal=pool.submit(renew)
                deadline=monotonic()+3
                blocked=None
                while blocked is None:
                    with observer.connect() as conn:
                        blocked=conn.execute("SELECT pid,wait_event_type,wait_event,pg_blocking_pids(pid) AS blockers FROM pg_stat_activity WHERE datname=current_database() AND query LIKE 'SELECT name FROM process_leases%%FOR UPDATE' AND wait_event_type='Lock'").fetchone()
                        locks=conn.execute('SELECT mode,granted FROM pg_locks WHERE pid=%s', (pids['holder'],)).fetchall()
                    assert monotonic()<deadline
                    if blocked is None:sleep(.01)
                assert pids['holder'] in blocked['blockers']
                assert any(row['mode']=='RowShareLock' and row['granted'] for row in locks)
                sleep(1.2)
                release.set()
                written=writer.result(3)
                renewed,elapsed=renewal.result(3)
                assert written == ('fenced' if expires else 'committed')
                assert renewed is (not expires)
                with observer.connect() as conn:
                    assert conn.execute("SELECT count(*) AS n FROM llm_waiters WHERE waiter_id='must-fence'").fetchone()['n']==(0 if expires else 1)
                replacement=queue.acquire(name,ttl=30) if expires else None
                if expires:
                    assert replacement and replacement != owner
                _save_metrics(tmp_path / 'stability-consumer-metrics.json', {'scenario':'expired_row_lock' if expires else 'valid_row_lock',
                    'heartbeat_wait_seconds':elapsed,'blocking_pids':blocked['blockers'],'wait_event':blocked['wait_event'],
                    'old_transaction':written,'renewed':renewed,'pool_stats':database.pool.get_stats(),'invalid_commits':0})
            finally:
                release.set()


def test_pool_exhaustion_times_out_then_returns_all_connections_and_fences_owner(postgres_state, tmp_path):
    observer,cfg,_=postgres_state
    with PostgresDatabase(replace(cfg, postgres_pool_max_size=4, postgres_connect_timeout_seconds=1)) as database:
        queue=CoordinationRepository(database)
        name='worker:pool-exhaustion'
        owner=queue.acquire(name,ttl=1.5)
        queue.enqueue('analysis_stress','Cutter01',{},key='pool-fault')
        task=queue.claim_task(owner,analysis=True)
        connections=[database.pool.getconn() for _ in range(4)]
        with observer.connect() as conn:
            before=conn.execute("SELECT count(*) AS n FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'").fetchone()['n']
        def attempt(kind):
            started=monotonic()
            with pytest.raises(PoolTimeout):
                if kind=='claim':queue.claim_task(owner,analysis=True)
                elif kind=='renew':queue.renew(name,owner,ttl=30)
                else:queue.finish_task(task,owner)
            return monotonic()-started
        try:
            with ThreadPoolExecutor(3) as pool:
                durations=list(pool.map(attempt,('claim','renew','finish')))
        finally:
            for conn in connections:database.pool.putconn(conn)
        assert before==0 and min(durations)>=.9
        sleep(.6)
        other=CoordinationRepository(observer)
        replacement=other.acquire('worker:replacement',ttl=30)
        with execution_scope(observer,'worker:replacement',replacement):
            other.recover_tasks(replacement)
            other.admit_deferred()
            recovered=other.claim_task(replacement,analysis=True)
            assert recovered['task_id']==task['task_id'] and recovered['claim_token']!=task['claim_token']
            assert other.finish_task(recovered,replacement)
        with pytest.raises(ExecutionLeaseLost):queue.finish_task(task,owner)
        with pytest.raises(ExecutionLeaseLost),execution_scope(database,name,owner):database.healthy()
        assert database.healthy()
        stats=database.pool.get_stats()
        assert stats['requests_errors']==3 and stats['requests_waiting']==0
        assert stats['pool_available']==stats['pool_size']==4
        assert queue.task_counts()=={'completed':1}
        _save_metrics(tmp_path / 'stability-consumer-metrics.json',{'scenario':'deliberate_pool_exhaustion','expected_pool_timeouts':3,
            'timeout_seconds':durations,'row_lock_waits':before,'pool_stats_after_recovery':stats,'invalid_commits':0})


def test_single_consumer_recovers_a_crashed_task_and_report_after_natural_lease_expiry(postgres_state, tmp_path):
    database, _, _ = postgres_state
    cfg = replace(state_settings(configuration(tmp_path, real=True, consumer_operation_concurrency=1,
        consumer_analysis_concurrency=1), postgres_state), postgres_pool_max_size=4, postgres_connect_timeout_seconds=5)
    verified_consumer_deployment(cfg)
    cfg.echarts_vendor_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile('vendor/echarts.min.js', cfg.echarts_vendor_path)
    context = mp.get_context('spawn')
    ready, events, results = context.Queue(), context.Queue(), context.Queue()
    go, release = context.Event(), tmp_path / 'release-external'
    go.set()
    queue = CoordinationRepository(database)
    metadata = MetadataRepository(database)
    workers = []

    def start():
        stopped = context.Event()
        process = context.Process(target=_stress_consumer, args=(cfg, stopped, ready, go, release, events, results))
        process.start()
        workers.append((process, stopped))
        _, owner, sources = ready.get(timeout=15)
        return process, owner, sources['Cutter01']

    try:
        failed, owner, (_, source, report_source) = start()
        queue.enqueue('report_snapshot_refresh', 'Cutter01', {'report_type': 'equipment',
                      'query': {'start': '2025-09-01', 'end': '2025-09-01'},
                      'source_fingerprint': source}, key='crash-task')
        create_report(metadata, 'crash-report', report_type='equipment', source=report_source)
        originals = [events.get(timeout=8), events.get(timeout=8)]
        assert all(event[:2] == ('task', 'start') for event in originals)
        assert metadata.get_job('crash-report')['execution_owner'] == owner
        failed.kill()
        failed.join(5)
        assert failed.exitcode is not None
        assert queue.acquire(CONSUMER_LEASE, ttl=30) is None
        started = monotonic()
        deadline = started + 38
        while queue.worker_status(CONSUMER_LEASE)['state'] != 'lost':
            assert monotonic() < deadline
            sleep(.1)
        _, replacement, _ = start()
        assert replacement != owner
        recovered = [events.get(timeout=8), events.get(timeout=8)]
        assert all(event[:2] == ('task', 'start') for event in recovered)
        assert {event[3] for event in recovered} == {event[3] for event in originals}
        assert metadata.get_job('crash-report')['execution_owner'] == replacement
        with pytest.raises(ExecutionLeaseLost), execution_scope(database, CONSUMER_LEASE, owner):
            metadata.update_status('crash-report', 'failed', 'expired process')
        release.touch()
        deadline = monotonic() + 10
        while queue.task_counts() != {'completed': 1} or metadata.get_job('crash-report')['status'] != 'completed':
            assert monotonic() < deadline
            sleep(.05)
        report = metadata.get_job('crash-report')
        assert replacement in report['relative_path'] and owner not in report['relative_path']
        assert (cfg.reports_dir / report['relative_path']).is_file()
        with database.connect() as conn:
            task = conn.execute("SELECT status, attempts FROM background_tasks WHERE dedup_key='crash-task'").fetchone()
        assert task == {'status': 'completed', 'attempts': 2}
        _save_metrics(tmp_path / 'stability-consumer-metrics.json', {'scenario': 'single_process_natural_crash_recovery',
            'recovery_seconds': monotonic() - started, 'invalid_commits': 0, 'final_task': task})
    finally:
        release.touch()
        for process, stopped in workers:
            stop_consumer(process, stopped)
        for channel in (ready, events, results):
            channel.close()

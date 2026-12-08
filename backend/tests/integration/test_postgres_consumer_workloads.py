"""Isolated PG18 observations; timed external substitutes are not production load."""


from dataclasses import replace
import json
import multiprocessing as mp
import shutil
from time import monotonic, sleep
import pytest
from app.database.coordination import CoordinationRepository
from app.modules.reports.repository import MetadataRepository
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.consumer_scaling_fixtures import create_report
from tests.integration.test_consumer_scaling_load import _stop


from tests.postgres_consumer_fixtures import _drain
from tests.postgres_consumer_fixtures import _save_metrics
from tests.postgres_consumer_fixtures import _stress_consumer


@pytest.mark.parametrize('count,pool_size', [(1, 4), (1, 8), (1, 12), (3, 4)])
def test_real_workers_full_concurrency_pool_and_heartbeat(postgres_state, tmp_path, count, pool_size):
    database, _, _ = postgres_state
    cfg = state_settings(configuration(tmp_path, consumer_operation_concurrency=4, consumer_analysis_concurrency=10,
        sql_global_max_concurrent=2, sqlserver_default_max_concurrent=1, sql_line_max_concurrent=1,
        llm_max_concurrent=2, postgres_connect_timeout_seconds=5), postgres_state)
    cfg = replace(cfg, postgres_pool_max_size=pool_size, postgres_connect_timeout_seconds=5)
    cfg.echarts_vendor_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile('vendor/echarts.min.js', cfg.echarts_vendor_path)
    context = mp.get_context('spawn')
    ready, events, results = context.Queue(), context.Queue(), context.Queue()
    go, release = context.Event(), tmp_path / 'release-external'
    queue, metadata = CoordinationRepository(database), MetadataRepository(database)
    workers, owners, observed = [], {}, []
    peak_connections = peak_active_pg = lock_wait_samples = false_expiry = 0
    def sample():
        nonlocal peak_connections, peak_active_pg, lock_wait_samples, false_expiry
        with database.connect() as conn:
            rows = conn.execute("SELECT pid,state,wait_event_type FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND usename='cutting_app'").fetchall()
            peak_connections = max(peak_connections, len(rows))
            peak_active_pg = max(peak_active_pg, sum(r['state'] == 'active' for r in rows))
            lock_wait_samples += sum(r['wait_event_type'] == 'Lock' for r in rows)
            false_expiry += conn.execute("SELECT count(*) AS n FROM process_leases WHERE name LIKE 'worker:stress-%%' AND expires_at<=EXTRACT(EPOCH FROM clock_timestamp())").fetchone()['n']
    try:
        for i in range(count):
            stopped = context.Event()
            process = context.Process(target=_stress_consumer, args=(replace(cfg, consumer_instance_id=f'stress-{i}'), stopped, ready, go, release, events, results))
            process.start()
            instance, owner = ready.get(timeout=20)
            owners[instance] = owner
            workers.append((process, stopped, owner))
        assert len(set(owners.values())) == count
        for i in range(4*count):
            queue.enqueue(f'stress_operation_{i}', ('Cutter01','Cutter02')[i%2], {'arrival_delay':i*.03}, key=f'op-{i}')
        for i in range(10*count):
            queue.enqueue('analysis_stress', ('Cutter01','Cutter02')[i%2], {'arrival_delay':(i+4*count)*.03}, key=f'ai-{i}')
        for i in range(count):
            create_report(metadata, f'stress-report-{i}', report_type='equipment')
        started = monotonic()
        go.set()
        deadline = monotonic()+25
        while sum(e[:2] == ('task','start') for e in observed) < 15*count:
            assert monotonic() < deadline
            observed += _drain(events)
            sample()
            assert all(p.is_alive() for p,_,_ in workers)
            sleep(.03)
        # All 4+10+1 slots stay in external work across a real five-second heartbeat.
        held_until = monotonic()+6
        while monotonic() < held_until:
            sample()
            sleep(.05)
        release.touch()
        deadline = monotonic()+30
        while queue.task_counts().get('completed',0) != 14*count or any(metadata.get_job(f'stress-report-{i}')['status'] != 'completed' for i in range(count)):
            assert monotonic() < deadline
            observed += _drain(events)
            sample()
            assert all(p.is_alive() for p,_,_ in workers)
            sleep(.03)
        elapsed = monotonic()-started
        for _, stopped, _ in workers:
            stopped.set()
        for process,_,_ in workers:
            process.join(10)
            assert process.exitcode == 0
        observed += _drain(events)
        measured = [results.get(timeout=3) for _ in workers]
        starts = [e for e in observed if e[:2] == ('task','start')]
        assert len(starts) == len({e[3] for e in starts}) == 15*count
        peaks, active = {}, {}
        for kind, action, _, task, instance, line, *source in sorted(observed, key=lambda e:e[2]):
            keys = [kind]
            if kind == 'sql':
                keys += [f'line:{line}', f'source:{source[0]}']
            for key in keys:
                active[key] = active.get(key,0)+(1 if action=='start' else -1)
                peaks[key] = max(peaks.get(key,0),active[key])
        assert peaks['task'] == 15*count
        assert peaks['sql'] <= 2 and peaks['model'] <= 2 and peaks['pdf'] == 1
        assert all(n<=1 for k,n in peaks.items() if k.startswith(('source:','line:')))
        assert false_expiry == 0
        with database.connect() as conn:
            assert conn.execute("SELECT count(*) AS n FROM background_tasks WHERE attempts<>1 OR status<>'completed'").fetchone()['n'] == 0
            child_pids = [pid for item in measured for pid in item['backend_pids']]
            assert conn.execute('SELECT count(*) AS n FROM pg_stat_activity WHERE pid=ANY(%s)', (child_pids,)).fetchone()['n'] == 0
        for item in measured:
            assert item['pool_timeouts'] == item['loop_errors'] == item['checked_out_at_end'] == item['idle_in_transaction'] == 0, item
            assert item['heartbeats'] >= 2 and item['heartbeat_max_seconds'] < 5
            assert item['pool_stats']['requests_waiting'] == 0
            assert item['pool_stats']['pool_size'] == item['pool_stats']['pool_available']
        record = {'scenario':'normal','consumers':count,'pool_size':pool_size,'elapsed_seconds':elapsed,
                  'postgres_peak_connections_excluding_observer':peak_connections,'postgres_peak_active':peak_active_pg,
                  'lock_wait_samples':lock_wait_samples,'false_expiry':false_expiry,'false_recoveries':0,
                  'duplicate_claims':0,'resource_peaks':peaks,'instances':measured}
        _save_metrics('/tmp/stability-consumer-metrics.json', record)
        print(json.dumps(record))
    finally:
        release.touch();go.set()
        _stop(workers)
        for channel in (ready,events,results):
            channel.close()

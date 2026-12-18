"""Isolated PG18 observations; timed external substitutes are not production load."""


from dataclasses import replace
import json
import multiprocessing as mp
import shutil
from time import monotonic, sleep
import pytest
from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.modules.reports.repository import MetadataRepository
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.consumer_scaling_fixtures import create_report


from tests.postgres_consumer_fixtures import _drain
from tests.postgres_consumer_fixtures import _save_metrics
from tests.postgres_consumer_fixtures import _stress_consumer, stop_consumer, verified_consumer_deployment


@pytest.mark.parametrize('pool_size', [4, 8, 12])
def test_single_consumer_keeps_full_local_concurrency_pool_and_heartbeat(postgres_state, tmp_path, pool_size):
    database, _, _ = postgres_state
    cfg = state_settings(configuration(tmp_path, real=True, consumer_operation_concurrency=4, consumer_analysis_concurrency=10,
        sql_global_max_concurrent=2, sqlserver_default_max_concurrent=1, sql_line_max_concurrent=1,
        llm_max_concurrent=2, postgres_connect_timeout_seconds=5), postgres_state)
    cfg = replace(cfg, postgres_pool_max_size=pool_size, postgres_connect_timeout_seconds=5)
    verified_consumer_deployment(cfg)
    cfg.echarts_vendor_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile('vendor/echarts.min.js', cfg.echarts_vendor_path)
    context = mp.get_context('spawn')
    ready, events, results = context.Queue(), context.Queue(), context.Queue()
    go, release = context.Event(), tmp_path / 'release-external'
    queue, metadata = CoordinationRepository(database), MetadataRepository(database)
    observed = []
    stopped = context.Event()
    process = context.Process(target=_stress_consumer, args=(cfg, stopped, ready, go, release, events, results))
    peak_connections = peak_active_pg = lock_wait_samples = false_expiry = 0
    def sample():
        nonlocal peak_connections, peak_active_pg, lock_wait_samples, false_expiry
        with database.connect() as conn:
            rows = conn.execute("SELECT pid,state,wait_event_type FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND usename='cutting_app'").fetchall()
            peak_connections = max(peak_connections, len(rows))
            peak_active_pg = max(peak_active_pg, sum(r['state'] == 'active' for r in rows))
            lock_wait_samples += sum(r['wait_event_type'] == 'Lock' for r in rows)
            false_expiry += conn.execute("SELECT count(*) AS n FROM process_leases WHERE name=%s AND expires_at<=EXTRACT(EPOCH FROM clock_timestamp())", (CONSUMER_LEASE,)).fetchone()['n']
    process.start()
    try:
        _, owner, sources = ready.get(timeout=20)
        assert queue.worker_status(CONSUMER_LEASE)['owner'] == owner
        for i, line in enumerate(('Cutter01', 'Cutter02')):
            source, snapshot, _ = sources[line]
            queue.enqueue('leadership_refresh', line, {'date': '2025-10-01', 'bootstrap': False,
                          'source_fingerprint': source, 'arrival_delay': i * .03}, key=f'op-{i}')
            queue.enqueue('report_snapshot_refresh', line, {'report_type': 'equipment',
                          'query': {'start': '2025-09-01', 'end': '2025-09-01'},
                          'source_fingerprint': snapshot, 'arrival_delay': (i + 2) * .03}, key=f'op-{i+2}')
        for i in range(10):
            line = ('Cutter01', 'Cutter02')[i % 2]
            queue.enqueue('analysis_workshop', line, {'date': f'2025-08-{i+1:02d}',
                          'source_fingerprint': sources[line][0], 'arrival_delay': (i + 4) * .03}, key=f'ai-{i}')
        create_report(metadata, 'stress-report', report_type='equipment', source=sources['Cutter01'][2])
        started = monotonic()
        go.set()
        deadline = monotonic()+25
        while sum(e[:2] == ('task','start') for e in observed) < 15:
            assert monotonic() < deadline
            observed += _drain(events)
            sample()
            assert process.is_alive()
            sleep(.03)
        # All 4+10+1 slots stay in external work across a real five-second heartbeat.
        held_until = monotonic()+6
        while monotonic() < held_until:
            sample()
            sleep(.05)
        release.touch()
        deadline = monotonic()+30
        while queue.task_counts().get('completed',0) != 14 or metadata.get_job('stress-report')['status'] != 'completed':
            assert monotonic() < deadline
            observed += _drain(events)
            sample()
            assert process.is_alive()
            sleep(.03)
        elapsed = monotonic()-started
        stopped.set()
        process.join(10)
        assert process.exitcode == 0
        observed += _drain(events)
        metrics = results.get(timeout=3)
        starts = [e for e in observed if e[:2] == ('task','start')]
        assert len(starts) == len({e[3] for e in starts}) == 15
        peaks, active = {}, {}
        for kind, action, _, task, instance, line, *source in sorted(observed, key=lambda e:e[2]):
            keys = [kind]
            if kind == 'sql':
                keys += [f'line:{line}', f'source:{source[0]}']
            for key in keys:
                active[key] = active.get(key,0)+(1 if action=='start' else -1)
                peaks[key] = max(peaks.get(key,0),active[key])
        assert peaks['task'] == 15
        assert peaks['sql'] <= 2 and peaks['model'] <= 2 and peaks['pdf'] == 1
        assert all(n<=1 for k,n in peaks.items() if k.startswith(('source:','line:')))
        assert false_expiry == 0
        with database.connect() as conn:
            assert conn.execute("SELECT count(*) AS n FROM background_tasks WHERE attempts<>1 OR status<>'completed'").fetchone()['n'] == 0
            child_pids = metrics['backend_pids']
            assert conn.execute('SELECT count(*) AS n FROM pg_stat_activity WHERE pid=ANY(%s)', (child_pids,)).fetchone()['n'] == 0
        assert metrics['pool_timeouts'] == metrics['loop_errors'] == metrics['checked_out_at_end'] == metrics['idle_in_transaction'] == 0, metrics
        assert metrics['heartbeats'] >= 2 and metrics['heartbeat_max_seconds'] < 5
        assert metrics['pool_stats']['requests_waiting'] == 0
        assert metrics['pool_stats']['pool_size'] == metrics['pool_stats']['pool_available']
        record = {'scenario':'normal','consumers':1,'pool_size':pool_size,'elapsed_seconds':elapsed,
                  'postgres_peak_connections_excluding_observer':peak_connections,'postgres_peak_active':peak_active_pg,
                  'lock_wait_samples':lock_wait_samples,'false_expiry':false_expiry,'false_recoveries':0,
                  'duplicate_claims':0,'resource_peaks':peaks,'instances':[metrics]}
        _save_metrics(tmp_path / 'stability-consumer-metrics.json', record)
        print(json.dumps(record))
    finally:
        release.touch();go.set()
        stop_consumer(process, stopped)
        for channel in (ready,events,results):
            channel.close()

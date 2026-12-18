"""Measure the formal Web and Worker entry points on a disposable state database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
from shutil import copyfile, copytree, ignore_patterns
import signal
import socket
import subprocess
import sys
from time import monotonic, sleep

import httpx
import pytest

from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.deployment_configuration import DEPLOYMENT_FIELDS
from tests.verified_role_fixtures import verified_deployment


ROLES = ('web', 'scheduler', CONSUMER_LEASE, 'automation')


def snapshot(database):
    with database.connect() as conn:
        sessions = conn.execute("""
            SELECT application_name, count(*) AS sessions,
                   count(*) FILTER (WHERE state='idle in transaction'
                     AND xact_start < clock_timestamp()-interval '1 second') AS idle_in_transaction
            FROM pg_stat_activity WHERE datname=current_database() AND application_name=ANY(%s)
            GROUP BY application_name
        """, (['p7-web', 'p7-worker'],)).fetchall()
        leases = conn.execute("""
            SELECT name, owner, heartbeat_at, expires_at,
                   extract(epoch FROM clock_timestamp())::double precision AS observed_at
            FROM app_state.process_leases WHERE name=ANY(%s)
        """, (list(ROLES),)).fetchall()
    return sessions, {row['name']: row for row in leases}


def wait_for(check, processes, timeout=20):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        assert all(proc.poll() is None for proc in processes)
        if value := check():
            return value
        sleep(.1)
    pytest.fail('Web/Worker did not reach the expected state in time')


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(12)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(5)


def test_two_process_pools_recycle_connections_under_http_and_task_load(postgres_state, record_property):
    database, cfg, _ = postgres_state
    deployment = verified_deployment(cfg)
    project = Path(__file__).resolve().parents[3]
    root = cfg.project_root
    copytree(project / 'backend/app', root / 'backend/app', ignore=ignore_patterns('__pycache__'))
    cfg.echarts_vendor_path.parent.mkdir(parents=True, exist_ok=True)
    copyfile(project / 'vendor/echarts.min.js', cfg.echarts_vendor_path)
    env = {key: os.environ[key] for key in ('PATH', 'LANG', 'HOME', 'PLAYWRIGHT_BROWSERS_PATH') if key in os.environ}
    for name, field in DEPLOYMENT_FIELDS.items():
        value = getattr(deployment, name)
        env[field.metadata['env']] = ','.join(value) if isinstance(value, tuple) else str(value)
    env.update(PYTHONPATH=str(root / 'backend'), PYTHON_DOTENV_DISABLED='true')

    with ExitStack() as stack:
        output = stack.enter_context((root / 'processes.log').open('wb'))
        listener = stack.enter_context(socket.socket())
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        base_url = f'http://127.0.0.1:{listener.getsockname()[1]}/api/v1/'
        processes = []
        commands = {
            'web': (('uvicorn', 'app.main:app', '--factory', '--fd', str(listener.fileno())), (listener.fileno(),)),
            'worker': (('app.worker',), ()),
        }
        for role, (arguments, pass_fds) in commands.items():
            proc = subprocess.Popen([sys.executable, '-m', *arguments], cwd=root,
                                    env={**env, 'PGAPPNAME': 'p7-' + role}, pass_fds=pass_fds,
                                    stdout=output, stderr=output)
            stack.callback(stop, proc)
            processes.append(proc)
        listener.close()
        client = stack.enter_context(httpx.Client(base_url=base_url, trust_env=False, timeout=6))

        def ready():
            try:
                response = client.get('health', timeout=1)
                return response.is_success and response.json()['data']['background_ready']
            except (httpx.ConnectError, httpx.ReadTimeout):
                return False

        wait_for(ready, processes, timeout=30)
        start = client.post('auth/bootstrap', json={'username': 'p7-admin', 'password': 'p7-local-fixture',
                                                     'display_name': '隔离测试'})
        assert start.status_code == 200
        device = 'Cutter01'
        for day in range(3, 6):
            date = f'2026-11-{day:02d}'
            response = client.post('workshop/reports', params={'device_id': device}, json={'report_date': date})
            assert response.status_code == 200
        reports = []
        for day in range(3, 6):
            response = client.post('reports', params={'device_id': device}, json={
                'report_type': 'workshop', 'report_date': f'2026-11-{day:02d}',
            })
            assert response.status_code == 202
            reports.append(response.json()['data']['report_id'])
        owners = snapshot(database)[1]
        response = client.put('database/report-cache', json={'current_seconds': 216, 'history_seconds': 662,
                                                             'query_seconds': 132, 'refresh_seconds': 38})
        assert response.status_code == 200
        with database.connect() as conn:
            revision = conn.execute('SELECT revision FROM business_configuration WHERE verified_at IS NOT NULL').fetchone()['revision']
        queued = ['p7-monitor-first', 'p7-monitor-second']
        queue = CoordinationRepository(database)
        for key in queued:
            assert queue.enqueue('database_monitor', '', {}, key=key)
        peak = {'p7-web': 0, 'p7-worker': 0}
        heartbeat_max = dict.fromkeys(ROLES, 0.0)
        latencies = []

        def request(index):
            started = monotonic()
            report = reports[index % len(reports)]
            path = f'reports/{report}/status?device_id={device}' if index % 2 else 'auth/status'
            response = client.get(path)
            assert response.is_success, response.status_code
            return monotonic() - started

        load_start = monotonic()
        with ThreadPoolExecutor(max_workers=8) as workers:
            while monotonic() - load_start < 7:
                latencies.extend(workers.map(request, range(8)))
                sessions, leases = snapshot(database)
                for session in sessions:
                    name = session['application_name']
                    peak[name] = max(peak[name], session['sessions'])
                    assert session['idle_in_transaction'] == 0
                for role in ROLES:
                    lease = leases[role]
                    assert lease['owner'] == owners[role]['owner'] and lease['expires_at'] > lease['observed_at']
                    heartbeat_max[role] = max(heartbeat_max[role], lease['observed_at'] - lease['heartbeat_at'])
                sleep(.12)
        load_seconds = monotonic() - load_start
        final = snapshot(database)[1]
        assert all(final[role]['heartbeat_at'] > owners[role]['heartbeat_at'] for role in ROLES)
        assert all(0 < value <= deployment.postgres_pool_max_size for value in peak.values())
        assert max(heartbeat_max.values()) < 15

        def propagated():
            roles = queue.worker_statuses(ROLES)
            return all(row['state'] == 'running'
                       and row.get('configuration', {}).get('load_state') == 'healthy'
                       and row['configuration'].get('processed_revision') == revision
                       for row in roles.values())

        wait_for(propagated, processes)
        def work_committed():
            with database.connect() as conn:
                task_rows = conn.execute("""SELECT status, attempts FROM background_tasks
                    WHERE dedup_key=ANY(%s)""", (queued,)).fetchall()
                report_rows = conn.execute("""SELECT status, ai_status, analysis_attempts FROM report_jobs
                    WHERE report_id=ANY(%s)""", (reports,)).fetchall()
            return (task_rows == [{'status': 'completed', 'attempts': 1}] * len(queued)
                    and report_rows == [{'status': 'pending', 'ai_status': 'waiting',
                                         'analysis_attempts': 1}] * len(reports))

        wait_for(work_committed, processes)
        for proc in processes[::-1]:
            stop(proc)
        web, worker = processes
        assert worker.returncode == 0
        assert web.returncode in (0, -signal.SIGTERM)
        wait_for(lambda: not snapshot(database)[0], ())
        assert all(row['expires_at'] == 0 for row in snapshot(database)[1].values())

    latencies.sort()
    result = dict(pool_peak=peak, max_heartbeat_age_seconds=heartbeat_max, request_count=len(latencies),
                  requests_per_second=len(latencies) / load_seconds, p50_ms=latencies[len(latencies) // 2] * 1000,
                  p95_ms=latencies[int((len(latencies) - 1) * .95)] * 1000, max_ms=latencies[-1] * 1000,
                  completed_tasks=len(queued), deferred_reports=len(reports))
    record_property('two_process_resource_measurement', json.dumps(result))
    print(json.dumps(result, sort_keys=True))

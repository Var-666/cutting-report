"""P5 state/transaction/concurrency checks against an isolated PostgreSQL 18 server.

Set TEST_POSTGRES_PORT to the isolated server port; the configured admin must be a disposable test
server. Each test owns a fresh database, never an application's live database.
"""


from tests.verified_role_fixtures import verified_deployment
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone, timedelta
import json
import multiprocessing as mp
from time import sleep
import psycopg
from psycopg import sql
import pytest
from app.database.postgres import ExecutionLeaseLost, execution_scope
from app.database.coordination import CoordinationRepository
from app.database.users import UserRepository
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.snapshot_repository import ReportSnapshotRepository, ReportKey, ReportSnapshot, fingerprint
from tests.postgres_fixtures import postgres_admin_options


from tests.postgres_runtime_fixtures import _run_worker_process
from tests.postgres_runtime_fixtures import new_user


def test_web_and_worker_process_share_state_without_sqlite(postgres_state, monkeypatch):
    import shutil
    import sqlite3
    from fastapi.testclient import TestClient
    import app.main as web
    database, cfg, _ = postgres_state
    (cfg.project_root/'vendor').mkdir()
    shutil.copyfile('vendor/echarts.min.js', cfg.echarts_vendor_path)
    deployment = verified_deployment(replace(cfg, llm_enabled=True, llm_base_url='https://fixture.invalid/v1',
                                             llm_api_key='fixture-only', llm_model='offline-model'))
    app = web.create_app(deployment)
    def forbidden(*args, **kwargs):
        raise AssertionError('formal Web must never open SQLite')
    monkeypatch.setattr(sqlite3, 'connect', forbidden)
    context = mp.get_context('spawn')
    ready, stop, results = context.Event(), context.Event(), context.Queue()
    worker = context.Process(target=_run_worker_process, args=(cfg, ready, stop, results))
    try:
        with TestClient(app) as client:
            worker.start()
            assert ready.wait(15)
            response = client.post('/api/v1/auth/bootstrap', json={'username':'admin','password':'p5-admin-password','display_name':'管理员'})
            assert response.status_code == 200, response.text
            assert client.get('/api/v1/auth/status').json()['data']['authenticated']
            prepared = client.post('/api/v1/workshop/reports?device_id=Cutter01', json={'report_date':'2026-11-03'})
            assert prepared.status_code == 200, prepared.text
            accepted = client.post('/api/v1/reports?device_id=Cutter01', json={'report_type':'workshop','report_date':'2026-11-03'})
            assert accepted.status_code == 202, accepted.text
            report_id = accepted.json()['data']['report_id']
            repository = MetadataRepository(database, device_id='Cutter01')
            for _ in range(100):
                job = repository.get_job(report_id)
                if job['status'] in ('completed', 'failed'):
                    break
                sleep(0.1)
            assert job['status'] == 'completed', (job['error_code'], job['stage_message'])
            response = client.get(f'/api/v1/reports/{report_id}/status?device_id=Cutter01')
            assert response.status_code == 200 and response.json()['data']['status'] == 'completed'
            html = cfg.reports_dir / job['relative_path']
            expected = html.read_bytes()
            download = response.json()['data']['download_url']
            assert client.get(download, headers={'Range': 'bytes=0-3'}).content == expected[:4]
            assert client.get(download).content == expected
            assert repository.get_job(report_id) is None
            assert not html.exists()
            for _ in range(80):
                health = client.get('/api/v1/health')
                if health.status_code == 200 and health.json()['data']['workers'].get('consumer_running_count') == 1:
                    break
                sleep(0.1)
            assert health.status_code == 200 and health.json()['data']['workers']['consumer_running_count'] == 1
            assert not health.json()['data']['background_ready'], 'this fixture starts only the Consumer role'
            assert not list(cfg.data_dir.rglob('*.db')) and not list(cfg.data_dir.rglob('*.sqlite*'))
    finally:
        stop.set()
        if worker.pid:
            worker.join(12)
            if worker.is_alive():
                worker.kill()
                worker.join(5)
    assert worker.exitcode == 0
    assert results.get(timeout=3) == 'ok'
    results.close()


def test_database_unavailable_is_explicit_and_recovery_keeps_state(postgres_state, monkeypatch):
    from fastapi.testclient import TestClient
    from psycopg_pool import PoolTimeout
    import app.main as web
    from app.runtime.application import build_runtime
    from app.worker import WorkerProcess
    database, cfg, _ = postgres_state
    deployment = verified_deployment(cfg)
    app = web.create_app(deployment)
    user = new_user(UserRepository(database))
    runtime = build_runtime(deployment, role='worker')
    worker = WorkerProcess(runtime)
    admin_options = postgres_admin_options()
    try:
        worker.start()
        with TestClient(app) as client, psycopg.connect(**admin_options,autocommit=True) as admin:
            admin.execute(sql.SQL('ALTER DATABASE {} CONNECTION LIMIT 0').format(sql.Identifier(cfg.postgres_database)))
            try:
                admin.execute('SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity WHERE datname=%s',
                              (cfg.postgres_database,)).fetchall()
                app.state.runtime.worker_status_reader._next_read = 0
                response = client.get('/api/v1/health')
                assert response.status_code == 503
                assert response.json()['data']['status'] == 'degraded'
                worker._next_heartbeat = 0
                with pytest.raises((PoolTimeout, psycopg.OperationalError)):
                    worker.tick()
                assert not list(cfg.data_dir.rglob('*.db'))
            finally:
                admin.execute(sql.SQL('ALTER DATABASE {} CONNECTION LIMIT -1').format(sql.Identifier(cfg.postgres_database)))
            for _ in range(20):
                try:
                    assert database.healthy()
                    break
                except (PoolTimeout, psycopg.OperationalError):
                    sleep(0.1)
            assert UserRepository(database).authenticate(user['username'],'p5-test-password')['user_id'] == user['user_id']
            worker._heartbeat()
            assert CoordinationRepository(database).worker_status('worker:consumer')['owner'] == worker.owner
            with database.connect() as connection:
                assert connection.execute('SELECT COUNT(*) AS n FROM users').fetchone()['n'] == 1
            app.state.runtime.worker_status_reader._next_read = 0
            assert client.get('/api/v1/health').status_code == 200
    finally:
        try:
            worker.stop()
        finally:
            runtime.close()


def test_expired_snapshot_cleanup_does_not_wait_on_another_line_publication(postgres_state):
    database, _, _ = postgres_state
    now = datetime.now(timezone.utc)
    repository = ReportSnapshotRepository(database)
    key = ReportKey('other-line','page:daily','2026-01-01','2026-01-01',{},'source')
    old = ReportSnapshot(key,{'count':1},fingerprint({'count':1}),now,now,now-timedelta(days=31))
    # Save an old timestamp directly because normal save immediately prunes it.
    with database.connect() as connection:
        connection.execute('''INSERT INTO report_snapshots
            (line_id,report_type,period_start,period_end,query_fingerprint,source_fingerprint,
             snapshot_schema_version,data_version,data_as_of,refreshed_at,expires_at,payload)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (*key.values,old.data_version,now.isoformat(),now.isoformat(),old.expires_at.isoformat(),json.dumps(old.payload)))
    with ThreadPoolExecutor(1) as executor:
        with database.connect() as connection:
            connection.execute("SELECT * FROM report_snapshots WHERE line_id='other-line' FOR UPDATE")
            live_key = replace(key,line_id='live-line')
            saved = executor.submit(repository.save,ReportSnapshot(live_key,old.payload,old.data_version,now,now,now+timedelta(minutes=1)))
            saved.result(timeout=2)
            assert repository.get(live_key).payload == old.payload
    repository.save(ReportSnapshot(live_key,old.payload,old.data_version,now,now,now+timedelta(minutes=1)))
    assert repository.get(key) is None


def test_alarm_renewal_thread_inherits_worker_execution_fence(postgres_state, monkeypatch, caplog):
    from threading import Event
    from types import SimpleNamespace
    from app.modules.alarms.repository import AlarmRepository
    from app.modules.alarms.monitoring import AlarmMonitorService
    database, _, _ = postgres_state
    alarms = AlarmRepository(database,machine_no='Cutter01',source_name='renewal-fence')
    alarms.initialize()
    owner = CoordinationRepository(database).acquire('worker:consumer',ttl=0.3)
    from tests.sql_capacity_fixtures import wait_until

    observed = Event()

    def fetch_by_ids(ids):
        wait_until(lambda: any(record.threadName == 'alarm-lease-renewal' and
                               record.exc_info and isinstance(record.exc_info[1], ExecutionLeaseLost)
                               for record in caplog.records))
        observed.set()
        raise TimeoutError('external read interrupted after lease loss')

    source = SimpleNamespace(fetch_by_ids=fetch_by_ids)
    service = AlarmMonitorService(postgres_state[1], alarms, source, object(), object())
    monkeypatch.setattr(service, 'LEASE_RENEW_SECONDS', 0.02)

    def run():
        with execution_scope(database,'worker:consumer',owner):
            service.run_once(datetime.now(timezone.utc))
    with ThreadPoolExecutor(1) as executor:
        result = executor.submit(run)
        with pytest.raises(ExecutionLeaseLost):
            result.result(timeout=3)
    assert observed.is_set()

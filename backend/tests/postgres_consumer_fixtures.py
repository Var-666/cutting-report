import json
from pathlib import Path
from dataclasses import replace
from app.deployment_configuration import DeploymentConfiguration
from tests.verified_role_fixtures import deployment_for_fixture, verified_deployment
from queue import Empty
from threading import Lock
from time import monotonic, sleep, time
from psycopg_pool import PoolTimeout
from app.database.coordination import CONSUMER_INSTANCE
from app.core.sql_capacity import sql_identity
from app.modules.reports.analysis.llm import llm_capacity
from app.modules.reports.pdf import PdfService
from app.modules.reports.generation.common import cutting_report_identity
from app.runtime.application import build_runtime
from app.worker import WorkerProcess


def verified_consumer_deployment(cfg):
    """Seed the final, offline fake-provider fixture in the parent, before spawning."""
    return verified_deployment(replace(cfg, llm_enabled=True, llm_base_url='https://offline.invalid/v1', llm_model='fixture-model',
                                       llm_api_key='fake-fixture-key'))


def fixture_process(kind, cfg, *, clock=None):
    from time import monotonic
    from app.scheduler import SchedulerProcess
    from app.automation_worker import AutomationProcess
    deployment = verified_deployment(cfg)
    role = {WorkerProcess:'worker', SchedulerProcess:'scheduler', AutomationProcess:'automation'}[kind]
    return kind(build_runtime(deployment, role=role, clock=clock or monotonic))


def schedule_round(process):
    with process.runtime.configuration_runtime.operation():
        process._schedule()


def handle_task(process, task):
    with process.runtime.configuration_runtime.operation():
        return process._handle(task)


def record_cutting_reads(monkeypatch, *, error=None):
    from app.database.sqlserver import SqlServerClient
    from app.core.sql_capacity import current_sql_identity

    calls = []

    def read(client, sql, parameters, *args, **kwargs):
        calls.append((current_sql_identity.get(), parameters))
        if error is not None:
            raise error
        return []

    def sets(*args, **kwargs):
        read(*args, **kwargs)
        return [[], []]

    monkeypatch.setattr(SqlServerClient, 'fetch_all', read)
    monkeypatch.setattr(SqlServerClient, 'fetch_result_sets', sets)
    return calls


def _save_metrics(path, item):
    path = Path(path)
    records = json.loads(path.read_text()) if path.exists() else []
    records.append(item)
    path.write_text(json.dumps(records, indent=2) + '\n')


def _stress_consumer(cfg, stopped, ready, go, release, events, results):
    from tests.analysis_fakes import worker_settings_with_fake_model

    worker_settings_with_fake_model(cfg)  # Installs only the child-local offline transport.
    deployment = deployment_for_fixture(cfg)
    # These bounds are intentionally varied by the stress test, not deployment settings.
    class StressDeployment(DeploymentConfiguration):
        postgres_pool_max_size = cfg.postgres_pool_max_size
        postgres_connect_timeout_seconds = cfg.postgres_connect_timeout_seconds

        def assemble(self, business, business_sources):
            # Keep the real verified business projection and pool. Only this test binary
            # uses tighter code-owned resource policies to drive reproducible contention.
            settings = super().assemble(business, business_sources)
            return replace(settings, sql_global_max_concurrent=cfg.sql_global_max_concurrent,
                           sqlserver_default_max_concurrent=cfg.sqlserver_default_max_concurrent,
                           sql_line_max_concurrent=cfg.sql_line_max_concurrent,
                           llm_max_concurrent=cfg.llm_max_concurrent)
    from dataclasses import fields
    deployment = StressDeployment(**{f.name:getattr(deployment, f.name) for f in fields(deployment)})
    runtime = build_runtime(deployment, role='worker')
    worker = WorkerProcess(runtime)
    assert worker.settings.llm_enabled and worker.settings.llm_model == 'fixture-model'
    # Keep the report execution slot shared with the bounded operation and analysis workload.
    phase_pdf = PdfService(max_waiters=14, coordination_path=worker.runtime.pdf_service.coordination_path)
    pool = worker.runtime.database.pool
    metrics = {'instance': CONSUMER_INSTANCE, 'pool_limit': cfg.postgres_pool_max_size,
               'peak_checked_out': 0, 'pool_timeouts': 0, 'getconn_max_seconds': 0,
               'heartbeat_max_seconds': 0, 'heartbeats': 0, 'loop_errors': 0}
    lock, in_use, backend_pids = Lock(), set(), set()
    getconn, putconn = pool.getconn, pool.putconn
    def get(timeout=None):
        started = monotonic()
        try:
            conn = getconn(timeout)
        except PoolTimeout:
            with lock:
                metrics['pool_timeouts'] += 1
            raise
        with lock:
            in_use.add(id(conn))
            backend_pids.add(conn.info.backend_pid)
            metrics['peak_checked_out'] = max(metrics['peak_checked_out'], len(in_use))
            metrics['getconn_max_seconds'] = max(metrics['getconn_max_seconds'], monotonic()-started)
        return conn
    def put(conn):
        with lock:
            in_use.remove(id(conn))
        putconn(conn)
    pool.getconn, pool.putconn = get, put
    def phase(task_id, line, delay=0):
        events.put(('task', 'start', time(), task_id, CONSUMER_INSTANCE, line))
        deadline = monotonic() + 60
        while not release.exists():
            assert monotonic() < deadline, 'external substitute release timed out'
            sleep(.03)
        sleep(delay)  # Pace arrivals below the existing bounded SQL waiting queue.
        context = worker.runtime.database_runtime.snapshot()
        source = context.database_sources.get(context.lines[line].config.source_key)
        with sql_identity(line), context.database_sources.capacity.slot(source):
            events.put(('sql', 'start', time(), task_id, CONSUMER_INSTANCE, line, source.id))
            sleep(.025)
            events.put(('sql', 'end', time(), task_id, CONSUMER_INSTANCE, line, source.id))
        with llm_capacity(worker.settings, worker.runtime.database):
            events.put(('model', 'start', time(), task_id, CONSUMER_INSTANCE, line))
            sleep(.015)
            events.put(('model', 'end', time(), task_id, CONSUMER_INSTANCE, line))
        with phase_pdf._render_slot():
            events.put(('pdf', 'start', time(), task_id, CONSUMER_INSTANCE, line))
            sleep(.01)
            events.put(('pdf', 'end', time(), task_id, CONSUMER_INSTANCE, line))
    # Wait at the externally observable start event, before any task takes a
    # snapshot lock or checks out a connection. Filters run outside handler locks.
    import logging
    from app.core.operations_logging import _context
    from app.database.sqlserver import SqlServerClient

    def hold_at_start(record):
        if not hasattr(record, 'operations_fields'):
            return True
        operation = _context.get()
        task_id = operation.get('task_id') or operation.get('report_id')
        if not task_id:
            return True
        line = operation['line_id']
        if 'duration_ms' in record.operations_fields:
            events.put(('task', 'end', time(), task_id, CONSUMER_INSTANCE, line))
            return True
        delay = 0
        if 'task_id' in operation:
            with runtime.database.connect() as conn:
                row = conn.execute("UPDATE background_tasks SET last_error='TEST_STAGE' WHERE task_id=%s RETURNING payload",
                                   (task_id,)).fetchone()
                delay = json.loads(row['payload']).get('arrival_delay', 0)
        phase(task_id, line, delay)
        if 'task_id' in operation:
            with runtime.database.connect() as conn:
                conn.execute('UPDATE background_tasks SET last_error=NULL WHERE task_id=%s', (task_id,))
        return True

    for name in ('app.worker', 'app.workers.report_worker'):
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        logger.addFilter(hold_at_start)
    SqlServerClient.fetch_all = lambda *_args, **_kwargs: []
    SqlServerClient.fetch_result_sets = lambda *_args, **_kwargs: [[], []]

    def observe_heartbeat(operation):
        before = worker._next_heartbeat
        started = monotonic()
        operation()
        if worker._next_heartbeat != before:
            metrics['heartbeat_max_seconds'] = max(metrics['heartbeat_max_seconds'], monotonic() - started)
            metrics['heartbeats'] += 1

    try:
        observe_heartbeat(worker.start)
        lines = worker.runtime.database_runtime.current_context.lines
        sources = {name: (line.settings.source_fingerprint, line.report_provider.source_identity(), cutting_report_identity(line.settings))
                   for name, line in lines.items() if line.config.enabled and line.config.type == 'cutting'}
        ready.put((CONSUMER_INSTANCE, worker.owner, sources))
        assert go.wait(20)
        while not stopped.is_set():
            try:
                observe_heartbeat(worker.tick)
            except Exception:
                metrics['loop_errors'] += 1
                raise
            stopped.wait(.1)
        # The report thread can still poll PostgreSQL after its last job completes.
        worker.report_worker.stop()
        assert not any(thread.is_alive() for thread in worker.report_worker._threads())
        with worker.runtime.database.connect() as conn:
            metrics['idle_in_transaction'] = conn.execute("SELECT count(*) AS n FROM pg_stat_activity WHERE pid=ANY(%s) AND state='idle in transaction' AND xact_start<clock_timestamp()-interval '1 second'", (list(backend_pids),)).fetchone()['n']
        metrics['backend_pids'] = sorted(backend_pids)
        metrics['checked_out_at_end'] = len(in_use)
        metrics['pool_stats'] = pool.get_stats()
    finally:
        try:
            worker.stop()
        finally:
            runtime.close()
            results.put(metrics)


def _drain(channel):
    items = []
    while True:
        try:
            items.append(channel.get_nowait())
        except Empty:
            return items


def stop_consumer(process, stopped):
    if process.is_alive():
        stopped.set()
    process.join(8)
    if process.is_alive():
        process.kill()
        process.join(5)

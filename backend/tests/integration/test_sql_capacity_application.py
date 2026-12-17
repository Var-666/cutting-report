"""Offline SQL boundary/load checks: real lock files, blocking driver substitutes."""


from tests.postgres_consumer_fixtures import fixture_process
from tests.verified_role_fixtures import verified_deployment
from tests.web_fixtures import embedded_app, replace_database_services, request_for
from tests.runtime_factories import make_device_runtime, make_pipeline_stub
from tests.postgres_fixtures import state_settings
import asyncio
from dataclasses import replace
from threading import Event
from time import monotonic
from types import SimpleNamespace
import sys
import anyio
import pytest
from app.core.sql_capacity import SqlCapacityError, sql_identity
from app.core.report_deadline import operation_deadline, ReportOperationTimeout
from app.core.request_cancellation import bind_request_id, reset_request_id, sql_request_cancellations, SqlRequestCancelled
from tests.line_fixtures import configuration


from tests.sql_capacity_fixtures import OdbcConnection
from tests.sql_capacity_fixtures import capacity
from tests.sql_capacity_fixtures import source
from tests.sql_capacity_fixtures import usage


def test_http_burst_queues_before_threads_and_other_lines_and_snapshots_still_run(tmp_path, monkeypatch):
    from app.api import workloads
    resource = capacity(tmp_path)
    resource.register_sources([source('a'), source('b')])
    pool = workloads.RequestWorkload(4, 'SQL test', max_waiters=32, sql_capacity=resource)
    local = workloads.RequestWorkload(1, 'SQLite test', max_waiters=1)
    entered, release = Event(), Event()
    def slow():
        entered.set()
        assert release.wait(3)
        return 1
    async def exercise():
        with sql_identity('line-a', 'a'):
            tasks = [asyncio.create_task(pool.run_sync(slow)) for _ in range(20)]
        try:
            with anyio.fail_after(2):
                while not entered.is_set() or len(pool._queue) != 19: await anyio.sleep(.005)
            assert pool._threads.borrowed_tokens == 1
            assert await local.run_sync(lambda: 'cached') == 'cached'
            with sql_identity('line-b', 'b'):
                with anyio.fail_after(.5): assert await pool.run_sync(lambda: 'independent') == 'independent'
        finally: release.set()
        assert await asyncio.gather(*tasks) == [1] * 20
        assert pool.status()['executing'] == pool.status()['waiting'] == 0
    anyio.run(exercise)


def test_http_and_sql_waiting_share_one_admission_deadline(tmp_path):
    from app.api.workloads import RequestWorkload
    resource = capacity(tmp_path)
    config = source(sql_max_concurrent=1)
    resource.register_sources([config])
    pool = RequestWorkload(1, 'two stages', max_waiters=2, queue_timeout_seconds=.3)
    entered, release = Event(), Event()
    def blocker():
        entered.set()
        assert release.wait(3)
    def query():
        with resource.slot(config): pass
    async def exercise():
        first = asyncio.create_task(pool.run_sync(blocker))
        with anyio.fail_after(1):
            while not entered.is_set(): await anyio.sleep(.005)
        started = monotonic()
        waiting = asyncio.create_task(pool.run_sync(query))
        await anyio.sleep(.2)
        release.set()
        with pytest.raises(SqlCapacityError) as failure:
            await waiting
        assert failure.value.reason == 'queue_timeout'
        assert monotonic() - started < .45
        await first
    with resource.slot(config): anyio.run(exercise)
    assert usage(resource)['waiting'] == 0


@pytest.mark.parametrize('cancellation', ['disconnect', 'scope'])
def test_http_disconnect_and_cancel_scope_release_a_database_waiter(tmp_path, cancellation):
    from fastapi import Request
    from app.api.workloads import RequestWorkload
    resource = capacity(tmp_path)
    config = source(sql_max_concurrent=1)
    resource.register_sources([config])
    pool = RequestWorkload(1, 'cancellable SQL', max_waiters=1)
    request_id = sql_request_cancellations.activate('disconnect-test')
    gone = Event()
    async def receive():
        return {'type': 'http.disconnect'} if gone.is_set() else {'type': 'http.request', 'body': b'', 'more_body': False}
    request = Request({'type': 'http', 'method': 'GET', 'path': '/', 'headers': []}, receive)
    scopes = []
    def query():
        with resource.slot(config): pass
    async def exercise():
        token = bind_request_id(request_id)
        async def call():
            with anyio.CancelScope() as scope:
                scopes.append(scope)
                if cancellation == 'disconnect':
                    with pytest.raises(SqlRequestCancelled): await pool.run_sync(query, _request=request)
                else:
                    await pool.run_sync(query)
        try:
            async with anyio.create_task_group() as group:
                group.start_soon(call)
                with anyio.fail_after(1):
                    while usage(resource)['waiting'] != 1: await anyio.sleep(.005)
                if cancellation == 'disconnect': gone.set()
                else: scopes[0].cancel()
                with anyio.fail_after(.5):
                    while usage(resource)['waiting']: await anyio.sleep(.005)
            assert pool.status()['executing'] == 0
        finally: reset_request_id(token)
    try:
        with resource.slot(config): anyio.run(exercise)
    finally: sql_request_cancellations.finish(request_id)


def test_source_quota_save_is_cold_and_preserves_clients_and_existing_data_identity(postgres_state, tmp_path):
    from hashlib import sha256
    import json
    from app.models.database_sources import DatabaseSourceRequest
    from app.runtime.application import build_runtime
    from app.runtime.database import database_context
    from psycopg import OperationalError
    runtime = build_runtime(verified_deployment(state_settings(configuration(tmp_path, real=True),postgres_state)), role='web')
    before = runtime.database_runtime.current_context
    key = 'cutting-production'
    config = before.database_sources.get(key)
    # The exact P1/P2 serialization, before the quota field existed.
    legacy_json = json.dumps([{**config.model_dump(mode='json', exclude={'password', 'sql_max_concurrent'}),
                             'password': config.password.get_secret_value()}], ensure_ascii=False)
    expected = sha256(legacy_json.encode()).hexdigest()
    assert before.database_sources.fingerprint(key) == expected
    before_client = before.database_sources.client(key)
    runtime.configuration_writer.save_source(DatabaseSourceRequest.model_validate({**config.model_dump(), 'sql_max_concurrent': 1}), updated_by='test-user')
    runtime.configuration_runtime.poll()
    fresh = runtime.database_runtime.current_context
    assert fresh.database_sources.fingerprint(key) == expected
    assert fresh.database_sources.client(key) is before_client
    assert fresh.lines['Cutter01'] is before.lines['Cutter01']
    stat = next(item for item in fresh.database_sources.capacity.status(fresh.database_sources.configs())['items'] if item['resource'] == key)
    assert stat['execution_capacity'] == 6 and stat['configured_capacity'] == 1 and stat['restart_required']
    report = runtime.configuration_diagnostics.report({'state': 'missing'})
    row = next(item for item in report['items'] if item['key'] == 'DATABASE_SOURCES_JSON')
    assert row['restart_required'] and row['processes']['web']['status'] == 'pending'
    restarted = build_runtime(verified_deployment(state_settings(fresh.settings,postgres_state)), role='web')
    assert restarted.database_runtime.current_context.database_sources.capacity.source_limit(key) == 1
    from tests.postgres_fixtures import reject_write
    new = DatabaseSourceRequest.model_validate({**config.model_dump(), 'id': 'not-published', 'sql_max_concurrent': 1})
    with reject_write(postgres_state, 'business_configuration'), pytest.raises(OperationalError):
        runtime.configuration_writer.save_source(new, create=True, updated_by='test-user')
    assert fresh.database_sources.capacity.source_limit('not-published') == 6


@pytest.mark.parametrize('failure', ['queue_timeout', 'operation_timeout'])
def test_http_reports_busy_sql_with_instance_identity_and_exposes_only_process_statistics(postgres_state, tmp_path, monkeypatch, failure):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from tests.web_fixtures import configure_web
    from app.api.auth import require_admin
    from app.database.source_registry import DatabaseSourceRegistry, source_configs_json
    from app.runtime.application import build_runtime
    from app.runtime.database import database_context
    cfg = configuration(tmp_path, real=True, sql_queue_timeout_seconds=.05)
    configs = DatabaseSourceRegistry.from_json(cfg.database_sources_json).configs()
    configs[0] = configs[0].model_copy(update={'sql_max_concurrent': 1})
    cfg = state_settings(replace(cfg, database_sources_json=source_configs_json(configs)), postgres_state)
    runtime = build_runtime(verified_deployment(cfg), role='web')
    context = runtime.database_runtime.current_context
    app = create_app(verified_deployment(cfg))
    configure_web(app, cfg)
    if failure == 'operation_timeout':
        @app.middleware('http')
        async def short_outer_deadline(request, call_next):
            if request.headers.get('X-Test-Short-Deadline'):
                with operation_deadline(.02):
                    return await call_next(request)
            return await call_next(request)
    resource = context.database_sources.capacity
    config = context.database_sources.get('cutting-production')
    monkeypatch.setattr(app.state, 'runtime', runtime, raising=False)
    monkeypatch.setitem(app.dependency_overrides, require_admin, lambda: {'role': 'admin'})
    class Cursor:
        description = [('task_id',)]
        def execute(self, *args):
            assert any(item['resource'] == 'Cutter01' and item['executing'] == 1 for item in resource.status()['items'])
        def fetchall(self): return []
        def close(self): pass
        def cancel(self): pass
    class Connection:
        def cursor(self): return Cursor()
        def close(self): pass
    monkeypatch.setitem(sys.modules, 'pyodbc', SimpleNamespace(connect=lambda *a, **kw: Connection()))
    client = TestClient(app)
    body = {'dataset': 'equipment', 'report_date': '2026-11-03', 'limit': 10}
    with resource.slot(config):
        blocked = client.post('/api/v1/database/preview?device_id=Cutter01', json=body,
                              headers={'X-Test-Short-Deadline': '1'})
    if failure == 'operation_timeout':
        assert blocked.status_code == 504 and blocked.json()['error']['code'] == 'OPERATION_TIMEOUT'
    else:
        assert blocked.status_code == 503 and blocked.headers['X-SQL-Resource-Error'] == 'queue_timeout'
    assert client.post('/api/v1/database/preview?device_id=Cutter01', json=body).status_code == 200
    status = client.get('/api/v1/database/resources')
    assert status.status_code == 200
    assert status.json()['data']['web']['scope'] == 'process'
    assert status.json()['data']['worker'] is None
    assert 'cutting-private' not in status.text and 'cutting.test' not in status.text


def test_shared_hr_pdm_and_dispatch_queries_never_borrow_a_selected_line_identity():
    from app.core.sql_capacity import current_sql_identity
    from app.database.hr import HrRepository
    from app.modules.pdm.repository import SqlServerPdmRepository
    from app.modules.dispatch.magic_box_repository import MagicBoxConfigRepository
    from tests.line_fixtures import cutting_settings
    seen = []
    client = SimpleNamespace(fetch_all=lambda *args: seen.append(current_sql_identity.get().line_id) or [])
    cfg = cutting_settings()
    with sql_identity('Cutter01', 'cutting-production'):
        HrRepository(client).search_people('test', 1)
        SqlServerPdmRepository(cfg, client=client)._fetch_all('SELECT 1', ())
        MagicBoxConfigRepository(client).configuration_rows()
    assert seen == [None, None, None]


def test_worker_and_automation_share_web_quota_and_retry_without_losing_task(postgres_state, tmp_path, monkeypatch):
    from datetime import datetime
    from app.database.source_registry import DatabaseSourceRegistry, source_configs_json
    from app.runtime.application import build_runtime
    from app.runtime.database import database_context
    from app.worker import WorkerProcess
    cfg = configuration(tmp_path, real=True, sql_queue_timeout_seconds=.05)
    configs = DatabaseSourceRegistry.from_json(cfg.database_sources_json).configs()
    configs[0] = configs[0].model_copy(update={'sql_max_concurrent': 1})
    cfg = replace(cfg, database_sources_json=source_configs_json(configs))
    web = build_runtime(verified_deployment(state_settings(cfg,postgres_state)), role='web')
    worker = fixture_process(WorkerProcess, state_settings(cfg,postgres_state))
    worker.owner = worker.repository.acquire('worker:consumer', ttl=30)
    context = worker.runtime.database_runtime.current_context
    resource = context.database_sources.capacity
    line = context.lines['Cutter01']
    device = line.cutting()

    class EmptySource(OdbcConnection):
        def fetchall(self):
            return []

    connections = []
    def connect(*args, **kwargs):
        assert usage(resource, 'line')['resource'] == 'Cutter01'
        connection = EmptySource(resource)
        connections.append(connection)
        return connection
    monkeypatch.setitem(sys.modules, 'pyodbc', SimpleNamespace(connect=connect))
    now = datetime.fromisoformat('2026-11-03T10:00:00+08:00')
    user = worker.runtime.users.create_user(username='workshop-admin', display_name='test',
        password='test-password', role='admin', now=now.isoformat())
    run = dict(report_date='2026-11-03', created_by_id=user['user_id'], created_by_name=user['display_name'])
    worker.repository.enqueue('current_refresh', 'Cutter01', {'source_fingerprint': line.settings.source_fingerprint, 'date': '2026-11-04'})
    task = worker.repository.claim_task(worker.owner, analysis=False)
    try:
        web_context = web.database_runtime.current_context
        with web_context.database_sources.capacity.slot(web_context.database_sources.get('cutting-production')):
            with worker.scope():
                worker._execute(task)
                worker._flush_completions()
            with pytest.raises(SqlCapacityError):
                worker.runtime.automation_service._ensure_workshop_report(run, now, device)
        assert not connections and device.workshop.get_daily_report(run['report_date']) is None
        assert worker.repository.task_counts() == {'deferred': 1}
        with worker.repository.connect() as connection:
            row = connection.execute('SELECT last_error,next_attempt,updated_at FROM background_tasks').fetchone()
            assert row['last_error'] == 'SqlCapacityError' and row['next_attempt'] > row['updated_at']
            connection.execute('UPDATE background_tasks SET next_attempt=0')
        worker.repository.admit_deferred()
        retry = worker.repository.claim_task(worker.owner, analysis=False)
        assert retry['task_id'] == task['task_id'] and retry['attempts'] == 2
        with worker.scope():
            worker._execute(retry)
            worker._flush_completions()
        worker_reads = len(connections)
        worker.runtime.automation_service._ensure_workshop_report(run, now, device)
        assert worker.repository.task_counts() == {'completed': 1}
        assert 0 < worker_reads < len(connections) and all(connection.closed for connection in connections)
        assert device.workshop.get_daily_report(run['report_date']) is not None
        assert usage(resource)['executing'] == usage(resource)['waiting'] == 0
    finally:
        worker.stop()
        web.close()


def test_unsaved_probe_ids_share_fixed_slots_without_polluting_source_registration(tmp_path):
    resource = capacity(tmp_path)
    for index in range(20):
        config = source(f'unsaved-{index}')
        with resource.slot(config, probe=True): pass
        assert not resource.knows_source(config.id)
    assert {row['resource'] for row in resource.status()['items']} == {'sql', 'probe:sqlserver'}
    assert len(list(resource.directory.glob('*.lock'))) == 2
    for key in ('one', 'two'):
        with resource.slot(source(key)): pass
    assert resource.knows_source('one') and resource.knows_source('two')


@pytest.mark.parametrize('boundary', ['equipment', 'leadership', 'energy_tasks', 'energy_range', 'energy_monthly_range'])
@pytest.mark.parametrize('error', [SqlRequestCancelled('cancelled'), SqlCapacityError('queue_full'), ReportOperationTimeout('deadline')])
def test_report_boundaries_preserve_cancellation_capacity_and_total_timeout(boundary, error):
    from datetime import date
    from app.modules.energy import routes as energy
    from app.modules.cutting import equipment_routes as equipment, leadership_routes as leadership
    from tests.line_fixtures import as_line_services, cutting_settings
    def fail(*args, **kwargs): raise error
    from app.modules.cutting.service import QueryService
    from app.modules.cutting.range_reports import RangeReportService
    from app.modules.energy.periods import EnergyPeriodService
    settings = cutting_settings(data_source_mode='sqlserver')
    query = QueryService(settings, client=SimpleNamespace(fetch_all=fail))
    energy_service = EnergyPeriodService(settings, SimpleNamespace(list_month=lambda *_: []), query_service=query)
    device = make_device_runtime(settings=settings, report_provider=SimpleNamespace(snapshot_service=None),
        pipeline=make_pipeline_stub(query_service=query, energy_period_service=energy_service,
                                    range_service=RangeReportService(settings, query, None, energy_service)))
    day = date(2026, 11, 3)
    handler, args = {
        'equipment': (equipment.get_equipment_report, dict(report_date=day, refresh=False)),
        'leadership': (leadership.get_leadership_report, dict(report_month=None, start_date=day, end_date=day, refresh=False)),
        'energy_tasks': (energy.get_task_energy_day, dict(report_date=day, refresh=False)),
        'energy_range': (energy.get_energy_range, dict(start_date=day, end_date=day, refresh=False)),
        'energy_monthly_range': (energy.get_energy_monthly_range, dict(start_date=day, end_date=day)),
    }[boundary]
    app = embedded_app(settings)
    replace_database_services(app, lines=as_line_services({'Cutter01': device}))
    request = request_for(app, params={'device_id': 'Cutter01'})
    with pytest.raises(type(error)) as caught:
        handler(request, **args)
    assert caught.value is error

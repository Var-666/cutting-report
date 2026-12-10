import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.responses import Response
from fastapi.testclient import TestClient

from app.api.auth import require_user
from app.core.operations_logging import configured_logging, event
from app.models.operations import IncidentFilters, LogFilters
from tests.verified_role_fixtures import build_domain_runtime
from app.services.operations_log_query import OperationsLogQuery
from tests.web_fixtures import embedded_app


def test_snapshot_task_logs_identify_the_report_and_device(tmp_path, postgres_state):
    from dataclasses import replace

    from app.worker import WorkerProcess
    from tests.web_fixtures import FixedDatabaseRuntime

    _, cfg, _ = postgres_state
    runtime = build_domain_runtime(cfg, role='worker')
    context = runtime.database_runtime.current_context
    cutter = context.lines['Cutter01']
    provider = cutter.cutting().report_provider
    assembled = replace(runtime, database_runtime=FixedDatabaseRuntime(replace(context, lines={'cut-a': cutter})))
    worker = WorkerProcess(cfg, runtime=assembled)
    task = dict(kind='report_snapshot_refresh', device_id='cut-a', task_id='snapshot-a',
                created_at=datetime.now(UTC).timestamp(), payload={
                    'report_type': 'energy:tasks', 'query': {'report_date': '2026-11-20'},
                    'source_fingerprint': provider.source_identity(),
                })
    try:
        with configured_logging(tmp_path, 'worker', 'consumer-a'):
            worker._execute(task)
    finally:
        runtime.close()
    rows = OperationsLogQuery(tmp_path, 14).query(LogFilters(task_id='snapshot-a'))['items']
    assert {row['message'] for row in rows} == {'后台任务开始', '后台任务完成'}
    assert {(row['line_id'], row['stage']) for row in rows} == {('cut-a', 'energy:tasks')}
    assert list(worker._completed) == [(task, None)]


@pytest.mark.parametrize(('model_enabled', 'expected'), [(False, 'AnalysisDisabled'), (True, 'LlmRequestTimeout')])
def test_analysis_logs_keep_a_safe_cause_after_http_mapping(tmp_path, model_enabled, expected):
    from fastapi import HTTPException

    from app.config import Settings
    from app.modules.reports.analysis.execution import (
        AnalysisUnavailableError,
        analysis_operation,
    )
    from app.modules.reports.analysis.llm import LlmRequestTimeout

    settings = Settings(project_root=tmp_path, device_id='cut-a', llm_enabled=model_enabled)
    cause = AnalysisUnavailableError('private upstream detail')
    if model_enabled:
        cause.__cause__ = LlmRequestTimeout('private network detail')
    with configured_logging(tmp_path, 'web', 'web') as logs:
        with pytest.raises(HTTPException), analysis_operation(settings, 'workshop', '2026-11-20'):
            raise HTTPException(status_code=503) from cause
        incident = logs.incidents.get_nowait()
    assert (incident['line_id'], incident['stage'], incident['error_type']) == ('cut-a', 'workshop', expected)
    assert 'private' not in json.dumps(incident)


def test_web_repeated_transient_failures_become_incidents(tmp_path, monkeypatch):
    from app.main import request_id_middleware
    from app.services import operations_service

    web = embedded_app()
    operations = operations_service.OperationsService(
        SimpleNamespace(logs_dir=tmp_path, operations_log_retention_days=14), None, None, None, None, None, 'web',
    )
    web.state.runtime.operations = operations
    web.middleware('http')(request_id_middleware)
    status = 503
    now = 100.0
    monkeypatch.setattr(operations_service, 'monotonic', lambda: now)

    @web.get('/api/v1/probe')
    def probe():
        return Response(status_code=status)

    @web.get('/api/v1/other')
    def other():
        return Response(status_code=503)

    with configured_logging(tmp_path, 'web', 'web') as logs, TestClient(web) as client:
        assert client.get('/api/v1/probe').status_code == 503
        assert client.get('/api/v1/probe').status_code == 503
        assert client.get('/api/v1/other').status_code == 503
        assert logs.incidents.empty()
        status = 200
        assert client.get('/api/v1/probe').status_code == 200
        status = 504
        assert client.get('/api/v1/probe').status_code == 504
        assert client.get('/api/v1/probe').status_code == 504
        now += 61
        assert client.get('/api/v1/probe').status_code == 504
        assert client.get('/api/v1/probe').status_code == 504
        assert logs.incidents.empty()
        response = client.get('/api/v1/probe')
        assert response.status_code == 504
        incident = logs.incidents.get_nowait()
        assert incident['error_code'] == 'HTTP_TIMEOUT'
        assert incident['resource_id'] == 'probe'
        assert incident['stage'] == 'probe'
        assert incident['request_id'] == response.headers['X-Request-ID']


def test_workshop_conflicts_stay_expected_and_server_failures_are_correlated(tmp_path, postgres_state):
    from dataclasses import replace

    from app import main
    from app.database.postgres import PostgresDatabase
    from app.models.domain import WorkshopRecord
    from app.modules.cutting import workshop_routes as workshop
    from tests.web_fixtures import FixedDatabaseRuntime

    _, cfg, migrator = postgres_state
    runtime = build_domain_runtime(cfg, role='web')
    context = runtime.database_runtime.current_context
    original_line = context.lines['Cutter01']
    line = replace(original_line, config=original_line.config.model_copy(update={'id': 'cut-a', 'source_key': 'source-a'}))
    now = '2026-11-17T08:00:00+08:00'
    admin = runtime.users.bootstrap_admin(
        username='fixture-admin', display_name='Fixture', password='test-only-password', now=now,
    )
    line.cutting().workshop.create_daily_report(
        report_date='2026-11-17', source_mode='demo',
        records=[WorkshopRecord('operation-fixture', 'A001', 'A001', None, None, None, None, None)],
        user=admin, now=now,
    )
    from starlette.middleware import Middleware
    from starlette.middleware.base import BaseHTTPMiddleware
    web = embedded_app(cfg, middleware=[Middleware(BaseHTTPMiddleware, dispatch=main.request_id_middleware)])
    from tests.runtime_factories import FixedPublications
    web.state.runtime = replace(runtime, database_runtime=FixedDatabaseRuntime(replace(context, lines={'cut-a': line})))
    web.state.runtime.configuration_runtime = FixedPublications(web.state.runtime)
    from types import SimpleNamespace
    web.state.runtime.automation_runtime = SimpleNamespace(snapshot=lambda: (context.settings, 1))
    web.add_exception_handler(Exception, main.unexpected_error_handler)
    web.include_router(workshop.router)
    web.dependency_overrides[require_user] = lambda: {'role': 'worker', 'user_id': 'worker', 'display_name': 'Worker'}
    secret = 'private-database-password'
    endpoint = '/api/v1/workshop/tasks/operation-fixture/confirm?device_id=cut-a'
    body = {'report_date': '2026-11-17', 'snapshot_revision': 2}
    failures = []
    try:
        with configured_logging(tmp_path, 'web', 'web') as logs, TestClient(web, raise_server_exceptions=False) as client:
            assert client.post(endpoint, json=body).status_code == 409
            assert logs.incidents.empty()
            with PostgresDatabase(migrator) as schema, schema.connect() as connection:
                connection.execute("ALTER TABLE workshop_report_items RENAME TO test_unavailable_report_items")
                connection.execute("""
                    CREATE FUNCTION test_fail_workshop_read() RETURNS boolean LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'PASSWORD=private-database-password'; END;
                    $$
                """)
                connection.execute("""
                    CREATE VIEW workshop_report_items AS
                    SELECT * FROM test_unavailable_report_items WHERE test_fail_workshop_read()
                """)
                connection.execute("GRANT SELECT ON workshop_report_items TO cutting_app")
            response_after_route = client.post(endpoint, json=body)
            del web.state.runtime
            response_before_route = client.post(endpoint, json=body, headers={'X-Production-Line': 'cut-a'})
            for response in (response_after_route, response_before_route):
                assert response.status_code == 500 and secret not in response.text
                request_id = response.headers['X-Request-ID']
                assert response.json()['request_id'] == request_id and request_id.startswith('req_')
                incident = logs.incidents.get_nowait()
                assert incident['request_id'] == request_id and incident['error_code'] == 'INTERNAL_ERROR'
                assert secret not in json.dumps(incident)
                failures.append(incident)
            assert logs.incidents.empty()
    finally:
        runtime.close()

    assert (failures[0]['resource_id'], failures[0]['line_id'], failures[0]['source_id']) == ('confirm_task', 'cut-a', 'source-a')
    assert failures[0]['stage'] == 'workshop'
    assert 'resource_id' not in failures[1]
    for incident in failures:
        row, = OperationsLogQuery(tmp_path, 14).query(LogFilters(request_id=incident['request_id']))['items']
        assert row['id'] == incident['id']


def reject_incident_writes(migrator, error_code):
    from psycopg import sql

    from app.database.postgres import PostgresDatabase

    with PostgresDatabase(migrator) as schema, schema.connect() as connection:
        connection.execute("CREATE SEQUENCE test_incident_writes")
        connection.execute("GRANT SELECT, USAGE ON test_incident_writes TO cutting_app")
        connection.execute(sql.SQL("""
            CREATE FUNCTION test_incident_write() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.error_code IN ({}, 'SECOND_BATCH') THEN
                    PERFORM nextval('test_incident_writes');
                END IF;
                IF NEW.error_code = {} THEN
                    RAISE EXCEPTION 'DSN=private-postgres-dsn';
                END IF;
                RETURN NEW;
            END;
            $$
        """).format(sql.Literal(error_code), sql.Literal(error_code)))
        connection.execute("""
            CREATE TRIGGER test_incident_write BEFORE INSERT ON system_incidents
            FOR EACH ROW EXECUTE FUNCTION test_incident_write()
        """)


def incident_write_attempts(database):
    with database.connect() as connection:
        return connection.execute("SELECT CASE WHEN is_called THEN last_value ELSE 0 END AS n FROM test_incident_writes").fetchone()['n']


def test_event_persistence_failure_leaves_local_logs_without_recursive_events(tmp_path, postgres_state):
    from app.services.operations_service import OperationsCollector

    database, cfg, migrator = postgres_state
    runtime = build_domain_runtime(cfg, role='worker')
    logger = logging.getLogger('app.test_operations')
    try:
        reject_incident_writes(migrator, 'TEST_OUTAGE')
        with configured_logging(tmp_path, 'worker', 'fixture') as logs:
            event(logger, logging.ERROR, '记录测试故障', error_code='TEST_OUTAGE', incident=True)
            with OperationsCollector(runtime.operations, logs):
                pass
            assert 1 <= incident_write_attempts(database) <= 2
            assert logs.incidents.empty()
    finally:
        runtime.close()
    rows = OperationsLogQuery(tmp_path, 14).query(LogFilters())['items']
    assert {row.get('error_code') for row in rows} >= {'TEST_OUTAGE', 'OPERATIONS_WRITE_FAILED'}
    assert 'private-postgres-dsn' not in json.dumps(rows)


def test_event_retry_does_not_prevent_health_sampling(tmp_path, postgres_state, monkeypatch):
    from app.services import operations_service

    database, cfg, migrator = postgres_state
    runtime = build_domain_runtime(cfg, role='web')
    collector_type = operations_service.OperationsCollector
    samples = []
    clock = [30.0]
    base = int(datetime.now(UTC).timestamp()) // 30 * 30
    monkeypatch.setattr(operations_service, 'monotonic', lambda: clock[0])
    logger = logging.getLogger('app.test_operations')

    class CollectorClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(base + clock[0], tz=tz)

    monkeypatch.setattr(operations_service, 'datetime', CollectorClock)
    try:
        reject_incident_writes(migrator, 'FIRST_BATCH')
        with configured_logging(tmp_path, 'web', 'fixture') as logs:
            event(logger, logging.ERROR, '第一批写入失败', error_code='FIRST_BATCH', incident=True)
            collector = collector_type(runtime.operations, logs)

            def advance(_):
                with database.connect() as connection:
                    cycle = connection.execute("SELECT bucket FROM operations_samples WHERE sample_key = 'cycle'").fetchone()
                samples.append(cycle['bucket'] * 30 - base)
                assert clock[0] <= 120
                clock[0] += 30
                attempts = incident_write_attempts(database)
                if attempts == collector_type.BATCH_ATTEMPTS:
                    event(logger, logging.ERROR, '下一批可写入', error_code='SECOND_BATCH', incident=True)
                elif attempts > collector_type.BATCH_ATTEMPTS:
                    collector.stop_event.set()

            monkeypatch.setattr(collector.stop_event, 'wait', advance)
            collector._run()
        assert incident_write_attempts(database) == collector_type.BATCH_ATTEMPTS + 1
        assert len(runtime.operations.repository.list(IncidentFilters(error_code='SECOND_BATCH'))['items']) == 1
        assert runtime.operations.repository.list(IncidentFilters(error_code='FIRST_BATCH'))['items'] == []
        assert samples == [30.0, 60.0, 90.0, 120.0]
        assert runtime.coordination.worker_status('web')['state'] == 'stopped'
    finally:
        runtime.close()
    rows = OperationsLogQuery(tmp_path, 14).query(LogFilters())['items']
    assert sum(row.get('error_code') == 'OPERATIONS_BATCH_DROPPED' for row in rows) == 1

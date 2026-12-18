import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.api.auth import require_user
from app.core.operations_logging import configured_logging
from tests.verified_role_fixtures import build_domain_runtime
from tests.log_fixtures import log_records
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
    worker = WorkerProcess(assembled)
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
    rows = log_records(tmp_path, task_id='snapshot-a')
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
    with configured_logging(tmp_path, 'web', 'web'):
        with pytest.raises(HTTPException), analysis_operation(settings, 'workshop', '2026-11-20'):
            raise HTTPException(status_code=503) from cause
    incident, = log_records(tmp_path, stage='workshop')
    assert (incident['line_id'], incident['stage'], incident['error_type']) == ('cut-a', 'workshop', expected)
    assert 'private' not in json.dumps(incident)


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
    request_ids = []
    try:
        with configured_logging(tmp_path, 'web', 'web'), TestClient(web, raise_server_exceptions=False) as client:
            assert client.post(endpoint, json=body).status_code == 409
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
                request_ids.append(request_id)
    finally:
        runtime.close()

    failures = log_records(tmp_path, error_code='INTERNAL_ERROR')
    assert [row['request_id'] for row in failures] == request_ids
    assert secret not in json.dumps(failures)
    assert (failures[0]['resource_id'], failures[0]['line_id'], failures[0]['source_id']) == ('confirm_task', 'cut-a', 'source-a')
    assert failures[0]['stage'] == 'workshop'
    assert 'resource_id' not in failures[1]

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

from app.api.auth import require_user
from app.api.operations import router
from app.database.operations import OperationsRepository
from app.models.operations import IncidentFilters
from app.services.operations_log_query import OperationsLogQuery
from tests.web_fixtures import embedded_app


def test_incident_pagination_preserves_three_thousand_record_range_at_ten_rows(postgres_state):
    database, _, _ = postgres_state
    with database.connect() as connection:
        connection.execute("""
            INSERT INTO system_incidents (
                incident_id, fingerprint, error_code, level, component, role, message,
                context, first_seen_at, last_seen_at, occurrences
            )
            SELECT md5(id::text), id::text, 'FIXTURE', 'ERROR', 'fixture', 'web', 'Fixture event',
                   '{}'::jsonb, now(), now(), 1
            FROM generate_series(1, 2993) AS fixture(id)
        """)

    web = embedded_app()
    web.state.runtime.operations = SimpleNamespace(repository=OperationsRepository(database))
    web.dependency_overrides[require_user] = lambda: {'role': 'admin', 'user_id': 'admin'}
    web.include_router(router)

    @web.middleware('http')
    async def context(request: Request, call_next):
        request.state.request_id = 'test'
        return await call_next(request)

    with TestClient(web) as client:
        endpoint = '/api/v1/operations/incidents'
        result = client.get(endpoint, params={'page': 300, 'page_size': 10}).json()['data']
        assert (result['page'], result['page_size'], result['total']) == (300, 10, 2993)
        assert len(result['items']) == 3
        assert client.get(endpoint, params={'page': 301, 'page_size': 10}).status_code == 422
        assert client.get(endpoint, params={'page': 101, 'page_size': 30}).status_code == 422


def test_incident_minimum_error_level_filters_counts_and_pages(postgres_state):
    database, _, _ = postgres_state
    repository = OperationsRepository(database)
    now = datetime.now(UTC) - timedelta(minutes=1)
    repository.record([dict(timestamp=now, level=level, error_code='FILTER_TEST', component='fixture',
                            role='worker', resource_id=level, message='测试异常')
                       for level in ('WARNING', 'ERROR', 'CRITICAL')])
    web = embedded_app()
    web.state.runtime.operations = SimpleNamespace(repository=repository)
    web.include_router(router)
    @web.middleware('http')
    async def request_id(request: Request, call_next):
        request.state.request_id = 'web_filter_test'
        return await call_next(request)
    web.dependency_overrides[require_user] = lambda: {'role': 'admin', 'user_id': 'admin'}
    with TestClient(web) as client:
        url = '/api/v1/operations/incidents'
        pages = [client.get(url, params=dict(min_level='ERROR', page_size=1, page=page)) for page in (1, 2)]
        assert all(response.status_code == 200 for response in pages)
        results = [response.json()['data'] for response in pages]
        assert all(result['total'] == 2 for result in results)
        assert {result['items'][0]['level'] for result in results} == {'ERROR', 'CRITICAL'}
        assert client.get(url).json()['data']['total'] == 3
        assert client.get(url, params={'level': 'WARNING'}).json()['data']['total'] == 1
        assert client.get(url, params={'min_level': 'WARNING'}).status_code == 422


def test_incident_concurrency_confirmation_recovery_and_admin_routes(postgres_state):
    database, cfg, _ = postgres_state
    repository = OperationsRepository(database)
    now = datetime.now(UTC) - timedelta(minutes=4)
    item = dict(timestamp=now, level='ERROR', error_code='TASK_TEST', component='fixture', role='worker',
                resource_id='task-1', task_id='task-1', line_id='cut-a', message='后台任务执行失败')
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda i: repository.record([{**item, 'timestamp': now + timedelta(seconds=i)}]), range(8)))
    existing, = repository.list(IncidentFilters())['items']
    assert existing['occurrences'] == 8 and existing['context']['task_id'] == 'task-1'
    same = {**item, 'timestamp': now + timedelta(seconds=10)}
    repository.record([{**same, 'line_id': 'cut-b'}])
    assert repository.list(IncidentFilters())['total'] == 2

    service = SimpleNamespace(repository=repository, logs=OperationsLogQuery(cfg.logs_dir, 14))
    web = embedded_app()
    web.state.runtime.operations = service
    web.include_router(router)
    @web.middleware('http')
    async def context(request: Request, call_next):
        request.state.request_id = 'web_fixture'
        return await call_next(request)

    with TestClient(web) as client:
        notice = '/api/v1/operations/pending-notice'
        web.dependency_overrides[require_user] = lambda: {'role': 'worker', 'user_id': 'worker'}
        assert client.get('/api/v1/operations/logs').status_code == 403
        assert client.get('/api/v1/operations/incidents').status_code == 403
        assert client.get(notice).status_code == 403
        endpoint = f"/api/v1/operations/incidents/{existing['incident_id']}"
        assert client.post(endpoint + '/acknowledge', json={}).status_code == 403
        web.dependency_overrides[require_user] = lambda: {'role': 'admin', 'user_id': 'admin-1'}
        assert client.get('/api/v1/operations/logs').json()['data']['coverage_warnings']
        assert client.get('/api/v1/operations/logs?cursor=not-a-cursor').status_code == 422
        other, = client.get('/api/v1/operations/incidents?line_id=cut-b').json()['data']['items']
        pending = client.get(notice)
        assert pending.status_code == 200 and pending.headers['Cache-Control'] == 'no-store'
        assert pending.json()['data'] is True
        response = client.post(endpoint + '/acknowledge', json={'note': '正在排查'})
        assert response.status_code == 200, response.text
        assert response.json()['data']['status'] == 'acknowledged'
        assert response.json()['data']['recovered_at'] is None
        assert response.json()['data']['acknowledged_by'] == 'admin-1'
        assert client.post(endpoint + '/acknowledge', json={}).status_code == 409
        assert client.get(notice).json()['data'] is True
        assert client.post(f"/api/v1/operations/incidents/{other['incident_id']}/acknowledge", json={}).status_code == 200
        assert client.get(notice).json()['data'] is False

    after = now + timedelta(seconds=60)
    repository.observe([({**item, 'timestamp': after}, True, '完成真实任务')], [], [], after)
    assert repository.get(existing['incident_id'])['status'] == 'acknowledged'
    after += timedelta(seconds=30)
    repository.observe([({**item, 'timestamp': after}, True, '完成真实任务')], [], [], after)
    assert repository.get(existing['incident_id'])['status'] == 'recovered'
    repository.record([{**item, 'timestamp': after + timedelta(seconds=1)}])
    current, = repository.list(IncidentFilters(line_id='cut-a', status='open'))['items']
    assert current['incident_id'] != existing['incident_id'] and current['occurrences'] == 1
    repository.cleanup(datetime.now(UTC), 10)
    assert repository.get(existing['incident_id']) is None
    assert repository.get(current['incident_id']) is not None


def test_operations_repository_leaves_saturated_shared_pool_quickly(postgres_state):
    from contextlib import ExitStack
    from time import monotonic

    database, _, _ = postgres_state
    repo = OperationsRepository(database)
    with ExitStack() as leases:
        connections = [leases.enter_context(database.connect()) for _ in range(database.pool.max_size)]
        started = monotonic()
        with pytest.raises(PoolTimeout):
            repo.get('unknown')
        assert monotonic() - started < database.timeout / 2
        assert connections[0].execute('SELECT 1 AS available').fetchone()['available'] == 1
    assert repo.get('unknown') is None


def test_pool_wait_queue_rejection_is_a_service_unavailable_response(postgres_state):
    from contextlib import ExitStack
    from time import monotonic, sleep

    database, _, _ = postgres_state
    database.pool.max_waiting = 1
    web = embedded_app()
    web.state.runtime.operations = SimpleNamespace(repository=OperationsRepository(database))
    web.dependency_overrides[require_user] = lambda: {'role': 'admin', 'user_id': 'admin-1'}
    web.include_router(router)
    with ThreadPoolExecutor(max_workers=1) as executor, ExitStack() as held, TestClient(web) as client:
        for _ in range(database.pool.max_size):
            held.enter_context(database.connect())
        waiter = executor.submit(database.healthy)
        limit = monotonic() + 1
        while database.pool.get_stats()['requests_waiting'] == 0 and monotonic() < limit:
            sleep(0.01)
        assert database.pool.get_stats()['requests_waiting'] == 1
        response = client.get('/api/v1/operations/incidents/' + '0' * 32)
        held.close()
        assert waiter.result(timeout=2)
    assert response.status_code == 503
    assert response.json()['detail'] == '运维状态库暂不可用，请稍后重试'

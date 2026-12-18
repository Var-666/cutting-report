from dataclasses import replace

import pytest

from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.database.mysql import MySqlUnavailable
from app.modules.welding.contracts import WeldingDailyWait
from app.modules.reports.snapshots import ReportSnapshotService
from app.modules.welding.models import WeldingQuery
from tests.web_fixtures import database_services
from tests.welding_report_fixtures import api as api
from tests.welding_report_fixtures import (
    query,
    stub_welding_model,
    use_snapshot_storage,
)


@pytest.mark.parametrize('stage', ['pdf', 'html', 'analysis'])
def test_pdf_and_ai_release_welding_capacity_before_slow_processing(api, monkeypatch, stage):
    import asyncio
    from threading import Event

    import anyio
    import httpx

    from app.api.workloads import RequestWorkload
    from app.modules.reports.pdf import PdfService

    entered, release = Event(), Event()
    pool = api.app.state.workloads['query'] = RequestWorkload(1, '查询', max_waiters=2, queue_timeout_seconds=0.1)
    api.app.state.workloads['pdf'] = RequestWorkload(1, 'PDF')
    analysis_pool = api.app.state.workloads['analysis'] = RequestWorkload(1, '分析')
    instance = database_services(api.app).lines['welding'].service
    instance.settings = replace(instance.settings, llm_enabled=True, llm_base_url='http://model.test/v1')
    resource = instance.repository.client.capacity
    endpoint = '/api/v1/welding/jobs?start=2026-10-01&end=2026-10-31'
    version = api.get(endpoint).json()['data']['data_version']
    def slow():
        assert all(row['executing'] == row['waiting'] == 0 for row in resource.status()['items'])
        entered.set()
        assert release.wait(5)
    api.app.state.runtime.pdf_service = PdfService()

    def model(_):
        slow()
        return dict(overview='ok', features='ok', alerts='ok', suggestions='ok')
    stub_welding_model(monkeypatch, model)

    async def exercise():
        async with httpx.AsyncClient(headers={'X-Production-Line': 'welding'}, transport=httpx.ASGITransport(app=api.app), base_url='http://test') as client:
            if stage in ('pdf', 'html'):
                operation = client.get(f'/api/v1/welding/export?report_type=jobs&format={stage}&start=2026-10-01&end=2026-10-31')
            else:
                operation = client.post('/api/v1/welding/analysis', json={'query': query().model_dump(mode='json'), 'report_type': 'jobs', 'data_version': version})
            task = asyncio.create_task(operation)
            try:
                with anyio.fail_after(2):
                    while not entered.is_set():
                        await anyio.sleep(0.001)
                assert pool.status()['executing'] == 0
                assert analysis_pool.status()['executing'] == analysis_pool.limit
                with anyio.fail_after(1):
                    response = await client.get(endpoint)
                assert response.status_code == 200 and response.json()['data']['data_version'] == version
            finally:
                release.set()
                result = await task
            assert result.status_code == 200
            if stage == 'pdf':
                assert result.content.startswith(b'%PDF-')
            elif stage == 'html':
                assert result.headers['content-type'].startswith('text/html')
            else:
                assert result.json()['data']['overview'] == 'ok'
            assert analysis_pool.status()['executing'] == 0
    anyio.run(exercise)


@pytest.mark.parametrize('has_snapshot_storage', [False, True])
def test_four_http_queries_execute_and_fifth_waits_for_a_slot(api, has_snapshot_storage):
    import asyncio
    from threading import Event, Lock

    import anyio
    import httpx

    from app.api.workloads import RequestWorkload
    pool = api.app.state.workloads['query'] = RequestWorkload(4, '查询', max_waiters=12)
    release, lock = Event(), Lock()
    counts = {'running': 0, 'peak': 0}
    source = api.app.state.welding_mysql
    instance = database_services(api.app).lines['welding'].service
    if has_snapshot_storage:
        instance.snapshot_service = ReportSnapshotService(instance.settings, ReportSnapshotRepository(api.app.state.runtime.database))
    endpoint = '/api/v1/welding/parts/1'

    def before_read(sql):
        if 'FROM weld_part_info_table p WHERE id = %s' not in sql:
            return
        with lock:
            counts['running'] += 1
            counts['peak'] = max(counts['peak'], counts['running'])
        try:
            assert release.wait(5)
        finally:
            with lock:
                counts['running'] -= 1

    source.before_read = before_read
    async def exercise():
        async with httpx.AsyncClient(headers={'X-Production-Line': 'welding'}, transport=httpx.ASGITransport(app=api.app), base_url='http://test') as client:
            tasks = [asyncio.create_task(client.get(endpoint)) for _ in range(5)]
            try:
                with anyio.fail_after(2):
                    while counts['running'] != 4 or len(pool._queue) != 1:
                        await anyio.sleep(0.001)
                assert not any(task.done() for task in tasks)
            finally:
                release.set()
                responses = await asyncio.gather(*tasks)
            assert all(response.status_code == 200 for response in responses)
            assert counts['peak'] == 4 and not pool._queue
    anyio.run(exercise)


def test_daily_wait_queues_once_and_retains_the_last_cutoff_on_source_failure(api):
    queue = use_snapshot_storage(api)
    service = database_services(api.app).lines['welding'].service
    owner = queue.acquire('worker:consumer', ttl=30)
    endpoint = '/api/v1/welding/statistics/daily-wait?day=2026-08-18'
    reads = []
    api.app.state.welding_mysql.before_read = reads.append
    assert api.get(endpoint + '&day=2026-08-19').status_code == 422
    for _ in range(2):
        response = api.get(endpoint)
        assert response.status_code == 503 and response.headers['X-Report-Error'] == 'snapshot_refresh_busy'
    assert not reads
    task = queue.claim_task(owner, analysis=False)
    assert task['payload']['report_type'] == 'page:daily-wait'
    assert queue.claim_task(owner, analysis=False) is None
    service.refresh_summary('page:daily-wait', task['payload']['query'], requested_at=task['created_at'])
    assert queue.finish_task(task, owner)
    assert len(reads) == 2
    response = api.get(endpoint)
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    first = WeldingDailyWait.model_validate(response.json()['data'])
    assert first.meta.report_data.source == 'snapshot'
    assert first.rows[0].waiting_hours == 1.5
    assert first.rows[0].data_as_of.isoformat() == '2026-08-18T12:00:00+08:00'
    assert api.get(endpoint + '&refresh=true').json()['data']['meta']['report_data']['refreshing']
    assert len(reads) == 2
    task = queue.claim_task(owner, analysis=False)

    def offline(sql):
        raise MySqlUnavailable('MySQL unavailable')

    api.app.state.welding_mysql.before_read = offline
    with pytest.raises(MySqlUnavailable):
        service.refresh_summary('page:daily-wait', task['payload']['query'], requested_at=task['created_at'])
    assert queue.finish_task(task, owner, error='MySqlUnavailable')
    retained = WeldingDailyWait.model_validate(api.get(endpoint).json()['data'])
    assert retained.rows == first.rows
    assert retained.meta.report_data.refreshed_at == first.meta.report_data.refreshed_at
    assert retained.meta.report_data.refresh_failed
    for other in (endpoint + '&device_no=0', endpoint.replace('08-18', '08-17')):
        assert api.get(other).headers['X-Report-Error'] == 'snapshot_refresh_busy'


def test_ready_snapshots_do_not_wait_for_busy_source_connections(api):
    import asyncio
    from threading import Event, Lock

    import anyio
    import httpx
    release, lock = Event(), Lock()
    counts = {'running': 0}

    source = api.app.state.welding_mysql
    use_snapshot_storage(api)
    instance = database_services(api.app).lines['welding'].service
    selected = WeldingQuery(start='2026-10-01', end='2026-10-02')
    instance.refresh_summary('page:jobs', selected.model_dump(mode='json'))
    instance.refresh_summary('page:daily-wait', {'start': '2026-08-18', 'end': '2026-08-18'})
    version = instance.page('jobs', selected)['data_version']
    endpoint = '/api/v1/welding/jobs?start=2026-10-01&end=2026-10-02'

    def before_read(sql):
        if 'FROM weld_part_info_table p WHERE id = %s' not in sql:
            return
        with lock:
            counts['running'] += 1
        try:
            assert release.wait(5)
        finally:
            with lock:
                counts['running'] -= 1

    source.before_read = before_read

    async def exercise():
        async with httpx.AsyncClient(headers={'X-Production-Line': 'welding'}, transport=httpx.ASGITransport(app=api.app), base_url='http://test') as client:
            tasks = [asyncio.create_task(client.get('/api/v1/welding/parts/1')) for _ in range(4)]
            try:
                with anyio.fail_after(2):
                    while counts['running'] != 4:
                        await anyio.sleep(0.001)
                with anyio.fail_after(1):
                    response = await client.get(endpoint)
                    waiting = await client.get('/api/v1/welding/statistics/daily-wait?day=2026-08-18')
                assert waiting.status_code == 200 and waiting.json()['data']['rows'][0]['waiting_hours'] == 1.5
                assert response.status_code == 200 and response.json()['data']['data_version'] == version
                assert not any(task.done() for task in tasks)
            finally:
                release.set()
                await asyncio.gather(*tasks)
    anyio.run(exercise)

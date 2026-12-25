from dataclasses import replace
from datetime import datetime, timedelta
from time import monotonic, sleep
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.marking.client import SHANGHAI, MarkingUnavailable
from app.modules.marking.service import SCOPE
from app.runtime.application import build_runtime
from app.worker import WorkerProcess
from tests.marking_source import marking_source
from tests.site import PASSWORD, Site

URL = '/api/v1/marking/report'


def sign_in(client: TestClient, name: str) -> None:
    client.post('/api/v1/auth/login', json={'username': name, 'password': PASSWORD}).raise_for_status()


def test_unconfigured_and_access(site: Site) -> None:
    site.account('manager', 'admin')
    site.account('operator')
    with TestClient(create_app(site.deployment)) as client:
        assert client.get(URL, params={'view': 'overview'}).status_code == 401
        sign_in(client, 'operator')
        assert client.get(URL, params={'view': 'overview'}).status_code == 403
        sign_in(client, 'manager')
        assert client.get(URL, params={'view': 'overview'}).json()['data'] is None
        assert client.get(URL, params={'start': '2024-01-01', 'end': '2025-01-01'}).status_code == 422


def test_cold_request_worker_refresh_and_source_isolation(site: Site) -> None:
    site.account('manager', 'admin')
    today = datetime.now(SHANGHAI).date()
    yesterday = today - timedelta(days=1)
    with marking_source(today) as source:
        first = source.tasks[0]
        source.tasks.extend([
            first.copy(),
            dict(first, Guid=str(UUID(int=9)), Startcut_time=f'{yesterday}T23:59:30', Finishcut_time=f'{today}T00:00:30'),
            dict(first, Guid=str(UUID(int=10)), Finishcut_time='0001-01-01T00:00:00'),
        ])
        source.buckets.insert(0, dict(source.buckets[0], Running_seconds=485))
        deployment = replace(site.deployment, marking_api_base_url=source.url)
        runtime = build_runtime(deployment, role='worker')
        worker = WorkerProcess(runtime)
        try:
            worker.start()
            with TestClient(create_app(deployment)) as client, worker.scope():
                sign_in(client, 'manager')
                params = {'start': str(today), 'end': str(today)}
                cold = client.get(URL, params=params)
                assert cold.status_code == 503 and cold.headers['X-Report-Error'] == 'snapshot_refresh_busy'
                assert cold.headers['Retry-After'] == '1'
                assert not source.calls
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    worker.tick()
                    response = client.get(URL, params=params)
                    if response.status_code == 200:
                        break
                    sleep(0.05)
                else:
                    pytest.fail('worker did not publish the month')
                result = response.json()['data']
                assert result['length'] == 56 and result['sheets'] == 5 and result['seconds'] == 7260
                assert result['utilization'] == pytest.approx(100 * 1120 / 1610)
                assert result['equipment']['powered'] == 1610
                assert result['tasks'][0]['seconds'] == 60
                assert result['tasks'][1]['ship'] == 'TEST01' and result['tasks'][1]['program'] == 'T1-ZP0'
                assert 'private' not in response.text and '127.0.0.1' not in response.text
                overview = client.get(URL, params={'view': 'overview'}).json()['data']
                assert overview['length'] == 56 and overview['tasks'] == []
                assert len(source.calls) == 2
                assert source.calls[0][1]['endTime'] == [f'{today} 23:59:59']
                assert source.calls[1][1]['startTime'] == [f'{today.replace(day=1)} 00:00:00']
                with runtime.configuration_runtime.operation():
                    provider = runtime.database_runtime.current_context.shared_reports[SCOPE]
                    payload, _ = provider.refresh_plan()[0]
                    source.buckets[-1]['Running_seconds'] = 0
                    source.tasks[0]['Rapidmove_length'] = None
                    source.tasks[4]['Rapidmove_length'] = None
                    provider.refresh_summary(payload['report_type'], payload['query'])
                    changed = client.get(URL, params=params).json()['data']
                    assert changed['utilization'] == 0 and changed['travel'] is None
                    assert changed['meta']['report_data']['data_version'] != result['meta']['report_data']['data_version']
                    source.code = 1
                    with pytest.raises(MarkingUnavailable):
                        provider.refresh_summary(payload['report_type'], payload['query'])
                    assert client.get(URL, params=params).json()['data']['length'] == 56
        finally:
            worker.stop()
            runtime.close()
        with TestClient(create_app(replace(deployment, marking_api_base_url=source.url+'other/'))) as other:
            sign_in(other, 'manager')
            assert other.get(URL, params={'view': 'overview'}).status_code == 503


def test_cross_month_range_keeps_missing_periods_distinct_from_zero_power(site: Site) -> None:
    site.account('manager', 'admin')
    today = datetime.now(SHANGHAI).date()
    last = today.replace(day=1) - timedelta(days=1)
    with marking_source(last) as source:
        earlier = last - timedelta(days=1)
        source.tasks.append(dict(source.tasks[0], Guid=str(UUID(int=20)), Rapidmove_length=None,
                                 Startcut_time=f'{earlier}T23:50:00', Finishcut_time=f'{earlier}T23:55:00'))
        source.buckets.append(dict(Create_time=f'{earlier}T22:00:00', Running_seconds=0,
                                   Idle_seconds=390, Error_seconds=0, Marking_seconds=0))
        source.buckets.append(dict(Create_time=f'{today}T00:00:00', Running_seconds=0,
                                   Idle_seconds=0, Error_seconds=0, Marking_seconds=0))
        deployment = replace(site.deployment, marking_api_base_url=source.url)
        runtime = build_runtime(deployment, role='worker')
        worker = WorkerProcess(runtime)
        try:
            worker.start()
            with TestClient(create_app(deployment)) as client, worker.scope():
                sign_in(client, 'manager')
                params = {'start': last.isoformat(), 'end': today.isoformat()}
                with runtime.configuration_runtime.operation():
                    provider = runtime.database_runtime.current_context.shared_reports[SCOPE]
                    current, previous = provider.refresh_plan()
                    provider.refresh_summary(previous[0]['report_type'], previous[0]['query'])
                    assert client.get(URL, params=params).status_code == 503
                    provider.refresh_summary(current[0]['report_type'], current[0]['query'])
                data = client.get(URL, params=params).json()['data']
                assert data['length'] == 46 and data['sheets'] == len(data['tasks']) == 4
                assert data['periods'][0]['period'] == str(last)
                assert data['periods'][-1]['equipment']['powered'] == 0
                assert data['periods'][-1]['utilization'] is None
                assert data['periods'][-1]['sheets'] is None and data['periods'][-1]['length'] is None
                if today.day > 1:
                    assert data['periods'][1]['equipment'] is None
                assert data['travel'] == pytest.approx(3.6)
                with runtime.configuration_runtime.operation():
                    combined = provider.report(earlier, today, monthly=True, detail=False, force=False)
                assert combined.tasks == [] and combined.sheets == 5 and combined.length == 56
                assert combined.travel is None and combined.utilization == pytest.approx(56)
                assert [period.sheets for period in combined.periods] == [5, None]
                assert len(source.calls) == 4
        finally:
            worker.stop()
            runtime.close()

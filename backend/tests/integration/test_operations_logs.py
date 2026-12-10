import json
import logging
import os
from datetime import UTC, datetime, timedelta
from traceback import format_exception
from types import SimpleNamespace

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.api.auth import require_user
from app.api.operations import router
from app.core import operations_logging
from app.core.operations_logging import (
    configured_logging,
    event,
    operation_context,
    prune_logs,
)
from app.database.coordination import CONSUMER_INSTANCE
from app.models.operations import LogFilters
from app.services.operations_log_query import OperationsLogQuery
from tests.web_fixtures import embedded_app


def test_worker_log_keeps_logical_role_and_instance_filters(tmp_path):
    logger = logging.getLogger('app.test_operations')
    with configured_logging(tmp_path, 'scheduler', 'scheduler'):
        event(logger, logging.INFO, '兼容旧调度日志', error_code='ROLE_FIXTURE')
    with configured_logging(tmp_path, 'worker', CONSUMER_INSTANCE):
        for role in ('scheduler', 'automation', 'worker'):
            with operation_context(role=role):
                event(logger, logging.INFO, '后台职责处理完成', error_code='ROLE_FIXTURE')

    query = OperationsLogQuery(tmp_path, 14)
    expected = (('scheduler', 'scheduler', 2), ('automation', 'automation', 1),
                ('worker', CONSUMER_INSTANCE, 1))
    for role, instance, count in expected:
        for filters in (LogFilters(role=role, instance_id=instance, error_code='ROLE_FIXTURE'),
                        LogFilters(instance_id=instance, error_code='ROLE_FIXTURE')):
            rows = query.query(filters)['items']
            assert len(rows) == count
            assert {(row['role'], row['instance_id']) for row in rows} == {(role, instance)}


def test_structured_logs_merge_paginate_rotate_and_expire(tmp_path, monkeypatch):
    monkeypatch.setattr(operations_logging, 'MAX_FILE_BYTES', 1800)
    logger = logging.getLogger('app.test_operations')
    for role, instance in [('web', 'web'), ('scheduler', 'scheduler'), ('worker', 'consumer-a'),
                           ('worker', 'consumer-b'), ('automation', 'automation')]:
        with configured_logging(tmp_path, role, instance):
            with operation_context(request_id='web_fixture', line_id='cut-a', report_id='r_fixture', task_id='t_fixture'):
                try:
                    raise RuntimeError('PASSWORD=private-password; Token=private-token')
                except RuntimeError:
                    logger.exception('https://example.invalid/sso/callback?code=private-code %s', 'private-password')
                    event(logger, logging.ERROR, '报表运行失败', error_code='TEST_FAILURE',
                          analysis_id='test_analysis', exc_info=True)
            for _ in range(8):
                event(logger, logging.INFO, '工作完成')
    query = OperationsLogQuery(tmp_path, 14)
    start = datetime.now(UTC) - timedelta(minutes=1)
    end = datetime.now(UTC)
    page = query.query(LogFilters(start=start, end=end, error_code='TEST_FAILURE', limit=2))
    assert len(page['items']) == 2 and page['next_cursor']
    next_page = query.query(LogFilters(start=start, end=end, error_code='TEST_FAILURE', limit=2, cursor=page['next_cursor']))
    assert {item['id'] for item in page['items']}.isdisjoint(item['id'] for item in next_page['items'])
    consumer = query.query(LogFilters(role='worker', request_id='web_fixture', task_id='t_fixture', error_code='TEST_FAILURE'))
    assert {item['instance_id'] for item in consumer['items']} == {'consumer-a', 'consumer-b'}
    assert all(item['exception']['type'] == 'RuntimeError' and item['analysis_id'] == 'test_analysis' for item in consumer['items'])
    files = list(operations_logging.log_paths(tmp_path / 'operations'))
    assert any(path.suffix == '.1' for path in files)
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in files)
    payload = ''.join(path.read_text() for path in files)
    assert all(secret not in payload for secret in ('private-password', 'private-code', 'private-token'))
    assert {json.loads(line)['role'] for path in files for line in path.read_text().splitlines()} == set(operations_logging.ROLES)
    stale = datetime.now(UTC).timestamp() - 20 * 86400
    for path in files:
        os.utime(path, (stale, stale))
    prune_logs(tmp_path, 14)
    assert not list(operations_logging.log_paths(tmp_path / 'operations'))


def test_log_instance_filter_applies_before_scan_budget(tmp_path, monkeypatch):
    from app.services import operations_log_query

    logger = logging.getLogger('app.test_operations')
    with configured_logging(tmp_path, 'worker', 'consumer-a'):
        event(logger, logging.WARNING, '第一实例异常', error_code='FIXTURE')
    segment, = operations_logging.log_paths(tmp_path / 'operations')
    with configured_logging(tmp_path, 'worker', 'consumer-b'):
        for _ in range(10):
            event(logger, logging.INFO, '另一个实例执行任务')
    monkeypatch.setattr(operations_log_query, 'MAX_SCAN_BYTES', segment.stat().st_size)

    result = OperationsLogQuery(tmp_path, 14).query(LogFilters(role='worker', instance_id='consumer-a', error_code='FIXTURE'))
    assert 'scan_limit' not in result['coverage_warnings']
    assert [item['message'] for item in result['items']] == ['第一实例异常']


def test_historical_log_window_prioritizes_nearby_segments_at_scan_limit(tmp_path, monkeypatch):
    from app.services import operations_log_query

    logger = logging.getLogger('app.test_operations')
    with configured_logging(tmp_path, 'worker', 'previous'):
        event(logger, logging.WARNING, '上一时段的事件')
    old, = operations_logging.log_paths(tmp_path / 'operations')
    when = datetime.now(UTC) - timedelta(days=3)
    rows = [json.loads(line) for line in old.read_text().splitlines()]
    old.write_text(''.join(json.dumps({**row, 'timestamp': when.isoformat()}) + '\n' for row in rows))
    os.utime(old, (when.timestamp(), when.timestamp()))
    with configured_logging(tmp_path, 'worker', 'current'):
        event(logger, logging.WARNING, '当前时段的事件')
    segments = operations_logging.log_paths(tmp_path / 'operations')
    monkeypatch.setattr(operations_log_query, 'MAX_SCAN_BYTES', max(path.stat().st_size for path in segments))

    query = OperationsLogQuery(tmp_path, 14)
    filters = LogFilters(start=when - timedelta(hours=1), end=when + timedelta(hours=1), level='WARNING')
    historical = query.query(filters)
    assert [row['message'] for row in historical['items']] == ['上一时段的事件']
    assert 'scan_limit' in historical['coverage_warnings']

    recent = query.query(LogFilters(level='WARNING'))
    assert [row['message'] for row in recent['items']] == ['当前时段的事件']


def test_log_scan_keeps_readable_segments_when_another_rotates(tmp_path, monkeypatch):
    with configured_logging(tmp_path, 'worker', 'fixture'):
        event(logging.getLogger('app.test_operations'), logging.WARNING, '可读取的日志')
    readable, = operations_logging.log_paths(tmp_path / 'operations')
    removed = readable.with_suffix('.jsonl.1')
    removed.write_bytes(readable.read_bytes())
    original_open = os.open

    def rotate_before_open(path, flags, *args, **kwargs):
        if path == removed:
            removed.unlink()
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, 'open', rotate_before_open)
    result = OperationsLogQuery(tmp_path, 14).query(LogFilters(role='worker', instance_id='fixture'))
    assert [item['message'] for item in result['items'] if item['level'] == 'WARNING'] == ['可读取的日志']
    assert 'rotation' in result['coverage_warnings']
    assert 'unavailable' not in result['coverage_warnings']


def test_writer_expires_quiet_active_segment_before_appending(tmp_path):
    logger = logging.getLogger('app.test_operations')
    with configured_logging(tmp_path, 'scheduler', 'scheduler'):
        event(logger, logging.WARNING, '过期的当前日志段')
    active, = operations_logging.log_paths(tmp_path / 'operations')
    stale = (datetime.now(UTC) - timedelta(days=15)).timestamp()
    os.utime(active, (stale, stale))

    with configured_logging(tmp_path, 'scheduler', 'scheduler'):
        event(logger, logging.WARNING, '重启后的日志')

    messages = [json.loads(line)['message'] for line in active.read_text().splitlines()]
    assert '过期的当前日志段' not in messages
    assert '重启后的日志' in messages


def test_new_log_instance_reclaims_only_expired_inactive_history(tmp_path, monkeypatch):
    monkeypatch.setattr(operations_logging, 'MAX_INSTANCES', 1)
    with configured_logging(tmp_path, 'worker', 'previous'):
        event(logging.getLogger('app.test_operations'), logging.WARNING, '上一个实例')
    root = tmp_path / 'operations'
    old, = operations_logging.log_paths(root)
    with configured_logging(tmp_path, 'worker', 'current'):
        assert tuple(operations_logging.log_paths(root)) == (old,)

    stale = (datetime.now(UTC) - timedelta(days=15)).timestamp()
    os.utime(old, (stale, stale))
    with operations_logging.FileLock(old.with_suffix('.lock')):
        with configured_logging(tmp_path, 'worker', 'current'):
            assert tuple(operations_logging.log_paths(root)) == (old,)

    with configured_logging(tmp_path, 'worker', 'current'):
        event(logging.getLogger('app.test_operations'), logging.WARNING, '新实例已写入')
    assert not old.exists()
    rows = OperationsLogQuery(tmp_path, 14).query(LogFilters(role='worker', instance_id='current'))['items']
    assert any(item['message'] == '新实例已写入' for item in rows)


def test_process_exit_keeps_safe_stack_without_reprinting_exception(tmp_path, capsys):
    secret = 'private-startup-password'
    with pytest.raises(RuntimeError, match='PROCESS_EXIT') as caught:
        with configured_logging(tmp_path, 'web', 'web'):
            raise ValueError(secret)

    captured = capsys.readouterr()
    assert secret not in captured.out + captured.err + ''.join(format_exception(caught.value))
    event, = OperationsLogQuery(tmp_path, 14).query(LogFilters(error_code='PROCESS_EXIT'))['items']
    assert event['exception']['type'] == 'ValueError'
    assert event['exception']['frames']


def test_log_query_keeps_failure_and_recovery_for_the_same_resource(tmp_path):
    logger = logging.getLogger('app.test_operations')
    with configured_logging(tmp_path, 'worker', 'fixture'):
        for source, resource, code in [
            ('target-a', 'fault-a', 'DATABASE_TCP_DOWN'),
            ('target-a', 'fault-a', 'DATABASE_TCP_RECOVERED'),
            ('target-a', 'fault-previous', 'DATABASE_TCP_DOWN'),
            ('target-b', 'fault-b', 'DATABASE_TCP_DOWN'),
        ]:
            event(logger, logging.WARNING, 'TCP 检测状态变化', error_code=code,
                  source_id=source, resource_id=resource, related_kind='database-monitor')
    logs = OperationsLogQuery(tmp_path, 14)
    web = embedded_app()
    web.state.runtime.operations = SimpleNamespace(logs=logs)
    web.dependency_overrides[require_user] = lambda: {'role': 'admin', 'user_id': 'admin-1'}
    web.include_router(router)

    @web.middleware('http')
    async def context(request: Request, call_next):
        request.state.request_id = 'test'
        return await call_next(request)

    with TestClient(web) as client:
        response = client.get('/api/v1/operations/logs', params={'resource_id': 'fault-a', 'source_id': 'target-a'})
        assert response.status_code == 200, response.text
        assert [item['error_code'] for item in response.json()['data']['items']] == [
            'DATABASE_TCP_RECOVERED', 'DATABASE_TCP_DOWN',
        ]
        response = client.get('/api/v1/operations/logs', params={'resource_id': 'fault-a', 'source_id': 'target-b'})
        assert response.status_code == 200 and not response.json()['data']['items']


def test_admin_exports_filtered_logs_across_pages(tmp_path, monkeypatch):
    from app.services import operations_log_query

    logger = logging.getLogger('app.test_operations')
    with configured_logging(tmp_path, 'worker', 'consumer-a'):
        for index in range(3):
            try:
                raise RuntimeError('private-connection-password')
            except RuntimeError:
                event(logger, logging.ERROR, f'测试报表 {index}', report_id='report-a',
                      error_code='REPORT_TEST', exc_info=True)
        event(logger, logging.ERROR, '其他报表', report_id='report-b', error_code='REPORT_TEST')
    segment, = operations_logging.log_paths(tmp_path / 'operations')
    rows = [json.loads(raw) for raw in segment.read_text().splitlines()]
    for row in rows:
        row['unsupported_field'] = 'private-extra-field'
    segment.write_text(''.join(json.dumps(row) + '\n' for row in rows))

    web = embedded_app()
    web.state.runtime.operations = SimpleNamespace(logs=OperationsLogQuery(tmp_path, 14))
    web.include_router(router)

    @web.middleware('http')
    async def context(request: Request, call_next):
        request.state.request_id = 'test'
        return await call_next(request)

    query = dict(role='worker', instance_id='consumer-a', report_id='report-a', keyword='测试')
    endpoint = '/api/v1/operations/logs/export'
    with TestClient(web) as client:
        web.dependency_overrides[require_user] = lambda: {'role': 'worker', 'user_id': 'worker'}
        assert client.get(endpoint, params=query).status_code == 403
        web.dependency_overrides[require_user] = lambda: {'role': 'admin', 'user_id': 'admin'}
        page = client.get('/api/v1/operations/logs', params={**query, 'limit': 1}).json()['data']
        assert page['next_cursor']

        response = client.get(endpoint, params=query)
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/x-ndjson'
        assert response.headers['Content-Disposition'].endswith('.jsonl"')
        assert response.headers['Cache-Control'] == 'no-store'
        assert 'private-' not in response.text
        exported = [json.loads(raw) for raw in response.text.splitlines()]
        assert [row['message'] for row in exported] == ['测试报表 2', '测试报表 1', '测试报表 0']
        assert exported[0]['id'] == page['items'][0]['id']
        assert all(row['exception']['type'] == 'RuntimeError' and row['exception']['frames'] for row in exported)

        monkeypatch.setattr(operations_log_query, 'MAX_EXPORT_RECORDS', 2)
        limited = client.get(endpoint, params=query)
        assert limited.text.splitlines() == response.text.splitlines()[:2]
        assert 'record_limit' in limited.headers['X-Log-Coverage-Warnings'].split(',')
        assert client.get(endpoint, params={**query, 'report_id': 'missing'}).content == b''
        assert client.get(endpoint, params={**query, 'keyword': '测'}).status_code == 422

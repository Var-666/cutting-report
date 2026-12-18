import json
import logging
import os
from datetime import UTC, datetime, timedelta
from traceback import format_exception

import pytest

from app.core import operations_logging
from app.core.operations_logging import (
    configured_logging,
    event,
    operation_context,
    prune_logs,
)
from app.database.coordination import CONSUMER_INSTANCE
from tests.log_fixtures import log_records


def test_worker_log_keeps_logical_role_and_instance(tmp_path):
    logger = logging.getLogger('app.test_operations')
    with configured_logging(tmp_path, 'scheduler', 'scheduler'):
        event(logger, logging.INFO, '兼容旧调度日志', error_code='ROLE_FIXTURE')
    with configured_logging(tmp_path, 'worker', CONSUMER_INSTANCE):
        for role in ('scheduler', 'automation', 'worker'):
            with operation_context(role=role):
                event(logger, logging.INFO, '后台职责处理完成', error_code='ROLE_FIXTURE')

    expected = (('scheduler', 'scheduler', 2), ('automation', 'automation', 1),
                ('worker', CONSUMER_INSTANCE, 1))
    for role, instance, count in expected:
        rows = log_records(tmp_path, instance_id=instance, error_code='ROLE_FIXTURE')
        assert len(rows) == count
        assert {(row['role'], row['instance_id']) for row in rows} == {(role, instance)}


def test_structured_logs_rotate_and_expire(tmp_path, monkeypatch):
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
    consumer = log_records(tmp_path, role='worker', request_id=operations_logging.log_request_id('web_fixture'), task_id='t_fixture', error_code='TEST_FAILURE')
    assert {item['instance_id'] for item in consumer} == {'consumer-a', 'consumer-b'}
    assert all(item['exception']['type'] == 'RuntimeError' and item['analysis_id'] == 'test_analysis' for item in consumer)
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
    rows = log_records(tmp_path, role='worker', instance_id='current')
    assert any(item['message'] == '新实例已写入' for item in rows)


def test_process_exit_keeps_safe_stack_without_reprinting_exception(tmp_path, capsys):
    secret = 'private-startup-password'
    with pytest.raises(RuntimeError, match='PROCESS_EXIT') as caught:
        with configured_logging(tmp_path, 'web', 'web'):
            raise ValueError(secret)

    captured = capsys.readouterr()
    assert secret not in captured.out + captured.err + ''.join(format_exception(caught.value))
    event, = log_records(tmp_path, error_code='PROCESS_EXIT')
    assert event['exception']['type'] == 'ValueError'
    assert event['exception']['frames']

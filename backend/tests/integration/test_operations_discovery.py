import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from app.core import operations_logging
from app.core.operations_logging import configured_logging
from app.database.database_monitors import DatabaseMonitorRepository
from app.database.operations import OperationsRepository
from app.models.database_monitor import DatabaseMonitorInput
from app.models.operations import IncidentFilters, LogFilters
from app.runtime.application import build_runtime
from app.modules.dispatch.magic_box import MagicBoxError
from app.services.operations_log_query import OperationsLogQuery
from app.services.operations_service import BUSINESS_ERROR_CODES
from tests.dispatch_fixtures import RecordingMagicClient, push_service


def test_data_quality_tracks_one_incident_across_roles_and_requires_matching_recovery(postgres_state, tmp_path):
    database, _, _ = postgres_state
    repo = OperationsRepository(database)
    logger = logging.getLogger('app.test_operations')
    code = 'ENERGY_DAY_DATA_QUALITY'

    def observation(role, day, level, state):
        with configured_logging(tmp_path, role, 'instance-' + role) as logs:
            operations_logging.data_quality(logger, code, '测试数据状态', scope=(day,), state=state,
                                            level=level, line_id='cut-a', source_id='energy:test', stage='energy_day',
                                            period_start=day, period_end=day, missing_count=10 if level >= logging.WARNING else 0)
            return logs.incidents.get_nowait()

    day = '2026-08-18'
    first = observation('web', day, logging.WARNING, 'source_failed')
    repo.record([first])
    original, = repo.list(IncidentFilters(error_code=code))['items']
    assert original['level'] == 'WARNING' and original['context']['missing_count'] == '10'
    repo.record([observation('worker', day, logging.ERROR, 'missing_readings'),
                 observation('worker', day, logging.ERROR, 'missing_readings')])
    repo.record([observation('worker', '2026-08-19', logging.INFO, 'verified')])
    incident, = repo.list(IncidentFilters(error_code=code))['items']
    assert incident['incident_id'] == original['incident_id'] and incident['occurrences'] == 1
    assert (incident['role'], incident['instance_id'], incident['level'], incident['status']) == ('worker', 'instance-worker', 'ERROR', 'open')
    assert incident['last_seen_at'] > original['last_seen_at']

    success = observation('worker', day, logging.INFO, 'verified')
    repo.record([success])
    repo.record([first])
    assert repo.get(original['incident_id'])['status'] == 'recovered'
    repo.record([observation('web', day, logging.ERROR, 'counter_reset')])
    again, = repo.list(IncidentFilters(error_code=code, status='open'))['items']
    assert again['incident_id'] != original['incident_id']
    logs = OperationsLogQuery(tmp_path, 14)
    selection = LogFilters(start=datetime.fromisoformat(first['timestamp']), error_code=code, resource_id=again['resource_id'])
    rows = logs.query(selection)['items']
    assert {row['data_quality']['state'] for row in rows} == {'source_failed', 'missing_readings', 'verified', 'counter_reset'}
    exported, warnings = logs.export(selection)
    assert not warnings
    assert [json.loads(line)['data_quality'] for line in exported.splitlines()] == [row['data_quality'] for row in rows]


def test_discovery_reuses_monitor_evidence_and_no_production_probes(postgres_state, monkeypatch):
    import socket

    database, cfg, _ = postgres_state
    runtime = build_runtime(cfg, role='web')
    monitor = DatabaseMonitorRepository(database)
    try:
        identifier = monitor.save(DatabaseMonitorInput(name='Fixture', ip='192.0.2.4', port=1433))
        instant = datetime.now(UTC)
        now = instant.timestamp() - 640
        for offset in (0, 60, 120):
            row, = monitor.list()
            monitor.record(row, '连接超时', now + offset)
        def reject_connection(*args, **kwargs):
            raise AssertionError('unexpected TCP probe')

        monkeypatch.setattr(socket, 'create_connection', reject_connection)
        service = runtime.operations
        service.discover()
        row, = service.repository.list(IncidentFilters(error_code='DATABASE_TCP_DOWN'))['items']
        assert row['source_id'] == identifier and row['status'] == 'open'
        assert row['occurrences'] == 3 and row['first_seen_at'] < row['last_seen_at']
        target, = monitor.list()
        monitor.record(target, None, now + 180)
        target, = monitor.list()
        monitor.record(target, '端口拒绝连接', now + 240)
        for offset in (300, 360):
            target, = monitor.list()
            monitor.record(target, None, now + offset)
        pending, recoveries = service.repository.business_status((instant - timedelta(days=1)).isoformat(), BUSINESS_ERROR_CODES)
        monitor_pending, = [item for item in pending if item['kind'] == 'database-monitor']
        assert monitor_pending['source_count'] == 4
        assert not recoveries
        # Move the already verified cycle marker back to allow the next sample.
        with database.connect() as connection:
            connection.execute("UPDATE operations_samples SET bucket=bucket-1 WHERE sample_key='cycle'")
        service.discover()
        updated = service.repository.get(row['incident_id'])
        assert updated['status'] == 'recovered' and 'TCP' in updated['recovery_evidence']
        assert updated['occurrences'] == 4
        assert updated['last_seen_at'].timestamp() == now + 240
        assert updated['recovered_at'].timestamp() == now + 360
        assert '端口拒绝连接' in updated['message']
        for offset in (420, 480, 540):
            target, = monitor.list()
            monitor.record(target, '连接超时', now + offset)
        with database.connect() as connection:
            connection.execute("UPDATE operations_samples SET bucket=bucket-1 WHERE sample_key='cycle'")
        service.discover()
        opened, = service.repository.list(IncidentFilters(error_code='DATABASE_TCP_DOWN', status='open'))['items']
        assert opened['resource_id'] != row['resource_id'] and opened['occurrences'] == 3
        assert service.overview()['runtime']['postgres'] == 'healthy'
    finally:
        runtime.database_runtime.close()
        runtime.database.close()


def test_dispatch_incident_recovers_only_when_the_original_dispatch_is_sent(postgres_state, tmp_path, monkeypatch):
    database, cfg, _ = postgres_state
    client = RecordingMagicClient(fail_assign=True)
    dispatch, _, admin = push_service(database, tmp_path, client)
    runtime = build_runtime(cfg, role='web')
    operations = runtime.operations
    try:
        original, other = [dispatch.create_dispatch(document_id=file['document_id'], machine_ip='10.1.133.197',
            material='A0', thickness=12, quantity=1, user=admin)['dispatch_id'] for file in dispatch.pdm.files[:2]]
        with configured_logging(cfg.logs_dir, 'web', 'web') as logs:
            with pytest.raises(MagicBoxError, match='指派失败'):
                dispatch.execute_dispatch(original, user=admin)
            failure = logs.incidents.get_nowait()
            assert failure['resource_id'] == original and failure['error_code'] == 'DISPATCH_ASSIGN'
            when = datetime.fromisoformat(failure['timestamp'])
            operations.repository.record([{**failure, 'timestamp': when}])
            incident, = operations.repository.list(IncidentFilters(error_code='DISPATCH_ASSIGN'))['items']
            assert incident['status'] == 'open'

            client.fail_assign = False
            assert dispatch.execute_dispatch(other, user=admin)['status'] == 'sent'
            _, recoveries = operations.repository.business_status((when - timedelta(days=1)).isoformat(), BUSINESS_ERROR_CODES)
            assert not recoveries
            class DispatchClock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return when.astimezone(tz)

            monkeypatch.setattr('app.modules.dispatch.service.datetime', DispatchClock)
            assert dispatch.execute_dispatch(original, user=admin)['status'] == 'sent'

        operations.discover()
        recovered = operations.repository.get(incident['incident_id'])
        assert recovered['status'] == 'recovered' and recovered['recovered_at'] == when
        assert '指派成功' in recovered['recovery_evidence']
        assert operations.repository.related('dispatch', original)['status'] == 'sent'
        rows = operations.logs.query(LogFilters(resource_id=original))['items']
        assert {row['error_code'] for row in rows} == {'DISPATCH_ASSIGN', 'DISPATCH_SENT'}
    finally:
        runtime.database_runtime.close()
        runtime.database.close()


def test_business_discovery_drains_each_source_without_duplicate_events(postgres_state):
    database, cfg, _ = postgres_state
    now = datetime.now(UTC)
    old = now - timedelta(days=2)
    recent = (now - timedelta(minutes=1)).isoformat()
    with database.connect() as connection:
        connection.execute("""
            INSERT INTO report_jobs (report_id,device_id,status,stage_message,report_date,created_at,finished_at,request_id)
            SELECT 'report-burst-' || n,'cut-a','failed','生成失败','2026-11-17',%s,%s,'req_0123456789ab'
            FROM generate_series(1,51) AS n
        """, (old.isoformat(), recent))
        connection.execute("""
            INSERT INTO background_tasks (task_id,kind,device_id,payload,dedup_key,status,created_at,updated_at,next_attempt)
            SELECT 'task-burst-' || n,'report_snapshot_refresh','cut-a','{}','burst-' || n,'blocked',%s,%s,%s
            FROM generate_series(1,51) AS n
        """, (old.timestamp(), old.timestamp(), old.timestamp()))
        connection.execute("""
            INSERT INTO scheduled_report_runs
                (run_id,device_id,schedule_name,report_type,report_date,scheduled_for,trigger_type,report_id,status,
                 recipients_json,subject_template,chart_type,attach_report,max_attempts,created_by_id,created_by_name,created_at,updated_at)
            SELECT 'run-burst-' || n,'cut-a','测试计划','workshop','2026-11-17',%s,'manual',
                CASE WHEN n>51 THEN 'report-burst-' || (n-51) END,CASE WHEN n>51 THEN 'unknown' ELSE 'failed' END,
                '[]','','line',0,3,'tester','Tester',%s,%s
            FROM generate_series(1,102) AS n
        """, (recent, recent, recent))
        connection.execute("""
            INSERT INTO email_deliveries (delivery_id,run_id,report_id,recipients_json,subject,status,max_attempts,
                  next_attempt_at,created_at,updated_at,message_id)
            SELECT 'delivery-burst-' || n,'run-burst-' || (n+51),'report-burst-' || n,'[]','','unknown',3,
                %s,%s,%s,'msg-current-' || n
            FROM generate_series(1,51) AS n
        """, (old.isoformat(), old.isoformat(), old.isoformat()))
    runtime = build_runtime(cfg, role='web')
    try:
        operations = runtime.operations
        sources = {
            'REPORT_GENERATION_FAILED': ('reports', 'report-burst-'),
            'TASK_BLOCKED': ('background', 'task-burst-'),
            'AUTOMATION_RUN_FAILED': ('automation', 'run-burst-'),
            'EMAIL_RESULT_UNKNOWN': ('email', 'delivery-burst-'),
        }
        operations.discover()
        # Blocked tasks and unknown deliveries remain actionable beyond the sampling lookback.
        for code in sources:
            assert operations.repository.list(IncidentFilters(error_code=code, status='open'))['total'] == 50
        with database.connect() as connection:
            connection.execute("UPDATE operations_samples SET bucket=bucket-1 WHERE sample_key='cycle'")
        operations.discover()
        for code, (component, prefix) in sources.items():
            incidents = operations.repository.list(IncidentFilters(error_code=code, status='open', page_size=100))
            assert incidents['total'] == 51
            assert {item['occurrences'] for item in incidents['items']} == {1}
            assert {item['resource_id'] for item in incidents['items']} == {f'{prefix}{n}' for n in range(1, 52)}
            assert {item['context']['related_kind'] for item in incidents['items']} == {component}
            assert operations.repository.related(component, f'{prefix}51')['id'] == f'{prefix}51'
        assert {'group': 'reports', 'status': 'failed', 'count': 51} in operations.status()['work']

        with database.connect() as connection:
            connection.execute("""
                UPDATE email_deliveries SET status='failed',updated_at=%s WHERE delivery_id IN ('delivery-burst-2','delivery-burst-3')
            """, (recent,))
            connection.execute("""
                INSERT INTO email_delivery_resolutions
                SELECT 'resolution-' || n,'delivery-burst-' || n,'run-burst-' || (n+51),
                    CASE WHEN n=3 THEN 'msg-old-3' ELSE 'msg-current-' || n END,
                    'tester','Tester','verified','{}','{}','failed',%s
                FROM generate_series(1,3) AS n
            """, (recent,))
            connection.execute("UPDATE operations_samples SET bucket=bucket-1 WHERE sample_key='cycle'")
        operations.discover()
        resolved = operations.repository.list(IncidentFilters(error_code='EMAIL_RESULT_UNKNOWN', status='recovered'))['items']
        assert [item['resource_id'] for item in resolved] == ['delivery-burst-2']
        failed = operations.repository.list(IncidentFilters(error_code='EMAIL_DELIVERY_FAILED', status='open'))['items']
        assert {item['resource_id'] for item in failed} == {'delivery-burst-2', 'delivery-burst-3'}
    finally:
        runtime.database_runtime.close()
        runtime.database.close()

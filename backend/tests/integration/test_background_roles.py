"""P6 role boundaries and lifecycle checks against isolated PostgreSQL."""
from tests.postgres_consumer_fixtures import fixture_process, schedule_round, handle_task
from tests.verified_role_fixtures import verified_deployment
from itertools import count
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from time import sleep
from zoneinfo import ZoneInfo

import pytest

from app.scheduler import SchedulerProcess
from app.worker import WorkerProcess
from app.automation_worker import AutomationProcess
from app.database.coordination import CoordinationRepository
from app.database.postgres import execution_scope, ExecutionLeaseLost
from app.runtime.application import build_runtime
from app.runtime.production_lines import TaskSourceUnavailable
from app.services.worker_status import WorkerStatusReader, background_ready, public_status
from tests.postgres_fixtures import state_settings
from tests.line_fixtures import configuration
from tests.scheduler_fixtures import clock as clock

CLASSES={'scheduler':SchedulerProcess,'worker':WorkerProcess,'automation':AutomationProcess}


@pytest.mark.parametrize('role', ['scheduler', 'automation'])
def test_diagnostic_failure_does_not_block_role_heartbeat(postgres_state, monkeypatch, role):
    process = fixture_process(CLASSES[role], postgres_state[1])
    from types import SimpleNamespace

    def unavailable(*args):
        raise RuntimeError('diagnostics unavailable')

    monkeypatch.setattr('app.services.configuration_diagnostics.re', SimpleNamespace(fullmatch=unavailable))
    try:
        process.start()
        status = process.repository.worker_status(role)
        assert status['state'] == 'running'
        assert status['configuration'] == {'error': '配置快照暂不可用'}
        assert not background_ready({'report_alive': True, 'state': 'running'})
    finally:
        process.stop()


@pytest.mark.parametrize('role',list(CLASSES))
def test_role_fencing_rolls_back_expired_commits_and_rejects_foreign_recovery(postgres_state,role):
    database,_,_=postgres_state
    queue=CoordinationRepository(database)
    owner=queue.acquire('worker:consumer' if role=='worker' else role,ttl=.1)
    with pytest.raises(ExecutionLeaseLost):
        with execution_scope(database,'worker:consumer' if role=='worker' else role,owner),database.connect() as connection:
            connection.execute('INSERT INTO llm_waiters VALUES(%s,0)',('worker:consumer' if role=='worker' else role,))
            sleep(.15)
    with database.connect() as connection:
        assert connection.execute('SELECT 1 FROM llm_waiters WHERE waiter_id=%s',('worker:consumer' if role=='worker' else role,)).fetchone() is None
    new=queue.acquire('worker:consumer' if role=='worker' else role,ttl=30)
    assert new and new!=owner
    runtime=build_runtime(verified_deployment(postgres_state[1]),role=role)
    try:
        with execution_scope(database,'worker:consumer' if role=='worker' else role,new):
            if role=='automation':
                runtime.automation.deliveries.recover_interrupted_deliveries()
                with pytest.raises(ExecutionLeaseLost):runtime.metadata.recover_interrupted_jobs()
            else:
                with pytest.raises(ExecutionLeaseLost):runtime.automation.deliveries.recover_interrupted_deliveries()
    finally:runtime.close()


def test_scheduler_only_enqueues_consumer_only_executes_and_old_source_never_refreshes(postgres_state,tmp_path,monkeypatch):
    cfg=state_settings(configuration(tmp_path,real=True,welding=True),postgres_state)
    scheduler=fixture_process(SchedulerProcess, cfg);consumer=fixture_process(WorkerProcess, cfg)
    try:
        from tests.postgres_consumer_fixtures import record_cutting_reads
        reads = record_cutting_reads(monkeypatch)
        monkeypatch.setattr('mysql.connector.pooling.MySQLConnectionPool',
                            lambda **kwargs: pytest.fail('unexpected welding query'))
        scheduler.owner=scheduler.repository.acquire('scheduler',ttl=30)
        with scheduler.scope():schedule_round(scheduler)
        assert scheduler.repository.task_counts()['pending']>0
        assert not reads
        assert not hasattr(scheduler,'operations') and not hasattr(consumer,'_schedule')
        consumer.owner=consumer.repository.acquire('worker:consumer',ttl=30)
        with consumer.repository.connect() as connection:
            connection.execute("DELETE FROM background_tasks WHERE kind<>'current_refresh' OR device_id<>'Cutter01'")
        task=consumer.repository.claim_task(consumer.owner,analysis=False)
        assert task['kind'] == 'current_refresh'
        with consumer.scope():consumer._execute(task);consumer._flush_completions()
        assert reads and all(identity.line_id == 'Cutter01' for identity, _ in reads)
        assert consumer.repository.task_counts() == {'completed': 1}
        provider=consumer.runtime.database_runtime.current_context.lines['welding'].report_provider
        payload = {**provider.refresh_plan()[0][0], 'source_fingerprint': 'old-source'}
        with pytest.raises(RuntimeError, match='来源'):
            handle_task(consumer, dict(kind='report_snapshot_refresh',device_id='welding',payload=payload, created_at=task['created_at']))
    finally:scheduler.stop();consumer.stop()


def test_welding_shift_task_is_registered_and_checks_its_counter_source(postgres_state, tmp_path, clock):
    clock[0] = datetime(2026, 11, 3, 7, tzinfo=ZoneInfo('Asia/Shanghai')).timestamp()
    cfg = state_settings(configuration(tmp_path, welding=True), postgres_state)
    scheduler, consumer = fixture_process(SchedulerProcess, cfg), fixture_process(WorkerProcess, cfg)
    try:
        scheduler.start()
        scheduler.tick()
        with scheduler.repository.connect() as connection:
            task = connection.execute(
                "SELECT * FROM background_tasks WHERE kind='welding_shift_counter'",
            ).fetchone()
        assert task is not None and task['device_id'] == 'welding'
        payload = json.loads(task['payload'])
        assert payload['at'] == '2026-11-03T07:00:00+08:00'
        assert payload['closing'] is False
        changed = {**task, 'payload': {**payload, 'scope': 'retired-counter-source'}}
        with pytest.raises(TaskSourceUnavailable, match='焊接换班读数来源已变化'):
            handle_task(consumer, changed)
    finally:
        scheduler.stop()
        consumer.stop()


def test_consumer_callback_and_automation_reconciliation_share_one_outbox(postgres_state,tmp_path,monkeypatch):
    from tests.automation_fixtures import ARCHIVED_HTML, NOW, STAMP, complete_report
    from app.workers.report_worker import ReportWorker
    cfg=postgres_state[1]
    consumer=fixture_process(WorkerProcess, cfg);automation=fixture_process(AutomationProcess, cfg, clock=count(0, 10).__next__)
    try:
        consumer.owner=consumer.repository.acquire('worker:consumer',ttl=30)
        automation.owner=automation.repository.acquire('automation',ttl=30)
        user=consumer.runtime.users.create_user(username='plan-admin',display_name='admin',password='test-password',role='admin',now=STAMP)
        auto=automation.runtime.automation
        plan=auto.create_schedule(dict(device_id='Cutter01',name='日报',report_type='leadership',frequency='daily',run_time='09:00',weekday=None,month_day=None,
            report_period='previous_day',recipients=['test@example.test'],subject_template='{report_name}',chart_type='bar_line',attach_report=False,
            max_attempts=2,enabled=True,next_run_at=STAMP),user=user,now=STAMP)
        automation.runtime.configuration_writer.repository.update({'automation_enabled':True}, updated_by='test-user')
        with automation.scope(), automation.runtime.configuration_runtime.operation():automation.automation_service.process_due_schedules(NOW)
        with auto.connect() as connection:
            runs=connection.execute('SELECT run_id FROM scheduled_report_runs').fetchall()
        assert len(runs)==1
        run=auto.get_run(runs[0]['run_id']);assert run['report_id']
        job=consumer.runtime.metadata.get_job(run['report_id'])
        assert not hasattr(ReportWorker(cfg,consumer.runtime.metadata),'automation_thread')
        complete_report(consumer.runtime.metadata,job['report_id'])
        (cfg.reports_dir / 'r.html').write_bytes(ARCHIVED_HTML)
        # Completion callbacks and independent recovery race via PostgreSQL, never memory.
        def callback():
            with consumer.scope(), consumer.runtime.configuration_runtime.operation():consumer.runtime.automation_service.report_completed(job['report_id'],NOW)
        def reconcile():
            with automation.scope(), automation.runtime.configuration_runtime.operation():automation.automation_service.reconcile_runs(NOW)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda f:f(),[callback,reconcile]))
        from contextlib import nullcontext
        from types import SimpleNamespace
        sends = []
        smtp = SimpleNamespace(send_message=lambda message: sends.append(message))
        monkeypatch.setattr('smtplib.SMTP', lambda *args, **kwargs: nullcontext(smtp))
        automation.runtime.configuration_writer.repository.update({'smtp_enabled':True, 'smtp_use_tls':False, 'smtp_host':'isolated.invalid', 'smtp_from_email':'fixture@example.invalid'}, updated_by='test-user')
        with automation.scope(), automation.runtime.configuration_runtime.operation():
            assert automation.automation_service.delivery.process_next_email(NOW)
            assert not automation.automation_service.delivery.process_next_email(NOW)
        assert len(sends) == 1 and sends[0]['To'] == 'test@example.test'
        assert auto.get_run(run['run_id'])['status']=='sent'
        with auto.connect() as connection:assert connection.execute('SELECT count(*) FROM email_deliveries').fetchone()['count']==1
    finally:consumer.stop();automation.stop()


def test_role_diagnostics_include_all_snapshots_and_public_health_never_leaks_fingerprints(postgres_state):
    import json
    from app.models.configuration_contracts import ConfigurationDiagnostics
    database,cfg,_=postgres_state
    runtime=build_runtime(verified_deployment(cfg),role='web')
    try:
        queue=CoordinationRepository(database)
        for role in CLASSES:
            owner=queue.acquire('worker:consumer' if role=='worker' else role,ttl=30)
            queue.renew('worker:consumer' if role=='worker' else role,owner,ttl=30,status={'report_alive':True,'scheduler_alive':True,'automation_alive':True,'email_alive':True,
                'configuration':runtime.configuration_diagnostics.observed()})
        status=WorkerStatusReader(database).status()
        assert background_ready(status)
        report=runtime.configuration_diagnostics.report(status)
        ConfigurationDiagnostics.model_validate(report)
        assert all(report['processes'][role]['available'] for role in CLASSES)
        assert all(role in report['items'][0]['processes'] for role in CLASSES)
        assert 'digest' not in json.dumps(report) and cfg.postgres_password not in json.dumps(report)
        assert 'configuration' not in json.dumps(public_status(status))
        with database.connect() as connection:
            connection.execute("UPDATE process_leases SET expires_at=0 WHERE name='scheduler'")
        lost=WorkerStatusReader(database).status()
        assert not background_ready(lost) and lost['background_state']=='degraded'
        assert lost['roles']['worker']['state']=='running'
        assert not runtime.configuration_diagnostics.report(lost)['processes']['scheduler']['available']
    finally:runtime.close()


@pytest.mark.parametrize("updates", [{"REPORT_BACKGROUND_REFRESH_SECONDS": 60}, {"LLM_MODEL": "hot-model"}])
def test_consumer_owns_energy_recovery_and_hot_rebuild_keeps_inflight_claim(postgres_state,tmp_path,updates):
    cfg=state_settings(configuration(tmp_path,real=True,energy_api_username="fixture",energy_api_password="offline-test"),postgres_state)
    consumer=fixture_process(WorkerProcess, cfg, clock=count(0,10).__next__);scheduler=fixture_process(SchedulerProcess, cfg)
    consumer.owner=consumer.repository.acquire('worker:consumer',ttl=30)
    try:
        with consumer.scope(), consumer.runtime.configuration_runtime.operation():consumer._initialize_lines()
        old=consumer.runtime.database_runtime.current_context.lines['Cutter01'].cutting().energy_history_worker
        with consumer.scope():
            claim=old._claim()
            assert claim
            consumer.runtime.configuration_writer.repository.update({key.lower(): value for key,value in updates.items()},
                                                                    updated_by='test-user')
        with consumer.scope(), consumer.runtime.configuration_runtime.operation():
            consumer._initialize_lines()
        new=consumer.runtime.database_runtime.current_context.lines['Cutter01'].cutting().energy_history_worker
        assert new is not old and new.source_key==old.source_key
        with consumer.repository.connect() as connection:
            row=connection.execute('SELECT status,claim_token FROM energy_history_queue WHERE source_key=%s AND report_month=%s',(claim['source_key'],claim['report_month'])).fetchone()
            assert row=={'status':'running','claim_token':claim['claim_token']}
        # A deferred finish is handled by the consumer, never the scheduler copy.
        new._pending_finish=(claim,new._now(),new._now(),None)
        with consumer.scope(), consumer.runtime.configuration_runtime.operation():consumer._initialize_lines()
        assert new._pending_finish is None
        snapshot=scheduler.runtime.database_runtime.current_context.lines['Cutter01'].cutting().energy_history_worker
        pending = (claim, new._now(), new._now(), None)
        snapshot._pending_finish = pending
        scheduler.owner=scheduler.repository.acquire('scheduler',ttl=30)
        with scheduler.scope():schedule_round(scheduler)
        assert snapshot._pending_finish is pending
    finally:consumer.stop();scheduler.stop()

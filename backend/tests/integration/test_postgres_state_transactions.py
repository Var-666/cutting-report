"""P5 state/transaction/concurrency checks against an isolated PostgreSQL 18 server.

Set TEST_POSTGRES_PORT to the isolated server port; the configured admin must be a disposable test
server. Each test owns a fresh database, never an application's live database.
"""


from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone, timedelta
import multiprocessing as mp
from threading import Barrier
from time import sleep
from zoneinfo import ZoneInfo
import psycopg
import pytest
from app.database.postgres import PostgresDatabase, ExecutionLeaseLost, execution_scope
from app.database.coordination import CoordinationRepository
from app.database.unit_of_work import UnitOfWork
from app.database.users import UserRepository
from app.database.sessions import SessionRepository
from app.modules.reports.repository import MetadataRepository
from app.database.downloads import DownloadRepository
from app.modules.energy.repository import EnergyReportRepository
from app.modules.reports.snapshot_repository import ReportSnapshotRepository, ReportKey, ReportSnapshot, fingerprint
from app.database.llm_usage import LlmUsageRepository
from app.models.conditions import ConditionGroup, ConditionRule


from tests.postgres_runtime_fixtures import _acquire_process
from tests.postgres_runtime_fixtures import new_user


def test_uow_commit_rollback_and_shared_pool(postgres_state):
    database, cfg, _ = postgres_state
    now = datetime.now(timezone.utc)
    with UnitOfWork(database) as unit:
        user = new_user(unit.users)
        token, _ = unit.sessions.create_session(user['user_id'], now=now, hours=1)
        assert unit.users._connection is unit.sessions._connection is unit.connection
        # A bound repository must not commit the outer transaction.
        with PostgresDatabase(cfg) as other:
            assert SessionRepository(other).user_for_session(token, now=now.isoformat()) is None
    assert SessionRepository(database).user_for_session(token, now=now.isoformat())['user_id'] == user['user_id']
    assert UserRepository(database).authenticate('OPERATOR', 'p5-test-password')['user_id'] == user['user_id']
    with pytest.raises(RuntimeError, match='rollback'):
        with UnitOfWork(database) as unit:
            failed = new_user(unit.users, 'rollback-user')
            unit.sessions.create_session(failed['user_id'], now=now, hours=1)
            raise RuntimeError('rollback')
    with database.connect() as connection:
        assert connection.execute("SELECT 1 FROM users WHERE username='rollback-user'").fetchone() is None
    assert database.healthy()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with database.connect() as connection:
            connection.execute('CREATE TABLE forbidden(id bigint)')
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with database.connect() as connection:
            connection.execute('DELETE FROM _postgres_schema_migrations')


def test_lease_is_exclusive_between_processes(postgres_state):
    _, cfg, _ = postgres_state
    context = mp.get_context('spawn')
    start, results = context.Event(), context.Queue()
    processes = [context.Process(target=_acquire_process, args=(cfg, start, results)) for _ in range(2)]
    try:
        for process in processes:
            process.start()
        start.set()
        owners = [results.get(timeout=20) for _ in processes]
        assert sum(owner is not None for owner in owners) == 1
    finally:
        for process in processes:
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(5)
        results.close()


def test_concurrent_claim_dedup_and_one_operation_per_line(postgres_state):
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    owner = queue.acquire('worker:test-consumer', ttl=10)
    assert queue.enqueue('refresh', 'Cutter01', {}, key='same')
    assert not queue.enqueue('refresh', 'Cutter01', {}, key='same')
    assert queue.enqueue('refresh', 'Cutter01', {'page': 2}, key='other')
    barrier = Barrier(2)
    def claim():
        barrier.wait(5)
        return queue.claim_task(owner, analysis=False)
    with ThreadPoolExecutor(2) as executor:
        claimed = list(executor.map(lambda _: claim(), range(2)))
    tasks = [task for task in claimed if task]
    assert len(tasks) == 1
    assert queue.task_counts() == {'running': 1, 'pending': 1}
    assert queue.finish_task(tasks[0], owner)
    assert queue.claim_task(owner, analysis=False)['task_id'] != tasks[0]['task_id']


def test_expired_owner_cannot_commit_finish_or_recover(postgres_state):
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    first = queue.acquire('worker:test-consumer', ttl=0.2)
    queue.enqueue('refresh', 'Cutter01', {}, key='takeover')
    task = queue.claim_task(first, analysis=False)
    with pytest.raises(ExecutionLeaseLost):
        with execution_scope(database, 'worker:test-consumer', first), database.connect() as connection:
            connection.execute("INSERT INTO llm_waiters VALUES ('must-roll-back', 1)")
            sleep(0.25)
    second = queue.acquire('worker:test-consumer', ttl=10)
    assert second and second != first
    assert not queue.renew('worker:test-consumer', first, ttl=10)
    with pytest.raises(ExecutionLeaseLost):
        queue.finish_task(task, first)
    with pytest.raises(ExecutionLeaseLost):
        queue.recover_tasks(first)
    queue.recover_tasks(second)
    queue.admit_deferred()
    taken = queue.claim_task(second, analysis=False)
    assert taken['task_id'] == task['task_id']
    queue.finish_task(taken, second)
    with database.connect() as connection:
        assert connection.execute("SELECT 1 FROM llm_waiters WHERE waiter_id='must-roll-back'").fetchone() is None
        assert connection.execute('SELECT status FROM background_tasks WHERE task_id=%s', (task['task_id'],)).fetchone()['status'] == 'completed'


def test_download_conditions_snapshots_energy_and_llm(postgres_state):
    database, cfg, _ = postgres_state
    now = datetime.now(timezone.utc)
    downloads = DownloadRepository(database)
    item = dict(download_id='download-1', document_id='doc-1', status='downloaded',
        created_at=now.isoformat(), updated_at=now.isoformat(), filename='A_100%.TXT', size=100,
        project_id='project', catalog_id='catalog', version_id='v1', relative_path='a.txt')
    downloads.save(item)
    filters = ConditionGroup(rules=[ConditionRule(field='filename', operator='contains', value='a_100%')])
    assert downloads.list(1, 20, filters)[0] == [item]
    assert downloads.find_latest('doc-1', 'v1', 'a.txt') == item
    assert downloads.list_cleanup_candidates((now+timedelta(days=1)).isoformat()) == [item]
    report = {'report_date':'2026-11-04', 'updated_at':now.isoformat(), 'total':12.3}
    energy = EnergyReportRepository(database)
    assert energy.save_day('meters', report, previous=None)
    assert not energy.save_day('meters', report | {'total':15}, previous=None)
    assert energy.get_day('meters','2026-11-04') == report
    energy.enqueue_months('meters', ['2026-11'], now.isoformat())
    assert energy.claim_history_month('meters', now.isoformat())['report_month'] == '2026-11'
    snapshots = ReportSnapshotRepository(database)
    key = ReportKey('welding','page:daily','2026-11-01','2026-11-04',{},'source')
    payload = {'summary':{'count':4},'history':['历史']}
    snapshots.save(ReportSnapshot(key,payload,fingerprint(payload),now,now,now+timedelta(minutes=1)))
    assert snapshots.get(key).payload == payload
    assert snapshots.get(replace(key,source_fingerprint='other')) is None
    usage = LlmUsageRepository(database)
    usage.initialize()
    usage.record_call(12, occurred_at=now, scene='welding', input_tokens=4, output_tokens=8)
    assert usage.summary() == {'call_count':1,'metered_count':1,'total_tokens':12}
    assert usage.report(now.date(),now.date())['summary']['total_tokens'] == 12
    from app.services.model_coordination import ModelSlot
    slot = ModelSlot(cfg, database, background=False, promoted=False, budget=1)
    slot.register()
    with database.connect() as connection:
        assert connection.execute('SELECT waiter_id FROM llm_waiters').fetchone()['waiter_id'] == slot.waiter
    slot.close()
    with database.connect() as connection:
        assert connection.execute('SELECT 1 FROM llm_waiters').fetchone() is None


def test_workshop_confirmation_serializes_and_audits(postgres_state):
    from decimal import Decimal
    from app.modules.cutting.confirmations import ConfirmationRepository
    from app.database.users import UserRepository
    from app.modules.cutting.workshop_errors import ConfirmationConflictError
    from app.modules.cutting.workshop_repository import WorkshopReportRepository
    from app.models.domain import WorkshopRecord
    database, _, _ = postgres_state
    repo = WorkshopReportRepository(database, scope_machine_no='Cutter01')
    confirmations = ConfirmationRepository(database, scope_machine_no='Cutter01')
    now = '2026-11-04T08:00:00+08:00'
    accounts = UserRepository(database)
    users = [new_user(accounts, 'worker-'+str(index)) for index in range(2)]
    record = WorkshopRecord(task_id='task-1', project_code='P1', ship_no='船名', segment_name='301C',
        program_no='1.gen', cut_length=Decimal('5.1'), groove_length=Decimal('0'), work_time=Decimal('90'))
    report = repo.create_daily_report(report_date='2026-11-04',source_mode='demo',records=[record],user=users[0],now=now)
    assert repo.get_daily_report('2026-11-04')['report_id'] == report['report_id']
    barrier = Barrier(2)
    def confirm(user):
        barrier.wait(5)
        try:
            return confirmations.confirm_tasks(task_ids=['task-1'],user=user,now=now,report_id=report['report_id'])
        except ConfirmationConflictError:
            return None
    with ThreadPoolExecutor(2) as executor:
        results = list(executor.map(confirm, users))
    assert sum(result is not None for result in results) == 1
    with database.connect() as connection:
        winner = connection.execute('SELECT worker_id FROM workshop_confirmations').fetchone()['worker_id']
        assert connection.execute('SELECT COUNT(*) AS n FROM workshop_confirmation_audits').fetchone()['n'] == 1
    selected = next(user for user in users if user['user_id']==winner)
    confirmations.revoke_confirmation(task_id='task-1',report_id=report['report_id'],user=selected,reason='误认',now=now)
    assert repo.get_daily_report('2026-11-04')['confirmed_count'] == 0
    assert repo.get_daily_report_records('2026-11-04')[1][0].ship_no == '船名'


def test_automation_email_alarm_dispatch_and_retention(postgres_state):
    from app.modules.automation.repository import AutomationRepository
    from app.modules.alarms.repository import AlarmRepository
    from app.database.definitions import DefinitionRepository
    from app.modules.cutting.dispatch_repository import DispatchRepository
    from app.database.retention import RetentionRepository
    database, _, _ = postgres_state
    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec='seconds')
    user = new_user(UserRepository(database))
    defs = DefinitionRepository(database)
    defs.initialize()
    assert len(defs.list_definitions()) == 3
    auto = AutomationRepository(database)
    schedule = auto.create_schedule(dict(name='日报',report_type='workshop',frequency='daily',run_time='08:00',
        report_period='previous_day',recipients=['test@example.test'],subject_template='日报',chart_type='bar',
        attach_report=True,max_attempts=3,enabled=True,next_run_at=stamp,device_id='Cutter01'),user=user,now=stamp)
    run = auto.reserve_run(schedule, scheduled_for=stamp, report_date='2026-11-04',trigger_type='scheduled',now=stamp,
                           next_run_at=(now+timedelta(days=1)).isoformat())
    assert run
    assert auto.reserve_run(schedule,scheduled_for=stamp,report_date='2026-11-04',trigger_type='scheduled',now=stamp,next_run_at=stamp) is None
    metadata = MetadataRepository(database,device_id='Cutter01')
    metadata.create_job(report_id='report-1',report_date='2026-11-04',project_code=None,ship_no=None,request_id='request-1',created_at=stamp)
    metadata.save_report(report_id='report-1',filename='1.html',relative_path='1.html',file_size=10,sha256='abc',task_count=1,generated_at=stamp,system_version='test')
    auto.attach_report(run['run_id'],'report-1',now=stamp)
    delivery = auto.deliveries.enqueue_delivery('report-1',subject='日报',now=stamp)
    assert delivery
    queue = CoordinationRepository(database)
    owner = queue.acquire('worker:test-consumer',ttl=10)
    with execution_scope(database,'worker:test-consumer',owner):
        claimed = auto.deliveries.claim_delivery(stamp)
        assert claimed['delivery_id'] == delivery['delivery_id']
        assert auto.deliveries.claim_delivery(stamp) is None
        auto.deliveries.mark_delivery_sent(claimed,message_id='test-message',now=stamp)
    assert auto.deliveries.delivery_state(delivery['delivery_id']) == 'sent'
    alarms = AlarmRepository(database,machine_no='Cutter01',source_name='test-source')
    alarms.initialize()
    assert alarms.try_acquire_lease('alarm-owner',now)
    alarms.ingest([dict(alarm_info_id=1,machine_no='Cutter01',alarm_type='PLC',alarm_code='A1',alarm_desc='测试',
        start_time=stamp,remove_time=None)],now=now,cursor=1,debounce_minutes=10,lease_owner='alarm-owner')
    incidents = alarms.list_incidents("open")
    assert len(incidents) == 1
    report_id = alarms.reports.reserve_report(proposed_report_id='alarm-1',emission_key='emission-1',machine_no='Cutter01',
        incident_ids=[incidents[0]['incident_id']],now=stamp,lease_owner='alarm-owner',lease_now=now)
    assert alarms.reports.get_report(report_id)['status'] == 'generating'
    assert alarms.reports.page_reports(monitor_start_at=None,page=1,page_size=20)['total'] == 1
    dispatches = DispatchRepository(database)
    item = dict(document_id='doc',project_id='project',document_no='test.TXT',relative_path='test.TXT',
        machine_ip='127.0.0.1',quantity=1,status='ready',source_mode='mock')
    first, created = dispatches.create_unless_active(item,user=user,now=stamp)
    assert created
    same, created = dispatches.create_unless_active(item,user=user,now=stamp)
    assert not created and same['dispatch_id'] == first['dispatch_id']
    assert dispatches.transition(first['dispatch_id'],expected=['ready'],status='sent',now=stamp)['status'] == 'sent'
    assert dispatches.list(page=1,page_size=20,sent_start=(now-timedelta(days=1)).isoformat(),sent_end=(now+timedelta(days=1)).isoformat())[1] == 1
    dispatch_timezone = 'Asia/Shanghai'
    sent, completed, machines = dispatches.daily_dispatch_counts(
        sent_start=(now-timedelta(days=1)).isoformat(), sent_end=(now+timedelta(days=1)).isoformat(),
        timezone=dispatch_timezone, machine_ip=None,
    )
    assert sent == {now.astimezone(ZoneInfo(dispatch_timezone)).date().isoformat(): 1}
    assert completed == {} and machines == ['127.0.0.1']
    retention = RetentionRepository(database)
    assert retention.cleanup_expired_records(report_cutoff='2000-01-01',analysis_cutoff='2000-01-01',alarm_cutoff='2000-01-01',
        dispatch_cutoff='2000-01-01',audit_cutoff='2000-01-01',queued_at=stamp,batch_size=100)['reports'] == 0

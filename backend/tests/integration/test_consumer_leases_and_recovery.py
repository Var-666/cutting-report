"""P7 ownership and recovery contracts against real, isolated PostgreSQL."""


from tests.postgres_consumer_fixtures import fixture_process
from tests.verified_role_fixtures import verified_deployment
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from time import monotonic, sleep
import pytest
from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.modules.energy.repository import EnergyReportRepository
from app.modules.reports.repository import MetadataRepository
from app.database.postgres import ExecutionLeaseLost
from app.database.postgres_migrations import MigrationError, prepare_consumers
from app.services.worker_status import WorkerStatusReader, background_ready, public_status
from app.worker import WorkerProcess


from tests.consumer_scaling_fixtures import consumers
from tests.consumer_scaling_fixtures import create_report
from tests.consumer_scaling_fixtures import expire
from tests.consumer_scaling_fixtures import scope


def test_real_consumer_excludes_a_second_process_and_releases_its_fixed_lease(postgres_state):
    database, cfg, _ = postgres_state
    process = fixture_process(WorkerProcess, replace(cfg, worker_poll_seconds=.05))
    replacement = fixture_process(WorkerProcess, cfg)
    try:
        process.start()
        deadline = monotonic() + 2
        while not process.report_worker.status()['queue'].get('available'):
            assert monotonic() < deadline
            sleep(.01)
        process._heartbeat()
        status = WorkerStatusReader(database).status()
        assert status['consumer_running_count'] == status['consumer_expected_count'] == 1
        assert [item['lease_name'] for item in status['consumer_instances']] == [CONSUMER_LEASE]
        assert 'configuration' not in repr(public_status(status))
        with pytest.raises(RuntimeError, match='有效 Consumer 租约'):
            fixture_process(WorkerProcess, cfg).start()
        owner = process.owner
        process.stop()
        replacement.start()
        assert replacement.owner != owner
        assert replacement.repository.worker_status(CONSUMER_LEASE)['owner'] == replacement.owner
    finally:
        process.stop()
        replacement.stop()


def test_single_consumer_waits_for_live_legacy_lease_then_recovers_its_task(postgres_state):
    database, cfg, _ = postgres_state
    queue = CoordinationRepository(database)
    previous = queue.acquire('worker:previous-container', ttl=30)
    queue.enqueue('current_refresh', 'Cutter01', {'source_fingerprint': 'source'})
    old_task = queue.claim_task(previous, analysis=False)
    with pytest.raises(RuntimeError, match='停止旧 Consumer'):
        fixture_process(WorkerProcess, cfg).start()
    assert queue.task_counts() == {'running': 1}

    queue.release('worker:previous-container', previous)
    worker = fixture_process(WorkerProcess, cfg)
    try:
        worker.start()
        queue.admit_deferred()
        task = queue.claim_task(worker.owner, analysis=False)
        assert task['task_id'] == old_task['task_id']
        assert task['claim_token'] != old_task['claim_token']
        with pytest.raises(ExecutionLeaseLost):
            queue.finish_task(old_task, previous)
        assert queue.finish_task(task, worker.owner)
    finally:
        worker.stop()


def test_atomic_claim_and_same_line_conflicts_do_not_serialize_other_lines(postgres_state):
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    first, second, third = consumers(database)
    queue.enqueue('current_refresh', 'Cutter01', {'source_fingerprint': 'source'}, key='one')
    barrier = Barrier(2)
    def claim(consumer):
        barrier.wait()
        return queue.claim_task(consumer[1], analysis=False)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(claim, [first, second]))
    assert sum(task is not None for task in results) == 1
    queue.enqueue('current_refresh', 'Cutter01', {'source_fingerprint': 'source'}, key='conflict')
    queue.enqueue('current_refresh', 'Cutter02', {'source_fingerprint': 'other'}, key='other')
    task = queue.claim_task(third[1], analysis=False)
    assert task['device_id'] == 'Cutter02'
    assert queue.claim_task(second[1], analysis=False) is None


def test_recovery_only_moves_expired_tasks_and_old_owner_cannot_finish(postgres_state):
    database, _, _ = postgres_state
    queue = CoordinationRepository(database)
    first, second, third = consumers(database)
    for line in ('Cutter01', 'Cutter02'):
        queue.enqueue('current_refresh', line, {'source_fingerprint': line}, key=line)
    old = queue.claim_task(first[1], analysis=False)
    live = queue.claim_task(second[1], analysis=False)
    queue.recover_tasks(third[1])
    assert queue.task_counts() == {'running': 2}
    expire(database, first)
    queue.recover_tasks(third[1])
    assert queue.task_counts() == {'deferred': 1, 'running': 1}
    queue.admit_deferred()
    taken = queue.claim_task(third[1], analysis=False)
    assert taken['task_id'] == old['task_id'] and taken['attempts'] == old['attempts'] + 1
    with pytest.raises(ExecutionLeaseLost):
        queue.finish_task(old, first[1])
    assert queue.finish_task(taken, second[1]) is None
    assert queue.finish_task(live, second[1]) is not None
    assert queue.finish_task(taken, third[1]) is not None


def test_report_recovery_and_writes_follow_current_owner(postgres_state):
    database, _, _ = postgres_state
    metadata = MetadataRepository(database)
    first, second, third = consumers(database)
    for report_id in ('report-a', 'report-b'):
        create_report(metadata, report_id)
    with scope(database, first):
        old = metadata.claim_next_job('start')
    with scope(database, second):
        live = metadata.claim_next_job('start')
    with scope(database, third):
        assert metadata.recover_interrupted_jobs() == 0
        with pytest.raises(ExecutionLeaseLost):
            metadata.update_status(old['report_id'], 'failed', 'foreign write')
    expire(database, first)
    with scope(database, third):
        assert metadata.recover_interrupted_jobs() == 1
        taken = metadata.claim_next_job('restart')
        assert taken['report_id'] == old['report_id']
        metadata.update_status(taken['report_id'], 'rendering', 'rendering')
        metadata.save_report(report_id=taken['report_id'], filename='report.html', relative_path='new-owner.html',
            file_size=1, sha256='test', task_count=1, generated_at='now', system_version='test')
        metadata.update_status(taken['report_id'], 'completed', 'completed')
        assert metadata.recover_interrupted_jobs() == 0
    with scope(database, first), pytest.raises(ExecutionLeaseLost):
        metadata.update_status(taken['report_id'], 'completed', 'old owner')
    assert metadata.get_job(live['report_id'])['execution_owner'] == second[1]
    assert metadata.get_job(live['report_id'])['status'] == 'querying'
    assert metadata.get_job(taken['report_id'])['relative_path'] == 'new-owner.html'


def test_energy_claims_recover_exactly_one_owner_and_keep_month_identity(postgres_state):
    database, _, _ = postgres_state
    repository = EnergyReportRepository(database)
    first, second, third = consumers(database)
    repository.enqueue_months('source', ['2026-09-01', '2026-10-01'], 'now')
    assert repository.enqueue_months('source', ['2026-09-01', '2026-10-01'], 'now') == 0
    with scope(database, first):
        old = repository.claim_history_month('source', 'now')
    with scope(database, second):
        live = repository.claim_history_month('source', 'now')
    with scope(database, third):
        repository.recover_history_queue('source', 'now')
        assert repository.claim_history_month('source', 'now') is None
    expire(database, first)
    with scope(database, third):
        repository.recover_history_queue('source', 'now')
        taken = repository.claim_history_month('source', 'now')
        assert taken['report_month'] == old['report_month']
        assert taken['claim_token'] != old['claim_token']
        assert not repository.reschedule_history_month(old, 'later', 'now')
        assert repository.reschedule_history_month(taken, 'later', 'now')
    with database.connect() as connection:
        row = connection.execute("SELECT * FROM energy_history_queue WHERE source_key='source' AND report_month=%s", (live['report_month'],)).fetchone()
        assert row['status'] == 'running' and row['execution_owner'] == second[1]


def test_cutover_is_explicit_rejects_live_old_consumer_and_quarantines_unknown_source(postgres_state):
    from app.database.postgres import PostgresDatabase
    database, cfg, migrator = postgres_state
    queue = CoordinationRepository(database)
    owner = queue.acquire('worker', ttl=30)
    queue.enqueue('alarm', 'Cutter01', {}, key='legacy-alarm')
    with pytest.raises(RuntimeError, match='prepare-consumers'):
        fixture_process(WorkerProcess, cfg).start()
    with PostgresDatabase(migrator) as maintenance:
        with pytest.raises(MigrationError):
            prepare_consumers(maintenance)
        queue.release('worker', owner)
        assert prepare_consumers(maintenance)['unverified_source'] == 1
        assert prepare_consumers(maintenance)['unverified_source'] == 0
    queue.require_consumer_cutover()
    with database.connect() as connection:
        row = connection.execute("SELECT status,last_error FROM background_tasks WHERE dedup_key='legacy-alarm'").fetchone()
        assert row == {'status': 'blocked', 'last_error': 'SOURCE_UNVERIFIED'}


def test_unverified_source_task_never_uses_current_connection(postgres_state, monkeypatch):
    database, cfg, _ = postgres_state
    process = fixture_process(WorkerProcess, cfg)
    process.owner = process.repository.acquire(process.lease_name, ttl=30)
    line = process.runtime.database_runtime.current_context.lines['Cutter01']
    monkeypatch.setattr(line.background, 'handle_background', lambda *args: pytest.fail('unverified source executed'))
    try:
        process.repository.enqueue('alarm', 'Cutter01', {}, key='unknown-source')
        with process.scope():
            task = process.repository.claim_task(process.owner, analysis=False)
            process._execute(task)
            process._flush_completions()
        assert process.repository.task_counts() == {'blocked': 1}
    finally:
        process.stop()


def test_diagnostics_follow_the_fixed_consumer_heartbeat(postgres_state):
    from app.models.configuration_contracts import ConfigurationDiagnostics
    from app.runtime.application import build_runtime
    database, cfg, _ = postgres_state
    queue = CoordinationRepository(database)
    runtime = build_runtime(verified_deployment(cfg), role='web')
    try:
        for name in ('scheduler', 'automation', CONSUMER_LEASE):
            owner = queue.acquire(name, ttl=60)
            queue.renew(name, owner, ttl=60, status={'report_alive': True, 'scheduler_alive': True,
                'automation_alive': True, 'email_alive': True, 'queue': {'available': True},
                'configuration': runtime.configuration_diagnostics.observed(owner)})
        status = WorkerStatusReader(database).status()
        assert background_ready(status)
        report = runtime.configuration_diagnostics.report(status)
        ConfigurationDiagnostics.model_validate(report)
        entries = {item['key']: item for item in report['items']}
        for role in ('web', 'worker', 'scheduler', 'automation'):
            assert report['processes'][role]['processed_revision'] == report['saved_revision']
            assert report['processes'][role]['observed_revision'] == report['saved_revision']
            assert entries['PRODUCTION_LINES_JSON']['processes'][role]['matches_saved']
        assert entries['POSTGRES_PASSWORD']['processes']['worker']['status'] == 'unknown'
        assert not report['consistent']  # Masked deployment credentials have no cross-process equality proof.
        assert set(report['processes']['consumers']) == {'consumer'}
        assert set(report['items'][0]['processes']['consumers']) == {'consumer'}
        queue.release(CONSUMER_LEASE, owner)
        stopped = WorkerStatusReader(database).status()
        assert stopped['consumer_running_count'] == 0 and not background_ready(stopped)
        diagnostics = runtime.configuration_diagnostics.report(stopped)
        assert diagnostics['processes']['consumers'] == {}
        assert diagnostics['processes']['worker']['state'] == 'unavailable'
        assert diagnostics['errors'] == ['Consumer运行数量不足：期望1个，当前正常0个，请检查进程与心跳。']
        assert not diagnostics['consistent']
    finally:
        runtime.close()


def test_p6_schema_upgrade_keeps_published_migrations_and_rejects_live_consumers(postgres_state):
    import psycopg
    from app.database.postgres import PostgresDatabase
    from app.database.postgres_migrations import apply_migrations
    database, cfg, migrator = postgres_state
    queue = CoordinationRepository(database)
    with PostgresDatabase(migrator) as maintenance:
        with maintenance.connect() as connection:
            connection.execute('DROP INDEX idx_process_lease_owner')
            connection.execute('ALTER TABLE background_tasks DROP COLUMN claim_token')
            connection.execute("DELETE FROM _postgres_schema_migrations WHERE version='003_consumer_scaling'")
            old = connection.execute('SELECT version,checksum FROM _postgres_schema_migrations ORDER BY version').fetchall()
        owner = queue.acquire('worker', ttl=30)
        with pytest.raises(psycopg.errors.RaiseException, match='Stop all Consumers'):
            apply_migrations(maintenance)
        queue.release('worker', owner)
        versions = apply_migrations(maintenance)
        assert versions[2]['version'] == '003_consumer_scaling'
        assert [item for item in versions if item['version'] != '003_consumer_scaling'] == old
        assert apply_migrations(maintenance) == versions
        assert prepare_consumers(maintenance)['background'] == 0
    database.check_runtime()


def test_consumer_start_waits_for_the_same_maintenance_gate(postgres_state):
    from threading import Event
    from app.database.postgres import PostgresDatabase
    from app.database.postgres_migrations import MIGRATION_LOCK
    database, _, migrator = postgres_state
    entered = Event()
    queue = CoordinationRepository(database)
    def acquire():
        entered.set()
        return queue.acquire('worker:maintenance-race', ttl=30)
    with PostgresDatabase(migrator) as maintenance, ThreadPoolExecutor(1) as pool:
        with maintenance.connect() as connection:
            connection.execute('SELECT pg_advisory_xact_lock(%s)', (MIGRATION_LOCK,))
            future = pool.submit(acquire)
            assert entered.wait(1)
            sleep(.05)
            assert not future.done()
        assert future.result(timeout=3)


def test_failed_report_file_replacement_cleans_own_temporary_file_and_keeps_other_owner(postgres_state, tmp_path, monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    from app.modules.reports.service import ReportService
    database, cfg, _ = postgres_state
    first, second, _ = consumers(database)
    cfg.echarts_vendor_path.parent.mkdir(parents=True)
    cfg.echarts_vendor_path.write_text('/* isolated renderer fixture */')
    service = ReportService(cfg)
    monkeypatch.setattr(service.environment, 'get_template', lambda _: SimpleNamespace(render=lambda **kw:'报告结束'))
    arguments = dict(report_id='same-report', report={'meta':{'report_type':'equipment','report_date':'2026-11-04','title':'设备报表'}}, generated_at=datetime(2026,11,4))
    with scope(database, first):
        saved = service.render(**arguments)
    path = cfg.reports_dir / saved['relative_path']
    with monkeypatch.context() as patch:
        patch.setattr('app.modules.reports.service.os.replace', lambda *args: (_ for _ in ()).throw(OSError('interrupted replacement')))
        with scope(database, second), pytest.raises(OSError):
            service.render(**arguments)
    assert path.read_text() == '报告结束'
    assert first[1] in saved['relative_path']
    assert not list(cfg.reports_dir.rglob('*.tmp'))


@pytest.mark.parametrize('phase', ['execution', 'failure_write'])
def test_lost_report_ownership_never_marks_an_automation_run_failed(phase):
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo
    from app.workers.report_worker import ReportWorker
    failed = []
    def run(job, cancellation_check=None):
        if phase == 'execution':
            raise ExecutionLeaseLost('task moved to another owner')
        raise RuntimeError('generation result was uncertain')
    def update(*args, **kwargs):
        raise ExecutionLeaseLost('task no longer running under this owner')
    worker = ReportWorker(SimpleNamespace(), SimpleNamespace(update_status=update),
        SimpleNamespace(run=run), SimpleNamespace(report_failed=lambda *args:failed.append(args)))
    with pytest.raises(ExecutionLeaseLost):
        worker._process_report({'report_id':'moved-report','device_id':'Cutter01'}, ZoneInfo('Asia/Shanghai'))
    assert failed == []

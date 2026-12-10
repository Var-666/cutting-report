"""Run the P6 lifecycle against the real queue, session pool and role leases."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import multiprocessing
import smtplib
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.database.postgres import ExecutionLeaseLost, execution_lease_name, execution_owner, execution_scope
from app.modules.automation.configuration import AutomationConfigurationRequest
from app.modules.reports.generation.email import EmailReport
from app.runtime.background import BackgroundWorker
from app.services.worker_status import WorkerStatusReader, background_ready
from tests.automation_fixtures import NOW, STAMP, complete_report
from tests.verified_role_fixtures import deployment_for_fixture, verified_deployment


LEASES = ('scheduler', CONSUMER_LEASE, 'automation')


def until(check, *, timeout=15):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if result := check():
            return result
        sleep(.05)
    pytest.fail('background worker did not reach the expected state')


def test_startup_releases_partial_claims_without_starting_on_top_of_legacy_roles(postgres_state):
    database, cfg, _ = postgres_state
    repo = CoordinationRepository(database)
    old = repo.acquire('automation', ttl=30)
    assert old
    worker = BackgroundWorker(verified_deployment(cfg), Event())
    assert worker.run() == 1
    assert worker.runtime.database.pool.closed
    assert repo.worker_status('automation')['owner'] == old
    assert [repo.worker_status(role)['state'] for role in LEASES[:2]] == ['stopped', 'stopped']
    assert not any(repo.task_counts().values())
    repo.release('automation', old)


def test_losing_one_lease_ends_other_duties_and_closes_shared_pool(postgres_state):
    database, cfg, _ = postgres_state
    repo = CoordinationRepository(database)
    reader = WorkerStatusReader(database)
    stop = Event()
    worker = BackgroundWorker(verified_deployment(cfg), stop)
    with ThreadPoolExecutor(max_workers=1) as threads:
        run = threads.submit(worker.run)
        try:
            until(lambda: background_ready(reader.status()))
            old = repo.worker_status('scheduler')['owner']
            repo.release('scheduler', old)
            assert run.result(timeout=14) == 1
            assert worker.runtime.database.pool.closed
            assert all(repo.worker_status(role)['state'] == 'stopped' for role in LEASES)
            until(lambda: not background_ready(reader.status()))
        finally:
            stop.set()


def heartbeat(database, names):
    with database.connect() as connection:
        rows = connection.execute('SELECT name, heartbeat_at FROM process_leases WHERE name=ANY(%s)', (list(names),)).fetchall()
    return {row['name']: row['heartbeat_at'] for row in rows}


def ready_delivery(workflow):
    repository, metadata, service, run = workflow
    assert service._create_report_job(run, NOW)
    report_id = repository.get_run(run['run_id'])['report_id']
    complete_report(metadata, report_id)
    service.report_completed(report_id, NOW)
    repository.set_schedule_enabled(run['schedule_id'], False, next_run_at=STAMP, now=STAMP)
    return repository.deliveries, report_id


class FixtureSMTP:
    def __init__(self, *_args, **_kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass


def use_fixture_renderer(worker):
    # Replace Chromium at the rendering dependency boundary, preserving archive and SMTP processing.
    worker.runtime.automation_service.delivery.email_service.pdf_service = SimpleNamespace(
        render_email=lambda _path, **_kwargs: EmailReport('<body><h1>Report</h1></body>', {}))


@pytest.fixture
def smtp_settings(postgres_state):
    return replace(postgres_state[1], smtp_enabled=True, smtp_host='smtp.fixture.invalid',
                   smtp_from_email='original@example.com', smtp_use_tls=False)


def test_slow_smtp_holds_its_snapshot_and_fence_while_worker_and_scheduler_progress(
        postgres_state, workflow, smtp_settings, monkeypatch):
    database, _, _ = postgres_state
    deliveries, report_id = ready_delivery(workflow)
    stop, entered, resume = Event(), Event(), Event()
    reader = WorkerStatusReader(database)
    coordination = CoordinationRepository(database)
    worker = BackgroundWorker(verified_deployment(smtp_settings), stop)
    use_fixture_renderer(worker)
    runtime = worker.runtime
    for _, component in worker.components:
        assert component.runtime is runtime
        assert component.repository is runtime.coordination
        assert component.runtime.configuration_runtime is runtime.configuration_runtime
        assert component.runtime.database.pool is runtime.database.pool
        assert component.runtime.database_runtime is runtime.database_runtime
    observed = []

    class SMTP(FixtureSMTP):
        def send_message(self, _message):
            assert execution_lease_name() == 'automation'
            owner = execution_owner()
            initial = runtime.configuration_runtime.bound()
            assert initial is not None
            assert initial.publication.automation_settings.smtp_from_email == 'original@example.com'
            entered.set()
            assert resume.wait(30)
            final = runtime.configuration_runtime.bound()
            assert final is initial and owner == execution_owner()
            observed.append(owner)
            return {}

    monkeypatch.setattr(smtplib, 'SMTP', SMTP)
    with ThreadPoolExecutor(max_workers=1) as threads:
        finished = threads.submit(worker.run)
        try:
            assert entered.wait(25), deliveries.delivery_for_report(report_id)['status']
            until(lambda: background_ready(reader.status()))
            old_role = coordination.worker_status('automation')['owner']
            assert deliveries.delivery_for_report(report_id)['status'] == 'sending'
            names = ['scheduler', CONSUMER_LEASE]
            before = heartbeat(database, names)
            updated = runtime.configuration_writer.save_automation(
                AutomationConfigurationRequest(smtp_enabled=True, smtp_host=smtp_settings.smtp_host,
                                               smtp_from_email='new@example.com', smtp_use_tls=False),
                updated_by='test',
            )
            def heartbeats_advanced():
                current = heartbeat(database, names)
                return current.keys() == before.keys() and all(current[name] > before[name] for name in names)
            until(heartbeats_advanced)
            until(lambda: runtime.configuration_runtime.inspect()[0].revision == updated.revision)
            assert runtime.configuration_runtime.inspect()[0].automation_settings.smtp_from_email == 'new@example.com'
            with database.connect() as connection:
                task = connection.execute("SELECT 1 FROM background_tasks WHERE status='completed' LIMIT 1").fetchone()
            assert task
            stop.set()
            until(lambda: coordination.worker_status('automation').get('draining'))
            assert not runtime.database.pool.closed
            assert coordination.acquire('automation', ttl=30) is None
            assert not finished.done()
            assert coordination.worker_status('automation')['owner'] == old_role
        finally:
            resume.set()
            stop.set()
        assert finished.result(timeout=16) == 0
    assert runtime.database.pool.closed
    assert observed == [old_role]
    assert deliveries.delivery_for_report(report_id)['status'] == 'sent'
    assert all(coordination.worker_status(role)['state'] == 'stopped' for role in LEASES)


def serve_until_smtp(cfg, entered):
    class SMTP(FixtureSMTP):
        def send_message(self, _message):
            entered.set()
            Event().wait(90)
            return {}

    smtplib.SMTP = SMTP
    worker = BackgroundWorker(deployment_for_fixture(cfg), Event())
    use_fixture_renderer(worker)
    raise SystemExit(worker.run())


def test_killed_worker_recovers_unconfirmed_mail_without_resending(postgres_state, workflow, smtp_settings):
    database, _, _ = postgres_state
    deliveries, report_id = ready_delivery(workflow)
    deployment = verified_deployment(smtp_settings)
    coordination = CoordinationRepository(database)
    process_context = multiprocessing.get_context('spawn')
    entered = process_context.Event()
    original = process_context.Process(target=serve_until_smtp, args=(smtp_settings, entered))
    original.start()
    try:
        assert entered.wait(25), deliveries.delivery_for_report(report_id)['status']
        sending = deliveries.delivery_for_report(report_id)
        assert sending['status'] == 'sending'
        owner = coordination.worker_status('automation')['owner']
    finally:
        if original.is_alive():
            original.kill()
        original.join(5)
    assert original.exitcode is not None and original.exitcode < 0
    assert deliveries.delivery_for_report(report_id)['status'] == 'sending'
    # Advance expiry only in this randomly provisioned test database.
    with database.connect() as connection:
        connection.execute('UPDATE process_leases SET expires_at=0 WHERE name=ANY(%s)', (list(LEASES),))

    stop = Event()
    worker = BackgroundWorker(deployment, stop)
    reader = WorkerStatusReader(database)
    with ThreadPoolExecutor(max_workers=1) as threads:
        finished = threads.submit(worker.run)
        try:
            until(lambda: background_ready(reader.status()))
            assert coordination.worker_status('automation')['owner'] != owner
            delivery = deliveries.delivery_for_report(report_id)
            assert delivery['status'] == 'unknown' and delivery['attempt_count'] == sending['attempt_count']
            assert deliveries.claim_delivery(STAMP) is None
            with execution_scope(database, 'automation', owner), pytest.raises(ExecutionLeaseLost):
                deliveries.mark_delivery_sent(sending, message_id=sending['message_id'], now=STAMP)
        finally:
            stop.set()
        assert finished.result(timeout=16) == 0

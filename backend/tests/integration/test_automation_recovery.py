from tests.postgres_fixtures import reject_write
from tests.runtime_factories import make_database_services
from tests.automation_fixtures import NOW, STAMP, complete_report
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

from tests.line_fixtures import runtime_line


def test_restart_recovers_reserved_run_and_completed_outbox_once(workflow):
    repository, metadata, service, run = workflow
    # Reservation committed and advanced the schedule, but the process died
    # before create_job. Recovery must use the durable run, not today's schedule.
    assert service.reconcile_runs(NOW) == 1
    report_id = repository.get_run(run["run_id"])["report_id"]
    assert metadata.get_job(report_id)["report_date"] == "2026-09-29"
    assert service.reconcile_runs(NOW) == 0
    complete_report(metadata, report_id)
    # The artifact committed, but the completion callback never ran.
    assert service.reconcile_runs(NOW) == 1
    assert service.reconcile_runs(NOW) == 0
    delivery = repository.deliveries.claim_delivery(STAMP)
    assert delivery is not None
    repository.deliveries.mark_delivery_sent(delivery, message_id="test-id", now=STAMP)
    repository.deliveries.enqueue_delivery(report_id, subject="repeat", now=STAMP)
    assert repository.get_run(run["run_id"])["status"] == "sent"
    assert repository.deliveries.delivery_for_report(report_id)["status"] == "sent"
    assert repository.deliveries.claim_delivery(STAMP) is None


def test_concurrent_recovery_and_manual_enqueue_create_only_one_job(workflow):
    repository, metadata, service, run = workflow
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: service._create_report_job(run, NOW), range(2)))
    assert sorted(results) == [False, True]
    with metadata.connect() as connection:
        assert connection.execute("SELECT COUNT(*) AS count FROM report_jobs").fetchone()['count'] == 1
    assert repository.get_run(run["run_id"])["status"] == "generating"


def test_recovery_isolates_callback_failure_and_repairs_failed_run(workflow, postgres_state):
    repository, metadata, service, run = workflow
    assert service._create_report_job(run, NOW)
    report_id = repository.get_run(run["run_id"])["report_id"]
    metadata.update_status(report_id, "failed", "failed", error_message="query failed")
    assert service.reconcile_runs(NOW) == 1
    assert repository.get_run(run["run_id"])["status"] == "failed"
    complete_report(metadata, report_id)
    with reject_write(postgres_state, 'email_deliveries', event='INSERT'):
        assert service.reconcile_runs(NOW) == 0
        assert repository.deliveries.delivery_for_report(report_id) is None
    assert service.reconcile_runs(NOW) == 1


def test_unknown_device_fails_reserved_run_without_creating_a_job(workflow):
    repository, metadata, service, run = workflow
    with repository.connect() as connection:
        connection.execute("UPDATE scheduled_report_runs SET device_id='missing' WHERE run_id=%s", (run['run_id'],))
    run = repository.get_run(run['run_id'])
    assert not service._create_report_job(run, NOW)
    assert repository.get_run(run['run_id'])['status'] == 'failed'
    assert metadata.list_reports(page=1, page_size=10)[1] == 0


def test_report_preparation_uses_one_operation_snapshot(workflow, state_database):
    from app.modules.cutting.service import QueryService
    from app.modules.cutting.workshop_repository import WorkshopReportRepository
    from tests.runtime_factories import make_pipeline_stub

    _, _, service, run = workflow
    cfg = service.settings
    workshop = WorkshopReportRepository(state_database, scope_machine_no=cfg.report_machine_no)
    pipeline = make_pipeline_stub(query_service=QueryService(cfg))
    selected = runtime_line(replace(service.line_services['Cutter01'].cutting(), workshop=workshop, pipeline=pipeline))
    snapshots = []
    def snapshot():
        snapshots.append(True)
        return make_database_services(lines={'Cutter01': selected})
    service.database_runtime = SimpleNamespace(snapshot=snapshot)
    assert service._create_report_job({**run, 'report_type': 'workshop'}, NOW)
    assert snapshots == [True]
    assert workshop.get_daily_report(run['report_date']) is not None

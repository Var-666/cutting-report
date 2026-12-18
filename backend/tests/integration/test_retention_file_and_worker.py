from __future__ import annotations
import threading
from dataclasses import replace
from app.modules.cutting.confirmations import ConfirmationRepository
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.services.retention_service import RetentionService
from app.workers.retention_worker import RetentionWorker


from tests.retention_fixtures import NOW
from tests.retention_fixtures import OLD
from tests.retention_fixtures import RECENT
from tests.retention_fixtures import _repositories
from tests.retention_fixtures import settings


def test_retention_file_queue_retries_unsafe_paths_without_escaping(state_database, tmp_path) -> None:
    database, *_items, retention, _admin = _repositories(state_database, tmp_path)
    external = tmp_path / "outside.txt"
    external.write_text("keep", encoding="utf-8")
    report_link = tmp_path / "reports" / "outside-link.txt"
    report_link.parent.mkdir(parents=True)
    report_link.symlink_to(external)
    with database.connect() as connection:
        connection.cursor().executemany(
            "\n            INSERT INTO retention_file_deletions (\n                relative_path, category, queued_at, updated_at\n            ) VALUES (%s, 'report', %s, %s)\n            ",
            (
                ("../outside.txt", OLD, OLD),
                ("outside-link.txt", OLD, OLD),
            ),
        )
    cfg = replace(
        settings,
        project_root=tmp_path,
        report_retention_days=0,
        analysis_retention_days=0,
        alarm_retention_days=0,
        dispatch_retention_days=0,
        audit_retention_days=0,
    )

    result = RetentionService(cfg, retention).cleanup_expired(now=NOW)

    assert result["files"] == {"deleted": 1, "missing": 0, "failed": 1}
    assert external.read_text(encoding="utf-8") == "keep"
    assert not report_link.exists()
    queued = retention.list_file_deletions(10)
    assert len(queued) == 1
    assert queued[0]["attempt_count"] == 1
    assert queued[0]["last_error"] == "报告清理路径无效"


def test_retention_worker_runs_immediately_and_stops_cleanly() -> None:
    completed = threading.Event()

    class Service:
        calls = 0
        pending = False

        def has_pending_file_deletions(self):
            return self.pending

        def cleanup_expired(self):
            self.calls += 1
            completed.set()
            return {"skipped": False, "records": {}, "files": {}}

    service = Service()
    worker = RetentionWorker(settings, service)
    worker.start()
    assert completed.wait(1)
    worker.stop()
    assert service.calls == 1
    assert not worker.thread.is_alive()

    disabled = RetentionWorker(
        replace(
            settings,
            report_retention_days=0,
            analysis_retention_days=0,
            alarm_retention_days=0,
            dispatch_retention_days=0,
            audit_retention_days=0,
        ),
        service,
    )
    disabled.start()
    assert not disabled.thread.is_alive()

    service.pending = True
    assert RetentionWorker(disabled.settings, service).enabled


def test_retention_removes_only_expired_device_confirmation_when_task_numbers_match(state_database, tmp_path):
    from tests.workshop_snapshot_fixtures import record
    database, one, metadata, automation, alarms, dispatches, downloads, retention, admin = _repositories(state_database, tmp_path)
    two = WorkshopReportRepository(database, scope_machine_no='Cutter02')
    for repo, generated in ((one, OLD), (two, RECENT)):
        report = repo.create_daily_report(report_date='2026-09-20', source_mode='sqlserver', records=[record('same')], user=admin, now=generated)
        ConfirmationRepository(database, scope_machine_no=repo.scope_machine_no).confirm_task(task_id='same', report_id=report['report_id'], user=admin, now=OLD)
    result = retention.cleanup_expired_records(report_cutoff='2026-01-01', analysis_cutoff=None, alarm_cutoff=None,
        dispatch_cutoff=None, audit_cutoff=None, queued_at=RECENT, batch_size=100)
    assert result['workshop_confirmations'] == 1
    assert ConfirmationRepository(database, scope_machine_no='Cutter01').get_confirmations(['same']) == {}
    assert two.get_daily_report('2026-09-20')['confirmed_count'] == 1
    assert len(ConfirmationRepository(database, scope_machine_no='Cutter02').list_confirmation_audits(task_id='same')) == 1


def test_abandoned_exports_expire_without_removing_active_jobs_or_archives(state_database, tmp_path):
    _, _, metadata, *_, retention, _admin = _repositories(state_database, tmp_path)
    cfg = replace(settings, project_root=tmp_path, report_retention_days=0)
    service = RetentionService(cfg, retention)
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    for key, status, stamp in (
        ('export_abandoned', 'completed', OLD), ('export_failed', 'failed', OLD),
        ('export_pending', 'pending', OLD), ('export_running', 'rendering', OLD),
        ('export_ready', 'completed', NOW.isoformat()),
        ('rpt_archive', 'completed', OLD),
    ):
        metadata.create_job(report_id=key, report_date=stamp[:10], project_code=None,
                            ship_no=None, request_id=key, created_at=stamp)
        if status == 'completed':
            name = f'{key}.html'
            (cfg.reports_dir / name).write_bytes(b'html')
            metadata.save_report(report_id=key, filename=name, relative_path=name, file_size=4,
                                 sha256='0' * 64, task_count=1, generated_at=stamp, system_version='test')
        metadata.update_status(key, status, status, finished_at=stamp if status in ('completed', 'failed') else None)

    service.finish_export('export_ready', device_id='Cutter02', relative_path='export_ready.html')
    service.finish_export('export_ready', device_id='Cutter01', relative_path='previous.html')
    service.cleanup_abandoned_exports(now=NOW)
    assert metadata.get_job('export_failed') is None
    assert metadata.get_job('export_abandoned') is None
    assert not (cfg.reports_dir / 'export_abandoned.html').exists()
    assert metadata.get_job('export_pending')['status'] == 'pending'
    assert metadata.get_job('export_running')['status'] == 'rendering'
    for key in ('export_ready', 'rpt_archive'):
        assert metadata.get_job(key)['status'] == 'completed'
        assert (cfg.reports_dir / f'{key}.html').exists()

from dataclasses import replace
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.api.auth import require_admin
from app.modules.cutting.pipeline import ReportPipeline
from app.modules.cutting.service import QueryService
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.routes import router
from app.workers.report_worker import ReportWorker
from tests.automation_fixtures import NOW, STAMP
from tests.line_fixtures import as_line_services, cutting_settings, source_client
from tests.runtime_factories import make_device_runtime
from tests.web_fixtures import embedded_app, replace_database_services


def test_queued_export_cannot_follow_a_source_switch(state_database, tmp_path):
    settings = cutting_settings(project_root=tmp_path)
    app = embedded_app(settings)
    app.include_router(router)
    app.dependency_overrides[require_admin] = lambda: {"user_id": "admin"}
    metadata = MetadataRepository(state_database, device_id=settings.device_id)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "report-source-test"
        return await call_next(request)

    def publish(cfg):
        pipeline = ReportPipeline(cfg, metadata, query_service=QueryService(cfg, client=source_client(cfg)))
        device = make_device_runtime(settings=cfg, metadata=metadata, pipeline=pipeline)
        replace_database_services(app, lines=as_line_services({cfg.device_id: device}))
        return pipeline

    publish(settings)
    url = f"/api/v1/reports?device_id={settings.device_id}"
    headers = {"Idempotency-Key": str(uuid4())}
    payload = {"report_type": "equipment", "report_date": "2026-09-29"}
    with TestClient(app) as client:
        first = client.post(url, headers=headers, json=payload)
        assert first.status_code == 202
        report_id = first.json()["data"]["report_id"]
        assert client.post(url, headers=headers, json=payload).json()["data"]["report_id"] == report_id
        pipeline = publish(replace(settings, source_fingerprint="other"))
        assert client.post(url, headers=headers, json=payload).status_code == 409

    worker = ReportWorker(pipeline.settings, metadata, pipeline=pipeline)
    worker._process_report(metadata.claim_next_job(STAMP), ZoneInfo(settings.timezone))
    saved = metadata.get_job(report_id)
    assert saved["status"] == "failed" and saved["error_code"] == "REPORT_SOURCE_CHANGED"
    assert saved["relative_path"] is None


def test_manual_reservation_keeps_its_source_before_report_creation(workflow):
    repository, _, service, original = workflow
    manual = service.run_now(original["schedule_id"], NOW)
    line = service.line_services["Cutter01"]
    service.line_services["Cutter01"] = replace(
        line, service=replace(line.service, settings=replace(line.settings, report_machine_no="other"))
    )
    assert not service._create_report_job(repository.get_run(manual["run_id"]), NOW)
    failed = repository.get_run(manual["run_id"])
    assert failed["status"] == "failed" and "来源" in failed["last_error"]
    assert failed["report_id"] is None


def test_legacy_export_without_source_is_not_regenerated_from_current_database(workflow):
    _, metadata, service, _ = workflow
    cfg = service.settings
    metadata.create_job(report_id="legacy", report_type="equipment", report_date="2026-09-29",
                        project_code=None, ship_no=None, request_id="legacy", created_at=STAMP)
    pipeline = ReportPipeline(cfg, metadata, query_service=QueryService(cfg, client=source_client(cfg)))
    worker = ReportWorker(cfg, metadata, pipeline=pipeline)
    worker._process_report(metadata.claim_next_job(STAMP), ZoneInfo(cfg.timezone))
    assert metadata.get_job("legacy")["error_code"] == "REPORT_SOURCE_CHANGED"

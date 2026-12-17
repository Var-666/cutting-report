from tests.runtime_factories import make_device_runtime, make_pipeline_stub
from tests.web_fixtures import embedded_app, replace_database_services
from tests.line_fixtures import source_client
from tests.line_fixtures import as_line_services
from datetime import date
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app.api.auth import require_user
from app.modules.cutting.workshop_routes import router
from tests.line_fixtures import cutting_settings
from app.modules.cutting.confirmations import ConfirmationRepository
from app.database.users import UserRepository
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.models.domain import ReportFilter
from app.modules.cutting.service import QueryService


@pytest.fixture
def service(tmp_path):
    cfg = cutting_settings(project_root=tmp_path, data_source_mode="sqlserver")
    client = source_client(cfg)
    client.fetch_all = lambda sql, parameters: [dict(task_id="new", production_date=parameters[1].date(),
                                                  work_time=60, cut_length=10, source_updated_at=parameters[1])]
    return QueryService(cfg, client=client)


def test_workshop_warmup_and_report_generation_share_query_without_confirming(state_database, service, tmp_path, monkeypatch):
    users = UserRepository(state_database)
    repo = WorkshopReportRepository(state_database, scope_machine_no='Cutter01')
    confirmations = ConfirmationRepository(state_database, scope_machine_no='Cutter01')
    admin = users.bootstrap_admin(username="testadmin", display_name="测试管理员",
                                 password="test-only-password", now="2026-09-03T08:00:00+08:00")
    app = embedded_app()
    app.include_router(router)
    device = make_device_runtime(settings=service.settings, workshop=repo, confirmations=confirmations,
        pipeline=make_pipeline_stub(query_service=service), report_provider=SimpleNamespace(snapshot_service=None))
    replace_database_services(app, lines=as_line_services({'Cutter01': device}))
    app.dependency_overrides[require_user] = lambda: admin

    @app.middleware("http")
    async def add_request_id(request, call_next):
        request.state.request_id = "test"
        return await call_next(request)

    calls = []
    fetch = service.repository.client.fetch_all

    def spy(sql, parameters):
        calls.append(parameters)
        return fetch(sql, parameters)

    monkeypatch.setattr(service.repository.client, "fetch_all", spy)
    with TestClient(app) as client:
        query = {"report_date": "2026-09-03", "warmup": "true", "device_id": "Cutter01"}
        response = client.get('/api/v1/workshop/tasks?device_id=Cutter01', params=query)
        assert response.status_code == 200
        assert response.json()["data"]["report"] is None
        assert repo.get_daily_report("2026-09-03") is None
        assert len(calls) == 1
        response = client.post('/api/v1/workshop/reports?device_id=Cutter01', json={"report_date": "2026-09-03"})
        assert response.status_code == 200
        assert response.json()["data"]["item_count"] > 0
        assert len(calls) == 1
        response = client.get('/api/v1/workshop/tasks?device_id=Cutter01', params=query)
        data = response.json()["data"]
        assert len(calls) == 1
        assert data["total"] > 0
        assert data["confirmed_count"] == 0
        assert data["worker_summaries"] == []
        assert all(not row["confirmed_by"] for row in data["items"])

        worker = users.upsert_external_worker(
            external_id="hr-worker-1",
            company_no="C0018",
            group_no="G0018",
            display_name="张三",
            now="2026-09-03T09:00:00+08:00",
        )
        confirmations.confirm_task(
            task_id=data["items"][0]["task_id"],
            report_id=data["report"]["report_id"],
            user=worker,
            now="2026-09-03T09:05:00+08:00",
        )
        response = client.get('/api/v1/workshop/tasks?device_id=Cutter01', params=query)
        worker_summary = response.json()["data"]["worker_summaries"]
        assert worker_summary[0]["company_no"] == "C0018"
        assert worker_summary[0]["worker_name"] == "张三"
        assert worker_summary[0]["confirmed_task_count"] == 1


def test_warmup_cache_expires_and_separates_dates(service, monkeypatch):
    clock = [0]
    monkeypatch.setattr("app.modules.cutting.service.monotonic", lambda: clock[0])
    first_date, second_date = date(2026, 9, 2), date(2026, 9, 3)
    first = service.prepare_workshop_data(first_date)
    assert service.prepare_workshop_data(first_date) is first
    assert service.prepare_workshop_data(second_date) is not first
    clock[0] = 61
    assert service.prepare_workshop_data(first_date) is not first


def test_empty_warmup_does_not_hide_new_tasks(service, monkeypatch):
    rows = []
    monkeypatch.setattr(service.repository.client, 'fetch_all', lambda *_: rows)
    target = date(2026, 9, 3)
    assert service.prepare_workshop_data(target).workshop_records == []
    rows.append(dict(task_id="new", production_date=target))
    # A fresh source read must be visible immediately, even inside the warmup TTL.
    service.fetch_workshop_data(ReportFilter(target), force=True)
    assert service.prepare_workshop_data(target).workshop_records[0].task_id == "new"


def test_failed_warmup_is_retryable(service, monkeypatch):
    calls = []

    def fetch(sql, parameters):
        calls.append(parameters)
        if len(calls) == 1:
            raise RuntimeError("offline")
        return []

    monkeypatch.setattr(service.repository.client, "fetch_all", fetch)
    with pytest.raises(RuntimeError, match="offline"):
        service.prepare_workshop_data(date(2026, 9, 3))
    assert service.prepare_workshop_data(date(2026, 9, 3)).workshop_records == []

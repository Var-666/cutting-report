"""HTTP contracts at the boundary between routing, validation and workload admission."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from time import monotonic, sleep

from fastapi import APIRouter, Request
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from app.api.route_policy import PolicyRoute, scoped_route
from app.api.validation import Validation
from app.api.workloads import query_requests
from app.core.operations_logging import log_root
from app.core.report_deadline import ReportOperationTimeout
from app.core.sql_capacity import current_sql_identity
from app.database.business_configuration import BusinessConfigurationRepository
from app.deployment_configuration import read_deployment
from app.main import create_app
from tests.site import PASSWORD, Site


def login(client: TestClient) -> None:
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD})
    response.raise_for_status()


def test_invalid_credentials_and_configuration_keep_their_public_error_shapes(site: Site) -> None:
    site.account("admin", "admin")
    marker = "invalid-credential-example"
    with TestClient(create_app(site.deployment)) as client:
        response = client.post("/api/v1/auth/login", json={"username": "admin", "password": [marker]})
        assert response.status_code == 422 and marker not in response.text
        error, = response.json()["detail"]
        assert set(error) == {"loc", "msg", "type"}
        assert error["loc"] == ["body", "password"]
        login(client)
        configuration = "配置输入无效，请检查提交字段"
        request = "请求参数无效，请检查日期、筛选或连接配置"
        for method, path, message in [
            ("PUT", "configuration/llm", "模型配置无效，请检查接口地址、模型 ID 和密钥"),
            ("PUT", "configuration/magic-box", configuration),
            ("PUT", "production-lines", configuration),
            ("PUT", "automation/configuration", configuration),
            ("POST", "database/test-connection", configuration),
            ("PUT", "database/report-cache", configuration),
            ("POST", "database-monitors", "请填写名称、有效的服务器 IP 地址和 1～65535 的整数端口"),
            ("PUT", "database/configuration", request),
            ("POST", "database/sources/test-connection", request),
            ("POST", "database/welding/test-connection", request),
            ("POST", "welding/analysis", request),
            ("POST", "profile-cutting/analysis", request),
        ]:
            response = client.request(method, "/api/v1/" + path, json=[marker])
            assert response.status_code == 422, path
            assert response.json() == {
                "success": False, "error": {"code": "VALIDATION_ERROR", "message": message},
            }, path


def test_all_registered_api_routes_declare_scope_and_safe_validation(tmp_path: Path) -> None:
    app = create_app(read_deployment(tmp_path, {"PYTHON_DOTENV_DISABLED": "1"}))
    scopes = {}
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        if not isinstance(route, APIRoute) or not context.path.startswith("/api/v1/"):
            continue
        assert isinstance(route, PolicyRoute), context.path
        policy = route.policy
        assert policy.sql_scope in {"none", "line", "file_source"}, context.path
        scopes[context.path] = policy.sql_scope
        assert policy.validation in {
            Validation.SAFE_DETAIL, Validation.CALLBACK, Validation.LLM, Validation.CONFIGURATION,
            Validation.DATABASE_MONITOR, Validation.PARAMETERS,
        }, context.path
        if policy.historical:
            assert route.methods == {"GET"}, context.path
    # Check that both directly registered and included routes were visited.
    assert scopes["/api/v1/health"] == scopes["/api/v1/auth/login"] == "none"
    assert scopes["/api/v1/workshop/tasks"] == scopes["/api/v1/database/preview"] == "line"
    assert scopes["/api/v1/cutting/status"] == scopes["/api/v1/cutting/machines"] == "none"
    assert scopes["/api/v1/cutting/files/search"] == scopes["/api/v1/cutting/dispatches/batch"] == "file_source"
    assert scopes["/api/v1/pdm-statistics/report"] == "file_source"


def web_events(site: Site) -> list[dict]:
    return [
        json.loads(line)
        for path in log_root(site.settings.logs_dir).glob("web-*.jsonl")
        for line in path.read_text().splitlines()
    ]


def test_validation_discards_raw_inputs_and_logs_only_the_callback_warning(site: Site) -> None:
    peer = "192.0.2.12"
    BusinessConfigurationRepository(site.db, deployment=site.deployment).update(
        {"magic_box_callback_enabled": True, "magic_box_callback_allowed_ips": [peer]}, updated_by="admin",
    )
    marker = "invalid-example-input"
    with TestClient(create_app(site.deployment), client=(peer, 50000)) as client:
        for path, body in [
            ("integrations/pdm/processing-status", {"file_names": [marker]}),
            ("magic-box/callbacks/task-finished", {"finishTime": marker, "FinishBy": marker}),
        ]:
            response = client.post("/api/v1/" + path, json=body, headers={"X-Request-ID": "req_123456abcdef"})
            assert response.status_code == 422 and marker not in response.text
            errors = response.json()["detail"]
            assert errors and all(set(error) == {"loc", "type", "msg"} for error in errors)
    warning, = [item for item in web_events(site) if item.get("error_code") == "CALLBACK_VALIDATION"]
    assert warning["request_id"] == "req_123456abcdef"
    assert warning["logger"] == "app.main" and marker not in str(warning)


def test_only_matched_routes_enforce_line_capability_and_preserve_request_id(site: Site) -> None:
    headers = {"X-Production-Line": "Cutter01", "X-Request-ID": "req_abcdef123456"}
    with TestClient(create_app(site.deployment)) as client:
        assert client.get("/api/v1/welding/not-a-route", headers=headers).status_code == 404
        denied = client.get("/api/v1/welding/health", headers=headers)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "LINE_CAPABILITY_DENIED"
        assert denied.headers["X-Request-ID"] == headers["X-Request-ID"]
        assert client.get("/api/v1/alarms/status?device_id=Cutter01", headers=headers).status_code == 401


def test_disabled_line_allows_historical_reads_only(site: Site) -> None:
    site.account("admin", "admin")
    repository = BusinessConfigurationRepository(site.db, deployment=site.deployment)
    catalog = repository.read().configuration.production_lines.model_dump(mode="json")
    next(line for line in catalog["lines"] if line["id"] == "Cutter02")["enabled"] = False
    repository.mutate(lambda _: {"production_lines": catalog}, updated_by="admin")
    params = {"device_id": "Cutter02"}
    with TestClient(create_app(site.deployment)) as client:
        login(client)
        for headers in ({}, {"X-Production-Line": "Cutter02"}):
            for path in ("reports", "alarms/incidents", "alarms/reports"):
                client.get("/api/v1/" + path, params=params, headers=headers).raise_for_status()
            view = client.get("/reports/absent/view", params=params, headers=headers)
            assert view.status_code == 404 and view.json()["detail"] == "报告不存在"
            status = client.get("/api/v1/alarms/status", params=params, headers=headers)
            assert status.status_code == (403 if headers else 503)
            delete = client.delete("/api/v1/alarms/reports/absent", params=params, headers=headers)
            assert delete.status_code == (403 if headers else 503)


def test_query_admission_limits_only_the_busy_line_and_preserves_timeout_identity(site: Site) -> None:
    site.account("admin", "admin")
    app = create_app(site.deployment)
    router = APIRouter(route_class=scoped_route("line", line_types=("cutting",)))
    limit = site.settings.sql_line_max_concurrent
    started = Barrier(limit + 1, timeout=5)
    release = Event()

    @query_requests.route(router.post("/hold"))
    def hold(request: Request) -> dict:
        started.wait()
        assert release.wait(10)
        raise ReportOperationTimeout()

    app.include_router(router)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=limit + 1) as workers:
        login(client)
        payload = {"dataset": "summary", "report_date": "2026-10-08"}
        try:
            held = [workers.submit(client.post, "/hold", headers={"X-Production-Line": "Cutter01"})
                    for _ in range(limit)]
            started.wait()
            queued = workers.submit(client.post, "/api/v1/database/preview?device_id=Cutter01", json=payload)
            deadline = monotonic() + 3
            while not app.state.workloads["query"].status()["waiting"]:
                assert not queued.done() and monotonic() < deadline
                sleep(0.01)
            client.post("/api/v1/database/preview?device_id=Cutter02", json=payload).raise_for_status()
            assert not queued.done()
        finally:
            release.set()
        queued.result().raise_for_status()
        for future in held:
            assert future.result().status_code == 504
    events = [item for item in web_events(site) if item.get("error_code") == "OPERATION_TIMEOUT"]
    assert len(events) == limit
    assert all(item["line_id"] == "Cutter01" and item["source_id"] == "cutting-production" for item in events)


def test_file_source_scope_does_not_depend_on_a_status_suffix(site: Site) -> None:
    BusinessConfigurationRepository(site.db, deployment=site.deployment).update(
        {"file_source_key": "cutting-production"}, updated_by="admin",
    )
    app = create_app(site.deployment)
    router = APIRouter(route_class=scoped_route("file_source"))

    @query_requests.route(router.post("/other/status"))
    def source(request: Request) -> dict:
        identity = current_sql_identity.get()
        return {"line": identity.line_id, "source": identity.source_key}

    app.include_router(router)
    with TestClient(app) as client:
        response = client.post("/other/status", headers={"X-Production-Line": "Cutter01"})
        assert response.json() == {"line": None, "source": "cutting-production"}

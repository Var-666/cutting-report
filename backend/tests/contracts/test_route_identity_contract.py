from dataclasses import replace
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.api import designer
from app.api.auth import LoginRequest, login
from app.database.identity_security import AuthenticationError
from app.main import app
from tests.web_fixtures import request_for, embedded_app, database_services, replace_database_services


from tests.route_authorization_fixtures import settings


pytestmark = pytest.mark.usefixtures("shared_web")


def test_unified_login_rejects_a_legacy_local_worker_when_hr_credentials_fail(monkeypatch) -> None:
    class _LocalWorkerRepository:
        def authenticate(self, username, password):
            return {
                "user_id": "usr_local_worker",
                "username": username,
                "display_name": "旧工人",
                "role": "worker",
            }

    class _WorkerAuth:
        def authenticate(self, group_no, password):
            raise AuthenticationError("集团工号或密码错误")

    web = embedded_app(replace(settings, worker_database_auth_enabled=True))
    web.state.runtime.users = _LocalWorkerRepository()
    replace_database_services(web, worker_auth=_WorkerAuth())

    with pytest.raises(HTTPException) as exc_info:
        login(
            LoginRequest(username="old-worker", password="worker-password"),
            request_for(web),
            object(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "账号或密码错误"


def test_unified_login_accepts_local_admin_without_contacting_hr(monkeypatch) -> None:
    class _LocalAdminRepository:
        def authenticate(self, username, password):
            assert (username, password) == ("system-admin", "local-password")
            return {
                "user_id": "usr_local_admin",
                "username": username,
                "display_name": "系统管理员",
                "role": "admin",
                "auth_source": "local",
            }

        def create_session(self, user_id, *, now, hours):
            assert user_id == "usr_local_admin"
            return "local-session-token", "2026-09-12T09:00:00+08:00"

    class _UnusedWorkerAuth:
        def authenticate(self, group_no, password):
            raise AssertionError("本地管理员登录不应访问HR数据库")

    replace_database_services(app, settings=replace(settings, worker_database_auth_enabled=True))
    repository = _LocalAdminRepository()
    app.state.runtime.users = repository
    app.state.runtime.sessions = SimpleNamespace(create_session=repository.create_session)
    replace_database_services(app, worker_auth=_UnusedWorkerAuth())

    response = TestClient(app).post(
        "/api/v1/auth/login",
        json={"username": "system-admin", "password": "local-password"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["user"]["auth_source"] == "local"
    assert response.cookies.get("cutting_session") == "local-session-token"


def test_unified_login_accepts_hr_account_and_keeps_granted_role(monkeypatch) -> None:
    class _HrAccountRepository:
        def authenticate(self, username, password):
            raise AuthenticationError("账号或密码错误")

        def upsert_external_worker(self, **identity):
            assert identity["external_id"] == "9123"
            return {
                "user_id": "usr_hr_admin",
                "username": identity["group_no"],
                "display_name": identity["display_name"],
                "role": "admin",
                "auth_source": "hr_database",
            }

        def create_session(self, user_id, *, now, hours):
            assert user_id == "usr_hr_admin"
            return "hr-session-token", "2026-09-12T09:00:00+08:00"

    class _WorkerAuth:
        def authenticate(self, group_no, password):
            assert (group_no, password) == ("G0021", "p")
            return {
                "external_id": "9123",
                "company_no": "C0007",
                "group_no": "G0021",
                "display_name": "张三",
            }

    replace_database_services(app, settings=replace(settings, worker_database_auth_enabled=True))
    repository = _HrAccountRepository()
    app.state.runtime.users = repository
    app.state.runtime.sessions = SimpleNamespace(create_session=repository.create_session)
    replace_database_services(app, worker_auth=_WorkerAuth())

    response = TestClient(app).post(
        "/api/v1/auth/login",
        json={"username": "G0021", "password": "p"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["user"]["role"] == "admin"
    assert response.json()["data"]["user"]["username"] == "G0021"
    assert response.cookies.get("cutting_session") == "hr-session-token"


@pytest.mark.parametrize("path", ["/api/v1/auth/hr-login", "/api/v1/auth/worker-login"])
def test_worker_login_creates_a_session_from_hr_identity(monkeypatch, path) -> None:
    class _WorkerAuthStub:
        def authenticate(self, group_no, password):
            assert group_no == "G0021"
            assert password == "plain-password"
            return {
                "external_id": "9123",
                "company_no": "C0007",
                "group_no": "G0021",
                "display_name": "张三",
            }

    class _WorkerSessionRepository:
        def upsert_external_worker(self, **identity):
            assert identity["external_id"] == "9123"
            assert "password" not in identity
            return {
                "user_id": "usr_hr_worker",
                "username": "G0021",
                "display_name": "张三",
                "role": "worker",
                "auth_source": "hr_database",
            }

        def create_session(self, user_id, *, now, hours):
            assert user_id == "usr_hr_worker"
            return "safe-session-token", "2026-08-24T21:00:00+08:00"

    replace_database_services(app, worker_auth=_WorkerAuthStub())
    repository = _WorkerSessionRepository()
    app.state.runtime.users = repository
    app.state.runtime.sessions = SimpleNamespace(create_session=repository.create_session)

    response = TestClient(app).post(
        path,
        json={"group_no": " G0021 ", "password": "plain-password"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["user"]["role"] == "worker"
    assert response.cookies.get("cutting_session") == "safe-session-token"


@pytest.mark.parametrize("path", ["/api/v1/auth/hr-login", "/api/v1/auth/worker-login"])
@pytest.mark.parametrize("account", [{}, {"company_no": "C0007"}, {"group_no": " "}, {"group_no": "G" * 65}])
def test_hr_login_requires_a_valid_group_number(path, account) -> None:
    response = TestClient(app).post(path, json={**account, "password": "password"})

    assert response.status_code == 422


@pytest.mark.parametrize("path", ["/admin/home", "/admin/reports/leadership"])
def test_frontend_admin_routes_return_the_spa_shell(path: str) -> None:
    index = database_services(app).settings.frontend_dist_dir / 'index.html'
    index.parent.mkdir(parents=True)
    index.write_text('<html lang="zh-CN"></html>')
    response = TestClient(app).get(path)

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


def test_unknown_api_route_is_not_rewritten_to_the_spa() -> None:
    response = TestClient(app).get("/api/v1/not-a-real-route")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_demo_flag_never_bypasses_sqlserver_designer_token(monkeypatch) -> None:
    sqlserver_settings = replace(
        settings,
        data_source_mode="sqlserver",
        demo_mode=True,
        sql_workbench_admin_token="",
    )
    request = request_for(embedded_app(sqlserver_settings))

    with pytest.raises(HTTPException) as exc_info:
        designer._require_admin_token(None, request)

    assert exc_info.value.status_code == 503


def test_demo_designer_uses_admin_session_without_a_second_token(monkeypatch) -> None:
    demo_settings = replace(
        settings,
        data_source_mode="demo",
        demo_mode=True,
        sql_workbench_admin_token="",
    )
    request = request_for(embedded_app(demo_settings))

    assert designer._require_admin_token(None, request) is None

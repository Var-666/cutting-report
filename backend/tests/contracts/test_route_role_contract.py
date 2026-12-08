import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.api.auth import require_admin, require_user, require_worker
from app.main import app
from tests.web_fixtures import replace_database_services


from tests.route_authorization_fixtures import ADMIN_PREFIXES
from tests.route_authorization_fixtures import _SessionStub
from tests.route_authorization_fixtures import _api_routes
from tests.route_authorization_fixtures import _dependency_calls
from tests.route_authorization_fixtures import _route
from tests.route_authorization_fixtures import settings


pytestmark = pytest.mark.usefixtures("shared_web")


def test_all_management_routes_require_an_admin_session() -> None:
    protected = [
        route
        for route in _api_routes()
        if route.path.startswith(ADMIN_PREFIXES)
    ]

    assert protected
    for route in protected:
        assert require_admin in _dependency_calls(route), route.path


def test_workshop_routes_keep_the_intended_role_split() -> None:
    for path, method in (
        ("/api/v1/workshop/latest-date", "GET"),
        ("/api/v1/workshop/reports", "POST"),
        ("/api/v1/workshop/tasks", "GET"),
    ):
        assert require_user in _dependency_calls(_route(path, method))

    confirmation = _route("/api/v1/workshop/tasks/{task_id}/confirm", "POST")
    assert require_worker in _dependency_calls(confirmation)
    batch_confirmation = _route("/api/v1/workshop/tasks/confirm", "POST")
    assert require_worker in _dependency_calls(batch_confirmation)
    revocation = _route("/api/v1/workshop/tasks/{task_id}/revoke", "POST")
    assert require_worker in _dependency_calls(revocation)
    correction = _route("/api/v1/workshop/tasks/{task_id}/correct", "POST")
    assert require_admin in _dependency_calls(correction)
    audits = _route("/api/v1/workshop/confirmation-audits", "GET")
    assert require_admin in _dependency_calls(audits)


def test_request_cancellation_requires_a_signed_in_user() -> None:
    cancellation = _route("/api/v1/requests/{request_id}/cancel", "POST")

    assert require_user in _dependency_calls(cancellation)


def test_public_bootstrap_login_and_health_routes_stay_public() -> None:
    for path, method in (
        ("/api/v1/auth/status", "GET"),
        ("/api/v1/auth/bootstrap", "POST"),
        ("/api/v1/auth/login", "POST"),
        ("/api/v1/auth/hr-login", "POST"),
        ("/api/v1/auth/worker-login", "POST"),
        ("/api/v1/health", "GET"),
    ):
        assert require_admin not in _dependency_calls(_route(path, method))


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/reports",
        "/api/v1/reports/not-found/download?format=pdf",
        "/api/v1/database/status",
        "/api/v1/designer/published-definitions",
        "/api/v1/leadership-report?report_month=2026-08",
        "/api/v1/equipment-report?report_date=2026-08-18",
        "/api/v1/energy-report/day?report_date=2026-08-18",
        "/api/v1/energy-report/tasks?report_date=2026-08-18",
        "/api/v1/energy-report/month?report_month=2026-08",
        "/api/v1/analysis/latest?report_type=workshop&report_date=2026-08-18",
        "/api/v1/options/projects?report_date=2026-08-18",
        "/api/v1/automation/status",
        "/api/v1/alarms/status",
        "/api/v1/llm-usage",
        "/api/v1/cutting/status",
        "/api/v1/conditions/cutting_files/schema",
        "/reports/not-found/view",
    ],
)
def test_anonymous_requests_cannot_reach_management_endpoints(
    path: str, monkeypatch
) -> None:
    app.state.runtime.sessions = _SessionStub()
    replace_database_services(app, settings=settings)

    response = TestClient(app).get(path)

    assert response.status_code == 401
    assert response.headers["x-session-expired"] == "1"


@pytest.mark.parametrize('path', [
    '/api/v1/database/status',
    '/api/v1/analysis/latest?report_type=workshop&report_date=2026-08-18',
])
def test_worker_session_cannot_reach_management_endpoints(monkeypatch, path) -> None:
    worker = {
        "user_id": "usr_worker",
        "username": "worker",
        "display_name": "工人",
        "role": "worker",
        "active": True,
        "created_at": "2026-08-21T08:00:00+08:00",
    }
    app.state.runtime.sessions = _SessionStub(worker)
    client = TestClient(app)
    client.cookies.set("cutting_session", "worker-session")

    response = client.get(path)

    assert response.status_code == 403


def test_anonymous_user_cannot_request_report_analysis(monkeypatch) -> None:
    app.state.runtime.sessions = _SessionStub()

    response = TestClient(app).post(
        "/api/v1/analysis",
        json={
            "report_type": "leadership",
            "report_date": "2026-08-01",
            "force": False,
        },
    )

    assert response.status_code == 401


def test_worker_cannot_pass_admin_dependency() -> None:
    with pytest.raises(HTTPException) as exc_info:
        require_admin({"role": "worker"})

    assert exc_info.value.status_code == 403

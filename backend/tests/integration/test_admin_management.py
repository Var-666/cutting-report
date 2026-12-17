import pytest
from fastapi.testclient import TestClient

from tests.web_fixtures import app, replace_database_services


pytestmark = pytest.mark.usefixtures("shared_web")


class _AdminRepository:
    def __init__(self, admin: dict | None) -> None:
        self.admin = admin
        self.grants = []

    def user_for_session(self, _token, *, now):
        return self.admin

    def verify_local_user_password(self, user_id, password):
        assert self.admin is not None
        assert user_id == self.admin["user_id"]
        return password == "current-password"

    def grant_external_admin(self, *, identity, operator, now):
        self.grants.append((identity, operator, now))
        return {
            "user_id": "usr_hr_admin",
            **identity,
            "username": identity["group_no"],
            "role": "admin",
            "auth_source": "hr_database",
            "active": True,
            "created_at": now,
        }


class _HrDirectory:
    current_group = "G0001"
    authenticated_id = "7001"

    def __init__(self) -> None:
        self.find_calls = []
        self.auth_calls = []
        self.session_calls = []

    def cached_session_identity_available(self, external_id, *, force=False):
        return None

    def session_identity_available(self, external_id, *, force=False):
        self.session_calls.append((external_id, force))
        return True

    def find_person(self, external_id):
        self.find_calls.append(external_id)
        if external_id == "7001" and not self.current_group:
            return None
        return {
            "external_id": external_id,
            "company_no": "C0007",
            "group_no": self.current_group if external_id == "7001" else "G0021",
            "display_name": "张三",
        }

    def authenticate(self, group_no, password):
        self.auth_calls.append((group_no, password))
        if group_no != 'G0001' or password != 'hr-password':
            from app.database.identity_security import AuthenticationError
            raise AuthenticationError('集团工号或密码错误')
        return {
            "external_id": self.authenticated_id,
            "company_no": "C0001",
            "group_no": group_no,
            "display_name": "当前管理员",
        }


def _local_admin() -> dict:
    return {
        "user_id": "usr_local_admin",
        "username": "emergency-admin",
        "display_name": "应急管理员",
        "role": "admin",
        "auth_source": "local",
        "external_id": None,
        "company_no": None,
        "active": True,
        "created_at": "2026-09-09T08:00:00+08:00",
    }


def grant_admin(current, password, directory):
    repository = _AdminRepository(current)
    app.state.runtime.users = app.state.runtime.sessions = repository
    replace_database_services(app, worker_auth=directory)
    client = TestClient(app)
    if current is not None:
        client.cookies.set("cutting_session", "session")
    response = client.post("/api/v1/auth/admins", json={"external_id": "9123", "current_password": password})
    return response, repository.grants


def test_grant_hr_admin_requires_current_local_admin_password():
    directory = _HrDirectory()
    response, grants = grant_admin(_local_admin(), "current-password", directory)
    assert response.status_code == 201
    assert response.json()["data"]["role"] == "admin"
    assert directory.find_calls == ["9123"]
    assert grants[0][0]["display_name"] == "张三"


def test_wrong_current_password_cannot_grant_admin():
    directory = _HrDirectory()
    response, grants = grant_admin(_local_admin(), "wrong-password", directory)
    assert response.status_code == 401
    assert response.json()["detail"] == "当前管理员密码错误"
    assert "x-session-expired" not in response.headers
    assert directory.find_calls == []
    assert grants == []


def hr_admin(group):
    return {**_local_admin(), "user_id": "usr_current_hr_admin", "username": "G-old",
            "group_no": group, "company_no": "C-old", "external_id": "7001", "auth_source": "hr_database"}


@pytest.mark.parametrize("stored_group_no", [None, "G0001", "G-old"])
@pytest.mark.parametrize(("password", "expected_status"), [("hr-password", 201), ("wrong-password", 401)])
def test_hr_admin_password_is_verified_against_hr_before_grant(monkeypatch, stored_group_no, password, expected_status):
    # Session validation must release the slot before the grant reauthenticates.
    monkeypatch.setattr(app.state.workloads["authentication"], "limit", 1)
    directory = _HrDirectory()
    response, grants = grant_admin(hr_admin(stored_group_no), password, directory)
    assert response.status_code == expected_status
    assert directory.auth_calls == [("G0001", password)]
    assert directory.session_calls == [("7001", True)]
    assert directory.find_calls == (["7001", "9123"] if expected_status == 201 else ["7001"])
    assert bool(grants) == (expected_status == 201)


def test_legacy_hr_admin_cannot_reauthenticate_as_another_identity():
    directory = _HrDirectory()
    directory.authenticated_id = "someone-else"
    response, grants = grant_admin(hr_admin(None), "hr-password", directory)
    assert response.status_code == 401
    assert directory.auth_calls == [("G0001", "hr-password")]
    assert not grants


def test_hr_admin_cannot_use_stored_group_when_current_person_is_unavailable():
    directory = _HrDirectory()
    directory.current_group = None
    response, grants = grant_admin(hr_admin("G-old"), "hr-password", directory)
    assert response.status_code == 401
    assert directory.auth_calls == []
    assert not grants


def test_anonymous_user_cannot_manage_admin_permissions():
    response, grants = grant_admin(None, "password", _HrDirectory())
    assert response.status_code == 401
    assert not grants

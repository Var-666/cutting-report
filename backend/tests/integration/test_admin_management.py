from tests.web_fixtures import replace_database_services
from threading import BoundedSemaphore
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


from tests.web_fixtures import app


pytestmark = pytest.mark.usefixtures("shared_web")


class _AdminRepository:
    def __init__(self, admin: dict, *, password_valid: bool = True) -> None:
        self.admin = admin
        self.password_valid = password_valid
        self.grants = []

    def user_for_session(self, _token, *, now):
        return self.admin

    def verify_local_user_password(self, user_id, password):
        assert user_id == self.admin["user_id"]
        return self.password_valid and password == "current-password"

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
        return {
            "external_id": external_id,
            "company_no": "C0007",
            "group_no": "G0001" if external_id == "7001" else "G0021",
            "display_name": "张三",
        }

    def authenticate(self, group_no, password):
        self.auth_calls.append((group_no, password))
        if group_no != 'G0001' or password != 'hr-password':
            from app.database.identity_security import AuthenticationError
            raise AuthenticationError('集团工号或密码错误')
        return {
            "external_id": "7001",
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


def test_grant_hr_admin_requires_current_local_admin_password(monkeypatch) -> None:
    repository = _AdminRepository(_local_admin())
    directory = _HrDirectory()
    app.state.runtime.users = repository
    app.state.runtime.sessions = SimpleNamespace(user_for_session=repository.user_for_session)
    replace_database_services(app, worker_auth=directory)
    client = TestClient(app)
    client.cookies.set("cutting_session", "session")

    response = client.post(
        "/api/v1/auth/admins",
        json={"external_id": "9123", "current_password": "current-password"},
    )

    assert response.status_code == 201
    assert response.json()["data"]["role"] == "admin"
    assert directory.find_calls == ["9123"]
    assert repository.grants[0][0]["display_name"] == "张三"


def test_wrong_current_password_cannot_grant_admin(monkeypatch) -> None:
    repository = _AdminRepository(_local_admin(), password_valid=False)
    directory = _HrDirectory()
    app.state.runtime.users = repository
    app.state.runtime.sessions = SimpleNamespace(user_for_session=repository.user_for_session)
    replace_database_services(app, worker_auth=directory)
    client = TestClient(app)
    client.cookies.set("cutting_session", "session")

    response = client.post(
        "/api/v1/auth/admins",
        json={"external_id": "9123", "current_password": "wrong-password"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "当前管理员密码错误"
    assert "x-session-expired" not in response.headers
    assert directory.find_calls == []
    assert repository.grants == []


@pytest.mark.parametrize('stored_group_no', [None, 'G0001', 'G-old'])
@pytest.mark.parametrize(('password', 'expected_status'), [('hr-password', 201), ('wrong-password', 401)])
def test_hr_admin_password_is_verified_against_hr_before_grant(monkeypatch, stored_group_no, password, expected_status) -> None:
    # Dependency HR revalidation must release its slot before endpoint reauthentication.
    monkeypatch.setattr(app.state.workloads['authentication'], "_slots", BoundedSemaphore(1))
    current = {
        **_local_admin(),
        "user_id": "usr_current_hr_admin",
        "username": "G0001",
        "group_no": stored_group_no,
        "company_no": "C0001",
        "external_id": "7001",
        "auth_source": "hr_database",
    }
    repository = _AdminRepository(current)
    directory = _HrDirectory()
    app.state.runtime.users = repository
    app.state.runtime.sessions = SimpleNamespace(user_for_session=repository.user_for_session)
    replace_database_services(app, worker_auth=directory)
    client = TestClient(app)
    client.cookies.set("cutting_session", "session")

    response = client.post(
        "/api/v1/auth/admins",
        json={"external_id": "9123", "current_password": password},
    )

    assert response.status_code == expected_status
    assert directory.auth_calls == [("G0001", password)]
    assert directory.session_calls == [("7001", True)]
    assert directory.find_calls == (['7001', '9123'] if expected_status == 201 else ['7001'])
    assert bool(repository.grants) == (expected_status == 201)


def test_anonymous_user_cannot_manage_admin_permissions(monkeypatch) -> None:
    class _AnonymousRepository:
        def user_for_session(self, _token, *, now):
            return None

    app.state.runtime.sessions = _AnonymousRepository()
    response = TestClient(app).post(
        "/api/v1/auth/admins",
        json={"external_id": "9123", "current_password": "password"},
    )

    assert response.status_code == 401


def test_legacy_hr_admin_uses_current_hr_group_number_for_password_check(monkeypatch):
    from types import SimpleNamespace
    from pydantic import SecretStr
    from app.api import auth
    calls = []
    directory = SimpleNamespace(
        find_person=lambda external_id: calls.append(('find', external_id)) or {'group_no': 'G-current'},
        authenticate=lambda group_no, password: calls.append(('authenticate', group_no, password)) or {'external_id': 'person'},
    )
    monkeypatch.setattr(auth, 'runtime_state', lambda request: SimpleNamespace(worker_auth=directory))
    auth._verify_current_admin_password(SimpleNamespace(), {'auth_source': 'hr_database', 'external_id': 'person',
        'company_no': 'C-old', 'group_no': None}, SecretStr('hr-password'))
    assert calls == [('find', 'person'), ('authenticate', 'G-current', 'hr-password')]


def test_legacy_hr_admin_cannot_reauthenticate_as_another_identity(monkeypatch):
    import pytest
    from types import SimpleNamespace
    from pydantic import SecretStr
    from fastapi import HTTPException
    from app.api import auth
    directory = SimpleNamespace(find_person=lambda external_id: {'group_no': 'G-current'},
        authenticate=lambda group_no, password: {'external_id': 'someone-else'})
    monkeypatch.setattr(auth, 'runtime_state', lambda request: SimpleNamespace(worker_auth=directory))
    with pytest.raises(HTTPException) as error:
        auth._verify_current_admin_password(SimpleNamespace(), {'auth_source': 'hr_database', 'external_id': 'person',
            'group_no': None}, SecretStr('hr-password'))
    assert error.value.status_code == 401


def test_hr_admin_cannot_use_stored_group_when_current_person_is_unavailable(monkeypatch):
    from types import SimpleNamespace
    from pydantic import SecretStr
    from fastapi import HTTPException
    from app.api import auth
    directory = SimpleNamespace(find_person=lambda key: None)
    monkeypatch.setattr(auth, 'runtime_state', lambda request: SimpleNamespace(worker_auth=directory))
    with pytest.raises(HTTPException) as error:
        auth._verify_current_admin_password(SimpleNamespace(), {'auth_source': 'hr_database', 'external_id': 'person',
            'group_no': 'G-old'}, SecretStr('hr-password'))
    assert error.value.status_code == 401

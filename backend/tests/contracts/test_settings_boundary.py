from dataclasses import replace
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.auth import router
from app.main import create_app
from tests.verified_role_fixtures import verified_deployment
from tests.line_fixtures import configuration
from tests.web_fixtures import embedded_app
from tests.runtime_factories import install_runtime, make_application_runtime, make_database_services


def test_health_reads_the_deployment_of_each_running_application(postgres_state, baseline_state):
    first = create_app(verified_deployment(replace(postgres_state[1], app_version='1.0.0')))
    second = create_app(verified_deployment(replace(baseline_state[1], app_version='2.0.0')))
    with TestClient(first) as a, TestClient(second) as b:
        for client, version in [(a, '1.0.0'), (b, '2.0.0'), (a, '1.0.0')]:
            response = client.get('/api/v1/health')
            assert response.status_code == 200
            assert response.json()['data']['version'] == version


def test_login_uses_same_snapshot_for_hr_and_session_settings(tmp_path):
    settings = configuration(tmp_path, worker_database_auth_enabled=True, auth_session_hours=7, auth_cookie_secure=True)
    updated = replace(settings, worker_database_auth_enabled=False, auth_session_hours=2, auth_cookie_secure=False)
    identity = {'user_id': 'hr-worker', 'role': 'worker'}
    hr_calls, session_hours = [], []

    def authenticate_hr(username, password):
        hr_calls.append((username, password))
        return identity

    current = make_database_services(settings=settings, worker_auth=SimpleNamespace(authenticate=authenticate_hr))
    original = current

    def authenticate_local(*_args):
        nonlocal current
        current = replace_context
        return {'user_id': 'local-worker', 'role': 'worker'}

    def create_session(user_id, *, now, hours):
        assert user_id == 'hr-worker'
        session_hours.append(hours)
        return 'session', 'expires'

    replace_context = make_database_services(settings=updated)
    app = embedded_app(settings)
    install_runtime(app, make_application_runtime(
        database_runtime=SimpleNamespace(snapshot=lambda: current),
        users=SimpleNamespace(authenticate=authenticate_local, upsert_external_worker=lambda **_: identity),
        sessions=SimpleNamespace(create_session=create_session),
    ))

    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'settings-boundary'
        return await call_next(request)

    app.include_router(router)
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/login', json={'username': 'worker', 'password': 'test'})
    assert response.status_code == 200 and response.json()['data']['user'] == identity
    assert current is not original and hr_calls == [('worker', 'test')]
    assert session_hours == [7]
    assert 'Max-Age=25200' in response.headers['set-cookie'] and 'Secure' in response.headers['set-cookie']

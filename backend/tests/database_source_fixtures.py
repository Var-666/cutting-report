from tests.verified_role_fixtures import verified_deployment, deployment_for_fixture
from tests.web_fixtures import embedded_app
from tests.postgres_fixtures import state_settings
import pytest
from fastapi.testclient import TestClient
from app.api import database
from app.api.auth import require_admin
from app.config import Settings
from tests.line_fixtures import configuration
from app.models.database_sources import DatabaseSourceConfig, DatabaseSourceRequest
from app.runtime.application import build_runtime


settings = Settings()


def source(source_id='quality', engine='sqlserver', **updates):
    return DatabaseSourceRequest(id=source_id, name='质量检测', engine=engine, host='isolated-host',
        port=1433 if engine == 'sqlserver' else 3306, database='isolated-db', username='reader',
        password='private-password', **updates)


def config(payload):
    return DatabaseSourceConfig.model_validate(payload.model_dump())


@pytest.fixture
def runtime(postgres_state, tmp_path):
    cfg = configuration(tmp_path)
    state = build_runtime(verified_deployment(state_settings(cfg,postgres_state)), role='web')
    yield state
    state.close()


def update(payload, **values):
    return DatabaseSourceRequest.model_validate({**payload.model_dump(), **values})


# Separate processes exercise the actual settings_file_lock, not only its thread mutex.
def _save_process(cfg, payload, ready, go):
    state = build_runtime(deployment_for_fixture(cfg), role='web')
    ready.put(True)
    go.wait(10)
    state.configuration_writer.save_source(DatabaseSourceRequest.model_validate(payload), create=True, updated_by="process-fixture")
    state.close()


class FakeConnection:
    def __init__(self, pool):
        self.pool = pool
    def start_transaction(self, **values):
        self.pool.transactions.append(values)
    def rollback(self):
        pass
    def close(self):
        self.pool.returns += 1
    def cursor(self, **kwargs):
        pool = self.pool
        class Cursor:
            def execute(self, sql, values):
                pool.queries.append((sql, values, kwargs))
            def fetchmany(self, limit):
                return [{'connected': 1}]
            def close(self):
                pass
        return Cursor()


class FakePool:
    def __init__(self, **values):
        self.values = values
        self.transactions, self.queries = [], []
        self.returns = self.drained = 0
    def get_connection(self):
        return FakeConnection(self)
    def _remove_connections(self):
        self.drained += 1


@pytest.fixture
def pools(monkeypatch):
    import mysql.connector.pooling
    made = []
    def create(**values):
        pool = FakePool(**values)
        made.append(pool)
        return pool
    monkeypatch.setattr(mysql.connector.pooling, 'MySQLConnectionPool', create)
    return made


@pytest.fixture
def http(runtime):
    from app.main import safe_connection_validation
    from fastapi.exceptions import RequestValidationError
    app = embedded_app()
    app.state.runtime = runtime
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin', 'user_id': 'fixture-admin'}
    app.include_router(database.router)
    app.add_exception_handler(RequestValidationError, safe_connection_validation)
    @app.middleware('http')
    async def context(request, call_next):
        request.state.request_id = 'source-contract'
        return await call_next(request)
    with TestClient(app) as client:
        yield app, client

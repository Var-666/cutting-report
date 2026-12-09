from tests.runtime_factories import make_device_runtime
from tests.web_fixtures import embedded_app, replace_database_services
from tests.line_fixtures import as_line_services, cutting_settings
from types import SimpleNamespace
from fastapi.testclient import TestClient
import pytest
from app.api.auth import optional_user
from app.modules.dispatch.routes import router as cutting_router
from app.config import Settings
from app.modules.pdm.repository import MockPdmRepository
from app.models.conditions import ConditionGroup
from app.modules.dispatch.service import CuttingDispatchService
from app.services.file_source import DisabledFileSource


settings = Settings()


def rule(field, operator, value=None):
    return {"field": field, "operator": operator, "value": value}


def group(*rules, logic="and"):
    return ConditionGroup.model_validate({"logic": logic, "rules": list(rules)})


class SqlClient:
    def __init__(self):
        self.calls = []

    def fetch_all(self, sql, params):
        self.calls.append((sql, params))
        return [{"total": 7}] if sql.startswith("SELECT COUNT(*) AS total") else []


@pytest.fixture
def api(tmp_path):
    cfg = cutting_settings(project_root=tmp_path)
    pdm = MockPdmRepository()
    app = embedded_app()
    app.include_router(cutting_router)
    replace_database_services(app, lines=as_line_services({cfg.device_id: make_device_runtime(settings=cfg)}))
    replace_database_services(app, cutting_dispatch=CuttingDispatchService(cfg, pdm, SimpleNamespace(), DisabledFileSource()))
    app.dependency_overrides[optional_user] = lambda: {"role": "admin", "user_id": "tests"}

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "conditions-test"
        return await call_next(request)

    return app, TestClient(app)

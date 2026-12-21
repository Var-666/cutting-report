from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.models.database_sources import DatabaseSourceConfig
from app.modules.pdm.project_preferences import PdmProjectPreferences
from tests.site import PASSWORD, isolated_site

URL = "/api/v1/pdm-statistics/project-preference"


def test_account_project_preferences_survive_login_and_are_private(tmp_path: Path) -> None:
    source = DatabaseSourceConfig(id="pdm", name="PDM", engine="sqlserver", host="pdm.invalid",
                                  port=1433, database="demo", username="reader", password="test", enabled=True)
    with isolated_site(tmp_path, pdm=source) as site, TestClient(create_app(site.deployment)) as client:
        def login(name: str) -> None:
            client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD}).raise_for_status()

        first = site.account("first", "admin")
        other = site.account("other", "admin")
        site.account("worker")
        assert client.get(URL).status_code == 401
        login("worker")
        assert client.put(URL, json={"projects": ["p1"]}).status_code == 403
        client.post("/api/v1/auth/logout").raise_for_status()
        login("first")
        assert client.get(URL).json()["data"] == {"projects": []}
        assert client.put(URL, json={"user_id": other["user_id"], "projects": ["p1"]}).status_code == 422
        assert client.put(URL, json={"projects": ["p1", "p2", "p1"]}).json()["data"] == {"projects": ["p1", "p2"]}
        assert PdmProjectPreferences(site.db).read(first["user_id"], "unrelated-source") == []
        client.post("/api/v1/auth/logout").raise_for_status()
        login("other")
        assert client.get(URL).json()["data"] == {"projects": []}
        client.put(URL, json={"projects": ["p3"]}).raise_for_status()
        client.post("/api/v1/auth/logout").raise_for_status()
        login("first")
        assert client.get(URL).json()["data"] == {"projects": ["p1", "p2"]}
        client.put(URL, json={"projects": ["p2"]}).raise_for_status()
        assert client.get(URL).json()["data"] == {"projects": ["p2"]}
        client.put(URL, json={"projects": []}).raise_for_status()
        assert client.get(URL).json()["data"] == {"projects": []}
        client.post("/api/v1/auth/logout").raise_for_status()
        login("other")
        assert client.get(URL).json()["data"] == {"projects": ["p3"]}

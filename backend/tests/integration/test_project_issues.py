from fastapi.testclient import TestClient

from app.main import create_app
from tests.site import PASSWORD, Site


URL = "/api/v1/project-issues"


def sign_in(client: TestClient, name: str) -> None:
    client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD}).raise_for_status()


def test_shared_checklist_preserves_author_and_rejects_stale_edits(site: Site) -> None:
    owner = site.account("manager", "admin")
    site.account("planner", "admin")
    with TestClient(create_app(site.deployment)) as client:
        sign_in(client, "manager")
        assert client.get(URL).json()["data"] == []
        assert client.post(URL, json={"title": "  "}).status_code == 422
        assert client.post(URL, json={"title": "检查", "author_id": "other"}).status_code == 422
        issue = client.post(URL, json={"title": "  核对日报  "}).json()["data"]
        assert issue["title"] == "核对日报" and issue["completed_at"] is None
        assert issue["author_id"] == owner["user_id"] and issue["author_name"] == "manager"
        item = f'{URL}/{issue["issue_id"]}'
        client.post("/api/v1/auth/logout").raise_for_status()
        sign_in(client, "planner")
        assert client.get(URL).json()["data"] == [issue]
        changes = {"title": "核对日报", "notes": "与车间明细一致", "completed": True, "revision": 1}
        done = client.put(item, json=changes).json()["data"]
        assert done["completed_at"] and done["author_name"] == "manager"
        assert done["revision"] == 2 and done["notes"] == changes["notes"]
        assert client.delete(item, params={"revision": 2}).status_code == 403
        other = client.post(URL, json={"title": "补录数据"}).json()["data"]
        assert other["author_name"] == "planner"
        client.post("/api/v1/auth/logout").raise_for_status()
        sign_in(client, "manager")
        assert client.get(URL).json()["data"] == [other, done]
        assert client.put(item, json={**changes, "notes": "旧内容"}).status_code == 409
        assert client.delete(item, params={"revision": 1}).status_code == 409
        reopened = client.put(item, json={**changes, "revision": 2, "completed": False}).json()["data"]
        assert reopened["completed_at"] is None and reopened["revision"] == 3
        client.delete(item, params={"revision": 3}).raise_for_status()
        assert client.get(URL).json()["data"] == [other]


def test_checklist_follows_home_access(site: Site) -> None:
    site.account("operator")
    with TestClient(create_app(site.deployment)) as client:
        assert client.get(URL).status_code == 401
        sign_in(client, "operator")
        assert client.get(URL).status_code == 403
        assert client.post(URL, json={"title": "检查"}).status_code == 403

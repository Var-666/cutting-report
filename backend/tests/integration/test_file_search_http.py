from tests.web_fixtures import database_services
import pytest
from app.api.auth import optional_user


from tests.condition_search_fixtures import api as api
from tests.condition_search_fixtures import group
from tests.condition_search_fixtures import rule


def test_file_search_is_paged(api):
    app, client = api
    payload = {"filters": group(rule("project_id", "eq", database_services(app).cutting_dispatch.pdm.projects[0]["project_id"])).model_dump(), "page_size": 1}
    response = client.post("/api/v1/cutting/files/search", json=payload)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["total"] == 2 and len(data["items"]) == 1 and data["items"][0]["path_available"]
    assert client.post("/api/v1/cutting/files/search", json={}).status_code == 422


def test_api_rejects_invalid_conditions_and_pages(api):
    _, client = api
    path = "/api/v1/cutting/files/search"
    assert client.post(path, json={"page_size": 1000}).status_code == 422
    assert client.post(path, json={"filters": group(rule("private_column", "eq", "x")).model_dump()}).status_code == 422
    assert client.post(path, json={"filters": group(rule("document_no", "contains", "GEN")).model_dump(), "sort": [{"field": "not_allowed"}]}).status_code == 422


def test_api_passes_sort_to_repository_before_paging(api):
    _, client = api
    base = {"filters": group(rule("document_no", "contains", "GEN")).model_dump(), "page_size": 1}
    names = []
    for direction in ("asc", "desc"):
        response = client.post("/api/v1/cutting/files/search", json={**base, "sort": [{"field": "document_no", "direction": direction}]})
        assert response.status_code == 200
        names.append(response.json()["data"]["items"][0]["document_no"])
    assert names[0] < names[1]


@pytest.mark.parametrize("user,expected", [(None, 401), ({"role": "worker"}, 403)])
def test_file_search_requires_admin(api, user, expected):
    app, client = api
    app.dependency_overrides[optional_user] = lambda: user
    assert client.post("/api/v1/cutting/files/search", json={}).status_code == expected

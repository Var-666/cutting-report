from tests.web_fixtures import database_services
import pytest
from app.api.auth import optional_user
from app.models.conditions import SortRule
from app.models.conditions import ConditionError


from tests.condition_search_fixtures import api as api
from tests.condition_search_fixtures import downloads as downloads
from tests.condition_search_fixtures import group
from tests.condition_search_fixtures import rule


def test_sqlite_and_or_date_and_numeric_pagination(downloads):
    criteria = group(rule("download_date", "between", ["2026-08-01", "2026-08-31"]), rule("size", "gte", 0))
    rows, total = downloads.list(1, 1, criteria)
    assert total == 2 and rows[0]["download_id"] == "1"
    assert downloads.list(2, 1, criteria)[0][0]["download_id"] == "0"
    either = group(rule("status", "eq", "failed"), rule("size", "eq", 0), logic="or")
    assert downloads.list(1, 10, either)[1] == 2
    assert downloads.list(1, 10, group(rule("size", "is_empty")))[0][0]["download_id"] == "2"
    assert downloads.list(1, 10, group())[1] == 3


def test_download_sort_is_numeric_and_applied_before_pagination(downloads):
    sort = [SortRule(field="size", direction="desc"), SortRule(field="download_date")]
    first, total = downloads.list(1, 1, sort=sort)
    second, _ = downloads.list(2, 1, sort=sort)
    assert total == 3
    assert first[0]["download_id"] == "1"
    assert second[0]["download_id"] == "0"
    with pytest.raises(ConditionError):
        downloads.list(1, 1, sort=[SortRule(field="created_at;DROP")])


def test_downloads_filter_by_saved_project_and_catalog_metadata(downloads):
    criteria = group(rule("project_id", "eq", "P1"), rule("catalog_id", "eq", "CAT-GEN"))
    rows, total = downloads.list(1, 20, criteria)
    assert total == 2
    assert {row["download_id"] for row in rows} == {"0", "1"}


@pytest.mark.parametrize("operator,value,expected", [
    ("contains", "_%[!", 1), ("not_contains", "_%[!", 2),
    ("starts_with", "甲板_", 1), ("ends_with", "!.gen", 1),
    ("eq", "' OR 1=1 --", 0), ("in", ["加强筋.gen"], 1),
])
def test_sqlite_literal_text_operators(downloads, operator, value, expected):
    assert downloads.list(1, 10, group(rule("filename", operator, value)))[1] == expected
    assert downloads.list(1, 10)[1] == 3


def test_api_search_and_schema_are_readonly_and_paged(api):
    app, client, repo = api
    params = {"device_id": next(iter(database_services(app).lines))}
    response = client.get("/api/v1/conditions/cutting_files/schema", params=params)
    assert response.status_code == 200 and response.json()["data"]["requires_filter"]
    assert client.get("/api/v1/conditions/cutting_files/schema").status_code == 422
    assert client.get("/api/v1/conditions/cutting_files/schema", params={"device_id": "missing"}).status_code == 422
    payload = {"filters": group(rule("project_id", "eq", database_services(app).cutting_dispatch.pdm.projects[0]["project_id"])).model_dump(), "page_size": 1}
    response = client.post("/api/v1/cutting/files/search", json=payload)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["total"] == 2 and len(data["items"]) == 1 and data["items"][0]["path_available"]
    assert repo.list(1, 10)[1] == 0
    assert client.post("/api/v1/cutting/files/search", json={}).status_code == 422
    assert client.get("/api/v1/conditions/private/schema", params=params).status_code == 404
    response = client.post("/api/v1/cutting/downloads/search", json={})
    assert response.status_code == 200 and response.json()["data"]["total"] == 0
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("path", ["/api/v1/cutting/files/search", "/api/v1/cutting/downloads/search"])
def test_api_rejects_invalid_conditions_and_pages(api, path):
    _, client, _ = api
    assert client.post(path, json={"page_size": 1000}).status_code == 422
    assert client.post(path, json={"filters": group(rule("private_column", "eq", "x")).model_dump()}).status_code == 422
    assert client.post(path, json={"filters": group(rule("document_no", "contains", "GEN")).model_dump(), "sort": [{"field": "not_allowed"}]}).status_code == 422


def test_api_passes_sort_to_repository_before_paging(api):
    _, client, _ = api
    base = {"filters": group(rule("document_no", "contains", "GEN")).model_dump(), "page_size": 1}
    names = []
    for direction in ("asc", "desc"):
        response = client.post("/api/v1/cutting/files/search", json={**base, "sort": [{"field": "document_no", "direction": direction}]})
        assert response.status_code == 200
        names.append(response.json()["data"]["items"][0]["document_no"])
    assert names[0] < names[1]


@pytest.mark.parametrize("user,expected", [(None, 401), ({"role": "worker"}, 403)])
def test_condition_endpoints_require_admin(api, user, expected):
    app, client, _ = api
    app.dependency_overrides[optional_user] = lambda: user
    assert client.get("/api/v1/conditions/cutting_files/schema",
                      params={"device_id": next(iter(database_services(app).lines))}).status_code == expected
    for path in ["/api/v1/cutting/files/search", "/api/v1/cutting/downloads/search"]:
        assert client.post(path, json={}).status_code == expected

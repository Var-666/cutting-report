from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.database.business_configuration import BusinessConfigurationRepository
from app.main import create_app
from app.models.domain import WorkshopRecord
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from tests.site import PASSWORD, Site, isolated_site
from tests.welding_source import welding_source

LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
CONFIG = "/api/v1/database/configuration"
DAY = "2026-10-08"
TASKS = "/api/v1/workshop/tasks/47"
MINE = "/api/v1/workshop/my-confirmed-tasks"
PERIOD = {"start_date": DAY, "end_date": DAY}
DEVICE = {"device_id": "Cutter01"}


@pytest.fixture
def client(site: Site) -> Iterator[TestClient]:
    with TestClient(create_app(site.deployment)) as browser:
        yield browser


def login(client: TestClient, name: str) -> dict:
    response = client.post(LOGIN, json={"username": name, "password": PASSWORD})
    assert response.status_code == 200
    return response.json()["data"]["user"]


def test_logout_invalidates_the_original_session_on_the_server(site: Site, client: TestClient) -> None:
    site.account("manager", "admin")
    assert client.get(CONFIG).status_code == 401
    user = login(client, "manager")
    assert user["role"] == "admin"
    assert "password" not in user and "password_hash" not in user
    response = client.get(CONFIG)
    assert response.status_code == 200
    assert response.json()["data"]["data_source_mode"] == "demo"
    cookie = response.request.headers["cookie"]
    assert client.post(LOGOUT).status_code == 200
    assert client.get(CONFIG, headers={"Cookie": cookie}).status_code == 401


@pytest.mark.parametrize(
    "params,line,status",
    [
        pytest.param({}, "Cutter01", 422, id="line-header-alone-is-insufficient"),
        pytest.param({"device_id": ["Cutter01", "Cutter02"]}, "Cutter01", 422, id="ambiguous-device"),
        pytest.param(DEVICE, "Cutter02", 403, id="wrong-production-line"),
    ],
)
def test_worker_requests_require_one_matching_machine(
    site: Site,
    client: TestClient,
    params: dict,
    line: str,
    status: int,
) -> None:
    site.account("operator")
    login(client, "operator")
    response = client.get(MINE, params={**PERIOD, **params}, headers={"X-Production-Line": line})
    assert response.status_code == status


def test_worker_can_only_see_and_revoke_own_claim_with_a_reason(site: Site, client: TestClient) -> None:
    manager = site.account("manager", "admin")
    owner = site.account("lin")
    other = site.account("wang")
    record = WorkshopRecord(
        "47", "P1", None, None, "OP-027", None, None, None, production_date=date.fromisoformat(DAY)
    )
    WorkshopReportRepository(site.db, scope_machine_no="Cutter01").sync_daily_report(
        report_date=DAY,
        records=[record],
        user=manager,
        source_mode="demo",
        now=f"{DAY}T12:00:00+08:00",
    )
    confirm = {"report_date": DAY, "snapshot_revision": 1}
    revoke = {"report_date": DAY, "reason": "误选任务"}
    login(client, "manager")
    assert client.post(TASKS + "/confirm", params=DEVICE, json=confirm).status_code == 403
    client.post(LOGOUT)

    login(client, "lin")
    assert client.get(CONFIG, headers={"X-Production-Line": "Cutter01"}).status_code == 403
    saved = client.post(TASKS + "/confirm", params=DEVICE, json=confirm)
    assert saved.status_code == 200
    assert saved.json()["data"]["worker_id"] == owner["user_id"]
    client.post(LOGOUT)

    login(client, other["username"])
    personal = client.get(MINE, params={**PERIOD, **DEVICE, "worker_id": owner["user_id"]})
    assert personal.status_code == 200
    assert personal.json()["data"]["items"] == []
    assert client.post(TASKS + "/revoke", params=DEVICE, json=revoke).status_code == 403
    client.post(LOGOUT)

    login(client, "lin")
    blank = {**revoke, "reason": "  "}
    assert client.post(TASKS + "/revoke", params=DEVICE, json=blank).status_code == 422
    items = client.get(MINE, params={**PERIOD, **DEVICE}).json()["data"]["items"]
    assert [(item["task_id"], item["program_no"]) for item in items] == [("47", "OP-027")]
    assert client.post(TASKS + "/revoke", params=DEVICE, json=revoke).status_code == 200
    assert client.get(MINE, params={**PERIOD, **DEVICE}).json()["data"]["total"] == 0


def test_report_replay_is_scoped_to_admin_line_and_original_filters(site: Site, client: TestClient) -> None:
    site.account("manager", "admin")
    site.account("planner", "admin")
    headers = {"Idempotency-Key": "014651dd-56d3-4b1f-bf5b-314b7b3da699"}

    def create(machine: str, project: str = "P1"):
        return client.post(
            "/api/v1/reports",
            headers=headers,
            params={"device_id": machine},
            json={"report_date": DAY, "project_code": project},
        )

    login(client, "manager")
    first = create("Cutter01")
    assert first.status_code == 202
    job = first.json()["data"]
    assert client.get(job["status_url"]).json()["data"]["status"] == "pending"
    assert create("Cutter01").json()["data"]["report_id"] == job["report_id"]
    assert create("Cutter01", "P2").status_code == 409
    assert create("Cutter02").json()["data"]["report_id"] != job["report_id"]
    client.post(LOGOUT)
    login(client, "planner")
    assert create("Cutter01").json()["data"]["report_id"] != job["report_id"]


def test_welding_export_normalizes_filters_before_replaying_the_request(tmp_path: Path) -> None:
    with welding_source() as source, isolated_site(tmp_path, source) as site:
        site.account("manager", "admin")
        with TestClient(create_app(site.deployment)) as client:
            login(client, "manager")

            def create(line="welding", report_type="welding", **filters):
                return client.post(
                    "/api/v1/reports", params={"device_id": line},
                    headers={"Idempotency-Key": "71acd902-4400-41f4-9a94-642f7ee1faa5"},
                    json={"report_type": report_type, "report_date": DAY, "parameters": filters},
                )

            assert create(line="Cutter01").status_code == 403
            assert create(report_type="workshop").status_code == 403
            assert create(page=1).status_code == 422
            assert create(device_no=-1).status_code == 422
            first = create(project_no=" P1 ", device_no="0", descending=True)
            assert first.status_code == 202
            job = first.json()["data"]
            assert create(project_no="P1", device_no=0).json()["data"]["report_id"] == job["report_id"]
            assert create(project_no="P2", device_no=0).status_code == 409
            assert client.get(job["status_url"]).json()["data"]["status"] == "pending"


def test_statistics_use_the_requested_device_snapshot(site: Site, client: TestClient) -> None:
    site.account("manager", "admin")
    login(client, "manager")
    runtime = client.app.state.runtime
    with runtime.configuration_runtime.operation():
        provider = runtime.database_runtime.current_context.lines["Cutter01"].report_provider
        provider.refresh_summary("options:projects", {"report_date": DAY})
        provider.refresh_summary("energy:tasks", {"report_date": DAY})
    for path, kind in (("options/projects", "options:projects"), ("energy-report/tasks", "energy:tasks")):
        response = client.get(f"/api/v1/{path}", params={**DEVICE, "report_date": DAY})
        response.raise_for_status()
        data = response.json()["data"]
        meta = data["meta"]["report_data"]
        assert (meta["line_id"], meta["report_type"]) == ("Cutter01", kind)
        if kind == "energy:tasks":
            assert data["analysis_source_version"]
    mismatch = client.get("/api/v1/energy-report/tasks", params={**DEVICE, "report_date": DAY},
                          headers={"X-Production-Line": "Cutter02"})
    assert mismatch.status_code == 403


def test_editing_mail_settings_does_not_return_or_erase_the_saved_password(
    site: Site,
    client: TestClient,
) -> None:
    site.account("manager", "admin")
    login(client, "manager")
    url = "/api/v1/automation/configuration"
    secret = "temporary-relay-secret"
    initial = client.put(url, json={"smtp_host": "relay.invalid", "smtp_password": secret})
    assert initial.status_code == 200
    assert secret not in initial.text
    updated = client.put(url, json={"smtp_host": "new.invalid", "smtp_password": ""})
    assert updated.status_code == 200
    response = client.get(url)
    data = response.json()["data"]
    assert data["smtp_host"] == "new.invalid"
    assert data["smtp_password_configured"] is True
    assert "smtp_password" not in data and secret not in response.text
    config = BusinessConfigurationRepository(site.db, deployment=site.deployment)
    assert config.read().configuration.smtp_password.get_secret_value() == secret


def test_saved_password_is_bound_to_the_connection_for_probes_and_edits(tmp_path: Path) -> None:
    with welding_source() as source, isolated_site(tmp_path, source) as site:
        site.account("manager", "admin")
        base = "/api/v1/database"
        headers = {"X-Production-Line": "welding"}
        candidate = source.model_dump(exclude={"password"})
        with TestClient(create_app(site.deployment)) as browser:
            login(browser, "manager")
            tested = browser.post(f"{base}/sources/test-connection", json=candidate)
            assert tested.status_code == 200 and tested.json()["data"]["connected"]
            resources = browser.get(f"{base}/resources").json()["data"]["web"]["items"]
            assert any(item["resource"] == "probe:mysql" for item in resources)
            for changed in ({"host": "other.invalid"}, {"database": "other"}, {"username": "other"},
                            {"port": 1}, {"engine": "sqlserver"}, {"encrypt": not source.encrypt},
                            {"trust_server_certificate": not source.trust_server_certificate}):
                body = {**candidate, **changed, "password": ""}
                assert browser.post(f"{base}/sources/test-connection", json=body).status_code == 422
                assert browser.put(f"{base}/sources/{source.id}", json=body).status_code in (409, 422)
            config = browser.get(f"{base}/configuration", headers=headers).json()["data"]["welding"]
            config["host"] = "other.invalid"
            assert browser.post(f"{base}/welding/test-connection", headers=headers, json=config).status_code == 422
            assert browser.put(f"{base}/welding/configuration", headers=headers, json=config).status_code == 422
            assert browser.get(f"{base}/sources/{source.id}").json()["data"]["host"] == source.host
            updated = browser.put(f"{base}/sources/{source.id}", json={**candidate, "host": "other.invalid",
                                                                       "password": "replacement"})
            assert updated.status_code == 200 and "replacement" not in updated.text
            assert updated.json()["data"]["host"] == "other.invalid"

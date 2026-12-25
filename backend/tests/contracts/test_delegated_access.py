"""Exercise real login, stored access policies and HTTP authorization boundaries."""
from fastapi.testclient import TestClient
import pytest

from app.database.business_configuration import BusinessConfigurationRepository
from app.main import create_app
from app.modules.auth.authorization import grant_external_admin
from app.modules.dispatch.repository import DispatchRepository
from app.modules.reports.repository import MetadataRepository, ReportJobSpec
from tests.site import PASSWORD, Site

API = "/api/v1"
ACCESS = API + "/auth/access"
ROLES = ACCESS + "/roles"
DEVICE = {"device_id": "Cutter01"}
DAY = "2026-10-08"


def login(browser, name):
    response = browser.post(API + "/auth/login", json={"username": name, "password": PASSWORD})
    response.raise_for_status()
    return response.json()["data"]["user"]


@pytest.fixture
def accounts(site: Site):
    manager = site.account("manager", "admin")
    person = site.account("reviewer")
    with TestClient(create_app(site.deployment)) as client:
        login(client, "manager")
        yield client, manager, person


def create(client, *permissions, name="业务人员"):
    response = client.post(ROLES, json=dict(name=name, permissions=permissions))
    assert response.status_code == 201, response.text
    return response.json()["data"]


def assign(client, person, role, *, previous=None):
    return client.put(ACCESS + "/assignment", json=dict(
        expected_role_id=previous["role_id"] if previous else None,
        user_id=person["user_id"], role_id=role["role_id"] if role else None,
        revision=role["revision"] if role else None))


def test_local_assignments_follow_hr_login_and_sso_bindings(site: Site):
    site.account("manager", "admin")
    local = site.account("local")
    bound = site.account("bound")
    with TestClient(create_app(site.deployment)) as client:
        login(client, "manager")
        role = create(client, "automation")
        assert assign(client, local, role).status_code == 200

    config = BusinessConfigurationRepository(site.db, deployment=site.deployment)
    hr = dict(id="test-hr", name="HR", engine="sqlserver", host="hr.invalid",
              port=1433, database="hr", username="reader", password="fixture", enabled=True)
    config.mutate(lambda current: dict(
        database_sources=[*current.to_storage()["database_sources"], hr],
        worker_source_key="test-hr", worker_database_auth_enabled=True,
        sso_issuer="https://identity.invalid", sso_client_id="test", sso_client_secret="fixture",
        sso_redirect_uri="https://reports.invalid/api/v1/auth/sso/callback",
        sso_account_bindings=[dict(sub="test-person", user_id=bound["user_id"])],
    ), updated_by="manager")
    with TestClient(create_app(site.deployment)) as client:
        login(client, "manager")
        users = client.get(API + "/auth/users").json()["data"]["items"]
        assert {u["username"] for u in users if u["can_assign_role"]} == {"bound"}
        assert assign(client, local, None, previous=role).status_code == 200
        assert assign(client, local, role).status_code == 409
        assert assign(client, bound, role).status_code == 200


def test_stale_assignment_cannot_remove_or_replace_a_newer_role(accounts, site: Site):
    client, _, person = accounts
    site.account("other-manager", "admin")
    first = create(client, "automation")
    second = create(client, "model-usage", name="用量")
    assert assign(client, person, first).status_code == 200
    login(client, "other-manager")
    assert assign(client, person, second, previous=first).status_code == 200
    login(client, "manager")
    before = client.get(ACCESS + "/audits").json()["data"]
    assert assign(client, person, None, previous=first).status_code == 409
    assert assign(client, person, first, previous=first).status_code == 409
    assert client.get(ACCESS + "/audits").json()["data"] == before
    assert login(client, "reviewer")["access"] == second


def test_saving_unchanged_role_keeps_revision_and_audit(accounts):
    client, _, _ = accounts
    role = create(client, "automation")
    path = ROLES + "/" + role["role_id"]
    data = dict(name=role["name"], permissions=role["permissions"], revision=role["revision"])
    assert client.put(path, json=data).json()["data"] == role
    assert client.get(ACCESS + "/audits").json()["data"]["total"] == 1
    changed = client.put(path, json=dict(data, name="新名称")).json()["data"]
    assert changed["revision"] == role["revision"] + 1
    assert client.put(path, json=dict(data, name="新名称")).status_code == 409


def test_worker_task_role_keeps_existing_worker_session_on_assign_and_remove(accounts):
    client, _, person = accounts
    tasks = create(client, "worker-tasks")
    assert login(client, "reviewer")["role"] == "worker"
    status = API + "/auth/status"
    cookie = {"Cookie": client.get(status).request.headers["cookie"]}
    login(client, "manager")
    assert assign(client, person, tasks).status_code == 200
    user = client.get(status, headers=cookie).json()["data"]["user"]
    assert user["role"] == "worker" and user["access"] == tasks
    assert assign(client, person, None, previous=tasks).status_code == 200
    user = client.get(status, headers=cookie).json()["data"]["user"]
    assert user["role"] == "worker" and user.get("access") is None
    assert assign(client, person, create(client, "automation", name="推送")).status_code == 200
    assert not client.get(status, headers=cookie).json()["data"]["authenticated"]


def test_role_lifecycle_audit_and_revocation(accounts, site: Site):
    client, admin, person = accounts
    roles = client.get(ROLES).json()["data"]
    assert not roles["roles"]
    pages = {item["key"] for item in roles["permissions"]}
    assert pages == {
        "admin-home", "cutting-home", "leadership-report", "workshop-report", "equipment-report",
        "welding-report", "profile-cutting-report", "alarm-center", "pdm-statistics", "cutting-dispatch",
        "automation", "model-usage", "worker-tasks",
    }
    for keys in [["cutting-dispatch", "dispatch.send"], ["automation", "mail.send"], ["database"],
                 ["admin-accounts"], ["worker-tasks", "automation"], [], ["automation", "admin"]]:
        assert client.post(ROLES, json=dict(name="无效", permissions=keys)).status_code == 422
    payload = dict(name="派发", permissions=["cutting-dispatch"])
    assert client.post(ROLES, json=dict(**payload, line_ids=["Cutter01"])).status_code == 422
    role = create(client, "cutting-dispatch")
    path = ROLES + "/" + role["role_id"]
    assert client.post(ROLES, json=dict(name=role["name"], permissions=["automation"])).status_code == 409
    assert assign(client, admin, role).status_code == 409
    emergency = site.account("backup", "admin")
    assert assign(client, emergency, role).status_code == 409
    assert assign(client, person, role).status_code == 200
    assert client.request("DELETE", path, json=dict(revision=1)).status_code == 409
    assert login(client, "reviewer")["access"] == role
    status = client.get(API + "/auth/status")
    assert status.json()["data"]["user"]["role"] == "member"
    cookie = {"Cookie": status.request.headers["cookie"]}
    assert client.get(API + "/cutting/status").status_code == 200
    login(client, "manager")
    changed = dict(name="邮件查询", permissions=["automation"], revision=1)
    saved = client.put(path, json=changed)
    assert saved.status_code == 200 and saved.json()["data"]["revision"] == 2
    assert client.get(API + "/cutting/status", headers=cookie).status_code == 401
    assert client.put(path, json=changed).status_code == 409
    assert assign(client, person, role, previous=role).status_code == 409
    login(client, "reviewer")
    assert client.get(API + "/cutting/status").status_code == 403
    allowed = client.get(API + "/automation/schedules")
    assert allowed.status_code == 200
    login(client, "manager")
    assert assign(client, person, None, previous=role).status_code == 200
    assert client.get(API + "/automation/schedules", headers={"Cookie": allowed.request.headers["cookie"]}).status_code == 401
    assert client.request("DELETE", path, json=dict(revision=2)).status_code == 200
    logs = client.get(ACCESS + "/audits").json()["data"]["items"]
    assert [x["action"] for x in logs] == ["delete", "unassign", "update", "assign", "create"]
    assert logs[1]["subject_id"] == person["user_id"] and logs[1]["previous"]["revision"] == 2
    assert all(row["actor_id"] == admin["user_id"] for row in logs)
    assert PASSWORD not in str(logs)
    assert login(client, "reviewer")["role"] == "worker"


def test_rename_reorder_and_repeat_assignment_preserve_the_member_session(accounts):
    client, _, person = accounts
    role = create(client, "automation", "cutting-dispatch")
    assert assign(client, person, role).status_code == 200
    assert login(client, "reviewer")["access"] == role
    status = API + "/auth/status"
    cookie = {"Cookie": client.get(status).request.headers["cookie"]}
    login(client, "manager")

    path = ROLES + "/" + role["role_id"]
    for permissions in [role["permissions"], list(reversed(role["permissions"]))]:
        saved = client.put(path, json=dict(name="生产管理", permissions=permissions, revision=role["revision"]))
        saved.raise_for_status()
        role = saved.json()["data"]
        assert client.get(status, headers=cookie).json()["data"]["user"]["access"] == role

    assert assign(client, person, dict(role, revision=1), previous=role).status_code == 409
    assert assign(client, person, role, previous=role).json()["data"]["access"] == role
    logs = client.get(ACCESS + "/audits").json()["data"]["items"]
    assert [item["action"] for item in logs] == ["update", "update", "assign", "create"]
    assert client.get(API + "/automation/schedules", headers=cookie).status_code == 200
    assert client.get(API + "/cutting/status", headers=cookie).status_code == 200


def test_switching_roles_keeps_sessions_only_for_equal_page_permissions(accounts):
    client, _, person = accounts
    original = create(client, "automation", "cutting-dispatch")
    second = create(client, "cutting-dispatch", "automation", name="生产二组")
    assert assign(client, person, original).status_code == 200
    login(client, "reviewer")
    status = API + "/auth/status"
    cookie = {"Cookie": client.get(status).request.headers["cookie"]}
    login(client, "manager")

    assert assign(client, person, second, previous=original).status_code == 200
    assert client.get(status, headers=cookie).json()["data"]["user"]["access"] == second
    audit = client.get(ACCESS + "/audits").json()["data"]["items"][0]
    assert (audit["action"], audit["previous"], audit["updated"]) == ("assign", original, second)
    assert client.get(API + "/cutting/status", headers=cookie).status_code == 200

    changed = create(client, "automation", "model-usage", name="报表组")
    assert assign(client, person, changed, previous=second).status_code == 200
    assert client.get(API + "/cutting/status", headers=cookie).status_code == 401
    assert login(client, "reviewer")["access"] == changed
    assert client.get(API + "/cutting/status").status_code == 403


def test_assignment_that_revokes_admin_still_requires_password(accounts, site: Site):
    client, admin, _ = accounts
    role = create(client, "automation")
    target = grant_external_admin(
        site.db, operator=admin, now="2026-10-01T08:00:00+08:00",
        identity=dict(external_id="9123", display_name="张三", group_no="G0021", company_no="C0007"),
    )
    path = ACCESS + "/assignment"
    payload = dict(user_id=target["user_id"], expected_role_id=None, role_id=role["role_id"], revision=role["revision"])
    assert client.put(path, json=payload).status_code == 409
    assert client.put(path, json=dict(payload, current_password="bad")).status_code == 401
    result = client.put(path, json=dict(payload, current_password=PASSWORD))
    result.raise_for_status()
    member = result.json()["data"]
    assert member["role"] == "member" and member["access"] == role


def test_single_page_blocks_other_pages_and_sensitive_settings(accounts):
    client, _, person = accounts
    role = create(client, "model-usage")
    assert assign(client, person, role).status_code == 200
    login(client, "reviewer")
    for path in ["devices?include_lines=true", "llm-usage"]:
        assert client.get(f"{API}/{path}").status_code == 200
    for method, path in [
        ("GET", "auth/access/roles"), ("PUT", "auth/access/assignment"), ("GET", "auth/access/audits"),
        ("GET", "auth/users"), ("POST", "auth/admins"), ("POST", "auth/users"), ("GET", "project-issues"),
        ("GET", "configuration/llm"), ("PUT", "configuration/llm"), ("POST", "configuration/llm/models"),
        ("GET", "cutting/projects"), ("GET", "automation/status"), ("GET", "automation/deliveries"),
        ("GET", "cutting/dispatches"), ("POST", "cutting/dispatches/batch"), ("POST", "cutting/dispatches"),
        ("POST", "cutting/dispatches/d1/execute"), ("POST", "cutting/dispatches/d1/cancel"),
        ("POST", "automation/schedules"), ("DELETE", "automation/schedules/s1"),
        ("PATCH", "automation/schedules/s1"), ("POST", "automation/schedules/s1/run"),
        ("POST", "automation/deliveries/d1/retry"), ("POST", "automation/deliveries/d1/resolve"),
        ("DELETE", "automation/deliveries/d1"),
        ("GET", "automation/configuration"), ("PUT", "automation/configuration"),
        ("GET", "energy-report/day?device_id=Cutter01&report_date=" + DAY),
        ("GET", "production-lines"), ("GET", "database/configuration"), ("GET", "configuration/magic-box"),
        ("POST", "workshop/tasks/1/correct"), ("POST", "workshop/tasks/1/confirm"), ("GET", "reports"),
        ("GET", "analysis/latest?device_id=Cutter01&report_type=leadership&report_date=" + DAY),
    ]:
        response = client.request(method, API + "/" + path, json={})
        assert response.status_code == 403, (path, response.text)


def test_delegated_export_scope_follows_job_type_not_request_claim(accounts, site: Site):
    client, _, person = accounts
    role = create(client, "workshop-report")
    assert assign(client, person, role).status_code == 200
    metadata = MetadataRepository(site.db, device_id="Cutter01")
    for kind in ["leadership", "workshop"]:
        metadata.create_job(ReportJobSpec(report_date=DAY, report_type=kind, project_code=None, ship_no=None),
                            report_id=kind, request_id=kind, created_at=DAY+"T08:00:00+08:00")
    parameters = dict(production_layout=True, comprehensive_welding=[{"id": "Weld01"}],
                      comprehensive_devices=[{"id": "Cutter01"}], comprehensive_timezone="Asia/Shanghai",
                      query_start=DAY + "T07:00:00+08:00", query_end=DAY + "T17:00:00+08:00")
    metadata.create_job(ReportJobSpec(report_date=DAY, report_type="workshop", project_code=None,
                                      ship_no=None, parameters=parameters),
                        report_id="combined", request_id="combined", created_at=DAY+"T19:00:00+08:00")
    login(client, "reviewer")
    reports = API + "/reports"
    history = client.get(reports, params=DEVICE).json()["data"]
    assert history["total"] == 1 and history["items"][0]["report_id"] == "workshop"
    assert client.get(reports + "/workshop/status", params=DEVICE).status_code == 200
    for name in ("leadership", "combined"):
        for path in [f"{reports}/{name}/download", f"{reports}/{name}/status", f"/reports/{name}/view"]:
            assert client.get(path, params={**DEVICE, "report_type": "workshop"}).status_code == 403
    assert client.get(API + "/analysis/latest", params=dict(DEVICE, report_date=DAY, report_type="leadership")).status_code == 403
    assert client.post(reports, params=DEVICE, json=dict(report_type="leadership", report_date=DAY)).status_code == 403
    for line in ["Cutter01", "Cutter02"]:
        assert client.post(reports, params={"device_id": line}, json=dict(report_date=DAY)).status_code == 202
    assert client.get(reports, params=DEVICE, headers={"X-Production-Line": "Cutter02"}).status_code == 403

    login(client, "manager")
    changed = dict(name="联合报表", permissions=["workshop-report", "welding-report"], revision=1)
    client.put(ROLES + "/" + role["role_id"], json=changed).raise_for_status()
    login(client, "reviewer")
    history = client.get(reports, params=DEVICE).json()["data"]
    assert {item["report_id"] for item in history["items"]} == {"workshop", "combined"}
    assert client.get(reports + "/combined/status", params=DEVICE).status_code == 200


def test_automation_page_includes_schedule_and_manual_run_but_not_smtp(accounts):
    client, _, person = accounts
    role = create(client, "automation")
    assert assign(client, person, role).status_code == 200
    login(client, "reviewer")
    schedules = API + "/automation/schedules"
    created = client.post(schedules, json=dict(DEVICE, name="日报推送", report_type="workshop",
                                               recipients=["reviewer@example.org"], enabled=False))
    assert created.status_code == 201, created.text
    path = schedules + "/" + created.json()["data"]["schedule_id"]
    preview = client.get(path + "/run-preview").json()["data"]
    result = client.post(path + "/run", json={"revision": preview["revision"]})
    assert result.status_code == 202, result.text
    run = result.json()["data"]
    assert run["recipients"] == ["reviewer@example.org"]
    assert client.post(API + "/automation/runs/" + run["run_id"] + "/cancel").status_code == 200
    assert client.delete(API + "/automation/deliveries/d1").status_code == 403
    assert client.delete(path).status_code == 200
    for method in ["GET", "PUT"]:
        assert client.request(method, API + "/automation/configuration", json={}).status_code == 403
    assert client.get(API + "/cutting/dispatches").status_code == 403


def test_dispatch_page_includes_shared_history_but_not_other_business_pages(accounts, site: Site):
    client, manager, person = accounts
    role = create(client, "cutting-dispatch")
    assert assign(client, person, role).status_code == 200
    row = DispatchRepository(site.db).create(dict(
        document_id="doc1", version_id="v1", document_no="plate.gen", project_id="P1",
        relative_path="P1/plate.gen", quantity=1, machine_ip="192.0.2.10",
        source_mode="sqlserver", status="ready", stage="created",
    ), user=manager, now=DAY + "T08:00:00+08:00")
    login(client, "reviewer")
    base = API + "/cutting/dispatches"
    assert client.get(API + "/cutting/projects").status_code == 200
    assert client.get(base).json()["data"]["items"][0]["dispatch_id"] == row["dispatch_id"]
    info = client.get(base + "/" + row["dispatch_id"])
    assert info.json()["data"]["created_by_id"] == manager["user_id"]
    assert client.get(API + "/automation/schedules").status_code == 403
    assert client.get(API + "/configuration/magic-box").status_code == 403
    assert client.get(API + "/auth/users").status_code == 403

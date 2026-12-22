"""Positive allow-list for delegated accounts, keyed by matched route templates, never raw URLs."""
from fastapi import HTTPException, Request

from app.modules.auth.access import PERMISSIONS, REPORTS


def _routes() -> dict[tuple[str, str], set[str]]:
    rules: dict[tuple[str, str], set[str]] = {}

    def allow(keys: str, paths: str, method: str = "GET") -> None:
        for path in paths.split():
            key = (method, "/api/v1/" + path)
            rules.setdefault(key, set()).update(keys.split())

    # Shared reads used by dashboards are explicit. Unrelated endpoints on the same routers stay closed.
    allow("admin-home", "leadership-report profile-cutting/monthly welding/statistics/daily")
    allow("cutting-home", "leadership-report energy-report/month alarms/status alarms/incidents")
    allow("leadership-report", "leadership-report")
    allow("leadership-report cutting-home admin-home", "leadership-report/refresh", "POST")
    allow("workshop-report", "workshop/tasks workshop/range")
    allow("workshop-report", "workshop/reports workshop/tasks/{task_id}/correct", "POST")
    allow("workshop-report", "workshop/confirmation-audits auth/users")
    allow("equipment-report", "equipment-report")
    cutting = "workshop-report leadership-report equipment-report"
    allow("workshop-report", "options/projects options/ships workshop/latest-date")
    allow("equipment-report", "energy-report/day energy-report/tasks energy-report/month energy-report/monthly-range energy-report/range")
    allow(cutting, "analysis/latest analysis/version")
    allow(cutting, "analysis", "POST")
    allow("welding-report", """welding/health welding/dashboard welding/statistics/daily welding/statistics/daily-wait
        welding/parts welding/statistics/monthly welding/jobs welding/workpieces welding/workpieces/jobs
        welding/equipment/summary welding/parts/{part_id}/seams welding/parts/{part_id} welding/analysis/latest""")
    allow("welding-report", "welding/analysis", "POST")
    allow("welding-report", "welding/parts/{part_id}/seams/export welding/export")
    allow("profile-cutting-report", "profile-cutting/report profile-cutting/monthly")
    allow("profile-cutting-report", "profile-cutting/analysis", "POST")

    exports = " ".join(f"{kind}-report" for kind in REPORTS)
    allow(exports, "reports", "POST")
    allow(exports, "reports reports/{report_id}/status reports/{report_id}/download")
    rules[("GET", "/reports/{report_id}/view")] = set(exports.split())
    allow("pdm-statistics", "pdm-statistics/options pdm-statistics/report", "POST")
    allow("pdm-statistics", "pdm-statistics/overview pdm-statistics/project-preference")
    allow("pdm-statistics", "pdm-statistics/project-preference", "PUT")
    allow("alarm-center", """alarm-center alarms/status alarms/incidents alarms/incidents/page alarms/reports
        alarms/reports/page alarms/reports/{report_id}/view alarms/reports/{report_id}/pdf configuration/alarm-reports""")
    allow("alarm-center", "configuration/alarm-reports", "PUT")
    allow("alarm-center", "alarms/reports/{report_id}", "DELETE")
    allow("cutting-dispatch", """cutting/status cutting/machines cutting/projects cutting/catalogs cutting/files
        cutting/dispatches cutting/dispatches/trend cutting/dispatches/{dispatch_id}""")
    allow("cutting-dispatch", """cutting/files/search cutting/dispatches cutting/dispatches/batch
        cutting/dispatches/{dispatch_id}/execute cutting/dispatches/{dispatch_id}/cancel""", "POST")
    allow("automation", """automation/status automation/schedules automation/runs/{run_id}
        automation/deliveries automation/deliveries/{delivery_id}/resolutions
        automation/schedules/{schedule_id}/run-preview""")
    allow("automation", """automation/schedules automation/schedules/{schedule_id}/run automation/runs/{run_id}/cancel
        automation/deliveries/{delivery_id}/retry automation/deliveries/{delivery_id}/resolve""", "POST")
    for method in ("PUT", "PATCH", "DELETE"):
        allow("automation", "automation/schedules/{schedule_id}", method)
    allow("model-usage", "llm-usage llm-usage/report")
    if any(not keys.issubset(PERMISSIONS) for keys in rules.values()):
        raise ValueError("接口使用了未登记的权限")
    return rules


ROUTES = _routes()


def authorize_member(request: Request, user: dict) -> None:
    permissions = frozenset(user["access"]["permissions"])
    key = (request.method, request.scope["route"].path)
    shared = {("GET", "/api/v1/devices"), ("POST", "/api/v1/requests/{request_id}/cancel")}
    if key not in shared and permissions.isdisjoint(ROUTES.get(key, ())):
        raise HTTPException(403, "当前账号没有此功能的权限")
    request.state.member_permissions = permissions


def report_types(request: Request) -> list[str] | None:
    permissions = getattr(request.state, "member_permissions", None)
    if permissions is None:
        return None
    return [kind for kind in REPORTS if kind + "-report" in permissions]


def check_report_type(request: Request, kind: str) -> None:
    allowed = report_types(request)
    if allowed is not None and kind not in allowed:
        raise HTTPException(403, "当前账号没有此报表的权限")

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query, Request

from app.api.route_policy import scoped_route
from app.api.workloads import query_requests
from app.api.devices import device_state, uses_snapshot_queue
from app.api.auth import require_admin
from app.models.domain import ReportFilter
from app.models.contracts import ApiEnvelope, Items
from app.models.report_data import ReportMeta
from app.modules.reports.reads import statistics_page


class CuttingFilterOptions(Items[str]):
    meta: ReportMeta | None = None


router = APIRouter(
    route_class=scoped_route('line', line_types=('cutting',)),
    prefix="/api/v1/options",
    tags=["options"],
    dependencies=[Depends(require_admin)],
)


router.dependencies.append(Depends(device_state))


@query_requests.route(router.get("/projects", response_model_exclude_unset=True), local_when=uses_snapshot_queue)
def list_projects(report_date: date, request: Request, refresh: bool = False) -> ApiEnvelope[CuttingFilterOptions]:
    data = statistics_page(device_state(request).report_provider, 'options:projects', {'report_date': report_date}, refresh=refresh)
    if data is None:
        data = {'items': device_state(request).query_service.list_projects(ReportFilter(report_date=report_date))}
    return ApiEnvelope(success=True, data=CuttingFilterOptions.model_validate(data), request_id=request.state.request_id)


@query_requests.route(router.get("/ships", response_model_exclude_unset=True), local_when=uses_snapshot_queue)
def list_ships(
    report_date: date,
    request: Request,
    project_code: str | None = Query(None, max_length=128),
    refresh: bool = False,
) -> ApiEnvelope[CuttingFilterOptions]:
    query: dict = {'report_date': report_date}
    if project_code is not None:
        query['project_code'] = project_code
    data = statistics_page(device_state(request).report_provider, 'options:ships', query, refresh=refresh)
    if data is None:
        filters = ReportFilter(report_date=report_date, project_code=project_code)
        data = {'items': device_state(request).query_service.list_ships(filters)}
    return ApiEnvelope(success=True, data=CuttingFilterOptions.model_validate(data), request_id=request.state.request_id)

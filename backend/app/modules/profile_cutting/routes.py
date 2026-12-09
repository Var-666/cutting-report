from contextlib import contextmanager
from datetime import date
from typing import Annotated, cast

from fastapi.exceptions import HTTPException
from fastapi.param_functions import Depends, Header, Query
from fastapi.routing import APIRouter
from starlette.requests import Request

from app.api.auth import require_admin
from app.api.runtime import runtime_state
from app.api.workloads import analysis_requests, snapshot_requests
from app.models.contracts import ApiEnvelope
from app.models.report_contracts import ReportAnalysis
from app.modules.profile_cutting.contracts import (
    ProfileCuttingAnalysisRequest, ProfileCuttingMonthlyReport, ProfileCuttingReport, valid_period,
)
from app.modules.profile_cutting.repository import ProfileCuttingSourceUnavailable
from app.modules.profile_cutting.service import ProfileCuttingService
from app.modules.reports.analysis.execution import AnalysisDataVersionMismatch, AnalysisUnavailableError
from app.modules.reports.snapshots import SnapshotRefreshBusy, SnapshotRefreshFailed, SnapshotRefreshRejected
from app.runtime.database import DatabaseServices


router = APIRouter(prefix='/api/v1/profile-cutting', tags=['profile-cutting'], dependencies=[Depends(require_admin)])


def report_service(
    context: Annotated[DatabaseServices, Depends(runtime_state)],
    line_id: Annotated[str, Header(alias='X-Production-Line', min_length=1)],
) -> ProfileCuttingService:
    line = context.lines.get(line_id)
    if line is None or line.config.type != 'profile_cutting' or not line.config.enabled:
        raise HTTPException(status_code=403, detail='当前产线不支持型材切割报表')
    return cast(ProfileCuttingService, line.service)


@contextmanager
def report_errors():
    try:
        yield
    except SnapshotRefreshBusy as exc:
        raise HTTPException(status_code=503, detail=str(exc),
                            headers={'Retry-After': '5', 'X-Report-Error': 'snapshot_refresh_busy'}) from None
    except SnapshotRefreshRejected as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'X-Report-Error': 'snapshot_queue_full'}) from None
    except (SnapshotRefreshFailed, ProfileCuttingSourceUnavailable) as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'X-Report-Error': 'source_unavailable'}) from None


@snapshot_requests.route(router.get('/report', response_model=ApiEnvelope[ProfileCuttingReport]))
def profile_cutting_report(
    request: Request,
    service: Annotated[ProfileCuttingService, Depends(report_service)],
    start: date,
    end: date,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    refresh: bool = False,
) -> ApiEnvelope[ProfileCuttingReport]:
    if not valid_period(start, end):
        raise HTTPException(status_code=422, detail='请选择有效日期，查询区间最长为 366 天')
    with report_errors():
        report = service.report(start, end, page, page_size, force=refresh)
    return ApiEnvelope(success=True, data=report, request_id=getattr(request.state, 'request_id', ''))


@snapshot_requests.route(router.get('/monthly', response_model=ApiEnvelope[ProfileCuttingMonthlyReport]))
def profile_cutting_monthly(
    request: Request,
    service: Annotated[ProfileCuttingService, Depends(report_service)],
    refresh: bool = False,
) -> ApiEnvelope[ProfileCuttingMonthlyReport]:
    with report_errors():
        report = service.monthly_report(force=refresh)
    return ApiEnvelope(success=True, data=report, request_id=getattr(request.state, 'request_id', ''))


@router.post('/analysis', response_model=ApiEnvelope[ReportAnalysis])
async def profile_cutting_analysis(
    request: Request,
    service: Annotated[ProfileCuttingService, Depends(report_service)],
    payload: ProfileCuttingAnalysisRequest,
) -> ApiEnvelope[ReportAnalysis]:
    if reason := service.analysis.unavailable_reason:
        raise HTTPException(status_code=503, detail=reason)
    with report_errors():
        report = await snapshot_requests.run_sync(service.report, payload.start, payload.end, 1, 1, _request=request)
    if not report.total:
        raise HTTPException(status_code=422, detail='当前统计区间暂无可分析的完工套料')
    try:
        analysis = await analysis_requests.run_sync(
            service.analysis.generate, report, payload.data_version, payload.force, _request=request,
        )
    except AnalysisDataVersionMismatch as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except AnalysisUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'Retry-After': '60'}) from None
    return ApiEnvelope(success=True, data=analysis, request_id=getattr(request.state, 'request_id', ''))

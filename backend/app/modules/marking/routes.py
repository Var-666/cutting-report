from datetime import date, datetime
from typing import Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.auth import require_admin
from app.api.route_policy import scoped_route
from app.api.runtime import runtime_state
from app.api.validation import Validation
from app.api.workloads import snapshot_requests
from app.models.contracts import ApiEnvelope
from app.modules.marking.client import SHANGHAI
from app.modules.marking.contracts import MarkingReport
from app.modules.marking.service import SCOPE, MarkingService
from app.modules.reports.periods import recent_twelve_month_start, validate_report_range
from app.modules.reports.snapshots import SnapshotRefreshBusy, SnapshotRefreshFailed, SnapshotRefreshRejected

router = APIRouter(prefix='/api/v1/marking', tags=['marking'], dependencies=[Depends(require_admin)],
                   route_class=scoped_route('none', validation=Validation.PARAMETERS))


@snapshot_requests.route(router.get('/report', response_model=ApiEnvelope[MarkingReport | None]))
def report(request: Request, view: Literal['detail', 'overview', 'monthly'] = 'detail',
           start: date | None = None, end: date | None = None, refresh: bool = False) -> ApiEnvelope[MarkingReport | None]:
    today = datetime.now(SHANGHAI).date()
    if view == 'detail':
        if start is None or end is None or end > today:
            raise HTTPException(422, '请选择截至今天的日期区间')
        try:
            validate_report_range(start, end)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    else:
        if start or end:
            raise HTTPException(422, '总览和月度统计使用固定区间')
        start = today.replace(day=1) if view == 'overview' else recent_twelve_month_start(today)
        end = today
    service = cast(MarkingService | None, runtime_state(request).shared_reports.get(SCOPE))
    result = None
    if service:
        try:
            result = service.report(start, end, monthly=view == 'monthly', detail=view == 'detail', force=refresh)
        except SnapshotRefreshBusy as exc:
            raise HTTPException(503, str(exc), headers={'Retry-After': '1', 'X-Report-Error': 'snapshot_refresh_busy'}) from None
        except SnapshotRefreshRejected as exc:
            raise HTTPException(503, str(exc), headers={'X-Report-Error': 'snapshot_queue_full'}) from None
        except SnapshotRefreshFailed:
            raise HTTPException(503, '划线机采集失败，请检查设备接口连接', headers={'X-Report-Error': 'source_unavailable'}) from None
    return ApiEnvelope(success=True, data=result, request_id=request.state.request_id)

from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from app.api.route_policy import scoped_route
from app.modules.cutting.leadership import leadership_metrics
from app.api.workloads import query_requests
from app.api.devices import device_state
from app.api.runtime import request_settings
from app.api.auth import require_admin
from app.models.contracts import ApiEnvelope
from app.models.report_contracts import LeadershipReport
from app.modules.reports.analysis.source_versions import analysis_table_source_version
from app.modules.cutting.analysis.service import leadership_analysis_source_version
from app.modules.reports.reads import statistics_page


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.api.leadership')
router = APIRouter(
    route_class=scoped_route('line', line_types=('cutting',)),
    prefix="/api/v1/leadership-report",
    tags=["leadership-report"],
    dependencies=[Depends(require_admin)],
)


class LeadershipRefreshRequest(BaseModel):
    report_month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


def _parse_month(value: str | None, timezone: str) -> date:
    if value is None:
        now = datetime.now(ZoneInfo(timezone))
        return date(now.year, now.month, 1)
    try:
        return date.fromisoformat(f"{value}-01")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="月份格式必须为 YYYY-MM") from exc


def _leadership_response(data: dict) -> dict:
    data["analysis_source_version"] = leadership_analysis_source_version(data)
    data["analysis_summary_source_version"] = analysis_table_source_version(
        data.get("monthly_records") or []
    )
    data.update(leadership_metrics(data))
    return data


router.dependencies.append(Depends(device_state))


@query_requests.route(router.get("", response_model=None, responses={200: {"model": ApiEnvelope[LeadershipReport]}}),
    local_when=lambda request: not any(key in request.query_params for key in ('start_date', 'end_date')))
def get_leadership_report(
    request: Request,
    report_month: str | None = Query(
        default=None,
        pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
        description="报表月份，格式 YYYY-MM",
    ),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    refresh: bool = Query(default=False, description="提交后台刷新并返回现有快照"),
) -> dict:
    selected_start = start_date or end_date
    selected_end = end_date or start_date
    query = {'start': selected_start, 'end': selected_end} if selected_start else {'report_month': _parse_month(report_month, request_settings(request).timezone)}
    data = statistics_page(device_state(request).report_provider, 'leadership-range' if selected_start else 'leadership', query, refresh=refresh)
    if selected_start:
        assert selected_end is not None
        data.update(period_start=selected_start.isoformat(), period_end=selected_end.isoformat(),
                    aggregation='day' if (selected_end - selected_start).days < 90 else 'month')
    data['snapshot'].update(stale=data['meta']['report_data']['stale'], refreshing=data['meta']['report_data']['refreshing'])
    return {'success': True, 'data': _leadership_response(data), 'request_id': request.state.request_id}


@query_requests.route(router.post("/refresh", status_code=status.HTTP_202_ACCEPTED, response_model=None, responses={202: {"model": ApiEnvelope[LeadershipReport]}}))
def refresh_leadership_report(
    payload: LeadershipRefreshRequest,
    request: Request,
) -> dict:
    data = statistics_page(device_state(request).report_provider, 'leadership', {'report_month': _parse_month(payload.report_month, request_settings(request).timezone)}, refresh=True)
    data['snapshot'].update(stale=data['meta']['report_data']['stale'], refreshing=data['meta']['report_data']['refreshing'])
    return {'success': True, 'data': _leadership_response(data), 'request_id': request.state.request_id}

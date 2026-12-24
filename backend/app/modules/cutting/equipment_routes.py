from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request

from app.api.route_policy import scoped_route
from app.api.workloads import query_requests
from app.api.devices import device_state, device_settings
from app.modules.reports.reads import statistics_page
from app.api.auth import require_admin
from app.models.contracts import ApiEnvelope
from app.modules.energy.contracts import EquipmentReport


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.api.equipment')
router = APIRouter(
    route_class=scoped_route('line', line_types=('cutting',)),
    prefix="/api/v1/equipment-report",
    tags=["equipment-report"],
    dependencies=[Depends(require_admin)],
)


router.dependencies.append(Depends(device_state))


@query_requests.route(router.get("", response_model=None, responses={200: {"model": ApiEnvelope[EquipmentReport]}}))
def get_equipment_report(
    request: Request,
    report_date: date | None = Query(default=None),
    refresh: bool = Query(default=False, description="忽略缓存并重新查询"),
) -> dict:
    selected = report_date or datetime.now(ZoneInfo(device_settings(request).timezone)).date()
    data = statistics_page(device_state(request).report_provider, 'equipment', {'report_date': selected}, refresh=refresh)
    return {'success': True, 'data': data, 'request_id': request.state.request_id}

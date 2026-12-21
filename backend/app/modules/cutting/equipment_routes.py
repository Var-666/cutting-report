from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.route_policy import scoped_route
from app.core.report_deadline import ReportOperationTimeout
from app.core.sql_capacity import SqlCapacityError
from app.api.workloads import query_requests
from app.api.devices import device_state, device_settings
from app.api.runtime import request_settings
from app.modules.reports.reads import statistics_page
from app.api.auth import require_admin
from app.database.sqlserver import SqlServerConfigurationError
from app.models.domain import ReportFilter, to_primitive
from app.models.contracts import ApiEnvelope
from app.modules.energy.contracts import EquipmentReport
from app.modules.energy.equipment import summarize_equipment
from app.core.request_cancellation import SqlRequestCancelled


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
    configuration = request_settings(request)
    selected = report_date or datetime.now(ZoneInfo(device_settings(request).timezone)).date()
    data = statistics_page(device_state(request).report_provider, 'equipment', {'report_date': selected}, refresh=refresh)
    if data is not None:
        return {'success': True, 'data': data, 'request_id': request.state.request_id}
    try:
        selected_date = report_date
        if selected_date is None:
            energy = device_state(request).energy_service.enrich([])
            today = datetime.now(ZoneInfo(configuration.timezone)).date()
            selected_date = device_state(request).query_service.latest_production_date(
                today, force=refresh
            )
        if selected_date is None:
            return {
                "success": True,
                "data": {
                    "report_date": None,
                    "records": [],
                    "summary": summarize_equipment([], energy.mode),
                    "data_updated_at": None,
                    "energy_notice": energy.notice,
                    "units": energy.units,
                },
                "request_id": request.state.request_id,
            }

        equipment_data = device_state(request).query_service.fetch_equipment_data(
            ReportFilter(report_date=selected_date), force=refresh
        )
        energy = device_state(request).energy_service.enrich(equipment_data.records, force=refresh)
        records = energy.records
    except (SqlRequestCancelled, SqlCapacityError, ReportOperationTimeout):
        raise
    except SqlServerConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("equipment report query failed")
        raise HTTPException(status_code=500, detail="设备报表查询失败。") from exc

    return {
        "success": True,
        "data": {
            "report_date": selected_date.isoformat(),
            "records": to_primitive(records[: configuration.report_max_detail_rows]),
            "summary": to_primitive(summarize_equipment(records, energy.mode)),
            "data_updated_at": to_primitive(equipment_data.data_updated_at),
            "energy_notice": energy.notice,
            "units": energy.units,
            "truncated": len(records) > configuration.report_max_detail_rows,
        },
        "request_id": request.state.request_id,
    }

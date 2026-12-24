from datetime import date
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.route_policy import scoped_route
from app.api.workloads import query_requests
from app.api.devices import device_state
from app.modules.reports.reads import statistics_page
from app.api.auth import require_admin
from app.models.contracts import ApiEnvelope
from app.modules.energy.contracts import EnergyDayReport, TaskEnergyReport, EnergyMonthReport, EnergyPeriodReport, EnergyRangeReport
from app.modules.energy.equipment import equipment_analysis_source_version
from app.modules.reports.analysis.source_versions import analysis_table_source_version


router = APIRouter(
    prefix="/api/v1/energy-report", tags=["energy-report"], dependencies=[Depends(require_admin)],
    route_class=scoped_route('line', line_types=('cutting',)),
)
# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.api.energy')


def _task_response(task_report: dict) -> dict:
    task_report.pop("source_failed", None)
    task_report["analysis_source_version"] = equipment_analysis_source_version(
        task_report
    )
    return task_report


router.dependencies.append(Depends(device_state))


@query_requests.route(router.get("/day", response_model=None, responses={200: {"model": ApiEnvelope[EnergyDayReport]}}))
def get_energy_day(request: Request, report_date: date | None = None, refresh: bool = False):
    service = device_state(request).energy_period_service
    selected = report_date or service.now().date()
    if not 1900 <= selected.year <= 2100:
        raise HTTPException(status_code=422, detail="日期需在 1900—2100 年之间")
    data = statistics_page(device_state(request).report_provider, 'energy:day', {'report_date': selected}, refresh=refresh)
    return {'success': True, 'data': data, 'request_id': request.state.request_id}


@query_requests.route(router.get("/tasks", response_model=None, responses={200: {"model": ApiEnvelope[TaskEnergyReport]}}))
def get_task_energy_day(request: Request, report_date: date | None = None, refresh: bool = False):
    service = device_state(request).energy_period_service
    selected = report_date or service.now().date()
    if not 1900 <= selected.year <= 2100:
        raise HTTPException(status_code=422, detail="日期需在 1900—2100 年之间")
    data = statistics_page(device_state(request).report_provider, 'energy:tasks', {'report_date': selected}, refresh=refresh)
    return {'success': True, 'data': _task_response(data), 'request_id': request.state.request_id}


@query_requests.route(router.get("/month", response_model=None, responses={200: {"model": ApiEnvelope[EnergyMonthReport]}}))
def get_energy_month(request: Request, report_month: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), refresh: bool = False):
    try:
        selected = date.fromisoformat(report_month + "-01")
        if not 1900 <= selected.year <= 2100:
            raise ValueError()
    except ValueError:
        raise HTTPException(status_code=422, detail="月份无效") from None
    data = statistics_page(device_state(request).report_provider, 'energy:month', {'report_month': report_month}, refresh=refresh)
    return {"success": True, "data": data, "request_id": request.state.request_id}


@query_requests.route(router.get("/monthly-range", response_model=None, responses={200: {"model": ApiEnvelope[EnergyPeriodReport]}}))
def get_energy_monthly_range(request: Request, start_date: date, end_date: date, refresh: bool = False):
    data = statistics_page(device_state(request).report_provider, 'energy:monthly-range', {'start': start_date, 'end': end_date}, refresh=refresh)
    worker = device_state(request).energy_history_worker
    if data.get('missing_day_count', 0):
        worker.schedule_range(start_date, end_date)
        data['syncing'] = worker.is_syncing_range(start_date, end_date)
    data['analysis_source_version'] = analysis_table_source_version(data.get('rows') or [])
    return {'success': True, 'data': data, 'request_id': request.state.request_id}


@query_requests.route(router.get("/range", response_model=None, responses={200: {"model": ApiEnvelope[EnergyRangeReport]}}))
def get_energy_range(
    request: Request,
    start_date: date,
    end_date: date,
    refresh: bool = False,
):
    data = statistics_page(device_state(request).report_provider, 'energy:range', {'start': start_date, 'end': end_date}, refresh=refresh)
    data['task_report']['meta'] = data['meta']
    data['period_report']['meta'] = data['meta']
    _task_response(data['task_report'])
    return {'success': True, 'data': data, 'request_id': request.state.request_id}

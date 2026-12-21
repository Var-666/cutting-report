from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from psycopg import Error as PostgresError

from app.api.route_policy import endpoint_policy, scoped_route
from app.api.runtime import application_state, request_settings, runtime_state
from app.api.devices import device_state, device_settings
from app.api.auth import require_admin
from app.models.contracts import ApiEnvelope
from app.modules.alarms.center import AlarmCenterUnavailable, monitor_status, read_center
from app.modules.alarms.contracts import (
    AlarmStatus, AlarmIncident, AlarmIncidentPage, AlarmReport, AlarmReportPage, AlarmCenter,
)
from app.modules.alarms.reports import alarm_report_error_message


router = APIRouter(
    route_class=scoped_route('none', line_types=('cutting',)),
    prefix="/api/v1/alarms",
    tags=["alarms"],
    dependencies=[Depends(require_admin), Depends(device_state)],
)


center_router = APIRouter(
    tags=["alarms"], dependencies=[Depends(require_admin)],
    route_class=scoped_route('none'),
)


def _device_url(device_id: str, url: str) -> str:
    return url + '?' + urlencode({'device_id': device_id})


def _incident_links(items: list[dict], device_id: str | None = None) -> None:
    for item in items:
        has_html = item.pop("report_has_html")
        item["report_error_message"] = alarm_report_error_message(item["report_error_message"])
        item["report_view_url"] = (
            _device_url(device_id or item["device_id"], f"/api/v1/alarms/reports/{item['pdf_report_id']}/view")
            if item["report_status"] == "completed" and has_html else None
        )


def _report_links(items: list[dict], device_id: str | None = None) -> None:
    for report in items:
        report["error_message"] = alarm_report_error_message(report["error_message"])
        if report["status"] == "completed":
            owner = device_id or report["device_id"]
            path = f"/api/v1/alarms/reports/{report['report_id']}"
            report["download_url"] = _device_url(owner, f"{path}/pdf")
            report["view_url"] = _device_url(owner, f"{path}/view")


@center_router.get('/api/v1/alarm-center', response_model=ApiEnvelope[AlarmCenter], response_model_exclude_unset=True)
def alarm_center(
    request: Request,
    status: Literal['open', 'closed'] | None = None,
    severity: Literal['warning', 'high', 'critical'] | None = None,
    incident_page: int = Query(1, ge=1),
    report_page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
) -> dict:
    devices = [line.cutting() for line in runtime_state(request).lines.values()
               if line.config.enabled and line.config.type == 'cutting']
    try:
        runtime = application_state(request)
        data = read_center(runtime.database, devices, runtime.worker_status_reader.status,
                           status, severity, incident_page, report_page, page_size)
    except (AlarmCenterUnavailable, PostgresError) as exc:
        raise HTTPException(status_code=503, detail="告警中心数据暂不可用") from exc
    _incident_links(data["incidents"]["items"])
    _report_links(data["reports"]["items"])
    if latest := data["latest_model_report"]:
        _report_links([latest])
    return {"success": True, "data": data, "request_id": request.state.request_id}


@router.get("/status", response_model=ApiEnvelope[AlarmStatus], response_model_exclude_unset=True)
def alarm_status(request: Request) -> dict:
    device = device_state(request)
    return {
        "success": True,
        "data": monitor_status(device, application_state(request).worker_status_reader.status),
        "request_id": request.state.request_id,
    }


@router.get("/incidents", response_model=ApiEnvelope[list[AlarmIncident]], response_model_exclude_unset=True)
@endpoint_policy(historical=True)
def list_alarm_incidents(
    request: Request,
    status: Literal["open", "closed"] | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> dict:
    return {
        "success": True,
        "data": device_state(request).alarm_repository.list_incidents(
            status,
            limit,
            monitor_start_at=device_settings(request).alarm_monitor_start_at,
        ),
        "request_id": request.state.request_id,
    }


@router.get("/incidents/page", response_model=ApiEnvelope[AlarmIncidentPage], response_model_exclude_unset=True)
@endpoint_policy(historical=True)
def page_alarm_incidents(
    request: Request,
    status: Literal["open", "closed"] | None = None,
    severity: Literal["warning", "high", "critical"] | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
) -> dict:
    result = device_state(request).alarm_repository.page_incidents(
        monitor_start_at=device_settings(request).alarm_monitor_start_at,
        status=status,
        severity=severity,
        page=page,
        page_size=page_size,
    )
    _incident_links(result["items"], device_settings(request).device_id)
    return {
        "success": True,
        "data": result,
        "request_id": request.state.request_id,
    }


@router.get("/reports", response_model=ApiEnvelope[list[AlarmReport]], response_model_exclude_unset=True)
@endpoint_policy(historical=True)
def list_alarm_reports(
    request: Request, limit: int = Query(50, ge=1, le=200)
) -> dict:
    reports = device_state(request).alarm_repository.reports.list_reports(
        limit, monitor_start_at=device_settings(request).alarm_monitor_start_at
    )
    _report_links(reports, device_settings(request).device_id)
    return {
        "success": True,
        "data": reports,
        "request_id": request.state.request_id,
    }


@router.get("/reports/page", response_model=ApiEnvelope[AlarmReportPage], response_model_exclude_unset=True)
@endpoint_policy(historical=True)
def page_alarm_reports(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
) -> dict:
    result = device_state(request).alarm_repository.reports.page_reports(
        monitor_start_at=device_settings(request).alarm_monitor_start_at,
        page=page,
        page_size=page_size,
    )
    _report_links(result["items"], device_settings(request).device_id)
    return {
        "success": True,
        "data": result,
        "request_id": request.state.request_id,
    }


@router.delete("/reports/{report_id}", response_model=ApiEnvelope[bool])
def delete_alarm_report(report_id: str, request: Request) -> dict:
    deleted = application_state(request).retention_service.delete_alarm_report(
        report_id, machine_no=device_settings(request).report_machine_no,
        source_name=device_state(request).alarm_repository.source_name,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="未找到可删除的已生成告警报告")
    return {"success": True, "data": deleted, "request_id": request.state.request_id}


def _report_path(request: Request, report_id: str, field: str) -> tuple[dict, Path]:
    report = device_state(request).alarm_repository.reports.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="告警报告不存在")
    relative_path = report.get(field)
    if report["status"] != "completed" or not relative_path:
        raise HTTPException(status_code=404, detail="告警报告文件尚未生成")
    root = request_settings(request).reports_dir.resolve()
    path = (root / relative_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="告警报告文件不存在")
    return report, path


@router.get("/reports/{report_id}/pdf")
@endpoint_policy(historical=True)
def download_alarm_report(report_id: str, request: Request) -> FileResponse:
    report, path = _report_path(request, report_id, "pdf_relative_path")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=report["pdf_filename"],
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.get("/reports/{report_id}/view")
@endpoint_policy(historical=True)
def view_alarm_report(report_id: str, request: Request) -> FileResponse:
    _, path = _report_path(request, report_id, "html_relative_path")
    return FileResponse(
        path,
        media_type="text/html; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )

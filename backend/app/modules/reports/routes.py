from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from app.api.route_policy import endpoint_policy, scoped_route
from app.runtime.web import run_request_sync as run_in_threadpool

from app.api.runtime import application_state, request_settings
from app.api.workloads import pdf_requests
from app.api.devices import line_state
from app.api.auth import require_admin
from app.api.permissions import check_report_type, report_types
from app.core.operations_logging import event, operation_context
from app.models.api import ReportCreateRequest
from app.models.contracts import ApiEnvelope, Page
from app.models.report_contracts import ReportAccepted, ReportJob, ReportType
from app.modules.reports.generation.common import job_parameters, job_period
from app.modules.reports.pdf import PdfRenderError
from app.modules.reports.repository import EXPORT_PREFIX, ReportJobSpec
from app.modules.reports.service import archived_report_path
from app.modules.reports.provider import InvalidExportParameters, ReportExportTarget
from app.runtime.production_lines import ProductionLineRuntime


router = APIRouter(
    route_class=scoped_route('line', line_types=('cutting', 'welding')),
    prefix="/api/v1/reports",
    tags=["reports"],
    dependencies=[Depends(require_admin)],
)
view_router = APIRouter(
    tags=["reports"], dependencies=[Depends(require_admin)],
    route_class=scoped_route('none'),
)
# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.api.reports')


def _request_id(request: Request) -> str:
    return request.state.request_id


def _serialize_job(job: dict, reports_dir: Path) -> dict:
    report_id = job["report_id"]
    period_start, period_end = job_period(job)
    result = {
        "report_id": report_id,
        "status": job["status"],
        "report_type": job["report_type"],
        "definition_id": job.get("definition_id"),
        "report_title": job.get("report_title"),
        "stage_message": job["stage_message"],
        "report_date": job["report_date"],
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "project_code": job["project_code"],
        "ship_no": job["ship_no"],
        "created_at": job["created_at"],
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "ai_status": job.get("ai_status"),
        "error": None,
    }
    result['device_id'] = job['device_id']
    if job["status"] == "completed":
        try:
            archived_report_path(reports_dir, job)
        except OSError:
            message = "报表 HTML 文件缺失或不完整，请重新生成报告。"
            result.update(status="failed", stage_message=message, error={"code": "REPORT_FILE_UNAVAILABLE", "message": message})
            return result
        result.update(
            {
                "filename": job.get("filename"),
                "task_count": job.get("task_count"),
                "file_size": job.get("file_size"),
                "view_url": f"/reports/{report_id}/view",
                "download_url": f"/api/v1/reports/{report_id}/download",
                "generated_at": job.get("generated_at"),
            }
        )
    if job["status"] == "failed":
        result["error"] = {
            "code": job.get("error_code") or "REPORT_GENERATION_FAILED",
            "message": job.get("stage_message") or "报告生成失败",
        }
    for field in ('view_url', 'download_url'):
        if result.get(field):
            result[field] += '?' + urlencode({'device_id': result['device_id']})
    return result


router.dependencies.append(Depends(line_state))
view_router.dependencies.append(Depends(line_state))


def _export_target(line: ProductionLineRuntime) -> ReportExportTarget:
    target = line.export_target
    if target is None:
        raise HTTPException(status_code=403, detail='当前产线不支持该报表类型')
    return target


@router.post("", status_code=202, response_model=None, responses={202: {"model": ApiEnvelope[ReportAccepted]}})
def create_report(payload: ReportCreateRequest, request: Request,
                  user: Annotated[dict, Depends(require_admin)],
                  idempotency_key: Annotated[uuid.UUID | None, Header()] = None) -> dict:
    check_report_type(request, payload.report_type)
    now = datetime.now(ZoneInfo(request_settings(request).timezone))
    report_date, start, end = payload.report_date, payload.period_start, payload.period_end
    assert report_date is not None and start is not None and end is not None
    line = line_state(request)
    line_id = line.config.id
    target = _export_target(line)
    if payload.report_type not in target.export_types:
        raise HTTPException(status_code=403, detail='当前产线不支持该报表类型')
    try:
        parameters = target.normalize_export_parameters(payload)
    except InvalidExportParameters as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    report_id = f"{EXPORT_PREFIX}{uuid.uuid4().hex}"
    if idempotency_key is not None:
        identity = json.dumps([user["user_id"], line_id, idempotency_key.hex])
        report_id = f"{EXPORT_PREFIX}{sha256(identity.encode()).hexdigest()}"
    explicit_period = bool({"period_start", "period_end"} & payload.model_fields_set)
    fields = {
        "report_date": report_date.isoformat(),
        "project_code": payload.project_code, "ship_no": payload.ship_no,
        "report_type": payload.report_type, "definition_id": None,
        "period_start": start.isoformat() if explicit_period else None,
        "period_end": end.isoformat() if explicit_period else None,
    }
    metadata = target.metadata
    existing = metadata.get_job(report_id) if idempotency_key is not None else None
    if existing is None:
        created = metadata.create_job(
            report_id=report_id, request_id=_request_id(request), created_at=now.isoformat(timespec="seconds"),
            spec=ReportJobSpec(parameters=parameters, **fields), allow_existing=idempotency_key is not None,
        )
        if idempotency_key is not None and not created:
            existing = metadata.get_job(report_id)
            if existing is None:
                raise HTTPException(status_code=409, detail="暂时无法确认任务，请稍后重试确认创建结果")
    if existing is not None and (
        any(existing[key] != value for key, value in fields.items())
        or json.dumps(job_parameters(existing), sort_keys=True) != json.dumps(parameters, sort_keys=True)
    ):
        raise HTTPException(status_code=409, detail="此创建请求已用于不同报表条件")
    return {
        "success": True,
        "data": {
            "report_id": report_id,
            "status": "pending",
            "status_url": f"/api/v1/reports/{report_id}/status?" + urlencode({"device_id": line_id}),
        },
        "request_id": _request_id(request),
    }


def _check_job_access(request: Request, job: dict) -> None:
    check_report_type(request, job["report_type"])
    # Production summaries are archived as workshop jobs even when they include welding data.
    allowed = report_types(request)
    if (allowed is not None and "welding" not in allowed and job["report_type"] == "workshop"
            and job_parameters(job).get("comprehensive_welding")):
        raise HTTPException(403, "综合报表包含未授权的焊接报表数据")


@router.get("/{report_id}/status", response_model=None, responses={200: {"model": ApiEnvelope[ReportJob]}})
@endpoint_policy(historical=True)
def get_report_status(report_id: str, request: Request) -> dict:
    job = _export_target(line_state(request)).metadata.get_job(report_id)
    if job is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    _check_job_access(request, job)
    return {
        "success": True,
        "data": _serialize_job(job, request_settings(request).reports_dir),
        "request_id": _request_id(request),
    }


@router.get("", response_model=None, responses={200: {"model": ApiEnvelope[Page[ReportJob]]}})
@endpoint_policy(historical=True)
def list_reports(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    report_date: date | None = None,
    project_code: str | None = Query(None, max_length=128),
    ship_no: str | None = Query(None, max_length=128),
    report_type: ReportType | None = None,
) -> dict:
    if report_type:
        check_report_type(request, report_type)
    items, total = _export_target(line_state(request)).metadata.list_reports(
        page=page,
        page_size=page_size,
        report_date=report_date.isoformat() if report_date else None,
        project_code=project_code,
        ship_no=ship_no,
        report_type=report_type,
        allowed_types=report_types(request),
    )
    reports_dir = request_settings(request).reports_dir
    return {
        "success": True,
        "data": {
            "items": [_serialize_job(item, reports_dir) for item in items],
            "page": page,
            "page_size": page_size,
            "total": total,
        },
        "request_id": _request_id(request),
    }


def _resolve_report_file(request: Request, report_id: str) -> tuple[dict, Path]:
    job = _export_target(line_state(request)).metadata.get_job(report_id)
    if job is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    _check_job_access(request, job)
    relative_path = job.get("relative_path")
    if job["status"] != "completed" or not relative_path:
        raise HTTPException(status_code=404, detail="报告文件尚未生成")
    try:
        path = archived_report_path(request_settings(request).reports_dir, job, verify_hash=True)
    except OSError as exc:
        event(logger, logging.WARNING, "报表 HTML 无法下载", error_code="REPORT_FILE_UNAVAILABLE",
              report_id=report_id, line_id=job.get("device_id"), stage="download", related_kind="reports")
        raise HTTPException(status_code=404, detail="报表 HTML 文件缺失或不完整，请重新生成报告") from exc
    return job, path


@router.get("/{report_id}/download", response_class=FileResponse, responses={200: {"content": {media: {"schema": {"type": "string", "format": "binary"}} for media in ("text/html", "application/pdf")}}})
@endpoint_policy(historical=True)
async def download_report(
    report_id: str,
    request: Request,
    format: Literal["html", "pdf"] = Query("html"),
) -> FileResponse:
    job, path = await run_in_threadpool(_resolve_report_file, request, report_id)
    if format == "pdf":
        try:
            with operation_context(report_id=report_id, line_id=job.get("device_id"), related_kind="reports"):
                path = await pdf_requests.run_sync(application_state(request).pdf_service.render, path, _request=request)
        except PdfRenderError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        filename = Path(job["filename"]).with_suffix(".pdf").name
        media_type = "application/pdf"
    else:
        filename = job["filename"]
        media_type = "text/html; charset=utf-8"
    cleanup = None
    if report_id.startswith(EXPORT_PREFIX) and "range" not in request.headers:
        cleanup = BackgroundTask(
            application_state(request).retention_service.finish_export,
            report_id, device_id=job["device_id"], relative_path=job["relative_path"],
        )
    return FileResponse(
        path,
        background=cleanup,
        media_type=media_type,
        filename=filename,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@view_router.get("/reports/{report_id}/view")
@endpoint_policy(historical=True)
def view_report(report_id: str, request: Request) -> FileResponse:
    _, path = _resolve_report_file(request, report_id)
    return FileResponse(
        path,
        media_type="text/html; charset=utf-8",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )

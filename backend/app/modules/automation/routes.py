from __future__ import annotations

import logging
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from app.api.route_policy import endpoint_policy, scoped_route
from app.api.validation import Validation
from app.api.runtime import application_state, request_automation_settings, request_settings, runtime_state
from app.api.auth import require_admin
from app.modules.automation.configuration import AutomationConfigurationRequest, automation_configuration_data
from app.api.configuration_management import available_configuration, receipt, saved_settings, writer
from app.models.contracts import ApiEnvelope, Items, Page
from app.modules.automation.contracts import (AutomationConfiguration, AutomationStatus, AutomationSchedule, ScheduledRun, EmailDelivery, EmailResolution, Deleted, Queued, Resolved)
from app.models.configuration_contracts import ConfigurationSaved
from app.modules.automation.contracts import ManualRunConfirmation, ManualRunPreview, ReportPeriod, ScheduleQueryWindow
from app.modules.automation.recipients import mailbox
from app.modules.automation.repository import RunPreviewChanged


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.api.automation')
router = APIRouter(
    route_class=scoped_route('none', line_types=('cutting',)),
    prefix="/api/v1/automation",
    tags=["report-automation"],
    dependencies=[Depends(require_admin)],
)


class RecipientResolution(BaseModel):
    recipient: str = Field(min_length=1, max_length=320)
    outcome: Literal["accepted", "not_accepted"]


class DeliveryResolutionRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=255)
    outcomes: list[RecipientResolution] = Field(min_length=1, max_length=100)
    evidence_note: str = Field(min_length=1, max_length=1000)

    @field_validator("evidence_note")
    @classmethod
    def require_evidence(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("必须填写邮件服务器核对依据")
        return value.strip()


class ScheduleEnabledRequest(BaseModel):
    enabled: bool = Field(strict=True)


class SchedulePayload(BaseModel):
    device_id: str

    name: str = Field(min_length=2, max_length=80)
    report_type: Literal["leadership", "workshop", "equipment"]
    frequency: Literal["daily", "weekly", "monthly"] = "daily"
    run_time: str = Field(default="18:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    weekday: int | None = Field(default=None, ge=1, le=7)
    month_day: int | None = Field(default=None, ge=1, le=28)
    report_period: ReportPeriod = "previous_day"
    query_window: ScheduleQueryWindow | None = None
    message_body: str = Field(default='', max_length=4000)

    recipients: list[str] = Field(min_length=1, max_length=20)
    subject_template: str = Field(
        default="{report_name} - {report_date}", min_length=2, max_length=200
    )
    chart_type: Literal["bar_line", "bar", "line", "area"] = "bar_line"
    attach_report: bool = True
    max_attempts: int = Field(default=3, ge=1, le=10)
    enabled: bool = True

    @field_validator('message_body')
    @classmethod
    def validate_message_body(cls, value: str) -> str:
        if '\x00' in value:
            raise ValueError('邮件正文包含无效字符')
        return value.replace('\r\n', '\n').replace('\r', '\n').strip()

    @field_validator("name", "subject_template")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or any(char in cleaned for char in "\r\n"):
            raise ValueError("不能为空或包含换行符")
        return cleaned

    @field_validator("recipients")
    @classmethod
    def validate_recipients(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(mailbox(value) for value in values))

    @model_validator(mode="after")
    def validate_schedule_shape(self):
        if self.frequency == "weekly" and self.weekday is None:
            raise ValueError("每周任务必须选择星期")
        if self.frequency == "monthly" and self.month_day is None:
            raise ValueError("每月任务必须选择执行日")
        if self.report_period == 'custom_time':
            if self.report_type != 'workshop' or self.query_window is None:
                raise ValueError('自定义时段需要选择车间报表并填写查询起止时间')
            if self.query_window.end_day == 0 and self.query_window.end_time > self.run_time:
                raise ValueError('查询结束时间不能晚于执行时间')
        elif self.query_window is not None:
            raise ValueError('请先选择自定义时段')
        month_periods = {"current_month", "previous_month"}
        if self.report_type == "leadership" and self.report_period not in month_periods:
            raise ValueError("领导报表必须选择本月或上月")
        if self.report_type != "leadership" and self.report_period in month_periods:
            raise ValueError("日报必须选择当日或前一日")
        return self


def _now(request: Request) -> datetime:
    return datetime.now(ZoneInfo(request_settings(request).timezone))


def _envelope(request: Request, data: object) -> dict:
    return {"success": True, "data": data, "request_id": request.state.request_id}


@router.get("/configuration", response_model=None, responses={200: {"model": ApiEnvelope[AutomationConfiguration]}})
@endpoint_policy(validation=Validation.CONFIGURATION)
def get_automation_configuration(request: Request) -> dict:
    return _envelope(request, automation_configuration_data(saved_settings(request)))


@router.put("/configuration", response_model=None, responses={200: {"model": ApiEnvelope[ConfigurationSaved]}})
@endpoint_policy(validation=Validation.CONFIGURATION)
def save_automation_configuration(
    payload: AutomationConfigurationRequest, request: Request, admin: dict = Depends(require_admin)
) -> dict:
    try:
        with available_configuration():
            writer(request).save_automation(payload, updated_by=admin['user_id'])
    except ValueError:
        raise HTTPException(422, '自动化配置无效，请核对邮件配置') from None
    return _envelope(request, receipt())


@router.get("/status", response_model=None, responses={200: {"model": ApiEnvelope[AutomationStatus]}})
def status(request: Request) -> dict:
    current_settings = request_automation_settings(request)
    return _envelope(
        request,
        {
            "automation_enabled": current_settings.automation_enabled,
            "smtp": application_state(request).email_service.status(
                settings_snapshot=current_settings
            ),
            "summary": application_state(request).automation.summary(),
        },
    )


@router.get("/schedules", response_model=None, responses={200: {"model": ApiEnvelope[Items[AutomationSchedule]]}})
def list_schedules(request: Request) -> dict:
    return _envelope(request, {"items": application_state(request).automation.list_schedules()})


@router.post("/schedules", status_code=201, response_model=None, responses={201: {"model": ApiEnvelope[AutomationSchedule]}})
def create_schedule(
    payload: SchedulePayload,
    request: Request,
    user: dict = Depends(require_admin),
) -> dict:
    line = runtime_state(request).lines.get(payload.device_id)
    if line is None or not line.config.enabled or line.pipeline is None:
        raise HTTPException(status_code=422, detail="产线未启用或不支持自动化报表")

    now = _now(request)
    data = application_state(request).automation_service.enrich_schedule(
        payload.model_dump(), now
    )
    item = application_state(request).automation.create_schedule(
        data, user=user, now=now.isoformat(timespec="seconds")
    )
    return _envelope(request, item)


@router.put("/schedules/{schedule_id}", response_model=None, responses={200: {"model": ApiEnvelope[AutomationSchedule]}})
def update_schedule(
    schedule_id: str,
    payload: SchedulePayload,
    request: Request,
) -> dict:
    line = runtime_state(request).lines.get(payload.device_id)
    if line is None or not line.config.enabled or line.pipeline is None:
        raise HTTPException(status_code=422, detail="产线未启用或不支持自动化报表")

    now = _now(request)
    data = application_state(request).automation_service.enrich_schedule(
        payload.model_dump(), now
    )
    item = application_state(request).automation.update_schedule(
        schedule_id, data, now=now.isoformat(timespec="seconds")
    )
    if item is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return _envelope(request, item)


@router.patch("/schedules/{schedule_id}", response_model=None, responses={200: {"model": ApiEnvelope[AutomationSchedule]}})
def set_schedule_enabled(schedule_id: str, payload: ScheduleEnabledRequest, request: Request) -> dict:
    item = application_state(request).automation_service.set_schedule_enabled(schedule_id, payload.enabled, _now(request))
    if item is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return _envelope(request, item)


@router.delete("/schedules/{schedule_id}", response_model=None, responses={200: {"model": ApiEnvelope[Deleted]}})
def delete_schedule(schedule_id: str, request: Request) -> dict:
    if not application_state(request).automation.delete_schedule(schedule_id):
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return _envelope(request, {"deleted": True})


@router.get("/schedules/{schedule_id}/run-preview", response_model=ApiEnvelope[ManualRunPreview])
def preview_schedule(schedule_id: str, request: Request) -> dict:
    try:
        preview = application_state(request).automation_service.preview_run(schedule_id, _now(request))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="计划产线不可用，请先检查设备配置") from exc
    if preview is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return _envelope(request, preview)


@router.post("/schedules/{schedule_id}/run", status_code=202, response_model=ApiEnvelope[ScheduledRun])
def run_schedule(schedule_id: str, request: Request, confirmation: ManualRunConfirmation | None = None) -> dict:
    try:
        run = application_state(request).automation_service.run_now(
            schedule_id, _now(request), revision=confirmation.revision if confirmation else None,
        )
    except RunPreviewChanged as exc:
        raise HTTPException(status_code=409, detail="计划或统计范围已变化，本次未提交，请重新核对") from exc
    if run is None:
        raise HTTPException(status_code=404, detail="定时任务不存在或无法执行")
    return _envelope(request, run)


@router.get("/runs/{run_id}", response_model=ApiEnvelope[ScheduledRun])
def get_run(run_id: str, request: Request) -> dict:
    run = application_state(request).automation_service.run_progress(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    return _envelope(request, run)


@router.post('/runs/{run_id}/cancel', response_model=ApiEnvelope[ScheduledRun])
def cancel_run(run_id: str, request: Request) -> dict:
    try:
        run = application_state(request).automation_service.cancel_run(run_id, _now(request))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if run is None:
        raise HTTPException(status_code=404, detail='执行记录不存在')
    return _envelope(request, run)


@router.get("/deliveries", response_model=None, responses={200: {"model": ApiEnvelope[Page[EmailDelivery]]}})
def list_deliveries(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str = Query(default="", max_length=200),
) -> dict:
    items, total = application_state(request).automation.deliveries.list_deliveries(
        page=page, page_size=page_size, search=search.strip()
    )
    return _envelope(
        request,
        {"items": items, "total": total, "page": page, "page_size": page_size},
    )


@router.post("/deliveries/{delivery_id}/retry", status_code=202, response_model=None, responses={202: {"model": ApiEnvelope[Queued]}})
def retry_delivery(delivery_id: str, request: Request) -> dict:
    now = _now(request).isoformat(timespec="seconds")
    if application_state(request).automation.deliveries.delivery_state(delivery_id) is None:
        raise HTTPException(status_code=404, detail="邮件发送记录不存在")
    if not application_state(request).automation.deliveries.retry_delivery(delivery_id, now=now):
        raise HTTPException(status_code=409, detail="仅明确失败的邮件可重试；发送中、已发送或结果待核对的邮件不可重发")
    return _envelope(request, {"queued": True})


@router.delete("/deliveries/{delivery_id}", response_model=ApiEnvelope[Deleted])
def dismiss_delivery(delivery_id: str, request: Request) -> dict:
    result = application_state(request).automation.deliveries.dismiss_delivery(
        delivery_id, now=_now(request).isoformat(timespec="seconds"),
    )
    if result is None:
        raise HTTPException(status_code=404, detail="邮件发送记录不存在")
    if not result:
        raise HTTPException(status_code=409, detail="仅可删除明确失败的投递异常，邮件状态可能已变化，请刷新后重试")
    return _envelope(request, {"deleted": True})


@router.post("/deliveries/{delivery_id}/resolve", response_model=None, responses={200: {"model": ApiEnvelope[Resolved]}})
def resolve_delivery(delivery_id: str, payload: DeliveryResolutionRequest, request: Request,
                     user: dict = Depends(require_admin)) -> dict:
    try:
        changed = application_state(request).automation.deliveries.resolve_unknown_delivery(
            delivery_id, message_id=payload.message_id,
            outcomes=[item.model_dump() for item in payload.outcomes],
            evidence_note=payload.evidence_note, user=user,
            now=_now(request).isoformat(timespec="seconds"),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not changed:
        raise HTTPException(status_code=409, detail="仅结果待核对的邮件可处理，请刷新当前状态")
    return _envelope(request, {"resolved": True})


@router.get("/deliveries/{delivery_id}/resolutions", response_model=None, responses={200: {"model": ApiEnvelope[Items[EmailResolution]]}})
def delivery_resolutions(delivery_id: str, request: Request) -> dict:
    return _envelope(request, {"items": application_state(request).automation.deliveries.delivery_resolutions(delivery_id)})

from __future__ import annotations

import ipaddress
from datetime import date
from typing import Any, Literal, Self

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ModelWrapValidatorHandler, PrivateAttr, ValidationError, field_validator, model_validator

from app.api.route_policy import endpoint_policy, scoped_route
from app.api.validation import Validation
from app.api.workloads import query_requests
from app.api.runtime import runtime_state, request_settings
from app.api.auth import require_admin
from app.models.conditions import ConditionSearch
from app.models.conditions import ConditionError
from app.modules.dispatch.service import (
    CuttingDispatchError,
    CuttingFileNotFoundError,
    DispatchConflictError,
    DispatchNotFoundError,
    DuplicateDispatchError,
)
from app.modules.dispatch.magic_box import MagicBoxError
from app.models.contracts import ApiEnvelope, Items, Page
from app.modules.dispatch.contracts import (
    CuttingStatus, CuttingProject, CatalogResult, CuttingFile, CuttingFilePage,
    MachineResult, CuttingDispatch, BatchCreationResult, DispatchTrend,
    MagicBoxTaskFinishedRequest, MagicBoxCallbackResponse,
)

router = APIRouter(
    route_class=scoped_route('none', line_types=('cutting',)),
    prefix="/api/v1/cutting",
    tags=["cutting-dispatch"],
    dependencies=[Depends(require_admin)],
)


callback_router = APIRouter(
    prefix="/api/v1/magic-box/callbacks", tags=["magic-box-callback"],
    route_class=scoped_route('none', validation=Validation.CALLBACK),
)


def require_callback_source(request: Request) -> None:
    configuration = request_settings(request)
    if not configuration.magic_box_callback_enabled:
        raise HTTPException(status_code=404, detail="魔盒回调未启用")
    peer = request.client.host if request.client else ""
    try:
        allowed = ipaddress.ip_address(peer) in {
            ipaddress.ip_address(value) for value in configuration.magic_box_callback_allowed_ips
        }
    except ValueError:
        allowed = False
    if not allowed:
        raise HTTPException(status_code=403, detail="不允许的魔盒回调来源")


@query_requests.route(callback_router.post("/task-finished", response_model=MagicBoxCallbackResponse,
                                         dependencies=[Depends(require_callback_source)]))
def task_finished(payload: MagicBoxTaskFinishedRequest, request: Request) -> MagicBoxCallbackResponse:
    runtime_state(request).cutting_dispatch.receive_completion(
        task_identifier=payload.task_identifier, machine_ip=payload.machine_ip,
        finished_at=payload.finish_time, finish_by=payload.finish_by,
    )
    # The document requires an automatic acknowledgement; confirm this format onsite.
    return MagicBoxCallbackResponse()


def _envelope(request: Request, data: object) -> dict:
    return {"success": True, "data": data, "request_id": request.state.request_id}


class DispatchCreateRequest(BaseModel):
    version_id: str | None = Field(default=None, max_length=128)
    file_path: str | None = Field(default=None, min_length=1, max_length=2048)
    document_id: str | None = Field(default=None, min_length=1, max_length=128)
    download_id: str | None = Field(default=None, pattern=r"^dl_[a-f0-9]{32}$")
    machine_ip: str = Field(min_length=3, max_length=64)
    material: str | None = Field(default=None, max_length=80)
    thickness: float | None = Field(default=None, gt=0, le=1000)
    quantity: int | None = Field(default=1, ge=1, le=10000)
    name_check_confirmed: bool = False

    @field_validator("document_id", "machine_ip")
    @classmethod
    def normalize_required(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned or any(ord(char) < 32 for char in cleaned):
            raise ValueError("不能为空或包含控制字符")
        return cleaned

    @model_validator(mode="after")
    def require_one_file_reference(self):
        if bool(self.document_id) == bool(self.download_id):
            raise ValueError("document_id和download_id必须且只能填写一个")
        if self.download_id and (self.version_id is not None or self.file_path is not None):
            raise ValueError("使用download_id时不能同时提供PDM版本或路径")
        return self

    @field_validator("machine_ip")
    @classmethod
    def validate_machine_ip(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError("目标机床IP格式不正确") from exc
        return value

    @field_validator("material")
    @classmethod
    def normalize_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class DispatchExecuteRequest(BaseModel):
    segment_name: str | None = Field(default=None, max_length=80)

    @field_validator("segment_name")
    @classmethod
    def normalize_segment(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("分段名不能包含控制字符")
        return value.strip() or None


class DispatchBatchItem(BaseModel):
    document_id: str | None = Field(default=None, min_length=1, max_length=128)
    download_id: str | None = Field(default=None, pattern=r"^dl_[a-f0-9]{32}$")
    version_id: str | None = Field(default=None, max_length=128)
    file_path: str | None = Field(default=None, min_length=1, max_length=2048)
    material: str | None = Field(default=None, max_length=80)
    thickness: float | None = Field(default=None, gt=0, le=1000)
    quantity: int | None = Field(default=1, ge=1, le=10000)
    name_check_confirmed: bool = False

    _parameter_error: str | None = PrivateAttr(default=None)

    @model_validator(mode="wrap")
    @classmethod
    def isolate_parameters(cls, value: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        try:
            return handler(value)
        except ValidationError as exc:
            labels = {"material": "材质", "thickness": "板厚", "quantity": "数量"}
            fields = [error["loc"][0] for error in exc.errors() if error["loc"]]
            if not isinstance(value, dict) or not fields or any(key not in labels for key in fields):
                raise
            # Validate the reference separately, retaining the row solely for the failed result.
            item = handler({key: val for key, val in value.items() if key not in labels})
            item._parameter_error = "、".join(labels[str(key)] for key in fields) + "参数无效"
            return item

    def dispatch_input(self) -> dict[str, Any]:
        if self._parameter_error:
            return {"download_id": self.download_id, "document_id": self.document_id,
                    "parameter_error": self._parameter_error}
        return self.model_dump()

    @model_validator(mode="after")
    def require_one_file_reference(self):
        if bool(self.document_id) == bool(self.download_id):
            raise ValueError("document_id和download_id必须且只能填写一个")
        if self.document_id and not self.file_path:
            raise ValueError("直接派发PDM文件时必须提供file_path用于版本路径复核")
        if self.download_id and (self.version_id is not None or self.file_path is not None):
            raise ValueError("使用download_id时不能同时提供PDM版本或路径")
        return self

    @field_validator("material")
    @classmethod
    def normalize_material(cls, value: str | None) -> str | None:
        return DispatchCreateRequest.normalize_optional(value)


class DispatchBatchCreateRequest(BaseModel):
    machine_ip: str = Field(min_length=3, max_length=64)
    items: list[DispatchBatchItem] = Field(min_length=1, max_length=100)

    @field_validator("machine_ip")
    @classmethod
    def validate_machine_ip(cls, value: str) -> str:
        return DispatchCreateRequest.validate_machine_ip(value.strip())

    @field_validator("items")
    @classmethod
    def reject_duplicate_downloads(
        cls, values: list[DispatchBatchItem]
    ) -> list[DispatchBatchItem]:
        references = [
            ("download", item.download_id) if item.download_id else ("document", item.document_id)
            for item in values
        ]
        if len(references) != len(set(references)):
            raise ValueError("批量推送不能重复选择同一个文件")
        return values


@query_requests.route(router.get("/status", response_model=ApiEnvelope[CuttingStatus], response_model_exclude_unset=True))
@endpoint_policy(sql_scope='none')
def cutting_status(
    request: Request,
    scope: str = Query(default="push", pattern=r"^(download|push)$"),
) -> dict:
    return _envelope(
        request,
        runtime_state(request).cutting_dispatch.status(include_magic=scope == "push"),
    )


@query_requests.route(router.get("/machines", response_model=ApiEnvelope[MachineResult], response_model_exclude_unset=True))
@endpoint_policy(sql_scope='none')
def list_machines(request: Request) -> dict:
    try:
        data = runtime_state(request).cutting_dispatch.list_machines()
    except MagicBoxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return _envelope(request, data)


@query_requests.route(router.get("/projects", response_model=ApiEnvelope[Items[CuttingProject]], response_model_exclude_unset=True))
def list_projects(
    request: Request,
    keyword: str = Query(default="", max_length=128),
    limit: int = Query(default=1000, ge=1, le=1000),
) -> dict:
    items = runtime_state(request).cutting_dispatch.list_projects(keyword, limit)
    return _envelope(request, {"items": items})


@query_requests.route(router.get("/catalogs", response_model=ApiEnvelope[CatalogResult], response_model_exclude_unset=True))
def list_catalogs(
    request: Request,
    project_id: str = Query(min_length=1, max_length=128),
) -> dict:
    data = runtime_state(request).cutting_dispatch.list_catalogs(project_id)
    return _envelope(request, data)


@query_requests.route(router.get("/files", response_model=ApiEnvelope[CuttingFilePage], response_model_exclude_unset=True))
def list_files(
    request: Request,
    project_id: str = Query(min_length=1, max_length=128),
    catalog_id: str | None = Query(default=None, max_length=128),
    status: str = Query(default="all", pattern=r"^(all|pending|sent|failed)$"),
    keyword: str = Query(default="", max_length=128),
    file_format: str = Query(default="", max_length=128, pattern=r"^(?:[.][^./\\\s]+)?$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
) -> dict:
    data = runtime_state(request).cutting_dispatch.list_files(
        project_id,
        catalog_id=catalog_id,
        status=status,
        keyword=keyword,
        file_format=file_format,
        page=page,
        page_size=page_size,
    )
    return _envelope(request, data)


@query_requests.route(router.post("/dispatches", status_code=201, response_model=ApiEnvelope[CuttingDispatch], response_model_exclude_unset=True))
def create_dispatch(
    payload: DispatchCreateRequest,
    request: Request,
    user: dict = Depends(require_admin),
) -> dict:
    try:
        item = runtime_state(request).cutting_dispatch.create_dispatch(
            **payload.model_dump(exclude={"name_check_confirmed", "version_id", "file_path"}),
            expected_version_id=payload.version_id, expected_file_path=payload.file_path, user=user
        )
    except CuttingFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DuplicateDispatchError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (CuttingDispatchError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _envelope(request, item)


@query_requests.route(router.post("/dispatches/batch", status_code=201, response_model=ApiEnvelope[BatchCreationResult], response_model_exclude_unset=True))
def create_dispatch_batch(
    payload: DispatchBatchCreateRequest,
    request: Request,
    user: dict = Depends(require_admin),
) -> dict:
    data = runtime_state(request).cutting_dispatch.create_dispatch_batch(
        machine_ip=payload.machine_ip,
        items=[item.dispatch_input() for item in payload.items],
        user=user,
    )
    return _envelope(request, data)


@query_requests.route(router.post("/files/search", response_model=ApiEnvelope[Page[CuttingFile]], response_model_exclude_unset=True))
def search_files(payload: ConditionSearch, request: Request):
    try:
        data = runtime_state(request).cutting_dispatch.search_files(payload.filters, page=payload.page, page_size=payload.page_size, sort=payload.sort)
    except ConditionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return _envelope(request, data)


@router.get("/dispatches", response_model=ApiEnvelope[Page[CuttingDispatch]], response_model_exclude_unset=True)
def list_dispatches(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    start_date: date | None = None,
    end_date: date | None = None,
    date_type: Literal["sent", "completed"] = "sent",
    machine_ip: str | None = Query(default=None, min_length=3, max_length=64),
) -> dict:
    try:
        data = runtime_state(request).cutting_dispatch.list_dispatches(page=page, page_size=page_size,
            start_date=start_date, end_date=end_date, machine_ip=machine_ip, date_type=date_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return _envelope(request, data)


@router.get('/dispatches/trend', response_model=ApiEnvelope[DispatchTrend])
def dispatch_trend(request: Request, start_date: date, end_date: date,
                   machine_ip: str | None = Query(default=None, min_length=3, max_length=64)) -> dict:
    try:
        data = runtime_state(request).cutting_dispatch.dispatch_trend(
            start_date=start_date, end_date=end_date, machine_ip=machine_ip)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return _envelope(request, data)


@router.get("/dispatches/{dispatch_id}", response_model=ApiEnvelope[CuttingDispatch], response_model_exclude_unset=True)
def get_dispatch(dispatch_id: str, request: Request) -> dict:
    try:
        item = runtime_state(request).cutting_dispatch.get_dispatch(dispatch_id)
    except DispatchNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _envelope(request, item)


@query_requests.route(router.post("/dispatches/{dispatch_id}/execute", response_model=ApiEnvelope[CuttingDispatch], response_model_exclude_unset=True))
def execute_dispatch(
    dispatch_id: str,
    request: Request,
    payload: DispatchExecuteRequest | None = None,
    user: dict = Depends(require_admin),
) -> dict:
    try:
        item = runtime_state(request).cutting_dispatch.execute_dispatch(
            dispatch_id, user=user,
            segment_name=(payload.segment_name or "") if payload and "segment_name" in payload.model_fields_set else None,
        )
    except DispatchNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DispatchConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MagicBoxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except CuttingDispatchError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _envelope(request, item)


@router.post("/dispatches/{dispatch_id}/cancel", response_model=ApiEnvelope[CuttingDispatch], response_model_exclude_unset=True)
def cancel_dispatch(dispatch_id: str, request: Request) -> dict:
    try:
        item = runtime_state(request).cutting_dispatch.cancel_dispatch(dispatch_id)
    except DispatchNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DispatchConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MagicBoxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return _envelope(request, item)

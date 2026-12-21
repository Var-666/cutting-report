from __future__ import annotations

import importlib.util
import logging
from datetime import date
from time import perf_counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr, field_validator

from app.api.route_policy import endpoint_policy, scoped_route
from app.api.validation import Validation
from app.core.report_deadline import ReportOperationTimeout
from app.core.sql_capacity import SqlCapacityError
from app.api.workloads import query_requests, request_workloads
from app.api.devices import device_state
from app.api.runtime import application_state, request_settings, runtime_state
from app.api.auth import require_admin
from app.api.configuration_management import available_configuration, probe_source, receipt, saved_registry, saved_settings, writer
from app.services.database_configuration import (
    DatabaseConfigurationRequest, WeldingConnectionRequest,
    database_configuration_data,
)
from app.config import Settings
from app.modules.cutting.repository import QUERY_DIR
from app.database.sqlserver import SqlServerClient, SqlServerConfigurationError
from app.models.domain import ReportFilter, to_primitive
from app.models.contracts import ApiEnvelope, Items
from app.models.configuration_contracts import ReportCacheConfiguration
from app.modules.reports.cache_policy import REPORT_CACHE_FIELDS
from app.models.database_sources import DatabaseSourceConfig, DatabaseSourceRequest, DatabaseSourceView, SourceEnabledRequest, SourceDeleted
from app.database.source_registry import SourceNotFound, SourceConflict
from app.services.database_configuration import test_source_connection, SourceConnectionError
from app.models.configuration_contracts import DatabaseConfiguration, ConfigurationSaved, DatabaseStatus, ConnectionTestResult, DatabasePreview
from app.models.resource_contracts import ResourceReport
from app.core.request_cancellation import SqlRequestCancelled, cancellable_cursor


logger = logging.getLogger(__name__)
router = APIRouter(
    route_class=scoped_route('none', validation=Validation.PARAMETERS),
    prefix="/api/v1/database",
    tags=["database"],
    dependencies=[Depends(require_admin)],
)


@router.get('/report-cache', response_model=ApiEnvelope[ReportCacheConfiguration])
@endpoint_policy(validation=Validation.CONFIGURATION)
def get_report_cache_configuration(request: Request):
    cfg = saved_settings(request)
    data = {field: getattr(cfg, name) for field, name in REPORT_CACHE_FIELDS.items()}
    data['refresh_seconds'] = max(30, data['refresh_seconds'])
    return {'success': True, 'data': data, 'request_id': request.state.request_id}


@router.put('/report-cache', response_model=ApiEnvelope[ConfigurationSaved])
@endpoint_policy(validation=Validation.CONFIGURATION)
def save_report_cache_configuration(payload: ReportCacheConfiguration, request: Request, admin: dict = Depends(require_admin)):
    try:
        with available_configuration():
            writer(request).save_report_cache(payload, updated_by=admin['user_id'])
    except ValueError:
        raise HTTPException(422, '统计缓存配置无效') from None
    return {'success': True, 'data': receipt(), 'request_id': request.state.request_id}


@router.get('/resources', response_model=ApiEnvelope[ResourceReport])
@endpoint_policy(validation=Validation.SAFE_DETAIL)
def resource_status(request: Request) -> dict:
    context = runtime_state(request)
    worker = application_state(request).worker_status_reader.status()
    return {'success': True, 'data': {
        'web': context.database_sources.capacity.status(context.database_sources.configs()),
        'http': [pool.status() for pool in request_workloads(request).values()],
        'worker': worker.get('sql_resources'), 'worker_state': worker.get('state', 'unknown'),
        'roles': {**{role:status.get('sql_resources') for role,status in worker.get('roles',{}).items()},
                  **{item['lease_name']:item.get('sql_resources') for item in worker.get('consumer_instances',[])} }},
        'request_id': request.state.request_id}


class ConnectionTestRequest(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=1433, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=256)
    driver: str = Field(default="ODBC Driver 18 for SQL Server", max_length=128)
    encrypt: bool = True
    trust_server_certificate: bool = True

    @field_validator("host", "database", "username", "driver")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("不能为空")
        return cleaned


class DatabasePreviewRequest(BaseModel):
    dataset: Literal["summary", "workshop", "equipment"]
    report_date: date
    project_code: str | None = Field(default=None, max_length=64)
    ship_no: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=50, ge=1, le=100)

    @field_validator("project_code", "ship_no")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


def _query_mapping_status() -> list[dict]:
    labels = {
        "leadership_report.sql": "领导报表日/月汇总",
        "leadership_projects.sql": "领导报表工程分布",
        "summary_base.sql": "领导汇总基础数据",
        "workshop.sql": "车间生产明细",
        "equipment.sql": "设备生产/能耗数据",
    }
    items = []
    for filename, label in labels.items():
        path = QUERY_DIR / filename
        content = path.read_text(encoding="utf-8") if path.is_file() else ""
        items.append(
            {
                "dataset": filename.removesuffix(".sql"),
                "label": label,
                "filename": filename,
                "ready": bool(content) and "TODO:" not in content,
            }
        )
    return items


def _database_source_status(configuration: Settings) -> list[dict]:
    from app.database.source_registry import DatabaseSourceRegistry
    registry = DatabaseSourceRegistry.from_json(configuration.database_sources_json)
    return [{"source": view.id, "label": view.name, "enabled": view.enabled, "configured": view.configured,
             "host": view.host or None, "port": view.port, "database": view.database or None,
             "driver": view.driver if view.engine == "sqlserver" else "MySQL Connector/Python", "uses_primary_fallback": False}
            for view in registry.list()]


@router.get("/configuration", response_model=None, responses={200: {"model": ApiEnvelope[DatabaseConfiguration]}})
def get_database_configuration(request: Request) -> dict:
    try:
        data = database_configuration_data(saved_settings(request), request.headers.get("X-Production-Line"))
    except ValueError:
        raise HTTPException(status_code=422, detail="产线上下文或数据库配置无效") from None
    return {
        "success": True,
        "data": data,
        "request_id": request.state.request_id,
    }


@router.put("/configuration", response_model=None, responses={200: {"model": ApiEnvelope[ConfigurationSaved]}})
def save_database_configuration(
    payload: DatabaseConfigurationRequest, request: Request, admin: dict = Depends(require_admin)
) -> dict:
    return _save_configuration(payload, request, admin)


@router.put('/welding/configuration', response_model=None, responses={200: {'model': ApiEnvelope[ConfigurationSaved]}})
def save_welding_configuration(payload: WeldingConnectionRequest, request: Request, admin: dict = Depends(require_admin)) -> dict:
    return _save_configuration(payload, request, admin)


def _save_configuration(payload, request: Request, admin: dict) -> dict:
    try:
        with available_configuration():
            writer(request).save_configuration(payload, line_id=request.headers.get("X-Production-Line"),
                                               updated_by=admin['user_id'])
    except ValueError:
        raise HTTPException(422, '数据库配置无效，请核对启用的数据源、连接参数及密码。') from None
    return {'success': True, 'data': receipt(), 'request_id': request.state.request_id}


@query_requests.route(router.post('/welding/test-connection', response_model=None, responses={200: {'model': ApiEnvelope[ConnectionTestResult]}}))
def test_welding_connection(payload: WeldingConnectionRequest, request: Request) -> dict:
    context = runtime_state(request)
    line_id = request.headers.get("X-Production-Line")
    try:
        if line_id is None:
            raise ValueError("产线未登记")
        settings = saved_settings(request)
        from app.runtime.database import configured_line_catalog
        from app.database.source_registry import DatabaseSourceRegistry
        line = configured_line_catalog(settings).get(line_id)
        registry = DatabaseSourceRegistry.from_json(settings.database_sources_json)
        if line.type != "welding":
            raise ValueError("请选择焊接产线")
        old = registry.get(line.source_key)
        candidate = DatabaseSourceRequest.model_validate({**old.model_dump(exclude={"password"}),
            **payload.model_dump(exclude={"enabled", "timezone"}), "enabled": True})
        config = probe_source(registry, candidate)
        result = test_source_connection(config, capacity=context.database_sources.capacity)
    except ValueError:
        raise HTTPException(status_code=422, detail="焊接连接参数或产线上下文无效") from None
    except SourceConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"success": True, "data": result, "request_id": request.state.request_id}


@router.get("/status", response_model=None, responses={200: {"model": ApiEnvelope[DatabaseStatus]}})
@endpoint_policy(validation=Validation.SAFE_DETAIL)
def database_status(request: Request) -> dict:
    settings = request_settings(request)
    mappings = _query_mapping_status()
    mode = settings.effective_data_source_mode
    return {
        "success": True,
        "data": {
            "mode": mode,
            "demo_mode": mode == "demo",
            "pyodbc_installed": importlib.util.find_spec("pyodbc") is not None,
            "connection_configured": all(item["configured"] for item in _database_source_status(settings) if item["enabled"]),
            "configured_host": None,
            "configured_database": None,
            "driver": "按数据源配置",
            "data_sources": _database_source_status(settings),
            "query_mappings": mappings,
            "all_queries_ready": all(item["ready"] for item in mappings),
        },
        "request_id": request.state.request_id,
    }


@query_requests.route(router.post("/test-connection", response_model=None, responses={200: {"model": ApiEnvelope[ConnectionTestResult]}}))
@endpoint_policy(validation=Validation.CONFIGURATION)
def test_connection(payload: ConnectionTestRequest, request: Request) -> dict:
    temporary_config = DatabaseSourceConfig(id="connection-test", name="连接测试", engine="sqlserver",
        **payload.model_dump())
    started = perf_counter()
    try:
        client = SqlServerClient(temporary_config, capacity=runtime_state(request).database_sources.capacity, probe=True)
        with client.connect() as connection, cancellable_cursor(connection) as cursor:
            cursor.execute("SELECT 1 AS connection_ok")
            row = cursor.fetchone()
        if row is None or int(row[0]) != 1:
            raise RuntimeError("数据库未返回预期结果")
    except (SqlRequestCancelled, SqlCapacityError, ReportOperationTimeout):
        raise
    except SqlServerConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("SQL Server connection test failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="连接失败，请检查服务器地址、端口、数据库、账号、证书和网络配置。",
        ) from exc
    return {
        "success": True,
        "data": {
            "connected": True,
            "database": payload.database,
            "elapsed_ms": round((perf_counter() - started) * 1000, 2),
            "saved": False,
            "message": "连接测试成功。本次凭据未保存。",
        },
        "request_id": request.state.request_id,
    }


@query_requests.route(router.post("/preview", dependencies=[Depends(device_state)], response_model=None, responses={200: {"model": ApiEnvelope[DatabasePreview]}}))
@endpoint_policy(sql_scope='line', validation=Validation.SAFE_DETAIL)
def preview_dataset(payload: DatabasePreviewRequest, request: Request) -> dict:
    filters = ReportFilter(
        report_date=payload.report_date,
        project_code=payload.project_code,
        ship_no=payload.ship_no,
    )
    try:
        query_service = device_state(request).query_service
        if payload.dataset == "summary":
            records = query_service.fetch_summary_data(filters).summary_records
        elif payload.dataset == "workshop":
            records = query_service.fetch_workshop_data(filters).workshop_records
        else:
            records = query_service.fetch_equipment_data(filters).records
    except (SqlRequestCancelled, SqlCapacityError, ReportOperationTimeout):
        raise
    except SqlServerConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("database preview failed")
        raise HTTPException(status_code=500, detail="数据预览查询失败。") from exc

    return {
        "success": True,
        "data": {
            "dataset": payload.dataset,
            "mode": device_state(request).settings.effective_data_source_mode,
            "items": to_primitive(records[: payload.limit]),
            "returned": min(len(records), payload.limit),
            "total": len(records),
            "truncated": len(records) > payload.limit,
        },
        "request_id": request.state.request_id,
    }


def _source_result(request: Request, action) -> dict:
    try:
        data = action()
    except SourceNotFound:
        raise HTTPException(status_code=404, detail='数据源不存在') from None
    except SourceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except SourceConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except (SqlRequestCancelled, SqlCapacityError, ReportOperationTimeout):
        raise
    except ValueError:
        raise HTTPException(status_code=422, detail='数据源配置无效，请核对 ID、连接参数及密码') from None
    except (OSError, RuntimeError):
        raise HTTPException(status_code=503, detail='数据源配置暂不可用，已保留原运行配置') from None
    return {'success': True, 'data': data, 'request_id': request.state.request_id}


@router.get('/sources', response_model=ApiEnvelope[Items[DatabaseSourceView]])
def list_database_sources(request: Request):
    return _source_result(request, lambda: {'items': saved_registry(request).list()})


@router.get('/sources/{source_id}', response_model=ApiEnvelope[DatabaseSourceView])
def get_database_source(source_id: str, request: Request):
    return _source_result(request, lambda: saved_registry(request).view(source_id))


@router.post('/sources', response_model=ApiEnvelope[DatabaseSourceView], status_code=201)
def create_database_source(payload: DatabaseSourceRequest, request: Request, admin: dict = Depends(require_admin)):
    def save():
        with available_configuration():
            record = writer(request).save_source(payload, create=True, updated_by=admin['user_id'])
        return saved_registry(request, record).view(payload.id)
    return _source_result(request, save)


@router.put('/sources/{source_id}', response_model=ApiEnvelope[DatabaseSourceView])
def update_database_source(source_id: str, payload: DatabaseSourceRequest, request: Request, admin: dict = Depends(require_admin)):
    def save():
        if source_id != payload.id:
            raise ValueError('数据源 ID 不允许修改')
        with available_configuration():
            record = writer(request).save_source(payload, updated_by=admin['user_id'])
        return saved_registry(request, record).view(source_id)
    return _source_result(request, save)


@router.patch('/sources/{source_id}/enabled', response_model=ApiEnvelope[DatabaseSourceView])
def enable_database_source(source_id: str, payload: SourceEnabledRequest, request: Request, admin: dict = Depends(require_admin)):
    def save():
        with available_configuration():
            record = writer(request).set_source_enabled(source_id, payload.enabled, updated_by=admin['user_id'])
        return saved_registry(request, record).view(source_id)
    return _source_result(request, save)


@router.delete('/sources/{source_id}', response_model=ApiEnvelope[SourceDeleted])
def delete_database_source(source_id: str, request: Request, admin: dict = Depends(require_admin)):
    def remove():
        with available_configuration():
            writer(request).delete_source(source_id, updated_by=admin['user_id'])
        return {'deleted': True}
    return _source_result(request, remove)


@query_requests.route(router.post('/sources/test-connection', response_model=ApiEnvelope[ConnectionTestResult]))
def test_database_source(payload: DatabaseSourceRequest, request: Request):
    return _source_result(request, lambda: test_source_connection(
        probe_source(saved_registry(request), payload),
        capacity=runtime_state(request).database_sources.capacity))

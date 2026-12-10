from __future__ import annotations

from app.runtime.web import run_request_sync as run_in_threadpool
from starlette.routing import Route

import logging
from time import monotonic
from functools import partial

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from app.services.frontend_static import FrontendAssets
from app.runtime.production_lines import supports_path

from app.api.auth import SESSION_COOKIE
from app.runtime.configuration_operations import process_deployment
from app.deployment_configuration import DeploymentConfiguration
from app.api.runtime import application_state, request_settings, runtime_state
from app.api.routes import register_routes
from app.runtime.web import ConfigurationOperationMiddleware, ensure_request_id, protect_sync_endpoints, web_lifespan
from app.core.operations_logging import event, operation_context
from app.core.sql_capacity import SqlCapacityError, sql_identity
from app.core.report_deadline import ReportOperationTimeout
from app.services.worker_status import background_ready, public_status
from app.core.request_cancellation import (
    SqlRequestCancelled, bind_request_id, cancellation_session_scope,
    reset_request_id, sql_request_cancellations,
)
import anyio.to_thread
from anyio import CapacityLimiter

_health_threads = CapacityLimiter(2)


logger = logging.getLogger(__name__)


def _redact_sso_callback(record: logging.LogRecord) -> bool:
    # Uvicorn includes query strings in access logs; authorization codes are credentials.
    if isinstance(record.args, tuple) and len(record.args) == 5:
        path = str(record.args[2]).partition('?')[0]
        if path.endswith('/api/v1/auth/sso/callback'):
            record.args = (*record.args[:2], path, *record.args[3:])
    return True


logging.getLogger('uvicorn.access').addFilter(_redact_sso_callback)


async def safe_connection_validation(request: Request, exc: RequestValidationError):
    if request.url.path.startswith('/api/v1/auth/'):
        errors = [{key: error[key] for key in ('loc', 'msg', 'type')} for error in exc.errors()]
        return JSONResponse(status_code=422, content={'detail': errors})
    if request.url.path == '/api/v1/magic-box/callbacks/task-finished':
        event(logger, logging.WARNING, '魔盒完成通知参数校验失败', error_code='CALLBACK_VALIDATION')
    if request.url.path.startswith('/api/v1/operations'):
        return JSONResponse(status_code=422, content={'success': False, 'error': {'code': 'VALIDATION_ERROR', 'message': '运维请求参数无效'}})
    if request.url.path.startswith('/api/v1/configuration/llm'):
        return JSONResponse(status_code=422, content={'success': False, 'error': {'code': 'VALIDATION_ERROR', 'message': '模型配置无效，请检查接口地址、模型 ID 和密钥'}})
    if request.url.path.startswith(('/api/v1/configuration/', '/api/v1/production-lines', '/api/v1/automation/configuration',
                                    '/api/v1/database/test-connection', '/api/v1/database/report-cache')):
        return JSONResponse(status_code=422, content={'success': False, 'error': {'code': 'VALIDATION_ERROR', 'message': '配置输入无效，请检查提交字段'}})
    if request.url.path.startswith('/api/v1/database-monitors'):
        return JSONResponse(status_code=422, content={'success': False, 'error': {'code': 'VALIDATION_ERROR', 'message': '请填写名称、有效的服务器 IP 地址和 1～65535 的整数端口'}})
    if request.url.path.startswith(('/api/v1/welding', '/api/v1/profile-cutting', '/api/v1/database/welding/', '/api/v1/database/sources')) or request.url.path == '/api/v1/database/configuration':
        return JSONResponse(status_code=422, content={'success': False, 'error': {'code': 'VALIDATION_ERROR', 'message': '请求参数无效，请检查日期、筛选或连接配置'}})
    return await request_validation_exception_handler(request, exc)

def _matched_route(request: Request) -> Route | None:
    route = request.scope.get('route')
    return route if isinstance(route, Route) else None


async def request_id_middleware(request: Request, call_next):
    # A client scope can restrict capabilities, but never grants access or replaces role checks.
    if request.url.path == '/api/v1/operations/browser' and request.method == 'POST':
        length = request.headers.get('content-length', '')
        if request.headers.get('transfer-encoding') or not length.isascii() or not length.isdigit() or len(length) > 3 or int(length) > 512:
            return JSONResponse(status_code=413, content={'detail': '前端错误摘要超过大小限制'})
    request_id = ensure_request_id(request)
    request.state.operation_timeout_logged = False
    execution_id = sql_request_cancellations.activate(
        request_id, cancellation_session_scope(request.cookies.get(SESSION_COOKIE)),
    )
    request.state.execution_id = execution_id
    token = bind_request_id(execution_id)
    started = monotonic()
    sql_line = source_key = None
    try:
        line_id = None if request.url.path.startswith('/api/v1/operations') else request.headers.get('X-Production-Line')
        if line_id:
            context = await run_in_threadpool(runtime_state, request)
            if not supports_path(context, line_id, request.url.path, request.method):
                return JSONResponse(status_code=403, content={'success': False, 'error': {'code': 'LINE_CAPABILITY_DENIED', 'message': '当前产线不支持此功能'}})
        selected = line_id or request.query_params.get('device_id')
        if selected and request.url.path.startswith(('/api/v1/workshop', '/api/v1/leadership-report',
                '/api/v1/equipment-report', '/api/v1/energy-report', '/api/v1/analysis', '/api/v1/welding', '/api/v1/profile-cutting',
                '/api/v1/options', '/api/v1/projects', '/api/v1/ships', '/api/v1/reports',
                '/api/v1/database/preview')):
            context = await run_in_threadpool(runtime_state, request)
            line = context.lines.get(selected)
            if line is not None:
                sql_line, source_key = line.config.id, line.config.source_key
        elif request.url.path.startswith(('/api/v1/cutting', '/api/v1/pdm-statistics')):
            settings = await run_in_threadpool(request_settings, request)
            source_key = (settings.dispatch_source_key if request.url.path.endswith(('/machines', '/status'))
                          else settings.file_source_key)
        with sql_identity(sql_line, source_key), operation_context(request_id=request_id, line_id=sql_line, source_id=source_key):
            response = await call_next(request)
            route = _matched_route(request)
            if (route is not None and route.name and request.url.path.startswith('/api/v1/')
                    and not request.url.path.startswith('/api/v1/operations') and request.url.path != '/api/v1/health'
                    and not request.state.operation_timeout_logged
                    and 'X-SQL-Resource-Error' not in response.headers):
                status = response.status_code
                transient = status in (503, 504)
                operations = application_state(request).operations
                repeated = operations.repeated_http_failure(route.name, sql_line, source_key, status)
                if status >= 500:
                    code = {503: 'HTTP_UNAVAILABLE', 504: 'HTTP_TIMEOUT'}.get(status, 'HTTP_SERVER_ERROR')
                    feature = route.path.removeprefix('/api/v1/').partition('/')[0]
                    event(logger, logging.WARNING if transient else logging.ERROR, 'HTTP 接口返回服务端错误',
                          error_code=code, resource_id=route.name, stage=feature, incident=repeated or not transient,
                          duration_ms=(monotonic() - started) * 1000)
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception:
        with operation_context(request_id=request_id, line_id=sql_line, source_id=source_key):
            route = _matched_route(request)
            feature = route.path.removeprefix('/api/v1/').partition('/')[0] if route is not None else ''
            event(logger, logging.ERROR, 'HTTP 请求发生未处理异常', error_code='INTERNAL_ERROR',
                  incident=True, exc_info=True, resource_id=route.name if route is not None else None, stage=feature,
                  duration_ms=(monotonic() - started) * 1000)
        raise
    finally:
        reset_request_id(token)
        sql_request_cancellations.finish(execution_id)


async def sql_capacity_error_handler(request: Request, exc: SqlCapacityError):
    return JSONResponse(status_code=503, headers={'Retry-After': '1', 'X-SQL-Resource-Error': exc.reason},
        content={'success': False, 'error': {'code': 'SQL_' + exc.reason.upper(), 'message': str(exc)},
                 'request_id': getattr(request.state, 'request_id', 'unknown')})


async def sql_request_cancelled_handler(request: Request, exc: SqlRequestCancelled):
    return JSONResponse(
        status_code=499,
        content={
            "success": False,
            "error": {"code": "REQUEST_CANCELLED", "message": str(exc)},
            "request_id": getattr(request.state, "request_id", "unknown"),
        },
    )


async def operation_timeout_handler(request: Request, exc: ReportOperationTimeout):
    request.state.operation_timeout_logged = True
    route = _matched_route(request)
    event(logger, logging.WARNING, '请求执行超过期限', error_code='OPERATION_TIMEOUT', incident=True,
          resource_id=route.name if route is not None else None)
    return JSONResponse(status_code=504,
        content={'success': False, 'error': {'code': 'OPERATION_TIMEOUT', 'message': str(exc)},
                 'request_id': getattr(request.state, 'request_id', 'unknown')})


async def unexpected_error_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, 'request_id', 'unknown')
    return JSONResponse(
        status_code=500,
        headers={'X-Request-ID': request_id},
        content={
            "success": False,
            "error": {"code": "INTERNAL_ERROR", "message": "系统处理失败，请联系管理员。"},
            "request_id": request_id,
        },
    )


async def health(request: Request) -> dict | JSONResponse:
    settings = await anyio.to_thread.run_sync(request_settings, request, limiter=_health_threads)
    mode = settings.effective_data_source_mode
    reader = application_state(request).worker_status_reader
    worker_status = await run_in_threadpool(reader.status, limiter=_health_threads)
    ready = background_ready(worker_status)
    web_ready = worker_status.get("database_available") is not False
    result = {
        "success": web_ready,
        "data": {
            "status": "ok" if web_ready else "degraded",
            "background_ready": ready,
            "background_status": worker_status.get("background_state", worker_status.get("state", "running" if ready else "degraded")),
            "workers": public_status(worker_status),
            "version": settings.app_version,
            "demo_mode": mode == "demo",
            "data_source_mode": mode,
            "data_source_name": (
                "SQL Server" if mode == "sqlserver" else "演示数据"
            ),
        },
        "request_id": request.state.request_id,
    }
    return result if web_ready else JSONResponse(status_code=503, content=result)


def frontend_favicon(request: Request):
    favicon_path = request_settings(request).frontend_dist_dir / "favicon.svg"
    if favicon_path.is_file():
        return FileResponse(favicon_path, media_type="image/svg+xml")
    return HTMLResponse(status_code=404)


def frontend_index(request: Request):
    index_path = request_settings(request).frontend_dist_dir / "index.html"
    if index_path.is_file():
        return FileResponse(index_path, headers={'Cache-Control': 'no-store'})
    return HTMLResponse(
        """
        <!doctype html><html lang="zh-CN"><meta charset="utf-8">
        <title>切割生产智能产报系统</title>
        <body style="font-family:sans-serif;padding:40px">
        <h1>后端服务已启动</h1>
        <p>Vue 前端尚未构建，请进入 frontend 执行 npm install 与 npm run build。</p>
        <p><a href="/api/docs">打开 API 文档</a></p>
        </body></html>
        """
    )


def frontend_spa(frontend_path: str, request: Request):
    if frontend_path.startswith(("api/", "reports/", "assets/")):
        raise HTTPException(status_code=404, detail="Not Found")
    index_path = request_settings(request).frontend_dist_dir / "index.html"
    if index_path.is_file():
        return FileResponse(index_path, headers={'Cache-Control': 'no-store'})
    raise HTTPException(status_code=404, detail="Vue 前端尚未构建")


def create_app(settings: DeploymentConfiguration, *, initialize_pdm_catalog: bool = False) -> FastAPI:
    app = FastAPI(
        title="切割生产智能产报系统 API",
        version=settings.app_version,
        lifespan=partial(web_lifespan, settings=settings, initialize_pdm_catalog=initialize_pdm_catalog),
        docs_url="/api/docs" if settings.app_env != "production" else None,
        redoc_url=None,
    )
    app.exception_handler(RequestValidationError)(safe_connection_validation)
    app.exception_handler(SqlCapacityError)(sql_capacity_error_handler)
    app.exception_handler(SqlRequestCancelled)(sql_request_cancelled_handler)
    app.exception_handler(ReportOperationTimeout)(operation_timeout_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)
    app.middleware("http")(request_id_middleware)

    app.add_middleware(ConfigurationOperationMiddleware)
    # Starlette applies the last registered middleware first; only genuine preflights short-circuit.
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-Request-ID", "X-Production-Line"],
        )
    register_routes(app)

    app.add_api_route("/api/v1/health", health, response_model=dict)
    assets_dir = settings.project_root / "frontend" / "dist" / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", FrontendAssets(directory=assets_dir), name="frontend-assets")
    app.add_api_route("/favicon.svg", frontend_favicon, include_in_schema=False)
    app.add_api_route("/", frontend_index, include_in_schema=False)
    app.add_api_route("/{frontend_path:path}", frontend_spa, include_in_schema=False)
    protect_sync_endpoints(app)
    return app


def app() -> FastAPI:
    """Uvicorn factory for the Web process."""
    return create_app(process_deployment(), initialize_pdm_catalog=True)

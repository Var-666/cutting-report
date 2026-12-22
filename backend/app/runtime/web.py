"""Resources owned by the Web process."""
from collections.abc import AsyncIterator, Callable
from functools import partial, wraps
import logging
from typing import TYPE_CHECKING
from uuid import uuid4
from inspect import iscoroutinefunction, isgeneratorfunction, isasyncgenfunction
from contextlib import asynccontextmanager

from anyio import Event, create_task_group, move_on_after, to_thread
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute, iter_route_contexts
from psycopg import Error as PostgresError
from pydantic import ValidationError
from starlette.types import ASGIApp, Receive, Scope, Send

from app.runtime.configuration_runtime import ConfigurationRuntime, bound_lease
from app.api.workloads import build_workloads
from app.core.operations_logging import configured_logging, event, operation_context
from app.core.process_lock import FileLock
from app.database.pdm_catalog import CatalogSnapshotConflict, PostgresPdmCatalogRepository
from app.database.sqlserver import LegacySqlServerQueryError, SqlServerClient, SqlServerConfigurationError, sqlserver_driver_errors
from app.deployment_configuration import DeploymentConfiguration
from app.modules.pdm.catalog import PdmCatalogValidationError, import_initial_catalog
from app.modules.pdm.repository import SqlServerPdmRepository
from app.services.worker_status import background_ready

if TYPE_CHECKING:
    from app.runtime.application import ApplicationRuntime


def _retained(function: Callable) -> Callable:
    @wraps(function)
    def run(*args, **kwargs):
        parent = bound_lease()
        if parent is None:
            return function(*args, **kwargs)
        lease = parent.runtime.reserve(parent)
        try:
            with parent.runtime.bind(lease):
                return function(*args, **kwargs)
        finally:
            lease.release()
    return run


async def run_request_sync(function: Callable, *args, limiter=None, **kwargs):
    return await to_thread.run_sync(partial(_retained(function), *args, **kwargs), limiter=limiter)


def protect_sync_endpoints(app: FastAPI) -> None:
    # Wrap only endpoints. Dependency identity is also the key used for authorized overrides.
    def protect(dependency):
        call = dependency.call
        if (call and not getattr(call, '_configuration_retained', False)
                and not any(check(call) for check in (iscoroutinefunction, isgeneratorfunction, isasyncgenfunction))):
            wrapper = _retained(call)
            setattr(wrapper, '_configuration_retained', True)
            dependency.call = wrapper
    for context in iter_route_contexts(app.routes):
        if isinstance(context.original_route, APIRoute):
            protect(context.dependant)



def ensure_request_id(request: Request) -> str:
    # Import at the HTTP boundary; the cancellation router also imports auth's thread helper.
    from app.api.requests import REQUEST_ID_PATTERN
    existing = getattr(request.state, 'request_id', None)
    if isinstance(existing, str) and REQUEST_ID_PATTERN.fullmatch(existing):
        return existing
    supplied = request.headers.get('X-Request-ID', '')
    request_id = supplied if REQUEST_ID_PATTERN.fullmatch(supplied) else f'req_{uuid4().hex[:12]}'
    request.state.request_id = request_id
    return request_id


class ConfigurationOperationMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        request_id = ensure_request_id(Request(scope))
        try:
            observer = scope['app'].state.runtime.configuration_runtime
            if scope['path'].removeprefix(scope.get('root_path', '')) != '/api/v1/health':
                await to_thread.run_sync(observer.poll)
            lease = observer.reserve()
        except Exception:
            # No route or trusted line/source has been resolved. Do not invent one from headers.
            with operation_context(request_id=request_id):
                event(logging.getLogger('app.main'), logging.ERROR, 'HTTP 配置租约未能建立',
                      error_code='INTERNAL_ERROR', incident=True, exc_info=True)
            raise
        try:
            scope.setdefault('state', {})['configuration_lease'] = lease
            with observer.bind(lease):
                await self.app(scope, receive, send)
        finally:
            lease.release()


IDLE_CONFIGURATION_INTERVAL_SECONDS = 5.0


async def _observe_idle_configuration(observer: ConfigurationRuntime, stop: Event) -> None:
    while not stop.is_set():
        with move_on_after(IDLE_CONFIGURATION_INTERVAL_SECONDS):
            await stop.wait()
        if not stop.is_set():
            # Same revision gate and caller-owned pool as requests; do not abandon an active checkout.
            await to_thread.run_sync(observer.poll, abandon_on_cancel=False)


def _import_initial_pdm_catalog(runtime: "ApplicationRuntime") -> None:
    with runtime.configuration_runtime.acquire() as publication:
        services = publication.services
        published = PostgresPdmCatalogRepository(services.settings, runtime.database)
        if not services.settings.file_database_enabled or published.has_snapshot():
            return
        log = logging.getLogger('app.pdm_catalog')
        event(log, logging.INFO, 'PDM 清单首次导入开始', error_code='PDM_CATALOG_IMPORT_STARTED')
        try:
            client = services.database_sources.client(services.settings.file_source_key)
            if not isinstance(client, SqlServerClient):
                raise SqlServerConfigurationError("首次导入需要 SQL Server 数据源")
            source = SqlServerPdmRepository(services.settings, client=client)
            try:
                import_initial_catalog(published, source, configuration_revision=publication.revision)
            except CatalogSnapshotConflict:
                if not published.has_snapshot():
                    raise
        except (CatalogSnapshotConflict, PdmCatalogValidationError, ValidationError, PostgresError,
                SqlServerConfigurationError, LegacySqlServerQueryError, *sqlserver_driver_errors()) as error:
            event(log, logging.ERROR, 'PDM 清单首次导入失败，文件派发等待本地清单',
                  error_code='PDM_CATALOG_IMPORT_FAILED', error_type=type(error).__name__,
                  exc_info=isinstance(error, PostgresError))
            return
        event(log, logging.INFO, 'PostgreSQL PDM 清单已启用', error_code='PDM_CATALOG_IMPORT_COMPLETED')


async def _import_pdm_when_ready(runtime: "ApplicationRuntime", stop: Event) -> None:
    if not runtime.database_runtime.current_context.settings.file_database_enabled:
        return
    while not stop.is_set():
        status = await to_thread.run_sync(runtime.worker_status_reader.status)
        if background_ready(status):
            if not stop.is_set():
                await to_thread.run_sync(_import_initial_pdm_catalog, runtime)
            return
        with move_on_after(1):
            await stop.wait()


async def _web_heartbeat(runtime: "ApplicationRuntime", stop: Event) -> None:
    owner = None
    log = logging.getLogger(__name__)
    try:
        while not stop.is_set():
            try:
                if not owner:
                    owner = await to_thread.run_sync(partial(runtime.coordination.acquire, 'web', ttl=30))
                if owner:
                    status = {'configuration': runtime.configuration_runtime.heartbeat()}
                    if not await to_thread.run_sync(partial(runtime.coordination.renew, 'web', owner, ttl=30, status=status)):
                        owner = None
            except (PostgresError, OSError):
                event(log, logging.WARNING, 'Web 心跳更新失败', error_code='WEB_HEARTBEAT_FAILED', exc_info=True)
            with move_on_after(5):
                await stop.wait()
    finally:
        if owner:
            try:
                await to_thread.run_sync(runtime.coordination.release, 'web', owner)
            except (PostgresError, OSError):
                event(log, logging.WARNING, 'Web 租约释放失败', error_code='WEB_RELEASE_FAILED', exc_info=True)


@asynccontextmanager
async def web_lifespan(app: FastAPI, *, settings: DeploymentConfiguration,
                       initialize_pdm_catalog: bool = False) -> AsyncIterator[None]:
    from app.runtime.application import build_runtime

    lock = FileLock(settings.project_root / 'data' / '.web-process.lock')
    if not lock.acquire(blocking=False):
        raise RuntimeError("已有 Web 进程运行；请保持单 Web，后台角色独立启动")
    runtime = None
    try:
        runtime = build_runtime(settings, role='web')
        try:
            publication, _ = runtime.configuration_runtime.inspect()
            cfg = publication.services.settings
            with configured_logging(cfg.logs_dir, 'web', 'web', cfg.operations_log_retention_days):
                app.state.runtime = runtime
                app.state.workloads = build_workloads(cfg, publication.services.database_sources.capacity)
                stop = Event()
                async with create_task_group() as tasks:
                    tasks.start_soon(_web_heartbeat, runtime, stop)
                    tasks.start_soon(_observe_idle_configuration, runtime.configuration_runtime, stop)
                    if initialize_pdm_catalog:
                        tasks.start_soon(_import_pdm_when_ready, runtime, stop)
                    try:
                        yield
                    finally:
                        stop.set()
        finally:
            runtime.close(on_closed=lock.release)
    finally:
        if runtime is None:
            lock.release()

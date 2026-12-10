"""Resources owned by the Web process."""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.workloads import build_workloads
from app.config import Settings
from app.core.operations_logging import configured_logging
from app.core.process_lock import FileLock


@asynccontextmanager
async def web_lifespan(app: FastAPI, *, settings: Settings, initialize_pdm_catalog: bool = False) -> AsyncIterator[None]:
    from app.runtime.application import build_runtime

    # Dispatch recovery is safe only after the previous Web process has exited.
    lock = FileLock(settings.data_dir / ".web-process.lock")
    if not lock.acquire(blocking=False):
        raise RuntimeError("已有 Web 进程运行；请保持单 Web，后台角色独立启动")
    try:
        with configured_logging(settings.logs_dir, 'web', 'web', settings.operations_log_retention_days) as logs:
            runtime = build_runtime(settings, role="web", initialize_pdm_catalog=initialize_pdm_catalog)
            try:
                app.state.runtime = runtime
                capacity = runtime.database_runtime.current_context.database_sources.capacity
                app.state.workloads = build_workloads(settings, capacity)
                with runtime.operations.collect(logs):
                    yield
            finally:
                try:
                    runtime.database_runtime.close()
                finally:
                    runtime.database.close()
    finally:
        lock.release()

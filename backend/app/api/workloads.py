"""Bound blocking HTTP work without borrowing FastAPI's default thread tokens."""
from functools import partial, wraps
from inspect import signature
from collections import deque
import logging
from threading import BoundedSemaphore, Event, Lock
from time import monotonic
from typing import Any, Callable

import anyio.to_thread
from anyio import CapacityLimiter, create_task_group, fail_after, get_cancelled_exc_class, sleep, sleep_forever
from anyio.lowlevel import checkpoint_if_cancelled
from fastapi import HTTPException, Request

from app.core.request_cancellation import SqlRequestCancelled, current_request_id, sql_request_cancellations
from app.api.runtime import request_settings
from app.config import Settings
from app.core.sql_capacity import SqlCapacity, current_sql_identity, sql_queue_budget
from app.core.report_deadline import operation_deadline, remaining_seconds


logger = logging.getLogger(__name__)


class RequestWorkload:
    def __init__(self, limit: int, label: str, *, max_waiters: int = 0, queue_timeout_seconds: float = 5,
                 sql_capacity: SqlCapacity | None = None) -> None:
        if limit < 1 or max_waiters < 0 or queue_timeout_seconds <= 0:
            raise ValueError('Invalid workload capacity or queue timeout')
        self._slots = BoundedSemaphore(limit)
        self._threads = CapacityLimiter(limit)
        self._queue = deque()
        self._queue_lock = Lock()
        self.max_waiters = max_waiters
        self.queue_timeout_seconds = queue_timeout_seconds
        self.label = label
        self.limit = limit
        self.sql_capacity = sql_capacity
        self._active_keys = {}
        self._executing = 0
        self._timeouts = 0
        self._rejected = 0

    def _busy(self, reason: str) -> HTTPException:
        with self._queue_lock:
            if reason == 'queue_timeout': self._timeouts += 1
            else: self._rejected += 1
        if self.max_waiters:
            logger.warning('workload rejected request_id=%s pool=%s reason=%s', current_request_id.get(), self.label, reason)
        message = {'queue_full': '等待队列已满', 'queue_timeout': '排队等待超时'}.get(reason, '请求繁忙')
        headers = {'Retry-After': '1'}
        if self.max_waiters:
            headers['X-Workload-Error'] = reason
        return HTTPException(status_code=503, detail=f'{self.label}{message}，请稍后重试。', headers=headers)

    def _keys(self):
        identity = current_sql_identity.get()
        capacity = self.sql_capacity
        if capacity is None or not (identity.line_id or identity.source_key):
            return ()
        keys = []
        if identity.line_id: keys.append((f'line:{identity.line_id}', capacity.line_limit))
        if identity.source_key: keys.append((f'source:{identity.source_key}', capacity.source_limit(identity.source_key)))
        return tuple(keys)

    def _take(self, keys):
        if any(self._active_keys.get(key, 0) >= limit for key, limit in keys):
            return False
        if not self._slots.acquire(blocking=False):
            return False
        for key, _ in keys:
            self._active_keys[key] = self._active_keys.get(key, 0) + 1
        self._executing += 1
        return True

    def _release(self, keys):
        with self._queue_lock:
            for key, _ in keys:
                self._active_keys[key] -= 1
                if not self._active_keys[key]: del self._active_keys[key]
            self._executing -= 1
            self._slots.release()

    def status(self):
        with self._queue_lock:
            return dict(resource_type='http', resource=self.label, executing=self._executing,
                execution_capacity=self.limit, waiting=len(self._queue), waiting_capacity=self.max_waiters,
                timeouts=self._timeouts, rejected=self._rejected)

    async def _acquire(self, request: Request | None, keys=()) -> None:
        if not self.max_waiters:
            with self._queue_lock:
                acquired = self._take(keys)
            if acquired: return
            raise self._busy('busy')
        ticket = (object(), keys[0][0] if keys else None)
        with self._queue_lock:
            if not any(item[1] == ticket[1] for item in self._queue) and self._take(keys):
                return
            full = len(self._queue) >= self.max_waiters
            if not full: self._queue.append(ticket)
        if full:
            raise self._busy('queue_full')
        try:
            remaining = remaining_seconds()
            timeout = self.queue_timeout_seconds if remaining is None else min(self.queue_timeout_seconds, max(0, remaining))
            with fail_after(timeout):
                while True:
                    if sql_request_cancellations.is_cancelled(current_request_id.get()) or (
                        request is not None and await request.is_disconnected()
                    ):
                        raise SqlRequestCancelled('请求等待已取消')
                    with self._queue_lock:
                        earlier = list(self._queue)[:self._queue.index(ticket)]
                        if not any(item[1] == ticket[1] for item in earlier) and self._take(keys):
                            self._queue.remove(ticket)
                            return
                    # FIFO polling lets the worker release its native semaphore safely
                    # even when the HTTP task or its event loop has already gone away.
                    await sleep(0.025)
        except TimeoutError:
            raise self._busy('queue_timeout') from None
        finally:
            with self._queue_lock:
                if ticket in self._queue:
                    self._queue.remove(ticket)

    async def run_sync(self, operation: Callable[..., Any], *args: Any, _request: Request | None = None, **kwargs: Any) -> Any:
        with sql_queue_budget(self.queue_timeout_seconds):
            return await self._run_sync(operation, *args, _request=_request, **kwargs)

    async def _run_sync(self, operation: Callable[..., Any], *args: Any, _request: Request | None = None, **kwargs: Any) -> Any:
        request = _request or next((value for value in (*args, *kwargs.values()) if isinstance(value, Request)), None)
        queued_at = monotonic()
        keys = self._keys()
        await self._acquire(request, keys)
        parent = getattr(request.state, 'configuration_lease', None) if request is not None else None
        lease = parent.runtime.reserve(parent) if parent else None
        pending = True
        finished = Event()
        dispatch_lock = Lock()
        wait_ms = round((monotonic() - queued_at) * 1000)
        request_id = getattr(request.state, 'request_id', None) if request is not None else None

        def execute() -> Any:
            nonlocal pending
            with dispatch_lock:
                if not pending:
                    return None
                pending = False
            try:
                if self.max_waiters and sql_request_cancellations.is_cancelled(current_request_id.get()):
                    raise SqlRequestCancelled('焊接查询已取消')
                if self.max_waiters:
                    logger.info('workload started request_id=%s execution_id=%s operation=%s wait_ms=%d', request_id, current_request_id.get(), getattr(operation, '__name__', type(operation).__name__), wait_ms)
                return operation(*args, **kwargs)
            finally:
                # Native asyncio cancellation can abandon the await, not the thread.
                if lease is not None:
                    lease.release()
                self._release(keys)
                finished.set()
                if self.max_waiters:
                    logger.info('workload finished request_id=%s operation=%s elapsed_ms=%d', current_request_id.get(), getattr(operation, '__name__', type(operation).__name__), round((monotonic() - queued_at) * 1000))

        cancelled: type[BaseException] = get_cancelled_exc_class()
        error: Exception | None = None
        try:
            async def watch_disconnect():
                try:
                    if request is None:
                        await sleep_forever()
                        return
                    while True:
                        if await request.is_disconnected():
                            sql_request_cancellations.cancel(current_request_id.get())
                            return
                        await sleep(0.05)
                finally:
                    if not finished.is_set():
                        sql_request_cancellations.cancel(current_request_id.get())
            async with create_task_group() as group:
                group.start_soon(watch_disconnect)
                try:
                    result = await anyio.to_thread.run_sync(execute, limiter=self._threads)
                # Propagate endpoint exceptions outside the AnyIO group to keep their HTTP mapping.
                except Exception as exc:  # noqa: BLE001
                    error = exc
                finally:
                    group.cancel_scope.cancel()
            await checkpoint_if_cancelled()
            if error is not None:
                raise error
            return result
        except cancelled:
            sql_request_cancellations.cancel(current_request_id.get())
            raise
        finally:
            with dispatch_lock:
                if pending:
                    pending = False
                    if lease is not None:
                        lease.release()
                    self._release(keys)

    def wrap(self, endpoint: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(endpoint)
        async def run(*args: Any, **kwargs: Any) -> Any:
            return await self.run_sync(endpoint, *args, **kwargs)
        setattr(run, "__signature__", signature(endpoint, eval_str=True))
        return run


def build_workloads(settings: Settings, sql_capacity: SqlCapacity) -> dict[str, RequestWorkload]:
    workload = partial(RequestWorkload, max_waiters=settings.http_max_waiters,
                       queue_timeout_seconds=settings.sql_queue_timeout_seconds)
    return {
        'query': workload(settings.http_query_max_concurrent, "报表查询", sql_capacity=sql_capacity),
        'snapshot': workload(settings.http_snapshot_max_concurrent, "快照读取"),
        'analysis': workload(settings.http_analysis_max_concurrent, "智能分析"),
        'pdf': workload(settings.http_pdf_max_concurrent, "PDF 导出"),
        'authentication': workload(settings.http_auth_max_concurrent, "身份验证"),
    }


def request_workloads(request: Request) -> dict[str, RequestWorkload]:
    try:
        return request.app.state.workloads
    except AttributeError:
        raise RuntimeError("应用未装配 HTTP 执行池") from None


class WorkloadRoute:
    """A route binding that selects a pool from the running application."""

    def __init__(self, name: str) -> None:
        self.name = name

    async def run_sync(self, operation: Callable[..., Any], *args: Any, _request: Request, **kwargs: Any) -> Any:
        settings = await anyio.to_thread.run_sync(request_settings, _request)
        pool = request_workloads(_request)[self.name]
        with operation_deadline(settings.report_operation_timeout_seconds):
            return await pool.run_sync(operation, *args, _request=_request, **kwargs)

    def route(self, register: Callable[..., Any], *, local_when=None) -> Callable[..., Any]:
        def decorate(endpoint: Callable[..., Any]) -> Callable[..., Any]:
            @wraps(endpoint)
            async def run(*args: Any, **kwargs: Any) -> Any:
                request = next(value for value in (*args, *kwargs.values()) if isinstance(value, Request))
                workload = snapshot_requests if local_when and local_when(request) else self
                return await workload.run_sync(endpoint, *args, _request=request, **kwargs)

            setattr(run, "__signature__", signature(endpoint, eval_str=True))
            register(run)
            return endpoint
        return decorate


query_requests = WorkloadRoute('query')
snapshot_requests = WorkloadRoute('snapshot')
analysis_requests = WorkloadRoute('analysis')
pdf_requests = WorkloadRoute('pdf')
authentication_requests = WorkloadRoute('authentication')

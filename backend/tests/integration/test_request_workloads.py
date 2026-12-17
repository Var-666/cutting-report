from tests.web_fixtures import replace_database_services
from tests.runtime_factories import make_device_runtime, make_pipeline_stub
import asyncio
from contextvars import ContextVar
from threading import Event
from types import SimpleNamespace

import anyio
import httpx
import pytest
from fastapi import HTTPException

from app.api import workloads
from app.api.auth import require_admin, require_user
from tests.line_fixtures import as_line_services
from app.device_config import ProductionLineCatalog
from tests.web_fixtures import app
from app.core.request_cancellation import SqlRequestCancelled


pytestmark = pytest.mark.usefixtures("shared_web")


def test_busy_analysis_pdf_and_queries_leave_default_threads_and_fast_routes_free(tmp_path, state_database, monkeypatch):
    release = Event()
    entered = {name: Event() for name in ("analysis", "pdf", "query")}
    for pool in (app.state.workloads[name] for name in ('analysis', 'pdf', 'query')):
        monkeypatch.setattr(pool, 'limit', 1)
        monkeypatch.setattr(pool, 'max_waiters', 0)

    def block(name, result):
        entered[name].set()
        assert release.wait(5)
        return result

    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF-1.7\nreport")
    from tests.report_pipeline_fixtures import pipeline_job, REPORT_DATE
    from tests.analysis_fakes import model_analysis
    from tests.automation_fixtures import complete_report, ARCHIVED_HTML, STAMP

    pipeline, _ = pipeline_job(state_database, tmp_path, 'workshop', False)
    settings = pipeline.settings
    metadata = pipeline.metadata
    metadata.create_job(report_id='saved', report_type='workshop', report_date=REPORT_DATE.isoformat(),
                        project_code=None, ship_no=None, request_id='saved', created_at=STAMP)
    (settings.reports_dir / 'r.html').write_bytes(ARCHIVED_HTML)
    complete_report(metadata, 'saved')
    pipeline.analysis_service.llm.analyze_context = lambda kind, context: block('analysis', model_analysis(kind, context))
    device = make_device_runtime(settings=settings, report_analysis_service=pipeline.analysis_service,
        metadata=metadata, workshop=pipeline.workshop_repository,
        pipeline=make_pipeline_stub(query_service=pipeline.query_service,
            energy_period_service=SimpleNamespace(get_day=lambda *_, **__: block("query", {}))),
        report_provider=SimpleNamespace(snapshot_service=None))
    replace_database_services(app, settings=settings, lines=as_line_services({"Cutter01": device}))
    app.state.runtime.pdf_service = SimpleNamespace(render=lambda _: block("pdf", pdf))
    app.state.runtime.worker_status_reader = SimpleNamespace(status=lambda: {"report_alive": True})
    app.state.runtime.users = SimpleNamespace(authenticate=lambda *_: {"role": "admin", "user_id": "admin"})
    app.state.runtime.sessions = SimpleNamespace(
        create_session=lambda *_, **__: ("session", "2026-10-24T23:00:00+08:00"))
    monkeypatch.setitem(app.dependency_overrides, require_admin, lambda: {"role": "admin"})
    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: {"role": "admin"})

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            requests = (
                ("POST", "/api/v1/analysis?device_id=Cutter01", {"report_type": "workshop", "report_date": REPORT_DATE.isoformat()}),
                ("GET", "/api/v1/reports/saved/download?format=pdf&device_id=Cutter01", None),
                ("GET", "/api/v1/energy-report/day?report_date=2026-10-24&device_id=Cutter01", None),
            )
            responses = []

            async def call(method, path, payload):
                responses.append(await client.request(method, path, json=payload))

            async with anyio.create_task_group() as tasks:
                try:
                    for args in requests:
                        tasks.start_soon(call, *args)
                    with anyio.fail_after(2):
                        while not all(event.is_set() for event in entered.values()):
                            await anyio.sleep(0.01)
                    assert anyio.to_thread.current_default_thread_limiter().borrowed_tokens == 0
                    with anyio.fail_after(2):
                        for method, path, payload in requests:
                            busy = await client.request(method, path, json=payload)
                            assert busy.status_code == 503
                            assert busy.headers["retry-after"] == "1"
                        assert (await client.get("/api/v1/health")).status_code == 200
                        assert (await client.get("/api/v1/devices")).status_code == 200
                        assert (await client.get("/api/v1/reports/saved/download?device_id=Cutter01")).status_code == 200
                        login = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "password"})
                        assert login.status_code == 200
                        assert login.cookies["cutting_session"] == "session"
                finally:
                    release.set()
            assert len(responses) == 3
            assert all(response.status_code == 200 for response in responses)

    anyio.run(exercise)


@pytest.mark.parametrize("error", [ValueError("failed"), HTTPException(409, "conflict"), TimeoutError("external timeout"), SqlRequestCancelled("cancelled")])
@pytest.mark.parametrize('max_waiters', [0, 2])
def test_isolation_preserves_context_and_exceptions_and_releases_slots(error, max_waiters):
    workload = workloads.RequestWorkload(1, "测试", max_waiters=max_waiters)
    context = ContextVar("workload-test", default=None)

    def fail():
        assert context.get() == "request-context"
        raise error

    async def exercise():
        token = context.set("request-context")
        try:
            with pytest.raises(type(error)) as caught:
                await workload.run_sync(fail)
            assert caught.value is error
            assert await workload.run_sync(lambda: "recovered") == "recovered"
            assert anyio.to_thread.current_default_thread_limiter().borrowed_tokens == 0
        finally:
            context.reset(token)

    anyio.run(exercise)


def test_slow_hr_dependency_does_not_borrow_default_thread_tokens(monkeypatch):
    entered, release = Event(), Event()
    monkeypatch.setattr(app.state.workloads['authentication'], 'limit', 1)
    monkeypatch.setattr(app.state.workloads['authentication'], 'max_waiters', 0)
    user = {"user_id": "hr-user", "role": "admin", "auth_source": "hr_database", "external_id": "123"}

    def revalidate(*_, **__):
        entered.set()
        assert release.wait(5)
        return True

    app.state.runtime.sessions = SimpleNamespace(user_for_session=lambda *_, **__: user)
    replace_database_services(app, worker_auth=SimpleNamespace(
        cached_session_identity_available=lambda *_, **__: None,
        session_identity_available=revalidate,
    ))
    app.state.runtime.worker_status_reader = SimpleNamespace(status=lambda: {"report_alive": True})
    replace_database_services(app, lines={})
    replace_database_services(app, catalog=ProductionLineCatalog(lines=()))

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def request():
                assert (await client.get("/api/v1/devices")).status_code == 200

            async with anyio.create_task_group() as tasks:
                try:
                    tasks.start_soon(request)
                    with anyio.fail_after(2):
                        while not entered.is_set():
                            await anyio.sleep(0.01)
                    assert anyio.to_thread.current_default_thread_limiter().borrowed_tokens == 0
                    with anyio.fail_after(2):
                        assert (await client.get("/api/v1/health")).status_code == 200
                        assert (await client.get("/api/v1/devices")).status_code == 503
                finally:
                    release.set()

    anyio.run(exercise)


def test_cancelling_request_keeps_capacity_until_sync_work_finishes():
    workload = workloads.RequestWorkload(1, "测试")
    entered, release = Event(), Event()
    scopes = []

    def blocking():
        entered.set()
        assert release.wait(5)

    async def request():
        with anyio.CancelScope() as scope:
            scopes.append(scope)
            await workload.run_sync(blocking)

    async def exercise():
        async with anyio.create_task_group() as tasks:
            try:
                tasks.start_soon(request)
                with anyio.fail_after(2):
                    while not entered.is_set():
                        await anyio.sleep(0.01)
                scopes[0].cancel()
                await anyio.sleep(0)
                with pytest.raises(HTTPException) as caught:
                    await workload.run_sync(lambda: None)
                assert caught.value.status_code == 503
            finally:
                release.set()
        assert await workload.run_sync(lambda: "recovered") == "recovered"

    anyio.run(exercise)


@pytest.mark.parametrize('max_waiters', [0, 2])
def test_native_asyncio_cancellation_keeps_capacity_until_worker_finishes(max_waiters):
    workload = workloads.RequestWorkload(1, "测试", max_waiters=max_waiters, queue_timeout_seconds=0.05)
    entered, release, finished = Event(), Event(), Event()

    def blocking():
        entered.set()
        try:
            assert release.wait(5)
        finally:
            finished.set()

    async def exercise():
        request = asyncio.create_task(workload.run_sync(blocking))
        try:
            with anyio.fail_after(2):
                while not entered.is_set():
                    await anyio.sleep(0.01)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            with pytest.raises(HTTPException) as caught:
                await workload.run_sync(lambda: None)
            assert caught.value.status_code == 503
            assert not finished.is_set()
        finally:
            release.set()
        with anyio.fail_after(2):
            while workload.status()["executing"]:
                await anyio.sleep(0.01)
        assert await workload.run_sync(lambda: "recovered") == "recovered"
        assert finished.is_set()

    anyio.run(exercise)


@pytest.mark.parametrize('max_waiters', [0, 2])
def test_cancelled_dispatch_releases_capacity_and_never_runs_later(max_waiters):
    workload = workloads.RequestWorkload(1, "测试", max_waiters=max_waiters)
    executed = Event()

    async def exercise():
        # Occupy only the dispatch limiter so the operation has not started yet.
        await workload._threads.acquire()
        try:
            request = asyncio.create_task(workload.run_sync(executed.set))
            with anyio.fail_after(2):
                while workload._threads.statistics().tasks_waiting == 0:
                    await anyio.sleep(0.01)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            assert workload.status()["executing"] == 0
        finally:
            workload._threads.release()
        assert await workload.run_sync(lambda: "recovered") == "recovered"
        assert not executed.is_set()

    anyio.run(exercise)


def test_bounded_queue_is_fifo_without_threads_and_rejects_only_overflow():
    workload = workloads.RequestWorkload(1, '焊接', max_waiters=2)
    entered, release = Event(), Event()
    order = []

    def first():
        entered.set()
        assert release.wait(5)
        order.append(0)

    async def exercise():
        running = asyncio.create_task(workload.run_sync(first))
        queued = []
        try:
            with anyio.fail_after(2):
                while not entered.is_set():
                    await anyio.sleep(0.001)
                for index in (1, 2):
                    queued.append(asyncio.create_task(workload.run_sync(lambda i=index: order.append(i))))
                    while len(workload._queue) < index:
                        await anyio.sleep(0.001)
            assert anyio.to_thread.current_default_thread_limiter().borrowed_tokens == 0
            assert workload._threads.borrowed_tokens == 1
            with pytest.raises(HTTPException) as caught:
                await workload.run_sync(lambda: pytest.fail('overflow must not execute'))
            assert caught.value.status_code == 503
            assert caught.value.headers['X-Workload-Error'] == 'queue_full'
        finally:
            release.set()
            await asyncio.gather(running, *queued)
        assert order == [0, 1, 2]
        assert not workload._queue
        assert await workload.run_sync(lambda: 'recovered') == 'recovered'

    anyio.run(exercise)


@pytest.mark.parametrize('cancellation', ['timeout', 'native', 'registry', 'disconnect'])
def test_waiting_requests_cancel_or_timeout_without_late_execution(cancellation):
    from fastapi import Request
    from app.core.request_cancellation import bind_request_id, reset_request_id, sql_request_cancellations
    workload = workloads.RequestWorkload(1, '焊接', max_waiters=1, queue_timeout_seconds=0.075)
    entered, release, executed = Event(), Event(), Event()

    def blocking():
        entered.set()
        assert release.wait(5)

    async def disconnected():
        return {'type': 'http.disconnect'}

    async def exercise():
        running = asyncio.create_task(workload.run_sync(blocking))
        execution_id = sql_request_cancellations.activate('queued-test')
        token = bind_request_id(execution_id)
        try:
            with anyio.fail_after(2):
                while not entered.is_set():
                    await anyio.sleep(0.001)
            request = Request({'type': 'http'}, receive=disconnected) if cancellation == 'disconnect' else None
            queued = asyncio.create_task(workload.run_sync(executed.set, _request=request))
            if cancellation != 'disconnect':
                with anyio.fail_after(2):
                    while not workload._queue:
                        await anyio.sleep(0.001)
            if cancellation == 'native':
                queued.cancel()
            elif cancellation == 'registry':
                sql_request_cancellations.cancel(execution_id)
            expected = HTTPException if cancellation == 'timeout' else asyncio.CancelledError if cancellation == 'native' else SqlRequestCancelled
            with pytest.raises(expected) as caught:
                await queued
            if cancellation == 'timeout':
                assert caught.value.headers['X-Workload-Error'] == 'queue_timeout'
            assert not workload._queue and not executed.is_set()
        finally:
            reset_request_id(token)
            sql_request_cancellations.finish(execution_id)
            release.set()
            await running
        assert await workload.run_sync(lambda: 'recovered') == 'recovered'
        assert not executed.is_set()

    anyio.run(exercise)

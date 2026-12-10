"""Formal process boot against the real 017 state; no test-only fallback in a role."""
from contextlib import ExitStack

import pytest

from app.automation_worker import AutomationProcess
from app.database.business_configuration import ConfigurationNotInitialized
from app.models.configuration_contracts import ReportCacheConfiguration
from app.runtime.application import build_runtime
from app.scheduler import SchedulerProcess
from app.worker import WorkerProcess
from tests.configuration_publication_fixtures import forbid_legacy_configuration_io
from tests.verified_role_fixtures import deployment_for_fixture, verified_deployment


@pytest.mark.parametrize('role', ['web', 'scheduler', 'worker', 'automation'])
def test_formal_role_cannot_start_with_uninitialized_017_even_with_valid_legacy_file(postgres_state, role):
    _, cfg, _ = postgres_state
    cfg.runtime_settings_env_path.parent.mkdir(exist_ok=True, parents=True)
    cfg.runtime_settings_env_path.write_text('APP_DATA_SOURCE_MODE=demo\n')
    with pytest.raises(ConfigurationNotInitialized):
        build_runtime(deployment_for_fixture(cfg), role=role)


@pytest.mark.parametrize('poisoned', [False, True])
def test_four_roles_lease_independent_verified_publications_without_legacy_io(postgres_state, monkeypatch, poisoned):
    _, cfg, _ = postgres_state
    deployment = verified_deployment(cfg)
    legacy = cfg.runtime_settings_env_path
    if poisoned:
        legacy.parent.mkdir(exist_ok=True, parents=True)
        legacy.write_text('REPORT_DATA_CACHE_SECONDS=not-an-integer\n')
    with forbid_legacy_configuration_io(cfg.project_root, monkeypatch), ExitStack() as clean:
        web = build_runtime(deployment, role='web')
        clean.callback(web.close)
        runtimes = [web]
        for cls in (SchedulerProcess, WorkerProcess, AutomationProcess):
            process = cls(deployment)
            clean.callback(process.stop)
            runtimes.append(process.runtime)
        observers = [r.configuration_runtime for r in runtimes]
        assert len({id(r.database.pool) for r in runtimes}) == 4
        now = [0.]
        for observer in observers:
            monkeypatch.setattr(observer, '_clock', lambda: now[0])
        with ExitStack() as leases:
            held = [leases.enter_context(o.operation()) for o in observers]
            web.configuration_writer.save_report_cache(ReportCacheConfiguration(
                current_seconds=111, history_seconds=222, query_seconds=333, refresh_seconds=44), updated_by='fixture-admin')
            now[0] = 5.
            for idx, observer in enumerate(observers):
                assert observer.inspect()[0].revision == 1
                with observer.operation(fresh=True) as fresh:
                    assert fresh.revision == 2 and fresh.services.settings.report_data_cache_seconds == 333
                    assert fresh.services.settings is fresh.automation_settings
                assert held[idx].revision == 1 and held[idx].services.settings.report_data_cache_seconds != 333
    assert legacy.exists() is poisoned


def test_close_defers_owned_pool_until_last_reserved_operation_finishes(postgres_state):
    cfg = postgres_state[1]
    runtime = build_runtime(verified_deployment(cfg), role='web')
    with runtime.configuration_runtime.operation() as held:
        runtime.close()
        assert held.revision == 1 and runtime.database.healthy()
        with pytest.raises(RuntimeError):
            runtime.configuration_runtime.reserve()
    assert runtime.database.pool.closed


def test_consumer_activation_not_candidate_preparation_initializes_alarm_rows(postgres_state, monkeypatch):
    db, cfg, _ = postgres_state
    consumer = WorkerProcess(verified_deployment(cfg))
    observer = consumer.runtime.configuration_runtime
    def cursors():
        with db.connect() as conn:
            return list(conn.execute('SELECT source_name,last_alarm_id FROM alarm_sync_state ORDER BY source_name'))
    try:
        assert not cursors()
        consumer.start()
        initialized = cursors()
        assert initialized
        def fail(*_):
            raise RuntimeError('private preparation details')
        monkeypatch.setattr(observer, '_build', fail)
        consumer.runtime.configuration_writer.save_report_cache(ReportCacheConfiguration(
            current_seconds=111, history_seconds=222, query_seconds=333, refresh_seconds=44), updated_by='fixture-admin')
        deadline = observer._clock() + 6.
        monkeypatch.setattr(observer, '_clock', lambda: deadline)
        assert observer.poll() == 1 and observer.status.target_revision == 2
        assert cursors() == initialized
    finally:
        consumer.stop()


def test_cancelled_web_request_does_not_close_pool_under_its_blocking_operation(postgres_state):
    import asyncio
    from threading import Event

    import httpx
    from fastapi import FastAPI, Request

    from app.api.workloads import RequestWorkload
    from app.runtime.web import ConfigurationOperationMiddleware

    runtime = build_runtime(verified_deployment(postgres_state[1]), role='web')
    app = FastAPI()
    app.state.runtime = runtime
    app.add_middleware(ConfigurationOperationMiddleware)
    entered, release, done = Event(), Event(), Event()
    observed = []

    @app.get('/blocking')
    async def blocking(request: Request):
        def read():
            entered.set()
            try:
                if release.wait(10):
                    observed.append((runtime.database.healthy(), request.state.configuration_lease.publication.revision))
            finally:
                done.set()
        await RequestWorkload(1, 'test').run_sync(read, _request=request)
        return {}

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            task = asyncio.create_task(client.get('/blocking'))
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                task.cancel()
                # Do not require the ASGI stack to abandon a native worker immediately.
                await asyncio.sleep(0)
                runtime.close()
                assert not runtime.database.pool.closed
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
                assert await asyncio.to_thread(done.wait, 5)
    try:
        asyncio.run(run())
        assert observed == [(True, 1)]
        assert runtime.database.pool.closed
    finally:
        release.set()
        runtime.close()

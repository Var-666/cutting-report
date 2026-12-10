"""A real Web lifespan must keep up with verified writes even without ordinary requests."""
import asyncio
from contextlib import contextmanager
from functools import partial
from itertools import count
from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient
from psycopg import OperationalError

from app.api.auth import require_admin
from app.database.business_configuration import BusinessConfigurationRepository
from app.main import create_app
from app.models.configuration_contracts import ReportCacheConfiguration
from app.runtime import application, web
from app.services.business_configuration_writer import BusinessConfigurationWriter
from tests.verified_role_fixtures import verified_deployment


def prepared(postgres_state, monkeypatch, interval):
    database, cfg, _ = postgres_state
    deployment = verified_deployment(cfg)
    monkeypatch.setattr(web, 'IDLE_CONFIGURATION_INTERVAL_SECONDS', interval)
    monkeypatch.setattr(application, 'build_runtime', partial(application.build_runtime, clock=count(0, 5).__next__))
    writer = BusinessConfigurationWriter(BusinessConfigurationRepository(database, deployment=deployment))
    return create_app(deployment), writer


def wait_for_state(observer, predicate):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        publication, status = observer.inspect()
        if predicate(publication, status):
            return publication, status
        sleep(.01)
    raise AssertionError('idle Web did not reach the expected publication state')


def test_idle_web_recovers_verified_write_without_requests(postgres_state, monkeypatch):
    app, writer = prepared(postgres_state, monkeypatch, .03)
    with TestClient(app):
        runtime = app.state.runtime
        observer = runtime.configuration_runtime
        initial, _ = observer.inspect()
        offline = Event()
        offline.set()
        connect = runtime.database.connect

        @contextmanager
        def interrupted(*args, **kwargs):
            if kwargs.get('repeatable_read') and offline.is_set():
                raise OperationalError('private fixture detail')
            with connect(*args, **kwargs) as connection:
                yield connection
        monkeypatch.setattr(runtime.database, 'connect', interrupted)
        writer.save_report_cache(ReportCacheConfiguration(current_seconds=211, history_seconds=222,
            query_seconds=233, refresh_seconds=44), updated_by='independent-editor')
        retained, failed = wait_for_state(observer, lambda _, status: status.error is not None)
        assert retained is initial and retained.revision == failed.hot_revision == 1
        assert 'private fixture detail' not in failed.error
        offline.clear()
        published, recovered = wait_for_state(observer, lambda p, status: p.revision == 2 and status.error is None)
        assert published.services.settings.report_data_cache_seconds == 233
        assert recovered.target_revision == recovered.hot_revision == 2


def test_health_and_diagnostics_do_not_drive_idle_refresh(postgres_state, monkeypatch):
    app, writer = prepared(postgres_state, monkeypatch, 3600)
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin', 'user_id': 'fixture-admin'}
    with TestClient(app) as client:
        observer = app.state.runtime.configuration_runtime
        writer.save_report_cache(ReportCacheConfiguration(current_seconds=311, history_seconds=322,
            query_seconds=333, refresh_seconds=44), updated_by='independent-editor')
        assert client.get('/api/v1/health').status_code == 200
        report = client.get('/api/v1/configuration/diagnostics')
        assert report.status_code == 200 and report.json()['data']['saved_revision'] == 2
        publication, status = observer.inspect()
        assert publication.revision == status.target_revision == status.hot_revision == 1


def test_shutdown_waits_for_inflight_idle_database_read(postgres_state, monkeypatch):
    app, _ = prepared(postgres_state, monkeypatch, .03)
    entered, release, completed = Event(), Event(), Event()

    async def run():
        started, shutdown_requested, exiting = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def serve():
            async with app.router.lifespan_context(app):
                runtime = app.state.runtime
                connect = runtime.database.connect

                @contextmanager
                def paused(*args, **kwargs):
                    with connect(*args, **kwargs) as conn:
                        if kwargs.get('repeatable_read'):
                            entered.set()
                            assert release.wait(5)
                            assert conn.execute('SELECT 1 AS n').fetchone()['n'] == 1
                            completed.set()
                        yield conn
                monkeypatch.setattr(runtime.database, 'connect', paused)
                started.set()
                await shutdown_requested.wait()
                exiting.set()

        server = asyncio.create_task(serve())
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            assert await asyncio.to_thread(entered.wait, 5)
            shutdown_requested.set()
            await asyncio.wait_for(exiting.wait(), timeout=5)
            assert not server.done() and not app.state.runtime.database.pool.closed
        finally:
            shutdown_requested.set()
            release.set()
            await asyncio.wait_for(server, timeout=5)
        assert completed.is_set() and app.state.runtime.database.pool.closed
    asyncio.run(run())

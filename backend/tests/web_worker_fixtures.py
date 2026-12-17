"""Process entry points shared by deployment and recovery tests."""
from tests.verified_role_fixtures import deployment_for_fixture
from pathlib import Path
import threading

import anyio
import httpx

from app.config import Settings
from app.database.postgres import PostgresDatabase
from tests.line_fixtures import configuration as line_configuration
from tests.postgres_fixtures import state_settings


def configuration(root, postgres_state=None):
    from dataclasses import replace
    if isinstance(root, Settings):
        return root
    value = replace(line_configuration(Path(root)), app_env="test", alarm_monitor_enabled=False, worker_poll_seconds=0.05)
    return state_settings(value, postgres_state) if postgres_state else value


def _web_probe(root, output):
    import app.main as main
    cfg = configuration(root)
    app = main.create_app(deployment_for_fixture(cfg))

    async def probe():
        before = {thread.ident for thread in threading.enumerate()}
        constructed = []
        original = threading.Thread.__init__

        def observe(self, *args, **kwargs):
            constructed.append(kwargs.get("name"))
            original(self, *args, **kwargs)

        threading.Thread.__init__ = observe
        async with app.router.lifespan_context(app):
            threading.Thread.__init__ = original
            operational_threads = {"operations-log", "operations-collector"}
            assert all(name and (name.startswith("pool-") or name in operational_threads) for name in constructed), constructed
            extra = [thread.name for thread in threading.enumerate() if thread.ident not in before]
            current = app.state.runtime.database_runtime.current_context
            assert app.state.workloads['query'].sql_capacity is current.database_sources.capacity
            assert all(line.cutting().workers == () for line in current.lines.values() if line.config.type == 'cutting')
            job = app.state.runtime.metadata.get_job("restart-test")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                with anyio.fail_after(3):
                    assert (await client.get("/api/v1/health")).status_code == 200
                    response = await client.post("/api/v1/auth/login", json={"username": "process-admin", "password": "test-password"})
                    assert response.status_code == 200
                    assert (await client.get("/api/v1/devices")).status_code == 200
            background = [name for name in extra if not name.startswith("pool-") and name not in operational_threads]
            output.put((background, job["status"], hasattr(app.state, "worker")))

    anyio.run(probe)


def _worker(root, stop, entered=None, release=None):
    from app.runtime.application import build_runtime
    from app.worker import WorkerProcess
    from tests.analysis_fakes import worker_settings_with_fake_model

    cfg = configuration(root)
    worker_settings_with_fake_model(cfg)
    runtime = build_runtime(deployment_for_fixture(cfg), role='worker')
    process = WorkerProcess(runtime)
    process.stop_event = stop
    if entered is not None:
        from psycopg import Cursor

        class WaitingCursor(Cursor):
            def execute(self, query, params=None, **kwargs):
                if params and isinstance(params, tuple) and params[0:1] == ('analyzing',):
                    entered.set()
                    assert release.wait(20)
                return super().execute(query, params, **kwargs)

        pool = runtime.database.pool
        checkout = pool.getconn

        def getconn(*args, **kwargs):
            connection = checkout(*args, **kwargs)
            connection.cursor_factory = WaitingCursor
            return connection

        pool.getconn = getconn
    try:
        process.run()
    finally:
        runtime.close()


def _hold_model(root, output, release):
    from app.modules.reports.analysis.llm import llm_capacity
    from dataclasses import replace
    with PostgresDatabase(configuration(root)) as database:
        configured = replace(configuration(root), llm_max_concurrent=2, llm_queue_timeout_seconds=10)
        with llm_capacity(configured, database):
            output.put("entered")
            assert release.wait(15)


def _hold_pdf(root, output, release):
    from app.modules.reports.pdf import PdfRenderError, PdfService
    service = PdfService(max_waiters=0, coordination_path=Path(root) / "pdf-render.lock")
    try:
        with service._render_slot():
            output.put("entered")
            assert release.wait(15)
    except PdfRenderError:
        output.put("busy")


def _configuration_observer(cfg, output, changed):
    from app.runtime.application import build_runtime
    from itertools import count
    runtime = build_runtime(deployment_for_fixture(cfg), role='automation', clock=count(0, 6).__next__)
    try:
        with runtime.configuration_runtime.operation() as first:
            old = first.automation_settings
            output.put((old.smtp_host, first.revision))
            assert changed.wait(10)
            with runtime.configuration_runtime.operation(fresh=True) as second:
                current = second.automation_settings
                output.put((current.smtp_host, current.automation_enabled, second.revision > first.revision,
                            current.database_sources_json == old.database_sources_json))
    finally:
        runtime.close()


def _config_increment(path, start):
    from app.services.runtime_settings_store import read_runtime_env, write_runtime_env, runtime_settings_lock
    from app.core.process_lock import settings_file_lock
    assert start.wait(10)
    with runtime_settings_lock, settings_file_lock(Path(path)):
        current = read_runtime_env(Path(path))
        write_runtime_env(Path(path), {"TEST_COUNTER": int(current.get("TEST_COUNTER", 0)) + 1})


def _uncommitted(path, entered):
    with PostgresDatabase(path) as database, database.connect() as connection:
        connection.execute("INSERT INTO llm_waiters VALUES ('uncommitted',0)")
        entered.set()
        threading.Event().wait(20)


def _publish_cache(root):
    from app.modules.reports.cache_revision import CacheRevision
    from tests.line_fixtures import line_settings
    CacheRevision(line_settings(configuration(root)), "production").publish()
    from tests.line_fixtures import line_settings
    CacheRevision(line_settings(configuration(root)), "leadership").publish()


def _cleanup_after_push(root, download_id, entered, release, output):
    from tests.file_download_fixtures import make_service
    database = PostgresDatabase(root).__enter__()
    service, _ = make_service(root.project_root, database)
    from unittest.mock import patch
    unlink = Path.unlink

    def pause_after_unlink(path, **kwargs):
        unlink(path, **kwargs)
        entered.set()
        assert release.wait(10)

    with patch.object(Path, 'unlink', pause_after_unlink):
        output.put(service.delete_after_push(download_id, dispatch_id="dispatch-process-test"))


def join(process):
    process.join(10)
    assert process.exitcode == 0

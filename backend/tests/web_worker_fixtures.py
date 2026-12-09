"""Process entry points shared by deployment and recovery tests."""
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
    app = main.create_app(cfg)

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
            current = app.state.runtime.database_runtime.snapshot()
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
    from app.worker import WorkerProcess
    from tests.analysis_fakes import worker_settings_with_fake_model

    process = WorkerProcess(worker_settings_with_fake_model(configuration(root)))
    process.stop_event = stop
    if entered is not None:
        for device in (line.service for line in process.runtime.database_runtime.snapshot().lines.values() if line.pipeline is not None):
            original = device.pipeline.run

            def blocked(job, *, cancellation_check=None, pipeline_run=original, metadata=device.metadata):
                metadata.update_status(job["report_id"], "calculating", "blocked fixture")
                entered.set()
                assert release.wait(20)
                pipeline_run(job, cancellation_check=cancellation_check)

            device.pipeline.run = blocked
    process.run()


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


def _configuration_observer(root, output, changed):
    from app.modules.automation.runtime import AutomationRuntime
    runtime = AutomationRuntime(configuration(root))
    old, revision = runtime.snapshot()
    output.put((old.smtp_host, revision))
    assert changed.wait(10)
    current, new_revision = runtime.snapshot()
    output.put((current.smtp_host, current.automation_enabled, new_revision > revision,
                current.database_sources_json == old.database_sources_json))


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
    original = service.repository.save

    def pause_before_commit(item):
        entered.set()
        assert release.wait(10)
        original(item)

    service.repository.save = pause_before_commit
    output.put(service.delete_after_push(download_id, dispatch_id="dispatch-process-test"))


def _analysis_child(root, output, background):
    from contextlib import nullcontext
    from dataclasses import replace
    from app.modules.reports.repository import MetadataRepository
    from app.modules.reports.analysis.llm import background_llm_work, llm_capacity
    from app.modules.reports.analysis.workshop import build_context
    from app.modules.reports.analysis.service import ReportAnalysisService
    from tests.analysis_fakes import model_analysis
    with PostgresDatabase(configuration(root)) as database:
        configured = replace(configuration(root), llm_enabled=True, llm_max_concurrent=2, llm_queue_timeout_seconds=5)
        service = ReportAnalysisService(configured, MetadataRepository(database, device_id='Cutter01'))

        def model(report_type, context):
            output.put("model_started")
            with llm_capacity(configured, database):
                output.put("model_admitted")
                return model_analysis(report_type, context)

        service.llm.analyze_context = model
        with background_llm_work() if background else nullcontext():
            result = service._analyze(report_type="workshop", report_date="2026-10-24", context=build_context("2026-10-24", []), force=False)
            output.put(("result", result.cached))


def join(process):
    process.join(10)
    assert process.exitcode == 0

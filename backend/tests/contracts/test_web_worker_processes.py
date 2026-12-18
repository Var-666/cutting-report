"""Observable Web and worker isolation and recovery guarantees."""
import multiprocessing as mp
from tests.verified_role_fixtures import verified_deployment
from queue import Empty
from time import monotonic, sleep

import pytest

from app.modules.reports.generation.common import cutting_report_identity
from app.runtime.application import build_runtime
from tests.web_worker_fixtures import (
    _cleanup_after_push, _config_increment, _configuration_observer,
    _hold_model, _hold_pdf, _publish_cache, _uncommitted, _web_probe, _worker, configuration, join,
)


def test_web_restarts_do_not_reset_worker_and_crashed_worker_report_recovers(tmp_path, postgres_state):
    context = mp.get_context("spawn")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/echarts.min.js").write_text("window.echarts={};")
    from dataclasses import replace
    cfg = replace(configuration(tmp_path, postgres_state), llm_enabled=True, llm_base_url='https://fixture.invalid/v1',
                  llm_api_key='fixture-only', llm_model='offline-model')
    runtime = build_runtime(verified_deployment(cfg), role="worker")
    runtime.users.bootstrap_admin(username="process-admin", display_name="进程测试", password="test-password",
                                    now="2026-10-24T10:00:00+08:00")
    line = runtime.database_runtime.current_context.lines["Cutter01"]
    line.service.metadata.create_job(parameters={"source_fingerprint": cutting_report_identity(line.settings)},
        report_id="restart-test", report_type="equipment", report_date="2026-08-18",
        project_code=None, ship_no=None, request_id="test", created_at="2026-10-24T10:00:00+08:00")
    stop, entered, release = context.Event(), context.Event(), context.Event()
    worker = context.Process(target=_worker, args=(configuration(tmp_path, postgres_state), stop, entered, release))
    worker.start()
    try:
        assert entered.wait(10)
        for _ in range(2):
            output = context.Queue()
            web = context.Process(target=_web_probe, args=(configuration(tmp_path, postgres_state), output))
            web.start()
            assert output.get(timeout=10) == ([], "calculating", False)
            join(web)
        original_owner = runtime.metadata.get_job("restart-test")["execution_owner"]
        assert original_owner
    finally:
        worker.kill()
        worker.join(10)
    assert runtime.metadata.get_job("restart-test")["status"] == "calculating"
    # Simulate the elapsed lease timeout without a 30-second test sleep.
    with runtime.database.connect() as connection:
        connection.execute("UPDATE process_leases SET expires_at=0 WHERE name='worker:consumer'")
    replacement_stop = context.Event()
    replacement = context.Process(target=_worker, args=(configuration(tmp_path, postgres_state), replacement_stop))
    replacement.start()
    try:
        deadline = monotonic() + 10
        while monotonic() < deadline:
            job = runtime.metadata.get_job("restart-test")
            if job["status"] in {"completed", "failed"}:
                break
            sleep(0.05)
        assert job["status"] == "completed", job
        assert job["execution_owner"] != original_owner
        assert (tmp_path / "reports" / job["relative_path"]).is_file()
        assert runtime.coordination.worker_status('worker:consumer')["report_alive"]
    finally:
        replacement_stop.set()
        join(replacement)


def test_model_limit_is_shared_and_process_death_releases_permit(tmp_path, postgres_state):
    context = mp.get_context("spawn")
    output = context.Queue()
    releases = [context.Event() for _ in range(3)]
    processes = [context.Process(target=_hold_model, args=(configuration(tmp_path, postgres_state), output, releases[index])) for index in range(3)]
    try:
        for process in processes[:2]:
            process.start()
        assert output.get(timeout=10) == output.get(timeout=10) == "entered"
        processes[2].start()
        with pytest.raises(Empty):
            output.get(timeout=0.3)
        processes[0].kill()
        processes[0].join(10)
        assert output.get(timeout=10) == "entered"
    finally:
        for release, process in zip(releases[1:], processes[1:]):
            if process.pid:
                release.set()
                join(process)


def test_pdf_capacity_is_shared_and_crash_releases_os_locks(tmp_path):
    context = mp.get_context("spawn")
    output = context.Queue()
    first_release, rejected_release = context.Event(), context.Event()
    first = context.Process(target=_hold_pdf, args=(str(tmp_path), output, first_release))
    first.start()
    try:
        assert output.get(timeout=10) == "entered"
        rejected = context.Process(target=_hold_pdf, args=(str(tmp_path), output, rejected_release))
        rejected.start()
        assert output.get(timeout=10) == "busy"
        join(rejected)
    finally:
        first.kill()
        first.join(10)
    release = context.Event()
    replacement = context.Process(target=_hold_pdf, args=(str(tmp_path), output, release))
    replacement.start()
    try:
        assert output.get(timeout=10) == "entered"
    finally:
        release.set()
        join(replacement)


def test_worker_observes_published_configuration_and_ignores_legacy_file(tmp_path, postgres_state):
    from app.services.runtime_settings_store import read_runtime_env, write_runtime_env
    context = mp.get_context("spawn")
    path = configuration(tmp_path).runtime_settings_env_path
    from dataclasses import replace
    from tests.verified_role_fixtures import build_domain_runtime
    cfg = replace(configuration(tmp_path, postgres_state), smtp_host='old-host', automation_enabled=False)
    web = build_domain_runtime(cfg, role='web')
    write_runtime_env(path, {"SMTP_HOST": "legacy-host"})
    output, changed = context.Queue(), context.Event()
    observer = context.Process(target=_configuration_observer, args=(cfg, output, changed))
    observer.start()
    assert output.get(timeout=10)[0] == "old-host"
    web.configuration_writer.repository.update({'smtp_host': 'new-host', 'automation_enabled': True}, updated_by='fixture')
    web.close()
    changed.set()
    assert output.get(timeout=10) == ("new-host", True, True, True)
    join(observer)
    assert read_runtime_env(path)["SMTP_HOST"] == "legacy-host"


def test_legacy_settings_writers_preserve_concurrent_updates(tmp_path):
    from app.services.runtime_settings_store import read_runtime_env, write_runtime_env
    context = mp.get_context("spawn")
    path = configuration(tmp_path).runtime_settings_env_path
    write_runtime_env(path, {"SMTP_HOST": "legacy-host"})
    start = context.Event()
    writers = [context.Process(target=_config_increment, args=(str(path), start)) for _ in range(3)]
    for writer in writers:
        writer.start()
    start.set()
    for writer in writers:
        join(writer)
    assert read_runtime_env(path)["TEST_COUNTER"] == "3"
    assert read_runtime_env(path)["SMTP_HOST"] == "legacy-host"


def test_postgres_rolls_back_process_killed_inside_write_transaction(tmp_path, postgres_state):
    context = mp.get_context("spawn")
    database = postgres_state[0]
    entered = context.Event()
    writer = context.Process(target=_uncommitted, args=(postgres_state[1], entered))
    writer.start()
    try:
        assert entered.wait(10)
    finally:
        writer.kill()
        writer.join(10)
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) AS n FROM llm_waiters").fetchone()["n"] == 0
        connection.execute("INSERT INTO llm_waiters VALUES ('recovered',0)")


def test_worker_refresh_invalidates_only_its_device_local_caches(tmp_path, postgres_state):
    from types import SimpleNamespace
    from datetime import date
    from app.modules.cutting.service import QueryService
    from app.models.domain import ReportFilter
    from app.modules.cutting.leadership import LeadershipReportService
    from tests.line_fixtures import line_settings, configuration as line_configuration
    from tests.postgres_fixtures import state_settings
    configured = state_settings(line_configuration(tmp_path, real=True), postgres_state)
    runtime = build_runtime(verified_deployment(configured), role="worker")
    calls = []

    def service(device, label):
        client = SimpleNamespace(fetch_all=lambda *_: calls.append(label) or [])
        return QueryService(line_settings(configured, device), client=client)

    first, second = service("Cutter01", "one"), service("Cutter02", "two")
    filters = ReportFilter(report_date=date(2026, 10, 24))
    one, two = first.fetch_equipment_data(filters), second.fetch_equipment_data(filters)
    assert first.fetch_equipment_data(filters).records is one.records
    snapshots = runtime.database_runtime.current_context.lines["Cutter01"].service.leadership_report_service.snapshots
    leader = LeadershipReportService(line_settings(configured), snapshots,
        client=SimpleNamespace(fetch_result_sets=lambda *_: [[], []]))
    month = date(2026, 10, 1)
    leader.refresh(month, bootstrap=True)
    report = leader.fetch(month)
    assert leader.fetch(month) is report
    context = mp.get_context("spawn")
    publisher = context.Process(target=_publish_cache, args=(configuration(tmp_path, postgres_state),))
    publisher.start()
    join(publisher)
    assert first.fetch_equipment_data(filters).records is not one.records
    assert second.fetch_equipment_data(filters).records is two.records
    assert calls == ["one", "two", "one"]
    assert leader.fetch(month) is not report
    assert len(leader._cache) == 1, "revision changes must not accumulate old local cache keys"


def test_web_push_cleanup_and_worker_retention_preserve_one_cleanup_audit(tmp_path, postgres_state):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from tests.file_download_fixtures import make_service
    from tests.file_download_fixtures import ADMIN
    service, payload = make_service(tmp_path, postgres_state[0])
    downloaded = service.download(**payload, user=ADMIN)
    context = mp.get_context("spawn")
    entered, release, output = context.Event(), context.Event(), context.Queue()
    process = context.Process(target=_cleanup_after_push, args=(configuration(tmp_path, postgres_state), downloaded["download_id"], entered, release, output))
    process.start()
    try:
        assert entered.wait(10)
        with ThreadPoolExecutor(max_workers=1) as executor:
            cleanup = executor.submit(service.cleanup_expired, datetime.now(ZoneInfo(service.settings.timezone)) + timedelta(days=365))
            try:
                with pytest.raises(TimeoutError):
                    cleanup.result(timeout=0.15)
            finally:
                release.set()
            assert cleanup.result(timeout=5) == {"cleaned": 0, "missing": 0, "failed": 0}
        assert output.get(timeout=10)["deleted"]
        join(process)
        stored = service.repository.get(downloaded["download_id"])
        assert stored["cleanup_reason"] == "pushed"
        assert stored["cleanup_dispatch_id"] == "dispatch-process-test"
    finally:
        release.set()
        if process.is_alive():
            process.kill()
            process.join(10)

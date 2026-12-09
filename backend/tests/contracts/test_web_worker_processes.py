"""Observable Web and worker isolation and recovery guarantees."""
import multiprocessing as mp
from queue import Empty
from time import monotonic, sleep

import pytest

from app.runtime.application import build_runtime
from tests.web_worker_fixtures import (
    _analysis_child, _cleanup_after_push, _config_increment, _configuration_observer,
    _hold_model, _hold_pdf, _publish_cache, _uncommitted, _web_probe, _worker, configuration, join,
)


def test_web_restarts_do_not_reset_worker_and_crashed_worker_report_recovers(tmp_path, postgres_state):
    context = mp.get_context("spawn")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/echarts.min.js").write_text("window.echarts={};")
    runtime = build_runtime(configuration(tmp_path, postgres_state), role="worker")
    runtime.users.bootstrap_admin(username="process-admin", display_name="进程测试", password="test-password",
                                    now="2026-10-24T10:00:00+08:00")
    runtime.database_runtime.snapshot().lines["Cutter01"].service.metadata.create_job(report_id="restart-test", report_type="equipment", report_date="2026-08-18",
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
        connection.execute("UPDATE process_leases SET expires_at=0 WHERE name='worker:test-consumer'")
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
        assert runtime.coordination.worker_status('worker:test-consumer')["report_alive"]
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


def test_settings_writers_and_hot_runtime_are_cross_process_safe(tmp_path):
    from app.services.runtime_settings_store import read_runtime_env, write_runtime_env
    context = mp.get_context("spawn")
    path = configuration(tmp_path).runtime_settings_env_path
    write_runtime_env(path, {"SMTP_HOST": "old-host"})
    output, changed = context.Queue(), context.Event()
    observer = context.Process(target=_configuration_observer, args=(str(tmp_path), output, changed))
    observer.start()
    assert output.get(timeout=10)[0] == "old-host"
    write_runtime_env(path, {"SMTP_HOST": "new-host", "AUTOMATION_ENABLED": True, "SQLSERVER_HOST": "new-db"})
    changed.set()
    assert output.get(timeout=10) == ("new-host", True, True, True)
    join(observer)
    start = context.Event()
    writers = [context.Process(target=_config_increment, args=(str(path), start)) for _ in range(3)]
    for writer in writers:
        writer.start()
    start.set()
    for writer in writers:
        join(writer)
    assert read_runtime_env(path)["TEST_COUNTER"] == "3"
    assert read_runtime_env(path)["SMTP_HOST"] == "new-host"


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


def test_foreground_process_promotes_and_reuses_another_process_generation(tmp_path, postgres_state):
    from dataclasses import replace
    from app.modules.reports.analysis.llm import background_llm_work, llm_capacity
    configured = replace(configuration(tmp_path, postgres_state), llm_max_concurrent=2, llm_queue_timeout_seconds=5)
    build_runtime(configured, role="worker")
    context, processes = mp.get_context("spawn"), []
    output = context.Queue()
    try:
        with background_llm_work(), llm_capacity(configured, postgres_state[0]):
            producer = context.Process(target=_analysis_child, args=(configuration(tmp_path, postgres_state), output, True))
            processes.append(producer)
            producer.start()
            assert output.get(timeout=10) == "model_started"
            with pytest.raises(Empty):
                output.get(timeout=0.15)
            page = context.Process(target=_analysis_child, args=(configuration(tmp_path, postgres_state), output, False))
            processes.append(page)
            page.start()
            outcomes = [output.get(timeout=10) for _ in range(3)]
            assert sorted(item[1] for item in outcomes if isinstance(item, tuple)) == [False, True]
            assert outcomes.count("model_admitted") == 1
            for process in processes:
                join(process)
    finally:
        for process in processes:
            if process.is_alive():
                process.kill()
                process.join(10)


def test_worker_refresh_invalidates_only_its_device_local_caches(tmp_path, postgres_state, monkeypatch):
    from dataclasses import replace
    from datetime import date
    from app.modules.cutting.service import QueryService, EquipmentQueryResult
    from app.models.domain import ReportFilter
    from app.modules.cutting.leadership import LeadershipReportService
    configured = configuration(tmp_path, postgres_state)
    runtime = build_runtime(configured, role="worker")
    from tests.line_fixtures import line_settings
    first, second = QueryService(line_settings(configured)), QueryService(line_settings(configured, "Cutter02"))
    calls = []
    for label, service in (("one", first), ("two", second)):
        monkeypatch.setattr(service, "_fetch_equipment_uncached", lambda _, label=label: calls.append(label) or EquipmentQueryResult([]))
    filters = ReportFilter(report_date=date(2026, 10, 24))
    one, two = first.fetch_equipment_data(filters), second.fetch_equipment_data(filters)
    assert first.fetch_equipment_data(filters).records is one.records
    leader = LeadershipReportService(line_settings(configured), runtime.database_runtime.snapshot().lines["Cutter01"].service.leadership_report_service.snapshots)
    base = runtime.database_runtime.snapshot().lines["Cutter01"].service.leadership_report_service.fetch(date(2026, 10, 1))
    monkeypatch.setattr(leader, "_compose_snapshot_report", lambda *_, **__: replace(base))
    # The isolated demo result has a fresh snapshot, so the second call uses local cache.
    report = leader._fetch_snapshot_report(date(2026, 10, 1))
    assert leader._fetch_snapshot_report(date(2026, 10, 1)) is report
    context = mp.get_context("spawn")
    publisher = context.Process(target=_publish_cache, args=(configuration(tmp_path, postgres_state),))
    publisher.start()
    join(publisher)
    assert first.fetch_equipment_data(filters).records is not one.records
    assert second.fetch_equipment_data(filters).records is two.records
    assert calls == ["one", "two", "one"]
    assert leader._fetch_snapshot_report(date(2026, 10, 1)) is not report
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

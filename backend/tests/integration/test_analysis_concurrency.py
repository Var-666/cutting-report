import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import date
from pathlib import Path
from threading import Event

import pytest

from app.core.report_deadline import ReportOperationTimeout, report_deadline
from app.core.request_cancellation import (
    SqlRequestCancelled,
    bind_request_id,
    reset_request_id,
    sql_request_cancellations,
)
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.reports.analysis.execution import (
    AnalysisUnavailableError,
)
from app.modules.reports.analysis.llm import (
    _LLM_CAPACITY,
    LlmRequestTimeout,
    background_llm_work,
    llm_capacity,
)
from tests.analysis_fakes import model_analysis
from tests.line_fixtures import source_client
from tests.report_analysis_fixtures import analysis_services as _services
from tests.report_analysis_fixtures import use_model_fixture


def test_concurrent_same_version_requests_call_model_once(state_database, tmp_path: Path) -> None:
    settings, service = _services(state_database, tmp_path)
    service.settings = replace(settings, llm_enabled=True)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    calls = 0

    def model(_report_type, context):
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return model_analysis(_report_type, context)

    use_model_fixture(service, model)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: service.analyze_leadership(report), range(2)))

    assert calls == 1
    assert sorted(result.cached for result in results) == [False, True]
    assert results[0].data_version == results[1].data_version


def test_page_promotes_queued_background_analysis_without_duplicate_model(state_database, tmp_path, caplog):
    settings, service = _services(state_database, tmp_path)
    settings = replace(settings, llm_max_concurrent=4, llm_queue_timeout_seconds=2)
    service.settings = settings
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    capacity = _LLM_CAPACITY
    started, admitted, finish = Event(), Event(), Event()
    calls = 0
    caplog.set_level("INFO", logger="app.services.analysis_execution")

    def model(report_type, context):
        nonlocal calls
        calls += 1
        started.set()
        with llm_capacity(settings, database=state_database):
            admitted.set()
            assert finish.wait(3)
            return model_analysis(report_type, context)

    def background():
        with background_llm_work():
            return service.analyze_leadership(report)

    use_model_fixture(service, model)
    # Other automatic work fills the two background slots; two page slots remain.
    with background_llm_work(), llm_capacity(settings, database=state_database), llm_capacity(settings, database=state_database):
        with ThreadPoolExecutor(max_workers=2) as executor:
            producer = executor.submit(background)
            try:
                assert started.wait(1)
                assert not admitted.wait(0.1)
                page = executor.submit(service.analyze_leadership, report)
                assert admitted.wait(1), "page must promote its existing background producer into a free slot"
                assert calls == 1
            finally:
                finish.set()
            assert producer.result(timeout=2).cached is False
            assert page.result(timeout=2).cached is True
    assert capacity._active == capacity._background_active == capacity._foreground_waiting == 0
    assert service.generation._generation_locks == {}
    messages = [record.getMessage() for record in caplog.records]
    assert any("background=True" in message and "promoted=True" in message for message in messages)
    assert any("cache=shared" in message for message in messages)


@pytest.mark.parametrize("failure, expected, message", [
    (LlmRequestTimeout, AnalysisUnavailableError, "模型响应超时"),
    (ReportOperationTimeout, ReportOperationTimeout, "timeout"),
])
def test_waiters_share_failed_attempt_but_later_retry_can_recover(state_database, tmp_path, failure, expected, message):
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    started, finish = Event(), Event()
    calls = 0

    def model(report_type, context):
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            assert finish.wait(3)
            raise failure("timeout")
        return model_analysis(report_type, context)

    use_model_fixture(service, model)
    with ThreadPoolExecutor(max_workers=2) as executor:
        producer = executor.submit(service.analyze_leadership, report)
        try:
            assert started.wait(1)
            page = executor.submit(service.analyze_leadership, report)
            deadline = time.monotonic() + 1
            waiting = False
            while time.monotonic() < deadline:
                with service.generation._generation_guard:
                    waiting = any(state["users"] == 2 for state in service.generation._generation_locks.values())
                if waiting:
                    break
                time.sleep(0.005)
            assert waiting
        finally:
            finish.set()
        for future in (producer, page):
            with pytest.raises(expected, match=message):
                future.result(timeout=2)
    assert calls == 1, "a waiting page must not silently pay for a second full attempt"
    assert service.generation._generation_locks == {}
    assert service.analyze_leadership(report).cached is False
    assert service.analyze_leadership(report).cached is True
    assert calls == 2


def test_cancelled_page_retracts_priority_without_cancelling_shared_background_work(state_database, tmp_path):
    settings, service = _services(state_database, tmp_path)
    settings = replace(settings, llm_max_concurrent=4)
    service.settings = settings
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    capacity = _LLM_CAPACITY
    started, admitted = Event(), Event()

    def model(report_type, context):
        started.set()
        with llm_capacity(settings, database=state_database):
            admitted.set()
            return model_analysis(report_type, context)

    def background():
        with background_llm_work():
            return service.analyze_leadership(report)

    execution = sql_request_cancellations.activate("page-leaves")

    def page_request():
        token = bind_request_id(execution)
        try:
            return service.analyze_leadership(report)
        finally:
            reset_request_id(token)

    use_model_fixture(service, model)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            with ExitStack() as bg_slots, ExitStack() as fg_slots:
                with background_llm_work():
                    for _ in range(2):
                        bg_slots.enter_context(llm_capacity(settings, database=state_database))
                for _ in range(2):
                    fg_slots.enter_context(llm_capacity(settings, database=state_database))
                producer = executor.submit(background)
                assert started.wait(1)
                page = executor.submit(page_request)
                with capacity._condition:
                    assert capacity._condition.wait_for(lambda: capacity._foreground_waiting == 1, timeout=1)
                sql_request_cancellations.cancel(execution)
                with pytest.raises(SqlRequestCancelled):
                    page.result(timeout=2)
                with capacity._condition:
                    assert capacity._condition.wait_for(lambda: capacity._foreground_waiting == 0, timeout=1)
                fg_slots.close()
                assert not admitted.wait(0.15), "departed page must not leave background work using page priority"
                assert not producer.done()
            assert producer.result(timeout=2).cached is False
    finally:
        sql_request_cancellations.finish(execution)
    assert admitted.is_set()
    assert capacity._active == capacity._background_active == capacity._foreground_waiting == 0
    assert service.generation._generation_locks == {}


@pytest.mark.parametrize("stop", ["timeout", "cancel", "report_deadline"])
def test_same_version_wait_can_stop_without_releasing_active_generation(state_database, tmp_path, stop):
    settings, service = _services(state_database, tmp_path)
    service.settings = replace(settings, llm_queue_timeout_seconds=1)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    entered, release = Event(), Event()
    calls = 0

    def model(report_type, context):
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            assert release.wait(4)
        return model_analysis(report_type, context)

    use_model_fixture(service, model)
    execution = sql_request_cancellations.activate("same-version")

    def waiting_request():
        token = bind_request_id(execution)
        try:
            if stop == "report_deadline":
                with report_deadline(0.05):
                    return service.analyze_leadership(report)
            return service.analyze_leadership(report)
        finally:
            reset_request_id(token)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(service.analyze_leadership, report)
        try:
            assert entered.wait(1)
            waiter = executor.submit(waiting_request)
            if stop == "cancel":
                deadline = time.monotonic() + 1
                while time.monotonic() < deadline:
                    with service.generation._generation_guard:
                        waiting = any(state["users"] == 2 for state in service.generation._generation_locks.values())
                    if waiting:
                        break
                    time.sleep(0.005)
                assert waiting
                sql_request_cancellations.cancel(execution)
            expected = {
                "timeout": AnalysisUnavailableError,
                "cancel": SqlRequestCancelled,
                "report_deadline": ReportOperationTimeout,
            }[stop]
            with pytest.raises(expected):
                waiter.result(timeout=2)
            assert calls == 1
            assert not first.done()
            with service.generation._generation_guard:
                assert [state["users"] for state in service.generation._generation_locks.values()] == [1]
        finally:
            release.set()
            first.result(timeout=2)
            sql_request_cancellations.finish(execution)

    assert service.generation._generation_locks == {}
    assert service.analyze_leadership(report).cached is True
    assert service.analyze_leadership(report, force=True).cached is False
    assert calls == 2


@pytest.mark.parametrize("error", [SqlRequestCancelled, ReportOperationTimeout])
def test_model_cancellation_and_report_deadline_are_not_ai_unavailability(state_database, tmp_path, error):
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))

    def interrupted(*args):
        raise error("stopped")

    use_model_fixture(service, interrupted)
    with pytest.raises(error, match="stopped"):
        service.analyze_leadership(report)
    assert service.generation._generation_locks == {}
    use_model_fixture(service, model_analysis)
    assert service.analyze_leadership(report).cached is False

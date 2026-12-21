import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from app.core import report_deadline
from app.database.llm_usage import LlmUsageRepository
from app.modules.reports.analysis import execution as analysis_execution
from app.modules.reports.analysis import llm as llm_service
from app.modules.reports.analysis.llm import AnalysisOutputValidationError, LlmService
from app.modules.cutting.analysis.workshop import build_context
from tests.site import Site


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    for module in (llm_service, analysis_execution, report_deadline):
        monkeypatch.setattr(module, "monotonic", lambda: clock.now)
    monkeypatch.setattr(llm_service, "sleep", lambda seconds: setattr(clock, "now", clock.now + seconds))
    monkeypatch.setattr(llm_service, "uniform", lambda *_args: 0)
    return clock


@pytest.fixture
def analyze(site: Site, monkeypatch, clock):
    LlmUsageRepository(site.db).initialize()
    settings = replace(
        site.settings,
        llm_enabled=True,
        llm_base_url="http://llm.invalid",
        llm_api_key="test-only",
        llm_timeout=180,
    )
    client = httpx.Client

    def run(handler):
        transport = httpx.MockTransport(handler)
        monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(transport=transport, **kwargs))
        return LlmService(settings, database=site.db).analyze_context(
            "workshop", build_context("2026-08-18", [])
        )

    return run


def test_throttled_model_respects_retry_after_and_only_bills_reported_usage(site: Site, analyze, clock):
    times = []

    def respond(request):
        times.append(clock.now)
        if len(times) < 3:
            return httpx.Response(429, headers={"Retry-After": str(len(times) + 1)})
        content = dict(
            headline="无任务记录",
            summary="本期无有效任务，无法评价生产表现。",
            key_metric_ids=[],
            findings=[],
            actions=[],
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(content)}}], "usage": {"total_tokens": 9}},
        )

    analyze(respond)
    assert times == [1000, 1002, 1005]
    assert LlmUsageRepository(site.db).summary() == dict(call_count=3, metered_count=1, total_tokens=9)


def test_persistent_throttling_stops_after_two_retries(site: Site, analyze, clock):
    with pytest.raises(httpx.HTTPStatusError) as error:
        analyze(lambda request: httpx.Response(429))
    assert error.value.response.status_code == 429
    assert clock.now == 1015
    assert LlmUsageRepository(site.db).summary()["call_count"] == 3


def test_read_timeout_never_repeats_a_potentially_billable_generation(site: Site, analyze):
    def timeout(request):
        raise httpx.ReadTimeout("read timed out", request=request)

    with pytest.raises(httpx.ReadTimeout):
        analyze(timeout)
    assert LlmUsageRepository(site.db).summary()["call_count"] == 1


@pytest.mark.parametrize("malformed,attempts", [("envelope", 1), ("analysis", 2)])
def test_only_invalid_analysis_content_gets_one_correction(analyze, malformed, attempts):
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        if malformed == "envelope":
            return httpx.Response(200, text="invalid response")
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    with pytest.raises(AnalysisOutputValidationError):
        analyze(respond)
    assert len(requests) == attempts
    if attempts == 2:
        assert requests[1]["messages"] != requests[0]["messages"]

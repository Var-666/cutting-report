import json

import pytest
import httpx

from app.config import Settings
from app.database.llm_usage import LlmUsageRepository
from app.modules.alarms.analysis import AlarmAnalysisService
from app.services.llm_usage_service import record_llm_call
from app.modules.reports.analysis.llm import LlmService
from app.modules.reports.analysis.prompts import ALARM_SYSTEM_PROMPT

from tests.llm_output_fixtures import _model_response, mock_http


@pytest.fixture
def settings(tmp_path):
    return Settings(project_root=tmp_path, llm_enabled=True,
                    llm_api_key="test", llm_base_url="http://llm.test")


def test_usage_counts_attempts_but_never_estimates_missing_tokens(state_database, tmp_path) -> None:
    settings = Settings(project_root=tmp_path)
    record_llm_call(settings, state_database, {"usage": {"total_tokens": 31}})
    record_llm_call(settings, state_database, {"usage": {"prompt_tokens": 10, "completion_tokens": 4}})
    record_llm_call(settings, state_database, {"usage": None})
    record_llm_call(settings, state_database, None)

    summary = LlmUsageRepository(state_database).summary()
    assert summary == {"call_count": 4, "metered_count": 2, "total_tokens": 45}


def test_report_model_request_is_counted_even_when_provider_omits_usage(state_database, settings, monkeypatch) -> None:
    content = {key: "分析" for key in ("overview", "features", "alerts", "suggestions")}
    _model_response(monkeypatch, json.dumps(content))
    LlmService(settings, database=state_database).analyze_context("welding", {"facts": [], "tables": []})
    assert LlmUsageRepository(state_database).summary() == {
        "call_count": 1, "metered_count": 0, "total_tokens": 0,
    }


def test_alarm_model_request_adds_provider_token_usage(state_database, settings, monkeypatch) -> None:
    content = {"overall_risk": "warning", "summary": "无告警", "findings": [], "actions": [], "limitations": []}
    requests = _model_response(monkeypatch, json.dumps(content),
                               usage={"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9})
    AlarmAnalysisService(settings, database=state_database).analyze([])
    assert requests[0]["messages"][0] == {"role": "system", "content": ALARM_SYSTEM_PROMPT}
    assert LlmUsageRepository(state_database).summary() == {
        "call_count": 1, "metered_count": 1, "total_tokens": 9,
    }


def test_failed_http_attempt_counts_without_inventing_tokens(state_database, settings, monkeypatch) -> None:
    def fail(request):
        raise RuntimeError("connection failed")

    mock_http(monkeypatch, fail)
    with pytest.raises(RuntimeError, match="connection failed"):
        LlmService(settings, database=state_database).analyze_context("welding", {"facts": [], "tables": []})
    assert LlmUsageRepository(state_database).summary() == {
        "call_count": 1, "metered_count": 0, "total_tokens": 0,
    }


@pytest.mark.parametrize("scenario", ["report", "alarm"])
def test_real_streamed_model_response_succeeds_and_records_usage(state_database, settings, monkeypatch, scenario):
    if scenario == "report":
        content = {key: "分析" for key in ("overview", "features", "alerts", "suggestions")}
    else:
        content = {"summary": "无告警", "findings": [], "actions": [], "limitations": []}
    envelope = {"choices": [{"message": {"content": json.dumps(content)}}],
                "usage": {"total_tokens": 9}}

    class Body(httpx.SyncByteStream):
        closed = False

        def __iter__(self):
            yield json.dumps(envelope).encode()

        def close(self):
            self.closed = True

    body = Body()
    response = httpx.Response(200, stream=body)
    mock_http(monkeypatch, lambda request: response)
    if scenario == "report":
        assert LlmService(settings, database=state_database).analyze_context("welding", {"facts": [], "tables": []}).status == "success"
    else:
        assert AlarmAnalysisService(settings, database=state_database).analyze([])["summary"] == "无告警"
    assert body.closed
    with pytest.raises(httpx.ResponseNotRead):
        response.json()
    assert LlmUsageRepository(state_database).summary() == {
        "call_count": 1, "metered_count": 1, "total_tokens": 9,
    }

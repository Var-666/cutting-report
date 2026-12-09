from __future__ import annotations

import json
from dataclasses import replace

import pytest

from app.config import Settings
from app.modules.alarms.analysis import AlarmAnalysisService

settings = Settings()
from tests.alarm_fixtures import incident


def test_alarm_analysis_requires_a_model_result(state_database, monkeypatch) -> None:
    with pytest.raises(RuntimeError, match="未启用"):
        AlarmAnalysisService(replace(settings, llm_enabled=False), database=state_database).analyze([incident()])

    class FailingClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            raise RuntimeError("model unavailable")

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr("app.modules.alarms.analysis.httpx.Client", FailingClient)
    with pytest.raises(RuntimeError, match="model unavailable"):
        AlarmAnalysisService(replace(settings, llm_enabled=True), database=state_database).analyze([incident()])


def test_alarm_analysis_keeps_rule_fields_deterministic_and_normalizes_limitations(state_database,
    monkeypatch,
) -> None:
    model_result = {
        "overall_risk": "warning",
        "summary": "切割头高度异常需要核查。[E001]",
        "findings": [
            {
                "title": "切割头高度异常",
                "severity": "warning",
                "analysis": "设备报告高度故障。[E001]",
                "possible_causes": ["高度传感器或机械位置异常"],
                "confidence": 0.6,
                "evidence_ids": ["E001"],
            }
        ],
        "actions": [
            {
                "priority": 1,
                "action": "按现场规程检查切割头。[E001]",
                "evidence_ids": ["E001"],
            }
        ],
        "limitations": {
            "data": ["仅依据数据库告警记录。"],
            "missing": "未包含现场检修结果。",
        },
    }

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {"message": {"content": json.dumps(model_result)}}
                ]
            }

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def post(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr("app.modules.alarms.analysis.httpx.Client", Client)

    result = AlarmAnalysisService(
        replace(
            settings,
            llm_enabled=True,
            llm_base_url="http://model.local/v1",
            llm_model="internal-model",
        )
    , database=state_database).analyze([incident()])

    assert result["overall_risk"] == "high"
    assert result["findings"][0]["severity"] == "high"
    assert result["limitations"] == [
        "仅依据数据库告警记录。",
        "未包含现场检修结果。",
    ]
    invalid = {**result, "limitations": {"note": "无法确定的结构"}}
    with pytest.raises(ValueError, match="告警分析边界格式错误"):
        AlarmAnalysisService._validate(invalid, result["facts"])


def test_alarm_analysis_adds_rule_fields_when_model_omits_them(state_database, monkeypatch) -> None:
    model_result = {
        "summary": "切割头高度异常需要核查。[E001]",
        "findings": [
            {
                "title": "切割头高度异常",
                "analysis": "设备报告高度故障。[E001]",
                "possible_causes": ["高度传感器或机械位置异常"],
                "confidence": 0.6,
                "evidence_ids": ["E001"],
            }
        ],
        "actions": [
            {
                "priority": 1,
                "action": "按现场规程检查切割头。[E001]",
                "evidence_ids": ["E001"],
            }
        ],
        "limitations": None,
    }

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": json.dumps(model_result)}}]}

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def post(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr("app.modules.alarms.analysis.httpx.Client", Client)

    result = AlarmAnalysisService(
        replace(
            settings,
            llm_enabled=True,
            llm_base_url="http://model.local/v1",
            llm_model="internal-model",
        )
    , database=state_database).analyze([incident()])

    assert result["overall_risk"] == "high"
    assert result["findings"][0]["severity"] == "high"
    assert result["limitations"] == []

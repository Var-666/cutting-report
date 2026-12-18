import json

import httpx
import pytest

from app.config import Settings
from app.modules.alarms.analysis import AlarmAnalysisService
from tests.alarm_fixtures import incident


def test_alarm_analysis_requires_a_model_result(state_database, monkeypatch):
    with pytest.raises(RuntimeError, match="未启用"):
        AlarmAnalysisService(Settings(llm_enabled=False), state_database).analyze([incident()])

    def unavailable(**kwargs):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(httpx, "Client", unavailable)
    with pytest.raises(RuntimeError, match="model unavailable"):
        AlarmAnalysisService(Settings(llm_enabled=True), state_database).analyze([incident()])


@pytest.mark.parametrize("supplies_risk", [True, False], ids=["conflicting-risk", "missing-risk"])
def test_alarm_rules_determine_risk_and_normalize_limitations(state_database, monkeypatch, supplies_risk):
    finding = {
        "title": "切割头高度异常",
        "analysis": "设备报告高度故障。[E001]",
        "possible_causes": ["高度传感器或机械位置异常"],
        "confidence": 0.6,
        "evidence_ids": ["E001"],
    }
    reply = {
        "summary": "切割头高度异常需要核查。[E001]",
        "findings": [finding],
        "actions": [{"priority": 1, "action": "按现场规程检查切割头。[E001]", "evidence_ids": ["E001"]}],
        "limitations": None,
    }
    if supplies_risk:
        reply["overall_risk"] = finding["severity"] = "warning"
        reply["limitations"] = {"data": ["仅依据数据库告警记录。"], "missing": "未包含现场检修结果。"}

    def respond(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client)
    settings = Settings(llm_enabled=True, llm_base_url="http://model.local/v1", llm_model="internal-model")
    result = AlarmAnalysisService(settings, state_database).analyze([incident()])

    assert result["overall_risk"] == "high"
    assert result["findings"][0]["severity"] == "high"
    assert result["limitations"] == (["仅依据数据库告警记录。", "未包含现场检修结果。"] if supplies_risk else [])
    if supplies_risk:
        invalid = {**result, "limitations": {"note": "无法确定的结构"}}
        with pytest.raises(ValueError, match="告警分析边界格式错误"):
            AlarmAnalysisService._validate(invalid, result["facts"])


def test_alarm_display_orders_risk_and_priority_without_losing_evidence():
    records = [{**incident(), "severity": level} for level in ("warning", "critical", "high")]
    facts = AlarmAnalysisService._facts(records)
    reply = dict(summary="请先处理高风险告警。[E002]", limitations=[],
                 findings=[dict(title="设备告警", analysis="核查设备", possible_causes=[], confidence=0.9,
                                evidence_ids=[fact["id"]]) for fact in facts],
                 actions=[dict(priority=p, action="按规程处理", evidence_ids=["E002"]) for p in ("3", 1, 2)])
    AlarmAnalysisService._validate(reply, facts)
    assert [f["evidence_ids"] for f in reply["findings"]] == [["E002"], ["E003"], ["E001"]]
    assert [a["priority"] for a in reply["actions"]] == [1, 2, "3"]

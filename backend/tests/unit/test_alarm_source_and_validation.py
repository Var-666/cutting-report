from __future__ import annotations

import pytest

from app.modules.alarms.analysis import AlarmAnalysisService
from app.modules.alarms.source import SqlServerAlarmSource
from tests.alarm_fixtures import incident
from tests.line_fixtures import cutting_settings


def test_alarm_analysis_repairs_summary_from_validated_item_evidence() -> None:
    facts = AlarmAnalysisService._facts([incident()])
    result = {
        "summary": "切割头高度异常需要核查。",
        "findings": [
            {
                "title": "切割头高度异常",
                "analysis": "设备报告高度故障。",
                "possible_causes": ["高度传感器或机械位置异常"],
                "confidence": 0.6,
                "evidence_ids": ["E001"],
            }
        ],
        "actions": [
            {
                "priority": 1,
                "action": "按现场规程检查切割头。",
                "evidence_ids": ["E001"],
            }
        ],
        "limitations": [],
    }

    AlarmAnalysisService._validate(result, facts)

    assert result["summary"] == "切割头高度异常需要核查。（依据 [E001]）"

    invalid = {**result, "summary": "切割头高度异常需要核查。[E999]"}
    with pytest.raises(ValueError, match="告警分析引用了不存在的证据"):
        AlarmAnalysisService._validate(invalid, facts)


def test_sql_source_filters_the_actual_cutter_name() -> None:
    calls = []

    class Client:
        def fetch_all(self, sql, parameters):
            calls.append((sql, parameters))
            return []

    configured = cutting_settings(alarm_monitor_machine_nos=("Cutter01",))
    SqlServerAlarmSource(configured, client=Client()).fetch_new(12, 1000, 500)

    sql, parameters = calls[0]
    assert "MACHINE_NO" in sql
    assert "ALARM_TYPE" in sql
    assert "TRY_CONVERT" in sql
    assert parameters == (12, 1000, "2026-09-29 00:00:00", "Cutter01")


def test_sql_source_rechecks_the_bounded_recent_window() -> None:
    calls = []

    class Client:
        def fetch_all(self, sql, parameters):
            calls.append((sql, parameters))
            return []

    configured = cutting_settings(alarm_monitor_machine_nos=("Cutter01",))
    SqlServerAlarmSource(configured, client=Client()).fetch_recent(
        20,
        1000,
        "2026-09-29 09:00:00",
        "2026-09-30 09:00:00",
        500,
    )

    sql, parameters = calls[0]
    assert "ALARM_INFO_ID > ?" in sql
    assert "ALARM_INFO_ID <= ?" in sql
    assert sql.count("TRY_CONVERT") == 2
    assert parameters == (
        20,
        1000,
        "2026-09-29 09:00:00",
        "2026-09-30 09:00:00",
        "Cutter01",
    )

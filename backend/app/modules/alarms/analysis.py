from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from typing import Any

import httpx
from pydantic import ValidationError

from app.config import Settings
from app.database.postgres import PostgresDatabase
from app.modules.alarms.contracts import AlarmAnalysis
from app.modules.alarms.source import alarm_time
from app.modules.reports.analysis.prompts import ALARM_SYSTEM_PROMPT
from app.modules.reports.analysis.llm import AnalysisInputTooLarge, AnalysisOutputValidationError, request_llm_json


def _evidence_ids(value: Any) -> set[str]:
    return set(re.findall(r"E\d{3}", json.dumps(value, ensure_ascii=False)))


def incident_duration(start: datetime | None, end: datetime | None) -> int | None:
    if start is None or end is None or end < start:
        return None
    return int((end - start).total_seconds())


def incident_patterns(facts: list[dict]) -> list[dict]:
    """Compare independent incidents, not raw alarm samples."""
    groups = defaultdict(list)
    for fact in facts:
        if fact["alarm_code"] != "未提供":
            groups[fact["machine_no"], fact["alarm_type"], fact["alarm_code"]].append(fact)
    patterns = []
    for group in groups.values():
        durations, gaps = [], []
        last_end = None
        starts = []
        ordered = sorted(group, key=lambda event: event["start_time"] or "")
        for item in ordered:
            start = alarm_time(item["start_time"])
            if start is None:
                continue
            starts.append(start)
            if last_end and start > last_end:
                gaps.append(int((start - last_end).total_seconds()))
            last_end = None
            if item["status"] == "closed":
                end = alarm_time(item["remove_time"])
                if (duration := incident_duration(start, end)) is not None:
                    last_end = end
                    durations.append(duration)
        span = (starts[-1] - starts[0]).total_seconds() / 60 if len(starts) == len(group) else None
        patterns.append(dict(evidence_ids=[item["id"] for item in ordered], incidents=len(group),
                             first_to_last_start_minutes=span,
                             unresolved=sum(item["status"] == "open" for item in group),
                             closed_durations_seconds=durations, recurrence_gaps_seconds=gaps))
    return patterns


class AlarmAnalysisService:
    def __init__(self, settings: Settings, database: PostgresDatabase) -> None:
        self.settings = settings
        self.database = database

    def analyze(self, incidents: list[dict[str, Any]]) -> dict[str, Any]:
        facts = self._facts(incidents)
        if not self.settings.llm_enabled:
            raise RuntimeError("大模型告警分析未启用")
        patterns = incident_patterns(facts)
        facts_content = json.dumps({"facts": facts, "patterns": patterns}, ensure_ascii=False)
        if len(facts_content) > self.settings.llm_max_input_chars:
            raise AnalysisInputTooLarge("告警智能分析输入超过配置容量，请缩小告警范围后重试。")
        payload = {
            "model": self.settings.llm_model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": ALARM_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": facts_content,
                },
            ],
        }
        with httpx.Client(timeout=self.settings.llm_timeout) as client:
            response_body = request_llm_json(self.settings, client,
                                            database=self.database, payload=payload, scene="alarm")
        raw_content = response_body["choices"][0]["message"]["content"]
        if not isinstance(raw_content, str) or len(raw_content) > self.settings.llm_max_output_chars:
            raise AnalysisOutputValidationError("大模型返回内容超过配置容量")
        result = json.loads(raw_content)
        self._normalize(result)
        self._validate(result, facts)
        repeats = {frozenset(p["evidence_ids"]): p for p in patterns if p["incidents"] > 1}
        for finding in result["findings"]:
            if pattern := repeats.get(frozenset(finding["evidence_ids"])):
                text = f'本批同类告警 {pattern["incidents"]} 次，未解除 {pattern["unresolved"]} 次。'
                if gaps := pattern["recurrence_gaps_seconds"]:
                    text += f'解除后最短 {min(gaps) / 60:g} 分钟再次出现。'
                finding["analysis"] = text + finding["analysis"]
        result["facts"] = facts
        return result

    @staticmethod
    def _facts(incidents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "id": f"E{index:03d}",
                "incident_id": incident["incident_id"],
                "machine_no": incident["machine_no"],
                "alarm_type": incident["alarm_type"],
                "alarm_code": incident["alarm_code"] or "未提供",
                "alarm_class": incident["alarm_class"] or "未提供",
                "alarm_desc": incident["alarm_desc"] or "未提供",
                "severity": incident["severity"],
                "status": incident["status"],
                "start_time": incident["first_start_time"],
                "remove_time": incident["latest_remove_time"],
            }
            for index, incident in enumerate(incidents, 1)
        ]

    @staticmethod
    def _normalize(result: Any) -> None:
        if not isinstance(result, dict):
            return
        result["limitations"] = AlarmAnalysisService._text_items(
            result.get("limitations")
        )

    @staticmethod
    def _text_items(value: Any) -> list[str]:
        if isinstance(value, str):
            text = value.strip()
            return [text] if text else []
        if isinstance(value, list):
            return [
                text
                for item in value
                for text in AlarmAnalysisService._text_items(item)
            ]
        if isinstance(value, dict):
            return [
                text
                for item in value.values()
                for text in AlarmAnalysisService._text_items(item)
            ]
        return []

    @staticmethod
    def _validate(result: Any, facts: list[dict[str, Any]]) -> None:
        if not isinstance(result, dict):
            raise ValueError("告警分析不是JSON对象")
        required = ("summary", "findings", "actions", "limitations")
        if any(key not in result for key in required):
            raise ValueError("告警分析缺少必需字段")
        if not isinstance(result["summary"], str):
            raise ValueError("告警摘要格式错误")
        if not isinstance(result["findings"], list) or not isinstance(result["actions"], list):
            raise ValueError("告警分析列表格式错误")
        if not isinstance(result["limitations"], list):
            raise ValueError("告警分析边界格式错误")
        rank = {"warning": 1, "high": 2, "critical": 3}
        expected_overall = max(
            (fact["severity"] for fact in facts),
            key=lambda value: rank.get(value, 0),
            default="warning",
        )
        result["overall_risk"] = expected_overall
        valid_ids = {fact["id"] for fact in facts}
        supported_ids: set[str] = set()
        for finding in result["findings"]:
            if not isinstance(finding, dict):
                raise ValueError("告警发现格式错误")
            if any(
                key not in finding
                for key in ("title", "analysis", "possible_causes", "confidence", "evidence_ids")
            ):
                raise ValueError("告警发现缺少必需字段")
            ids = finding["evidence_ids"]
            if (
                not isinstance(ids, list)
                or not ids
                or not all(isinstance(item, str) for item in ids)
                or not set(ids).issubset(valid_ids)
            ):
                raise ValueError("告警发现证据格式错误")
            supported_ids.update(ids)
            expected_severity = max(
                (fact["severity"] for fact in facts if fact["id"] in ids),
                key=lambda value: rank.get(value, 0),
            )
            finding["severity"] = expected_severity
            confidence = float(finding.get("confidence", -1))
            if confidence < 0 or confidence > 1:
                raise ValueError("告警置信度超出范围")
        for action in result["actions"]:
            if not isinstance(action, dict):
                raise ValueError("告警措施格式错误")
            ids = action.get("evidence_ids")
            if (
                not isinstance(ids, list)
                or not ids
                or not all(isinstance(item, str) for item in ids)
                or not set(ids).issubset(valid_ids)
            ):
                raise ValueError("告警措施证据格式错误")
            supported_ids.update(ids)

        summary_references = _evidence_ids(result["summary"])
        if facts and not summary_references and supported_ids:
            citations = "、".join(f"[{item}]" for item in sorted(supported_ids))
            result["summary"] = f"{result['summary'].rstrip()}（依据 {citations}）"
        references = _evidence_ids(
            {
                "summary": result["summary"],
                "findings": result["findings"],
                "actions": result["actions"],
            }
        )
        if facts and not _evidence_ids(result["summary"]):
            raise ValueError("告警摘要缺少证据引用")
        if facts and not references:
            raise ValueError("告警分析缺少证据引用")
        if not references.issubset(valid_ids):
            raise ValueError("告警分析引用了不存在的证据")
        try:
            AlarmAnalysis.model_validate({**result, "facts": facts})
        except ValidationError as exc:
            raise AnalysisOutputValidationError("告警分析字段格式错误") from exc
        result["findings"].sort(key=lambda item: rank.get(item["severity"], 0), reverse=True)
        result["actions"].sort(key=lambda item: int(item["priority"])
                               if str(item["priority"]).isdecimal() else float("inf"))

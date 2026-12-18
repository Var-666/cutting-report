"""Formatting and canonicalization shared by report analysis contexts."""
from __future__ import annotations

import hashlib
import json
import statistics
from collections.abc import Sequence
from decimal import Decimal
from typing import TypeVar

from app.models.domain import EquipmentRecord, SummaryBaseRecord, WorkshopRecord, to_primitive


TaskRecord = TypeVar("TaskRecord", bound=EquipmentRecord | SummaryBaseRecord | WorkshopRecord)


PLAIN_LANGUAGE_TERMS = (
    ("未标注工程", "工程号未填写"),
    ("未标注设备", "设备编号未填写"),
    ("高位生产日", "任务较多的日期"),
    ("高位日", "任务较多的日期"),
    ("工时异常", "切割时间过长"),
    ("数据边界", "数据不足之处"),
    ("环比", "比上一周期"),
    ("同比", "比去年同期"),
)


def _plain_language(value: str) -> str:
    for term, replacement in PLAIN_LANGUAGE_TERMS:
        value = value.replace(term, replacement)
    return value


def _duration(value: Decimal | int | float) -> str:
    seconds = max(0, int(round(float(value or 0))))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _number(value: Decimal | int | float, digits: int = 1) -> str:
    return f"{float(value or 0):,.{digits}f}"


def _change(current: Decimal | int | float | None, previous: Decimal | int | float | None) -> float | None:
    previous_value = float(previous or 0)
    if previous_value == 0:
        return None
    return (float(current or 0) - previous_value) / previous_value * 100


def _change_label(value: float | None) -> str:
    if value is None:
        return "无法比较"
    if value > 0:
        return f"上升 {value:.1f}%"
    if value < 0:
        return f"下降 {abs(value):.1f}%"
    return "持平 0.0%"


def task_period_totals(records: Sequence[WorkshopRecord | EquipmentRecord]) -> dict:
    """A missing measurement must not look like a drop in output."""
    return {
        "task_count": len(records),
        "cut_length_m": sum((r.cut_length for r in records if r.cut_length is not None), Decimal(0)),
        "work_time_seconds": sum((r.work_time for r in records if r.work_time is not None), Decimal(0)),
        "missing_length": sum(r.cut_length is None for r in records),
        "missing_time": sum(r.work_time is None for r in records),
    }


def task_comparisons(current: dict, previous: dict | None) -> dict:
    changes = {}
    for key, field, missing in (
        ("task_change_percent", "task_count", ""),
        ("cut_length_change_percent", "cut_length_m", "missing_length"),
        ("work_time_change_percent", "work_time_seconds", "missing_time"),
    ):
        change = (_change(current[field], previous[field])
                  if previous and previous[field] > 0 and current[field] >= 0
                  and not current.get(missing) and not previous.get(missing) else None)
        changes[key] = round(change, 1) if change is not None else None
    return dict(current=to_primitive(current), previous=to_primitive(previous), **changes)


def _production_value(key: str, value: Decimal | int | float) -> str:
    if key == "work_time_seconds":
        return _duration(value)
    if key == "task_count":
        return f"{value:,} 项"
    return f"{_number(value)} 米"


def production_comparison(current: dict, previous: dict | None, *, ongoing: bool) -> str:
    """Use the report's own precision, including when deciding whether values differ."""
    if not current["task_count"]:
        return ""
    lines = []
    for key, label, missing in (
        ("task_count", "任务量", ""),
        ("cut_length_m", "切割长度", "missing_length"),
        ("work_time_seconds", "切割时长", "missing_time"),
    ):
        value = current[key]
        if current.get(missing):
            lines.append(f"本期有 {current[missing]} 项任务缺少{label}，不比较{label}。")
            continue
        if value < 0:
            lines.append(f"本期{label}合计为负，无法比较。")
            continue
        shown = _production_value(key, value)
        prefix = f"{label} {shown}"
        if not previous or not previous["task_count"]:
            lines.append(prefix + "。")
        elif previous.get(missing):
            lines.append(f"{prefix}，上期有 {previous[missing]} 项任务缺少记录。")
        elif previous[key] < 0:
            lines.append(f"{prefix}，上期合计为负，无法比较。")
        else:
            baseline = previous[key]
            prior = _production_value(key, baseline)
            if ongoing:
                lines.append(f"{prefix}，上个完整周期 {prior}。")
            elif shown == prior:
                lines.append(f"两期{label}均为 {prior}。")
            elif (change := _change(value, baseline)) is None:
                lines.append(f"{prefix}，上期 {prior}。")
            else:
                direction = "增至" if change > 0 else "降至"
                if key == "work_time_seconds":
                    direction = "延长至" if change > 0 else "缩短至"
                rate = f"{change:+.1f}%" if round(change, 1) else "变化不足 0.1%"
                lines.append(f"{label}由 {prior} {direction} {shown}（{rate}）。")
    if previous and not previous["task_count"]:
        lines.append("上期无任务记录，无法计算变化率。")
    return "\n".join(lines)


def _fact(identifier: str, label: str, value: str, source: str) -> dict[str, str]:
    return {"id": identifier, "label": label, "value": value, "source": source}


def _table(name: str, rows: list[dict]) -> dict:
    return {"name": name, "row_count": len(rows), "rows": rows}


def _round_context_numbers(value):
    if isinstance(value, dict):
        return {key: _round_context_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_round_context_numbers(item) for item in value]
    if isinstance(value, float):
        return round(value, 1)
    return value


def normalize_analysis_context(context: dict) -> tuple[dict, str]:
    """Return the exact model input and its stable, business-data-only version."""
    normalized = {key: _round_context_numbers(to_primitive(value)) for key, value in context.items()}
    canonical = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return normalized, canonical


def generate_data_version(context: dict) -> str:
    _, canonical = normalize_analysis_context(context)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _project_distribution(records: list[WorkshopRecord] | list[EquipmentRecord]) -> list[dict]:
    buckets: dict[str, dict[str, Decimal | int]] = {}
    for row in records:
        name = row.project_code or row.ship_no or "未标注工程"
        bucket = buckets.setdefault(
            name, {"task_count": 0, "cut_length": Decimal("0"), "work_time": Decimal("0")}
        )
        bucket["task_count"] = int(bucket["task_count"]) + 1
        bucket["cut_length"] = Decimal(bucket["cut_length"]) + (row.cut_length or Decimal("0"))
        bucket["work_time"] = Decimal(bucket["work_time"]) + (row.work_time or Decimal("0"))
    return [
        {
            "project_name": name,
            "task_count": int(values["task_count"]),
            "cut_length": float(values["cut_length"]),
            "work_time": float(values["work_time"]),
        }
        for name, values in sorted(
            buckets.items(), key=lambda item: (-int(item[1]["task_count"]), item[0])
        )
    ]


def _work_time_outliers(
    records: list[WorkshopRecord] | list[EquipmentRecord],
) -> list[dict]:
    valid = [row for row in records if row.work_time is not None and row.work_time > 0]
    if len(valid) < 4:
        return []
    values = [float(row.work_time or 0) for row in valid]
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
    threshold = q3 + 1.5 * (q3 - q1)
    if threshold <= q3:
        threshold = q3 * 2
    return [
        {
            "task_id": row.task_id,
            "program_no": row.program_no if isinstance(row, WorkshopRecord) else None,
            "project_name": row.project_code or row.ship_no or "未标注工程",
            "work_time": float(row.work_time or 0),
            "threshold": round(threshold, 1),
        }
        for row in sorted(valid, key=lambda item: item.work_time or 0, reverse=True)
        if float(row.work_time or 0) > threshold
    ]


def task_quality_issues(records: Sequence[TaskRecord]) -> list[tuple[TaskRecord, list[str]]]:
    issues = []
    for row in records:
        cut, work = row.cut_length, row.work_time
        groove = None if isinstance(row, EquipmentRecord) else row.groove_length
        reasons = []
        if any(value is not None and value < 0 for value in (cut, groove, work)):
            reasons.append('长度或用时为负数')
        if work is not None and work > 0 and cut == 0 and not groove:
            reasons.append('有用时但切割长度为零')
        if work is not None and work > 0 and cut is None:
            reasons.append('有用时但切割长度缺失')
        if (cut is not None and cut > 0 or groove is not None and groove > 0) and (work is None or work <= 0):
            reasons.append('有长度但用时缺失或非正')
        if work is not None and 0 < work < 60:
            reasons.append('用时不足一分钟，需核对是否试切或短作业')
        if reasons:
            issues.append((row, reasons))
    return issues

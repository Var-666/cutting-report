"""Formatting and canonicalization shared by report analysis contexts."""
from __future__ import annotations

import hashlib
import json
import statistics
from decimal import Decimal

from app.models.domain import EquipmentRecord, WorkshopRecord, to_primitive
from app.modules.reports.closing_comparison import complete_sum, production_changes, signed_change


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


def _duration(value: Decimal | int | float | None) -> str:
    if value is None:
        return "缺失"
    seconds = max(0, int(round(float(value))))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _number(value: Decimal | int | float | None, digits: int = 1) -> str:
    return "缺失" if value is None else f"{float(value):,.{digits}f}"


def _change_label(value: float | None) -> str:
    if value is None:
        return "无法比较"
    if 0 < abs(value) < 0.1:
        return "上升不足 0.1%" if value > 0 else "下降不足 0.1%"
    if value > 0:
        return f"上升 {value:.1f}%"
    if value < 0:
        return f"下降 {abs(value):.1f}%"
    return "持平 0.0%"


def task_comparisons(current: dict, previous: dict | None) -> dict:
    changes = production_changes(current, previous)
    return {
        "current": current, "previous": previous,
        "task_change_percent": changes["task_count"],
        "cut_length_change_percent": changes["cut_length_m"],
        "work_time_change_percent": changes["work_time_seconds"],
    }


def _production_value(key: str, value: Decimal | int | float) -> str:
    if key == "work_time_seconds":
        return _duration(value)
    if key == "task_count":
        return f"{value:,} 项"
    return f"{_number(value)} 米"


def production_comparison(comparison: dict, *, has_previous: bool, ongoing: bool) -> str:
    current = comparison["current"]
    previous = comparison["previous"] if has_previous else None
    if not current["task_count"]:
        return ""
    lines = []
    for key, label, missing, rate_key in (
        ("task_count", "任务量", "", "task_change_percent"),
        ("cut_length_m", "切割长度", "missing_length", "cut_length_change_percent"),
        ("work_time_seconds", "切割时长", "missing_time", "work_time_change_percent"),
    ):
        value = current[key]
        if current.get(missing):
            lines.append(f"本期有 {current[missing]} 项任务缺少{label}，不比较{label}。")
            continue
        if value is None:
            lines.append(f"本期{label}数据不完整，无法比较。")
            continue
        if key == "work_time_seconds" and value < 0:
            lines.append(f"本期{label}合计为负，无法比较。")
            continue
        shown = _production_value(key, value)
        prefix = f"{label} {shown}"
        if not previous or not previous["task_count"]:
            lines.append(prefix + "。")
        elif previous.get(missing):
            lines.append(f"{prefix}，上期有 {previous[missing]} 项任务缺少记录。")
        elif previous[key] is None:
            lines.append(f"{prefix}，上期数据不完整，无法比较。")
        elif key == "work_time_seconds" and previous[key] < 0:
            lines.append(f"{prefix}，上期合计为负，无法比较。")
        else:
            baseline = previous[key]
            prior = _production_value(key, baseline)
            if ongoing:
                lines.append(f"{prefix}，上个完整周期 {prior}。")
            elif value == baseline:
                lines.append(f"两期{label}均为 {prior}。")
            elif (change := comparison[rate_key]) is None:
                lines.append(f"{prefix}，上期 {prior}。")
            else:
                direction = "增至" if change > 0 else "降至"
                if key == "work_time_seconds":
                    direction = "延长至" if change > 0 else "缩短至"
                if shown == prior:
                    lines.append(f"{prefix}，比上期{_change_label(change)}。")
                else:
                    lines.append(f"{label}由 {prior} {direction} {shown}（{signed_change(change)}）。")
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
    buckets: dict[str, list[WorkshopRecord | EquipmentRecord]] = {}
    for row in records:
        name = row.project_code or row.ship_no or "未标注工程"
        buckets.setdefault(name, []).append(row)
    return [
        {
            "project_name": name,
            "task_count": len(rows),
            "cut_length": to_primitive(complete_sum((row.cut_length for row in rows), Decimal(0))),
            "work_time": to_primitive(complete_sum((row.work_time for row in rows), Decimal(0))),
        }
        for name, rows in sorted(buckets.items(), key=lambda item: (-len(item[1]), item[0]))
    ]


def _work_time_outliers(
    records: list[WorkshopRecord] | list[EquipmentRecord],
) -> list[dict]:
    valid = [(float(row.work_time), row) for row in records if row.work_time is not None and row.work_time > 0]
    if len(valid) < 4:
        return []
    values = [seconds for seconds, _ in valid]
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
    threshold = q3 + 1.5 * (q3 - q1)
    if threshold <= q3:
        threshold = q3 * 2
    return [
        {
            "task_id": row.task_id,
            "program_no": row.program_no if isinstance(row, WorkshopRecord) else None,
            "project_name": row.project_code or row.ship_no or "未标注工程",
            "work_time": seconds,
            "threshold": round(threshold, 1),
        }
        for seconds, row in sorted(valid, key=lambda item: item[0], reverse=True)
        if seconds > threshold
    ]

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Any, TypeVar

from app.modules.reports.closing_comparison import Totals, complete_sum, partial_sum
from app.models.domain import (
    AttentionItem,
    EquipmentRecord,
    StatisticsResult,
    SummaryBaseRecord,
    SummaryMetrics,
    WorkshopRecord,
)

TaskRecord = TypeVar("TaskRecord", bound=EquipmentRecord | SummaryBaseRecord | WorkshopRecord)
ZERO = Decimal(0)


def measured_length(value: Decimal | None) -> Decimal | None:
    """Negative source readings count as missing, independently for each length."""
    return value if value is not None and value >= ZERO else None


def measured_task(row: TaskRecord) -> TaskRecord:
    cut = measured_length(row.cut_length)
    if isinstance(row, EquipmentRecord):
        return row if cut is row.cut_length else replace(row, cut_length=cut)
    groove = measured_length(row.groove_length)
    if cut is row.cut_length and groove is row.groove_length:
        return row
    return replace(row, cut_length=cut, groove_length=groove)


def measurement_total(values: Sequence[Decimal], task_count: int) -> Decimal | None:
    """Recorded subtotal. No tasks means zero production, no readings means unknown."""
    return sum(values, ZERO) if values or not task_count else None


def complete_seconds(rows: Sequence[SummaryBaseRecord]) -> int | None:
    seconds = complete_sum((row.work_time for row in rows), ZERO)
    return int(seconds) if seconds is not None else None


def average(total: Decimal | None, count: int) -> Decimal | None:
    return total / count if count and total is not None else None


def task_totals(rows: Sequence[SummaryBaseRecord]) -> Totals:
    return {
        "task_count": len(rows),
        "cut_length_m": complete_sum((measured_length(row.cut_length) for row in rows), ZERO),
        "groove_length_m": complete_sum((measured_length(row.groove_length) for row in rows), ZERO),
        "work_time_seconds": complete_seconds(rows),
    }


def task_period_totals(
    records: Sequence[WorkshopRecord | EquipmentRecord], *,
    total_cut_length: Decimal | None = None, total_work_time: Decimal | None = None,
) -> dict:
    lengths = [value for r in records if (value := measured_length(r.cut_length)) is not None]
    times = [r.work_time for r in records if r.work_time is not None]
    return {
        "task_count": len(records),
        "cut_length_m": total_cut_length if total_cut_length is not None else measurement_total(lengths, len(records)),
        "work_time_seconds": total_work_time if total_work_time is not None else measurement_total(times, len(records)),
        "missing_length": len(records) - len(lengths),
        "missing_time": len(records) - len(times),
    }


def task_quality_issues(records: Sequence[TaskRecord]) -> list[tuple[TaskRecord, list[str], str]]:
    issues = []
    for row in records:
        cut, work = row.cut_length, row.work_time
        groove = None if isinstance(row, EquipmentRecord) else row.groove_length
        reasons = []
        if work is not None and work > 0 and cut == 0 and not groove:
            reasons.append('有用时但切割长度为零')
        if work is not None and work > 0 and cut is None:
            reasons.append('有用时但切割长度缺失')
        if (cut is not None and cut > 0 or groove is not None and groove > 0) and (work is None or work <= 0):
            reasons.append('有长度但用时缺失或非正')
        impact = "切割长度、切割工时" if reasons else "切割工时"
        if work is not None and 0 < work < 60:
            reasons.append('用时不足一分钟，需核对是否试切或短作业')
        if reasons:
            issues.append((row, reasons, impact))
    return issues


def build_worker_work_summaries(
    records: list[WorkshopRecord],
) -> list[dict[str, Any]]:
    """Aggregate confirmed production tasks by their current worker assignment."""
    workers: dict[str, list[WorkshopRecord]] = {}
    for row in records:
        if row.confirmed_by_id:
            workers.setdefault(row.confirmed_by_id, []).append(row)

    total = complete_sum((r.work_time for rows in workers.values() for r in rows), ZERO)
    summaries = []
    for worker_id, rows in workers.items():
        work = complete_sum((r.work_time for r in rows), ZERO)
        summaries.append({
            "worker_id": worker_id,
            "company_no": next((r.confirmed_by_company_no for r in rows if r.confirmed_by_company_no), None),
            "worker_name": rows[0].confirmed_by or "--",
            "confirmed_task_count": len(rows),
            "total_cut_length": partial_sum((measured_length(r.cut_length) for r in rows), ZERO),
            "total_work_time_seconds": work,
            "last_confirmed_at": max((r.confirmed_at for r in rows if r.confirmed_at), default=None),
            "work_time_share": round(float(work / total * 100), 1) if total and work is not None else None,
        })
    return sorted(summaries, key=lambda row: (
        row["total_work_time_seconds"] is None, -(row["total_work_time_seconds"] or ZERO),
        row["company_no"] or "", row["worker_name"],
    ))


def build_workshop_task_distributions(
    records: list[WorkshopRecord],
) -> dict[str, list[dict[str, Any]]]:
    """Build truthful task-duration and confirmation buckets for workshop charts."""
    duration_buckets = [
        {"key": "under_1m", "label": "< 1 分钟", "count": 0},
        {"key": "1_to_5m", "label": "1–5 分钟", "count": 0},
        {"key": "5_to_30m", "label": "5–30 分钟", "count": 0},
        {"key": "over_30m", "label": "> 30 分钟", "count": 0},
    ]
    unknown_count = 0
    confirmed_count = 0
    for record in records:
        if record.confirmed_by:
            confirmed_count += 1
        value = record.work_time
        if value is None or value < 0:
            unknown_count += 1
        elif value < 60:
            duration_buckets[0]["count"] += 1
        elif value < 300:
            duration_buckets[1]["count"] += 1
        elif value <= 1800:
            duration_buckets[2]["count"] += 1
        else:
            duration_buckets[3]["count"] += 1
    if unknown_count:
        duration_buckets.append(
            {"key": "unknown", "label": "暂无时长", "count": unknown_count}
        )
    return {
        "duration_distribution": duration_buckets,
        "status_distribution": [
            {"key": "confirmed", "label": "已确认", "count": confirmed_count},
            {
                "key": "pending",
                "label": "待确认",
                "count": len(records) - confirmed_count,
            },
        ],
    }


def build_top_cut_length_tasks(
    records: list[WorkshopRecord],
) -> list[dict[str, Any]]:
    """Rank actual tasks from the complete filtered set, excluding missing lengths."""
    valid = (
        (length, record) for record in records
        if (length := record.cut_length) is not None and length > 0
    )
    return [
        {
            "task_id": record.task_id,
            "program_no": record.program_no,
            "segment_name": record.segment_name,
            "cut_length_m": record.cut_length,
        }
        for _, record in sorted(
            valid, key=lambda item: (-item[0], str(item[1].task_id))
        )[:5]
    ]


class StatisticsService:
    def calculate(self, records: list[SummaryBaseRecord]) -> StatisticsResult:
        quality: list[AttentionItem] = []
        unique_records: dict[str, SummaryBaseRecord] = {}
        for record in records:
            if not record.task_id:
                quality.append(
                    AttentionItem("error", "data_quality", None, "发现任务 ID 缺失记录")
                )
                continue
            if record.task_id in unique_records:
                quality.append(
                    AttentionItem(
                        "error",
                        "data_quality",
                        record.task_id,
                        "汇总基础数据中发现重复任务，重复项未计入统计",
                    )
                )
                continue
            unique_records[record.task_id] = measured_task(record)

        valid_records = list(unique_records.values())
        for record, reasons, _ in task_quality_issues(valid_records):
            quality.append(AttentionItem('warning', 'task_quality', record.task_id, '；'.join(reasons)))
        cut_values = [r.cut_length for r in valid_records if r.cut_length is not None]
        groove_values = [r.groove_length for r in valid_records if r.groove_length is not None]
        work_values = [r.work_time for r in valid_records if r.work_time is not None]
        cut = measurement_total(cut_values, len(valid_records))
        groove = measurement_total(groove_values, len(valid_records))
        work = measurement_total(work_values, len(valid_records))
        summary = SummaryMetrics(
            task_count=len(valid_records),
            total_cut_length=cut,
            total_groove_length=groove,
            total_work_time=work,
            avg_cut_length=average(cut, len(cut_values)),
            avg_groove_length=average(groove, len(groove_values)),
            avg_work_time=average(work, len(work_values)),
            max_cut_length=max(cut_values, default=None),
            min_cut_length=min(cut_values, default=None),
            max_groove_length=max(groove_values, default=None),
            min_groove_length=min(groove_values, default=None),
            max_work_time=max(work_values, default=None),
            min_work_time=min(work_values, default=None),
        )

        attention: list[AttentionItem] = []
        for record in sorted(
            valid_records,
            key=lambda item: item.work_time if item.work_time is not None else Decimal("-1"),
            reverse=True,
        )[:5]:
            if record.work_time is not None:
                attention.append(
                    AttentionItem(
                        "info",
                        "top_work_time",
                        record.task_id,
                        f"任务工时较高：{record.work_time}",
                    )
                )
        return StatisticsResult(summary, valid_records, quality, attention)

"""Task distributions and work-time outliers for cutting reports."""
from __future__ import annotations

import statistics
from decimal import Decimal

from app.models.domain import EquipmentRecord, WorkshopRecord, to_primitive
from app.modules.cutting.statistics import measured_length
from app.modules.reports.closing_comparison import complete_sum, partial_sum


def project_distribution(records: list[WorkshopRecord] | list[EquipmentRecord]) -> list[dict]:
    buckets: dict[str, list[WorkshopRecord | EquipmentRecord]] = {}
    for row in records:
        name = row.project_code or row.ship_no or "未标注工程"
        buckets.setdefault(name, []).append(row)
    return [
        {
            "project_name": name,
            "task_count": len(rows),
            "cut_length": to_primitive(partial_sum((measured_length(row.cut_length) for row in rows), Decimal(0))),
            "work_time": to_primitive(complete_sum((row.work_time for row in rows), Decimal(0))),
        }
        for name, rows in sorted(buckets.items(), key=lambda item: (-len(item[1]), item[0]))
    ]


def work_time_outliers(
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

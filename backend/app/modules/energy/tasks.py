from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
import logging
from app.config import Settings
from app.core.operations_logging import data_quality
from app.models.domain import EquipmentRecord
from app.modules.energy.meter import interval_consumption, local_time

# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.energy_service')


STATUS_TEXT = {
    "measured": "实测边界读数差值", "interpolated": "实测读数插值估算",
    "estimated": "累计读数估算；缺失首尾按已覆盖时段的平均速率补齐",
    "missing": "缺少区间边界读数", "gap": "采样间隔过大",
    "counter_reset": "累计表回零或读数倒退", "invalid_reading": "读数无效或同刻冲突",
    "unmapped": "设备未绑定仪表",
    "invalid_interval": "缺少或异常的实际起止时间", "overlap": "同一计量设备任务区间重叠",
    "unavailable": "能管数据不可用", "mock": "模拟数据",
}
TASK_OVERLAP_TOLERANCE = timedelta(minutes=1)


def overlapping_energy_tasks(intervals: dict[str, tuple[datetime, datetime]]) -> set[str]:
    conflicts = set()
    latest = None
    for task_id, (start, end) in sorted(intervals.items(), key=lambda item: item[1][0]):
        # A short task cannot share more than the tolerance, even inside a longer task.
        if end - start <= TASK_OVERLAP_TOLERANCE:
            continue
        if latest is not None and latest[0] - start > TASK_OVERLAP_TOLERANCE:
            conflicts.update((latest[1], task_id))
        if latest is None or end > latest[0]:
            latest = (end, task_id)
    return conflicts


def task_intervals(records, timezone: str) -> dict[str, tuple[datetime, datetime]]:
    intervals = {}
    for row in records:
        try:
            start = local_time(row.production_time, timezone)
            end = local_time(row.production_end_time, timezone)
        except (TypeError, ValueError, OverflowError):
            continue
        if end > start and end - start <= timedelta(days=7):
            intervals[row.task_id] = (start, end)
    return intervals


def task_meter_consumption(series, start, end, *, gas_id, electricity_ids,
                           gas_factor, electricity_factor, max_gap_seconds, interpolate, policy):
    def calculate(key, factor):
        return {"parameter_id": key, **interval_consumption(series[key], start, end,
            max_gap_seconds=max_gap_seconds, interpolate=interpolate, factor=factor,
            estimate=True, **policy)}

    gas = calculate(gas_id, gas_factor)
    meters = [calculate(key, electricity_factor) for key in electricity_ids]
    failure = next((meter["status"] for meter in meters if meter["value"] is None), None)
    if failure:
        return gas, meters, None, failure
    value = sum((meter["value"] for meter in meters), Decimal("0"))
    status = ("estimated" if any(meter["status"] == "estimated" for meter in meters)
              else "interpolated" if any(meter["status"] == "interpolated" for meter in meters) else "measured")
    return gas, meters, value, status


def task_energy_note(gas, meters, electric_status):
    note = f"气耗：{STATUS_TEXT[gas['status']]}；电耗：{STATUS_TEXT[electric_status]}"
    for label, channel in [("气表", gas), *[(f"电表{index}", meter) for index, meter in enumerate(meters, 1)]]:
        if channel.get("status") == "estimated":
            note += (f"；{label}有效时段 {channel['covered_start']:%Y-%m-%d %H:%M:%S}"
                     f"～{channel['covered_end']:%Y-%m-%d %H:%M:%S}"
                     f"（覆盖{channel['covered_seconds']}秒 / 任务{channel['task_seconds']}秒）")
    return note


def observe_task_energy(
    cfg: Settings, source_key: str, usable: dict[str, tuple[datetime, datetime]], cutoff: datetime,
    start_date: date, end_date: date, *, records: list[EquipmentRecord] | None = None,
) -> None:
    if records is None:
        state, message, level = 'source_failed', '任务能耗取数失败，仪表数据不可用', logging.ERROR
        missing = estimates = None
    else:
        compared = [row for row in records if row.task_id in usable and usable[row.task_id][1] <= cutoff]
        if not compared:
            return
        states = [status for row in compared for status in (row.gas_data_status, row.electricity_data_status)]
        valid = ('measured', 'estimated', 'interpolated')
        missing = sum(state not in valid for state in states)
        estimates = sum(state in ('estimated', 'interpolated') for state in states)
        if 'counter_reset' in states:
            state, message, level = 'counter_reset', '任务能耗受累计读数回退影响', logging.ERROR
        elif missing:
            state, message = 'missing_readings', '已结束任务缺少有效能耗读数'
            level = logging.ERROR if missing == len(states) else logging.WARNING
        elif len(compared) == len(usable):
            state, message, level = 'verified', '同范围任务能耗已重新完成取数和覆盖校验', logging.INFO
        else:
            return
    scope = sorted((str(task), start.isoformat(), end.isoformat()) for task, (start, end) in usable.items())
    data_quality(logger, 'ENERGY_TASK_DATA_QUALITY', message, scope=scope, level=level, state=state, line_id=cfg.device_id,
                 source_id=f'energy:{source_key}', stage='energy_tasks', period_start=start_date.isoformat(),
                 period_end=end_date.isoformat(), missing_count=missing, estimated_count=estimates)

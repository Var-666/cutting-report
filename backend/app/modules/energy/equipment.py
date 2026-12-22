from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from decimal import Decimal
from zlib import crc32

from app.models.domain import EquipmentRecord, to_primitive
from app.modules.reports.snapshot_repository import fingerprint
from app.modules.reports.closing_comparison import complete_sum


def equipment_analysis_source_version(task_report: Mapping) -> str:
    relevant = {
        key: task_report.get(key)
        for key in (
            "report_date",
            "period_start",
            "period_end",
            "records",
            "summary",
            "units",
            "equipment_scope",
            "energy_notice",
        )
    }
    data = to_primitive(relevant)
    data["records"] = sorted(data["records"], key=lambda row: row["task_id"])
    data["equipment_scope"] = sorted(data["equipment_scope"] or [])
    return fingerprint(data)


def sort_equipment_records(records: list[EquipmentRecord]) -> list[EquipmentRecord]:
    return sorted(
        records,
        key=lambda row: (
            row.production_time.isoformat() if row.production_time else "",
            row.task_id,
        ),
        reverse=True,
    )


def mock_energy(records: list[EquipmentRecord]) -> list[EquipmentRecord]:
    """Generate stable placeholder energy values until metering data is connected."""
    mocked: list[EquipmentRecord] = []
    for row in records:
        seed = crc32(str(row.task_id).encode("utf-8"))
        cut_length = row.cut_length or Decimal(0)
        work_hours = (row.work_time or Decimal(0)) / Decimal("3600")
        gas = (
            cut_length * Decimal("0.018")
            + work_hours * Decimal("5.4")
            + Decimal(seed % 13) / Decimal("20")
        ).quantize(Decimal("0.001"))
        electricity = (
            cut_length * Decimal("0.075")
            + work_hours * Decimal("12.8")
            + Decimal((seed // 13) % 17) / Decimal("20")
        ).quantize(Decimal("0.001"))
        mocked.append(
            replace(
                row,
                gas_consumption=gas,
                electricity_consumption=electricity,
                gas_data_status="mock",
                electricity_data_status="mock",
                energy_note="演示数据，不用于结算或考核",
            )
        )
    return mocked


def energy_coverage_percent(summary: dict) -> int:
    # Each task can match one electricity reading and one gas reading.
    channels = summary["task_count"] * 2
    matched = summary["electricity_record_count"] + summary["gas_record_count"]
    return int(matched * 100 / channels + 0.5) if channels else 0


def _per_work_hour(samples: Iterable[tuple[Decimal | None, Decimal | None]]) -> Decimal | None:
    consumption = seconds = Decimal(0)
    for value, work_time in samples:
        if value is not None and work_time is not None and work_time > 0:
            consumption += value
            seconds += work_time
    return consumption * 3600 / seconds if seconds else None


def summarize_equipment(
    records: list[EquipmentRecord], energy_data_mode: str = "unavailable"
) -> dict:
    gas_values = [row.gas_consumption for row in records if row.gas_consumption is not None]
    electricity_values = [row.electricity_consumption for row in records if row.electricity_consumption is not None]
    return {
        "task_count": len(records),
        "total_work_time": complete_sum((row.work_time for row in records), Decimal(0)),
        "total_gas_consumption": sum(gas_values, Decimal("0")) if gas_values else None,
        "total_electricity_consumption": sum(electricity_values, Decimal("0")) if electricity_values else None,
        "electricity_per_work_hour": _per_work_hour((row.electricity_consumption, row.work_time) for row in records),
        "gas_per_work_hour": _per_work_hour((row.gas_consumption, row.work_time) for row in records),
        "gas_record_count": len(gas_values),
        "electricity_record_count": len(electricity_values),
        "gas_missing_count": len(records) - len(gas_values),
        "electricity_missing_count": len(records) - len(electricity_values),
        "estimated_record_count": sum(
            row.gas_data_status in {"interpolated", "estimated"} or row.electricity_data_status in {"interpolated", "estimated"}
            for row in records
        ),
        "has_energy_data": bool(gas_values or electricity_values),
        "energy_data_mode": energy_data_mode,
    }

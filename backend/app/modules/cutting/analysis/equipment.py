"""Equipment report facts, task energy, coverage and quality context."""
from __future__ import annotations

from app.models.domain import EquipmentRecord, to_primitive
from app.modules.energy.equipment import summarize_equipment
from app.modules.cutting.analysis.tasks import project_distribution, work_time_outliers
from app.modules.cutting.statistics import task_period_totals
from app.modules.cutting.analysis.candidates import add_candidates
from app.modules.cutting.analysis.insights import task_insights, energy_insights
from app.modules.reports.closing_comparison import change_percent
from app.modules.reports.analysis.common import (
    change_label,
    format_duration,
    analysis_fact,
    format_number,
    analysis_table,
    task_comparisons,
)


def _equipment_task_rows(records: list[EquipmentRecord]) -> list[dict]:
    return [
        {
            "task_id": row.task_id,
            "equipment_id": row.equipment_id,
            "project_code": row.project_code,
            "ship_no": row.ship_no,
            "segment_name": row.segment_name,
            "production_time": row.production_time,
            "production_date": row.production_date,
            "work_time": row.work_time,
            "electricity_consumption": row.electricity_consumption,
            "gas_consumption": row.gas_consumption,
            "electricity_data_status": row.electricity_data_status,
            "gas_data_status": row.gas_data_status,
            **({"energy_note": row.energy_note} if "estimated" in {row.gas_data_status, row.electricity_data_status} else {}),
        }
        for row in records
    ]


def _equipment_breakdown(
    records: list[EquipmentRecord],
    *,
    dimension: str,
) -> list[dict]:
    buckets: dict[str, list[EquipmentRecord]] = {}
    for row in records:
        name = (row.equipment_id or "未标注设备") if dimension == "equipment" else (
            row.project_code or row.ship_no or "未标注工程"
        )
        buckets.setdefault(name, []).append(row)
    result = []
    for name, rows in sorted(buckets.items(), key=lambda item: (-len(item[1]), item[0])):
        summary = summarize_equipment(rows)
        result.append({
            f"{dimension}_name": name,
            "task_count": summary["task_count"],
            "work_time": summary["total_work_time"],
            "gas_consumption": summary["total_gas_consumption"],
            "electricity_consumption": summary["total_electricity_consumption"],
            "gas_record_count": summary["gas_record_count"],
            "electricity_record_count": summary["electricity_record_count"],
        })
    return to_primitive(result)


def build_context(
    report_date: str,
    records: list[EquipmentRecord],
    *,
    energy_connected: bool = True,
    equipment_summary: dict | None = None,
    energy_units: dict[str, str] | None = None,
    energy_notice: str = "",
    energy_summary_rows: list[dict] | None = None,
    comparison_records: list[EquipmentRecord] | None = None,
    comparison_date: str | None = None,
    year_ago_records: list[EquipmentRecord] | None = None,
    year_ago_date: str | None = None,
) -> dict:
    if equipment_summary is None:
        equipment_summary = summarize_equipment(records)
    energy_data_mode = equipment_summary["energy_data_mode"]
    energy_connected = energy_connected or energy_data_mode in {"metered", "partial", "mock"}
    current = task_period_totals(records, total_work_time=equipment_summary["total_work_time"])
    previous = task_period_totals(comparison_records) if comparison_records is not None else None
    total_work = equipment_summary["total_work_time"]
    total_cut = current["cut_length_m"]
    total_gas = equipment_summary["total_gas_consumption"]
    total_electricity = equipment_summary["total_electricity_consumption"]
    units = energy_units or ({"gas": "Nm³", "electricity": "kWh"} if energy_data_mode == "mock" else {"gas": "单位待确认", "electricity": "单位待确认"})
    gas_count = equipment_summary["gas_record_count"]
    electric_count = equipment_summary["electricity_record_count"]
    gas_estimates = sum(row.gas_data_status in {"interpolated", "estimated"} for row in records)
    electric_estimates = sum(row.electricity_data_status in {"interpolated", "estimated"} for row in records)
    overlap_count = sum(
        "overlap" in {row.gas_data_status, row.electricity_data_status}
        for row in records
    )
    invalid_interval_count = sum(
        "invalid_interval" in {row.gas_data_status, row.electricity_data_status}
        for row in records
    )
    sampling_issue_statuses = {
        "missing", "gap", "counter_reset", "invalid_reading", "unavailable"
    }
    sampling_issue_count = sum(
        bool(
            {row.gas_data_status, row.electricity_data_status}
            & sampling_issue_statuses
        )
        for row in records
    )

    def energy_fact(total, count, unit):
        if not count:
            return "缺失"
        return f"{format_number(total)} {unit}"
    projects = project_distribution(records)
    anomalies = work_time_outliers(records)
    comparison = task_comparisons(current, previous)
    previous_count = previous["task_count"] if previous else None
    task_change = comparison["task_change_percent"]
    year_ago_count = len(year_ago_records) if year_ago_records is not None else None
    year_change = change_percent(len(records), year_ago_count) if year_ago_count is not None else None
    quality_statuses = sampling_issue_statuses | {"overlap", "invalid_interval", "unconfigured", "unmapped"}
    quality_count = sum(
        row.gas_consumption is None
        or row.electricity_consumption is None
        or bool({row.gas_data_status, row.electricity_data_status} & quality_statuses)
        for row in records
    )
    energy_mode_label = {
        "metered": "实测",
        "partial": "实际仪表数据",
        "mock": "模拟",
        "unavailable": "不可用",
    }.get(energy_data_mode, "未知")

    def energy_source(channel: str, count: int) -> str:
        if not count:
            return f"无有效{channel}记录"
        coverage = "（仅汇总有记录的任务）" if energy_data_mode == "partial" and count < len(records) else ""
        return f"数据来源 {energy_mode_label}{coverage}"
    task_trend_evidence = [f"当前 {len(records)} 项"]
    if previous_count is not None:
        task_trend_evidence.append(
            f"{comparison_date or '上一可比周期'} {previous_count} 项；"
            f"任务数环比 {change_label(task_change)}"
        )
    else:
        task_trend_evidence.append("未取得上一可比周期数据，环比无法比较")
    if year_ago_count is not None:
        task_trend_evidence.append(
            f"{year_ago_date or '上年同期'} {year_ago_count} 项；"
            f"任务数同比 {change_label(year_change)}"
        )
    else:
        task_trend_evidence.append("未取得上年同期数据，同比无法比较")
    anomaly_details = (
        "、".join(
            f"任务 {item['task_id']} 工时 {format_duration(item['work_time'])}"
            for item in anomalies[:5]
        )
        if anomalies
        else "0 项"
    )
    facts = [
        analysis_fact(
            "F001",
            "任务总数",
            f"{len(records)} 项",
            f"设备报表周期 {report_date}；共 {len(records)} 项任务",
        ),
        analysis_fact(
            "F002",
            "总切割时长",
            format_duration(total_work),
            f"设备报表周期 {report_date}；任务切割时长合计 {format_duration(total_work)}",
        ),
        analysis_fact(
            "F003",
            "已匹配任务气耗",
            energy_fact(total_gas, gas_count, units["gas"]),
            f"{energy_source('气耗', gas_count)}；有气耗记录 {gas_count} 项，共 {len(records)} 项；已记录任务气耗合计 "
            f"{energy_fact(total_gas, gas_count, units['gas'])}；根据前后读数估算 {gas_estimates} 项",
        ),
        analysis_fact(
            "F004",
            "已匹配任务电耗",
            energy_fact(total_electricity, electric_count, units["electricity"]),
            f"{energy_source('电耗', electric_count)}；有电耗记录 {electric_count} 项，共 {len(records)} 项；已记录任务电耗合计 "
            f"{energy_fact(total_electricity, electric_count, units['electricity'])}；根据前后读数估算 {electric_estimates} 项",
        ),
        analysis_fact(
            "F005",
            "任务总数的可比周期变化",
            f"任务总数比上一周期{change_label(task_change)}",
            "；".join(task_trend_evidence),
        ),
        analysis_fact(
            "F006",
            "能耗数据待核对任务",
            f"{quality_count} 项",
            f"气耗或电耗缺失或异常的任务共 {quality_count} 项，同一任务只计一次；"
            f"有气耗记录 {gas_count}/{len(records)} 项，有电耗记录 {electric_count}/{len(records)} 项；"
            f"仪表记录时间重叠 {overlap_count} 项，仪表记录不完整 {sampling_issue_count} 项，"
            f"任务起止时间有问题 {invalid_interval_count} 项；另含未设置仪表或未关联设备的记录",
        ),
        analysis_fact('F013', '切割时间较长的任务', f'{len(anomalies)} 项切割时间较长',
              f'按本期切割时间分布筛选；最多展示 5 项：{anomaly_details}'),
    ]
    has_length = current["missing_length"] < len(records)
    if has_length and (not energy_connected or not (gas_count or electric_count)):
        facts.append(analysis_fact("F015", "切割长度", f"{format_number(total_cut)} 米", "本期有长度记录的设备任务"))
    context = {
        "energy_connected": energy_connected,
        "energy_units": units,
        "metric_values": {"F001": len(records), "F002": total_work,
                          "F003": total_gas, "F004": total_electricity,
                          "F015": total_cut if has_length else None},
        "facts": facts,
        "report_date": report_date,
        "tables": [
            analysis_table("任务能耗明细", _equipment_task_rows(records)),
            analysis_table("近12个月月度能耗汇总", energy_summary_rows or []),
        ],
        "task_count": len(records),
        "energy_data_mode": energy_data_mode,
        "energy_notice": energy_notice,
        "anomaly_count": len(anomalies),
        "quality_count": quality_count,
        "energy_coverage": {"gas": gas_count, "electricity": electric_count, "tasks": len(records)},
        "energy_estimates": {"gas": gas_estimates, "electricity": electric_estimates},
        "energy_quality": {
            "overlap": overlap_count,
            "sampling_issue": sampling_issue_count,
            "invalid_interval": invalid_interval_count,
        },
        "comparisons": {
            "comparison_date": comparison_date,
            **comparison,
            "year_ago_date": year_ago_date,
            "task_yoy_percent": round(year_change, 1) if year_change is not None else None,
        },
        "project_distribution": projects[:10],
        "energy_by_project": _equipment_breakdown(
            records, dimension="project"
        )[:10],
        "equipment_distribution": _equipment_breakdown(
            records, dimension="equipment"
        )[:10],
        "anomalies": anomalies,
    }
    add_candidates(context, 'equipment', records)
    if energy_connected:
        energy_insights(context, records)
    return task_insights(context, records, comparison_records, projects)

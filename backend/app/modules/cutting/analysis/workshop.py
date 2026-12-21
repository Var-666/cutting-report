"""Workshop report facts, task details and worker summaries."""
from __future__ import annotations

from app.models.domain import SummaryMetrics, WorkshopRecord, confirmation_rate
from app.modules.cutting.analysis.candidates import add_candidates
from app.modules.cutting.analysis.insights import task_insights
from app.modules.reports.closing_comparison import change_percent
from app.modules.reports.analysis.common import (
    format_duration,
    analysis_fact,
    format_number,
    analysis_table,
    task_comparisons,
)
from app.modules.cutting.analysis.tasks import project_distribution, work_time_outliers
from app.modules.cutting.statistics import build_worker_work_summaries, task_period_totals


def _workshop_task_rows(records: list[WorkshopRecord]) -> list[dict]:
    return [
        {
            "task_id": row.task_id,
            "project_code": row.project_code,
            "ship_no": row.ship_no,
            "segment_name": row.segment_name,
            "program_no": row.program_no,
            "cut_length": row.cut_length,
            "groove_length": row.groove_length,
            "work_time": row.work_time,
            "production_time": row.production_time,
            "production_date": row.production_date,
            "confirmed_by": row.confirmed_by,
            "confirmed_at": row.confirmed_at,
            "remark": row.remark,
        }
        for row in records
    ]


def _worker_summary_rows(records: list[WorkshopRecord]) -> list[dict]:
    return [
        {
            key: row.get(key)
            for key in (
                "company_no",
                "worker_name",
                "confirmed_task_count",
                "total_cut_length",
                "total_work_time_seconds",
                "work_time_share",
                "last_confirmed_at",
            )
        }
        for row in build_worker_work_summaries(records)
    ]


def build_context(
    report_date: str,
    records: list[WorkshopRecord],
    *,
    summary: SummaryMetrics | None = None,
    comparison_records: list[WorkshopRecord] | None = None,
    comparison_date: str | None = None,
    year_ago_records: list[WorkshopRecord] | None = None,
    year_ago_date: str | None = None,
) -> dict:
    confirmed = sum(1 for row in records if row.confirmed_by)
    current = task_period_totals(
        records, total_cut_length=summary.total_cut_length if summary else None,
        total_work_time=summary.total_work_time if summary else None,
    )
    previous = task_period_totals(comparison_records) if comparison_records is not None else None
    total_work = current["work_time_seconds"]
    total_cut = current["cut_length_m"]
    projects = project_distribution(records)
    anomalies = work_time_outliers(records)
    comparison = task_comparisons(current, previous)
    year_ago_count = len(year_ago_records) if year_ago_records is not None else None
    year_change = change_percent(len(records), year_ago_count) if year_ago_count is not None else None
    rate = confirmation_rate(confirmed, len(records))
    rate_text = f"{rate:.1f}%" if rate is not None else "暂无任务"
    unconfirmed = len(records) - confirmed
    pending_share = f"{unconfirmed / len(records) * 100:.1f}%" if records else None
    pending_label = f"待确认 {unconfirmed} 项" + (f"，占全部任务 {pending_share}" if pending_share is not None else '')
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
            f"车间报表周期 {report_date}；共 {len(records)} 项任务",
        ),
        analysis_fact(
            "F002",
            "总切割长度",
            f"{format_number(total_cut)} 米",
            f"车间报表周期 {report_date}；任务切割长度合计 {format_number(total_cut)} 米",
        ),
        analysis_fact(
            "F003",
            "总切割时长",
            format_duration(total_work),
            f"车间报表周期 {report_date}；任务切割时长合计 {format_duration(total_work)}",
        ),
        analysis_fact(
            "F004",
            "工人确认率",
            rate_text,
            f"已确认 {confirmed} 项；任务总数 {len(records)} 项；确认率 "
            + rate_text,
        ),
        analysis_fact(
            "F005",
            "待确认任务",
            pending_label,
            f'已确认 {confirmed} 项；{pending_label}；未确认仅表示人员与工时归属未登记。',
        ),
        analysis_fact(
            "F006",
            "切割时间较长的任务",
            f"{len(anomalies)} 项切割时间较长",
            f"按切割时间分布筛出的较长任务共 {len(anomalies)} 项，最多展示 5 项：{anomaly_details}",
        ),
    ]
    context = {
        "facts": facts,
        "metric_values": {"F001": len(records), "F002": total_cut, "F003": total_work,
                          "F004": rate,
                          "F005": unconfirmed if records else None},
        "report_date": report_date,
        "tables": [
            analysis_table("任务明细", _workshop_task_rows(records)),
            analysis_table("工人工时汇总", _worker_summary_rows(records)),
        ],
        "task_count": len(records),
        "confirmation_rate": rate,
        "unconfirmed_count": unconfirmed,
        "anomaly_count": len(anomalies),
        "comparisons": {
            "comparison_date": comparison_date,
            **comparison,
            "year_ago_date": year_ago_date,
            "task_yoy_percent": round(year_change, 1) if year_change is not None else None,
        },
        "project_distribution": projects[:10],
        "anomalies": anomalies,
    }
    add_candidates(context, 'workshop', records)
    return task_insights(context, records, comparison_records, projects)

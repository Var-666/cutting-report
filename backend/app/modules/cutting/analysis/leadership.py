"""Leadership report facts, comparisons and complete model input tables."""
from __future__ import annotations

import statistics

from app.models.domain import LeadershipReportResult, to_primitive
from app.modules.cutting.analysis.candidates import add_candidates
from app.modules.reports.analysis.insights import add_insight
from app.modules.reports.closing_comparison import change_percent
from app.modules.reports.analysis.common import (
    change_label,
    format_duration,
    analysis_fact,
    format_number,
    analysis_table,
    task_comparisons,
)


def build_context(report: LeadershipReportResult, monthly_records: list, task_records: list | None = None) -> dict:
    summary_rows = monthly_records
    current = report.current_month_total
    period_start, period_end = report.period_start, report.period_end
    range_mode = period_start is not None and period_end is not None
    previous = report.comparison_total
    comparison_start, comparison_end = report.comparison_start, report.comparison_end
    year_ago_tasks = None if range_mode else report.year_ago_to_date_task_count
    period_label = (
        f"{period_start.isoformat()} 至 {period_end.isoformat()}"
        if period_start is not None and period_end is not None
        else report.report_month.isoformat()[:7]
    )
    period_name = "区间" if range_mode else "当月"
    comparison = task_comparisons(to_primitive(current), to_primitive(previous))
    month_change = comparison["task_change_percent"]
    year_change = change_percent(current.task_count, year_ago_tasks)
    length_month_change = comparison["cut_length_change_percent"]
    projects = to_primitive(report.project_distribution[:10])
    daily_counts = [item.task_count for item in report.daily_records]
    daily_anomalies: list[dict] = []
    daily_threshold: float | None = None
    if len(daily_counts) >= 5:
        average = statistics.mean(daily_counts)
        deviation = statistics.pstdev(daily_counts)
        daily_threshold = average + 1.5 * deviation
        daily_anomalies = [
            {
                "date": item.period_start.isoformat(),
                "task_count": item.task_count,
                "threshold": round(daily_threshold, 1),
            }
            for item in report.daily_records
            if deviation > 0 and item.task_count > daily_threshold
        ]
    previous_label = (
        f"{comparison_start.isoformat()} 至 {comparison_end.isoformat()}"
        if comparison_start and comparison_end
        else "上一对比周期"
    )
    project_value = (
        f"{'工程号未填写' if projects[0]['project_name'] == '未标注工程' else '任务最多工程'} "
        f"{projects[0]['task_count']} 项，占本期任务 {projects[0]['task_count'] / current.task_count * 100:.1f}%"
        if projects and current.task_count
        else "暂无工程数据"
    )
    anomaly_value = (
        f"{len(daily_anomalies)} 天"
        if len(daily_counts) >= 5
        else "记录太少，暂无法判断"
    )
    anomaly_source = (
        f"每日任务数参考值 {daily_threshold:.1f} 项；任务较多的日期 "
        + (
            "、".join(
                f"{item['date']} {item['task_count']} 项"
                for item in daily_anomalies
            )
            if daily_anomalies
            else "0 天"
        )
        if daily_threshold is not None
        else f"当前仅 {len(daily_counts)} 天有任务记录，少于 5 天，暂无法判断哪些日期任务较多"
    )
    facts = [
        analysis_fact(
            "F001",
            f"{period_name}任务数",
            f"{current.task_count} 项",
            f"报表周期 {period_label}；{period_name}汇总任务 {current.task_count} 项",
        ),
        analysis_fact(
            "F002",
            f"{period_name}切割长度",
            f"{format_number(current.cut_length_m)} 米",
            f"报表周期 {period_label}；{period_name}汇总切割长度 {format_number(current.cut_length_m)} 米",
        ),
        analysis_fact(
            "F003",
            f"{period_name}切割时长",
            format_duration(current.work_time_seconds),
            f"报表周期 {period_label}；{period_name}汇总切割时长 {format_duration(current.work_time_seconds)}",
        ),
        analysis_fact(
            "F004",
            "任务数比上一周期",
            change_label(month_change),
            (
                f"当前 {current.task_count} 项；{previous_label} "
                f"{previous.task_count if previous else 0} 项；任务数比上一可比周期 {change_label(month_change)}；"
                f"切割长度比上一可比周期 {change_label(length_month_change)}"
                if previous
                else "未取得上一可比周期数据，任务数和切割长度均无法比较"
            ),
        ),
        analysis_fact(
            "F005",
            "任务数比去年同期",
            change_label(year_change),
            (
                f"当前 {current.task_count} 项；上年同期 "
                f"{year_ago_tasks} 项；任务数同比 {change_label(year_change)}"
                if year_ago_tasks is not None
                else "未取得上年同期数据，任务数无法同比"
            ),
        ),
        analysis_fact(
            "F006",
            "工程信息缺口与日分布" if projects and projects[0]['project_name'] == '未标注工程' else "工程任务集中度与日分布",
            f"{project_value}，任务较多的日期 {anomaly_value}",
            f"{'工程信息缺口' if projects and projects[0]['project_name'] == '未标注工程' else '任务最多工程'}：{project_value}；{anomaly_source}",
        ),
    ]
    facts.extend([
        analysis_fact("F007", f"{period_name}坡口长度", f"{format_number(current.groove_length_m)} 米", f"报表周期 {period_label}；坡口长度合计"),
        analysis_fact("F008", "上一可比周期的生产汇总",
              f"切割长度 {format_number(previous.cut_length_m)} 米；坡口长度 {format_number(previous.groove_length_m)} 米；切割时长 {format_duration(previous.work_time_seconds)}" if previous else "无法比较",
              previous_label if previous else "未取得明确可比周期数据"),
    ])
    context = {
        "metric_values": {"F001": current.task_count, "F002": current.cut_length_m,
                          "F003": current.work_time_seconds, "F007": current.groove_length_m},
        "current_task_count": current.task_count,
        "distribution_coverage": {"project_groups": len(report.project_distribution), "shown": len(projects)},
        "data_quality": ["每日分布仅反映有记录的生产日；无记录日期不推断为停机。"],
        "facts": facts,
        "report_month": period_label,
        "tables": [
            analysis_table("区间每日明细", to_primitive(report.daily_records)),
            analysis_table(
                "近12个月月度汇总",
                to_primitive(summary_rows),
            ),
        ],
        "comparisons": {
            **comparison,
            "comparison_date": f"{comparison_start.isoformat()} 至 {comparison_end.isoformat()}" if comparison_start and comparison_end else None,
            "task_yoy_percent": round(year_change, 1) if year_change is not None else None,
        },
        "project_distribution": projects,
        "anomalies": daily_anomalies,
        "daily_sample_count": len(daily_counts),
    }
    for period, row in (("本期", current), ("上期", previous)):
        if row is None:
            continue
        for name, count in (("切割长度", row.missing_cut_length_count), ("坡口长度", row.missing_groove_length_count)):
            if count:
                context["data_quality"].append(
                    f"{period}{name}缺测 {count} 项，累计仅含已记录值，不作{name}对比。"
                )
    add_candidates(context, 'leadership', task_records)
    active = [r for r in report.daily_records if r.task_count]
    lengths = [(r.cut_length_m, r.period_start) for r in active
               if r.cut_length_m is not None and not r.missing_cut_length_count]
    if lengths and len(lengths) == len(active):
        peak, peak_date = max(lengths, key=lambda item: item[0])
        mean = sum(length for length, _ in lengths) / len(lengths)
        add_insight(context, 'C_daily', 'F048', '生产日分布',
                    f'{len(active)} 天有任务记录，日均切割 {format_number(mean)} 米。'
                    f'{peak_date} 切割 {format_number(peak)} 米，为本期最高。')
    if projects and projects[0]['project_name'] != '未标注工程' and current.task_count and current.cut_length_m:
        top = projects[0]
        share = f"{top['project_name']} 占任务数的 {top['task_count'] / current.task_count:.1%}"
        if top["cut_length_m"] is None:
            share += "，该工程切割长度缺测，无法计算长度占比。"
        else:
            label = "已记录切割长度" if current.missing_cut_length_count else "切割长度"
            share += f"，占{label}的 {top['cut_length_m'] / float(current.cut_length_m):.1%}。"
        add_insight(context, 'C_project', 'F049', '工程工作量', share)
    measured = current.task_count - current.missing_groove_length_count
    if measured > 0 and current.groove_length_m is not None:
        coverage = f"按有记录的 {measured} 项任务计算，" if current.missing_groove_length_count else ""
        add_insight(context, 'C_groove', 'F050', '坡口工作量',
                    f'本期坡口长度 {format_number(current.groove_length_m)} 米，{coverage}'
                    f'平均每项任务 {format_number(current.groove_length_m / measured)} 米。')
    return context

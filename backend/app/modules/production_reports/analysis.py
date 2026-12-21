"""Cross-line production facts, task evidence and analysis scope."""
from __future__ import annotations

from collections import Counter

from app.models.domain import AnalysisResult
from app.modules.reports.analysis.brief import period_scope
from app.modules.reports.analysis.common import format_duration, analysis_fact, analysis_table
from app.modules.reports.analysis.engine import AnalysisEngine, report_analysis_operation
from app.modules.reports.analysis.profiles import TOTALS
from app.modules.reports.closing_comparison import Window


@report_analysis_operation("workshop", allow_history=lambda options: options.get("production_facts") is None)
def analyze_comprehensive(
    engine: AnalysisEngine, report_date: str, issues: list[dict], *, business_window: Window,
    cache_filters: dict, production_facts: list[tuple[str, str]] | None = None,
    production_version: str | None = None, totals: dict | None = None,
    _reuse_key: str | None = None,
) -> AnalysisResult:
    scope = period_scope("workshop", report_date)
    lines = [*cache_filters["comprehensive"], *cache_filters.get("welding", ())]
    scope.update(analysis_focus="production_comprehensive" if production_facts is not None else "task_anomalies",
                 brief_style="production_columns" if production_facts is not None else "diagnostic",
                 window_start=business_window[0].isoformat(), window_end=business_window[1].isoformat(),
                 comprehensive_device_ids=[line["id"] for line in lines])
    scope.update(device_id=cache_filters.get("device", engine.settings.device_id), line_name=(
        production_facts[0][0] if cache_filters.get("device") and production_facts else "生产综合报表"))
    counts = Counter(reason for issue in issues for reason in issue["reasons"])
    devices = Counter(issue["device"] for issue in issues)
    breakdown = "，".join(f"{reason} {count} 项" for reason, count in counts.items())
    facts = [analysis_fact("F020", "待核查任务", f"共 {len(issues)} 项" + (f"，{breakdown}" if breakdown else ""),
                   "仅统计本次查询区间；同一任务可以命中多项规则。")]
    if devices:
        facts.append(analysis_fact("F021", "涉及设备", "，".join(f"{name} {count} 项" for name, count in devices.items()),
                           "按设备统计待核查任务。"))
        patterns = Counter((issue["device"], tuple(issue["reasons"])) for issue in issues)
        facts.append(analysis_fact("F022", "各设备异常组合", "。".join(
            f"{name} {count} 项：{'、'.join(reasons)}" for (name, reasons), count in patterns.items()),
            "每项为一条任务，同组规则在同一任务上出现。"))
    references = [
        {"kind": "task", "id": f"{row['device_id']}:{row['task_id']}", "device_id": row["device_id"],
         "task_id": row["task_id"], "label": row["device"],
         "production_date": row["time"].date().isoformat() if row["time"] else None}
        for row in issues
    ]
    candidate_id = "C_task_quality"
    context = {
        "scope": scope, "facts": facts, "metric_values": {"F020": len(issues)},
        "candidates": [{
            "id": candidate_id, "category": "data_quality", "title": "本期异常任务",
            "required": True, "priority": 4, "evidence_ids": [fact["id"] for fact in facts],
            "reference_count": len(references),
            "boundary": "只解释已命中的异常规则及可核查影响。不要估计停机、延误或故障原因。",
        }] if issues else [],
        "tables": [analysis_table("异常任务样本", [
            {"task_id": ref["id"], "device": row["device"], "time": row["time"],
             "reasons": row["reasons"], "cut_length": row["cut_length"],
             "groove_length": row["groove_length"], "work_time": row["work_time"],
             **({"weld_length_m": row.get("weld_length"), "impact": row["impact"]}
                if production_facts is not None else {})}
            for row, ref in zip(issues, references, strict=True)
        ])],
        "_references": {candidate_id: references} if issues else {},
        "data_quality": ["这些是待核查的任务记录，缺少停机、延误时长和现场故障原因的数据。"],
    }
    for key, metric in TOTALS:
        if not totals or totals.get(metric.id) is None:
            continue
        value = totals[metric.id]
        context["metric_values"][key] = value
        if metric.id == "work_time":
            label = format_duration(value)
        elif metric.aggregation == "count":
            label = f"{value} {metric.unit}"
        else:
            label = f"{value:,.2f} {metric.unit}"
        facts.append(analysis_fact(key, metric.label, label, "本期综合报表汇总"))
    if production_facts:
        figures = [analysis_fact(f"F{100 + index}", name, value, "本期报表汇总")
                   for index, (name, value) in enumerate(production_facts)]
        facts.extend(figures)
        context["candidates"].append({
            "id": "C_production", "category": "production", "title": "本期生产与同期比较",
            "required": False, "priority": 3, "evidence_ids": [fact["id"] for fact in figures],
            "reference_count": 0, "boundary": "仅引用本次报表指标和已给出的同期比较。",
        })
        context["_references"]["C_production"] = []
    return engine.analyze_context(report_type="workshop", report_date=report_date, context=context, force=False,
                         reuse_key=_reuse_key, record_source_version=False, ongoing_until=business_window[1],
                         source_data_version=production_version)

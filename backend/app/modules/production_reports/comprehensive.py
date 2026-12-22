"""Prepare the multi-device report for a frozen automation query window."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime, time, timedelta
from decimal import Decimal
from math import ceil
from typing import Protocol
from zoneinfo import ZoneInfo

from app.config import Settings
from app.core.sql_capacity import sql_identity
from app.models.domain import AnalysisResult, EquipmentRecord, QueryBundle, WorkshopRecord, to_primitive
from app.modules.cutting.service import QueryService
from app.modules.energy.periods import LABELS, EnergyPeriodService
from app.modules.cutting.statistics import measured_task, task_quality_issues
from app.modules.production_reports.analysis import analyze_comprehensive
from app.modules.reports.analysis.engine import AnalysisEngine
from app.modules.reports.closing_comparison import Window, comparison_column, complete_sum, partial_sum
from app.modules.reports.periods import period_label
from app.modules.reports.generation.common import (
    PreparedReport, report_analysis_payload, report_meta,
)
from app.modules.reports.snapshot_repository import fingerprint
from app.modules.welding.production_report import read_production_welding
from app.modules.welding.service import WeldingService

TREND_COLORS = ("#0963FD", "#0B940D", "#8D61FA", "#BF6008", "#008390", "#BA397C")


class DeviceReportSource(Protocol):
    settings: Settings
    query_service: QueryService
    energy_period_service: EnergyPeriodService


def comparison_windows(window: Window) -> list[tuple[str, str, Window, Window, Window]]:
    """Compare equal elapsed periods and keep the actual week/month totals visible."""
    start, end = window
    days = 2 if end - start > timedelta(days=1) else 1
    offset = timedelta(days=days)
    day = end - timedelta(microseconds=1)
    week_start = datetime.combine(day.date() - timedelta(days=day.weekday()), time.min, end.tzinfo)
    month_start = datetime.combine(day.date().replace(day=1), time.min, end.tzinfo)
    prior_month = (month_start - timedelta(days=1)).replace(day=1)
    prior_month_end = min(prior_month + (end - month_start), month_start)
    paired_month_end = month_start + (prior_month_end - prior_month)
    week = timedelta(days=7)
    return [
        ("日对比" if days == 1 else "时段对比", "较前日同期" if days == 1 else "较前两日同期",
         window, (start - offset, end - offset), window),
        ("本周累计", "较上周同期", (week_start, end), (week_start - week, end - week), (week_start, end)),
        ("本月累计", "较上月同等时长" if paired_month_end < end else "较上月同期",
         (month_start, end), (prior_month, prior_month_end), (month_start, paired_month_end)),
    ]


CompletedTask = tuple[datetime, WorkshopRecord, EquipmentRecord]


def _cut_totals(tasks: list[CompletedTask]) -> tuple[Decimal | None, Decimal | None]:
    values = [row.cut_length for _, row, _ in tasks]
    return partial_sum(values, Decimal(0)), complete_sum(values, Decimal(0))


def _completed_tasks(bundle: QueryBundle, source_zone: ZoneInfo, zone: ZoneInfo) -> list[CompletedTask]:
    tasks = []
    for row, equipment in zip(bundle.workshop_records, bundle.equipment_records, strict=True):
        stamp = equipment.production_end_time
        if stamp is not None and row.task_id:
            local = stamp if stamp.tzinfo else stamp.replace(tzinfo=source_zone)
            tasks.append((local.astimezone(zone), row, equipment))
    return tasks


def _in_window(tasks: list[CompletedTask], window: Window) -> list[CompletedTask]:
    unique: dict[str, CompletedTask] = {}
    for entry in tasks:
        stamp, row, _ = entry
        if window[0] <= stamp < window[1]:
            unique.setdefault(row.task_id, entry)
    return list(unique.values())


def _trend_labels(window: Window, step: timedelta) -> list[str]:
    start, end = window
    label_format = "%m-%d %H:%M" if end - start > timedelta(days=1) else "%H:%M"
    starts = (start + index * step for index in range(ceil((end - start) / step)))
    return [f"{stamp:{label_format}}–{min(stamp + step, end):{label_format}}" for stamp in starts]


def _device_sources(parameters: dict, available: Mapping[str, DeviceReportSource]) -> list[DeviceReportSource]:
    sources = []
    for scope in parameters["comprehensive_devices"]:
        source = available.get(scope["id"])
        if source is None or (scope["source"], scope["machine"], scope["timezone"]) != (
            source.settings.source_fingerprint, source.settings.report_machine_no, source.settings.timezone,
        ):
            raise ValueError(f"综合报表设备已停用或来源已变更：{scope['id']}")
        sources.append(source)
    return sources


def prepare_report(
    job: dict, *, settings: Settings, devices: Mapping[str, DeviceReportSource],
    analysis_service: AnalysisEngine, ensure_active: Callable[[], None],
    update_status: Callable[[str, str], None], analyze: Callable[..., AnalysisResult],
    welding_services: Mapping[str, WeldingService] | None = None,
) -> PreparedReport:
    parameters = job["parameters"]
    zone = ZoneInfo(parameters["comprehensive_timezone"])
    start = datetime.fromisoformat(parameters["query_start"]).astimezone(zone)
    end = datetime.fromisoformat(parameters["query_end"]).astimezone(zone)
    window = start, end
    if end <= start or end > datetime.now(zone):
        raise ValueError("综合报表查询区间尚未截止或无效")
    sources = _device_sources(parameters, devices)
    update_status("querying", "正在查询各设备的生产和能耗数据")
    comparisons = comparison_windows(window)
    history_start = min(span[0] for _, _, current, prior, paired in comparisons for span in (current, prior, paired))
    step = timedelta(hours=4 if end - start > timedelta(days=1) else 2)
    labels = _trend_labels(window, step)
    production = parameters.get("production_layout", False)

    cards, issues, series, updates = [], [], [], []
    total_tasks = 0
    for index, source in enumerate(sources):
        ensure_active()
        cfg = source.settings
        source_zone = ZoneInfo(cfg.timezone)
        with sql_identity(cfg.device_id):
            bundle = source.query_service.fetch_workshop_window(window, include_equipment=True)
            raw_tasks = _in_window(_completed_tasks(bundle, source_zone, zone), window)
            tasks = [(stamp, measured_task(row), equipment) for stamp, row, equipment in raw_tasks]
            cut, cut_complete = _cut_totals(tasks)
            work = complete_sum((row.work_time for _, row, _ in tasks), Decimal(0))
            ensure_active()
            historical = source.query_service.fetch_workshop_window((history_start, start), include_equipment=True)
            history = tasks + [(stamp, measured_task(row), equipment)
                               for stamp, row, equipment in _completed_tasks(historical, source_zone, zone)]
            lengths = {window: (cut, cut_complete)}
            columns = []
            for label, baseline, current, prior, paired in comparisons:
                for span in (current, prior, paired):
                    if span not in lengths:
                        ensure_active()
                        lengths[span] = _cut_totals(_in_window(history, span))
                columns.append(comparison_column(label, baseline, current, prior,
                    {"cut_length_m": lengths[current][0]}, {"cut_length_m": lengths[prior][1]},
                    comparable=paired, comparable_totals={"cut_length_m": lengths[paired][1]}))
            ensure_active()
            last_day = (end - timedelta(microseconds=1)).astimezone(source_zone).date()
            energy = source.energy_period_service.get_task_range(
                start.astimezone(source_zone).date(), last_day, [record for _, _, record in tasks],
            )
        energy_by_task = {record.task_id: to_primitive(record) for record in energy["records"]}
        task_details = []
        for stamp, row, _ in sorted(raw_tasks, key=lambda entry: entry[0], reverse=True):
            started = row.production_time
            if started is not None:
                started = (started if started.tzinfo else started.replace(tzinfo=source_zone)).astimezone(zone)
            task_details.append({
                "task": row, "start": started, "end": stamp, "energy": energy_by_task.get(row.task_id, {}),
            })
        total_tasks += len(tasks)
        counts = [0] * len(labels)
        completed_at = {}
        for stamp, row, _ in tasks:
            counts[(stamp - start) // step] += 1
            completed_at[row.task_id] = stamp
        device_issues = []
        for row, reasons, impact in task_quality_issues([row for _, row, _ in tasks]):
            device_issues.append({
                "device_id": cfg.device_id, "device": cfg.device_name, "task_id": row.task_id,
                "program": row.program_no, "time": completed_at.get(row.task_id), "reasons": reasons, "impact": impact,
                "work_time": row.work_time, "cut_length": row.cut_length, "groove_length": row.groove_length,
            })
        issues.extend(device_issues)
        cards.append({
            "id": cfg.device_id, "name": cfg.device_name, "tasks": task_details,
            "cut": cut, "groove": partial_sum((row.groove_length for _, row, _ in tasks), Decimal(0)),
            "work_time": work, "task_count": len(tasks),
            "energy": to_primitive(energy["summary"]), "energy_units": energy["units"], "comparisons": columns,
            "energy_connected": cfg.energy_connected,
            "issues": device_issues,
        })
        if bundle.data_updated_at is not None:
            stamp = bundle.data_updated_at
            updates.append((stamp if stamp.tzinfo else stamp.replace(tzinfo=source_zone)).astimezone(zone))
        color = TREND_COLORS[index % len(TREND_COLORS)]
        line = {
            "name": cfg.device_name, "type": "line", "data": counts, "smooth": 0.3,
            "smoothMonotone": "x", "showSymbol": True, "symbol": "emptyCircle", "symbolSize": 7,
            "itemStyle": {"color": color}, "lineStyle": {"width": 2},
        }
        if index == 0:
            line["areaStyle"] = {"color": {"type": "linear", "x": 0, "y": 0, "x2": 0, "y2": 1,
                "colorStops": [{"offset": 0, "color": "#BBD5FC"}, {"offset": 1, "color": "rgba(187,213,252,0.05)"}]}}
        series.append(line)

    welding = []
    if production:
        for scope in parameters["comprehensive_welding"]:
            ensure_active()
            service = (welding_services or {}).get(scope["id"])
            if service is None or service.source_identity() != scope["source"]:
                raise ValueError(f"综合报表焊接产线已停用或来源已变更：{scope['id']}")
            welding.append(read_production_welding(service, window, comparisons, step, settings.report_max_detail_rows))
        issues.extend(item for card in welding for item in card["issues"])
        for card in cards + welding:
            card["issues"].sort(key=lambda item: (len(item["reasons"]), item["time"] or start), reverse=True)

    issues.sort(key=lambda item: (len(item["reasons"]), item["time"] or start), reverse=True)
    welding_summary = {
        "length": sum(card["length"] for card in welding),
        "hours": sum(card["hours"] for card in welding),
        "parts": sum(card["parts"] for card in welding),
        "waiting": (sum(card["waiting"] for card in welding)
                    if welding and all(card["waiting"] is not None for card in welding) else None),
    }

    # An idle device contributes no measurement, even though its own card shows zero.
    active_cards = [card for card in cards if card["task_count"]]
    total_cut = partial_sum((card["cut"] for card in active_cards), Decimal(0))
    total_groove = partial_sum((card["groove"] for card in active_cards), Decimal(0))
    total_work = complete_sum((card["work_time"] for card in cards), Decimal(0))
    totals = {}
    if cards:
        totals.update(task_count=total_tasks, cut_length=total_cut, work_time=total_work)
    if welding:
        totals.update(job_count=sum(card["task_count"] for card in welding),
                      weld_length=welding_summary["length"], working_hours=welding_summary["hours"])
    kwargs = {
        "business_window": window,
        "cache_filters": {"comprehensive": parameters["comprehensive_devices"]},
    }
    period = period_label(start.date(), (end - timedelta(microseconds=1)).date())
    update_status("analyzing", "正在分析异常任务")
    data_version = None
    if production:
        data_version = fingerprint(to_primitive({
            "window": window, "devices": cards, "welding": welding,
            "sources": [parameters["comprehensive_devices"], parameters["comprehensive_welding"]],
        }))
        kwargs["cache_filters"]["welding"] = parameters["comprehensive_welding"]
        kwargs["cache_filters"]["production_layout"] = True
        facts = []
        for device in cards + welding:
            if "jobs" in device:
                values = f'{device["length"]:,.2f} 米，{device["task_count"]} 项，{device["parts"]} 件'
                values += f'，用时 {device["hours"]:,.2f} 小时'
                waiting = device["waiting"]
                values += '，等待时长待核实' if waiting is None else f'，等待 {waiting:,.2f} 设备小时'
                trend = device["trend_lengths"]
                peak = max(range(len(trend)), key=trend.__getitem__)
                if trend[peak] > 0:
                    values += f'，焊接长度最多的时段 {labels[peak]}，{trend[peak]:,.2f} 米'
                own_totals = dict(job_count=device["task_count"], weld_length=device["length"], working_hours=device["hours"])
                metric = "weld_length_m"
                entries = [(job["end"], job["length"]) for job in device["jobs"]]
            else:
                length = f'{device["cut"]:,.2f} 米' if device["cut"] is not None else "切割长度不完整"
                if device["cut"] is not None and device["comparisons"][0]["comparable_totals"]["cut_length_m"] is None:
                    length = f"已记录 {length}，部分切割长度缺测"
                duration = f'{device["work_time"]:,.0f} 秒' if device["work_time"] is not None else "不完整"
                values = f'{length}，{device["task_count"]} 项，工时 {duration}'
                entries = [(task["end"], task["task"].cut_length) for task in device["tasks"]]
                for channel, name in (("electricity", "电耗"), ("gas", "气耗")) if device["energy_connected"] else ():
                    coverage = device["energy"][channel + "_record_count"]
                    values += f'，{name}已匹配 {coverage}/{device["task_count"]} 项'
                own_totals = dict(task_count=device["task_count"], cut_length=device["cut"], work_time=device["work_time"])
                metric = "cut_length_m"
            comparison = device["comparisons"][0]
            if comparison["comparable_totals"][metric] is not None:
                day_length = sum((value for stamp, value in entries if 7 <= stamp.hour < 17 and value is not None), Decimal(0))
                night_length = Decimal(str(comparison["totals"][metric])) - day_length
                values += f'，按结束时间白班 {day_length:,.2f} 米，夜班 {night_length:,.2f} 米'
            change = comparison["changes"][metric]
            if change is not None:
                delta = comparison["comparable_totals"][metric] - comparison["previous_totals"][metric]
                values += f'，{comparison["comparison_label"]}长度 {change}（{delta:+,.2f} 米）'
            fact = (device["name"], values)
            facts.append(fact)
            own_kwargs = {**kwargs, "cache_filters": {**kwargs["cache_filters"], "device": device["id"]}}
            own = analyze(lambda: analyze_comprehensive(
                analysis_service, period, device["issues"], production_facts=[fact], totals=own_totals, production_version=data_version, **own_kwargs,
            ))
            device["analysis"] = report_analysis_payload(own, data_version=data_version)
        analysis = analyze(lambda: analyze_comprehensive(
            analysis_service, period, issues, production_facts=facts, totals=totals, production_version=data_version, **kwargs,
        ))
    else:
        analysis = analyze(lambda: analyze_comprehensive(analysis_service, period, issues, totals=totals, **kwargs),
                           cached=lambda: analysis_service.cached_analysis("workshop", period, **kwargs))
    ensure_active()
    generated_at = datetime.now(zone)
    meta = report_meta(settings, job=job, report_type="workshop", generated_at=generated_at,
                       data_updated_at=max(updates, default=None))
    meta["title"] = "生产综合报表"
    counts_by_device = Counter((item["device_id"], item["device"]) for item in issues)
    devices_in_report = [
        *((card["id"], card["name"]) for card in cards),
        *((card["id"], name) for card in welding for name in (card["equipment"] or [card["name"]])),
    ]
    review_counts = [
        {"name": name, "count": counts_by_device[key, name]}
        for key, name in dict.fromkeys(devices_in_report + list(counts_by_device))
    ]
    return PreparedReport(
        report={
            "meta": meta, "comprehensive": True, "window": window,
            "devices": cards, "issues": issues[:settings.report_max_detail_rows], "issue_count": len(issues),
            "energy_status_labels": {
                **LABELS,
                "interpolated": "根据相邻实测读数插值",
                "estimated": "边界读数不完整，按有效时段的平均用量补齐",
                "not_connected": "未接入计量",
            },
            "summary": {"task_count": total_tasks, "cut": total_cut, "groove": total_groove, "work_time": total_work},
            "trend": {"labels": labels, "series": series},
            "analysis": report_analysis_payload(analysis, data_version=data_version),
            "data_version": data_version,
            "production_layout": production, "welding": welding,
            "welding_summary": welding_summary, "review_counts": review_counts,
        },
        generated_at=generated_at, task_count=total_tasks, analysis_status=analysis.status,
    )

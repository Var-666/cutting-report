"""Shared report periods, metadata and the prepared report contract."""
from __future__ import annotations

import calendar
import json
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import Settings
from app.modules.reports.periods import recent_twelve_month_start
from app.modules.reports.snapshot_repository import fingerprint
from app.models.domain import AnalysisResult, to_primitive


def report_analysis_payload(analysis: AnalysisResult | dict | None, *, data_version: str | None = None) -> dict | None:
    result = to_primitive(analysis)
    if result and (result.get('cache_note') or (data_version and result.get('data_version') != data_version)):
        return to_primitive(AnalysisResult(status='unavailable', mode='unavailable',
            overview='历史分析与本次导出统计不匹配，未纳入本次报表。', features='', alerts='', suggestions=''))
    return result


@dataclass(frozen=True)
class PreparedReport:
    report: dict
    generated_at: datetime
    task_count: int
    analysis_status: str


REPORT_TITLES = {
    "leadership": "切割生产领导月报",
    "workshop": "切割生产车间日报",
    "equipment": "切割生产设备报表",
}


CHART_TYPES = {"bar", "line", "area", "bar_line"}


def cutting_report_identity(settings: Settings) -> str:
    return fingerprint((settings.device_id, settings.source_fingerprint, settings.effective_data_source_mode,
                        settings.report_machine_no, settings.timezone))


def job_parameters(job: dict) -> dict:
    value = json.loads(job["parameters_json"])
    if not isinstance(value, dict):
        raise ValueError("报表参数必须是对象")
    if job["report_type"] != "workshop":
        return value

    production = value.get("production_layout", False)
    if not isinstance(production, bool) or production != ("comprehensive_welding" in value):
        raise ValueError("综合报表版式与焊接范围不一致")
    if production and not isinstance(value["comprehensive_welding"], list):
        raise ValueError("综合报表焊接范围无效")

    comprehensive = production or "comprehensive_devices" in value or "comprehensive_timezone" in value
    if comprehensive:
        devices = value.get("comprehensive_devices")
        if not isinstance(devices, list) or not devices or not value.get("comprehensive_timezone"):
            raise ValueError("综合报表缺少设备或时区")
    has_window = comprehensive or "query_start" in value or "query_end" in value
    if has_window and not (value.get("query_start") and value.get("query_end")):
        raise ValueError("报表查询区间不完整")
    return value


def job_chart_type(job: dict) -> str:
    value = str(job["parameters"].get("chart_type") or "bar_line")
    return value if value in CHART_TYPES else "bar_line"


def job_period(job: dict) -> tuple[date, date]:
    start = date.fromisoformat(job.get("period_start") or job["report_date"])
    end = date.fromisoformat(job.get("period_end") or job.get("period_start") or job["report_date"])
    if job.get("report_type") == "leadership" and not is_range_job(job):
        start = start.replace(day=1)
        end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    return start, end


def is_range_job(job: dict) -> bool:
    return bool(job.get("period_start") and job.get("period_end"))


def report_reference_at(job: dict, timezone: str) -> datetime:
    created_at = job.get("created_at")
    return datetime.fromisoformat(str(created_at)) if created_at else datetime.now(ZoneInfo(timezone))


def recent_twelve_month_period(job: dict, fallback_end: date) -> tuple[date, date]:
    """Return the independent monthly-summary window used by report exports."""
    raw_end = job["parameters"].get("summary_period_end")
    end = date.fromisoformat(raw_end) if raw_end is not None else fallback_end
    return recent_twelve_month_start(end), end


def report_meta(
    settings: Settings,
    *,
    job: dict,
    report_type: str,
    generated_at: datetime,
    data_updated_at: datetime | None,
    title: str | None = None,
) -> dict:
    start, end = job_period(job)
    period_start, period_end = start.isoformat(), end.isoformat()
    custom_period = is_range_job(job)
    resolved_title = title or REPORT_TITLES.get(report_type, report_type)
    if custom_period:
        resolved_title = {
            "leadership": "切割生产领导报表",
            "workshop": "切割生产车间报表",
            "equipment": "切割生产设备报表",
        }.get(report_type, resolved_title)
    return {
        "report_id": job["report_id"],
        "report_type": report_type,
        "title": resolved_title,
        "report_date": job["report_date"],
        "period_start": period_start,
        "period_end": period_end,
        "custom_period": custom_period,
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "system_version": settings.app_version,
        "data_updated_at": data_updated_at.isoformat(timespec="seconds")
        if data_updated_at
        else None,
    }

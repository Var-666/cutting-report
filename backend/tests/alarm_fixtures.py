from __future__ import annotations

from zoneinfo import ZoneInfo

from app.modules.alarms.reports import AlarmReportService
from app.modules.reports.pdf import PdfService
from tests.line_fixtures import cutting_settings

TZ = ZoneInfo("Asia/Shanghai")


def alarm_reporter(root):
    return AlarmReportService(cutting_settings(project_root=root), PdfService())


def alarm(
    source_id: int,
    *,
    remove_time: str | None = None,
    description: str = "切割头高度异常",
    start_time: str = "2026-09-09 09:00:00",
    alarm_code: int = 3102,
) -> dict:
    return {
        "alarm_info_id": source_id,
        "machine_no": "20kw切割机",
        "start_time": start_time,
        "remove_time": remove_time,
        "alarm_desc": description,
        "alarm_code": alarm_code,
        "alarm_class": "故障",
        "alarm_type": "CUTTER",
    }


def incident() -> dict:
    return {
        "incident_id": "incident-1",
        "machine_no": "20kw切割机",
        "alarm_type": "CUTTER",
        "alarm_code": "3102",
        "alarm_class": "故障",
        "alarm_desc": "切割头高度异常",
        "severity": "high",
        "status": "open",
        "first_start_time": "2026-09-09 09:00:00",
        "first_seen_at": "2026-09-09 09:00:00",
        "latest_remove_time": None,
    }

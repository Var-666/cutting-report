from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.modules.alarms.monitoring import AlarmMonitorService
from app.modules.alarms.reports import AlarmReportService
from app.modules.alarms.repository import AlarmRepository
from app.modules.reports.pdf import PdfService
from tests.line_fixtures import cutting_settings

TZ = ZoneInfo("Asia/Shanghai")


def alarm_repository(database):
    repository = AlarmRepository(database, source_name="production")
    repository.initialize()
    return repository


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


NOW = datetime(2026, 9, 30, 9, tzinfo=TZ)
START = "2026-09-01 00:00:00"


def monitor(repository, source, batch_size=100, retention_days=30):
    return AlarmMonitorService(SimpleNamespace(alarm_retention_days=retention_days, alarm_monitor_batch_size=batch_size,
        alarm_monitor_start_at=START, alarm_report_enabled=True, alarm_reopen_debounce_minutes=10), repository, source,
        SimpleNamespace(analyze=lambda _: {"facts": [], "overall_risk": "warning"}),
        SimpleNamespace(render=lambda **_: dict(html_relative_path="alarms/a.html",
            pdf_relative_path="alarms/a.pdf", pdf_filename="a.pdf", file_size=1, sha256="a")))

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from psycopg import Error as PostgresError

from app.core.operations_logging import event
from app.core.sql_capacity import sql_identity
from app.config import Settings
from app.modules.automation.contracts import PRODUCTION_LAYOUT_RUN
from app.modules.automation.repository import AutomationRepository
from app.modules.reports.generation.common import cutting_report_identity
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.closing_comparison import Window
from app.database.unit_of_work import UnitOfWork
from app.models.domain import ReportFilter
from app.modules.automation.delivery import DeliveryService
from app.modules.automation.email import EmailService
from app.modules.automation.runtime import StaticAutomationSettings
from app.modules.welding.shift_readings import BOUNDARY_GRACE, is_shift_window

if TYPE_CHECKING:
    from app.runtime.configuration_operations import AutomationSnapshots, DatabaseSnapshots
    from app.modules.cutting.runtime import DeviceRuntime
    from app.runtime.production_lines import ProductionLineRuntime


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.automation_service')
REPORT_NAMES = {
    "leadership": "领导报表",
    "workshop": "车间报表",
    "equipment": "设备报表",
}


def next_run_at(schedule: dict, after: datetime) -> datetime:
    hour, minute = (int(part) for part in schedule["run_time"].split(":"))
    target_time = time(hour, minute)
    frequency = schedule["frequency"]
    if frequency == "daily":
        candidate = datetime.combine(after.date(), target_time, tzinfo=after.tzinfo)
        return candidate if candidate > after else candidate + timedelta(days=1)
    if frequency == "weekly":
        target_weekday = int(schedule["weekday"])
        days = (target_weekday - after.isoweekday()) % 7
        candidate = datetime.combine(
            after.date() + timedelta(days=days), target_time, tzinfo=after.tzinfo
        )
        return candidate if candidate > after else candidate + timedelta(days=7)

    day = min(int(schedule["month_day"]), 28)
    candidate = datetime.combine(
        after.date().replace(day=day), target_time, tzinfo=after.tzinfo
    )
    if candidate > after:
        return candidate
    year = after.year + (1 if after.month == 12 else 0)
    month = 1 if after.month == 12 else after.month + 1
    return datetime.combine(date(year, month, day), target_time, tzinfo=after.tzinfo)


def query_window_for(schedule: dict, anchor: datetime) -> Window | None:
    window = schedule.get("query_window")
    if window is None:
        return None
    start = datetime.combine(anchor.date() + timedelta(days=window["start_day"]),
                             time.fromisoformat(window["start_time"]), anchor.tzinfo)
    end = datetime.combine(anchor.date() + timedelta(days=window["end_day"]),
                           time.fromisoformat(window["end_time"]), anchor.tzinfo)
    if end > anchor:
        start, end = start - timedelta(days=1), end - timedelta(days=1)
    return start, end


def report_date_for(schedule: dict, scheduled_for: datetime, *, window: Window | None = None) -> date:
    if window is not None:
        return (window[1] - timedelta(microseconds=1)).date()
    period = schedule["report_period"]
    if period in ("current_day", "custom_time"):
        return scheduled_for.date()
    if period == "previous_day":
        return scheduled_for.date() - timedelta(days=1)
    current_month = scheduled_for.date().replace(day=1)
    if period == "current_month":
        return current_month
    previous_last = current_month - timedelta(days=1)
    return previous_last.replace(day=1)


class AutomationService:
    def __init__(
        self,
        settings: Settings,
        repository: AutomationRepository,
        metadata: MetadataRepository,
        email_service: EmailService,
        runtime: AutomationSnapshots | None = None,
        *,
        line_services: dict[str, ProductionLineRuntime] | None = None,
        database_runtime: DatabaseSnapshots | None = None,
    ) -> None:
        if repository.database is not metadata.database:
            raise ValueError("自动化仓储与元数据仓储必须使用同一个 PostgreSQL 连接池")
        self.settings = settings
        self.repository = repository
        self.metadata = metadata
        self.runtime = runtime or StaticAutomationSettings(settings)
        self.delivery = DeliveryService(settings, repository.deliveries, email_service, self.runtime)
        self.database = metadata.database
        self.line_services = line_services if line_services is not None else {}
        self.database_runtime = database_runtime

    def enrich_schedule(self, data: dict[str, Any], now: datetime) -> dict[str, Any]:
        value = dict(data)
        value["next_run_at"] = next_run_at(value, now).isoformat(timespec="seconds")
        return value

    def set_schedule_enabled(self, schedule_id: str, enabled: bool, now: datetime) -> dict | None:
        with UnitOfWork(self.database, self.settings.timezone) as unit:
            schedule = unit.automation.get_schedule(schedule_id, for_update=True)
            if schedule is None or schedule["enabled"] == enabled:
                return schedule
            next_run = next_run_at(schedule, now).isoformat(timespec="seconds") if enabled else schedule["next_run_at"]
            return unit.automation.set_schedule_enabled(
                schedule_id, enabled, next_run_at=next_run, now=now.isoformat(timespec="seconds"),
            )

    def _report_scope(self, schedule: dict) -> dict | None:
        lines = self.database_runtime.snapshot().lines if self.database_runtime else self.line_services
        line = lines.get(schedule["device_id"])
        if line is None or not line.config.enabled or line.pipeline is None:
            return None
        window = schedule.get("query_window")
        if not window:
            return {"source_fingerprint": cutting_report_identity(line.settings)}

        scope: dict = {
            "comprehensive_timezone": self.settings.timezone,
            "comprehensive_devices": [
                {"id": key, "source": device.settings.source_fingerprint,
                 "machine": device.settings.report_machine_no, "timezone": device.settings.timezone}
                for key, device in lines.items()
                if device.config.enabled and device.config.type == "cutting" and device.pipeline is not None
            ],
        }
        if window.get("layout") == "production":
            scope["production_layout"] = True
            scope["comprehensive_welding"] = [
                {"id": key, "source": provider.source_identity()}
                for key, device in lines.items()
                if device.config.enabled and device.config.type == "welding"
                and (provider := device.report_provider) is not None
            ]
        return scope

    def _reserve_run(self, schedule: dict, now: datetime, *, manual: bool) -> dict | None:
        anchor = now if manual else datetime.fromisoformat(schedule["next_run_at"]).astimezone(ZoneInfo(self.settings.timezone))
        window = query_window_for(schedule, anchor)
        return self.repository.reserve_run(
            schedule,
            report_scope=self._report_scope(schedule),
            scheduled_for=now.isoformat(timespec="microseconds") if manual else schedule["next_run_at"],
            report_date=report_date_for(schedule, anchor, window=window).isoformat(),
            query_start=window[0].isoformat() if window else None,
            query_end=window[1].isoformat() if window else None,
            trigger_type="manual" if manual else "scheduled",
            now=now.isoformat(timespec="seconds"),
            next_run_at=None if manual else next_run_at(schedule, anchor).isoformat(timespec="seconds"),
        )

    def process_due_schedules(self, now: datetime) -> int:
        runtime_settings, _ = self.runtime.snapshot()
        if not runtime_settings.automation_enabled:
            return 0
        count = 0
        for schedule in self.repository.due_schedules(now.isoformat(timespec="seconds")):
            try:
                run = self._reserve_run(schedule, now, manual=False)
                if run and self._create_report_job(run, now):
                    count += 1
            except (PostgresError, OSError, ValueError) as exc:
                event(logger, logging.ERROR, '自动计划入队失败', error_code='AUTOMATION_SCHEDULE_FAILED',
                      resource_id=schedule['schedule_id'], line_id=schedule.get('device_id'), stage='scheduling',
                      error_type=type(exc).__name__)
        return count

    def run_now(self, schedule_id: str, now: datetime) -> dict | None:
        schedule = self.repository.get_schedule(schedule_id)
        if schedule is None:
            return None
        return self._reserve_run(schedule, now, manual=True)

    def run_progress(self, run_id: str) -> dict | None:
        run = self.repository.get_run(run_id)
        if run is None or run['status'] == 'cancelled' or not run["report_id"]:
            return run
        delivery = self.repository.deliveries.delivery_for_report(run["report_id"])
        if delivery is not None:
            return {**run, "status": "email_pending" if delivery["status"] == "pending" else delivery["status"],
                    "last_error": delivery["last_error"]}
        job = self.metadata.get_job(run['report_id'])
        if job and job['status'] == 'pending' and job.get('ai_status') == 'waiting':
            return {**run, 'status': 'analysis_wait', 'last_error': None}
        return run

    def cancel_run(self, run_id: str, now: datetime) -> dict | None:
        return self.repository.cancel_manual_run(run_id, now=now.isoformat(timespec='seconds'))

    def _create_report_job(self, run: dict, now: datetime) -> bool:
        try:
            lines = self.database_runtime.snapshot().lines if self.database_runtime else self.line_services
            line = lines.get(run["device_id"])
            if line is None or not line.config.enabled or line.pipeline is None:
                raise ValueError("计划产线未启用或不支持自动化报表")
            query_start, query_end = run.get("query_start"), run.get("query_end")
            production_layout = run["report_type"] == PRODUCTION_LAYOUT_RUN
            if production_layout and not (query_start and query_end):
                raise ValueError("切割与焊接新版式缺少查询区间")
            period_start = period_end = None
            scope = run["report_scope"]
            if scope is None:
                raise ValueError("自动化报表未记录来源，请重新提交")
            if query_start and query_end:
                window = datetime.fromisoformat(query_start), datetime.fromisoformat(query_end)
                period_start = window[0].date().isoformat()
                period_end = (window[1] - timedelta(microseconds=1)).date().isoformat()
                if (production_layout and scope["comprehensive_welding"] and is_shift_window(window)
                        and timedelta(0) <= now - window[1] <= BOUNDARY_GRACE):
                    # Keep the reserved run queued while the Consumer reads the ending counter.
                    return False
            elif scope["source_fingerprint"] != cutting_report_identity(line.settings):
                raise ValueError("自动化报表来源已变化，请重新提交")
            elif run["report_type"] == "workshop":
                self._ensure_workshop_report(run, now, line.cutting())
            report_id = f"rpt_{now:%Y%m%d_%H%M%S}_{uuid4().hex[:6]}"
            with UnitOfWork(self.database, self.settings.timezone, device_id=run["device_id"], scope_machine_no=line.settings.report_machine_no) as unit:
                current = unit.automation.get_run(run["run_id"], for_update=True)
                if current is None or current["report_id"] or current["status"] != "queued":
                    return False
                unit.metadata.create_job(
                    report_id=report_id,
                    report_date=run["report_date"],
                    project_code=None,
                    ship_no=None,
                    request_id=f"automation:{run['run_id']}",
                    created_at=now.isoformat(timespec="seconds"),
                    report_type="workshop" if production_layout else run["report_type"],
                    period_start=period_start,
                    period_end=period_end,
                    parameters={
                        "chart_type": run["chart_type"],
                        "automation_run_id": run["run_id"],
                        **({"query_start": query_start, "query_end": query_end} if period_start else {}),
                        **scope,
                    },
                )
                unit.automation.attach_report(
                    run["run_id"], report_id, now=now.isoformat(timespec="seconds")
                )
            return True
        except Exception as exc:
            logger.exception("scheduled report enqueue failed")
            with UnitOfWork(self.database, self.settings.timezone) as unit:
                current = unit.automation.get_run(run["run_id"], for_update=True)
                if current and not current["report_id"] and current["status"] == "queued":
                    unit.automation.mark_run(
                        run["run_id"], "failed", now=now.isoformat(timespec="seconds"), error=str(exc)
                    )
            return False

    def reconcile_runs(self, now: datetime) -> int:
        """Resume only persisted gaps; never recreate jobs or redeliver mail."""
        recovered = 0
        for item in self.repository.incomplete_runs():
            try:
                if item["report_id"] is None:
                    run = self.repository.get_run(item["run_id"])
                    if run and self._create_report_job(run, now):
                        recovered += 1
                elif item["report_status"] == "completed":
                    self.report_completed(item["report_id"], now)
                    recovered += 1
                elif item["report_status"] == "failed":
                    self.report_failed(item["report_id"], item["error_message"] or "报表生成失败", now)
                    recovered += 1
            except (PostgresError, OSError, ValueError) as exc:
                event(logger, logging.ERROR, '自动计划恢复失败', error_code='AUTOMATION_RECOVERY_FAILED',
                      run_id=item['run_id'], report_id=item['report_id'], stage='recovery', error_type=type(exc).__name__)
        return recovered

    def _ensure_workshop_report(self, run: dict, now: datetime, device: DeviceRuntime) -> None:
        report_date = run["report_date"]
        cfg = device.settings
        query = device.query_service
        workshop = device.workshop
        with sql_identity(device.settings.device_id):
            bundle = query.fetch_workshop_data(
                ReportFilter(report_date=date.fromisoformat(report_date))
            )
        user = {
            "user_id": run["created_by_id"],
            "display_name": run["created_by_name"],
        }
        workshop.sync_daily_report(
            report_date=report_date,
            source_mode=cfg.effective_data_source_mode,
            records=bundle.workshop_records,
            user=user,
            now=now.isoformat(timespec="seconds"),
            scope_machine_no=cfg.report_machine_no,
        )

    def report_completed(self, report_id: str, now: datetime) -> None:
        run = self.repository.deliveries.delivery_for_report(report_id)
        if run is not None:
            return
        values = self.repository.get_run_for_report(report_id)
        if values is None:
            return
        subject = values["subject_template"]
        replacements = {
            "{report_name}": values["schedule_name"],
            "{report_type}": ("生产综合报表" if values["report_type"] in ("workshop", PRODUCTION_LAYOUT_RUN) and values.get("query_start")
                              else REPORT_NAMES.get(values["report_type"], values["report_type"])),
            "{report_date}": values["report_date"],
        }
        for key, replacement in replacements.items():
            subject = subject.replace(key, replacement)
        self.repository.deliveries.enqueue_delivery(
            report_id, subject=subject[:200], now=now.isoformat(timespec="seconds")
        )

    def report_failed(self, report_id: str, error: str, now: datetime) -> None:
        run = self.repository.get_run_for_report(report_id)
        if run:
            self.repository.mark_run(
                run["run_id"], "failed", now=now.isoformat(timespec="seconds"), error=error
            )

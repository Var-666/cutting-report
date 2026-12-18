from collections.abc import Callable
from typing import TYPE_CHECKING

from psycopg import Error as PostgresError

from app.database.postgres import PostgresDatabase
from app.modules.alarms.analysis import incident_duration
from app.modules.alarms.report_repository import AlarmScope, report_activity, report_page
from app.modules.alarms.repository import incident_page
from app.modules.alarms.source import alarm_time

if TYPE_CHECKING:
    from app.modules.cutting.runtime import DeviceRuntime


class AlarmCenterUnavailable(RuntimeError):
    pass


def monitor_status(device: "DeviceRuntime", worker_status: Callable[[], dict]) -> dict:
    worker = device.alarm_worker
    thread = worker.thread
    settings = device.settings
    return {
        **device.alarm_repository.get_sync_state(),
        "enabled": settings.alarm_monitor_enabled,
        "machine_nos": list(settings.alarm_monitor_machine_nos),
        "monitor_start_at": settings.alarm_monitor_start_at,
        "interval_seconds": settings.alarm_monitor_interval_seconds,
        "reopen_debounce_minutes": settings.alarm_reopen_debounce_minutes,
        "worker_running": (worker.enabled and worker_status().get("state") in {"running", "stalled"}
                           if thread is None else thread.is_alive()),
    }


def read_center(
    database: PostgresDatabase,
    devices: list["DeviceRuntime"],
    worker_status: Callable[[], dict],
    status: str | None,
    severity: str | None,
    incident_number: int,
    report_number: int,
    size: int,
) -> dict:
    scopes, monitors = [], []
    for device in devices:
        cfg = device.settings
        repository = device.alarm_repository
        monitor = dict(device_id=cfg.device_id, name=cfg.device_name)
        try:
            state = monitor_status(device, worker_status)
        except (PostgresError, OSError):
            monitors.append(dict(monitor, status=None))
            continue
        monitors.append(dict(monitor, status=state))
        scopes.append(AlarmScope(cfg.device_id, repository.machine_no, repository.source_name, cfg.alarm_monitor_start_at))

    if not scopes:
        raise AlarmCenterUnavailable
    with database.connect(repeatable_read=True) as connection:
        incidents = incident_page(connection, scopes, status, severity, incident_number, size)
        reports = report_page(connection, scopes, report_number, size)
        latest, generating = report_activity(connection, scopes)
    for item in incidents["items"]:
        item["closed_duration_seconds"] = None
        if item["status"] == "closed":
            item["closed_duration_seconds"] = incident_duration(
                alarm_time(item["first_start_time"]), alarm_time(item["latest_remove_time"])
            )
    return dict(monitors=monitors, incidents=incidents, reports=reports, latest_model_report=latest, generating=generating)

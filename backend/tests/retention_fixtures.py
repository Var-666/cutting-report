from __future__ import annotations
from datetime import datetime
from zoneinfo import ZoneInfo
from app.config import Settings
from app.modules.alarms.repository import AlarmRepository
from app.modules.automation.repository import AutomationRepository
from app.modules.cutting.dispatch_repository import DispatchRepository
from app.database.downloads import DownloadRepository
from app.modules.reports.repository import MetadataRepository
from app.database.retention import RetentionRepository
from app.database.users import UserRepository
from app.modules.cutting.workshop_repository import WorkshopReportRepository


settings = Settings()


TZ = ZoneInfo("Asia/Shanghai")


OLD = "2025-01-01T08:00:00+08:00"


RECENT = "2026-09-20T08:00:00+08:00"


NOW = datetime(2026, 9, 21, 8, 0, tzinfo=TZ)


def _repositories(state_database, tmp_path):
    database = state_database
    workshop = WorkshopReportRepository(database, scope_machine_no='Cutter01')
    metadata = MetadataRepository(database, device_id='Cutter01')
    automation = AutomationRepository(database)
    alarms = AlarmRepository(database, source_name="production")
    dispatches = DispatchRepository(database)
    downloads = DownloadRepository(database)
    retention = RetentionRepository(database)
    alarms.initialize()
    dispatches.initialize()
    admin = UserRepository(database).create_user(
        username="retention-admin",
        display_name="保留策略管理员",
        password="correct-horse-battery-staple",
        role="admin",
        now=OLD,
    )
    return (
        database,
        workshop,
        metadata,
        automation,
        alarms,
        dispatches,
        downloads,
        retention,
        admin,
    )


def _alarm(source_id: int, *, closed: bool) -> dict:
    return {
        "alarm_info_id": source_id,
        "machine_no": "20kw切割机",
        "start_time": OLD,
        "remove_time": OLD if closed else None,
        "alarm_desc": f"测试告警 {source_id}",
        "alarm_code": source_id,
        "alarm_class": "故障",
        "alarm_type": "CUTTER",
    }


def seed_workshop_history(database, admin):
    with database.connect() as connection:
        for report_id, report_date, task_id, generated_at in (
            ("workshop-old", "2025-01-01", "task-old", OLD),
            ("workshop-recent", "2026-09-20", "task-recent", RECENT),
        ):
            connection.execute(
                "\n                INSERT INTO workshop_reports (\n                    report_id, report_date, source_mode, scope_machine_no,\n                    item_count, generated_by_id, generated_by_name,\n                    generated_at, created_at\n                ) VALUES (%s, %s, 'database', 'Cutter01', 1, %s, %s, %s, %s)\n                ",
                (
                    report_id,
                    report_date,
                    admin["user_id"],
                    admin["display_name"],
                    generated_at,
                    generated_at,
                ),
            )
            connection.execute(
                '\n                INSERT INTO workshop_report_items (\n                    report_item_id, report_id, task_id, ordinal\n                ) VALUES (%s, %s, %s, 1)\n                ',
                (f"item-{task_id}", report_id, task_id),
            )
            connection.execute(
                "\n                INSERT INTO workshop_confirmations (\n                    task_id, report_id, worker_id, worker_name,\n                    confirmed_at, created_at, updated_at, scope_machine_no\n                ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'Cutter01')\n                ",
                (
                    task_id,
                    report_id,
                    admin["user_id"],
                    admin["display_name"],
                    generated_at,
                    generated_at,
                    generated_at,
                ),
            )
        connection.execute(
            """
            INSERT INTO workshop_report_items (
                report_item_id, report_id, task_id, ordinal
            ) VALUES ('item-task-shared-old', 'workshop-old', 'task-shared', 2),
                     ('item-task-shared-recent', 'workshop-recent', 'task-shared', 2)
            """
        )
        connection.execute(
            """
            UPDATE workshop_reports SET item_count = 2
            WHERE report_id IN ('workshop-old', 'workshop-recent')
            """
        )
        connection.execute(
            "\n            INSERT INTO workshop_confirmations (\n                task_id, report_id, worker_id, worker_name,\n                confirmed_at, created_at, updated_at, scope_machine_no\n            ) VALUES ('task-shared', 'workshop-old', %s, %s, %s, %s, %s, 'Cutter01')\n            ",
            (admin["user_id"], admin["display_name"], OLD, OLD, OLD),
        )

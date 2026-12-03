from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import logging

from psycopg import Error as PostgresError

from app.config import Settings
from app.core.operations_logging import event
from app.database.unit_of_work import UnitOfWork
from app.modules.reports.repository import MetadataRepository


def complete_report_archive(
    *, settings: Settings, metadata: MetadataRepository, logger: logging.Logger,
    report_id: str, task_count: int, generated_at: datetime, analysis_status: str,
    file_info: dict, ensure_active: Callable[[], None],
) -> None:
    try:
        ensure_active()
        with UnitOfWork(metadata.database, settings.timezone) as unit:
            assert unit.connection is not None
            scoped_metadata = MetadataRepository(metadata.database, connection=unit.connection, device_id=settings.device_id)
            scoped_metadata.save_report(
                report_id=report_id,
                task_count=task_count,
                generated_at=generated_at.isoformat(timespec="seconds"),
                system_version=settings.app_version,
                **file_info,
            )
            scoped_metadata.update_status(
                report_id,
                "completed",
                "报告生成成功",
                ai_status=analysis_status,
                finished_at=generated_at.isoformat(timespec="seconds"),
            )
    except Exception:
        # The commit reply can be lost. Remove the attempt file only after
        # PostgreSQL confirms it was never published.
        try:
            published = metadata.get_job(report_id)
            if published and published.get("relative_path") == file_info["relative_path"]:
                if published["status"] == "completed" and published.get("sha256") == file_info["sha256"]:
                    return
            else:
                (settings.reports_dir / file_info["relative_path"]).unlink(missing_ok=True)
        except (PostgresError, OSError) as cleanup:
            event(logger, logging.WARNING, '归档结果待核对', error_code='REPORT_ARCHIVE_UNCERTAIN',
                  report_id=report_id, line_id=settings.device_id, stage='archiving', error_type=type(cleanup).__name__)
        raise

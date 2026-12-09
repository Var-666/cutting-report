from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, cast

from app.config import Settings, settings_for_line
from app.database.mysql import MySqlClient
from app.database.source_registry import DatabaseSourceRegistry
from app.device_config import ProductionLineInstance
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.snapshot_repository import fingerprint
from app.modules.welding.pipeline import WeldingReportPipeline
from app.modules.welding.repository import WeldingRepository
from app.modules.welding.service import WeldingService
from app.modules.welding.shift_readings import capture_shift_reading, schedule_shift_readings
from app.runtime.production_lines import ProductionLineRuntime, TaskSourceUnavailable

if TYPE_CHECKING:
    from app.database.coordination import CoordinationRepository
    from app.database.postgres import PostgresDatabase
    from app.modules.reports.snapshot_repository import ReportSnapshotRepository
    from app.runtime.production_lines import BackgroundSchedule


class WeldingBackgroundTasks:
    def __init__(self, service: WeldingService) -> None:
        self.service = service

    def schedule_background(self, scheduler: BackgroundSchedule, now: datetime) -> None:
        schedule_shift_readings(scheduler, self.service, now)

    def handle_background(self, kind: str, payload: dict) -> None:
        if kind == 'analysis_welding':
            self.service.refresh_analysis(date.fromisoformat(payload['date']))
        elif kind == 'welding_shift_counter':
            if payload['scope'] != self.service.source_identity():
                raise TaskSourceUnavailable('焊接换班读数来源已变化')
            capture_shift_reading(self.service, datetime.fromisoformat(payload['at']), closing=payload['closing'])
        else:
            raise ValueError('产线不支持此后台任务')


def build_welding_line(
    settings: Settings,
    line: ProductionLineInstance,
    sources: DatabaseSourceRegistry,
    _ship_names,
    _previous,
    *,
    database: PostgresDatabase,
    report_snapshots: ReportSnapshotRepository,
    coordination: CoordinationRepository,
) -> ProductionLineRuntime:
    cfg = settings_for_line(settings, line, sources.fingerprint(line.source_key))
    scope = fingerprint((cfg.weld_db_timezone, line.device_nos))
    analyses = MetadataRepository(database, device_id=line.id,
        analysis_scope=f'welding:{line.id}:{cfg.source_fingerprint}:{scope}')
    client = cast(MySqlClient, sources.client(line.source_key))
    service = WeldingService(cfg, WeldingRepository(client, device_nos=line.device_nos),
                             snapshots=report_snapshots, coordination=coordination, analyses=analyses)
    return ProductionLineRuntime(line, service, background=WeldingBackgroundTasks(service),
                                 welding_pipeline=WeldingReportPipeline(service, analyses))

"""One instance catalog and typed services; business implementations retain their own APIs."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol, cast
from datetime import datetime
from app.config import Settings

from app.device_config import PROFILE_LINE, ProductionLineCatalog, ProductionLineInstance

if TYPE_CHECKING:
    from app.runtime.database import DatabaseServices
    from app.modules.reports.provider import ProductionReportProvider, ReportExportTarget
    from app.modules.cutting.runtime import DeviceRuntime
    from app.modules.cutting.pipeline import ReportPipeline
    from app.modules.welding.pipeline import WeldingReportPipeline
    from app.database.coordination import CoordinationRepository


LINE_TYPES = {
    'cutting': {'type_name': '切割', 'home_path': '/admin/cutting/home',
                'capabilities': ['reports', 'alarms', 'dispatch', 'settings']},
    'welding': {'type_name': '焊接', 'home_path': '/admin/welding/reports',
                'capabilities': ['reports', 'analysis', 'settings']},
    'profile_cutting': {'type_name': '型材切割', 'home_path': '/admin/profile-cutting/reports',
                        'capabilities': ['reports', 'analysis']},
}

class ProductionLineService(Protocol):
    settings: Settings

    @property
    def report_provider(self) -> ProductionReportProvider[Any] | None: ...


class TaskSourceUnavailable(RuntimeError):
    """A queued task cannot be used with the current source."""


class LineBackgroundTasks(Protocol):
    def schedule_background(self, scheduler: BackgroundSchedule, now: datetime) -> None: ...
    def handle_background(self, kind: str, payload: dict) -> None: ...


class LineBackgroundLifecycle(Protocol):
    def start_background(self) -> None: ...
    def recover_background(self) -> None: ...
    def flush_background_results(self) -> None: ...


class BackgroundSchedule(Protocol):
    repository: CoordinationRepository

    def schedule(self, kind: str, line_id: str, payload: dict | Callable[[], dict], interval: float, *, source: str = "") -> None: ...
    def enqueue_once(self, kind: str, line_id: str, payload: dict, *, key: str) -> None: ...


@dataclass(frozen=True)
class ProductionLineRuntime:
    config: ProductionLineInstance
    service: ProductionLineService
    background: LineBackgroundTasks | None = None
    pipeline: ReportPipeline | None = None
    welding_pipeline: WeldingReportPipeline | None = None
    background_lifecycle: LineBackgroundLifecycle | None = None

    @property
    def settings(self) -> Settings:
        return self.service.settings

    @property
    def report_provider(self) -> ProductionReportProvider[Any] | None:
        return self.service.report_provider

    @property
    def export_target(self) -> ReportExportTarget | None:
        return self.welding_pipeline or self.pipeline

    def cutting(self) -> DeviceRuntime:
        if self.config.type != "cutting":
            raise ValueError("当前产线不支持切割业务")
        return cast("DeviceRuntime", self.service)


def registered_lines(context: DatabaseServices) -> list[dict]:
    return catalog_items(context.catalog)


def catalog_items(catalog: ProductionLineCatalog) -> list[dict]:
    items = []
    lines = catalog.lines
    if not any(line.type == 'profile_cutting' or line.id.casefold() == PROFILE_LINE.id for line in lines):
        lines = (*lines, PROFILE_LINE)
    for line in lines:
        definition = LINE_TYPES[line.type]
        # 型材入口默认启用，另行返回取数所需的连接参数是否齐全。
        profile = line.type == 'profile_cutting'
        items.append({"id": line.id, "name": line.name, "type": line.type, "enabled": profile or line.enabled,
            "source_configured": line.enabled if profile else None,
            "source_key": line.source_key, "device_id": line.device_id,
            "production_line_id": line.production_line_id, "machine_no": line.machine_no,
            "energy_connected": line.energy is not None, "alarm_start_at": line.alarm.start_at if line.alarm else None,
            **definition})
    return items


def resolve_line_service(context: DatabaseServices, line_id: str) -> ProductionLineService:
    line = context.catalog.get(line_id)
    if not line.enabled:
        raise ValueError("产线已停用")
    return context.lines[line_id].service

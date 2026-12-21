"""Publish database service snapshots without changing operations already in flight."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.config import Settings
from app.device_config import ProductionLineCatalog, ProductionLineInstance, load_line_catalog
from app.runtime.production_lines import ProductionLineRuntime
from app.modules.reports.cache_policy import REPORT_CACHE_FIELDS
from app.database.source_registry import SOURCE_CONFIGS, DatabaseSourceRegistry, SourceConflict

if TYPE_CHECKING:
    from app.runtime.application import ApplicationRuntime
    from app.modules.dispatch.service import CuttingDispatchService
    from app.services.file_download_service import FileDownloadService
    from app.modules.auth.worker import WorkerAuthService
    from app.modules.reports.provider import ProductionReportProvider


@dataclass(frozen=True)
class DatabaseServices:
    """One published service graph, retained by operations already in flight."""
    settings: Settings
    catalog: ProductionLineCatalog
    lines: dict[str, ProductionLineRuntime]
    worker_auth: WorkerAuthService
    file_downloads: FileDownloadService
    cutting_dispatch: CuttingDispatchService
    database_sources: DatabaseSourceRegistry = field(default_factory=DatabaseSourceRegistry)
    shared_reports: dict[str, ProductionReportProvider] = field(default_factory=dict)


DATABASE_FIELDS = {'data_source_mode', 'worker_database_auth_enabled', 'file_database_enabled', 'magic_box_enabled',
                   'database_sources_json', 'production_lines_json', 'worker_source_key', 'file_source_key', 'dispatch_source_key',
                   'report_background_refresh_seconds', 'llm_model', 'magic_box', 'alarm_report_enabled'}
DATABASE_FIELDS.update(REPORT_CACHE_FIELDS.values())


PROFILE_LINE = ProductionLineInstance(
    id='profile-cutting', name='型材切割', type='profile_cutting',
    source_key='profile-cutting-production', enabled=False,
)


def configured_line_catalog(settings: Settings) -> ProductionLineCatalog:
    catalog = load_line_catalog(settings.production_lines_json)
    sources = {item.id: item for item in SOURCE_CONFIGS.validate_json(settings.database_sources_json)}
    # 型材报表随绑定的数据源接入，无需单独启用产线。保留现场已有的产线标识。
    lines = tuple(
        line.model_copy(update={'enabled': sources[line.source_key].enabled})
        if line.type == 'profile_cutting' and line.source_key in sources else line
        for line in catalog.lines
    )
    source = sources.get(PROFILE_LINE.source_key)
    if (source and source.engine == 'sqlserver' and source.database.casefold() == 'sc_ods_xingcai'
            and not any(line.id.casefold() == PROFILE_LINE.id or
                        (line.type == 'profile_cutting' and line.source_key == source.id) for line in lines)):
        lines = (*lines, PROFILE_LINE.model_copy(update={'enabled': source.enabled}))
    return catalog.model_copy(update={'lines': lines})


def admin_line_catalog(settings: Settings) -> ProductionLineCatalog:
    catalog = configured_line_catalog(settings)
    if any(line.type == 'profile_cutting' or line.id.casefold() == PROFILE_LINE.id for line in catalog.lines):
        return catalog
    # 未接入时仅提供导航，不向后台任务和数据库绑定发布虚构产线。
    return catalog.model_copy(update={'lines': (*catalog.lines, PROFILE_LINE)})


def source_bindings(settings: Settings, catalog: ProductionLineCatalog) -> dict[str, tuple[str, ...]]:
    result = catalog.source_bindings()
    for key, reference in ((settings.worker_source_key, "工人 HR"), (settings.file_source_key, "切割文件"),
                           (settings.dispatch_source_key, "旧魔盒配置导入"), ("bm", "切割报表船名关联")):
        if key:
            result[key] = (*result.get(key, ()), reference)
    return result


def validate_sources(configuration: Settings, catalog: ProductionLineCatalog, sources: DatabaseSourceRegistry) -> None:
    sources.validate_lines(catalog, demo=configuration.effective_data_source_mode == 'demo')
    for key, enabled in ((configuration.worker_source_key, configuration.worker_database_auth_enabled),
                         (configuration.file_source_key, configuration.file_database_enabled),
                         (configuration.dispatch_source_key, False)):
        if not key:
            if enabled:
                raise ValueError('启用的共享业务必须指定数据源绑定')
            continue
        config = sources.get(key)
        if config.engine != 'sqlserver' or enabled and not config.enabled:
            raise SourceConflict('共享业务必须绑定兼容且已启用的 SQL Server 数据源')


def database_context(state: ApplicationRuntime) -> DatabaseServices:
    return state.database_runtime.snapshot()

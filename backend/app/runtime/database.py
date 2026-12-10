"""Publish database service snapshots without changing operations already in flight."""
from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from typing import TYPE_CHECKING

from app.config import Settings
from app.configuration_sources import configured_sql_sources
from app.device_config import ProductionLineCatalog, ProductionLineInstance, load_line_catalog
from app.runtime.production_lines import ProductionLineRuntime
from app.models.configuration_contracts import LlmConfigurationRequest
from app.modules.reports.cache_policy import REPORT_CACHE_FIELDS, validate_report_cache_seconds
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
                   'report_background_refresh_seconds', 'llm_model'}
DATABASE_FIELDS.update(REPORT_CACHE_FIELDS.values())
DATABASE_SETTINGS = {item.metadata['env']: item.name for item in fields(Settings)
                     if item.name in DATABASE_FIELDS and item.name != 'magic_box_enabled'}
DATABASE_DIAGNOSTIC_KEYS = set(DATABASE_SETTINGS) | {'APP_EFFECTIVE_DATA_SOURCE_MODE', 'MAGIC_BOX_ENABLED'}
DATABASE_SWITCHES = {
    'WORKER_DATABASE_AUTH_ENABLED': ('worker_database_auth_enabled', 'worker_source_key'),
    'FILE_DATABASE_ENABLED': ('file_database_enabled', 'file_source_key'),
    'MAGIC_BOX_ENABLED': ('magic_box_enabled', 'dispatch_source_key'),
}


def parse_database_settings(base: Settings, values: dict[str, object], *, current_model: str | None = None) -> Settings:
    changes = {}
    for key, name in DATABASE_SETTINGS.items():
        if key not in values:
            continue
        value = str(values[key])
        if name in {'worker_database_auth_enabled', 'file_database_enabled'}:
            if value.lower() not in {'1', 'true', 'yes', 'on', '0', 'false', 'no', 'off'}:
                raise ValueError('数据库启用状态无效')
            value = value.lower() in {'1', 'true', 'yes', 'on'}
        elif name in REPORT_CACHE_FIELDS.values():
            value = int(value)
            validate_report_cache_seconds(value)
        if isinstance(value, str) and any(char in value for char in ('\r', '\n', '\x00')):
            raise ValueError('数据库配置不能包含控制字符')
        changes[name] = value
    if changes.keys() & {'database_sources_json', 'worker_source_key', 'file_source_key', 'dispatch_source_key'}:
        connected = configured_sql_sources(changes.get('database_sources_json', base.database_sources_json))
        for flag, source in DATABASE_SWITCHES.values():
            if flag not in changes:
                changes[flag] = changes.get(source, getattr(base, source)) in connected
    updated = replace(base, **changes)
    if 'LLM_MODEL' in values:
        model = LlmConfigurationRequest.model_validate({
            'enabled': values.get('LLM_ENABLED', base.llm_enabled),
            'base_url': values.get('LLM_BASE_URL', base.llm_base_url),
            'api_key': values.get('LLM_API_KEY') or base.llm_api_key,
            'model': values['LLM_MODEL'],
        })
        if model.enabled and not model.model:
            raise ValueError('模型 ID 不能为空')
        key = model.api_key.get_secret_value() if model.api_key is not None else ''
        # A provider change must not send its model ID to the still-active old endpoint.
        active_model = model.model if (
            model.enabled, model.base_url, key
        ) == (base.llm_enabled, base.llm_base_url.rstrip('/'), base.llm_api_key) else (
            base.llm_model if current_model is None else current_model
        )
        updated = replace(updated, llm_model=active_model)
    load_line_catalog(updated.production_lines_json)
    return updated


def configured_line_catalog(settings: Settings) -> ProductionLineCatalog:
    catalog = load_line_catalog(settings.production_lines_json)
    line_id = 'profile-cutting'
    source_key = 'profile-cutting-production'
    if any(line.id.casefold() == line_id or (line.type == 'profile_cutting' and line.source_key == source_key)
           for line in catalog.lines):
        return catalog
    source = next((item for item in SOURCE_CONFIGS.validate_json(settings.database_sources_json)
                   if item.id == source_key and item.engine == 'sqlserver' and item.database.casefold() == 'sc_ods_xingcai'), None)
    if source is None:
        return catalog
    line = ProductionLineInstance(id=line_id, name='型材切割', type='profile_cutting',
                                  source_key=source.id, enabled=source.enabled)
    return catalog.model_copy(update={'lines': (*catalog.lines, line)})


def source_bindings(settings: Settings, catalog: ProductionLineCatalog) -> dict[str, tuple[str, ...]]:
    result = catalog.source_bindings()
    for key, reference in ((settings.worker_source_key, "工人 HR"), (settings.file_source_key, "切割文件"),
                           (settings.dispatch_source_key, "魔盒配置"), ("bm", "切割报表船名关联")):
        if key:
            result[key] = (*result.get(key, ()), reference)
    return result


def validate_sources(configuration: Settings, catalog: ProductionLineCatalog, sources: DatabaseSourceRegistry) -> None:
    sources.validate_lines(catalog, demo=configuration.effective_data_source_mode == 'demo')
    for key, enabled in ((configuration.worker_source_key, configuration.worker_database_auth_enabled),
                         (configuration.file_source_key, configuration.file_database_enabled),
                         (configuration.dispatch_source_key, configuration.magic_box_enabled)):
        if not key:
            if enabled:
                raise ValueError('启用的共享业务必须指定数据源绑定')
            continue
        config = sources.get(key)
        if config.engine != 'sqlserver' or enabled and not config.enabled:
            raise SourceConflict('共享业务必须绑定兼容且已启用的 SQL Server 数据源')


def database_context(state: ApplicationRuntime) -> DatabaseServices:
    return state.database_runtime.snapshot()

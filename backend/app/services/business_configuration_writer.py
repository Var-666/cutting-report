"""Isolated PostgreSQL management writes. No file access, resource creation or publication."""

from app.database.business_configuration import BusinessConfigurationRepository, ConfigurationRecord
from app.database.source_registry import DatabaseSourceRegistry, SourceConflict
from app.device_config import ProductionLineCatalog
from app.models.business_configuration import BusinessConfiguration
from app.models.configuration_contracts import LlmConfigurationRequest, ReportCacheConfiguration
from app.models.magic_box import MagicBoxUpdate, MagicBoxSettings
from app.database.sqlserver import SqlServerClient
from app.modules.dispatch.magic_box import import_magic_box
from app.modules.dispatch.magic_box_repository import MagicBoxConfigRepository
from app.models.database_sources import DatabaseSourceRequest
from app.modules.automation.configuration import AutomationConfigurationRequest
from app.modules.reports.cache_policy import REPORT_CACHE_FIELDS
from app.runtime.database import configured_line_catalog, source_bindings
from app.services.database_configuration import (
    DatabaseConfigurationRequest, SavedConnectionRequest, WeldingConnectionRequest,
)


def _sources(config: BusinessConfiguration) -> dict[str, dict[str, object]]:
    # Preserve insertion order (including on edits) and original credentials.
    return {s.id: {**s.model_dump(mode='json', exclude={'password'}), 'password': s.password.get_secret_value()}
            for s in config.database_sources}


class BusinessConfigurationWriter:
    def __init__(self, repository: BusinessConfigurationRepository):
        self.repository = repository

    def _registry(self, config: BusinessConfiguration) -> DatabaseSourceRegistry:
        settings = config.to_settings(self.repository.deployment)
        return DatabaseSourceRegistry(config.database_sources, bindings=source_bindings(settings, configured_line_catalog(settings)))

    def save_source(self, payload: DatabaseSourceRequest, *, create: bool = False, updated_by: str) -> ConfigurationRecord:
        def change(config: BusinessConfiguration) -> dict[str, object]:
            entries = _sources(config)
            registry = self._registry(config)
            if create:
                if payload.id in entries:
                    raise SourceConflict('数据源 ID 已存在')
                entry = payload.model_dump(mode='json', exclude={'password'})
                entry['password'] = payload.password.get_secret_value() if payload.password else ''
            else:
                old = registry.get(payload.id)
                if old.engine != payload.engine:
                    registry.require_unbound(payload.id)
                    entry = payload.model_dump(mode='json', exclude={'password'})
                else:
                    entry = {**entries[payload.id], **payload.model_dump(mode='json', exclude={'password'}, exclude_unset=True)}
                entry['password'] = old.password_for(entry, payload.password).get_secret_value()
                # 设备库由配置校验统一启用，保留原状态以识别首次补齐连接的焊接库。
                if config.is_device_source(old) and entry['password']:
                    entry['enabled'] = old.enabled
            entries[payload.id] = entry
            return {'database_sources': list(entries.values())}
        return self.repository.mutate(change, updated_by=updated_by)

    def set_source_enabled(self, source_id: str, enabled: bool, *, updated_by: str) -> ConfigurationRecord:
        def change(config: BusinessConfiguration) -> dict[str, object]:
            source = self._registry(config).get(source_id)
            if config.is_device_source(source):
                raise SourceConflict('设备数据源配置完整后自动取数，不支持单独启停')
            entries = _sources(config)
            entries[source_id]['enabled'] = enabled
            return {'database_sources': list(entries.values())}
        return self.repository.mutate(change, updated_by=updated_by)

    def delete_source(self, source_id: str, *, updated_by: str) -> ConfigurationRecord:
        def change(config: BusinessConfiguration) -> dict[str, object]:
            self._registry(config).require_unbound(source_id)
            entries = _sources(config)
            del entries[source_id]
            return {'database_sources': list(entries.values())}
        return self.repository.mutate(change, updated_by=updated_by)

    def save_lines(self, catalog: ProductionLineCatalog, *, expected_revision: int, updated_by: str) -> ConfigurationRecord:
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError('替换产线目录需要原始版本')
        def change(config: BusinessConfiguration) -> dict[str, object]:
            new = {line.id: line for line in catalog.lines}
            for old in config.production_lines.lines:
                if old.id not in new:
                    raise ValueError('已有产线只能停用，不能删除历史标识')
                line = new[old.id]
                if (old.type, old.device_id, old.machine_no) != (line.type, line.device_id, line.machine_no):
                    raise ValueError('已有产线类型与物理设备标识不能改变')
            return {'production_lines': catalog.model_dump(mode='json')}
        return self.repository.mutate(change, updated_by=updated_by, expected_revision=expected_revision)

    def save_alarm_reports(self, enabled: bool, *, updated_by: str) -> ConfigurationRecord:
        return self.repository.update({'alarm_report_enabled': enabled}, updated_by=updated_by)

    def save_report_cache(self, payload: ReportCacheConfiguration, *, updated_by: str) -> ConfigurationRecord:
        return self.repository.update({name: getattr(payload, key) for key, name in REPORT_CACHE_FIELDS.items()},
                                      updated_by=updated_by)

    def save_magic_box(self, payload: MagicBoxUpdate, *, updated_by: str) -> ConfigurationRecord:
        def change(config: BusinessConfiguration) -> dict[str, object]:
            old = config.magic_box
            if (not old or old.gateway != payload.gateway) and not (payload.token and payload.secret):
                raise ValueError('首次配置或更换网关时需同时填写 Token 和 Secret')
            settings = MagicBoxSettings.model_validate({
                'gateway': payload.gateway, 'machine_ips': payload.machine_ips,
                'token': payload.token or (old.token if old else None),
                'secret': payload.secret or (old.secret if old else None),
            })
            return {'magic_box': settings.to_storage(), 'dispatch_source_key': ''}
        return self.repository.mutate(change, expected_revision=payload.revision, updated_by=updated_by)

    def import_magic_box(self, sources: DatabaseSourceRegistry, source_key: str, *,
                         revision: int, updated_by: str) -> ConfigurationRecord:
        if not source_key or not sources.get(source_key).enabled:
            raise ValueError('请启用旧魔盒数据源或手动填写配置')
        client = sources.client(source_key)
        if not isinstance(client, SqlServerClient):
            raise ValueError('旧魔盒数据源必须为 SQL Server')
        settings = import_magic_box(MagicBoxConfigRepository(client))

        def change(config: BusinessConfiguration) -> dict[str, object]:
            if config.magic_box or config.dispatch_source_key != source_key:
                raise ValueError('只允许首次导入旧魔盒配置')
            return {'magic_box': settings.to_storage(), 'dispatch_source_key': ''}
        return self.repository.mutate(change, expected_revision=revision, updated_by=updated_by)

    def save_llm(self, payload: LlmConfigurationRequest, *, updated_by: str) -> ConfigurationRecord:
        def change(config: BusinessConfiguration) -> dict[str, object]:
            patch: dict[str, object] = {'llm_model': payload.model, 'llm_base_url': payload.base_url}
            if payload.api_key and payload.api_key.get_secret_value():
                patch['llm_api_key'] = payload.api_key.get_secret_value()
            if payload.enabled != config.to_settings(self.repository.deployment).llm_enabled:
                patch['llm_enabled'] = payload.enabled
            # Derivation may change when the same submission changes URL/model/key.
            candidate = config.with_changes(patch, deployment=self.repository.deployment)
            if candidate.to_settings(self.repository.deployment).llm_enabled != payload.enabled:
                patch['llm_enabled'] = payload.enabled
            return patch
        return self.repository.mutate(change, updated_by=updated_by)

    def save_automation(self, payload: AutomationConfigurationRequest, *, updated_by: str) -> ConfigurationRecord:
        # The existing full automation form explicitly pins SMTP_ENABLED, including False.
        patch = payload.model_dump(exclude={'smtp_password', 'smtp_timeout_seconds'})
        patch['smtp_timeout'] = payload.smtp_timeout_seconds
        if payload.smtp_password and payload.smtp_password.get_secret_value():
            patch['smtp_password'] = payload.smtp_password.get_secret_value()
        return self.repository.update(patch, updated_by=updated_by)

    def save_configuration(self, payload: DatabaseConfigurationRequest | WeldingConnectionRequest, *,
                           line_id: str | None = None, updated_by: str) -> ConfigurationRecord:
        def change(config: BusinessConfiguration) -> dict[str, object]:
            catalog = config.production_lines
            line = catalog.get(line_id) if line_id else None
            entries = _sources(config)
            original = {key: dict(item) for key, item in entries.items()}
            registry = self._registry(config)
            values: dict[str, object] = {}

            def update_source(key: str, connection: SavedConnectionRequest | WeldingConnectionRequest, *,
                              enable: bool) -> None:
                if not key:
                    if any((connection.host, connection.database, connection.username)):
                        raise ValueError('请先配置数据源绑定')
                    return
                old = registry.get(key)
                edits = connection.model_dump(exclude={'password', 'enabled', 'timezone'})
                if enable:
                    edits['enabled'] = True
                edits['password'] = old.password_for(edits, connection.password).get_secret_value()
                for field, value in edits.items():
                    before = original[key][field]
                    if before == value:
                        continue
                    if entries[key][field] not in (before, value):
                        raise ValueError('同一数据源在多个配置区块存在冲突修改')
                    entries[key][field] = value

            if isinstance(payload, DatabaseConfigurationRequest):
                # Both switches are explicit page-owned overrides in the database form.
                values.update(data_source_mode=payload.data_source_mode,
                              worker_database_auth_enabled=payload.worker_database_auth_enabled,
                              file_database_enabled=payload.file_database_enabled)
                if 'dispatch_catalog_mode' in payload.model_fields_set:
                    values['dispatch_catalog_mode'] = payload.dispatch_catalog_mode
                if line and line.type == 'cutting':
                    update_source(line.source_key, payload.production, enable=payload.data_source_mode == 'sqlserver')
                elif any((payload.production.host, payload.production.database, payload.production.username)):
                    raise ValueError('必须明确选择切割产线')
                update_source(config.worker_source_key, payload.worker, enable=payload.worker_database_auth_enabled)
                update_source(config.file_source_key, payload.file, enable=payload.file_database_enabled)
                welding = payload.welding
            else:
                welding = payload
            if welding is not None:
                if line is None or line.type != 'welding':
                    raise ValueError('必须明确选择焊接产线')
                update_source(line.source_key, welding, enable=True)
                replacement = line.model_copy(update={'enabled': True, 'timezone': welding.timezone})
                catalog = catalog.model_copy(update={'lines': tuple(replacement if x.id == line.id else x for x in catalog.lines)})
                values['production_lines'] = catalog.model_dump(mode='json')
            values['database_sources'] = list(entries.values())
            return values
        return self.repository.mutate(change, updated_by=updated_by)

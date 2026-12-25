"""Typed business configuration and its explicit PostgreSQL persistence boundary."""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
)

from app.config import ENV_FIELDS, Settings
from app.configuration.external import resolve_external_settings
from app.deployment_configuration import DeploymentConfiguration
from app.database.sessions import session_expiry
from app.database.source_registry import DatabaseSourceRegistry, source_configs_json
from app.device_config import ProductionLineCatalog, load_line_catalog
from app.models.database_sources import SOURCE_CONFIGS, DatabaseSourceConfig
from app.models.magic_box import MagicBoxSettings
from app.models.sso import SsoAccountBinding, account_bindings
from app.modules.reports.cache_policy import (
    REPORT_CACHE_FIELDS,
    valid_reconcile_hour,
    validate_report_cache_seconds,
)

STRUCTURED_SETTINGS = {
    'production_lines': 'production_lines_json',
    'database_sources': 'database_sources_json',
    'sso_account_bindings': 'sso_account_bindings_json',
}
SWITCH_KEYS = {
    'worker_database_auth_enabled': 'WORKER_DATABASE_AUTH_ENABLED',
    'file_database_enabled': 'FILE_DATABASE_ENABLED',
    'llm_enabled': 'LLM_ENABLED',
    'smtp_enabled': 'SMTP_ENABLED',
}
SECRET_FIELDS = (
    'energy_api_password', 'file_http_authorization', 'file_http_cookie',
    'llm_api_key', 'smtp_password', 'sso_client_secret',
)


class BusinessConfigurationError(ValueError):
    """An operator-safe validation failure, never including input values."""


def _missing_credential(value: object) -> bool:
    if isinstance(value, SecretStr):
        return value.get_secret_value() == ''
    return value is None or value == ''


class BusinessConfiguration(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, hide_input_in_errors=True, allow_inf_nan=False)

    data_source_mode: StrictStr
    production_lines: ProductionLineCatalog
    worker_source_key: StrictStr
    file_source_key: StrictStr
    dispatch_source_key: StrictStr
    database_sources: tuple[DatabaseSourceConfig, ...]
    leadership_report_cache_seconds: StrictInt
    leadership_report_history_cache_seconds: StrictInt
    leadership_report_reconcile_hour: StrictInt
    report_data_cache_seconds: StrictInt
    report_background_refresh_seconds: StrictInt
    energy_api_base_url: StrictStr = Field(repr=False)
    energy_api_username: StrictStr = Field(repr=False)
    energy_api_password: SecretStr
    energy_max_gap_seconds: StrictInt = Field(ge=0)
    worker_database_auth_enabled: StrictBool | None
    worker_database_session_check_seconds: StrictFloat
    worker_database_available_value: StrictStr
    file_database_enabled: StrictBool | None
    dispatch_catalog_mode: Literal["postgres", "sqlserver"] = "postgres"
    file_status_sent_value: StrictStr
    file_status_failed_value: StrictStr
    file_source_mode: Literal["disabled", "local", "http", "mock"]
    file_source_local_root: StrictStr
    file_http_base_url: StrictStr = Field(repr=False)
    file_http_authorization: SecretStr
    file_http_cookie: SecretStr
    file_server_host: StrictStr
    file_server_physical_root: StrictStr
    magic_box: MagicBoxSettings | None = Field(default=None, repr=False)
    magic_box_callback_enabled: StrictBool
    magic_box_callback_allowed_ips: tuple[StrictStr, ...]
    llm_enabled: StrictBool | None
    llm_api_key: SecretStr
    llm_base_url: StrictStr = Field(repr=False)
    llm_model: StrictStr
    alarm_report_enabled: StrictBool = True
    alarm_monitor_enabled: StrictBool
    automation_enabled: StrictBool
    automation_scan_seconds: StrictFloat
    email_retry_base_seconds: StrictInt
    smtp_enabled: StrictBool | None
    smtp_host: StrictStr
    smtp_port: StrictInt
    smtp_username: StrictStr = Field(repr=False)
    smtp_password: SecretStr
    smtp_from_email: StrictStr
    smtp_from_name: StrictStr
    smtp_use_tls: StrictBool
    smtp_use_ssl: StrictBool
    smtp_timeout: StrictFloat
    auth_session_hours: StrictInt = Field(ge=0)
    sso_issuer: StrictStr = Field(repr=False)
    sso_client_id: StrictStr
    sso_client_secret: SecretStr
    sso_redirect_uri: StrictStr = Field(repr=False)
    sso_account_bindings: tuple[SsoAccountBinding, ...] = Field(repr=False)

    def is_device_source(self, source: DatabaseSourceConfig) -> bool:
        return source.is_default_profile or any(
            line.source_key == source.id for line in self.production_lines.lines
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> BusinessConfiguration:
        values = {key: getattr(settings, key) for key in cls.model_fields if key not in STRUCTURED_SETTINGS}
        try:
            values.update(
                production_lines=load_line_catalog(settings.production_lines_json),
                database_sources=SOURCE_CONFIGS.validate_json(settings.database_sources_json),
                sso_account_bindings=[{'sub': sub, 'user_id': user} for sub, user in
                                      account_bindings(settings.sso_account_bindings_json).items()],
            )
        except (ValidationError, ValueError):
            raise BusinessConfigurationError('旧数据源、产线或 SSO 配置无法转换') from None
        for field, env_key in SWITCH_KEYS.items():
            if settings.origin.sources.get(env_key) != 'data/settings.env':
                values[field] = None
        return cls.from_storage(values, deployment=settings)

    @classmethod
    def from_storage(cls, value: object, *, deployment: Settings | DeploymentConfiguration | None = None) -> BusinessConfiguration:
        config, _ = cls.validated_settings(value, deployment=deployment or Settings())
        return config

    @classmethod
    def validated_settings(cls, value: object, *, deployment: Settings | DeploymentConfiguration
                           ) -> tuple[BusinessConfiguration, Settings]:
        try:
            config = cls.model_validate(value)
        except ValidationError as exc:
            names = {str(error['loc'][0]) for error in exc.errors(include_input=False, include_context=False)
                     if error['loc'] and error['loc'][0] in cls.model_fields}
            suffix = f'：{", ".join(sorted(names))}' if names else ''
            raise BusinessConfigurationError(f'业务配置字段无效{suffix}') from None
        # 旧版数据库开关可能同时关闭了焊接库和产线。已启用库上单独停用的产线保留原状态。
        restored = {source.id for source in config.database_sources
                    if not source.enabled and source.credentials_complete and config.is_device_source(source)}
        if restored:
            sources = tuple(
                source.model_copy(update={'enabled': True}) if source.id in restored else source
                for source in config.database_sources
            )
            lines = tuple(
                line.model_copy(update={'enabled': True})
                if line.type == 'welding' and line.source_key in restored else line
                for line in config.production_lines.lines
            )
            config = config.model_copy(update={
                'database_sources': sources, 'production_lines': config.production_lines.model_copy(update={'lines': lines}),
            })
        settings = config.to_settings(deployment)
        config._validate_effective(settings)
        return config, settings

    def _validate_effective(self, settings: Settings) -> None:
        from app.modules.automation.runtime import validate_automation_settings
        from app.runtime.database import configured_line_catalog, validate_sources

        try:
            validate_automation_settings(settings)
            validate_sources(settings, configured_line_catalog(settings), DatabaseSourceRegistry(self.database_sources))
        except ValueError:
            raise BusinessConfigurationError('业务配置的来源绑定、产线或启用条件无效') from None
        try:
            now = datetime.now(ZoneInfo(settings.timezone))
        except (ValueError, ZoneInfoNotFoundError):
            raise BusinessConfigurationError('APP_TIMEZONE 无效，无法计算会话到期时间') from None
        try:
            session_expiry(now, settings.auth_session_hours)
        except ValueError as exc:
            raise BusinessConfigurationError(str(exc)) from None
        if settings.llm_enabled and not all((settings.llm_base_url, settings.llm_api_key, settings.llm_model)):
            raise BusinessConfigurationError('启用 LLM 时需要地址、密钥和模型')

    def to_storage(self) -> dict[str, object]:
        """Only the protected repository/maintenance layer may use this plaintext form."""
        return {
            **self.model_dump(mode='json', exclude={'database_sources', 'magic_box', *SECRET_FIELDS}),
            **({'magic_box': self.magic_box.to_storage()} if self.magic_box else {}),
            **{key: getattr(self, key).get_secret_value() for key in SECRET_FIELDS},
            'database_sources': json.loads(source_configs_json(list(self.database_sources))),
        }

    def to_settings(self, deployment: Settings | DeploymentConfiguration) -> Settings:
        for key in REPORT_CACHE_FIELDS.values():
            try:
                validate_report_cache_seconds(getattr(self, key))
            except ValueError as exc:
                raise BusinessConfigurationError(f'{key}：{exc}') from None
        if not valid_reconcile_hour(self.leadership_report_reconcile_hour):
            raise BusinessConfigurationError('领导报表补偿小时必须在 0 到 23 之间')
        values = {key: getattr(self, key) for key in type(self).model_fields if key not in STRUCTURED_SETTINGS}
        values.update({key: getattr(self, key).get_secret_value() for key in SECRET_FIELDS})
        sources_json = source_configs_json(list(self.database_sources))
        values.update(
            production_lines_json=self.production_lines.model_dump_json(),
            database_sources_json=sources_json,
            sso_account_bindings_json=json.dumps([entry.model_dump() for entry in self.sso_account_bindings], ensure_ascii=False),
        )
        env = {
            'DATABASE_SOURCES_JSON': sources_json,
            'WORKER_SOURCE_KEY': self.worker_source_key,
            'FILE_SOURCE_KEY': self.file_source_key,
            'DISPATCH_SOURCE_KEY': self.dispatch_source_key,
            'ENERGY_API_BASE_URL': self.energy_api_base_url,
            'ENERGY_API_USERNAME': self.energy_api_username,
            'ENERGY_API_PASSWORD': self.energy_api_password.get_secret_value(),
            'SSO_ISSUER': self.sso_issuer, 'SSO_CLIENT_ID': self.sso_client_id,
            'SSO_CLIENT_SECRET': self.sso_client_secret.get_secret_value(),
            'SSO_REDIRECT_URI': self.sso_redirect_uri,
            'LLM_BASE_URL': self.llm_base_url, 'LLM_API_KEY': self.llm_api_key.get_secret_value(), 'LLM_MODEL': self.llm_model,
            'SMTP_HOST': self.smtp_host, 'SMTP_FROM_EMAIL': self.smtp_from_email,
        }
        origins: dict[str, str] = {}
        for field, env_key in SWITCH_KEYS.items():
            explicit = getattr(self, field)
            if explicit is not None:
                env[env_key] = str(explicit).lower()
                origins[env_key] = 'data/settings.env'
        effective, _ = resolve_external_settings(env, origins)
        for field, env_key in {
            **SWITCH_KEYS, 'energy_api_enabled': 'ENERGY_API_ENABLED',
            'sso_enabled': 'SSO_ENABLED', 'magic_box_enabled': 'MAGIC_BOX_ENABLED',
        }.items():
            values[field] = effective[env_key] == 'true'
        if self.magic_box or isinstance(deployment, DeploymentConfiguration):
            values['magic_box_enabled'] = self.magic_box is not None
        try:
            if isinstance(deployment, DeploymentConfiguration):
                sources = {ENV_FIELDS[key].metadata['env']: 'postgresql' for key in values if key in ENV_FIELDS}
                for key in ('ENERGY_API_ENABLED', 'SSO_ENABLED', 'MAGIC_BOX_ENABLED', *SWITCH_KEYS.values()):
                    if key not in origins:
                        sources[key] = 'derived'
                return deployment.assemble(values, sources)
            return replace(deployment, **values)
        except ValueError as exc:
            # Settings raises fixed validation messages, with field names but no input values.
            raise BusinessConfigurationError(str(exc)) from None

    def with_changes(self, changes: Mapping[str, object], *, deployment: Settings | DeploymentConfiguration | None = None) -> BusinessConfiguration:
        """Apply an administrator patch to the locked/latest record."""
        original = self.to_storage()
        updated = {**original, **changes}
        for key in ('smtp_password', 'llm_api_key', 'energy_api_password'):
            if _missing_credential(updated[key]):
                updated[key] = original[key]
        sources = changes.get('database_sources')
        if isinstance(sources, (list, tuple)):
            passwords = {item.id: item.password.get_secret_value() for item in self.database_sources}
            updated['database_sources'] = [
                {**source, 'password': passwords[source_id]}
                if isinstance(source, Mapping) and isinstance(source_id := source.get('id'), str)
                and source_id in passwords and _missing_credential(source.get('password')) else source
                for source in sources
            ]
        return type(self).from_storage(updated, deployment=deployment)

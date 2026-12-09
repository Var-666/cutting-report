from __future__ import annotations

import os
import ipaddress
import logging
from contextvars import ContextVar
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TypeVar

from app.configuration_sources import DEFAULT_ENERGY_API_URL, EXTERNAL_SWITCHES, PAGE_OWNED_SWITCHES, load_environment, resolve_external_settings

from app.device_config import ProductionLineInstance
from app.models.sso import account_bindings, http_url


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SETTINGS_ENV_PATH = PROJECT_ROOT / "data" / "settings.env"
PROCESS_ENVIRONMENT = dict(os.environ)
# Keep the deployed precedence, including settings.env overriding process variables.
_STARTUP_VALUES, _STARTUP_SOURCES, LOAD_ERRORS = load_environment(PROJECT_ROOT, PROCESS_ENVIRONMENT)
LOADED_ENVIRONMENT, LOADED_SOURCES = resolve_external_settings(_STARTUP_VALUES, _STARTUP_SOURCES)
os.environ.update(LOADED_ENVIRONMENT)
_environment = ContextVar("configuration_environment", default=LOADED_ENVIRONMENT)


DEPRECATED_ENV_KEYS = frozenset({
    'ALARM_MONITOR_BATCH_SIZE', 'ALARM_MONITOR_INTERVAL_SECONDS', 'ALARM_REOPEN_DEBOUNCE_MINUTES',
    'ALARM_RETENTION_DAYS', 'ANALYSIS_RETENTION_DAYS', 'APP_DEMO_MODE', 'APP_HOST', 'APP_PORT', 'AUDIT_RETENTION_DAYS',
    'CHART_TOP_N', 'CONSUMER_ANALYSIS_CONCURRENCY', 'CONSUMER_INSTANCE_ID',
    'CONSUMER_OPERATION_CONCURRENCY', 'CONSUMER_REPLICAS', 'DISPATCH_RETENTION_DAYS',
    'ENERGY_ALLOW_INTERPOLATION', 'ENERGY_API_TIMEOUT_SECONDS', 'ENERGY_ELECTRICITY_FACTOR',
    'ENERGY_ELECTRICITY_UNIT', 'ENERGY_GAS_FACTOR', 'ENERGY_GAS_UNIT', 'ENERGY_NEW_MAX_GAP_SECONDS',
    'ENERGY_REPORT_MAX_GAP_SECONDS', 'ENERGY_SAMPLING_CHANGE_AT', 'FILE_DOWNLOAD_MAX_BYTES',
    'FILE_DOWNLOAD_RETENTION_DAYS', 'FILE_DOWNLOAD_TIMEOUT_SECONDS', 'HTTP_ANALYSIS_MAX_CONCURRENT',
    'HTTP_AUTH_MAX_CONCURRENT', 'HTTP_MAX_WAITERS', 'HTTP_PDF_MAX_CONCURRENT',
    'HTTP_QUERY_MAX_CONCURRENT', 'HTTP_SNAPSHOT_MAX_CONCURRENT', 'LLM_MAX_CONCURRENT',
    'LLM_MAX_INPUT_CHARS', 'LLM_MAX_OUTPUT_CHARS', 'LLM_QUEUE_TIMEOUT_SECONDS', 'LLM_TIMEOUT_SECONDS',
    'MAGIC_BOX_CONFIG_CACHE_SECONDS', 'MAGIC_BOX_OPERATION_TIMEOUT_SECONDS',
    'MAGIC_BOX_TIMEOUT_SECONDS', 'MYSQL_DEFAULT_MAX_CONCURRENT', 'OPERATIONS_INCIDENT_RETENTION_DAYS',
    'OPERATIONS_LOG_RETENTION_DAYS', 'PDF_RENDER_TIMEOUT_SECONDS', 'POSTGRES_CONNECT_TIMEOUT_SECONDS',
    'POSTGRES_POOL_MAX_SIZE', 'POSTGRES_POOL_MIN_SIZE', 'REPORT_MAX_DETAIL_ROWS',
    'REPORT_OPERATION_TIMEOUT_SECONDS', 'REPORT_RETENTION_DAYS', 'REPORT_WORKER_POLL_SECONDS',
    'REPORT_WORKER_STALL_TIMEOUT_SECONDS', 'RETENTION_CLEANUP_BATCH_SIZE',
    'RETENTION_CLEANUP_INTERVAL_HOURS', 'SQLSERVER_DEFAULT_MAX_CONCURRENT', 'SQL_GLOBAL_MAX_CONCURRENT',
    'SQL_GLOBAL_MAX_WAITERS', 'SQL_LINE_MAX_CONCURRENT', 'SQL_QUEUE_TIMEOUT_SECONDS',
})


def warn_deprecated_environment() -> None:
    keys = DEPRECATED_ENV_KEYS.intersection(_STARTUP_VALUES)
    keys |= {key for key in EXTERNAL_SWITCHES.intersection(_STARTUP_VALUES)
             if key not in PAGE_OWNED_SWITCHES or _STARTUP_SOURCES.get(key) != 'data/settings.env'}
    if keys:
        logging.getLogger(__name__).warning('以下环境变量已废弃并忽略：%s', ', '.join(sorted(keys)))


T = TypeVar('T')


def configuration_field(key: str, factory: Callable[[], T], *, hidden: bool = False) -> T:
    hidden = hidden or any(part in key for part in ("PASSWORD", "API_KEY", "TOKEN", "AUTHORIZATION", "COOKIE", "USERNAME"))
    return field(default_factory=factory, metadata={"env": key}, repr=not hidden)


def _as_bool(name: str, default: bool) -> bool:
    value = _environment.get().get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(name: str, default: int) -> int:
    value = _environment.get().get(name)
    return int(value) if value else default


def _as_float(name: str, default: float) -> float:
    value = _environment.get().get(name)
    return float(value) if value else default


@dataclass(frozen=True, slots=True)
class Settings:
    device_id: str = ""
    device_name: str = ""
    production_line_id: str = ""
    production_data_source: str = ""
    energy_connected: bool = False
    project_root: Path = PROJECT_ROOT
    app_env: str = configuration_field("APP_ENV", lambda: _environment.get().get("APP_ENV", "development"))
    timezone: str = configuration_field("APP_TIMEZONE", lambda: _environment.get().get("APP_TIMEZONE", "Asia/Shanghai"))
    app_version: str = configuration_field("APP_VERSION", lambda: _environment.get().get("APP_VERSION", "0.1.0"))
    data_source_mode: str = configuration_field("APP_DATA_SOURCE_MODE", lambda: _environment.get().get("APP_DATA_SOURCE_MODE", "").strip().lower())
    cors_origins: tuple[str, ...] = configuration_field("APP_CORS_ORIGINS", lambda: tuple(
        item.strip()
        for item in _environment.get().get("APP_CORS_ORIGINS", "http://localhost:5173").split(",")
        if item.strip()
    ))

    production_lines_json: str = configuration_field("PRODUCTION_LINES_JSON", lambda: _environment.get().get("PRODUCTION_LINES_JSON", ""))
    worker_source_key: str = configuration_field("WORKER_SOURCE_KEY", lambda: _environment.get().get("WORKER_SOURCE_KEY", ""))
    file_source_key: str = configuration_field("FILE_SOURCE_KEY", lambda: _environment.get().get("FILE_SOURCE_KEY", ""))
    dispatch_source_key: str = configuration_field("DISPATCH_SOURCE_KEY", lambda: _environment.get().get("DISPATCH_SOURCE_KEY", ""))
    source_fingerprint: str = ""
    alarm_source_name: str = ""

    database_sources_json: str = configuration_field("DATABASE_SOURCES_JSON", lambda: _environment.get().get("DATABASE_SOURCES_JSON", "[]"), hidden=True)

    # Authoritative application state, shared by Web and Worker through separate pools.
    postgres_host: str = configuration_field('POSTGRES_HOST', lambda: _environment.get().get('POSTGRES_HOST', 'postgres'))
    postgres_port: int = configuration_field('POSTGRES_PORT', lambda: _as_int('POSTGRES_PORT', 5432))
    postgres_database: str = configuration_field('POSTGRES_DATABASE', lambda: _environment.get().get('POSTGRES_DATABASE', 'cutting_report'))
    postgres_user: str = configuration_field('POSTGRES_USER', lambda: _environment.get().get('POSTGRES_USER', 'cutting_app'))
    postgres_password: str = configuration_field('POSTGRES_PASSWORD', lambda: _environment.get().get('POSTGRES_PASSWORD', ''), hidden=True)
    postgres_pool_min_size: int = 0
    postgres_pool_max_size: int = 4
    postgres_connect_timeout_seconds: int = 5

    sql_global_max_concurrent: int = 12
    sql_global_max_waiters: int = 32
    sql_queue_timeout_seconds: float = 5.0
    sqlserver_default_max_concurrent: int = 6
    mysql_default_max_concurrent: int = 4
    sql_line_max_concurrent: int = 2
    http_query_max_concurrent: int = 12
    http_snapshot_max_concurrent: int = 4
    http_analysis_max_concurrent: int = 10
    http_pdf_max_concurrent: int = 2
    http_auth_max_concurrent: int = 8
    http_max_waiters: int = 32

    leadership_report_cache_seconds: int = configuration_field("LEADERSHIP_REPORT_CACHE_SECONDS", lambda: _as_int(
        "LEADERSHIP_REPORT_CACHE_SECONDS", 600
    ))
    leadership_report_history_cache_seconds: int = configuration_field("LEADERSHIP_REPORT_HISTORY_CACHE_SECONDS", lambda: _as_int(
        "LEADERSHIP_REPORT_HISTORY_CACHE_SECONDS", 86400
    ))
    leadership_report_reconcile_hour: int = configuration_field("LEADERSHIP_REPORT_RECONCILE_HOUR", lambda: _as_int(
        "LEADERSHIP_REPORT_RECONCILE_HOUR", 2
    ))
    report_data_cache_seconds: int = configuration_field("REPORT_DATA_CACHE_SECONDS", lambda: _as_int("REPORT_DATA_CACHE_SECONDS", 600))
    report_background_refresh_seconds: int = configuration_field("REPORT_BACKGROUND_REFRESH_SECONDS", lambda: _as_int("REPORT_BACKGROUND_REFRESH_SECONDS", 300))
    report_machine_no: str = ""

    weld_enabled: bool = False
    weld_db_timezone: str = "Asia/Shanghai"

    # 能管平台只读接入。仪表绑定、计量边界和单位必须由现场确认。
    energy_api_enabled: bool = configuration_field("ENERGY_API_ENABLED", lambda: _as_bool("ENERGY_API_ENABLED", False))
    energy_api_base_url: str = configuration_field("ENERGY_API_BASE_URL", lambda: _environment.get().get("ENERGY_API_BASE_URL", DEFAULT_ENERGY_API_URL))
    energy_api_username: str = configuration_field("ENERGY_API_USERNAME", lambda: _environment.get().get("ENERGY_API_USERNAME", "").strip())
    energy_api_password: str = configuration_field("ENERGY_API_PASSWORD", lambda: _environment.get().get("ENERGY_API_PASSWORD", ""), hidden=True)
    energy_api_timeout: float = 10.0
    energy_equipment_ids: tuple[str, ...] = ()
    energy_gas_parameter_id: str = ""
    energy_electricity_parameter_ids: tuple[str, ...] = ()
    energy_gas_unit: str = 'Nm³'
    energy_electricity_unit: str = 'kWh'
    # 平台 Mv 已乘读数因子；以下仅用于经确认的单位转换，禁止再次乘 CT/PT。
    energy_gas_factor: str = '1'
    energy_electricity_factor: str = '1'
    energy_max_gap_seconds: int = configuration_field("ENERGY_MAX_GAP_SECONDS", lambda: _as_int("ENERGY_MAX_GAP_SECONDS", 300))
    energy_allow_interpolation: bool = True
    # 留空不启用新规则；时间按 APP_TIMEZONE 解释，也可显式附带时区。
    energy_sampling_change_at: str = '2026-09-04T00:00:00+08:00'
    energy_new_max_gap_seconds: int = 180

    # 统一设备能耗报表：当前仪表组只归属一台物理设备。多个值仅用于
    # 同一设备在 TASK.MACHINE_NO 中的历史别名，不能混入另一台设备。
    energy_report_equipment_ids: tuple[str, ...] = ()
    energy_report_electricity_parameter_ids: tuple[str, ...] = ()
    energy_report_max_gap_seconds: int = 1800

    worker_database_auth_enabled: bool = configuration_field("WORKER_DATABASE_AUTH_ENABLED", lambda: _as_bool(
        "WORKER_DATABASE_AUTH_ENABLED", False
    ))
    worker_database_session_check_seconds: float = configuration_field("WORKER_DATABASE_SESSION_CHECK_SECONDS", lambda: _as_float("WORKER_DATABASE_SESSION_CHECK_SECONDS", 60))
    worker_database_available_value: str = configuration_field("WORKER_DATABASE_AVAILABLE_VALUE", lambda: _environment.get().get(
        "WORKER_DATABASE_AVAILABLE_VALUE", "1"
    ).strip())
    # 切割文件索引/内容库单独配置，不与生产报表或 HR 库共用账号。
    file_database_enabled: bool = configuration_field("FILE_DATABASE_ENABLED", lambda: _as_bool("FILE_DATABASE_ENABLED", False))
    file_status_sent_value: str = configuration_field("FILE_STATUS_SENT_VALUE", lambda: _environment.get().get(
        "FILE_STATUS_SENT_VALUE", "已派发"
    ).strip())
    file_status_failed_value: str = configuration_field("FILE_STATUS_FAILED_VALUE", lambda: _environment.get().get(
        "FILE_STATUS_FAILED_VALUE", "派发失败"
    ).strip())
    file_source_mode: str = configuration_field("FILE_SOURCE_MODE", lambda: _environment.get().get("FILE_SOURCE_MODE", "disabled").strip().lower())
    file_source_local_root: str = configuration_field("FILE_SOURCE_LOCAL_ROOT", lambda: _environment.get().get("FILE_SOURCE_LOCAL_ROOT", "").strip())
    file_http_base_url: str = configuration_field("FILE_HTTP_BASE_URL", lambda: _environment.get().get("FILE_HTTP_BASE_URL", "http://10.147.0.17:8800").strip())
    file_http_authorization: str = configuration_field("FILE_HTTP_AUTHORIZATION", lambda: _environment.get().get("FILE_HTTP_AUTHORIZATION", ""), hidden=True)
    file_http_cookie: str = configuration_field("FILE_HTTP_COOKIE", lambda: _environment.get().get("FILE_HTTP_COOKIE", ""), hidden=True)
    file_download_timeout: float = 60.0
    file_download_max_bytes: int = 52_428_800
    # Successful downloads are kept on disk for this many days. Set to 0 to
    # disable automatic physical-file cleanup while retaining all audit rows.
    file_download_retention_days: int = 7
    file_server_host: str = configuration_field("FILE_SERVER_HOST", lambda: _environment.get().get("FILE_SERVER_HOST", "10.147.0.33").strip())
    file_server_physical_root: str = configuration_field("FILE_SERVER_PHYSICAL_ROOT", lambda: _environment.get().get(
        "FILE_SERVER_PHYSICAL_ROOT", r"D:\File"
    ).strip())
    magic_box_enabled: bool = configuration_field("MAGIC_BOX_ENABLED", lambda: _as_bool("MAGIC_BOX_ENABLED", False))
    magic_box_callback_enabled: bool = configuration_field("MAGIC_BOX_CALLBACK_ENABLED", lambda: _as_bool("MAGIC_BOX_CALLBACK_ENABLED", False))
    magic_box_callback_allowed_ips: tuple[str, ...] = configuration_field("MAGIC_BOX_CALLBACK_ALLOWED_IPS", lambda: tuple(
        value.strip() for value in _environment.get().get("MAGIC_BOX_CALLBACK_ALLOWED_IPS", "").split(",") if value.strip()
    ))
    magic_box_timeout: float = 60.0
    magic_box_operation_timeout: float = 180.0
    magic_box_config_cache_seconds: int = 60

    llm_enabled: bool = configuration_field("LLM_ENABLED", lambda: _as_bool("LLM_ENABLED", False))
    llm_api_key: str = configuration_field("LLM_API_KEY", lambda: _environment.get().get("LLM_API_KEY", ""))
    llm_base_url: str = configuration_field("LLM_BASE_URL", lambda: _environment.get().get("LLM_BASE_URL", ""))
    llm_model: str = configuration_field("LLM_MODEL", lambda: _environment.get().get("LLM_MODEL", ""))
    llm_timeout: float = 180.0
    llm_max_input_chars: int = 500_000
    llm_max_output_chars: int = 50_000
    llm_max_concurrent: int = 10
    llm_queue_timeout_seconds: float = 120.0

    # 告警源沿用生产数据库，设备范围由目录提供。
    alarm_monitor_enabled: bool = configuration_field("ALARM_MONITOR_ENABLED", lambda: _as_bool("ALARM_MONITOR_ENABLED", False))
    alarm_monitor_interval_seconds: int = 300
    alarm_monitor_machine_nos: tuple[str, ...] = ()
    alarm_monitor_start_at: str = ""
    alarm_reopen_debounce_minutes: int = 10
    alarm_monitor_batch_size: int = 500

    # Unified operational-data retention. A value of 0 disables cleanup for
    # that category without disabling the remaining policies.
    operations_log_retention_days: int = 14
    operations_incident_retention_days: int = 180
    report_retention_days: int = 365
    analysis_retention_days: int = 90
    alarm_retention_days: int = 30
    dispatch_retention_days: int = 365
    audit_retention_days: int = 730
    retention_cleanup_interval_hours: int = 24
    retention_cleanup_batch_size: int = 500

    report_max_detail_rows: int = 1000
    chart_top_n: int = 20
    worker_poll_seconds: float = 0.5
    consumer_operation_concurrency: int = 4
    consumer_analysis_concurrency: int = 10
    worker_stall_timeout_seconds: float = 900.0
    report_operation_timeout_seconds: float = 900.0
    pdf_render_timeout_seconds: float = 120.0
    automation_enabled: bool = configuration_field("AUTOMATION_ENABLED", lambda: _as_bool("AUTOMATION_ENABLED", True))
    automation_scan_seconds: float = configuration_field("AUTOMATION_SCAN_SECONDS", lambda: _as_float("AUTOMATION_SCAN_SECONDS", 15))
    email_retry_base_seconds: int = configuration_field("EMAIL_RETRY_BASE_SECONDS", lambda: _as_int("EMAIL_RETRY_BASE_SECONDS", 60))
    smtp_enabled: bool = configuration_field("SMTP_ENABLED", lambda: _as_bool("SMTP_ENABLED", False))
    smtp_host: str = configuration_field("SMTP_HOST", lambda: _environment.get().get("SMTP_HOST", ""))
    smtp_port: int = configuration_field("SMTP_PORT", lambda: _as_int("SMTP_PORT", 587))
    smtp_username: str = configuration_field("SMTP_USERNAME", lambda: _environment.get().get("SMTP_USERNAME", ""))
    smtp_password: str = configuration_field("SMTP_PASSWORD", lambda: _environment.get().get("SMTP_PASSWORD", ""))
    smtp_from_email: str = configuration_field("SMTP_FROM_EMAIL", lambda: _environment.get().get("SMTP_FROM_EMAIL", ""))
    smtp_from_name: str = configuration_field("SMTP_FROM_NAME", lambda: _environment.get().get("SMTP_FROM_NAME", "切割生产智能产报系统"))
    smtp_use_tls: bool = configuration_field("SMTP_USE_TLS", lambda: _as_bool("SMTP_USE_TLS", True))
    smtp_use_ssl: bool = configuration_field("SMTP_USE_SSL", lambda: _as_bool("SMTP_USE_SSL", False))
    smtp_timeout: float = configuration_field("SMTP_TIMEOUT_SECONDS", lambda: _as_float("SMTP_TIMEOUT_SECONDS", 20))
    sql_workbench_enabled: bool = configuration_field("SQL_WORKBENCH_ENABLED", lambda: _as_bool("SQL_WORKBENCH_ENABLED", False))
    sql_workbench_admin_token: str = configuration_field("SQL_WORKBENCH_ADMIN_TOKEN", lambda: _environment.get().get("SQL_WORKBENCH_ADMIN_TOKEN", ""))
    sql_workbench_max_rows: int = configuration_field("SQL_WORKBENCH_MAX_ROWS", lambda: _as_int("SQL_WORKBENCH_MAX_ROWS", 200))
    auth_session_hours: int = configuration_field("AUTH_SESSION_HOURS", lambda: _as_int("AUTH_SESSION_HOURS", 12))
    auth_cookie_secure: bool = configuration_field("AUTH_COOKIE_SECURE", lambda: _as_bool("AUTH_COOKIE_SECURE", False))
    sso_enabled: bool = configuration_field('SSO_ENABLED', lambda: _as_bool('SSO_ENABLED', False))
    sso_issuer: str = configuration_field('SSO_ISSUER', lambda: _environment.get().get('SSO_ISSUER', ''))
    sso_client_id: str = configuration_field('SSO_CLIENT_ID', lambda: _environment.get().get('SSO_CLIENT_ID', ''))
    sso_client_secret: str = configuration_field('SSO_CLIENT_SECRET', lambda: _environment.get().get('SSO_CLIENT_SECRET', ''), hidden=True)
    sso_redirect_uri: str = configuration_field('SSO_REDIRECT_URI', lambda: _environment.get().get('SSO_REDIRECT_URI', ''))
    sso_account_bindings_json: str = configuration_field('SSO_ACCOUNT_BINDINGS_JSON', lambda: _environment.get().get('SSO_ACCOUNT_BINDINGS_JSON', '[]'), hidden=True)

    def __post_init__(self) -> None:
        account_bindings(self.sso_account_bindings_json)
        if self.sso_enabled:
            if not http_url(self.sso_issuer, issuer=True) or not http_url(self.sso_redirect_uri):
                raise ValueError('启用 SSO 必须配置有效的 SSO_ISSUER 和 SSO_REDIRECT_URI，不能包含凭据或片段')
            if not self.sso_client_id.strip() or not self.sso_client_secret.strip():
                raise ValueError('启用 SSO 必须配置 SSO_CLIENT_ID 和 SSO_CLIENT_SECRET')
        if self.magic_box_callback_enabled and not self.magic_box_callback_allowed_ips:
            raise ValueError('启用魔盒回调必须配置 MAGIC_BOX_CALLBACK_ALLOWED_IPS')
        for value in self.magic_box_callback_allowed_ips:
            try:
                ipaddress.ip_address(value)
            except ValueError:
                raise ValueError('MAGIC_BOX_CALLBACK_ALLOWED_IPS 必须为具体IP地址，多个地址以逗号分隔') from None
        for name, limit in (
            ('CONSUMER_OPERATION_CONCURRENCY', self.consumer_operation_concurrency),
            ('CONSUMER_ANALYSIS_CONCURRENCY', self.consumer_analysis_concurrency),
        ):
            if not 1 <= limit <= 32:
                raise ValueError(f'{name} 必须在1到32之间')
        if not 1 <= self.postgres_port <= 65535:
            raise ValueError('POSTGRES_PORT 必须在 1 到 65535 之间')
        if not 0 <= self.postgres_pool_min_size <= self.postgres_pool_max_size <= 32 or self.postgres_pool_max_size < 1:
            raise ValueError('POSTGRES_POOL_MIN_SIZE / POSTGRES_POOL_MAX_SIZE 必须满足 0 <= min <= max <= 32，max 至少为1')
        if not 1 <= self.postgres_connect_timeout_seconds <= 60:
            raise ValueError('POSTGRES_CONNECT_TIMEOUT_SECONDS 必须在 1 到 60 秒之间')
        for name, limit in (
            ('SQL_GLOBAL_MAX_CONCURRENT', self.sql_global_max_concurrent),
            ('SQLSERVER_DEFAULT_MAX_CONCURRENT', self.sqlserver_default_max_concurrent),
            ('MYSQL_DEFAULT_MAX_CONCURRENT', self.mysql_default_max_concurrent),
            ('SQL_LINE_MAX_CONCURRENT', self.sql_line_max_concurrent),
            ('HTTP_QUERY_MAX_CONCURRENT', self.http_query_max_concurrent),
            ('HTTP_SNAPSHOT_MAX_CONCURRENT', self.http_snapshot_max_concurrent),
            ('HTTP_ANALYSIS_MAX_CONCURRENT', self.http_analysis_max_concurrent),
            ('HTTP_PDF_MAX_CONCURRENT', self.http_pdf_max_concurrent),
            ('HTTP_AUTH_MAX_CONCURRENT', self.http_auth_max_concurrent),
        ):
            if not 1 <= limit <= 64:
                raise ValueError(f'{name} 必须在 1 到 64 之间')
        if not 0 <= self.sql_global_max_waiters <= 256 or not 0 <= self.http_max_waiters <= 256:
            raise ValueError('SQL_GLOBAL_MAX_WAITERS / HTTP_MAX_WAITERS 必须在 0 到 256 之间')
        if not 0 < self.sql_queue_timeout_seconds <= 60:
            raise ValueError('SQL_QUEUE_TIMEOUT_SECONDS 必须在 0 到 60 秒之间')
        if not 1000 <= self.llm_max_input_chars <= 10_000_000:
            raise ValueError("LLM_MAX_INPUT_CHARS 必须在 1000 到 10000000 之间")
        if not 1000 <= self.llm_max_output_chars <= 2_000_000:
            raise ValueError("LLM_MAX_OUTPUT_CHARS 必须在 1000 到 2000000 之间")
        if not 1 <= self.llm_max_concurrent <= 10:
            raise ValueError("LLM_MAX_CONCURRENT 必须在 1 到 10 之间")
        if not 1 <= self.llm_queue_timeout_seconds <= 300:
            raise ValueError("LLM_QUEUE_TIMEOUT_SECONDS 必须在 1 到 300 秒之间")
        if not 1 <= self.llm_timeout <= 300:
            raise ValueError("LLM_TIMEOUT_SECONDS 必须在 1 到 300 秒之间")
        if not 1 <= self.worker_database_session_check_seconds <= 3600:
            raise ValueError("WORKER_DATABASE_SESSION_CHECK_SECONDS 必须在 1 到 3600 秒之间")
        if not 1 <= self.worker_stall_timeout_seconds <= 86400:
            raise ValueError("REPORT_WORKER_STALL_TIMEOUT_SECONDS 必须在 1 到 86400 秒之间")
        if not 5 <= self.report_operation_timeout_seconds <= 86400:
            raise ValueError("REPORT_OPERATION_TIMEOUT_SECONDS 必须在 5 到 86400 秒之间")
        if not 1 <= self.pdf_render_timeout_seconds <= 1800:
            raise ValueError("PDF_RENDER_TIMEOUT_SECONDS 必须在 1 到 1800 秒之间")
        if not 5 <= self.magic_box_operation_timeout <= 1800:
            raise ValueError("MAGIC_BOX_OPERATION_TIMEOUT_SECONDS 必须在 5 到 1800 秒之间")
        if self.data_source_mode not in {"", "demo", "sqlserver"}:
            raise ValueError("APP_DATA_SOURCE_MODE 必须是 demo 或 sqlserver；Excel 数据源已移除，请使用 SQL Server")
        if self.app_env.strip().lower() in {'production', 'prod'} and not self.data_source_mode:
            raise ValueError('生产环境必须显式设置 APP_DATA_SOURCE_MODE 为 sqlserver 或 demo')

    @property
    def data_dir(self) -> Path:
        return self.project_root / "data"

    @property
    def cutting_downloads_dir(self) -> Path:
        return self.data_dir / "cutting-downloads"

    @property
    def runtime_settings_env_path(self) -> Path:
        return self.data_dir / "settings.env"

    @property
    def reports_dir(self) -> Path:
        return self.project_root / "reports"

    @property
    def logs_dir(self) -> Path:
        return self.project_root / "logs"

    @property
    def frontend_dist_dir(self) -> Path:
        return self.project_root / "frontend" / "dist"

    @property
    def echarts_vendor_path(self) -> Path:
        return self.project_root / "vendor" / "echarts.min.js"

    @property
    def effective_data_source_mode(self) -> str:
        return self.data_source_mode or 'demo'

    def ensure_runtime_dirs(self) -> None:
        for path in (self.data_dir, self.reports_dir, self.logs_dir):
            path.mkdir(parents=True, exist_ok=True)


def settings_for_line(base: Settings, line: ProductionLineInstance, source_fingerprint: str = "") -> Settings:
    energy = line.energy
    return replace(
        base, device_id=line.id, device_name=line.name,
        production_line_id=line.production_line_id or line.id, production_data_source=line.source_key,
        source_fingerprint=source_fingerprint,
        report_machine_no=line.machine_no or "", energy_connected=energy is not None,
        energy_api_enabled=base.energy_api_enabled and energy is not None,
        energy_gas_parameter_id=str(energy.gas_parameter_id) if energy else "",
        energy_report_equipment_ids=energy.equipment_ids if energy else ((line.machine_no,) if line.machine_no else ()),
        energy_report_electricity_parameter_ids=tuple(map(str, energy.electricity_parameter_ids)) if energy else (),
        energy_equipment_ids=(), energy_electricity_parameter_ids=(),
        alarm_monitor_machine_nos=(line.machine_no,) if line.machine_no else (),
        alarm_monitor_start_at=line.alarm.start_at if line.alarm else "",
        weld_enabled=line.enabled, weld_db_timezone=line.timezone,
    )

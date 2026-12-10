"""Compare actual immutable process snapshots with saved targets; never apply them."""
from __future__ import annotations

import math
import re
from uuid import uuid4

from app.config import Settings
from app.configuration_loader import ENV_FIELDS
from app.database.business_configuration import (
    BusinessConfigurationRepository, ConfigurationNotInitialized, ConfigurationNotVerified,
)
from app.deployment_configuration import DEPLOYMENT_FIELDS
from app.modules.automation.runtime import HOT_SETTINGS
from app.runtime.configuration_runtime import ConfigurationRuntime


CATEGORIES = ["基础运行配置", "数据库连接配置", "设备及产线配置", "AI 模型配置",
              "报表与后台任务配置", "自动化及 SMTP 配置", "告警与数据保留配置", "文件服务配置", "PostgreSQL 应用状态库"]
HOT_FIELDS = {item[0] for item in HOT_SETTINGS.values()}
SOURCE_LABELS = {"default": "程序默认值", "process": "进程环境变量", ".env": ".env",
                 "data/settings.env": "data/settings.env（管理页面保存）", "runtime": "运行时更新",
                 "postgresql": "PostgreSQL 已核验业务配置", "derived": "运行配置推导"}


def source_label(source: str) -> str:
    return SOURCE_LABELS.get(source, "未知")


def category(key: str) -> str:
    if key.startswith("POSTGRES_"):
        return CATEGORIES[8]
    if key in HOT_SETTINGS:
        return CATEGORIES[5]
    if key.endswith("_SOURCE_KEY") or key.startswith(("DATABASE_SOURCES_", "connections.", "WELD_", "SQLSERVER_", "WORKER_SQLSERVER_", "WORKER_DATABASE_", "FILE_SQLSERVER_", "FILE_DATABASE_")):
        return CATEGORIES[1]
    if key.startswith("LLM_"):
        return CATEGORIES[3]
    if "RETENTION" in key or key.startswith("ALARM_"):
        return CATEGORIES[6]
    if key.startswith(("FILE_", "MAGIC_BOX_")):
        return CATEGORIES[7]
    if key.startswith("ENERGY_") or key == "PRODUCTION_LINES_JSON":
        return CATEGORIES[2]
    if key.startswith(("REPORT_", "LEADERSHIP_", "CHART_", "PDF_", "EMAIL_")):
        return CATEGORIES[4]
    return CATEGORIES[0]


def safe_value(value, key=""):
    # Strings may contain URL userinfo, query tokens or authentication material.
    # Text is status-only except for a small set of non-credential formats.
    if isinstance(value, (bool, int)) or isinstance(value, float) and math.isfinite(value):
        return value
    visible = {
        "APP_ENV", "APP_TIMEZONE", "APP_DATA_SOURCE_MODE", "APP_EFFECTIVE_DATA_SOURCE_MODE", "WELD_DB_TIMEZONE",
        "ENERGY_GAS_UNIT", "ENERGY_ELECTRICITY_UNIT", "ENERGY_GAS_FACTOR", "ENERGY_ELECTRICITY_FACTOR",
        "ENERGY_SAMPLING_CHANGE_AT", "FILE_SOURCE_MODE",
    }
    # Only validated, credential-free formats are displayed as text.
    if key in visible and isinstance(value, str) and re.fullmatch(r"[\w./:+³-]{1,80}", value):
        return value
    return "已配置" if value else "未配置"


def connection_values(settings: Settings, sources: dict) -> dict:
    result = {}
    mode_key = 'APP_DATA_SOURCE_MODE'
    result["APP_EFFECTIVE_DATA_SOURCE_MODE"] = (settings.effective_data_source_mode, sources.get(mode_key, "default"), mode_key)
    return result


def _fields(settings: Settings):
    for name, field in ENV_FIELDS.items():
        key = field.metadata['env']
        yield key, name, getattr(settings, name), settings.origin.sources.get(key, 'default')
    for key, (value, _, _) in connection_values(settings, dict(settings.origin.sources)).items():
        yield key, 'data_source_mode', value, 'derived'


class ConfigurationDiagnostics:
    def __init__(self, *, runtime: ConfigurationRuntime, repository: BusinessConfigurationRepository):
        self.runtime = runtime
        self.repository = repository
        self.instance = uuid4().hex[:12]

    def target_valid(self) -> bool:
        """Read and validate the saved row without publishing it or exposing its contents."""
        try:
            self.repository.read_verified_settings()
        except (ConfigurationNotInitialized, ConfigurationNotVerified, ValueError):
            return False
        # Connectivity failures propagate to the PostgreSQL observer, never to a false recovery.
        return True

    def load_state(self) -> str:
        return 'abnormal' if self.runtime.inspect()[1].error else 'healthy'

    def observed(self, _owner: str) -> dict:
        publication, status = self.runtime.inspect()
        # Settings references are immutable; never poll, acquire clients, or emit a credential digest.
        items = {key: dict(value=safe_value(value, key), source=publication.effective_sources.get(key, source),
                           restart_required=name in status.restart_required_fields)
                 for key, name, value, source in _fields(publication.services.settings)}
        return dict(format=2, items=items, observed_revision=status.target_revision,
                    processed_revision=publication.revision, hot_revision=status.hot_revision,
                    loaded_at=status.loaded_at, hot_loaded_at=status.hot_loaded_at,
                    error='configuration_unavailable' if status.error else None,
                    version=f'{self.instance}:{publication.revision}')

    def report(self, worker: dict) -> dict:
        saved, revision = self.repository.read_verified_settings()
        web = self.observed('')
        instances = [item for item in worker.get('consumer_instances', ())
                     if item.get('state') in {'running', 'stalled'}]
        representative = next((item for item in instances if item.get('state') == 'running'),
                              instances[0] if instances else worker)
        roles = {'web': {'state': 'running', 'configuration': web}, 'worker': representative,
                 **{name: worker.get('roles', {}).get(name) or {} for name in ('scheduler', 'automation')},
                 **{'consumer:' + item['instance_id']: item for item in instances}}
        versions, snapshots = {}, {}
        for role, details in roles.items():
            state = details.get('state', 'missing')
            report = details.get('configuration')
            current = state == 'running' and isinstance(report, dict) and report.get('format') == 2
            snapshots[role] = report if current else {}
            versions[role] = ({**({'state': state, 'available': current} if role != 'web' else {}), **{
                k: report.get(k) for k in ('loaded_at', 'hot_loaded_at', 'version', 'observed_revision',
                                           'processed_revision', 'hot_revision', 'error')}} if current else
                {'state': state, 'available': False})
        rows = []
        errors = []
        if worker.get('consumer_capacity_shortfall', 0):
            errors.append(f"Consumer运行数量不足：期望{worker['consumer_expected_count']}个，当前正常{worker['consumer_running_count']}个，请检查进程与心跳。")
        elif worker.get('state') == 'degraded':
            errors.append('Consumer运行异常，请检查当前实例与心跳。')
        for key, name, raw, origin in _fields(saved):
            public = safe_value(raw, key)
            values = {}
            restart = False
            for role, remote in snapshots.items():
                item = remote.get('items', {}).get(key)
                state, matches = 'error', False
                if item and not remote.get('error'):
                    processed = remote.get('processed_revision') == remote.get('observed_revision') == revision
                    pending = bool(item.get('restart_required')) and processed
                    restart |= pending
                    if not processed or pending:
                        state = 'pending'
                    elif role != 'web' and (name in DEPLOYMENT_FIELDS or origin == 'derived'):
                        # Presence markers can't prove equality of process-local deployment inputs.
                        comparable = public not in ('已配置', '未配置')
                        matches = comparable and item['value'] == public
                        state = ('effective' if matches else 'error') if comparable else 'unknown'
                    else:
                        matches = item['value'] == public
                        state = ('unconfigured' if public == '未配置' else 'effective') if matches else 'error'
                values[role] = {'value': item['value'] if item else '未知',
                                'source': source_label(item['source']) if item else '未知',
                                'matches_saved': matches, 'status': state}
            states = {v['status'] for v in values.values()}
            mismatch = any(v['status'] == 'effective' for v in values.values()) and any(
                snapshots[role] and v['status'] == 'error' and not snapshots[role].get('error') for role,v in values.items())
            overall = next((s for s in ('error', 'pending', 'unknown') if s in states), values['web']['status'])
            values['consumers'] = {r[9:]: values.pop(r) for r in list(values) if r.startswith('consumer:')}
            rows.append(dict(key=key, category=category(key), saved_value=public, saved_source=source_label(origin),
                             processes=values, status=overall, valid=True, process_mismatch=mismatch,
                             restart_required=restart, rule='有进程需重启后生效' if restart else
                             '等待各进程观察和处理已保存的配置；不比较凭据摘要'))
        versions['consumers'] = {r[9:]: versions.pop(r) for r in list(versions) if r.startswith('consumer:')}
        return dict(categories=CATEGORIES, items=rows, saved_revision=revision, errors=errors, processes=versions,
                    consistent=not errors and all(row['status'] in ('effective','unconfigured') for row in rows),
                    precedence='业务配置取自 PostgreSQL 已核验记录；部署参数取自进程环境、.env 或默认值。',
                    notes=['观察、处理与热加载是不同进度；冷字段和 SQL 容量需重启才能生效。',
                           '心跳缺失、过期或无法比较的部署凭据不能证明一致；诊断不会触发重新加载。'])

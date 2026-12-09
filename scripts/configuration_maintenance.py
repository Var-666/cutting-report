"""Explicit P3 maintenance. Never part of ordinary application startup."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import re
from collections.abc import Callable
from stat import S_IMODE, S_ISREG
from typing import Literal

from psycopg import sql

from app.config import DEPRECATED_ENV_KEYS, Settings
from app.configuration_loader import ENV_FIELDS, load_settings
from app.configuration_sources import read_env_file
from app.database.business_configuration import (
    BusinessConfigurationRepository, ConfigurationNotInitialized, ConfigurationRecord,
)
from app.database.postgres import PostgresDatabase, StateConnection
from app.database.postgres_migrations import (
    MIGRATION_LOCK, VERSIONS, MigrationError, assert_application_stopped, validate_predecessor_schema, validate_schema,
)
from app.models.business_configuration import (
    BusinessConfiguration, BusinessConfigurationError, STRUCTURED_SETTINGS, SWITCH_KEYS,
)
from app.services.runtime_settings_store import write_runtime_env


APP_ROLE = 'cutting_app'
MIGRATOR_ROLE = 'cutting_migrator'
TOOL_METADATA = frozenset({'_postgres_schema_migrations', 'business_configuration'})
ALLOWED_CONFIG_UPDATES = frozenset({'configuration', 'revision', 'updated_at', 'updated_by'})
SETTING_NAMES = frozenset(STRUCTURED_SETTINGS.get(key, key) for key in BusinessConfiguration.model_fields)
BUSINESS_KEYS = frozenset(ENV_FIELDS[name].metadata['env'] for name in SETTING_NAMES)


def add_commands(commands: argparse._SubParsersAction) -> None:
    capture = commands.add_parser('config-capture', help='封存实际运行中的受支持旧实例配置')
    capture.add_argument('--supervisor-pid', type=int, required=True)
    capture.add_argument('--docker-container')
    capture.add_argument('--diagnostics', type=Path, required=True)
    capture.add_argument('--startup-evidence', type=Path, required=True)
    capture.add_argument('--output', type=Path, required=True)
    precheck = commands.add_parser('config-precheck', help='只读核对旧配置和目标数据库')
    precheck.add_argument('--legacy-capture', type=Path, required=True)
    init = commands.add_parser('config-init', help='仅在新空库初始化显式配置')
    init.add_argument('--configuration', type=Path, required=True)
    init.add_argument('--app-password-file', type=Path, required=True)
    init.add_argument('--demo', action='store_true')
    migrate = commands.add_parser('config-migrate', help='停机后保存并核验旧配置')
    migrate.add_argument('--legacy-capture', type=Path, required=True)
    rollback = commands.add_parser('config-rollback', help='导出最新配置，可显式回退 017')
    rollback.add_argument('--legacy-capture', type=Path, required=True)
    rollback.add_argument('--output', type=Path, required=True)
    rollback.add_argument('--rollback-schema', action='store_true')
    rollback.add_argument('--confirm-stopped', action='store_true')


def private_text(path: Path) -> str:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), encoding='utf-8') as stream:
        info = os.fstat(stream.fileno())
        if not S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or S_IMODE(info.st_mode) & 0o077:
            raise MigrationError('维护输入必须是当前操作用户拥有、无组和其他用户权限的普通文件')
        return stream.read()


def _require_role(connection: StateConnection, role: str) -> None:
    row = connection.execute('SELECT current_user AS role').fetchone()
    if not row or row['role'] != role:
        raise MigrationError('数据库实际角色不符合本操作的权限要求')


def _lock(connection: StateConnection) -> None:
    _require_role(connection, MIGRATOR_ROLE)
    connection.execute('SELECT pg_advisory_xact_lock(%s)', (MIGRATION_LOCK,))


def _require_empty(connection: StateConnection) -> None:
    tables = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='app_state'").fetchall()
    for row in tables:
        name = row['tablename']
        if name not in TOOL_METADATA and connection.execute(
            sql.SQL('SELECT 1 FROM {} LIMIT 1').format(sql.Identifier('app_state', name))
        ).fetchone():
            raise MigrationError('发现已有应用状态，不能使用全新部署初始化命令')


def _require_no_legacy_configuration(deployment: Settings) -> None:
    if BUSINESS_KEYS.intersection(deployment.origin.process):
        raise MigrationError('启动环境已有旧业务配置，请使用旧配置迁移')
    for path in (deployment.project_root / '.env', deployment.runtime_settings_env_path):
        values, errors = read_env_file(path, environment={}, interpolate=False)
        if errors or any(value is not None for name, value in values.items() if name in BUSINESS_KEYS):
            raise MigrationError('发现旧业务配置或无法核验旧配置文件，不能视为全新部署')


def _existing(repository: BusinessConfigurationRepository) -> ConfigurationRecord | None:
    try:
        return repository.read(allow_unverified=True)
    except ConfigurationNotInitialized:
        return None


def _same_target(deployment: Settings, old: Settings) -> None:
    if ((deployment.postgres_host, deployment.postgres_port, deployment.postgres_database)
            != (old.postgres_host, old.postgres_port, old.postgres_database)):
        raise MigrationError('维护连接与旧应用的数据库地址、端口或库名不一致')
    if old.postgres_user != APP_ROLE or not old.postgres_password:
        raise MigrationError('旧应用未提供可核验的普通运行角色连接')


def _runtime_permissions(connection: StateConnection) -> None:
    row = connection.execute("""SELECT has_table_privilege('app_state.business_configuration', 'SELECT') AS readable,
        has_table_privilege('app_state.business_configuration', 'INSERT') AS insertable,
        has_table_privilege('app_state.business_configuration', 'DELETE') AS deletable,
        has_table_privilege('app_state.business_configuration', 'TRUNCATE') AS truncatable,
        has_schema_privilege('app_state', 'CREATE') AS can_create""").fetchone()
    columns = connection.execute("""SELECT column_name,
        has_column_privilege('app_state.business_configuration', column_name, 'UPDATE') AS writable
        FROM information_schema.columns WHERE table_schema='app_state' AND table_name='business_configuration'""").fetchall()
    if (not row or not row['readable'] or any(row[key] for key in ('insertable', 'deletable', 'truncatable', 'can_create'))
            or {entry['column_name'] for entry in columns if entry['writable']} != ALLOWED_CONFIG_UPDATES):
        raise MigrationError('普通运行角色的业务配置权限越界或不完整')


def _equivalent(actual: BusinessConfiguration, requested: BusinessConfiguration) -> bool:
    # Both values are typed, with original secrets; never compare redacted payloads.
    return actual == requested and actual.to_storage() == requested.to_storage()


def _prepare(database: PostgresDatabase, config: BusinessConfiguration, *,
             source: Literal['install', 'legacy_import']) -> ConfigurationRecord:
    with database.connect() as conn:
        _lock(conn)
        validate_schema(conn)
        repo = BusinessConfigurationRepository(database, connection=conn)
        current = _existing(repo)
        if current is not None:
            if current.initialized_by != source:
                raise MigrationError('业务配置已由不同流程初始化，禁止覆盖')
            if not current.verified_at and not _equivalent(current.configuration, config):
                raise MigrationError('未核验记录与本次输入不同，禁止覆盖')
            return current
        assert_application_stopped(conn)
        if source == 'install':
            _require_empty(conn)
        return repo.initialize(config, initialized_by=source, updated_by=MIGRATOR_ROLE)


def _finish(database: PostgresDatabase, runtime: Settings, record: ConfigurationRecord) -> dict:
    if record.verified_at:
        return {'state': 'already_verified', 'revision': record.revision, 'changed': False}
    # A failed connection, grant, or read leaves the committed row unverified for a controlled retry.
    with PostgresDatabase(runtime) as app_db, app_db.connect() as conn:
        _require_role(conn, APP_ROLE)
        validate_schema(conn)
        _runtime_permissions(conn)
        visible = BusinessConfigurationRepository(app_db, connection=conn).read(allow_unverified=True)
        if visible.revision != record.revision or not _equivalent(visible.configuration, record.configuration):
            raise MigrationError('运行角色读回结果与待核验记录不一致')
    with database.connect() as conn:
        _lock(conn)
        repo = BusinessConfigurationRepository(database, connection=conn)
        current = repo.read(allow_unverified=True)
        if current.revision != record.revision or not _equivalent(current.configuration, record.configuration):
            raise MigrationError('核验期间配置已改变，禁止完成迁移')
        verified = repo.mark_verified(expected_revision=record.revision)
    return {'state': 'verified', 'revision': verified.revision}


def _precheck(database: PostgresDatabase, configuration: BusinessConfiguration, sources: dict[str, str]) -> dict:
    with database.connect() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        _require_role(conn, MIGRATOR_ROLE)
        version = (validate_schema(conn) if conn.execute(
            'SELECT to_regclass(%s) AS name', ('app_state.business_configuration',)
        ).fetchone()['name'] else validate_predecessor_schema(conn))[-1]['version']
        current = _existing(BusinessConfigurationRepository(database, connection=conn)) if version == VERSIONS[-1] else None
    keys = BUSINESS_KEYS
    other = sources.keys() - keys
    prefixes = ('APP_', 'PRODUCTION_', 'DATABASE_', 'LLM_', 'SMTP_', 'SSO_', 'WORKER_', 'FILE_', 'DISPATCH_', 'AUTOMATION_')
    declared = {item.metadata['env'] for item in ENV_FIELDS.values()} | DEPRECATED_ENV_KEYS
    unknown = sorted(key for key in other - declared if key.startswith(prefixes) and re.fullmatch('[A-Z0-9_]+', key))
    if unknown:
        raise MigrationError('旧配置存在未识别的业务键：' + '、'.join(unknown))
    return {'schema': version,
        'state': 'verified' if current and current.verified_at else 'pending' if current else 'uninitialized',
        'migration_requires_schema': version != VERSIONS[-1],
        'config_fields': len(keys), 'data_sources': len(configuration.database_sources),
        'enabled_sources': sum(entry.enabled for entry in configuration.database_sources),
        'sources_by_engine': {engine: sum(entry.engine == engine for entry in configuration.database_sources)
                              for engine in ('sqlserver', 'mysql')},
        'sources_with_credentials': sum(bool(entry.password.get_secret_value()) for entry in configuration.database_sources),
        'ignored_retired_keys': sorted(other & DEPRECATED_ENV_KEYS),
        'lines': len(configuration.production_lines.lines),
        'enabled_lines': sum(line.enabled for line in configuration.production_lines.lines),
        'sources': {key: sources.get(key, 'default') for key in sorted(keys)},
        'other_environment_count': len(other)}


def _write_private_text(path: Path, value: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def _export(record: ConfigurationRecord, old: Settings, root: Path) -> None:
    initial_environment = {**old.origin.process}
    if initial_environment.get('PYTHON_DOTENV_DISABLED', '').casefold() in {'1', 'true', 't', 'yes', 'y'}:
        raise MigrationError('旧实例禁用配置文件读取，不能安全导出为旧运行文件')
    effective = record.configuration.to_settings(old)
    nullable = {field for field in SWITCH_KEYS if getattr(record.configuration, field) is None}
    pure_derived = {'energy_api_enabled', 'sso_enabled', 'magic_box_enabled'}
    values = {
        item.metadata['env']: (
            str(value).lower() if isinstance(value, bool)
            else ','.join(value) if isinstance(value, tuple) else value
        )
        for field, item in ENV_FIELDS.items() if field not in nullable | pure_derived
        for value in (getattr(effective, field),)
    }
    root.mkdir(mode=0o700, exist_ok=False)
    path = root / 'data/settings.env'
    write_runtime_env(path, values)
    parsed = load_settings(root, initial_environment)
    if not _equivalent(BusinessConfiguration.from_settings(parsed), record.configuration):
        raise MigrationError('旧配置导出重新解析后不等价，禁止回退 Schema')
    _write_private_text(root / 'export.json', json.dumps({'revision': record.revision, 'format': 'p2-settings-v1'}) + '\n')


def _rollback(database: PostgresDatabase, old: Settings, args: argparse.Namespace,
              stop_check: Callable[[], None]) -> dict:
    if args.rollback_schema:
        if not args.confirm_stopped:
            raise MigrationError('回退 Schema 必须显式确认所有应用均已停机')
        stop_check()
    with database.connect() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        _require_role(conn, MIGRATOR_ROLE)
        validate_schema(conn)
        if args.rollback_schema:
            assert_application_stopped(conn)
        record = BusinessConfigurationRepository(database, connection=conn).read()
    _export(record, old, args.output)
    if args.rollback_schema:
        stop_check()
        with database.connect() as conn:
            _lock(conn)
            validate_schema(conn)
            assert_application_stopped(conn)
            conn.execute('SELECT singleton FROM business_configuration WHERE singleton=1 FOR UPDATE').fetchone()
            current = BusinessConfigurationRepository(database, connection=conn).read()
            if current.revision != record.revision or not _equivalent(current.configuration, record.configuration):
                raise MigrationError('导出期间配置已改变；保留 Schema，请重新导出')
            conn.execute('DROP TABLE app_state.business_configuration')
            conn.execute('DELETE FROM app_state._postgres_schema_migrations WHERE version=%s', (VERSIONS[-1],))
            validate_predecessor_schema(conn)
    return {'state': 'rolled_back' if args.rollback_schema else 'exported', 'revision': record.revision}


def run(args: argparse.Namespace, settings: Settings | None = None) -> dict:
    from legacy_configuration_capture import LegacyCaptureError, capture, read_capture

    try:
        if args.action == 'config-capture':
            capture(args.supervisor_pid, args.output, args.diagnostics, startup_evidence=args.startup_evidence,
                    docker_container=args.docker_container)
            return {'state': 'captured'}
        if settings is None or settings.postgres_user != MIGRATOR_ROLE:
            raise MigrationError('配置维护须使用专用维护角色')
        if args.action == 'config-init':
            _require_no_legacy_configuration(settings)
            config = BusinessConfiguration.from_storage(json.loads(private_text(args.configuration)), deployment=settings)
            if (config.data_source_mode == 'demo') != args.demo or not config.data_source_mode:
                raise MigrationError('必须显式选择正式或演示模式，演示须同时提供 --demo')
            password = private_text(args.app_password_file)
            if not password:
                raise MigrationError('普通运行角色凭据文件不能为空')
            runtime = replace(settings, postgres_user=APP_ROLE, postgres_password=password)
            with PostgresDatabase(settings) as database:
                return _finish(database, runtime, _prepare(database, config, source='install'))
        captured = read_capture(args.legacy_capture)
        _same_target(settings, captured.settings)
        with PostgresDatabase(settings) as database:
            if args.action == 'config-precheck':
                return _precheck(database, captured.configuration, dict(captured.sources))
            if args.action == 'config-rollback':
                if not args.rollback_schema:
                    return _rollback(database, captured.settings, args, captured.assert_stopped)
                if not args.confirm_stopped:
                    raise MigrationError('回退 Schema 必须显式确认所有应用均已停机')
                with captured.stopped_guard():
                    return _rollback(database, captured.settings, args, captured.assert_stopped)
            with captured.stopped_guard():
                _precheck(database, captured.configuration, dict(captured.sources))
                return _finish(database, captured.settings, _prepare(database, captured.configuration, source='legacy_import'))
    except (LegacyCaptureError, BusinessConfigurationError) as exc:
        raise MigrationError(str(exc)) from None
    except (json.JSONDecodeError, UnicodeError):
        raise MigrationError('受保护的输入文件格式无效') from None

"""Explicit P3 maintenance. Never part of ordinary application startup."""
from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import replace
from pathlib import Path
from stat import S_IMODE, S_ISDIR, S_ISREG
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal

from app.config import ENV_FIELDS, Settings
from app.configuration.legacy import read_env_file
from app.database.business_configuration import (
    BusinessConfigurationRepository,
    ConfigurationNotInitialized,
    ConfigurationRecord,
    ConfigurationRevisionConflict,
)
from app.database.postgres import PostgresDatabase, StateConnection, validate_application_role
from app.database.postgres_migrations import (
    DIRECTORY,
    MIGRATION_LOCK,
    P2_VERSIONS,
    VERSIONS,
    MigrationError,
    assert_application_stopped,
    validate_maintenance_schema,
    validate_predecessor_schema,
    validate_schema,
)
from app.database.source_registry import DatabaseSourceRegistry
from app.deployment_configuration import DeploymentConfiguration
from app.device_config import load_line_catalog
from app.models.business_configuration import (
    STRUCTURED_SETTINGS,
    SWITCH_KEYS,
    BusinessConfiguration,
    BusinessConfigurationError,
)
from app.models.sso import account_bindings
from app.runtime.configuration import validate_configuration_privileges
from app.runtime.database import configured_line_catalog, source_bindings
from app.services.runtime_settings_store import write_runtime_env
from psycopg import sql
from psycopg.types.json import Jsonb

if TYPE_CHECKING:
    from scripts.legacy_configuration_capture import LegacyCapture

APP_ROLE = 'cutting_app'
MIGRATOR_ROLE = 'cutting_migrator'
TOOL_METADATA = frozenset({'_postgres_schema_migrations', 'business_configuration'})
SETTING_NAMES = frozenset(STRUCTURED_SETTINGS.get(key, key) for key in BusinessConfiguration.model_fields if key not in {'magic_box', 'alarm_report_enabled', 'dispatch_catalog_mode'})
BUSINESS_KEYS = frozenset(ENV_FIELDS[name].metadata['env'] for name in SETTING_NAMES)
RETIRED_KEYS = frozenset({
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
}) | {
    f'{prefix}_SQLSERVER_{field}'
    for prefix in ('FILE', 'WORKER')
    for field in ('DATABASE', 'DRIVER', 'ENCRYPT', 'HOST', 'PASSWORD', 'PORT',
                  'TRUST_SERVER_CERTIFICATE', 'USERNAME')
}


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
    for parser in (init, migrate):
        parser.add_argument('--recover-pending-to', type=Path, metavar='NEW_PRIVATE_FILE',
                            help='停机时归档并替换同一初始化流程的未核验首版记录')
    rollback = commands.add_parser('config-rollback', help='导出最新配置，可显式回退至 016')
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


def _require_no_legacy_configuration(deployment: Settings | DeploymentConfiguration) -> None:
    if BUSINESS_KEYS.intersection(os.environ) or (isinstance(deployment, Settings)
            and BUSINESS_KEYS.intersection(deployment.origin.process)):
        raise MigrationError('启动环境已有旧业务配置，请使用旧配置迁移')
    for path in (deployment.project_root / '.env', deployment.project_root / 'data/settings.env'):
        values, errors = read_env_file(path, environment={}, interpolate=False)
        if errors or any(value is not None for name, value in values.items() if name in BUSINESS_KEYS):
            raise MigrationError('发现旧业务配置或无法核验旧配置文件，不能视为全新部署')


def _existing(repository: BusinessConfigurationRepository) -> ConfigurationRecord | None:
    try:
        return repository.read(allow_unverified=True)
    except ConfigurationNotInitialized:
        return None


def _same_target(deployment: Settings | DeploymentConfiguration, old: Settings) -> None:
    if ((deployment.postgres_host, deployment.postgres_port, deployment.postgres_database)
            != (old.postgres_host, old.postgres_port, old.postgres_database)):
        raise MigrationError('维护连接与旧应用的数据库地址、端口或库名不一致')
    if old.postgres_user != APP_ROLE or not old.postgres_password:
        raise MigrationError('旧应用未提供可核验的普通运行角色连接')


def _equivalent(actual: BusinessConfiguration, requested: BusinessConfiguration) -> bool:
    # Both values are typed, with original secrets; never compare redacted payloads.
    return actual == requested and actual.to_storage() == requested.to_storage()


def _require_legacy_equivalence(old: Settings, configuration: BusinessConfiguration) -> None:
    actual = configuration.to_settings(old)
    scalars = (SETTING_NAMES - set(STRUCTURED_SETTINGS.values())) | {
        'energy_api_enabled', 'sso_enabled', 'magic_box_enabled', 'effective_data_source_mode',
    }
    mismatches = {name for name in scalars if getattr(old, name) != getattr(actual, name)}
    for name, env_key in SWITCH_KEYS.items():
        expected = getattr(old, name) if old.origin.sources.get(env_key) == 'data/settings.env' else None
        if getattr(configuration, name) is not expected:
            mismatches.add(name)
    if account_bindings(old.sso_account_bindings_json) != account_bindings(actual.sso_account_bindings_json):
        mismatches.add('sso_account_bindings')
    old_lines, new_lines = configured_line_catalog(old), configured_line_catalog(actual)
    if (load_line_catalog(old.production_lines_json) != load_line_catalog(actual.production_lines_json)
            or old_lines != new_lines or source_bindings(old, old_lines) != source_bindings(actual, new_lines)):
        mismatches.add('production_lines')
    old_sources = DatabaseSourceRegistry.from_json(old.database_sources_json)
    new_sources = DatabaseSourceRegistry.from_json(actual.database_sources_json)
    if old_sources.configs() != new_sources.configs() or any(
        old_sources.fingerprint(item.id) != new_sources.fingerprint(item.id)
        or old_sources.connection_identity(item.id) != new_sources.connection_identity(item.id)
        for item in old_sources.configs()
    ):
        mismatches.add('database_sources')
    if mismatches:
        raise MigrationError('旧配置与迁移配置生效语义不一致：' + '、'.join(sorted(mismatches)))


def _prepare(database: PostgresDatabase, config: BusinessConfiguration, *,
             source: Literal['install', 'legacy_import'], deployment: Settings | DeploymentConfiguration | None = None) -> ConfigurationRecord:
    with database.connect() as conn:
        _lock(conn)
        validate_schema(conn)
        repo = BusinessConfigurationRepository(database, connection=conn, deployment=deployment)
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


def _finish(database: PostgresDatabase, runtime: Settings | DeploymentConfiguration, record: ConfigurationRecord, *,
            legacy: Settings | None = None) -> dict:
    if record.verified_at:
        return {'state': 'already_verified', 'revision': record.revision, 'changed': False}
    # A failed connection, grant, or read leaves the committed row unverified for a controlled retry.
    with PostgresDatabase(runtime) as app_db, app_db.connect() as conn:
        try:
            validate_application_role(conn)
        except RuntimeError as exc:
            raise MigrationError(str(exc)) from exc
        validate_schema(conn)
        validate_configuration_privileges(conn)
        visible = BusinessConfigurationRepository(app_db, connection=conn).read(allow_unverified=True)
        if visible.revision != record.revision or not _equivalent(visible.configuration, record.configuration):
            raise MigrationError('运行角色读回结果与待核验记录不一致')
    if legacy is not None:
        _require_legacy_equivalence(legacy, visible.configuration)
    with database.connect() as conn:
        _lock(conn)
        repo = BusinessConfigurationRepository(database, connection=conn, deployment=runtime)
        try:
            verified = repo.mark_verified(expected_revision=visible.revision, expected_configuration=visible.configuration)
        except ConfigurationRevisionConflict as exc:
            raise MigrationError(str(exc)) from None
    return {'state': 'verified', 'revision': verified.revision}


def _precheck(database: PostgresDatabase, configuration: BusinessConfiguration, sources: dict[str, str]) -> dict:
    with database.connect() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        _require_role(conn, MIGRATOR_ROLE)
        version = validate_maintenance_schema(conn)[-1]['version']
        current = (conn.execute('SELECT verified_at FROM business_configuration WHERE singleton=1').fetchone()
                   if version != P2_VERSIONS[-1] else None)
    keys = BUSINESS_KEYS
    other = sources.keys() - keys
    prefixes = ('APP_', 'PRODUCTION_', 'DATABASE_', 'LLM_', 'SMTP_', 'SSO_', 'WORKER_', 'FILE_', 'DISPATCH_', 'AUTOMATION_')
    declared = {item.metadata['env'] for item in ENV_FIELDS.values()} | RETIRED_KEYS
    unknown = sorted(key for key in other - declared if key.startswith(prefixes) and re.fullmatch('[A-Z0-9_]+', key))
    if unknown:
        raise MigrationError('旧配置存在未识别的业务键：' + '、'.join(unknown))
    return {'schema': version,
        'state': 'verified' if current and current['verified_at'] else 'pending' if current else 'uninitialized',
        'migration_requires_schema': version != VERSIONS[-1],
        'config_fields': len(keys), 'data_sources': len(configuration.database_sources),
        'enabled_sources': sum(entry.enabled for entry in configuration.database_sources),
        'sources_by_engine': {engine: sum(entry.engine == engine for entry in configuration.database_sources)
                              for engine in ('sqlserver', 'mysql')},
        'sources_with_credentials': sum(bool(entry.password.get_secret_value()) for entry in configuration.database_sources),
        'ignored_retired_keys': sorted(other & RETIRED_KEYS),
        'lines': len(configuration.production_lines.lines),
        'enabled_lines': sum(line.enabled for line in configuration.production_lines.lines),
        'sources': {key: sources.get(key, 'default') for key in sorted(keys)},
        'other_environment_count': len(other)}


def _write_private_text(path: Path, value: str, *, parent: int | None = None) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def _recover_pending(database: PostgresDatabase, config: BusinessConfiguration, archive: Path, *,
                     source: Literal['install', 'legacy_import'], deployment: Settings | DeploymentConfiguration) -> ConfigurationRecord:
    def pending(conn: StateConnection, *, lock: bool) -> dict:
        row = conn.execute("""SELECT to_jsonb(b) AS snapshot FROM business_configuration b WHERE singleton=1"""
                           + (' FOR UPDATE' if lock else '')).fetchone()
        raw = row['snapshot'] if row else None
        if (not raw or raw['verified_at'] is not None or raw['revision'] != 1 or raw['initialized_by'] != source
                or raw['updated_by'] != MIGRATOR_ROLE or raw['updated_at'] != raw['initialized_at']):
            raise MigrationError('仅可恢复同一初始化流程、尚未核验且未被修改的首版记录')
        return raw

    with database.connect() as conn:
        _require_role(conn, MIGRATOR_ROLE)
        validate_schema(conn)
        assert_application_stopped(conn)
        original = pending(conn, lock=False)
        if source == 'install':
            _require_empty(conn)
    # Keep the file I/O outside the write transaction; recheck the exact archived row under lock.
    directory = os.open(archive.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if not S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or S_IMODE(info.st_mode) != 0o700:
            raise MigrationError('恢复归档目录必须由当前操作用户拥有且权限为 0700')
        _write_private_text(Path(archive.name), json.dumps(original, ensure_ascii=False) + '\n', parent=directory)
        os.fsync(directory)
    finally:
        os.close(directory)
    with database.connect() as conn:
        _lock(conn)
        validate_schema(conn)
        assert_application_stopped(conn)
        if pending(conn, lock=True) != original:
            raise MigrationError('待核验记录已改变，保留归档，请重新核对')
        if source == 'install':
            _require_empty(conn)
        values = config.to_storage()
        conn.execute('UPDATE business_configuration SET configuration=%s WHERE singleton=1', (Jsonb(values),))
        record = BusinessConfigurationRepository(database, connection=conn, deployment=deployment).read(allow_unverified=True)
        if not _equivalent(record.configuration, config):
            raise MigrationError('恢复配置写入后读回不一致')
        return record


def _export(record: ConfigurationRecord, captured: LegacyCapture, root: Path) -> None:
    effective = record.configuration.to_settings(captured.settings)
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
    # Stage privately. Neither a failed replay nor a successful export publishes the old root .env.
    with TemporaryDirectory() as directory:
        path = Path(directory) / 'data/settings.env'
        write_runtime_env(path, values)
        runtime_text = path.read_text(encoding='utf-8')
        if not _equivalent(captured.replay_export(runtime_text), record.configuration):
            raise MigrationError('旧配置导出重新解析后不等价，禁止回退 Schema')
    root.mkdir(mode=0o700, exist_ok=False)
    (root / 'data').mkdir(mode=0o700)
    _write_private_text(root / 'data/settings.env', runtime_text)
    _write_private_text(root / 'export.json', json.dumps({'revision': record.revision, 'format': 'p2-settings-v1'}) + '\n')


def _rollback(database: PostgresDatabase, captured: LegacyCapture, args: argparse.Namespace) -> dict:
    old = captured.settings
    if args.rollback_schema:
        if not args.confirm_stopped:
            raise MigrationError('回退 Schema 必须显式确认所有应用均已停机')
        captured.assert_stopped()
    with database.connect() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        _require_role(conn, MIGRATOR_ROLE)
        validate_schema(conn)
        if args.rollback_schema:
            assert_application_stopped(conn)
        record = BusinessConfigurationRepository(database, connection=conn, deployment=old).read()
    _export(record, captured, args.output)
    if args.rollback_schema:
        captured.assert_stopped()
        with database.connect() as conn:
            _lock(conn)
            validate_schema(conn)
            assert_application_stopped(conn)
            conn.execute('SELECT singleton FROM business_configuration WHERE singleton=1 FOR UPDATE').fetchone()
            current = BusinessConfigurationRepository(database, connection=conn, deployment=old).read()
            if current.revision != record.revision or not _equivalent(current.configuration, record.configuration):
                raise MigrationError('导出期间配置已改变；保留 Schema，请重新导出')
            if conn.execute('SELECT 1 FROM users WHERE access_role_id IS NOT NULL LIMIT 1').fetchone():
                raise MigrationError('仍有账号使用自定义角色，禁止回退到不支持权限范围的版本')
            conn.execute('ALTER TABLE users DROP COLUMN access_role_id')
            conn.execute('DROP TABLE access_roles, access_audits')
            conn.execute('ALTER TABLE email_deliveries DROP COLUMN archive_rebuild_count')
            conn.execute('ALTER TABLE cutting_dispatches DROP COLUMN catalog_revision')
            conn.execute('ALTER TABLE pdm_catalog_files DROP COLUMN catalog_revision')
            conn.execute('DROP TABLE app_state.project_issues')
            conn.execute('DROP TABLE app_state.pdm_project_preferences')
            conn.execute('ALTER TABLE alarm_reports DROP COLUMN source_name')
            conn.execute('ALTER TABLE scheduled_report_runs DROP COLUMN report_scope')
            conn.execute('DROP TABLE app_state.business_configuration')
            # The old 016 binary requires the original empty tables. Never replay the
            # 012 evidence backfill or overwrite the independent monitor's history.
            for version in ('010_operations', '011_operations_projection', '013_operations_data_quality'):
                conn.execute((DIRECTORY / f'{version}.sql').read_text(), prepare=False)
            conn.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON system_incidents, operations_samples TO cutting_app')
            conn.execute('DELETE FROM app_state._postgres_schema_migrations WHERE version = ANY(%s)',
                         (list(VERSIONS[len(P2_VERSIONS):]),))
            validate_predecessor_schema(conn)
    return {'state': 'rolled_back' if args.rollback_schema else 'exported', 'revision': record.revision}


def run(args: argparse.Namespace, settings: Settings | DeploymentConfiguration | None = None) -> dict:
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
                record = (_recover_pending(database, config, args.recover_pending_to, source='install', deployment=runtime)
                          if args.recover_pending_to else _prepare(database, config, source='install', deployment=runtime))
                return _finish(database, runtime, record)
        captured = read_capture(args.legacy_capture)
        _same_target(settings, captured.settings)
        with PostgresDatabase(settings) as database:
            if args.action == 'config-precheck':
                _require_legacy_equivalence(captured.settings, captured.configuration)
                return _precheck(database, captured.configuration, dict(captured.sources))
            if args.action == 'config-rollback':
                if not args.rollback_schema:
                    return _rollback(database, captured, args)
                if not args.confirm_stopped:
                    raise MigrationError('回退 Schema 必须显式确认所有应用均已停机')
                with captured.stopped_guard():
                    return _rollback(database, captured, args)
            with captured.stopped_guard():
                _require_legacy_equivalence(captured.settings, captured.configuration)
                _precheck(database, captured.configuration, dict(captured.sources))
                if args.recover_pending_to:
                    record = _recover_pending(database, captured.configuration, args.recover_pending_to,
                                              source='legacy_import', deployment=captured.settings)
                else:
                    record = _prepare(database, captured.configuration, source='legacy_import', deployment=captured.settings)
                return _finish(database, captured.settings, record, legacy=captured.settings)
    except (LegacyCaptureError, BusinessConfigurationError) as exc:
        raise MigrationError(str(exc)) from None
    except (json.JSONDecodeError, UnicodeError):
        raise MigrationError('受保护的输入文件格式无效') from None

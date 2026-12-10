"""Transactional singleton configuration; ordinary consumers cannot use pending data."""
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from app.config import Settings
from app.deployment_configuration import DeploymentConfiguration
from app.database.postgres import PostgresDatabase, PostgresRepository, StateConnection
from app.models.business_configuration import BusinessConfiguration


class ConfigurationNotInitialized(RuntimeError):
    pass


class ConfigurationNotVerified(RuntimeError):
    pass


class ConfigurationAlreadyInitialized(RuntimeError):
    pass


class ConfigurationRevisionConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class ConfigurationRecord:
    configuration: BusinessConfiguration = field(repr=False)
    revision: int
    initialized_by: str
    verified_at: datetime | None
    initialized_at: datetime
    updated_at: datetime
    updated_by: str


def _require_record(row: DictRow | None, *, allow_unverified: bool) -> DictRow:
    if row is None:
        raise ConfigurationNotInitialized('业务配置尚未初始化')
    if not allow_unverified and row['verified_at'] is None:
        raise ConfigurationNotVerified('业务配置尚未通过核验')
    return row


def _decode(row: DictRow | None, *, allow_unverified: bool, deployment: Settings | DeploymentConfiguration) -> ConfigurationRecord:
    row = _require_record(row, allow_unverified=allow_unverified)
    return ConfigurationRecord(
        BusinessConfiguration.from_storage(row['configuration'], deployment=deployment), row['revision'], row['initialized_by'],
        row['verified_at'], row['initialized_at'], row['updated_at'], row['updated_by'],
    )


def _locked(connection: StateConnection, *, allow_unverified: bool, deployment: Settings | DeploymentConfiguration) -> ConfigurationRecord:
    row = connection.execute('SELECT * FROM business_configuration WHERE singleton=1 FOR UPDATE').fetchone()
    return _decode(row, allow_unverified=allow_unverified, deployment=deployment)


class BusinessConfigurationRepository(PostgresRepository):
    def __init__(self, database: PostgresDatabase, *, connection: StateConnection | None = None,
                 deployment: Settings | DeploymentConfiguration | None = None) -> None:
        super().__init__(database, connection=connection)
        self._deployment = deployment if deployment is not None else database.settings

    @property
    def deployment(self) -> Settings | DeploymentConfiguration:
        return self._deployment

    def read(self, *, allow_unverified: bool = False) -> ConfigurationRecord:
        with self.connect() as connection:
            row = connection.execute('SELECT * FROM business_configuration WHERE singleton=1').fetchone()
            return _decode(row, allow_unverified=allow_unverified, deployment=self._deployment)

    def read_verified_settings(self) -> tuple[Settings, int]:
        """Decode the verified payload and its revision from the very same row."""
        with self.connect() as connection:
            row = connection.execute(
                'SELECT configuration, revision, verified_at FROM app_state.business_configuration WHERE singleton=1'
            ).fetchone()
            row = _require_record(row, allow_unverified=False)
            _, settings = BusinessConfiguration.validated_settings(row['configuration'], deployment=self._deployment)
            return settings, row['revision']

    def initialize(self, configuration: BusinessConfiguration, *,
                   initialized_by: Literal['install', 'legacy_import'], updated_by: str) -> ConfigurationRecord:
        if initialized_by not in ('install', 'legacy_import') or not updated_by.strip():
            raise ValueError('配置初始化来源和操作者必须有效')
        values = configuration.to_storage()
        with self.connect() as connection:
            inserted = connection.execute("""
                INSERT INTO business_configuration(singleton, revision, configuration, initialized_by, updated_by)
                VALUES(1, 1, %s, %s, %s) ON CONFLICT (singleton) DO NOTHING RETURNING revision
            """, (Jsonb(values), initialized_by, updated_by)).fetchone()
            if inserted is None:
                raise ConfigurationAlreadyInitialized('业务配置已初始化，禁止覆盖')
            record = _locked(connection, allow_unverified=True, deployment=self._deployment)
            if record.configuration.to_storage() != values:
                raise RuntimeError('业务配置写入后解码核对不一致')
            return record

    def mark_verified(self, *, expected_revision: int, expected_configuration: BusinessConfiguration) -> ConfigurationRecord:
        with self.connect() as connection:
            record = _locked(connection, allow_unverified=True, deployment=self._deployment)
            if (record.revision != expected_revision
                    or record.configuration.to_storage() != expected_configuration.to_storage()):
                raise ConfigurationRevisionConflict('配置内容或版本已变化，必须重新核验')
            if record.verified_at is not None:
                return record
            row = connection.execute("""UPDATE business_configuration SET verified_at=clock_timestamp()
                WHERE singleton=1 AND revision=%s AND verified_at IS NULL RETURNING *""",
                (expected_revision,)).fetchone()
            return _decode(row, allow_unverified=False, deployment=self._deployment)

    def update(self, changes: Mapping[str, object], *, updated_by: str) -> ConfigurationRecord:
        if {'production_lines', 'database_sources', 'sso_account_bindings'}.intersection(changes):
            raise ValueError('集合配置必须使用有作用域的管理操作')
        return self.mutate(lambda _: changes, updated_by=updated_by)

    def mutate(self, operation: Callable[[BusinessConfiguration], Mapping[str, object]], *,
               updated_by: str, expected_revision: int | None = None) -> ConfigurationRecord:
        """Run a pure change against the locked, verified version. No I/O in the callback."""
        if not updated_by.strip():
            raise ValueError('配置更新必须有操作者')
        with self.connect() as connection:
            record = _locked(connection, allow_unverified=False, deployment=self._deployment)
            if expected_revision is not None and record.revision != expected_revision:
                raise ConfigurationRevisionConflict('配置版本已变化，请重新读取后保存')
            changes = operation(record.configuration)
            candidate = record.configuration.with_changes(changes, deployment=self._deployment).to_storage()
            if candidate == record.configuration.to_storage():
                return record
            row = connection.execute("""UPDATE business_configuration SET configuration=%s,
                revision=revision+1, updated_at=clock_timestamp(), updated_by=%s
                WHERE singleton=1 AND verified_at IS NOT NULL RETURNING *""",
                (Jsonb(candidate), updated_by)).fetchone()
            return _decode(row, allow_unverified=False, deployment=self._deployment)

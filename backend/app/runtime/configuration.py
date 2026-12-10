"""Explicit P4-A read boundary; not installed as a runtime startup or hot-reload path."""
from dataclasses import dataclass, field

from psycopg import Error as PostgresError

from app.config import Settings
from app.database.business_configuration import BusinessConfigurationRepository
from app.database.postgres import PostgresDatabase, StateConnection, validate_application_role
from app.database.postgres_migrations import MigrationError, validate_schema
from app.deployment_configuration import DeploymentConfiguration


@dataclass(frozen=True, slots=True)
class VerifiedConfigurationSnapshot:
    settings: Settings = field(repr=False)
    revision: int


def _check_configuration_privileges(connection: StateConnection) -> None:
    table = 'app_state.business_configuration'
    privileges = connection.execute("""
        SELECT session_user=current_user AND NOT rolreplication AND NOT rolbypassrls
                   AND NOT pg_has_role(current_user, 'cutting_migrator', 'SET') AS ordinary,
               has_table_privilege(%s, 'SELECT') AS readable,
               has_table_privilege(%s, 'UPDATE, DELETE, TRUNCATE, TRIGGER, MAINTAIN') AS excessive,
               has_any_column_privilege(%s, 'INSERT, REFERENCES, SELECT WITH GRANT OPTION, UPDATE WITH GRANT OPTION') AS extra_column,
               ARRAY(SELECT a.attname FROM pg_attribute a
                     WHERE a.attrelid=%s::regclass AND a.attnum>0 AND NOT a.attisdropped
                       AND has_column_privilege(a.attrelid,a.attnum,'UPDATE')) AS writable
        FROM pg_roles WHERE rolname=current_user
        """, (table, table, table, table)).fetchone()
    if (not privileges or not privileges['ordinary'] or not privileges['readable'] or privileges['excessive'] or privileges['extra_column']
            or set(privileges['writable']) != {'configuration', 'revision', 'updated_at', 'updated_by'}):
        raise MigrationError('普通运行角色的业务配置权限越界或不完整')


def read_verified_snapshot(database: PostgresDatabase, deployment: DeploymentConfiguration) -> VerifiedConfigurationSnapshot:
    """Borrow one transaction from the caller-owned pool; never open, close or replace it."""
    if (deployment.postgres_user != 'cutting_app'
            or database.identity != (deployment.postgres_host, deployment.postgres_port, deployment.postgres_database)):
        raise ValueError('部署目标与普通应用状态库不一致')
    try:
        with database.connect(repeatable_read=True) as connection:
            validate_application_role(connection)
            validate_schema(connection)
            _check_configuration_privileges(connection)
            repo = BusinessConfigurationRepository(database, connection=connection, deployment=deployment)
            settings, revision = repo.read_verified_settings()
    except PostgresError:
        raise RuntimeError('无法读取已核验的 PostgreSQL 业务配置') from None
    return VerifiedConfigurationSnapshot(settings, revision)

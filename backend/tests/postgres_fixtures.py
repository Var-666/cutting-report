"""Explicit PostgreSQL integration fixture; creates/drops only randomly named test DBs."""
from contextlib import contextmanager
from dataclasses import replace
import os
from pathlib import Path
from uuid import uuid4
import psycopg
from psycopg_pool import ConnectionPool
from psycopg import sql
import pytest
from app.database.postgres import PostgresDatabase
from app.database.postgres_migrations import DIRECTORY, apply_migrations
from tests.database_test_config import database_test_port
from tests.line_fixtures import configuration

RUNTIME_GRANTS = Path(__file__).resolve().parents[2] / 'scripts/postgres/grant_runtime.sql'


def restore_016_fixture(connection) -> None:
    """Reconstruct the historical schema in an empty, isolated fixture."""
    connection.execute('ALTER TABLE alarm_reports DROP COLUMN source_name')
    connection.execute('ALTER TABLE scheduled_report_runs DROP COLUMN report_scope')
    connection.execute('DROP TABLE business_configuration')
    for version in ('010_operations', '011_operations_projection', '013_operations_data_quality'):
        connection.execute((DIRECTORY / f'{version}.sql').read_text(), prepare=False)
    connection.execute("DELETE FROM _postgres_schema_migrations WHERE version IN "
                       "('017_business_configuration','018_remove_system_operations','019_report_sources')")
    connection.execute(RUNTIME_GRANTS.read_text().replace('BEGIN;', '').replace('COMMIT;', ''), prepare=False)


def postgres_admin_options() -> dict[str, str | int]:
    return dict(host='127.0.0.1', port=database_test_port('TEST_POSTGRES_PORT'), user='postgres',
                password=os.environ.get('TEST_POSTGRES_PASSWORD', 'p5-isolated-test-only'), dbname='p5_test',
                connect_timeout=2)


@contextmanager
def temporary_postgres_database(*, owner: str):
    name = 'cutting_test_' + uuid4().hex
    admin = postgres_admin_options()
    with psycopg.connect(**admin, autocommit=True) as connection:
        connection.execute(sql.SQL('CREATE DATABASE {} OWNER {}').format(sql.Identifier(name), sql.Identifier(owner)))
    try:
        yield name, admin
    finally:
        with psycopg.connect(**admin, autocommit=True) as connection:
            connection.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))


@contextmanager
def provisioned_postgres_state(tmp_path, **settings):
    with temporary_postgres_database(owner='cutting_migrator') as (name, admin):
        cfg = configuration(
            tmp_path, app_env='test', postgres_host='127.0.0.1', postgres_port=int(admin['port']),
            postgres_database=name, postgres_user='cutting_app', postgres_password='p5-app-test-only',
            postgres_pool_max_size=8, postgres_connect_timeout_seconds=2, **settings,
        )
        migrator = replace(cfg, postgres_user='cutting_migrator', postgres_password='p5-migrator-test-only')
        with PostgresDatabase(migrator) as database:
            apply_migrations(database)
            with database.connect() as connection:
                connection.execute('GRANT USAGE ON SCHEMA app_state TO cutting_app')
                grants = RUNTIME_GRANTS.read_text().replace('BEGIN;', '').replace('COMMIT;', '')
                connection.execute(grants, prepare=False)
        with PostgresDatabase(cfg) as database:
            database.check_runtime()
            yield database, cfg, migrator


def _isolated_state(tmp_path, monkeypatch):
    pools = []
    original_open = ConnectionPool.open

    def opened(pool, *args, **kwargs):
        pools.append(pool)
        return original_open(pool, *args, **kwargs)

    monkeypatch.setattr(ConnectionPool, 'open', opened)
    with provisioned_postgres_state(tmp_path) as state:
        try:
            yield state
        finally:
            for pool in reversed(pools):
                pool.close()


@pytest.fixture
def postgres_state(tmp_path, monkeypatch):
    yield from _isolated_state(tmp_path, monkeypatch)


@pytest.fixture
def baseline_state(tmp_path, monkeypatch):
    yield from _isolated_state(tmp_path / 'baseline', monkeypatch)


@pytest.fixture
def state_database(postgres_state):
    from app.database.llm_usage import LlmUsageRepository
    LlmUsageRepository(postgres_state[0]).initialize()
    return postgres_state[0]


def state_settings(configuration, state):
    """Bind an existing business fixture to its isolated state DB, preserving sources."""
    from dataclasses import fields
    return replace(configuration, **{item.name:getattr(state[1],item.name)
                                    for item in fields(type(configuration)) if item.name.startswith('postgres_')})


@contextmanager
def reject_write(postgres_state, table: str, *, event: str = 'UPDATE', when: str = 'TRUE', skip: bool = False):
    """Fail a specific write in the isolated DB while exercising the real transaction and rollback."""
    with PostgresDatabase(postgres_state[2]) as owner:
        with owner.connect() as conn:
            action = "RETURN NULL" if skip else "RAISE EXCEPTION 'secret-detail' USING ERRCODE = '08006'"
            conn.execute(sql.SQL("""
                CREATE FUNCTION reject_test_write() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    {};
                END $$""").format(sql.SQL(action)))
            conn.execute(sql.SQL("""
                CREATE TRIGGER reject_test_write BEFORE {} ON {} FOR EACH ROW
                WHEN ({}) EXECUTE FUNCTION reject_test_write()
            """).format(sql.SQL(event), sql.Identifier(table), sql.SQL(when)))
        try:
            yield
        finally:
            with owner.connect() as conn:
                conn.execute(sql.SQL("DROP TRIGGER reject_test_write ON {}").format(sql.Identifier(table)))
                conn.execute("DROP FUNCTION reject_test_write()")

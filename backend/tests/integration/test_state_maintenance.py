from dataclasses import replace

import pytest
from psycopg.errors import InsufficientPrivilege

from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.database.postgres import PostgresDatabase
from app.database.postgres_migrations import (
    MigrationError,
    apply_migrations,
    prepare_consumers,
)
from tests.site import Site


@pytest.fixture
def maintenance(site: Site):
    owner = replace(
        site.settings, postgres_user="cutting_migrator", postgres_password="p5-migrator-test-only"
    )
    with PostgresDatabase(owner) as database:
        yield database


def test_runtime_role_cannot_install_tables_delete_configuration_or_reset_workers(site: Site):
    with pytest.raises(InsufficientPrivilege), site.db.connect() as connection:
        connection.execute("CREATE TABLE app_state.unexpected(id int)")
    with pytest.raises(InsufficientPrivilege), site.db.connect() as connection:
        connection.execute("DELETE FROM business_configuration")
    with pytest.raises(MigrationError):
        prepare_consumers(site.db)


def test_missing_migration_is_not_silently_reinstalled_during_upgrade(maintenance):
    version = "015_dispatch_uploaded_file_name"
    with maintenance.connect() as connection:
        assert (
            connection.execute(
                "DELETE FROM _postgres_schema_migrations WHERE version=%s", (version,)
            ).rowcount
            == 1
        )
    with pytest.raises(MigrationError), maintenance.connect() as connection:
        apply_migrations(connection, require_stopped=True)
    with maintenance.connect() as connection:
        assert (
            connection.execute(
                "SELECT 1 FROM _postgres_schema_migrations WHERE version=%s", (version,)
            ).fetchone()
            is None
        )


def test_maintenance_only_recovers_interrupted_work_after_the_worker_has_stopped(site: Site, maintenance):
    queue = CoordinationRepository(site.db)
    lease = queue.acquire(CONSUMER_LEASE, ttl=60)
    assert queue.request_refresh("Cutter01", "2026-09", source_fingerprint="source-a")
    task = queue.claim_task(lease, analysis=False)
    with pytest.raises(MigrationError):
        prepare_consumers(maintenance)
    assert queue.task_counts() == {"running": 1}
    queue.release(CONSUMER_LEASE, lease)
    assert prepare_consumers(maintenance)["background"] == 1
    assert prepare_consumers(maintenance)["background"] == 0
    owner = queue.acquire(CONSUMER_LEASE, ttl=60)
    queue.admit_deferred()
    recovered = queue.claim_task(owner, analysis=False)
    assert recovered["task_id"] == task["task_id"]
    assert recovered["payload"]["source_fingerprint"] == "source-a"

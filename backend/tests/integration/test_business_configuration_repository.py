"""P3 storage contract against real, isolated PostgreSQL runtime/maintenance roles."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from psycopg.errors import InsufficientPrivilege
import pytest

from app.database.business_configuration import (
    BusinessConfigurationRepository as Repository, ConfigurationAlreadyInitialized,
    ConfigurationNotInitialized, ConfigurationNotVerified, ConfigurationRevisionConflict,
)
from app.database.postgres import PostgresDatabase
from app.database.postgres_migrations import (
    MigrationError, apply_migrations, validate_maintenance_schema, validate_predecessor_schema, validate_schema,
)
from app.models.business_configuration import BusinessConfiguration
from tests.postgres_fixtures import RUNTIME_GRANTS


def test_pending_verified_and_idempotent_edits(postgres_state):
    db, settings, maintenance = postgres_state
    original = BusinessConfiguration.from_settings(settings)
    app = Repository(db)
    with pytest.raises(ConfigurationNotInitialized):
        app.read()
    with PostgresDatabase(maintenance) as owner:
        admin = Repository(owner)
        pending = admin.initialize(original, initialized_by='legacy_import', updated_by='migration')
        assert pending.revision == 1 and pending.verified_at is None
        with pytest.raises(ConfigurationAlreadyInitialized):
            admin.initialize(original, initialized_by='install', updated_by='other')
        assert app.read(allow_unverified=True) == pending
        with pytest.raises(ConfigurationNotVerified):
            app.read()
        with pytest.raises(ConfigurationNotVerified):
            app.update({}, updated_by='x')
        with pytest.raises(ConfigurationRevisionConflict):
            admin.mark_verified(expected_revision=2, expected_configuration=original)
        with pytest.raises(InsufficientPrivilege):
            app.mark_verified(expected_revision=1, expected_configuration=original)
        verified = admin.mark_verified(expected_revision=1, expected_configuration=original)
        assert verified.verified_at and app.read() == verified
        assert admin.mark_verified(expected_revision=1, expected_configuration=original) == verified
        assert app.update({}, updated_by='other') == verified
        changed = app.update({'smtp_host': 'test-only.invalid'}, updated_by='admin1')
        assert changed.revision == 2 and changed.updated_by == 'admin1'
        assert changed.initialized_at == pending.initialized_at
        assert changed.verified_at == verified.verified_at
        assert app.update({'smtp_host': 'test-only.invalid'}, updated_by='other') == changed


def test_runtime_grants_are_column_scoped(postgres_state):
    db, settings, _ = postgres_state
    with pytest.raises(InsufficientPrivilege):
        Repository(db).initialize(BusinessConfiguration.from_settings(settings),
                                  initialized_by='install', updated_by='app')
    with db.connect() as c:
        grants = c.execute("""SELECT has_table_privilege(current_user,'business_configuration',p)
            AS granted FROM unnest(ARRAY['INSERT','DELETE','TRUNCATE','UPDATE']) p""").fetchall()
        assert not any(row['granted'] for row in grants)
        columns = c.execute("""SELECT column_name FROM information_schema.column_privileges
            WHERE grantee=current_user AND table_schema='app_state' AND table_name='business_configuration'
            AND privilege_type='UPDATE'""").fetchall()
        assert {r['column_name'] for r in columns} == {'revision','configuration','updated_at','updated_by'}


def test_concurrent_disjoint_updates_preserve_both_edits(postgres_state):
    db, settings, maintenance = postgres_state
    original = BusinessConfiguration.from_settings(settings)
    with PostgresDatabase(maintenance) as owner:
        admin = Repository(owner)
        admin.initialize(original, initialized_by='install', updated_by='installer')
        admin.mark_verified(expected_revision=1, expected_configuration=original)
    barrier = Barrier(2)
    app = Repository(db)
    def write(change):
        barrier.wait(timeout=10)
        return app.update(change, updated_by='concurrent').revision
    with ThreadPoolExecutor(max_workers=2) as executor:
        revisions = list(executor.map(write, [{'smtp_host':'first.test.invalid'}, {'smtp_port':2526}]))
    final = app.read()
    assert sorted(revisions) == [2,3]
    assert final.configuration.smtp_host == 'first.test.invalid' and final.configuration.smtp_port == 2526


def test_maintenance_accepts_exact_016_or_017_but_runtime_requires_017(postgres_state):
    db, _, maintenance = postgres_state
    with PostgresDatabase(maintenance) as owner:
        with owner.connect() as c:
            c.execute("DROP TABLE business_configuration")
            c.execute("DELETE FROM _postgres_schema_migrations WHERE version='017_business_configuration'")
            assert len(validate_predecessor_schema(c)) == 16
            with pytest.raises(MigrationError, match='版本'):
                validate_schema(c)
            assert len(validate_maintenance_schema(c)) == 16
        with pytest.raises(MigrationError, match='版本'):
            db.check_runtime()
        with owner.connect() as c:
            c.execute("CREATE TABLE unexpected_test_only (id integer)")
            with pytest.raises(MigrationError, match='结构漂移'):
                validate_maintenance_schema(c)
        with owner.connect() as c:
            c.execute("DROP TABLE unexpected_test_only")
        assert len(apply_migrations(owner)) == 17
        with owner.connect() as c:
            c.execute(RUNTIME_GRANTS.read_text().replace('BEGIN;', '').replace('COMMIT;', ''), prepare=False)
        db.check_runtime()
        with owner.connect() as c:
            assert len(validate_maintenance_schema(c)) == 17
            assert len(validate_schema(c)) == 17
            with pytest.raises(MigrationError, match='版本'):
                validate_predecessor_schema(c)


def test_initialize_once_even_when_two_maintainers_race(postgres_state):
    _, settings, maintenance = postgres_state
    original = BusinessConfiguration.from_settings(settings)
    barrier = Barrier(2)
    with PostgresDatabase(maintenance) as owner:
        repo = Repository(owner)
        def initialize(actor):
            barrier.wait(timeout=10)
            try:
                return repo.initialize(original, initialized_by='install', updated_by=actor).updated_by
            except ConfigurationAlreadyInitialized:
                return None
        with ThreadPoolExecutor(max_workers=2) as executor:
            successes = [x for x in executor.map(initialize, ['first','second']) if x]
        assert len(successes) == 1
        pending = repo.read(allow_unverified=True)
        assert pending.updated_by == successes[0] and pending.revision == 1 and pending.verified_at is None


def test_bound_initialization_rolls_back_with_failed_caller_verification(postgres_state):
    db, settings, maintenance = postgres_state
    with (PostgresDatabase(maintenance) as owner, pytest.raises(RuntimeError, match='test verification failed'),
          owner.connect() as connection):
        repo = Repository(owner, connection=connection)
        pending = repo.initialize(BusinessConfiguration.from_settings(settings),
                                  initialized_by='legacy_import', updated_by='migration')
        assert repo.read(allow_unverified=True) == pending
        raise RuntimeError('test verification failed')
    with pytest.raises(ConfigurationNotInitialized):
        Repository(db).read(allow_unverified=True)


def test_mark_verified_rejects_content_changed_without_revision(postgres_state):
    db, settings, maintenance = postgres_state
    original = BusinessConfiguration.from_settings(settings)
    with PostgresDatabase(maintenance) as owner:
        admin = Repository(owner)
        admin.initialize(original, initialized_by='legacy_import', updated_by='migration')
        visible = Repository(db).read(allow_unverified=True)
        # Modify the writable JSONB column as the ordinary role, without touching revision.
        with db.connect() as connection:
            connection.execute("UPDATE business_configuration SET configuration = jsonb_set(configuration, '{report_data_cache_seconds}', '0')")
        with pytest.raises(ConfigurationRevisionConflict, match='配置内容'):
            admin.mark_verified(expected_revision=visible.revision, expected_configuration=visible.configuration)
        with pytest.raises(ConfigurationNotVerified):
            Repository(db).read()

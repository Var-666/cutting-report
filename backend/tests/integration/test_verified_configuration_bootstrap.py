"""Explicit P4-A reads against real PostgreSQL; neither legacy files nor test defaults may rescue a read."""
from dataclasses import FrozenInstanceError, replace

import pytest
from psycopg.errors import InsufficientPrivilege

from app.configuration_loader import load_settings
from app.database.business_configuration import (
    BusinessConfigurationRepository,
    ConfigurationNotInitialized,
    ConfigurationNotVerified,
)
from app.database.postgres import PostgresDatabase
from app.database.postgres_migrations import MigrationError, validate_predecessor_schema
from app.database.source_registry import DatabaseSourceRegistry
from app.deployment_configuration import read_deployment
from app.models.business_configuration import BusinessConfiguration, BusinessConfigurationError
from app.runtime.configuration import read_verified_snapshot
from app.services.runtime_settings_store import write_runtime_env
from tests.line_fixtures import configuration


def deployment_for(root, cfg):
    process = {'APP_ENV': 'production', 'APP_TIMEZONE': 'UTC', 'APP_VERSION': 'bootstrap-fixture',
               'POSTGRES_HOST': cfg.postgres_host, 'POSTGRES_PORT': str(cfg.postgres_port),
               'POSTGRES_DATABASE': cfg.postgres_database, 'POSTGRES_USER': cfg.postgres_user,
               'POSTGRES_PASSWORD': cfg.postgres_password, 'LLM_API_KEY': 'legacy-process-key'}
    # This is a working P2 configuration, deliberately distinct from the stored SQL Server mode.
    legacy = configuration(root)
    write_runtime_env(root / 'data/settings.env', {
        'APP_DATA_SOURCE_MODE': 'demo', 'REPORT_DATA_CACHE_SECONDS': '73',
        'PRODUCTION_LINES_JSON': legacy.production_lines_json, 'DATABASE_SOURCES_JSON': legacy.database_sources_json,
    })
    assert load_settings(root, process).effective_data_source_mode == 'demo'
    return read_deployment(root, process)


def verified(repository, old):
    candidate = BusinessConfiguration.from_settings(old)
    pending = repository.initialize(candidate, initialized_by='legacy_import', updated_by='test-maintainer')
    return repository.mark_verified(expected_revision=pending.revision, expected_configuration=candidate)


def test_snapshot_preserves_production_context_revision_and_borrowed_pool(postgres_state, tmp_path, caplog, capsys):
    _, cfg, maintenance = postgres_state
    deployment = deployment_for(tmp_path, cfg)
    original = configuration(tmp_path, real=True, welding=True, report_data_cache_seconds=91,
                             llm_api_key='stored-llm-canary', smtp_password='stored-smtp-canary')
    with PostgresDatabase(maintenance) as owner:
        verified(BusinessConfigurationRepository(owner), original)
    # Production may open its one pool directly from deployment inputs (no placeholder business mode).
    with PostgresDatabase(deployment) as app:
        assert read_verified_snapshot(app, deployment).revision == 1
    with PostgresDatabase(replace(cfg, postgres_pool_max_size=1)) as borrowed:
        snapshot = read_verified_snapshot(borrowed, deployment)
        assert snapshot.revision == 1
        settings = snapshot.settings
        assert (settings.app_env, settings.timezone, settings.app_version) == ('production', 'UTC', 'bootstrap-fixture')
        assert settings.project_root == tmp_path and settings.postgres_database == cfg.postgres_database
        assert settings.effective_data_source_mode == 'sqlserver' and settings.report_data_cache_seconds == 91
        assert settings.llm_api_key == 'stored-llm-canary' and settings.smtp_password == 'stored-smtp-canary'
        assert 'LLM_API_KEY' not in settings.origin.process
        assert settings.origin.sources['REPORT_DATA_CACHE_SECONDS'] == 'postgresql'
        assert settings.origin.sources['APP_VERSION'] == 'process'
        assert settings.origin.sources['LLM_ENABLED'] == 'derived'
        old_sources, new_sources = map(DatabaseSourceRegistry.from_json,
                                       (original.database_sources_json, settings.database_sources_json))
        for source in old_sources.configs():
            assert old_sources.fingerprint(source.id) == new_sources.fingerprint(source.id)
            assert old_sources.connection_identity(source.id) == new_sources.connection_identity(source.id)
        with pytest.raises(FrozenInstanceError):
            setattr(snapshot, 'revision', 7)
        with pytest.raises(FrozenInstanceError):
            setattr(settings, 'report_data_cache_seconds', 7)
        with pytest.raises(TypeError):
            settings.origin.sources['APP_VERSION'] = 'changed'
        assert read_verified_snapshot(borrowed, deployment).revision == 1
        with borrowed.connect(checkout_timeout=1) as conn:
            assert conn.execute('SELECT 1 AS ok').fetchone()['ok'] == 1
        written = BusinessConfigurationRepository(borrowed).update({'report_data_cache_seconds': 92}, updated_by='editor')
        latest = read_verified_snapshot(borrowed, deployment)
        assert latest.revision == written.revision == 2 and latest.settings.report_data_cache_seconds == 92
        assert (snapshot.revision, snapshot.settings.report_data_cache_seconds) == (1, 91)
    out, err = capsys.readouterr()
    output = repr(snapshot) + repr(settings) + repr(deployment) + caplog.text + out + err
    assert not any(secret in output for secret in (
        cfg.postgres_password, 'stored-llm-canary', 'stored-smtp-canary', 'legacy-process-key', 'cutting-private',
    ))


@pytest.mark.parametrize(('state', 'expected_error'), [
    ('exact_016', MigrationError), ('empty', ConfigurationNotInitialized), ('pending', ConfigurationNotVerified),
    ('invalid', BusinessConfigurationError), ('production_invalid', BusinessConfigurationError),
    ('drift', MigrationError), ('read_denied', (RuntimeError, InsufficientPrivilege)),
    ('excess_permissions', MigrationError), ('wrong_role', RuntimeError),
])
def test_bootstrap_refuses_invalid_state_without_fallback_or_repair(postgres_state, tmp_path, state, expected_error):
    _, cfg, maintenance = postgres_state
    deployment = deployment_for(tmp_path, cfg)
    with PostgresDatabase(maintenance) as owner:
        repository = BusinessConfigurationRepository(owner)
        if state not in ('exact_016', 'empty'):
            if state == 'pending':
                repository.initialize(BusinessConfiguration.from_settings(cfg), initialized_by='install', updated_by='test')
            else:
                verified(repository, configuration(tmp_path, real=True))
        with owner.connect() as conn:
            if state == 'exact_016':
                conn.execute('DROP TABLE business_configuration')
                conn.execute("DELETE FROM _postgres_schema_migrations WHERE version='017_business_configuration'")
                assert len(validate_predecessor_schema(conn)) == 16
            elif state == 'drift':
                conn.execute('CREATE TABLE unexpected_fixture (id integer)')
            elif state == 'read_denied':
                conn.execute('REVOKE SELECT ON business_configuration FROM cutting_app')
            elif state == 'excess_permissions':
                conn.execute('GRANT DELETE ON business_configuration TO cutting_app')
            elif state == 'invalid':
                conn.execute("""UPDATE business_configuration SET configuration =
                    jsonb_set(configuration, '{report_data_cache_seconds}', '"bad-config-canary"')""")
            elif state == 'production_invalid':
                # The empty mode is valid only in development. A default Settings() would hide this defect.
                conn.execute("""UPDATE business_configuration SET configuration =
                    jsonb_set(configuration, '{data_source_mode}', '""')""")

        def state_before_or_after():
            with owner.connect() as conn:
                versions = conn.execute('SELECT version FROM _postgres_schema_migrations ORDER BY version').fetchall()
                exists = conn.execute("SELECT to_regclass('app_state.business_configuration') AS rel").fetchone()['rel']
                record = conn.execute('SELECT * FROM business_configuration').fetchall() if exists else None
                return versions, record

        before = state_before_or_after()
        connection_settings = maintenance if state == 'wrong_role' else cfg
        with PostgresDatabase(replace(connection_settings, postgres_pool_max_size=1)) as borrowed:
            with pytest.raises(expected_error) as exc:
                read_verified_snapshot(borrowed, deployment)
            assert all(key not in str(exc.value) for key in ('bad-config-canary', cfg.postgres_password, 'legacy-process-key'))
            with borrowed.connect(checkout_timeout=1) as conn:
                assert conn.execute('SELECT 1 AS ok').fetchone()['ok'] == 1
        assert state_before_or_after() == before

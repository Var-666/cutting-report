import json
import os
import shutil
import subprocess
import sys
from argparse import Namespace
from dataclasses import replace
from pathlib import Path

import pytest
from scripts.configuration_maintenance import (
    _finish,
    _precheck,
    _prepare,
    _recover_pending,
    _require_no_legacy_configuration,
    _rollback,
)

from app.config import Settings
from app.configuration_loader import load_settings
from app.database.business_configuration import (
    BusinessConfigurationRepository,
    ConfigurationNotVerified,
)
from app.database.postgres import PostgresDatabase
from app.database.postgres_migrations import (
    MigrationError,
    apply_migrations,
    validate_predecessor_schema,
)
from app.models.business_configuration import (
    BusinessConfiguration,
    BusinessConfigurationError,
)
from tests.line_fixtures import configuration
from tests.postgres_fixtures import temporary_postgres_database

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def maintenance_pair(tmp_path):
    with temporary_postgres_database(owner='cutting_migrator') as (name, admin):
        cfg = configuration(tmp_path, postgres_host='127.0.0.1', postgres_port=int(admin['port']),
                            postgres_database=name, postgres_user='cutting_app', postgres_password='p5-app-test-only',
                            postgres_pool_max_size=2, postgres_connect_timeout_seconds=2)
        maintenance = replace(cfg, postgres_user='cutting_migrator', postgres_password='p5-migrator-test-only')
        with PostgresDatabase(maintenance) as db:
            apply_migrations(db)
            with db.connect() as conn:
                conn.execute('GRANT USAGE ON SCHEMA app_state TO cutting_app')
                grants = (ROOT / 'scripts/postgres/grant_runtime.sql').read_text()
                conn.execute(grants.replace('BEGIN;', '').replace('COMMIT;', ''), prepare=False)
            yield db, cfg, maintenance


def _command(maintenance, *args, project_root=ROOT):
    env = dict(os.environ, PYTHON_DOTENV_DISABLED='true', POSTGRES_HOST=maintenance.postgres_host,
               POSTGRES_PORT=str(maintenance.postgres_port), POSTGRES_DATABASE=maintenance.postgres_database,
               POSTGRES_USER=maintenance.postgres_user, POSTGRES_PASSWORD=maintenance.postgres_password)
    return subprocess.run([sys.executable, str(project_root / 'scripts/manage_postgres.py'), *map(str, args)],
                          cwd=project_root, env=env, capture_output=True, text=True, timeout=25)


def test_cli_init_requires_explicit_demo_private_files_and_stays_idempotent(maintenance_pair, tmp_path):
    db, cfg, maintenance = maintenance_pair
    path, secret = tmp_path / 'configuration.json', tmp_path / 'app-password'
    path.write_text(json.dumps(BusinessConfiguration.from_settings(cfg).to_storage()))
    path.chmod(0o600)
    secret.write_text(cfg.postgres_password)
    secret.chmod(0o600)
    install = tmp_path / 'fresh-deployment'
    shutil.copytree(ROOT / 'backend/app', install / 'backend/app', ignore=shutil.ignore_patterns('__pycache__'))
    (install / 'scripts').mkdir()
    for script in ('manage_postgres.py', 'configuration_maintenance.py', 'legacy_configuration_capture.py'):
        shutil.copyfile(ROOT / 'scripts' / script, install / 'scripts' / script)
    args = ('config-init', '--configuration', path, '--app-password-file', secret)
    result = _command(maintenance, *args, project_root=install)
    assert result.returncode == 1 and '演示' in result.stderr
    assert cfg.postgres_password not in result.stderr
    wrong = BusinessConfiguration.from_settings(replace(cfg, report_data_cache_seconds=111))
    _prepare(db, wrong, source='install')
    denied = _command(maintenance, *args, '--demo', project_root=install)
    assert denied.returncode == 1 and '禁止覆盖' in denied.stderr
    tmp_path.chmod(0o700)
    archive = tmp_path / 'recovered-install.json'
    result = _command(maintenance, *args, '--demo', '--recover-pending-to', archive, project_root=install)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {'state': 'verified', 'revision': 1}
    assert json.loads(archive.read_text())['configuration']['report_data_cache_seconds'] == 111
    with PostgresDatabase(cfg) as app_db:
        BusinessConfigurationRepository(app_db).update({'report_data_cache_seconds': 0}, updated_by='fixture')
    retry = _command(maintenance, *args, '--demo', project_root=install)
    assert retry.returncode == 0, retry.stderr
    assert json.loads(retry.stdout) == {'state': 'already_verified', 'revision': 2, 'changed': False}
    assert BusinessConfigurationRepository(db).read().configuration.report_data_cache_seconds == 0


def test_history_refuses_fresh_init_and_precheck_is_read_only(maintenance_pair):
    db, cfg, _ = maintenance_pair
    candidate = BusinessConfiguration.from_settings(cfg)
    with db.connect() as conn:
        conn.execute('INSERT INTO llm_usage_totals(id) VALUES (1)')
    with pytest.raises(MigrationError, match='已有应用状态'):
        _prepare(db, candidate, source='install')
    report = _precheck(db, candidate, dict(cfg.origin.sources))
    assert report['state'] == 'uninitialized' and report['config_fields'] == 54
    assert cfg.postgres_password not in str(report)
    with pytest.raises(MigrationError, match='APP_UNRECOGNIZED_FIXTURE'):
        _precheck(db, candidate, {'APP_UNRECOGNIZED_FIXTURE': 'process'})
    assert _precheck(db, candidate, {'APP_DEMO_MODE': 'process'})['ignored_retired_keys'] == ['APP_DEMO_MODE']
    with db.connect() as conn:
        assert conn.execute('SELECT singleton FROM business_configuration').fetchone() is None
        assert conn.execute('SELECT id FROM llm_usage_totals').fetchall() == [{'id': 1}]


def test_permission_failure_leaves_pending_and_retry_verifies_actual_runtime_role(maintenance_pair):
    db, cfg, _ = maintenance_pair
    candidate = BusinessConfiguration.from_settings(cfg)
    pending = _prepare(db, candidate, source='legacy_import')
    with db.connect() as conn:
        conn.execute('GRANT DELETE ON business_configuration TO cutting_app')
    with pytest.raises(MigrationError, match='权限'):
        _finish(db, cfg, pending)
    with pytest.raises(ConfigurationNotVerified):
        BusinessConfigurationRepository(db).read()
    with db.connect() as conn:
        conn.execute('REVOKE DELETE ON business_configuration FROM cutting_app')
    assert _finish(db, cfg, _prepare(db, candidate, source='legacy_import'))['state'] == 'verified'
    assert _prepare(db, candidate, source='legacy_import').verified_at


def test_export_then_rollback_preserve_newest_values_and_unrelated_history(maintenance_pair, tmp_path):
    db, cfg, _ = maintenance_pair
    candidate = BusinessConfiguration.from_settings(cfg)
    with db.connect() as conn:
        conn.execute('INSERT INTO llm_usage_totals(id) VALUES (1)')
    assert _finish(db, cfg, _prepare(db, candidate, source='legacy_import'))['state'] == 'verified'
    with PostgresDatabase(cfg) as app_db:
        changed = BusinessConfigurationRepository(app_db).update({
            'report_data_cache_seconds': 0, 'file_http_cookie': "fixture-'$-cookie",
        }, updated_by='fixture-admin')
    result = _rollback(db, cfg, Namespace(output=tmp_path / 'export', rollback_schema=False,
                                          confirm_stopped=False), lambda: None)
    assert result == {'state': 'exported', 'revision': changed.revision}
    target = tmp_path / 'rollback'
    result = _rollback(db, cfg, Namespace(output=target, rollback_schema=True,
                                          confirm_stopped=True), lambda: None)
    assert result == {'state': 'rolled_back', 'revision': changed.revision}
    assert (target / 'data/settings.env').stat().st_mode & 0o777 == 0o600
    legacy = load_settings(target, {})
    assert legacy.file_http_cookie == "fixture-'$-cookie"
    assert legacy.report_data_cache_seconds == 0
    assert legacy.postgres_database == cfg.postgres_database
    with db.connect() as conn:
        assert len(validate_predecessor_schema(conn)) == 16
        assert conn.execute('SELECT id FROM llm_usage_totals').fetchall() == [{'id': 1}]
        assert conn.execute("SELECT to_regclass('app_state.business_configuration') AS remaining").fetchone()['remaining'] is None
    with PostgresDatabase(cfg) as app_db:
        app_db.check_runtime()


def test_existing_schema_command_stays_at_16_and_explicit_upgrade_preserves_state(tmp_path):
    with temporary_postgres_database(owner='cutting_migrator') as (name, admin):
        cfg = configuration(tmp_path, postgres_host='127.0.0.1', postgres_port=int(admin['port']),
                            postgres_database=name, postgres_user='cutting_app', postgres_password='p5-app-test-only',
                            postgres_pool_max_size=2, postgres_connect_timeout_seconds=2)
        maintenance = replace(cfg, postgres_user='cutting_migrator', postgres_password='p5-migrator-test-only')
        default = _command(maintenance, 'schema')
        assert default.returncode == 0, default.stderr
        assert len(json.loads(default.stdout)['postgres_versions']) == 16
        with PostgresDatabase(cfg) as running_app:
            running_app.check_runtime()
            with running_app.connect() as conn:
                conn.execute('INSERT INTO llm_usage_totals(id) VALUES (1)')
            blocked = _command(maintenance, 'schema', '--include-business-configuration', '--confirm-stopped')
            assert blocked.returncode == 1 and '运行角色' in blocked.stderr
        consent = _command(maintenance, 'schema', '--include-business-configuration', '--confirm-stopped')
        assert consent.returncode == 0, consent.stderr
        assert len(json.loads(consent.stdout)['postgres_versions']) == 17
        with PostgresDatabase(cfg) as app_db, app_db.connect() as conn:
            assert conn.execute('SELECT id FROM llm_usage_totals').fetchall() == [{'id': 1}]
            assert conn.execute('SELECT singleton FROM business_configuration').fetchone() is None


def test_new_install_guard_refuses_legacy_file_even_if_dotenv_disabled(tmp_path):
    deployment = Settings(project_root=tmp_path)
    _require_no_legacy_configuration(deployment)
    (tmp_path / 'data').mkdir()
    deployment.runtime_settings_env_path.write_text('LLM_API_KEY=unlogged-test-sentinel\n')
    with pytest.raises(MigrationError, match='旧业务配置') as failure:
        _require_no_legacy_configuration(deployment)
    assert 'unlogged-test-sentinel' not in str(failure.value)


def test_production_repository_rejects_invalid_changes_without_changing_revision(maintenance_pair):
    db, cfg, _ = maintenance_pair
    production = replace(cfg, app_env='production', data_source_mode='demo')
    initial = BusinessConfiguration.from_settings(production)
    _finish(db, production, _prepare(db, initial, source='legacy_import', deployment=production))
    with PostgresDatabase(production) as runtime:
        repo = BusinessConfigurationRepository(runtime)
        before = repo.read()
        for patch in ({'data_source_mode': ''}, {'report_data_cache_seconds': -1},
                      {'leadership_report_reconcile_hour': 24}):
            with pytest.raises(BusinessConfigurationError):
                repo.update(patch, updated_by='fixture')
            assert repo.read() == before


def test_runtime_readback_must_match_old_effective_settings_before_verification(maintenance_pair):
    db, cfg, _ = maintenance_pair
    old = replace(cfg, file_http_cookie='previous-secret-sentinel')
    candidate = BusinessConfiguration.from_settings(replace(cfg, file_http_cookie='different-secret-sentinel'))
    pending = _prepare(db, candidate, source='legacy_import')
    with pytest.raises(MigrationError, match='file_http_cookie') as failure:
        _finish(db, cfg, pending, legacy=old)
    assert 'secret-sentinel' not in str(failure.value)
    with pytest.raises(ConfigurationNotVerified):
        BusinessConfigurationRepository(db).read()


def test_explicit_recovery_archives_raw_pending_row_and_protects_verified_and_history(maintenance_pair, tmp_path):
    db, cfg, _ = maintenance_pair
    corrected = BusinessConfiguration.from_settings(cfg)
    _prepare(db, corrected, source='legacy_import')
    with db.connect() as conn:
        conn.execute('INSERT INTO llm_usage_totals(id) VALUES (1)')
        conn.execute('UPDATE business_configuration SET configuration = %s::jsonb', (json.dumps({'bad': 'archive-only-secret'}),))
    assert _precheck(db, corrected, {})['state'] == 'pending'
    shared = tmp_path / 'shared'
    shared.mkdir()
    shared.chmod(0o755)
    with pytest.raises(MigrationError, match='0700'):
        _recover_pending(db, corrected, shared / 'pending.json', source='legacy_import', deployment=cfg)
    assert not list(shared.iterdir())
    tmp_path.chmod(0o700)
    archive = tmp_path / 'pending.json'
    with (PostgresDatabase(cfg) as app_db, app_db.connect(),
          pytest.raises(MigrationError, match='运行角色')):
        _recover_pending(db, corrected, archive, source='legacy_import', deployment=cfg)
    assert not archive.exists()
    archive.write_text('must-not-touch')
    with pytest.raises(FileExistsError):
        _recover_pending(db, corrected, archive, source='legacy_import', deployment=cfg)
    assert archive.read_text() == 'must-not-touch'
    saved = tmp_path / 'new.json'
    with pytest.raises(MigrationError, match='同一初始化流程'):
        _recover_pending(db, corrected, saved, source='install', deployment=cfg)
    record = _recover_pending(db, corrected, saved, source='legacy_import', deployment=cfg)
    assert saved.stat().st_mode & 0o777 == 0o600
    assert json.loads(saved.read_text())['configuration'] == {'bad': 'archive-only-secret'}
    assert record.revision == 1 and record.verified_at is None
    _finish(db, cfg, record, legacy=cfg)
    with pytest.raises(MigrationError, match='尚未核验'):
        _recover_pending(db, corrected, tmp_path / 'must-not-exist', source='legacy_import', deployment=cfg)
    with db.connect() as conn:
        assert conn.execute('SELECT id FROM llm_usage_totals').fetchall() == [{'id': 1}]

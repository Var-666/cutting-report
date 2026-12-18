import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from scripts.configuration_maintenance import (
    _finish,
    _precheck,
    _prepare,
    _recover_pending,
    _require_no_legacy_configuration,
)

from app.config import Settings
from app.configuration.legacy import load_settings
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
from tests.legacy_capture_fixtures import install_p2_sources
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


def _command(maintenance, *args, project_root=ROOT, dotenv_disabled=True):
    env = dict(os.environ, PYTHON_DOTENV_DISABLED=str(dotenv_disabled).lower(), POSTGRES_HOST=maintenance.postgres_host,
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


def test_fresh_production_init_uses_manifest_mode_and_not_a_business_environment(maintenance_pair, tmp_path, monkeypatch):
    db, cfg, maintenance = maintenance_pair
    install = tmp_path / 'fresh-production'
    shutil.copytree(ROOT / 'backend/app', install / 'backend/app', ignore=shutil.ignore_patterns('__pycache__'))
    (install / 'scripts').mkdir()
    for script in ('manage_postgres.py', 'configuration_maintenance.py', 'legacy_configuration_capture.py'):
        shutil.copyfile(ROOT / 'scripts' / script, install / 'scripts' / script)
    manifest = BusinessConfiguration.from_settings(configuration(tmp_path, real=True))
    path, secret = tmp_path / 'manifest.json', tmp_path / 'app-password'
    path.write_text(json.dumps(manifest.to_storage()))
    secret.write_text(cfg.postgres_password)
    for private in (path, secret):
        private.chmod(0o600)
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.delenv('APP_DATA_SOURCE_MODE', raising=False)
    init = _command(maintenance, 'config-init', '--configuration', path, '--app-password-file', secret,
                    project_root=install)
    assert init.returncode == 0, init.stderr
    assert json.loads(init.stdout) == {'state': 'verified', 'revision': 1}
    assert BusinessConfigurationRepository(db).read().configuration == manifest
    ready = _command(cfg, 'readiness', project_root=install)
    assert ready.returncode == 0, ready.stderr
    assert json.loads(ready.stdout) == {'schema': '018_remove_system_operations', 'revision': 1}
    assert cfg.postgres_password not in init.stdout + init.stderr + ready.stdout + ready.stderr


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
    retired = {'APP_DEMO_MODE': 'process'} | {
        f'{prefix}_SQLSERVER_{field}': '.env'
        for prefix in ('FILE', 'WORKER')
        for field in ('DATABASE', 'DRIVER', 'ENCRYPT', 'HOST', 'PASSWORD', 'PORT',
                      'TRUST_SERVER_CERTIFICATE', 'USERNAME')
    }
    assert _precheck(db, candidate, retired)['ignored_retired_keys'] == sorted(retired)
    with pytest.raises(MigrationError, match='FILE_SQLSERVER_UNRECOGNIZED_FIXTURE'):
        _precheck(db, candidate, {'FILE_SQLSERVER_UNRECOGNIZED_FIXTURE': '.env'})
    with db.connect() as conn:
        assert conn.execute('SELECT singleton FROM business_configuration').fetchone() is None
        assert conn.execute('SELECT id FROM llm_usage_totals').fetchall() == [{'id': 1}]


@pytest.mark.parametrize('privilege', ['DELETE', 'TRIGGER'])
def test_permission_failure_leaves_pending_and_retry_verifies_actual_runtime_role(maintenance_pair, privilege):
    db, cfg, _ = maintenance_pair
    candidate = BusinessConfiguration.from_settings(cfg)
    pending = _prepare(db, candidate, source='legacy_import')
    with db.connect() as conn:
        conn.execute(f'GRANT {privilege} ON business_configuration TO cutting_app')
    with pytest.raises(MigrationError, match='权限'):
        _finish(db, cfg, pending)
    with pytest.raises(ConfigurationNotVerified):
        BusinessConfigurationRepository(db).read()
    with db.connect() as conn:
        conn.execute(f'REVOKE {privilege} ON business_configuration FROM cutting_app')
    assert _finish(db, cfg, _prepare(db, candidate, source='legacy_import'))['state'] == 'verified'
    assert _prepare(db, candidate, source='legacy_import').verified_at


@pytest.mark.parametrize(('root_disables', 'process_override'), [(False, None), (True, None), (True, 'false')])
def test_export_then_rollback_preserve_newest_values_and_unrelated_history(
    maintenance_pair, tmp_path, monkeypatch, capsys, root_disables, process_override,
):
    from scripts.manage_postgres import main

    # Exercise the actual command dispatcher; only the external Linux procfs is simulated.
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    import legacy_configuration_capture as capture

    db, cfg, maintenance = maintenance_pair
    proc = tmp_path / 'proc'
    boot = proc / 'sys/kernel/random/boot_id'
    boot.parent.mkdir(parents=True)
    boot.write_text('test-boot')
    monkeypatch.setattr(capture, 'PROC', proc)
    old_root = tmp_path / 'old-deployment'
    (old_root / 'data').mkdir(parents=True)
    backend = old_root / 'backend/app'
    backend.mkdir(parents=True)
    install_p2_sources(backend, capture.P2)
    process = {'APP_DATA_SOURCE_MODE': 'demo', 'PRODUCTION_LINES_JSON': cfg.production_lines_json,
               'DATABASE_SOURCES_JSON': cfg.database_sources_json, 'POSTGRES_HOST': cfg.postgres_host,
               'POSTGRES_PORT': str(cfg.postgres_port), 'POSTGRES_DATABASE': cfg.postgres_database,
               'POSTGRES_USER': cfg.postgres_user, 'POSTGRES_PASSWORD': cfg.postgres_password}
    if process_override is not None:
        process['PYTHON_DOTENV_DISABLED'] = process_override
    private_marker = 'root-only-fixture-not-for-distribution'
    original = f'PRIVATE_FIXTURE_NOTE={private_marker}\n'
    if root_disables:
        original += 'PYTHON_DOTENV_DISABLED=yes\n'
    (old_root / '.env').write_text(original)
    path = tmp_path / 'capture.json'
    capture.private_output(path, {'version': 1, 'boot': 'test-boot', 'environment': process,
        'files': {'.env': original, 'data/settings.env': None}, 'root': str(old_root),
        'root_id': [old_root.stat().st_dev, old_root.stat().st_ino],
        'group': {r: [n, 999] for n, r in enumerate(sorted(capture.ROLES | {'supervisor'}), 300)},
        'docker': None, 'code': capture.code_identity(old_root / 'backend')})
    candidate = capture.read_capture(path).configuration
    with db.connect() as conn:
        conn.execute('INSERT INTO llm_usage_totals(id) VALUES (1)')
    assert _finish(db, cfg, _prepare(db, candidate, source='legacy_import'))['state'] == 'verified'
    with PostgresDatabase(cfg) as app_db:
        changed = BusinessConfigurationRepository(app_db).update({
            'report_data_cache_seconds': 0, 'file_http_cookie': "fixture-'$-cookie",
        }, updated_by='fixture-admin')
    for key, value in {**process, 'PYTHON_DOTENV_DISABLED': 'true', 'POSTGRES_USER': maintenance.postgres_user,
                       'POSTGRES_PASSWORD': maintenance.postgres_password}.items():
        monkeypatch.setenv(key, value)

    rejected = root_disables and process_override is None
    for destructive in (False, True):
        target = tmp_path / ('rollback' if destructive else 'export')
        args = ['config-rollback', '--legacy-capture', str(path), '--output', str(target)]
        if destructive:
            args += ['--rollback-schema', '--confirm-stopped']
        result = main(args)
        stdout, stderr = capsys.readouterr()
        assert private_marker not in stdout + stderr and cfg.postgres_password not in stdout + stderr
        assert (old_root / '.env').read_text() == original and not (old_root / 'data/settings.env').exists()
        if rejected:
            assert result == 1 and '不会读取导出的运行文件' in stderr
            assert not target.exists()
        else:
            assert result == 0, stderr
            assert json.loads(stdout) == {'state': 'rolled_back' if destructive else 'exported',
                                          'revision': changed.revision}
            assert not (target / '.env').exists()
            runtime_file = target / 'data/settings.env'
            assert runtime_file.stat().st_mode & 0o777 == 0o600
            assert all(private_marker not in f.read_text() for f in target.rglob('*') if f.is_file())
            # Reinstall only into a synthetic copy of the old deployment.
            replay = tmp_path / ('restore-' + target.name)
            (replay / 'data').mkdir(parents=True)
            (replay / '.env').write_text(original)
            shutil.copyfile(runtime_file, replay / 'data/settings.env')
            legacy = load_settings(replay, process)
            assert legacy.file_http_cookie == "fixture-'$-cookie" and legacy.report_data_cache_seconds == 0
            assert legacy.postgres_database == cfg.postgres_database
        with db.connect() as conn:
            assert conn.execute('SELECT id FROM llm_usage_totals').fetchall() == [{'id': 1}]
            if destructive and not rejected:
                assert len(validate_predecessor_schema(conn)) == 16
                assert conn.execute("SELECT to_regclass('app_state.business_configuration') AS remaining").fetchone()['remaining'] is None
            else:
                assert BusinessConfigurationRepository(db, connection=conn).read() == changed
                assert conn.execute('SELECT count(*) AS n FROM _postgres_schema_migrations').fetchone()['n'] == 18
    with PostgresDatabase(cfg) as app_db:
        if destructive and not rejected:
            with pytest.raises(MigrationError, match='版本'):
                app_db.check_runtime()
        else:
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
            with pytest.raises(MigrationError, match='版本'):
                running_app.check_runtime()
            with running_app.connect() as conn:
                conn.execute('INSERT INTO llm_usage_totals(id) VALUES (1)')
            blocked = _command(maintenance, 'schema', '--include-business-configuration', '--confirm-stopped')
            assert blocked.returncode == 1 and '运行角色' in blocked.stderr
        consent = _command(maintenance, 'schema', '--include-business-configuration', '--confirm-stopped')
        assert consent.returncode == 0, consent.stderr
        assert len(json.loads(consent.stdout)['postgres_versions']) == 18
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
                      {'leadership_report_reconcile_hour': 24}, {'auth_session_hours': -1},
                      {'auth_session_hours': 10**20}, {'energy_max_gap_seconds': -1}):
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


@pytest.mark.parametrize('gap', [0, 3601])
def test_stored_task_gap_does_not_disable_real_period_report(maintenance_pair, tmp_path, gap):
    from app.modules.energy.periods import EnergyPeriodService
    from app.modules.energy.repository import EnergyReportRepository
    from tests.line_fixtures import configuration, line_settings

    db, cfg, _ = maintenance_pair
    old = configuration(tmp_path, real=True, energy_api_enabled=True, energy_api_base_url='https://meter.example',
                        energy_api_username='fixture', energy_api_password='fixture-only', energy_max_gap_seconds=gap)
    candidate = BusinessConfiguration.from_settings(old)
    _finish(db, cfg, _prepare(db, candidate, source='legacy_import', deployment=old))
    with PostgresDatabase(cfg) as runtime:
        restored = BusinessConfigurationRepository(runtime, deployment=old).read().configuration.to_settings(old)
        reports = [EnergyPeriodService(line_settings(base), EnergyReportRepository(runtime)) for base in (old, restored)]
        assert all(report.configuration_error() is None for report in reports)
        assert reports[0].source_key == reports[1].source_key
        assert restored.energy_max_gap_seconds == gap


def test_readiness_requires_app_grants_and_verified_row_and_ignores_legacy_database_target(maintenance_pair, tmp_path):
    db, cfg, maintenance = maintenance_pair
    install = tmp_path / 'new-binary'
    shutil.copytree(ROOT / 'backend/app', install / 'backend/app', ignore=shutil.ignore_patterns('__pycache__'))
    (install / 'scripts').mkdir()
    shutil.copyfile(ROOT / 'scripts/manage_postgres.py', install / 'scripts/manage_postgres.py')
    (install / 'data').mkdir()
    (install / 'data/settings.env').write_text("POSTGRES_DATABASE=wrong_private_fixture\nLLM_API_KEY=legacy_secret_fixture\n")
    candidate = BusinessConfiguration.from_settings(cfg)

    def ready():
        result = _command(cfg, 'readiness', project_root=install, dotenv_disabled=False)
        assert all(value not in result.stderr + result.stdout for value in (
            cfg.postgres_password, 'wrong_private_fixture', 'legacy_secret_fixture'))
        return result

    assert ready().returncode == 1
    pending = _prepare(db, candidate, source='install')
    assert ready().returncode == 1
    _finish(db, cfg, pending)
    assert json.loads(ready().stdout) == {'schema':'018_remove_system_operations', 'revision':1}
    assert _command(maintenance, 'readiness', project_root=install).returncode == 1
    with db.connect() as conn:
        conn.execute('GRANT DELETE ON app_state.business_configuration TO cutting_app')
    assert ready().returncode == 1
    with db.connect() as conn:
        assert conn.execute('SELECT revision FROM app_state.business_configuration').fetchone()['revision'] == 1

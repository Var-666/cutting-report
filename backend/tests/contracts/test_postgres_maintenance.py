"""PG-only maintenance CLI; isolated DBs, no SQLite import fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'scripts/manage_postgres.py'


def command(cfg, *args):
    env = {**os.environ, 'POSTGRES_HOST': cfg.postgres_host, 'POSTGRES_PORT': str(cfg.postgres_port),
        'POSTGRES_DATABASE': cfg.postgres_database, 'POSTGRES_USER': cfg.postgres_user,
        'POSTGRES_PASSWORD': cfg.postgres_password}
    # Maintenance must not open any historical SQLite file, even if one remains on disk.
    code = "import runpy, sqlite3; sqlite3.connect=lambda *a,**k: (_ for _ in ()).throw(AssertionError('SQLite opened')); runpy.run_path(" + repr(str(SCRIPT)) + ", run_name='__main__')"
    return subprocess.run([sys.executable, '-c', code, *args], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=20)


def test_schema_status_and_consumer_maintenance_preserve_pg_records(postgres_state):
    database, _, migrator = postgres_state
    with database.connect() as connection:
        connection.execute('INSERT INTO llm_usage_totals(id) VALUES (1)')
    for action in ('schema', 'status', 'prepare-consumers', 'status'):
        result = command(migrator, action)
        assert result.returncode == 0, result.stderr
        assert migrator.postgres_password not in result.stdout + result.stderr
        payload = json.loads(result.stdout)
        if action == 'prepare-consumers':
            assert payload['consumer_cutover'] == dict(background=0, reports=0, energy=0, unverified_source=0)
        else:
            from app.database.postgres_migrations import VERSIONS
            assert len(payload['postgres_versions']) == len(VERSIONS)
    with database.connect() as connection:
        assert connection.execute('SELECT id FROM llm_usage_totals').fetchall() == [{'id': 1}]
    assert command(postgres_state[1], 'status').returncode == 0


@pytest.mark.parametrize('action', ['schema', 'prepare-consumers'])
def test_runtime_account_cannot_modify_schema_or_prepare_consumers(postgres_state, action):
    result = command(postgres_state[1], action)
    assert result.returncode == 1
    assert 'cutting_migrator' in result.stderr
    assert postgres_state[1].postgres_password not in result.stdout + result.stderr


@pytest.mark.parametrize('args', [('check',), ('migrate',), ('verify',), ('status', '--sqlite', 'history.db')])
def test_removed_sqlite_commands_are_rejected(args):
    result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 2


def test_maintenance_uses_runtime_database_override_even_if_business_config_is_invalid(postgres_state, tmp_path):
    import shutil

    _, _, migrator = postgres_state
    shutil.copytree(ROOT / 'backend/app', tmp_path / 'backend/app', ignore=shutil.ignore_patterns('__pycache__'))
    (tmp_path / 'scripts').mkdir()
    script = shutil.copyfile(SCRIPT, tmp_path / 'scripts/manage_postgres.py')
    (tmp_path / '.env').write_text('APP_ENV=production\nAPP_DATA_SOURCE_MODE=invalid\nPOSTGRES_PORT=not-a-port\n')
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data/settings.env').write_text(
        f'POSTGRES_HOST={migrator.postgres_host}\nPOSTGRES_PORT={migrator.postgres_port}\n'
        f'POSTGRES_DATABASE={migrator.postgres_database}\nPOSTGRES_USER={migrator.postgres_user}\n'
        f'POSTGRES_PASSWORD={migrator.postgres_password}\nSSO_ACCOUNT_BINDINGS_JSON=invalid\n'
    )
    env = {**os.environ, 'POSTGRES_HOST': 'unused.invalid', 'POSTGRES_DATABASE': 'unused',
           'POSTGRES_USER': 'cutting_app', 'POSTGRES_PASSWORD': 'unused', 'PYTHON_DOTENV_DISABLED': 'false'}
    result = subprocess.run([sys.executable, script, 'prepare-consumers'], env=env, cwd=tmp_path,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert set(json.loads(result.stdout)) == {'consumer_cutover'}
    assert migrator.postgres_password not in result.stdout + result.stderr

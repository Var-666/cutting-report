from io import BytesIO
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

import pytest

from app import docker_runtime


def test_native_launcher_delegates_startup_and_health_to_the_shared_entrypoint(tmp_path):
    root = Path(__file__).resolve().parents[3]
    relative = Path('scripts/linux/start_kylin.sh')
    launcher = tmp_path / relative
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes((root / relative).read_bytes())
    python = tmp_path / '.venv/bin/python'
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD" "$PYTHONPATH" "$@"\n')
    python.chmod(0o700)
    (tmp_path / '.env').touch()

    for args in ([], ['--health']):
        command = subprocess.check_output(['bash', str(launcher), *args], cwd=tmp_path.parent, text=True)
        assert command.splitlines() == [str(tmp_path.resolve()), str(tmp_path.resolve() / 'backend'), '-m', 'app.docker_runtime', *args]


def test_supervisor_starts_exactly_one_consumer_and_uses_the_fixed_web_port():
    commands = docker_runtime.role_commands('127.0.0.1')
    assert set(commands) == {'web', 'scheduler', 'worker', 'automation'}
    assert commands['worker'] == (sys.executable, '-m', 'app.worker')
    assert commands['web'][-6:] == ('--host', '127.0.0.1', '--port', '8000', '--workers', '1')


def test_supervisor_does_not_read_legacy_or_deployment_files_before_launching_roles(tmp_path):
    # Exercise the real command up to its first external process launch, without connecting any live role.
    probe = """import os, runpy, sys
def audit(event, args):
    if event == 'open' and isinstance(args[0], str) and os.path.basename(args[0]) in {'.env', 'settings.env'}:
        raise AssertionError('supervisor opened a deployment/configuration file')
    if event == 'subprocess.Popen':
        assert tuple(args[1][1:4]) == ('-m', 'uvicorn', 'app.main:app')
        print('role-launch')
        raise SystemExit(0)
sys.addaudithook(audit)
runpy.run_module('app.docker_runtime', run_name='__main__')
"""
    result = subprocess.run([sys.executable, '-c', probe], cwd=tmp_path, check=True, text=True, capture_output=True,
                            env={**os.environ, 'PYTHONPATH': str(Path(docker_runtime.__file__).resolve().parents[1]),
                                 'PYTHON_DOTENV_DISABLED': 'false'})
    assert result.stdout.strip() == 'role-launch'


def test_retired_environment_keys_are_ignored_and_only_names_are_logged():
    result = subprocess.run([sys.executable, '-c',
        'import os; from app.configuration_loader import load_process_settings, warn_deprecated_environment; '
        'warn_deprecated_environment(dict(os.environ)); cfg = load_process_settings(); '
        'print(cfg.http_query_max_concurrent, cfg.effective_data_source_mode)'],
        cwd=Path(docker_runtime.__file__).resolve().parents[1],
        env={**os.environ, 'PYTHON_DOTENV_DISABLED': 'true', 'APP_DATA_SOURCE_MODE': 'sqlserver',
             'APP_DEMO_MODE': 'retired-value', 'HTTP_QUERY_MAX_CONCURRENT': 'retired-value'},
        check=True, capture_output=True, text=True)
    assert result.stdout.strip() == '12 sqlserver'
    assert 'APP_DEMO_MODE' in result.stderr and 'HTTP_QUERY_MAX_CONCURRENT' in result.stderr
    assert 'retired-value' not in result.stderr


@pytest.mark.parametrize('background_ready, expected', [(True, 0), (False, 1)])
def test_docker_health_requires_the_background_roles(monkeypatch, background_ready, expected):
    response = BytesIO(f'{{"success":true,"data":{{"background_ready":{str(background_ready).lower()}}}}}'.encode())
    def request(url, *, timeout):
        assert url == 'http://127.0.0.1:8000/api/v1/health'
        assert timeout == 3
        return response

    monkeypatch.setattr(docker_runtime, 'urlopen', request)
    assert docker_runtime.health() == expected


CHILD = '''
from pathlib import Path
import signal, sys, time
root, name = Path(sys.argv[1]), sys.argv[2]
def stop(*_args):
    (root / (name + '.stopped')).touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
(root / (name + '.ready')).touch()
while True:
    if name == 'worker' and (root / 'fail').exists():
        sys.exit(7)
    time.sleep(0.02)
'''


@pytest.mark.parametrize('crash', [False, True])
def test_docker_supervisor_drains_children_on_stop_or_role_exit(tmp_path, crash):
    backend = Path(docker_runtime.__file__).resolve().parents[1]
    script = (
        'import os, sys; from app.docker_runtime import supervise; '
        "roles = {name: (sys.executable, '-c', sys.argv[1], sys.argv[2], name) for name in ('web', 'worker')}; "
        'sys.exit(supervise(roles, dict(os.environ)))'
    )
    with subprocess.Popen([sys.executable, '-c', script, CHILD, str(tmp_path)],
                          cwd=backend, stderr=subprocess.PIPE, text=True) as supervisor:
        try:
            deadline = time.monotonic() + 5
            while not all((tmp_path / f'{name}.ready').exists() for name in ('web', 'worker')):
                assert supervisor.poll() is None
                assert time.monotonic() < deadline
                time.sleep(0.02)
            if crash:
                (tmp_path / 'fail').touch()
            else:
                supervisor.send_signal(signal.SIGTERM)
            _, stderr = supervisor.communicate(timeout=5)
        finally:
            if supervisor.poll() is None:
                supervisor.terminate()
                supervisor.wait(timeout=30)
    assert supervisor.returncode == int(crash), stderr
    assert (tmp_path / 'web.stopped').exists()
    if crash:
        assert 'worker exited unexpectedly (7)' in stderr
    else:
        assert (tmp_path / 'worker.stopped').exists()


BACKEND = Path(__file__).resolve().parents[2]


def test_import_and_default_settings_do_not_read_deployment_or_connect(tmp_path):
    script = """
import importlib
import os
from pathlib import Path
import sys
import psycopg
import psycopg_pool

def forbidden(*args, **kwargs):
    raise AssertionError("configuration import opened PostgreSQL")

psycopg.Connection.connect = forbidden
psycopg_pool.ConnectionPool.open = forbidden
before = dict(os.environ)
def observe(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)):
        assert Path(os.fsdecode(args[0])).name not in {'.env', 'settings.env'}
    assert event not in {'os.putenv', 'os.unsetenv', 'socket.connect'}, event

sys.addaudithook(observe)
for name in ('app.config', 'app.configuration_loader', 'app.main', 'app.scheduler',
             'app.worker', 'app.automation_worker', 'app.database.sqlserver_legacy'):
    module = importlib.import_module(name)
    assert importlib.import_module(name) is module
from app.config import Settings
assert Settings().app_version == '0.1.0'
assert before == dict(os.environ)
"""
    env = {**os.environ, 'PYTHONPATH': str(BACKEND), 'APP_VERSION': 'process-only-sentinel'}
    env.pop('PYTHON_DOTENV_DISABLED', None)
    subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, check=True, timeout=15)


@pytest.mark.parametrize('postgres_only', [False, True])
def test_startup_preserves_libpq_defaults_from_deployment_files(tmp_path, postgres_only):
    shutil.copytree(BACKEND / 'app', tmp_path / 'backend/app', ignore=shutil.ignore_patterns('__pycache__'))
    (tmp_path / '.env').write_text(
        'PGAPPNAME=from-base\nPGCLIENTENCODING=UTF8\nUNRELATED_TEST_KEY=not-for-process\n'
    )
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data/settings.env').write_text('PGAPPNAME=from-runtime\nPGREQUIREPEER=fixture-owner\n')
    env = dict(PATH=os.defpath, HOME=str(tmp_path), PYTHON_DOTENV_DISABLED='false',
               PYTHONPATH=str(tmp_path / 'backend'), PGAPPNAME='from-process')
    code = """
import os
import sys
from psycopg.pq import Conninfo
from app.configuration_loader import load_process_settings

load_process_settings(postgres_only=sys.argv[1] == 'True')
defaults = {entry.keyword: entry.val for entry in Conninfo.get_defaults()}
assert defaults[b'application_name'] == b'from-runtime', defaults[b'application_name']
assert defaults[b'client_encoding'] == b'UTF8', defaults[b'client_encoding']
assert defaults[b'requirepeer'] == b'fixture-owner', defaults[b'requirepeer']
assert 'UNRELATED_TEST_KEY' not in os.environ
"""
    subprocess.run([sys.executable, '-c', code, str(postgres_only)], cwd=tmp_path, env=env, check=True, timeout=15)

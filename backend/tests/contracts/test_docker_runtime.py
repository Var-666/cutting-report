from io import BytesIO
import os
from pathlib import Path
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


def test_supervisor_starts_exactly_one_consumer_and_uses_the_configured_web_binding():
    commands = docker_runtime.role_commands('127.0.0.1', 8020)
    assert set(commands) == {'web', 'scheduler', 'worker', 'automation'}
    assert commands['worker'] == (sys.executable, '-m', 'app.worker')
    assert commands['web'][-6:] == ('--host', '127.0.0.1', '--port', '8020', '--workers', '1')


@pytest.mark.parametrize('background_ready, expected', [(True, 0), (False, 1)])
def test_docker_health_requires_the_background_roles(monkeypatch, background_ready, expected):
    response = BytesIO(f'{{"success":true,"data":{{"background_ready":{str(background_ready).lower()}}}}}'.encode())
    def request(url, *, timeout):
        assert url == 'http://127.0.0.1:8020/api/v1/health'
        assert timeout == 3
        return response

    monkeypatch.setattr(docker_runtime, 'urlopen', request)
    assert docker_runtime.health('0.0.0.0', 8020) == expected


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

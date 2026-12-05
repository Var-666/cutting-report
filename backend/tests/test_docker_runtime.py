from io import BytesIO
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from app import docker_runtime


def test_docker_roles_keep_explicit_consumer_identities():
    commands = docker_runtime.role_commands(2, 'container123')
    assert list(commands) == ['web', 'scheduler', 'automation', 'container123-consumer-1', 'container123-consumer-2']
    assert commands['container123-consumer-1'][-3:] == ('app.worker', '--instance-id', 'container123-consumer-1')
    assert commands['container123-consumer-2'][-3:] == ('app.worker', '--instance-id', 'container123-consumer-2')
    assert all(len(name) <= 64 for name in docker_runtime.role_commands(2, 'a' * 63))


@pytest.mark.parametrize('background_ready, expected', [(True, 0), (False, 1)])
def test_docker_health_requires_the_background_roles(monkeypatch, background_ready, expected):
    response = BytesIO(f'{{"success":true,"data":{{"background_ready":{str(background_ready).lower()}}}}}'.encode())
    monkeypatch.setattr(docker_runtime, 'urlopen', lambda *_args, **_kwargs: response)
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

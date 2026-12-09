"""Locked uv installation and offline image compatibility checks."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
INPUTS = ('pyproject.toml', 'uv.lock', '.python-version')


@pytest.mark.parametrize('changed', [None, *INPUTS, 'missing-fingerprint'])
def test_image_entrypoint_checks_every_lock_input_before_running_application(tmp_path, changed):
    manifest = tmp_path / 'python-project.sha256'
    entries = []
    for name in INPUTS:
        path = tmp_path / name
        path.write_text(name)
        entries.append(f'{hashlib.sha256(path.read_bytes()).hexdigest()}  {path}\n')
    manifest.write_text(''.join(entries))
    if changed == 'missing-fingerprint':
        manifest.unlink()
    elif changed:
        (tmp_path / changed).write_text('changed')
    binary_dir = tmp_path / 'bin'
    binary_dir.mkdir()
    checksum = shutil.which('sha256sum')
    if checksum:
        command = f'exec "{checksum}" --check --status "$FIXTURE_MANIFEST"'
    else:
        command = f'exec "{shutil.which("shasum")}" -a 256 --check --status "$FIXTURE_MANIFEST"'
    # The real checksum command sees the isolated stand-in for the container mount.
    checker = binary_dir / 'sha256sum'
    checker.write_text(
        '#!/bin/sh\n[ "$#" = 3 ] && [ "$3" = /opt/python-project.sha256 ] || exit 2\n'
        + command + '\n',
    )
    checker.chmod(0o755)
    marker = tmp_path / 'started'
    result = subprocess.run(['sh', str(ROOT / 'scripts/linux/docker_entrypoint.sh'), 'touch', str(marker)],
        env={**os.environ, 'PATH': f'{binary_dir}:{os.environ["PATH"]}', 'FIXTURE_MANIFEST': str(manifest)},
        capture_output=True, text=True)
    assert result.returncode == (0 if changed is None else 1)
    assert marker.exists() == (changed is None)
    if changed:
        assert '依赖与运行镜像不一致' in result.stderr


@pytest.mark.parametrize('image', ['matching', 'lock-mismatch', 'legacy'])
def test_offline_preflight_rejects_mismatch_and_old_image_before_compose_up(tmp_path, image):
    script = tmp_path / 'scripts/linux/start_offline_docker.sh'
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / 'scripts/linux/start_offline_docker.sh', script)
    (tmp_path / '.env').write_text('APP_ENV=test\n')
    log = tmp_path / 'commands.jsonl'
    docker = tmp_path / 'docker'
    docker.write_text(f'''#!{sys.executable}
import json, sys
from pathlib import Path

args = sys.argv[1:]
with Path({str(log)!r}).open('a') as output:
    output.write(json.dumps(args) + '\\n')
if 'config' in args and '--images' in args:
    print('cutting-report:test')
if args[0] == 'run':
    image = {image!r}
    if image == 'lock-mismatch':
        sys.exit(1)
    if image == 'legacy' and args[-3:] == ['test', '-r', '/opt/python-project.sha256']:
        sys.exit(1)
''')
    docker.chmod(0o755)
    result = subprocess.run(['bash', str(script)], env={**os.environ, 'PATH': f'{tmp_path}:{os.environ["PATH"]}'}, capture_output=True, text=True)
    commands = [json.loads(line) for line in log.read_text().splitlines()]
    preflight, = [call for call in commands if call[0] == 'run']
    mounts = [preflight[index + 1] for index, arg in enumerate(preflight) if arg == '--mount']
    assert set(mounts) == {
        f'type=bind,src={tmp_path}/backend/{name},dst=/app/backend/{name},readonly'
        for name in INPUTS
    }
    assert preflight[preflight.index('--network') + 1] == 'none'
    starts = [call[call.index('up') + 1:] for call in commands if call[0] == 'compose' and 'up' in call]
    if image == 'matching':
        assert result.returncode == 0, result.stderr
        assert starts[-1] == ['-d', '--no-deps', '--no-build', '--pull', 'never', '--remove-orphans',
                              '--force-recreate', '--wait', '--wait-timeout', '180', 'app']
    else:
        assert result.returncode != 0
        assert starts == []


@pytest.mark.parametrize('existing', ['new', 'valid', 'unsupported', 'shared', 'invalid-directory'])
def test_native_install_uses_only_its_own_environment_and_preserves_configuration(tmp_path, existing):
    script = tmp_path / 'scripts/linux/install_kylin.sh'
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / 'scripts/linux/install_kylin.sh', script)
    configuration = tmp_path / '.env'
    configuration.write_text('existing configuration\n')
    python = tmp_path / 'system-python'
    python.write_text(f'''#!/bin/sh
if [ "$1" = "-m" ] && [ "$2" = "playwright" ]; then exit 0; fi
exec "{sys.executable}" "$@"
''')
    python.chmod(0o755)
    venv = tmp_path / '.venv'
    if existing in ('valid', 'unsupported'):
        (venv / 'bin').mkdir(parents=True)
        interpreter = venv / 'bin/python'
        if existing == 'valid':
            shutil.copy2(python, interpreter)
        else:
            interpreter.write_text('#!/bin/sh\nexit 2\n')
        interpreter.chmod(0o755)
    elif existing == 'shared':
        shared = tmp_path / 'shared'
        shared.mkdir()
        (shared / 'preserved').touch()
        venv.symlink_to(shared, target_is_directory=True)
    elif existing == 'invalid-directory':
        venv.mkdir()
        (venv / 'preserved').touch()
    invocation = tmp_path / 'uv-invocation.json'
    uv = tmp_path / 'uv'
    uv.write_text(f'''#!{sys.executable}
import json, os, pathlib, shutil, sys
pathlib.Path({str(invocation)!r}).write_text(json.dumps({{'args': sys.argv[1:], 'environment': os.environ['UV_PROJECT_ENVIRONMENT']}}))
interpreter = pathlib.Path(os.environ['UV_PROJECT_ENVIRONMENT']) / 'bin/python'
interpreter.parent.mkdir(parents=True, exist_ok=True)
if not interpreter.exists():
    shutil.copy2({str(python)!r}, interpreter)
''')
    uv.chmod(0o755)
    result = subprocess.run(['bash', str(script)], env={**os.environ, 'PYTHON_BIN': str(python), 'UV_BIN': str(uv)}, capture_output=True, text=True)
    assert configuration.read_text() == 'existing configuration\n'
    if existing not in ('new', 'valid'):
        assert result.returncode != 0 and not invocation.exists()
        if existing == 'shared':
            assert (tmp_path / 'shared/preserved').exists()
        elif existing == 'invalid-directory':
            assert (venv / 'preserved').exists()
        else:
            assert (venv / 'bin/python').read_text() == '#!/bin/sh\nexit 2\n'
        return
    assert result.returncode == 0, result.stderr
    call = json.loads(invocation.read_text())
    assert call['environment'] == str(venv)
    assert call['args'] == ['sync', '--project', 'backend', '--locked', '--no-dev', '--extra', 'sqlserver',
                            '--no-build', '--no-python-downloads', '--python', str(venv / 'bin/python' if existing == 'valid' else python)]

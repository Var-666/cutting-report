"""Check the service model that Docker Compose actually resolves."""
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[3]


def compose_config(*, offline=False, tools=False):
    command = ['docker', 'compose', '--env-file', os.devnull, '-p', 'cutting-test-contract',
               '-f', 'compose.yaml']
    if offline:
        command += ['-f', 'compose.offline.yaml']
    if tools:
        command += ['--profile', 'tools']
    return json.loads(subprocess.check_output(
        [*command, 'config', '--no-env-resolution', '--format', 'json'],
        cwd=ROOT,
        env={**os.environ, 'COMPOSE_PROFILES': '', 'CONSUMER_REPLICAS': '3'},
    ))['services']


@pytest.fixture(scope='module')
def deployment_models():
    return compose_config(), compose_config(offline=True, tools=True)


def test_online_and_offline_resolve_the_same_postgres_release(deployment_models):
    online, offline = deployment_models
    assert online['postgres']['image'].startswith(offline['postgres']['image'] + '@sha256:')
    assert offline['postgres']['pull_policy'] == 'never'


def test_application_roles_use_the_supervisor_and_tools_are_opt_in(deployment_models):
    online, offline = deployment_models
    assert set(online) == {'app', 'postgres'}
    assert set(offline) == {'app', 'postgres', 'migrate'}
    app = online['app']
    assert app['command'] == ['python', '-m', 'app.docker_runtime']
    assert app['init'] is True
    assert app['healthcheck']['test'] == ['CMD', 'python', '-m', 'app.docker_runtime', '--health']
    assert app['environment']['CONSUMER_REPLICAS'] == offline['app']['environment']['CONSUMER_REPLICAS'] == '3'
    assert all('CONSUMER_INSTANCE_ID' not in offline[service]['environment'] for service in ('app', 'migrate'))
    assert offline['migrate']['profiles'] == ['tools']


def test_offline_application_mounts_runtime_assets_read_only(deployment_models):
    _, offline = deployment_models
    for service in ('app', 'migrate'):
        binds = {volume['target']: volume for volume in offline[service]['volumes'] if volume['type'] == 'bind'}
        assert '/app/backend' in binds
        assert all(volume['read_only'] and volume['bind']['selinux'] == 'z' for volume in binds.values())
    assert '/app/scripts/reconcile_cutting_completion_dates.py' in {
        volume['target'] for volume in offline['app']['volumes']
    }

"""Only explicit deployment inputs belong to the opt-in PostgreSQL bootstrap."""
from dataclasses import FrozenInstanceError
import os

import pytest

from app.deployment_configuration import read_deployment


def test_bootstrap_reads_deployment_keys_without_loading_legacy_business_settings(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_VERSION', 'ambient-version')
    monkeypatch.setenv('HTTPS_PROXY', 'ambient-proxy')
    (tmp_path / '.env').write_text(
        'APP_VERSION=from-root\nAPP_ENV=test\nAPP_TIMEZONE=UTC\n'
        'POSTGRES_HOST=root-host\nPOSTGRES_PORT=5434\nPOSTGRES_PASSWORD=root-private\n'
        'APP_CORS_ORIGINS=https://one.example,https://two.example\n'
        'AUTH_COOKIE_SECURE=false\nDATABASE_SOURCES_JSON=not-json\nSMTP_PORT=not-an-integer\n'
    )
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data/settings.env').write_text(
        'APP_ENV=legacy\nPOSTGRES_PORT=bad-port\nPOSTGRES_HOST=legacy-host\nAPP_VERSION=legacy-version\n'
    )
    process = {'APP_ENV': 'production', 'POSTGRES_HOST': 'explicit-host', 'POSTGRES_DATABASE': 'chosen',
               'POSTGRES_USER': 'cutting_app', 'POSTGRES_PASSWORD': 'explicit-password-canary',
               'HTTPS_PROXY': 'https://fixture-proxy.example', 'LLM_API_KEY': 'business-canary',
               'UNRELATED_TEST_KEY': 'unrelated-canary'}
    original = dict(process)
    deployment = read_deployment(tmp_path, process)
    assert deployment.project_root == tmp_path
    assert (deployment.app_env, deployment.app_version, deployment.timezone) == ('production', 'from-root', 'UTC')
    assert (deployment.postgres_host, deployment.postgres_port, deployment.postgres_database) == (
        'explicit-host', 5434, 'chosen')
    assert deployment.postgres_user == 'cutting_app' and deployment.postgres_password == 'explicit-password-canary'
    assert deployment.cors_origins == ('https://one.example', 'https://two.example')
    assert deployment.auth_cookie_secure is False
    assert process == original
    assert deployment.external_environment['HTTPS_PROXY'] == process['HTTPS_PROXY']
    assert not {'LLM_API_KEY', 'UNRELATED_TEST_KEY', 'POSTGRES_PASSWORD'} & deployment.external_environment.keys()
    process['HTTPS_PROXY'] = 'later-input'
    assert deployment.external_environment['HTTPS_PROXY'] == 'https://fixture-proxy.example'
    assert os.environ['APP_VERSION'] == 'ambient-version' and os.environ['HTTPS_PROXY'] == 'ambient-proxy'
    with pytest.raises(FrozenInstanceError):
        setattr(deployment, 'app_env', 'mutated')
    with pytest.raises(TypeError):
        deployment.external_environment['HTTPS_PROXY'] = 'mutated'
    assert all(secret not in repr(deployment) for secret in ('explicit-password-canary', 'business-canary', 'unrelated-canary'))


def test_invalid_deployment_input_does_not_echo_sensitive_text(tmp_path):
    with pytest.raises(ValueError) as error:
        read_deployment(tmp_path, {'POSTGRES_PORT': 'invalid-port-canary', 'POSTGRES_PASSWORD': 'input-password-canary'})
    assert 'invalid-port-canary' not in str(error.value) and 'input-password-canary' not in str(error.value)

from tests.admin_configuration_fixtures import role_runtime, pinned_request, observe
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from dataclasses import replace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.automation import routes as automation
from app.api.runtime import request_automation_settings
from app.config import Settings
from app.services.runtime_settings_store import write_runtime_env


settings = Settings()


def _runtime_settings(tmp_path, **changes):
    values = {
        "project_root": tmp_path,
        "automation_enabled": True,
        "automation_scan_seconds": 15,
        "email_retry_base_seconds": 60,
        "smtp_enabled": True,
        "smtp_host": "smtp.old.example",
        "smtp_port": 587,
        "smtp_username": "reporter",
        "smtp_password": "existing-secret",
        "smtp_from_email": "reports@example.com",
        "smtp_from_name": "报表系统",
        "smtp_use_tls": True,
        "smtp_use_ssl": False,
        "smtp_timeout": 20,
    }
    values.update(changes)
    return replace(settings, **values)


@pytest.fixture
def runtime(tmp_path, postgres_state):
    base = _runtime_settings(tmp_path)
    cfg = state_settings(replace(configuration(tmp_path), **{key: getattr(base, key) for key in (
        'automation_enabled', 'automation_scan_seconds', 'email_retry_base_seconds', 'smtp_enabled', 'smtp_host',
        'smtp_port', 'smtp_username', 'smtp_password', 'smtp_from_email', 'smtp_from_name', 'smtp_use_tls',
        'smtp_use_ssl', 'smtp_timeout')}), postgres_state)
    role = role_runtime(cfg)
    yield role
    role.close()


ADMIN = {'user_id': 'fixture-admin'}


def test_configuration_response_never_contains_smtp_password(
    tmp_path, monkeypatch
) -> None:
    payload = automation.automation_configuration_data(_runtime_settings(tmp_path))

    assert payload["smtp_password_configured"] is True
    assert "smtp_password" not in payload
    assert "existing-secret" not in str(payload)


def test_configuration_save_preserves_other_settings_and_existing_password(
    runtime
) -> None:
    runtime_settings = runtime.database_runtime.current_context.settings
    path = runtime_settings.runtime_settings_env_path
    write_runtime_env(path, {'SQLSERVER_HOST':'production-db'})
    before = path.read_bytes()
    payload = automation.AutomationConfigurationRequest(
        automation_enabled=True,
        automation_scan_seconds=30,
        email_retry_base_seconds=120,
        smtp_enabled=True,
        smtp_host="smtp.new.example",
        smtp_port=465,
        smtp_username="mailer",
        smtp_password=None,
        smtp_from_email="automation@example.com",
        smtp_from_name="切割报表",
        smtp_use_tls=False,
        smtp_use_ssl=True,
        smtp_timeout_seconds=25,
    )

    with pinned_request(runtime) as request:
        response = automation.save_automation_configuration(payload, request, ADMIN)
    saved, _ = runtime.configuration_writer.repository.read_verified_settings()
    assert response['data']['path'] == 'postgresql' and not response['data']['restart_required']
    assert path.read_bytes() == before and saved.smtp_password == 'existing-secret'
    assert saved.smtp_host == 'smtp.new.example' and saved.automation_scan_seconds == 30
    assert saved.smtp_use_ssl and not saved.smtp_use_tls


def test_configuration_save_updates_live_status_and_preserves_password(runtime):
    payload = automation.AutomationConfigurationRequest(automation_enabled=False, automation_scan_seconds=3,
        email_retry_base_seconds=12, smtp_enabled=True, smtp_host='smtp.live.example', smtp_port=465,
        smtp_username='live-user', smtp_password=None, smtp_from_email='live@example.com',
        smtp_use_tls=False, smtp_use_ssl=True, smtp_timeout_seconds=8)
    with pinned_request(runtime) as request:
        before = request_automation_settings(request)
        automation.save_automation_configuration(payload, request, ADMIN)
        assert request_automation_settings(request) is before
        assert automation.status(request)['data']['smtp']['host'] == 'smtp.old.example'
        live = automation.get_automation_configuration(request)['data']
        assert live['smtp_password_configured'] and 'existing-secret' not in str(live)
        assert not live['automation_enabled'] and live['automation_scan_seconds'] == 3 and live['email_retry_base_seconds'] == 12
    with pinned_request(runtime) as request:
        status = automation.status(request)['data']
        assert request_automation_settings(request).smtp_password == 'existing-secret'
        assert not status['automation_enabled'] and status['smtp']['host'] == 'smtp.live.example' and status['smtp']['use_ssl']


def test_failed_save_keeps_active_configuration(runtime, monkeypatch):
    from psycopg import OperationalError
    def fail(*_, **__):
        raise OperationalError('secret-detail')
    monkeypatch.setattr(runtime.configuration_writer, 'save_automation', fail)
    before = observe(runtime)
    with pinned_request(runtime) as request, pytest.raises(HTTPException) as error:
        automation.save_automation_configuration(automation.AutomationConfigurationRequest(), request, ADMIN)
    assert error.value.status_code == 503 and 'secret-detail' not in error.value.detail
    assert observe(runtime) is before


def test_configuration_rejects_conflicting_or_incomplete_smtp_settings() -> None:
    with pytest.raises(ValidationError, match="STARTTLS"):
        automation.AutomationConfigurationRequest(
            smtp_use_tls=True,
            smtp_use_ssl=True,
        )

    with pytest.raises(ValidationError, match="SMTP"):
        automation.AutomationConfigurationRequest(
            smtp_enabled=True,
            smtp_host="",
            smtp_from_email="",
            smtp_use_tls=True,
            smtp_use_ssl=False,
        )


def test_save_uses_runtime_root_and_keeps_existing_operation_snapshot(runtime, tmp_path):
    initial = observe(runtime).settings
    other = _runtime_settings(tmp_path / 'other-app', smtp_password='wrong-global-secret')
    payload = automation.AutomationConfigurationRequest(smtp_enabled=True, smtp_host='new-smtp',
        smtp_from_email='new@example.com', smtp_password='')
    with pinned_request(runtime) as request:
        automation.save_automation_configuration(payload, request, ADMIN)
        assert request_automation_settings(request) is initial
    current = observe(runtime).settings
    assert current.smtp_host == 'new-smtp' and current.smtp_password == 'existing-secret'
    assert initial.smtp_host == 'smtp.old.example' and not other.runtime_settings_env_path.exists()


def test_failed_candidate_preparation_does_not_write_or_publish(runtime, monkeypatch):
    repo = runtime.configuration_writer.repository
    initial = observe(runtime)
    before = repo.read()
    monkeypatch.setattr(repo, 'update', lambda *_, **__: (_ for _ in ()).throw(ValueError('private-details')))
    with pinned_request(runtime) as request, pytest.raises(HTTPException) as error:
        automation.save_automation_configuration(automation.AutomationConfigurationRequest(), request, ADMIN)
    assert error.value.status_code == 422 and 'private-details' not in error.value.detail
    assert repo.read() == before and observe(runtime) is initial


def test_blank_password_keeps_the_latest_value_saved_before_restart(runtime):
    base = dict(smtp_enabled=True, smtp_host='smtp.example.com', smtp_from_email='reports@example.com',
                smtp_use_tls=True, smtp_use_ssl=False)
    with pinned_request(runtime) as request:
        for password in ('new-secret', None):
            automation.save_automation_configuration(
                automation.AutomationConfigurationRequest(**base, smtp_password=password), request, ADMIN)
        assert request_automation_settings(request).smtp_password == 'existing-secret'
    assert observe(runtime).settings.smtp_password == 'new-secret'

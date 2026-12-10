from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from threading import Event

import pytest
from pydantic import ValidationError

from app.modules.automation import routes as automation
from app.api import database
from app.config import Settings
from tests.verified_role_fixtures import build_domain_runtime, current_services
from tests.line_fixtures import configuration, line_settings, source_client
from app.database.sqlserver import SqlServerConfigurationError
from app.models.domain import ReportFilter
from app.modules.cutting.service import QueryService


settings = Settings()


def test_database_and_automation_save_share_one_transactional_record(postgres_state):
    from app.models.database_sources import DatabaseSourceRequest
    runtime = build_domain_runtime(postgres_state[1], role='web')
    source = current_services(runtime).database_sources.get('cutting-production')
    payload = DatabaseSourceRequest.model_validate({**source.model_dump(), 'host': 'new-db.test'})
    ready = Event()
    def save_source():
        assert ready.wait(5)
        runtime.configuration_writer.save_source(payload, updated_by='source-editor')
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            future = pool.submit(save_source)
            ready.set()
            runtime.configuration_writer.save_automation(
                automation.AutomationConfigurationRequest(smtp_host='new-smtp'), updated_by='mail-editor')
            future.result(timeout=5)
        with runtime.configuration_runtime.operation() as published:
            assert published.revision == 3
            assert published.automation_settings.smtp_host == 'new-smtp'
            assert published.services.database_sources.get('cutting-production').host == 'new-db.test'
    finally:
        runtime.close()


def test_blank_database_password_preserves_latest_saved_value_before_restart(postgres_state):
    from app.models.database_sources import DatabaseSourceRequest
    runtime = build_domain_runtime(postgres_state[1], role='web')
    try:
        current = current_services(runtime).database_sources.get('cutting-production')
        payload = DatabaseSourceRequest.model_validate({**current.model_dump(), 'password': 'new-saved-password'})
        runtime.configuration_writer.save_source(payload, updated_by='first')
        blank = DatabaseSourceRequest.model_validate({**current.model_dump(), 'password': ''})
        runtime.configuration_writer.save_source(blank, updated_by='second')
        assert current_services(runtime).database_sources.get(current.id).password.get_secret_value() == 'new-saved-password'
    finally:
        runtime.close()


def test_failed_atomic_write_preserves_file_and_removes_temporary_secret(tmp_path, monkeypatch):
    from app.services import runtime_settings_store as store
    path = tmp_path / "settings.env"
    store.write_runtime_env(path, {"SMTP_HOST": "original"})
    original = path.read_bytes()
    monkeypatch.setattr(store.os, "fsync", lambda _: (_ for _ in ()).throw(OSError("disk unavailable")))
    with pytest.raises(OSError):
        store.write_runtime_env(path, {"SMTP_PASSWORD": "secret"})
    assert path.read_bytes() == original
    assert list(tmp_path.glob(".settings-*.tmp")) == []


@pytest.mark.parametrize("mode", ["excel", "sqlsever", "unknown", "SQLSERVER", "demo "])
def test_invalid_data_source_mode_fails_instead_of_returning_demo(mode):
    with pytest.raises(ValueError, match="APP_DATA_SOURCE_MODE"):
        replace(settings, data_source_mode=mode)


def test_production_requires_explicit_mode():
    with pytest.raises(ValueError, match='必须显式设置 APP_DATA_SOURCE_MODE'):
        replace(settings, app_env='production', data_source_mode='')
    assert replace(settings, app_env='production', data_source_mode='demo').effective_data_source_mode == 'demo'
    assert replace(settings, app_env='production', data_source_mode='sqlserver').effective_data_source_mode == 'sqlserver'


def test_database_configuration_cannot_save_removed_excel_mode():
    connections = {"production": {}, "worker": {}, "file": {}}
    with pytest.raises(ValidationError) as error:
        database.DatabaseConfigurationRequest(data_source_mode="excel", **connections)
    assert error.value.errors()[0]["loc"] == ("data_source_mode",)
    for mode in ("demo", "sqlserver"):
        assert database.DatabaseConfigurationRequest(data_source_mode=mode, **connections).data_source_mode == mode


def test_sqlserver_query_failure_does_not_fall_back_to_local_or_demo_data(monkeypatch):
    cfg = configuration(__import__('pathlib').Path('/tmp/source-test'), real=True)
    service = QueryService(line_settings(cfg), client=source_client(line_settings(cfg)))

    def unavailable(*args):
        raise SqlServerConfigurationError("生产数据库未配置")

    monkeypatch.setattr(service.repository.client, "fetch_all", unavailable)
    with pytest.raises(SqlServerConfigurationError, match="生产数据库未配置"):
        service.fetch_report_data(ReportFilter(report_date=date(2026, 10, 13)))

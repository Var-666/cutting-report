from dataclasses import fields
from pathlib import Path

import pytest

from app.config import Settings
from app.configuration.legacy import load_settings
from tests.admin_configuration_fixtures import role_runtime


@pytest.fixture
def web(postgres_state):
    runtime = role_runtime(postgres_state[1])
    try:
        yield runtime
    finally:
        runtime.close()


def test_invalid_hot_configuration_keeps_last_usable_runtime(web):
    previous = web.configuration_runtime.inspect()[0]
    with pytest.raises(ValueError):
        web.configuration_writer.repository.update({'smtp_port':70000}, updated_by='admin')
    web.configuration_runtime.poll()
    assert web.configuration_runtime.inspect()[0] is previous
    web.configuration_writer.repository.update({'smtp_port':465}, updated_by='admin')
    web.configuration_runtime.poll()
    assert web.configuration_runtime.inspect()[0].services.settings.smtp_port == 465 and not web.configuration_runtime.inspect()[1].error


def test_example_defaults_only_choose_demo_mode_explicitly(tmp_path):
    from app.configuration.legacy import read_env_file
    example = Path(__file__).resolve().parents[3] / '.env.example'
    values, errors = read_env_file(example, environment={}, interpolate=True)
    assert not errors
    assert len(values) <= 30
    defaults = Settings()
    settings = load_settings(tmp_path, {key: value for key, value in values.items() if value is not None})
    differences = {item.metadata['env'] for item in fields(Settings)
                   if 'env' in item.metadata and getattr(defaults, item.name) != getattr(settings, item.name)}
    assert differences == {'APP_DATA_SOURCE_MODE', 'PRODUCTION_LINES_JSON', 'DATABASE_SOURCES_JSON',
                           'WORKER_SOURCE_KEY', 'FILE_SOURCE_KEY', 'DISPATCH_SOURCE_KEY'}
    assert load_settings(tmp_path, {'ALARM_RETENTION_DAYS': '1'}).alarm_retention_days == 30


def test_invalid_hot_boolean_never_silently_disables_automation(web):
    before = web.configuration_runtime.inspect()[0]
    with pytest.raises(ValueError):
        web.configuration_writer.repository.update({'automation_enabled':'wrong'}, updated_by='admin')
    web.configuration_runtime.poll()
    assert web.configuration_runtime.inspect()[0] is before

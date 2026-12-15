import json
from dataclasses import replace

import pytest
from pydantic import SecretStr
from scripts.configuration_maintenance import _require_legacy_equivalence

from app.config import ConfigurationOrigin, Settings
from app.configuration_loader import ENV_FIELDS
from app.configuration_sources import PAGE_OWNED_SWITCHES
from app.database.postgres_migrations import MigrationError
from app.database.source_registry import DatabaseSourceRegistry, source_configs_json
from app.models.business_configuration import (
    STRUCTURED_SETTINGS,
    SWITCH_KEYS,
    BusinessConfiguration,
    BusinessConfigurationError,
)
from tests.line_fixtures import configuration


def test_business_fields_and_deployment_fields_partition_the_settings_contract():
    actual = {ENV_FIELDS[STRUCTURED_SETTINGS.get(key, key)].metadata['env']
              for key in BusinessConfiguration.model_fields if key not in {'magic_box', 'alarm_report_enabled'}}
    deployment = {'APP_ENV', 'APP_TIMEZONE', 'APP_VERSION', 'APP_CORS_ORIGINS', 'AUTH_COOKIE_SECURE',
                  'POSTGRES_HOST', 'POSTGRES_PORT', 'POSTGRES_DATABASE', 'POSTGRES_USER', 'POSTGRES_PASSWORD'}
    derived = {'ENERGY_API_ENABLED', 'SSO_ENABLED', 'MAGIC_BOX_ENABLED'}
    assert len(actual) == 54
    assert actual.isdisjoint(deployment | derived)
    assert actual | deployment | derived == {item.metadata['env'] for item in ENV_FIELDS.values()}
    assert set(SWITCH_KEYS.values()) == PAGE_OWNED_SWITCHES


def test_round_trip_preserves_native_types_credentials_sources_and_line_identity(tmp_path):
    secret = "演示'\"\\$ secret"
    original = configuration(tmp_path, real=True, welding=True, report_data_cache_seconds=0,
        llm_api_key=secret, llm_base_url='https://model.example/v1', llm_model='model',
        llm_enabled=False, smtp_password=secret, energy_api_password=secret, file_http_authorization=secret,
        file_http_cookie=secret, sso_client_secret=secret,
        sso_account_bindings_json='[{"sub":"fixture","user_id":"example"}]',
        origin=ConfigurationOrigin(sources={'LLM_ENABLED': 'data/settings.env'}))
    sources = DatabaseSourceRegistry.from_json(original.database_sources_json).configs()
    sources[0] = sources[0].model_copy(update={'password': SecretStr(secret)})
    original = replace(original, database_sources_json=source_configs_json(sources))
    model = BusinessConfiguration.from_settings(original)
    payload = model.to_storage()
    restored = BusinessConfiguration.from_storage(json.loads(json.dumps(payload)))
    effective = restored.to_settings(original)
    assert restored == model
    assert all(payload[name] == secret for name in (
        'llm_api_key', 'smtp_password', 'energy_api_password', 'file_http_authorization', 'file_http_cookie', 'sso_client_secret'
    ))
    assert isinstance(payload['database_sources'], list) and payload['database_sources'][0]['password'] == secret
    assert isinstance(payload['production_lines'], dict)
    assert isinstance(payload['sso_account_bindings'], list)
    assert payload['llm_enabled'] is False and payload['smtp_enabled'] is None
    assert type(payload['report_data_cache_seconds']) is int and payload['report_data_cache_seconds'] == 0
    assert secret not in repr(model)
    _require_legacy_equivalence(original, restored)
    assert effective.data_source_mode == 'sqlserver' and effective.llm_enabled is False
    assert json.loads(effective.production_lines_json) == model.production_lines.model_dump(mode='json')
    old, new = map(DatabaseSourceRegistry.from_json, (original.database_sources_json, effective.database_sources_json))
    for item in sources:
        assert old.fingerprint(item.id) == new.fingerprint(item.id)
        assert old.connection_identity(item.id) == new.connection_identity(item.id)


def test_process_switches_do_not_become_explicit_and_database_patch_retains_passwords(tmp_path):
    original = configuration(tmp_path, real=True, welding=True, llm_api_key='fixture-key',
        llm_base_url='https://model.example/v1', llm_model='model', smtp_password='fixture-password',
        origin=ConfigurationOrigin(sources={'LLM_ENABLED': 'process'}))
    model = BusinessConfiguration.from_settings(original)
    assert model.llm_enabled is None and model.to_settings(Settings()).llm_enabled
    records = model.to_storage()['database_sources']
    assert isinstance(records, list)
    first, second = records
    updated = model.with_changes({
        'llm_api_key': '', 'smtp_password': None, 'report_data_cache_seconds': 0,
        'database_sources': [{**first, 'password': '', 'name': '新名称'}, second],
    })
    assert updated.report_data_cache_seconds == 0
    assert updated.llm_api_key == model.llm_api_key
    assert updated.smtp_password == model.smtp_password
    assert updated.database_sources[0].password == model.database_sources[0].password
    assert updated.database_sources[0].name == '新名称'


@pytest.mark.parametrize('field, value', [
    ('smtp_port', 'bad-secret'), ('smtp_port', 0), ('worker_source_key', 'missing'),
    ('auth_session_hours', -1), ('auth_session_hours', 10**20), ('energy_max_gap_seconds', -1),
    ('report_data_cache_seconds', -1), ('leadership_report_cache_seconds', -1),
    ('report_background_refresh_seconds', 2147483648), ('leadership_report_reconcile_hour', 24),
    ('llm_enabled', 0), ('llm_enabled', True), ('file_source_mode', 'unrecognized'),
])
def test_invalid_candidate_does_not_leak_its_input(tmp_path, field, value):
    model = BusinessConfiguration.from_settings(configuration(tmp_path))
    with pytest.raises(BusinessConfigurationError) as error:
        model.with_changes({field: value})
    assert 'bad-secret' not in str(error.value)
    assert model.smtp_port == 587 and model.worker_source_key == ''


@pytest.mark.parametrize('field, change, mismatch', [
    ('llm_enabled', True, 'llm_enabled'),
    ('smtp_enabled', False, 'smtp_enabled'),
    ('file_http_cookie', 'changed-cookie-sentinel', 'file_http_cookie'),
    ('report_data_cache_seconds', 1, 'report_data_cache_seconds'),
])
def test_legacy_equivalence_rejects_value_and_override_drift(tmp_path, field, change, mismatch):
    legacy = configuration(tmp_path, llm_base_url='https://ai.example/v1', llm_model='model',
                           llm_api_key='unlogged-secret-sentinel', llm_enabled=False,
                           origin=ConfigurationOrigin(sources={'LLM_ENABLED': 'data/settings.env'}),
                           report_data_cache_seconds=0)
    original = BusinessConfiguration.from_settings(legacy)
    candidate = original.with_changes({field: change})
    with pytest.raises(MigrationError, match=mismatch) as failure:
        _require_legacy_equivalence(legacy, candidate)
    assert 'sentinel' not in str(failure.value)


def test_legacy_equivalence_compares_typed_sources_not_json_whitespace(tmp_path):
    legacy = configuration(tmp_path, real=True, welding=True)
    data = json.loads(legacy.database_sources_json)
    differently_formatted = replace(legacy, database_sources_json=json.dumps(data, sort_keys=True, indent=3))
    candidate = BusinessConfiguration.from_settings(differently_formatted)
    _require_legacy_equivalence(legacy, candidate)
    data[0]['host'] = 'changed.example'
    changed = candidate.with_changes({'database_sources': data})
    with pytest.raises(MigrationError, match='database_sources'):
        _require_legacy_equivalence(legacy, changed)


def test_session_zero_and_inactive_energy_keep_legacy_values(tmp_path):
    config = BusinessConfiguration.from_settings(configuration(tmp_path, real=True))
    changed = config.with_changes({'auth_session_hours': 0, 'energy_max_gap_seconds': 3601})
    assert changed.auth_session_hours == 0
    assert changed.energy_max_gap_seconds == 3601


@pytest.mark.parametrize('value', [0, 1, 3600, 3601])
def test_report_line_mapping_does_not_activate_task_gap_limit(tmp_path, value):
    from tests.line_fixtures import line_settings

    original = configuration(tmp_path, real=True, energy_api_enabled=True, energy_max_gap_seconds=value,
                             energy_api_base_url='https://meter.example', energy_api_username='fixture',
                             energy_api_password='fixture-only')
    restored = BusinessConfiguration.from_settings(original).to_settings(original)
    for settings in (original, restored):
        line = line_settings(settings, 'Cutter01')
        assert line.energy_connected and line.energy_api_enabled
        assert line.energy_report_equipment_ids and line.energy_report_electricity_parameter_ids
        assert line.energy_equipment_ids == ()
        assert line.energy_max_gap_seconds == value
        assert line.energy_report_max_gap_seconds == original.energy_report_max_gap_seconds
        unbound = line_settings(settings, 'Cutter02')
        assert not unbound.energy_connected and not unbound.energy_api_enabled
        assert unbound.energy_max_gap_seconds == value

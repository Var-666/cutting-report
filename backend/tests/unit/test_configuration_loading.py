import json
import os

import pytest

from app.configuration_loader import load_settings
from app.configuration_sources import load_environment
from app.device_config import load_line_catalog
from app.models.database_sources import SOURCE_CONFIGS
from app.models.sso import account_bindings
from tests.line_fixtures import configuration


@pytest.mark.parametrize('source', ['.env', 'process', 'data/settings.env'])
def test_standalone_deployment_sources_supply_typed_settings(tmp_path, source):
    cfg = configuration(tmp_path)
    values = {
        'APP_DATA_SOURCE_MODE': 'SQLSERVER', 'PRODUCTION_LINES_JSON': cfg.production_lines_json,
        'DATABASE_SOURCES_JSON': cfg.database_sources_json, 'APP_CORS_ORIGINS': '',
        'AUTH_COOKIE_SECURE': 'false', 'REPORT_BACKGROUND_REFRESH_SECONDS': '0',
        'SSO_ISSUER': 'https://login.example/issuer', 'SSO_CLIENT_ID': 'example-client',
        'SSO_CLIENT_SECRET': 'fixture-only', 'SSO_REDIRECT_URI': 'https://report.example/callback',
        'SSO_ACCOUNT_BINDINGS_JSON': '[{"sub":"fixture-sub","user_id":"existing-user"}]',
    }
    if source != 'process':
        target = tmp_path / source
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(''.join(f"{key}='{value}'\n" for key, value in values.items()))
    loaded = load_settings(tmp_path, values if source == 'process' else {})
    assert loaded.origin.sources['APP_DATA_SOURCE_MODE'] == source
    assert loaded.effective_data_source_mode == 'sqlserver'
    assert loaded.cors_origins == ()
    assert loaded.auth_cookie_secure is False and loaded.report_background_refresh_seconds == 0
    assert loaded.sso_enabled and loaded.sso_client_secret == 'fixture-only'
    assert account_bindings(loaded.sso_account_bindings_json) == {'fixture-sub': 'existing-user'}
    assert load_line_catalog(loaded.production_lines_json).get('Cutter01').source_key == 'cutting-production'
    assert SOURCE_CONFIGS.validate_json(loaded.database_sources_json)[0].id == 'cutting-production'


def test_mixed_sources_preserve_interpolation_empty_values_and_explicit_switches(tmp_path):
    cfg = configuration(tmp_path)
    sources = json.loads(cfg.database_sources_json)
    primary = sources[0]
    primary.update(host='fake.example', database='fixture-db', username='reader',
                   password='本地 fixture', enabled=True)
    (tmp_path / '.env').write_text(
        'BASE_URL=https://base.example\nLLM_BASE_URL=${BASE_URL}/v1\nLLM_MODEL=base-model\n'
        'SMTP_HOST=base-mail.example\nSMTP_FROM_EMAIL=sender@example.test\n'
        'AUTH_SESSION_HOURS=24\nAPP_VERSION=base\n'
    )
    path = cfg.runtime_settings_env_path
    path.parent.mkdir()
    path.write_text(
        "APP_VERSION='saved'\nLLM_MODEL\nLLM_ENABLED=false\nSMTP_ENABLED=false\n"
        "WORKER_DATABASE_AUTH_ENABLED=false\nFILE_DATABASE_ENABLED=false\n"
        "REPORT_DATA_CACHE_SECONDS=0\nAUTH_SESSION_HOURS=''\nSSO_ACCOUNT_BINDINGS_JSON='[]'\n"
        "LLM_API_KEY='示例$ {literal} \\'quoted\\' \\\\'\n"
    )
    process = {'BASE_URL': 'https://process.example', 'LLM_MODEL': 'process-model',
               'DATABASE_SOURCES_JSON': json.dumps(sources), 'PRODUCTION_LINES_JSON': cfg.production_lines_json,
               'WORKER_SOURCE_KEY': primary['id'], 'FILE_SOURCE_KEY': primary['id'], 'DISPATCH_SOURCE_KEY': primary['id'],
               'ENERGY_API_USERNAME': 'meter-reader', 'ENERGY_API_PASSWORD': 'fixture-only'}
    loaded = load_settings(tmp_path, process)
    assert loaded.app_version == 'saved' and loaded.llm_model == 'process-model'
    assert loaded.llm_base_url == 'https://process.example/v1' and loaded.llm_api_key == "示例$ {literal} 'quoted' \\"
    assert not any((loaded.llm_enabled, loaded.smtp_enabled, loaded.worker_database_auth_enabled, loaded.file_database_enabled))
    assert loaded.magic_box_enabled and loaded.energy_api_enabled
    assert loaded.smtp_host == 'base-mail.example'
    assert loaded.auth_session_hours == 12 and loaded.report_data_cache_seconds == 0
    assert account_bindings(loaded.sso_account_bindings_json) == {}
    assert load_line_catalog(loaded.production_lines_json).get('Cutter02').energy is None
    assert SOURCE_CONFIGS.validate_json(loaded.database_sources_json)[0].password.get_secret_value() == '本地 fixture'


def test_disable_switch_and_missing_files_reuse_original_loader_rules(tmp_path):
    assert load_settings(tmp_path, {}).app_version == '0.1.0'
    (tmp_path / '.env').write_text('APP_VERSION=base\nPYTHON_DOTENV_DISABLED=yes\n')
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data/settings.env').write_text("APP_VERSION='runtime'\n")
    assert load_settings(tmp_path, {}).app_version == 'base'
    assert load_settings(tmp_path, {'APP_VERSION': 'process', 'PYTHON_DOTENV_DISABLED': 'true'}).app_version == 'process'
    assert load_settings(tmp_path, {'PYTHON_DOTENV_DISABLED': 'false'}).app_version == 'runtime'


def test_priority_interpolation_null_empty_and_no_environment_mutation(tmp_path):
    (tmp_path / 'data').mkdir()
    (tmp_path / '.env').write_text('VALUE=base\nBASE=base\nDERIVED=${BASE}\nONLY_BASE=yes\nNULL\n')
    (tmp_path / 'data/settings.env').write_text("VALUE='saved'\nLITERAL='${BASE}'\nEMPTY=''\nNULL\n")
    before = dict(os.environ)
    values, sources, errors = load_environment(tmp_path, {'VALUE': 'process', 'BASE': 'process'})
    assert not errors
    assert values['VALUE'] == 'saved' and sources['VALUE'] == 'data/settings.env'
    assert values['BASE'] == values['DERIVED'] == 'process'
    assert sources['BASE'] == 'process' and sources['DERIVED'] == '.env'
    assert values['LITERAL'] == '${BASE}' and values['EMPTY'] == '' and 'NULL' not in values
    assert os.environ == before

import json

from app.configuration.external import resolve_external_settings


def test_external_services_infer_availability_from_complete_connections():
    sql = {'engine': 'sqlserver', 'host': 'database.example.test', 'port': 1433,
           'database': 'production', 'username': 'reader', 'password': 'fixture'}
    values = {
        'ENERGY_API_BASE_URL': 'https://energy.example.test', 'ENERGY_API_USERNAME': 'reader', 'ENERGY_API_PASSWORD': 'fixture',
        'SSO_ISSUER': 'https://identity.example.test', 'SSO_CLIENT_ID': 'client', 'SSO_CLIENT_SECRET': 'fixture',
        'SSO_REDIRECT_URI': 'https://report.example.test/api/v1/auth/sso/callback',
        'LLM_BASE_URL': 'https://model.example.test', 'LLM_API_KEY': 'fixture', 'LLM_MODEL': 'example-model',
        'SMTP_HOST': 'mail.example.test', 'SMTP_FROM_EMAIL': 'report@example.test',
        'DATABASE_SOURCES_JSON': json.dumps([{'id': 'live', 'name': 'Enabled', **sql},
                                             {'id': 'stopped', 'name': 'Disabled', 'enabled': False, **sql}]),
        'WORKER_SOURCE_KEY': 'live', 'FILE_SOURCE_KEY': 'stopped', 'DISPATCH_SOURCE_KEY': 'live',
        'SSO_ENABLED': 'false', 'FILE_DATABASE_ENABLED': 'true',
    }
    actual, sources = resolve_external_settings(values, dict.fromkeys(values, 'process'))
    for key in ('ENERGY_API_ENABLED', 'SSO_ENABLED', 'LLM_ENABLED', 'SMTP_ENABLED',
                'WORKER_DATABASE_AUTH_ENABLED', 'MAGIC_BOX_ENABLED'):
        assert actual[key] == 'true'
        assert sources[key] == 'derived'
    assert actual['FILE_DATABASE_ENABLED'] == 'false'


def test_saved_page_switch_retains_an_explicit_pause_and_partial_connection_stays_off():
    values = {'SMTP_HOST': 'mail.example.test', 'SMTP_FROM_EMAIL': 'report@example.test',
              'SMTP_ENABLED': 'false', 'LLM_BASE_URL': 'https://model.example.test', 'LLM_ENABLED': 'true'}
    sources = {'SMTP_ENABLED': 'data/settings.env', 'LLM_ENABLED': '.env'}
    actual, origins = resolve_external_settings(values, sources)
    assert actual['SMTP_ENABLED'] == 'false' and origins['SMTP_ENABLED'] == 'data/settings.env'
    assert actual['LLM_ENABLED'] == 'false' and origins['LLM_ENABLED'] == 'default'

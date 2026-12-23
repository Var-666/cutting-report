"""型材页面始终可打开，现场查询仅使用已接入的数据源。"""
import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database.source_registry import DatabaseSourceRegistry
from app.main import create_app
from app.models.business_configuration import BusinessConfiguration
from app.runtime.configuration import read_verified_snapshot
from app.runtime.database import configured_line_catalog, validate_sources
from app.runtime.production_lines import catalog_items
from tests.site import PASSWORD, Site, configuration
from tests.welding_source import welding_source


SOURCE = {
    'id': 'profile-cutting-production', 'engine': 'sqlserver', 'name': '型材库',
    'host': 'profile.invalid', 'port': 1433, 'database': 'sc_ODS_xingcai',
    'username': 'reader', 'password': 'test-only',
}


def test_profile_navigation_before_and_after_source_registration(site: Site) -> None:
    site.account('profile-admin', 'admin')
    with TestClient(create_app(site.deployment)) as client:
        client.post('/api/v1/auth/login', json={'username': 'profile-admin', 'password': PASSWORD}).raise_for_status()

        def profile() -> dict:
            data = client.get('/api/v1/production-lines').raise_for_status().json()['data']
            assert not any(line['type'] == 'profile_cutting' for line in data['catalog']['lines'])
            item, = [line for line in data['items'] if line['type'] == 'profile_cutting']
            assert item['home_path'] == '/admin/profile-cutting/reports'
            assert item['id'] == 'profile-cutting'
            assert item['enabled'] is True
            return item

        initial = profile()
        assert initial['source_configured'] is False
        devices = client.get('/api/v1/devices?include_lines=true').raise_for_status().json()['data']
        assert initial in devices['items']
        assert initial not in client.get('/api/v1/devices').raise_for_status().json()['data']['items']
        assert all(line.type != 'profile_cutting' for line in configured_line_catalog(site.settings).lines)
        saved = client.post('/api/v1/database/sources', json={**SOURCE, 'enabled': False}).raise_for_status()
        assert saved.json()['data']['enabled']
        assert profile()['source_configured'] is True
        settings = read_verified_snapshot(site.db, site.deployment).settings
        catalog = configured_line_catalog(settings)
        registry = DatabaseSourceRegistry.from_json(settings.database_sources_json)
        validate_sources(settings, catalog, registry)
        assert catalog.get('profile-cutting').enabled and registry.get(SOURCE['id']).enabled
        disabled = client.patch('/api/v1/database/sources/profile-cutting-production/enabled', json={'enabled': False})
        assert disabled.status_code == 409
        assert profile()['source_configured'] is True
        other = client.post('/api/v1/database/sources', json={**SOURCE, 'id': 'quality', 'enabled': False})
        assert not other.raise_for_status().json()['data']['enabled']
        enabled = client.patch('/api/v1/database/sources/quality/enabled', json={'enabled': True})
        assert enabled.raise_for_status().json()['data']['enabled']


def test_production_profile_uses_existing_line_identity_without_second_switch() -> None:
    line = dict(id='profile-1', name='型材一线', type='profile_cutting', source_key=SOURCE['id'], enabled=False)
    settings = Settings(app_env='production', data_source_mode='sqlserver',
                        production_lines_json=json.dumps({'lines': [line]}),
                        database_sources_json=json.dumps([SOURCE]))
    catalog = configured_line_catalog(settings)
    validate_sources(settings, catalog, DatabaseSourceRegistry.from_json(settings.database_sources_json))
    item, = catalog_items(catalog)
    assert item['id'] == 'profile-1' and item['enabled'] and item['source_configured']
    assert [(item.id, item.enabled) for item in catalog.lines] == [('profile-1', True)]


def test_legacy_device_sources_become_readable_without_enabling_unrelated_services(tmp_path: Path) -> None:
    settings = configuration(tmp_path)
    sources = json.loads(settings.database_sources_json)
    for source in sources:
        source.update(password='test-only', enabled=False)
    lines = json.loads(settings.production_lines_json)
    for line in lines['lines']:
        if line['type'] == 'welding':
            line['source_key'] = 'custom-welder'
        if line['id'] == 'Cutter02':
            line['enabled'] = False
    sources[1]['id'] = 'custom-welder'
    config = BusinessConfiguration.from_settings(replace(
        settings, database_sources_json=json.dumps(sources), production_lines_json=json.dumps(lines),
    ))
    assert all(source.enabled for source in config.database_sources)
    assert config.production_lines.get('welding').enabled
    assert not config.production_lines.get('Cutter02').enabled
    current = config.to_settings(settings)
    assert not current.worker_database_auth_enabled and not current.file_database_enabled
    assert current.effective_data_source_mode == 'demo'


@pytest.mark.parametrize('via_source', [False, True])
def test_saving_welding_connection_activates_line_and_rejects_device_switches(site: Site, via_source: bool) -> None:
    site.account('device-admin', 'admin')
    headers = {'X-Production-Line': 'welding'}
    with welding_source() as source, TestClient(create_app(site.deployment)) as client:
        client.post('/api/v1/auth/login', json={'username': 'device-admin', 'password': PASSWORD}).raise_for_status()

        def welding_enabled() -> bool:
            data = client.get('/api/v1/database/configuration', headers=headers).raise_for_status().json()['data']
            return data['welding']['enabled']

        assert not welding_enabled()
        payload = source.model_dump(include={'host', 'port', 'database', 'username'})
        payload.update(enabled=False, password=source.password.get_secret_value())
        if via_source:
            data = {**source.model_dump(exclude={'password'}), 'password': payload['password']}
            client.put(f'/api/v1/database/sources/{source.id}', json=data).raise_for_status()
        else:
            client.put('/api/v1/database/welding/configuration', headers=headers, json=payload).raise_for_status()
        assert welding_enabled()
        for key in ('cutting-production', source.id):
            assert client.patch(f'/api/v1/database/sources/{key}/enabled', json={'enabled': False}).status_code == 409
        assert client.get(f'/api/v1/database/sources/{source.id}').raise_for_status().json()['data']['enabled']
        client.post('/api/v1/database/welding/test-connection', headers=headers,
                    json={**payload, 'password': None}).raise_for_status()

"""型材页面始终可打开，现场查询仅使用已接入的数据源。"""
import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.database.source_registry import DatabaseSourceRegistry
from app.main import create_app
from app.runtime.database import admin_line_catalog, configured_line_catalog, validate_sources
from tests.site import PASSWORD, Site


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
            return item

        assert not profile()['enabled']
        assert all(line.type != 'profile_cutting' for line in configured_line_catalog(site.settings).lines)
        client.post('/api/v1/database/sources', json=SOURCE).raise_for_status()
        assert profile()['enabled']
        client.patch('/api/v1/database/sources/profile-cutting-production/enabled',
                     json={'enabled': False}).raise_for_status()
        assert not profile()['enabled']


def test_production_profile_uses_existing_line_identity_without_second_switch() -> None:
    line = dict(id='profile-1', name='型材一线', type='profile_cutting', source_key=SOURCE['id'], enabled=False)
    settings = Settings(app_env='production', data_source_mode='sqlserver',
                        production_lines_json=json.dumps({'lines': [line]}),
                        database_sources_json=json.dumps([SOURCE]))
    catalog = configured_line_catalog(settings)
    validate_sources(settings, catalog, DatabaseSourceRegistry.from_json(settings.database_sources_json))
    assert catalog == admin_line_catalog(settings)
    assert [(item.id, item.enabled) for item in catalog.lines] == [('profile-1', True)]

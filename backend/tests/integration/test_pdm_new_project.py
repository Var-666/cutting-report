from fastapi.testclient import TestClient
import pytest

from app.api.auth import require_admin
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.database.sqlserver import SqlServerClient, SqlServerConfigurationError
from app.main import create_app
from app.modules.cutting.pdm_catalog import publish_catalog_snapshot
from app.modules.cutting.pdm_catalog_contracts import PdmCatalogSnapshotRequest
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings


INCREMENT_API = '/api/v1/integrations/pdm/files'
CUTTING_API = '/api/v1/cutting'


@pytest.fixture
def project_client(postgres_state, tmp_path):
    database, _, _ = postgres_state
    settings = state_settings(configuration(
        tmp_path, real=True, file_database_enabled=True, file_source_key='cutting-production',
    ), postgres_state)
    publish_catalog_snapshot(PostgresPdmCatalogRepository(settings, database),
        PdmCatalogSnapshotRequest.model_validate({
            'snapshot_id': 'initial', 'revision': 1, 'projects': [{
                'project_id': 'P001', 'project_name': 'Existing', 'ship_no': 'SHIP-001',
                'files': [], 'catalogs': [
                    {'catalog_id': key, 'parent_id': None, 'title': '重名目录'} for key in ('C001', 'C002')
                ],
            }],
        }))
    app = create_app(settings)
    app.dependency_overrides[require_admin] = lambda: {'username': 'admin', 'role': 'admin'}
    with TestClient(app) as client:
        yield client


def file_to_create(project_id, document_id, path='船体/410S/板材/Gen指令'):
    return {'operation': 'create', 'project_id': project_id, 'document_id': document_id,
            'document_no': f'{document_id}.gen', 'catalog_path': path, 'new_version_id': 'PD001',
            'file_path': f'{project_id}/{document_id}.gen', 'version': 'V'}


def source_project(parameters):
    assert parameters == ('P002',)
    return [{'project_id': 'P002', 'project_name': '新船项目', 'ship_no': 'SHIP-002', 'state': '生效'}]


def test_first_file_imports_the_project_and_its_directory_path(project_client, monkeypatch):
    calls = []

    def fetch(client, sql, parameters):
        assert client.source == 'cutting-production'
        assert 'dbo.BasicConfig_ProjectInfo' in sql
        calls.append(parameters)
        return source_project(parameters)

    monkeypatch.setattr(SqlServerClient, 'fetch_all', fetch)
    for document_id in ('D001', 'D002'):
        result = project_client.patch(INCREMENT_API, json={
            'request_id': f'add-{document_id}', 'files': [file_to_create('P002', document_id)],
        })
        assert result.status_code == 200, result.text
    assert calls == [('P002',)]

    projects = project_client.get(f'{CUTTING_API}/projects', params={'keyword': 'SHIP-002'}).json()['data']['items']
    assert [(row['project_id'], row['project_name']) for row in projects] == [('P002', '新船项目')]

    tree = project_client.get(f'{CUTTING_API}/catalogs', params={'project_id': 'P002'}).json()['data']['tree']
    names = []
    while tree:
        node, = tree
        names.append(node['title'])
        tree = node['children']
    assert names == ['船体', '410S', '板材', 'Gen指令']
    files = project_client.get(f'{CUTTING_API}/files', params={
        'project_id': 'P002', 'catalog_id': node['catalog_id'],
    }).json()['data']['items']
    assert {file['document_id'] for file in files} == {'D001', 'D002'}
    assert all(file['ship_no'] == 'SHIP-002' for file in files)


def test_conflicting_directory_rolls_back_new_project(project_client, monkeypatch):
    monkeypatch.setattr(SqlServerClient, 'fetch_all', lambda _, sql, parameters: source_project(parameters))
    result = project_client.patch(INCREMENT_API, json={'request_id': 'mixed-projects', 'files': [
        file_to_create('P002', 'D001'), file_to_create('P001', 'D002', '重名目录'),
    ]})
    assert result.status_code == 409 and result.json()['detail'] == 'AMBIGUOUS_CATALOG_PATH:D002'
    projects = project_client.get(f'{CUTTING_API}/projects').json()['data']['items']
    assert [row['project_id'] for row in projects] == ['P001']


@pytest.mark.parametrize(('unavailable', 'status', 'detail'), [
    (False, 409, 'PROJECT_NOT_IN_CATALOG:P002'),
    (True, 503, '无法读取 PDM 项目信息'),
])
def test_new_project_requires_readable_projects_in_pdm(project_client, monkeypatch, unavailable, status, detail):
    def fetch(_, sql, parameters):
        assert parameters == ('P002',)
        if unavailable:
            raise SqlServerConfigurationError('source unavailable')
        return []

    monkeypatch.setattr(SqlServerClient, 'fetch_all', fetch)
    result = project_client.patch(INCREMENT_API, json={
        'request_id': 'unavailable-project', 'files': [file_to_create('P002', 'D001')],
    })
    assert result.status_code == status and result.json()['detail'] == detail

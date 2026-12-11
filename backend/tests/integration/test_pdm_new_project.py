from fastapi.testclient import TestClient
import pytest

from app.api.auth import require_admin
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.main import create_app
from app.modules.cutting.pdm_catalog import publish_catalog_snapshot
from app.modules.cutting.pdm_catalog_contracts import PdmCatalogSnapshotRequest
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.verified_role_fixtures import verified_deployment


INCREMENT_API = '/api/v1/integrations/pdm/files'
CUTTING_API = '/api/v1/cutting'


@pytest.fixture
def project_client(postgres_state, tmp_path):
    database, _, _ = postgres_state
    settings = state_settings(configuration(tmp_path), postgres_state)
    publish_catalog_snapshot(PostgresPdmCatalogRepository(settings, database),
        PdmCatalogSnapshotRequest.model_validate({
            'snapshot_id': 'initial', 'revision': 1, 'projects': [{
                'project_id': 'P001', 'project_name': 'Existing', 'ship_no': 'SHIP-001',
                'files': [], 'catalogs': [
                    {'catalog_id': key, 'parent_id': None, 'title': '重名目录'} for key in ('C001', 'C002')
                ],
            }],
        }))
    app = create_app(verified_deployment(settings))
    app.dependency_overrides[require_admin] = lambda: {'username': 'admin', 'role': 'admin'}
    with TestClient(app) as client:
        yield client


def file_to_create(project_id, document_id, path='25000-9SS/船体/101C/板材/Gen指令', ship_no='CMYZ0189'):
    return {'operation': 'create', 'project_id': project_id, 'document_id': document_id,
            'document_no': f'{document_id}.gen', 'catalog_path': path, 'ship_no': ship_no, 'new_version_id': 'PD001',
            'file_path': f'{project_id}/{document_id}.gen', 'version': 'V'}


def test_first_file_creates_the_project_and_its_directory_path_without_pdm_sql(project_client):
    for document_id in ('D001', 'D002'):
        result = project_client.patch(INCREMENT_API, json={
            'request_id': f'add-{document_id}', 'files': [file_to_create('P002', document_id)],
        })
        assert result.status_code == 200, result.text

    projects = project_client.get(f'{CUTTING_API}/projects', params={'keyword': 'CMYZ0189'}).json()['data']['items']
    assert [(row['project_id'], row['project_name'], row['ship_no']) for row in projects] == [
        ('P002', '25000-9SS', 'CMYZ0189'),
    ]

    tree = project_client.get(f'{CUTTING_API}/catalogs', params={'project_id': 'P002'}).json()['data']['tree']
    names = []
    while tree:
        node, = tree
        names.append(node['title'])
        tree = node['children']
    assert names == ['船体', '101C', '板材', 'Gen指令']
    files = project_client.get(f'{CUTTING_API}/files', params={
        'project_id': 'P002', 'catalog_id': node['catalog_id'],
    }).json()['data']['items']
    assert {file['document_id'] for file in files} == {'D001', 'D002'}
    assert all(file['ship_no'] == 'CMYZ0189' for file in files)


def test_conflicting_directory_rolls_back_new_project(project_client):
    result = project_client.patch(INCREMENT_API, json={'request_id': 'mixed-projects', 'files': [
        file_to_create('P002', 'D001'), file_to_create('P001', 'D002', 'Existing/重名目录'),
    ]})
    assert result.status_code == 409 and result.json()['detail'] == 'AMBIGUOUS_CATALOG_PATH:D002'
    projects = project_client.get(f'{CUTTING_API}/projects').json()['data']['items']
    assert [row['project_id'] for row in projects] == ['P001']


def test_add_to_existing_project_retains_its_saved_name_and_ship_number(project_client):
    result = project_client.patch(INCREMENT_API, json={
        'request_id': 'existing', 'files': [file_to_create('P001', 'D001', '路径中的项目名/新目录')],
    })
    assert result.status_code == 200, result.text
    project, = project_client.get(f'{CUTTING_API}/projects').json()['data']['items']
    assert (project['project_name'], project['ship_no']) == ('Existing', 'SHIP-001')
    file, = project_client.get(f'{CUTTING_API}/files', params={'project_id': 'P001'}).json()['data']['items']
    assert file['catalog_title'] == '新目录'


def test_directory_with_project_name_is_reused_across_batches(project_client):
    path = '25000-9SS/25000-9SS/Gen指令'
    for document_id in ('D001', 'D002'):
        result = project_client.patch(INCREMENT_API, json={
            'request_id': document_id, 'files': [file_to_create('P002', document_id, path, ship_no=None)],
        })
        assert result.status_code == 200, result.text

    tree = project_client.get(f'{CUTTING_API}/catalogs', params={'project_id': 'P002'}).json()['data']['tree']
    folder, = tree
    assert (folder['title'], folder['is_project_root']) == ('25000-9SS', False)
    leaf, = folder['children']
    assert leaf['title'] == 'Gen指令' and not leaf['children']
    files = project_client.get(f'{CUTTING_API}/files', params={
        'project_id': 'P002', 'catalog_id': leaf['catalog_id'],
    }).json()['data']['items']
    assert {file['document_id'] for file in files} == {'D001', 'D002'}
    assert all(file['ship_no'] is None for file in files)
    app = project_client.app
    runtime = app.state.runtime
    admin = runtime.users.create_user(username='admin', display_name='Admin', password='test-admin-password',
                                      role='admin', now='2026-11-24T09:00:00+08:00')
    app.dependency_overrides[require_admin] = lambda: admin
    draft = project_client.post(f'{CUTTING_API}/dispatches/batch', json={'machine_ip': '10.1.133.197', 'items': [
        {key: files[0][key] for key in ('document_id', 'version_id', 'file_path')},
    ]})
    assert draft.status_code == 201, draft.text
    assert draft.json()['data']['items'][0]['dispatch']['file_location'] == '25000-9SS / 25000-9SS / Gen指令'


@pytest.mark.parametrize('path', ['25000-9SS', '25000-9SS//Gen指令'])
def test_create_requires_project_and_directory_names(project_client, path):
    result = project_client.patch(INCREMENT_API, json={
        'request_id': 'invalid-path', 'files': [file_to_create('P002', 'D001', path)],
    })
    assert result.status_code == 422
    assert result.json()['detail'][0]['loc'][-1] == 'catalog_path'


def test_create_accepts_ten_directory_levels_and_rejects_eleven(project_client):
    directories = [f'目录{i}' for i in range(1, 11)]
    path = '/'.join(['25000-9SS', *directories])
    for document_id, catalog_path, expected in [('D001', path, 200), ('D002', f'{path}/第十一层', 422)]:
        result = project_client.patch(INCREMENT_API, json={
            'request_id': document_id, 'files': [file_to_create('P002', document_id, catalog_path)],
        })
        assert result.status_code == expected, result.text
    catalogs = project_client.get(f'{CUTTING_API}/catalogs', params={'project_id': 'P002'})
    assert catalogs.status_code == 200, catalogs.text
    assert [row['title'] for row in catalogs.json()['data']['items']] == directories


def test_update_rejects_replacing_a_file_with_the_same_version_id(project_client):
    result = project_client.patch(INCREMENT_API, json={
        'request_id': 'create', 'files': [file_to_create('P002', 'D001')],
    })
    assert result.status_code == 200, result.text
    result = project_client.patch(INCREMENT_API, json={'request_id': 'same-version', 'files': [{
        'operation': 'update', 'project_id': 'P002', 'document_id': 'D001',
        'old_version_id': 'PD001', 'new_version_id': 'PD001', 'file_path': 'P002/replacement.gen',
    }]})
    assert result.status_code == 422, result.text
    assert 'new_version_id must differ from old_version_id' in result.json()['detail'][0]['msg']
    file, = project_client.get(f'{CUTTING_API}/files', params={'project_id': 'P002'}).json()['data']['items']
    assert (file['version_id'], file['file_path']) == ('PD001', 'P002/D001.gen')


def test_inconsistent_project_details_are_rejected_before_creating_any_files(project_client):
    response = project_client.patch(INCREMENT_API, json={'request_id': 'inconsistent', 'files': [
        file_to_create('P002', 'D001'), file_to_create('P002', 'D002', ship_no='OTHER'),
    ]})
    assert response.status_code == 422
    projects = project_client.get(f'{CUTTING_API}/projects').json()['data']['items']
    assert [row['project_id'] for row in projects] == ['P001']

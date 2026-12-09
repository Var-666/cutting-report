from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

from fastapi.testclient import TestClient
import httpx

from app.api.auth import require_admin
from app.main import create_app
from app.modules.dispatch.magic_box import MagicBoxClient
from tests.dispatch_fixtures import FixedMagicConfig
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings


CATALOG_API = '/api/v1/integrations/pdm/catalog-snapshots'
INCREMENT_API = '/api/v1/integrations/pdm/files'
PROCESSING_API = '/api/v1/integrations/pdm/processing-status'
CUTTING_API = '/api/v1/cutting'


def snapshot():
    return {'snapshot_id': 'pdm-18', 'revision': 18, 'projects': [
        {'project_id': 'P001', 'project_name': 'Alpha', 'ship_no': 'CMIP-F001', 'state': '生效',
         'catalogs': [{'catalog_id': 'C2', 'parent_id': 'C1', 'title': 'GEN', 'catalog_type': '2'},
                      {'catalog_id': 'C1', 'parent_id': None, 'title': 'Hull'}],
         'files': [{'document_id': 'D001', 'catalog_id': 'C2', 'document_no': 'S301C160A601.gen',
                    'version_id': 'V1', 'file_path': 'P001/GEN/file_A.gen', 'physical_file_id': 'F1',
                    'physical_version_no': '10', 'operate_time': '2026-11-24T09:00:00'}]},
        {'project_id': 'P002', 'project_name': 'Beta', 'ship_no': None, 'catalogs': [], 'files': []},
    ]}


def catalog_app(tmp_path, postgres_state):
    source = tmp_path / 'fo'
    versions = source / 'P001' / 'GEN'
    versions.mkdir(parents=True)
    (versions / 'file_A.gen').write_bytes(b'GEN A')
    (versions / 'file_B.gen').write_bytes(b'GEN B')
    settings = state_settings(configuration(tmp_path,
        file_source_mode='local', file_source_local_root=str(source)), postgres_state)
    return create_app(settings)


def test_pdm_snapshot_serves_normal_catalog_download_and_dispatch_paths(postgres_state, tmp_path):
    app = catalog_app(tmp_path, postgres_state)
    body = snapshot()
    with TestClient(app) as client:
        runtime = app.state.runtime
        initial = runtime.database_runtime.current_context
        admin = runtime.users.create_user(username='admin', display_name='Admin', password='test-admin-password',
                                          role='admin', now='2026-11-24T09:00:00+08:00')
        app.dependency_overrides[require_admin] = lambda: admin

        assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'mock'
        invalid = deepcopy(body)
        invalid['projects'][0]['files'][0]['catalog_id'] = 'missing'
        assert client.post(CATALOG_API, json=invalid).status_code == 422
        assert runtime.database_runtime.current_context is initial
        accepted = client.post(CATALOG_API, json=body)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()['data'] == {'snapshot_id': 'pdm-18', 'revision': 18}
        context = runtime.database_runtime.current_context
        service = context.cutting_dispatch
        service.magic_config = FixedMagicConfig()
        assert initial.cutting_dispatch.pdm.mode == 'mock'
        assert context.file_downloads.pdm is service.pdm
        assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'postgres'
        assert {row['project_id'] for row in client.get(f'{CUTTING_API}/projects').json()['data']['items']} == {'P001', 'P002'}
        tree = client.get(f'{CUTTING_API}/catalogs', params={'project_id': 'P001'}).json()['data']['tree']
        assert tree[0]['children'][0]['catalog_id'] == 'C2'
        files = client.get(f'{CUTTING_API}/files', params={'project_id': 'P001', 'catalog_id': 'C2', 'keyword': 'a601'})
        assert files.status_code == 200
        assert files.json()['data']['items'][0]['version_id'] == 'V1'
        result = client.post(f'{CUTTING_API}/files/search', json={
            'filters': {'rules': [
                {'field': 'catalog_type', 'operator': 'eq', 'value': 2},
                {'field': 'operate_date', 'operator': 'eq', 'value': '2026-11-24'},
                {'field': 'document_no', 'operator': 'contains', 'value': 'a601'},
            ]}, 'sort': [{'field': 'physical_version_no', 'direction': 'desc'}],
        })
        assert result.status_code == 200, result.text
        assert [row['document_id'] for row in result.json()['data']['items']] == ['D001']

        download = client.post('/api/v1/cutting/downloads', json={
            'document_id': 'D001', 'version_id': 'V1', 'file_path': 'P001/GEN/file_A.gen',
        })
        assert download.status_code == 201, download.text
        old = service.create_dispatch(document_id=None, download_id=download.json()['data']['download_id'],
                                      machine_ip='10.1.133.197', material='A0', thickness=16, quantity=1, user=admin)

        updated = deepcopy(body)
        updated.update(snapshot_id='pdm-19', revision=19)
        updated['projects'][0]['files'][0].update(version_id='V2', file_path='P001/GEN/file_B.gen')
        assert client.post(CATALOG_API, json=updated).status_code == 200
        assert client.post(CATALOG_API, json=body).json()['data']['revision'] == 18
        assert service.pdm.get_file('D001')['version_id'] == 'V2'
        assert client.post(f'{CUTTING_API}/dispatches/{old["dispatch_id"]}/execute').status_code == 409
        assert runtime.dispatches.get(old['dispatch_id'])['version_id'] == 'V1'

    with TestClient(app) as client:
        assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'postgres'
        assert client.get(f'{CUTTING_API}/files', params={'project_id': 'P001'}).json()['data']['items'][0]['version_id'] == 'V2'


def test_snapshot_conflicts_and_invalid_snapshots_keep_current_catalog(postgres_state, tmp_path):
    app = catalog_app(tmp_path, postgres_state)
    original = snapshot()
    with TestClient(app) as client:
        assert client.post(CATALOG_API, json=original).status_code == 200
        changed = deepcopy(original)
        changed['projects'][0]['project_name'] = 'Conflict'
        assert client.post(CATALOG_API, json=changed).json()['detail'] == 'SNAPSHOT_ID_CONFLICT'
        changed.update(snapshot_id='pdm-stale', revision=17)
        assert client.post(CATALOG_API, json=changed).json()['detail'] == 'STALE_REVISION'
        changed.update(snapshot_id='pdm-19', revision=19)
        changed['projects'].pop()
        assert client.post(CATALOG_API, json=changed).status_code == 422
        changed['projects'].append(original['projects'][1])
        changed['projects'][0]['catalogs'][1]['parent_id'] = 'C2'
        response = client.post(CATALOG_API, json=changed)
        assert response.status_code == 422 and response.json()['detail'] == 'projects[0].catalogs: parent cycle'
        changed['projects'][0]['catalogs'][1]['parent_id'] = None
        changed['projects'][0]['files'][0]['file_path'] = '../malformed.gen'
        invalid = client.post(CATALOG_API, json=changed)
        assert invalid.status_code == 422 and invalid.json()['detail'][0]['loc'][-1] == 'file_path'

        repository = app.state.runtime.database_runtime.current_context.cutting_dispatch.pdm
        assert repository.list_projects('Alpha')[0]['project_name'] == 'Alpha'
        changed['projects'][0]['files'][0]['file_path'] = 'P001/GEN/file_A.gen'
        another = deepcopy(changed)
        another.update(snapshot_id='pdm-20', revision=20)
        another['projects'][0]['project_name'] = 'Newest'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda payload: client.post(CATALOG_API, json=payload), [changed, another]))
        assert results[1].status_code == 200
        assert results[0].status_code in {200, 409}
        assert client.post(CATALOG_API, json=another).json()['data']['revision'] == 20
        assert repository.list_projects('Newest')[0]['project_id'] == 'P001'


def incremental_update():
    return {'request_id': 'pdm-update-19', 'revision': 19, 'files': [
        {'project_id': 'P001', 'document_id': 'D001', 'expected_version_id': 'V1',
         'version_id': 'V2', 'file_path': 'P001/GEN/file_B.gen', 'physical_file_id': 'F2'},
    ]}


def test_increment_updates_only_requested_files_and_shares_snapshot_revision(postgres_state, tmp_path):
    app = catalog_app(tmp_path, postgres_state)
    body = snapshot()
    existing_file = body['projects'][0]['files'][0]
    body['projects'][0]['files'].append({**existing_file, 'document_id': 'D002', 'document_no': 'other.gen'})
    update = incremental_update()
    with TestClient(app) as client:
        def patch(payload):
            return client.patch(INCREMENT_API, json=payload)

        assert patch(update).json()['detail'] == 'FULL_SNAPSHOT_REQUIRED'
        assert client.post(CATALOG_API, json=body).status_code == 200
        assert patch({**update, 'revision': 20}).json()['detail'] == 'REVISION_GAP'
        invalid = deepcopy(update)
        invalid['files'].append({**invalid['files'][0], 'document_id': 'D002', 'expected_version_id': 'wrong'})
        conflict = patch(invalid)
        assert conflict.status_code == 409 and conflict.json()['detail'] == 'FILE_VERSION_CONFLICT:D002'
        repository = app.state.runtime.database_runtime.current_context.cutting_dispatch.pdm
        assert repository.get_file('D001')['version_id'] == repository.get_file('D002')['version_id'] == 'V1'

        response = patch(update)
        assert response.status_code == 200, response.text
        receipt = {'request_id': 'pdm-update-19', 'revision': 19, 'updated_count': 1}
        assert response.json()['data'] == receipt
        updated_file = repository.get_file('D001')
        assert (updated_file['version_id'], updated_file['file_path'], updated_file['physical_file_id']) == (
            'V2', 'P001/GEN/file_B.gen', 'F2',
        )
        assert updated_file['physical_version_no'] is None
        assert updated_file['operate_time'] == existing_file['operate_time']
        assert repository.get_file('D002')['version_id'] == 'V1'
        assert patch(update).json()['data'] == receipt
        assert patch(invalid).json()['detail'] == 'SNAPSHOT_ID_CONFLICT'
        body.update(snapshot_id='pdm-19', revision=19)
        assert client.post(CATALOG_API, json=body).json()['detail'] == 'STALE_REVISION'
        body.update(snapshot_id='pdm-20', revision=20)
        body['projects'][0]['files'][0].update(version_id='V3', file_path='P001/GEN/file_C.gen')
        assert client.post(CATALOG_API, json=body).status_code == 200
        assert patch(update).json()['data'] == receipt
        assert repository.get_file('D001')['version_id'] == 'V3'


def test_increment_uses_pdm_status_query_and_checks_current_dispatch(postgres_state, tmp_path):
    app = catalog_app(tmp_path, postgres_state)
    update = incremental_update()
    uploaded_name = 'CMIP-F001_301C_V1_S301C160A601.gen'
    calls = []

    def magic_box(request):
        if request.url.path == '/api/time':
            return httpx.Response(200, json={'status': 0, 'data': '2026-11-24 10:00:00'})
        assert request.url.path == '/api/monitor/machine/history'
        calls.append(request.url.params['ip'])
        return httpx.Response(200, json={'status': 0, 'data': []})

    with TestClient(app) as client:
        assert client.post(CATALOG_API, json=snapshot()).status_code == 200
        runtime = app.state.runtime
        service = runtime.database_runtime.current_context.cutting_dispatch
        service._now = lambda: '2026-11-24T10:00:00+08:00'
        service.magic_config = FixedMagicConfig()
        service.magic_client_factory = lambda config: MagicBoxClient(config, transport=httpx.MockTransport(magic_box))
        admin = runtime.users.create_user(username='admin', display_name='Admin', password='test-admin-password',
                                          role='admin', now=service._now())
        draft = service.create_dispatch(document_id='D001', machine_ip='10.1.133.197',
                                        material='A0', thickness=16, quantity=1, user=admin)
        lookup = {'file_names': [uploaded_name]}
        not_sent = client.post(PROCESSING_API, json=lookup)
        assert not_sent.json()['data'] == [{'file_name': uploaded_name, 'status': 0}]
        uploading = runtime.dispatches.transition(draft['dispatch_id'], expected={'ready'}, status='pushing',
            stage='uploading', uploaded_file_name=uploaded_name, require_catalog_version=True, now=service._now())
        assert uploading['stage'] == 'uploading'
        pending = client.patch(INCREMENT_API, json=update)
        assert pending.status_code == 409 and pending.json()['detail'] == 'OLD_DISPATCH_ACTIVE:D001'

        with runtime.dispatches.connect() as connection:
            connection.execute("UPDATE cutting_dispatches SET status='sent', stage='complete', sent_at=%s WHERE dispatch_id=%s",
                               ('2026-11-24T09:00:00+08:00', draft['dispatch_id']))
        pending = client.patch(INCREMENT_API, json=update)
        assert pending.status_code == 409 and pending.json()['detail'] == 'OLD_DISPATCH_ACTIVE:D001'
        assert calls == []

        with runtime.dispatches.connect() as connection:
            connection.execute("UPDATE cutting_dispatches SET status='cancelled' WHERE dispatch_id=%s", (draft['dispatch_id'],))
        not_started = client.post(PROCESSING_API, json=lookup)
        assert not_started.json()['data'] == [{'file_name': uploaded_name, 'status': 1}]
        assert calls == ['10.1.133.197']
        assert client.patch(INCREMENT_API, json=update).status_code == 200
        assert client.patch(INCREMENT_API, json=update).status_code == 200
        assert calls == ['10.1.133.197']
        assert service.pdm.get_file('D001')['version_id'] == 'V2'
        assert runtime.dispatches.get(draft['dispatch_id'])['version_id'] == 'V1'
        assert runtime.dispatches.transition(draft['dispatch_id'], expected={'cancelled'}, status='pushing',
            stage='assigning', require_catalog_version=True, now=service._now()) is None

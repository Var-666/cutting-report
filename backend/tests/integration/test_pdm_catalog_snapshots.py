from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

from fastapi.testclient import TestClient
import httpx
import pytest
from pydantic import ValidationError

from app.api.auth import require_admin
from app.database.pdm_catalog import CatalogSnapshotConflict, CatalogSnapshotOmission, PostgresPdmCatalogRepository
from app.database.sqlserver import SqlServerClient, SqlServerConfigurationError
from app.main import create_app
from app.modules.cutting.pdm_catalog import PdmCatalogValidationError, publish_catalog_snapshot
from app.modules.cutting.pdm_catalog_contracts import PdmCatalogSnapshotRequest
from app.modules.dispatch.magic_box import MagicBoxClient
from tests.dispatch_fixtures import FixedMagicConfig
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.verified_role_fixtures import verified_deployment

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
                    'physical_version_no': '10', 'operator_job_no': '00125', 'operate_time': '2026-11-24T09:00:00'}]},
        {'project_id': 'P002', 'project_name': 'Beta', 'ship_no': None, 'catalogs': [], 'files': []},
    ]}


def catalog_app(tmp_path, postgres_state, *, auto_import=False):
    source = tmp_path / 'fo'
    versions = source / 'P001' / 'GEN'
    versions.mkdir(parents=True)
    (versions / 'file_A.gen').write_bytes(b'GEN A')
    (versions / 'file_B.gen').write_bytes(b'GEN B')
    settings = state_settings(configuration(tmp_path, real=auto_import, file_database_enabled=auto_import,
        file_source_key='cutting-production', file_source_mode='local',
        file_source_local_root=str(source)), postgres_state)
    return create_app(verified_deployment(settings), initialize_pdm_catalog=auto_import)


def publish_snapshot(state, payload):
    database, settings, _ = state
    return publish_catalog_snapshot(PostgresPdmCatalogRepository(settings, database),
                                    PdmCatalogSnapshotRequest.model_validate(payload))


def test_web_deployment_imports_sqlserver_catalog_once(postgres_state, tmp_path, monkeypatch):
    app = catalog_app(tmp_path, postgres_state, auto_import=True)
    calls = []
    admin = {'username': 'admin', 'role': 'admin'}
    app.dependency_overrides[require_admin] = lambda: admin

    def fetch_all(client, sql, parameters):
        assert client.source == 'cutting-production'
        assert not parameters
        calls.append(sql)
        if len(calls) == 1:
            assert 'dbo.BasicConfig_ProjectInfo' in sql
            return [{'project_id': 'P001', 'project_name': 'Alpha', 'ship_no': 'CMGT0063'}]
        if len(calls) == 2:
            assert 'dbo.PDM_NCDocumentCatalog' in sql
            return [{'project_id': 'P001', 'catalog_id': 'C1', 'parent_id': None, 'title': 'Hull'}]
        assert len(calls) == 3 and 'dbo.PDM_DesignDocumentInfo' in sql
        return [{'project_id': 'P001', 'catalog_id': 'C1', 'document_id': 'D001', 'version_id': 'DB-version',
                 'version': 'V', 'document_no': 'file_A.gen', 'file_path': r'P001\GEN\file_A.gen'},
                {'project_id': 'P001', 'catalog_id': 'C1', 'document_id': 'D002', 'version_id': 'DB-version',
                 'version': 'V', 'document_no': 'file_B..xlsx', 'file_path': 'P001/GEN./file_B..xlsx'}]

    monkeypatch.setattr(SqlServerClient, 'fetch_all', fetch_all)
    for _ in range(2):
        with TestClient(app) as client:
            assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'postgres'
            files = client.get(f'{CUTTING_API}/files', params={'project_id': 'P001', 'catalog_id': 'C1'})
            assert files.status_code == 200, files.text
            good, bad = files.json()['data']['items']
            assert (good['version_id'], good['file_path'], good['path_available']) == ('DB-version', 'P001/GEN/file_A.gen', True)
            assert (bad['document_id'], bad['file_path'], bad['path_available']) == ('D002', 'P001/GEN./file_B..xlsx', False)
    assert len(calls) == 3


def test_failed_deployment_import_keeps_direct_sqlserver_source(postgres_state, tmp_path, monkeypatch):
    app = catalog_app(tmp_path, postgres_state, auto_import=True)
    app.dependency_overrides[require_admin] = lambda: {'username': 'admin', 'role': 'admin'}

    def unavailable(*_):
        raise SqlServerConfigurationError('source unavailable')

    monkeypatch.setattr(SqlServerClient, 'fetch_all', unavailable)
    with TestClient(app) as client:
        assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'sqlserver'
        response = client.patch(INCREMENT_API, json=incremental_update())
        assert response.status_code == 409 and response.json()['detail'] == 'FULL_SNAPSHOT_REQUIRED'


def test_pdm_snapshot_serves_normal_catalog_download_and_dispatch_paths(postgres_state, tmp_path):
    app = catalog_app(tmp_path, postgres_state)
    body = snapshot()
    assert CATALOG_API not in app.openapi()['paths']
    with TestClient(app) as client:
        runtime = app.state.runtime
        admin = runtime.users.create_user(username='admin', display_name='Admin', password='test-admin-password',
                                          role='admin', now='2026-11-24T09:00:00+08:00')
        app.dependency_overrides[require_admin] = lambda: admin
        assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'mock'
        assert client.post(CATALOG_API, json=body).status_code in {404, 405}

    invalid = deepcopy(body)
    invalid['projects'][0]['files'][0]['catalog_id'] = 'missing'
    with pytest.raises(PdmCatalogValidationError, match='catalog not found in project'):
        publish_snapshot(postgres_state, invalid)
    assert publish_snapshot(postgres_state, body).revision == 18

    with TestClient(app) as client:
        runtime = app.state.runtime
        context = runtime.database_runtime.current_context
        service = context.cutting_dispatch
        service.magic_config = FixedMagicConfig()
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

        download = context.file_downloads.download(
            document_id='D001', version_id='V1', file_path='P001/GEN/file_A.gen', user=admin,
        )
        old = service.create_dispatch(document_id=None, download_id=download['download_id'],
                                      machine_ip='10.1.133.197', material='A0', thickness=16, quantity=1, user=admin)

        updated = deepcopy(body)
        updated.update(snapshot_id='pdm-19', revision=19)
        updated['projects'][0]['files'][0].update(version_id='V2', file_path='P001/GEN/file_B.gen')
        assert publish_snapshot(postgres_state, updated).revision == 19
        assert publish_snapshot(postgres_state, body).revision == 18
        assert service.pdm.get_file('D001')['version_id'] == 'V2'
        assert client.post(f'{CUTTING_API}/dispatches/{old["dispatch_id"]}/execute').status_code == 409
        assert runtime.dispatches.get(old['dispatch_id'])['version_id'] == 'V1'

    with TestClient(app) as client:
        assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'postgres'
        assert client.get(f'{CUTTING_API}/files', params={'project_id': 'P001'}).json()['data']['items'][0]['version_id'] == 'V2'


def test_snapshot_conflicts_and_invalid_snapshots_keep_current_catalog(postgres_state):
    original = snapshot()
    publish_snapshot(postgres_state, original)
    changed = deepcopy(original)
    changed['projects'][0]['project_name'] = 'Conflict'
    with pytest.raises(CatalogSnapshotConflict, match='SNAPSHOT_ID_CONFLICT'):
        publish_snapshot(postgres_state, changed)
    changed.update(snapshot_id='pdm-stale', revision=17)
    with pytest.raises(CatalogSnapshotConflict, match='STALE_REVISION'):
        publish_snapshot(postgres_state, changed)
    changed.update(snapshot_id='pdm-19', revision=19)
    changed['projects'].pop()
    with pytest.raises(CatalogSnapshotOmission, match='existing project omitted'):
        publish_snapshot(postgres_state, changed)
    changed['projects'].append(original['projects'][1])
    changed['projects'][0]['catalogs'][1]['parent_id'] = 'C2'
    with pytest.raises(PdmCatalogValidationError, match='parent cycle'):
        publish_snapshot(postgres_state, changed)
    changed['projects'][0]['catalogs'][1]['parent_id'] = None
    changed['projects'][0]['files'][0]['file_path'] = '../malformed.gen'
    with pytest.raises(ValidationError, match='file_path'):
        publish_snapshot(postgres_state, changed)

    database, settings, _ = postgres_state
    repository = PostgresPdmCatalogRepository(settings, database)
    assert repository.list_projects('Alpha')[0]['project_name'] == 'Alpha'
    changed['projects'][0]['files'][0]['file_path'] = 'P001/GEN/file_A.gen'
    another = deepcopy(changed)
    another.update(snapshot_id='pdm-20', revision=20)
    another['projects'][0]['project_name'] = 'Newest'

    def publish_if_current(payload):
        try:
            return publish_snapshot(postgres_state, payload).revision
        except CatalogSnapshotConflict as error:
            assert str(error) == 'STALE_REVISION'
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish_if_current, [changed, another]))
    assert results[0] in {19, None} and results[1] == 20
    assert publish_snapshot(postgres_state, another).revision == 20
    assert repository.list_projects('Newest')[0]['project_id'] == 'P001'


def incremental_update(**details):
    return {'request_id': 'pdm-update-19', 'files': [
        {'operation': 'update', 'project_id': 'P001', 'document_id': 'D001', 'old_version_id': 'V1',
         'new_version_id': 'V2', 'version': 'V1', 'file_path': 'P001/GEN/file_B.gen', **details},
    ]}


def new_file(document_id='D003', project_id='P001', path='Hull/GEN/新增'):
    return {'operation': 'create', 'project_id': project_id, 'document_id': document_id,
            'document_no': f'{document_id}.gen', 'catalog_path': f'Alpha/{path}', 'new_version_id': 'generated-id',
            'ship_no': 'CMIP-F001', 'version': 'V', 'file_path': 'P001/GEN/file_A.gen'}


def test_increment_applies_mixed_operations_atomically_without_client_revision(postgres_state, tmp_path):
    app = catalog_app(tmp_path, postgres_state)
    body = snapshot()
    existing_file = body['projects'][0]['files'][0]
    body['projects'][0]['files'].append({**existing_file, 'document_id': 'D002', 'document_no': 'other.gen'})
    update = incremental_update(operator='李平', operator_job_no=None)
    update['files'].extend([new_file(), new_file('D004')])
    publish_snapshot(postgres_state, body)
    with TestClient(app) as client:
        def patch(payload):
            return client.patch(INCREMENT_API, json=payload)

        assert patch({**update, 'revision': 19}).status_code == 422
        invalid = deepcopy(update)
        invalid['files'][0]['old_version_id'] = 'wrong'
        conflict = patch(invalid)
        assert conflict.status_code == 409 and conflict.json()['detail'] == 'FILE_VERSION_CONFLICT:D001'
        repository = app.state.runtime.database_runtime.current_context.cutting_dispatch.pdm
        assert repository.get_file('D001')['version_id'] == repository.get_file('D002')['version_id'] == 'V1'
        assert repository.get_file('D003') is None
        assert not any(directory['title'] == '新增' for directory in repository.list_catalogs('P001'))

        response = patch(update)
        assert response.status_code == 200, response.text
        receipt = {'request_id': 'pdm-update-19', 'created_count': 2, 'updated_count': 1}
        assert response.json()['data'] == receipt
        updated_file = repository.get_file('D001')
        assert (updated_file['version_id'], updated_file['version'], updated_file['file_path']) == (
            'V2', 'V1', 'P001/GEN/file_B.gen',
        )
        assert updated_file['physical_file_id'] is None and updated_file['physical_version_no'] is None
        assert updated_file['operate_time'] == existing_file['operate_time']
        assert updated_file['operator'] == '李平' and updated_file['operator_job_no'] is None
        assert repository.get_file('D002')['version_id'] == 'V1'
        created, another = (repository.get_file(document_id) for document_id in ('D003', 'D004'))
        assert created['catalog_id'] == another['catalog_id'] and another['operator'] is None
        assert (created['catalog_title'], created['catalog_parent_id'], created['version']) == ('新增', 'C2', 'V')
        assert patch(update).json()['data'] == receipt
        changed = {**update, 'files': [{**update['files'][0], 'operate_time': None}, *update['files'][1:]]}
        assert patch(changed).json()['detail'] == 'SNAPSHOT_ID_CONFLICT'

        duplicate = patch({'request_id': 'duplicate', 'files': [new_file()]})
        assert duplicate.status_code == 409 and duplicate.json()['detail'] == 'FILE_ALREADY_IN_CATALOG:D003'
        missing = patch({'request_id': 'missing', 'files': [
            {**update['files'][0], 'document_id': 'D009'},
        ]})
        assert missing.status_code == 409 and missing.json()['detail'] == 'FILE_NOT_IN_CATALOG:D009'


def test_increment_reuses_hidden_root_and_rejects_ambiguous_directory(postgres_state, tmp_path):
    app = catalog_app(tmp_path, postgres_state)
    body = snapshot()
    roots = body['projects'][0]['catalogs']
    roots[1]['title'] = 'Alpha'
    roots.append({'catalog_id': 'C3', 'parent_id': 'C1', 'title': 'GEN'})
    publish_snapshot(postgres_state, body)
    with TestClient(app) as client:
        response = client.patch(INCREMENT_API, json={
            'request_id': 'ambiguous',
            'files': [new_file('D005', path='新增/明细'), new_file(path='GEN/ambiguous')],
        })
        assert response.status_code == 409 and response.json()['detail'] == 'AMBIGUOUS_CATALOG_PATH:D003'
        repository = app.state.runtime.database_runtime.current_context.cutting_dispatch.pdm
        assert not any(directory['title'] == '新增' for directory in repository.list_catalogs('P001'))
        response = client.patch(INCREMENT_API, json={'request_id': 'visible', 'files': [new_file(path='新增')]})
        assert response.status_code == 200, response.text
        assert repository.get_file('D003')['catalog_parent_id'] == 'C1'

        def add_to_shared_path(document_id):
            return client.patch(INCREMENT_API, json={
                'request_id': f'concurrent-{document_id}', 'files': [new_file(document_id, path='并发/明细')],
            })

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(add_to_shared_path, ('D004', 'D005')))
        assert [response.status_code for response in responses] == [200, 200]
        assert repository.get_file('D004')['catalog_id'] == repository.get_file('D005')['catalog_id']


def test_incremented_file_can_be_browsed_dispatched_and_queried(postgres_state, tmp_path):
    app = catalog_app(tmp_path, postgres_state)
    publish_snapshot(postgres_state, snapshot())
    actual_name = 'CMIP-F001_V_D003.gen'

    def magic_box(request):
        match request.url.path:
            case '/api/time':
                data = '2026-11-24 10:00:00'
            case '/api/task/upload':
                assert actual_name.encode() in request.content and b'GEN A' in request.content
                data = 'uploaded-task'
            case '/api/task/assign':
                data = None
            case '/api/monitor/machine/history':
                data = []
            case _:
                pytest.fail(f'Unexpected Magic Box request: {request.url}')
        return httpx.Response(200, json={'status': 0, 'data': data})

    with TestClient(app) as client:
        runtime = app.state.runtime
        admin = runtime.users.create_user(username='admin', display_name='Admin', password='test-admin-password',
                                          role='admin', now='2026-11-24T09:00:00+08:00')
        app.dependency_overrides[require_admin] = lambda: admin
        service = runtime.database_runtime.current_context.cutting_dispatch
        service.magic_config = FixedMagicConfig()
        service.magic_client_factory = lambda config: MagicBoxClient(config, transport=httpx.MockTransport(magic_box))

        metadata = dict(pbs_info='410S', operator='李平', operator_job_no='00125', operate_time='2026-11-12T16:09:22')
        change = client.patch(INCREMENT_API, json={'request_id': 'dispatch-new-file', 'files': [new_file() | metadata]})
        assert change.status_code == 200, change.text
        tree = client.get(f'{CUTTING_API}/catalogs', params={'project_id': 'P001'}).json()['data']['tree']
        directory, = tree[0]['children'][0]['children']
        assert directory['title'] == '新增'
        files = client.get(f'{CUTTING_API}/files', params={'project_id': 'P001', 'catalog_id': directory['catalog_id']})
        file, = files.json()['data']['items']
        assert file['document_id'] == 'D003' and file['path_available']
        assert {key: file[key] for key in metadata} == metadata
        batch = client.post(f'{CUTTING_API}/dispatches/batch', json={'machine_ip': '10.1.133.197', 'items': [
            {key: file[key] for key in ('document_id', 'version_id', 'file_path')},
        ]})
        assert batch.status_code == 201 and batch.json()['data']['created_count'] == 1, batch.text
        draft = batch.json()['data']['items'][0]['dispatch']
        dispatched = client.post(f"{CUTTING_API}/dispatches/{draft['dispatch_id']}/execute", json={})
        assert dispatched.status_code == 200 and dispatched.json()['data']['uploaded_file_name'] == actual_name
        status = client.post(PROCESSING_API, json={'file_names': [actual_name]})
        assert status.json()['data'] == [{'file_name': actual_name, 'status': 1}]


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

    publish_snapshot(postgres_state, snapshot())
    with TestClient(app) as client:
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

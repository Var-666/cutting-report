import json
from random import Random
from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient

from app.api.auth import require_admin
from app.database.coordination import CONSUMER_LEASE, CoordinationRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.database.sqlserver import SqlServerClient, SqlServerConfigurationError
from app.models.configuration_contracts import ReportCacheConfiguration
from tests.integration.test_pdm_catalog_snapshots import CUTTING_API, INCREMENT_API, catalog_app, incremental_update


def mark_worker_ready(postgres_state):
    repository = CoordinationRepository(postgres_state[0])
    status = {'report_alive': True, 'scheduler_alive': True, 'automation_alive': True, 'email_alive': True}
    for role in ('scheduler', CONSUMER_LEASE, 'automation'):
        owner = repository.acquire(role, ttl=30)
        assert owner and repository.renew(role, owner, ttl=30, status=status)


def wait_for_pdm_mode(client, expected):
    deadline = monotonic() + 8
    while True:
        response = client.get(f'{CUTTING_API}/status')
        assert response.status_code == 200
        mode = response.json()['data']['pdm']['mode']
        if mode == expected:
            return
        assert monotonic() < deadline, mode
        sleep(0.05)


def test_web_deployment_imports_sqlserver_catalog_once(postgres_state, tmp_path, monkeypatch):
    app = catalog_app(tmp_path, postgres_state, auto_import=True)
    calls = []
    first_query = Event()
    release_import = Event()
    admin = {'username': 'admin', 'role': 'admin'}
    app.dependency_overrides[require_admin] = lambda: admin

    def fetch_all(client, sql, parameters):
        assert client.source == 'cutting-production'
        assert not parameters
        calls.append(sql)
        if len(calls) == 1:
            assert 'dbo.BasicConfig_ProjectInfo' in sql
            first_query.set()
            assert release_import.wait(8), 'test did not release the blocked PDM query'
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
    with TestClient(app) as client:
        try:
            health = client.get('/api/v1/health')
            assert health.status_code == 200
            assert not health.json()['data']['background_ready']
            assert not first_query.is_set()
            mark_worker_ready(postgres_state)
            assert first_query.wait(8)
            assert client.get('/api/v1/health').json()['data']['background_ready']
            assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'sqlserver'
        finally:
            release_import.set()
        wait_for_pdm_mode(client, 'postgres')
        assert_published_files(client)
    with TestClient(app) as restarted:
        wait_for_pdm_mode(restarted, 'postgres')
        assert_published_files(restarted)
    assert len(calls) == 3


def assert_published_files(client):
    files = client.get(f'{CUTTING_API}/files', params={'project_id': 'P001', 'catalog_id': 'C1'})
    assert files.status_code == 200, files.text
    good, bad = files.json()['data']['items']
    assert (good['version_id'], good['file_path'], good['path_available']) == ('DB-version', 'P001/GEN/file_A.gen', True)
    assert (bad['document_id'], bad['file_path'], bad['path_available']) == ('D002', 'P001/GEN./file_B..xlsx', False)


def test_failed_deployment_import_keeps_direct_sqlserver_source(postgres_state, tmp_path, monkeypatch):
    app = catalog_app(tmp_path, postgres_state, auto_import=True)
    app.dependency_overrides[require_admin] = lambda: {'username': 'admin', 'role': 'admin'}

    def unavailable(*_):
        raise SqlServerConfigurationError('source unavailable')

    monkeypatch.setattr(SqlServerClient, 'fetch_all', unavailable)
    mark_worker_ready(postgres_state)
    with TestClient(app) as client:
        assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'sqlserver'
        response = client.patch(INCREMENT_API, json=incremental_update())
        assert response.status_code == 409 and response.json()['detail'] == 'FULL_SNAPSHOT_REQUIRED'


def test_import_discards_snapshot_when_configuration_changes(postgres_state, tmp_path, monkeypatch):
    app = catalog_app(tmp_path, postgres_state, auto_import=True)
    app.dependency_overrides[require_admin] = lambda: {'username': 'admin', 'role': 'admin'}
    reading_files = Event()
    release_import = Event()
    results = iter((
        [{'project_id': 'P001', 'project_name': 'Alpha', 'ship_no': None}],
        [{'project_id': 'P001', 'catalog_id': 'C1', 'parent_id': None, 'title': 'Hull'}],
        [{'project_id': 'P001', 'catalog_id': 'C1', 'document_id': 'D001', 'version_id': 'V1',
          'document_no': 'file_A.gen', 'file_path': 'P001/GEN/file_A.gen'}],
    ))

    def fetch_all(_, sql, __):
        if 'dbo.PDM_DesignDocumentInfo' in sql:
            reading_files.set()
            assert release_import.wait(8)
        return next(results)

    monkeypatch.setattr(SqlServerClient, 'fetch_all', fetch_all)
    mark_worker_ready(postgres_state)
    with TestClient(app) as client:
        try:
            assert reading_files.wait(8)
            revision = app.state.runtime.configuration_writer.save_report_cache(ReportCacheConfiguration(
                current_seconds=73, history_seconds=119, query_seconds=0, refresh_seconds=37),
                updated_by='fixture-admin').revision
            assert revision == 2
            assert client.get('/api/v1/health').json()['data']['background_ready']
        finally:
            release_import.set()

    database, settings, _ = postgres_state
    assert not PostgresPdmCatalogRepository(settings, database).has_snapshot()
    with database.connect() as connection:
        assert connection.execute('SELECT project_id FROM pdm_catalog_projects').fetchall() == []


def test_catalog_index_limit_keeps_web_available_and_rolls_back_import(postgres_state, tmp_path, monkeypatch, capsys):
    app = catalog_app(tmp_path, postgres_state, auto_import=True)
    app.dependency_overrides[require_admin] = lambda: {'username': 'admin', 'role': 'admin'}
    random = Random(174)
    # Distinct four-byte characters keep the directory index key above its per-row limit.
    ids = [''.join(map(chr, random.sample(range(0x10000, 0x100000), 128))) for _ in range(3)]
    project_id, catalog_id, document_id = ids
    document_no = ''.join(map(chr, random.sample(range(0x10000, 0x100000), 512)))
    results = iter((
        [{'project_id': project_id, 'project_name': 'Alpha', 'ship_no': None}],
        [{'project_id': project_id, 'catalog_id': catalog_id, 'parent_id': None, 'title': 'Hull'}],
        [
            {'project_id': project_id, 'catalog_id': catalog_id, 'document_id': 'D001', 'version_id': 'V1',
             'document_no': 'file_A.gen', 'file_path': 'P001/GEN/file_A.gen'},
            {'project_id': project_id, 'catalog_id': catalog_id, 'document_id': document_id, 'version_id': 'V1',
             'document_no': document_no, 'file_path': 'P001/GEN/file_B.gen'},
        ],
    ))
    monkeypatch.setattr(SqlServerClient, 'fetch_all', lambda *_: next(results))
    mark_worker_ready(postgres_state)

    with TestClient(app) as client:
        assert client.get(f'{CUTTING_API}/status').json()['data']['pdm']['mode'] == 'sqlserver'
    database, settings, _ = postgres_state
    assert not PostgresPdmCatalogRepository(settings, database).has_snapshot()
    with database.connect() as connection:
        assert connection.execute('SELECT document_id FROM pdm_catalog_files').fetchall() == []
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith('{')]
    assert {event.get('error_type') for event in events
            if event.get('error_code') == 'PDM_CATALOG_IMPORT_FAILED'} == {'ProgramLimitExceeded'}

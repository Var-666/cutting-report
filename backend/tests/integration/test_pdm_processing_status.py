from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx

from app.main import create_app
from app.modules.dispatch.service import CuttingDispatchService
from app.modules.cutting.pdm_routes import router
from app.modules.dispatch.magic_box import MagicBoxClient, MagicBoxConfig
from tests.dispatch_fixtures import FixedMagicConfig, dispatch_service
from tests.verified_role_fixtures import verified_deployment
from tests.web_fixtures import embedded_app, replace_database_services


PATH = '/api/v1/integrations/pdm/processing-status'
FIRST_MACHINE = '10.147.1.40'
SECOND_MACHINE = '10.147.1.38'
NOW = '2026-11-24T08:00:00+08:00'
SENT = '2026-11-23T23:15:00+08:00'


def dispatch_candidate(filename, machine=FIRST_MACHINE, sent_at=SENT):
    return {'filename': filename, 'machine_ip': machine, 'sent_at': sent_at, 'processing_finished_at': None}


def record(name, start, end):
    return {'FileName': name, 'StartTime': start, 'EndTime': end}


def status_client(rows, handler):
    app = embedded_app()
    settings = app.state.runtime.database_runtime.current_context.settings
    config = MagicBoxConfig('http://magic.internal:8080', 'box-token', 'box-secret')
    service = CuttingDispatchService(
        settings, None, SimpleNamespace(processing_candidates=lambda _: rows), None,
        magic_config=SimpleNamespace(get=lambda: config),
        magic_client_factory=lambda cfg: MagicBoxClient(cfg, transport=httpx.MockTransport(handler)),
    )
    service._now = lambda: NOW
    replace_database_services(app, cutting_dispatch=service)

    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'req_test'
        return await call_next(request)

    app.include_router(router)
    return TestClient(app)


def test_pdm_status_queries_each_machine_once_and_merges_completed_first():
    calls = []

    def magic_box(request):
        calls.append(request)
        if request.url.path == '/api/time':
            return httpx.Response(200, json={'status': 0, 'data': '2026-11-24 08:00:00'})
        assert request.url.path == '/api/monitor/machine/history'
        assert request.headers['token'] == 'box-token'
        assert request.headers['sign']
        assert request.url.params['startDate'] == '2026-11-23'
        assert request.url.params['endDate'] == '2026-11-25'
        if request.url.params['ip'] == FIRST_MACHINE:
            return httpx.Response(200, json={'status': 0, 'data': [
                record('DONE.GEN', '2026-11-23 23:20:00', None),
                record('running.gen', '2026-11-24 07:45:00', ''),
                record('queued.gen', '2026-11-23 23:14:59', '2026-11-23 23:20:00'),
                record('queued.gen', '2026-11-24 08:00:01', None),
            ]})
        assert request.url.params['ip'] == SECOND_MACHINE
        return httpx.Response(200, json={'status': 0, 'data': [
            record('done.gen', '2026-11-23 23:25:00', '2026-11-24 00:01:00'),
        ]})

    rows = [dispatch_candidate('done.gen'), dispatch_candidate('done.gen', SECOND_MACHINE),
            dispatch_candidate('running.gen'), dispatch_candidate('queued.gen')]
    with status_client(rows, magic_box) as client:
        response = client.post(PATH, json={
            'file_names': ['draft.gen', 'queued.gen', 'running.gen', 'DONE.GEN', 'done.gen'],
        })
    assert response.status_code == 200
    assert response.json() == {'success': True, 'request_id': 'req_test', 'data': [
        {'file_name': 'draft.gen', 'status': 0},
        {'file_name': 'queued.gen', 'status': 1},
        {'file_name': 'running.gen', 'status': 2},
        {'file_name': 'DONE.GEN', 'status': 3},
        {'file_name': 'done.gen', 'status': 3},
    ]}
    assert len(calls) == 3


def test_pdm_status_keeps_other_results_when_magic_box_times_out_or_omits_data():
    def magic_box(request):
        if request.url.path == '/api/time':
            return httpx.Response(200, json={'status': 0, 'data': '2026-11-24 08:00:00'})
        if request.url.params['ip'] == FIRST_MACHINE:
            raise httpx.ReadTimeout('timed out', request=request)
        return httpx.Response(200, json={'status': 0, 'msg': 'OK'})

    rows = [dispatch_candidate('timeout.gen'), dispatch_candidate('incomplete.gen', SECOND_MACHINE),
            dispatch_candidate('pending.gen', sent_at=None)]
    with status_client(rows, magic_box) as client:
        response = client.post(PATH, json={
            'file_names': ['timeout.gen', 'incomplete.gen', 'pending.gen', 'draft.gen'],
        })
    assert response.status_code == 200
    assert response.json()['data'] == [
        {'file_name': 'timeout.gen', 'status': None, 'error': 'MAGIC_BOX_TIMEOUT'},
        {'file_name': 'incomplete.gen', 'status': None, 'error': 'HISTORY_INCOMPLETE'},
        {'file_name': 'pending.gen', 'status': None, 'error': 'DISPATCH_UNCONFIRMED'},
        {'file_name': 'draft.gen', 'status': 0},
    ]


def test_pdm_status_accepts_internal_request_without_token_and_skips_magic_for_undispatched():
    def magic_box(request):
        raise AssertionError(f'Unexpected request to {request.url.path}')

    with status_client([], magic_box) as client:
        for names in ([], ['../draft.gen'], ['draft'], ['draft.gen'] * 101):
            assert client.post(PATH, json={'file_names': names}).status_code == 422
        response = client.post(PATH, json={'file_names': ['draft.gen']})
    assert response.status_code == 200
    assert response.json()['data'] == [{'file_name': 'draft.gen', 'status': 0}]


def test_pdm_status_prefers_saved_completion_and_skips_magic_box(postgres_state):
    app = create_app(verified_deployment(postgres_state[1]))
    calls = []

    def magic_box(request):
        calls.append(request.url.path)
        raise httpx.ReadTimeout('timed out', request=request)

    with TestClient(app) as client:
        runtime = app.state.runtime
        service = runtime.database_runtime.current_context.cutting_dispatch
        service.magic_config = FixedMagicConfig()
        service.magic_client_factory = lambda cfg: MagicBoxClient(cfg, transport=httpx.MockTransport(magic_box))
        service._now = lambda: NOW
        admin = runtime.users.create_user(username='admin', display_name='Admin', password='test-admin-password',
                                          role='admin', now=SENT)
        document_id = service.pdm.files[0]['document_id']
        queued = service.create_dispatch(document_id=document_id, machine_ip=FIRST_MACHINE, user=admin)
        completed = service.create_dispatch(document_id=document_id, machine_ip=SECOND_MACHINE, user=admin)
        with runtime.dispatches.connect() as connection:
            connection.execute("""
                UPDATE cutting_dispatches SET is_simulation=0, uploaded_file_name='actual.gen', remote_task_id=dispatch_id
                WHERE dispatch_id=ANY(%s)
            """, ([queued['dispatch_id'], completed['dispatch_id']],))
            connection.execute("UPDATE cutting_dispatches SET status='sent', sent_at=%s WHERE dispatch_id=%s",
                               (SENT, queued['dispatch_id']))
        assert runtime.dispatches.record_completion(task_identifier=completed['task_identifier'],
            finished_at='2026-11-24T00:01:00+08:00', finish_by=SECOND_MACHINE, received_at=NOW)

        response = client.post(PATH, json={'file_names': ['ACTUAL.GEN', 'different.gen']})
        assert response.status_code == 200, response.text
        assert response.json()['data'] == [
            {'file_name': 'ACTUAL.GEN', 'status': 3},
            {'file_name': 'different.gen', 'status': 0},
        ]
        assert calls == []


def test_repository_selects_actual_uploaded_name_and_keeps_legacy_dispatches(state_database, tmp_path):
    service, repository, admin = dispatch_service(state_database, tmp_path)
    draft = service.create_dispatch(document_id=service.pdm.files[0]['document_id'],
        machine_ip=FIRST_MACHINE, material='A0', thickness=12, quantity=1, user=admin)
    assert repository.processing_candidates(['actual.gen']) == []
    with repository.connect() as connection:
        connection.execute("UPDATE cutting_dispatches SET is_simulation=0, status='sent', sent_at=%s WHERE dispatch_id=%s",
                           (SENT, draft['dispatch_id']))
    assert repository.processing_candidates(['actual.gen'])[0]['filename'] is None
    download_id = 'dl_test'
    with repository.connect() as connection:
        connection.execute('INSERT INTO cutting_downloads VALUES (%s, %s, %s, %s, %s, %s)',
                           (download_id, draft['document_id'], 'downloaded', SENT, SENT, '{"filename":"Actual.GEN"}'))
        connection.execute('UPDATE cutting_dispatches SET download_id=%s WHERE dispatch_id=%s',
                           (download_id, draft['dispatch_id']))
    assert repository.processing_candidates(['other.gen']) == []
    row, = repository.processing_candidates(['actual.gen'])
    assert row['filename'] == 'Actual.GEN' and row['sent_at'] == SENT
    uploaded_name = 'CMIP-F262004_806C_V2_Actual.GEN'
    with repository.connect() as connection:
        connection.execute('UPDATE cutting_dispatches SET uploaded_file_name=%s WHERE dispatch_id=%s',
                           (uploaded_name, draft['dispatch_id']))
    row, = repository.processing_candidates([uploaded_name.lower()])
    assert row['filename'] == uploaded_name
    assert repository.processing_candidates(['actual.gen', 'cmip-f262004_806c_v1_actual.gen']) == []

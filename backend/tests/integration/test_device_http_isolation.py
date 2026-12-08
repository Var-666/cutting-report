from tests.runtime_factories import make_device_runtime, make_pipeline_stub
from tests.web_fixtures import request_for, embedded_app, database_services, replace_database_services
from app.modules.cutting.service import QueryService
from tests.line_fixtures import source_client
from tests.line_fixtures import source_client
from tests.line_fixtures import as_line_services, runtime_line
from hashlib import sha256
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from fastapi.testclient import TestClient
import pytest
from app.api.auth import require_admin, require_user
from app.api.devices import router as devices_router
from app.modules.cutting.options_routes import router as options_router
from app.modules.reports.routes import router as reports_router
from tests.line_fixtures import cutting_settings, line_settings, configuration
from app.device_config import load_line_catalog
from app.database.definitions import DefinitionRepository
from app.modules.cutting.leadership_snapshots import LeadershipSnapshotRepository
from app.modules.reports.repository import MetadataRepository
from app.modules.cutting.confirmations import ConfirmationRepository
from app.database.users import UserRepository
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.modules.cutting.runtime import build_device_runtime
from app.modules.cutting.pipeline import ReportPipeline


from tests.multi_device_fixtures import DAY
from tests.multi_device_fixtures import STAMP
from tests.multi_device_fixtures import database as database
from tests.multi_device_fixtures import workshop_record


@pytest.mark.parametrize('default_device_id', ['Cutter01', 'Cutter02'])
@pytest.mark.parametrize('device_id', ['Cutter01', 'Cutter02'])
def test_device_api_validates_selection_and_scopes_history_and_exports(database, tmp_path, default_device_id, device_id):
    from app.modules.alarms import routes as alarms_api
    db, admin = database
    cfg = configuration(tmp_path)
    app = embedded_app(cfg)
    replace_database_services(app, catalog=load_line_catalog(cfg.production_lines_json).model_copy(update={"default_line_id": default_device_id}))
    for router in (devices_router, options_router, reports_router):
        app.include_router(router)
    app.dependency_overrides[require_user] = lambda: admin
    app.dependency_overrides[require_admin] = lambda: admin
    replace_database_services(app, lines=as_line_services({
        key: make_device_runtime(settings=line_settings(cutting_settings(), key),
                 metadata=MetadataRepository(db, device_id=key),
                 pipeline=make_pipeline_stub(query_service=SimpleNamespace(list_projects=lambda filters, key=key: [key])))
        for key in ('Cutter01', 'Cutter02')
    }))
    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'multi-device'
        return await call_next(request)
    with TestClient(app) as client:
        catalog = client.get('/api/v1/devices').json()['data']
        assert catalog['default_device_id'] == default_device_id
        assert [(item['id'], item['energy_connected']) for item in catalog['items']] == [('Cutter01', True), ('Cutter02', False)]
        assert 'password' not in str(catalog).lower()
        assert client.get(f'/api/v1/options/projects?report_date={DAY}&device_id=Cutter02').json()['data']['items'] == ['Cutter02']
        for query in ('', '&device_id=missing', '&device_id=', '&device_id=Cutter01&device_id=Cutter02'):
            assert client.get(f'/api/v1/options/projects?report_date={DAY}{query}').status_code == 422
        created = client.post(f'/api/v1/reports?device_id={device_id}', json={'report_type': 'equipment', 'report_date': DAY})
        assert created.status_code == 202
        report_id = created.json()['data']['report_id']
        assert client.get(created.json()['data']['status_url']).json()['data']['device_id'] == device_id
        other = 'Cutter02' if device_id == 'Cutter01' else 'Cutter01'
        assert client.get(f'/api/v1/reports/{report_id}/status?device_id={other}').status_code == 404
        assert client.get(f'/api/v1/reports?device_id={other}').json()['data']['total'] == 0
        assert client.get(f'/api/v1/reports?device_id={device_id}').json()['data']['total'] == 1
        metadata = database_services(app).lines[device_id].service.metadata
        path = cfg.reports_dir / f'{report_id}.html'
        path.parent.mkdir(parents=True)
        content = device_id.encode()
        path.write_bytes(content)
        metadata.save_report(report_id=report_id, filename=path.name, relative_path=path.name,
                             file_size=len(content), sha256=sha256(content).hexdigest(), task_count=1,
                             generated_at=STAMP, system_version='test')
        metadata.update_status(report_id, 'completed', '报告生成成功')
        serialized = client.get(created.json()['data']['status_url']).json()['data']
        alarm_url = alarms_api._device_url(request_for(app, params={'device_id': device_id}), '/api/v1/alarms/reports/a1/view')
        for url in (serialized['view_url'], serialized['download_url'], alarm_url):
            resolved_device = parse_qs(urlsplit(url).query)['device_id'][0]
            assert resolved_device == device_id, 'report links must resolve to their owner under either default'


def test_device_runtime_has_independent_caches_and_disables_only_cutter02_energy_worker(database, tmp_path):
    db, _ = database
    definitions = DefinitionRepository(db, 'Asia/Shanghai')
    definitions.initialize()
    snapshots = LeadershipSnapshotRepository(db)
    base = cutting_settings(project_root=tmp_path, data_source_mode='sqlserver', demo_mode=False,
                    energy_api_enabled=True, alarm_monitor_enabled=True)
    one, two = [build_device_runtime(line_settings(base, key), db, definitions, snapshots, SimpleNamespace(), client=source_client(base))
                for key in ('Cutter01', 'Cutter02')]
    assert one.alarm_repository.source_name == 'cutting-production:Cutter01'
    assert two.alarm_repository.source_name == 'cutting-production:Cutter02'
    assert one.query_service is not two.query_service
    assert one.report_analysis_service is not two.report_analysis_service
    for runtime in (one, two):
        # A page and an export for the same device must share in-flight analysis.
        assert runtime.report_analysis_service is runtime.pipeline.analysis_service
        assert runtime.current_report_refresh_worker.analysis_service is runtime.report_analysis_service
        assert runtime.leadership_refresh_worker.analysis_service is runtime.report_analysis_service
    assert one.workshop.database is two.workshop.database
    assert one.alarm_worker.enabled and two.alarm_worker.enabled
    assert one.energy_history_worker.enabled and not two.energy_history_worker.enabled
    assert two.current_report_refresh_worker.settings.report_machine_no == 'Cutter02'
    assert two.pipeline.settings.device_id == 'Cutter02'


def test_identical_task_numbers_isolate_confirm_reassign_revoke_counts_and_audits(database):
    db, admin = database
    one, two = [WorkshopReportRepository(db, scope_machine_no=key) for key in ('Cutter01', 'Cutter02')]
    one_confirmations, two_confirmations = [ConfirmationRepository(db, scope_machine_no=key) for key in ('Cutter01', 'Cutter02')]
    users = UserRepository(db)
    workers = [users.create_user(username=f'worker{i}', display_name=f'工人{i}', password='worker-password', role='worker', now=STAMP) for i in range(3)]
    reports = []
    for repo, confirmations, worker in zip((one, two), (one_confirmations, two_confirmations), workers):
        report = repo.sync_daily_report(report_date=DAY, source_mode='sqlserver', records=[workshop_record('same')], user=admin, now=STAMP)
        reports.append(report)
        confirmations.confirm_task(task_id='same', report_id=report['report_id'], user=worker, now=STAMP)
        assert repo.get_daily_report(DAY)['confirmed_count'] == 1
    with pytest.raises(ValueError, match='不属于当前设备'):
        one_confirmations.confirm_task(task_id='same', report_id=reports[1]['report_id'], user=workers[0], now=STAMP)
    two_confirmations.correct_confirmation(task_id='same', admin=admin, reason='管理员更正', new_worker_id=workers[2]['user_id'], now=STAMP)
    assert one_confirmations.get_confirmations(['same'])['same']['worker_id'] == workers[0]['user_id']
    one_confirmations.revoke_confirmation(task_id='same', user=workers[0], reason='本人撤销', now=STAMP)
    assert one.get_daily_report(DAY)['confirmed_count'] == 0
    assert two.get_daily_report(DAY)['confirmed_count'] == 1
    assert two.get_daily_report_records(DAY)[1][0].confirmed_by_id == workers[2]['user_id']
    assert [row['action'] for row in one_confirmations.list_confirmation_audits()].count('worker_revoke') == 1
    assert {row['action'] for row in two_confirmations.list_confirmation_audits()} == {'confirm', 'admin_reassign'}
    two_confirmations.correct_confirmation(task_id='same', admin=admin, reason='管理员撤销', now=STAMP)
    assert not two_confirmations.get_confirmations(['same'])


def test_global_repositories_cannot_implicitly_create_device_data(database):
    db, admin = database
    with pytest.raises(ValueError, match='设备上下文'):
        MetadataRepository(db).create_job(report_id='missing', report_date=DAY, project_code=None, ship_no=None, request_id='r', created_at=STAMP)
    with pytest.raises(ValueError, match='设备生产数据范围'):
        ConfirmationRepository(db).confirm_task(task_id='missing', user=admin, now=STAMP)


def test_all_device_api_boundaries_reject_missing_unknown_and_duplicate_context(database):
    from app.modules.alarms import routes as alarms
    from app.modules.cutting import analysis_routes as analysis
    from app.api import conditions, database as database_api, designer
    from app.modules.energy import routes as energy
    from app.modules.cutting import equipment_routes as equipment, leadership_routes as leadership, workshop_routes as workshop
    db, admin = database
    app = embedded_app()
    replace_database_services(app, catalog=load_line_catalog(cutting_settings().production_lines_json))
    for router in (devices_router, options_router, reports_router, alarms.router, analysis.router, conditions.router,
                   database_api.router, designer.router, energy.router, equipment.router, leadership.router, workshop.router):
        app.include_router(router)
    app.dependency_overrides[require_user] = lambda: admin
    app.dependency_overrides[require_admin] = lambda: admin
    replace_database_services(app, lines=as_line_services({key: make_device_runtime(settings=line_settings(cutting_settings(), key)) for key in ('Cutter01','Cutter02')}))
    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'boundary'
        return await call_next(request)
    cases = [('GET', '/api/v1/workshop/tasks'), ('GET', '/api/v1/leadership-report'),
             ('GET','/api/v1/equipment-report'), ('GET','/api/v1/energy-report/day'),
             ('GET','/api/v1/analysis/latest'), ('GET','/api/v1/conditions/workshop/schema'),
             ('GET','/api/v1/alarms/status'), ('GET','/api/v1/reports/r/status'),
             ('POST','/api/v1/database/preview'), ('POST','/api/v1/designer/query-tasks/q/preview')]
    with TestClient(app) as client:
        assert client.get('/api/v1/devices').status_code == 200
        for method,path in cases:
            for query in ('', '?device_id=missing', '?device_id=', '?device_id=Cutter01&device_id=Cutter02'):
                response = client.request(method,path+query)
                assert response.status_code == 422, (method,path,query,response.text)
                assert 'device_id' in response.text or '设备不存在' in response.text


def test_database_preview_and_pdf_download_use_only_the_requested_runtime(database, tmp_path):
    from app.api import database as database_api
    from app.modules.reports import routes as reports
    db, admin = database
    base = cutting_settings(project_root=tmp_path)
    app = embedded_app(base)
    replace_database_services(app, catalog=load_line_catalog(cutting_settings().production_lines_json))
    app.include_router(database_api.router)
    app.include_router(reports_router)
    app.include_router(reports.view_router)
    app.dependency_overrides[require_admin] = lambda: admin
    base.ensure_runtime_dirs()
    replace_database_services(app, lines=as_line_services({}))
    render_calls = []
    def render(path):
        render_calls.append(path)
        pdf = path.with_suffix('.pdf')
        pdf.write_bytes(b'%PDF-1.7 test')
        return pdf
    app.state.runtime.pdf_service = SimpleNamespace(render=render)
    for key in ('Cutter01','Cutter02'):
        metadata = MetadataRepository(db,device_id=key)
        metadata.create_job(report_id=key,report_date=DAY,project_code=None,ship_no=None,request_id=key,created_at=STAMP)
        path = base.reports_dir / f'{key}.html'
        content = key.encode()
        path.write_bytes(content)
        metadata.save_report(report_id=key,filename=path.name,relative_path=path.name,file_size=len(content),sha256=sha256(content).hexdigest(),task_count=1,generated_at=STAMP,system_version='test')
        metadata.update_status(key, 'completed', '报告生成成功')
        query_service = SimpleNamespace(
            fetch_summary_data=lambda _, key=key: SimpleNamespace(summary_records=[{'device': key}]))
        device = make_device_runtime(settings=line_settings(base, key), metadata=metadata,
            pipeline=make_pipeline_stub(query_service=query_service))
        database_services(app).lines[key] = runtime_line(device, key)
    @app.middleware('http')
    async def request_id(request,call_next):
        request.state.request_id='preview'
        return await call_next(request)
    with TestClient(app) as client:
        for key in ('Cutter01','Cutter02'):
            response = client.post(f'/api/v1/database/preview?device_id={key}',json={'dataset':'summary','report_date':DAY})
            assert response.status_code == 200
            assert key in response.text
            other = 'Cutter02' if key == 'Cutter01' else 'Cutter01'
            assert client.get(f'/api/v1/reports/{key}/download?format=pdf&device_id={other}').status_code == 404
            assert client.get(f'/reports/{key}/view?device_id={other}').status_code == 404
            assert client.get(f'/api/v1/reports/{key}/download?format=pdf&device_id={key}').content.startswith(b'%PDF-')
            assert client.get(f'/reports/{key}/view?device_id={key}').text == key
    assert [path.stem for path in render_calls] == ['Cutter01','Cutter02']


def test_analysis_cache_and_source_versions_are_distinct_for_identical_input(database, tmp_path):
    from app.modules.reports.analysis.workshop import build_context
    from app.modules.reports.analysis.service import ReportAnalysisService
    from tests.analysis_fakes import model_analysis
    db, _ = database
    calls=[]
    services=[]
    for key in ('Cutter01','Cutter02'):
        cfg=line_settings(cutting_settings(project_root=tmp_path,llm_enabled=True),key)
        service=ReportAnalysisService(cfg,MetadataRepository(db,device_id=key))
        def analyze(kind, context):
            calls.append(kind)
            return model_analysis(kind, context)
        service.llm.analyze_context=analyze
        services.append(service)
        assert not service._analyze(report_type='workshop',report_date=DAY,context=build_context(DAY, []),force=False,publish_latest=True).cached
    assert len(calls)==2
    for service in services:
        assert service._analyze(report_type='workshop',report_date=DAY,context=build_context(DAY, []),force=False,publish_latest=True).cached
    assert len(calls)==2
    with db.connect() as connection:
        assert {row['display_scope'] for row in connection.execute('SELECT display_scope FROM report_analyses')}=={'Cutter01','Cutter02'}


def test_pipeline_rejects_a_job_owned_by_another_device_before_query(database, tmp_path):
    db, _ = database
    cfg = line_settings(cutting_settings(project_root=tmp_path), 'Cutter01')
    pipeline = ReportPipeline(cfg, MetadataRepository(db, device_id='Cutter01'), query_service=QueryService(cfg, client=source_client(cfg)))
    with pytest.raises(ValueError, match='执行设备不一致'):
        pipeline.run({'device_id': 'Cutter02', 'report_id': 'wrong-device'})

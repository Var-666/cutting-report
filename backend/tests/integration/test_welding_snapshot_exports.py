from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.database.mysql import MySqlUnavailable
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.modules.welding.export import WeldingExport
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import WeldingService
from tests.verified_role_fixtures import build_domain_runtime
from tests.verified_role_fixtures import current_services
from app.worker import WorkerProcess
from tests.line_fixtures import welding_settings
from tests.welding_report_fixtures import stub_welding_model
from tests.welding_snapshot_fixtures import Source, query
from tests.welding_snapshot_fixtures import configured as configured


def test_export_reads_the_source_independently_of_a_ready_page_snapshot(tmp_path, state_database):
    settings = welding_settings(project_root=tmp_path)
    source = Source()
    snapshots = ReportSnapshotRepository(state_database)
    service = WeldingService(settings, source, snapshots=snapshots)
    exporter = WeldingExport(settings, service)
    selected = query()
    page = service.page('jobs', selected)
    snapshot = snapshots.get(service._snapshot_key(selected, 'page:jobs'))
    assert exporter.read_report('jobs', selected, 'csv')['data_version'] == page['data_version']

    source.count = 9
    exported = exporter.read_report('jobs', selected, 'csv')
    assert exported['summary']['job_count'] == 9
    assert exported['data_version'] != page['data_version']
    assert 'report_data' not in exported['meta']

    source.down = True
    assert service.page('jobs', selected)['data_version'] == page['data_version']
    with pytest.raises(MySqlUnavailable, match='源库暂不可用'):
        exporter.read_report('jobs', selected, 'csv')
    assert snapshots.get(snapshot.key).data_version == snapshot.data_version
    assert snapshots.get(snapshot.key).refreshed_at == snapshot.refreshed_at


def test_exports_bypass_snapshots_and_do_not_replace_current_page_version(configured):
    _, snapshots, _, source, service = configured
    service.refresh_summary('page:jobs', query().model_dump(mode='json'))
    first = service.page('jobs', query())
    stored = snapshots.get(service._snapshot_key(query(), 'page:jobs'))
    internal = service.fetch_summary('page:jobs', query())
    assert internal.meta['data_version'] == stored.data_version
    assert stored.data_version != first['data_version'], 'storage checksum is not the public business/AI version'
    assert first['meta']['report_data']['data_version'] == first['data_version']
    before = source.calls['summary']
    for kind in ('jobs', 'parts', 'daily', 'equipment'):
        report = service.read_for_export(kind, query(), row_limit=100)
        assert 'report_data' not in report['meta']
        if kind == 'jobs':
            assert report['data_version'] == first['data_version']
    assert source.calls['summary'] == before + 4
    source.count = 9
    assert service.read_for_export('jobs', query(), row_limit=100)['data_version'] != first['data_version']
    assert service.page('jobs', query())['data_version'] == first['data_version']
    assert snapshots.get(service._snapshot_key(query(), 'page:jobs')).data_version == stored.data_version


def test_default_snapshot_queues_analysis_separately_and_uses_visible_version(configured, monkeypatch):
    _, _, queue, source, service = configured
    service.settings = replace(service.settings, llm_enabled=True, llm_base_url='http://model.test/v1')
    service.analysis_metadata = MetadataRepository(queue.database, device_id='welding', analysis_scope='browser:welding')
    launched = []

    def model(context):
        launched.append(context['report_date'])
        return dict(overview='当日焊接分析', features='当前作业汇总', alerts='质量数据待核对', suggestions='请复核作业记录')

    stub_welding_model(monkeypatch, model)
    today = datetime.now(ZoneInfo(service.settings.weld_db_timezone)).date()
    selected = WeldingQuery(start=today, end=today)
    service.refresh_summary('page:jobs', selected.model_dump(mode='json'))
    assert launched == []
    owner = queue.acquire('worker:consumer', ttl=30)
    task = queue.claim_task(owner, analysis=True)
    assert task['kind'] == 'analysis_welding'
    service.refresh_analysis(date.fromisoformat(task['payload']['date']))
    assert launched == [f'{today} 至 {today}']
    visible_version = service.page('jobs', selected)['data_version']
    assert service.cached_analysis(visible_version, kind='jobs', query=selected)['data_version'] == visible_version
    assert source.calls['jobs'] == 1


def test_welding_export_download_is_isolated_by_line_and_cleans_up_after_delivery(configured, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api.auth import require_admin
    from app.modules.reports import routes
    from app.modules.reports.service import archived_report_path
    from tests.web_fixtures import embedded_app, replace_database_services

    cfg, _, _, source, _ = configured
    cfg = replace(cfg, llm_enabled=True, llm_base_url='http://model.test/v1', llm_model='fixture-model', llm_api_key='fixture-key')
    runtime = build_domain_runtime(cfg, role='worker')
    context = current_services(runtime)
    line = context.lines['welding']
    pipeline = line.welding_pipeline
    line.service.repository = source
    pipeline.settings.ensure_runtime_dirs()
    stub_welding_model(monkeypatch, lambda _: dict(
        overview='本次焊接分析结果', features='当前作业汇总', alerts='质量数据待核对', suggestions='请复核作业记录',
    ))
    clone = embedded_app(cfg)
    clone.state.runtime.pdf_service = runtime.pdf_service
    clone.state.runtime.retention_service = runtime.retention_service
    replace_database_services(clone, lines=context.lines)
    clone.include_router(routes.router)
    clone.include_router(routes.view_router)
    clone.dependency_overrides[require_admin] = lambda: {'user_id': 'weld-admin', 'role': 'admin'}

    @clone.middleware('http')
    async def request_context(request, call_next):
        request.state.request_id = 'welding-archive'
        return await call_next(request)

    with TestClient(clone) as client:
        url = '/api/v1/reports?device_id=welding'
        body = {'report_type': 'welding', 'period_start': '2026-10-01', 'period_end': '2026-10-02',
                'parameters': {'device_no': 0, 'project_no': 'P01'}}
        assert client.post(url, json={**body, 'report_type': 'workshop'}).status_code == 403
        assert client.post(url, json={**body, 'parameters': {'comprehensive_devices': 'other'}}).status_code == 422
        response = client.post(url, json=body)
        assert response.status_code == 202, response.text
        queued = response.json()['data']
        worker = WorkerProcess(runtime)
        worker.owner = runtime.coordination.acquire(worker.lease_name, ttl=30)
        try:
            with worker.scope(), worker.runtime.configuration_runtime.operation():
                job = pipeline.metadata.claim_next_job(datetime.now(ZoneInfo(cfg.timezone)).isoformat())
                worker._welding_pipeline('welding').run(job, cancellation_check=lambda: False)
            result = client.get(queued['status_url'])
            assert result.status_code == 200 and result.json()['data']['status'] == 'completed'
            archived = result.json()['data']
            assert archived['ai_status'] == 'success'
            assert archived['period_end'] == body['period_end']
            assert client.get(queued['status_url'].replace('device_id=welding', 'device_id=Cutter01')).status_code == 404
            assert client.get(url).json()['data']['total'] == 0
            stored = pipeline.metadata.get_job(queued['report_id'])
            path = archived_report_path(cfg.reports_dir, stored, verify_hash=True)
            html = client.get(archived['view_url']).text
            assert '本次焊接分析结果' in html and '等待时长' in html
            assert '项目：P01' in html and '设备：0' in html
            assert '<th>设备号</th>' in html
            pdf = client.get(archived['download_url'] + '&format=pdf')
            assert pdf.status_code == 200 and pdf.headers['content-type'] == 'application/pdf'
            assert pdf.content.startswith(b'%PDF-')
            assert pipeline.metadata.get_job(queued['report_id']) is None
            assert not any(path.with_suffix(ext).exists() for ext in ('.html', '.pdf', '.pdf.source'))
        finally:
            worker.stop()

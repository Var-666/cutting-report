from dataclasses import replace

from app.modules.reports.analysis.llm import analysis_system_prompt
from app.modules.welding.service import WeldingService
from tests.line_fixtures import runtime_line, welding_settings
from tests.web_fixtures import database_services
from tests.welding_report_fixtures import api as api
from tests.welding_report_fixtures import (
    query,
    report_data,
    save_welding_page,
    stub_welding_model,
    use_snapshot_storage,
)


def test_ai_input_version_and_unavailable_model(api):
    report = api.get('/api/v1/welding/statistics/daily?start=2026-10-01&end=2026-10-31').json()['data']
    body = {'query': query().model_dump(mode='json'), 'data_version': 'a' * 64}
    assert api.post('/api/v1/welding/analysis', json=body).status_code == 409
    body['data_version'] = report['data_version']
    assert api.post('/api/v1/welding/analysis', json=body).status_code == 503
    prompt = analysis_system_prompt('welding')
    assert '毫米' not in prompt and '长度单位米' in prompt and '派发' in prompt
    assert analysis_system_prompt('equipment') != prompt and '切割生产' in analysis_system_prompt('equipment')


def test_ai_uses_only_aggregate_context_and_reuses_verified_version(api, monkeypatch):
    use_snapshot_storage(api)
    instance = database_services(api.app).lines['welding'].service
    instance.settings = replace(instance.settings, llm_enabled=True, llm_base_url='http://model.test/v1')
    data = report_data()
    data.update(data_version='a' * 64, equipment=[])
    data['meta']['data_updated_at'] = {'weld_info_table': '2026-10-01 10:00:00'}
    data['meta']['pending_metrics'] = {'arc_rate': '燃弧率口径待确认'}
    save_welding_page(instance, query(), data, kind='daily')
    calls = []
    def analyze(context):
        calls.append(context)
        assert '<script>' not in str(context)
        assert 'weld_info_table' not in str(context) and '燃弧率口径待确认' in str(context)
        return dict(overview='概况', features='特点', alerts='数据问题', suggestions='核查')
    stub_welding_model(monkeypatch, analyze)
    body = {'query': query().model_dump(mode='json'), 'data_version': 'a' * 64}
    response = api.post('/api/v1/welding/analysis', json=body)
    assert response.status_code == 200
    current = response.json()['data']
    assert current['display']['profile_id'] == 'welding'
    assert current['display']['headline'] == current['overview']
    cached = api.post('/api/v1/welding/analysis', json=body).json()['data']
    assert cached['cached'] and cached['display'] == current['display']
    assert len(calls) == 1


def test_welding_latest_skips_cached_text_that_exposes_database_fields(api):
    from app.modules.reports.repository import MetadataRepository

    settings = welding_settings(weld_enabled=True)
    metadata = MetadataRepository(api.app.state.runtime.database, device_id='welding', analysis_scope='welding:test')
    service = WeldingService(settings, None, analyses=metadata)
    database_services(api.app).lines['welding'] = runtime_line(service, 'welding')
    selected = query()
    version = 'a' * 64
    metadata.save_analysis(cache_key='old-welding-result', report_type='welding_jobs',
        report_date=f'{selected.start} 至 {selected.end}', input_hash='old', data_version=version,
        status='success', mode='model', model_name=settings.llm_model, prompt_version='old',
        result={'status': 'success', 'mode': 'model', 'overview': '作业已经汇总', 'features': '工位分布已统计',
                'alerts': '状态待核对', 'suggestions': '检查robot_no和作业状态。', 'data_version': version},
        generated_at='2026-10-01T10:00:00+08:00', reuse_key=service._analysis_scope('jobs', selected))

    response = api.get('/api/v1/welding/analysis/latest', params={
        'report_type': 'jobs', 'data_version': version, 'start': selected.start.isoformat(), 'end': selected.end.isoformat(),
    })
    assert response.status_code == 200 and response.json()['data'] is None


def test_welding_force_analysis_replaces_matching_persisted_result(state_database, tmp_path, monkeypatch):
    from app.models.domain import to_primitive
    from app.modules.reports.repository import MetadataRepository

    settings = welding_settings(project_root=tmp_path, llm_enabled=True, llm_base_url='http://model.test/v1')
    metadata = MetadataRepository(state_database, device_id=settings.device_id, analysis_scope='welding:force')
    service = WeldingService(settings, None, analyses=metadata)
    published = iter(('第一次分析', '强制更新后的分析'))
    stub_welding_model(monkeypatch, lambda _: dict(
        overview=next(published), features='当前作业汇总', alerts='质量数据待核对', suggestions='请复核作业记录',
    ))
    report = {**report_data(), 'equipment': [], 'data_version': 'a' * 64}
    assert to_primitive(service.analyze_report('jobs', query(), report, report['data_version']))['overview'] == '第一次分析'
    assert to_primitive(service.analyze_report('jobs', query(), report, report['data_version'], force=True))['overview'] == '强制更新后的分析'
    other_process = WeldingService(settings, None, analyses=metadata)
    assert other_process.cached_analysis(report['data_version'], kind='jobs', query=query())['overview'] == '强制更新后的分析'

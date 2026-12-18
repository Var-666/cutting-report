"""Welding export policy with real PostgreSQL analysis storage."""
from datetime import date
import json

import httpx
import pytest
from fastapi import HTTPException

from app.modules.reports.repository import MetadataRepository
from app.modules.welding.export import WeldingExport
from app.modules.welding.models import WeldingQuery
from app.modules.welding.routes import source_errors
from app.modules.welding.service import WeldingService
from tests.line_fixtures import welding_settings


def report_snapshot(query, count, version):
    return dict(data_version=version, query=query.model_dump(mode='json'), total=count, items=[],
                summary=dict(job_count=count, weld_length_m=20, involved_part_count=1, working_hours=1),
                daily=[], equipment=[], meta=dict(calculated_at='2026-08-18T10:00:00', timezone='Asia/Shanghai',
                    data_updated_at={}, notices=[], quality={}, unlinked_part_count=0))


@pytest.mark.parametrize('kind', ['daily', 'jobs', 'parts', 'equipment'])
@pytest.mark.parametrize('format', ['html', 'pdf'])
def test_welding_export_keeps_history_for_viewing_and_uses_only_matching_analysis_in_file(
    state_database, tmp_path, monkeypatch, kind, format,
):
    settings = welding_settings(project_root=tmp_path, llm_enabled=True, llm_model='fixture',
                                llm_base_url='http://model.test.invalid', llm_api_key='test-key')
    metadata = MetadataRepository(state_database, device_id=settings.device_id, analysis_scope='welding-export-fixture')
    service = WeldingService(settings, None, analyses=metadata)
    query = WeldingQuery(start=date(2026, 8, 18), end=date(2026, 8, 18))
    requests = []
    unavailable = False

    def respond(request):
        requests.append(request.url.path)
        if unavailable:
            raise httpx.ReadTimeout('fixture model outage')
        payload = json.loads(request.content)
        model_input = json.loads(payload['messages'][1]['content'])
        count = next(fact for fact in model_input['facts'] if fact['label'] == 'job_count')
        content = dict(overview=f"焊接作业为{count['value']}次 [{count['id']}]",
                       features='生产范围已统计', alerts='请核对记录', suggestions='按已选周期复核')
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(content)}}]})

    client = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: client(**kwargs, transport=httpx.MockTransport(respond)))
    exporter = WeldingExport(settings, service, None)
    first_report = report_snapshot(query, 2, 'a' * 64)
    first = exporter.prepare_report(kind, query, format, first_report)[0].decode()
    assert '焊接作业为2次' in first and len(requests) == 1
    exporter.prepare_report(kind, query, format, first_report)
    assert len(requests) == 1
    changed_report = report_snapshot(query, 8, 'b' * 64)
    changed = exporter.prepare_report(kind, query, format, changed_report)[0].decode()
    assert '焊接作业为8次' in changed and '焊接作业为2次' not in changed and len(requests) == 2
    previous = service.cached_analysis(changed_report['data_version'], kind=kind, query=query)
    unavailable = True
    latest_report = report_snapshot(query, 9, 'c' * 64)
    failed = exporter.prepare_report(kind, query, format, latest_report)[0].decode()
    assert len(requests) == 3 and '焊接作业为8次' not in failed
    assert '历史分析与本次导出统计不匹配' in failed
    historical = service.cached_analysis(latest_report['data_version'], kind=kind, query=query, historical=True)
    assert historical['cache_note']
    assert (historical['data_version'], historical['generated_at'], historical['facts']) == (
        previous['data_version'], previous['generated_at'], previous['facts'])
    exporter.prepare_report(kind, query, 'csv', latest_report)
    assert len(requests) == 3


def test_welding_export_without_success_maps_failure_to_retryable_response(tmp_path):
    settings = welding_settings(project_root=tmp_path, llm_enabled=False)
    service = WeldingService(settings, None)
    query = WeldingQuery(start=date(2026, 8, 18), end=date(2026, 8, 18))
    with pytest.raises(HTTPException) as error, source_errors():
        WeldingExport(settings, service, None).prepare_report('jobs', query, 'html', report_snapshot(query, 0, 'a' * 64))
    assert error.value.status_code == 503 and error.value.headers['Retry-After'] == '60'

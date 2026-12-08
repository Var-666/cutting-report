"""Export analysis validates current input before using historical success."""
from dataclasses import replace
from datetime import date
import json
from unittest.mock import Mock

import httpx
import pytest

from app.core.report_deadline import ReportOperationTimeout
from app.core.request_cancellation import SqlRequestCancelled
from app.modules.reports.repository import MetadataRepository
from app.models.domain import EquipmentRecord, WorkshopRecord
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.pipeline import ReportPipeline, ReportPipelineCancelled, ReportAnalysisPendingError
from app.modules.reports.generation.common import report_analysis_payload
from app.modules.reports.analysis.execution import AnalysisUnavailableError, AnalysisDataVersionMismatch
from app.modules.reports.analysis.service import ReportAnalysisService
from tests.line_fixtures import cutting_settings


def model_response(request):
    payload = json.loads(request.content)
    body = json.loads(payload['messages'][1]['content'])
    content = {
        'headline': '本期生产记录已整理',
        'summary': '请结合实际周期和数据覆盖理解生产情况。',
        'key_metric_ids': [],
        'findings': [
            dict(candidate_id=candidate['id'], title=candidate['title'],
                 detail='{{F020}}。请核对原始任务记录。')
            for candidate in body['candidates'] if candidate.get('required')
        ],
        'actions': [],
    }
    return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(content)}}]})


@pytest.fixture
def model_transport(monkeypatch):
    respond = Mock(side_effect=model_response)
    client = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: client(**kwargs, transport=httpx.MockTransport(respond)))
    return respond


def analysis_settings(root):
    return cutting_settings(project_root=root, llm_enabled=True, llm_model='fixture',
                            llm_base_url='http://model.test.invalid', llm_api_key='test-key')


@pytest.fixture
def analysis_export(tmp_path, state_database, model_transport):
    settings = analysis_settings(tmp_path)
    metadata = MetadataRepository(state_database, device_id=settings.device_id, analysis_scope='cutting-export-fixture')
    pipeline = ReportPipeline(settings, metadata)
    return pipeline.analysis_service, pipeline, model_transport


def operation(service, kind, count):
    if kind == 'leadership':
        report = LeadershipReportService(service.settings).fetch(date(2026, 8, 1))
        total = replace(report.current_month_total, task_count=count)
        report = replace(report, current_month_total=total)
        return lambda: service.analyze_leadership(report), lambda: service.cached_analysis(kind, report)
    if kind == 'workshop':
        records = [WorkshopRecord(str(i), 'P1', None, None, None, None, None, None) for i in range(count)]
        return lambda: service.analyze_workshop('2026-08-18', records), lambda: service.cached_analysis(kind, '2026-08-18')
    records = [EquipmentRecord(str(i), 'Cutter01', 'P1', None, None, None, None, None, None) for i in range(count)]
    return lambda: service.analyze_equipment('2026-08-18', records), lambda: service.cached_analysis(kind, '2026-08-18')


def export(pipeline, operation):
    analyze, cached = operation
    return pipeline._analyze_or_wait(analyze, report_id='export-test', report_type='workshop', cached=cached)


@pytest.mark.parametrize('kind', ['leadership', 'workshop', 'equipment'])
def test_export_reuses_exact_input_regenerates_changes_and_falls_back_only_after_failure(analysis_export, kind):
    service, pipeline, model = analysis_export
    first = export(pipeline, operation(service, kind, 2))
    assert not first.cached and model.call_count == 1
    assert report_analysis_payload(first)['data_version'] == first.data_version
    same = export(pipeline, operation(service, kind, 2))
    assert same.cached and not same.cache_note and model.call_count == 1
    changed = export(pipeline, operation(service, kind, 8))
    assert not changed.cached and model.call_count == 2
    assert changed.data_version != first.data_version
    assert not changed.cache_note
    model.side_effect = httpx.ReadTimeout('fixture model outage')
    failed = export(pipeline, operation(service, kind, 9))
    assert model.call_count == 3
    assert failed.cached and failed.cache_note
    assert (failed.generated_at, failed.data_version, failed.facts, failed.brief) == (
        changed.generated_at, changed.data_version, changed.facts, changed.brief)
    assert report_analysis_payload(failed)['status'] == 'unavailable'
    assert '历史分析' in report_analysis_payload(failed)['overview']
    model.side_effect = model_response
    recovered = export(pipeline, operation(service, kind, 9))
    assert model.call_count == 4 and not recovered.cached and not recovered.cache_note
    assert recovered.data_version != changed.data_version
    assert report_analysis_payload(recovered)['data_version'] == recovered.data_version


def test_cutting_cache_does_not_relabel_a_stale_payload_as_a_current_result(analysis_export):
    service, pipeline, model = analysis_export
    current = export(pipeline, operation(service, 'workshop', 8))
    with service.metadata.connect() as connection:
        connection.execute("""
            UPDATE report_analyses
            SET result_json = jsonb_set(result_json::jsonb, '{data_version}', to_jsonb(%s::text))::text
            WHERE data_version = %s
            """, ('stale-without-cache-note', current.data_version))
    updated = export(pipeline, operation(service, 'workshop', 8))
    assert model.call_count == 2
    assert not updated.cached and updated.data_version == current.data_version


def test_workshop_scoped_analysis_never_replaces_default_version_or_reuses_other_ranges(state_database, tmp_path, model_transport):
    cfg = analysis_settings(tmp_path)
    date_label = '2026-08-18'
    make = lambda device, scope: ReportAnalysisService(replace(cfg, device_id=device),
        MetadataRepository(state_database, device_id=device, analysis_scope=scope))
    service = make(cfg.device_id, 'workshop-source-A')
    other_line = make('Cutter02', 'workshop-source-B')
    t8 = WorkshopRecord('T-8', 'P1', None, None, None, None, None, None, confirmed_by='工人甲')
    t9 = replace(t8, task_id='T-9')
    default = service.analyze_workshop(date_label, [t8, t9], publish_latest=True)
    filters = {'project_code': 'P1', 'task_id': 'T-8', 'confirmation_status': 'confirmed'}
    selected = service.analyze_workshop(date_label, [t8], cache_filters=filters)
    exact = service.analyze_workshop(date_label, [t8], cache_filters=filters)
    assert exact.cached and exact.data_version == selected.data_version != default.data_version
    assert service.metadata.get_analysis_source_version(report_type='workshop', report_date=date_label)['data_version'] == default.data_version
    for differing in ({**filters, 'task_id': 'T-9'}, {**filters, 'confirmation_status': 'unconfirmed'}):
        assert service.cached_analysis('workshop', date_label, cache_filters=differing) is None
    assert other_line.cached_analysis('workshop', date_label, cache_filters=filters) is None
    changed = replace(t8, cut_length=8)
    model_transport.side_effect = httpx.ReadTimeout('fixture outage')
    history = service.analyze_workshop(date_label, [changed], cache_filters=filters)
    assert history.cache_note and history.data_version == selected.data_version
    assert history.generated_at == selected.generated_at and history.facts == selected.facts
    model_transport.side_effect = model_response
    latest = service.analyze_workshop(date_label, [changed], cache_filters=filters)
    assert not latest.cached and latest.data_version != selected.data_version


@pytest.mark.parametrize('error', [AnalysisUnavailableError, ReportOperationTimeout, OSError])
@pytest.mark.parametrize('has_history', [False, True])
def test_preparation_failure_uses_history_only_after_attempt_or_waits(analysis_export, error, has_history):
    service, pipeline, _ = analysis_export
    previous = export(pipeline, operation(service, 'workshop', 2)) if has_history else None
    events = []
    def analyze():
        events.append('analyze')
        raise error('fixture preparation failure')
    def cached():
        events.append('history')
        return previous
    if has_history:
        assert export(pipeline, (analyze, cached)) is previous
    else:
        with pytest.raises(ReportAnalysisPendingError):
            export(pipeline, (analyze, cached))
    assert events == ['analyze', 'history']


@pytest.mark.parametrize('error', [SqlRequestCancelled, ReportPipelineCancelled, AnalysisDataVersionMismatch])
def test_cancellation_never_returns_history(analysis_export, error):
    _, pipeline, _ = analysis_export
    analyze = Mock(side_effect=error('cancelled'))
    cached = Mock()
    with pytest.raises(error):
        export(pipeline, (analyze, cached))
    cached.assert_not_called()

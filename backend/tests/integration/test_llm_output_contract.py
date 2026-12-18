import json
import pytest
from app.modules.reports.analysis.llm import AnalysisOutputValidationError
from app.modules.reports.analysis.prompts import analysis_system_prompt
from app.modules.reports.analysis.workshop import build_context


from tests.llm_output_fixtures import _model_response
from tests.llm_output_fixtures import _service
from tests.llm_output_fixtures import draft
from tests.llm_output_fixtures import duration_context as duration_context


def test_cutting_empty_brief_and_empty_actions_are_valid(state_database, tmp_path, monkeypatch):
    requests = _model_response(monkeypatch, json.dumps(draft()))
    result = _service(state_database, tmp_path).analyze_context('workshop', build_context('2026-08-18', []))
    assert result.brief['headline'] == '当前周期无任务记录'
    assert result.brief['findings'] == result.brief['actions'] == []
    assert result.overview == result.brief['summary']
    assert len(requests) == 1
    submitted = json.loads(requests[0]['messages'][1]['content'])
    assert {'scope', 'facts', 'candidates', 'tables', 'data_quality'} <= submitted.keys()
    assert '_references' not in submitted


@pytest.mark.parametrize(('raw', 'fragment'), [
    ('not json', 'JSON'),
    (json.dumps({'overview': '旧结构'}), '校验失败'),
    (json.dumps(draft() | {'headline': ' '}), '为空'),
    (json.dumps(draft() | {'key_metric_ids': ['F999']}), '指标引用'),
    (json.dumps(draft() | {'findings': [{'candidate_id': 'C_fake', 'title': '发现', 'detail': '解释', 'evidence_ids': ['F001']}]}), '候选引用'),
    (json.dumps(draft() | {'actions': [{'candidate_id': 'C_fake', 'title': '核对', 'detail': '核对记录'}]}), '关联真实发现'),
    (json.dumps(draft() | {'findings': '发现'}), '校验失败'),
])
def test_cutting_persistently_invalid_output_is_rejected_after_one_correction(state_database, tmp_path, monkeypatch, raw, fragment):
    requests = _model_response(monkeypatch, raw)
    with pytest.raises(AnalysisOutputValidationError, match=fragment):
        _service(state_database, tmp_path).analyze_context('workshop', build_context('2026-08-18', []))
    assert len(requests) == 2


def test_finding_evidence_and_business_links_are_bound_by_server():
    from app.models.domain import WorkshopRecord
    from app.modules.reports.analysis.brief_validation import validate_brief
    record = WorkshopRecord('real-task', 'P1', None, None, 'program', None, None, None)
    context = build_context('2026-08-18', [record])
    output = dict(headline='确认归属待补齐', summary='已有切割记录，人员归属尚未登记。', key_metric_ids=['F004'],
        findings=[dict(candidate_id='C_confirmation', title='待登记确认', detail='请核对完成记录及工时归属。', evidence_ids=['F004', 'F005'])],
        actions=[dict(candidate_id='C_confirmation', title='核对完成人', detail='核对关联任务的实际完成人后登记确认。')])
    result = validate_brief(output, context)
    assert result['findings'][0]['references'][0]['id'] == 'real-task'
    output['findings'][0]['evidence_ids'] = ['F001']
    with pytest.raises(ValueError, match='事实引用') as caught:
        validate_brief(output, context)
    for identifier in ('C_confirmation', 'F001', 'F004', 'F005'):
        assert identifier in str(caught.value)
    output['findings'][0]['evidence_ids'] = ['F999']
    with pytest.raises(ValueError, match='事实引用'):
        validate_brief(output, context)
    output['findings'][0]['task_id'] = 'invented'
    with pytest.raises(ValueError):
        validate_brief(output, context)


def test_fact_placeholders_and_omitted_evidence_are_bound_without_model_arithmetic(duration_context):
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = duration_context
    finding = dict(candidate_id='C_production', title='生产记录', detail='切割长度{{F002}}，切割时长{{F003}}。')
    output = draft() | {'headline': '本期任务数{{F001}} [F001]', 'summary': '切割时长为{{F003}}（F004）。',
                        'findings': [finding], 'actions': [dict(candidate_id='C_production', title='核对记录', detail='核对切割长度{{F002}}对应的任务记录。')]}
    result = validate_brief(output, context)
    assert result['headline'] == '本期任务数1 项'
    assert result['summary'] == '切割时长为01:00:00。'
    assert result['findings'][0]['detail'] == '切割长度10.0 米，切割时长01:00:00。'
    assert result['actions'][0]['detail'] == '核对切割长度10.0 米对应的任务记录。'
    assert result['findings'][0]['evidence_ids'] == ['F001', 'F002', 'F003']
    assert '{{' not in result['summary'] and 'F004' not in result['summary']
    assert output['findings'][0] == finding, 'binding must not rewrite the raw model output'


@pytest.mark.parametrize('summary', ['引用{{F999}}。', '引用{{F001.value}}。', '引用{{不存在}}。'])
def test_unknown_or_malformed_fact_placeholders_are_rejected(summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    with pytest.raises(ValueError, match='事实|占位符'):
        validate_brief(draft() | {'summary': summary}, build_context('2026-08-18', []))


@pytest.mark.parametrize(('summary', 'error'), [
    ('产出结论有待复核。', '2～3句'),
    ('先对照班次。再核对日志。然后重算。最后确认。', '2～3句'),
    ('切割长度为 100 米。应核对现场记录。', '省略表格'),
    ('待核查记录{{F001}}。应核对现场记录。', '省略表格'),
])
def test_production_brief_rejects_wrong_sentence_count_and_repeated_report_values(summary, error):
    from app.modules.reports.analysis.brief_validation import validate_brief

    context = build_context('2026-08-18', [])
    context['scope']['analysis_focus'] = 'production_comprehensive'
    with pytest.raises(ValueError, match=error):
        validate_brief(draft() | {'summary': summary}, context)


def test_welding_keeps_four_fields_and_original_model_input(state_database, tmp_path, monkeypatch):
    content = {key: '焊接分析' for key in ('overview', 'features', 'alerts', 'suggestions')}
    requests = _model_response(monkeypatch, json.dumps(content))
    result = _service(state_database, tmp_path).analyze_context('welding', {'facts': [], 'tables': [], 'raw_records': ['excluded']})
    assert result.brief is None
    assert result.overview == '焊接分析'
    assert 'raw_records' not in json.loads(requests[0]['messages'][1]['content'])
    _model_response(monkeypatch, json.dumps({'overview': ''}))
    with pytest.raises(AnalysisOutputValidationError, match='四段内容'):
        _service(state_database, tmp_path).analyze_context('welding', {'facts': []})


def test_welding_wording_does_not_trigger_model_correction(state_database, tmp_path, monkeypatch):
    content = {key: '焊接分析' for key in ('overview', 'features', 'alerts', 'suggestions')}
    content['suggestions'] = '核查 weld_info_table 中的 state 字段。'
    requests = _model_response(monkeypatch, json.dumps(content))
    result = _service(state_database, tmp_path).analyze_context('welding', {'facts': [], 'tables': []})
    assert result.suggestions == content['suggestions']
    assert len(requests) == 1


def test_cutting_prompts_choose_dynamic_findings_and_respect_business_boundaries():
    for kind in ('leadership', 'workshop', 'equipment'):
        prompt = analysis_system_prompt(kind)
        assert all(field in prompt for field in ('headline', 'summary', 'candidate_id', 'evidence_ids', 'key_metric_ids'))
        assert '四个非空' not in prompt
        assert '待核实原因不能写成事实' in prompt
    assert '等长周期' in analysis_system_prompt('leadership')
    assert '不表示切割未完成' in analysis_system_prompt('workshop')
    assert '不等于模拟数据' in analysis_system_prompt('equipment')


def test_brief_rejects_cross_period_and_cross_line_links():
    from app.models.domain import WorkshopRecord
    from app.modules.reports.analysis.brief_validation import validate_brief
    row = WorkshopRecord('real-task', 'P1', None, None, None, None, None, None)
    context = build_context('2026-08-18', [row])
    output = dict(headline='人员归属待补齐', summary='需核对已有切割记录。', key_metric_ids=[],
        findings=[dict(candidate_id='C_confirmation', title='待确认', detail='核对任务确认记录。', evidence_ids=['F004'])], actions=[])
    reference = context['_references']['C_confirmation'][0]
    reference['device_id'] = 'another-line'
    with pytest.raises(ValueError, match='产线或周期'):
        validate_brief(output, context)
    reference['device_id'] = ''
    reference['production_date'] = '2026-08-19'
    with pytest.raises(ValueError, match='产线或周期'):
        validate_brief(output, context)


@pytest.mark.parametrize("available", [(), ("F006",), ("F020",), ("F006", "F020")])
def test_profile_prompt_only_offers_facts_present_in_the_report(available):
    prompt = analysis_system_prompt("profile_cutting", fact_ids=available)
    for key in ("F006", "F020"):
        assert (key in prompt) == (key in available)

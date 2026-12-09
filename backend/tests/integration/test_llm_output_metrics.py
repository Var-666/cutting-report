from dataclasses import replace
import pytest
from app.modules.reports.analysis.workshop import build_context


from tests.llm_output_fixtures import draft
from tests.llm_output_fixtures import duration_context as duration_context


@pytest.mark.parametrize('summary', ['任务耗时约60分钟。', '任务耗时1小时。', '任务耗时3600秒。', '任务耗时01:00:00。',
                                      '任务耗时1:00:00。', '建议分2步核查。', '重点核对这2类记录。',
                                      '请检查以下 2 点信息。', '开始记录为2026-11-10T10:30:00。'])
def test_brief_accepts_equivalent_duration_and_prose_numbering(duration_context, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    assert validate_brief(draft() | {'summary': summary}, duration_context)['summary'] == summary


@pytest.mark.parametrize('summary', ['本期有2项任务。', '任务耗时59分钟。', '任务耗时约90分钟。', '任务耗时10.5小时。'])
def test_brief_rejects_wrong_counts_durations_and_clock_times(duration_context, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    with pytest.raises(ValueError, match='数量|时长'):
        validate_brief(draft() | {'summary': summary}, duration_context)


@pytest.mark.parametrize('summary', ['任务耗时00:00:01。', '任务耗时01:01:00。', '任务耗时00:60:00。',
                                      '任务耗时01:00:60。', '任务耗时-60分钟。', '任务耗时约-60分钟。',
                                      '任务耗时-约60分钟。', '任务耗时负60分钟。', '任务耗时− 01:00:00。',
                                      '任务耗时－1小时。'])
def test_brief_checks_entire_clock_duration_and_rejects_negative_time(duration_context, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    with pytest.raises(ValueError, match='时长'):
        validate_brief(draft() | {'summary': summary}, duration_context)


def test_clock_duration_can_exceed_twenty_four_hours(duration_context):
    from app.modules.reports.analysis.brief_validation import validate_brief
    duration_context['facts'] = []
    duration_context['tables'][0]['rows'][0]['work_time'] = 360123
    assert validate_brief(draft() | {'summary': '累计切割时长100:02:03。'}, duration_context)


def test_internal_fact_ids_do_not_authorize_business_numbers():
    from app.modules.reports.analysis.brief_validation import _numbers
    assert _numbers('F002 F012 Cutter02') == set()
    assert _numbers('待确认2项，覆盖率40.0%') == {2, 40}


@pytest.mark.parametrize('summary', ['建议分2个阶段核查。', '建议分为 2 个阶段进行核对。',
                                      '可按2阶段开展排查。'])
def test_brief_accepts_small_procedural_stage_counts(summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = build_context('2026-11-09', [])
    assert validate_brief(draft() | {'summary': summary}, context)['summary'] == summary


@pytest.mark.parametrize('summary', ['存在2处待核实记录。', '涉及4类问题。', '生产分为2个阶段。',
                                      '建议分999999个阶段核查。', '发现2类异常任务。', '本期存在2点异常。',
                                      '已完成2步加工。', '已核对2类异常任务。'])
def test_procedural_exemptions_do_not_authorize_business_counts(summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    with pytest.raises(ValueError, match='数量'):
        validate_brief(draft() | {'summary': summary}, build_context('2026-11-09', []))


def test_brief_accepts_minutes_and_decimal_hours_from_authoritative_seconds(duration_context):
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = duration_context
    context['tables'][0]['rows'][0]['work_time'] = 3540
    assert validate_brief(draft() | {'summary': '该任务耗时59分钟。'}, context)
    context['tables'][0]['rows'][0]['work_time'] = 5400
    assert validate_brief(draft() | {'summary': '该任务耗时1.5小时。'}, context)


@pytest.mark.parametrize(('seconds', 'summary'), [
    ([3600, 3560], '切割时长分别约60分钟和59分钟。'),
    ([3600, 3560, 3500], '切割时长分别约60分钟、59分钟及58分钟。'),
    ([7160], '该任务耗时1小时59分钟20秒。'),
    ([7160], '该任务耗时1 小时 59 分 20 秒。'),
    ([7160], '该任务耗时约1小时59分钟。'),
    ([7160], '该任务耗时1小时59分钟。'),
    ([7160], '该任务耗时119分钟20秒。'),
    ([5400], '该任务耗时1小时30分钟。'),
    ([3600, 3560], '任务耗时约60分钟。另一任务耗时59分钟。'),
    ([3600, 3560], '任务耗时约60分钟，另一个任务耗时59分钟。'),
    ([3655], '该任务耗时1小时。'),
    ([3655], '该任务耗时61分钟。'),
    ([3655], '该任务耗时1.02小时。'),
    ([3630], '该任务耗时61分钟。'),
])
def test_brief_accepts_compound_durations_and_rounded_units(duration_context, seconds, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    duration_context['facts'] = []
    duration_context['tables'] = [dict(name='时长汇总', rows=[dict(work_time=value) for value in seconds])]
    assert validate_brief(draft() | {'summary': summary}, duration_context)['summary'] == summary


@pytest.mark.parametrize('summary', [
    '任务耗时约1小时58分钟。',
    '任务耗时约1小时59分钟50秒。',
    '任务耗时约60分钟和58分钟。',
    '任务耗时约60分钟，另有2项待确认。',
])
def test_brief_keeps_duration_precision_and_business_counts(duration_context, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    duration_context['facts'] = []
    duration_context['tables'] = [dict(name='时长汇总', rows=[dict(work_time=value) for value in [3600, 3560, 7160]])]
    with pytest.raises(ValueError, match='时长|数量'):
        validate_brief(draft() | {'summary': summary}, duration_context)


@pytest.mark.parametrize('summary', ['该任务耗时60分钟。', '该任务耗时1.01小时。', '该任务耗时01:00:00。'])
def test_brief_rejects_duration_outside_display_precision(summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = build_context('2026-11-10', [])
    context['facts'] = []
    context['tables'] = [dict(name='时长汇总', rows=[dict(work_time=3655)])]
    with pytest.raises(ValueError, match='时长'):
        validate_brief(draft() | {'summary': summary}, context)


@pytest.mark.parametrize('summary', ['切割长度9,714米。', '切割长度9,714.2米。', '任务数上升12%。',
                                      '任务数上升12.3%。', '任务数变化约12%。', '气耗12.3Nm³。', '电耗12kWh。'])
def test_brief_accepts_metric_rounding_at_display_precision(duration_context, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    duration_context['facts'].extend([
        dict(id='F098', label='长度', value='9,714.2 米', source='任务长度合计'),
        dict(id='F099', label='任务变化', value='上升 12.34%', source='上一可比周期'),
        dict(id='F096', label='气耗', value='12.34 Nm³', source='有记录任务'),
        dict(id='F097', label='电耗', value='12.34 kWh', source='有记录任务'),
    ])
    assert validate_brief(draft() | {'summary': summary}, duration_context)['summary'] == summary


@pytest.mark.parametrize('summary', ['切割长度9,715米。', '切割长度9,714.3米。', '任务数下降12%。',
                                      '任务数上升13%。', '覆盖率13%。', '切割长度12米。', '切割长度2项。'])
def test_brief_rejects_wrong_rounding_direction_units_and_counts(duration_context, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    duration_context['facts'].extend([
        dict(id='F098', label='长度', value='9,714.2 米', source='任务长度合计'),
        dict(id='F099', label='任务变化', value='上升 12.34%', source='上一可比周期'),
    ])
    with pytest.raises(ValueError, match='数量|变化方向'):
        validate_brief(draft() | {'summary': summary}, duration_context)


def test_pending_share_uses_all_tasks_and_supports_rounded_percentage():
    from app.modules.reports.analysis.brief_validation import validate_brief
    from app.modules.reports.analysis.common import normalize_analysis_context
    from app.models.domain import WorkshopRecord
    records = [WorkshopRecord(str(index), 'P', None, None, None, None, None, None,
                              confirmed_by='工人' if index else None) for index in range(3)]
    context = normalize_analysis_context(build_context('2026-11-10', records))[0]
    pending = next(fact for fact in context['facts'] if fact['id'] == 'F005')
    assert '待确认 1 项，占全部任务 33.3%' in pending['value']
    for summary in ['待确认任务占比33.3%。', '待确认任务约占33%。']:
        assert validate_brief(draft() | {'summary': summary}, context)
    with pytest.raises(ValueError, match='数量'):
        validate_brief(draft() | {'summary': '待确认任务占比34%。'}, context)
    empty = build_context('2026-11-10', [])
    assert '占全部任务' not in next(fact for fact in empty['facts'] if fact['id'] == 'F005')['value']
    with pytest.raises(ValueError, match='数量'):
        validate_brief(draft() | {'summary': '待确认任务占比33%。'}, empty)


@pytest.mark.parametrize('summary', ['任务数上升约5%。', '任务数增长 5 %。', '任务数增加5％。',
                                      '任务数增长了大约5%。', '任务数上升-5%。'])
def test_change_direction_cannot_be_bypassed_by_natural_percent_format(summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = build_context('2026-11-09', [])
    context['facts'].append(dict(id='F099', label='任务变化', value='下降 5.0%', source='上一可比周期'))
    with pytest.raises(ValueError, match='变化方向'):
        validate_brief(draft() | {'summary': summary}, context)


@pytest.mark.parametrize('summary', ['任务数下降约5%。', '任务数减少 5 %。', '任务数降低5％。', '任务数减少了大约5%。'])
def test_equivalent_percent_formats_keep_the_same_direction(summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = build_context('2026-11-09', [])
    context['facts'].append(dict(id='F099', label='任务变化', value='下降 5.0%', source='上一可比周期'))
    assert validate_brief(draft() | {'summary': summary}, context)['summary'] == summary


def test_reference_error_details_are_bounded_and_escape_untrusted_identifiers():
    from app.models.domain import WorkshopRecord
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = build_context('2026-08-18', [WorkshopRecord('task', 'P', None, None, None, None, None, None)])
    output = draft() | {'findings': [dict(candidate_id='C_confirmation', title='确认信息待核对', detail='核对确认记录。',
        evidence_ids=['F999\n' + 'X' * 1000] * 100)]}
    with pytest.raises(ValueError, match='事实引用') as caught:
        validate_brief(output, context)
    assert len(str(caught.value)) < 600
    assert '\n' not in str(caught.value)
    assert 'F999\\n' in str(caught.value)


@pytest.mark.parametrize('field', ['cut_length_m', 'groove_length_m', 'cut_length', 'groove_length'])
@pytest.mark.parametrize('summary', ['明细长度为1,712.1米。', '明细长度约1,712米。'])
def test_brief_accepts_lengths_from_typed_model_input_rows(field, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = build_context('2026-11-13', [])
    context['tables'] = [dict(name='每日明细', rows=[{field: 1712.1, 'task_count': 27}])]
    assert validate_brief(draft() | {'summary': summary}, context)['summary'] == summary
    for invalid in ['明细长度为1,712.2米。', '明细长度为27米。', '明细电耗为1,712.1kWh。']:
        with pytest.raises(ValueError, match='数量或单位'):
            validate_brief(draft() | {'summary': invalid}, context)


def test_equipment_production_can_reference_provided_trends_and_project_facts():
    from datetime import date
    from decimal import Decimal
    from app.models.domain import EquipmentRecord
    from app.modules.reports.analysis.equipment import build_context as equipment_context
    from app.modules.reports.analysis.brief_validation import validate_brief
    from app.modules.reports.analysis.common import normalize_analysis_context
    row = EquipmentRecord('task', 'machine', 'project', None, None, Decimal('1712.1'), Decimal('31807'),
        None, None, production_date=date(2026, 11, 13))
    context = normalize_analysis_context(equipment_context('2026-11-13', [row]))[0]
    finding = dict(candidate_id='C_production', title='任务及工程分布', detail='结合任务变化核对工程记录。',
                   evidence_ids=['F001', 'F002', 'F005', 'F010'])
    output = draft() | {'findings': [finding]}
    result = validate_brief(output, context)
    assert result['findings'][0]['evidence_ids'] == finding['evidence_ids']
    assert result['findings'][0]['references'][0]['kind'] == 'date'
    assert result['findings'][0]['references'][0]['id'] == '2026-11-13'
    for invalid in ['F003', 'F999']:
        with pytest.raises(ValueError, match='事实引用'):
            validate_brief(output | {'findings': [finding | {'evidence_ids': ['F001', invalid]}]}, context)


def test_leadership_comparison_can_reference_previous_period_and_year():
    from datetime import date
    from decimal import Decimal
    from app.models.domain import LeadershipPeriodRecord, LeadershipReportResult
    from app.modules.reports.analysis.leadership import build_context as leadership_context
    from app.modules.reports.analysis.brief_validation import validate_brief
    current = LeadershipPeriodRecord(date(2026, 11, 1), 269, Decimal('17481.1'), Decimal('1572.8'), 399069)
    previous = replace(current, period_start=date(2026, 10, 1), task_count=1051)
    year_ago = replace(current, period_start=date(2025, 11, 1), task_count=300)
    report = LeadershipReportResult(current.period_start, 'demo', [], [current, previous], current, current,
                                    year_ago_total=year_ago)
    context = leadership_context(report, report.monthly_records)
    finding = dict(candidate_id='C_comparison', title='可比周期生产规模', detail='结合上一周期和去年同期记录核对变化。',
                   evidence_ids=['F001', 'F002', 'F004', 'F005'])
    result = validate_brief(draft() | {'findings': [finding]}, context)
    assert result['findings'][0]['evidence_ids'] == finding['evidence_ids']


def test_schema_error_reports_fields_without_logging_model_content():
    from app.modules.reports.analysis.brief_validation import validate_brief
    output = draft() | {'findings': 'sensitive-model-content-must-not-be-logged', 'unexpected': 'X' * 10000}
    with pytest.raises(ValueError, match='结构校验失败') as caught:
        validate_brief(output, build_context('2026-11-09', []))
    message = str(caught.value)
    assert 'findings' in message and 'unexpected' in message
    assert 'sensitive-model-content' not in message and 'X' * 100 not in message
    assert len(message) < 1000


@pytest.mark.parametrize(('seconds', 'summary', 'valid'), [
    (3655, '切割时长约1小时。', True),
    (1800, '切割时长约1小时。', False),
    (4000, '切割时长1小时。', False),
    (3600, '切割时长约0小时。', False),
    (0, '切割时长0秒。', True),
    (100, '切割时长102秒。', False),
    (500, '切割时长约0.14小时。', True),
    (490, '切割时长约0.14小时。', False),
    (6000, '切割时长约1.7小时。', True),
    (5999, '切割时长约1.7小时。', False),
])
def test_rounded_duration_must_also_stay_within_two_percent(seconds, summary, valid):
    from app.modules.reports.analysis.brief_validation import validate_brief
    context = build_context('2026-11-09', [])
    context['facts'] = []
    context['tables'] = [dict(name='时长汇总', rows=[dict(work_time=seconds)])]
    if valid:
        assert validate_brief(draft() | {'summary': summary}, context)
    else:
        with pytest.raises(ValueError, match='时长'):
            validate_brief(draft() | {'summary': summary}, context)

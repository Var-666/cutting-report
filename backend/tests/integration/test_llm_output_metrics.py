from dataclasses import replace
import pytest
from app.modules.reports.analysis.workshop import build_context


from tests.llm_output_fixtures import draft
from tests.llm_output_fixtures import duration_context as duration_context


@pytest.mark.parametrize('summary', [
    '切割时长约 1.5 小时，焊接等待 8.80 设备小时。',
    '综合任务较上期增长 12%，建议分 4 步核对。',
    '请对照 2026-12-10 的现场记录，检查这 4 项问题。',
])
def test_free_form_metrics_do_not_block_a_renderable_brief(duration_context, summary):
    from app.modules.reports.analysis.brief_validation import validate_brief
    assert validate_brief(draft() | {'summary': summary}, duration_context)['summary'] == summary


def test_pending_share_input_uses_all_tasks_and_omits_ratio_when_empty():
    from app.models.domain import WorkshopRecord
    records = [WorkshopRecord(str(index), 'P', None, None, None, None, None, None,
                              confirmed_by='工人' if index else None) for index in range(3)]
    context = build_context('2026-11-10', records)
    pending = next(fact for fact in context['facts'] if fact['id'] == 'F005')
    assert '待确认 1 项，占全部任务 33.3%' in pending['value']
    empty = build_context('2026-11-10', [])
    assert '占全部任务' not in next(fact for fact in empty['facts'] if fact['id'] == 'F005')['value']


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
                                    year_ago_total=year_ago, comparison_total=previous,
                                    comparison_start=previous.period_start, comparison_end=date(2026, 10, 31))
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

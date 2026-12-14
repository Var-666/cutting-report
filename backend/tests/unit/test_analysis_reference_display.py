import pytest

from app.modules.reports.analysis.display import analysis_reference_label
from app.modules.reports.service import ReportService
from tests.line_fixtures import cutting_settings


@pytest.mark.parametrize('reference,expected', [
    ({'kind': 'task', 'id': '30984', 'label': '30984', 'program_no': '806C-01.gen', 'project_code': 'CMYZ0170'},
     '程序 806C-01.gen · 工程 CMYZ0170'),
    ({'kind': 'task', 'id': '30984', 'label': '程序 A · 分段 806C'}, '程序 A · 分段 806C'),
    ({'kind': 'task', 'id': '30984', 'label': '30984', 'production_date': '2026-11-12'},
     '2026-11-12 切割任务（业务信息未填写）'),
    ({'kind': 'task', 'id': '30984', 'label': '30984'}, '切割任务（业务信息未填写）'),
    ({'kind': 'project', 'id': 'P-01', 'label': 'P-01'}, 'P-01'),
])
def test_reference_label_keeps_business_context_instead_of_raw_task_id(reference, expected):
    assert analysis_reference_label(reference) == expected


def test_archived_analysis_keeps_findings_without_printing_reference_rosters(tmp_path):
    service = ReportService(cutting_settings(project_root=tmp_path))
    reference = dict(kind='task', id='30984', label='30984', program_no='<程序A>.gen', project_code='CMYZ0170')
    references = [reference, *[dict(kind='task', id=str(index), label=f'完整关联程序{index}.gen') for index in range(2, 6)]]
    brief = dict(scope={}, headline='生产简报［F001］', summary='核对切割记录F002。', key_metric_ids=[], data_quality=[],
        actions=[dict(title='复核 [F004]', detail='请核对现场记录{{F005}}。')],
        findings=[dict(candidate_id='C_confirmation', title='待工人确认【F003】', detail='核对确认归属 [F004]。',
                       references=references, reference_count=len(references))])
    template = service.environment.from_string('''{% from 'report_analysis.html.j2' import render_analysis with context %}
        {{ render_analysis(analysis, report, '2026-11-12', '2026-11-12') }}''')
    html = template.render(analysis=dict(brief=brief, facts=[], generated_at='2026-11-12', cached=True,
        cache_note='数据已更新，当前沿用历史成功分析；原生成时间和分析依据保持不变。'), report={})
    assert '核对确认归属。' in html and '待工人确认' in html
    assert '生产简报' in html and '核对切割记录。' in html and '请核对现场记录。' in html
    assert all(identifier not in html for identifier in ('F001', 'F002', 'F003', 'F004', 'F005'))
    assert 'CMYZ0170' not in html and '程序A' not in html and '30984' not in html
    assert all(f'完整关联程序{index}.gen' not in html for index in range(2, 6))
    assert len(brief['findings'][0]['references']) == 5
    assert '沿用历史成功分析' not in html and '2026-11-12' in html


def test_archived_analysis_hides_internal_fact_ids(tmp_path):
    service = ReportService(cutting_settings(project_root=tmp_path))
    template = service.environment.from_string(
        "{% from 'report_analysis.html.j2' import render_analysis %}"
        "{{ render_analysis(analysis, {}, '2026-11-12', '2026-11-12') }}"
    )
    html = template.render(analysis={
        'overview': '焊接长度 12.345 米 [F002]。',
        'features': '当班流水号待核实 {{F020}}。',
        'alerts': '部分记录待复核 F021。',
        'suggestions': '对照当班作业记录 [F004]。',
    })
    for text in ('焊接长度 12.345 米。', '当班流水号待核实。', '部分记录待复核。', '对照当班作业记录。'):
        assert text in html
    assert all(identifier not in html for identifier in ('F002', 'F020', 'F021', 'F004'))

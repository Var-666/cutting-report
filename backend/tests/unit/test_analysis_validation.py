import json

import pytest

from app.models.domain import AnalysisResult
from app.modules.reports.analysis.llm import (
    AnalysisOutputValidationError,
    LlmService,
)
from app.modules.reports.analysis.service import (
    _present_analysis,
    generate_data_version,
)
from tests.line_fixtures import cutting_settings


def test_analysis_presents_internal_labels_in_plain_language() -> None:
    result = AnalysisResult(
        status="success",
        overview="未标注工程有 887 项任务，环比下降 14.9% [F001][F002]。",
        features="高位生产日有 2 天，未标注设备需核对 [F003]。",
        alerts="工时异常和数据边界需核实 [F003]。",
        suggestions="建议核对未标注工程的原始记录 [F001]。",
        facts=[
            {"id": "F001", "label": "未标注工程", "value": "887 项", "source": "未标注工程共 887 项"},
            {"id": "F002", "label": "任务数环比", "value": "下降 14.9%", "source": "任务数环比下降 14.9%"},
            {"id": "F003", "label": "高位生产日", "value": "2 天", "source": "高位生产日 2 天"},
        ],
    )

    presented = _present_analysis(result)
    visible_text = " ".join(
        [presented.overview, presented.features, presented.alerts, presented.suggestions]
        + [str(value) for fact in presented.facts for value in fact.values()]
    )
    for term in ("未标注工程", "未标注设备", "高位生产日", "工时异常", "数据边界", "环比"):
        assert term not in visible_text
    assert "工程号未填写" in presented.overview
    assert "887 项" in presented.overview
    assert "下降 14.9%" in presented.overview
    assert "[F001][F002]" in presented.overview


def test_data_version_is_stable_for_key_order_and_changes_with_business_data() -> None:
    first = {
        "facts": [{"id": "F001", "value": "10 项"}],
        "summary": {"work_time": 20.04, "cut_length": 30.0},
    }
    reordered = {
        "summary": {"cut_length": 30.0, "work_time": 20.04},
        "facts": [{"value": "10 项", "id": "F001"}],
    }
    changed = {
        "summary": {"cut_length": 31.0, "work_time": 20.04},
        "facts": [{"value": "10 项", "id": "F001"}],
    }

    assert generate_data_version(first) == generate_data_version(reordered)
    assert generate_data_version(first) != generate_data_version(changed)


def test_welding_analysis_rejects_claims_missing_in_reporting_facts(tmp_path):
    llm = LlmService(cutting_settings(project_root=tmp_path), None)
    context = {'facts': [{'label': 'job_count', 'value': 20}, {'label': 'working_hours', 'value': 2},
                         {'label': 'involved_part_count', 'value': 4}], 'tables': [{'rows': [
        {'production_date': '2026-08-18', 'job_count': 3, 'weld_length_m': 12.56},
        {'production_date': '2026-08-19', 'job_count': 17},
    ]}]}
    valid = dict(overview='本期作业数为 20 条，焊接时间 2 小时，焊接件数 4 件。2026-08-18 作业 3 条，焊接长度约 12.6 米。',
                 features='作业分布已汇总。', alerts='工件完成数待核对。', suggestions='核对工件与作业关联。')
    assert llm._analysis_result('welding', context, json.dumps(valid)).status == 'success'
    for claim in ('作业数量 200 条。', '焊接长度 18 米。', '工作时长为 0 小时。',
                  '本期作业 3 条。', '2026-08-18 作业 17 条。', '焊接时间 5 小时。', '焊接件数 3 件。'):
        with pytest.raises(AnalysisOutputValidationError, match='与报表事实不符'):
            llm._analysis_result('welding', context, json.dumps({**valid, 'overview': claim}))

import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.domain import ReportFilter
from app.modules.cutting.equipment import mock_energy, sort_equipment_records, summarize_equipment
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.service import QueryService
from app.modules.reports.analysis.workshop import (
    build_context as build_workshop_context,
)
from tests.analysis_fakes import model_analysis
from tests.line_fixtures import source_client
from tests.report_analysis_fixtures import analysis_services as _services
from tests.report_analysis_fixtures import use_model_fixture


def test_missing_project_identifiers_are_described_plainly_in_report_analysis(state_database, tmp_path: Path) -> None:
    settings, service = _services(state_database, tmp_path)
    selected_date = date(2026, 8, 18)
    bundle = QueryService(settings, client=source_client(settings)).fetch_report_data(ReportFilter(report_date=selected_date))
    workshop_row = replace(bundle.workshop_records[0], project_code=None, ship_no=None)
    equipment_row = replace(bundle.equipment_records[0], project_code=None, ship_no=None)

    workshop_result = service.analyze_workshop(selected_date.isoformat(), [workshop_row])
    equipment_result = service.analyze_equipment(selected_date.isoformat(), [equipment_row])
    for result in (workshop_result, equipment_result):
        visible_text = " ".join(
            [result.overview, result.features, result.alerts, result.suggestions]
            + [str(value) for fact in result.facts for value in fact.values()]
        )
        assert "未标注工程" not in visible_text
    assert "工程号未填写" in next(f["value"] for f in workshop_result.facts if f["id"] == "F010")


def test_three_report_types_use_model_results_with_report_facts(state_database, tmp_path: Path) -> None:
    settings, service = _services(state_database, tmp_path)
    selected_date = date(2026, 8, 18)
    leadership = LeadershipReportService(settings, client=source_client(settings)).fetch(selected_date)
    bundle = QueryService(settings, client=source_client(settings)).fetch_report_data(
        ReportFilter(report_date=selected_date)
    )

    leadership_analysis = service.analyze_leadership(leadership)
    workshop_analysis = service.analyze_workshop(
        selected_date.isoformat(),
        bundle.workshop_records,
        comparison_records=bundle.workshop_records,
        comparison_date="2026-08-17",
        year_ago_records=bundle.workshop_records,
        year_ago_date="2025-08-18",
    )
    equipment_records = sort_equipment_records(mock_energy(bundle.equipment_records))
    equipment_analysis = service.analyze_equipment(
        selected_date.isoformat(),
        equipment_records,
        equipment_summary=summarize_equipment(equipment_records, "mock"),
        comparison_records=equipment_records,
        comparison_date="2026-08-17",
        year_ago_records=equipment_records,
        year_ago_date="2025-08-18",
    )

    assert leadership_analysis.status == "success"
    assert leadership_analysis.mode == "model"
    assert "2026-08" in leadership_analysis.overview
    assert leadership_analysis.overview != workshop_analysis.overview
    assert not hasattr(equipment_analysis, "limitations")
    assert all(result.facts for result in (
        leadership_analysis,
        workshop_analysis,
        equipment_analysis,
    ))
    for result in (leadership_analysis, workshop_analysis, equipment_analysis):
        assert {f"F{index:03}" for index in range(1, 7)} <= {fact["id"] for fact in result.facts}
        assert all(fact.get("id") and fact.get("source") for fact in result.facts)
        assert all("（" not in fact["value"] and "）" not in fact["value"] for fact in result.facts)
        referenced = result.overview + result.features + result.alerts + result.suggestions
        assert set(re.findall(r"\[(F\d{3})\]", referenced)) <= {fact["id"] for fact in result.facts}

        assert result.mode == "model"


def test_versions_change_when_previously_unwatched_report_values_change(state_database, tmp_path: Path) -> None:
    settings, service = _services(state_database, tmp_path)
    selected_date = date(2026, 8, 18)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(selected_date)
    bundle = QueryService(settings, client=source_client(settings)).fetch_report_data(
        ReportFilter(report_date=selected_date)
    )

    leadership_before = service.analyze_leadership(report)
    leadership_after = service.analyze_leadership(
        replace(
            report,
            current_month_total=replace(
                report.current_month_total,
                cut_length_m=report.current_month_total.cut_length_m + 1,
            ),
        )
    )

    workshop_before = service.analyze_workshop(
        selected_date.isoformat(), bundle.workshop_records
    )
    workshop_after = service.analyze_workshop(
        selected_date.isoformat(),
        [
            replace(
                bundle.workshop_records[0],
                project_code="VERSION-CHANGED-PROJECT",
            ),
            *bundle.workshop_records[1:],
        ],
    )

    equipment_records = sort_equipment_records(mock_energy(bundle.equipment_records))
    equipment_before = service.analyze_equipment(
        selected_date.isoformat(), equipment_records, equipment_summary=summarize_equipment(equipment_records, "mock")
    )
    changed = [replace(equipment_records[0], electricity_consumption=(equipment_records[0].electricity_consumption or 0) + 1),
               *equipment_records[1:]]
    equipment_after = service.analyze_equipment(
        selected_date.isoformat(), changed, equipment_summary=summarize_equipment(changed, "mock"),
    )

    assert leadership_before.data_version != leadership_after.data_version
    assert workshop_before.data_version != workshop_after.data_version
    assert equipment_before.data_version != equipment_after.data_version


def test_empty_reports_keep_authoritative_facts_without_inventing_comparisons(state_database, tmp_path):
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    empty_total = replace(report.current_month_total, task_count=0)
    report = replace(
        report,
        current_month_total=empty_total,
        monthly_records=[],
        daily_records=[],
        year_ago_total=None,
        comparison_total=None,
        comparison_start=None,
        comparison_end=None,
        project_distribution=[],
    )
    results = [
        service.analyze_leadership(report),
        service.analyze_workshop("2026-08-01", []),
        service.analyze_equipment("2026-08-01", []),
    ]
    for result in results:
        assert len(result.facts) >= 6
        references = set(re.findall(r"\[(F\d{3})\]", result.overview + result.features + result.alerts + result.suggestions))
        assert references <= {fact["id"] for fact in result.facts}
    leader_facts = {fact["id"]: fact["value"] for fact in results[0].facts}
    assert leader_facts["F004"].startswith("无法比较")
    assert leader_facts["F005"].startswith("无法比较")
    assert leader_facts["F006"].startswith("暂无工程数据")
    assert results[1].facts[3]["value"] == "暂无任务"
    assert results[2].facts[2]["value"].startswith("缺失")


def test_energy_quality_counts_a_task_once_even_with_multiple_issues(state_database, tmp_path):
    settings, service = _services(state_database, tmp_path)
    bundle = QueryService(settings, client=source_client(settings)).fetch_report_data(ReportFilter(report_date=date(2026, 8, 18)))
    row = replace(bundle.equipment_records[0], gas_consumption=None, electricity_consumption=None, gas_data_status="overlap", electricity_data_status="gap")
    result = service.analyze_equipment("2026-08-18", [row])
    quality = next(fact for fact in result.facts if fact["id"] == "F006")
    assert quality["id"] == "F006"
    assert quality["value"] == "1 项"
    assert "仪表记录时间重叠 1 项" in quality["source"]
    assert "仪表记录不完整 1 项" in quality["source"]


def test_partial_task_energy_facts_keep_actual_meter_source(state_database, tmp_path):
    settings, service = _services(state_database, tmp_path)
    bundle = QueryService(settings, client=source_client(settings)).fetch_report_data(ReportFilter(report_date=date(2026, 8, 18)))
    measured = replace(
        bundle.equipment_records[0],
        gas_consumption=Decimal("12.5"),
        electricity_consumption=Decimal("30.0"),
        gas_data_status="interpolated",
        electricity_data_status="measured",
    )
    missing = replace(
        bundle.equipment_records[0],
        task_id="missing-energy-task",
        gas_consumption=None,
        electricity_consumption=None,
        gas_data_status="gap",
        electricity_data_status="gap",
    )

    result = service.analyze_equipment(
        "2026-08-18", [measured, missing],
        equipment_summary=summarize_equipment([measured, missing], "partial"),
        energy_units={"gas": "Nm³", "electricity": "kWh"},
    )
    facts = {fact["id"]: fact for fact in result.facts}
    for fact_id in ("F003", "F004"):
        assert "数据来源 实际仪表数据（仅汇总有记录的任务）" in facts[fact_id]["source"]
        assert "有" in facts[fact_id]["source"] and "记录 1 项，共 2 项" in facts[fact_id]["source"]
        assert "来源 未知" not in facts[fact_id]["source"]
    assert facts["F003"]["value"] == "12.5 Nm³"
    assert facts["F004"]["value"] == "30.0 kWh"
    assert "根据前后读数估算 1 项" in facts["F003"]["source"]


def test_partial_energy_does_not_claim_a_missing_channel_has_meter_data(state_database, tmp_path):
    settings, service = _services(state_database, tmp_path)
    bundle = QueryService(settings, client=source_client(settings)).fetch_report_data(ReportFilter(report_date=date(2026, 8, 18)))
    row = replace(
        bundle.equipment_records[0],
        gas_consumption=Decimal("12.5"),
        electricity_consumption=None,
        gas_data_status="measured",
        electricity_data_status="gap",
    )

    result = service.analyze_equipment(
        "2026-08-18", [row], equipment_summary=summarize_equipment([row], "partial"),
        energy_units={"gas": "Nm³", "electricity": "kWh"},
    )
    facts = {fact["id"]: fact for fact in result.facts}
    assert "数据来源 实际仪表数据" in facts["F003"]["source"]
    assert "仅汇总有记录的任务" not in facts["F003"]["source"]
    assert facts["F004"]["value"] == "缺失"
    assert "无有效电耗记录" in facts["F004"]["source"]
    assert "数据来源 实际仪表数据" not in facts["F004"]["source"]


def test_context_keeps_full_tables_and_facts_before_model_sampling(state_database, tmp_path):
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    bundle = QueryService(settings, client=source_client(settings)).fetch_report_data(
        ReportFilter(report_date=date(2026, 8, 18))
    )
    workshop_records = [
        replace(
            bundle.workshop_records[0],
            confirmed_by_id="worker-internal-id",
            confirmed_by="张三",
            confirmed_by_company_no="W001",
        ),
        *bundle.workshop_records[1:],
    ]
    equipment_records = sort_equipment_records(mock_energy(bundle.equipment_records))
    energy_summary = [
        {
            "report_date": "2026-08",
            "task_count": len(equipment_records),
            "work_time_seconds": 120,
            "electricity": {"value": 30.0, "status": "measured"},
            "gas": {"value": 12.5, "status": "measured"},
        }
    ]
    contexts = {}

    def model(report_type, context):
        contexts[report_type] = context
        return model_analysis(report_type, context)

    use_model_fixture(service, model)
    results = {
        "leadership": service.analyze_leadership(report),
        "workshop": service.analyze_workshop(
            "2026-08-18", workshop_records
        ),
        "equipment": service.analyze_equipment(
            "2026-08-18",
            equipment_records,
            equipment_summary=summarize_equipment(equipment_records, "mock"),
            energy_summary_rows=energy_summary,
        ),
    }

    assert [table["name"] for table in contexts["leadership"]["tables"]] == [
        "区间每日明细",
        "近12个月月度汇总",
    ]
    assert contexts["leadership"]["tables"][0]["row_count"] == len(report.daily_records)
    assert contexts["leadership"]["tables"][1]["row_count"] == len(report.monthly_records)

    workshop_tables = contexts["workshop"]["tables"]
    assert [table["name"] for table in workshop_tables] == ["任务明细", "工人工时汇总"]
    assert workshop_tables[0]["row_count"] == len(workshop_records)
    assert workshop_tables[0]["rows"][0]["confirmed_by"] == "张三"
    assert "confirmed_by_id" not in workshop_tables[0]["rows"][0]
    assert workshop_tables[1]["rows"][0]["company_no"] == "W001"
    assert "worker_id" not in workshop_tables[1]["rows"][0]

    equipment_tables = contexts["equipment"]["tables"]
    assert [table["name"] for table in equipment_tables] == [
        "任务能耗明细",
        "近12个月月度能耗汇总",
    ]
    assert equipment_tables[0]["row_count"] == len(equipment_records)
    assert equipment_tables[1]["rows"] == energy_summary
    assert "energy_details" not in equipment_tables[0]["rows"][0]

    for report_type, result in results.items():
        assert len(contexts[report_type]["facts"]) == len(result.facts) >= 6
        assert all(table["row_count"] == len(table["rows"]) for table in contexts[report_type]["tables"])
        assert result.mode == "model"


@pytest.mark.parametrize(('kind', 'period', 'ongoing'), [
    ('workshop', '2026-11-10', True),
    ('equipment', '2026-11-09 至 2026-11-11', True),
    ('leadership', '2026-11', True),
    ('workshop', '2026-11-09', False),
    ('workshop', '2026-11-11', False),
])
def test_ongoing_period_notice_uses_configured_timezone(state_database, tmp_path, monkeypatch, kind, period, ongoing):
    from datetime import timezone

    from app.modules.reports.analysis.brief import period_scope
    _, service = _services(state_database, tmp_path)
    class Clock:
        @staticmethod
        def now(zone):
            return datetime(2026, 11, 9, 16, 30, tzinfo=timezone.utc).astimezone(zone)
    monkeypatch.setattr('app.modules.reports.analysis.service.datetime', Clock)
    context = build_workshop_context('2026-11-10', [])
    context['scope'] = period_scope(kind, period)
    result = service._analyze(report_type=kind, report_date=period, context=context, force=False)
    notices = [item for item in result.brief['data_quality'] if '当前统计周期尚未结束' in item]
    assert bool(notices) is ongoing
    if ongoing:
        assert '进度参考' in notices[0] and '不代表全天最终产出下降' in notices[0]


def test_finishing_period_invalidates_ongoing_notice_without_busting_same_day_cache(state_database, tmp_path, monkeypatch):
    from datetime import timezone
    _, service = _services(state_database, tmp_path)
    now = [datetime(2026, 11, 9, 16, 30, tzinfo=timezone.utc)]
    class Clock:
        @staticmethod
        def now(zone):
            return now[0].astimezone(zone)
    monkeypatch.setattr('app.modules.reports.analysis.service.datetime', Clock)
    context = build_workshop_context('2026-11-10', [])
    def analyze():
        return service._analyze(report_type='workshop', report_date='2026-11-10', context=context, force=False)
    first = analyze()
    now[0] += timedelta(hours=1)
    cached = analyze()
    assert not first.cached and cached.cached
    assert sum('当前统计周期尚未结束' in item for item in cached.brief['data_quality']) == 1
    now[0] = datetime(2026, 11, 10, 16, 0, tzinfo=timezone.utc)
    completed = analyze()
    assert not completed.cached
    assert not any('当前统计周期尚未结束' in item for item in completed.brief['data_quality'])

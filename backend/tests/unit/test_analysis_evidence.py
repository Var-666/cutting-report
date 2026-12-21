from datetime import date
from decimal import Decimal

import pytest

from app.models.domain import EquipmentRecord, LeadershipPeriodRecord, LeadershipReportResult, WorkshopRecord
from app.modules.energy.equipment import equipment_analysis_source_version
from app.modules.reports.analysis.source_versions import analysis_table_source_version, combined_analysis_source_version
from app.modules.reports.analysis.brief import model_context
from app.modules.reports.analysis.brief_validation import validate_brief
from app.modules.cutting.analysis.equipment import build_context as equipment_context
from app.modules.cutting.analysis.leadership import build_context as leadership_context
from app.modules.cutting.analysis.workshop import build_context as workshop_analysis


def test_model_samples_do_not_truncate_required_quality_evidence() -> None:
    records = [
        WorkshopRecord(str(i), "P", None, None, "NC", Decimal(0), Decimal(0), Decimal(30))
        for i in range(5)
    ]
    context = workshop_analysis("2026-10-08", records)
    payload = model_context(context)
    issue = next(c for c in payload["candidates"] if c["id"] == "C_task_quality")
    assert issue["required"] and issue["reference_count"] == 5
    assert [r["id"] for r in issue["reference_sample"]] == ["0", "1", "2"]
    assert "_references" not in payload
    assert [r["id"] for r in context["_references"][issue["id"]]] == ["0", "1", "2", "3", "4"]


def test_equipment_analysis_keeps_measured_zero_and_flags_only_missing_channel() -> None:
    record = EquipmentRecord(
        "job", "Cutter01", "P", None, None, Decimal(10), Decimal(120), Decimal(0), None,
        gas_data_status="measured",
    )
    context = equipment_context("2026-10-08", [record])
    assert context["metric_values"]["F003"] == 0
    assert context["metric_values"]["F004"] is None
    assert context["energy_coverage"] == {"gas": 1, "electricity": 0, "tasks": 1}
    assert [r["id"] for r in context["_references"]["C_energy_quality"]] == ["job"]


def test_leadership_daily_insight_extends_the_existing_distribution_candidate() -> None:
    month = date(2024, 2, 1)
    total = LeadershipPeriodRecord(month, 1, Decimal(10), Decimal(0), 120)
    report = LeadershipReportResult(month, "demo", [total], [total], total, total)
    payload = model_context(leadership_context(report, [total]))
    assert payload["scope"]["period_end"] == "2024-02-29"
    (daily,) = [c for c in payload["candidates"] if c["id"] == "C_daily"]
    assert daily["statement"] == "F048"
    assert set(daily["evidence_ids"]) == {"F001", "F006", "F048"}


@pytest.fixture
def workshop_context() -> dict:
    return {
        "scope": dict(
            report_type="workshop",
            device_id="Cutter01",
            period_mode="day",
            period_start="2026-10-08",
            period_end="2026-10-08",
        ),
        "facts": [dict(id="F001", value=3), dict(id="F002", value=10)],
        "candidates": [dict(id="pending", evidence_ids=["F001"])],
        "_references": {
            "pending": [
                dict(
                    kind="task", id="47", label="OP-027", device_id="Cutter01", production_date="2026-10-08"
                ),
            ]
        },
        "data_quality": [],
    }


@pytest.fixture
def brief() -> dict:
    return {
        "headline": "有任务待确认",
        "summary": "待确认 {{F001}} 项",
        "key_metric_ids": ["F001"],
        "findings": [
            dict(candidate_id="pending", title="待确认", detail="核实任务归属", evidence_ids=["F001"])
        ],
        "actions": [dict(candidate_id="pending", title="复核", detail="交班前核对程序号")],
    }


def test_report_binds_values_and_traceable_tasks_to_server_facts(
    brief: dict, workshop_context: dict
) -> None:
    report = validate_brief(brief, workshop_context)
    assert report["summary"] == "待确认 3 项"
    (finding,) = report["findings"]
    assert finding["references"][0]["id"] == "47"
    assert finding["evidence_ids"] == ["F001"]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"device_id": "Cutter02"}, id="another-machine"),
        pytest.param({"production_date": "2026-10-07"}, id="previous-period"),
    ],
)
def test_analysis_cannot_link_a_task_outside_the_requested_scope(
    brief: dict,
    workshop_context: dict,
    change: dict,
) -> None:
    workshop_context["_references"]["pending"][0].update(change)
    with pytest.raises(ValueError):
        validate_brief(brief, workshop_context)


def test_an_existing_metric_cannot_support_an_unrelated_finding(
    brief: dict, workshop_context: dict
) -> None:
    brief["findings"][0]["evidence_ids"] = ["F002"]
    with pytest.raises(ValueError):
        validate_brief(brief, workshop_context)


def test_energy_analysis_version_ignores_order_but_distinguishes_missing_from_zero() -> None:
    tasks = [{"task_id": "A", "gas_consumption": None}, {"task_id": "B", "gas_consumption": 3}]
    months = [{"month": "2026-09", "value": 5}, {"month": "2026-10", "value": 3}]

    def version(records, rows) -> str:
        return combined_analysis_source_version(
            equipment_analysis_source_version({"records": records}),
            analysis_table_source_version(rows),
        )

    original = version(tasks, months)
    assert original == version(tasks[::-1], months[::-1])
    assert original != version([{**tasks[0], "gas_consumption": 0}, tasks[1]], months)
    assert original != version(tasks, [months[0], {**months[1], "value": 4}])

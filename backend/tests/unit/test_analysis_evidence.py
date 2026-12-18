import pytest

from app.modules.reports.analysis.brief_validation import validate_brief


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

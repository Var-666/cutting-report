from dataclasses import replace
from decimal import Decimal

from app.modules.cutting.equipment import summarize_equipment
from app.models.domain import EquipmentRecord, WorkshopRecord
from app.modules.alarms.analysis import incident_patterns
from app.modules.reports.analysis import equipment, workshop
from app.modules.reports.analysis.insights import comparison_insights


def statements(context: dict, ongoing: bool = False) -> dict:
    context["scope"]["ongoing"] = ongoing
    comparison_insights(context)
    facts = {f["id"]: f["value"] for f in context["facts"]}
    return {c["id"]: facts[c["statement"]] for c in context["candidates"] if "statement" in c}


def test_task_output_uses_original_precision_and_actual_pending_time():
    row = WorkshopRecord("a", "A", None, None, None, Decimal("93.1"), None, Decimal(277))
    previous = replace(row, cut_length=Decimal(80), work_time=Decimal(300))
    current = [replace(row, task_id=str(i), confirmed_by="worker" if i < 12 else None) for i in range(14)]
    text = statements(workshop.build_context("2026-08-18", current, comparison_records=[previous] * 14,
                                             comparison_date="2026-08-17"))
    assert "26.0%" in text["C_output"] and "20.2 米" in text["C_output"]
    assert "00:09:14" in text["C_confirmation"] and "14.3%" in text["C_confirmation"]
    assert "93.1 米" in text["C_size"]
    assert "C_mix" not in text


def test_opposing_project_changes_are_calculated_before_sampling():
    a = EquipmentRecord("a", "Cutter03", "A", None, None, Decimal(500), Decimal(300), None, None)
    b = replace(a, task_id="b", project_code="B")

    def compare(ongoing=False):
        context = equipment.build_context("2026-08-18", [
            replace(a, cut_length=Decimal(800)), replace(b, cut_length=Decimal(220))],
            comparison_records=[a, b], comparison_date="2026-08-17", energy_connected=False)
        return statements(context, ongoing)
    result = compare()
    assert "A 增加 300.0 米" in result["C_mix"] and "B 减少 280.0 米" in result["C_mix"]
    assert "C_electricity" not in result and "C_gas" not in result
    progress = compare(True)
    assert "C_mix" not in progress and "%" not in progress["C_output"]


def test_energy_intensity_matches_length_per_channel_and_preserves_zero():
    a = EquipmentRecord("a", "Cutter01", "P", None, None, Decimal(200), Decimal(300), None, Decimal(6))
    b = replace(a, task_id="b", cut_length=Decimal(100), gas_consumption=Decimal(0), electricity_consumption=None)
    c = replace(a, task_id="c", cut_length=None, electricity_consumption=Decimal(100))
    text = statements(equipment.build_context("2026-08-18", [a, b, c], equipment_summary=summarize_equipment([a, b, c], "mock")))
    assert "3.00 kWh" in text["C_electricity"] and "200.0 米" in text["C_electricity"]
    assert "0.00 Nm³" in text["C_gas"] and "100.0 米" in text["C_gas"]


def test_alarm_recurrence_requires_an_independent_event_after_clearance_on_same_machine():
    first = dict(id="E001", machine_no="A", alarm_type="cutter", alarm_code="1", status="closed",
                 start_time="2026-08-18 08:00:00", remove_time="2026-08-18 08:10:00")
    second = dict(first, id="E002", status="open", start_time="2026-08-18 08:35:00", remove_time=None)
    patterns = incident_patterns([second, first, dict(second, id="E003", machine_no="B")])
    assert patterns[0]["closed_durations_seconds"] == [600]
    assert patterns[0]["recurrence_gaps_seconds"] == [1500]
    assert patterns[0]["unresolved"] == 1 and patterns[1]["recurrence_gaps_seconds"] == []
    invalid = dict(first, id="E004", start_time="2026-08-18 08:20:00")
    pattern, = incident_patterns([second, first, invalid])
    assert pattern["closed_durations_seconds"] == [600]
    assert pattern["recurrence_gaps_seconds"] == [600]
    assert pattern["incidents"] == 3
    missing, = incident_patterns([dict(first, start_time=None)])
    assert missing["closed_durations_seconds"] == [] and missing["first_to_last_start_minutes"] is None


def test_device_names_are_not_filtered_as_unverified_quantities():
    from app.models.domain import AnalysisResult
    from app.modules.reports.analysis.display_contract import build_analysis_display
    scope = dict(analysis_focus="production_comprehensive", report_type="workshop", period_start="2026-08-18",
                 period_end="2026-08-18", period_mode="day", line_name="生产综合报表", device_id="Cutter01")
    context = dict(scope=scope, candidates=[dict(id="C_production", evidence_ids=["F100", "F101"])],
                   metric_values={}, tables=[])
    finding = dict(candidate_id="C_production", title="两台设备变化相抵",
                   detail="20KW切割机增长，30KW切割机减少。总计增加999米。",
                   evidence_ids=["F100", "F101"], reference_count=0)
    result = AnalysisResult(status="success", overview="", features="", alerts="", suggestions="",
                            brief=dict(headline="增减相抵", summary="", findings=[finding], actions=[]),
                            facts=[dict(id="F100", label="20KW切割机"), dict(id="F101", label="30KW切割机")])
    display = build_analysis_display(result, report_type="workshop", context=context)
    assert display["findings"][0]["detail"] == "20KW切割机增长，30KW切割机减少。"


def test_leadership_compares_only_closed_period_groove_lengths():
    data = dict(scope=dict(report_type="leadership", comparison_start="2026-07-01", ongoing=True),
                comparisons=dict(current=dict(task_count=30, groove_length_m=240),
                                 previous=dict(task_count=20, groove_length_m=150)), facts=[], candidates=[],
                _references={})
    comparison_insights(data)
    assert not data["facts"]
    data["scope"]["ongoing"] = False
    comparison_insights(data)
    assert "150.0 米" in data["facts"][0]["value"] and "+60.0%" in data["facts"][0]["value"]

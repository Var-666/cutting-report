from dataclasses import replace
from decimal import Decimal

from app.modules.cutting.equipment import summarize_equipment
from app.models.domain import AnalysisResult, EquipmentRecord, WorkshopRecord
from app.modules.reports.analysis import equipment, workshop
from app.modules.reports.analysis.brief_validation import validate_brief
from app.modules.reports.analysis.display_contract import build_analysis_display
from app.modules.reports.analysis.profiles import prepare_profile

DAY = "2026-08-18"


def present(context: dict, *, selected: tuple[str, ...] = ()) -> dict:
    kind = context["scope"]["report_type"]
    context["scope"].update(device_id="Cutter01", line_name="一线")
    for refs in context["_references"].values():
        for ref in refs:
            ref["device_id"] = "Cutter01"
    prepare_profile(kind, context)
    brief = validate_brief(dict(
        headline="工时归属需要核对", summary="本期共99999项任务。", key_metric_ids=[],
        findings=[dict(candidate_id=key, title=key, detail="请核对相关记录。") for key in selected],
        actions=[dict(candidate_id=key, title="检查", detail="请核对当班记录。") for key in selected],
    ), context)
    result = AnalysisResult(status="success", overview=brief["summary"], features="", alerts="", suggestions="",
                            facts=context["facts"], brief=brief)
    display = build_analysis_display(result, report_type=kind, context=context)
    assert result.brief["summary"] == "本期共99999项任务。"
    assert "99999" not in str(display)
    return display


def test_workshop_prioritizes_evidence_and_preserves_references_in_brief_only():
    row = WorkshopRecord("task", None, None, None, None, Decimal("12"), None, Decimal("30"))
    context = workshop.build_context(DAY, [row], comparison_records=[row, row], comparison_date="2026-08-17")
    display = present(context, selected=("C_production", "C_project_missing", "C_confirmation", "C_task_quality"))
    assert [m["display_value"] for m in display["metric_cards"]] == ["1 项", "12.0 米", "00:00:30", "0.0%", "1 项"]
    assert display["metric_cards"][0]["trend"] == -50
    assert [x["candidate_id"] for x in display["findings"]] == ["C_task_quality", "C_confirmation", "C_project_missing"]
    assert display["findings"][1]["metric_ids"] == ["confirmation_rate", "pending_confirmation"]
    assert display["findings"][1]["reference_count"] == 1
    assert "references" not in display["findings"][1]
    assert [x["candidate_id"] for x in display["actions"]] == ["C_task_quality", "C_confirmation"]
    context["scope"]["ongoing"] = True
    current = present(context)
    assert all(m["trend"] is None for m in current["metric_cards"])
    assert "周期未结束" in current["notices"]
    assert next(f["value"] for f in context["facts"] if f["id"] == "F020") in current["notices"]


def test_equipment_distinguishes_unbound_partial_missing_and_real_zero():
    first = EquipmentRecord("a", "machine", "project", None, None, Decimal("11.2"), Decimal("60"), None, None)
    context = equipment.build_context(DAY, [first], energy_connected=False)
    standard = present(context)
    assert standard["profile_id"] == "cutting_standard"
    assert standard["notices"] == []
    assert "C_energy_quality" not in context["_references"]
    assert [m["id"] for m in standard["metric_cards"]] == ["task_count", "work_time", "cut_length"]
    assert standard["metric_cards"][-1]["display_value"] == "11.2 米"
    second = replace(first, task_id="b", gas_consumption=Decimal("0"), gas_data_status="estimated")
    partial = present(equipment.build_context(DAY, [first, second], equipment_summary=summarize_equipment([first, second], "partial"),
                                             energy_units={"gas": "Nm³", "electricity": "kWh"}))
    assert partial["profile_id"] == "cutting_energy"
    assert [m["id"] for m in partial["metric_cards"]] == ["task_count", "work_time", "gas_consumption"]
    gas = partial["metric_cards"][-1]
    assert gas["value"] == 0 and gas["display_value"] == "0.0 Nm³"
    assert gas["status"] == "partial" and gas["coverage"] == "1/2 项"
    assert partial["notices"] == ["气耗含插值或估算 1 项", "电耗无有效记录"]


def test_no_tasks_has_no_inferred_rate_or_followup():
    context = workshop.build_context(DAY, [])
    assert context["confirmation_rate"] is context["metric_values"]["F004"] is None
    display = present(context)
    assert [m["id"] for m in display["metric_cards"]] == ["task_count", "cut_length", "work_time"]
    assert display["findings"] == display["actions"] == []


def test_welding_summary_requires_the_matching_value_and_unit_and_keeps_zero():
    result = AnalysisResult(status="success", overview="焊接长度为18米。分布集中。", features="焊接长度为5米。",
                            alerts="作业记录需区分状态。", suggestions="查看班组日志。",
                            facts=[{"id": "F001", "value": 5, "unit": "次"}, {"id": "F002", "value": 0, "unit": "m"}])
    context = dict(scope=dict(report_type="welding_daily", period_start=DAY, period_end=DAY, period_mode="day",
                              line_name="焊接线", device_id="welding"),
                   facts=result.facts, metric_values={"F001": 5, "F002": 0}, tables=[{}, {"rows": []}])
    display = build_analysis_display(result, report_type="welding", context=context)
    assert "18米" not in str(display) and "5米" not in str(display)
    assert display["headline"] == "分布集中。"
    assert display["actions"][0]["candidate_id"] == "quality"
    assert display["metric_cards"][1]["display_value"] == "0 m"
    assert result.overview == "焊接长度为18米。分布集中。"


def test_welding_does_not_confuse_signs_units_or_quality_categories():
    facts = [
        dict(id="F002", value=5.0, unit="m", label="有效焊接长度"),
        dict(id="F004", value=2, unit="h", label="有效作业用时"),
        dict(id="F005", value=5, unit="条", label="时间异常候选"),
        dict(id="F006", value=0, unit="条", label="长度异常候选"),
    ]
    context = dict(scope=dict(report_type="welding_daily", period_start=DAY, period_end=DAY, period_mode="day",
                              line_name="焊接线", device_id="welding"),
                   metric_values={fact["id"]: fact["value"] for fact in facts}, tables=[{}, {"rows": []}])
    result = AnalysisResult(status="success", overview="返工长度为五米。返工长度为5.0米。焊接长度为5mm。速度为5 m/h。有效焊接长度达到5米。",
                            features="用时为-2小时。长度为−5米。有效作业用时为2小时。",
                            alerts="长度异常候选5条。", suggestions="请核对时间记录是否一致。", facts=facts)
    display = build_analysis_display(result, report_type="welding", context=context)
    assert display["headline"] == "有效焊接长度为5米。"
    assert display["actions"][0]["detail"] == "请核对时间记录是否一致。"
    assert "返工长度" not in str(display) and "返工长度" in result.overview
    assert display["summary"] == ""
    assert [row["detail"] for row in display["findings"]] == ["时间异常候选 5 条", "有效作业用时为2小时。"]


def test_workshop_keeps_followup_when_quantity_repetition_is_removed():
    row = WorkshopRecord("task", "project", None, None, None, Decimal("12"), None, Decimal("90"))
    context = workshop.build_context(DAY, [row])
    context["scope"].update(device_id="", line_name="一线")
    brief = validate_brief(dict(
        headline="工时归属需要核对", summary="工时汇总还不完整。", key_metric_ids=[],
        findings=[dict(candidate_id="C_confirmation", title="待确认", detail="人员工时归属待补齐。")],
        actions=[dict(candidate_id="C_confirmation", title="补登工时", detail="请核对涉及的人员，当前{{F005}}。")],
    ), context)
    result = AnalysisResult(status="success", overview=brief["summary"], features="", alerts="", suggestions="",
                            facts=context["facts"], brief=brief)
    display = build_analysis_display(result, report_type="workshop", context=context)
    assert display["actions"][0]["candidate_id"] == "C_confirmation"
    assert display["actions"][0]["title"] == "补登工时"
    assert "100.0%" in brief["actions"][0]["detail"]


def test_filtered_headline_retains_the_business_impact_without_inventing_metrics():
    context = workshop.build_context(DAY, [])
    context["scope"].update(device_id="Cutter01", line_name="一线")
    brief = validate_brief(dict(
        headline="8月暂无任务记录", summary="缺少生产记录，暂时无法判断产量变化。",
        key_metric_ids=[], findings=[], actions=[],
    ), context)
    result = AnalysisResult(status="success", overview=brief["summary"], features="", alerts="", suggestions="",
                            facts=context["facts"], brief=brief)
    display = build_analysis_display(result, report_type="workshop", context=context)
    assert display["headline"] == brief["summary"]
    assert display["summary"] == ""


def test_comparison_includes_all_three_metrics_even_without_a_production_finding():
    row = WorkshopRecord("a", "P", None, None, None, Decimal("120"), None, Decimal("270"))
    previous = replace(row, cut_length=Decimal("100"), work_time=Decimal("300"))
    context = workshop.build_context(DAY, [row], comparison_records=[previous], comparison_date="2026-08-17")
    display = present(context, selected=("C_confirmation",))
    assert display["production_comparison"].splitlines() == [
        "两期任务量均为 1 项。",
        "切割长度由 100.0 米 增至 120.0 米（+20.0%）。",
        "切割时长由 00:05:00 缩短至 00:04:30（-10.0%）。",
    ]
    assert "1 项待确认" in display["findings"][0]["detail"]
    context["scope"]["ongoing"] = True
    progress = present(context)["production_comparison"]
    assert "上个完整周期 00:05:00" in progress and "%" not in progress


def test_metered_comparison_handles_missing_readings_and_zero_baselines():
    row = EquipmentRecord("a", "Cutter01", "P", None, None, Decimal("20"), Decimal("100"),
                          Decimal("2"), Decimal("3"))
    previous = replace(row, cut_length=Decimal(0), work_time=None)
    context = equipment.build_context(DAY, [row, row], comparison_records=[previous], comparison_date="2026-08-17")
    display = present(context, selected=("C_production",))
    assert "cut_length" not in [m["id"] for m in display["metric_cards"]]
    assert display["production_comparison"].splitlines() == [
        "任务量由 1 项 增至 2 项（+100.0%）。",
        "切割长度 40.0 米，上期 0.0 米。",
        "切割时长 00:03:20，上期有 1 项任务缺少记录。",
    ]
    empty = present(equipment.build_context(DAY, [row], comparison_records=[], comparison_date="2026-08-17"))
    assert "上期无任务记录" in empty["production_comparison"] and "%" not in empty["production_comparison"]
    absent = present(equipment.build_context(DAY, [replace(row, cut_length=None)]))
    assert "上期" not in absent["production_comparison"] and "0.0 米" not in absent["production_comparison"]
    invalid = present(equipment.build_context(DAY, [replace(row, work_time=Decimal("-1"))],
                                              comparison_records=[row], comparison_date="2026-08-17"))
    assert "本期切割时长合计为负" in invalid["production_comparison"]
    assert "00:00:00" not in invalid["production_comparison"]


def test_numeric_pending_claim_must_match_the_unconfirmed_count():
    row = WorkshopRecord("a", "P", None, None, None, Decimal("120"), None, Decimal("270"))
    context = workshop.build_context(DAY, [row, replace(row, task_id="b", confirmed_by="worker")])
    context["scope"].update(device_id="", line_name="一线")
    brief = validate_brief(dict(
        headline="1项任务工时尚未确认", summary="工时汇总仅覆盖已确认任务。", key_metric_ids=[],
        findings=[dict(candidate_id="C_confirmation", title="待确认", detail="11项任务尚未确认。")],
        actions=[dict(candidate_id="C_confirmation", title="确认工时", detail="对照1项未确认任务的起止时间。")],
    ), context)
    result = AnalysisResult(status="success", overview="", features="", alerts="", suggestions="",
                            facts=context["facts"], brief=brief)
    display = build_analysis_display(result, report_type="workshop", context=context)
    assert display["headline"] == brief["headline"]
    assert "11项" not in str(display)
    assert display["actions"][0]["detail"] == brief["actions"][0]["detail"]

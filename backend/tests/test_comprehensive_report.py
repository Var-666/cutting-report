from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
import json
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.models.domain import AnalysisResult, to_primitive
from app.modules.cutting.service import QueryService
from app.modules.reports.analysis.brief_validation import validate_brief
from app.modules.reports.analysis.service import ReportAnalysisService
from app.modules.reports.generation.comprehensive import comparison_windows, prepare_report
from app.modules.reports.service import ReportService
from tests.line_fixtures import cutting_settings


ZONE = ZoneInfo("Asia/Shanghai")
START = datetime(2025, 11, 24, 17, tzinfo=ZONE)
END = datetime(2025, 11, 25, 7, tzinfo=ZONE)


def _device(device_id, tmp_path, cut, completed, calls):
    cfg = cutting_settings(project_root=tmp_path, data_source_mode="sqlserver", device_id=device_id)

    def row(task_id, value, stamp):
        local = stamp.replace(tzinfo=None)
        return {"task_id": task_id, "program_no": f"{device_id}.gen", "cut_length": Decimal(value),
                "groove_length": Decimal(0), "work_time": Decimal(30),
                "production_time": local - timedelta(seconds=30), "source_updated_at": local,
                "production_date": local.date()}

    def report_rows(name, parameters):
        assert name == "workshop.sql" and parameters[0] == cfg.report_machine_no
        start, end = parameters[1:3]
        calls.append((device_id, start.replace(tzinfo=ZONE), end.replace(tzinfo=ZONE)))
        if (start, end) == (START.replace(tzinfo=None), END.replace(tzinfo=None)):
            return [row("shared-id", cut, completed), row("shared-id", "999", completed), row("boundary", "999", END)]
        assert (start, end) == (datetime(2025, 10, 1), START.replace(tzinfo=None))
        return [
            row("prior-day", "10", START - timedelta(hours=23)),
            row("prior-week", "10", START - timedelta(days=7)),
            row("prior-month", "10", datetime(2025, 10, 24, tzinfo=ZONE)),
            row("negative-length", "-15", START - timedelta(hours=23)),
        ]

    def get_task_range(start, end, records):
        assert (start, end) == (START.date(), END.date())
        assert [row.production_end_time for row in records] == [completed.replace(tzinfo=None)]
        assert records[0].equipment_id == cfg.report_machine_no
        electricity = Decimal(0 if device_id == "Cutter01" else 5)
        return {"units": {"electricity": "kWh", "gas": "Nm³"},
                "records": [{"task_id": records[0].task_id, "electricity_consumption": electricity,
                             "electricity_data_status": "measured", "gas_consumption": None,
                             "gas_data_status": "missing"}],
                "summary": {"total_electricity_consumption": electricity, "electricity_record_count": 1,
                            "total_gas_consumption": None, "gas_record_count": 0}}

    query = QueryService(cfg, repository=SimpleNamespace(report_rows=report_rows))
    return SimpleNamespace(settings=cfg, query_service=query,
                           energy_period_service=SimpleNamespace(get_task_range=get_task_range))


def test_custom_window_drives_comprehensive_rollups_trend_energy_and_anomalies(tmp_path):
    calls = []
    first = _device("Cutter01", tmp_path, "20", START, calls)
    second = _device("Cutter02", tmp_path, "0", END - timedelta(seconds=1), calls)
    sources = {device.settings.device_id: device for device in (first, second)}
    scope = [{"id": cfg.device_id, "source": cfg.source_fingerprint, "machine": cfg.report_machine_no,
              "timezone": cfg.timezone} for cfg in (first.settings, second.settings)]
    parameters = {"comprehensive_devices": scope, "comprehensive_timezone": ZONE.key,
                  "query_start": START.isoformat(), "query_end": END.isoformat()}
    job = {"report_id": "comprehensive", "report_type": "workshop", "report_date": END.date().isoformat(),
           "period_start": START.date().isoformat(), "period_end": END.date().isoformat(),
           "parameters_json": json.dumps(parameters)}

    def analyze(period, issues, **options):
        assert period == "2025-11-24 至 2025-11-25"
        assert options["business_window"] == (START, END)
        assert {(issue["device_id"], issue["task_id"]) for issue in issues} == {
            ("Cutter01", "shared-id"), ("Cutter02", "shared-id"),
        }
        service = ReportAnalysisService(first.settings, SimpleNamespace(database=None))

        def analyze_context(**arguments):
            context = arguments["context"]
            context["scope"]["device_id"] = "Cutter01"
            assert len(context["facts"]) == 2
            assert len(context["candidates"]) == 1
            brief = validate_brief({
                "headline": "发现待核查记录", "summary": "需要核对任务原始记录。", "key_metric_ids": [],
                "findings": [{"candidate_id": "C_task_quality", "title": "异常记录", "detail": "{{F020}}。"}],
                "actions": [{"candidate_id": "C_task_quality", "title": "核对来源", "detail": "查验程序和任务时间。"}],
            }, to_primitive(context))
            assert len(brief["findings"][0]["references"]) == 2
            return AnalysisResult(status="success", overview="", features="", alerts="", suggestions="", brief=brief)

        service._analyze = analyze_context
        return service.analyze_comprehensive.__wrapped__(service, period, issues, **options)

    prepared = prepare_report(
        job, settings=replace(first.settings, report_max_detail_rows=1), devices=sources,
        ensure_active=lambda: None, update_status=lambda *_: None,
        analysis_service=SimpleNamespace(analyze_comprehensive=analyze), analyze=lambda run, **_: run(),
    )
    report = prepared.report
    assert prepared.task_count == 2
    assert report["summary"] == {"task_count": 2, "cut": Decimal(20), "groove": Decimal(0), "work_time": Decimal(60)}
    assert [series["data"] for series in report["trend"]["series"]] == [[1, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, 1]]
    assert report["trend"]["labels"] == ["17:00", "19:00", "21:00", "23:00", "01:00", "03:00", "05:00"]
    cards = report["devices"]
    assert [item["changes"]["cut_length_m"] for item in cards[0]["comparisons"]] == ["+100.0%", "+100.0%", "+300.0%"]
    assert cards[1]["comparisons"][0]["changes"]["cut_length_m"] == "-100.0%"
    for line in sources:
        assert (line, START, END) in calls
        assert (line, datetime(2025, 10, 1, tzinfo=ZONE), START) in calls
    assert report["issue_count"] == 2
    assert len(report["issues"]) == 1
    assert [[issue["device_id"] for issue in device["issues"]] for device in cards] == [["Cutter01"], ["Cutter02"]]
    assert [device["tasks"][0]["energy"]["electricity_consumption"] for device in cards] == [0, 5]
    assert [device["energy"]["total_electricity_consumption"] for device in cards] == [0, 5]
    assert [device["cut"] for device in cards] == [20, 0]
    assert [device["tasks"][0]["task"].program_no for device in cards] == ["Cutter01.gen", "Cutter02.gen"]
    assert [[entry["task"].task_id for entry in device["tasks"]] for device in cards] == [["shared-id"], ["shared-id"]]
    assert cards[0]["tasks"][0]["start"] == START - timedelta(seconds=30)
    template = ReportService(first.settings).environment.get_template("comprehensive_report.html.j2")
    rendered = template.render(report=report, demo_mode=False, echarts_source="")
    assert "2025-11-24 17:00 至 2025-11-25 07:00" in rendered
    assert rendered.count('class="sc-card sc-device sc-click-card"') == 2
    assert "Cutter01.gen" in rendered and "Cutter02.gen" in rendered
    assert "电 5.0 kWh" in rendered and "气 — Nm³" in rendered
    assert rendered.count('class="sc-attachment-only sc-card-hit"') == 2
    assert 'href="#sc-overview"' in rendered
    for cfg in (first.settings, second.settings):
        assert f'href="#sc-device-{cfg.device_id}" aria-label="查看{cfg.device_name}明细"' in rendered
        assert f'aria-label="{cfg.device_name}任务明细"' in rendered
        assert f'aria-label="{cfg.device_name}待核查任务"' in rendered
    assert '0.000 <small title="实测边界读数差值">实测</small>' in rendered
    assert '— <small title="缺少有效边界读数">缺数</small>' in rendered
    assert "负荷率" not in rendered and "设备产出对比" not in rendered
    empty_first = {**cards[0], "task_count": 0, "tasks": [], "issues": []}
    rendered = template.render(report={**report, "devices": [empty_first, cards[1]]},
                               demo_mode=False, echarts_source="")
    assert f'href="#sc-device-Cutter01" aria-label="查看{first.settings.device_name}明细"' in rendered
    assert f'aria-label="{first.settings.device_name}任务明细"' not in rendered
    assert "本期无完工任务。" in rendered
    with pytest.raises(ValueError, match="设备已停用或来源已变更"):
        prepare_report(
            job, settings=first.settings, devices={"Cutter01": first}, ensure_active=lambda: None,
            update_status=lambda *_: None, analysis_service=None, analyze=lambda run, **_: run(),
        )


def test_calendar_comparison_uses_the_exact_end_and_equal_progress_for_short_months():
    start = datetime(2025, 3, 30, 17, tzinfo=ZONE)
    end = datetime(2025, 4, 1, tzinfo=ZONE)
    _, week, month = comparison_windows((start, end))
    assert week[2] == (datetime(2025, 3, 31, tzinfo=ZONE), end)
    assert month[2] == (datetime(2025, 3, 1, tzinfo=ZONE), end)
    assert month[3] == (datetime(2025, 2, 1, tzinfo=ZONE), datetime(2025, 3, 1, tzinfo=ZONE))
    assert month[4][1] == datetime(2025, 3, 29, tzinfo=ZONE)

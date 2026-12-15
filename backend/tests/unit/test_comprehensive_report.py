from contextlib import nullcontext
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
from app.modules.reports.generation.comprehensive import _trend_labels, comparison_windows, prepare_report
from app.modules.reports.service import ReportService
from app.modules.welding import shift_readings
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
        first = device_id == "Cutter01"
        electricity = Decimal(0 if first else 5)
        gas = None if first else Decimal("7.25")
        return {"units": {"electricity": "kWh", "gas": "Nm³"},
                "records": [{"task_id": records[0].task_id, "electricity_consumption": electricity,
                             "electricity_data_status": "measured" if first else "estimated",
                             "gas_consumption": gas, "gas_data_status": "missing" if first else "interpolated"}],
                "summary": {"total_electricity_consumption": electricity, "electricity_record_count": 1,
                            "total_gas_consumption": gas, "gas_record_count": int(gas is not None)}}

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
            assert context["scope"]["brief_style"] == "diagnostic"
            patterns = next(fact["value"] for fact in context["facts"] if fact["id"] == "F022")
            assert f"{first.settings.device_name} 1 项：用时不足一分钟" in patterns
            assert f"{second.settings.device_name} 1 项：有用时但切割长度为零、用时不足一分钟" in patterns
            assert len(context["candidates"]) == 1
            brief = validate_brief({
                "headline": "发现待核查记录", "summary": "产出与用时记录需要复核。", "key_metric_ids": [],
                "findings": [{"candidate_id": "C_task_quality", "title": "短时任务涉及两台设备，零切割长度只出现在其中一台。",
                              "detail": "{{F020}}。"}],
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
    assert report["trend"]["labels"] == [
        "17:00–19:00", "19:00–21:00", "21:00–23:00", "23:00–01:00",
        "01:00–03:00", "03:00–05:00", "05:00–07:00",
    ]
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
    assert 'title="实测边界读数差值">0.000</td>' in rendered
    assert 'title="缺少有效边界读数">—</td>' in rendered
    assert 'title="边界读数不完整，按有效时段的平均用量补齐">5.000</td>' in rendered
    assert 'title="根据相邻实测读数插值">7.250</td>' in rendered
    assert "估算" not in rendered
    assert '<th>完工时间</th>' in rendered and "发生时间" not in rendered
    assert 'class="sc-delta sc-favorable">▲ +100.0%</strong>' in rendered
    assert 'class="sc-delta sc-unfavorable">▼ -100.0%</strong>' in rendered
    assert "对比 2025-11-23 17:00 至 2025-11-24 07:00" in rendered
    assert '<td title="Cutter01.gen">Cutter01.gen</td>' in rendered
    assert "<dialog" not in rendered
    assert '<th scope="col">工程号</th><th scope="col">船号</th><th scope="col">工段</th>' in rendered
    assert rendered.count("切割长度同期对比") == len(cards)
    assert rendered.index("切割长度同期对比") < rendered.index(f'aria-label="{first.settings.device_name}任务明细"') < rendered.index("<h3>本期设备分析</h3>")
    assert rendered.count("<h3>本期设备分析</h3>") == len(cards)
    assert '电耗覆盖 <strong>1/1</strong> 项，气耗覆盖 <strong>0/1</strong> 项。' in rendered
    assert '电耗覆盖 <strong>1/1</strong> 项，气耗覆盖 <strong>1/1</strong> 项。' in rendered
    assert "任务编号" not in rendered and "shared-id" not in rendered
    assert 'class="sc-analysis-grid"' in rendered
    assert all(heading in rendered for heading in ("主要发现", "影响评估", "处理建议"))
    assert "短时任务涉及两台设备，零切割长度只出现在其中一台。" in rendered
    assert "产出与用时记录需要复核。" in rendered and "查验程序和任务时间。" in rendered
    assert "分析依据" not in rendered
    assert "负荷率" not in rendered and "设备产出对比" not in rendered
    assert 'class="sc-task-pagination"' not in rendered
    first_task = cards[0]["tasks"][0]
    invalid_length = {**first_task, "task": replace(first_task["task"], groove_length=Decimal("-1.2"))}
    day, week, month = cards[0]["comparisons"]
    neutral_day = {**day, "changes": {"cut_length_m": "-19.9%"}}
    threshold_week = {**week, "changes": {"cut_length_m": "+20.0%"}}
    multi_page = {**cards[0], "task_count": 11, "tasks": [invalid_length, *cards[0]["tasks"] * 10],
                  "comparisons": [neutral_day, threshold_week, month]}
    rendered = template.render(report={**report, "devices": [multi_page, cards[1]]},
                               demo_mode=False, echarts_source="")
    assert rendered.count('class="sc-task-pagination"') == 1
    assert '第 <span>1</span> / 2 页' in rendered
    assert rendered.count("<tbody hidden>") == 1
    assert 'class="sc-delta">▼ -19.9%</strong>' in rendered
    assert 'class="sc-delta sc-favorable">▲ +20.0%</strong>' in rendered
    assert 'title="原始值 -1.20 米，未计入长度汇总">—</td>' in rendered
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
    day, week, month = comparison_windows((start, end))
    assert day[0] == "时段对比"
    assert week[2] == (datetime(2025, 3, 31, tzinfo=ZONE), end)
    assert month[2] == (datetime(2025, 3, 1, tzinfo=ZONE), end)
    assert month[3] == (datetime(2025, 2, 1, tzinfo=ZONE), datetime(2025, 3, 1, tzinfo=ZONE))
    assert month[4][1] == datetime(2025, 3, 29, tzinfo=ZONE)
    assert month[1] == "较上月同等时长"


def test_trend_labels_clip_the_last_bucket_to_the_query_end():
    partial_end = END - timedelta(minutes=35)
    assert _trend_labels((START, partial_end), timedelta(hours=2))[-1] == "05:00–06:25"
    multi_day_end = START + timedelta(hours=26, minutes=45)
    labels = _trend_labels((START, multi_day_end), timedelta(hours=4))
    assert labels[0] == "11-24 17:00–11-24 21:00"
    assert labels[-1] == "11-25 17:00–11-25 19:45"


def test_production_layout_reconciles_welding_summary_trend_details_and_analysis(tmp_path):
    cut = _device("Cutter01", tmp_path, "20", START, [])
    parameters = {
        "query_start": START.isoformat(), "query_end": END.isoformat(), "comprehensive_timezone": ZONE.key,
        "production_layout": True, "comprehensive_welding": [{"id": "welding", "source": "weld-source"}],
        "comprehensive_devices": [{"id": "Cutter01", "source": cut.settings.source_fingerprint,
                                   "machine": cut.settings.report_machine_no, "timezone": ZONE.key}],
    }
    job = {"report_id": "production", "report_type": "workshop", "report_date": END.date().isoformat(),
           "period_start": START.date().isoformat(), "period_end": END.date().isoformat(),
           "parameters_json": json.dumps(parameters)}
    bounds_today = ("2025-11-24 17:00:00", "2025-11-25 07:00:00")
    jobs = [
        {"id": 101, "weld_task_serial_number": "W101", "serial_number": "P101", "project_no": "P",
         "start_time": "2025-11-24 17:00:00", "end_time": "2025-11-24 17:06:00", "weld_lenght": 1200,
         "used_time": 360, "stations": [{"device_no": 0, "robot_no": 1}]},
        {"id": 102, "weld_task_serial_number": "W102", "serial_number": None, "project_no": None,
         "start_time": "2025-11-25 03:00:00", "end_time": "2025-11-25 03:06:00", "weld_lenght": 800,
         "used_time": 360, "stations": [{"device_no": 0, "robot_no": 1}]},
    ]

    def summary(session, query, *, bounds):
        return {"job_count": 2, "involved_part_count": 1, "working_hours": Decimal("0.2"),
                "weld_length_m": Decimal(2 if bounds == bounds_today else 1)}

    def load_jobs(session, query, *, bounds, limit):
        assert bounds == bounds_today and limit == cut.settings.report_max_detail_rows + 1
        return jobs, 2

    def snapshot(key):
        captured = key.filters["at"][11:16]
        seconds = {"17:00": 36000, "00:00": 54000, "07:00": 14400}[captured]
        assert key.filters["closing"] == (captured == "00:00")
        return SimpleNamespace(payload={"counters": {"0": {"seconds": seconds}}})

    weld = SimpleNamespace(
        settings=SimpleNamespace(device_id="welding", device_name="小组立焊接线", weld_db_timezone=ZONE.key),
        source_identity=lambda: "weld-source",
        snapshot_service=SimpleNamespace(repository=SimpleNamespace(get=snapshot)),
        repository=SimpleNamespace(client=SimpleNamespace(snapshot=nullcontext), device_nos=(0,),
                                   summary=summary, jobs=load_jobs, crosses_window_end=lambda *_: False),
    )
    analyses = {}
    versions = set()
    analysis_service = ReportAnalysisService(cut.settings, SimpleNamespace(database=None))

    def analyze_context(**options):
        context = options["context"]
        assert context["scope"]["analysis_focus"] == "production_comprehensive"
        assert context["scope"]["brief_style"] == "production_columns"
        visible = [fact for fact in context["facts"] if fact["id"].startswith("F1")]
        analyses[tuple(fact["label"] for fact in visible)] = visible
        version = options["source_data_version"]
        versions.add(version)
        findings = []
        actions = []
        if context["_references"].get("C_task_quality"):
            findings.append({"candidate_id": "C_task_quality", "title": "待复核记录",
                             "detail": "生产记录需复核。判断变化前应区分实际产出和记录偏差。"})
            actions = [{"candidate_id": "C_task_quality", "title": "先核对", "detail": "对照当班作业日志核对记录。"},
                       {"candidate_id": "C_task_quality", "title": "再复算", "detail": "确认修正后重算对应指标。"}]
        brief = validate_brief({"headline": "核对生产数据", "summary": "产出可能被低估。先确认记录是否完整。",
                                "key_metric_ids": [], "findings": findings, "actions": actions}, to_primitive(context))
        if any("焊接" in fact["label"] for fact in visible):
            assert any(ref["device_id"] == "welding" for item in brief["findings"] for ref in item["references"])
        return AnalysisResult(status="success", overview=brief["summary"], features="", alerts="", suggestions="",
                              brief=brief, data_version=version)

    analysis_service._analyze = analyze_context

    def analyze_facts(*args, **kwargs):
        return analysis_service.analyze_comprehensive.__wrapped__(analysis_service, *args, **kwargs)

    def prepare():
        return prepare_report(
            job, settings=cut.settings, devices={"Cutter01": cut}, welding_services={"welding": weld},
            analysis_service=SimpleNamespace(analyze_comprehensive=analyze_facts),
            ensure_active=lambda: None, update_status=lambda *_: None, analyze=lambda run, **_: run(),
        )

    report = prepare().report
    assert report["welding_summary"] == {"length": Decimal(2), "hours": Decimal("0.2"), "parts": 1,
                                         "waiting": Decimal("8.8")}
    actual = report["welding"][0]
    assert actual["trend_counts"] == [1, 0, 0, 0, 0, 1, 0]
    assert actual["trend_lengths"] == [1.2, 0, 0, 0, 0, 0.8, 0]
    assert actual["comparisons"][0]["changes"]["weld_length_m"] == "+100.0%"
    assert report["issue_count"] == 2
    assert report["review_counts"][-1] == {"name": "小组立焊接线 · 设备 0", "count": 1}
    assert "8.80 设备小时" in analyses[("小组立焊接线",)][0]["value"]
    assert (cut.settings.device_name, "小组立焊接线") in analyses
    assert versions == {report["data_version"]}

    template = ReportService(cut.settings).environment.get_template("production_comprehensive.html.j2")
    html = template.render(report=report, demo_mode=False, echarts_source="")
    assert html.count("AI 智能分析与建议") == 3
    assert 'data-production-device="welding"' in html and "焊接作业明细" in html
    assert html.index("焊接长度同期对比") < html.index("焊接作业明细") < html.rindex("AI 智能分析与建议")
    assert "W102" in html and "流水号无效" in html
    assert html.count("<h5>主要发现</h5>") == html.count("<h5>影响评估</h5>") == html.count("<h5>处理建议</h5>") == 3
    assert "生产记录需复核。" in html and "再复算" in html and "优先核查" not in html
    assert html.count('scope="col">序号') == 5
    assert "8.80 设备小时" in html and "焊接等待时长核对" not in html
    (tmp_path / "production-preview.html").write_text(html)

    weld.repository.crosses_window_end = lambda *_: True
    degraded = prepare().report
    assert degraded["welding_summary"]["waiting"] is None
    assert degraded["data_version"] != report["data_version"]


def test_shift_capture_preserves_boundary_counter_and_rejects_later_update(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (END + timedelta(seconds=5)).astimezone(tz)

    monkeypatch.setattr(shift_readings, "datetime", Clock)
    writes = []

    def read(session, day, device_no):
        assert day == END.date() and device_no is None
        return {
            0: {"dTime": "14400", "strUpdateTime": "2025-11-25 07:00:00"},
            1: {"dTime": "7201", "strUpdateTime": "2025-11-25 07:00:01"},
        }

    service = SimpleNamespace(
        settings=SimpleNamespace(device_id="welding", weld_db_timezone=ZONE.key),
        source_identity=lambda: "weld-source",
        snapshot_service=SimpleNamespace(repository=SimpleNamespace(get=lambda _: None, save=writes.append)),
        repository=SimpleNamespace(client=SimpleNamespace(snapshot=nullcontext), daily_power=read),
    )
    shift_readings.capture_shift_reading(service, END, closing=False)
    assert len(writes) == 1
    assert writes[0].data_as_of == END
    assert writes[0].payload["counters"] == {
        "0": {"seconds": 14400, "updated_at": "2025-11-25T07:00:00+08:00"},
    }


def test_day_shift_uses_both_counters_per_device():
    start = START.replace(hour=7)
    end = START
    readings = {
        start.isoformat(): {"0": {"seconds": 3600}, "1": {"seconds": 7200}},
        end.isoformat(): {"0": {"seconds": 18000}, "1": {"seconds": 21600}},
    }
    service = SimpleNamespace(
        settings=SimpleNamespace(device_id="welding", weld_db_timezone=ZONE.key),
        source_identity=lambda: "weld-source", repository=SimpleNamespace(device_nos=(0, 1)),
        snapshot_service=SimpleNamespace(repository=SimpleNamespace(
            get=lambda key: SimpleNamespace(payload={"counters": readings[key.filters["at"]]}),
        )),
    )
    assert shift_readings.shift_running_seconds(service, (start, end)) == {0: Decimal(14400), 1: Decimal(14400)}
    del readings[end.isoformat()]["1"]
    assert shift_readings.shift_running_seconds(service, (start, end)) is None

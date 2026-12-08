from app.modules.cutting.service import QueryService
from tests.line_fixtures import source_client
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import pytest
from tests.line_fixtures import cutting_settings, source_client
from app.modules.reports.repository import MetadataRepository
from app.modules.cutting.confirmations import ConfirmationRepository
from app.database.users import UserRepository
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.models.domain import ReportFilter
from app.modules.cutting.pipeline import ReportPipeline, ReportAnalysisPendingError
from tests.analysis_fakes import model_analysis


@pytest.mark.parametrize(("filter_name", "value", "expected"), [
    ("chinese_month", "2026-09-01", "2026年09月"),
    ("chinese_month", "2026-8", "2026年08月"),
    ("chinese_month", "2026-11", "2026年11月"),
    ("chinese_date", "2026-09-01", "2026年09月01日"),
    ("chinese_date", "2026-1-2", "2026年01月02日"),
    ("chinese_date", "2026-8", "2026年08月"),
    ("chinese_date", "2026-11-12", "2026年11月12日"),
    ("chinese_datetime", "2026-09-01T08:03:04+08:00", "2026年09月01日 08:03:04"),
    ("chinese_datetime", "2026-1-2 3:4:5", "2026年01月02日 03:04:05"),
    ("chinese_datetime", "2026-09-01 08:03", "2026年09月01日 08:03:00"),
    *[(name, None, "--") for name in ("chinese_month", "chinese_date", "chinese_datetime")],
])
def test_export_dates_use_two_digits(tmp_path: Path, filter_name: str, value, expected: str) -> None:
    from app.modules.reports.service import ReportService

    template = ReportService(cutting_settings(project_root=tmp_path)).environment.from_string("{{ value|" + filter_name + " }}")
    assert template.render(value=value) == expected


@pytest.mark.parametrize(
    ("report_type", "expected_title", "expected_chart"),
    [
        ("leadership", "切割生产领导月报", "lp-daily-chart"),
        ("workshop", "切割生产车间日报", "length-chart"),
        ("equipment", "切割生产设备报表", "equipment-detail-chart"),
    ],
)
def test_demo_pipeline_generates_offline_report(state_database,
    tmp_path: Path,
    report_type: str,
    expected_title: str,
    expected_chart: str,
) -> None:
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir()
    (vendor_dir / "echarts.min.js").write_text(
        "window.echarts={init:function(){return {setOption:function(){},resize:function(){}}}};",
        encoding="utf-8",
    )
    test_settings = cutting_settings(
        project_root=tmp_path,
        demo_mode=True,
        data_source_mode="demo",
        llm_enabled=True,
        app_version="test",
    )
    test_settings.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    pipeline = ReportPipeline(test_settings, metadata, query_service=QueryService(test_settings, client=source_client(test_settings)))
    pipeline.analysis_service.llm.analyze_context = model_analysis
    now = datetime.now(ZoneInfo(test_settings.timezone)).isoformat(timespec="seconds")
    if report_type == "workshop":
        workshop = WorkshopReportRepository(state_database, scope_machine_no='Cutter01')
        confirmations = ConfirmationRepository(state_database, scope_machine_no='Cutter01')
        users = UserRepository(state_database)
        user = users.bootstrap_admin(
            username="tester",
            display_name="测试工人",
            password="safe-password",
            now=now,
        )
        bundle = pipeline.query_service.fetch_report_data(
            ReportFilter(report_date=date(2026, 8, 18))
        )
        daily_report = workshop.create_daily_report(
            report_date="2026-08-18",
            source_mode="demo",
            records=bundle.workshop_records,
            user=user,
            now=now,
        )
        confirmations.confirm_task(
            task_id="20260818-001",
            report_id=daily_report["report_id"],
            user=user,
            now=now,
        )
    metadata.create_job(
        report_id="rpt_test",
        report_date="2026-08-18",
        project_code="A001",
        ship_no=None,
        request_id="req_test",
        created_at=now,
        report_type=report_type,
        parameters={"chart_type": "area"},
    )
    job = metadata.claim_next_job(now)
    assert job is not None

    pipeline.run(job)

    completed = metadata.get_job("rpt_test")
    assert completed is not None
    assert completed["status"] == "completed"
    report_path = test_settings.reports_dir / completed["relative_path"]
    html = report_path.read_text(encoding="utf-8")
    assert "演示数据 · 非生产统计" in html
    assert completed["filename"].startswith("演示数据_")
    assert expected_title in html
    assert expected_chart in html
    assert "报告结束" in html
    assert "window.echarts" in html
    assert "window.__REPORT_READY__ = true" in html
    assert "report-printing" in html
    assert "切割生产智能产报系统" in html
    assert "报告编号：" in html
    assert "版本：test" in html
    assert '"areaStyle"' in html
    assert "大模型分析" in html
    assert "模拟大模型分析" not in html
    if report_type == 'leadership':
        assert "分析边界与待核实事项" in html
    assert "本期生产记录已整理" in html
    assert "分析依据" in html
    analysis_metric = {"leadership": "坡口长度", "workshop": "工人确认率", "equipment": "仪表电耗"}
    assert analysis_metric[report_type] in html
    assert "2026年08月18日" in html
    if report_type in {"workshop", "equipment"}:
        assert 'class="screen-only"' in html
        assert "window.prepareIndustrialReport()" in html
    if report_type == "workshop":
        assert "工程号" in html
        assert "船名" in html
        assert "✓ 测试工人" in html
        assert "时间" in html
        assert "待确认" in html
    if report_type == "equipment":
        assert "任务开始" in html
        assert "任务结束" not in html
        assert "数据状态" not in html
        assert "完整全天" not in html
        assert "采样规则切换" not in html
        assert "边界非采样时刻" not in html
        assert "气耗" in html
        assert "电耗" in html
        assert "月度每日能耗汇总" in html
        assert "equipment-month-chart" in html
        assert "≈" not in html
        assert "稳定模拟数据" not in html
        assert "CUT-01" not in html
        assert "设备数量" not in html
        assert "切割长度</small>" not in html
    assert completed["task_count"] > 0


def test_pipeline_waits_without_publishing_when_no_analysis_cache_exists(state_database, tmp_path: Path) -> None:
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir()
    (vendor_dir / "echarts.min.js").write_text(
        "window.echarts={init:function(){return {setOption:function(){},resize:function(){}}}};",
        encoding="utf-8",
    )
    test_settings = cutting_settings(
        project_root=tmp_path,
        demo_mode=True,
        data_source_mode="demo",
        llm_enabled=False,
        app_version="test",
    )
    test_settings.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    pipeline = ReportPipeline(test_settings, metadata, query_service=QueryService(test_settings, client=source_client(test_settings)))
    now = datetime.now(ZoneInfo(test_settings.timezone)).isoformat(timespec="seconds")
    metadata.create_job(
        report_id="rpt_ai_unavailable",
        report_date="2026-08-18",
        project_code=None,
        ship_no=None,
        request_id="req_ai_unavailable",
        created_at=now,
        report_type="leadership",
    )
    job = metadata.claim_next_job(now)
    assert job is not None

    with pytest.raises(ReportAnalysisPendingError):
        pipeline.run(job)
    metadata.defer_analysis(job['report_id'], '等待启用模型')
    waiting = metadata.get_job(job['report_id'])
    assert waiting['status'] == 'pending' and waiting['ai_status'] == 'waiting'
    assert waiting['relative_path'] is None
    assert metadata.claim_next_job(now) is None


@pytest.mark.parametrize("report_type", ["leadership", "equipment"])
def test_range_export_keeps_the_recent_twelve_month_summary(state_database,
    tmp_path: Path,
    report_type: str,
) -> None:
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir()
    (vendor_dir / "echarts.min.js").write_text(
        "window.echarts={init:function(){return {setOption:function(){},resize:function(){}}}};",
        encoding="utf-8",
    )
    test_settings = cutting_settings(
        project_root=tmp_path,
        demo_mode=True,
        data_source_mode="demo",
        llm_enabled=True,
        app_version="test",
    )
    test_settings.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    pipeline = ReportPipeline(test_settings, metadata, query_service=QueryService(test_settings, client=source_client(test_settings)))
    pipeline.analysis_service.llm.analyze_context = model_analysis
    now = datetime.now(ZoneInfo(test_settings.timezone)).isoformat(timespec="seconds")
    metadata.create_job(
        report_id=f"rpt_range_{report_type}",
        report_date="2026-08-17",
        period_start="2026-08-17",
        period_end="2026-08-18",
        project_code=None,
        ship_no=None,
        request_id="req_range",
        created_at=now,
        report_type=report_type,
        parameters={
            "chart_type": "bar_line",
            "summary_period_start": "2025-09-01",
            "summary_period_end": "2026-08-18",
        },
    )
    job = metadata.claim_next_job(now)
    assert job is not None

    pipeline.run(job)

    completed = metadata.get_job(f"rpt_range_{report_type}")
    assert completed is not None
    assert completed["status"] == "completed"
    html = (test_settings.reports_dir / completed["relative_path"]).read_text(
        encoding="utf-8"
    )
    assert "2026-08-17 至 2026-08-18" in html
    assert "2025年09月" in html
    if report_type == "leadership":
        assert "近 12 个月生产趋势" in html
    else:
        assert "近 12 个月月度能耗汇总" in html
        assert "<th>序号</th><th>月份</th>" in html
        assert "<td>1</td><td>2025年09月</td>" in html

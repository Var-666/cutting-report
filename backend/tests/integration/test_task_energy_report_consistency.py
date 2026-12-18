from dataclasses import asdict
from tests.report_pipeline_fixtures import rendered_reports
from tests.runtime_factories import make_device_runtime
from tests.web_fixtures import embedded_app, replace_database_services, request_for
from tests.energy_fixtures import GAS, ELECTRIC, START, END, configured, record, MeterStub
from app.modules.reports.generation.common import cutting_report_identity
from app.modules.cutting.service import QueryService
from tests.line_fixtures import source_client
from tests.line_fixtures import as_line_services
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
import pytest
from app.modules.energy.client import EnergyApiError
from app.modules.energy.periods import EnergyPeriodService
from app.modules.energy.tasks import EquipmentEnergyService
from app.modules.cutting.equipment import summarize_equipment
from tests.analysis_fakes import model_analysis


def test_failure_and_disabled_api_never_fall_back_to_mock():
    source = record(gas_consumption=Decimal("999"), electricity_consumption=Decimal("999"))
    for cfg, stub in [(configured(), MeterStub(error=EnergyApiError("内网不可达"))), (configured(energy_api_enabled=False), MeterStub())]:
        result = EquipmentEnergyService(cfg, stub).enrich([source])
        assert result.mode == "unavailable"
        assert result.source_failed is cfg.energy_api_enabled
        assert result.records[0].gas_consumption is None
        assert result.records[0].electricity_consumption is None
        assert summarize_equipment(result.records)["total_gas_consumption"] is None


def test_demo_is_explicit_and_never_reads_real_meters():
    stub = MeterStub()
    result = EquipmentEnergyService(configured(data_source_mode="demo"), stub).enrich([record()])
    assert result.mode == "mock"
    assert result.records[0].gas_data_status == "mock"
    assert not stub.calls


@pytest.mark.parametrize("changes", [{"energy_electricity_parameter_ids": (ELECTRIC[0], ELECTRIC[0])}, {"energy_gas_factor": "NaN"}, {"energy_electricity_factor": "0"}, {"energy_max_gap_seconds": 0}, {"energy_gas_parameter_id": "bad"}])
def test_invalid_config_fails_closed(changes):
    stub = MeterStub()
    result = EquipmentEnergyService(configured(**changes), stub).enrich([record()])
    assert result.mode == "unavailable"
    assert not stub.calls


def test_task_energy_logs_which_electric_meter_lacks_samples_without_fabricating_total(caplog):
    start = datetime(2026, 11, 18, 2, 39, 31)
    end = datetime(2026, 11, 18, 2, 52, 55)
    stamps = (datetime(2026, 11, 18, 2, 41), datetime(2026, 11, 18, 2, 50))
    rows = [
        {"MfId": meter, "Mt": stamp.isoformat(), "Mv": 100 + minute * 9}
        for meter in (GAS, *ELECTRIC)
        for minute, stamp in enumerate(stamps)
        if meter != ELECTRIC[-1] or minute == 0
    ]
    cfg = configured(energy_sampling_change_at="2026-09-04")
    service = EnergyPeriodService(cfg, SimpleNamespace(), client=MeterStub(rows))
    with caplog.at_level("INFO", logger="app.services.energy_period_service"):
        result = service.get_task_day(start.date(), [record(production_time=start, production_end_time=end)])

    assert result["records"][0].electricity_consumption is None
    assert result["records"][0].gas_consumption == Decimal("13.4")
    assert result["warning"] == ""
    assert "task_energy_incomplete" in caplog.text and "electricity_missing=1 gas_missing=0" in caplog.text
    assert "'electricity_meters': [('estimated', 2), ('estimated', 2), ('missing', 1)]" in caplog.text
    assert "2026-11-18T02:39:31" in caplog.text and "2026-11-18T02:52:55" in caplog.text
    assert cfg.energy_api_password not in caplog.text and ELECTRIC[-1] not in caplog.text


def test_unified_device_page_export_and_analysis_share_meter_values(state_database, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.modules.cutting.analysis_routes import AnalysisRequest, analyze_report
    from app.modules.energy.routes import get_task_energy_day
    from app.modules.reports.repository import MetadataRepository
    from app.modules.cutting.pipeline import ReportPipeline
    from app.modules.reports.analysis.service import (
        analysis_table_source_version,
        combined_analysis_source_version,
    )

    cfg = configured(project_root=tmp_path, llm_enabled=True, report_data_cache_seconds=0)
    cfg.ensure_runtime_dirs()
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    (vendor / "echarts.min.js").write_text("window.echarts={};", encoding="utf-8")
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    pipeline = ReportPipeline(cfg, metadata, query_service=QueryService(cfg, client=source_client(cfg)))
    pipeline.analysis_service.llm.analyze_context = model_analysis
    pipeline.energy_period_service.client = MeterStub()
    rows = [record()]
    task_queries = []

    def fetch(sql, parameters):
        _, start, end, *_ = parameters
        if len(parameters) == 7:
            task_queries.append((start, end))
            return [dict(asdict(rows[0]), source_updated_at=END)] if start <= END < end else []
        if isinstance(start, datetime):
            return [dict(bucket_start=START.replace(hour=0), task_count=1, cut_length_m=100,
                         groove_length_m=0, work_time_seconds=30)] if start <= END < end else []
        return [dict(report_date=START.date(), equipment_id='Cutter01', task_count=1,
                     work_time_seconds=30)] if start <= START.date() < end else []

    monkeypatch.setattr(pipeline.query_service.repository.client, 'fetch_all', fetch)
    app = embedded_app(cfg)
    device = make_device_runtime(settings=cfg, pipeline=pipeline, report_analysis_service=pipeline.analysis_service,
        report_provider=SimpleNamespace(snapshot_service=None))
    replace_database_services(app, lines=as_line_services({'Cutter01': device}))
    request = request_for(app, params={'device_id': 'Cutter01'})

    page = get_task_energy_day(request=request, report_date=START.date(), refresh=True)["data"]
    assert page["energy_coverage_percent"] == 100
    assert page["summary"]["energy_data_mode"] == "metered"
    assert page["summary"]["total_gas_consumption"] == 2
    assert page["summary"]["total_electricity_consumption"] == 18
    assert page["units"] == {"gas": "Nm³", "electricity": "kWh"}
    summary_rows = pipeline.energy_period_service.get_monthly_range(
        date(2025, 9, 1), START.date()
    )["rows"]
    visible_version = combined_analysis_source_version(
        page["analysis_source_version"],
        analysis_table_source_version(summary_rows),
    )
    analysis_response = analyze_report(
        AnalysisRequest(
            report_type="equipment",
            report_date=START.date(),
            data_version=visible_version,
        ),
        request,
    )
    assert analysis_response["data"]["data_version"] == visible_version
    page_analysis_facts = {
        fact["id"]: fact["value"] for fact in analysis_response["data"]["facts"]
    }
    assert Decimal(page_analysis_facts["F003"].split()[0]) == 2
    assert Decimal(page_analysis_facts["F004"].split()[0]) == 18
    assert page_analysis_facts["F006"] == "0 项"
    assert page_analysis_facts["F011"] == page_analysis_facts["F012"] == "100.0%"
    task_queries.clear()
    ranged = analyze_report(AnalysisRequest(
        report_type="equipment", report_date=START.date(), period_start=START.date(),
        period_end=START.date(), data_version=visible_version,
    ), request)
    assert ranged["data"]["data_version"] == visible_version
    assert sum(start <= END < end for start, end in task_queries) == 1

    rendered = rendered_reports(pipeline)
    now = datetime.now().isoformat()
    metadata.create_job(report_id="energy_test", report_date=START.date().isoformat(),
        parameters={"source_fingerprint": cutting_report_identity(pipeline.settings)},
        project_code=None, ship_no=None, request_id="test", created_at=now, report_type="equipment")
    pipeline.run(metadata.claim_next_job(now))
    report = rendered[0]
    assert report["analysis"]["data_version"] == combined_analysis_source_version(
        page["analysis_source_version"], analysis_table_source_version(report["energy_month"]["rows"]))
    assert metadata.get_analysis_source_version(
        report_type="equipment", report_date=START.date().isoformat()
    )["data_version"] == visible_version
    assert report["equipment_summary"] == page["summary"]
    assert report["equipment_records"] == page["records"]
    assert report["charts"]["equipment_detail"]["series"][0]["data"] == [18]
    assert report["charts"]["equipment_detail"]["series"][1]["data"] == [2]
    job = metadata.get_job("energy_test")
    html = (cfg.reports_dir / job["relative_path"]).read_text(encoding="utf-8")
    assert "稳定模拟数据" not in html
    assert "已匹配 1/1 项" in html
    assert "<th>电耗（kWh）</th><th>气耗（Nm³）</th>" in html
    assert "<td>18.0</td><td>2.0</td>" in html
    assert "月度每日能耗汇总" in html
    assert "<th>任务数</th><th>切割时长</th>" in html
    assert "<th>汇总</th><th>1</th><th>00:00:30</th>" in html
    assert "当日任务汇总" not in html
    assert "当月汇总</th>" not in html
    assert "≈" not in html
    analysis = pipeline.analysis_service.analyze_equipment(START.date().isoformat(),
        [replace(rows[0], gas_consumption=Decimal("2"), electricity_consumption=Decimal("18"))],
        equipment_summary=page["summary"], energy_units=page["units"])
    facts = {fact["id"]: fact["value"] for fact in analysis.facts}
    assert Decimal(facts["F003"].split()[0]) == 2
    assert "Nm³" in facts["F003"]
    assert Decimal(facts["F004"].split()[0]) == 18
    assert "kWh" in facts["F004"]
    assert facts["F003"] == "2.0 Nm³"
    assert facts["F004"] == "18.0 kWh"
    assert "（" not in facts["F003"] + facts["F004"]
    assert analysis.mode == "model"


def test_same_day_range_reuses_task_meter_scope_and_interpolation(state_database, tmp_path, monkeypatch):
    from app.modules.reports.repository import MetadataRepository
    from app.modules.cutting.pipeline import ReportPipeline
    from app.modules.reports.analysis.service import equipment_analysis_source_version

    cfg = replace(configured(
        energy_equipment_ids=(),
        energy_report_equipment_ids=("Cutter01",),
    ), project_root=tmp_path)
    cfg.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    pipeline = ReportPipeline(cfg, metadata, query_service=QueryService(cfg, client=source_client(cfg)))
    meter = MeterStub()
    pipeline.energy_period_service.client = meter
    selected = record(
        production_time=START + timedelta(seconds=30),
        production_end_time=START + timedelta(minutes=1, seconds=30),
    )
    rows = [selected, record("other", equipment_id="Cutter02")]
    monkeypatch.setattr(pipeline.query_service.repository.client, 'fetch_all',
                        lambda *_: [dict(asdict(row), source_updated_at=END) for row in rows])

    daily = pipeline.energy_period_service.get_task_day(START.date(), rows)
    selected_range = pipeline.range_service.equipment(START.date(), START.date())
    task_report = selected_range["task_report"]
    period_report = selected_range["period_report"]

    assert task_report["records"] == daily["records"]
    assert task_report["summary"] == daily["summary"]
    assert equipment_analysis_source_version(task_report) == equipment_analysis_source_version(daily)
    assert task_report["equipment_scope"] == daily["equipment_scope"] == ["Cutter01"]
    assert task_report["source_task_count"] == 2
    assert task_report["excluded_task_count"] == 1
    assert task_report["records"][0].gas_data_status == "interpolated"
    assert task_report["records"][0].electricity_data_status == "interpolated"
    assert period_report["summary"]["gas"]["status"] == "interpolated"
    assert period_report["summary"]["electricity"]["estimated_count"] == 1
    assert [call[0] for call in meter.calls] == [(GAS, *ELECTRIC)] * 2


def test_analysis_does_not_report_missing_energy_as_zero(state_database, tmp_path):
    from app.modules.reports.repository import MetadataRepository
    from app.modules.reports.analysis.service import ReportAnalysisService
    cfg = configured(project_root=tmp_path, llm_enabled=True)
    cfg.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    service = ReportAnalysisService(cfg, metadata)
    service.llm.analyze_context = model_analysis
    analysis = service.analyze_equipment(START.date().isoformat(), [record()])
    facts = {fact["id"]: fact["value"] for fact in analysis.facts}
    assert facts["F003"] == "缺失"
    assert facts["F004"] == "缺失"
    assert facts["F006"] == "1 项"
    assert "共 1 项待核查任务" in facts["F020"]

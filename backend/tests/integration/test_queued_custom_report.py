from app.modules.reports.generation.common import cutting_report_identity
from app.modules.cutting.service import QueryService
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tests.line_fixtures import cutting_settings, source_client
from tests.report_style_fixtures import SAVED_CUSTOM_TEMPLATE
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.custom import CustomReportService
from app.modules.cutting.pipeline import ReportPipeline


QUERY_PAYLOAD = {
    "code": "daily_output",
    "name": "每日产量查询",
    "description": "按日期查询产量",
    "sql_text": """
        SELECT OP_DATE AS production_date, TASK_ID AS task_id,
               CUT_LENGTH AS cut_length
        FROM dbo.task
        WHERE OP_DATE >= :period_start AND OP_DATE < :period_end AND MACHINE_NO = :machine_no
    """,
    "columns": [
        {"field": "production_date", "label": "日期", "type": "date", "unit": ""},
        {"field": "task_id", "label": "任务号", "type": "text", "unit": ""},
        {"field": "cut_length", "label": "切割长度", "type": "number", "unit": "米"},
    ],
    "enabled": True,
}


def test_custom_query_named_parameters_are_compiled_safely(tmp_path: Path) -> None:
    service = CustomReportService(
        cutting_settings(project_root=tmp_path, data_source_mode="sqlserver")
    , client=source_client(cutting_settings(project_root=tmp_path, data_source_mode="sqlserver")))
    sql, values = service._compile(
        QUERY_PAYLOAD["sql_text"],
        report_date=datetime(2026, 8, 18).date(),
        period_type="day",
        project_code=None,
        ship_no=None,
        parameters={},
    )

    assert ":period_start" not in sql
    assert sql.count("?") == 3
    assert [value.isoformat() for value in values[:2]] == ["2026-08-18", "2026-08-19"]
    assert values[2] == "Cutter01"


@pytest.mark.parametrize("detail_limit", [2, 1000])
def test_queued_custom_report_completes_using_saved_definition(state_database, tmp_path: Path, detail_limit: int) -> None:
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir()
    (vendor_dir / "echarts.min.js").write_text(
        "window.echarts={init:function(){return {setOption:function(){},resize:function(){}}}};",
        encoding="utf-8",
    )
    settings = cutting_settings(
        project_root=tmp_path,
        data_source_mode="demo",
        app_version="test",
        report_max_detail_rows=detail_limit,
    )
    settings.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    definition_id = "def_daily_output"
    title = "每日产量自定义报表"
    now = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")
    visual = {
        "columns": ["production_date", "task_id", "cut_length"],
        "metrics": [{"field": "cut_length", "label": "总切割长度", "aggregation": "sum", "unit": "米"}],
        "chart": {"type": "bar", "category_field": "production_date",
                  "value_fields": ["cut_length"], "title": "每日切割长度"},
    }
    with state_database.connect() as connection:
        connection.execute(
            """INSERT INTO query_tasks (query_task_id, code, name, sql_text, columns_json, created_at, updated_at)
               VALUES ('q1', 'daily_output', '每日产量查询', %s, %s, %s, %s)""",
            (QUERY_PAYLOAD["sql_text"], json.dumps(QUERY_PAYLOAD["columns"]), now, now),
        )
        connection.execute(
            """INSERT INTO report_templates (template_id, code, name, config_json, created_at, updated_at)
               VALUES ('t1', 'classic_blue', '经典蓝色生产报表', %s, %s, %s)""",
            (json.dumps(SAVED_CUSTOM_TEMPLATE), now, now),
        )
        connection.execute(
            """INSERT INTO report_definitions (definition_id, code, name, query_task_id, template_id,
                                               visual_config_json, created_at, updated_at)
               VALUES (%s, 'daily_output_report', %s, 'q1', 't1', %s, %s, %s)""",
            (definition_id, title, json.dumps(visual), now, now),
        )
    metadata.create_job(
        parameters={"source_fingerprint": cutting_report_identity(settings)},
        report_id="rpt_custom_test",
        report_date="2026-08-18",
        project_code=None,
        ship_no=None,
        request_id="req_custom",
        created_at=now,
        report_type="custom",
        definition_id=definition_id,
        report_title=title,
    )
    job = metadata.claim_next_job(now)
    assert job is not None

    ReportPipeline(settings, metadata, query_service=QueryService(settings, client=source_client(settings))).run(job)

    completed = metadata.get_job("rpt_custom_test")
    assert completed["status"] == "completed"
    assert completed["task_count"] == 10
    html = (settings.reports_dir / completed["relative_path"]).read_text(encoding="utf-8")
    assert "演示数据 · 非生产统计" in html
    assert completed["filename"].startswith("演示数据_")
    if detail_limit == 2:
        assert "查询共 10 行 · 显示 2 行" in html
    assert "每日产量自定义报表" in html
    assert "每日切割长度" in html
    assert 'id="custom-chart"' in html
    assert "报告结束" in html
    assert "@page { size:auto; margin:0;" in html
    assert "window.__REPORT_READY__ = true" in html
    assert "report-printing" in html
    assert 'class="screen-only"' in html
    assert 'window.prepareIndustrialReport()' in html

from app.modules.reports.generation.common import cutting_report_identity
from app.modules.cutting.service import QueryService
from app.database.users import UserRepository
from app.models.domain import ReportFilter
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo
import pytest
from tests.line_fixtures import cutting_settings, source_client
from app.modules.reports.repository import MetadataRepository
from app.modules.cutting.pipeline import ReportPipeline
from tests.analysis_fakes import model_analysis


def rendered_reports(pipeline):
    """Collect the inputs Jinja receives while the real template and archive run normally."""
    from jinja2.runtime import Context
    reports = []

    class ReportContext(Context):
        def __init__(self, environment, parent, name, blocks, globals=None):
            super().__init__(environment, parent, name, blocks, globals)
            if 'report' in parent and 'echarts_source' in parent:
                if not reports or reports[-1] is not parent['report']:
                    reports.append(parent['report'])

    pipeline.report_service.environment.context_class = ReportContext
    return reports


@pytest.fixture
def report_flow(state_database, tmp_path, monkeypatch):
    """Use SQL Server result fixtures and real HTML to protect period/format semantics."""
    source_rows = []
    for task_id, stamp, machine, status in (
        (1, date(2023, 2, 28), "Cutter01", 2),
        (2, date(2024, 1, 31), "Cutter01", 2),
        (3, date(2024, 2, 1), "Cutter01", 2),
        (4, date(2024, 2, 29), "Cutter01", 2),
        (5, date(2024, 3, 1), "Cutter01", 2),
        (6, date(2024, 2, 29), "Cutter02", 2),
        (7, date(2024, 2, 29), "Cutter01", 1),
    ):
        # The Feb 1 task started the previous day; its end time owns the report day.
        start = datetime(2024, 1, 31, 23, 50) if task_id == 3 else datetime.combine(stamp, datetime.min.time())
        end = datetime.combine(stamp, datetime.min.time()).replace(hour=1)
        source_rows.append(dict(task_id=task_id, project_code="PJT-A", ship_no="PJT-A",
                                equipment_id=machine, status=status, production_date=stamp,
                                production_time=start, production_end_time=end, source_updated_at=end,
                                work_time=Decimal("3600"), cut_length=Decimal("1.2"),
                                groove_length=Decimal("0.2"), program_no="P-01", remark=None,
                                segment_name="S-01"))
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir()
    (vendor_dir / "echarts.min.js").write_text("window.echarts={};")
    settings = cutting_settings(project_root=tmp_path, data_source_mode="sqlserver",
                        report_machine_no="Cutter01",
                        energy_report_equipment_ids=("Cutter01",), energy_api_enabled=False,
                        llm_enabled=True, app_version="test")
    settings.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    pipeline = ReportPipeline(settings, metadata, query_service=QueryService(settings, client=source_client(settings)))

    def selected_rows(parameters):
        machine, start, end = parameters[:3]
        assert machine == "Cutter01"
        start = start.date() if isinstance(start, datetime) else start
        end = end.date() if isinstance(end, datetime) else end
        return [row for row in source_rows if row["equipment_id"] == machine and row["status"] == 2
                and start <= row["production_date"] < end]

    def fetch_all(sql, parameters):
        assert "[dbo].[task]" in sql
        if 'GROUP BY bucket_start' in sql:
            machine, start, end = parameters
            buckets = {}
            for row in source_rows:
                completed = row['production_end_time']
                if row['equipment_id'] != machine or row['status'] != 2 or not start <= completed < end:
                    continue
                bucket = completed.replace(hour=17 if completed.hour >= 17 else 0, minute=0, second=0)
                totals = buckets.setdefault(bucket, dict(bucket_start=bucket, task_count=0,
                    cut_length_m=0, groove_length_m=0, work_time_seconds=0))
                totals['task_count'] += 1
                totals['cut_length_m'] += row['cut_length']
                totals['groove_length_m'] += row['groove_length']
                totals['work_time_seconds'] += row['work_time']
            return list(buckets.values())
        rows = selected_rows(parameters)
        if "GROUP BY source.production_date, source.equipment_id" in sql:
            return [dict(report_date=row["production_date"], equipment_id=row["equipment_id"],
                         task_count=1, work_time_seconds=row["work_time"]) for row in rows]
        return rows

    def fetch_result_sets(sql, parameters):
        assert "#filtered_tasks" in sql
        rows = selected_rows(parameters)
        daily = []
        for stamp in sorted({row["production_date"] for row in rows}):
            tasks = [row for row in rows if row["production_date"] == stamp]
            daily.append(dict(period_start=stamp, task_count=len(tasks),
                              cut_length_m=sum(row["cut_length"] for row in tasks),
                              groove_length_m=sum(row["groove_length"] for row in tasks),
                              work_time_seconds=sum(row["work_time"] for row in tasks), remark_count=0))
        projects = []
        for month in sorted({row["production_date"].replace(day=1) for row in rows}):
            tasks = [row for row in rows if row["production_date"].replace(day=1) == month]
            projects.append(dict(period_start=month, project_name="PJT-A", task_count=len(tasks),
                                 cut_length_m=sum(row["cut_length"] for row in tasks),
                                 work_time_seconds=sum(row["work_time"] for row in tasks)))
        return [daily, projects]

    monkeypatch.setattr(pipeline.query_service.repository.client, "fetch_all", fetch_all)
    monkeypatch.setattr(pipeline.leadership_service.repository.client, "fetch_result_sets", fetch_result_sets)
    reports = rendered_reports(pipeline)
    analyses = []

    def model(kind, context):
        analyses.append(context)
        return model_analysis(kind, context)

    pipeline.analysis_service.llm.analyze_context = model

    def run(report_id, report_type, report_date="2024-02-29", *, parameters=None, **kwargs):
        now = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")
        metadata.create_job(report_id=report_id, report_type=report_type, report_date=report_date,
                            project_code=None, ship_no=None, request_id=report_id, created_at=now,
                            parameters={**(parameters or {}), "source_fingerprint": cutting_report_identity(settings)}, **kwargs)
        job = metadata.claim_next_job(now)
        assert job is not None
        pipeline.run(job)
        completed = metadata.get_job(report_id)
        assert completed["status"] == "completed"
        assert completed["ai_status"] == "success"
        html = (settings.reports_dir / completed["relative_path"]).read_text()
        assert "报告结束" in html
        return reports[-1], html

    return pipeline, run, analyses


REPORT_DATE = date(2026, 8, 18)


def pipeline_job(state_database, tmp_path, report_type, interval, *, llm_enabled=True, source=None):
    settings = cutting_settings(project_root=tmp_path, data_source_mode="sqlserver" if source else "demo",
                        llm_enabled=llm_enabled)
    settings.ensure_runtime_dirs()
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir(exist_ok=True)
    (vendor_dir / "echarts.min.js").write_text("window.echarts={};")
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    pipeline = ReportPipeline(settings, metadata, query_service=QueryService(settings, client=source or source_client(settings)))
    now = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")
    if report_type == "workshop" and not interval:
        user = UserRepository(state_database).bootstrap_admin(
            username="tester", display_name="测试工人", password="safe-password", now=now,
        )
        records = pipeline.query_service.fetch_report_data(ReportFilter(report_date=REPORT_DATE))
        pipeline.workshop_repository.create_daily_report(
            report_date=REPORT_DATE.isoformat(), source_mode=settings.effective_data_source_mode, records=records.workshop_records,
            user=user, now=now, scope_machine_no=settings.report_machine_no,
        )
    metadata.create_job(
        parameters={"source_fingerprint": cutting_report_identity(settings)},
        report_id="ai-isolation", report_date=REPORT_DATE.isoformat(),
        project_code=None, ship_no=None, request_id="ai-isolation", created_at=now,
        report_type=report_type,
        period_start=REPORT_DATE.isoformat() if interval else None,
        period_end="2026-08-19" if interval else None,
    )
    return pipeline, metadata.claim_next_job(now)

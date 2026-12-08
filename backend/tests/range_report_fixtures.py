from tests.runtime_factories import make_device_runtime
from app.modules.cutting.reports import CuttingReportProvider
from app.config import Settings
from app.modules.cutting.service import QueryService
from tests.line_fixtures import source_client
from pathlib import Path
from types import SimpleNamespace
from tests.line_fixtures import cutting_settings
from app.modules.reports.repository import MetadataRepository
from app.modules.cutting.pipeline import ReportPipeline
from tests.analysis_fakes import model_analysis


def _pipeline(state_database, tmp_path: Path) -> tuple[Settings, MetadataRepository, ReportPipeline]:
    vendor_dir = tmp_path / "vendor"
    vendor_dir.mkdir()
    (vendor_dir / "echarts.min.js").write_text(
        "window.echarts={init:function(){return {setOption:function(){},resize:function(){}}}};",
        encoding="utf-8",
    )
    settings = cutting_settings(
        project_root=tmp_path,
        demo_mode=True,
        data_source_mode="demo",
        llm_enabled=True,
        app_version="test",
    )
    settings.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    pipeline = ReportPipeline(settings, metadata, query_service=QueryService(settings, client=source_client(settings)))
    pipeline.analysis_service.llm.analyze_context = model_analysis
    return settings, metadata, pipeline


def pipeline_device(pipeline):
    return make_device_runtime(settings=pipeline.settings, pipeline=pipeline,
        leadership_report_service=pipeline.leadership_service,
        report_analysis_service=pipeline.analysis_service, workshop=pipeline.workshop_repository,
        confirmations=pipeline.range_service.confirmations, report_provider=CuttingReportProvider(pipeline.leadership_service),
        leadership_refresh_worker=SimpleNamespace(is_refreshing=lambda _: False))

"""Deterministic model boundary for analysis service tests."""
from pathlib import Path
from types import SimpleNamespace

from app.modules.reports.analysis.service import (
    ReportAnalysisService,
)
from app.modules.reports.repository import MetadataRepository
from tests.analysis_fakes import model_analysis
from tests.line_fixtures import cutting_settings


def use_model_fixture(service, analyze):
    service.llm = SimpleNamespace(analyze_context=analyze)


def analysis_services(state_database, tmp_path: Path):
    settings = cutting_settings(
        project_root=tmp_path,
        demo_mode=True,
        data_source_mode="demo",
        llm_enabled=True,
    )
    settings.ensure_runtime_dirs()
    metadata = MetadataRepository(state_database, device_id='Cutter01')
    service = ReportAnalysisService(settings, metadata)
    use_model_fixture(service, model_analysis)
    return settings, service

from datetime import timedelta
from pathlib import Path
from tests.line_fixtures import cutting_settings, source_client
from app.modules.cutting.service import QueryService


def _service(tmp_path: Path) -> QueryService:
    cfg = cutting_settings(project_root=tmp_path, data_source_mode="sqlserver", report_data_cache_seconds=300)
    return QueryService(cfg, client=source_client(cfg))


CACHE_KINDS = ("summary", "workshop", "equipment")


def cache_rows(parameters, version):
    start = parameters[1]
    return [dict(task_id=f"task-{version}", production_date=start.date(), equipment_id="CUT-01",
                 project_code="P001", ship_no="S001", segment_name="S01",
                 source_updated_at=start + timedelta(seconds=version))]

from datetime import datetime, timedelta
from pathlib import Path
from tests.line_fixtures import cutting_settings, source_client
from app.models.domain import EquipmentRecord, QueryBundle
from app.modules.cutting.service import EquipmentQueryResult, QueryService


def _service(tmp_path: Path) -> QueryService:
    cfg = cutting_settings(project_root=tmp_path, data_source_mode="sqlserver", report_data_cache_seconds=300)
    return QueryService(cfg, client=source_client(cfg))


def _equipment_result(task_id: str) -> EquipmentQueryResult:
    return EquipmentQueryResult(
        records=[
            EquipmentRecord(
                task_id=task_id,
                equipment_id="CUT-01",
                project_code="P001",
                ship_no="P001",
                segment_name="S01",
                cut_length=None,
                work_time=None,
                gas_consumption=None,
                electricity_consumption=None,
            )
        ],
        data_updated_at=datetime(2026, 8, 25, 10, 0),
    )


CACHE_KINDS = ("summary", "workshop", "equipment")


def _cache_result(kind, version):
    if kind == "equipment":
        return _equipment_result(f"task-{version}")
    return QueryBundle([], [], [], datetime(2026, 8, 25) + timedelta(seconds=version))

from dataclasses import replace

from app.config import Settings, settings_for_line
from app.database.coordination import CoordinationRepository
from app.database.postgres import PostgresDatabase
from app.database.source_registry import DatabaseSourceRegistry
from app.database.sqlserver import SqlServerClient
from app.device_config import ProductionLineInstance
from app.modules.profile_cutting.analysis import ProfileCuttingAnalysis
from app.modules.profile_cutting.repository import ProfileCuttingRepository, ProfileCuttingSourceUnavailable
from app.modules.profile_cutting.service import ProfileCuttingService
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.modules.reports.snapshots import ReportSnapshotService
from app.runtime.production_lines import ProductionLineRuntime
from app.services.ship_name_service import ShipNameService


def build_profile_cutting_line(
    settings: Settings, line: ProductionLineInstance, sources: DatabaseSourceRegistry,
    _ship_names: ShipNameService | None, _previous: ProductionLineRuntime | None,
    *, database: PostgresDatabase, report_snapshots: ReportSnapshotRepository, coordination: CoordinationRepository | None,
) -> ProductionLineRuntime:
    configuration = replace(settings_for_line(settings, line, sources.fingerprint(line.source_key)), timezone=line.timezone)
    client = sources.client(line.source_key)
    if not isinstance(client, SqlServerClient):
        raise ValueError('型材切割须绑定 SQL Server')
    repository = ProfileCuttingRepository(client)
    metadata = MetadataRepository(database, device_id=line.id,
        analysis_scope=f'profile_cutting:{line.id}:{sources.connection_identity(line.source_key)}')
    snapshots = ReportSnapshotService(configuration, report_snapshots, coordination,
                                      unavailable_errors=(ProfileCuttingSourceUnavailable,))
    return ProductionLineRuntime(line, ProfileCuttingService(
        configuration, repository, ProfileCuttingAnalysis(configuration, metadata), snapshots,
    ))

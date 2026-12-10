"""Real, isolated service graph assembly. No role startup, recovery, background jobs or settings writes."""
from dataclasses import replace
from typing import Callable

from app.config import Settings
from app.database.coordination import CoordinationRepository
from app.database.definitions import DefinitionRepository
from app.database.downloads import DownloadRepository
from app.database.hr import HrRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.database.postgres import PostgresDatabase
from app.database.source_registry import DatabaseSourceRegistry
from app.database.sqlserver import SqlServerClient
from app.device_config import ProductionLineCatalog
from app.modules.auth.worker import WorkerAuthService
from app.modules.cutting.leadership_snapshots import LeadershipSnapshotRepository
from app.modules.cutting.runtime import build_cutting_line
from app.modules.dispatch.magic_box import MagicBoxConfigProvider
from app.modules.dispatch.magic_box_repository import MagicBoxConfigRepository
from app.modules.dispatch.repository import DispatchRepository
from app.modules.dispatch.service import CuttingDispatchService
from app.modules.pdm.repository import MockPdmRepository, PdmRepository, SqlServerPdmRepository
from app.modules.pdm.statistics import PDM_STATISTICS_SCOPE, PdmStatisticsService
from app.modules.pdm.statistics_repository import PdmStatisticsRepository
from app.modules.profile_cutting.runtime import build_profile_cutting_line
from app.modules.reports.pdf import PdfService
from app.modules.reports.provider import ProductionReportProvider
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.modules.welding.runtime import build_welding_line
from app.runtime.application import build_ship_names
from app.runtime.database import DATABASE_FIELDS, DatabaseServices
from app.services.file_download_service import FileDownloadService
from app.services.file_source import build_file_source


def build_configuration_services(database: PostgresDatabase) -> Callable[
        [DatabaseServices | None, Settings, ProductionLineCatalog, DatabaseSourceRegistry], DatabaseServices]:
    coordination = CoordinationRepository(database)
    snapshots = ReportSnapshotRepository(database)
    dispatches = DispatchRepository(database)
    downloads = DownloadRepository(database)

    def build(previous: DatabaseServices | None, settings: Settings, catalog: ProductionLineCatalog,
              sources: DatabaseSourceRegistry) -> DatabaseServices:
        if previous and all(getattr(previous.settings, key) == getattr(settings, key) for key in DATABASE_FIELDS):
            return replace(previous, settings=settings, database_sources=sources)

        def sql(key: str) -> SqlServerClient:
            client = sources.client(key)
            if not isinstance(client, SqlServerClient):
                raise ValueError('共享业务需要 SQL Server 数据源')
            return client

        pdf = PdfService(operation_timeout_seconds=settings.pdf_render_timeout_seconds,
                         coordination_path=settings.data_dir / '.coordination' / 'pdf-render.lock')
        names = build_ship_names(settings, sources)
        lines = {}
        for line in catalog.lines:
            old = previous.lines.get(line.id) if previous else None
            if old and old.config.type != line.type:
                old = None
            if line.type == 'cutting':
                lines[line.id] = build_cutting_line(settings, line, sources, names, old, database=database,
                    definitions=DefinitionRepository(database), leadership_snapshots=LeadershipSnapshotRepository(database),
                    pdf_service=pdf, report_snapshots=snapshots, coordination=coordination, initialize_alarm_state=False)
            else:
                builder = build_welding_line if line.type == 'welding' else build_profile_cutting_line
                lines[line.id] = builder(settings, line, sources, names, old, database=database,
                                         report_snapshots=snapshots, coordination=coordination)

        worker = WorkerAuthService(settings, repository=HrRepository(
            sql(settings.worker_source_key) if settings.worker_database_auth_enabled else None))
        published = PostgresPdmCatalogRepository(settings, database)
        pdm: PdmRepository
        shared: dict[str, ProductionReportProvider] = {}
        if settings.file_database_enabled:
            client = sql(settings.file_source_key)
            pdm = published if published.has_snapshot() else SqlServerPdmRepository(settings, client=client)
            shared[PDM_STATISTICS_SCOPE] = PdmStatisticsService(PdmStatisticsRepository(client), settings=settings,
                snapshots=snapshots, coordination=coordination, source_identity=sources.fingerprint(settings.file_source_key))
        else:
            pdm = published if published.has_snapshot() else MockPdmRepository()
        file_source = build_file_source(settings)
        files = FileDownloadService(settings, downloads, pdm, file_source)
        magic = MagicBoxConfigProvider(settings, repository=MagicBoxConfigRepository(
            sql(settings.dispatch_source_key) if settings.magic_box_enabled else None))
        dispatch = CuttingDispatchService(settings, pdm, dispatches, file_source, files, magic)
        return DatabaseServices(settings, catalog, lines, worker, files, dispatch, sources, shared)

    return build

"""Real, isolated service graph assembly. No role startup, recovery, background jobs or settings writes."""
from dataclasses import replace
from copy import copy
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
from app.modules.reports.cache_policy import REPORT_CACHE_FIELDS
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
            if previous and old and line == old.config:
                fields = tuple(REPORT_CACHE_FIELDS.values()) + ('llm_model',)
                if line.type == 'cutting':
                    fields += ('data_source_mode',)
                same_bm = (line.type != 'cutting' or
                           [c for c in sources.configs() if c.id == 'bm'] ==
                           [c for c in previous.database_sources.configs() if c.id == 'bm'])
                if (same_bm and sources.fingerprint(line.source_key) == previous.database_sources.fingerprint(line.source_key)
                        and all(getattr(settings, key) == getattr(previous.settings, key) for key in fields)):
                    lines[line.id] = old
                    continue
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

        def same_binding(source: str, switch: str) -> bool:
            if previous is None:
                return False
            key = getattr(settings, source)
            return (key == getattr(previous.settings, source) and getattr(settings, switch) == getattr(previous.settings, switch)
                    and (not key or sources.get(key) == previous.database_sources.get(key)))

        worker = (previous.worker_auth if previous and same_binding('worker_source_key', 'worker_database_auth_enabled')
                  else WorkerAuthService(settings, repository=HrRepository(
                      sql(settings.worker_source_key) if settings.worker_database_auth_enabled else None)))
        shared: dict[str, ProductionReportProvider] = {}
        if settings.file_database_enabled:
            client = sql(settings.file_source_key)
            shared[PDM_STATISTICS_SCOPE] = PdmStatisticsService(PdmStatisticsRepository(client), settings=settings,
                snapshots=snapshots, coordination=coordination, source_identity=sources.fingerprint(settings.file_source_key))
        file_source = build_file_source(settings)
        if previous and same_binding('file_source_key', 'file_database_enabled'):
            files = previous.file_downloads
        else:
            published = PostgresPdmCatalogRepository(settings, database)
            pdm: PdmRepository
            if published.has_snapshot():
                pdm = published
            elif settings.file_database_enabled:
                pdm = SqlServerPdmRepository(settings, client=sql(settings.file_source_key))
            else:
                pdm = MockPdmRepository()
            if previous:
                files = copy(previous.file_downloads)
                files.settings = settings
                files.pdm = pdm
            else:
                files = FileDownloadService(settings, downloads, pdm, file_source)
        if previous and files is previous.file_downloads and same_binding('dispatch_source_key', 'magic_box_enabled'):
            dispatch = previous.cutting_dispatch
        else:
            magic = MagicBoxConfigProvider(settings, repository=MagicBoxConfigRepository(
                sql(settings.dispatch_source_key) if settings.magic_box_enabled else None))
            dispatch = CuttingDispatchService(settings, files.pdm, dispatches, file_source, files, magic)
        return DatabaseServices(settings, catalog, lines, worker, files, dispatch, sources, shared)

    return build

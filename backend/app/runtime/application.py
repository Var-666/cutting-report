from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from collections.abc import Callable
from time import monotonic
from threading import Thread


from app.config import Settings
from app.database.business_configuration import BusinessConfigurationRepository
from app.deployment_configuration import DeploymentConfiguration
from app.runtime.configuration import read_verified_snapshot
from app.runtime.configuration_operations import PublishedAutomation, PublishedDatabase
from app.runtime.configuration_runtime import ConfigurationRuntime
from app.services.business_configuration_writer import BusinessConfigurationWriter
from app.modules.reports.repository import MetadataRepository
from app.database.llm_usage import LlmUsageRepository
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.modules.automation.repository import AutomationRepository
from app.modules.dispatch.repository import DispatchRepository
from app.database.downloads import DownloadRepository
from app.database.database_monitors import DatabaseMonitorRepository
from app.services.database_monitor_service import DatabaseMonitorService
from app.database.retention import RetentionRepository
from app.database.users import UserRepository
from app.database.sessions import SessionRepository
from app.database.sso import SsoRequestRepository
from app.modules.auth.sso import SsoService
from app.database.postgres import PostgresDatabase
from app.services.retention_service import RetentionService
from app.modules.automation.schedules import AutomationService
from app.services.configuration_diagnostics import ConfigurationDiagnostics
from app.modules.automation.email import EmailService
from app.modules.reports.pdf import PdfService
from app.workers.retention_worker import RetentionWorker
from app.workers.download_cleanup_worker import DownloadCleanupWorker

from app.database.coordination import CoordinationRepository
from app.services.worker_status import WorkerStatusReader
from app.services.operations_service import OperationsService
from app.database.sqlserver import SqlServerClient
from app.database.source_registry import DatabaseSourceRegistry, SourceNotFound
from app.database.bm_projects import BmProjectRepository
from app.services.ship_name_service import ShipNameService


def build_ship_names(settings: Settings, sources: DatabaseSourceRegistry) -> ShipNameService | None:
    try:
        config = sources.get('bm')
    except SourceNotFound:
        return None
    if config.engine != 'sqlserver':
        raise ValueError('bm 船名数据库必须使用 SQL Server')
    if not config.enabled or settings.effective_data_source_mode != 'sqlserver':
        return None
    client = sources.client('bm')
    if not isinstance(client, SqlServerClient):
        raise ValueError('bm 船名数据库必须使用 SQL Server')
    return ShipNameService(BmProjectRepository(client), cache_seconds=settings.report_data_cache_seconds)


@dataclass
class ApplicationRuntime:
    """Process resources; every operation selects database_runtime.snapshot()."""
    coordination: CoordinationRepository
    worker_status_reader: WorkerStatusReader
    database: PostgresDatabase
    metadata: MetadataRepository
    llm_usage: LlmUsageRepository
    report_snapshots: ReportSnapshotRepository
    users: UserRepository
    sessions: SessionRepository
    sso: SsoService
    automation: AutomationRepository
    configuration_runtime: ConfigurationRuntime
    configuration_writer: BusinessConfigurationWriter
    automation_runtime: PublishedAutomation
    database_runtime: PublishedDatabase
    configuration_diagnostics: ConfigurationDiagnostics
    automation_service: AutomationService
    email_service: EmailService
    dispatches: DispatchRepository
    pdf_service: PdfService
    retention_service: RetentionService
    retention_worker: RetentionWorker
    download_cleanup_worker: DownloadCleanupWorker
    database_monitor: DatabaseMonitorService
    operations: OperationsService

    def close(self, *, after: tuple[Thread, ...] = (), on_closed: Callable[[], None] | None = None) -> None:
        active = tuple(thread for thread in after if thread.is_alive())
        if active:
            # A timed-out role keeps its execution fence. It might still need to persist an SMTP result.
            def finish() -> None:
                for thread in active:
                    thread.join()
                self.close(on_closed=on_closed)
            Thread(target=finish, name='role-resource-drain', daemon=True).start()
        else:
            def drained() -> None:
                try:
                    self.database.close()
                finally:
                    if on_closed is not None:
                        on_closed()
            self.configuration_runtime.close(on_drained=drained)


def build_runtime(deployment: DeploymentConfiguration | Settings, *, role: Literal["web", "scheduler", "worker", "automation"],
                  clock: Callable[[], float] = monotonic) -> ApplicationRuntime:
    if not isinstance(deployment, DeploymentConfiguration):
        raise TypeError("正式启动只接受独立部署配置")
    database = PostgresDatabase(deployment)
    observer = None
    try:
        database.__enter__()
        initial = read_verified_snapshot(database, deployment)
        settings = initial.settings
        settings.ensure_runtime_dirs()
        observer = ConfigurationRuntime.from_snapshot(database, deployment, initial, clock=clock)
        return _assemble(settings, database, observer, deployment, role=role)
    except BaseException:
        if observer is not None:
            observer.close()
        database.close()
        raise


def _assemble(settings: Settings, database: PostgresDatabase, observer: ConfigurationRuntime,
              deployment: DeploymentConfiguration, *, role: Literal["web", "scheduler", "worker", "automation"]) -> ApplicationRuntime:
    database_runtime = PublishedDatabase(observer)
    automation_runtime = PublishedAutomation(observer)
    writer = BusinessConfigurationWriter(BusinessConfigurationRepository(database, deployment=deployment))
    coordination = CoordinationRepository(database)
    metadata = MetadataRepository(database)
    llm_usage = LlmUsageRepository(database)
    llm_usage.initialize()
    report_snapshots = ReportSnapshotRepository(database)
    automation = AutomationRepository(database)
    dispatches = DispatchRepository(database)
    dispatches.initialize()
    pdf_service = PdfService(operation_timeout_seconds=settings.pdf_render_timeout_seconds,
                             coordination_path=settings.data_dir / ".coordination" / "pdf-render.lock")
    email_service = EmailService(settings, runtime=automation_runtime, pdf_service=pdf_service)
    if role == "web":
        graph = database_runtime.current_context
        DownloadRepository(database).recover_interrupted(graph.file_downloads.now())
        dispatches.recover_interrupted(graph.cutting_dispatch._now())
    download_cleanup_worker = DownloadCleanupWorker(settings, None, managed=True)
    retention_service = RetentionService(settings, RetentionRepository(database))
    retention_worker = RetentionWorker(settings, retention_service, managed=True)
    automation_service = AutomationService(settings, automation, metadata, email_service, runtime=automation_runtime,
                                          database_runtime=database_runtime)
    monitor = DatabaseMonitorService(DatabaseMonitorRepository(database), settings.timezone)
    diagnostics = ConfigurationDiagnostics(runtime=observer, repository=writer.repository)
    reader = WorkerStatusReader(database)
    return ApplicationRuntime(
        configuration_runtime=observer, configuration_writer=writer,
        coordination=coordination, worker_status_reader=reader,
        database=database, metadata=metadata, llm_usage=llm_usage,
        report_snapshots=report_snapshots,
        users=UserRepository(database), sessions=SessionRepository(database),
        sso=SsoService(settings, SsoRequestRepository(database), UserRepository(database)),
        automation=automation, automation_runtime=automation_runtime,
        database_runtime=database_runtime,
        configuration_diagnostics=diagnostics,
        automation_service=automation_service, email_service=email_service,
        dispatches=dispatches, pdf_service=pdf_service,
        retention_service=retention_service, retention_worker=retention_worker,
        download_cleanup_worker=download_cleanup_worker,
        database_monitor=monitor,
        operations=OperationsService(settings, database, coordination, reader, monitor, diagnostics, role),
    )

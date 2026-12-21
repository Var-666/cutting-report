"""Single-device cutting report preparation and scheduled workshop synchronization."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime

from app.config import Settings
from app.core.sql_capacity import sql_identity
from app.modules.energy.repository import EnergyReportRepository
from app.modules.reports.repository import MetadataRepository
from app.database.definitions import DefinitionRepository
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.modules.cutting.confirmations import ConfirmationRepository
from app.models.api import ReportCreateRequest
from app.models.domain import AnalysisResult, ReportFilter
from app.modules.reports.charts import ChartService
from app.modules.reports.custom import CustomReportService
from app.modules.energy.tasks import EquipmentEnergyService
from app.modules.energy.periods import EnergyPeriodService
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.service import QueryService
from app.modules.cutting.range_reports import RangeReportService
from app.modules.reports.analysis.service import ReportAnalysisService
from app.modules.reports.service import ReportService
from app.modules.cutting.statistics import StatisticsService
from app.modules.cutting.generation.leadership import prepare_report as prepare_leadership_report
from app.modules.cutting.generation.workshop import prepare_report as prepare_workshop_report
from app.modules.cutting.generation.equipment import prepare_report as prepare_equipment_report
from app.modules.reports.generation.custom import prepare_report as prepare_custom_report
from app.modules.reports.generation.common import PreparedReport
from app.modules.reports.snapshot_repository import fingerprint


class ReportPipeline:
    export_types = ("leadership", "workshop", "equipment")

    def __init__(
        self,
        settings: Settings,
        metadata: MetadataRepository,
        definitions: DefinitionRepository | None = None,
        *,
        workshop_repository: WorkshopReportRepository | None = None,
        query_service: QueryService | None = None,
    ) -> None:
        self.settings = settings
        self.metadata = metadata
        self.database = metadata.database
        self.definitions = definitions or DefinitionRepository(self.database)
        self.query_service = query_service or QueryService(settings)
        self.energy_service = EquipmentEnergyService(settings)
        energy_reports = EnergyReportRepository(self.database)
        self.energy_period_service = EnergyPeriodService(
            settings,
            energy_reports,
            client=self.energy_service.client,
            query_service=self.query_service,
        )
        self.leadership_service = LeadershipReportService(settings, client=self.query_service.repository.client)
        self.statistics_service = StatisticsService()
        self.chart_service = ChartService(settings.chart_top_n)
        self.analysis_service = ReportAnalysisService(settings, metadata, query_service=self.query_service)
        self.report_service = ReportService(settings)
        self.custom_report_service = CustomReportService(settings, client=self.query_service.repository.client)
        if workshop_repository is None:
            workshop_repository = WorkshopReportRepository(self.database, scope_machine_no=settings.report_machine_no)
        self.workshop_repository = workshop_repository
        self.range_service = RangeReportService(
            settings,
            self.query_service,
            ConfirmationRepository(self.database, scope_machine_no=settings.report_machine_no),
            self.energy_period_service,
        )

    def source_identity(self) -> str:
        settings = self.settings
        return fingerprint((settings.device_id, settings.source_fingerprint, settings.effective_data_source_mode,
                            settings.report_machine_no, settings.timezone))

    def normalize_export_parameters(self, payload: ReportCreateRequest) -> dict:
        return {**payload.parameters, "source_fingerprint": self.source_identity()}

    def sync_scheduled_workshop(self, report_date: date, user: dict, now: datetime) -> None:
        with sql_identity(self.settings.device_id):
            bundle = self.query_service.fetch_workshop_data(ReportFilter(report_date=report_date))
        self.workshop_repository.sync_daily_report(
            report_date=report_date.isoformat(), source_mode=self.settings.effective_data_source_mode,
            records=bundle.workshop_records, user=user, now=now.isoformat(timespec="seconds"),
            scope_machine_no=self.settings.report_machine_no,
        )

    def prepare_report(
        self, job: dict, *, ensure_active: Callable[[], None], update_status: Callable[..., None],
        analyze: Callable[..., AnalysisResult],
    ) -> PreparedReport:
        report_type = job["report_type"]
        if report_type == "custom" and job.get("definition_id"):
            return prepare_custom_report(
                job, settings=self.settings,
                definitions=self.definitions,
                custom_report_service=self.custom_report_service,
                ensure_active=ensure_active, update_status=update_status,
            )
        if report_type == "leadership":
            return prepare_leadership_report(
                job, settings=self.settings,
                leadership_service=self.leadership_service,
                range_service=self.range_service,
                chart_service=self.chart_service,
                analysis_service=self.analysis_service,
                ensure_active=ensure_active, update_status=update_status,
                analyze=analyze,
            )
        if report_type == "equipment":
            return prepare_equipment_report(
                job, settings=self.settings,
                range_service=self.range_service,
                query_service=self.query_service,
                energy_period_service=self.energy_period_service,
                chart_service=self.chart_service,
                analysis_service=self.analysis_service,
                ensure_active=ensure_active, update_status=update_status,
                analyze=analyze,
            )
        return prepare_workshop_report(
            job, report_type, settings=self.settings,
            workshop_repository=self.workshop_repository,
            range_service=self.range_service,
            query_service=self.query_service,
            statistics_service=self.statistics_service,
            chart_service=self.chart_service,
            analysis_service=self.analysis_service,
            ensure_active=ensure_active, update_status=update_status,
            analyze=analyze,
        )

from __future__ import annotations

import logging
from datetime import datetime
from collections.abc import Callable, Mapping
from functools import partial

from app.core.operations_logging import event
from app.database.postgres import ExecutionLeaseLost
from app.config import Settings
from app.modules.automation.repository import AutomationRepository
from app.modules.energy.repository import EnergyReportRepository
from app.modules.reports.repository import MetadataRepository
from app.database.definitions import DefinitionRepository
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.modules.cutting.confirmations import ConfirmationRepository
from app.models.domain import AnalysisResult
from app.modules.reports.charts import ChartService
from app.modules.reports.custom import CustomReportService
from app.modules.energy.tasks import EquipmentEnergyService
from app.modules.energy.periods import EnergyPeriodService
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.service import QueryService
from app.modules.cutting.range_reports import RangeReportService
from app.modules.reports.analysis.execution import AnalysisDataVersionMismatch, AnalysisUnavailableError
from app.modules.reports.analysis.service import ReportAnalysisService
from app.core.report_deadline import ReportOperationTimeout, ensure_time_remaining, report_deadline
from app.core.request_cancellation import SqlRequestCancelled
from app.modules.reports.archive import complete_report_archive
from app.modules.reports.execution import ReportAnalysisPendingError as ReportAnalysisPendingError
from app.modules.reports.execution import ReportPipelineCancelled as ReportPipelineCancelled
from app.modules.reports.service import ReportService
from app.modules.cutting.statistics import StatisticsService
from app.modules.reports.generation.leadership import prepare_report as prepare_leadership_report
from app.modules.reports.generation.workshop import prepare_report as prepare_workshop_report
from app.modules.reports.generation.equipment import prepare_report as prepare_equipment_report
from app.modules.reports.generation.custom import prepare_report as prepare_custom_report
from app.modules.reports.generation.common import cutting_report_identity, job_parameters
from app.modules.reports.generation.comprehensive import DeviceReportSource, prepare_report as prepare_comprehensive_report
from app.modules.welding.service import WeldingService


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.pipeline')


class ReportPipeline:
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
        self._cancellation_check: Callable[[], bool] | None = None

    def _ensure_active(self) -> None:
        ensure_time_remaining()
        if self._cancellation_check is not None and self._cancellation_check():
            raise ReportPipelineCancelled("报表生成已因服务停止而取消")

    def _analyze_or_wait(
        self,
        analyze: Callable[[], AnalysisResult],
        *,
        report_id: str,
        report_type: str,
        cached: Callable[[], AnalysisResult | None] | None = None,
    ) -> AnalysisResult:
        self._ensure_active()
        try:
            return analyze()
        except (ReportPipelineCancelled, SqlRequestCancelled, AnalysisDataVersionMismatch):
            raise
        except Exception as exc:
            # This callback contains only AI preparation/inference. Required
            # report queries and rendering remain outside this failure boundary.
            if cached is not None:
                previous = cached()
                if previous is not None:
                    logger.warning('report analysis failed; reusing historical success: report_id=%s report_type=%s reason=%s',
                                   report_id, report_type, exc)
                    return previous
            if isinstance(exc, (AnalysisUnavailableError, ReportOperationTimeout)):
                logger.warning(
                    "report awaiting successful analysis: report_id=%s report_type=%s reason=%s",
                    report_id, report_type, exc,
                    extra={"report_id": report_id, "report_type": report_type},
                )
                raise ReportAnalysisPendingError(str(exc)) from exc
            logger.exception(
                "report AI preparation failed; waiting before publication",
                extra={"report_id": report_id, "report_type": report_type},
            )
            self._ensure_active()
            raise ReportAnalysisPendingError('分析数据准备尚未完成，等待自动重试') from exc

    def run(
        self,
        job: dict,
        *,
        cancellation_check: Callable[[], bool] | None = None,
        device_pipelines: Mapping[str, DeviceReportSource] | None = None,
        welding_services: Callable[[], Mapping[str, WeldingService]] | None = None,
    ) -> None:
        if job.get("device_id") != self.settings.device_id:
            raise ValueError("报表任务与执行设备不一致")
        previous_check = self._cancellation_check
        self._cancellation_check = cancellation_check
        stage = 'parameters'

        def update_status(status, message, **kwargs):
            nonlocal stage
            stage = status
            return self.metadata.update_status(job['report_id'], status, message, **kwargs)

        try:
            with report_deadline(self.settings.report_operation_timeout_seconds):
                self._ensure_active()
                parameters = job_parameters(job)
                report_type = job["report_type"]
                comprehensive = report_type == "workshop" and "comprehensive_devices" in parameters
                if not comprehensive:
                    stage = "source"
                    if parameters.pop("source_fingerprint", None) != cutting_report_identity(self.settings):
                        raise ValueError("切割报告任务来源已变化或未记录")
                job = {**job, "parameters": parameters}
                stage = "querying"
                analyze = partial(self._analyze_or_wait, report_id=job["report_id"], report_type=report_type)
                if comprehensive:
                    prepared = prepare_comprehensive_report(
                        job, settings=self.settings, devices=device_pipelines or {self.settings.device_id: self},
                        analysis_service=self.analysis_service, ensure_active=self._ensure_active,
                        update_status=update_status, analyze=analyze,
                        welding_services=welding_services() if parameters.get("production_layout") and welding_services else None,
                    )
                elif report_type == "custom" and job.get("definition_id"):
                    prepared = prepare_custom_report(
                        job, settings=self.settings,
                        definitions=self.definitions,
                        custom_report_service=self.custom_report_service,
                        ensure_active=self._ensure_active, update_status=update_status,
                    )
                elif report_type == "leadership":
                    prepared = prepare_leadership_report(
                        job, settings=self.settings,
                        leadership_service=self.leadership_service,
                        range_service=self.range_service,
                        chart_service=self.chart_service,
                        analysis_service=self.analysis_service,
                        ensure_active=self._ensure_active, update_status=update_status,
                        analyze=analyze,
                    )
                elif report_type == "equipment":
                    prepared = prepare_equipment_report(
                        job, settings=self.settings,
                        range_service=self.range_service,
                        query_service=self.query_service,
                        energy_period_service=self.energy_period_service,
                        chart_service=self.chart_service,
                        analysis_service=self.analysis_service,
                        ensure_active=self._ensure_active, update_status=update_status,
                        analyze=analyze,
                    )
                else:
                    prepared = prepare_workshop_report(
                        job, report_type, settings=self.settings,
                        workshop_repository=self.workshop_repository,
                        range_service=self.range_service,
                        query_service=self.query_service,
                        statistics_service=self.statistics_service,
                        chart_service=self.chart_service,
                        analysis_service=self.analysis_service,
                        ensure_active=self._ensure_active, update_status=update_status,
                        analyze=analyze,
                    )
                stage = "rendering"
                self._render_and_complete(
                    job=job, report=prepared.report, generated_at=prepared.generated_at,
                    task_count=prepared.task_count, analysis_status=prepared.analysis_status,
                )
        except (ReportPipelineCancelled, SqlRequestCancelled, ReportAnalysisPendingError, ExecutionLeaseLost):
            raise
        except Exception as exc:
            code = 'REPORT_TIMEOUT' if isinstance(exc, ReportOperationTimeout) else 'REPORT_STAGE_FAILED'
            setattr(exc, 'report_stage', stage)
            event(logger, logging.ERROR, '报表阶段执行失败', error_code=code, stage=stage,
                  report_id=job['report_id'], line_id=self.settings.device_id, error_type=type(exc).__name__)
            raise
        finally:
            self._cancellation_check = previous_check

    def _render_and_complete(
        self,
        *,
        job: dict,
        report: dict,
        generated_at: datetime,
        task_count: int,
        analysis_status: str,
    ) -> None:
        self._ensure_active()
        report_id = job["report_id"]
        rendered_analysis = report.get("analysis")
        if analysis_status == "success" and isinstance(rendered_analysis, dict) and rendered_analysis.get("status") != "success":
            if AutomationRepository(self.database).get_run_for_report(report_id) is not None:
                raise ReportAnalysisPendingError("归档报告尚无与本次数据匹配的成功分析，等待自动重试")
            analysis_status = rendered_analysis["status"]
        self.metadata.update_status(
            report_id,
            "rendering",
            "正在生成 HTML 报告",
            ai_status=analysis_status,
        )
        file_info = self.report_service.render(
            report_id=report_id,
            report=report,
            generated_at=generated_at,
        )
        complete_report_archive(
            settings=self.settings, metadata=self.metadata, logger=logger, report_id=report_id,
            task_count=task_count, generated_at=generated_at, analysis_status=analysis_status,
            file_info=file_info, ensure_active=self._ensure_active,
        )

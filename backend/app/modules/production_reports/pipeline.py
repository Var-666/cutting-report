"""Execute a claimed production report against one pinned set of line services."""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import datetime
from functools import partial

from app.core.operations_logging import event
from app.core.report_deadline import ReportOperationTimeout, ensure_time_remaining, report_deadline
from app.core.request_cancellation import SqlRequestCancelled
from app.database.postgres import ExecutionLeaseLost
from app.models.domain import AnalysisResult
from app.modules.cutting.pipeline import ReportPipeline
from app.modules.production_reports.comprehensive import DeviceReportSource, prepare_report as prepare_comprehensive_report
from app.modules.reports.analysis.execution import AnalysisDataVersionMismatch, AnalysisUnavailableError
from app.modules.reports.archive import complete_report_archive
from app.modules.reports.execution import ReportAnalysisPendingError, ReportPipelineCancelled
from app.modules.reports.generation.common import job_parameters
from app.modules.welding.service import WeldingService


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.pipeline')


class ReportExecution:
    def __init__(
        self, device: ReportPipeline, *, requires_current_analysis: Callable[[str], bool],
        cancellation_check: Callable[[], bool],
    ) -> None:
        self.device = device
        self.settings = device.settings
        self.metadata = device.metadata
        self.requires_current_analysis = requires_current_analysis
        self._cancellation_check = cancellation_check

    def _ensure_active(self) -> None:
        ensure_time_remaining()
        if self._cancellation_check():
            raise ReportPipelineCancelled("报表生成已因服务停止而取消")

    def _analyze_or_wait(
        self,
        analyze: Callable[[], AnalysisResult],
        *,
        report_id: str,
        report_type: str,
        statistics_only: bool,
        cached: Callable[[], AnalysisResult | None] | None = None,
    ) -> AnalysisResult:
        self._ensure_active()
        if statistics_only:
            return AnalysisResult(status="statistics_only", mode="unavailable",
                                  overview="智能分析暂不可用，以下为本期统计数据。", features="", alerts="", suggestions="")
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
        device_pipelines: Mapping[str, DeviceReportSource] | None = None,
        welding_services: Callable[[], Mapping[str, WeldingService]] | None = None,
    ) -> None:
        if job.get("device_id") != self.settings.device_id:
            raise ValueError("报表任务与执行设备不一致")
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
                    if parameters.pop("source_fingerprint", None) != self.device.source_identity():
                        raise ValueError("切割报告任务来源已变化或未记录")
                job = {**job, "parameters": parameters}
                stage = "querying"
                # Two deferred attempts already ran. Keep all data queries and source checks,
                # but do not spend another report deadline waiting for the model.
                statistics_only = (job.get("analysis_attempts", 0) >= 2
                                   and self.requires_current_analysis(job["report_id"]))
                analyze = partial(self._analyze_or_wait, report_id=job["report_id"], report_type=report_type,
                                  statistics_only=statistics_only)
                if comprehensive:
                    prepared = prepare_comprehensive_report(
                        job, settings=self.settings, devices=device_pipelines or {self.settings.device_id: self.device},
                        analysis_service=self.device.analysis_service, ensure_active=self._ensure_active,
                        update_status=update_status, analyze=analyze,
                        welding_services=welding_services() if parameters.get("production_layout") and welding_services else None,
                    )
                else:
                    prepared = self.device.prepare_report(
                        job, ensure_active=self._ensure_active, update_status=update_status, analyze=analyze,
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
            if self.requires_current_analysis(report_id):
                raise ReportAnalysisPendingError("归档报告尚无与本次数据匹配的成功分析，等待自动重试")
            analysis_status = rendered_analysis["status"]
        self.metadata.update_status(
            report_id,
            "rendering",
            "正在生成 HTML 报告",
            ai_status=analysis_status,
        )
        file_info = self.device.report_service.render(
            report_id=report_id,
            report=report,
            generated_at=generated_at,
        )
        complete_report_archive(
            settings=self.settings, metadata=self.metadata, logger=logger, report_id=report_id,
            task_count=task_count, generated_at=generated_at, analysis_status=analysis_status,
            file_info=file_info, ensure_active=self._ensure_active,
        )

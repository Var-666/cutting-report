from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app.models.api import ReportCreateRequest
from app.modules.reports.provider import InvalidExportParameters
from app.core.report_deadline import ReportOperationTimeout, ensure_time_remaining, report_deadline
from app.database.postgres import ExecutionLeaseLost
from app.modules.reports.analysis.execution import AnalysisUnavailableError
from app.modules.reports.archive import complete_report_archive
from app.modules.reports.execution import ReportAnalysisPendingError, ReportPipelineCancelled
from app.modules.reports.generation.common import job_parameters, job_period, report_analysis_payload
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.service import ReportService
from app.modules.welding.export import WeldingExport
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import WeldingService

logger = logging.getLogger(__name__)


class WeldingReportPipeline:
    export_types = ("welding",)

    def __init__(self, service: WeldingService, metadata: MetadataRepository) -> None:
        self.service = service
        self.settings = service.settings
        self.metadata = metadata
        self.exporter = WeldingExport(self.settings, service)
        self.report_service = ReportService(self.settings)

    def normalize_export_parameters(self, payload: ReportCreateRequest) -> dict:
        allowed = {'project_no', 'device_no', 'anomalies_only', 'sort_by', 'descending'}
        if payload.project_code or payload.ship_no or not payload.parameters.keys() <= allowed:
            raise InvalidExportParameters('焊接报表筛选条件无效')
        try:
            query = WeldingQuery.model_validate({
                **payload.parameters, 'start': payload.period_start, 'end': payload.period_end,
            })
        except ValidationError as exc:
            raise InvalidExportParameters('焊接报表筛选条件无效') from exc
        return {**query.model_dump(mode='json', exclude={'start', 'end'}, exclude_defaults=True),
                'source_fingerprint': self.service.source_identity()}

    def run(self, job: dict, *, cancellation_check: Callable[[], bool]) -> None:
        def ensure_active() -> None:
            ensure_time_remaining()
            if cancellation_check():
                raise ReportPipelineCancelled('报表生成已因服务停止而取消')

        report_id = job['report_id']
        stage = 'parameters'
        try:
            with report_deadline(self.settings.report_operation_timeout_seconds):
                ensure_active()
                parameters = job_parameters(job)
                source = parameters.pop('source_fingerprint', None)
                if job['device_id'] != self.settings.device_id or source != self.service.source_identity():
                    raise ValueError('焊接报告任务来源已变化')
                start, end = job_period(job)
                query = WeldingQuery.model_validate({**parameters, 'start': start, 'end': end})
                stage = "querying"
                self.metadata.update_status(report_id, stage, '正在读取焊接作业')
                report = self.exporter.read_report('production', query, 'html')
                ensure_active()

                analysis = None
                analysis_status = 'unavailable'
                if report['summary']['job_count']:
                    stage = 'analyzing'
                    self.metadata.update_status(report_id, stage, '正在整理智能分析')
                    try:
                        analysis = self.service.analyze_report('jobs', query, report, report['data_version'])
                    except (AnalysisUnavailableError, ReportOperationTimeout) as exc:
                        raise ReportAnalysisPendingError(str(exc)) from exc
                    rendered = report_analysis_payload(analysis, data_version=report['data_version'])
                    if rendered:
                        analysis_status = rendered['status']

                ensure_active()
                stage = 'rendering'
                self.metadata.update_status(report_id, stage, '正在生成 HTML 报告', ai_status=analysis_status)
                content, _ = self.exporter.prepare_report('production', query, 'html', report, analysis=analysis, archived=True)
                generated_at = datetime.now(ZoneInfo(self.settings.weld_db_timezone))
                file_info = self.report_service.archive_html(report_id, content.decode('utf-8'), generated_at,
                    prefix='生产统计报表', period_start=start.isoformat(), period_end=end.isoformat())
                complete_report_archive(settings=self.settings, metadata=self.metadata, logger=logger,
                    report_id=report_id, task_count=report['total'], generated_at=generated_at,
                    analysis_status=analysis_status, file_info=file_info, ensure_active=ensure_active)
        except (ReportPipelineCancelled, ReportAnalysisPendingError, ExecutionLeaseLost):
            raise
        except Exception as exc:
            setattr(exc, 'report_stage', stage)
            raise

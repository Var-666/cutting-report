from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING
from datetime import date, datetime
from time import time
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from app.config import Settings
from app.models.domain import SummaryBaseRecord
from app.modules.cutting.analysis.inputs import AnalysisOptions, analysis_snapshots, leadership_month
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.analysis.service import ReportAnalysisService


if TYPE_CHECKING:
    from app.database.coordination import CoordinationRepository
    from app.modules.cutting.reports import CuttingReportProvider


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.workers.leadership_refresh_worker')


@dataclass
class LeadershipRefreshWorker:
    settings: Settings
    service: LeadershipReportService
    analysis_service: ReportAnalysisService
    task_queue: CoordinationRepository
    report_provider: CuttingReportProvider

    @property
    def enabled(self) -> bool:
        return self.settings.effective_data_source_mode == "sqlserver"

    def refresh(self, report_month: date, bootstrap: bool, *, requested_at: float | None = None) -> None:
        self.report_provider.refresh_summary('leadership', {'report_month': report_month}, requested_at=requested_at)
        count = len(self.service.fetch(report_month).monthly_records)
        logger.info(
            "leadership snapshots refreshed",
            extra={
                "report_month": report_month.isoformat(),
                "bootstrap": bootstrap,
                "snapshot_count": count,
            },
        )
        if self.settings.llm_enabled and report_month == datetime.now(ZoneInfo(self.settings.timezone)).date().replace(day=1):
            self.task_queue.enqueue("analysis_leadership", self.settings.device_id, {
                "date": report_month.isoformat(), "source_fingerprint": self.settings.source_fingerprint,
            })

    def analyze(self, report_month: date) -> None:
        month = leadership_month(report_month)
        details = ('leadership:source', month[1], month[2])
        views = analysis_snapshots(self.report_provider, [month, details], requested_at=time())
        records = TypeAdapter(list[SummaryBaseRecord]).validate_python(views[details]['records'])
        self.analysis_service.analyze_leadership(views[month], records=records, options=AnalysisOptions(force=True, publish_latest=True))

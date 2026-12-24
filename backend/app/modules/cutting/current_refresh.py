from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from time import time
from typing import TYPE_CHECKING

from app.config import Settings
from app.core.report_deadline import ReportOperationTimeout
from app.core.request_cancellation import SqlRequestCancelled
from app.database.postgres import ExecutionLeaseLost
from app.modules.energy.periods import EnergyPeriodService, task_energy_snapshot
from app.modules.cutting.analysis.inputs import AnalysisOptions, analysis_snapshots, equipment_comparisons, task_energy_inputs
from app.modules.reports.periods import comparison_inputs, comparison_periods, recent_twelve_month_start
from app.modules.reports.analysis.llm import background_llm_work
from app.modules.cutting.range_reports import RangeReportService
from app.modules.cutting.analysis.service import ReportAnalysisService

if TYPE_CHECKING:
    from app.database.coordination import CoordinationRepository
    from app.modules.cutting.reports import CuttingReportProvider


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.workers.current_report_refresh_worker')


@dataclass
class CurrentReportRefreshWorker:
    settings: Settings
    range_service: RangeReportService
    energy_service: EnergyPeriodService
    analysis_service: ReportAnalysisService
    task_queue: CoordinationRepository
    report_provider: CuttingReportProvider

    @property
    def enabled(self) -> bool:
        return self.settings.effective_data_source_mode == "sqlserver"

    @background_llm_work()
    def run_once(self, today: date, *, requested_at: float | None = None) -> None:
        result = self.report_provider.fetch_summary(
            'workshop:latest-date', {'report_date': today}, force=True,
            requested_at=requested_at if requested_at is not None else time(),
        )
        selected = result.payload['report_date']
        latest = date.fromisoformat(selected) if selected else today
        first_error: Exception | None = None
        for name, source in (("workshop", "workshop:source"), ("equipment", "energy:tasks")):
            try:
                self.report_provider.refresh_summary(source, {'report_date': latest}, requested_at=requested_at)
                self.range_service.query_service.cache_revision.publish()
                if self.settings.llm_enabled:
                    self.task_queue.enqueue(f"analysis_{name}", self.settings.device_id, {
                        "date": latest.isoformat(), "source_fingerprint": self.settings.source_fingerprint,
                    })
            except (ExecutionLeaseLost, SqlRequestCancelled, ReportOperationTimeout):
                raise
            except Exception as exc:
                # Finish the independent refresh, then fail the queue entry with the original cause.
                logger.exception("%s background refresh failed", name)
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    def analyze_workshop(self, selected: date) -> None:
        def records_for(day: date, end: date) -> list:
            bundle, _ = self.report_provider.workshop_source(day, end, requested_at=time())
            return self.range_service.with_workshop_confirmations(bundle.workshop_records)

        self.analysis_service.analyze_workshop(
            selected.isoformat(), records_for(selected, selected),
            comparison=comparison_inputs(selected, selected, records_for), options=AnalysisOptions(force=True, publish_latest=True),
        )

    def analyze_current_equipment(self, selected: date) -> None:
        provider = self.report_provider
        tasks = provider.fetch_summary('energy:tasks', {'report_date': selected}, requested_at=time())
        task_report = task_energy_snapshot.validate_python(tasks.payload)
        scopes = [('equipment:source', first, last) for first, last in comparison_periods(selected, selected)]
        snapshots = analysis_snapshots(provider, scopes, requested_at=time())
        comparison = equipment_comparisons(self.energy_service, selected, selected, snapshots)
        start = recent_twelve_month_start(selected)
        energy_summary_rows = provider.fetch_summary('energy:monthly-range',
            {'start': start, 'end': selected}, requested_at=time()).payload['rows']
        self.analysis_service.analyze_equipment(
            selected.isoformat(), task_energy_inputs(task_report), energy_units=task_report["units"],
            comparison=comparison, energy_summary_rows=energy_summary_rows,
            options=AnalysisOptions(force=True, publish_latest=True),
        )

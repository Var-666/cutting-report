from __future__ import annotations

from calendar import monthrange
from dataclasses import replace
from datetime import date, datetime
from time import time
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from app.models.domain import LeadershipReportResult, QueryBundle, ReportFilter, SummaryBaseRecord, WorkshopRecord, to_primitive
from app.modules.reports.snapshot_repository import ReportKey, fingerprint
from app.modules.reports.periods import validate_monthly_range, validate_report_range
from app.modules.energy.equipment import summarize_equipment
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.range_reports import validate_task_range
from app.modules.cutting.service import EquipmentQueryResult
from app.modules.reports.snapshots import ReportData, ReportSnapshotService, SnapshotPair
from app.modules.reports.cache_policy import report_refresh_seconds

if TYPE_CHECKING:
    from app.modules.cutting.pipeline import ReportPipeline


class CuttingReportProvider:
    """Keep the existing month table, bootstrap, refresh and public result unchanged."""
    report_types = ('leadership',)

    def __init__(self, leadership: LeadershipReportService, *, pipeline: ReportPipeline | None = None, snapshots=None, coordination=None,
                 source_identity: str | None = None) -> None:
        self.leadership = leadership
        self.settings = leadership.settings
        self.pipeline = pipeline
        self._source = source_identity
        self.snapshot_service = ReportSnapshotService(self.settings, snapshots, coordination) if snapshots else None
        if self.snapshot_service:
            assert pipeline is not None
            self.report_types = ('leadership', 'leadership-range', 'leadership:source', 'equipment', 'equipment:source', 'workshop:source',
                'options:projects', 'options:ships', 'workshop:latest-date',
                'energy:day', 'energy:tasks', 'energy:range', 'energy:month', 'energy:monthly-range')
            pipeline.energy_period_service.on_snapshot_saved = self.invalidate_energy
            self.leadership.on_snapshot_saved = self.invalidate_leadership

    def invalidate_energy(self, start: date, end: date) -> None:
        assert self.snapshot_service is not None
        self.snapshot_service.invalidate(self.source_identity(),
            ('equipment', 'energy:day', 'energy:tasks', 'energy:range', 'energy:month', 'energy:monthly-range'),
            start=start, end=end)

    def invalidate_leadership(self) -> None:
        assert self.snapshot_service is not None
        self.snapshot_service.invalidate(self.source_identity(), ('leadership', 'leadership-range', 'leadership:source'))

    def source_identity(self) -> str:
        if self._source is None:
            return self.leadership.source_identity()
        assert self.pipeline is not None
        return fingerprint((self.leadership.source_identity(), self._source,
                            self.pipeline.energy_period_service.history_source_key, 1))

    def _query(self, report_type: str, values: dict) -> dict:
        query = dict(values.get('payload', values))
        if report_type == 'leadership' or report_type == 'energy:month':
            month = query['report_month']
            if isinstance(month, str):
                month = date.fromisoformat(month + '-01' if len(month) == 7 else month)
            month = month.replace(day=1)
            query = {'report_month': month.isoformat(), 'start': month.isoformat(),
                     'end': month.replace(day=monthrange(month.year, month.month)[1]).isoformat()}
        else:
            start = query.get('start', query.get('report_date'))
            end = query.get('end', start)
            start = date.fromisoformat(start) if isinstance(start, str) else start
            end = date.fromisoformat(end) if isinstance(end, str) else end
            if start is None or end is None:
                raise ValueError('必须指定统计起止日期')
            if report_type == 'energy:range':
                validate_task_range(start, end)
            elif report_type == 'energy:monthly-range':
                validate_monthly_range(start, end)
            else:
                validate_report_range(start, end)
            query.update(start=start.isoformat(), end=end.isoformat())
            query.pop('report_date', None)
        return query

    def _snapshot_key(self, report_type: str, query: dict) -> ReportKey:
        assert self.pipeline is not None
        bm_reports = ('options:ships', 'leadership-range', 'leadership:source', 'equipment:source', 'workshop:source', 'equipment', 'energy:tasks', 'energy:range')
        schema_version = 2 if report_type in bm_reports and self.pipeline.query_service.ship_names is not None else 1
        if report_type == 'leadership-range':
            # Includes comparison totals and the private analysis rows from this exact read.
            schema_version += 4
        elif report_type in ('equipment', 'energy:tasks', 'energy:range'):
            # Both ship-name variants now include channel-specific consumption per work hour.
            schema_version += 2
        return ReportKey(self.settings.device_id, report_type, query['start'], query['end'],
            {'payload': query}, self.source_identity(), schema_version,
            access_scope='authenticated' if report_type == 'workshop:latest-date' else 'admin')

    def _load_page(self, report_type: str, query: dict, requested_at: float | None) -> dict | SnapshotPair:
        start, end = date.fromisoformat(query['start']), date.fromisoformat(query['end'])
        if report_type == 'leadership':
            result = self.leadership.fetch(start)
            if result.snapshot.stale or result.snapshot.data_as_of is None or requested_at is None or result.snapshot.data_as_of.timestamp() < requested_at:
                result = self.leadership.fetch(start, force=True)
            return to_primitive(result)
        assert self.pipeline is not None
        ranges = self.pipeline.range_service
        energy = self.pipeline.energy_period_service
        if report_type in ('leadership-range', 'leadership:source'):
            bundle = ranges.summary_bundle(start, end, force=True)
            records = TypeAdapter(list[SummaryBaseRecord]).dump_python(bundle.summary_records, mode='json')
            if report_type == 'leadership:source':
                return {'records': records}
            current = ranges.leadership_from_bundle(start, end, bundle)
            report = ranges.attach_leadership_comparison(current, start, end, force=True)
            return {**to_primitive(report), '_analysis_records': records}
        if report_type == 'options:projects':
            return {'items': self.pipeline.query_service.list_projects(ReportFilter(report_date=start))}
        if report_type == 'options:ships':
            filters = ReportFilter(report_date=start, project_code=query.get('project_code'))
            return {'items': self.pipeline.query_service.list_ships(filters, force=True)}
        if report_type == 'workshop:latest-date':
            latest = self.pipeline.query_service.latest_production_date(start, force=True)
            return {'report_date': latest.isoformat() if latest else None}
        if report_type == 'workshop:source':
            bundle = ranges.workshop_bundle(start, end, force=True)
            return TypeAdapter(QueryBundle).dump_python(bundle, mode='json')
        if report_type in ('equipment', 'energy:tasks', 'equipment:source'):
            return self._equipment_snapshot(report_type, query, start, end, requested_at)
        if report_type == 'energy:day':
            result = energy.get_day(start, force=True)
            if result.get('sync_ok') is False and not energy.configuration_error():
                raise ConnectionError('能耗取数失败，保留原统计结果')
            return result
        if report_type == 'energy:range':
            result = ranges.equipment(start, end, force=True)
            if result['task_report'].get('source_failed'):
                raise ConnectionError('能耗取数失败，保留原统计结果')
            return to_primitive(result)
        if report_type == 'energy:month':
            return energy.get_month(start.strftime('%Y-%m'), force=True)
        if report_type == 'energy:monthly-range':
            return energy.get_monthly_range(start, end, force=True)
        raise ValueError('切割统计类型不支持')

    def _equipment_snapshot(self, report_type: str, query: dict, start: date, end: date,
                            requested_at: float | None) -> dict | SnapshotPair:
        assert self.pipeline is not None and self.snapshot_service is not None
        source_key = self._snapshot_key('equipment:source', query)
        # Already under the line refresh lock. Only share production rows collected since this request.
        cached = (self.snapshot_service.peek(source_key, since=requested_at)
                  if requested_at is not None and report_type != 'equipment:source' else None)
        adapter = TypeAdapter(EquipmentQueryResult)
        if cached is None:
            filters = ReportFilter(report_date=start, period_start=start, period_end=end)
            source = self.pipeline.query_service.fetch_equipment_data(filters, force=True)
        else:
            source = adapter.validate_python(cached)
        if report_type == 'equipment:source':
            return adapter.dump_python(source, mode='json')
        if report_type == 'equipment':
            enriched = self.pipeline.energy_service.enrich(source.records, force=True)
            if enriched.source_failed:
                raise ConnectionError('能耗取数失败，保留原统计结果')
            rows = enriched.records
            result = to_primitive({'report_date': start.isoformat(), 'records': rows[:self.settings.report_max_detail_rows],
                'summary': summarize_equipment(rows, enriched.mode), 'data_updated_at': source.data_updated_at,
                'energy_notice': enriched.notice, 'units': enriched.units, 'truncated': len(rows) > self.settings.report_max_detail_rows})
        else:
            result = to_primitive(self.pipeline.energy_period_service.get_task_day(start, source.records, force=True))
            if result.get('source_failed'):
                raise ConnectionError('能耗取数失败，保留原统计结果')
            result['data_updated_at'] = to_primitive(source.data_updated_at)
        if cached is None:
            return SnapshotPair(result, source_key, adapter.dump_python(source, mode='json'))
        return result

    def cached_workshop(self, day: date, *, since: float = 0) -> QueryBundle | None:
        assert self.snapshot_service is not None
        key = self._snapshot_key('workshop:source', self._query('workshop:source', {'report_date': day}))
        cached = self.snapshot_service.peek(key, since=since)
        return TypeAdapter(QueryBundle).validate_python(cached) if cached is not None else None

    def saved_workshop_rows(self, day: date, rows: list[WorkshopRecord]) -> list[WorkshopRecord]:
        assert self.pipeline is not None
        if self.pipeline.query_service.ship_names is None or not any(
                not row.ship_no or row.ship_no == row.project_code for row in rows):
            return rows
        bundle = self.cached_workshop(day)
        names = {(row.task_id, row.project_code): row.ship_no for row in bundle.workshop_records
                 if row.ship_no and row.ship_no != row.project_code} if bundle else {}
        return [row if row.ship_no and row.ship_no != row.project_code else
                replace(row, ship_no=names.get((row.task_id, row.project_code))) for row in rows]

    def page(self, report_type: str, query: dict, *, force: bool = False) -> dict:
        result = self.fetch_summary(report_type, query, force=force)
        return {**to_primitive(result.payload), 'meta': {'report_data': result.meta}}

    def workshop_source(self, start: date, end: date, *, force: bool = False, requested_at: float | None = None) -> tuple[QueryBundle, dict]:
        result = self.fetch_summary('workshop:source', {'start': start, 'end': end}, force=force, requested_at=requested_at)
        return TypeAdapter(QueryBundle).validate_python(result.payload), result.meta

    def fetch_summary(self, report_type: str, query: dict, *, force: bool = False,
                      requested_at: float | None = None, include_analysis_records: bool = False) -> ReportData:
        if report_type not in self.report_types:
            raise ValueError('切割报表类型不支持')
        if self.snapshot_service:
            values = self._query(report_type, query)
            project = None
            if report_type == 'leadership-range' and not include_analysis_records:
                project = lambda report: {key: value for key, value in report.items() if key != '_analysis_records'}
            data = self.snapshot_service.read(self._snapshot_key(report_type, values),
                lambda: self._load_page(report_type, values, requested_at), force=force,
                requested_at=requested_at, background=requested_at is not None, background_only=True,
                expire_at_midnight=report_type.startswith('energy:'), project=project)
            if report_type == 'leadership':
                return ReportData(TypeAdapter(LeadershipReportResult).validate_python(data.payload), data.meta)
            return data
        month = query['report_month']
        if isinstance(month, str):
            month = date.fromisoformat(month)
        result = self.leadership.fetch(month, force=force)
        state = result.snapshot
        return ReportData(result, {'line_id': self.leadership.settings.device_id, 'report_type': report_type,
            'data_as_of': state.data_as_of.isoformat() if state.data_as_of else None,
            'source': 'snapshot' if state.cached else 'database', 'stale': state.stale, 'refreshing': state.refreshing})

    def fetch_detail(self, report_type: str, query: dict) -> Any:
        return self.fetch_summary(report_type, query).payload.daily_records

    def refresh_summary(self, report_type: str, query: dict, *, requested_at: float | None = None) -> None:
        if self.snapshot_service and requested_at is None:
            requested_at = time()
        self.fetch_summary(report_type, query, force=True, requested_at=requested_at)

    def refresh_plan(self) -> list[tuple[dict, int]]:
        if self.snapshot_service is None:
            return []
        today = datetime.now(ZoneInfo(self.settings.timezone)).date()
        queries = [('leadership', {'report_month': today}), ('workshop:source', {'report_date': today}),
                   ('equipment', {'report_date': today})]
        if self.settings.energy_connected:
            queries.insert(1, ('energy:day', {'report_date': today}))
            queries += [('energy:tasks', {'report_date': today}),
                        ('energy:month', {'report_month': today})]
        return [(self.snapshot_service.task_payload(self._snapshot_key(kind, self._query(kind, query))),
                 report_refresh_seconds(self.settings)) for kind, query in queries]

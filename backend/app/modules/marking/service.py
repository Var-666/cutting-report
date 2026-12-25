from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from math import fsum
from time import time

from app.config import Settings
from app.database.coordination import CoordinationRepository
from app.models.report_data import ReportMeta
from app.modules.marking.client import SHANGHAI, MarkingUnavailable, TimeBucket, collect
from app.modules.marking.contracts import MarkingPeriod, MarkingReport, MarkingTask, MarkingTime, MarkingTotals
from app.modules.reports.cache_policy import report_cache_seconds, report_refresh_seconds
from app.modules.reports.periods import previous_month
from app.modules.reports.snapshot_repository import ReportKey, ReportSnapshotRepository, fingerprint
from app.modules.reports.snapshots import ReportData, ReportSnapshotService, SnapshotRefreshBusy

SCOPE = '@marking'
MONTH = 'marking:month'


def summarize(tasks: list[MarkingTask], buckets: list[TimeBucket]) -> MarkingTotals:
    equipment = None
    if buckets:
        running = sum(b.running_seconds for b in buckets)
        idle = sum(b.idle_seconds for b in buckets)
        error = sum(b.error_seconds for b in buckets)
        equipment = MarkingTime(running=running, idle=idle, error=error, powered=running + idle + error,
                                marking=sum(b.marking_seconds for b in buckets))
    travel = [t.travel for t in tasks if t.travel is not None]
    return MarkingTotals(
        length=fsum(t.length for t in tasks) if tasks else None,
        sheets=len(tasks) if tasks else None,
        seconds=fsum(t.seconds for t in tasks) if tasks else None,
        travel=fsum(travel) if tasks and len(travel) == len(tasks) else None,
        utilization=100 * equipment.running / equipment.powered if equipment and equipment.powered else None,
        equipment=equipment,
    )


def month_payload(url: str, start: date, end: date) -> dict:
    tasks, buckets = collect(url, start, end)
    # Group after GUID and timestamp deduplication, using local completion dates.
    jobs: dict[str, list[MarkingTask]] = defaultdict(list)
    times: dict[str, list[TimeBucket]] = defaultdict(list)
    for task in tasks.values():
        jobs[task.finished_at.date().isoformat()].append(task)
    for stamp, bucket in buckets.items():
        times[stamp[:10]].append(bucket)
    return {
        'tasks': {guid: task.model_dump(mode='json') for guid, task in tasks.items()},
        'buckets': {stamp: bucket.model_dump(mode='json') for stamp, bucket in buckets.items()},
        'daily': {day: summarize(jobs[day], times[day]).model_dump() for day in jobs.keys() | times.keys()},
    }


def combine(days: list[MarkingTotals]) -> MarkingTotals:
    jobs = [day for day in days if day.sheets]
    times = [day.equipment for day in days if day.equipment is not None]
    equipment = None
    if times:
        equipment = MarkingTime(running=sum(t.running for t in times), idle=sum(t.idle for t in times),
                                error=sum(t.error for t in times), powered=sum(t.powered for t in times),
                                marking=sum(t.marking for t in times))
    travel = [day.travel for day in jobs if day.travel is not None]
    return MarkingTotals(
        length=fsum(day.length for day in jobs if day.length is not None) if jobs else None,
        sheets=sum(day.sheets for day in jobs if day.sheets is not None) if jobs else None,
        seconds=fsum(day.seconds for day in jobs if day.seconds is not None) if jobs else None,
        travel=fsum(travel) if jobs and len(travel) == len(jobs) else None,
        utilization=100 * equipment.running / equipment.powered if equipment and equipment.powered else None,
        equipment=equipment,
    )


def aggregate(data: list[ReportData[dict]], start: date, end: date, *, monthly: bool) -> MarkingReport:
    groups: dict[str, list[MarkingTotals]] = defaultdict(list)
    tasks = []
    days = []
    for part in data:
        tasks.extend(MarkingTask.model_validate(item) for item in part.payload['tasks'])
        for stamp, row in part.payload['daily'].items():
            totals = MarkingTotals.model_validate(row)
            days.append(totals)
            groups[stamp[:7] if monthly else stamp].append(totals)
    tasks.sort(key=lambda t: (t.started_at, t.finished_at, t.program))
    periods = []
    day = start
    while day <= end:
        key = day.isoformat()[:7] if monthly else day.isoformat()
        periods.append(MarkingPeriod(period=key, **combine(groups[key]).model_dump()))
        day = previous_month(day, -1) if monthly else day + timedelta(days=1)
    meta = dict(data[-1].meta)
    meta['data_as_of'] = min(d.meta['data_as_of'] for d in data)
    meta['expires_at'] = min(d.meta['expires_at'] for d in data)
    meta['data_version'] = fingerprint([start.isoformat(), end.isoformat(), *(d.meta['data_version'] for d in data)])
    for field in ('refreshing', 'stale', 'refresh_failed'):
        meta[field] = any(d.meta[field] for d in data)
    return MarkingReport(start=start, end=end, tasks=tasks, periods=periods,
                         meta=ReportMeta.model_validate({'report_data': meta}), **combine(days).model_dump())


class MarkingService:
    report_types = (MONTH,)

    def __init__(self, settings: Settings, repository: ReportSnapshotRepository, coordination: CoordinationRepository):
        self.url = settings.marking_api_base_url.rstrip('/') + '/'
        self.settings = replace(settings, device_id=SCOPE, timezone='Asia/Shanghai')
        self.snapshots = ReportSnapshotService(self.settings, repository, coordination,
                                               unavailable_errors=(MarkingUnavailable,))

    def source_identity(self) -> str:
        return fingerprint((SCOPE, self.url))

    def key(self, day: date) -> ReportKey:
        start = day.replace(day=1)
        end = previous_month(start, -1) - timedelta(days=1)
        return ReportKey(SCOPE, MONTH, start.isoformat(), end.isoformat(), {}, self.source_identity(), schema_version=2)

    def fetch_summary(self, report_type: str, query: dict, *, force: bool = False,
                      requested_at: float | None = None, project: Callable[[dict], dict] | None = None) -> ReportData[dict]:
        start, end = date.fromisoformat(query['start']), date.fromisoformat(query['end'])
        key = self.key(start)
        if report_type != MONTH or start.day != 1 or key.period_end != end.isoformat():
            raise ValueError('划线机采集范围必须为自然月')

        def load() -> dict:
            return month_payload(self.url, start, min(end, datetime.now(SHANGHAI).date()))

        return self.snapshots.read(key, load, background_only=True, background=requested_at is not None,
                                   force=force, requested_at=requested_at, expire_at_midnight=True, project=project)

    def refresh_summary(self, report_type: str, query: dict, *, requested_at: float | None = None) -> None:
        self.fetch_summary(report_type, query, force=True, requested_at=requested_at or time(),
                           project=lambda _: {})

    def refresh_plan(self) -> list[tuple[dict, int]]:
        today = datetime.now(SHANGHAI).date()
        current = self.snapshots.task_payload(self.key(today))
        previous = self.snapshots.task_payload(self.key(previous_month(today, 1)))
        return [(current, report_refresh_seconds(self.settings)),
                (previous, report_cache_seconds(self.settings, historical=True))]

    def report(self, start: date, end: date, *, monthly: bool, detail: bool, force: bool) -> MarkingReport:
        first, last = start.isoformat(), end.isoformat()

        def select(payload: dict) -> dict:
            return {
                'daily': {day: row for day, row in payload['daily'].items() if first <= day <= last},
                'tasks': [row for row in payload['tasks'].values()
                          if first <= row['finished_at'][:10] <= last] if detail else [],
            }

        data = []
        pending = False
        day = start.replace(day=1)
        while day <= end:
            query = self.snapshots.task_payload(self.key(day))['query']
            try:
                data.append(self.fetch_summary(MONTH, query, force=force, project=select))
            except SnapshotRefreshBusy:
                # Submit all cold months on the same request. Never return a partial sum.
                pending = True
            day = previous_month(day, -1)
        if pending:
            raise SnapshotRefreshBusy('划线机数据正在后台采集')
        return aggregate(data, start, end, monthly=monthly)

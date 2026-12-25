from collections import defaultdict
from datetime import date, datetime, time, timedelta
from time import time as timestamp
from typing import Literal
from zoneinfo import ZoneInfo

from app.config import Settings
from app.modules.reports.periods import recent_twelve_month_start
from app.modules.profile_cutting.activity import ProductionActivity, monthly_activity
from app.modules.profile_cutting.analysis import ProfileCuttingAnalysis
from app.modules.profile_cutting.contracts import (
    ProfileCuttingBucket, ProfileCuttingLot, ProfileCuttingMonthlyBucket, ProfileCuttingMonthlyReport, ProfileCuttingPeriod,
    ProfileCuttingReport, ProfileCuttingSummary, ProfileActivity, TaskStatus,
)
from app.modules.profile_cutting.repository import ProfileCuttingRepository
from app.modules.reports.cache_policy import report_cache_seconds, report_refresh_seconds
from app.modules.reports.snapshot_repository import ReportKey, fingerprint
from app.modules.reports.snapshots import ReportData, ReportSnapshotService, SnapshotRefreshBusy


LOT_REPORT = 'profile-cutting:lots'
MONTHLY_REPORT = 'profile-cutting:monthly'


def summarize(items: list[ProfileCuttingLot], activity: ProfileActivity) -> ProfileCuttingSummary:
    parts = [item.part_count for item in items if item.part_count is not None]
    lengths = [item.cut_length_m for item in items if item.cut_length_m is not None]
    holes = [item.hole_count for item in items if item.hole_count is not None]
    return ProfileCuttingSummary(
        activity=activity, lot_count=len(items), part_count=sum(parts) if parts or not items else None,
        cut_length_m=round(sum(lengths), 3) if lengths or not items else None,
        hole_count=sum(holes) if holes or not items else None,
        review_count=sum(item.needs_review for item in items),
    )


def task_seconds(lots: list[ProfileCuttingLot]) -> float | None:
    total = 0.0
    for lot in lots:
        if lot.started_at is None or lot.started_at > lot.completed_at:
            return None
        total += (lot.completed_at - lot.started_at).total_seconds()
    return total


def task_page(tasks: list[dict], status: TaskStatus | None, offset: int, size: int) -> tuple[list[dict], int]:
    """Page individual names without expanding the entire lot snapshot on every read."""
    rows = []
    total = 0
    for task in tasks:
        if status and task['status'] != status:
            continue
        names = task['task_names']
        count = len(names) or 1
        first = max(0, offset - total)
        stop = min(count, offset + size - total)
        for index in range(first, stop):
            rows.append({**task, 'task_names': names[index:index + 1]})
        total += count
    return rows, total


def trend_buckets(
    items: list[ProfileCuttingLot], start: date, end: date, granularity: Literal['hour', 'day'], production: ProductionActivity,
) -> list[ProfileCuttingBucket]:
    hourly = granularity == 'hour'
    step = timedelta(hours=1) if hourly else timedelta(days=1)
    grouped: dict[datetime, list[ProfileCuttingLot]] = defaultdict(list)
    for item in items:
        stamp = item.completed_at
        period = stamp.replace(hour=stamp.hour if hourly else 0, minute=0, second=0, microsecond=0, tzinfo=None)
        grouped[period].append(item)
    period = datetime.combine(start, time.min)
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    last_observed = max((*grouped, *production.periods), default=period - step) + step
    stop = min(datetime.combine(end + timedelta(days=1), time.min), max(now, last_observed))
    buckets = []
    while period < stop:
        buckets.append(ProfileCuttingBucket(period=period, **summarize(grouped.get(period, []), production.summary(period)).model_dump()))
        period += step
    return buckets


class ProfileCuttingService:
    report_types = (LOT_REPORT, MONTHLY_REPORT)

    def __init__(self, settings: Settings, repository: ProfileCuttingRepository, analysis: ProfileCuttingAnalysis,
                 snapshots: ReportSnapshotService) -> None:
        self.settings = settings
        self.repository = repository
        self.analysis = analysis
        self.snapshots = snapshots
        self.report_provider = self

    def _completed_lots(self, start: date, end: date, *, include_details: bool = False) -> list[ProfileCuttingLot]:
        items = []
        for row in self.repository.completed_lots(start, end + timedelta(days=1), include_details=include_details):
            parts = row.min_part_count if row.min_part_count == row.max_part_count else None
            holes = row.min_hole_count if row.min_hole_count == row.max_hole_count else None
            length = row.min_cut_length_mm if row.min_cut_length_mm == row.max_cut_length_mm else None
            started_at = row.started_at if row.started_at is not None and row.started_at <= row.completed_at else None
            items.append(ProfileCuttingLot(
                lot_no=row.lot_no, task_names=row.task_names, ship_no=row.ship_no, ship_name=row.ship_name, section_no=row.section_no,
                started_at=started_at, completed_at=row.completed_at, part_count=parts, hole_count=holes,
                cut_length_m=length / 1000 if length is not None else None,
                needs_review=None in (parts, holes, length),
            ))
        return items

    def _load_report(self, start: date, end: date) -> dict:
        items = self._completed_lots(start, end, include_details=True)
        granularity: Literal['hour', 'day'] = 'hour' if start == end else 'day'
        production = ProductionActivity(self.repository, start, end, granularity,
                                        datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None))
        period_tasks = production.tasks(self.repository, start, end, items)
        active_count = sum(task.status == 'active' for task in period_tasks)
        tasks = [task for task in period_tasks if task.completed_at is not None]
        summary = summarize(items, production.summary())
        trend = trend_buckets(items, start, end, granularity, production)
        exception_count = sum(task.status == 'exception' for task in tasks)
        # Coverage is published at minute precision for versioning, even if raw elapsed time changes more often.
        data_version = fingerprint((start.isoformat(), end.isoformat(), summary.model_dump(exclude={'activity': {'expected_seconds', 'coverage'}}),
                                    int(summary.activity.expected_seconds // 60), active_count, exception_count,
                                    [bucket.model_dump(mode='json', exclude={'activity': {'expected_seconds', 'coverage'}})
                                     for bucket in trend if bucket.lot_count or bucket.activity.observed_seconds
                                     or bucket.activity.completed_parts or bucket.activity.abnormal_parts
                                     or bucket.activity.unfinished_parts or bucket.activity.unidentified_samples]))
        return {'start': start.isoformat(), 'end': end.isoformat(), 'items': [row.model_dump(mode='json') for row in items],
                'active_count': active_count, 'exception_count': exception_count,
                'tasks': [task.model_dump(mode='json') for task in tasks],
                'timeline': [span.model_dump(mode='json') for span in production.timeline],
                'last_sample': production.last_sample.isoformat() if production.last_sample else None,
                'total': len(items), 'summary': summary.model_dump(), 'granularity': granularity,
                'trend': [bucket.model_dump(mode='json') for bucket in trend], 'data_version': data_version}

    def _load_monthly(self, start: date, end: date) -> dict:
        items = self._completed_lots(start, end)
        production = ProductionActivity(self.repository, start, end, 'month',
                                        datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None))
        grouped: dict[datetime, list[ProfileCuttingLot]] = defaultdict(list)
        for item in items:
            grouped[datetime(item.completed_at.year, item.completed_at.month, 1)].append(item)
        rows = []
        first_month = start.year * 12 + start.month - 1
        last_month = end.year * 12 + end.month - 1
        for index in range(last_month, first_month - 1, -1):
            year, month = divmod(index, 12)
            period = datetime(year, month + 1, 1)
            lots = grouped.get(period, [])
            rows.append(ProfileCuttingMonthlyBucket(
                period=period, task_seconds=task_seconds(lots),
                **summarize(lots, production.summary(period)).model_dump(),
            ).model_dump(mode='json'))
        return {'rows': rows}

    @staticmethod
    def monthly_periods(today: date) -> tuple[ProfileCuttingPeriod, ProfileCuttingPeriod]:
        month_start = today.replace(day=1)
        return (
            ProfileCuttingPeriod(start=recent_twelve_month_start(today), end=month_start - timedelta(days=1)),
            ProfileCuttingPeriod(start=month_start, end=today),
        )

    def source_identity(self) -> str:
        return fingerprint((self.settings.device_id, self.settings.source_fingerprint))

    def _key(self, report_type: str, period: ProfileCuttingPeriod) -> ReportKey:
        return ReportKey(self.settings.device_id, report_type, period.start.isoformat(), period.end.isoformat(),
                         {}, self.source_identity(), schema_version=5 if report_type == LOT_REPORT else 4)

    def fetch_summary(self, report_type: str, query: dict, *, force: bool = False, requested_at: float | None = None) -> ReportData:
        if report_type not in self.report_types:
            raise ValueError('型材切割报表类型不支持')
        period = ProfileCuttingPeriod.model_validate(query)
        loader = self._load_monthly if report_type == MONTHLY_REPORT else self._load_report
        page, page_size = query.get('page', 1), query.get('page_size', 20)

        def project(payload: dict) -> dict:
            if requested_at is not None:
                return {}
            if report_type == MONTHLY_REPORT:
                return payload
            offset = (page - 1) * page_size
            status = query.get('task_status')
            tasks, task_total = task_page(payload['tasks'], status, offset, page_size)
            return {**payload, 'task_total': task_total, 'task_status': status, 'tasks': tasks,
                    'items': payload['items'][offset:offset + page_size], 'page': page, 'page_size': page_size}

        return self.snapshots.read(self._key(report_type, period), lambda: loader(period.start, period.end),
                                   background_only=True, background=requested_at is not None, force=force,
                                   requested_at=requested_at, expire_at_midnight=True, project=project)

    def refresh_summary(self, report_type: str, query: dict, *, requested_at: float | None = None) -> None:
        self.fetch_summary(report_type, query, force=True, requested_at=requested_at if requested_at is not None else timestamp())

    def refresh_plan(self) -> list[tuple[dict, int]]:
        today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
        history, current = self.monthly_periods(today)
        interval = report_refresh_seconds(self.settings)
        periods = (
            (LOT_REPORT, ProfileCuttingPeriod(start=today, end=today), interval),
            (MONTHLY_REPORT, current, interval),
            (MONTHLY_REPORT, history, report_cache_seconds(self.settings, historical=True)),
        )
        return [(self.snapshots.task_payload(self._key(kind, period)), interval) for kind, period, interval in periods]

    def report(self, start: date, end: date, page: int, page_size: int, *, task_status: TaskStatus | None = None,
               force: bool = False) -> ProfileCuttingReport:
        data = self.fetch_summary(LOT_REPORT, {'start': start, 'end': end, 'page': page, 'page_size': page_size,
                                               'task_status': task_status}, force=force)
        payload = data.payload
        reason = self.analysis.unavailable_reason
        return ProfileCuttingReport.model_validate({
            **payload, 'analysis_enabled': reason is None, 'analysis_unavailable_reason': reason,
            'meta': {'report_data': {**data.meta, 'data_version': payload['data_version']}},
        })

    def monthly_report(self, *, force: bool = False) -> ProfileCuttingMonthlyReport:
        today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
        history_period, current_period = self.monthly_periods(today)
        try:
            history = self.fetch_summary(MONTHLY_REPORT, history_period.model_dump(), force=force)
        except SnapshotRefreshBusy:
            # Submit both cold ranges on the first request so one polling cycle can cover both.
            self.fetch_summary(MONTHLY_REPORT, current_period.model_dump(), force=force)
            raise
        current = self.fetch_summary(MONTHLY_REPORT, current_period.model_dump(), force=force)
        rows = [*current.payload['rows'], *history.payload['rows']]
        nonempty = [row for row in rows if row['lot_count']]
        summary: dict[str, int | float | None] = {
            'lot_count': sum(row['lot_count'] for row in nonempty),
            'review_count': sum(row['review_count'] for row in nonempty),
        }
        for field in ('part_count', 'cut_length_m', 'hole_count'):
            values = [row[field] for row in nonempty if row[field] is not None]
            summary[field] = sum(values) if values or not nonempty else None
        if summary['cut_length_m'] is not None:
            summary['cut_length_m'] = round(summary['cut_length_m'], 3)
        meta = {
            **current.meta,
            'data_version': fingerprint((history.meta['data_version'], current.meta['data_version'])),
            'data_as_of': min(history.meta['data_as_of'], current.meta['data_as_of']),
            'today_data_as_of': current.meta['data_as_of'],
            'refreshed_at': max(history.meta['refreshed_at'], current.meta['refreshed_at']),
            'expires_at': min(history.meta['expires_at'], current.meta['expires_at']),
            **{field: history.meta[field] or current.meta[field] for field in ('stale', 'refreshing', 'refresh_failed')},
        }
        return ProfileCuttingMonthlyReport.model_validate({
            'start': history_period.start, 'end': today, 'rows': rows, 'summary': {**summary, 'activity': monthly_activity(rows)}, 'meta': {'report_data': meta},
        })

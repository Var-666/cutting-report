"""Build a welding section from a single source snapshot."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from math import ceil, isclose
from typing import TypedDict
from zoneinfo import ZoneInfo

from app.core.sql_capacity import sql_identity
from app.modules.reports.closing_comparison import Window, comparison_column
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import WeldingService, read_welding_row
from app.modules.welding.shift_readings import shift_running_seconds


class ProductionJob(TypedDict):
    start: datetime | None
    end: datetime
    length: Decimal | None
    seconds: Decimal | None
    quality_reasons: list[str]
    id: int
    serial_number: str | None
    project_no: str | None
    weld_task_serial_number: int | None
    stations: list[dict]


def _waiting_hours(window: Window, rows: list[ProductionJob], running: dict[int, Decimal]) -> Decimal | None:
    intervals: dict[int, list[tuple[datetime, datetime]]] = defaultdict(list)
    used = dict.fromkeys(running, Decimal(0))
    for row in rows:
        start, end = row['start'], row['end']
        seconds = row['seconds']
        if start is None or seconds is None or not window[0] <= start < end:
            return None
        if seconds > Decimal(str((end - start).total_seconds())):
            return None
        stations = {station['device_no'] for station in row['stations']}
        if not stations or not stations <= running.keys():
            return None
        for station in stations:
            intervals[station].append((start, end))
            used[station] += seconds
    for station, spans in intervals.items():
        spans.sort()
        if any(left[1] > right[0] for left, right in zip(spans, spans[1:])) or used[station] > running[station]:
            return None
    return (sum(running.values(), Decimal(0)) - sum(used.values(), Decimal(0))) / 3600


def read_production_welding(
    service: WeldingService, window: Window, comparisons: list[tuple[str, str, Window, Window, Window]],
    step: timedelta, detail_limit: int,
) -> dict:
    cfg = service.settings
    source_zone = ZoneInfo(cfg.weld_db_timezone)
    zone = window[0].tzinfo
    query = WeldingQuery(start=window[0].astimezone(source_zone).date(), end=window[1].astimezone(source_zone).date())

    def bounds(span: Window) -> tuple[str, str]:
        start, end = span
        return (start.astimezone(source_zone).strftime('%Y-%m-%d %H:%M:%S'),
                end.astimezone(source_zone).strftime('%Y-%m-%d %H:%M:%S'))

    running = shift_running_seconds(service, window)
    repo = service.repository
    spans = dict.fromkeys([window, *(span for comparison in comparisons for span in comparison[2:])])
    with sql_identity(cfg.device_id), repo.client.snapshot() as session:
        ranges = {span: bounds(span) for span in spans}
        measured = repo.window_totals(session, query, tuple(ranges.values()))
        totals = {span: measured[period] for span, period in ranges.items()}
        raw_jobs, count = repo.jobs(session, query, bounds=ranges[window], limit=detail_limit + 1,
                                    total=int(totals[window]['job_count']))
        if count > detail_limit:
            raise ValueError('焊接作业超过综合报表明细上限，请缩小统计时段')
        if running is not None and repo.crosses_window_end(session, bounds(window)[1]):
            running = None

    summary = totals[window]
    if len(raw_jobs) != summary['job_count']:
        raise ValueError('焊接作业明细与汇总数量不一致')

    buckets = ceil((window[1] - window[0]) / step)
    counts = [0] * buckets
    lengths = [Decimal(0)] * buckets
    jobs: list[ProductionJob] = []
    issues = []
    devices = set(repo.device_nos)
    for raw in raw_jobs:
        row = read_welding_row(raw, 'jobs')
        # The production query selects jobs by valid completion time.
        assert row.end is not None
        job = ProductionJob(
            id=raw['id'], serial_number=raw['serial_number'], project_no=raw['project_no'],
            weld_task_serial_number=raw['weld_task_serial_number'], stations=raw['stations'],
            start=row.start.replace(tzinfo=source_zone).astimezone(zone) if row.start is not None else None,
            end=row.end.replace(tzinfo=source_zone).astimezone(zone),
            length=row.length, seconds=row.seconds, quality_reasons=row.quality_reasons,
        )
        jobs.append(job)
        index = (job['end'] - window[0]) // step
        counts[index] += 1
        if job['length'] is not None:
            lengths[index] += job['length']
        stations = {station['device_no'] for station in job['stations'] if station['device_no'] is not None}
        devices.update(stations)
        if job['quality_reasons']:
            equipment = f'设备 {next(iter(stations))}' if len(stations) == 1 else '协同或未识别工位'
            issues.append({
                'device_id': cfg.device_id, 'device': f'{cfg.device_name} · {equipment}', 'task_id': str(job['id']),
                'program': job['weld_task_serial_number'] or str(job['id']), 'time': job['end'],
                'reasons': job['quality_reasons'], 'impact': '、'.join(row.impacts),
                'work_time': job['seconds'], 'cut_length': None,
                'groove_length': None, 'weld_length': job['length'],
            })
    if not isclose(float(sum(lengths)), float(summary['weld_length_m']), rel_tol=1e-9, abs_tol=1e-7):
        raise ValueError('焊接分时长度与汇总不一致')
    columns = [
        comparison_column(label, baseline, current, prior,
                          {'weld_length_m': Decimal(str(totals[current]['weld_length_m']))},
                          {'weld_length_m': Decimal(str(totals[prior]['weld_length_m']))},
                          comparable=paired,
                          comparable_totals={'weld_length_m': Decimal(str(totals[paired]['weld_length_m']))})
        for label, baseline, current, prior, paired in comparisons
    ]
    return {
        'id': cfg.device_id, 'name': cfg.device_name, 'jobs': jobs, 'issues': issues,
        'length': Decimal(str(summary['weld_length_m'])), 'hours': Decimal(str(summary['working_hours'])),
        'parts': summary['involved_part_count'],
        'task_count': summary['job_count'], 'waiting': _waiting_hours(window, jobs, running) if running else None,
        'comparisons': columns, 'trend_counts': counts, 'trend_lengths': [float(value) for value in lengths],
        'equipment': [f'{cfg.device_name} · 设备 {device}' for device in sorted(devices)],
    }

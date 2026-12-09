"""Build a welding section from a single source snapshot."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from math import ceil, isclose
from zoneinfo import ZoneInfo

from app.core.sql_capacity import sql_identity
from app.modules.reports.closing_comparison import Window, comparison_column
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import WeldingService, mapped_row, number
from app.modules.welding.shift_readings import shift_running_seconds


def _waiting_hours(window: Window, rows: list[dict], running: dict[int, Decimal]) -> Decimal | None:
    intervals: dict[int, list[tuple[datetime, datetime]]] = defaultdict(list)
    used = dict.fromkeys(running, Decimal(0))
    for row in rows:
        start, end = row['start'], row['end']
        seconds = row['seconds']
        if start is None or seconds is None or not window[0] <= start < end or seconds <= 0:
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
        totals = {span: repo.summary(session, query, bounds=bounds(span)) for span in spans}
        raw_jobs, count = repo.jobs(session, query, bounds=bounds(window), limit=detail_limit + 1)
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
    jobs, issues = [], []
    devices = set(repo.device_nos)
    for raw in raw_jobs:
        row = mapped_row(raw, 'jobs')
        end = datetime.fromisoformat(raw['end_time']).replace(tzinfo=source_zone).astimezone(zone)
        start = None
        if '开始时间无效' not in row['quality_reasons']:
            start = datetime.fromisoformat(raw['start_time']).replace(tzinfo=source_zone).astimezone(zone)
        length = Decimal(str(raw['weld_lenght'])) / 1000 if number(raw['weld_lenght']) is not None else None
        seconds = Decimal(str(raw['used_time'])) if number(raw['used_time']) is not None else None
        index = (end - window[0]) // step
        counts[index] += 1
        if length is not None and length > 0:
            lengths[index] += length
        job = {**row, 'start': start, 'end': end, 'length': length, 'seconds': seconds}
        jobs.append(job)
        stations = {station['device_no'] for station in row['stations'] if station['device_no'] is not None}
        devices.update(stations)
        if row['quality_reasons']:
            equipment = f'设备 {next(iter(stations))}' if len(stations) == 1 else '协同或未识别工位'
            issues.append({
                'device_id': cfg.device_id, 'device': f'{cfg.device_name} · {equipment}', 'task_id': str(raw['id']),
                'program': raw.get('weld_task_serial_number') or str(raw['id']), 'time': end,
                'reasons': row['quality_reasons'], 'work_time': seconds, 'cut_length': None,
                'groove_length': None, 'weld_length': length,
            })
    if not isclose(float(sum(lengths)), float(summary['weld_length_m']), rel_tol=1e-9, abs_tol=1e-7):
        raise ValueError('焊接分时长度与汇总不一致')
    hours = sum((job['seconds'] for job in jobs if job['seconds'] is not None and job['seconds'] > 0),
                Decimal(0)) / 3600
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
        'length': sum(lengths), 'hours': hours, 'parts': summary['involved_part_count'],
        'task_count': summary['job_count'], 'waiting': _waiting_hours(window, jobs, running) if running else None,
        'comparisons': columns, 'trend_counts': counts, 'trend_lengths': [float(value) for value in lengths],
        'equipment': [f'{cfg.device_name} · 设备 {device}' for device in sorted(devices)],
    }

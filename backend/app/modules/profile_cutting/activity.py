from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from typing import Literal

from app.modules.profile_cutting.contracts import MachineSpan, ProfileActivity, ProfileCuttingLot, ProfileTask
from app.modules.profile_cutting.repository import ProfileCuttingRepository

STATES = {0: 'idle', 1: 'running', 2: 'paused', 3: 'alarm', 4: 'stopped', 99: 'powered'}


def activity(values: dict[str, float]) -> ProfileActivity:
    durations = {name: round(values[name], 6) for name in STATES.values()}
    observed = sum(durations.values())
    missing_length = int(values['missing_length'])
    has_known_length = values.get('length_count', 0) > 0 or missing_length == 0
    return ProfileActivity.model_validate({
        **durations, 'completed_parts': values['completed_parts'], 'abnormal_parts': values['abnormal_parts'],
        'unfinished_parts': values['unfinished_parts'],
        'part_length_m': round(values['length_mm'] / 1000, 3) if has_known_length else None,
        'observed_seconds': observed, 'expected_seconds': values['expected'],
        'coverage': round(100 * observed / values['expected'], 4) if values['expected'] else None,
        'unidentified_samples': values['unidentified_samples'], 'recovered_parts': values['recovered_parts'],
        'missing_length_count': missing_length,
        'utilization': round(100 * durations['running'] / observed, 2) if observed else None,
    })


def monthly_activity(rows: list[dict]) -> ProfileActivity:
    values: dict[str, float] = defaultdict(float)
    for row in rows:
        item = row['activity']
        for key in (*STATES.values(), 'completed_parts', 'abnormal_parts', 'unfinished_parts'):
            values[key] += item[key]
        values['expected'] += item['expected_seconds']
        values['unidentified_samples'] += item['unidentified_samples']
        values['recovered_parts'] += item['recovered_parts']
        values['missing_length'] += item.get('missing_length_count', 0)
        if item['part_length_m'] is not None:
            values['length_mm'] += round(item['part_length_m'] * 1000)
            values['length_count'] += 1
    return activity(values)


class ProductionActivity:
    def __init__(self, repository: ProfileCuttingRepository, start: date, end: date,
                 granularity: Literal['hour', 'day', 'month'], now: datetime):
        self.periods: dict[datetime, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.timeline: list[MachineSpan] = []
        self.last_sample: datetime | None = None
        self.lot_parts: Counter[str] = Counter()
        first = datetime.combine(start, time.min)
        exclusive = end + timedelta(days=1)
        stop = min(datetime.combine(exclusive, time.min), now)
        devices: dict[date, set[float | None]] = defaultdict(set)

        def period(stamp: datetime) -> datetime:
            return stamp.replace(day=1 if granularity == 'month' else stamp.day,
                                 hour=stamp.hour if granularity == 'hour' else 0, minute=0, second=0, microsecond=0)

        for event in repository.events(start, exclusive):
            if event.sampled is not None:
                self.periods[period(event.sampled)]['unidentified_samples'] += event.unidentified
                continue
            for stamp, name in ((event.abnormal_at, 'abnormal_parts'), (event.unfinished_at, 'unfinished_parts')):
                if stamp is not None and stamp >= first:
                    self.periods[period(stamp)][name] += 1
            if event.done_at is not None and event.done_at >= first:
                bucket = self.periods[period(event.done_at)]
                bucket['completed_parts'] += 1
                if event.lot_no:
                    self.lot_parts[event.lot_no] += 1
                if any(stamp is not None and stamp < event.done_at
                       for stamp in (event.abnormal_at, event.unfinished_at)):
                    bucket['recovered_parts'] += 1
                if event.length_mm is None:
                    bucket['missing_length'] += 1
                else:
                    bucket['length_mm'] += event.length_mm
                    bucket['length_count'] += 1

        for span in repository.spans(start, exclusive):
            if span.sampled >= first and (self.last_sample is None or span.sampled > self.last_sample):
                self.last_sample = span.sampled
            if first <= span.sampled < stop:
                devices[span.sampled.date()].add(span.machine)
            if span.code not in STATES or span.ended is None:
                continue
            cursor, finish = max(first, span.began), min(stop, span.ended)
            if cursor >= finish:
                continue
            if granularity == 'hour':
                self.timeline.append(MachineSpan(device=str(span.machine).removesuffix('.0') if span.machine is not None else '—',
                                                 state=span.code, start=cursor, end=finish))
            while cursor < finish:
                key = period(cursor)
                devices[cursor.date()].add(span.machine)
                boundary = key + timedelta(hours=1) if granularity == 'hour' else datetime.combine(
                    cursor.date() + timedelta(days=1), time.min)
                right = min(boundary, finish)
                self.periods[key][STATES[span.code]] += (right - cursor).total_seconds()
                cursor = right

        # Count elapsed calendar time, not future hours or assumed shifts. Use the
        # same device-day denominator whether reading a day, range or whole month.
        cursor = first
        step = timedelta(hours=1) if granularity == 'hour' else timedelta(days=1)
        while cursor < stop:
            right = min(cursor + step, stop)
            self.periods[period(cursor)]['expected'] += (right - cursor).total_seconds() * max(1, len(devices[cursor.date()]))
            cursor = right

    def summary(self, key: datetime | None = None) -> ProfileActivity:
        if key is not None:
            return activity(self.periods.get(key, defaultdict(float)))
        totals: dict[str, float] = defaultdict(float)
        for values in self.periods.values():
            for name, value in values.items():
                totals[name] += value
        return activity(totals)

    def tasks(self, repository: ProfileCuttingRepository, start: date, end: date,
              lots: list[ProfileCuttingLot]) -> list[ProfileTask]:
        completed = {lot.lot_no: lot for lot in lots}
        tasks = []
        for row in repository.progress(start, end + timedelta(days=1)):
            lot = completed.get(row.lot_no)
            count = lot.part_count if lot else row.part_count
            done = None if row.missing_id or (lot is not None and not row.has_events) else row.done
            conflict = done is not None and count is not None and (done > count or (lot is not None and count != done))
            review = row.missing_id or conflict or (lot.needs_review if lot else count is None)
            if done is not None and count is not None and done > count:
                done = None
            tasks.append(ProfileTask(
                carried=row.last_seen.date() < start, last_seen=row.last_seen,
                lot_no=row.lot_no, task_names=lot.task_names if lot else ([row.task_name] if row.task_name else []),
                ship_no=lot.ship_no if lot else row.ship_no, ship_name=lot.ship_name if lot else row.ship_name,
                section_no=lot.section_no if lot else row.section_no,
                started_at=lot.started_at if lot else row.started_at, completed_at=row.completed_at,
                cut_length_m=lot.cut_length_m if lot else None, hole_count=lot.hole_count if lot else None,
                part_count=count, completed_parts=done, period_parts=self.lot_parts[row.lot_no], needs_review=review,
                status='exception' if row.abnormal or review else 'completed' if row.completed_at else 'active',
            ))
        return tasks

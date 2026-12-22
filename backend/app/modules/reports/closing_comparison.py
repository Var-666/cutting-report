"""Equal-progress comparisons for production days and calendar periods."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime, time, timedelta, tzinfo
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal, TypeVar
from zoneinfo import ZoneInfo


CUTOFF = time(17)
DAY = timedelta(days=1)
Window = tuple[datetime, datetime]
Totals = dict[str, Decimal | int | None]
ClosingGrouping = Literal["day_week_month", "month_quarter_year"]


def change_percent(current: Decimal | int | float | None, previous: Decimal | int | float | None) -> float | None:
    if current is None or previous is None or previous <= 0:
        return None
    baseline = Decimal(str(previous))
    return float((Decimal(str(current)) - baseline) * 100 / baseline)


_MISSING_FIELDS = {
    "task_count": (),
    "cut_length_m": ("missing_length", "missing_cut_length_count"),
    "work_time_seconds": ("missing_time",),
    "groove_length_m": ("missing_groove_length_count",),
}


def missing_count(totals: dict, field: str) -> int:
    return max((totals.get(key) or 0 for key in _MISSING_FIELDS[field]), default=0)


def production_changes(current: dict, previous: dict | None) -> dict[str, float | None]:
    changes = {}
    for field in _MISSING_FIELDS:
        if field not in current:
            continue
        value = current[field]
        incomplete = missing_count(current, field) or (previous and missing_count(previous, field))
        if incomplete or (field == "work_time_seconds" and value is not None and value < 0):
            value = None
        changes[field] = change_percent(value, previous[field] if previous else None)
    return changes


def signed_change(rate: float) -> str:
    if rate == 0:
        return "0.0%"
    if abs(rate) < 0.1:
        return "↑ <0.1%" if rate > 0 else "↓ <0.1%"
    delta = Decimal(str(rate)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{delta:+.1f}%"


def business_day_window(start: date, end: date, zone: tzinfo) -> Window:
    return datetime.combine(start - DAY, CUTOFF, zone), datetime.combine(end, CUTOFF, zone)


def closing_bucket(stamp: datetime) -> datetime:
    return stamp.replace(hour=17 if stamp.hour >= 17 else 0, minute=0, second=0, microsecond=0)


_Amount = TypeVar("_Amount", int, Decimal, int | Decimal)


def complete_sum(values: Iterable[_Amount | None], zero: _Amount) -> _Amount | None:
    """A period total is comparable only when every measurement is present."""
    total = zero
    for value in values:
        if value is None:
            return None
        total += value
    return total


def partial_sum(values: Iterable[_Amount | None], zero: _Amount) -> _Amount | None:
    """Sum available measurements while retaining unknown when none are present."""
    seen_value = False
    seen_row = False
    total = zero
    for value in values:
        seen_row = True
        if value is None:
            continue
        seen_value = True
        total += value
    if seen_value:
        return total
    return None if seen_row else zero


def sum_closing_totals(window: Window, buckets: Mapping[datetime, Mapping[str, Decimal | int | None]], metrics: Iterable[str]) -> Totals:
    start, end = window
    included = [values for stamp, values in buckets.items() if start <= stamp < end]
    return {key: complete_sum((row[key] for row in included), 0) for key in metrics}


def closing_comparison(
    start_date: date,
    end_date: date,
    reference_at: datetime,
    timezone: str | tzinfo,
    load_totals: Callable[[tuple[Window, ...]], dict[Window, Totals]],
    *,
    grouping: ClosingGrouping = "day_week_month",
) -> list[dict]:
    zone = ZoneInfo(timezone) if isinstance(timezone, str) else timezone
    local = reference_at.astimezone(zone) if reference_at.tzinfo else reference_at.replace(tzinfo=zone)
    latest_closed_day = local.date() - DAY if local.time() < CUTOFF else local.date()
    day = min(end_date, latest_closed_day)
    if day < start_date or day < date(1, 3, 1):
        return []
    if grouping == "month_quarter_year" and day.year <= 2:
        return []

    calendar_end = day if day == local.date() else day + DAY

    def calendar_period(label: str, comparison_label: str, first: date, prior_first: date):
        prior_end = min(prior_first + (calendar_end - first), first)
        comparable_end = first + (prior_end - prior_first)
        start = datetime.combine(first, time.min, zone)
        return (label, comparison_label, (start, datetime.combine(calendar_end, time.min, zone)),
                (datetime.combine(prior_first, time.min, zone), datetime.combine(prior_end, time.min, zone)),
                (start, datetime.combine(comparable_end, time.min, zone)))

    today = "今日" if day == local.date() else "当日"
    current_day = business_day_window(day, day, zone)
    previous_day = day - DAY
    daily = (today, "上一业务日", current_day, business_day_window(previous_day, previous_day, zone), current_day)
    month = day.replace(day=1)
    prior_month = (month - DAY).replace(day=1)
    if grouping == "month_quarter_year":
        quarter = month.replace(month=(month.month - 1) // 3 * 3 + 1)
        prior_quarter_end = quarter - DAY
        prior_quarter = prior_quarter_end.replace(month=prior_quarter_end.month - 2, day=1)
        year = month.replace(month=1)
        periods = (
            daily,
            calendar_period("本月", "上月同期", month, prior_month),
            calendar_period("本季度", "上季度同期", quarter, prior_quarter),
            calendar_period("本年", "上年同期", year, year.replace(year=year.year - 1)),
        )
    else:
        week = day - timedelta(days=day.weekday())
        periods = (
            daily,
            calendar_period("本周累计", "上周同期", week, week - timedelta(days=7)),
            calendar_period("本月累计", "上月同期", month, prior_month),
        )
    windows = tuple(dict.fromkeys(item for _, _, current, previous, comparable in periods for item in (current, previous, comparable)))
    totals = load_totals(windows)

    return [comparison_column(label, baseline, current, previous, totals[current], totals[previous],
                              comparable=comparable, comparable_totals=totals[comparable])
            for label, baseline, current, previous, comparable in periods]


def comparison_column(label: str, comparison_label: str, current: Window, previous: Window,
                      totals: Totals, previous_totals: Totals, *,
                      comparable: Window | None = None, comparable_totals: Totals | None = None) -> dict:
    comparable = current if comparable is None else comparable
    comparable_totals = totals if comparable_totals is None else comparable_totals
    changes = {}
    for metric, baseline in previous_totals.items():
        value = comparable_totals[metric]
        changes[metric] = None
        if (rate := change_percent(value, baseline)) is not None:
            changes[metric] = signed_change(rate)
    return {
        "label": label, "comparison_label": comparison_label,
        "start": current[0], "end": current[1], "comparable_end": comparable[1],
        "comparison_start": previous[0], "comparison_end": previous[1],
        "totals": totals, "previous_totals": previous_totals, "comparable_totals": comparable_totals,
        "changes": changes,
    }

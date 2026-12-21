"""Calendar periods shared by report queries, analysis, refresh and export."""
from collections.abc import Callable
from datetime import date, timedelta
from typing import Generic, TypedDict, TypeVar


MAX_REPORT_RANGE_DAYS = 366


def validate_report_range(start_date: date, end_date: date) -> None:
    if end_date < start_date:
        raise ValueError("结束日期不能早于开始日期")
    if (end_date - start_date).days >= MAX_REPORT_RANGE_DAYS:
        raise ValueError(f"查询区间最长为 {MAX_REPORT_RANGE_DAYS} 天")
    if not 1900 <= start_date.year <= 2100 or not 1900 <= end_date.year <= 2100:
        raise ValueError("日期需在 1900—2100 年之间")


def validate_monthly_range(start_date: date, end_date: date) -> None:
    if end_date < start_date:
        raise ValueError("结束日期不能早于开始日期")
    month_count = (
        (end_date.year - start_date.year) * 12
        + end_date.month - start_date.month + 1
    )
    if month_count > 12:
        raise ValueError("月度汇总区间最长为 12 个月")
    if not 1900 <= start_date.year <= 2100 or not 1900 <= end_date.year <= 2100:
        raise ValueError("日期需在 1900—2100 年之间")


def previous_month(value: date, months: int) -> date:
    year, month = divmod(value.year * 12 + value.month - 1 - months, 12)
    return date(year, month + 1, 1)


def recent_twelve_month_start(end: date) -> date:
    return previous_month(end, 11)


def previous_year_date(value: date) -> date:
    try:
        return value.replace(year=value.year - 1)
    except ValueError:
        return value.replace(year=value.year - 1, day=28)


def period_label(start: date, end: date) -> str:
    return start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"


def summary_filters(start: date, end: date) -> dict[str, str]:
    return {"summary_period_start": start.isoformat(), "summary_period_end": end.isoformat()}


def previous_equal_range(start_date: date, end_date: date) -> tuple[date, date]:
    length = end_date - start_date + timedelta(days=1)
    previous_end = start_date - timedelta(days=1)
    return previous_end - length + timedelta(days=1), previous_end


def comparison_periods(start: date, end: date) -> tuple[tuple[date, date], tuple[date, date]]:
    return previous_equal_range(start, end), (previous_year_date(start), previous_year_date(end))


Record = TypeVar("Record")


class ComparisonInputs(TypedDict, Generic[Record]):
    comparison_records: list[Record] | None
    comparison_date: str | None
    year_ago_records: list[Record] | None
    year_ago_date: str | None


def comparison_inputs(
    start: date, end: date, load: Callable[[date, date], list[Record] | None],
) -> ComparisonInputs[Record]:
    """Load the preceding period and last year's dates, preserving absent daily reports."""
    previous, last_year = comparison_periods(start, end)
    prior_rows = load(*previous)
    year_rows = load(*last_year)
    return {
        "comparison_records": prior_rows,
        "comparison_date": period_label(*previous) if prior_rows is not None else None,
        "year_ago_records": year_rows,
        "year_ago_date": period_label(*last_year) if year_rows is not None else None,
    }

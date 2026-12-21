from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.modules.automation.routes import SchedulePayload
from app.modules.automation.schedules import query_window_for, report_date_for
from app.modules.production_reports.comprehensive import comparison_windows

ZONE = ZoneInfo("Asia/Shanghai")
NIGHT = dict(start_day=-1, start_time="17:00", end_day=0, end_time="07:00")
SCHEDULE = dict(
    device_id="Cutter01",
    name="跨夜报表",
    report_type="workshop",
    report_period="custom_time",
    run_time="07:10",
    recipients=["manager@example.com"],
    query_window=NIGHT,
)


@pytest.mark.parametrize("hour,start,end", [(6, 28, 29), (7, 29, 1)])
def test_manual_night_report_uses_the_last_completed_shift_even_on_leap_day(hour, start, end):
    schedule = SchedulePayload.model_validate(SCHEDULE).model_dump()
    anchor = datetime(2024, 3, 1, hour, tzinfo=ZONE)
    window = query_window_for(schedule, anchor)
    assert window == (
        datetime(2024, 2, start, 17, tzinfo=ZONE),
        datetime(2024, 3 if end == 1 else 2, end, 7, tzinfo=ZONE),
    )
    assert report_date_for(schedule, anchor, window=window) == window[1].date()


def test_midnight_end_belongs_to_the_previous_production_day():
    anchor = datetime(2024, 3, 1, 7, tzinfo=ZONE)
    schedule = SchedulePayload.model_validate(
        {**SCHEDULE, "query_window": {**NIGHT, "end_time": "00:00"}}
    ).model_dump()
    window = query_window_for(schedule, anchor)
    assert report_date_for(schedule, anchor, window=window) == date(2024, 2, 29)


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(dict(run_time="06:59"), id="shift-still-running"),
        pytest.param(dict(query_window={**NIGHT, "start_day": 0}), id="reversed-window"),
        pytest.param(dict(report_type="equipment"), id="unsupported-report"),
    ],
)
def test_invalid_shift_cannot_be_scheduled(change):
    with pytest.raises(ValidationError):
        SchedulePayload.model_validate({**SCHEDULE, **change})


def test_calendar_comparison_uses_the_exact_end_and_equal_progress_for_short_months():
    start = datetime(2025, 3, 30, 17, tzinfo=ZONE)
    end = datetime(2025, 4, 1, tzinfo=ZONE)
    _, week, month = comparison_windows((start, end))

    assert week[2] == (datetime(2025, 3, 31, tzinfo=ZONE), end)
    assert month[2] == (datetime(2025, 3, 1, tzinfo=ZONE), end)
    assert month[3] == (datetime(2025, 2, 1, tzinfo=ZONE), datetime(2025, 3, 1, tzinfo=ZONE))
    assert month[4][1] == datetime(2025, 3, 29, tzinfo=ZONE)

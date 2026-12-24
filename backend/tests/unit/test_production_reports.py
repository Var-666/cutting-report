"""统计口径取自《功能与接口参考》，预期值由原始数量和时间独立计算。"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.models.domain import SummaryBaseRecord, WorkshopRecord
from app.modules.cutting.range_reports import validate_task_range
from app.modules.cutting.statistics import (
    StatisticsService,
    task_period_totals,
    task_quality_issues,
    task_totals,
)
from app.modules.energy.meter import interval_consumption, make_series
from app.modules.pdm.statistics import counts
from app.modules.profile_cutting.activity import activity, monthly_activity
from app.modules.reports.periods import validate_monthly_range, validate_report_range
from app.modules.reports.closing_comparison import (
    business_day_window,
    change_percent,
    partial_sum,
    sum_closing_totals,
)
from app.modules.cutting.leadership import LeadershipReportService
from app.models.domain import LeadershipPeriodRecord


def test_cutoff_at_1700_attributes_each_completed_job_to_one_report() -> None:
    zone = ZoneInfo("Asia/Shanghai")
    cutoff = datetime(2026, 10, 8, 17, tzinfo=zone)
    buckets = {
        cutoff - timedelta(days=1): {"task_count": 3},
        cutoff - timedelta(hours=17): {"task_count": 2},
        cutoff: {"task_count": 7},
    }
    totals = []
    for day in [date(2026, 10, 8), date(2026, 10, 9)]:
        window = business_day_window(day, day, zone)
        totals.append(sum_closing_totals(window, buckets, ["task_count"])["task_count"])
    assert totals == [5, 7]


def test_missing_length_blocks_management_total_but_not_measured_workshop_subtotal() -> None:
    rows = [
        ("A", "P", None, None, "NC", Decimal("2.5"), Decimal("0"), Decimal(90)),
        ("B", "P", None, None, "NC", None, Decimal("1.2"), Decimal(60)),
    ]
    management = task_totals([SummaryBaseRecord(*r) for r in rows])
    workshop = task_period_totals([WorkshopRecord(*r) for r in rows])
    assert management == dict(
        task_count=2, cut_length_m=None, groove_length_m=Decimal("1.2"), work_time_seconds=150
    )
    assert workshop == dict(
        task_count=2, cut_length_m=Decimal("2.5"), work_time_seconds=150, missing_length=1, missing_time=0
    )


def test_partial_sum_keeps_known_measurements_when_some_are_missing() -> None:
    assert partial_sum([Decimal("2.5"), None, Decimal("1.2")], Decimal(0)) == Decimal("3.7")
    assert partial_sum([None], Decimal(0)) is None
    assert partial_sum([], Decimal(0)) == Decimal(0)


def test_leadership_period_total_exposes_partial_lengths_and_missing_counts() -> None:
    total = LeadershipReportService._total(
        date(2026, 12, 1),
        [
            LeadershipPeriodRecord(date(2026, 12, 1), 2, Decimal("2.5"), Decimal("1.0"), 60, missing_cut_length_count=1),
            LeadershipPeriodRecord(date(2026, 12, 2), 1, None, Decimal("0.5"), 30, missing_groove_length_count=1),
        ],
    )
    assert total.cut_length_m == Decimal("2.5")
    assert total.groove_length_m == Decimal("1.5")
    assert total.missing_cut_length_count == 1
    assert total.missing_groove_length_count == 1


def test_multiple_quality_flags_count_one_task_and_do_not_flag_bevel_only_work() -> None:
    suspect = WorkshopRecord("short", None, None, None, None, Decimal(0), Decimal(0), Decimal(30))
    bevel = WorkshopRecord("bevel", None, None, None, None, Decimal(0), Decimal(8), Decimal(60))
    issues = task_quality_issues([suspect, bevel])
    assert [(task.task_id, len(reasons)) for task, reasons, _ in issues] == [("short", 2)]


@pytest.mark.parametrize(
    "current,previous,rate",
    [
        pytest.param(0, 20, -100, id="measured-zero"),
        pytest.param(20, 0, None, id="zero-baseline"),
        pytest.param(None, 20, None, id="missing-current"),
        pytest.param(20, None, None, id="missing-baseline"),
        pytest.param(10001, 10000, 0.01, id="small-positive-change"),
    ],
)
def test_comparison_distinguishes_zero_from_missing(current, previous, rate) -> None:
    assert change_percent(current, previous) == rate


def test_profile_utilization_is_weighted_by_observed_time_not_days() -> None:
    short = activity(defaultdict(float, running=600, expected=3600, completed_parts=1, length_mm=1200))
    long = activity(defaultdict(float, running=600, idle=1800, expected=3600, completed_parts=1, missing_length=1))
    month = monthly_activity([{"activity": day.model_dump()} for day in (short, long)])
    assert month.utilization == 40
    assert month.coverage == pytest.approx(41.6667)
    assert month.part_length_m == 1.2
    assert month.missing_length_count == 1


def test_empty_months_do_not_turn_missing_part_lengths_into_measured_zero() -> None:
    empty = activity(defaultdict(float))
    unknown = activity(defaultdict(float, completed_parts=2, missing_length=2))
    zero = activity(defaultdict(float, completed_parts=1, length_mm=0))
    months = [{"activity": row.model_dump()} for row in [unknown, *([empty] * 11)]]
    total = monthly_activity(months)
    assert total.completed_parts == total.missing_length_count == 2
    assert total.part_length_m is None
    months[-1] = {"activity": zero.model_dump()}
    assert monthly_activity(months).part_length_m == 0


def test_css_completion_uses_document_counts_and_no_rate_for_empty_group() -> None:
    projects = [dict(total=1, completed=1, on_time=1), dict(total=9, completed=4, on_time=2)]
    assert counts(projects) == dict(total=10, completed=5, on_time=3, total_rate=50, on_time_rate=30)
    empty = counts([])
    assert empty["total_rate"] is None and empty["on_time_rate"] is None


@pytest.mark.parametrize(
    "end_value,seconds,estimate,status,amount",
    [
        pytest.param(10, 180, False, "measured", 0, id="measured-zero"),
        pytest.param(9, 180, True, "counter_reset", None, id="meter-reset"),
        pytest.param(15, 181, False, "gap", None, id="incomplete-hour"),
        pytest.param(15, 181, True, "estimated", 5, id="task-uses-cumulative-delta"),
    ],
)
def test_meter_quality_controls_whether_consumption_can_be_reported(
    end_value: int,
    seconds: int,
    estimate: bool,
    status: str,
    amount: int | None,
) -> None:
    start = datetime(2026, 10, 1)
    end = start + timedelta(seconds=seconds)
    series = make_series(
        [dict(MfId="electric", Mt=start, Mv=10), dict(MfId="electric", Mt=end, Mv=end_value)],
        ["electric"],
        "Asia/Shanghai",
    )
    result = interval_consumption(
        series["electric"], start, end, interpolate=True, max_gap_seconds=180, estimate=estimate
    )
    assert (result["status"], result["value"]) == (status, amount)


def test_meter_interpolates_both_boundaries_across_midnight() -> None:
    start = datetime(2026, 10, 1, 23, 59)
    samples = [("2026-10-01T15:58:00Z", 10), ("2026-10-01T16:00:00Z", 14), ("2026-10-01T16:02:00Z", 22)]
    readings = make_series([dict(MfId="gas", Mt=t, Mv=v) for t, v in samples], ["gas"], "Asia/Shanghai")
    result = interval_consumption(
        readings["gas"], start, start + timedelta(minutes=2), interpolate=True, max_gap_seconds=180
    )
    assert (result["start_reading"], result["end_reading"], result["value"]) == (12, 18, 6)
    assert result["status"] == "interpolated"


@pytest.mark.parametrize(
    "left,right,status",
    [
        pytest.param(-900, 60, "measured", id="both-sides-within-their-own-limits"),
        pytest.param(-900, 181, "gap", id="new-sampling-over-three-minutes"),
        pytest.param(-1801, 60, "gap", id="legacy-sampling-over-thirty-minutes"),
    ],
)
def test_sampling_transition_validates_each_side(left, right, status):
    change = datetime(2026, 9, 4)
    start, end = (change + timedelta(seconds=value) for value in (left, right))
    points = ([(start, Decimal(100)), (end, Decimal(110))], False)
    result = interval_consumption(
        points,
        start,
        end,
        max_gap_seconds=1800,
        interpolate=True,
        sampling_change_at=change,
        new_max_gap_seconds=180,
    )
    assert result["status"] == status
    assert result["value"] == (Decimal(10) if status == "measured" else None)


def test_estimation_does_not_hide_counter_reset_after_a_long_gap_or_same_time_conflict():
    start = datetime(2026, 10, 1)
    rows = [
        {"MfId": "gas", "Mt": start + timedelta(minutes=i), "Mv": value}
        for i, value in [(0, 100), (4, 110), (6, 99)]
    ]

    def calc(data):
        return interval_consumption(
            make_series(data, ("gas",), "Asia/Shanghai")["gas"],
            start,
            start + timedelta(minutes=6),
            max_gap_seconds=180,
            interpolate=True,
            estimate=True,
        )

    assert calc(rows)["status"] == "counter_reset"
    assert calc(rows[:2] + [{**rows[1], "Mv": 120}])["status"] == "invalid_reading"


def test_estimation_respects_interpolation_disabled_and_applies_factor_once():
    start = datetime(2026, 10, 1)
    rows = [
        {"MfId": "gas", "Mt": start + timedelta(seconds=30 + i * 60), "Mv": 100 + i * 2} for i in range(2)
    ]
    series = make_series(rows, ("gas",), "Asia/Shanghai")["gas"]
    end = start + timedelta(minutes=2)
    strict = interval_consumption(series, start, end, max_gap_seconds=180, interpolate=False, estimate=True)
    assert strict["value"] is None and strict["status"] == "missing"
    estimated = interval_consumption(
        series, start, end, max_gap_seconds=180, interpolate=True, estimate=True, factor=Decimal("2")
    )
    assert estimated["value"] == Decimal("8")


@pytest.mark.parametrize(
    "validate,start,last",
    [
        pytest.param(validate_report_range, date(2024, 1, 1), date(2024, 12, 31), id="366-days"),
        pytest.param(validate_monthly_range, date(2024, 2, 29), date(2025, 1, 31), id="12-calendar-months"),
        pytest.param(validate_task_range, date(2024, 2, 15), date(2024, 3, 16), id="31-energy-days"),
    ],
)
def test_report_limits_include_both_endpoints(validate, start: date, last: date) -> None:
    validate(start, last)
    with pytest.raises(ValueError):
        validate(start, last + timedelta(days=1))
    with pytest.raises(ValueError):
        validate(last, start)


def test_unfiltered_length_inputs_do_not_offset_production_or_create_a_rate():
    readings = [("A", 12, 8), ("B", -5, -6), ("C", 0, 0)]
    rows = [SummaryBaseRecord(key, "P", None, None, None, Decimal(cut), Decimal(groove), Decimal(60))
            for key, cut, groove in readings]
    summary = StatisticsService().calculate(rows).summary
    assert (summary.total_cut_length, summary.total_groove_length) == (12, 8)
    assert (summary.avg_cut_length, summary.avg_groove_length) == (6, 4)
    assert (summary.min_cut_length, summary.min_groove_length) == (0, 0)
    totals = task_totals(rows)
    assert totals == dict(task_count=3, cut_length_m=None, groove_length_m=None, work_time_seconds=180)
    assert rows[1].cut_length == -5

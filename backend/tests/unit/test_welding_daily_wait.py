from datetime import date

from app.modules.welding.contracts import WeldingDailyWait, WeldingDailyWaitRow


def device(number: int, power: float | None, welding: float | None, waiting: float | None) -> WeldingDailyWaitRow:
    return WeldingDailyWaitRow(
        device_no=number, data_as_of=None, power_on_hours=power, welding_hours=welding, waiting_hours=waiting,
    )


def test_daily_utilization_uses_total_power_time_and_keeps_real_zeroes() -> None:
    report = WeldingDailyWait(production_date=date(2026, 8, 18), rows=[
        device(0, 2, 2, 0),
        device(1, 6, 0, 6),
        device(2, 0, 0, 0),
        device(3, 1, 2, None),
        device(4, None, 1, None),
        device(5, 9, None, None),
    ])
    assert [row.utilization for row in report.rows] == [100, 0, None, None, None, None]
    assert report.summary.model_dump() == {
        "valid_device_count": 2, "power_on_hours": 8, "welding_hours": 2, "waiting_hours": 6, "utilization": 25,
    }


def test_no_usable_device_does_not_imply_zero_utilization_or_wait() -> None:
    for rows in ([], [device(0, 0, 0, 0), device(1, 2, None, None)]):
        report = WeldingDailyWait(production_date=date(2026, 8, 18), rows=rows)
        assert report.summary.valid_device_count == 0
        assert report.summary.utilization is None
        assert report.summary.waiting_hours is None

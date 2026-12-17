from contextlib import nullcontext
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo


from app.modules.reports.generation.comprehensive import _trend_labels, comparison_windows
from app.modules.welding import shift_readings


ZONE = ZoneInfo("Asia/Shanghai")
START = datetime(2025, 11, 24, 17, tzinfo=ZONE)
END = datetime(2025, 11, 25, 7, tzinfo=ZONE)


def test_calendar_comparison_uses_the_exact_end_and_equal_progress_for_short_months():
    start = datetime(2025, 3, 30, 17, tzinfo=ZONE)
    end = datetime(2025, 4, 1, tzinfo=ZONE)
    day, week, month = comparison_windows((start, end))
    assert day[0] == "时段对比"
    assert week[2] == (datetime(2025, 3, 31, tzinfo=ZONE), end)
    assert month[2] == (datetime(2025, 3, 1, tzinfo=ZONE), end)
    assert month[3] == (datetime(2025, 2, 1, tzinfo=ZONE), datetime(2025, 3, 1, tzinfo=ZONE))
    assert month[4][1] == datetime(2025, 3, 29, tzinfo=ZONE)
    assert month[1] == "较上月同等时长"


def test_trend_labels_clip_the_last_bucket_to_the_query_end():
    partial_end = END - timedelta(minutes=35)
    assert _trend_labels((START, partial_end), timedelta(hours=2))[-1] == "05:00–06:25"
    multi_day_end = START + timedelta(hours=26, minutes=45)
    labels = _trend_labels((START, multi_day_end), timedelta(hours=4))
    assert labels[0] == "11-24 17:00–11-24 21:00"
    assert labels[-1] == "11-25 17:00–11-25 19:45"


def test_shift_capture_preserves_boundary_counter_and_rejects_later_update(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (END + timedelta(seconds=5)).astimezone(tz)

    monkeypatch.setattr(shift_readings, "datetime", Clock)
    writes = []

    def read(session, day, device_no):
        assert day == END.date() and device_no is None
        return {
            0: {"dTime": "14400", "strUpdateTime": "2025-11-25 07:00:00"},
            1: {"dTime": "7201", "strUpdateTime": "2025-11-25 07:00:01"},
        }

    service = SimpleNamespace(
        settings=SimpleNamespace(device_id="welding", weld_db_timezone=ZONE.key),
        source_identity=lambda: "weld-source",
        snapshot_service=SimpleNamespace(repository=SimpleNamespace(get=lambda _: None, save=writes.append)),
        repository=SimpleNamespace(client=SimpleNamespace(snapshot=nullcontext), daily_power=read),
    )
    shift_readings.capture_shift_reading(service, END, closing=False)
    assert len(writes) == 1
    assert writes[0].data_as_of == END
    assert writes[0].payload["counters"] == {
        "0": {"seconds": 14400, "updated_at": "2025-11-25T07:00:00+08:00"},
    }


def test_day_shift_uses_both_counters_per_device():
    start = START.replace(hour=7)
    end = START
    readings = {
        start.isoformat(): {"0": {"seconds": 3600}, "1": {"seconds": 7200}},
        end.isoformat(): {"0": {"seconds": 18000}, "1": {"seconds": 21600}},
    }
    service = SimpleNamespace(
        settings=SimpleNamespace(device_id="welding", weld_db_timezone=ZONE.key),
        source_identity=lambda: "weld-source", repository=SimpleNamespace(device_nos=(0, 1)),
        snapshot_service=SimpleNamespace(repository=SimpleNamespace(
            get=lambda key: SimpleNamespace(payload={"counters": readings[key.filters["at"]]}),
        )),
    )
    assert shift_readings.shift_running_seconds(service, (start, end)) == {0: Decimal(14400), 1: Decimal(14400)}
    del readings[end.isoformat()]["1"]
    assert shift_readings.shift_running_seconds(service, (start, end)) is None

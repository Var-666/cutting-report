"""内存库只模拟外部 record001 源表，按原样执行型材仓储的查询。"""

import sqlite3
from contextlib import closing
from datetime import date, datetime

import pytest

from app.modules.profile_cutting.activity import ProductionActivity, monthly_activity
from app.modules.profile_cutting.repository import ProfileCuttingRepository


class Source:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def fetch_all(self, sql: str, parameters: tuple[date, ...]) -> list[dict]:
        return [dict(row) for row in self.db.execute(sql, tuple(item.isoformat() for item in parameters))]


@pytest.fixture
def repository():
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ':memory:' AS dbo")
        db.execute(
            "CREATE TABLE dbo.record001 (devicenumber,stime,etime,EquipmentState,KeyCode1,KeyCode2,KeyCode3,"
            "KeyCode4,KeyCode5,KeyCode6,WorkpieceCondition,RawCondition,RawPartCount,Dou11)"
        )
        db.executemany(
            "INSERT INTO dbo.record001 (stime, etime, EquipmentState, KeyCode2, WorkpieceCondition, "
            "KeyCode3, RawCondition, RawPartCount, Dou11) VALUES (?,?,?,?,?,?,?,?,?)",
            [
                ("2026-11-30 08:00:00", "2026-11-30 08:05:00", 1, "P", 2, "A", 1, 5, 100),
                ("2026-11-30 09:00:00", "2026-11-30 09:05:00", 1, "P", 4, "B", 1, 2, 280),
                ("2026-12-01 07:00:00", "2026-12-01 07:30:00", 1, "P", 2, " B ", 1, 2, 200),
                ("2026-12-01 07:01:00", "2026-12-01 07:02:00", 1, " P ", 2, "B", 1, 2, 200),
                ("2026-12-01 07:01:00", "2026-12-01 07:02:00", 1, " P ", 2, "B", 1, 2, 200),
                ("2026-12-01 07:04:00", "2026-12-01 07:05:00", 0, " ", 2, "C", 1, 2, 90),
                ("2026-12-01 07:06:00", None, 0, "P", 2, None, 0, 2, 90),
                ("2026-12-03 08:00:00", "2026-12-03 08:01:00", 1, "P", 2, "B", 1, 2, 500),
            ],
        )
        yield ProfileCuttingRepository(Source(db))


NOW = datetime(2026, 12, 4, 12)
DAY = date(2026, 12, 1)


def test_repaired_part_counts_once_in_completion_month_despite_repeated_samples(repository):
    production = ProductionActivity(repository, DAY, DAY, "hour", NOW)
    tasks = {row.lot_no: row for row in production.tasks(repository, DAY, DAY, [])}
    assert tasks["A"].carried and tasks["A"].period_parts == 0
    assert tasks["B"].period_parts == tasks["B"].completed_parts == 1 and tasks["B"].status == "active"
    assert tasks["B"].remaining_parts == 1 and tasks["B"].completion_percent == 50
    assert tasks["C"].remaining_parts is tasks["C"].completion_percent is None
    assert tasks["C"].completed_parts is None and tasks["C"].status == "exception"
    daily = production.summary()
    assert daily.completed_parts == daily.recovered_parts == 1 and daily.part_length_m == 0.2
    assert daily.unidentified_samples == 2
    assert daily.observed_seconds == 180 and daily.running == 120
    assert daily.coverage == pytest.approx(0.2083)
    later = ProductionActivity(repository, DAY.replace(day=3), DAY.replace(day=3), "hour", NOW)
    assert later.summary().completed_parts == 0
    months = ProductionActivity(repository, date(2026, 11, 1), NOW.date(), "month", NOW)
    dec = months.summary(datetime(2026, 12, 1))
    nov = months.summary(datetime(2026, 11, 1))
    assert dec.recovered_parts == 1 and nov.unfinished_parts == 1
    assert dec.expected_seconds == 3.5 * 86400
    total = monthly_activity([{"activity": row.model_dump()} for row in (nov, dec)])
    assert months.summary().completed_parts == 2
    assert total.completed_parts == 2 and total.part_length_m == 0.3
    assert total.unidentified_samples == 2


def test_quiet_day_retains_prior_work_without_faking_production(repository):
    quiet = DAY.replace(day=2)
    activity = ProductionActivity(repository, quiet, quiet, "hour", NOW)
    tasks = activity.tasks(repository, quiet, quiet, [])
    assert len(tasks) == 3 and all(row.carried and not row.period_parts for row in tasks)
    assert activity.summary().coverage == 0 and activity.summary().utilization is None
    earlier = date(2026, 11, 30)
    before = ProductionActivity(repository, earlier, earlier, "hour", NOW)
    assert {row.lot_no: row.status for row in before.tasks(repository, earlier, earlier, [])} == {
        "A": "active",
        "B": "exception",
    }


def test_two_devices_calendar_coverage_and_conflicting_samples(repository):
    repository.client.db.executemany(
        "INSERT INTO dbo.record001 (devicenumber,stime,etime,EquipmentState) VALUES (?,?,?,?)",
        [
            (1, "2026-12-04 00:00:00", "2026-12-04 03:00:00", 1),
            (2, "2026-12-04 00:00:00", "2026-12-04 04:00:00", 0),
            (2, "2026-12-04 00:00:00", "2026-12-04 04:00:00", 1),
            (2, "2026-12-04 09:00:00", "2026-12-04 15:00:00", 0),
        ],
    )
    day = ProductionActivity(repository, NOW.date(), NOW.date(), "hour", NOW)
    values = day.summary()
    assert values.expected_seconds == 2 * 12 * 3600
    assert values.observed_seconds == 6 * 3600
    assert values.coverage == 25 and values.utilization == 50
    assert day.summary(NOW.replace(hour=0)).expected_seconds == 7200
    assert day.summary(NOW.replace(hour=11)).idle == 3600

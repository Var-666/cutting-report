"""内存库只模拟外部 record001 源表，按原样执行型材仓储的查询。"""

import sqlite3
from contextlib import closing
from datetime import date, datetime

import pytest

from app.modules.profile_cutting.activity import ProductionActivity, monthly_activity
from app.modules.profile_cutting.contracts import ProfileCuttingLot
from app.modules.profile_cutting.repository import ProfileCuttingRepository
from app.modules.profile_cutting.service import task_page, task_seconds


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
            "KeyCode4,KeyCode5,KeyCode6,WorkpieceCondition,RawCondition,RawPartCount,Dou11,RawHoleCount,CutLength)"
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


def test_task_names_page_across_lots_without_repeating_samples_or_losing_unnamed_lots(repository):
    names = [f"梁-{index:02}" for index in range(11)]
    repository.client.db.executemany(
        "INSERT INTO dbo.record001 (stime, KeyCode3, KeyCode1, RawCondition) VALUES (?, ?, ?, 2)",
        [("2026-12-01 10:00:00", "X", name) for name in [*names, " 梁-00 ", None]]
        + [("2026-12-01 09:00:00", "Y", "梁-00"), ("2026-12-01 08:00:00", "Z", " ")],
    )
    lots = repository.completed_lots(DAY, DAY.replace(day=2), include_details=True)
    tasks = [
        dict(lot_no=lot.lot_no, task_names=lot.task_names, status="exception" if lot.lot_no == "Y" else "completed")
        for lot in lots
    ]
    first, total = task_page(tasks, None, 0, 10)
    second, second_total = task_page(tasks, None, 10, 10)
    assert total == second_total == 13
    assert [row["task_names"] for row in first] == [[name] for name in names[:10]]
    assert [(row["lot_no"], row["task_names"]) for row in second] == [
        ("X", ["梁-10"]), ("Y", ["梁-00"]), ("Z", []),
    ]
    assert task_page(tasks, "exception", 0, 10) == ([tasks[1]], 1)
    assert tasks[0]["task_names"] == names


def test_repaired_part_counts_once_in_completion_month_despite_repeated_samples(repository):
    production = ProductionActivity(repository, DAY, DAY, "hour", NOW)
    tasks = {row.lot_no: row for row in production.tasks(repository, DAY, DAY, [])}
    assert set(tasks) == {"B", "C"}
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


def test_quiet_day_excludes_open_lots_without_activity(repository):
    quiet = DAY.replace(day=2)
    activity = ProductionActivity(repository, quiet, quiet, "hour", NOW)
    tasks = activity.tasks(repository, quiet, quiet, [])
    assert tasks == []
    assert activity.summary().coverage == 0 and activity.summary().utilization is None
    earlier = date(2026, 11, 30)
    before = ProductionActivity(repository, earlier, earlier, "hour", NOW)
    assert {row.lot_no: row.status for row in before.tasks(repository, earlier, earlier, [])} == {
        "A": "active",
        "B": "exception",
    }


def test_progress_limits_rows_to_period_but_counts_prior_work_for_active_lots(repository):
    repository.client.db.executemany(
        "INSERT INTO dbo.record001 (stime, KeyCode3, KeyCode2, WorkpieceCondition, RawCondition, RawPartCount) "
        "VALUES (?,?,?,?,?,?)",
        [
            ("2026-11-30 21:00:00", " A ", "P2", 2, 1, 5),
            ("2026-12-01 00:00:00", "A", "P3", 2, 1, 5),
            ("2026-12-02 00:00:00", "A", "P4", 2, 1, 5),
            ("2026-11-30 21:00:00", "old", "Q", 2, 2, 1),
            ("2026-12-01 01:00:00", "old", "Q", 2, 2, 1),
        ],
    )
    activity = ProductionActivity(repository, DAY, DAY, "hour", NOW)
    tasks = {task.lot_no: task for task in activity.tasks(repository, DAY, DAY, [])}
    assert set(tasks) == {"A", "B", "C"}
    task = tasks["A"]
    assert (task.period_parts, task.completed_parts, task.part_count) == (1, 3, 5)
    assert task.completion_percent == 60 and task.remaining_parts == 2
    assert task.started_at.date() < DAY and not task.carried
    end = DAY.replace(day=2)
    period = ProductionActivity(repository, DAY, end, "day", NOW)
    task = next(t for t in period.tasks(repository, DAY, end, []) if t.lot_no == "A")
    assert (task.period_parts, task.completed_parts) == (2, 4)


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


def test_task_seconds_count_full_elapsed_time_and_preserve_missing_starts() -> None:
    lot = ProfileCuttingLot(
        lot_no='A', task_names=[], ship_no=None, ship_name=None, section_no=None,
        started_at=datetime(2026, 11, 30, 23, 30), completed_at=datetime(2026, 12, 1, 0, 15),
        part_count=6, cut_length_m=3.0, hole_count=0, needs_review=False,
    )
    second = lot.model_copy(update={'lot_no': 'B', 'started_at': datetime(2026, 12, 1, 0, 10)})
    assert task_seconds([]) == 0
    assert task_seconds([lot, second]) == 3000
    assert task_seconds([lot, second.model_copy(update={'started_at': None})]) is None

"""Run complete cutting queries on isolated task rows. SQL Server driver and plans are out of scope."""

import sqlite3
from contextlib import closing
from datetime import date

import pytest
import sqlglot
from sqlglot import exp

from app.config import Settings
from app.models.domain import ReportFilter
from app.modules.cutting.service import QueryService


def _sqlite_expression(node):
    if isinstance(node, exp.National):
        return exp.Literal.string(node.this)
    if isinstance(node, exp.Convert):
        if str(node.args.get("style")) == "126":
            # The task fixture stores timestamps as ISO text already.
            return node.expression
        if node.this.is_type(exp.DataType.Type.DATETIME2):
            return exp.func("DATETIME", node.expression.transform(_sqlite_expression))
    if isinstance(node, exp.Cast) and node.to.is_type(exp.DataType.Type.DATETIME2):
        return exp.func("DATETIME", node.this)
    return node


def _sqlite_statement(statement):
    # SQLite has no CROSS APPLY. Inline the single correlated scalar projection.
    for join in list(statement.find_all(exp.Join)):
        if isinstance(join.this, exp.Lateral):
            lateral = join.this
            (projection,) = lateral.this.this.expressions
            for column in list(statement.find_all(exp.Column)):
                if column.table == lateral.alias and column.name == projection.alias:
                    column.replace(
                        (projection if isinstance(column.parent, exp.Select) else projection.this).copy()
                    )
            join.pop()
    return statement.transform(_sqlite_expression).sql("sqlite", comments=False)


class TaskSource:
    def __init__(self, rows):
        self.rows = rows

    def fetch_all(self, sql, parameters):
        (result,) = self.fetch_result_sets(sql, parameters)
        return result

    def fetch_result_sets(self, sql, parameters):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            db.create_function("YEAR", 1, lambda value: date.fromisoformat(value).year)
            db.create_function("MONTH", 1, lambda value: date.fromisoformat(value).month)
            db.create_function("DATE_FROM_PARTS", 3, lambda y, m, d: date(y, m, d).isoformat())
            db.executescript("""
                ATTACH DATABASE ':memory:' AS dbo;
                CREATE TABLE dbo.task (
                    TASK_ID TEXT, OP_DATE TEXT, START_TIME TEXT, END_TIME TEXT, PROJECT_NAME TEXT, PROJECT_CODE TEXT,
                    STATUS INTEGER DEFAULT 2, MACHINE_NO TEXT DEFAULT 'Cutter01', WORK_TIME INTEGER DEFAULT 60,
                    SEGMENT_NAME TEXT, OP_PROGRAM TEXT, OP_LENGTH_CUT INTEGER, OP_LENGTH_GROOVE INTEGER, REMARK TEXT
                );
            """)
            db.executemany(
                """INSERT INTO dbo.task (TASK_ID, OP_DATE, START_TIME, END_TIME, PROJECT_NAME, PROJECT_CODE)
                              VALUES (?, ?, ?, ?, ?, ?)""",
                self.rows,
            )
            values = tuple(value.isoformat() if isinstance(value, date) else value for value in parameters)
            names, results = [], []
            for statement in sqlglot.parse(sql, read="tsql"):
                if statement is None or isinstance(statement, exp.Set):
                    continue
                if isinstance(statement, exp.Declare):
                    names.append(statement.expressions[0].this[0].name)
                    continue
                bindings = dict(zip(names, values, strict=True)) if names else values
                cursor = db.execute(_sqlite_statement(statement), bindings)
                if cursor.description:
                    results.append([dict(row) for row in cursor])
            return results


def cutting_query_service(rows):
    settings = Settings(
        device_id="Cutter01",
        report_machine_no="Cutter01",
        energy_report_equipment_ids=("Cutter01",),
        data_source_mode="sqlserver",
        report_data_cache_seconds=0,
    )
    return QueryService(settings, client=TaskSource(rows))


@pytest.fixture
def cutting():
    return cutting_query_service(
        [
            ("night", "2026-09-30", "2026-09-30 23:30:00", "2026-10-01 00:00:00", "  P1 ", "old"),
            ("delayed", "2026-10-02", "2026-09-30 23:58:00", "2026-10-01 00:30:00", "  ", "P2"),
            ("open", "2026-10-01", "2026-10-01 01:00:00", None, "P3", None),
            ("invalid", "2026-10-01", "2026-10-01 01:00:00", "bad date", "P4", None),
        ]
    )


@pytest.mark.parametrize(
    "load",
    [
        pytest.param(lambda svc, q: svc.fetch_summary_data(q).summary_records, id="management"),
        pytest.param(lambda svc, q: svc.fetch_workshop_data(q).workshop_records, id="workshop"),
        pytest.param(lambda svc, q: svc.fetch_equipment_data(q).records, id="equipment"),
    ],
)
def test_completed_tasks_follow_end_date_and_use_project_code_only_if_name_blank(cutting, load):
    day = date(2026, 10, 1)
    rows = load(cutting, ReportFilter(report_date=day))
    assert sorted((r.task_id, r.production_date, r.project_code) for r in rows) == [
        ("delayed", day, "P2"),
        ("night", day, "P1"),
    ]
    assert not load(cutting, ReportFilter(report_date=date(2026, 9, 30)))


def test_project_picker_and_monthly_statistics_exclude_unfinished_work(cutting):
    day = date(2026, 10, 1)
    assert cutting.list_projects(ReportFilter(report_date=day)) == ["P1", "P2"]
    assert cutting.latest_production_date(date(2026, 10, 31)) == day
    totals = cutting.fetch_equipment_range_metrics(day, date(2026, 11, 1))
    assert {d: r["task_count"] for d, r in totals.items()} == {"2026-10-01": 2}

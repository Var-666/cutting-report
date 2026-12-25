"""Run complete cutting queries on isolated task rows. SQL Server driver and plans are out of scope."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta

from psycopg.errors import CheckViolation
import pytest
import sqlglot
from sqlglot import exp

from app.config import Settings
from app.models.domain import ReportFilter
from app.database.coordination import CoordinationRepository
from app.database.definitions import DefinitionRepository
from app.modules.cutting.leadership_snapshots import LeadershipSnapshotRepository
from app.modules.cutting.runtime import build_device_runtime
from app.modules.reports.pdf import PdfService
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.modules.cutting.service import QueryService
from app.modules.cutting.workshop import WorkshopService
from app.models.workshop_contracts import WorkshopResult
from app.modules.cutting.analysis.leadership import build_context
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.range_reports import RangeReportService
from app.modules.cutting.statistics import StatisticsService, task_period_totals, task_totals


def _sqlite_expression(node):
    if isinstance(node, exp.DateAdd) and node.args["unit"].name.upper() == "HOUR":
        hours = node.expression.transform(_sqlite_expression)
        return exp.func("DATETIME", node.this.transform(_sqlite_expression),
                        exp.func("PRINTF", exp.Literal.string("%d hours"), hours))
    if isinstance(node, exp.Extract) and node.this.name.upper() == "HOUR":
        return exp.cast(exp.func("STRFTIME", exp.Literal.string("%H"), node.expression), "INT")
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
        self.reads = 0

    def fetch_all(self, sql, parameters):
        (result,) = self.fetch_result_sets(sql, parameters)
        return result

    def fetch_result_sets(self, sql, parameters):
        self.reads += 1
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
                """INSERT INTO dbo.task (TASK_ID, OP_DATE, START_TIME, END_TIME, PROJECT_NAME, PROJECT_CODE,
                                         OP_LENGTH_CUT, OP_LENGTH_GROOVE) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (row if len(row) == 8 else (*row, None, None) for row in self.rows),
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
                    rows = [dict(row) for row in cursor]
                    # Match the SQL Server driver's datetime values for sorting and snapshots.
                    for row in rows:
                        for key in ("production_time", "production_end_time", "source_updated_at"):
                            if row.get(key):
                                row[key] = datetime.fromisoformat(row[key])
                    results.append(rows)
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


@pytest.mark.parametrize("days", [1, 45, 366])
def test_leadership_reads_adjacent_periods_once_and_keeps_analysis_current(days):
    start = date(2026, 10, 1)
    end = start + timedelta(days=days - 1)
    previous = start - timedelta(days=days)
    source = TaskSource([
        ("old", None, f"{previous} 07:00:00", f"{previous} 07:01:00", "OLD", None, 2000, None),
        ("prior", None, "2026-09-30 23:50:00", "2026-09-30 23:59:59", "OLD", None, -1, 0),
        ("night", None, "2026-09-30 23:59:59", f"{start} 00:00:00", "NEW", None, 3000, 0),
        ("late", None, f"{end} 23:59:00", f"{end + timedelta(days=1)} 00:00:00", "NEXT", None, 8000, 1),
    ])
    settings = Settings(data_source_mode="sqlserver", report_machine_no="Cutter01")
    ranges = RangeReportService(settings, QueryService(settings, client=source), None, None)
    report, rows = ranges.leadership_comparison_data(start, end, force=True)
    assert source.reads == 1
    assert [row.task_id for row in rows] == ["night"]
    assert [row.project_name for row in report.project_distribution] == ["NEW"]
    assert report.current_month_total.cut_length_m == 3
    assert report.comparison_start == previous and report.comparison_end == start - timedelta(days=1)
    prior = report.comparison_total
    assert prior.task_count == 2 and prior.cut_length_m == 2 and prior.groove_length_m == 0
    assert prior.missing_cut_length_count == prior.missing_groove_length_count == 1


def test_project_picker_and_monthly_statistics_exclude_unfinished_work(cutting):
    day = date(2026, 10, 1)
    assert cutting.list_projects(ReportFilter(report_date=day)) == ["P1", "P2"]
    assert cutting.latest_production_date(date(2026, 10, 31)) == day
    totals = cutting.fetch_equipment_range_metrics(day, date(2026, 11, 1))
    assert {d: r["task_count"] for d, r in totals.items()} == {"2026-10-01": 2}


@pytest.mark.parametrize("lengths,expected,missing", [
    ([(12000, 0), (9000, 0)], (21, 0), (0, 0)),
    ([(12000, 8000), (-5000, -6000)], (12, 8), (1, 1)),
    ([(-5000, 8000), (0, 0)], (0, 8), (1, 0)),
    ([(12000, -6000), (0, None)], (12, None), (0, 2)),
    ([(-5000, -6000)], (None, None), (1, 1)),
])
def test_negative_readings_excluded_from_reports_and_analysis(lengths, expected, missing):
    day = date(2025, 10, 1)
    service = cutting_query_service([
        (str(i), day.isoformat(), "2025-10-01 07:00:00", "2025-10-01 07:01:00", "P1", "P1", cut, groove)
        for i, (cut, groove) in enumerate(lengths)
    ])
    bundle = service.fetch_report_data(ReportFilter(report_date=day))
    monthly = LeadershipReportService(service.settings, client=service.repository.client).fetch(day)
    period = RangeReportService(service.settings, service, None, None).leadership_from_bundle(day, day, bundle)
    for report in [monthly, period]:
        total = report.current_month_total
        assert total.task_count == len(lengths)
        assert (total.cut_length_m, total.groove_length_m) == expected
        assert (total.missing_cut_length_count, total.missing_groove_length_count) == missing
        assert report.project_distribution[0].cut_length_m == expected[0]
        context = build_context(report, report.monthly_records)
        assert context["metric_values"]["F002"] == expected[0]
        assert any(fact["id"] == "F048" for fact in context["facts"]) == (missing[0] == 0)
    summary = StatisticsService().calculate(bundle.summary_records).summary
    assert (summary.total_cut_length, summary.total_groove_length) == expected
    assert task_totals(bundle.summary_records)["cut_length_m"] == (None if missing[0] else expected[0])
    for rows in [bundle.workshop_records, bundle.equipment_records]:
        assert task_period_totals(rows)["cut_length_m"] == expected[0]
        assert task_period_totals(rows)["missing_length"] == missing[0]


def test_closing_comparison_excludes_only_incomplete_metric_per_window():
    service = cutting_query_service([
        ("a", "2025-10-01", None, "2025-10-01 16:57:00", "P1", "P1", 12000, 8000),
        ("b", "2025-10-01", None, "2025-10-01 16:59:00", "P1", "P1", -5000, 0),
        ("c", "2025-10-01", None, "2025-10-01 17:00:00", "P1", "P1", 0, -5000),
    ])
    start = datetime(2025, 10, 1)
    buckets = service.fetch_cutting_closing_totals(start, datetime(2025, 10, 2))
    assert buckets == {
        start: dict(task_count=2, cut_length_m=None, groove_length_m=8, work_time_seconds=120),
        start.replace(hour=17): dict(task_count=1, cut_length_m=0, groove_length_m=None, work_time_seconds=60),
    }


@pytest.mark.parametrize("reject_workshop,reject_equipment", [(True, False), (False, True), (True, True)])
def test_partial_refresh_updates_other_readers_only_when_a_report_succeeds(
    site, maintenance, reject_workshop, reject_equipment,
):
    day = date(2025, 10, 1)
    filters = ReportFilter(report_date=day)
    settings = replace(site.settings, data_source_mode="sqlserver", device_id="Cutter01",
                       report_machine_no="Cutter01", energy_report_equipment_ids=("Cutter01",))
    source = TaskSource([("old", None, "2025-10-01 07:00:00", "2025-10-01 07:01:00", "P1", None)])
    reader = QueryService(settings, client=source)
    device = build_device_runtime(
        settings, site.db, DefinitionRepository(site.db), LeadershipSnapshotRepository(site.db), PdfService(),
        client=source, task_queue=CoordinationRepository(site.db),
        statistics_snapshots=ReportSnapshotRepository(site.db), statistics_source="test-tasks",
    )
    assert [r.task_id for r in reader.prepare_workshop_data(day).workshop_records] == ["old"]
    assert [r.task_id for r in reader.fetch_equipment_data(filters).records] == ["old"]
    source.rows.append(("new", None, "2025-10-01 08:00:00", "2025-10-01 08:01:00", "P1", None))
    with maintenance.connect() as connection:
        if reject_workshop:
            connection.execute("ALTER TABLE report_snapshots ADD CHECK (report_type <> 'workshop:source')")
        if reject_equipment:
            connection.execute("ALTER TABLE report_snapshots ADD CHECK (report_type <> 'energy:tasks')")
    with pytest.raises(CheckViolation):
        device.handle_background("current_refresh", {"date": day.isoformat()})
    if not reject_workshop:
        assert {r.task_id for r in reader.prepare_workshop_data(day).workshop_records} == {"old", "new"}
    if not reject_equipment:
        assert {r.task_id for r in reader.fetch_equipment_data(filters).records} == {"old", "new"}
    if reject_workshop and reject_equipment:
        assert [r.task_id for r in reader.prepare_workshop_data(day).workshop_records] == ["old"]
        assert [r.task_id for r in reader.fetch_equipment_data(filters).records] == ["old"]


def test_workshop_totals_and_trend_cover_filtered_tasks_across_pages(site):
    day = date(2025, 10, 1)
    query = cutting_query_service([
        (str(i), day.isoformat(), "2025-10-01 07:00:00", "2025-10-01 07:01:00",
         project, project, length, 0)
        for i, (project, length) in enumerate([("P1", 12000), ("P1", 0), ("P1", None), ("P2", 90000)])
    ])
    device = build_device_runtime(
        query.settings, site.db, DefinitionRepository(site.db), LeadershipSnapshotRepository(site.db), PdfService(),
        client=query.repository.client, task_queue=CoordinationRepository(site.db),
        statistics_snapshots=ReportSnapshotRepository(site.db), statistics_source="test-tasks",
    )
    device.report_provider.refresh_summary("workshop:source", {"start": day, "end": day})
    service = WorkshopService(
        device.workshop, device.confirmations, device.settings, query_service=device.query_service,
        range_report_service=device.range_report_service, report_provider=device.report_provider,
    )
    data = service.list_range_tasks(day, day, "P1", "all", page=2, page_size=1)
    result = WorkshopResult.model_validate(data)
    assert len(result.items) == 1
    assert result.report.item_count == 3
    assert result.report.cut_length_m == 12
    assert result.report.work_time_seconds == 180
    assert [(r.cut_length_m, r.work_time_seconds) for r in result.trend] == [(12, 180)]

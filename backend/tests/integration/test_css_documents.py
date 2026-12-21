import sqlite3
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
import sqlglot

from app.database.coordination import CoordinationRepository
from app.models.pdm_statistics import PdmStatisticsQuery
from app.modules.pdm.statistics import PdmStatisticsService
from app.modules.pdm.statistics_repository import PdmStatisticsRepository
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.modules.reports.snapshots import SnapshotRefreshBusy


class ReadOnlySource:
    """Execute the repository's SQL against isolated rows with T-SQL date conversion emulated."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row

        def parse_date(value):
            try:
                return date.fromisoformat(str(value).strip()[:10]).isoformat()
            except ValueError:
                return None

        self.db.create_function("pdm_date", 1, parse_date)
        self.db.create_function(
            "pdm_raw", 1, lambda value: str(value).strip() or None if value is not None else None
        )
        self.db.executescript("""
            CREATE TABLE PDM_DocumentType(ID TEXT, Name TEXT, DesignDocType INTEGER);
            CREATE TABLE BasicConfig_ProjectInfo(ID TEXT, ProjectInfoName TEXT, ShipNo TEXT);
            CREATE TABLE PDM_DesignProfessional(ID TEXT, Name TEXT);
            CREATE TABLE PDM_DesignDocumentInfo(ID TEXT, DocumentTypeID TEXT, ProjectInfoID TEXT,
                DesignProfessionalID TEXT, ISAbandoned INTEGER, ArchivedTargetDate TEXT,
                ArchivedFeedBackDate TEXT, ResponsiblePerson TEXT,
                Custom7 TEXT, Custom11 TEXT, Custom12 TEXT, Custom13 TEXT, Custom14 TEXT,
                Custom15 TEXT, Custom16 TEXT, Custom17 TEXT);
            INSERT INTO PDM_DocumentType VALUES ('a','设备审批表',7),('b','设备技术协议',7),
                ('c','详设预审图',0),('d','详细设计',0),('e','完工文档',10),('a2','设备审批表',7);
            INSERT INTO BasicConfig_ProjectInfo VALUES ('p1','项目一','S1'),('p2','项目二','S2');
            INSERT INTO PDM_DesignProfessional VALUES ('f1','船体'),('f2','轮机');
        """)

    def add(
        self,
        ident,
        type_id="a",
        project="p1",
        profession="f1",
        plan="2026-11-05",
        actual="2026-11-04",
        abandoned=0,
        owner="甲",
    ):
        self.db.execute(
            "INSERT INTO PDM_DesignDocumentInfo VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ident,
                type_id,
                project,
                profession,
                abandoned,
                plan,
                actual,
                owner,
                "高",
                "机舱",
                "A",
                "1",
                "是",
                "设计院",
                "一区",
                "结构",
            ),
        )

    def fetch_all(self, sql, parameters):

        sql = sql.replace(PdmStatisticsRepository.PLAN_DATE, "pdm_date(d.ArchivedTargetDate)")
        sql = sql.replace(PdmStatisticsRepository.ACTUAL_DATE, "pdm_date(d.ArchivedFeedBackDate)")
        sql = sql.replace(PdmStatisticsRepository.PLAN_VALUE, "pdm_raw(d.ArchivedTargetDate)")
        sql = sql.replace(PdmStatisticsRepository.ACTUAL_VALUE, "pdm_raw(d.ArchivedFeedBackDate)")
        parsed = sqlglot.parse_one(sql.replace("dbo.", ""), read="tsql")
        parsed = parsed.transform(
            lambda node: (
                sqlglot.exp.Literal.string(node.this) if isinstance(node, sqlglot.exp.National) else node
            )
        )
        if sql.startswith(PdmStatisticsRepository.PROJECT_OPTIONS):
            for addition in list(parsed.find_all(sqlglot.exp.Add)):
                addition.replace(sqlglot.exp.DPipe(this=addition.this, expression=addition.expression))
        converted = parsed.sql(dialect="sqlite")
        parameters = tuple(value.isoformat() if isinstance(value, date) else value for value in parameters)
        return [dict(row) for row in self.db.execute(converted, parameters)]


@pytest.fixture
def source():
    result = ReadOnlySource()
    yield result
    result.db.close()


def query(**changes):
    values = dict(document_kinds=["equipment", "drawing"], start_date="2026-11-01", end_date="2026-11-10")
    values.update(changes)
    return PdmStatisticsQuery.model_validate(values)


def test_profession_switch_reuses_warmed_rows_without_mixing_scopes(site, source):
    today = datetime.now(ZoneInfo(site.settings.timezone)).date()
    dates = dict(actual=today.isoformat(), plan=today.isoformat())
    source.add("first", **dates)
    source.db.execute("INSERT INTO BasicConfig_ProjectInfo VALUES ('pending', '船名待定', 'S3')")
    source.add("pending", project="pending", **dates)
    source.add("second", profession="f2", project="p2", **dates)
    source.add("agreement", type_id="b", profession="f2", **dates)
    source.add("drawing", type_id="c", **dates)
    source.add("outside", project="p2", actual="2000-01-01")
    source.db.execute("INSERT INTO PDM_DesignProfessional VALUES ('f3', '船体')")
    source.add("same-name", profession="f3", **dates)
    repo = PdmStatisticsRepository(source)
    direct = PdmStatisticsService(repo)
    cached = PdmStatisticsService(repo, settings=site.settings, snapshots=ReportSnapshotRepository(site.db),
                                  coordination=CoordinationRepository(site.db))
    for task, _ in cached.refresh_plan():
        if task["report_type"] == "report" and task["query"]["payload"]["group_by"] == "profession":
            cached.refresh_summary("report", task["query"])

    def selection(kind, ids, label, **extra):
        return query(document_kinds=[kind], group_by="profession", date_basis="actual",
                     start_date=today.replace(day=1), end_date=today,
                     **{kind: dict(professions=ids, types=[label], **extra)})

    equipment = "设备技术协议-按设备统计"
    assert cached.report(selection("equipment", ["f1"], equipment)).summaries.equipment.total == 1
    for selected in (
        selection("equipment", ["f1"], equipment),
        selection("equipment", ["f2"], equipment),
        selection("equipment", ["f2"], "设备技术协议-按单协议统计"),
        selection("equipment", ["f1", "f3"], equipment),
        selection("drawing", ["f1"], "预审图"),
        selection("equipment", ["missing"], equipment),
    ):
        result = cached.report(selected)
        assert result.model_dump(exclude={"meta"}) == direct.report(selected).model_dump(exclude={"meta"})
        assert not result.meta.report_data.refreshing

    for extra in ({"responsible_people": []}, {"levels": ["A"]}, {"projects": ["p1"]}):
        filtered = selection("equipment", ["f1"], equipment, **extra)
        with pytest.raises(SnapshotRefreshBusy):
            cached.report(filtered)
        cached.refresh_summary("report", filtered.model_dump(mode="json"))
        assert cached.report(filtered).tables == direct.report(filtered).tables


def test_plan_population_cutoff_on_time_and_verified_type_names(source):
    source.add("ontime")
    source.add("future-completion", actual="2026-11-12")
    source.add("late", type_id="b", actual="2026-11-09T23:59:59")
    source.add("missing", type_id="b", actual="")
    source.add("outside-plan", plan="2026-10-30")
    source.add("abandoned", abandoned=1)
    source.add("generic-drawing", type_id="d")
    source.add("generic-completion", type_id="e")
    source.add("drawing", type_id="c", plan="2026-11-10T23:59:59", actual="2026-11-10T23:59:59")
    source.add("invalid-actual", type_id="c", actual="not-a-date")
    source.add("empty-plan", plan="")
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query())
    equipment, drawing = [table for table in report.tables if table.key.endswith(":summary")]
    assert [table.key for table in report.tables] == [
        "equipment:summary",
        "drawing:summary",
        "equipment:all:profession",
        "equipment:all:project",
    ]
    assert equipment.totals.model_dump() == dict(
        total=5, completed=3, on_time=2, total_rate=60.0, on_time_rate=40.0
    )
    assert drawing.totals.total == 2 and drawing.totals.completed == drawing.totals.on_time == 1
    assert len(equipment.rows) == 5 and len(drawing.rows) == 7
    assert equipment.rows[0].category == "技术协议-按设备计"
    assert equipment.rows[1].category == "技术协议-按协议计"


def test_overview_counts_both_kinds_across_all_dates_and_filters(source):
    source.add("current")
    source.add("old", project="p2", profession="f2", plan="2025-01-05", actual="2025-01-04")
    source.add("future", plan="2027-12-01", actual="2027-12-02")
    source.add("no-plan", plan=None, actual="2026-11-04")
    source.add("no-dates", plan=None, actual=None)
    source.add("invalid-actual", actual="bad")
    source.add("abandoned", abandoned=1)
    source.add("generic", type_id="e")
    source.add("drawing-complete", type_id="c", plan=None, actual="2026-11-04")
    source.add("drawing-unfinished", type_id="c", plan=None, actual=None)
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    overview = service.overview()

    assert overview.equipment.model_dump() == dict(
        total=6, completed=4, on_time=3, total_rate=66.67, on_time_rate=50.0
    )
    assert overview.drawing.model_dump() == dict(
        total=2, completed=1, on_time=1, total_rate=50.0, on_time_rate=50.0
    )
    filtered = service.report(
        query(document_kinds=["equipment"], equipment={"projects": ["p1"], "responsible_people": []})
    )
    assert filtered.summaries.equipment.total == 0 and filtered.summaries.drawing is None
    assert service.overview().equipment.total == 6


@pytest.mark.parametrize("group_by", ["project", "profession"])
def test_group_subtotals_reconcile_and_rates_use_total_counts(source, group_by):
    source.add("first")
    source.add("second", type_id="a2", project="p2", profession="f2", actual="2026-11-13")
    source.add("third", project="p2", profession="f2", actual="")
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(group_by=group_by))
    assert report.summaries.equipment.total == 3 and report.summaries.equipment.total_rate == 33.33
    tables = [table for table in report.tables if table.kind == "equipment"]
    assert len(tables) == 2
    assert [table.totals.total for table in tables] == [1, 2]
    assert [table.totals.total_rate for table in tables] == [100, 0]
    assert sum(table.totals.total for table in tables) == report.summaries.equipment.total
    for table in tables:
        category = [row for row in table.rows if row.category == "技术协议-按设备计"]
        assert (
            sum(row.total for row in category if not row.subtotal)
            == category[-1].total
            == table.totals.total
        )
        assert category[-1].subtotal and category[-1].group_name == "总计"


def test_pending_ship_names_are_excluded_across_document_statistics(source):
    source.db.executescript("""
        INSERT INTO BasicConfig_ProjectInfo VALUES
          ('p3', '待定散货船', 'S3'), ('p4', '海岳（待定）号', 'S4'), ('p5', '油轮待定', 'S5'),
          ('p6', '远星', '船号待定');
    """)
    for project in ("p3", "p4", "p5", "p6"):
        for doc_type in ("a", "c"):
            source.add(project + doc_type, project=project, type_id=doc_type,
                       owner="甲" if project == "p6" else "乙")
    repository = PdmStatisticsRepository(source)
    assert {item["value"] for item in repository.project_options()} == {"p1", "p2", "p6"}
    for kind in ("equipment", "drawing"):
        assert {item["responsible_people"] for item in repository.option_records(kind)} == {"甲"}

    service = PdmStatisticsService(repository)
    report = service.report(query(group_by="project"))
    assert [table.key for table in report.tables] == ["equipment:project:p6", "drawing:project:p6"]
    assert report.summaries.equipment.total == report.summaries.drawing.total == 1
    selected = service.report(query(group_by="project", equipment={"projects": ["p4"]},
                                    drawing={"projects": ["p5"]}))
    assert selected.tables == []
    assert selected.summaries.equipment.total == selected.summaries.drawing.total == 0
    overview = service.overview()
    assert overview.equipment.total == overview.drawing.total == 1
    for group_by in ("summary", "profession"):
        grouped = service.report(query(group_by=group_by))
        assert grouped.summaries.equipment == overview.equipment
        assert grouped.summaries.drawing == overview.drawing
        assert all(table.totals.total == 1 for table in grouped.tables)
        assert not any("待定" in (row.group_name or "") for table in grouped.tables for row in table.rows)


def test_missing_project_or_ship_name_still_counts_in_document_totals(source):
    source.db.execute("INSERT INTO BasicConfig_ProjectInfo VALUES ('unnamed', NULL, 'S3')")
    source.add("unnamed", project="unnamed")
    source.add("missing", project="missing")
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    assert service.overview().equipment.total == 2
    report = service.report(query(group_by="profession"))
    assert report.summaries.equipment.total == report.tables[0].totals.total == 2


def test_scopes_and_empty_owner_selection_do_not_expand_results(source):
    source.add("first")
    source.add("second", project="p2", profession="f2")
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    result = service.report(
        query(
            equipment={
                "projects": ["p1"],
                "professions": ["f1"],
                "levels": ["A"],
                "areas": ["机舱"],
                "manufactory": ["是"],
                "responsible_people": ["甲"],
            }
        )
    )
    assert result.tables[0].totals.total == 1
    assert service.report(query(equipment={"responsible_people": []})).tables[0].totals.total == 0
    assert service.report(query(equipment={"projects": ["p1' OR 1=1 --"]})).tables[0].totals.total == 0
    assert (
        service.report(query(equipment={"types": ["设备技术协议-按单协议统计"]})).tables[0].totals.total
        == 0
    )

import pytest
import sqlglot
from app.modules.pdm.statistics_repository import PdmStatisticsRepository
from app.models.pdm_statistics import PdmOptionsQuery
from app.modules.pdm.statistics import PdmStatisticsService


from tests.pdm_statistics_fixtures import DOCUMENT_CATEGORIES
from tests.pdm_statistics_fixtures import DOCUMENT_PROFESSIONS
from tests.pdm_statistics_fixtures import query
from tests.pdm_statistics_fixtures import source as source


def test_plan_population_cutoff_on_time_and_verified_type_names(source):
    source.add('ontime')
    source.add('future-completion', actual='2026-11-12')
    source.add('late', type_id='b', actual='2026-11-09T23:59:59')
    source.add('missing', type_id='b', actual='')
    source.add('outside-plan', plan='2026-10-30')
    source.add('abandoned', abandoned=1)
    source.add('generic-drawing', type_id='d')
    source.add('generic-completion', type_id='e')
    source.add('drawing', type_id='c', plan='2026-11-10T23:59:59', actual='2026-11-10T23:59:59')
    source.add('invalid-actual', type_id='c', actual='not-a-date')
    source.add('empty-plan', plan='')
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query())
    equipment, drawing = [table for table in report.tables if table.key.endswith(':summary')]
    assert [table.key for table in report.tables] == ['equipment:summary', 'drawing:summary', 'equipment:all:profession', 'equipment:all:project']
    assert equipment.totals.model_dump() == dict(total=5, completed=3, on_time=2, total_rate=60.0, on_time_rate=40.0)
    assert drawing.totals.total == 2 and drawing.totals.completed == drawing.totals.on_time == 1
    assert len(equipment.rows) == 5 and len(drawing.rows) == 7
    assert equipment.rows[0].category == '技术协议-按设备计'
    assert equipment.rows[1].category == '技术协议-按协议计'


def test_overview_counts_both_kinds_across_all_dates_and_filters(source):
    source.add('current')
    source.add('old', project='p2', profession='f2', plan='2025-01-05', actual='2025-01-04')
    source.add('future', plan='2027-12-01', actual='2027-12-02')
    source.add('no-plan', plan=None, actual='2026-11-04')
    source.add('no-dates', plan=None, actual=None)
    source.add('invalid-actual', actual='bad')
    source.add('abandoned', abandoned=1)
    source.add('generic', type_id='e')
    source.add('drawing-complete', type_id='c', plan=None, actual='2026-11-04')
    source.add('drawing-unfinished', type_id='c', plan=None, actual=None)
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    overview = service.overview()
    assert len(source.sql) == 2
    assert overview.equipment.model_dump() == dict(total=6, completed=4, on_time=3, total_rate=66.67, on_time_rate=50.0)
    assert overview.drawing.model_dump() == dict(total=2, completed=1, on_time=1, total_rate=50.0, on_time_rate=50.0)
    filtered = service.report(query(document_kinds=['equipment'], equipment={'projects': ['p1'], 'responsible_people': []}))
    assert filtered.summaries.equipment.total == 0 and filtered.summaries.drawing is None
    assert service.overview() == overview


def test_empty_overview_returns_both_kinds_without_nan_or_division_by_zero(source):
    overview = PdmStatisticsService(PdmStatisticsRepository(source)).overview()
    for counts in [overview.equipment, overview.drawing]:
        assert counts.model_dump() == dict(total=0, completed=0, on_time=0, total_rate=None, on_time_rate=None)


@pytest.mark.parametrize('group_by', ['project', 'profession'])
def test_group_subtotals_reconcile_and_rates_use_total_counts(source, group_by):
    source.add('first')
    source.add('second', type_id='a2', project='p2', profession='f2', actual='2026-11-13')
    source.add('third', project='p2', profession='f2', actual='')
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(group_by=group_by))
    assert report.summaries.equipment.total == 3 and report.summaries.equipment.total_rate == 33.33
    tables = [table for table in report.tables if table.kind == 'equipment']
    assert len(tables) == 2
    assert [table.totals.total for table in tables] == [1, 2]
    assert [table.totals.total_rate for table in tables] == [100, 0]
    assert sum(table.totals.total for table in tables) == report.summaries.equipment.total
    for table in tables:
        category = [row for row in table.rows if row.category == '技术协议-按设备计']
        assert sum(row.total for row in category if not row.subtotal) == category[-1].total == table.totals.total
        assert category[-1].subtotal and category[-1].group_name == '总计'


@pytest.mark.parametrize('kinds, expected_count', [(['equipment'], 3), (['drawing'], 1), (['equipment', 'drawing'], 4)])
def test_summary_contains_every_document_template_without_extra_aggregate_queries(source, kinds, expected_count):
    source.add('equipment')
    source.add('drawing', type_id='c')
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=kinds))
    assert len(report.tables) == expected_count
    assert len({table.key for table in report.tables}) == expected_count
    assert len(source.sql) == len(kinds)
    if 'equipment' in kinds:
        assert report.summaries.equipment.total == 1
        assert sum(table.totals.total for table in report.tables if table.kind == 'equipment') == 3


@pytest.mark.parametrize('group_by, inner_label, expected_scopes', [
    ('project', '专业', ['项目一', '项目二']), ('profession', '项目', ['船体', '轮机'])])
def test_each_scope_gets_its_own_table_with_only_related_inner_groups(source, group_by, inner_label, expected_scopes):
    source.add('p1-f1')
    source.add('p1-f2', profession='f2', actual='2026-11-15')
    source.add('p2-f2', project='p2', profession='f2', actual='')
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=['equipment'], group_by=group_by))
    assert [table.scope_label for table in report.tables] == expected_scopes
    assert all(table.group_label == inner_label for table in report.tables)
    assert report.summaries.equipment.total == 3 and report.summaries.equipment.total_rate == 33.33
    assert sum(table.totals.total for table in report.tables) == 3
    inner_names = [[row.group_name for row in table.rows if row.category == '技术协议-按设备计' and not row.subtotal] for table in report.tables]
    assert inner_names == ([DOCUMENT_PROFESSIONS] * 2 if group_by == 'project' else [['项目一'], ['项目一', '项目二']])


@pytest.mark.parametrize('group_by', ['summary', 'project'])
def test_profession_rows_are_fixed_and_merge_names_without_losing_other_documents(source, group_by):
    source.db.executemany('INSERT INTO PDM_DesignProfessional VALUES (?,?)', [
        ('f3', '船体'), ('f4', '工法涂装'), ('f5', '机管'), ('f6', '罐体结构')])
    for ident, profession in [('first', 'f1'), ('same-name', 'f3'), ('paint', 'f4'),
                             ('piping', 'f5'), ('tank', 'f6'), ('missing', None)]:
        source.add(ident, profession=profession)
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=['equipment'], group_by=group_by))
    table = next(table for table in report.tables if table.group_label == '专业')
    for category in {row.category for row in table.rows}:
        rows = [row for row in table.rows if row.category == category]
        assert [row.group_name for row in rows] == [*DOCUMENT_PROFESSIONS, '总计']
        assert len({row.group_id for row in rows}) == 9
    rows = table.rows[:9]
    assert rows[3].group_name == '船体' and rows[3].total == 2
    assert rows[7].group_name == '工法' and rows[7].total == 0
    assert rows[-1].total == table.totals.total == report.summaries.equipment.total == 6
    assert sum(row.total for row in rows if not row.subtotal) == 2


@pytest.mark.parametrize('group_by', ['summary', 'project', 'profession'])
@pytest.mark.parametrize('empty_period', [False, True])
def test_all_tables_keep_the_complete_document_templates_with_type_filters(source, group_by, empty_period):
    source.add('selected-equipment')
    source.add('excluded-equipment', type_id='b')
    source.add('selected-drawing', type_id='c')
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(
        group_by=group_by, start_date='2026-12-01' if empty_period else '2026-11-01', end_date='2026-12-31',
        equipment={'types': ['设备技术协议-按设备统计']}, drawing={'types': ['预审图']}))
    assert len(report.tables) == (4 if group_by == 'summary' else 2)
    for table in report.tables:
        assert list(dict.fromkeys(row.category for row in table.rows)) == DOCUMENT_CATEGORIES[table.kind]
        for category in DOCUMENT_CATEGORIES[table.kind]:
            rows = [row for row in table.rows if row.category == category]
            if table.group_label:
                names = DOCUMENT_PROFESSIONS if table.group_label == '专业' else ['项目一']
                assert [row.group_name for row in rows] == [*names, '总计']
                assert [row.subtotal for row in rows] == [False] * len(names) + [True]
            else:
                assert len(rows) == 1 and not rows[0].subtotal
            expected = int(not empty_period and category == DOCUMENT_CATEGORIES[table.kind][0])
            assert rows[-1].total == rows[-1].completed == rows[-1].on_time == expected
            assert rows[-1].total_rate == (100 if expected else None)
        assert table.totals.total == getattr(report.summaries, table.kind).total == int(not empty_period)


@pytest.mark.parametrize('kind,type_id', [('equipment', 'a'), ('drawing', 'c')])
def test_profession_partition_merges_same_names_and_keeps_non_template_names(source, kind, type_id):
    source.db.executemany('INSERT INTO PDM_DesignProfessional VALUES (?,?)', [('f3', '船体'), ('f4', '罐体结构')])
    source.add('first', type_id=type_id)
    source.add('same-profession', type_id=type_id, project='p2', profession='f3')
    source.add('other-profession', type_id=type_id, profession='f4')
    source.add('missing-profession', type_id=type_id, profession=None)
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=[kind], group_by='profession'))
    assert [table.scope_label for table in report.tables] == ['船体', '罐体结构']
    assert report.tables[0].totals.total == 2
    assert report.tables[1].totals.total == 1
    assert getattr(report.summaries, kind).total == 4
    assert [row.group_name for row in report.tables[0].rows[:3]] == ['项目一', '项目二', '总计']


@pytest.mark.parametrize('group_by', ['summary', 'project', 'profession'])
def test_missing_projects_do_not_generate_placeholder_rows_or_tables(source, group_by):
    source.add('valid')
    source.add('missing', project=None)
    source.add('orphan', project='deleted')
    source.db.execute("INSERT INTO BasicConfig_ProjectInfo VALUES ('p3','  ','S3')")
    source.add('blank-name', project='p3')
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=['equipment'], group_by=group_by))
    assert report.summaries.equipment.total == 4
    assert all('未填写' not in table.scope_label for table in report.tables)
    assert all(row.group_name != '未填写' for table in report.tables for row in table.rows)
    if group_by == 'project':
        assert [table.scope_label for table in report.tables] == ['项目一']
        assert report.tables[0].totals.total == 1
    else:
        project_table = next(table for table in report.tables if table.group_label == '项目')
        assert [row.group_name for row in project_table.rows[:2]] == ['项目一', '总计']
        assert project_table.rows[0].total == 1 and project_table.rows[1].total == 4


def test_scopes_and_empty_owner_selection_do_not_expand_results(source):
    source.add('first')
    source.add('second', project='p2', profession='f2')
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    result = service.report(query(equipment={'projects': ['p1'], 'professions': ['f1'], 'levels': ['A'], 'areas': ['机舱'], 'manufactory': ['是'], 'responsible_people': ['甲']}))
    assert result.tables[0].totals.total == 1
    assert service.report(query(equipment={'responsible_people': []})).tables[0].totals.total == 0
    assert service.report(query(equipment={'projects': ["p1' OR 1=1 --"]})).tables[0].totals.total == 0
    assert all("p1' OR 1=1 --" not in sql for sql, _ in source.sql)
    assert service.report(query(equipment={'types': ['设备技术协议-按单协议统计']})).tables[0].totals.total == 0


def test_real_manufactory_encodings_share_filter_values_without_treating_missing_as_false(source):
    for ident, raw in [('boolean-yes', 'TRUE'), ('boolean-no', 'FALSE'), ('text-yes', '是'),
                       ('text-no', '否'), ('missing', None), ('unrecognized', 'NA')]:
        source.add(ident)
        source.db.execute('UPDATE PDM_DesignDocumentInfo SET Custom14=? WHERE ID=?', (raw, ident))
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    for selection, expected in [(['是'], 2), (['否'], 2), (['是', '否'], 4), ([''], 1), (['NA'], 1), ([], 6)]:
        report = service.report(query(document_kinds=['equipment'], equipment={'manufactory': selection}))
        assert report.summaries.equipment.total == expected
    expression = PdmStatisticsRepository.fields('equipment')['manufactory']
    options_sql = []
    def option_rows(sql, parameters):
        sqlglot.parse_one(sql, read='tsql')
        options_sql.append(sql)
        return []
    source.fetch_all = option_rows
    service.options(PdmOptionsQuery(kind='equipment'))
    assert expression in options_sql[0]


def test_non_template_professions_keep_letter_level_filter_and_global_counts(source):
    source.db.executemany('INSERT INTO PDM_DesignProfessional VALUES (?,?)', [('f3', '罐体结构'), ('f4', '罐体管装')])
    source.add('tank-structure', profession='f3')
    source.add('tank-piping', profession='f4')
    source.db.execute("UPDATE PDM_DesignDocumentInfo SET Custom12='B', Custom13='NA'")
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=['equipment'], group_by='profession', equipment={'levels': ['B']}))
    assert {table.scope_label for table in report.tables} == {'罐体结构', '罐体管装'}
    assert sum(table.totals.total for table in report.tables) == 2
    assert report.summaries.equipment.total == 2

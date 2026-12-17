from tests.web_fixtures import embedded_app, request_for, replace_database_services
from tests.line_fixtures import cutting_settings
import pytest
import sqlglot
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.modules.pdm import routes as api
from app.api.auth import require_admin, require_user
from app.modules.pdm.statistics_repository import PdmStatisticsRepository
from app.models.pdm_statistics import PdmOptionDictionary, PdmOption, PdmOptionsQuery, PdmStatisticsQuery
from app.modules.pdm.statistics import PdmStatisticsService


from tests.pdm_statistics_fixtures import query
from tests.pdm_statistics_fixtures import source as source


@pytest.mark.parametrize('kind,type_id', [('equipment', 'a'), ('drawing', 'c')])
def test_project_statistics_and_candidate_groups_share_one_source_read(source, kind, type_id):
    source.add('moving', type_id=type_id)
    fetch = source.fetch_all
    def move_after_read(sql, parameters):
        rows = fetch(sql, parameters)
        if len(source.sql) == 1:
            source.db.execute("UPDATE PDM_DesignDocumentInfo SET ProjectInfoID='p2' WHERE ID='moving'")
        return rows
    source.fetch_all = move_after_read
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    selected = query(document_kinds=[kind], group_by='profession')
    report = service.report(selected)
    table = report.tables[0]
    assert table.totals.total == sum(row.total for row in table.rows if not row.subtotal) == 1
    assert {row.group_name for row in table.rows if not row.subtotal} == {'项目一'}
    assert len(source.sql) == 1
    refreshed = service.report(selected).tables[0]
    assert {row.group_name for row in refreshed.rows if not row.subtotal} == {'项目二'}
    assert refreshed.totals.total == 1


def test_completed_drawing_without_plan_is_on_time_and_uses_actual_date_scope(source):
    source.add('unplanned-completed', type_id='c', plan=None, actual='2026-11-04')
    source.add('planned-completed', type_id='c')
    source.add('unplanned-before-range', type_id='c', plan=None, actual='2026-10-31')
    source.add('unplanned-after-range', type_id='c', plan='', actual='2026-11-11')
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=['drawing']))
    assert report.summaries.drawing.total == report.summaries.drawing.completed == report.summaries.drawing.on_time == 2


@pytest.mark.parametrize('kind,type_id', [('equipment', 'a'), ('drawing', 'c')])
@pytest.mark.parametrize('date_basis,completed,on_time', [('plan', 2, 2), ('actual', 3, 1)])
def test_date_basis_switches_population_and_falls_back_only_for_blank_selected_dates(source, kind, type_id, date_basis, completed, on_time):
    source.add('actual-in-range', type_id=type_id, plan='2026-10-31', actual='2026-11-03')
    source.add('plan-in-range', type_id=type_id, plan='2026-11-05', actual='2026-10-30')
    source.add('missing-actual', type_id=type_id, plan='2026-11-05', actual=' ')
    source.add('missing-plan', type_id=type_id, plan=None, actual='2026-11-04')
    source.add('missing-both', type_id=type_id, plan=None, actual=None)
    source.add('invalid-actual', type_id=type_id, plan='2026-11-05', actual='bad')
    source.add('invalid-plan', type_id=type_id, plan='bad', actual='2026-11-04')
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    report = service.report(query(document_kinds=[kind], date_basis=date_basis))
    assert report.date_basis == date_basis
    result = getattr(report.summaries, kind)
    assert (result.total, result.completed, result.on_time) == (5, completed, on_time)
    assert result.total_rate == completed / 5 * 100
    assert result.on_time_rate == on_time / 5 * 100
    empty_owners = service.report(query(document_kinds=[kind], date_basis=date_basis, **{kind: {'responsible_people': []}}))
    assert getattr(empty_owners.summaries, kind).total == 0


@pytest.mark.parametrize('start,end', [('2026-11-01', '2026-11-10'), ('2026-12-01', '2026-12-31')])
@pytest.mark.parametrize('date_basis', ['plan', 'actual'])
def test_both_dates_blank_are_unfinished_in_every_interval_and_still_respect_filters(source, start, end, date_basis):
    source.add('null-dates', type_id='c', plan=None, actual=None)
    source.add('blank-dates', type_id='c', plan='  ', actual='')
    source.add('other-project', type_id='c', project='p2', plan=None, actual=None)
    source.add('abandoned', type_id='c', plan=None, actual=None, abandoned=1)
    report = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=['drawing'], start_date=start, end_date=end, date_basis=date_basis, drawing={'projects': ['p1']}))
    assert report.summaries.drawing.model_dump() == dict(total=2, completed=0, on_time=0, total_rate=0.0, on_time_rate=0.0)


def test_invalid_nonempty_dates_are_not_treated_as_blank_unplanned_documents(source):
    source.add('invalid-plan', type_id='c', plan='not-a-date', actual='2026-11-04')
    source.add('invalid-actual', type_id='c', plan=None, actual='not-a-date')
    source.add('both-invalid', type_id='c', plan='bad', actual='bad')
    result = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(document_kinds=['drawing']))
    assert result.summaries.drawing.total == 0


def test_zero_denominator_and_query_validation(source):
    result = PdmStatisticsService(PdmStatisticsRepository(source)).report(query())
    assert result.tables[0].totals.total_rate is None
    for change in [dict(equipment={'types': ['完工文档']}), dict(end_date='2026-10-01'), dict(document_kinds=['drawing', 'drawing']), dict(date_basis='created')]:
        values = dict(document_kinds=['equipment'], start_date='2026-11-01', end_date='2026-11-10')
        values.update(change)
        with pytest.raises(ValidationError):
            PdmStatisticsQuery.model_validate(values)
    with pytest.raises(ValidationError):
        PdmOptionsQuery.model_validate({'kind': 'equipment', 'filters': {'types': ['预审图']}})


def test_profession_order_and_zero_rows_follow_document(source):
    source.db.execute("INSERT INTO PDM_DesignProfessional VALUES ('f3','总体')")
    source.add('first', profession='f3', plan='2026-10-01')
    source.add('second', profession='f1')
    source.add('third', profession='f2')
    tables = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(group_by='profession')).tables
    assert [table.scope_label for table in tables if table.kind == 'equipment'] == ['总体', '船体', '轮机']
    assert tables[0].totals.total == 0 and tables[0].totals.total_rate is None


def test_options_contract_scope_parameters_and_blank_owner_label(source):
    def values(sql, parameters):
        sqlglot.parse_one(sql, read='tsql')
        assert 'p2' in parameters and 'f2' in parameters
        assert sql.count('?') == len(parameters)
        return [dict(field='projects', value='p2', label='项目二 · S2'),
                dict(field='professions', value='f2', label='轮机'),
                dict(field='responsible_people', value='', label='')]
    source.fetch_all = values
    result = PdmStatisticsService(PdmStatisticsRepository(source)).options(PdmOptionsQuery.model_validate(dict(kind='equipment', filters=dict(projects=['p2'], professions=['f2']))))
    assert result.projects[0].value == 'p2'
    assert result.responsible_people[0].value == ''
    assert result.responsible_people[0].label == '未填写'


@pytest.mark.parametrize('kind', ['equipment', 'drawing'])
def test_option_dictionary_preserves_multiselect_scope_and_deduplicates_source_records(source, kind):
    source.db.executemany('INSERT INTO PDM_DocumentType VALUES (?,?,?)', [
        ('recognition', '设备认可资料', 8), ('work', '设备工作资料', 9),
        ('finish', '设备完工资料', 10), ('review', '详设送审图', 0)])
    source.db.execute("INSERT INTO BasicConfig_ProjectInfo VALUES ('p3','无文档项目','S3')")
    entries = [('a', 'p1', 'f1', '甲'), ('a', 'p1', 'f2', '乙'), ('recognition', 'p2', 'f1', ''),
               ('c', 'p1', 'f1', '甲'), ('review', 'p2', 'f2', ''), ('c', 'p2', None, '丙')]
    for index, (type_id, project, profession, owner) in enumerate(entries):
        source.add(str(index), type_id=type_id, project=project, profession=profession, owner=owner)
    source.add('duplicate', type_id='a')
    source.add('abandoned', abandoned=1, owner='不能出现')
    source.add('generic', type_id='d', owner='不能出现')
    repository = PdmStatisticsRepository(source)
    dictionary = PdmOptionDictionary(projects=[PdmOption.model_validate(row) for row in repository.project_options()],
                                     records=repository.option_records(kind))
    assert len(dictionary.records) == 3
    for filters, expected_professions, expected_people in [
        ({}, {'f1', 'f2'} if kind == 'equipment' else {'f1', 'f2', ''}, {'甲', '乙', ''} if kind == 'equipment' else {'甲', '', '丙'}),
        ({'projects': ['p1'], 'professions': ['f1']}, {'f1', 'f2'} if kind == 'equipment' else {'f1'}, {'甲'}),
        ({'projects': ['p1', 'p2'], 'professions': ['f2']}, {'f1', 'f2'} if kind == 'equipment' else {'f1', 'f2', ''}, {'乙'} if kind == 'equipment' else {''}),
        ({'projects': ['p3']}, set(), set()),
        ({'types': ['设备认可资料'] if kind == 'equipment' else ['送审图']}, {'f1'} if kind == 'equipment' else {'f2'}, {''}),
    ]:
        result = PdmStatisticsService._dictionary_options(dictionary, PdmOptionsQuery(kind=kind, filters=filters))
        assert {item.value for item in result.professions} == expected_professions
        assert {item.value for item in result.responsible_people} == expected_people
        assert result.projects == dictionary.projects
        assert {item.value for item in result.projects} == {'p1', 'p2', 'p3'}
        if '' in expected_people:
            assert next(item for item in result.responsible_people if item.value == '').label == '未填写'


@pytest.mark.parametrize('kind', ['equipment', 'drawing'])
def test_project_options_include_engineering_projects_without_documents_and_ignore_document_scope(source, kind):
    source.db.executemany('INSERT INTO BasicConfig_ProjectInfo VALUES (?,?,?)', [
        ('p3', '尚无文档的项目', 'S3'), ('p4', '  ', 'S4'), (None, '无编号项目', 'S5')])
    source.add('existing')
    def project_rows(sql, parameters):
        assert sql.count('?') == len(parameters)
        parsed = sqlglot.parse_one(sql.replace('dbo.', ''), read='tsql')
        assert isinstance(parsed, sqlglot.exp.Union)
        project_branch = parsed.expression.copy().transform(
            lambda node: sqlglot.exp.Literal.string(node.this) if isinstance(node, sqlglot.exp.National) else node)
        # SQL Server uses + for text concatenation; SQLite requires ||.
        for addition in list(project_branch.find_all(sqlglot.exp.Add)):
            addition.replace(sqlglot.exp.DPipe(this=addition.this, expression=addition.expression))
        assert not list(project_branch.find_all(sqlglot.exp.Placeholder))
        return [dict(zip(['field', 'value', 'label'], row, strict=True))
                for row in source.db.execute(project_branch.sql(dialect='sqlite'))]
    source.fetch_all = project_rows
    service = PdmStatisticsService(PdmStatisticsRepository(source))
    for filters in [{}, {'projects': ['p1'], 'professions': ['f1']}, {'projects': ['p3']}]:
        options = service.options(PdmOptionsQuery(kind=kind, filters=filters))
        assert {option.value: option.label for option in options.projects} == {
            'p1': '项目一 · S1', 'p2': '项目二 · S2', 'p3': '尚无文档的项目 · S3'}


def test_empty_period_keeps_selected_project_and_profession_in_title(source):
    source.add('outside-period', plan='2026-10-01')
    table = PdmStatisticsService(PdmStatisticsRepository(source)).report(query(equipment=dict(projects=['p1'], professions=['f1']))).tables[0]
    assert table.totals.total == 0
    assert table.scope_label == '项目一 / 船体'


def test_report_http_contract_role_validation_and_failure_redaction(source, monkeypatch):
    source.add('first')
    cfg = cutting_settings(file_database_enabled=True, file_source_key='pdm-source')
    app = embedded_app(cfg)
    app.include_router(api.router)
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
    replace_database_services(app, shared_reports={
        api.PDM_STATISTICS_SCOPE: PdmStatisticsService(PdmStatisticsRepository(source))})
    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'pdm-test'
        return await call_next(request)
    with TestClient(app) as client:
        response = client.post('/api/v1/pdm-statistics/report', json=query().model_dump(mode='json'))
        assert response.status_code == 200
        assert response.json()['data']['tables'][0]['totals']['total_rate'] == 100
        assert response.json()['data']['date_basis'] == 'plan'
        actual = client.post('/api/v1/pdm-statistics/report', json=query(date_basis='actual').model_dump(mode='json'))
        assert actual.status_code == 200 and actual.json()['data']['date_basis'] == 'actual'
        response = client.get('/api/v1/pdm-statistics/overview')
        assert response.status_code == 200
        assert response.json()['data']['equipment']['total_rate'] == 100
        assert response.json()['data']['drawing']['total'] == 0
        assert client.post('/api/v1/pdm-statistics/report', json={}).status_code == 422
        def fail(*args):
            raise RuntimeError('password=not-for-client')
        monkeypatch.setattr(source, 'fetch_all', fail)
        response = client.post('/api/v1/pdm-statistics/report', json=query().model_dump(mode='json'))
        assert response.status_code == 502 and 'not-for-client' not in response.text
        response = client.get('/api/v1/pdm-statistics/overview')
        assert response.status_code == 502 and 'not-for-client' not in response.text
        app.dependency_overrides.clear()
        app.dependency_overrides[require_user] = lambda: {'role': 'worker'}
        assert client.post('/api/v1/pdm-statistics/report', json=query().model_dump(mode='json')).status_code == 403
        assert client.get('/api/v1/pdm-statistics/overview').status_code == 403


def test_disabled_source_does_not_fall_back_to_mock(tmp_path):
    from tests.line_fixtures import configuration

    request = request_for(embedded_app(configuration(tmp_path, file_database_enabled=False)))
    with pytest.raises(Exception) as error:
        api.service(request)
    assert error.value.status_code == 503


def test_main_mount_and_shared_source_identity(source):
    from app import main
    from app.core.sql_capacity import current_sql_identity
    from tests.web_fixtures import configure_web
    source.add('first')
    cfg = cutting_settings(file_database_enabled=True, file_source_key='pdm-source', dispatch_source_key='magic-source')
    app = main.create_app(cfg)
    configure_web(app, cfg)

    class SharedReports(dict):
        def get(self, key, default=None):
            assert current_sql_identity.get().source_key == 'pdm-source'
            return super().get(key, default)

    replace_database_services(app, shared_reports=SharedReports({
        api.PDM_STATISTICS_SCOPE: PdmStatisticsService(PdmStatisticsRepository(source))}))
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
    # No lifespan: this isolated request must not build a production Runtime.
    client = TestClient(app)
    try:
        response = client.post('/api/v1/pdm-statistics/report', json=query().model_dump(mode='json'))
        assert response.status_code == 200
        assert response.json()['data']['tables'][0]['totals']['total'] == 1
    finally:
        client.close()

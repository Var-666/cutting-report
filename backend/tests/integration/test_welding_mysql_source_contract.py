"""Integration against an isolated MySQL fixture; never a production host.

Run with TEST_MYSQL_PORT=<local-test-port> pytest backend/tests/integration/test_welding_mysql_production.py.
"""


from tests.web_fixtures import embedded_app
from tests.postgres_fixtures import state_settings
from datetime import date, datetime
from zoneinfo import ZoneInfo
import pytest
from dataclasses import replace
from tests.database_test_config import database_test_port
from tests.verified_role_fixtures import build_domain_runtime, verified_deployment
from app.database.mysql import MySqlClient
from app.database.mysql import MySqlUnavailable
from app.modules.welding.export import WeldingExport
from app.modules.welding.repository import WeldingRepository, job_conditions, valid_serial, valid_time
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import WeldingService


from tests.welding_mysql_integration_fixtures import period
from tests.welding_mysql_integration_fixtures import reference_common_statistics, reference_part_conditions
from tests.welding_mysql_integration_fixtures import weld_mysql as weld_mysql


pytestmark = pytest.mark.xdist_group('welding-mysql')


def test_real_mysql_export_closes_at_17_and_counts_parts_per_window(weld_mysql, monkeypatch):

    jobs = weld_mysql.read_for_export('jobs', period(), row_limit=5001, include_closing_comparison=True)
    today = jobs['closing_comparison'][0]
    assert today['end'].isoformat(timespec='minutes') == '2026-10-01T17:00+08:00'
    assert today['totals']['job_count'] == 5
    assert jobs['summary']['job_count'] == 6
    device = weld_mysql.read_for_export('equipment', period(device_no=0), row_limit=5001, include_closing_comparison=True)
    assert device['closing_comparison'][0]['totals']['weld_length_m'] == 4
    parts = weld_mysql.read_for_export('parts', WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 2), state=3),
                                      row_limit=5001, include_closing_comparison=True)
    assert [column['totals'] for column in parts['closing_comparison']] == [{'part_row_count': 1}] * 3
    from app.modules.reports.analysis.llm import LlmService
    from tests.analysis_fakes import model_analysis
    cfg = replace(weld_mysql.settings, llm_enabled=True)
    service = WeldingService(cfg, weld_mysql.repository)
    monkeypatch.setattr(LlmService, 'analyze_context', lambda self, kind, context: model_analysis(kind, context))
    content, media = WeldingExport(cfg, service, None).generate('jobs', period(), 'html')
    assert media.startswith('text/html')
    html = content.decode('utf-8')
    assert '日、周、月同期对比' in html and '2026-10-01 17:00' in html


def test_real_mysql_week_and_month_use_complete_calendar_days(weld_mysql):
    import mysql.connector

    stamps = ['2026-10-31 23:59:59', '2026-11-01 00:00:00', '2026-11-15 23:59:59',
              '2026-11-16 00:00:00', '2026-11-17 17:00:00', '2026-11-18 16:59:59', '2026-11-18 17:00:00']
    root = mysql.connector.connect(host='127.0.0.1', port=database_test_port('TEST_MYSQL_PORT'), user='root',
                                   password='weld-local-test-only', database='codex_welding_test')
    cursor = root.cursor()
    try:
        cursor.executemany('''INSERT INTO weld_info_table
            (id,serial_number,device_no,weld_type,weld_lenght,used_time,end_time)
            VALUES (%s,%s,0,1,1000,3600,%s)''', [(200 + i, f'boundary-{i}', stamp) for i, stamp in enumerate(stamps)])
        cursor.executemany('INSERT INTO weld_part_info_table (id,serial_number,device_no) VALUES (%s,%s,0)',
                           [(200 + i, f'boundary-{i}') for i in range(len(stamps))])
        root.commit()
        selected = WeldingQuery(start=date(2026, 11, 18), end=date(2026, 11, 18), device_no=0)
        now = datetime(2026, 11, 18, 18, tzinfo=ZoneInfo('Asia/Shanghai'))
        with weld_mysql.repository.client.snapshot() as session:
            for kind in ['daily', 'jobs', 'equipment', 'parts']:
                columns = weld_mysql._closing_comparison(session, kind, selected, now)
                metric = 'part_row_count' if kind == 'parts' else 'job_count'
                assert [column['totals'][metric] for column in columns] == [2, 2, 4]
                assert columns[1]['start'].isoformat() == '2026-11-16T00:00:00+08:00'
                assert columns[2]['start'].isoformat() == '2026-11-01T00:00:00+08:00'
                assert columns[1]['end'] == columns[2]['end'] == datetime(2026, 11, 18, tzinfo=now.tzinfo)
    finally:
        cursor.execute('DELETE FROM weld_info_table WHERE id >= 200')
        cursor.execute('DELETE FROM weld_part_info_table WHERE id >= 200')
        root.commit()
        cursor.close()
        root.close()


def test_line_scope_intersects_device_filter_for_jobs_and_parts(weld_mysql):
    client = weld_mysql.repository.client
    line = WeldingRepository(client, device_nos=(0,))
    with client.snapshot() as session:
        jobs, total = line.jobs(session, period())
        assert total == 2 and {row['id'] for row in jobs} == {2, 6}
        parts, total = line.parts(session, period())
        assert total == 1 and parts[0]['id'] == 1
        other = period(device_no=1)
        assert weld_mysql.repository.jobs(session, other)[1] > 0
        assert weld_mysql.repository.parts(session, other)[1] > 0
        assert line.jobs(session, other) == ([], 0)
        assert line.parts(session, other) == ([], 0)


def test_real_mysql_filters_page_state_and_association(weld_mysql):
    report = weld_mysql.report('jobs', period(device_no=0, robot_no=0, page_size=1))
    assert report['total'] == 1 and report['items'][0]['id'] == 6
    assert report['items'][0]['weld_length_m'] == 4
    assert weld_mysql.report('jobs', period(page_size=1, page=2))['items'][0]['id'] != weld_mysql.report('jobs', period(page_size=1))['items'][0]['id']
    parts = weld_mysql.report('parts', period(state=3))
    assert parts['total'] == 1 and parts['items'][0]['id'] == 1
    assert parts['summary']['weld_length_m'] == 6
    assert parts['summary']['part_actual_length_m'] == 10
    all_parts = weld_mysql.report('parts', period())
    assert all_parts['summary']['part_actual_length_m'] is None
    assert all_parts['meta']['ambiguous_part_count'] == 1
    assert all_parts['meta']['unlinked_part_count'] == 1
    assert all(row['project_no'] != 'P2' for row in all_parts['projects'])
    assert weld_mysql.part(1)['total'] == 2
    assert weld_mysql.part(1)['items'][0]['robot_no'] == 2
    assert weld_mysql.part(3)['association_status'] == 'pending_verification'
    assert weld_mysql.part(9999) is None
    empty = weld_mysql.report('jobs', period(device_no=999))
    assert empty['total'] == 0 and empty['summary']['job_count'] == 0
    assert empty['summary']['output_per_hour'] is None


@pytest.mark.parametrize('changes', [{}, {'device_no': 0}, {'device_no': 0, 'robot_no': 0, 'weld_type': 0},
    {'anomalies_only': True}, {'serial_number': 'p-A'}, {'state': 0}, {'project_no': 'P2', 'part_state': 0},
    {'device_no': 999}, {'end': date(2026, 10, 31)}, {'start': date(2026, 2, 1), 'end': date(2026, 2, 28)},
    pytest.param({'start': date(2026, 9, 30), 'end': date(2026, 9, 30)}, id='null-dimensions')])
def test_combined_statistics_match_original_queries_and_materialize_the_source_once(weld_mysql, changes):
    import json
    from decimal import Decimal
    repository = weld_mysql.repository
    query = WeldingQuery.model_validate({**period().model_dump(), **changes})
    with repository.client.snapshot() as session:
        expected = reference_common_statistics(repository, session, query)
        captured = []
        class RecordingSession:
            def fetch(self, sql, values=(), **kwargs):
                captured.append((sql, values))
                return session.fetch(sql, values, **kwargs)
        actual = repository.statistics(RecordingSession(), query)
        assert len(captured) == 1
        for old, new in zip(expected, actual, strict=True):
            old_rows, new_rows = ([old], [new]) if isinstance(old, dict) else (old, new)
            assert len(old_rows) == len(new_rows)
            for old_row, new_row in zip(old_rows, new_rows, strict=True):
                assert old_row.keys() == new_row.keys()
                for key, value in old_row.items():
                    if isinstance(value, (int, float, Decimal)):
                        assert float(new_row[key]) == pytest.approx(float(value)), key
                    else:
                        assert new_row[key] == value, key
        sql, values = captured[0]
        plan = json.loads(session.fetch('EXPLAIN FORMAT=JSON ' + sql, values)[0]['EXPLAIN'])
        def source_nodes(node):
            if isinstance(node, dict):
                return int(node.get('table_name') == 'source_job') + sum(source_nodes(value) for value in node.values())
            return sum(source_nodes(value) for value in node) if isinstance(node, list) else 0
        assert source_nodes(plan) == 1, 'all aggregates must share one materialization of the source interval'


@pytest.mark.parametrize('changes', [{}, {'device_no': 0}, {'part_state': 0}, {'part_state': 3},
    {'project_no': 'P2'}, {'project_no': 'P3'}, {'serial_number': 'p-A', 'page': 2, 'page_size': 1},
    {'serial_number': 'absent'}, {'sort_by': 'length', 'descending': False},
    {'end': date(2026, 10, 31)}, {'start': date(2026, 2, 1), 'end': date(2026, 2, 28)}])
def test_part_scope_matches_original_project_totals_and_page_queries(weld_mysql, changes):
    import json
    from app.modules.welding.repository import PART_FIELDS
    repository = weld_mysql.repository
    query = WeldingQuery.model_validate({**period().model_dump(), **changes})
    where, values = job_conditions(query)
    conditions, part_values = reference_part_conditions(repository, query)
    with repository.client.snapshot() as session:
        projects = session.fetch(f'SELECT p.project_no, MIN(p.project_name) AS project_name, COUNT(*) AS part_count, '
            f'SUM(CASE WHEN p.reality_lenght >= 0 THEN p.reality_lenght ELSE 0 END) / 1000 AS cumulative_actual_length_m '
            f'FROM weld_part_info_table p WHERE {valid_serial("p.serial_number")} '
            f'AND (SELECT COUNT(*) FROM weld_part_info_table owner WHERE owner.serial_number=p.serial_number)=1 '
            f'AND EXISTS (SELECT 1 FROM weld_info_table j WHERE {where} AND {valid_time("j.end_time")} AND j.serial_number=p.serial_number) '
            f'GROUP BY p.project_no ORDER BY part_count DESC,p.project_no LIMIT 101', values)
        totals = session.fetch(f'SELECT COUNT(*) AS part_row_count, '
            f'COALESCE(SUM(CASE WHEN p.reality_lenght >= 0 THEN p.reality_lenght ELSE 0 END),0)/1000 AS part_actual_length_m, '
            f'COALESCE(SUM((SELECT COUNT(*) FROM weld_part_info_table owner WHERE owner.serial_number=p.serial_number)>1),0) AS ambiguous_part_rows, '
            f'COALESCE(SUM(CASE WHEN p.used_time<0 OR p.weld_used_time<0 OR p.weld_used_time>p.used_time OR p.weld_rate<0 '
            f'OR p.weld_rate>1 OR p.arc_rate<0 OR p.arc_rate>1 THEN 1 ELSE 0 END),0) AS invalid_part_rows '
            f'FROM weld_part_info_table p WHERE {conditions}', part_values)[0]
        if totals['ambiguous_part_rows']:
            totals['part_actual_length_m'] = None
        captured = []
        class RecordingSession:
            def fetch(self, sql, values=(), **kwargs):
                captured.append((sql, values))
                return session.fetch(sql, values, **kwargs)
        actual_projects, actual_totals = repository.part_statistics(RecordingSession(), query)
        assert actual_projects == projects
        assert actual_totals == totals
        assert len(captured) == 1
        sql, bound = captured[0]
        plan = json.loads(session.fetch('EXPLAIN FORMAT=JSON '+sql, bound)[0]['EXPLAIN'])
        def physical_nodes(node, alias):
            if isinstance(node, dict):
                return int(node.get('table_name') == alias) + sum(physical_nodes(value, alias) for value in node.values())
            return sum(physical_nodes(value, alias) for value in node) if isinstance(node, list) else 0
        visits = (physical_nodes(plan, 'part_job'), physical_nodes(plan, 'source_part'))
        assert all(count <= 1 for count in visits)
        if totals['part_row_count']:
            assert visits == (1, 1)
        column = {'time': 'end_time', 'length': 'reality_lenght', 'id': 'id'}[query.sort_by]
        direction = 'DESC' if query.descending else 'ASC'
        expected = session.fetch(f'SELECT {PART_FIELDS} FROM weld_part_info_table p WHERE {conditions} '
            f'ORDER BY {column} {direction},id {direction} LIMIT %s OFFSET %s',
            (*part_values, query.page_size, (query.page-1)*query.page_size))
        rows, total = repository.parts(session, query, total=totals['part_row_count'])
        assert rows == expected and total == totals['part_row_count']


def test_real_mysql_snapshot_is_repeatable_and_account_is_readonly(weld_mysql):
    import mysql.connector
    writer = mysql.connector.connect(host='127.0.0.1', port=weld_mysql.repository.client.config.port, user='root', password='weld-local-test-only', database='codex_welding_test')
    cursor = writer.cursor()
    try:
        with weld_mysql.repository.client.snapshot() as session:
            before = session.fetch('SELECT weld_lenght FROM weld_info_table WHERE id=1', limit=1)[0]['weld_lenght']
            cursor.execute('UPDATE weld_info_table SET weld_lenght=1500 WHERE id=1')
            writer.commit()
            assert session.fetch('SELECT weld_lenght FROM weld_info_table WHERE id=1', limit=1)[0]['weld_lenght'] == before
        with weld_mysql.repository.client.snapshot() as session:
            assert session.fetch('SELECT weld_lenght FROM weld_info_table WHERE id=1', limit=1)[0]['weld_lenght'] == 1500
    finally:
        cursor.execute('UPDATE weld_info_table SET weld_lenght=1000 WHERE id=1')
        writer.commit()
        cursor.close()
        writer.close()
    with weld_mysql.repository.client.snapshot() as session:
        with pytest.raises(mysql.connector.Error) as denied:
            session.fetch('DELETE FROM weld_info_table WHERE id=1')
        assert denied.value.errno in (1142, 1792)
    assert weld_mysql.report('jobs', period())['total'] == 7


def test_real_mysql_timeout_recovers_for_next_request(weld_mysql, caplog):
    from mysql.connector.errors import ReadTimeoutError

    client = MySqlClient(weld_mysql.repository.client.config.model_copy(update={'query_timeout': 1}), capacity=weld_mysql.repository.client.capacity)
    previous_pool = client._get_pool()
    with pytest.raises(MySqlUnavailable):
        with client.snapshot() as session:
            session.fetch('SELECT SLEEP(2) AS wait_result', limit=1)
    assert any(record.exc_info and isinstance(record.exc_info[1], ReadTimeoutError) for record in caplog.records)
    assert client._pool is None
    with client.snapshot() as session:
        assert session.fetch('SELECT 1 AS healthy', limit=1) == [{'healthy': 1}]
    assert client._pool is not previous_pool
    service = WeldingService(weld_mysql.settings, WeldingRepository(client))
    assert service.report('daily', period())['summary']['weld_length_m'] == 10


def test_real_mysql_api_exports_and_pdf(postgres_state, weld_mysql, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.auth import require_admin
    from app.modules.welding.routes import router
    from app.api.database import router as database_router
    from app.modules.reports.analysis.llm import LlmService
    from tests.analysis_fakes import model_analysis

    cfg = state_settings(replace(weld_mysql.settings, llm_enabled=True, llm_model='fixture-model', llm_api_key='fixture-key', llm_base_url='http://model.test/v1'), postgres_state)
    monkeypatch.setattr(LlmService, 'analyze_context', lambda _self, kind, context: model_analysis(kind, context))
    app = embedded_app(cfg)
    app.include_router(router)
    app.include_router(database_router)
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
    runtime = build_domain_runtime(cfg, role="web")
    app.state.runtime = runtime
    service = runtime.database_runtime.current_context.lines['welding'].service
    for kind in ('daily', 'parts', 'jobs'):
        service.refresh_summary(f'page:{kind}', period().model_dump(mode='json'))
    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'welding-mysql-test'
        return await call_next(request)
    client = TestClient(app, headers={"X-Production-Line": "welding"})
    tested = client.post('/api/v1/database/welding/test-connection', json={'host': '127.0.0.1', 'port': weld_mysql.repository.client.config.port, 'database': 'codex_welding_test', 'username': 'codex_weld_reader'})
    assert tested.status_code == 200, tested.text
    for path in ('statistics/daily', 'parts', 'jobs', 'equipment/summary'):
        response = client.get(f'/api/v1/welding/{path}?start=2026-10-01&end=2026-10-01')
        assert response.status_code == 200, response.text
        assert response.json()['data']['summary']['weld_length_m'] == 10
    for format in ('csv', 'html', 'pdf'):
        result = client.get(f'/api/v1/welding/export?report_type=daily&format={format}&start=2026-10-01&end=2026-10-01')
        assert result.status_code == 200, result.text[:500]
        assert 'attachment' in result.headers['content-disposition']
        if format == 'pdf':
            assert result.content.startswith(b'%PDF')
        else:
            assert '每日生产统计' in result.content.decode('utf-8-sig')
    for format in ('csv', 'html'):
        result = client.get(f'/api/v1/welding/export?report_type=production&format={format}&start=2026-10-01&end=2026-10-01&project_no=P1')
        assert result.status_code == 200, result.text[:500]
        assert f'filename="welding-production-2026-10-01-2026-10-01.{format}"' in result.headers['content-disposition']
        text = result.content.decode('utf-8-sig')
        assert '生产统计报表' in text and '项目1' in text and '焊接件数：2 件' in text


def test_source_audit_and_timing_script_against_local_fixture(postgres_state, weld_mysql):
    import json
    from pathlib import Path
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[3] / 'scripts' / 'check_welding.py'
    settings = state_settings(weld_mysql.settings, postgres_state)
    deployment = verified_deployment(settings)
    env = {
        'PYTHON_DOTENV_DISABLED': 'true',
        'POSTGRES_HOST': deployment.postgres_host, 'POSTGRES_PORT': str(deployment.postgres_port),
        'POSTGRES_DATABASE': deployment.postgres_database, 'POSTGRES_USER': deployment.postgres_user,
        'POSTGRES_PASSWORD': deployment.postgres_password,
        # Obsolete business inputs cannot supply the welding line or the MySQL credentials.
        'PRODUCTION_LINES_JSON': '[]', 'DATABASE_SOURCES_JSON': '[]',
    }
    result = subprocess.run(
        [sys.executable, str(script), '--line-id', settings.device_id,
         '--end', '2026-10-01', '--runs', '1'],
        env=env, capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, result.stderr
    output = result.stdout
    audit = json.loads(output)
    assert len(audit['timing']) == 12
    assert audit['duplicate_part_serial_groups'] == 1
    assert not audit['account_requires_grant_review']
    assert audit['tables']['weld_info_table']['total'] == 11
    assert 'weld-readonly-test-only' not in output and 'codex_weld_reader' not in output

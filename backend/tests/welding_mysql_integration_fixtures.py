from datetime import date
import pytest
from dataclasses import replace
from app.database.source_registry import DatabaseSourceRegistry, source_configs_json
from tests.database_test_config import database_test_port
from tests.welding_mysql_fixtures import create_welding_tables
from tests.line_fixtures import line_settings
from app.core.sql_capacity import SqlCapacity
from app.database.mysql import MySqlClient
from app.models.database_sources import DatabaseSourceConfig
from tests.line_fixtures import welding_settings
from app.modules.welding.repository import WeldingRepository, device_scope, job_source, job_aggregate, job_conditions, valid_serial, valid_time
from app.modules.welding.models import WeldingQuery
from app.modules.welding.service import WeldingService


@pytest.fixture(scope='module')
def weld_mysql():
    port = database_test_port('TEST_MYSQL_PORT')
    import mysql.connector
    # Fixed local credentials deliberately identify the disposable test instance.
    root = mysql.connector.connect(host='127.0.0.1', port=port, user='root', password='weld-local-test-only')
    cursor = root.cursor()
    cursor.execute('CREATE DATABASE codex_welding_test')
    cursor.execute("CREATE USER 'codex_weld_reader'@'%' IDENTIFIED BY 'weld-readonly-test-only'")
    cursor.execute('GRANT SELECT ON codex_welding_test.* TO codex_weld_reader@\'%\'')
    cursor.execute('USE codex_welding_test')
    create_welding_tables(cursor)
    values = [
        (1, 'p-A', 0, 0, 1, 1000, 3600, '2026-10-02 00:00:00'),
        (2, 'p-A', 0, 1, 1, 2000, 1800, '2026-10-01 23:59:59'),
        (3, 'p-B', 1, 0, 3, -50, 3600, '2026-10-01 12:00:00'),
        (4, 'Unknown', 1, 0, 99, 3000, 0, '2026-10-01 11:00:00'),
        (5, 'p-C', 1, 2, 1, 0, -1, '2026-10-01 25:00:00'),
        (6, 'p-A', 0, 0, 0, 4000, 3600, '2026-10-01 13:00:00'),
        (7, 'p-D', 1, 0, 3, None, 1800, '2026-10-01 14:00:00'),
        (8, 'p-dup', 1, 1, 2, 1000, 3600, '2026-10-01 15:00:00'),
        (9, 'bad-date', 1, 1, 1, 50000, 3600, '2026-10-32 12:00:00'),
        (10, 'bad-leap-date', 1, 1, 1, 50000, 3600, '2026-02-29 12:00:00'),
        (11, 'P-A', None, None, 1, 3000, 3600, '2026-09-30 12:00:00'),
    ]
    cursor.executemany('INSERT INTO weld_info_table (id,serial_number,device_no,robot_no,weld_type,weld_lenght,used_time,end_time,wrap_angle_lenght,state,update_date) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,500000,0,\'2026-10-02 01:00:00\')', values)
    cursor.executemany('INSERT INTO weld_part_info_table (id,serial_number,project_no,project_name,reality_lenght,state,update_date) VALUES (%s,%s,%s,%s,%s,%s,\'2026-10-02 01:00:00\')', [(1, 'p-A', 'P1', '项目1', 10000, 3), (2, 'p-B', 'P1', '项目1', 2000, 0), (3, 'p-dup', 'P2', '项目2', 1000, 0), (4, 'p-dup', 'P3', '项目3', 1000, 0)])
    cursor.execute('UPDATE weld_part_info_table SET device_no = id - 1 WHERE id IN (1, 2)')
    cursor.executemany('INSERT INTO welding_seam_info_table (id,serial_number,robot_no,reality_lenght,update_date) VALUES (%s,%s,%s,%s,\'2026-10-02 01:00:00\')', [(1, 'p-A', 2, 2000), (2, 'p-A', 2, 4000), (3, 'p-dup', 2, 1000)])
    root.commit()
    cfg = welding_settings()
    source = DatabaseSourceConfig(id='mysql-test', name='测试库', engine='mysql', host='127.0.0.1', port=port,
        database='codex_welding_test', username='codex_weld_reader', password='weld-readonly-test-only', pool_size=2)
    configs = DatabaseSourceRegistry.from_json(cfg.database_sources_json).configs()
    configs = [item if item.id != 'welding-production' else source.model_copy(update={'id': item.id}) for item in configs]
    cfg = line_settings(replace(cfg, database_sources_json=source_configs_json(configs)), 'welding')
    service = WeldingService(cfg, WeldingRepository(MySqlClient(source, capacity=SqlCapacity(cfg))))
    yield service
    service.repository.client.close()
    cursor.execute('DROP DATABASE codex_welding_test')
    cursor.execute("DROP USER 'codex_weld_reader'@'%'")
    cursor.close()
    root.close()


def period(**changes):
    return WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 1), **changes)


@pytest.fixture
def collaborative_weld_mysql(weld_mysql):
    import mysql.connector

    with mysql.connector.connect(host='127.0.0.1', port=database_test_port('TEST_MYSQL_PORT'), user='root',
                                 password='weld-local-test-only', database='codex_welding_test') as root, root.cursor() as cursor:
        cursor.executemany('''INSERT INTO weld_info_table
            (id, serial_number, device_no, robot_no, weld_task_serial_number, welding_seam_no, weld_type, weld_lenght, used_time, start_time, end_time, state, update_date)
            VALUES (%s, 'p-A', %s, %s, %s, %s, 1, %s, %s, %s, '2026-12-19 15:42:13', %s, '2026-12-19 15:45:00')''',
            [(21, 0, 0, 901, 1, 2000, 1800, '2026-12-19 15:12:13', 0),
             (22, 1, 1, 902, 2, 2000, 1800, '2026-12-19 15:12:14', 1),
             (23, 0, 0, 903, 2, 2000, 1800, '2026-12-19 15:12:13', 0),
             (24, 1, 0, 904, 3, 905, 162, '2026-12-19 15:39:31', 0),
             (25, 1, 2, 905, 4, 905, 162, '2026-12-19 15:39:30', 1)])
        root.commit()
        try:
            yield weld_mysql
        finally:
            cursor.execute('DELETE FROM weld_info_table WHERE id BETWEEN 21 AND 25')
            root.commit()


def reference_part_conditions(repository: WeldingRepository, query: WeldingQuery) -> tuple[str, tuple]:
    # The original EXISTS query filters the part's state separately from job involvement.
    where, values = job_conditions(query.model_copy(update={'state': None}), device_nos=repository.device_nos)
    related = f'p.serial_number = j.serial_number AND {valid_serial("p.serial_number")}'
    conditions = f"EXISTS (SELECT 1 FROM weld_info_table j WHERE {where} AND {related}){device_scope('p.device_no', repository.device_nos)}"
    own, own_values = repository.part_filters(query)
    if own:
        conditions += f' AND {own}'
    return conditions, (*values, *repository.device_nos, *own_values)


def reference_common_statistics(repository, session, query):
    """The five original SELECTs are the semantic reference for the combined query."""
    source, source_values = job_source(query)
    where, values = job_conditions(query)
    return (repository.summary(session, query),
        session.fetch(f'SELECT LEFT(j.end_time, 10) AS production_date, {job_aggregate()} FROM {source} '
                      'WHERE j.valid_end_time GROUP BY LEFT(j.end_time, 10) ORDER BY production_date', source_values, limit=367),
        session.fetch(f'SELECT j.group_device_no AS device_no, j.group_robot_no AS robot_no, {job_aggregate()} '
                      f'FROM {source} GROUP BY j.group_device_no, j.group_robot_no '
                      'ORDER BY j.group_device_no, j.group_robot_no LIMIT 10001', source_values, limit=10001),
        session.fetch(f'SELECT j.group_device_no AS device_no, {job_aggregate()} FROM {source} GROUP BY j.group_device_no ORDER BY j.group_device_no LIMIT 1001', source_values),
        session.fetch(f'SELECT COUNT(CASE WHEN p.owners IS NULL THEN 1 END) AS unlinked, '
            f'COUNT(CASE WHEN p.owners > 1 THEN 1 END) AS ambiguous '
            f'FROM (SELECT DISTINCT j.serial_number FROM weld_info_table j WHERE {where} '
            f'AND {valid_serial("j.serial_number")} AND {valid_time("j.end_time")}) involved '
            f'LEFT JOIN (SELECT serial_number, COUNT(*) AS owners FROM weld_part_info_table GROUP BY serial_number) p '
            f'ON p.serial_number = involved.serial_number', values)[0])

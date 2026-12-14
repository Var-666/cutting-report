"""Start the actual Web application against a fresh browser-test database."""
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from uuid import uuid4
from zoneinfo import ZoneInfo

import mysql.connector
import uvicorn

from app.modules.pdm.repository import MockPdmRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.database.source_registry import SOURCE_CONFIGS, source_configs_json
from app.models.magic_box import MagicBoxSettings
from app.database.users import UserRepository
from app.main import create_app
from app.models.database_sources import DatabaseSourceConfig
from app.modules.reports.repository import MetadataRepository
from app.runtime.application import build_runtime
from app.worker import WorkerProcess
from tests.database_test_config import database_test_port
from tests.postgres_fixtures import provisioned_postgres_state
from tests.verified_role_fixtures import verified_deployment
from tests.welding_mysql_fixtures import create_welding_tables

MACHINE = '192.0.2.10'
DOCUMENT = 'Z806C080A001.GEN'
FILE_BYTES = b'Browser test cutting program\n'


class MagicBoxFixture(BaseHTTPRequestHandler):
    """External HTTP boundary. Refuse unexpected operations or file contents."""
    tasks: set[str] = set()

    def send_json(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def reply(self, data, status=0):
        self.send_json({'status': status, 'data': data})

    def do_GET(self):
        if self.path == '/api/time':
            self.reply(datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S'))
        elif self.path == '/api/datacenter/list':
            self.reply([{'serverIP': MACHINE, 'serverName': 'E2E machine'}])
        else:
            self.send_error(404)

    def do_POST(self):
        content = self.rfile.read(int(self.headers['Content-Length']))
        if self.path == '/v1/chat/completions':
            brief = dict(headline='车间报表测试简报', summary='请结合本期任务明细核对生产记录。',
                         key_metric_ids=[], findings=[], actions=[])
            self.send_json({'choices': [{'message': {'content': json.dumps(brief)}}]})
        elif self.path == '/api/task/upload' and FILE_BYTES in content:
            mime = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
            message = BytesParser(policy=policy.default).parsebytes(mime + content)
            identifier = next(part.get_content().strip() for part in message.iter_parts()
                              if part.get_param('name', header='content-disposition') == 'taskIdentifier')
            self.tasks.add(identifier)
            self.reply(str(uuid4()))
        elif self.path == '/api/task/assign':
            assignment = json.loads(content)
            known_task = assignment.get('taskIdentifier') in self.tasks
            self.reply(None, status=0 if known_task and assignment.get('machineIp') == MACHINE else 1)
        else:
            self.send_error(404)


@contextmanager
def magic_box_fixture():
    with ThreadingHTTPServer(('127.0.0.1', 0), MagicBoxFixture) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join()


def seed_browser_state(database, cfg):
    cfg.ensure_runtime_dirs()
    now = datetime.now(ZoneInfo(cfg.timezone)).isoformat(timespec='seconds')
    UserRepository(database).create_user(username='browser-admin', password='browser-test-only',
                                        display_name='Browser test', role='admin', now=now)

    # Start the PDF flow from a saved HTML report. The download uses the actual PDF renderer.
    archive = cfg.reports_dir / 'browser-report.html'
    content = b'<html><body><h1>Browser PDF fixture</h1><p>14 production tasks</p></body></html>'
    archive.write_bytes(content)
    reports = MetadataRepository(database, device_id='Cutter01')
    reports.create_job(report_id='browser-report', report_date='2026-08-18', project_code=None, ship_no=None,
                       request_id='browser-fixture', created_at=now)
    reports.save_report(report_id='browser-report', filename=archive.name, relative_path=archive.name,
                        file_size=len(content), sha256=sha256(content).hexdigest(), task_count=14,
                        generated_at=now, system_version=cfg.app_version)
    reports.update_status('browser-report', 'completed', '报告已生成', finished_at=now)

    pdm = MockPdmRepository()
    project = {**pdm.projects[0], 'project_name': 'Browser fixture project'}
    directory = {**pdm.catalogs[2], 'title': 'Browser fixture directory', 'parent_id': None}
    document = {**pdm.files[0], 'document_no': DOCUMENT, 'document_cname': DOCUMENT,
                'file_path': DOCUMENT, 'catalog_id': directory['catalog_id'], 'catalog_parent_id': None}
    PostgresPdmCatalogRepository(cfg, database).publish('browser-catalog', 1, 'a' * 64, [project], [directory], [document])
    source = Path(cfg.file_source_local_root)
    source.mkdir()
    (source / DOCUMENT).write_bytes(FILE_BYTES)


@contextmanager
def welding_fixture():
    port = database_test_port('TEST_MYSQL_PORT')
    with mysql.connector.connect(host='127.0.0.1', port=port, user='root', password='weld-local-test-only') as root:
        with root.cursor() as cursor, ExitStack() as cleanup:
            cursor.execute('CREATE DATABASE xirobot')
            cleanup.callback(cursor.execute, 'DROP DATABASE xirobot')
            cursor.execute('''CREATE TABLE xirobot.common_para_table_production_data_magnet_server (
                id INT PRIMARY KEY, para_station TEXT, para_name TEXT, para_0 TEXT)''')
            cursor.execute('CREATE DATABASE browser_welding_test')
            try:
                cursor.execute("CREATE USER 'browser_weld_reader'@'%' IDENTIFIED BY 'browser-weld-test-only'")
                try:
                    cursor.execute("GRANT SELECT ON browser_welding_test.* TO 'browser_weld_reader'@'%'")
                    cursor.execute("GRANT SELECT ON xirobot.common_para_table_production_data_magnet_server TO 'browser_weld_reader'@'%'")
                    cursor.execute('USE browser_welding_test')
                    create_welding_tables(cursor)
                    cursor.execute("""
                        INSERT INTO weld_info_table (
                            id, serial_number, device_no, robot_no, weld_type, weld_lenght, used_time,
                            start_time, end_time, state, update_date
                        ) VALUES (1, 'BROWSER-WELD-001', 0, 0, 1, 2500, 1800,
                            '2026-08-18 10:00:00', '2026-08-18 10:30:00', 0, '2026-08-18 11:00:00')
                    """)
                    cursor.execute("""
                        INSERT INTO weld_part_info_table (id, serial_number, project_no, project_name, update_date)
                        VALUES (1, 'BROWSER-WELD-001', 'BROWSER-WELD', 'Browser welding project', '2026-08-18 11:00:00')
                    """)
                    root.commit()
                    yield DatabaseSourceConfig(
                        id='welding-production', name='Browser welding', engine='mysql', host='127.0.0.1', port=port,
                        database='browser_welding_test', username='browser_weld_reader', password='browser-weld-test-only',
                    )
                finally:
                    cursor.execute("DROP USER 'browser_weld_reader'@'%'")
            finally:
                cursor.execute('DROP DATABASE browser_welding_test')


def seed_report_state(worker):
    lines = worker.database_runtime.current_context.lines
    cutter = lines['Cutter01'].cutting()
    day = date(2026, 8, 18)
    now = datetime.now(ZoneInfo(cutter.settings.timezone))
    for line_id in ('Cutter01', 'Cutter02'):
        lines[line_id].cutting().report_provider.refresh_summary('leadership', {'report_month': now.date().replace(day=1)})
    for selected in (now.date(), day - timedelta(days=1), day.replace(year=day.year - 1)):
        cutter.report_provider.refresh_summary('workshop:source', {'start': selected, 'end': selected})
    for kind in ('workshop:source', 'leadership-range', 'energy:range'):
        cutter.report_provider.refresh_summary(kind, {'start': day, 'end': day})

    welding = lines['welding'].report_provider
    assert welding is not None
    for task, _ in welding.refresh_plan():
        if task['report_type'] in ('dashboard', 'page:daily', 'page:monthly'):
            welding.refresh_summary(task['report_type'], task['query'])
    welding.refresh_summary('page:workpieces', {'start': day, 'end': day, 'page_size': 10})

    started_at = (now - timedelta(minutes=2)).isoformat(timespec='seconds')
    resolved_at = (now - timedelta(minutes=1)).isoformat(timespec='seconds')
    alarm = {'machine_no': cutter.settings.report_machine_no, 'start_time': started_at, 'alarm_class': 'fixture'}
    cutter.alarm_repository.ingest([
        {**alarm, 'alarm_info_id': 1, 'alarm_code': 'E2E-OPEN', 'alarm_desc': 'Open fixture event'},
        {**alarm, 'alarm_info_id': 2, 'alarm_code': 'E2E-CLOSED', 'alarm_desc': 'Resolved fixture event',
         'remove_time': resolved_at},
    ], now=now, cursor=2, debounce_minutes=10)


def main():
    with (
        TemporaryDirectory(prefix='cutting-browser-') as workdir,
        magic_box_fixture() as gateway,
        welding_fixture() as welding_source,
    ):
        root = Path(workdir)
        subprocess.run(['pnpm', '--dir', 'frontend', 'exec', 'vite', 'build', '--outDir',
                        str(root / 'frontend' / 'dist')], check=True)
        options = dict(file_source_mode='local', file_source_local_root=str(root / 'file-fixtures'),
                       auth_cookie_secure=False, sso_enabled=False)
        with provisioned_postgres_state(root, welding=True, **options) as (database, cfg, _):
            configs = SOURCE_CONFIGS.validate_json(cfg.database_sources_json)
            configs = [welding_source if item.id == welding_source.id else item for item in configs]
            box = MagicBoxSettings.model_validate(dict(gateway=gateway, token='test-token', secret='test-secret',
                                                       machine_ips=[MACHINE]))
            cfg = replace(cfg, magic_box=box, magic_box_enabled=True, database_sources_json=source_configs_json(configs))
            if sys.argv[2:] == ['cutting']:
                cfg = replace(cfg, llm_enabled=True, llm_base_url=f'{gateway}/v1',
                              llm_model='browser-fixture', llm_api_key=uuid4().hex)
            deployment = verified_deployment(cfg)
            seed_browser_state(database, cfg)

            runtime = build_runtime(deployment, role='worker')
            worker = WorkerProcess(runtime)
            try:
                worker.start()
                with worker.scope(), worker.runtime.configuration_runtime.operation():
                    seed_report_state(worker.runtime)
            finally:
                try:
                    worker.stop()
                finally:
                    runtime.close()
            uvicorn.run(create_app(deployment), host='127.0.0.1', port=int(sys.argv[1]))


if __name__ == '__main__':
    main()

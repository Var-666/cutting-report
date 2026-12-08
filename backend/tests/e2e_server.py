"""Start the actual Web application against a fresh browser-test database."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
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
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import uvicorn

from app.database.pdm import MockPdmRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.database.source_registry import SOURCE_CONFIGS, source_configs_json
from app.database.sqlserver import SqlServerClient
from app.database.users import UserRepository
from app.main import create_app
from app.models.database_sources import DatabaseSourceConfig
from app.modules.reports.repository import MetadataRepository
from app.runtime.application import build_runtime
from tests.postgres_fixtures import provisioned_postgres_state

MACHINE = '192.0.2.10'
DOCUMENT = 'Z806C080A001.GEN'
FILE_BYTES = b'Browser test cutting program\n'


class MagicBoxFixture(BaseHTTPRequestHandler):
    """External HTTP boundary. Refuse unexpected operations or file contents."""
    tasks: set[str] = set()

    def reply(self, data, status=0):
        body = json.dumps({'status': status, 'data': data}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/api/time':
            self.reply(datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S'))
        elif self.path == '/api/datacenter/list':
            self.reply([{'serverIP': MACHINE, 'serverName': 'E2E machine'}])
        else:
            self.send_error(404)

    def do_POST(self):
        content = self.rfile.read(int(self.headers['Content-Length']))
        if self.path == '/api/task/upload' and FILE_BYTES in content:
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


def main():
    with TemporaryDirectory(prefix='cutting-browser-') as workdir, magic_box_fixture() as gateway:
        root = Path(workdir)
        subprocess.run(['pnpm', '--dir', 'frontend', 'exec', 'vite', 'build', '--outDir',
                        str(root / 'frontend' / 'dist')], check=True)
        source = DatabaseSourceConfig(id='dispatch-e2e', name='Browser SYS_CONFIG', engine='sqlserver',
                                      host='dispatch.test.invalid', port=1433, database='fixture',
                                      username='fixture', password='fixture')
        options = dict(file_source_mode='local', file_source_local_root=str(root / 'file-fixtures'),
                       auth_cookie_secure=False, sso_enabled=False)
        with provisioned_postgres_state(root, **options) as (database, cfg, _):
            configs = SOURCE_CONFIGS.validate_json(cfg.database_sources_json)
            cfg = replace(cfg, magic_box_enabled=True, dispatch_source_key=source.id,
                          database_sources_json=source_configs_json([*configs, source]))
            seed_browser_state(database, cfg)

            def sqlserver_fetch(client, sql, parameters):
                if client.source != source.id or 'dbo.SYS_CONFIG' not in sql:
                    raise AssertionError('Unexpected external SQL Server query in browser fixture')
                values = {'CUTTER_GATEWAY': gateway, 'CUTTER_TOKEN': 'test-token',
                          'CUTTER_SECRET': 'test-secret', 'CUTTER01_IP': MACHINE}
                return [{'CONFIG_NAME': key, 'CONFIG_VALUE': values[key]} for key in parameters if key in values]

            with patch.object(SqlServerClient, 'fetch_all', sqlserver_fetch):
                worker = build_runtime(cfg, role='worker')
                try:
                    provider = worker.database_runtime.current_context.lines['Cutter01'].report_provider
                    day = date(2026, 8, 18)
                    provider.refresh_summary('workshop:source', {'start': day, 'end': day})
                finally:
                    worker.database_runtime.close()
                    worker.database.close()
                uvicorn.run(create_app(cfg), host='127.0.0.1', port=int(sys.argv[1]))


if __name__ == '__main__':
    main()

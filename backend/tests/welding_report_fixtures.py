import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from httpx import Client as HttpClient

from app.api.auth import require_admin
from app.api.production_lines import router as lines_router
from app.core.sql_capacity import SqlCapacity
from app.database.mysql import MySqlClient
from app.database.source_registry import DatabaseSourceRegistry
from app.device_config import load_line_catalog
from app.modules.reports.snapshot_repository import (
    ReportSnapshot,
    fingerprint,
)
from app.modules.welding.models import WeldingQuery
from app.modules.welding.repository import (
    WeldingRepository,
)
from app.modules.welding.routes import router
from app.modules.welding.service import WeldingService
from tests.line_fixtures import runtime_line, welding_settings
from tests.web_fixtures import (
    database_services,
    embedded_app,
    replace_database_services,
)


def mysql_client(cfg=None):
    cfg = cfg or welding_settings()
    source = DatabaseSourceRegistry.from_json(cfg.database_sources_json).get('welding-production')
    return MySqlClient(source.model_copy(update={'enabled': cfg.weld_enabled}), label='焊接', capacity=SqlCapacity(cfg))


def query(**kwargs):
    return WeldingQuery(start=date(2026, 10, 1), end=date(2026, 10, 31), **kwargs)


class WeldingMySqlFixture:
    """A driver connection with one deterministic job and an optional I/O gate."""

    def __init__(self, settings):
        self.client = mysql_client(settings)
        self.client._pool = SimpleNamespace(get_connection=self.connect)
        self.before_read = lambda sql: None
        self.statistic_reads = 0

    def connect(self):
        source = self

        class Cursor:
            def execute(self, sql, params):
                source.before_read(sql)
                self.rows = source.rows(sql)

            def fetchmany(self, size):
                return self.rows[:size]

            def close(self):
                pass

        return SimpleNamespace(
            cursor=lambda **kwargs: Cursor(), start_transaction=lambda **kwargs: None,
            rollback=lambda: None, close=lambda: None,
        )

    def rows(self, sql):
        if 'FROM xirobot.common_para_table_production_data_magnet_server' in sql:
            return [
                {'para_station': '设备0-2026.8.18-运行时间', 'para_name': 'dTime', 'para_0': '7200'},
                {'para_station': '设备0-2026.8.18-更新时间', 'para_name': 'strUpdateTime', 'para_0': '2026-08-18 12:00:00'},
            ]
        if 'AS invalid_durations' in sql:
            return [{'device_no': 0, 'seconds': 1800, 'invalid_durations': 0}]
        metrics = {
            'job_count': 1, 'source_rows': 1, 'weld_length_m': 2, 'working_hours': 1,
            'involved_part_count': 1, **dict.fromkeys(
                ('invalid_time_rows', 'invalid_serial_rows', 'invalid_length_rows',
                 'invalid_duration_rows', 'unverified_state_rows'), 0),
        }
        if "'summary' AS bucket" in sql:
            self.statistic_reads += 1
            return [
                {'bucket': 'summary', **metrics},
                {'bucket': 'daily', 'production_date': '2026-10-01', **metrics},
                {'bucket': 'equipment', 'device_no': 0, 'robot_no': 0, **metrics},
                {'bucket': 'association', 'unlinked': 0, 'ambiguous': 0},
            ]
        if sql.startswith('SELECT MAX(update_date)'):
            return [{'updated_at': '2026-10-01 10:00:00'}]
        if 'FROM selected_jobs j' in sql:
            return [{'id': 1, 'serial_number': '<script>alert(1)</script>', 'weld_lenght': 2000, 'stations': '[[0,0]]'}]
        if 'FROM weld_part_info_table p WHERE id = %s' in sql:
            return [{'id': 1, 'serial_number': 'part-fixture'}]
        if sql.startswith('SELECT COUNT(*) AS total'):
            return [{'total': 0 if 'FROM welding_seam_info_table' in sql else 1}]
        return []


def save_welding_page(service, selected, payload, *, kind='jobs'):
    now = datetime.now(UTC)
    storage = service.snapshot_service.repository
    key = service._snapshot_key(selected, f'page:{kind}')
    storage.save(ReportSnapshot(key, payload, fingerprint(payload), now, now, now + timedelta(hours=1)))
    service.snapshot_service.revision.publish()


def report_data():
    return {'summary': {'weld_length_m': 2, 'involved_part_count': 1, 'working_hours': 1},
            'items': [{'id': 1, 'serial_number': '<script>alert(1)</script>', 'weld_length_m': 2}], 'total': 1,
            'daily': [{'production_date': '2026-10-01', 'weld_length_m': 2}],
            'query': query().model_dump(mode='json'), 'meta': {'calculated_at': '2026-10-01T12:00:00+08:00',
            'timezone': 'Asia/Shanghai', 'data_updated_at': {}, 'notices': [], 'quality': {}, 'unlinked_part_count': 0}}


def stub_welding_model(monkeypatch, respond):
    def response(request):
        assert request.url.path == '/v1/chat/completions'
        messages = json.loads(request.content)['messages']
        context = json.loads(messages[1]['content'])
        assert context['report_type'] == 'welding'
        result = respond(context)
        evidence = next((fact['id'] for fact in context['facts'] if 'id' in fact), None)
        if evidence:
            result['features'] += f' [{evidence}]'
        content = json.dumps(result, ensure_ascii=False)
        return httpx.Response(200, json={'choices': [{'message': {'content': content}}]})

    transport = httpx.MockTransport(response)
    monkeypatch.setattr('app.modules.reports.analysis.llm.httpx.Client',
                        lambda **kwargs: HttpClient(transport=transport, **kwargs))


@pytest.fixture
def api(state_database, tmp_path):
    app = embedded_app()
    app.state.runtime.database = state_database
    app.include_router(router)
    app.include_router(lines_router)
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
    from app.modules.reports.repository import MetadataRepository
    settings = welding_settings(project_root=tmp_path, llm_enabled=False, sql_line_max_concurrent=4)
    source = WeldingMySqlFixture(settings)
    app.state.welding_mysql = source
    instance = WeldingService(settings, WeldingRepository(source.client),
        analyses=MetadataRepository(state_database, device_id='welding', analysis_scope='welding:test'))
    replace_database_services(app, lines={'welding': runtime_line(instance, 'welding')})
    replace_database_services(app, catalog=load_line_catalog(instance.settings.production_lines_json))
    return TestClient(app, headers={'X-Production-Line': 'welding'})


def use_snapshot_storage(api):
    from app.database.coordination import CoordinationRepository
    from app.modules.reports.snapshot_repository import ReportSnapshotRepository

    database = api.app.state.runtime.database
    queue = CoordinationRepository(database)
    settings = database_services(api.app).lines['welding'].settings
    original = database_services(api.app).lines['welding'].service
    service = WeldingService(settings, original.repository, snapshots=ReportSnapshotRepository(database),
                             coordination=queue, analyses=original.analysis_metadata)
    database_services(api.app).lines['welding'] = runtime_line(service, 'welding')
    return queue

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.auth import require_admin
from app.database.mysql import MySqlUnavailable
from app.modules.welding.repository import WeldingRepository
from tests.postgres_fixtures import state_settings
from tests.web_fixtures import database_services, replace_database_services
from tests.welding_report_fixtures import api as api
from tests.welding_report_fixtures import (
    use_snapshot_storage,
)


def test_api_validation_disabled_missing_and_capabilities(api, postgres_state):
    from tests.verified_role_fixtures import build_domain_runtime
    cfg = database_services(api.app).lines['welding'].settings
    management = build_domain_runtime(state_settings(cfg, postgres_state), role='web')
    api.app.state.runtime.configuration_writer = management.configuration_writer
    for suffix in ['', '&page_size=101', '&page=1&page=2', '&sort_by=DROP', '&bad=1']:
        url = '/api/v1/welding/jobs' + ('?start=2026-10-01&end=2026-10-02' + suffix if suffix else '')
        assert api.get(url).status_code == 422
    items = api.get('/api/v1/production-lines').json()['data']['items']
    weld = next(item for item in items if item['id'] == 'welding')
    assert weld['type'] == 'welding' and weld['enabled'] is True
    assert 'alarms' not in weld['capabilities'] and 'dispatch' not in weld['capabilities']
    catalog = database_services(api.app).catalog
    disabled_catalog = catalog.model_copy(update={'lines': tuple(
        line.model_copy(update={'enabled': False}) if line.id == 'welding' else line for line in catalog.lines)})
    management.configuration_writer.save_lines(disabled_catalog, expected_revision=1, updated_by='fixture')
    replace_database_services(api.app, catalog=disabled_catalog)
    assert api.get('/api/v1/welding/health').status_code == 503
    disabled = next(item for item in api.get('/api/v1/production-lines').json()['data']['items'] if item['id'] == 'welding')
    assert disabled['enabled'] is False
    assert api.post('/api/v1/welding/dispatch').status_code == 404
    management.close()


def test_worker_cannot_read_welding_or_line_catalog(api):
    api.app.dependency_overrides.pop(require_admin)
    from app.api.auth import require_user
    api.app.dependency_overrides[require_user] = lambda: {'role': 'worker'}
    assert api.get('/api/v1/welding/health').status_code == 403
    assert api.get('/api/v1/production-lines').status_code == 403


def test_http_context_blocks_cutting_operations_and_validation_never_echoes_password(postgres_state, tmp_path, monkeypatch):
    from tests.web_fixtures import app
    from tests.verified_role_fixtures import build_domain_runtime
    from tests.line_fixtures import configuration
    monkeypatch.setattr(app.state, 'runtime', build_domain_runtime(state_settings(configuration(tmp_path, welding=True),postgres_state), role='web'), raising=False)
    previous = app.dependency_overrides.get(require_admin)
    app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
    try:
        client = TestClient(app)
        denied = client.post('/api/v1/cutting/dispatch', headers={'X-Production-Line': 'welding'})
        assert denied.status_code == 403
        secret = 'private-validation-secret' * 20
        result = client.put('/api/v1/database/welding/configuration', json={'password': secret})
        assert result.status_code == 422 and secret not in result.text
    finally:
        if previous is None:
            app.dependency_overrides.pop(require_admin)
        else:
            app.dependency_overrides[require_admin] = previous


def test_http_source_error_keeps_safe_category_without_retry_header(api):
    @contextmanager
    def failed_source():
        raise MySqlUnavailable('焊接SQL执行失败', category='sql_error')
        yield

    instance = database_services(api.app).lines['welding'].service
    instance.repository = WeldingRepository(SimpleNamespace(snapshot=failed_source))
    result = api.get('/api/v1/welding/jobs?start=2026-10-01&end=2026-10-02')
    assert result.status_code == 503
    assert result.headers['X-Welding-Error'] == 'sql_error'
    assert 'Retry-After' not in result.headers


def test_snapshot_preparation_has_a_distinct_reason_from_queue_or_database_failures(api):
    use_snapshot_storage(api)
    result = api.get('/api/v1/welding/jobs?start=2026-10-01&end=2026-10-02')
    assert result.status_code == 503
    assert result.headers['X-Welding-Error'] == 'snapshot_refresh_busy'
    assert result.headers['Retry-After'] == '5'


def test_snapshot_queue_rejection_is_not_reported_as_preparation(api):
    queue = use_snapshot_storage(api)
    for index in range(64):
        assert queue.request_snapshot_refresh('welding', {
            'report_type': 'page:daily', 'query': {'page': index}, 'source_fingerprint': 'fixture',
        })
    result = api.get('/api/v1/welding/jobs?start=2026-10-01&end=2026-10-02')
    assert result.status_code == 503
    assert result.headers['X-Welding-Error'] == 'snapshot_queue_full'
    assert 'Retry-After' not in result.headers


@pytest.mark.parametrize('format,media', [('csv', 'text/csv'), ('html', 'text/html')])
def test_http_csv_and_html_export_preserve_data_without_pdf(api, format, media, monkeypatch):
    from tests.welding_report_fixtures import stub_welding_model

    instance = database_services(api.app).lines['welding'].service
    instance.settings = replace(instance.settings, llm_enabled=True, llm_base_url='http://model.test/v1')
    stub_welding_model(monkeypatch, lambda _: dict(
        overview='焊接作业汇总', features='工位分布已统计', alerts='状态待核对', suggestions='复核作业记录',
    ))
    api.app.state.runtime.pdf_service = SimpleNamespace(render=lambda _: pytest.fail('CSV/HTML must not render PDF'))
    result = api.get(f'/api/v1/welding/export?report_type=jobs&format={format}&start=2026-10-01&end=2026-10-31')
    assert result.status_code == 200 and media in result.headers['content-type']
    assert f'.{format}' in result.headers['content-disposition']
    assert '工件流水号' in result.content.decode('utf-8-sig')


def test_refresh_control_is_validated_and_excluded_from_business_filters(api):
    source = api.app.state.welding_mysql
    url = '/api/v1/welding/jobs?start=2026-10-01&end=2026-10-02'
    initial = api.get(url)
    assert initial.status_code == 200 and source.statistic_reads == 1
    refreshed = api.get(url + '&refresh=true')
    assert refreshed.status_code == 200 and source.statistic_reads == 2
    cached = api.get(url + '&refresh=false')
    assert cached.status_code == 200 and source.statistic_reads == 2
    assert refreshed.json()['data']['query'] == cached.json()['data']['query'] == initial.json()['data']['query']
    assert api.get(url + '&refresh=unexpected').status_code == 422
    assert api.get(url + '&refresh=true&refresh=true').status_code == 422

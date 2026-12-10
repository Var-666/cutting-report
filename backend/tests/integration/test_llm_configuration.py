from tests.admin_configuration_fixtures import mount_lease, observe, role_runtime
from tests.web_fixtures import embedded_app
from datetime import date
from itertools import count
from threading import Event

import httpx
import pytest
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from app.api.auth import require_user
from app.api.configuration import llm_configuration_service, router
from app.main import safe_connection_validation
from app.models.configuration_contracts import LlmCatalogRequest, LlmConfigurationRequest
from app.runtime.background import BackgroundWorker
from app.services import llm_configuration
from app.services.llm_configuration import LlmConfigurationService, ModelCatalogError
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.verified_role_fixtures import verified_deployment


@pytest.fixture
def service(tmp_path, postgres_state):
    settings = state_settings(configuration(tmp_path, llm_enabled=True, llm_base_url="https://provider.invalid/v1",
                                            llm_api_key="initial-secret", llm_model="old-model"), postgres_state)
    runtime = role_runtime(settings)
    try:
        yield LlmConfigurationService(runtime.database_runtime.current_context.settings, runtime.configuration_writer)
    finally:
        runtime.close()


def test_save_model_preserves_latest_secret_and_other_settings_until_restart(service):
    repo = service.writer.repository
    repo.update({'llm_api_key':'latest-${SECRET}', 'smtp_host':'mail.invalid'}, updated_by='first-admin')
    result = service.save(LlmConfigurationRequest(enabled=True, base_url=service.settings.llm_base_url, model='new-model',
                                                  api_key=''), updated_by='second-admin')
    saved, _ = repo.read_verified_settings()
    assert result['model'] == 'new-model' and result['active_model'] == 'old-model'
    assert result['restart_required'] and result['api_key_configured'] and 'latest-' not in str(result)
    assert saved.llm_api_key == 'latest-${SECRET}' and saved.smtp_host == 'mail.invalid'
    assert not service.settings.runtime_settings_env_path.exists()
    assert not LlmConfigurationService(saved, service.writer).configuration()['restart_required']


def test_failed_save_keeps_the_previous_file(service, monkeypatch):
    repo = service.writer.repository
    before = repo.read()
    with pytest.raises(ValueError):
        service.save(LlmConfigurationRequest(enabled=True, base_url='', model=''), updated_by='admin')
    assert repo.read() == before
    assert not service.settings.runtime_settings_env_path.exists()


def test_selecting_model_keeps_environment_credentials_out_of_saved_overrides(service):
    before = service.writer.repository.read().configuration.to_storage()
    result = service.save(LlmConfigurationRequest(enabled=True, base_url=service.settings.llm_base_url,
                                                  model='chosen-model'), updated_by='admin')
    after = service.writer.repository.read().configuration.to_storage()
    assert {key for key in after if after[key] != before[key]} == {'llm_model'}
    assert result['api_key_configured'] and not result['restart_required']
    assert service.configuration()['base_url'] == service.settings.llm_base_url


def test_catalog_uses_saved_credentials_with_get_and_does_not_save_drafts(service, monkeypatch):
    requested = []
    def respond(request):
        requested.append(request)
        assert request.method == "GET" and request.url.path == "/v1/models"
        assert request.headers["Authorization"] == "Bearer initial-secret"
        return httpx.Response(200, json={"data": [{"id": "model-b"}, {"id": "model-a"}, {"id": "model-b"}]})
    original = httpx.Client
    monkeypatch.setattr(llm_configuration.httpx, "Client", lambda **kwargs: original(**kwargs, transport=httpx.MockTransport(respond)))
    assert service.models(LlmCatalogRequest(base_url=service.settings.llm_base_url)) == {"models": ["model-a", "model-b"]}
    assert len(requested) == 1 and not service.settings.runtime_settings_env_path.exists()
    with pytest.raises(ValueError, match="对应接口密钥"):
        service.models(LlmCatalogRequest(base_url="https://another.invalid/v1"))
    assert len(requested) == 1


@pytest.mark.parametrize(("status", "message"), [(401, "认证失败"), (429, "限流"), (404, "手工输入"), (500, "稍后重试")])
def test_catalog_failures_never_include_upstream_body_or_address(service, monkeypatch, status, message):
    original = httpx.Client
    monkeypatch.setattr(llm_configuration.httpx, "Client", lambda **kwargs: original(
        **kwargs, transport=httpx.MockTransport(lambda _: httpx.Response(status, text="sensitive-provider-body")),
    ))
    with pytest.raises(ModelCatalogError) as caught:
        service.models(LlmCatalogRequest(base_url=service.settings.llm_base_url))
    assert message in str(caught.value)
    assert "provider.invalid" not in str(caught.value) and "sensitive" not in str(caught.value)


def test_model_configuration_http_requires_admin_and_redacts_validation(service):
    app = embedded_app()
    app.include_router(router)
    app.add_exception_handler(RequestValidationError, safe_connection_validation)
    app.dependency_overrides[llm_configuration_service] = lambda: service
    role = {"role": "admin", "user_id": "admin-test"}
    app.dependency_overrides[require_user] = lambda: role
    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "test-model-config"
        return await call_next(request)
    with TestClient(app) as client:
        result = client.get("/api/v1/configuration/llm")
        assert result.status_code == 200
        assert "initial-secret" not in result.text and "api_key" not in result.json()["data"]
        invalid = client.put("/api/v1/configuration/llm", json={
            "enabled": True, "base_url": "https://provider.invalid/v1", "model": "",
            "api_key": "never-return-this-secret",
        })
        assert invalid.status_code == 422 and "never-return" not in invalid.text
        invalid_url = client.post("/api/v1/configuration/llm/models", json={
            "base_url": "https://user:private-password@provider.invalid/v1", "api_key": "never-return-this-secret",
        })
        assert invalid_url.status_code == 422 and "never-return" not in invalid_url.text and "private-password" not in invalid_url.text
        saved = client.put("/api/v1/configuration/llm", json={
            "enabled": True, "base_url": "https://provider.invalid/v1", "model": "selected",
        })
        assert saved.status_code == 200 and not saved.json()["data"]["restart_required"]
        role["role"] = "worker"
        for method, path in [("GET", "/llm"), ("PUT", "/llm"), ("POST", "/llm/models")]:
            assert client.request(method, "/api/v1/configuration" + path, json={}).status_code == 403
    assert service.writer.repository.read().configuration.llm_model == "selected"


def test_model_change_updates_web_and_worker_and_keeps_old_operations_and_caches(postgres_state, service, monkeypatch):
    from app.modules.reports.analysis.service import PROMPT_VERSION

    settings = state_settings(service.settings, postgres_state)
    worker = BackgroundWorker(verified_deployment(settings), Event()).runtime
    monkeypatch.setattr(worker.configuration_runtime, '_clock', count(0, 10).__next__)
    runtimes = (role_runtime(settings), worker)
    try:
        previous = [observe(runtime) for runtime in runtimes]
        retained_leases = [runtime.configuration_runtime.reserve() for runtime in runtimes]
        old = previous[0].lines["Cutter01"].cutting()
        old.metadata.save_analysis(
            cache_key="old-model-cache", report_type="workshop", report_date="2026-11-11",
            input_hash="old-input", data_version="unchanged-data", status="success", mode="model",
            model_name="old-model", prompt_version=PROMPT_VERSION, generated_at="2026-11-11T10:00:00+08:00",
            result=dict(status="success", overview="旧模型结果", features="特征", alerts="关注", suggestions="建议"),
            publish_latest=True,
        )
        old_welding = previous[0].lines["welding"].service
        old_welding.remember_analysis("unchanged-data", "old-welding-analysis")
        from app.modules.welding.models import WeldingQuery
        selected = WeldingQuery(start=date(2026, 11, 11), end=date(2026, 11, 11))
        old_welding.analysis_metadata.save_analysis(
            cache_key=old_welding._analysis_key('a' * 64, 'daily', selected), report_type='welding_daily',
            report_date='2026-11-11 至 2026-11-11', input_hash='old-welding-input', data_version='a' * 64,
            status='success', mode='model', model_name='old-model', prompt_version=PROMPT_VERSION,
            generated_at='2026-11-11T10:00:00+08:00', reuse_key=old_welding._analysis_scope('daily', selected),
            result=dict(status='success', mode='model', overview='旧焊接模型结果',
                        data_version='a' * 64, generated_at='2026-11-11T10:00:00+08:00'),
        )
        app = embedded_app()
        app.state.runtime = runtimes[0]
        mount_lease(app, runtimes[0])
        app.include_router(router)
        app.dependency_overrides[require_user] = lambda: {"role": "admin", "user_id": "admin-test"}
        @app.middleware("http")
        async def request_id(request, call_next):
            request.state.request_id = "hot-model-config"
            return await call_next(request)
        with TestClient(app) as client:
            response = client.put("/api/v1/configuration/llm", json={
                "enabled": True, "base_url": settings.llm_base_url, "model": "new-model",
            })
            assert response.status_code == 200
            result = response.json()["data"]
            assert client.get("/api/v1/configuration/llm").json()["data"]["active_model"] == "new-model"
        assert not result["restart_required"] and result["active_model"] == "old-model"
        assert runtimes[1].database_runtime.current_context is previous[1]
        observed = runtimes[1].configuration_diagnostics.observed()
        assert runtimes[1].database_runtime.current_context is previous[1], "diagnostics must not publish configuration"
        pending = runtimes[0].configuration_diagnostics.report({
            "state": "running", "owner": "test-consumer", "configuration": observed,
        })
        row = next(row for row in pending["items"] if row["key"] == "LLM_MODEL")
        assert row["processes"]["worker"]["status"] == "pending" and not row["restart_required"]
        for runtime, retained in zip(runtimes, previous):
            updated = observe(runtime)
            assert updated.settings.llm_model == "new-model"
            assert retained.settings.llm_model == "old-model"
            assert updated.database_sources.capacity is retained.database_sources.capacity
            for key in ("Cutter01", "Cutter02"):
                cutting = updated.lines[key].cutting()
                assert cutting.pipeline.analysis_service.llm.settings.llm_model == "new-model"
                assert cutting.alarm_monitor_service.analyzer.settings.llm_model == "new-model"
                assert retained.lines[key].cutting().pipeline.settings.llm_model == "old-model"
        fresh = observe(runtimes[0])
        cached = fresh.lines["Cutter01"].cutting().report_analysis_service.latest_default_analysis(
            "workshop", date(2026, 11, 11),
        )
        assert cached.overview == '旧模型结果' and cached.cache_note
        assert old.report_analysis_service.latest_default_analysis("workshop", date(2026, 11, 11)).overview == "旧模型结果"
        assert fresh.lines["welding"].service.cached_analysis("unchanged-data") is None
        assert old_welding.cached_analysis("unchanged-data") == "old-welding-analysis"
        new_welding = fresh.lines['welding'].service
        assert new_welding.cached_analysis('a' * 64, kind='daily', query=selected) is None
        reused = new_welding.cached_analysis('a' * 64, kind='daily', query=selected, historical=True)
        assert reused['overview'] == '旧焊接模型结果' and reused['cache_note']
        assert reused['generated_at'] == '2026-11-11T10:00:00+08:00'
        effective = runtimes[0].configuration_diagnostics.report({
            "state": "running", "owner": "test-consumer",
            "configuration": runtimes[1].configuration_diagnostics.observed(),
        })
        assert next(row for row in effective["items"] if row["key"] == "LLM_MODEL")["processes"]["worker"]["matches_saved"]
        current = LlmConfigurationService(fresh.settings, runtimes[0].configuration_writer)
        pending_provider = current.save(LlmConfigurationRequest(
            enabled=True, base_url="https://another.invalid/v1", model="provider-new-model",
        ), updated_by="admin")
        assert pending_provider["restart_required"]
        assert pending_provider["active_model"] == "new-model"
        assert runtimes[0].database_runtime.current_context is fresh
    finally:
        for lease in retained_leases:
            lease.release()
        for runtime in reversed(runtimes):
            runtime.close()


@pytest.mark.parametrize("changes", [
    {"LLM_BASE_URL": "https://another.invalid/v1"},
    {"LLM_API_KEY": "new-provider-secret"}, {"LLM_ENABLED": "false"},
])
def test_pending_provider_configuration_keeps_its_model_until_restart(service, changes):
    model = service.writer.repository.read().configuration
    updates = {'llm_model':'provider-new-model',
               **{key.lower(): (False if key == 'LLM_ENABLED' else val) for key,val in changes.items()}}
    service.writer.repository.update(updates, updated_by='admin')
    read = service.configuration()
    assert read['restart_required'] and read['active_model'] == model.llm_model
    assert read['model'] == 'provider-new-model' and read['active_base_url'] == service.settings.llm_base_url


def test_failed_model_write_does_not_publish_the_prepared_services(postgres_state, service, monkeypatch):
    runtime = role_runtime(state_settings(service.settings, postgres_state))
    try:
        previous = observe(runtime)
        current = LlmConfigurationService(previous.settings, runtime.configuration_writer)
        repo = runtime.configuration_writer.repository
        revision = repo.read().revision
        with pytest.raises(ValueError):
            current.save(LlmConfigurationRequest(enabled=True, base_url=previous.settings.llm_base_url, model=""), updated_by='admin')
        assert repo.read().revision == revision and observe(runtime) is previous
        assert not previous.settings.runtime_settings_env_path.exists()
    finally:
        runtime.close()

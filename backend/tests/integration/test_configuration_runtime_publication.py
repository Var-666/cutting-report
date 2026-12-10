"""Behavior of independently assembled P4-B observers at operation boundaries; real isolated PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event

from app.core.sql_capacity import SqlCapacity
from app.database.business_configuration import BusinessConfigurationRepository
from app.database.source_registry import DatabaseSourceRegistry
from app.models.configuration_contracts import LlmConfigurationRequest, ReportCacheConfiguration
from app.models.database_sources import DatabaseSourceRequest
from app.modules.automation.configuration import AutomationConfigurationRequest
from app.modules.reports.snapshot_repository import ReportKey, ReportSnapshot, fingerprint
from app.runtime.configuration import read_verified_snapshot
from app.runtime.configuration_runtime import ConfigurationRuntime
from app.runtime.database import configured_line_catalog, source_bindings
from app.services.business_configuration_writer import BusinessConfigurationWriter
from tests.configuration_publication_fixtures import forbid_legacy_configuration_io
from tests.configuration_publication_fixtures import publication_state as publication_state
from tests.database_source_fixtures import pools as pools
from tests.runtime_factories import make_database_services


def setting_cache(seconds):
    return ReportCacheConfiguration(current_seconds=63, history_seconds=120, query_seconds=seconds, refresh_seconds=37)


def writer(state):
    return BusinessConfigurationWriter(BusinessConfigurationRepository(state.database, deployment=state.deployment))


def test_observers_refresh_only_at_deadline_and_preserve_provider_model_pair(publication_state, monkeypatch):
    state = publication_state
    now = [0.]
    with forbid_legacy_configuration_io(state.deployment.project_root, monkeypatch), ExitStack() as cleanup:
        def assemble(snapshot):
            runtime = ConfigurationRuntime.from_snapshot(state.database, state.deployment, snapshot, clock=lambda: now[0])
            cleanup.callback(runtime.close)
            return runtime
        first, second = assemble(state.initial), assemble(state.initial)
        assert first.poll() == second.poll() == 1
        with first.acquire() as held:
            hot = LlmConfigurationRequest(model='hot-model', base_url=state.initial.settings.llm_base_url, enabled=True)
            management = writer(state)
            management.save_llm(hot, updated_by='first-editor')
            management.save_report_cache(setting_cache(17), updated_by='second-editor')
            management.save_automation(AutomationConfigurationRequest(automation_scan_seconds=72),
                                       updated_by='automation-editor')
            now[0] = 4.99
            assert first.poll() == second.poll() == 1
            now[0] = 5.
            assert first.poll() == 4
            with first.acquire() as current, second.acquire() as not_polled:
                assert current.services.settings.llm_model == 'hot-model' and current.services.settings.report_data_cache_seconds == 17
                assert current.automation_settings.automation_scan_seconds == 72
                assert current.services.lines['Cutter01'].cutting().pipeline.analysis_service.llm.settings.llm_model == 'hot-model'
                assert held.automation_settings.automation_scan_seconds != 72
                assert not_polled.revision == 1 and held.services.settings.llm_model == 'model-one'
            assert second.poll() == 4
            # Save a new provider and model together: existing operations must never use one with the other.
            cold = LlmConfigurationRequest(base_url='https://next.invalid/v1', model='next-model',
                                           api_key='next-private-key', enabled=True)
            management.save_llm(cold, updated_by='new-provider')
            with first.acquire() as before_cold:
                graph = before_cold.services
                now[0] = 10.
                assert first.poll() == 5
                with first.acquire() as after_cold:
                    assert after_cold.services is graph
                    assert before_cold.revision == 4 and after_cold.revision == 5
            for observer in (first, second):
                assert observer.poll() == 5
                status = observer.status
                assert (status.target_revision, status.hot_revision) == (5, 4)
                assert status.restart_required_fields == {'llm_model', 'llm_base_url', 'llm_api_key'}
                assert all(secret not in repr(status) for secret in (cold.base_url, 'next-private-key', cold.model))
                with observer.acquire() as published:
                    effective = published.services.settings
                    assert effective.llm_model == 'hot-model'
                    assert effective.llm_base_url == hot.base_url and effective.llm_api_key == 'fixture-provider-secret'
            reboot = assemble(read_verified_snapshot(state.database, state.deployment))
            with reboot.acquire() as fresh:
                assert fresh.revision == 5 and fresh.services.settings.llm_model == 'next-model'
                assert fresh.services.settings.llm_api_key == 'next-private-key'
                assert fresh.services.settings.llm_base_url == cold.base_url
            restored = LlmConfigurationRequest(model=hot.model, base_url=hot.base_url, enabled=True,
                                               api_key='fixture-provider-secret')
            management.save_llm(restored, updated_by='restore')
            now[0] = 15.
            assert first.poll() == 6
            assert first.status.target_revision == 6 and first.status.hot_revision == 4
            assert not first.status.restart_required_fields
            with first.acquire() as reverted:
                assert reverted.services is graph
        assert state.database.healthy()


def test_rejected_refresh_does_not_replace_last_good_snapshot_and_bad_revision_can_recover(publication_state):
    state = publication_state
    now = [0.]
    runtime = ConfigurationRuntime.from_snapshot(state.database, state.deployment, state.initial, clock=lambda: now[0])
    try:
        assert runtime.poll() == 1
        with runtime.acquire() as first:
            original = first.services
        # A bad persisted candidate can appear independently of the validated writer.
        with state.owner.connect() as c:
            c.execute("""UPDATE business_configuration SET revision=2, configuration =
                jsonb_set(configuration,'{report_data_cache_seconds}','"fixture-invalid-canary"')""")
        now[0] = 5.
        assert runtime.poll() == 1 and runtime.error and 'fixture-invalid-canary' not in str(runtime.error)
        with runtime.acquire() as held:
            assert held.services is original and held.revision == 1
        with state.owner.connect() as c:
            c.execute("""UPDATE business_configuration SET revision=3, configuration =
                jsonb_set(configuration,'{report_data_cache_seconds}','21')""")
        now[0] = 10.
        assert runtime.poll() == 3 and runtime.error is None
        with runtime.acquire() as latest:
            assert latest.services.settings.report_data_cache_seconds == 21
        with state.owner.connect() as c:
            c.execute("UPDATE business_configuration SET revision=2")
        now[0] = 15.
        assert runtime.poll() == 3 and runtime.error
        with runtime.acquire() as retained:
            assert retained.revision == 3 and retained.services is latest.services
    finally:
        runtime.close()
    assert state.database.healthy()


def test_one_inflight_rebuild_leaves_readers_free_and_other_polls_do_not_build(publication_state):
    state = publication_state
    initial = state.initial.settings
    catalog = configured_line_catalog(initial)
    registry = DatabaseSourceRegistry.from_json(initial.database_sources_json, capacity=SqlCapacity(initial),
                                                bindings=source_bindings(initial, catalog))
    baseline = make_database_services(settings=initial, catalog=catalog, database_sources=registry, lines={})
    now = [0.]
    started, release = Event(), Event()
    builds = []
    def build(previous, settings, lines, sources):
        builds.append(settings.report_data_cache_seconds)
        if len(builds) == 1:
            raise RuntimeError('private-build-failure')
        started.set()
        assert release.wait(10)
        return replace(previous, settings=settings, catalog=lines, database_sources=sources)
    runtime = ConfigurationRuntime(state.database, state.deployment, state.initial, baseline, build, clock=lambda: now[0])
    try:
        assert runtime.poll() == 1
        writer(state).save_report_cache(setting_cache(13), updated_by='operator')
        now[0] = 5.
        assert runtime.poll() == 1
        assert (runtime.status.target_revision, runtime.status.hot_revision) == (2, 1)
        assert runtime.status.error and 'private-build-failure' not in repr(runtime.status)
        now[0] = 10.
        with ThreadPoolExecutor(max_workers=2) as executor:
            ongoing = executor.submit(runtime.poll)
            try:
                assert started.wait(5)
                assert executor.submit(runtime.poll).result(timeout=2) == 1
                with runtime.acquire() as retained:
                    assert retained.services is baseline
            finally:
                release.set()
            assert ongoing.result(timeout=5) == 2
        assert builds == [13, 13]
        assert runtime.status.hot_revision == 2 and runtime.status.error is None
    finally:
        release.set()
        runtime.close()


def test_retired_client_closes_after_lease_unchanged_client_survives_publication(publication_state, pools):
    state = publication_state
    now = [0.]
    runtime = ConfigurationRuntime.from_snapshot(state.database, state.deployment, state.initial, clock=lambda: now[0])
    try:
        assert runtime.poll() == 1
        with runtime.acquire() as held:
            registry = held.services.database_sources
            old_mysql = registry.client('welding-production')
            shared_sql = registry.client('cutting-production')
            with old_mysql.snapshot():
                pass
            current_limit = registry.capacity.source_limit('welding-production')
            changed_limit = 1 if current_limit != 1 else 2
            payload = DatabaseSourceRequest.model_validate({
                **registry.get('welding-production').model_dump(exclude={'password'}), 'host': 'edited-weld.test',
                'sql_max_concurrent': changed_limit})
            writer(state).save_source(payload, updated_by='edit')
            now[0] = 5.
            assert runtime.poll() == 2
            with runtime.acquire() as fresh:
                changed = fresh.services.database_sources
                assert changed.client('cutting-production') is shared_sql
                assert changed.capacity is registry.capacity
                assert changed.capacity.source_limit('welding-production') == current_limit
                assert runtime.status.restart_required_fields == {'database_sources_json'}
                new_mysql = changed.client('welding-production')
                assert new_mysql is not old_mysql
                with new_mysql.snapshot(), old_mysql.snapshot():
                    assert [p.drained for p in pools] == [0, 0]
        assert [p.drained for p in pools] == [1, 0]
        with runtime.acquire():
            with new_mysql.snapshot():
                pass
        writer(state).save_source(payload.model_copy(update={'sql_max_concurrent': current_limit}), updated_by='restore')
        now[0] = 10.
        assert runtime.poll() == 3 and not runtime.status.restart_required_fields
    finally:
        runtime.close()
    assert [p.drained for p in pools] == [1, 1]
    assert state.database.healthy()


def test_saved_report_uses_new_freshness_without_changing_held_lease(publication_state):
    state = publication_state
    runtime = ConfigurationRuntime.from_snapshot(state.database, state.deployment, state.initial)

    def unexpected_load():
        raise AssertionError('a persisted report was available')

    try:
        with runtime.acquire() as held:
            old = held.services.lines['Cutter01'].cutting().report_provider.snapshot_service
            key = ReportKey('Cutter01', 'daily', '2000-03-01', '2000-03-01', {}, 'fixture-cutting')
            payload = {'total': 41}
            stamp = datetime.now(timezone.utc) - timedelta(seconds=180)
            old.repository.save(ReportSnapshot(key, payload, fingerprint(payload), stamp, stamp, stamp + timedelta(days=1)))
            assert not old.read(key, unexpected_load).meta['stale']
            writer(state).save_report_cache(setting_cache(17), updated_by='shorten-cache')
            assert runtime.poll() == 2
            with runtime.acquire() as new:
                current = new.services.lines['Cutter01'].cutting().report_provider.snapshot_service
                data = current.read(key, unexpected_load)
                assert data.payload == payload and data.meta['stale']
                assert not old.read(key, unexpected_load).meta['stale']
    finally:
        runtime.close()

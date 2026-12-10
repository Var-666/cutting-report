"""P4-B management writes exercise the actual application's role and PostgreSQL row lock."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.database.business_configuration import BusinessConfigurationRepository, ConfigurationRevisionConflict
from app.database.source_registry import DatabaseSourceRegistry
from app.device_config import load_line_catalog
from app.models.configuration_contracts import LlmConfigurationRequest, ReportCacheConfiguration
from app.modules.automation.configuration import AutomationConfigurationRequest
from app.runtime.configuration import read_verified_snapshot
from app.services.business_configuration_writer import BusinessConfigurationWriter
from app.services.database_configuration import (
    DatabaseConfigurationRequest, WeldingConnectionRequest, database_configuration_data,
)
from tests.configuration_publication_fixtures import forbid_legacy_configuration_io
from tests.configuration_publication_fixtures import publication_state as publication_state
from tests.database_source_fixtures import source


def writers(state, connection=None):
    return BusinessConfigurationWriter(BusinessConfigurationRepository(
        state.database, connection=connection, deployment=state.deployment))


def test_concurrent_source_and_section_commands_merge_keep_secrets_and_skip_noops(publication_state, monkeypatch):
    state = publication_state
    admin = writers(state)
    barrier = Barrier(2)
    def create(name):
        barrier.wait(10)
        return writers(state).save_source(source(name), create=True, updated_by=name)
    with forbid_legacy_configuration_io(state.deployment.project_root, monkeypatch):
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(create, ('source_a', 'source_b')))
        assert sorted(r.revision for r in results) == [2, 3]
        assert {r.updated_by for r in results} == {'source_a', 'source_b'}
        original = source('source_a')
        updated = original.model_copy(update={'host': 'edited.test', 'password': None})
        record = admin.save_source(updated, updated_by='operator')
        again = admin.save_source(updated, updated_by='another')
        assert again == record and again.revision == 4
        registry = DatabaseSourceRegistry(record.configuration.database_sources)
        assert registry.get('source_a').host == 'edited.test'
        assert registry.get('source_a').password.get_secret_value() == 'private-password'
        assert {s.id for s in registry.configs()} == {'cutting-production', 'welding-production', 'source_a', 'source_b'}

        cache = ReportCacheConfiguration(current_seconds=63, history_seconds=120, query_seconds=7, refresh_seconds=37)
        automation = AutomationConfigurationRequest(automation_scan_seconds=71, smtp_password='')
        def save(section):
            barrier.wait(10)
            return (writers(state).save_report_cache(cache, updated_by='cache') if section == 'cache' else
                    writers(state).save_automation(automation, updated_by='automation'))
        with ThreadPoolExecutor(max_workers=2) as executor:
            assert sorted(r.revision for r in executor.map(save, ('cache', 'automation'))) == [5, 6]
        applied = read_verified_snapshot(state.database, state.deployment)
        assert applied.revision == 6 and applied.settings.report_data_cache_seconds == 7
        assert applied.settings.automation_scan_seconds == 71 and applied.settings.smtp_password == 'fixture-mail-secret'
        assert applied.settings.origin.sources['REPORT_DATA_CACHE_SECONDS'] == 'postgresql'
        assert applied.settings.origin.sources['SMTP_ENABLED'] == 'postgresql'


def test_bound_writer_rolls_back_and_stale_catalog_cannot_overwrite_newer_changes(publication_state):
    state = publication_state
    admin = writers(state)
    with pytest.raises(RuntimeError, match='caller rollback'), state.database.connect() as connection:
        tentative = writers(state, connection).save_source(source('transient'), create=True, updated_by='writer')
        assert tentative.revision == 2
        raise RuntimeError('caller rollback')
    repo = BusinessConfigurationRepository(state.database)
    original = repo.read()
    assert original.revision == 1 and 'transient' not in {s.id for s in original.configuration.database_sources}
    body = database_configuration_data(state.initial.settings, 'Cutter01')
    body['production'].update(host='new-cutting.test', password='')
    admin.save_configuration(DatabaseConfigurationRequest.model_validate(body), line_id='Cutter01', updated_by='cutting')
    weld = database_configuration_data(state.initial.settings, 'welding')['welding']
    weld.update(host='new-welding.test', password=None)
    changed = admin.save_configuration(WeldingConnectionRequest.model_validate(weld), line_id='welding', updated_by='weld')
    sources = DatabaseSourceRegistry(changed.configuration.database_sources)
    assert (sources.get('cutting-production').host, sources.get('welding-production').host) == ('new-cutting.test', 'new-welding.test')
    assert sources.get('cutting-production').password.get_secret_value() == 'cutting-private'
    catalog = load_line_catalog(state.initial.settings.production_lines_json)
    with pytest.raises(ConfigurationRevisionConflict):
        admin.save_lines(catalog, expected_revision=1, updated_by='stale')
    with pytest.raises(ValueError):
        admin.delete_source('welding-production', updated_by='invalid')
    assert repo.read() == changed
    # Full-catalog replacement is guarded by a revision, including when only the selected default changes.
    alternate = catalog.model_copy(update={'default_line_id': 'Cutter02'})
    applied = admin.save_lines(alternate, expected_revision=changed.revision, updated_by='lines')
    assert applied.revision == changed.revision + 1 and applied.configuration.production_lines.default_line_id == 'Cutter02'
    assert admin.save_lines(alternate, expected_revision=applied.revision, updated_by='same') == applied
    bind = admin.set_bindings(changes={'file_source_key': 'cutting-production'}, updated_by='bindings')
    assert bind.configuration.file_source_key == 'cutting-production'
    # An omitted credential in a later model-only command preserves the currently stored secret.
    llm = LlmConfigurationRequest(enabled=True, base_url=state.initial.settings.llm_base_url, model='model-two')
    final = admin.save_llm(llm, updated_by='llm')
    assert final.configuration.llm_api_key.get_secret_value() == 'fixture-provider-secret'
    assert final.configuration.llm_model == 'model-two' and final.updated_by == 'llm'

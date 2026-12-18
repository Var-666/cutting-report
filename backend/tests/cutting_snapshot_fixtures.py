from dataclasses import replace

import pytest

from tests.verified_role_fixtures import build_domain_runtime, current_services
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings


@pytest.fixture
def configured(tmp_path, postgres_state, request, monkeypatch):
    from tests.energy_fixtures import record, MeterStub
    from app.modules.energy.client import EnergyApiError
    from dataclasses import asdict

    mode = getattr(request, 'param', False)
    outage = mode is True
    settings = configuration(tmp_path, real=True, energy_api_enabled=True, llm_enabled=mode == "analysis",
        llm_model='offline', llm_api_key='fixture', llm_base_url='https://offline.invalid/v1',
        energy_api_base_url='http://energy.test:10091', energy_api_username='test', energy_api_password='fixture')
    runtime = build_domain_runtime(state_settings(settings, postgres_state), role='web')
    provider = current_services(runtime).lines['Cutter01'].report_provider
    client = provider.pipeline.query_service.repository.client

    def read(sql, parameters):
        if len(parameters) != 7:
            return []
        stamp = parameters[1].replace(hour=8)
        task = record(production_date=stamp.date(), production_time=stamp,
                      production_end_time=stamp.replace(minute=2))
        return [dict(asdict(task), groove_length=0, source_updated_at=task.production_end_time)]

    monkeypatch.setattr(client, 'fetch_all', read)
    monkeypatch.setattr(client, 'fetch_result_sets', lambda *_: [[], []])
    meter = MeterStub(error=EnergyApiError('source unavailable') if outage else None)
    provider.pipeline.energy_period_service.client = meter
    from app.modules.energy.tasks import EquipmentEnergyService
    from tests.energy_fixtures import ELECTRIC
    # The direct task meter service requires its own equipment mapping.
    provider.pipeline.energy_service = EquipmentEnergyService(
        replace(provider.settings, energy_equipment_ids=('Cutter01',),
                energy_electricity_parameter_ids=ELECTRIC, energy_gas_unit='Nm³'), meter)
    try:
        yield runtime, provider
    finally:
        runtime.close()


def forbid_source_reads(provider, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('cached page must not reread a source')
    client = provider.pipeline.query_service.repository.client
    monkeypatch.setattr(client, 'fetch_all', unexpected)
    monkeypatch.setattr(client, 'fetch_result_sets', unexpected)
    monkeypatch.setattr(provider.pipeline.energy_period_service.client, 'fetch_observed', unexpected)

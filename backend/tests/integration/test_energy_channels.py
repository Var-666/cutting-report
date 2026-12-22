from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID

import pytest

from app.config import Settings
from app.models.domain import EquipmentRecord
from app.modules.energy.equipment import summarize_equipment
from app.modules.energy.periods import EnergyPeriodService
from app.modules.energy.repository import EnergyReportRepository
from app.modules.energy.tasks import EquipmentEnergyService
from tests.site import Site

START = datetime(2026, 8, 18)
GAS, A, B, C = [str(UUID(int=i)) for i in range(1, 5)]
TASK = EquipmentRecord(
    "job",
    "Cutter01",
    "P1",
    "S1",
    "A",
    Decimal(12),
    Decimal(30),
    None,
    None,
    production_time=START,
    production_end_time=START + timedelta(minutes=2),
)


@pytest.fixture
def settings():
    return Settings(
        data_source_mode="sqlserver",
        device_id="Cutter01",
        report_machine_no="Cutter01",
        energy_connected=True,
        energy_api_enabled=True,
        energy_api_username="tester",
        energy_api_password="local",
        energy_equipment_ids=("Cutter01",),
        energy_report_equipment_ids=("Cutter01",),
        energy_gas_parameter_id=GAS,
        energy_electricity_parameter_ids=(A, B, C),
        energy_report_electricity_parameter_ids=(A, B, C),
        energy_gas_unit="Nm³",
        energy_electricity_unit="kWh",
        energy_sampling_change_at="",
        energy_report_max_gap_seconds=1800,
        energy_allow_interpolation=True,
    )


def meter(samples):
    source = Mock()
    source.fetch.return_value = samples
    source.fetch_observed.return_value = (samples, True)
    return source


def readings(indices, minutes=1):
    return [
        dict(MfId=channel, Mt=START + timedelta(minutes=i * minutes), Mv=100 + i * rate)
        for i in indices
        for channel, rate in [(GAS, 1), (A, 2), (B, 3), (C, 4)]
    ]


@pytest.mark.parametrize(
    "missing,electricity",
    [
        pytest.param(None, 18, id="three-channels-until-actual-end"),
        pytest.param(C, None, id="incomplete-electricity"),
    ],
)
def test_task_and_summary_use_all_meters_or_leave_electricity_missing(settings, missing, electricity):
    data = [r for r in readings(range(3)) if r["MfId"] != missing]
    result = EquipmentEnergyService(settings, meter(data)).enrich([TASK])
    (row,) = result.records
    assert (row.gas_consumption, row.electricity_consumption) == (2, electricity)
    summary = summarize_equipment(result.records)
    assert summary["total_electricity_consumption"] == electricity
    assert summary["electricity_missing_count"] == int(missing is not None)


@pytest.mark.parametrize(
    "seconds,status,amount",
    [
        pytest.param(60, "measured", 2, id="one-minute-is-tolerated"),
        pytest.param(61, "overlap", None, id="over-one-minute"),
    ],
)
def test_hidden_task_still_affects_overlap_check(settings, seconds, status, amount):
    hidden = replace(
        TASK, task_id="other", production_time=TASK.production_end_time - timedelta(seconds=seconds)
    )
    service = EquipmentEnergyService(settings, meter(readings(range(3))))
    (row,) = service.enrich([TASK], context_records=[TASK, hidden]).records
    assert (row.gas_data_status, row.gas_consumption) == (status, amount)


def test_missing_end_cannot_be_inferred_from_work_duration(settings):
    unfinished = replace(TASK, production_end_time=None)
    (row,) = EquipmentEnergyService(settings, meter(readings(range(3)))).enrich([unfinished]).records
    assert row.gas_data_status == "invalid_interval" and row.gas_consumption is None


def test_mapped_device_cannot_supply_energy_to_another_machine(settings):
    other = replace(TASK, equipment_id="Cutter02", task_id="other")
    rows = EquipmentEnergyService(settings, meter(readings(range(3)))).enrich([TASK, other]).records
    assert {r.task_id: r.gas_consumption for r in rows} == {"job": 2, "other": None}


def test_task_range_coverage_counts_each_channel_only_for_selected_machine(site: Site, settings):
    samples = [row for row in readings(range(3)) if row["MfId"] != C]
    service = EnergyPeriodService(
        settings, EnergyReportRepository(site.db), client=meter(samples)
    )
    unfinished = replace(
        TASK, task_id="later", production_time=START + timedelta(minutes=3), production_end_time=None
    )
    other = replace(TASK, equipment_id="Cutter02", task_id="other")
    report = service.get_task_range(START.date(), START.date(), [TASK, other, unfinished])
    assert [row.task_id for row in report["records"]] == ["later", "job"]
    assert report["excluded_task_count"] == 1
    assert report["energy_coverage_percent"] == 25
    assert report["summary"]["total_gas_consumption"] == 2
    assert report["summary"]["total_electricity_consumption"] is None
    assert report["summary"]["gas_per_work_hour"] == 240
    assert report["summary"]["electricity_per_work_hour"] is None


def test_hourly_consumption_pairs_each_channel_with_its_own_positive_work_time():
    def task(seconds, electricity, gas):
        return replace(
            TASK,
            work_time=Decimal(seconds) if seconds is not None else None,
            electricity_consumption=Decimal(electricity) if electricity is not None else None,
            gas_consumption=Decimal(gas) if gas is not None else None,
        )

    summary = summarize_equipment([
        task(3600, 10, None), task(1800, None, 9), task(3600, 0, 3),
        task(None, 12, 4), task(0, 15, 6), task(-1, 7, 8),
    ])
    assert summary["electricity_per_work_hour"] == 5
    assert summary["gas_per_work_hour"] == 8
    assert summary["total_electricity_consumption"] == 44
    assert summary["total_gas_consumption"] == 30

    partial = summarize_equipment([task(3600, 0, None), task(0, None, 9)])
    assert partial["electricity_per_work_hour"] == 0
    assert partial["gas_per_work_hour"] is None


def test_midnight_gaps_leave_only_twenty_two_complete_hours(site: Site, settings):
    data = [r for r in readings(range(1, 96), 15) if r["MfId"] != C]
    service = EnergyPeriodService(
        settings,
        EnergyReportRepository(site.db),
        client=meter(data),
        clock=lambda: START + timedelta(days=1),
    )
    report = service.get_day(START.date())
    assert report["rows"][0]["gas"]["value"] is None
    assert report["rows"][-1]["gas"]["value"] is None
    assert report["summary"]["gas"]["valid_count"] == 22
    assert report["summary"]["gas"]["value"] == 88
    assert report["summary"]["electricity"]["value"] is None


def test_partial_day_only_counts_completed_hours(site: Site, settings):
    service = EnergyPeriodService(
        settings,
        EnergyReportRepository(site.db),
        client=meter(readings(range(97), 15)),
        clock=lambda: START + timedelta(hours=12, minutes=35),
    )
    report = service.get_day(START.date())
    assert report["summary"]["gas"]["valid_count"] == 12
    assert report["rows"][12]["gas"]["status"] == "pending"
    assert report["summary"]["electricity"]["value"] == 432

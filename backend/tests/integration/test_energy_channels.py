from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID

import pytest

from app.config import Settings, settings_for_line
from app.database.coordination import CoordinationRepository
from app.database.definitions import DefinitionRepository
from app.device_config import ProductionLineInstance
from app.modules.cutting.leadership_snapshots import LeadershipSnapshotRepository
from app.modules.cutting.runtime import build_device_runtime
from app.modules.energy.client import EnergyApiError
from app.modules.reports.pdf import PdfService
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.models.domain import EquipmentRecord
from app.modules.energy.equipment import summarize_equipment
from app.modules.energy.periods import EnergyPeriodService
from app.modules.energy.repository import EnergyReportRepository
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
    line = ProductionLineInstance.model_validate({
        "id": "Cutter01", "name": "切割机", "type": "cutting", "source_key": "test",
        "device_id": "Cutter01", "machine_no": "Cutter01", "production_line_id": "line",
        "alarm": {"start_at": "2026-01-01 00:00:00"},
        "energy": {"equipment_ids": ["Cutter01"], "gas_parameter_id": GAS, "electricity_parameter_ids": [A, B, C]},
    })
    return settings_for_line(Settings(
        data_source_mode="sqlserver", energy_api_enabled=True, energy_api_username="tester",
        energy_api_password="local", energy_sampling_change_at="",
    ), line)


def task_service(site: Site, settings: Settings, data: list[dict]) -> EnergyPeriodService:
    return EnergyPeriodService(settings, EnergyReportRepository(site.db), client=meter(data),
                               clock=lambda: START + timedelta(days=1))


def meter(samples):
    source = Mock()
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
def test_task_and_summary_use_all_meters_or_leave_electricity_missing(site, settings, missing, electricity):
    data = [r for r in readings(range(3)) if r["MfId"] != missing]
    service = task_service(site, settings, data)
    report = service.get_task_day(START.date(), [TASK])
    (row,) = report["records"]
    equipment = service.equipment_day(START.date(), [TASK])
    assert equipment["records"][0]["electricity_consumption"] == electricity
    assert equipment["records"][0]["gas_consumption"] == 2
    assert (row.gas_consumption, row.electricity_consumption) == (2, electricity)
    summary = report["summary"]
    assert summary["total_electricity_consumption"] == electricity
    assert summary["electricity_missing_count"] == int(missing is not None)


@pytest.mark.parametrize(
    "seconds,status,amount",
    [
        pytest.param(60, "measured", 2, id="one-minute-is-tolerated"),
        pytest.param(61, "overlap", None, id="over-one-minute"),
    ],
)
def test_hidden_task_still_affects_overlap_check(site, settings, seconds, status, amount):
    hidden = replace(
        TASK, task_id="other", production_time=TASK.production_end_time - timedelta(seconds=seconds)
    )
    service = task_service(site, settings, readings(range(3)))
    report = service.get_task_day(START.date(), [TASK, hidden])
    row = next(row for row in report["records"] if row.task_id == TASK.task_id)
    assert (row.gas_data_status, row.gas_consumption) == (status, amount)


def test_missing_end_cannot_be_inferred_from_work_duration(site, settings):
    unfinished = replace(TASK, production_end_time=None)
    (row,) = task_service(site, settings, readings(range(3))).get_task_day(START.date(), [unfinished])["records"]
    assert row.gas_data_status == "invalid_interval" and row.gas_consumption is None


def test_mapped_device_cannot_supply_energy_to_another_machine(site, settings):
    other = replace(TASK, equipment_id="Cutter02", task_id="other")
    service = task_service(site, settings, readings(range(3)))
    equipment = service.equipment_day(START.date(), [TASK, other])
    assert {r["task_id"]: r["gas_consumption"] for r in equipment["records"]} == {"job": 2, "other": None}
    assert equipment["summary"]["energy_data_mode"] == "partial"
    assert equipment["summary"]["gas_missing_count"] == 1
    unmapped = service.equipment_day(START.date(), [other])
    assert unmapped["summary"]["energy_data_mode"] == "unavailable"
    assert unmapped["summary"]["total_gas_consumption"] is None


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


def test_task_and_hourly_use_distinct_historical_sampling_limits(site, settings):
    service = task_service(site, settings, readings(range(7), 10))
    task = replace(TASK, production_end_time=START + timedelta(minutes=10))
    report = service.get_task_day(START.date(), [task])
    assert report["records"][0].gas_data_status == "estimated"
    assert report["records"][0].gas_consumption == 1
    assert service.get_day(START.date())["rows"][0]["gas"]["status"] == "measured"


def test_day_and_backfill_skip_undated_readings_and_preserve_better_snapshot(site, settings):
    samples = readings(range(97), 15) + [dict(MfId=GAS, Mt="bad", Mv=120)]
    service = task_service(site, settings, samples)
    day = START.date()
    assert service.get_day(day)["summary"]["gas"]["value"] == 96
    assert service.sync_month(day, force=True) >= 1
    cached = service.repository.get_day(service.day_source_key(day), day.isoformat())
    assert cached["summary"]["gas"]["valid_count"] == 24
    samples.append(dict(MfId=GAS, Mt=START, Mv=999))
    downgraded = service.get_day(day, force=True)
    assert not downgraded["sync_ok"]
    assert downgraded["summary"]["gas"]["valid_count"] == 24
    service.sync_month(day, force=True)
    assert service.repository.get_day(service.day_source_key(day), day.isoformat()) == cached


def test_undated_samples_keep_day_missing_until_backfill_recovers(site, settings):
    day = START.date()
    samples = [dict(MfId=key, Mt="bad", Mv=123) for key in (GAS, A, B, C)]
    service = task_service(site, settings, samples)
    report = service.get_day(day)
    assert not report["saved"] and not report["sync_ok"]
    assert service.repository.get_day(service.day_source_key(day), day.isoformat()) is None
    assert service.sync_month(day) == 0
    assert service.get_monthly_range(day, day)["missing_day_count"] == 1

    samples.extend(readings(range(97), 15))
    assert service.sync_month(day) == 1
    monthly = service.get_monthly_range(day, day)
    assert monthly["missing_day_count"] == 0
    assert monthly["summary"]["gas"]["value"] == 96


def test_existing_empty_day_does_not_block_backfill_and_metered_zero_is_saved(site, settings):
    day = START.date()
    samples = [dict(r, Mv=100) for r in readings(range(97), 15) if r["MfId"] == GAS]
    service = task_service(site, settings, samples)
    previous = service.blank_day(day, status="missing")
    previous.update(updated_at=service.now().isoformat(), saved=True, sync_ok=True)
    service.repository.save_day(service.day_source_key(day), previous)
    assert service.get_monthly_range(day, day)["missing_day_count"] == 1
    assert service.sync_month(day) == 1
    monthly = service.get_monthly_range(day, day)
    assert monthly["saved_day_count"] == 1
    assert monthly["summary"]["gas"]["value"] == 0
    assert monthly["summary"]["electricity"]["value"] is None


def test_equipment_and_tasks_share_alias_matching_before_truncation(site, settings):
    service = task_service(site, replace(settings, report_max_detail_rows=1), readings(range(3)))
    mapped = replace(TASK, equipment_id="  CUTTER01 ")
    other = replace(TASK, task_id="other", equipment_id=None, production_time=START + timedelta(seconds=20),
                    production_end_time=START + timedelta(minutes=5), gas_consumption=Decimal(99))
    tasks = service.get_task_day(START.date(), [mapped, other])
    assert [r.task_id for r in tasks["records"]] == ["job"]
    assert tasks["excluded_task_count"] == 1
    assert tasks["summary"]["energy_data_mode"] == "metered"
    equipment = service.equipment_day(START.date(), [mapped, other])
    assert equipment["truncated"] and len(equipment["records"]) == 1
    assert equipment["records"][0]["task_id"] == "other"
    assert equipment["records"][0]["gas_data_status"] == "unmapped"
    assert equipment["records"][0]["gas_consumption"] is None
    assert equipment["summary"]["task_count"] == 2
    assert equipment["summary"]["total_gas_consumption"] == tasks["summary"]["total_gas_consumption"] == 2
    assert equipment["summary"]["energy_data_mode"] == "partial"


def test_day_page_distinguishes_pending_hours_from_meter_failure(site, settings):
    device = build_device_runtime(
        replace(settings, project_root=site.settings.project_root),
        site.db, DefinitionRepository(site.db), LeadershipSnapshotRepository(site.db), PdfService(),
        task_queue=CoordinationRepository(site.db), statistics_snapshots=ReportSnapshotRepository(site.db),
        statistics_source="cutting-test",
    )
    service = device.energy_period_service
    source = meter([])
    service.client = source
    service.clock = lambda: START + timedelta(minutes=30)
    provider = device.report_provider
    query = {"report_date": START.date()}
    provider.refresh_summary("energy:day", query)
    early = provider.page("energy:day", query)
    assert early["rows"][0]["gas"]["status"] == "pending"
    assert not early["saved"]
    assert service.repository.get_day(service.day_source_key(START.date()), START.date().isoformat()) is None

    service.clock = lambda: START + timedelta(hours=2)
    source.fetch_observed.return_value = (readings(range(9), 15), True)
    provider.refresh_summary("energy:day", query)
    assert provider.page("energy:day", query)["summary"]["gas"]["value"] == 8
    source.fetch_observed.side_effect = EnergyApiError("meter offline")
    with pytest.raises(ConnectionError):
        provider.refresh_summary("energy:day", query)
    assert provider.page("energy:day", query)["summary"]["gas"]["value"] == 8


def test_unmapped_tasks_never_read_meters_or_reuse_old_measurements(site, settings):
    other = replace(TASK, equipment_id="Cutter02", gas_consumption=Decimal(42),
                    electricity_consumption=Decimal(7), energy_details={"old": True})
    client = meter([])
    service = EnergyPeriodService(settings, EnergyReportRepository(site.db), client=client)
    day = START.date()
    tasks = service.get_task_range(day, day, [other])
    assert tasks["records"] == []
    assert tasks["source_task_count"] == tasks["excluded_task_count"] == 1
    assert tasks["summary"]["task_count"] == 0
    equipment = service.equipment_day(day, [other])
    (row,) = equipment["records"]
    assert row["electricity_consumption"] is row["gas_consumption"] is None
    assert row["gas_data_status"] == row["electricity_data_status"] == "unmapped"
    assert row["energy_details"] == {}
    assert equipment["summary"]["task_count"] == 1
    client.fetch_observed.assert_not_called()


def test_unmapped_task_with_same_identifier_does_not_affect_metering(site, settings):
    other = replace(TASK, equipment_id="Cutter02", production_end_time=START + timedelta(hours=1))
    service = task_service(site, settings, readings(range(3)))
    day = START.date()
    equipment = service.equipment_day(day, [TASK, other])
    tasks = service.get_task_day(day, [TASK, other])
    assert {r["equipment_id"]: r["gas_consumption"] for r in equipment["records"]} == {"Cutter01": 2, "Cutter02": None}
    assert [r.equipment_id for r in tasks["records"]] == ["Cutter01"]
    assert tasks["energy_coverage_percent"] == 100
    assert tasks["summary"]["total_electricity_consumption"] == equipment["summary"]["total_electricity_consumption"] == 18


def test_meter_outage_does_not_publish_a_partial_equipment_snapshot(site, settings):
    source = meter([])
    source.fetch_observed.side_effect = EnergyApiError("offline")
    service = EnergyPeriodService(settings, EnergyReportRepository(site.db), client=source)
    records = [replace(TASK, gas_consumption=Decimal(90)), replace(TASK, task_id="other", equipment_id="other")]
    tasks = service.get_task_day(START.date(), records)
    assert tasks["source_failed"] and tasks["excluded_task_count"] == 1
    (row,) = tasks["records"]
    assert row.gas_consumption is None and row.gas_data_status == "unavailable"
    with pytest.raises(ConnectionError):
        service.equipment_day(START.date(), records)

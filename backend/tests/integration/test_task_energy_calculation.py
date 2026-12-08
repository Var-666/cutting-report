from tests.energy_fixtures import GAS, ELECTRIC, START, END, configured, record, readings, MeterStub, sparse_november_readings
from datetime import datetime, timedelta
from decimal import Decimal
import pytest
from app.modules.energy.client import EnergyApiClient, EnergyApiError
from app.modules.energy.tasks import EquipmentEnergyService
from app.modules.energy.meter import interval_consumption, make_series
from app.modules.cutting.equipment import summarize_equipment
from tests.energy_period_fixtures import samples


from tests.task_energy_fixtures import OpenerStub
from tests.task_energy_fixtures import login


def test_exact_energy_uses_actual_end_time_and_configured_meter_sum():
    source = record()
    stub = MeterStub()
    result = EquipmentEnergyService(configured(), stub).enrich([source], force=True)
    row = result.records[0]
    assert row.gas_consumption == Decimal("2")
    assert row.electricity_consumption == Decimal("18")
    assert source.gas_consumption is None
    assert result.mode == "metered"
    assert row.gas_data_status == "measured"
    assert row.energy_details["end"] == END
    assert len(row.energy_details["electricity"]["meters"]) == 3
    assert stub.calls[0][3] is True
    summary = summarize_equipment(result.records, result.mode)
    assert summary["gas_record_count"] == 1
    assert summary["gas_missing_count"] == 0


def test_equipment_energy_reports_failed_fetch_and_verified_recovery(caplog):
    meter = MeterStub(error=EnergyApiError('能管接口暂不可用'))
    service = EquipmentEnergyService(configured(), meter)
    with caplog.at_level('INFO', logger='app.services.energy_service'):
        unavailable = service.enrich([record()])
        assert unavailable.mode == 'unavailable' and unavailable.source_failed
        meter.error = None
        available = service.enrich([record()], force=True)
        assert available.mode == 'metered' and not available.source_failed
    failed, recovered = [item for item in caplog.records if hasattr(item, 'operations_quality')]
    assert failed.operations_quality['state'] == 'source_failed'
    assert recovered.operations_quality['state'] == 'verified'
    assert failed.operations_fields['resource_id'] == recovered.operations_fields['resource_id']


def test_cached_meter_readings_cannot_emit_new_recovery_evidence(caplog):
    cfg = configured()
    opener = OpenerStub(login(), readings(), readings())
    service = EquipmentEnergyService(cfg, EnergyApiClient(cfg, opener=opener))
    with caplog.at_level('INFO', logger='app.services.energy_service'):
        assert service.enrich([record()]).mode == 'metered'
        caplog.clear()
        assert service.enrich([record()]).mode == 'metered'
        assert not [item for item in caplog.records if hasattr(item, 'operations_quality')]
        assert service.enrich([record()], force=True).mode == 'metered'
    verified, = [item for item in caplog.records if hasattr(item, 'operations_quality')]
    assert verified.operations_quality['state'] == 'verified'
    assert len(opener.requests) == 3


def test_interpolation_is_labelled_and_can_be_disabled():
    source = record(production_time=START + timedelta(seconds=15), production_end_time=START + timedelta(seconds=90))
    result = EquipmentEnergyService(configured(), MeterStub()).enrich([source])
    row = result.records[0]
    assert row.gas_consumption == Decimal("1.250")
    assert row.electricity_consumption == Decimal("11.250")
    assert row.gas_data_status == "interpolated"
    assert summarize_equipment(result.records)["estimated_record_count"] == 1
    strict = EquipmentEnergyService(configured(energy_allow_interpolation=False), MeterStub()).enrich([source])
    assert strict.records[0].gas_consumption is None


def test_missing_meter_does_not_create_a_partial_electricity_total():
    rows = [row for row in readings() if row["MfId"] != ELECTRIC[2]]
    result = EquipmentEnergyService(configured(), MeterStub(rows)).enrich([record()])
    assert result.mode == "partial"
    assert result.records[0].gas_consumption == 2
    assert result.records[0].electricity_consumption is None
    summary = summarize_equipment(result.records)
    assert summary["total_electricity_consumption"] is None
    assert summary["electricity_missing_count"] == 1


@pytest.mark.parametrize(("values", "status"), [([100, 0, 102], "counter_reset"), ([100, "NaN", 102], "invalid_reading"), ([100, -1, 102], "invalid_reading"), ([100, None, 102], "invalid_reading")])
def test_invalid_cumulative_series_is_not_repaired(values, status):
    rows = [{"MfId": GAS, "Mt": START + timedelta(minutes=i), "Mv": value} for i, value in enumerate(values)]
    series = make_series(rows, (GAS,), "Asia/Shanghai")[GAS]
    result = interval_consumption(series, START, END, max_gap_seconds=300, interpolate=True)
    assert result["value"] is None
    assert result["status"] == status


def test_duplicate_conflict_gaps_missing_and_zero():
    rows = [{"MfId": GAS, "Mt": START, "Mv": 100}, {"MfId": GAS, "Mt": END, "Mv": 100}]
    def calc(data, gap=300):
        return interval_consumption(make_series(data, (GAS,), "Asia/Shanghai")[GAS], START, END, max_gap_seconds=gap, interpolate=True)
    assert calc(rows)["value"] == 0
    assert calc(rows + [rows[0]])["value"] == 0
    assert calc(rows, 60)["status"] == "gap"
    assert calc(rows[:1])["value"] is None
    assert calc(rows + [{**rows[0], "Mv": 99}])["status"] == "invalid_reading"


@pytest.mark.parametrize("left,right,status", [
    (-900, 0, "measured"),  # historical 15-minute readings still valid
    (0, 65, "measured"),  # one-minute sampling with timestamp jitter
    (0, 180, "measured"),
    (0, 181, "gap"),
    (0, 1200, "gap"),
    (-900, 60, "measured"),  # final historical sample + first new sample
    (-900, 181, "gap"),
    (-1801, 60, "gap"),
])
def test_sampling_transition_validates_each_side(left, right, status):
    change = datetime(2026, 9, 4)
    start, end = (change + timedelta(seconds=value) for value in (left, right))
    points = ([(start, Decimal(100)), (end, Decimal(110))], False)
    result = interval_consumption(points, start, end, max_gap_seconds=1800,
        interpolate=True, sampling_change_at=change, new_max_gap_seconds=180)
    assert result["status"] == status
    assert result["value"] == (Decimal(10) if status == "measured" else None)


def test_legacy_tasks_use_new_policy_and_keep_subminute_interpolation():
    start = datetime(2026, 9, 4, 8)
    rows = [{"MfId": key, "Mt": start + timedelta(minutes=i), "Mv": 100 + i}
            for key in (GAS, *ELECTRIC) for i in range(5)]
    # Explicit UTC time must normalize to midnight in Asia/Shanghai.
    cfg = configured(energy_sampling_change_at="2026-09-03T16:00:00Z")
    task = record(production_time=start + timedelta(seconds=30),
                  production_end_time=start + timedelta(minutes=1, seconds=30))
    result = EquipmentEnergyService(cfg, MeterStub(rows)).enrich([task])
    assert result.records[0].gas_consumption == Decimal(1)
    assert result.records[0].gas_data_status == "interpolated"
    sparse = [row for row in rows if row["Mt"] in {start, start + timedelta(minutes=4)}]
    result = EquipmentEnergyService(cfg, MeterStub(sparse)).enrich([task])
    assert result.records[0].gas_consumption == Decimal(1)
    assert result.records[0].gas_data_status == "estimated"


def test_sparse_task_readings_estimate_uncovered_ends_by_average_rate():
    task = record(production_time=datetime(2026, 11, 7, 1, 14, 31),
                  production_end_time=datetime(2026, 11, 7, 1, 41, 4))
    result = EquipmentEnergyService(configured(energy_sampling_change_at="2026-09-04"),
                                    MeterStub(sparse_november_readings())).enrich([task])
    row = result.records[0]
    assert row.gas_consumption == Decimal("7.975")
    assert row.gas_data_status == "estimated"
    assert row.electricity_consumption is None
    gas = row.energy_details["gas"]
    assert gas["estimation_method"] == "average_rate"
    assert gas["observed_consumption"] == Decimal("7.81")
    assert gas["covered_seconds"] == 1560
    assert gas["task_seconds"] == 1593
    assert gas["start_reading"] is None and gas["end_reading"] is None
    assert summarize_equipment(result.records)["estimated_record_count"] == 1


@pytest.mark.parametrize("start,end,amount,method", [
    ("01:15:00", "01:41:00", "7.810", "cumulative_difference"),
    ("01:14:00", "01:41:00", "8.110", "average_rate"),
    ("01:15:00", "01:42:00", "8.110", "average_rate"),
])
def test_sparse_difference_and_each_missing_boundary(start, end, amount, method):
    series = make_series(sparse_november_readings(), (GAS,), "Asia/Shanghai")[GAS]
    result = interval_consumption(series, datetime.fromisoformat(f"2026-11-07T{start}"),
        datetime.fromisoformat(f"2026-11-07T{end}"), max_gap_seconds=180, interpolate=True, estimate=True)
    assert result["value"] == Decimal(amount)
    assert result["status"] == "estimated"
    assert result["estimation_method"] == method


@pytest.mark.parametrize("values,status", [
    ([], "missing"), ([100], "missing"), ([100, 99], "counter_reset"),
    ([100, -1], "invalid_reading"), ([100, "NaN"], "invalid_reading"),
    ([100, None], "invalid_reading"), ([100, 100], "estimated"),
])
def test_estimation_keeps_invalid_and_zero_reading_rules(values, status):
    rows = [{"MfId": GAS, "Mt": START + timedelta(seconds=30 + i * 60), "Mv": value}
            for i, value in enumerate(values)]
    result = interval_consumption(make_series(rows, (GAS,), "Asia/Shanghai")[GAS], START, END,
                                  max_gap_seconds=180, interpolate=True, estimate=True)
    assert result["status"] == status
    assert result["value"] == (Decimal(0) if status == "estimated" else None)


@pytest.mark.parametrize("offset", [-300, 300])
def test_estimation_requires_readings_covering_some_of_the_task(offset):
    rows = [{"MfId": GAS, "Mt": START + timedelta(seconds=offset + i * 30), "Mv": 100 + i}
            for i in range(2)]
    result = interval_consumption(make_series(rows, (GAS,), "Asia/Shanghai")[GAS], START, END,
                                  max_gap_seconds=180, interpolate=True, estimate=True)
    assert result["value"] is None and result["status"] == "missing"


def test_estimation_does_not_hide_counter_reset_after_a_long_gap_or_same_time_conflict():
    rows = [{"MfId": GAS, "Mt": START + timedelta(minutes=i), "Mv": value}
            for i, value in [(0, 100), (4, 110), (6, 99)]]
    def calc(data):
        return interval_consumption(make_series(data, (GAS,), "Asia/Shanghai")[GAS],
            START, START + timedelta(minutes=6), max_gap_seconds=180, interpolate=True, estimate=True)
    assert calc(rows)["status"] == "counter_reset"
    assert calc(rows[:2] + [{**rows[1], "Mv": 120}])["status"] == "invalid_reading"


def test_estimation_respects_interpolation_disabled_and_applies_factor_once():
    rows = [{"MfId": GAS, "Mt": START + timedelta(seconds=30 + i * 60), "Mv": 100 + i * 2}
            for i in range(2)]
    series = make_series(rows, (GAS,), "Asia/Shanghai")[GAS]
    strict = interval_consumption(series, START, END, max_gap_seconds=180, interpolate=False, estimate=True)
    assert strict["value"] is None and strict["status"] == "missing"
    estimated = interval_consumption(series, START, END, max_gap_seconds=180,
                                     interpolate=True, estimate=True, factor=Decimal("2"))
    assert estimated["value"] == Decimal("8")


def test_units_and_device_binding_are_required():
    stub = MeterStub()
    result = EquipmentEnergyService(configured(energy_equipment_ids=()), stub).enrich([record()])
    assert result.records[0].gas_consumption is None
    assert not stub.calls
    result = EquipmentEnergyService(configured(energy_gas_unit=""), stub).enrich([record()])
    assert result.records[0].gas_consumption is None
    assert result.records[0].electricity_consumption == 18
    assert GAS not in stub.calls[-1][0]
    result = EquipmentEnergyService(configured(), MeterStub()).enrich([record(), record("other", equipment_id="Cutter02")])
    unmapped = next(row for row in result.records if row.task_id == "other")
    assert unmapped.gas_data_status == "unmapped"
    assert unmapped.gas_consumption is None


@pytest.mark.parametrize("seconds,conflict", [(4, False), (14, False), (60, False), (61, True)])
def test_overlap_tolerance_applies_to_other_tasks_in_filtered_context(seconds, conflict):
    end = START + timedelta(minutes=5)
    first = record(production_end_time=end)
    other = record("other", production_time=end - timedelta(seconds=seconds), production_end_time=end)
    stub = MeterStub(samples(START, minutes=1))
    result = EquipmentEnergyService(configured(), stub).enrich([first], context_records=[first, other])
    if conflict:
        assert result.records[0].gas_data_status == "overlap"
        assert not stub.calls
    else:
        assert result.records[0].gas_data_status == "measured"
        assert result.records[0].gas_consumption == 5


@pytest.mark.parametrize("end", [None, START, START - timedelta(seconds=1)])
def test_no_start_plus_cutting_duration_fallback(end):
    result = EquipmentEnergyService(configured(), MeterStub()).enrich([record(production_end_time=end)])
    assert result.records[0].gas_data_status == "invalid_interval"


def test_cross_midnight_and_timezone_normalization():
    start = datetime(2026, 8, 18, 23, 59)
    end = start + timedelta(minutes=2)
    rows = [{"MfId": key, "Mt": (start + timedelta(minutes=i) - timedelta(hours=8)).isoformat() + "Z", "Mv": 100 + i}
            for key in (GAS, *ELECTRIC) for i in range(3)]
    result = EquipmentEnergyService(configured(), MeterStub(rows)).enrich([record(production_time=start, production_end_time=end)])
    assert result.records[0].gas_consumption == 2
    assert result.records[0].electricity_consumption == 6

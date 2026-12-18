from tests.energy_period_fixtures import DAY, START, NOW, samples, service
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
import logging
from types import SimpleNamespace
import pytest
from app.models.domain import to_primitive
from app.modules.energy.periods import EnergyPeriodService, task_energy_snapshot
from app.modules.cutting.service import QueryService
from tests.line_fixtures import cutting_settings, source_client
from app.modules.energy.history import EnergyHistoryWorker
from tests.energy_fixtures import record, GAS, ELECTRIC, MeterStub


def test_hourly_day_and_persisted_month_without_equipment_or_tasks(tmp_path, state_database):
    energy, client = service(tmp_path, state_database)
    report = energy.get_day(DAY)
    assert len(report["rows"]) == 24
    assert report["rows"][0]["gas"]["value"] == 4
    assert report["rows"][0]["electricity"]["value"] == 36
    assert report["summary"]["gas"]["value"] == 96
    assert report["summary"]["electricity"]["value"] == 864
    assert report["summary"]["electricity"]["status"] == "measured"
    assert report["summary"]["gas"]["valid_count"] == 24
    assert report["rows"][-1]["end"] == "2026-08-19T00:00:00"
    assert set(client.calls[0][0]) == {GAS, *ELECTRIC}
    assert client.calls[0][1] == START - timedelta(minutes=30)
    assert client.calls[0][2] == START + timedelta(days=1, minutes=30)
    assert energy.get_day(DAY)["from_cache"]
    assert len(client.calls) == 1
    month = energy.get_month("2026-08")
    assert len(month["rows"]) == 31
    assert month["rows"][17]["electricity"]["value"] == 864
    assert month["rows"][0]["electricity"]["value"] is None
    assert month["summary"]["electricity"]["value"] == 864
    assert month["summary"]["electricity"]["status"] == "partial"
    assert month["summary"]["electricity"]["valid_count"] == 1
    assert month["saved_day_count"] == 1
    assert len(client.calls) == 1  # month view does not silently query 31 external days
    again = EnergyPeriodService(energy.settings, energy.repository, client=MeterStub([]), clock=lambda: NOW)
    assert again.get_month("2026-08")["rows"][17]["gas"]["value"] == 96


def test_complete_month_sums_all_days_and_both_channels(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    for number in range(1, 32):
        stamp = date(2026, 8, number)
        report = energy.calculate_day(stamp, samples(datetime.combine(stamp, datetime.min.time())))
        report.update(updated_at=NOW.isoformat(), saved=True, sync_ok=True)
        energy.repository.save_day(energy.source_key, to_primitive(report))
    result = energy.get_month("2026-08")
    assert result["summary"]["gas"]["value"] == 96 * 31
    assert result["summary"]["electricity"]["value"] == 864 * 31
    assert result["summary"]["electricity"]["status"] == "measured"
    assert result["summary"]["electricity"]["complete_count"] == 31


def test_month_includes_configured_machine_daily_cutting_time(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    energy.query_service = SimpleNamespace(
        fetch_equipment_month_metrics=lambda _month, *, force=False: {
            "2026-08-17": {
                "work_time_seconds": Decimal("900"),
                "task_count": 2,
            },
            "2026-08-18": {
                "work_time_seconds": Decimal("1800"),
                "task_count": 3,
            },
        },
        fetch_equipment_range_metrics=lambda *_args, **_kwargs: pytest.fail('month should use month metrics'),
    )

    month = energy.get_month("2026-08")

    assert month["rows"][16]["task_count"] == 2
    assert month["rows"][17]["task_count"] == 3
    assert month["rows"][16]["work_time_seconds"] == 900
    assert month["rows"][17]["work_time_seconds"] == 1800
    assert month["total_task_count"] == 5
    assert month["total_work_time_seconds"] == 2700


def test_twelve_month_summary_uses_one_metrics_query_and_saved_energy(tmp_path, state_database):
    energy, client = service(tmp_path, state_database)
    energy.get_day(DAY)
    calls = []

    def fetch_metrics(start_date, end_exclusive, *, force=False):
        calls.append((start_date, end_exclusive))
        return {
            DAY.isoformat(): {
                "work_time_seconds": Decimal("1800"),
                "task_count": 3,
            }
        }

    energy.query_service = SimpleNamespace(
        fetch_equipment_month_metrics=lambda *_args, **_kwargs: pytest.fail('range should use one range query'),
        fetch_equipment_range_metrics=fetch_metrics,
    )
    result = energy.get_monthly_range(date(2025, 9, 1), DAY)

    assert calls == [(date(2025, 9, 1), DAY + timedelta(days=1))]
    assert len(client.calls) == 1
    assert len(result["rows"]) == 12
    assert result["rows"][-1]["report_date"] == "2026-08"
    assert result["rows"][-1]["task_count"] == 3
    assert result["rows"][-1]["work_time_seconds"] == 1800
    assert result["rows"][-1]["electricity"]["value"] == 864
    assert result["total_task_count"] == 3


def test_month_and_full_month_range_keep_cutting_and_meter_totals(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    settings = cutting_settings(project_root=tmp_path, data_source_mode="demo")
    energy.query_service = QueryService(settings, client=source_client(settings))
    energy.get_day(DAY)

    month = energy.get_month("2026-08")
    full_range = energy.get_monthly_range(date(2026, 8, 1), date(2026, 8, 31))

    row, = full_range["rows"]
    assert row["task_count"] == month["total_task_count"] > 0
    assert row["work_time_seconds"] == month["total_work_time_seconds"] > 0
    assert row["gas"]["value"] == month["summary"]["gas"]["value"] == 96
    assert row["electricity"]["value"] == month["summary"]["electricity"]["value"] == 864


@pytest.mark.parametrize("monthly", [False, True])
def test_meter_observation_keeps_daily_and_backfill_totals(tmp_path, state_database, monkeypatch, monthly):
    energy, client = service(tmp_path, state_database)
    original = client.fetch_observed
    calls = []

    def observe(ids, start, end, *, force=False, monthly=False):
        calls.append((force, monthly))
        return original(ids, start, end, force=force, monthly=monthly)

    monkeypatch.setattr(client, "fetch_observed", observe)
    if monthly:
        assert energy.sync_month(DAY, force=True) == 1
    else:
        energy.get_day(DAY, force=True)

    assert calls == [(True, monthly)]
    saved = energy.repository.get_day(energy.day_source_key(DAY), DAY.isoformat())
    assert saved["summary"]["gas"]["value"] == 96
    assert saved["summary"]["electricity"]["value"] == 864
    assert saved["summary"]["gas"]["complete_count"] == 24


def test_month_backfill_persists_available_days_from_one_range_fetch(tmp_path, state_database):
    energy, client = service(
        tmp_path, state_database,
        rows=samples(days=2),
        now=datetime(2026, 8, 20, 12),
    )

    saved = energy.sync_month(date(2026, 8, 1))

    assert saved == 2
    assert len(client.calls) == 1
    assert energy.repository.get_day(
        energy.day_source_key(date(2026, 8, 18)), "2026-08-18"
    )["summary"]["electricity"]["value"] == 864
    assert energy.repository.get_day(
        energy.day_source_key(date(2026, 8, 19)), "2026-08-19"
    )["summary"]["gas"]["value"] == 96
    assert energy.repository.get_day(
        energy.day_source_key(date(2026, 8, 1)), "2026-08-01"
    ) is None


def test_history_worker_prioritizes_newest_missing_month(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    worker = EnergyHistoryWorker(energy.settings, energy)

    assert worker.schedule_range(date(2026, 6, 1), date(2026, 8, 20))
    assert worker._claim()["report_month"] == "2026-08-01"


def test_task_day_uses_report_meter_group_for_cutter01(tmp_path, state_database):
    energy, client = service(tmp_path, state_database)
    start = START + timedelta(hours=8)
    task = record(
        production_time=start,
        production_end_time=start + timedelta(minutes=30),
        work_time=Decimal("1800"),
        equipment_id=" cutter01 ",
    )

    report = energy.get_task_day(DAY, [task])

    assert report["records"][0].gas_consumption == 2
    assert report["records"][0].electricity_consumption == 18
    assert report["summary"]["total_gas_consumption"] == 2
    assert report["summary"]["total_electricity_consumption"] == 18
    assert report["summary"]["gas_record_count"] == 1
    assert report["summary"]["electricity_record_count"] == 1
    assert report["equipment_scope"] == ["Cutter01"]
    assert report["energy_notice"] == ""
    assert set(client.calls[0][0]) == {GAS, *ELECTRIC}


def test_task_day_excludes_cutter02_from_rows_totals_and_analysis_restore(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    start = START + timedelta(hours=8)
    cutter01 = record(
        "cutter01-task",
        equipment_id="Cutter01",
        production_time=start,
        production_end_time=start + timedelta(minutes=30),
    )
    cutter02 = record(
        "cutter02-task",
        equipment_id="Cutter02",
        production_time=start + timedelta(hours=1),
        production_end_time=start + timedelta(hours=1, minutes=30),
    )

    report = energy.get_task_day(DAY, [cutter01, cutter02])
    restored = task_energy_snapshot.validate_python(to_primitive(report))["records"]

    assert [row.task_id for row in report["records"]] == ["cutter01-task"]
    assert report["summary"]["task_count"] == 1
    assert report["source_task_count"] == 2
    assert report["excluded_task_count"] == 1
    assert [row.task_id for row in restored] == ["cutter01-task"]


def test_task_report_can_restore_typed_records_for_analysis(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    start = START + timedelta(hours=8)
    source = record(
        production_time=start,
        production_end_time=start + timedelta(minutes=30),
        work_time=Decimal("1800"),
        equipment_id="Cutter01",
    )

    report = energy.get_task_day(DAY, [source])
    restored = task_energy_snapshot.validate_python(to_primitive(report))["records"]

    assert restored[0].gas_consumption == Decimal("2")
    assert restored[0].electricity_consumption == Decimal("18")
    assert restored[0].gas_data_status == "measured"
    assert restored[0].electricity_data_status == "measured"
    assert restored[0].energy_note == report["records"][0].energy_note


def test_overlapping_tasks_are_listed_but_not_double_counted(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    start = START + timedelta(hours=8)
    rows = [
        record("one", production_time=start, production_end_time=start + timedelta(minutes=30)),
        record("two", production_time=start + timedelta(minutes=15), production_end_time=start + timedelta(minutes=45)),
    ]

    report = energy.get_task_day(DAY, rows)

    assert report["summary"]["task_count"] == 2
    assert report["summary"]["total_electricity_consumption"] is None
    assert all(row.electricity_data_status == "overlap" for row in report["records"])
    assert report["energy_notice"] == ""
    assert report["warning"] == "存在时间重叠任务，相关行未计入汇总。"


def test_force_and_expired_cache_fetch_again(tmp_path, state_database):
    energy, client = service(tmp_path, state_database)
    energy.get_day(DAY)
    energy.get_day(DAY, force=True)
    assert len(client.calls) == 2
    assert client.calls[-1][-1] is True
    energy.clock = lambda: NOW + timedelta(hours=25)
    energy.get_day(DAY)
    assert len(client.calls) == 3


def test_missing_midnight_never_uses_first_last_available_as_full_day(tmp_path, state_database):
    rows = [row for row in samples() if START + timedelta(minutes=15) <= datetime.fromisoformat(row["Mt"]) <= START + timedelta(hours=23, minutes=45)]
    energy, _ = service(tmp_path, state_database, rows=rows)
    report = energy.get_day(DAY)
    assert report["rows"][0]["gas"]["value"] is None
    assert report["rows"][-1]["gas"]["value"] is None
    assert report["summary"]["gas"]["value"] == 88
    assert report["summary"]["gas"]["status"] == "partial"
    assert report["summary"]["gas"]["valid_count"] == 22


def test_one_minute_and_fifteen_minute_sampling_are_supported(tmp_path, state_database):
    for interval in (1, 15):
        energy, _ = service(tmp_path, state_database, rows=samples(minutes=interval))
        report = energy.get_day(DAY, force=True)
        assert report["summary"]["gas"]["complete_count"] == 24
        assert report["summary"]["gas"]["value"] == 1440 / interval


def test_offset_boundaries_interpolate_and_strict_mode_keeps_missing(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database, rows=samples(offset=20))
    report = energy.get_day(DAY)
    assert report["summary"]["gas"]["value"] == 96
    assert report["summary"]["gas"]["status"] == "interpolated"
    assert report["summary"]["gas"]["estimated_count"] == 24
    energy.settings = replace(energy.settings, energy_allow_interpolation=False)
    report = energy.get_day(DAY)
    assert report["summary"]["gas"]["value"] is None


def test_missing_one_electric_meter_never_sums_remaining_two(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database, rows=[row for row in samples() if row["MfId"] != ELECTRIC[2]])
    report = energy.get_day(DAY)
    assert report["summary"]["electricity"]["value"] is None
    assert report["summary"]["gas"]["value"] == 96


def test_sample_gap_and_counter_reset_are_not_consumption(tmp_path, state_database):
    rows = samples()
    rows = [row for row in rows if not (row["MfId"] == GAS and START + timedelta(minutes=15) <= datetime.fromisoformat(row["Mt"]) <= START + timedelta(minutes=45))]
    for row in rows:
        if row["MfId"] == ELECTRIC[0] and row["Mt"] == START.replace(minute=30).isoformat():
            row["Mv"] = "0"
    energy, _ = service(tmp_path, state_database, rows=rows)
    report = energy.get_day(DAY)
    assert report["rows"][0]["gas"]["status"] == "gap"
    assert report["rows"][0]["electricity"]["status"] == "counter_reset"
    assert report["rows"][0]["electricity"]["value"] is None


def test_real_zero_is_not_missing(tmp_path, state_database, caplog):
    caplog.set_level(logging.INFO, logger='app.services.energy_period_service')
    energy, _ = service(tmp_path, state_database, rows=[{**row, "Mv": "100"} for row in samples()])
    report = energy.get_day(DAY)
    assert report["summary"]["electricity"]["value"] == 0
    assert report["summary"]["electricity"]["status"] == "measured"
    [observation] = [record for record in caplog.records if hasattr(record, 'operations_quality')]
    assert observation.levelno == logging.INFO
    assert observation.operations_quality['missing_count'] == 0


def test_current_day_ignores_unfinished_hours_and_future_dates(tmp_path, state_database):
    now = START + timedelta(hours=12, minutes=35)
    energy, client = service(tmp_path, state_database, now=now)
    report = energy.get_day(DAY)
    assert report["rows"][11]["gas"]["value"] == 4
    assert report["rows"][12]["gas"]["status"] == "pending"
    assert report["summary"]["gas"]["valid_count"] == 12
    assert report["summary"]["gas"]["status"] == "partial"
    assert client.calls[0][2] == now
    future = energy.get_day(DAY + timedelta(days=1))
    assert all(row["gas"]["status"] == "future" for row in future["rows"])
    assert len(client.calls) == 1
    month = energy.get_month("2026-08")
    assert month["elapsed_day_count"] == 18
    assert month["rows"][18]["is_future"]
    assert month["summary"]["gas"]["expected_count"] == 18


@pytest.mark.parametrize("month,length", [("2024-02", 29), ("2025-02", 28), ("2026-04", 30), ("2026-08", 31)])
def test_full_calendar_month_including_leap_year(tmp_path, state_database, month, length):
    energy, client = service(tmp_path, state_database)
    report = energy.get_month(month)
    assert len(report["rows"]) == length
    assert report["summary"]["gas"]["value"] is None
    assert not client.calls

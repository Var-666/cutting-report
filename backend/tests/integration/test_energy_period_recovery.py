from tests.runtime_factories import make_device_runtime, make_pipeline_stub
from tests.web_fixtures import embedded_app, replace_database_services
from tests.energy_period_fixtures import DAY, START, NOW, samples, service
from tests.line_fixtures import as_line_services
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
import logging
import re
from types import SimpleNamespace
from fastapi.testclient import TestClient
import pytest
from app.api.auth import require_admin
from app.modules.energy.routes import router
from app.models.domain import to_primitive
from app.modules.energy.client import EnergyApiError
from app.modules.energy.periods import EnergyPeriodService, task_energy_snapshot
from tests.energy_fixtures import record, GAS, ELECTRIC, sparse_november_readings


def test_api_failure_preserves_snapshot_but_successful_empty_read_is_missing(tmp_path, state_database, caplog):
    caplog.set_level(logging.INFO, logger='app.services.energy_period_service')
    energy, client = service(tmp_path, state_database)
    original = energy.get_day(DAY)
    client.error = EnergyApiError("能管接口连接失败")
    result = energy.get_day(DAY, force=True)
    assert result["summary"] == original["summary"]
    assert not result["sync_ok"]
    assert "上次已保存" in result["warning"]
    client.error, client.rows = None, []
    result = energy.get_day(DAY, force=True)
    assert result["sync_ok"]
    assert result["summary"]["electricity"]["value"] is None
    assert result["summary"]["gas"]["value"] is None
    assert energy.get_month("2026-08")["rows"][17]["electricity"]["value"] is None
    client.rows = samples()
    assert energy.get_day(DAY, force=True)['sync_ok']
    observations = [record for record in caplog.records if hasattr(record, 'operations_quality')]
    assert [record.operations_quality['state'] for record in observations] == [
        'verified', 'source_failed', 'missing_readings', 'verified',
    ]
    assert observations[1].levelno == logging.WARNING
    assert observations[1].operations_quality['data_as_of'] == original['updated_at']


@pytest.mark.parametrize("backfill", [False, True])
def test_partial_refresh_publishes_available_hours_and_leaves_missing_blank(tmp_path, state_database, backfill):
    # Both queries have 23 good gas hours, but the missing hour has moved.
    def omit_hour(hour):
        return [row for row in samples() if not (row["MfId"] == GAS and
            START + timedelta(hours=hour) < datetime.fromisoformat(row["Mt"]) < START + timedelta(hours=hour + 1))]
    energy, client = service(tmp_path, state_database, rows=omit_hour(1))
    original = energy.get_day(DAY)
    assert original["summary"]["gas"]["valid_count"] == 23
    client.rows = omit_hour(2)
    if backfill:
        assert energy.sync_month(DAY, force=True) == 1
        refreshed = energy.get_day(DAY)
    else:
        refreshed = energy.get_day(DAY, force=True)
    assert refreshed["sync_ok"]
    assert refreshed["rows"][1]["gas"]["status"] == "measured"
    assert refreshed["rows"][2]["gas"]["value"] is None
    assert refreshed["rows"][2]["electricity"]["value"] == 36
    assert refreshed["summary"]["gas"]["valid_count"] == 23
    assert refreshed["summary"]["electricity"]["status"] == "measured"
    assert energy.get_month("2026-08")["summary"]["gas"]["value"] == 92


def test_source_changes_do_not_reuse_old_meter_results(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    energy.get_day(DAY)
    for key, value in [
        ("energy_api_username", "another@example.test"),
        ("energy_gas_factor", "2"),
        ("energy_electricity_unit", ""),
        ("energy_report_equipment_ids", ("Cutter01-old",)),
    ]:
        other = EnergyPeriodService(replace(energy.settings, **{key: value}), energy.repository, clock=lambda: NOW)
        assert other.source_key != energy.source_key
        assert other.get_month("2026-08")["saved_day_count"] == 0


def test_month_backfill_preserves_newer_concurrent_day_snapshot(tmp_path, state_database, monkeypatch):
    energy, client = service(tmp_path, state_database)
    snapshot = to_primitive(energy.calculate_day(DAY, []))
    snapshot.update(updated_at=NOW.isoformat(), saved=True, sync_ok=True)
    fetch = client.fetch

    def fetch_after_day_write(*args, **kwargs):
        energy.repository.save_day(energy.day_source_key(DAY), snapshot)
        return fetch(*args, **kwargs)

    monkeypatch.setattr(client, 'fetch', fetch_after_day_write)
    assert energy.sync_month(DAY, force=True) == 0
    assert energy.repository.get_day(energy.day_source_key(DAY), DAY.isoformat()) == snapshot


def test_transition_preserves_history_but_revalidates_changed_days(tmp_path, state_database):
    change_day = date(2026, 9, 4)
    previous_day = change_day - timedelta(days=1)
    now = datetime(2026, 9, 5, 12)
    energy, client = service(tmp_path, state_database, now=now)
    for day in (previous_day, change_day):
        client.rows = samples(datetime.combine(day, datetime.min.time()))
        energy.get_day(day)
    old_key = energy.source_key
    original = energy.repository.get_day(old_key, change_day.isoformat())
    assert original["summary"]["gas"]["value"] == 96

    energy.settings = replace(energy.settings,
        energy_sampling_change_at="2026-09-04T00:00:00+08:00", energy_new_max_gap_seconds=180)
    assert energy.day_source_key(previous_day) == old_key
    month = energy.get_month("2026-09")
    assert month["saved_day_count"] == 1
    assert month["resync_dates"] == ["2026-09-04"]
    assert month["rows"][2]["gas"]["value"] == 96
    assert month["rows"][3]["gas"]["value"] is None

    # A network failure must not silently restore an unvalidated permissive total.
    client.error = EnergyApiError("offline")
    failed = energy.get_day(change_day)
    assert failed["summary"]["gas"]["value"] is None
    assert "新采样规则" in failed["warning"]
    client.error = None
    # Same old 15-minute samples are now gaps. The old snapshot cannot mask them.
    strict = energy.get_day(change_day, force=True)
    assert strict["rows"][0]["gas"]["status"] == "gap"
    assert strict["summary"]["gas"]["value"] is None
    assert energy.repository.get_day(old_key, change_day.isoformat()) == original

    client.rows = samples(datetime(2026, 9, 4), minutes=1)
    good = energy.get_day(change_day, force=True)
    assert good["summary"]["gas"]["valid_count"] == 24
    month = energy.get_month("2026-09")
    assert month["saved_day_count"] == 2
    assert month["resync_dates"] == []
    assert month["rows"][3]["gas"]["value"] == good["summary"]["gas"]["value"]
    assert energy.get_day(change_day)["from_cache"]
    energy.settings = replace(energy.settings, energy_new_max_gap_seconds=120)
    assert energy.get_month("2026-09")["rows"][3]["gas"]["value"] is None
    assert energy.get_month("2026-09")["rows"][2]["gas"]["value"] == 96


def test_unified_tasks_apply_transition_by_actual_task_time(tmp_path, state_database):
    start = datetime(2026, 9, 4, 8)
    energy, client = service(tmp_path, state_database, now=datetime(2026, 9, 5),
        energy_sampling_change_at="2026-09-04T00:00:00+08:00")
    client.rows = samples(start.replace(hour=0), minutes=1)
    task = record(production_time=start + timedelta(seconds=30),
                  production_end_time=start + timedelta(minutes=3, seconds=30))
    result = energy.get_task_day(date(2026, 9, 4), [task])
    assert result["records"][0].gas_consumption == 3
    assert result["records"][0].gas_data_status == "interpolated"
    client.rows = [row for row in client.rows
                   if not start < datetime.fromisoformat(row["Mt"]) < start + timedelta(minutes=4)]
    result = energy.get_task_day(date(2026, 9, 4), [task])
    assert result["records"][0].gas_consumption == 3
    assert result["records"][0].gas_data_status == "estimated"


def test_task_sparse_estimates_survive_api_serialization_restore_summary_and_analysis(tmp_path, state_database):
    from app.modules.energy.contracts import TaskEnergyReport
    from app.modules.reports.analysis.equipment import build_context
    energy, _ = service(tmp_path, state_database, rows=sparse_november_readings(),
        energy_sampling_change_at="2026-09-04")
    task = record(production_time=datetime(2026, 11, 7, 1, 14, 31),
                  production_end_time=datetime(2026, 11, 7, 1, 41, 4))
    report = to_primitive(energy.get_task_day(date(2026, 11, 7), [task]))
    assert TaskEnergyReport.model_validate(report).records[0].gas_data_status == "estimated"
    row = report["records"][0]
    assert row["gas_consumption"] == 7.975
    assert row["gas_data_status"] == "estimated"
    assert row["energy_details"]["gas"]["covered_start"] == "2026-11-07T01:15:00"
    assert report["summary"]["total_gas_consumption"] == 7.975
    assert report["summary"]["estimated_record_count"] == 1
    restored = task_energy_snapshot.validate_python(report)["records"]
    assert restored[0].gas_consumption == Decimal("7.975")
    assert restored[0].energy_details == row["energy_details"]
    assert "2026-11-07 01:15:00～2026-11-07 01:41:00" in row["energy_note"]
    context = build_context("2026-11-07", restored, equipment_summary=report["summary"], energy_units=report["units"])
    gas_fact = next(fact for fact in context["facts"] if fact["id"] == "F003")
    assert "估算 1 项" in gas_fact["source"]
    assert context["tables"][0]["rows"][0]["energy_note"] == row["energy_note"]


@pytest.mark.parametrize("missing_meter", [False, True])
def test_sparse_task_electricity_sums_estimates_only_when_all_meters_exist(tmp_path, state_database, missing_meter):
    ids = (GAS, *ELECTRIC[:-1]) if missing_meter else (GAS, *ELECTRIC)
    rows = [{**sample, "MfId": key} for key in ids for sample in sparse_november_readings()]
    energy, _ = service(tmp_path, state_database, rows=rows, energy_sampling_change_at="2026-09-04")
    task = record(production_time=datetime(2026, 11, 7, 1, 14, 31),
                  production_end_time=datetime(2026, 11, 7, 1, 41, 4))
    report = to_primitive(energy.get_task_day(date(2026, 11, 7), [task]))
    row = report["records"][0]
    assert row["gas_consumption"] == 7.975
    assert row["electricity_consumption"] == (None if missing_meter else 23.925)
    assert row["electricity_data_status"] == ("missing" if missing_meter else "estimated")
    assert report["summary"]["total_electricity_consumption"] == row["electricity_consumption"]


def test_disabled_or_missing_login_never_fetches_or_invents_data(tmp_path, state_database):
    energy, client = service(tmp_path, state_database, energy_api_enabled=False)
    result = energy.get_day(DAY)
    assert result["summary"]["gas"]["value"] is None
    assert not result["saved"]
    assert not client.calls
    energy.settings = replace(energy.settings, energy_api_enabled=True, energy_api_password="")
    assert "账号或密码" in energy.get_day(DAY)["warning"]
    assert not client.calls


@pytest.mark.parametrize("changes", [
    {"energy_report_equipment_ids": ()},
    {"energy_report_electricity_parameter_ids": ()},
    {"energy_report_electricity_parameter_ids": (ELECTRIC[0], ELECTRIC[0])},
    {"energy_gas_parameter_id": "bad"}, {"energy_report_max_gap_seconds": 0},
    {"energy_electricity_factor": "NaN"},
    {"energy_sampling_change_at": "invalid"},
    {"energy_sampling_change_at": "2026-09-04", "energy_new_max_gap_seconds": 0},
])
def test_bad_config_is_reported_without_network(tmp_path, state_database, changes):
    energy, client = service(tmp_path, state_database)
    energy.settings = replace(energy.settings, **changes)
    report = energy.get_day(DAY)
    assert not report["sync_ok"]
    assert report["configuration_error"]
    assert not client.calls


def test_empty_legacy_electricity_unit_uses_confirmed_kwh(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database, energy_electricity_unit="")
    report = energy.get_day(DAY)
    assert report["units"]["electricity"] == "kWh"
    assert report["summary"]["electricity"]["value"] == 864
    assert "不标作 kWh" not in report["notice"]


def test_snapshots_do_not_contain_credentials(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    energy.get_day(DAY)
    with energy.repository.connect() as conn:
        raw = conn.execute("SELECT report_json FROM energy_daily_snapshots").fetchone()["report_json"]
    assert energy.settings.energy_api_username not in raw
    assert energy.settings.energy_api_password not in raw
    assert "AuthId" not in raw


def test_day_month_routes_and_bad_month(tmp_path, state_database):
    energy, meter = service(tmp_path, state_database)
    app = embedded_app(energy.settings)
    start = START + timedelta(hours=8)
    query_service = SimpleNamespace(fetch_equipment_data=lambda *_args, **_kwargs: SimpleNamespace(
        records=[record(production_time=start, production_end_time=start + timedelta(minutes=30),
                        work_time=Decimal("1800"), equipment_id="Cutter01")],
        data_updated_at=start + timedelta(minutes=30),
    ))
    scheduled_ranges = []
    history = SimpleNamespace(
        schedule_range=lambda start, end: scheduled_ranges.append((start, end)),
        is_syncing_range=lambda _start, _end: True,
    )
    device = make_device_runtime(settings=energy.settings, energy_history_worker=history,
        report_provider=SimpleNamespace(snapshot_service=None),
        pipeline=make_pipeline_stub(query_service=query_service, energy_period_service=energy))
    replace_database_services(app, lines=as_line_services({'Cutter01': device}))
    app.dependency_overrides[require_admin] = lambda: {"role": "admin"}
    app.include_router(router)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "period-test"
        return await call_next(request)

    client = TestClient(app)
    result = client.get("/api/v1/energy-report/day?report_date=2026-08-18&refresh=true&device_id=Cutter01")
    assert result.status_code == 200
    assert result.json()["data"]["summary"]["gas"]["value"] == 96
    result = client.get("/api/v1/energy-report/month?report_month=2026-08&device_id=Cutter01")
    assert result.status_code == 200
    assert result.json()["data"]["saved_day_count"] == 1
    result = client.get(
        "/api/v1/energy-report/monthly-range",
        params={"device_id": "Cutter01", "start_date": "2025-09-01", "end_date": "2026-08-18"},
    )
    assert result.status_code == 200
    assert len(result.json()["data"]["rows"]) == 12
    assert result.json()["data"]["rows"][-1]["electricity"]["value"] == 864
    assert result.json()["data"]["syncing"] is True
    assert re.fullmatch(
        r"[0-9a-f]{64}", result.json()["data"]["analysis_source_version"]
    )
    assert scheduled_ranges == [(date(2025, 9, 1), date(2026, 8, 18))]
    result = client.get("/api/v1/energy-report/tasks?report_date=2026-08-18&device_id=Cutter01")
    assert result.status_code == 200
    assert result.json()["data"]["records"][0]["electricity_consumption"] == 18
    assert result.json()["data"]["summary"]["task_count"] == 1
    meter.error = EnergyApiError("能管接口连接失败")
    result = client.get("/api/v1/energy-report/tasks?report_date=2026-08-18&device_id=Cutter01")
    assert result.status_code == 200
    task_report = result.json()["data"]
    assert task_report["warning"] == "能管接口连接失败"
    assert "source_failed" not in task_report
    for value in ("2026-13", "2026-1", "0000-01", "invalid"):
        assert client.get("/api/v1/energy-report/month", params={"device_id": "Cutter01", "report_month": value}).status_code == 422
    assert client.get(
        "/api/v1/energy-report/monthly-range",
        params={"device_id": "Cutter01", "start_date": "2025-08-01", "end_date": "2026-08-18"},
    ).status_code == 422
    assert client.get("/api/v1/energy-report/day?report_date=9999-12-31&device_id=Cutter01").status_code == 422

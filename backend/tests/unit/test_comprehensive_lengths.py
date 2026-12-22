from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.config import Settings
from app.models.domain import AnalysisResult, EquipmentRecord, QueryBundle, WorkshopRecord
from app.modules.production_reports.comprehensive import prepare_report
from app.modules.reports.service import ReportService


@pytest.mark.parametrize("production", [False, True])
@pytest.mark.parametrize(("measurements", "expected"), [
    ([], (0, 0)),
    ([(None, None)], (None, None)),
    ([(None, 0)], (None, 0)),
    ([(0, None), (None, 40)], (0, 40)),
    ([(120, 0), (None, None)], (120, 0)),
    ([(-5, -6), (12, 8)], (12, 8)),
    ([(-5, -6)], (None, None)),
    ([(12, None)], (12, None)),
    ([(0, 0)], (0, 0)),
])
def test_comprehensive_partial_lengths_and_comparisons(tmp_path: Path, production, measurements, expected):
    devices = {}
    scopes = []
    for device_id in ("Cutter01", "Cutter02"):
        cfg = Settings(project_root=tmp_path, device_id=device_id, report_machine_no=device_id)
        scopes.append(dict(id=device_id, source=cfg.source_fingerprint, machine=cfg.report_machine_no, timezone=cfg.timezone))
        bundle = QueryBundle([], [], [])
        for index, (cut, groove) in enumerate(measurements if device_id == "Cutter01" else []):
            length = Decimal(cut) if cut is not None else None
            bevel = Decimal(groove) if groove is not None else None
            bundle.workshop_records.append(
                WorkshopRecord(str(index), None, None, None, None, length, bevel, Decimal(200))
            )
            bundle.equipment_records.append(EquipmentRecord(
                str(index), device_id, None, None, None, length, Decimal(200), None, None,
                production_end_time=datetime(2025, 12, 1, 10),
            ))
        source = SimpleNamespace(settings=cfg, query_service=Mock(), energy_period_service=Mock())
        # Monday, first day of the month. The three comparison periods do not overlap.
        history = QueryBundle([], [], [])
        if device_id == "Cutter01":
            for stamp in (30, 24, 1):
                key = f"prior-{stamp}"
                history.workshop_records.append(
                    WorkshopRecord(key, None, None, None, None, Decimal(20), None, Decimal(200))
                )
                history.equipment_records.append(EquipmentRecord(
                    key, device_id, None, None, None, Decimal(20), Decimal(200), None, None,
                    production_end_time=datetime(2025, 11, stamp, 10),
                ))
        source.query_service.fetch_workshop_window.side_effect = [bundle, history]
        source.energy_period_service.get_task_range.return_value = dict(
            records=[], units={"electricity": "kWh", "gas": "m³"},
            summary=dict(electricity_record_count=0, gas_record_count=0,
                         total_electricity_consumption=None, total_gas_consumption=None),
        )
        devices[device_id] = source
    job = dict(report_id="local", report_date="2025-12-01", parameters=dict(
        comprehensive_timezone="Asia/Shanghai", query_start="2025-12-01T07:00:00+08:00",
        query_end="2025-12-01T17:00:00+08:00", comprehensive_devices=scopes,
        comprehensive_welding=[], production_layout=production,
    ))
    report = prepare_report(
        job, settings=devices["Cutter01"].settings, devices=devices, analysis_service=Mock(),
        ensure_active=lambda: None, update_status=lambda *_: None,
        analyze=lambda *args, **kwargs: AnalysisResult("disabled", "", "", "", ""),
    ).report
    assert report["summary"] == dict(task_count=len(measurements), cut=expected[0], groove=expected[1],
                                     work_time=len(measurements) * 200)
    assert report["devices"][1]["task_count"] == 0
    assert report["devices"][1]["cut"] == report["devices"][1]["groove"] == 0
    columns = report["devices"][0]["comparisons"]
    assert len(columns) == 3
    for column in columns:
        assert column["totals"]["cut_length_m"] == expected[0]
        assert column["previous_totals"]["cut_length_m"] == 20
        if any(cut is None or cut < 0 for cut, _ in measurements):
            assert column["changes"]["cut_length_m"] is None
        else:
            assert column["changes"]["cut_length_m"] == f"{(expected[0] - 20) * 5:+.1f}%"
    if measurements and measurements[0][0] == -5:
        service = ReportService(devices["Cutter01"].settings)
        name = "production_comprehensive" if production else "comprehensive_report"
        html = service.environment.get_template(name + ".html.j2").render(
            report=report, echarts_source="", demo_mode=False, device_name="Cutter01", energy_connected=False,
        )
        assert 'title="原值 -5 米，未计入汇总">—</td>' in html
        assert 'title="原值 -6 米，未计入汇总">—</td>' in html

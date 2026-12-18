import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event, local

import pytest

from app.models.domain import AnalysisResult, ReportFilter, WorkshopRecord, to_primitive
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.service import QueryService
from app.modules.reports.analysis.execution import (
    AnalysisDataVersionMismatch,
)
from app.modules.reports.analysis.llm import (
    background_llm_work,
)
from app.modules.reports.analysis.service import (
    analysis_table_source_version,
    combined_analysis_source_version,
    equipment_analysis_source_version,
    leadership_analysis_source_version,
    workshop_analysis_source_version,
)
from tests.analysis_fakes import model_analysis
from tests.line_fixtures import source_client
from tests.report_analysis_fixtures import analysis_services as _services
from tests.report_analysis_fixtures import use_model_fixture


def test_same_analysis_input_uses_metadata_cache(state_database, tmp_path: Path) -> None:
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))

    first = service.analyze_leadership(report)
    second = service.analyze_leadership(report)

    assert first.cached is False
    assert second.cached is True
    assert second.generated_at == first.generated_at
    assert second.overview == first.overview
    assert first.data_version == second.data_version
    assert re.fullmatch(r"[0-9a-f]{64}\.[0-9a-f]{64}", first.data_version or "")


def test_task_detail_input_version_excludes_previous_latest_and_cached_analysis(state_database, tmp_path, monkeypatch):
    from app.modules.reports.analysis.prompts import PROMPT_VERSION
    settings, service = _services(state_database, tmp_path)
    selected = date(2026, 8, 18)
    records = QueryService(settings, client=source_client(settings)).fetch_workshop_data(
        ReportFilter(report_date=selected)).workshop_records
    calls = []
    def model(kind, context):
        calls.append(context)
        return model_analysis(kind, context)
    use_model_fixture(service, model)
    with monkeypatch.context() as previous:
        previous.setattr('app.modules.reports.analysis.service.PROMPT_VERSION', 'report-analysis-v22-full-report-tables')
        previous_result = service.analyze_workshop(selected.isoformat(), records, publish_latest=True)
        assert service.latest_default_analysis('workshop', selected) is not None
    assert PROMPT_VERSION != 'report-analysis-v22-full-report-tables'
    historical = service.latest_default_analysis('workshop', selected)
    assert historical.cached and historical.cache_note
    assert historical.generated_at == previous_result.generated_at
    assert historical.data_version == previous_result.data_version
    generated = service.analyze_workshop(selected.isoformat(), records, publish_latest=True)
    cached = service.analyze_workshop(selected.isoformat(), records)
    assert not generated.cached and cached.cached and len(calls) == 2
    assert service.latest_default_analysis('workshop', selected).data_version == generated.data_version


def test_source_versions_preserve_measurements_across_snapshots(state_database, tmp_path):
    def tasks(length):
        return [WorkshopRecord(str(i), "A", None, None, None, Decimal(length), None, Decimal(90))
                for i in range(100)]

    day = "2026-08-01"
    first, changed = tasks("1.01"), tasks("1.04")
    version = workshop_analysis_source_version(day, first)
    assert version == workshop_analysis_source_version(day, to_primitive(first[::-1]))
    assert version != workshop_analysis_source_version(day, changed)
    assert equipment_analysis_source_version({"records": to_primitive(first)}) != equipment_analysis_source_version(
        {"records": to_primitive(changed)})
    assert analysis_table_source_version([{"gas": 1.01}]) != analysis_table_source_version([{"gas": 1.04}])
    _, service = _services(state_database, tmp_path)
    with pytest.raises(AnalysisDataVersionMismatch):
        service.analyze_workshop(day, changed, expected_data_version=combined_analysis_source_version(version))


def test_visible_report_version_must_match_analysis_source(state_database, tmp_path: Path, caplog) -> None:
    caplog.set_level(logging.INFO, logger='app.services.analysis_execution')
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    primary_version = leadership_analysis_source_version(report)
    summary_version = analysis_table_source_version(report.monthly_records)
    snapshot = to_primitive(report)
    for field in ("daily_records", "monthly_records", "project_distribution"):
        snapshot[field].reverse()
    assert leadership_analysis_source_version(snapshot) == primary_version
    assert analysis_table_source_version(snapshot["monthly_records"]) == summary_version
    visible_version = combined_analysis_source_version(
        primary_version, summary_version
    )

    result = service.analyze_leadership(
        report,
        expected_data_version=visible_version,
    )

    assert result.data_version == visible_version
    with pytest.raises(AnalysisDataVersionMismatch, match="刷新当前报表"):
        service.analyze_leadership(
            report,
            expected_data_version=combined_analysis_source_version(
                primary_version, "0" * 64
            ),
        )
    mismatch, = [record for record in caplog.records
                 if getattr(record, 'operations_fields', {}).get('error_code') == 'ANALYSIS_REPORT_VERSION_CHANGED']
    assert not mismatch.operations_incident

    report_date = date(2026, 8, 18)
    records = QueryService(settings, client=source_client(settings)).fetch_report_data(
        ReportFilter(report_date=report_date)
    ).workshop_records
    workshop_version = combined_analysis_source_version(
        workshop_analysis_source_version(report_date.isoformat(), records)
    )
    workshop_result = service.analyze_workshop(
        report_date.isoformat(),
        records,
        expected_data_version=workshop_version,
    )
    assert workshop_result.data_version == workshop_version

    equipment_primary = "1" * 64
    energy_summary = [{"report_date": "2026-08", "task_count": 1}]
    equipment_version = combined_analysis_source_version(
        equipment_primary,
        analysis_table_source_version(energy_summary),
    )
    equipment_result = service.analyze_equipment(
        report_date.isoformat(),
        [],
        energy_summary_rows=energy_summary,
        source_data_version=equipment_primary,
        expected_data_version=equipment_version,
    )
    assert equipment_result.data_version == equipment_version
    with pytest.raises(AnalysisDataVersionMismatch, match="刷新当前报表"):
        service.analyze_equipment(
            report_date.isoformat(),
            [],
            energy_summary_rows=[{"report_date": "2026-08", "task_count": 2}],
            source_data_version=equipment_primary,
            expected_data_version=equipment_version,
        )


def test_delayed_cache_write_cannot_replace_a_newer_completed_analysis(state_database, tmp_path, monkeypatch):
    _, service = _services(state_database, tmp_path)
    now = datetime(2026, 10, 19, 8, tzinfo=service.timezone)
    time_for_request = local()
    waiting, release = Event(), Event()
    calls = []

    class Clock:
        @staticmethod
        def now(_timezone):
            return time_for_request.timestamp

    def model(*args):
        number = len(calls) + 1
        calls.append(number)
        if number == 1:
            waiting.set()
            assert release.wait(3)
        return AnalysisResult(status='success', mode='model', overview=f'第{number}次分析',
                              features='特征', alerts='关注', suggestions='建议')

    def analyze(force, timestamp):
        time_for_request.timestamp = timestamp
        with background_llm_work():
            return service.analyze_workshop('2026-10-19', [], force=force)

    monkeypatch.setattr('app.modules.reports.analysis.service.datetime', Clock)
    use_model_fixture(service, model)
    with ThreadPoolExecutor(max_workers=2) as executor:
        old = executor.submit(analyze, True, now)
        try:
            assert waiting.wait(1)
            now += timedelta(seconds=1)
            newer = executor.submit(analyze, True, now).result(timeout=2)
        finally:
            release.set()
        old.result(timeout=2)
    cached = analyze(False, now)
    assert cached.generated_at == newer.generated_at
    assert cached.overview == newer.overview
    assert len(calls) == 2, 'both periodic calls must run while subsequent reads reuse the newest completed result'


def test_force_refresh_replaces_same_version_cache(state_database, tmp_path: Path, monkeypatch) -> None:
    settings, service = _services(state_database, tmp_path)
    report = LeadershipReportService(settings, client=source_client(settings)).fetch(date(2026, 8, 1))
    now = datetime(2026, 8, 1, 8, tzinfo=service.timezone)

    class Clock:
        @staticmethod
        def now(_timezone):
            return now

    monkeypatch.setattr('app.modules.reports.analysis.service.datetime', Clock)

    first = service.analyze_leadership(report)
    now += timedelta(seconds=1)
    forced = service.analyze_leadership(report, force=True)
    now += timedelta(seconds=1)
    cached = service.analyze_leadership(report)

    assert forced.cached is False
    assert forced.data_version == first.data_version
    assert cached.cached is True
    assert cached.data_version == forced.data_version
    assert cached.generated_at == forced.generated_at

    with state_database.connect() as connection:
        columns = {row["column_name"] for row in connection.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='app_state' AND table_name='report_analyses'")}
        rows = connection.execute(
            "SELECT data_version FROM report_analyses WHERE report_type = 'leadership'"
        ).fetchall()
    assert "data_version" in columns
    assert rows == [{"data_version":forced.data_version}]
    assert service.metadata.get_analysis_source_version(
        report_type="leadership",
        report_date="2026-08",
    ) == {
        "data_version": forced.data_version,
        # Source checks publish their own time, even when the model result is cached.
        "updated_at": now.isoformat(timespec="seconds"),
    }

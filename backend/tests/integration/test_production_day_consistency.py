from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.modules.cutting.workshop import _workshop_trend
from tests.cutting_sql_fixtures import cutting_query_service, detail_records
from tests.line_fixtures import cutting_settings, source_client
settings = cutting_settings()
from app.modules.cutting.confirmations import ConfirmationRepository
from app.database.users import UserRepository
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.models.domain import QueryBundle, ReportFilter, SummaryBaseRecord, WorkshopRecord, to_primitive
from app.modules.cutting.service import QueryService
from app.modules.cutting.range_reports import RangeReportService
from app.modules.reports.analysis.service import workshop_analysis_source_version


DAY = date(2026, 9, 30)
START = datetime(2026, 9, 29, 23, 30)
END = datetime(2026, 9, 30, 1)


@pytest.mark.parametrize('source', ['summary_base', 'workshop', 'equipment', 'leadership_report',
    'leadership_projects', 'equipment_month_work_time', 'list_projects', 'list_ships', 'latest_production_date'])
def test_source_queries_assign_cross_day_and_cross_month_tasks_to_completion_day(source):
    rows = [
        ('midnight', '2026-09-29', '2026-09-29 23:30:00', '2026-09-30 01:00:00'),
        ('month-end', '2026-09-30', '2026-09-30 23:30:00', '2026-10-01 00:00:00'),
        ('year-end', '2026-12-31', '2026-12-31 23:30:00', '2027-01-01 00:30:00'),
        ('conflicting-op-date', '2026-10-02', '2026-09-30 23:30:00', '2026-10-01 00:30:00'),
        ('no-end', '2026-09-30', '2026-09-30 10:00:00', None),
        ('invalid-end', '2026-09-30', '2026-09-30 10:00:00', 'invalid'),
        ('blank-end', '2026-09-30', '2026-09-30 10:00:00', '   '),
    ]
    service = cutting_query_service([(*row, row[0], None) for row in rows])
    expected = {
        date(2026, 9, 30): ['midnight'],
        date(2026, 10, 1): ['conflicting-op-date', 'month-end'],
        date(2027, 1, 1): ['year-end'],
    }
    if source == 'latest_production_date':
        for row, day in zip(rows, [DAY, date(2026, 10, 1), date(2027, 1, 1), date(2026, 10, 1),
                                    None, None, None], strict=True):
            single = cutting_query_service([(*row, row[0], None)])
            assert single.latest_production_date(date(2027, 1, 1)) == day
        assert service.latest_production_date(date(2026, 10, 31)) == date(2026, 10, 1)
        return

    for day in [date(2026, 9, 29), *expected, date(2026, 10, 2), date(2026, 12, 31)]:
        ids = expected.get(day, [])
        filters = ReportFilter(report_date=day)
        bounds = (day, filters.end_exclusive)
        if source in ('summary_base', 'workshop', 'equipment'):
            records = detail_records(service, source, filters)
            assert sorted((r.task_id, r.production_date) for r in records) == [(key, day) for key in ids]
        elif source in ('list_projects', 'list_ships'):
            assert getattr(service, source)(filters) == ids
        elif source == 'equipment_month_work_time':
            metrics = service.fetch_equipment_range_metrics(*bounds)
            assert {key: value['task_count'] for key, value in metrics.items()} == (
                {day.isoformat(): len(ids)} if ids else {}
            )
        else:
            if source == 'leadership_report':
                daily, projects = service.repository.leadership_result_sets(*bounds)
                assert [(r['period_start'], r['task_count']) for r in daily] == (
                    [(day.isoformat(), len(ids))] if ids else []
                )
            else:
                projects = service.repository.report_rows('leadership_projects.sql', bounds)
            assert sorted((r['project_name'], r['task_count']) for r in projects) == [(key, 1) for key in ids]


def source_row():
    return dict(task_id="night-shift", project_code="P", ship_no="P", segment_name="S", program_no="N",
                equipment_id="Cutter01", cut_length=Decimal("10"), groove_length=Decimal("1"),
                work_time=Decimal("5400"), production_date=DAY, production_time=START,
                production_end_time=END, source_updated_at=END)


def workshop_record(**changes):
    return WorkshopRecord(task_id="night-shift", project_code="P", ship_no="P", segment_name="S",
                          program_no="N", cut_length=Decimal("10"), groove_length=Decimal("1"),
                          work_time=Decimal("5400"), production_time=START, production_date=DAY, **changes)


@pytest.mark.parametrize("date_value", [DAY, DAY.isoformat(), datetime(2026, 9, 30)])
def test_sqlserver_mapping_retains_business_day_for_all_report_paths(date_value):
    service = QueryService(replace(settings, data_source_mode="sqlserver", report_data_cache_seconds=0), client=source_client(replace(settings, data_source_mode="sqlserver", report_data_cache_seconds=0)))
    row = {**source_row(), "production_date": date_value}
    queries = []

    def fetch(query, parameters):
        queries.append(query)
        return [row]

    service.repository.client = SimpleNamespace(fetch_all=fetch)
    filters = ReportFilter(report_date=DAY)
    bundles = [service.fetch_report_data(filters), service.fetch_summary_data(filters), service.fetch_workshop_data(filters)]
    records = [record for bundle in bundles for group in
               (bundle.summary_records, bundle.workshop_records, bundle.equipment_records) for record in group]
    equipment = service.fetch_equipment_data(filters).records
    records += equipment
    assert len(queries) == len(records) == 6
    assert all(record.production_date == DAY for record in records)
    assert all(record.production_time == START for record in records)
    assert equipment[0].production_end_time == END


def test_leadership_daily_totals_and_workshop_trend_use_business_day_without_start_time():
    records = [SummaryBaseRecord(**{key: value for key, value in source_row().items()
               if key not in {"equipment_id", "production_end_time"}})]
    records.append(replace(records[0], task_id="date-only", production_time=None))
    service = RangeReportService(settings,
        SimpleNamespace(fetch_summary_data=lambda _, **kwargs: QueryBundle(records, [], [])), object(), object())
    report = service.leadership(DAY, DAY)
    assert report.current_month_total.task_count == 2
    assert len(report.daily_records) == 1
    assert report.daily_records[0].period_start == DAY
    assert report.daily_records[0].task_count == 2
    assert report.monthly_records[0].period_start == DAY.replace(day=1)
    trend = _workshop_trend([workshop_record(), replace(workshop_record(), task_id="date-only", production_time=None)])
    assert trend[0]["report_date"] == DAY.isoformat()
    assert trend[0]["task_count"] == 2


def test_equipment_daily_rows_keep_cross_day_task_in_selected_day():
    query = QueryService(replace(settings, data_source_mode="sqlserver", report_data_cache_seconds=0), client=source_client(replace(settings, data_source_mode="sqlserver", report_data_cache_seconds=0)))
    query.repository.client = SimpleNamespace(fetch_all=lambda *args: [source_row()])
    source = query.fetch_equipment_data(ReportFilter(report_date=DAY))
    energy = SimpleNamespace(get_task_range=lambda *args, **kwargs: {
        "records": to_primitive(source.records), "summary": {"energy_data_mode": "missing", "total_work_time": 5400},
        "units": {}, "equipment_scope": ["Cutter01"],
    })
    service = RangeReportService(settings, SimpleNamespace(fetch_equipment_data=lambda *args, **kwargs: source), object(), energy)
    result = service.equipment(DAY, DAY)
    assert result["period_report"]["rows"][0]["report_date"] == DAY.isoformat()
    assert result["period_report"]["rows"][0]["task_count"] == 1
    assert result["period_report"]["total_task_count"] == 1


def test_workshop_export_retains_completion_day_alongside_actual_start_time():
    from app.modules.reports.generation.workshop import _workshop_bundle
    bundle = _workshop_bundle([workshop_record()], END)
    assert bundle.summary_records[0].production_date == DAY
    assert bundle.summary_records[0].production_time == START


def test_daily_snapshot_restart_and_legacy_migration_preserve_business_date_and_confirmation(state_database, tmp_path):
    repository = WorkshopReportRepository(state_database, scope_machine_no='Cutter01')
    confirmations = ConfirmationRepository(state_database, scope_machine_no='Cutter01')
    users = UserRepository(state_database)
    user = users.bootstrap_admin(username="admin", display_name="admin", password="test-password", now=END.isoformat())
    report = repository.create_daily_report(report_date=DAY.isoformat(), source_mode="sqlserver",
        records=[workshop_record()], user=user, now=END.isoformat())
    confirmations.confirm_task(task_id="night-shift", report_id=report["report_id"], user=user, now=END.isoformat())
    # Older snapshots have no date column value. The parent report's selected
    # business day is authoritative, even when the task started the night before.
    with repository.connect() as connection:
        connection.execute("UPDATE workshop_report_items SET production_date = NULL")
    restarted = WorkshopReportRepository(repository.database, scope_machine_no='Cutter01')
    state, records = restarted.get_daily_report_records(DAY.isoformat())
    assert records[0].production_date == DAY
    assert records[0].production_time == START
    assert records[0].confirmed_by == user["display_name"]
    assert state["confirmed_count"] == 1
    assert _workshop_trend(records)[0]["report_date"] == DAY.isoformat()


def test_business_date_correction_invalidates_analysis_version():
    record = workshop_record()
    assert workshop_analysis_source_version(DAY.isoformat(), [record]) != workshop_analysis_source_version(
        DAY.isoformat(), [replace(record, production_date=date(2026, 9, 29))])

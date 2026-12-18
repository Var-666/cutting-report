from tests.welding_mysql_integration_fixtures import weld_mysql as weld_mysql
from tests.postgres_fixtures import state_settings
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from dataclasses import replace
from psycopg import OperationalError
from tests.postgres_fixtures import reject_write
import pytest

from tests.verified_role_fixtures import build_domain_runtime
from app.modules.cutting.leadership import LeadershipReportService
from app.modules.cutting.reports import CuttingReportProvider
from app.modules.reports.provider import report_provider, report_providers
from app.modules.reports.snapshots import ReportSnapshotService
from app.modules.reports.snapshot_repository import ReportKey, ReportSnapshot, ReportSnapshotRepository, fingerprint
from app.modules.energy.client import EnergyApiError
from app.modules.cutting.range_reports import RangeReportService
from app.worker import WorkerProcess
from app.scheduler import SchedulerProcess
from tests.line_fixtures import cutting_settings
from tests.energy_fixtures import record
from app.modules.cutting.service import EquipmentQueryResult
from tests.energy_period_fixtures import DAY, START, service


def test_cutting_provider_preserves_month_summary_detail_and_business_refresh_contract(tmp_path):
    service = LeadershipReportService(cutting_settings(project_root=tmp_path, data_source_mode='demo'))
    provider = CuttingReportProvider(service)
    query = {'report_month': '2026-10-01'}
    result = provider.fetch_summary('leadership', query, requested_at=1)
    assert provider.source_identity() == service.source_identity()
    assert result.payload.report_month == date(2026, 10, 1)
    assert provider.fetch_detail('leadership', query) == result.payload.daily_records
    assert provider.refresh_plan() == []


@pytest.mark.parametrize('report_types, changed_days', [
    (('leadership', 'leadership-range'), ()),
    (('equipment', 'energy:day', 'energy:tasks', 'energy:range', 'energy:month', 'energy:monthly-range'),
     (date(2026, 10, 8), date(2026, 10, 12))),
])
def test_cutting_snapshot_updates_expire_the_warm_cache_after_storage_succeeds(tmp_path, postgres_state, report_types, changed_days):
    settings = cutting_settings(project_root=tmp_path, data_source_mode='demo', report_data_cache_seconds=60)
    leadership = LeadershipReportService(settings)
    energy = SimpleNamespace()
    repository = ReportSnapshotRepository(postgres_state[0])
    provider = CuttingReportProvider(leadership, pipeline=SimpleNamespace(energy_period_service=energy), snapshots=repository)
    reader = ReportSnapshotService(settings, repository)
    source = provider.source_identity()
    selected = ReportKey(settings.device_id, report_types[0], '2026-10-01', '2026-10-31', {}, source)
    now = datetime.now(timezone.utc)
    payload = {'count': 3}
    saved = ReportSnapshot(selected, payload, fingerprint(payload), now, now, now + timedelta(minutes=5))
    affected = [replace(selected, report_type=kind) for kind in report_types]
    unaffected = [replace(selected, line_id='other'), replace(selected, source_fingerprint='other'),
                  replace(selected, report_type='unrelated')]
    if changed_days:
        for day in ('2026-10-08', '2026-10-12'):
            affected.append(replace(selected, period_start=day, period_end=day))
        for day in ('2026-10-07', '2026-10-13'):
            unaffected.append(replace(selected, period_start=day, period_end=day))
    for key in affected + unaffected:
        repository.save(replace(saved, key=key))
    assert reader.read(selected, lambda: pytest.fail('fresh snapshot')).payload == payload

    on_saved = energy.on_snapshot_saved if changed_days else leadership.on_snapshot_saved
    with reject_write(postgres_state, 'report_snapshots'), pytest.raises(OperationalError):
        on_saved(*changed_days)
    assert reader.read(selected, lambda: pytest.fail('snapshot remains fresh')).meta['source'] == 'cache'
    assert all(repository.get(key).expires_at == saved.expires_at for key in affected)
    on_saved(*changed_days)
    assert all(repository.get(key).expires_at < now for key in affected)
    assert all(repository.get(key).expires_at == saved.expires_at for key in unaffected)
    refreshed = reader.read(selected, lambda: {'count': 4})
    assert refreshed.payload == {'count': 4}
    assert refreshed.meta['source'] == 'database'


@pytest.mark.parametrize('report_type', ['energy:tasks', 'energy:range'])
@pytest.mark.parametrize('overlap_seconds,conflict', [(60, False), (61, True)])
def test_task_energy_snapshots_save_overlap_warnings_and_preserve_last_result_on_source_failure(
    report_type, overlap_seconds, conflict, tmp_path, state_database,
):
    energy, meter = service(tmp_path, state_database, project_root=tmp_path)
    start = START + timedelta(hours=8)
    rows = [record('valid', production_time=start, production_end_time=start + timedelta(minutes=30))]
    query_service = SimpleNamespace(
        ship_names=None,
        fetch_equipment_data=lambda *args, **kwargs: EquipmentQueryResult(records=rows, data_updated_at=start),
    )
    pipeline = SimpleNamespace(
        query_service=query_service,
        energy_period_service=energy,
        range_service=RangeReportService(energy.settings, query_service, None, energy),
    )
    provider = CuttingReportProvider(LeadershipReportService(energy.settings), pipeline=pipeline,
                                     snapshots=ReportSnapshotRepository(state_database))
    query = {'start': DAY, 'end': DAY}

    provider.refresh_summary(report_type, query)
    initial = provider.fetch_summary(report_type, query)
    boundary = start + timedelta(hours=2)
    rows.extend([
        record('overlap-1', production_time=start + timedelta(hours=1), production_end_time=boundary),
        record('overlap-2', production_time=boundary - timedelta(seconds=overlap_seconds),
               production_end_time=start + timedelta(hours=3)),
    ])
    provider.refresh_summary(report_type, query)
    updated = provider.fetch_summary(report_type, query)
    task_report = updated.payload.get('task_report', updated.payload)
    assert updated.meta['data_version'] != initial.meta['data_version']
    assert not updated.meta['refresh_failed']
    assert bool(task_report['warning']) == conflict
    expected_total = 18 if conflict else 90.6
    assert task_report['summary']['total_electricity_consumption'] == pytest.approx(expected_total)
    if report_type == 'energy:range':
        assert updated.payload['period_report']['summary']['electricity']['value'] == pytest.approx(expected_total)
    assert {row['task_id']: row['electricity_data_status'] for row in task_report['records']} == {
        'valid': 'measured',
        'overlap-1': 'overlap' if conflict else 'measured',
        'overlap-2': 'overlap' if conflict else 'interpolated',
    }

    meter.error = EnergyApiError('能管接口连接失败')
    with pytest.raises(ConnectionError, match='能耗取数失败'):
        provider.refresh_summary(report_type, query)
    retained = provider.fetch_summary(report_type, query)
    assert retained.meta['data_version'] == updated.meta['data_version']
    assert retained.payload == updated.payload


def test_worker_dispatches_instance_provider_without_a_global_welding_field(postgres_state, tmp_path, weld_mysql):
    import json
    from app.modules.welding.models import WeldingQuery
    cfg = replace(weld_mysql.settings, project_root=tmp_path)
    runtime = build_domain_runtime(state_settings(cfg,postgres_state), role='worker')
    context = runtime.database_runtime.current_context
    provider = context.lines['welding'].report_provider
    plan = provider.refresh_plan()
    payload = next(item for item, _ in plan if item['report_type'] == 'dashboard')
    key = provider._snapshot_key(WeldingQuery.model_validate(payload['query']), 'dashboard')
    assert report_provider(context, 'welding') is provider
    process = WorkerProcess(runtime)
    try:
        scheduler = SchedulerProcess(runtime)
        with scheduler.runtime.configuration_runtime.operation():
            scheduler._schedule()
        with scheduler.runtime.configuration_runtime.operation():
            scheduler._schedule()
        with runtime.coordination.connect() as connection:
            tasks = connection.execute(
                "SELECT * FROM background_tasks WHERE kind='report_snapshot_refresh' AND device_id='welding'"
            ).fetchall()
        assert len(tasks) == len(plan)
        selected, = [row for row in tasks if json.loads(row['payload']) == payload]
        task = {**selected, 'payload': payload}
        with process.runtime.configuration_runtime.operation():
            process._handle(task)
        saved = provider.snapshot_service.repository.get(key)
        assert saved and saved.refreshed_at.timestamp() >= task['created_at']
        with pytest.raises(RuntimeError, match='来源'):
            with process.runtime.configuration_runtime.operation():
                process._handle({**task, 'payload': {**payload, 'source_fingerprint': 'old-source'}})
        assert provider.snapshot_service.repository.get(key).refreshed_at == saved.refreshed_at
    finally:
        process.stop()

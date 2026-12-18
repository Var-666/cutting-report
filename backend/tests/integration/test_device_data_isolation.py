from tests.runtime_factories import make_device_runtime
from app.modules.reports.generation.common import cutting_report_identity
from app.modules.cutting.service import QueryService
from tests.line_fixtures import source_client
from tests.line_fixtures import source_client
from tests.line_fixtures import runtime_line
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import pytest
from tests.line_fixtures import cutting_settings, line_settings
from app.modules.alarms.repository import AlarmRepository
from app.modules.alarms.source import SqlServerAlarmSource
from app.modules.automation.repository import AutomationRepository
from app.modules.cutting.leadership_snapshots import LeadershipMonthSnapshot, LeadershipSnapshotRepository
from app.modules.reports.repository import MetadataRepository
from app.modules.cutting.confirmations import ConfirmationRepository
from app.modules.cutting.workshop_errors import ConfirmationNotFoundError
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.models.domain import LeadershipPeriodRecord
from app.modules.automation.schedules import AutomationService
from app.modules.reports.custom import CustomReportService
from app.modules.cutting.pipeline import ReportPipeline
from app.modules.energy.periods import EnergyPeriodService
from app.modules.energy.tasks import EquipmentEnergyService
from app.modules.energy.repository import EnergyReportRepository
from app.workers.report_worker import ReportWorker
from tests.energy_fixtures import MeterStub, record


from tests.multi_device_fixtures import DAY
from tests.multi_device_fixtures import NOW
from tests.multi_device_fixtures import STAMP
from tests.multi_device_fixtures import alarm_event
from tests.multi_device_fixtures import database as database
from tests.multi_device_fixtures import workshop_record


def test_cutter02_uses_shared_connection_but_cannot_inherit_any_cutter01_meter(tmp_path):
    base = cutting_settings(project_root=tmp_path, data_source_mode='sqlserver', energy_api_enabled=True)
    cfg = line_settings(base, 'Cutter02')
    assert cfg.production_data_source == base.production_data_source
    assert (cfg.device_id, cfg.device_name, cfg.report_machine_no) == ('Cutter02', '30KW切割机', 'Cutter02')
    assert cfg.alarm_monitor_start_at == '2026-10-12 00:00:00'
    assert cfg.alarm_monitor_machine_nos == ('Cutter02',)
    assert not cfg.energy_connected and not cfg.energy_api_enabled
    assert cfg.energy_gas_parameter_id == ''
    assert cfg.energy_report_electricity_parameter_ids == cfg.energy_equipment_ids == cfg.energy_electricity_parameter_ids == ()
    assert cfg.energy_report_equipment_ids == ('Cutter02',)
    assert base.energy_report_equipment_ids == ('Cutter01',)
    with pytest.raises(ValueError, match='产线未登记'):
        line_settings(base, 'missing')


def test_two_devices_can_keep_same_day_snapshots_confirmations_and_corrections_separate(database):
    db, admin = database
    one = WorkshopReportRepository(db, scope_machine_no='Cutter01')
    two = WorkshopReportRepository(db, scope_machine_no='Cutter02')
    one_confirmations = ConfirmationRepository(db, scope_machine_no='Cutter01')
    two_confirmations = ConfirmationRepository(db, scope_machine_no='Cutter02')
    saved = []
    for repository, confirmations, task in ((one, one_confirmations, 'task-1'), (two, two_confirmations, 'task-2')):
        report = repository.sync_daily_report(report_date=DAY, source_mode='sqlserver', records=[workshop_record(task)],
                                              user=admin, now=STAMP, scope_machine_no=repository.scope_machine_no)
        confirmations.confirm_task(task_id=task, user=admin, report_id=report['report_id'], now=STAMP)
        saved.append(report)
    assert saved[0]['report_id'] != saved[1]['report_id']
    assert [row.task_id for row in one.get_daily_report_records(DAY)[1]] == ['task-1']
    assert [row.task_id for row in two.get_daily_report_records(DAY)[1]] == ['task-2']
    assert two_confirmations.get_confirmations(['task-1', 'task-2']).keys() == {'task-2'}
    assert [row['task_id'] for row in two_confirmations.list_confirmation_audits()] == ['task-2']
    with pytest.raises(ConfirmationNotFoundError):
        one_confirmations.correct_confirmation(task_id='task-2', admin=admin, reason='不能跨设备更正', now=STAMP)
    with pytest.raises(ConfirmationNotFoundError):
        one_confirmations.revoke_confirmation(task_id='task-2', user=admin, reason='不能跨设备撤销', now=STAMP)
    one_confirmations.confirm_task(task_id='task-2', user=admin, now=STAMP)
    assert one_confirmations.get_confirmations(['task-2'])['task-2']['scope_machine_no'] == 'Cutter01'
    two_confirmations.revoke_confirmation(task_id='task-2', user=admin, reason='本人撤销', now=STAMP)
    assert one_confirmations.get_confirmations(['task-1'])['task-1']['worker_id'] == admin['user_id']


def test_upgrade_preserves_legacy_snapshot_children_and_confirmations(database):
    db, admin = database
    legacy = WorkshopReportRepository(db, scope_machine_no='Cutter01')
    report = legacy.create_daily_report(report_date=DAY, source_mode='sqlserver', records=[workshop_record('old')],
                                        user=admin, now=STAMP, scope_machine_no=None)
    ConfirmationRepository(db, scope_machine_no='Cutter01').confirm_task(task_id='old', report_id=report['report_id'], user=admin, now=STAMP)
    one = WorkshopReportRepository(db, scope_machine_no='Cutter01')
    two = WorkshopReportRepository(db, scope_machine_no='Cutter02')
    assert one.get_daily_report(DAY)['report_id'] == report['report_id']
    assert one.get_daily_report_records(DAY)[1][0].confirmed_by_id == admin['user_id']
    two.sync_daily_report(report_date=DAY, source_mode='sqlserver', records=[workshop_record('new')],
                          user=admin, now=STAMP, scope_machine_no='Cutter02')
    with db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) AS n FROM workshop_report_items').fetchone()['n'] == 2


def test_analysis_versions_and_report_history_do_not_overwrite_other_device(database):
    db, _ = database
    one, two = (MetadataRepository(db, device_id=key) for key in ('Cutter01', 'Cutter02'))
    for repo, version in [(one, 'one'), (two, 'two')]:
        repo.save_analysis_source_version(report_type='equipment', report_date=DAY, data_version=version, updated_at=STAMP)
        repo.create_job(report_id=version, report_date=DAY, project_code=None, ship_no=None, request_id=version, created_at=STAMP)
    assert one.get_analysis_source_version(report_type='equipment', report_date=DAY)['data_version'] == 'one'
    assert two.get_analysis_source_version(report_type='equipment', report_date=DAY)['data_version'] == 'two'
    assert one.get_job('two') is None and two.get_job('one') is None
    assert [job['report_id'] for job in two.list_reports(page=1, page_size=10)[0]] == ['two']
    assert MetadataRepository(db).claim_next_job(STAMP)['device_id'] in {'Cutter01', 'Cutter02'}


def test_month_snapshots_with_same_month_are_kept_for_both_devices(database):
    db, _ = database
    repo = LeadershipSnapshotRepository(db)
    month = date(2026, 10, 1)
    def snapshot(source, count):
        total = LeadershipPeriodRecord(period_start=month, task_count=count, cut_length_m=Decimal('1'),
                                       groove_length_m=Decimal('0'), work_time_seconds=60)
        return LeadershipMonthSnapshot(month, [total], [], total, NOW, NOW, NOW + timedelta(days=1), 0, source, 1)
    repo.upsert_many([snapshot('Cutter01-fingerprint', 1), snapshot('Cutter02-fingerprint', 2)])
    assert repo.get(month, source_fingerprint='Cutter01-fingerprint', snapshot_version=1).total.task_count == 1
    assert repo.get(month, source_fingerprint='Cutter02-fingerprint', snapshot_version=1).total.task_count == 2


def test_alarm_cursors_leases_recovery_and_page_totals_are_device_scoped(database):
    db, _ = database
    one = AlarmRepository(db, machine_no='Cutter01', source_name='cutting-production:Cutter01')
    two = AlarmRepository(db, machine_no='Cutter02', source_name='cutting-production:Cutter02')
    for repo, key, owner in [(one, 100, 'owner-1'), (two, 200, 'owner-2')]:
        repo.initialize()
        assert repo.try_acquire_lease(owner, NOW)
        repo.configure_monitoring_window('2026-10-12 00:00:00', lease_owner=owner, lease_now=NOW)
        repo.ingest([alarm_event(key, repo.machine_no), alarm_event(999, 'Other')], now=NOW,
                    cursor=key, debounce_minutes=10, lease_owner=owner, lease_now=NOW)
        incident = repo.reports.list_unreported_incidents()[0]
        repo.reports.reserve_report(proposed_report_id=owner, emission_key=owner, machine_no=repo.machine_no,
                            incident_ids=[incident['incident_id']], now=STAMP, lease_owner=owner, lease_now=NOW)
    assert one.get_cursor() == 100 and two.get_cursor() == 200
    assert one.list_open_source_ids() == [100] and two.list_open_source_ids() == [200]
    assert two.reports.get_report('owner-1') is None
    assert len(two.reports.list_reports()) == two.reports.page_reports(monitor_start_at=DAY, page=1, page_size=10)['total'] == 1
    page = two.page_incidents(monitor_start_at=DAY, status=None, severity=None, page=1, page_size=10)
    assert page['all_total'] == page['open_count'] == page['severity_counts']['high'] == 1
    assert page['items'][0]['machine_no'] == 'Cutter02'
    assert two.reports.recover_interrupted_reports('owner-2', NOW) == 0
    assert one.reports.get_report('owner-1')['status'] == 'generating'
    one.release_lease('owner-1')
    assert one.try_acquire_lease('recovery', NOW)
    assert one.reports.recover_interrupted_reports('recovery', NOW) == 1
    assert two.reports.get_report('owner-2')['status'] == 'generating'


def test_alarm_source_always_filters_cutter02_and_its_confirmed_start_time():
    calls = []
    client = SimpleNamespace(fetch_all=lambda sql, params: calls.append((sql, params)) or [])
    source = SqlServerAlarmSource(line_settings(cutting_settings(), 'Cutter02'), client)
    source.fetch_new(0, 1000, 500)
    sql, params = calls[0]
    assert 'START_TIME' in sql and 'MACHINE_NO' in sql
    assert params == (0, 1000, '2026-10-12 00:00:00', 'Cutter02')


def test_disconnected_energy_retains_cutter02_tasks_and_never_calls_meters(tmp_path, state_database):
    cfg = line_settings(cutting_settings(project_root=tmp_path, energy_api_enabled=True), 'Cutter02')
    repo = EnergyReportRepository(state_database)
    client = MeterStub()
    service = EnergyPeriodService(cfg, repo, client=client, clock=lambda: NOW)
    task = record('cutter02-task', equipment_id='Cutter02')
    report = service.get_task_day(NOW.date(), [task, record('wrong-device')])
    assert [row.task_id for row in report['records']] == ['cutter02-task']
    assert report['summary']['task_count'] == 1
    assert report['records'][0].gas_consumption is None
    assert report['summary']['total_electricity_consumption'] is None
    assert report['configuration_error'] == '暂未接入' and report['energy_connected'] is False
    assert service.get_day(NOW.date())['summary']['gas']['value'] is None
    legacy = EquipmentEnergyService(replace(cfg, data_source_mode='demo'), client=client).enrich([task])
    assert legacy.records[0].gas_consumption is None
    assert not client.calls


def test_custom_sql_cannot_silently_use_cutter01_scope_or_override_device_parameter():
    service = CustomReportService(line_settings(cutting_settings(), 'Cutter02'), client=source_client(line_settings(cutting_settings(), 'Cutter02')))
    arguments = dict(report_date=NOW.date(), period_type='day', project_code=None,
                     ship_no=None, parameters={'machine_no': 'Cutter01'})
    with pytest.raises(ValueError, match=':machine_no'):
        service._compile('SELECT TASK_ID FROM dbo.task', **arguments)
    sql, values = service._compile('SELECT TASK_ID FROM dbo.task WHERE MACHINE_NO = :machine_no', **arguments)
    assert 'MACHINE_NO = ?' in sql and values == ('Cutter02',)


def test_cutter02_export_explains_disconnected_energy_even_without_tasks(tmp_path, state_database):
    cfg = line_settings(cutting_settings(project_root=tmp_path, data_source_mode='demo',
                                       llm_enabled=True), 'Cutter02')
    cfg.ensure_runtime_dirs()
    cfg.echarts_vendor_path.parent.mkdir(exist_ok=True)
    cfg.echarts_vendor_path.write_text('window.echarts = {};')
    metadata = MetadataRepository(state_database, device_id='Cutter02')
    pipeline = ReportPipeline(cfg, metadata, query_service=QueryService(cfg, client=source_client(cfg)))
    from tests.analysis_fakes import model_analysis

    pipeline.analysis_service.llm.analyze_context = model_analysis
    metadata.create_job(report_id='cutter02-export', report_date=DAY, project_code=None, ship_no=None,
                        parameters={'source_fingerprint': cutting_report_identity(cfg)},
                        request_id='export', created_at=STAMP, report_type='equipment')
    pipeline.run(metadata.claim_next_job(STAMP))
    completed = metadata.get_job('cutter02-export')
    assert completed['status'] == 'completed'
    html = (cfg.reports_dir / completed['relative_path']).read_text()
    assert '30KW切割机' in html and '能耗暂未接入' in html
    assert '30KW切割机' in completed['filename']


def test_schedule_run_and_queue_keep_fixed_device_even_after_schedule_edit(database):
    db, admin = database
    automation = AutomationRepository(db)
    data = {'name': 'Cutter02 日报', 'device_id': 'Cutter02', 'report_type': 'equipment', 'frequency': 'daily',
            'run_time': '18:00', 'report_period': 'previous_day', 'recipients': ['manager@example.test'],
            'subject_template': '{report_name}', 'chart_type': 'bar_line', 'attach_report': True,
            'max_attempts': 3, 'enabled': True, 'next_run_at': STAMP}
    schedule = automation.create_schedule(data, user=admin, now=STAMP)
    metadata = MetadataRepository(db)
    service = AutomationService(cutting_settings(), automation, metadata, SimpleNamespace(), line_services={key: runtime_line(make_device_runtime(settings=line_settings(cutting_settings(), key), pipeline=object()), key) for key in ('Cutter01', 'Cutter02')})
    run = service.run_now(schedule['schedule_id'], NOW)
    automation.update_schedule(schedule['schedule_id'], {**data, 'device_id': 'Cutter01'}, now=STAMP)
    assert service._create_report_job(run, NOW)
    job = metadata.get_job(automation.get_run(run['run_id'])['report_id'])
    assert job['device_id'] == 'Cutter02'
    executed = []
    pipelines = {key: SimpleNamespace(run=lambda job, *, cancellation_check, device_pipelines, welding_services, key=key: executed.append(key)) for key in ('Cutter01', 'Cutter02')}
    worker = ReportWorker(cutting_settings(), metadata, pipelines['Cutter01'], pipelines=pipelines)
    worker._process_report(job, ZoneInfo('Asia/Shanghai'))
    assert executed == ['Cutter02']

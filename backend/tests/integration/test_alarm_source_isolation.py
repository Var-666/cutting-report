from datetime import datetime
import pytest

from app.modules.alarms.repository import AlarmRepository

STAMP = '2026-11-01T08:00:00+08:00'
NOW = datetime.fromisoformat(STAMP)


def record(machine='Cutter01'):
    return dict(alarm_info_id=1, machine_no=machine, alarm_type='PLC', alarm_code='A01', alarm_class='fault',
                alarm_desc='故障', start_time=STAMP, remove_time=None)


def test_external_event_ids_and_open_incidents_are_isolated_by_source(state_database):
    db = state_database
    one = AlarmRepository(db, machine_no='Cutter01', source_name='source-1:Cutter01')
    other = AlarmRepository(db, machine_no='Cutter02', source_name='source-2:Cutter02')
    one.initialize()
    other.initialize()
    for repo, event in ((one, record()), (other, record('Cutter02'))):
        repo.ingest([event], cursor=1, now=NOW, debounce_minutes=10)
    assert one.list_open_source_ids() == other.list_open_source_ids() == [1]
    switched = AlarmRepository(db, machine_no='Cutter01', source_name='new-database:Cutter01')
    switched.initialize()
    assert switched.list_open_source_ids() == []
    switched.ingest([record()], cursor=1, now=NOW, debounce_minutes=10)
    with db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) AS n FROM alarm_source_events').fetchone()['n'] == 3
        assert connection.execute('SELECT COUNT(*) AS n FROM alarm_incidents').fetchone()['n'] == 3
    assert len(switched.list_incidents(None)) == len(one.list_incidents(None)) == 1
    assert switched.reports.list_unreported_incidents() == switched.list_incidents(None)
    original, = one.list_incidents(None)
    one.reports.reserve_report(proposed_report_id='before-switch', emission_key='before-switch',
                               machine_no='Cutter01', incident_ids=[original['incident_id']], now=STAMP)
    assert switched.reports.list_reports() == []
    one.reports.fail_report('before-switch', 'offline')
    assert switched.reports.list_reports() == []
    assert one.reports.list_reports()[0]['status'] == 'failed'
    closed = record()
    closed['remove_time'] = '2026-11-01T09:00:00+08:00'
    switched.ingest([closed], cursor=1, now=NOW, debounce_minutes=10)
    assert switched.list_open_source_ids() == [] and one.list_open_source_ids() == [1]


def test_report_lifecycle_stays_with_its_original_source(state_database):
    from app.database.retention import RetentionRepository
    from app.modules.alarms.leases import AlarmLeaseLostError

    original, switched = (AlarmRepository(state_database, machine_no='Cutter01', source_name=source)
                          for source in ('old', 'new'))
    for repo in (original, switched):
        repo.initialize()
        repo.ingest([record()], cursor=1, now=NOW, debounce_minutes=10)
    event, = original.reports.list_unreported_incidents()
    reservation = dict(machine_no='Cutter01', incident_ids=[event['incident_id']], now=STAMP)
    with pytest.raises(ValueError):
        switched.reports.reserve_report(proposed_report_id='wrong', emission_key='wrong', **reservation)
    original.reports.reserve_report(proposed_report_id='one', emission_key='one', **reservation)
    assert switched.try_acquire_lease('new-owner', NOW)
    assert switched.reports.recover_interrupted_reports('new-owner', NOW) == 0
    assert switched.reports.get_report('one') is None
    assert original.reports.list_unreported_incidents() == []
    with pytest.raises(AlarmLeaseLostError):
        switched.reports.fail_report('one', 'offline')
    artifact = dict(analysis={}, html_relative_path='one.html', pdf_relative_path='one.pdf',
                    pdf_filename='one.pdf', file_size=1, sha256='hash', model_status='model', completed_at=STAMP)
    with pytest.raises(AlarmLeaseLostError):
        switched.reports.complete_report('one', **artifact)
    original.reports.complete_report('one', **artifact)
    assert switched.reports.list_reports() == []
    retention = RetentionRepository(state_database)
    assert retention.delete_alarm_report('one', machine_no='Cutter01', source_name='new', queued_at=STAMP) is None
    assert original.reports.get_report('one')['status'] == 'completed'
    assert retention.delete_alarm_report('one', machine_no='Cutter01', source_name='old', queued_at=STAMP) == [
        'one.html', 'one.pdf',
    ]

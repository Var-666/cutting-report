from datetime import UTC, datetime, timedelta

from app.models.operations import IncidentFilters
from app.runtime.application import build_runtime


def test_consumer_shortfall_and_lease_recovery_use_distinct_instance_evidence(postgres_state, monkeypatch):
    from app.services import operations_service, worker_status

    _, cfg, _ = postgres_state
    runtime = build_runtime(cfg, role='web')
    now = datetime.now(UTC)
    clock = [now]

    class TestClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(operations_service, 'datetime', TestClock)
    monkeypatch.setattr(worker_status, 'monotonic', lambda: clock[0].timestamp())
    service = runtime.operations
    repo = service.repository

    def sample():
        service.discover()
        clock[0] += timedelta(seconds=30)

    def incidents(code):
        return repo.list(IncidentFilters(error_code=code, end=clock[0]))['items']

    try:
        worker, = [row for row in service.status()['roles'] if row['role'] == 'worker']
        assert worker['state'] == 'abnormal' and worker['detail'] == 'capacity_shortfall'
        repo.record([dict(timestamp=now, error_code='EXECUTION_LEASE_LOST', component='leases', role='worker',
                          instance_id='consumer-a', resource_id='consumer-a', level='ERROR', message='执行租约失效')])
        sample()
        assert not incidents('CONSUMER_CAPACITY')
        sample()
        capacity, = incidents('CONSUMER_CAPACITY')
        lease, = incidents('EXECUTION_LEASE_LOST')
        assert capacity['status'] == lease['status'] == 'open'

        owner = runtime.coordination.acquire('worker:consumer-b', ttl=30)
        assert runtime.coordination.renew('worker:consumer-b', owner, ttl=30, status={'report_alive': True})
        sample()
        assert repo.get(capacity['incident_id'])['status'] == 'open'
        sample()
        assert repo.get(capacity['incident_id'])['status'] == 'recovered'
        assert repo.get(lease['incident_id'])['status'] == 'open'

        owner = runtime.coordination.acquire('worker:consumer-a', ttl=30)
        assert runtime.coordination.renew('worker:consumer-a', owner, ttl=30, status={'report_alive': True})
        sample()
        assert repo.get(lease['incident_id'])['status'] == 'open'
        sample()
        assert repo.get(lease['incident_id'])['status'] == 'recovered'
    finally:
        runtime.database_runtime.close()
        runtime.database.close()


def test_consumer_health_sampling_ignores_historical_leases(postgres_state, monkeypatch):
    from app.services import operations_service, worker_status

    database, cfg, _ = postgres_state
    runtime = build_runtime(cfg, role='web')
    clock = datetime.now(UTC)

    class TestClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock

    monkeypatch.setattr(operations_service, 'datetime', TestClock)
    monkeypatch.setattr(worker_status, 'monotonic', lambda: clock.timestamp())
    service = runtime.operations
    repo = service.repository

    def sample():
        nonlocal clock
        service.discover()
        clock += timedelta(seconds=30)

    def health_incidents():
        rows = repo.list(IncidentFilters(error_code='PROCESS_UNHEALTHY', end=clock))['items']
        return {row['instance_id']: row for row in rows if row['role'] == 'worker'}

    try:
        for instance in ('historical', 'existing-incident', 'recent', 'stopped', 'healthy'):
            lease = f'worker:{instance}'
            owner = runtime.coordination.acquire(lease, ttl=30)
            assert runtime.coordination.renew(lease, owner, ttl=30, status={'report_alive': True})
            if instance == 'stopped':
                runtime.coordination.release(lease, owner)
        with database.connect() as connection:
            connection.execute("""UPDATE process_leases SET expires_at=EXTRACT(EPOCH FROM clock_timestamp())-1
                WHERE name IN ('worker:historical','worker:existing-incident','worker:recent')""")
            connection.execute("""UPDATE process_leases SET heartbeat_at=heartbeat_at-3600,expires_at=expires_at-3600
                WHERE name IN ('worker:historical','worker:existing-incident')""")
        repo.record([dict(timestamp=clock, error_code='PROCESS_UNHEALTHY', component='health', role='worker',
                          instance_id='existing-incident', resource_id='existing-incident', level='ERROR', message='失联')])

        sample()
        sample()
        incidents = health_incidents()
        assert set(incidents) == {'existing-incident', 'recent'}
        assert incidents['existing-incident']['occurrences'] == 1
        assert incidents['existing-incident']['status'] == incidents['recent']['status'] == 'open'
        assert not repo.list(IncidentFilters(error_code='CONSUMER_CAPACITY', end=clock))['total']

        with database.connect() as connection:
            connection.execute("""UPDATE process_leases SET heartbeat_at=heartbeat_at-3600,expires_at=expires_at-3600
                WHERE name='worker:recent'""")
        sample()
        assert health_incidents()['recent']['occurrences'] == 1

        owner = runtime.coordination.acquire('worker:recent', ttl=30)
        assert runtime.coordination.renew('worker:recent', owner, ttl=30, status={'report_alive': True})
        sample()
        assert health_incidents()['recent']['status'] == 'open'
        sample()
        assert health_incidents()['recent']['status'] == 'recovered'
    finally:
        runtime.database_runtime.close()
        runtime.database.close()


def test_configuration_events_require_consecutive_reports_from_the_same_role(postgres_state, monkeypatch):
    from app.services import operations_service, worker_status

    _, cfg, _ = postgres_state
    web = build_runtime(cfg, role='web')
    scheduler = build_runtime(cfg, role='scheduler')
    clock = [datetime.now(UTC)]

    class TestClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(operations_service, 'datetime', TestClock)
    monkeypatch.setattr(worker_status, 'monotonic', lambda: clock[0].timestamp())
    collector = web.operations.collect(None)
    collector._heartbeat()
    leases = web.coordination
    worker = leases.acquire('worker:consumer-a', ttl=30)
    automation = leases.acquire('automation', ttl=30)
    pending_snapshot = {'items': {}, 'sql_capacity_pending': True}

    def heartbeat(error_snapshot):
        assert leases.renew('worker:consumer-a', worker, ttl=30,
                            status={'report_alive': True, 'configuration': error_snapshot})
        assert leases.renew('automation', automation, ttl=30, status={
            'automation_alive': True, 'email_alive': True, 'configuration': pending_snapshot,
        })

    def sample(service, snapshot):
        heartbeat(snapshot)
        service.discover()
        clock[0] += timedelta(seconds=30)

    def incidents():
        return web.operations.repository.list(IncidentFilters(error_code='CONFIGURATION_LOAD_FAILED', end=clock[0]))['items']

    try:
        failed = {'items': {'example': {'digest': 'private-fingerprint'}}, 'database_error': 'private-configuration'}
        sample(web.operations, failed)
        assert not incidents()
        sample(scheduler.operations, failed)
        incident, = incidents()
        assert (incident['role'], incident['instance_id'], incident['status']) == ('worker', 'consumer-a', 'open')
        states = web.operations.status()['roles']
        assert next(row for row in states if row['role'] == 'web')['configuration_state'] == 'healthy'
        assert next(row for row in states if row['role'] == 'automation')['configuration_state'] == 'healthy'
        assert next(row for row in states if row['instance_id'] == 'consumer-a')['configuration_state'] == 'abnormal'
        assert 'private-fingerprint' not in str(states) and 'private-configuration' not in str(incident)

        sample(scheduler.operations, {'items': {}})
        sample(web.operations, {'error': '配置快照暂不可用'})
        sample(scheduler.operations, {'items': {}})
        assert incidents()[0]['status'] == 'open'
        sample(web.operations, {'items': {}})
        assert incidents()[0]['status'] == 'recovered'
    finally:
        for runtime in (web, scheduler):
            runtime.database_runtime.close()
            runtime.database.close()

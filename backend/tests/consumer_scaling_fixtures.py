from app.database.coordination import CoordinationRepository
from app.database.postgres import execution_scope


def consumers(database, count=3):
    queue = CoordinationRepository(database)
    return [(f'worker:test-{i}', queue.acquire(f'worker:test-{i}', ttl=60)) for i in range(count)]


def scope(database, consumer):
    return execution_scope(database, *consumer)


def expire(database, consumer):
    with database.connect() as connection:
        connection.execute('UPDATE process_leases SET expires_at=0 WHERE name=%s', (consumer[0],))


def create_report(metadata, report_id, *, report_type='workshop', source=None):
    metadata.create_job(report_id=report_id, parameters={'source_fingerprint': source} if source else {},
                        report_date='2026-11-04', project_code=None, ship_no=None,
                        request_id=report_id, created_at='2026-11-04T10:00:00+08:00', device_id='Cutter01', report_type=report_type)

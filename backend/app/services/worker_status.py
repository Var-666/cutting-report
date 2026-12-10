import json
import logging
from threading import Lock
from time import monotonic

from psycopg import Error as PostgresError

from app.core.operations_logging import event
from app.database.coordination import CONSUMER_INSTANCE, CONSUMER_LEASE, CoordinationRepository
from app.database.postgres import PostgresDatabase

logger = logging.getLogger('app.postgres')

ROLES = ('scheduler', 'worker', 'automation')


def public_status(status):
    if isinstance(status, dict):
        return {key: public_status(value) for key, value in status.items() if key != 'configuration'}
    if isinstance(status, list):
        return [public_status(value) for value in status]
    return status


def role_ready(role, status):
    if status.get('state') != 'running' or status.get('stalled_workers') or status.get('draining'): return False
    if role == 'scheduler': return bool(status.get('scheduler_alive'))
    if role == 'automation': return bool(status.get('automation_alive') and status.get('email_alive'))
    return bool(status.get('report_alive') and status.get('queue', {}).get('available') is not False)


def background_ready(status: dict) -> bool:
    return all(role_ready(role,status.get('roles',{}).get(role,{})) for role in ROLES)


def role_health(settings, role):
    try:
        with PostgresDatabase(settings) as database:
            status = CoordinationRepository(database).worker_status(role)
        print(json.dumps({k:v for k,v in status.items() if k!='configuration'},ensure_ascii=False))
        return 0 if role_ready(role,status) else 1
    except (PostgresError, OSError):
        return 1


def worker_health(settings):
    try:
        with PostgresDatabase(settings) as database:
            status = WorkerStatusReader(database).status()
        print(json.dumps(public_status(status), ensure_ascii=False))
        return 0 if background_ready(status) else 1
    except (PostgresError, OSError):
        return 1


class WorkerStatusReader:
    def __init__(self, database: PostgresDatabase) -> None:
        self.repository = CoordinationRepository(database)
        self._lock = Lock()
        self._next_read = 0.0
        self._cached = {'state':'missing','report_alive':False}

    def status(self) -> dict:
        with self._lock:
            if monotonic() >= self._next_read:
                try:
                    samples = self.repository.worker_statuses(('scheduler', CONSUMER_LEASE, 'automation'))
                    sample = samples[CONSUMER_LEASE]
                    state = sample['state']
                    if state != 'missing':
                        sample = {**sample, 'instance_id': CONSUMER_INSTANCE, 'lease_name': CONSUMER_LEASE}
                    ready = role_ready('worker', sample)
                    live = state in ('running', 'stalled')
                    worker = {**sample, 'state': 'running' if ready else 'unavailable',
                              'report_alive': ready, 'active_tasks': sample.get('active_tasks', 0) if live else 0,
                              'stalled_workers': [f'{CONSUMER_INSTANCE}:{name}' for name in sample.get('stalled_workers', [])] if live else []}
                    roles = {role:samples[role] for role in ('scheduler','automation')}
                    roles['worker'] = worker
                    self._cached = {**worker, 'roles':roles, 'database_available':True,
                        'consumer_instances': [sample] if state != 'missing' else [],
                        'consumer_running_count': int(ready), 'consumer_expected_count': 1,
                        'consumer_capacity_shortfall': int(not ready), 'consumer_lost_count': int(state == 'lost'),
                        'background_state':'running' if all(role_ready(role,roles[role]) for role in ROLES) else 'degraded',
                        'automation_alive':role_ready('automation',roles['automation']),
                        'email_alive':bool(roles['automation'].get('email_alive')) and roles['automation']['state']=='running',
                        'scheduler_alive':role_ready('scheduler',roles['scheduler'])}
                except (PostgresError, OSError):
                    if self._cached.get('database_available') is not False:
                        event(logger, logging.ERROR, 'PostgreSQL 状态库不可用', error_code='POSTGRES_UNAVAILABLE',
                              incident=True, exc_info=True)
                    self._cached = {'state':'unavailable','report_alive':False,'database_available':False,
                                    'roles':{role:{'state':'unavailable'} for role in ROLES}}
                self._next_read = monotonic()+2
            return dict(self._cached)

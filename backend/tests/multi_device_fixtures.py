from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo
import pytest
from app.database.users import UserRepository
from app.models.domain import WorkshopRecord


NOW = datetime(2026, 10, 12, 12, tzinfo=ZoneInfo('Asia/Shanghai'))


STAMP = NOW.isoformat()


DAY = '2026-10-12'


def workshop_record(task_id):
    return WorkshopRecord(task_id, 'P1', 'S1', None, 'PROGRAM', Decimal('10'), Decimal('0'), Decimal('60'))


@pytest.fixture
def database(state_database):
    db = state_database
    users = UserRepository(db)
    admin = users.create_user(username='admin', display_name='管理员', password='admin-password', role='admin', now=STAMP)
    return db, admin


def alarm_event(key, machine):
    return {'alarm_info_id': key, 'machine_no': machine, 'alarm_type': 'CUTTER', 'alarm_code': str(key),
            'alarm_class': '故障', 'alarm_desc': '设备故障', 'start_time': '2026-10-12 08:00:00', 'remove_time': None}

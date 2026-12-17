from datetime import date, datetime
from decimal import Decimal

from app.database.users import UserRepository
from app.models.domain import WorkshopRecord
from app.modules.cutting.workshop_repository import WorkshopReportRepository


def record(task_id, *, project='P', work=60):
    return WorkshopRecord(task_id=task_id, project_code=project, ship_no=None,
                          segment_name='S', program_no='OP',
                          cut_length=Decimal('10'), groove_length=Decimal('1'),
                          work_time=Decimal(str(work)), production_time=datetime(2026, 9, 30, 8),
                          remark=None,
                          production_date=date(2026, 9, 30))


def setup(state_database, tmp_path):
    repository = WorkshopReportRepository(state_database, scope_machine_no='Cutter01')
    users = UserRepository(state_database)
    admin = users.create_user(username='admin', display_name='管理员', password='password', role='admin', now='2026-10-01T00:00:00')
    worker = users.create_user(username='w', display_name='工人', password='password', role='worker', now='2026-10-01T00:00:00')
    repository.test_admin_id, repository.test_worker_id = admin['user_id'], worker['user_id']
    return repository

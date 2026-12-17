from datetime import datetime
from decimal import Decimal
from pathlib import Path
import pytest
from app.modules.cutting.confirmations import ConfirmationRepository
from app.database.identity_security import AuthenticationError
from app.database.sessions import SessionRepository
from app.database.users import UserRepository
from app.modules.cutting.workshop_errors import ConfirmationConflictError
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from app.models.domain import WorkshopRecord


def test_external_worker_is_upserted_without_storing_hr_password(tmp_path: Path, state_database) -> None:
    repository = UserRepository(state_database)
    confirmations = ConfirmationRepository(state_database, scope_machine_no='Cutter01')
    sessions = SessionRepository(state_database)
    now = "2026-08-24T09:00:00+08:00"

    worker = repository.upsert_external_worker(
        external_id="9123",
        company_no="C0007",
        group_no="G0021",
        display_name="张三",
        now=now,
    )

    assert worker["username"] == "G0021"
    assert worker["external_id"] == "9123"
    assert worker["auth_source"] == "hr_database"
    assert worker["role"] == "worker"
    with repository.connect() as connection:
        stored = connection.execute(
            "SELECT username, password_hash FROM users WHERE user_id = %s",
            (worker["user_id"],),
        ).fetchone()
    assert stored["username"] == "hr:9123"
    assert stored["password_hash"] == ""
    with pytest.raises(AuthenticationError):
        repository.authenticate("G0021", "any-password")

    token, _ = sessions.create_session(worker["user_id"], now=datetime.fromisoformat(now), hours=2)
    confirmations.confirm_task(task_id="existing-hr-task", user=worker, now=now)
    original_confirmation = confirmations.get_confirmations(["existing-hr-task"])["existing-hr-task"]

    updated = repository.upsert_external_worker(
        external_id="9123",
        company_no="C0008",
        group_no="G0022",
        display_name="张三（新姓名）",
        now="2026-08-24T10:00:00+08:00",
    )
    assert updated["user_id"] == worker["user_id"]
    assert updated["username"] == "G0022"
    assert updated["display_name"] == "张三（新姓名）"
    assert sessions.user_for_session(token, now=now)["username"] == "G0022"
    assert confirmations.get_confirmations(["existing-hr-task"])["existing-hr-task"] == {
        **original_confirmation, "worker_company_no": "C0008",
    }
    confirmations.confirm_task(task_id="hr-task", user=updated, now=now)
    assert confirmations.get_confirmations(["hr-task"])["hr-task"]["worker_company_no"] == "C0008"


def test_external_worker_does_not_prevent_admin_bootstrap(tmp_path: Path, state_database) -> None:
    repository = UserRepository(state_database)
    now = "2026-08-24T09:00:00+08:00"
    repository.upsert_external_worker(
        external_id="9123",
        company_no="C0007",
        group_no="G0021",
        display_name="张三",
        now=now,
    )

    assert repository.admin_count() == 0
    admin = repository.bootstrap_admin(
        username="admin",
        display_name="管理员",
        password="admin-password",
        now=now,
    )
    assert admin["role"] == "admin"
    assert repository.admin_count() == 1


def test_empty_daily_report_can_be_populated_when_source_data_arrives(
    tmp_path: Path, state_database,
) -> None:
    repository = WorkshopReportRepository(state_database, scope_machine_no='Cutter01')
    users = UserRepository(state_database)
    now = "2026-08-19T08:00:00+08:00"
    admin = users.bootstrap_admin(
        username="admin",
        display_name="管理员",
        password="admin-password",
        now=now,
    )
    empty = repository.create_daily_report(
        report_date="2026-08-19",
        source_mode="excel",
        records=[],
        user=admin,
        now=now,
    )
    assert empty["item_count"] == 0

    populated = repository.populate_empty_daily_report(
        report_date="2026-08-19",
        source_mode="excel",
        records=[
            WorkshopRecord(
                task_id="new-task",
                project_code=None,
                ship_no=None,
                segment_name=None,
                program_no="NEW.GEN",
                cut_length=Decimal("1.5"),
                groove_length=Decimal("0"),
                work_time=Decimal("60"),
            )
        ],
        user=admin,
        now="2026-08-19T09:00:00+08:00",
    )
    assert populated["report_id"] == empty["report_id"]
    assert populated["item_count"] == 1
    _, records = repository.get_daily_report_records("2026-08-19")
    assert records[0].task_id == "new-task"


def test_batch_confirmation_is_atomic_when_one_task_has_another_worker(
    tmp_path: Path, state_database,
) -> None:
    repository = WorkshopReportRepository(state_database, scope_machine_no='Cutter01')
    confirmations = ConfirmationRepository(state_database, scope_machine_no='Cutter01')
    users = UserRepository(state_database)
    now = "2026-09-11T09:00:00+08:00"
    admin = users.bootstrap_admin(
        username="admin",
        display_name="管理员",
        password="admin-password",
        now=now,
    )
    worker = users.upsert_external_worker(
        external_id="worker-1",
        company_no="C0001",
        group_no="G0001",
        display_name="张三",
        now=now,
    )
    other = users.upsert_external_worker(
        external_id="worker-2",
        company_no="C0002",
        group_no="G0002",
        display_name="李四",
        now=now,
    )
    records = [
        WorkshopRecord(
            task_id=f"task-{index}",
            project_code="P001",
            ship_no="S001",
            segment_name="A01",
            program_no=f"PROGRAM-{index}.GEN",
            cut_length=Decimal("10"),
            groove_length=Decimal("0"),
            work_time=Decimal("60"),
        )
        for index in range(1, 4)
    ]
    report = repository.create_daily_report(
        report_date="2026-09-11",
        source_mode="demo",
        records=records,
        user=admin,
        now=now,
    )
    confirmations.confirm_task(
        task_id="task-2",
        report_id=report["report_id"],
        user=other,
        now=now,
    )

    with pytest.raises(ConfirmationConflictError, match="李四"):
        confirmations.confirm_tasks(
            task_ids=["task-1", "task-2"],
            report_id=report["report_id"],
            user=worker,
            now="2026-09-11T09:05:00+08:00",
        )

    assert "task-1" not in confirmations.get_confirmations(["task-1"])
    confirmations = confirmations.confirm_tasks(
        task_ids=["task-1", "task-3", "task-1"],
        report_id=report["report_id"],
        user=worker,
        now="2026-09-11T09:06:00+08:00",
    )
    assert [item["task_id"] for item in confirmations] == ["task-1", "task-3"]
    assert all(item["worker_name"] == "张三" for item in confirmations)


@pytest.mark.parametrize(('group_no', 'company_no', 'expected'), [(None, 'C001', 'C001'), ('', 'C001', 'C001'),
    ('  ', 'C001', 'C001'), (None, None, 'hr:legacy'), ('G001', 'C001', 'G001')])
def test_legacy_hr_public_user_keeps_nonempty_username(group_no, company_no, expected):
    from app.database.users import UserRepository
    row = dict(user_id='legacy-hr', username='hr:legacy', display_name='测试工人', role='worker',
        auth_source='hr_database', external_id='legacy', group_no=group_no, company_no=company_no,
        active=1, created_at='2026-01-01T00:00:00')
    public = UserRepository.public_user(row)
    assert public['username'] == expected
    assert public['group_no'] == group_no and public['role'] == 'worker'
    assert UserRepository.public_user(row | {'auth_source': 'local'})['username'] == 'hr:legacy'


@pytest.mark.parametrize('group_no', [None, '', '  '])
def test_grant_admin_rejects_missing_group_number_before_writing(monkeypatch, state_database, group_no):
    from app.database.users import UserRepository
    from psycopg_pool import ConnectionPool
    repository = UserRepository(state_database)
    def unexpected_connection(*args, **kwargs):
        raise AssertionError('无效HR身份不得启动写事务')
    monkeypatch.setattr(ConnectionPool, 'getconn', unexpected_connection)
    with pytest.raises(ValueError, match='HR人员信息不完整'):
        repository.grant_external_admin(identity=dict(external_id='person', company_no='C001', group_no=group_no,
            display_name='测试人员'), operator={}, now='2026-11-10T10:00:00')

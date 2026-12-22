"""Run HR login queries against a disposable directory and store identities in PostgreSQL."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime

import pytest

from app.database.identity_security import AuthenticationError
from app.database.sessions import SessionRepository
from app.database.users import UserRepository
from app.modules.auth.access import Assignment
from app.modules.auth.authorization import assign_role, grant_external_admin, revoke_external_admin
from app.modules.auth.repository import AccessRepository
from app.modules.auth.worker import (
    WorkerAuthenticationUnavailableError,
    WorkerAuthService,
)
from tests.site import Site


class Directory:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.offline = False

    def fetch_all(self, sql, parameters):
        if self.offline:
            raise OSError("HR offline")
        return [dict(row) for row in self.db.execute(sql, parameters)]


@pytest.fixture
def hr(site: Site):
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            ATTACH ':memory:' AS dbo;
            CREATE TABLE dbo.HRbase_userInfo (_Identify INTEGER, 姓名 TEXT, 集团工号 TEXT, 公司工号 TEXT, 可用 INTEGER, 密码 TEXT);
            INSERT INTO dbo.HRbase_userInfo VALUES (9123,'张三','G0021','C0007',1,'directory-only');
        """)
        directory = Directory(db)
        yield (
            WorkerAuthService(replace(site.settings, worker_database_auth_enabled=True), client=directory),
            directory,
        )


def test_only_group_number_logs_in_and_renumbering_preserves_the_same_worker(site: Site, hr):
    auth, directory = hr
    users = UserRepository(site.db)
    with pytest.raises(AuthenticationError):
        auth.authenticate("C0007", "directory-only")
    first = auth.authenticate(" G0021 ", "directory-only")
    assert first == dict(external_id="9123", display_name="张三", group_no="G0021", company_no="C0007")
    before = users.upsert_external_worker(**first, now="2026-10-01T08:00:00+08:00")
    directory.db.execute("UPDATE dbo.HRbase_userInfo SET 公司工号='C9',集团工号='G9'")
    after = users.upsert_external_worker(
        **auth.authenticate("G9", "directory-only"), now="2026-10-02T08:00:00+08:00"
    )
    assert after["user_id"] == before["user_id"]
    assert (after["group_no"], after["company_no"], after["role"]) == ("G9", "C9", "worker")


def test_duplicate_group_number_is_rejected_even_if_only_one_password_matches(hr):
    auth, directory = hr
    directory.db.execute("INSERT INTO dbo.HRbase_userInfo VALUES (9124,'李四','G0021','C110',1,'other')")
    with pytest.raises(AuthenticationError):
        auth.authenticate("G0021", "directory-only")


def test_forced_recheck_denies_a_disabled_worker_with_a_recent_session(hr):
    auth, directory = hr
    identity = auth.authenticate("G0021", "directory-only")
    directory.db.execute("UPDATE dbo.HRbase_userInfo SET 可用=0")
    assert not auth.session_identity_available(identity["external_id"], force=True)
    with pytest.raises(AuthenticationError):
        auth.authenticate("G0021", "directory-only")


def test_password_failure_and_directory_outage_have_different_recovery_paths(hr):
    auth, directory = hr
    with pytest.raises(AuthenticationError):
        auth.authenticate("G0021", "wrong")
    directory.offline = True
    with pytest.raises(WorkerAuthenticationUnavailableError):
        auth.authenticate("G0021", "directory-only")


def test_admin_changes_invalidate_only_the_targets_existing_sessions(site: Site, hr):
    auth, _ = hr
    users = UserRepository(site.db)
    sessions = SessionRepository(site.db)
    actor = site.account("owner", "admin")
    now = "2026-10-01T08:00:00+08:00"
    identity = auth.authenticate("G0021", "directory-only")

    def login():
        user = users.upsert_external_worker(**auth.authenticate("G0021", "directory-only"), now=now)
        token, _ = sessions.create_session(user["user_id"], now=datetime.fromisoformat(now), hours=1)
        return token

    owner_token, _ = sessions.create_session(actor["user_id"], now=datetime.fromisoformat(now), hours=1)
    workers = [login(), login()]
    assert all(sessions.user_for_session(token, now=now)["role"] == "worker" for token in workers)
    admin = grant_external_admin(site.db, identity=identity, operator=actor, now=now)
    assert all(sessions.user_for_session(token, now=now) is None for token in workers)

    admins = [login(), login()]
    grant_external_admin(site.db, identity=identity, operator=actor, now=now)
    with pytest.raises(ValueError, match="自己"):
        revoke_external_admin(site.db, admin["user_id"], operator=admin, now=now)
    assert all(sessions.user_for_session(token, now=now)["role"] == "admin" for token in admins)

    revoke_external_admin(site.db, admin["user_id"], operator=actor, now=now)
    assert all(sessions.user_for_session(token, now=now) is None for token in admins)
    assert sessions.user_for_session(login(), now=now)["role"] == "worker"
    assert sessions.user_for_session(owner_token, now=now)["user_id"] == actor["user_id"]


def test_repeated_hr_assignment_only_updates_changed_directory_details(site: Site, hr):
    auth, directory = hr
    actor = site.account("owner", "admin")
    access = AccessRepository(site.db)
    now = "2026-10-01T08:00:00+08:00"
    role = access.save(actor=actor, now="2026-10-01T07:50:00+08:00", name="推送查询", permissions=["automation"])
    assignment = Assignment(external_id="9123", expected_role_id=None, role_id=role["role_id"], revision=role["revision"])

    def assign(at):
        identity = auth.authenticate("G0021", "directory-only")
        return assign_role(site.db, assignment, actor=actor, now=at, identity=identity, local_login_ids=set())

    first = assign(now)
    assignment.expected_role_id = role["role_id"]
    assert assign("2026-10-01T08:10:00+08:00") == first
    with site.db.connect() as conn:
        row = conn.execute("SELECT updated_at FROM users WHERE user_id=%s", (first["user_id"],)).fetchone()
        assert row["updated_at"] == now
    directory.db.execute("UPDATE dbo.HRbase_userInfo SET 公司工号='C9999'")
    refreshed = assign("2026-10-01T08:20:00+08:00")
    assert refreshed["company_no"] == "C9999" and refreshed["access"] == role
    assert [entry["action"] for entry in access.audits(1, 10)["items"]] == ["assign", "create"]


def test_hr_admin_becomes_member_and_keeps_role_after_renumbering(site: Site, hr):
    auth, directory = hr
    users = UserRepository(site.db)
    sessions = SessionRepository(site.db)
    actor = site.account("owner", "admin")
    now = "2026-10-01T08:00:00+08:00"
    identity = auth.authenticate("G0021", "directory-only")
    admin = grant_external_admin(site.db, identity=identity, operator=actor, now=now)
    old, _ = sessions.create_session(admin["user_id"], now=datetime.fromisoformat(now), hours=1)
    role = AccessRepository(site.db).save(actor=actor, now=now, name="推送查询", permissions=["automation"])
    assignment = Assignment.model_validate(dict(current_password="confirmed", external_id=identity["external_id"], expected_role_id=None,
                                                 role_id=role["role_id"], revision=role["revision"]))
    member = assign_role(site.db, assignment, actor=actor, now=now, identity=identity, local_login_ids=set())
    assert member["role"] == "member" and member["user_id"] == admin["user_id"]
    assert sessions.user_for_session(old, now=now) is None
    with pytest.raises(ValueError, match="解除自定义角色"):
        grant_external_admin(site.db, identity=identity, operator=actor, now=now)
    directory.db.execute("UPDATE dbo.HRbase_userInfo SET 集团工号='G9999'")
    user = users.upsert_external_worker(**auth.authenticate("G9999", "directory-only"), now=now)
    token, _ = sessions.create_session(user["user_id"], now=datetime.fromisoformat(now), hours=1)
    current = sessions.user_for_session(token, now=now)
    assert current["access"] == role and current["role"] == "member"
    assert current["username"] == "G9999"

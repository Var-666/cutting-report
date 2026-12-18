"""Run HR login queries against a disposable directory and store identities in PostgreSQL."""

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from app.database.identity_security import AuthenticationError
from app.database.users import UserRepository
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

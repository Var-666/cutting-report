from app.database.postgres import PostgresDatabase
from app.database.unit_of_work import UnitOfWork
from app.modules.auth.access import Assignment
from app.modules.auth.repository import AccessConflict


def grant_external_admin(database: PostgresDatabase, *, identity: dict[str, str], operator: dict, now: str) -> dict:
    with UnitOfWork(database) as unit:
        user, changed = unit.users.grant_external_admin(identity=identity, operator=operator, now=now)
        if changed:
            unit.sessions.revoke_user_sessions(user["user_id"])
        return user


def revoke_external_admin(database: PostgresDatabase, user_id: str, *, operator: dict, now: str) -> dict:
    with UnitOfWork(database) as unit:
        user = unit.users.revoke_external_admin(user_id, operator=operator, now=now)
        unit.sessions.revoke_user_sessions(user_id)
        return user


def assign_role(database: PostgresDatabase, assignment: Assignment, *, actor: dict, now: str,
                identity: dict[str, str] | None, local_login_ids: set[str] | None) -> dict:
    with UnitOfWork(database) as unit:
        assert unit.connection is not None
        unit.access.lock_admin(unit.connection, actor)
        user_id = assignment.user_id
        if identity is not None:
            if identity["external_id"] != assignment.external_id:
                raise AccessConflict("HR 人员身份已变化")
            user_id = unit.users.upsert_external_worker(**identity, now=now, skip_unchanged=True)["user_id"]
        if not user_id or user_id == actor["user_id"]:
            raise AccessConflict("不能修改自己的授权")
        target = unit.access.target(user_id)
        if target["access_role_id"] != assignment.expected_role_id:
            raise AccessConflict("账号角色已变化，请刷新后重新核对")
        if (assignment.role_id and target["auth_source"] == "local" and target["role"] != "admin"
                and local_login_ids is not None and user_id not in local_login_ids):
            raise AccessConflict("当前登录方式不支持此本地账号，请使用 HR 账号或绑定统一认证")
        if target["role"] == "admin":
            if not assignment.role_id:
                raise AccessConflict("该账号没有自定义角色")
            if target["auth_source"] == "hr_database" and assignment.current_password is None:
                raise AccessConflict("分配角色将撤销管理员身份，请确认当前管理员密码")
            # Reuse the last-admin and emergency account checks and the existing audit trail.
            try:
                unit.users.revoke_external_admin(user_id, operator=actor, now=now)
            except ValueError as exc:
                raise AccessConflict(str(exc)) from exc
        updated, permissions_changed = unit.access.assign(
            target, assignment.role_id, assignment.revision, actor=actor, now=now)
        if permissions_changed:
            unit.sessions.revoke_user_sessions(user_id)
        return unit.users.public_user(updated)

from typing import Any
from uuid import uuid4

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app.database.postgres import PostgresRepository, StateConnection, lock_key


class AccessConflict(ValueError):
    pass


class AccessRepository(PostgresRepository):
    def roles(self) -> list[dict]:
        with self.connect() as conn:
            return conn.execute('SELECT * FROM access_roles ORDER BY name, role_id').fetchall()

    def audits(self, page: int, size: int) -> dict:
        with self.connect(repeatable_read=True) as conn:
            total = next(conn.execute("SELECT count(*) AS n FROM access_audits"))["n"]
            items = conn.execute("""SELECT * FROM access_audits ORDER BY operated_at DESC, audit_id DESC
                LIMIT %s OFFSET %s""", (size, (page - 1) * size)).fetchall()
        return dict(items=items, page=page, page_size=size, total=total)

    def lock_admin(self, conn: StateConnection, actor: dict) -> None:
        lock_key(conn, "users:admin-membership")
        if not conn.execute("SELECT 1 FROM users WHERE user_id=%s AND role='admin' AND active=1 FOR UPDATE",
                            (actor["user_id"],)).fetchone():
            raise AccessConflict("操作账号权限已变化，请重新登录")

    @staticmethod
    def _audit(conn: StateConnection, actor: dict, action: str, subject: str,
               previous: dict | None, updated: dict | None, now: str) -> None:
        conn.execute("""INSERT INTO access_audits
            (audit_id, actor_id, actor_name, action, subject_id, previous, updated, operated_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (uuid4().hex, actor["user_id"], actor["display_name"], action, subject,
             Jsonb(previous) if previous else None, Jsonb(updated) if updated else None, now))

    @staticmethod
    def _role(conn: StateConnection, role_id: str, revision: int | None) -> dict:
        row = conn.execute("SELECT * FROM access_roles WHERE role_id=%s AND revision=%s FOR UPDATE",
                           (role_id, revision)).fetchone()
        if not row:
            raise AccessConflict("角色不存在或已更新，请重新核对")
        return row

    def save(self, *, actor: dict, now: str, name: str, permissions: list[str],
             role_id: str | None = None, revision: int | None = None) -> dict:
        try:
            with self.connect() as conn:
                self.lock_admin(conn, actor)
                old = None
                if role_id:
                    old = self._role(conn, role_id, revision)
                    if old["name"] == name and old["permissions"] == permissions:
                        return old
                    saved = conn.execute("""UPDATE access_roles SET name=%s, permissions=%s,
                        revision=revision+1 WHERE role_id=%s RETURNING *""", (name, permissions, role_id)).fetchone()
                    if set(old["permissions"]) != set(permissions):
                        conn.execute("""DELETE FROM auth_sessions USING users u
                            WHERE u.user_id=auth_sessions.user_id AND u.access_role_id=%s""", (role_id,))
                else:
                    role_id = "role_" + uuid4().hex
                    saved = conn.execute("""INSERT INTO access_roles (role_id, name, permissions)
                        VALUES (%s,%s,%s) RETURNING *""", (role_id, name, permissions)).fetchone()
                assert saved is not None
                self._audit(conn, actor, "update" if old else "create", role_id, old, saved, now)
                return saved
        except UniqueViolation as exc:
            raise AccessConflict("角色名称已存在") from exc

    def delete(self, role_id: str, revision: int, *, actor: dict, now: str) -> None:
        with self.connect() as conn:
            self.lock_admin(conn, actor)
            old = self._role(conn, role_id, revision)
            if conn.execute("SELECT 1 FROM users WHERE access_role_id=%s LIMIT 1", (role_id,)).fetchone():
                raise AccessConflict("该角色仍有成员，请先变更成员授权")
            conn.execute("DELETE FROM access_roles WHERE role_id=%s", (role_id,))
            self._audit(conn, actor, "delete", role_id, old, None, now)

    def target(self, user_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id=%s AND active=1 FOR UPDATE", (user_id,)).fetchone()
            if not row:
                raise AccessConflict("账号不存在或已停用")
            return row

    def assign(self, target: dict, role_id: str | None, revision: int | None, *, actor: dict,
               now: str) -> tuple[dict, bool]:
        with self.connect() as conn:
            user_id = target["user_id"]
            role = self._role(conn, role_id, revision) if role_id else None
            if role and target["access_role_id"] == role_id:
                return {**target, "access": role}, False
            old = conn.execute("SELECT * FROM access_roles WHERE role_id=%s", (target["access_role_id"],)).fetchone()
            if not old and not role:
                raise AccessConflict("该账号没有自定义角色")
            user = conn.execute("""UPDATE users SET access_role_id=%s, updated_at=%s
                WHERE user_id=%s AND role='worker' RETURNING *""", (role_id, now, user_id)).fetchone()
            if not user:
                raise AccessConflict("管理员身份已变化，请刷新后重试")
            self._audit(conn, actor, "assign" if role else "unassign", user_id, old, role, now)
            # An unassigned worker already has the task confirmation page.
            before = set(old["permissions"]) if old else {"worker-tasks"}
            after = set(role["permissions"]) if role else {"worker-tasks"}
            permissions_changed = target["role"] == "admin" or before != after
            return {**user, "access": role}, permissions_changed

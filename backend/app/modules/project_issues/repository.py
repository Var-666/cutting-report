from uuid import UUID

from app.database.postgres import PostgresRepository


class ProjectIssues(PostgresRepository):
    def list_all(self) -> list[dict]:
        with self.connect() as conn:
            return conn.execute(
                """SELECT issue_id, author_id, author_name, title, notes, created_at, completed_at, revision
                   FROM project_issues
                   ORDER BY completed_at DESC NULLS FIRST, created_at DESC, issue_id""",
            ).fetchall()

    def create(self, user_id: str, author_name: str, title: str, notes: str) -> dict:
        with self.connect() as conn:
            return next(conn.execute(
                """INSERT INTO project_issues (author_id, author_name, title, notes) VALUES (%s, %s, %s, %s)
                   RETURNING issue_id, author_id, author_name, title, notes, created_at, completed_at, revision""",
                (user_id, author_name, title, notes),
            ))

    def update(
        self, issue_id: UUID, revision: int, *, title: str, notes: str, completed: bool,
    ) -> dict | None:
        with self.connect() as conn:
            return conn.execute(
                """UPDATE project_issues SET title = %s, notes = %s, revision = revision + 1,
                       completed_at = CASE WHEN %s THEN COALESCE(completed_at, CURRENT_TIMESTAMP) END
                   WHERE issue_id = %s AND revision = %s
                   RETURNING issue_id, author_id, author_name, title, notes, created_at, completed_at, revision""",
                (title, notes, completed, issue_id, revision),
            ).fetchone()

    def delete(self, user_id: str, issue_id: UUID, revision: int) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT author_id FROM project_issues WHERE issue_id = %s", (issue_id,)).fetchone()
            if row and row["author_id"] != user_id:
                raise PermissionError("仅填写人可以删除问题")
            return conn.execute(
                "DELETE FROM project_issues WHERE author_id = %s AND issue_id = %s AND revision = %s",
                (user_id, issue_id, revision),
            ).rowcount == 1

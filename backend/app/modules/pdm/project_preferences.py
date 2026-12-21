"""Account defaults are state, separate from the read-only PDM source."""
from app.database.postgres import PostgresRepository


class PdmProjectPreferences(PostgresRepository):
    def read(self, user_id: str, source_identity: str) -> list[str]:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT project_ids FROM pdm_project_preferences
                   WHERE user_id = %s AND source_identity = %s""",
                (user_id, source_identity),
            ).fetchone()
        return row['project_ids'] if row else []

    def save(self, user_id: str, source_identity: str, projects: list[str]) -> None:
        with self.connect() as connection:
            if not projects:
                connection.execute(
                    "DELETE FROM pdm_project_preferences WHERE user_id = %s AND source_identity = %s",
                    (user_id, source_identity),
                )
                return
            connection.execute(
                """INSERT INTO pdm_project_preferences (user_id, source_identity, project_ids)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (user_id, source_identity) DO UPDATE
                   SET project_ids = EXCLUDED.project_ids, updated_at = CURRENT_TIMESTAMP""",
                (user_id, source_identity, projects),
            )

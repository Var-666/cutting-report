from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, LiteralString

from app.database.postgres import PostgresDatabase, PostgresRepository, StateConnection, lock_key
from app.modules.dispatch.repository import UNRESOLVED_DISPATCH_SQL
from app.modules.reports.repository import EXPORT_PREFIX


REPORT_TERMINAL_STATUSES = ("completed", "failed")
AUTOMATION_TERMINAL_STATUSES = ("sent", "failed", "cancelled")
DISPATCH_TERMINAL_STATUSES = (
    "sent",
    "download_failed",
    "push_failed",
    "cancelled",
)

# Source START_TIME is local wall time; application timestamps use ISO format.
ALARM_OCCURRED_AT_SQL = """replace(substr(COALESCE(
    NULLIF(incident.first_start_time, ''), incident.first_seen_at
), 1, 19), 'T', ' ')"""
ALARM_REPORT_LINK_SQL = """(
    incident.pdf_report_id = report.report_id
    OR incident.incident_id IN (SELECT value FROM json_array_elements_text(report.incident_ids_json::json) AS element(value))
)"""


class RetentionRepository(PostgresRepository):
    """Persistence boundary for bounded operational-history retention."""

    def __init__(
        self,
        database: PostgresDatabase,
        *,
        connection: StateConnection | None = None,
    ) -> None:
        super().__init__(database, connection=connection)


    @staticmethod
    def _placeholders(values: list[str]) -> LiteralString:
        return ", ".join("%s" for _ in values)

    @staticmethod
    def _queue_file(
        connection: StateConnection,
        relative_path: str | None,
        *,
        category: str,
        queued_at: str,
    ) -> None:
        cleaned = str(relative_path or "").strip()
        if not cleaned:
            return
        connection.execute(
            """
            INSERT INTO retention_file_deletions (
                relative_path, category, queued_at, updated_at
            ) VALUES (%s, %s, %s, %s)
            ON CONFLICT(relative_path) DO UPDATE SET
                category = excluded.category,
                updated_at = excluded.updated_at
            """,
            (cleaned, category, queued_at, queued_at),
        )

    def remove_exports(
        self, *, queued_at: str, batch_size: int, cutoff: str | None = None,
        delivered: tuple[str, str, str] | None = None,
    ) -> list[str]:
        if delivered is not None:
            selector = "j.report_id = %s AND j.device_id = %s AND r.relative_path = %s AND j.status = 'completed'"
            values = delivered
        else:
            assert cutoff is not None
            selector = "j.status IN ('completed', 'failed') AND COALESCE(j.finished_at, j.created_at) <= %s"
            values = (cutoff,)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT j.report_id, r.relative_path FROM report_jobs j
                LEFT JOIN reports r ON r.report_id = j.report_id
                WHERE starts_with(j.report_id, %s) AND {selector}
                  AND NOT EXISTS (SELECT 1 FROM scheduled_report_runs WHERE report_id = j.report_id)
                  AND NOT EXISTS (SELECT 1 FROM email_deliveries WHERE report_id = j.report_id)
                ORDER BY j.created_at LIMIT %s FOR UPDATE OF j SKIP LOCKED
                """, (EXPORT_PREFIX, *values, batch_size),
            ).fetchall()
            if not rows:
                return []
            paths: list[str] = []
            for row in rows:
                if path := row["relative_path"]:
                    paths.extend((path, PurePosixPath(path).with_suffix(".pdf").as_posix()))
            for path in paths:
                self._queue_file(connection, path, category="report", queued_at=queued_at)
            ids = [row["report_id"] for row in rows]
            connection.execute("DELETE FROM reports WHERE report_id = ANY(%s)", (ids,))
            connection.execute("DELETE FROM report_jobs WHERE report_id = ANY(%s)", (ids,))
            return paths

    def delete_alarm_report(self, report_id: str, *, machine_no: str, source_name: str, queued_at: str) -> list[str] | None:
        # Keep the incident's report ID so a later scan cannot emit the deleted report again.
        with self.connect() as connection:
            row = connection.execute(
                """DELETE FROM alarm_reports
                   WHERE report_id = %s AND source_name = %s AND sqlite_nocase(machine_no) = sqlite_nocase(%s)
                     AND status = 'completed'
                   RETURNING html_relative_path, pdf_relative_path""",
                (report_id, source_name, machine_no),
            ).fetchone()
            if row is None:
                return None
            paths = [path for path in row.values() if path]
            for path in paths:
                self._queue_file(connection, path, category="alarm_report", queued_at=queued_at)
            return paths

    def cleanup_expired_records(
        self,
        *,
        report_cutoff: str | None,
        analysis_cutoff: str | None,
        alarm_cutoff: str | None,
        dispatch_cutoff: str | None,
        audit_cutoff: str | None,
        queued_at: str,
        batch_size: int,
    ) -> dict[str, int]:
        counts = {
            "reports": 0,
            "automation_runs": 0,
            "workshop_reports": 0,
            "workshop_items": 0,
            "workshop_confirmations": 0,
            "analyses": 0,
            "alarm_reports": 0,
            "alarm_incidents": 0,
            "alarm_events": 0,
            "dispatches": 0,
            "download_records": 0,
            "confirmation_audits": 0,
            "admin_audits": 0,
        }
        with self.connect() as connection:
            if report_cutoff is not None:
                # Lock the parent before considering file removal. A concurrent retry takes
                # the delivery first, then the run. Skip either while it is being changed.
                candidates = connection.execute(
                    """
                    SELECT j.report_id, run.run_id, delivery.delivery_id
                    FROM report_jobs j
                    LEFT JOIN scheduled_report_runs run ON run.report_id = j.report_id
                    LEFT JOIN email_deliveries delivery ON delivery.report_id = j.report_id
                    WHERE j.status = ANY(%s) AND COALESCE(j.finished_at, j.created_at) <= %s
                      AND (run.run_id IS NULL OR run.status = ANY(%s))
                      AND (delivery.delivery_id IS NULL OR delivery.status = ANY(%s))
                    ORDER BY COALESCE(j.finished_at, j.created_at), j.report_id
                    LIMIT %s FOR UPDATE OF j SKIP LOCKED
                    """,
                    (list(REPORT_TERMINAL_STATUSES), report_cutoff, list(AUTOMATION_TERMINAL_STATUSES),
                     list(AUTOMATION_TERMINAL_STATUSES), batch_size),
                ).fetchall()
                if candidates:
                    ids = [row["report_id"] for row in candidates]
                    # Fresh statements recheck terminal states after the initial snapshot.
                    params = (ids, list(AUTOMATION_TERMINAL_STATUSES))
                    deliveries = {row["delivery_id"] for row in connection.execute(
                        """SELECT delivery_id FROM email_deliveries
                           WHERE report_id = ANY(%s) AND status = ANY(%s) FOR UPDATE SKIP LOCKED""", params)}
                    runs = {row["run_id"] for row in connection.execute(
                        """SELECT run_id FROM scheduled_report_runs
                           WHERE report_id = ANY(%s) AND status = ANY(%s) FOR UPDATE SKIP LOCKED""", params)}
                    expired = [row["report_id"] for row in candidates
                               if (row["delivery_id"] is None or row["delivery_id"] in deliveries)
                               and (row["run_id"] is None or row["run_id"] in runs)]
                    connection.execute("DELETE FROM email_deliveries WHERE report_id = ANY(%s)", (expired,))
                    connection.execute("DELETE FROM scheduled_report_runs WHERE report_id = ANY(%s)", (expired,))
                    removed = connection.execute(
                        "DELETE FROM reports WHERE report_id = ANY(%s) RETURNING relative_path", (expired,)
                    ).fetchall()
                    counts["reports"] = connection.execute(
                        "DELETE FROM report_jobs WHERE report_id = ANY(%s)", (expired,)
                    ).rowcount
                    for row in removed:
                        path = row["relative_path"]
                        if path:
                            self._queue_file(connection, path, category="report", queued_at=queued_at)
                            self._queue_file(connection, PurePosixPath(path).with_suffix(".pdf").as_posix(),
                                             category="report", queued_at=queued_at)
                orphan_runs = connection.execute(
                    f"""
                    DELETE FROM scheduled_report_runs
                    WHERE run_id IN (
                        SELECT run_id FROM scheduled_report_runs
                        WHERE report_id IS NULL
                          AND status IN ({self._placeholders(list(AUTOMATION_TERMINAL_STATUSES))})
                          AND updated_at <= %s
                        ORDER BY updated_at, run_id
                        LIMIT %s FOR UPDATE SKIP LOCKED
                    )
                    """,
                    (*AUTOMATION_TERMINAL_STATUSES, report_cutoff, batch_size),
                )
                counts["automation_runs"] = orphan_runs.rowcount

                workshop_report_rows = connection.execute(
                    """
                    SELECT report_id FROM workshop_reports
                    WHERE generated_at <= %s
                    ORDER BY generated_at, report_id
                    LIMIT %s
                    """,
                    (report_cutoff, batch_size),
                ).fetchall()
                workshop_report_ids = [
                    str(row["report_id"]) for row in workshop_report_rows
                ]
                if workshop_report_ids:
                    placeholders = self._placeholders(workshop_report_ids)
                    counts["workshop_items"] = int(
                        next(connection.execute(
                            f"""
                            SELECT COUNT(*) AS count FROM workshop_report_items
                            WHERE report_id IN ({placeholders})
                            """,
                            workshop_report_ids,
                        ))['count']
                    )
                    counts["workshop_reports"] = connection.execute(
                        f"""
                        DELETE FROM workshop_reports
                        WHERE report_id IN ({placeholders})
                        """,
                        workshop_report_ids,
                    ).rowcount
                counts["workshop_confirmations"] = connection.execute(
                    """
                    DELETE FROM workshop_confirmations
                    WHERE (scope_machine_no, task_id) IN (
                        SELECT confirmation.scope_machine_no, confirmation.task_id
                        FROM workshop_confirmations AS confirmation
                        WHERE confirmation.updated_at <= %s
                          AND NOT EXISTS (
                              SELECT 1 FROM workshop_report_items AS item
                              JOIN workshop_reports AS report ON report.report_id=item.report_id
                              WHERE item.task_id = confirmation.task_id
                                AND sqlite_nocase(report.scope_machine_no) = sqlite_nocase(confirmation.scope_machine_no)
                          )
                        ORDER BY confirmation.updated_at, confirmation.task_id
                        LIMIT %s
                    )
                    """,
                    (report_cutoff, batch_size),
                ).rowcount

            if analysis_cutoff is not None:
                counts["analyses"] = connection.execute(
                    """
                    DELETE FROM report_analyses
                    WHERE cache_key IN (
                        SELECT cache_key FROM report_analyses
                        WHERE generated_at <= %s
                        ORDER BY generated_at, cache_key
                        LIMIT %s
                    )
                    """,
                    (analysis_cutoff, batch_size),
                ).rowcount

            if alarm_cutoff is not None:
                # Ingest and report reservation use the same transaction locks. Take
                # them in stable order, then read closures and report links afresh.
                for source in connection.execute("SELECT source_name FROM alarm_sync_state ORDER BY source_name"):
                    lock_key(connection, "alarm-source:" + source["source_name"])
                alarm_time_cutoff = alarm_cutoff[:19].replace("T", " ")
                alarm_reports = connection.execute(
                    f"""
                    SELECT report_id, html_relative_path, pdf_relative_path
                    FROM alarm_reports AS report
                    WHERE report.status IN ('completed', 'failed')
                      AND (
                          COALESCE(report.completed_at, report.created_at) < %s
                          OR EXISTS (
                              SELECT 1 FROM alarm_incidents AS incident
                              WHERE {ALARM_REPORT_LINK_SQL}
                          )
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM alarm_incidents AS incident
                          WHERE {ALARM_REPORT_LINK_SQL}
                            AND (
                                incident.status <> 'closed'
                                OR {ALARM_OCCURRED_AT_SQL} >= %s
                            )
                      )
                    ORDER BY COALESCE(report.completed_at, report.created_at), report.report_id
                    LIMIT %s FOR UPDATE OF report SKIP LOCKED
                    """,
                    (alarm_cutoff, alarm_time_cutoff, batch_size),
                ).fetchall()
                alarm_report_ids = [str(row["report_id"]) for row in alarm_reports]
                for row in alarm_reports:
                    self._queue_file(
                        connection,
                        row["html_relative_path"],
                        category="alarm_report",
                        queued_at=queued_at,
                    )
                    self._queue_file(
                        connection,
                        row["pdf_relative_path"],
                        category="alarm_report",
                        queued_at=queued_at,
                    )
                old_incidents = connection.execute(
                    f"""
                    SELECT incident_id FROM alarm_incidents AS incident
                    WHERE status = 'closed'
                      AND {ALARM_OCCURRED_AT_SQL} < %s
                    ORDER BY {ALARM_OCCURRED_AT_SQL}, incident_id
                    LIMIT %s FOR UPDATE OF incident SKIP LOCKED
                    """,
                    (alarm_time_cutoff, batch_size),
                ).fetchall()
                incident_ids = [str(row["incident_id"]) for row in old_incidents]
                if incident_ids:
                    placeholders = self._placeholders(incident_ids)
                    counts["alarm_events"] = connection.execute(
                        f"DELETE FROM alarm_source_events WHERE incident_id IN ({placeholders})",
                        incident_ids,
                    ).rowcount
                    counts["alarm_incidents"] = connection.execute(
                        f"DELETE FROM alarm_incidents WHERE status = 'closed' AND incident_id IN ({placeholders})",
                        incident_ids,
                    ).rowcount
                if alarm_report_ids:
                    placeholders = self._placeholders(alarm_report_ids)
                    counts["alarm_reports"] = connection.execute(
                        f"DELETE FROM alarm_reports WHERE report_id IN ({placeholders})",
                        alarm_report_ids,
                    ).rowcount

            if dispatch_cutoff is not None:
                counts["dispatches"] = connection.execute(
                    f"""
                    DELETE FROM cutting_dispatches
                    WHERE dispatch_id IN (
                        SELECT dispatch_id FROM cutting_dispatches
                        WHERE status IN ({self._placeholders(list(DISPATCH_TERMINAL_STATUSES))})
                          AND NOT {UNRESOLVED_DISPATCH_SQL}
                          AND updated_at <= %s
                        ORDER BY updated_at, dispatch_id
                        LIMIT %s
                    )
                    """,
                    (*DISPATCH_TERMINAL_STATUSES, dispatch_cutoff, batch_size),
                ).rowcount
                counts["download_records"] = connection.execute(
                    """
                    DELETE FROM cutting_downloads
                    WHERE download_id IN (
                        SELECT download_id FROM cutting_downloads
                        WHERE updated_at <= %s
                          AND (
                              status = 'failed'
                              OR payload LIKE '%%"file_deleted_at"%%'
                          )
                        ORDER BY updated_at, download_id
                        LIMIT %s
                    )
                    """,
                    (dispatch_cutoff, batch_size),
                ).rowcount

            if audit_cutoff is not None:
                counts["confirmation_audits"] = connection.execute(
                    """
                    DELETE FROM workshop_confirmation_audits
                    WHERE audit_id IN (
                        SELECT audit_id FROM workshop_confirmation_audits
                        WHERE operated_at <= %s
                        ORDER BY operated_at, audit_id
                        LIMIT %s
                    )
                    """,
                    (audit_cutoff, batch_size),
                ).rowcount
                counts["admin_audits"] = connection.execute(
                    """
                    DELETE FROM admin_role_audits
                    WHERE audit_id IN (
                        SELECT audit_id FROM admin_role_audits
                        WHERE operated_at <= %s
                        ORDER BY operated_at, audit_id
                        LIMIT %s
                    )
                    """,
                    (audit_cutoff, batch_size),
                ).rowcount
        return counts

    def list_file_deletions(self, limit: int) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM retention_file_deletions
                ORDER BY attempt_count, queued_at, relative_path
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def has_pending_file_deletions(self) -> bool:
        with self.connect() as connection:
            return connection.execute(
                "SELECT 1 FROM retention_file_deletions LIMIT 1"
            ).fetchone() is not None

    def complete_file_deletion(self, relative_path: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM retention_file_deletions WHERE relative_path = %s",
                (relative_path,),
            )

    def fail_file_deletion(self, relative_path: str, error: str, now: str) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE retention_file_deletions
                SET attempt_count = attempt_count + 1,
                    last_error = %s, updated_at = %s
                WHERE relative_path = %s
                """,
                (error[:500], now, relative_path),
            )

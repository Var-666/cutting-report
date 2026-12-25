from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from typing import Any, Iterable, LiteralString
from uuid import uuid4

from app.database.pdm_catalog import CATALOG_PUBLICATION_LOCK
from app.database.postgres import PostgresDatabase, PostgresRepository, lock_key, StateConnection


MACHINE_CLOCK_TOLERANCE = timedelta(minutes=1)
# The column is NOT NULL. Revision 0 belongs to the original catalog migrated by 022.
NO_CATALOG_REVISION = -1

DISPATCH_STATUSES = {
    "waiting_source",
    "ready",
    "downloading",
    "downloaded",
    "pushing",
    "sent",
    "download_failed",
    "push_failed",
    "cancelled",
}

ACTIVE_DISPATCH_STATUSES = {
    "waiting_source",
    "ready",
    "downloading",
    "downloaded",
    "pushing",
}

# Only an explicit, pre-effect upload rejection can release the file/machine
# identity. Legacy and uncertain failures must remain visible until reconciled.
UNRESOLVED_DISPATCH_SQL = """(
    status = 'push_failed' AND (
        COALESCE(stage, '') != 'upload_failed' OR remote_task_id IS NOT NULL
    )
)"""


def dispatch_retry_safe(item: dict[str, Any]) -> bool:
    if item["status"] != "push_failed":
        return False
    return item.get("stage") in (
        {"assign_failed", "uploaded"} if item.get("remote_task_id") else {"upload_failed"}
    )


@dataclass(frozen=True)
class DispatchGuard:
    statuses: tuple[str, ...]
    stage: str | None = None
    attempt_count: int | None = None
    claim_exclusive: bool = False
    catalog_revision: int | None = None


@dataclass(frozen=True)
class DispatchDownload:
    download_id: str
    file_size: int
    file_sha256: str
    catalog_revision: int | None = None


@dataclass(frozen=True)
class DispatchUpload:
    ship_no: str | None
    segment_name: str | None
    uploaded_file_name: str


@dataclass(frozen=True, kw_only=True)
class DispatchChange:
    status: str
    stage: str | None = None
    last_error: str | None = None
    remote_task_id: str | None = None
    increment_attempt: bool = False
    download: DispatchDownload | None = None
    upload: DispatchUpload | None = None


class DispatchRepository(PostgresRepository):
    def __init__(
        self,
        database: PostgresDatabase,
        *,
        connection: StateConnection | None = None,
    ) -> None:
        super().__init__(database, connection=connection)

    def initialize(self) -> None:
        with self.connect() as connection:
            self._sync_file_summaries(connection)

    @staticmethod
    def _sync_file_summaries(connection: StateConnection, dispatch_id: str | None = None) -> None:
        where = "WHERE dispatch_id = %s" if dispatch_id is not None else ""
        connection.execute(
            f"""
            INSERT INTO cutting_file_dispatch_status (
                document_id, version_id, dispatch_id, machine_ip, status, stage,
                created_at, updated_at, sent_at
            )
            SELECT document_id, COALESCE(version_id, ''), dispatch_id, machine_ip,
                   status, COALESCE(stage, 'created'), created_at, updated_at, sent_at
            FROM (
                SELECT *, ROW_NUMBER() OVER (
                    PARTITION BY document_id, COALESCE(version_id, '')
                    ORDER BY created_at DESC, updated_at DESC, dispatch_id DESC
                ) AS file_rank
                FROM cutting_dispatches
                {where}
            ) AS ranked WHERE file_rank = 1
            ON CONFLICT(document_id, version_id) DO UPDATE SET
                dispatch_id = excluded.dispatch_id,
                machine_ip = excluded.machine_ip,
                status = excluded.status,
                stage = excluded.stage,
                created_at = excluded.created_at,
                updated_at = excluded.updated_at,
                sent_at = excluded.sent_at
            WHERE excluded.dispatch_id = cutting_file_dispatch_status.dispatch_id
               OR (excluded.created_at, excluded.updated_at, excluded.dispatch_id) >
                  (cutting_file_dispatch_status.created_at,
                   cutting_file_dispatch_status.updated_at, cutting_file_dispatch_status.dispatch_id)
            """,
            (dispatch_id,) if dispatch_id is not None else (),
        )

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        item["is_simulation"] = bool(item["is_simulation"])
        return item

    @staticmethod
    def _active_row(
        connection: StateConnection,
        document_id: str,
        version_id: str | None,
        machine_ip: str,
        *,
        exclude_dispatch_id: str | None = None,
    ) -> dict[str, Any] | None:
        lock_key(connection, "dispatch-active:" + json.dumps([document_id, version_id or "", machine_ip]))
        placeholders = ", ".join("%s" for _ in ACTIVE_DISPATCH_STATUSES)
        return connection.execute(
            f"""
            SELECT * FROM cutting_dispatches
            WHERE document_id = %s
              AND COALESCE(version_id, '') = COALESCE(%s, '')
              AND machine_ip = %s
              AND (%s::text IS NULL OR dispatch_id != %s)
              AND (status IN ({placeholders}) OR {UNRESOLVED_DISPATCH_SQL})
            ORDER BY created_at DESC, dispatch_id DESC
            LIMIT 1
            """,
            (document_id, version_id, machine_ip, exclude_dispatch_id,
             exclude_dispatch_id, *sorted(ACTIVE_DISPATCH_STATUSES)),
        ).fetchone()

    @staticmethod
    def _insert(
        connection: StateConnection,
        dispatch_id: str,
        data: dict[str, Any],
        *,
        user: dict,
        now: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO cutting_dispatches (
                dispatch_id, document_id, project_id, project_name,
                catalog_id, catalog_title, version_id, version, document_no,
                relative_path, machine_ip, material, thickness, quantity,
                status, source_mode, is_simulation, created_by_id,
                created_by_name, created_at, updated_at, task_identifier,
                stage, attempt_count, download_id, file_size, file_sha256,
                ship_no, segment_name, file_location, catalog_revision
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                dispatch_id,
                data["document_id"],
                data["project_id"],
                data.get("project_name"),
                data.get("catalog_id"),
                data.get("catalog_title"),
                data.get("version_id"),
                data.get("version"),
                data["document_no"],
                data["relative_path"],
                data["machine_ip"],
                data.get("material"),
                data.get("thickness"),
                data["quantity"],
                data["status"],
                data["source_mode"],
                int(data.get("is_simulation", False)),
                user["user_id"],
                user["display_name"],
                now,
                now,
                dispatch_id,
                data.get("stage", "created"),
                0,
                data.get("download_id"),
                data.get("file_size"),
                data.get("file_sha256"),
                data.get("ship_no"),
                data.get("segment_name"),
                data.get("file_location"),
                data.get("catalog_revision", NO_CATALOG_REVISION),
            ),
        )
        DispatchRepository._sync_file_summaries(connection, dispatch_id)

    def create(self, data: dict[str, Any], *, user: dict, now: str) -> dict[str, Any]:
        if data["status"] not in DISPATCH_STATUSES:
            raise ValueError("不支持的派发状态")
        dispatch_id = f"dsp_{uuid4().hex[:18]}"
        with self.connect() as connection:
            self._insert(connection, dispatch_id, data, user=user, now=now)
        item = self.get(dispatch_id)
        if item is None:
            raise RuntimeError("派发任务保存失败")
        return item

    def create_unless_active(
        self,
        data: dict[str, Any],
        *,
        user: dict,
        now: str,
    ) -> tuple[dict[str, Any], bool]:
        """Atomically return an active duplicate or create a new dispatch."""
        if data["status"] not in DISPATCH_STATUSES:
            raise ValueError("不支持的派发状态")
        with self.connect() as connection:
            # Serializing this short decision transaction closes the race between
            # checking for an active task and inserting its replacement.
            existing = self._active_row(
                connection,
                data["document_id"],
                data.get("version_id"),
                data["machine_ip"],
            )
            if existing is not None:
                return self._decode(existing), False

            dispatch_id = f"dsp_{uuid4().hex[:18]}"
            self._insert(connection, dispatch_id, data, user=user, now=now)
            created = connection.execute(
                "SELECT * FROM cutting_dispatches WHERE dispatch_id = %s",
                (dispatch_id,),
            ).fetchone()
            if created is None:
                raise RuntimeError("派发任务保存失败")
            return self._decode(created), True

    def get(self, dispatch_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM cutting_dispatches WHERE dispatch_id = %s",
                (dispatch_id,),
            ).fetchone()
        return self._decode(row) if row else None

    @staticmethod
    def _history_filter(*, sent_start: str | None, sent_end: str | None,
                        machine_ip: str | None, date_type: str = "sent") -> tuple[LiteralString, list[str]]:
        clauses: list[LiteralString] = []
        parameters: list[str] = []
        if sent_start is not None and sent_end is not None:
            column = 'processing_finished_at' if date_type == 'completed' else 'sent_at'
            clauses.extend([f'{column} IS NOT NULL', 'is_simulation = 0',
                            f"state_timestamp({column}) >= %s::timestamp with time zone", f"state_timestamp({column}) < %s::timestamp with time zone"])
            parameters.extend([sent_start, sent_end])
        if machine_ip:
            clauses.append('machine_ip = %s')
            parameters.append(machine_ip)
        return (' WHERE ' + ' AND '.join(clauses) if clauses else ''), parameters

    def list(self, *, page: int, page_size: int, sent_start: str | None = None,
             sent_end: str | None = None, machine_ip: str | None = None, date_type: str = "sent") -> tuple[list[dict[str, Any]], int]:
        offset = (page - 1) * page_size
        where, parameters = self._history_filter(sent_start=sent_start, sent_end=sent_end, machine_ip=machine_ip, date_type=date_type)
        column = 'processing_finished_at' if date_type == 'completed' else 'sent_at'
        order = f'state_timestamp({column})' if sent_start is not None else 'created_at'
        with self.connect(repeatable_read=True) as connection:
            total = int(
                next(connection.execute(
                    'SELECT COUNT(*) AS count FROM cutting_dispatches' + where, parameters
                ))['count']
            )
            rows = connection.execute(
                f"""
                SELECT * FROM cutting_dispatches
                {where}
                ORDER BY {order} DESC, dispatch_id DESC
                LIMIT %s OFFSET %s
                """,
                (*parameters, page_size, offset),
            ).fetchall()
        return [self._decode(row) for row in rows], total

    def record_completion(self, *, task_identifier: str,
                          finished_at: str, finish_by: str, received_at: str) -> bool:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM cutting_dispatches WHERE task_identifier=%s LIMIT 2 FOR UPDATE",
                (task_identifier,),
            ).fetchall()
            if len(rows) != 1:
                return False
            item = rows[0]
            if item["is_simulation"] or not item["remote_task_id"]:
                return False
            received = datetime.fromisoformat(received_at)
            finished = datetime.fromisoformat(finished_at)
            earliest = datetime.fromisoformat(item["sent_at"] or item["created_at"])
            if not earliest - MACHINE_CLOCK_TOLERANCE <= finished <= received + MACHINE_CLOCK_TOLERANCE:
                return False
            if item["processing_finished_at"] is None:
                connection.execute("""UPDATE cutting_dispatches
                    SET processing_finished_at=%s, processing_finish_by=%s, completion_received_at=%s
                    WHERE dispatch_id=%s""", (finished_at, finish_by, received_at, item["dispatch_id"]))
            return True

    def processing_candidates(self, file_names: list[str]) -> list[dict[str, Any]]:
        with self.connect() as connection:
            return connection.execute("""
                SELECT d.document_no, d.version, d.relative_path, d.machine_ip, d.sent_at, d.processing_finished_at,
                       COALESCE(d.uploaded_file_name, dl.payload::jsonb->>'filename') AS filename
                FROM cutting_dispatches d
                LEFT JOIN cutting_downloads dl ON dl.download_id = d.download_id
                WHERE d.is_simulation = 0
                  AND (d.processing_finished_at IS NOT NULL OR d.sent_at IS NOT NULL OR d.status IN ('sent', 'pushing')
                       OR d.stage IN ('upload_unknown', 'assign_unknown', 'cancel_unknown')
                       OR (d.status = 'push_failed' AND d.stage IS NULL))
                  AND (COALESCE(d.uploaded_file_name, dl.payload::jsonb->>'filename') IS NULL
                       OR lower(COALESCE(d.uploaded_file_name, dl.payload::jsonb->>'filename')) = ANY(%s))
                """, (file_names,)).fetchall()

    def daily_dispatch_counts(self, *, sent_start: str, sent_end: str, timezone: str,
                          machine_ip: str | None) -> tuple[dict[str, int], dict[str, int], list[str]]:
        where, parameters = self._history_filter(sent_start=sent_start, sent_end=sent_end, machine_ip=machine_ip)
        completed_where, completed_parameters = self._history_filter(sent_start=sent_start, sent_end=sent_end,
            machine_ip=machine_ip, date_type='completed')
        with self.connect(repeatable_read=True) as connection:
            rows = connection.execute(
                "SELECT to_char(state_timestamp(sent_at) AT TIME ZONE %s, 'YYYY-MM-DD') AS day, COUNT(*) AS sent_count "
                'FROM cutting_dispatches' + where + ' GROUP BY day', (timezone, *parameters)).fetchall()
            completed = connection.execute(
                "SELECT to_char(state_timestamp(processing_finished_at) AT TIME ZONE %s, 'YYYY-MM-DD') AS day, COUNT(*) AS completed_count "
                'FROM cutting_dispatches' + completed_where + ' GROUP BY day', (timezone, *completed_parameters)).fetchall()
            machines = connection.execute('SELECT DISTINCT machine_ip FROM cutting_dispatches ORDER BY machine_ip').fetchall()
        return ({row['day']: int(row['sent_count']) for row in rows},
                {row['day']: int(row['completed_count']) for row in completed},
                [row['machine_ip'] for row in machines])

    def latest_for_files(self, files: Iterable[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
        keys = list(dict.fromkeys(files))
        if not keys:
            return {}
        placeholders = ", ".join("(%s, %s)" for _ in keys)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                WITH requested(document_id, version_id) AS (VALUES {placeholders})
                SELECT summary.* FROM requested
                JOIN cutting_file_dispatch_status AS summary
                  ON summary.document_id = requested.document_id
                 AND summary.version_id = requested.version_id
                """,
                tuple(value for key in keys for value in key),
            ).fetchall()
        return {(row["document_id"], row["version_id"]): dict(row) for row in rows}

    def transition(
        self, dispatch_id: str, guard: DispatchGuard, change: DispatchChange, *, now: str,
    ) -> dict[str, Any] | None:
        status = change.status
        download, upload = change.download, change.upload
        if status not in DISPATCH_STATUSES:
            raise ValueError("不支持的派发状态")
        expected_statuses = sorted(set(guard.statuses))
        if not expected_statuses:
            raise ValueError("必须指定允许迁移的原状态")
        placeholders = ", ".join("%s" for _ in expected_statuses)
        downloaded_at = now if status == "downloaded" else None
        sent_at = now if status == "sent" else None
        with self.connect() as connection:
            if guard.catalog_revision is not None:
                lock_key(connection, CATALOG_PUBLICATION_LOCK)
                current = connection.execute('''SELECT 1 FROM cutting_dispatches d
                    JOIN pdm_catalog_files f ON f.document_id=d.document_id AND f.version_id=d.version_id
                        AND f.payload->>'file_path'=d.relative_path AND f.catalog_revision=%s
                    WHERE d.dispatch_id=%s''', (guard.catalog_revision, dispatch_id)).fetchone()
                if current is None:
                    return None
            if guard.claim_exclusive:
                item = connection.execute(
                    "SELECT * FROM cutting_dispatches WHERE dispatch_id = %s", (dispatch_id,)
                ).fetchone()
                if item is None or self._active_row(
                    connection, item["document_id"], item["version_id"], item["machine_ip"],
                    exclude_dispatch_id=dispatch_id,
                ) is not None:
                    return None
            cursor = connection.execute(
                f"""
                UPDATE cutting_dispatches
                SET status = %s, updated_at = %s, last_error = %s,
                    remote_task_id = COALESCE(%s, remote_task_id),
                    stage = COALESCE(%s, stage),
                    download_id = COALESCE(%s, download_id),
                    catalog_revision = COALESCE(%s, catalog_revision),
                    file_size = COALESCE(%s, file_size),
                    file_sha256 = COALESCE(%s, file_sha256),
                    ship_no = COALESCE(%s, ship_no),
                    segment_name = CASE WHEN %s::text IS NOT NULL THEN %s ELSE COALESCE(%s, segment_name) END,
                    uploaded_file_name = COALESCE(%s, uploaded_file_name),
                    attempt_count = attempt_count + %s,
                    attempted_at = CASE WHEN %s = 1 THEN %s ELSE attempted_at END,
                    downloaded_at = COALESCE(%s, downloaded_at),
                    sent_at = COALESCE(sent_at, %s)
                WHERE dispatch_id = %s AND status IN ({placeholders})
                  AND (%s::text IS NULL OR stage = %s)
                  AND (%s::text IS NULL OR attempt_count = %s)
                """,
                (
                    status,
                    now,
                    change.last_error,
                    change.remote_task_id,
                    change.stage,
                    download.download_id if download else None,
                    download.catalog_revision if download else None,
                    download.file_size if download else None,
                    download.file_sha256 if download else None,
                    upload.ship_no if upload else None,
                    upload.uploaded_file_name if upload else None,
                    upload.segment_name if upload else None,
                    upload.segment_name if upload else None,
                    upload.uploaded_file_name if upload else None,
                    int(change.increment_attempt),
                    int(change.increment_attempt),
                    now,
                    downloaded_at,
                    sent_at,
                    dispatch_id,
                    *expected_statuses,
                    guard.stage,
                    guard.stage,
                    guard.attempt_count,
                    guard.attempt_count,
                ),
            )
            if cursor.rowcount != 1:
                return None
            row = connection.execute(
                "SELECT * FROM cutting_dispatches WHERE dispatch_id = %s", (dispatch_id,)
            ).fetchone()
            assert row is not None
            self._sync_file_summaries(connection, dispatch_id)
            return self._decode(row)

    def recover_interrupted(self, now: str) -> None:
        """Fail closed after a restart; never re-upload an uncertain request."""
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE cutting_dispatches
                SET status = CASE
                        WHEN status = 'downloading' THEN 'download_failed'
                        ELSE 'push_failed'
                    END,
                    stage = CASE
                        WHEN status = 'downloading' THEN 'download_interrupted'
                        WHEN stage = 'cancelling' THEN 'cancel_unknown'
                        WHEN remote_task_id IS NOT NULL AND stage = 'uploaded' THEN 'assign_failed'
                        WHEN remote_task_id IS NOT NULL THEN 'assign_unknown'
                        ELSE 'upload_unknown'
                    END,
                    last_error = CASE
                        WHEN status = 'downloading'
                            THEN '服务重启中断文件准备，可安全重试下载'
                        WHEN stage = 'cancelling'
                            THEN '服务重启中断取消，远端结果未知，禁止盲目重复执行'
                        WHEN remote_task_id IS NOT NULL AND stage = 'uploaded'
                            THEN '文件已上传，尚未开始指派，可安全重试指派'
                        WHEN remote_task_id IS NOT NULL
                            THEN '服务重启中断机床指派，远端结果未知，禁止盲目重复指派'
                        ELSE '服务重启发生在上传阶段，远端结果未知，禁止自动重复上传'
                    END,
                    updated_at = %s
                WHERE status IN ('downloading', 'pushing')
                """,
                (now,),
            )
            if cursor.rowcount:
                self._sync_file_summaries(connection)

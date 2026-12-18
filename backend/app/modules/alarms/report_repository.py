from __future__ import annotations

import json
from datetime import datetime
from typing import Any, LiteralString, NamedTuple

from app.database.postgres import PostgresDatabase, PostgresRepository, lock_key, StateConnection
from app.modules.alarms.leases import AlarmLeaseLostError, require_alarm_lease


class AlarmScope(NamedTuple):
    device_id: str | None
    machine: str | None
    source: str
    cutoff: str | None


SCOPES: LiteralString = """unnest(%s::text[], %s::text[], %s::text[], %s::text[])
    AS s(device_id, machine, source, cutoff)"""


def scope_parameters(scopes: list[AlarmScope]) -> tuple[list, ...]:
    return tuple(map(list, zip(*scopes, strict=True)))


INCIDENTS: LiteralString = f"""
    FROM alarm_incidents i JOIN {SCOPES}
      ON (s.machine IS NULL OR sqlite_nocase(i.machine_no) = sqlite_nocase(s.machine))
     AND (s.cutoff IS NULL OR i.first_start_time >= s.cutoff)
     AND EXISTS (SELECT 1 FROM alarm_source_events e
                 WHERE e.incident_id = i.incident_id AND e.source_name = s.source)
"""


REPORTS: LiteralString = f"""
    FROM alarm_reports r JOIN {SCOPES}
      ON r.source_name = s.source
     AND (s.machine IS NULL OR sqlite_nocase(r.machine_no) = sqlite_nocase(s.machine))
    WHERE s.cutoff IS NULL OR EXISTS (
        SELECT 1 FROM alarm_incidents i
        WHERE i.pdf_report_id = r.report_id AND i.first_start_time >= s.cutoff
    ) OR (
        r.status IN ('generating', 'failed')
        AND substr(r.created_at, 1, 19) >= replace(substr(s.cutoff, 1, 19), ' ', 'T')
    )
"""


REPORT_OWNER: LiteralString = """source_name = %s
    AND (%s::text IS NULL OR sqlite_nocase(machine_no) = sqlite_nocase(%s))"""


class AlarmReportRepository(PostgresRepository):
    def __init__(
        self,
        database: PostgresDatabase,
        *,
        connection: StateConnection | None = None,
        machine_no: str | None = None,
        source_name: str,
    ) -> None:
        super().__init__(database, connection=connection)
        self.machine_no = machine_no
        self.source_name = source_name
        self._owner = (source_name, machine_no, machine_no)

    def recover_interrupted_reports(self, owner: str, now: datetime, limit: int = 100) -> int:
        with self.connect() as connection:
            require_alarm_lease(connection, owner, now, self.source_name)
            rows = connection.execute(
                f"""SELECT report_id FROM alarm_reports WHERE {REPORT_OWNER} AND status = 'generating'
                   AND (execution_owner IS NULL OR execution_owner != %s)
                   ORDER BY created_at, report_id LIMIT %s""", (*self._owner, owner, limit),
            ).fetchall()
            for row in rows:
                connection.execute(
                    """UPDATE alarm_reports SET status = 'failed', execution_owner = NULL,
                       error_message = '报告生成中断，已恢复待处理事件' WHERE report_id = %s""",
                    (row["report_id"],),
                )
                connection.execute("UPDATE alarm_incidents SET pdf_report_id = NULL WHERE pdf_report_id = %s",
                                   (row["report_id"],))
        return len(rows)

    def list_unreported_incidents(
        self, limit: int = 100, *, monitor_start_at: str | None = None
    ) -> list[dict[str, Any]]:
        scope = AlarmScope(None, self.machine_no, self.source_name, monitor_start_at)
        with self.connect() as connection:
            return connection.execute(f"""
                SELECT i.* {INCIDENTS} WHERE i.pdf_report_id IS NULL
                ORDER BY i.first_seen_at, i.incident_id LIMIT %s
            """, (*scope_parameters([scope]), limit)).fetchall()

    def reserve_report(
        self,
        *,
        proposed_report_id: str,
        emission_key: str,
        machine_no: str,
        incident_ids: list[str],
        now: str,
        lease_owner: str | None = None,
        lease_now: datetime | None = None,
    ) -> str:
        payload = json.dumps(incident_ids, ensure_ascii=False)
        with self.connect() as connection:
            lock_key(connection, "alarm-source:" + self.source_name)
            if lease_owner is not None:
                require_alarm_lease(connection, lease_owner, lease_now or datetime.fromisoformat(now), self.source_name)
            existing = connection.execute(
                f"SELECT report_id, execution_owner FROM alarm_reports WHERE {REPORT_OWNER} AND emission_key = %s",
                (*self._owner, emission_key),
            ).fetchone()
            if existing and existing["execution_owner"] is not None and lease_owner is None:
                raise AlarmLeaseLostError("已认领的告警报告必须提供执行所有权")
            report_id = str(existing["report_id"]) if existing else proposed_report_id
            if existing:
                connection.execute(
                    """
                    UPDATE alarm_reports
                    SET status = 'generating', error_message = NULL, execution_owner = %s
                    WHERE report_id = %s AND status != 'completed'
                    """,
                    (lease_owner, report_id),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO alarm_reports (
                        report_id, emission_key, status, machine_no, source_name,
                        incident_ids_json, created_at, execution_owner
                    ) VALUES (%s, %s, 'generating', %s, %s, %s, %s, %s)
                    """,
                    (report_id, emission_key, self.machine_no or machine_no, self.source_name, payload, now, lease_owner),
                )
            scope = AlarmScope(None, self.machine_no, self.source_name, None)
            linked = connection.execute(
                f"""
                UPDATE alarm_incidents SET pdf_report_id = COALESCE(pdf_report_id, %s)
                WHERE incident_id IN (SELECT i.incident_id {INCIDENTS} WHERE i.incident_id = ANY(%s))
                """,
                (report_id, *scope_parameters([scope]), incident_ids),
            )
            if linked.rowcount != len(incident_ids):
                raise ValueError("告警报告包含不属于当前设备或来源的事件")
        return report_id

    def complete_report(
        self,
        report_id: str,
        *,
        analysis: dict[str, Any],
        html_relative_path: str,
        pdf_relative_path: str,
        pdf_filename: str,
        file_size: int,
        sha256: str,
        model_status: str,
        completed_at: str,
        lease_owner: str | None = None,
        lease_now: datetime | None = None,
    ) -> None:
        with self.connect() as connection:
            if lease_owner is not None:
                require_alarm_lease(connection, lease_owner, lease_now or datetime.fromisoformat(completed_at), self.source_name)
            updated = connection.execute(
                f"""
                UPDATE alarm_reports
                SET status = 'completed', analysis_json = %s, html_relative_path = %s,
                    pdf_relative_path = %s, pdf_filename = %s, file_size = %s, sha256 = %s,
                    model_status = %s, error_message = NULL, completed_at = %s
                WHERE {REPORT_OWNER} AND report_id = %s AND status = 'generating' AND execution_owner IS NOT DISTINCT FROM %s
                """,
                (
                    json.dumps(analysis, ensure_ascii=False),
                    html_relative_path,
                    pdf_relative_path,
                    pdf_filename,
                    file_size,
                    sha256,
                    model_status,
                    completed_at,
                    *self._owner,
                    report_id,
                    lease_owner,
                ),
            )
            if updated.rowcount != 1:
                raise AlarmLeaseLostError("告警报告已被其他执行接管或完成")

    def fail_report(self, report_id: str, error: str, *, lease_owner: str | None = None,
                    lease_now: datetime | None = None) -> None:
        with self.connect() as connection:
            if lease_owner is not None:
                if lease_now is None:
                    raise ValueError("写入租约执行失败必须提供当前时间")
                require_alarm_lease(connection, lease_owner, lease_now, self.source_name)
            updated = connection.execute(
                f"""
                UPDATE alarm_reports SET status = 'failed', error_message = %s
                WHERE {REPORT_OWNER} AND report_id = %s AND status = 'generating' AND execution_owner IS NOT DISTINCT FROM %s
                """,
                (error[:500], *self._owner, report_id, lease_owner),
            )
            if updated.rowcount != 1:
                raise AlarmLeaseLostError("告警报告已被其他执行接管或完成")
            connection.execute(
                """
                UPDATE alarm_incidents SET pdf_report_id = NULL
                WHERE pdf_report_id = %s
                """,
                (report_id,),
            )

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT * FROM alarm_reports WHERE {REPORT_OWNER} AND report_id = %s", (*self._owner, report_id),
            ).fetchone()
        return self._decode_report(row) if row is not None else None

    def list_reports(
        self, limit: int = 50, *, monitor_start_at: str | None = None
    ) -> list[dict[str, Any]]:
        scope = AlarmScope(None, self.machine_no, self.source_name, monitor_start_at)
        with self.connect() as connection:
            rows = connection.execute(f"""
                SELECT r.* {REPORTS}
                ORDER BY r.created_at DESC, r.report_id DESC LIMIT %s
            """, (*scope_parameters([scope]), limit)).fetchall()
        return [self._decode_report(row) for row in rows]

    def page_reports(self, *, monitor_start_at: str | None, page: int, page_size: int) -> dict:
        scope = AlarmScope(None, self.machine_no, self.source_name, monitor_start_at)
        with self.connect(repeatable_read=True) as connection:
            return report_page(connection, [scope], page, page_size)

    @staticmethod
    def _decode_report(row: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        del item["source_name"]
        item["incident_ids"] = json.loads(item.pop("incident_ids_json"))
        item["analysis"] = (
            json.loads(item.pop("analysis_json")) if item.get("analysis_json") else None
        )
        item.pop("analysis_json", None)
        return item


def report_activity(connection: StateConnection, scopes: list[AlarmScope]) -> tuple[dict | None, bool]:
    # Keep the existing history window of 50 reports per device, independent of the visible page.
    row = connection.execute(f"""
        SELECT recent.*, bool_or(status = 'generating') OVER () AS generating FROM (
            SELECT r.*, s.device_id, row_number() OVER (
                PARTITION BY s.device_id ORDER BY r.created_at DESC, r.report_id DESC
            ) AS position
            {REPORTS}
        ) recent
        WHERE position <= 50 AND (status = 'generating' OR
              (status = 'completed' AND model_status = 'model' AND analysis_json IS NOT NULL))
        ORDER BY (status = 'completed') DESC, COALESCE(completed_at, created_at)::timestamptz DESC,
                 report_id DESC LIMIT 1
    """, scope_parameters(scopes)).fetchone()
    if row is None:
        return None, False
    latest = AlarmReportRepository._decode_report(row) if row['status'] == 'completed' else None
    return latest, row['generating']


def report_page(connection: StateConnection, scopes: list[AlarmScope], page: int, page_size: int) -> dict:
    values = scope_parameters(scopes)
    summary = connection.execute(f'''
        SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE r.status = 'completed') AS completed_count
        {REPORTS}
    ''', values).fetchone()
    assert summary is not None
    total = summary['total']
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    rows = connection.execute(f'''
        SELECT r.*, s.device_id {REPORTS}
        ORDER BY r.created_at DESC, r.report_id DESC LIMIT %s OFFSET %s
    ''', (*values, page_size, (page - 1) * page_size)).fetchall()
    return dict(items=[AlarmReportRepository._decode_report(row) for row in rows], page=page,
                page_size=page_size, page_count=pages, total=total, completed_count=summary['completed_count'])

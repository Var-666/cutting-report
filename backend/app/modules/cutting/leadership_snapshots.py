from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from pydantic import TypeAdapter

from app.database.postgres import PostgresDatabase, PostgresRepository
from app.models.domain import LeadershipPeriodRecord, ProjectDistributionRecord


@dataclass(slots=True)
class LeadershipMonthSnapshot:
    report_month: date
    daily_records: list[LeadershipPeriodRecord]
    project_distribution: list[ProjectDistributionRecord]
    total: LeadershipPeriodRecord
    data_as_of: datetime
    refreshed_at: datetime
    expires_at: datetime
    query_duration_ms: int
    source_fingerprint: str
    snapshot_version: int


_PERIOD = TypeAdapter(LeadershipPeriodRecord)
_DAILY = TypeAdapter(list[LeadershipPeriodRecord])
_PROJECTS = TypeAdapter(list[ProjectDistributionRecord])


class LeadershipSnapshotRepository(PostgresRepository):
    def __init__(self, database: PostgresDatabase) -> None:
        super().__init__(database)


    def get(
        self,
        report_month: date,
        *,
        source_fingerprint: str,
        snapshot_version: int,
    ) -> LeadershipMonthSnapshot | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM leadership_month_snapshots
                WHERE report_month = %s
                  AND source_fingerprint = %s
                  AND snapshot_version = %s
                """,
                (report_month.isoformat(), source_fingerprint, snapshot_version),
            ).fetchone()
        return self._from_row(row) if row is not None else None

    def get_many(
        self,
        report_months: list[date],
        *,
        source_fingerprint: str,
        snapshot_version: int,
    ) -> dict[date, LeadershipMonthSnapshot]:
        if not report_months:
            return {}
        placeholders = ",".join("%s" for _ in report_months)
        parameters = (*(month.isoformat() for month in report_months), source_fingerprint, snapshot_version)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM leadership_month_snapshots
                WHERE report_month IN ({placeholders})
                  AND source_fingerprint = %s
                  AND snapshot_version = %s
                """,
                parameters,
            ).fetchall()
        snapshots = [self._from_row(row) for row in rows]
        return {snapshot.report_month: snapshot for snapshot in snapshots}

    def upsert_many(self, snapshots: list[LeadershipMonthSnapshot]) -> None:
        if not snapshots:
            return
        rows = [
            (
                snapshot.report_month.isoformat(),
                _DAILY.dump_json(snapshot.daily_records).decode(),
                _PROJECTS.dump_json(snapshot.project_distribution).decode(),
                _PERIOD.dump_json(snapshot.total).decode(),
                snapshot.data_as_of.isoformat(),
                snapshot.refreshed_at.isoformat(),
                snapshot.expires_at.isoformat(),
                snapshot.query_duration_ms,
                snapshot.source_fingerprint,
                snapshot.snapshot_version,
            )
            for snapshot in snapshots
        ]
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.executemany(
                """
                    INSERT INTO leadership_month_snapshots (
                        report_month, daily_json, project_json, total_json,
                        data_as_of, refreshed_at, expires_at, query_duration_ms,
                        source_fingerprint, snapshot_version
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT(report_month, source_fingerprint) DO UPDATE SET
                        daily_json = excluded.daily_json,
                        project_json = excluded.project_json,
                        total_json = excluded.total_json,
                        data_as_of = excluded.data_as_of,
                        refreshed_at = excluded.refreshed_at,
                        expires_at = excluded.expires_at,
                        query_duration_ms = excluded.query_duration_ms,
                        source_fingerprint = excluded.source_fingerprint,
                        snapshot_version = excluded.snapshot_version
                    """,
                rows,
            )

    @staticmethod
    def _from_row(row) -> LeadershipMonthSnapshot:
        return LeadershipMonthSnapshot(
            report_month=date.fromisoformat(row["report_month"]),
            daily_records=_DAILY.validate_json(row["daily_json"]),
            project_distribution=_PROJECTS.validate_json(row["project_json"]),
            total=_PERIOD.validate_json(row["total_json"]),
            data_as_of=datetime.fromisoformat(row["data_as_of"]),
            refreshed_at=datetime.fromisoformat(row["refreshed_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            query_duration_ms=int(row["query_duration_ms"]),
            source_fingerprint=row["source_fingerprint"],
            snapshot_version=int(row["snapshot_version"]),
        )

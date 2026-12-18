"""Read-only SQL Server queries for cutting reports."""
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.database.sqlserver import SqlServerClient, SqlServerConfigurationError
from app.models.domain import ReportFilter


QUERY_DIR = Path(__file__).with_name('queries')


def decimal_value(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    return Decimal(str(value))


class CuttingQueryRepository:
    def __init__(self, client: SqlServerClient | None, machine_no: str) -> None:
        self.client = client
        self.machine_no = machine_no

    def _source(self) -> SqlServerClient:
        if self.client is None:
            raise SqlServerConfigurationError('切割生产数据源未配置')
        return self.client

    def report_rows(self, name: str, parameters: tuple) -> list[dict[str, Any]]:
        sql = (QUERY_DIR / name).read_text(encoding="utf-8")
        if "TODO:" in sql:
            raise SqlServerConfigurationError(
                f"{name} 尚未映射实际 SQL Server 表结构，不能关闭演示模式"
            )
        return self._source().fetch_all(sql, parameters)

    def leadership_result_sets(self, range_start: date, range_end: date) -> list[list[dict[str, Any]]]:
        return self._source().fetch_result_sets(
            (QUERY_DIR / "leadership_report.sql").read_text(encoding="utf-8"),
            (self.machine_no, range_start, range_end),
        )

    def list_projects(self, filters: ReportFilter) -> list[dict[str, Any]]:
        return self._source().fetch_all(
            (QUERY_DIR / 'list_projects.sql').read_text(encoding='utf-8'),
            (self.machine_no, filters.start_date, filters.end_exclusive),
        )

    def list_ships(self, filters: ReportFilter) -> list[dict[str, Any]]:
        return self._source().fetch_all(
            (QUERY_DIR / 'list_ships.sql').read_text(encoding='utf-8'),
            (self.machine_no, filters.start_date, filters.end_exclusive, filters.project_code, filters.project_code),
        )

    def latest_production_date(self, on_or_before: date) -> date | None:
        rows = self._source().fetch_all(
            (QUERY_DIR / 'latest_production_date.sql').read_text(encoding='utf-8'),
            (self.machine_no, on_or_before),
        )
        if not rows or rows[0]['latest_date'] is None:
            return None
        value = rows[0]['latest_date']
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value)[:10])

    def cutting_closing_totals(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return self._source().fetch_all(
            (QUERY_DIR / 'cutting_closing_days.sql').read_text(encoding='utf-8'),
            (self.machine_no, start.replace(tzinfo=None), end.replace(tzinfo=None)),
        )

    def task_completion_dates(self, task_ids: list[str]) -> dict[str, date]:
        dates: dict[str, date] = {}
        for offset in range(0, len(task_ids), 500):
            batch = task_ids[offset:offset + 500]
            rows = self._source().fetch_all(f'''SELECT CONVERT(varchar(64), TASK_ID) AS task_id,
                TRY_CONVERT(date, NULLIF(LTRIM(RTRIM(CONVERT(varchar(64), END_TIME, 126))), '')) AS production_date FROM dbo.task
                WHERE UPPER(LTRIM(RTRIM(MACHINE_NO)))=UPPER(?) AND STATUS=2
                  AND COALESCE(WORK_TIME,0)>=0 AND TASK_ID IN ({','.join('?' for _ in batch)})''',
                (self.machine_no, *batch))
            for row in rows:
                value = row['production_date']
                if value is not None:
                    value = value.date() if isinstance(value, datetime) else date.fromisoformat(str(value)[:10])
                    task_id = str(row['task_id'])
                    if task_id in dates and dates[task_id] != value:
                        raise ValueError('同一任务存在冲突结束日期，拒绝校正')
                    dates[task_id] = value
        return dates

from datetime import date, datetime
from itertools import groupby
from operator import itemgetter

from pydantic import BaseModel, Field

from app.core.report_deadline import ReportOperationTimeout
from app.core.request_cancellation import SqlRequestCancelled
from app.core.sql_capacity import SqlCapacityError
from app.database.sqlserver import SqlServerClient, sqlserver_driver_errors


class ProfileCuttingSourceUnavailable(RuntimeError):
    pass


class CompletedLot(BaseModel):
    lot_no: str
    task_names: list[str] = Field(default_factory=list)
    ship_no: str | None = None
    ship_name: str | None = None
    section_no: str | None = None
    started_at: datetime | None
    completed_at: datetime
    min_part_count: int | None
    max_part_count: int | None
    min_hole_count: int | None
    max_hole_count: int | None
    min_cut_length_mm: int | None
    max_cut_length_mm: int | None


# Find candidate lots in the selected period, then check their complete history.
# A repeated completion in the selected period must not move an earlier lot into it.
PERIOD_LOTS = """
WITH period_lots AS (
    SELECT DISTINCT [KeyCode3] AS lot_no
    FROM [dbo].[record001]
    WHERE [RawCondition] = 2
      AND [stime] >= ? AND [stime] < ?
      AND LTRIM(RTRIM([KeyCode3])) <> ''
)
"""
LOT_TOTALS = """
SELECT RTRIM(p.lot_no) AS lot_no,
       MIN(CASE WHEN r.[RawCondition] = 1 THEN r.[stime] END) AS started_at,
       MIN(CASE WHEN r.[RawCondition] = 2 THEN r.[stime] END) AS completed_at,
       MIN(CASE WHEN r.[RawCondition] = 2 THEN r.[RawPartCount] END) AS min_part_count,
       MAX(CASE WHEN r.[RawCondition] = 2 THEN r.[RawPartCount] END) AS max_part_count,
       MIN(CASE WHEN r.[RawCondition] = 2 THEN r.[RawHoleCount] END) AS min_hole_count,
       MAX(CASE WHEN r.[RawCondition] = 2 THEN r.[RawHoleCount] END) AS max_hole_count,
       MIN(CASE WHEN r.[RawCondition] = 2 THEN r.[CutLength] END) AS min_cut_length_mm,
       MAX(CASE WHEN r.[RawCondition] = 2 THEN r.[CutLength] END) AS max_cut_length_mm
FROM [dbo].[record001] AS r
JOIN period_lots AS p ON r.[KeyCode3] = p.lot_no
WHERE r.[RawCondition] IN (1, 2) AND r.[stime] IS NOT NULL
GROUP BY p.lot_no
HAVING MIN(CASE WHEN r.[RawCondition] = 2 THEN r.[stime] END) >= ?
"""
COMPLETED_LOTS = f"""{PERIOD_LOTS}{LOT_TOTALS}
ORDER BY completed_at DESC, p.lot_no
"""
COMPLETED_LOTS_WITH_DETAILS = f"""{PERIOD_LOTS},
completed_lots AS ({LOT_TOTALS})
SELECT DISTINCT c.*,
       NULLIF(LTRIM(RTRIM(r.[KeyCode1])), '') AS task_name,
       NULLIF(LTRIM(RTRIM(r.[KeyCode4])), '') AS ship_no,
       NULLIF(LTRIM(RTRIM(r.[KeyCode5])), '') AS ship_name,
       NULLIF(LTRIM(RTRIM(r.[KeyCode6])), '') AS section_no
FROM completed_lots AS c
JOIN [dbo].[record001] AS r ON r.[KeyCode3] = c.lot_no
WHERE r.[RawCondition] IN (1, 2) AND r.[stime] IS NOT NULL
ORDER BY c.completed_at DESC, c.lot_no
"""


def agreed_detail(rows: list[dict], key: str) -> str | None:
    values = {row[key] for row in rows if row[key] is not None}
    return str(values.pop()) if len(values) == 1 else None


class ProfileCuttingRepository:
    def __init__(self, client: SqlServerClient) -> None:
        self.client = client

    def completed_lots(self, start: date, end_exclusive: date, *, include_details: bool = False) -> list[CompletedLot]:
        sql = COMPLETED_LOTS_WITH_DETAILS if include_details else COMPLETED_LOTS
        try:
            rows = self.client.fetch_all(sql, (start, end_exclusive, start))
        except (SqlRequestCancelled, SqlCapacityError, ReportOperationTimeout):
            raise
        except (RuntimeError, OSError, *sqlserver_driver_errors()):
            raise ProfileCuttingSourceUnavailable('型材切割数据源暂不可用，请稍后重试') from None
        if not include_details:
            return [CompletedLot.model_validate(row) for row in rows]
        lots = []
        for _lot_no, group in groupby(rows, key=itemgetter('lot_no')):
            details = list(group)
            lots.append(CompletedLot.model_validate({
                **details[0],
                'task_names': sorted({row['task_name'] for row in details if row['task_name'] is not None}),
                'ship_no': agreed_detail(details, 'ship_no'),
                'ship_name': agreed_detail(details, 'ship_name'),
                'section_no': agreed_detail(details, 'section_no'),
            }))
        return lots

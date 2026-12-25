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
    SELECT DISTINCT LTRIM(RTRIM([KeyCode3])) AS lot_no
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
JOIN period_lots AS p ON LTRIM(RTRIM(r.[KeyCode3])) = p.lot_no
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
JOIN [dbo].[record001] AS r ON LTRIM(RTRIM(r.[KeyCode3])) = c.lot_no
WHERE r.[RawCondition] IN (1, 2) AND r.[stime] IS NOT NULL
ORDER BY c.completed_at DESC, c.lot_no
"""


def agreed_detail(rows: list[dict], key: str) -> str | None:
    values = {row[key] for row in rows if row[key] is not None}
    return str(values.pop()) if len(values) == 1 else None


# Collapse continuous samples at the source. A missing end never extends to the next sample.
MACHINE_SPANS = """
WITH edges AS (
    SELECT devicenumber AS machine, stime AS stamp, MAX(etime) AS finish,
           CASE WHEN MIN(EquipmentState) = MAX(EquipmentState) THEN MIN(EquipmentState) END AS code,
           LAG(MAX(etime)) OVER (PARTITION BY devicenumber ORDER BY stime) AS prev_end,
           LAG(CASE WHEN MIN(EquipmentState) = MAX(EquipmentState) THEN MIN(EquipmentState) END)
             OVER (PARTITION BY devicenumber ORDER BY stime) AS prev_code
    FROM dbo.record001
    WHERE (stime >= ? AND stime < ?) OR (stime < ? AND etime > ?)
    GROUP BY devicenumber, stime
), islands AS (
    SELECT *, SUM(CASE WHEN prev_end = stamp AND code = prev_code AND finish > stamp THEN 0 ELSE 1 END)
           OVER (PARTITION BY machine ORDER BY stamp ROWS UNBOUNDED PRECEDING) AS segment
    FROM edges
), spans AS (
    SELECT machine, code, MIN(stamp) AS began, MAX(stamp) AS sampled, MAX(finish) AS finish,
           LEAD(MIN(stamp)) OVER (PARTITION BY machine ORDER BY segment) AS next_stamp
    FROM islands GROUP BY machine, segment, code
)
SELECT machine, code, began, sampled, CASE WHEN finish > next_stamp THEN next_stamp ELSE finish END AS ended
FROM spans ORDER BY machine, began
"""

# Reduce repeated samples to first events before transferring rows. Anchor length to
# that first instant: a later rework must not revise the previous month's output.
PART_EVENTS = """
WITH lengths AS (
    SELECT LTRIM(RTRIM(KeyCode3)) AS lot_no, LTRIM(RTRIM(KeyCode2)) AS part_no, stime,
           CASE WHEN MIN(Dou11) = MAX(Dou11) AND MIN(Dou11) >= 0 AND COUNT(Dou11) = COUNT(*)
                THEN MIN(Dou11) END AS length_mm
    FROM dbo.record001 WHERE stime >= ? AND stime < ? AND WorkpieceCondition = 2
    GROUP BY LTRIM(RTRIM(KeyCode3)), LTRIM(RTRIM(KeyCode2)), stime
), parts AS (
    SELECT LTRIM(RTRIM(KeyCode3)) AS lot_no, LTRIM(RTRIM(KeyCode2)) AS part_no,
           MIN(CASE WHEN WorkpieceCondition = 2 THEN stime END) AS done_at,
           MIN(CASE WHEN WorkpieceCondition = 3 THEN stime END) AS abnormal_at,
           MIN(CASE WHEN WorkpieceCondition = 4 THEN stime END) AS unfinished_at
    FROM dbo.record001
    WHERE stime < ? AND WorkpieceCondition IN (2,3,4)
      AND LTRIM(RTRIM(KeyCode2)) <> '' AND LTRIM(RTRIM(KeyCode3)) <> ''
      AND LTRIM(RTRIM(KeyCode3)) IN (
          SELECT LTRIM(RTRIM(KeyCode3)) FROM dbo.record001
          WHERE stime >= ? AND stime < ? AND WorkpieceCondition IN (2,3,4)
            AND LTRIM(RTRIM(KeyCode2)) <> ''
      )
    GROUP BY LTRIM(RTRIM(KeyCode3)), LTRIM(RTRIM(KeyCode2))
)
SELECT p.lot_no, done_at, abnormal_at, unfinished_at, l.length_mm, 0 AS unidentified, NULL AS sampled
FROM parts p LEFT JOIN lengths l ON l.stime = p.done_at AND l.lot_no = p.lot_no AND l.part_no = p.part_no
WHERE done_at >= ? OR abnormal_at >= ? OR unfinished_at >= ?
UNION ALL
SELECT NULL, NULL, NULL, NULL, NULL, COUNT(*), stime
FROM dbo.record001
WHERE stime >= ? AND stime < ? AND WorkpieceCondition IN (2,3,4)
  AND (NULLIF(LTRIM(RTRIM(KeyCode2)), '') IS NULL OR NULLIF(LTRIM(RTRIM(KeyCode3)), '') IS NULL)
GROUP BY stime
"""

# Only lots with activity in the requested period qualify. Use their full history
# through the period end for cumulative progress and part-specific repairs.
TASK_PROGRESS = """
WITH task_records AS (
    SELECT LTRIM(RTRIM(KeyCode3)) AS lot_no, NULLIF(LTRIM(RTRIM(KeyCode2)), '') AS part_no,
           stime, RawCondition, RawPartCount, WorkpieceCondition, EquipmentState,
           KeyCode1, KeyCode4, KeyCode5, KeyCode6
    FROM dbo.record001
    WHERE stime < ? AND LTRIM(RTRIM(KeyCode3)) <> ''
      AND (RawCondition IN (1,2) OR WorkpieceCondition IN (2,3,4)
           OR (EquipmentState = 1 AND WorkpieceCondition = 1))
), pieces AS (
    SELECT lot_no, part_no,
           MIN(CASE WHEN RawCondition = 2 THEN stime END) AS completed_at,
           MIN(CASE WHEN RawCondition = 1 OR (EquipmentState = 1 AND WorkpieceCondition = 1)
                    THEN stime END) AS started_at,
           MAX(stime) AS last_seen,
           MIN(RawPartCount) AS min_count, MAX(RawPartCount) AS max_count,
           MAX(CASE WHEN WorkpieceCondition = 2 THEN stime END) AS done_at,
           MAX(CASE WHEN WorkpieceCondition IN (3,4) THEN stime END) AS abnormal_at,
           MIN(NULLIF(RTRIM(KeyCode1),'')) AS task_name,
           MIN(KeyCode4) AS ship_min, MAX(KeyCode4) AS ship_max,
           MIN(KeyCode5) AS name_min, MAX(KeyCode5) AS name_max,
           MIN(KeyCode6) AS section_min, MAX(KeyCode6) AS section_max
    FROM task_records
    WHERE lot_no IN (SELECT lot_no FROM task_records WHERE stime >= ?)
    GROUP BY lot_no, part_no
)
SELECT lot_no, MIN(completed_at) AS completed_at, MIN(started_at) AS started_at,
       MAX(last_seen) AS last_seen,
       CASE WHEN MIN(min_count) = MAX(max_count) AND MIN(min_count) > 0 THEN MAX(max_count) END AS part_count,
       COUNT(CASE WHEN done_at IS NOT NULL THEN part_no END) AS done,
       MAX(CASE WHEN part_no IS NULL AND (done_at IS NOT NULL OR abnormal_at IS NOT NULL) THEN 1 ELSE 0 END) AS missing_id,
       MAX(CASE WHEN done_at IS NOT NULL OR abnormal_at IS NOT NULL THEN 1 ELSE 0 END) AS has_events,
       MAX(CASE WHEN abnormal_at IS NOT NULL AND (done_at IS NULL OR abnormal_at >= done_at) THEN 1 ELSE 0 END) AS abnormal,
       MIN(task_name) AS task_name,
       CASE WHEN MIN(ship_min) = MAX(ship_max) THEN MIN(ship_min) END AS ship_no,
       CASE WHEN MIN(name_min) = MAX(name_max) THEN MIN(name_min) END AS ship_name,
       CASE WHEN MIN(section_min) = MAX(section_max) THEN MIN(section_min) END AS section_no
FROM pieces
GROUP BY lot_no
HAVING MIN(completed_at) IS NULL OR MIN(completed_at) >= ?
ORDER BY MIN(completed_at) DESC, lot_no
"""


class SampleSpan(BaseModel):
    machine: float | None
    code: int | None
    began: datetime
    sampled: datetime
    ended: datetime | None


class PartEvent(BaseModel):
    done_at: datetime | None
    abnormal_at: datetime | None
    unfinished_at: datetime | None
    sampled: datetime | None
    unidentified: int
    lot_no: str | None
    length_mm: float | None


class TaskProgress(BaseModel):
    last_seen: datetime
    lot_no: str
    completed_at: datetime | None
    started_at: datetime | None
    part_count: int | None
    done: int
    missing_id: bool
    has_events: bool
    abnormal: bool
    task_name: str | None
    ship_no: str | None
    ship_name: str | None
    section_no: str | None


class ProfileCuttingRepository:
    def __init__(self, client: SqlServerClient) -> None:
        self.client = client

    def _read(self, sql: str, parameters: tuple[date, ...]) -> list[dict]:
        try:
            return self.client.fetch_all(sql, parameters)
        except (SqlRequestCancelled, SqlCapacityError, ReportOperationTimeout):
            raise
        except (RuntimeError, OSError, *sqlserver_driver_errors()):
            raise ProfileCuttingSourceUnavailable('型材切割数据源暂不可用，请稍后重试') from None

    def spans(self, start: date, end: date) -> list[SampleSpan]:
        return [SampleSpan.model_validate(row) for row in self._read(MACHINE_SPANS, (start, end, start, start))]

    def events(self, start: date, end: date) -> list[PartEvent]:
        parameters = (start, end, end, start, end, start, start, start, start, end)
        return [PartEvent.model_validate(row) for row in self._read(PART_EVENTS, parameters)]

    def progress(self, start: date, end: date) -> list[TaskProgress]:
        return [TaskProgress.model_validate(row) for row in self._read(TASK_PROGRESS, (end, start, start))]

    def completed_lots(self, start: date, end_exclusive: date, *, include_details: bool = False) -> list[CompletedLot]:
        sql = COMPLETED_LOTS_WITH_DETAILS if include_details else COMPLETED_LOTS
        rows = self._read(sql, (start, end_exclusive, start))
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

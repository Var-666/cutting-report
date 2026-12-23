from datetime import date, datetime

from pydantic import BaseModel

from app.models.report_data import ReportMeta


class MarkingTask(BaseModel):
    ship: str
    section: str
    program: str
    started_at: datetime
    finished_at: datetime
    length: float
    travel: float | None
    seconds: float


class MarkingTime(BaseModel):
    running: int
    idle: int
    error: int
    marking: int
    powered: int


class MarkingTotals(BaseModel):
    length: float | None
    travel: float | None
    sheets: int | None
    seconds: float | None
    utilization: float | None
    equipment: MarkingTime | None


class MarkingPeriod(MarkingTotals):
    period: str


class MarkingReport(MarkingTotals):
    start: date
    end: date
    tasks: list[MarkingTask]
    periods: list[MarkingPeriod]
    meta: ReportMeta

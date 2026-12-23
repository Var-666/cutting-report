from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, computed_field, model_validator

from app.models.contracts import Page
from app.models.report_data import ReportMeta


def valid_period(start: date, end: date) -> bool:
    return start <= end < date.max and (end - start).days < 366


class ProfileCuttingLot(BaseModel):
    lot_no: str
    task_names: list[str]
    ship_no: str | None
    ship_name: str | None
    section_no: str | None
    started_at: datetime | None
    completed_at: datetime
    part_count: int | None
    cut_length_m: float | None
    hole_count: int | None
    needs_review: bool


class ProfileActivity(BaseModel):
    completed_parts: int
    abnormal_parts: int
    unfinished_parts: int
    part_length_m: float | None
    running: float
    idle: float
    paused: float
    alarm: float
    stopped: float
    powered: float
    utilization: float | None
    observed_seconds: float
    expected_seconds: float
    coverage: float | None
    unidentified_samples: int
    recovered_parts: int
    missing_length_count: int = 0


class MachineSpan(BaseModel):
    device: str
    start: datetime
    end: datetime
    state: int


TaskStatus = Literal['active', 'completed', 'exception']


class ProfileTask(BaseModel):
    last_seen: datetime
    carried: bool
    lot_no: str
    task_names: list[str]
    ship_no: str | None
    ship_name: str | None
    section_no: str | None
    started_at: datetime | None
    completed_at: datetime | None
    part_count: int | None
    completed_parts: int | None
    cut_length_m: float | None
    hole_count: int | None
    period_parts: int
    status: TaskStatus
    needs_review: bool

    @computed_field
    @property
    def remaining_parts(self) -> int | None:
        if self.part_count is None or self.completed_parts is None:
            return None
        return self.part_count - self.completed_parts

    @computed_field
    @property
    def completion_percent(self) -> float | None:
        if not self.part_count or self.completed_parts is None:
            return None
        return self.completed_parts / self.part_count * 100


class ProfileCuttingSummary(BaseModel):
    lot_count: int
    part_count: int | None
    cut_length_m: float | None
    hole_count: int | None
    review_count: int
    activity: ProfileActivity


class ProfileCuttingBucket(ProfileCuttingSummary):
    period: datetime


class ProfileCuttingPeriod(BaseModel):
    start: date
    end: date

    @model_validator(mode='after')
    def validate_period(self):
        if not valid_period(self.start, self.end):
            raise ValueError('请选择有效日期，查询区间最长为 366 天')
        return self


class ProfileCuttingAnalysisRequest(ProfileCuttingPeriod):
    data_version: str = Field(pattern=r'^[0-9a-f]{64}$')
    force: bool = False


class ProfileCuttingReport(Page[ProfileCuttingLot]):
    timeline: list[MachineSpan]
    tasks: list[ProfileTask]
    task_total: int
    active_count: int
    exception_count: int
    task_status: TaskStatus | None
    last_sample: datetime | None
    start: date
    end: date
    summary: ProfileCuttingSummary
    granularity: Literal['hour', 'day']
    trend: list[ProfileCuttingBucket]
    data_version: str
    analysis_enabled: bool
    analysis_unavailable_reason: str | None = None
    meta: ReportMeta


class ProfileCuttingMonthlyBucket(ProfileCuttingBucket):
    task_seconds: float | None


class ProfileCuttingMonthlyReport(BaseModel):
    start: date
    end: date
    rows: list[ProfileCuttingMonthlyBucket]
    summary: ProfileCuttingSummary
    meta: ReportMeta

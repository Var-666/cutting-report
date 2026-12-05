from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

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


class ProfileCuttingSummary(BaseModel):
    lot_count: int
    part_count: int | None
    cut_length_m: float | None
    hole_count: int | None
    review_count: int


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
    start: date
    end: date
    summary: ProfileCuttingSummary
    granularity: Literal['hour', 'day']
    trend: list[ProfileCuttingBucket]
    data_version: str
    analysis_enabled: bool
    analysis_unavailable_reason: str | None = None
    meta: ReportMeta


class ProfileCuttingMonthlyReport(BaseModel):
    start: date
    end: date
    rows: list[ProfileCuttingBucket]
    summary: ProfileCuttingSummary
    meta: ReportMeta

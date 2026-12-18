"""Versioned presentation shared by online reports and archives."""
from typing import Literal

from pydantic import BaseModel, Field

from app.models.analysis_brief import BriefAction

DISPLAY_VERSION = "analysis-display-v3"


class DisplayScope(BaseModel):
    report_type: str
    period_start: str
    period_end: str
    period_mode: str
    line_name: str
    device_id: str
    comparison_start: str | None = None
    comparison_end: str | None = None
    window_start: str | None = None
    window_end: str | None = None
    ongoing: bool = False


class DisplayMetric(BaseModel):
    id: str
    fact_id: str
    label: str
    value: float | str
    display_value: str
    unit: str
    icon: str
    priority: int
    status: Literal["normal", "attention", "partial", "demo"]
    coverage: str | None = None
    trend: float | None = None
    series: list[float] = Field(default_factory=list)


class DisplayFinding(BaseModel):
    candidate_id: str
    title: str
    detail: str
    evidence_ids: list[str]
    reference_count: int
    metric_ids: list[str]
    priority: int
    attention: bool


class AnalysisDisplay(BaseModel):
    schema_version: str = DISPLAY_VERSION
    profile_id: str
    scope: DisplayScope
    headline: str
    summary: str
    production_comparison: str = ""
    metric_cards: list[DisplayMetric] = Field(max_length=5)
    findings: list[DisplayFinding] = Field(max_length=3)
    actions: list[BriefAction] = Field(max_length=2)
    data_quality: list[str]
    notices: list[str]

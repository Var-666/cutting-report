"""Welding wire data; raw source columns and normalized units both remain visible."""
from datetime import date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel

from app.modules.welding.models import WeldingQuery
from app.models.report_data import ReportDataMeta, ReportMeta


class WeldingMetrics(BaseModel):
    source_rows: int
    job_count: int
    involved_part_count: int
    weld_length_m: float
    working_hours: float
    output_per_hour: float | None
    device_count: int
    robot_station_count: int
    invalid_time_rows: int
    invalid_serial_rows: int
    invalid_length_rows: int
    invalid_duration_rows: int
    unverified_state_rows: int
    flat_wrap_length_m: float
    flat_length_m: float
    vertical_wrap_length_m: float
    vertical_length_m: float
    unknown_length_m: float


class WeldingDisplayMetrics(WeldingMetrics):
    wrap_length_m: float
    completed_part_count: None
    arc_rate: None
    weld_rate: None
    additional_wrap_length_m: None


class WeldingSummary(WeldingDisplayMetrics):
    part_row_count: int | None = None
    part_actual_length_m: float | None = None
    ambiguous_part_rows: int | None = None
    invalid_part_rows: int | None = None


class WeldingDailyRow(WeldingDisplayMetrics):
    production_date: str


class WeldingMonthlyRow(BaseModel):
    production_month: str
    period_start: date
    period_end: date
    job_count: int
    involved_part_count: int
    weld_length_m: float
    working_hours: float
    welding_time: float
    waiting_time: None


class WeldingMonthlyTotals(BaseModel):
    job_count: int
    involved_part_count: int
    weld_length_m: float
    working_hours: float


class WeldingMonthlyReport(BaseModel):
    rows: list[WeldingMonthlyRow]
    totals: WeldingMonthlyTotals
    meta: ReportMeta | None = None


class WeldingDailyWaitRow(BaseModel):
    device_no: int
    data_as_of: datetime | None
    power_on_hours: float | None
    welding_hours: float | None
    waiting_hours: float | None


class WeldingDailyWait(BaseModel):
    production_date: date
    rows: list[WeldingDailyWaitRow]
    meta: ReportMeta | None = None


class WeldingProjectOutput(BaseModel):
    project_no: str | None
    project_name: str | None
    project_status: Literal['linked', 'unassigned', 'ambiguous']
    weld_length_m: float
    involved_part_count: int
    welding_time: float


class WeldingProjectDailyRow(WeldingProjectOutput):
    production_date: str
    waiting_time: None


class WeldingDeviceRow(WeldingMetrics):
    device_no: int | None


class WeldingEquipmentRow(WeldingDisplayMetrics):
    device_no: int | None
    robot_no: int | None


class WeldingDetailRow(BaseModel):
    id: int
    serial_number: str | None
    device_no: int | None
    start_time: str | None
    end_time: str | None
    state: int | None
    update_date: str | None
    used_time: float | None
    working_hours: float | None
    state_label: str
    quality_reasons: list[str]


class WeldingJobStation(BaseModel):
    device_no: int | None
    robot_no: int | None


class WeldingJobRow(WeldingDetailRow):
    project_no: str | None = None
    project_name: str | None = None
    project_status: Literal['linked', 'unassigned', 'ambiguous'] | None = None
    stations: list[WeldingJobStation] | None = None
    robot_no: int | None
    riser_no: int | None
    welding_seam_no: int | None
    weld_task_serial_number: int | None
    weld_type: int | None
    weld_speed: float | None
    weld_lenght: float | None
    wrap_angle_lenght: float | None
    weld_type_label: str
    weld_length_m: float | None
    additional_wrap_length_m: float | None


class WeldingPartRow(WeldingDetailRow):
    project_no: str | None
    project_name: str | None
    section_no: str | None
    part_no: str | None
    theory_lenght: float | None
    reality_lenght: float | None
    weld_rate: float | None
    arc_rate: float | None
    weld_used_time: float | None
    theoretical_length_m: float | None
    actual_length_m: float | None


class WeldingSeamRow(WeldingDetailRow):
    robot_no: int | None
    riser_no: int | None
    welding_seam_no: int | None
    theory_lenght: float | None
    reality_lenght: float | None
    theoretical_length_m: float | None
    actual_length_m: float | None


class WeldingMeta(BaseModel):
    analysis_enabled: bool = False
    line_key: str
    timezone: str
    calculated_at: str
    data_updated_at: dict[str, str | None]
    devices: list[int]
    units: dict[str, str]
    pending_metrics: dict[str, str]
    quality: dict[str, int]
    unlinked_part_count: int
    ambiguous_part_count: int
    notices: list[str]
    report_data: ReportDataMeta | None = None
    source_info_as_of: str | None = None


class WeldingProject(BaseModel):
    project_name: str | None
    project_no: str | None
    cumulative_actual_length_m: float | None
    part_count: int


class WeldingSpeedBucket(BaseModel):
    speed_band: str
    job_count: int


Row = TypeVar('Row')


class WeldingReport(BaseModel, Generic[Row]):
    query: WeldingQuery
    summary: WeldingSummary
    today: WeldingDisplayMetrics | None
    daily: list[WeldingDailyRow]
    equipment: list[WeldingEquipmentRow]
    device_distribution: list[WeldingDeviceRow]
    projects: list[WeldingProject]
    projects_truncated: bool
    speed_distribution: list[WeldingSpeedBucket]
    items: list[Row]
    total: int
    meta: WeldingMeta
    data_version: str


class WeldingDailyReport(WeldingReport[WeldingDailyRow | WeldingProjectDailyRow]):
    report_type: Literal['daily']


class WeldingProductionReport(WeldingReport[Row], Generic[Row]):
    report_type: Literal['jobs']
    monthly: list[WeldingMonthlyRow] | None = None
    project_output: list[WeldingProjectOutput] | None = None


class WeldingJobsReport(WeldingProductionReport[WeldingJobRow]):
    pass


class WeldingWorkpieceRow(BaseModel):
    serial_number: str
    project_no: str | None
    project_name: str | None
    project_status: Literal['linked', 'unassigned', 'ambiguous']
    end_time: str
    job_count: int
    weld_length_m: float
    working_hours: float


class WeldingWorkpiecesReport(WeldingProductionReport[WeldingWorkpieceRow]):
    workpiece_snapshot_version: str | None = None
    workpiece_jobs_limited: bool = False


class WeldingWorkpieceJobs(BaseModel):
    items: list[WeldingJobRow]
    total: int
    report_data: ReportDataMeta | None = None


class WeldingPartsReport(WeldingReport[WeldingPartRow]):
    report_type: Literal['parts']


class WeldingEquipmentReport(WeldingReport[WeldingEquipmentRow]):
    report_type: Literal['equipment']


class WeldingPart(BaseModel):
    part: WeldingPartRow
    items: list[WeldingSeamRow]
    total: int
    association_status: str
    notice: str


class WeldingHealth(BaseModel):
    connected: bool
    devices: list[int]
    updated_at: dict[str, str | None]

"""Metric definitions refer to aggregations owned by the existing report builders."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Metric:
    id: str
    label: str
    unit: str
    icon: str
    source: str
    aggregation: str
    series_field: str = ""
    comparison: str = ""


TASKS = Metric("task_count", "任务数", "项", "tasks", "cutting", "count", "task_count", "task_change_percent")
LENGTH = Metric("cut_length", "切割长度", "米", "ruler", "cutting", "sum", "cut_length_m", "cut_length_change_percent")
TIME = Metric("work_time", "切割时长", "秒", "clock", "cutting", "sum", "work_time_seconds")
GROOVE = Metric("groove_length", "坡口长度", "米", "ruler", "cutting", "sum", "groove_length_m")
CONFIRMATION = Metric("confirmation_rate", "工人确认率", "%", "check", "workshop", "ratio")
PENDING = Metric("pending_confirmation", "待确认任务", "项", "alert", "workshop", "count")
GAS = Metric("gas_consumption", "已匹配任务气耗", "", "wind", "gas", "sum")
POWER = Metric("electricity_consumption", "已匹配任务电耗", "", "zap", "electricity", "sum")
LOTS = Metric("lot_count", "完工原料", "份", "grid", "profile", "count")
PARTS = Metric("part_count", "套料零件", "件", "tasks", "profile", "count")
LOT_LENGTH = Metric("lot_length", "套料切割长度", "米", "ruler", "profile", "sum")
COMPLETED = Metric("completed_parts", "正常完工零件", "件", "check", "activity", "count")
UTILIZATION = Metric("utilization", "采集时段稼动率", "%", "trend", "activity", "ratio")
EXCEPTIONS = Metric("exception_count", "异常或待核对任务", "份", "alert", "profile", "count")
JOBS = Metric("job_count", "焊接作业", "次", "tasks", "welding", "count", "job_count")
WELD = Metric("weld_length", "有效焊接长度", "m", "ruler", "welding", "sum", "weld_length_m")
INVOLVED = Metric("involved_part_count", "参与工件", "件", "grid", "welding", "distinct", "involved_part_count")
HOURS = Metric("working_hours", "有效作业用时", "h", "clock", "welding", "sum", "working_hours")
ISSUES = Metric("issue_count", "待核查记录", "项", "alert", "comprehensive", "distinct")
CUT_TASKS = Metric("task_count", "切割任务", "项", "tasks", "cutting", "count")
WELD_TASKS = Metric("job_count", "焊接作业", "项", "tasks", "welding", "count")

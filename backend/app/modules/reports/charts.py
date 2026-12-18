from __future__ import annotations

from app.models.domain import (
    EquipmentRecord,
    LeadershipPeriodRecord,
    LeadershipReportResult,
    SummaryBaseRecord,
)

CHART_ORANGE = "#d47f22"
CHART_STEEL_BLUE = "#6c8ebf"
_CUT_LENGTH_COLOR = "#1769aa"
_GROOVE_LENGTH_COLOR = "#56a3a6"
_CUT_DURATION_COLOR = "#e58e26"


def _chart_number(value) -> float | None:
    if value is None:
        return None
    return round(float(value), 1)


def _bar(name: str, values: list, color: str) -> dict:
    return {
        "name": name, "type": "bar", "data": values, "barMaxWidth": 26,
        "itemStyle": {"color": color, "borderRadius": [3, 3, 0, 0]},
    }


def _line(name: str, values: list, color: str) -> dict:
    return {
        "name": name, "type": "line", "data": values, "yAxisIndex": 1,
        "symbolSize": 6, "lineStyle": {"width": 2}, "itemStyle": {"color": color},
    }


def _duration(records: list[SummaryBaseRecord] | list[EquipmentRecord]) -> dict:
    minutes = [round(float(item.work_time or 0) / 60, 1) for item in records]
    return {**_line("切割时长（分钟）", minutes, _CUT_DURATION_COLOR), "smooth": True}


class ChartService:
    def __init__(self, top_n: int = 20) -> None:
        self.top_n = top_n

    @staticmethod
    def _apply_chart_type(option: dict, chart_type: str) -> dict:
        normalized = chart_type if chart_type in {"bar", "line", "area", "bar_line"} else "bar_line"
        if normalized == "bar_line":
            return option
        for series in option.get("series", []):
            series.pop("areaStyle", None)
            if normalized == "bar":
                series["type"] = "bar"
                series.pop("smooth", None)
            else:
                series["type"] = "line"
                series["smooth"] = True
                if normalized == "area":
                    series["areaStyle"] = {"opacity": 0.16}
        return option

    def _chart(
        self, chart_type: str, *, grid: dict, x_axis: dict, axes: tuple[str, str], series: list[dict],
    ) -> dict:
        ink = "#49677a"
        x_axis.setdefault("axisLabel", {})["color"] = ink
        option = {
            "backgroundColor": "#ffffff",
            "textStyle": {
                "color": ink, "fontFamily": "Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif", "fontSize": 11,
            },
            "tooltip": {
                "trigger": "axis", "backgroundColor": "rgba(18,59,87,.94)", "borderWidth": 0,
                "textStyle": {"color": "#ffffff", "fontSize": 11},
            },
            "legend": {"data": [item["name"] for item in series], "textStyle": {"color": ink}},
            "grid": grid,
            "xAxis": {
                "type": "category", "axisLine": {"lineStyle": {"color": "#9eb4c0"}},
                "axisTick": {"show": False}, **x_axis,
            },
            "yAxis": [
                {
                    "type": "value", "name": name, "axisLine": {"show": False}, "axisTick": {"show": False},
                    "axisLabel": {"color": ink}, "splitLine": {"lineStyle": {"color": "#e6edf1"}},
                }
                for name in axes
            ],
            "series": series,
        }
        return self._apply_chart_type(option, chart_type)

    def build(
        self,
        summary_records: list[SummaryBaseRecord],
        equipment_records: list[EquipmentRecord],
        chart_type: str = "bar_line",
    ) -> dict[str, dict]:
        records = sorted(
            summary_records,
            key=lambda item: item.cut_length or 0,
            reverse=True,
        )[: self.top_n]
        equipment = sorted(
            equipment_records,
            key=lambda item: (
                item.production_time is None,
                item.production_time.isoformat() if item.production_time else "",
                item.task_id,
            ),
        )[: self.top_n]
        return {
            "length_combo": self._chart(
                chart_type, grid={"left": 58, "right": 62, "bottom": 76, "top": 52},
                x_axis={"data": [row.program_no or row.task_id for row in records], "axisLabel": {"rotate": 35}},
                axes=("长度", "时长（分钟）"),
                series=[
                    _bar("切割长度", [_chart_number(row.cut_length or 0) for row in records], _CUT_LENGTH_COLOR),
                    _bar("坡口长度", [_chart_number(row.groove_length or 0) for row in records], _GROOVE_LENGTH_COLOR),
                    _duration(records),
                ],
            ),
            "equipment_detail": self._chart(
                chart_type, grid={"left": 58, "right": 62, "bottom": 66, "top": 52},
                x_axis={
                    "name": "开始时间", "axisLabel": {"rotate": 30},
                    "data": [row.production_time.strftime("%H:%M") if row.production_time else "--" for row in equipment],
                },
                axes=("气耗 / 电耗", "切割时长（分钟）"),
                series=[
                    _bar("气耗", [_chart_number(row.gas_consumption) for row in equipment], CHART_STEEL_BLUE),
                    _bar("电耗", [_chart_number(row.electricity_consumption) for row in equipment], "#d79b00"),
                    _duration(equipment),
                ],
            ),
        }

    def build_energy_period(
        self,
        task_report: dict,
        month_report: dict,
        chart_type: str = "bar_line",
    ) -> dict[str, dict]:
        units = task_report.get("units") or {"electricity": "kWh", "gas": "Nm³"}
        task_rows = task_report.get("records") or []
        month_rows = month_report.get("rows") or []

        def option(labels: list[str], electricity: list, gas: list) -> dict:
            chart = self._chart(
                chart_type, grid={"top": 70, "bottom": 58, "left": 65, "right": 65},
                x_axis={"data": labels, "axisLabel": {"hideOverlap": True, "rotate": 28}},
                axes=(f"电耗 {units['electricity']}", f"气耗 {units['gas']}"),
                series=[
                    {**_bar("电耗", electricity, "#db8c32"), "yAxisIndex": 0},
                    {**_line("气耗", gas, "#167e85"), "connectNulls": False},
                ],
            )
            chart["tooltip"]["confine"] = True
            chart["legend"]["top"] = 6
            return chart

        task_labels = []
        for index, row in enumerate(task_rows):
            start = str(row.get("production_time") or "")
            clock = start[11:16] if len(start) >= 16 else ""
            segment = row.get("segment_name") or row.get("project_code") or f"任务{index + 1}"
            task_labels.append(f"{clock} {segment}".strip())

        return {
            "equipment_detail": option(
                task_labels,
                [_chart_number(row.get("electricity_consumption")) for row in task_rows],
                [_chart_number(row.get("gas_consumption")) for row in task_rows],
            ),
            "equipment_month": option(
                [str(row.get("report_date") or "") for row in month_rows],
                [_chart_number((row.get("electricity") or {}).get("value")) for row in month_rows],
                [_chart_number((row.get("gas") or {}).get("value")) for row in month_rows],
            ),
        }

    def build_leadership(
        self, report: LeadershipReportResult, chart_type: str = "bar_line"
    ) -> dict[str, dict]:
        def trend(records: list[LeadershipPeriodRecord], *, monthly: bool) -> dict:
            rows = sorted(records, key=lambda item: item.period_start)
            if monthly:
                metric = _line("完成任务", [row.task_count for row in rows], CHART_ORANGE)
            else:
                metric = _line("切割工时", [round(row.work_time_seconds / 3600, 1) if row.work_time_seconds is not None else None for row in rows], _CUT_DURATION_COLOR)
            date_format = "%Y-%m" if monthly else "%m-%d"
            return self._chart(
                chart_type, grid={"left": 62, "right": 70, "bottom": 36, "top": 36},
                x_axis={"data": [row.period_start.strftime(date_format) for row in rows]},
                axes=("长度（米）", "任务数" if monthly else "工时（小时）"),
                series=[
                    _bar("切割长度", [_chart_number(row.cut_length_m) for row in rows], _CUT_LENGTH_COLOR),
                    _bar("坡口长度", [_chart_number(row.groove_length_m) for row in rows], _GROOVE_LENGTH_COLOR),
                    {**metric, "smooth": True},
                ],
            )

        return {
            "daily_trend": trend(report.daily_records, monthly=False),
            "monthly_trend": trend(report.monthly_records, monthly=True),
        }

from __future__ import annotations

import hashlib
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.config import Settings
from app.database.postgres import execution_owner
from app.modules.reports.repository import EXPORT_PREFIX
from app.modules.reports.analysis.display import analysis_cover, analysis_sentences, strip_analysis_fact_ids


class ReportRenderError(RuntimeError):
    pass


def archived_report_path(root: Path, record: dict, *, verify_hash: bool = False) -> Path:
    relative = record.get("relative_path")
    if relative:
        root = root.resolve()
        path = (root / relative).resolve()
        if path.is_relative_to(root) and path.suffix == ".html" and path.is_file():
            size = path.stat().st_size
            if size > 0 and record.get("file_size") in (None, size):
                if not verify_hash or not record.get("sha256"):
                    return path
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() == record["sha256"]:
                        return path
    raise FileNotFoundError("归档 HTML 文件缺失或不完整")


def format_number(value: Any) -> str:
    if value is None:
        return "--"
    number = float(value)
    return f"{number:,.1f}"


def format_duration(value: Any) -> str:
    if value is None:
        return "--"
    total_seconds = max(0, round(float(value)))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _date_parts(value: Any) -> tuple[str, int, int | None] | None:
    match = re.match(r"^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", str(value or ""))
    if not match:
        return None
    return match.group(1), int(match.group(2)), int(match.group(3)) if match.group(3) else None


def format_chinese_month(value: Any) -> str:
    parts = _date_parts(value)
    return f"{parts[0]}年{parts[1]:02d}月" if parts else "--"


def format_chinese_date(value: Any) -> str:
    parts = _date_parts(value)
    if not parts:
        return "--"
    if parts[2] is None:
        return f"{parts[0]}年{parts[1]:02d}月"
    return f"{parts[0]}年{parts[1]:02d}月{parts[2]:02d}日"


def format_chinese_datetime(value: Any) -> str:
    formatted_date = format_chinese_date(value)
    if formatted_date == "--":
        return formatted_date
    match = re.search(r"[T\s](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?", str(value))
    if not match:
        return formatted_date
    return f"{formatted_date} {int(match.group(1)):02d}:{int(match.group(2)):02d}:{int(match.group(3) or 0):02d}"


class ReportService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        template_dir = Path(__file__).resolve().parents[2] / "templates"
        self.environment = Environment(
            loader=FileSystemLoader(template_dir),
            autoescape=select_autoescape(["html", "xml", "j2"]),
        )
        self.environment.globals['analysis_cover'] = lambda: analysis_cover(settings.project_root)
        self.environment.filters["number"] = format_number
        self.environment.filters["duration"] = format_duration
        self.environment.filters["chinese_month"] = format_chinese_month
        self.environment.filters["chinese_date"] = format_chinese_date
        self.environment.filters["chinese_datetime"] = format_chinese_datetime
        self.environment.filters['analysis_text'] = strip_analysis_fact_ids
        self.environment.filters['analysis_sentences'] = analysis_sentences

    def render(
        self,
        *,
        report_id: str,
        report: dict[str, Any],
        generated_at: datetime,
    ) -> dict[str, Any]:
        if not self.settings.echarts_vendor_path.exists():
            raise ReportRenderError(
                "缺少 vendor/echarts.min.js，请先执行 npm run sync:echarts"
            )
        echarts_source = self.settings.echarts_vendor_path.read_text(encoding="utf-8")
        if report.get("production_layout"):
            template_name = "production_comprehensive.html.j2"
        elif report.get("comprehensive"):
            template_name = "comprehensive_report.html.j2"
        elif report["meta"]["report_type"] == "custom":
            template_name = "custom_report.html.j2"
        else:
            template_name = "report.html.j2"
        template = self.environment.get_template(template_name)
        demo_mode = self.settings.effective_data_source_mode == "demo"
        html = template.render(
            report=report, echarts_source=echarts_source, demo_mode=demo_mode,
            device_name=self.settings.device_name, energy_connected=self.settings.energy_connected,
        )
        if "报告结束" not in html:
            raise ReportRenderError("报告模板渲染结果不完整")

        report_type = report["meta"]["report_type"]
        custom_period = bool(report["meta"].get("custom_period"))
        prefix = {
            "leadership": "领导报表" if custom_period else "领导月报",
            "workshop": "车间报表" if custom_period else "车间日报",
            "equipment": "设备报表",
            "custom": report["meta"]["title"],
        }[report_type]
        if report.get("comprehensive"):
            prefix = report["meta"]["title"]
        period_start = report["meta"].get("period_start") or report["meta"]["report_date"]
        period_end = report["meta"].get("period_end") or period_start
        return self.archive_html(report_id, html, generated_at, prefix=prefix, period_start=period_start,
                                 period_end=period_end, comprehensive=bool(report.get("comprehensive")), demo_mode=demo_mode)

    def archive_html(
        self, report_id: str, html: str, generated_at: datetime, *, prefix: str,
        period_start: str, period_end: str, comprehensive: bool = False, demo_mode: bool = False,
    ) -> dict[str, Any]:
        folder = self.settings.reports_dir / f"{generated_at:%Y}" / f"{generated_at:%m}"
        folder.mkdir(parents=True, exist_ok=True)
        owner = execution_owner()
        # A replay after delivery can reuse the same key while old files await deletion.
        if report_id.startswith(EXPORT_PREFIX):
            owner = uuid.uuid4().hex
        internal_filename = f"{report_id}_{owner}.html" if owner else f"{report_id}.html"
        final_path = folder / internal_filename
        temporary_path = folder / f".{internal_filename}.tmp"
        try:
            temporary_path.write_text(html, encoding="utf-8")
            os.replace(temporary_path, final_path)
        finally:
            temporary_path.unlink(missing_ok=True)

        content = final_path.read_bytes()
        prefix = "".join(char for char in prefix if char not in '\\/:*?"<>|')[:50] or "自定义报表"
        if demo_mode:
            prefix = f"演示数据_{prefix}"
        period = period_start if period_start == period_end else f"{period_start}_至_{period_end}"
        safe_device = "".join(char for char in self.settings.device_name if char not in '\\/:*?"<>|')[:50]
        subject = prefix if comprehensive else f"{prefix}_{safe_device}"
        download_filename = f"{subject}_{period}_{generated_at:%H%M%S}.html"
        return {
            "filename": download_filename,
            "relative_path": final_path.relative_to(self.settings.reports_dir).as_posix(),
            "file_size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }

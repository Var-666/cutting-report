from __future__ import annotations

import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from app.config import Settings
from app.models.domain import AnalysisResult
from app.modules.welding.models import ReportType, WeldingQuery
from app.modules.reports.pdf import PdfService
from app.modules.reports.generation.common import report_analysis_payload
from app.modules.reports.service import ReportService
from app.modules.welding.service import WeldingService


WeldingExportType = ReportType | Literal['production']
REPORT_TITLES = {'daily': '每日生产统计', 'parts': '工件生产明细', 'jobs': '焊接作业明细', 'equipment': '设备与机器人生产统计'}
COMMON = [('device_no', '设备编号'), ('robot_no', '机器人编号')]
METRICS = [('involved_part_count', '参与工件数'), ('job_count', '作业次数'), ('flat_length_m', '平焊长度(m)'),
           ('vertical_length_m', '立焊长度(m)'), ('wrap_length_m', '包角类型作业长度(m)'),
           ('unknown_length_m', '未知工艺长度(m)'), ('weld_length_m', '焊接长度(m)'),
           ('working_hours', '累计作业用时(h)'), ('output_per_hour', '单位作业用时产出(m/h)')]
COLUMNS = {
    'daily': [('production_date', '生产日期'), *METRICS, ('completed_part_count', '完成工件数(待核实)'), ('arc_rate', '燃弧率(待核实)')],
    'equipment': [*COMMON, *METRICS],
    'jobs': [('id', '作业ID'), ('end_time', '作业结束时间'), ('serial_number', '工件流水号'), *COMMON,
             ('riser_no', '立板编号'), ('welding_seam_no', '焊缝序号'), ('weld_type_label', '焊接类型'),
             ('weld_length_m', '焊接长度(m)'), ('weld_speed', '源表焊接速度(mm/min)'), ('working_hours', '焊接时间(h)'), ('state_label', '作业状态'), ('quality_reasons', '数据核查提示')],
    'parts': [('id', '工件ID'), ('project_no', '项目编号'), ('project_name', '项目名称'), ('section_no', '分段号'),
              ('part_no', '工件编号'), ('serial_number', '工件流水号'), ('device_no', '工件记录设备编号'),
              ('theoretical_length_m', '累计理论长度(m)'), ('actual_length_m', '累计实际长度(m)'),
              ('weld_rate', '源表焊接率(待核实)'), ('arc_rate', '源表燃弧率(待核实)'),
              ('start_time', '开始时间'), ('end_time', '结束时间'), ('state_label', '工件状态'), ('quality_reasons', '数据核查提示')],
    'seams': [('id', '焊缝ID'), ('riser_no', '立板编号'), ('welding_seam_no', '焊缝序号'), *COMMON,
              ('theoretical_length_m', '理论长度(m)'), ('actual_length_m', '实际长度(m)'),
              ('working_hours', '焊缝用时(h)'), ('start_time', '开始时间'), ('end_time', '结束时间'), ('state_label', '状态'), ('quality_reasons', '数据核查提示')],
}
PROJECT_DAILY_COLUMNS = [
    ('production_date', '生产日期'), ('project_no', '项目号'), ('project_name', '项目名称'),
    ('weld_length_m', '焊接长度(m)'), ('welding_time', '焊接时间(h)'),
    ('involved_part_count', '焊接件数'), ('waiting_time', '等待时长(h)'),
]
PROJECT_DAILY_NOTE = '焊接件数按当天项目内有效工件流水号去重。等待时长的数据来源待核实。'
PRODUCTION_COLUMNS = [
    ('project_no', '项目号'), ('project_name', '项目名称'), ('serial_number', '工件流水号'),
    ('start_time', '开始时间'), ('end_time', '结束时间'), ('weld_length_m', '焊接长度(m)'), ('working_hours', '焊接时间(h)'),
    ('device_no', '设备号'), ('weld_type_label', '焊接类型'),
]


def data_only_export(kind: WeldingExportType, query: WeldingQuery) -> bool:
    return kind == 'production' or kind == 'daily' and query.group_by_project


def csv_cell(value):
    if value is None:
        return '待核实/未记录'
    if isinstance(value, list):
        value = '；'.join(map(str, value))
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def csv_bytes(columns: list[tuple[str, str]], rows: list[dict], metadata: list[tuple[str, str]]) -> bytes:
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerows([[csv_cell(value) for value in pair] for pair in metadata])
    writer.writerow([label for _, label in columns])
    writer.writerows([[csv_cell(row.get(key)) for key, _ in columns] for row in rows])
    return ('\ufeff' + output.getvalue()).encode('utf-8')


class WeldingExport:
    def __init__(self, settings: Settings, service: WeldingService, pdf: PdfService | None = None) -> None:
        self.settings, self.service, self.pdf = settings, service, pdf

    def generate(self, kind: WeldingExportType, query: WeldingQuery, format: str) -> tuple[bytes, str]:
        content, media = self.prepare(kind, query, format)
        return self.render_pdf(content) if format == 'pdf' else (content, media)

    def prepare(self, kind: WeldingExportType, query: WeldingQuery, format: str) -> tuple[bytes, str]:
        return self.prepare_report(kind, query, format, self.read_report(kind, query, format))

    def read_report(self, kind: WeldingExportType, query: WeldingQuery, format: str) -> dict:
        limit = 100000 if format == 'csv' else 5000
        report = self.service.read_for_export('jobs' if kind == 'production' else kind, query, row_limit=limit + 1,
                                              include_closing_comparison=format != 'csv' and not data_only_export(kind, query))
        if report['total'] > limit or len(report['items']) > limit:
            raise ValueError(f'当前筛选结果超过{limit:,}行，请缩小日期或筛选范围后导出')
        return report

    def prepare_report(self, kind: WeldingExportType, query: WeldingQuery, format: str, report: dict, *,
                       analysis: AnalysisResult | dict | None = None, archived: bool = False) -> tuple[bytes, str]:
        project_daily = kind == 'daily' and query.group_by_project
        data_only = data_only_export(kind, query)
        if kind == 'production':
            columns = PRODUCTION_COLUMNS
            count = report['summary']['involved_part_count']
            note = f'焊接件数：{count} 件（按区间内有效工件流水号去重）'
        else:
            columns = PROJECT_DAILY_COLUMNS if project_daily else COLUMNS[kind]
            note = PROJECT_DAILY_NOTE if project_daily else ''
        title = '生产统计报表' if data_only else REPORT_TITLES[kind]
        if data_only:
            rows = [{**row, 'project_no': row['project_no'] or ('归属待核实' if row['project_status'] == 'ambiguous' else '未归属项目'),
                     'project_name': row['project_name'] or '—',
                     **({'waiting_time': '待核实'} if project_daily else {})}
                    for row in report['items']]
            report = {**report, 'items': rows}
        if kind in ('jobs', 'production'):
            rows = []
            station_fields = ('device_no', 'robot_no') if kind == 'jobs' else ('device_no',)
            for row in report['items']:
                stations = row.get('stations') or []
                if len(stations) > 1:
                    row = {**row, **{key: '、'.join(dict.fromkeys(
                        str(station[key]) if station[key] is not None else '未记录' for station in stations
                    )) for key in station_fields}}
                elif kind == 'production' and row.get('device_no') is None:
                    row = {**row, 'device_no': '未记录'}
                rows.append(row)
            report = {**report, 'items': rows}
        applied = report['query']
        filters = []
        for key, label in [('device_no', '设备'), ('robot_no', '机器人'), ('weld_type', '工艺代码'), ('state', '作业状态代码'),
                           ('part_state', '工件状态代码'), ('project_no', '项目'), ('section_no', '分段'), ('part_no', '工件编号'), ('serial_number', '流水号')]:
            if applied.get(key) is not None and applied.get(key) != '':
                filters.append(f'{label}：{applied[key]}')
        if applied.get('anomalies_only'):
            filters.append('仅异常候选记录')
        if format == 'csv':
            date_filter = f'日期：{applied["start"]} 至 {applied["end"]}'
            metadata = [('报表', title), ('数据来源', '小组立焊接线 / MySQL'),
                        ('筛选条件', '；'.join([date_filter, *filters, '导出全部筛选结果'])),
                        ('生成时间', report['meta']['calculated_at']), ('生产时区', report['meta']['timezone']),
                        ('数据更新时间', str(report['meta']['data_updated_at'])),
                        ('统计说明', note or '长度单位m；按结束时间归属；工件长度为累计值；未知状态待核实')]
            return csv_bytes(columns, report['items'], metadata), 'text/csv; charset=utf-8'
        version = report.get('data_version')
        if version and kind != 'production' and not data_only:
            analysis = self.service.analyze_report(kind, query, report, version)
        environment = ReportService(self.settings).environment
        chart_path = self.settings.project_root / 'vendor' / 'echarts.min.js'
        html = environment.get_template('welding_report.html.j2').render(
            title=title, columns=columns, report=report, filters=filters, project_daily_note=note,
            analysis=report_analysis_payload(analysis, data_version=version),
            kind=kind, archived=archived,
            echarts=chart_path.read_text(encoding='utf-8') if (archived or not data_only) and chart_path.is_file() else '',
        )
        return html.encode('utf-8'), 'text/html; charset=utf-8'

    def render_pdf(self, html: bytes) -> tuple[bytes, str]:
        if self.pdf is None:
            raise ValueError('PDF 渲染服务未配置')
        with TemporaryDirectory(prefix='welding-report-') as folder:
            path = Path(folder) / 'report.html'
            path.write_bytes(html)
            return self.pdf.render(path).read_bytes(), 'application/pdf'

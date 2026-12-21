"""Build cutting report candidates and keep their full task references."""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import TypedDict, cast

from app.models.domain import EquipmentRecord, WorkshopRecord, production_day
from app.modules.cutting.statistics import task_quality_issues
from app.modules.reports.analysis.brief import period_scope
from app.modules.reports.analysis.common import change_label, format_duration, analysis_fact, format_number, analysis_table
from app.modules.reports.analysis.display import analysis_reference_label


class _Reference(TypedDict):
    kind: str
    id: str
    label: str


class _Candidate(TypedDict):
    id: str
    category: str
    title: str
    evidence_ids: list[str]
    priority: int
    boundary: str
    required: bool
    reference_count: int
    reference_sample: list[_Reference]
    sample_coverage: str


def ref(kind: str, identifier: str, **extra: object) -> _Reference:
    return cast(_Reference, dict(kind=kind, id=str(identifier), label=str(identifier), **extra))


def task(row: WorkshopRecord | EquipmentRecord) -> _Reference:
    stamp = production_day(row)
    reference = ref('task', row.task_id, production_date=stamp.isoformat() if stamp else None,
        project_code=row.project_code, program_no=row.program_no if isinstance(row, WorkshopRecord) else None,
        work_time=float(row.work_time) if row.work_time is not None else None,
        confirmation=('已确认' if row.confirmed_by else '待确认') if isinstance(row, WorkshopRecord) else None,
        energy_status=f"气耗：{row.gas_data_status}；电耗：{row.electricity_data_status}" if isinstance(row, EquipmentRecord) else None)
    reference['label'] = analysis_reference_label({**reference, 'segment_name': row.segment_name})
    return reference


class _Candidates:
    def __init__(self, context: dict) -> None:
        self.items: list[_Candidate] = []
        self.links: dict[str, list[_Reference]] = {}
        self.quality: list[str] = context.setdefault('data_quality', [])
        context['candidates'], context['_references'] = self.items, self.links

    def add(
        self, identifier: str, category: str, title: str, evidence: list[str], references: Sequence[_Reference] = (),
        *, boundary: str = '', priority: int = 1, required: bool = False,
    ) -> None:
        unique = {(ref['kind'], ref['id']): ref for ref in references}
        references = list(unique.values())
        self.items.append(_Candidate(id=identifier, category=category, title=title, evidence_ids=evidence,
            priority=priority, boundary=boundary, required=required, reference_count=len(references),
            reference_sample=[_Reference(kind=r['kind'], id=r['id'], label=r['label']) for r in references[:3]],
            sample_coverage='业务对象仅预览前3项；完整关联由后端保留。'))
        self.links[identifier] = references

    def leadership(self, context: dict) -> None:
        if context['scope'].get('comparison_start'):
            self.add('C_comparison', 'comparison', '生产规模的周期对比', ['F001', 'F002', 'F003', 'F004', 'F005', 'F007', 'F008'],
                boundary='变化不代表订单、产能或效率变化；以明确比较日期为准。')
        if context['daily_sample_count']:
            self.add('C_daily', 'distribution', '周期内每日任务分布', ['F001', 'F006'],
                [ref('date', r['date']) for r in context['anomalies']],
                boundary='任务较多的日期是分布特征，不是设备告警。')
        projects = context['project_distribution']
        if projects:
            top = projects[0]
            if top['project_name'] == '未标注工程':
                self.quality.append('部分任务工程号未填写；缺失工程号不能解释为工程集中。')
                self.add('C_project_missing', 'data_quality', '工程信息缺口', ['F006'], boundary=self.quality[-1], priority=2)
            else:
                self.add('C_project', 'distribution', '主要工程的任务分布', ['F006'], [ref('project', top['project_name'])])

    def production(self, context: dict, kind: str, records: Sequence[WorkshopRecord | EquipmentRecord]) -> None:
        comparison = context.get('comparisons', {})
        if records:
            days = [day.isoformat() for row in records if (day := production_day(row)) is not None]
            dates = Counter(days)
            context['daily_distribution'] = [dict(date=stamp, task_count=count) for stamp, count in sorted(dates.items())]
            self.add('C_production', 'production', '本期实际切割记录', ['F001', 'F002', 'F003'] if kind == 'workshop' else ['F001', 'F002', 'F005'],
                [ref('date', day) for day in days])
        if records and comparison.get('comparison_date'):
            production = next(candidate for candidate in self.items if candidate['id'] == 'C_production')
            production['boundary'] = '对照任务量、切割长度和时长的变化，不推断效率或能耗改善。'
            if kind == 'workshop':
                production['evidence_ids'].append('F014')
                context['facts'].append(analysis_fact('F014', '任务总数的可比周期变化',
                    f"任务总数比上一周期{change_label(context['comparisons'].get('task_change_percent'))}",
                    f"当前 {len(records)} 项；比较周期 {comparison['comparison_date']}"))

    def projects(self, context: dict, kind: str, records: Sequence[WorkshopRecord | EquipmentRecord]) -> None:
        projects = context['project_distribution']
        if projects:
            top = projects[0]
            related = [r for r in records if (r.project_code or r.ship_no or '未标注工程') == top['project_name']]
            if top['project_name'] == '未标注工程':
                self.quality.append('部分任务工程信息未填写；缺失工程信息不能解释为工程集中。')
                context['facts'].append(analysis_fact('F010', '工程信息缺口', f"{top['task_count']} 项任务工程号未填写", self.quality[-1]))
                self.add('C_project_missing', 'data_quality', '工程信息缺口', ['F010'], [task(r) for r in related], boundary=self.quality[-1], priority=2)
            else:
                context['facts'].append(analysis_fact('F010', '工程任务集中度',
                    f"任务最多工程 {top['task_count']} 项，占全部任务 {top['task_count'] / len(records) * 100:.1f}%",
                    '按本期完整任务集合分组；工程号为空时保留船名，具体归属保留在关联记录中。'))
                self.add('C_project', 'distribution', '工程任务分布', ['F010'], [task(r) for r in related])
            if kind == 'equipment' and records:
                next(candidate for candidate in self.items if candidate['id'] == 'C_production')['evidence_ids'].append('F010')

        outlier_ids = {r['task_id'] for r in context['anomalies']}
        if outlier_ids:
            self.add('C_duration', 'duration', '切割时间较长的任务', ['F006' if kind == 'workshop' else 'F013'],
                [task(r) for r in records if r.task_id in outlier_ids],
                boundary='按本期切割时长四分位距筛选；时长较长不代表加工异常或人员效率低。')

    def confirmations(self, records: Sequence[WorkshopRecord]) -> None:
        pending = [r for r in records if not r.confirmed_by]
        if pending:
            self.add('C_confirmation', 'confirmation', '已有切割记录、待工人确认', ['F004', 'F005'], [task(r) for r in pending],
                boundary='未确认只表示人员与工时归属尚未登记，不表示切割未完成。', priority=3)
        self.quality.append('工人工时汇总仅包含已确认任务；未确认任务仍计入生产记录。')

    def energy(self, context: dict, records: Sequence[EquipmentRecord]) -> None:
        count = context.get('task_count')
        self.quality.extend(filter(None, [context['energy_notice'],
            '能耗缺失不等于零；有效合计只覆盖有记录任务，切割时长不等于开机时长。',
            '读数插值或估算不等于模拟；覆盖率或计算口径不同不能推断能源效率变化。']))
        coverage = context['energy_coverage']
        for channel, title in [('gas', '气耗'), ('electricity', '电耗')]:
            valid = coverage[channel]
            rate = f"{valid / count * 100:.1f}%" if count else '暂无任务'
            context['facts'].append(analysis_fact('F011' if channel == 'gas' else 'F012', f'{title}记录覆盖率', rate,
                f'有效记录 {valid} 项 / 全部 {count} 项；估算或插值 {context["energy_estimates"][channel]} 项。'))
        issues = {'overlap', 'invalid_interval', 'missing', 'gap', 'counter_reset', 'invalid_reading', 'unavailable', 'unconfigured', 'unmapped'}
        affected = [r for r in records if r.gas_consumption is None or r.electricity_consumption is None
                    or {r.gas_data_status, r.electricity_data_status} & issues]
        if affected and context['energy_connected']:
            self.add('C_energy_quality', 'data_quality', '能耗覆盖及待核对记录', ['F003', 'F004', 'F006', 'F011', 'F012'],
                [task(r) for r in affected], boundary='先核对仪表关联、采样和任务起止时间，不推断设备故障。', priority=3)
        estimated = [r for r in records if {r.gas_data_status, r.electricity_data_status} & {'interpolated', 'estimated'}]
        if estimated and context['energy_connected']:
            self.add('C_energy_estimates', 'estimation', '含按仪表读数估算的能耗', ['F003', 'F004', 'F011', 'F012'],
                [task(r) for r in estimated], boundary='说明计算方式，不称为模拟数据。')
        if not context["energy_connected"]:
            self.quality.append("本设备未接入能耗计量，跳过能耗分析。")
        if records and any(f["id"] == "F015" for f in context["facts"]):
            next(c for c in self.items if c["id"] == "C_production")["evidence_ids"].append("F015")
        if len({r.equipment_id for r in records if r.equipment_id}) > 1:
            self.add('C_equipment', 'distribution', '设备任务及切割时长分布', ['F001', 'F002'],
                [ref('equipment', r.equipment_id) for r in records if r.equipment_id])

    def task_quality(self, context: dict, records: Sequence[WorkshopRecord | EquipmentRecord]) -> None:
        issues = task_quality_issues(records)
        if issues:
            counts = Counter(reason for _, reasons, _ in issues for reason in reasons)
            value = f'共 {len(issues)} 项待核查任务；' + '；'.join(f'{reason} {count} 项' for reason, count in counts.items())
            context['facts'].append(analysis_fact('F020', '任务长度与用时待核查', value,
                '按完整任务集合逐项检查；同一任务可命中多条规则，任务总数去重，分类数量不可相加。'))
            references, rows = [], []
            for row, reasons, _ in issues:
                reference = task(row)
                reference['label'] += f" · 切割长度 {format_number(row.cut_length)} 米" if row.cut_length is not None else ' · 切割长度未记录'
                reference['label'] += f" · 用时 {format_duration(row.work_time)}" if row.work_time is not None else ' · 用时未记录'
                references.append(reference)
                rows.append(dict(task_id=row.task_id, program_no=row.program_no if isinstance(row, WorkshopRecord) else None,
                                 cut_length=row.cut_length, groove_length=row.groove_length if isinstance(row, WorkshopRecord) else None,
                                 work_time=row.work_time, reasons=reasons))
            context['tables'].append(analysis_table('长度与用时待核查任务', rows))
            boundary = '必须解释全部待核查类别，正文引用{{F020}}并给出核对方向；短时或零长度是核查候选，不直接认定设备故障。坡口长度为零本身不是异常。'
            self.add('C_task_quality', 'data_quality', '任务长度与用时待核查', ['F020'], references,
                boundary=boundary, priority=4, required=True)
            self.quality.append('长度与用时待核查记录保留在原生产统计中；不足一分钟沿用现有时长分组，仅供核查，不作加工合格与否的判定。')


def add_candidates(context: dict, kind: str, records: Sequence[WorkshopRecord | EquipmentRecord] | None = None) -> dict:
    scope = period_scope(kind, context.get('report_month') or context['report_date'])
    comparison = context.get('comparisons', {})
    label = comparison.get('comparison_date')
    if label:
        dates = label.split(' 至 ')
        scope.update(comparison_start=dates[0], comparison_end=dates[-1])
    context['scope'] = scope
    context.setdefault('distribution_coverage', {}).update(project_note='工程及设备分布按任务数降序，最多展示前10组。')
    candidates = _Candidates(context)
    quality = candidates.quality
    quality.append('仅反映实际生产记录；无计划、订单、故障和设备开机时长数据，不据此判断交付、人员效率或设备利用率。')
    records = records or []
    if kind == 'leadership':
        count = context['current_task_count']
        candidates.leadership(context)
    else:
        count = context.get('task_count')
        candidates.production(context, kind, records)
        candidates.projects(context, kind, records)
        if kind == 'workshop':
            candidates.confirmations(cast(Sequence[WorkshopRecord], records))
        else:
            candidates.energy(context, cast(Sequence[EquipmentRecord], records))
    candidates.task_quality(context, records)
    if not count:
        quality.append('当前周期无有效任务记录，无法据此评价生产表现。')
    return context

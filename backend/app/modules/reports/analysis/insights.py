"""Report facts calculated from whole task sets before sampling for the model."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

from app.models.domain import EquipmentRecord, WorkshopRecord
from app.modules.cutting.statistics import average
from app.modules.reports.closing_comparison import change_percent, signed_change
from app.modules.reports.analysis.common import _duration, _fact, _number, _project_distribution


def add_insight(context: dict, key: str, identifier: str, title: str, text: str) -> None:
    """Bind a verified numerical statement to a topic without prescribing its interpretation."""
    context['facts'].append(_fact(identifier, title, text, '本次报表同口径统计'))
    candidate: dict | None = next((c for c in context['candidates'] if c['id'] == key), None)
    if candidate is None:
        candidate = dict(id=key, category='distribution', title=title, evidence_ids=[], priority=1,
                         reference_count=0)
        context['candidates'].append(candidate)
        context['_references'][key] = []
    candidate['evidence_ids'].append(identifier)
    candidate['statement'] = identifier


def task_ratios(rows: Sequence[WorkshopRecord | EquipmentRecord], totals: dict) -> dict:
    lengths = len(rows) - totals["missing_length"]
    times = len(rows) - totals["missing_time"]
    pairs = [(r.cut_length, r.work_time) for r in rows
             if r.cut_length is not None and r.cut_length > 0 and r.work_time is not None and r.work_time > 0]
    return dict(length=average(totals["cut_length_m"], lengths), lengths=lengths,
                time=average(totals["work_time_seconds"], times), times=times, tasks=len(rows),
                output=float(sum(x for x, _ in pairs) * 60 / sum(y for _, y in pairs)) if pairs else None,
                pairs=len(pairs))


def _ratio_line(current: dict, previous: dict | None, field: str, count: str, name: str, unit: str) -> str:
    value = current[field]
    if value is None:
        return ''

    def show(x: float) -> str:
        return _duration(x) if field == 'time' else f'{_number(x)} {unit}'

    coverage = f"（{current[count]}/{current['tasks']} 项）" if current[count] < current['tasks'] else ''
    if not previous or previous[field] is None or coverage or previous[count] != previous['tasks']:
        return f'{name} {show(value)}{coverage}。'
    before = previous[field]
    if value == before:
        return f'两期{name}均为 {show(value)}。'
    rate = change_percent(value, before)
    suffix = f'（{signed_change(rate)}）' if rate is not None else ''
    return f'{name}由 {show(before)} 变为 {show(value)}{suffix}。'


def _project_changes(current: list[dict], previous: list[dict]) -> str:
    now = {g['project_name']: g['cut_length'] for g in current}
    prior = {g['project_name']: g['cut_length'] for g in previous}
    names = now.keys() | prior.keys()
    if len(names) < 2:
        return ''
    changes = sorted((now.get(k, 0) - prior.get(k, 0), k) for k in names)
    major = []
    if changes[-1][0] >= 0.05:
        major.append(changes[-1])
    if changes[0][0] <= -0.05:
        major.append(changes[0])
    if not major:
        return ''
    parts = []
    for value, name in major:
        direction = "增加" if value > 0 else "减少"
        if name not in prior:
            direction = "新增"
        elif name not in now:
            direction = "本期无记录，减少"
        parts.append(f'{name} {direction} {_number(abs(value))} 米')
    if len(changes) > len(major):
        rest = sum(v for v, k in changes if (v, k) not in major)
        parts.append(f'其余合计净变化 {rest:+,.1f} 米')
    return '按工程分组，' + '，'.join(parts) + '。'


def task_insights(context: dict, rows: list[WorkshopRecord] | list[EquipmentRecord],
                  previous: list[WorkshopRecord] | list[EquipmentRecord] | None, current_projects: list[dict]) -> dict:
    if not rows:
        return context
    comparison = context['comparisons']
    context['task_ratios'] = (task_ratios(rows, comparison["current"]),
                              task_ratios(previous, comparison["previous"]) if previous else None)
    if previous and not comparison["current"]["missing_length"] and not comparison["previous"]["missing_length"]:
        last_projects = _project_distribution(previous)
        if not any(p['project_name'] == '未标注工程' for group in (current_projects, last_projects) for p in group):
            context['project_changes'] = _project_changes(current_projects, last_projects)
    total = comparison['current']['work_time_seconds']
    complete = not comparison['current']['missing_time'] and total > 0
    if complete and context['anomalies']:
        seconds = sum(row['work_time'] for row in context['anomalies'])
        add_insight(context, 'C_duration', 'F044', '长任务影响',
                    f"较长的 {len(context['anomalies'])} 项共用时 {_duration(seconds)}，占总用时 {float(seconds) / float(total):.1%}。")
    if complete and context.get('unconfirmed_count'):
        seconds = sum(r.work_time for r in rows if isinstance(r, WorkshopRecord) and not r.confirmed_by and r.work_time is not None)
        add_insight(context, 'C_confirmation', 'F045', '工时归属',
                    f"{len(rows)} 项中 {len(rows) - context['unconfirmed_count']} 项已确认，"
                    f"{context['unconfirmed_count']} 项待确认，涉及 {_duration(seconds)}，占总用时 {float(seconds) / float(total):.1%}。")
    return context


def comparison_insights(context: dict) -> None:
    """Only attach previous-period interpretations after the business cutoff is known."""
    scope = context['scope']
    if scope['report_type'] == 'leadership' and not scope.get('ongoing') and scope.get('comparison_start'):
        totals = context['comparisons']
        previous = totals['previous']
        if previous and previous['task_count'] and totals['current']['task_count']:
            before, now = previous['groove_length_m'], totals['current']['groove_length_m']
            rate = change_percent(now, before)
            if now is not None and before is not None and now != before:
                delta = f'（{signed_change(rate)}）' if rate is not None else ''
                add_insight(context, 'C_groove', 'F055', '坡口长度变化',
                            f'坡口长度由 {_number(before)} 米变为 {_number(now)} 米{delta}。')
    if 'task_ratios' not in context:
        return
    now, prior = context.pop('task_ratios')
    changes = context.pop('project_changes', '')
    if scope.get('ongoing') or not scope.get('comparison_start'):
        prior = None
    size = _ratio_line(now, prior, 'length', 'lengths', '平均每项长度', '米')
    size += _ratio_line(now, prior, 'time', 'times', '平均每项用时', '')
    if size:
        add_insight(context, 'C_size', 'F041', '单项工作量', size)
    output = _ratio_line(now, prior, 'output', 'pairs', '每分钟切割长度', '米')
    if output:
        add_insight(context, 'C_output', 'F042', '单位切割用时产出', output)
    if prior and changes:
        add_insight(context, 'C_mix', 'F043', '工程增减贡献', changes)


def energy_insights(context: dict, records: list[EquipmentRecord]) -> None:
    for channel, label, identifier in [('electricity', '电耗', 'F046'), ('gas', '气耗', 'F047')]:
        groups: dict[str, list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
        count = 0
        for row in records:
            amount = row.electricity_consumption if channel == 'electricity' else row.gas_consumption
            if amount is None or amount < 0 or row.cut_length is None or row.cut_length <= 0:
                continue
            group = groups[row.project_code or row.ship_no or '未标注工程']
            group[0] += amount
            group[1] += row.cut_length
            count += 1
        if not count:
            continue
        total = sum(g[0] for g in groups.values())
        meters = sum(g[1] for g in groups.values())
        unit = context['energy_units'][channel]
        text = (f'{label}与长度均有效的 {count}/{len(records)} 项共 {_number(meters)} 米，'
                f'每百米{label} {total * 100 / meters:,.2f} {unit}。')
        if len(groups) > 1 and total:
            name, (amount, length) = max(groups.items(), key=lambda pair: pair[1][0] / total - pair[1][1] / meters)
            if name != '未标注工程':
                text += f'{name} 占匹配长度的 {length / meters:.1%}，占匹配{label}的 {amount / total:.1%}。'
        add_insight(context, 'C_' + channel, identifier, '每百米' + label, text)

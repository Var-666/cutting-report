"""Report scope and sampled model input for analysis briefs."""
from __future__ import annotations

from calendar import monthrange
from datetime import date


def period_scope(kind: str, label: str) -> dict:
    dates = label.split(' 至 ')
    if len(label) == 7:
        start = date.fromisoformat(label + '-01')
        end = start.replace(day=monthrange(start.year, start.month)[1])
        mode = 'month'
    else:
        start, end = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
        mode = 'day' if start == end else 'range'
    return dict(report_type=kind, period_start=start.isoformat(), period_end=end.isoformat(), period_mode=mode)


def model_context(context: dict) -> dict:
    """Full counts and aggregates survive sampling; links never come from the model."""
    candidates = context.get('candidates', [])
    tables = []
    for table in context.get('tables', []):
        rows = table['rows']
        if 'task_id' in (rows[0] if rows else {}):
            ids = {ref['id'] for c in candidates for ref in context['_references'][c['id']][:3] if ref['kind'] == 'task'}
            selected = [r for r in rows if str(r['task_id']) in ids]
        else:
            selected = rows[:40]
        tables.append(dict(name=table['name'], row_count=len(rows), sample_count=len(selected), rows=selected,
            coverage='完整统计覆盖全部记录；仅发送支持候选的任务样本或前40项汇总，不能把样本当作全部。'))
    return dict(profile_id=context.get('profile_id'), metrics=context.get('metrics', {}),
        scope=context['scope'], facts=context['facts'], candidates=candidates, tables=tables,
        data_quality=context['data_quality'],
        distributions={key: context[key] for key in ('comparisons', 'project_distribution', 'equipment_distribution', 'energy_by_project', 'energy_quality', 'energy_estimates', 'daily_distribution', 'distribution_coverage') if key in context})

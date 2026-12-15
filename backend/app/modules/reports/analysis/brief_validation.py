"""Bind model selections to server facts and scoped business references."""
from __future__ import annotations

import json
import re

from pydantic import ValidationError

from app.models.analysis_brief import AnalysisBrief, BriefInput
from app.modules.reports.analysis.display import analysis_sentences, strip_analysis_fact_ids


_CLOCK_TIME = re.compile(r'(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})(?!\d)')
_REPORT_TABLE_VALUE = re.compile(r'\d\s*(?:[%％]|米|项|件|条|小时|分钟|秒|kWh|Nm³)|\d+:\d{2}')


def _validate_production_columns(draft: BriefInput) -> None:
    findings = '\n'.join(item.detail for item in draft.findings)
    actions = '\n'.join(item.detail for item in draft.actions)
    if len(draft.actions) > 2:
        raise ValueError('生产综合报表最多展示两项处理建议')
    for label, text in (('主要发现', findings), ('影响评估', draft.summary), ('处理建议', actions)):
        if text and not 2 <= len(analysis_sentences(text)) <= 3:
            raise ValueError(f'生产综合报表的{label}需包含2～3句')
    titles = [item.title for item in [*draft.findings, *draft.actions]]
    visible_text = '\n'.join([draft.headline, draft.summary, findings, actions, *titles])
    if draft.key_metric_ids or '{{' in visible_text or _REPORT_TABLE_VALUE.search(visible_text):
        raise ValueError('生产综合报表正文只解释业务影响和建议，省略表格与指标卡中的数值及事实占位符')


def validate_brief(content: object, context: dict) -> dict:
    try:
        draft = BriefInput.model_validate(content)
    except ValidationError as exc:
        errors = [{'field': '.'.join(str(part)[:32] for part in error['loc'][:4]), 'error': error['type']}
                  for error in exc.errors(include_input=False, include_url=False, include_context=False)[:5]]
        raise ValueError(f'简报结构校验失败：{json.dumps(errors, ensure_ascii=True)}') from None
    if context['scope'].get('analysis_focus') == 'production_comprehensive':
        _validate_production_columns(draft)
    facts = {fact['id']: fact for fact in context['facts']}
    candidates = {candidate['id']: candidate for candidate in context['candidates']}
    if len(set(draft.key_metric_ids)) != len(draft.key_metric_ids) or any(identifier not in facts for identifier in draft.key_metric_ids):
        raise ValueError('关键指标引用不存在或重复')
    selected = set()
    findings = []
    for finding in draft.findings:
        candidate = candidates.get(finding.candidate_id)
        if candidate is None or finding.candidate_id in selected:
            raise ValueError('分析候选引用不存在或重复')
        allowed_evidence = set(candidate['evidence_ids']) & facts.keys()
        evidence = finding.evidence_ids if 'evidence_ids' in finding.model_fields_set else candidate['evidence_ids']
        if not evidence or not set(evidence) <= allowed_evidence:
            received = json.dumps([identifier[:32] for identifier in finding.evidence_ids[:8]], ensure_ascii=True)
            raise ValueError(f'发现包含无效事实引用：candidate={candidate["id"]} allowed={sorted(allowed_evidence)} received={received}')
        selected.add(finding.candidate_id)
        references = context['_references'][finding.candidate_id]
        scope = context['scope']
        device_ids = {scope.get('device_id', ''), *scope.get('comprehensive_device_ids', [])}
        if any(ref.get('device_id', '') not in device_ids
               or (ref.get('production_date') and not scope['period_start'] <= ref['production_date'] <= scope['period_end'])
               for ref in references):
            raise ValueError('业务关联不属于当前产线或周期')
        findings.append(dict(**finding.model_dump(exclude={'evidence_ids'}), evidence_ids=evidence,
                             references=references, reference_count=len(references)))
    for action in draft.actions:
        if action.candidate_id not in selected:
            raise ValueError('建议必须关联真实发现')

    def render_fact(match: re.Match) -> str:
        identifier = match[1]
        if identifier not in facts:
            raise ValueError(f'正文引用的事实不存在：{identifier[:32]}')
        return str(facts[identifier]['value'])

    observed_hours = None
    if context['scope'].get('report_type') == 'profile_cutting':
        observed_hours = {row['period'] for table in context['tables'] for row in table['rows']}

    result = draft.model_dump(exclude={'findings'})
    for item in [result, *findings, *result['actions']]:
        for key in ('headline', 'summary', 'title', 'detail'):
            if key not in item:
                continue
            text = re.sub(r'\{\{(F\d{3})\}\}', render_fact, item[key])
            if '{{' in text or '}}' in text:
                raise ValueError('正文事实占位符格式无效')
            text = strip_analysis_fact_ids(text)
            if not text:
                raise ValueError('分析结论或正文为空')
            if observed_hours is not None and any(
                f'{int(hour):02d}:{minute}' not in observed_hours for hour, minute in _CLOCK_TIME.findall(text)
            ):
                raise ValueError('分析包含报表中未列出的完工时段，请引用表内时段或{{F006}}')
            item[key] = text
    return AnalysisBrief(**result, findings=findings,
                         scope=context['scope'], data_quality=context['data_quality']).model_dump()

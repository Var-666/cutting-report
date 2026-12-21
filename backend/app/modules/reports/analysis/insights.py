"""Associate verified facts with analysis candidates across report types."""
from __future__ import annotations

from app.modules.reports.analysis.common import analysis_fact


def add_insight(context: dict, key: str, identifier: str, title: str, text: str) -> None:
    """Bind a verified numerical statement to a topic without prescribing its interpretation."""
    context['facts'].append(analysis_fact(identifier, title, text, '本次报表同口径统计'))
    candidate: dict | None = next((c for c in context['candidates'] if c['id'] == key), None)
    if candidate is None:
        candidate = dict(id=key, category='distribution', title=title, evidence_ids=[], priority=1,
                         reference_count=0)
        context['candidates'].append(candidate)
        context['_references'][key] = []
    candidate['evidence_ids'].append(identifier)
    candidate['statement'] = identifier

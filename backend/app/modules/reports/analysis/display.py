"""Display values for archived analysis cards, using only report data."""
from __future__ import annotations

import base64
import re
from functools import lru_cache
from pathlib import Path


_ANALYSIS_FACT_ID = re.compile(
    r'[ \t]*(?:\{\{\s*F[0-9]{3,}\s*\}\}|[\[［【(（]\s*F[0-9]{3,}\s*[\]］】)）]'
    r'|(?<![A-Za-z0-9_])F[0-9]{3,}(?![A-Za-z0-9_]))',
    re.IGNORECASE,
)


def strip_analysis_fact_ids(value: str) -> str:
    return _ANALYSIS_FACT_ID.sub('', str(value or '')).strip()


def analysis_sentences(value: str) -> list[str]:
    text = strip_analysis_fact_ids(value)
    return [part.strip() for part in re.split(r'(?<=[。！？!?])(?![。！？!?])|(?<=\.)\s+|\n+', text)
            if part.strip()]


def analysis_reference_label(reference: dict) -> str:
    label = str(reference.get('label') or '').strip()
    if reference.get('kind') != 'task' or (label and label != str(reference.get('id') or '')):
        return label or str(reference.get('id') or '—')
    parts = [f'{name} {str(reference[field]).strip()}' for field, name in (
        ('program_no', '程序'), ('project_code', '工程'), ('segment_name', '分段'))
        if reference.get(field) and str(reference[field]).strip()]
    if parts:
        return ' · '.join(parts)
    day = str(reference.get('production_date') or '').strip()
    return (f'{day} ' if day else '') + '切割任务（业务信息未填写）'


@lru_cache(maxsize=4)
def analysis_cover(project_root: Path) -> str:
    source = project_root / 'frontend/src/assets/home-laser-cutting.webp'
    if not source.is_file():
        source = next(iter(sorted((project_root / 'frontend/dist/assets').glob('home-laser-cutting-*.webp'))), source)
    try:
        return 'data:image/webp;base64,' + base64.b64encode(source.read_bytes()).decode('ascii')
    except OSError:
        return ''

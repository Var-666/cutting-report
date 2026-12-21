"""Stable versions of the visible tables used for report analysis."""
from app.models.domain import to_primitive
from app.modules.reports.snapshot_repository import fingerprint


def analysis_table_source_version(rows: list) -> str:
    """Return a stable version for one complete analysis table."""
    return fingerprint({"rows": sorted(to_primitive(rows), key=fingerprint)})


def combined_analysis_source_version(primary: str, secondary: str | None = None) -> str:
    """Join both visible report-table versions into one analysis version."""
    return f"{primary}.{secondary or primary}"

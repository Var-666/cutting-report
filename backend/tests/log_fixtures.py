import json
from pathlib import Path

from app.core.operations_logging import log_paths


def log_records(root: Path, **fields: object) -> list[dict]:
    rows = [json.loads(line) for path in log_paths(root / 'operations') for line in path.read_text().splitlines()]
    return [row for row in rows if all(row.get(key) == value for key, value in fields.items())]

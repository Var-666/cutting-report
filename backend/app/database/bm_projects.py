"""Read-only BM project directory; production task queries remain in their own database."""
import re
from collections.abc import Sequence

from app.database.sqlserver import SqlServerClient


SHORT_PROJECT_NUMBER = re.compile(r'[A-Z]{4}-F[0-9]{6}')
SHORT_PROJECT_NUMBER_LENGTH = 12
BM_PROJECT_PREFIX = re.compile(r'(?:[0-9]+\.)+[0-9]+')


class BmProjectRepository:
    def __init__(self, client: SqlServerClient) -> None:
        self.client = client

    def ship_names(self, project_numbers: Sequence[str]) -> dict[str, str | None]:
        numbers = sorted({value.strip().upper() for value in project_numbers if value and value.strip()})
        matches: dict[str, list[str | None]] = {number: [] for number in numbers}
        prefixed: dict[str, list[str | None]] = {number: [] for number in numbers if SHORT_PROJECT_NUMBER.fullmatch(number)}
        for offset in range(0, len(numbers), 500):
            batch = numbers[offset:offset + 500]
            batch_numbers = set(batch)
            placeholders = ','.join('?' for _ in batch)
            short_numbers = [number for number in batch if number in prefixed]
            batch_short_numbers = set(short_numbers)
            prefix_condition = ''
            if short_numbers:
                short_placeholders = ','.join('?' for _ in short_numbers)
                prefix_condition = f'OR RIGHT(UPPER(LTRIM(RTRIM(ProjectNum))), {SHORT_PROJECT_NUMBER_LENGTH}) IN ({short_placeholders})'
            rows = self.client.fetch_all(f'''
                SELECT ProjectNum AS project_number, ProjectName AS ship_name
                FROM dbo.BM_PROJECT
                WHERE UPPER(LTRIM(RTRIM(ProjectNum))) IN ({placeholders})
                {prefix_condition}
            ''', (*batch, *short_numbers))
            for row in rows:
                number = str(row.get('project_number') or '').strip().upper()
                name = str(row.get('ship_name') or '').strip() or None
                if number in batch_numbers:
                    matches[number].append(name)
                suffix = number[-SHORT_PROJECT_NUMBER_LENGTH:]
                if suffix in batch_short_numbers and BM_PROJECT_PREFIX.fullmatch(number[:-SHORT_PROJECT_NUMBER_LENGTH]):
                    prefixed[suffix].append(name)
        # Never pick an arbitrary row or multiply tasks when a source number becomes ambiguous.
        resolved = {number: names or prefixed.get(number, []) for number, names in matches.items()}
        return {number: names[0] if len(names) == 1 else None for number, names in resolved.items()}

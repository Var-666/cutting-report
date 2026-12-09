from __future__ import annotations

import json
from typing import Any

from app.database.postgres import PostgresRepository


class DefinitionRepository(PostgresRepository):
    """Read saved definitions for custom report jobs already in the queue."""

    @staticmethod
    def _decode(row: dict[str, Any], json_fields: dict[str, str]) -> dict[str, Any]:
        item = dict(row)
        for source, target in json_fields.items():
            item[target] = json.loads(item.pop(source) or "null")
        item["enabled"] = bool(item["enabled"])
        item["is_builtin"] = bool(item["is_builtin"])
        return item

    def get_query_task(self, query_task_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM query_tasks WHERE query_task_id = %s", (query_task_id,)
            ).fetchone()
        return self._decode(row, {"columns_json": "columns"}) if row is not None else None

    def get_template(self, template_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM report_templates WHERE template_id=%s", (template_id,)
            ).fetchone()
        return self._decode(row, {"config_json": "config"}) if row is not None else None

    def get_definition(self, definition_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT d.*, q.name AS query_task_name, t.name AS template_name
                FROM report_definitions d
                LEFT JOIN query_tasks q ON q.query_task_id=d.query_task_id
                JOIN report_templates t ON t.template_id=d.template_id
                WHERE d.definition_id=%s
                """,
                (definition_id,),
            ).fetchone()
        return self._decode(row, {"visual_config_json": "visual_config"}) if row is not None else None

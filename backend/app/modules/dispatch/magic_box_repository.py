"""Read-only magic-box connection settings from production SYS_CONFIG."""
from typing import Any

from app.core.sql_capacity import sql_identity
from app.database.sqlserver import SqlServerClient, SqlServerConfigurationError


CONFIG_KEYS = (
    "CUTTER_GATEWAY",
    "CUTTER_TOKEN",
    "CUTTER_SECRET",
    "CUTTER01_IP",
    "CUTTER02_IP",
    "CUTTER03_IP",
)


class MagicBoxConfigRepository:
    def __init__(self, client: SqlServerClient | None) -> None:
        self.client = client

    def configuration_rows(self) -> list[dict[str, Any]]:
        if self.client is None:
            raise SqlServerConfigurationError('魔盒配置数据源未配置')
        with sql_identity(None):
            return self.client.fetch_all(
                f"""
                SELECT CONFIG_NAME, CONFIG_VALUE
                FROM dbo.SYS_CONFIG
                WHERE CONFIG_NAME IN ({", ".join("?" for _ in CONFIG_KEYS)})
                """,
                CONFIG_KEYS,
            )

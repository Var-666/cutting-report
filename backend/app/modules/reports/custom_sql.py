from __future__ import annotations

from sqlglot import exp, parse
from sqlglot.errors import ParseError

PROHIBITED_NODE_KEYS = {
    "alter",
    "command",
    "commit",
    "create",
    "delete",
    "drop",
    "execute",
    "grant",
    "insert",
    "into",
    "merge",
    "revoke",
    "rollback",
    "set",
    "transaction",
    "truncate",
    "update",
    "use",
}

PROHIBITED_SQL_NAMES = {
    "BULK",
    "OPENQUERY",
    "OPENROWSET",
    "OPENDATASOURCE",
    "WAITFOR",
    "XP_CMDSHELL",
}


def validate_readonly_sql(sql: str) -> str:
    cleaned = sql.strip()
    if not cleaned:
        raise ValueError("SQL 不能为空")
    try:
        statements = [statement for statement in parse(cleaned, read="tsql") if statement]
    except ParseError as exc:
        raise ValueError(f"T-SQL 语法解析失败：{exc}") from exc
    if len(statements) != 1:
        raise ValueError("每次只能执行一条 SQL 语句")

    statement = statements[0]
    if not isinstance(statement, exp.Query):
        raise ValueError("自定义报表只允许 SELECT 或 WITH...SELECT 查询")

    for node in statement.walk():
        if node.key.lower() in PROHIBITED_NODE_KEYS:
            raise ValueError(
                f"检测到禁止的 SQL 结构：{node.key.upper()}"
            )

    formatted = statement.sql(dialect="tsql", pretty=True)
    upper_sql = formatted.upper()
    for name in PROHIBITED_SQL_NAMES:
        if name in upper_sql:
            raise ValueError(f"禁止使用 {name}")

    return formatted

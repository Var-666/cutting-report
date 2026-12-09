import pytest

from app.modules.reports.custom_sql import validate_readonly_sql


def test_select_is_allowed_and_formatted() -> None:
    result = validate_readonly_sql("select top (10) id, name from dbo.Task order by id desc")

    assert result.startswith("SELECT")
    assert "TOP 10" in result


def test_cte_select_is_allowed() -> None:
    result = validate_readonly_sql(
        "WITH x AS (SELECT id FROM dbo.Task) SELECT id FROM x"
    )

    assert result.startswith("WITH x AS")


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM dbo.Task",
        "UPDATE dbo.Task SET name = 'x'",
        "INSERT INTO dbo.Task(id) VALUES (1)",
        "DROP TABLE dbo.Task",
        "SELECT * INTO dbo.TaskCopy FROM dbo.Task",
        "SELECT 1; SELECT 2",
        "WAITFOR DELAY '00:00:10'",
        "SELECT * FROM OPENROWSET('provider', 'connection', 'query')",
    ],
)
def test_unsafe_or_multiple_statements_are_rejected(
    sql: str
) -> None:
    with pytest.raises(ValueError):
        validate_readonly_sql(sql)

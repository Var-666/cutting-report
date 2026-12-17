"""Run complete cutting queries on isolated task rows. SQL Server driver and plans are out of scope."""
from contextlib import closing
from datetime import date
import sqlite3

import sqlglot
from sqlglot import exp

from app.modules.cutting.service import QueryService
from tests.line_fixtures import cutting_settings


def _sqlite_expression(node):
    if isinstance(node, exp.National):
        return exp.Literal.string(node.this)
    if isinstance(node, exp.Convert):
        if str(node.args.get('style')) == '126':
            # The task fixture stores timestamps as ISO text already.
            return node.expression
        if node.this.is_type(exp.DataType.Type.DATETIME2):
            return exp.func('DATETIME', node.expression.transform(_sqlite_expression))
    if isinstance(node, exp.Cast) and node.to.is_type(exp.DataType.Type.DATETIME2):
        return exp.func('DATETIME', node.this)
    return node


def _sqlite_statement(statement):
    # SQLite has no CROSS APPLY. Inline the single correlated scalar projection.
    for join in list(statement.find_all(exp.Join)):
        if isinstance(join.this, exp.Lateral):
            lateral = join.this
            projection, = lateral.this.this.expressions
            for column in list(statement.find_all(exp.Column)):
                if column.table == lateral.alias and column.name == projection.alias:
                    column.replace((projection if isinstance(column.parent, exp.Select) else projection.this).copy())
            join.pop()
    return statement.transform(_sqlite_expression).sql('sqlite', comments=False)


class TaskSource:
    def __init__(self, rows):
        self.rows = rows

    def fetch_all(self, sql, parameters):
        result, = self.fetch_result_sets(sql, parameters)
        return result

    def fetch_result_sets(self, sql, parameters):
        with closing(sqlite3.connect(':memory:')) as db:
            db.row_factory = sqlite3.Row
            db.create_function('YEAR', 1, lambda value: date.fromisoformat(value).year)
            db.create_function('MONTH', 1, lambda value: date.fromisoformat(value).month)
            db.create_function('DATE_FROM_PARTS', 3, lambda y, m, d: date(y, m, d).isoformat())
            db.executescript("""
                ATTACH DATABASE ':memory:' AS dbo;
                CREATE TABLE dbo.task (
                    TASK_ID TEXT, OP_DATE TEXT, START_TIME TEXT, END_TIME TEXT, PROJECT_NAME TEXT, PROJECT_CODE TEXT,
                    STATUS INTEGER DEFAULT 2, MACHINE_NO TEXT DEFAULT 'Cutter01', WORK_TIME INTEGER DEFAULT 60,
                    SEGMENT_NAME TEXT, OP_PROGRAM TEXT, OP_LENGTH_CUT INTEGER, OP_LENGTH_GROOVE INTEGER, REMARK TEXT
                );
            """)
            db.executemany("""INSERT INTO dbo.task (TASK_ID, OP_DATE, START_TIME, END_TIME, PROJECT_NAME, PROJECT_CODE)
                              VALUES (?, ?, ?, ?, ?, ?)""", self.rows)
            values = tuple(value.isoformat() if isinstance(value, date) else value for value in parameters)
            names, results = [], []
            for statement in sqlglot.parse(sql, read='tsql'):
                if statement is None or isinstance(statement, exp.Set):
                    continue
                if isinstance(statement, exp.Declare):
                    names.append(statement.expressions[0].this[0].name)
                    continue
                bindings = dict(zip(names, values, strict=True)) if names else values
                cursor = db.execute(_sqlite_statement(statement), bindings)
                if cursor.description:
                    results.append([dict(row) for row in cursor])
            return results


def cutting_query_service(rows):
    settings = cutting_settings(data_source_mode='sqlserver', report_data_cache_seconds=0)
    return QueryService(settings, client=TaskSource(rows))


def detail_records(service, source, filters):
    if source == 'summary_base':
        return service.fetch_summary_data(filters).summary_records
    if source == 'workshop':
        return service.fetch_workshop_data(filters).workshop_records
    if source == 'equipment':
        return service.fetch_equipment_data(filters).records
    raise ValueError(source)

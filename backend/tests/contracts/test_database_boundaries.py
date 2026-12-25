"""Published migrations and permitted database entry points in the application."""

import ast
import os
import subprocess
from importlib.util import resolve_name
from pathlib import Path

from app.database.postgres_migrations import DIRECTORY, VERSIONS

APP = Path(__file__).resolve().parents[2] / "app"


def test_migrations_are_append_only() -> None:
    versions = tuple(sorted(path.stem for path in DIRECTORY.glob("*.sql")))
    assert versions == VERSIONS, "Register every migration in VERSIONS in file order"
    numbers = [int(name.split("_", 1)[0]) for name in versions]
    assert numbers == sorted(set(numbers)), "Migration numbers must be unique and increasing"

    # CI selects the published base. Local checks compare uncommitted changes with HEAD.
    base = os.environ.get("MIGRATION_BASE", "HEAD")
    files = subprocess.check_output(
        ["git", "ls-tree", "--name-only", base, "--", "."], cwd=DIRECTORY, text=True,
    ).splitlines()
    published = [name for name in files if name.endswith(".sql")]
    assert list(versions[:len(published)]) == [name[:-4] for name in published], (
        f"Keep migrations from {base} in place and append new versions after them"
    )
    if published:
        changed = subprocess.check_output(
            ["git", "diff", "--no-renames", "--name-status", base, "--", *published], cwd=DIRECTORY, text=True,
        )
        assert not changed, f"Published SQL is immutable. Add a new migration instead:\n{changed}"


CLIENTS = {"app.database.sqlserver.SqlServerClient", "app.database.mysql.MySqlClient"}
PROBES = {"api/database.py:test_connection", "services/database_configuration.py:test_source_connection"}
DRIVERS = {
    "pyodbc.connect": "database/sqlserver.py:SqlServerClient.connect",
    "mysql.connector.pooling.MySQLConnectionPool": "database/mysql.py:MySqlClient._get_pool",
    "psycopg_pool.ConnectionPool": "database/postgres.py:PostgresDatabase.__init__",
    "mysql.connector.connect": None,
    "mysql.connector.MySQLConnection": None,
    "mysql.connector.pooling.connect": None,
    "psycopg.connect": None,
    "psycopg.Connection.connect": None,
    "psycopg.AsyncConnection.connect": None,
    "psycopg_pool.AsyncConnectionPool": None,
}


class DatabaseCalls(ast.NodeVisitor):
    def __init__(self, path: Path) -> None:
        self.path = path.as_posix()
        self.package = ".".join(("app", *path.parent.parts))
        self.scopes: list[str] = []
        self.names: dict[str, str] = {}
        self.violations: list[str] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.asname:
                self.names[alias.asname] = alias.name

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = resolve_name("." * node.level + (node.module or ""), self.package)
        for alias in node.names:
            self.names[alias.asname or alias.name] = f"{module}.{alias.name}"

    def visit_scope(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        outer = self.names
        self.names = outer.copy()
        self.scopes.append(node.name)
        self.generic_visit(node)
        self.scopes.pop()
        self.names = outer

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = visit_scope

    def visit_Call(self, node: ast.Call) -> None:
        self.generic_visit(node)
        func = node.func.value if isinstance(node.func, ast.Subscript) else node.func
        parts = []
        while isinstance(func, ast.Attribute):
            parts.append(func.attr)
            func = func.value
        if not isinstance(func, ast.Name):
            return
        target = ".".join((self.names.get(func.id, func.id), *reversed(parts)))
        site = f"{self.path}:{'.'.join(self.scopes)}"
        if target == "app.database.postgres_migrations.apply_migrations" or (
            self.path == "database/postgres_migrations/__init__.py" and target == "apply_migrations"
        ):
            self.violations.append(f"{site}:{node.lineno} run migrations only from maintenance scripts")
        elif target in CLIENTS:
            if site == "database/source_registry.py:DatabaseSourceRegistry._new_client":
                return
            if site == "database/sqlserver_legacy.py:main" and target.endswith(".SqlServerClient"):
                return
            if site in PROBES and any(
                kw.arg == "probe" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                for kw in node.keywords
            ):
                return
            self.violations.append(f"{site}:{node.lineno} use DatabaseSourceRegistry.client instead of {target}")
        elif target in DRIVERS and site != DRIVERS[target]:
            self.violations.append(f"{site}:{node.lineno} direct database connection via {target}")


def test_application_database_entry_points() -> None:
    violations = []
    for path in sorted(APP.rglob("*.py")):
        calls = DatabaseCalls(path.relative_to(APP))
        calls.visit(ast.parse(path.read_bytes(), filename=str(path)))
        violations.extend(calls.violations)
    assert not violations, "\n".join(violations)

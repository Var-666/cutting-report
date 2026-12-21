"""Domain dependency rules and import isolation for shared report services."""

import ast
import subprocess
import sys
from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest


BACKEND = Path(__file__).resolve().parents[2]
APP = BACKEND / "app"
LINES = {"cutting", "welding", "profile_cutting", "energy"}


def imports(path: Path) -> Iterator[tuple[str, int, bool]]:
    """Resolve absolute, relative, local and type-only imports, including package imports."""
    package = ".".join(path.parent.relative_to(BACKEND).parts)
    tree = ast.parse(path.read_bytes(), filename=str(path))
    type_only = {
        item
        for node in ast.walk(tree)
        if isinstance(node, ast.If) and ast.unparse(node.test) in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}
        for statement in node.body
        for item in ast.walk(statement)
        if isinstance(item, (ast.ImportFrom, ast.Import))
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield f"{base}.{alias.name}", node.lineno, node in type_only
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno, node in type_only


def test_domain_dependencies_are_acyclic_and_respect_report_boundaries() -> None:
    runtime: set[tuple[str, str]] = set()
    annotations: set[tuple[str, str]] = set()
    violations = []
    domains = {p.name for p in (APP / "modules").iterdir() if (p / "__init__.py").exists()}
    for path in sorted(APP.rglob("*.py")):
        relative = path.relative_to(APP)
        root = relative.parts[0]
        source = relative.parts[1] if root == "modules" else None
        for name, line, type_only in imports(path):
            if not name.startswith("app.modules."):
                continue
            target = name.split(".")[2]
            if target not in domains or target == source:
                continue
            if source in domains:
                (annotations if type_only else runtime).add((source, target))
            if (
                source == "reports"
                or (source in {"alarms", "automation"} and target in LINES)
                or (target == "production_reports" and root not in {"runtime", "api", "workers", "worker.py"})
            ):
                kind = "type-only" if type_only else "runtime"
                violations.append(f"{relative}:{line} imports {name} ({kind})")
    assert not violations, "\n".join(violations)

    for label, edges in (("runtime", runtime), ("including type hints", runtime | annotations)):
        graph = TopologicalSorter()
        for source, target in sorted(edges):
            graph.add(source, target)
        try:
            graph.prepare()
        except CycleError as exc:
            cycle = " -> ".join(reversed(exc.args[1]))
            pytest.fail(f"Domain import cycle ({label}): {cycle}")


def test_energy_calculation_and_shared_analysis_load_without_cutting() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys

from app.modules.energy import periods, tasks
from app.modules.reports import reads
from app.modules.reports.analysis import engine, insights, llm
from app.modules.alarms import analysis
from app.modules.profile_cutting import analysis as profile_analysis
from app.modules.welding import service

loaded = [name for name in sys.modules if name.startswith('app.modules.cutting.')]
if loaded:
    raise RuntimeError(f'Unexpected cutting dependencies: {loaded}')
""",
        ],
        cwd=BACKEND,
        check=True,
    )

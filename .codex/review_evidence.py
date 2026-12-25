"""Correlate validation hooks with the command completed in this turn."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shlex
import xml.etree.ElementTree as ET

from review_context import clean


def version(files: dict) -> str:
    # Staging unchanged code does not invalidate a worktree test.
    data = {k: v[0] for k, v in files.items() if v[0] is not None}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def parse(command: str) -> tuple[str, list[str], str] | None:
    if not command or re.search(r"[\n;&|\x60$<>()]", command):
        return None
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    if not words:
        return None
    exe, args = Path(words[0]).name, words[1:]
    base = "."
    if exe in ("bash", "sh") and args and args[0] in ("scripts/test_local.sh", "./scripts/test_local.sh"):
        exe, args = "test_local.sh", args[1:]
    elif re.fullmatch(r"python[0-9.]*", exe) and args[:2] == ["-m", "pytest"]:
        exe, args = "pytest", args[2:]
    elif exe == "pnpm":
        if args[:2] in (["--dir", "frontend"], ["-C", "frontend"]):
            base, args = "frontend", args[2:]
        if args[:1] in (["run"], ["exec"]):
            args = args[1:]
        if not args:
            return None
        exe, args = args[0], args[1:]
    elif exe == "git" and args[:1] in (["commit"], ["push"]):
        return "git " + args[0], [], base
    if exe not in ("pytest", "vitest", "test_local.sh", "ruff", "pyright", "typecheck", "typecheck:tests",
                   "lint", "test", "test:coverage", "test:e2e", "playwright"):
        return None
    if exe in ("test", "test:coverage", "test:e2e", "lint", "typecheck", "typecheck:tests") and Path(words[0]).name != "pnpm":
        return None
    if any(w in ("--help", "-h", "--version", "--collect-only", "--co", "--list", "--setup-only") for w in args):
        return None
    return exe, args, base


def safe_command(command: str, exe: str) -> str:
    """Retain common test selectors and flags, never arbitrary shell arguments."""
    if exe.startswith("git "):
        return exe
    words = shlex.split(command)
    allowed = re.compile(
        r"(?:\.?\.?/)*(?:\.venv/bin/)?(?:python[0-9.]*|pytest|ruff|pnpm|vitest|playwright)"
        r"|(?:backend|frontend|scripts)(?:/[\w./-]+)?(?:::\w+)*"
        r"|--(?:junit-?xml|outputFile)=[\w./-]+\.xml|[\w./-]+\.xml"
        r"|-[qmvsx]+|--(?:dir|coverage|quiet|reporter=junit)|-C|exec|run|test(?::[\w-]+)?|check|lint|typecheck|pyright"
    )
    return " ".join(w if allowed.fullmatch(w) else "…" for w in words)[:600]


def report(path: Path, root: Path, read: bool) -> dict:
    if (path.suffix != ".xml" or root not in path.parents or path.resolve() != path
            or not path.is_file() or path.stat().st_size > 4_000_000):
        return {}
    raw = path.read_bytes()
    result = {"stamp": [path.stat().st_mtime_ns, hashlib.sha256(raw).hexdigest()]}
    if not read or b"<!DOCTYPE" in raw:
        return result
    try:
        tree = ET.fromstring(raw)
    except ET.ParseError:
        return result
    if tree.tag not in ("testsuites", "testsuite"):
        return result
    counts: dict[str, int] = {}
    cases = []
    for test in tree.iter("testcase"):
        state = next((k for k in ("error", "failure", "skipped") if test.find(k) is not None), "passed")
        counts[state] = counts.get(state, 0) + 1
        if len(cases) < 100:
            name = test.get("classname", "") + "::" + test.get("name", "")
            cases.append([clean(name.split("[")[0])[:180], state])
    if counts:
        result.update(counts=counts, cases=cases)
    return result


def capture(event: dict, root: Path, directory: Path, snapshot) -> None:
    key = event.get("tool_use_id")
    inputs = event.get("tool_input") or {}
    command = inputs.get("command") or inputs.get("cmd", "")
    parsed = parse(command)
    if not key or not parsed:
        return
    exe, args, base = parsed
    path = directory / "commands.json"
    records = json.loads(path.read_text()) if path.exists() else {}
    cwd = Path(inputs.get("workdir") or event.get("cwd") or root)
    xml = "tmp/test-results/backend.xml" if exe == "test_local.sh" else ""
    for index, arg in enumerate(args):
        if arg.split("=")[0] in ("--junitxml", "--junit-xml", "--outputFile"):
            xml = arg.split("=", 1)[1] if "=" in arg else next(iter(args[index + 1:]), "")
    file = cwd / base / xml
    if event["hook_event_name"] == "PreToolUse":
        targets = [a for a in args if re.fullmatch(r"[\w./-]+\.(?:py|ts|vue)(?:::\w+)*|(?:backend|frontend)/[\w/-]+", a)]
        records[key] = dict(command=exe, invocation=safe_command(command, exe), targets=targets[:40],
                            before=version(snapshot()),
                            prior=report(file, root, False).get("stamp"))
    elif key in records:
        record = records[key]
        record["stable"] = record["before"] == version(snapshot())
        data = report(file, root, True)
        if data.pop("stamp", None) != record["prior"]:
            record.update(data)
    else:
        return
    path.write_text(json.dumps(records, ensure_ascii=False))


def evidence(directory: Path, commands: dict, current: str, staged: bool) -> dict:
    path = directory / "commands.json"
    if not path.exists():
        return {}
    result = {}
    for key, record in json.loads(path.read_text()).items():
        status, code = commands.get(key, (None, None))
        valid = record.pop("stable", False) and record["before"] == current and not staged
        record.pop("prior")
        result[f"E{len(result) + 1}"] = dict(record, current=valid, status=status, exitCode=code)
    return result

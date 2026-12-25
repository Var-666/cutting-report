"""Run the project hooks in real Git worktrees, replacing only the external reviewer."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    cli = tmp_path / "codex"
    cli.write_text("""#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = sys.argv
assert args[args.index('--sandbox')+1] == 'read-only'
assert args[args.index('--disable')+1] == 'hooks'
assert '--ephemeral' in args
assert json.loads(Path(args[args.index('--output-schema')+1]).read_text())['type'] == 'object'
with Path('reviews').open('a') as stream:
    print(json.dumps(sys.stdin.read()), file=stream)
Path(args[args.index('-o')+1]).write_text(Path('reply').read_text())
""")
    cli.chmod(0o700)
    root = tmp_path / "测试 repo"
    (root / "backend/app").mkdir(parents=True)
    (root / ".codex").mkdir()
    for name in ("hooks.json", "review.py", "review.schema.json"):
        shutil.copyfile(ROOT / ".codex" / name, root / ".codex" / name)
    (root / "backend/app/report.py").write_text("old = 0\nlimit = 10\n")
    (root / "reply").write_text('{"verdict":"pass","findings":[]}')
    git(root, "init", "-q")
    git(root, "add", "backend")
    git(root, "commit", "-qm", "initial")
    return root


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                   cwd=repo, check=True)


def hook(repo: Path, kind: str, turn: str = "1", **fields: object) -> dict:
    events = json.loads((repo / ".codex/hooks.json").read_text())["hooks"]
    command = events[kind][0]["hooks"][0]["command"]
    payload = dict(hook_event_name=kind, session_id="test", turn_id=turn, **fields)
    return json.loads(subprocess.check_output(
        ["sh", "-c", command], cwd=repo / "backend", input=json.dumps(payload), text=True,
    ))


def reviews(repo: Path) -> list[str]:
    return [json.loads(line) for line in (repo / "reviews").read_text().splitlines()]


def status(repo: Path) -> str:
    return json.loads((repo / ".git/codex-review/latest.json").read_text())["status"]


def reject(repo: Path) -> None:
    (repo / "reply").write_text(json.dumps({
        "verdict": "changes_requested",
        "findings": [{"path": "backend/app/report.py", "line": 2, "trigger": "end", "impact": "duplicate"}],
    }))


def test_preserves_dirty_baseline_across_continuation_and_commit(repo: Path) -> None:
    file = repo / "backend/app/report.py"
    file.write_text("old = 1\nlimit = 10\n")
    git(repo, "add", "backend")
    file.write_text("old = 2\nlimit = 10\n")
    draft = repo / "backend/app/draft.py"
    draft.write_text("draft = 1\n")
    hook(repo, "PreToolUse")
    file.write_text("old = 2\nlimit = 11\n")
    reject(repo)
    assert hook(repo, "Stop")["decision"] == "block"
    hook(repo, "PreToolUse")
    file.write_text("old = 2\nlimit = 12\n")
    draft.write_text("draft = 2\n")
    git(repo, "add", "backend")
    git(repo, "commit", "-qm", "combined")
    (repo / "reply").write_text('{"verdict":"pass","findings":[]}')
    assert "decision" not in hook(repo, "Stop", stop_hook_active=True)
    first, second = reviews(repo)
    assert "-limit = 10\n+limit = 11" in first and "draft.py" not in first
    assert "-limit = 10\n+limit = 12" in second and "-draft = 1\n+draft = 2" in second
    assert all("+old =" not in diff for diff in (first, second))
    assert status(repo) == "pass"
    assert not list((repo / ".git/codex-review").glob("*/before.json.gz"))


@pytest.mark.parametrize("changed", [True, False])
def test_unresolved_never_requests_a_second_continuation(repo: Path, changed: bool) -> None:
    reject(repo)
    file = repo / "backend/app/report.py"
    hook(repo, "PreToolUse")
    file.write_text("old = 0\nlimit = 11\n")
    assert hook(repo, "Stop")["decision"] == "block"
    hook(repo, "PreToolUse")
    if changed:
        file.write_text("old = 0\nlimit = 12\n")
    result = hook(repo, "Stop", stop_hook_active=True)
    assert "systemMessage" in result and "decision" not in result
    assert hook(repo, "Stop", stop_hook_active=True) == {}
    assert len(reviews(repo)) == (2 if changed else 1)
    assert status(repo) == "unresolved"


def test_skip_non_production_changes_and_review_index_only_delta(repo: Path) -> None:
    component = repo / "frontend/src/Page.vue"
    component.parent.mkdir(parents=True)
    component.write_text("<template>Hello</template>\n<style>.a{color:red}</style>")
    (repo / ".gitignore").write_text("ignored.py\n")
    hook(repo, "PreToolUse")
    component.write_text("<template>Hello</template>\n<style>.a{color:blue}</style>")
    (repo / "backend/app/ignored.py").write_text("private = True\n")
    (repo / "README.md").write_text("Notes")
    assert hook(repo, "Stop") == {}
    assert not (repo / "reviews").exists()
    hook(repo, "PreToolUse", "2")
    file = repo / "backend/app/report.py"
    original = file.read_text()
    file.write_text("old = 0\nlimit = 13\n")
    git(repo, "add", "backend")
    file.write_text(original)
    hook(repo, "Stop", "2")
    diff, = reviews(repo)
    assert "-limit = 10\n+limit = 13" in diff
    assert "ignored.py" not in diff and "Page.vue" not in diff


def test_invalid_verdict_is_not_a_pass(repo: Path) -> None:
    hook(repo, "PreToolUse")
    (repo / "backend/app/report.py").write_text("limit = 0\n")
    (repo / "reply").write_text('{"verdict":"pass"}')
    assert "systemMessage" in hook(repo, "Stop")
    assert status(repo) == "error"


def test_failed_first_snapshot_cannot_be_replaced_by_later_tool(repo: Path) -> None:
    file = repo / "backend/app/report.py"
    file.write_bytes(b"\xff")
    assert "systemMessage" in hook(repo, "PreToolUse")
    file.write_text("limit = 13\n")
    hook(repo, "PreToolUse")
    assert "systemMessage" in hook(repo, "Stop")
    assert status(repo) == "error"
    assert not (repo / "reviews").exists()

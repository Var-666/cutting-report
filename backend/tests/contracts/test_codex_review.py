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
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home"))
    cli = tmp_path / "codex"
    cli.write_text("""#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = sys.argv
if args[1] == 'app-server':
    for line in sys.stdin:
        call = json.loads(line)
        if 'id' not in call:
            continue
        result = {}
        fields = call['params']
        if call['method'] == 'thread/turns/list':
            result = {'data': [{'id':'1'}, {'id':'past'}]}
        if call['method'] == 'thread/items/list':
            tid = fields['turnId']
            items = [dict(type='userMessage', id='original', content=[dict(type='text',text='改上界')])]
            if Path(tid+'.items').exists():
                items = json.loads(Path(tid+'.items').read_text())
            pos = int(fields.get('cursor',0))
            result = dict(data=[dict(turnId=tid,item=i) for i in items[pos:pos+1]],
                          nextCursor=str(pos+1) if pos+1<len(items) else None)
        print(json.dumps(dict(id=call['id'],result=result)),flush=True)
    sys.exit()

assert args[args.index('--sandbox')+1] == 'read-only'
assert args[args.index('--disable')+1] == 'hooks'
assert '--ephemeral' in args
spec = json.loads(Path(args[args.index('--output-schema')+1]).read_text())['properties']
extract = 'criteria' in spec
with Path('extractions' if extract else 'reviews').open('a') as stream:
    print(json.dumps(sys.stdin.read()), file=stream)
Path(args[args.index('-o')+1]).write_text(Path('requirements' if extract else 'reply').read_text())
""")
    cli.chmod(0o700)
    root = tmp_path / "测试 repo"
    (root / "backend/app").mkdir(parents=True)
    shutil.copytree(ROOT / ".codex", root / ".codex")
    (root / "backend/app/report.py").write_text("old = 0\nlimit = 10\n")
    set_requirements(root)
    accept(root)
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


def set_requirements(repo: Path, kind: str = "explicit", quote: str = "改上界") -> None:
    (repo / "requirements").write_text(json.dumps(dict(
        scope="resolved", plan="", criteria=[dict(kind=kind, check="上界", refs=[dict(source="U1", quote=quote)])],
    )))


def accept(repo: Path, *refs: str) -> None:
    (repo / "reply").write_text(json.dumps(dict(
        verdict="pass", checks=[dict(id="R1", status="met", reason="符合", evidence=refs)], findings=[],
    )))


def latest(repo: Path) -> dict:
    return json.loads((repo / ".git/codex-review/latest.json").read_text())


def reject(repo: Path) -> None:
    (repo / "reply").write_text(json.dumps({
        "verdict": "changes_requested",
        "checks": [dict(id="R1", status="violated", reason="重复计入", evidence=[])],
        "findings": [{"criterion": "R1", "category": "根因", "path": "backend/app/report.py", "line": 2, "trigger": "end", "impact": "duplicate"}],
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
    accept(repo)
    assert "decision" not in hook(repo, "Stop", stop_hook_active=True)
    assert len((repo / "extractions").read_text().splitlines()) == 1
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


def user(text: str) -> dict:
    return dict(type="userMessage", id="msg", content=[dict(type="text", text=text)])


def test_matching_plan_and_followup_are_traceable_and_private(repo: Path) -> None:
    plan = Path(os.environ["CODEX_HOME"]) / "plans/test/shift/PLAN.md"
    plan.parent.mkdir(parents=True)
    plan.write_text(f"项目 {repo}\n班次核对\n1. 上界不计入\n")
    other = plan.parent.parent / "other/PLAN.md"
    other.parent.mkdir()
    other.write_text("项目 /wrong\n跨项目干扰")
    (repo / "past.items").write_text(json.dumps([user("同意班次核对计划")]))
    (repo / "1.items").write_text(json.dumps([
        user("继续第 1 项\npassword=private123"),
        dict(type="functionCallOutput", kind="delegation", namespace="codex_app", name="send_message_to_thread",
             id="extra", output="<input>仅改上界</input>"),
        user("【项目独立审查·一次续做】自动消息"),
    ]))
    refs = [dict(source=k, quote=v) for k, v in
            [("U1", "继续第 1 项"), ("U2", "仅改上界"), ("H3", "同意班次核对计划"), ("P4", "上界不计入")]]
    (repo / "requirements").write_text(json.dumps(dict(
        scope="resolved", plan="P4", criteria=[dict(kind="adopted", check="仅排除上界", refs=refs)],
    )))
    hook(repo, "PreToolUse")
    (repo / "backend/app/report.py").write_text("limit = 9\n")
    hook(repo, "Stop")
    record = latest(repo)
    assert record["status"] == "pass"
    origins = record["criteria"]["R1"]["refs"]
    assert origins[-1]["line"] == 3 and origins[-1]["path"] == str(plan)
    assert origins[1]["item"] == "extra" and origins[2]["turn"] == "past"
    extraction = json.loads((repo / "extractions").read_text())
    for text in ("private123", "跨项目干扰", "自动消息"):
        assert text not in extraction and text not in reviews(repo)[0]
    assert "继续第 1 项" not in json.dumps(record, ensure_ascii=False)


@pytest.mark.parametrize("cause", ["missing", "fabricated", "omitted", "unclear"])
def test_incomplete_sources_never_trigger_a_fix(repo: Path, cause: str) -> None:
    hook(repo, "PreToolUse")
    (repo / "backend/app/report.py").write_text("old = 0\nlimit = 11\n")
    reject(repo)
    if cause == "missing":
        (repo / "1.items").write_text("[]")
    elif cause == "fabricated":
        set_requirements(repo, quote="不存在的批准")
    elif cause == "omitted":
        (repo / "1.items").write_text(json.dumps([user("改上界"), user("不得改数据库")]))
    else:
        (repo / "requirements").write_text('{"scope":"unclear","plan":"","criteria":[]}')
    assert "decision" not in hook(repo, "Stop")
    assert status(repo) == "inconclusive" and not (repo / "reviews").exists()


@pytest.mark.parametrize("cause", ["wrong_line", "wrong_id", "duplicate", "unlinked", "fake_evidence", "contradiction"])
def test_invalid_review_does_not_block_or_pass(repo: Path, cause: str) -> None:
    hook(repo, "PreToolUse")
    (repo / "backend/app/report.py").write_text("old = 0\nlimit = 11\n")
    reject(repo)
    path = repo / "reply"
    reply = json.loads(path.read_text())
    if cause == "wrong_line":
        reply["findings"][0]["line"] = 1
    elif cause == "wrong_id":
        reply["checks"][0]["id"] = "R3"
    elif cause == "duplicate":
        reply["checks"] *= 2
    elif cause == "unlinked":
        reply["findings"][0]["criterion"] = "project"
    elif cause == "fake_evidence":
        reply["checks"][0]["evidence"] = ["E9"]
    else:
        reply["verdict"] = "pass"
    path.write_text(json.dumps(reply))
    assert "decision" not in hook(repo, "Stop")
    assert status(repo) == "error"


def test_real_pytest_results_are_versioned_and_never_overwrite_failures(repo: Path) -> None:
    import sys

    tests = repo / "backend/tests"
    tests.mkdir()
    file = tests / "test_shift.py"
    hook(repo, "PreToolUse")
    file.write_text("def test_end():\n    assert False\n\ndef test_start():\n    assert True\n")
    items = [user("改上界")]
    for key, selection in (("first", ""), ("second", "::test_start"), ("final", "")):
        if key == "final":
            file.write_text("def test_end():\n    assert 2 not in range(2)\n")
        args = [sys.executable, "-m", "pytest", "-q", "backend/tests/test_shift.py" + selection, "--junitxml=run.xml"]
        fields = dict(tool_use_id=key, tool_input=dict(command=" ".join(args)))
        hook(repo, "PreToolUse", **fields)
        code = subprocess.run(args, cwd=repo, capture_output=True, check=False).returncode
        assert code == (1 if key == "first" else 0)
        hook(repo, "PostToolUse", **fields)
        items.append(dict(type="commandExecution", id=key, status="failed" if code else "completed", exitCode=code))
    (repo / "1.items").write_text(json.dumps(items))
    set_requirements(repo, "verification")
    accept(repo, "E3")
    hook(repo, "Stop")
    assert status(repo) == "pass" and "test_shift.py" in reviews(repo)[0]
    first, second, final = latest(repo)["evidence"].values()
    assert first["counts"] == {"failure": 1, "passed": 1} and first["exitCode"] == 1
    assert not first["current"] and not second["current"] and second["counts"] == {"passed": 1}
    assert final["current"] and final["cases"] == [["backend.tests.test_shift::test_end", "passed"]]


@pytest.mark.parametrize("cause", ["skip", "stale", "failed", "missing_exit", "missing_run", "index"])
def test_unverified_pass_is_rejected(repo: Path, cause: str) -> None:
    file = repo / "backend/app/report.py"
    file.write_text("old = 0\nlimit = 11\n")
    hook(repo, "PreToolUse")
    file.write_text("old = 0\nlimit = 12\n")
    if cause == "index":
        git(repo, "add", "backend")
        file.write_text("old = 0\nlimit = 11\n")
    report = repo / "run.xml"
    report.write_text("<testsuite><testcase name='old'/></testsuite>")
    items = [user("改上界")]
    for key, cmd in [("fake", "printf '999 passed'"), ("real", "pnpm exec vitest run --outputFile=run.xml")]:
        fields = dict(tool_use_id=key, tool_input=dict(command=cmd))
        hook(repo, "PreToolUse", **fields)
        if key == "real" and cause == "skip":
            report.write_text("<testsuite><testcase name='end'><skipped/></testcase></testsuite>")
        hook(repo, "PostToolUse", tool_response="999 passed", **fields)
        if cause != "missing_exit":
            items.append(dict(type="commandExecution", id=key, status="completed", exitCode=int(cause == "failed")))
    if cause == "stale":
        file.write_text("old = 0\nlimit = 13\n")
    (repo / "1.items").write_text(json.dumps(items))
    set_requirements(repo, "verification")
    accept(repo, *([] if cause == "missing_run" else ["E1"]))
    assert "decision" not in hook(repo, "Stop")
    assert status(repo) == "inconclusive"
    evidence, = latest(repo)["evidence"].values()
    assert evidence.get("counts") == ({"skipped": 1} if cause == "skip" else None)
    if cause == "index":
        assert "-limit = 11\n+limit = 12" in reviews(repo)[0]
        assert not evidence["current"]


def test_deleted_test_can_be_located_then_restored_without_another_review(repo: Path) -> None:
    test = repo / "frontend/tests/access.spec.ts"
    test.parent.mkdir(parents=True)
    test.write_text("expect(canRead()).toBe(false)\n")
    hook(repo, "PreToolUse")
    test.unlink()
    reject(repo)
    path = repo / "reply"
    result = json.loads(path.read_text())
    result["findings"][0].update(path="frontend/tests/access.spec.ts", line=1, category="测试有效性")
    path.write_text(json.dumps(result))
    assert hook(repo, "Stop")["decision"] == "block"
    test.write_text("expect(canRead()).toBe(false)\n")
    assert "decision" not in hook(repo, "Stop", stop_hook_active=True)
    assert status(repo) == "no_changes" and len(reviews(repo)) == 1


def test_unknown_verification_stays_inconclusive(repo: Path) -> None:
    hook(repo, "PreToolUse")
    (repo / "backend/app/report.py").write_text("limit = 0\n")
    set_requirements(repo, "verification")
    (repo / "reply").write_text(json.dumps(dict(
        verdict="inconclusive", checks=[dict(id="R1", status="unknown", reason="缺少实测", evidence=[])],
        findings=[],
    )))
    assert "decision" not in hook(repo, "Stop")
    assert latest(repo)["checks"][0]["status"] == "unknown" and status(repo) == "inconclusive"

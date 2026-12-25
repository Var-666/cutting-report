"""Read only the retained turns of the active local Codex thread."""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Timer

CONTINUATION = "【项目独立审查·一次续做】"
REFERENCE = re.compile(r"继续|接着|刚刚|按上|这些|上述|以上|(?:这|前|那)[一二三四五六七八九几些个\d]|PLAN\.md|之前|刚才|前面|第\s*\w+\s*项|计划|方案|同上|按你|如上|照做|同意|按原|照旧|continue|previous|plan\b|as discussed", re.I)
SECRET = re.compile(
    r"(?i)(?:password|passwd|secret|token|api[_-]?key|authorization|密码|密钥|令牌)[\"']?\s*[:=：]\s*.*"
    r"|(?:\bBearer\s+|sk-|gh[pousr]_|github_pat_)[\w./+=-]{8,}|://[^\s/]+:[^\s/]+@"
    r"|-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*"
)


class Uncertain(Exception):
    """A missing input is not a successful review or a reason to change code."""


def clean(text: str) -> str:
    return SECRET.sub("[已隐去]", text)


def user_text(item: dict) -> str:
    if item["type"] == "userMessage":
        parts = item["content"]
        if any(p["type"] != "text" for p in parts):
            raise Uncertain("本轮包含不能自动核对的非文本输入")
        return "".join(p["text"] for p in parts).strip()
    if (item["type"] == "functionCallOutput" and item.get("kind") == "delegation"
            and item.get("namespace") == "codex_app" and item.get("name") in ("create_thread", "send_message_to_thread")):
        match = re.search(r"<input>(.*?)</input>", item["output"], re.S)
        if match:
            return html.unescape(match[1]).strip()
    return ""


def context(event: dict, root: Path, cli: str, env: dict) -> tuple[dict, dict, dict]:
    sid, tid = event["session_id"], event["turn_id"]
    if not re.fullmatch(r"[\w-]+", sid):
        raise Uncertain("无效会话标识")
    sources: dict[str, str] = {}
    origins: dict[str, dict] = {}
    commands = {}
    proc = subprocess.Popen([cli, "app-server"], cwd=root, env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    timeout = Timer(20, proc.kill)
    timeout.start()
    serial = 0

    def rpc(method: str, **params) -> dict:
        nonlocal serial
        serial += 1
        request = dict(method=method, params=params)
        if method != "initialized":
            request["id"] = serial
        proc.stdin.write((json.dumps(request) + "\n").encode())
        proc.stdin.flush()
        if method == "initialized":
            return {}
        for line in proc.stdout:
            reply = json.loads(line)
            if reply.get("id") == serial and "method" not in reply:
                if "result" not in reply:
                    break
                return reply["result"]
        raise Uncertain("无法读取本轮持久会话记录")

    def read_turn(turn: str, current: bool) -> None:
        cursor = None
        for _ in range(60):
            page = rpc("thread/items/list", threadId=sid, turnId=turn, limit=50,
                       sortDirection="asc", **({"cursor": cursor} if cursor else {}))
            for row in page["data"]:
                if row["turnId"] != turn:
                    raise Uncertain("会话记录轮次不匹配")
                item = row["item"]
                if current and item["type"] == "commandExecution":
                    commands[item["id"]] = (item.get("status"), item.get("exitCode"))
                    continue
                prefix = "U" if current else "H"
                if not current and item["type"] == "agentMessage" and item.get("phase") == "final_answer":
                    prefix = "A"
                    text = item["text"].split("<oai-mem-citation>")[0].strip()
                elif (not current and item["type"] == "userMessage"
                      and any(p.get("type") != "text" for p in (item.get("content") or []))):
                    continue
                else:
                    text = user_text(item)
                if not text or text.startswith(CONTINUATION):
                    continue
                key = prefix + str(len(sources) + 1)
                sources[key] = clean(text)
                origins[key] = {"turn": turn, "item": item["id"]}
            cursor = page.get("nextCursor")
            if not cursor:
                return
        raise Uncertain("会话记录分页超限")

    try:
        rpc("initialize", clientInfo={"name": "project_review", "version": "1"},
            capabilities={"experimentalApi": True})
        rpc("initialized")
        read_turn(tid, True)
        if not sources:
            raise Uncertain("未取得本轮原始用户输入")
        request = "\n".join(sources.values())
        linked = REFERENCE.search(request)
        if linked:
            turns = rpc("thread/turns/list", threadId=sid, limit=9, sortDirection="desc", itemsView="notLoaded")
            ids = [t["id"] for t in turns["data"]]
            if tid not in ids:
                raise Uncertain("无法确定当前历史位置")
            # Preserve chronology. Never read later or reverted turns.
            previous = ids[ids.index(tid) + 1:]
            for turn in reversed(previous[:4]):
                read_turn(turn, False)
    finally:
        timeout.cancel()
        proc.stdin.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()

    if linked:
        plans = (Path(env.get("CODEX_HOME") or Path.home() / ".codex") / "plans").resolve()
        paths = set((plans / sid).glob("*/PLAN.md"))
        # Cross-session handoff only by a plan path explicitly cited in this thread.
        for text in sources.values():
            for path in re.findall(re.escape(str(plans)) + r"/[\w-]+/[\w.-]+/PLAN\.md", text):
                paths.add(Path(path))
        for path in sorted(paths):
            if not path.is_file() or path.resolve() != path or path.stat().st_size > 64_000:
                continue
            text = path.read_text(encoding="utf-8")
            if not any(s.strip() in (str(root), "项目 " + str(root), "项目路径 " + str(root))
                       for s in text.splitlines()):
                continue
            key = "P" + str(len(sources) + 1)
            sources[key] = clean(text)
            origins[key] = {"path": str(path)}
    if len(json.dumps(sources, ensure_ascii=False).encode()) > 100_000:
        raise Uncertain("相关上下文过长，无法完整核对")
    return sources, origins, commands

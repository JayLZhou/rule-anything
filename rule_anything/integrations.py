"""Put the guard in front of real agents.

* Claude Code: ``PreToolUse`` / ``PostToolUse`` / ``PostToolUseFailure`` hooks (``rule-anything hook claude-code``)
* Any MCP client: wrap any MCP server (``rule-anything mcp-proxy -- <server command>``)
* Any MCP client: ask the rules directly (``rule-anything mcp``)
* Python agents: ``Guard.wrap`` (see guard.py)
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .guard import Guard
from .project import CONFIG, STATE, Project

# --------------------------------------------------------------------------- Claude Code


def _find_root(start: str) -> Path | None:
    """The nearest folder with a rule-anything.yaml, without parsing anything."""
    p = Path(start).resolve()
    for d in [p, *p.parents]:
        if (d / CONFIG).exists():
            return d
    return None


def claude_code_hook(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout, root: str | None = None) -> int:
    """Handle one Claude Code hook event. Always exits 0; decisions travel as JSON.

    The workspace is ``root`` (``setup`` writes it into the hook command), else
    ``$CLAUDE_PROJECT_DIR``, else the event's cwd. It is never taken from the cwd when
    a root is known: the agent's ``cd`` must not be able to pick another rule set.

    PreToolUse: emits ``deny`` or ``ask`` when a rule objects, a system message for
    ``warn``, and nothing at all otherwise, so Claude Code's own permission settings
    still apply: rule-anything never approves a call on its own. If anything goes
    wrong while rules are enforced, the call is denied (fail closed).
    PostToolUse / PostToolUseFailure: add the call and its result (or error) to the trace.
    """
    raw = stdin.read()
    try:
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise ValueError("hook input is not a JSON object")
    except ValueError:
        event = {}
    name = event.get("hook_event_name", "PreToolUse")
    base = root or os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or os.getcwd()
    ws = _find_root(base)
    if ws is None:
        return 0  # no workspace at all: nothing to enforce
    enforced = (ws / STATE / "enabled.json").exists()
    try:
        if not event:
            raise ValueError("unreadable hook input")
        project = Project.open(ws)
        guard = Guard(project)
        session = f"claude-{event.get('session_id', 'default')}"
        tool = str(event.get("tool_name", ""))
        args = event.get("tool_input") or {}
        if not isinstance(args, dict):
            args = {"input": args}
        if name == "PostToolUse":
            guard.record(tool, args, session, result=event.get("tool_response"))
            return 0
        if name == "PostToolUseFailure":
            err = event.get("error") or event.get("tool_response") or "tool call failed"
            guard.record(tool, args, session, result={"failed": True, "error": err})
            return 0
        if name != "PreToolUse":
            return 0
        d = guard.check(tool, args, session=session, record=False, agent="claude-code",
                        ctx={"cwd": event.get("cwd") or ""})
    except Exception as e:
        if enforced:
            _emit(stdout, "deny", f"rule-anything could not evaluate this call ({type(e).__name__}: {e}); "
                                  "denying because rules are enforced")
        return 0
    if d.decision in ("deny", "ask"):
        _emit(stdout, d.decision, f"rule-anything: {d.verdict.reason()}")
    elif d.verdict.decision == "warn" or (not d.enforced and d.verdict.violated):
        prefix = "[shadow] would " + d.verdict.decision if not d.enforced else "warning"
        json.dump({"systemMessage": f"rule-anything {prefix}: {d.verdict.reason()}"}, stdout)
    return 0


def _emit(out: TextIO, decision: str, reason: str) -> None:
    json.dump({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}, out)


def setup_claude_code(root: Path, command: str = "rule-anything") -> Path:
    settings = root / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = json.loads(settings.read_text()) if settings.exists() else {}
    hooks = data.setdefault("hooks", {})
    # pin the workspace: the agent's current directory must not choose the rules
    cmd = f"{command} hook claude-code --dir {shlex.quote(str(root.resolve()))}"
    for ev in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        groups = hooks.setdefault(ev, [])
        for g in groups:  # drop entries from an older setup
            g["hooks"] = [h for h in g.get("hooks", [])
                          if not str(h.get("command", "")).startswith(f"{command} hook claude-code")]
        groups[:] = [g for g in groups if g.get("hooks")]
        hook: dict[str, Any] = {"type": "command", "command": cmd, "timeout": 30}
        if ev == "PreToolUse":
            # a crashed or timed-out check must stop the call, not wave it through
            # (Claude Code >= 2.1.295; older versions ignore the field)
            hook["onFailure"] = "block"
        groups.append({"matcher": "*", "hooks": [hook]})
    settings.write_text(json.dumps(data, indent=2) + "\n")
    skill = root / ".claude" / "skills" / "rule-anything" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(SKILL, encoding="utf-8")
    return settings


SKILL = """---
name: rule-anything
description: Turn this project's policies (AGENTS.md, SOPs, specs) into checked rules that guard tool calls. Use when asked to add, compile, fix or explain an agent rule, or when a call was blocked by rule-anything.
---

# rule-anything

The project's policies are enforced by `rule-anything`. A call it blocks comes back
with the rule id and the policy sentence it enforces. Do not try to get around a
blocked call; tell the user which rule stopped it, or ask them to approve.

Workflow when asked to turn policy text into rules:

1. `rule-anything ingest` lists the clauses (must / never / only ...) found in the sources.
2. `rule-anything compile` writes one task per uncovered clause to `.rule-anything/tasks/`.
   For each task write the rule to `rules/drafts/<id>.yaml` and at least one case that
   must be stopped and one near miss that must pass to `cases/drafts/<id>.yaml`.
   Quote the policy sentence verbatim in `source.quote`.
3. `rule-anything promote` moves drafts in; `rule-anything gate` is the definition of
   done: provenance, cases, coverage and mutation checks must all pass. Fix what it lists.
4. Only the user runs `rule-anything enable`.

Rule language: `rule-anything lang`.
"""

# --------------------------------------------------------------------------- MCP


def _rpc_result(mid: Any, result: dict) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}, ensure_ascii=False)


def _rpc_error(mid: Any, code: int, msg: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}})


def _text(obj: Any, is_error: bool = False) -> dict:
    text = obj if isinstance(obj, str) else json.dumps(obj, indent=1, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


MCP_TOOLS = [
    {"name": "rule_check", "description": "Ask whether a tool call is allowed by the project's rules, before making it.",
     "inputSchema": {"type": "object", "properties": {
         "tool": {"type": "string"}, "args": {"type": "object"}, "session": {"type": "string"}},
         "required": ["tool"]}},
    {"name": "rule_list", "description": "List the rules in force, with the policy sentence each one enforces.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "rule_explain", "description": "Explain one rule: its condition, effect and source.",
     "inputSchema": {"type": "object", "properties": {"rule_id": {"type": "string"}}, "required": ["rule_id"]}},
    {"name": "gate_status", "description": "Whether the rules passed the gate and are enforced.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def _handle_tool(project: Project, name: str, a: dict) -> dict:
    guard = Guard(project)
    if name == "rule_check":
        d = guard.check(str(a.get("tool", "")), a.get("args") or {}, session=a.get("session") or "mcp",
                        record=False, agent="mcp")
        return _text(d.to_dict())
    if name == "rule_list":
        return _text([{"id": r.id, "on": r.on, "effect": r.effect, "source": r.source.to_dict()}
                      for r in guard.rules])
    if name == "rule_explain":
        r = guard.rules.get(str(a.get("rule_id")))
        return _text(r.to_dict() if r else f"no rule {a.get('rule_id')!r}", is_error=r is None)
    if name == "gate_status":
        gate = json.loads(project.gate_path.read_text()) if project.gate_path.exists() else None
        return _text({"enforced": project.is_enabled(), "pending_changes": project.pending_changes(),
                      "gate_passed": bool(gate and gate.get("passed"))})
    return _text(f"unknown tool {name}", is_error=True)


def mcp_server(project: Project, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid, method = msg.get("id"), msg.get("method", "")
        if mid is None:
            continue  # notification
        params = msg.get("params") or {}
        if method == "initialize":
            out = _rpc_result(mid, {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "rule-anything", "version": __version__},
            })
        elif method == "tools/list":
            out = _rpc_result(mid, {"tools": MCP_TOOLS})
        elif method == "tools/call":
            out = _rpc_result(mid, _handle_tool(project, params.get("name", ""), params.get("arguments") or {}))
        elif method == "ping":
            out = _rpc_result(mid, {})
        else:
            out = _rpc_error(mid, -32601, f"method not found: {method}")
        stdout.write(out + "\n")
        stdout.flush()


def mcp_proxy(project: Project, command: list[str], session: str | None = None, server: str = "",
              stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> int:
    """Sit between an MCP client and ``command`` (an MCP server over stdio).

    Every ``tools/call`` is checked first. A call the rules stop never reaches
    the server: the client gets a tool error naming the rule and its source.
    ``ask`` is treated as a stop, because MCP has no one to ask in the middle.
    """
    guard = Guard(project)
    session = session or f"mcp-{os.getpid()}"
    prefix = f"mcp__{server}__" if server else ""  # same names Claude Code gives MCP tools
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    lock = threading.Lock()

    def write(line: str) -> None:
        with lock:
            stdout.write(line if line.endswith("\n") else line + "\n")
            stdout.flush()

    pending: dict[Any, str] = {}  # JSON-RPC id -> reserved call id in the trace

    def pump() -> None:
        assert child.stdout is not None
        for line in child.stdout:
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                msg = None
            if isinstance(msg, dict) and msg.get("id") in pending and ("result" in msg or "error" in msg):
                cid = pending.pop(msg["id"])
                res = msg.get("result") or {}
                if "error" in msg:
                    guard.complete(session, cid, error=msg["error"])
                elif res.get("isError"):
                    guard.complete(session, cid, error=res.get("content"))
                else:
                    guard.complete(session, cid, result=res.get("structuredContent") or res.get("content"))
            write(line)

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    assert child.stdin is not None
    for line in stdin:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            msg = None
        if isinstance(msg, list):  # JSON-RPC batch: never let a tools/call slip through unchecked
            if any(isinstance(m, dict) and m.get("method") == "tools/call" for m in msg):
                write(json.dumps([json.loads(_rpc_error(m.get("id"), -32600,
                                  "rule-anything: batched tools/call is not allowed; send calls one by one"))
                                  for m in msg if isinstance(m, dict) and "id" in m]))
                continue
        if isinstance(msg, dict) and msg.get("method") == "tools/call":
            p = msg.get("params") or {}
            tool = prefix + str(p.get("name", ""))
            targs = p.get("arguments") or {}
            if not isinstance(targs, dict):
                targs = {"input": targs}
            try:
                # reserve the call in the trace in the same step as the decision, so two
                # calls in flight cannot both pass a once-only rule
                d = guard.check(tool, targs, session=session, agent="mcp-proxy", record=True)
            except Exception as e:  # fail closed
                write(_rpc_result(msg.get("id"), _text(f"Blocked by rule-anything: could not evaluate ({e})",
                                                       is_error=True)))
                continue
            if not d.allowed:
                write(_rpc_result(msg.get("id"), _text(
                    f"Blocked by rule-anything ({d.decision}): {d.verdict.reason()}", is_error=True)))
                continue
            if d.call_id:
                pending[msg.get("id")] = d.call_id
        try:
            child.stdin.write(line)
            child.stdin.flush()
        except BrokenPipeError:
            break
    child.stdin.close()
    t.join(timeout=5)
    return child.wait()

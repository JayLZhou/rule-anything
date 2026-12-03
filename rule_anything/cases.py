"""Labelled cases: the behaviour a rule set must reproduce.

Two on-disk forms, both under ``cases/``:

* **cases** (YAML or JSONL): one proposed call, the calls before it, and the
  decision the rules must reach::

      - id: force-push-main
        trace: [{tool: Bash, args: {command: pytest -q}}]
        call: {tool: Bash, args: {command: git push --force origin main}}
        expect: deny
        rules: [no-force-push-main]      # optional: these must be among the rules that fire

* **sessions** (YAML or JSONL with ``steps``): a recorded run. Every step becomes
  a case whose trace is the earlier steps that were allowed. Steps default to
  ``expect: allow`` - a recorded run of a good agent is known-good behaviour that
  the rules must not block. Label the bad steps by hand.

``expect: "?"`` marks a case nobody has labelled yet (``fuzz`` writes those); the
gate skips it and reports how many are waiting.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator

import yaml

from .dsl import Call

EXPECTS = ("allow", "warn", "ask", "deny", "block", "?")


@dataclass
class Case:
    id: str
    call: Call
    expect: str
    trace: list[Call] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    ctx: dict = field(default_factory=dict)
    origin: str = ""
    file: str = ""

    def matches(self, decision: str) -> bool:
        if self.expect == "block":  # ask or deny both stop the call
            return decision in ("ask", "deny")
        return decision == self.expect

    def to_dict(self) -> dict:
        d: dict = {"id": self.id}
        if self.trace:
            d["trace"] = [{"tool": c.tool, "args": c.args, **({"result": c.result} if c.result is not None else {})}
                          for c in self.trace]
        d["call"] = {"tool": self.call.tool, "args": self.call.args}
        d["expect"] = self.expect
        if self.rules:
            d["rules"] = self.rules
        if self.ctx:
            d["ctx"] = self.ctx
        if self.origin:
            d["origin"] = self.origin
        return d


def _call(d: dict) -> Call:
    if "tool" not in d:
        raise ValueError(f"call without 'tool': {d}")
    args = d.get("args", d.get("input", {}))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {"input": args}
    return Call(str(d["tool"]), dict(args or {}), d.get("result"))


def _records(f: Path) -> list[dict]:
    text = f.read_text(encoding="utf-8")
    if f.suffix == ".jsonl":
        return [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"{f.name}: not valid YAML: {str(e).splitlines()[0]} ({getattr(e, 'problem_mark', '')})") from e
    if data is None:
        return []
    if isinstance(data, dict):
        data = data.get("cases") or data.get("sessions") or [data]
    return list(data)


def expand_session(rec: dict, file: str = "") -> Iterator[Case]:
    sid = str(rec.get("session") or rec.get("id") or Path(file).stem)
    trace: list[Call] = []
    ctx = dict(rec.get("ctx") or {})
    for i, step in enumerate(rec.get("steps") or [], 1):
        call = _call(step)
        expect = str(step.get("expect", "allow"))
        yield Case(
            id=f"{sid}#{i}", call=call, expect=expect, trace=list(trace),
            rules=list(step.get("rules") or []), ctx=ctx, origin=rec.get("origin", "recorded"), file=file,
        )
        if expect in ("allow", "warn"):
            trace.append(call)


def load_file(f: Path, base: Path | None = None) -> list[Case]:
    name = str(f.relative_to(base)) if base else f.name
    out: list[Case] = []
    for n, rec in enumerate(_records(f), 1):
        if not isinstance(rec, dict) or ("call" not in rec and "steps" not in rec):
            raise ValueError(f"{name}: case {n}: needs a 'call' (or 'steps' for a session)")
        if "steps" in rec:
            out.extend(expand_session(rec, name))
            continue
        expect = str(rec.get("expect", "?"))
        if expect not in EXPECTS:
            raise ValueError(f"{name}: case {rec.get('id', n)}: expect must be one of {EXPECTS}")
        out.append(Case(
            id=str(rec.get("id") or f"{Path(name).stem}-{n}"),
            call=_call(rec["call"]),
            expect=expect,
            trace=[_call(t) for t in rec.get("trace") or []],
            rules=list(rec.get("rules") or []),
            ctx=dict(rec.get("ctx") or {}),
            origin=str(rec.get("origin", "written")),
            file=name,
        ))
    return out


def load(path: Path) -> list[Case]:
    if not path.exists():
        return []
    files = [path] if path.is_file() else sorted(
        f for f in path.rglob("*")
        if f.suffix in (".yaml", ".yml", ".jsonl", ".json") and "drafts" not in f.relative_to(path).parts
    )
    out: list[Case] = []
    for f in files:
        out.extend(load_file(f, path if path.is_dir() else f.parent))
    return out


def dump(cases: Iterable[Case]) -> str:
    return yaml.safe_dump([c.to_dict() for c in cases], sort_keys=False, allow_unicode=True, width=100)


# --------------------------------------------------------------------------- importers


def read_trace(path: Path) -> list[Call]:
    """Read tool calls from any trace format we know.

    * Claude Code transcripts (``~/.claude/projects/*/*.jsonl``): ``tool_use`` blocks
    * OpenAI / chat-completions message lists: ``tool_calls[].function``
    * rule-anything sessions and audit logs: ``{"tool", "args"}`` lines
    * Anthropic Messages API message lists: ``tool_use`` content blocks
    """
    text = path.read_text(encoding="utf-8")
    try:
        records = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    except json.JSONDecodeError:
        data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
        if isinstance(data, dict):
            data = data.get("messages") or data.get("steps") or data.get("trace") or [data]
        records = list(data)
    if len(records) == 1 and isinstance(records[0], list):
        records = records[0]
    calls: list[Call] = []
    by_id: dict[str, Call] = {}
    for r in records:
        for cid, call in _calls_in(r):
            calls.append(call)
            if cid:
                by_id[cid] = call
        for cid, result in _results_in(r):
            if cid in by_id:
                by_id[cid].result = result
    return calls


def _maybe_json(x):
    if isinstance(x, list) and all(isinstance(b, dict) and b.get("type") == "text" for b in x):
        x = "\n".join(b.get("text", "") for b in x)
    if isinstance(x, str):
        try:
            return json.loads(x)
        except json.JSONDecodeError:
            return x
    return x


def _calls_in(r) -> list[tuple[str | None, Call]]:
    if not isinstance(r, dict):
        return []
    if "steps" in r:
        return [(None, _call(s)) for s in r["steps"]]
    if "tool" in r and ("args" in r or "input" in r):
        if r.get("event") in (None, "pre", "call") and r.get("decision", "allow") in ("allow", "warn", None):
            return [(None, _call(r))]
        return []
    msg = r.get("message", r)
    out: list[tuple[str | None, Call]] = []
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                out.append((b.get("id"), Call(str(b.get("name")), dict(b.get("input") or {}))))
    for tc in (msg.get("tool_calls") or []) if isinstance(msg, dict) else []:
        fn = tc.get("function", tc)
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                args = {"raw": args}
        out.append((tc.get("id"), Call(str(fn.get("name")), dict(args))))
    return out


def _results_in(r) -> list[tuple[str, object]]:
    """Tool results: Anthropic ``tool_result`` blocks and OpenAI ``role: tool`` messages."""
    if not isinstance(r, dict):
        return []
    msg = r.get("message", r)
    if not isinstance(msg, dict):
        return []
    out = []
    if msg.get("role") == "tool" and msg.get("tool_call_id"):
        out.append((msg["tool_call_id"], _maybe_json(msg.get("content"))))
    content = msg.get("content")
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id"):
                out.append((b["tool_use_id"], _maybe_json(b.get("content"))))
    return out


def session_from_trace(calls: list[Call], session: str, expect: str = "allow") -> dict:
    return {
        "session": session,
        "origin": "recorded",
        "steps": [{"tool": c.tool, "args": c.args, **({"result": c.result} if c.result is not None else {}),
                   "expect": expect} for c in calls],
    }

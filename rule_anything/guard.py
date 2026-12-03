"""Runtime enforcement: check each tool call before it runs, and keep an audit log.

Until a rule set has passed the gate and been enabled, the guard runs in
**shadow** mode: it evaluates and logs every call but lets everything through,
so you can watch what the rules would do on real traffic first. ``enable``
freezes the gated rules; edits to ``rules/`` reach the runtime only after the
next gate and enable.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .dsl import Call
from .project import Project
from .rules import RuleSet, Verdict


class RuleViolation(PermissionError):
    def __init__(self, decision: "Decision"):
        super().__init__(f"{decision.decision}: {decision.verdict.reason()}")
        self.decision = decision


@dataclass
class Decision:
    decision: str          # what the caller should do: allow | warn | ask | deny
    verdict: Verdict       # what the rules said (also in shadow mode)
    enforced: bool
    seq: int = 0

    @property
    def allowed(self) -> bool:
        return self.decision in ("allow", "warn")

    def to_dict(self) -> dict:
        return {"decision": self.decision, "would": self.verdict.decision, "enforced": self.enforced,
                "rules": self.verdict.rule_ids, "reason": self.verdict.reason(), "seq": self.seq}


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:120] or "default"


def _jsonable(x: Any) -> Any:
    try:
        json.dumps(x)
        return x
    except (TypeError, ValueError):
        return repr(x)[:2000]


class AuditLog:
    """Append-only JSONL where each entry carries the hash of the one before."""

    def __init__(self, path: Path):
        self.path = path

    def _tail(self) -> tuple[int, str]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, "0" * 16
        with self.path.open("rb") as f:
            f.seek(max(0, self.path.stat().st_size - 65536))
            last = f.read().splitlines()[-1]
        e = json.loads(last)
        return int(e["seq"]), e["hash"]

    def append(self, entry: dict) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        seq, prev = self._tail()
        entry = {"seq": seq + 1, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry, "prev": prev}
        body = json.dumps(entry, sort_keys=True, ensure_ascii=False, default=str)
        entry["hash"] = hashlib.sha256(body.encode()).hexdigest()[:16]
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        return entry

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(ln) for ln in self.path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def verify(self) -> tuple[bool, str]:
        prev = "0" * 16
        for e in self.entries():
            h = e.pop("hash")
            if e["prev"] != prev:
                return False, f"entry {e['seq']}: chain broken (prev does not match)"
            body = json.dumps(e, sort_keys=True, ensure_ascii=False, default=str)
            if hashlib.sha256(body.encode()).hexdigest()[:16] != h:
                return False, f"entry {e['seq']}: content was edited"
            prev = h
        return True, f"{len(self.entries())} entries, head {prev}"


class Guard:
    def __init__(self, project: Project, shadow: bool | None = None):
        self.project = project
        enabled = project.is_enabled()
        self.enforce = enabled if shadow is None else (not shadow and enabled)
        self.rules: RuleSet = project.enabled_rules() if enabled else project.rules()
        self.audit = AuditLog(project.audit_path)

    @classmethod
    def load(cls, path: str | Path = ".", **kw) -> "Guard":
        return cls(Project.find(path), **kw)

    # ---------------------------------------------------------------- sessions
    def _session_path(self, session: str) -> Path:
        return self.project.state / "sessions" / f"{_safe(session)}.jsonl"

    def trace(self, session: str) -> list[Call]:
        p = self._session_path(session)
        if not p.exists():
            return []
        out = []
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                d = json.loads(ln)
                out.append(Call(d["tool"], d.get("args") or {}, d.get("result")))
        return out

    def record(self, tool: str, args: dict, session: str = "default", result: Any = None) -> None:
        """Add a call that actually ran (and what it returned, if known) to the session's trace."""
        p = self._session_path(session)
        p.parent.mkdir(parents=True, exist_ok=True)
        entry = {"tool": tool, "args": args}
        if result is not None:
            entry["result"] = result
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    # ---------------------------------------------------------------- checking
    def check(self, tool: str, args: dict | None = None, session: str = "default",
              ctx: dict | None = None, record: bool = True, agent: str = "") -> Decision:
        args = dict(args or {})
        verdict = self.rules.evaluate(Call(tool, args), self.trace(session), ctx)
        decision = verdict.decision if self.enforce else "allow"
        entry = self.audit.append({
            "session": session, "agent": agent, "tool": tool, "args": args,
            "decision": decision, "would": verdict.decision, "enforced": self.enforce,
            "rules": verdict.rule_ids, "reason": verdict.reason() if verdict.violated else "",
        })
        if record and decision in ("allow", "warn"):
            self.record(tool, args, session)
        return Decision(decision, verdict, self.enforce, entry["seq"])

    def wrap(self, fn: Callable | None = None, *, tool: str | None = None, session: str = "default",
             on_ask: Callable[[Decision], bool] | None = None):
        """Decorate a tool function so every call is checked first.

        ``deny`` raises :class:`RuleViolation`; ``ask`` calls ``on_ask`` (a human
        or a supervisor) and raises unless it returns True.
        """
        def deco(f: Callable) -> Callable:
            name = tool or f.__name__

            @functools.wraps(f)
            def inner(*a: Any, **kw: Any) -> Any:
                args = dict(kw)
                if a:
                    args["_args"] = list(a)
                d = self.check(name, args, session=session, record=False)
                if d.decision == "deny" or (d.decision == "ask" and not (on_ask and on_ask(d))):
                    raise RuleViolation(d)
                out = f(*a, **kw)
                self.record(name, args, session, result=_jsonable(out))
                return out

            return inner

        return deco(fn) if fn is not None else deco

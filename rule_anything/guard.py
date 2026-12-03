"""Runtime enforcement: check each tool call before it runs, and keep an audit log.

Until a rule set has passed the gate and been enabled, the guard runs in
**shadow** mode: it evaluates and logs every call but lets everything through,
so you can watch what the rules would do on real traffic first. ``enable``
freezes the gated rules; edits to ``rules/`` reach the runtime only after the
next gate and enable.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import inspect
import json
import os
import re
import threading
import time
import uuid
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
    call_id: str = ""  # set when check(record=True) reserved the call in the trace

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


def _clip(x: Any, limit: int) -> Any:
    """Shorten long strings (keeping a hash) so one huge argument cannot bloat logs."""
    if isinstance(x, str) and len(x) > limit:
        h = hashlib.sha256(x.encode("utf-8", "replace")).hexdigest()[:12]
        return x[: limit // 2] + f"...[{len(x)} chars, sha256:{h}]"
    if isinstance(x, dict):
        return {k: _clip(v, limit) for k, v in x.items()}
    if isinstance(x, list):
        return [_clip(v, limit) for v in x]
    return x


@contextlib.contextmanager
def _locked(path: Path):
    """An exclusive lock on ``path`` + '.lock' (no-op where fcntl is missing)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows
        yield
        return
    with open(str(path) + ".lock", "a") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _last_line(path: Path) -> bytes:
    """The last non-empty line of a file, however long it is."""
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        end = f.tell()
        buf = b""
        pos = end
        while pos > 0:
            step = min(65536, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + buf
            stripped = buf.rstrip(b"\n")
            if b"\n" in stripped:
                return stripped.rsplit(b"\n", 1)[1]
        return buf.rstrip(b"\n")


class AuditLog:
    """Append-only JSONL where each entry carries the hash of the one before."""

    ARG_LIMIT = 4000

    def __init__(self, path: Path):
        self.path = path

    def _tail(self) -> tuple[int, str]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, "0" * 16
        e = json.loads(_last_line(self.path))
        return int(e["seq"]), e["hash"]

    def append(self, entry: dict) -> dict:
        with _locked(self.path):
            seq, prev = self._tail()
            entry = {"seq": seq + 1, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                     **_clip(entry, self.ARG_LIMIT), "prev": prev}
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
        entries = self.entries()
        for e in entries:
            h = e.pop("hash")
            if e["prev"] != prev:
                return False, f"entry {e['seq']}: chain broken (prev does not match)"
            body = json.dumps(e, sort_keys=True, ensure_ascii=False, default=str)
            if hashlib.sha256(body.encode()).hexdigest()[:16] != h:
                return False, f"entry {e['seq']}: content was edited"
            prev = h
        return True, f"{len(entries)} entries, head {prev}"


class Guard:
    TRACE_ARG_LIMIT = 20000

    def __init__(self, project: Project, shadow: bool | None = None):
        self.project = project
        enabled = project.is_enabled()
        self.enforce = enabled if shadow is None else (not shadow and enabled)
        self.rules: RuleSet = project.enabled_rules() if enabled else project.rules()
        self.audit = AuditLog(project.audit_path)
        self._lock = threading.Lock()

    @classmethod
    def load(cls, path: str | Path = ".", **kw) -> "Guard":
        return cls(Project.find(path), **kw)

    # ---------------------------------------------------------------- sessions
    # A session file holds call lines {"id", "tool", "args"[, "result"]} and, for calls
    # reserved before they ran, later {"result_for": id, "result": ...} lines.

    def _session_path(self, session: str) -> Path:
        return self.project.state / "sessions" / f"{_safe(session)}.jsonl"

    def trace(self, session: str) -> list[Call]:
        p = self._session_path(session)
        if not p.exists():
            return []
        out: list[Call] = []
        by_id: dict[str, Call] = {}
        for ln in p.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            d = json.loads(ln)
            if "result_for" in d:
                if d["result_for"] in by_id:
                    by_id[d["result_for"]].result = d.get("result")
                continue
            c = Call(d["tool"], d.get("args") or {}, d.get("result"))
            out.append(c)
            if d.get("id"):
                by_id[d["id"]] = c
        return out

    def _append(self, session: str, entry: dict) -> None:
        p = self._session_path(session)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(_clip(entry, self.TRACE_ARG_LIMIT), ensure_ascii=False, default=str) + "\n")

    def record(self, tool: str, args: dict, session: str = "default", result: Any = None) -> str:
        """Add a call that ran (and what it returned, if known) to the session's trace."""
        cid = uuid.uuid4().hex[:12]
        entry: dict = {"id": cid, "tool": tool, "args": args}
        if result is not None:
            entry["result"] = result
        with _locked(self._session_path(session)):
            self._append(session, entry)
        return cid

    def complete(self, session: str, call_id: str, result: Any = None, error: Any = None) -> None:
        """Attach the result (or the error) of a call reserved by ``check(record=True)``."""
        if error is not None:
            result = {"failed": True, "error": _jsonable(error)}
        if result is None:
            return
        with _locked(self._session_path(session)):
            self._append(session, {"result_for": call_id, "result": _jsonable(result)})

    # ---------------------------------------------------------------- checking
    def check(self, tool: str, args: dict | None = None, session: str = "default",
              ctx: dict | None = None, record: bool = True, agent: str = "") -> Decision:
        """Decide on one call. With ``record=True`` an allowed call is reserved in the
        session trace in the same step, so two calls in flight cannot both pass a
        once-only rule; attach its result later with :meth:`complete`."""
        args = dict(args or {})
        with self._lock, _locked(self._session_path(session)):
            verdict = self.rules.evaluate(Call(tool, args), self.trace(session), ctx)
            decision = verdict.decision if self.enforce else "allow"
            entry = self.audit.append({
                "session": session, "agent": agent, "tool": tool, "args": args,
                "decision": decision, "would": verdict.decision, "enforced": self.enforce,
                "rules": verdict.rule_ids, "reason": verdict.reason() if verdict.violated else "",
            })
            call_id = ""
            if record and decision in ("allow", "warn"):
                call_id = uuid.uuid4().hex[:12]
                self._append(session, {"id": call_id, "tool": tool, "args": args})
        return Decision(decision, verdict, self.enforce, entry["seq"], call_id)

    def wrap(self, fn: Callable | None = None, *, tool: str | None = None, session: str = "default",
             on_ask: Callable[[Decision], bool] | None = None):
        """Decorate a tool function so every call is checked first.

        Arguments are bound to the function's signature, so ``issue_refund("W-1", 5000)``
        and ``issue_refund(order_id="W-1", amount=5000)`` look the same to the rules.
        ``deny`` raises :class:`RuleViolation`; ``ask`` calls ``on_ask`` (a human or a
        supervisor) and raises unless it returns True.
        """
        def deco(f: Callable) -> Callable:
            name = tool or f.__name__
            try:
                sig: inspect.Signature | None = inspect.signature(f)
            except (TypeError, ValueError):
                sig = None

            def bind(a: tuple, kw: dict) -> dict:
                if sig is not None:
                    try:
                        b = sig.bind(*a, **kw)
                        b.apply_defaults()
                        out: dict = {}
                        for k, v in b.arguments.items():
                            p = sig.parameters[k]
                            if p.kind is inspect.Parameter.VAR_KEYWORD:
                                out.update(v)
                            elif k not in ("self", "cls"):
                                out[k] = v
                        return {k: _jsonable(v) for k, v in out.items()}
                    except TypeError:
                        pass
                args = {k: _jsonable(v) for k, v in kw.items()}
                if a:
                    args["args"] = [_jsonable(x) for x in a]
                return args

            @functools.wraps(f)
            def inner(*a: Any, **kw: Any) -> Any:
                args = bind(a, kw)
                d = self.check(name, args, session=session, record=True)
                if d.decision == "deny" or (d.decision == "ask" and not (on_ask and on_ask(d))):
                    raise RuleViolation(d)
                if not d.call_id:  # approved `ask`: it runs, so it joins the trace
                    d.call_id = self.record(name, args, session)
                try:
                    out = f(*a, **kw)
                except Exception as e:
                    self.complete(session, d.call_id, error=f"{type(e).__name__}: {e}")
                    raise
                self.complete(session, d.call_id, result=_jsonable(out))
                return out

            return inner

        return deco(fn) if fn is not None else deco

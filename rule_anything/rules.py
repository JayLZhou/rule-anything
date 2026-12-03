"""Rules, rule sets and the decision engine."""

from __future__ import annotations

import contextlib
import hashlib
import signal
import threading
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from .dsl import Call, Env, Expr, RuleExpressionError, compile_expr, tool_matches

RULE_TIME_LIMIT = 1.0  # seconds one rule may take on one call (main thread only)


class RuleTimeout(Exception):
    pass


@contextlib.contextmanager
def alarm():
    """Yield ``arm(seconds)``: interrupt a runaway rule (catastrophic regex, huge loop)
    after ``seconds``. Uses SIGALRM, so it only works in the main thread of a POSIX
    process; elsewhere ``arm`` does nothing."""
    usable = hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()
    if not usable:
        yield lambda seconds: None
        return

    def handler(signum, frame):
        raise RuleTimeout(f"rule took longer than {RULE_TIME_LIMIT}s")

    old = signal.signal(signal.SIGALRM, handler)
    try:
        yield lambda seconds: signal.setitimer(signal.ITIMER_REAL, seconds)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


EFFECTS = ("allow", "warn", "ask", "deny")
RANK = {e: i for i, e in enumerate(EFFECTS)}


class RuleError(ValueError):
    pass


@dataclass
class Source:
    doc: str = ""
    quote: str = ""
    line: int | None = None
    clause: str | None = None  # clause id from `ingest`

    def to_dict(self) -> dict:
        d = {"doc": self.doc, "quote": self.quote}
        if self.line:
            d["line"] = self.line
        if self.clause:
            d["clause"] = self.clause
        return d


@dataclass
class Rule:
    id: str
    on: list[str]
    effect: str = "deny"
    when: Expr | None = None
    require: Expr | None = None
    message: str = ""
    source: Source = field(default_factory=Source)
    tags: list[str] = field(default_factory=list)
    file: str = ""
    raw: dict = field(default_factory=dict)

    # ---------------------------------------------------------------- evaluation
    def applies_to(self, tool: str) -> bool:
        return any(tool_matches(tool, p) for p in self.on)

    def violated(self, env: Env) -> bool:
        """True when this rule objects to ``env.call``."""
        if not self.applies_to(env.call.tool):
            return False
        if self.when is not None and not bool(self.when(env)):
            return False
        if self.require is not None:
            return not bool(self.require(env))
        return True

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"id": self.id, "on": self.on if len(self.on) > 1 else self.on[0]}
        if self.when is not None:
            d["when"] = self.when.source
        if self.require is not None:
            d["require"] = self.require.source
        d["effect"] = self.effect
        if self.message:
            d["message"] = self.message
        d["source"] = self.source.to_dict()
        if self.tags:
            d["tags"] = self.tags
        return d

    @classmethod
    def from_dict(cls, d: dict, file: str = "") -> "Rule":
        if not isinstance(d, dict):
            raise RuleError(f"{file}: a rule must be a mapping, got {type(d).__name__}")
        # YAML 1.1 reads a bare `on:` key as the boolean True
        d = {("on" if k is True else k): v for k, v in d.items()}
        rid = d.get("id")
        if not rid or not isinstance(rid, str):
            raise RuleError(f"{file}: rule without an 'id'")
        unknown = set(d) - {"id", "on", "when", "require", "effect", "message", "source", "tags"}
        if unknown:
            raise RuleError(f"{file}:{rid}: unknown keys {sorted(unknown)}")
        on = d.get("on", "*")
        on = [on] if isinstance(on, str) else list(on)
        effect = d.get("effect", "deny")
        if effect not in EFFECTS[1:]:
            raise RuleError(f"{file}:{rid}: effect must be one of warn/ask/deny, got {effect!r}")
        try:
            when = compile_expr(d["when"]) if d.get("when") else None
            require = compile_expr(d["require"]) if d.get("require") else None
        except RuleExpressionError as e:
            raise RuleError(f"{file}:{rid}: {e}") from None
        src = d.get("source") or {}
        if isinstance(src, str):
            src = {"quote": src}
        source = Source(
            doc=str(src.get("doc", "")),
            quote=str(src.get("quote", "")),
            line=src.get("line"),
            clause=src.get("clause"),
        )
        return cls(
            id=rid, on=on, effect=effect, when=when, require=require,
            message=str(d.get("message", "")), source=source,
            tags=list(d.get("tags") or []), file=file, raw=dict(d),
        )


@dataclass
class Verdict:
    decision: str
    violated: list[Rule] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # rules that raised (they fail closed)

    @property
    def rule_ids(self) -> list[str]:
        return [r.id for r in self.violated]

    def reason(self) -> str:
        if not self.violated:
            return "no rule objects"
        parts = []
        for r in self.violated:
            msg = r.message or r.id
            where = f" [{r.source.doc}]" if r.source.doc else ""
            parts.append(f"{r.id}: {msg}{where}")
        return "; ".join(parts)

    def to_dict(self) -> dict:
        return {"decision": self.decision, "rules": self.rule_ids, "reason": self.reason()}


class RuleSet:
    def __init__(self, rules: Iterable[Rule]):
        self.rules = list(rules)
        seen: dict[str, str] = {}
        for r in self.rules:
            if r.id in seen:
                raise RuleError(f"duplicate rule id {r.id!r} ({seen[r.id]} and {r.file})")
            seen[r.id] = r.file

    def __len__(self) -> int:
        return len(self.rules)

    def __iter__(self):
        return iter(self.rules)

    def get(self, rid: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rid), None)

    def evaluate(self, call: Call, trace: list[Call] | None = None, ctx: dict | None = None) -> Verdict:
        env = Env(call=call, trace=list(trace or []), ctx=dict(ctx or {}))
        hit: list[Rule] = []
        errors: list[str] = []
        with alarm() as arm:
            for r in self.rules:
                try:
                    arm(RULE_TIME_LIMIT)
                    try:
                        v = r.violated(env)
                    finally:
                        arm(0)
                    if v:
                        hit.append(r)
                except Exception as e:  # a broken rule fails closed at runtime; the gate refuses it
                    errors.append(f"{r.id}: {type(e).__name__}: {e}")
                    hit.append(Rule(id=r.id, on=r.on, effect="deny",
                                    message=f"rule raised {type(e).__name__}: {e}", source=r.source, file=r.file))
        decision = "allow"
        for r in hit:
            if RANK[r.effect] > RANK[decision]:
                decision = r.effect
        return Verdict(decision, hit, errors)

    def digest(self) -> str:
        blob = json.dumps([r.to_dict() for r in self.rules], sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]

    # ---------------------------------------------------------------- loading
    @classmethod
    def load(cls, path: str | Path) -> "RuleSet":
        path = Path(path)
        files = sorted(path.rglob("*.y*ml")) if path.is_dir() else [path]
        rules: list[Rule] = []
        for f in files:
            if path.is_dir() and "drafts" in f.relative_to(path).parts:
                continue  # drafts are proposals; they join only after `promote`
            rules.extend(load_rule_file(f, base=path if path.is_dir() else f.parent))
        return cls(rules)


def load_rule_file(f: Path, base: Path | None = None) -> list[Rule]:
    try:
        data = yaml.safe_load(f.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise RuleError(f"{f}: invalid YAML: {e}") from None
    if data is None:
        return []
    if isinstance(data, dict) and "rules" in data:
        data = data["rules"]
    if isinstance(data, dict):
        data = [data]
    name = str(f.relative_to(base)) if base else f.name
    return [Rule.from_dict(d, file=name) for d in data]


def dump_rules(rules: Iterable[Rule]) -> str:
    return yaml.safe_dump([r.to_dict() for r in rules], sort_keys=False, allow_unicode=True, width=100)

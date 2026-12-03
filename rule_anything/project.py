"""A rule-anything workspace: config, sources, rules, cases, waivers and state."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import ingest
from .rules import RuleSet, dump_rules

CONFIG = "rule-anything.yaml"
STATE = ".rule-anything"

DEFAULT_CONFIG = """\
# rule-anything workspace. Paths are relative to this file.
sources:            # anything that states rules: AGENTS.md, SOPs, HTML/PDF policies, OpenAPI specs
  - AGENTS.md
rules: rules        # enforced rules (*.yaml); proposals wait in rules/drafts/
cases: cases        # labelled cases and recorded sessions
waivers: waivers.yaml
# compile backends, used by `rule-anything compile`:
# agent: "claude -p"                 # your coding agent drafts rules from tasks
# llm: {base_url: http://localhost:8000/v1, model: Qwen/Qwen3-8B}
"""


class ProjectError(RuntimeError):
    pass


@dataclass
class Waiver:
    clause: str
    reason: str
    by: str = ""


@dataclass
class Project:
    root: Path
    config: dict = field(default_factory=dict)

    # ---------------------------------------------------------------- discovery
    @classmethod
    def find(cls, start: str | Path = ".") -> "Project":
        p = Path(start).resolve()
        for d in [p, *p.parents]:
            if (d / CONFIG).exists():
                return cls.open(d)
        raise ProjectError(f"no {CONFIG} found from {p} upwards; run `rule-anything init` first")

    @classmethod
    def open(cls, root: str | Path) -> "Project":
        root = Path(root).resolve()
        cfg = yaml.safe_load((root / CONFIG).read_text(encoding="utf-8")) or {}
        return cls(root, cfg)

    @classmethod
    def init(cls, root: str | Path, sources: list[str] | None = None) -> "Project":
        root = Path(root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        cfg_path = root / CONFIG
        if not cfg_path.exists():
            text = DEFAULT_CONFIG
            if sources:
                text = text.replace("  - AGENTS.md\n", "".join(f"  - {s}\n" for s in sources))
            cfg_path.write_text(text, encoding="utf-8")
        p = cls.open(root)
        p.rules_dir.mkdir(exist_ok=True)
        (p.rules_dir / "drafts").mkdir(exist_ok=True)
        p.cases_dir.mkdir(exist_ok=True)
        p.state.mkdir(exist_ok=True)
        gi = p.state / ".gitignore"
        if not gi.exists():
            gi.write_text("sessions/\ntasks/\n", encoding="utf-8")
        if not p.waivers_path.exists():
            p.waivers_path.write_text("# clause id -> reason it is not enforced as a rule\n[]\n", encoding="utf-8")
        return p

    # ---------------------------------------------------------------- paths
    @property
    def rules_dir(self) -> Path:
        return self.root / self.config.get("rules", "rules")

    @property
    def cases_dir(self) -> Path:
        return self.root / self.config.get("cases", "cases")

    @property
    def waivers_path(self) -> Path:
        return self.root / self.config.get("waivers", "waivers.yaml")

    @property
    def state(self) -> Path:
        return self.root / STATE

    @property
    def audit_path(self) -> Path:
        return self.state / "audit.jsonl"

    @property
    def gate_path(self) -> Path:
        return self.state / "gate.json"

    @property
    def enabled_path(self) -> Path:
        return self.state / "enabled.json"

    def source_paths(self) -> list[Path]:
        srcs = self.config.get("sources") or []
        out: list[Path] = []
        for s in srcs:
            p = self.root / s
            if p.exists():
                out.extend(ingest.discover([p]))
        return out

    # ---------------------------------------------------------------- content
    def rules(self) -> RuleSet:
        if not self.rules_dir.exists():
            return RuleSet([])
        return RuleSet.load(self.rules_dir)

    def clauses(self) -> list[ingest.Clause]:
        out: list[ingest.Clause] = []
        for f in self.source_paths():
            out.extend(ingest.extract(f, self.root))
        return out

    def save_clauses(self) -> list[ingest.Clause]:
        cl = self.clauses()
        self.state.mkdir(exist_ok=True)
        (self.state / "clauses.json").write_text(
            json.dumps([c.to_dict() for c in cl], indent=1, ensure_ascii=False), encoding="utf-8"
        )
        return cl

    def source_texts(self) -> dict[str, str]:
        return {str(f.relative_to(self.root)): ingest.doc_text(f) for f in self.source_paths()}

    def waivers(self) -> list[Waiver]:
        if not self.waivers_path.exists():
            return []
        data = yaml.safe_load(self.waivers_path.read_text(encoding="utf-8")) or []
        return [Waiver(str(w["clause"]), str(w.get("reason", "")), str(w.get("by", ""))) for w in data]

    def add_waiver(self, clause: str, reason: str, by: str = "") -> None:
        if not reason.strip():
            raise ProjectError("a waiver needs a reason")
        ws = [w for w in self.waivers() if w.clause != clause] + [Waiver(clause, reason, by)]
        data = [{"clause": w.clause, "reason": w.reason, **({"by": w.by} if w.by else {})} for w in ws]
        self.waivers_path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")

    def digest(self) -> str:
        """Hash of everything the gate looked at: rules, cases, waivers and sources."""
        h = hashlib.sha256()
        files: list[Path] = []
        if self.rules_dir.exists():
            files += [f for f in sorted(self.rules_dir.rglob("*.y*ml"))
                      if "drafts" not in f.relative_to(self.rules_dir).parts]
        if self.cases_dir.exists():
            files += [f for f in sorted(self.cases_dir.rglob("*"))
                      if f.is_file() and "drafts" not in f.relative_to(self.cases_dir).parts]
        if self.waivers_path.exists():
            files.append(self.waivers_path)
        files += self.source_paths()
        for f in files:
            h.update(str(f.relative_to(self.root)).encode())
            h.update(f.read_bytes())
        return h.hexdigest()[:16]

    # ---------------------------------------------------------------- enable state
    @property
    def snapshot_path(self) -> Path:
        return self.state / "enabled-rules.yaml"

    def is_enabled(self) -> bool:
        return self.enabled_path.exists() and self.snapshot_path.exists()

    def enabled_rules(self) -> RuleSet:
        """The rules frozen by the last `enable`. Edits to rules/ do not reach the
        runtime until they pass the gate and are enabled again."""
        if not self.is_enabled():
            return RuleSet([])
        return RuleSet.load(self.snapshot_path)

    def pending_changes(self) -> bool:
        return self.is_enabled() and self.enabled_rules().digest() != self.rules().digest()

    def enabled_info(self) -> dict | None:
        if not self.enabled_path.exists():
            return None
        return json.loads(self.enabled_path.read_text())

    def enable(self, force: bool = False) -> dict:
        if not force:
            # Re-run the gate here rather than trusting .rule-anything/gate.json: that
            # file sits in the agent's working tree and anyone can write it.
            from .gate import run_gate
            res = run_gate(self)
            if not res.passed:
                failed = ", ".join(c.name for c in res.checks if not c.ok)
                raise ProjectError(f"the gate does not pass ({failed}); run `rule-anything gate` to see why")
        rules = self.rules()
        info = {
            "digest": rules.digest(),
            "workspace": self.digest(),
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "forced": bool(force),
            "rules": len(rules),
        }
        self.state.mkdir(exist_ok=True)
        self.snapshot_path.write_text(dump_rules(rules), encoding="utf-8")
        self.enabled_path.write_text(json.dumps(info, indent=1))
        return info

    def disable(self) -> None:
        for p in (self.enabled_path, self.snapshot_path):
            if p.exists():
                p.unlink()

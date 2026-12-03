"""Built-in rule packs: a policy, the rules that enforce it and the cases that pin them down.

A pack is a folder under ``rule_anything/packs/`` with ``pack.yaml`` (title,
description), ``POLICY.md``, ``rules.yaml`` and ``cases.yaml``. Every pack passes
the gate on its own with every mutant killed (``tests/test_packs.py``).

``add`` copies a pack into a workspace as ordinary files, so the gate checks it
like anything you wrote:

* ``POLICY.md``  -> ``policies/<name>.md``, added to ``sources``;
* ``rules.yaml`` -> ``rules/pack-<name>.yaml`` (``source.doc`` rewritten to the copy);
* ``cases.yaml`` -> ``cases/pack-<name>.yaml``.

From then on the files are yours: edit the policy and the rules together, and
the gate keeps them honest.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .project import CONFIG, Project, ProjectError

PACKS_DIR = Path(__file__).parent / "packs"


@dataclass
class Pack:
    name: str
    title: str
    description: str
    path: Path

    @property
    def policy(self) -> str:
        return (self.path / "POLICY.md").read_text(encoding="utf-8")

    def rules(self) -> list[dict]:
        return yaml.safe_load((self.path / "rules.yaml").read_text(encoding="utf-8")) or []

    def cases(self) -> list[dict]:
        return yaml.safe_load((self.path / "cases.yaml").read_text(encoding="utf-8")) or []


def available() -> list[Pack]:
    out = []
    for d in sorted(PACKS_DIR.iterdir()):
        meta = d / "pack.yaml"
        if d.is_dir() and meta.exists():
            m = yaml.safe_load(meta.read_text(encoding="utf-8")) or {}
            out.append(Pack(d.name, m.get("title", d.name), m.get("description", ""), d))
    return out


def get(name: str) -> Pack:
    for p in available():
        if p.name == name:
            return p
    raise ProjectError(f"no pack named '{name}'; available: {', '.join(p.name for p in available())}")


def installed(project: Project, name: str) -> bool:
    return (project.rules_dir / f"pack-{name}.yaml").exists()


def _add_source(project: Project, rel: str) -> bool:
    """Append ``rel`` to ``sources`` in rule-anything.yaml, keeping its comments."""
    srcs = [str(s) for s in project.config.get("sources") or []]
    if rel in srcs:
        return False
    cfg = project.root / CONFIG
    text = cfg.read_text(encoding="utf-8")
    m = re.search(r"^sources:[^\n]*\n((?:[ \t]+-[^\n]*\n|[ \t]*#[^\n]*\n)*)", text, flags=re.M)
    if m and not re.match(r"^sources:\s*\[", m.group(0)):
        items = re.findall(r"^([ \t]+)-", m.group(1), flags=re.M)
        indent = items[-1] if items else "  "
        text = text[:m.end()] + f"{indent}- {rel}\n" + text[m.end():]
    else:  # flow style, or no sources key: rewrite the key
        text = re.sub(r"^sources:.*\n?", "", text, flags=re.M)
        text = "sources:\n" + "".join(f"  - {s}\n" for s in srcs + [rel]) + text
    cfg.write_text(text, encoding="utf-8")
    project.config = yaml.safe_load(text) or {}
    return True


def add(project: Project, name: str, force: bool = False) -> list[str]:
    """Install a pack into the workspace; returns the files written."""
    pack = get(name)
    rules, cases = pack.rules(), pack.cases()
    if not force:
        if installed(project, name):
            raise ProjectError(f"pack '{name}' is already installed (rules/pack-{name}.yaml); --force to overwrite")
        have = {r.id for r in project.rules()}
        clash = sorted(have & {str(r["id"]) for r in rules})
        if clash:
            raise ProjectError(f"rule ids already in use: {', '.join(clash)}")
    pol_rel = f"policies/{name}.md"
    (project.root / "policies").mkdir(exist_ok=True)
    (project.root / pol_rel).write_text(pack.policy, encoding="utf-8")
    for r in rules:
        r.setdefault("source", {})["doc"] = pol_rel
    project.rules_dir.mkdir(parents=True, exist_ok=True)
    project.cases_dir.mkdir(parents=True, exist_ok=True)
    header = f"# from the rule-anything pack '{name}' ({pack.title}); yours to edit, the gate re-checks it\n"
    (project.rules_dir / f"pack-{name}.yaml").write_text(
        header + yaml.safe_dump(rules, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    (project.cases_dir / f"pack-{name}.yaml").write_text(
        header + yaml.safe_dump(cases, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    _add_source(project, pol_rel)
    return [pol_rel, f"{project.rules_dir.relative_to(project.root)}/pack-{name}.yaml",
            f"{project.cases_dir.relative_to(project.root)}/pack-{name}.yaml"]

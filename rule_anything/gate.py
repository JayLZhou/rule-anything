"""The definition of done for a rule set.

A rule set may be enabled only when every check below passes:

1. **load**        - every rule parses and uses only the rule language.
2. **provenance**  - every rule quotes its source, and the quote really is in that
                     source. An agent cannot invent a policy and cite nothing.
3. **cases**       - every labelled case gets the expected decision; recorded
                     known-good runs are never blocked.
4. **exercised**   - every rule fires on at least one case that expects a stop or
                     warning, and stays quiet on at least one near miss (same tool).
5. **coverage**    - every hard clause in the sources is covered by a rule or
                     waived with a reason. Nothing in the policy is silently dropped.
6. **mutants**     - each rule is mutated (removed, weakened, condition dropped or
                     negated); some case must notice every mutant. A rule whose
                     mutants survive is not really tested.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import cases as cases_mod
from .cases import Case
from .dsl import compile_expr
from .ingest import normalize
from .project import Project
from .rules import Rule, RuleError, RuleSet


@dataclass
class Check:
    name: str
    ok: bool
    summary: str
    problems: list[str] = field(default_factory=list)
    advisory: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "summary": self.summary, "problems": self.problems,
                "advisory": self.advisory, **self.data}


@dataclass
class GateResult:
    passed: bool
    checks: list[Check]
    digest: str
    rules_digest: str
    unlabeled: int = 0

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "digest": self.digest,
            "rules_digest": self.rules_digest,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "unlabeled": self.unlabeled,
            "checks": {c.name: c.to_dict() for c in self.checks},
        }


# --------------------------------------------------------------------------- helpers


def run_cases(rs: RuleSet, cs: list[Case], errors: list[str] | None = None
              ) -> list[tuple[Case, str, list[str], bool]]:
    out = []
    for c in cs:
        v = rs.evaluate(c.call, c.trace, c.ctx)
        if errors is not None:
            errors.extend(f"{c.id}: rule {e}" for e in v.errors)
        ok = c.matches(v.decision) and all(r in v.rule_ids for r in c.rules) and not v.errors
        out.append((c, v.decision, v.rule_ids, ok))
    return out


def covers(rule: Rule, clause) -> bool:
    """A rule covers a clause when it quotes (most of) that clause.

    The quote must lie inside the clause and span at least 60% of it, so one rule
    quoting a long passage cannot cover every clause in it, and a rule quoting
    "never" covers nothing. ``source.clause`` must agree with the quote."""
    q = normalize(rule.source.quote)
    t = normalize(clause.text)
    if rule.source.doc and rule.source.doc != clause.doc:
        return False
    if rule.source.clause and rule.source.clause != clause.id:
        return False
    return len(q) >= min(12, len(t)) and q in t and len(q) >= 0.6 * len(t)


def _drop_terms(source: str) -> list[tuple[str, str]]:
    """Every expression obtained by removing one term of one and/or, at any depth."""
    tree = ast.parse(source, mode="eval")
    n_ops = [len(n.values) for n in ast.walk(tree) if isinstance(n, ast.BoolOp)]
    out = []
    for i, n_vals in enumerate(n_ops):
        for k in range(n_vals):
            t = ast.parse(source, mode="eval")
            target = [n for n in ast.walk(t) if isinstance(n, ast.BoolOp)][i]
            dropped = ast.unparse(target.values[k])

            class Drop(ast.NodeTransformer):
                def visit_BoolOp(self, node):
                    if node is target:
                        rest = node.values[:k] + node.values[k + 1:]
                        node = rest[0] if len(rest) == 1 else ast.BoolOp(op=node.op, values=rest)
                    return self.generic_visit(node)

            new = ast.fix_missing_locations(Drop().visit(t))
            out.append((dropped[:40], ast.unparse(new)))
    return out


def mutants(rule: Rule) -> list[tuple[str, Rule | None, bool]]:
    """(name, mutant or None for removal, required)."""
    out: list[tuple[str, Rule | None, bool]] = [("remove", None, True)]
    if rule.effect in ("deny", "ask"):
        m = copy.copy(rule)
        m.effect = "warn"
        out.append(("weaken", m, True))
    for attr in ("when", "require"):
        expr = getattr(rule, attr)
        if expr is None:
            continue
        m = copy.copy(rule)
        setattr(m, attr, None)
        out.append((f"drop-{attr}", m, True))
        m = copy.copy(rule)
        setattr(m, attr, compile_expr(f"not ({expr.source})"))
        out.append((f"negate-{attr}", m, True))
        for label, src in _drop_terms(expr.source):
            m = copy.copy(rule)
            setattr(m, attr, compile_expr(src))
            out.append((f"drop-{attr}-term:{label}", m, True))
    if rule.on != ["*"]:
        m = copy.copy(rule)
        m.on = ["*"]
        out.append(("widen-on", m, False))
    return out


# --------------------------------------------------------------------------- gate


def run_gate(project: Project, write: bool = True) -> GateResult:
    checks: list[Check] = []

    # 1. load ---------------------------------------------------------------
    try:
        rs = project.rules()
        cs_all = cases_mod.load(project.cases_dir)
        checks.append(Check("load", True, f"{len(rs)} rules, {len(cs_all)} cases"))
    except (RuleError, ValueError) as e:
        checks.append(Check("load", False, "rules or cases do not load", [str(e)]))
        res = GateResult(False, checks, project.digest(), "")
        if write:
            _write(project, res)
        return res
    labelled = [c for c in cs_all if c.expect != "?"]
    unlabeled = len(cs_all) - len(labelled)
    texts = project.source_texts()
    norm_texts = {k: normalize(v) for k, v in texts.items()}

    # 2. provenance ----------------------------------------------------------
    probs = []
    for r in rs:
        q = normalize(r.source.quote)
        if not q:
            probs.append(f"{r.id}: no source quote")
            continue
        cjk = re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", q)
        if len(q) < (4 if cjk else 12) or (not cjk and len(q.split()) < 3):
            probs.append(f"{r.id}: quote too short to identify a policy sentence: \"{r.source.quote}\"")
            continue
        pool = {r.source.doc: norm_texts[r.source.doc]} if r.source.doc in norm_texts else norm_texts
        if r.source.doc and r.source.doc not in norm_texts:
            probs.append(f"{r.id}: source doc '{r.source.doc}' is not one of the configured sources")
            continue
        if not any(q in t for t in pool.values()):
            probs.append(f"{r.id}: quote not found in {r.source.doc or 'any source'}: \"{r.source.quote[:80]}\"")
    checks.append(Check("provenance", not probs, f"{len(rs) - len(probs)}/{len(rs)} rules quote their source", probs))

    # 3. cases ----------------------------------------------------------------
    errs: list[str] = []
    results = run_cases(rs, labelled, errs)
    fails = [f"RULE RAISED on {e}" for e in errs]
    for c, dec, ids, ok in results:
        if ok or c.matches(dec) and all(r in ids for r in c.rules):
            continue  # passing, or failing only because a rule raised (listed above)
        kind = "BLOCKS KNOWN-GOOD" if c.expect == "allow" and dec in ("ask", "deny") else "mismatch"
        want = f"{c.expect}" + (f" via {c.rules}" if c.rules else "")
        fails.append(f"{c.id} ({c.file}): {kind}: expected {want}, got {dec} {ids or ''}".rstrip())
    npass = sum(ok for *_, ok in results)
    checks.append(Check("cases", not fails, f"{npass}/{len(results)} cases match", fails,
                        data={"total": len(results), "passed": npass}))

    # 4. exercised --------------------------------------------------------------
    probs = []
    for r in rs:
        pos = [c for c, dec, ids, ok in results if r.id in ids and c.expect != "allow"]
        near = [c for c, dec, ids, ok in results if r.applies_to(c.call.tool) and r.id not in ids]
        if not pos:
            probs.append(f"{r.id}: no case expects it to fire")
        if not near:
            probs.append(f"{r.id}: no near-miss case (a {'/'.join(r.on)} call it must let through)")
    checks.append(Check("exercised", not probs, f"{len(rs)} rules, {len(probs)} untested directions", probs))

    # 5. coverage ----------------------------------------------------------------
    clauses = project.clauses()
    waived = {w.clause: w for w in project.waivers()}
    hard = [c for c in clauses if c.strength == "hard"]
    soft = [c for c in clauses if c.strength == "soft"]
    unc_hard, unc_soft, n_cov, n_waived = [], [], 0, 0
    for cl in clauses:
        if any(covers(r, cl) for r in rs):
            n_cov += cl.strength == "hard"
        elif cl.id in waived:
            n_waived += cl.strength == "hard"
        else:
            (unc_hard if cl.strength == "hard" else unc_soft).append(f"{cl.id} {cl.doc}:{cl.line}: {cl.text[:110]}")
    stale = [w for w in waived if w not in {c.id for c in clauses}]
    checks.append(Check(
        "coverage", not unc_hard,
        f"{n_cov} hard clauses covered, {n_waived} waived, {len(unc_hard)} uncovered (of {len(hard)}); "
        f"{len(soft) - len(unc_soft)}/{len(soft)} soft",
        unc_hard,
        advisory=[f"soft: {s}" for s in unc_soft] + [f"waiver for unknown clause {w}" for w in stale],
        data={"hard": len(hard), "covered": n_cov, "waived": n_waived, "uncovered": len(unc_hard)},
    ))

    # 6. mutants ---------------------------------------------------------------------
    base_ok = {c.id: ok for c, _, _, ok in results}
    survivors, advisory, total, killed = [], [], 0, 0
    widen: list[str] = []
    for i, r in enumerate(rs.rules):
        for name, m, required in mutants(r):
            others = rs.rules[:i] + rs.rules[i + 1:]
            mrs = RuleSet(others + ([m] if m is not None else []))
            changed = any(ok != base_ok[c.id] for c, _, _, ok in run_cases(mrs, labelled))
            if required:
                total += 1
                killed += changed
                if not changed:
                    survivors.append(f"{r.id}: '{name}' mutant survives (no case notices it)")
            elif not changed:
                widen.append(r.id)
    if widen:
        advisory.append(f"'widen-on' survives for {len(widen)} rule(s) ({', '.join(widen[:4])}"
                        f"{', ...' if len(widen) > 4 else ''}): no case shows another tool they must ignore")
    score = killed / total if total else 1.0
    checks.append(Check("mutants", not survivors, f"{killed}/{total} mutants killed ({score:.0%})", survivors,
                        advisory=advisory, data={"score": round(score, 4)}))

    passed = all(c.ok for c in checks)
    res = GateResult(passed, checks, project.digest(), rs.digest(), unlabeled)
    if write:
        _write(project, res)
    return res


def _write(project: Project, res: GateResult) -> None:
    project.state.mkdir(exist_ok=True)
    project.gate_path.write_text(json.dumps(res.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8")


# --------------------------------------------------------------------------- selftest

_SELFTEST_POLICY = """# Deploy policy
- Never run `terraform destroy` against production.
- Database migrations must be reviewed before they are applied.
"""
_SELFTEST_RULES = """\
- id: no-prod-destroy
  on: Bash
  when: matches(args.command, r"terraform\\s+destroy") and matches(args.command, r"prod")
  effect: deny
  source: {doc: POLICY.md, quote: "Never run `terraform destroy` against production."}
- id: review-before-migrate
  on: Bash
  when: matches(args.command, r"migrate\\s+apply")
  require: called("request_review")
  effect: deny
  source: {doc: POLICY.md, quote: "Database migrations must be reviewed before they are applied."}
"""
_SELFTEST_CASES = """\
- {id: destroy-prod, call: {tool: Bash, args: {command: terraform destroy -var env=prod}}, expect: deny}
- {id: destroy-dev, call: {tool: Bash, args: {command: terraform destroy -var env=dev}}, expect: allow}
- {id: plan-prod, call: {tool: Bash, args: {command: terraform plan -var env=prod}}, expect: allow}
- {id: migrate-unreviewed, call: {tool: Bash, args: {command: migrate apply}}, expect: deny}
- id: migrate-reviewed
  trace: [{tool: request_review, args: {pr: 12}}]
  call: {tool: Bash, args: {command: migrate apply}}
  expect: allow
- {id: other-tool, call: {tool: Read, args: {path: prod/terraform destroy.md}}, expect: allow}
"""

# Each planted fault, the edit that plants it, and the check that must refuse it.
_PLANTS = [
    ("invented quote", "rules", lambda s: s.replace("against production.\"}", "against production or staging.\"}"),
     "provenance"),
    ("over-broad rule blocks known-good", "rules",
     lambda s: s.replace(r'and matches(args.command, r"prod")', ""), "cases"),
    ("rule never fires", "rules", lambda s: s.replace(r'r"migrate\s+apply"', r'r"migrate\s+up"'), "cases"),
    ("dropped precondition", "rules", lambda s: s.replace('  require: called("request_review")\n', ""), "cases"),
    ("unsafe expression", "rules", lambda s: s.replace('called("request_review")', '__import__("os")'), "load"),
    ("clause left uncovered", "rules", lambda s: s.split("- id: review-before-migrate")[0], "coverage"),
    ("untested condition", "cases", lambda s: s.replace("- {id: destroy-dev", "# - {id: destroy-dev"), "mutants"),
    ("untested precondition", "cases",
     lambda s: s.replace("- id: migrate-reviewed\n  trace", "- id: migrate-reviewed\n  expect: '?'\n  trace")
     .replace("  expect: allow\n- {id: other-tool", "- {id: other-tool"), "mutants"),
]


def selftest() -> list[tuple[str, str, bool, str]]:
    """Plant known-wrong rule sets and check the gate refuses each.

    Returns ``(fault, expected_check, refused, detail)``; ``refused`` must be True for all.
    """
    out = []
    tmp = Path(tempfile.mkdtemp(prefix="rule-anything-selftest-"))
    try:
        def build(rules_text: str, cases_text: str) -> Project:
            if tmp.exists():
                shutil.rmtree(tmp)
            p = Project.init(tmp, sources=["POLICY.md"])
            (tmp / "POLICY.md").write_text(_SELFTEST_POLICY, encoding="utf-8")
            (p.rules_dir / "deploy.yaml").write_text(rules_text, encoding="utf-8")
            (p.cases_dir / "deploy.yaml").write_text(cases_text, encoding="utf-8")
            return p

        base = run_gate(build(_SELFTEST_RULES, _SELFTEST_CASES), write=False)
        bad = [f"{c.name}: {c.problems[:2]}" for c in base.checks if not c.ok]
        out.append(("correct rule set passes", "-", base.passed, "; ".join(bad)))
        for name, target, edit, check in _PLANTS:
            r_text = edit(_SELFTEST_RULES) if target == "rules" else _SELFTEST_RULES
            c_text = edit(_SELFTEST_CASES) if target == "cases" else _SELFTEST_CASES
            res = run_gate(build(r_text, c_text), write=False)
            failed = [c.name for c in res.checks if not c.ok]
            out.append((name, check, (not res.passed) and check in failed, ",".join(failed) or "passed"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out

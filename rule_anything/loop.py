"""The compile loop: draft, gate, feed the failures back, repeat.

For one clause at a time:

1. the backend (an OpenAI-compatible model, or your coding agent) drafts a rule
   and the cases that pin it down;
2. :func:`check_draft` runs the real gate on a scratch copy of the workspace
   with the draft added, and keeps only the problems that concern this draft
   (its own rules and cases, the clause it must cover, and any existing case it
   breaks);
3. if anything is left, the problems go back to the backend as the next turn;
4. a draft that passes is promoted, so later clauses are drafted against it.

A backend can also answer ``UNCHECKABLE: <reason>`` for a clause that tool calls
cannot show (tone, things outside the agent). That is only a suggestion: it is
written to ``.rule-anything/uncheckable.yaml`` and a person decides whether to
``waive`` it.

Every round is logged to ``.rule-anything/compile-log.jsonl`` (clause, round,
passed, problems, seconds), which is what you need to measure how well a model
compiles policy.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .compile import promote, run_agent, task_text
from .gate import run_gate
from .ingest import Clause
from .project import CONFIG, Project

ANSWER_FORMAT = (
    "\nAnswer with exactly two fenced YAML blocks: first the rules file, then the cases file. No prose.\n"
    "If tool calls cannot show whether this clause is followed, answer only: UNCHECKABLE: <one-line reason>"
)


# --------------------------------------------------------------------------- answers


@dataclass
class Answer:
    rules: str | None = None
    cases: str | None = None
    uncheckable: str | None = None
    raw: str = ""


def parse_answer(text: str) -> Answer:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    m = re.search(r"UNCHECKABLE:\s*(.+)", text)
    blocks = re.findall(r"```(?:ya?ml)?[ \t]*\n(.*?)```", text, flags=re.S)
    if m and not blocks:
        return Answer(uncheckable=m.group(1).strip().splitlines()[0], raw=text)
    return Answer(rules=blocks[0] if blocks else None, cases=blocks[1] if len(blocks) > 1 else None, raw=text)


def ask_llm(cfg: dict, messages: list[dict], timeout: int = 600) -> str:
    """One chat completion from any OpenAI-compatible endpoint (vLLM, Ollama, hosted)."""
    base = cfg.get("base_url") or os.environ.get("RULE_ANYTHING_LLM_URL", "http://localhost:8000/v1")
    key = os.environ.get(cfg.get("api_key_env", "OPENAI_API_KEY"), "EMPTY")
    body = {"model": cfg["model"], "messages": messages,
            "temperature": cfg.get("temperature", 0.2), "max_tokens": cfg.get("max_tokens", 3000)}
    body.update(cfg.get("extra_body") or {})
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"] or ""


# --------------------------------------------------------------------------- draft gate


@dataclass
class DraftCheck:
    ok: bool
    problems: list[str] = field(default_factory=list)
    rule_ids: list[str] = field(default_factory=list)


def _copy_workspace(project: Project, dst: Path) -> None:
    """Copy only what the gate reads: config, waivers, sources, rules, cases (no drafts)."""
    root = project.root
    shutil.copy2(root / CONFIG, dst / CONFIG)
    if project.waivers_path.exists():
        (dst / project.waivers_path.relative_to(root)).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(project.waivers_path, dst / project.waivers_path.relative_to(root))
    for f in project.source_paths():
        t = dst / f.relative_to(root)
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, t)
    for d in (project.rules_dir, project.cases_dir):
        if d.exists():
            shutil.copytree(d, dst / d.relative_to(root), ignore=shutil.ignore_patterns("drafts"))
        else:
            (dst / d.relative_to(root)).mkdir(parents=True)


def check_draft(project: Project, clause: Clause, rules_text: str | None, cases_text: str | None) -> DraftCheck:
    """Run the gate with this draft added; keep the problems that are the draft's."""
    if not rules_text:
        return DraftCheck(False, ["no rules block in the answer"])
    try:
        data = yaml.safe_load(rules_text)
    except yaml.YAMLError as e:
        return DraftCheck(False, [f"the rules block is not valid YAML: {e}"])
    if isinstance(data, dict):
        data = [data]
    ids = [str(d.get("id")) for d in data or [] if isinstance(d, dict)]
    if not cases_text:
        return DraftCheck(False, ["no cases block: write a case the rule must stop and a near miss it must allow"],
                          ids)
    try:
        yaml.safe_load(cases_text)
    except yaml.YAMLError as e:
        return DraftCheck(False, [f"the cases block is not valid YAML: {e}"], ids)
    tmp = Path(tempfile.mkdtemp(prefix="rule-anything-draft-"))
    try:
        _copy_workspace(project, tmp)
        p2 = Project.open(tmp)
        (p2.rules_dir / f"zz-draft-{clause.id}.yaml").write_text(rules_text, encoding="utf-8")
        (p2.cases_dir / f"zz-draft-{clause.id}.yaml").write_text(cases_text, encoding="utf-8")
        res = run_gate(p2, write=False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    mine = tuple(f"{i}:" for i in ids)
    problems: list[str] = []
    for chk in res.checks:
        if chk.ok and chk.name != "coverage":
            continue
        if chk.name == "load":
            problems += chk.problems
        elif chk.name == "cases":
            problems += chk.problems  # the draft's own cases, or existing cases it breaks
        elif chk.name in ("provenance", "exercised", "mutants"):
            problems += [x for x in chk.problems if x.startswith(mine)]
        elif chk.name == "coverage":
            if any(x.startswith(clause.id + " ") for x in chk.problems):
                problems.append(f"clause {clause.id} is still not covered: set source.quote to the clause "
                                f"verbatim and source.clause to {clause.id}")
    return DraftCheck(not problems, problems, ids)


# --------------------------------------------------------------------------- the loop


@dataclass
class ClauseResult:
    clause: str
    status: str  # passed | failed | uncheckable | error
    rounds: int
    rules: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    reason: str = ""
    seconds: float = 0.0


def feedback_text(check: DraftCheck) -> str:
    items = "\n".join(f"- {p}" for p in check.problems[:15])
    return ("The gate refused this draft:\n" + items +
            "\n\nFix the rule and/or the cases and answer again with the two complete YAML blocks.")


def _log(project: Project, row: dict) -> None:
    project.state.mkdir(exist_ok=True)
    with (project.state / "compile-log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _suggest_waiver(project: Project, clause: Clause, reason: str) -> None:
    p = project.state / "uncheckable.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else []
    data = [d for d in data or [] if d.get("clause") != clause.id]
    data.append({"clause": clause.id, "text": clause.text, "reason": reason})
    p.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def compile_clause(project: Project, clause: Clause, *, llm: dict | None = None, agent: str | None = None,
                   rounds: int = 3, do_promote: bool = True) -> ClauseResult:
    """Draft -> gate -> feedback, up to ``rounds`` times, for one clause."""
    if not llm and not agent:
        raise ValueError("compile_clause needs an llm config or an agent command")
    t0 = time.time()
    task = task_text(project, clause) + (ANSWER_FORMAT if llm else "")
    messages = [{"role": "user", "content": task}]
    rd, cd = project.rules_dir / "drafts", project.cases_dir / "drafts"
    rd.mkdir(parents=True, exist_ok=True)
    cd.mkdir(parents=True, exist_ok=True)
    rpath, cpath = rd / f"{clause.id}.yaml", cd / f"{clause.id}.yaml"
    check = DraftCheck(False)
    for r in range(1, rounds + 1):
        try:
            if llm:
                text = ask_llm(llm, messages)
                ans = parse_answer(text)
                messages.append({"role": "assistant", "content": text})
            else:
                tdir = project.state / "tasks"
                tdir.mkdir(parents=True, exist_ok=True)
                tfile = tdir / f"{clause.id}.md"
                tfile.write_text(task if r == 1 else task + "\n\n## Previous attempt\n\n" + feedback_text(check),
                                 encoding="utf-8")
                run_agent(project, tfile, agent)
                ans = Answer(rules=rpath.read_text(encoding="utf-8") if rpath.exists() else None,
                             cases=cpath.read_text(encoding="utf-8") if cpath.exists() else None)
        except Exception as e:  # network, timeout, agent crash
            _log(project, {"clause": clause.id, "round": r, "status": "error", "error": str(e)})
            return ClauseResult(clause.id, "error", r, problems=[str(e)], seconds=time.time() - t0)
        if ans.uncheckable:
            _suggest_waiver(project, clause, ans.uncheckable)
            _log(project, {"clause": clause.id, "round": r, "status": "uncheckable", "reason": ans.uncheckable,
                           "seconds": round(time.time() - t0, 1)})
            return ClauseResult(clause.id, "uncheckable", r, reason=ans.uncheckable, seconds=time.time() - t0)
        if llm:
            if ans.rules is not None:
                rpath.write_text(ans.rules, encoding="utf-8")
            if ans.cases is not None:
                cpath.write_text(ans.cases, encoding="utf-8")
        check = check_draft(project, clause, ans.rules, ans.cases)
        _log(project, {"clause": clause.id, "round": r, "status": "passed" if check.ok else "refused",
                       "rules": check.rule_ids, "problems": check.problems[:20],
                       "seconds": round(time.time() - t0, 1)})
        if check.ok:
            if do_promote:
                res = promote(project, [clause.id])
                bad = [s for _, s in res if "kept as draft" in s]
                if bad:
                    return ClauseResult(clause.id, "failed", r, check.rule_ids, bad, seconds=time.time() - t0)
            return ClauseResult(clause.id, "passed", r, check.rule_ids, seconds=time.time() - t0)
        if llm:
            messages.append({"role": "user", "content": feedback_text(check)})
    return ClauseResult(clause.id, "failed", rounds, check.rule_ids, check.problems, seconds=time.time() - t0)


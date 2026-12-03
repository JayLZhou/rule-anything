"""From clauses to draft rules: your agent (or any LLM) writes them, the gate checks them.

rule-anything does not try to understand policy prose itself. ``compile`` writes
one self-contained task per uncovered clause - the sentence, where it is, the
tools seen in recorded sessions with sample arguments, and the rule language -
and hands it to a backend:

* ``--agent "claude -p"`` (or codex, gemini, ...): the agent writes
  ``rules/drafts/<clause>.yaml`` and ``cases/drafts/<clause>.yaml`` itself;
* ``--llm``: any OpenAI-compatible endpoint (vLLM, Ollama, a hosted API) answers
  with YAML, which is written to the same draft paths;
* no backend: the tasks stay in ``.rule-anything/tasks/`` for the agent you are
  talking to.

Drafts never take effect by themselves: ``promote`` moves them next to the
enforced rules and ``gate`` decides.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import urllib.request
from collections import defaultdict
from pathlib import Path

import yaml

from . import cases as cases_mod
from .gate import covers
from .ingest import Clause
from .project import Project
from .rules import Rule, RuleError, load_rule_file

LANGUAGE = """\
Rule file: a YAML list. Each rule:
  id: kebab-case id
  on: tool name or glob, or a list (Bash, Write, mcp__github__*, send_email, *)
  when: expression - the rule applies only when this is true (optional)
  require: expression - a precondition; the rule objects when it is FALSE (optional)
  effect: deny | ask | warn          (ask = a human must approve)
  message: one line shown to the agent when it is stopped
  source: {doc: <path of the source>, quote: <the policy sentence, copied verbatim>}
Without `require`, the rule objects whenever `on` and `when` match.

Expressions (Python-like, sandboxed): and/or/not, comparisons, in, literals, indexing.
  tool, args.<name> (missing -> None), trace (earlier allowed calls), ctx
  matches(text, regex)          case-insensitive regex search
  group(text, regex, n=1)       n-th capture group of the first match, or ""
  glob(text, pattern)           shell-style match
  path_under(path, root, ...)   path inside one of the roots (~ expanded, .. normalised)
  domain(url) / domain_in(url, 'example.com', ...)
  urls(text) / emails(text)     lists found in any value
  number(x)                     first number in x
  words(x)                      number of words in x
  called(tool_glob, regex?, **args)   an earlier call matched (regex over its JSON args;
                                keyword args must be equal: called("get_order", order_id=args.order_id))
  count(tool_glob, regex?, **args)    how many earlier calls matched
  last(tool_glob, regex?, **args)     the latest match: .tool .args .result (empty object if none)
  since(tool, re, then_tool, then_re?)  then_* happened after the last tool/re call
  any_arg(regex)                regex found anywhere in this call's arguments
  lower, len, any, all, min, max, str, int, float
"""

CASES_FORMAT = """\
Case file: a YAML list. Each case:
  id: ...
  trace: [{tool: ..., args: {...}}]   # calls already made in the session (optional)
  call: {tool: ..., args: {...}}       # the call being checked
  expect: deny | ask | warn | allow | block   (block = ask or deny)
  rules: [<rule id>]                   # for stopped cases: the rule that must fire
Write at least one case the rule must stop and one near miss it must let through
(same tool, harmless arguments).
"""


def tool_catalogue(project: Project, limit: int = 3) -> dict[str, list[dict]]:
    seen: dict[str, list[dict]] = defaultdict(list)
    for c in cases_mod.load(project.cases_dir):
        for call in [*c.trace, c.call]:
            if len(seen[call.tool]) < limit and call.args not in seen[call.tool]:
                seen[call.tool].append(call.args)
    return dict(seen)


def uncovered(project: Project, include_soft: bool = False) -> list[Clause]:
    rs = project.rules()
    drafts = _draft_rules(project)
    waived = {w.clause for w in project.waivers()}
    out = []
    for cl in project.clauses():
        if cl.strength == "soft" and not include_soft:
            continue
        if cl.id in waived or any(covers(r, cl) for r in [*rs, *drafts]):
            continue
        out.append(cl)
    return out


def _draft_rules(project: Project) -> list[Rule]:
    d = project.rules_dir / "drafts"
    out: list[Rule] = []
    for f in sorted(d.glob("*.y*ml")) if d.exists() else []:
        try:
            out.extend(load_rule_file(f, d))
        except RuleError:
            pass
    return out


def task_text(project: Project, cl: Clause) -> str:
    tools = tool_catalogue(project)
    cat = "\n".join(f"  {t}: e.g. {json.dumps(a[0], ensure_ascii=False)[:160]}" for t, a in tools.items()) \
        or "  (no recorded sessions yet: use the agent's real tool names, e.g. Bash, Write, Edit, WebFetch)"
    lines = _context(project, cl)
    return f"""# Compile one policy clause into a rule

Clause {cl.id} ({cl.strength}), {cl.doc} line {cl.line}:

> {cl.text}

Context around it:
```
{lines}
```

Tools seen in recorded sessions:
{cat}

Write:
1. `rules/drafts/{cl.id}.yaml` - the rule (or rules) that enforce this clause, with
   `source: {{doc: {cl.doc}, quote: <the clause, verbatim>, clause: {cl.id}}}`.
   Use effect `deny` for must/never, `ask` when the policy says someone must approve,
   `warn` for should.
2. `cases/drafts/{cl.id}.yaml` - cases that pin it down.

If the clause cannot be checked from tool calls (it is about tone, or about what
happens outside the agent), write nothing and say so: the user can waive it with
`rule-anything waive {cl.id} --reason "..."`.

{LANGUAGE}
{CASES_FORMAT}"""


def _context(project: Project, cl: Clause, radius: int = 2) -> str:
    p = project.root / cl.doc
    try:
        from .ingest import read_lines
        lines = read_lines(p)
    except Exception:
        return cl.text
    lo, hi = max(0, cl.line - 1 - radius), cl.line + radius
    return "\n".join(t for _, t in lines[lo:hi])


def write_tasks(project: Project, clauses: list[Clause]) -> list[Path]:
    d = project.state / "tasks"
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for cl in clauses:
        p = d / f"{cl.id}.md"
        p.write_text(task_text(project, cl), encoding="utf-8")
        out.append(p)
    return out


def run_agent(project: Project, task: Path, command: str, timeout: int = 900) -> int:
    prompt = task.read_text(encoding="utf-8")
    argv = shlex.split(command)
    if any("{task}" in a for a in argv):
        argv = [a.replace("{task}", str(task)) for a in argv]
        return subprocess.run(argv, cwd=project.root, timeout=timeout).returncode
    return subprocess.run([*argv, prompt], cwd=project.root, timeout=timeout).returncode


def run_llm(project: Project, task: Path, cfg: dict, timeout: int = 300) -> tuple[Path | None, Path | None]:
    """Ask an OpenAI-compatible endpoint for the rule and cases; write the drafts."""
    base = cfg.get("base_url") or os.environ.get("RULE_ANYTHING_LLM_URL", "http://localhost:8000/v1")
    key = os.environ.get(cfg.get("api_key_env", "OPENAI_API_KEY"), "EMPTY")
    prompt = task.read_text(encoding="utf-8") + (
        "\nAnswer with exactly two fenced YAML blocks: first the rules file, then the cases file. No prose."
    )
    body = {"model": cfg["model"], "messages": [{"role": "user", "content": prompt}],
            "temperature": cfg.get("temperature", 0.2), "max_tokens": cfg.get("max_tokens", 2000)}
    if cfg.get("extra_body"):
        body.update(cfg["extra_body"])
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        text = json.loads(r.read())["choices"][0]["message"]["content"]
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    blocks = re.findall(r"```(?:ya?ml)?\s*\n(.*?)```", text, flags=re.S)
    cid = task.stem
    rp = cp = None
    if blocks:
        rp = project.rules_dir / "drafts" / f"{cid}.yaml"
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(blocks[0], encoding="utf-8")
    if len(blocks) > 1:
        cp = project.cases_dir / "drafts" / f"{cid}.yaml"
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(blocks[1], encoding="utf-8")
    return rp, cp


def promote(project: Project, names: list[str] | None = None) -> list[tuple[str, str]]:
    """Move valid drafts in. Returns (file, status) pairs; invalid drafts stay put."""
    out = []
    rd, cd = project.rules_dir / "drafts", project.cases_dir / "drafts"
    for f in sorted(rd.glob("*.y*ml")) if rd.exists() else []:
        if names and f.stem not in names:
            continue
        try:
            rules = load_rule_file(f, rd)
            existing = {r.id for r in project.rules()}
            dup = [r.id for r in rules if r.id in existing]
            if dup:
                raise RuleError(f"rule ids already exist: {dup}")
        except (RuleError, yaml.YAMLError) as e:
            out.append((str(f.relative_to(project.root)), f"kept as draft: {e}"))
            continue
        dest = project.rules_dir / f.name
        f.replace(dest)
        out.append((str(dest.relative_to(project.root)), f"{len(rules)} rule(s) promoted"))
        cf = cd / f.name
        if cf.exists():
            try:
                cases_mod.load_file(cf)
                cdest = project.cases_dir / f.name
                cf.replace(cdest)
                out.append((str(cdest.relative_to(project.root)), "cases promoted"))
            except Exception as e:
                out.append((str(cf.relative_to(project.root)), f"cases kept as draft: {e}"))
    return out

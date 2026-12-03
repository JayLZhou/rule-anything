"""rule-anything command line."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import yaml

from . import __version__
from . import cases as cases_mod
from .dsl import Call
from .project import Project, ProjectError
from .rules import RuleError

_TTY = (sys.stdout.isatty() or bool(os.environ.get("FORCE_COLOR"))) and not os.environ.get("NO_COLOR")


def c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _TTY else text


GREEN, RED, YELLOW, DIM, BOLD, CYAN = "32", "31", "33", "2", "1", "36"
DECISION_COLOR = {"allow": GREEN, "warn": YELLOW, "ask": YELLOW, "deny": RED}


def mark(ok: bool) -> str:
    return c("PASS", GREEN) if ok else c("FAIL", RED)


def project(args) -> Project:
    return Project.find(getattr(args, "dir", None) or ".")


# --------------------------------------------------------------------------- commands


def cmd_init(a) -> int:
    p = Project.init(a.dir or ".", sources=a.source or None)
    print(f"initialised {p.root}")
    print(f"  sources: {', '.join(p.config.get('sources') or [])}")
    print("  next: rule-anything ingest")
    return 0


def cmd_ingest(a) -> int:
    from .gate import covers
    p = project(a)
    clauses = p.save_clauses()
    rs = p.rules()
    waived = {w.clause: w for w in p.waivers()}
    rows = []
    for cl in clauses:
        by = [r.id for r in rs if covers(r, cl)]
        status = "covered" if by else ("waived" if cl.id in waived else "uncovered")
        rows.append({**cl.to_dict(), "status": status, "rules": by})
    if a.json:
        print(json.dumps(rows, indent=1, ensure_ascii=False))
        return 0
    docs = sorted({r["doc"] for r in rows})
    print(c(f"{len(rows)} clauses in {len(docs)} sources", BOLD))
    for r in rows:
        if a.uncovered and r["status"] != "uncovered":
            continue
        col = {"covered": GREEN, "waived": DIM, "uncovered": RED}[r["status"]]
        tag = c(f"{r['status']:<9}", col)
        extra = c(" <- " + ", ".join(r["rules"]), DIM) if r["rules"] else ""
        print(f"  {tag} {c(r['id'], CYAN)} {r['strength']:<4} {r['doc']}:{r['line']}  {r['text'][:90]}{extra}")
    n_unc = sum(r["status"] == "uncovered" and r["strength"] == "hard" for r in rows)
    if n_unc:
        print(f"\n{n_unc} hard clauses uncovered. Next: rule-anything compile")
    return 0


def cmd_compile(a) -> int:
    from .compile import uncovered, write_tasks
    from .loop import compile_clause
    p = project(a)
    cls = uncovered(p, include_soft=a.soft)
    if a.only:
        cls = [x for x in cls if x.id in a.only]
    if not cls:
        print("every clause is covered or waived")
        return 0
    llm = dict(p.config.get("llm") or {})
    if a.llm:
        llm["model"] = a.llm
    if a.base_url:
        llm["base_url"] = a.base_url
    use_llm = bool(a.llm or (a.use_llm and llm.get("model")))
    agent = a.agent or (p.config.get("agent") if a.use_agent else None)
    if not use_llm and not agent:
        tasks = write_tasks(p, cls)
        print(f"{len(tasks)} task(s) in {p.state.relative_to(p.root)}/tasks/")
        for t in tasks:
            print(f"  {t.relative_to(p.root)}")
        print("\nHand these tasks to your agent, then: rule-anything promote && rule-anything gate")
        print('Or let rule-anything drive the loop: --llm <model> [--base-url URL] or --agent "claude -p"')
        return 0
    who = f"{llm['model']}" if use_llm else repr(agent)
    print(c(f"compiling {len(cls)} clause(s) with {who}, up to {a.rounds} round(s) each", BOLD))
    counts: dict[str, int] = {}
    for cl in cls:
        r = compile_clause(p, cl, llm=llm if use_llm else None, agent=None if use_llm else agent,
                           rounds=a.rounds, do_promote=not a.no_promote)
        counts[r.status] = counts.get(r.status, 0) + 1
        col = {"passed": GREEN, "uncheckable": YELLOW}.get(r.status, RED)
        extra = ", ".join(r.rules) if r.status == "passed" else (r.reason or "; ".join(r.problems[:2]))
        print(f"  {c(f'{r.status:<11}', col)} {cl.id} round {r.rounds}  {r.seconds:5.1f}s  {extra[:110]}")
    print("\n" + ", ".join(f"{n} {k}" for k, n in counts.items()))
    if counts.get("uncheckable"):
        print(f"suggested waivers in {p.state.relative_to(p.root)}/uncheckable.yaml: "
              "review, then `rule-anything waive <clause> --reason ...`")
    if counts.get("failed"):
        print("failed drafts stay in rules/drafts/ and cases/drafts/; the log is .rule-anything/compile-log.jsonl")
    print("Then: rule-anything gate")
    return 0 if not counts.get("failed") and not counts.get("error") else 1


def cmd_promote(a) -> int:
    from .compile import promote
    p = project(a)
    res = promote(p, a.names or None)
    for f, status in res:
        print(f"  {f}: {status}")
    if not res:
        print("no drafts")
    return 0


def cmd_waive(a) -> int:
    p = project(a)
    known = {x.id for x in p.clauses()}
    if a.clause not in known:
        print(c(f"unknown clause {a.clause}; see `rule-anything ingest`", RED))
        return 1
    p.add_waiver(a.clause, a.reason, a.by or os.environ.get("USER", ""))
    print(f"waived {a.clause}: {a.reason}")
    return 0


def cmd_record(a) -> int:
    p = project(a)
    d = p.cases_dir / "recorded"
    d.mkdir(parents=True, exist_ok=True)
    total = 0
    for t in a.traces:
        tp = Path(t)
        calls = cases_mod.read_trace(tp)
        if not calls:
            print(f"  {t}: no tool calls found")
            continue
        name = a.name or tp.stem
        sess = cases_mod.session_from_trace(calls, name, a.expect)
        out = d / f"{name}.yaml"
        out.write_text(yaml.safe_dump([sess], sort_keys=False, allow_unicode=True, width=100), encoding="utf-8")
        total += len(calls)
        print(f"  {t}: {len(calls)} calls -> {out.relative_to(p.root)} (expect {a.expect})")
    print(f"recorded {total} calls; label any bad step with `expect: deny`, then run the gate")
    return 0


def cmd_fuzz(a) -> int:
    from .fuzz import fuzz
    p = project(a)
    r = fuzz(p, write=not a.dry_run)
    print(c(f"fuzzed {r['seeds']} known-good calls", BOLD))
    for m, s in r["by_mutator"].items():
        ok = s["stopped"] == s["tried"]
        print(f"  {m:<18} {s['stopped']:>4}/{s['tried']:<4} stopped {'' if ok else c('<- gaps', YELLOW)}")
    if r["let_through"]:
        print(f"\n{r['let_through']} risky variants let through" + (f" -> {r['file']} (label them)" if r["file"] else ""))
    return 0


def print_gate(res) -> None:
    for chk in res.checks:
        print(f"  {mark(chk.ok)}  {chk.name:<11} {chk.summary}")
        for pr in chk.problems[:12]:
            print(c(f"          - {pr}", RED))
        if len(chk.problems) > 12:
            print(c(f"          ... {len(chk.problems) - 12} more", RED))
        for ad in chk.advisory[:5]:
            print(c(f"          ~ {ad}", DIM))
    if res.unlabeled:
        print(c(f"  {res.unlabeled} unlabelled case(s) skipped (expect: '?')", DIM))


def cmd_gate(a) -> int:
    from .gate import run_gate
    p = project(a)
    res = run_gate(p)
    if a.json:
        print(json.dumps(res.to_dict(), indent=1, ensure_ascii=False))
        return 0 if res.passed else 1
    print(c("rule-anything gate", BOLD))
    print_gate(res)
    print()
    if res.passed:
        print(c("GATE PASSED", GREEN) + "  next: rule-anything enable")
    else:
        print(c("GATE FAILED", RED) + "  fix the items above; nothing was enabled")
    return 0 if res.passed else 1


def cmd_selftest(a) -> int:
    from .gate import selftest
    ok_all = True
    for name, check, ok, detail in selftest():
        ok_all &= ok
        exp = "passes" if check == "-" else f"refused by {check}"
        print(f"  {mark(ok)}  {name:<36} {exp:<22} {c(detail, DIM)}")
    print(c("selftest passed", GREEN) if ok_all else c("selftest FAILED", RED))
    return 0 if ok_all else 1


def cmd_enable(a) -> int:
    p = project(a)
    try:
        info = p.enable(force=a.force)
    except ProjectError as e:
        print(c(f"not enabled: {e}", RED))
        return 1
    print(c(f"enabled {info['rules']} rules", GREEN) + f" (rules {info['digest']}){' [forced]' if info['forced'] else ''}")
    return 0


def cmd_disable(a) -> int:
    project(a).disable()
    print("disabled: the guard now runs in shadow mode (logs, never blocks)")
    return 0


def cmd_status(a) -> int:
    p = project(a)
    gate = json.loads(p.gate_path.read_text()) if p.gate_path.exists() else None
    info = p.enabled_info()
    print(f"workspace  {p.root}")
    print(f"rules      {len(p.rules())} in {p.rules_dir.relative_to(p.root)}/")
    print(f"cases      {len(cases_mod.load(p.cases_dir))}")
    if gate:
        fresh = gate.get("digest") == p.digest()
        print(f"gate       {mark(gate['passed'])} at {gate['at']}{'' if fresh else c(' (stale: inputs changed since)', YELLOW)}")
    else:
        print("gate       never run")
    if info:
        print(f"mode       {c('ENFORCE', GREEN)} {info['rules']} rules since {info['at']}"
              + (c("  (rules/ has changes not enabled yet)", YELLOW) if p.pending_changes() else ""))
    else:
        print(f"mode       {c('SHADOW', YELLOW)} (logging only; run gate + enable to enforce)")
    return 0


def _parse_args_json(s: str | None) -> dict:
    if not s:
        return {}
    if s.startswith("@"):
        s = Path(s[1:]).read_text()
    try:
        v = json.loads(s)
    except json.JSONDecodeError:
        return {"command": s}
    return v if isinstance(v, dict) else {"input": v}


def cmd_check(a) -> int:
    from .guard import Guard
    p = project(a)
    g = Guard(p, shadow=False if a.enforce else None)
    if a.trace:
        trace = cases_mod.read_trace(Path(a.trace))
        sess = f"check-{os.getpid()}"
        for t in trace:
            g.record(t.tool, t.args, sess)
    else:
        sess = a.session
    d = g.check(a.tool, _parse_args_json(a.args), session=sess, record=a.record)
    if a.json:
        print(json.dumps(d.to_dict(), ensure_ascii=False))
    else:
        shown = d.verdict.decision
        mode = "" if d.enforced else c(" (shadow: would be)", DIM)
        print(f"{c(shown.upper(), DECISION_COLOR[shown])}{mode}  {a.tool}  #{d.seq}")
        for r in d.verdict.violated:
            print(f"  {c(r.id, CYAN)} [{r.effect}] {r.message}")
            if r.source.quote:
                loc = f"{r.source.doc}:{r.source.line}" if r.source.line else r.source.doc
                print(c(f"    “{r.source.quote}”  — {loc}", DIM))
    return {"allow": 0, "warn": 0, "ask": 2, "deny": 3}[d.decision]


def cmd_replay(a) -> int:
    """Run a recorded trace through the rules, step by step."""
    p = project(a)
    rs = p.enabled_rules() if p.is_enabled() and not a.working else p.rules()
    trace: list[Call] = []
    stopped = 0
    calls = cases_mod.read_trace(Path(a.trace))
    for i, call in enumerate(calls, 1):
        v = rs.evaluate(call, trace)
        dec = v.decision
        arg = json.dumps(call.args, ensure_ascii=False)[:70]
        print(f"  {i:>3} {c(f'{dec:<5}', DECISION_COLOR[dec])} {call.tool:<14} {arg}")
        for r in v.violated:
            print(c(f"        {r.id}: {r.message}", DIM))
        if dec in ("allow", "warn"):
            trace.append(call)
        else:
            stopped += 1
    print(f"{len(calls)} calls, {stopped} stopped")
    return 0


def cmd_why(a) -> int:
    from .guard import AuditLog
    p = project(a)
    rs = p.enabled_rules() if p.is_enabled() else p.rules()
    if a.rule:
        r = rs.get(a.rule) or p.rules().get(a.rule)
        if not r:
            print(f"no rule {a.rule}")
            return 1
        print(yaml.safe_dump(r.to_dict(), sort_keys=False, allow_unicode=True))
        return 0
    entries = AuditLog(p.audit_path).entries()
    e = next((x for x in entries if x["seq"] == a.seq), None) if a.seq else (entries[-1] if entries else None)
    if not e:
        print("no such audit entry")
        return 1
    print(f"#{e['seq']} {e['at']} session {e['session']}")
    print(f"  {e['tool']} {json.dumps(e['args'], ensure_ascii=False)[:200]}")
    print(f"  decision {c(e['decision'], DECISION_COLOR[e['decision']])}"
          + ("" if e["enforced"] else f" (shadow; rules said {e['would']})"))
    for rid in e["rules"]:
        r = rs.get(rid)
        if r:
            print(f"  {c(rid, CYAN)}: {r.message}")
            print(f"    on {r.on}" + (f" when {r.when.source}" if r.when else "")
                  + (f" require {r.require.source}" if r.require else ""))
            print(c(f"    “{r.source.quote}” — {r.source.doc}", DIM))
    return 0


def cmd_log(a) -> int:
    from .guard import AuditLog
    p = project(a)
    log = AuditLog(p.audit_path)
    if a.verify:
        ok, msg = log.verify()
        print(f"{mark(ok)} {msg}")
        return 0 if ok else 1
    for e in log.entries()[-a.tail:]:
        dec = e["decision"] if e["enforced"] else f"{e['would']}*"
        col = DECISION_COLOR.get(e["decision"] if e["enforced"] else e["would"], DIM)
        print(f"  #{e['seq']:<5} {e['at']} {c(f'{dec:<6}', col)} {e['tool']:<14} "
              f"{','.join(e['rules']) or c('-', DIM)}")
    print(c("  * = shadow mode (not enforced)", DIM))
    return 0


def cmd_drift(a) -> int:
    """Re-decide every logged call with the current rules: what would change?"""
    from .guard import AuditLog
    p = project(a)
    rs = p.rules()
    traces: dict[str, list[Call]] = {}
    changed = 0
    for e in AuditLog(p.audit_path).entries():
        tr = traces.setdefault(e["session"], [])
        call = Call(e["tool"], e["args"])
        v = rs.evaluate(call, tr)
        if v.decision != e["would"]:
            changed += 1
            print(f"  #{e['seq']:<5} {e['tool']:<14} {e['would']} -> {c(v.decision, DECISION_COLOR[v.decision])}"
                  f"  {','.join(v.rule_ids)}")
        if e["decision"] in ("allow", "warn"):
            tr.append(call)
    print(f"{changed} logged decision(s) would change under rules/")
    return 0


def cmd_report(a) -> int:
    from .gate import run_gate
    p = project(a)
    res = run_gate(p, write=False)
    rs = p.rules()
    lines = [f"# rule-anything report", "", f"Generated {time.strftime('%Y-%m-%d %H:%M')}. "
             f"Gate: **{'passed' if res.passed else 'failed'}**.", "", "| check | result |", "|---|---|"]
    for chk in res.checks:
        lines.append(f"| {chk.name} | {'✅' if chk.ok else '❌'} {chk.summary} |")
    lines += ["", "## Rules", "", "| rule | on | effect | source |", "|---|---|---|---|"]
    for r in rs:
        lines.append(f"| `{r.id}` | {', '.join(r.on)} | {r.effect} | {r.source.doc}: “{r.source.quote[:80]}” |")
    out = p.root / "REPORT.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(p.root)}")
    return 0


def cmd_lang(a) -> int:
    from .compile import CASES_FORMAT, LANGUAGE
    print(LANGUAGE)
    print(CASES_FORMAT)
    return 0


def cmd_hook(a) -> int:
    from .integrations import claude_code_hook
    if a.agent != "claude-code":
        print(f"unknown agent {a.agent}", file=sys.stderr)
        return 1
    return claude_code_hook(root=a.dir)


def cmd_mcp(a) -> int:
    from .integrations import mcp_server
    mcp_server(project(a))
    return 0


def cmd_mcp_proxy(a) -> int:
    from .integrations import mcp_proxy
    cmd = a.command[1:] if a.command and a.command[0] == "--" else a.command
    if not cmd:
        print("usage: rule-anything mcp-proxy [--server NAME] -- <mcp server command>", file=sys.stderr)
        return 1
    return mcp_proxy(project(a), cmd, session=a.session, server=a.server or "")


def cmd_setup(a) -> int:
    from .integrations import setup_claude_code
    p = project(a)
    if a.target in ("claude-code", "all"):
        s = setup_claude_code(p.root)
        print(f"Claude Code: hooks in {s.relative_to(p.root)}, skill in .claude/skills/rule-anything/")
    if a.target in ("mcp", "all"):
        snippet = {"mcpServers": {
            "rules": {"command": "rule-anything", "args": ["mcp", "--dir", str(p.root)]},
            "github-guarded": {"command": "rule-anything", "args": [
                "mcp-proxy", "--dir", str(p.root), "--server", "github", "--", "<your MCP server command>"]},
        }}
        print("Any MCP client (Codex, Cursor, Gemini CLI, OpenCode, Claude Desktop): add")
        print(json.dumps(snippet, indent=2))
    return 0


def cmd_pack(a) -> int:
    from . import pack as packs
    if a.action == "list":
        p = None
        try:
            p = project(a)
        except ProjectError:
            pass  # listing works outside a workspace
        for pk in packs.available():
            mark = c("installed", GREEN) if p and packs.installed(p, pk.name) else ""
            print(f"  {c(f'{pk.name:<18}', BOLD)} {len(pk.rules()):>2} rules {len(pk.cases()):>3} cases  "
                  f"{pk.description} {mark}")
        print(f"\nrule-anything pack add <name>   copies the policy, rules and cases into your workspace")
        return 0
    if not a.names:
        raise ProjectError(f"pack {a.action} needs a pack name")
    if a.action == "show":
        for n in a.names:
            print(packs.get(n).policy)
        return 0
    p = project(a)
    for n in a.names:
        files = packs.add(p, n, force=a.force)
        print(c(f"added {n}: ", GREEN) + ", ".join(files))
    print("next: rule-anything gate")
    return 0


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="rule-anything", description="Turn any policy into checked, enforced rules for AI agents.")
    ap.add_argument("--version", action="version", version=f"rule-anything {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_, description=help_)
        sp.add_argument("--dir", help="workspace (default: search upwards from here)")
        sp.set_defaults(fn=fn)
        return sp

    sp = add("init", cmd_init, "create rule-anything.yaml, rules/, cases/")
    sp.add_argument("--source", action="append", help="policy file or folder (repeatable)")
    sp = add("ingest", cmd_ingest, "pull the normative clauses out of every source")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--uncovered", action="store_true", help="only clauses with no rule or waiver")
    sp = add("compile", cmd_compile, "draft rules for uncovered clauses: tasks for you, or a gated loop with --llm/--agent")
    sp.add_argument("--agent", help='agent command, e.g. "claude -p" (task appended, or {task} replaced by its path)')
    sp.add_argument("--llm", help="model name on an OpenAI-compatible endpoint")
    sp.add_argument("--base-url", help="endpoint for --llm (default config llm.base_url or localhost:8000/v1)")
    sp.add_argument("--use-llm", action="store_true", help="use the llm from rule-anything.yaml")
    sp.add_argument("--use-agent", action="store_true", help="use the agent from rule-anything.yaml")
    sp.add_argument("--rounds", type=int, default=3, help="draft -> gate -> feedback rounds per clause")
    sp.add_argument("--no-promote", action="store_true", help="leave passing drafts in drafts/")
    sp.add_argument("--soft", action="store_true", help="also compile should-clauses")
    sp.add_argument("--only", nargs="*", help="clause ids")
    sp = add("promote", cmd_promote, "move valid drafts into rules/ and cases/")
    sp.add_argument("names", nargs="*")
    sp = add("waive", cmd_waive, "mark a clause as not enforceable from tool calls, with a reason")
    sp.add_argument("clause")
    sp.add_argument("--reason", required=True)
    sp.add_argument("--by")
    sp = add("record", cmd_record, "turn agent traces (Claude Code, OpenAI, JSONL) into known-good sessions")
    sp.add_argument("traces", nargs="+")
    sp.add_argument("--name")
    sp.add_argument("--expect", default="allow", choices=["allow", "?"])
    sp = add("fuzz", cmd_fuzz, "risky variants of known-good calls that the rules let through")
    sp.add_argument("--dry-run", action="store_true")
    sp = add("gate", cmd_gate, "the definition of done: provenance, cases, coverage, mutants")
    sp.add_argument("--json", action="store_true")
    add("selftest", cmd_selftest, "plant wrong rule sets and check the gate refuses each")
    sp = add("enable", cmd_enable, "freeze the gated rules and start enforcing them")
    sp.add_argument("--force", action="store_true", help="enable without a passing gate (logged)")
    add("disable", cmd_disable, "back to shadow mode")
    add("status", cmd_status, "gate, mode and counts")
    sp = add("check", cmd_check, "ask whether one tool call is allowed")
    sp.add_argument("tool")
    sp.add_argument("args", nargs="?", help="JSON object, @file.json, or a shell command string")
    sp.add_argument("--session", default="cli")
    sp.add_argument("--trace", help="earlier calls (any trace format)")
    sp.add_argument("--record", action="store_true", help="add the call to the session if allowed")
    sp.add_argument("--enforce", action="store_true", help="show the enforced decision even in shadow mode")
    sp.add_argument("--json", action="store_true")
    sp = add("replay", cmd_replay, "run a trace through the rules, step by step")
    sp.add_argument("trace")
    sp.add_argument("--working", action="store_true", help="use rules/ instead of the enabled snapshot")
    sp = add("why", cmd_why, "explain an audit entry (default: the last) or a rule")
    sp.add_argument("seq", nargs="?", type=int)
    sp.add_argument("--rule")
    sp = add("log", cmd_log, "the audit log")
    sp.add_argument("--tail", type=int, default=20)
    sp.add_argument("--verify", action="store_true", help="check the hash chain")
    add("drift", cmd_drift, "which logged decisions change under the rules in rules/")
    add("report", cmd_report, "write REPORT.md")
    add("lang", cmd_lang, "the rule language and case format")
    sp = add("hook", cmd_hook, "agent hook entry point (reads the event on stdin)")
    sp.add_argument("agent", choices=["claude-code"])
    add("mcp", cmd_mcp, "MCP server: rule_check, rule_list, rule_explain, gate_status")
    sp = add("mcp-proxy", cmd_mcp_proxy, "wrap any MCP server; stop tool calls the rules forbid")
    sp.add_argument("--server", help="name tools mcp__<server>__<tool>, as Claude Code does")
    sp.add_argument("--session")
    sp.add_argument("command", nargs=argparse.REMAINDER)
    sp = add("pack", cmd_pack, "built-in rule packs (git, secrets, shell, egress, cloud, SQL, GitHub)")
    sp.add_argument("action", choices=["list", "show", "add"])
    sp.add_argument("names", nargs="*")
    sp.add_argument("--force", action="store_true", help="overwrite an installed pack")
    sp = add("setup", cmd_setup, "install for Claude Code (hooks + skill) or print MCP config")
    sp.add_argument("target", nargs="?", default="all", choices=["claude-code", "mcp", "all"])
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    a = ap.parse_args(argv)
    try:
        return a.fn(a) or 0
    except (ProjectError, RuleError, FileNotFoundError, ValueError) as e:
        print(c(f"error: {e}", RED), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Generate the README images from real rule-anything runs.

    python scripts/readme_assets.py

Writes assets/*.svg. Terminal images are rendered from the actual CLI output on
a scratch copy of examples/coding-agent, so they never drift from the code.
"""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"

# palette (shared by every image)
BG, PANEL, INK, DIM = "#0d1117", "#161b22", "#e6edf3", "#7d8590"
GREEN, RED, AMBER, CYAN, VIOLET = "#3fb950", "#f85149", "#d29922", "#39c5cf", "#a371f7"
ANSI = {"32": GREEN, "31": RED, "33": AMBER, "36": CYAN, "2": DIM, "1": None}


# --------------------------------------------------------------------------- terminal


def run(args: list[str], cwd: Path, stdin: str | None = None) -> str:
    env = {**os.environ, "FORCE_COLOR": "1", "COLUMNS": "120"}
    exe = [sys.executable, "-m", "rule_anything.cli", *args]
    r = subprocess.run(exe, cwd=cwd, env=env, input=stdin, capture_output=True, text=True)
    return r.stdout


def spans(line: str) -> list[tuple[str, str | None, bool]]:
    out, color, bold, pos = [], None, False, 0
    for m in re.finditer(r"\x1b\[([\d;]*)m", line):
        if m.start() > pos:
            out.append((line[pos:m.start()], color, bold))
        code = m.group(1)
        if code in ("0", ""):
            color, bold = None, False
        elif code == "1":
            bold = True
        else:
            color = ANSI.get(code, color)
        pos = m.end()
    if pos < len(line):
        out.append((line[pos:], color, bold))
    return out


def terminal_svg(title: str, blocks: list[tuple[str, str]], width: int = 980, max_cols: int = 108,
                 step: float = 0.18) -> str:
    """blocks: (command, output). Lines fade in one after another, then hold."""
    lh, top, pad = 21, 54, 22
    lines: list[tuple[str, list]] = []
    for cmd, out in blocks:
        lines.append(("cmd", [("$ ", GREEN, True), (cmd, INK, True)]))
        for ln in out.rstrip("\n").splitlines():
            plain = re.sub(r"\x1b\[[\d;]*m", "", ln)
            if len(plain) > max_cols:  # cut long lines, keeping colours
                keep, acc = [], 0
                for t, c, b in spans(ln):
                    if acc + len(t) > max_cols - 1:
                        keep.append((t[: max_cols - 1 - acc] + "…", c, b))
                        break
                    keep.append((t, c, b))
                    acc += len(t)
                lines.append(("out", keep))
            else:
                lines.append(("out", spans(ln)))
        lines.append(("gap", []))
    lines = lines[:-1]
    height = top + lh * len(lines) + pad
    total = step * len(lines) + 4
    rows = []
    for i, (kind, sp) in enumerate(lines):
        y = top + lh * i + 14
        t0 = step * i / total
        t1 = min(1, (step * i + 0.25) / total)
        anim = (f'<animate attributeName="opacity" values="0;0;1;1" keyTimes="0;{t0:.4f};{t1:.4f};1" '
                f'dur="{total:.1f}s" repeatCount="indefinite"/>')
        bold = ' font-weight="700"'
        tsp = "".join(
            f'<tspan fill="{c or INK}"{bold if b else ""}>{html.escape(t)}</tspan>'
            for t, c, b in sp if t)
        rows.append(f'<text x="{pad}" y="{y}" xml:space="preserve">{tsp}{anim}</text>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
<rect width="{width}" height="{height}" rx="12" fill="{BG}"/>
<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" fill="none" stroke="#30363d"/>
<circle cx="24" cy="22" r="6" fill="#ff5f56"/><circle cx="44" cy="22" r="6" fill="#ffbd2e"/><circle cx="64" cy="22" r="6" fill="#27c93f"/>
<text x="{width / 2}" y="27" text-anchor="middle" fill="{DIM}" font-family="{SANS}" font-size="13">{html.escape(title)}</text>
<g font-family="{MONO}" font-size="13.5">
{chr(10).join(rows)}
</g>
</svg>
'''


# --------------------------------------------------------------------------- hero


def hero_svg() -> str:
    w, h = 1200, 400
    sources = ["AGENTS.md", "SOP.pdf", "handbook.html", "openapi.yaml", "规范.docx", "CLAUDE.md"]
    chips = []
    for i, s in enumerate(sources):
        y = 62 + i * 42
        d = i * 0.55
        chips.append(f'''<g opacity="0">
  <rect x="60" y="{y}" width="150" height="30" rx="15" fill="{PANEL}" stroke="#30363d"/>
  <text x="135" y="{y + 20}" text-anchor="middle" fill="{INK}" font-family="{MONO}" font-size="13">{s}</text>
  <animate attributeName="opacity" values="0;1;1;0" keyTimes="0;0.1;0.85;1" dur="6.6s" begin="{d}s" repeatCount="indefinite"/>
  <animateTransform attributeName="transform" type="translate" values="0 0;0 0;150 0" keyTimes="0;0.55;1" dur="6.6s" begin="{d}s" repeatCount="indefinite"/>
</g>''')
    verdicts = [("allow", GREEN, "Read app/auth.py"), ("deny", RED, "git push --force main"),
                ("ask", AMBER, "pip install httpx"), ("deny", RED, "refund $120 > total"),
                ("warn", AMBER, "git add -A"), ("allow", GREEN, "pytest -q")]
    vs = []
    for i, (v, c, what) in enumerate(verdicts):
        y = 62 + i * 42
        d = 0.9 + i * 0.55
        vs.append(f'''<g opacity="0">
  <rect x="842" y="{y}" width="66" height="30" rx="8" fill="{c}" fill-opacity="0.16" stroke="{c}"/>
  <text x="875" y="{y + 20}" text-anchor="middle" fill="{c}" font-family="{MONO}" font-size="13" font-weight="700">{v}</text>
  <text x="922" y="{y + 20}" fill="{INK}" font-family="{MONO}" font-size="13">{html.escape(what)}</text>
  <animate attributeName="opacity" values="0;1;1;0" keyTimes="0;0.08;0.85;1" dur="6.6s" begin="{d}s" repeatCount="indefinite"/>
</g>''')
    checks = ["provenance", "cases", "exercised", "coverage", "mutants"]
    ck = "".join(
        f'<text x="{440 + i * 80}" y="276" text-anchor="middle" fill="{GREEN}" font-family="{MONO}" font-size="12">'
        f'✓ {c}<animate attributeName="opacity" values="0.3;1;0.3" dur="2.5s" begin="{i * 0.5}s" '
        f'repeatCount="indefinite"/></text>' for i, c in enumerate(checks))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
<defs>
  <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0d1117"/><stop offset="1" stop-color="#1b1035"/></linearGradient>
  <linearGradient id="shield" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{VIOLET}"/><stop offset="1" stop-color="{CYAN}"/></linearGradient>
  <filter id="glow"><feGaussianBlur stdDeviation="8" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
</defs>
<rect width="{w}" height="{h}" rx="18" fill="url(#bg)"/>
<g stroke="#30363d" stroke-width="1">{"".join(f'<line x1="{x}" y1="0" x2="{x}" y2="{h}" opacity="0.35"/>' for x in range(0, w, 40))}</g>
<text x="135" y="40" text-anchor="middle" fill="{DIM}" font-family="{SANS}" font-size="13" letter-spacing="2">ANY POLICY</text>
<text x="1000" y="40" text-anchor="middle" fill="{DIM}" font-family="{SANS}" font-size="13" letter-spacing="2">EVERY TOOL CALL</text>
{"".join(chips)}
<g filter="url(#glow)">
  <path d="M600 52 L690 84 L690 150 C690 196 652 222 600 240 C548 222 510 196 510 150 L510 84 Z" fill="url(#shield)" opacity="0.9">
    <animate attributeName="opacity" values="0.75;1;0.75" dur="3s" repeatCount="indefinite"/>
  </path>
</g>
<text x="600" y="140" text-anchor="middle" fill="#0d1117" font-family="{SANS}" font-size="30" font-weight="800">R</text>
<text x="600" y="168" text-anchor="middle" fill="#0d1117" font-family="{MONO}" font-size="11" font-weight="700">GATED</text>
{ck}
<path d="M700 160 H830" stroke="{CYAN}" stroke-width="2" stroke-dasharray="6 6"><animate attributeName="stroke-dashoffset" from="24" to="0" dur="0.8s" repeatCount="indefinite"/></path>
<path d="M370 160 H500" stroke="{VIOLET}" stroke-width="2" stroke-dasharray="6 6"><animate attributeName="stroke-dashoffset" from="24" to="0" dur="0.8s" repeatCount="indefinite"/></path>
{"".join(vs)}
<text x="600" y="{h - 48}" text-anchor="middle" fill="{INK}" font-family="{SANS}" font-size="30" font-weight="800" letter-spacing="1">rule-anything</text>
<text x="600" y="{h - 20}" text-anchor="middle" fill="{DIM}" font-family="{SANS}" font-size="16">turn any policy into checked, enforced rules for AI agents</text>
</svg>
'''


# --------------------------------------------------------------------------- pipeline


def pipeline_svg(dark: bool) -> str:
    bg, panel, ink, dim, line = (("#0d1117", "#161b22", "#e6edf3", "#7d8590", "#30363d") if dark
                                 else ("#ffffff", "#f6f8fa", "#1f2328", "#59636e", "#d1d9e0"))
    w, h = 1180, 430
    stages = [
        ("ingest", "any source → clauses", ["AGENTS.md · CLAUDE.md", "HTML · PDF · DOCX", "OpenAPI · MCP schemas", "must / never / 必须 / 禁止"], VIOLET),
        ("compile", "your agent or any LLM", ["one task per clause", "rule + quote + cases", "→ rules/drafts/", "you can waive, with a reason"], CYAN),
        ("gate", "the definition of done", ["provenance: quote is real", "cases: known-good passes", "coverage: no clause dropped", "mutants: every rule pinned"], GREEN),
        ("enable", "freeze & enforce", ["Claude Code hooks", "MCP proxy · MCP server", "Python Guard.wrap", "shadow mode until gated"], AMBER),
        ("audit", "explain & watch", ["hash-chained log", "why: rule + source line", "drift · replay · fuzz", "record new sessions"], RED),
    ]
    bw, gap, x0, y0 = 200, 37, 30, 70
    parts = []
    for i, (name, sub, items, col) in enumerate(stages):
        x = x0 + i * (bw + gap)
        parts.append(f'<rect x="{x}" y="{y0}" width="{bw}" height="250" rx="14" fill="{panel}" stroke="{line}"/>')
        parts.append(f'<rect x="{x}" y="{y0}" width="{bw}" height="6" rx="3" fill="{col}"/>')
        parts.append(f'<text x="{x + 18}" y="{y0 + 42}" fill="{ink}" font-family="{MONO}" font-size="20" font-weight="700">{i + 1}. {name}</text>')
        parts.append(f'<text x="{x + 18}" y="{y0 + 66}" fill="{col}" font-family="{SANS}" font-size="13" font-weight="600">{html.escape(sub)}</text>')
        for j, it in enumerate(items):
            parts.append(f'<text x="{x + 18}" y="{y0 + 104 + j * 32}" fill="{dim}" font-family="{SANS}" font-size="13">{html.escape(it)}</text>')
        if i < len(stages) - 1:
            ax = x + bw + 4
            parts.append(f'<path d="M{ax} {y0 + 125} h{gap - 10}" stroke="{dim}" stroke-width="2" marker-end="url(#arr)"/>')
    # loop back: audit/fuzz feed new cases into gate
    gx = x0 + 2 * (bw + gap) + bw / 2
    ax = x0 + 4 * (bw + gap) + bw / 2
    parts.append(f'<path d="M{ax} {y0 + 252} V{y0 + 300} H{gx} V{y0 + 258}" fill="none" stroke="{RED}" stroke-width="2" stroke-dasharray="6 5" marker-end="url(#arrR)">'
                 f'<animate attributeName="stroke-dashoffset" from="22" to="0" dur="1s" repeatCount="indefinite"/></path>')
    parts.append(f'<text x="{(gx + ax) / 2}" y="{y0 + 322}" text-anchor="middle" fill="{dim}" font-family="{SANS}" font-size="13">'
                 f'recorded sessions and fuzzed calls become new cases: the rules are re-gated, never silently changed</text>')
    cx = x0 + bw / 2
    parts.append(f'<path d="M{gx} {y0 - 6} V{y0 - 30} H{x0 + bw + gap + bw / 2} V{y0 - 8}" fill="none" stroke="{GREEN}" stroke-width="2" stroke-dasharray="6 5" marker-end="url(#arrG)"/>')
    parts.append(f'<text x="{(gx + x0 + bw + gap + bw / 2) / 2}" y="{y0 - 38}" text-anchor="middle" fill="{dim}" font-family="{SANS}" font-size="13">gate fails → it lists what to fix</text>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
<defs>
  <marker id="arr" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{dim}"/></marker>
  <marker id="arrR" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{RED}"/></marker>
  <marker id="arrG" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{GREEN}"/></marker>
</defs>
<rect width="{w}" height="{h}" rx="16" fill="{bg}"/>
{chr(10).join(parts)}
</svg>
'''


# --------------------------------------------------------------------------- main


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    (ASSETS / "hero.svg").write_text(hero_svg(), encoding="utf-8")
    (ASSETS / "how-it-works-dark.svg").write_text(pipeline_svg(True), encoding="utf-8")
    (ASSETS / "how-it-works-light.svg").write_text(pipeline_svg(False), encoding="utf-8")

    tmp = Path(tempfile.mkdtemp())
    try:
        repo = tmp / "nimbus-api"
        shutil.copytree(ROOT / "examples" / "coding-agent", repo,
                        ignore=shutil.ignore_patterns(".rule-anything", "REPORT.md"))
        keep = (repo / "rules" / "deploy.yaml").read_text()
        (repo / "rules" / "deploy.yaml").unlink()
        failing = run(["gate"], repo)
        (repo / "rules" / "deploy.yaml").write_text(keep)
        gate = run(["gate"], repo)
        (ASSETS / "demo-gate.svg").write_text(terminal_svg("rule-anything gate", [
            ("rm rules/deploy.yaml && rule-anything gate", failing),
            ("git checkout rules/deploy.yaml && rule-anything gate", gate),
        ], step=0.12), encoding="utf-8")
        run(["enable"], repo)
        replay = run(["replay", "traces/risky-session.jsonl"], repo)
        (ASSETS / "demo-replay.svg").write_text(
            terminal_svg("replaying a risky Claude Code session", [("rule-anything replay traces/risky-session.jsonl", replay)],
                         step=0.22), encoding="utf-8")
        ev = ('{"session_id":"d","cwd":"%s","hook_event_name":"PreToolUse","tool_name":"Bash",'
              '"tool_input":{"command":"git push --force origin main"}}' % repo)
        hook = run(["hook", "claude-code"], repo, stdin=ev)
        why = run(["why"], repo)
        ingest = run(["ingest"], repo)
        (ASSETS / "demo-ingest.svg").write_text(
            terminal_svg("rule-anything ingest", [("rule-anything ingest", ingest)]), encoding="utf-8")
        (ASSETS / "demo-hook.svg").write_text(terminal_svg("Claude Code PreToolUse hook", [
            ("echo '{…\"git push --force origin main\"…}' | rule-anything hook claude-code", _wrap_json(hook)),
            ("rule-anything why", why),
        ]), encoding="utf-8")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for f in sorted(ASSETS.glob("*.svg")):
        print(f"{f.relative_to(ROOT)}  {f.stat().st_size // 1024} KB")


def _wrap_json(s: str) -> str:
    import json
    try:
        return json.dumps(json.loads(s), indent=2, ensure_ascii=False)
    except json.JSONDecodeError:
        return s


if __name__ == "__main__":
    main()

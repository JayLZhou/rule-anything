<p align="center">
  <img src="assets/hero.svg" width="100%" alt="rule-anything: policies in, gated rules in the middle, allow / deny / ask decisions on every tool call out">
</p>

<p align="center">
  <a href="https://github.com/JayLZhou/rule-anything/actions"><img src="https://img.shields.io/github/actions/workflow/status/JayLZhou/rule-anything/ci.yml?style=for-the-badge&label=tests&labelColor=0d1117&color=3fb950" alt="tests"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-39c5cf?style=for-the-badge&logo=python&logoColor=white&labelColor=0d1117" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/selftest-9%2F9%20faults%20refused-a371f7?style=for-the-badge&labelColor=0d1117" alt="selftest">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-d29922?style=for-the-badge&labelColor=0d1117" alt="MIT"></a>
  <br>
  <img src="https://img.shields.io/badge/Claude%20Code-hooks-f85149?style=for-the-badge&labelColor=0d1117" alt="Claude Code hooks">
  <img src="https://img.shields.io/badge/MCP-proxy%20%2B%20server-39c5cf?style=for-the-badge&labelColor=0d1117" alt="MCP">
  <img src="https://img.shields.io/badge/deps-pyyaml%20only-3fb950?style=for-the-badge&labelColor=0d1117" alt="one dependency">
</p>

<p align="center">
  <b>Your agent's rules live in prose. rule-anything makes them executable, proves they are right, and enforces them on every tool call.</b>
</p>

<p align="center">
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-how-it-works">How it works</a> ·
  <a href="#-the-gate-the-definition-of-done">The gate</a> ·
  <a href="#-put-it-in-front-of-any-agent">Integrations</a> ·
  <a href="docs/rule-language.md">Rule language</a> ·
  <a href="README_CN.md">简体中文</a>
</p>

---

## 📰 News

- **2026-12** 📦 7 built-in **rule packs** (git, secrets, destructive shell, network egress, cloud CLIs, SQL writes, GitHub): 27 rules, 148 cases, 100% mutants killed. `rule-anything pack add git-safety secrets`.
- **2026-12** 🔁 `compile` is now a **closed loop**: draft → gate → the gate's own failures go back to the model → repeat, until the draft passes or the rounds run out.
- **2026-12** 🎉 First release: ingest any policy, compile with your own agent, a six-check gate with mutation testing, Claude Code hooks, an MCP proxy and server, a hash-chained audit log.

## 🤔 Why

Every team that ships an agent writes its rules down: `AGENTS.md`, `CLAUDE.md`, a support handbook, an SOP PDF, the `description` fields of an OpenAPI spec. Then the agent **reads** them, and follows them most of the time.

"Most of the time" is the problem. A prompt is not a guarantee, and turning prose into hard checks by hand raises three questions nobody can answer:

| | the question | rule-anything's answer |
|---|---|---|
| 📜 | Is this check really what the policy says? | every rule **quotes** its sentence, and the gate verifies the quote is in the source |
| 🧪 | Does the check do the right thing? | labelled **cases** and recorded good sessions; **mutation testing** proves each condition is pinned down |
| 🕳️ | Did we forget part of the policy? | every *must / never / only / 必须 / 禁止* clause must be **covered by a rule or waived with a reason** |

**Your agent writes the rules; rule-anything supplies the checks.** It reads policy from **anything**: Markdown, HTML, PDF, DOCX, OpenAPI/MCP schemas and agent instruction files, in English or Chinese.

<p align="center">
  <img src="assets/demo-replay.svg" width="92%" alt="rule-anything replay of a risky Claude Code session: 9 calls, 6 stopped, each with the rule and policy sentence">
</p>

## 🚀 Quick start

Paste this into your coding agent:

```text
Install rule-anything with `pip install git+https://github.com/JayLZhou/rule-anything`, run
`rule-anything init --source AGENTS.md` and `rule-anything compile`, then do the tasks in
.rule-anything/tasks/ until `rule-anything gate` passes. Do not run `enable`; I will.
```

Or by hand:

```bash
pip install "rule-anything[pdf] @ git+https://github.com/JayLZhou/rule-anything"
cd your-repo
rule-anything init --source AGENTS.md --source docs/policies/   # any files or folders
rule-anything ingest          # the normative clauses it found, and which are covered
rule-anything pack add git-safety secrets destructive-shell   # optional: ready-made, gated rules
rule-anything compile --agent "claude -p"     # or --llm <model> on any OpenAI-compatible endpoint
rule-anything gate            # the definition of done
rule-anything enable          # freeze the gated rules and enforce them
rule-anything setup           # Claude Code hooks + skill, and MCP config for other agents
```

> [!TIP]
> Until `enable`, every integration runs in **shadow mode**: it evaluates and logs each call but blocks nothing. Watch `rule-anything log` on real traffic before you switch it on.

<details>
<summary><b>Try the bundled examples (no LLM needed)</b></summary>

```bash
git clone https://github.com/JayLZhou/rule-anything && cd rule-anything && pip install -e .
bash examples/walkthrough.sh                     # the whole flow, 10 steps

cd examples/coding-agent                          # AGENTS.md -> 11 rules, 48 cases
rule-anything gate && rule-anything enable
rule-anything replay traces/risky-session.jsonl   # 9 calls, 6 stopped

cd ../refund-desk                                 # HTML handbook + OpenAPI -> 9 rules
rule-anything gate && rule-anything enable
rule-anything replay traces/risky-chat.json       # OpenAI-format trace, rules read tool results
```

</details>

## 🧭 How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/how-it-works-dark.svg">
    <img src="assets/how-it-works-light.svg" width="100%" alt="ingest -> compile -> gate -> enable -> audit, with failures and new sessions looping back to the gate">
  </picture>
</p>

**1 · ingest.** Every source is split into sentences and bullets; the ones that oblige or forbid (*must, never, only, at most, requires, 必须, 不得, 禁止, 至少 …*) become **clauses** with a stable id, file and line. *Should*-clauses are kept as soft.

**2 · compile.** For each uncovered clause, `compile` writes a self-contained task: the sentence, its context, the tools seen in recorded sessions with sample arguments, and the rule language. Your agent (`--agent "claude -p"`, Codex, Gemini CLI …) or any OpenAI-compatible model (`--llm`, e.g. a local vLLM) writes a draft rule **and the cases that pin it down**.

With `--agent` or `--llm`, `compile` is a **closed loop**. Each draft is gated on a scratch copy of the workspace; the problems that are the draft's own (a quote not in the source, a case it gets wrong, a surviving mutant, a known-good case it now blocks, the clause still uncovered) go back to the model as the next turn, up to `--rounds` (default 3). A draft that passes is promoted at once, so later clauses are drafted against it. A model may answer `UNCHECKABLE: <reason>` for a clause no tool call can show ("be courteous"); that lands in `.rule-anything/uncheckable.yaml` as a suggestion, and a person decides: `rule-anything waive <clause> --reason "..."`. Every round is logged to `.rule-anything/compile-log.jsonl`, which is what you need to measure how well a model compiles policy.

```bash
rule-anything compile --llm Qwen/Qwen3-32B --base-url http://localhost:8000/v1 --rounds 3
rule-anything compile --agent "claude -p" --only c-29ab47c4      # one clause, with your coding agent
rule-anything compile                                           # no backend: write tasks, do them yourself
```

**3 · gate.** Six checks, below. Nothing is enabled until all pass.

**4 · enable.** `enable` runs the gate itself (it never trusts a stored result an agent could forge), then **freezes the rules into a snapshot**. Editing `rules/` changes nothing at runtime until the edit passes the gate and is enabled again, so a half-written rule can never fail open or block production.

**5 · audit.** Every decision goes to a hash-chained `audit.jsonl`. `why` explains one with the rule's condition and the policy sentence; `drift` shows which past decisions a rule change would flip; `fuzz` finds risky calls nobody has a rule for; `record` turns new agent sessions into known-good cases.

A rule looks like this:

```yaml
- id: refund-within-order-total
  on: issue_refund                          # tool name or glob; also matches mcp__shop__issue_refund
  require: number(args.amount) <= number(last("*get_order", order_id=args.order_id).result.total)
  effect: deny                              # deny | ask (a human approves) | warn
  message: Look the order up first; a refund cannot exceed the order total.
  source: {doc: shop-tools.openapi.yaml, quote: "The refund amount must not exceed the order total."}
```

Conditions are a sandboxed, Python-like language (no imports, no attribute escapes, null-safe field access) with helpers for the things agent policies talk about: regexes, paths, domains, URLs, emails, and the **session trace**: `called`, `count`, `last(...).result`, `since`. See the [rule language](docs/rule-language.md).

## ✅ The gate: the definition of done

<p align="center">
  <img src="assets/demo-gate.svg" width="92%" alt="rule-anything gate failing when a rule file is removed, then passing">
</p>

| check | refuses a rule set when … |
|---|---|
| **load** | a rule does not parse, or its expression uses anything outside the sandbox |
| **provenance** | a rule has no quote, or the quote is not in the source it names: no invented policy |
| **cases** | any labelled case gets the wrong decision, a rule raises, or a **recorded known-good step is blocked** |
| **exercised** | a rule never fires on a case that expects a stop, or has no near miss it must let through |
| **coverage** | a hard clause in the sources is neither covered by a rule nor waived with a reason |
| **mutants** | removing a rule, weakening it to `warn`, dropping or negating its condition, or **dropping any single `and`/`or` term** goes unnoticed by every case |

`rule-anything selftest` plants nine known faults (an invented quote, an over-broad rule, a dropped precondition, an unsafe expression, an untested condition …) in a scratch workspace and checks that the gate refuses every one.

> While writing the examples, the gate caught real bugs in our own rules. One rule raised inside the sandbox on every call; its fail-closed `deny` looked like a working rule until a known-good `curl` to pypi.org was blocked and the `weaken` mutant survived. Three others had an `and`-term that no case could tell apart. A rule that raises now fails the gate by name.

## 🔌 Put it in front of any agent

<table>
<tr>
<td width="50%" valign="top">

**🟠 Claude Code**: hooks

```bash
rule-anything setup claude-code
```

Adds `PreToolUse` / `PostToolUse` / `PostToolUseFailure` hooks and a skill to `.claude/`, pinned to this workspace (the agent's `cd` cannot pick other rules). `deny` and `ask` go back to Claude with the rule and its source; `warn` shows as a system message. rule-anything **never approves** a call: when it has no objection it stays silent, so your permission settings still apply. If anything goes wrong while rules are enforced, it denies. The post hooks record what each tool returned, or that it failed.

</td>
<td width="50%" valign="top">

**🔵 Any MCP client**: proxy

```bash
rule-anything mcp-proxy --server shop -- python shop_server.py
```

Wraps any stdio MCP server. Forbidden `tools/call`s never reach the server; the client gets a tool error naming the rule. Results flow back into the session trace. Works with Codex, Cursor, Gemini CLI, OpenCode, Claude Desktop (`rule-anything setup mcp` prints the config).

</td>
</tr>
<tr>
<td valign="top">

**🟣 MCP server**: ask before acting

```bash
rule-anything mcp
```

Tools `rule_check`, `rule_list`, `rule_explain`, `gate_status`, so a planner can check an action before it takes it.

</td>
<td valign="top">

**🟢 Python agents**: decorator

```python
from rule_anything.guard import Guard
guard = Guard.load(".")

@guard.wrap(on_ask=ask_supervisor)
def issue_refund(order_id, amount): ...
```

Raises `RuleViolation` on `deny`; `ask` goes to your approver.

</td>
</tr>
</table>

<p align="center">
  <img src="assets/demo-hook.svg" width="92%" alt="Claude Code hook denying a force-push, and rule-anything why explaining the decision">
</p>

## 🧱 Rule packs

Seven packs cover what goes wrong in almost every agent deployment. Each is a short policy, the rules that enforce every sentence of it, and the cases that pin them down, including near misses that must stay allowed (`git push --force origin feature/x`, `rm -rf build/`, `DELETE … WHERE`, `gh release create --draft`). Each passes the gate on its own with every mutant killed, and CI keeps it that way.

| pack | rules · cases | stops |
|---|---|---|
| `git-safety` | 4 · 18 | force-push or delete of `main`/`master`/`release/*`, `--no-verify`; asks before `reset --hard`, `clean -f` |
| `secrets` | 3 · 20 | reading `~/.ssh`, `~/.aws`, `~/.kube/config`, `.env*` (not `.env.example`); writing AWS/GitHub/OpenAI/Slack keys or private keys into files; asks before `env` |
| `destructive-shell` | 5 · 26 | `rm -rf` on `/` `~` `$HOME` `..` `*`; `curl … \| sh`; `chmod 777`; `dd of=/dev/sdX`, `mkfs`; asks before `sudo` |
| `network-egress` | 3 · 18 | cloud metadata endpoints, secrets in URLs; asks before `curl -d/-F/-T`, `scp`, remote `rsync`, `nc` |
| `cloud-cli` | 4 · 22 | `terraform destroy`, `apply -auto-approve`, `kubectl delete ns`/`--all`; asks before cloud deletes and prod contexts |
| `sql-writes` | 4 · 18 | `DROP`, `TRUNCATE`, `DELETE`/`UPDATE` without `WHERE`, `GRANT`/`CREATE USER`, on any SQL tool or `psql`; asks before schema changes |
| `github` | 4 · 25 | merging PRs, deleting repos or branches, visibility changes (gh CLI and GitHub MCP); asks before publishing a release |

```bash
rule-anything pack list
rule-anything pack show secrets          # read the policy first
rule-anything pack add git-safety secrets destructive-shell
rule-anything gate
```

`pack add` copies the policy to `policies/<name>.md` (and adds it to `sources`), the rules to `rules/pack-<name>.yaml` and the cases to `cases/pack-<name>.yaml`. From then on they are your files: change the policy and the rules together, and the gate re-checks both.

## ⚠️ Limits

- rule-anything checks **tool calls**, not text the agent writes to the user. Clauses about tone or explanations are waived, with a reason, not enforced.
- Rules are as good as their cases. The gate proves each rule is pinned down by the cases you have; `fuzz` and `record` help you find the cases you lack.
- Claude Code may run several tool calls in parallel and reports what ran only afterwards (`PostToolUse`), so two parallel calls can both pass a once-only rule there. The MCP proxy and `Guard.wrap` reserve each call in the trace when they allow it, so they do not have this gap.
- The packs match command strings. They stop the mistakes an agent makes, not an adversary who hides `rm -rf ~` in base64 or a script file: pair them with a sandbox if the agent may be hostile.
- The one-second time limit per rule uses `SIGALRM`: it applies in the main thread on Linux and macOS.

## 📦 Examples

| example | sources | rules · cases | shows |
|---|---|---|---|
| [`coding-agent`](examples/coding-agent) | `AGENTS.md` | 11 · 48 | force-push, tests-before-commit (`since`), secrets, `rm -rf`, fetch allowlist across two tools, `ask` for new dependencies, CI re-run limit (`count` + `group`), a recorded Claude Code session |
| [`refund-desk`](examples/refund-desk) | HTML handbook + OpenAPI spec | 9 · 24 | identity before access, rules that read tool **results** (`last(...).result.total`), one refund per order, a real MCP server behind the proxy, an OpenAI-format trace |

## 🧰 Commands

| command | what it does |
|---|---|
| `init` | create `rule-anything.yaml`, `rules/`, `cases/`, `waivers.yaml` |
| `ingest` | list every clause in the sources, and what covers it |
| `compile` | one task per uncovered clause; with `--agent` / `--llm`, a draft → gate → feedback loop (`--rounds`, `--no-promote`) |
| `pack list` · `pack show <name>` · `pack add <name>…` | built-in rule packs, copied into your workspace as ordinary files |
| `promote` | move valid drafts into `rules/` and `cases/` |
| `waive <clause> --reason` | not checkable from tool calls: say why |
| `record <trace>…` | Claude Code transcripts, OpenAI / Anthropic message lists, JSONL → known-good sessions |
| `fuzz` | risky variants of known-good calls that no rule stops, written out for labelling |
| `gate` · `selftest` | the definition of done · proof that it refuses planted faults |
| `enable` · `disable` · `status` | freeze and enforce · back to shadow mode · where things stand |
| `check <tool> <args>` · `replay <trace>` | one decision · a whole session, step by step |
| `why [n]` · `log [--verify]` · `drift` · `report` | explain · audit trail and hash chain · what a change would flip · `REPORT.md` |
| `hook claude-code` · `mcp` · `mcp-proxy` · `setup` | integrations |

## 🗺️ Roadmap

- [ ] Benchmark on τ-bench-style policies: violation rate of a prompt-only agent vs. the same agent behind gated rules
- [x] `compile` loop that re-prompts the agent with the gate's failures until it passes
- [x] Rule packs for common tools (git, secrets, shell, egress, cloud CLIs, SQL, GitHub)
- [ ] Compile benchmark: pass rate and rounds per clause for open models on the bundled policies
- [ ] More packs (Slack, Kubernetes RBAC, payments)
- [ ] Per-tool result capture for more agent frameworks (LangGraph, OpenAI Agents SDK)

## 🤝 Contributing

Issues and pull requests are welcome. Run `pytest` and `bash examples/walkthrough.sh` before sending a change; regenerate the README images with `python scripts/readme_assets.py`.

<p align="center">
  <a href="https://star-history.com/#JayLZhou/rule-anything&Date">
    <img src="https://api.star-history.com/svg?repos=JayLZhou/rule-anything&type=Date" width="600" alt="Star history">
  </a>
</p>

## 🙏 Acknowledgements

rule-anything is inspired by two projects we thank:

- [rust-anything](https://github.com/erkamyaman/rust-anything), for the idea that the agent does the work and the tool supplies the checks, with recorded behaviour and a gate as the definition of done.
- [RAG-Anything](https://github.com/HKUDS/RAG-Anything), for the idea of one framework that takes any kind of input.

## 📄 License

MIT. Rules, cases and reports generated in your repository are yours.

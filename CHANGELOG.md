# Changelog

## 0.2.0 — 2026-12-03

- `compile` closed loop (`--llm`, `--agent`, `--use-llm`, `--use-agent`): each draft is gated on a scratch copy of the workspace and the draft's own problems go back to the model, up to `--rounds` (default 3). Passing drafts are promoted (`--no-promote` to keep them as drafts); `UNCHECKABLE: <reason>` answers become waiver suggestions in `.rule-anything/uncheckable.yaml`; every round is logged to `.rule-anything/compile-log.jsonl`.
- Rule packs: `pack list`, `pack show`, `pack add` for `git-safety`, `secrets`, `destructive-shell`, `network-egress`, `cloud-cli`, `sql-writes`, `github` (27 rules, 148 cases, each pack 100% mutants killed).
- `ingest` treats approval requirements ("needs a person's approval", "approval is required", 需要…批准/审批) as hard clauses.
- Claude Code: the `PreToolUse` hook is installed with `onFailure: "block"`, so a crashed or timed-out check stops the call (Claude Code ≥ 2.1.295).
- `gate` reports malformed case files as a load problem instead of crashing.

## 0.1.0 — 2026-12-03

First release.

- `ingest`: normative clauses from Markdown, text, HTML, PDF, DOCX, JSON/YAML (OpenAPI, MCP schemas), English and Chinese.
- `compile` / `promote`: one task per uncovered clause for your agent (`--agent`) or an OpenAI-compatible model (`--llm`); drafts stay out of force until promoted and gated.
- Sandboxed, null-safe rule language with session-trace helpers (`called`, `count`, `last(...).result`, `since`).
- `gate`: load, provenance, cases, exercised, coverage, mutants (including per-term mutants); `selftest` plants nine faults.
- `enable` freezes a snapshot; shadow mode until then.
- Integrations: Claude Code hooks + skill, MCP proxy, MCP server, `Guard.wrap`.
- `record` (Claude Code, OpenAI, Anthropic, JSONL traces with tool results), `fuzz`, `replay`, `check`, `why`, `log --verify`, `drift`, `report`.
- Examples: `coding-agent` (AGENTS.md), `refund-desk` (HTML + OpenAPI + MCP server).

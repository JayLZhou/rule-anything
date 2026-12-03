# Changelog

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

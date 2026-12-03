#!/usr/bin/env bash
# The whole rule-anything flow on the coding-agent example, in a scratch copy.
# Runs in CI. Usage: bash examples/walkthrough.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
RA="${RA:-rule-anything}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cp -r "$HERE/coding-agent" "$WORK/repo"
rm -rf "$WORK/repo/.rule-anything"
cd "$WORK/repo"

step() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }

step "1. ingest: the normative clauses in AGENTS.md"
$RA ingest

step "2. take a rule away: the gate refuses (a clause is uncovered, its cases fail)"
mv rules/deploy.yaml "$WORK/deploy.yaml"
if $RA gate; then echo "expected the gate to fail"; exit 1; fi
mv "$WORK/deploy.yaml" rules/deploy.yaml

step "3. compile writes a task per uncovered clause for your agent"
$RA compile

step "4. gate: provenance, cases, exercised, coverage, mutants"
$RA gate

step "5. before enable, the guard only watches (shadow mode)"
$RA check Bash "git push --force origin main" || true
$RA enable
$RA status

step "6. replay a risky session"
$RA replay traces/risky-session.jsonl

step "7. Claude Code hook: commit without tests is denied, after pytest it passes"
ev() { printf '{"session_id":"w","cwd":"%s","hook_event_name":"%s","tool_name":"Bash","tool_input":{"command":"%s"}}' "$PWD" "$1" "$2"; }
ev PreToolUse "git commit -m fix" | $RA hook claude-code; echo
ev PostToolUse "pytest -q" | $RA hook claude-code
ev PreToolUse "git commit -m fix" | $RA hook claude-code; echo "(no output: rule-anything has no objection)"

step "8. audit log: explain the last decision, verify the hash chain"
$RA why 1
$RA log --verify

step "9. fuzz: risky variants of known-good calls that no rule stops"
$RA fuzz --dry-run

step "10. selftest: the gate refuses planted faults"
$RA selftest

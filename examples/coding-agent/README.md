# Example: coding agent (AGENTS.md)

`AGENTS.md` of a small fictional service, compiled into 11 rules (`rules/`) pinned by 48 cases (`cases/`, including a recorded Claude Code session in `cases/recorded/`). One clause ("explain your plan before a big refactor") is waived in `waivers.yaml`: it happens in chat, not in a tool call.

```bash
rule-anything ingest                               # 11 clauses: 10 hard, 1 soft
rule-anything gate && rule-anything enable
rule-anything replay traces/risky-session.jsonl    # 9 calls, 6 stopped
rule-anything fuzz --dry-run                       # what AGENTS.md says nothing about
rule-anything setup claude-code                    # try it live in Claude Code
```

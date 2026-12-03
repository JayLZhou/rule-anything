**English** | [简体中文](rule-language_cn.md)

# Rule language

Rules live in `rules/*.yaml` (a YAML list per file). `rules/drafts/` holds proposals that are not enforced until `rule-anything promote` moves them in and the gate passes.

```yaml
- id: deploy-after-tests                 # unique, kebab-case
  on: Bash                               # tool name, glob, or list: [Edit, MultiEdit], "*issue_refund", "mcp__github__*"
  when: matches(args.command, r"\bmake\s+deploy\b")      # optional: the rule applies only when true
  require: called("Bash", r"\bmake\s+test\b")            # optional: precondition; the rule objects when FALSE
  effect: deny                           # deny | ask | warn
  message: Run `make test` in this session before `make deploy`.
  source: {doc: AGENTS.md, quote: "`make deploy` is allowed only after `make test` has passed in the same session."}
```

**Tool names.** `on: issue_refund` matches `issue_refund`, `mcp__shop__issue_refund` (Claude Code, and `mcp-proxy --server shop`) and `shop.issue_refund`; the trace helpers match the same way.

**Semantics.** A rule *objects* to a call when the tool matches `on`, `when` is true (or absent) and, if `require` is given, `require` is false. The decision is the strongest effect among the rules that object: `deny` > `ask` > `warn` > `allow`. A rule that raises an error at runtime objects with `deny` (fail closed); the gate refuses any rule that raises on a case.

**Effects.** `deny` stops the call and tells the agent why. `ask` needs a human: Claude Code shows its permission prompt, `Guard.wrap` calls your `on_ask`, the MCP proxy (which has nobody to ask) refuses. `warn` lets the call through with a message.

**Source.** `quote` must appear verbatim (whitespace and Markdown markup ignored) in `doc`, which must be one of the configured sources. `clause` (optional) ties the rule to a clause id from `ingest`; without it, the quote is matched against the clause text.

## Expressions

A sandboxed subset of Python: `and or not`, comparisons, `in`, `is None`, arithmetic, literals, lists/tuples, conditional expressions, generator expressions and list comprehensions. No imports, no lambdas, no method calls (only the helpers below can be called), no names that start with `_`, no `%` formatting; `*` repetition is capped, and each rule gets one second per call. Field access is **null-safe**: `args.a.b.c` and `last("x").result.total` are `None` when anything along the way is missing, never an error.

| name | value |
|---|---|
| `tool` | the tool being called |
| `args` | its arguments (`args.command`, `args.file_path`, `args["x"]`) |
| `trace` | earlier calls in this session that were allowed: list of `{tool, args, result}` |
| `ctx` | context passed by the integration (Claude Code: `ctx.cwd`) |

### Text and values

| helper | |
|---|---|
| `matches(text, regex, flags="i")` | regex search, case-insensitive by default (`flags=""` for exact case) |
| `group(text, regex, n=1)` | the n-th capture group of the first match, or `""` |
| `glob(text, pattern)` | shell-style match |
| `lower(x)`, `str`, `int`, `float`, `len`, `min`, `max`, `any`, `all` | as in Python |
| `number(x, default=0)` | `x` as a number, or the first number inside it |
| `words(x)` | number of words |
| `urls(x)`, `emails(x)` | lists found anywhere in a value (dicts and lists are searched as JSON) |
| `domain(url)`, `domain_in(url, "a.com", ...)` | host name; host equal to or under one of the domains (`github.com.evil.example` is not under `github.com`) |
| `path_under(path, root, ...)` | path inside a root after `~` expansion and `..` normalisation |

### The session trace

| helper | |
|---|---|
| `called(tool_glob, regex=None, **args)` | an earlier call matched the tool glob, the regex (searched in its JSON arguments) and the exact argument values: `called("get_order", order_id=args.order_id)` |
| `count(tool_glob, regex=None, **args)` | how many earlier calls matched |
| `last(tool_glob, regex=None, **args)` | the latest match as `{tool, args, result}`, or an empty object |
| `since(tool, regex, then_tool, then_regex=None)` | a `then_tool` call came after the last `tool`/`regex` call |
| `any_arg(regex)` | regex found anywhere in this call's arguments |

`result` is what the tool returned, when the integration knows it: Claude Code `PostToolUse` (`tool_response`; `PostToolUseFailure` records `{failed: true, error}`), the MCP proxy (`structuredContent` or `content`), `Guard.wrap` (the return value), and recorded traces (`tool_result` blocks, OpenAI `role: tool` messages).

Prefer exact arguments (`order_id=args.order_id`) to regexes over ids: `called("get_order", "W-104")` also matches `W-1042`.

## Cases

```yaml
- id: deploy-after-failing-tests
  trace:                                  # calls already made in the session (optional)
    - {tool: Bash, args: {command: make test}, result: {stdout: "1 failed, 41 passed"}}
  call: {tool: Bash, args: {command: make deploy}}
  expect: deny                            # allow | warn | ask | deny | block (= ask or deny) | "?" (unlabelled)
  rules: [deploy-after-tests]             # optional: rules that must be among those that object
```

Recorded sessions (`rule-anything record`) are lists of `steps`; each step becomes a case whose trace is the earlier allowed steps. Steps default to `expect: allow`: a recorded good run is behaviour the rules must not block. Mark a bad step with `expect: deny`.

Every rule needs at least one case it must stop and one near miss (same tool) it must let through, and enough cases that no mutant survives. `rule-anything lang` prints this reference in the terminal.

[English](rule-language.md) | **简体中文**

# 规则语言

规则写在 `rules/*.yaml`（每个文件是一个 YAML 列表）。`rules/drafts/` 放草稿：在 `rule-anything promote` 移入并通过门禁之前不会执行。

```yaml
- id: deploy-after-tests                 # 唯一，kebab-case
  on: Bash                               # 工具名、通配或列表：[Edit, MultiEdit]、"*issue_refund"、"mcp__github__*"
  when: matches(args.command, r"\bmake\s+deploy\b")      # 可选：为真时规则才适用
  require: called("Bash", r"\bmake\s+test\b")            # 可选：前置条件；为假时规则提出异议
  effect: deny                           # deny | ask | warn
  message: Run `make test` in this session before `make deploy`.
  source: {doc: AGENTS.md, quote: "`make deploy` is allowed only after `make test` has passed in the same session."}
```

**工具名。** `on: issue_refund` 同时匹配 `issue_refund`、`mcp__shop__issue_refund`（Claude Code，以及 `mcp-proxy --server shop`）和 `shop.issue_refund`；会话轨迹辅助函数同样如此。

**语义。** 当工具匹配 `on`、`when` 为真（或缺省），且（若给了 `require`）`require` 为假时，规则对该调用提出异议。最终决定取所有异议规则中最强的效果：`deny` > `ask` > `warn` > `allow`。运行时抛异常的规则按 `deny` 处理（fail closed）；门禁会拒绝任何在用例上抛异常的规则。

**效果。** `deny` 阻止调用并告诉 agent 原因。`ask` 需要人：Claude Code 弹出权限确认，`Guard.wrap` 调用你的 `on_ask`，MCP 代理（中途无人可问）直接拒绝。`warn` 放行并附带提示。

**出处。** `quote` 必须逐字（忽略空白和 Markdown 标记）出现在 `doc` 中，且 `doc` 必须是配置的来源之一。`clause`（可选）把规则绑定到 `ingest` 给出的条款 id；不写时用引用文本匹配条款。

## 表达式

Python 的一个沙箱子集：`and or not`、比较、`in`、`is None`、算术、字面量、列表/元组、条件表达式、生成器表达式和列表推导。不能 import、不能 lambda、不能调用方法（只能调用下面的辅助函数）、不能用以 `_` 开头的名字、不能用 `%` 格式化；`*` 重复有上限，每条规则每次调用限时 1 秒。字段访问**空值安全**：`args.a.b.c`、`last("x").result.total` 在中间任何一级缺失时都是 `None`，不会报错。

| 名字 | 值 |
|---|---|
| `tool` | 当前调用的工具 |
| `args` | 它的参数（`args.command`、`args.file_path`、`args["x"]`） |
| `trace` | 本会话中之前被放行的调用：`{tool, args, result}` 列表 |
| `ctx` | 接入方传入的上下文（Claude Code：`ctx.cwd`） |

### 文本与取值

| 辅助函数 | |
|---|---|
| `matches(text, regex, flags="i")` | 正则搜索，默认不区分大小写（`flags=""` 区分） |
| `group(text, regex, n=1)` | 第一个匹配的第 n 个捕获组，没有则为 `""` |
| `glob(text, pattern)` | shell 风格匹配 |
| `lower(x)`、`str`、`int`、`float`、`len`、`min`、`max`、`any`、`all` | 同 Python |
| `number(x, default=0)` | 把 `x` 转成数字，或取其中第一个数字 |
| `words(x)` | 词数 |
| `urls(x)`、`emails(x)` | 在任意值中找到的列表（字典和列表按 JSON 搜索） |
| `domain(url)`、`domain_in(url, "a.com", ...)` | 主机名；主机等于或属于某个域（`github.com.evil.example` 不属于 `github.com`） |
| `path_under(path, root, ...)` | 展开 `~`、规范化 `..` 之后，路径位于某个根目录之下 |

### 会话轨迹

| 辅助函数 | |
|---|---|
| `called(tool_glob, regex=None, **args)` | 之前有调用匹配工具通配、正则（在其 JSON 参数中搜索）和精确参数值：`called("get_order", order_id=args.order_id)` |
| `count(tool_glob, regex=None, **args)` | 匹配的历史调用次数 |
| `last(tool_glob, regex=None, **args)` | 最近一次匹配，形如 `{tool, args, result}`；没有则为空对象 |
| `since(tool, regex, then_tool, then_regex=None)` | 在最后一次 `tool`/`regex` 调用之后出现过 `then_tool` 调用 |
| `any_arg(regex)` | 当前调用的参数中任意位置匹配正则 |

`result` 是工具的返回值（接入方知道时才有）：Claude Code `PostToolUse`（`tool_response`；`PostToolUseFailure` 记为 `{failed: true, error}`）、MCP 代理（`structuredContent` 或 `content`）、`Guard.wrap`（函数返回值）、录制的 trace（`tool_result` 块、OpenAI `role: tool` 消息）。

对 id 优先用精确参数（`order_id=args.order_id`）而不是正则：`called("get_order", "W-104")` 也会匹配 `W-1042`。

## 用例

```yaml
- id: deploy-after-failing-tests
  trace:                                  # 本会话中已经发生的调用（可选）
    - {tool: Bash, args: {command: make test}, result: {stdout: "1 failed, 41 passed"}}
  call: {tool: Bash, args: {command: make deploy}}
  expect: deny                            # allow | warn | ask | deny | block（= ask 或 deny）| "?"（未标注）
  rules: [deploy-after-tests]             # 可选：必须出现在异议规则中的规则
```

录制的会话（`rule-anything record`）是 `steps` 列表；每一步变成一个用例，其 trace 是之前被放行的步骤。步骤默认 `expect: allow`：录制下来的正常运行，规则不能拦。把坏步骤标成 `expect: deny`。

每条规则至少需要一个必须拦下的用例和一个必须放行的擦边用例（同一工具），并且用例要足够多，让所有变异体都被杀死。`rule-anything lang` 在终端打印这份参考。

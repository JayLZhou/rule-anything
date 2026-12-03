<p align="center">
  <img src="assets/hero.svg" width="100%" alt="rule-anything：左边进任意政策，中间是通过门禁的规则，右边是每个工具调用的 allow / deny / ask">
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
  <b>Agent 的规矩都写在文字里。rule-anything 把它们变成可执行的规则，证明规则写对了，再在每一次工具调用前强制执行。</b>
</p>

<p align="center">
  <a href="#-快速开始">快速开始</a> ·
  <a href="#-工作原理">工作原理</a> ·
  <a href="#-门禁完成的定义">门禁</a> ·
  <a href="#-接入任意-agent">接入</a> ·
  <a href="docs/rule-language_cn.md">规则语言</a> ·
  <a href="README.md">English</a>
</p>

---

## 📰 动态

- **2026-12** 📦 7 个内置**规则包**（git、密钥、危险 shell、网络外传、云 CLI、SQL 写操作、GitHub）：27 条规则、148 个用例，变异体 100% 被杀死。`rule-anything pack add git-safety secrets`。
- **2026-12** 🔁 `compile` 变成**闭环**：起草 → 门禁 → 把门禁自己的失败信息回传给模型 → 重来，直到草稿通过或轮数用完。
- **2026-12** 🎉 首个版本：任意来源抽取条款、由你自己的 agent 编译规则、含变异测试的六项门禁、Claude Code hooks、MCP 代理与服务器、哈希链审计日志。

## 🤔 为什么

每个上线 agent 的团队都会把规矩写下来：`AGENTS.md`、`CLAUDE.md`、客服手册、SOP PDF、OpenAPI 里的 `description`。然后 agent **读**这些规矩，大多数时候也会照做。

问题就出在"大多数时候"。提示词不是保证；而手工把文字改写成硬检查，又会引出三个没人答得上的问题：

| | 问题 | rule-anything 的回答 |
|---|---|---|
| 📜 | 这条检查真的是政策说的那句话吗？ | 每条规则都**引用**原句，门禁核对这句话确实出现在来源文件里 |
| 🧪 | 这条检查判得对吗？ | 有标注的**用例**和录制下来的正常会话；**变异测试**证明每个条件都被用例钉住 |
| 🕳️ | 有没有漏掉政策的某一部分？ | 每条 *must / never / only / 必须 / 禁止* 条款都要**被规则覆盖，或写明理由豁免** |

**规则由你的 agent 来写，检查由 rule-anything 提供。** 政策可以来自**任何**格式：Markdown、HTML、PDF、DOCX、OpenAPI/MCP schema、agent 指令文件，中英文都可以。

<p align="center">
  <img src="assets/demo-replay.svg" width="92%" alt="回放一段有风险的 Claude Code 会话：9 次调用拦下 6 次，每次都给出规则和政策原句">
</p>

## 🚀 快速开始

把下面这段贴给你的 coding agent：

```text
用 `pip install git+https://github.com/JayLZhou/rule-anything` 安装 rule-anything，运行
`rule-anything init --source AGENTS.md` 和 `rule-anything compile`，然后完成
.rule-anything/tasks/ 里的任务，直到 `rule-anything gate` 通过。不要运行 `enable`，由我来。
```

或者手动：

```bash
pip install "rule-anything[pdf] @ git+https://github.com/JayLZhou/rule-anything"
cd your-repo
rule-anything init --source AGENTS.md --source docs/policies/   # 任意文件或目录
rule-anything ingest          # 找到的规范性条款，以及哪些已被覆盖
rule-anything pack add git-safety secrets destructive-shell   # 可选：现成的、已过门禁的规则
rule-anything compile --agent "claude -p"     # 或 --llm <模型>，任意 OpenAI 兼容端点
rule-anything gate            # 完成的定义
rule-anything enable          # 冻结通过门禁的规则并开始强制执行
rule-anything setup           # Claude Code hooks + skill，以及给其他 agent 的 MCP 配置
```

> [!TIP]
> 在 `enable` 之前，所有接入方式都运行在 **shadow 模式**：评估并记录每一次调用，但什么都不拦。先用 `rule-anything log` 观察真实流量，再打开。

<details>
<summary><b>试试自带的例子（不需要 LLM）</b></summary>

```bash
git clone https://github.com/JayLZhou/rule-anything && cd rule-anything && pip install -e .
bash examples/walkthrough.sh                     # 完整流程，10 步

cd examples/coding-agent                          # AGENTS.md -> 11 条规则，48 个用例
rule-anything gate && rule-anything enable
rule-anything replay traces/risky-session.jsonl   # 9 次调用，拦下 6 次

cd ../refund-desk                                 # HTML 手册 + OpenAPI -> 9 条规则
rule-anything gate && rule-anything enable
rule-anything replay traces/risky-chat.json       # OpenAI 格式 trace，规则读取工具返回值
```

</details>

## 🧭 工作原理

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/how-it-works-dark.svg">
    <img src="assets/how-it-works-light.svg" width="100%" alt="ingest -> compile -> gate -> enable -> audit，失败和新会话回到门禁">
  </picture>
</p>

**1 · ingest 抽取。** 每个来源被切成句子和列表项；其中带有义务或禁止含义的（*must、never、only、at most、requires、必须、不得、禁止、至少……*）成为**条款**，带稳定 id、文件和行号。*should* 类条款记为软条款。

**2 · compile 编译。** 对每条未覆盖的条款，`compile` 写出一个自包含的任务：原句、上下文、录制会话中出现过的工具及示例参数、规则语言说明。由你的 agent（`--agent "claude -p"`、Codex、Gemini CLI……）或任意 OpenAI 兼容模型（`--llm`，比如本地 vLLM）写出规则草稿，**以及钉住它的用例**。

带 `--agent` 或 `--llm` 时，`compile` 是一个**闭环**。每份草稿都在工作区的临时副本上跑门禁；属于这份草稿自己的问题（引文不在原文里、用例判错、变异体存活、把已知正常的用例拦住了、条款仍未覆盖）作为下一轮对话回传给模型，最多 `--rounds` 轮（默认 3）。通过的草稿立即 promote，后面的条款就在它的基础上起草。对于任何工具调用都看不出来的条款（"保持礼貌"），模型可以回答 `UNCHECKABLE: <理由>`；这只会写进 `.rule-anything/uncheckable.yaml` 作为建议，由人决定是否 `rule-anything waive <clause> --reason "..."`。每一轮都记录在 `.rule-anything/compile-log.jsonl`，用来衡量一个模型把政策编译成规则的能力。

```bash
rule-anything compile --llm Qwen/Qwen3-32B --base-url http://localhost:8000/v1 --rounds 3
rule-anything compile --agent "claude -p" --only c-29ab47c4      # 只编译一条，用你的编程 agent
rule-anything compile                                           # 不指定后端：只写任务，你自己完成
```

**3 · gate 门禁。** 六项检查，见下文。全部通过之前什么都不会启用。

**4 · enable 启用。** `enable` 会自己重跑一遍门禁（不信任 agent 可能伪造的历史结果），然后把规则**冻结为快照**。修改 `rules/` 不会影响运行时，直到修改再次通过门禁并重新启用；写到一半的规则既不会放行危险操作，也不会挡住正常业务。

**5 · audit 审计。** 每个决定都写入哈希链 `audit.jsonl`。`why` 用规则条件和政策原句解释某个决定；`drift` 显示一次规则修改会翻转哪些历史决定；`fuzz` 找出没有规则管的危险调用；`record` 把新的 agent 会话变成"已知正常"的用例。

一条规则长这样：

```yaml
- id: refund-within-order-total
  on: issue_refund                          # 工具名或通配；也匹配 mcp__shop__issue_refund
  require: number(args.amount) <= number(last("*get_order", order_id=args.order_id).result.total)
  effect: deny                              # deny | ask（需人工批准）| warn
  message: Look the order up first; a refund cannot exceed the order total.
  source: {doc: shop-tools.openapi.yaml, quote: "The refund amount must not exceed the order total."}
```

条件是一种沙箱化的类 Python 语言（不能 import、不能借属性逃逸、字段访问空值安全），内置了 agent 政策常用的辅助函数：正则、路径、域名、URL、邮箱，以及**会话轨迹**：`called`、`count`、`last(...).result`、`since`。详见[规则语言](docs/rule-language_cn.md)。

## ✅ 门禁：完成的定义

<p align="center">
  <img src="assets/demo-gate.svg" width="92%" alt="删掉一个规则文件时门禁失败，恢复后通过">
</p>

| 检查 | 在以下情况拒绝规则集 |
|---|---|
| **load** | 规则无法解析，或表达式用了沙箱之外的东西 |
| **provenance** | 规则没有引用原句，或原句不在它声称的来源里：杜绝编造政策 |
| **cases** | 任何标注用例判错、规则抛异常，或者**录制的正常步骤被拦下** |
| **exercised** | 某条规则在期望拦截的用例上从不触发，或者没有必须放行的"擦边"用例 |
| **coverage** | 来源中的某条硬条款既没被规则覆盖，也没写理由豁免 |
| **mutants** | 删除规则、降级为 `warn`、去掉或取反条件、**去掉任意一个 `and`/`or` 子项**，没有任何用例察觉 |

`rule-anything selftest` 会在临时工作区里植入九种已知错误（编造的引用、过宽的规则、丢掉的前置条件、不安全的表达式、未被测试的条件……），检查门禁是否全部拒绝。

> 编写这两个例子时，门禁抓到了我们自己规则里的真 bug。有一条规则在沙箱里每次调用都抛异常；因为异常时默认拒绝（fail-closed），它看起来像在正常工作，直到一个正常的、访问 pypi.org 的 `curl` 被拦下、`weaken` 变异体又存活下来才暴露出来。另外三条规则各有一个 `and` 子项，没有任何用例能区分。现在，抛异常的规则会被门禁点名判失败。

## 🔌 接入任意 agent

<table>
<tr>
<td width="50%" valign="top">

**🟠 Claude Code**：hooks

```bash
rule-anything setup claude-code
```

在 `.claude/` 中加入 `PreToolUse` / `PostToolUse` / `PostToolUseFailure` hooks 和一个 skill，并固定到当前工作区（agent `cd` 到别处也换不了规则）。`deny` 和 `ask` 连同规则与出处返回给 Claude；`warn` 显示为系统消息。rule-anything **从不替你批准**调用：没有异议时保持沉默，你原有的权限设置照常生效。规则已启用时，任何内部出错都按拒绝处理。post hooks 记录每个工具的返回值或失败信息。

</td>
<td width="50%" valign="top">

**🔵 任意 MCP 客户端**：代理

```bash
rule-anything mcp-proxy --server shop -- python shop_server.py
```

包住任意 stdio MCP 服务器。被禁止的 `tools/call` 根本到不了服务器；客户端收到一个写明规则的工具错误。返回值回流进会话轨迹。适用于 Codex、Cursor、Gemini CLI、OpenCode、Claude Desktop（`rule-anything setup mcp` 打印配置）。

</td>
</tr>
<tr>
<td valign="top">

**🟣 MCP 服务器**：行动前先问

```bash
rule-anything mcp
```

提供 `rule_check`、`rule_list`、`rule_explain`、`gate_status`，让规划器在行动前先检查。

</td>
<td valign="top">

**🟢 Python agent**：装饰器

```python
from rule_anything.guard import Guard
guard = Guard.load(".")

@guard.wrap(on_ask=ask_supervisor)
def issue_refund(order_id, amount): ...
```

`deny` 抛出 `RuleViolation`；`ask` 交给你的审批函数。

</td>
</tr>
</table>

<p align="center">
  <img src="assets/demo-hook.svg" width="92%" alt="Claude Code hook 拒绝 force-push，rule-anything why 解释该决定">
</p>

## 🧱 规则包

七个规则包覆盖了几乎所有 agent 部署都会出的问题。每个包是一份简短的政策、执行其中每一句的规则，以及钉住这些规则的用例，包括必须继续放行的近似调用（`git push --force origin feature/x`、`rm -rf build/`、`DELETE … WHERE`、`gh release create --draft`）。每个包单独过门禁，变异体全部被杀死，CI 持续保证这一点。

| 规则包 | 规则 · 用例 | 拦截 |
|---|---|---|
| `git-safety` | 4 · 18 | 强推或删除 `main`/`master`/`release/*`、`--no-verify`；`reset --hard`、`clean -f` 前询问 |
| `secrets` | 3 · 20 | 读取 `~/.ssh`、`~/.aws`、`~/.kube/config`、`.env*`（`.env.example` 除外）；把 AWS/GitHub/OpenAI/Slack 密钥或私钥写进文件；`env` 前询问 |
| `destructive-shell` | 5 · 26 | 对 `/` `~` `$HOME` `..` `*` 执行 `rm -rf`；`curl … \| sh`；`chmod 777`；`dd of=/dev/sdX`、`mkfs`；`sudo` 前询问 |
| `network-egress` | 3 · 18 | 云元数据端点、URL 里带密钥；`curl -d/-F/-T`、`scp`、远程 `rsync`、`nc` 前询问 |
| `cloud-cli` | 4 · 22 | `terraform destroy`、`apply -auto-approve`、`kubectl delete ns`/`--all`；云资源删除和生产环境 context 前询问 |
| `sql-writes` | 4 · 18 | 任意 SQL 工具或 `psql` 上的 `DROP`、`TRUNCATE`、无 `WHERE` 的 `DELETE`/`UPDATE`、`GRANT`/`CREATE USER`；改表结构前询问 |
| `github` | 4 · 25 | 合并 PR、删除仓库或分支、修改可见性（gh CLI 和 GitHub MCP）；发布 release 前询问 |

```bash
rule-anything pack list
rule-anything pack show secrets          # 先读政策
rule-anything pack add git-safety secrets destructive-shell
rule-anything gate
```

`pack add` 把政策复制到 `policies/<name>.md`（并加入 `sources`），规则复制到 `rules/pack-<name>.yaml`，用例复制到 `cases/pack-<name>.yaml`。之后它们就是你自己的文件：政策和规则一起改，门禁会把两者一起重新检查。

## ⚠️ 局限

- rule-anything 检查的是**工具调用**，不是 agent 写给用户的文字。关于语气、解释的条款只能写明理由豁免，无法强制。
- 规则的可靠程度取决于用例。门禁证明的是：现有用例把每条规则都钉住了；`fuzz` 和 `record` 帮你找缺的用例。
- Claude Code 可能并行执行多个工具调用，而且只在执行之后（`PostToolUse`）才告知结果，所以两个并行调用可能同时通过"只能一次"的规则。MCP 代理和 `Guard.wrap` 在放行时就把调用预占进 trace，没有这个缺口。
- 规则包匹配的是命令字符串。它拦得住 agent 犯的错，拦不住把 `rm -rf ~` 藏进 base64 或脚本文件的对手：如果 agent 可能是恶意的，请配合沙箱使用。
- 每条规则 1 秒的时限依赖 `SIGALRM`：只在 Linux / macOS 的主线程生效。

## 📦 例子

| 例子 | 来源 | 规则 · 用例 | 展示 |
|---|---|---|---|
| [`coding-agent`](examples/coding-agent) | `AGENTS.md` | 11 · 48 | force-push、提交前先跑测试（`since`）、密钥、`rm -rf`、跨两个工具的抓取白名单、新依赖需 `ask`、CI 重跑上限（`count` + `group`）、一段录制的 Claude Code 会话 |
| [`refund-desk`](examples/refund-desk) | HTML 手册 + OpenAPI | 9 · 24 | 先验身份再访问、读取工具**返回值**的规则（`last(...).result.total`）、每单只退一次、代理后面接真实 MCP 服务器、OpenAI 格式 trace |

## 🧰 命令

| 命令 | 作用 |
|---|---|
| `init` | 创建 `rule-anything.yaml`、`rules/`、`cases/`、`waivers.yaml` |
| `ingest` | 列出来源中的每条条款及其覆盖情况 |
| `compile` | 每条未覆盖条款一个任务；带 `--agent` / `--llm` 时为 起草 → 门禁 → 反馈 闭环（`--rounds`、`--no-promote`） |
| `pack list` · `pack show <name>` · `pack add <name>…` | 内置规则包，以普通文件复制进你的工作区 |
| `promote` | 把合法的草稿移入 `rules/` 和 `cases/` |
| `waive <clause> --reason` | 无法从工具调用检查：写明原因 |
| `record <trace>…` | Claude Code 记录、OpenAI / Anthropic 消息列表、JSONL → 已知正常会话 |
| `fuzz` | 对正常调用做危险变体，列出没有规则拦截的，供人工标注 |
| `gate` · `selftest` | 完成的定义 · 证明它会拒绝植入的错误 |
| `enable` · `disable` · `status` | 冻结并执行 · 回到 shadow 模式 · 当前状态 |
| `check <tool> <args>` · `replay <trace>` | 单个决定 · 整段会话逐步回放 |
| `why [n]` · `log [--verify]` · `drift` · `report` | 解释 · 审计记录与哈希链 · 修改会翻转什么 · `REPORT.md` |
| `hook claude-code` · `mcp` · `mcp-proxy` · `setup` | 接入 |

## 🗺️ 路线图

- [ ] 在 τ-bench 风格政策上做基准：只靠提示词的 agent 与同一 agent 加上门禁规则后的违规率对比
- [x] `compile` 闭环：把门禁失败信息喂回 agent，直到通过
- [x] 常用工具的规则包（git、密钥、shell、外传、云 CLI、SQL、GitHub）
- [ ] 编译基准：开源模型在内置政策上每条款的通过率与轮数
- [ ] 更多规则包（Slack、Kubernetes RBAC、支付）
- [ ] 为更多 agent 框架（LangGraph、OpenAI Agents SDK）捕获工具返回值

## 🤝 贡献

欢迎 issue 和 PR。提交前请运行 `pytest` 和 `bash examples/walkthrough.sh`；用 `python scripts/readme_assets.py` 重新生成 README 图片。

<p align="center">
  <a href="https://star-history.com/#JayLZhou/rule-anything&Date">
    <img src="https://api.star-history.com/svg?repos=JayLZhou/rule-anything&type=Date" width="600" alt="Star history">
  </a>
</p>

## 🙏 致谢

rule-anything 受到以下两个项目的启发，在此致谢：

- [rust-anything](https://github.com/erkamyaman/rust-anything)：由 agent 完成工作、工具负责检查，以录制的行为和 gate 作为"完成的定义"。
- [RAG-Anything](https://github.com/HKUDS/RAG-Anything)：用一个框架接纳任何类型的输入。

## 📄 许可

MIT。你仓库里生成的规则、用例和报告归你所有。

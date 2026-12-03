# Example: refund desk (HTML handbook + OpenAPI + MCP)

A support agent for a fictional shop. Rules come from two kinds of source: `support-handbook.html` and the `description` fields of `shop-tools.openapi.yaml`. Several rules read what earlier tools **returned** (order total, days since delivery, the verified email).

```bash
rule-anything gate && rule-anything enable
rule-anything replay traces/risky-chat.json       # OpenAI-format trace: 6 calls, 4 stopped
# the real thing: a stdio MCP server behind the proxy
rule-anything mcp-proxy --server shop -- python shop_server.py
```

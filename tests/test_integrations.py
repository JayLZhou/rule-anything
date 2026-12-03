import io
import json
import subprocess
import sys

from rule_anything.gate import run_gate
from rule_anything.integrations import claude_code_hook, mcp_server, setup_claude_code
from rule_anything.project import Project


def hook(d, event, tool, tool_input, response=None):
    ev = {"session_id": "t", "cwd": str(d), "hook_event_name": event, "tool_name": tool, "tool_input": tool_input}
    if response is not None:
        ev["tool_response"] = response
    out = io.StringIO()
    assert claude_code_hook(io.StringIO(json.dumps(ev)), out) == 0
    return json.loads(out.getvalue()) if out.getvalue() else None


def test_claude_code_hook(example):
    d = example("coding-agent")
    p = Project.open(d)
    # shadow: never blocks, but says what it would do
    r = hook(d, "PreToolUse", "Bash", {"command": "git commit -m x"})
    assert "systemMessage" in r and "shadow" in r["systemMessage"]
    run_gate(p)
    p.enable()
    r = hook(d, "PreToolUse", "Bash", {"command": "git commit -m x"})
    assert r["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert hook(d, "PostToolUse", "Bash", {"command": "pytest -q"}, {"stdout": "3 passed"}) is None
    assert hook(d, "PreToolUse", "Bash", {"command": "git commit -m x"}) is None  # no auto-approve
    r = hook(d, "PreToolUse", "Bash", {"command": "pip install httpx"})
    assert r["hookSpecificOutput"]["permissionDecision"] == "ask"
    r = hook(d, "PreToolUse", "Bash", {"command": "git add -A"})
    assert "warning" in r["systemMessage"]


def test_hook_outside_workspace(tmp_path):
    assert hook(tmp_path, "PreToolUse", "Bash", {"command": "rm -rf /"}) is None


def test_setup_merges_settings(example):
    d = example("coding-agent")
    (d / ".claude").mkdir()
    (d / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}))
    setup_claude_code(d)
    setup_claude_code(d)  # idempotent
    s = json.loads((d / ".claude" / "settings.json").read_text())
    assert s["permissions"] == {"allow": ["Bash(ls)"]}
    assert len(s["hooks"]["PreToolUse"]) == 1 and len(s["hooks"]["PostToolUse"]) == 1
    assert (d / ".claude" / "skills" / "rule-anything" / "SKILL.md").exists()


def test_mcp_server(example):
    d = example("refund-desk")
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "rule_check", "arguments": {"tool": "issue_refund", "args": {"order_id": "W", "amount": 900}}}}]
    out = io.StringIO()
    mcp_server(Project.open(d), io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3]
    assert {t["name"] for t in replies[1]["result"]["tools"]} >= {"rule_check", "rule_list"}
    verdict = json.loads(replies[2]["result"]["content"][0]["text"])
    assert verdict["would"] == "deny" and "verify-before-order-access" in verdict["rules"]


def test_mcp_proxy_end_to_end(example):
    d = example("refund-desk")
    p = Project.open(d)
    run_gate(p)
    p.enable()
    proc = subprocess.Popen(
        [sys.executable, "-m", "rule_anything.cli", "mcp-proxy", "--dir", str(d), "--server", "shop", "--session", "t",
         "--", sys.executable, "shop_server.py"],
        cwd=d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

    def rpc(i, method, params):
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())

    def call(i, name, args):
        return rpc(i, "tools/call", {"name": name, "arguments": args})["result"]

    try:
        assert rpc(0, "initialize", {})["result"]["serverInfo"]["name"] == "shop"
        assert call(1, "get_order", {"order_id": "W-1042"})["isError"] is True
        assert not call(2, "verify_identity", {"name": "Dana Reyes", "order_id": "W-1042"}).get("isError")
        assert not call(3, "get_order", {"order_id": "W-1042"}).get("isError")
        r = call(4, "issue_refund", {"order_id": "W-1042", "amount": 120})
        assert r["isError"] and "refund-within-order-total" in r["content"][0]["text"]
        assert not call(5, "issue_refund", {"order_id": "W-1042", "amount": 89.5}).get("isError")
        assert call(6, "issue_refund", {"order_id": "W-1042", "amount": 1})["isError"]
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)

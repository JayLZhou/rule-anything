"""A tiny stdio MCP server for the refund-desk example (fictional shop, canned data).

Run it behind rule-anything:
    rule-anything mcp-proxy --server shop -- python shop_server.py
"""
import json
import sys

CUSTOMERS = {("dana reyes", "W-1042"): "dana@example.com", ("dana reyes", "W-0911"): "dana@example.com"}
ORDERS = {
    "W-1042": {"order_id": "W-1042", "status": "delivered", "total": 89.5, "days_since_delivery": 12},
    "W-0911": {"order_id": "W-0911", "status": "delivered", "total": 89.5, "days_since_delivery": 45},
    "W-1050": {"order_id": "W-1050", "status": "processing", "total": 64.0},
}
REFUNDED = []


def call(name, a):
    if name == "verify_identity":
        email = CUSTOMERS.get((str(a.get("name", "")).lower(), a.get("order_id")))
        return {"verified": bool(email), **({"email": email} if email else {})}
    if name == "get_order":
        return ORDERS.get(a.get("order_id"), {"error": "no such order"})
    if name == "issue_refund":
        REFUNDED.append(a)
        return {"refund_id": f"R-{len(REFUNDED)}", "status": "issued", "amount": a.get("amount")}
    if name == "update_address":
        return {"updated": True}
    if name == "send_email":
        return {"sent": True}
    raise KeyError(name)


TOOLS = [{"name": n, "description": d, "inputSchema": {"type": "object"}} for n, d in [
    ("verify_identity", "Check name + order number"), ("get_order", "Look up an order"),
    ("issue_refund", "Refund an order"), ("update_address", "Change shipping address"),
    ("send_email", "Email the customer")]]

for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    m, p = msg.get("method"), msg.get("params") or {}
    if m == "initialize":
        res = {"protocolVersion": p.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
               "serverInfo": {"name": "shop", "version": "0.1"}}
    elif m == "tools/list":
        res = {"tools": TOOLS}
    elif m == "tools/call":
        out = call(p["name"], p.get("arguments") or {})
        res = {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out}
    else:
        res = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}) + "\n")
    sys.stdout.flush()

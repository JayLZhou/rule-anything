import json

import pytest

from rule_anything.gate import run_gate
from rule_anything.guard import AuditLog, Guard, RuleViolation
from rule_anything.project import Project, ProjectError


def test_shadow_until_enabled(example):
    p = Project.open(example("coding-agent"))
    g = Guard(p)
    d = g.check("Bash", {"command": "git push --force origin main"})
    assert d.decision == "allow" and d.verdict.decision == "deny" and not d.enforced
    p.enable()  # runs the gate itself
    d = Guard(p).check("Bash", {"command": "git push --force origin main"})
    assert d.decision == "deny" and d.enforced


def test_enable_ignores_forged_gate_file(example):
    p = Project.open(example("refund-desk"))
    (p.rules_dir / "refunds.yaml").unlink()  # coverage and cases now fail
    p.state.mkdir(exist_ok=True)
    p.gate_path.write_text(json.dumps({"passed": True, "digest": p.digest()}))  # an agent forges it
    with pytest.raises(ProjectError, match="does not pass"):
        p.enable()
    assert not p.is_enabled()


def test_snapshot_isolates_runtime_from_edits(example):
    p = Project.open(example("coding-agent"))
    run_gate(p)
    p.enable()
    (p.rules_dir / "git.yaml").write_text("[]\n")  # someone deletes the git rules
    assert p.pending_changes()
    d = Guard(p).check("Bash", {"command": "git push --force origin main"})
    assert d.decision == "deny"


def test_session_trace_and_wrap(example):
    p = Project.open(example("refund-desk"))
    run_gate(p)
    p.enable()
    g = Guard(p)

    @g.wrap(session="s")
    def verify_identity(name, order_id):
        return {"verified": True, "email": "dana@example.com"}

    @g.wrap(session="s")
    def get_order(order_id):
        return {"order_id": order_id, "status": "delivered", "total": 89.5, "days_since_delivery": 3}

    @g.wrap(session="s")
    def issue_refund(order_id, amount):
        return {"ok": True}

    with pytest.raises(RuleViolation):
        get_order(order_id="W-1")
    verify_identity(name="Dana", order_id="W-1")
    get_order(order_id="W-1")
    with pytest.raises(RuleViolation, match="refund-within-order-total"):
        issue_refund(order_id="W-1", amount=100)
    assert issue_refund(order_id="W-1", amount=89.5) == {"ok": True}
    with pytest.raises(RuleViolation, match="one-refund-per-order"):
        issue_refund(order_id="W-1", amount=1)


def test_audit_chain_detects_tampering(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    for i in range(3):
        log.append({"tool": "Bash", "args": {"i": i}, "decision": "allow"})
    assert log.verify()[0]
    lines = log.path.read_text().splitlines()
    e = json.loads(lines[1])
    e["decision"] = "deny"
    lines[1] = json.dumps(e)
    log.path.write_text("\n".join(lines) + "\n")
    ok, msg = log.verify()
    assert not ok and "entry 2" in msg

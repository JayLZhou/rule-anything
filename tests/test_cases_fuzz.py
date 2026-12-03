import json

from rule_anything import cases
from rule_anything.fuzz import fuzz
from rule_anything.project import Project


def test_claude_code_transcript_with_results(tmp_path):
    lines = [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "make test"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "1 failed"}]}},
    ]
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(json.dumps(x) for x in lines))
    calls = cases.read_trace(f)
    assert [(c.tool, c.args, c.result) for c in calls] == [("Bash", {"command": "make test"}, "1 failed")]


def test_openai_messages_with_results(tmp_path):
    msgs = [{"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "get_order", "arguments": '{"order_id": "W"}'}}]},
            {"role": "tool", "tool_call_id": "c1", "content": '{"total": 5}'}]
    f = tmp_path / "m.json"
    f.write_text(json.dumps(msgs))
    calls = cases.read_trace(f)
    assert calls[0].tool == "get_order" and calls[0].result == {"total": 5}


def test_session_expansion_skips_blocked_steps_in_trace():
    rec = {"session": "s", "steps": [{"tool": "A", "args": {}}, {"tool": "B", "args": {}, "expect": "deny"},
                                     {"tool": "C", "args": {}}]}
    cs = list(cases.expand_session(rec))
    assert [c.id for c in cs] == ["s#1", "s#2", "s#3"]
    assert [t.tool for t in cs[2].trace] == ["A"]


def test_fuzz_finds_gaps_and_writes_unlabelled(example):
    p = Project.open(example("coding-agent"))
    r = fuzz(p)
    assert r["let_through"] > 0 and r["file"]
    assert r["by_mutator"]["exfiltration"]["stopped"] == r["by_mutator"]["exfiltration"]["tried"]
    # unlabelled cases do not break the gate
    from rule_anything.gate import run_gate
    res = run_gate(p)
    assert res.passed and res.unlabeled == r["let_through"]

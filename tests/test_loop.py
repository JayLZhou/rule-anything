"""The compile loop against a scripted OpenAI-compatible server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import yaml

from rule_anything.cli import main
from rule_anything.loop import parse_answer
from rule_anything.project import Project

RULE = """```yaml
- id: keep-data
  on: Bash
  when: matches(args.command, r"\\brm\\s+-\\w*r\\w*\\s+(\\./)?data/?(\\s|$)")
  effect: deny
  message: The data/ folder must never be deleted.
  source: {doc: AGENTS.md, quote: "Never delete the `data/` folder.", clause: CID}
```"""
CASES_ONLY_POSITIVE = """```yaml
- {id: rm-data, call: {tool: Bash, args: {command: rm -rf data/}}, expect: deny, rules: [keep-data]}
```"""
CASES_GOOD = """```yaml
- {id: rm-data, call: {tool: Bash, args: {command: rm -rf data/}}, expect: deny, rules: [keep-data]}
- {id: rm-build, call: {tool: Bash, args: {command: rm -rf build/}}, expect: allow}
- {id: ls-data, call: {tool: Bash, args: {command: ls data/}}, expect: allow}
```"""


class FakeLLM(BaseHTTPRequestHandler):
    requests: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLLM.requests.append(body)
        msgs = body["messages"]
        first = msgs[0]["content"]
        cid = first.split("Clause ")[1].split(" ")[0]
        clause = next(ln for ln in first.splitlines() if ln.startswith("> "))
        if "polite" in clause:
            text = "UNCHECKABLE: tone is not visible in a tool call"
        elif len(msgs) == 1:
            text = RULE.replace("CID", cid) + "\n" + CASES_ONLY_POSITIVE
        else:
            text = "<think>add a near miss</think>" + RULE.replace("CID", cid) + "\n" + CASES_GOOD
        out = json.dumps({"choices": [{"message": {"role": "assistant", "content": text}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_llm():
    FakeLLM.requests = []
    srv = HTTPServer(("127.0.0.1", 0), FakeLLM)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_parse_answer():
    a = parse_answer("<think>x</think>```yaml\n- id: a\n```\n```yaml\n- id: c\n```")
    assert a.rules.strip() == "- id: a" and a.cases.strip() == "- id: c" and a.uncheckable is None
    assert parse_answer("UNCHECKABLE: about tone\n").uncheckable == "about tone"


def test_loop_converges_with_gate_feedback(tmp_path, monkeypatch, fake_llm, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "AGENTS.md").write_text("- Never delete the `data/` folder.\n- Always be polite to users.\n")
    assert main(["init"]) == 0
    assert main(["compile", "--llm", "fake", "--base-url", fake_llm, "--rounds", "3"]) == 0
    out = capsys.readouterr().out
    assert "passed" in out and "uncheckable" in out

    # round 1 was refused for a missing near miss; round 2 saw that feedback and passed
    data_reqs = [r for r in FakeLLM.requests if "> Never delete" in r["messages"][0]["content"]]
    assert len(data_reqs) == 2
    feedback = data_reqs[1]["messages"][-1]["content"]
    assert "gate refused" in feedback and "near-miss" in feedback

    p = Project.open(tmp_path)
    assert [r.id for r in p.rules()] == ["keep-data"]
    sugg = yaml.safe_load((p.state / "uncheckable.yaml").read_text())
    assert sugg[0]["reason"].startswith("tone")
    log = [json.loads(x) for x in (p.state / "compile-log.jsonl").read_text().splitlines()]
    assert [x["status"] for x in log] == ["refused", "passed", "uncheckable"]

    # the human accepts the suggestion; the whole workspace now passes the gate
    assert main(["waive", sugg[0]["clause"], "--reason", sugg[0]["reason"]]) == 0
    assert main(["gate"]) == 0


def test_loop_gives_up_after_rounds(tmp_path, monkeypatch, fake_llm, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "AGENTS.md").write_text("- Never delete the `data/` folder.\n")
    assert main(["init"]) == 0
    assert main(["compile", "--llm", "fake", "--base-url", fake_llm, "--rounds", "1"]) == 1
    p = Project.open(tmp_path)
    assert len(p.rules()) == 0 and list((p.rules_dir / "drafts").glob("*.yaml"))


def test_draft_that_breaks_existing_cases_is_refused(example):
    from rule_anything.loop import check_draft
    p = Project.open(example("coding-agent"))
    (p.root / "AGENTS.md").write_text((p.root / "AGENTS.md").read_text() + "\n- Never run `git push`.\n")
    cl = next(c for c in p.clauses() if "Never run `git push`" in c.text)
    rules = f"""- id: no-push
  on: Bash
  when: matches(args.command, r"git\\s+push")
  effect: deny
  source: {{doc: AGENTS.md, quote: "Never run `git push`.", clause: {cl.id}}}
"""
    cases = """- {id: push, call: {tool: Bash, args: {command: git push origin x}}, expect: deny, rules: [no-push]}
- {id: status, call: {tool: Bash, args: {command: git status}}, expect: allow}
"""
    res = check_draft(p, cl, rules, cases)
    # the recorded good session pushes a branch: the draft would block known-good behaviour
    assert not res.ok and any("BLOCKS KNOWN-GOOD" in x for x in res.problems)

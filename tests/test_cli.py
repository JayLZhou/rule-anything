import json

from rule_anything.cli import main


def test_cli_flow(example, capsys, monkeypatch):
    d = example("coding-agent")
    monkeypatch.chdir(d)
    assert main(["ingest"]) == 0
    assert main(["gate"]) == 0
    assert main(["enable"]) == 0
    capsys.readouterr()
    assert main(["check", "Bash", "git push --force origin main", "--json"]) == 3
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "deny" and out["rules"] == ["no-force-push-protected"]
    assert main(["check", "Bash", '{"command": "ls"}']) == 0
    assert main(["replay", "traces/risky-session.jsonl"]) == 0
    assert "6 stopped" in capsys.readouterr().out
    assert main(["log", "--verify"]) == 0
    assert main(["why"]) == 0
    assert main(["report"]) == 0 and (d / "REPORT.md").exists()
    assert main(["status"]) == 0
    assert main(["drift"]) == 0


def test_init_and_compile_tasks(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "AGENTS.md").write_text("- Never delete the `data/` folder.\n")
    assert main(["init"]) == 0
    assert main(["compile"]) == 0
    tasks = list((tmp_path / ".rule-anything" / "tasks").glob("*.md"))
    assert len(tasks) == 1 and "Never delete the `data/` folder." in tasks[0].read_text()
    # an agent writes the draft; promote moves it in; gate judges it
    cid = tasks[0].stem
    (tmp_path / "rules" / "drafts" / f"{cid}.yaml").write_text(
        "- id: keep-data\n  on: Bash\n  when: matches(args.command, r'rm\\s+-\\w*r\\w*\\s+(\\./)?data/?')\n  effect: deny\n"
        f"  source: {{doc: AGENTS.md, quote: 'Never delete the `data/` folder.', clause: {cid}}}\n")
    (tmp_path / "cases" / "drafts").mkdir()
    (tmp_path / "cases" / "drafts" / f"{cid}.yaml").write_text(
        "- {id: rm-data, call: {tool: Bash, args: {command: rm -rf data/}}, expect: deny}\n"
        "- {id: rm-build, call: {tool: Bash, args: {command: rm -rf build/}}, expect: allow}\n")
    assert main(["gate"]) == 1  # draft not promoted yet: clause uncovered
    assert main(["promote"]) == 0
    assert main(["gate"]) == 0

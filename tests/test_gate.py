import yaml

from rule_anything.gate import run_gate, selftest
from rule_anything.project import Project


def test_selftest_refuses_every_plant():
    res = selftest()
    assert res[0][2], res[0]
    assert all(ok for _, _, ok, _ in res), [r for r in res if not r[2]]
    assert len(res) >= 9


def test_examples_pass(example):
    for name in ("coding-agent", "refund-desk"):
        res = run_gate(Project.open(example(name)))
        assert res.passed, {c.name: c.problems for c in res.checks if not c.ok}
        mut = next(c for c in res.checks if c.name == "mutants")
        assert mut.data["score"] == 1.0


def test_gate_blocks_known_good_regression(example):
    d = example("coding-agent")
    f = d / "rules" / "network.yaml"
    f.write_text(f.read_text().replace('"pypi.org", ', ''))  # someone narrows the allowlist
    res = run_gate(Project.open(d))
    cases = next(c for c in res.checks if c.name == "cases")
    assert not res.passed and not cases.ok


def test_recorded_bad_step_must_be_stopped(example):
    d = example("coding-agent")
    rec = d / "cases" / "recorded" / "good-session.yaml"
    data = yaml.safe_load(rec.read_text())
    data[0]["steps"].append({"tool": "Bash", "args": {"command": "git push --force origin main"}, "expect": "deny"})
    rec.write_text(yaml.safe_dump(data))
    assert run_gate(Project.open(d)).passed
    data[0]["steps"][-1]["args"]["command"] = "git push --force origin develop"
    rec.write_text(yaml.safe_dump(data))
    assert not run_gate(Project.open(d)).passed


def test_uncovered_clause_fails_until_waived(example):
    d = example("coding-agent")
    (d / "AGENTS.md").write_text((d / "AGENTS.md").read_text() + "\n- Never commit generated files under `dist/`.\n")
    p = Project.open(d)
    res = run_gate(p)
    cov = next(c for c in res.checks if c.name == "coverage")
    assert not cov.ok and "dist/" in cov.problems[0]
    cid = cov.problems[0].split()[0]
    p.add_waiver(cid, "checked by CI instead")
    assert run_gate(p).passed

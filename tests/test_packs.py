"""Every built-in pack passes the gate on its own (every mutant killed), and
``pack add`` installs packs side by side into an existing workspace."""

from __future__ import annotations

import pytest
import yaml

from rule_anything import pack as packs
from rule_anything.cli import main
from rule_anything.gate import run_gate
from rule_anything.project import Project

ALL = [p.name for p in packs.available()]


def _ws(tmp_path, sources="  - AGENTS.md\n"):
    (tmp_path / "AGENTS.md").write_text("# Agent rules\n\nBe kind to reviewers.\n")
    p = Project.init(tmp_path, ["AGENTS.md"])
    return p


def test_packs_exist():
    assert {"git-safety", "secrets", "destructive-shell", "network-egress", "cloud-cli", "sql-writes",
            "github"} <= set(ALL)


@pytest.mark.parametrize("name", ALL)
def test_each_pack_passes_the_gate_alone(tmp_path, name):
    p = _ws(tmp_path)
    packs.add(p, name)
    res = run_gate(Project.open(tmp_path), write=False)
    failed = {c.name: c.problems for c in res.checks if not c.ok}
    assert res.passed, failed
    mut = next(c for c in res.checks if c.name == "mutants")
    assert "(100%)" in mut.summary
    cov = next(c for c in res.checks if c.name == "coverage")
    assert " 0 uncovered" in cov.summary  # every sentence of the pack's policy is enforced


def test_all_packs_together_and_config_kept(tmp_path, capsys):
    p = _ws(tmp_path)
    assert main(["pack", "add", *ALL, "--dir", str(tmp_path)]) == 0
    cfg_text = (tmp_path / "rule-anything.yaml").read_text()
    assert "# anything that states rules" in cfg_text  # comments survive
    cfg = yaml.safe_load(cfg_text)
    assert cfg["sources"][0] == "AGENTS.md"
    assert cfg["sources"][1:] == [f"policies/{n}.md" for n in ALL]
    assert main(["gate", "--dir", str(tmp_path)]) == 0
    assert main(["enable", "--dir", str(tmp_path)]) == 0
    capsys.readouterr()
    main(["check", "Bash", "git push --force origin main", "--dir", str(tmp_path), "--json"])
    out = capsys.readouterr().out
    assert '"deny"' in out


def test_add_refuses_twice_and_clashing_ids(tmp_path):
    p = _ws(tmp_path)
    packs.add(p, "git-safety")
    with pytest.raises(Exception, match="already installed"):
        packs.add(Project.open(tmp_path), "git-safety")
    packs.add(Project.open(tmp_path), "git-safety", force=True)  # overwrite is fine
    assert yaml.safe_load((tmp_path / "rule-anything.yaml").read_text())["sources"].count(
        "policies/git-safety.md") == 1
    # a hand-written rule with a pack's id blocks the install
    (tmp_path / "rules" / "mine.yaml").write_text(yaml.safe_dump([{
        "id": "secrets/read-credentials", "on": "Read", "when": "True", "effect": "deny",
        "source": {"quote": "x"}}]))
    with pytest.raises(Exception, match="already in use"):
        packs.add(Project.open(tmp_path), "secrets")


def test_flow_style_sources_are_rewritten(tmp_path):
    (tmp_path / "AGENTS.md").write_text("Never touch prod.\n")
    (tmp_path / "rule-anything.yaml").write_text("sources: [AGENTS.md]\nrules: rules\ncases: cases\n")
    p = Project.open(tmp_path)
    packs.add(p, "secrets")
    cfg = yaml.safe_load((tmp_path / "rule-anything.yaml").read_text())
    assert cfg["sources"] == ["AGENTS.md", "policies/secrets.md"]
    assert cfg["rules"] == "rules"


def test_unknown_pack(tmp_path, capsys):
    _ws(tmp_path)
    assert main(["pack", "add", "nope", "--dir", str(tmp_path)]) == 1
    assert "available:" in capsys.readouterr().err


def test_pack_list_outside_a_workspace(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["pack", "list"]) == 0
    assert "git-safety" in capsys.readouterr().out

import pytest

from rule_anything.dsl import Call
from rule_anything.rules import Rule, RuleError, RuleSet


def rs(*rules):
    return RuleSet([Rule.from_dict(r) for r in rules])


def test_yaml_on_key(tmp_path):
    f = tmp_path / "r.yaml"
    f.write_text("- id: x\n  on: Bash\n  effect: warn\n  source: {quote: q}\n")
    assert RuleSet.load(f).rules[0].on == ["Bash"]


def test_strongest_effect_wins():
    s = rs({"id": "w", "on": "*", "effect": "warn"}, {"id": "d", "on": "Bash", "effect": "deny"},
           {"id": "a", "on": "Bash", "effect": "ask"})
    v = s.evaluate(Call("Bash", {}))
    assert v.decision == "deny" and set(v.rule_ids) == {"w", "d", "a"}
    assert s.evaluate(Call("Read", {})).decision == "warn"


def test_require_semantics():
    s = rs({"id": "t", "on": "Bash", "when": "matches(args.command, 'commit')", "require": "called('Bash', 'pytest')"})
    assert s.evaluate(Call("Bash", {"command": "git commit"})).decision == "deny"
    assert s.evaluate(Call("Bash", {"command": "git commit"}), [Call("Bash", {"command": "pytest"})]).decision == "allow"
    assert s.evaluate(Call("Bash", {"command": "ls"})).decision == "allow"


def test_broken_rule_fails_closed_and_reports():
    s = rs({"id": "boom", "on": "*", "when": "number(args.x) / 0 > 1"})
    v = s.evaluate(Call("Bash", {"x": 1}))
    assert v.decision == "deny" and v.errors


@pytest.mark.parametrize("bad", [
    {"on": "Bash"},
    {"id": "x", "effect": "allow"},
    {"id": "x", "when": "import os"},
    {"id": "x", "colour": "red"},
])
def test_invalid_rules(bad):
    with pytest.raises(RuleError):
        Rule.from_dict(bad)


def test_duplicate_ids():
    with pytest.raises(RuleError):
        rs({"id": "a"}, {"id": "a"})

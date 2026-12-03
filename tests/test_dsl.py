import pytest

from rule_anything.dsl import Call, Env, RuleExpressionError, compile_expr


def ev(src, tool="Bash", args=None, trace=(), ctx=None):
    return compile_expr(src)(Env(Call(tool, args or {}), list(trace), ctx or {}))


@pytest.mark.parametrize("src", [
    "__import__('os')",
    "args.__class__",
    "(lambda: 1)()",
    "open('/etc/passwd')",
    "args.command.upper()",
    "[x for x in ().__class__.__bases__]",
    "exec('1')",
    "globals()",
])
def test_rejects_escapes(src):
    with pytest.raises(RuleExpressionError):
        compile_expr(src)


def test_null_safe_access():
    assert ev("args.a.b.c is None") is True
    assert ev("last('get_order').result.total is None") is True
    assert ev("number(last('get_order').result.total) == 0") is True
    assert ev("args.items[5] is None", args={"items": [1]}) is True


def test_generator_sees_helpers():
    assert ev("any(not domain_in(u, 'pypi.org') for u in urls(args.command))",
              args={"command": "curl https://evil.example/x https://pypi.org/y"}) is True
    assert ev("any(not domain_in(u, 'pypi.org') for u in urls(args.command))",
              args={"command": "curl https://pypi.org/y"}) is False


def test_trace_helpers():
    tr = [Call("Bash", {"command": "pytest -q"}), Call("Edit", {"file_path": "a.py"}),
          Call("get_order", {"order_id": "W-1042"}, {"total": 10}),
          Call("get_order", {"order_id": "W-104"}, {"total": 99})]
    assert ev("called('Bash', r'pytest')", trace=tr)
    assert ev("since('Bash', r'pytest', 'Edit')", trace=tr)
    assert not ev("since('Bash', r'pytest', 'Write')", trace=tr)
    assert ev("count('get_order') == 2", trace=tr)
    # exact argument match: W-104 must not match W-1042
    assert ev("last('get_order', order_id='W-104').result.total == 99", trace=tr)
    assert ev("count('get_order', order_id='W-104') == 1", trace=tr)


def test_helpers():
    assert ev("path_under(args.p, 'migrations')", args={"p": "migrations/../migrations/0001.py"})
    assert not ev("path_under(args.p, 'migrations')", args={"p": "migrations/../app.py"})
    assert ev("domain_in(args.u, 'github.com')", args={"u": "https://api.github.com/x"})
    assert not ev("domain_in(args.u, 'github.com')", args={"u": "https://github.com.evil.example/"})
    assert ev("group(args.c, r'rerun\\s+(\\d+)') == '9182'", args={"c": "gh run rerun 9182"})
    assert ev("words(args.b) == 3", args={"b": "one two  three"})
    assert ev("emails(args.t) == ['a@b.co']", args={"t": "mail a@b.co now"})

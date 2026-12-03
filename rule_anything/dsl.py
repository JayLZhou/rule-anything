"""A small, safe expression language for rule conditions.

Rules are written by agents and LLMs, so their conditions must never be able to
run arbitrary code. Expressions are parsed with :mod:`ast` and only a whitelist
of node types, names and helper functions is accepted. Anything else is
rejected at load time, before a rule can reach ``gate`` or the runtime.

Inside an expression you can use:

* ``tool``  - the name of the tool being called
* ``args``  - its arguments (dot access: ``args.command``, ``args.path``)
* ``trace`` - the calls already allowed in this session, oldest first
* ``ctx``   - free-form context passed by the integration (user, cwd, ...)
* the helpers in :data:`HELPERS`
"""

from __future__ import annotations

import ast
import fnmatch
import json
import os
import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse


class RuleExpressionError(ValueError):
    """An expression uses something the rule language does not allow."""


class Obj(dict):
    """A dict with attribute access whose missing keys read as ``None``."""

    def __getattr__(self, name: str) -> Any:  # pragma: no cover - trivial
        if name.startswith("__"):
            raise AttributeError(name)
        return wrap(self.get(name))


def wrap(value: Any) -> Any:
    if isinstance(value, Obj):
        return value
    if isinstance(value, dict):
        return Obj(value)
    if isinstance(value, list):
        return [wrap(v) for v in value]
    return value


@dataclass
class Call:
    tool: str
    args: dict = field(default_factory=dict)
    result: Any = None  # what the call returned, when the integration knows it

    def text(self) -> str:
        return json.dumps(self.args, sort_keys=True, ensure_ascii=False, default=str)


@dataclass
class Env:
    call: Call
    trace: list[Call] = field(default_factory=list)
    ctx: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- helpers


def _s(x: Any) -> str:
    if x is None:
        return ""
    if isinstance(x, (dict, list)):
        return json.dumps(x, sort_keys=True, ensure_ascii=False, default=str)
    return str(x)


def matches(value: Any, pattern: str, flags: str = "i") -> bool:
    """Regex search (case-insensitive by default; pass flags='' for exact case)."""
    f = re.IGNORECASE if "i" in flags else 0
    return re.search(pattern, _s(value), f) is not None


def group(value: Any, pattern: str, n: int = 1) -> str:
    """The ``n``-th capture group of the first regex match, or ``""``."""
    m = re.search(pattern, _s(value), re.IGNORECASE)
    return (m.group(n) or "") if m else ""


def glob(value: Any, pattern: str) -> bool:
    return fnmatch.fnmatchcase(_s(value), pattern)


def _norm_path(p: str) -> str:
    # POSIX normpath keeps exactly two leading slashes ("//etc"); the kernel does not
    return re.sub(r"^/+", "/", posixpath.normpath(os.path.expanduser(p)))


def path_under(path: Any, *roots: str) -> bool:
    """True when ``path`` normalises to a location inside one of ``roots``."""
    p = _s(path)
    if not p:
        return False
    p = _norm_path(p)
    for root in roots:
        r = _norm_path(root)
        if p == r or p.startswith(r.rstrip("/") + "/"):
            return True
    return False


def domain(url: Any) -> str:
    # browsers and curl read a backslash as "/": http://evil.example<backslash>@pypi.org goes to evil.example
    u = _s(url).strip().replace("\\", "/")
    if "://" not in u:
        u = "http://" + u
    try:
        return (urlparse(u).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def domain_in(url: Any, *allowed: str) -> bool:
    d = domain(url)
    return any(d == a.lower() or d.endswith("." + a.lower()) for a in allowed)


def urls(value: Any) -> list[str]:
    return re.findall(r"(?:https?|ftp|file)://[^\s'\"<>)]+", _s(value), re.IGNORECASE)


def emails(value: Any) -> list[str]:
    return re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", _s(value))


def number(value: Any, default: float = 0.0) -> float:
    """A number from a value: 12, "12.5", "$1,000", "0x3e8", "about 40 days" -> 40."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    s = _s(value).strip()
    m = re.fullmatch(r"[-+]?0[xX][0-9a-fA-F]+", s)
    if m:
        return float(int(s, 16))
    m = re.search(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s)
    if not m:
        return default
    try:
        return float(m.group().replace(",", ""))
    except ValueError:
        return default


def words(value: Any) -> int:
    """Number of words in a value."""
    return len(_s(value).split())


def lower(value: Any) -> str:
    return _s(value).lower()


def tool_names(tool: str) -> list[str]:
    """A tool's name and its bare form. MCP tools reach rules under several names:
    ``issue_refund`` (direct), ``shop.issue_refund`` (mcp-proxy --server shop) and
    ``mcp__shop__issue_refund`` (Claude Code). A rule for ``issue_refund`` covers all three."""
    names = [tool]
    m = re.fullmatch(r"mcp__[^_].*?__(.+)", tool) or re.fullmatch(r"[\w-]+\.(.+)", tool)
    if m:
        names.append(m.group(1))
    return names


def tool_matches(tool: str, pattern: str) -> bool:
    return any(fnmatch.fnmatchcase(n, pattern) for n in tool_names(tool))


def _mul(a: Any, b: Any) -> Any:
    """``*`` with a size cap, so a rule cannot allocate gigabytes ("x" * 10**10)."""
    for seq, n in ((a, b), (b, a)):
        if isinstance(seq, (str, list, tuple)) and isinstance(n, int) and len(seq) * n > 100_000:
            raise RuleExpressionError("repetition too large")
    return a * b


def _make_trace_helpers(env: Env) -> dict[str, Callable[..., Any]]:
    def _match(c: Call, tool_glob: str, pattern: str | None, where: dict) -> bool:
        if not tool_matches(c.tool, tool_glob):
            return False
        if pattern is not None and re.search(pattern, c.text(), re.IGNORECASE) is None:
            return False
        return all(_s(c.args.get(k)) == _s(v) for k, v in where.items())

    def _hits(tool_glob: str, pattern: str | None, where: dict) -> list[Call]:
        return [c for c in env.trace if _match(c, tool_glob, pattern, where)]

    def called(tool_glob: str = "*", pattern: str | None = None, **where: Any) -> bool:
        """An earlier call matched: tool glob, optional regex over its JSON args, and
        optional exact argument values (``called("get_order", order_id=args.order_id)``)."""
        return bool(_hits(tool_glob, pattern, where))

    def count(tool_glob: str = "*", pattern: str | None = None, **where: Any) -> int:
        return len(_hits(tool_glob, pattern, where))

    def last(tool_glob: str = "*", pattern: str | None = None, **where: Any) -> Any:
        """The latest matching call, or an empty (falsy) object whose fields read as None."""
        hits = _hits(tool_glob, pattern, where)
        return wrap({"tool": hits[-1].tool, "args": hits[-1].args, "result": hits[-1].result}) if hits else Obj()

    def since(tool_glob: str, pattern: str | None, then_glob: str, then_pattern: str | None = None) -> bool:
        """A ``then_glob``/``then_pattern`` call happened after the last ``tool_glob``/``pattern`` call."""
        idx = -1
        for i, c in enumerate(env.trace):
            if _match(c, tool_glob, pattern, {}):
                idx = i
        if idx < 0:
            return False
        return any(_match(c, then_glob, then_pattern, {}) for c in env.trace[idx + 1:])

    def any_arg(pattern: str) -> bool:
        return re.search(pattern, env.call.text(), re.IGNORECASE) is not None

    return {"called": called, "count": count, "last": last, "since": since, "any_arg": any_arg}


HELPERS: dict[str, Callable[..., Any]] = {
    "matches": matches,
    "group": group,
    "glob": glob,
    "path_under": path_under,
    "domain": domain,
    "domain_in": domain_in,
    "urls": urls,
    "emails": emails,
    "number": number,
    "lower": lower,
    "words": words,
    "len": len,
    "any": any,
    "all": all,
    "str": str,
    "int": int,
    "float": float,
    "min": min,
    "max": max,
}
TRACE_HELPERS = ("called", "count", "last", "since", "any_arg")
VARIABLES = ("tool", "args", "trace", "ctx", "True", "False", "None")

_ALLOWED_NODES = (
    ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
    ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
    ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.Is, ast.IsNot, ast.Call, ast.Name, ast.Load, ast.Constant, ast.Attribute,
    ast.Subscript, ast.List, ast.Tuple, ast.IfExp, ast.comprehension,
    ast.GeneratorExp, ast.ListComp, ast.Store, ast.keyword, ast.Slice,
)


def _get(obj: Any, name: Any) -> Any:
    """Null-safe field access: ``a.b`` and ``a["b"]`` read as None when ``a`` lacks ``b``."""
    if isinstance(obj, dict):
        return wrap(obj.get(name))
    if isinstance(obj, (list, tuple, str)) and isinstance(name, int):
        return wrap(obj[name]) if -len(obj) <= name < len(obj) else None
    return None


class _SafeAccess(ast.NodeTransformer):
    """Rewrite ``a.b`` / ``a[k]`` into ``_get(a, "b")`` / ``_get(a, k)``."""

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        self.generic_visit(node)
        return ast.copy_location(
            ast.Call(func=ast.Name("_get", ast.Load()), args=[node.value, ast.Constant(node.attr)], keywords=[]),
            node)

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node.op, ast.Mult):
            return ast.copy_location(
                ast.Call(func=ast.Name("_mul", ast.Load()), args=[node.left, node.right], keywords=[]), node)
        return node

    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node.slice, ast.Slice):
            return node
        return ast.copy_location(
            ast.Call(func=ast.Name("_get", ast.Load()), args=[node.value, node.slice], keywords=[]), node)


@dataclass
class Expr:
    source: str
    code: Any
    names: frozenset

    def __call__(self, env: Env) -> Any:
        scope: dict[str, Any] = dict(HELPERS)
        scope.update(_make_trace_helpers(env))
        scope.update(
            tool=env.call.tool,
            args=wrap(env.call.args),
            trace=[wrap({"tool": c.tool, "args": c.args, "result": c.result}) for c in env.trace],
            ctx=wrap(env.ctx),
        )
        scope["_get"] = _get
        scope["_mul"] = _mul
        scope["__builtins__"] = {}
        # one namespace as globals, so generator expressions see the helpers too
        return eval(self.code, scope)  # noqa: S307 - whitelisted AST


def compile_expr(source: str) -> Expr:
    """Parse ``source`` and reject anything outside the rule language."""
    if not isinstance(source, str) or not source.strip():
        raise RuleExpressionError("empty expression")
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except SyntaxError as e:
        raise RuleExpressionError(f"syntax error: {e.msg}") from None
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.comprehension):
            for t in ast.walk(node.target):
                if isinstance(t, ast.Name):
                    bound.add(t.id)
    names: set[str] = set()
    known = set(HELPERS) | set(TRACE_HELPERS) | set(VARIABLES) | bound
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise RuleExpressionError(f"'{type(node).__name__}' is not allowed in rule expressions")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise RuleExpressionError(f"attribute '{node.attr}' is not allowed")
        if isinstance(node, ast.Name):
            if node.id not in known:
                raise RuleExpressionError(f"unknown name '{node.id}'")
            names.add(node.id)
        if isinstance(node, ast.Call) and not (
            isinstance(node.func, ast.Name) and node.func.id in set(HELPERS) | set(TRACE_HELPERS)
        ):
            raise RuleExpressionError("only helper functions can be called")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise RuleExpressionError(f"name '{node.id}' is not allowed")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) > 2000:
            raise RuleExpressionError("string constant too long")
    tree = ast.fix_missing_locations(_SafeAccess().visit(tree))
    return Expr(source.strip(), compile(tree, "<rule>", "eval"), frozenset(names))

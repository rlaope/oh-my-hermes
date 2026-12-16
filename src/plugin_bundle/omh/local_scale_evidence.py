"""Explain a literal scale factor from a requested fix, without running project code."""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
import re

from .caller_check import _assigned_attributes, _binding_counts, _has_star_import
from .host_observation import PLUGIN_HOST_SENSITIVE_PATTERNS
from .local_deliverable import instruction_lines, safe_hint_path

# Both outputs matter. The reported result must agree with the literal table.
_EXAMPLE = re.compile(
    r"^(?P<fix>(?:please +)?fix +)?(?P<tick>\x60?)(?P<name>[a-z_]\w{0,63})\("
    r"(?P<quote>['\"])(?P<amount>[1-9]\d{0,8})(?P<key>[a-z]{1,8})(?P=quote)\)(?P=tick)"
    r" +in +(?P<mark>\x60?)(?P<path>[\w./-]{1,137}\.py)(?P=mark) +(?:currently +)?"
    r"(?:returns|gives) +(?P<actual>[1-9]\d{0,11}),? +but +(?:it +)?(?:must|should) +return +"
    r"(?P<expected>[1-9]\d{0,11})(?: +\([a-z ]{1,30}\))?(?=$|[.!](?: +|$))",
    re.I | re.ASCII,
)


@dataclass(frozen=True)
class ScaleExample:
    path: str
    name: str
    key: str
    amount: int
    actual: int
    expected: int


def parse_example(text: str) -> ScaleExample | None:
    """Retain one explicit input/output discrepancy, never the whole request."""
    if not isinstance(text, str) or len(text) > 65_536:
        return None
    request = "\n".join(instruction_lines(text))
    if (len(re.findall(r"\b(?:must|should) +return +\d", request, re.I)) != 1
            or re.search(r"\b(?:do +not|don't|never) +(?:fix|change|edit|modify|touch)\b", request, re.I)):
        return None
    for line in request.splitlines():
        m = _EXAMPLE.match(line.strip())
        if not m or not (m["fix"] or re.match(r"[.!] +(?:please +)?fix +(?:it|this|the +bug)\b",
                                              m.string[m.end():], re.I)):
            continue
        path = m["path"].removeprefix("./")
        labels = f"{m['name']} {m['key']}".casefold()
        if (not safe_hint_path(path) or re.search(r"hf_|github_pat_|[a-z0-9]{40}", labels)
                or any(p in labels for p in PLUGIN_HOST_SENSITIVE_PATTERNS)):
            return None
        amount, actual, expected = (int(m[k]) for k in ("amount", "actual", "expected"))
        if actual == expected or actual % amount or expected % amount:
            return None
        return ScaleExample(path, m["name"], m["key"], amount, actual, expected)
    return None


def _suffixes(node: ast.expr) -> set[str]:
    """Recognize an anchored decimal and a finite, literal suffix set. Never compile the pattern."""
    if (not isinstance(node, ast.Call) or ast.unparse(node.func) != "re.compile"
            or node.keywords or len(node.args) != 1 or not isinstance(node.args[0], ast.Constant)
            or not isinstance(pattern := node.args[0].value, str)):
        return set()
    m = re.fullmatch(r"\^\((?:\\d|\[0-9\])\+\)\((?:\[([a-zA-Z]{2,32})\]|"
                     r"([a-zA-Z]{1,8}(?:\|[a-zA-Z]{1,8}){1,31}))\)\$", pattern)
    if not m:
        return set()
    suffixes = list(m[1]) if m[1] else m[2].split("|")
    return set(suffixes) if len(set(suffixes)) == len(suffixes) else set()


def _lookup(fn: ast.FunctionDef) -> tuple[str, str] | None:
    """Bind both captures to the same direct match on the only input."""
    args = fn.args
    if (fn.decorator_list or len(args.args) != 1 or args.posonlyargs or args.kwonlyargs
            or args.vararg or args.kwarg or args.defaults):
        return None
    body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    if len(body) not in (2, 3) or not isinstance(body[-1], ast.Return):
        return None
    arg = args.args[0].arg
    match body[0]:
        case ast.Assign(targets=[ast.Name(id=result)], value=ast.Call(
            func=ast.Attribute(value=ast.Name(id=pattern), attr="match" | "fullmatch"), args=[subject], keywords=[],
        )):
            if ast.unparse(subject) not in (arg, f"{arg}.strip()"):
                return None
        case _:
            return None
    if len(body) == 3:
        guard = body[1]
        if (not isinstance(guard, ast.If) or guard.orelse or len(guard.body) != 1
                or not isinstance(guard.body[0], ast.Raise)
                or ast.unparse(guard.test) not in (f"{result} is None", f"not {result}")):
            return None
    expr = body[-1].value
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Mult):
        for base, factor in ((expr.left, expr.right), (expr.right, expr.left)):
            if (isinstance(factor, ast.Subscript) and isinstance(factor.value, ast.Name)
                    and ast.unparse(base) == f"int({result}.group(1))"
                    and ast.unparse(factor.slice) == f"{result}.group(2)"):
                return pattern, factor.value.id
    return None


def source_hint(example: ScaleExample | None, source: str) -> str:
    """Read only the caller-supplied source for the example's named file."""
    if not example or not isinstance(source, str) or len(source) > 65_536:
        return ""
    try:
        tree = ast.parse(source)
        fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == example.name), None)
        if not fn or not (lookup := _lookup(fn)):
            return ""
        pattern, table = lookup
        counts = _binding_counts(tree)
        if (_has_star_import(tree) or counts.get("int") or any(counts.get(k) != 1 for k in (*lookup, fn.name, "re"))
                or not any(isinstance(n, ast.Import) and any(a.name == "re" and not a.asname for a in n.names)
                           for n in tree.body)):
            return ""
        # Require exactly the assignment and the one direct use of each binding.
        refs = Counter(n.id for n in ast.walk(tree) if isinstance(n, ast.Name))
        if (refs[pattern] != 2 or refs[table] != 2 or ("re", "compile") in _assigned_attributes(tree)
                or refs.keys() & {"exec", "eval", "globals", "setattr", "delattr"}):
            return ""
        values = {n.targets[0].id: n.value for n in tree.body if isinstance(n, ast.Assign)
                  and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)}
        mapping = values.get(table)
        if not isinstance(mapping, ast.Dict) or pattern not in values:
            return ""
        keys = _suffixes(values[pattern])
        if example.key not in keys or len(keys) != len(mapping.keys):
            return ""
        rows = {}
        for key, value in zip(mapping.keys, mapping.values):
            if (not isinstance(key, ast.Constant) or key.value not in keys or key.value in rows
                    or not isinstance(value, ast.Constant) or type(value.value) is not int or value.value <= 0):
                return ""
            rows[key.value] = value
        entry = rows[example.key]
        if entry.value * example.amount != example.actual:
            return ""
    except (SyntaxError, ValueError, RecursionError):
        return ""
    factor = example.expected // example.amount
    return (f"{example.path}:{entry.lineno} scales {example.amount} by {entry.value}. "
            f"Change only the table entry for {example.key!r} from {entry.value} to {factor} "
            f"({example.expected} / {example.amount}). Keep the original multiplication for all keys. "
            "Add the requested regression test and verify another key.")

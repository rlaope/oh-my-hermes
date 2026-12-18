"""Identify the inner call in an explicit request to add a keyword argument."""

from __future__ import annotations

import ast
from itertools import islice
import keyword
import re

from .caller_check import _binding_counts
from .local_deliverable import safe_hint_path

_ID = r"[a-zA-Z_]\w{0,37}"
_PATH = r"`?[\w./-]{1,140}\.py`?"
_VALUE = rf'''{_ID}|-?[0-9]{{1,16}}(?:\.[0-9]{{1,16}})?|'[\w .-]{{0,48}}'|"[\w .-]{{0,48}}"'''
_ADD = re.compile(
    rf"^(?:please +)?(?:in +{_PATH},? +)?(?:add|append) +"
    rf"(?P<quote>`?)(?P<key>{_ID}) *= *(?P<value>{_VALUE})(?P=quote) +to +(?:the +)?"
    rf"(?P<ref>`?)(?P<callee>{_ID}(?:\.{_ID})?)(?P=ref) +call +inside +"
    rf"(?P<fn>`?)(?P<name>{_ID})(?:\(\))?(?P=fn)(?: +only)?(?: +in +{_PATH})?(?=$|[.!](?:\s|$))",
    re.I | re.ASCII,
)
_NON_REQUEST = re.compile(
    r"\b(?:do not|don't|never|avoid|example|without|read[- ]only|dry[- ]run|review|explain|instead of)\b",
    re.I | re.ASCII,
)


def _safe(name: str) -> bool:
    return bool(re.fullmatch(_ID, name, re.ASCII) and not keyword.iskeyword(name) and safe_hint_path(name + ".py"))


def _callee(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return node.value.id + "." + node.attr
    return ""


def nested_call_hint(instruction: str, tree: ast.Module) -> str:
    """Show the inner boundary without copying source expressions or literal data."""
    if len(instruction) > 8192 or instruction.count("=") != 1 or "?" in instruction or "？" in instruction:
        return ""
    match = _ADD.match(instruction)
    if not match:
        # Allow a single file-specific lead sentence before the imperative.
        lead, separator, rest = instruction.partition(". ")
        if (not separator or len(lead) > 320 or _NON_REQUEST.search(lead)
                or not re.search(r"\b[\w-]+\.py\b", lead, re.ASCII)):
            return ""
        match = _ADD.match(rest.lstrip())
        if not match:
            return ""
    name, key, callee, value = match.group("name", "key", "callee", "value")
    if not all(_safe(s) for s in (name, key, *callee.split("."))):
        return ""
    if next(islice(ast.walk(tree), 1024, None), None) is not None or _binding_counts(tree).get(name) != 1:
        return ""
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name), None)
    if not fn or fn.decorator_list:
        return ""
    params = (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)
    if value.isidentifier() and value not in ("True", "False", "None"):
        if not _safe(value) or not any(p.arg == value for p in params):
            return ""

    # Count every matching call, including non-nested ones. Header expressions
    # run outside the function body and cannot establish the requested site.
    calls = []
    for statement in fn.body:
        for node in ast.walk(statement):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.comprehension)):
                return ""
            if isinstance(node, ast.Call):
                calls.append(node)
    targets = [c for c in calls if _callee(c.func) == callee
               or isinstance(c.func, ast.Attribute) and c.func.attr == callee]
    if len(targets) != 1:
        return ""
    inner = targets[0]
    target = _callee(inner.func)
    if not target or not all(_safe(s) for s in target.split(".")):
        return ""
    if any(k.arg in (None, key) for k in inner.keywords) or any(
        isinstance(arg, (ast.Starred, ast.GeneratorExp)) for arg in inner.args
    ):
        return ""
    if not any(_callee(c.func) and (inner in c.args or any(k.value is inner and k.arg for k in c.keywords))
               for c in calls):
        return ""
    # For simple forwarding calls a short concrete boundary is unambiguous.
    # Never include arbitrary expressions, literal data or names from other scopes.
    if (value in ("True", "False", "None") and 1 <= len(inner.args) <= 4 and not inner.keywords
            and all(isinstance(a, ast.Name) and _safe(a.id) and any(p.arg == a.id for p in params)
                    for a in inner.args)):
        args = ", ".join(a.id for a in inner.args)
        return (f"In {name}, change only the inner {target} call from {target}({args}) to "
                f"{target}({args}, {key}={value}). Keep the outer call unchanged.")
    return (f"In {name}, place the {key} keyword inside the inner {target} call "
            "before its closing parenthesis. Keep the outer call unchanged.")

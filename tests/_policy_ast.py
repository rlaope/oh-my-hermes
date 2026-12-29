"""Breadth-first scans for policy checks over declarations, handlers and calls."""

from __future__ import annotations

import ast
import gc
from collections import deque
from collections.abc import Iterator
from threading import active_count


def parse_source(source: str, *, filename: str = "<unknown>") -> ast.Module:
    """Avoid tracing a growing, acyclic syntax tree on every allocation burst.

    Limit the pause to the parser in a single-threaded worker. Keep the
    caller's collection setting, including on a syntax error.
    """
    if not gc.isenabled() or active_count() != 1:
        return ast.parse(source, filename=filename)
    gc.disable()
    try:
        return ast.parse(source, filename=filename)
    finally:
        gc.enable()


def policy_nodes(tree: ast.Module, *, statements_only: bool = False, include_constants: bool = False) -> Iterator[ast.AST]:
    """Keep ast.walk order, optionally retaining literals for spelling checks.

    Expressions cannot contain statements or exception handlers. Checks for
    calls still descend into every expression that can contain another node.
    """
    prune = ast.Name if include_constants else (ast.Name, ast.Constant)
    if statements_only:
        prune = ast.expr
    pending: deque[ast.AST] = deque([tree])
    while pending:
        node = pending.popleft()
        if not node._fields or isinstance(node, prune):
            continue
        for name in node._fields:
            value = getattr(node, name, None)
            if isinstance(value, ast.AST):
                pending.append(value)
            elif isinstance(value, list):
                for child in value:
                    if isinstance(child, ast.AST):
                        pending.append(child)
        yield node

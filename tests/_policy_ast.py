"""Breadth-first scans for policy checks over declarations, handlers and calls."""

from __future__ import annotations

import ast
from collections import deque
from collections.abc import Iterator


def policy_nodes(tree: ast.Module, *, statements_only: bool = False) -> Iterator[ast.AST]:
    """Keep ast.walk order, omitting leaves and the contexts of bare names.

    Expressions cannot contain statements or exception handlers. Checks for
    calls still descend into every expression that can contain another node.
    """
    prune = ast.expr if statements_only else (ast.Name, ast.Constant)
    pending: deque[ast.AST] = deque([tree])
    while pending:
        node = pending.popleft()
        if not node._fields or isinstance(node, prune):
            continue
        pending.extend(ast.iter_child_nodes(node))
        yield node

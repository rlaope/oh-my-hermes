"""Static regression risks when a local edit is meant to add a test.

Compare only the turn's Python snapshots, never import the project or run its tests.
These are reasons to check behavior, not a verdict about observed execution.
"""

from __future__ import annotations

import ast
import builtins
from collections import Counter
from collections.abc import Iterator
import re

from . import consistency_trigger
from .caller_check import _binding_counts, _has_star_import
from .local_deliverable import read_workspace_text, relative_path
from .test_expectation_check import _expectations, _is_test_file

_Function = ast.FunctionDef | ast.AsyncFunctionDef
_MAX_CHARS = 256 * 1024


def _changes(session_id: str, root: str) -> Iterator[tuple[str, ast.Module, ast.Module]]:
    remaining = _MAX_CHARS
    for path, before in sorted(consistency_trigger.turn_snapshots(session_id).items()):
        try:
            name = relative_path(root, path)
            if not re.fullmatch(r"[\w./-]{1,140}\.py", name) or len(before) > 65_536:
                continue
            try:
                after = read_workspace_text(root, name)
            except FileNotFoundError:
                after = ""
            remaining -= len(before) + len(after)
            if remaining < 0:
                return
            if before != after:
                yield name, ast.parse(before), ast.parse(after)
        except (SyntaxError, RecursionError, OSError, ValueError):
            continue


def _functions(tree: ast.Module) -> dict[str, _Function]:
    return {name: entries[0][2] for name, entries in consistency_trigger._definitions(tree).items()
            if len(entries) == 1 and isinstance(entries[0][2], _Function)}


def _removed_factor(before: ast.Module, after: ast.Module) -> tuple[int, int, bool] | None:
    """A multiplication/division by a table lookup became just its other operand."""
    tables = {node.targets[0].id: node.lineno for node in before.body
              if isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Dict)
              and len(node.value.keys) > 1
              and all(isinstance(v, ast.Constant) and type(v.value) in (int, float) for v in node.value.values)}
    if not tables:
        return None
    bindings = _binding_counts(before)
    current = _functions(after)
    for key, old in _functions(before).items():
        new = current.get(key)
        if not new or not isinstance(old.body[-1], ast.Return) or not isinstance(new.body[-1], ast.Return):
            continue
        expr, result = old.body[-1].value, new.body[-1].value
        if not isinstance(expr, ast.BinOp) or not isinstance(expr.op, (ast.Mult, ast.Div, ast.FloorDiv)) or not result:
            continue
        # Do not flag a refactor that moved a lookup into an earlier statement.
        if [ast.dump(n) for n in old.body[:-1]] != [ast.dump(n) for n in new.body[:-1]]:
            continue
        operands = [(expr.left, expr.right)]
        if isinstance(expr.op, ast.Mult):
            operands.append((expr.right, expr.left))
        for base, factor in operands:
            if (isinstance(factor, ast.Subscript) and isinstance(factor.value, ast.Name)
                    and factor.value.id in tables and bindings.get(factor.value.id) == 1
                    and not isinstance(factor.slice, ast.Constant)
                    and ast.dump(base) == ast.dump(result)):
                return result.lineno, tables[factor.value.id], isinstance(expr.op, ast.Mult)
    return None


def _checks(tree: ast.Module) -> Iterator[tuple[str, int]]:
    """Ignore formatting and plain assert messages. Keep duplicate expectations counted."""
    for fn, node, _ in _expectations(tree):
        if fn.startswith("test"):
            yield ast.dump(node.test if isinstance(node, ast.Assert) else node), node.lineno


def _lost_check(before: ast.Module, after: ast.Module) -> int | None:
    retained = Counter(key for key, _ in _checks(after))
    for key, line in _checks(before):
        if not retained[key]:
            return line
        retained[key] -= 1
    # Some tests exercise code using context managers rather than plain assertions.
    current = _functions(after)
    for key, fn in _functions(before).items():
        if fn.name.startswith("test") and key not in current:
            return fn.lineno
    return None


def _dataclasses(tree: ast.Module) -> set[str]:
    """Only simple dataclasses using the generated type-specific equality check."""
    if not any(isinstance(n, ast.ImportFrom) and not n.level and n.module == "dataclasses"
               and any(alias.name == "dataclass" and not alias.asname for alias in n.names) for n in tree.body):
        return set()
    counts = _binding_counts(tree)
    if counts.get("dataclass") != 1 or _has_star_import(tree):
        return set()
    names = set()
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.bases or len(node.decorator_list) != 1:
            continue
        decorator = node.decorator_list[0]
        if isinstance(decorator, ast.Call):
            if any(k.arg in (None, "eq") for k in decorator.keywords):
                continue
            decorator = decorator.func
        if (isinstance(decorator, ast.Name) and decorator.id == "dataclass" and counts.get(node.name) == 1
                and not any(isinstance(n, _Function) and n.name == "__eq__" for n in node.body)):
            names.add(node.name)
    return names


def _result_type(annotation: ast.expr | None) -> str | None:
    if (isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr)
            and isinstance(annotation.right, ast.Constant) and annotation.right.value is None):
        annotation = annotation.left
    return annotation.id if isinstance(annotation, ast.Name) else None


def _copied_result_type(tree: ast.Module, types: set[str], returns: dict[tuple[str, str], str]) -> int | None:
    """An imported function's annotated result is compared to a fresh test-local class."""
    counts = _binding_counts(tree)
    imported = {alias.asname or alias.name: returns.get((n.module, alias.name))
                for n in tree.body if isinstance(n, ast.ImportFrom) and n.module and not n.level
                for alias in n.names if counts.get(alias.asname or alias.name) == 1}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare)
                and len(node.test.ops) == 1 and isinstance(node.test.ops[0], ast.Eq)):
            continue
        left, right = node.test.left, node.test.comparators[0]
        if (isinstance(left, ast.Call) and isinstance(left.func, ast.Name)
                and isinstance(right, ast.Call) and isinstance(right.func, ast.Name)
                and right.func.id in types and right.func.id == imported.get(left.func.id)):
            return node.lineno
    return None


def _missing_constructor(
    tree: ast.Module, before: ast.Module, returns: dict[tuple[str, str], str],
) -> int | None:
    """A new direct call to an imported function's result type has no binding."""
    if _has_star_import(tree):
        return None
    counts = _binding_counts(tree)
    candidates = {returns[n.module, alias.name] for n in tree.body
                  if isinstance(n, ast.ImportFrom) and n.module and not n.level
                  for alias in n.names if (n.module, alias.name) in returns
                  and counts.get(alias.asname or alias.name) == 1}
    candidates.difference_update(counts, vars(builtins))
    if not candidates:
        return None
    previous = {n.func.id for n in ast.walk(before) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    return next((n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id in candidates and n.func.id not in previous), None)


def inspect_regression(
    session_id: str, root: str | None, *, lookup_paths: set[str] | None = None,
) -> tuple[tuple[str, ...], str]:
    """Offer one short, workspace-relative hint for each distinct risk."""
    if not root or root != consistency_trigger.turn_root(session_id):
        return (), ""
    notes: dict[str, str] = {}
    returns: dict[tuple[str, str], str] = {}
    tests = []
    for path, before, after in _changes(session_id, root):
        try:
            if _is_test_file(path, None):
                if line := _lost_check(before, after):
                    notes.setdefault("existing_test_changed", f"An existing test or assertion changed at original "
                                     f"{path}:{line}. Verify the change matches the request. Preserve unrelated cases.")
                tests.append((path, before, after, _dataclasses(after) - _dataclasses(before)))
                continue
            if dropped := _removed_factor(before, after):
                line, table, multiplied = dropped
                if lookup_paths is not None:
                    lookup_paths.add(path)
                rule = ("A multiplier is expected output divided by nonzero input. " if multiplied
                        else "Check the divisor and any rounding. ")
                notes.setdefault("lookup_factor_removed", f"{path}:{line} dropped a scaling lookup. "
                                 f"Keep the original return expression for other inputs. Check the table at "
                                 f"original line {table}. {rule}"
                                 "For an identity conversion the factor is 1. Check the affected entry, add the "
                                 "requested regression test and preserve existing cases.")
            if classes := _dataclasses(after):
                module = path.removeprefix("src/").removesuffix(".py").replace("/", ".")
                counts = _binding_counts(after)
                for fn in after.body:
                    if isinstance(fn, ast.FunctionDef) and counts.get(fn.name) == 1 and not fn.decorator_list:
                        result_type = _result_type(fn.returns)
                        if result_type and result_type in classes:
                            returns[module, fn.name] = result_type
        except RecursionError:
            continue
    for path, before, tree, types in tests:
        if line := _missing_constructor(tree, before, returns):
            notes.setdefault("unbound_test_constructor", f"{path}:{line} calls a result class without a binding. "
                             "Import the class alongside the function under test. Check setup code as well as assertions.")
        if types and (line := _copied_result_type(tree, types, returns)):
            notes["duplicate_test_dataclass"] = (
                f"{path}:{line} compares different dataclass types. Identical fields cannot make them equal. "
                "Read the test file. Remove the test-local class and its decorator. Import the result class "
                "from the same module as the function, or compare fields instead. Keep the test cases."
            )
            break
    return tuple(notes), " ".join(notes.values())

"""Trace unresolved Python imports left by a local turn's module-level rename.

Only a matching function body and signature justify suggesting a replacement.
Follow explicit top-level imports across one additional re-export. Never load
workspace code or include source lines in a note.
"""

from __future__ import annotations

import ast
import re
import sys
import time
from collections import Counter
from collections.abc import Iterator
from itertools import islice

from . import caller_check, consistency_trigger, export_check, impact_check
from .local_deliverable import read_workspace_text, relative_path

_MAX_FILES = 256
_MAX_CHARS = 1_048_576
_MAX_ROWS = 6
_MAX_SECONDS = 0.25
_SAFE_PATH = re.compile(r"[\w./-]{1,160}")


def _rename(before: str, after: str) -> tuple[str, str] | None:
    if before == after:
        return None
    old, new = ast.parse(before), ast.parse(after)
    was, now = export_check._bound_names(old), export_check._bound_names(new)
    if was == now:
        return None

    # Module bindings exclude a same-named method inside an unrelated class.
    def sole(tree: ast.Module, candidates: set[str]) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        matches = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.name in candidates]
        if len(matches) != 1 or matches[0].decorator_list:
            return None
        fn = matches[0]
        rest = ast.Module(body=[n for n in tree.body if n is not fn], type_ignores=[])
        if len(fn.name) > 80 or fn.name in export_check._bound_names(rest):
            return None
        return fn

    left, right = sole(old, was - now), sole(new, now - was)
    if left is None or right is None:
        return None
    previous = left.name
    left.name = right.name
    return (previous, right.name) if ast.dump(left) == ast.dump(right) else None


def _trees(root: str, old: str, deadline: float, paths: set[str]) -> Iterator[tuple[str, ast.Module]]:
    remaining = _MAX_CHARS
    for relative in sorted(paths):
        if time.monotonic() >= deadline or remaining <= 0:
            break
        try:
            if not _SAFE_PATH.fullmatch(relative):
                continue
            text = read_workspace_text(root, relative)
            remaining -= len(text)
            if old in text and "import" in text:
                tree = ast.parse(text)
                if not caller_check._has_star_import(tree):
                    yield relative, tree
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue


def _names(path: str) -> set[str]:
    module = path.removesuffix(".py").removesuffix("/__init__")
    # Resolve only workspace and src-layout modules. No sys.path or installed code.
    return {name.replace("/", ".") for name in (module, module.removeprefix("src/"))
            if name.split("/")[0] not in sys.stdlib_module_names}


def _sites(tree: ast.Module, path: str, source: str, old: str) -> tuple[list[str], bool]:
    """Find broken imports, uses and literal exports. A renamed import keeps its local alias."""
    names = _names(source)
    counts = caller_check._binding_counts(tree)
    modules: set[str] = set()
    rows = []
    exposed = False
    for node in tree.body:
        if isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names if a.name in names)
        elif isinstance(node, ast.ImportFrom):
            kind = impact_check._imports_from(node, path, source, names)
            for alias in node.names:
                if kind == "submodule" and caller_check._names_module(node, alias, path, source, names):
                    modules.add(alias.asname or alias.name)
                elif kind == "module" and alias.name == old:
                    rows.append(f"{path}:{alias.lineno} import")
                    exposed |= not alias.asname and counts.get(old) == 1
    modules = {name for name in modules if counts.get(name.split(".")[0]) == 1}
    if not modules and not exposed:
        return rows, False
    if exposed:
        rows.extend(f"{path}:{line} __all__" for name, line in export_check._all_entries(tree) if name == old)
    assigned = caller_check._assigned_attributes(tree)
    for expr in ast.walk(tree):
        if exposed and isinstance(expr, ast.Name) and expr.id == old and isinstance(expr.ctx, ast.Load):
            rows.append(f"{path}:{expr.lineno} use")
        elif isinstance(expr, ast.Attribute) and expr.attr == old and isinstance(expr.ctx, ast.Load):
            prefix = caller_check._dotted(expr.value)
            if prefix in modules and (prefix, old) not in assigned:
                rows.append(f"{path}:{expr.lineno} attribute")
    return rows, exposed


def _trace(root: str, target: str, old: str, deadline: float) -> list[str]:
    walk = consistency_trigger._walk(root, (".py",), deadline)
    paths = set()
    for path in islice(walk, _MAX_FILES):
        try:
            paths.add(relative_path(root, path))
        except ValueError:
            continue
    owners = Counter(name for path in paths for name in _names(path))
    trees = dict(_trees(root, old, deadline, paths))
    rows: list[str] = []
    sources = [target]
    for source in sources:  # Only the first source contributes re-exports.
        if source not in paths or any(owners[name] > 1 for name in _names(source)):
            continue  # Ambiguous workspace and src layout, or a package shadowing a module.
        for path, tree in trees.items():
            if time.monotonic() >= deadline or len(rows) >= _MAX_ROWS:
                return rows[:_MAX_ROWS]
            if path == source:
                continue
            try:
                locations, exposed = _sites(tree, path, source, old)
            except (export_check._Unknown, RecursionError):
                continue
            rows.extend(locations)
            if source == target and exposed:
                sources.append(path)
    return rows[:_MAX_ROWS]


def inspect_references(session_id: str, root: str | None) -> tuple[tuple[str, ...], str]:
    """Return one bounded, actionable rename finding at the first local stop."""
    if not root or root != consistency_trigger.turn_root(session_id):
        return (), ""
    deadline = time.monotonic() + _MAX_SECONDS
    for path, before in sorted(consistency_trigger.turn_snapshots(session_id).items()):
        if time.monotonic() >= deadline:
            break
        if not before or not path.endswith(".py") or len(before) > 65_536:
            continue
        try:
            target = relative_path(root, path)
            if not _SAFE_PATH.fullmatch(target):
                continue
            change = _rename(before, read_workspace_text(root, target))
            if change:
                old, new = change
                rows = _trace(root, target, old, deadline)
                if rows:
                    reexport = (" For a small re-export file, read the entire file and use write_file if available "
                                "to update the import and __all__ together, preserving the rest of the file."
                                if any(row.endswith(" __all__") for row in rows) else "")
                    return ("stale_python_reference",), (
                        f"Finish the rename from `{old}` to `{new}` in these references: "
                        + ", ".join(rows) + ". Keep explicit aliases and unrelated methods unchanged." + reexport
                    )
        except (OSError, SyntaxError, ValueError, RecursionError, export_check._Unknown,
                consistency_trigger._Budget, consistency_trigger._OutsideLink):
            continue
    return (), ""

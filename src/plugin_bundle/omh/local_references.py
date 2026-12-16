"""Trace Python references before and after a local turn's module-level rename.

Preview only an explicit request. After edits, only a matching function body
and signature justify suggesting a replacement.
Follow explicit top-level imports across one additional re-export. Never load
workspace code or include source lines in a note.
"""

from __future__ import annotations

import ast
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Iterator
from itertools import islice

from . import caller_check, consistency_trigger, export_check, impact_check
from .local_deliverable import read_workspace_text, relative_path, safe_hint_path

_MAX_FILES = 256
_MAX_CHARS = 1_048_576
_MAX_ROWS = 6
_MAX_SECONDS = 0.25
_SAFE_PATH = re.compile(r"[\w./-]{1,160}")


def _sole_function(tree: ast.Module, candidates: set[str]) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    # Module bindings exclude a same-named method inside an unrelated class.
    matches = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name in candidates]
    if len(matches) != 1 or matches[0].decorator_list:
        return None
    fn = matches[0]
    rest = ast.Module(body=[n for n in tree.body if n is not fn], type_ignores=[])
    if len(fn.name) > 80 or fn.name in export_check._bound_names(rest):
        return None
    return fn


def _rename(before: str, after: str) -> tuple[str, str] | None:
    if before == after:
        return None
    old, new = ast.parse(before), ast.parse(after)
    was, now = export_check._bound_names(old), export_check._bound_names(new)
    if was == now:
        return None

    left, right = _sole_function(old, was - now), _sole_function(new, now - was)
    if left is None or right is None:
        return None
    previous = left.name
    left.name = right.name
    return (previous, right.name) if ast.dump(left) == ast.dump(right) else None


def _trees(
    root: str, old: str, new: str, deadline: float, paths: set[str], snapshots: dict[str, str],
) -> Iterator[tuple[str, tuple[ast.Module, ast.Module | None]]]:
    remaining = _MAX_CHARS
    for relative in sorted(paths):
        if time.monotonic() >= deadline or remaining <= 0:
            break
        try:
            if not _SAFE_PATH.fullmatch(relative):
                continue
            text = read_workspace_text(root, relative)
            remaining -= len(text)
            if remaining < 0:
                return
            if "import" not in text:
                continue
            # A corrected facade may no longer contain a single old spelling.
            before = snapshots.get(os.path.join(root, relative), "")
            prior = None
            if (new in text and 0 < len(before) <= min(remaining, 65_536)
                    and old in before and before != text):
                remaining -= len(before)
                prior = caller_check._parse(before)
            if old in text or prior:
                tree = ast.parse(text)
                if not caller_check._has_star_import(tree):
                    yield relative, (tree, prior)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue


def _names(path: str) -> set[str]:
    module = path.removesuffix(".py").removesuffix("/__init__")
    # Resolve only workspace and src-layout modules. No sys.path or installed code.
    return {name.replace("/", ".") for name in (module, module.removeprefix("src/"))
            if name.split("/")[0] not in sys.stdlib_module_names}


def _formerly_imported(tree: ast.Module, path: str, source: str, names: set[str], old: str, new: str) -> bool:
    """Only a unique prior bare import from this same module can justify following the replacement."""
    counts = caller_check._binding_counts(tree)
    return (counts.get(old) == 1 and new not in counts and not caller_check._has_star_import(tree)
            and any(isinstance(node, ast.ImportFrom)
                    and impact_check._imports_from(node, path, source, names) == "module"
                    and any(alias.name == old and not alias.asname for alias in node.names)
                    for node in tree.body))


def _sites(
    tree: ast.Module, prior: ast.Module | None, path: str, source: str, old: str, new: str,
) -> tuple[list[str], bool]:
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
                elif (kind == "module" and alias.name == new and not alias.asname and prior
                      and counts.get(new) == 1 and old not in counts
                      and _formerly_imported(prior, path, source, names, old, new)
                      and old not in export_check._bound_names(tree)):
                    # The import was fixed, but its callers (or __all__) may still use the old name.
                    exposed = True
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


def _trace(
    root: str, target: str, old: str, new: str, deadline: float, snapshots: dict[str, str], *, preview: bool = False,
) -> list[str]:
    walk = consistency_trigger._walk(root, (".py",), deadline)
    paths = set()
    for path in islice(walk, _MAX_FILES):
        try:
            paths.add(relative_path(root, path))
        except ValueError:
            continue
    owners = Counter(name for path in paths for name in _names(path))
    if preview:
        paths = {p for p in paths if safe_hint_path(p)}
    trees = dict(_trees(root, old, new, deadline, paths, snapshots))
    rows: list[str] = []
    sources = [target]
    for source in sources:  # Only the first source contributes re-exports.
        if source not in paths or any(owners[name] > 1 for name in _names(source)):
            continue  # Ambiguous workspace and src layout, or a package shadowing a module.
        for path, (tree, prior) in trees.items():
            if time.monotonic() >= deadline or len(rows) >= _MAX_ROWS:
                return rows[:_MAX_ROWS]
            if path == source:
                continue
            try:
                locations, exposed = _sites(tree, prior, path, source, old, new)
            except (export_check._Unknown, RecursionError):
                continue
            rows.extend(locations)
            if source == target and exposed:
                sources.append(path)
    return rows[:_MAX_ROWS]


def preview_rename(root: str, path: str, source: str, rename: tuple[str, str]) -> str:
    """Suggest sites to inspect from a complete read, without recording any edits."""
    deadline = time.monotonic() + _MAX_SECONDS
    if not safe_hint_path(path) or not path.endswith(".py") or not source or len(source) > 65_536:
        return ""
    old, new = rename
    try:
        tree = ast.parse(source)
        if (new in export_check._bound_names(tree) or not _sole_function(tree, {old})
                or any(isinstance(node, ast.Global) and old in node.names for node in ast.walk(tree))
                or time.monotonic() >= deadline):
            return ""
        rows = _trace(root, path, old, new, deadline, {}, preview=True)
    except (OSError, SyntaxError, ValueError, RecursionError, export_check._Unknown,
            consistency_trigger._Budget, consistency_trigger._OutsideLink):
        return ""
    if not rows:
        return ""
    return ("Before editing, check these references for the rename: " + ", ".join(rows)
            + ". Check imports, bare calls in tests, f-string expressions and __all__ entries. "
            "Keep explicit aliases and unrelated methods unchanged.")


def inspect_references(session_id: str, root: str | None) -> tuple[tuple[str, ...], str]:
    """Return one bounded, actionable rename finding from the turn's snapshots."""
    if not root or root != consistency_trigger.turn_root(session_id):
        return (), ""
    deadline = time.monotonic() + _MAX_SECONDS
    snapshots = consistency_trigger.turn_snapshots(session_id)
    for path, before in sorted(snapshots.items()):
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
                rows = _trace(root, target, old, new, deadline, snapshots)
                if rows:
                    return ("stale_python_reference",), (
                        f"Finish the rename from `{old}` to `{new}` in these references: "
                        + ", ".join(rows) + ". Update both imports and bare calls in consumers, including tests, "
                        "and any stale __all__ entries. Keep explicit aliases and unrelated methods unchanged."
                    )
        except (OSError, SyntaxError, ValueError, RecursionError, export_check._Unknown,
                consistency_trigger._Budget, consistency_trigger._OutsideLink):
            continue
    return (), ""

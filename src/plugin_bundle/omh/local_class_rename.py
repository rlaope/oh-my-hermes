"""Hints for a public Python class rename in two already validated file reads."""

from __future__ import annotations

import ast
import keyword
import re

from .caller_check import _binding_counts, _has_star_import
from .local_deliverable import safe_hint_path

_NAME = r"[a-zA-Z]\w{0,37}"
_RENAME = re.compile(
    rf"(?:^|[.!]\s+)(?:please +)?(?:in +\x60?[\w./-]+\.py\x60?,? +)?"
    rf"rename +(?:the +)?(?:public +)?class +\x60?({_NAME})\x60? +to +\x60?({_NAME})\b\x60?(?![\w-]|\.\w)",
    re.I | re.ASCII,
)


def _requested(instruction: str) -> tuple[str, str] | None:
    match = _RENAME.search(instruction)
    if not match or len(re.findall(r"\brename\b", instruction, re.I)) != 1:
        return None
    old, new = match.groups()
    if old == new or any(keyword.iskeyword(s) or not safe_hint_path(s + ".py") for s in (old, new)):
        return None
    # Each site must be requested together with an action. Its mere mention may
    # just be a constraint on what the model must leave alone.
    rest = instruction[match.end():]
    if re.search(r"\b(?:do not|don't|never|without) +(?:update|change|adjust|modify|touch|edit)\b", rest, re.I):
        return None
    for site in (r"__all__", r"imports?", r"(?:construction|constructor|instantiation|call sites?)"):
        if (not re.search(rf"\b(?:update|change|adjust|modify)\b[^.!?]{{0,80}}\b{site}\b", rest, re.I)
                or re.search(rf"\b(?:keep|preserve|leave|skip|exclude)\b[^.!?]{{0,50}}\b{site}\b", rest, re.I)):
            return None
    return old, new


def _exported(tree: ast.Module, old: str, new: str) -> bool:
    """Require a single literal export list, with no dynamic reads or mutation."""
    if sum(isinstance(n, ast.Name) and n.id == "__all__" for n in ast.walk(tree)) != 1:
        return False
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "__all__"
                and isinstance(node.value, (ast.List, ast.Tuple))):
            items = node.value.elts
            if all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in items):
                names = [item.value for item in items]
                return names.count(old) == 1 and new not in names
    return False


def class_rename_hint(instruction: str, files: dict[str, ast.Module]) -> str:
    """Only advise on one public declaration, direct import and constructor call."""
    if len(files) != 2 or len(instruction) > 8192 or not (names := _requested(instruction)):
        return ""
    old, new = names
    sources = [path for path, tree in files.items() for node in tree.body
               if isinstance(node, ast.ClassDef) and node.name == old]
    if len(sources) != 1:
        return ""
    source = sources[0]
    client = next(path for path in files if path != source)
    if not _exported(files[source], old, new):
        return ""
    for path, tree in files.items():
        counts = _binding_counts(tree)
        if counts.get(old) != 1 or new in counts or _has_star_import(tree):
            return ""
        forbidden = {old, new} if path == source else {new, "__all__"}
        if any(isinstance(n, ast.Name) and n.id in forbidden for n in ast.walk(tree)):
            return ""
    module = source[:-3].replace("/", ".")
    caller = files[client]
    imports = [(n, a) for n in ast.walk(caller) if isinstance(n, ast.ImportFrom)
               for a in n.names if a.name == old]
    if len(imports) != 1:
        return ""
    node, alias = imports[0]
    if node not in caller.body or node.level or node.module != module or alias.asname:
        return ""
    uses = [n for n in ast.walk(caller) if isinstance(n, ast.Name) and n.id == old]
    if len(uses) != 1:
        return ""
    call = next((n for n in ast.walk(caller) if isinstance(n, ast.Call) and n.func is uses[0]), None)
    if call is None:
        return ""
    args = "..." if call.args or call.keywords else ""
    return (
        f"Patch four sites only. In {client} change {old}({args}) to {new}({args}) and update the import. "
        f"In {source} rename the class and its __all__ entry. Preserve other strings and comments."
    )

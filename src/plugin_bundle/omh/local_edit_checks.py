"""Check observed Python diffs against complete reads. Never run source."""

from __future__ import annotations

import ast
import json
import re

from .caller_check import _binding_counts
from .local_linked_edits import _PRESERVE, _protected, _simple_function, _source

_NO_IMPORTS = re.compile(
    r"(?:^|[.!] |, |\bwith )(?:no (?:new )?imports|(?:do not|don['’]t|never) "
    r"(?:(?:add|use) (?:any )?(?:new )?imports|import (?:anything|any modules)))"
    r"(?=[.!](?: |$)|, |$)|\bwithout (?:any )?(?:new )?imports(?=[.!](?: |$)|$)", re.I,
)
_IMPORT_EXCEPTION = re.compile(
    r"\b(?:except|unless|but|apart from|other than|may import|allow imports|imports (?:are )?(?:allowed|permitted))\b",
    re.I,
)
_MUTATORS = {
    "append", "extend", "insert", "sort", "reverse", "pop", "popitem", "clear",
    "remove", "discard", "add", "update", "setdefault",
}


def _after(path: str, lines: list[str], result: dict) -> tuple[ast.Module, set[int]] | None:
    """Replay one hunk only if the path, counts and every preimage line agree."""
    diff = result.get("diff")
    if not isinstance(diff, str) or len(diff) > 16384:
        return None
    rows = diff.splitlines()
    if len(rows) < 4 or not rows[0].startswith("--- a/"):
        return None
    target = rows[0][6:]
    if (".." in target.split("/") or rows[1] != "+++ b/" + target or result.get("files_modified") != [target]
            or result.get("resolved_path", target) != target
            or not (target == path or target.endswith("/" + path))):
        return None
    hunk = re.fullmatch(r"@@ -(\d{1,3})(?:,(\d{1,3}))? \+\1(?:,(\d{1,3}))? @@", rows[2])
    if not hunk or not 1 <= (start := int(hunk[1])) <= len(lines):
        return None
    index = start - 1
    rebuilt = lines[:index]
    added = set()
    for row in rows[3:]:
        if not row or row[0] not in " +-":
            return None
        # Hermes right-pads changed lines for display.
        if row[0] != "+":
            if index >= len(lines) or row[1:].rstrip(" ") != lines[index].rstrip(" "):
                return None
            index += 1
        if row[0] == "+":
            added.add(len(rebuilt) + 1)
            rebuilt.append(row[1:].rstrip(" "))
        elif row[0] == " ":
            rebuilt.append(lines[index - 1])
    if (not added or index != start - 1 + int(hunk[2] or 1)
            or len(rebuilt) != start - 1 + int(hunk[3] or 1)):
        return None
    rebuilt.extend(lines[index:])
    source = "\n".join(rebuilt)
    if len(rebuilt) <= 256 and len(source) <= 8192:
        return ast.parse(source), added
    return None


def _mutates(node: ast.AST, inputs: set[str]) -> bool:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _MUTATORS:
        receiver = node.func.value
    elif isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del)):
        receiver = node.value
    else:
        return False
    return isinstance(receiver, ast.Name) and receiver.id in inputs


def _initializer(stmt: ast.stmt) -> tuple:
    if (isinstance(stmt, ast.Assign) and stmt.lineno == stmt.end_lineno and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and (isinstance(stmt.value, ast.Constant)
                 or isinstance(stmt.value, ast.List) and not stmt.value.elts
                 or isinstance(stmt.value, ast.Dict) and not stmt.value.keys)):
        value = stmt.value.value if isinstance(stmt.value, ast.Constant) else None
        return stmt.targets[0].id, type(stmt.value), type(value), value
    return ()


def _failed(result: dict) -> bool:
    return (result.get("success", True) is not True
            or any(result.get(k) for k in ("error", "is_error", "truncated", "blocked", "approval_required", "_warning")))


def _observations(
    instruction: str, reads: list[tuple[object, dict]], patches: list[tuple[object, dict]],
    *, required_reads: list[str] | None = None,
) -> list[tuple[ast.Module, ast.Module, set[int]]]:
    """Match by requested path, never by completion order. Reject the entire batch on ambiguity."""
    sources = {}
    names = set()
    for args, result in reads:
        content = result.get("content")
        if not isinstance(content, str) or len(content) > 8192 or _failed(result):
            return []
        original = _source(args, result, instruction)
        if not original:
            return []
        path, tree = original
        if path.casefold() in names or _protected(instruction, path):
            return []
        names.add(path.casefold())
        sources[path] = tree, [row.partition("|")[2] for row in content.split("\n")]

    if required_reads is not None and set(required_reads) != sources.keys():
        return []
    pairs = []
    roots = set()
    for args, result in patches:
        if isinstance(args, str) and len(args) <= 16384:
            args = json.loads(args)
        if (not isinstance(args, dict) or not isinstance(path := args.get("path"), str)
                or result.get("success") is not True or _failed(result) or result.get("no_change")
                or "lint" in result and result["lint"] != {"status": "ok", "output": ""}):
            return []
        path = path.removeprefix("./")
        if path not in sources:
            return []
        tree, lines = sources.pop(path)
        observed = _after(path, lines, result)
        if not observed:
            return []
        roots.add(result["files_modified"][0][:-len(path)])
        if len(roots) > 1:
            return []
        pairs.append((tree, *observed))
    return pairs


def _new_import(tree: ast.Module, after: ast.Module, added: set[int]) -> bool:
    """Moving an existing import or mentioning one in a literal is not a new dependency."""
    kinds = (ast.Import, ast.ImportFrom)
    existing = {ast.dump(node) for node in ast.walk(tree) if isinstance(node, kinds)}
    return any(isinstance(node, kinds) and ast.dump(node) not in existing
               and any(i in added for i in range(node.lineno, (node.end_lineno or node.lineno) + 1))
               for node in ast.walk(after))


def patch_risk(
    instruction: str, reads: list[tuple[object, dict]], patches: list[tuple[object, dict]],
    *, targets: list[str] | None = None,
) -> str:
    """Compare only observed changes. A missing diff says nothing about the files on disk."""
    if not 1 <= len(patches) <= len(reads) <= 4 or len(instruction) > 8192:
        return ""
    partial = len(patches) < len(reads)
    if partial and (not targets or len(targets) != len(reads)):
        return ""
    ban = _NO_IMPORTS.search(instruction)
    banned = ban and not _IMPORT_EXCEPTION.search(instruction, ban.end())
    if len(reads) > 1 and not banned and not partial:
        return ""
    try:
        pairs = _observations(instruction, reads, patches, required_reads=targets if partial else None)
        if partial:
            if not pairs:
                return ""
            return ("This diff batch covers only some named files. Check the remaining requirements "
                    "before finishing. Leave correct code unchanged.")
        if banned and any(_new_import(*pair) for pair in pairs):
            return ("The diff introduces an import despite the no-import constraint. "
                    "Remove the new import and use only permitted operations.")
        if len(pairs) != 1:
            return ""
        tree, after, added = pairs[0]
        if len(tree.body) != 1 or len(after.body) != 1:
            return ""
        old, fn = tree.body[0], after.body[0]
        if (not isinstance(old, ast.FunctionDef) or not _simple_function(fn)
                or old.name != fn.name or fn.decorator_list or ast.dump(old.args) != ast.dump(fn.args)):
            return ""
    except (SyntaxError, ValueError, OverflowError, RecursionError):
        return ""
    duplicate = ""
    for left, right in zip(fn.body, fn.body[1:]):
        if (right.lineno == left.lineno + 1 and (left.lineno in added) != (right.lineno in added)
                and (init := _initializer(left)) and init == _initializer(right)):
            duplicate = "The patch repeats an adjacent initialization. Remove the duplicate before finishing."
            break
    params = fn.args.args + fn.args.posonlyargs + fn.args.kwonlyargs
    preserve = _PRESERVE.search(instruction)
    if (preserve and (len(params) == 1 or preserve[2].lower().endswith("s"))
            and ((preserve[1] or "").lower() != "both" or len(params) == 2)):
        counts = _binding_counts(after)
        inputs = {a.arg for a in params if counts.get(a.arg) == 1}
        for stmt in fn.body:
            if any(getattr(n, "lineno", None) in added and _mutates(n, inputs) for n in ast.walk(stmt)):
                return ("The added code may mutate an input. Patch it now to work on a copy or use "
                        "non-mutating access so the caller's inputs stay unchanged."
                        + (" " + duplicate if duplicate else ""))
    return duplicate

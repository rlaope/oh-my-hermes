"""Relate a requested Python edit to its use in a complete batch of reads.

Only already visible, numbered text is examined. No imports of workspace
code, filesystem queries, regex execution or generation of tool arguments.
The output is advice, never a proposal to apply or a verdict of success.
"""

from __future__ import annotations

import ast
import json
import keyword
import re
from typing import NamedTuple

from .caller_check import _binding_counts, _has_star_import
from .local_class_rename import class_rename_hint
from .local_deliverable import safe_hint_path
from .local_nested_call import nested_call_hint

_PRESERVE = re.compile(
    r"(?:^|[.!] |\band )(?:preserve|(?:do not|don['’]t|never) (?:mutate|modify|change)) "
    r"(?:(the|both|all|either) )?(input(?:s| (?:lists?|arrays?|sequences?|dictionar(?:y|ies)|mappings?|sets?))?)"
    r"(?=[.!](?: |$)|$)", re.I,
)
_ID = r"[a-zA-Z_]\w{0,37}"
_BIND = re.compile(
    rf"\b(?:add|append|include) +`?({_ID})`? +(?:to|in) +(?:the +)?(?:existing +)?`?({_ID})`? +import\b",
    re.I | re.ASCII,
)
_MEMBER = re.compile(rf"\b({_ID})\.({_ID})`? +(?:as|to) +a +(?:read-only +)?property\b", re.I | re.ASCII)
_GROUP = re.compile(rf"\b(?:group|capture) +named +['`\"]?({_ID})\b", re.I | re.ASCII)
_RENAME = re.compile(
    rf"\brename +(?:the +)?({_ID}) +(?:enum +)?member +({_ID}) +to +({_ID})\b", re.I | re.ASCII,
)


class Link(NamedTuple):
    hint: str
    expected: tuple[tuple[str, str], tuple[str, str]]


def _identifier(name: str) -> bool:
    return bool(re.fullmatch(_ID, name, re.ASCII) and not keyword.iskeyword(name) and safe_hint_path(name + ".py"))


def _markers(line: str) -> set[str] | None:
    """Recognize complete added statements. Partial syntax is inconclusive."""
    try:
        tree = ast.parse(line)
    except (SyntaxError, ValueError, OverflowError, RecursionError):
        return None
    markers = set()
    callees = {n.func for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and not n.level:
            markers.update(f"from {n.module} import {a.name}" for a in n.names if not a.asname)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            markers.add(n.id)
        if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                and isinstance(n.ctx, ast.Load) and n not in callees):
            markers.add(f"{n.value.id}.{n.attr}")
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name) and len(n.args) == 1
                and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)):
            if n.func.attr == "group":
                markers.add(f"{n.func.value.id}.group({n.args[0].value!r})")
            if n.func.attr == "compile" and n.func.value.id == "re":
                markers.update(re.findall(rf"\(\?P<{_ID}>", n.args[0].value, re.ASCII))
    return markers


def missing_edits(link: Link, patches: list[tuple[object, dict]]) -> list[str]:
    """Compare added lines per requested path, never the model's intended replacement."""
    seen = set()
    for args, result in patches:
        if isinstance(args, str) and len(args) <= 16384:
            try:
                args = json.loads(args)
            except (ValueError, RecursionError):
                return []
        if not isinstance(args, dict) or not isinstance(path := args.get("path"), str):
            return []
        path = path.removeprefix("./")
        lines = result["diff"].splitlines()
        for index, line in enumerate(lines):
            if line.startswith("+") and not line.startswith("+++"):
                if line[1:].strip() == "@property":
                    following = next((s[1:].strip() for s in lines[index + 1:] if not s.startswith("-")), "")
                    if not (definition := re.match(rf"def +({_ID})\s*\(", following, re.ASCII)):
                        return []
                    seen.add((path, "@property on " + definition[1]))
                    continue
                markers = _markers(line[1:].strip())
                if markers is None:
                    return []
                seen.update((path, marker) for marker in markers)
    return [marker for path, marker in link.expected if (path, marker) not in seen]


def _source(args: object, result: dict, instruction: str) -> tuple[str, ast.Module] | None:
    if isinstance(args, str) and len(args) <= 1024:
        args = json.loads(args)
    if not isinstance(args, dict) or args.keys() != {"path"}:
        return None
    path = args["path"]
    if isinstance(path, str):
        path = path.removeprefix("./")
    if not isinstance(path, str) or not safe_hint_path(path) or not path.endswith(".py"):
        return None
    if not re.search(r"(?<![\w./-])" + re.escape(path) + r"(?![\w/-]|\.[\w])", instruction):
        return None
    lines = result["content"].split("\n")
    if (not 1 <= len(lines) <= 256 or result.get("total_lines") != len(lines)
            or result.get("next_offset") is not None or result.get("offset", 1) != 1):
        return None
    if not all(s.startswith(f"{i}|") for i, s in enumerate(lines, 1)):
        return None
    source = "\n".join(line.partition("|")[2] for line in lines)
    size = len(source.encode("utf-8"))
    if result.get("file_size") not in (size, size + 1):
        return None
    tree = ast.parse(source)
    return None if _has_star_import(tree) else (path, tree)


def _binding(files: dict[str, ast.Module], symbol: str, module: str) -> Link | None:
    imports = [(p, node) for p, tree in files.items() for node in tree.body
               if isinstance(node, ast.ImportFrom) and not node.level and node.module == module]
    if len(imports) != 1:
        return None
    path, line = imports[0]
    if len(line.names) > 4 or any(a.asname or not _identifier(a.name) for a in line.names):
        return None
    if line.lineno != line.end_lineno or symbol in _binding_counts(files[path]):
        return None
    original = f"from {module} import " + ", ".join(a.name for a in line.names)
    return Link(
        f"Patch both dependencies now, with no narration. In {path} add {symbol} to `{original}` "
        "and update the use. Use separate exact patches for nonadjacent lines.",
        ((path, f"from {module} import {symbol}"), (path, symbol)),
    )


def _imported(tree: ast.Module, path: str, name: str) -> str | None:
    names = [a.asname or a.name for n in tree.body if isinstance(n, ast.ImportFrom)
             and not n.level and n.module == path[:-3].replace("/", ".") for a in n.names if a.name == name]
    if len(names) == 1 and _binding_counts(tree).get(names[0]) == 1:
        return names[0]
    return None


def _simple_function(fn: ast.stmt) -> bool:
    return isinstance(fn, ast.FunctionDef) and not any(
        isinstance(n, (ast.Lambda, ast.ClassDef, ast.comprehension, ast.FunctionDef, ast.AsyncFunctionDef))
        and n is not fn for n in ast.walk(fn)
    )


def _property(files: dict[str, ast.Module], owner: str, member: str) -> Link | None:
    classes = [(p, c) for p, t in files.items() for c in t.body if isinstance(c, ast.ClassDef) and c.name == owner]
    if len(classes) != 1:
        return None
    path, cls = classes[0]
    if _binding_counts(files[path]).get(owner) != 1:
        return None
    methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == member]
    if len(methods) != 1 or methods[0].decorator_list or ast.unparse(methods[0].args) != "self":
        return None
    sites = []
    for other, tree in files.items():
        alias = _imported(tree, path, owner)
        if not alias or other == path:
            continue
        counts = _binding_counts(tree)
        for fn in tree.body:
            if not isinstance(fn, ast.FunctionDef) or not _simple_function(fn):
                continue
            typed = {a.arg for a in fn.args.args if isinstance(a.annotation, ast.Name) and a.annotation.id == alias}
            nodes = list(ast.walk(fn))
            typed = {name for name in typed if counts.get(name) == 1}
            for n in nodes:
                if (isinstance(n, ast.Call) and not n.args and not n.keywords
                        and isinstance(n.func, ast.Attribute) and n.func.attr == member
                        and isinstance(n.func.value, ast.Name) and n.func.value.id in typed
                        and _identifier(n.func.value.id)):
                    sites.append((other, n.func.value.id + "." + member))
    if len(sites) != 1:
        return None
    caller, ref = sites[0]
    return Link(
        f"Use two exact patches without narration. {caller}: replace just `{ref}()` with `{ref}` "
        f"(no parentheses). {path}: add @property to {owner}.{member}. Keep other receivers unchanged.",
        ((path, "@property on " + member), (caller, ref)),
    )


def _capture(files: dict[str, ast.Module], group: str) -> Link | None:
    # One simple unescaped capture only. Never compile the user's pattern.
    sites = []
    for path, tree in files.items():
        if not any(isinstance(n, ast.Import) and any(a.name == "re" and not a.asname for a in n.names)
                   for n in tree.body):
            continue
        counts = _binding_counts(tree)
        if counts.get("re") != 1:
            continue
        for n in tree.body:
            if (not isinstance(n, ast.Assign) or len(n.targets) != 1 or not isinstance(n.targets[0], ast.Name)
                    or not isinstance(n.value, ast.Call) or n.value.keywords or ast.unparse(n.value.func) != "re.compile"
                    or len(n.value.args) != 1 or not isinstance(n.value.args[0], ast.Constant)):
                continue
            pattern = n.value.args[0].value
            if (not isinstance(pattern, str) or pattern.count("(") != 1 or pattern.count(")") != 1
                    or "(?" in pattern or "\\(" in pattern or "\\)" in pattern
                    or re.search(r"\[[^]]*[()]", pattern) or pattern.index(")") < pattern.index("(")
                    or counts.get(n.targets[0].id) != 1):
                continue
            for other, client in files.items():
                alias = _imported(client, path, n.targets[0].id)
                if not alias or other == path:
                    continue
                for fn in client.body:
                    if not isinstance(fn, ast.FunctionDef) or not _simple_function(fn):
                        continue
                    matches = [a.targets[0].id for a in fn.body if isinstance(a, ast.Assign)
                               and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name)
                               and isinstance(a.value, ast.Call) and isinstance(a.value.func, ast.Attribute)
                               and a.value.func.attr in ("fullmatch", "match", "search")
                               and isinstance(a.value.func.value, ast.Name) and a.value.func.value.id == alias]
                    if len(matches) != 1 or _binding_counts(client).get(matches[0]) != 1:
                        continue
                    for c in ast.walk(fn):
                        if (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                                and c.func.attr == "group" and isinstance(c.func.value, ast.Name)
                                and c.func.value.id == matches[0] and len(c.args) == 1 and not c.keywords
                                and isinstance(c.args[0], ast.Constant) and type(c.args[0].value) is int
                                and c.args[0].value == 1):
                            sites.append((path, other, matches[0]))
    if len(sites) != 1:
        return None
    source, use, receiver = sites[0]
    if not _identifier(receiver):
        return None
    return Link(
        f"Patch both sides now with no narration. In {source} replace only the opening capture parenthesis "
        f"with (?P<{group}> and keep the pattern body exact. In {use} change {receiver}.group(1) "
        f"to {receiver}.group('{group}').",
        ((source, f"(?P<{group}>"), (use, f"{receiver}.group('{group}')")),
    )


def may_link(instruction: str) -> bool:
    """Avoid decoding previous tool responses for ordinary edits."""
    return ".py" in instruction and any(word in instruction for word in ("import", "group(", "@property"))


def _member_rename(instruction: str, reads: list[tuple[object, dict]], match: re.Match[str]) -> str:
    """Count qualified uses reached by one direct import, including aliases."""
    owner, old, new = match.groups()
    if (len(reads) != 2 or not all(_identifier(s) for s in match.groups()) or old == new
            or len(_RENAME.findall(instruction)) != 1
            or not re.search(r"\b(?:all|both) +(?:references|uses|occurrences)\b", instruction, re.I)):
        return ""
    pairs = [_source(args, result, instruction) for args, result in reads]
    if not all(pairs):
        return ""
    for i, (path, tree) in enumerate(pairs):
        counts = _binding_counts(tree)
        if counts.get(owner) != 1 or counts.get(old) != 1 or new in counts:
            continue
        if not any(isinstance(cls, ast.ClassDef) and cls.name == owner
                   and any(isinstance(n, ast.Assign) and len(n.targets) == 1
                           and isinstance(n.targets[0], ast.Name) and n.targets[0].id == old for n in cls.body)
                   for cls in tree.body):
            continue
        client, module = pairs[1 - i]
        alias = _imported(module, path, owner)
        if path == client or not alias or not _identifier(alias):
            continue
        refs = [a for a in ast.walk(module) if isinstance(a, ast.Attribute) and a.attr == old
                and isinstance(a.value, ast.Name) and a.value.id == alias and isinstance(a.ctx, ast.Load)]
        if not refs or len(refs) > 16 or _protected(instruction, path) or _protected(instruction, client):
            continue
        hint = (f"Patch {path}: rename just the member {old} to {new}. In {client} update all "
                f"{len(refs)} references from {alias}.{old} to {alias}.{new}. Preserve strings and comments.")
        # A broad replacement would also edit comments or larger expressions
        # containing this spelling. Only suggest it when every hit is a use.
        text = reads[1 - i][1]["content"]
        if (len(refs) > 1 and text.count(alias + "." + old) == len(refs)
                and not re.search(r"\b(?:except|exclude|skip|avoid|never|without|replace_all)\b", instruction, re.I)
                and all(a.end_col_offset - a.col_offset == len(alias + "." + old)
                        and a.lineno == a.end_lineno for a in refs)):
            hint += f" Use replace_all=true for {alias}.{old}."
        return hint
    return ""


def nested_scope(instruction: str, reads: list[tuple[object, dict]]) -> str:
    if len(reads) != 1 or "=" not in instruction or "call" not in instruction:
        return ""
    try:
        pair = _source(*reads[0], instruction)
        if pair and not _protected(instruction, pair[0]):
            return nested_call_hint(instruction, pair[1])
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return ""
    return ""


def _outer_key(instruction: str, reads: list[tuple[object, dict]]) -> str:
    """A quoted mapping key and a variable with the same name are different edit sites."""
    if len(reads) != 2 or "subscript" not in instruction:
        return ""
    match = re.search(rf"""\btop[- ]level\b.{{0,30}}\bkey +['"]({_ID})['"] +to +['"]({_ID})['"]""",
                      instruction, re.I | re.ASCII)
    if not match or match[1] == match[2] or not all(_identifier(s) for s in match.groups()) or not re.search(
            r"\b(?:keep|preserve|leave) +[^.!]{0,40}\bnested\b", instruction, re.I):
        return ""
    old, new = match.groups()
    keys, uses = [], []
    for args, result in reads:
        source = _source(args, result, instruction)
        if not source or _protected(instruction, source[0]):
            return ""
        path, tree = source
        for n in ast.walk(tree):
            if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict):
                for k in n.value.keys:
                    if isinstance(k, ast.Constant) and k.value == new:
                        return ""
                    if isinstance(k, ast.Constant) and k.value == old:
                        keys.append(path)
            if (isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load) and isinstance(n.value, ast.Name)
                    and isinstance(n.slice, ast.Constant) and n.slice.value == old and _identifier(n.value.id)):
                uses.append((path, n.value.id))
    if len(keys) != 1 or len(uses) != 1 or keys[0] == uses[0][0]:
        return ""
    client, receiver = uses[0]
    return (f"In {keys[0]} change only the quoted outer key '{old}': to '{new}': in the return dict. "
            f"In {client} replace {receiver}['{old}'] with {receiver}['{new}']. "
            "Keep parameters, variables, values and nested keys unchanged.")


def single_repair_target(instruction: str, reads: list[tuple[object, dict]], target: re.Match[str]) -> bool:
    """Match one complete, small function to the requested path, name and parameters."""
    if len(reads) != 1 or instruction.count(".py") != 1:
        return False
    args, result = reads[0]
    if (type(lines := result.get("total_lines")) is not int or lines > 24
            or type(size := result.get("file_size")) is not int or size > 1024 or "#" in result["content"]):
        return False
    try:
        source = _source(args, result, instruction)
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return False
    if not source:
        return False
    path, tree = source
    if (path != target["path"].removeprefix("./") or len(tree.body) != 1
            or not isinstance(fn := tree.body[0], ast.FunctionDef) or fn.name != target["name"]
            or fn.decorator_list or ast.get_docstring(fn) is not None or not _identifier(fn.name)
            or _protected(instruction, path) or _protected(instruction, fn.name)
            or fn.args.posonlyargs or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg
            or [a.arg for a in fn.args.args] != target["params"].replace(" ", "").split(",")):
        return False
    return not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef))
                   and n is not fn for n in ast.walk(fn))


def _variable_step(loop: ast.While) -> bool:
    """A guard variable advances by a computed step, possibly with a protective bound."""
    if not isinstance(loop.test, ast.Compare):
        return False
    guards = {n.id for n in (loop.test.left, *loop.test.comparators) if isinstance(n, ast.Name)}
    for stmt in loop.body:
        if isinstance(stmt, ast.AugAssign):
            target, op, step = stmt.target, stmt.op, stmt.value
        elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.value, ast.BinOp):
            target, op, step = stmt.targets[0], stmt.value.op, stmt.value.right
        else:
            continue
        if (isinstance(target, ast.Name) and target.id in guards and isinstance(op, (ast.Add, ast.Sub))
                and (not isinstance(step, ast.Constant) or step.value == 0)):
            return True
    return False


def _matrix_indices(outer: ast.ListComp) -> bool:
    """Match two range indices used to access separate axes of the same input."""
    inner = outer.elt
    if not isinstance(inner, ast.ListComp):
        return False
    cell = inner.elt
    if (not isinstance(cell, ast.Subscript) or not isinstance(cell.value, ast.Subscript)
            or not isinstance(cell.value.slice, ast.Name) or not isinstance(cell.slice, ast.Name)):
        return False
    indices = set()
    for comp in (outer, inner):
        if len(comp.generators) != 1:
            return False
        gen = comp.generators[0]
        if (not isinstance(gen.target, ast.Name) or not isinstance(gen.iter, ast.Call)
                or not isinstance(gen.iter.func, ast.Name) or gen.iter.func.id != "range"):
            return False
        indices.add(gen.target.id)
    return len(indices) == 2 and indices == {cell.value.slice.id, cell.slice.id}


def _scaled_quotient(nodes: list[ast.AST], bindings: dict[str, int]) -> bool:
    """Check adjacent operations or one unambiguously bound intermediate."""
    fn = nodes[0]
    if (not isinstance(fn, ast.FunctionDef)
            or any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)) for n in nodes[1:])):
        return False
    locals_by_name = {
        stmt.targets[0].id: stmt.value for stmt in fn.body
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
        and bindings.get(stmt.targets[0].id) == 1 and isinstance(stmt.value, ast.BinOp)
    }

    def uses(value: ast.expr, operator: type[ast.operator]) -> bool:
        if isinstance(value, ast.Name) and (bound := locals_by_name.get(value.id)) and bound.lineno < value.lineno:
            value = bound
        return isinstance(value, ast.BinOp) and isinstance(value.op, operator)

    for n in nodes:
        if not isinstance(n, ast.BinOp):
            continue
        if isinstance(n.op, ast.Mult) and (uses(n.left, ast.FloorDiv) or uses(n.right, ast.FloorDiv)):
            return True
        if isinstance(n.op, ast.FloorDiv):
            # Rounding up can add a bias to the numerator before division.
            top = n.left
            if uses(top, ast.Mult) or (isinstance(top, ast.BinOp) and isinstance(top.op, (ast.Add, ast.Sub))
                                      and (uses(top.left, ast.Mult) or uses(top.right, ast.Mult))):
                return True
    return False


def _get_fallback(instruction: str, nodes: list[ast.AST]) -> bool:
    """Only non-final operands of 'or' are tested for truth by that operation."""
    if not re.search(r"\b(?:none|null|(?:missing|absent) (?:keys?|values?|entr(?:y|ies))"
                     r"|(?:keys?|values?|entr(?:y|ies))(?: is| are)? (?:missing|absent))\b", instruction, re.I):
        return False
    for n in nodes:
        if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or):
            for value in n.values[:-1]:
                if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "get"
                        and 1 <= len(value.args) <= 2 and not value.keywords
                        and not any(isinstance(arg, ast.Starred) for arg in value.args)):
                    return True
    return False


def _focused_risks(instruction: str, nodes: list[ast.AST], calls: set[str], methods: set[str],
                   bindings: dict[str, int]) -> list[str]:
    """Prioritize short counterexample prompts over general advice on a focused turn."""
    notes = []
    if _PRESERVE.search(instruction):
        notes.append("Preserve the inputs. Use indices or iterate over a copy, never pop from the inputs.")
    if "get" in methods and _get_fallback(instruction, nodes):
        notes.append("Trace missing keys and None separately. Python 'or' also skips 0, False and empty strings.")
    if any(isinstance(n, ast.FloorDiv) for n in nodes) and _scaled_quotient(nodes, bindings):
        notes.append("Trace a nonzero remainder. Check whether rounding applies to each unit or to the scaled total.")
    if "zip" in calls:
        notes.append("zip stops at the shortest input. Trace unequal lengths and empty inputs.")
    if ({"divmod", "sorted"} <= calls
            and re.search(r"\b(?:minimum|maximum|fewest|least|optimal|optimi[sz]e|minimi[sz]e|maximi[sz]e)\b",
                          instruction, re.I)
            and not re.search(r"\b(?:keep|preserve|leave) [^.!]{0,40}\b(?:algorithm|strategy|approach)\b",
                              instruction, re.I)):
        notes.append("A greedy choice can miss the global optimum. Consider dynamic programming over reachable "
                     "states. Check the base case and unreachable states.")
    # Avoid advising about an empty iterable when clamping scalar values.
    reductions = calls & {"min", "max"}
    if reductions and any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
           and n.func.id in reductions and len(n.args) == 1
           and not isinstance(n.args[0], ast.Starred) for n in nodes):
        notes.append("Check empty input and ties. With a key, Python takes the first equal score. "
                     "Use a tuple key when a secondary criterion matters.")
    if methods & {"strip", "lstrip", "rstrip"} and any(isinstance(n, ast.comprehension) and n.ifs for n in nodes):
        notes.append("Process the original sequence in order. Filtering first destroys run boundaries. "
                     "If a separator belongs only between values, defer emitting it until the next value. "
                     "Keep the original value separate from the normalized test.")
    if (any(isinstance(n, ast.Mod) for n in nodes)
            and not any(isinstance(n, ast.While) for n in nodes)):
        notes.append("Trace exact multiples separately. Check the final result stays in the required "
                     "range even when the remainder is zero.")
    if "get" in methods and any(
        isinstance(n, ast.Compare) and any(isinstance(side, ast.Call) and isinstance(side.func, ast.Attribute)
                                           and side.func.attr == "get" for side in (n.left, *n.comparators))
        for n in nodes
    ):
        notes.append("Distinguish a missing key from a changed value. Use membership for presence. "
                     "Trace added, removed, unchanged and changed keys for each function.")
    if any(isinstance(n, ast.Compare) and len(n.ops) > 1 and any(isinstance(v, ast.BinOp)
           for v in n.comparators) for n in nodes):
        notes.append("Trace the smallest nonempty interval. For integer positions a <= x <= a + n "
                     "includes n + 1 values. Check each dimension and empty intervals.")
    # Sequence and numeric contracts often depend on when state changes.
    # Require both the user constraint and the corresponding source operation.
    if ("sum" in calls and re.search(r"\b(?:negative|negatives|signed|below zero)\b", instruction, re.I)):
        notes.append("Trace all-negative inputs. Check every required intermediate total. "
                     "Do not assume zero is a valid starting candidate for an extremum.")
    if (any(isinstance(n, ast.Slice) for n in nodes)
            and re.search(r"\b(?:unique|distinct|duplicates?)\b", instruction, re.I)):
        notes.append("Check whether the limit counts raw items or distinct results. "
                     "Trace a repeated item at the boundary and a zero limit.")
    if ("set" in calls and re.search(r"\b(?:duplicates?|counts?|frequency|frequencies)\b", instruction, re.I)):
        notes.append("Sets discard multiplicity. Trace a repeated key through every update. "
                     "Keep ordering and counts separate.")
    if ("range" in calls and any(isinstance(n, ast.Subscript) for n in nodes)
            and re.search(r"\b(?:consecutive|contiguous|runs?|streaks?|window)\b", instruction, re.I)):
        notes.append("Trace a run that starts at the first item, one ending at the last item, "
                     "and the case where nothing qualifies.")
    return notes


def repair_hint(instruction: str, reads: list[tuple[object, dict]], *, focused: bool = False) -> str:
    """Point out semantic risks in a fully read Python function, never run its code."""
    if len(reads) > 4 or not re.search(r"\b(?:fix|repair|correct|debug)\b", instruction, re.I):
        return ""
    groups: list[list[str]] = []
    try:
        for args, result in reads:
            source = _source(args, result, instruction)
            if not source or _protected(instruction, source[0]):
                return ""
            tree = source[1]
            if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
                return ""
            notes: list[str] = []
            groups.append(notes)
            nodes = list(ast.walk(tree.body[0]))
            if any(isinstance(n, (ast.If, ast.IfExp, ast.While)) and isinstance(n.test, ast.Name) for n in nodes):
                notes.append("Truth tests conflate false values with absence. Check the predicate and traversal order.")
            calls = {n.func.id for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            methods = {n.func.attr for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
            if focused:
                bindings = _binding_counts(tree)
                risks = _focused_risks(instruction, nodes, calls - bindings.keys(), methods, bindings)
                if risks:
                    notes.extend(risks)
                    continue
            if (calls & {"set", "sorted", "frozenset"}) - _binding_counts(tree).keys():
                notes.append("Sets lose order and sorting changes order. Prefer a clear loop. "
                             "Check when filtering happens and keep comparison keys separate from output values.")
            if methods & {"split", "rsplit", "partition", "rpartition", "find", "rfind", "index", "rindex"}:
                notes.append("Check which occurrence is selected when a delimiter or value repeats. "
                             "Trace missing and empty parts separately.")
                if methods & {"rsplit", "rpartition", "rindex", "rfind"}:
                    notes.append("Right-biased methods select from the end. Check the requested direction "
                                 "even when the missing-value branch also needs fixing.")
            if "count" in methods and any(isinstance(n, ast.Compare) for n in nodes):
                notes.append("Equal counts alone cannot establish sequence order. If order matters, "
                             "trace the state after each item, including invalid prefixes.")
                if re.search(r"\b(?:nest(?:ed|ing)?|paired|pairs|matching)\b", instruction, re.I):
                    notes.append("If nesting matters, track the most recent unmatched item. "
                                 "A single depth counter cannot distinguish different kinds of pairs.")
            if any(isinstance(n, (ast.Lt, ast.Gt, ast.LtE, ast.GtE)) for n in nodes):
                notes.append("Check whether equality belongs on each side of each bound.")
            if any(isinstance(n, ast.While) and _variable_step(n) for n in nodes):
                notes.append("After the edit, verify strict progress or exit on every loop path, "
                             "including empty inputs and zero steps.")
            if ("range" in calls and any(isinstance(n, ast.ListComp) and _matrix_indices(n) for n in nodes)
                    and "range" not in _binding_counts(tree)):
                notes.append("Trace each index against its own dimension on a non-square input. Check empty rows.")
            if any(isinstance(n, ast.For) for n in nodes) and any(isinstance(n, ast.Subscript) for n in nodes):
                notes.append("Check input validity and required order before updating loop state. "
                             "Trace ties and nested values. If the loop needs changing, avoid duplicating surrounding lines.")
            if any(isinstance(n, ast.Slice) for n in nodes):
                notes.append("Trace slice direction, excluded endpoints and out-of-range indices.")
            if any(isinstance(n, (ast.FloorDiv, ast.Div, ast.Mult, ast.Mod)) for n in nodes):
                notes.append("Check units, formatting and inverse operations.")
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return ""
    # Reserve one distinct check per file before using a second from one file.
    chosen: list[str] = []
    if focused:
        for group in groups:
            if first := next((note for note in group if note not in chosen), None):
                chosen.append(first)
                if len(chosen) == 2:
                    return " ".join(chosen)
    combined = dict.fromkeys(note for group in groups for note in group)
    return " ".join(list(combined)[:2] if focused else combined)


def scope_hint(instruction: str, reads: list[tuple[object, dict]]) -> str:
    """Suggest an unambiguous patch span without reproducing source lines."""
    if ".py" not in instruction or len(reads) > 4:
        return ""
    try:
        if len(reads) == 2 and "class" in instruction and "import" in instruction:
            pairs = [_source(args, result, instruction) for args, result in reads]
            if all(pairs) and not any(_protected(instruction, p) for p, _ in pairs):
                return class_rename_hint(instruction, dict(pairs))
        if len(reads) == 2 and "subscript" in instruction:
            return _outer_key(instruction, reads)
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return ""
    if may_link(instruction):
        return ""
    if match := _RENAME.search(instruction):
        try:
            return _member_rename(instruction, reads, match)
        except (ValueError, SyntaxError, RecursionError, OverflowError):
            return ""
    if len(reads) == 1:
        if hint := nested_scope(instruction, reads):
            return hint
        args, result = reads[0]
        lines = [s.partition("|")[2].strip() for s in result["content"].splitlines()]
        returns = [s for s in lines if s.startswith("return ")]
        if len(set(returns)) != len(returns):
            try:
                source = _source(args, result, instruction)
            except (ValueError, SyntaxError, RecursionError, OverflowError):
                return ""
            if not source or len({n.name for n in source[1].body if isinstance(n, ast.FunctionDef)}) < 2:
                return ""
            definitions = [n.name for n in source[1].body if isinstance(n, ast.FunctionDef) and _identifier(n.name)]
            named = [name for name in definitions if re.search(rf"\b{name}\b", instruction)]
            protected = [name for name in named if re.search(
                rf"\b(?:preserve|keep|leave)\b[^.!]{{0,70}}\b{name}\b", instruction, re.I)]
            if len(named) == 2 and len(protected) == 1 and not _protected(instruction, source[0]):
                target = next(name for name in named if name != protected[0])
                return (f"Only one patch. The return line repeats. Start old_string and new_string at "
                        f"def {target}( and include its body. Do not touch {protected[0]}.")
            return ("Repeated return lines. Include the target def line and its body in both patch strings. "
                    "Use separate patches for separate functions. Never span or remove another function.")
    return ""


def _protected(instruction: str, path: str) -> bool:
    escaped = re.escape(path)
    return bool(re.search(rf"\b(?:leave|keep|preserve|except|exclude|skip|ignore) +.{{0,10}}?\b{escaped}\b"
                          rf"|\b{escaped}\b.{{0,10}}?\b(?:untouched|unchanged|alone|only for reference)\b",
                          instruction, re.I))


def _requested(instruction: str, link: Link | None) -> Link | None:
    if link and any(_protected(instruction, path) for path, _ in link.expected):
        return None
    return link


def linked_edit(instruction: str, reads: list[tuple[object, dict]]) -> Link | None:
    """Return a bounded pair only on explicit intent, complete reads and unique references."""
    if not 1 <= len(reads) <= 4 or not may_link(instruction):
        return None
    specs = [(pattern, m) for pattern in (_BIND, _MEMBER, _GROUP) for m in pattern.finditer(instruction)]
    if len(specs) != 1:
        return None
    kind, match = specs[0]
    if not all(_identifier(name) for name in match.groups()):
        return None
    try:
        files = {}
        for arguments, result in reads:
            pair = _source(arguments, result, instruction)
            if not pair or pair[0] in files:
                return None
            files[pair[0]] = pair[1]
        if kind is _BIND and re.search(rf"\b(?:use|using|with) +.{{0,16}}?\b{match[1]}\b", instruction[match.end():]):
            return _requested(instruction, _binding(files, match[1], match[2]))
        if kind is _MEMBER and "@property" in instruction and re.search(
                r"\b(?:remove|drop|omit|replace|update|change)\b[^.!]{0,50}\b(?:call|parentheses)\b", instruction, re.I):
            return _requested(instruction, _property(files, match[1], match[2]))
        if kind is _GROUP and re.search(r"\b(?:use|replace|update|change)\b[^.!]{0,70}\bgroup\(",
                                       instruction[match.end():], re.I):
            return _requested(instruction, _capture(files, match[1]))
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return None
    return None

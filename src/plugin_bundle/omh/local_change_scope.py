"""Check explicit change restrictions at the first local coding stop.

A changed test file establishes an edit only. The host owns the test run.
Only files with a turn-start snapshot can be compared to their earlier text.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
import io
import os
import re
import tokenize

from . import consistency_trigger
from .local_deliverable import instruction_lines, read_workspace_text, relative_path
from .test_expectation_check import _is_test_file


@dataclass(frozen=True)
class Scope:
    add_regression: bool = False
    keep_comments: bool = False
    keep_strings: bool = False
    only_paths: frozenset[str] = frozenset()


_ADD_TEST = re.compile(
    r"(?:^|\band\s+)(?:please\s+)?(?:add|write|include)\s+(?:a\s+)?(?:new\s+)?regression\s+tests?\b"
    r"|회귀\s*테스트(?:를|도)?\s*(?:추가|작성)(?:해(?:\s*줘|\s*주세요)?|하세요)?$", re.I,
)
_KEEP = re.compile(
    r"^(?:please\s+)?(?:(?:keep|leave)\s+(.{1,240})\s+(?:unchanged|untouched)|preserve\s+(.{1,240}))"
    r"$|^(.{1,240}?)(?:을|를|은|는)?\s*(?:그대로\s*)?(?:유지|보존)(?:해(?:\s*줘|\s*주세요)?|하세요)?$", re.I,
)
_ONLY = re.compile(r"^(?:please\s+)?(?:only (?:edit|modify)|(?:edit|modify) only)\s+(.+)$", re.I)
_PATH = re.compile(r"`([\w./-]{1,255})`")


def _only_paths(text: str) -> frozenset[str]:
    # Reject the entire restriction on ambiguity, including an unquoted tail.
    if not re.fullmatch(r"`[\w./-]{1,255}`(?:\s*,\s*`[\w./-]{1,255}`){0,31}", text):
        return frozenset()
    paths = _PATH.findall(text)
    if any(part in ("", ".", "..") for path in paths for part in path.split("/")):
        return frozenset()
    return frozenset(paths)


def parse_scope(text: object) -> Scope | None:
    """Extract only affirmative instructions. Never retain a prompt or a code block."""
    if not isinstance(text, str) or len(text) > 32768:
        return None
    # All three instruction grammars require one of these literal markers.
    if not re.search(r"only|keep|leave|preserve|regression|회귀|유지|보존", text, re.I):
        return None
    add = comments = strings = False
    restrictions = []
    for prose in instruction_lines(text):
        for clause in re.split(r"\n+|(?<=[.!?;])\s+", prose):
            clause = clause.strip().rstrip(".!;")
            if clause.endswith("?"):
                continue
            add |= bool(_ADD_TEST.search(clause))
            if keep := _KEEP.fullmatch(clause):
                words = next(word for word in keep.groups() if word)
                comments |= bool(re.search(r"\bcomments?\b|주석", words, re.I))
                strings |= bool(re.search(r"\bstring literals?\b|문자열(?:\s*리터럴)?", words, re.I))
            if edit := _ONLY.fullmatch(clause):
                restrictions.append(_only_paths(edit[1]))
    paths = restrictions[0] if len(restrictions) == 1 else frozenset()
    return Scope(add, comments, strings, paths) if add or comments or strings or paths else None


def _string_sites(source: str) -> list[tuple[int, str | bytes]]:
    # Compare actual literals, allowing expression renames in f-strings and
    # renamed symbols in a module's explicit export declaration.
    tree = ast.parse(source)
    exports: set[ast.expr] = set()
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "__all__"
                and isinstance(node.value, (ast.List, ast.Tuple))):
            exports.update(node.value.elts)
    nodes = [n for n in ast.walk(tree)
             if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)) and n not in exports]
    nodes.sort(key=lambda n: (n.lineno, n.col_offset))
    return [(n.lineno, n.value) for n in nodes]


def _comment_sites(source: str) -> list[tuple[int, str | bytes]]:
    return [(t.start[0], t.string) for t in tokenize.generate_tokens(io.StringIO(source).readline)
            if t.type == tokenize.COMMENT]


def _first_difference(
    old: list[tuple[int, str | bytes]], new: list[tuple[int, str | bytes]],
) -> int | None:
    for (_, previous), (line, current) in zip(old, new):
        if previous != current:
            return line
    if len(new) > len(old):
        return new[len(old)][0]
    if len(old) > len(new):
        return old[len(new)][0]
    return None


_NOTES = {
    "outside_requested_paths": "An observed edit is outside the requested file list. Check the diff and undo only "
                               "your unintended edits.",
    "regression_test_edit_missing": "No regression test file edit was observed. Add the requested failing case "
                                    "and check both it and the existing behavior.",
    "comments_changed": "Restore the original Python comments the request asked to preserve.",
    "string_literals_changed": "Restore the original Python string literals outside export declarations.",
    "scope_unchecked": "The edit scope could not be fully compared. Review the diff against the request.",
}


def inspect_scope(
    spec: Scope, session_id: str, changed_paths: object, *, deliverable: str | None = None,
    locations: list[str] | None = None, net_paths: object = None,
) -> tuple[str, ...]:
    """Compare only the host's observed edits. Never expand the user's file list into reads."""
    root = consistency_trigger.turn_root(session_id)
    if (not root or not isinstance(changed_paths, (list, tuple, set, frozenset))
            or len(changed_paths) > 128 or any(not isinstance(p, str) for p in changed_paths)):
        return ("scope_unchecked",)
    try:
        paths = {relative_path(root, p) for p in changed_paths}
    except (OSError, ValueError):
        return ("scope_unchecked",)
    paths.discard(deliverable)
    issues = set()
    if spec.only_paths and not paths.issubset(spec.only_paths):
        issues.add("outside_requested_paths")
    # A restored test is not a new regression case. The allowed-file check
    # above still counts all observed edits, including restored ones.
    retained = paths.intersection(net_paths) if isinstance(net_paths, frozenset) else paths
    if spec.add_regression and not any(_is_test_file(p, None) or ".test." in p or ".spec." in p
                                       or p.endswith("_test.go") for p in retained):
        issues.add("regression_test_edit_missing")
    if spec.keep_comments or spec.keep_strings:
        snapshots = consistency_trigger.turn_snapshots(session_id)
        budget = 256 * 1024
        for path in sorted(paths):
            if not path.endswith((".py", ".pyi")):
                continue
            before = snapshots.get(os.path.join(root, path))
            if before is None:
                issues.add("scope_unchecked")
                continue
            if not before:
                continue  # A new file has no old literals or comments to preserve.
            try:
                after = read_workspace_text(root, path)
                budget -= len(before) + len(after)
                if budget < 0:
                    issues.add("scope_unchecked")
                    break
                for enabled, sites, code, kind in (
                    (spec.keep_comments, _comment_sites, "comments_changed", "comment"),
                    (spec.keep_strings, _string_sites, "string_literals_changed", "literal"),
                ):
                    if enabled and (line := _first_difference(sites(before), sites(after))) is not None:
                        issues.add(code)
                        if locations is not None and len(locations) < 4 and re.fullmatch(r"[\w./-]{1,120}", path):
                            locations.append(f"{path}:{line} {kind}")
            except (OSError, ValueError, SyntaxError, tokenize.TokenError, RecursionError):
                issues.add("scope_unchecked")
    return tuple(code for code in _NOTES if code in issues)


def explain(issues: tuple[str, ...]) -> str:
    return " ".join(_NOTES[code] for code in _NOTES if code in issues)

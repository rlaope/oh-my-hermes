"""Constrain a proposed Python rename to the requested kinds of text.

No file operations. Only a pure, explicit old-to-new rename is eligible.
Anything else stays with the host and the ordinary first-stop scope check.
"""

from __future__ import annotations

import ast
from bisect import bisect_left
import io
import keyword
import re
import tokenize

from .local_deliverable import instruction_lines, safe_hint_path


_IDENT = r"[A-Za-z_][A-Za-z_0-9]{0,127}"
_OLD = rf"(?P<oq>\x60?)(?P<old>{_IDENT})(?P=oq)"
_NEW = rf"(?P<nq>\x60?)(?P<new>{_IDENT})(?P=nq)"
_EN = re.compile(
    r"(?:please +)?rename +(?:(?:the +)?(?P<level>module[- ]level +)?"
    r"(?P<kind>function|method|class|symbol|variable|constant) +)?" + _OLD +
    r"(?: +in +(?P<pq>\x60?)(?P<path>[\w./-]{1,256}\.pyi?)(?P=pq))? +to +" + _NEW +
    r"(?: +everywhere(?: +it +is +referenced)?)?(?:,? +without +changing +behaviou?r)?", re.I | re.ASCII,
)
_KO = re.compile(
    r"(?:(?:함수|변수|클래스) *)?" + _OLD + r" *(?:(?:함수 *)?이름 *)?[을를] *" + _NEW +
    r" *(?:으)?로 *(?:이름을? *)?(?:변경해|바꿔|변경하세(?:요)?)(?: *줘요?| *주세요)?",
)
_LIMIT = 65_536

_EN_KIND = r"(?:comments?|string literals?)"
_EN_LIST = re.compile(
    r"(?:(?:the )?(?:unrelated )?\x60?(?:[A-Za-z_]\w*\.)+[A-Za-z_]\w*\x60?"
    r"(?: (?:method|attribute|function))?, )?"
    r"(?:all |the )?(?:existing )?(?:python )?(?P<items>" + _EN_KIND +
    r"(?:(?:, |,? and )" + _EN_KIND + r")?)", re.ASCII,
)
_KO_KIND = r"(?:주석|문자열(?: *리터럴)?)"
_KO_LIST = re.compile(
    r"(?:모든 *)?(?:기존 *)?(?:파이썬 *)?(?P<items>" + _KO_KIND + r"(?: *(?:과|와|및|,) *" +
    _KO_KIND + r")?)(?:을|를|은|는)? *(?:그대로 *)?(?:유지|보존)(?:해(?: *줘요?| *주세요)?|하세요)?",
)


def preservation_flags(text: str) -> tuple[bool, bool]:
    """Require a global instruction before narrowing a proposed tool argument.

    The advisory scope check accepts broader prose. A qualifier, exception
    or competing directive about these tokens leaves that check in charge.
    """
    if not isinstance(text, str) or len(text) > 32768:
        return False, False
    comments = strings = False
    for line in instruction_lines(text):
        for clause in re.split(r"(?<=[.!?;])\s+", line):
            clause = " ".join(clause.lower().split()).rstrip(".!;")
            if not re.search(r"\bcomments?\b|\bstring literals?\b|주석|문자열", clause):
                continue
            keep = re.fullmatch(r"(?:please )?(?:(?:keep|leave) (.+) (?:unchanged|untouched)|preserve (.+))", clause)
            match = _EN_LIST.fullmatch(keep[1] or keep[2]) if keep else _KO_LIST.fullmatch(clause)
            if not match:
                return False, False
            comments |= "comment" in match["items"] or "주석" in match["items"]
            strings |= "string" in match["items"] or "문자열" in match["items"]
    return comments, strings


def _rename_request(text: object) -> re.Match[str] | None:
    if not isinstance(text, str) or len(text) > 32768:
        return None
    found = None
    for line in instruction_lines(text):
        for clause in re.split(r"(?<=[.!?;])\s+", line):
            clause = clause.strip().rstrip(".!;")
            if match := _EN.fullmatch(clause) or _KO.fullmatch(clause):
                old, new = match["old"], match["new"]
                if found or old == new or keyword.iskeyword(old) or keyword.iskeyword(new):
                    return None
                found = match
    return found


def parse_rename(text: object) -> tuple[str, str] | None:
    """Retain only a single unambiguous imperative and two plain identifiers."""
    match = _rename_request(text)
    return (match["old"], match["new"]) if match else None


def rename_target(text: str) -> str | None:
    """Require an explicit module-level function and a single workspace source for a preview."""
    match = _rename_request(text)
    if not (match and match.re is _EN and match["level"] and match["kind"].lower() == "function"
            and match["path"]):
        return None
    path = match["path"].removeprefix("./")
    return path if path.endswith(".py") and safe_hint_path(path) else None


def _exports(tree: ast.Module):
    # Export strings name live symbols. Do not freeze those names.
    for stmt in tree.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if stmt.value and any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
                yield stmt.value
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            func = stmt.value.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "__all__":
                yield stmt.value


def _tokens(source: str, comments: bool, strings: bool) -> tuple[bytearray, list[int]]:
    lines = [0, *(m.end() for m in re.finditer("\n", source))]
    mask = bytearray(len(source))
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type not in (tokenize.COMMENT, tokenize.STRING, getattr(tokenize, "FSTRING_MIDDLE", -1)):
            continue
        start = lines[token.start[0] - 1] + token.start[1]
        end = lines[token.end[0] - 1] + token.end[1]
        if comments and token.type == tokenize.COMMENT:
            mask[start:end] = b"\x01" * (end - start)
        elif strings and token.type != tokenize.COMMENT:
            if token.type == tokenize.STRING:
                # Prefixes such as r or f are syntax, not literal text.
                start += len(re.match("[a-zA-Z]*", token.string)[0])
            mask[start:end] = b"\x02" * (end - start)
    return mask, lines


def _protected(source: str, comments: bool, strings: bool) -> bytearray:
    tree = ast.parse(source)
    mask, lines = _tokens(source, comments, strings)
    if not strings:
        return mask
    # AST columns count UTF-8 bytes, tokenize columns count characters.
    offsets = [0]
    for char in source:
        offsets.append(offsets[-1] + len(char.encode("utf-8")))

    def span(node: ast.expr) -> tuple[int, int]:
        start = bisect_left(offsets, offsets[lines[node.lineno - 1]] + node.col_offset)
        end = bisect_left(offsets, offsets[lines[node.end_lineno - 1]] + node.end_col_offset)
        return start, end

    if not hasattr(tokenize, "FSTRING_MIDDLE"):
        # Python 3.11 sees one STRING. Retokenize each expression so calls
        # can change while their literal arguments remain protected.
        for node in ast.walk(tree):
            if isinstance(node, ast.FormattedValue):
                start, end = span(node.value)
                mask[start:end] = _tokens(source[start:end], comments, strings)[0]
    for node in _exports(tree):
        start, end = span(node)
        mask[start:end] = mask[start:end].replace(b"\x02", b"\x00")
    return mask


def protect_arguments(
    name: str, args: dict, before: str, rename: tuple[str, str], *, comments: bool, strings: bool,
) -> dict | None:
    """Filter only the proposed replacement. Preserve the exact anchor, path and flags."""
    if (not (comments or strings) or not isinstance(before, str) or len(before) > _LIMIT
            or not isinstance(args, dict) or not isinstance(args.get("path"), str)
            or not args["path"].endswith((".py", ".pyi"))
            or not isinstance(rename, tuple) or len(rename) != 2
            or any(not isinstance(n, str) for n in rename)):
        return None
    if name == "write_file" and set(args) == {"path", "content"}:
        key, start, end = "content", 0, len(before)
    elif name == "patch" and set(args) <= {"path", "old_string", "new_string", "replace_all", "mode"}:
        anchor = args.get("old_string")
        if (not isinstance(anchor, str) or not anchor or len(anchor) > _LIMIT
                or args.get("replace_all", False) is not False or args.get("mode", "replace") != "replace"):
            return None
        start = before.find(anchor)
        if start == -1 or before.find(anchor, start + 1) != -1:
            return None
        key, end = "new_string", start + len(anchor)
    else:
        return None
    proposed = args.get(key)
    if not isinstance(proposed, str) or not proposed or len(proposed) > _LIMIT:
        return None
    old, new = rename
    if (not re.fullmatch(_IDENT, old) or not re.fullmatch(_IDENT, new)
            or old == new or keyword.iskeyword(old) or keyword.iskeyword(new)):
        return None
    after = before[:start] + proposed + before[end:]
    # Bare CR changes AST line numbering relative to StringIO.readline.
    if len(after) > _LIMIT or old not in before or new not in proposed or re.search(r"\r(?!\n)", before):
        return None
    words = re.compile(rf"\b(?:{old}|{new})\b")
    if words.split(before.removesuffix("\n")) != words.split(after.removesuffix("\n")):
        return None
    try:
        mask = _protected(before, comments, strings)
        proposed_mask = _protected(after, comments, strings)
    except (ValueError, SyntaxError, tokenize.TokenError, RecursionError, OverflowError):
        return None
    pieces = []
    cursor = start
    for left, right in zip(words.finditer(before), words.finditer(after), strict=True):
        if left[0] == right[0]:
            continue
        if (left[0] != old or right[0] != new or mask[left.start()] != proposed_mask[right.start()]
                or left.start() < start or left.end() > end
                or right.start() < start or right.end() > start + len(proposed)):
            return None
        if mask[left.start()]:
            pieces.extend((after[cursor:right.start()], old))
            cursor = right.end()
    if not pieces:
        return None
    pieces.append(after[cursor:start + len(proposed)])
    return {**args, key: "".join(pieces)}

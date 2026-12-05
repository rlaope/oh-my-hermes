"""Lightweight multi-language (TS/JS, Go, Rust) public-symbol and stale-import check.

Python files are handled with the stdlib ``ast`` by ``export_check.py``,
``caller_check.py``, and ``consistency_trigger.py``. Other common source
languages previously fell straight through to ``not_python`` in
``consistency_trigger``, which fired an extra round-end checklist turn even
on a private function-body fix while providing zero stale-import diagnostics
when an exported symbol actually was renamed or removed.

This module closes both halves with zero external dependencies and a strict
wall-clock / file-count budget:

1. ``has_public_symbol_change(path, before, after)`` compares exported/public
   declaration signatures and verifies that every changed line lies strictly
   inside a private declaration or an unchanged function/method body (failing
   open to ``True`` on any header, interface/struct/enum/type, grouped block,
   or re-export change).
2. ``round_end_note(session_id, changed_paths, snapshots, reported, root)``
   scans same-language workspace files when an exported/public symbol was
   removed or renamed and reports exact ``path:line`` stale imports/references.
"""

from __future__ import annotations

import difflib
import logging
import os
import re
import time
from pathlib import PurePath
from typing import Final, Mapping

from .lsp_nav import inside
from .tools.lsp_nav_tool import workspace_relative

TS_SUFFIXES: Final = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
_TS_JS_SWAP: Final = (".js", ".jsx", ".mjs", ".cjs")
GO_SUFFIXES: Final = (".go",)
RUST_SUFFIXES: Final = (".rs",)
SUPPORTED_SUFFIXES: Final = TS_SUFFIXES + GO_SUFFIXES + RUST_SUFFIXES

MAX_SCAN_FILES: Final = 1500
MAX_FILE_BYTES: Final = 512_000
MAX_NOTE_ROWS: Final = 10
SCAN_BUDGET_SECONDS: Final = 0.25
_MIN_SYMBOL_LEN: Final = 3
_MAX_HEADER_SCAN: Final = 2000

_PRUNE_DIRS: Final = frozenset({
    ".git", ".hg", ".svn", "node_modules", "dist", "build", "target", "vendor",
    ".next", ".nuxt", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".omh", "coverage",
})

_LOG = logging.getLogger("omh.lang_check")

# TypeScript / JavaScript exported declarations.
_TS_DECL_START_RE: Final = re.compile(
    r"^[ \t]*export[ \t]+(?:default[ \t]+)?(?:declare[ \t]+)?(?:abstract[ \t]+)?(?:async[ \t]+)?"
    r"(function\*?|class|const|let|var|type|interface|enum)[ \t]+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
_TS_EXPORT_LIST_RE: Final = re.compile(
    r"^[ \t]*export[ \t]+(?:type[ \t]+)?\{([^}]+)\}(?:[ \t]+from[ \t]+['\"]([^'\"]+)['\"])?",
    re.MULTILINE,
)
_TS_EXPORT_DEFAULT_RE: Final = re.compile(r"^[ \t]*export[ \t]+default\b([^\n{;]*)", re.MULTILINE)
_TS_EXPORT_STAR_RE: Final = re.compile(r"^[ \t]*export[ \t]+\*[^\n;]*", re.MULTILINE)
_TS_IMPORT_RE: Final = re.compile(
    r"import[ \t]+(?:type[ \t]+)?\{([^}]+)\}[ \t]+from[ \t]+['\"]([^'\"]+)['\"]",
    re.MULTILINE,
)
_TS_LOCAL_DECL_NAME_RE: Final = re.compile(
    r"^[ \t]*(?:declare[ \t]+)?(?:abstract[ \t]+)?(?:async[ \t]+)?"
    r"(?:function\*?|class|const|let|var|type|interface|enum)[ \t]+([A-Za-z_$][\w$]*)"
)

# Go exported (capitalized) top-level declarations, including generics and grouped blocks.
_GO_FUNC_START_RE: Final = re.compile(
    r"^func[ \t]+(?:\([ \t]*\w+[ \t]+\*?([A-Za-z_]\w*)(?:\[[^\]]*\])?[ \t]*\)[ \t]+)?([A-Z]\w*)",
    re.MULTILINE,
)
_GO_TOP_DECL_RE: Final = re.compile(
    r"^(?:type|const|var)[ \t]+([A-Z]\w*)([^\n{]*)",
    re.MULTILINE,
)
_GO_GROUP_BLOCK_RE: Final = re.compile(
    r"^(type|const|var)[ \t]*\(([^)]*)\)",
    re.MULTILINE | re.DOTALL,
)
_GO_GROUP_ITEM_RE: Final = re.compile(r"^[ \t]+([A-Z]\w*)([^\n{]*)", re.MULTILINE)
_GO_PACKAGE_RE: Final = re.compile(r"^package[ \t]+([A-Za-z_]\w*)", re.MULTILINE)
_GO_PRIVATE_DECL_RE: Final = re.compile(r"^(?:func|type|const|var)[ \t]+([a-z_]\w*)\b")

# Rust `pub` / `pub(...)` declarations, including `extern "C"` and `pub use`.
_RUST_DECL_START_RE: Final = re.compile(
    r"^[ \t]*pub(?:\([ \t]*[^)\n]+\))?[ \t]+(?:unsafe[ \t]+)?(?:async[ \t]+)?(?:const[ \t]+)?"
    r"(?:extern(?:[ \t]+\"[^\"]*\")?[ \t]+)?(fn|struct|enum|trait|type|const|static|mod)[ \t]+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_RUST_PUB_USE_RE: Final = re.compile(
    r"^[ \t]*pub(?:\([ \t]*[^)\n]+\))?[ \t]+use[ \t]+([^;]+);",
    re.MULTILINE,
)
_RUST_USE_RE: Final = re.compile(r"^[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?use[ \t]+([^;]+);", re.MULTILINE)
_RUST_PUB_TOKEN_RE: Final = re.compile(r"\bpub(?:\s*\([^)]*\))?\s+")


def language_for(path: str) -> str | None:
    lowered = path.lower()
    if lowered.endswith(TS_SUFFIXES):
        return "ts"
    if lowered.endswith(GO_SUFFIXES):
        return "go"
    if lowered.endswith(RUST_SUFFIXES):
        return "rust"
    return None


def _norm_ws(text: str) -> str:
    return " ".join(text.split())


def _strip_comments_and_strings(text: str, lang: str, *, keep_strings: bool = False) -> str:
    """Replace comments (and optionally string literals) with spaces while preserving newlines 1:1."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out.append(" ")
            out.append(" ")
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    out.append(" ")
                    out.append(" ")
                    i += 2
                    break
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            continue
        if ch == '"':
            out.append(ch if keep_strings else " ")
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    out.append(c if keep_strings else " ")
                    out.append(text[i + 1] if keep_strings else ("\n" if text[i + 1] == "\n" else " "))
                    i += 2
                    continue
                out.append(c if keep_strings else ("\n" if c == "\n" else " "))
                i += 1
                if c == '"':
                    break
            continue
        if ch == "`" and lang in ("ts", "go"):
            out.append(ch if keep_strings else " ")
            i += 1
            while i < n:
                c = text[i]
                if lang == "ts" and c == "\\" and i + 1 < n:
                    out.append(c if keep_strings else " ")
                    out.append(text[i + 1] if keep_strings else ("\n" if text[i + 1] == "\n" else " "))
                    i += 2
                    continue
                out.append(c if keep_strings else ("\n" if c == "\n" else " "))
                i += 1
                if c == "`":
                    break
            continue
        if ch == "'":
            if lang == "rust":
                # Distinguish char literals ('a', '\n') from lifetimes ('a, 'static).
                if i + 2 < n and text[i + 1] != "\\" and text[i + 2] == "'":
                    out.extend(text[i : i + 3] if keep_strings else (" ", " ", " "))
                    i += 3
                    continue
                if i + 3 < n and text[i + 1] == "\\" and text[i + 3] == "'":
                    out.extend(text[i : i + 4] if keep_strings else (" ", " ", " ", " "))
                    i += 4
                    continue
                out.append(ch)
                i += 1
                continue
            if lang in ("ts", "go"):
                out.append(ch if keep_strings else " ")
                i += 1
                while i < n:
                    c = text[i]
                    if c == "\\" and i + 1 < n:
                        out.append(c if keep_strings else " ")
                        out.append(text[i + 1] if keep_strings else ("\n" if text[i + 1] == "\n" else " "))
                        i += 2
                        continue
                    out.append(c if keep_strings else ("\n" if c == "\n" else " "))
                    i += 1
                    if c == "'" or c == "\n":
                        break
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _balanced_header(clean: str, start: int, stop_chars: str = "{;", *, stop_nl_after_paren: bool = False) -> str:
    """Scan declaration signature from ``start`` up to a top-level stop char across multi-line headers."""
    end = min(len(clean), start + _MAX_HEADER_SCAN)
    paren = 0
    bracket = 0
    angle = 0
    seen_paren = False
    i = start
    while i < end:
        ch = clean[i]
        if ch == "(":
            paren += 1
            seen_paren = True
        elif ch == ")" and paren > 0:
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]" and bracket > 0:
            bracket -= 1
        elif ch == "<" and paren == 0 and bracket == 0:
            angle += 1
        elif ch == ">" and angle > 0 and (i == start or clean[i - 1] != "="):
            angle -= 1
        elif paren == 0 and bracket == 0 and angle == 0:
            if ch in stop_chars:
                break
            if stop_nl_after_paren and seen_paren and ch == "\n":
                break
        i += 1
    return _norm_ws(clean[start:i])


def _ts_reexported_locals(clean: str) -> set[str]:
    names: set[str] = set()
    for match in _TS_EXPORT_LIST_RE.finditer(clean):
        if match.group(2):
            continue  # `export { a } from './other'` re-exports from another file
        for raw in match.group(1).split(","):
            item = raw.strip()
            if not item:
                continue
            if item.startswith("type "):
                item = item[5:].strip()
            local = re.split(r"\s+as\s+", item)[0].strip()
            if local and re.fullmatch(r"[A-Za-z_$][\w$]*", local):
                names.add(local)
    return names


def exported_signatures(path: str, text: str) -> dict[str, str]:
    """Map exported/public symbol names in ``path`` to normalized signature headers."""
    lang = language_for(path)
    if lang is None:
        return {}
    clean = _strip_comments_and_strings(text, lang)
    out: dict[str, str] = {}
    if lang == "ts":
        for match in _TS_DECL_START_RE.finditer(clean):
            kind, name = match.group(1), match.group(2)
            sig = _balanced_header(clean, match.end(), "{;")
            if kind in ("const", "let", "var") and "=" in sig and "=>" not in sig:
                sig = _norm_ws(sig.split("=", 1)[0])
            out[name] = f"{kind} {sig}".strip()
        for match in _TS_EXPORT_LIST_RE.finditer(clean):
            from_mod = match.group(2) or ""
            for raw in match.group(1).split(","):
                item = raw.strip()
                if not item:
                    continue
                if item.startswith("type "):
                    item = item[5:].strip()
                parts = re.split(r"\s+as\s+", item)
                exported = parts[-1].strip()
                if exported and re.fullmatch(r"[A-Za-z_$][\w$]*", exported):
                    out.setdefault(exported, f"export-list:{from_mod}" if from_mod else "export-list")
        for idx, match in enumerate(_TS_EXPORT_DEFAULT_RE.finditer(clean)):
            out.setdefault(f"__default_{idx}", _norm_ws(match.group(1)))
        for idx, match in enumerate(_TS_EXPORT_STAR_RE.finditer(clean)):
            out[f"__star_{idx}"] = _norm_ws(match.group(0))
        return out
    if lang == "go":
        for match in _GO_FUNC_START_RE.finditer(clean):
            recv, name = match.group(1), match.group(2)
            sig = _balanced_header(clean, match.end(), "{", stop_nl_after_paren=True)
            key = f"{recv}.{name}" if recv else name
            out[key] = sig
        for match in _GO_TOP_DECL_RE.finditer(clean):
            name, tail = match.group(1), _norm_ws(match.group(2))
            if "=" in tail:
                tail = _norm_ws(tail.split("=", 1)[0])
            out[name] = tail
        for block in _GO_GROUP_BLOCK_RE.finditer(clean):
            kind, body = block.group(1), block.group(2)
            for item in _GO_GROUP_ITEM_RE.finditer(body):
                name = item.group(1)
                tail = _norm_ws(item.group(2))
                if "=" in tail:
                    tail = _norm_ws(tail.split("=", 1)[0])
                out[name] = f"{kind} {tail}".strip()
        return out
    if lang == "rust":
        for match in _RUST_DECL_START_RE.finditer(clean):
            kind, name = match.group(1), match.group(2)
            sig = _balanced_header(clean, match.end(), "{;")
            if kind in ("const", "static") and "=" in sig:
                sig = _norm_ws(sig.split("=", 1)[0])
            out[name] = f"{kind} {sig}".strip()
        for idx, match in enumerate(_RUST_PUB_USE_RE.finditer(clean)):
            out[f"__pub_use_{idx}"] = _norm_ws(match.group(1))
        return out
    return out


def _classify_block(header: str, lang: str, *, in_impl: bool, reexported: set[str]) -> str:
    """Classify a `{ ... }` block header as `'func_body'`, `'private_block'`, `'impl_block'`, or `'unsafe'`."""
    h = _norm_ws(header)
    if not h:
        return "unsafe"
    if lang == "ts":
        if re.search(r"\bexport\b", h):
            if re.search(r"\b(interface|enum|type|class|namespace)\b", h):
                return "unsafe"
            if re.search(r"\bfunction\b", h) or "=>" in h:
                return "func_body"
            return "unsafe"
        if re.search(r"\bfunction\b", h) or "=>" in h:
            return "func_body"
        m = _TS_LOCAL_DECL_NAME_RE.match(h)
        if m and m.group(1) not in reexported:
            return "private_block"
        return "unsafe"
    if lang == "go":
        if h.startswith("func ") or h.startswith("func("):
            return "func_body"
        if _GO_PRIVATE_DECL_RE.match(h) and not re.match(r"^(?:type|const|var)\s*\(", h):
            return "private_block"
        return "unsafe"
    if lang == "rust":
        if in_impl:
            return "func_body" if re.search(r"\bfn\s+[A-Za-z_]\w*", h) else "unsafe"
        if re.match(r"^(?:unsafe\s+)?impl\b", h):
            return "impl_block"
        if _RUST_PUB_TOKEN_RE.search(h):
            if re.search(r"\b(struct|enum|trait|mod)\b", h):
                return "unsafe"
            if re.search(r"\bfn\s+[A-Za-z_]\w*", h):
                return "func_body"
            return "unsafe"
        if re.search(r"\bfn\s+[A-Za-z_]\w*", h):
            return "func_body"
        if re.match(r"^(?:struct|enum|const|static|type)\s+[A-Za-z_]\w*", h):
            return "private_block"
        return "unsafe"
    return "unsafe"


def _safe_body_lines(text: str, lang: str) -> tuple[set[int], bool]:
    """Return 0-based line indices that are provably private or strictly inside a function body.

    Returns ``(safe_lines, balanced)``. When ``balanced`` is ``False``, callers
    must fail open to ``True``.
    """
    clean = _strip_comments_and_strings(text, lang)
    lines = clean.splitlines()
    reexported = _ts_reexported_locals(clean) if lang == "ts" else set()
    safe: set[int] = set()
    depth = 0
    paren_depth = 0
    # Stack entries: (kind, open_depth, header_line)
    stack: list[tuple[str, int, int]] = []
    header_parts: list[str] = []

    def _in_safe_block() -> bool:
        for kind, _od, _hl in reversed(stack):
            if kind in ("func_body", "private_block"):
                return True
            if kind == "unsafe":
                return False
        return False

    def _top_kind() -> str:
        return stack[-1][0] if stack else ""

    for idx, line in enumerate(lines):
        stripped = line.strip()
        start_depth = depth
        start_paren = paren_depth
        start_safe = _in_safe_block()
        opened_here = False
        closed_to_owner = False

        # Scan characters on this line to track brace/paren transitions.
        for ch in line:
            if ch == "(":
                paren_depth += 1
            elif ch == ")":
                paren_depth -= 1
                if paren_depth < 0:
                    return set(), False
            elif ch == "{":
                if depth == 0:
                    pre = line.split("{", 1)[0]
                    pre_l = pre.lstrip()
                    if pre_l.startswith(("func ", "func(", "export ", "pub ", "pub(", "impl ", "unsafe impl ")):
                        header_text = pre
                    else:
                        header_text = " ".join((*header_parts, pre))
                    kind = _classify_block(header_text, lang, in_impl=False, reexported=reexported)
                    stack.append((kind, 1, idx))
                    header_parts.clear()
                    opened_here = True
                elif depth == 1 and _top_kind() == "impl_block":
                    pre = line.split("{", 1)[0]
                    pre_l = pre.lstrip()
                    header_text = pre if pre_l.startswith(("pub ", "pub(", "fn ", "async fn ", "unsafe fn ")) else " ".join((*header_parts, pre))
                    kind = _classify_block(header_text, lang, in_impl=True, reexported=reexported)
                    stack.append((kind, 2, idx))
                    header_parts.clear()
                    opened_here = True
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    return set(), False
                while stack and depth < stack[-1][1]:
                    popped = stack.pop()
                    if popped[0] in ("func_body", "private_block", "impl_block"):
                        closed_to_owner = True
                    header_parts.clear()
            elif ch == ";" and (depth == 0 or (depth == 1 and _top_kind() == "impl_block")):
                header_parts.clear()

        if (depth == 0 or (depth == 1 and _top_kind() == "impl_block")) and not opened_here and not closed_to_owner:
            if stripped and not stripped.startswith(("package ", "import ")):
                header_parts.append(stripped)

        # A line is strictly inside a safe function/private body when it began
        # inside one, did not close that block, and does not itself introduce a
        # public/exported item.
        if start_safe and not closed_to_owner:
            if lang == "ts" and re.search(r"\bexport\b", line):
                continue
            if lang == "rust" and _RUST_PUB_TOKEN_RE.search(line):
                continue
            safe.add(idx)
            continue

        # Single-line private top-level statements (at depth 0, outside grouped parens).
        if start_depth == 0 and depth == 0 and start_paren == 0 and paren_depth == 0 and not opened_here and not closed_to_owner:
            if not stripped:
                safe.add(idx)
                continue
            if lang == "ts":
                if not re.search(r"\bexport\b", stripped):
                    m = _TS_LOCAL_DECL_NAME_RE.match(stripped)
                    if m and m.group(1) not in reexported:
                        safe.add(idx)
            elif lang == "go":
                if _GO_PRIVATE_DECL_RE.match(stripped):
                    safe.add(idx)
            elif lang == "rust":
                if not _RUST_PUB_TOKEN_RE.search(stripped) and re.match(
                    r"^(?:const|static|type)\s+[A-Za-z_]\w*", stripped
                ):
                    safe.add(idx)

    return safe, (depth == 0 and paren_depth == 0)


def _same_inline_func_header(before_line: str, after_line: str, lang: str) -> bool:
    """True when a 1-line edit changed only the body after `{` of an identical function header."""
    if "{" not in before_line or "}" not in before_line or "{" not in after_line or "}" not in after_line:
        return False
    b_clean = _strip_comments_and_strings(before_line, lang)
    a_clean = _strip_comments_and_strings(after_line, lang)
    b_head, _, b_rest = b_clean.partition("{")
    a_head, _, a_rest = a_clean.partition("{")
    if _norm_ws(b_head) != _norm_ws(a_head):
        return False
    if b_rest.count("{") != b_rest.count("}") - 1 or a_rest.count("{") != a_rest.count("}") - 1:
        return False
    kind = _classify_block(b_head, lang, in_impl=False, reexported=set())
    if kind != "func_body":
        return False
    if lang == "ts" and (re.search(r"\bexport\b", b_rest) or re.search(r"\bexport\b", a_rest)):
        return False
    if lang == "rust" and (_RUST_PUB_TOKEN_RE.search(b_rest) or _RUST_PUB_TOKEN_RE.search(a_rest)):
        return False
    return True


def has_public_symbol_change(path: str, before: str, after: str) -> bool:
    """True unless every edit is provably private or strictly inside an unchanged function body."""
    lang = language_for(path)
    if lang is None:
        return True
    if before == after:
        return False
    if exported_signatures(path, before) != exported_signatures(path, after):
        return True
    before_safe, before_ok = _safe_body_lines(before, lang)
    after_safe, after_ok = _safe_body_lines(after, lang)
    if not (before_ok and after_ok):
        return True
    before_lines = before.splitlines()
    after_lines = after.splitlines()
    matcher = difflib.SequenceMatcher(None, before_lines, after_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if (
            tag == "replace"
            and i2 - i1 == 1
            and j2 - j1 == 1
            and _same_inline_func_header(before_lines[i1], after_lines[j1], lang)
        ):
            continue
        if any(idx not in before_safe for idx in range(i1, i2)):
            return True
        if any(idx not in after_safe for idx in range(j1, j2)):
            return True
    return False


def _display(path: str, root: str | None) -> str:
    if root:
        return workspace_relative(path, root)
    return PurePath(path).as_posix()


def _named_lines(note: str) -> set[str]:
    named: set[str] = set()
    for line in note.splitlines() if isinstance(note, str) else ():
        location, _, rest = line.partition(": ")
        path, _, number = location.rpartition(":")
        if rest and path and number.isdigit():
            named.add(location)
    return named


def _module_stem(path: str) -> str:
    base = os.path.basename(path)
    stem, _ = os.path.splitext(base)
    if stem in ("index", "mod", "lib"):
        parent = os.path.basename(os.path.dirname(path))
        return parent or stem
    return stem


def _walk_lang_files(root: str, suffixes: tuple[str, ...], deadline: float) -> list[str]:
    found: list[str] = []
    real_root = os.path.realpath(root)
    for dirpath, dirnames, filenames in os.walk(real_root, followlinks=False):
        if time.monotonic() >= deadline or len(found) >= MAX_SCAN_FILES:
            break
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in _PRUNE_DIRS
            and not d.startswith(".")
            and not os.path.islink(os.path.join(dirpath, d))
        )
        for fname in sorted(filenames):
            if not fname.lower().endswith(suffixes):
                continue
            full = os.path.join(dirpath, fname)
            if os.path.islink(full):
                continue
            if not inside(os.path.realpath(full), real_root):
                continue
            found.append(full)
            if len(found) >= MAX_SCAN_FILES:
                break
    return found


def _read_text(path: str) -> str | None:
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return None


def _line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _resolve_ts_spec(candidate: str, spec: str, targets: Mapping[str, set[str]]) -> str | None:
    """Resolve a relative TS/JS import specifier from ``candidate`` to a canonical edited target path."""
    base = os.path.normpath(os.path.join(os.path.dirname(candidate), spec))
    probes: list[str] = [base]
    # TypeScript ESM often imports `./util.js` while the source file on disk is `./util.ts`.
    stem_no_ext = base
    lowered = base.lower()
    for js_ext in _TS_JS_SWAP:
        if lowered.endswith(js_ext):
            stem_no_ext = base[: -len(js_ext)]
            break
    for ext in TS_SUFFIXES:
        probes.append(stem_no_ext + ext)
        probes.append(os.path.join(base, "index" + ext))
    for probe in probes:
        real = os.path.realpath(probe)
        if real in targets:
            return real
    return None


def _scan_ts_importers(
    candidate: str,
    text: str,
    removed_by_path: Mapping[str, set[str]],
    root: str | None,
) -> list[tuple[str, int, str]]:
    rows: list[tuple[str, int, str]] = []
    shown = _display(candidate, root)
    for match in _TS_IMPORT_RE.finditer(text):
        spec = match.group(2)
        if not spec.startswith("."):
            continue
        target_path = _resolve_ts_spec(candidate, spec, removed_by_path)
        if target_path is None:
            continue
        removed = removed_by_path[target_path]
        line = _line_number_at(text, match.start())
        for raw in match.group(1).split(","):
            item = raw.strip()
            if not item:
                continue
            if item.startswith("type "):
                item = item[5:].strip()
            imported = re.split(r"\s+as\s+", item)[0].strip()
            if imported in removed:
                rows.append((
                    shown,
                    line,
                    f"`import {{ {imported} }} from '{spec}'`: {_display(target_path, root)} no longer exports `{imported}`",
                ))
    return rows


def _rust_clause_targets_module(clause: str, candidate: str, target_path: str, stem: str) -> bool:
    """True only when a Rust ``use`` clause plausibly imports from ``target_path``."""
    base = os.path.basename(target_path)
    target_dir = os.path.dirname(target_path)
    cand_dir = os.path.dirname(candidate)
    if base in ("lib.rs", "main.rs"):
        # Direct crate-root import (`crate::sym` or `crate::{a, b}`), not `crate::other_mod::sym`.
        stripped = _norm_ws(clause)
        if stripped.startswith("crate::"):
            tail = stripped[len("crate::") :]
            return "::" not in tail.split("{", 1)[0]
        if cand_dir != target_dir and stripped.startswith("super::"):
            tail = stripped[len("super::") :]
            return "::" not in tail.split("{", 1)[0]
        return False
    # Named module file (`foo.rs` or `foo/mod.rs`): require `stem` as an explicit path segment.
    if re.search(rf"(?:^|::){re.escape(stem)}(?:::|$)", clause):
        return True
    # Child module importing from its parent `mod.rs` via `super::sym` or `super::{...}`.
    if base == "mod.rs" and os.path.dirname(cand_dir) == target_dir:
        stripped = _norm_ws(clause)
        if stripped.startswith("super::"):
            tail = stripped[len("super::") :]
            return "::" not in tail.split("{", 1)[0]
    return False


def _scan_rust_importers(
    candidate: str,
    text: str,
    removed_entries: list[tuple[str, str, set[str]]],
    root: str | None,
) -> list[tuple[str, int, str]]:
    rows: list[tuple[str, int, str]] = []
    shown = _display(candidate, root)
    for match in _RUST_USE_RE.finditer(text):
        clause = match.group(1)
        line = _line_number_at(text, match.start())
        for stem, target_path, removed in removed_entries:
            if not _rust_clause_targets_module(clause, candidate, target_path, stem):
                continue
            for sym in sorted(removed):
                if re.search(rf"(?:::|\{{[^}}]*\b){re.escape(sym)}\b", clause):
                    rows.append((
                        shown,
                        line,
                        f"`use {_norm_ws(clause)}`: {_display(target_path, root)} no longer exports `{sym}`",
                    ))
    return rows


def _scan_go_importers(
    candidate: str,
    text: str,
    removed_entries: list[tuple[str, str, str, set[str]]],
    root: str | None,
) -> list[tuple[str, int, str]]:
    rows: list[tuple[str, int, str]] = []
    shown = _display(candidate, root)
    cand_dir = os.path.dirname(candidate)
    for pkg, target_path, target_dir, removed in removed_entries:
        same_pkg = cand_dir == target_dir
        if not same_pkg and f'/{pkg}"' not in text and f'"{pkg}"' not in text:
            continue
        for sym in sorted(removed):
            pattern = re.compile(rf"\b{re.escape(sym)}\b" if same_pkg else rf"\b{re.escape(pkg)}\.{re.escape(sym)}\b")
            for hit in pattern.finditer(text):
                line = _line_number_at(text, hit.start())
                rows.append((
                    shown,
                    line,
                    f"`{sym if same_pkg else f'{pkg}.{sym}'}`: {_display(target_path, root)} no longer exports `{sym}`",
                ))
                if len(rows) >= MAX_NOTE_ROWS * 4:
                    return rows
    return rows


def format_note(rows: list[tuple[str, int, str]]) -> str:
    if not rows:
        return ""
    ordered = sorted(set(rows))
    shown = ordered[:MAX_NOTE_ROWS]
    lines = ["OMH export check: a file you edited removed an export still referenced elsewhere:"]
    lines += [f"{path}:{line}: {finding}" for path, line, finding in shown]
    if len(shown) < len(ordered):
        lines.append(f"... and {len(ordered) - len(shown)} more")
    lines.append("Update or remove each stale import/reference.")
    return "\n".join(lines)


def round_end_note(
    session_id: str,
    changed_paths: object,
    snapshots: Mapping[str, str],
    reported: str = "",
    root: str | None = None,
) -> str:
    """``pre_verify`` attempt 0: stale TS/JS/Go/Rust imports for removed exports, or ``""``."""
    if not root or not snapshots or not isinstance(changed_paths, (list, tuple)):
        return ""
    started = time.monotonic()
    deadline = started + SCAN_BUDGET_SECONDS
    edited_set: set[str] = set()
    ts_removed: dict[str, set[str]] = {}
    rust_removed: list[tuple[str, str, set[str]]] = []
    go_removed: list[tuple[str, str, str, set[str]]] = []
    for item in changed_paths:
        if not isinstance(item, str) or not item.strip():
            continue
        path = os.path.realpath(item if os.path.isabs(item) else os.path.join(root, item))
        lang = language_for(path)
        if lang is None or path not in snapshots:
            continue
        edited_set.add(path)
        after = _read_text(path)
        if after is None:
            continue
        before = snapshots[path]
        removed = {
            name
            for name in set(exported_signatures(path, before)) - set(exported_signatures(path, after))
            if len(name) >= _MIN_SYMBOL_LEN and "." not in name and not name.startswith("__")
        }
        if not removed:
            continue
        if lang == "ts":
            ts_removed.setdefault(path, set()).update(removed)
        elif lang == "rust":
            rust_removed.append((_module_stem(path), path, removed))
        elif lang == "go":
            pkg_match = _GO_PACKAGE_RE.search(before) or _GO_PACKAGE_RE.search(after)
            pkg = pkg_match.group(1) if pkg_match else os.path.basename(os.path.dirname(path))
            if pkg:
                go_removed.append((pkg, path, os.path.dirname(path), removed))
    if not (ts_removed or rust_removed or go_removed):
        return ""
    rows: list[tuple[str, int, str]] = []
    if ts_removed:
        for cand in _walk_lang_files(root, TS_SUFFIXES, deadline):
            if cand in edited_set:
                continue
            if time.monotonic() >= deadline:
                break
            text = _read_text(cand)
            if text:
                rows.extend(_scan_ts_importers(cand, _strip_comments_and_strings(text, "ts", keep_strings=True), ts_removed, root))
    if rust_removed and time.monotonic() < deadline:
        for cand in _walk_lang_files(root, RUST_SUFFIXES, deadline):
            if cand in edited_set:
                continue
            if time.monotonic() >= deadline:
                break
            text = _read_text(cand)
            if text:
                rows.extend(_scan_rust_importers(cand, _strip_comments_and_strings(text, "rust", keep_strings=True), rust_removed, root))
    if go_removed and time.monotonic() < deadline:
        for cand in _walk_lang_files(root, GO_SUFFIXES, deadline):
            if cand in edited_set:
                continue
            if time.monotonic() >= deadline:
                break
            text = _read_text(cand)
            if text:
                rows.extend(_scan_go_importers(cand, _strip_comments_and_strings(text, "go", keep_strings=True), go_removed, root))
    named = _named_lines(reported)
    rows = [row for row in rows if f"{row[0]}:{row[1]}" not in named]
    if rows:
        _LOG.info(
            "lang_check round_end session=%s rows=%d ms=%d",
            session_id,
            len(rows),
            (time.monotonic() - started) * 1000,
        )
    return format_note(rows)

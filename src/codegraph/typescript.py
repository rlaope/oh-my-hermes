"""Static TypeScript and JavaScript module links and candidate usage lines, without a JS runtime.

This is a lexical subset. Only relative imports and re-exports resolve, and a
call-shaped use of an imported name may be shadowed. Never execute a project
parser, follow tsconfig aliases, or infer an edge from dynamic import().
"""
from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Any

from .sources import read_source

TS_SUFFIXES = (".ts", ".tsx")
JS_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs")
SUFFIXES = TS_SUFFIXES + JS_SUFFIXES
_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
_MODULE = re.compile(r"""['"]([@./\w$~-]+)['"]""")
# Consume comments and complete literals before looking for identifiers.
_LEX = re.compile(
    r"""//[^\n]*|/\*.*?(?:\*/|\Z)|`(?:\\.|[^`\\])*(?:`|\Z)"""
    r"""|"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\Z)|'(?:\\.|[^'\\\n])*(?:'|(?=\n)|\Z)"""
    r"""|[A-Za-z_$][\w$]*|\S""",
    re.DOTALL,
)


def is_typescript_test(path: str) -> bool:
    return path.endswith(SUFFIXES) and (
        path.rsplit(".", 1)[0].endswith((".test", ".spec"))
        or path.startswith("__tests__/") or "/__tests__/" in path
    )


def is_typescript_source(name: str, directories: tuple[str, ...]) -> bool:
    return (
        name.endswith(SUFFIXES)
        and not name.endswith((".d.ts", ".generated.ts", ".generated.tsx"))
        and {"generated", "__generated__", ".next", "coverage"}.isdisjoint(directories)
    )


def resolve_typescript_import(source: str, module: str, paths: set[str]) -> str | None:
    if not module.startswith(("./", "../")):
        return None
    stem = posixpath.normpath(posixpath.join(posixpath.dirname(source), module))
    if stem.endswith(TS_SUFFIXES):
        return stem if stem in paths else None
    if stem.endswith(JS_SUFFIXES):
        # TypeScript projects commonly spell .ts source as .js in ESM.
        if source.endswith(TS_SUFFIXES) and stem.endswith((".js", ".jsx")):
            for ext in TS_SUFFIXES:
                candidate = posixpath.splitext(stem)[0] + ext
                if candidate in paths:
                    return candidate
        return stem if stem in paths else None
    for base in (stem, posixpath.join(stem, "index")):
        for suffix in (SUFFIXES if source.endswith(TS_SUFFIXES) else JS_SUFFIXES + TS_SUFFIXES):
            if base + suffix in paths:
                return base + suffix
    return None


def _tokens(source: str, lexer: re.Pattern[str] = _LEX) -> tuple[list[str], list[int]]:
    words: list[str] = []
    lines: list[int] = []
    offset, line = 0, 1
    for match in lexer.finditer(source):
        word = match.group()
        if word.startswith(("//", "/*")):
            continue
        line += source.count("\n", offset, match.start())
        offset = match.start()
        words.append(word)
        lines.append(line)
    return words, lines


def _module_clause(words: list[str], start: int) -> tuple[str, list[str]]:
    """Read a literal, or a default, namespace or named clause ending in from."""
    i = start + 1
    if i >= len(words):
        return "", []
    if words[start] == "import" and (literal := _MODULE.fullmatch(words[i])):
        return literal[1], []
    names = []
    if words[i] == "type":
        i += 1
    if i >= len(words):
        return "", []
    if words[start] == "import" and _IDENTIFIER.fullmatch(words[i]):
        names.append(words[i])
        i += 1
        if i < len(words) and words[i] == ",":
            i += 1
    if i < len(words) and words[i] == "*":
        i += 1
        if i + 1 < len(words) and words[i] == "as":
            names.append(words[i + 1])
            i += 2
    elif i < len(words) and words[i] == "{":
        i += 1
        while i < len(words) and words[i] != "}":
            if words[i] != "," and not _IDENTIFIER.fullmatch(words[i]):
                return "", []
            if _IDENTIFIER.fullmatch(words[i]) and words[i + 1:i + 2] in ([","], ["}"]):
                names.append(words[i])
            i += 1
        i += 1
    elif not names:
        return "", []
    if i + 1 < len(words) and words[i] == "from" and (literal := _MODULE.fullmatch(words[i + 1])):
        return literal[1], names
    return "", []


def top_level(words: list[str]):
    depth = 0
    for i, word in enumerate(words):
        if not depth:
            yield i, word
        if word in {"{", "(", "["}:
            depth += 1
        elif word in {"}", ")", "]"}:
            depth = max(0, depth - 1)


def scan_typescript_file(
    path: Path, *, rel_path: str, primary_module: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    try:
        source = read_source(path)
    except (OSError, UnicodeDecodeError) as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    words, lines = _tokens(source)
    imports: list[dict[str, Any]] = []
    symbols: list[dict[str, Any]] = []
    bindings: dict[str, dict[str, Any]] = {}
    javascript = rel_path.endswith(JS_SUFFIXES)
    for i, word in top_level(words):
        if javascript and word == "require" and words[i + 1:i + 2] == ["("] and words[i + 3:i + 4] == [")"]:
            if (not i or words[i - 1] != ".") and (literal := _MODULE.fullmatch(words[i + 2])):
                imports.append({"module": literal[1], "kind": "require", "line": lines[i]})
        elif javascript and word == "exports" and words[i + 1:i + 2] == ["."] and words[i + 3:i + 4] == ["="]:
            name = words[i + 2]
            if _IDENTIFIER.fullmatch(name):
                symbols.append({"name": name, "kind": "export", "path": rel_path, "line": lines[i],
                                "qualified_name": f"{primary_module}:{name}"})
        elif word in {"import", "export"}:
            # A static declaration begins a statement, unlike obj.import or import().
            if i and lines[i] == lines[i - 1] and words[i - 1] not in {";", "}"}:
                continue
            module, names = _module_clause(words, i)
            if module:
                item = {"module": module, "kind": "re_export" if word == "export" else "import", "line": lines[i]}
                imports.append(item)
                if word == "import":
                    bindings.update(dict.fromkeys(names, item))
        elif word in {"class", "function", "interface", "enum", "const", "let", "var", "type"} and i + 1 < len(words):
            name = words[i + 1]
            if _IDENTIFIER.fullmatch(name) and (word != "type" or words[i + 2:i + 3] == ["="]):
                symbols.append({
                    "name": name, "kind": word, "path": rel_path, "line": lines[i],
                    "qualified_name": f"{primary_module}:{name}",
                })
    for i, word in enumerate(words):
        if word not in bindings or (i and words[i - 1] == "."):
            continue
        if (
            words[i + 1:i + 2] == ["("]
            or (words[i + 1:i + 2] == ["."] and words[i + 3:i + 4] == ["("])
            or (i and words[i - 1] == "<" and word[0].isupper())
        ):
            calls = bindings[word].setdefault("call_lines", [])
            if len(calls) < 2 and lines[i] not in calls:
                calls.append(lines[i])
    return imports, symbols, ""

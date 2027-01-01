"""Lexical Dart declarations and repository-local library links, without a Dart SDK.

Only directives with a literal URI resolve, and `package:` only to a package
whose pubspec.yaml is in the repository. Class members, build configuration
and code that a generator would write are not read.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
import posixpath
import re
from typing import Any

from .sources import read_source

DART_SUFFIX = ".dart"
_GENERATED = tuple(
    f".{kind}.dart" for kind in ("g", "gr", "freezed", "mocks", "pb", "pbenum", "pbgrpc", "pbjson")
)
_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
_URI = re.compile(r"""r?(?P<quote>['"])([^'"$\\\n]+)(?P=quote)""")
_PACKAGE_NAME = re.compile(r"""(?m)^name:[ \t]*['"]?([A-Za-z_]\w*)""")
_QUOTES = ("'''", '"""', "'", '"')
# An opening quote or comment is a token of its own: `_end` finds where it
# closes, since both nest in Dart.
_TOKEN = re.compile(
    r"""\A\#![^\n]*|//[^\n]*|/\*"""
    r"""|r(?:'{3}.*?(?:'{3}|\Z)|"{3}.*?(?:"{3}|\Z)|'[^'\n]*'?|"[^"\n]*"?)"""
    r"""|'{3}|"{3}|'|"|[A-Za-z_$][\w$]*|\d[\w.]*|=>|\S""",
    re.DOTALL,
)
_COMMENT = re.compile(r"/\*|\*/")
_WITH_MEMBERS = {"class", "mixin", "enum", "extension", "extension_type"}
_IN_STRING = {
    quote: re.compile(r"\\.|\$\{|" + quote + (r"|\n" if len(quote) == 1 else ""), re.DOTALL) for quote in _QUOTES
}
_MEMBER_MODIFIERS = {"abstract", "augment", "covariant", "external", "late", "static"}
_CLASS_MODIFIERS = {"abstract", "base", "sealed", "interface", "final", "mixin", "augment"}


def is_dart_test(path: str) -> bool:
    return path.endswith("_test.dart")


def is_dart_source(name: str) -> bool:
    return name.endswith(DART_SUFFIX) and not name.endswith(_GENERATED)


def _string_end(source: str, at: int, quote: str) -> int:
    """The offset after a string whose opening quote ends at `at`, through any `${...}` in it."""
    while match := _IN_STRING[quote].search(source, at):
        at = match.end()
        if match.group() == quote:
            return at
        if match.group() == "\n":
            return at - 1
        depth = int(match.group() == "${")
        while depth:
            token = _TOKEN.search(source, at)
            if token is None:
                return len(source)
            at = _end(source, token)
            depth += (token.group() == "{") - (token.group() == "}")
    return len(source)


def _end(source: str, token: re.Match[str]) -> int:
    word, at = token.group(), token.end()
    if word in _QUOTES:
        return _string_end(source, at, word)
    depth = int(word == "/*")
    while depth:
        match = _COMMENT.search(source, at)
        if match is None:
            return len(source)
        at = match.end()
        depth += 1 if match.group() == "/*" else -1
    return at


def _tokens(source: str) -> tuple[list[str], list[int]]:
    words: list[str] = []
    lines: list[int] = []
    at, offset, line = 0, 0, 1
    while token := _TOKEN.search(source, at):
        at = _end(source, token)
        if token.group().startswith(("//", "/*", "#!")):
            continue
        line += source.count("\n", offset, token.start())
        offset = token.start()
        words.append(source[offset:at])
        lines.append(line)
    return words, lines


def _heads(words: list[str]) -> Iterator[list[int]]:
    """The tokens of each top-level statement, up to its body or value.

    Text inside brackets is left out, the opening bracket kept. A block ends a
    statement unless the statement gives a value, which runs to its semicolon.
    """
    head: list[int] = []
    depth = angles = 0
    in_head, has_value = True, False
    for i, word in enumerate(words):
        if not depth:
            if in_head and word == "<":
                angles += 1
            elif in_head and word == ">":
                angles = max(0, angles - 1)
            elif in_head and not angles:
                head.append(i)
            has_value = has_value or word in {"=", "=>"}
            in_head = in_head and word not in {"=", "=>", "{", ";"}
        if word in {"{", "(", "["}:
            depth += 1
            continue
        if word in {"}", ")", "]"}:
            depth = max(0, depth - 1)
        if not depth and (word == ";" or (word == "}" and not has_value)):
            yield head
            head, angles, in_head, has_value = [], 0, True, False


def _members(words: list[str], head: list[int], name: str) -> Iterator[tuple[str, int]]:
    """The methods, getters and setters of the class whose statement head ends at its `{`."""
    begin = head[-1] + 1
    depth = 1
    for end in range(begin, len(words)):
        depth += (words[end] in {"{", "(", "["}) - (words[end] in {"}", ")", "]"})
        if not depth:
            break
    else:
        return
    inside = words[begin:end]
    if "enum" in (words[i] for i in head):  # its values come first, up to a semicolon
        depth = first = 0
        for first, word in enumerate(inside, 1):
            depth += (word in {"{", "(", "["}) - (word in {"}", ")", "]"})
            if word == ";" and not depth:
                break
        begin += first
        inside = inside[first:]
    for member in _heads(inside):
        text = [inside[i] for i in member]
        try:
            start = _after_annotations(text)
            while text[start] in _MEMBER_MODIFIERS and _IDENTIFIER.fullmatch(text[start + 1]):
                start += 1
            if text[start] in {"factory", "const"} or "operator" in text:
                continue
            found = _declared(text, start)
        except IndexError:
            continue
        # A name before its parameters that is the class's own, or follows a dot, is a constructor.
        if found and found[1] in {"function", "getter", "setter"} and text[found[0]] != name and text[found[0] - 1] != ".":
            yield text[found[0]], begin + member[found[0]]


def _after_annotations(words: list[str]) -> int:
    """The position after any `@name`, `@library.name` and `@name(...)`."""
    start = 0
    while words[start] == "@":
        start += 2
        while words[start] == ".":
            start += 2
        start += words[start] == "("
    return start


def _declared(words: list[str], start: int) -> tuple[int, str] | None:
    """The position of the name a statement head declares from `start` on, and its kind."""
    first = start
    kind = words[start]
    while words[start] in _CLASS_MODIFIERS and words[start + 1] in _CLASS_MODIFIERS | {"class"}:
        start += 1
        kind = words[start]
    if kind in {"class", "mixin", "enum"}:
        return start + 1, kind
    if kind == "extension":
        if words[start + 1] == "type" and words[start + 2] != "on":
            return start + 2 + (words[start + 2] == "const"), "extension_type"
        return None if words[start + 1] == "on" else (start + 1, kind)
    # A function or variable has no keyword of its own: its name is the last
    # one before the parameters or the value. `Function(...)` and a record
    # `(...)` are part of a type.
    name = -1
    for i in range(first, len(words)):
        word = words[i]
        if word == "get" and _IDENTIFIER.fullmatch(words[i + 1]):
            return i + 1, "getter"
        if word == "(":
            if name >= first and name == i - 1 and words[name] != "Function":
                if words[first] == "typedef":
                    return name, "typedef"
                return name, "setter" if name > first and words[name - 1] == "set" else "function"
            name = -1
        elif word in {"=", ";", ","}:
            if name <= first:
                return None
            modifiers = words[first:name]
            return name, next((m for m in ("typedef", "const", "final") if m in modifiers), "var")
        elif _IDENTIFIER.fullmatch(word):
            name = i
    return None


def scan_dart_file(
    path: Path, *, rel_path: str, primary_module: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    try:
        source = read_source(path)
    except (OSError, UnicodeDecodeError) as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    words, lines = _tokens(source)
    imports: list[dict[str, Any]] = []
    symbols: list[dict[str, Any]] = []
    for head in _heads(words):
        text = [words[i] for i in head]
        try:
            start = _after_annotations(text)
            directive, following = text[start], text[start + 1]
            if directive == "library":
                continue
            if directive in {"import", "export", "part"} and (following == "of" or following[-1] in "'\""):
                kind = "re_export" if directive == "export" else "part_of" if following == "of" else directive
                # A conditional import names one file per platform. Each is a link.
                imports.extend({"module": uri[2], "kind": kind, "line": lines[i]}
                               for i in head if (uri := _URI.fullmatch(words[i])))
                continue
            found = _declared(text, start)
        except IndexError:  # an unfinished statement
            continue
        if found and _IDENTIFIER.fullmatch(name := text[found[0]]):
            symbols.append({"name": name, "kind": found[1], "path": rel_path, "line": lines[head[found[0]]],
                            "qualified_name": f"{primary_module}:{name}"})
            if found[1] in _WITH_MEMBERS and text[-1] == "{":
                symbols.extend({"name": member, "kind": "method", "path": rel_path, "line": lines[at],
                                "qualified_name": f"{primary_module}:{name}.{member}"}
                               for member, at in _members(words, head, name))
    return imports, symbols, ""


def dart_packages(repo: Path, paths: set[str]) -> dict[str, list[str]]:
    """Map each package name to the directories that declare it, for packages with a scanned file."""
    packages: dict[str, set[str]] = defaultdict(set)
    names: dict[str, str] = {}
    for path in paths:
        if not path.endswith(DART_SUFFIX):
            continue
        directory = posixpath.dirname(path)
        while True:
            if directory not in names:
                try:
                    match = _PACKAGE_NAME.search(read_source(repo / directory / "pubspec.yaml"))
                except (OSError, ValueError):
                    match = None
                names[directory] = match[1] if match else ""
            if names[directory]:
                packages[names[directory]].add(directory)
            if names[directory] or not directory:
                break
            directory = posixpath.dirname(directory)
    return {name: sorted(directories) for name, directories in packages.items()}


def resolve_dart(source: str, uri: str, packages: dict[str, list[str]], paths: set[str]) -> str | None:
    if not uri.startswith("package:"):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(source), uri))
        return target if ":" not in uri and target in paths else None
    name, _, rest = uri.removeprefix("package:").partition("/")
    roots = packages.get(name, [])
    # Two packages may share a name, such as each package's `example` app. The
    # one the file is in wins; otherwise the link is a guess and is left out.
    if around := [root for root in roots if not root or source.startswith(root + "/")]:
        roots = [max(around, key=len)]
    if len(roots) != 1:
        return None
    target = posixpath.normpath(posixpath.join(roots[0], "lib", rest))
    return target if target in paths else None

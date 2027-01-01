"""Lexical Go declarations and links between the files of this repository's modules.

Go imports a package, not a file, and the files of one package use each other
without an import. A link therefore goes from a file that writes a name to the
file that declares it: `cart.New` through the import, `New` within the package.
A method or field of an inferred type is not seen. Build tags are not evaluated.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
import posixpath
import re
from typing import Any

from .sources import read_source

GO_SUFFIX = ".go"
_TOKEN = re.compile(
    r"""//[^\n]*|/\*.*?(?:\*/|\Z)|`[^`]*(?:`|\Z)|"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\Z)|'(?:\\.|[^'\\\n])*'?"""
    r"""|[^\W\d]\w*|\d[\w.]*|:=|\.\.\.|\S""",
    re.DOTALL,
)
_MODULE = re.compile(r'(?m)^\s*module\s+"?([^\s"]+)')
_IMPORT = re.compile(r'[`"]([^`"\s]+)[`"]')
_KEYWORDS = set("""
    break case chan const continue default defer else fallthrough for func go goto if import interface map package
    range return select struct switch type var
""".split())
# The linker needs the names a file uses. They share the cached import list,
# so an edit that uses another name links again, but they are not published.
PRIVATE_GO = {"uses", "package", "init"}


def is_go_test(path: str) -> bool:
    return path.endswith("_test.go")


def _is_name(word: str) -> bool:
    return (word[:1].isalpha() or word[:1] == "_") and word not in _KEYWORDS


def _tokens(source: str) -> tuple[list[str], list[int]]:
    words: list[str] = []
    lines: list[int] = []
    offset, line = 0, 1
    for match in _TOKEN.finditer(source):
        word = match.group()
        if word.startswith(("//", "/*")):
            continue
        line += source.count("\n", offset, match.start())
        offset = match.start()
        words.append(word)
        lines.append(line)
    # Sentinels keep a look past the last word in range.
    return [*words, "", "", ""], [*lines, *[line + 1] * 3]


class _File:
    def __init__(self, words: list[str], lines: list[int]) -> None:
        self.words, self.lines = words, lines
        self.imports: list[dict[str, Any]] = []
        self.symbols: list[tuple[str, str, int]] = []
        self.uses: dict[str, int] = {}
        self._close = self._pairs()
        self._read()

    def _pairs(self) -> dict[int, int]:
        """Where each bracket closes."""
        close: dict[int, int] = {}
        opened: list[int] = []
        for i, word in enumerate(self.words):
            if word in {"(", "{", "["}:
                opened.append(i)
            elif word in {")", "}", "]"} and opened:
                close[opened.pop()] = i
        close.update(dict.fromkeys(opened, len(self.words) - 3))
        return close

    def _read(self) -> None:
        words, close = self.words, self._close
        i = 0
        while i < len(words) - 3:
            word = words[i]
            if word == "package":
                self.imports.append({"module": words[i + 1], "kind": "package", "line": self.lines[i]})
                i += 2
            elif word == "import":
                i = self._imported(i + 1)
            elif word == "func":
                i = self._function(i + 1)
            elif word in {"type", "const", "var"}:
                if words[i + 1] == "(":
                    end = close[i + 1]
                    self._group(i + 2, end, word)
                else:
                    end = self._declared(i + 1, word, len(words) - 3)
                i = end
            else:
                i = close.get(i, i) + 1

    def _imported(self, at: int) -> int:
        words = self.words
        end = self._close[at] if words[at] == "(" else at + 2
        for i in range(at, min(end + 1, len(words))):
            if literal := _IMPORT.fullmatch(words[i]):
                item: dict[str, Any] = {"kind": "import", "module": literal[1], "line": self.lines[i]}
                before = words[i - 1]
                if (_is_name(before) or before == ".") and self.lines[i - 1] == self.lines[i]:
                    item["alias"] = before
                self.imports.append(item)
                if words[at] != "(":
                    return i + 1
        return end + 1 if words[at] == "(" else at + 1

    def _function(self, at: int) -> int:
        words, close = self.words, self._close
        kind, begin = "function", at
        if words[at] == "(":  # the receiver
            kind, at = "method", close[at] + 1
        if not _is_name(words[at]):
            return at + 1
        if words[at] != "_":
            self.symbols.append((words[at], kind, self.lines[at]))
        if words[at] == "init" and kind == "function":
            self.imports.append({"module": "init", "kind": "init", "line": self.lines[at]})
        # Parameters and results, then the body, if it has one on the same line.
        i, scope = at + 1, set(self._parameters(begin) if kind == "method" else ())
        if words[i] == "[":
            scope.update(self._parameters(i))
            i = close[i] + 1
        end = i
        while end < len(words) - 3 and words[end] != "{":
            if words[end] == "(":
                scope.update(self._parameters(end))
                end = close[end] + 1
            elif words[end] in {"interface", "struct"} and words[end + 1] == "{":
                end = close[end + 1] + 1
            elif end > i and self.lines[end] != self.lines[end - 1]:
                break
            else:
                end = close.get(end, end) + 1
        if words[end] == "{":
            end = close[end] + 1
        self._use(begin, at, scope)
        self._use(at + 1, end, scope)
        return end

    def _parameters(self, at: int) -> list[str]:
        """The names before the types in `(a, b int, c ...T)`. A lone `T` is a type."""
        words, end = self.words, self._close[at]
        found, group = [], []
        i = at + 1
        while i < end:
            if _is_name(words[i]) and words[i - 1] in {"(", "[", ","}:
                if words[i + 1] == ",":
                    group.append(words[i])
                elif i + 1 < end and words[i + 1] != ".":
                    found += [*group, words[i]]
                    group = []
                else:
                    group = []
            i = self._close.get(i, i) + 1
        return found

    def _group(self, at: int, end: int, kind: str) -> None:
        while at < end:
            at = max(at + 1, self._declared(at, kind, end))

    def _declared(self, at: int, kind: str, end: int) -> int:
        """Read one specification, up to the end of its line. Return the position after it."""
        words, lines = self.words, self.lines
        names = []
        i = at
        while _is_name(words[i]):
            names.append(i)
            if kind == "type" or words[i + 1] != ",":
                break
            i += 2
        stop = i
        while stop < end:
            after = self._close.get(stop, stop) + 1
            if words[after - 1] == ";":
                break
            # A line that ends in an operator, a comma or an open bracket goes on.
            if lines[after] != lines[after - 1] and (words[after - 1] in {")", "}", "]", "..."}
                                                    or words[after - 1][:1].isalnum()
                                                    or words[after - 1][:1] in {"_", '"', "`", "'"}):
                stop = after
                break
            stop = after
        for i in names:
            what = kind
            if kind == "type":  # past the `[T any]` of a generic one
                shape = words[self._close[i + 1] + 1 if words[i + 1] == "[" else i + 1]
                what = shape if shape in {"interface", "struct"} else kind
            if words[i] != "_":
                self.symbols.append((words[i], what, lines[i]))
        scope = set()
        begin = (names[-1] + 1) if names else at
        if kind == "type" and words[begin] == "[" and _is_name(words[begin + 1]) and words[begin + 2] != "]":
            scope.update(self._parameters(begin))
        self._use(begin, stop, scope)
        return stop

    def _members(self, at: int) -> Iterator[int]:
        """Where a struct or an interface names its fields and methods, not the types it embeds."""
        words, lines, end = self.words, self.lines, self._close[at]
        i = at + 1
        while i < end:
            if _is_name(words[i]) and (words[i - 1] in {"{", ";", ","} or lines[i] != lines[i - 1]):
                j = i
                while words[j + 1] == "," and _is_name(words[j + 2]):
                    j += 2
                if lines[j + 1] == lines[j] and words[j + 1] not in {".", "}", ";", "|"} and words[j + 1][:1] not in {'"', "`"}:
                    yield from range(i, j + 1, 2)
                i = j
            i = self._close.get(i, i) + 1

    def _use(self, begin: int, end: int, scope: set[str]) -> None:
        """Note the names between two positions that no declaration in them binds.

        A name that is bound anywhere in a function counts as its own there.
        """
        words = self.words
        bound, members = set(scope), set()
        for i in range(begin, end):
            word = words[i]
            if word == ":=":
                j = i - 1
                while _is_name(words[j]):
                    bound.add(words[j])
                    if words[j - 1] != ",":
                        break
                    j -= 2
            elif word in {"var", "const", "type"}:
                j = i + 1
                while _is_name(words[j]):
                    bound.add(words[j])
                    if words[j + 1] != ",":
                        break
                    j += 2
            elif word == "func" and words[i + 1] == "(":
                bound.update(self._parameters(i + 1))
            elif word in {"struct", "interface"} and words[i + 1] == "{":
                members.update(self._members(i + 1))
        for i in range(begin, end):
            word = words[i]
            if not _is_name(word) or words[i - 1] == "." or word == "_" or i in members:
                continue
            # `config := config.New()` binds the name only after it used the package.
            if words[i + 1] == "." and words[i + 2][:1].isupper():
                self.uses.setdefault(f"{word}.{words[i + 2]}", self.lines[i])
            if word in bound:
                continue
            # `Name: value` in a literal is a field or a label, `{Name: ...}` rarely a constant key.
            if words[i + 1] != ":" or words[i - 1] in {"case", "["}:
                self.uses.setdefault(word, self.lines[i])


def scan_go(path: Path, *, rel_path: str, primary_module: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    try:
        source = read_source(path)
    except (OSError, UnicodeDecodeError) as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    file = _File(*_tokens(source))
    imports = [*file.imports, *({"module": name, "kind": "uses", "line": line} for name, line in file.uses.items())]
    symbols = [{"name": name, "kind": kind, "path": rel_path, "line": line, "qualified_name": f"{primary_module}:{name}"}
               for name, kind, line in file.symbols]
    return imports, symbols, ""


def go_packages(repo: Path, paths: set[str]) -> dict[str, str]:
    """Map the import path of each scanned directory to it; never fetch dependencies."""
    packages: dict[str, str] = {}
    modules: dict[str, str] = {}
    for directory in sorted({posixpath.dirname(path) for path in paths if path.endswith(GO_SUFFIX)}):
        root = directory
        while True:
            if root not in modules:
                try:
                    match = _MODULE.search(read_source(repo / root / "go.mod"))
                except (OSError, ValueError):
                    match = None
                modules[root] = match[1] if match else ""
            if modules[root] or not root:
                break
            root = posixpath.dirname(root)
        if modules[root]:
            packages[posixpath.normpath(posixpath.join(modules[root], posixpath.relpath(directory or ".", root or ".")))] = directory
    return packages


class GoLinks:
    """Resolve the names every Go file uses against the files of its own and of the imported packages."""

    def __init__(self, entries: dict[str, dict[str, Any]], packages: dict[str, str]) -> None:
        self._entries = entries
        self._packages = packages
        # Directory -> package name -> declared name -> files. Files for two platforms may share a name.
        self._declared: dict[str, dict[str, dict[str, list[str]]]] = defaultdict(
            lambda: defaultdict(lambda: defaultdict(list)))
        self._named: dict[str, str] = {}
        self._files: dict[str, list[str]] = defaultdict(list)
        self._starts: dict[str, list[str]] = defaultdict(list)
        for path, entry in entries.items():
            if not path.endswith(GO_SUFFIX):
                continue
            directory = posixpath.dirname(path)
            package = next((item["module"] for item in entry["imports"] if item["kind"] == "package"), "")
            declared = self._declared[directory][package]
            for symbol in entry["symbols"]:
                # Each file may have its own `init`, which no code can name.
                if symbol["kind"] != "method" and symbol["name"] != "init" and path not in declared[symbol["name"]]:
                    declared[symbol["name"]].append(path)
            if is_go_test(path):
                continue
            self._files[directory].append(path)
            self._named.setdefault(directory, package)
            if any(item["kind"] == "init" for item in entry["imports"]):
                self._starts[directory].append(path)

    def _directory(self, path: str, module: str) -> str | None:
        if module.startswith(("./", "../")):
            where = posixpath.normpath(posixpath.join(posixpath.dirname(path), module))
            return "" if where == "." else where
        return self._packages.get(module)

    def targets(self, path: str) -> dict[str, dict[str, Any]]:
        targets: dict[str, dict[str, Any]] = {}
        imports = self._entries[path]["imports"]
        directory = posixpath.dirname(path)
        package = next((item["module"] for item in imports if item["kind"] == "package"), "")
        opened: dict[str, tuple[dict[str, Any], str]] = {}
        scopes = [self._declared[directory][package]]
        unused: dict[str, dict[str, Any]] = {}
        for item in imports:
            if item["kind"] != "import":
                continue
            where = self._directory(path, item["module"])
            if where not in self._files:
                continue
            alias = item.get("alias") or self._named[where]
            unused[where] = item
            if alias == ".":
                scopes.append(self._public(where))
                unused.pop(where)
            elif alias != "_":
                opened[alias] = item, where
        for item in imports:
            if item["kind"] != "uses":
                continue
            name, _, member = item["module"].partition(".")
            if member:
                if name not in opened:
                    continue
                where = opened[name][1]
                found = self._public(where).get(member, [])
                if found:
                    unused.pop(where, None)
            elif name in opened:
                continue
            else:
                found = next((scope[name] for scope in scopes if name in scope), [])
            # `listen_unix.go` and `listen_windows.go` may each declare it, but a test file is for tests.
            if not is_go_test(path):
                found = [target for target in found if not is_go_test(target)]
            for target in found:
                if target != path:
                    targets.setdefault(target, item)
        # An import for its effects runs `init`. One whose names stay unknown may mean any file.
        for where, item in unused.items():
            for target in (self._starts.get(where) if item.get("alias") == "_" else None) or self._files[where]:
                if target != path:
                    targets.setdefault(target, item)
        return targets

    def _public(self, directory: str) -> dict[str, list[str]]:
        return self._declared[directory][self._named[directory]]

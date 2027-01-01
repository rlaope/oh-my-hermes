"""Lexical Rust declarations and links through the module tree of this repository's crates.

A crate root and its `mod` declarations say which file is which module. A link
goes from a file that names an item, in a `use`, a path or a macro call, to the
file that declares it, through any `pub use` on the way. Macros are not
expanded, `cfg` is not evaluated, and a method of an inferred type is not seen.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import posixpath
import re
import tomllib
from typing import Any

from .sources import read_source

RUST_SUFFIX = ".rs"
RUST_MANIFEST = "Cargo.toml"
# The opening of a raw string and of a comment are tokens of their own: a
# comment nests, and only the same number of `#` closes the string.
_TOKEN = re.compile(
    r"""//[^\n]*|/\*|[bc]?r\#*"|[bc]?"(?:\\.|[^"\\])*(?:"|\Z)|b?'(?:\\(?:u\{[^}'\n]*\}|x..|.)|[^\\'\n])'|'\w+"""
    r"""|(?:r\#)?[^\W\d]\w*|\d[\w.]*|::|=>|->|\S""",
    re.DOTALL,
)
_COMMENT = re.compile(r"/\*|\*/")
_RAW = re.compile(r'[bc]?r(#*)"')
_PATH_ATTRIBUTE = re.compile(r'"([^"\\\n]+\.rs)"')
_ITEMS = {"fn": "function", "struct": "struct", "enum": "enum", "union": "union", "trait": "trait", "type": "type",
          "const": "const", "static": "static"}
_BEFORE_ITEM = {"pub", "async", "unsafe", "default", "extern", "crate", "safe"}
_KEYWORDS = set("""
    as async await break const continue dyn else enum extern false fn for if impl in let loop match mod move mut pub ref
    return static struct trait true type union unsafe use where while
""".split())
_ROOTS = {"lib.rs", "main.rs"}
_TARGET_DIRECTORIES = {"tests", "examples", "benches", "bin"}
# What only the linker needs: it is cached with the imports, not published.
PRIVATE_RUST = {"path", "name", "macro", "macro_rules"}
_MAX_TREE = 2000
_MAX_STEPS = 24
_MAX_DEPTH = 64
# `#[cfg(unix)] mod imp;` and its siblings: a name may have one file for each system.
_MAX_VARIANTS = 4


def is_rust_test(path: str) -> bool:
    """An integration test, or the file of a `mod tests;`."""
    *directories, name = path.split("/")
    return path.endswith(RUST_SUFFIX) and ("tests" in directories or name in {"tests.rs", "test.rs"}
                                           or name.endswith(("_test.rs", "_tests.rs")))


def _is_name(word: str) -> bool:
    return (word[:1].isalpha() or word[:1] == "_") and word[-1:] not in {'"', "'"}


def _tokens(source: str) -> tuple[list[str], list[int]]:
    words: list[str] = []
    lines: list[int] = []
    at = offset = 0
    line = 1
    while token := _TOKEN.search(source, at):
        word, at = token.group(), token.end()
        if word.startswith("//"):
            continue
        if word == "/*":
            depth = 1
            while depth:
                match = _COMMENT.search(source, at)
                if match is None:
                    at = len(source)
                    break
                at = match.end()
                depth += 1 if match.group() == "/*" else -1
            continue
        if raw := _RAW.fullmatch(word):
            end = source.find('"' + raw[1], at)
            at = len(source) if end < 0 else end + 1 + len(raw[1])
            word = '""'
        line += source.count("\n", offset, token.start())
        offset = token.start()
        words.append(word.removeprefix("r#"))
        lines.append(line)
    # Sentinels keep a look past the last word in range.
    return [*words, "", "", "", ""], [*lines, *[line] * 4]


class _File:
    def __init__(self, words: list[str], lines: list[int]) -> None:
        self.words, self.lines = words, lines
        self.imports: list[dict[str, Any]] = []
        self.symbols: list[tuple[str, str, int]] = []
        self._paths: dict[tuple[str, str, str], int] = {}
        self._names: dict[tuple[str, str], int] = {}
        self._open_scopes: set[str] = set()  # modules with a `use ...::*`
        self._close: dict[int, int] = {}
        opened: list[int] = []
        for i, word in enumerate(words):
            if word in {"(", "{", "["}:
                opened.append(i)
            elif word in {")", "}", "]"} and opened:
                self._close[opened.pop()] = i
        self._end = len(words) - 4
        self._close.update(dict.fromkeys(opened, self._end))
        self._modules([("", 0, self._end)])
        for (kind, scope, path), line in self._paths.items():
            self._note(kind, path, scope, line)
        for (scope, name), line in self._names.items():
            if scope in self._open_scopes:
                self._note("name", name, scope, line)

    def _note(self, kind: str, module: str, scope: str, line: int, **more: Any) -> None:
        item = {"kind": kind, "module": module, "line": line, **more}
        if scope:
            item["in"] = scope
        self.imports.append(item)

    def _modules(self, pending: list[tuple[str, int, int]]) -> None:
        """Read the items of the file and of every module that is written in it."""
        while pending:
            scope, i, end = pending.pop()
            attributes: set[str] = set()
            while i < end:
                word = self.words[i]
                if word == "#":
                    i += 1 + (self.words[i + 1] == "!")
                    stop = self._close.get(i, i)
                    inside = self.words[i + 1:min(stop, i + 40)]
                    attributes.update({"macro_use", "macro_export"}.intersection(inside))
                    if "path" in inside:
                        attributes.update(match[1] for part in inside if (match := _PATH_ATTRIBUTE.fullmatch(part)))
                    self._code(i, stop, scope)
                    i = stop + 1
                    continue
                i = self._item(scope, i, end, attributes, pending)
                if self.words[i - 1] != "pub" and not (self.words[i - 1] == ")" and word == "pub"):
                    attributes = set()

    def _item(self, scope: str, i: int, end: int, attributes: set[str], pending: list[tuple[str, int, int]]) -> int:
        """Read the item, or the one word, at `i`. Return the position after it."""
        words, close = self.words, self._close
        word = words[i]
        if word == "pub":
            return close[i + 1] + 1 if words[i + 1] == "(" else i + 1
        if word == "use":
            return self._use(i, scope, public=words[i - 1] in {"pub", ")"})
        if word == "extern" and words[i + 1] == "crate":
            name = words[i + 4] if words[i + 3] == "as" else words[i + 2]
            self._note("use", words[i + 2], scope, self.lines[i], name=name, rooted=True)
            return i + 3
        if word == "mod" and _is_name(words[i + 1]):
            name = f"{scope}::{words[i + 1]}" if scope else words[i + 1]
            if words[i + 2] == "{":
                self._add(name, "module", i)
                if name.count("::") < _MAX_DEPTH:
                    pending.append((name, i + 3, close[i + 2]))
                return close[i + 2] + 1
            if words[i + 2] == ";":
                self._add(name, "module", i)
                more = {"macro_use": True} if "macro_use" in attributes else {}
                for path in sorted(attributes - {"macro_use", "macro_export"}) or [""]:
                    self._note("mod", words[i + 1], scope, self.lines[i], **more, **({"path": path} if path else {}))
            return i + 2
        if word == "macro_rules" and words[i + 1] == "!":
            self._add(f"{scope}::{words[i + 2]}" if scope else words[i + 2], "macro", i + 2)
            self._note("macro_rules", words[i + 2], scope, self.lines[i],
                       **({"exported": True} if "macro_export" in attributes else {}))
            stop = close.get(i + 3, i + 3)
            self._code(i + 3, stop, scope)
            return stop + 1
        if word == "impl":
            return self._implementation(i, end, scope)
        if word in _ITEMS and not (word == "const" and words[i + 1] in {"fn", "unsafe", "async", "extern"}):
            name = i + 1 + (words[i + 1] in {"mut", "ref"} and word == "static")
            if not _is_name(words[name]):
                return i + 1
            if words[name] != "_":
                self._add(f"{scope}::{words[name]}" if scope else words[name], _ITEMS[word], name)
            stop = self._after(name + 1, end, value=word in {"const", "static", "type"})
            self._code(name + 1, stop, scope)
            if word == "trait" and words[stop - 1] == "}":
                begin = name + 1
                while self._close.get(begin) != stop - 1 and begin < stop:
                    begin = self._close.get(begin, begin) + 1
                self._methods(begin + 1, stop - 1, f"{scope}::{words[name]}" if scope else words[name])
            return stop
        if _is_name(word) and words[i + 1] == "!" and words[i + 2] in {"{", "("}:
            self._paths.setdefault(("macro", scope, word), self.lines[i])
            stop = close[i + 2]
            if words[i + 2] == "{":  # `cfg_io! { mod driver; ... }` holds items
                pending.append((scope, i + 3, stop))
            else:
                self._code(i + 3, stop, scope)
            return stop + 1
        if word in _BEFORE_ITEM or word[:1] in {'"', ";"}:
            return i + 1
        stop = max(i + 1, close.get(i, i) + 1)
        if stop == i + 1:  # a path before a macro's `!`, or what no item begins with
            while stop < end and words[stop] in {"::"} | ({words[stop]} if _is_name(words[stop]) and words[stop - 1] == "::" else set()):
                stop += 1
        self._code(i, stop, scope)
        return stop

    def _after(self, at: int, end: int, *, value: bool = False) -> int:
        """The position after the `;`, or the block of an item that gives no value, that ends it."""
        words, close = self.words, self._close
        while at < end:
            word = words[at]
            if word == ";":
                return at + 1
            at = close.get(at, at) + 1
            if word == "{" and not value:
                return at
        return end

    def _implementation(self, i: int, end: int, scope: str) -> int:
        words, close = self.words, self._close
        at, angles, owner = i + 1, 0, ""
        while at < end and words[at] not in {"{", ";"}:
            word = words[at]
            if word == "<":
                angles += 1
            elif word == ">":
                angles = max(0, angles - 1)
            elif not angles:
                if word == "where":
                    break
                if word == "for":
                    owner = ""
                elif _is_name(word) and word not in _KEYWORDS:
                    owner = word
            at = close.get(at, at) + 1 if word in {"(", "["} else at + 1
        while at < end and words[at] not in {"{", ";"}:
            at = close.get(at, at) + 1
        stop = close.get(at, at)
        if owner:
            self._methods(at + 1, stop, f"{scope}::{owner}" if scope else owner)
        self._code(i + 1, stop, scope)
        return stop + 1

    def _methods(self, at: int, end: int, owner: str) -> None:
        """The functions with a body between two positions, not those a trait only asks for."""
        words = self.words
        while at < end:
            if words[at] == "fn" and _is_name(words[at + 1]):
                stop = self._after(at + 2, end)
                if words[stop - 1] == "}":
                    self._add(f"{owner}::{words[at + 1]}", "method", at + 1)
                at = stop
            else:
                at = self._close.get(at, at) + 1

    def _add(self, name: str, kind: str, at: int) -> None:
        self.symbols.append((name, kind, self.lines[at]))

    def _use(self, i: int, scope: str, *, public: bool = False) -> int:
        """Expand `use a::{b, c as d, e::*};` into one import for each name."""
        words, lines = self.words, self.lines
        i += 1
        rooted = words[i] == "::"
        i += rooted
        before: list[list[str]] = []
        path: list[str] = []
        stop = min(i + _MAX_TREE, self._end)

        def leaf(name: str) -> None:
            parts = path[:-1] if len(path) > 1 and path[-1] == "self" else path
            if not parts:
                return
            if parts[-1] == "*":
                self._open_scopes.add(scope)
            more: dict[str, Any] = {"name": name or parts[-1]}
            if public:
                more["public"] = True
            if rooted:
                more["rooted"] = True
            self._note("use", "::".join(parts), scope, lines[i], **more)

        while i < stop:
            word = words[i]
            if word == "{":
                before.append(list(path))
            elif word in {",", "}", ";"}:
                if words[i - 1] not in {"{", ",", "}"} or (word == ";" and words[i - 1] != "}"):
                    leaf(words[i - 1] if words[i - 2] == "as" else "")
                if word == ";":
                    return i + 1
                if not before:
                    return i
                path = list(before[-1])
                if word == "}":
                    before.pop()
            elif word == "as":
                i += 1
            elif word == "*" or _is_name(word):
                path.append(word)
            i += 1
        return max(i, 1)

    def _code(self, begin: int, end: int, scope: str) -> None:
        """Note the paths, names and macro calls between two positions."""
        words, lines = self.words, self.lines
        i = begin
        while i < end:
            word = words[i]
            if word == "use" and words[i - 1] in {"{", "}", ";"}:
                i = self._use(i, scope)
                continue
            if not _is_name(word) or word in _KEYWORDS or words[i - 1] == ".":
                i += 1
                continue
            start, parts = i, [word]
            while words[i + 1] == "::" and _is_name(words[i + 2]):
                parts.append(words[i + 2])
                i += 2
            if words[i + 1] == "!" and words[i + 2] in {"(", "{", "["}:
                self._paths.setdefault(("macro" if len(parts) == 1 else "path", scope, "::".join(parts)), lines[start])
            elif len(parts) > 1:
                rooted = "::" if words[start - 1] == "::" and not _is_name(words[start - 2]) and words[start - 2] != ">" else ""
                self._paths.setdefault(("path", scope, rooted + "::".join(parts)), lines[start])
            elif words[i + 1] != ":" or word[0].isupper():
                self._names.setdefault((scope, word), lines[start])
            i += 1


def scan_rust(path: Path, *, rel_path: str, primary_module: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    try:
        source = read_source(path)
    except (OSError, UnicodeDecodeError) as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    file = _File(*_tokens(source))
    symbols = [{"name": name.rpartition("::")[2], "kind": kind, "path": rel_path, "line": line,
                "qualified_name": f"{primary_module}:{name}"} for name, kind, line in file.symbols]
    return file.imports, symbols, ""


def rust_crates(repo: Path, manifests: set[str]) -> dict[str, dict[str, Any]]:
    """The crate name, the library, the other targets and the renamed dependencies of each manifest."""
    crates: dict[str, dict[str, Any]] = {}
    for path in sorted(manifests):
        try:
            data = tomllib.loads(read_source(repo / path))
        except (OSError, ValueError, RecursionError):
            continue
        directory = posixpath.dirname(path)
        table = lambda value: value if isinstance(value, dict) else {}  # noqa: E731
        package, library = table(data.get("package")), table(data.get("lib"))
        if not isinstance(package.get("name"), str):
            continue
        name = library.get("name", package["name"])
        near = lambda value: posixpath.normpath(posixpath.join(directory, value))  # noqa: B023, E731
        targets = [near(item["path"]) for kind in ("bin", "test", "example", "bench")
                   for item in (data.get(kind) if isinstance(data.get(kind), list) else [])
                   if isinstance(item, dict) and isinstance(item.get("path"), str)]
        renamed = {alias.replace("-", "_"): item["package"].replace("-", "_")
                   for kind in ("dependencies", "dev-dependencies", "build-dependencies")
                   for alias, item in table(data.get(kind)).items()
                   if isinstance(item, dict) and isinstance(item.get("package"), str)}
        library_path = library.get("path")
        crates[directory] = {"name": str(name).replace("-", "_"), "targets": targets, "renamed": renamed,
                             "lib": near(library_path if isinstance(library_path, str) else "src/lib.rs")}
    return crates


class _Module:
    """One module: the file it is in, its items, and what its `use` declarations bring in."""

    __slots__ = ("brought", "directory", "file", "globs", "items", "known", "macros", "parent", "parts", "root", "uses")

    def __init__(self, file: str, directory: str, root: _Module | None, parent: _Module | None) -> None:
        self.file = file
        self.directory = directory  # where the `mod x;` of this file leads to
        self.root = root or self
        self.parent = parent
        self.items: dict[str, str] = {}  # declared name -> file
        self.macros: dict[str, str] = {}  # the same for macros that code below may call by name
        self.parts: dict[str, list[_Module]] = defaultdict(list)  # child modules, one for each `cfg`
        self.uses: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.globs: list[dict[str, Any]] = []
        # What a name here means: the files that declare it, the modules it brings in.
        self.known: dict[str, tuple[str, ...]] = {}
        self.brought: dict[str, list[_Module]] = {}


class RustLinks:
    """Build the module tree of every crate and resolve the paths of every file in it."""

    def __init__(self, entries: dict[str, dict[str, Any]], crates: dict[str, dict[str, Any]]) -> None:
        self._entries = entries
        self._crates = crates
        self._paths = {path for path in entries if path.endswith(RUST_SUFFIX)}
        # File -> each module written in it, by its name there: "" or "tests".
        self._scopes: dict[str, dict[str, _Module]] = {}
        self._libraries: dict[str, list[tuple[str, _Module]]] = defaultdict(list)
        for directory, crate in crates.items():
            if crate["lib"] in self._paths and crate["lib"] not in self._scopes:
                self._libraries[crate["name"]].append((directory, self._tree(crate["lib"])))
        targets = {target for crate in crates.values() for target in crate["targets"]}
        # A file that no crate reaches is read as a root of its own, after the real ones.
        for path in sorted(self._paths, key=lambda path: (path not in targets, not self._is_root(path), path)):
            if path not in self._scopes:
                self._tree(path)

    def _is_root(self, path: str) -> bool:
        directory, name = posixpath.split(path)
        return name in _ROOTS or name == "build.rs" or posixpath.basename(directory) in _TARGET_DIRECTORIES

    def _tree(self, path: str) -> _Module:
        root = _Module(path, posixpath.dirname(path), None, None)
        pending = [root]
        while pending:
            pending += self._fill(pending.pop())
        return root

    def _fill(self, module: _Module) -> list[_Module]:
        """Read one file into the tree. Return its child modules in other files."""
        path, entry = module.file, self._entries[module.file]
        scopes = {"": module}
        # A file that two targets include is a module of each; the first one answers for it.
        self._scopes.setdefault(path, scopes)
        children = []
        for symbol in entry["symbols"]:
            around, _, name = symbol["qualified_name"][len(path) + 1:].rpartition("::")
            if symbol["kind"] not in {"method", "macro", "module"}:
                self._scope(scopes, around).items.setdefault(name, path)
        for item in entry["imports"]:
            kind, name = item["kind"], item["module"]
            if kind not in {"mod", "use", "macro_rules"}:
                continue
            scope = self._scope(scopes, item.get("in", ""))
            if kind == "macro_rules":
                scope.macros.setdefault(name, path)
                if item.get("exported"):
                    module.root.items.setdefault(name, path)
            elif kind == "use":
                if name.endswith("*"):
                    scope.globs.append(item)
                elif len(scope.uses[item["name"]]) < _MAX_VARIANTS:
                    scope.uses[item["name"]].append(item)
            elif (target := self._external(module, item)) and not self._inside(module, target):
                if len(scope.parts[name]) < _MAX_VARIANTS:
                    child = _Module(target, self._children(target, item), module.root, scope)
                    if item.get("macro_use"):  # one table: what the child declares, the parent can call
                        child.macros = scope.macros
                    scope.parts[name].append(child)
                    children.append(child)
        return children

    def _scope(self, scopes: dict[str, _Module], name: str) -> _Module:
        if name not in scopes:
            around, _, last = name.rpartition("::")
            parent = self._scope(scopes, around)
            scopes[name] = _Module(parent.file, parent.directory, parent.root, parent)
            parent.parts[last].append(scopes[name])
        return scopes[name]

    @staticmethod
    def _inside(module: _Module | None, path: str) -> bool:
        """Whether `path` already is a module around this one, or the nesting is no real one."""
        for _ in range(_MAX_DEPTH):
            if module is None:
                return False
            if module.file == path:
                return True
            module = module.parent
        return True

    def _external(self, module: _Module, item: dict[str, Any]) -> str | None:
        inline = item.get("in", "").replace("::", "/")
        if "path" in item:
            base = posixpath.join(module.directory, inline) if inline else posixpath.dirname(module.file)
            target = posixpath.normpath(posixpath.join(base, item["path"]))
            return target if target in self._paths else None
        stem = posixpath.join(module.directory, inline, item["module"])
        return next((target for target in (stem + RUST_SUFFIX, stem + "/mod.rs") if target in self._paths), None)

    @staticmethod
    def _children(target: str, item: dict[str, Any]) -> str:
        directory, name = posixpath.split(target)
        if name == "mod.rs" or "path" in item:
            return directory
        return posixpath.join(directory, name.removesuffix(RUST_SUFFIX))

    def _crate(self, name: str, path: str) -> _Module | None:
        directory = posixpath.dirname(path)
        while directory not in self._crates and directory:
            directory = posixpath.dirname(directory)
        name = self._crates.get(directory, {}).get("renamed", {}).get(name, name)
        found = self._libraries.get(name, [])
        if len(found) > 1:
            found = [pair for pair in found if not pair[0] or path.startswith(pair[0] + "/")]
        return found[0][1] if len(found) == 1 else None

    def _start(self, parts: list[str], module: _Module, *, rooted: bool) -> tuple[list[_Module], int]:
        """The modules the first names of a path lead to, and how many names that were."""
        first = parts[0]
        if rooted:
            crate = self._crate(first, module.file)
            return ([crate] if crate else []), 1
        if first in {"crate", "$crate"}:
            return [module.root], 1
        here, i = module, int(first == "self")
        while i < len(parts) and parts[i] == "super":
            if here.parent is None:
                return [], i
            here, i = here.parent, i + 1
        return [here], i

    def _modules(self, here: list[_Module], name: str, steps: int, *, first: bool) -> list[_Module]:
        """The modules `name` means in `here`: a child, one that a `use` brings in, or a crate."""
        found: dict[int, _Module] = {}
        for module in here:
            inner = module.parts.get(name) or self._brought(module, name, steps)
            if not inner and first and (crate := self._crate(name, module.file)):
                inner = [crate]
            found.update((id(other), other) for other in inner)
        return list(found.values())[:_MAX_VARIANTS]

    def _brought(self, module: _Module, name: str, steps: int) -> list[_Module]:
        """The modules that the `use` declarations of a module bring in under `name`."""
        if name not in module.brought:
            if steps >= _MAX_STEPS:
                return []
            module.brought[name] = []  # for two modules that import each other
            inner = [other for item in module.uses.get(name, ()) for other in self._lead(item, module, steps + 1)]
            for item in module.globs if not inner else ():
                around = [other for other in self._lead(item, module, steps + 1) if other is not module]
                inner += self._modules(around, name, steps + 1, first=False)
            module.brought[name] = inner[:_MAX_VARIANTS]
        return module.brought[name]

    def _lead(self, item: dict[str, Any], module: _Module, steps: int) -> list[_Module]:
        """The modules that the whole path of a `use` names, without the `*`."""
        parts = item["module"].removesuffix("::*").split("::")
        rooted = bool(item.get("rooted"))
        if not rooted and len(parts) == 1 and item.get("name") == parts[0]:
            crate = self._crate(parts[0], module.file)  # `use serde;`
            return [crate] if crate else []
        here, i = self._start(parts, module, rooted=rooted)
        first = not i
        for name in parts[i:]:
            here, first = self._modules(here, name, steps, first=first), False
        return here

    def _resolve(self, parts: list[str], module: _Module, steps: int = 0, *, rooted: bool = False) -> tuple[str, tuple[str, ...]]:
        """The file of the last module a path names, and the files that declare the item in it."""
        here, i = self._start(parts, module, rooted=rooted)
        first = not i
        while i < len(parts) and (further := self._modules(here, parts[i], steps, first=first)):
            # A type and a module may share a name; the module is meant if the path goes on in it.
            here, first, i = further, False, i + 1
        around = "" if first or not here else here[0].file
        if i == len(parts):
            return around, tuple(other.file for other in here)
        files = dict.fromkeys(file for other in here for file in self._declared(other, parts[i], steps))
        return around, tuple(files)[:_MAX_VARIANTS]

    def _declared(self, module: _Module, name: str, steps: int) -> tuple[str, ...]:
        """The files that declare the item `name` of a module, through its `use` declarations."""
        if name in module.items:
            return (module.items[name],)
        if steps >= _MAX_STEPS:
            return ()
        if name not in module.known:
            module.known[name] = ()  # for two modules that import each other
            files: list[str] = []
            for item in module.uses.get(name, ()):
                parts = item["module"].split("::")
                if parts == [name]:
                    continue
                files += self._resolve(parts, module, steps + 1, rooted=bool(item.get("rooted")))[1]
            if name in module.macros and not files:
                files.append(module.macros[name])
            for item in module.globs if not files else ():
                for other in self._lead(item, module, steps + 1):
                    if other is not module:
                        files += self._declared(other, name, steps + 1)
            module.known[name] = tuple(dict.fromkeys(files))[:_MAX_VARIANTS]
        return module.known[name]

    def targets(self, path: str) -> dict[str, dict[str, Any]]:
        targets: dict[str, dict[str, Any]] = {}
        scopes = self._scopes[path]
        for item in self._entries[path]["imports"]:
            kind, module = item["kind"], item["module"]
            scope = scopes.get(item.get("in", ""), scopes[""])
            found: tuple[str, ...] = ()
            if kind == "mod":
                target = self._external(scopes[""], item)
                found = (target,) if target else ()
            elif kind == "macro":
                found = self._macro(module, scope) or self._declared(scope, module, 0)
            elif kind == "name":
                found = self._declared(scope, module, 0)
            elif kind != "macro_rules":
                parts = module.removeprefix("::").removesuffix("::*").split("::")
                around, found = self._resolve(parts, scope, rooted=bool(item.get("rooted")) or module.startswith("::"))
                # An item that nothing declares may come from a macro in that module.
                found = (around, *found) if around else found
            for target in found:
                if target != path:
                    targets.setdefault(target, item)
        return targets

    @staticmethod
    def _macro(name: str, scope: _Module | None) -> tuple[str, ...]:
        while scope is not None:
            if name in scope.macros:
                return (scope.macros[name],)
            scope = scope.parent
        return ()

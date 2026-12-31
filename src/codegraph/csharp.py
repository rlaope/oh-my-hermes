"""Lexical C# declarations and repository-local type links, without a .NET SDK.

A C# file names no other file: it names types, and `using` only opens a
namespace. A link therefore goes from a file that writes a type's name to each
file that declares that type, found through the namespaces the file is in or
opens. A call links to an extension method of that name in the same way. What a
file reaches without either is not seen, such as a member of a `var`.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
import os
from pathlib import Path
import posixpath
import re
from typing import Any

from .sources import read_source

CSHARP_SUFFIX = ".cs"
_GENERATED = (".g.cs", ".g.i.cs", ".designer.cs", ".generated.cs", ".assemblyattributes.cs")
_PROJECT_FILES = (".csproj", ".asmdef")
_TEST_NAME = re.compile(r"\w*Tests?(?:\.[\w.]+)?\.cs")
_TEST_DIRECTORY = re.compile(r"(?:.*[._])?tests?", re.IGNORECASE)
# What the linker needs beside the `using` directives. It shares the cached
# import list, so an edit that adds, moves or renames a type links again, but
# it is no part of the published graph.
_PRIVATE = {"namespace", "declares", "extends", "uses", "attribute", "calls"}

# An opening quote is a token of its own: `_string` finds where it closes,
# since an interpolated string holds code.
_TOKEN = re.compile(
    r"""//[^\n]*|/\*.*?(?:\*/|\Z)|^[ \t]*\#[^\n]*|\$*"{3,}|[$@]*"|'(?:\\.|[^'\\\n])*'?"""
    r"""|@?[^\W\d]\w*|\d\w*(?:\.\d\w*)*|=>|\.\.|::|[-+*/%&|^!=<]?=|\S""",
    re.DOTALL | re.MULTILINE,
)
_PLAIN = re.compile(r'(?:\\.|[^"\\\n])*"?', re.DOTALL)
_VERBATIM = re.compile(r'(?:[^"]|"")*"?')
_HEAD = re.compile(r"[^.`]*")
_IN_PLAIN = re.compile(r'\\.|\{\{|\{|"|\n', re.DOTALL)
_IN_VERBATIM = re.compile(r'""|\{\{|\{|"')
_IN_RAW = re.compile(r'\{+|"{3,}')

_VALUE_TYPES = {
    "bool", "byte", "char", "decimal", "double", "dynamic", "float", "int", "long", "nint", "nuint", "object",
    "sbyte", "short", "string", "uint", "ulong", "ushort", "var", "void",
}
_KEYWORDS = _VALUE_TYPES | set("""
    abstract as base break case catch checked class const continue default delegate do else enum event explicit
    extern false finally fixed for foreach goto if implicit in interface internal is lock namespace new null
    operator out override params private protected public readonly ref return sealed sizeof stackalloc static
    struct switch this throw true try typeof unchecked unsafe using virtual volatile while
""".split())
# Contextual words that stand next to an expression, not next to a type.
_QUERY = set("""
    and ascending await by descending equals from global group into join let nameof not on or orderby select when
    where with yield
""".split())
# .NET's own methods on text, collections and types. An extension may add an
# overload, but a call rarely means that one.
_LIBRARY_METHODS = set("""
    Add AddRange Aggregate All Any Append AsEnumerable Average Cast Clear Clone Compare CompareTo Concat Contains
    ContainsKey Copy CopyTo Count Create Distinct ElementAt EndsWith Equals Except Exists Find FindAll FindIndex First
    FirstOrDefault Format GetConstructor GetHashCode GetMethod GetProperty GetType GetValue GroupBy IndexOf Insert Invoke
    IsAssignableFrom Join Last LastIndexOf LastOrDefault Max Min OfType OrderBy OrderByDescending Pop Push Read Remove
    RemoveAll RemoveAt Replace Reverse Select SelectMany SequenceEqual Set Single SingleOrDefault Skip Sort Split
    StartsWith Substring Sum Take ThenBy ToArray ToDictionary ToHashSet ToList ToLower ToString ToUpper Trim TrimEnd
    TrimStart TryGetValue Union Where Write Zip
""".split())
_TYPE_WORDS = {"class", "struct", "interface", "enum", "record"}
_NO_RESULT = {";", "{", "}", "=", ""} | _KEYWORDS - _VALUE_TYPES - {"ref", "readonly"}
_ASSIGN = {"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^="}
_AFTER_NAME = {";", ",", ")", "{", "=>", "in", "(", "[", ":", ""} | _ASSIGN
_IN_ANGLES = {",", ".", "?", "[", "]", "(", ")", "*", "::"}
_MAX_ANGLES = 256
_MAX_NAMESPACE = 512
# What an open brace is, if no namespace. The name of a type follows `_TYPE`.
_CODE, _ENUM, _TYPE = "{", "{enum", "{:"


def is_csharp_source(name: str, directories: tuple[str, ...]) -> bool:
    return (name.endswith(CSHARP_SUFFIX) and not name.lower().endswith(_GENERATED)
            and {"bin", "obj"}.isdisjoint(directories))


def is_csharp_test(path: str) -> bool:
    return bool(_TEST_NAME.fullmatch(path.rpartition("/")[2]))


def in_csharp_tests(path: str) -> bool:
    """A test, or a helper in a `Tests` or `App.Tests` directory."""
    return path.endswith(CSHARP_SUFFIX) and (
        is_csharp_test(path) or any(_TEST_DIRECTORY.fullmatch(part) for part in path.split("/")[:-1])
    )


def published_imports(imports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in imports if item["kind"] not in _PRIVATE]


def _string(source: str, at: int, opening: str, words: list[str], starts: list[int]) -> int:
    """The offset after a string whose opening quote ends at `at`. Adds the code in its `{...}`."""
    dollars, quotes = opening.count("$"), opening.count('"')
    if quotes >= 3 and not dollars:
        end = source.find('"' * quotes, at)
        return len(source) if end < 0 else end + quotes
    if not dollars:
        return (_VERBATIM if "@" in opening else _PLAIN).match(source, at).end()
    inside = _IN_RAW if quotes >= 3 else _IN_VERBATIM if "@" in opening else _IN_PLAIN
    while match := inside.search(source, at):
        text, at = match.group(), match.end()
        if text == "\n":
            return at - 1
        if text[0] == '"' and (quotes >= 3 or text == '"'):
            if len(text) >= quotes:
                return at
        elif text[0] == "{" and (len(text) >= dollars if quotes >= 3 else text == "{"):
            at = _lex(source, at, words, starts, hole=True)
            # A format such as `:0.00` follows the code.
            close = source.find("}", at)
            if close < 0:
                return len(source)
            at = close + (dollars if quotes >= 3 else 1)
            words.append('"')
            starts.append(close)
    return len(source)


def _lex(source: str, at: int, words: list[str], starts: list[int], *, hole: bool = False) -> int:
    depth = 0
    while token := _TOKEN.search(source, at):
        word, start, at = token.group(), token.start(), token.end()
        if word.startswith(("//", "/*")):
            continue
        if hole and not depth and word in {"}", ":"}:
            return start
        if word[-1] == '"' and word[0] in '"$@':
            words.append('"')
            starts.append(start)
            at = _string(source, at, word, words, starts)
            continue
        if word in {"(", "[", "{"}:
            depth += 1
        elif word in {")", "]", "}"}:
            depth -= 1
        if word[0] == "@" and word[1:] not in _KEYWORDS:
            word = word[1:] or word
        words.append(word.strip())
        starts.append(start)
    return len(source)


def _tokens(source: str) -> tuple[list[str], list[int]]:
    words: list[str] = []
    starts: list[int] = []
    _lex(source, 0, words, starts)
    lines: list[int] = []
    offset, line = 0, 1
    for start in starts:
        line += source.count("\n", offset, start)
        offset = start
        lines.append(line)
    return words, lines


def _is_name(word: str) -> bool:
    # `@event` is a name: the lexer keeps the @ only before a keyword.
    return word.removeprefix("@")[:1].isidentifier() and word not in _KEYWORDS


def _dotted(words: list[str], at: int) -> tuple[str, int]:
    """The dotted name from `at` on, and the position after it."""
    parts = []
    if words[at] == "global" and words[at + 1] == "::":
        at += 2
    while _is_name(words[at]):
        parts.append(words[at])
        at += 1
        if words[at] != ".":
            break
        at += 1
    return ".".join(parts), at


def _angles(words: list[str], at: int) -> int:
    """The position after `<...>` if it can hold type arguments, else 0."""
    depth = 0
    for i in range(at, min(len(words), at + _MAX_ANGLES)):
        word = words[i]
        if word == "<":
            depth += 1
        elif word == ">":
            depth -= 1
            if not depth:
                return i + 1
        elif word not in _IN_ANGLES and not word[:1].isidentifier():
            return 0
    return 0


def _arity(words: list[str], at: int, end: int) -> str:
    """The suffix for the `<...>` from `at` to `end`: `Name<A, B>` is another type than `Name`."""
    depth, count = 0, 1
    for word in words[at:end]:
        depth += (word in {"<", "(", "["}) - (word in {">", ")", "]"})
        count += word == "," and depth == 1
    return f"`{count}" if end else ""


def _delegate_name(words: list[str], at: int) -> int:
    """The position of the name in `delegate Result Name<T>(...)`, or 0 for a delegate expression."""
    while words[at] not in _NO_RESULT:
        if _is_name(words[at]):
            after = (_angles(words, at + 1) if words[at + 1] == "<" else 0) or at + 1
            if words[after] == "(":
                return at
        at += 1
    return 0


class _File:
    """One pass over the tokens of a file.

    A type name counts where only a type can stand, such as `Name value` or
    `new Name(...)`. In an expression, such as `Name.Value`, it counts unless
    the file declares a member or variable of that name.
    """

    def __init__(self, words: list[str], lines: list[int]) -> None:
        # Every rule may look a few tokens ahead.
        self.words, self.lines = [*words, "", "", "", ""], lines
        self.usings: list[dict[str, Any]] = []
        self.namespaces: dict[str, int] = {}
        self.types: list[tuple[str, int]] = []  # the full name with its arity, line
        self.extensions: dict[str, int] = {}
        self.symbols: dict[tuple[str, str, int], None] = {}  # name inside the namespace, kind, line
        self._methods: set[str] = set()
        self._delegate = 0
        self.uses: dict[tuple[str, str], int] = {}
        self._in_code: dict[str, int] = {}
        self._members: set[str] = set()  # declared here as a member, variable or parameter
        self._hidden: set[str] = set()  # type parameters and nested types
        self._aliases: set[str] = set()
        self._read()
        for name, line in self._in_code.items():
            if _HEAD.match(name)[0] not in self._members:
                self.uses.setdefault(("uses", name), line)
        self.uses = {key: line for key, line in self.uses.items() if _HEAD.match(key[1])[0] not in self._hidden}

    def _read(self) -> None:
        words = self.words
        file_namespace = ""
        # The innermost open brace and the pair around it. A brace is the
        # namespace it opens or one of the marks. Pairs make an #if free to keep.
        braces: tuple[str, Any] | None = None
        brackets: list[str] = []
        branches: list[tuple[str, Any] | None] = []
        opens, heading, value, typed_until, resume = "", False, False, 0, 0
        for i in range(len(self.lines)):
            if i < resume:
                continue
            word, before = words[i], words[i - 1] if i else ""
            if word[0] == "#":
                # Each branch of an #if starts with the braces open at the #if.
                directive = word[1:].split(None, 1)[:1]
                if directive == ["if"]:
                    branches.append(braces)
                elif directive in (["else"], ["elif"]) and branches:
                    braces = branches[-1]
                elif directive == ["endif"] and branches:
                    branches.pop()
                continue
            if word == "{":
                braces = (opens or _CODE, braces)
                opens, heading = "", False
                brackets.clear()
                continue
            if word == "}":
                braces = braces and braces[1]
                brackets.clear()
                continue
            if word == ";":
                opens, heading, value = "", False, False
                continue
            if word in {"=", "=>"}:
                value = value or not brackets
                continue
            if word in {"(", "["}:
                attribute = word == "[" and (before in {"{", "}", ";", "]", "(", ",", ">", ""} or before[0] == "#")
                brackets.append("attribute" if attribute else word)
                continue
            if word in {")", "]"}:
                if brackets:
                    brackets.pop()
                continue
            if not word[0].isidentifier() and not _is_name(word):
                continue

            around = braces[0] if braces else file_namespace
            outside = not around.startswith(_CODE)
            if word == "namespace" and outside:
                name, end = _dotted(words, i + 1)
                if name:
                    # Past a sane depth the full names alone would fill the memory.
                    name = f"{around}.{name}"[:_MAX_NAMESPACE] if around else name
                    self.namespaces.setdefault(name, self.lines[i])
                    if words[end] == ";":
                        file_namespace = name
                    else:
                        opens = name
                    resume = end
                continue
            if word == "using" and outside and (end := self._using(i)):
                resume = end
                continue
            if word in _TYPE_WORDS or word == "delegate":
                if at := self._declaration(i):
                    name, line = words[at], self.lines[at]
                    kind = "record" if before == "record" else word
                    end = _angles(words, at + 1) if words[at + 1] == "<" else 0
                    self._hidden.update(filter(_is_name, words[at + 2:end]))
                    if outside:
                        full = f"{around}.{name}" if around else name
                        self.types.append((full + _arity(words, at + 1, end), line))
                    else:
                        self._hidden.add(name)
                        if around.startswith(_TYPE):
                            name = f"{around[len(_TYPE):]}.{name}"[:_MAX_NAMESPACE]
                    if outside or around.startswith(_TYPE):
                        self.symbols[name, kind, line] = None
                    if word == "delegate":
                        self._delegate = at
                    else:
                        heading, opens = True, _ENUM if word == "enum" else _TYPE + name
                        resume = at + 1
                continue
            if word in _KEYWORDS:
                continue
            if before == ".":
                self._call(i)
                continue
            if around.startswith(_TYPE) and not (brackets or value or heading):
                self._method(i, before, around[len(_TYPE):])
            typed_until = max(typed_until, self._name(
                i, before, typed=heading or i < typed_until, heading=heading,
                attribute=bool(brackets) and brackets[-1] == "attribute" and before in {"[", ",", ":"},
                member=around == _ENUM and before in {"{", ",", "]"} and not brackets,
            ))

    def _using(self, at: int) -> int:
        """Record the directive at `at` and return the position of its end, or 0 for a statement."""
        words = self.words
        item: dict[str, Any] = {"module": "", "kind": "using", "line": self.lines[at]}
        if at and words[at - 1] == "global":
            item["global"] = True
        start = at + 1
        while words[start] in {"static", "unsafe"}:
            if words[start] == "static":
                item["kind"] = "using_static"
            start += 1
        if _is_name(words[start]) and words[start + 1] == "=":
            item.update(kind="using_alias", name=words[start])
            self._aliases.add(words[start])
            start += 2
        # "global using" applies across the project. "using global::" starts
        # lookup at the root, even when a nearer namespace shadows the name.
        if words[start] == "global" and words[start + 1] == "::":
            item["rooted"] = True
        item["module"], end = _dotted(words, start)
        if words[end] == "<":
            end = _angles(words, end) or end
        if item["kind"] != "using_alias" and (not item["module"] or words[end] != ";"):
            return 0
        if item["module"]:
            self.usings.append(item)
        return end

    def _declaration(self, at: int) -> int:
        """The position of the name the type or delegate keyword at `at` declares, or 0."""
        words = self.words
        if words[at] == "delegate":
            return _delegate_name(words, at + 1)
        # `where T : class` is a constraint, and `record class` one declaration.
        if at and words[at - 1] in {":", ",", "."} or not _is_name(words[at + 1]):
            return 0
        return at + 1 if words[at] != "record" or words[at + 2] in {"(", "{", ":", ";", "<"} else 0

    def _call(self, at: int) -> None:
        """`value.Name(...)` or `value.Name<T>(...)`: it may call an extension method."""
        words = self.words
        after = _angles(words, at + 1) if words[at + 1] == "<" else at + 1
        # `string.Join(...)` is a static call.
        if after and words[after] == "(" and (at < 2 or words[at - 2] not in _VALUE_TYPES):
            self.uses.setdefault(("calls", words[at]), self.lines[at])

    def _method(self, at: int, before: str, owner: str) -> None:
        """Record a method if the name at `at`, directly in a type, declares one."""
        words = self.words
        if not (before in _VALUE_TYPES or before in {">", "]", "?", "*", ")"} or _is_name(before)):
            return
        while words[at + 1] == "." and _is_name(words[at + 2]):
            at += 2  # `void IThing.Run()`
        after = _angles(words, at + 1) if words[at + 1] == "<" else at + 1
        if not after or words[after] != "(" or at == self._delegate:
            return
        name, line = words[at], self.lines[at]
        first = after + 1
        if words[first] == "[" and "]" in words[first:first + 32]:
            first = words.index("]", first) + 1
        if words[first] == "this" and (_is_name(words[first + 1]) or words[first + 1] in _VALUE_TYPES | {"ref", "in", "("}):
            self.extensions.setdefault(name, line)
        name = f"{owner}.{name}"
        if name not in self._methods:  # one for all overloads
            self._methods.add(name)
            self.symbols[name, "method", line] = None

    def _name(self, at: int, before: str, *, typed: bool, heading: bool, attribute: bool, member: bool) -> int:
        """Record the use or declaration of the name at `at`; return the end of its type arguments."""
        words = self.words
        end = at
        while words[end + 1] == "." and _is_name(words[end + 2]):
            end += 2
        after = words[end + 1]
        angles = _angles(words, end + 1) if after == "<" else 0
        if angles:
            after = words[angles]
        array = after == "[" and words[(angles or end + 1) + 1] in {"]", ","}
        if end == at:
            if member:
                self._members.add(words[at])
                return 0
            # `Type name`: the second word is no type.
            follows_type = before in _VALUE_TYPES or before in {">", "]", "*"} or (
                before == "?" and after != ":") or (_is_name(before) and before not in _QUERY)
            if follows_type and not attribute and not array and after in _AFTER_NAME:
                if angles:  # a generic method and its type parameters
                    self._hidden.update(filter(_is_name, words[at + 2:angles]))
                self._members.add(words[at])
                return 0
            built = attribute or before in {"new", "is", "as", "case", "not", "and", "or"} or (
                heading and before in {":", ","})
            if (after == "(" and not built) or after in _ASSIGN or (after == ":" and before in {"(", ","} and not typed):
                return angles
        typed = (
            typed or attribute or array or bool(angles) or before in {"new", "is", "as", "not"}
            or (after[:1].isidentifier() and after not in _QUERY and after not in {"is", "as", "in", "switch"})
            or (after == "?" and _is_name(words[end + 2]) and words[end + 3] in _AFTER_NAME - {":"})
            or (after == "?" and words[end + 2] in {">", ",", ")", "["})
            or (before == "(" and (words[at - 2] in {"typeof", "default", "sizeof", "catch"} or (
                after == ")" and (words[end + 2][:1].isidentifier() or words[end + 2] in {"(", '"'}))))
        )
        parts = words[at:end + 1:2]
        # A qualified name is kept whole where its first part may be a namespace.
        qualified = before == "::" or typed or words[at] in self._aliases or (
            len(parts) > 2 and all(part[0].isupper() for part in parts))
        name = ".".join(parts if qualified else parts[:1])
        if angles and (qualified or end == at):
            name += _arity(words, end + 1, angles)
        if before == "::" and at > 1 and words[at - 2] == "global":
            name = "::" + name
        if typed:
            self.uses.setdefault(("attribute" if attribute else "uses", name), self.lines[at])
        elif not name[0].islower() and name[0] != "_":
            self._in_code.setdefault(name, self.lines[at])
        return angles


def scan_csharp_file(
    path: Path, *, rel_path: str, primary_module: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    try:
        # An old file may hold comments in a Windows code page. Its names are still ASCII.
        source = read_source(path, errors="replace")
    except OSError as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    file = _File(*_tokens(source))
    imports = [
        *file.usings,
        *({"module": name, "kind": "namespace", "line": line} for name, line in file.namespaces.items()),
        *({"module": name, "kind": "declares", "line": line} for name, line in file.types),
        *({"module": name, "kind": "extends", "line": line} for name, line in file.extensions.items()),
        *({"module": name, "kind": kind, "line": line} for (kind, name), line in file.uses.items()),
    ]
    symbols = [{"name": name.rpartition(".")[2], "kind": kind, "path": rel_path, "line": line,
                "qualified_name": f"{primary_module}:{name}"}
               for name, kind, line in ((name.replace("@", ""), kind, line) for name, kind, line in file.symbols)]
    return imports, symbols, ""


def csharp_projects(repo: Path, paths: set[str]) -> dict[str, str]:
    """Map each directory with a C# file to the nearest one that holds a .csproj or .asmdef, or to ""."""
    has_project: dict[str, bool] = {}
    projects: dict[str, str] = {}
    for start in sorted({posixpath.dirname(path) for path in paths if path.endswith(CSHARP_SUFFIX)}):
        directory = start
        while directory:
            if directory not in has_project:
                try:
                    has_project[directory] = any(name.endswith(_PROJECT_FILES) for name in os.listdir(repo / directory))
                except OSError:
                    has_project[directory] = False
            if has_project[directory]:
                break
            directory = posixpath.dirname(directory)
        projects[start] = directory
    return projects


def _around(namespace: str) -> Iterator[str]:
    """The prefixes a name in `namespace` is looked up with, innermost first."""
    while namespace:
        yield namespace + "."
        namespace = namespace.rpartition(".")[0]


class CSharpLinks:
    """Resolve the type names of every file against the types the repository declares."""

    def __init__(self, entries: dict[str, dict[str, Any]], projects: dict[str, str]) -> None:
        self._projects = projects
        # Full type name -> project -> files. A partial type has several files.
        self._types: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        self._global: dict[str, list[dict[str, Any]]] = defaultdict(list)
        # Extension method -> the namespaces of its class -> files.
        self._extensions: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        self._methods = set(_LIBRARY_METHODS)  # the ordinary ones: a call of such a name says nothing
        for path, entry in entries.items():
            if not path.endswith(CSHARP_SUFFIX):
                continue
            project = projects[posixpath.dirname(path)]
            for item in entry["imports"]:
                if item["kind"] == "declares":
                    files = self._types[item["module"]][project]
                    if path not in files:
                        files.append(path)
                elif item["kind"] == "extends":
                    for other in entry["imports"]:
                        if other["kind"] == "namespace":
                            self._extensions[item["module"]][other["module"]].add(path)
                elif item.get("global"):
                    self._global[project].append(item)
            extending = {item["module"] for item in entry["imports"] if item["kind"] == "extends"}
            self._methods.update(symbol["name"] for symbol in entry["symbols"]
                                 if symbol["kind"] == "method" and symbol["name"] not in extending)
        # Without its `<...>` a name can still mean a generic type: `nameof(Name)`.
        self._generic: dict[str, set[str]] = defaultdict(set)
        for name in self._types:
            if "`" in name:
                self._generic[name.partition("`")[0]].add(name)
        self._simple = {name.rpartition(".")[2] for name in (*self._types, *self._generic)}

    def _files(self, name: str, project: str, *, own: bool, generic: bool = False) -> list[str]:
        if generic:
            name = next(iter(self._generic[name])) if len(self._generic.get(name, ())) == 1 else ""
        found = self._types.get(name)
        if not found:
            return []
        if own:
            return found.get(project, [])
        # Two other projects may each declare it. Which one is meant is a guess.
        return next(iter(found.values())) if len(found) == 1 else []

    def targets(self, path: str, imports: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """The files `path` links to, each with the item that names a type in it first."""
        project = self._projects[posixpath.dirname(path)]
        inside = [prefix for item in imports if item["kind"] == "namespace" for prefix in _around(item["module"])]
        inside = [*dict.fromkeys(sorted(inside, key=len, reverse=True)), ""]
        usings = [*(item for item in imports if item["kind"].startswith("using")), *self._global[project]]
        opened = [prefix + item["module"] + "." for item in usings if item["kind"] == "using"
                  for prefix in ([""] if item.get("rooted") else inside)]
        aliases = {item["name"]: item for item in usings if item["kind"] == "using_alias"}

        def find(name: str) -> list[str]:
            for generic, own in ((False, True), (False, False), (True, True), (True, False)):
                for prefix in inside:
                    if files := self._files(prefix + name, project, own=own, generic=generic):
                        return files
                hits = {prefix + name: files for prefix in opened
                        if (files := self._files(prefix + name, project, own=own, generic=generic))}
                if hits:
                    return next(iter(hits.values())) if len(hits) == 1 else []
            return []

        def qualified(parts: list[str], *, rooted: bool) -> list[str]:
            """`Name.Space.Type.Member`: the first prefix that is a type."""
            prefixes = [""] if rooted else inside
            for size in range(1 if rooted else 2, len(parts) + 1):
                if parts[size - 1] in self._simple:
                    for prefix in prefixes:
                        for own in (True, False):
                            if files := self._files(prefix + ".".join(parts[:size]), project, own=own):
                                return files
            return []

        targets: dict[str, dict[str, Any]] = {}
        spaces = {prefix[:-1] for prefix in (*inside, *opened)}
        for item in imports:
            kind, module = item["kind"], item["module"]
            files: list[str] = []
            if kind == "calls" and module in self._extensions and module not in self._methods:
                found = set().union(*(paths for space, paths in self._extensions[module].items() if space in spaces))
                files = list(found) if len(found) == 1 else []
            if kind in {"using_static", "using_alias"}:
                parts = module.split(".")
                rooted = bool(item.get("rooted"))
                files = find(module) if len(parts) == 1 and not rooted else qualified(parts, rooted=rooted)
            elif kind in {"uses", "attribute"}:
                rooted = module.startswith("::")
                parts = module.removeprefix("::").split(".")
                if not rooted and parts[0] in aliases:
                    alias = aliases[parts[0]]
                    rooted = bool(alias.get("rooted"))
                    parts = [*alias["module"].split("."), *parts[1:]]
                elif not rooted:
                    if kind == "attribute" and parts[0] + "Attribute" in self._simple:
                        files = find(parts[0] + "Attribute")
                    if not files and parts[0] in self._simple:
                        files = find(parts[0])
                if not files and (rooted or len(parts) > 1):
                    if kind == "attribute" and parts[-1] not in self._simple:
                        parts[-1] += "Attribute"
                    files = qualified(parts, rooted=rooted)
            if path not in files:
                for target in files:
                    targets.setdefault(target, item)
        return targets

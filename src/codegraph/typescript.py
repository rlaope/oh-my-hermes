"""Static TypeScript and JavaScript module links and candidate usage lines, without a JS runtime.

This is a lexical subset. A module path resolves when it is relative, when the
nearest tsconfig.json or jsconfig.json maps it, or when it names a package of
this repository. A call-shaped use of an imported name may be shadowed. Never
execute a project parser or a build script, or infer an edge from dynamic
import().
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
import json
from pathlib import Path
import posixpath
import re
from typing import Any

from .sources import read_source

TS_SUFFIXES = (".ts", ".tsx", ".mts", ".cts")
JS_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs")
SUFFIXES = TS_SUFFIXES + JS_SUFFIXES
WEB_MANIFESTS = ("package.json", "tsconfig.json", "jsconfig.json")
_GENERATED = (".d.ts", ".d.mts", ".d.cts", ".generated.ts", ".generated.tsx", ".min.js", ".min.mjs", ".min.cjs")
_TEST_ENDINGS = (".test", ".spec", "-test", "_test", "-spec", "_spec")
# TypeScript source behind the extension that an ESM import spells.
_SOURCE_OF = {".js": (".ts", ".tsx"), ".jsx": (".tsx", ".ts"), ".mjs": (".mts",), ".cjs": (".cts",)}
_BUILT = {"build", "cjs", "dist", "es", "esm", "lib", "out"}
_MAX_CONFIGS = 16
# How far a look ahead goes, in words. A file cannot make each of its words scan the rest.
_MAX_TYPE = 300

_IDENTIFIER = re.compile(r"[^\W\d][\w$]*|\$[\w$]*")
_MODULE = re.compile(r"""['"]([^'"\\\n]+)['"]""")
# A template, a JSX element and a regular expression hold text that is no
# code. Each needs to know what came before it, so they are read in `_tokens`.
_TOKEN = re.compile(
    r"""//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\Z)|'(?:\\.|[^'\\\n])*(?:'|(?=\n)|\Z)"""
    r"""|[^\W\d][\w$]*|\$[\w$]*|\d[\w.]*|=>|\?\.(?!\d)|\.\.\.|[=!]==?|\S""",
    re.DOTALL,
)
_REGEX = re.compile(r"/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/\w*")
_IN_TEMPLATE = re.compile(r"\\.|`|\$\{", re.DOTALL)
_IN_JSX = re.compile(r"[<{]")
_IN_TAG = re.compile(r"""//[^\n]*|/\*.*?(?:\*/|\Z)|"[^"]*(?:"|\Z)|'[^']*(?:'|\Z)|/>|[^\W\d][\w$.:-]*|\S""", re.DOTALL)
_TAG = re.compile(r"<(?:>|([^\W\d][\w$.:-]*))")
_TAG_ARGUMENTS = re.compile(r"\s*<[^<>(){}]*>")
_CLOSING_TAG = re.compile(r"</\s*([\w$.:-]*)\s*>?")
_TYPE_PARAMETER = re.compile(r"\s*(?:,|=|extends\b)")
# A word that an operand follows, so that `/` and `<` after it open a literal.
_BEFORE_OPERAND = set("""
    await case default delete do else extends in instanceof new of return throw typeof void yield
""".split())
_CONTROL = {"if", "while", "for", "with"}
_CODE, _CONTROL_PAREN, _TEMPLATE, _TAG_MODE, _CHILDREN = "{", "(if", "`", "<", "<>"

_MODIFIERS = {"export", "default", "declare", "abstract", "async", "const"}
_MEMBER_MODIFIERS = {
    "abstract", "accessor", "async", "declare", "get", "override", "private", "protected", "public", "readonly",
    "set", "static",
}
_CONTINUES = set("= ( [ , : ? & | + - * / % ! ~ ^ < . => ?. ... == === != !==".split()) | {
    "extends", "implements", "return", "new", "typeof", "keyof", "in", "of", "await", "yield", "is", "as",
}


def is_typescript_test(path: str) -> bool:
    if not path.endswith(SUFFIXES):
        return False
    *directories, name = path.split("/")
    stem = name.rpartition(".")[0]
    # Node's runner and mocha both take every script in `test/`.
    return (stem.endswith(_TEST_ENDINGS) or "__tests__" in directories
            or (name.endswith(JS_SUFFIXES) and "test" in directories))


def is_typescript_source(name: str, directories: tuple[str, ...]) -> bool:
    return (
        name.endswith(SUFFIXES)
        and not name.endswith(_GENERATED)
        and {"generated", "__generated__", ".next", "coverage"}.isdisjoint(directories)
    )


def _is_name(word: str) -> bool:
    return bool(_IDENTIFIER.fullmatch(word))


def _lex(source: str, *, jsx: bool) -> tuple[list[str], list[int], bool]:
    """Tokens, their lines, and whether every element that was opened is closed.

    Comments, text in a template or an element, and string contents of a tag
    give no word. A hole `${...}` gives the words of its code between braces.
    """
    words: list[str] = []
    lines: list[int] = []
    modes: list[str] = []
    closers: dict[str, int] | None = None
    offset = 0
    at = max(0, source.find("\n")) if source.startswith("#!") else 0
    line = 1
    no_regex = 0  # an unclosed `/` scans to the end of its line once
    operand = False  # whether the last word can end an expression

    def add(word: str, start: int) -> None:
        nonlocal line, offset
        line += source.count("\n", offset, start)
        offset = start
        words.append(word)
        lines.append(line)

    while True:
        mode = modes[-1] if modes else ""
        if mode == _TEMPLATE:
            match = _IN_TEMPLATE.search(source, at)
            if match is None:
                break
            at = match.end()
            if match.group() == "`":
                modes.pop()
                operand = True
            elif match.group() == "${":
                add("{", match.start())
                modes.append("${")
                operand = False
            continue
        if mode == _CHILDREN:
            match = _IN_JSX.search(source, at)
            if match is None:
                break
            at = match.start()
            if match.group() == "{":
                add("{", at)
                modes.append(_CODE)
                at += 1
                operand = False
            elif closing := _CLOSING_TAG.match(source, at):
                at = closing.end()
                modes.pop()
                operand = True
            elif tag := _TAG.match(source, at):
                at = _open_tag(source, tag, modes, add)
            else:
                at += 1
            continue
        match = (_IN_TAG if mode == _TAG_MODE else _TOKEN).search(source, at)
        if match is None:
            break
        word, start, at = match.group(), match.start(), match.end()
        if word.startswith(("//", "/*")):
            continue
        if mode == _TAG_MODE:
            if word in {">", "/>"}:
                modes.pop()
                if word == ">":
                    modes.append(_CHILDREN)
                operand = True
            elif word == "{":
                add(word, start)
                modes.append(_CODE)
                operand = False
            continue
        if word == "/" and not operand and start >= no_regex:
            if regex := _REGEX.match(source, start):
                add('"/"', start)  # a value, like a string
                at, operand = regex.end(), True
                continue
            no_regex = source.find("\n", start) % (len(source) + 1)
        if word == "`":
            add(word, start)
            modes.append(_TEMPLATE)
            continue
        if word == "<" and jsx and not operand and (tag := _TAG.match(source, start)):
            if closers is None:
                closers = {item[1]: item.start() for item in _CLOSING_TAG.finditer(source)}
            # `<T,>(value: T)` and `<T>(value: T)` are type parameters.
            generic = tag[1] and _TYPE_PARAMETER.match(source, tag.end())
            if not generic and (source[tag.end():tag.end() + 1] != ">" or closers.get(tag[1] or "", -1) > start):
                at = _open_tag(source, tag, modes, add)
                continue
        add(word, start)
        if word in {"{", "[", "("}:
            control = word == "(" and len(words) > 1 and words[-2] in _CONTROL
            modes.append(_CONTROL_PAREN if control else word)
            operand = False
        elif word in {"}", "]", ")"}:
            opening = modes.pop() if modes else ""
            operand = opening != _CONTROL_PAREN
        else:
            operand = (word[0] in "\"'" or word[0].isalnum() or word[0] in "_$") and word not in _BEFORE_OPERAND
    return words, lines, not {_TAG_MODE, _CHILDREN}.intersection(modes)


def _open_tag(source: str, tag: re.Match[str], modes: list[str], add: Any) -> int:
    add("<", tag.start())
    if not tag[1]:
        modes.append(_CHILDREN)
        return tag.end()
    for i, part in enumerate(tag[1].split(".")):
        if i:
            add(".", tag.start())
        add(part, tag.start())
    modes.append(_TAG_MODE)
    arguments = _TAG_ARGUMENTS.match(source, tag.end())
    return arguments.end() if arguments else tag.end()


def _tokens(source: str, *, jsx: bool) -> tuple[list[str], list[int]]:
    words, lines, closed = _lex(source, jsx=jsx)
    if not closed:  # that `<` was no element
        words, lines, _ = _lex(source, jsx=False)
    return words, lines


def _module_clause(words: list[str], start: int) -> tuple[str, list[str]]:
    """Read a literal, or a default, namespace or named clause ending in from."""
    i = start + 1
    if i >= len(words):
        return "", []
    if words[start] == "import" and (literal := _MODULE.fullmatch(words[i])):
        return literal[1], []
    names = []
    if words[i] == "type" and words[i + 1:i + 2] != ["from"]:
        i += 1
    if i >= len(words):
        return "", []
    if words[start] == "import" and _is_name(words[i]):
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
            if words[i] != "," and not _is_name(words[i]) and not words[i].startswith(('"', "'")):
                return "", []
            if _is_name(words[i]) and words[i + 1:i + 2] in ([","], ["}"]):
                names.append(words[i])
            i += 1
        i += 1
    elif not names:
        return "", []
    if i + 1 < len(words) and words[i] == "from" and (literal := _MODULE.fullmatch(words[i + 1])):
        return literal[1], names
    return "", []


def _required(words: list[str], at: int) -> str:
    """The module of a `require("...")` that begins at `at`."""
    if words[at:at + 2] == ["require", "("] and words[at + 3:at + 4] == [")"] and (not at or words[at - 1] != "."):
        if literal := _MODULE.fullmatch(words[at + 2]):
            return literal[1]
    return ""


def _angles(words: list[str], at: int) -> int:
    """The position after the `<...>` that may begin at `at`."""
    if words[at:at + 1] != ["<"]:
        return at
    depth = 0
    for i in range(at, min(len(words), at + _MAX_TYPE)):
        depth += (words[i] == "<") - (words[i] == ">")
        if not depth:
            return i + 1
    return at


def _pattern(words: list[str], at: int) -> tuple[list[int], int]:
    """Where a declaration binds its names, and the position after its `{...}` or `[...]`."""
    found: list[int] = []
    depth = 0
    default = None  # the depth of a default value, which binds no name
    for i in range(at, len(words)):
        word = words[i]
        if word in {"{", "[", "("}:
            depth += 1
        elif word in {"}", "]", ")"}:
            if default == depth:
                default = None
            depth -= 1
            if not depth:
                return found, i + 1
        elif word == "," and default == depth:
            default = None
        elif word == "=" and default is None:
            default = depth
        elif default is None and _is_name(word) and words[i + 1] in {",", "}", "]", "="}:
            found.append(i)
    return found, len(words) - 4  # unfinished: the first sentinel


class _File:
    """What one file imports and declares, in a single pass over its tokens."""

    def __init__(self, words: list[str], lines: list[int], *, javascript: bool) -> None:
        # Sentinels keep a look past the last word in range.
        self.words, self.lines = [*words, "", "", "", ""], [*lines, *[lines[-1] if lines else 1] * 4]
        self.javascript = javascript
        self.imports: list[dict[str, Any]] = []
        self.found: dict[str, tuple[str, int]] = {}
        self.bindings: dict[str, dict[str, Any]] = {}
        self._bodies: dict[int, str] = {}  # where the body of a class opens -> its name
        self._read(len(words))

    def _read(self, size: int) -> None:
        words = self.words
        depth = 0
        owner, member_depth = "", 0
        for i in range(size):
            word = words[i]
            if not depth:
                self._statement(i)
            elif depth == member_depth:
                self._member(i, owner)
            if self.javascript and word == "require" and (module := _required(words, i)):
                item = {"module": module, "kind": "require", "line": self.lines[i]}
                self.imports.append(item)
                self._bind(i, item)
            if word in {"{", "(", "["}:
                depth += 1
                if i in self._bodies:
                    owner, member_depth = self._bodies[i], depth
            elif word in {"}", ")", "]"}:
                if depth == member_depth:
                    member_depth = 0
                depth = max(0, depth - 1)

    def _add(self, name: str, kind: str, at: int) -> None:
        self.found.setdefault(name, (kind, self.lines[at]))

    def _begins(self, at: int) -> bool:
        """Whether a statement can begin here. A line break ends one that is complete."""
        if not at or self.words[at - 1] in {";", "}"}:
            return True
        return self.lines[at] != self.lines[at - 1] and self.words[at - 1] not in _CONTINUES

    def _statement(self, at: int) -> None:
        words, word = self.words, self.words[at]
        begin = at
        if word in _DECLARES and words[at + 1] != ".":  # not `module.exports`
            while begin and words[begin - 1] in _MODIFIERS:
                if words[begin - 1] == "const" and word != "enum":  # the end of `{...} as const`
                    break
                begin -= 1
        elif words[at + 1] != "." or not _is_name(word):
            return
        if not self._begins(begin):
            return
        if words[at + 1] == ".":
            self._assignment(at)
        elif word in {"import", "export"}:
            self._module(at)
        elif word in {"const", "let", "var"}:
            if words[at + 1] != "enum":
                self._variables(at)
        elif word in {"class", "function", "interface", "enum", "type", "namespace", "module"}:
            name = at + 1 + (word == "function" and words[at + 1] == "*")
            if not _is_name(words[name]) or words[name] in {"extends", "implements"}:
                return
            after = _angles(words, name + 1)
            if (word == "type" and words[after] != "=") or (word in {"namespace", "module"} and words[after] not in {"{", "."}):
                return
            self._add(words[name], word, name)
            if word == "class":
                self._class(words[name], after)

    def _module(self, at: int) -> None:
        words = self.words
        if words[at] == "import" and _is_name(words[at + 1]) and words[at + 2] == "=":
            module = _required(words, at + 3)
            if module and not self.javascript:
                self._import({"module": module, "kind": "import", "line": self.lines[at]}, [words[at + 1]])
            return
        module, names = _module_clause(words, at)
        if module:
            kind = "re_export" if words[at] == "export" else "import"
            self._import({"module": module, "kind": kind, "line": self.lines[at]}, names if kind == "import" else [])

    def _import(self, item: dict[str, Any], names: list[str]) -> None:
        self.imports.append(item)
        self.bindings.update(dict.fromkeys(names, item))

    def _bind(self, at: int, item: dict[str, Any]) -> None:
        """`const {a, b} = require(...)` binds like an import."""
        words = self.words
        if at < 2 or words[at - 1] != "=":
            return
        if _is_name(words[at - 2]) and words[at - 3] in {"const", "let", "var"}:
            self.bindings[words[at - 2]] = item
        elif words[at - 2] == "}":
            begin = at - 2
            while begin and words[begin] != "{" and at - begin < 200:
                begin -= 1
            if begin and words[begin - 1] in {"const", "let", "var"}:
                self.bindings.update((words[i], item) for i in _pattern(words, begin)[0])

    def _variables(self, at: int) -> None:
        words, kind = self.words, self.words[at]
        i = at + 1
        while True:
            if words[i] in {"{", "["}:
                names, i = _pattern(words, i)
                if words[i] not in {"=", ":", "of"}:  # `new Map<string, {...}>()`
                    return
            elif _is_name(words[i]):
                names, i = [i], i + 1
            else:
                return
            for name in names:
                self._add(words[name], kind, name)
            # Skip a type and a value up to the comma before the next name.
            depth, typed, begin = 0, words[i] in {":", "!"}, i
            while i < len(words) - 4:
                word = words[i]
                if word in {"{", "(", "["} or (typed and word == "<"):
                    depth += 1
                elif word in {"}", ")", "]"} or (typed and word == ">"):
                    depth -= 1
                    if depth < 0:
                        return
                elif typed and i - begin > _MAX_TYPE:
                    return
                elif not depth:
                    if word == "=":
                        typed = False
                        i = max(i, _angles(words, i + 1) - 1)  # `<T, R = T>(value: T) => ...`
                    elif word == ";" or (i > at + 1 and word in _DECLARES and self._begins(i)):
                        return
                    elif word == "," and (words[i + 1] in {"{", "["} or words[i + 2] in {"=", ":", ",", ";", ""}):
                        break
                i += 1
            else:
                return
            i += 1

    def _assignment(self, at: int) -> None:
        """`exports.name = ...`, and a function given to a property of a top-level object."""
        words, i = self.words, at
        while _is_name(words[i]) and words[i + 1] == "." and _is_name(words[i + 2]):
            i += 2
        if words[i + 1] != "=":
            return
        owner = words[at:i - 1]
        if self.javascript and owner in (["exports"], ["module", ".", "exports"]):
            self._add(words[i], "export", i)
            return
        value = i + 2 + (words[i + 2] == "async")
        if words[i] != "exports" and words[value] in {"function", "class"}:
            self._add(words[i], words[value], i)

    def _class(self, name: str, at: int) -> None:
        """Find the body, past the type arguments and calls of its heritage."""
        words, depth = self.words, 0
        for i in range(at, min(len(words), at + _MAX_TYPE)):
            word = words[i]
            if word == "{" and not depth:
                self._bodies[i] = name
                return
            if word in {"<", "(", "{", "["}:
                depth += 1
            elif word in {">", ")", "}", "]"}:
                depth -= 1

    def _member(self, at: int, owner: str) -> None:
        words = self.words
        if not _is_name(words[at]) or words[at] == "constructor":
            return
        before = at - 1
        while words[before] in _MEMBER_MODIFIERS or words[before] == "*":
            before -= 1
        if words[before] == "#":
            before -= 1
            while words[before] in _MEMBER_MODIFIERS:
                before -= 1
        while words[before - 1] == "@" and _is_name(words[before]):
            before -= 2
        # After `;`, a block, a decorator, or a line that gave a value.
        if words[before] not in {"{", "}", ";", ")"} and self.lines[before] == self.lines[before + 1]:
            return
        if words[before] in _CONTINUES:
            return
        after = _angles(words, at + 1)
        if words[after] in {"?", "!"}:
            after += 1
        if words[after] == "(":
            self._add(f"{owner}.{words[at]}", "method", at)
            return
        if words[after] == ":":
            after = self._annotated(after + 1)
        if words[after] == "=":
            value = _angles(words, after + 1 + (words[after + 1] == "async"))
            if words[value] == "function" or words[value + 1] == "=>" or (words[value] == "(" and self._arrow(value)):
                self._add(f"{owner}.{words[at]}", "method", at)

    def _annotated(self, at: int) -> int:
        """The position of the `=` after a type, or of what ends the member."""
        depth = 0
        for i in range(at, min(len(self.words), at + _MAX_TYPE)):
            word = self.words[i]
            if word in {"<", "(", "{", "["}:
                depth += 1
            elif word in {">", ")", "}", "]"}:
                depth -= 1
            if depth < 0 or (not depth and word in {"=", ";"}):
                return i
        return len(self.words) - 1

    def _arrow(self, at: int) -> bool:
        """Whether the parentheses at `at` are the parameters of an arrow function."""
        depth = 0
        for i in range(at, min(len(self.words) - 1, at + _MAX_TYPE)):
            depth += (self.words[i] in {"(", "{", "["}) - (self.words[i] in {")", "}", "]"})
            if not depth:
                return self.words[i + 1] in {"=>", ":"}
        return False


_DECLARES = {
    "import", "export", "const", "let", "var", "class", "function", "interface", "enum", "type", "namespace", "module",
}


def scan_typescript_file(
    path: Path, *, rel_path: str, primary_module: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    try:
        source = read_source(path)
    except (OSError, UnicodeDecodeError) as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    words, lines = _tokens(source, jsx=not rel_path.endswith((".ts", ".mts", ".cts")))
    file = _File(words, lines, javascript=rel_path.endswith(JS_SUFFIXES))
    bindings = file.bindings
    for i, word in enumerate(words):
        if word not in bindings or (i and words[i - 1] in {".", "?."}):
            continue
        if (
            words[i + 1:i + 2] == ["("]
            or (words[i + 1:i + 2] in (["."], ["?."]) and words[i + 3:i + 4] == ["("])
            or (i and words[i - 1] == "<" and word[0].isupper())
        ):
            calls = bindings[word].setdefault("call_lines", [])
            if len(calls) < 2 and lines[i] not in calls:
                calls.append(lines[i])
    symbols = [{"name": name.rpartition(".")[2], "kind": kind, "path": rel_path, "line": line,
                "qualified_name": f"{primary_module}:{name}"} for name, (kind, line) in file.found.items()]
    return file.imports, symbols, ""


def _read_json(path: Path) -> dict[str, Any]:
    """A manifest, which may hold comments and trailing commas."""
    try:
        text = re.sub(r'("(?:\\.|[^"\\\n])*")|//[^\n]*|/\*.*?(?:\*/|\Z)', lambda m: m[1] or "", read_source(path),
                      flags=re.DOTALL)
        data = json.loads(re.sub(r'("(?:\\.|[^"\\\n])*")|,(?=\s*[}\]])', lambda m: m[1] or "", text))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _strings(value: Any, depth: int = 0) -> Iterator[str]:
    """Every path in a conditional export."""
    if isinstance(value, str):
        yield value
    elif depth < 8 and isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _strings(item, depth + 1)


def _aliases(repo: Path, config: str, seen: set[str]) -> dict[str, Any]:
    """What a tsconfig and those it extends say about module paths."""
    if config in seen or len(seen) >= _MAX_CONFIGS or config.startswith("../"):
        return {}
    seen.add(config)
    data = _read_json(repo / config)
    directory = posixpath.dirname(config)
    near = lambda path: posixpath.normpath(posixpath.join(directory, path))  # noqa: E731
    found: dict[str, Any] = {}
    extends = data.get("extends")
    for base in extends if isinstance(extends, list) else [extends]:
        if isinstance(base, str) and base.startswith("."):
            found.update(_aliases(repo, near(base if base.endswith(".json") else base + ".json"), seen))
    options = data.get("compilerOptions")
    options = options if isinstance(options, dict) else {}
    if isinstance(base := options.get("baseUrl"), str):
        found["base"] = near(base)
    if isinstance(paths := options.get("paths"), dict):
        around = found.get("base", directory)
        found["paths"] = {
            pattern: [posixpath.normpath(posixpath.join(around, target)) for target in targets if isinstance(target, str)]
            for pattern, targets in paths.items() if isinstance(targets, list)
        }
    references = data.get("references")
    for item in references if "paths" not in found and isinstance(references, list) else []:
        if isinstance(item, dict) and isinstance(path := item.get("path"), str):
            other = _aliases(repo, near(path if path.endswith(".json") else path + "/tsconfig.json"), seen)
            if "paths" in other:
                found.update(other)
                break
    return found


def web_projects(repo: Path, manifests: set[str]) -> dict[str, dict[str, Any]]:
    """The path aliases of each directory with a tsconfig, and the packages this repository holds."""
    aliases: dict[str, Any] = {}
    packages: dict[str, Any] = {}
    for path in sorted(manifests):
        directory, name = posixpath.split(path)
        if name == "package.json":
            data = _read_json(repo / path)
            kept: dict[str, Any] = {key: data[key] for key in ("name", "source", "exports", "imports") if data.get(key)}
            kept["main"] = [data[key] for key in ("source", "module", "main", "types", "typings")
                            if isinstance(data.get(key), str)]
            if len(kept) > 1 or kept["main"]:
                packages[directory] = kept
        elif name in WEB_MANIFESTS and (found := _aliases(repo, path, set())):
            aliases.setdefault(directory, found)
    return {"aliases": aliases, "packages": packages}


def _mapped(patterns: dict[str, Any], module: str) -> tuple[Any, str] | None:
    """The value of the most specific pattern for `module`, and what its `*` stands for."""
    if module in patterns:
        return patterns[module], ""
    best: tuple[int, Any, str] | None = None
    for pattern, value in patterns.items():
        before, star, after = pattern.partition("*")
        if star and module.startswith(before) and module.endswith(after) and len(module) >= len(before) + len(after):
            if best is None or len(before) > best[0]:
                best = len(before), value, module[len(before):len(module) - len(after)]
    return (best[1], best[2]) if best else None


class WebLinks:
    """Resolve the module paths of every TypeScript and JavaScript file."""

    def __init__(self, entries: dict[str, dict[str, Any]], projects: dict[str, dict[str, Any]]) -> None:
        self._entries = entries
        self._paths = {path for path in entries if path.endswith(SUFFIXES)}
        self._aliases = projects["aliases"]
        self._packages = projects["packages"]
        self._named: dict[str, list[str]] = defaultdict(list)
        for directory, package in self._packages.items():
            if isinstance(name := package.get("name"), str):
                self._named[name].append(directory)
        self._known: dict[tuple[str, str, bool], str | None] = {}

    def targets(self, path: str) -> dict[str, dict[str, Any]]:
        targets: dict[str, dict[str, Any]] = {}
        directory, typed = posixpath.dirname(path), path.endswith(TS_SUFFIXES)
        for item in self._entries[path]["imports"] if path in self._entries else ():
            key = (directory, item["module"], typed)
            if key not in self._known:
                self._known[key] = self._resolve(*key)
            if (target := self._known[key]) and target != path:
                targets.setdefault(target, item)
        return targets

    def _file(self, stem: str, typed: bool) -> str | None:
        """The scanned file a path without its extension means, as a bundler would find it."""
        stem = posixpath.normpath(stem)
        base, suffix = posixpath.splitext(stem)
        if typed:  # TypeScript projects commonly spell .ts source as .js in ESM.
            for ext in _SOURCE_OF.get(suffix, ()):
                if base + ext in self._paths:
                    return base + ext
        if stem in self._paths:
            return stem
        suffixes = SUFFIXES if typed else JS_SUFFIXES + TS_SUFFIXES
        for directory in (stem, "index" if stem == "." else posixpath.join(stem, "index")):
            for ext in suffixes:
                if directory + ext in self._paths:
                    return directory + ext
        return None

    def _around(self, directory: str, known: dict[str, Any]) -> Iterator[str]:
        while True:
            if directory in known:
                yield directory
            if not directory:
                return
            directory = posixpath.dirname(directory)

    def _resolve(self, directory: str, module: str, typed: bool) -> str | None:
        module = module.partition("?")[0]  # `./icon.svg?url`
        if module in {".", ".."} or module.startswith(("./", "../")):
            stem = posixpath.join(directory, module)
            if target := self._file(stem, typed):
                return target
            beside = posixpath.normpath(stem)
            return self._entry(beside, "", typed) if beside in self._packages else None
        for around in self._around(directory, self._aliases):
            config = self._aliases[around]
            if mapped := _mapped(config.get("paths", {}), module):
                for target in mapped[0]:
                    if found := self._file(target.replace("*", mapped[1], 1), typed):
                        return found
            if "base" in config and (found := self._file(posixpath.join(config["base"], module), typed)):
                return found
        if module.startswith("#"):
            around = next(self._around(directory, self._packages), None)
            imports = self._packages[around].get("imports") if around is not None else None
            return self._exported(around or "", imports, module, typed) if isinstance(imports, dict) else None
        name = "/".join(module.split("/")[:1 + module.startswith("@")])
        directories = self._named.get(name, [])
        # Two packages may share a name, as fixtures do. The one the file is in wins.
        if len(directories) > 1:
            directories = [near for near in self._around(directory, dict.fromkeys(directories))][:1]
        return self._entry(directories[0], module[len(name) + 1:], typed) if directories else None

    def _exported(self, directory: str, patterns: dict[str, Any], module: str, typed: bool) -> str | None:
        mapped = _mapped(patterns, module)
        for value in _strings(mapped[0]) if mapped else ():
            if found := self._source(directory, value.replace("*", mapped[1]), typed):
                return found
        return None

    def _source(self, directory: str, path: str, typed: bool) -> str | None:
        """The file a manifest names, or the source that `dist/...` was built from."""
        if found := self._file(posixpath.join(directory, path), typed):
            return found
        parts = posixpath.normpath(path).split("/")
        built = next((i for i, part in enumerate(parts) if part in _BUILT), len(parts))
        around = posixpath.join(directory, *parts[:built], "src")
        for i in range(built + 1, len(parts)):
            stem = re.sub(r"(?:\.d)?\.[cm]?[jt]sx?$", "", "/".join(parts[i:]))
            if found := self._file(posixpath.join(around, stem), typed):
                return found
            if parts[i] not in _BUILT:
                break
        # `hooks/dist/hooks.js` is built from `hooks/src`.
        return self._file(posixpath.join(around, "index"), typed) if 0 < built < len(parts) else None

    def _entry(self, directory: str, sub: str, typed: bool) -> str | None:
        package = self._packages[directory]
        below = posixpath.join(directory, sub)
        if sub and self._packages.get(below, {}).get("source"):
            return self._entry(below, "", typed)
        exports = package.get("exports")
        if isinstance(exports, dict) and any(key.startswith(".") for key in exports):
            if found := self._exported(directory, exports, "./" + sub if sub else ".", typed):
                return found
        elif exports and not sub:
            for value in _strings(exports):
                if found := self._source(directory, value, typed):
                    return found
        for value in package["main"] if not sub else ():
            if found := self._source(directory, value, typed):
                return found
        for folder in ("src", "", "lib"):
            if found := self._file(posixpath.join(directory, folder, sub or "index"), typed):
                return found
        return self._entry(below, "", typed) if sub and below in self._packages else None

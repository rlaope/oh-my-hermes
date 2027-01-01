"""Lexical C and C++ declarations and repository-local includes, without a compiler.

The build decides where an `#include` is searched, and nothing here runs a
build. An include links to the file it can only mean: one beside the including
file, one below a usual include directory, or the one path that ends that way.
Macros are not expanded, so what a macro declares is not seen.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import posixpath
import re
from typing import Any

from .sources import read_source

_SOURCES = (".c", ".cc", ".cpp", ".cxx")
CPP_SUFFIXES = (*_SOURCES, ".h", ".hh", ".hpp", ".hxx", ".inl", ".ipp", ".tpp")
_GENERATED = (".pb.h", ".pb.cc", ".generated.h", ".gen.cpp")
_TEST_STEM = re.compile(r"tests?[_-].*|.*[_-](?:unit)?tests?|.*[a-z0-9]Tests?|.*\.(?:spec|test)")
_INCLUDE_DIRECTORIES = ("", "include", "inc", "src", "Public", "Classes")

_TOKEN = re.compile(
    r"""//(?:\\\n|[^\n])*|/\*.*?(?:\*/|\Z)"""
    r"""|^[ \t]*\#(?:\\\n|/\*.*?(?:\*/|\Z)|//[^\n]*|"(?:\\.|[^"\\\n])*"?|'\\?.'|[^\n])*"""
    r"""|(?:u8|[uUL])?R"([^()\\\s]{0,16})\(.*?(?:\)\1"|\Z)"""
    r"""|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?"""
    r"""|[^\W\d]\w*|\.?\d(?:[eEpP][-+]|'?\w|\.)*|::|->|\S""",
    re.DOTALL | re.MULTILINE,
)
_DIRECTIVE = re.compile(r"\s*\#\s*(\w+)\s*(.*)", re.DOTALL)
_INCLUDED = re.compile(r'"([^"\n]+)"|<([^>\n]+)>')
_MACRO = re.compile(r"([^\W\d]\w*)(\(|\s+[^\s/])")

# `<name.h>` of the C library, POSIX and compilers. Any other may be the project's own.
_SYSTEM_HEADERS = {f"{name}.h" for name in """
    aio alloca assert byteswap complex conio cpio crtdbg ctype direct dirent dlfcn elf endian err errno execinfo fcntl
    features fenv float fnmatch ftw getopt glob grp iconv ifaddrs immintrin intrin inttypes io iso646 langinfo libgen
    limits link locale malloc math memory monetary mqueue netdb nl_types paths poll process pthread pty pwd regex
    resolv sched search semaphore setjmp share signal spawn stdalign stdarg stdatomic stdbool stddef stdint stdio
    stdlib stdnoreturn string strings syslog tar termios tgmath threads time uchar ucontext ulimit unistd utime utmp
    utmpx values wchar wctype windows winsock2 wordexp ws2tcpip xlocale
""".split()}
_ACCESS = {"public", "private", "protected"}
_CLASS_KEYS = {"class", "struct", "union", "enum"}
_CONSTANT = {"const", "constexpr", "constinit"}
# Words before a `(` that belong to a declaration but do not name it.
_ATTRIBUTES = {
    "__attribute__", "__attribute", "__declspec", "alignas", "_Alignas", "decltype", "typeof", "__typeof__", "noexcept",
    "explicit", "requires", "throw", "asm", "__asm__", "__asm", "_Pragma", "__pragma", "sizeof",
}
_AFTER_PARAMETERS = {"const", "volatile", "noexcept", "override", "final", "try", "requires", "throw", "mutable"}
_NO_DECLARATION = {
    "static_assert", "_Static_assert", "friend", "asm", "__asm__", "module", "import", "return", "if", "for", "while",
    "do", "switch", "case", "goto", "else", "public", "private", "protected",
}
# No declaration needs more, and every #if keeps a copy.
_MAX_HEAD = 128
_MAX_ANGLES = 512
_MAX_OWNER = 512
# A header that more sources implement is a shared one, such as `server.h`:
# through it, every file would seem to use every other.
_MAX_SOURCES = 4


def is_cpp_source(name: str) -> bool:
    return name.endswith(CPP_SUFFIXES) and not name.endswith(_GENERATED) and not name.startswith("moc_")


def is_cpp_test(path: str) -> bool:
    stem, dot, suffix = path.rpartition("/")[2].rpartition(".")
    return dot + suffix in CPP_SUFFIXES and bool(_TEST_STEM.fullmatch(stem))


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
    return words, lines


def _is_name(word: str) -> bool:
    return word[:1].isidentifier() and word[-1] != '"'


def _chain(head: list[str], end: int) -> int:
    """Where the qualified name that ends at `end` starts, such as `Outer::~Inner`."""
    start = end
    if start and head[start - 1] == "~":
        start -= 1
    while start > 1 and head[start - 1] == "::" and _is_name(head[start - 2]):
        start -= 2
    return start


class _File:
    """One pass over the tokens of a file.

    `head` holds the positions of the current declaration outside brackets, up
    to its body or value. Namespaces, `extern "C"` blocks and classes are
    looked into, any other braces are not.
    """

    def __init__(self, words: list[str], lines: list[int]) -> None:
        self.words, self.lines = [*words, "", ""], lines
        self.includes: list[dict[str, Any]] = []
        self.found: dict[str, tuple[str, int, bool]] = {}  # name -> kind, line, whether it has a body
        self.head: list[int] = []
        # The innermost block and those around it: the class it is, or "", the
        # head to go on with after it, and the next block outwards.
        self.scope: tuple[str, tuple[int, ...], Any] | None = None
        self.type = ""  # the class whose head was just read
        # How the current declaration goes on: `depth` counts open brackets,
        # `open` says whether the head still grows, `value` that a value
        # follows, `starts` that a constructor's member list does, and `body`
        # that the open braces end the declaration.
        self.depth, self.open, self.value, self.starts, self.body = 0, True, False, False, False
        self._read()

    def _reset(self) -> None:
        self.head = []
        self.depth, self.open, self.value, self.starts, self.body = 0, True, False, False, False

    def _keep(self) -> tuple[Any, ...]:
        return (tuple(self.head), self.depth, self.open, self.value, self.starts, self.body, self.scope)

    def _restore(self, kept: tuple[Any, ...]) -> None:
        head, self.depth, self.open, self.value, self.starts, self.body, self.scope = kept
        self.head = list(head)

    def _read(self) -> None:
        words = self.words
        branches: list[tuple[Any, ...]] = []
        dead = 0  # the #if nesting inside an `#if 0`
        resume = no_angles = 0
        for i in range(len(self.lines)):
            word = words[i]
            if word.lstrip()[:1] == "#" and (directive := _DIRECTIVE.match(word)):
                name, rest = directive.groups()
                if name in {"if", "ifdef", "ifndef"}:
                    if dead or (name == "if" and rest.split("/")[0].strip() == "0"):
                        dead += 1
                    if dead < 2:
                        branches.append(self._keep())
                elif name in {"else", "elif", "elifdef", "elifndef"}:
                    # Each branch goes on from where the #if stood.
                    if dead < 2 and branches:
                        self._restore(branches[-1])
                        dead = 0
                elif name == "endif":
                    if dead < 2 and branches:
                        branches.pop()
                    dead = max(0, dead - 1)
                elif not dead:
                    self._directive(name, rest, self.lines[i])
                continue
            if dead or i < resume:
                continue
            if self.depth:
                if word in {"(", "[", "{"}:
                    self.depth += 1
                elif word in {")", "]", "}"}:
                    self.depth -= 1
                    if not self.depth:
                        self._closed(i)
                continue
            if word in {"(", "["}:
                self.depth = 1
                self._add(i)
            elif word == "{":
                self._block(i)
            elif word == "}":
                self._leave(i)
            elif word == ";":
                self._declare(body=False)
                self._reset()
            elif word == ":" and self.open and self._owner() and (
                    len(self.head) == 1 or any(words[k] in _ACCESS for k in self.head)):
                self._reset()  # `public:`, or Qt's `signals:`
            elif word in {"=", ",", ":", "->"} and not self._in_operator():
                self.value = self.value or word == "="
                if word == ":" and self.open:
                    head = {words[k] for k in self.head}
                    self.starts = ")" in head and not head & _CLASS_KEYS
                self.open = False
            elif word == "<" and self.open and self.head and _is_name(words[i - 1]) and not self._in_operator():
                if i >= no_angles:
                    end, closed = self._angles(i)
                    if closed:
                        resume = end
                    else:
                        no_angles = end
            else:
                self._add(i)

    def _add(self, at: int) -> None:
        head, word = self.head, self.words[at]
        if (len(head) == 3 and self.words[head[1]] == "(" and self.words[head[2]] == ")" and self.open
                and _is_name(word) and word not in _AFTER_PARAMETERS):
            self._reset()  # that was a macro call without a semicolon
        if self.open and len(self.head) < _MAX_HEAD:
            self.head.append(at)

    def _owner(self) -> str:
        """The class whose members are being read."""
        return self.scope[0] if self.scope else ""

    def _leave(self, at: int) -> None:
        """A closing brace outside all brackets ends a namespace or a class."""
        self._reset()
        if self.scope:
            _, head, self.scope = self.scope
            if head:  # `struct {...} name;`: the declaration goes on
                self.head = [*head, at]

    def _in_operator(self) -> bool:
        """Whether the next sign is part of a name such as `operator==`."""
        for k in reversed(self.head[-3:]):
            if self.words[k] == "operator":
                return True
            if self.words[k] == "(" or _is_name(self.words[k]):
                return False
        return False

    def _angles(self, at: int) -> tuple[int, bool]:
        """The position after `<...>`, or where it proved to be no bracket."""
        depth = brackets = 0
        for i in range(at, min(len(self.words), at + _MAX_ANGLES)):
            word = self.words[i]
            if word in {";", "{", "}", ""} or word.lstrip()[:1] == "#":
                return i, False
            if word in {"(", "["}:
                brackets += 1
            elif word in {")", "]"}:
                brackets -= 1
            elif not brackets and word in {"<", ">"}:
                depth += 1 if word == "<" else -1
                if not depth:
                    return i + 1, True
        return at + _MAX_ANGLES, False

    def _closed(self, at: int) -> None:
        """A bracket outside all others closed at `at`."""
        if self.body:
            self._reset()
        else:
            self._add(at)

    def _block(self, at: int) -> None:
        """An opening brace outside all brackets."""
        head = [self.words[k] for k in self.head]
        if not self.value and (
                ("namespace" in head and "(" not in head[head.index("namespace"):])
                or (len(head) == 2 and head[0] == "extern" and head[1][0] == '"')):
            self._reset()
            self.scope = ("", (), self.scope)
            return
        before = self.words[at - 1] if at else ""
        self.depth = 1
        if self.value or (self.starts and (_is_name(before) or before == ">")):
            return
        kind = self._declare(body=True)
        if kind == "type":
            after = [*(k for k in self.head if self.words[k] == "typedef"), at]
            if self.type:
                owner = f"{self._owner()}::{self.type}" if self._owner() else self.type
                self._reset()
                self.scope = (owner[:_MAX_OWNER], tuple(after), self.scope)
            else:
                self.head, self.open = after, True
        else:
            self.body = kind != "variable"

    def _directive(self, name: str, rest: str, line: int) -> None:
        if name in {"include", "import", "include_next"}:
            if match := _INCLUDED.match(rest):
                self.includes.append({"module": match[1] or match[2], "line": line,
                                      "kind": "include" if match[1] else "include_system"})
        elif name == "define" and not self.depth and (match := _MACRO.match(rest)):
            # A macro without a value is an include guard or a switch.
            self.found.setdefault(match[1], ("macro", line, True))

    def _note(self, name: str, kind: str, at: int, body: bool) -> None:
        if owner := self._owner():
            if kind != "function" and kind not in _CLASS_KEYS:
                return  # a field or an alias
            kind = "method" if kind == "function" else kind
            name = f"{owner}::{name}"
        # A definition wins over the prototype before it.
        if name not in self.found or (body and not self.found[name][2]):
            self.found[name] = (kind, self.lines[at], body)

    def _declare(self, *, body: bool) -> str:
        """Record what the head declares: "type", "variable" or "function", or "" for none."""
        positions, head = [], []
        skip = False
        for k in self.head:
            word = self.words[k]
            if word == "template" and self.words[k + 1] != "<":
                return ""  # an instantiation of what is declared elsewhere
            if skip:  # the brackets of an attribute
                skip = word not in {")", "]"}
                continue
            if word in _ATTRIBUTES and self.words[k + 1] == "(" and "operator" not in head[-1:]:
                skip = True
                continue
            if word == "[" and self.words[k + 1] == "[":
                skip = True
                continue
            if word in {"template", "export", "inline", "typename"} or word[0] == '"' and "operator" not in head[-1:]:
                continue
            positions.append(k)
            head.append(word)
        # A macro such as `BEGIN_NAMESPACE` may stand before these two.
        if start := next((k for k, word in enumerate(head) if word in {"using", "typedef"}), 0):
            positions, head = positions[start:], head[start:]
        if not head or head[0] in _NO_DECLARATION:
            return ""

        def note(start: int, end: int, kind: str) -> None:
            self._note("".join(head[start:end + 1]), kind, positions[start], body)

        if head[0] == "using":
            if self.value and len(head) > 1 and _is_name(head[1]):
                note(1, 1, "type")
            return ""
        if "concept" in head[:-1]:
            at = head.index("concept") + 1
            note(at, at, "concept")
            return "variable"
        names = [k for k, word in enumerate(head) if _is_name(word)]
        if head[0] == "typedef" and not body:
            if pointer := self._pointer(positions, head):
                self._note(pointer[0], "typedef", pointer[1], body)
            else:
                end = head.index("(") if "(" in head else head.index("[") if "[" in head else len(head)
                if names := [k for k in names if 0 < k < end]:
                    note(names[-1], names[-1], "typedef")
            return ""
        if "operator" in head:
            at = head.index("operator")
            end = next((k for k in range(at + 1, len(head)) if head[k] == "(" and head[k + 1:k + 3] != [")", "("]), 0)
            if end:
                space = " " if _is_name(head[at + 1]) else ""
                self._note("".join(head[_chain(head, at):at + 1]) + space + "".join(head[at + 1:end]),
                           "function", positions[at], body)
                return "function"
            return ""
        key = next((k for k, word in enumerate(head) if word in _CLASS_KEYS), None)
        if key is not None and head[key + 2:key + 4] == ["(", ")"] and _is_name("".join(head[key + 4:key + 5])):
            # `class AVAILABLE(10) Name`
            del positions[key + 1:key + 4], head[key + 1:key + 4]
            names = [k for k, word in enumerate(head) if _is_name(word)]
        if key is not None and "(" not in head[key:]:
            names = [k for k in names if k > key and head[k] not in {"class", "struct", "final"}]
            if body:
                self.type = ""
                if names:
                    start = _chain(head, names[-1])
                    note(start, names[-1], head[key])
                    self.type = "" if head[key] == "enum" else "".join(head[start:names[-1] + 1])
                return "type"
            starts = [k for k in names if head[k - 1] != "::"]
            # `struct Type name;`, and not `class EXPORTED Type;`
            if len(starts) > 1 and not head[starts[0]].isupper():
                note(_chain(head, names[-1]), names[-1], "var")
                return "variable"
            return ""
        if pointer := self._pointer(positions, head):
            self._note(pointer[0], "var" if pointer[2] else "function", pointer[1], body)
            return "variable" if pointer[2] else "function"
        if (end := self._function(head)) is not None:
            start = _chain(head, end)
            if self._owner() and start > 1 and head[end].isupper() and (
                    _is_name(head[start - 1]) or head[start - 1] == "]"):
                return ""  # a field and its attribute: `int count GUARDED_BY(lock);`
            if not start and end == start and head[0] != self._owner().rpartition("::")[2]:
                return ""  # a macro call, and no constructor
            note(start, end, "function")
            return "function"
        end = head.index("[") if "[" in head else len(head)
        names = [k for k in names if k < end]
        if "(" in head or not names or head[end - 1:end] != [head[names[-1]]]:
            return ""
        start = _chain(head, names[-1])
        if head[0] == "{":  # the name after a type's body
            if head[start].isupper():
                return ""
        elif not start:
            return ""
        note(start, names[-1], "const" if _CONSTANT.intersection(head) else "var")
        return "variable"

    def _function(self, head: list[str]) -> int | None:
        """The position of the name before the parameters."""
        name = None
        for k, word in enumerate(head):
            if word != "(" or not k or not _is_name(head[k - 1]) or head[k - 1] in _AFTER_PARAMETERS:
                continue
            if name is not None:
                # `LIKE_PRINTF(1, 2) void log(...)`: a macro call comes first.
                # In half-typed code its parenthesis may still be open.
                closed = head.index(")", name) if ")" in head[name:k] else k
                between = [w for w in head[closed:k] if _is_name(w) and w not in _AFTER_PARAMETERS]
                if len(between) < 2:
                    break
            name = k - 1
        return name

    def _pointer(self, positions: list[int], head: list[str]) -> tuple[str, int, bool] | None:
        """The name in `(*name)(...)`, `(CALL *Type::name[2])(...)` or `(name)(...)`, its position, and if it points."""
        words = self.words
        if "(" not in head:
            return None
        at = positions[head.index("(")] + 1
        stars = 0
        name: list[str] = []
        start = at
        for at in range(at, min(at + 12, len(words) - 2)):
            word = words[at]
            if word in {"*", "&", "^"}:
                stars += 1
                name = []
            elif word == "::" and name or _is_name(word) and (not name or name[-1] == "::"):
                if word not in _CONSTANT:
                    start = start if name else at
                    name.append(word)
            elif _is_name(word) and not stars:
                name, start = [word], at  # `WINAPI *name`
            else:
                break
        if not name or name[-1] == "::" or word not in {")", "["} or not (stars or words[at + 1] == "("):
            return None
        # `f(Type *value)` is a parameter list, `(CALL *value)(...)` is not.
        if word == ")" and words[at + 1] not in {"(", "["} and words[positions[head.index("(")] + 1] not in {"*", "&", "^"}:
            return None
        if word == "[" and words[positions[head.index("(")] + 1] not in {"*", "&", "^"}:
            return None
        return "".join(name), start, bool(stars)


def scan_cpp_file(
    path: Path, *, rel_path: str, primary_module: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    try:
        # An old file may hold comments in a Windows code page. Its names are still ASCII.
        source = read_source(path, errors="replace")
    except OSError as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    file = _File(*_tokens(source))
    symbols = [{"name": name, "kind": kind, "path": rel_path, "line": line, "qualified_name": f"{primary_module}:{name}"}
               for name, (kind, line, _) in file.found.items()]
    return file.includes, symbols, ""


def _implemented(entry: dict[str, Any]) -> set[str]:
    """What a header declares and a source defines. `shop::Cart::total` and `Cart::total` are the same."""
    return {"::".join(symbol["name"].split("::")[-2:]) for symbol in entry["symbols"]
            if symbol["kind"] in {"function", "method", "var", "const"}}


class CppLinks:
    """Resolve every include against the scanned files, and each header to the source that implements it."""

    def __init__(self, entries: dict[str, dict[str, Any]]) -> None:
        self._paths = {path for path in entries if path.endswith(CPP_SUFFIXES)}
        self._named: dict[str, list[str]] = defaultdict(list)
        for path in sorted(self._paths):
            self._named[posixpath.basename(path)].append(path)
        self._known: dict[tuple[str, str, str, str], str | None] = {}
        self._targets: dict[str, dict[str, dict[str, Any]]] = {path: {} for path in self._paths}
        for path in sorted(self._paths):
            for item in entries[path]["imports"]:
                target = self._resolve(path, item["module"].replace("\\", "/"), item["kind"])
                if target and target != path:
                    self._targets[path].setdefault(target, item)
        # Who includes a header uses the sources that implement it.
        names: dict[str, set[str]] = {}
        sources: dict[str, list[str]] = defaultdict(list)
        for path in sorted(self._paths):
            if not path.endswith(_SOURCES):
                continue
            stem = posixpath.splitext(posixpath.basename(path))[0]
            for header in list(self._targets[path]):
                if header.endswith(_SOURCES):
                    continue
                if posixpath.splitext(posixpath.basename(header))[0] == stem:
                    self._implements(path, header)
                    continue
                if is_cpp_test(path):
                    continue
                for name in (path, header):
                    if name not in names:
                        names[name] = _implemented(entries[name])
                if not names[path].isdisjoint(names[header]):
                    sources[header].append(path)
        for header, paths in sources.items():
            if len(paths) <= _MAX_SOURCES:
                for path in paths:
                    self._implements(path, header)

    def _implements(self, source: str, header: str) -> None:
        self._targets[header].setdefault(source, {"module": source, "kind": "re_export", "line": 0})

    def targets(self, path: str) -> dict[str, dict[str, Any]]:
        return self._targets.get(path, {})

    def _resolve(self, path: str, module: str, kind: str) -> str | None:
        directory, name = posixpath.split(path)
        # `<ae.h>` in `adapters/ae.h` is another file of that name.
        own = path if kind != "include" and posixpath.basename(module) == name else ""
        key = (directory, module, kind, own)
        if key not in self._known:
            self._known[key] = self._find(directory, module, own, quoted=kind == "include")
        return self._known[key]

    def _find(self, directory: str, module: str, own: str, *, quoted: bool) -> str | None:
        if quoted and (beside := posixpath.normpath(posixpath.join(directory, module))) in self._paths:
            return beside
        module = posixpath.normpath(module)
        # `<string.h>` is the system's, unless an include directory has its own.
        system = not quoted and module in _SYSTEM_HEADERS
        around = directory
        while True:
            for name in ("include", "inc") if system else _INCLUDE_DIRECTORIES:
                if (path := posixpath.join(around, name, module)) in self._paths and path != own:
                    return path
            if not around:
                break
            around = posixpath.dirname(around)
        if system:
            return None
        module = module.lstrip("./")
        found = [path for path in self._named.get(posixpath.basename(module), ())
                 if path.endswith("/" + module) and path != own]
        if len(found) > 1:
            # The nearest one, unless two are equally near.
            near = [len(posixpath.commonpath([directory, path])) if directory else 0 for path in found]
            found = [path for path, shared in zip(found, near, strict=True) if shared == max(near)]
        return found[0] if len(found) == 1 else None

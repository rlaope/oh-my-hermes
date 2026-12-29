"""Lexical Rust and Go declarations and repository-local module links."""
from __future__ import annotations

from collections import defaultdict
import posixpath
from pathlib import Path
import re

from .sources import read_source
from .typescript import _LEX, _tokens, top_level

# Keep Rust lifetimes distinct from character literals. Ignore raw strings,
# including embedded quotes, without interpreting escapes or running macros.
_RUST = re.compile(r"""b?r(\#{0,255})".*?"\1|'\w+\b(?!')|""" + _LEX.pattern, re.DOTALL)
_GO_IMPORT = re.compile(r'[`"]([\w./~-]+)[`"]')
_RUST_ITEMS = {"fn": "function", "struct": "struct", "enum": "enum", "trait": "trait", "type": "type",
               "const": "const", "static": "static", "mod": "module"}


def _rust_path(words: list[str], start: int) -> str:
    parts = []
    while start < len(words) and words[start].isidentifier():
        parts.append(words[start])
        if words[start + 1:start + 3] != [":", ":"]:
            break
        start += 3
    return "::".join(parts)


def scan_native_file(path: Path, *, rel_path: str, primary_module: str):
    rust = rel_path.endswith(".rs")
    try:
        source = read_source(path)
    except (OSError, UnicodeDecodeError) as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    words, lines = _tokens(source, _RUST if rust else _LEX)
    imports, symbols = [], []
    for i, word in top_level(words):
        if i + 1 >= len(words):
            break
        j = i + 1
        if rust:
            if word == "use" or (word == "mod" and words[j + 1:j + 2] == [";"]):
                if module := _rust_path(words, j):
                    imports.append({"kind": word, "module": module, "line": lines[i]})
            kind = _RUST_ITEMS.get(word)
            if not kind or (word == "const" and words[j] == "fn"):
                continue
            if word == "static" and words[j] == "mut":
                j += 1
        elif word == "import":
            grouped = words[j] == "("
            while j < len(words) and words[j] != ")" and (grouped or lines[j] == lines[i]):
                if literal := _GO_IMPORT.fullmatch(words[j]):
                    imports.append({"kind": "import", "module": literal[1], "line": lines[j]})
                    if not grouped:
                        break
                j += 1
            continue
        elif word == "func":
            if words[j] == "(":  # receiver
                while j < len(words) and words[j] != ")":
                    j += 1
                j += 1
            kind = "function"
        elif word in {"type", "const", "var"}:
            kind = words[j + 1] if j + 1 < len(words) and words[j + 1] in {"interface", "struct"} else word
        else:
            continue
        if j < len(words) and words[j].isidentifier():
            name = words[j]
            symbols.append({"name": name, "kind": kind, "path": rel_path, "line": lines[i],
                            "qualified_name": f"{primary_module}:{name}"})
    return imports, symbols, ""


def go_packages(repo: Path, paths: set[str]) -> dict[str, list[str]]:
    """Map declared module paths to scanned, non-test files; never fetch dependencies."""
    packages = defaultdict(list)
    modules: dict[Path, str] = {}
    for path in sorted(paths):
        if not path.endswith(".go") or path.endswith("_test.go"):
            continue
        directory = (repo / path).parent
        packages["./" + (posixpath.dirname(path) or ".")].append(path)
        root = directory
        while root.is_relative_to(repo):
            if root not in modules:
                try:
                    manifest = root / "go.mod"
                    text = read_source(manifest)
                except (OSError, ValueError):
                    text = ""
                match = re.search(r'(?m)^\s*module\s+"?([\w./~-]+)', text)
                modules[root] = match[1] if match else ""
            if modules[root]:
                key = posixpath.normpath(modules[root] + "/" + directory.relative_to(root).as_posix())
                packages[key].append(path)
                break
            if root == repo:
                break
            root = root.parent
    return packages


def resolve_go(source: str, module: str, packages: dict[str, list[str]]) -> list[str]:
    if module.startswith(("./", "../")):
        module = "./" + posixpath.normpath(posixpath.join(posixpath.dirname(source), module))
    return packages.get(module, [])


def resolve_rust(source: str, module: str, kind: str, paths: set[str]) -> str | None:
    folder, name = posixpath.split(source)
    base = folder if name in {"mod.rs", "lib.rs", "main.rs"} else source[:-3]
    parts = module.split("::")
    if kind == "use":
        if parts[0] == "crate":
            while folder and not any(posixpath.join(folder, root) in paths for root in ("lib.rs", "main.rs")):
                folder = posixpath.dirname(folder)
            base = folder
        elif parts[0] not in {"self", "super"}:
            return None
        if parts[0] in {"self", "crate"}:
            parts = parts[1:]
        else:
            levels = 0
            while levels < len(parts) and parts[levels] == "super":
                base = posixpath.dirname(base)
                levels += 1
            parts = parts[levels:]
    # The final segment of a use is often a symbol, not a module. A super
    # reference can point at an item directly in the parent module.
    target = None
    if module.startswith("super::"):
        for candidate in (base + ".rs", posixpath.join(base, "mod.rs"), posixpath.join(base, "lib.rs")):
            if candidate in paths and candidate != source:
                target = candidate
                break
    for part in parts:
        base = posixpath.join(base, part)
        for candidate in (base + ".rs", posixpath.join(base, "mod.rs")):
            if candidate in paths and candidate != source:
                target = candidate
                break
    return target

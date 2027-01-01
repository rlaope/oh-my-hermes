from __future__ import annotations

import ast
import codecs
from contextlib import ExitStack
import json
import os
import stat
import tomllib
from pathlib import Path
from typing import Any

from ..plugin_bundle.omh.codegraph_context import SUMMARY_FORMAT_VERSION, SUMMARY_NAME, file_stamp
from ..system.local_store import file_lock
from .render import summary_slice, summarize_codegraph
from .refresh import remember_overview, try_overview
from .cache import (
    CACHE_FILE_NAME,
    ParseCache,
    cache_entry_matches,
    codegraph_cache_dir,
    load_codegraph_cache,
    save_codegraph_cache,
    scan_looks_truncated,
    safe_cache_directory,
    write_private,
)
from .sources import BinarySource, MAX_SOURCE_BYTES, IgnoreRules, ignore_rules, read_source, read_source_bytes, sensitive
from .cpp import CPP_SUFFIXES, CppLinks, is_cpp_source, scan_cpp_file
from .csharp import CSHARP_SUFFIX, CSharpLinks, PRIVATE_CSHARP, csharp_projects, is_csharp_source, scan_csharp_file
from .dart import DART_SUFFIX, dart_packages, is_dart_source, resolve_dart, scan_dart_file
from .impact import refresh_impact_index
from .python import PYTHON_MANIFESTS, PythonLinks, python_roots
from .golang import GO_SUFFIX, GoLinks, PRIVATE_GO, go_packages, scan_go
from .rust import PRIVATE_RUST, RUST_MANIFEST, RUST_SUFFIX, RustLinks, rust_crates, scan_rust
from .typescript import (
    JS_SUFFIXES, TS_SUFFIXES, WEB_MANIFESTS, WebLinks, is_typescript_source, scan_typescript_file, web_projects,
)
from .selection import _is_test_module
from .schema import CLAIM_BOUNDARY, CODEGRAPH_SCHEMA_VERSION, resolve_repo_root, utc_now


EXCLUDED_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "node_modules",
    ".pnpm-store",
    "dist",
    "build",
    "target",
    "vendor",
    "coverage",
    ".next",
    ".worktrees",
    ".codegraph",
    ".omc",
    ".omo",
    ".hermes",
    ".claude",
    ".codex",
    ".cursor",
    ".openclaw",
    ".opencode",
    ".pi",
    ".antigravity",
    ".agents",
    ".dart_tool",
}
EXCLUDED_RELATIVE_DIRS = {(".omh", "codegraph")}
# Project files that say where a module name leads. The walk notes them for the linkers.
MANIFEST_NAMES = {*WEB_MANIFESTS, *PYTHON_MANIFESTS, RUST_MANIFEST}
# What only the linker of a language needs. It is cached with the imports, not published.
_PRIVATE_IMPORTS = {"csharp": PRIVATE_CSHARP, "go": PRIVATE_GO, "rust": PRIVATE_RUST}
# Every language the scanner reads, in the order the text output lists them.
LANGUAGE_LABELS = {
    "python": "Python", "typescript": "TypeScript", "javascript": "JavaScript", "rust": "Rust", "go": "Go",
    "dart": "Dart", "csharp": "C#", "cpp": "C/C++",
}


def build_codegraph(
    repo: str | Path,
    *,
    generated_at: str | None = None,
    force: bool = False,
    use_cache: bool = True,
    omh_home: Path | None = None,
) -> dict[str, Any]:
    """Scan `repo` into an `omh_codegraph/v1` graph.

    With `use_cache` (the default) a per-file cache under
    `<omh_home>/codegraph/<repo-hash>/` lets unchanged files skip the parse;
    `force` re-parses every file and lets a scan replace a cache the
    node-drop guard would otherwise keep.
    """
    return _build(repo, generated_at=generated_at, force=force, use_cache=use_cache,
                  omh_home=omh_home, overview=False)


def build_overview(repo: str | Path, *, omh_home: Path | None = None) -> dict[str, Any]:
    """Refresh the same cache for commands that consume only a summary."""
    return _build(repo, generated_at=None, force=False, use_cache=True, omh_home=omh_home, overview=True)


def _build(
    repo: str | Path, *, generated_at: str | None, force: bool,
    use_cache: bool, omh_home: Path | None, overview: bool,
) -> dict[str, Any]:
    repo_root = resolve_repo_root(repo)
    warnings: list[str] = []
    cache_dir = codegraph_cache_dir(repo_root, omh_home=omh_home) if use_cache else None
    # The parse cache and its projections are replaced atomically one at a time.
    # Serialize writers so a different build cannot supply one of our stamps.
    with ExitStack() as stack:
        if cache_dir is not None:
            try:
                if not safe_cache_directory(cache_dir):
                    raise OSError("unsafe cache directory")
                lock = cache_dir / f".{CACHE_FILE_NAME}.lock"
                if lock.is_symlink() or (lock.exists() and (not lock.is_file() or lock.stat().st_nlink != 1)):
                    raise OSError("unsafe cache lock")
                state = stack.enter_context(file_lock(cache_dir / CACHE_FILE_NAME, private=True))
                if not state["enforced"]:
                    raise OSError("cache lock unavailable")
            except OSError as exc:
                warnings.append(f"cache_write_error: {exc}")
                cache_dir = None
        return _scan(repo_root, generated_at, force, cache_dir, overview, warnings)


def _scan(repo_root: Path, generated_at: str | None, force: bool, cache_dir: Path | None,
          overview: bool, warnings: list[str]) -> dict[str, Any]:
    manifests: set[str] = set()
    paths = _source_files(repo_root, warnings, manifests)
    scripts, package_dirs = _read_pyproject_scripts(repo_root, warnings)
    parsed: dict[str, tuple] = {}
    if overview and cache_dir is not None and not warnings:
        result = try_overview(cache_dir, repo_root, paths, scripts, package_dirs,
                              _projects(repo_root, set(paths), manifests), _extractors(), parsed)
        if result is not None:
            return result
    # Normalize the manifest once, not once per Python file. Preserve package
    # name order: the first matching alias determines the canonical module.
    package_prefixes = [
        ([part for part in Path(base).parts if part not in (".", "")], [part for part in name.split(".") if part])
        for name, base in sorted(package_dirs.items())
    ]
    python_modules = {
        path: _module_names_for_path(path, package_prefixes) for path in paths if path.endswith(".py")
    }
    extractors = _extractors()
    module_to_paths = _module_to_paths(python_modules)
    package_script_tags = _package_script_tags_by_path(module_to_paths, scripts, package_dirs)
    previous = (
        load_codegraph_cache(cache_dir, repo_root=repo_root, package_dirs=package_dirs)
        if cache_dir is not None and not force
        else ParseCache()
    )
    cached_entries = previous.entries
    fresh_entries: dict[str, dict[str, Any]] = {}

    files: list[dict[str, Any]] = []
    symbols: list[dict[str, Any]] = []
    parse_error_count = 0
    parsed_file_count = 0
    reparsed_file_count = 0

    # A single path-ordered traversal lets us sort symbols and edges locally
    # without re-sorting graph-wide tuples or changing their published order.
    for rel_path, stat_result in sorted(paths.items()):
        language, scan = extractors[rel_path.rpartition(".")[2]]
        if language != "python":
            primary_module = rel_path
            tags = ["test"] if _is_test_module(rel_path) else []
        else:
            module_names = python_modules[rel_path]
            primary_module = module_names[0] if module_names else rel_path.removesuffix(".py").replace("/", ".")
            tags = _entrypoint_tags(rel_path, package_script_tags.get(rel_path, []))
        record: dict[str, Any] = {
            "path": rel_path,
            "kind": language,
            "imports": [],
            "defines": [],
            "entrypoint_tags": tags,
        }
        cached = cached_entries.get(rel_path)
        entry: dict[str, Any] | None = None
        if isinstance(stat_result, OSError):
            imports, file_symbols = [], []
            error_message = f"{type(stat_result).__name__}: {stat_result}"
        elif (
            cached is not None
            and cached.get("ctime_ns") == stat_result.st_ctime_ns
            and cache_entry_matches(
                cached,
                rel_path=rel_path,
                size=stat_result.st_size,
                mtime_ns=stat_result.st_mtime_ns,
                primary_module=primary_module,
            )
        ):
            imports = cached["imports"]
            file_symbols = cached["symbols"]
            error_message = ""
            entry = cached
        else:
            try:
                if rel_path in parsed:
                    imports, file_symbols, error_message = parsed[rel_path]
                else:
                    imports, file_symbols, error_message = scan(
                        repo_root / rel_path, rel_path=rel_path, primary_module=primary_module
                    )
            except BinarySource:
                continue
            except (RecursionError, MemoryError, ValueError, LookupError) as exc:
                # A deep source can exhaust a parser, and a half-typed one can surprise a
                # lexical reader. Either costs this file, not its neighbors.
                imports, file_symbols, error_message = [], [], f"{type(exc).__name__}: {exc}"
        if error_message:
            parse_error_count += 1
            record["parse_error"] = error_message
            warnings.append(f"parse_error: {rel_path}: {error_message}")
            files.append(record)
            continue

        parsed_file_count += 1
        private = _PRIVATE_IMPORTS.get(language)
        record["imports"] = [item for item in imports if item["kind"] not in private] if private else imports
        record["defines"] = entry["defines"] if entry is not None else [sym["qualified_name"] for sym in file_symbols]
        files.append(record)
        symbols.extend(sorted(file_symbols, key=lambda sym: (sym["line"], sym["qualified_name"])))
        if entry is None:
            reparsed_file_count += 1
            fresh_entries[rel_path] = {
                "size": stat_result.st_size,
                "mtime_ns": stat_result.st_mtime_ns,
                "ctime_ns": stat_result.st_ctime_ns,
                "primary_module": primary_module,
                "imports": imports,
                "defines": record["defines"],
                "symbols": file_symbols,
            }
        else:
            fresh_entries[rel_path] = entry

    # Link only after all parsers have excluded binary inputs. A hit can now
    # acquire or lose a target without re-parsing the importer.
    dart_paths = {path for path in fresh_entries if path.endswith(DART_SUFFIX)}
    projects = _projects(repo_root, set(fresh_entries), manifests)
    web = WebLinks(fresh_entries, projects["web"])
    linkers = {"csharp": CSharpLinks(fresh_entries, projects["csharp"]), "cpp": CppLinks(fresh_entries),
               "typescript": web, "javascript": web,
               "go": GoLinks(fresh_entries, projects["go"]), "rust": RustLinks(fresh_entries, projects["rust"]),
               "python": PythonLinks(fresh_entries, module_to_paths, projects["python"])}
    ts_sites: dict[tuple[str, str], dict[str, Any]] = {}
    edges: list[dict[str, str]] = []
    # Both private projections need only internal imports. Keep references
    # to those edges instead of filtering the full graph twice on each edit.
    internal_edges: list[dict[str, str]] = []
    for record in files:
        rel_path, language = record["path"], record["kind"]
        imports_to: set[str] = set()
        internal: set[str] = set()
        for item in record["imports"]:
            module = str(item["module"])
            imports_to.add(_import_edge_target(item))
            if language in linkers:
                continue  # linked below, for the whole file at once
            if language == "dart":
                if target := resolve_dart(rel_path, module, projects["dart"], dart_paths):
                    internal.add(target)
                    ts_sites.setdefault((rel_path, target), item)

        if language in linkers and rel_path in fresh_entries:
            for target, item in linkers[language].targets(rel_path).items():
                internal.add(target)
                ts_sites[rel_path, target] = item

        # Emit in (source, kind, target) order. Repeated imports or aliases
        # collapse to one edge, not one import record.
        for target in sorted(set(record["defines"])):
            edges.append({"from": rel_path, "to": target, "kind": "defines"})
        for target in sorted(imports_to):
            edges.append({"from": rel_path, "to": target, "kind": "imports"})
        for target in sorted(internal):
            if target in fresh_entries:
                edge = {"from": rel_path, "to": target, "kind": "imports_internal"}
                edges.append(edge)
                internal_edges.append(edge)

    if cache_dir is not None:
        old_symbols = previous.symbol_count
        if not force and (
            scan_looks_truncated(cached_file_count=previous.file_count, scanned_file_count=len(fresh_entries))
            or scan_looks_truncated(cached_file_count=old_symbols, scanned_file_count=len(symbols))
        ):
            warnings.append(
                f"cache_guard: parsed files {previous.file_count} -> {len(fresh_entries)}, "
                f"symbols {old_symbols} -> {len(symbols)}; previous cache kept (pass --force to accept this tree)"
            )
        else:
            cache_dirty = (
                force
                or reparsed_file_count > 0
                or len(fresh_entries) != len(cached_entries)
                or len(cached_entries) != previous.file_count
            )
            if cache_dirty:
                try:
                    save_codegraph_cache(
                        cache_dir, repo_root=repo_root, package_dirs=package_dirs, entries=fresh_entries
                    )
                except OSError as exc:
                    warnings.append(f"cache_write_error: {type(exc).__name__}: {exc}")

    if cache_dir is not None:
        try:
            refresh_impact_index(
                cache_dir, repo_root, entries=fresh_entries, edges=internal_edges, ts_sites=ts_sites,
                complete=not warnings,
            )
        except OSError as exc:
            warnings.append(f"impact_index_error: {type(exc).__name__}: {exc}")
    warnings = sorted(dict.fromkeys(warnings))
    stats = {
        "file_count": len(files),
        **{f"{lang}_file_count": sum(f["kind"] == lang for f in files)
           for lang in LANGUAGE_LABELS},
        "parsed_file_count": parsed_file_count,
        "parse_error_count": parse_error_count,
        "symbol_count": len(symbols),
        "edge_count": len(edges),
        "internal_import_edge_count": len(internal_edges),
        "entrypoint_file_count": sum(1 for record in files if record["entrypoint_tags"]),
        "warning_count": len(warnings),
    }
    graph = {
        "schema_version": CODEGRAPH_SCHEMA_VERSION,
        "repo_root": str(repo_root),
        "generated_at": generated_at or utc_now(),
        "files": files,
        "symbols": symbols,
        "edges": edges,
        "stats": stats,
        "warnings": warnings,
        "claim_boundary": CLAIM_BOUNDARY,
    }
    if cache_dir is not None:
        try:
            path = cache_dir / SUMMARY_NAME
            if not warnings and fresh_entries:
                payload = {
                    "format_version": SUMMARY_FORMAT_VERSION,
                    "repo_root": str(repo_root),
                    "cache_stamp": file_stamp(cache_dir / CACHE_FILE_NAME),
                    "text": summary_slice({"files": files, "edges": internal_edges}),
                }
                write_private(path, json.dumps(payload, ensure_ascii=False) + "\n")
            elif path.exists() and not path.is_symlink():
                write_private(path, "{}\n")
        except (OSError, ValueError) as exc:
            warnings.append(f"summary_cache_error: {type(exc).__name__}: {exc}")
            stats["warning_count"] = len(warnings)
    if overview:
        result = summarize_codegraph(graph)
        if cache_dir is not None and not warnings and fresh_entries and len(paths) == len(fresh_entries):
            remember_overview(cache_dir, result, fresh_entries, scripts, package_dirs, projects)
        return result
    return graph


def _projects(repo_root: Path, paths: set[str], manifests: set[str]) -> dict[str, Any]:
    """What the project files say about links. It equals its own JSON round trip."""
    return {
        "go": go_packages(repo_root, {path for path in paths if path.endswith(GO_SUFFIX)}),
        "dart": dart_packages(repo_root, {path for path in paths if path.endswith(DART_SUFFIX)}),
        "csharp": csharp_projects(repo_root, {path for path in paths if path.endswith(CSHARP_SUFFIX)}),
        "python": python_roots({path for path in manifests if path.endswith(PYTHON_MANIFESTS)}),
        "rust": rust_crates(repo_root, {path for path in manifests if path.endswith(RUST_MANIFEST)}),
        "web": web_projects(repo_root, {path for path in manifests if path.endswith(WEB_MANIFESTS)}),
    }


def scan_native_file(
    path: Path, *, rel_path: str, primary_module: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    scan = scan_rust if rel_path.endswith(RUST_SUFFIX) else scan_go
    return scan(path, rel_path=rel_path, primary_module=primary_module)


def _extractors():
    """Bind once per scan, including the Python AST and the shared web lexer."""
    return {
        "py": ("python", _scan_python_file),
        **{ext[1:]: ("typescript", scan_typescript_file) for ext in TS_SUFFIXES},
        **{ext[1:]: ("javascript", scan_typescript_file) for ext in JS_SUFFIXES},
        "rs": ("rust", scan_native_file),
        "go": ("go", scan_native_file),
        DART_SUFFIX[1:]: ("dart", scan_dart_file),
        CSHARP_SUFFIX[1:]: ("csharp", scan_csharp_file),
        **{ext[1:]: ("cpp", scan_cpp_file) for ext in CPP_SUFFIXES},
    }


def _scan_python_file(
    path: Path, *, rel_path: str, primary_module: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Parse one file into `(imports, symbols, error)`; the error is empty on success."""
    try:
        data = read_source_bytes(path)
        # Preserve the decode warning for a truncated BOM. For complete files
        # let Python interpret its own encoding declaration and BOM together.
        if 0 < len(data) < len(codecs.BOM_UTF8) and codecs.BOM_UTF8.startswith(data):
            data.decode("utf-8")
        tree = ast.parse(data, filename=rel_path)
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    visitor = _SourceVisitor(rel_path=rel_path, module_name=primary_module)
    visitor.visit(tree)
    visitor.imports.sort(key=lambda item: (item["line"], item["kind"], item["module"], str(item["name"])))
    return visitor.imports, visitor.symbols, ""


def _source_files(
    repo_root: Path, warnings: list[str], manifests: set[str] | None = None,
) -> dict[str, os.stat_result | OSError]:
    """Carry repository components through the walk and reuse each entry's stat.

    The paths of the project files it passes go to `manifests`. An ignore rule
    does not hide them: a package may ignore a manifest that Git tracks.

    No source is reopened for discovery. Graph records, warnings and cache keys
    are sorted at publication, so directory enumeration order is immaterial.
    """
    paths: dict[str, os.stat_result | OSError] = {}
    extractors = _extractors()
    pending = [(str(repo_root), (), IgnoreRules([]))]
    while pending:
        directory, parts, inherited = pending.pop()
        # Like os.walk(followlinks=False), check again before descending in
        # case a queued directory has since been replaced by a link.
        if parts and os.path.islink(directory):
            continue
        try:
            with os.scandir(directory) as entries:
                children = list(entries)
            rules = inherited
            if any(child.name.lower() == ".gitignore" for child in children):
                rules = ignore_rules(directory, len(parts), inherited)
            for entry in children:
                name = entry.name
                if sensitive(name):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        child = (*parts, name)
                        if not _is_excluded_dir(child) and not rules.ignored(child, True):
                            pending.append((entry.path, child, rules))
                        continue
                except OSError as exc:
                    warnings.append(f"walk_error: {entry.path}: {exc}")
                    continue
                if manifests is not None and name in MANIFEST_NAMES:
                    manifests.add("/".join((*parts, name)))
                if "." not in name or name.rpartition(".")[2] not in extractors:
                    continue
                if name.endswith(TS_SUFFIXES + JS_SUFFIXES) and not is_typescript_source(name, parts):
                    continue
                if name.endswith(DART_SUFFIX) and not is_dart_source(name):
                    continue
                if name.endswith(CSHARP_SUFFIX) and not is_csharp_source(name, parts):
                    continue
                if name.endswith(CPP_SUFFIXES) and not is_cpp_source(name):
                    continue
                if rules.ignored((*parts, name), False):
                    continue
                rel_path = "/".join((*parts, name))
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    paths[rel_path] = exc
                    continue
                if stat.S_ISLNK(info.st_mode):
                    warnings.append(f"skipped_symlink: {rel_path}")
                elif not stat.S_ISREG(info.st_mode):
                    warnings.append(f"skipped_special_file: {rel_path}")
                elif info.st_size <= MAX_SOURCE_BYTES:
                    paths[rel_path] = info
        except (OSError, ValueError) as exc:
            warnings.append(f"walk_error: {directory}: {exc}")
    return paths


def _is_excluded_dir(parts: tuple[str, ...]) -> bool:
    if not parts:
        return False
    if any(part in EXCLUDED_DIR_NAMES for part in parts):
        return True
    return any(parts[: len(excluded)] == excluded for excluded in EXCLUDED_RELATIVE_DIRS)


def _module_to_paths(python_modules: dict[str, list[str]]) -> dict[str, list[str]]:
    mapping: dict[str, list[str]] = {}
    for rel_path, names in python_modules.items():
        for module_name in names:
            mapping.setdefault(module_name, []).append(rel_path)
    return {module: sorted(dict.fromkeys(items)) for module, items in sorted(mapping.items())}


def _module_names_for_path(rel_path: str, package_prefixes: list[tuple[list[str], list[str]]]) -> list[str]:
    parts = rel_path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        return []
    names = []
    for base, package in package_prefixes:
        if parts[: len(base)] == base:
            names.append(".".join(package + parts[len(base) :]))
    names.append(".".join(parts))
    if parts[0] == "src" and len(parts) > 1:
        names.append(".".join(parts[1:]))
    return list(dict.fromkeys(name for name in names if name))


def _resolve_from_import_module(node: ast.ImportFrom, *, rel_path: str, current_module: str) -> str:
    if node.level == 0:
        return node.module or ""
    if rel_path == "__init__.py":
        package = "" if current_module == "__init__" else current_module
    elif rel_path.endswith("/__init__.py"):
        package = current_module
    else:
        package = current_module.rpartition(".")[0]
    package_parts = [part for part in package.split(".") if part]
    drop = node.level - 1
    if drop:
        package_parts = package_parts[: max(0, len(package_parts) - drop)]
    if node.module:
        package_parts.extend(part for part in node.module.split(".") if part)
    return ".".join(package_parts)


def _import_edge_target(item: dict[str, Any]) -> str:
    if item["kind"] == "from_import" and item.get("name"):
        return f"{item['module']}:{item['name']}"
    return str(item["module"])


class _SourceVisitor(ast.NodeVisitor):
    """Collect definitions and imports in one pass over Python statements.

    Expressions cannot contain import statements or named class/function
    definitions. The non-statement containers of suites are exception
    handlers and match cases.
    """

    def __init__(self, *, rel_path: str, module_name: str) -> None:
        self.rel_path = rel_path
        self.module_name = module_name
        self.stack: list[str] = []
        self.symbols: list[dict[str, Any]] = []
        self.imports: list[dict[str, Any]] = []

    def generic_visit(self, node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                self.visit(child)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            item: dict[str, Any] = {"kind": "import", "module": alias.name, "name": None, "line": node.lineno}
            if alias.asname:
                item["alias"] = alias.asname
            self.imports.append(item)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = _resolve_from_import_module(node, rel_path=self.rel_path, current_module=self.module_name)
        for alias in node.names:
            item = {"kind": "from_import", "module": module, "name": alias.name, "line": node.lineno}
            if node.level:
                item["level"] = node.level
            if alias.asname:
                item["alias"] = alias.asname
            self.imports.append(item)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._add_symbol(node.name, "class", node.lineno)
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._add_symbol(node.name, "function", node.lineno)
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._add_symbol(node.name, "async_function", node.lineno)
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def _add_symbol(self, name: str, kind: str, line: int) -> None:
        qualified_parts = [self.module_name, *self.stack, name]
        self.symbols.append(
            {
                "name": name,
                "qualified_name": ".".join(part for part in qualified_parts if part),
                "kind": kind,
                "path": self.rel_path,
                "line": line,
            }
        )


def _entrypoint_tags(rel_path: str, package_script_tags: list[str]) -> list[str]:
    tags: list[str] = []
    name = rel_path.rpartition("/")[2]
    if rel_path.startswith("tests/") or name.startswith("test_"):
        tags.append("test")
    if rel_path.startswith("src/commands/") and name != "__init__.py":
        tags.append("cli_command")
    if rel_path in {"src/cli/__init__.py", "src/cli/__main__.py"}:
        tags.append("cli_entrypoint")
    if rel_path.startswith("src/plugin_bundle/omh/tools/") and name != "__init__.py":
        tags.append("plugin_tool")
    tags.extend(package_script_tags)
    return sorted(dict.fromkeys(tags))


def _package_script_tags_by_path(
    module_to_paths: dict[str, list[str]],
    scripts: dict[str, str],
    package_dirs: dict[str, str],
) -> dict[str, list[str]]:
    scanned = {path for paths in module_to_paths.values() for path in paths}
    tags_by_path: dict[str, list[str]] = {}
    for script_name, target in sorted(scripts.items()):
        module = target.split(":", 1)[0].strip()
        if not module:
            continue
        rel_paths = list(module_to_paths.get(module, []))
        rel_paths.extend(_resolve_module_paths_from_package_dirs(module, package_dirs))
        for rel_path in sorted(dict.fromkeys(rel_paths)):
            if rel_path in scanned:
                tags_by_path.setdefault(rel_path, []).append(f"package_script:{script_name}")
    return {path: sorted(tags) for path, tags in tags_by_path.items()}


def _read_pyproject_scripts(repo_root: Path, warnings: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    path = repo_root / "pyproject.toml"
    if not path.exists():
        return {}, {}
    try:
        data = tomllib.loads(read_source(path))
    except (OSError, ValueError) as exc:
        warnings.append(f"pyproject_read_error: {type(exc).__name__}: {exc}")
        return {}, {}
    project = data.get("project", {})
    scripts = project.get("scripts", {}) if isinstance(project, dict) else {}
    tool = data.get("tool", {})
    setuptools = tool.get("setuptools", {}) if isinstance(tool, dict) else {}
    package_dir = setuptools.get("package-dir", {}) if isinstance(setuptools, dict) else {}
    clean_scripts = {str(name): str(target) for name, target in scripts.items()} if isinstance(scripts, dict) else {}
    clean_package_dir = (
        {str(name): str(target) for name, target in package_dir.items()} if isinstance(package_dir, dict) else {}
    )
    return clean_scripts, clean_package_dir


def _resolve_module_paths_from_package_dirs(module: str, package_dirs: dict[str, str]) -> list[str]:
    paths: list[str] = []
    for package_name, package_path in sorted(package_dirs.items(), key=lambda item: len(item[0]), reverse=True):
        if not package_name:
            continue
        if module != package_name and not module.startswith(package_name + "."):
            continue
        suffix = module[len(package_name) :].lstrip(".")
        base = Path(package_path)
        rel_base = base / Path(*suffix.split(".")) if suffix else base
        paths.append(rel_base.with_suffix(".py").as_posix())
        paths.append((rel_base / "__init__.py").as_posix())
    return paths

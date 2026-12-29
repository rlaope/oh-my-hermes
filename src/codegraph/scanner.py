from __future__ import annotations

import ast
import os
import stat
import tomllib
from pathlib import Path
from typing import Any

from .cache import (
    NODE_DROP_GUARD_RATIO,
    cache_entry_matches,
    codegraph_cache_dir,
    load_codegraph_cache,
    save_codegraph_cache,
    scan_looks_truncated,
)
from .impact import refresh_impact_index
from .typescript import is_typescript_source, is_typescript_test, resolve_typescript_import, scan_typescript_file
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
}
EXCLUDED_RELATIVE_DIRS = {(".omh", "codegraph")}


def build_codegraph(
    repo: str | Path,
    *,
    generated_at: str | None = None,
    force: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Scan `repo` into an `omh_codegraph/v1` graph.

    With `use_cache` (the default) a per-file cache under
    `<omh_home>/codegraph/<repo-hash>/` lets unchanged files skip the parse;
    `force` re-parses every file and lets a scan replace a cache the
    node-drop guard would otherwise keep.
    """
    repo_root = resolve_repo_root(repo)
    warnings: list[str] = []
    paths = _source_files(repo_root, warnings)
    scripts, package_dirs = _read_pyproject_scripts(repo_root, warnings)
    python_modules = {
        path: _module_names_for_path(path, package_dirs) for path in paths if path.endswith(".py")
    }
    ts_paths = paths.keys() - python_modules.keys()
    module_to_paths = _module_to_paths(python_modules)
    package_script_tags = _package_script_tags_by_path(repo_root, module_to_paths, scripts, package_dirs)
    cache_dir = codegraph_cache_dir(repo_root) if use_cache else None
    cached_entries = (
        load_codegraph_cache(cache_dir, repo_root=repo_root, package_dirs=package_dirs)
        if cache_dir is not None and not force
        else {}
    )
    fresh_entries: dict[str, dict[str, Any]] = {}

    files: list[dict[str, Any]] = []
    symbols: list[dict[str, Any]] = []
    edge_keys: set[tuple[str, str, str]] = set()
    parse_error_count = 0
    parsed_file_count = 0
    reparsed_file_count = 0

    ts_sites: dict[tuple[str, str], dict[str, Any]] = {}
    for rel_path, stat_result in paths.items():
        typescript = rel_path in ts_paths
        if typescript:
            primary_module = rel_path
            tags = ["test"] if is_typescript_test(rel_path) else []
        else:
            module_names = python_modules[rel_path]
            primary_module = module_names[0] if module_names else rel_path.removesuffix(".py").replace("/", ".")
            tags = _entrypoint_tags(rel_path, package_script_tags.get(rel_path, []))
        record: dict[str, Any] = {
            "path": rel_path,
            "kind": "typescript" if typescript else "python",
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
            scan = scan_typescript_file if typescript else _scan_python_file
            imports, file_symbols, error_message = scan(
                repo_root / rel_path, rel_path=rel_path, primary_module=primary_module
            )
        if error_message:
            parse_error_count += 1
            record["parse_error"] = error_message
            warnings.append(f"parse_error: {rel_path}: {error_message}")
            files.append(record)
            continue

        parsed_file_count += 1
        record["imports"] = imports
        record["defines"] = [symbol["qualified_name"] for symbol in file_symbols]
        files.append(record)
        symbols.extend(file_symbols)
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

        for qualified_name in record["defines"]:
            edge_keys.add((rel_path, qualified_name, "defines"))
        for item in imports:
            module = str(item["module"])
            name = item.get("name")
            edge_keys.add((rel_path, _import_edge_target(item), "imports"))
            if typescript:
                target = resolve_typescript_import(rel_path, module, ts_paths)
                if target is not None:
                    edge_keys.add((rel_path, target, "imports_internal"))
                    ts_sites.setdefault((rel_path, target), item)
                continue
            for internal_path in _resolve_internal_import(module, str(name) if name else None, module_to_paths):
                edge_keys.add((rel_path, internal_path, "imports_internal"))

    cache_dirty = False
    if cache_dir is not None:
        if not force and scan_looks_truncated(
            cached_file_count=len(cached_entries), scanned_file_count=len(files)
        ):
            warnings.append(
                f"cache_guard: {len(files)} scanned files is under "
                f"{int(len(cached_entries) * NODE_DROP_GUARD_RATIO)} of the {len(cached_entries)} the previous "
                "codegraph cache indexed; the previous cache is kept (pass --force to accept this tree)"
            )
        else:
            cache_dirty = (
                force
                or reparsed_file_count > 0
                or len(fresh_entries) != len(cached_entries)
            )
            if cache_dirty:
                try:
                    save_codegraph_cache(
                        cache_dir, repo_root=repo_root, package_dirs=package_dirs, entries=fresh_entries
                    )
                except OSError as exc:
                    warnings.append(f"cache_write_error: {type(exc).__name__}: {exc}")

    edges = [
        {"from": source, "to": target, "kind": kind}
        for source, target, kind in sorted(edge_keys, key=lambda item: (item[0], item[2], item[1]))
    ]
    if cache_dir is not None:
        try:
            refresh_impact_index(
                cache_dir, repo_root, entries=fresh_entries, edges=edges, ts_sites=ts_sites,
                dirty=cache_dirty, complete=not warnings,
            )
        except OSError as exc:
            warnings.append(f"impact_index_error: {type(exc).__name__}: {exc}")
    files = sorted(files, key=lambda item: item["path"])
    symbols = sorted(symbols, key=lambda item: (item["path"], item["line"], item["qualified_name"]))
    warnings = sorted(dict.fromkeys(warnings))
    stats = {
        "file_count": len(files),
        "python_file_count": len(python_modules),
        "typescript_file_count": len(ts_paths),
        "parsed_file_count": parsed_file_count,
        "parse_error_count": parse_error_count,
        "symbol_count": len(symbols),
        "edge_count": len(edges),
        "internal_import_edge_count": sum(1 for edge in edges if edge["kind"] == "imports_internal"),
        "entrypoint_file_count": sum(1 for record in files if record["entrypoint_tags"]),
        "warning_count": len(warnings),
    }
    return {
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


def _scan_python_file(
    path: Path, *, rel_path: str, primary_module: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Parse one file into `(imports, symbols, error)`; the error is empty on success."""
    try:
        source = path.read_text(encoding="utf-8").removeprefix("\ufeff")
        tree = ast.parse(source, filename=rel_path)
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        return [], [], f"{type(exc).__name__}: {exc}"
    visitor = _SourceVisitor(rel_path=rel_path, module_name=primary_module)
    visitor.visit(tree)
    visitor.imports.sort(key=lambda item: (item["line"], item["kind"], item["module"], str(item["name"])))
    return visitor.imports, visitor.symbols, ""


def _source_files(repo_root: Path, warnings: list[str]) -> dict[str, os.stat_result | OSError]:
    """Carry repository components through the walk and reuse each entry's stat.

    No source is reopened for discovery. Graph records, warnings and cache keys
    are sorted at publication, so directory enumeration order is immaterial.
    """
    paths: dict[str, os.stat_result | OSError] = {}
    pending: list[tuple[str, tuple[str, ...]]] = [(str(repo_root), ())]
    while pending:
        directory, parts = pending.pop()
        # Like os.walk(followlinks=False), check again before descending in
        # case a queued directory has since been replaced by a link.
        if parts and os.path.islink(directory):
            continue
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    name = entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            child = (*parts, name)
                            if not _is_excluded_dir(child):
                                pending.append((entry.path, child))
                            continue
                    except OSError as exc:
                        warnings.append(f"walk_error: {entry.path}: {exc}")
                        continue
                    if not name.endswith(".py") and not is_typescript_source(name, parts):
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
                    else:
                        paths[rel_path] = info
        except OSError as exc:
            warnings.append(f"walk_error: {exc.filename or directory}: {exc}")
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


def _module_names_for_path(rel_path: str, package_dirs: dict[str, str]) -> list[str]:
    parts = rel_path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        return []
    names = _package_dir_module_names(parts, package_dirs) if package_dirs else []
    names.append(".".join(parts))
    if parts[0] == "src" and len(parts) > 1:
        names.append(".".join(parts[1:]))
    return list(dict.fromkeys(name for name in names if name))


def _package_dir_module_names(rel_parts: list[str], package_dirs: dict[str, str]) -> list[str]:
    names: list[str] = []
    for package_name, package_path in sorted(package_dirs.items()):
        base_parts = tuple(part for part in Path(package_path).parts if part not in (".", ""))
        if base_parts:
            if tuple(rel_parts[: len(base_parts)]) != base_parts:
                continue
            suffix_parts = rel_parts[len(base_parts) :]
        else:
            suffix_parts = rel_parts
        package_parts = [part for part in package_name.split(".") if part]
        module_parts = [*package_parts, *suffix_parts]
        if module_parts:
            names.append(".".join(module_parts))
    return names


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


def _resolve_internal_import(module: str, name: str | None, module_to_paths: dict[str, list[str]]) -> list[str]:
    candidates = [module]
    if name and name != "*":
        candidates.append(f"{module}.{name}" if module else name)
    resolved: list[str] = []
    for candidate in candidates:
        resolved.extend(module_to_paths.get(candidate, []))
    return sorted(dict.fromkeys(resolved))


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
    repo_root: Path,
    module_to_paths: dict[str, list[str]],
    scripts: dict[str, str],
    package_dirs: dict[str, str],
) -> dict[str, list[str]]:
    tags_by_path: dict[str, list[str]] = {}
    for script_name, target in sorted(scripts.items()):
        module = target.split(":", 1)[0].strip()
        if not module:
            continue
        rel_paths = list(module_to_paths.get(module, []))
        rel_paths.extend(_resolve_module_paths_from_package_dirs(module, package_dirs))
        for rel_path in sorted(dict.fromkeys(rel_paths)):
            if (repo_root / rel_path).exists():
                tags_by_path.setdefault(rel_path, []).append(f"package_script:{script_name}")
    return {path: sorted(tags) for path, tags in tags_by_path.items()}


def _read_pyproject_scripts(repo_root: Path, warnings: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    path = repo_root / "pyproject.toml"
    if not path.exists():
        return {}, {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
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

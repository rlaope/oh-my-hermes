"""Machine-local per-file cache for `omh codegraph` builds (#4185).

`omh codegraph build` parses every scanned source file on every run,
so a large repository pays the full parse cost each time even when one file
changed. The cache keeps the parse result per repository-relative path,
validated by `(size, mtime_ns, ctime_ns)`, under `<omh_home>/codegraph/<repo-hash>/`, so
the repository itself stays clean and unchanged files are not re-parsed.

The cache is a speed-up only: a missing, unreadable or stale entry costs one
parse, and the graph built with or without the cache has the same schema and
the same content. `save_codegraph_cache` writes atomically, and the caller
(`build_codegraph`) keeps a previous cache when a scan looks truncated by a
transient I/O error.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ..local_store import atomic_write_text
from ..paths import default_omh_home

CODEGRAPH_CACHE_SCHEMA_VERSION = "omh_codegraph_cache/v1"
CACHE_FILE_NAME = "entries.json"

# A scan that finds fewer than 20% of the files the previous cache indexed
# looks like a transient walk error, not an edit; the previous cache is kept
# unless the caller passes `force`.
NODE_DROP_GUARD_RATIO = 0.2

# A path-derived key stays stable for a repository across machines' roots and
# keeps the directory name filesystem-safe.
_REPO_HASH_LENGTH = 16


def codegraph_cache_dir(repo_root: Path, *, omh_home: Path | None = None) -> Path:
    root = Path(omh_home) if omh_home is not None else default_omh_home()
    digest = hashlib.sha256(str(repo_root).encode("utf-8")).hexdigest()[:_REPO_HASH_LENGTH]
    return root / "codegraph" / digest


def load_codegraph_cache(
    cache_dir: Path, *, repo_root: Path, package_dirs: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """Return the cached per-file entries, or `{}` when there is nothing usable.

    A corrupt file, another schema, or a different pyproject `package-dir`
    layout (which changes every module's qualified names) is a cache miss, not
    an error.
    """
    path = cache_dir / CACHE_FILE_NAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(payload, dict) or payload.get("schema_version") != CODEGRAPH_CACHE_SCHEMA_VERSION:
        return {}
    if payload.get("repo_root") != str(repo_root) or payload.get("package_dirs") != package_dirs:
        return {}
    entries = payload.get("entries")
    if not isinstance(entries, dict):
        return {}
    return {str(key): value for key, value in entries.items() if isinstance(value, dict)}


def save_codegraph_cache(
    cache_dir: Path, *, repo_root: Path, package_dirs: dict[str, str], entries: dict[str, dict[str, Any]]
) -> Path:
    path = cache_dir / CACHE_FILE_NAME
    payload = {
        "schema_version": CODEGRAPH_CACHE_SCHEMA_VERSION,
        "repo_root": str(repo_root),
        "package_dirs": package_dirs,
        "entries": entries,
    }
    # The cache is machine-only and read in full even for a one-file change.
    atomic_write_text(path, json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n")
    return path


def cache_entry_matches(
    entry: dict[str, Any],
    *,
    size: int,
    mtime_ns: int,
    primary_module: str | None = None,
) -> bool:
    if entry.get("size") != size or entry.get("mtime_ns") != mtime_ns:
        return False
    if primary_module is not None and entry.get("primary_module") != primary_module:
        return False
    imports = entry.get("imports")
    defines = entry.get("defines")
    symbols = entry.get("symbols")
    return (
        isinstance(imports, list)
        and isinstance(defines, list)
        and isinstance(symbols, list)
        and all(
            isinstance(item, dict)
            and isinstance(item.get("module"), str)
            and isinstance(item.get("kind"), str)
            and isinstance(item.get("line"), int)
            and isinstance(item.get("call_lines", []), list)
            and all(isinstance(line, int) for line in item.get("call_lines", []))
            for item in imports
        )
        and all(isinstance(name, str) for name in defines)
        and all(
            isinstance(sym, dict)
            and isinstance(sym.get("line"), int)
            and all(isinstance(sym.get(field), str) for field in ("path", "kind", "name", "qualified_name"))
            for sym in symbols
        )
    )


def scan_looks_truncated(*, cached_file_count: int, scanned_file_count: int) -> bool:
    if cached_file_count <= 0:
        return False
    return scanned_file_count < cached_file_count * NODE_DROP_GUARD_RATIO

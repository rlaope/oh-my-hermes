"""Machine-local per-file cache for `omh codegraph` builds (#4185).

The cache keeps the parse result per repository-relative path,
validated by `(size, mtime_ns, ctime_ns)`, under `<omh_home>/codegraph/<repo-hash>/`, so
the repository itself stays clean and unchanged files are not re-parsed.

The cache is a speed-up only: a missing, unreadable or stale entry costs one
parse, and the graph built with or without the cache has the same schema and
the same content. `save_codegraph_cache` writes atomically, and the caller
(`build_codegraph`) keeps a previous cache when a scan looks truncated by a
transient I/O error.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

from ..paths import default_omh_home

CODEGRAPH_CACHE_SCHEMA_VERSION = "omh_codegraph_cache/v3"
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


def safe_cache_directory(directory: Path) -> bool:
    try:
        return directory.resolve() == directory.absolute()
    except (OSError, RuntimeError):
        return False


def write_private(path: Path, text: str) -> None:
    write_private_parts(path, (text.encode("utf-8"),))


def write_private_parts(path: Path, parts: tuple[bytes | memoryview, ...]) -> None:
    """Create at 0600 with O_EXCL and O_NOFOLLOW where available, then rename."""
    if not safe_cache_directory(path.parent) or path.is_symlink():
        raise OSError("unsafe cache path")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            for part in parts:
                stream.write(part)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


@dataclass
class ParseCache:
    entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    file_count: int = 0
    symbol_count: int = 0


def load_codegraph_cache(
    cache_dir: Path, *, repo_root: Path, package_dirs: dict[str, str]
) -> ParseCache:
    """Keep the prior drop baseline even when the extractor or package layout changes."""
    path = cache_dir / CACHE_FILE_NAME
    try:
        if not safe_cache_directory(cache_dir) or not stat.S_ISREG(path.lstat().st_mode):
            return ParseCache()
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return ParseCache()
            payload = json.load(stream)
    except (OSError, ValueError, RecursionError):
        return ParseCache()
    if not isinstance(payload, dict) or payload.get("repo_root") != str(repo_root):
        return ParseCache()
    entries = payload.get("entries")
    if not isinstance(entries, dict):
        return ParseCache()
    records = {key: e for key, e in entries.items() if isinstance(e, dict) and isinstance(e.get("symbols"), list)}
    current = (payload.get("schema_version") == CODEGRAPH_CACHE_SCHEMA_VERSION
               and payload.get("package_dirs") == package_dirs)
    return ParseCache(records if current else {}, len(records), sum(len(e["symbols"]) for e in records.values()))


def save_codegraph_cache(
    cache_dir: Path, *, repo_root: Path, package_dirs: dict[str, str], entries: dict[str, dict[str, Any]]
) -> Path:
    path = cache_dir / CACHE_FILE_NAME
    payload = {
        "schema_version": CODEGRAPH_CACHE_SCHEMA_VERSION,
        "repo_root": str(repo_root),
        "package_dirs": package_dirs,
    }
    # One complete member per line. JSON strings cannot contain a literal
    # newline, so a summary refresh can replace an entry without decoding
    # the entire graph. Older readers still see a normal JSON object.
    prefix = json.dumps(payload, separators=(",", ":"))[:-1] + ',"entries":{'
    rows = (json.dumps(name) + ":" + json.dumps(entry, separators=(",", ":"))
            for name, entry in entries.items())
    write_private(path, prefix + "\n" + ",\n".join(rows) + "\n}}\n")
    return path


def cache_entry_matches(
    entry: dict[str, Any],
    *,
    size: int,
    mtime_ns: int,
    primary_module: str,
    rel_path: str,
) -> bool:
    if entry.get("size") != size or entry.get("mtime_ns") != mtime_ns:
        return False
    if entry.get("primary_module") != primary_module:
        return False
    imports = entry.get("imports")
    defines = entry.get("defines")
    symbols = entry.get("symbols")
    if not isinstance(imports, list) or not isinstance(defines, list) or not isinstance(symbols, list):
        return False
    if len(defines) != len(symbols):
        return False
    # Index required fields once on hits. An incomplete entry is a cache miss.
    try:
        for item in imports:
            if not (
                isinstance(item, dict)
                and isinstance(item["module"], str)
                and isinstance(item["kind"], str)
                and isinstance(item["line"], int)
            ):
                return False
            if item["kind"] == "using_alias" and (not isinstance(item.get("name"), str) or not item["name"]):
                return False
            if "call_lines" in item:
                lines = item["call_lines"]
                if not isinstance(lines, list) or not all(isinstance(line, int) for line in lines):
                    return False
        for name, sym in zip(defines, symbols, strict=True):
            if not (
                isinstance(name, str)
                and isinstance(sym, dict)
                and sym["path"] == rel_path
                and isinstance(sym["line"], int)
                and isinstance(sym["kind"], str)
                and isinstance(sym["name"], str)
                and sym["qualified_name"] == name
            ):
                return False
    except KeyError:
        return False
    return True


def scan_looks_truncated(*, cached_file_count: int, scanned_file_count: int) -> bool:
    if cached_file_count <= 0:
        return False
    return scanned_file_count < cached_file_count * NODE_DROP_GUARD_RATIO

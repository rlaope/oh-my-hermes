"""Refresh a graph overview when an edit leaves import resolution unchanged.

The ordinary scanner owns all linking. This optional index binds its result to
the exact parse cache, impact hints, project configuration and source stamps.
A miss returns to the scanner, including for additions and removals.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Any

from ..plugin_bundle.omh.codegraph_context import IMPACT_INDEX, SUMMARY_NAME, file_stamp
from .cache import (
    CACHE_FILE_NAME, CODEGRAPH_CACHE_SCHEMA_VERSION, cache_entry_matches,
    scan_looks_truncated, write_private, write_private_parts,
)
from .csharp import CSHARP_SUFFIX, csharp_projects
from .dart import DART_SUFFIX, dart_packages
from .native import go_packages
from .schema import utc_now

_INDEX = "overview.idx"
_VERSION = "omh_codegraph_overview/v1"
_STAMPS = ("size", "mtime_ns", "ctime_ns")
# These languages link by the names that other files declare, not by imports alone.
_LINKED_BY_NAME = {"csharp", "cpp"}
_FILES = (CACHE_FILE_NAME, IMPACT_INDEX, SUMMARY_NAME)


def _read(path: Path, limit: int) -> bytes:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("expected a regular cache file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("cache outside the overview budget")
        data = stream.read(info.st_size + 1)
        if len(data) != info.st_size:
            raise ValueError("cache changed during read")
        return data


def _publish(directory: Path, index: dict[str, Any]) -> None:
    index["files"] = [file_stamp(directory / name) for name in _FILES]
    body = json.dumps(index, separators=(",", ":"))
    digest = hashlib.sha256(body.encode()).hexdigest()
    write_private(directory / _INDEX, digest + "\n" + body + "\n")


def remember_overview(directory: Path, summary: dict, entries: dict, scripts: dict,
                      package_dirs: dict, packages: dict, pubspecs: dict,
                      projects: dict) -> None:
    try:
        _publish(directory, {
            "version": _VERSION, "cache": CODEGRAPH_CACHE_SCHEMA_VERSION,
            "summary": summary, "scripts": scripts, "package_dirs": package_dirs, "go": packages,
            "dart": pubspecs, "csharp": projects,
            "sources": {p: [row[k] for k in _STAMPS] for p, row in entries.items()},
        })
    except (OSError, ValueError):
        # This index is optional. A changed cache stamp makes an old index miss.
        return


def _impact_lines(data: bytes, changed: str, stamp: list[int]) -> tuple[dict, list[bytes]]:
    """Only buckets recording a site or test involving the edit need new stamps."""
    lines = data.splitlines(keepends=True)
    header = json.loads(lines.pop(0))
    if list(map(len, lines)) != header["sizes"]:
        raise ValueError("incomplete impact index")
    needle = json.dumps(changed).encode() + b":"
    for i, line in enumerate(lines):
        if needle not in line:
            continue
        bucket = json.loads(line)
        for site in bucket.values():
            if changed in site["files"]:
                site["files"][changed] = stamp
        lines[i] = (json.dumps(bucket, separators=(",", ":")) + "\n").encode()
        header["sizes"][i] = len(lines[i])
    return header, lines


def _names(symbols: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {(item["qualified_name"], item["kind"]) for item in symbols}


def _refresh_one(directory: Path, root: Path, index: dict, changed: str, stamp: list[int],
                 extractors: dict, parsed: dict) -> bool:
    data = _read(directory / CACHE_FILE_NAME, 128 << 20)
    marker = b"\n" + json.dumps(changed).encode() + b":"
    start = data.index(marker) + len(marker)
    end = data.index(b"\n", start)
    if data[end - 1:end] == b",":  # comma between object members
        end -= 1
    old = json.loads(data[start:end])
    size, mtime, ctime = index["sources"][changed]
    primary = old["primary_module"]
    if (not isinstance(primary, str) or old["ctime_ns"] != ctime or not cache_entry_matches(
            old, size=size, mtime_ns=mtime, rel_path=changed, primary_module=primary)):
        return False
    language, scan = extractors[changed.rpartition(".")[2]]
    result = scan(root / changed, rel_path=changed, primary_module=primary)
    imports, symbols, error = parsed[changed] = result
    if error or imports != old["imports"]:
        return False
    if language in _LINKED_BY_NAME and _names(symbols) != _names(old["symbols"]):
        return False

    # Import sites (including TS call lines), resolution and entrypoints are
    # identical. Only definitions can affect the overview's counts.
    defines = [item["qualified_name"] for item in symbols]
    stats = index["summary"]["stats"]
    count = stats["symbol_count"] + len(symbols) - len(old["symbols"])
    if scan_looks_truncated(cached_file_count=stats["symbol_count"], scanned_file_count=count):
        return False
    stats["symbol_count"] = count
    stats["edge_count"] += len(set(defines)) - len(set(old["defines"]))
    row = {**old, **dict(zip(_STAMPS, stamp, strict=True)), "symbols": symbols, "defines": defines}
    replacement = json.dumps(row, separators=(",", ":")).encode()
    header, lines = _impact_lines(_read(directory / IMPACT_INDEX, 32 << 20), changed, stamp)
    overview = json.loads(_read(directory / SUMMARY_NAME, 8192))
    if header["cache_stamp"] != index["files"][0] or overview["cache_stamp"] != index["files"][0]:
        return False
    if [file_stamp(directory / name) for name in _FILES] != index["files"]:
        return False
    view = memoryview(data)
    write_private_parts(directory / CACHE_FILE_NAME, (view[:start], replacement, view[end:]))
    header["cache_stamp"] = overview["cache_stamp"] = file_stamp(directory / CACHE_FILE_NAME)
    write_private_parts(directory / IMPACT_INDEX, ((json.dumps(header) + "\n").encode(), *lines))
    write_private(directory / SUMMARY_NAME, json.dumps(overview, ensure_ascii=False) + "\n")
    index["sources"][changed] = stamp
    _publish(directory, index)
    return True


def try_overview(directory: Path, root: Path, paths: dict, scripts: dict, package_dirs: dict,
                 extractors: dict, parsed: dict) -> dict | None:
    try:
        checksum, _, body = _read(directory / _INDEX, 16 << 20).rstrip(b"\n").partition(b"\n")
        if checksum != hashlib.sha256(body).hexdigest().encode():
            return None
        index = json.loads(body)
        summary = index["summary"]
        sources = index["sources"]
        if (index["version"] != _VERSION or index["cache"] != CODEGRAPH_CACHE_SCHEMA_VERSION
                or summary["repo_root"] != str(root) or sources.keys() != paths.keys()
                or scripts != index["scripts"] or package_dirs != index["package_dirs"]
                or index["files"] != [file_stamp(directory / name) for name in _FILES]
                or go_packages(root, {p for p in paths if p.endswith(".go")}) != index["go"]
                or dart_packages(root, {p for p in paths if p.endswith(DART_SUFFIX)}) != index["dart"]
                or csharp_projects(root, {p for p in paths if p.endswith(CSHARP_SUFFIX)}) != index["csharp"]):
            return None
        changes = []
        for name, info in paths.items():
            if isinstance(info, OSError):
                return None
            stamp = [info.st_size, info.st_mtime_ns, info.st_ctime_ns]
            if sources[name] != stamp:
                changes.append((name, stamp))
                if len(changes) > 1:
                    return None
        if changes:
            if not _refresh_one(directory, root, index, *changes[0], extractors, parsed):
                return None
        else:
            # A successful no-op build renews the hook's existing 24-hour lifetime.
            path = directory / SUMMARY_NAME
            write_private_parts(path, (_read(path, 8192),))
            _publish(directory, index)
        return {**summary, "generated_at": utc_now()}
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
        return None

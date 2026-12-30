"""Prepare small local impact hints during a codegraph build.

The first JSON line indexes byte lengths for fixed SHA-256 buckets. A turn
reads just that header and the target bucket, regardless of repository size.
"""
from __future__ import annotations

from collections import defaultdict, deque
import json
from pathlib import Path
from typing import Any

from ..plugin_bundle.omh.codegraph_context import BUCKET_COUNT, IMPACT_INDEX, IMPACT_SCHEMA, file_stamp, impact_bucket
from .cache import CACHE_FILE_NAME, write_private
from .selection import _is_test_module, _reverse_import_index


def _test_chains(reverse: dict[str, set[str]], tests: set[str]) -> dict[str, list[str]]:
    # One multi-source traversal, rather than a full selection per target.
    imports: dict[str, list[str]] = defaultdict(list)
    for target, sources in sorted(reverse.items()):
        for source in sources:
            imports[source].append(target)
    chains = {path: [path] for path in tests}
    pending = deque(sorted(tests))
    while pending:
        source = pending.popleft()
        if len(chains[source]) > 4:
            continue
        for target in imports[source]:
            if target not in chains:
                chains[target] = [target, *chains[source]]
                pending.append(target)
    return chains


def _sites(
    target: str,
    reverse: dict[str, list[str]],
    ts_sites: dict[tuple[str, str], dict[str, Any]],
    tests: set[str],
) -> tuple[list[tuple[str, int]], set[str]]:
    """Find up to two non-test uses, passing through short TS barrel chains."""
    seen = {target}
    pending = deque([[target]])
    sites: list[tuple[str, int]] = []
    checked = {target}
    while pending and len(sites) < 2:
        chain = pending.popleft()
        for path in reverse.get(chain[-1], ()):
            if path in seen or path in tests:
                continue
            seen.add(path)
            item = ts_sites.get((path, chain[-1]), {})
            if item.get("kind") == "re_export" and len(chain) < 3:
                pending.append([*chain, path])
                continue
            line = (item.get("call_lines") or [item.get("line", 0)])[0]
            sites.append((path, line))
            checked.update([*chain, path])
            if len(sites) == 2:
                break
    return sites, checked


def refresh_impact_index(
    cache_dir: Path,
    repo_root: Path,
    *,
    entries: dict[str, dict[str, Any]],
    edges: list[dict[str, str]],
    ts_sites: dict[tuple[str, str], dict[str, Any]],
    complete: bool,
) -> None:
    path = cache_dir / IMPACT_INDEX
    if not complete or not entries:
        if path.is_file() and path.stat().st_size > 3:
            write_private(path, "{}\n")
        return
    # A full relink also repairs stale hints after an interrupted publication
    # or a changed module manifest, even if no source needed parsing.
    header = {
        "schema_version": IMPACT_SCHEMA, "repo_root": str(repo_root),
        "cache_stamp": file_stamp(cache_dir / CACHE_FILE_NAME),
    }
    reverse = _reverse_import_index({"edges": edges}, set(entries))
    tests = {path for path in entries if _is_test_module(path)}
    chains = _test_chains(reverse, tests)
    sources = {name: sorted(paths) for name, paths in reverse.items()}
    buckets: list[dict[str, Any]] = [{} for _ in range(BUCKET_COUNT)]
    for target in sorted(reverse.keys() - tests):
        sites, checked = _sites(target, sources, ts_sites, tests)
        chain = chains.get(target, [])
        if not sites and not chain:
            continue
        checked.update(chain)
        buckets[impact_bucket(target)][target] = {
            "sites": sites, "test": chain[-1] if chain else "",
            "files": {
                name: [entries[name][key] for key in ("size", "mtime_ns", "ctime_ns")]
                for name in sorted(checked)
            },
        }
    # JSON's default ASCII escapes keep character counts equal to byte counts.
    lines = [json.dumps(bucket, separators=(",", ":")) + "\n" if bucket else "{}\n" for bucket in buckets]
    header["sizes"] = [len(line) for line in lines]
    write_private(path, json.dumps(header) + "\n" + "".join(lines))

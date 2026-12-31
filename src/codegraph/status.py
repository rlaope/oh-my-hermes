"""Say whether a repository has a code graph index, how old it is, and what reads it.

Read-only: it compares file metadata with the parse cache. It never parses a
source, builds the index or writes a file, so asking does not change the answer.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import os
from pathlib import Path
import stat
import time
from typing import Any

from ..plugin_bundle.omh import runtime_paths
from ..plugin_bundle.omh.codegraph_context import MAX_AGE, SUMMARY_NAME, read_summary
from ..plugin_bundle.omh.codegraph_hint import impact_ready
from .cache import CACHE_FILE_NAME, codegraph_cache_dir, load_codegraph_cache
from .scanner import LANGUAGE_LABELS, _extractors, _read_pyproject_scripts, _source_files
from .schema import CLAIM_BOUNDARY, resolve_repo_root

CODEGRAPH_STATUS_SCHEMA_VERSION = "omh_codegraph_status/v1"
MAX_DRIFT_EXAMPLES = 5
OVERVIEW_SETTING = "codegraph_context"


def codegraph_status(repo: str | Path, *, omh_home: Path, hermes_home: Path) -> dict[str, Any]:
    root = resolve_repo_root(repo)
    warnings: list[str] = []
    cache_dir = codegraph_cache_dir(root, omh_home=omh_home)
    _, package_dirs = _read_pyproject_scripts(root, warnings)
    cache = load_codegraph_cache(cache_dir, repo_root=root, package_dirs=package_dirs)
    paths = _source_files(root, warnings)
    changed, added = [], []
    for path, info in sorted(paths.items()):
        entry = cache.entries.get(path)
        if entry is None:
            added.append(path)
        elif isinstance(info, OSError) or (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != tuple(
            entry.get(key) for key in ("size", "mtime_ns", "ctime_ns")
        ):
            changed.append(path)
    removed = sorted(cache.entries.keys() - paths.keys())
    if not cache.file_count:
        state = "missing"
    elif not cache.entries:
        state = "unusable"
    else:
        state = "outdated" if changed or added or removed else "current"

    extractors = _extractors()
    languages = Counter(extractors[path.rpartition(".")[2]][0] for path in cache.entries if path in paths)
    overview_on = _setting(hermes_home, OVERVIEW_SETTING) == "true"
    overview_ready = bool(read_summary(omh_home, root))
    built = 0.0 if state == "missing" else _built(cache_dir)
    return {
        "schema_version": CODEGRAPH_STATUS_SCHEMA_VERSION,
        "repo_root": str(root),
        "omh_home": str(omh_home),
        "hermes_home": str(hermes_home),
        "index_path": str(cache_dir / CACHE_FILE_NAME),
        "state": state,
        "built_at": datetime.fromtimestamp(built, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if built else "",
        "file_count": len(cache.entries),
        "symbol_count": cache.symbol_count if cache.entries else 0,
        "languages": {name: languages[name] for name in LANGUAGE_LABELS if languages[name]},
        "drift": {
            "changed_count": len(changed),
            "not_indexed_count": len(added) if cache.entries else 0,
            "removed_count": len(removed),
            "examples": (changed + added + removed)[:MAX_DRIFT_EXAMPLES] if cache.entries else [],
        },
        "chat_overview": {
            "enabled": overview_on,
            "ready": overview_ready,
            "expired": not overview_ready and bool(built) and time.time() - built > MAX_AGE,
        },
        "edit_hint": {"ready": impact_ready(omh_home, root)},
        "warnings": sorted(set(warnings)),
        "claim_boundary": CLAIM_BOUNDARY,
    }


def _setting(hermes_home: Path, name: str) -> str:
    try:
        value = runtime_paths.plugin_setting_text((hermes_home / "config.yaml").read_text(encoding="utf-8"), name)
    except (OSError, UnicodeDecodeError, runtime_paths.RuntimeBindingError):
        return ""
    return (value or "").strip().lower()


def _built(cache_dir: Path) -> float:
    """When a build last ran. One that found no edit rewrites only the overview, not the parse cache."""
    times = []
    for name in (CACHE_FILE_NAME, SUMMARY_NAME):
        try:
            info = os.lstat(cache_dir / name)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode):
            times.append(info.st_mtime)
    return max(times, default=0.0)


def render_status_text(status: dict[str, Any]) -> str:
    drift, state = status["drift"], status["state"]
    index = {
        "missing": "not built",
        "unusable": "built by another OMH version or for another package layout",
        "current": "up to date (source metadata)",
        "outdated": f"outdated ({drift['changed_count']} changed, {drift['not_indexed_count']} not indexed, "
                    f"{drift['removed_count']} removed)",
    }[state]
    lines = ["OMH codegraph status", f"Repo: {status['repo_root']}", f"Index: {index}"]
    if status["built_at"]:
        lines.append(f"  Last build: {status['built_at']}")
    if status["file_count"]:
        languages = ", ".join(f"{count} {LANGUAGE_LABELS[name]}" for name, count in status["languages"].items())
        lines.append(f"  Files: {status['file_count']} ({languages})")
        lines.append(f"  Symbols: {status['symbol_count']}")
    lines.append(f"  Location: {status['index_path']}")
    lines.extend(f"  - {path}" for path in drift["examples"])
    overview = status["chat_overview"]
    if not overview["enabled"]:
        said = f"off (plugins.entries.omh.settings.{OVERVIEW_SETTING})"
    elif overview["ready"]:
        said = "on, ready"
    else:
        said = "on, but waiting for a build" + (" (older than 24 hours)" if overview["expired"] else "")
    lines += [
        f"Used by the Hermes profile at {status['hermes_home']}",
        f"  Project overview in local chats: {said}",
        f"  Hint before an edit in local chats: {'ready' if status['edit_hint']['ready'] else 'waiting for a build'}",
    ]
    if status["warnings"]:
        lines.append("Warnings")
        lines.extend(f"  - {warning}" for warning in status["warnings"][:MAX_DRIFT_EXAMPLES])
    lines.append("Next")
    if (
        state == "current"
        and not status["warnings"]
        and status["edit_hint"]["ready"]
        and not overview["expired"]
        and (not overview["enabled"] or overview["ready"])
    ):
        lines.append("  Nothing to do. Run `omh codegraph build` after source or manifest edits.")
    else:
        lines.append("  Run `omh codegraph build` in this folder. OMH does not refresh the index by itself.")
    return "\n".join(lines)

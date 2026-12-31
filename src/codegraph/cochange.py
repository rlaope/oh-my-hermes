"""Deterministic local git co-change and working-tree status readers for codegraph.

Strictly read-only local `git` queries with bounded history and timeout.
Output is prepared static/history context only — never execution, review, CI,
or merge evidence.
"""

from __future__ import annotations

import os
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

DEFAULT_MAX_COMMITS = 600
DEFAULT_MAX_COMMIT_FILES = 30
DEFAULT_TOP_K = 5
_COMMIT_MARKER = "---OMH-COCHANGE-COMMIT---"


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_NO_LAZY_FETCH"] = "1"
    env["LC_ALL"] = "C"
    return env


def git_changed_paths(repo_root: Path, *, timeout_s: float = 2.0) -> set[str]:
    """Return repository-relative POSIX paths currently modified or untracked."""
    try:
        proc = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "--no-optional-locks", "status", "--porcelain=v1", "-z"],
            cwd=str(repo_root),
            capture_output=True,
            timeout=timeout_s,
            check=False,
            env=_git_env(),
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return set()
    if proc.returncode != 0 or not proc.stdout:
        return set()
    changed: set[str] = set()
    tokens = proc.stdout.split(b"\x00")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        status_xy = entry[:2]
        path_bytes = entry[3:]
        path = path_bytes.decode("utf-8", errors="replace").replace("\\", "/")
        if path:
            changed.add(path)
        # Rename/copy entries carry an extra NUL-terminated original path.
        if b"R" in status_xy or b"C" in status_xy:
            i += 1
    return changed


def compute_git_cochange(
    repo_root: Path,
    valid_paths: set[str],
    *,
    max_commits: int = DEFAULT_MAX_COMMITS,
    max_commit_files: int = DEFAULT_MAX_COMMIT_FILES,
    top_k: int = DEFAULT_TOP_K,
    timeout_s: float = 3.0,
) -> dict[str, list[dict[str, Any]]]:
    """Compute top co-changed partner files per indexed path from recent local commits.

    Commits touching more than `max_commit_files` files are skipped so bulk
    formatting or vendor sweeps do not dilute co-change coupling.
    """
    if not valid_paths or max_commits <= 0 or top_k <= 0:
        return {}
    try:
        proc = subprocess.run(
            [
                "git",
                "-c",
                "core.fsmonitor=false",
                "--no-optional-locks",
                "log",
                "--no-merges",
                "-n",
                str(max_commits),
                f"--pretty=format:{_COMMIT_MARKER}",
                "--name-only",
            ],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
            env=_git_env(),
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    if proc.returncode != 0 or not proc.stdout:
        return {}

    commits: list[list[str]] = []
    current: set[str] = set()
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == _COMMIT_MARKER:
            if 2 <= len(current) <= max_commit_files:
                commits.append(sorted(current))
            current = set()
            continue
        norm = line.replace("\\", "/")
        if norm in valid_paths:
            current.add(norm)
    if 2 <= len(current) <= max_commit_files:
        commits.append(sorted(current))

    if not commits:
        return {}

    file_commits: Counter[str] = Counter()
    pairs: dict[str, Counter[str]] = defaultdict(Counter)
    for files in commits:
        for f in files:
            file_commits[f] += 1
        for idx, left in enumerate(files):
            for right in files[idx + 1 :]:
                pairs[left][right] += 1
                pairs[right][left] += 1

    min_count = 2 if len(commits) >= 15 else 1
    result: dict[str, list[dict[str, Any]]] = {}
    for path, partners in pairs.items():
        denom = max(1, file_commits[path])
        ranked = sorted(
            (
                {
                    "path": partner,
                    "count": count,
                    "ratio": round(count / denom, 3),
                }
                for partner, count in partners.items()
                if count >= min_count
            ),
            key=lambda item: (-item["count"], -item["ratio"], item["path"]),
        )[:top_k]
        if ranked:
            result[path] = ranked
    return result

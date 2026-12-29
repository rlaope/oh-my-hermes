"""Read one bounded bucket of an existing local impact index for an edit request.

The standalone plugin never imports the scanner, spawns a process, reads a
source file, or creates an index. All paths in a hint are untrusted data.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

from . import runtime_paths
from .project_identity import project_identity_root
from .reference_regions import executable_routing_text

IMPACT_INDEX = "impact.jsonl"
IMPACT_SCHEMA = "omh_codegraph_impact/v1"
BUCKET_COUNT = 256
MAX_BUCKET_BYTES = 64 * 1024
MAX_HINT_CHARS = 360
_EDIT = re.compile(
    r"\b(?:edit|change|fix|patch|rename|refactor|update|modify|rewrite|repair|implement)\b"
    r"|수정|변경|고쳐|고치|리팩터|리팩토|구현|바꿔|바꾸", re.IGNORECASE,
)
# Do not copy free-form cached text or embed directive-shaped paths.
_PATH = re.compile(r"[\w@+-][\w@./+-]{0,155}\.(?:py|tsx?)")
_INLINE_PATH = re.compile(r"(?<!`)`((?:\./)?" + _PATH.pattern + r")`(?!`)")
_MENTION = re.compile(r"(?<![\w@./:+\\-])(?:\./)?(" + _PATH.pattern + r")(?:을|를|에서|의|에|도|만|이|가|로|과|와|는|은)?(?![\w@/+\\-]|\.\w)")


def impact_bucket(path: str) -> int:
    return hashlib.sha256(path.encode("utf-8")).digest()[0]


def file_stamp(path: Path) -> list[int]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("not a regular file")
    return [info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _read_record(cache: Path, root: Path, target: str) -> dict[str, Any] | None:
    path = cache / IMPACT_INDEX
    if not stat.S_ISREG(path.lstat().st_mode):
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            return None
        header = json.loads(stream.readline(8192))
        if (
            not isinstance(header, dict)
            or header.get("schema_version") != IMPACT_SCHEMA
            or header.get("repo_root") != str(root)
            or header.get("cache_stamp") != file_stamp(cache / "entries.json")
        ):
            return None
        sizes = header.get("sizes")
        if (
            not isinstance(sizes, list) or len(sizes) != BUCKET_COUNT
            or not all(type(n) is int and 0 < n < 2**31 for n in sizes)
        ):
            return None
        index = impact_bucket(target)
        if sizes[index] > MAX_BUCKET_BYTES:
            return None
        stream.seek(sum(sizes[:index]), os.SEEK_CUR)
        group = json.loads(stream.read(sizes[index]))
        record = group.get(target) if isinstance(group, dict) else None
        return record if isinstance(record, dict) else None


def _render(root: Path, target: str, record: dict[str, Any]) -> str:
    stamps = record.get("files")
    if not isinstance(stamps, dict) or target not in stamps or len(stamps) > 12:
        return ""
    for name, stamp in stamps.items():
        if not _PATH.fullmatch(name) or any(p in {"", ".", ".."} for p in name.split("/")):
            return ""
        source = root / name
        if source.resolve(strict=True) != source or file_stamp(source) != stamp:
            return ""
    sites = record.get("sites")
    if not isinstance(sites, list) or len(sites) > 2:
        return ""
    references = []
    for site in sites:
        if not isinstance(site, list) or len(site) != 2:
            return ""
        name, line = site
        if not isinstance(name, str) or name not in stamps or type(line) is not int or not 0 <= line < 10**9:
            return ""
        references.append(f"{name}:{line}" if line else name)
    test = record.get("test")
    if not isinstance(test, str) or (test and test not in stamps) or not (test or references):
        return ""
    parts = [f"Static impact (partial) for {target}"]
    if references:
        parts.append("Possible uses " + ", ".join(references))
    if test:
        parts.append("Candidate test " + test)
    hint = ". ".join(parts) + ". Verify independently and keep the full suite."
    return hint if len(hint) <= MAX_HINT_CHARS else ""


def pre_edit_hint(message: str, *, omh_home: str | Path) -> str:
    """Return a prepared hint for one explicitly named source, or stay silent."""
    if not isinstance(message, str) or len(message) > 8192 or not _EDIT.search(message):
        return ""
    # A bare path in Markdown code ticks can name the edit target. Quoted
    # instructions, code snippets, fenced examples, relays and URLs cannot.
    executable = executable_routing_text(_INLINE_PATH.sub(r"\1", message))
    targets = set(_MENTION.findall(executable))
    if len(targets) != 1 or not omh_home or not _EDIT.search(_MENTION.sub(" ", executable)):
        return ""
    target = targets.pop()
    try:
        cwd = runtime_paths.runtime_cwd()
        if cwd is None:
            return ""
        root = (project_identity_root(cwd) or Path(cwd)).resolve(strict=True)
        key = hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:16]
        cache = Path(omh_home) / "codegraph" / key
        if cache.is_symlink() or cache.parent.is_symlink():
            return ""
        record = _read_record(cache, root, target)
        return _render(root, target, record) if record else ""
    except (OSError, ValueError, RuntimeError, OverflowError):  # Includes JSON nesting RecursionError.
        return ""

"""Shared cache formats and bounded overview reader. No scanner or message routing."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

from . import runtime_paths

IMPACT_INDEX = "impact.jsonl"
IMPACT_SCHEMA = "omh_codegraph_impact/v1"
BUCKET_COUNT = 256

CODEGRAPH_CONTEXT_CHAR_LIMIT = 900
SUMMARY_NAME = "summary.json"
# Private cache envelope only; the public graph and summary schemas stay unchanged.
SUMMARY_FORMAT_VERSION = 1
MAX_AGE = 24 * 60 * 60
MAX_BYTES = 8192
HEADER = "Codegraph (static_analysis_hint; navigation only, not execution, review or test evidence): "
_PATH = re.compile(r"[\w@+-][\w@./+-]{0,155}\.(?:py|[jt]sx?|[mc][jt]s|rs|go|dart|cs|c|h|cc|hh|[ch]pp|[ch]xx|inl|[it]pp)")


def impact_bucket(path: str) -> int:
    return hashlib.sha256(path.encode("utf-8")).digest()[0]


def file_stamp(path: Path) -> list[int]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("not a regular file")
    return [info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def safe_module(path: str) -> bool:
    return bool(_PATH.fullmatch(path)) and not {"", ".", ".."}.intersection(path.split("/"))


def cached_summary(omh_home: str | Path) -> str:
    """Use only this profile and the host's logical cwd, never a message path."""
    try:
        cwd = runtime_paths.runtime_cwd()
        return read_summary(omh_home, Path(cwd).resolve(strict=True)) if cwd and omh_home else ""
    except (OSError, RuntimeError, ValueError, runtime_paths.RuntimeBindingError):
        return ""


def read_summary(omh_home: str | Path, root: Path) -> str:
    """The prepared overview of one resolved project root, or "" when a turn may not use it."""
    try:
        key = hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:16]
        cache = Path(omh_home) / "codegraph" / key
        path = cache / SUMMARY_NAME
        if cache.resolve(strict=True) != cache or not stat.S_ISREG(path.lstat().st_mode):
            return ""
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES
                    or not 0 <= time.time() - info.st_mtime <= MAX_AGE
                    or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
                return ""
            data = stream.read(MAX_BYTES + 1)
        if len(data) != info.st_size:
            return ""
        record = json.loads(data)
        if (not isinstance(record, dict) or record.get("format_version") != SUMMARY_FORMAT_VERSION
                or record.get("repo_root") != str(root)
                or record.get("cache_stamp") != file_stamp(cache / "entries.json")):
            return ""
        text = record.get("text")
        if (isinstance(text, str) and len(text) <= CODEGRAPH_CONTEXT_CHAR_LIMIT
                and text.startswith(HEADER) and all(safe_module(p) for p in text[len(HEADER):].split(", "))):
            return text
    except (OSError, RuntimeError, ValueError, OverflowError):
        return ""
    return ""

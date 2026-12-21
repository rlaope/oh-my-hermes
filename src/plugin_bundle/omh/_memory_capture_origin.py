"""Authenticate the source of a large owner window's capture filters.

One private disposable key per store, independent of principal identity.
The SQLite sidecar gets only fixed-size tags over canonical reads. Losing
either merely forces another canonical read. No acceptance, scope, or
review decision is ever persisted or returned here.
"""
from __future__ import annotations

import hmac
import os
from pathlib import Path
import sqlite3
import stat
import struct

from . import memory_store_io as store

_MIN_FILES = 4096
_TAG_BYTES = 32
# Device, inode, size, mtime and ctime. The process-local directory prefix
# in _memory_capture_scan changes on restart and never enters a tag.
FILE_ID = struct.Struct("<QQqqq")


def _local_key(root: Path) -> bytes | None:
    """Refuse links, non-private files and partial concurrent creation."""
    name = ".capture-cache.key"
    store.guard_store_write(root / name)
    flags = os.O_NOFOLLOW | os.O_NONBLOCK
    with store._open_flat_section(root.parent, root.name) as fd:
        try:
            key_fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | flags, 0o600, dir_fd=fd)
        except FileExistsError:
            pass
        else:
            with os.fdopen(key_fd, "wb") as stream:
                stream.write(os.urandom(32))
        key_fd = os.open(name, os.O_RDONLY | flags, dir_fd=fd)
        with os.fdopen(key_fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size != 32
            ):
                return None
            key = stream.read(33)
            return key if len(key) == 32 else None


class CaptureOrigins:
    """One bounded pass over an owner section. Only verified tags roll forward."""

    def __init__(self, conn: sqlite3.Connection, directory: Path, key: bytes, limit: int) -> None:
        self._key = key
        self._name = "capture-origin/v1/" + directory.name
        self._prefix = self._name.encode() + b"\x00"
        self.device = directory.lstat().st_dev
        row = conn.execute(
            "SELECT value FROM index_meta WHERE key = ? AND typeof(value) = 'blob' AND length(value) <= ?",
            (self._name, limit * _TAG_BYTES),
        ).fetchone()
        blob = row[0] if row and isinstance(row[0], bytes) else b""
        self._previous = {blob[i:i + _TAG_BYTES] for i in range(0, len(blob), _TAG_BYTES)}
        self._current = bytearray()

    def _tag(self, name: str, identity: bytes, text: str) -> bytes:
        message = self._prefix + identity + os.fsencode(name) + b"\x00" + text.encode("utf-8")
        return hmac.digest(self._key, message, "sha256")

    def observe(self, name: str, info: os.stat_result, text: str) -> None:
        """Only called for an opened, freshly read and rechecked canonical file."""
        identity = FILE_ID.pack(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        self._current.extend(self._tag(name, identity, text))

    def verify(self, entry: tuple[str, int, int, int, int], text: str) -> bytes | None:
        name, mtime, size, ino, ctime = entry
        try:
            identity = FILE_ID.pack(self.device, ino, size, mtime, ctime)
        except (OverflowError, struct.error):
            return None
        tag = self._tag(name, identity, text)
        if tag not in self._previous:
            return None
        self._current.extend(tag)
        return identity

    def publish(self, conn: sqlite3.Connection) -> None:
        conn.execute("INSERT OR REPLACE INTO index_meta (key, value) VALUES (?, ?)", (self._name, self._current))


def capture_origins(conn: sqlite3.Connection, directory: Path, count: int, limit: int) -> CaptureOrigins | None:
    if not (
        _MIN_FILES <= count <= limit and os.name == "posix" and store._CAN_SCAN_AT
        and directory.parent.name == "memory" and hasattr(os, "O_NONBLOCK")
    ):
        return None
    try:
        key = _local_key(directory.parent)
        return CaptureOrigins(conn, directory, key, limit) if key is not None else None
    except OSError:
        return None

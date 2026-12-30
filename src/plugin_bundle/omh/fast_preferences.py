"""One bounded desktop preference map. No profile or session files are created."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat

from . import awareness_delivery, live_session

_NAME = "delegated-fast.json"
_LIMIT = 131072
_windows = os.name == "nt"


@contextmanager
def _pin_windows(path, *, writing=False):
    """Hold a directory without FILE_SHARE_DELETE. Never traverse a reparse point."""
    import ctypes
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    # FILE_READ_ATTRIBUTES (+ FILE_WRITE_ATTRIBUTES on a save),
    # OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
    handle = create(str(path), 0x180 if writing else 0x80, 1 if writing else 3, None, 3, 0x02200000, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        meta = path.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("linked preference directory")
        yield path
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def _store(root, choice):
    create = choice in ("on", "off")
    with _directory(root, create) as parent, ExitStack() as stack:
        try:
            if _windows:
                path = root / ".omher"
                if create:
                    path.mkdir(mode=0o700, exist_ok=True)
                else:
                    path.lstat()
                fd = stack.enter_context(_pin_windows(path, writing=choice is not None))
            else:
                fd = os.open(".omher", os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
                stack.callback(os.close, fd)
                if choice is not None:
                    mechanism = stack.enter_context(
                        awareness_delivery._awareness_delivery_lock_at(fd, _NAME, timeout_seconds=0.2))
                    if mechanism == awareness_delivery.LOCK_MECHANISM_NONE:
                        raise OSError("preference locking unavailable")
        except FileNotFoundError:
            if create:
                raise
            fd = None
        yield fd


@contextmanager
def _directory(path: Path, create=False):
    if not path.is_absolute() or ".." in path.parts or (not _windows and not hasattr(os, "O_NOFOLLOW")):
        raise ValueError("unsafe preference directory")
    if _windows:
        if path.drive.startswith("\\\\"):
            raise ValueError("local preferences only")
        with ExitStack() as stack:
            for item in (*reversed(path.parents), path):
                if item != Path(path.anchor):
                    stack.enter_context(_pin_windows(item))
            yield path
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        fd = os.open(path.anchor, flags)
        stack.callback(os.close, fd)
        for part in path.parts[1:]:
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        if create:
            try:
                os.mkdir(".omher", 0o700, dir_fd=fd)
            except FileExistsError:
                pass
        yield fd


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("ambiguous delegated speed preference")
    return values


def _read(fd):
    try:
        if _windows:
            path = fd / _NAME
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400:
                raise ValueError("linked preference file")
            source = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        else:
            source = os.open(_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return {}
    try:
        meta = os.fstat(source)
        if _windows and not os.path.samestat(before, meta):
            raise ValueError("preference changed during open")
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > _LIMIT:
            raise ValueError("invalid preference file")
        raw = os.read(source, _LIMIT + 1)
        if len(raw) != meta.st_size:
            raise ValueError("preference changed during read")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    finally:
        os.close(source)
    if not isinstance(data, dict) or data.get("schema") != "omh_fast/v2":
        raise ValueError("invalid preference schema")
    values = data.get("values")
    if not isinstance(values, dict) or len(values) > 1024 or any(
        type(v) is not bool or len(k) > 72 for k, v in values.items()
    ):
        raise ValueError("invalid preference values")
    return values


def _save(fd, values):
    raw = json.dumps(dict(schema="omh_fast/v2", values=values)).encode()
    if len(raw) > _LIMIT:
        raise ValueError("too many preferences")
    name = ".fast-" + secrets.token_hex(16)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if _windows:
        out = os.open(fd / name, flags | getattr(os, "O_BINARY", 0), 0o600)
    else:
        out = os.open(name, flags | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(out, "wb") as stream:
            stream.write(raw)
        if _windows:
            os.replace(fd / name, fd / _NAME)
        else:
            os.replace(name, _NAME, src_dir_fd=fd, dst_dir_fd=fd)
    except (OSError, ValueError):
        try:
            if _windows:
                (fd / name).unlink()
            else:
                os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass
        raise


def preference(root: Path, profile: Path | None = None, session: str = "", choice=None):
    keys = {"global": "global"}
    if profile is not None:
        with _directory(profile):
            identity = str(profile.relative_to(root))
        keys["bot"] = "bot:" + hashlib.sha256(identity.encode()).hexdigest()
        if session:
            lineage = live_session.compaction_ancestors(str(profile), session)
            if lineage["status"] != "resolved":
                raise ValueError("unverified conversation")
            ancestors = lineage["ancestors"]
            first = ancestors[-1] if ancestors else session
            keys["session"] = "session:" + hashlib.sha256((identity + "\0" + first).encode()).hexdigest()
    scope = next(reversed(keys))
    with _store(root, choice) as fd:
        if fd is None:
            values = {}
        else:
            values = _read(fd)
            if choice is not None:
                values.pop(keys[scope], None)
                if choice != "inherit":
                    values[keys[scope]] = choice == "on"
                if len(values) > 1024:
                    oldest = next((k for k in values if k.startswith("session:") and k != keys[scope]), None)
                    if not oldest:
                        raise ValueError("preference limit")
                    del values[oldest]
                _save(fd, values)
    for source, key in reversed(keys.items()):
        if key in values:
            enabled = values[key]
            return dict(source=source, enabled=enabled, choice=("on" if enabled else "off") if source == scope else "inherit")
    return dict(source="default", enabled=False, choice="off" if scope == "global" else "inherit")
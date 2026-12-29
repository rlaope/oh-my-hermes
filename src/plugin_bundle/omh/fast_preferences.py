"""One bounded desktop preference map. No profile or session files are created."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat

_NAME = "delegated-fast.json"
_LIMIT = 131072


@contextmanager
def _directory(path: Path, create=False):
    if not path.is_absolute() or ".." in path.parts or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("unsafe preference directory")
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


def _read(fd):
    try:
        source = os.open(_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return {}
    try:
        meta = os.fstat(source)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > _LIMIT:
            raise ValueError("invalid preference file")
        raw = os.read(source, _LIMIT + 1)
        if len(raw) != meta.st_size:
            raise ValueError("preference changed during read")
        data = json.loads(raw.decode("utf-8"))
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
    out = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(out, "wb") as stream:
            stream.write(raw)
        os.replace(name, _NAME, src_dir_fd=fd, dst_dir_fd=fd)
    except (OSError, ValueError):
        try:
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
            from .live_session import compaction_ancestors
            lineage = compaction_ancestors(str(profile), session)
            if lineage["status"] != "resolved":
                raise ValueError("unverified conversation")
            ancestors = lineage["ancestors"]
            first = ancestors[-1] if ancestors else session
            keys["session"] = "session:" + hashlib.sha256((identity + "\0" + first).encode()).hexdigest()
    scope = next(reversed(keys))
    with _directory(root, choice in ("on", "off")) as parent:
        try:
            fd = os.open(".omher", os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
        except FileNotFoundError:
            values = {}
        else:
            try:
                if choice is not None:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
            finally:
                os.close(fd)
    for source, key in reversed(keys.items()):
        if key in values:
            enabled = values[key]
            return dict(source=source, enabled=enabled, choice=("on" if enabled else "off") if source == scope else "inherit")
    return dict(source="default", enabled=False, choice="off" if scope == "global" else "inherit")

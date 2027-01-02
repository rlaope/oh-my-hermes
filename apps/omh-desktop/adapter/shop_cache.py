"""Small files the Apps & plugins screen keeps: public lists to show before the network answers, and
the ids of added accounts nobody has signed in to yet."""

from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import sys
import tempfile

_LIMIT = 16 * 1024 * 1024


def folder(env) -> Path:
    home = Path(env["HOME"])

    def base(name, default):
        value = Path(env.get(name) or "")
        return value if value.is_absolute() else default

    if sys.platform == "win32":
        root = base("LOCALAPPDATA", home / "AppData/Local")
    elif sys.platform == "darwin":
        root = home / "Library/Caches"
    else:
        root = base("XDG_CACHE_HOME", home / ".cache")
    return root / "dev.ohmyhermes.desktop/shop"


def read(path, limit=_LIMIT):
    try:
        with path.open("rb") as stream:
            body = stream.read(limit + 1)
        return body if len(body) <= limit else None
    except OSError:
        return None


def write(path, body):
    """Replace the file in one step. A full or read-only disk only costs the next visit its head start."""
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
            temporary = stream.name
            stream.write(body)
        os.replace(temporary, path)
    except OSError:
        if temporary:
            with suppress(OSError):
                os.unlink(temporary)


def load(env, name):
    body = read(folder(env) / name)
    try:
        return json.loads(body) if body else None
    except (ValueError, RecursionError):
        return None


def save(env, name, data):
    write(folder(env) / name, json.dumps(data, separators=(",", ":")).encode())

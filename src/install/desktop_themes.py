"""Manage one optional Desktop plugin without choosing a theme or editing Desktop state."""

from __future__ import annotations

import hashlib
from importlib import resources
import json
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory

from ..local_store import atomic_replace_text, is_directory_link
from .lifecycle_safety import primary_hermes_home

_NAME = "omh-celestials"
_MARKER = ".omh-celestials.json"
_PLUGIN = "plugin.js"


def _bundle() -> bytes:
    return resources.files("omh.install").joinpath("desktop", _NAME, _PLUGIN).read_bytes()


def _receipt(digest: str, pending: str | None = None) -> bytes:
    record = {"schema_version": "omh_desktop_celestials/v1", "file": _PLUGIN, "sha256": digest}
    if pending is not None:
        record["pending_sha256"] = pending
    return (json.dumps(record, sort_keys=True) + "\n").encode()


def _owns(marker: bytes, digest: str) -> bool:
    if marker == _receipt(digest):
        return True
    # During an upgrade, a crash can leave either the old or new plugin on disk.
    # Accept only the exact transition record and one of those two byte streams.
    try:
        record = json.loads(marker)
    except (ValueError, RecursionError):
        return False
    if not isinstance(record, dict):
        return False
    before, after = record.get("sha256"), record.get("pending_sha256")
    return (
        isinstance(before, str) and isinstance(after, str)
        and re.fullmatch("[0-9a-f]{64}", before) is not None
        and re.fullmatch("[0-9a-f]{64}", after) is not None
        and digest in (before, after) and marker == _receipt(before, after)
    )


def _safe_folder(folder: Path) -> bool:
    return not any(is_directory_link(p) for p in (folder.parent.parent, folder.parent, folder))


def _regular_file(path: Path, limit: int) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit


def _matches(folder: Path, plugin: bytes, marker: bytes) -> bool:
    # Also called immediately before each atomic replacement, with its temporary
    # file present. A Desktop package-manager adoption always supersedes OMH.
    return (
        _safe_folder(folder)
        and not (folder / ".hermes-package.json").exists()
        and _regular_file(folder / _MARKER, len(marker))
        and _regular_file(folder / _PLUGIN, len(plugin))
        and (folder / _MARKER).read_bytes() == marker
        and (folder / _PLUGIN).read_bytes() == plugin
    )


def _sync(folder: Path, *, dry_run: bool, remove: bool) -> dict[str, str]:
    if not _safe_folder(folder):
        return {"status": "kept", "reason": "linked_path"}
    if not folder.exists():
        if remove:
            return {"status": "absent"}
        content = _bundle()
        if not dry_run:
            folder.parent.mkdir(parents=True, exist_ok=True)
            # Publish the complete pair together. Never merge into a standalone install.
            with TemporaryDirectory(dir=folder.parent, prefix=".omh-celestials-") as staging:
                staged = Path(staging)
                (staged / _PLUGIN).write_bytes(content)
                (staged / _MARKER).write_bytes(_receipt(hashlib.sha256(content).hexdigest()))
                if not _safe_folder(folder) or folder.exists():
                    return {"status": "kept", "reason": "concurrent_change"}
                staged.rename(folder)
        return {"status": "would_install" if dry_run else "installed"}

    plugin, marker = folder / _PLUGIN, folder / _MARKER
    if not folder.is_dir() or {p.name for p in folder.iterdir()} != {_PLUGIN, _MARKER}:
        return {"status": "kept", "reason": "unmanaged_directory"}
    if not _regular_file(plugin, 512 * 1024) or not _regular_file(marker, 512):
        return {"status": "kept", "reason": "unexpected_file"}
    old = plugin.read_bytes()
    previous = marker.read_bytes()
    current = hashlib.sha256(old).hexdigest()
    if not _owns(previous, current) or not _matches(folder, old, previous):
        return {"status": "kept", "reason": "modified_or_unmanaged"}
    if remove:
        if not dry_run:
            plugin.unlink()
            marker.unlink()
            folder.rmdir()
        return {"status": "would_remove" if dry_run else "removed"}

    content = _bundle()
    target = hashlib.sha256(content).hexdigest()
    if content == old and previous == _receipt(target):
        return {"status": "unchanged"}
    if dry_run:
        return {"status": "would_update"}
    conflict = {"status": "kept", "reason": "concurrent_change"}
    if content != old:
        pending = _receipt(current, target)
        if not atomic_replace_text(marker, pending.decode(), guard=lambda: _matches(folder, old, previous)):
            return conflict
        if not atomic_replace_text(plugin, content.decode(), guard=lambda: _matches(folder, old, pending)):
            return conflict
        previous = pending
    if not atomic_replace_text(marker, _receipt(target).decode(), guard=lambda: _matches(folder, content, previous)):
        return conflict
    return {"status": "updated"}


def sync_desktop_themes(home: Path, *, dry_run: bool, remove: bool = False) -> dict[str, object]:
    """Only the application home owns themes. A profile must never modify its parent."""
    folder = home / "desktop-plugins" / _NAME
    result: dict[str, object] = {"path": str(folder), "dry_run": dry_run}
    if primary_hermes_home(home) != home:
        return {**result, "status": "not_requested", "reason": "profile"}
    try:
        result.update(_sync(folder, dry_run=dry_run, remove=remove))
    except (OSError, UnicodeError) as exc:
        # A read-only Desktop directory must not block the agent's lifecycle.
        result.update(status="failed", reason=str(exc))
    return result

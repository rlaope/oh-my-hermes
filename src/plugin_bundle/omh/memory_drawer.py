"""Two-tier Closet/Drawer verbatim storage for OMH memory records (stdlib-only).

OMH's 500-character ``summary`` in ``<omh_home>/memory/records/<record_id>.json``
is the compact **Closet** layer injected during live prefetch. This module owns
the optional **Drawer** layer under ``<omh_home>/memory/drawers/<record_id>.json``
(schema ``omh_memory_drawer/v1``) holding bounded verbatim evidence excerpts.

Security and governance invariants:
- Credential/secret material is rejected BEFORE any write via
  ``contains_credential_like_material``; errors never echo raw input.
- Every write runs through ``guard_store_write`` and ``atomic_write_json``
  (symlink-safe, ``0600`` permissions, confined to ``<omh_home>/memory/drawers/``).
- ``record_id`` is strictly validated against path traversal and unsafe chars.
- ``read_drawer`` refuses symlinks/junctions at every store component and
  returns ``None`` cleanly when absent, symlinked, tampered, or corrupt.
- Drawers are NEVER exposed by callers unless the parent record passes
  approval, eligibility, scope, and ``principal_recall_decision`` checks.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Any

from .awareness_delivery import _with_windows_retry
from .memory_governance import contains_credential_like_material
from .memory_recall_support import (
    MEMORY_SPATIAL_SLUG_PATTERN as MEMORY_SPATIAL_SLUG_PATTERN,
    build_spatial_map as build_spatial_map,
    normalize_memory_room as normalize_memory_room,
    normalize_memory_wing as normalize_memory_wing,
    record_room as record_room,
    record_wing as record_wing,
)
from .memory_store_io import (
    _SAFE_REF,
    _is_link_stat,
    assert_under_memory_root,
    atomic_write_json,
    guard_store_write,
    memory_dir,
    utc_now,
)

MEMORY_DRAWER_SCHEMA_VERSION = "omh_memory_drawer/v1"
DRAWER_MAX_CHARS = 8000
DRAWER_SOURCE_LABEL_MAX_CHARS = 160
DRAWER_SOURCE_REF_MAX_CHARS = 160
# Hard read byte ceiling so a tampered drawer file cannot exhaust memory.
_DRAWER_MAX_FILE_BYTES = 64 * 1024


class DrawerCredentialError(ValueError):
    """Raised when drawer text or metadata contains credential-like material."""


def _resolve_memory_root(base: Path | str) -> tuple[Path, Path]:
    """Resolve ``(omh_home, memory_root)`` from either an ``omh_home`` or ``<omh_home>/memory``."""
    raw = Path(os.path.abspath(Path(base).expanduser()))
    if raw.name == "memory":
        return raw.parent, raw
    return raw, memory_dir(raw)


def memory_drawers_dir(base: Path | str) -> Path:
    """Return ``<omh_home>/memory/drawers``."""
    _, mem_root = _resolve_memory_root(base)
    return mem_root / "drawers"


def validate_drawer_record_id(record_id: object) -> str:
    """Validate a drawer record id strictly without echoing unsafe values."""
    if not isinstance(record_id, str) or not record_id:
        raise ValueError("unsafe memory record id")
    if (
        "\x00" in record_id
        or "/" in record_id
        or "\\" in record_id
        or ":" in record_id
        or ".." in record_id
        or record_id in {".", ".."}
        or not _SAFE_REF.fullmatch(record_id)
        or contains_credential_like_material(record_id)
    ):
        raise ValueError("unsafe memory record id")
    return record_id


def drawer_path(base: Path | str, record_id: str) -> Path:
    """Return the confined drawer JSON path for ``record_id``."""
    safe_id = validate_drawer_record_id(record_id)
    omh_home, mem_root = _resolve_memory_root(base)
    path = mem_root / "drawers" / f"{safe_id}.json"
    assert_under_memory_root(omh_home, path)
    return path


def validate_drawer_text(text: object) -> str:
    """Validate verbatim drawer text before admission or write (no secret echo)."""
    if not isinstance(text, str):
        raise ValueError("verbatim drawer text must be a string")
    if "\x00" in text:
        raise ValueError("verbatim drawer text must not contain NUL characters")
    if not text.strip():
        raise ValueError("verbatim drawer text must be non-empty")
    if len(text) > DRAWER_MAX_CHARS:
        raise ValueError(f"verbatim drawer text exceeds {DRAWER_MAX_CHARS} characters")
    if contains_credential_like_material(text):
        raise DrawerCredentialError("verbatim drawer text contains credential-like material")
    return text


def _validate_drawer_metadata(value: object, *, field: str, max_chars: int) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise ValueError(f"drawer {field} must be a string")
    if "\x00" in value:
        raise ValueError(f"drawer {field} must not contain NUL characters")
    if contains_credential_like_material(value):
        raise DrawerCredentialError(f"drawer {field} contains credential-like material")
    cleaned = " ".join(value.split())
    if cleaned and contains_credential_like_material(cleaned):
        raise DrawerCredentialError(f"drawer {field} contains credential-like material")
    return cleaned[:max_chars]


def write_drawer(
    memory_root: Path | str,
    record_id: str,
    text: str,
    *,
    source_label: str = "",
    source_ref: str = "",
    created_at: str | None = None,
) -> dict[str, object]:
    """Validate and atomically persist a verbatim drawer for ``record_id``.

    Refuses credential-like text or metadata, rejects oversized text, and uses
    ``guard_store_write`` + ``atomic_write_json`` (symlink-safe, ``0600``).
    """
    safe_id = validate_drawer_record_id(record_id)
    validated_text = validate_drawer_text(text)
    safe_label = _validate_drawer_metadata(source_label, field="source_label", max_chars=DRAWER_SOURCE_LABEL_MAX_CHARS)
    safe_ref = _validate_drawer_metadata(source_ref, field="source_ref", max_chars=DRAWER_SOURCE_REF_MAX_CHARS)
    stamp = str(created_at or utc_now())
    if "\x00" in stamp or contains_credential_like_material(stamp):
        raise DrawerCredentialError("drawer created_at contains unsafe material")
    digest = hashlib.sha256(validated_text.encode("utf-8")).hexdigest()
    omh_home, mem_root = _resolve_memory_root(memory_root)
    path = mem_root / "drawers" / f"{safe_id}.json"
    guard_store_write(path, omh_home=omh_home)
    assert_under_memory_root(omh_home, path)
    payload: dict[str, object] = {
        "schema_version": MEMORY_DRAWER_SCHEMA_VERSION,
        "record_id": safe_id,
        "text": validated_text,
        "char_count": len(validated_text),
        "content_sha256": digest,
        "source_label": safe_label,
        "source_ref": safe_ref,
        "created_at": stamp,
    }
    atomic_write_json(path, payload)
    return payload


def read_drawer(memory_root: Path | str, record_id: str) -> dict[str, Any] | None:
    """Read and validate one verbatim drawer, or ``None`` if absent, linked, or corrupt.

    Refuses symlinks and Windows junctions on ``memory/``, ``memory/drawers/``,
    and the drawer file itself. Never follows links and never exposes drawer
    files whose digest or credential safety check fails.
    """
    try:
        safe_id = validate_drawer_record_id(record_id)
    except ValueError:
        return None
    _, mem_root = _resolve_memory_root(memory_root)
    drawers_dir = mem_root / "drawers"
    path = drawers_dir / f"{safe_id}.json"

    for component, expect_dir in ((mem_root, True), (drawers_dir, True), (path, False)):
        try:
            info = os.lstat(component)
        except OSError:
            return None
        if _is_link_stat(info):
            return None
        if expect_dir and not stat.S_ISDIR(info.st_mode):
            return None
        if not expect_dir and not stat.S_ISREG(info.st_mode):
            return None

    real_root = os.path.normcase(os.path.realpath(mem_root))
    real_path = os.path.normcase(os.path.realpath(path))
    if not real_path.startswith(real_root.rstrip(os.sep) + os.sep):
        return None

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None
    try:
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _DRAWER_MAX_FILE_BYTES:
                return None
            raw_bytes = handle.read(_DRAWER_MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(raw_bytes) > _DRAWER_MAX_FILE_BYTES:
        return None
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        return None
    return _validated_drawer_payload(data, safe_id)


def _validated_drawer_payload(data: Any, expected_record_id: str) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    if data.get("schema_version") != MEMORY_DRAWER_SCHEMA_VERSION:
        return None
    if data.get("record_id") != expected_record_id:
        return None
    text = data.get("text")
    if (
        not isinstance(text, str)
        or not text.strip()
        or "\x00" in text
        or len(text) > DRAWER_MAX_CHARS
        or contains_credential_like_material(text)
    ):
        return None
    expected_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if data.get("content_sha256") != expected_sha:
        return None
    source_label = data.get("source_label", "")
    source_ref = data.get("source_ref", "")
    created_at = data.get("created_at", "")
    if not all(isinstance(item, str) for item in (source_label, source_ref, created_at)):
        return None
    if any("\x00" in item or contains_credential_like_material(item) for item in (source_label, source_ref, created_at)):
        return None
    return {
        "schema_version": MEMORY_DRAWER_SCHEMA_VERSION,
        "record_id": expected_record_id,
        "text": text,
        "char_count": len(text),
        "content_sha256": expected_sha,
        "source_label": source_label[:DRAWER_SOURCE_LABEL_MAX_CHARS],
        "source_ref": source_ref[:DRAWER_SOURCE_REF_MAX_CHARS],
        "created_at": created_at,
    }


def delete_drawer(memory_root: Path | str, record_id: str) -> bool:
    """Remove a verbatim drawer safely; refuses symlinks without creating directories."""
    safe_id = validate_drawer_record_id(record_id)
    omh_home, mem_root = _resolve_memory_root(memory_root)
    drawers_dir = mem_root / "drawers"
    path = drawers_dir / f"{safe_id}.json"
    for component, expect_dir in ((mem_root, True), (drawers_dir, True), (path, False)):
        try:
            info = os.lstat(component)
        except FileNotFoundError:
            return False
        if _is_link_stat(info):
            raise OSError(f"memory store refuses a linked drawer path: {component.name}")
        if expect_dir and not stat.S_ISDIR(info.st_mode):
            raise OSError(f"memory store refuses a non-directory drawer path: {component.name}")
        if not expect_dir and not stat.S_ISREG(info.st_mode):
            raise OSError(f"memory store refuses a non-regular drawer file: {component.name}")
    assert_under_memory_root(omh_home, path)
    guard_store_write(path, omh_home=omh_home)
    _with_windows_retry(path.unlink)
    return True


__all__ = [
    "DRAWER_MAX_CHARS",
    "DRAWER_SOURCE_LABEL_MAX_CHARS",
    "DRAWER_SOURCE_REF_MAX_CHARS",
    "DrawerCredentialError",
    "MEMORY_DRAWER_SCHEMA_VERSION",
    "MEMORY_SPATIAL_SLUG_PATTERN",
    "build_spatial_map",
    "delete_drawer",
    "drawer_path",
    "memory_drawers_dir",
    "normalize_memory_room",
    "normalize_memory_wing",
    "read_drawer",
    "record_room",
    "record_wing",
    "validate_drawer_record_id",
    "validate_drawer_text",
    "write_drawer",
]

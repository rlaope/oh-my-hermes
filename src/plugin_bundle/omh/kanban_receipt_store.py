"""Read-only lookup for OMH-owned Kanban verification receipts and commit lineage.

Zero-dependency stdlib helper shared by ``kanban_board_reader``,
``kanban_readback``, ``tui/kanban_actions``, and ``kanban_lifecycle``.
Reads only bounded JSON files under ``<omh_home>/runtime/kanban_lifecycle``;
never writes files, opens SQLite, or spawns processes.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

KANBAN_LIFECYCLE_STORE_DIR: Final = "kanban_lifecycle"
RECEIPT_SCHEMA_VERSION: Final = "kanban_verification_receipt/v1"
_TASK_ID_RE: Final = re.compile(r"t_[0-9a-f]{8}\Z")
_SHA1_HEX_RE: Final = re.compile(r"^[0-9a-f]{40}\Z")
_MAX_RECORD_BYTES: Final = 262_144


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean_task_id(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    return text if _TASK_ID_RE.fullmatch(text) else ""


def _clean_sha(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip().lower()
    return text if _SHA1_HEX_RE.fullmatch(text) else ""


def normalize_board_slug(board: object) -> str:
    text = str(board or "").strip().lower()
    return text or "default"


def lifecycle_board_ref(board: object) -> str:
    """Stable filesystem-safe identifier for one board slug."""
    slug = normalize_board_slug(board)
    return _sha256_text(f"kanban-lifecycle-board/v1:{slug}")[:24]


def normalize_check_id(value: object) -> str:
    """Keep the declared spelling for receipts, including spaces inside arguments."""
    return value.strip() if isinstance(value, str) else ""


def lifecycle_command_digest(command: object) -> str:
    """What a receipt records of a check's command line, whose words may be a secret or a local path."""
    return hashlib.sha256(normalize_check_id(command).encode("utf-8", "surrogatepass")).hexdigest()


def lifecycle_workdir_ref(workdir: str | Path) -> str:
    """Stable identifier for the folder a check ran in. A receipt is shown to people, so it never holds the path."""
    resolved = os.path.realpath(Path(workdir).expanduser())
    return hashlib.sha256(b"kanban-lifecycle-workdir/v1:" + os.fsencode(resolved)).hexdigest()


def _store_root(omh_home: str | Path, board: object) -> Path:
    return Path(omh_home).expanduser() / "runtime" / KANBAN_LIFECYCLE_STORE_DIR / lifecycle_board_ref(board)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > _MAX_RECORD_BYTES:
            return None
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def load_lifecycle_receipt(
    omh_home: str | Path | None,
    *,
    board: str,
    task_id: str,
) -> dict[str, Any] | None:
    """Return the latest OMH-minted verification receipt for ``task_id``, or None."""
    if not omh_home:
        return None
    clean_tid = _clean_task_id(task_id)
    if not clean_tid:
        return None
    data = _read_json(_store_root(omh_home, board) / "receipts" / f"{clean_tid}.json")
    if not isinstance(data, dict):
        return None
    raw_receipt = data.get("receipt")
    receipt = raw_receipt if isinstance(raw_receipt, dict) else data
    if receipt.get("schema_version") != RECEIPT_SCHEMA_VERSION:
        return None
    return receipt


def load_lifecycle_recorded_head_sha(
    omh_home: str | Path | None,
    *,
    board: str,
    task_id: str,
    run_id: int | None = None,
) -> str:
    """Return the 40-hex commit SHA recorded in the OMH binding for ``task_id``."""
    if not omh_home:
        return ""
    clean_tid = _clean_task_id(task_id)
    if not clean_tid:
        return ""
    binding = _read_json(_store_root(omh_home, board) / "bindings" / f"{clean_tid}.json")
    if not isinstance(binding, dict):
        return ""
    run_heads = binding.get("run_heads")
    if run_id is not None and isinstance(run_heads, Mapping):
        sha = _clean_sha(run_heads.get(str(run_id)))
        if sha:
            return sha
    if run_id is None:
        sha = _clean_sha(binding.get("completed_commit_sha") or binding.get("last_verified_commit_sha"))
        if sha:
            return sha
    return ""

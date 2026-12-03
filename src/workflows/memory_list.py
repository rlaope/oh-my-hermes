"""Read-only listing of the OMH memory store for `omh memory list`.

Reads records, candidates and the archive plus the pin sidecar and nothing
else. It never calls a writer and never goes through recall, so usage.json and
served.json are not touched. A file that cannot be read is counted in
`skipped`; its content is never printed.
"""
from __future__ import annotations

import unicodedata
from typing import Any

from ..plugin_bundle.omh.memory_recall_support import record_subject
from ..plugin_bundle.omh.memory_store_io import (
    memory_dir,
    read_memory_record_files,
    scan_project_memory_records,
)
from ..system.paths import OmhPaths
from .memory import read_memory_pins

MEMORY_LIST_SCHEMA_VERSION = "omh_memory_list/v1"
MEMORY_LIST_SOURCES = ("records", "candidates", "archive")
MEMORY_LIST_DEFAULT_LIMIT = 500
MEMORY_LIST_MAX_LIMIT = 2000
MEMORY_PIN_LIMIT = 12


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _fold(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _tags(value: object) -> list[str]:
    return [tag for tag in value if isinstance(tag, str)] if isinstance(value, list) else []


def _item(entry: dict[str, Any], state: str, pinned: bool) -> dict[str, Any]:
    admission = entry.get("admission")
    admission = admission if isinstance(admission, dict) else {}
    try:
        subject = record_subject(entry)
    except Exception:  # a malformed subject must cost the field, not the listing
        subject = ""
    id_key = "candidate_id" if state == "candidate" else "record_id"
    return {
        id_key: _text(entry.get(id_key)),
        "state": state,
        "record_type": _text(entry.get("record_type")),
        "summary": _text(entry.get("summary")),
        "subject": _text(subject),
        "tags": _tags(entry.get("tags")),
        "scope": entry.get("scope") if isinstance(entry.get("scope"), dict) else {},
        "pinned": pinned,
        "created_at": _text(entry.get("created_at")),
        "updated_at": _text(entry.get("updated_at")),
        "admission_state": _text(admission.get("state")),
        "reviewer_claim": _text(admission.get("reviewer_claim")),
    }


def _matches(item: dict[str, Any], needle: str) -> bool:
    haystack = _fold(" ".join([item["summary"], item["subject"], *item["tags"]]))
    return needle in haystack


def build_memory_list(
    paths: OmhPaths,
    *,
    include: tuple[str, ...] = MEMORY_LIST_SOURCES,
    query: str = "",
    limit: int = MEMORY_LIST_DEFAULT_LIMIT,
) -> dict[str, Any]:
    home = paths.omh_home
    pins = set(read_memory_pins(paths))
    skipped = 0

    records, unreadable = scan_project_memory_records(home)
    skipped += len(unreadable)

    candidates: list[dict[str, Any]] = []
    for data, _name in read_memory_record_files(home, memory_dir(home) / "candidates"):
        if data is None:
            skipped += 1
        elif data.get("status") != "approved":
            # An approved candidate stays on disk next to the record it became;
            # listing both would show one memory twice.
            candidates.append(data)

    archive: list[dict[str, Any]] = []
    for data, _name in read_memory_record_files(home, memory_dir(home) / "archive"):
        if data is None:
            skipped += 1
        else:
            archive.append(data)

    items: list[dict[str, Any]] = []
    if "records" in include:
        items += [_item(r, "record", _text(r.get("record_id")) in pins) for r in records]
    if "candidates" in include:
        items += [_item(c, "candidate", False) for c in candidates]
    if "archive" in include:
        items += [_item(a, "archived", False) for a in archive]

    needle = _fold(query.strip())
    if needle:
        items = [item for item in items if _matches(item, needle)]
    items.sort(key=lambda i: (i["updated_at"] or i["created_at"], i.get("record_id") or i.get("candidate_id", "")), reverse=True)
    truncated = len(items) > limit
    return {
        "schema_version": MEMORY_LIST_SCHEMA_VERSION,
        "omh_home_is_shared": True,
        "counts": {
            "records": len(records),
            "candidates": len(candidates),
            "archive": len(archive),
            "pins": len(pins),
            "pin_limit": MEMORY_PIN_LIMIT,
        },
        "skipped": skipped,
        "items": items[:limit],
        "truncated": truncated,
    }

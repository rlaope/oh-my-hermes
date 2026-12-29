"""Shared ordering and cache envelopes for local workflow artifacts.

The caller supplies its record reader and writer. Each workflow retains its own
identifier checks, schema, index entries and treatment of malformed records.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any


def list_records(
    files: Iterable[Path],
    read: Callable[[Path], tuple[dict[str, Any] | None, str | None]],
    *,
    order_by: str = "created_at",
    limit: int | None = None,
    filter_by: str = "",
    value: str | None = None,
) -> list[dict[str, Any]]:
    """Keep file order for ties and apply the limit to the sorted matches."""
    records = []
    for path in files:
        record, error = read(path)
        if (error or not record) or (value and record.get(filter_by) != value):
            continue
        records.append(record)
    records.sort(key=lambda item: str(item.get(order_by, "")))
    if limit is not None:
        if limit < 1:
            return []
        return records[-limit:]
    return records


def checked_path(path: Path, directory: Path, error: str) -> Path:
    root = directory.resolve()
    resolved = path.resolve()
    if resolved.parent != root:
        raise ValueError(error)
    return path


def write_index(
    write: Callable[..., None],
    path: Path,
    schema_version: str,
    updated_at: str,
    **collections: list[dict[str, Any]],
) -> None:
    payload = {
        "schema_version": schema_version,
        "updated_at": updated_at,
        "authority": "cache_only",
        **collections,
    }
    write(path, payload, private=True)


def validation_result(schema_version: str, errors: list[str], **counts: int) -> dict[str, Any]:
    return {
        "schema_version": schema_version,
        "ok": not errors,
        **counts,
        "errors": errors,
        "index_authority": "cache_only",
    }


def preview(value: str, *, limit: int) -> str:
    clean = " ".join(str(value).split())
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 3)].rstrip() + "..."


def _clone_jsonish(value: Any) -> Any:
    value_type = type(value)
    if value_type is dict:
        return {key: _clone_jsonish(item) for key, item in value.items()}
    if value_type is list:
        return [_clone_jsonish(item) for item in value]
    if value_type is tuple:
        return tuple(_clone_jsonish(item) for item in value)
    return value

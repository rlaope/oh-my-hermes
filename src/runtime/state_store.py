"""Lightweight OMH runtime state.json read/write store.

Separated from `omh.runtime.artifacts` so CLI setup/update paths that only read
or merge `<omh_home>/state.json` do not import the full runtime record,
workflow, and coding validation graph.
"""

from __future__ import annotations

from typing import Any

from ..local_store import (
    atomic_write_json,
    file_lock,
    read_json_object,
    read_json_object_result,
    utc_now,
)
from ..paths import OmhPaths

SCHEMA_VERSION = 1


def read_state(paths: OmhPaths) -> dict[str, Any] | None:
    return read_json_object(paths.runtime_state_path)


def read_state_result(paths: OmhPaths) -> tuple[dict[str, Any] | None, str | None]:
    return read_json_object_result(paths.runtime_state_path)


def read_state_error(paths: OmhPaths) -> str | None:
    return read_state_result(paths)[1]


def update_state(paths: OmhPaths, patch: dict[str, Any]) -> dict[str, Any]:
    def _merge() -> dict[str, Any]:
        current, state_error = read_state_result(paths)
        current = current or {"schema_version": SCHEMA_VERSION}
        merged = {**current, **patch, "schema_version": SCHEMA_VERSION, "updated_at": utc_now()}
        if state_error:
            merged["previous_state_error"] = state_error
        return merged

    try:
        with file_lock(paths.runtime_state_path, private=True):
            merged = _merge()
            atomic_write_json(paths.runtime_state_path, merged, private=True)
            return merged
    except OSError as exc:
        merged = _merge()
        merged["state_write_error"] = str(exc)
        return merged

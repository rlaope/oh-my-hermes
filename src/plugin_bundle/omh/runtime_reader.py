from __future__ import annotations

from . import runtime_paths

import codecs
import errno
import hashlib
import heapq
import json
import math
import os
import re
import stat
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .pi_family_names import canonical_progress_record
from .approval_bypass import effective_approval_bypass
from .awareness_delivery import _awareness_delivery_lock
from .catch_log import read_catches
from .delegation_graph import (
    GRAPH_LINGER_SECONDS,
    build_delegation_graph,
    dag_run_choices,
    graph_segments,
    inactive_graph,
)
from .delegation_ledger import LEDGER_MAX_AGE_SECONDS, newest_ledger_session
from .hermes_delegation import _CHILD_SELECT_LIMIT, read_hermes_native_subagents
from .kanban_board_reader import conversation_session_ids, kanban_db_path, read_kanban_lanes
from .live_session import (
    LIVE_TUI_SESSION_FRESH_SECONDS,
    live_tui_session_rows,
    tui_session_durable_id,
)
from .memory_state_files import write_text_atomic
from .subagent_graph import project_subagent_graph
from .subagent_graph_contract import (
    GRAPH_CONTRACT_UNIT_LIMIT,
    recorded_contract_blocker,
)
from .tool_bursts import (
    TOOL_CALL_OPEN_TTL_SECONDS,
    tool_call_activity,
    tool_call_projection,
)
from .metadata import (
    OPTIONAL_HOOKS,
    PROVIDED_HOOKS,
    PROVIDED_TOOLS,
    REQUIRED_HOOKS,
    TOOL_FILE_STEMS,
    TOOLS_REQUIRING_ROLE_CATALOG,
)
from .run_records import (
    CI_FILE,
    CODING_DELEGATION_FILE,
    CONTRACT_PROVENANCE_FILE,
    DELEGATION_FILE,
    DISPATCH_SUMMARY_FILE,
    EVENTS_FILE,
    EXECUTOR_PROGRESS_BINDING_FILE,
    EXECUTOR_PROGRESS_BINDING_SCHEMA_VERSION,
    EXECUTOR_PROGRESS_BINDING_STATES,
    EXECUTOR_PROGRESS_EVENT_SCHEMA_VERSION,
    EXECUTOR_PROGRESS_EVENT_TYPES,
    EXECUTOR_PROGRESS_PROFILES,
    EXECUTOR_PROGRESS_REPORT_SCHEMA_VERSION,
    EXECUTOR_PROGRESS_REPORTS_FILE,
    EXECUTOR_SESSION_FILE,
    EXTERNAL_EFFECT_CLAIM_BOUNDARY,
    EXTERNAL_EFFECT_RECEIPT_SCHEMA_VERSION,
    EXTERNAL_EFFECT_RECEIPT_STORE_NAME,
    FANOUT_CONTRACT_FILE,
    FANOUT_DISPATCH_SCHEMA_VERSION as _FANOUT_DISPATCH_SCHEMA_VERSION,
    INFLIGHT_MARKER_SCHEMA_VERSION as _INFLIGHT_MARKER_SCHEMA_VERSION,
    LIFECYCLE_PROJECTION_SCHEMA_VERSION,
    MERGE_FILE,
    OBSERVATION_EVENT_SCHEMA_VERSION,
    RECEIPT_BACKED_RUN_CLAIMS,
    REVIEW_FILE,
    RUN_FILE,
    TERMINAL_JOURNAL_STATUSES,
    WRAPPER_FILE,
)
from .todo_evidence import valid_evidence
# Moved to `hud_text`, which formats without importing this reader; still importable from here.
from .hud_text import TODO_UNCHANGED_STATUSES as TODO_UNCHANGED_STATUSES
from .hud_text import elapsed_text as elapsed_text
from .hud_text import todo_unchanged_text
from .todo_store import (
    MAX_TODO_BLOCKED_REASON_CHARS,
    MAX_TODO_DEFERRED_REASON_CHARS,
    MAX_TODO_DEPTH,
    MAX_TODO_DROPPED_BINDINGS,
    MAX_TODO_ITEMS,
    MAX_TODO_PHASE_CHARS,
    MAX_TODO_PLAN_STAGE_CHARS,
    MAX_TODO_SESSION_REF_CHARS,
    MAX_TODO_SOURCE_CHARS,
    MAX_TODO_TEMPLATE_CHARS,
    MAX_TODO_TEXT_CHARS,
    MAX_TODO_TITLE_CHARS,
    TODO_ITEM_STATES,
    TODO_PLAN_STAGES,
    TODO_SCHEMA_VERSION,
    TODO_STALE_SECONDS,
    strip_control_characters,
    todo_items_digest,
    todo_path,
)
from .iso_datetime import strict_fromisoformat

STATUS_SCHEMA_VERSION = "omh_status/v1"
HUD_SCHEMA_VERSION = "omh_hud/v1"
HUD_PRESETS = {"minimal", "focused", "full"}
# A run record is history; only a recent update suggests work is still going on.
RUNTIME_ACTIVE_WINDOW_SECONDS = 1800
# How long a fully-done plan keeps rendering after its last update.
ALL_DONE_TODO_LINGER_SECONDS = 15 * 60
TODO_DISPLAY_ITEM_LIMIT = 3
# How much of an item's recorded `blocked_reason` a checklist row shows, the
# ellipsis included. The store caps the field at `MAX_TODO_BLOCKED_REASON_CHARS`
# (200) and a checklist row is nowhere near that wide, so the cut happens at the
# render boundary and only there: `todo_reconciliation`'s stop criterion reads
# the projected field whole, which
# `test_a_recorded_reason_is_read_whole_however_long_the_item_is` pins. The TUI
# widget bounds its own rows at the same number through `truncateTextCells`,
# which counts terminal cells where this counts characters -- so the two agree
# on a narrow-glyph reason and the widget cuts a wide-glyph one sooner.
TODO_BLOCKED_REASON_DISPLAY_CHARS = 48
# How long an established plan's checklist may sit unchanged before the reader
# reports that it has stopped moving. NOT a guessed threshold: it is the tool
# ledger's own bound for how long an unclosed call may still be presumed in
# flight (`TOOL_CALL_OPEN_TTL_SECONDS`), so past it the wait cannot be
# explained by one long tool call this install observed. Deriving it from that
# constant keeps the two rules from drifting apart.
TODO_UNCHANGED_SECONDS = TOOL_CALL_OPEN_TTL_SECONDS
# The statuses that mean this session has a plan record to show: one with work
# left, and one finished and still lingering. Named once for the same reason as
# the pair above -- a caller that covered `established` and missed `all_done`
# would read a plan the person can see on the HUD as no plan at all.
#
# This projection is a snapshot, not a history. A finished plan becomes
# `absent` once it ages past ALL_DONE_TODO_LINGER_SECONDS, so "does a plan
# exist right now" is the only question these statuses can answer; a caller
# that needs "did this session ever declare one" has to remember that itself.
DECLARED_TODO_STATUSES: frozenset[str] = frozenset({"established", "all_done"})
TODO_STALL_CLAIM_BOUNDARY = (
    "Elapsed time since this checklist last changed, paired with whether this OMH "
    "install currently has a tool call open. Not evidence that work failed, that "
    "the session stopped, or that the plan should be resumed."
)
# Merged activity rows carried to HUD surfaces. Matches the native reader's
# own per-source bound (`hermes_delegation._ROW_LIMIT`); the TUI widget
# applies its viewport clamp on top and names anything hidden with `+N more`.
ACTIVITY_ROW_LIMIT = 8
# The reading session's newest catches the HUD carries (`catch_log`). The OMH
# TUI prints each one once, as it first sees it, and polls every two to eight
# seconds; each kind is latched per streak, window or turn, so more than this
# landing between two polls is not a shape a session produces.
HUD_CATCH_LIMIT = 4
# The native reader is asked for every child row its query read (`hermes_delegation._CHILD_SELECT_LIMIT`), and the
# HUD applies `ACTIVITY_ROW_LIMIT` itself, so it knows which rows it did not list.
NATIVE_ROW_SCAN_LIMIT = _CHILD_SELECT_LIMIT
HUD_REQUIRED_TOOLS = PROVIDED_TOOLS
HUD_REQUIRED_HOOKS = REQUIRED_HOOKS
HUD_OPTIONAL_HOOKS = OPTIONAL_HOOKS
JOURNAL_EVENT_ALIASES = {
    "coding_handoff_prepared": "prepared_handoff_created",
    "handoff_prepared": "prepared_handoff_created",
    "runtime_start": "runtime_start_observed",
    "worktree_creation": "worktree_creation_observed",
    "worker_dispatch": "executor_dispatch_observed",
    "executor_dispatch": "executor_dispatch_observed",
    "worker_result": "executor_result_observed",
    "executor_result": "executor_result_observed",
    "verification": "verification_result_observed",
    "review": "review_result_observed",
    "ci": "ci_result_observed",
    "merge_readiness": "merge_gate_observed",
    "merge": "merge_observed",
}
OBSERVATION_STATUS_ORDER = (
    "unknown",
    "prepared_not_observed",
    "runtime_start_observed",
    "worktree_creation_observed",
    "dispatch_observed",
    "execution_observed",
    "verification_observed",
    "review_observed",
    "ci_observed",
    "merge_gate_observed",
    "merge_observed",
)
RAW_OR_HIDDEN_KEYS = {
    "analysis",
    "chain_of_thought",
    "cot",
    "hidden",
    "hidden_reasoning",
    "raw",
    "raw_log",
    "raw_logs",
    "raw_output",
    "reasoning",
    "think",
    "thinking",
    "transcript",
}
MAX_HUD_METADATA_BYTES = 262_144
MAX_HUD_TEXT_CHARS = 120
MAX_WIDGET_HUD_BYTES = 60_000
HUD_ADVERTISED_ITEM_LIMIT = 128
FANOUT_GRAPH_DIR_LIMIT = 64
FANOUT_GRAPH_STATUS_LIMIT = GRAPH_CONTRACT_UNIT_LIMIT
_FANOUT_GRAPH_ID_RE = re.compile(r"^fanout-[0-9a-f]{12}$")
_FANOUT_GRAPH_STATUSES = {
    "running",
    "already_completed",
    "dry_run_planned",
    "capability_snapshot_invalid",
    "owner_profile_renamed",
    "route_unresolved",
    "modality_unknown",
    "modality_unsupported",
    "modality_transformation_unobserved",
    "completed",
    "failed",
    "blocked_by_dependency",
    "executor_not_ready",
    "unsupported_for_local_dispatch",
    "worktree_failed",
    "not_selected",
    "interrupted",
    "model_choice_required",
    "prepared_not_observed",
}
_FANOUT_ROSTER_SCHEMA_VERSION = "omh_running_work_board/v1"
# The fanout record shared between concurrent HUD readers of one home
# (`_hud_local_fanout_record`). The TTL bounds how long a change the stat key
# cannot see may stay hidden. The lock wait is kept under the widget's 1500ms
# reader timeout, so a reader that waits and then has to scan itself anyway
# has some of that budget left.
HUD_FANOUT_CACHE_FILE = "hud-fanout-cache.json"
HUD_FANOUT_CACHE_SCHEMA_VERSION = "omh_hud_fanout_cache/v1"
HUD_FANOUT_CACHE_TTL_SECONDS = 3.0
HUD_FANOUT_CACHE_LOCK_SECONDS = 1.0
# What the last HUD read of this process learned from each executor-progress binding file, by path: the file's
# identity (inode, mtime, ctime, size) and the binding's `updated_at`, or None when it is not a valid binding.
# The cut is by `updated_at`, so every binding file is still listed and stat'ed, but a reader that polls (the
# OMH TUI's) opens only the files written since and the ones that survive the cut. Each read replaces the map
# with the files it saw. A coarse mtime does not hide a rewrite: `write_progress_binding` replaces the file
# atomically (a temp file renamed over it), so each version is a new inode while the old one is still live.
_hud_binding_orders: dict[Path, tuple[tuple[int, int, int, int], str | None]] = {}
# The same idea for the latency-sensitive readers (`read_omh_activity`, which `pre_llm_call` runs every turn, and
# `read_omh_status`): per runtime directory, what the last read learned from each binding file (its identity, its
# `updated_at` or None, and the validated binding) and from each surviving progress directory (the identities of
# its binding, event log and report log, and the item built from them). A file whose identity is unchanged is not
# opened again; every other file is read exactly as before. Each read replaces its directory's maps with the files
# it saw, and only the most recent `_PROGRESS_READ_CACHE_DIRS` directories are kept.
_FileIdentity = tuple[int, int, int, int]
_progress_read_cache: dict[Path, tuple[dict[Path, tuple[_FileIdentity, str | None, dict[str, Any] | None]],
                                       dict[Path, tuple[tuple[_FileIdentity | None, ...], dict[str, Any]]]]] = {}
_PROGRESS_READ_CACHE_DIRS = 8


def _expand_path(value: str | Path) -> Path:
    expanded = Path(os.path.expandvars(str(value))).expanduser()
    try:
        if stat.S_ISLNK(expanded.lstat().st_mode):
            raise RuntimeError("cannot use a symlink as a state root")
    except FileNotFoundError:
        pass
    try:
        return expanded.resolve()
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise RuntimeError("cannot resolve path through a symlink loop") from exc
        raise


def _hud_text(value: Any, *, limit: int = MAX_HUD_TEXT_CHARS) -> str:
    return strip_control_characters(value)[:limit]


def _fit_widget_hud_budget(payload: dict[str, Any]) -> dict[str, Any]:
    if _widget_hud_bytes(payload) <= MAX_WIDGET_HUD_BYTES:
        return payload
    # `delegation_graph` bounds itself (`delegation_graph.GRAPH_BYTE_LIMIT`): cutting its node list here
    # would leave edges naming nodes that are gone.
    protected = {"schema_version", "privacy", "version", "profile", "active", "graph", "delegation_graph", "display"}
    for item_limit in (64, 16, 4):
        bounded = {
            key: value if key in protected else _bounded_hud_value(value, item_limit=item_limit)
            for key, value in payload.items()
        }
        if _widget_hud_bytes(bounded) <= MAX_WIDGET_HUD_BYTES:
            return bounded
    return {
        key: (
            value
            if key in protected
            else {}
            if isinstance(value, dict)
            else []
            if isinstance(value, (list, tuple))
            else _hud_text(value)
            if isinstance(value, str)
            else value
        )
        for key, value in payload.items()
    }


def _bounded_hud_value(value: Any, *, item_limit: int) -> Any:
    if isinstance(value, str):
        return value[:256]
    if isinstance(value, (list, tuple)):
        return [
            _bounded_hud_value(item, item_limit=item_limit)
            for item in value[:item_limit]
        ]
    if isinstance(value, dict):
        return {
            str(key): _bounded_hud_value(item, item_limit=item_limit)
            for key, item in list(value.items())[:item_limit]
        }
    return value


def _widget_hud_bytes(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload).encode("utf-8")) + 1


def _default_omh_home() -> Path:
    return runtime_paths.default_omh_home()


def _default_hermes_home() -> Path:
    return runtime_paths.default_hermes_home()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _open_hud_descriptor(path: Path, *, root: Path | None) -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if root is None or os.open not in os.supports_dir_fd or not hasattr(os, "O_DIRECTORY"):
        if root is not None and _contains_symlink(path, root=root):
            raise OSError("unsafe HUD metadata path")
        return os.open(path, flags)

    absolute_root = Path(os.path.abspath(root))
    absolute_path = Path(os.path.abspath(path))
    relative = absolute_path.relative_to(absolute_root)
    if not relative.parts:
        raise OSError("HUD metadata path must name a file below its root")
    directory_flags = flags | os.O_DIRECTORY
    directory_descriptor = os.open(absolute_root, directory_flags)
    try:
        for part in relative.parts[:-1]:
            child_descriptor = os.open(
                part,
                directory_flags,
                dir_fd=directory_descriptor,
            )
            os.close(directory_descriptor)
            directory_descriptor = child_descriptor
        return os.open(relative.parts[-1], flags, dir_fd=directory_descriptor)
    finally:
        os.close(directory_descriptor)


def _read_hud_text(
    path: Path,
    *,
    root: Path | None = None,
    encoding: str = "utf-8",
    prefix: bool = False,
) -> str | None:
    """A HUD metadata file's text, never more than `MAX_HUD_METADATA_BYTES`.

    A larger file is refused, unless `prefix` asks for its first
    `MAX_HUD_METADATA_BYTES` instead; that prefix can end inside a multi-byte
    character, which the incremental decoder holds back rather than failing on.
    """
    try:
        descriptor = _open_hud_descriptor(path, root=root)
    except (OSError, ValueError):
        return None
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or (opened.st_size > MAX_HUD_METADATA_BYTES and not prefix)
        ):
            return None
        chunks: list[bytes] = []
        remaining = MAX_HUD_METADATA_BYTES + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(65_536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > MAX_HUD_METADATA_BYTES:
            if not prefix:
                return None
            return codecs.getincrementaldecoder(encoding)().decode(raw[:MAX_HUD_METADATA_BYTES], final=False)
        return raw.decode(encoding)
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(descriptor)


_JSON_WHITESPACE = re.compile(r"[ \t\n\r]*")


def _read_hud_json_leading_members(path: Path, *, root: Path | None = None) -> dict[str, Any]:
    """The top-level members of a JSON object file that lie whole within the HUD read cap.

    For a file that can outgrow the cap while the HUD needs only its early
    members. Every key and value is decoded by the stdlib decoder in file
    order, and a member counts only when a `,` or the closing `}` follows it,
    so a member the cap cuts off (a number can decode short) is never read.
    Reading stops at the first member that is cut off or malformed.
    """
    text = _read_hud_text(path, root=root, encoding="utf-8-sig", prefix=True)
    if text is None:
        return {}
    decoder = json.JSONDecoder()
    index = _JSON_WHITESPACE.match(text).end()
    if not text.startswith("{", index):
        return {}
    members: dict[str, Any] = {}
    index += 1
    while True:
        try:
            key, index = decoder.raw_decode(text, _JSON_WHITESPACE.match(text, index).end())
            index = _JSON_WHITESPACE.match(text, index).end()
            if not isinstance(key, str) or not text.startswith(":", index):
                break
            value, index = decoder.raw_decode(text, _JSON_WHITESPACE.match(text, index + 1).end())
        except (ValueError, RecursionError):
            break
        index = _JSON_WHITESPACE.match(text, index).end()
        if not text.startswith((",", "}"), index):
            break
        members[key] = value
        if text.startswith("}", index):
            break
        index += 1
    try:
        return members if not _has_raw_or_hidden_content(members) else {}
    except RecursionError:
        return {}


def _read_hud_json_with_read_state(
    path: Path,
    *,
    root: Path | None = None,
    encoding: str = "utf-8",
) -> tuple[dict[str, Any], bool]:
    try:
        text = _read_hud_text(path, root=root, encoding=encoding)
        if text is None:
            return {}, False
        data = json.loads(text) if text is not None else {}
    except (ValueError, RecursionError):
        return {}, False
    if not isinstance(data, dict):
        return {}, True
    try:
        return (data, True) if not _has_raw_or_hidden_content(data) else ({}, True)
    except RecursionError:
        return {}, False


def _read_hud_json(path: Path, *, root: Path | None = None, encoding: str = "utf-8") -> dict[str, Any]:
    return _read_hud_json_with_read_state(path, root=root, encoding=encoding)[0]


def _read_hud_coding_projection(path: Path, *, root: Path | None = None) -> dict[str, Any]:
    try:
        text = _read_hud_text(path, root=root)
        data = json.loads(text) if text is not None else {}
    except (ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    projected: dict[str, Any] = {
        key: data[key]
        for key in (
            "recommended_workflow",
            "recommended_harness",
            "selected_executor_profile",
            "executor_profile",
            "status",
        )
        if isinstance(data.get(key), (str, int, float, bool))
    }
    for key in ("executor_handoff", "prompt_handoff"):
        value = data.get(key)
        if isinstance(value, dict):
            projected[key] = {
                nested: value[nested]
                for nested in ("executor_target", "selected_executor_profile")
                if isinstance(value.get(nested), str)
            }
    return projected


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict):
            records.append(data)
    return records


def _run_id_needles(run_ids: set[str]) -> list[str] | None:
    """The verbatim substrings a journal row carries for each wanted `run_id`.

    ``None`` means "no safe substring exists", and the caller reads the whole
    file instead. A run id whose JSON encoding contains a backslash or a quote
    is not found verbatim in the encoded row, so filtering on it would drop
    rows `_read_jsonl` keeps. Every id OMH writes is a plain token, so the
    common case keeps the filter.
    """
    needles: list[str] = []
    for run_id in run_ids:
        if not run_id:
            continue
        encoded = json.dumps(run_id)
        inner = encoded[1:-1] if encoded.startswith('"') and encoded.endswith('"') else ""
        if not inner or "\\" in inner or '"' in inner:
            return None
        needles.append(inner)
    return needles or None


_JSONL_SCAN_CHUNK_BYTES = 1 << 20


def _matching_jsonl_rows(chunk: bytes, needles: list[bytes]) -> list[dict[str, Any]]:
    """The parsed rows of one `\\n`-terminated chunk that contain any needle."""
    positions: set[int] = set()
    for needle in needles:
        start = 0
        while True:
            found = chunk.find(needle, start)
            if found == -1:
                break
            positions.add(found)
            start = found + 1
    if not positions:
        return []
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for position in sorted(positions):
        line_start = chunk.rfind(b"\n", 0, position) + 1
        if line_start in seen:
            continue
        seen.add(line_start)
        line_end = chunk.find(b"\n", line_start)
        line = chunk[line_start : line_end if line_end != -1 else len(chunk)]
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict):
            rows.append(data)
    return rows


def _read_jsonl_for_runs(path: Path, run_ids: set[str]) -> list[dict[str, Any]]:
    """`_read_jsonl`, keeping only the rows whose `run_id` is one of `run_ids`.

    A caller that projects a bounded set of runs never reads the other rows'
    contents, and a journal that grows for every run made that parse the whole
    file's cost on every call. The filter is a byte substring test against the
    encoded row, so the rows it drops are the rows whose parsed `run_id` could
    not have matched; the rows it keeps go through the same `json.loads` and
    the same `dict` test `_read_jsonl` applies, in the same file order.

    One difference from `_read_jsonl` is deliberate: a row that is not valid
    UTF-8 is skipped rather than raising out of the whole read. `_read_json`
    already treats an undecodable file as a read failure that returns `{}`,
    and a single corrupt line taking down the status projection of every run
    is not a behaviour worth preserving.
    """
    if not run_ids:
        return []
    needles = _run_id_needles(run_ids)
    if needles is None:
        return _read_jsonl(path)
    encoded = [needle.encode("utf-8") for needle in needles]
    try:
        handle = path.open("rb")
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    pending = b""
    with handle:
        while True:
            block = handle.read(_JSONL_SCAN_CHUNK_BYTES)
            if not block:
                break
            if pending:
                block = pending + block
                pending = b""
            cut = block.rfind(b"\n")
            if cut == -1:
                pending = block
                continue
            pending = block[cut + 1 :]
            records.extend(_matching_jsonl_rows(block[: cut + 1], encoded))
        if pending:
            records.extend(_matching_jsonl_rows(pending + b"\n", encoded))
    return records


def _iter_jsonl_lines_reversed(path: Path, chunk_size: int = 65_536):
    """Yield a JSONL file's lines newest first, reading back only as far as asked.

    The writers (`append_jsonl_locked`, `append_progress_event`) encode each row
    with `json.dumps(...)` and end it with a single `"\\n"`, so a row holds no
    other line break and splitting on `b"\\n"` yields exactly the lines
    `str.splitlines()` yields for these files.
    """
    try:
        handle = path.open("rb")
    except OSError:
        return
    with handle:
        handle.seek(0, os.SEEK_END)
        position = handle.tell()
        pending = b""
        while position > 0:
            size = min(chunk_size, position)
            position -= size
            handle.seek(position)
            block = handle.read(size)
            if pending:
                block = block + pending
                pending = b""
            parts = block.split(b"\n")
            pending = parts[0]
            for line in reversed(parts[1:]):
                yield line
        if pending:
            yield pending


def _last_valid_jsonl_row(
    path: Path,
    validator: Callable[..., bool],
    *validator_args: Any,
    canonical: Callable[[Any], Any] | None = None,
) -> dict[str, Any]:
    """The last row of a JSONL file that `validator` accepts, found from the end.

    `_read_jsonl` followed by `matching[-1]` answers the same row: both take
    the last row in file order that parses as a `dict`, passes through
    `canonical` when one is given, and satisfies the validator. This reads only
    back to that row instead of parsing the whole file. `canonical` is a
    per-row rewrite (`canonical_progress_record` depends on nothing but the row
    it is given), so applying it here matches applying it to every row.
    """
    for raw in _iter_jsonl_lines_reversed(path):
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(data, dict):
            continue
        if canonical is not None:
            data = canonical(data)
        if isinstance(data, dict) and validator(data, *validator_args):
            return data
    return {}


def _read_hud_jsonl(path: Path, *, root: Path | None = None) -> list[dict[str, Any]]:
    text = _read_hud_text(path, root=root)
    if text is None:
        return []
    records: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict):
            records.append(data)
    return records


def _contains_symlink(path: Path, *, root: Path) -> bool:
    current = path
    while current != root:
        if current.is_symlink():
            return True
        if current == current.parent:
            return True
        current = current.parent
    return root.is_symlink()


def _child_names(directory: Path) -> list[str]:
    """The names of `directory`'s children that are not symlinks.

    `Path.glob` is tolerant by design: it swallows the `OSError` `os.scandir`
    raises on an unreadable directory and yields nothing, so a directory the
    process cannot read produces the same empty result as one that is
    genuinely empty. That is the failure-relabeled-as-a-normal-result shape
    `tests/test_broad_exception_policy.py` exists to keep out, so this reads
    the directory with an API that propagates instead.

    A directory that was never created is the routine case and really is
    empty, so `FileNotFoundError` and `NotADirectoryError` return `[]`. Any
    other `OSError` is a real fault and is left to reach the caller that
    classifies it, which records a `runtime_status_read` degradation rather
    than reporting a host with nothing to report.
    """
    try:
        with os.scandir(directory) as entries:
            return [entry.name for entry in entries if not entry.is_symlink()]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _child_files(directory: Path, *relative: str) -> list[Path]:
    """Return every existing `directory/<child>/*relative` file (children read by `_child_names`).

    The same refusal as `_contains_symlink(candidate, root=directory)` for each candidate, which a hook that
    runs every turn pays once per child: no component from the candidate up to `directory` and no `directory`
    itself may be a symlink. `directory` is the same path for every candidate, so it is checked once per call
    rather than once per child, and each component with one `lstat` rather than through pathlib.
    """
    names = _child_names(directory)
    if not names or _is_symlink(directory):
        return []
    found: list[Path] = []
    base = os.fspath(directory)
    for name in names:
        parts = (name, *relative)
        component = base
        refused = False
        prefixes: list[str] = []
        for part in parts:
            component = os.path.join(component, part)
            prefixes.append(component)
        for prefix in prefixes:
            if _is_symlink(prefix):
                refused = True
                break
        if refused:
            continue
        try:
            if stat.S_ISREG(os.stat(prefixes[-1]).st_mode):
                found.append(directory.joinpath(*parts))
        except (OSError, ValueError):
            continue
    return found


def _is_symlink(path: str | Path) -> bool:
    """`Path.is_symlink()` without the Path: False when the path cannot be lstat'ed, as pathlib answers."""
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except (OSError, ValueError):
        return False


def _hud_child_files(directory: Path, *relative: str) -> list[Path]:
    files = _child_files(directory, *relative)
    return [path for path in files if _within_hud_cap(path)]


def _within_hud_cap(path: Path) -> bool:
    try:
        return path.stat().st_size <= MAX_HUD_METADATA_BYTES
    except OSError:
        return False


def _newest_hud_child_files(directory: Path, *relative: str, limit: int) -> list[Path]:
    """The first `limit` of `_hud_child_files` in reverse path order, checking only the children it gets to.

    The names are read by `_child_names`, as `_child_files` reads them (an
    unreadable directory raises), and sorted first, so a directory of
    thousands of runs costs the HUD the newest few, not every one. Same result
    as `sorted(_hud_child_files(...), reverse=True)[:limit]`: the paths sort
    the same way, and a child that is not a file within the cap is passed over
    as it was dropped there.
    """
    found: list[Path] = []
    for candidate in sorted((directory.joinpath(name, *relative) for name in _child_names(directory)), reverse=True):
        if len(found) >= limit:
            break
        if not _contains_symlink(candidate, root=directory) and candidate.is_file() and _within_hud_cap(candidate):
            found.append(candidate)
    return found


def _bool_from_record(record: dict[str, Any], key: str = "observed") -> bool:
    return bool(record.get(key, False)) if record else False


def _summarize_run(
    run_dir: Path,
    *,
    run: dict[str, Any],
    journal_events: list[dict[str, Any]],
    external_effect_receipts: list[dict[str, Any]],
    json_reader: Callable[[Path], dict[str, Any]] = _read_json,
    coding_reader: Callable[[Path], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    coding = (coding_reader or json_reader)(run_dir / CODING_DELEGATION_FILE)
    delegation = json_reader(run_dir / DELEGATION_FILE)
    wrapper = json_reader(run_dir / WRAPPER_FILE)
    review = json_reader(run_dir / REVIEW_FILE)
    ci = json_reader(run_dir / CI_FILE)
    merge = json_reader(run_dir / MERGE_FILE)
    legacy = {
        "run_id": str(run.get("run_id", run_dir.name)),
        "workflow": str(coding.get("recommended_workflow") or run.get("skill", "unknown")),
        "harness": str(coding.get("recommended_harness") or run.get("harness", "unknown")),
        "executor_target": _executor_target_from_coding(coding),
        "phase": str(run.get("phase", run.get("status", "unknown"))),
        "artifact_kind": str(run.get("artifact_kind", "")),
        "observation_status": str(run.get("observation_status", coding.get("status", "unknown"))),
        "prepared_handoff": bool(coding) and str(coding.get("status", "")) == "prepared_not_observed",
        "prompt_dispatched": _bool_from_record(wrapper, "prompt_dispatched"),
        "execution_observed": _bool_from_record(delegation),
        "verification_observed": _bool_from_record(wrapper, "verification_observed"),
        "review_observed": _bool_from_record(review),
        "review_status": str(review.get("status", "not_observed" if review else "unknown")),
        "ci_observed": _bool_from_record(ci),
        "ci_status": str(ci.get("status", "not_observed" if ci else "unknown")),
        "merge_observed": _bool_from_record(merge),
        "merge_status": str(merge.get("status", "not_observed" if merge else "unknown")),
        # Recency (`_hud_runtime_summary`) reads these; without them every real run reads as history.
        "created_at": str(run.get("created_at") or ""),
        "updated_at": str(run.get("updated_at") or ""),
    }
    lifecycle = _journal_projection_for_run(run_dir, legacy, journal_events)
    _apply_lifecycle_to_run_summary(legacy, lifecycle)
    _apply_external_effect_receipts_to_run_summary(
        run_dir,
        legacy,
        lifecycle,
        external_effect_receipts,
    )
    legacy["lifecycle"] = lifecycle
    legacy["journal_event_count"] = lifecycle["journal_event_count"]
    legacy["latest_event"] = lifecycle["latest_event"]
    return legacy


def _apply_external_effect_receipts_to_run_summary(
    run_dir: Path,
    summary: dict[str, Any],
    lifecycle: dict[str, Any],
    receipts: list[dict[str, Any]],
) -> None:
    """Withdraw a review, CI, or merge success claim that no receipt backs.

    These are the three rungs that assert something happened outside this
    machine. A local `review.json`, `ci.json`, or `merge.json` is the claim, not
    the evidence for it, and the journal event beside it is written by the same
    call, so none can promote itself. Before the receipt store existed this
    reader reported `ci_observed: True` from a local record alone -- which is
    the state of every pre-#836 store on disk today, and why the default here is
    to withdraw the claim rather than to trust the record. Review joined the
    other two in #844.

    The rule is the same one `omh.runtime.claims._receipt_cited` applies on the
    CLI side, so the Hermes-facing surface cannot contradict it.
    """
    backed = _receipt_backed_effect_kinds(receipts, str(summary.get("run_id", run_dir.name)))
    for key, kind in RECEIPT_BACKED_RUN_CLAIMS.items():
        if kind in backed:
            continue
        summary[key] = False
        lifecycle[key] = False
    demoted = _demote_observation_status(str(summary.get("observation_status", "unknown")), backed)
    summary["observation_status"] = demoted
    lifecycle["observation_status"] = _demote_observation_status(
        str(lifecycle.get("observation_status", "unknown")), backed
    )
    summary["external_effect_claims"] = {
        "receipt_backed": sorted(kind for kind in RECEIPT_BACKED_RUN_CLAIMS.values() if kind in backed),
        "unreceipted": sorted(kind for kind in RECEIPT_BACKED_RUN_CLAIMS.values() if kind not in backed),
        "claim_boundary": EXTERNAL_EFFECT_CLAIM_BOUNDARY,
    }


def _receipt_backed_effect_kinds(receipts: list[dict[str, Any]], run_id: str) -> set[str]:
    """Effect kinds whose latest receipt for this run succeeded and named an actor.

    Latest-wins, not any-wins: a run whose CI succeeded and was then re-run to a
    failure has a `succeeded` receipt on disk that no longer describes the
    current state, because the store is append-only and supersedes by link.
    """
    latest: dict[str, dict[str, Any]] = {}
    for receipt in receipts:
        if receipt.get("schema_version") != EXTERNAL_EFFECT_RECEIPT_SCHEMA_VERSION:
            continue
        if str(receipt.get("run_id", "")) != run_id:
            continue
        effect_id = str(receipt.get("effect_id", ""))
        kind, separator, effect_run = effect_id.partition(":")
        if not separator or effect_run != run_id or kind not in RECEIPT_BACKED_RUN_CLAIMS.values():
            continue
        latest[kind] = receipt
    return {
        kind
        for kind, receipt in latest.items()
        if str(receipt.get("observed_result", "")) == "succeeded"
        and str(receipt.get("acting_surface", ""))
        and str(receipt.get("receipt_id", ""))
    }


def _demote_observation_status(status: str, backed: set[str]) -> str:
    """Walk an observation status down to the highest rung it can still claim."""
    if status in TERMINAL_JOURNAL_STATUSES:
        return status
    try:
        index = OBSERVATION_STATUS_ORDER.index(status)
    except ValueError:
        return status
    while index > 0:
        kind = RECEIPT_BACKED_RUN_CLAIMS.get(OBSERVATION_STATUS_ORDER[index])
        if kind is None or kind in backed:
            break
        index -= 1
    return OBSERVATION_STATUS_ORDER[index]


def _executor_target_from_coding(coding: dict[str, Any]) -> str:
    if not isinstance(coding, dict):
        return ""
    handoff = coding.get("executor_handoff")
    if isinstance(handoff, dict):
        value = str(handoff.get("executor_target") or handoff.get("selected_executor_profile") or "").strip()
        if value:
            return value
    prompt_handoff = coding.get("prompt_handoff")
    if isinstance(prompt_handoff, dict):
        value = str(prompt_handoff.get("selected_executor_profile") or "").strip()
        if value:
            return value
    value = str(coding.get("selected_executor_profile") or coding.get("executor_profile") or "").strip()
    return value


def _journal_projection_for_run(
    run_dir: Path,
    legacy: dict[str, Any],
    journal_events: list[dict[str, Any]],
) -> dict[str, Any]:
    run_id = str(legacy.get("run_id", run_dir.name))
    events = [
        event
        for event in journal_events
        if event.get("schema_version") == OBSERVATION_EVENT_SCHEMA_VERSION
        and str(event.get("run_id", "")) == run_id
    ]
    projection: dict[str, Any] = {
        "schema_version": LIFECYCLE_PROJECTION_SCHEMA_VERSION,
        "run_id": run_id,
        "workflow": str(legacy.get("workflow", "")),
        "harness": str(legacy.get("harness", "")),
        "phase": str(legacy.get("phase", "")),
        "prepared_handoff": bool(legacy.get("prepared_handoff", False)),
        "plan_artifact": "",
        "plan_status": "",
        "prompt_dispatched": bool(legacy.get("prompt_dispatched", False)),
        "runtime_start_observed": False,
        "worktree_observed": False,
        "execution_observed": bool(legacy.get("execution_observed", False)),
        "verification_observed": bool(legacy.get("verification_observed", False)),
        "review_observed": bool(legacy.get("review_observed", False)),
        "ci_observed": bool(legacy.get("ci_observed", False)),
        "merge_gate_observed": False,
        "merge_observed": bool(legacy.get("merge_observed", False)),
        "observation_status": str(legacy.get("observation_status", "unknown")),
        "journal_event_count": len(events),
        "latest_event_id": "",
        "latest_event": {},
    }
    for event in events:
        name = JOURNAL_EVENT_ALIASES.get(str(event.get("event", "")), str(event.get("event", "")))
        status = str(event.get("status", "observed"))
        projection["latest_event_id"] = str(event.get("event_id", ""))
        projection["latest_event"] = {
            "event": name,
            "status": status,
            "summary": str(event.get("summary", "")),
            "observed_at": str(event.get("observed_at", "")),
        }
        if event.get("plan_artifact"):
            projection["plan_artifact"] = str(event.get("plan_artifact", ""))
        if event.get("plan_status"):
            projection["plan_status"] = str(event.get("plan_status", ""))
        if status != "observed":
            if status in TERMINAL_JOURNAL_STATUSES:
                projection["observation_status"] = status
            continue
        if name == "prepared_handoff_created":
            projection["prepared_handoff"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "prepared_not_observed")
        elif name == "runtime_start_observed":
            projection["runtime_start_observed"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "runtime_start_observed")
        elif name == "worktree_creation_observed":
            projection["worktree_observed"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "worktree_creation_observed")
        elif name == "executor_dispatch_observed":
            projection["prompt_dispatched"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "dispatch_observed")
        elif name == "executor_result_observed":
            projection["execution_observed"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "execution_observed")
        elif name == "verification_result_observed":
            projection["verification_observed"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "verification_observed")
        elif name == "review_result_observed":
            projection["review_observed"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "review_observed")
        elif name == "ci_result_observed":
            projection["ci_observed"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "ci_observed")
        elif name == "merge_gate_observed":
            projection["merge_gate_observed"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "merge_gate_observed")
        elif name == "merge_observed":
            projection["merge_observed"] = True
            projection["observation_status"] = _later_status(projection["observation_status"], "merge_observed")
    return projection


def _apply_lifecycle_to_run_summary(summary: dict[str, Any], lifecycle: dict[str, Any]) -> None:
    for key in (
        "prepared_handoff",
        "prompt_dispatched",
        "execution_observed",
        "verification_observed",
        "review_observed",
        "ci_observed",
        "merge_observed",
    ):
        summary[key] = bool(summary.get(key, False)) or bool(lifecycle.get(key, False))
    if lifecycle.get("observation_status") and lifecycle.get("observation_status") != "unknown":
        summary["observation_status"] = str(lifecycle["observation_status"])
    if lifecycle.get("plan_artifact"):
        summary["plan_artifact"] = lifecycle["plan_artifact"]
    if lifecycle.get("plan_status"):
        summary["plan_status"] = lifecycle["plan_status"]


def _later_status(current: str, candidate: str) -> str:
    order = list(OBSERVATION_STATUS_ORDER)
    if current in TERMINAL_JOURNAL_STATUSES:
        return current
    try:
        return candidate if order.index(candidate) >= order.index(current) else current
    except ValueError:
        return candidate


def _ordered_activity_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Running first, then blocked, then done; settled rows newest-first.

    Display-priority ordering learned from the pi-family runtime's DAG status widget: running
    work outranks everything, and a late failure must never be pushed off
    screen by older completed rows. Running rows keep dispatch order. The
    helper orders only — the call site applies ACTIVITY_ROW_LIMIT and counts
    what it drops, so a capped row is disclosed rather than silently gone.
    """
    def observed(row: dict[str, Any]) -> str:
        return str(row.get("observed_at", ""))

    settled_states = {"blocked", "failed", "cancelled"}
    running = [row for row in rows if str(row.get("state", "running")) not in settled_states | {"done"}]
    blocked = [row for row in rows if str(row.get("state", "")) in settled_states]
    done = [row for row in rows if str(row.get("state", "")) == "done"]
    blocked.sort(key=observed, reverse=True)
    done.sort(key=observed, reverse=True)
    return running + blocked + done


def _hud_kanban_lanes(hermes: Path, session_ref: str, *, omh_home: Path | None = None) -> dict[str, Any]:
    """Board lanes for the HUD, scoped like the native delegate rows.

    The existence check comes first so an install with no board never opens
    state.db a second time per poll just to compute owners it cannot use.
    """
    db = kanban_db_path(hermes)
    if db is None or not db.is_file():
        return read_kanban_lanes(hermes, session_ids=set(), limit=ACTIVITY_ROW_LIMIT, omh_home=omh_home)
    owners = conversation_session_ids(hermes, session_ref) if session_ref else set()
    return read_kanban_lanes(hermes, session_ids=owners, limit=ACTIVITY_ROW_LIMIT, omh_home=omh_home)


def read_omh_hud(
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
    *,
    status: dict[str, Any] | None = None,
    preset: str = "focused",
    limit: int = 3,
    token_metadata: dict[str, Any] | None = None,
    package_version: str = "",
    graph_preference: str = "auto",
    session_ref: str = "",
    tui_session_ref: str = "",
    session_scoped: bool = False,
    tui_identity_expected: bool = False,
    delegation_graph: bool = True,
    dag_run: str | None = None,
    dag_open: Sequence[int] = (),
) -> dict[str, Any]:
    """The HUD payload for one reading session.

    ``dag_run`` is for a pane that lets the person switch between the session's dag runs: a string (empty for the
    newest) draws that run and adds ``dag_runs``, the runs to choose from; ``None`` leaves both out. ``dag_open`` are
    the graph's layers that pane holds open, sent whole (`delegation_graph._bounded`).

    Without ``delegation_graph`` the payload's graph is left inactive
    (``not_requested``) unread: a reader that only wants the status line, or
    hands the payload to a model, does not pay for the ledger scan or the
    graph's bytes.

    A mapped durable reference scopes native activity to its conversation.
    Missing/invalid/unmapped identities retain explicitly global native activity,
    except a durable `session_ref` named with `tui_identity_expected` (the OMH
    TUI's own key): Hermes writes that key's state.db row on the session's
    first prompt, so until then it maps to nothing and owns no children.
    OMH activity remains global; the existing todo ownership policy is unchanged.
    """
    safe_preset = preset if preset in HUD_PRESETS else "focused"
    home = _expand_path(omh_home) if omh_home else _default_omh_home()
    hermes = _expand_path(hermes_home) if hermes_home else _default_hermes_home()
    safe_limit = _safe_limit(limit, default=3)
    scoped = session_scoped or bool(session_ref or tui_session_ref)
    reference = session_ref or tui_session_ref
    # OMH run/binding projections identify executors and wrapper targets, not
    # the originating Hermes conversation. Do not invent that relationship.
    status_payload = status if status is not None else _read_omh_hud_status(home, limit=safe_limit)
    state = _read_hud_json(home / "runtime" / "state.json", root=home)
    profile = _read_hud_json(home / "setup-profile.json", root=home)
    target_registry = _read_hud_json(home / "targets.json", root=home)
    runs = status_payload.get("runs", [])
    latest_run = runs[0] if runs else {}
    # Who this poll is reading FOR, resolved once. The plan block has always
    # needed it; the repeat row needs the same answer, because a repeat
    # streak belongs to one session and two sessions sharing an OMH home must
    # not add up. Resolving it here rather than inside each block keeps the
    # one `live_tui_session_rows` query per poll that `_todo_summary` already
    # paid for, and guarantees the two blocks describe the same session.
    reading = _reading_session(
        hermes,
        session_ref or tui_session_ref,
        mru_allowed=not (tui_identity_expected and not session_ref and not tui_session_ref),
    )
    # One ledger read backs all three blocks below -- see `tool_call_projection`
    # for why calling `latest_parallel_shot` and `tool_call_activity`
    # separately could hand them different snapshots of the same poll.
    tool_calls = tool_call_projection(str(home), session_id=reading[0])
    payload: dict[str, Any] = {
        "schema_version": HUD_SCHEMA_VERSION,
        "preset": safe_preset,
        "package": "oh-my-hermes",
        "version": _package_version(state, package_version),
        "omh_home": str(home),
        "hermes_home": str(hermes),
        "plugin": _plugin_summary(hermes, state),
        "target_topology": _target_topology_summary(target_registry),
        "executor": _executor_summary(profile),
        "runtime": _hud_runtime_summary(status_payload, latest_run),
        "achievements": _achievements_summary(hermes),
        "tokens": _token_summary(token_metadata or {}),
        "todo": _todo_summary(
            home,
            hermes,
            session_ref,
            tui_session_ref,
            activity=tool_calls["activity"],
            tui_identity_expected=tui_identity_expected,
            reading=reading,
        ),
        # Concurrent tool-call batches observed by the pre_tool_call hook;
        # the [OMH] status line brands a fresh batch as a parallel shot.
        "parallel_shot": tool_calls["parallel_shot"],
        # Exact in-flight tool-call state, paired from pre_tool_call and
        # post_tool_call by tool_call_id: open_call_count/live answer "is
        # something actually running right now" -- the question a lingering
        # active todo item and a ring-saturated parallel-shot badge could not.
        # A host `_host_supports_hook` never registered post_tool_call for
        # carries `post_tool_call_observed: false` here; the widget treats
        # that as liveness being unanswerable rather than trusting entries
        # that can only expire, never legitimately close.
        "activity": tool_calls["activity"],
        # Whether this session is repeating itself, and how far the repeat
        # guard has gone about it. Forty calls in flight and the same call
        # forty times are opposite situations -- one is progress, the other
        # is a loop -- and the activity block above cannot tell them apart
        # (#1687). Scoped to the reading session, metadata only: a count, a
        # cycle length and the guard's stage, never the tool and never the
        # arguments. The stage is the one the gate RECORDED for this session,
        # so a surface cannot show an escalation the gate is withholding.
        "repeat": tool_calls["repeat"],
        # The moments OMH caught a model mistake in the reading session, newest
        # last: a kind and small integers, each with the file-wide `seq` the
        # OMH TUI prints it by once. Scoped like the repeat block above, and
        # empty without a reading session, never a list across sessions.
        "catches": read_catches(home, reading[0], limit=HUD_CATCH_LIMIT),
        # Effective approval-bypass (yolo) state, read from the host's own
        # persisted surfaces (session row's /yolo flag, approvals.mode) so a
        # toggle between turns shows on the next widget poll; the hook
        # ledger answers only when neither surface speaks. The [OMH] status
        # line renders it as "yolo mode: on/off".
        "yolo": effective_approval_bypass(str(home), str(hermes), session_id=reading[0] if scoped else ""),
        "evidence_boundary": (
            "HUD is metadata-only. Prepared handoffs are not execution, review, CI, merge, or token-usage evidence. "
            "Todo items are plan declarations, not execution evidence."
        ),
        "privacy": "metadata_only",
    }
    payload["subagents"] = _hud_subagent_summary(status_payload)
    payload["maestro"] = {
        "status": "observed" if payload["subagents"]["maestro_rows"] else "idle",
        "rows": payload["subagents"].pop("maestro_rows"),
    }
    payload["maestro"]["scope"] = "global"
    payload["runtime"]["scope"] = "global"
    payload["executor"]["scope"] = "global"
    for row in payload["maestro"]["rows"] + payload["subagents"]["rows"]:
        row["scope"] = "global"
    omh_activity = bool(payload["subagents"]["active"] or payload["subagents"]["rows"])
    # Display-priority ordering applies to BOTH sources: the OMH-side rows
    # keep dispatch order at their producer and can put a blocked row ahead
    # of a running one, which the widget's running-exempt budget would then
    # hide. Anything the cap drops is counted, never silently discarded.
    ordered = _ordered_activity_rows(list(payload["subagents"]["rows"]))
    payload["subagents"]["hidden_rows"] = int(payload["subagents"].get("hidden_rows", 0)) + max(
        0, len(ordered) - ACTIVITY_ROW_LIMIT
    )
    payload["subagents"]["rows"] = ordered[:ACTIVITY_ROW_LIMIT]
    # Hermes-native delegate_task children are work the HUD must show even
    # though they never touch the OMH runtime store; see hermes_delegation.
    native = read_hermes_native_subagents(
        hermes,
        omh_home=home,
        session_ref=reference if scoped else None,
        owned_only=tui_identity_expected and bool(session_ref),
        # Every child row the query read; the per-source bound is applied just below, so the rows it drops can
        # still be matched against the delegation graph's lanes (`hidden_in_graph`).
        limit=NATIVE_ROW_SCAN_LIMIT,
    )
    native_rows = list(native["rows"])
    unlisted = native_rows[ACTIVITY_ROW_LIMIT:]  # rows the HUD counts in `hidden_rows` and does not list
    native_rows = native_rows[:ACTIVITY_ROW_LIMIT]
    payload["subagents"]["scope"] = (
        "mixed" if omh_activity and native["scope"] == "session" else native["scope"]
    )
    if native_rows:
        merged = payload["subagents"]
        combined = _ordered_activity_rows(list(merged["rows"]) + native_rows)
        merged["hidden_rows"] = (
            max(0, len(combined) - ACTIVITY_ROW_LIMIT)
            + int(merged.get("hidden_rows", 0))
            + int(native.get("hidden", 0))
            + len(unlisted)
        )
        unlisted.extend(combined[ACTIVITY_ROW_LIMIT:])
        merged["rows"] = combined[:ACTIVITY_ROW_LIMIT]
        merged["active"] = int(merged.get("active", 0)) + int(native["active"])
        merged["running"] = int(merged.get("running", 0)) + int(native["running"])
        merged["blocked"] = int(merged.get("blocked", 0)) + int(native["blocked"])
        merged["completed"] = int(merged.get("completed", 0)) + int(native["completed"])
        # Only the native rows carry a served-model verdict, so what that
        # verdict covers travels with them rather than being stated over a
        # payload that may hold none.
        if native.get("attestation_coverage"):
            merged["attestation_coverage"] = native["attestation_coverage"]
        if merged.get("status") == "idle":
            merged["status"] = "observed"
    # Hermes Kanban lanes are a third source of work the HUD must show: board
    # tasks a dispatcher runs as detached workers, which neither the OMH
    # runtime store nor state.db's delegate rows describe. Read-only, and
    # owned by the same conversation identities the native reader owns
    # delegate_task children with; see kanban_board_reader.
    kanban = _hud_kanban_lanes(hermes, reference if scoped else "", omh_home=home)
    payload["kanban"] = {
        "board": kanban["board"],
        "dispatcher_presence": kanban["dispatcher_presence"],
        "rows_total": len(kanban["rows"]) + int(kanban["hidden"]),
        "queued": kanban["queued"],
        "running": kanban["running"],
        "blocked": kanban["blocked"],
        "done": kanban["completed"],
    }
    if kanban["rows"]:
        merged = payload["subagents"]
        if merged["scope"] != kanban["scope"]:
            merged["scope"] = "mixed"
        combined = _ordered_activity_rows(list(merged["rows"]) + list(kanban["rows"]))
        merged["hidden_rows"] = (
            max(0, len(combined) - ACTIVITY_ROW_LIMIT)
            + int(merged.get("hidden_rows", 0))
            + int(kanban["hidden"])
        )
        unlisted.extend(combined[ACTIVITY_ROW_LIMIT:])
        merged["rows"] = combined[:ACTIVITY_ROW_LIMIT]
        merged["active"] = int(merged.get("active", 0)) + int(kanban["active"])
        merged["running"] = int(merged.get("running", 0)) + int(kanban["running"])
        merged["blocked"] = int(merged.get("blocked", 0)) + int(kanban["blocked"])
        merged["completed"] = int(merged.get("completed", 0)) + int(kanban["completed"])
        if merged.get("status") == "idle":
            merged["status"] = "observed"
    fanout_record = _hud_current_fanout_record(home, _hud_local_fanout_record(home), now=time.time())
    payload["graph"] = _hud_subagent_graph(
        home,
        native_rows_present=bool(native["rows"]),
        preference=_hud_graph_preference(graph_preference),
        record=fanout_record,
    )
    payload["graph"]["scope"] = "global"
    # The delegation graph of the conversation this poll reads for: who
    # started whom, from the delegation ledger, with each child's facts from
    # state.db (`delegation_graph`). A reader that names no session (the
    # `omh hud` command) gets the conversation whose ledger changed last,
    # marked global. A verified fanout is drawn when there is no native one.
    if not delegation_graph:
        payload["delegation_graph"] = inactive_graph("not_requested", scope="session" if scoped else "global")
    elif _hud_graph_preference(graph_preference) == "off":
        payload["delegation_graph"] = inactive_graph("explicit_off", scope="session" if scoped else "global")
    else:
        graph_session = reading[0] if scoped else newest_ledger_session(home, now=time.time())
        # The fanout record is the home's. A pane that names its chat (`dag_run` set, a session named) is not offered
        # a fanout whose dispatch names another chat as its origin; one that names this chat is drawn as this chat's,
        # and one that names none (still running, or recorded before origins were) is drawn as the home's, as before.
        pane_named = dag_run is not None and bool(reference)
        fanout = _hud_verified_fanout(fanout_record)
        origin = _hud_fanout_origin(fanout)
        own_fanout = pane_named and bool(origin) and origin in {graph_session, *graph_segments(hermes, graph_session)}
        if pane_named and origin and not own_fanout:
            fanout = None
        payload["delegation_graph"] = build_delegation_graph(
            home,
            hermes,
            graph_session,
            fanout=fanout,
            scope="session" if scoped else "global",
            dag_run=dag_run or "",
            keep_dag=dag_run is not None,
            open_layers=dag_open,
            layered=dag_run is not None,
        )
        if own_fanout and payload["delegation_graph"].get("source") == "fanout":
            payload["delegation_graph"]["scope"] = "session"
        if dag_run is not None and scoped:
            payload["dag_runs"] = dag_run_choices(home, hermes, graph_session)
    payload["subagents"]["hidden_in_graph"] = _hidden_graph_lanes(unlisted, payload["delegation_graph"])
    payload["active"] = bool(
        (payload["runtime"]["recent"] and payload["runtime"]["workflow"] != "idle")
        or payload["subagents"]["active"]
        # Lingering just-finished native rows keep the activity block visible.
        or payload["subagents"]["rows"]
        or payload["maestro"]["rows"]
    )
    payload["display"] = {
        "line": format_omh_hud_line(payload, preset=safe_preset),
        "segments": _hud_segments(payload, preset=safe_preset),
        "widget_lines": _hud_widget_lines(payload),
        "todo_lines": _hud_todo_lines(payload["todo"], preset=safe_preset),
    }
    return _fit_widget_hud_budget(payload)


# A unit in one of these has not settled, so its fanout may still move.
_FANOUT_OPEN_STATUSES = frozenset({"prepared_not_observed", "running"})


def _hud_current_fanout_record(home: Path, record: object, *, now: float) -> object:
    """The fanout record while it is current, else `None`, the answer "no fanout".

    The newest verified contract used to be drawn however old it was, so a
    fanout prepared once and never dispatched still read "1 waiting" a month
    later. A fanout whose units all settled leaves after the linger a settled
    native graph gets; one with a prepared or running unit stays for the
    window a delegation record is kept. Its age is the newest change to its
    directory, contract, dispatch summary or in-flight markers.
    """
    if not isinstance(record, tuple):
        return record
    roster, fanout_id = record[2], record[3]
    # A cached record's id was not matched against the directory name.
    if not isinstance(fanout_id, str) or not _FANOUT_GRAPH_ID_RE.fullmatch(fanout_id):
        return None
    units = roster.get("units") if isinstance(roster, dict) else None
    open_unit = any(
        isinstance(unit, dict) and unit.get("status") in _FANOUT_OPEN_STATUSES
        for unit in units or []
    )
    window = LEDGER_MAX_AGE_SECONDS if open_unit else GRAPH_LINGER_SECONDS
    updated_at = _hud_fanout_candidate_score(home / "coding" / "fanout" / fanout_id)[0]
    return record if now - updated_at <= window else None


# The id shape `omh coding fanout dispatch` accepts for the originating Hermes session
# (`coding.fanout_dispatch._ORIGIN_SESSION_ID_RE`), vendored: the bundle may run without `omh`.
_FANOUT_ORIGIN_RE = re.compile(r"[A-Za-z0-9_.:@-]{1,160}")


def _hud_fanout_origin(fanout: Mapping[str, Any] | None) -> str:
    """The chat a verified fanout's dispatch names as its origin, or "" where it names none.

    The dispatch writes `origin_session_id` into its summary when it ends, so a running fanout names none, and so
    does one dispatched outside Hermes or recorded before the field existed: the record cannot tell these apart.
    """
    roster = fanout.get("roster") if isinstance(fanout, Mapping) else None
    origin = roster.get("origin_session_id") if isinstance(roster, Mapping) else None
    return origin if isinstance(origin, str) and _FANOUT_ORIGIN_RE.fullmatch(origin) else ""


def _hud_verified_fanout(record: object) -> dict[str, Any] | None:
    """The fanout contract and roster the delegation graph may draw: only a frozen, verified, paired one."""
    if not isinstance(record, tuple):
        return None
    contract, provenance, roster, fanout_id, record_blocker = record
    if record_blocker or recorded_contract_blocker(contract, provenance, expected_fanout_id=fanout_id):
        return None
    checked = project_subagent_graph(contract, roster, preference="on")
    if checked["status"] != "active" and checked["reason"] != "single_owner":
        return None
    return {"contract": contract, "roster": roster}


def _hud_subagent_graph(
    home: Path,
    *,
    native_rows_present: bool,
    preference: str,
    record: object,
) -> dict[str, object]:
    # `record` is required: read through `_hud_current_fanout_record`, so no
    # caller can draw a fanout past its age. `None` means "no fanout".
    if isinstance(record, str):
        return project_subagent_graph(
            None,
            {"units": []},
            preference=preference,
            blockers=(record,),
        )
    if record is None:
        return project_subagent_graph(
            None,
            {"units": []},
            preference=preference,
            blockers=("host_no_native_dag",) if native_rows_present else (),
        )
    contract, provenance, roster, fanout_id, record_blocker = record
    blockers: tuple[str, ...] = ()
    if native_rows_present:
        blockers = ("live_team",)
    elif record_blocker:
        blockers = (record_blocker,)
    else:
        provenance_blocker = recorded_contract_blocker(
            contract,
            provenance,
            expected_fanout_id=fanout_id,
        )
        if provenance_blocker:
            blockers = (provenance_blocker,)
    return project_subagent_graph(
        contract,
        roster,
        preference=preference,
        blockers=blockers,
    )


def _hud_local_fanout_record(
    home: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str, str] | str | None:
    """The fanout record, shared across concurrent readers of one home (#2030).

    Every open OMH TUI and Desktop pane reads the HUD every few seconds, and
    this record does not depend on the reading session, so N readers used to
    recompute the same scan N times. The first reader to miss computes it
    under the bundle's lock and stores it; the rest read that entry.

    An entry is reused only when its key still matches -- the home, the code
    that computed it, and the lstat of every file the scan reads -- and it is
    younger than `HUD_FANOUT_CACHE_TTL_SECONDS`. Any cache fault, including a
    lock that does not come free in time, computes the record directly: the
    cache may cost a scan, never the HUD. Only cache faults are caught, so an
    error raised by the scan itself reaches the caller exactly once.
    """
    fanout_root = home / "coding" / "fanout"
    try:
        if not stat.S_ISDIR(fanout_root.lstat().st_mode):
            return _compute_hud_local_fanout_record(home)
        key = _hud_fanout_cache_key(home, fanout_root)
    except OSError:
        return _compute_hud_local_fanout_record(home)
    cache_path = home / "runtime" / HUD_FANOUT_CACHE_FILE
    hit, record = _read_hud_fanout_cache(cache_path, home=home, key=key)
    if hit:
        return record
    lock = ExitStack()
    try:
        lock.enter_context(
            _awareness_delivery_lock(cache_path, timeout_seconds=HUD_FANOUT_CACHE_LOCK_SECONDS)
        )
    except OSError:
        return _compute_hud_local_fanout_record(home)
    with lock:
        hit, record = _read_hud_fanout_cache(cache_path, home=home, key=key)
        if hit:
            return record
        record = _compute_hud_local_fanout_record(home)
        _write_hud_fanout_cache(cache_path, key=key, record=record)
        return record


def _hud_fanout_cache_key(home: Path, fanout_root: Path) -> str:
    """Digest of everything `_compute_hud_local_fanout_record` reads.

    A stat signature, not a content hash: hashing would read every file the
    cache exists to stop reading. `st_ctime_ns` moves on any write, chmod or
    utime and cannot be set back, so a rewrite that keeps the size and the
    mtime still misses. The two directories above the fanout ids contribute
    only their type and inode, because writing this cache can touch their
    mtime and the entries below them are listed anyway. The code part is
    the three bundle modules the scan runs: this one, and the contract check
    and record names it imports, which import nothing else from the bundle.
    """
    module_dir = Path(__file__).parent

    def signature(path: Path) -> list[int] | None:
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        return [info.st_mode, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]

    def identity(path: Path) -> list[int]:
        info = path.lstat()
        return [info.st_mode, info.st_ino]

    rows: list[Any] = []
    with os.scandir(fanout_root) as entries:
        names = sorted(entry.name for entry in entries if _FANOUT_GRAPH_ID_RE.fullmatch(entry.name))
    for name in names:
        fanout_dir = fanout_root / name
        inflight_dir = fanout_dir / "inflight"
        inflight = signature(inflight_dir)
        markers: list[Any] = []
        if inflight is not None and stat.S_ISDIR(inflight[0]):
            with os.scandir(inflight_dir) as entries:
                marker_names = sorted(entry.name for entry in entries)
            markers = [[marker, signature(inflight_dir / marker)] for marker in marker_names]
        rows.append(
            [
                name,
                signature(fanout_dir),
                signature(fanout_dir / FANOUT_CONTRACT_FILE),
                signature(fanout_dir / CONTRACT_PROVENANCE_FILE),
                signature(fanout_dir / DISPATCH_SUMMARY_FILE),
                inflight,
                markers,
            ]
        )
    material = [
        HUD_FANOUT_CACHE_SCHEMA_VERSION,
        str(home),
        identity(home / "coding"),
        identity(fanout_root),
        [
            signature(module_dir / module)
            for module in ("runtime_reader.py", "subagent_graph_contract.py", "run_records.py")
        ],
        rows,
    ]
    return hashlib.sha256(json.dumps(material, separators=(",", ":")).encode("utf-8")).hexdigest()


def _read_hud_fanout_cache(
    cache_path: Path,
    *,
    home: Path,
    key: str,
) -> tuple[bool, tuple[dict[str, Any], dict[str, Any], dict[str, Any], str, str] | str | None]:
    """`(True, record)` for a live entry under `key`, `(False, None)` otherwise."""
    text = _read_hud_text(cache_path, root=home)
    if text is None:
        return False, None
    try:
        entry = json.loads(text)
    except (ValueError, RecursionError):
        return False, None
    if (
        not isinstance(entry, dict)
        or entry.get("schema_version") != HUD_FANOUT_CACHE_SCHEMA_VERSION
        or entry.get("key") != key
        or not isinstance(entry.get("stored_at"), (int, float))
        or not 0 <= time.time() - entry["stored_at"] <= HUD_FANOUT_CACHE_TTL_SECONDS
    ):
        return False, None
    kind = entry.get("kind")
    if kind == "none":
        return True, None
    if kind == "blocker" and isinstance(entry.get("blocker"), str):
        return True, entry["blocker"]
    record = entry.get("record")
    if (
        kind == "record"
        and isinstance(record, list)
        and len(record) == 5
        and all(isinstance(part, dict) for part in record[:3])
        and all(isinstance(part, str) for part in record[3:])
    ):
        contract, provenance, roster, fanout_id, status_blocker = record
        return True, (contract, provenance, roster, fanout_id, status_blocker)
    return False, None


def _write_hud_fanout_cache(
    cache_path: Path,
    *,
    key: str,
    record: tuple[dict[str, Any], dict[str, Any], dict[str, Any], str, str] | str | None,
) -> None:
    entry: dict[str, Any] = {
        "schema_version": HUD_FANOUT_CACHE_SCHEMA_VERSION,
        "key": key,
        "stored_at": time.time(),
    }
    if record is None:
        entry["kind"] = "none"
    elif isinstance(record, str):
        entry["kind"] = "blocker"
        entry["blocker"] = record
    else:
        entry["kind"] = "record"
        entry["record"] = list(record)
    try:
        text = json.dumps(entry, separators=(",", ":"))
        # An entry the reader would refuse as oversized is never written, so
        # a huge record costs its scan and not a write on every poll as well.
        if len(text.encode("utf-8")) <= MAX_HUD_METADATA_BYTES:
            write_text_atomic(cache_path, text)
    except (OSError, ValueError, TypeError, RecursionError):
        return


def _compute_hud_local_fanout_record(
    home: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str, str] | str | None:
    fanout_root = home / "coding" / "fanout"
    try:
        fanout_root_stat = fanout_root.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        return "unreadable_fanout_root"
    if not stat.S_ISDIR(fanout_root_stat.st_mode):
        return "unreadable_fanout_root"

    candidates: list[
        tuple[
            tuple[float, str],
            Path,
            dict[str, Any],
            dict[str, Any],
        ]
    ] = []
    invalid_contract_seen = False
    unscored_read_fault = False
    newest_read_fault_mtime: float | None = None
    try:
        for child in fanout_root.iterdir():
            if not _FANOUT_GRAPH_ID_RE.fullmatch(child.name):
                continue
            try:
                child_stat = child.lstat()
            except OSError:
                unscored_read_fault = True
                continue
            if not stat.S_ISDIR(child_stat.st_mode):
                continue
            contract_path = child / FANOUT_CONTRACT_FILE
            try:
                contract_path.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                updated_at = _hud_fanout_candidate_score(child)[0]
                newest_read_fault_mtime = max(
                    newest_read_fault_mtime or updated_at,
                    updated_at,
                )
                continue
            contract, contract_read = _read_hud_json_with_read_state(
                contract_path,
                root=home,
            )
            if not contract_read:
                updated_at = _hud_fanout_candidate_score(child)[0]
                newest_read_fault_mtime = max(
                    newest_read_fault_mtime or updated_at,
                    updated_at,
                )
                continue
            provenance_path = child / CONTRACT_PROVENANCE_FILE
            try:
                provenance_path.lstat()
            except FileNotFoundError:
                invalid_contract_seen = True
                continue
            except OSError:
                updated_at = _hud_fanout_candidate_score(child)[0]
                newest_read_fault_mtime = max(
                    newest_read_fault_mtime or updated_at,
                    updated_at,
                )
                continue
            provenance, provenance_read = _read_hud_json_with_read_state(
                provenance_path,
                root=home,
            )
            if not provenance_read:
                updated_at = _hud_fanout_candidate_score(child)[0]
                newest_read_fault_mtime = max(
                    newest_read_fault_mtime or updated_at,
                    updated_at,
                )
                continue
            if recorded_contract_blocker(
                contract,
                provenance,
                expected_fanout_id=child.name,
            ):
                invalid_contract_seen = True
                continue
            candidate = (
                _hud_fanout_candidate_score(child),
                child,
                contract,
                provenance,
            )
            if len(candidates) < FANOUT_GRAPH_DIR_LIMIT:
                heapq.heappush(candidates, candidate)
            else:
                heapq.heappushpop(candidates, candidate)
    except OSError:
        return "unreadable_fanout_root"
    if not candidates:
        return (
            "unverified_fanout_contract"
            if invalid_contract_seen
            or unscored_read_fault
            or newest_read_fault_mtime is not None
            else None
        )
    newest_verified_mtime = max(candidate[0][0] for candidate in candidates)
    if (
        unscored_read_fault
        or newest_read_fault_mtime is not None
        and newest_read_fault_mtime >= newest_verified_mtime
    ):
        return "unverified_fanout_contract"

    selected: tuple[
        tuple[float, bool, str],
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        str,
        str,
    ] | None = None
    for _, fanout_dir, contract, provenance in candidates:
        fanout_id = fanout_dir.name
        roster, status_blocker = _hud_fanout_roster(
            home,
            fanout_dir,
            fanout_id,
            contract,
        )
        updated_at = _hud_fanout_candidate_score(fanout_dir)[0]
        running = any(
            str(unit.get("status", "")) == "running"
            for unit in roster["units"]
            if isinstance(unit, dict)
        )
        score = (updated_at, running, fanout_id)
        candidate = (
            score,
            contract,
            provenance,
            roster,
            fanout_id,
            status_blocker,
        )
        if selected is None or score > selected[0]:
            selected = candidate
    if selected is None:
        return None
    _, contract, provenance, roster, fanout_id, status_blocker = selected
    return contract, provenance, roster, fanout_id, status_blocker


def _hud_fanout_candidate_score(fanout_dir: Path) -> tuple[float, str]:
    return (
        max(
            _hud_metadata_mtime(fanout_dir),
            _hud_metadata_mtime(fanout_dir / FANOUT_CONTRACT_FILE),
            _hud_metadata_mtime(fanout_dir / DISPATCH_SUMMARY_FILE),
            _hud_metadata_mtime(fanout_dir / "inflight"),
        ),
        fanout_dir.name,
    )


def _hud_fanout_roster(
    home: Path,
    fanout_dir: Path,
    fanout_id: str,
    contract: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    raw_contract_units = contract.get("units")
    contract_units = (
        [unit for unit in raw_contract_units[:FANOUT_GRAPH_STATUS_LIMIT] if isinstance(unit, dict)]
        if isinstance(raw_contract_units, list)
        else []
    )
    units_by_id = {
        str(unit.get("unit_id", "")): {
            "fanout_id": fanout_id,
            "unit_id": str(unit.get("unit_id", "")),
            "status": "prepared_not_observed",
        }
        for unit in contract_units
        if str(unit.get("unit_id", ""))
    }
    summary_path = fanout_dir / DISPATCH_SUMMARY_FILE
    try:
        summary_path.lstat()
        summary_present = True
    except FileNotFoundError:
        summary_present = False
    except OSError:
        return _hud_graph_roster(fanout_id, units_by_id), "unreadable_fanout_status"
    origin = ""
    if summary_present:
        summary = _read_hud_json(summary_path, root=home)
        if not summary:
            return _hud_graph_roster(fanout_id, units_by_id), "unreadable_fanout_status"
        raw_summary_units = summary.get("units")
        if (
            summary.get("schema_version") != _FANOUT_DISPATCH_SCHEMA_VERSION
            or summary.get("fanout_id") != fanout_id
            or not isinstance(raw_summary_units, list)
            or len(raw_summary_units) != len(units_by_id)
            or len(raw_summary_units) > FANOUT_GRAPH_STATUS_LIMIT
        ):
            return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
        seen_summary_units: set[str] = set()
        for entry in raw_summary_units:
            if not isinstance(entry, dict):
                return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
            unit_id = entry.get("unit_id")
            if not isinstance(unit_id, str):
                return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
            if unit_id in seen_summary_units:
                return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
            status = entry.get("status")
            if not isinstance(status, str):
                return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
            if unit_id not in units_by_id or status not in _FANOUT_GRAPH_STATUSES:
                return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
            seen_summary_units.add(unit_id)
            units_by_id[unit_id]["status"] = status
            _hud_roster_model(units_by_id[unit_id], entry)
        if seen_summary_units != set(units_by_id):
            return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
        # The chat that dispatched it: on the summary, else on its units (`fanout_dispatch` stamps both).
        for candidate in [summary.get("origin_session_id")] + [entry.get("origin_session_id") for entry in raw_summary_units]:
            if isinstance(candidate, str) and _FANOUT_ORIGIN_RE.fullmatch(candidate):
                origin = candidate
                break
    inflight_dir = fanout_dir / "inflight"
    try:
        inflight_dir.lstat()
    except FileNotFoundError:
        marker_paths: list[Path] = []
    except OSError:
        return _hud_graph_roster(fanout_id, units_by_id), "unreadable_fanout_status"
    else:
        if not inflight_dir.is_dir() or inflight_dir.is_symlink():
            return _hud_graph_roster(fanout_id, units_by_id), "unreadable_fanout_status"
        try:
            marker_paths = []
            for marker_path in inflight_dir.iterdir():
                if marker_path.suffix != ".json":
                    continue
                marker_paths.append(marker_path)
                if len(marker_paths) > FANOUT_GRAPH_STATUS_LIMIT:
                    return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
            marker_paths.sort(key=lambda path: path.name)
        except OSError:
            return _hud_graph_roster(fanout_id, units_by_id), "unreadable_fanout_status"
    for marker_path in marker_paths:
        unit_id = marker_path.stem
        marker = _read_hud_json(marker_path, root=home)
        if not marker:
            return _hud_graph_roster(fanout_id, units_by_id), "unreadable_fanout_status"
        if (
            marker.get("schema_version") != _INFLIGHT_MARKER_SCHEMA_VERSION
            or marker.get("fanout_id") != fanout_id
            or marker.get("unit_id") != unit_id
            or unit_id not in units_by_id
        ):
            return _hud_graph_roster(fanout_id, units_by_id), "invalid_fanout_status"
        if units_by_id[unit_id]["status"] in {"prepared_not_observed", "running"}:
            units_by_id[unit_id]["status"] = "running"
            if "model" not in units_by_id[unit_id]:
                _hud_roster_model(units_by_id[unit_id], marker)
            # Whether the running unit's work is moving, as the dispatcher assessed it: the same
            # marker fields the running-work board reads (`status_board_reader`).
            for field, limit in (("unit_state", 40), ("state_reason", 80), ("stalled_for_seconds", 12)):
                value = marker.get(field)
                if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
                    units_by_id[unit_id][field] = _hud_text(str(value), limit=limit)
    roster = _hud_graph_roster(fanout_id, units_by_id)
    if origin:
        roster["origin_session_id"] = origin
    return roster, ""


def _hud_roster_model(unit: dict[str, Any], source: dict[str, Any]) -> None:
    """The model and effort a dispatch record names for a unit, bounded; nothing when it names none."""
    model = source.get("model")
    if isinstance(model, str) and model.strip():
        unit["model"] = _hud_text(model, limit=80)
        effort = source.get("reasoning_effort")
        if isinstance(effort, str) and effort.strip():
            unit["reasoning_effort"] = _hud_text(effort, limit=40)


def _hud_graph_roster(
    fanout_id: str,
    units_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema_version": _FANOUT_ROSTER_SCHEMA_VERSION,
        "fanout_id": fanout_id,
        "units": list(units_by_id.values()),
    }


def _hidden_graph_lanes(rows: list[dict[str, Any]], graph: dict[str, Any]) -> int:
    """How many native rows the HUD did not list are lanes the delegation graph draws (matched by `session_tail`,
    the native row's `task_id`): the TUI counts those once, on the graph's header, never as other agents."""
    if graph.get("status") != "active" or graph.get("source") != "native":
        return 0
    tails = {
        node["session_tail"] for node in graph.get("nodes") or []
        if isinstance(node, dict) and isinstance(node.get("session_tail"), str) and node["session_tail"]
    }
    return sum(
        1 for row in rows if isinstance(row, dict) and row.get("role") == "hermes-native" and row.get("task_id") in tails
    )


def _hud_metadata_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _hud_graph_preference(override: str) -> str:
    environment = str(os.environ.get("OMH_SUBAGENT_GRAPH", "")).strip().lower()
    requested = {override, environment}
    if "off" in requested:
        return "off"
    if "on" in requested:
        return "on"
    return "auto"


def format_omh_hud_line(payload: dict[str, Any], *, preset: str = "focused") -> str:
    return " | ".join(_hud_segments(payload, preset=preset))


def _package_version(state: dict[str, Any], fallback: str) -> str:
    """The installed OMH version this HUD is describing.

    A caller that can name the running package passes it (`surfaces/hud.py`
    passes `omh.version.__version__`, the same string `omh --version`
    prints), and that wins: it is the version of the code producing the
    payload. The recorded `state.json` version is the fallback for the
    readers that load this module from the installed plugin bundle inside
    Hermes' own interpreter -- the Desktop pane's route
    (`dashboard/plugin_api.py`) and the plugin's tools -- which cannot import
    `omh` at all, so the version `omh install`/`omh update` recorded
    (`commands/setup.py`) is the only installed version they can see. Both move when `omh update` runs. Reading
    the record first made `omh hud` report a version older than `omh
    --version` after any upgrade that refreshed the package without
    rewriting the record.
    """
    value = str(fallback or "").strip() or str(state.get("version", "") or "").strip()
    if value:
        return value
    last_install = state.get("last_install", {})
    if isinstance(last_install, dict):
        release_update = last_install.get("release_update", {})
        current = release_update.get("current", {}) if isinstance(release_update, dict) else {}
        value = str(current.get("package_version", "") if isinstance(current, dict) else "").strip()
    return value or "unknown"


def _plugin_summary(hermes_home: Path, state: dict[str, Any]) -> dict[str, Any]:
    plugin_dir = hermes_home / "plugins" / "omh"
    installed = plugin_dir.is_dir() and not _contains_symlink(plugin_dir, root=hermes_home)
    readable_plugin_dir = plugin_dir if installed else hermes_home / ".missing-omh-plugin"
    last_distribution = state.get("last_plugin_distribution", {})
    observed = bool(last_distribution.get("observed", False)) if isinstance(last_distribution, dict) else False
    capabilities = _plugin_capabilities(
        readable_plugin_dir,
        last_distribution if isinstance(last_distribution, dict) else {},
        root=hermes_home,
    )
    complete_files = bool(capabilities["files"]["plugin_yaml"] and capabilities["files"]["init_py"])
    required_tools_ready = all(capabilities["tools"].values())
    required_hooks_ready = all(capabilities["hooks"].get(hook, False) for hook in HUD_REQUIRED_HOOKS)
    if installed and complete_files and required_tools_ready and required_hooks_ready:
        status = "ready"
    elif installed and complete_files:
        status = "stale"
    elif installed:
        status = "installed"
    else:
        status = "missing"
    return {
        "status": status,
        "version": _plugin_version(readable_plugin_dir, root=hermes_home),
        "plugin_dir": str(plugin_dir),
        "distribution_observed": observed,
        "runtime_observed": False,
        "required_tools": list(HUD_REQUIRED_TOOLS),
        "required_hooks": list(HUD_REQUIRED_HOOKS),
        "optional_hooks": list(HUD_OPTIONAL_HOOKS),
        "capabilities": capabilities,
        "stale": status == "stale",
    }


def _plugin_version(plugin_dir: Path, *, root: Path) -> str:
    plugin_yaml = plugin_dir / "plugin.yaml"
    text = _read_hud_text(plugin_yaml, root=root)
    if text is None:
        return ""
    match = re.search(r'(?m)^version:\s*["\']?([A-Za-z0-9._+-]+)', text)
    return match.group(1) if match else ""


def _plugin_capabilities(
    plugin_dir: Path,
    last_distribution: dict[str, Any],
    *,
    root: Path,
) -> dict[str, Any]:
    files = {
        "plugin_yaml": _hud_regular_file(plugin_dir / "plugin.yaml", root=root),
        "init_py": _hud_regular_file(plugin_dir / "__init__.py", root=root),
        "role_catalog": _hud_has_role_catalog(plugin_dir / "references", root=root),
        "managed_manifest": _hud_regular_file(plugin_dir / ".omh-plugin-manifest.json", root=root),
    }
    files.update(
        {
            stem: _hud_regular_file(plugin_dir / "tools" / f"{stem}.py", root=root)
            for stem in sorted(set(TOOL_FILE_STEMS.values()))
        }
    )
    advertised = plugin_advertised_items(plugin_dir, root=root)
    advertised_tools = set(advertised["tools"])
    advertised_hooks = set(advertised["hooks"])
    registered_tools = set(
        _string_list(last_distribution.get("registered_tools", []))[
            :HUD_ADVERTISED_ITEM_LIMIT
        ]
    )
    registered_hooks = set(
        _string_list(last_distribution.get("registered_hooks", []))[
            :HUD_ADVERTISED_ITEM_LIMIT
        ]
    )
    tool_sources = advertised_tools | registered_tools
    hook_sources = advertised_hooks | registered_hooks
    return {
        "files": files,
        "tools": _plugin_tool_capabilities(files, tool_sources),
        "hooks": {hook: hook in hook_sources for hook in PROVIDED_HOOKS},
        "advertised_tools": sorted(advertised_tools),
        "advertised_hooks": sorted(advertised_hooks),
    }


def plugin_advertised_items(plugin_dir: Path, *, root: Path) -> dict[str, list[str]]:
    """What one plugin's manifest DECLARES it provides, read under the sandbox.

    Split out of `_plugin_capabilities` so a caller that only wants the
    declaration can have it for a plugin directory other than OMH's own,
    without the tool-file and hook projection that is specific to this
    bundle. Declaration only: a name here says the manifest lists it, never
    that the host registered it or that it ran.

    An unreadable, oversized, or absent manifest reads as two empty lists,
    which is what `_read_hud_text` already returned for OMH's own directory.
    """
    yaml_text = _read_hud_text(plugin_dir / "plugin.yaml", root=root) or ""
    return {
        "tools": _yaml_list_values(yaml_text, "provides_tools")[:HUD_ADVERTISED_ITEM_LIMIT],
        "hooks": _yaml_list_values(yaml_text, "provides_hooks")[:HUD_ADVERTISED_ITEM_LIMIT],
    }


def installed_plugin_advertised_tools(hermes_home: Path) -> dict[str, list[str]]:
    """Every installed plugin directory's declared tools, keyed by directory name.

    The sweep is the same sandboxed read the HUD uses for OMH's own bundle,
    pointed at each sibling directory instead. A directory reached through a
    symlink is skipped rather than read, because the sandbox is the whole of
    the protection here and following a link leaves it.

    Absent `plugins/` is an empty mapping: a machine with no plugin directory
    has nothing to declare, which is not the same claim as "no plugin
    declares a tool" and is reported by the caller as absence either way.
    """
    root = Path(hermes_home)
    plugins_dir = root / "plugins"
    try:
        entries = sorted(entry for entry in plugins_dir.iterdir() if entry.is_dir())
    except (FileNotFoundError, NotADirectoryError):
        # Never created is the routine case and really is empty. Any other
        # OSError is a real fault and reaches the caller, which reports the
        # absence of a reading rather than the absence of a plugin --
        # `_child_files` above records why the tolerant spelling is wrong.
        return {}
    declarations: dict[str, list[str]] = {}
    for entry in entries[:HUD_ADVERTISED_ITEM_LIMIT]:
        if _contains_symlink(entry, root=root):
            continue
        declarations[entry.name] = plugin_advertised_items(entry, root=root)["tools"]
    return declarations


def _hud_regular_file(path: Path, *, root: Path) -> bool:
    try:
        descriptor = _open_hud_descriptor(path, root=root)
    except (OSError, ValueError):
        return False
    try:
        return stat.S_ISREG(os.fstat(descriptor).st_mode)
    except OSError:
        return False
    finally:
        os.close(descriptor)


def _hud_has_role_catalog(path: Path, *, root: Path) -> bool:
    if (
        os.open not in os.supports_dir_fd
        or os.scandir not in os.supports_fd
        or not hasattr(os, "O_DIRECTORY")
    ):
        try:
            if _contains_symlink(path, root=root) or not path.is_dir():
                return False
            names = [
                entry.name
                for entry in path.iterdir()
                if entry.name.startswith("role-")
                and entry.name.endswith(".md")
                and not entry.is_symlink()
            ]
        except OSError:
            return False
        return any(_hud_regular_file(path / name, root=root) for name in names)
    try:
        descriptor = _open_hud_descriptor(path, root=root)
    except (OSError, ValueError):
        return False
    try:
        if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
            return False
        with os.scandir(descriptor) as entries:
            names = [
                entry.name
                for entry in entries
                if entry.name.startswith("role-")
                and entry.name.endswith(".md")
                and not entry.is_symlink()
            ]
        return any(_hud_regular_file(path / name, root=root) for name in names)
    except OSError:
        return False
    finally:
        os.close(descriptor)


def _plugin_tool_capabilities(files: dict[str, bool], tool_sources: set[str]) -> dict[str, bool]:
    capabilities = {}
    for tool in HUD_REQUIRED_TOOLS:
        file_ready = files[TOOL_FILE_STEMS[tool]]
        if tool in TOOLS_REQUIRING_ROLE_CATALOG:
            file_ready = file_ready and files["role_catalog"]
        capabilities[tool] = file_ready and tool in tool_sources
    return capabilities


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _yaml_list_values(text: str, key: str) -> list[str]:
    values: list[str] = []
    in_list = False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if in_list:
            if stripped.startswith("- "):
                values.append(_unquote_yaml_scalar(stripped[2:].strip()))
                continue
            if not raw_line.startswith((" ", "\t")):
                in_list = False
        if stripped.startswith(f"{key}:"):
            remainder = stripped.split(":", 1)[1].strip()
            if not remainder:
                in_list = True
            elif remainder.startswith("[") and remainder.endswith("]"):
                values.extend(_unquote_yaml_scalar(item.strip()) for item in remainder[1:-1].split(",") if item.strip())
            else:
                values.append(_unquote_yaml_scalar(remainder))
    return values


def _unquote_yaml_scalar(value: str) -> str:
    cleaned = value.split("#", 1)[0].strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
        return cleaned[1:-1]
    return cleaned


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item)]


def _target_topology_summary(registry: dict[str, Any]) -> dict[str, Any]:
    topology = registry.get("topology", {}) if isinstance(registry, dict) else {}
    if not isinstance(topology, dict):
        topology = {}
    targets = registry.get("targets", {}) if isinstance(registry, dict) else {}
    known_count = _safe_int(topology.get("known_target_count"), len(targets) if isinstance(targets, dict) else 0)
    active_count = _safe_int(topology.get("active_agent_count"), known_count)
    mode = str(topology.get("mode", "") or "").strip()
    if not mode:
        mode = "multi_agent_targets" if active_count > 1 else "single_agent_target" if active_count == 1 else "unknown"
    return {
        "mode": mode,
        "known_target_count": known_count,
        "active_agent_count": active_count,
        "transition": str(topology.get("transition", "unknown") or "unknown"),
    }


def _executor_summary(profile: dict[str, Any]) -> dict[str, Any]:
    executor = str(profile.get("default_executor", "") or "").strip() if isinstance(profile, dict) else ""
    if not executor:
        executor = "choose"
    return {
        "default": executor,
        "configured": bool(profile),
        "dispatch_policy": str(profile.get("dispatch_policy", "ask_before_dispatch") if isinstance(profile, dict) else "ask_before_dispatch"),
    }


def _achievements_summary(hermes_home: Path) -> dict[str, Any]:
    # The plugin bundle stays standalone, so this mirrors the tolerant reading
    # in workflows/hermes_achievements.py at HUD granularity: counts only. Per
    # file, the plugin's plugin-data copy wins whenever it exists; the legacy
    # install-dir copy is read only when plugin-data has none.
    data_dir = hermes_home / "plugin-data" / "hermes-achievements"
    legacy_dir = hermes_home / "plugins" / "hermes-achievements"
    snapshot_path, state_path = (
        data_dir / name if os.path.exists(data_dir / name) else legacy_dir / name
        for name in ("scan_snapshot.json", "state.json")
    )
    # The snapshot also embeds per-session stats for the whole history, so a
    # real install outgrows the HUD read cap. The badge list the HUD counts is
    # bounded by the catalog and the plugin writes keys sorted, so it sits
    # ahead of `sessions` and is read from the leading members alone.
    # `utf-8-sig`, as current Hermes (0.21.6 and later) reads both files.
    snapshot = _read_hud_json_leading_members(snapshot_path, root=hermes_home)
    state = _read_hud_json(state_path, root=hermes_home, encoding="utf-8-sig")
    # None means not observed: an unread count is never reported as 0.
    total: int | None = None
    unlocked_flags: int | None = None
    for key in ("achievements", "badges", "catalog", "items"):
        entries = snapshot.get(key)
        if isinstance(entries, dict):
            entries = list(entries.values())
        if isinstance(entries, list):
            total = len(entries)
            unlocked_flags = sum(
                1
                for entry in entries
                if isinstance(entry, dict)
                and (entry.get("unlocked") is True or str(entry.get("state", "")).lower() == "unlocked")
            )
            break
    unlocked: int | None = None
    for key in ("unlocked", "unlocks", "unlocked_badges"):
        container = state.get(key)
        if isinstance(container, (dict, list)):
            unlocked = len(container)
            break
    unlocked_counts = [count for count in (unlocked, unlocked_flags) if count is not None]
    return {
        "observed": bool(unlocked_counts),
        "unlocked_count": max(unlocked_counts) if unlocked_counts else None,
        "total_count": total,
        "total_status": "observed" if total is not None else "not_observed",
    }


def _hud_runtime_summary(status: dict[str, Any], latest_run: dict[str, Any]) -> dict[str, Any]:
    runs = status.get("runs", [])
    run_count = len(runs) if isinstance(runs, list) else 0
    if not latest_run:
        return {
            "state_present": bool(status.get("runtime_state_present", False)),
            "recent": False,
            "recent_run_count": run_count,
            "latest_run_id": "",
            "executor_target": "",
            "workflow": "idle",
            "phase": "idle",
            "observation_status": "idle",
            "evidence_state": "idle",
        }
    updated = _epoch_seconds(str(latest_run.get("updated_at") or latest_run.get("created_at") or ""))
    recent = updated is not None and -60 <= time.time() - updated <= RUNTIME_ACTIVE_WINDOW_SECONDS
    return {
        "state_present": bool(status.get("runtime_state_present", False)),
        "recent": recent,
        "recent_run_count": run_count,
        "latest_run_id": _hud_text(latest_run.get("run_id", ""), limit=80),
        "executor_target": _hud_text(latest_run.get("executor_target", ""), limit=80),
        "workflow": _hud_text(latest_run.get("workflow", "unknown")),
        "phase": _hud_text(latest_run.get("phase", "unknown"), limit=40),
        "observation_status": _hud_text(latest_run.get("observation_status", "unknown"), limit=40),
        "evidence_state": _evidence_state(latest_run),
    }


def _hud_subagent_summary(status: dict[str, Any]) -> dict[str, Any]:
    active_rows = status.get("active_executors", [])
    active = active_rows if isinstance(active_rows, list) else []
    stale_rows = status.get("stale_executors", [])
    stale = stale_rows if isinstance(stale_rows, list) else []
    progress_rows = status.get("latest_progress_events", [])
    progress = progress_rows if isinstance(progress_rows, list) else []
    blocked = 0
    cancelled = 0
    for row in active:
        event = row.get("latest_event", {}) if isinstance(row, dict) else {}
        event_type = str(event.get("event_type", "")) if isinstance(event, dict) else ""
        event_status = str(event.get("status", "")) if isinstance(event, dict) else ""
        if _hud_row_state(event_type, event_status) == "cancelled":
            cancelled += 1
        elif event_type in {"executor_blocked", "executor_failed"} or event_status in {"blocked", "failed"}:
            blocked += 1
    completed = sum(
        1
        for event in progress
        if isinstance(event, dict) and str(event.get("event_type", "")) == "executor_completed"
    )
    latest_action = ""
    if progress:
        latest = progress[0]
        if isinstance(latest, dict):
            latest_action = _hud_text(latest.get("summary", ""))
    subagent_rows: list[dict[str, Any]] = []
    maestro_rows: list[dict[str, Any]] = []
    maestro_run_ids = {
        str(run.get("run_id", ""))
        for run in (status.get("runs", []) if isinstance(status.get("runs"), list) else [])
        if isinstance(run, dict) and str(run.get("executor_target", "")).casefold() == "maestro"
    }
    for row in active[:5]:
        if not isinstance(row, dict):
            continue
        event = row.get("latest_event", {})
        event = event if isinstance(event, dict) else {}
        event_type = str(event.get("event_type", ""))
        event_status = str(event.get("status", ""))
        state = _hud_row_state(event_type, event_status)
        projected = {
            "state": state,
            "task_id": _hud_text(row.get("target_id", ""), limit=80)[:8],
            "role": _hud_executor_role(row),
            "action": _hud_text(event.get("summary", "")),
            "model": _hud_text(row.get("routed_model", "")),
            "effort": _hud_text(row.get("routed_reasoning_effort", ""), limit=40),
            "tokens": row.get("tokens_total") if isinstance(row.get("tokens_total"), int) else None,
            "elapsed_seconds": _hud_number(row.get("elapsed_seconds")),
            "observed_at": _hud_text(event.get("observed_at", ""), limit=40),
            "category": _hud_text(row.get("category", ""), limit=80),
            "fallback_count": _hud_number(row.get("fallback_count")),
            "turn_count": _hud_number(row.get("turn_count")),
            "tool_count": _hud_number(row.get("tool_count")),
            "cost_usd": _hud_number(row.get("cost_usd")),
            "tokens_per_second": _hud_number(row.get("tokens_per_second")),
        }
        for key in ("cache_hit_percentage", "context_percentage"):
            value = _hud_percentage(row.get(key))
            if value is not None:
                projected[key] = value
        # `omh coding fanout dispatch` spawns an external CLI directly, which
        # is the Maestro lane by definition (CONTEXT.md "Maestro" /
        # "Fanout dispatch") -- the binding it opens carries
        # `delivery.source: fanout_dispatch`, projected onto the active-
        # executor row as `source` by `_project_binding_row`. The widget reads
        # `dispatch_lane` to label the row `(<executor>/maestro)` instead of
        # rendering it like a Hermes-native delegate_task child; absent for
        # every other source, exactly like every other unreported field here.
        if str(row.get("source", "")) == "fanout_dispatch":
            projected["dispatch_lane"] = "maestro"
            projected["executor_profile"] = str(row.get("executor_profile", ""))
            # No live-cost claim here: the spawned CLI reports cost only in
            # its terminal result object, so `cost_usd` never has a real
            # value until the unit's binding closes -- and a closed binding
            # drops out of `active_executors` on the very next read, before
            # this loop ever sees it. A structurally-impossible-to-populate
            # `cost_approximate` marker would be dead code implying a live
            # estimate this lane cannot honestly produce. A finished unit's
            # cost still surfaces wherever closed rows are reported, e.g. the
            # fanout dispatch summary.
        if (
            str(row.get("executor_profile", "")).casefold() == "maestro"
            or str(row.get("target_id", "")) in maestro_run_ids
        ):
            maestro_rows.append(projected)
        else:
            subagent_rows.append(projected)
    # Executors past the projection bound are disclosed, not silently gone;
    # the HUD carries the count into the widget's `+N more` line.
    hidden_rows = max(0, sum(1 for row in active if isinstance(row, dict)) - 5)
    return {
        "hidden_rows": hidden_rows,
        "status": "observed" if active or stale or progress else "idle",
        "active": len(active),
        "running": max(0, len(active) - blocked - cancelled),
        "blocked": blocked,
        # Counted apart from `blocked` because the two ask for different things:
        # a blocked executor is waiting on something a reader may be able to
        # clear, and a cancelled one is over and will only run again if someone
        # re-dispatches it.
        "cancelled": cancelled,
        "completed": completed,
        "stale": len(stale),
        "latest_action": latest_action,
        "rows": subagent_rows,
        "maestro_rows": maestro_rows,
    }


def _hud_row_state(event_type: str, event_status: str) -> str:
    """The display state one executor row is in: cancelled, blocked, or running.

    Cancellation is tested first. A cancelled executor whose event also carries
    a failed process status would otherwise render as blocked, which is the
    conflation #808 AC2 rules out and which sends a reader looking for a blocker
    to clear on work that someone deliberately stopped.
    """
    if event_type == "executor_cancelled" or event_status == "cancelled":
        return "cancelled"
    if event_type in {"executor_blocked", "executor_failed"} or event_status in {"blocked", "failed"}:
        return "blocked"
    return "running"


def _hud_executor_role(row: dict[str, Any]) -> str:
    target_id = str(row.get("target_id", ""))
    target_type = str(row.get("target_type", ""))
    profile = str(row.get("executor_profile", ""))
    # A run's target_id is its timestamped artifact id (20260815T...-skill-...)
    # and a wrapper session's is an opaque ws-<hash> — identifiers, not roles;
    # the executor profile is what a human reads. Subagent targets keep their
    # role-named target_id ("explore", "librarian").
    if target_type in ("run", "wrapper_session") or target_id.startswith(("run-", "session-", "ws-")):
        return profile[:40]
    return (target_id or profile)[:40]


def _hud_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return int(number) if number.is_integer() else number


def _hud_percentage(value: Any) -> int | float | None:
    number = _hud_number(value)
    if number is None or number > 100:
        return None
    return number


def _hud_widget_lines(payload: dict[str, Any]) -> list[str]:
    runtime = payload.get("runtime", {})
    subagents = payload.get("subagents", {})
    workflow = {
        "fanout-unit": "Parallel work",
        "fanout": "Parallel work",
        "goal": "Goal",
        "wrapper-session": "Session",
    }.get(str(runtime.get("workflow", "")).casefold(), str(runtime.get("workflow", "Work")))
    phase = {
        "runtime": "active",
        "executing": "active",
        "prepared": "ready",
        "completed": "complete",
    }.get(str(runtime.get("phase", "")).casefold(), str(runtime.get("phase", "")))
    if not int(subagents.get("active", 0) or 0):
        phase = "ready"
    header = (
        f"[OMH] {workflow} {phase}  •  "
        f"agents {subagents.get('active', 0)}  •  "
        f"run {subagents.get('running', 0)}  •  "
        f"block {subagents.get('blocked', 0)}  •  "
        f"done {subagents.get('completed', 0)}"
    )
    latest_action = str(subagents.get("latest_action", "")).strip()
    return [header, f"latest {latest_action}"] if latest_action else [header]


def _evidence_state(run: dict[str, Any]) -> str:
    if run.get("merge_observed"):
        return "merge_observed"
    if run.get("ci_observed"):
        return "ci_observed"
    if run.get("review_observed"):
        return "review_observed"
    if run.get("verification_observed"):
        return "verification_observed"
    if run.get("execution_observed"):
        return "execution_observed"
    if run.get("prompt_dispatched"):
        return "dispatch_observed"
    if run.get("prepared_handoff"):
        return "prepared_not_observed"
    return str(run.get("observation_status", "unknown") or "unknown")


def read_omh_todo(
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
    session_ref: str = "",
) -> dict[str, Any]:
    """Public todo projection for tools and hosts that only need the panel.

    ``session_ref`` names the session the caller is reading for -- the plugin
    tool passes the host session that invoked it, the pre-LLM hook the
    session whose turn is starting. Empty falls back to the live TUI row.
    """
    home = _expand_path(omh_home) if omh_home else _default_omh_home()
    hermes = _expand_path(hermes_home) if hermes_home else _default_hermes_home()
    return _todo_summary(home, hermes, session_ref)


def reading_session_id(hermes_home: str | Path | None, session_ref: str) -> str:
    """The durable session id a caller's own reference resolves to (#1794).

    The same translation the todo reader applies before it decides whether a
    record is the caller's own: a created TUI's gateway transport id becomes
    the durable session key its records are written under, and any other
    reference is taken as given. Empty in, empty out -- never the most recent
    live session, because a store keyed by this must not adopt someone else's.
    """
    reference = strip_control_characters(session_ref)[:MAX_TODO_SESSION_REF_CHARS]
    if not reference:
        return ""
    hermes = _expand_path(hermes_home) if hermes_home else _default_hermes_home()
    return _reading_session(hermes, reference, mru_allowed=False)[0]


def default_omh_home() -> Path:
    """Public alias so tools can target the configured home without private imports."""
    return _default_omh_home()


def _todo_stall(activity: dict[str, Any] | None, age: float | None) -> dict[str, Any]:
    """Whether an established plan's checklist has visibly stopped moving.

    One finding and four ways of being silent, each of which names WHY it is
    silent rather than collapsing into a bare false:

    * ``unobserved`` -- there is no established plan to say anything about.
    * ``unanswerable`` -- this install has never observed ``post_tool_call``
      fire, so the in-flight ledger can only expire entries, never
      legitimately close them. Liveness cannot be read either way here and
      inverting that silence into a stall would brand a working agent stopped.
    * ``live`` -- a tool call this install opened is still open AND the
      checklist changed recently enough that the open call explains the gap.
      Liveness excuses a short pause, never an indefinite one.
    * ``unchanged_while_busy`` -- past the threshold with a call open. This is
      a finding, not silence: calls are being made and the plan is not moving.
    * ``idle`` -- nothing is open, but the checklist changed recently enough
      that one tool call could still account for the gap.
    * ``unchanged`` -- nothing is open AND the checklist has not changed for
      at least ``TODO_UNCHANGED_SECONDS``. This is the finding.

    Every ambiguity resolves toward silence. The ledger is machine-wide (see
    ``tool_bursts``), so a sibling session holding one call open suppresses
    this session's finding: a false negative, which is the safe direction for
    a signal that must not cry wolf.
    """
    past_threshold = age is not None and age >= TODO_UNCHANGED_SECONDS
    if activity is None:
        status = "unobserved"
    elif not activity.get("post_tool_call_observed"):
        status = "unanswerable"
    elif past_threshold:
        # A live call explains a SHORT gap and nothing longer. Suppressing the
        # finding whenever anything is open would read "a process is alive" as
        # "the work is advancing", which is the exact substitution that let a
        # real run spend 36 minutes retrying git workarounds while its plan sat
        # on one item: tool calls opened and closed the whole time, so a
        # liveness-gated signal would have stayed silent through the thing it
        # exists to catch. Past the threshold the checklist not moving IS the
        # finding, and whether something is open only changes which sentence
        # is true about it.
        status = "unchanged_while_busy" if activity.get("live") else "unchanged"
    elif activity.get("live"):
        status = "live"
    else:
        status = "idle"
    return {
        "status": status,
        "threshold_seconds": TODO_UNCHANGED_SECONDS,
        "claim_boundary": TODO_STALL_CLAIM_BOUNDARY,
    }


def todo_blocked_reason_display(item: dict[str, Any]) -> str:
    """One item's recorded reason, cut to what a checklist row can carry.

    Empty when nothing is recorded, so a caller renders the clause by
    appending this and nothing else -- the shape `todo_unchanged_text` above
    already uses. The cut is a display bound and stays one: the stop criterion
    reads `blocked_reason` off the projected item itself
    (`todo_reconciliation.recorded_blocked_reason`), and the two answers may
    differ in length precisely because only this one is a display. A
    non-string reads as absent, the call that function also makes on a
    hand-written record; the projection this normally reads from has already
    coerced the field to a string.
    """
    reason = item.get("blocked_reason", "")
    if not isinstance(reason, str) or not reason:
        return ""
    if len(reason) <= TODO_BLOCKED_REASON_DISPLAY_CHARS:
        return reason
    # The ellipsis is inside the ceiling, the shape `truncateTextCells` in the
    # widget already uses, so the two surfaces cut a narrow-glyph reason to the
    # same width instead of differing by one character for no stated reason.
    return reason[: TODO_BLOCKED_REASON_DISPLAY_CHARS - 1] + "…"


def _todo_reason_verb(item: dict[str, Any]) -> str:
    """``skipped`` for a closed item carrying a reason, else ``waiting``.

    The widget keeps its own copy of this one word for the same row, so the
    rule lives in one sentence here and the pair is pinned together in
    `tests/test_story_template.py`.
    """
    return "skipped" if item.get("state") == "done" else "waiting"


def _todo_skipped_clause(counts: dict[str, Any]) -> str:
    """`` (N skipped)`` when the plan has any, else ``""``.

    Rides BOTH plan headers, and that is the point: the count first appears
    with the first skip, while the item rows are still on screen to check it
    against, rather than arriving only on the line a finished plan collapses
    to. A plan that skipped nothing pays nothing -- the clause is absent and
    both headers are byte-identical to what they were before it existed.

    The widget keeps the same two rules (`skippedClause`, `workedCount`) for
    the same two headers, so the panel and the text HUD line cannot disagree
    about one plan.
    """
    skipped = int(counts.get("skipped", 0) or 0)
    return f" ({skipped} skipped)" if skipped > 0 else ""


def _todo_worked_count(counts: dict[str, Any]) -> int:
    """The phases that were WORKED: ``done`` less the ones that were skipped.

    `counts["skipped"]` is a subset of `counts["done"]` (see the comment
    where it is derived), so this is the subtraction, in one place. Only the
    FINISHED line uses it. The running header keeps ``done`` because its
    numerator sits directly above item rows a person can count, and a
    numerator that disagrees with the ticks on screen is worse than the step
    the two forms make at completion -- which is what the clause above, now
    present on both, is there to reconcile.
    """
    return max(0, int(counts.get("done", 0) or 0) - int(counts.get("skipped", 0) or 0))


def _todo_summary(
    home: Path,
    hermes: Path | None = None,
    session_ref: str = "",
    tui_session_ref: str = "",
    activity: dict[str, Any] | None = None,
    tui_identity_expected: bool = False,
    reading: tuple[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Project the reading session's plan todo.

    ``activity`` is the tool-call liveness projection the stall finding pairs
    the checklist's age with. ``read_omh_hud`` already reads it for its own
    block and passes it in so one poll sees one ledger state; a caller that
    has none (``read_omh_todo``) makes the reader take its own read, and only
    for a plan that is actually established.

    ``reading`` is the same courtesy for the reader's identity: resolving it
    queries the host's live TUI rows, and `read_omh_hud` now needs the answer
    for its repeat row as well, so it resolves it once and hands it here. A
    caller that passes none resolves it the same way from the same arguments
    -- this is one query saved, never a second way to decide who is reading.
    """
    empty = {
        "status": "absent",
        "title": "",
        "source": "",
        "updated_at": "",
        "counts": {"total": 0, "done": 0, "active": 0, "pending": 0, "skipped": 0, "phases": 0},
        "items": [],
        "display_items": [],
        "display_phase": "",
        "deferred_reason": "",
        "template": "",
        "plan_stage": "",
        # Whether this projection came from the reading session's OWN record
        # rather than the home-wide fallback. False here because there is no
        # record at all, which is the same answer a consumer needs: an absent
        # plan belongs to nobody.
        "own_record": False,
        "more_count": 0,
        "stall": _todo_stall(None, None),
    }
    session_id, session = reading if reading is not None else _reading_session(
        hermes,
        session_ref or tui_session_ref,
        mru_allowed=not (tui_identity_expected and not session_ref and not tui_session_ref),
    )
    record, own_record = _own_todo_record(home, session_id, hermes=hermes)
    if not own_record:
        # No per-session record: the home-wide file answers, gated below by
        # the identity or write-time rule so another session's plan stays out.
        record = _read_hud_json(todo_path(home), root=home)
    if record.get("schema_version") != TODO_SCHEMA_VERSION:
        return empty
    items: list[dict[str, Any]] = []
    raw_items = record.get("items")
    for raw in raw_items if isinstance(raw_items, list) else []:
        if not isinstance(raw, dict):
            continue
        text = strip_control_characters(raw.get("text", ""))[:MAX_TODO_TEXT_CHARS]
        state = str(raw.get("state", ""))
        phase = strip_control_characters(raw.get("phase", ""))[:MAX_TODO_PHASE_CHARS]
        raw_depth = raw.get("depth", 0)
        depth = (
            min(raw_depth, MAX_TODO_DEPTH)
            if isinstance(raw_depth, int) and not isinstance(raw_depth, bool) and raw_depth > 0
            else 0
        )
        blocked_reason = strip_control_characters(raw.get("blocked_reason", ""))[
            :MAX_TODO_BLOCKED_REASON_CHARS
        ]
        if text and state in TODO_ITEM_STATES:
            entry: dict[str, Any] = {"text": text, "state": state}
            if phase:
                entry["phase"] = phase
            if depth:
                entry["depth"] = depth
            if blocked_reason:
                entry["blocked_reason"] = blocked_reason
            # Projected only in a known kind's shape, and `done_at` only on a
            # done item -- the rules the writer enforces -- so a hand-edited
            # value cannot reach a reader as something to look up. The
            # projection must carry every field the writer does, or the
            # deferral digest would disagree. Whether it CLOSES the item is not
            # decided here: that reads the session store, which the HUD poll
            # does not open (`todo_reconciliation.unverified_done_items`).
            evidence = valid_evidence(raw.get("evidence"))
            if evidence:
                entry["evidence"] = evidence
            for stamp_key in ("done_at", "window_start"):
                stamp_value = raw.get(stamp_key) if stamp_key == "window_start" or state == "done" else None
                if isinstance(stamp_value, str) and stamp_value:
                    entry[stamp_key] = strip_control_characters(stamp_value)[:40]
            items.append(entry)
        if len(items) >= MAX_TODO_ITEMS:
            break
    if not items:
        return empty
    summary = dict(empty)
    summary["display_items"] = []
    summary["more_count"] = 0
    summary["title"] = strip_control_characters(record.get("title", ""))[:MAX_TODO_TITLE_CHARS]
    summary["source"] = strip_control_characters(record.get("source", ""))[:MAX_TODO_SOURCE_CHARS]
    summary["updated_at"] = strip_control_characters(record.get("updated_at", ""))[:40]
    summary["items"] = items
    # Projected so a writer can SEE the stamp it is holding. `set` replaces
    # the whole record, so a re-declaration that forgets the template
    # re-declares the plan as an ordinary one -- the writer owns the
    # declaration, the way it owns `deferred_reason`. What it must not have to
    # do is remember the stamp from a previous turn: `action=show` and every
    # `omh_todo` result payload carry it back. Bounded rather than validated
    # against the template catalog, because a reader's job here is to project
    # what the record says, and the writer is where an unknown name was
    # already refused.
    summary["template"] = strip_control_characters(record.get("template", ""))[
        :MAX_TODO_TEMPLATE_CHARS
    ]
    # Projected against the vocabulary rather than bounded like the stamp
    # above it, and the difference is what the two are read FOR. A template
    # name is projected so a writer can see the stamp it holds, and the
    # writer already refused an unknown one. A plan stage is read by a gate
    # that stops a person's turn, so this reader states the closed set
    # itself: a value outside it projects as absence, which is the answer
    # `plan_stage_gate` needs from a record it cannot classify, and it holds
    # for a hand-edited record no writer in this build ever validated.
    #
    # The bound is deliberately one PAST the longest member. Slicing to the
    # length of the longest one would turn every string that merely starts
    # like it -- `awaiting_acceptance_later` in a hand-edited file -- into
    # that member exactly, and arm the gate on a value nothing wrote. One
    # more character cannot equal any member, so an over-long stamp is
    # absence while the string a hostile record carries is still bounded
    # before anything holds it.
    plan_stage = strip_control_characters(record.get("plan_stage", ""))[
        : MAX_TODO_PLAN_STAGE_CHARS + 1
    ]
    summary["plan_stage"] = plan_stage if plan_stage in TODO_PLAN_STAGES else ""
    # The bindings a `set` dropped (`todo_store.dropped_bindings`), projected in
    # a known kind's shape with a stamp and only when there are any, so a plan
    # that never dropped one projects exactly as before. The stop criterion
    # reads them; nothing renders them.
    raw_dropped = record.get("dropped_bindings")
    dropped: list[dict[str, str]] = []
    for entry in raw_dropped[-MAX_TODO_DROPPED_BINDINGS:] if isinstance(raw_dropped, list) else []:
        checked = valid_evidence(entry)
        stamp = entry.get("dropped_at") if checked else None
        if checked and isinstance(stamp, str) and stamp:
            dropped.append({**checked, "dropped_at": strip_control_characters(stamp)[:40]})
    if dropped:
        summary["dropped_bindings"] = dropped
    # Ownership, stated as a fact about WHICH RECORD this is rather than as a
    # verdict about whether to show it. `status` cannot answer it: the
    # identity rule behind `established` reads an unanswerable case as
    # BELONGING, deliberately and correctly, because a checklist must never
    # be hidden from the session that owns it on missing evidence
    # (`_todo_belongs_to_another_session`). A consumer that stops a person's
    # turn needs the opposite default, so it gets the raw fact and picks its
    # own direction.
    #
    # This is `_own_todo_record`'s answer and not a re-derivation, which
    # matters for one case a session-id comparison gets wrong: the reference
    # a caller holds is not always the key a record is written under -- a
    # created TUI carries the gateway TRANSPORT id while records are keyed on
    # the durable session key. `_reading_session` translates that above,
    # BEFORE this is decided, so a consumer comparing its own raw id against
    # a stored `session_ref` would refuse a record the session really does
    # own. Hence a boolean decided here, not an id exported for others to
    # compare.
    summary["own_record"] = own_record
    # The deferral verdict is decided here, once, for the same reason `stall`
    # is: the TUI panel, the text HUD line, the per-turn reminder, the turn-end
    # directive and `omh runtime todo show` all read one projection, and a
    # second copy of the digest comparison would let two of them disagree about
    # whether the same plan is deferred. The projected field is the LIVE
    # reason and nothing else -- a deferral whose digest no longer matches the
    # items is indistinguishable from no deferral, which is exactly what
    # lapsing means.
    summary["deferred_reason"] = _live_deferred_reason(record, items)
    phases: list[str] = []
    item_phases: list[str] = []
    inherited_phase = ""
    for item in items:
        name = item.get("phase", "")
        if name:
            inherited_phase = name
        elif int(item.get("depth", 0) or 0) == 0:
            inherited_phase = ""
        if name and name not in phases:
            phases.append(name)
        item_phases.append(inherited_phase)
    counts = {
        "total": len(items),
        "done": sum(1 for item in items if item["state"] == "done"),
        "active": sum(1 for item in items if item["state"] == "active"),
        "pending": sum(1 for item in items if item["state"] == "pending"),
        # Derived, never declared: a phase nobody did is already
        # distinguishable in the record as `done` carrying a reason, so this
        # reads the two fields the item already has rather than asking for a
        # fourth state. It is a SUBSET of `done` and deliberately not
        # subtracted from it -- `done` answers "is this item still open",
        # which is what `open_plan_position` and the plan's stop criterion
        # need, and an item that will never be worked is closed. This answers
        # the different question a finished plan is read for: how much of it
        # was work. The display is the one place the two are told apart.
        "skipped": sum(
            1
            for item in items
            if item["state"] == "done" and item.get("blocked_reason")
        ),
        "phases": len(phases),
    }
    summary["counts"] = counts
    age = _seconds_since(summary["updated_at"])
    if age is None or age > TODO_STALE_SECONDS:
        summary["status"] = "stale"
        return summary
    if not own_record and _todo_belongs_to_another_session(
        record, summary["updated_at"], session_id, session
    ):
        summary["status"] = "stale"
        return summary
    if counts["done"] == counts["total"]:
        # A finished plan is a receipt, not ambient chrome. It lingers briefly
        # so the session that finished it sees the ✓, then leaves -- without
        # this, a plan completed in one session greeted every NEW session as a
        # "Plan ... 3/3" box for a full day, reading as state the new session
        # never created (observed on a fresh boot the morning after a QA run).
        if age > ALL_DONE_TODO_LINGER_SECONDS:
            summary["status"] = "absent"
            return summary
        summary["status"] = "all_done"
        return summary
    summary["status"] = "established"
    # A phase-structured plan shows the CURRENT phase only: its name as a
    # header and its items as the checklist. The current phase is where work
    # is — the first phase holding an active item, else the first with
    # remaining work. Unphased plans keep the flat collapse.
    display_pool = items
    if phases:
        current_phase = next(
            (phase for item, phase in zip(items, item_phases, strict=True) if item["state"] == "active"),
            None,
        )
        if current_phase is None:
            current_phase = next(
                (phase for item, phase in zip(items, item_phases, strict=True) if item["state"] == "pending"),
                phases[-1],
            )
        summary["display_phase"] = current_phase
        display_pool = [
            item for item, phase in zip(items, item_phases, strict=True) if phase == current_phase
        ]
    summary["display_items"] = _collapse_todo_items(display_pool)
    # "+N more" counts hidden remaining work only (later phases included);
    # hidden done items are already summarized by the header's done/total.
    shown_remaining = sum(1 for item in summary["display_items"] if item["state"] != "done")
    summary["more_count"] = counts["active"] + counts["pending"] - shown_remaining
    # The reader computes the stall age, not the widget: applySnapshot skips
    # updateWidget on a byte-identical payload, so a Date.now()-in-render
    # computation on an idle (unchanging) snapshot never re-runs and sticks
    # at whatever second it first rendered. `age` is already wall-clock-fresh
    # on every read_omh_hud call, so shipping it as a field keeps the number
    # honest; VOLATILE_KEYS carries it forward on the metrics repaint cadence.
    summary["updated_age_seconds"] = age
    # The finding the age was already enough to support and nobody stated:
    # computed once here, so the TUI panel, the text HUD line, the per-turn
    # reminder and `omh runtime todo show` all read one verdict instead of
    # each re-deriving it (only the TUI ever did). The block carries no
    # elapsed number of its own -- `updated_age_seconds` above is the one
    # figure, and it is the one VOLATILE_KEYS already throttles, so the
    # status flip stays structural and repaints promptly while the seconds
    # keep ticking on the metrics cadence.
    summary["stall"] = _todo_stall(
        activity if activity is not None else tool_call_activity(str(home)), age
    )
    return summary


def _live_deferred_reason(record: dict[str, Any], items: list[dict[str, Any]]) -> str:
    """The plan-level deferral, projected only while it still describes ``items``.

    Three ways to be absent, and each of them is the same answer on purpose:
    no reason recorded, a reason that is not a string (a hand-written record
    can carry anything, and a number is not a declaration), or a digest that no
    longer matches the item list. The third is the lapse: the person's
    redirection was recorded against a plan that has since moved, so it is over
    and the plan asks to advance again with nobody having cleared anything.

    A record carrying a reason but no digest -- impossible from `todo_store`,
    possible by hand -- lapses immediately for the same reason. Malformed data
    fails toward the plan continuing, never toward a silent stop.
    """
    reason = record.get("deferred_reason", "")
    if not isinstance(reason, str):
        return ""
    reason = strip_control_characters(reason)[:MAX_TODO_DEFERRED_REASON_CHARS]
    if not reason:
        return ""
    digest = record.get("deferred_items_digest", "")
    if not isinstance(digest, str) or digest != todo_items_digest(items):
        return ""
    return reason


def _own_todo_record(
    home: Path, session_id: str, *, hermes: Path | None = None
) -> tuple[dict[str, Any], bool]:
    """The per-session record for ``session_id`` (or an earlier compacted segment of it), and whether it is one."""
    if not session_id:
        return {}, False
    primary = todo_path(home, session_id)
    record = _read_hud_json(primary, root=home)
    if record.get("schema_version") == TODO_SCHEMA_VERSION:
        return record, True
    if hermes is None or not primary.parent.is_dir():
        return record, False
    best: dict[str, Any] | None = None
    best_age: float | None = None
    for other in graph_segments(hermes, session_id)[1:]:
        candidate = _read_hud_json(todo_path(home, other), root=home)
        if candidate.get("schema_version") != TODO_SCHEMA_VERSION:
            continue
        age = _seconds_since(strip_control_characters(candidate.get("updated_at", ""))[:40])
        if best is None or (age is not None and (best_age is None or age < best_age)):
            best = candidate
            best_age = age
    if best is not None:
        return best, True
    return record, False


def _reading_session(
    hermes: Path | None, session_ref: str, *, mru_allowed: bool = True
) -> tuple[str, dict[str, Any] | None]:
    """The session a todo read is for: its id, and its live TUI row if any.

    An explicit ``session_ref`` is the reader's own identity -- the widget
    reads it off the host's active-session file, the plugin tool and the
    pre-LLM hook off the session that invoked them -- and is trusted as-is,
    whether or not state.db lists it as a TUI session (a Slack or Discord
    gateway session is a valid reader with no TUI row). Without one, the
    most recently active live TUI row answers, as before, and a host that
    cannot say returns no identity at all.

    One reference the host writes is in the wrong vocabulary to match
    anything: on ``session.create`` the active-session file carries the
    gateway TRANSPORT id, while rows and records are keyed on the durable
    session key, so a created (rather than resumed) TUI names a session no
    surface here knows. The host's own lease registry pairs the two, so a
    reference that matches no row is offered to it before being taken at face
    value -- a translation of the reader's identity, never a guess at who
    else might be reading. Unpaired references stay exactly as given.
    """
    reference = strip_control_characters(session_ref)[:MAX_TODO_SESSION_REF_CHARS]
    rows = live_tui_session_rows(str(hermes)) if hermes is not None else []
    if not reference and not mru_allowed:
        # The caller HAS an identity mechanism and it produced nothing -- an
        # active-session file the host has not written yet, or one whose shape
        # was rejected. That is a different condition from a caller that has
        # no mechanism at all, and only the second one may fall back to the
        # most recently active TUI. Collapsing them is what let a freshly
        # opened TUI render the plan of the session next to it.
        return "", None
    if reference:
        row = next((row for row in rows if str(row.get("id") or "") == reference), None)
        if row is None and hermes is not None:
            durable = tui_session_durable_id(str(hermes), reference)
            if durable:
                return durable, next(
                    (row for row in rows if str(row.get("id") or "") == durable), None
                )
        return reference, row
    session = rows[0] if rows else None
    if session is None:
        return "", None
    session_id = str(session.get("id") or "")
    activity = session.get("activity")
    if not session_id or not isinstance(activity, (int, float)) or (
        _utc_epoch_now() - float(activity) > LIVE_TUI_SESSION_FRESH_SECONDS
    ):
        return "", None
    return session_id, session


def _todo_belongs_to_another_session(
    record: dict[str, Any],
    updated_at: str,
    session_id: str,
    session: dict[str, Any] | None,
) -> bool:
    """Whether a home-wide plan was declared by a session other than the reader.

    The home-wide ``todo.json`` says nothing about who declared it, and
    wall-clock age alone cannot answer: an INCOMPLETE plan written hours ago
    is inside every age bound and so greeted every new session with a
    checklist it never created (a 4/7 plan from one session observed
    rendering in a fresh one the next day).

    A stamped record answers by identity. An unstamped legacy or CLI record
    answers by write time against the reader's own TUI row -- a plan written
    before the session started belongs to an earlier one.

    Unanswerable reads to False on purpose: no reader identity, or an
    unstamped record with no row to date it against, keeps the age-only
    gates. A legitimately current plan must never be hidden on missing
    evidence.
    """
    if not session_id:
        return False
    reference = strip_control_characters(record.get("session_ref", ""))[:MAX_TODO_SESSION_REF_CHARS]
    if reference:
        return reference != session_id
    if session is None:
        return False
    started_at = session.get("started_at")
    written_at = _epoch_seconds(updated_at)
    if not isinstance(started_at, (int, float)) or written_at is None:
        return False
    return written_at < float(started_at)


def _collapse_todo_items(items: list[dict[str, str]]) -> list[dict[str, str]]:
    """Latest done, then active, then upcoming pending — capped for the HUD."""
    done_items = [item for item in items if item["state"] == "done"]
    shown = done_items[-1:]
    shown += [item for item in items if item["state"] == "active"]
    shown += [item for item in items if item["state"] == "pending"]
    return shown[:TODO_DISPLAY_ITEM_LIMIT]


def _hud_todo_lines(todo: dict[str, Any], *, preset: str = "focused") -> list[str]:
    status = str(todo.get("status", "absent"))
    if status not in DECLARED_TODO_STATUSES:
        return []
    counts = todo.get("counts", {})
    title = str(todo.get("title", ""))
    label = f"Todo · {title}" if title else "Todo"
    if status == "all_done":
        # The one line a finished plan leaves, so it is the one line that has
        # to hold the whole story. The item rows are gone by here, and with
        # them every recorded reason -- which is exactly when a person looks
        # to see what the run actually did. `done/total` alone would answer
        # "10/10" for a story that worked six phases and skipped four, which
        # is a claim about work the record does not carry. So the numerator
        # is the phases that were worked and the skipped ones are named
        # beside it. A plan with no skips renders the identical line it
        # rendered before this clause existed: the subtraction is zero and
        # the clause is absent.
        return [f"{label} ✓ {_todo_worked_count(counts)}/{counts.get('total', 0)}"
                f"{_todo_skipped_clause(counts)}"]
    # The running header keeps `done` as its numerator -- see
    # `_todo_worked_count` -- and carries the same clause, so the skipped
    # count is visible from the first skip rather than appearing only once
    # the plan finishes and its rows are gone.
    header = (
        f"{label}   {counts.get('done', 0)}/{counts.get('total', 0)}"
        f"{_todo_skipped_clause(counts)}"
    )
    if preset == "minimal":
        return [header]
    full = preset == "full"
    shown = todo.get("items", []) if full else todo.get("display_items", [])
    marker = {"done": "[✓]", "active": "[•]", "pending": "[ ]"}
    # The stall finding rides the item it is about. Silent unless the reader
    # actually observed it -- an unanswerable host, a live tool call, or a
    # checklist that moved recently all render exactly as they did before.
    unchanged = todo_unchanged_text(todo)

    def item_line(item: dict[str, Any], indent: str) -> str:
        line = f"{indent}{marker[item['state']]} {item['text']}"
        # The recorded reason rides its own item, ahead of the stall hint:
        # when both are on the same row the reason is what explains the
        # unchanged age. Without it the row reads the same as one that has
        # simply stopped (#1553). It is rendered wherever the field is, not
        # on a chosen state -- the field is per item and is not a fourth item
        # state, so the row that carries one says so whatever its state. The
        # wording states what the plan recorded and nothing more: the
        # payload's `evidence_boundary` already says todo items are plan
        # declarations, not execution evidence, and a recorded reason is one
        # of those declarations, never an observation that something is
        # blocking.
        #
        # The verb the clause opens with is the item's own state, and that is
        # the smallest reading of the state the row already draws rather than
        # a guess at what the reason means. An OPEN item recording a reason
        # is not proceeding, so it is waiting; a DONE item recording one is
        # closed and nobody is waiting on it, which is what a skipped phase
        # is. Before the story template, `done` carrying a reason was a
        # corner nobody wrote on purpose and "waiting" beside a ✓ was merely
        # odd; it is now the sanctioned way to drop a phase, so the row would
        # read as a bug on the main path.
        reason = todo_blocked_reason_display(item)
        if reason:
            line = f"{line} ({_todo_reason_verb(item)}: {reason})"
        return f"{line} (unchanged {unchanged})" if unchanged and item["state"] == "active" else line

    lines = [header]
    if full:
        # Full preset walks every phase in declaration order with headers;
        # subtasks (depth 1..3) indent beneath their parent.
        last_phase = None
        for item in shown:
            phase = item.get("phase", "")
            depth = int(item.get("depth", 0) or 0)
            if phase and phase != last_phase:
                lines.append(phase)
                last_phase = phase
            elif not phase and depth == 0:
                last_phase = ""
            indent_depth = depth + (1 if last_phase else 0)
            lines.append(item_line(item, "  " * indent_depth))
    else:
        display_phase = str(todo.get("display_phase", ""))
        if display_phase:
            lines.append(display_phase)
        base_depth = 1 if display_phase else 0
        lines.extend(
            item_line(item, "  " * (base_depth + int(item.get("depth", 0) or 0)))
            for item in shown
        )
    more = 0 if full else int(todo.get("more_count", 0) or 0)
    if more > 0:
        lines[-1] = f"{lines[-1]}   +{more} more"
    return lines


def _token_summary(metadata: dict[str, Any]) -> dict[str, Any]:
    values = {
        key: value
        for key, value in (
            ("tokens_remaining", _optional_number(metadata.get("tokens_remaining"))),
            ("token_budget", _optional_number(metadata.get("token_budget"))),
            ("input_tokens", _optional_number(metadata.get("input_tokens"))),
            ("output_tokens", _optional_number(metadata.get("output_tokens"))),
            ("context_remaining_percent", _optional_number(metadata.get("context_remaining_percent"))),
        )
        if value is not None
    }
    if not values:
        return {
            "status": "unobserved",
            "summary": "unobserved",
            "values": {},
        }
    summary = _token_display(values)
    return {
        "status": "observed_from_host_metadata",
        "summary": summary,
        "values": values,
    }


def _token_display(values: dict[str, int | float]) -> str:
    remaining = values.get("tokens_remaining")
    budget = values.get("token_budget")
    percent = _token_percent(values)
    if percent is not None:
        return f"{_format_percent(percent)}%"
    if remaining is not None and budget is not None:
        return f"{remaining}/{budget}"
    if remaining is not None:
        return f"remaining={remaining}"
    parts = []
    if values.get("input_tokens") is not None:
        parts.append(f"in={values['input_tokens']}")
    if values.get("output_tokens") is not None:
        parts.append(f"out={values['output_tokens']}")
    return ",".join(parts) if parts else "observed"


def _token_percent(values: dict[str, int | float]) -> float | None:
    supplied = values.get("context_remaining_percent")
    if supplied is not None:
        return float(supplied)
    remaining = values.get("tokens_remaining")
    budget = values.get("token_budget")
    if remaining is None or budget is None or float(budget) <= 0:
        return None
    return float(remaining) / float(budget) * 100


def _format_percent(value: float) -> str:
    rounded = round(value, 1)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:.1f}"


def _hud_segments(payload: dict[str, Any], *, preset: str) -> list[str]:
    version = str(payload.get("version", "unknown"))
    plugin = payload.get("plugin", {})
    topology = payload.get("target_topology", {})
    executor = payload.get("executor", {})
    runtime = payload.get("runtime", {})
    base = [f"[omh] v{version}"]
    # Before anything else the line carries, and in every preset. A session
    # repeating itself is the one fact on this line that is worth reading
    # more than the version is, and `minimal` is the preset a person watches
    # during a long run -- the run where a loop is what they need to see.
    repeat_segment = _repeat_segment(payload.get("repeat", {}))
    if repeat_segment:
        base.append(repeat_segment)
    if preset == "minimal":
        return [*base, _activity_label(runtime)]
    focused = [*base, f"plugin:{_plugin_display_status(plugin)}"]
    topology_label = _topology_label(topology)
    if topology_label != "unknown":
        focused.append(f"target:{topology_label}")
    focused.append(_coding_agent_segment(runtime, executor))
    cache_segment = _cache_segment(payload.get("cache"))
    if cache_segment:
        focused.append(cache_segment)
    evidence_state = str(runtime.get("evidence_state", "unknown") or "unknown")
    if preset == "full" and evidence_state not in {"idle", "unknown"}:
        focused.append(f"evidence:{_evidence_display_status(evidence_state)}")
    achievements = payload.get("achievements", {})
    if preset == "full" and isinstance(achievements, dict) and achievements.get("observed"):
        total = achievements.get("total_count")
        # An unobserved total gets no denominator rather than a made-up 0.
        focused.append(f"ach:{achievements.get('unlocked_count')}" + (f"/{total}" if total is not None else ""))
    return focused


def _cache_segment(cache: Any) -> str:
    """`cache:NN%`, the main sessions' 24h prompt-cache read share, or "" when the payload has none."""
    share = cache.get("read_share") if isinstance(cache, dict) else None
    if isinstance(share, bool) or not isinstance(share, (int, float)):
        return ""
    return f"cache:{round(share * 100)}%"


REPEAT_STAGE_LABELS = {
    # The guard's own stage names rendered as what has happened, not as the
    # internal word. `watching` is the guard having noticed and not yet
    # acted, so it adds nothing to the count and is absent here.
    "blocking": " blocked",
    "approval": " approval",
}


def repeat_stage_label(repeat: dict[str, Any]) -> str:
    """The stage suffix a surface may append, or "" when none is earned.

    The stage is reached one call before the guard uses it: the gate reads
    the history BEFORE appending the call it is deciding, so a session
    eight calls into a repeat is already at `blocking` while nothing has
    been refused yet. That is right for the gate, which is deciding the
    ninth call, and wrong for a person reading a line that says `blocked`
    about a call that ran. So the suffix waits for the interception count
    -- the number of calls this guard actually refused -- and until then
    the row is a count and nothing more.

    `approval` needs no such condition: reaching it requires four ignored
    blocks, so the count is never zero there.
    """
    if _safe_int(repeat.get("intercepted"), 0) < 1:
        return ""
    return REPEAT_STAGE_LABELS.get(str(repeat.get("stage", "")), "")


def _repeat_segment(repeat: dict[str, Any]) -> str:
    """`repeat xN` for the status line, or "" when nothing is repeating.

    Reads only the projection's own numbers. It never reaches for a tool
    name or an argument -- the reader was not given either (#1687), which
    is what makes "no argument text in the HUD payload" a property of the
    payload rather than a promise about this function.

    A cycle names its length, because "the same call twelve times" and
    "this pair of calls six times over" are different things to look at
    and the count alone cannot tell them apart.
    """
    if not isinstance(repeat, dict) or repeat.get("status") != "observed":
        return ""
    count = _safe_int(repeat.get("consecutive"), 0)
    if count < 2:
        return ""
    period = _safe_int(repeat.get("period"), 1)
    cycle = f" cycle-of-{period}" if period > 1 else ""
    return f"repeat x{count}{cycle}{repeat_stage_label(repeat)}"


def _plugin_display_status(plugin: dict[str, Any]) -> str:
    status = str(plugin.get("status", "unknown") or "unknown")
    labels = {
        "missing": "not-installed",
        "stale": "update-needed",
    }
    return labels.get(status, status)


def _evidence_display_status(state: str) -> str:
    labels = {
        "prepared_not_observed": "prepared",
        "dispatch_observed": "dispatched",
        "execution_observed": "executed",
        "verification_observed": "verified",
        "review_observed": "reviewed",
        "ci_observed": "ci-pass",
        "merge_observed": "merged",
    }
    return labels.get(state, state.replace("_", "-"))


def _coding_agent_segment(runtime: dict[str, Any], executor: dict[str, Any]) -> str:
    # Three-state model (see docs/INSTALLATION.md "Status model: no-run,
    # prepared-handoff, observed-run"):
    #   1. no-run, no preference -> executor-neutral "not-selected" (no
    #      executor name; nothing to imply is idle).
    #   2. no-run, real preference recorded at setup -> the preference is
    #      shown, labeled by its idle state, because it is a genuine user
    #      choice rather than a placeholder.
    #   3. a run exists with an executor_target -> a prepared handoff or
    #      observed runtime fact, shown with its actual phase.
    executor_target = str(runtime.get("executor_target", "") or "").strip()
    if executor_target:
        return f"coding-agent:{_coding_agent_state(runtime)}({_coding_agent_label(executor_target)})"
    preference = str(executor.get("default", "") or "").strip()
    if preference and preference != "choose":
        return f"coding-agent:idle({_coding_agent_label(preference)})"
    return "coding-agent:not-selected"


def _coding_agent_label(value: Any) -> str:
    normalized = str(value or "").strip()
    labels = {
        "generic": "prompt",
        "hermes": "hermes",
        "codex": "codex",
        "claude-code": "claude-code",
        "omx-runtime": "omx-runtime",
        "pi-family-runtime": "pi-family-runtime",
        "omc-runtime": "omc-runtime",
    }
    return labels.get(normalized, normalized)


def _activity_label(runtime: dict[str, Any]) -> str:
    workflow = str(runtime.get("workflow", "idle"))
    phase = str(runtime.get("phase", "idle"))
    return "idle" if workflow == "idle" else f"{workflow}:{phase}"


def _coding_agent_state(runtime: dict[str, Any]) -> str:
    if not str(runtime.get("latest_run_id", "")):
        return "idle"
    if not str(runtime.get("executor_target", "")).strip():
        return "idle"
    return str(runtime.get("phase", "unknown") or "unknown")


def _topology_label(topology: dict[str, Any]) -> str:
    mode = str(topology.get("mode", "unknown"))
    active = _safe_int(topology.get("active_agent_count"), 0)
    if mode == "single_agent_target":
        return "single"
    if mode == "multi_agent_targets":
        return f"multi:{active}"
    return "unknown"


def _optional_number(value: Any) -> int | float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else value
    try:
        parsed = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if parsed.is_integer():
        return int(parsed)
    return parsed


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_limit(value: Any, *, default: int, maximum: int = 20) -> int:
    return max(0, min(_safe_int(value, default), maximum))


def _group_rows_by_run_id(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        value = row.get("run_id")
        if value is None:
            continue
        run_id = str(value)
        if run_id:
            grouped.setdefault(run_id, []).append(row)
    return grouped


def read_omh_status(omh_home: str | Path | None = None, limit: int = 5) -> dict[str, Any]:
    safe_limit = _safe_limit(limit, default=5)
    home = _expand_path(omh_home) if omh_home else _default_omh_home()
    runtime_dir = home / "runtime"
    runs_dir = runtime_dir / "runs"
    state = _read_json(runtime_dir / "state.json")
    journal_dir = runtime_dir / "journal"
    # The runs are chosen first so the journal is read for their ids alone: a
    # caller projecting at most `limit` runs never needs another run's rows,
    # and a journal that grows with every run made this parse all of them on
    # every call (`_read_jsonl_for_runs`).
    selected: list[tuple[Path, dict[str, Any], str]] = []
    for run_json in sorted(_child_files(runs_dir, RUN_FILE), reverse=True)[:safe_limit]:
        run = _read_json(run_json)
        selected.append((run_json, run, str(run.get("run_id", run_json.parent.name))))
    wanted = {run_id for _path, _run, run_id in selected if run_id}
    journal_events_by_run = _group_rows_by_run_id(
        _read_jsonl_for_runs(journal_dir / EVENTS_FILE, wanted)
    )
    receipts_by_run = _group_rows_by_run_id(
        _read_jsonl_for_runs(journal_dir / EXTERNAL_EFFECT_RECEIPT_STORE_NAME, wanted)
    )
    runs: list[dict[str, Any]] = []
    for run_json, run, run_id in selected:
        runs.append(
            _summarize_run(
                run_json.parent,
                run=run,
                journal_events=journal_events_by_run.get(run_id, []),
                external_effect_receipts=receipts_by_run.get(run_id, []),
            )
        )
    progress = _executor_progress_projection(runtime_dir, limit=max(safe_limit * 10, safe_limit))
    return {
        "schema_version": STATUS_SCHEMA_VERSION,
        "omh_home": str(home),
        "runtime_dir": str(runtime_dir),
        "journal_path": str(runtime_dir / "journal" / EVENTS_FILE),
        "runtime_state_present": bool(state),
        "latest_run_id": str(state.get("last_run_id", "")) if state else "",
        "plugin_session_end": _read_json(runtime_dir / "plugin-session-end.json"),
        # Written by `omh update` (`commands/update_change_note.py`): the last
        # update that changed skills, request routing, or this machine's model
        # chains, so "what changed?" is answered from the record, not docs.
        "last_update_change_note": _read_json(runtime_dir / "update-change-note.json"),
        "runs": runs,
        "active_executors": progress["active_executors"],
        "stale_executors": progress["stale_executors"],
        "latest_progress_events": progress["latest_progress_events"],
        "evidence_boundary": {
            "prepared_handoff": "not execution evidence",
            "execution": "requires observed delegation result",
            "verification": "requires observed wrapper verification",
            "review": "requires separate review record",
            "ci": "requires separate CI record and an external effect receipt naming the surface that ran it",
            "merge": "requires separate merge record and an external effect receipt naming the surface that merged it",
        },
        "privacy": "metadata_only",
    }


def _read_omh_hud_status(home: Path, *, limit: int) -> dict[str, Any]:
    runtime_dir = home / "runtime"
    if _contains_symlink(runtime_dir, root=home):
        return {
            "runtime_state_present": False,
            "runs": [],
            "active_executors": [],
            "stale_executors": [],
            "latest_progress_events": [],
        }
    json_reader = partial(_read_hud_json, root=runtime_dir)
    coding_reader = partial(_read_hud_coding_projection, root=runtime_dir)
    runs: list[dict[str, Any]] = []
    for run_json in _newest_hud_child_files(runtime_dir / "runs", RUN_FILE, limit=limit):
        run = json_reader(run_json)
        if run:
            runs.append(
                _summarize_run(
                    run_json.parent,
                    run=run,
                    journal_events=[],
                    external_effect_receipts=[],
                    json_reader=json_reader,
                    coding_reader=coding_reader,
                )
            )
    progress = _executor_progress_projection(
        runtime_dir,
        limit=max(limit * 10, limit),
        hud_safe=True,
    )
    return {
        "runtime_state_present": bool(json_reader(runtime_dir / "state.json")),
        "runs": runs,
        **progress,
    }


def read_omh_activity(omh_home: str | Path | None = None, limit: int = 5) -> dict[str, Any]:
    """Project only live executor state for latency-sensitive hook routing."""
    safe_limit = _safe_limit(limit, default=5)
    home = _expand_path(omh_home) if omh_home else _default_omh_home()
    runtime_dir = home / "runtime"
    progress = _executor_progress_projection(runtime_dir, limit=max(safe_limit * 10, safe_limit))
    return {
        "schema_version": STATUS_SCHEMA_VERSION,
        "omh_home": str(home),
        "runtime_dir": str(runtime_dir),
        "runs": [],
        "active_executors": progress["active_executors"],
        "stale_executors": progress["stale_executors"],
        "latest_progress_events": progress["latest_progress_events"],
    }


def _executor_progress_projection(
    runtime_dir: Path,
    *,
    limit: int,
    hud_safe: bool = False,
) -> dict[str, Any]:
    bindings = _progress_bindings(runtime_dir, limit=limit, hud_safe=hud_safe)
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in bindings:
        binding = item["binding"]
        binding = dict(binding)
        binding["state"] = _projected_binding_state(runtime_dir, binding)
        if binding["state"] == "expired":
            continue
        item["binding"] = binding
        groups.setdefault(str(binding.get("correlation_root", "")), []).append(item)
    active: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    latest_events: list[dict[str, Any]] = []
    for group in groups.values():
        primary = _choose_progress_primary(group)
        event = _latest_progress_payload(group, "event")
        report = _latest_progress_payload(group, "report")
        if not event and not report:
            continue
        if event:
            latest_events.append(_compact_progress_event(event, primary["binding"]))
        row = _progress_row(primary, group, event, report)
        if primary["binding"].get("state") == "active":
            active.append(row)
        elif primary["binding"].get("state") == "stale":
            stale.append(row)
    active.sort(key=lambda item: str(item.get("latest_observed_at", "")), reverse=True)
    stale.sort(key=lambda item: str(item.get("latest_observed_at", "")), reverse=True)
    latest_events.sort(key=lambda item: str(item.get("observed_at", "")), reverse=True)
    return {
        "active_executors": active[:limit],
        "stale_executors": stale[:limit],
        "latest_progress_events": latest_events[:limit],
    }


def _progress_bindings(
    runtime_dir: Path,
    *,
    limit: int,
    hud_safe: bool = False,
) -> list[dict[str, Any]]:
    candidates: list[tuple[str, dict[str, Any] | None, Path, str]] = []  # (updated_at, binding read now, path, type)
    roots = (
        (runtime_dir / "runs", "run"),
        (runtime_dir / "wrapper_sessions", "wrapper_session"),
    )
    child_files = _hud_child_files if hud_safe else _child_files
    json_reader = (
        partial(_read_hud_json, root=runtime_dir)
        if hud_safe
        else _read_json
    )
    jsonl_reader = (
        partial(_read_hud_jsonl, root=runtime_dir)
        if hud_safe
        else _read_jsonl
    )
    # A binding, event, or report an older release wrote reads on today's lane.
    raw_json_reader, raw_jsonl_reader = json_reader, jsonl_reader

    def json_reader(path: Path) -> Any:
        return canonical_progress_record(raw_json_reader(path))

    def jsonl_reader(path: Path) -> list[Any]:
        return [canonical_progress_record(row) for row in raw_jsonl_reader(path)]

    seen: dict[Path, tuple[tuple[int, int, int, int], str | None]] = {}
    held_bindings, held_items = _progress_read_cache.get(runtime_dir, ({}, {})) if not hud_safe else ({}, {})
    seen_bindings: dict[Path, tuple[_FileIdentity, str | None, dict[str, Any] | None]] = {}
    seen_items: dict[Path, tuple[tuple[_FileIdentity | None, ...], dict[str, Any]]] = {}
    for root, target_type in roots:
        for binding_path in sorted(child_files(root, "executor_progress", EXECUTOR_PROGRESS_BINDING_FILE), reverse=True):
            if hud_safe:
                order, binding = _hud_binding_order(binding_path, target_type, json_reader, seen)
                if order is None:
                    continue
            else:
                order, binding = _plain_binding_order(binding_path, target_type, json_reader, held_bindings, seen_bindings)
                if order is None:
                    continue
            candidates.append((order, binding, binding_path, target_type))
    if hud_safe:
        _hud_binding_orders.clear()
        _hud_binding_orders.update(seen)
    # The order and the cut depend on the binding alone, so the event and
    # report logs -- the bulk of this read -- are opened only for the bindings
    # that survive the cut (#2030).
    candidates.sort(key=lambda candidate: candidate[0], reverse=True)
    items: list[dict[str, Any]] = []
    for _order, read, binding_path, target_type in candidates[:limit]:
        binding = read if read is not None else json_reader(binding_path)
        if read is None and not _valid_progress_binding(binding, target_type):
            continue  # its file changed after it was stat'ed
        progress_dir = binding_path.parent
        key: tuple[_FileIdentity | None, ...] | None = None
        if not hud_safe and binding_path in seen_bindings:
            key = (
                seen_bindings[binding_path][0],
                _file_identity(progress_dir / EVENTS_FILE),
                _file_identity(progress_dir / EXECUTOR_PROGRESS_REPORTS_FILE),
            )
            held_item = held_items.get(progress_dir)
            if held_item is not None and held_item[0] == key:
                seen_items[progress_dir] = held_item
                # A copy: the projection replaces the item's `binding` with its own projected copy.
                items.append(dict(held_item[1]))
                continue
        binding_id = str(binding.get("binding_id", ""))
        instance_id = str(binding.get("instance_id", ""))
        if hud_safe:
            events = jsonl_reader(progress_dir / EVENTS_FILE)
            reports = jsonl_reader(progress_dir / EXECUTOR_PROGRESS_REPORTS_FILE)
            matching_events = [event for event in events if _valid_progress_event(event, binding_id, instance_id)]
            matching_reports = [report for report in reports if _valid_progress_report(report, binding_id, instance_id)]
            latest_event = matching_events[-1] if matching_events else {}
            latest_report = matching_reports[-1] if matching_reports else {}
        else:
            # The projection keeps one row per log, so it reads back to that row
            # instead of parsing both files whole (`_last_valid_jsonl_row`). The
            # HUD reader stays on `_read_hud_text`, whose byte cap already bounds
            # its parse.
            latest_event = _last_valid_jsonl_row(
                progress_dir / EVENTS_FILE,
                _valid_progress_event,
                binding_id,
                instance_id,
                canonical=canonical_progress_record,
            )
            latest_report = _last_valid_jsonl_row(
                progress_dir / EXECUTOR_PROGRESS_REPORTS_FILE,
                _valid_progress_report,
                binding_id,
                instance_id,
                canonical=canonical_progress_record,
            )
        item = {
            "binding": binding,
            "latest_event": latest_event,
            "latest_report": latest_report,
        }
        if key is not None:
            seen_items[progress_dir] = (key, item)
            item = dict(item)
        items.append(item)
    if not hud_safe:
        _progress_read_cache.pop(runtime_dir, None)
        _progress_read_cache[runtime_dir] = (seen_bindings, seen_items)
        while len(_progress_read_cache) > _PROGRESS_READ_CACHE_DIRS:
            del _progress_read_cache[next(iter(_progress_read_cache))]
    return items


def _file_identity(path: Path) -> _FileIdentity | None:
    """A file's (inode, mtime, ctime, size), or None when it cannot be stat'ed (a missing log reads as empty)."""
    try:
        status = os.stat(path)
    except OSError:
        return None
    return (status.st_ino, status.st_mtime_ns, status.st_ctime_ns, status.st_size)


def _plain_binding_order(
    path: Path,
    target_type: str,
    json_reader: Callable[[Path], dict[str, Any]],
    held: dict[Path, tuple[_FileIdentity, str | None, dict[str, Any] | None]],
    seen: dict[Path, tuple[_FileIdentity, str | None, dict[str, Any] | None]],
) -> tuple[str | None, dict[str, Any] | None]:
    """The binding file's `updated_at` and validated binding, both None when it holds no valid binding.

    `_hud_binding_order`'s counterpart for the non-HUD readers: while the file is the one the last read of this
    runtime directory saw (`held`), the answer comes from there and the file is not opened. A file that cannot be
    stat'ed is read as before and not remembered.
    """
    identity = _file_identity(path)
    entry = held.get(path)
    if identity is not None and entry is not None and entry[0] == identity:
        seen[path] = entry
        return entry[1], entry[2]
    binding = json_reader(path)
    if not _valid_progress_binding(binding, target_type):
        if identity is not None:
            seen[path] = (identity, None, None)
        return None, None
    order = str(binding.get("updated_at", ""))
    if identity is not None:
        seen[path] = (identity, order, binding)
    return order, binding


def _hud_binding_order(
    path: Path,
    target_type: str,
    json_reader: Callable[[Path], dict[str, Any]],
    seen: dict[Path, tuple[tuple[int, int, int, int], str | None]],
) -> tuple[str | None, dict[str, Any] | None]:
    """The binding file's `updated_at` (None when it holds no valid binding), and the binding when it was read now.

    While the file is the one the last read saw (`_hud_binding_orders`), its
    order comes from there and it is not opened. What this read learned goes
    into `seen`.
    """
    try:
        status = os.stat(path)
    except OSError:
        return None, None
    identity = (status.st_ino, status.st_mtime_ns, status.st_ctime_ns, status.st_size)
    held = _hud_binding_orders.get(path)
    if held is not None and held[0] == identity:
        seen[path] = held
        return held[1], None
    binding = json_reader(path)
    order = str(binding.get("updated_at", "")) if _valid_progress_binding(binding, target_type) else None
    seen[path] = (identity, order)
    return order, binding if order is not None else None


def _projected_binding_state(runtime_dir: Path, binding: dict[str, Any]) -> str:
    target_type = str(binding.get("target_type", ""))
    target_id = str(binding.get("target_id", ""))
    if _target_has_terminal_result(runtime_dir, target_type, target_id):
        return "closed"
    if str(binding.get("state", "")) == "closed":
        return "closed"
    age = _seconds_since(str(binding.get("last_observed_at") or binding.get("updated_at") or ""))
    if age is None:
        return "stale"
    expiry = _safe_int(binding.get("expiry_seconds"), 86400)
    freshness = _safe_int(binding.get("freshness_seconds"), 900)
    if age > expiry:
        return "expired"
    if age > freshness:
        return "stale"
    return "active"


def _target_has_terminal_result(runtime_dir: Path, target_type: str, target_id: str) -> bool:
    """Whether the run or wrapper session behind a binding has already ended.

    Asks whether the record is OBSERVED and carries any result, rather than
    matching the result against a list of the ones this bundle happens to know.
    A bundle is copied onto a machine and updated separately from the writer, so
    it will meet result words added after it shipped; matching a list made every
    such word read as "not terminal", which projects a target that stopped as
    one still running. Unobserved results (`not_observed`, `not_available`)
    cannot reach an observed record, so the observed flag is the whole test, and
    a result this bundle cannot name degrades to terminal-with-unknown-kind.
    """
    if (
        not target_id
        or target_id in {".", ".."}
        or "/" in target_id
        or "\\" in target_id
        or "\x00" in target_id
    ):
        return False
    if target_type == "run":
        delegation = _read_json(runtime_dir / "runs" / target_id / DELEGATION_FILE)
        return bool(delegation.get("observed")) and bool(str(delegation.get("result", "")).strip())
    if target_type == "wrapper_session":
        record = _read_json(runtime_dir / "wrapper_sessions" / target_id / EXECUTOR_SESSION_FILE)
        return bool(record.get("result_observed")) and bool(str(record.get("result", "")).strip())
    return False


def _choose_progress_primary(group: list[dict[str, Any]]) -> dict[str, Any]:
    def sort_key(item: dict[str, Any]) -> tuple[int, str]:
        binding = item["binding"]
        target_type = str(binding.get("target_type", ""))
        state = str(binding.get("state", ""))
        precedence = {
            ("wrapper_session", "active"): 5,
            ("run", "active"): 4,
            ("wrapper_session", "stale"): 3,
            ("run", "stale"): 2,
        }.get((target_type, state), 1)
        return precedence, str(binding.get("updated_at", ""))

    return sorted(group, key=sort_key, reverse=True)[0]


def _latest_progress_payload(group: list[dict[str, Any]], key: str) -> dict[str, Any]:
    payload_key = f"latest_{key}"
    timestamp_key = "observed_at" if key == "event" else "reported_at"
    payloads = [item[payload_key] for item in group if isinstance(item.get(payload_key), dict) and item[payload_key]]
    payloads.sort(key=lambda item: str(item.get(timestamp_key, "")), reverse=True)
    return payloads[0] if payloads else {}


def _progress_row(primary: dict[str, Any], group: list[dict[str, Any]], event: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    binding = primary["binding"]
    linked = [
        {
            "binding_id": item["binding"].get("binding_id", ""),
            "instance_id": item["binding"].get("instance_id", ""),
            "target_type": item["binding"].get("target_type", ""),
            "target_id": item["binding"].get("target_id", ""),
            "correlation_root": item["binding"].get("correlation_root", ""),
            "state": item["binding"].get("state", ""),
        }
        for item in group
        if item["binding"].get("binding_id") != binding.get("binding_id")
    ]
    row = {
        "primary_binding_id": binding.get("binding_id", ""),
        "primary_instance_id": binding.get("instance_id", ""),
        "binding_id": binding.get("binding_id", ""),
        "instance_id": binding.get("instance_id", ""),
        "target_type": binding.get("target_type", ""),
        "target_id": binding.get("target_id", ""),
        "executor": binding.get("executor_profile", ""),
        "executor_profile": binding.get("executor_profile", ""),
        "correlation_root": binding.get("correlation_root", ""),
        "state": binding.get("state", ""),
        "latest_event": _compact_progress_event(event, binding) if event else {},
        "latest_report": _compact_progress_report(report) if report else {},
        "latest_observed_at": str(event.get("observed_at") or binding.get("last_observed_at") or binding.get("updated_at") or ""),
        "linked_bindings": linked,
        "claim_boundary": binding.get("claim_boundary", ""),
    }
    # Who opened the binding, projected from `delivery.source` -- mirrors
    # `_project_binding_row` in `src/coding/executor_progress.py`. Without
    # this, `_hud_subagent_summary` below (which keys off `row["source"]` to
    # label a fanout-dispatch unit `dispatch_lane: maestro`) never sees the
    # field: `read_omh_hud` reads through THIS mirror, not the core
    # projection, so the core-side fix alone left every real HUD row plain.
    delivery = binding.get("delivery")
    source = str(delivery.get("source", "")) if isinstance(delivery, dict) else ""
    if source:
        row["source"] = source
    signal = event.get("signal", {}) if event else {}
    if isinstance(signal, dict):
        for key in (
            "routed_model",
            "routed_reasoning_effort",
            "tokens_total",
            "elapsed_seconds",
            "category",
            "fallback_count",
            "turn_count",
            "tool_count",
            "cost_usd",
            "tokens_per_second",
            "cache_hit_percentage",
            "context_percentage",
        ):
            value = signal.get(key)
            if value not in (None, ""):
                row[key] = value
    # A fanout-dispatch unit reports process metrics (tokens/cost) only on
    # its terminal event, never its own elapsed time -- so without this, a
    # live row's `elapsed_seconds` stayed unset and the widget fell back to
    # rendering snapshot age instead of the unit's actual running time.
    # Derived here from the binding's own opened timestamp against wall-clock
    # now (`_seconds_since`, already used for staleness above), the same
    # "since observed" shape as `_elapsed_since` in status_board.py, applied
    # only when the signal did not already report a real elapsed value.
    if "elapsed_seconds" not in row:
        opened_at = str(binding.get("created_at") or row.get("latest_observed_at") or "")
        elapsed = _seconds_since(opened_at)
        if elapsed is not None and elapsed >= 0:
            row["elapsed_seconds"] = int(elapsed)
    return row


def _compact_progress_event(event: dict[str, Any], binding: dict[str, Any]) -> dict[str, Any]:
    return {
        "binding_id": event.get("binding_id") or binding.get("binding_id", ""),
        "instance_id": event.get("instance_id") or binding.get("instance_id", ""),
        "executor_profile": event.get("executor_profile") or binding.get("executor_profile", ""),
        "event_type": event.get("event_type", ""),
        "status": event.get("status", ""),
        "summary": event.get("summary", ""),
        "observed_at": event.get("observed_at", ""),
        "claim_boundary": event.get("claim_boundary", binding.get("claim_boundary", "")),
    }


def _compact_progress_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "binding_id": report.get("binding_id", ""),
        "instance_id": report.get("instance_id", ""),
        "event_type": report.get("event_type", ""),
        "status": report.get("status", ""),
        "summary": report.get("summary", ""),
        "reported_at": report.get("reported_at", ""),
        "claim_boundary": report.get("claim_boundary", ""),
    }


_EXTERNAL_PROGRESS_PROFILE_PATTERN = re.compile(r"external\.[a-z][a-z0-9-]{1,31}", re.ASCII)


def _progress_profile_allowed(profile: object) -> bool:
    """The built-in progress profiles, or one exact `external.<id>` tag (core `executor_progress.progress_profile_allowed`)."""
    value = str(profile or "")
    return value in EXECUTOR_PROGRESS_PROFILES or _EXTERNAL_PROGRESS_PROFILE_PATTERN.fullmatch(value) is not None


def _valid_progress_binding(binding: dict[str, Any], expected_target_type: str) -> bool:
    if not isinstance(binding, dict) or _has_raw_or_hidden_content(binding):
        return False
    if binding.get("schema_version") != EXECUTOR_PROGRESS_BINDING_SCHEMA_VERSION:
        return False
    target_value = binding.get("target")
    target = target_value if isinstance(target_value, dict) else {}
    target_type = str(binding.get("target_type") or target.get("type") or "")
    target_id = str(binding.get("target_id") or target.get("id") or "")
    profile = str(binding.get("executor_profile") or binding.get("executor") or "")
    if target_type != expected_target_type or target_type not in {"run", "wrapper_session"}:
        return False
    if (
        not target_id
        or target_id in {".", ".."}
        or "/" in target_id
        or "\\" in target_id
        or "\x00" in target_id
    ):
        return False
    if not _progress_profile_allowed(profile):
        return False
    if str(binding.get("binding_id", "")) != f"{target_type}:{target_id}:{profile}":
        return False
    if not str(binding.get("instance_id", "")).strip():
        return False
    if not str(binding.get("correlation_root", "")).strip():
        return False
    if str(binding.get("state", "")) not in EXECUTOR_PROGRESS_BINDING_STATES:
        return False
    return "not result" in str(binding.get("claim_boundary", ""))


def _valid_progress_event(event: dict[str, Any], binding_id: str, instance_id: str) -> bool:
    if not isinstance(event, dict) or _has_raw_or_hidden_content(event):
        return False
    if event.get("schema_version") != EXECUTOR_PROGRESS_EVENT_SCHEMA_VERSION:
        return False
    if str(event.get("binding_id", "")) != binding_id:
        return False
    if str(event.get("instance_id", "")) != instance_id:
        return False
    if str(event.get("event_type", "")) not in EXECUTOR_PROGRESS_EVENT_TYPES:
        return False
    if not _progress_profile_allowed(event.get("executor_profile", "")):
        return False
    summary = str(event.get("summary", "")).strip()
    if not summary or len(summary) > 360:
        return False
    if not str(event.get("transition_fingerprint", "")).strip():
        return False
    return "not result" in str(event.get("claim_boundary", ""))


def _valid_progress_report(report: dict[str, Any], binding_id: str, instance_id: str) -> bool:
    if not isinstance(report, dict) or _has_raw_or_hidden_content(report):
        return False
    if report.get("schema_version") != EXECUTOR_PROGRESS_REPORT_SCHEMA_VERSION:
        return False
    if str(report.get("binding_id", "")) != binding_id:
        return False
    if str(report.get("instance_id", "")) != instance_id:
        return False
    if not _progress_profile_allowed(report.get("executor_profile", "")):
        return False
    summary = str(report.get("summary", "")).strip()
    if not summary or len(summary) > 360:
        return False
    return "not result" in str(report.get("claim_boundary", ""))


def _has_raw_or_hidden_content(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).casefold() in RAW_OR_HIDDEN_KEYS:
                return True
            if _has_raw_or_hidden_content(item):
                return True
        return False
    if isinstance(value, list):
        return any(_has_raw_or_hidden_content(item) for item in value)
    if isinstance(value, str):
        return len(value) > 2000
    return False


def _epoch_seconds(value: str) -> float | None:
    """Parse an ISO-8601 stamp into POSIX seconds, comparable with state.db."""
    try:
        cleaned = value.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        parsed = strict_fromisoformat(cleaned)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _utc_epoch_now() -> float:
    return datetime.now(timezone.utc).timestamp()


def _seconds_since(value: str) -> float | None:
    parsed = _epoch_seconds(value)
    if parsed is None:
        return None
    return _utc_epoch_now() - parsed

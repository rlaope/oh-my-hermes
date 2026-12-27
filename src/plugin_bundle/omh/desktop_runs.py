"""The dag-ulw runs the Hermes Desktop DAG page lists, and one run in full, read from the local store only.

`dashboard/plugin_api.py` serves both (`/runs`, `/run`). A run is an `omh_dag/v1` record at
``<omh_home>/runtime/dag/<session key>/<run>.json`` (`dag_run`); its node states are derived here as every other
view derives them (`dag_run.derive` over the delegation ledger's children, `delegation_graph`), never stored.

A run is named to the page by its session key directory and its run id, both of which come back from a client. Each
is checked as one path component in the character set the writer uses (`delegation_ledger.ledger_key`,
`dag_run.valid_id`), the path is resolved and kept under the dag root, a link is never followed, and a record is
shown only when it names that same session key and run (`_authentic`). No host path leaves this module.

A node's handoff is read from this host only, capped and with link targets dropped as the OMH TUI shows it
(`handoff_text`); a run whose handoffs live in a Docker or SSH terminal (``handoff_root``) shows none. Pull-request
links come from the recorded text alone (a settle reason, the handoff): nothing here makes a network call or runs a
forge command.
"""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import re
import stat
import time
from typing import Any, Final

from . import dag_core, dag_workspace
from .dag_run import (
    CRITERION_STATUSES,
    DAG_DIRNAME,
    FINISHED_STATES,
    DagRefusal,
    bound_children,
    counts,
    criteria_view,
    derive,
    goal_verdict,
    node_role,
    parks_left,
    read_run,
    report_name,
    valid_id,
)
from .delegation_graph import (
    _children_for_run,
    _connect,
    _effective_run_state,
    _is_ledger_pruned,
    _segments,
    _text,
    _valid_timestamp,
)
from .delegation_ledger import ledger_key, read_ledger
from .handoff_text import HANDOFF_BYTES, inert_links
from .todo_store import _ESCAPE_SEQUENCE

# Record files looked at (by `lstat`) for one list; past this the list says `truncated`.
MAX_FILES_EXAMINED: Final = 512
# Session key directories looked into for one list.
MAX_SESSION_DIRS: Final = 256
TITLE_CHARS: Final = 48
GOAL_CHARS: Final = 240
SUMMARY_CHARS: Final = 200
MAX_LINKS: Final = 16
# What `delegation_ledger.ledger_key` writes: a slug of the session id and a 16-digit hex digest, or the digest alone.
_SESSION_KEY: Final = re.compile(r"(?:[A-Za-z0-9_-]{1,48}-)?[0-9a-f]{16}")
# Names Windows opens as a device whatever the extension; the writer cannot have stored a run under one there.
_WINDOWS_DEVICES: Final = frozenset({"con", "prn", "aux", "nul", *(f"com{n}" for n in range(1, 10)),
                                     *(f"lpt{n}" for n in range(1, 10))})
# A pull request as GitHub (and GitHub Enterprise) names it, and a GitLab merge request.
_PULL_REQUEST: Final = re.compile(
    r"(?<![\w/.-])https://[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}"
    r"/pull/[0-9]{1,9}(?![0-9])")
_MERGE_REQUEST: Final = re.compile(
    r"(?<![\w/.-])https://[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?(?:/[A-Za-z0-9_.-]{1,100}){2,8}"
    r"/-/merge_requests/[0-9]{1,9}(?![0-9])")
# C0 and C1 controls except tab and newline, and the bidi controls that reorder what a reader sees.
_DROPPED: Final = {code: None for code in (*range(0x00, 0x09), *range(0x0B, 0x20), 0x7F, *range(0x80, 0xA0),
                                           *range(0x202A, 0x202F), *range(0x2066, 0x206A))}
# A node still waiting its turn: nothing has gone out for it.
_NOT_OUT: Final = frozenset({"ready", "waiting", "held"})


def valid_session_key(value: object) -> bool:
    """One session key directory name, as the writer names it: no separator, no dot, bounded."""
    return isinstance(value, str) and _SESSION_KEY.fullmatch(value) is not None


def valid_run_id(value: object) -> bool:
    """One run id, as `dag_run.valid_id` admits it, and not a name Windows would open as a device."""
    try:
        valid_id(value, "invalid_run", "invalid")
    except DagRefusal:
        return False
    return str(value) not in _WINDOWS_DEVICES


def dag_root(omh_home: Path) -> Path:
    return Path(omh_home) / "runtime" / DAG_DIRNAME


def _confined(root: Path, *parts: str) -> Path | None:
    """``root`` joined with ``parts``, or None when the resolved path leaves the resolved root.

    The joined path is returned unresolved, so the caller's `lstat` still sees a link where one is.
    """
    path = root.joinpath(*parts)
    return path if path.resolve().is_relative_to(root.resolve()) else None


def _is_plain(path: Path, kind: int) -> bool | None:
    """Whether ``path`` is a ``kind`` (a directory or a regular file) and not a link; None when it is not there."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    except OSError:
        return False
    return not stat.S_ISLNK(mode) and stat.S_IFMT(mode) == kind


def _authentic(record: Mapping[str, Any], key: str, run: str) -> bool:
    """The record names the session key directory it was found in, and the run its file is named for."""
    session = record.get("session_id")
    return isinstance(session, str) and bool(session) and ledger_key(session) == key and record.get("run") == run


def _clean(text: str) -> str:
    """Text a child wrote, without terminal escapes or the controls that hide or reorder what is shown."""
    return _ESCAPE_SEQUENCE.sub("", text.replace("\r\n", "\n")).translate(_DROPPED)


def pull_request_links(texts: list[str]) -> list[dict[str, str]]:
    """The pull and merge request URLs written in ``texts``, first seen first, at most `MAX_LINKS`."""
    found: list[tuple[int, int, str, str]] = []
    for index, text in enumerate(texts):
        found += [(index, match.start(), match.group(0), "pull_request") for match in _PULL_REQUEST.finditer(text)]
        found += [(index, match.start(), match.group(0), "merge_request") for match in _MERGE_REQUEST.finditer(text)]
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for _index, _start, url, kind in sorted(found):
        if url not in seen and len(links) < MAX_LINKS:
            seen.add(url)
            links.append({"url": url, "kind": kind})
    return links


def _read_capped(path: Path, cap: int) -> bytes | None:
    """At most ``cap + 1`` bytes of a regular file, never through a link; None when it is not there or not one.

    The open does not wait: a child writes its own handoff folder, and a named pipe put where a handoff goes would
    hold a plain open, and the request's worker thread with it, until something wrote to it.
    """
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    if not hasattr(os, "O_NOFOLLOW") and _is_plain(path, stat.S_IFREG) is not True:
        return None  # Windows: refused by `lstat` just before the open, a check-then-use window under the OMH home
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        chunks: list[bytes] = []
        left = cap + 1
        while left > 0:
            chunk = os.read(descriptor, left)
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _handoff(root: Path, key: str, run: str, name: str, remote: bool) -> tuple[dict[str, Any], str]:
    """A node's local handoff as the page shows it, and its cleaned text before links were made inert."""
    missing = {"text": "", "truncated": False, "present": False}
    if remote:
        return missing, ""
    folder = _confined(root, key, run)
    path = _confined(root, key, run, name)
    if folder is None or path is None or _is_plain(folder, stat.S_IFDIR) is not True:
        return missing, ""
    raw = _read_capped(path, HANDOFF_BYTES)
    if raw is None:
        return missing, ""
    text = _clean(raw[:HANDOFF_BYTES].decode("utf-8", errors="replace"))
    return {"text": inert_links(text), "truncated": len(raw) > HANDOFF_BYTES, "present": True}, text


class _Store:
    """One read of the store: the conversation segments and ledgers each run's children come from, read once each."""

    def __init__(self, omh_home: Path, hermes_home: Path, now: float) -> None:
        self.omh_home, self.now = Path(omh_home), now
        try:
            self.connection = _connect(Path(hermes_home))
        except OSError:  # Python 3.11's `Path.is_file` raises where the home cannot be searched
            self.connection = None
        self._segments: dict[str, list[str]] = {}
        self._ledgers: dict[str, Mapping[str, Any] | None] = {}

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()

    def segments(self, session_id: str) -> list[str]:
        if session_id not in self._segments:
            self._segments[session_id] = _segments(self.connection, session_id)
        return self._segments[session_id]

    def derived(self, record: Mapping[str, Any]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], str]:
        """The run's ledger children, each node's derived state, and the run's state, as `/dag`'s history reads them."""
        owner = str(record["session_id"])
        run = str(record["run"])
        segments = self.segments(owner)
        for segment in segments:
            if segment not in self._ledgers:
                self._ledgers[segment] = read_ledger(self.omh_home, segment)
        ledgers = {segment: self._ledgers[segment] for segment in segments}
        root = dag_root(self.omh_home)
        duplicate = any(segment != owner and (root / ledger_key(segment) / f"{run}.json").exists()
                        for segment in segments)
        children = _children_for_run(ledgers, record, owner, duplicate)
        derived = derive(record, children, self.now)
        pruned = _is_ledger_pruned(record, children, ledgers, owner, self.now)
        return children, derived, _effective_run_state(record, derived, pruned)


def _ended(record: Mapping[str, Any], state: str) -> float | None:
    """When a finished run ended: its cancel, else its last settle, else its last change."""
    if state not in FINISHED_STATES:
        return None
    if state == "cancelled" and _valid_timestamp(record.get("cancelled_at")) is not None:
        return _valid_timestamp(record.get("cancelled_at"))
    settled = [_valid_timestamp(attempt.get("settled_at")) for node in record["nodes"]
               for attempt in node.get("attempts") or [] if isinstance(attempt, Mapping)]
    return max([value for value in settled if value is not None], default=_valid_timestamp(record.get("updated_at")))


def _summary(key: str, record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], state: str) -> dict[str, Any]:
    """One run as the list shows it."""
    tally = counts(record, derived)
    live = [info for info in derived.values() if info["state"] != "superseded"]
    run = str(record["run"])
    entry: dict[str, Any] = {
        "key": key,
        "run": run,
        "title": _text(record.get("name"), TITLE_CHARS) or run,
        "goal": _text(record.get("goal"), GOAL_CHARS),
        "state": state,
        "counts": {
            "total": tally["total"],
            "done": tally["done"],
            "running": tally["running"],
            "out": tally["out"],
            "failed": tally["failed"],
            "parked": tally["parked"],
            "waiting": sum(1 for info in live if info["state"] in _NOT_OUT),
        },
        "started": _valid_timestamp(record.get("defined_at")),
        "updated": _valid_timestamp(record.get("updated_at")),
        "ended": _ended(record, state),
        "session": str(record["session_id"]),
    }
    view = criteria_view(record, derived)
    # Judged: some verify attempt's handoff was read for the criteria; before that a verdict says nothing.
    if view is not None and any(item["status"] in CRITERION_STATUSES for item in view["items"]):
        entry["verdict"] = goal_verdict(record, derived)[0]
    return entry


def _changed(path: Path) -> float:
    """When a session folder last gained or replaced a record (a write replaces its file), 0 when unknown."""
    try:
        return path.lstat().st_mtime
    except OSError:
        return 0.0


def _candidates(root: Path, keys: list[str] | None) -> tuple[list[tuple[float, str, str, Path]], bool]:
    """(mtime, key, run, path) of each record file under ``root`` (only ``keys``' folders when given), newest first,
    and whether a cap stopped the scan."""
    truncated = False
    if keys is None:
        try:
            names = [entry.name for entry in root.iterdir() if valid_session_key(entry.name)]
        except OSError:
            return [], False
        keys = sorted(names, key=lambda name: _changed(root / name), reverse=True)
    if len(keys) > MAX_SESSION_DIRS:
        keys, truncated = keys[:MAX_SESSION_DIRS], True
    found: list[tuple[float, str, str, Path]] = []
    examined = 0
    for key in keys:
        folder = _confined(root, key)
        if folder is None or _is_plain(folder, stat.S_IFDIR) is not True:
            continue
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            continue
        for path in entries:
            if path.suffix != ".json" or not valid_run_id(path.stem):
                continue
            if examined >= MAX_FILES_EXAMINED:
                truncated = True
                break
            examined += 1
            try:
                info = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                found.append((info.st_mtime, key, path.stem, path))
    found.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return found, truncated


def list_runs(omh_home: Path, hermes_home: Path, *, session: str = "", limit: int = 50,
              now: float | None = None) -> dict[str, Any]:
    """The dag runs of this OMH home, newest change first: at most ``limit`` ``runs`` (the route holds it to its
    bounds, `plugin_api.run_limit`), and whether a bound cut them (``truncated``).

    ``session`` keeps the runs of that stored session's conversation (every segment of it, `graph_segments`).
    """
    cap = max(1, limit)
    store = _Store(omh_home, hermes_home, time.time() if now is None else now)
    try:
        owners: set[str] | None = None
        keys: list[str] | None = None
        if session:
            owners = set(store.segments(session))
            keys = sorted({ledger_key(segment) for segment in owners})
        candidates, truncated = _candidates(dag_root(omh_home), keys)
        runs: list[dict[str, Any]] = []
        for _mtime, key, run, path in candidates:
            if len(runs) >= cap:
                truncated = True
                break
            record = read_run(path)
            if record is None or not _authentic(record, key, run):
                continue
            if owners is not None and record["session_id"] not in owners:
                continue
            _children, derived, state = store.derived(record)
            runs.append(_summary(key, record, derived, state))
    finally:
        store.close()
    runs.sort(key=lambda entry: (entry["updated"] or 0.0, entry["key"], entry["run"]), reverse=True)
    return {"runs": runs, "truncated": truncated}


def _child_fields(child: Mapping[str, Any] | None) -> dict[str, Any]:
    """What the delegation ledger recorded of the node's latest child: its session, model and route."""
    if not isinstance(child, Mapping):
        return {"model": None, "provider": None, "child_session": None}
    route = child.get("route") if isinstance(child.get("route"), Mapping) else {}
    observed = child.get("observed_route") if isinstance(child.get("observed_route"), Mapping) else {}
    fields: dict[str, Any] = {
        "model": _text(observed.get("model")) or _text(route.get("wire_model")) or _text(route.get("alias")) or None,
        # The ledger keeps a provider only where Hermes reported where a backend-routed child ran.
        "provider": _text(observed.get("provider")) or None,
        "child_session": _text(child.get("child_session_id")) or None,
    }
    named = _text(route.get("category")) or _text(observed.get("label"))
    if named:
        fields["route"] = named
    why = "fallback" if observed.get("fallback_activated") is True else _text(route.get("origin"))
    if why:
        fields["route_why"] = why
    return fields


def _park(attempt: Mapping[str, Any]) -> dict[str, Any]:
    return {"handle": _text(attempt.get("handle"), 120), "wake_at": _valid_timestamp(attempt.get("wake_at")),
            "wake_asked": _valid_timestamp(attempt.get("wake_asked"))}


def _attempt(attempt: Mapping[str, Any], index: int, *, native: bool) -> dict[str, Any]:
    number = attempt.get("n")
    outcome = _text(attempt.get("outcome"), 40)
    entry: dict[str, Any] = {
        "n": number if isinstance(number, int) and not isinstance(number, bool) and number > 0 else index + 1,
        "state": outcome or "open",
        # A re-offered attempt keeps when it first went out (`dag_run.hand_out`).
        "started": _valid_timestamp(attempt.get("opened_at")) or _valid_timestamp(attempt.get("handed_out_at")),
        "ended": _valid_timestamp(attempt.get("settled_at")),
        "summary": _text(attempt.get("reason"), SUMMARY_CHARS),
    }
    if native and outcome and outcome != "carried" and attempt.get("lane") != "fanout":
        entry["workspace"] = dag_workspace.describe(dag_workspace.view(attempt))
    if outcome == "parked":
        entry["parked"] = _park(attempt)
    return entry


def _node(root: Path, key: str, record: Mapping[str, Any], node: Mapping[str, Any], info: Mapping[str, Any],
          layer: int | None, bound: list[Mapping[str, Any]]) -> dict[str, Any]:
    node_id = str(node["id"])
    raw_attempts = [attempt for attempt in node.get("attempts") or [] if isinstance(attempt, Mapping)]
    attempts = [_attempt(attempt, index, native=not record.get("kanban_dispatch"))
                for index, attempt in enumerate(raw_attempts)]
    child = info.get("child") if isinstance(info.get("child"), Mapping) else (bound[-1] if bound else None)
    handoff, handoff_text = _handoff(root, key, str(record["run"]), report_name(node), bool(record.get("handoff_root")))
    entry: dict[str, Any] = {
        "id": node_id,
        "label": _text(node.get("label"), 80) or node_id,
        "deps": [str(parent) for parent in node["depends_on"]],
        "layer": layer,
        "state": str(info["state"]),
        "role": node_role(node),
        "origin": _text(node.get("origin"), 40) or "define",
        "category": _text(node.get("category"), 40),
        **_child_fields(child),
        "attempts": attempts,
        "handoff": handoff,
        "links": pull_request_links([attempt["summary"] for attempt in attempts] + [handoff_text]),
    }
    if info["state"] == "parked" and raw_attempts:
        entry["parked"] = {**_park(raw_attempts[-1]), "parks_left": parks_left(node)}
    return entry


def run_detail(omh_home: Path, hermes_home: Path, key: str, run: str, *, now: float | None = None) -> dict[str, Any]:
    """One run and its nodes, or ``{"error": ...}`` for a key or run that is not one, unknown or unauthentic."""
    if not valid_session_key(key) or not valid_run_id(run):
        return {"error": "invalid run reference"}
    root = dag_root(omh_home)
    folder = _confined(root, key)
    path = _confined(root, key, f"{run}.json")
    if folder is None or path is None:
        return {"error": "invalid run reference"}
    for place, kind in ((folder, stat.S_IFDIR), (path, stat.S_IFREG)):
        plain = _is_plain(place, kind)
        if plain is None:
            return {"error": "unknown run"}
        if not plain:
            return {"error": "run record is a link or not a plain file"}
    record = read_run(path)
    if record is None:
        return {"error": "run record unreadable or not an omh_dag/v1 record"}
    if not _authentic(record, key, run):
        return {"error": "run record does not belong to this session key and run"}
    store = _Store(omh_home, hermes_home, time.time() if now is None else now)
    try:
        children, derived, state = store.derived(record)
    finally:
        store.close()
    summary = _summary(key, record, derived, state)
    view = criteria_view(record, derived)
    verdict, reasons = goal_verdict(record, derived)
    criteria = []
    for item in (view or {}).get("items", []):
        criterion = {"id": item["id"], "text": _text(item["text"], GOAL_CHARS)}
        if item["status"] in CRITERION_STATUSES:
            criterion["verdict"] = item["status"]
            if "evidence" in item:
                criterion["evidence"] = item["evidence"]
        criteria.append(criterion)
    ids = [str(node["id"]) for node in record["nodes"]]
    layers, _stuck = dag_core.layer_of(ids, {str(node["id"]): node["depends_on"] for node in record["nodes"]})
    bound = bound_children(children, run)
    nodes = [_node(root, key, record, node, derived[str(node["id"])], layers.get(str(node["id"])),
                   bound.get(str(node["id"]), [])) for node in record["nodes"]]
    return {"run": {**summary, "criteria": criteria, "verdict": verdict, "verdict_reasons": reasons}, "nodes": nodes}

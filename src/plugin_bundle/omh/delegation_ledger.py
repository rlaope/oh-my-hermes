"""What Hermes' own hooks said about delegated work, kept so it can be drawn as a graph.

`delegate_task` leaves no record that ties a child session to the call and
the task that made it: `state.db`, the delegation manifests and the live logs
name no child session next to a task. Three host callbacks do, and this module
writes what they say, metadata only, into one record per conversation
(`delegation_ledger/v1` at ``<omh_home>/runtime/delegation/<key>.json``):

* `subagent_start` (one per child, as Hermes builds it, before it runs):
  the child's session id and subagent id, its parent session and parent
  subagent (set when the parent is itself a child), the turn that dispatched
  it, and the route OMH itself had prepared for that session at that moment
  (`delegation_route_provenance/v1`, the record `omh_delegate_route` writes).
  A dag-ulw node's child also gets the Hermes process it runs in
  (`host_process.this_process`).
* `post_tool_call` for `delegate_task`: the host's own result. A background
  dispatch lists ``subagent_ids`` in task order with its ``delegation_id``,
  which gives each child its task index and the delegation Hermes recorded
  its goals under. A synchronous call (a nested orchestrator, a one-shot
  run) lists results by task index only; its children are the ones that
  call started, in the order Hermes built them.
  A call that stops a child is kept as the ask, and as the child's end when
  its own parent is told, in the process it ran in, that it is not running.
* `subagent_stop`: the child's own status and duration.

A second `subagent_start` naming a child already held, in the same
conversation, is Hermes continuing that child (`delegation.auto_resume` after a
usage limit or a restart, or the parent's `delegate_task(action='continue')`).
The child belongs to that call from then on: it starts anew, with
``resumed_at`` and ``resumes``. A stop names no run and can come late, so only
the result of the new call ends a child the parent continued; one Hermes
resumed itself has no call, and its stop counts once Hermes' record of that
run is closed.

Each top-level child (one whose parent is the session's own agent, not
another child) is also counted in memory per conversation, whether or not its
record is written (`oneshot_children_spawned`): Hermes charges a one-shot
session's child budget per process, at `subagent_start`, and keeps no count
on disk either.

No goal, summary, prompt or tool history is written. A title is drawn from
Hermes' records when the graph is read, or, within this process, from the
goal `subagent_start` carried, held in memory only (`child_title`). The
last ``[dag:<run>/<node>]`` marker in a goal binds the child to that node:
the two ids are kept (`dag_binding`), the goal is not, and `subagent_stop`
reaches the node through the child session id. `omh_dag` ends each goal with
its marker, a goal handed out before an update opens with it, and text a
model adds after it leaves the binding as it was.

Every entry point here is an observer: it never blocks or changes a call and
never raises into the host. A failed write leaves the graph with less in it,
never with something wrong, and is counted (`ledger_declines`).
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time
from typing import Any, Final

from . import runtime_paths
from .awareness_delivery import FstatJsonCache, _awareness_delivery_lock
from .hermes_delegation import load_delegation_route_provenance
from .host_process import recorded_process, this_process
from .sqlite_readonly import read_rows

# A module binding, not a name import: importing kanban_board_reader first runs
# hermes_delegation, whose last line imports this module while the reader is
# still half built. The attribute is read at call time, after both finish.
from . import kanban_board_reader as _kanban_board_reader  # noqa: E402

LEDGER_SCHEMA_VERSION: Final = "delegation_ledger/v1"
_LEDGER_CACHE = FstatJsonCache(max_entries=32)
LEDGER_DIRNAME: Final = "delegation"
LEDGER_CALL_LIMIT: Final = 32
LEDGER_CHILD_LIMIT: Final = 128
LEDGER_STOP_LIMIT: Final = 32
LEDGER_MAX_AGE_SECONDS: Final = 24 * 3600
LEDGER_MAX_BYTES: Final = 262_144
LEDGER_LOCK_SECONDS: Final = 2.0
ID_LIMIT: Final = 160
WORD_LIMIT: Final = 40
# A route OMH prepared more than this long before a child started is not the route that child was built under.
ROUTE_FRESHNESS_SECONDS: Final = 900.0
# A nested child's conversation is found through `_delegate_from`; deeper than this is not followed.
ROOT_WALK_LIMIT: Final = 6
TITLE_LIMIT: Final = 120
TITLE_CACHE_LIMIT: Final = 512
CATEGORY_CACHE_LIMIT: Final = 512
DURATION_MS_LIMIT: Final = 10**12  # about 31 years: a duration past it is not a duration
ROOT_CACHE_LIMIT: Final = 1024
RESUME_LIMIT: Final = 64  # times one child's resumes are counted; Hermes itself resumes a child at most twice
SPAWNED_ID_LIMIT: Final = 512  # top-level subagent ids already counted, so a repeated start counts once
CLOSED_LIMIT: Final = 256  # lane keys a chat end post closed: ledger children and team parts alike
SEEN_LIMIT: Final = 256  # lane keys a chat post already showed, so a dag run names the nodes it added once
PRUNE_INTERVAL_SECONDS: Final = 3600.0  # how often one process looks for records that aged out
PRUNE_LOCK_SECONDS: Final = 0.1
LEDGER_CLAIM_BOUNDARY: Final = (
    "Delegation structure as Hermes' own hooks reported it: session and subagent ids, task order, turn ids, "
    "times, status words and the route OMH had prepared. It holds no goal, summary, prompt or tool history, and "
    "it is not execution, verification, review, CI or merge evidence."
)
ROUTE_FIELDS: Final = ("category", "alias", "wire_model", "reasoning_effort", "origin", "identity", "identity_digest")
# What Hermes' own result says a backend-routed child ran on (`delegate_tool_child_run._route_report`).
OBSERVED_ROUTE_FIELDS: Final = ("backend", "label", "provider", "model", "reasoning_effort", "service_tier")
# What a chat reply last carried (`delegation_snapshot.py`): the moment, and whether its run is still open.
POST_MOMENTS: Final = ("start", "count", "end")
RUN_PHASES: Final = ("open", "closed")
# The end of a child Hermes said it no longer runs when asked to stop it (`has_own_stop`).
NOT_RUNNING: Final = "not_running"
# `async_delegations` states of a unit that reported no end: it runs, or its Hermes process went away.
OPEN_DELEGATIONS: Final = ("running", "stalling", "finalizing", "unknown")

# The markers OMH ends a delegated goal with (`dag_run.task_for`, `team._delegate_entry`), so Hermes' 40-character
# previews show the task first. The last whole marker in a goal binds: a goal handed out before an update opens with
# one, and a model may add text after it. The ids are ones OMH minted, matched whole or not at all. No label or title
# OMH accepts holds a marker (`dag_run._validated_node`, `team._validated_units`); a goal whose last marker is a team
# key is a team helper's, even when an older title quoted a dag marker before it (`team._MARKER` reads the mirror).
_DAG_ID: Final = r"[a-z0-9][a-z0-9-]{0,31}"
_TEAM_KEY: Final = r"omh-team:[a-z0-9][a-z0-9-]{0,47}/[a-z0-9][a-z0-9_-]{0,47}/attempt-[1-9][0-9]?"
_DAG_MARKER: Final = re.compile(rf"\[(?:dag:({_DAG_ID})/({_DAG_ID})|{_TEAM_KEY})\]")
_GOAL_MARKER: Final = rf"\[(?:dag:{_DAG_ID}/{_DAG_ID}|omh-team:[^\]]{{1,200}})\]"
_GOAL_MARKER_TEXT: Final = re.compile(rf"\A\s*{_GOAL_MARKER}\s*|\s?{_GOAL_MARKER}")
_TASK_LABEL: Final = re.compile(r"^(?:TASK|Task)\s*:\s*")
_roots: OrderedDict[str, str] = OrderedDict()
_titles: OrderedDict[str, str] = OrderedDict()
_child_categories: OrderedDict[str, str] = OrderedDict()
_call: ContextVar[dict[str, Any] | None] = ContextVar("omh_delegate_call", default=None)
# Top-level children started in this process, per conversation root; never written to disk.
_spawned: OrderedDict[str, int] = OrderedDict()
_spawned_ids: OrderedDict[str, str] = OrderedDict()
ledger_declines: Counter[str] = Counter()
_pruned_at: list[float] = [0.0]


def ledger_key(session_id: str) -> str:
    """The file stem for one conversation: a legible slug and a digest of the exact id (the todo store's scheme)."""
    reference = str(session_id or "")[:ID_LIMIT]
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", reference).strip("_-")[:48]
    digest = hashlib.sha256(reference.encode("utf-8")).hexdigest()[:16]
    return f"{slug}-{digest}" if slug else digest


def ledger_dir(omh_home: Path) -> Path:
    return Path(omh_home) / "runtime" / LEDGER_DIRNAME


def ledger_path(omh_home: Path, session_id: str) -> Path:
    return ledger_dir(omh_home) / f"{ledger_key(session_id)}.json"


def title_from_goal(goal: object) -> str:
    """A child's title from its goal: the first line, without a team or dag marker or a leading ``TASK:`` label."""
    if not isinstance(goal, str):
        return ""
    for line in goal.splitlines():
        text = _TASK_LABEL.sub("", without_goal_marker(line.strip())).strip()
        if text:
            return " ".join(text.split())[:TITLE_LIMIT]
    return ""


def without_goal_marker(goal: str) -> str:
    """``goal`` without its dag or team markers, wherever they are: a marker binds the child, a person reads the rest."""
    return _GOAL_MARKER_TEXT.sub("", goal)


def dag_binding(goal: object) -> dict[str, str]:
    """The dag run and node the last whole marker in a child's goal names, or {}: two ids, never goal text.

    Every line counts, and a goal whose last marker is a team key binds no node.
    """
    if not isinstance(goal, str):
        return {}
    found = _DAG_MARKER.findall(goal)
    if not found or not found[-1][0]:
        return {}
    run, node = found[-1]
    return {"run": run, "node": node}


def delegate_call_middleware(
    tool_name: str = "", args: object = None, next_call: Any = None, session_id: str = "", **_: object
) -> object:
    """`tool_execution` middleware: the one place that names the caller and runs in the call's own context, where Hermes
    then asks for each route and builds each child. `pre_tool_call` runs in a copy of it."""
    if tool_name != "delegate_task":
        return next_call(args)
    token = _call.set({"session": session_id, "routes": {}})
    try:
        return next_call(args)
    finally:
        _call.reset(token)


def current_call() -> dict[str, Any]:
    """The running `delegate_task` call: its ``session``, and the ``routes`` OMH's own backend picked, by the start of the
    subagent id Hermes gives the task (``sa-<index>``). {} outside of one."""
    return _call.get() or {}


def bound_node(omh_home: Path, hermes_home: Path, session: str, goal: object) -> dict[str, Any] | None:
    """The handed-out dag node a goal's marker names, in a run of ``session``'s own conversation only."""
    binding = dag_binding(goal)
    owners = {session, *_kanban_board_reader.conversation_session_ids(hermes_home, session)} if binding else ()
    for owner in sorted(owners):
        run = _dag_run.read_run(_dag_run.record_path(omh_home, owner, binding["run"]))
        node = next((item for item in run["nodes"] if item["id"] == binding["node"]), None) if run else None
        if node and node.get("attempts"):
            return node
    return None


def asks_for_review(node: Mapping[str, Any] | None, goal: object) -> bool:
    """Whether a task is a review: a dag part by its recorded role, a task without a mark by its first word."""
    if node or dag_binding(goal):
        return bool(node) and _dag_run.node_role(node) == "review"
    return _dag_run.leading_check_role(title_from_goal(goal)) == "review"


def child_title(subagent_id: str) -> str:
    """The title this process saw at `subagent_start`, or "" (never written to disk)."""
    return _titles.get(subagent_id, "")


def child_category_for_session(child_session_id: object, *, omh_home: object = None) -> str:
    """The OMH mixture category bound to ``child_session_id`` at ``subagent_start``, or ``""``.

    Fast-path hits the in-memory cache populated by ``observe_subagent_start`` right before
    Hermes builds the child's system prompt. On a cross-process resume (``action='continue'``
    or ``auto_resume`` after restart), falls back read-only to the persisted delegation ledger
    and (for DAG nodes) the run record under ``omh_home``. Returns ``""`` when the child carries
    a custom ``identity`` prompt or was not routed through an OMH category. Never raises.
    """
    sid = _text(child_session_id)
    if not sid:
        return ""
    cached = _child_categories.get(sid)
    if cached is not None:
        return cached
    try:
        root = Path(omh_home).expanduser() if isinstance(omh_home, (str, Path)) and str(omh_home).strip() else runtime_paths.plugin_home(None)
        directory = ledger_dir(root)
        if not directory.is_dir():
            return ""
        for path in sorted(directory.glob("*.json")):
            data = _LEDGER_CACHE.read_dict(path, max_bytes=LEDGER_MAX_BYTES, no_symlink=True)
            if not isinstance(data, dict):
                continue
            children = data.get("children")
            if not isinstance(children, list):
                continue
            for item in reversed(children):
                if not isinstance(item, dict) or item.get("child_session_id") != sid:
                    continue
                route = item.get("route")
                if isinstance(route, dict) and _text(route.get("identity")):
                    return ""
                category = ""
                dag = item.get("dag")
                parent = _text(item.get("parent_session_id"))
                if isinstance(dag, dict) and parent and _text(dag.get("run")) and _text(dag.get("node")):
                    run = _dag_run.read_run(_dag_run.record_path(root, parent, _text(dag.get("run"))))
                    node = next((n for n in run["nodes"] if n["id"] == dag["node"]), None) if run else None
                    if isinstance(node, dict):
                        if _text(node.get("identity")):
                            return ""
                        category = _text(node.get("category"), WORD_LIMIT)
                if not category and isinstance(route, dict):
                    category = _text(route.get("category"), WORD_LIMIT)
                if category:
                    _remember(_child_categories, sid, category, CATEGORY_CACHE_LIMIT)
                return category
    except (OSError, ValueError, TypeError):
        return ""
    return ""


def oneshot_children_spawned(session_ids: Sequence[str]) -> int:
    """How many top-level children this process saw start in these conversation segments (`subagent_start`)."""
    return sum(_spawned.get(_text(session_id), 0) for session_id in set(session_ids))


def _count_spawned(root: str, subagent_id: str) -> None:
    if subagent_id in _spawned_ids:
        return
    _remember(_spawned_ids, subagent_id, root, SPAWNED_ID_LIMIT)
    count = _spawned.get(root, 0) + 1
    _spawned[root] = count
    _spawned.move_to_end(root)
    while len(_spawned) > ROOT_CACHE_LIMIT:
        _spawned.popitem(last=False)


def _remember(cache: OrderedDict[str, str], key: str, value: str, limit: int) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > limit:
        cache.popitem(last=False)


def _text(value: object, limit: int = ID_LIMIT) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value.strip() if ch.isprintable())[:limit]


def _homes(kwargs: dict[str, object]) -> tuple[Path, Path] | None:
    """The OMH and Hermes homes a hook call resolves to, or None (counted) when the host cannot say."""
    try:
        return (
            runtime_paths.plugin_home(kwargs.get("omh_home")),
            runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True),
        )
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError) as error:
        ledger_declines[f"homes_unresolved:{type(error).__name__}"] += 1
        return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and abs(number) != float("inf") else None


# ── whose conversation ───────────────────────────────────────────────────


def _delegated_from(hermes_home: Path, session_id: str) -> str:
    """The parent a child row names in ``model_config._delegate_from``, or ""."""
    rows = read_rows(hermes_home / "state.db", "SELECT model_config FROM sessions WHERE id = ?", (session_id,))
    if not rows or not isinstance(rows[0][0], str):
        return ""
    try:
        config = json.loads(rows[0][0])
    except ValueError:
        return ""
    return _text(config.get("_delegate_from")) if isinstance(config, dict) else ""


def root_session(session_id: str, hermes_home: Path) -> str:
    """The conversation a (possibly nested) child belongs to.

    This process records each child's root when it starts; a child it never
    saw (a restart in between) is followed up its `_delegate_from` chain in
    `state.db`, at most `ROOT_WALK_LIMIT` steps. A session that names no
    parent is its own root.
    """
    current = _text(session_id)
    seen = {current}
    for _ in range(ROOT_WALK_LIMIT):
        if current in _roots:
            return _roots[current]
        parent = _delegated_from(hermes_home, current)
        if not parent or parent in seen:
            return current
        seen.add(parent)
        current = parent
    return current


# ── the record ───────────────────────────────────────────────────────────


def _empty(session_id: str) -> dict[str, Any]:
    return {
        "schema_version": LEDGER_SCHEMA_VERSION,
        "session_id": session_id,
        "calls": [],
        "children": [],
        "unjoined_stops": [],
        "posted": {},
        "skipped": {},
        "updated_at": 0.0,
        "claim_boundary": LEDGER_CLAIM_BOUNDARY,
    }


def _valid_route(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    route = {field: _text(value.get(field), WORD_LIMIT if field in ("origin", "reasoning_effort") else ID_LIMIT)
             for field in ROUTE_FIELDS}
    return route if route.get("category") or route.get("wire_model") or route.get("origin") else {}


def valid_observed_route(value: object) -> dict[str, Any]:
    """The ``route`` Hermes (0.22.5+) reported on a child's result, field by field; ``{}`` when it is not one.

    Hermes reports it for a backend-routed child only: the backend, the
    user's option or profile (``label``), and the provider, model and effort
    read off the child when its result was assembled. It is the record of
    where the child ran, which no OMH-prepared route replaces.
    """
    if not isinstance(value, dict):
        return {}
    route: dict[str, Any] = {
        field: _text(value.get(field), WORD_LIMIT if field in ("backend", "reasoning_effort", "service_tier")
                     else ID_LIMIT)
        for field in OBSERVED_ROUTE_FIELDS
    }
    route = {field: text for field, text in route.items() if text}
    if not route.get("backend"):
        return {}
    for flag in ("fallback_activated", "refused"):
        if value.get(flag) is True:
            route[flag] = True
    return route


def _valid_child(value: object) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    subagent_id, child = _text(value.get("subagent_id")), _text(value.get("child_session_id"))
    started = _number(value.get("started_at"))
    if not subagent_id or not child or started is None:
        return None
    entry: dict[str, Any] = {
        "subagent_id": subagent_id,
        "child_session_id": child,
        "parent_session_id": _text(value.get("parent_session_id")),
        "parent_subagent_id": _text(value.get("parent_subagent_id")),
        "parent_turn_id": _text(value.get("parent_turn_id")),
        "role": _text(value.get("role"), WORD_LIMIT),
        "started_at": started,
        "route": _valid_route(value.get("route")),
        "review": value.get("review") is True,
    }
    observed = valid_observed_route(value.get("observed_route"))
    if observed:
        entry["observed_route"] = observed
    for key in ("call_id", "delegation_id"):
        if _text(value.get(key)):
            entry[key] = _text(value.get(key))
    dag = value.get("dag")
    if isinstance(dag, dict) and all(re.fullmatch(_DAG_ID, str(dag.get(key))) for key in ("run", "node")):
        entry["dag"] = {"run": str(dag["run"]), "node": str(dag["node"])}
        if isinstance(dag.get("attempt"), int) and dag["attempt"] > 0:
            entry["dag"]["attempt"] = dag["attempt"]
    if (process := recorded_process(value.get("host"))) is not None:
        entry["host"] = process
    resumed = _number(value.get("resumed_at"))
    resumes = value.get("resumes")
    if resumed is not None and isinstance(resumes, int) and not isinstance(resumes, bool) and 0 < resumes <= RESUME_LIMIT:
        entry.update(resumed_at=resumed, resumes=resumes)
        if (first := _number(value.get("first_started_at"))) is not None:
            entry["first_started_at"] = first
    if (asked := _number(value.get("stop_asked_at"))) is not None:
        entry["stop_asked_at"] = asked
    for key in ("task_index", "place"):
        index = value.get(key)
        if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < 1024:
            entry[key] = index
    ended = exit_of(value.get("exit")) if isinstance(value.get("exit"), dict) else {}
    if ended:
        entry["exit"] = ended
    for key in ("stop", "told"):
        stop = value.get(key)
        if isinstance(stop, dict) and _number(stop.get("observed_at")) is not None:
            entry[key] = _stop_of(stop)
    return entry


def _stop_of(stop: Mapping[str, Any]) -> dict[str, Any]:
    """What a stop says of its run, without the session it named."""
    tools = tools_of(stop.get("tools"))
    return {"status": _text(stop.get("status"), WORD_LIMIT), "observed_at": _number(stop.get("observed_at")),
            "duration_ms": _duration(stop.get("duration_ms")), **({"tools": tools} if tools else {})}


TOOL_HISTORY_LIMIT: Final = 64


def tools_of(history: object) -> dict[str, int]:
    """Tool-name counts from a `subagent_stop` `tool_call_history` (or a stored `tools` map).

    Metadata only: keeps tool names and call counts, never arguments, outputs, or summaries (#3309).
    Returns ``{}`` when absent, empty, or unreadable.
    """
    if isinstance(history, dict):
        out: dict[str, int] = {}
        for key, value in list(history.items())[:TOOL_HISTORY_LIMIT]:
            name = _text(key, WORD_LIMIT)
            if name and isinstance(value, int) and not isinstance(value, bool) and 0 < value < 10_000:
                out[name] = value
        return out
    if not isinstance(history, list):
        return {}
    counts: dict[str, int] = {}
    for item in history[:1024]:
        if isinstance(item, str):
            raw_name: object = item
        elif isinstance(item, dict):
            raw_name = item.get("tool_name") or item.get("tool") or item.get("name")
        else:
            continue
        name = _text(raw_name, WORD_LIMIT)
        if not name:
            continue
        if name not in counts and len(counts) >= TOOL_HISTORY_LIMIT:
            continue
        counts[name] = min(counts.get(name, 0) + 1, 9_999)
    return counts


def exit_of(entry: object) -> dict[str, Any]:
    """How Hermes says one child ended, from its result entry (or a stored ``exit``): ``exit_reason`` (a word),
    ``truncated`` (budget exhausted) and ``schema_valid`` (only when a schema was asked). ``{}`` when none is given.

    Hermes keeps ``status: completed`` for a child that ran out of iterations with a summary in hand; these fields are
    what tell that apart from finished work (#3309). Metadata only: no summary text is kept.
    """
    if not isinstance(entry, dict):
        return {}
    ended: dict[str, Any] = {}
    reason = _text(entry.get("exit_reason"), WORD_LIMIT)
    if reason:
        ended["exit_reason"] = reason
    for key in ("truncated", "schema_valid"):
        if isinstance(entry.get(key), bool):
            ended[key] = entry[key]
    return ended


def failed(word: object) -> bool:
    """Whether Hermes' word for an end says the child did not finish: each but "completed", also one unknown here (`cut_short`: out of steps)."""
    return bool(word) and word not in ("completed", "max_iterations", NOT_RUNNING, *OPEN_DELEGATIONS)


def child_exit(child: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """How Hermes said the child ended (`exit_of`), or None when not known."""
    value = child.get("exit") if isinstance(child, Mapping) else None
    return dict(value) if isinstance(value, Mapping) and value else None


def child_failure(child: Mapping[str, Any] | None) -> str:
    """The word Hermes ended this child with if it is a failure, else "". Its stop says so, or without one its exit."""
    status = ((child or {}).get("stop") or {}).get("status", NOT_RUNNING)
    word = (child_exit(child) or {}).get("exit_reason") if status == NOT_RUNNING else status
    return word if failed(word) else ""


def cut_short(child: Mapping[str, Any]) -> str:
    """Why this child's end is no finished work, in a word or two; "" when nothing says so. `settle` refuses ``accepted`` for each."""
    ended = child_exit(child) or {}
    if ended.get("truncated") is True or ended.get("exit_reason") == "max_iterations":
        return child_failure(child) or "out of steps"
    return child_failure(child) or ("wrong form" if ended.get("schema_valid") is False else "")


def _duration(value: object) -> int | None:
    """Milliseconds as Hermes reports them: a non-negative int under `DURATION_MS_LIMIT`, else None."""
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < DURATION_MS_LIMIT:
        return value
    return None


def _valid_call(value: object) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    observed = _number(value.get("observed_at"))
    mode = value.get("mode")
    if observed is None or mode not in ("background", "sync"):
        return None
    count = value.get("task_count")
    ids = value.get("delegation_ids")
    return {
        "call_id": _text(value.get("call_id")),
        "session_id": _text(value.get("session_id")),
        "turn_id": _text(value.get("turn_id")),
        "observed_at": observed,
        "mode": mode,
        "task_count": count if isinstance(count, int) and not isinstance(count, bool) and 0 <= count < 1024 else 0,
        "delegation_ids": [_text(item) for item in ids[:16] if _text(item)] if isinstance(ids, list) else [],
    }


def parse_ledger(raw: object) -> dict[str, Any] | None:
    """One stored record, validated field by field; None when it is not a ledger at all."""
    if not isinstance(raw, dict) or raw.get("schema_version") != LEDGER_SCHEMA_VERSION:
        return None
    session_id = _text(raw.get("session_id"))
    if not session_id:
        return None
    record = _empty(session_id)
    for key, validate, limit in (
        ("calls", _valid_call, LEDGER_CALL_LIMIT),
        ("children", _valid_child, LEDGER_CHILD_LIMIT),
    ):
        items = raw.get(key)
        record[key] = [item for item in map(validate, items if isinstance(items, list) else [])
                       if item is not None][-limit:]
    for child in record["children"]:
        # An older OMH kept what the call before said of a child that was continued, and nothing tells which run a call was of:
        # only what speaks against the child stays (`unsure`).
        if "resumed_at" in child and "place" not in child:
            child["unsure"] = True
            if not cut_short({"exit": child.get("exit")}):
                child.pop("exit", None)
    stops = raw.get("unjoined_stops")
    unjoined: list[dict[str, Any]] = []
    for item in (stops if isinstance(stops, list) else []):
        if isinstance(item, dict) and _text(item.get("child_session_id")) and _number(item.get("observed_at")) is not None:
            unjoined.append({"child_session_id": _text(item.get("child_session_id")), **_stop_of(item)})
    record["unjoined_stops"] = unjoined[-LEDGER_STOP_LIMIT:]
    posted = raw.get("posted")
    if isinstance(posted, dict) and isinstance(posted.get("fingerprint"), str):
        closed, seen = posted.get("closed"), posted.get("seen")
        record["posted"] = {
            "fingerprint": posted["fingerprint"][:64],
            "observed_at": _number(posted.get("observed_at")),
            "moment": posted.get("moment") if posted.get("moment") in POST_MOMENTS else "",
            "phase": posted.get("phase") if posted.get("phase") in RUN_PHASES else "",
            "counts": _text(posted.get("counts"), 64),
            "open_counts": _open_counts(posted.get("open_counts")),
            "closed": [_text(item, 16) for item in (closed if isinstance(closed, list) else []) if _text(item, 16)][
                -CLOSED_LIMIT:
            ],
            "seen": [_text(item, 16) for item in (seen if isinstance(seen, list) else []) if _text(item, 16)][
                -SEEN_LIMIT:
            ],
        }
    skipped = raw.get("skipped")
    if isinstance(skipped, dict) and isinstance(skipped.get("fingerprint"), str):
        record["skipped"] = {"fingerprint": skipped["fingerprint"][:64], "reason": _text(skipped.get("reason"), WORD_LIMIT),
                             "observed_at": _number(skipped.get("observed_at"))}
    record["updated_at"] = _number(raw.get("updated_at")) or 0.0
    return record


def read_ledger(omh_home: Path, session_id: str) -> dict[str, Any] | None:
    """The conversation's record, or None when there is none or it cannot be read as one."""
    if not session_id:
        return None
    path = ledger_path(omh_home, session_id)
    raw = _LEDGER_CACHE.read_dict(path, max_bytes=LEDGER_MAX_BYTES, no_symlink=True)
    if raw is None:
        return None
    record = parse_ledger(raw)
    return record if record is not None and record["session_id"] == _text(session_id) else None


def newest_ledger_session(omh_home: Path, *, now: float, max_age: float = LEDGER_MAX_AGE_SECONDS) -> str:
    """The conversation whose record changed last, for a reader that names none (`omh hud`), or ""."""
    directory = ledger_dir(omh_home)
    newest: tuple[float, Path] | None = None
    try:
        for path in directory.iterdir():
            if path.suffix != ".json" or path.name.startswith(".") or path.is_symlink():
                continue
            mtime = path.stat().st_mtime
            if now - mtime <= max_age and (newest is None or mtime > newest[0]):
                newest = (mtime, path)
    except OSError:
        return ""
    if newest is None:
        return ""
    try:
        raw = json.loads(newest[1].read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return ""
    record = parse_ledger(raw)
    return record["session_id"] if record else ""


def prune_ledgers(omh_home: Path, *, now: float | None = None) -> int:
    """Remove the conversation records no hook has written for `LEDGER_MAX_AGE_SECONDS`; everything in them aged out.

    A record's age is its file's modification time against the wall clock
    (``now`` defaults to it). Each is removed under its own lock, after its age
    is read again there, so a record a hook is writing is never removed. The
    lock files stay: another process may be waiting on one, and a lock removed
    under a waiter would let two writers in at once. Returns how many records
    were removed.
    """
    now = time.time() if now is None else now
    try:
        paths = [path for path in ledger_dir(omh_home).iterdir()
                 if path.suffix == ".json" and not path.name.startswith(".") and not path.is_symlink()]
    except OSError:
        return 0
    removed = 0
    for path in paths:
        try:
            if now - path.stat().st_mtime <= LEDGER_MAX_AGE_SECONDS:
                continue
            with _awareness_delivery_lock(path, timeout_seconds=PRUNE_LOCK_SECONDS):
                if not path.is_symlink() and now - path.stat().st_mtime > LEDGER_MAX_AGE_SECONDS:
                    path.unlink()
                    removed += 1
        except (OSError, ValueError) as error:  # a record another process holds is left for a later pass
            ledger_declines[f"ledger_prune:{type(error).__name__}"] += 1
    return removed


def _prune(record: dict[str, Any], now: float) -> None:
    cutoff = now - LEDGER_MAX_AGE_SECONDS
    record["calls"] = [call for call in record["calls"] if call["observed_at"] >= cutoff][-LEDGER_CALL_LIMIT:]
    kept = [child for child in record["children"] if child["started_at"] >= cutoff]
    # The oldest go first, but one a step or a review rests on only after all others: without its record nothing speaks against its report.
    last = sorted(range(len(kept)), key=lambda at: bool("dag" in kept[at] or kept[at].get("review")))[-LEDGER_CHILD_LIMIT:]
    record["children"] = [kept[at] for at in sorted(last)]
    record["unjoined_stops"] = [stop for stop in record["unjoined_stops"]
                                if (stop["observed_at"] or 0.0) >= cutoff][-LEDGER_STOP_LIMIT:]


def _update(omh_home: Path, session_id: str, change: Any, *, now: float) -> bool:
    """Read-modify-write one record under its lock; False (and a counted decline) on any failure."""
    path = ledger_path(omh_home, session_id)
    try:
        with _awareness_delivery_lock(path, timeout_seconds=LEDGER_LOCK_SECONDS):
            if path.is_symlink():
                ledger_declines["ledger_symlink"] += 1
                return False
            record = read_ledger(omh_home, session_id) or _empty(_text(session_id))
            if not change(record):
                return False
            _prune(record, now)
            record["updated_at"] = now
            data = json.dumps(record, sort_keys=True).encode("utf-8")
            if len(data) + 1 > LEDGER_MAX_BYTES:
                ledger_declines["ledger_too_large"] += 1
                return False
            temporary = path.with_name(f".{path.name}.{os.getpid()}-{secrets.token_hex(6)}.tmp")
            try:
                with temporary.open("xb") as handle:
                    handle.write(data + b"\n")
                    handle.flush()
                    fst = os.fstat(handle.fileno())
                    written_sig = (fst.st_dev, fst.st_ino, fst.st_mtime_ns, fst.st_size)
                os.chmod(temporary, 0o600)
                os.replace(temporary, path)
                _LEDGER_CACHE.put(path, record, written_sig)
            finally:
                if temporary.exists() and not temporary.is_symlink():
                    temporary.unlink()
            return True
    except (OSError, ValueError) as error:  # TimeoutError is an OSError: a busy record is a decline too.
        ledger_declines[f"ledger_write:{type(error).__name__}"] += 1
        return False


def _route_now(omh_home: Path, session_id: str, now: float) -> dict[str, str]:
    """The newest route OMH recorded for ``session_id`` before ``now``, if fresh; {} otherwise."""
    for record in reversed(load_delegation_route_provenance(omh_home)):
        if record.get("session_id") != session_id or record["written_at"] > now:
            continue
        if now - record["written_at"] > ROUTE_FRESHNESS_SECONDS:
            return {}
        route = _valid_route({**record, "origin": record.get("origin", "")})
        return route
    return {}


# ── the three observers ──────────────────────────────────────────────────


def observe_subagent_start(kwargs: dict[str, object], *, now: float | None = None) -> bool:
    child = _text(kwargs.get("child_session_id"))
    subagent_id = _text(kwargs.get("child_subagent_id"))
    parent = _text(kwargs.get("parent_session_id"))
    if not child or not subagent_id or not parent or child == parent:
        ledger_declines["start_missing_identity"] += 1
        return False
    moment = time.time() if now is None else now
    homes = _homes(kwargs)
    top_level = not _text(kwargs.get("parent_subagent_id"))
    if homes is None:
        # Hermes charged its budget for the child all the same: count it under the root this process knows.
        if top_level:
            _count_spawned(_roots.get(parent, parent), subagent_id)
        return False
    omh_home, hermes_home = homes
    root = root_session(parent, hermes_home)
    if top_level:
        _count_spawned(root, subagent_id)
    _remember(_roots, child, root, ROOT_CACHE_LIMIT)
    title = title_from_goal(kwargs.get("child_goal"))
    if title:
        _remember(_titles, subagent_id, title, TITLE_CACHE_LIMIT)
    call = current_call()
    picked = _valid_route(call["routes"].get(subagent_id.rpartition("-")[0])) if call.get("session") == parent else {}
    node = bound_node(omh_home, hermes_home, parent, kwargs.get("child_goal"))
    entry = {
        "subagent_id": subagent_id,
        "child_session_id": child,
        "parent_session_id": parent,
        "parent_subagent_id": _text(kwargs.get("parent_subagent_id")),
        "parent_turn_id": _text(kwargs.get("parent_turn_id")),
        "role": _text(kwargs.get("child_role"), WORD_LIMIT),
        "started_at": moment,
        "route": picked or _route_now(omh_home, parent, moment),
        "review": asks_for_review(node, kwargs.get("child_goal")),
    }
    dag_category = ""
    dag_has_identity = False
    binding = dag_binding(kwargs.get("child_goal"))
    if binding:
        entry["dag"] = binding
        # Bind only a direct child of the run owner, never an inherited scope.
        if node:
            attempt = node["attempts"][-1]
            binding["attempt"] = attempt["n"]
            if node.get("identity"):
                dag_has_identity = True
                entry["route"].update(identity=node["identity"], identity_digest=attempt.get("identity_digest", ""))
            elif node.get("category"):
                dag_category = _text(node.get("category"), WORD_LIMIT)
        # The Hermes process the child runs in and ends with: a restart fires no `subagent_stop`, so `omh_dag`
        # tells a node whose child it ended from one still running by this.
        if (process := this_process()) is not None:
            entry["host"] = process
    bound_category = (
        ""
        if dag_has_identity or _text(entry["route"].get("identity"))
        else (dag_category or _text(entry["route"].get("category"), WORD_LIMIT))
    )
    if bound_category:
        _remember(_child_categories, child, bound_category, CATEGORY_CACHE_LIMIT)

    others = _kanban_board_reader.conversation_session_ids(hermes_home, root) - {root}
    moved = [item for other in sorted(others) for item in (read_ledger(omh_home, other) or {}).get("children", [])]

    def add(record: dict[str, Any]) -> bool:
        held = [item for item in (*moved, *record["children"]) if item["subagent_id"] == subagent_id]
        if held:
            item = max(held, key=_run_order)
            if child != item["child_session_id"] and child not in _kanban_board_reader.conversation_session_ids(
                    hermes_home, item["child_session_id"]):
                return False
            # Hermes continued this child on its own conversation, in its newest segment (`delegation.auto_resume`, or
            # the parent's `delegate_task(action='continue')`). It belongs to that call now: only what it was asked for
            # and the route it runs on stay, no end, call, delegation, turn, start or process of its earlier run.
            entry.update({key: item[key] for key in ("route", "observed_route", "review", "dag") if key in item},
                         resumed_at=moment, resumes=min(int(item.get("resumes", 0)) + 1, RESUME_LIMIT), first_started_at=first_start(item))
        record["children"] = [item for item in record["children"] if item["subagent_id"] != subagent_id] + [entry]
        return True

    added = _update(omh_home, root, add, now=moment)
    wall = time.time()
    if wall - _pruned_at[0] > PRUNE_INTERVAL_SECONDS:
        _pruned_at[0] = wall
        prune_ledgers(omh_home, now=wall)
    return added


def observe_delegate_call(kwargs: dict[str, object], *, now: float | None = None) -> bool:
    """`post_tool_call` for `delegate_task`: tie each child to its call, task index and delegation."""
    if kwargs.get("tool_name") != "delegate_task":
        return False
    session = _text(kwargs.get("session_id"))
    result = kwargs.get("result")
    try:
        payload = json.loads(result) if isinstance(result, str) else result
    except (ValueError, RecursionError):
        ledger_declines["call_result_unreadable"] += 1
        return False
    if not session or not isinstance(payload, dict):
        return False
    moment = time.time() if now is None else now
    homes = _homes(kwargs)
    if homes is None:
        return False
    omh_home, hermes_home = homes
    root = root_session(session, hermes_home)
    args = kwargs.get("args", kwargs.get("tool_input"))
    if isinstance(args, dict) and str(args.get("action")).strip().lower() == "stop":
        segments = _kanban_board_reader.conversation_session_ids
        target, here, asker = _text(args.get("subagent_id")), this_process() or {}, {session, *segments(hermes_home, session)}
        over = payload.get("status") == "dismissed" or "No live subagent" in str(payload.get("error"))

        def ask(record: dict[str, Any]) -> bool:
            child = next((item for item in record["children"] if item["subagent_id"] == target), None)
            if child is None:
                return False
            child["stop_asked_at"] = moment
            # An end only for the child's own parent in the process it ran in: Hermes says the same of a working child
            # to a sibling, and to another process.
            ran_in = child.get("host") or here
            if (over and "stop" not in child and child["parent_session_id"] in asker
                    and all(ran_in.get(key) == here.get(key) for key in ("pid", "machine"))):
                child["stop"] = {"status": NOT_RUNNING, "observed_at": moment, "duration_ms": None}
            return True

        return any([_update(omh_home, owner, ask, now=moment)
                    for owner in sorted({root, *segments(hermes_home, root)})])
    call_id = _text(kwargs.get("tool_call_id"))
    turn = _text(kwargs.get("turn_id"))
    def unbound(child: Mapping[str, Any]) -> bool:  # an old receipt Hermes `replayed` says nothing of a run continued since
        return "call_id" not in child and not (payload.get("replayed") and "resumed_at" in child)

    if payload.get("status") == "dispatched" and isinstance(payload.get("subagent_ids"), list):
        order = [_text(item) for item in payload["subagent_ids"]]
        main_id = _text(payload.get("delegation_id"))
        by_index: dict[int, str] = {}
        for unit in payload.get("units") if isinstance(payload.get("units"), list) else []:
            if isinstance(unit, dict) and isinstance(unit.get("task_indexes"), list):
                for index in unit["task_indexes"]:
                    if isinstance(index, int) and not isinstance(index, bool):
                        by_index[index] = _text(unit.get("delegation_id"))
        # The ids are of the tasks that started; a refused one keeps its place in the call and in the stored result.
        refused = {entry.get("task_index") for entry in payload.get("refused") or () if isinstance(entry, dict)}
        places = sorted(by_index) if len(by_index) == len(order) else [
            index for index in range(len(order) + len(refused)) if index not in refused]
        call = {"call_id": call_id, "session_id": session, "turn_id": turn, "observed_at": moment,
                "mode": "background", "task_count": len(order),
                "delegation_ids": sorted({main_id, *by_index.values()} - {""})}

        def bind(record: dict[str, Any]) -> bool:
            record["calls"].append(call)
            for index, subagent_id in zip(places, order):
                for child in record["children"]:
                    if subagent_id and child["subagent_id"] == subagent_id and unbound(child):
                        # `place`: an older OMH counted a `task_index` without the refused tasks.
                        child.update(call_id=call_id, task_index=index, place=index,
                                     delegation_id=by_index.get(index) or main_id)
            return True

        return _update(omh_home, root, bind, now=moment)
    results = payload.get("results")
    if not isinstance(results, list):
        return False
    count = len(results)
    duration = _number(kwargs.get("duration_ms")) or 0.0
    since = moment - duration / 1000.0 - 2.0
    call = {"call_id": call_id, "session_id": session, "turn_id": turn, "observed_at": moment,
            "mode": "sync", "task_count": count, "delegation_ids": []}

    def bind_sync(record: dict[str, Any]) -> bool:
        record["calls"].append(call)
        started = sorted(
            (child for child in record["children"]
             if child["parent_session_id"] == session and unbound(child)
             and (not turn or child["parent_turn_id"] == turn) and since <= child["started_at"] <= moment),
            key=lambda child: child["started_at"],
        )
        # A current Hermes names each helper in its result (a refused task had none). An older one builds a call's children
        # one by one in task order, and each one's `subagent_start` fires as it is built; an exact count makes that the task order.
        named = {item["subagent_id"]: item for item in record["children"] if unbound(item)}
        pairs = [(named[name], index) for index, name in names.items() if name in named] if any(names.values()) else (
            list(zip(started, sorted(entries))) if len(started) == count else [])
        for child, index in pairs:
            entry = entries[index]
            child.update(call_id=call_id, task_index=index, place=index)
            if observed := valid_observed_route(entry.get("route")):
                child["observed_route"] = observed
            if ended := exit_of(entry):
                child["exit"] = ended
            if was_continued(child) or entry.get("status") and not has_own_stop(child):
                child["stop"] = _call_end(entry, moment)
        if not pairs:
            ledger_declines["sync_children_unpaired"] += 1
        return True

    # Hermes 0.22.5+ reports, per task, where a backend-routed child ran, and how each one ended.
    entries = result_entries(payload)
    names = {index: _text(entry.get("subagent_id")) for index, entry in entries.items()}

    return _update(omh_home, root, bind_sync, now=moment)


def observe_subagent_stop(kwargs: dict[str, object], *, now: float | None = None) -> bool:
    child = _text(kwargs.get("child_session_id"))
    parent = _text(kwargs.get("parent_session_id"))
    if not child or not parent:
        ledger_declines["stop_missing_identity"] += 1
        return False
    moment = time.time() if now is None else now
    homes = _homes(kwargs)
    if homes is None:
        return False
    omh_home, hermes_home = homes
    if _text(kwargs.get("child_status")) != "timeout" and _resumed_now(hermes_home, child):
        return False
    root = root_session(parent, hermes_home)
    stop = _stop_of({"status": kwargs.get("child_status"), "observed_at": moment, "duration_ms": kwargs.get("duration_ms"),
                     "tools": kwargs.get("tool_call_history")})

    def close(record: dict[str, Any]) -> bool:
        for entry in record["children"]:
            if entry["child_session_id"] == child and was_continued(entry):
                # It names no run, and a batch reports late: kept for when nothing of the child runs any more.
                entry["told"] = max(stop, entry.get("told", stop), key=_against)
                break
            if entry["child_session_id"] == child and not has_own_stop(entry):
                entry["stop"] = stop
                return True
        # A stop naming a session no start named: the child's id moved (compaction) or its start was lost.
        record["unjoined_stops"].append({"child_session_id": child, **stop})
        return True

    return _update(omh_home, root, close, now=moment)


def _against(stop: Mapping[str, Any]) -> tuple[bool, int, bool, bool]:
    """How much an end speaks against a helper of which nobody knows which run it ended, so that the worst one counts: it failed,
    it ran tools but no check (`verify_ran`; one that only declared checks accept is in between), it says which tools it ran, it is not only its call's."""
    tools = tools_of(stop.get("tools"))
    unchecked = sum(not _dag_run.verify_ran(tools, declared) for declared in (False, True)) if tools else 0
    return stop["status"] != "completed", unchecked, bool(tools), not stop.get("of_call")


def _resumed_now(hermes_home: Path | None, child_session: str) -> bool:
    """Whether Hermes' own record says it resumed this child by itself and that run is not over: a stop told now is of
    the run before, whose batch reports late. (A run that timed out can keep its record open after its stop.)"""
    return bool(hermes_home and read_rows(
        Path(hermes_home) / "state.db",
        "SELECT 1 FROM resumable_subagents WHERE json_valid(record_json) "
        "AND json_extract(record_json, '$.session_id') = ? AND (state = 'running' "
        "AND json_extract(record_json, '$.run_origin') = 'auto' OR state = 'claimed' "
        "AND json_extract(record_json, '$.auto_claim'))", (child_session,)))


def first_start(child: Mapping[str, Any]) -> float:
    """When the child was made, however often it was continued since."""
    return child.get("first_started_at", child["started_at"])


def _run_order(child: Mapping[str, Any]) -> tuple[int, float]:
    """Which record of one child is of its later run: the one continued more often, whatever the clock said."""
    return child.get("resumes", 0), child["started_at"]


def has_own_stop(child: dict[str, Any]) -> bool:
    """Whether Hermes reported this child's end; `NOT_RUNNING` is only inferred, and any report outranks it."""
    return child.get("stop", {}).get("status", NOT_RUNNING) != NOT_RUNNING


def has_own_notice(child: dict[str, Any]) -> bool:
    """Whether that end is told of this child's present run: not of its whole call (a notice of the child says more, and
    what it ran), nor on one an older OMH continued, where it can be the run's before."""
    return has_own_stop(child) and not child["stop"].get("of_call") and ("place" in child or not was_continued(child))


def was_continued(child: Mapping[str, Any]) -> bool:
    """Whether a call started this child's present run. A resume by Hermes itself has no turn and no call."""
    return "resumed_at" in child and bool(child.get("parent_turn_id") or child.get("call_id"))


def result_entries(stored: object) -> dict[int, dict[str, Any]]:
    """The entries of a delegation's result by task index; a single task's own result is task 0."""
    try:
        stored = json.loads(stored) if isinstance(stored, str) else stored
    except (ValueError, RecursionError):
        return {}
    listed = stored.get("results") if isinstance(stored, dict) else None
    entries: dict[int, dict[str, Any]] = {}
    for position, entry in enumerate(listed if isinstance(listed, list) else [stored]):
        if isinstance(entry, dict):
            index = entry.get("task_index")
            entries[index if isinstance(index, int) and not isinstance(index, bool) else position] = entry
    return entries


def _call_end(entry: Mapping[str, Any], moment: float) -> dict[str, Any]:
    """The stop of a child, as the result of its call says it."""
    ran = _number(entry.get("duration_seconds"))
    return _stop_of({"status": entry.get("status"), "observed_at": moment, "tools": entry.get("tool_trace"),
                     "duration_ms": None if ran is None else int(ran * 1000)})


def current_children(state_db: Path | None, children: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The children of a conversation's ledgers, each once as its newest start has it, with what Hermes' stored result
    of a background call (`state.db` ``async_delegations``) says of them: how a dag child ended, before its batch tells
    it or when a crash took the notice, and that a child this call continued is over (`observe_subagent_stop` leaves it open). A failure in it that
    names the child outranks a completed notice, which names no run. Read-only; a store this cannot read, or a row Hermes pruned, adds nothing."""
    newest = {child["subagent_id"]: child for child in sorted(children, key=_run_order)}
    current = sorted(({**child} for child in newest.values()), key=lambda child: child["started_at"])
    # An older OMH's index can be another helper's: it says how an end came, never that there was one.
    units = {child["subagent_id"]: (child["delegation_id"], child.get("place", child.get("task_index") if has_own_stop(child) else None))
             for child in current if child.get("delegation_id")}
    # A resume by Hermes itself has no call that names its unit: Hermes' own record of the child does.
    if resumed := [child["subagent_id"] for child in current if "resumed_at" in child and child["subagent_id"] not in units]:
        units |= {sid: (unit, place) for sid, unit, place in read_rows(state_db, """SELECT subagent_id, json_extract(record_json, '$.unit_id'), json_extract(record_json, '$.task_index')
            FROM resumable_subagents WHERE json_valid(record_json) AND subagent_id IN (SELECT value FROM json_each(?))""", (json.dumps(resumed),)) or () if unit}
    unread = [child for child in current if child["subagent_id"] in units and "waiting_resume" not in child and (
        not has_own_stop(child) or "exit" not in child)]
    ids = sorted({units[child["subagent_id"]][0] for child in unread})
    columns = {str(row[1]) for row in ids and read_rows(state_db, 'PRAGMA table_info("async_delegations")') or ()}
    asked = ", ".join(key if key in columns else "NULL" for key in ("completed_at", "result_json"))
    rows = {row[0]: row[1:] for row in columns and read_rows(
        state_db, f"SELECT delegation_id, state, {asked} "
        "FROM async_delegations WHERE delegation_id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)) or ()}
    for child in unread:
        unit, place = units[child["subagent_id"]]
        state, completed, stored = rows.get(unit, ("unknown", None, None))
        # A finished unit may keep no entry: then its state is all it says.
        entries = result_entries(stored)
        told = next((entry for entry in entries.values() if entry.get("subagent_id") == child["subagent_id"]), entries.get(place))
        entry = told or {"status": state}
        if (ended := exit_of(entry)) and ("unsure" not in child or cut_short({"exit": ended})):
            child["exit"] = ended
        if "unsure" in child or has_own_stop(child) and (child_failure(child) or not failed(entry.get("status")) or entry.get("subagent_id") != child["subagent_id"]):
            continue
        if (told or was_continued(child)) and entry.get("status") not in OPEN_DELEGATIONS:
            seconds = _number(entry.get("duration_seconds"))
            began = child.get("resumed_at") or child["started_at"]
            child["stop"] = _call_end(entry, _number(completed) or (began + seconds if seconds else time.time()))
            child["stop"]["of_call"] = not told
        elif state in OPEN_DELEGATIONS and state != "unknown":  # "not running" was said of one that waits for its turn
            child.pop("stop", None)
    return current


def with_unjoined_stop(
    child: dict[str, Any], stops: Sequence[dict[str, Any]], later: Sequence[str] = ()
) -> dict[str, Any]:
    """``child`` with the newest of ``stops`` (the ``unjoined_stops`` of every segment of the conversation) naming it, or one
    of ``later`` (its continuations), if it has no stop of its own: Hermes names both sessions as they are when a child
    stops, and its rotating compaction can have moved either. A child Hermes resumed (``resumed_at``) takes only a stop
    observed since then; one a call continued (`current_children`) only once it is known not to run any more.
    """
    if has_own_notice(child) or was_continued(child) and "stop" not in child and "lost" not in child:
        return child
    names = {child["child_session_id"], *later}
    # A resumed child is answered only by a stop of the run that resumed it, not one an earlier run left behind.
    since = _number(child.get("resumed_at"))
    found = [stop for stop in stops if stop["child_session_id"] in names
             and (since is None or (_number(stop.get("observed_at")) or 0.0) >= since)]
    found += [child[key] for key, held in (("told", "told" in child), ("stop", has_own_stop(child))) if held]
    stop = max(found, key=lambda item: (*(_against(item) if was_continued(child) else ()), item["observed_at"]), default=child.get("stop"))
    return child if stop is child.get("stop") else {**child, "stop": _stop_of(stop)}


def posted_fingerprint(omh_home: Path, session_id: str) -> str:
    return str(posted_record(omh_home, session_id).get("fingerprint", ""))


def posted_record(omh_home: Path, session_id: str) -> dict[str, Any]:
    """What the last chat post recorded (fingerprint, moment, run phase, counts, closed and seen lanes), or {}."""
    record = read_ledger(omh_home, session_id)
    return dict(record["posted"]) if record else {}


def conversation_posted(omh_home: Path, segments: Sequence[str]) -> dict[str, Any]:
    """The newest `posted_record` among a conversation's segments, the first segment's on a tie, or {}.

    Hermes' rotating compaction moves a conversation to a new session id mid-run;
    what an earlier segment posted speaks for the run until the new one posts.
    """
    return max((posted_record(omh_home, segment) for segment in segments),
               key=lambda posted: posted.get("observed_at") or 0.0, default={})


def _open_counts(value: object) -> dict[str, str]:
    """At most two progress digests. A DAG and the agents beside it can finish on different turns."""
    if not isinstance(value, dict):
        return {}
    return {mode: value[mode] for mode in ("agents", "dag")
            if isinstance(value.get(mode), str) and re.fullmatch(r"[0-9a-f]{16}", value[mode])}


def note_posted(
    omh_home: Path,
    session_id: str,
    fingerprint: str,
    *,
    moment_name: str = "",
    phase: str = "",
    counts: str = "",
    open_counts: dict[str, str] | None = None,
    closed: Sequence[str] = (),
    seen: Sequence[str] = (),
    now: float | None = None,
) -> bool:
    """Record what a reply just carried, so the same graph, or the same counts in a run, is not posted again.

    ``closed`` holds the keys of the lanes whose run an end post closed; a
    later run is made of the lanes not in it. ``seen`` holds the keys of the
    lanes a post has shown, so a node added mid-run is named once.
    """
    moment = time.time() if now is None else now

    def mark(record: dict[str, Any]) -> bool:
        record["posted"] = {
            "fingerprint": fingerprint[:64],
            "observed_at": moment,
            "moment": moment_name if moment_name in POST_MOMENTS else "",
            "phase": phase if phase in RUN_PHASES else "",
            "counts": _text(counts, 64),
            "open_counts": _open_counts(open_counts),
            "closed": [_text(item, 16) for item in closed if _text(item, 16)][-CLOSED_LIMIT:],
            "seen": [_text(item, 16) for item in seen if _text(item, 16)][-SEEN_LIMIT:],
        }
        record["skipped"] = {}
        return True

    return _update(omh_home, session_id, mark, now=moment)


def note_skipped(omh_home: Path, session_id: str, fingerprint: str, reason: str, *, now: float | None = None) -> bool:
    """Record that a changed graph was not posted, and why; the posted fingerprint stays, so a later reply can post it."""
    moment = time.time() if now is None else now

    def mark(record: dict[str, Any]) -> bool:
        current = record.get("skipped") or {}
        if (current.get("fingerprint"), current.get("reason")) == (fingerprint[:64], reason):
            return False
        record["skipped"] = {"fingerprint": fingerprint[:64], "reason": _text(reason, WORD_LIMIT), "observed_at": moment}
        return True

    return _update(omh_home, session_id, mark, now=moment)


def annotate_refused_continue(args: object, result: object, hermes_home: object) -> str | None:
    """A continue Hermes refused for a changed provider, plus the route its own `state.db` row recorded."""
    sid = _text(args.get("subagent_id")) if isinstance(args, dict) and args.get("action") == "continue" else ""
    if not sid or not isinstance(result, str) or "cannot continue on the same backend" not in result:
        return None
    try:
        row = next(iter(read_rows(
            runtime_paths.plugin_home(hermes_home, hermes=True) / "state.db",
            "SELECT model, billing_provider, model_config FROM sessions WHERE json_valid(model_config) "
            "AND json_extract(model_config, '$._subagent_id') = ? ORDER BY started_at DESC LIMIT 1", (sid,)) or ()), None)
        effort = str((json.loads(row[2] or "{}").get("reasoning_config") or {}).get("effort") or "") if row else ""
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError, ValueError, AttributeError):
        return None
    if not row or not row[0]:
        return None
    named = ", ".join(f"{k}={v}" for k, v in (("model", row[0]), ("provider", row[1]), ("reasoning_effort", effort)) if v)
    return (f"{result}\n\nOMH: subagent {sid} ran on {named} (Hermes state.db). Put that route back with "
            "omh_delegate_route set, then call delegate_task continue again.")


# Bind the module after ledger_key exists; handlers survive Hermes' module eviction.
from . import dag_run as _dag_run

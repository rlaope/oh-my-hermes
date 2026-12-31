"""`omh_dag`: a dag-ulw run's graph, kept by OMH and run by the parent agent with Hermes' own `delegate_task`.

The tool validates and records the plan (`dag_run.py`, one DAG core in
`dag_core.py`), says which nodes are ready and how many `delegate_task`
calls the host can take right now, and records the outcome the parent
settles for each node. It runs nothing: every child is Hermes', built by the
parent's own call.

Free slots come from Hermes' own state, read-only: the cap is
``delegation.max_concurrent_children`` (config, then the environment, then
Hermes' default of 10), and the calls in flight are this process's running
units in ``state.db`` ``async_delegations``. A call over the pool would run
blocking, so `ready` never hands out more calls than there are free slots.

Export to external coding owners (`export`) requires the owner to be named
in the request that defined the run: `define` copies the owners that turn's
request named (`named_owner_choice`) into the run, and only a coding node that
names one of them goes out. An earlier request's choice, an `omh chat` or
`omh coding` choice, or a recorded preference counts for nothing, and a node
without a chosen owner stays on `delegate_task`.

On a Docker or SSH terminal a child's `write_file` lands inside that
backend, not on this host. `define` records the backend Hermes resolves
(`terminal_backend`). Before the run's first node goes out, its handoff
root is pinned inside that terminal, under the terminal user's own home
(`backend_root`); with no terminal environment up yet, nothing goes out
and the result says to run one terminal command first. A home that does
not qualify keeps this host's path. `settle` reads the handoff through
Hermes' own live environment for the child (`backend_handoff`), under the
host check's rule; when that cannot be read, the node is accepted with
``handoff_checked: false``, and an interrupted read settles nothing. A
local backend, or one this does not read, keeps the host check alone.
A verify node of a run with goal criteria is read for its ``CRITERION``
lines as well, the same two ways (`read_handoff_criteria`); the record keeps
only each criterion's status word.

With Hermes' `delegation.worktree_isolation` on and a local terminal, each
child would work in a worktree of its own made from the parent's HEAD,
without the earlier nodes' edits. `define` is then refused
(`worktree_isolation_on`), and for a run defined before, `ready` hands out no
`delegate_task` call and `status` says why (`worktree_isolation_on`).

A run the person paused from the OMH TUI (`dag_pause`, never an action of
this tool) hands out nothing here: `ready`, and the hand-out a settle, a
repair or an extend ends with, return no call, no export and no parent-lane
node (`dag_run.offerable`), `export` is refused, and every reply says the
run is paused and how the person resumes it (`dag_run.paused_say`). A node
whose child the person stopped is refused by `settle`. The tool has no
action that lifts the pause: that is the person's key.

A call that wrote a run's record ends with one `dag.changed` event to the
Hermes Desktop pane through Hermes' own plugin event API (`desktop_events`):
the run's session key, run id and session id, nothing else. A call that wrote
nothing sends none, and the answer is the same bytes with or without it.
"""
from __future__ import annotations

import base64
import binascii
from collections.abc import Collection, Mapping, Sequence
import hashlib
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shlex
import sqlite3
import stat
import time
from typing import Any

from .. import dag_run, dag_workspace, omh_identities as _omh_identities, runtime_paths
from ..capability_off import default_build_owner
from ..delegation_graph import closing_usage, run_usage_text
from ..delegation_ledger import exit_of, oneshot_children_spawned, read_ledger, with_unjoined_stop
from ..delegation_snapshot import dag_added_clause, shown_lanes
from ..desktop_events import send_dag_changed
from ..delegation_backend_mode import (
    DEFAULT_BACKEND,
    Quoted,
    _Unsupported,
    category_local_options,
    category_options,
    delegation_section,
    is_local_option,
    read_backend_mode,
)
from ..delegation_routing import _config_path, _read_config_snapshot, read_delegation_settings, read_session_provider
from ..hermes_delegation import effective_mixture_category_chains, load_model_provider_routes, resolve_provider_model
from ..host_observation import host_session_id
from ..host_process import process_alive
from .. import kanban_dag_evidence
from ..kanban_dag_guard import worker_binding
from ..local_deliverable import open_workspace_file, workspace_file_stamp
from ..named_owner_choice import turn_owners
from .. import user_owner_ids
from ..user_owner_ids import configured_owner_ids
from ..sqlite_readonly import connect_readonly
from . import evidence_tool
from .lsp_nav_tool import _workspace_root

DEFAULT_MAX_CONCURRENT_CHILDREN = 10  # Hermes' `_DEFAULT_MAX_CONCURRENT_CHILDREN` (tools/delegate_tool_config.py)
# Hermes' default for `delegation.oneshot_max_children`: a finite one-shot session gets this many children at most.
DEFAULT_ONESHOT_MAX_CHILDREN = 2
MAX_CONCURRENT_ENV = "DELEGATION_MAX_CONCURRENT_CHILDREN"
UNREAD_SLOTS = 1  # when Hermes' state cannot be read: one call at a time, never a guessed wider wave
ACTIVE_UNIT_STATES = ("running", "stalling")
_UNIT_SUFFIX = re.compile(r"-\d+$")
# The owners are the executor table's, held equal by `tests/test_dag_tool.py`. An external coding CLI spends the
# person's money and quota, so a choice counts only for the request it was made in: the run keeps the owners its
# defining request named, and a later run asks again.
EXTERNAL_OWNERS = dag_run.EXTERNAL_OWNERS
SPAWN_PLAN_THRESHOLD = 4  # `fanout_contracts.FANOUT_SPAWN_PLAN_THRESHOLD`, held by the same test
SPAWN_PLAN_FIELDS = ("why_parallel", "why_not_single_unit", "independence", "expected_evidence_shape")
# A call that names no run, before this conversation has one: the next call to make, never only a refusal.
NO_RUN_YET_SAY = (
    "No DAG run in this conversation yet. A DAG request starts with omh_dag action=define; the calls it "
    "returns carry the node markers the run view draws. Do not dispatch delegate_task for it before define."
)
# Hermes terminal backends where a child's files land out of this host's sight: a container, or another machine.
REMOTE_BACKENDS = ("docker", "ssh")
BACKEND_READ_SECONDS = 10  # the one `test` a settle runs there; a backend that has not answered by then is unread
# One line per verdict, as Hermes' own probe echoes them (`ShellFileOperations._probe_regular_file`): a shell that did
# not run prints none of them, so it is never taken for a missing file.
_HANDOFF_FILE, _HANDOFF_LINK, _HANDOFF_NONE = "OMH_HANDOFF_FILE", "OMH_HANDOFF_LINK", "OMH_HANDOFF_NONE"
# A verify node's criterion lines as a Docker or SSH terminal takes them: `dag_run.criterion_lines` in shell (NUL made
# SOH so grep reads text, the lines naming the marker, cut, the last kept), in the C locale so invalid UTF-8 is just
# bytes, with flags BusyBox, GNU and BSD share. The result comes back base64, so no byte of the file (an escape, a CR,
# invalid UTF-8) is changed or stripped by the terminal on its way: this host decodes the very bytes it would have read.
# POSIX sh has no pipefail, so each stage reports its own exit status on fd 3, and the pipe ends with one
# `_CRITERION_END` line naming them (`OMH_CRITERIA_END h0 t0 g1 c0 l0 b0`), printed after every stage has exited.
# `criterion_stages_passed` judges it here: a read without it, one Hermes timed out, or one that exited non-zero is
# unread, since a cut-short read could have lost the line that overrides an earlier one. Every tool runs as `command`:
# Hermes sources the login shell's functions and aliases (with `expand_aliases` on) before each command, and an alias
# such as `grep --color=always` or a function named `head` must not change what is read.
_CRITERION_END = "OMH_CRITERIA_END"
_CRITERION_STAGES = (
    ("h", f"command head -c {dag_run.MAX_HANDOFF_READ_BYTES} PATH"), ("t", "LC_ALL=C command tr '\\000' '\\001'"),
    ("g", "LC_ALL=C command grep -F CRITERION"), ("c", f"LC_ALL=C command cut -c 1-{dag_run.CRITERION_LINE_BYTES}"),
    ("l", f"command tail -n {dag_run.CRITERION_LINES_KEPT}"), ("b", "command base64"),
)
# A stage's exit statuses that count as success: grep's 1 is no matching line, a successful read with zero lines.
_STAGE_SUCCESS = {name: ("0", "1") if name == "g" else ("0",) for name, _command in _CRITERION_STAGES}
_BASE64_LINE = re.compile(r"[A-Za-z0-9+/=]+")


def criterion_pipe(quoted: str) -> str:
    """The shell that prints a handoff's criterion lines base64, then one `_CRITERION_END` line with every stage's
    exit status (`criterion_stages_passed`)."""
    stages = " | ".join(f"{{ {command.replace('PATH', quoted)}; command echo {name}$? >&3; }}"
                        for name, command in _CRITERION_STAGES)
    return "( exec 4>&1; omh_s=$( { " + stages + f" >&4; }} 3>&1 ); command echo {_CRITERION_END} $omh_s ); "


def criterion_stages_passed(words: list[str]) -> bool:
    """Whether a `_CRITERION_END` line's statuses (``h0 t0 g1 ...``) name each stage once, each with a success."""
    statuses = {word[:1]: word[1:] for word in words}
    return (len(words) == len(_CRITERION_STAGES) and set(statuses) == set(_STAGE_SUCCESS)
            and all(statuses[name] in passed for name, passed in _STAGE_SUCCESS.items()))


# What a run on a Docker or SSH terminal says, each time, while no environment is up to find its handoff root in.
# Same turn: on a session-isolated Docker terminal a later turn may get another task id, and so another environment.
TERMINAL_FIRST = ("No node was handed out: the children write their handoff files in the {backend} terminal, and "
                  "none is up yet to find where. In this same turn, run one terminal command there (for example "
                  "`pwd`; a file tool brings it up too), then call omh_dag action=ready.")
TERMINAL_INTERRUPTED = ("No node was handed out: reading where the children write their handoff files in the {backend} "
                        "terminal was interrupted. Call omh_dag action=ready again.")
# Hermes' `delegation.worktree_isolation` gives each delegated child its own git worktree and branch from the parent's
# HEAD (`tools/subagent_worktree.py`). A dag run's dependents and its verify node read the earlier nodes' edits from
# one shared tree, so with it on a verify node could pass a tree without the work: `define` is refused and `ready`
# hands out nothing. OMH never writes the setting.
WORKTREE_ISOLATION_WHY = (
    "DAG needs its delegated nodes to share one worktree, and this profile turns on Hermes' "
    "delegation.worktree_isolation: each node would start from the last commit without the earlier nodes' edits, so "
    "the verify node could pass a tree without the work. Ask the person to turn it off for this profile with "
    "`hermes config set delegation.worktree_isolation false` (or in the profile's config.yaml); OMH never changes it.")
WORKTREE_ISOLATION_REFUSED = WORKTREE_ISOLATION_WHY + " Then define the run again, or do the work without DAG."
WORKTREE_ISOLATION_HELD = "No node was handed out: " + WORKTREE_ISOLATION_WHY + " Then call omh_dag action=ready."
# The same hold in a wave where a fast run's parent check did go out: only the children wait.
WORKTREE_ISOLATION_CHILDREN_HELD = ("No delegate_task call was handed out: " + WORKTREE_ISOLATION_WHY
                                    + " Then call omh_dag action=ready.")
# The plain scalars PyYAML (YAML 1.1) reads as false or as a zero number. Hermes reads the key with `bool()`, so every
# other value is on: a quoted one ('false' too), `y`, `enabled`, `1.0`, a non-empty list or mapping.
_YAML_FALSE = ("false", "False", "FALSE", "no", "No", "NO", "off", "Off", "OFF")
_YAML_ZERO = re.compile(r"[-+]?(?:0[0_]*|0x[0_]+|0b[0_]+|0[0_]*\.[0_]*(?:[eE][-+][0-9]+)?|\.[0_]+(?:[eE][-+][0-9]+)?)")
_HOME_LINE, _HOME_UNUSABLE = "OMH_BACKEND_HOME=", "OMH_BACKEND_HOME_UNUSABLE"
# A home a handoff root may sit in: absolute, plain characters, and not one of the temp directories every user can
# write, where another user could plant a handoff file.
_HOME_PATH = re.compile(r"(?:/[A-Za-z0-9._@+-]+)+")
_SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm", "/private/tmp", "/private/var/tmp")
# What a shell can glue to a line of its output, stripped before a verdict is read, as Hermes strips it
# (`file_operations_common._strip_terminal_fence_leaks`): OSC sequences, Hermes' fence markers, CSI sequences, BEL.
_TERMINAL_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|'?\x07?__HERMES_FENCE_[A-Za-z0-9]+__\x07?'?|\x1b\[[0-?]*[ -/]*[@-~]|\x07")

_ACTIONS = ("define", "ready", "settle", "repair", "extend", "status", "cancel", "export")

OMH_DAG_SCHEMA = {
    "name": "omh_dag",
    "description": (
        "Keep a dag-ulw run: small nodes the parent dispatches via delegate_task. define records nodes "
        "(id, label, category, prompt with TASK / DELIVERABLE / SCOPE / VERIFY / STOP WHEN, depends_on, "
        "write_scope, role, owner, local, read_only, identity, review_focus, forbidden, stop) and refuses cycles, unknown or self-edges, write scopes shared without an edge, more "
        "than 48 nodes, and prompts naming none of the markers; a one-shot session caps nodes at "
        "delegation.oneshot_max_children. Lint is advice. ready returns delegate_task calls per category "
        "within the free slots: route each via omh_delegate_route, then delegate_task unchanged. After each "
        "child, read the node's handoff and settle it accepted, failed or blocked; a child saying it is "
        "blocked is blocked, never accepted. A still-running wait may settle parked with "
        "handle and wake_at (future UTC ISO-8601 or epoch, within 24h); ready reoffers it then, at most three parks. "
        "A child whose handoff starts a line with ESCALATE: settles escalated with the question as reason; the node is "
        "offered again one category up (quick, unspecified-low, unspecified-high, ultrabrain), at most twice. "
        "settle returns what is next. fast (define): a small graph keeps its verify node for you to run, so it "
        "never goes to delegate_task. settles (settle): several nodes at once, all or none. repair adds nodes "
        "for a failed "
        "node, two cycles by default. extend adds missing work twice after success or new "
        "independent work once when continuation.available. Report remaining gaps. criteria (define, extend): the "
        "goal's checkable outcomes, each met only by a verify node's handoff line. Relay any `say` once."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(_ACTIONS)},
            "run": {"type": "string", "description": "Short lowercase run id (a-z, 0-9, -)."},
            "name": {"type": "string"},
            "goal": {"type": "string", "description": "define: the run's goal, one line."},
            "criteria": {"type": "array", "items": {"type": "object", "properties": {
                "id": {"type": "string"}, "text": {"type": "string"},
                "check": {"type": "string", "description": (
                    "One allowlisted command. During verify, run omh_gather_evidence(commands=[check]) "
                    "at workspace root and require a pass before settle.")},
                "control": {"type": "string", "description": "Pair check via omh_gather_evidence.behavior."},
                "waived": {"type": "string", "description": "Instead of check, explain why no command can prove it."}}},
                "description": "define/extend: the state the person asked for, not that a check ran or was reported."},
            "nodes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "label": {"type": "string"},
                        "category": {"type": "string", "enum": list(dag_run.CATEGORIES)},
                        "prompt": {"type": "string"},
                        "depends_on": {"type": "array", "items": {"type": "string"}},
                        "write_scope": {"type": "array", "items": {"type": "string"}},
                        "role": {"type": "string", "enum": list(dag_run.ROLES)},
                        "owner": {"type": "string", "pattern": "^[a-z][a-z0-9-]{1,31}$",
                                  "description": "Coding owner: built-in or configured id."},
                        "local": {"type": "boolean",
                                  "description": "True requires an eligible local model_map option for inference, "
                                                 "even for verify. It does not control where shell commands run."},
                        "read_only": {"type": "boolean"},
                        "identity": {"type": "string",
                                     "description": "Optional identity reference: builtin:<name> or custom:<name>."},
                        "review_focus": {"type": "string", "description": "What the parent will look for when it "
                                                                          "reads this node's work."},
                        "forbidden": {"type": "array", "items": {"type": "string"}},
                        "stop": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["id", "label", "category", "prompt"],
                },
            },
            "node": {"type": "string",
                     "description": "settle / repair: the node id. extend: the node whose check found the gap. "
                                    "ready: a parked node whose wait ended."},
            "outcome": {"type": "string", "enum": list(dag_run.OUTCOMES)},
            "settles": {"type": "array",
                        "items": {"type": "object", "properties": {
                            "node": {"type": "string"},
                            "outcome": {"type": "string", "enum": list(dag_run.BATCH_OUTCOMES)},
                            "reason": {"type": "string"},
                            "provider_error": {"type": "boolean"}}},
                        "description": "settle: several nodes at once, all applied together or none."},
            "fast": {"type": "boolean",
                     "description": "define, opt-in: a small graph whose verify node you run yourself."},
            "strict_checks": {"type": "boolean",
                              "description": "Each criterion needs an allowlisted check or waived reason."},
            "max_repair_cycles": {
                "type": "integer",
                "minimum": dag_run.MAX_REPAIR_CYCLES,
                "maximum": dag_run.MAX_REPAIR_CYCLES_LIMIT,
                "description": "define, opt-in: per-run repair cycle cap.",
            },
            "strategy": {"type": "string",
                         "description": "repair: what changed from the failed approach."},
            "reason": {"type": "string"},
            "handle": {"type": "string", "maxLength": dag_run.MAX_HANDLE_CHARS,
                       "description": "settle parked: the still-running background process or CI run handle."},
            "wake_at": {"type": ["string", "number"],
                        "description": "settle parked: UTC ISO-8601 or epoch; future, at most 24 hours ahead."},
            "provider_error": {
                "type": "boolean",
                "description": "settle failed: the child died on a provider error (an HTTP 400, no model call).",
            },
            "owner": {"type": "string", "pattern": "^[a-z][a-z0-9-]{1,31}$",
                      "description": "export: a coding owner named in the run's request."},
            "spawn_plan": {"type": "object"},
            "carry_forward": {"type": "string", "description": (
                "define, opt-in: base revision; unchanged nodes an earlier run of this goal accepted at it are "
                "carried, not rerun. Verify still runs.")},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}


def omh_dag_handler(args: Mapping[str, object], **kwargs: object) -> str:
    """The tool's answer; when the call wrote the run's record, one `dag.changed` event to the Desktop pane after it.

    Whether the call wrote is read off the record file itself (`_stamp` before and after: every write replaces it),
    so each action that writes is covered by the same rule and a call that wrote nothing sends nothing. The answer
    is built first and returned as it is: the event never changes it. A call that raises after its write still
    sends: the record changed whatever became of the answer.
    """
    watched: list[tuple[Path, str, str, tuple[int, int, int] | None]] = []
    changed = False
    try:
        answer = _answer(args, kwargs, watched)
    finally:
        for path, run, session_id, before in watched:
            if _stamp(path) != before:
                changed = True
                send_dag_changed(path.parent.name, run, session_id)
    # A refusal or a later decision supersedes a settlement. Reading status never arms the stop check.
    if not _BUNDLE_IMPORT_FAILURE and args.get("action") != "status":
        session = host_session_id(dict(kwargs))
        _nudge_budget.take_settlement(session)
        if changed and args.get("action") == "settle":
            result = json.loads(answer)
            if result.get("status") == "ok" and result.get("settled") and not result.get("next_refused"):
                _nudge_budget.note_settlement(session, path, run)
    return answer


def _stamp(path: Path) -> tuple[int, int, int] | None:
    """The record file's identity: `dag_run.write_run` replaces the file, so a write changes it. None: no file."""
    try:
        status = os.stat(path)
    except OSError:
        return None
    return status.st_ino, status.st_mtime_ns, status.st_size


def _answer(args: Mapping[str, object], kwargs: Mapping[str, object],
            watched: list[tuple[Path, str, str, tuple[int, int, int] | None]]) -> str:
    """``watched`` gets the record file this call may write, its run and session ids, and its stamp before the call
    (`omh_dag_handler`)."""
    action = str(args.get("action", ""))
    if action not in _ACTIONS:
        return _refused(action, "invalid_action", f"Use one of: {', '.join(_ACTIONS)}.")
    if _BUNDLE_IMPORT_FAILURE:
        return _refused(action, "omh_dag_unavailable", "This install cannot keep a dag run.",
                        detail=f"bundle_module_unimportable:{_BUNDLE_IMPORT_FAILURE}")
    try:
        session_is_delegated = _nudge_budget.session_is_delegated
        reading_session_id = _runtime_reader.reading_session_id
        conversation_session_ids = _kanban_board_reader.conversation_session_ids
    except AttributeError:
        return _refused(action, "omh_dag_unavailable", "This install cannot keep a dag run.",
                        detail="bundle_module_incomplete")
    try:
        session = host_session_id(dict(kwargs))
        hermes_home = runtime_paths.default_hermes_home()
        omh_home = runtime_paths.default_omh_home()
        if session and session_is_delegated(session, omh_home=str(runtime_paths.plugin_home(None))):
            return _refused(action, "called_from_child", "A node's own child cannot define or settle the run.")
        durable = reading_session_id(hermes_home, session)
        if not durable:
            return _refused(action, "session_required", "A dag run needs a named chat session.")
        segments = sorted({durable, *conversation_session_ids(hermes_home, durable)})
        now = time.time()
        limits, ignored = dag_limits(hermes_home)
        # The lanes this conversation's chat posts showed, so a status line names a node added since then once.
        shown = shown_lanes(omh_home, segments)
        # The parent's own task id, whose terminal environment its children share (`backend_root`).
        task = str(kwargs.get("task_id") or "default")
        live = configured_owner_ids(omh_home) if action != "cancel" else frozenset()
        if action == "define":
            try:
                defined = dag_run.valid_id(args.get("run"), "invalid_run_id", "")
            except dag_run.DagRefusal:
                defined = ""  # `_define` refuses it by name and writes nothing
            if defined:
                path = dag_run.record_path(omh_home, durable, defined)
                watched.append((path, defined, durable, _stamp(path)))
            return _define(args, omh_home, hermes_home, durable, segments, now, shown, task, limits=limits,
                           ignored=ignored, chosen=turn_owners(session), live=live)
        found = _find(omh_home, segments, args.get("run"))
        if found is None:
            requested = args.get("run")
            if not requested:
                return _refused(action, "run_not_found", NO_RUN_YET_SAY)
            try:
                named = dag_run.valid_id(requested, "invalid_run_id", "")
            except dag_run.DagRefusal:
                named = ""
            if named:
                for segment in segments:
                    _definition_record(dag_run.record_path(omh_home, segment, named), segment)
            return _refused(action, "run_not_found", "No dag run by that id in this conversation; define it first.")
        record, path = found
        session_id = _validated_run_session(record)
        if session_id not in segments or path != dag_run.record_path(omh_home, session_id, record["run"]):
            return _refused(action, "dag_store_unreadable", "The dag run record does not match its location.")
        watched.append((path, record["run"], session_id, _stamp(path)))
        # Read before anything changes: a detector that cannot answer refuses the call with the record untouched.
        budget = oneshot_budget(hermes_home, segments) if action in ("ready", "settle", "repair", "extend") else None
        with dag_run.locked(path):
            # Retention can prune the run and another define can reuse its id after _find.
            current = _definition_record(path, session_id)
            if current is None or current["defined_at"] != record["defined_at"]:
                return _refused(action, "run_not_found", "The selected dag run was removed or replaced.")
            record = current
            children = _children(omh_home, segments, hermes_home)
            derived = derive_for_dispatch(record, children, now, omh_home)
            if (record.get("continuations") and action in ("status", "export", "ready", "repair")
                    and dag_run.run_state(record, derived) in ("running", "needs_repair")):
                try:
                    if action in ("status", "export"):
                        budget = oneshot_budget(hermes_home, segments)
                    _continuation_guard(record, derived, hermes_home, children,
                                        _wave_budget(record, derived, budget, now, limits=limits))
                except dag_run.DagRefusal as refusal:
                    if action != "status":
                        raise
                    return _result(action, record, derived, shown, say=refusal.say, now=now, limits=limits,
                                   ignored=ignored, spent=(hermes_home, children),
                                   extra={"next_refused": {"reason": refusal.reason, "say": refusal.say}})
            if action == "status":
                # As `ready` would split them: a coding node the chosen owner takes is no delegate_task call.
                offered = dag_run.offerable(record, derived, now, limits=limits)
                exports, unavailable, owner_say = _owner_exports(record, derived, offered, live)
                coding = [node_id for entry in exports for node_id in entry["nodes"]]
                coding.extend(unavailable)
                say = ""
                if _isolation_holds(record, offered, coding, hermes_home):
                    say = (WORKTREE_ISOLATION_CHILDREN_HELD if dag_run.parent_lane_open(record)
                           else WORKTREE_ISOLATION_HELD)
                say = " ".join(part for part in (say, _export_say(exports), owner_say) if part)
                status_oneshot: int | None = None
                status_spend_block = ""
                state = dag_run.run_state(record, derived)
                # A repair inside a continuation already passed _continuation_guard above.
                if state == "stopped" or (state == "needs_repair" and not record.get("continuations")):
                    try:
                        status_budget = oneshot_budget(hermes_home, segments)
                    except dag_run.DagRefusal as refusal:
                        status_spend_block = refusal.reason
                    else:
                        status_oneshot = _wave_budget(record, derived, status_budget, now, limits=limits)
                    if state == "stopped" and not status_spend_block:
                        status_spend_block = _spend_blocked_reason(hermes_home, record, children)
                return _result(action, record, derived, shown, say=say, extra=_export_fields(exports), unavailable=unavailable,
                               now=now, limits=limits, ignored=ignored, spent=(hermes_home, children),
                               oneshot_remaining=status_oneshot, spend_blocked_reason=status_spend_block)
            if action == "cancel":
                # Derive reports a cancelled run's running nodes as `cancelled`, so the live children are
                # read with the mark lifted: a repeated cancel names the same children the first one did.
                unmarked = {**record, "cancelled_at": None}
                live = dag_run.running_children(unmarked, dag_run.derive(unmarked, children, now), now)
                if record.get("cancelled_at") is None:
                    for node in record["nodes"]:
                        for attempt in node["attempts"]:
                            dag_workspace.discard(record, attempt)
                    record["cancelled_at"] = now
                    record["updated_at"] = now
                    dag_run.write_run(path, record)
                derived = derive_for_dispatch(record, children, now, omh_home)
                if live:
                    named = ", ".join(
                        f"{row['id']} as subagent {row['subagent_id']} ({dag_run.age_text(row['open_for_s'])} open)"
                        for row in live)
                    say = (
                        f"The run is cancelled. {len(live)} {'child is' if len(live) == 1 else 'children are'} "
                        f"still running ({named}) and finish on their own unless stopped; stop each with "
                        "delegate_task action=stop if it should not finish. The cancelled run never settles them.")
                else:
                    say = ("The run is cancelled. No child is still running.")
                return _result(action, record, derived, shown, say=say,
                               extra={"still_running": live} if live else None,
                               now=now, limits=limits, ignored=ignored, spent=(hermes_home, children))
            if action == "ready":
                if args.get("node") is not None:
                    # The watcher the parent armed for a parked node ended: its node goes out now, not at wake_at.
                    woken = dag_run.valid_id(args.get("node"), "invalid_node_id",
                                             "ready takes a node only to end a parked node's wait early.")
                    changed, late = dag_run.wake(record, derived, woken, now, args.get("handle"))
                    if changed:
                        record["updated_at"] = now
                        dag_run.write_run(path, record)
                        derived = derive_for_dispatch(record, children, now, omh_home)
                    return _ready(action, record, path, derived, children, omh_home, hermes_home, now, shown,
                                  task=task, live=live, budget=budget, limits=limits, ignored=ignored, note=late)
                return _ready(action, record, path, derived, children, omh_home, hermes_home, now, shown, task=task, live=live,
                              budget=budget, limits=limits, ignored=ignored)
            if action == "settle":
                backend = record.get("backend")
                if args.get("settles") is not None:
                    if args.get("node") is not None or args.get("outcome") is not None:
                        raise dag_run.DagRefusal(
                            "invalid_settles",
                            "settle takes either one node (node and outcome) or a batch (settles), not both: call "
                            "each separately.")
                    return _batch_settle(args, record, path, derived, children, omh_home, hermes_home, now, shown,
                                         task=task, live=live, budget=budget, limits=limits, ignored=ignored)
                node = dag_run.valid_id(args.get("node"), "invalid_node_id", "Name the node to settle.")

                def read() -> tuple[bool, str]:
                    # Called by `settle` only once its other checks passed. The child wrote the file under its own
                    # task id, its subagent id; with no child bound, the parent's, whose environment its children share.
                    child = derived[node].get("child") or {}
                    return read_handoff(record, omh_home, node, str(child.get("subagent_id") or task))

                def read_criteria() -> tuple[bool, str, list[str]]:
                    # A verify node of a run with criteria: the same read, with the handoff's CRITERION lines.
                    child = derived[node].get("child") or {}
                    return read_handoff_criteria(record, omh_home, node, str(child.get("subagent_id") or task))

                def check_observed(rec: Mapping[str, Any], vnode: Mapping[str, Any]) -> tuple[str, list[str], dict[str, dict[str, str]]]:
                    ws = str(rec.get("workspace_root") or "") or _workspace_root(task) or os.getcwd()
                    return kanban_dag_evidence.verify_observed_criteria(
                        rec,
                        vnode,
                        omh_home=omh_home,
                        workspace=ws,
                        board=os.environ.get("HERMES_KANBAN_BOARD", "").strip(),
                        task_id=os.environ.get("HERMES_KANBAN_TASK", "").strip(),
                        kanban_run_id=os.environ.get("HERMES_KANBAN_RUN_ID", "").strip(),
                        hermes_home=hermes_home,
                    )

                happened = dag_run.settle(
                    record, derived, node, args.get("outcome"), args.get("reason"), _flag(args.get("provider_error")),
                    read_workspace=dag_workspace.reader(record, omh_home, kanban_dag_evidence),
                    read_handoff=read, now=now, handle=args.get("handle"), wake_at=args.get("wake_at"),
                    read_criteria=read_criteria,
                    verify_observed_criteria=check_observed,
                )
                record["updated_at"] = now
                dag_run.write_run(path, record)
                derived = derive_for_dispatch(record, children, now, omh_home)
                say = ("The child hit a provider error: its node is offered once more on the route's fallback."
                       if happened == "retry" else "")
                if happened == "escalated":
                    higher = next(item for item in record["nodes"] if item["id"] == node)["category"]
                    say = f"Node {node} goes up to {higher}; it is offered again with the question it stopped on."
                if happened == "parked":
                    say = _parked_say(node, record, now, armable=budget is None)
                unread = str(next(item for item in record["nodes"] if item["id"] == node)["attempts"][-1]
                             .get("handoff_unread") or "")
                if happened == "accepted" and unread:
                    say = (f"Node {node} is accepted, but its handoff was not checked: OMH could not read the {backend} "
                           f"terminal the child wrote it in ({unread}). The nodes after it read that file; if it is "
                           "not there, they stop and say so.")
                try:
                    return _ready(action, record, path, derived, children, omh_home, hermes_home, now, shown,
                                  task=task, live=live, say=say, settled={"node": node, "outcome": happened},
                                  budget=budget, limits=limits, ignored=ignored)
                except dag_run.DagRefusal as refusal:
                    # The settle is written: the next-wave refusal is reported beside it, never as a refused settle.
                    return _settled_next_refused(action, record, derived, shown,
                                                 {"node": node, "outcome": happened}, refusal, now=now,
                                                 limits=limits, ignored=ignored, hermes_home=hermes_home,
                                                 children=children, also=say)
            if action == "repair":
                node = dag_run.valid_id(args.get("node"), "invalid_node_id", "Name the failed node to repair.")
                added = dag_run.repair(record, derived, node, args.get("nodes"), now,
                                       oneshot_remaining=_wave_budget(record, derived, budget, now, limits=limits),
                                       owners=_admitted_owners(record), strategy=args.get("strategy"))
                _apply_run_default_build_owner(record, added)
                dag_run.write_run(path, record)
                derived = derive_for_dispatch(record, children, now, omh_home)
                group_node = next(item for item in record["nodes"] if item["id"] == added[0])
                cap = dag_run.repair_limit(record)
                cycle = int(group_node.get("cycle") or 0)
                if cycle == cap:
                    replan = (f"This is {group_node['repairs']}'s last repair cycle; its nodes are briefed to re-plan "
                              "from the earlier failures.")
                elif cycle >= dag_run.REPLAN_CYCLE:
                    replan = (f"This is repair cycle {cycle} of {cap} for {group_node['repairs']}; its nodes are "
                              "briefed to re-plan with a changed strategy from the earlier failures.")
                else:
                    replan = ""
                return _ready(action, record, path, derived, children, omh_home, hermes_home, now, shown, task=task, live=live,
                              settled={"node": node, "repair_nodes": added}, budget=budget, limits=limits,
                              ignored=ignored, note=replan)
            if action == "extend":
                existing_count = len(dag_run.run_criteria(record))
                was_stopped = dag_run.run_state(record, derived) == "stopped"
                spend_block = _spend_blocked_reason(hermes_home, record, children) if was_stopped else ""
                added = dag_run.extend(record, derived, args.get("nodes"), args.get("node"), now,
                                       oneshot_remaining=_wave_budget(record, derived, budget, now, limits=limits),
                                       criteria=args.get("criteria"), owners=_admitted_owners(record),
                                       spend_blocked_reason=spend_block)
                _apply_run_default_build_owner(record, added)
                if (not record.get("workspace_root") and not record.get("backend")
                        and any(item.get("check") for item in dag_run.run_criteria(record))):
                    record["workspace_root"] = os.path.realpath(_workspace_root(task) or os.getcwd())
                _require_local_checks(record, existing_count)
                dag_run.write_run(path, record)
                derived = derive_for_dispatch(record, children, now, omh_home)
                settled_info = (
                    {"continuation_round": len(record.get("continuations") or []), "extend_nodes": added,
                     "found_by": record["nodes"][-1]["found_by"]}
                    if was_stopped else
                    {"extend_round": len(record["extends"]), "extend_nodes": added,
                     "found_by": record["nodes"][-1]["found_by"]}
                )
                return _ready(action, record, path, derived, children, omh_home, hermes_home, now, shown, task=task, live=live,
                              settled=settled_info, budget=budget, limits=limits, ignored=ignored)
            if record.get("paused_at") is not None and record.get("cancelled_at") is None:
                raise dag_run.DagRefusal(
                    "run_paused", f"The person paused this run, so nothing is exported: they resume it with "
                                  f"{dag_run.RESUME_HOW}.")
            return _export(args, record, path, derived, children, omh_home, now, shown, live=live, limits=limits, ignored=ignored)
    except dag_run.DagRefusal as refusal:
        return _refused(action, refusal.reason, refusal.say)
    except (runtime_paths.RuntimeBindingError, OSError, ValueError):
        # Never echo exception strings or paths.
        return _refused(action, "dag_store_unavailable", "The dag run record could not be reached.")
    except (KeyError, TypeError):
        return _refused(action, "dag_store_unreadable", "The dag run record could not be read.")


def _single_query_session() -> bool:
    """Hermes' finite one-shot marker (`hermes chat -q`), read where the host keeps it.

    Imported at call time: `agent` is the host's package and may not be on this
    install's path, where the session is simply not one-shot. Only an import
    missing exactly `agent` or `agent.oneshot_footprint` is optional absence.
    An installed detector's dependency or invocation failure is refused by name
    (`oneshot_detection_unavailable`) rather than answered `False`, because
    `False` means "interactive, no cap" and would silently drop the budget.
    """
    try:
        try:
            from agent.oneshot_footprint import is_single_query_session
        except ModuleNotFoundError as error:
            if error.name in {"agent", "agent.oneshot_footprint"}:
                return False
            raise
        # The callable (and truth conversion) can fail too; neither is absence.
        return bool(is_single_query_session())
    except Exception:
        # Classified and surfaced, never relabeled as a healthy answer: the
        # caller refuses by name and the exception text stays out of it.
        raise dag_run.DagRefusal(
            "oneshot_detection_unavailable",
            "OMH could not read whether this session is a one-shot `hermes chat -q`, so it will not "
            "define a dag run without knowing the child budget. Retry the define in a fresh session; "
            "if this repeats, repair the Hermes install that provides the one-shot detector.",
        ) from None


def _joined_turn() -> bool:
    """Kanban workers and uncapped one-shots also join children in the current turn.

    The budget limits spawns, independently of delivery. Hermes also marks
    finite gateway turns in gateway.session_finite, including non-CLI workers.
    """
    if os.environ.get("HERMES_KANBAN_TASK") or _single_query_session():
        return True
    try:
        from gateway.session_finite import finite_turn_required
    except ImportError:
        return False
    return finite_turn_required() is True


def oneshot_child_limit(hermes_home: Path) -> int | None:
    """`delegation.oneshot_max_children` in a one-shot session, else ``None`` (no cap here).

    ``0`` means unlimited. A value that is not a positive integer falls back to
    Hermes' own default, so a malformed or negative setting never silently
    becomes unlimited.
    """
    if not _single_query_session():
        return None
    raw = read_delegation_settings(hermes_home, ("oneshot_max_children",)).get("oneshot_max_children", "")
    try:
        limit = int(raw) if raw else DEFAULT_ONESHOT_MAX_CHILDREN
    except (TypeError, ValueError):
        limit = DEFAULT_ONESHOT_MAX_CHILDREN
    if limit == 0:
        return None
    return limit if limit > 0 else DEFAULT_ONESHOT_MAX_CHILDREN


def oneshot_budget(hermes_home: Path, segments: list[str]) -> dict[str, int] | None:
    """The one-shot child budget: ``limit``, the top-level children this process already started in the
    conversation (``spent``), and what is left; None outside a one-shot session or with no cap.

    Hermes keeps its own count per process (`_oneshot_children_spawned`) and refuses a whole `delegate_task` call
    over it; this count is the `subagent_start` hooks of the same process (`oneshot_children_spawned`).
    """
    limit = oneshot_child_limit(hermes_home)
    if limit is None:
        return None
    spent = oneshot_children_spawned(segments)
    return {"limit": limit, "spent": spent, "remaining": max(0, limit - spent)}


def _awaiting_dispatch(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], now: float, *,
                       limits: dag_run.Limits = dag_run.DEFAULT_LIMITS) -> list[str]:
    """Nodes handed to delegate_task that no child took yet and that are not offered again: each will cost a child."""
    offered = set(dag_run.offerable(record, derived, now, limits=limits))
    return [str(node["id"]) for node in record["nodes"]
            if derived[str(node["id"])]["state"] == "handed_out" and not derived[str(node["id"])].get("lost")
            and str(node["id"]) not in offered
            and (node.get("attempts") or [{}])[-1].get("lane") not in ("fanout", "parent")]


def _wave_budget(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
                 budget: Mapping[str, int] | None, now: float, *,
                 limits: dag_run.Limits = dag_run.DEFAULT_LIMITS) -> int | None:
    """How many more children this run may hand out now: the budget left, less the calls not yet dispatched."""
    if budget is None:
        return None
    return max(0, budget["remaining"] - len(_awaiting_dispatch(record, derived, now, limits=limits)))


def _validated_run_session(record: Mapping[str, object]) -> str:
    """Check both identity fields that read_run leaves optional."""
    session_id = record.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        raise dag_run.DagRefusal("dag_store_unreadable", "Restore a run record with a valid session_id.")
    try:
        defined_at = dag_run._number(record.get("defined_at"))
    except OverflowError:
        defined_at = None
    if defined_at is None:
        raise dag_run.DagRefusal("dag_store_unreadable", "Restore a run record with a finite defined_at timestamp.")
    return session_id


def _definition_record(path: Path, session_id: str) -> dict[str, Any] | None:
    """Only a missing directory entry frees a run id. read_run also skips unreadable records."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    except OSError:
        pass
    else:
        if stat.S_ISREG(mode):
            try:
                record = dag_run.read_run(path)
            except (TypeError, KeyError):
                # Malformed node ids or dependencies can fail the reader's shape checks.
                record = None
            if record is not None and record["run"] == path.stem and _validated_run_session(record) == session_id:
                return record
    raise dag_run.DagRefusal(
        "dag_store_unreadable",
        "OMH could not read or recognize the existing run record. Preserve it and restore a valid copy, "
        "or check prior work before deliberately choosing a fresh run id.")


def _require_local_checks(record: Mapping[str, Any], start: int = 0) -> None:
    """Refuse impossible runner declarations before publishing immutable local criteria.

    Kanban can instead use a matching lifecycle receipt. Remote terminals have
    their own unobserved verdict. Reuse never renegotiates a recorded check.
    """
    if record.get("kanban_dispatch") or record.get("backend"):
        return
    checks = [item for item in dag_run.run_criteria(record)[start:] if item.get("check")]
    if not checks:
        return
    allowlist = evidence_tool._allowlist()
    root = Path(record["workspace_root"])
    rejected = [item["id"] for item in checks
                if evidence_tool.declaration_rejection(item["check"], allowlist, root)]
    if rejected:
        raise dag_run.DagRefusal(
            "unsupported_criterion_check",
            f"omh_gather_evidence cannot observe these local checks: {', '.join(rejected)}. "
            "No changes saved. Retry the same action and run id with all original outcomes. "
            "Use an allowlisted command that proves the outcome. For a document lookup, put the search "
            "in VERIFY and use waived with a reason only when direct inspection is sufficient. "
            "Cite the exact lines in the handoff. If automated proof is required, keep that requirement.")


def _require_unused_destination(path: Path, session_id: str) -> None:
    if _definition_record(path, session_id) is not None:
        raise dag_run.DagRefusal("run_exists", f"Run {path.stem} was just defined by another call.")


def _define(args: Mapping[str, object], omh_home: Path, hermes_home: Path, durable: str, segments: list[str],
            now: float, shown: set[str] | None, task: str, *, limits: dag_run.Limits = dag_run.DEFAULT_LIMITS,
            ignored: tuple[str, ...] = (), chosen: tuple[str, ...] = (), live: Collection[str]) -> str:
    if worktree_isolation_on(hermes_home, terminal_backend()):
        raise dag_run.DagRefusal("worktree_isolation_on", WORKTREE_ISOLATION_REFUSED)
    run = dag_run.valid_id(args.get("run"), "invalid_run_id", "Give the run a short lowercase id (a-z, 0-9, -).")
    # Opt-in only: without carry_forward the record is what it always was.
    base = dag_run.valid_base(args["carry_forward"]) if args.get("carry_forward") is not None else None
    budget = oneshot_budget(hermes_home, segments)
    joined = budget is not None or _joined_turn()
    admitted = (*dag_run.EXTERNAL_OWNERS, *sorted(live))
    repair_cycles = args.get("max_repair_cycles")
    if repair_cycles is None:
        repair_cycles = _profile_default_repair_cycles(hermes_home)
    record = dag_run.new_record(durable, run, args.get("name"), args.get("goal"), args.get("nodes"), now,
                                oneshot_limit=budget["limit"] if budget else None,
                                oneshot_spent=budget["spent"] if budget else 0, named_roles=False,
                                criteria=args.get("criteria"), fast=args.get("fast"),
                                max_repair_cycles=repair_cycles, strict_checks=args.get("strict_checks"),
                                owners=admitted)
    # A define that asked for `fast` and did not get it is defined as usual; the reason is in the record's lint.
    ineligible = next((finding for finding in record["lint"] if finding.startswith("fast_ineligible:")), "")
    fast_note = dag_run.fast_say(ineligible.split(":", 1)[1].split(",")) if ineligible else ""
    named_configured = sorted({str(node["owner"]) for node in record["nodes"] if "owner" in node}
                              - set(dag_run.EXTERNAL_OWNERS))
    if named_configured:
        # The configured ids this run's nodes name, frozen now: a later edit to the operator file cannot retarget it.
        record["registered_owners"] = named_configured
    if base is not None and not any(dag_run.is_verification(item) for item in record["nodes"]):
        # Carried work counts only once a verifier checks it here; without one the run would finish unchecked.
        raise dag_run.DagRefusal(
            "carry_forward_requires_verify",
            "carry_forward needs a node with role verify in the graph: carried nodes are not run again, so a verify "
            "node must check them in this run. Add one, or define the run without carry_forward.")
    # _find skips unreadable files but also finds runs by embedded id under a different filename.
    destinations = {dag_run.record_path(omh_home, segment, run): segment for segment in segments}
    for path, segment in destinations.items():
        _definition_record(path, segment)
    found = _find(omh_home, segments, run)
    if found is not None:
        existing, path = found
        if path not in destinations or existing.get("session_id") != destinations[path]:
            raise dag_run.DagRefusal(
                "dag_store_unreadable", "The run does not match its stored location. Preserve it and restore a valid copy.")
        if existing.get("cancelled_at") is not None:
            # Reusing it would hand back a run every later call refuses as cancelled, and keep its old owners.
            raise dag_run.DagRefusal(
                "run_cancelled", f"Run {run} was cancelled; define the work again under a new run id.")
        if existing.get("digest") != record["digest"]:
            if "criteria" in existing or "criteria" in record:
                raise dag_run.DagRefusal(
                    "run_exists",
                    f"Run {run} already exists with other nodes or criteria. Its criteria never change: extend adds "
                    "nodes and new criteria once every node passed, repair adds nodes for a failed one, and other "
                    "criteria need a new run id.")
            raise dag_run.DagRefusal(
                "run_exists",
                f"Run {run} already exists with other nodes; use repair or extend to add nodes, or a new run id.")
        children = _children(omh_home, segments, hermes_home)
        derived = derive_for_dispatch(existing, children, now, omh_home)
        stopped = dag_run.run_state(existing, derived) == "stopped"
        return _result("define", existing, derived, shown, say="This run was already defined; nothing changed.",
                       extra={"reused": True}, now=now, limits=limits, ignored=ignored,
                       oneshot_remaining=_wave_budget(existing, derived, budget, now, limits=limits),
                       spend_blocked_reason=_spend_blocked_reason(hermes_home, existing, children) if stopped else "",
                       spent=(hermes_home, children))
    dag_run.require_named_roles(args["nodes"])  # a new definition names the role of a node that reads like a check
    path = dag_run.record_path(omh_home, durable, run)
    with dag_run.admission_lock(path.parent) as admission, dag_run.locked(path):
        _require_unused_destination(path, durable)
        scheduling_history = _children(omh_home, segments, hermes_home)
        retiring, history = dag_run.make_room(
            omh_home, durable, scheduling_history, now, admission, base)
        _require_unused_destination(path, durable)
        if limits.invalid_native_budget or (limits.verify_handouts and limits.native_handouts is None):
            raise dag_run.DagRefusal(
                "invalid_native_budget", "Check config.yaml is readable and use block-style settings with "
                "a nonnegative dag_native_handouts limit and optional dag_verify_handouts reserve.")
        if limits.native_handouts is not None:
            if limits.verify_handouts > limits.native_handouts:
                raise dag_run.DagRefusal("invalid_native_budget", "The verify reserve exceeds the native handout limit.")
            record["native_budget"] = {"limit": limits.native_handouts, "verify_reserve": limits.verify_handouts}
        backend = terminal_backend()
        if backend:
            record["backend"] = backend  # where the children's handoff files land; `settle` reads them there
        owners = sorted(owner for owner in set(chosen) if owner in admitted)
        standing_owner = "" if chosen else default_build_owner(omh_home)
        if standing_owner and standing_owner in admitted:
            owners = [standing_owner]
            record["default_build_owner"] = standing_owner
            _apply_default_build_owner(record, standing_owner)
        if owners:
            # The coding owners this turn's request named, or the person's standing default build owner.
            record["owners"] = owners
            configured = [owner for owner in owners if owner not in dag_run.EXTERNAL_OWNERS]
            if configured:
                # The configured ids frozen now: a later edit to the operator file cannot retarget the run.
                record["registered_owners"] = sorted({*record.get("registered_owners", []), *configured})
        if binding := worker_binding(hermes_home=hermes_home):
            record["kanban_dispatch"] = binding
        workspace = _workspace_root(task)
        if not workspace and not backend and any(item.get("check") for item in dag_run.run_criteria(record)):
            workspace = os.getcwd()
        if workspace:
            # The root a node's write_scope is read against (`dag_scope_guard`), fixed here so a child's `cd` cannot
            # move it.
            record["workspace_root"] = os.path.realpath(workspace)
        dag_run.require_workspace_scopes(record)
        _require_local_checks(record)
        carry = None
        if base is not None:
            if history is None:
                history = dag_run.carry_history(omh_home, admission, base)
            carry = dag_run.carry_forward(
                record, base,
                [prior for prior, source in history.earlier if source not in retiring and
                 (prior.get("run") != run or prior.get("session_id") != durable)],
                handoff_of=lambda prior, node: _prior_handoff(omh_home, prior, node), now=now, remote=bool(backend))
        _require_unused_destination(path, durable)
        (path.parent / run).mkdir(parents=True, exist_ok=True, mode=0o700)
        dag_run.publish_run(path, record, retiring)
        admission.close()  # Only the new run's own lock is needed to hand out its first wave.
        derived = dag_run.derive(record, [], now)
        return _ready("define", record, path, derived, [], omh_home, hermes_home, now, shown, task=task, live=live,
                      budget=budget, scheduling_history=scheduling_history,
                      limits=limits, ignored=ignored, carry=carry, say=fast_note, joined=joined)


def _prior_handoff(omh_home: Path, prior: Mapping[str, Any], node: str) -> str:
    """An earlier run's handoff for ``node`` when it is a plain file on this host, else ""."""
    path = dag_run.handoff_path(omh_home, str(prior["session_id"]), str(prior["run"]), node)
    return str(path) if path.is_file() and not path.is_symlink() else ""


def _find(omh_home: Path, segments: list[str], run: object) -> tuple[dict[str, Any], Path] | None:
    """The named run under any segment of this conversation, or with no name its newest run."""
    runs = [item for segment in segments for item in dag_run.session_runs(omh_home, segment)]
    if isinstance(run, str) and run:
        runs = [item for item in runs if item[0].get("run") == run]
    runs.sort(key=lambda item: float(item[0].get("updated_at") or 0.0), reverse=True)
    return runs[0] if runs else None


def _children(omh_home: Path, segments: list[str], hermes_home: Path | None = None) -> list[dict[str, Any]]:
    """Every child the delegation ledgers of this conversation's segments hold.

    A stop Hermes filed under another segment (a parent its rotating
    compaction moved since the child started) is joined to the child it
    names first (`with_unjoined_stop`), so a child that came back is not
    taken for one a restart ended. One with no stop whose Hermes process is
    gone is marked ``lost``: a restart ended it, and Hermes fires no
    `subagent_stop` for it. A dag child Hermes promised to resume
    (`_resume_promises`), whether a restart ended it or it stopped on a
    failure such as a usage limit, is marked ``waiting_resume`` instead, with
    no stop: its node stays running until the resumed run reports. Only a process Hermes' own probes say ended
    counts (`host_process.process_alive`). Before that mark, with
    ``hermes_home``, a child's own lineage is read: a child Hermes rotated
    since it started stops under its continuation's id, and a stop naming a
    later segment of it is its own. That is the only state.db read here,
    and only for a child about to be marked lost while a stop is unjoined.
    """
    children: list[dict[str, Any]] = []
    stops: list[dict[str, Any]] = []
    for segment in segments:
        ledger = read_ledger(omh_home, segment)
        if ledger:
            # A synchronous exit lives on the child, its observation time on the matching call.
            returned = {call["call_id"]: call["observed_at"] for call in ledger["calls"] if call["mode"] == "sync"}
            for child in ledger["children"]:
                if "exit" in child and child.get("call_id") in returned:
                    child = {**child, "exit_observed_at": returned[child["call_id"]]}
                children.append(child)
            stops.extend(ledger["unjoined_stops"])
    if stops:
        children = [with_unjoined_stop(child, stops) for child in children]
    alive: dict[tuple[int, int | None, str], bool | None] = {}
    gone: list[int] = []
    for index, child in enumerate(children):
        host = child.get("host")
        if "stop" in child or host is None:
            continue
        key = (host["pid"], host["started"], host["machine"])
        if key not in alive:
            alive[key] = process_alive(host)
        if alive[key] is not False:
            continue
        if stops and hermes_home is not None:
            session = child["child_session_id"]
            later = sorted(_kanban_board_reader.conversation_session_ids(hermes_home, session) - {session})
            returned = with_unjoined_stop(child, stops, later) if later else child
            if "stop" in returned:
                children[index] = returned
                continue
        gone.append(index)
    # A dag child that stopped on a failure, or that a restart ended, may be one Hermes promised to resume
    # (`delegation.auto_resume`): it is waiting, not lost or returned, and offering its node again would run the
    # same work twice beside the resumed child.
    asked = [index for index, child in enumerate(children) if "dag" in child and (
        index in gone or (isinstance(child.get("stop"), dict)
                          and child["stop"].get("status") in dag_run.CHILD_FAILURE_STOPS))]
    waiting = _resume_promises(hermes_home, [children[index]["subagent_id"] for index in asked]) if asked else {}
    for index in asked:
        promise = waiting.get(children[index]["subagent_id"])
        if promise is None:
            continue
        child = {key: value for key, value in children[index].items() if key != "stop"}
        child["waiting_resume"] = promise
        children[index] = child
    for index in gone:
        if "waiting_resume" not in children[index]:
            children[index]["lost"] = True
    return _with_background_exits(hermes_home, children)


# A background unit's stored result is read only up to this size (`delegation_graph.RESULT_JSON_BYTES`).
EXIT_RESULT_JSON_BYTES = 1_048_576


def _with_background_exits(hermes_home: Path | None, children: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``children`` with how each returned background dag child ended, read from Hermes' own stored result.

    A synchronous call's result names it at once (`delegation_ledger.observe_delegate_call`); a background one's
    arrives later, kept per unit in `state.db` ``async_delegations.result_json`` with each task's ``exit_reason``,
    ``truncated`` and ``schema_valid``. Read-only and bounded; a Hermes without the column, a store this cannot read,
    or no ``hermes_home`` adds nothing, which leaves settle reading the stop status alone (#3309).
    """
    wanted = [child for child in children if "dag" in child and isinstance(child.get("stop"), dict)
              and "exit" not in child and child.get("delegation_id") and isinstance(child.get("task_index"), int)]
    if hermes_home is None or not wanted:
        return children
    state_db = Path(hermes_home) / "state.db"
    if not state_db.is_file():
        return children
    ids = sorted({str(child["delegation_id"]) for child in wanted})[:32]
    try:
        connection = connect_readonly(state_db, timeout=0.25)
        try:
            columns = {str(row[1]) for row in connection.execute('PRAGMA table_info("async_delegations")')}
            if "result_json" not in columns:
                return children
            rows = connection.execute(
                f"SELECT delegation_id, CASE WHEN length(result_json) <= {EXIT_RESULT_JSON_BYTES} THEN result_json END "
                f"FROM async_delegations WHERE delegation_id IN ({', '.join('?' for _ in ids)})", ids,
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return children
    exits: dict[tuple[str, int], dict[str, Any]] = {}
    for delegation_id, raw in rows:
        try:
            result = json.loads(raw) if isinstance(raw, str) else None
        except (ValueError, RecursionError):
            continue
        if not isinstance(result, dict):
            continue
        listed = result.get("results")
        entries = listed if isinstance(listed, list) else [result]
        for position, entry in enumerate(entries[:64]):
            if not isinstance(entry, dict):
                continue
            index = entry.get("task_index")
            index = index if isinstance(index, int) and not isinstance(index, bool) else position
            ended = exit_of(entry)
            if ended:
                exits[(str(delegation_id), index)] = ended
    if not exits:
        return children
    out: list[dict[str, Any]] = []
    for child in children:
        ended = exits.get((str(child.get("delegation_id")), child.get("task_index"))) if child in wanted else None
        out.append({**child, "exit": ended} if ended else child)
    return out


def _resume_promises(hermes_home: Path | None, subagent_ids: list[str]) -> dict[str, dict[str, Any]]:
    """The children among ``subagent_ids`` Hermes promised an automatic resume, by subagent id. Read-only.

    Hermes 0.23.2+ keeps a durable record per child (`state.db` ``resumable_subagents``, written by
    `tools/delegate_tool_resumable.py`). With `delegation.auto_resume` on, a child stopped by a usage limit or a
    restart is ``resumable`` (or ``claimed`` while its resume starts) with ``auto_promised`` and no
    ``auto_gave_up``: the gateway will continue it under the same subagent id and session, and its parent hears
    nothing until then. Each answer is ``{"at": <epoch or None>, "attempt": n}``: ``at`` is when the limit resets
    (None: as soon as the gateway is up). A Hermes without the table, a store this cannot read, or no
    ``hermes_home`` answers nothing, which leaves the restart and failure rules as they were.
    """
    ids = sorted({str(sid) for sid in subagent_ids if sid})
    if hermes_home is None or not ids:
        return {}
    state_db = Path(hermes_home) / "state.db"
    if not state_db.is_file():
        return {}
    try:
        connection = connect_readonly(state_db, timeout=0.25)
        try:
            rows = connection.execute(
                "SELECT subagent_id, state, record_json, expires_at FROM resumable_subagents "
                f"WHERE subagent_id IN ({', '.join('?' for _ in ids)})", ids,
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return {}
    now = time.time()
    found: dict[str, dict[str, Any]] = {}
    for sid, state, raw, expires in rows:
        if state not in RESUME_WAITING_STATES or (isinstance(expires, (int, float)) and expires <= now):
            continue
        try:
            record = json.loads(raw or "{}")
        except (ValueError, RecursionError):
            continue
        if (not isinstance(record, dict) or record.get("auto_promised") is not True or record.get("auto_gave_up")
                or record.get("auto_off")):
            continue
        attempts = record.get("auto_attempts")
        attempts = attempts if isinstance(attempts, int) and not isinstance(attempts, bool) and attempts >= 0 else 0
        at = record.get("next_attempt_at") if record.get("resume_mode") == "AUTO_AT" else None
        found[str(sid)] = {"at": float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None,
                           "attempt": attempts + (0 if state == "claimed" else 1)}
    return found


# `resumable_subagents` states of a child still owed its automatic resume: stopped and waiting, or being continued.
RESUME_WAITING_STATES = ("resumable", "claimed")


def free_slots(hermes_home: Path, *, pid: int | None = None) -> dict[str, Any]:
    """How many more background `delegate_task` calls the host admits now, from its own config and state.db."""
    settings = read_delegation_settings(hermes_home, ("max_concurrent_children", "independent_completions"))
    cap = _cap(settings.get("max_concurrent_children"))
    owner = os.getpid() if pid is None else pid
    used: set[str] = set()
    state_db = Path(hermes_home) / "state.db"
    basis = "state_db"
    try:
        if not state_db.is_file():
            raise sqlite3.OperationalError("no state.db")
        connection = connect_readonly(state_db, timeout=0.25)
        try:
            rows = connection.execute(
                "SELECT delegation_id FROM async_delegations WHERE state IN (?, ?) AND owner_pid = ?",
                (*ACTIVE_UNIT_STATES, owner),
            ).fetchall()
        finally:
            connection.close()
        # The units of one call share its pool slot; Hermes names them `<call id>-<n>`.
        used = {_UNIT_SUFFIX.sub("", str(row[0])) for row in rows if row and row[0]}
    except sqlite3.Error:
        basis = "unread"
    free = max(0, cap - len(used)) if basis == "state_db" else min(UNREAD_SLOTS, cap)
    return {"cap": cap, "running_calls": len(used) if basis == "state_db" else None, "free": free, "basis": basis,
            "independent_completions": str(settings.get("independent_completions", "")).casefold() in ("true", "yes", "on")}


def worktree_isolation_on(hermes_home: Path, backend: str = "") -> bool:
    """Whether Hermes would give each delegated child a worktree of its own. Read-only.

    Hermes' own answer first, imported at call time: `_get_worktree_isolation`
    (its config loader, so the managed overlay, ``HERMES_IGNORE_USER_CONFIG``
    and env expansion count) and `local_backend_active` (a Docker or SSH
    terminal skips isolation). Outside Hermes, or when either moved or raised:
    off on a Docker or SSH ``backend``, else this profile's config.yaml read
    the way Hermes reads it (`_isolation_in_config`). Hermes also skips
    isolation outside a git checkout; that is not told apart.
    """
    try:
        from tools.delegate_tool import _get_worktree_isolation
        from tools.subagent_worktree import local_backend_active

        return bool(_get_worktree_isolation()) and bool(local_backend_active())
    except Exception:
        # Not Hermes (ImportError), or a Hermes whose getters moved or raised: the config file, read the same way.
        pass
    if backend in REMOTE_BACKENDS:
        return False
    return _isolation_in_config(hermes_home)


def _isolation_in_config(hermes_home: Path) -> bool:
    """`delegation.worktree_isolation` in this profile's config.yaml, as `bool()` over PyYAML's value.

    Off when the key is absent, null, empty, or a plain false or zero scalar
    (`_YAML_FALSE`, `_YAML_ZERO`); every other value is on. A config that
    cannot be read counts as off (today's behaviour). A `delegation` section
    this reader cannot place (a flow mapping, a block scalar, an anchor)
    counts as on when the file names the key anywhere, since Hermes may read
    it on.
    """
    text, _, error = _read_config_snapshot(_config_path(hermes_home))
    if error:
        return False
    try:
        section = delegation_section(text)
    except _Unsupported:
        return "worktree_isolation" in text
    value = (section or {}).get("worktree_isolation")
    if isinstance(value, Quoted) or not isinstance(value, str):
        return bool(value)
    return value not in _YAML_FALSE and _YAML_ZERO.fullmatch(value) is None


def _cap(configured: object) -> int:
    for value in (configured, os.environ.get(MAX_CONCURRENT_ENV, "")):
        try:
            if value not in (None, ""):
                return max(1, int(str(value)))
        except ValueError:
            continue
    return DEFAULT_MAX_CONCURRENT_CHILDREN


def terminal_backend() -> str:
    """``docker`` or ``ssh`` when Hermes runs this profile's terminal there, else "".

    The backend comes from Hermes' own resolver
    (`tools.terminal_tool._get_env_config`, which reads the profile's
    settings), imported at call time; when it cannot be imported or raises,
    from ``TERMINAL_ENV``, the variable it reads. ``local``, a backend not in
    `REMOTE_BACKENDS`, and nothing readable give "": the host check alone, as
    before.
    """
    try:
        from tools.terminal_tool import _get_env_config

        backend = _get_env_config()["env_type"]
    except Exception:
        # Not Hermes (ImportError), or a resolver that moved or raised on a bad TERMINAL_* value: the variable it reads.
        backend = os.environ.get("TERMINAL_ENV", "")
    name = str(backend or "").strip().casefold()
    return name if name in REMOTE_BACKENDS else ""


def read_handoff(record: Mapping[str, Any], omh_home: Path, node: str, task_id: str) -> tuple[bool, str]:
    """A node's handoff, (found, unread).

    Under a pinned backend root, read in that backend only (the path names no
    file of this host). Otherwise the host check, then, for a run kept on a
    Docker or SSH terminal, the same path in that backend.

    A file of this host that still has a ``PARKED:`` line is found, with
    ``dag_run.HANDOFF_PARKED`` as unread: its child handed a wait back, or the
    attempt that resumed the park never wrote its own report over the parked
    one, and `settle` refuses ``accepted`` for it. Inside a Docker or SSH
    terminal the line is not looked for (the probe answers only whether the
    file is there).
    """
    if record.get("handoff_root"):
        return backend_handoff(dag_run.node_handoff(record, omh_home, node), task_id)
    path = dag_run.handoff_path(omh_home, str(record["session_id"]), str(record["run"]), node)
    if _left_by_stopped_attempt(record, path, node):
        return False, ""
    if path.is_file() and not path.is_symlink():
        head = _host_head(path)
        return True, dag_run.handoff_signal(head) if head is not None else ""
    if record.get("backend") not in REMOTE_BACKENDS:
        return False, ""
    return backend_handoff(str(path), task_id)


def set_aside_handoff(record: Mapping[str, Any], omh_home: Path, node: str, attempt: int) -> str:
    """Move the partial handoff a stopped attempt left out of the way, so the fresh attempt's settle cannot find it
    and call it this attempt's report; returns where it went, or ``""`` when nothing moved.

    On this host only, a plain file only, and never over a file already there: a handoff inside a Docker or SSH
    terminal stays where it is (the fresh attempt's brief says to replace it, `dag_run._stopped_line`). Nothing is
    deleted: the file keeps its content beside the node's handoff, as `dag_run.stopped_handoff_name` names it.
    """
    if record.get("handoff_root") or record.get("backend") in REMOTE_BACKENDS:
        return ""
    path = dag_run.handoff_path(omh_home, str(record["session_id"]), str(record["run"]), node)
    target = path.with_name(dag_run.stopped_handoff_name(node, attempt))
    try:
        if path.is_symlink() or not path.is_file() or target.is_symlink() or target.exists():
            return ""
        os.replace(path, target)
    except OSError:
        return ""
    return str(target)


def resume_stopped(record: dict[str, Any], path: Path, children: Sequence[Mapping[str, Any]], omh_home: Path,
                   now: float) -> dict[str, Any]:
    """The person's resume of one run (`dag_run.resume`), written, then each redone node's partial handoff set aside.

    The record is written first: a resume that cannot be recorded moves no file. Returns ``redo`` (node ids),
    ``stopping`` and ``was_paused``.
    """
    result = dag_run.resume(record, children, now)
    dag_run.write_run(path, record)
    for node_id, number in result["redo"]:
        set_aside_handoff(record, omh_home, node_id, number)
    return {"redo": [node_id for node_id, _number in result["redo"]], "stopping": list(result["stopping"]),
            "was_paused": bool(result["was_paused"])}


def read_handoff_criteria(record: Mapping[str, Any], omh_home: Path, node: str,
                          task_id: str) -> tuple[bool, str, list[str]]:
    """A verify node's handoff, (found, unread, its lines split on ``\\n``), where `read_handoff` would look.

    On this host the file is opened without following a link and read up to
    `dag_run.MAX_HANDOFF_READ_BYTES`, the rest ignored. A link counts as
    missing, as in `read_handoff`; a file that cannot be opened, or is no
    regular file once opened, is ``dag_run.HANDOFF_UNREADABLE`` (`settle`
    refuses ``accepted`` for it, with its own say). Inside a Docker or SSH
    terminal the lines come back through `backend_criterion_lines`. Either
    way `dag_run.criterion_status` reads each line.
    """
    if record.get("handoff_root"):
        return backend_criterion_lines(dag_run.node_handoff(record, omh_home, node), task_id)
    path = dag_run.handoff_path(omh_home, str(record["session_id"]), str(record["run"]), node)
    if _left_by_stopped_attempt(record, path, node):
        return False, "", []
    if path.is_file() and not path.is_symlink():
        head = _host_head(path)
        if head is None:
            return False, dag_run.HANDOFF_UNREADABLE, []
        return (True, dag_run.handoff_signal(head),
                dag_run.criterion_lines(head))
    if record.get("backend") not in REMOTE_BACKENDS:
        return False, "", []
    return backend_criterion_lines(str(path), task_id)


def _left_by_stopped_attempt(record: Mapping[str, Any], path: Path, node: str) -> bool:
    """Whether the handoff on this host is what an attempt the person stopped left, not the open attempt's report.

    `set_aside_handoff` moves that file away at the resume; this is the check behind it, for a move that did not
    happen (a crash between the record's write and the move, a name already taken). The open attempt follows one
    the person stopped, with nothing between them but provider-error retries (which write no report of their own),
    and the file was last written more than a second before the first attempt after that stop went out: no child
    since the stop wrote it, so it counts as missing. The second covers a filesystem that keeps whole seconds. Only
    a file of this host is dated; a handoff inside a Docker or SSH terminal is not (`dag_run._stopped_line` tells
    the fresh child to replace it).
    """
    if record.get("backend") in REMOTE_BACKENDS:
        return False
    attempts = next((item.get("attempts") or [] for item in record["nodes"] if item["id"] == node), [])
    last_stop = max((index for index, item in enumerate(attempts) if item.get("outcome") == dag_run.STOPPED),
                    default=None)
    if last_stop is None or last_stop == len(attempts) - 1:
        return False
    since = attempts[last_stop + 1:]
    if any(item.get("outcome") != "retry" for item in since[:-1]):
        return False  # a park or an escalation since: its next attempt reads the file on purpose
    try:
        written = path.lstat().st_mtime
    except OSError:
        return False
    return written < dag_run.opened_at(since[0]) - 1.0


def _host_head(path: Path) -> bytes | None:
    """The first `dag_run.MAX_HANDOFF_READ_BYTES` of a regular file, never through a link; None when it cannot be."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            return None
        with os.fdopen(os.open(path, flags), "rb") as handle:
            current = os.fstat(handle.fileno())
            if not stat.S_ISREG(current.st_mode) or not os.path.samestat(before, current):
                return None
            return handle.read(dag_run.MAX_HANDOFF_READ_BYTES)
    except OSError:
        return None


def _current_report(omh_home: Path, path: Path, since: float) -> bool:
    """Read only a whole, bounded report from this attempt. An incomplete read could hide a PARKED line."""
    try:
        root = omh_home.resolve()
        relative = path.relative_to(omh_home)
        # A filesystem may keep only whole seconds, as in _left_by_stopped_attempt.
        since -= 1.0
        if os.name == "nt":
            # No descriptor-relative open on Windows. Refuse links before opening and check the opened identity.
            if path.resolve(strict=True) != root / relative:
                return False
            info = path.lstat()
            if info.st_nlink != 1 or info.st_mtime < since or not 0 < info.st_size <= dag_run.MAX_HANDOFF_READ_BYTES:
                return False
            head = _host_head(path)
            after = path.lstat()
            if (not head or len(head) != info.st_size or not os.path.samestat(info, after)
                    or info.st_mtime_ns != after.st_mtime_ns or info.st_size != after.st_size):
                return False
        else:
            stamp = workspace_file_stamp(str(root), relative.as_posix())
            if stamp.mtime_ns / 1e9 < since or not 0 < stamp.size <= dag_run.MAX_HANDOFF_READ_BYTES:
                return False
            with open_workspace_file(str(root), relative.as_posix(), stamp) as handle:
                head = handle.read(stamp.size)
            if len(head) != stamp.size:
                return False
        head = head.removeprefix(b"\xef\xbb\xbf")
        return bool(head.decode("utf-8").strip()) and b"\0" not in head and not dag_run.hands_a_wait_back(head)
    except (OSError, RuntimeError, ValueError):
        return False


def derive_for_dispatch(record: Mapping[str, Any], children: Sequence[Mapping[str, Any]], now: float,
                        omh_home: Path) -> dict[str, dict[str, Any]]:
    """A lost child may have written its report before the restart. Leave that attempt open for explicit settle.

    Only a report visible on this host can be checked here. A pinned terminal path belongs to the backend alone,
    and a backend existence probe cannot say whether the report is current or still hands back a wait.
    """
    derived = dag_run.derive(record, children, now)
    if record.get("handoff_root") or record.get("paused_at") is not None:
        return derived
    for node in record["nodes"]:
        info = derived[node["id"]]
        if not info.get("lost") or info["state"] != "handed_out":
            continue
        attempt = node["attempts"][-1]
        since = dag_run.opened_at(attempt)  # Re-offering the same attempt moves handed_out_at only.
        if since <= 0 or attempt.get("lane") in ("parent", "fanout"):
            continue
        path = dag_run.handoff_path(omh_home, record["session_id"], record["run"], node["id"])
        if _current_report(omh_home, path, since):
            info["lost_handoff"] = str(path)
    return derived


def backend_handoff(path: str, task_id: str) -> tuple[bool, str]:
    """Whether a handoff is a regular file and no link inside the terminal backend a child wrote it in: (found, unread).

    ``unread`` names why there is no answer (`_backend_lines`), and ``found``
    is then False. The probe prints one verdict line once its test has run,
    and nothing follows it, so a printed line is a whole answer even when
    Hermes then timed the command out or it exited non-zero; only a probe
    that printed none is ``backend_unanswered``. (The criteria read differs:
    its pipe follows the verdict line, so it must be whole.) A read the
    parent's interrupt stopped refuses the settle and records nothing, so the
    parent settles again.
    """
    found, unread, _lines = _backend_probe(path, task_id, criteria=False)
    return found, unread


def backend_criterion_lines(path: str, task_id: str) -> tuple[bool, str, list[str]]:
    """`backend_handoff` for a verify node of a run with criteria, with its ``CRITERION`` lines: (found, unread, lines).

    The one command that tests the file also takes its criterion lines as
    `dag_run.criterion_lines` does (`_CRITERION_PIPE`) and sends them back
    base64. Output that does not decode is ``backend_unanswered``.
    """
    return _backend_probe(path, task_id, criteria=True)


def _backend_probe(path: str, task_id: str, *, criteria: bool) -> tuple[bool, str, list[str]]:
    quoted = shlex.quote(path)
    grep = criterion_pipe(quoted) if criteria else ""
    # `[` and `echo` run as `command`, as the criteria pipe's tools do: Hermes sources the login shell's functions
    # and aliases before each command. Whole only with criteria: the existence probe's one verdict line comes after
    # its test and nothing follows it, so a line printed before a timeout or a non-zero exit is still the answer,
    # while the criteria pipe after that line can be cut short (`backend_handoff`).
    lines, unread = _backend_lines(task_id, f"if command [ -L {quoted} ]; then command echo {_HANDOFF_LINK}; "
                                            f"elif command [ -f {quoted} ]; then command echo {_HANDOFF_FILE}; "
                                            f"{grep}else command echo {_HANDOFF_NONE}; fi",
                                   whole=criteria)
    if unread == "interrupted":
        raise dag_run.DagRefusal("settle_interrupted", "The handoff check was interrupted, so nothing was settled; "
                                                       "settle the node again.")
    if unread:
        return False, unread, []
    verdicts = {line.strip() for line in lines}
    if _HANDOFF_FILE in verdicts and criteria:
        ends = [index for index, line in enumerate(lines) if line.split()[:1] == [_CRITERION_END]]
        if not ends or not criterion_stages_passed(lines[ends[-1]].split()[1:]):
            return False, "backend_unanswered", []
        body = [line.strip() for line in lines[:ends[-1]]]
        encoded = "".join(line for line in body if _BASE64_LINE.fullmatch(line))
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            return False, "backend_unanswered", []
        return True, "", data.decode("utf-8", errors="replace").split("\n")
    if _HANDOFF_FILE in verdicts:
        return True, "", []
    if _HANDOFF_LINK in verdicts or _HANDOFF_NONE in verdicts:
        return False, "", []
    return False, "backend_unanswered", []


def backend_root(task_id: str) -> tuple[str | None, str]:
    """Where a run on a Docker or SSH terminal keeps its handoff files: (``<home>/.omh/dag`` in that terminal, why not).

    The home is the backend user's ``$HOME``, read once through the parent's
    live environment and resolved to its physical path (``cd -P``, ``pwd -P``),
    so a home that is a link is judged, and pinned, as the directory it points
    at. It is taken only as a directory that user can write and that no other
    user can (neither group- nor world-writable), at a plain absolute path
    outside the shared temp directories; the shell refuses a ``$HOME`` with
    whitespace in it or a relative one, and exactly one home line must come back.
    The check fails closed: ``cd``, ``pwd`` and ``find`` run as ``command``
    (Hermes' snapshot carries the login shell's functions and aliases), and
    the home qualifies only when `find` itself prints it back as neither
    group- nor world-writable; a `find` that prints nothing refuses it. A child's
    `write_file` takes the absolute path as it is in the backend; ``~`` would
    not do, since on Docker Hermes expands it on this host.

    "" keeps this host's path for the run, as before: a home that does not
    qualify, or a backend that cannot be read or does not answer. None pins
    nothing, with the reason: ``environment_gone`` (no environment is live
    yet, and none is started for this) or ``interrupted``.
    """
    lines, unread = _backend_lines(task_id, (
        'if case "$HOME" in *[[:space:]]*) false ;; /*) true ;; *) false ;; esac '
        '&& home="$(command cd -P -- "$HOME" 2>/dev/null && command pwd -P)" '
        '&& case "$home" in /*[[:space:]]*|"") false ;; /*) true ;; *) false ;; esac '
        '&& [ -d "$home" ] && [ -w "$home" ] '
        '&& [ "$(command find "$home" -prune ! -perm -0002 ! -perm -0020 -print 2>/dev/null)" = "$home" ]; '
        f"then command printf '%s%s\\n' {_HOME_LINE} \"$home\"; else echo {_HOME_UNUSABLE}; fi"))
    if unread in ("environment_gone", "interrupted"):
        return None, unread
    homes = [line[len(_HOME_LINE):] for line in lines if line.startswith(_HOME_LINE)]
    home = homes[0] if len(homes) == 1 else ""
    usable = (_HOME_PATH.fullmatch(home) is not None and posixpath.normpath(home) == home
              and not any(home == shared or home.startswith(shared + "/") for shared in _SHARED_DIRS))
    return (f"{home}/.omh/dag" if usable else ""), ""


def _backend_lines(task_id: str, command: str, *, whole: bool = False) -> tuple[list[str], str]:
    """The output lines of one command in Hermes' live environment for ``task_id``, terminal escapes stripped.

    A line keeps its own spaces: a caller that compares a verdict strips it,
    and one that reads a value takes it as it was printed. ``whole``: the
    caller needs all of the output, so a command Hermes timed out
    (``hermes_timed_out``, partial output) or one that exited non-zero is
    ``backend_unanswered``.

    The environment is the one `get_active_env` returns, which follows a
    delegated child to its parent's environment, the one the child's
    `write_file` ran in; with none live, nothing runs. The command goes
    through `BaseEnvironment.execute`, not the backend's own `execute`, so
    Docker's recovery (`DockerEnvironment.execute` restarts or recreates a
    container that went away) is never entered from here and its notice stays
    for the parent's next terminal call. It passes no cwd, so the cwd marker
    the environment writes back leaves the shared shell where it was. On SSH
    it rides the connection Hermes keeps, which opens a new one when its
    shared master expired (``ControlMaster=auto``).

    The second item names why there are no lines: ``no_read_path`` (Hermes'
    environment registry is not importable here, or raised, or the
    environment is no `BaseEnvironment`), ``environment_gone`` (no live
    environment for the task: its idle reaper or a close ended it, or this
    is another process), ``interrupted`` (the parent's interrupt stopped the
    command), ``backend_unanswered`` (the backend raised).
    """
    try:
        from tools.environments.base import BaseEnvironment
        from tools.terminal_tool_lifecycle import get_active_env

        environment = get_active_env(task_id)
    except Exception:
        # Not Hermes, or a Hermes whose environment registry moved or raised: nothing reaches the backend.
        return [], "no_read_path"
    if environment is None:
        return [], "environment_gone"
    if not isinstance(environment, BaseEnvironment):
        return [], "no_read_path"
    try:
        answer = BaseEnvironment.execute(environment, command, timeout=BACKEND_READ_SECONDS)
    except Exception:
        # The backend raised (a dropped connection, a removed container): no lines, so no verdict either.
        return [], "backend_unanswered"
    if isinstance(answer, Mapping) and answer.get("hermes_interrupted"):
        return [], "interrupted"
    if whole and (not isinstance(answer, Mapping) or answer.get("hermes_timed_out")
                  or str(answer.get("returncode", "")).strip() != "0"):
        return [], "backend_unanswered"
    output = answer.get("output") if isinstance(answer, Mapping) else None
    output = output if isinstance(output, str) else ""
    return [_TERMINAL_ESCAPES.sub("", line) for line in output.splitlines()], ""


def _ready(
    action: str, record: dict[str, Any], path: Path, derived: Mapping[str, Mapping[str, Any]],
    children: list[dict[str, Any]], omh_home: Path, hermes_home: Path, now: float, shown: set[str] | None, *,
    task: str, live: Collection[str], say: str = "",
    settled: Mapping[str, Any] | Sequence[Mapping[str, str]] | None = None, budget: Mapping[str, int] | None = None,
    limits: dag_run.Limits = dag_run.DEFAULT_LIMITS, ignored: tuple[str, ...] = (), note: str = "",
    carry: Mapping[str, Any] | None = None, joined: bool = False,
    scheduling_history: list[dict[str, Any]] | None = None,
) -> str:
    """``note`` is appended after every instruction the reply builds, so it never stands in for one of them.
    ``carry``: what a define's ``carry_forward`` carried and did not (`dag_run.carry_forward`). ``settled``: the one
    node a settle closed, or the list a batch ``settles`` closed."""
    slots = free_slots(hermes_home)
    if budget is not None:
        slots["oneshot"] = dict(budget)  # only in a one-shot session: an interactive payload is unchanged
    task_budget = _wave_budget(record, derived, budget, now, limits=limits)
    if action == "settle":
        # A refusal here leaves the just-written outcome intact and reaches _settled_next_refused.
        _continuation_guard(record, derived, hermes_home, children, task_budget)
    nodes = {str(node["id"]): node for node in record["nodes"]}
    # Each ready coding node goes to its chosen owner's fanout, never to delegate_task; checks and readers stay native.
    offered = dag_run.offerable(record, derived, now, limits=limits)
    exports, unavailable, owner_say = _owner_exports(record, derived, offered, live)
    coding = [node_id for entry in exports for node_id in entry["nodes"]]
    # A held node (its chosen owner left the operator file) goes nowhere: not to its owner, not to delegate_task.
    coding.extend(unavailable)
    # A run on a Docker or SSH terminal pins where its handoff files live before its first node goes out, and with no
    # terminal up to ask, hands out nothing yet.
    pinned, waits = False, ""
    if record.get("backend") in REMOTE_BACKENDS and "handoff_root" not in record and set(offered) - set(coding):
        root, waits = backend_root(task)
        if root is not None:
            record["handoff_root"] = root
            pinned = True
    # A run defined before the person turned isolation on: nothing goes to a child while it is on.
    isolated = not waits and _isolation_holds(record, offered, coding, hermes_home)
    backend = delegation_backend(omh_home, hermes_home)
    local_held = [node_id for node_id in dag_run.local_blocked(record, offered, backend) if node_id not in coding]
    # One completion per call (Hermes' default): the nodes of a category go apart where one finishing first lets
    # other work start (`dag_run.calls_for`). With a completion per node there is nothing to wait for in a call.
    read_workspace = dag_workspace.reader(record, omh_home, kanban_dag_evidence)
    # A joined turn (a card) runs its calls one after the other: only tasks of one call run at the same time.
    together = (backend or {}).get("backend") == "omh" and _joined_turn()
    scheduling: dict[str, Any] = {}
    budget_held: list[str] = []
    calls, held = ([], []) if waits or isolated else dag_run.calls_for(
        record, derived, free_slots=slots["free"], per_call=slots["cap"], omh_home=omh_home, now=now, skip=coding,
        task_budget=task_budget, backend=backend, limits=limits, read_workspace=read_workspace,
        separate=not slots["independent_completions"] and not together, together=together,
        children=children if scheduling_history is None else scheduling_history, scheduling=scheduling,
        held_for_budget=budget_held,
        duration_routes=_duration_routes(omh_home, hermes_home) if limits.schedule in ("shadow", "duration") else None)
    # With the one-shot budget spent, a held node never gets a child: once nothing else is out, it is the parent's.
    spent_out = task_budget is not None and held and task_budget - sum(len(call["tasks"]) for call in calls) <= 0
    mine: list[str] = []
    if spent_out and not calls and not any(info["state"] in dag_run.LIVE for info in derived.values()):
        mine = list(held)
        if any(nodes[node_id].get("identity") for node_id in mine):
            raise dag_run.DagRefusal(
                "identity_capability_unavailable",
                "The child budget is spent; this session cannot apply a selected node's prompt and model policy.")
        for node_id in mine:
            attempt = dag_run.hand_out(nodes[node_id], derived[node_id]["state"], now,
                                       token=dag_run.wants_token(record, nodes[node_id]), omh_home=omh_home,
                                       record=record, read_workspace=read_workspace)
            attempt["lane"] = "parent"
        held = []
    # A fast run keeps its verify node for the parent (`dag_run.parent_nodes`): no child takes it, so the parent's
    # own turn is its VERIFY commands and its handoff, and the node settles from that. `calls_for` never puts it in a
    # call; here it goes out on the parent lane, with the criteria token a verify child would get.
    fast_nodes = dag_run.parent_nodes(record)
    parent_handed: list[str] = []
    # A fast verify node this session cannot honour: an identity's model and prompt policy, or a local model's
    # promise, belong to a child. Admission refuses both now; an older record may still carry one, and it is never
    # handed to the parent lane.
    off_lane = [node_id for node_id in fast_nodes
                if nodes[node_id].get("identity") or bool(nodes[node_id].get("local")) or node_id in local_held]
    # Isolation holds child dispatch only: the parent's own check needs no worktree, so a mixed wave still gets it.
    # One check at a time per conversation: each binds the parent's writes to its scope (`dag_scope_guard`), so a
    # second one stays ready (`held_for_parent`) until the open one, in this run or another, is settled.
    parent_waiting: list[str] = []
    parent_busy: list[str] = []
    if fast_nodes and not waits:
        candidates = [node_id for node_id in offered
                      if node_id in fast_nodes and node_id not in coding and node_id not in off_lane]
        if candidates:
            # The scan of this conversation's other runs and the hand-out are one step under the conversation's
            # parent-lane lock, and the record is written before it is released: two calls on two fast runs that
            # overlap (each under its own run lock) cannot both see no open check and both hand one out.
            with dag_run.locked(_parent_lane_lock_path(record, omh_home, hermes_home)):
                parent_busy = [*dag_run.parent_lane_open(record),
                               *_parent_lane_elsewhere(record, omh_home, hermes_home)]
                parent_handed = [] if parent_busy else candidates[:1]
                parent_waiting = candidates[len(parent_handed):]
                for node_id in parent_handed:
                    attempt = dag_run.hand_out(nodes[node_id], derived[node_id]["state"], now,
                                               token=dag_run.wants_token(record, nodes[node_id]), omh_home=omh_home,
                                               record=record, read_workspace=read_workspace)
                    attempt["lane"] = "parent"
                if parent_handed:
                    record["updated_at"] = now
                    dag_run.write_run(path, record)
    if calls or pinned or mine or parent_handed:
        record["updated_at"] = now
        dag_run.write_run(path, record)
        derived = derive_for_dispatch(record, children, now, omh_home)
    extra: dict[str, Any] = {"calls": calls, "slots": slots}
    if scheduling:
        extra["scheduling"] = scheduling
    if budget_held:
        extra["held_for_budget"] = budget_held
        say = " ".join(part for part in (say, (
            f"Native handout budget holds {', '.join(budget_held)}. Keep these nodes pending. "
            "Do not dispatch them or substitute another executor.")) if part)
    backend_say = _backend_say(calls)
    if backend_say:
        say = " ".join(part for part in (say, backend_say) if part)
    if held:
        extra["held_for_slots"] = held
    if local_held and not (waits or isolated):
        extra["held_for_local_model"] = local_held
        say = " ".join(part for part in (say, _local_say(local_held, backend)) if part)
    # The nodes on the parent lane now: the one-shot budget's (mine) and a fast run's verify node. A fast run's verify
    # node stays named while it waits on the parent, so a later ready call repeats the instruction.
    # None while the person holds the run: a node already out on the parent's lane waits for their resume too.
    on_parent = [node_id for node_id in fast_nodes
                 if derived[node_id]["state"] == "handed_out"
                 and (nodes[node_id].get("attempts") or [{}])[-1].get("lane") == "parent"
                 and record.get("paused_at") is None]
    for_parent = [*mine, *(node_id for node_id in on_parent if node_id not in mine)]
    if for_parent:
        extra["for_parent"] = for_parent
    if parent_waiting:
        extra["held_for_parent"] = parent_waiting
    if settled is not None:
        extra["settled"] = ([dict(item) for item in settled] if isinstance(settled, (list, tuple))
                            else dict(settled))
    extra.update(_export_fields(exports))
    say = " ".join(part for part in (say, _export_say(exports), owner_say) if part)
    if action in ("define", "repair", "extend"):
        extra["topology"] = record["topology"]
        extra["lint"] = served_lint(record["lint"], omh_home, hermes_home)
        if action == "define":
            if not dag_run.run_criteria(record) and not record.get("fast"):
                # Advice on the define reply alone: the stored record stays as a run without criteria always was. A
                # fast run leaves out all three of `no_review_node`, `no_judgement_node` and this one.
                extra["lint"] = [*extra["lint"], "no_goal_criteria"]
            # A graph that could have run fast is told so once, on the reply that defined it.
            extra["lint"] = [*extra["lint"], *dag_run.define_fast_lint(record)]
            if joined and not together:
                extra["lint"] = [*extra["lint"], *dag_run.joined_batch_lint(record)]
    if carry is not None:
        extra["carry_forward"] = dict(carry)
        moved = carry["carried"]
        verifiers = [str(node["id"]) for node in record["nodes"] if dag_run.is_verification(node)]
        say = " ".join(part for part in (say, (
            f"Carried {len(moved)} of {len(record['nodes'])} nodes from run {carry['from_run']} without running them "
            f"({', '.join(item['id'] for item in moved)}); their dependents read the earlier handoffs. The verify node "
            f"({', '.join(verifiers)}) still runs over every node, carried ones included." if moved else
            f"carry_forward carried nothing: no earlier run of this goal at base {carry['base']} had an unchanged "
            "accepted node, so every node runs.")) if part)
    if mine:
        say = " ".join(part for part in (say, (
            f"The one-shot child budget is spent (delegation.oneshot_max_children is {budget['limit']}, "
            f"{budget['spent']} started), so no child can take {', '.join(mine)}. Do "
            f"{'it' if len(mine) == 1 else 'each'} yourself in this session, write "
            f"{'its handoff' if len(mine) == 1 else 'each handoff'} ("
            + "; ".join(f"{node_id}: {dag_run.node_handoff(record, omh_home, node_id)}" for node_id in mine)
            + "), and settle it; do not call delegate_task for it.")) if part)
    elif spent_out:
        # Added to whatever else the reply says (a provider-error retry's offer, for one): no child takes these.
        say = " ".join(part for part in (say, (
            f"The one-shot child budget has no child left for {', '.join(held)} "
            f"(delegation.oneshot_max_children is {budget['limit']}, {budget['spent']} started): dispatch the "
            "calls returned, settle the nodes out, and call ready again; the rest is then yours to do in this "
            "session.")) if part)
    if on_parent:
        say = " ".join(part for part in (say, _fast_parent_say(record, nodes, on_parent, omh_home)) if part)
    if any(dag_run.is_verification(nodes[node_id]) for node_id in for_parent):
        say = " ".join(part for part in (say, dag_workspace.brief(record)) if part)
    if parent_waiting:
        first = parent_busy[0] if parent_busy else parent_handed[0]
        say = " ".join(part for part in (say, (
            f"One parent check at a time: {', '.join(parent_waiting)} "
            f"{'stays' if len(parent_waiting) == 1 else 'stay'} ready until {first} is settled. Finish and settle "
            f"{first} first (or cancel its run), then call ready.")) if part)
    stalled = [node_id for node_id in off_lane if node_id in offered]
    if stalled:
        say = " ".join(part for part in (say, _fast_off_lane_say(nodes, stalled)) if part)
    for node_id in [*mine, *on_parent]:
        # A verify node the parent does itself writes the criterion lines its child would have been told.
        say = " ".join(part for part in (say, _criterion_lines_say(record, nodes, node_id)) if part)
    if not say and held and not calls:
        say = "No delegate_task slot is free; end the turn and call ready again after a completion."
    if waits:
        instruction = TERMINAL_INTERRUPTED if waits == "interrupted" else TERMINAL_FIRST
        say = " ".join(part for part in (say, instruction.format(backend=record["backend"])) if part)
    elif isolated:
        say = " ".join(part for part in (
            say, WORKTREE_ISOLATION_CHILDREN_HELD if on_parent else WORKTREE_ISOLATION_HELD) if part)
    say = " ".join(part for part in (say, note) if part)
    ready_spend_block = (
        _spend_blocked_reason(hermes_home, record, children)
        if dag_run.run_state(record, derived) == "stopped" else ""
    )
    return _result(action, record, derived, shown, say=say, extra=extra, now=now, limits=limits, ignored=ignored,
                   unavailable=unavailable, spent=(hermes_home, children),
                   oneshot_remaining=task_budget, spend_blocked_reason=ready_spend_block)


def _batch_settle(args: Mapping[str, object], record: dict[str, Any], path: Path,
                  derived: Mapping[str, Mapping[str, Any]], children: list[dict[str, Any]], omh_home: Path,
                  hermes_home: Path, now: float, shown: set[str] | None, *, task: str, live: Collection[str],
                  budget: Mapping[str, int] | None, limits: dag_run.Limits, ignored: tuple[str, ...]) -> str:
    """`settle` with ``settles``: several nodes closed in one call, all of them or none (`dag_run.settle_many`).

    Each item's handoff is read where its child wrote it, as a single settle
    reads one, and its criteria too when it is a verify node of a run with
    criteria. A refused item records nothing: the record file stays as it was.
    """

    def handoff_task(node_id: str) -> str:
        child = derived[node_id].get("child") or {}
        return str(child.get("subagent_id") or task)

    def check_observed(rec: Mapping[str, Any], vnode: Mapping[str, Any]) -> tuple[str, list[str], dict[str, dict[str, str]]]:
        ws = str(rec.get("workspace_root") or "") or _workspace_root(task) or os.getcwd()
        return kanban_dag_evidence.verify_observed_criteria(
            rec,
            vnode,
            omh_home=omh_home,
            workspace=ws,
            board=os.environ.get("HERMES_KANBAN_BOARD", "").strip(),
            task_id=os.environ.get("HERMES_KANBAN_TASK", "").strip(),
            kanban_run_id=os.environ.get("HERMES_KANBAN_RUN_ID", "").strip(),
            hermes_home=hermes_home,
        )

    settled = dag_run.settle_many(
        record, args.get("settles"), children=children,
        read_workspace=dag_workspace.reader(record, omh_home, kanban_dag_evidence),
        read_handoff_for=lambda node_id: read_handoff(record, omh_home, node_id, handoff_task(node_id)),
        read_criteria_for=lambda node_id: read_handoff_criteria(record, omh_home, node_id, handoff_task(node_id)),
        now=now,
        verify_observed_criteria=check_observed)
    record["updated_at"] = now
    dag_run.write_run(path, record)
    derived = derive_for_dispatch(record, children, now, omh_home)
    try:
        return _ready("settle", record, path, derived, children, omh_home, hermes_home, now, shown, task=task,
                      live=live, settled=settled, budget=budget, limits=limits, ignored=ignored)
    except dag_run.DagRefusal as refusal:
        # `settle_many` replaced the record and it is written: the reply says so instead of calling the batch refused.
        return _settled_next_refused("settle", record, derived, shown, settled, refusal, now=now, limits=limits,
                                     ignored=ignored, hermes_home=hermes_home, children=children)


def _parked_say(node_id: str, record: Mapping[str, Any], now: float, *, armable: bool) -> str:
    """What a park is told: when the node goes out again, and what brings the turn that sends it.

    A session resumes only when a person writes to it or Hermes delivers a completion notice
    (`remote_wait_nudge`), and OMH starts no timer, so a park nothing listens for is offered again only when a
    later turn happens to call `ready`. Read from the run records and Hermes session stores of one machine
    (2026-10-25 to 2026-12-01, 35 parks that were resumed; not a committed artifact): half went out more than 18
    minutes after their ``wake_at`` and a tenth more than six hours after. ``armable``: not in a one-shot session,
    which ends with its turn and has no later notice to wait for.

    The call it gives names the run (a bare ``node`` would go to the conversation's newest run) and the handle
    (`dag_run.wake` leaves a later park of the same node alone when an earlier wait's watcher ends).
    """
    attempt = next(item for item in record["nodes"] if str(item["id"]) == node_id)["attempts"][-1]
    deadline = float(attempt["wake_at"])
    say = (f"Node {node_id} is parked on {attempt['handle']} and is offered again at its wake_at "
           f"({time.strftime('%Y-%m-%d %H:%M', time.gmtime(deadline))} UTC) at the latest.")
    if not armable:
        return say
    return (f"{say} Nothing wakes this session by itself, and OMH starts no timer: arm the wait now with terminal "
            "(background=true, notify=true) on a command that exits when that work ends (a CI run: `gh pr checks "
            f"<number> --watch` or `gh run watch <id>`; anything else: `sleep {max(1, int(deadline - now))}`). When "
            "its notice opens a turn, or the notice of a process the child handed to you, whatever the exit code, "
            f"call omh_dag action=ready run={record['run']} node={node_id} "
            f"handle={json.dumps(str(attempt['handle']), ensure_ascii=False)}: the node goes out at once, before "
            "wake_at, and its child reads what the wait came to. Do not poll in the foreground.")


def _isolation_holds(record: Mapping[str, Any], offered: list[str], coding: list[str], hermes_home: Path) -> bool:
    """Whether a node `ready` would hand to `delegate_task` is held because each child would get its own worktree.

    A fast run's verify node is no child's (`dag_run.parent_nodes`): it runs in this session, so holding it for a
    worktree no child would get is no hold at all, and `_ready` hands it to the parent while the children wait.
    Child tasks are held as before.
    """
    children = set(offered) - set(coding) - set(dag_run.parent_nodes(record))
    return bool(children) and worktree_isolation_on(hermes_home, str(record.get("backend") or ""))


def _parent_lane_lock_path(record: Mapping[str, Any], omh_home: Path, hermes_home: Path) -> Path:
    """The one lock every run of this conversation takes to hand the parent a fast check (`_ready`).

    Keyed on the conversation's first session id, sorted, so each of its rotated segments finds the same file.
    """
    session = str(record.get("session_id") or "")
    owners = sorted({session, *_kanban_board_reader.conversation_session_ids(hermes_home, session)} - {""})
    return dag_run.session_dir(omh_home, owners[0] if owners else session) / "parent-lane"


def _parent_lane_elsewhere(record: Mapping[str, Any], omh_home: Path, hermes_home: Path) -> list[str]:
    """Fast verify nodes out on the parent lane in this conversation's other runs, as ``<node> in run <run>``."""
    session = str(record.get("session_id") or "")
    owners = sorted({session, *_kanban_board_reader.conversation_session_ids(hermes_home, session)} - {""})
    found: list[str] = []
    for owner in owners:
        for other, _path in dag_run.session_runs(omh_home, owner):
            if str(other.get("run")) == str(record["run"]) and str(other.get("session_id")) == session:
                continue
            # A paused run's check counts: it is the parent's again at the resume, and one check is out at a time.
            found.extend(f"{node_id} in run {other['run']}"
                         for node_id in dag_run.parent_lane_open(other, through_pause=True))
    return sorted(found)


def _backend_say(calls: list[dict[str, Any]]) -> str:
    """What the parent does with calls under a non-default Hermes delegation backend, or ``""``."""
    routes = [call["route"] for call in calls if "backend" in call["route"]]
    if not routes:
        return ""
    backend = routes[0]["backend"]
    if backend == "model_map":
        loose = sorted({route["category"] for route in routes if route.get("status") != "option_selected"})
        text = ("Hermes routes children with its model_map backend: do not call omh_delegate_route; pass the "
                "tasks unchanged, each with its `option`.")
        if loose:
            text += (f" No option of the user's runs {', '.join(loose)}: those tasks carry none and run on the "
                     "backend's default.")
        return text
    if backend == "omh":
        return ("OMH picks each child's model from the `[dag:...]` mark in its goal: do not call omh_delegate_route, "
                "and pass the tasks unchanged.")
    return (f"Hermes routes children with its {backend} backend, which OMH does not route: do not call "
            "omh_delegate_route, and pass the tasks unchanged.")


def _criterion_lines_say(record: Mapping[str, Any], nodes: Mapping[str, Mapping[str, Any]], node_id: str) -> str:
    """The line a parent that runs a verify node itself is told to write per criterion, as its child would be told.

    ``""`` for a run without criteria, and for any node that is no verify node.
    """
    criteria = [str(item["id"]) for item in dag_run.run_criteria(record)]
    if not criteria or not dag_run.is_verification(nodes[node_id]):
        return ""
    return (f"In {node_id}'s handoff write one line per criterion ({', '.join(criteria)}): "
            f"`CRITERION <id> #{dag_run.attempt_token(nodes[node_id])}: met | unmet | unobserved - "
            "<the command you ran and what it showed>`."
            + "".join(f" {line}" for line in dag_run.check_instructions(record)))


def _fast_parent_say(record: Mapping[str, Any], nodes: Mapping[str, Mapping[str, Any]], ids: Sequence[str],
                     omh_home: Path) -> str:
    """What a fast run's parent is told when its verify node is its own turn (`for_parent`): run the VERIFY commands
    itself, write the handoff there, and settle the node."""
    one = len(ids) == 1
    paths = "; ".join(f"{node_id}: {dag_run.node_handoff(record, omh_home, node_id)}" for node_id in ids)
    return (f"This run is fast: no child runs {', '.join(ids)}. Run {'its' if one else 'each'} VERIFY commands "
            f"yourself in this session (do not call delegate_task for {'it' if one else 'them'}), write "
            f"{'its handoff' if one else 'each handoff'} ({paths}), and settle {'it' if one else 'them'}.")


def _fast_off_lane_say(nodes: Mapping[str, Mapping[str, Any]], ids: Sequence[str]) -> str:
    """Why a fast run's verify node is neither a child's nor this session's: it names an identity, or is local."""
    reasons = []
    for node_id in ids:
        node = nodes[node_id]
        if node.get("identity"):
            reasons.append(f"{node_id} names identity {node['identity']}, whose model and prompt policy this session "
                           "cannot apply")
        else:
            reasons.append(f"{node_id} is local, and this session makes no local-only promise")
    return (f"A fast run's verify node runs in this session, but {', '.join(ids)} cannot run here: "
            f"{'; '.join(reasons)}. Remove the identity or the local flag, or define the run again without `fast` "
            "so a child on that route runs it.")


def _settled_next_refused(action: str, record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
                          shown: set[str] | None, settled: object, refusal: dag_run.DagRefusal, *, now: float,
                          limits: dag_run.Limits, ignored: tuple[str, ...], hermes_home: Path,
                          children: list[dict[str, Any]], also: str = "") -> str:
    """The reply for a settle whose nodes are on disk but whose next wave `ready` refused: `status: ok`, `settled`, and
    the refusal as `next_refused`, so a batch that was written is never reported as refused. ``also``: what the
    settle itself had to say (a park's wait to arm, a handoff that was not checked), which the refusal must not
    swallow."""
    named = (", ".join(f"{item.get('node', '')} as {item.get('outcome', '')}" for item in settled)
             if isinstance(settled, (list, tuple))
             else f"{settled.get('node', '')} as {settled.get('outcome', '')}" if isinstance(settled, Mapping) else "")
    say = (f"Recorded {named}, but scheduling the next wave was refused ({refusal.reason}): {refusal.say} "
           "The settlements are on disk, so settling them again is refused as node_not_out: fix what the refusal "
           "names, then call ready.")
    if also:
        say = f"{say} {also}"
    payload: dict[str, Any] = {"calls": [],
                               "settled": ([dict(item) for item in settled] if isinstance(settled, (list, tuple))
                                           else dict(settled) if isinstance(settled, Mapping) else settled),
                               "next_refused": {"reason": refusal.reason, "say": refusal.say}}
    return _result(action, record, derived, shown, say=say, extra=payload, now=now, limits=limits, ignored=ignored,
                   spent=(hermes_home, children))


def _local_say(held: list[str], backend: Mapping[str, Any] | None) -> str:
    """Why local nodes were not handed out, and what the person can do; OMH never sends them to another model."""
    names = ", ".join(held)
    tried = str((backend or {}).get("backend") or "") == "model_map" and any(
        (backend or {}).get("local_options", {}).values())
    reason = ("every local model_map option for them has failed" if tried
              else "no local model is set up for them: they need a model_map option whose base_url is on this "
                   "machine or its private network (localhost, 192.168.x, a .local host), or provider lmstudio "
                   "or llamacpp")
    return (f"Nodes {names} are local and were not handed out: {reason}. They never go to a cloud model. Tell the "
            "person, who can add or fix a local option (`hermes delegation config`), or settle them blocked.")


def served_lint(findings: list[str], omh_home: Path, hermes_home: Path) -> list[str]:
    """The run's lint as the parent reads it, so the advice never moves a node to a category the user's options cannot
    run: under Hermes' model_map backend, `review_not_review_category` is dropped where no option serves either review
    lane (`review-deep`, `review-wide`) but some serve `unspecified-high`, and `no_judgement_node` where no option
    serves `ultrabrain`, the category its advice names (an `architect` or `forensics` option does not run an
    `ultrabrain` node). The stored record keeps both findings."""
    marker = "review_not_review_category:"
    if not any(finding.startswith(marker) or finding == "no_judgement_node" for finding in findings):
        return findings
    # Empty unless model_map options were read; once read, every category has a (possibly empty) list.
    options = (delegation_backend(omh_home, hermes_home) or {}).get("options") or {}
    drop_review = bool(options.get("unspecified-high")) and not any(
        options.get(lane) for lane in dag_run.REVIEW_CATEGORIES)
    drop_judgement = bool(options) and not options.get("ultrabrain")
    return [finding for finding in findings
            if not (drop_review and finding.startswith(marker))
            and not (drop_judgement and finding == "no_judgement_node")]


def delegation_backend(omh_home: Path, hermes_home: Path) -> dict[str, Any] | None:
    """Hermes' delegation backend for `calls_for`; ``None`` under `default` (routes go through omh_delegate_route).

    Under `model_map` it carries each category's option names in chain
    order. Read-only: nothing in the user's config is written.
    """
    mode = read_backend_mode(hermes_home)
    if mode["backend"] == DEFAULT_BACKEND:
        return None
    routes, _status = load_model_provider_routes(omh_home)
    chains = effective_mixture_category_chains(omh_home, hermes_home, active_project=True)
    definitions = _omh_identities.identity_definitions(omh_home)
    identity_chains = {name: definition["model_chain"]
                       for name, definition in definitions.items()
                       if definition.get("model_chain")}
    local_mode = {**mode, "options": [option for option in mode.get("options", []) if is_local_option(option)]}
    return {"backend": mode["backend"], "status": mode["status"],
            "options": category_options(mode, chains, routes),
            "local_options": category_local_options(mode, chains, routes),
            "identity_chains": identity_chains,
            "identity_options": category_options(mode, identity_chains, routes),
            "identity_local_options": category_options(local_mode, identity_chains, routes)}


def _duration_routes(omh_home: Path, hermes_home: Path) -> dict[str, dag_run.DurationRoute]:
    """Model identities comparable to observed child times. A dynamic or unreadable route stays unknown."""
    mode = read_backend_mode(hermes_home)
    if mode["status"] != "read":
        return {}
    if mode["backend"] == "model_map":
        return {item["name"]: (item["provider"], item["model"], item.get("reasoning_effort") or "")
                for item in mode["options"] if item.get("provider") and item.get("model")}
    if mode["backend"] != DEFAULT_BACKEND:
        return {}
    provider = read_session_provider(hermes_home)
    routes, _ = load_model_provider_routes(omh_home)
    result = {}
    for category, chain in effective_mixture_category_chains(omh_home, hermes_home).items():
        if chain:
            alias, effort = chain[0]
            model, owner = resolve_provider_model(alias, routes=routes)
            if model and (owner or provider):
                result[category] = (owner or provider, model, effort)
    return result


# Profile settings under `plugins.entries.omh.settings.<name>`.
_BUDGET_SETTINGS = ("dag_native_handouts", "dag_verify_handouts")
DAG_LIMIT_SETTINGS = ("dag_stale_after_s", "dag_stuck_after_s", "dag_max_lost_reoffers", "dag_schedule",
                      *_BUDGET_SETTINGS)


def dag_limits(hermes_home: Path) -> tuple[dag_run.Limits, tuple[str, ...]]:
    """The run marks this profile sets, and the names of settings it wrote but this cannot use. Read-only.

    ``dag_stale_after_s``: how long a node no child took waits before ``ready``
    offers it again. ``dag_stuck_after_s``: how long a node may stay open before
    every view names it; ``0`` turns that off. ``dag_max_lost_reoffers``: how
    many times a node whose child a restart ended is offered again. A time
    mark under `dag_run.MIN_MARK_SECONDS` is raised to it, a count above
    `dag_run.MAX_LOST_REOFFERS_LIMIT` lowered to it; a value that is not a
    number, or a config this cannot read, keeps the default and is named.
    ``dag_schedule`` is off, shadow or duration. Native handout limits are
    frozen for new runs at definition, with a separate verify reserve.
    """
    config = Path(hermes_home) / "config.yaml"
    try:
        text = config.read_text(encoding="utf-8")
    except FileNotFoundError:
        if not config.is_symlink():
            return dag_run.DEFAULT_LIMITS, ()
        return dag_run.Limits(invalid_native_budget=True), DAG_LIMIT_SETTINGS
    except (OSError, UnicodeDecodeError):
        return dag_run.Limits(invalid_native_budget=True), DAG_LIMIT_SETTINGS
    # A host may load flow mappings or aliases that the block reader cannot
    # interpret. Never turn an unreadable declaration into unlimited work.
    declared = {key for key in _BUDGET_SETTINGS if key in text and any(
        re.search(rf"""(?<![\w-]){key}['"]?\s*:""", line)
        for line in text.splitlines() if not line.lstrip().startswith("#")
    )}
    values: dict[str, Any] = {}
    ignored: list[str] = []
    for name in DAG_LIMIT_SETTINGS:
        try:
            raw = runtime_paths.plugin_setting_text(text, name)
        except runtime_paths.RuntimeBindingError:
            return dag_run.Limits(invalid_native_budget=bool(declared)), DAG_LIMIT_SETTINGS
        if raw is None and name not in declared:
            continue
        if name in _BUDGET_SETTINGS:
            if raw is not None and re.fullmatch(r"[0-9]{1,9}", raw.strip()):
                values[name.removeprefix("dag_")] = int(raw)
            else:
                values["invalid_native_budget"] = True
                ignored.append(name)
            continue
        if name == "dag_schedule":
            mode = raw.strip().lower()
            if mode in ("off", "shadow", "duration"):
                values["schedule"] = mode
            else:
                ignored.append(name)
            continue
        try:
            number = float(raw.strip())
        except ValueError:
            ignored.append(name)
            continue
        if number != number or number in (float("inf"), float("-inf")) or number < 0:
            ignored.append(name)
        elif name == "dag_max_lost_reoffers":
            values["max_lost_reoffers"] = min(int(number), dag_run.MAX_LOST_REOFFERS_LIMIT)
        elif name == "dag_stuck_after_s" and number == 0:
            values["stuck_after_s"] = 0.0
        else:
            values[name.removeprefix("dag_")] = max(number, dag_run.MIN_MARK_SECONDS)
    return dag_run.Limits(**values), tuple(ignored)


def _profile_default_repair_cycles(hermes_home: Path) -> int | None:
    """Profile default for a run's repair cap when `define` omits `max_repair_cycles`.

    Reads ``plugins.entries.omh.settings.dag_default_max_repair_cycles`` (an integer in
    ``[MAX_REPAIR_CYCLES, MAX_REPAIR_CYCLES_LIMIT]``). Missing or inaccessible config means the legacy
    default (None); an out-of-range or non-integer value is refused instead of silently using 2.
    """
    try:
        text = (Path(hermes_home) / "config.yaml").read_text(encoding="utf-8")
    except OSError:
        return None
    except UnicodeDecodeError as exc:
        raise dag_run.DagRefusal(
            "invalid_max_repair_cycles", "Check the profile encoding or pass max_repair_cycles explicitly on define.",
        ) from exc
    try:
        raw = runtime_paths.plugin_setting_text(text, "dag_default_max_repair_cycles")
    except runtime_paths.RuntimeBindingError as exc:
        raise dag_run.DagRefusal(
            "invalid_max_repair_cycles",
            "Write dag_default_max_repair_cycles in block YAML under plugins.entries.omh.settings "
            "or pass max_repair_cycles explicitly on define.",
        ) from exc
    if raw is None:
        return None
    value: int | None
    try:
        value = int(raw.strip())
    except ValueError:
        value = None
    if value is None or not (dag_run.MAX_REPAIR_CYCLES <= value <= dag_run.MAX_REPAIR_CYCLES_LIMIT):
        raise dag_run.DagRefusal(
            "invalid_max_repair_cycles",
            f"plugins.entries.omh.settings.dag_default_max_repair_cycles must be an integer between "
            f"{dag_run.MAX_REPAIR_CYCLES} and {dag_run.MAX_REPAIR_CYCLES_LIMIT}; fix it or pass "
            "max_repair_cycles on define.",
        )
    return value


def _spend_blocked_reason(hermes_home: Path, record: Mapping[str, Any], children: list[dict[str, Any]]) -> str:
    """Optional per-run limit on recorded child spend for post-exhaustion work."""
    try:
        text = (hermes_home / "config.yaml").read_text(encoding="utf-8")
        raw = runtime_paths.plugin_setting_text(text, "dag_max_spend_usd")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError, runtime_paths.RuntimeBindingError):
        return "spend_config_unreadable"
    if raw is None:
        return ""
    try:
        cap = float(raw)
    except ValueError:
        return "invalid_spend_limit"
    if not math.isfinite(cap) or cap < 0:
        return "invalid_spend_limit"
    if cap == 0:
        return "spend_limit_reached"
    usage = closing_usage(hermes_home, record, children)
    if not usage:
        return "spend_unobserved"
    cost = usage.get("cost_usd")
    if (isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0
            or usage.get("cost_partial") or usage.get("children_unrecorded") or usage.get("children_unread")
            or not usage.get("children") or usage.get("priced") != usage["children"]):
        return "spend_unobserved"
    return "spend_limit_reached" if cost >= cap else ""


def _continuation_guard(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
                        hermes_home: Path, children: list[dict[str, Any]], remaining: int | None) -> None:
    """Recheck before later waves, including after a restart or a newly recorded settlement."""
    if not record.get("continuations") or dag_run.run_state(record, derived) not in ("running", "needs_repair"):
        return
    reason = ("oneshot_budget_exhausted" if remaining is not None and remaining <= 0
              else _spend_blocked_reason(hermes_home, record, children))
    if reason:
        raise dag_run.DagRefusal(reason, f"Continuation held ({reason}). Check the budget and child usage before retrying.")


def _result(action: str, record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
            shown: set[str] | None, *, say: str = "", extra: Mapping[str, Any] | None = None,
            now: float | None = None, limits: dag_run.Limits = dag_run.DEFAULT_LIMITS,
            unavailable: Mapping[str, str] | None = None, ignored: tuple[str, ...] = (),
            spent: tuple[Path, list[dict[str, Any]]] | None = None,
            oneshot_remaining: int | None = None, spend_blocked_reason: str = "") -> str:
    """``spent`` is the Hermes home and the ledger children: with it, a finished run carries what its children
    used (`closing_usage`)."""
    now = time.time() if now is None else now
    state = dag_run.run_state(record, derived)
    cap = dag_run.repair_limit(record)
    payload: dict[str, Any] = {
        "schema_version": dag_run.DAG_RESULT_SCHEMA_VERSION,
        "action": action,
        "status": "ok",
        "run": record["run"],
        "name": record["name"],
        "goal": record.get("goal", ""),
        "state": state,
        "counts": dag_run.counts(record, derived),
        "status_line": dag_run.status_line(record, derived, added=dag_added_clause(record, derived, shown), now=now,
                                           limits=limits, messenger=shown is not None),
        "nodes": dag_run.node_rows(record, derived, now),
        "exports": [],
        "claim_boundary": dag_run.DAG_CLAIM_BOUNDARY,
    }
    if record.get("fast"):
        # The run's fast mark (`dag_run.fast_ineligible` decided it at define): its verify node is the parent's.
        payload["fast"] = True
    if cap != dag_run.MAX_REPAIR_CYCLES:
        payload["max_repair_cycles"] = cap
    for row in payload["nodes"]:
        if unavailable and row["id"] in unavailable:
            row["reason"] = unavailable[row["id"]]
    criteria = dag_run.criteria_view(record, derived)
    if criteria is not None:
        payload["criteria"] = criteria
        if any(item.get("control") for item in criteria["items"]) and not record.get("backend"):
            payload["behavior_checks"] = (
                "Before edits, use omh_gather_evidence for each defect with commands=[check,control], "
                'behavior={"phase":"before","ids":[id]}. During verification use after. '
                "On reopening, use status to check freshness without rerunning tests. Settled results are historical.")
    carried = dag_run.carried_nodes(record, derived)
    if carried:
        payload["carried"] = carried  # every view lists them, with the run each came from and why
    stall = dag_run.unresolved_diagnostics(record, derived) if state in ("needs_repair", "stopped") else None
    if stall is not None:
        payload["stall"] = stall
    if state == "needs_repair":
        payload["open"] = dag_run.open_failures(record, derived)
        if not say:
            target = dag_run.repair_targets(record, derived)[0]
            hold = spend_blocked_reason
            if oneshot_remaining == 0:
                hold = "oneshot_budget_exhausted"
            if len(record["nodes"]) >= dag_run.MAX_NODES:
                hold = "max_nodes_reached"
            if hold:
                say = f"Repair held ({hold}). Report the unresolved work and the limit."
            else:
                say = (
                    f"Read the failure and use omh_dag action=repair run={record['run']} node={target} this turn "
                    "if a safe approach remains. From cycle two, re-plan and describe the changed strategy. "
                    "If blocked, name the obstacle and keep working on other eligible nodes."
                )
    elif state == "stopped":
        payload["open"] = dag_run.open_failures(record, derived)
        cont = dag_run.continuation_status(
            record, derived, oneshot_remaining=oneshot_remaining, spend_blocked_reason=spend_blocked_reason,
        )
        payload["continuation"] = cont
        if cont["available"]:
            guidance = dag_run.continuation_guidance(record["run"])
        else:
            guidance = f"Continuation held ({cont['reason']}). {dag_run.continuation_refusal_say(cont['reason'])}"
        say = " ".join(filter(None, (guidance, say)))
    elif record.get("continuations") or (
        state in (dag_run.PAUSED, "cancelled") and dag_run.unresolved_diagnostics(record, derived)["exhausted_roots"]
    ):
        payload["continuation"] = dag_run.continuation_status(
            record, derived, oneshot_remaining=oneshot_remaining, spend_blocked_reason=spend_blocked_reason,
        )
    if state in ("needs_repair", "stopped") and criteria is not None and any(
            item["status"] != "unchecked" for item in criteria["items"]):
        # A failed or blocked check read some criteria: the parent reports how far the goal got, not only the state.
        say = " ".join(part for part in (say, _criteria_say(criteria)) if part)
    verdict, reasons = "", []
    if state in dag_run.FINISHED_STATES:
        # Whether a passing verify node covers the work (`dag_run.goal_verdict`): a done run may still be unverified.
        verdict, reasons = dag_run.goal_verdict(record, derived)
        payload["verdict"] = verdict
        payload["verdict_reasons"] = reasons
        if spent is not None:
            usage = closing_usage(spent[0], record, spent[1])
            if usage is not None:
                payload["usage"] = usage
                payload["usage_line"] = usage_line(record, usage)
    if state == "done":
        left = dag_run.extend_rounds_left(record)
        payload["extend_rounds_left"] = left
        rounds = f"{left} round{'' if left == 1 else 's'} left"
        if verdict == "verified":
            met = "met" if dag_run.shown_verdict(verdict, criteria) == verdict else "met on a helper's word"
            say = say or (
                "Every node is accepted. Check each one against its SCOPE and the goal criteria: when work is "
                f"missing, extend the run ({rounds}); otherwise report the goal {met}."
                if left else
                "Every node is accepted and the extend rounds are spent. Check each one against its SCOPE and the "
                f"goal criteria, then report the goal {met} or what is still open.")
        elif reasons == ["no_producers"]:
            say = say or (
                "Every node is accepted. The run has no declared producers or verification node: "
                "report what the nodes found, and the goal as unverified, not as met.")
        elif left:
            built = [str(node["id"]) for node in record["nodes"]
                     if dag_run.is_producer(node) and derived[str(node["id"])]["state"] != "superseded"]
            # A run of checks alone has no producer to name: the new node repeats the check and is read.
            what = (f"that depends on every producer ({', '.join(built)}) and checks the goal criteria" if built
                    else "that repeats the check and has its handoff read")
            say = say or (
                f"Every node is accepted, but the goal is unverified ({'; '.join(reasons)}). Add a role=verify node "
                f"with omh_dag action=extend {what} ({rounds}); until it passes, do not report the goal met.")
        else:
            say = say or (
                f"Every node is accepted, but the goal is unverified ({'; '.join(reasons)}) and the extend rounds "
                "are spent. Report the goal as unverified, with what is still open; do not report it met.")
        if criteria is not None:
            say = " ".join(part for part in (say, _criteria_say(criteria)) if part)
    if state not in dag_run.FINISHED_STATES:
        # First in whatever the reply says, on every action: the person holds the run, or stopped a node of it.
        say = " ".join(part for part in (dag_run.paused_say(record, derived), say) if part)
    reports = [f"{node_id}: {info['lost_handoff']}" for node_id, info in derived.items() if info.get("lost_handoff")]
    if reports:
        paths = "; ".join(reports[:3])
        if len(reports) > 3:
            paths += f"; {len(reports) - 3} more in the nodes' lost_handoff fields"
        say = (f"{say} A Hermes restart left work to review. Read each handoff ({paths}), check the work and "
               f"call omh_dag action=settle run={record['run']} node=<id> for each. Do not dispatch these nodes "
               "again.").strip()
    lost = dag_run.lost_for_good(record, derived, limits=limits)
    if lost and state != dag_run.PAUSED:
        # Added to whatever else the reply says, on every action: nothing offers these nodes again.
        one = len(lost) == 1
        say = " ".join(part for part in (say, (
            f"Hermes restarted while {'node' if one else 'nodes'} {', '.join(lost)} ran, "
            f"{limits.max_lost_reoffers + 1} times, so {'it is' if one else 'they are'} not offered again: "
            f"settle {'it' if one else 'each'} failed or blocked.")) if part)
    resuming = [str(node["id"]) for node in record["nodes"] if derived[str(node["id"])].get("waiting_resume")]
    if resuming:
        # Added to whatever else the reply says, on every action: Hermes holds these, and a second child would race.
        one = len(resuming) == 1
        say = " ".join(part for part in (say, (
            f"Hermes will resume the child of {'node' if one else 'nodes'} {', '.join(resuming)} on its own "
            f"(delegation.auto_resume): do not dispatch {'it' if one else 'them'} again; "
            f"{'its' if one else 'each'} result arrives as a normal completion.")) if part)
    found = dag_run.stuck(record, derived, now, limits=limits)
    if found:
        # Added to whatever else the reply says, on every action: a silent child gives no other signal.
        payload["stuck"] = [{"id": node_id, "open_for_s": int(age)} for node_id, age in found]
        say = " ".join(part for part in (say, dag_run.stuck_say(record, derived, found, limits)) if part)
    if native := dag_run.native_budget(record):
        payload["native_budget"] = native
    if limits != dag_run.DEFAULT_LIMITS or ignored:
        payload["limits"] = {"stale_after_s": limits.stale_after_s, "stuck_after_s": limits.stuck_after_s,
                             "max_lost_reoffers": limits.max_lost_reoffers}
        if ignored:
            payload["limits"]["ignored"] = list(ignored)
    if action in ("define", "extend"):
        checks = [item for item in dag_run.run_criteria(record) if item.get("check")]
        if checks:
            allowlist = evidence_tool._allowlist()
            root = Path(record.get("workspace_root") or os.getcwd())
            for item in checks:
                reason = ("remote backend" if record.get("backend") else
                          evidence_tool.parse_probe(item["check"], allowlist, root)[1])
                if reason:
                    warning = f"omh_gather_evidence cannot observe criterion {item['id']} here ({reason})."
                    say = " ".join(filter(None, (say, warning)))
    if extra:
        payload.update(extra)
    if action == "settle" and extra and extra.get("settled"):
        closed = extra["settled"]
        for item in closed if isinstance(closed, list) else [closed]:
            node = next(n for n in record["nodes"] if n["id"] == item["node"])
            attempt = next(a for a in reversed(node["attempts"]) if a.get("outcome"))
            if "workspace" in attempt:
                message = f"{node['id']}: {dag_workspace.describe(dag_workspace.view(attempt))}"
                say = (f"{say} {message}" if item["outcome"] == "retry" else f"{message} {say}").strip()
    if say:
        payload["say"] = say
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _criteria_say(view: Mapping[str, Any]) -> str:
    """``Goal criteria: <criteria_count>; not met: c2; could not be checked: c3; not checked yet: c4.``, in plain
    words: for a done run, and for a run whose failed or blocked check read some of them."""
    unchecked = [item["id"] for item in view["items"] if item["status"] == "unchecked"]
    parts = [f"Goal criteria: {dag_run.criteria_count(view)}"]
    if view["unmet"]:
        parts.append(f"not met: {', '.join(view['unmet'])}")
    if view["unobserved"]:
        parts.append(f"could not be checked: {', '.join(view['unobserved'])}")
    if unchecked:
        parts.append(f"not checked yet: {', '.join(unchecked)}")
    return "; ".join(parts) + "."


def usage_line(record: Mapping[str, Any], usage: Mapping[str, Any]) -> str:
    """`DAG feat · 4 children · 182.4k tokens · cache 71.3% · $0.4210 (3/4 priced)`: the run's closing figures."""
    return f"DAG {record['run']} · {run_usage_text(usage)}"


def owner_choices(record: Mapping[str, Any]) -> tuple[str, ...]:
    """The coding owners the request that defined this run named, sorted; () for any other run.

    A configured id counts only when the run's snapshot holds it, so a later edit to the operator file cannot add one.
    """
    owners = record.get("owners")
    if not isinstance(owners, list):
        return ()
    snapshot = set(record.get("registered_owners") or ())
    return tuple(sorted({owner for owner in owners if owner in EXTERNAL_OWNERS or owner in snapshot}))


def _admitted_owners(record: Mapping[str, Any]) -> tuple[str, ...]:
    """The owners this run admitted at define: the built-ins and its frozen configured snapshot."""
    return (*dag_run.EXTERNAL_OWNERS, *(record.get("registered_owners") or ()))


def _apply_default_build_owner(
    record: dict[str, Any], default_owner: str, node_ids: Collection[str] | None = None
) -> None:
    """Assign the standing default build owner to eligible coding nodes that omitted `owner`."""
    scoped = set(node_ids) if node_ids is not None else None
    for item in record["nodes"]:
        if scoped is not None and str(item["id"]) not in scoped:
            continue
        if (
            dag_run.is_coding(item)
            and "owner" not in item
            and not item.get("local")
            and not item.get("identity")
        ):
            item["owner"] = default_owner


def _apply_run_default_build_owner(record: dict[str, Any], added: Sequence[str]) -> None:
    """Apply a run's frozen standing default build owner to newly repaired or extended coding nodes."""
    standing = str(record.get("default_build_owner") or "")
    if standing and standing in owner_choices(record):
        _apply_default_build_owner(record, standing, added)


def _owner_exports(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
                   offered: list[str], live: Collection[str]) -> tuple[list[dict[str, Any]], dict[str, str], str]:
    """Classify each offer once against this call's registry. Only unchosen owners may fall back to native."""
    chosen = owner_choices(record)
    nodes = {str(node["id"]): node for node in record["nodes"]}
    batches: dict[str, list[str]] = {}
    unavailable: dict[str, str] = {}
    notes = []
    for node_id in offered:
        node = nodes[node_id]
        if not dag_run.is_coding(node) or "owner" not in node:
            continue
        owner = str(node["owner"])
        if owner in chosen and owner not in dag_run.EXTERNAL_OWNERS and owner not in live:
            unavailable[node_id] = "owner_unavailable"
            notes.append(f"Node {node_id} names {owner}, which the operator file no longer declares: it is held "
                         "(owner_unavailable) until the owner is configured again; no delegate_task call is made.")
        elif owner in chosen and owner in live and not user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED:
            unavailable[node_id] = user_owner_ids.USER_EXECUTOR_PLATFORM_UNSUPPORTED
            notes.append(f"Node {node_id} is held: external executor {owner} requires macOS or Linux.")
        elif derived[node_id]["state"] == "ready":
            if owner in chosen:
                batches.setdefault(owner, []).append(node_id)
            else:
                notes.append(f"Node {node_id} names {owner}, which the request that defined this run did not name; "
                             "it runs on delegate_task.")
    return ([{"owner": owner, "nodes": batches[owner],
              "next": {"tool": "omh_dag", "action": "export", "owner": owner}} for owner in sorted(batches)],
            unavailable, " ".join(notes))


def _export_fields(exports: list[dict[str, Any]]) -> dict[str, Any]:
    """Always expose exports, retaining the old export object only for a single owner batch."""
    return {"exports": exports, **({"export": exports[0]} if len(exports) == 1 else {})}


def _export_say(exports: list[dict[str, Any]]) -> str:
    return " ".join(
        f"Coding nodes {', '.join(entry['nodes'])} go to {entry['owner']}, the coding owner the person chose: "
        f"call omh_dag action=export owner={entry['owner']} and run the commands it returns. "
        "The calls go to delegate_task as usual." for entry in exports)


def _flag(value: object) -> bool:
    """`provider_error` as given: a bool, or the words true and false; nothing else is read as either."""
    if value is None or isinstance(value, bool):
        return bool(value)
    if isinstance(value, str) and value.strip().casefold() in ("true", "false"):
        return value.strip().casefold() == "true"
    raise dag_run.DagRefusal("invalid_provider_error", "provider_error is true or false.")


def export_units(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], owner: str, *,
                 default_owner: str | None = None) -> list[dict[str, Any]]:
    """The coding nodes that can go to ``owner`` now, as `fanout_contract/v2` units.

    The ready coding nodes, and the waiting ones whose every open parent goes
    in the same owner's batch (the contract keeps their order). A coding node
    that waits on a native or another owner's node goes in a later batch,
    once that node settled.
    """
    # The pure helper keeps its legacy single-owner default; the tool always passes "", so a node names its owner.
    default_owner = owner if default_owner is None else default_owner
    candidates = {str(node["id"]): node for node in record["nodes"]
                  if dag_run.is_coding(node) and node.get("owner", default_owner) == owner
                  and derived[str(node["id"])]["state"] in ("ready", "waiting")}
    chosen: set[str] = set()
    grew = True
    while grew:
        grew = False
        for node_id, node in candidates.items():
            if node_id not in chosen and all(parent in chosen or derived[parent]["state"] in dag_run.SATISFIED
                                             for parent in node["depends_on"]):
                chosen.add(node_id)
                grew = True
    exportable = [node for node in record["nodes"] if str(node["id"]) in chosen]
    if not exportable:
        raise dag_run.DagRefusal("nothing_to_export", "No coding node is ready for the coding owner yet.")
    units = []
    for node in exportable:
        if node.get("identity"):
            raise dag_run.DagRefusal(
                "identity_capability_unavailable",
                "DAG export cannot carry a selected prompt and model policy through this external owner's contract.")
        units.append({
            "unit_id": str(node["id"]),
            "title": str(node["label"]),
            "owner": owner,
            "file_scope": list(node["write_scope"]),
            "depends_on": [parent for parent in node["depends_on"] if parent in chosen],
            "category": str(node["category"]),
        })
    return units


def export_goal(record: Mapping[str, Any], units: list[dict[str, Any]], *, omh_home: Path | None = None) -> str:
    """The goal text frozen into the contract: the run's goal, then each unit's own instructions under its id."""
    nodes = {str(node["id"]): node for node in record["nodes"]}
    lines = [f"DAG run {record['name']}: {record.get('goal') or record['name']}",
             "Each unit's instructions follow under its unit id; do only your own unit's."]
    criteria = dag_run.run_criteria(record)
    if criteria:
        # An exported builder reads what the verify node will judge the run by, as a native one does in `task_for`.
        lines += ["", dag_run.CRITERIA_HEAD_LINE, *(f"- {item['id']}: {item['text']}" for item in criteria)]
    for unit in units:
        node = nodes[unit["unit_id"]]
        prompt = (dag_run.expand_handoffs(str(node["prompt"]), record, node, omh_home)
                  if omh_home is not None else str(node["prompt"]))
        lines += ["", f"## {unit['unit_id']}", prompt]
        # An exported builder gets the focus the verifier will judge it on, as a native one does in `task_for`.
        # The shared-machine line is not repeated here: the fanout unit prompt carries its own
        # (`unit.shared_machine`), and a second copy in the goal section was the g62 verifier's duplicate.
        if node.get("review_focus"):
            lines.append(f"{dag_run.REVIEW_FOCUS_PREFIX}{node['review_focus']}")
        lines.extend(dag_run.contract_lines(node))
    return "\n".join(lines)


def _export(args: Mapping[str, object], record: dict[str, Any], path: Path,
            derived: Mapping[str, Mapping[str, Any]], children: list[dict[str, Any]], omh_home: Path,
            now: float, shown: set[str] | None, *, live: Collection[str], limits: dag_run.Limits = dag_run.DEFAULT_LIMITS,
            ignored: tuple[str, ...] = ()) -> str:
    owner = args.get("owner")
    if not isinstance(owner, str) or dag_run.OWNER_ID.fullmatch(owner) is None or owner not in (
            *dag_run.EXTERNAL_OWNERS, *live):
        raise dag_run.DagRefusal("invalid_owner", "Name a coding owner: a built-in one or an executor id in your "
                                                 "executors file.")
    if owner in live and not user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED:
        raise dag_run.DagRefusal(user_owner_ids.USER_EXECUTOR_PLATFORM_UNSUPPORTED,
                                 "External executors require macOS or Linux.")
    if owner not in owner_choices(record):
        raise dag_run.DagRefusal(
            "owner_not_chosen",
            "The request that defined this run did not name this coding owner, so its nodes run on delegate_task. "
            "A choice counts only for the request it was made in: the person names the owner in a new DAG "
            "request.",
        )
    units = export_units(record, derived, str(owner), default_owner="")
    payload: dict[str, Any] = {"units": units}
    if len(units) > SPAWN_PLAN_THRESHOLD:
        plan = args.get("spawn_plan")
        if not isinstance(plan, Mapping) or any(not str(plan.get(field) or "").strip() for field in SPAWN_PLAN_FIELDS):
            raise dag_run.DagRefusal(
                "spawn_plan_required",
                f"{len(units)} units need a spawn_plan answering {', '.join(SPAWN_PLAN_FIELDS)}.")
        payload["spawn_plan"] = {field: str(plan[field]) for field in SPAWN_PLAN_FIELDS}
    goal = export_goal(record, units, omh_home=omh_home)
    fanout_id = "fanout-" + hashlib.sha256(" ".join(goal.split()).encode("utf-8")).hexdigest()[:12]
    folder = dag_run.handoff_path(omh_home, str(record["session_id"]), str(record["run"]), "x").parent
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Named for the fanout: a later export of the same run must not overwrite one whose commands have not run yet.
    units_file, goal_file = folder / f"{fanout_id}-units.json", folder / f"{fanout_id}-goal.txt"
    units_file.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    goal_file.write_text(goal + "\n", encoding="utf-8")
    for unit in units:
        node = next(item for item in record["nodes"] if item["id"] == unit["unit_id"])
        attempt = dag_run.hand_out(node, derived[unit["unit_id"]]["state"], now)
        attempt["lane"] = "fanout"
    record["updated_at"] = now
    dag_run.write_run(path, record)
    derived = derive_for_dispatch(record, children, now, omh_home)
    offered = dag_run.offerable(record, derived, now, limits=limits)
    exports, unavailable, owner_say = _owner_exports(record, derived, offered, live)
    say = " ".join(part for part in (
        f"These nodes go to {owner} through the fanout bridge; run the commands it returns, then settle each node "
        "from the fanout result.", _export_say(exports), owner_say) if part)
    return _result("export", record, derived, shown, say=say, unavailable=unavailable, extra={
        **_export_fields(exports),
        "fanout": {
            "owner": owner, "fanout_id": fanout_id, "units_file": str(units_file), "goal_file": str(goal_file),
            "commands": export_commands(str(owner), units, fanout_id, units_file, goal_file),
        },
    }, now=now, limits=limits, ignored=ignored)


def export_commands(owner: str, units: list[dict[str, Any]], fanout_id: str, units_file: Path,
                    goal_file: Path) -> list[str]:
    """The commands that dispatch one export. `fanout prepare` freezes no contract for a single unit (it answers
    `redirect_to_run`), so a one-node batch, the usual case once each owner exports its own nodes, goes through
    `omh coding run` with the same goal file instead."""
    if len(units) == 1:
        unit = units[0]
        scope = " ".join(f"--file-scope {shlex.quote(path)}" for path in unit["file_scope"])
        category = unit.get("category")
        category_arg = f"--category {shlex.quote(category)} " if isinstance(category, str) and category.strip() else ""
        return [f"omh coding run --owner {owner} --unit-id {shlex.quote(unit['unit_id'])} {scope} "
                f"{category_arg}--goal-file {shlex.quote(str(goal_file))} --repo-root ."]
    return [
        f'omh coding fanout prepare --goal "$(cat {goal_file})" --units {units_file} --record',
        f"omh coding fanout dispatch {fanout_id} --goal-file {goal_file} --repo-root .",
    ]


def _refused(action: str, reason: str, say: str, *, detail: str = "") -> str:
    payload: dict[str, object] = {"schema_version": dag_run.DAG_RESULT_SCHEMA_VERSION, "action": action,
                                  "status": "refused", "reason": reason, "say": say, "exports": []}
    if detail:
        payload["detail"] = detail
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


# Module scope, not call time (#1979), and guarded so a host missing one still registers the tool (#1623).
try:
    from .. import kanban_board_reader as _kanban_board_reader
    from .. import runtime_reader as _runtime_reader
    from ..hooks import nudge_budget as _nudge_budget
except ImportError as _bundle_import_error:
    _BUNDLE_IMPORT_FAILURE = _bundle_import_error.name or "unknown"
else:
    _BUNDLE_IMPORT_FAILURE = ""

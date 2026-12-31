"""`omh_dag/v1`: one dag-ulw run, its nodes, attempts and repair cycles, and what is ready next.

The `omh_dag` tool (`tools/dag_tool.py`) writes it, and so does the person's
own pause and resume from the OMH TUI (`dag_pause.py`), under the same lock;
the delegation graph (`delegation_graph.py`) reads it. Hermes runs every node:
the parent agent dispatches the ready nodes with its own `delegate_task`, and
nothing here executes, delegates or calls a model.

The record
----------
One JSON file per run under ``<omh_home>/runtime/dag/<session key>/``, keyed
by the durable session that defined it. A reader looks under every segment
of the conversation (`dag_tool.conversation_keys`), so a run survives
Hermes' compaction in either direction. Writes are a temp file and
``os.replace`` under the record's lock.

It holds the plan the parent declared: ids, labels, categories, edges, write
scopes, roles, the goal's separately checkable criteria when the parent gave
them, and each node's prompt, kept so ``ready`` can hand a node out after
the parent's own context was compacted. It holds no child output, summary or
tool history. Data between nodes moves through handoff files whose paths
this module names (`handoff_path`); it reads one only for whether it exists
and, for a verify node of a run with criteria, its ``CRITERION <id>: <status>``
lines, of which an attempt keeps the status word per criterion and nothing
else (`criterion_statuses`). On a Docker or SSH terminal the child writes its file
there, under the ``handoff_root`` the run pins in that terminal user's home
(`node_handoff`), so `dag_tool` asks there (the run records its
``backend`` at define); when nothing can reach that terminal, an accepted
node keeps ``handoff_checked: false`` and every view says
`HANDOFF_NOT_CHECKED`.

State is derived on every read, never stored
--------------------------------------------
A node is ``accepted`` only by the parent's ``settle``. Its child, bound
through the ``[dag:<run>/<node>]`` goal marker the delegation ledger reads at
``subagent_start``, says whether it is running or has returned; a child's own
status is a report, and a returned node waits for ``settle``. A child marked
``lost`` (`dag_tool` found the Hermes process it ran in gone: a restart ends
a child and fires no stop) does not count, so its node is out with no child
and waits for the parent to settle it if a current local report survived
(`dag_tool.derive_for_dispatch`). Otherwise it is offered again at once, at
most `MAX_LOST_REOFFERS` times per attempt, then left to the parent to settle.
A node out longer than `STUCK_AFTER_SECONDS` is named in every view (`stuck`);
the profile can move that mark, the
re-offer wait and the re-offer bound (`Limits`). A failed or blocked node blocks its
dependents and nothing else. ``repair`` adds a group
of repair nodes for a failed or blocked node. Each original node has the
run's repair cap, defaulting to `MAX_REPAIR_CYCLES`. From `REPLAN_CYCLE`
onward the repair brief includes evidence of earlier failures. Once its latest group is
all accepted the original counts as satisfied and the nodes after it read
the group's handoff files, except a verification node (or a role-less writer
guessed as one, ``role_guess``): it runs again, and only its own accepted
re-run satisfies it. Nodes of an earlier group that never got accepted are
superseded once their children stop. ``extend`` adds a round of nodes to a run whose every node passed
when the goal check finds work missing, at most `MAX_EXTEND_ROUNDS` per run.
After exhaustion, the parent can explicitly add one independent round
while the exhausted root stays terminal. Node origins are ``define``,
``repair:<root>``, ``extend:<round>`` and ``extend:stopped:<round>``.

A re-run can carry work forward, only when the parent asks
(``carry_forward``, the base revision the run builds on): a node accepted in
an earlier run of the same goal, base and workspace root, with the same id, prompt, write
scope, depends_on and role, its handoff checked and still on this host, is
recorded ``carried`` and never handed out; its dependents read the earlier
handoff (`carry_forward`). While the reader is kept and not cancelled, even
after it finishes, retention keeps the source run so an extension can read
the same reports. The graph must hold a verify node, which is never
carried, so it runs over the carried work; a carried node whose parent runs
again runs again too.

A small graph can go fast (``fast``, opt-in at define; `fast_ineligible`
decides once and the record keeps the answer): its verify node never rides in
a ``delegate_task`` call but comes back under ``for_parent``, for the parent's
own turn, so the run costs one child fewer. `settle_many` closes several
nodes' attempts in one call, all of them or none.

Waits, and what a call makes a node wait for
--------------------------------------------
Nothing here starts a timer, and nothing wakes a delegated child, so two waits used to cost a run wall time with
no child working. A node whose child handed a long wait back (`LONG_WAIT_LINE`: every task says to, while the node
has a park left and the session outlives its turn) is settled ``parked`` with a ``handle`` and a ``wake_at``; `ready` offers it again from that
deadline on, and at once when the parent names it and its handle (`wake`), which is the turn the watcher the
parent armed opens (`dag_tool._parked_say`). A handoff that still has its ``PARKED:`` line is not accepted
(`HANDOFF_PARKED`, on this host). And Hermes answers a `delegate_task` call once, when its slowest task ends, so
`calls_for` puts the nodes of one category in calls of their own wherever they release different work
(`_releases`), while slots allow.

Every node of a run with criteria reads them in the run-wide block of its task (`CRITERIA_HEAD_LINE`), not the
verify node alone.

The person can pause a run, and stop one child of it
----------------------------------------------------
From the OMH TUI only, and never the parent agent (`dag_pause.py`). Before the
TUI asks Hermes to interrupt a child, the open attempt records who was asked
to stop and when (``stop_asked``: the time and the subagent ids). A child
Hermes then reports ``interrupted`` is the person's stop only when that record
names it and its stop was observed after the ask: its node is ``interrupted``
(`STOPPED`), neither accepted nor failed, never offered and never repaired.
``interrupted`` with no such record, a stop observed before the ask, and any
other failure status stay ``returned`` on the failure path they were on. A
paused run (``paused_at``) hands out nothing by any road (`offerable`).
`resume` closes each stopped attempt with the internal outcome `STOPPED`, so
the node goes out again as a fresh attempt that takes a new token and binds
none of the old children (``not_children``), and that spends no repair cycle
and no provider retry: neither count reads that outcome.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
import copy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import secrets
import shlex
import shutil
import time
from typing import Any, Final
import unicodedata

from . import behavior_evidence, dag_core, dag_workspace
from .awareness_delivery import LOCK_MECHANISM_NONE, _awareness_delivery_lock, _with_windows_retry
from .delegation_ledger import exit_of, ledger_key
from .hermes_delegation import HERMES_MIXTURE_CATEGORY_CHAINS, MIXTURE_CATEGORY_ALIASES
from .iso_datetime import strict_fromisoformat
from .omh_identities import IDENTITY_REFERENCE_RE, resolve_identity

DAG_SCHEMA_VERSION: Final = "omh_dag/v1"
DAG_RESULT_SCHEMA_VERSION: Final = "omh_dag_result/v1"
DAG_DIRNAME: Final = "dag"
MAX_NODES: Final = 48
MAX_RUNS_PER_SESSION: Final = 16
MAX_PROMPT_CHARS: Final = 3_000
MAX_LABEL_CHARS: Final = 80
# A node's `review_focus`: one plain line saying what the parent will look for when it reads the node's work.
MAX_REVIEW_FOCUS_CHARS: Final = 400
MAX_NAME_CHARS: Final = 48
MAX_GOAL_CHARS: Final = 240
MAX_SCOPE_ENTRIES: Final = 16
MAX_SCOPE_CHARS: Final = 200
OVERLAPS_NAMED: Final = 20  # pairs one write_scope_overlap refusal names; the rest are counted
MAX_REASON_CHARS: Final = 200
# The goal split into separately checkable outcomes (`criteria`), each an id and one line, given at define or extend.
MAX_CRITERIA: Final = 12
MAX_CRITERION_CHARS: Final = MAX_GOAL_CHARS
MAX_CRITERION_CHECK_CHARS: Final = 240
CRITERION_FIELDS: Final = frozenset({"id", "text"})
CRITERION_OPTIONAL_FIELDS: Final = frozenset({"check", "control", "waived"})
_CRITERION_CHECK_SHELL_META: Final = re.compile(r"[\n\r;&|`$<>(){}]")
# What a verify node's handoff says per criterion (`criterion_statuses`); a view adds `unchecked` (no read yet).
CRITERION_STATUSES: Final = ("met", "unmet", "unobserved")
# How much of a verify node's handoff is read for its criterion lines; the rest is ignored.
MAX_HANDOFF_READ_BYTES: Final = 262_144
# What a goal over `MAX_GOAL_CHARS` (or not text) is told: the conditions go into criteria, each the state asked for.
GOAL_REFUSED: Final = (
    f"The goal is one short line of at most {MAX_GOAL_CHARS} characters: keep `goal` to what the request is for, and "
    "put each checkable outcome in `criteria` ({id, text}, one line each), each naming the state the person asked "
    "for, not that a check was run or its result reported."
)
# The verify node's producer scope map and a repair node's `git diff` paths are cut at these lengths (per node turn).
SCOPE_MAP_CHARS: Final = 600
LEFTOVER_PATHS_CHARS: Final = 300
MAX_REPAIR_CYCLES: Final = 2
REPLAN_CYCLE: Final = MAX_REPAIR_CYCLES
MAX_REPAIR_CYCLES_LIMIT: Final = 10
MAX_EXTEND_ROUNDS: Final = 2
MAX_STOPPED_CONTINUATIONS: Final = 1
MAX_STRATEGY_CHARS: Final = 240
MAX_PROVIDER_RETRIES: Final = 1
MAX_PARKS: Final = 3
# A child cannot be woken (Hermes arms no completion notice for a delegated child), so a wait it sits through is a
# foreground poll that holds its node open. A wait longer than this is handed back instead (`LONG_WAIT_LINE`).
LONG_WAIT_MINUTES: Final = 10
# The handoff line a child that hands a wait back starts with; the parent settles that node `parked`.
PARKED_PREFIX: Final = "PARKED:"
# A handoff line starting with this hands a judgement back: the node settles escalated with the question as reason.
ESCALATE_PREFIX: Final = "ESCALATE:"
HANDOFF_ESCALATE: Final = "handoff_escalate"
# The fixed set of reasons a checked criterion can fail on; anything else a runner says is `criteria_evidence_invalid`.
FAILURE_REASONS: Final = frozenset({"criteria_unmet", "criteria_unobserved", "criteria_evidence_missing",
                                    "criteria_evidence_invalid", "check_error",
                                    # the runner's own reasons (kanban_dag_evidence) pass through unchanged
                                    "criteria_evidence_failed", "criteria_evidence_skipped",
                                    "criteria_evidence_stale"})
MAX_HANDLE_CHARS: Final = 120
MAX_PARK_SECONDS: Final = 24 * 3600
MAX_RECORD_BYTES: Final = 262_144
LOCK_SECONDS: Final = 5.0
# A node handed out that no child has bound to for this long was not dispatched; `ready` offers it again.
HANDOUT_STALE_SECONDS: Final = 600.0
# A node whose child a Hermes restart ended is offered again at once this many times per attempt, then left to settle.
MAX_LOST_REOFFERS: Final = 3
# A node open this long (handed out, running, or returned and not settled) is named in `say` and the status line.
STUCK_AFTER_SECONDS: Final = 3600.0
# The profile can change the three marks above (`dag_tool.dag_limits`); a time mark is never shorter than this, so a
# child still starting is not offered twice, and at most this many restart re-offers.
MIN_MARK_SECONDS: Final = 60.0
MAX_LOST_REOFFERS_LIMIT: Final = 10
# A child counts for an attempt when it started no earlier than this before the attempt was handed out.
BIND_SLACK_SECONDS: Final = 2.0
CATEGORIES: Final = tuple(HERMES_MIXTURE_CATEGORY_CHAINS)
# The two review lanes (`review` split on 2026-12-10): a `role=review` node takes one of them, and a review step runs
# both side by side, review-deep on the diff and review-wide on the code around it, the parent merging what each finds.
REVIEW_CATEGORIES: Final = frozenset({"review-deep", "review-wide"})
DEEP_CATEGORIES: Final = frozenset({"deep", "deep-work"})
# The categories that carry the one judgement deciding a run (a design decision, a root cause, a contested
# trade-off); a graph this wide with none of them is told to give that node `ultrabrain` (`no_judgement_node`).
JUDGEMENT_CATEGORIES: Final = frozenset({"ultrabrain", "architect", "forensics"})
JUDGEMENT_GRAPH_NODES: Final = 4
# A small run can go fast (`fast`, opt-in at define): the parent runs its one verify node itself, so the run costs
# one child fewer and its verify node never rides in a delegate_task call. The graph limits it holds, checked once at
# define (`fast_ineligible`): at most this many build nodes and nodes in all, one verify node that runs no full suite
# and names no identity and is not local, no baseline node and no node with an owner.
FAST_MAX_BUILD_NODES: Final = 3
FAST_MAX_NODES: Final = 6
# The lint a fast run leaves out: the parent's own verify turn is where review and judgement sit (`run_lint`).
FAST_QUIET_LINT: Final = frozenset({"no_review_node", "no_judgement_node"})
# Why a graph cannot go fast (`fast_ineligible`), in the words the parent's reply names them.
FAST_INELIGIBLE_WORDS: Final = {
    "too_many_build_nodes": f"more than {FAST_MAX_BUILD_NODES} build nodes",
    "too_many_nodes": f"more than {FAST_MAX_NODES} nodes in all",
    "verify_nodes": "not exactly one verify node",
    "verify_full_suite": "a verify node whose prompt names a full suite",
    "verify_identity": "a verify node pinned to an identity",
    "verify_local": "a local verify node",
    "baseline_node": "a baseline node",
    "owner_node": "a node with a coding owner",
}
# A batch `settle` (`settles`) closes several nodes in one call; parked and escalated stay single-node settles.
BATCH_OUTCOMES: Final = ("accepted", "failed", "blocked")
BATCH_SETTLE_FIELDS: Final = frozenset({"node", "outcome", "reason", "provider_error"})
# ``escalated`` closes the attempt like a provider-error ``retry``: the node is pending again, one category up.
OUTCOMES: Final = ("accepted", "failed", "blocked", "parked", "escalated")
# The difficulty ladder a node climbs when its child stops on a judgement it cannot settle (`settle` escalated); a
# category that is not a key cannot escalate. At most `MAX_ESCALATIONS` rungs per node.
ESCALATION_LADDER: Final = {"quick": "unspecified-low", "unspecified-low": "unspecified-high",
                            "unspecified-high": "ultrabrain"}
MAX_ESCALATIONS: Final = 2
# The ``origin`` kinds of a node added after define: ``repair:<root>`` and ``extend:<round>``.
ADDED_ORIGIN_KINDS: Final = ("repair", "extend")
PROMPT_MARKERS: Final = ("TASK", "DELIVERABLE", "SCOPE", "VERIFY", "STOP WHEN")
# A run this wide whose build nodes mostly sit on one chain is one chain wearing a graph's clothes (`build_chain`).
# Baseline, review and verify nodes are serial by design, so they do not count toward the chain.
SERIAL_GRAPH_NODES: Final = 5
SERIAL_GRAPH_SHARE: Final = 0.8
# Hermes' `subagent_stop` words that say the child did not finish (`delegation_graph._FAILED_STOPS` plus interrupted).
CHILD_FAILURE_STOPS: Final = frozenset({"failed", "error", "timeout", "interrupted"})
# What every view says for a node accepted while its handoff could not be read where the child wrote it.
HANDOFF_NOT_CHECKED: Final = "handoff not checked"
EXTERNAL_OWNERS: Final = ("claude-code", "codex")
# A node owner is a built-in owner or an executor id the operator declared (`user_owner_ids`); the set a node may
# name is passed in per home, never read here. Same grammar as the executor registry.
OWNER_ID: Final = re.compile(r"[a-z][a-z0-9-]{1,31}")
# The line a builder gets for its `review_focus` (native task and external export alike).
REVIEW_FOCUS_PREFIX: Final = "Review focus (what the parent will check when it reads your work): "
# Every native build node with a write scope gets this (OpenAI's Codex guide, read 2026-11-20); an exported unit gets
# the fanout prompt's own `unit.shared_machine` block instead.
SHARED_MACHINE_LINE: Final = ("Other agents share this machine: run only the builds and tests you need at once, and before "
                              "you stop, stop the background jobs you started and remove the temporary files you "
                              "created.")
# What a node with a park left is told about a long wait, after its handoff line (`task_for`), in a session that
# outlives its turn. Hermes ends a subagent's own background processes when the subagent finishes and delivers no
# notice of them to the parent; `process_manage(action="handoff")` moves one to the parent, which then gets its
# completion notice when the process was started with `notify` (the handover moves the owner only), read from Hermes
# a6d60eda2aa, 2026-12-01; the action is absent before 2026-11-11, hence the fallback the line names.
LONG_WAIT_LINE: Final = (
    f"A wait of more than about {LONG_WAIT_MINUTES} minutes on work that runs without you (a CI run, a remote job, a "
    "long background process) is not yours to sit through: nothing wakes a child, so sleeping or polling only holds "
    f"this node open. Do what does not depend on it, then write a line starting `{PARKED_PREFIX}` into the handoff "
    "naming what is still running and the command that checks it, write under it what is left to do once it "
    "finishes, and stop. Leave that one job running whatever else you are told to stop: a background process you "
    "started yourself ends with you unless you first hand it to the parent (`process_manage` action=handoff; the "
    "parent hears of its end only if it was started with notify=true), and where that is refused the "
    f"`{PARKED_PREFIX}` line says how to start it again. The parent waits for it, and this node goes out again to "
    "finish from that line.")
# What a node that has parked `MAX_PARKS` times is told instead: another park would be refused.
NO_PARK_LEFT_LINE: Final = (
    f"This node has handed a wait back {MAX_PARKS} times and cannot again: finish it in this attempt, or say plainly "
    "that it is blocked and on what.")
# What every node of a run with criteria reads in the run-wide block, before its own prompt (`task_for`).
CRITERIA_HEAD_LINE: Final = (
    "Goal criteria the run's verify node checks at the end. Where your part touches one, make it hold, and name in "
    "your handoff any you could not check. They do not widen your SCOPE.")
# What a call with sibling tasks says: `task_for` puts the run-wide block first, but OMH starts nothing itself, so it
# does not stagger the start of tasks in one call (fanout does: `CACHE_WARM_SPAWN_STAGGER_SECONDS`).
SAME_LAYER_NOTE: Final = ("These tasks start with the same run-wide block. OMH does not stagger their start, so "
                          "children that start together may each write that block to the provider prompt cache.")
NODE_FIELDS: Final = frozenset({"id", "label", "category", "prompt", "depends_on", "write_scope", "role", "owner",
                                "local", "read_only", "identity", "review_focus", "forbidden", "stop"})
# A node's contract version (#3309). A node that declares `forbidden` or `stop` stores `contract: 2`; one that declares
# neither stores no key and reads as contract 1, exactly as every node defined before the fields existed.
NODE_CONTRACT_VERSION: Final = 2
MAX_CONTRACT_LINES: Final = 8
MAX_CONTRACT_LINE_CHARS: Final = 200
# The lines a child gets for its contract, right after its prompt (native task and external export alike).
FORBIDDEN_PREFIX: Final = "Do not (your contract forbids it; if the task needs it, stop and say so): "
STOP_PREFIX: Final = "Stop and report instead of continuing when: "
# Named node lifecycle stages (#3309), mapped from derived state and stamped on attempts at dispatch/settle.
LIFECYCLE_STAGES: Final = ("defined", "dispatched", "running", "terminal", "settled")
# Tools that count as executing a check for a verify node when `tool_call_history` is reported (#3309).
VERIFY_TOOLS: Final = frozenset({"terminal", "execute_code", "process", "omh_browser"})
_HANDOFF_REF: Final = re.compile(r"\{\{handoff(?::([a-z0-9][a-z0-9-]{0,31}))?\}\}")
_TYPED_HANDOFF_PATH: Final = re.compile(
    r"(?:[~/][^\s`'\"),;<>]*|\.{1,2}/[^\s`'\"),;<>]*)?(?:runtime/dag/|\.omh/dag/)[^\s`'\"),;<>]+\.md"
)
# What a node is for, as the parent declares it (``build`` when it names none). A ``build`` node with a write scope is a
# producer; baseline, verify and review nodes stay native whoever builds, and only a ``verify`` node verifies the goal.
ROLES: Final = ("build", "baseline", "verify", "review")
DEFAULT_ROLE: Final = "build"
# A run's goal verdict (`goal_verdict`), apart from its state: a ``done`` run may be ``unverified``.
VERDICTS: Final = ("verified", "unverified", "inconclusive", "verify_failed")
# What a goal verdict is (`goal_verdict`), carried wherever the verdict leaves the tool's own payload.
VERDICT_CLAIM_BOUNDARY: Final = (
    "A goal verdict derived from the dag run record: the outcomes the parent settled, Hermes' child status and the "
    "handoff reads. Not observed verification, CI or review evidence."
)
DAG_CLAIM_BOUNDARY: Final = (
    "The plan a parent agent declared for a dag-ulw run and the outcomes it settled. A settled outcome is the "
    "parent's judgement; a child's status is Hermes' report. Not execution, verification, review, CI or merge "
    "evidence."
)

_ID: Final = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_BASELINE_WORD: Final = re.compile(r"(?<![a-z])baseline(?![a-z])")
_VERIFY_WORDS: Final = re.compile(r"(?<![a-z])(verif|audit|validat|qa(?![a-z]))")
_REVIEW_WORDS: Final = re.compile(r"(?<![a-z])review")
# Read only for a new node's guess (``role_guess``), not for a node stored before nodes carried a role (`node_role`).
_DOUBLE_CHECK: Final = re.compile(r"(?<![a-z])double[- ]check")
# A write scope entry with one of these suffixes is docs, not code (`writes_code`).
DOC_SUFFIXES: Final = frozenset({".md", ".markdown", ".rst", ".adoc", ".txt"})
# A write scope entry named exactly one of these (casefolded, no suffix) is docs, not code (`writes_code`).
DOC_NAMES: Final = frozenset({"readme", "changelog", "license", "notice", "authors", "contributing", "copying"})
# `CRITERION <id> #<token>: met|unmet|unobserved` at a line's start (after spaces, list bullets or backticks), then
# the rest (`criterion_statuses`): nothing, or a separator and the evidence. The token is the attempt's own.
_CRITERION_LINE: Final = re.compile(
    r"[ \t*`-]*CRITERION[ \t]+([A-Za-z0-9][A-Za-z0-9-]{0,31})[ \t]+#([A-Za-z0-9]{1,16})[ \t]*:[ \t]*"
    r"(?i:(met|unmet|unobserved))(.*)")
_CRITERION_EVIDENCE: Final = re.compile("[ \t]*[-:\u2013\u2014](.*)")
# The random token a verify node's attempt in a run with criteria carries (`hand_out`), in hex digits.
ATTEMPT_TOKEN_BYTES: Final = 3
# Of a verify node's handoff head only the last lines naming the marker are read, each cut at a byte count, the same
# way on this host and in a Docker or SSH terminal (`criterion_lines`, `dag_tool.backend_criterion_lines`).
CRITERION_LINE_BYTES: Final = 400
CRITERION_LINES_KEPT: Final = 64
# The unread reason for a handoff that is on this host but cannot be opened (`dag_tool.read_handoff_criteria`).
HANDOFF_UNREADABLE: Final = "handoff_unreadable"
# The unread reason for a handoff on this host that still has a `PARKED_PREFIX` line (`dag_tool.read_handoff`): the
# file is there and read, and `settle` refuses ``accepted`` for it.
HANDOFF_PARKED: Final = "handoff_parked"
_MARKER_PATTERNS: Final = {
    marker: re.compile(r"(?<![A-Za-z])" + r"\s+".join(marker.split()) + r"\s*:", re.IGNORECASE)
    for marker in PROMPT_MARKERS
}

# A node a re-run took over from an earlier run's accepted node (`carry_forward`): not an outcome settle takes.
CARRIED: Final = "carried"
# The base revision `carry_forward` matches runs on, as the parent passes it (a commit sha, a tag, a branch@sha).
_BASE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@-]{0,63}$")

# Node states the derivation produces.
SATISFIED: Final = frozenset({"accepted", "repaired", CARRIED})
OPEN: Final = frozenset({"handed_out", "running", "returned"})
LIVE: Final = OPEN | {"parked"}
# A node whose child the person stopped (`stopped_by_person`), and the internal outcome `resume` closes its attempt
# with. Not `OPEN`: nothing settles it. Not a failure: no repair answers it. It waits for the person's resume.
STOPPED: Final = "interrupted"
STOPPED_REASON: Final = "stopped by the person; runs again once they resume"
# The run state while the person holds it (``paused_at``): not finished, and nothing is handed out.
PAUSED: Final = "paused"
# The subagent ids one attempt's ``stop_asked`` and ``not_children`` keep, newest last.
MAX_STOP_TARGETS: Final = 8
MAX_SUBAGENT_ID_CHARS: Final = 120
# How the person resumes, as every surface that names a pause says it: the one control there is.
RESUME_HOW: Final = "r on the run row in the OMH TUI"
# The outcomes that close an attempt and leave its node to go out again as a new one.
_REOPENING: Final = ("retry", "escalated", STOPPED)


@dataclass(frozen=True)
class Limits:
    """When `ready` offers again a node no child took, when an open node counts as stuck (``0``: never), and how many
    times a node whose child a restart ended is offered again. Defaults are the constants; a profile changes them."""

    stale_after_s: float = HANDOUT_STALE_SECONDS
    stuck_after_s: float = STUCK_AFTER_SECONDS
    max_lost_reoffers: int = MAX_LOST_REOFFERS
    schedule: str = "off"
    native_handouts: int | None = None
    verify_handouts: int = 0
    invalid_native_budget: bool = False


DEFAULT_LIMITS: Final = Limits()


class DagRefusal(Exception):
    def __init__(self, reason: str, say: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.say = say


# ── paths and the record ─────────────────────────────────────────────────


def session_dir(omh_home: Path, session_id: str) -> Path:
    return Path(omh_home) / "runtime" / DAG_DIRNAME / ledger_key(session_id)


def record_path(omh_home: Path, session_id: str, run: str) -> Path:
    return session_dir(omh_home, session_id) / f"{run}.json"


def handoff_path(omh_home: Path, session_id: str, run: str, node: str) -> Path:
    """Where a node's child writes its report and its dependents read it, on this host."""
    return session_dir(omh_home, session_id) / run / f"{node}.md"


def node_handoff(record: Mapping[str, Any], omh_home: Path, node: str) -> str:
    """Where a node's child writes its report and its dependents read it.

    Under the run's pinned ``handoff_root`` inside its Docker or SSH terminal
    (`dag_tool.backend_root`, the terminal user's own home) when it has one,
    else on this host (`handoff_path`).
    """
    root = record.get("handoff_root")
    if isinstance(root, str) and root:
        return posixpath.join(root, ledger_key(str(record["session_id"])), str(record["run"]), f"{node}.md")
    return str(handoff_path(omh_home, str(record["session_id"]), str(record["run"]), node))


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and abs(number) != float("inf") else None


def read_run(path: Path) -> dict[str, Any] | None:
    """One stored run, or None when it is missing, too large, or not a run this module wrote."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_RECORD_BYTES:
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not _record_shape_ok(raw):
        return None
    # A run defined before a category rename stores the old name (`review` before the 2026-12-10 split); it reads as
    # the category the name became, so the run keeps going across the update.
    for node in raw["nodes"]:
        node["category"] = MIXTURE_CATEGORY_ALIASES.get(node["category"], node["category"])
    return raw


def _record_shape_ok(raw: object) -> bool:
    if not isinstance(raw, dict) or raw.get("schema_version") != DAG_SCHEMA_VERSION:
        return False
    if not isinstance(raw.get("run"), str) or not _ID.fullmatch(raw["run"]):
        return False
    nodes = raw.get("nodes")
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= MAX_NODES:
        return False
    ids = [node.get("id") for node in nodes if isinstance(node, dict)]
    if len(ids) != len(nodes) or len(set(ids)) != len(ids) or not all(isinstance(i, str) and _ID.fullmatch(i) for i in ids):
        return False
    # The fast mark `define` decided once (`fast_ineligible`); a run defined without it has no key.
    if "fast" in raw and not isinstance(raw["fast"], bool):
        return False
    if "max_repair_cycles" in raw and (
        isinstance(raw["max_repair_cycles"], bool)
        or not isinstance(raw["max_repair_cycles"], int)
        or not MAX_REPAIR_CYCLES <= raw["max_repair_cycles"] <= MAX_REPAIR_CYCLES_LIMIT
    ):
        return False
    if "native_budget" in raw:
        budget = raw["native_budget"]
        if (not isinstance(budget, dict)
                or any(type(budget.get(k)) is not int for k in ("limit", "verify_reserve"))
                or not 0 <= budget["verify_reserve"] <= budget["limit"]):
            return False
    if "kanban_dispatch" in raw and not (
        isinstance(raw["kanban_dispatch"], str) and re.fullmatch(r"[0-9a-f]{64}", raw["kanban_dispatch"])
    ):
        return False
    # The person's pause (`pause`); a run never paused, or resumed since, has no key.
    if "paused_at" in raw and _number(raw["paused_at"]) is None:
        return False
    # The coding owners the defining request named (`dag_tool._define`); only `define` writes them.
    owners = raw.get("owners", [])
    # Built-in owners always; a configured id only as a snapshot taken at define/extend (`registered_owners`).
    snapshot = raw.get("registered_owners", [])
    if not isinstance(snapshot, list) or not all(isinstance(owner, str) and OWNER_ID.fullmatch(owner) for owner in snapshot):
        return False
    admitted = {*EXTERNAL_OWNERS, *snapshot}
    if not isinstance(owners, list) or not all(isinstance(owner, str) and owner in admitted for owner in owners):
        return False
    default_owner = raw.get("default_build_owner")
    if default_owner is not None and (not isinstance(default_owner, str) or default_owner not in admitted):
        return False
    # The goal criteria (`_validated_criteria`); a run defined without them has no key.
    criteria = raw.get("criteria", [])
    if not isinstance(criteria, list) or not all(
            isinstance(item, dict) and isinstance(item.get("id"), str) and _ID.fullmatch(item["id"])
            and isinstance(item.get("text"), str)
            and ("check" not in item or (isinstance(item["check"], str) and bool(item["check"].strip())))
            and ("control" not in item or behavior_evidence.valid_pair(item.get("check"), item["control"]))
            for item in criteria):
        return False
    if len({item["id"] for item in criteria}) != len(criteria):
        return False
    known = set(ids)
    for node in nodes:
        if not isinstance(node.get("depends_on"), list) or not set(node["depends_on"]) <= known:
            return False
        if not isinstance(node.get("attempts"), list) or not all(isinstance(item, dict) for item in node["attempts"]):
            return False
        if "native_budget" in raw and any(
            type(item.get("native_handouts", 0)) is not int or item.get("native_handouts", 0) < 0
            for item in node["attempts"]
        ):
            return False
        if any("stage" in item and item["stage"] not in LIFECYCLE_STAGES for item in node["attempts"]):
            return False
        if not isinstance(node.get("prompt"), str) or (
                node.get("category") not in CATEGORIES and node.get("category") not in MIXTURE_CATEGORY_ALIASES):
            return False
        if "role" in node and node["role"] not in ROLES:
            return False
        if "owner" in node and (node["owner"] not in admitted or not is_coding(node)):
            return False
        if "contract" in node and node["contract"] != NODE_CONTRACT_VERSION:
            # A contract this OMH does not know (a newer one) is not read as an older one.
            return False
        for key in ("forbidden", "stop"):
            if key in node and (not isinstance(node[key], list) or not all(isinstance(i, str) for i in node[key])):
                return False
        if "strategy" in node and (not isinstance(node["strategy"], str) or len(node["strategy"]) > MAX_STRATEGY_CHARS):
            return False
        if "strategy_fingerprint" in node and (
            not isinstance(node["strategy_fingerprint"], str) or not node["strategy_fingerprint"]
        ):
            return False
    if dag_core.layers(ids, {node["id"]: node["depends_on"] for node in nodes}) is None:
        return False
    repairs = raw.get("repairs")
    extends = raw.get("extends", [])
    continuations = raw.get("continuations", [])
    return isinstance(repairs, dict) and all(
        isinstance(groups, list) and all(isinstance(group, list) and set(group) <= known for group in groups)
        for groups in repairs.values()
    ) and isinstance(extends, list) and all(
        isinstance(group, list) and set(group) <= known for group in extends
    ) and isinstance(continuations, list) and len(continuations) <= MAX_STOPPED_CONTINUATIONS and all(
        isinstance(group, list) and bool(group) and all(isinstance(key, str) and key in known for key in group)
        for group in continuations
    )


def write_run(path: Path, record: dict[str, Any]) -> None:
    data = json.dumps(record, sort_keys=True).encode("utf-8") + b"\n"
    if len(data) > MAX_RECORD_BYTES:
        dag_workspace.make_room(record, len(data) - MAX_RECORD_BYTES)
        data = json.dumps(record, sort_keys=True).encode("utf-8") + b"\n"
    if len(data) > MAX_RECORD_BYTES:
        raise DagRefusal("record_too_large", "This run's plan is too large to keep; use fewer or shorter nodes.")
    if path.is_symlink():
        raise DagRefusal("record_unwritable", "The run's record is a link, so OMH will not write through it.")
    temporary = path.with_name(f".{path.name}.{os.getpid()}-{secrets.token_hex(6)}.tmp")
    try:
        # Created 0600: the record holds the node prompts, so it is never readable to others, not even briefly.
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        # Windows denies the replace while another settle or ready transiently has the record open (WinError 5/32):
        # the store's one jittered backoff, as every other OMH store replaces. Without it, two runs of one
        # conversation settling at once on Windows answered `dag_store_unavailable`.
        _with_windows_retry(lambda: os.replace(temporary, path))
    finally:
        if temporary.exists() and not temporary.is_symlink():
            temporary.unlink()


def locked(path: Path) -> AbstractContextManager[str]:
    """The run record's own lock, held for one read-modify-write."""
    return _awareness_delivery_lock(path, timeout_seconds=LOCK_SECONDS)


@contextmanager
def admission_lock(directory: Path) -> Iterator[ExitStack]:
    """Take the session lock before any run locks when adding a record to this directory."""
    with ExitStack() as locks:
        if directory.is_symlink() or locks.enter_context(locked(directory / "admission")) == LOCK_MECHANISM_NONE:
            raise DagRefusal("dag_store_unavailable", "OMH could not lock this session's dag runs.")
        yield locks


def session_runs(omh_home: Path, session_id: str) -> list[tuple[dict[str, Any], Path]]:
    """Every readable run stored under one session, newest change first."""
    return _newest_first(_runs_in(session_dir(omh_home, session_id)))


def every_run(omh_home: Path) -> list[tuple[dict[str, Any], Path]]:
    """Every readable run of this OMH home, any session, newest change first."""
    return _newest_first(_home_runs(omh_home))


def _newest_first(runs: Iterable[tuple[dict[str, Any] | None, Path]]) -> list[tuple[dict[str, Any], Path]]:
    return sorted(((record, path) for record, path in runs if record is not None),
                  key=lambda item: _number(item[0].get("updated_at")) or 0.0, reverse=True)


def _home_runs(omh_home: Path) -> Iterator[tuple[dict[str, Any] | None, Path]]:
    """Stream the records. A missing match just reruns work, but a missed reader could lose its evidence."""
    root = Path(omh_home) / "runtime" / DAG_DIRNAME
    try:
        with os.scandir(root) as folders:
            for entry in folders:
                if entry.is_dir(follow_symlinks=False):
                    yield from _runs_in(Path(entry.path))
    except OSError:
        yield None, root


def _runs_in(directory: Path) -> Iterator[tuple[dict[str, Any] | None, Path]]:
    """Keep an unreadable file or directory visible to retention. Ordinary listings skip it."""
    try:
        paths = [path for path in directory.iterdir()
                 if path.suffix == ".json" and not path.name.startswith(".") and not path.is_symlink()]
    except OSError:
        yield None, directory
        return
    for path in paths:
        try:
            record = read_run(path)
        except (KeyError, TypeError):
            record = None  # A malformed node id or dependency can fail the shape checks.
        yield record, path


FINISHED_STATES: Final = frozenset({"done", "cancelled", "stopped"})


def _carried_paths(record: Mapping[str, Any]) -> Iterator[str]:
    for item in record["nodes"]:
        last = (item.get("attempts") or [None])[-1]
        if isinstance(last, Mapping) and last.get("outcome") == CARRIED and isinstance(last.get("carried_from"), Mapping):
            handoff = last["carried_from"].get("handoff")
            if isinstance(handoff, str) and handoff:
                yield handoff.replace("\\", "/")


@dataclass
class CarryHistory:
    """Matches for a new run and sources that still have readers in this home."""

    earlier: list[tuple[dict[str, Any], Path]]
    referenced: set[str]
    complete: bool = True


def carry_history(omh_home: Path, locks: ExitStack, base: str | None, *, retiring_in: str = "") -> CarryHistory:
    """Keep the home lock through publication and retirement. ``retiring_in`` is the source session's directory name."""
    root = Path(omh_home) / "runtime" / DAG_DIRNAME
    if root.is_symlink() or locks.enter_context(locked(root / "carry")) == LOCK_MECHANISM_NONE:
        raise DagRefusal("dag_store_unavailable", "OMH could not lock this home's carried handoffs.")
    history = CarryHistory([], set())
    for record, path in _home_runs(omh_home):
        if record is None:
            history.complete = False
            continue
        if base is not None and record.get("carry_base") == base:
            history.earlier.append((record, path))
        if retiring_in and record.get("cancelled_at") is None:
            # A finished reader may extend. Run ids repeat across sessions and a home can have path aliases.
            for handoff in _carried_paths(record):
                folder = Path(handoff).parent
                if folder.parent.name == retiring_in:
                    history.referenced.add(folder.name)
    history.earlier = _newest_first(history.earlier)
    return history


def make_room(omh_home: Path, session_id: str, children: Sequence[Mapping[str, Any]], now: float,
              locks: ExitStack, base: str | None = None) -> tuple[list[Path], CarryHistory | None]:
    """Reserve the oldest eligible runs and return the locked history if we had to check for readers."""
    runs = session_runs(omh_home, session_id)  # newest first
    needed = len(runs) - MAX_RUNS_PER_SESSION + 1
    retiring: list[Path] = []
    history = None
    # Visit each candidate at most once. An extend can reopen it while we wait for its lock.
    for record, path in reversed(runs):
        if needed <= 0:
            break
        if run_state(record, derive(record, children, now)) not in FINISHED_STATES:
            continue
        if record.get("carry_base"):
            if history is None:
                history = carry_history(omh_home, locks, base, retiring_in=path.parent.name)
            if not history.complete or path.stem in history.referenced:
                continue
        locks.enter_context(locked(path))
        current = read_run(path)
        if current is None or current["run"] != path.stem or current.get("session_id") != session_id:
            raise DagRefusal("dag_store_unreadable", "OMH could not verify the stored run. Check it before retrying.")
        if current != record:
            continue
        retiring.append(path)
        needed -= 1
    if needed > 0:
        if history is not None and not history.complete:
            raise DagRefusal("dag_store_unreadable", "OMH could not check which earlier reports are still in use.")
        if history is not None and history.referenced:
            raise DagRefusal(
                "too_many_runs", "This conversation is full. Other runs still use earlier reports. "
                "Cancel a run that no longer needs those reports or make room by finishing another run.")
        raise DagRefusal(
            "too_many_runs", "This conversation already keeps the most dag runs it can; cancel one that is not needed.")
    return retiring, history


def publish_run(path: Path, record: dict[str, Any], retiring: Sequence[Path]) -> None:
    """Save the new run before removing any history, with all affected records still locked."""
    write_run(path, record)
    for index, old in enumerate(retiring):
        try:
            _with_windows_retry(old.unlink)
        except OSError:
            # Before the first removal we can still withdraw our own run. No work has been handed out.
            if index == 0 and read_run(path) == record:
                _with_windows_retry(path.unlink)
            raise
        folder = old.with_suffix("")
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder)


# ── validation ───────────────────────────────────────────────────────────


def _plain(value: object, limit: int, reason: str, say: str, *, preserve_spaces: bool = False) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit or _CONTROL.search(value):
        raise DagRefusal(reason, say)
    return value.strip() if preserve_spaces else " ".join(value.split())


def valid_id(value: object, reason: str, say: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise DagRefusal(reason, say)
    return value


def _validated_node(raw: object, owners: Collection[str] = EXTERNAL_OWNERS) -> dict[str, Any]:
    if not isinstance(raw, Mapping) or set(raw) - NODE_FIELDS:
        raise DagRefusal("invalid_node",
                         "Each node takes only id, label, category, prompt, depends_on, write_scope, role, owner, "
                         "local, read_only, identity, review_focus, forbidden and stop.")
    node_id = valid_id(raw.get("id"), "invalid_node_id", "Each node needs a short lowercase id (a-z, 0-9, -).")
    label = _plain(raw.get("label"), MAX_LABEL_CHARS, "invalid_label", f"Node {node_id} needs a short label.")
    # Either lane's reader also takes a marker that opens a goal (one handed out before an update), so a label holding
    # either marker could bind a child to another node or team part.
    if "[dag:" in label or "[omh-team:" in label:
        raise DagRefusal("invalid_label",
                         f"Node {node_id}: a label cannot hold a [dag:...] or [omh-team:...] marker; OMH adds its own.")
    category = raw.get("category")
    # `review` (before the 2026-12-10 split) is review-deep.
    category = MIXTURE_CATEGORY_ALIASES.get(category, category) if isinstance(category, str) else category
    if category not in CATEGORIES:
        raise DagRefusal("invalid_category", f"Node {node_id} needs a category: {', '.join(CATEGORIES)}.")
    prompt = raw.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS or "\x00" in prompt:
        raise DagRefusal("invalid_prompt",
                         f"Node {node_id} needs a prompt of at most {MAX_PROMPT_CHARS} characters.")
    depends_on = raw.get("depends_on", [])
    if not isinstance(depends_on, list) or not all(isinstance(item, str) for item in depends_on):
        raise DagRefusal("invalid_depends_on", f"Node {node_id}: depends_on lists other nodes by id.")
    scope = raw.get("write_scope", [])
    if (not isinstance(scope, list) or len(scope) > MAX_SCOPE_ENTRIES
            or not all(isinstance(item, str) and item.strip() and len(item) <= MAX_SCOPE_CHARS
                       and not _CONTROL.search(item) for item in scope)):
        raise DagRefusal("invalid_write_scope",
                         f"Node {node_id}: write_scope lists at most {MAX_SCOPE_ENTRIES} paths it may change.")
    role = raw.get("role", DEFAULT_ROLE)
    if role not in ROLES:
        raise DagRefusal("invalid_role", f"Node {node_id}: role is one of {', '.join(ROLES)}.")
    identity = raw.get("identity")
    if "identity" in raw:
        if (not isinstance(identity, str) or ":" not in identity
                or not IDENTITY_REFERENCE_RE.fullmatch(identity.strip())):
            raise DagRefusal("invalid_identity",
                             f"Node {node_id}: identity is a qualified builtin:<name> or custom:<name> reference.")
    focus = _review_focus(raw.get("review_focus"), node_id)
    validated = {
        "id": node_id,
        "label": label,
        "category": category,
        "prompt": prompt.strip(),
        "depends_on": sorted(set(depends_on)),
        "write_scope": sorted({item.strip() for item in scope}),
        "role": role,
        "repairs": "",
        "cycle": 0,
        "origin": "define",
        "found_by": "",
        "attempts": [],
    }
    if "identity" in raw:
        validated["identity"] = identity.strip()
    if focus:
        # Stored only when given, so a node without one keeps the digest it had before the field existed.
        validated["review_focus"] = focus
    contract = False
    for key in ("forbidden", "stop"):
        lines = _contract_lines(raw.get(key), node_id, key)
        if lines:
            # Stored only when given, like `review_focus`, so an old node keeps its digest and its contract 1.
            validated[key] = lines
            contract = True
    if contract:
        validated["contract"] = NODE_CONTRACT_VERSION
    guess = guessed_role(validated) if "role" not in raw else DEFAULT_ROLE
    if guess == DEFAULT_ROLE and "role" not in raw and _DOUBLE_CHECK.search(label.casefold()):
        guess = "verify"
    if guess != DEFAULT_ROLE:
        # The node runs as a build node and stays a producer; the lint names the role its label reads like, and the
        # guess keeps it native (`is_coding`). Not in the digest (`NODE_FIELDS`).
        validated["role_guess"] = guess
    if "owner" in raw:
        if raw["owner"] not in owners or not is_coding(validated):
            raise DagRefusal("invalid_owner",
                             f"Node {node_id}: owner is a built-in owner or a configured executor id, "
                             "and only a coding node may name one.")
        validated["owner"] = raw["owner"]
    if "local" in raw:
        # A node whose material must not leave the machine: only a local model_map option runs it (`local_options`).
        # An external coding CLI calls its own cloud model, so a local node never names one. Stored only when true,
        # so a node sent with `local: false` keeps the digest it had before the field existed.
        if not isinstance(raw["local"], bool):
            raise DagRefusal("invalid_local", f"Node {node_id}: local is true or false.")
        if raw["local"] and "owner" in validated:
            raise DagRefusal("invalid_local",
                             f"Node {node_id}: a local node runs only on a local model, so it cannot name an owner.")
        if raw["local"]:
            validated["local"] = True
    if "read_only" in raw:
        # A node whose child changes no file in the workspace but its handoff (`dag_scope_guard`). Stored only when
        # true, so a node sent with `read_only: false` keeps the digest it had before the field existed.
        if not isinstance(raw["read_only"], bool):
            raise DagRefusal("invalid_read_only", f"Node {node_id}: read_only is true or false.")
        if raw["read_only"] and validated["write_scope"]:
            raise DagRefusal("read_only_with_write_scope",
                             f"Node {node_id}: a read_only node writes no file, so it cannot declare a write_scope; "
                             "drop one of the two.")
        if raw["read_only"]:
            validated["read_only"] = True
    return validated


def _contract_lines(value: object, node_id: str, key: str) -> list[str]:
    """A node's `forbidden` or `stop` list as one-line entries: absent (``[]``) when left out, null or empty. Refused
    when it is not a list of plain lines, holds more than `MAX_CONTRACT_LINES`, or an entry runs past
    `MAX_CONTRACT_LINE_CHARS`."""
    if value is None or value == []:
        return []
    say = (f"Node {node_id}: {key} lists at most {MAX_CONTRACT_LINES} plain lines of at most "
           f"{MAX_CONTRACT_LINE_CHARS} characters ({'what the child must not do' if key == 'forbidden' else 'when it stops and reports'}); "
           "leave it out when there is none.")
    if not isinstance(value, list) or len(value) > MAX_CONTRACT_LINES:
        raise DagRefusal(f"invalid_{key}", say)
    lines: list[str] = []
    for item in value:
        if not isinstance(item, str) or _CONTROL.search(item):
            raise DagRefusal(f"invalid_{key}", say)
        text = " ".join(item.split())
        if not text or len(text) > MAX_CONTRACT_LINE_CHARS:
            raise DagRefusal(f"invalid_{key}", say)
        if text not in lines:
            lines.append(text)
    return lines


def contract_lines(node: Mapping[str, Any]) -> list[str]:
    """What a child is told of its node's contract, after its prompt: the forbidden list, then the stop list."""
    lines: list[str] = []
    forbidden = node.get("forbidden")
    if isinstance(forbidden, list) and forbidden:
        lines.append(FORBIDDEN_PREFIX + "; ".join(str(item) for item in forbidden))
    stops = node.get("stop")
    if isinstance(stops, list) and stops:
        lines.append(STOP_PREFIX + "; ".join(str(item) for item in stops))
    return lines


def child_exit(child: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """How Hermes said the node's child ended (`exit_reason`, `truncated`, `schema_valid`), or None when not known."""
    if not isinstance(child, Mapping):
        return None
    value = child.get("exit")
    return dict(value) if isinstance(value, Mapping) and value else None


def child_tools(child: Mapping[str, Any] | None) -> dict[str, int] | None:
    """Metadata-only tool call counts from `subagent_stop`'s `tool_call_history`, or None when not reported."""
    if not isinstance(child, Mapping):
        return None
    stop = child.get("stop")
    if not isinstance(stop, Mapping):
        return None
    tools = stop.get("tools")
    if not isinstance(tools, Mapping) or not tools:
        return None
    return {str(k): int(v) for k, v in tools.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v > 0} or None


def verify_ran(tools: Mapping[str, int]) -> bool:
    """Whether a verify child's observed tool calls include an execution/check tool (#3309)."""
    return any(name in VERIFY_TOOLS or name.startswith("browser_") for name in tools)


def lifecycle_stage(state: str) -> str:
    """Map a derived node state to one of the five named lifecycle stages (#3309)."""
    if state in ("ready", "waiting", "held"):
        return "defined"
    if state == "handed_out":
        return "dispatched"
    if state == "running":
        return "running"
    if state in ("returned", STOPPED):
        return "terminal"
    return "settled"


def attempt_stage(attempt: Mapping[str, Any], child: Mapping[str, Any] | None = None) -> str:
    """The named lifecycle stage of one attempt record, including legacy attempts without a stored ``stage`` (#3309)."""
    if attempt.get("outcome"):
        return "settled"
    if isinstance(child, Mapping) and not child.get("lost"):
        if isinstance(child.get("stop"), Mapping):
            return "terminal"
        return "running"
    stored = attempt.get("stage")
    if isinstance(stored, str) and stored in LIFECYCLE_STAGES:
        return stored
    return "dispatched"


def expand_handoffs(text: str, record: Mapping[str, Any], node: Mapping[str, Any], omh_home: Path) -> str:
    """Expand ``{{handoff}}`` and ``{{handoff:<node_id>}}`` through `node_handoff` / `read_handoff_path` (#3309).

    Unknown node ids are left untouched so `run_lint` can warn on them without guessing.
    """
    if "{{handoff" not in text:
        return text
    known = {str(item["id"]) for item in record["nodes"]}
    self_id = str(node["id"])

    def _replace(match: re.Match[str]) -> str:
        ref = match.group(1)
        if ref is None:
            return node_handoff(record, omh_home, self_id)
        if ref not in known:
            return match.group(0)
        return read_handoff_path(record, omh_home, ref)

    return _HANDOFF_REF.sub(_replace, text)


def _handoff_lint(record: Mapping[str, Any]) -> list[str]:
    """Advisory warnings for hand-typed handoff paths that disagree with `node_handoff` and unknown placeholders."""
    findings: list[str] = []
    known = {str(item["id"]) for item in record["nodes"]}
    key = ledger_key(str(record["session_id"]))
    run = str(record["run"])
    valid_suffixes = tuple(f"/{key}/{run}/{nid}.md" for nid in known)
    carried_paths = set(_carried_paths(record))
    root = record.get("handoff_root")
    root_prefix = root.replace("\\", "/").rstrip("/") + "/" if isinstance(root, str) and root else ""
    for node in record["nodes"]:
        node_id = str(node["id"])
        prompt = str(node["prompt"])
        seen_refs: set[str] = set()
        for match in _HANDOFF_REF.finditer(prompt):
            ref = match.group(1)
            if ref is not None and ref not in known and ref not in seen_refs:
                seen_refs.add(ref)
                findings.append(f"handoff_ref_unknown:{node_id}:{ref}")
        seen_paths: set[str] = set()
        candidates = [m.group(0) for m in _TYPED_HANDOFF_PATH.finditer(prompt)]
        if root_prefix and root_prefix in prompt:
            for m in re.finditer(re.escape(root_prefix) + r"[^\s`'\"),;<>]+\.md", prompt):
                if m.group(0) not in candidates:
                    candidates.append(m.group(0))
        for raw_path in candidates:
            cleaned = raw_path.rstrip(".,;:)")
            normalized = cleaned.replace("\\", "/")
            if normalized in seen_paths:
                continue
            seen_paths.add(normalized)
            if normalized in carried_paths or normalized.endswith(valid_suffixes):
                continue
            findings.append(f"handoff_path_mismatch:{node_id}:{cleaned[:120]}")
    return findings


def _review_focus(value: object, node_id: str) -> str:
    """A node's review focus as one line: absent (``""``) when left out, null, empty or spaces only. Refused when it
    is no string, holds a control character, is only line breaks or tabs, or runs past `MAX_REVIEW_FOCUS_CHARS`."""
    if value is None or (isinstance(value, str) and not value.strip(" ")):
        return ""
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text or len(text) > MAX_REVIEW_FOCUS_CHARS or _CONTROL.search(str(value)):
        raise DagRefusal("invalid_review_focus",
                         f"Node {node_id}: review_focus is one line of at most {MAX_REVIEW_FOCUS_CHARS} characters "
                         "saying what you will look for when you read its work; leave it out when there is none.")
    return text


def check_teaching(criterion_id: str) -> str:
    """What a criterion with neither `check` nor `waived` breaks, why it matters, and how to fix it."""
    return (f"Criterion {criterion_id} has no check: no command runs to prove it. It counts as met only on the "
            "child's own CRITERION line; when no such line is read, the run settles inconclusive on it until a check "
            "is added. Fix: give one plain command that passes only when it holds, e.g. "
            f'{{"id": "{criterion_id}", "text": "...", "check": "python -m unittest tests.test_api"}}, or say why no '
            f'command can, e.g. {{"id": "{criterion_id}", "text": "...", "waived": "manual browser check only"}}.')


def _check_lint(record: Mapping[str, Any]) -> list[str]:
    """A declared deviation per criterion with neither `check` nor `waived` (refused instead under strict_checks)."""
    return [f"deviation:check_missing:{item['id']}: {check_teaching(item['id'])}"
            for item in run_criteria(record) if not item.get("check") and not item.get("waived")]


def _validated_criteria(raw: object, taken: Sequence[str] = (), *, strict: bool = False) -> list[dict[str, str]]:
    """The goal criteria as given at define (``taken`` empty) or extend (``taken``: the ids the run already has).

    Each is ``{id, text}``: an id as a node's, and one plain line. New ids
    only; nothing rewrites or removes a criterion, and a run holds at most
    `MAX_CRITERIA` in all.
    """
    if not isinstance(raw, list):
        raise DagRefusal("invalid_criteria",
                         f"criteria lists up to {MAX_CRITERIA} outcomes, each {{id, text}}; leave it out when the goal "
                         "has no separately checkable outcome.")
    if len(taken) + len(raw) > MAX_CRITERIA:
        raise DagRefusal("invalid_criteria",
                         f"A run holds at most {MAX_CRITERIA} criteria in all; merge the outcomes that are checked "
                         "together.")
    criteria: list[dict[str, str]] = []
    seen = set(taken)
    for item in raw:
        if (
            not isinstance(item, Mapping)
            or not CRITERION_FIELDS <= set(item)
            or set(item) - (CRITERION_FIELDS | CRITERION_OPTIONAL_FIELDS)
        ):
            raise DagRefusal("invalid_criteria", "Each criterion takes id, text, and optional check, control or waived.")
        raw_id = item.get("id")
        # Read in lower case (`C1` is `c1`), here and in the handoff lines (`criterion_status`).
        criterion_id = valid_id(raw_id.lower() if isinstance(raw_id, str) else raw_id, "invalid_criteria",
                                "Each criterion needs a short id (a-z, 0-9, -; upper case reads as lower case).")
        if criterion_id in seen:
            raise DagRefusal("invalid_criteria",
                             f"Criterion {criterion_id} is already in the run; give each criterion its own id "
                             "(extend adds new ones only, and nothing rewrites one).")
        seen.add(criterion_id)
        text = item.get("text")
        if isinstance(text, str) and "\n" in text:
            text = None
        cleaned: dict[str, str] = {"id": criterion_id, "text": _plain(
            text, MAX_CRITERION_CHARS, "invalid_criteria",
            f"Criterion {criterion_id}: text is one plain line of at most {MAX_CRITERION_CHARS} characters.")}
        if "check" in item and item["check"] is not None:
            raw_check = item["check"]
            if isinstance(raw_check, str) and ("\n" in raw_check or _CRITERION_CHECK_SHELL_META.search(raw_check)):
                raw_check = None
            cleaned["check"] = _plain(
                raw_check, MAX_CRITERION_CHECK_CHARS, "invalid_criteria",
                f"Criterion {criterion_id}: check is one plain command or check identity without shell "
                f"metacharacters, at most {MAX_CRITERION_CHECK_CHARS} characters.", preserve_spaces=True)
        elif item.get("waived") is None and not strict:
            pass  # taught by `_check_lint` and recorded as a declared deviation, not refused
        elif item.get("waived") is None:
            raise DagRefusal("check_required", check_teaching(criterion_id) + " (strict_checks is on.)")
        else:
            waived = item.get("waived")
            if not isinstance(waived, str) or not waived.strip():
                raise DagRefusal("invalid_criteria",
                                 f"Criterion {criterion_id}: waived is one short line saying why no command can "
                                 "check it; leave it out to keep the criterion unchecked.")
            cleaned["waived"] = _plain(waived, MAX_REASON_CHARS, "invalid_criteria",
                                       f"Criterion {criterion_id}: waived is one short line.")
        if "control" in item:
            control = item["control"]
            if not behavior_evidence.valid_pair(cleaned.get("check"), control) or len(control) > MAX_CRITERION_CHECK_CHARS:
                raise DagRefusal("invalid_criteria",
                                 "Behavior criteria need distinct check and control methods in one class, each "
                                 "python3 -m unittest -v test_module.Case.test_name.")
            cleaned["control"] = control
        criteria.append(cleaned)
    return criteria


def run_criteria(record: Mapping[str, Any]) -> list[dict[str, str]]:
    """The run's goal criteria, in the order given; ``[]`` for a run defined without them."""
    return list(record.get("criteria") or [])


def check_instructions(record: Mapping[str, Any]) -> list[str]:
    """Shared by the verify child's brief and the parent's own verify turn."""
    return [
        f"Check {item['id']} ({item['check']}): " + (
            "report unobserved on this remote backend." if record.get("backend") else
            (f'use omh_gather_evidence with commands [{item["check"]!r}, {item["control"]!r}] and '
             f'behavior={{"phase":"after","ids":["{item["id"]}"]}}. Only reproduced_to_fixed can meet it.')
            if item.get("control") else
            "use omh_gather_evidence with this exact command in the workspace root during this attempt. "
            "A passing receipt on the unchanged tree is required. The handoff line alone cannot meet it.")
        for item in run_criteria(record) if item.get("check")
    ]


def criterion_lines(data: bytes) -> list[str]:
    """The lines of a handoff's head that a criterion can be read from, as every reader takes them.

    The first `MAX_HANDOFF_READ_BYTES` bytes, NUL made SOH, the lines (split
    on ``\\n``) holding ``CRITERION``, each cut at `CRITERION_LINE_BYTES`, the
    last `CRITERION_LINES_KEPT` kept, decoded as UTF-8 with replacement. A
    Docker or SSH terminal runs the same steps in its shell
    (`dag_tool.backend_criterion_lines`), so both sides hand
    `criterion_status` the same lines.
    """
    head = data[:MAX_HANDOFF_READ_BYTES].replace(b"\x00", b"\x01")
    kept = [line[:CRITERION_LINE_BYTES] for line in head.split(b"\n") if b"CRITERION" in line][-CRITERION_LINES_KEPT:]
    return b"\n".join(kept).decode("utf-8", errors="replace").split("\n")


def criterion_status(line: str, ids: Iterable[str], token: str) -> tuple[str, str] | None:
    """``(id, status)`` when ``line`` is a criterion line of the attempt whose token is ``token`` for one of
    ``ids``, else None. An empty ``token`` (an attempt stored without one) matches no line.

    Every reader takes its lines through `criterion_lines` and hands each one
    here, so the host and a Docker or SSH terminal read them the same way.
    A trailing CR and a leading BOM are dropped; a line holding any other
    control or line-separator character is no criterion line. The line opens
    with ``CRITERION <id> #<token>: <status>`` (spaces, ``-``, ``*`` or
    backticks before it are fine), and after the status comes nothing or a
    separator (``-``, ``:``, an en or em dash) and the evidence. ``met``
    needs evidence with a letter or digit in it that is not one ``<...>``
    placeholder; a bare ``unmet`` or ``unobserved`` stands, since it can
    only hold the run back. Anything else after the status (``?``, ``(``,
    ``/``, ``|``, another word) makes it no criterion line.
    """
    line = line.removesuffix("\r").removeprefix("\ufeff")
    if any(char != "\t" and unicodedata.category(char) in ("Cc", "Zl", "Zp") for char in line):
        return None
    match = _CRITERION_LINE.match(line)
    criterion_id = match[1].lower() if match is not None else ""
    if match is None or criterion_id not in ids or not token or match[2].lower() != token:
        return None
    status, rest = match[3].casefold(), match[4]
    if not rest.strip(" \t"):
        return None if status == "met" else (criterion_id, status)
    separated = _CRITERION_EVIDENCE.fullmatch(rest)
    if separated is None:
        return None
    evidence = separated[1].strip()
    if status == "met" and (not any(char.isalnum() for char in evidence)
                            or (evidence.startswith("<") and evidence.endswith(">"))):
        return None
    return criterion_id, status


def criterion_statuses(lines: Iterable[str], ids: Sequence[str], token: str) -> dict[str, str]:
    """Each of ``ids`` as a verify node's handoff marks it for the attempt whose token is ``token``: ``met``,
    ``unmet`` or ``unobserved`` (`criterion_status` reads each line). The last line per id wins, and an id with no
    line, or only lines of another attempt, is ``unobserved``. Only the status word is kept, never the evidence text.
    """
    statuses = dict.fromkeys(ids, "unobserved")
    for line in lines:
        found = criterion_status(line, statuses, token)
        if found is not None:
            statuses[found[0]] = found[1]
    return statuses


def attempt_token(node: Mapping[str, Any]) -> str:
    """The token of the node's latest attempt, the ``#<token>`` its verify child writes on each criterion line;
    ``""`` when it has none (no attempt, or one stored without a token, which counts no line)."""
    attempts = node.get("attempts") or []
    token = attempts[-1].get("token") if attempts and isinstance(attempts[-1], Mapping) else None
    return token if isinstance(token, str) else ""


def wants_token(record: Mapping[str, Any], node: Mapping[str, Any]) -> bool:
    """Whether a new attempt of ``node`` carries a token: a verify node of a run with criteria, and nothing else, so
    a run without criteria keeps the record it always had."""
    return is_verification(node) and bool(run_criteria(record))


def leading_check_role(label: str) -> str:
    """``verify`` or ``review`` when a label's first word is a check word (Verify, Validate, Audit, QA, Review),
    else "". Narrower than `guessed_role`: "Add input validation" or "Fix review comments" names build work."""
    words = str(label).split()
    first = words[0].casefold().rstrip(":,.;-") if words else ""
    if _REVIEW_WORDS.match(first):
        return "review"
    return "verify" if _VERIFY_WORDS.match(first) else ""


def require_named_roles(raw_nodes: Sequence[Mapping[str, Any]]) -> None:
    """Refuse a node sent with no role that writes files and whose label opens with a check word (`role_required`).

    As a build node it would go to an external coding owner and be repaired
    rather than run again: a builder approving itself. The parent says which
    it is. Called on validated nodes, before anything is recorded.
    """
    for raw in raw_nodes:
        guess = "" if "role" in raw or not raw.get("write_scope") else leading_check_role(str(raw["label"]))
        if guess:
            raise DagRefusal("role_required",
                             f"Node {raw['id']} writes files and its label opens like a {guess} node: give it "
                             f"role={guess}, or role=build when it builds.")


def _require_graph(
    nodes: Sequence[Mapping[str, Any]], *, editable: Iterable[str] | None = None, involving: Iterable[str] = (),
    before: Mapping[str, Iterable[str]] | None = None, protected: Collection[str] = (),
    workspace_root: str | None = None,
) -> None:
    """The hard rejects over a whole graph: references, cycles, and write scopes shared without an edge.

    Scopes are compared as paths (`dag_core.shared_scope_pairs` ``as_paths``):
    ``./src/x.py`` is ``src/x.py``, ``src/`` holds it, and ``src/*.py`` matches
    it. One refusal names every overlapping pair in the check, and which node
    wrote which entry, so a directory entry is not refused one pair per round.

    ``editable`` limits the scope check to pairs of those nodes: a repair is
    checked against the nodes that can still run, not against finished ones.
    ``involving`` limits it further to pairs with one of those nodes in them:
    a repair or an extend round is checked against the run's earlier nodes,
    not the run against itself again (two earlier nodes are not the new
    nodes' to change). ``before`` adds orderings the scope check counts as
    edges, {node: nodes ordered before it}: a repair group runs before every
    node that waits on the node it repairs. A continuation can read earlier
    results but cannot claim a ``protected`` write scope, even with an edge.
    """
    ids = [str(node["id"]) for node in nodes]
    if len(set(ids)) != len(ids):
        raise DagRefusal("duplicate_node_id", "Each node id must be unique in the run.")
    known = set(ids)
    parents = {str(node["id"]): list(node["depends_on"]) for node in nodes}
    for node in nodes:
        problem = dag_core.edge_problem(str(node["id"]), node["depends_on"], known)
        if problem is not None and problem[0] == dag_core.UNKNOWN_DEPENDENCY:
            raise DagRefusal("unknown_dependency", f"Node {node['id']} depends on {problem[1]}, which is not in the run.")
        if problem is not None:
            raise DagRefusal("self_dependency", f"Node {node['id']} cannot depend on itself.")
    _placed, stuck = dag_core.layer_of(ids, parents)
    if stuck:
        raise DagRefusal("dependency_cycle", f"These nodes depend on each other in a circle: {', '.join(stuck)}.")
    checked = set(editable) if editable is not None else known
    new = set(involving)
    scopes = {str(node["id"]): node["write_scope"] for node in nodes}
    ordered = {node: [*listed, *(before or {}).get(node, ())] for node, listed in parents.items()}
    # Compare local absolute paths in the same workspace as the write guard.
    # Keep the declared spellings in the digest, handoffs and refusal.
    base = dag_workspace._comparable(workspace_root) if workspace_root else ""

    def path_key(entry: str) -> str:
        relative = dag_workspace.workspace_relative(entry, base)
        return entry if relative is None else relative

    overlaps = [
        f"{first} writes {', '.join(entry for entry in shared if entry in scopes[first])} and "
        f"{second} writes {', '.join(entry for entry in shared if entry in scopes[second])}"
        for first, second, shared, joined in dag_core.shared_scope_pairs(
            list(scopes.items()), ordered, as_paths=True, path_key=path_key)
        if first in checked and second in checked and (not new or first in new or second in new)
        and (not joined or first in protected or second in protected)
    ]
    if overlaps:
        if protected:
            raise DagRefusal(
                "write_scope_overlap",
                f"These scopes overlap: {'; '.join(overlaps[:OVERLAPS_NAMED])}. A continuation and its repairs "
                "must keep earlier scopes separate. Order shared writes within the new group by dependency.",
            )
        raise DagRefusal(
            "write_scope_overlap",
            f"These nodes write overlapping paths with no edge between them: {'; '.join(overlaps[:OVERLAPS_NAMED])}"
            f"{f' and {len(overlaps) - OVERLAPS_NAMED} more pairs' if len(overlaps) > OVERLAPS_NAMED else ''}. "
            "Make one of each pair depend on the other, or split the scope.",
        )


def _scope_root(record: Mapping[str, Any]) -> str | None:
    return None if record.get("backend") else record.get("workspace_root") or os.getcwd()


def require_workspace_scopes(record: Mapping[str, Any]) -> None:
    """Check absolute aliases once the local workspace is known, before any hand-out."""
    if not record.get("backend") and any(os.path.isabs(os.path.expanduser(entry))
            for node in record["nodes"] for entry in node["write_scope"]):
        _require_graph(record["nodes"], workspace_root=_scope_root(record))


def markerless_nodes(nodes: Sequence[Mapping[str, Any]]) -> list[str]:
    """Nodes whose prompt names none of the five markers: a hard reject at define, repair and extend.

    A partial set is a lint finding, not a refusal; a prompt with no marker at
    all gives the child nothing to plan against, so the node is refused.
    """
    return [
        str(node["id"]) for node in nodes
        if not any(pattern.search(str(node["prompt"])) for pattern in _MARKER_PATTERNS.values())
    ]


def require_prompt_markers(nodes: Sequence[Mapping[str, Any]]) -> None:
    missing = markerless_nodes(nodes)
    if missing:
        raise DagRefusal(
            "prompt_markers_missing",
            f"Node{'s' if len(missing) > 1 else ''} {', '.join(missing)}: no prompt names any of "
            f"{', '.join(PROMPT_MARKERS)}; add them (a partial set stays a lint finding).",
        )


def _mentions_full_suite(prompt: str) -> bool:
    """Advisory detection of broad suites, excluding pytest's explicit positional targets."""
    if re.search(r"\b(?:full\s+(?:test\s+)?suite|unittest\s+discover)\b", prompt, re.IGNORECASE):
        return True
    # Commands end at shell separators, line breaks or inline-code fences; prose often adds ', exit 0'.
    for match in re.finditer(r"(?<![\w.-])pytest(?![\w.-])([^\n`;&|,]*)", prompt, re.IGNORECASE):
        try:
            arguments = shlex.split(match[1])
        except ValueError:
            continue  # An unfinished quotation is not enough to infer an unscoped command.
        takes_value = {"-k", "-m", "-c", "-o", "-p", "--override-ini", "--maxfail", "--tb",
                       "--durations", "--durations-min", "--color", "--capture", "--confcutdir",
                       "--rootdir", "--basetemp", "--ignore", "--ignore-glob", "--deselect", "--log-level"}
        skip_value = False
        targeted = False
        for argument in arguments:
            if skip_value:
                skip_value = False
            elif argument in takes_value:
                skip_value = True
            elif not argument.startswith("-"):
                targeted = True
                break
        if not targeted:
            return True
    return False


def lint(nodes: Sequence[Mapping[str, Any]], *, defining: bool = True) -> list[str]:
    """Advisory findings: they never reject a run, and the run records them.

    `no_judgement_node` is define-time only (``defining``): a repair or extend
    round cannot change the category of a node already settled.
    """
    findings: list[str] = []
    for node in nodes:
        missing = [marker for marker in PROMPT_MARKERS if not _MARKER_PATTERNS[marker].search(str(node["prompt"]))]
        if missing:
            findings.append(f"missing_markers:{node['id']}:{','.join(marker.replace(' ', '_') for marker in missing)}")
    if len(nodes) >= SERIAL_GRAPH_NODES:
        builds, chain = build_chain(nodes)
        if builds > 1 and chain >= SERIAL_GRAPH_SHARE * builds:
            findings.append(f"serial_graph:{builds} build nodes, {chain} of them in one chain; most of the build work "
                            "is one chain, so split it into parallel lanes where the work allows, or fold a small step "
                            "that only follows another into the node it follows.")
    findings += [f"role_guess:{node['id']}={node['role_guess']}" for node in nodes if node.get("role_guess")]
    verifiers = [node for node in nodes if is_verification(node)]
    if len(nodes) > 1 and not verifiers:
        findings.append("no_verification_node")
    # A role-less node guessed as review ("Review the diff") counts as the review here, and its guess is named above.
    if (len(nodes) > 1 and not any(node_role(node) == "review" or node.get("role_guess") == "review" for node in nodes)
            and any(node_role(node) == DEFAULT_ROLE and writes_code(node) for node in nodes)):
        findings.append("no_review_node")
    if verifiers:
        parents = {str(node["id"]): node["depends_on"] for node in nodes}
        baselines = {str(node["id"]) for node in nodes if is_baseline(node)}
        for verifier in verifiers:
            preceding = ancestors(str(verifier["id"]), parents)
            if not preceding & baselines and _mentions_full_suite(str(verifier["prompt"])):
                findings.append(f"verify_without_baseline:{verifier['id']}")
        unchecked = verification_misses(nodes, verifiers)
        if unchecked:
            findings.append(f"verification_misses:{','.join(unchecked)}")
    if len(nodes) > 1 and all(node["category"] in DEEP_CATEGORIES for node in nodes):
        findings.append("all_nodes_deep")
    if sum(1 for node in nodes if node["category"] == "ultrabrain") > 1:
        findings.append("ultrabrain_more_than_once")
    if defining and len(nodes) >= JUDGEMENT_GRAPH_NODES and not any(node["category"] in JUDGEMENT_CATEGORIES for node in nodes):
        findings.append("no_judgement_node")
    # Only a declared review: a guessed one (a role-less or stored node) is not asked to move. Verify nodes are left
    # alone: they judge the run goal, which can need a high category.
    findings += [f"review_not_review_category:{node['id']}" for node in nodes
                 if node.get("role") == "review" and node["category"] not in REVIEW_CATEGORIES]
    # A build node that writes code and says nothing about what the parent will check when it reads the work.
    findings += [f"no_review_focus:{node['id']}" for node in nodes
                 if node_role(node) == DEFAULT_ROLE and node["write_scope"] and writes_code(node)
                 and not node.get("review_focus")]
    return findings


def build_chain(nodes: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    """(how many build nodes the graph has, the most of them on one dependency path) for `serial_graph`.

    A path passes through baseline, review and verify nodes without counting them: they are serial by design, so a
    baseline before two builds that run side by side, and a review and a verify after them, is no chain of work.
    """
    ids = [str(node["id"]) for node in nodes]
    parents = {str(node["id"]): list(node["depends_on"]) for node in nodes}
    builds = {str(node["id"]) for node in nodes if node_role(node) == DEFAULT_ROLE}
    placed, _stuck = dag_core.layer_of(ids, parents)
    depth: dict[str, int] = {}
    for node_id in sorted(placed, key=lambda item: (placed[item], item)):
        depth[node_id] = int(node_id in builds) + max((depth[parent] for parent in parents[node_id] if parent in depth),
                                                      default=0)
    return len(builds), max(depth.values(), default=0)


def writes_code(node: Mapping[str, Any]) -> bool:
    """Whether a node's write scope may touch code (`no_review_node`): any entry that is not docs.

    An entry is docs when it ends in a docs suffix (``DOC_SUFFIXES``), sits
    under a ``docs`` directory anywhere in its path, or is named one of ``DOC_NAMES``
    (README, CHANGELOG, LICENSE, ...). Any other directory, glob or file
    counts as code. Advice only, so it errs toward naming the missing review.
    """
    return not all(_is_docs_entry(str(entry)) for entry in node["write_scope"])


def _is_docs_entry(entry: str) -> bool:
    """Docs: a docs suffix or name, or a ``docs`` directory anywhere in the path (``/repo/docs/``, ``../wt/docs/x``).
    An entry ending in ``/`` is all directories, and so is a bare ``docs``; otherwise its last segment is the file, so
    ``src/docs`` is code."""
    segments = [segment for segment in entry.casefold().split("/") if segment not in ("", ".")]
    if not segments:
        return False
    directories = segments if entry.endswith("/") or segments == ["docs"] else segments[:-1]
    return (posixpath.splitext(segments[-1])[1] in DOC_SUFFIXES or "docs" in directories
            or segments[-1] in DOC_NAMES)


def guessed_role(node: Mapping[str, Any]) -> str:
    """The role a node's id and label read like. Never a new node's role: a lint hint (``role_guess``) for a node
    defined without one, and the role of a node stored before nodes carried one (`node_role`)."""
    text = f"{node['id']} {node['label']}".casefold()
    if _BASELINE_WORD.search(text):
        return "baseline"
    if _VERIFY_WORDS.search(text):
        return "verify"
    if _REVIEW_WORDS.search(text):
        return "review"
    return DEFAULT_ROLE


def node_role(node: Mapping[str, Any]) -> str:
    """The node's declared role. A node stored before nodes carried one (a run in flight across the update that added
    the field) reads as its label did then (`guessed_role`); every node define, repair or extend records has one."""
    role = node.get("role")
    return str(role) if role in ROLES else guessed_role(node)


def is_baseline(node: Mapping[str, Any]) -> bool:
    """A baseline captures existing failures before later verification judges the change."""
    return node_role(node) == "baseline"


def is_verification(node: Mapping[str, Any]) -> bool:
    return node_role(node) == "verify"


def is_coding(node: Mapping[str, Any]) -> bool:
    """A node an external coding owner may take: a build node that writes files.

    Baselines, verification and review stay native whoever builds: the builder never approves itself. So does a build
    node defined with no role whose label reads like another role (``role_guess``, as in "Re-verify the fix" or
    "independent verification vs baseline"): it is not refused, since "Add input validation" reads the same way,
    but it never leaves for an external owner. A node the parent named ``build`` carries no guess and goes.
    """
    return bool(node["write_scope"]) and node_role(node) == DEFAULT_ROLE and not node.get("role_guess")


def is_producer(node: Mapping[str, Any]) -> bool:
    """Work a verify node has to follow: any node that writes files and is no verify node (baselines and review
    writers count, as they did before nodes carried a role). Wider than `is_coding`, which only build nodes pass."""
    return bool(node["write_scope"]) and not is_verification(node)


def fast_ineligible(nodes: Sequence[Mapping[str, Any]]) -> list[str]:
    """Why a graph cannot run fast (`fast`), as reason codes in a fixed order; ``[]`` when it can.

    A fast run leaves its verify node to the parent, so the graph must be
    small enough to hold in one turn: at most `FAST_MAX_BUILD_NODES` build
    nodes and `FAST_MAX_NODES` nodes in all, exactly one verify node, and that
    node runs no full suite and names no identity and is not local; no
    baseline node, and no node with an owner. Read once at define and stored
    as ``fast: true``; nothing recomputes it for a run already recorded.
    """
    reasons: list[str] = []
    if sum(1 for node in nodes if node_role(node) == DEFAULT_ROLE) > FAST_MAX_BUILD_NODES:
        reasons.append("too_many_build_nodes")
    if len(nodes) > FAST_MAX_NODES:
        reasons.append("too_many_nodes")
    verifiers = [node for node in nodes if is_verification(node)]
    if len(verifiers) != 1:
        reasons.append("verify_nodes")
    else:
        verifier = verifiers[0]
        if _mentions_full_suite(str(verifier["prompt"])):
            reasons.append("verify_full_suite")
        if verifier.get("identity"):
            reasons.append("verify_identity")
        if verifier.get("local"):
            reasons.append("verify_local")
    if any(is_baseline(node) for node in nodes):
        reasons.append("baseline_node")
    if any(node.get("owner") for node in nodes):
        reasons.append("owner_node")
    return reasons


def fast_say(reasons: Sequence[str]) -> str:
    """What the parent is told when a define asked for `fast` and the graph does not qualify: the reasons, and that
    the run is defined as it always was."""
    words = [FAST_INELIGIBLE_WORDS[str(reason)] for reason in reasons]
    return (f"The run is defined without the fast path: the graph has {'; '.join(words)}. A fast run needs at most "
            f"{FAST_MAX_BUILD_NODES} build nodes and {FAST_MAX_NODES} nodes in all, exactly one verify node that runs "
            "no full suite and is neither pinned to an identity nor local, no baseline node and no node with an "
            "owner. Every node runs on delegate_task as usual.")


def run_lint(record: Mapping[str, Any], *, defining: bool = True) -> list[str]:
    """The run's lint as its record keeps it: `lint`, less what a fast run does not need (`FAST_QUIET_LINT`)."""
    findings = [*lint(record["nodes"], defining=defining), *_handoff_lint(record), *_check_lint(record)]
    if record.get("fast"):
        findings = [finding for finding in findings if finding not in FAST_QUIET_LINT]
    return findings


def parent_nodes(record: Mapping[str, Any]) -> list[str]:
    """The nodes a fast run leaves to the parent: its verify nodes, which never go to a delegate_task child.

    ``[]`` for any other run, so nothing else reads a verify node out of the calls. Read from the record's own
    ``fast`` mark, which define decided once: a repair of the verify node, or an extend round, keeps it with the
    parent too.
    """
    if not record.get("fast"):
        return []
    return [str(node["id"]) for node in record["nodes"] if is_verification(node)]


def attempt_open(attempt: object) -> bool:
    """Whether an attempt is still out: handed out and closed by nothing, public settle or internal (`retry`).

    Read from what closing writes (``settled_at`` and a non-empty ``outcome``), never from membership in `OUTCOMES`:
    a provider error's ``retry`` closes an attempt too, and so does any internal outcome added later.
    """
    return isinstance(attempt, Mapping) and attempt.get("settled_at") is None and not attempt.get("outcome")


def parent_lane_open(record: Mapping[str, Any], *, through_pause: bool = False) -> list[str]:
    """A fast run's verify nodes whose attempt is out on the parent lane right now, in record order.

    ``[]`` for a run that is not fast or is cancelled. What the write guard binds the parent to
    (`dag_scope_guard`) and what `ready` counts before it hands the parent another check. A node a later repair
    group superseded is left out though its attempt was never closed: `settle` refuses it as not out, so nothing
    could ever release it.

    A run the person paused answers ``[]`` too: it asks nothing of the parent (`settle` refuses its node until the
    resume), so the guard does not hold the parent's writes to a check it cannot settle. ``through_pause`` reads
    the attempt as open all the same, for `ready`'s count: the check is the parent's again at the resume, so no
    other run's check is handed to the parent meanwhile.
    """
    if record.get("cancelled_at") is not None or (record.get("paused_at") is not None and not through_pause):
        return []
    mine = set(parent_nodes(record))
    found = []
    for node in record["nodes"]:
        attempts = node.get("attempts") or []
        if (str(node["id"]) in mine and attempts and isinstance(attempts[-1], Mapping)
                and attempts[-1].get("lane") == "parent" and attempt_open(attempts[-1])):
            found.append(str(node["id"]))
    if not found:
        return []
    # `derive` owns what superseded means; no child runs a parent-lane node, so it needs none of them here.
    states = derive(record, (), 0.0)
    return [node_id for node_id in found if states[node_id]["state"] in OPEN]


def define_fast_lint(record: Mapping[str, Any]) -> list[str]:
    """The fast-path advice a define reply adds to the record's lint, and nothing else.

    ``fast_eligible`` for a graph defined without ``fast`` that could have run fast: the parent may define it that
    way next time. A run that is already fast, or whose define asked for it and was told why not
    (``fast_ineligible:<reasons>``, kept in the record), adds nothing.
    """
    if record.get("fast") or any(finding.startswith("fast_ineligible:") for finding in record["lint"]):
        return []
    return [] if fast_ineligible(record["nodes"]) else ["fast_eligible"]


def joined_batch_lint(record: Mapping[str, Any]) -> list[str]:
    """Advisory define-time lint for joined turns (one-shot / Kanban) where each `delegate_task` call runs serially.

    Only siblings in the same `tasks` array run concurrently, and `calls_for` groups ready nodes by
    `(category, fallback, retries, local, identity)`. When independent nodes in the same topological layer share
    the same `local` setting (so no local-only boundary separates them) yet split into separate calls due to
    differing `category` or optional `identity`, emit an advisory finding suggesting matching category and
    identity for comparable independent tasks while keeping distinct routes, effort, or identity instructions
    separate when needed.
    """
    # This is a planning hint. Slots, retries and local model availability can still
    # change the actual number of calls. A requested owner outside the admitted set
    # falls back to native delegation, just as in dag_tool._owner_exports.
    owners = set(record.get("owners") or ())
    skip = set(parent_nodes(record))
    native = {node["id"]: node for node in record["nodes"]
              if node["id"] not in skip and node.get("owner") not in owners
              and not any(attempt.get("outcome") == CARRIED for attempt in node["attempts"])}
    findings: list[str] = []
    for layer_idx, layer in enumerate(record["topology"]["layers"]):
        for is_local in (False, True):
            part = [native[key] for key in layer if key in native and bool(native[key].get("local")) == is_local]
            groups = {(node["category"], node.get("identity") or "") for node in part}
            if len(groups) < 2:
                continue
            categories = {cat for cat, _ in groups}
            identities = {ident for _, ident in groups}
            reasons: list[str] = []
            if len(categories) > 1:
                reasons.append("category")
            if len(identities) > 1:
                reasons.append("identity")
            node_list = ",".join(str(node["id"]) for node in part)
            why = " and ".join(reasons)
            findings.append(
                f"joined_batch_split:layer {layer_idx} ({node_list}) has {len(groups)} groups by {why}. "
                "In a joined turn delegate_task runs one call at a time, so only siblings in the same tasks array "
                "run concurrently. Match category and optional identity for comparable independent nodes, or keep "
                "separate calls when distinct routes, effort, or identity instructions are needed."
            )
    return findings


def verification_misses(nodes: Sequence[Mapping[str, Any]], verifiers: Sequence[Mapping[str, Any]], *,
                        skip: Iterable[str] = ()) -> list[str]:
    """The producers (`is_producer`) no node of ``verifiers`` follows, sorted; ``skip`` names nodes left out.

    A repair node stands in for the node it repairs; a verification node's repair is checked by its re-run.
    """
    parents = {str(node["id"]): node["depends_on"] for node in nodes}
    covered: set[str] = set()
    for verifier in verifiers:
        covered |= ancestors(str(verifier["id"]), parents)
    checks = {str(verifier["id"]) for verifier in verifiers}
    covered |= {str(node["id"]) for node in nodes if node.get("repairs") and node["repairs"] in covered | checks}
    left_out = covered | set(skip)
    return sorted(str(node["id"]) for node in nodes if is_producer(node) and str(node["id"]) not in left_out)


def ancestors(node_id: str, parents: Mapping[str, Iterable[str]]) -> set[str]:
    seen: set[str] = set()
    frontier = list(parents.get(node_id, ()))
    while frontier:
        current = frontier.pop()
        if current not in seen:
            seen.add(current)
            frontier.extend(parents.get(current, ()))
    return seen


def topology(nodes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    ids = [str(node["id"]) for node in nodes]
    parents = {str(node["id"]): node["depends_on"] for node in nodes}
    return {
        "layers": dag_core.layers(ids, parents) or [],
        "critical_path": dag_core.critical_path(ids, parents),
        "bottlenecks": [{"node": node, "blocks": count} for node, count in dag_core.bottlenecks(ids, parents)],
    }


def repair_limit(record: Mapping[str, Any]) -> int:
    """This run's validated repair-cycle cap, defaulting to `MAX_REPAIR_CYCLES`."""
    raw = record.get("max_repair_cycles")
    if isinstance(raw, int) and not isinstance(raw, bool) and MAX_REPAIR_CYCLES <= raw <= MAX_REPAIR_CYCLES_LIMIT:
        return raw
    return MAX_REPAIR_CYCLES


def _validated_max_repair_cycles(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not MAX_REPAIR_CYCLES <= value <= MAX_REPAIR_CYCLES_LIMIT:
        raise DagRefusal(
            "invalid_max_repair_cycles",
            f"max_repair_cycles must be an integer between {MAX_REPAIR_CYCLES} and {MAX_REPAIR_CYCLES_LIMIT}.",
        )
    return None if value == MAX_REPAIR_CYCLES else value


def definition_digest(nodes: Sequence[Mapping[str, Any]], criteria: Sequence[Mapping[str, str]] = (),
                      *, fast: bool = False, max_repair_cycles: int | None = None,
                      strict_checks: bool = False) -> str:
    # A build role is left out, so a run stored before nodes carried a role, defined again unchanged, is the same run.
    shape: object = [{key: node[key] for key in sorted(NODE_FIELDS)
                      if key in node and (key != "role" or node[key] != DEFAULT_ROLE)}
                     for node in nodes]
    if criteria:
        # Criteria are part of what a run is; a run defined without them keeps the digest it had before they existed.
        shape = {"criteria": [dict(item) for item in criteria], "nodes": shape}
    if fast:
        # A fast run of the same nodes is a different run (the parent checks it itself), and only then: a run defined
        # without `fast` keeps the digest it always had.
        shape = {"fast": True, "nodes": shape}
    if max_repair_cycles is not None and max_repair_cycles != MAX_REPAIR_CYCLES:
        # An opt-in extended repair budget changes the run's contract; default runs keep the digest they always had.
        shape = {"max_repair_cycles": max_repair_cycles, "nodes": shape}
    if strict_checks:
        # A strict run refuses unchecked criteria, so reuse must not cross modes; default runs keep their digest.
        shape = {"strict_checks": True, "nodes": shape}
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def new_record(session_id: str, run: str, name: object, goal: object, raw_nodes: object, now: float, *,
               oneshot_limit: int | None = None, oneshot_spent: int = 0,
               named_roles: bool = True, criteria: object = None, fast: object = False,
               max_repair_cycles: object = None, strict_checks: object = False,
               owners: Collection[str] = EXTERNAL_OWNERS) -> dict[str, Any]:
    """A validated run record. ``oneshot_limit`` and ``oneshot_spent``: the one-shot child budget and the children
    this process already started against it; a graph over what is left is refused. ``named_roles=False`` leaves
    `require_named_roles` to the caller: `dag_tool` first checks whether the run already exists (a run stored
    before nodes carried a role, defined again unchanged, is the same run). ``criteria``: the goal's separately
    checkable outcomes (`_validated_criteria`); ``None`` keeps the record as it was before criteria existed.
    ``fast``: the parent asked for the fast path. The record gets ``fast: true`` only when `fast_ineligible` passes;
    a graph that does not qualify is defined as it always was, with ``fast_ineligible:<reasons>`` in its lint.
    ``max_repair_cycles``: optional per-run repair cap in ``[MAX_REPAIR_CYCLES, MAX_REPAIR_CYCLES_LIMIT]``; omitted
    when absent or equal to the default."""
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise DagRefusal("empty_graph", "A run needs at least one node.")
    if fast is not None and not isinstance(fast, bool):
        raise DagRefusal("invalid_fast", "fast is true or false.")
    if strict_checks is not None and not isinstance(strict_checks, bool):
        raise DagRefusal("invalid_strict_checks", "strict_checks is true or false.")
    repair_cap = _validated_max_repair_cycles(max_repair_cycles)
    if len(raw_nodes) > MAX_NODES:
        raise DagRefusal("too_many_nodes", f"A run holds at most {MAX_NODES} nodes; split the goal into phases.")
    remaining = None if oneshot_limit is None else max(0, oneshot_limit - oneshot_spent)
    # A graph that may run fast is counted once it is validated, where its verify node costs no child (below).
    if fast is not True and remaining is not None and len(raw_nodes) > remaining:
        raise _oneshot_graph_refusal(remaining, oneshot_limit, oneshot_spent, len(raw_nodes))
    nodes = [_validated_node(raw, owners) for raw in raw_nodes]
    if named_roles:
        require_named_roles(raw_nodes)
    require_prompt_markers(nodes)
    _require_graph(nodes)
    title = _plain(name, MAX_NAME_CHARS, "invalid_name", "The run needs a short name.") if name else run
    stated = _plain(goal, MAX_GOAL_CHARS, "invalid_goal", GOAL_REFUSED) if goal else ""
    # An empty list is no criteria: the run is as one defined without them.
    checks = (_validated_criteria(criteria, strict=strict_checks is True)
              if criteria is not None and criteria != [] else [])
    # Decided here, once, and stored: a run already recorded never recomputes it.
    ineligible = fast_ineligible(nodes)
    adopt_fast = fast is True and not ineligible
    if remaining is not None:
        # A fast run's verify node is the parent's own turn, so it costs no child of a one-shot session.
        counted = _child_count(nodes, fast=adopt_fast)
        if counted > remaining:
            raise _oneshot_graph_refusal(remaining, oneshot_limit, oneshot_spent, counted,
                                         None if counted == len(nodes) else len(nodes))
    record = {
        "schema_version": DAG_SCHEMA_VERSION,
        "session_id": session_id,
        "run": run,
        "name": title,
        "goal": stated,
        "digest": definition_digest(nodes, checks, fast=adopt_fast, max_repair_cycles=repair_cap,
                                    strict_checks=strict_checks is True),
        "defined_at": now,
        "updated_at": now,
        "cancelled_at": None,
        "nodes": nodes,
        "repairs": {},
        "topology": topology(nodes),
        "claim_boundary": DAG_CLAIM_BOUNDARY,
    }
    if adopt_fast:
        record["fast"] = True
    if repair_cap is not None:
        record["max_repair_cycles"] = repair_cap
    if strict_checks is True:
        record["strict_checks"] = True
    if checks:
        record["criteria"] = checks
    record["lint"] = run_lint(record)
    if fast is True and ineligible:
        record["lint"].append(f"fast_ineligible:{','.join(ineligible)}")
    return record


# ── derivation ───────────────────────────────────────────────────────────


def bound_children(children: Sequence[Mapping[str, Any]], run: str) -> dict[str, list[Mapping[str, Any]]]:
    """The ledger's children bound to this run, per node, oldest start first."""
    by_node: dict[str, list[Mapping[str, Any]]] = {}
    for child in children:
        dag = child.get("dag")
        if isinstance(dag, Mapping) and dag.get("run") == run and isinstance(dag.get("node"), str):
            by_node.setdefault(dag["node"], []).append(child)
    for listed in by_node.values():
        listed.sort(key=lambda child: _number(child.get("started_at")) or 0.0)
    return by_node


def attempt_child(attempt: Mapping[str, Any], children: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The newest child that started for this attempt, if one did."""
    out = _number(attempt.get("handed_out_at")) or 0.0
    # A short park can end within the normal binding slack: its old child must not take the fresh attempt.
    slack = 0.0 if attempt.get("resume_handle") else BIND_SLACK_SECONDS
    # Nor must a child of an attempt the person stopped, however soon the resume came (`resume`).
    barred = attempt.get("not_children")
    barred = barred if isinstance(barred, list) else []
    matched = [child for child in children if (_number(child.get("started_at")) or 0.0) >= out - slack
               and child.get("subagent_id") not in barred]
    return matched[-1] if matched else None


def stop_targets(attempt: Mapping[str, Any]) -> list[str]:
    """The subagent ids the person asked to stop for this attempt (``stop_asked``), or ``[]``."""
    asked = attempt.get("stop_asked")
    listed = asked.get("children") if isinstance(asked, Mapping) else None
    return [item for item in listed if isinstance(item, str)] if isinstance(listed, list) else []


def stopped_by_person(attempt: Mapping[str, Any], child: Mapping[str, Any]) -> bool:
    """Whether ``child``'s stop is the one the person asked for, by the record and nothing else.

    All of: the attempt recorded an ask (``stop_asked``) that names this child, Hermes reports the child
    ``interrupted``, and it observed that stop no earlier than the ask. Hermes gives ``interrupted`` for its own cuts
    too, so the status alone proves nothing; a timeout or a failure after the ask is that failure.
    """
    asked = attempt.get("stop_asked")
    stop = child.get("stop")
    if not isinstance(asked, Mapping) or not isinstance(stop, Mapping) or stop.get("status") != "interrupted":
        return False
    at, observed = _number(asked.get("at")), _number(stop.get("observed_at"))
    return (at is not None and observed is not None and observed >= at
            and child.get("subagent_id") in stop_targets(attempt))


def _root(node: Mapping[str, Any]) -> str:
    return str(node.get("repairs") or node["id"])


def _root_failures(node: Mapping[str, Any]) -> int:
    """How many of a node's attempts were settled failed or blocked."""
    return sum(1 for attempt in node.get("attempts") or [] if attempt.get("outcome") in ("failed", "blocked"))


def _group_answers_last_failure(root: Mapping[str, Any], group: Sequence[Mapping[str, Any]], groups: int) -> bool:
    """Whether the root's latest repair group answers the root's latest failure, so the root's re-run is due.

    `repair` stamps each node of a group with the root's failure count when the group was added (``answers``): the
    group answers that failure, and a failure settled after it (the re-run that failed again) is answered by no group,
    so the root stays failed or blocked and the run asks for a repair, or stops with no cycle left. Counting failures
    against groups made a group added for a group member's failure (a re-review that found more) look like the answer
    to the root's next failure, and handed the root out again with no repair left: the run never ended (two real
    runs, open 40 and 158 hours). A group stored before the stamp answers the failures settled before its first node
    went out; a record without those times keeps the count.
    """
    failures = _root_failures(root)
    stamps = {member.get("answers") for member in group}
    stamp = next(iter(stamps)) if len(stamps) == 1 else None
    if isinstance(stamp, int) and not isinstance(stamp, bool):
        return failures == stamp
    went_out = [_number((member.get("attempts") or [{}])[0].get("handed_out_at")) for member in group]
    settled = [_number(attempt.get("settled_at")) for attempt in root.get("attempts") or []
               if attempt.get("outcome") in ("failed", "blocked")]
    if went_out and settled and None not in went_out and None not in settled:
        first = min(moment for moment in went_out if moment is not None)
        return failures == sum(1 for moment in settled if moment is not None and moment <= first)
    return failures <= groups


def derive(record: Mapping[str, Any], children: Sequence[Mapping[str, Any]], now: float) -> dict[str, dict[str, Any]]:
    """Each node's state, what it waits on, and its bound child. Never stored; recomputed on every read."""
    nodes = {str(node["id"]): node for node in record["nodes"]}
    bound = bound_children(children, str(record["run"]))
    groups: Mapping[str, list[list[str]]] = record.get("repairs") or {}
    base: dict[str, dict[str, Any]] = {}
    for node_id, node in nodes.items():
        attempts = node.get("attempts") or []
        last = attempts[-1] if attempts else None
        info: dict[str, Any] = {"child": None, "attempts": len(attempts), "waits_on": [], "held_by": []}
        if last is None or last.get("outcome") in _REOPENING:
            info["state"] = "pending"
        elif last.get("outcome") == CARRIED:
            info["state"] = CARRIED
        elif last.get("outcome") in OUTCOMES:
            info["state"] = str(last["outcome"])
            info["child"] = attempt_child(last, bound.get(node_id, []))
        else:
            child = attempt_child(last, bound.get(node_id, []))
            if child is not None and child.get("lost"):
                child = None
                info["lost"] = True
            info["child"] = child
            if child is not None and isinstance(child.get("waiting_resume"), Mapping):
                info["waiting_resume"] = dict(child["waiting_resume"])
            if child is None:
                info["state"] = "handed_out"
            elif isinstance(child.get("stop"), Mapping):
                info["state"] = STOPPED if stopped_by_person(last, child) else "returned"
            else:
                info["state"] = "running"
        base[node_id] = info
    # A root's latest repair group, all accepted, stands in for it; older groups' unaccepted nodes are superseded.
    # A verification root is the exception: the group fixed what it found, and only the root running again says
    # the goal holds. Each failure of the root is answered by one group, so the re-run is due while the failures
    # number no more than the groups.
    for root, root_groups in groups.items():
        if root not in base or not root_groups:
            continue
        latest = root_groups[-1]
        # Replacing a group does not stop its children. Keep them visible to
        # cancel and hold dependents until no older child can still write.
        draining = False
        for older in root_groups[:-1]:
            for member in older:
                if member in base and base[member]["state"] == "running":
                    draining = True
                elif member in base and base[member]["state"] != "accepted":
                    base[member]["state"] = "superseded"
        if not draining and base[root]["state"] in ("failed", "blocked") and latest and all(
            base.get(member, {}).get("state") == "accepted" for member in latest
        ):
            # A role-less writer guessed as verify ("Re-verify the fix") re-runs too, though it covers nothing, but only
            # after a group `repair` stamped ``reruns_root``: a group stored before that rule keeps the root repaired.
            reruns = any(nodes.get(member, {}).get("reruns_root") for member in latest)
            if not (is_verification(nodes[root]) or reruns):
                base[root]["state"] = "repaired"
            elif _group_answers_last_failure(nodes[root], [nodes[member] for member in latest if member in nodes],
                                             len(root_groups)):
                base[root].update(state="pending", child=None)
    cancelled = record.get("cancelled_at") is not None
    satisfied = {node_id for node_id, info in base.items() if info["state"] in SATISFIED}
    dead = {node_id for node_id, info in base.items() if info["state"] in ("failed", "blocked")}
    for node_id, info in base.items():
        if info["state"] != "pending":
            if cancelled and (info["state"] in LIVE or info["state"] == STOPPED):
                info["state"] = "cancelled"
            continue
        parents = nodes[node_id]["depends_on"]
        info["waits_on"] = [parent for parent in parents if parent not in satisfied]
        info["held_by"] = sorted(ancestor for ancestor in ancestors(node_id, {k: v["depends_on"] for k, v in nodes.items()})
                                 if ancestor in dead)
        if cancelled:
            info["state"] = "cancelled"
        elif info["waits_on"]:
            info["state"] = "held" if info["held_by"] else "waiting"
        else:
            info["state"] = "ready"
    for info in base.values():
        info["stage"] = lifecycle_stage(info["state"])
    return base


def cycles_left(record: Mapping[str, Any], node_id: str) -> int:
    nodes = {str(node["id"]): node for node in record["nodes"]}
    root = _root(nodes[node_id]) if node_id in nodes else node_id
    return max(0, repair_limit(record) - len((record.get("repairs") or {}).get(root, [])))


def unresolved_diagnostics(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Leak-free stall diagnostics: unresolved criteria, actual producer dependencies, and per-root repair counts.

    Carries only node ids, criterion ids/status words, and integer counts — never raw prompts or handoff text.
    """
    failures = open_failures(record, derived)
    nodes_by_id = {str(node["id"]): node for node in record["nodes"]}
    parents = {str(node["id"]): list(node.get("depends_on") or []) for node in record["nodes"]}
    groups: Mapping[str, list[list[str]]] = record.get("repairs") or {}
    cap = repair_limit(record)
    exhausted_roots: list[str] = []
    open_roots: list[str] = []
    seen_roots: set[str] = set()
    for node_id in failures:
        root = _root(nodes_by_id[node_id]) if node_id in nodes_by_id else node_id
        if root in seen_roots:
            continue
        seen_roots.add(root)
        if cycles_left(record, node_id) <= 0:
            exhausted_roots.append(root)
        else:
            open_roots.append(root)
    exhausted_roots.sort()
    open_roots.sort()

    cview = criteria_view(record, derived)
    unresolved_criteria = (
        [{"id": str(item["id"]), "status": str(item["status"])}
         for item in cview["items"] if item["status"] in ("unmet", "unobserved")]
        if cview is not None else []
    )

    ancestor_ids: set[str] = set()
    for node_id in failures:
        ancestor_ids.add(node_id)
        ancestor_ids.update(ancestors(node_id, parents))
        if node_id in nodes_by_id:
            root = _root(nodes_by_id[node_id])
            ancestor_ids.add(root)
            ancestor_ids.update(ancestors(root, parents))
    producer_dependencies = [
        str(node["id"]) for node in record["nodes"]
        if derived[str(node["id"])]["state"] != "superseded"
        and is_producer(node)
        and (str(node["id"]) in ancestor_ids or str(node.get("repairs") or "") in ancestor_ids)
    ]

    budget_roots = {
        root: {"used": len(groups.get(root, [])), "left": max(0, cap - len(groups.get(root, [])))}
        for root in sorted(seen_roots)
    }
    return {
        "exhausted_roots": exhausted_roots,
        "open_roots": open_roots,
        "unresolved_criteria": unresolved_criteria,
        "producer_dependencies": producer_dependencies,
        "repair_budget": {"cap": cap, "roots": budget_roots},
    }


def continuation_status(
    record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], *,
    oneshot_remaining: int | None = None, spend_blocked_reason: str = "",
) -> dict[str, Any]:
    """Whether one bounded post-exhaustion continuation round is admissible, and the actionable reason otherwise."""
    state = run_state(record, derived)
    used = len(record.get("continuations") or [])
    remaining = max(0, MAX_STOPPED_CONTINUATIONS - used)
    stall = unresolved_diagnostics(record, derived)
    exhausted = stall["exhausted_roots"]
    if record.get("cancelled_at") is not None:
        return {"available": False, "reason": "run_cancelled", "remaining": 0, "exhausted_roots": exhausted}
    if record.get("paused_at") is not None:
        return {"available": False, "reason": "run_paused", "remaining": 0, "exhausted_roots": exhausted}
    if state != "stopped":
        return {"available": False, "reason": f"run_{state}", "remaining": remaining, "exhausted_roots": exhausted}
    if stall["open_roots"]:
        # Stopped for lack of evidence. Continuation requires exhaustion.
        return {"available": False, "reason": "repair_evidence_missing", "remaining": remaining,
                "exhausted_roots": exhausted}
    if remaining <= 0:
        return {"available": False, "reason": "continuation_limit_reached", "remaining": 0, "exhausted_roots": exhausted}
    if spend_blocked_reason:
        return {"available": False, "reason": spend_blocked_reason, "remaining": 0, "exhausted_roots": exhausted}
    if oneshot_remaining is not None and oneshot_remaining <= 0:
        return {"available": False, "reason": "oneshot_budget_exhausted", "remaining": 0, "exhausted_roots": exhausted}
    if len(record["nodes"]) >= MAX_NODES:
        return {"available": False, "reason": "max_nodes_reached", "remaining": 0, "exhausted_roots": exhausted}
    return {
        "available": True,
        "reason": "unattempted_independent_work_allowed",
        "remaining": remaining,
        "exhausted_roots": exhausted,
    }


def open_failures(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Failed or blocked nodes no accepted repair resolves, in record order."""
    return [str(node["id"]) for node in record["nodes"] if derived[str(node["id"])]["state"] in ("failed", "blocked")]


def run_state(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> str:
    """``done``, ``cancelled``, ``paused`` (the person holds it), ``running``, ``needs_repair`` (eligible failure)
    or ``stopped`` (no eligible repair). A node the person stopped keeps an unpaused run ``running``: it is not over and
    not failed, and it waits for them."""
    if record.get("cancelled_at") is not None:
        return "cancelled"
    live = [info for info in derived.values() if info["state"] != "superseded"]
    if all(info["state"] in SATISFIED for info in live):
        return "done"
    if record.get("paused_at") is not None:
        return PAUSED
    if any(info["state"] in LIVE or info["state"] == "ready" for info in live):
        return "running"
    if repair_targets(record, derived):
        return "needs_repair"
    return "running" if any(info["state"] == STOPPED for info in live) else "stopped"


def goal_verdict(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> tuple[str, list[str]]:
    """Whether a passing verify node covers the run's work, and the reason codes when none does. Apart from
    `run_state`: a ``done`` run may be ``unverified``.

    A run with criteria is ``verified`` only when, beside the conditions of
    `_checks_verdict`, every criterion is ``met`` in the last attempt of an accepted
    verify node whose handoff was read (the newest such node per criterion);
    otherwise it is ``unverified`` with ``criteria_unmet:<ids>`` and
    ``criteria_unobserved:<ids>`` beside the other reasons (`criteria_reasons`).
    ``verify_failed`` is unchanged, and so is a run without criteria.
    """
    verdict, reasons = _checks_verdict(record, derived)
    missing = criteria_reasons(record, derived) if verdict != "verify_failed" else []
    if dag_workspace.pending(record):
        reasons.append("workspace_changes_unverified")
        if verdict == "verified":
            verdict = "unverified"
    if not missing:
        return verdict, reasons
    # Nothing observed is no pass and no fail: inconclusive, which nothing reads as verified.
    unseen = any(item.startswith("criteria_unobserved:") for item in missing)
    unmet = any(item.startswith("criteria_unmet:") for item in missing)
    return ("inconclusive" if unseen and not unmet else "unverified"), [*reasons, *missing]


def _checks_verdict(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> tuple[str, list[str]]:
    """`goal_verdict` from the verify nodes' outcomes alone, criteria aside.

    ``verified``: every producer (`is_producer`; a repair node standing in
    for what it repairs) is an ancestor of a verify node that was accepted
    with its handoff checked, and every verify node passed. ``verify_failed``:
    a verify node is failed or blocked and no accepted re-run replaced it.
    Otherwise ``unverified``, with ``no_producers`` (no node wrote files and
    none checked anything), ``no_verification_node``, ``verification_open:<ids>``,
    ``verification_misses:<ids>`` (no passed verify node follows them), or
    ``handoff_not_checked:<id>`` (only that unread verify node follows a
    producer; a checked later one clears it). Read from the record and the
    derived states only (the outcomes the parent settled, Hermes' child
    status, the handoff reads), never from a child's or the model's own words.
    """
    superseded = {node_id for node_id, info in derived.items() if info["state"] == "superseded"}
    live = [node for node in record["nodes"] if str(node["id"]) not in superseded]
    checks = [node for node in live if is_verification(node)]
    failed = [str(node["id"]) for node in checks if derived[str(node["id"])]["state"] in ("failed", "blocked")]
    if failed:
        return "verify_failed", [f"verify_failed:{','.join(failed)}"]
    built = any(is_producer(node) for node in live)
    if not checks:
        return "unverified", ["no_verification_node" if built else "no_producers"]
    passed = [node for node in checks if derived[str(node["id"])]["state"] == "accepted"]
    checked = [node for node in passed if not handoff_unchecked(node)]
    reasons = []
    still = [str(node["id"]) for node in checks if node not in passed]
    if still:
        reasons.append(f"verification_open:{','.join(still)}")
    uncovered = set(verification_misses(record["nodes"], checked, skip=superseded))
    unreached = verification_misses(record["nodes"], passed, skip=superseded)
    if unreached:
        reasons.append(f"verification_misses:{','.join(unreached)}")
    # An unread verify node counts for nothing; it is named where it alone follows a producer, and in a run that
    # built nothing (only checks) while no verify node was read, so a later check that was read clears it.
    reasons += [f"handoff_not_checked:{node['id']}" for node in passed if handoff_unchecked(node) and (
                uncovered - set(verification_misses(record["nodes"], [*checked, node], skip=superseded))
                if built else not checked)]
    return ("unverified", reasons) if reasons else ("verified", [])


def checked_status(item: Mapping[str, str], attempt: Mapping[str, Any], status: str) -> str:
    """A checked met needs the same attempt's stored pass, even on failed or older handoffs."""
    if not item.get("check") or status != "met":
        return status
    observed = attempt.get("observed_criteria")
    entry = observed.get(item["id"]) if isinstance(observed, Mapping) else None
    if (isinstance(entry, Mapping) and entry.get("status") == "passed"
            and entry.get("check") == item["check"] and entry.get("tree_digest")
            and (not item.get("control") or behavior_evidence.settled_pair(item, entry))
            and attempt.get("outcome") == "accepted"):
        return "met"
    return "unobserved"


def _criterion_reads(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], *,
                     accepted_only: bool) -> dict[str, str]:
    """Each criterion's status as the newest verify read naming it says (by ``settled_at``, then record order).

    Only each verify node's last attempt counts, and only when it recorded a
    read: an earlier attempt's read is never shown or counted, and a last
    attempt whose handoff was not read leaves its criteria to other nodes.
    ``accepted_only``: accepted verify nodes whose handoff was read, as the
    verdict counts them; otherwise any outcome, as the views show them, so a
    failed or blocked check still gives its count. A criterion no read names
    is left out.
    """
    criteria = run_criteria(record)
    reads: list[tuple[float, int, Mapping[str, Any]]] = []
    for order, node in enumerate(record["nodes"]):
        node_id = str(node["id"])
        if not is_verification(node) or derived[node_id]["state"] == "superseded":
            continue
        if accepted_only and (derived[node_id]["state"] != "accepted" or handoff_unchecked(node)):
            continue
        last = (node.get("attempts") or [None])[-1]
        if isinstance(last, Mapping) and isinstance(last.get("criteria"), Mapping):
            reads.append((_number(last.get("settled_at")) or 0.0, order, last))
    found: dict[str, str] = {}
    for _settled, _order, attempt in sorted(reads, key=lambda read: (read[0], read[1])):
        for item in criteria:
            status = attempt["criteria"].get(item["id"])
            if status in CRITERION_STATUSES:
                found[item["id"]] = checked_status(item, attempt, status)
    return found


def criteria_reasons(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """``criteria_unmet:<ids>`` and ``criteria_unobserved:<ids>`` for the criteria no accepted, read verify node
    marked ``met``; ``[]`` when each one is met, or the run has none."""
    ids = [item["id"] for item in run_criteria(record)]
    found = _criterion_reads(record, derived, accepted_only=True)
    unmet = [key for key in ids if found.get(key) == "unmet"]
    unseen = [key for key in ids if found.get(key) not in ("met", "unmet")]
    return ([f"criteria_unmet:{','.join(unmet)}"] if unmet else []) + (
        [f"criteria_unobserved:{','.join(unseen)}"] if unseen else [])


def criteria_view(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """The run's criteria as every view shows them, or ``None`` for a run without criteria: ``total``, ``met``,
    the ``unmet`` and ``unobserved`` ids, and each item's ``status`` as the newest verify read says it, or
    ``unchecked`` when no verify attempt was read yet. The verdict counts accepted reads only (`criteria_reasons`)."""
    criteria = run_criteria(record)
    if not criteria:
        return None
    found = _criterion_reads(record, derived, accepted_only=False)
    items = []
    for item in criteria:
        status = found.get(item["id"], "unchecked")
        if item.get("check") and record.get("backend") and status != "unmet":
            status = "unobserved"
        row = {"id": item["id"], "text": item["text"], "status": status,
               "evidence": ("observed" if item.get("check") and status == "met" else
                            "reported" if status in ("met", "unmet") else "unobserved")}
        if item.get("check"):
            row["check"] = item["check"]
        if item.get("control"):
            row["control"] = item["control"]
            row["behavior_at_settle"] = "reproduced_to_fixed" if status == "met" else "unverified"
        items.append(row)
    if any(item.get("control") for item in items):
        items.sort(key=lambda row: row["status"] == "met")
    return {
        "total": len(items),
        "met": sum(1 for item in items if item["status"] == "met"),
        "unmet": [item["id"] for item in items if item["status"] == "unmet"],
        "unobserved": [item["id"] for item in items if item["status"] == "unobserved"],
        "items": items,
    }


def criteria_count(view: Mapping[str, Any]) -> str:
    """``2/3 criteria met (1 observed, 1 reported)``: what the status line, the done say and the run's end views add
    for a run with criteria. A met that names no evidence, as in an older result, counts as reported."""
    observed = sum(item.get("status") == "met" and item.get("evidence") == "observed" for item in view["items"])
    return f"{view['met']}/{view['total']} criteria met ({observed} observed, {view['met'] - observed} reported)"


def shown_verdict(verdict: str, view: Mapping[str, Any] | None) -> str:
    """The verdict in the word a person reads: ``reported`` for a verified run with a criterion OMH did not see pass."""
    reported = view is not None and any(item.get("status") != "met" or item.get("evidence") != "observed" for item in view["items"])
    return "reported" if verdict == "verified" and reported else verdict


def counts(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The run's tallies. ``running`` counts nodes whose child is running, as the graph and its chat line do;
    ``out`` every node handed out and not settled (no child yet, running, or returned)."""
    live = {node_id: info for node_id, info in derived.items() if info["state"] != "superseded"}
    failures = open_failures(record, derived)
    labels = {str(node["id"]): str(node["label"]) for node in record["nodes"]}
    carried = sum(1 for info in live.values() if info["state"] == CARRIED)
    stopped = sum(1 for info in live.values() if info["state"] == STOPPED)
    return {
        **({"carried": carried} if carried else {}),
        **({"stopped": stopped} if stopped else {}),  # by the person (`stopped_by_person`): no failure, no repair
        "total": len(live),
        "done": sum(1 for info in live.values() if info["state"] in SATISFIED),
        "running": sum(1 for info in live.values() if info["state"] == "running"),
        "out": sum(1 for info in live.values() if info["state"] in OPEN),
        "parked": sum(1 for info in live.values() if info["state"] == "parked"),
        "failed": len(failures),
        "first_failure": labels[failures[0]] if failures else "",
    }


DAG_CHAT_LABEL: Final = "🟣 DAG"


def status_line(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], *, added: str = "",
                now: float | None = None, limits: Limits = DEFAULT_LIMITS, messenger: bool = False) -> str:
    """The one line a messenger reply carries on a completion turn: ``DAG <name> · 3/6 done · 2 running``.

    A fast run says so after the name: ``DAG <name> · fast · 3/6 done``.
    ``added`` is the clause naming nodes a repair or an extend round added
    since the chat last showed the run (`delegation_snapshot.added_clause`).
    With ``now``, nodes open past the stuck mark are counted, the oldest named
    with its age: ``1 open past 1h (Docs body 2h 10m)``.
    """
    tally = counts(record, derived)
    parts = [f"{DAG_CHAT_LABEL if messenger else 'DAG'} {record['name']}"]
    if record.get("fast"):
        # A fast run says so where the parent reads the line: its verify node is the parent's own turn.
        parts.append("fast")
    parts.extend([f"{tally['done']}/{tally['total']} done", f"{tally['running']} running"])
    if tally.get("carried"):
        parts.append(f"carried {tally['carried']} of {tally['total']} nodes from {record.get('carried_from')}")
    if tally["parked"]:
        parts.append(f"{tally['parked']} parked")
    if tally.get("stopped"):
        parts.append(f"{tally['stopped']} stopped by the person")
    if record.get("paused_at") is not None and record.get("cancelled_at") is None:
        parts.append("paused")
    if tally["failed"]:
        parts.append(f"{tally['failed']} failed ({tally['first_failure']})")
    unchecked = sum(1 for node in record["nodes"]
                    if derived[str(node["id"])]["state"] == "accepted" and handoff_unchecked(node))
    if unchecked:
        parts.append(f"{unchecked} {HANDOFF_NOT_CHECKED}")
    view = criteria_view(record, derived)
    if view is not None:
        parts.append(criteria_count(view))
    found = stuck(record, derived, now, limits=limits) if now is not None else []
    if found:
        labels = {str(node["id"]): str(node["label"]) for node in record["nodes"]}
        oldest, age = found[0]
        more = f", +{len(found) - 1}" if len(found) > 1 else ""
        parts.append(f"{len(found)} open past {age_text(limits.stuck_after_s)} ({labels[oldest]} {age_text(age)}{more})")
    if added:
        parts.append(added)
    return " · ".join(parts)


# ── handing nodes out ────────────────────────────────────────────────────


def _layer_index(record: Mapping[str, Any]) -> dict[str, int]:
    nodes = record["nodes"]
    placed, _stuck = dag_core.layer_of([str(node["id"]) for node in nodes], {str(n["id"]): n["depends_on"] for n in nodes})
    return placed


def offerable(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], now: float, *,
              limits: Limits = DEFAULT_LIMITS) -> list[str]:
    """Nodes to hand out now: ready ones, ones whose child a restart ended, and ones no child ever took.

    None while the person holds the run (``paused_at``): every road a node leaves by (a `delegate_task` call, a
    coding owner's export, the parent lane) starts from this list, so a pause closes them all here. A node the person
    stopped (`STOPPED`) is never in it either: only their `resume` reopens it.
    """
    if record.get("paused_at") is not None:
        return []
    order = _layer_index(record)
    nodes = []
    for node in record["nodes"]:
        node_id = str(node["id"])
        state = derived[node_id]["state"]
        if state == "ready":
            nodes.append(node_id)
        elif state == "parked":
            deadline = _number(node["attempts"][-1].get("wake_at"))
            if deadline is not None and now >= deadline:
                nodes.append(node_id)
        elif state == "handed_out":
            last = node["attempts"][-1]
            if last.get("lane") in ("fanout", "parent"):
                # Exported to a coding owner, or left to the parent once the one-shot child budget was spent: settled
                # from the fanout result or the parent's own work, never handed to delegate_task.
                continue
            if derived[node_id].get("lost"):
                if not derived[node_id].get("lost_handoff") and int(last.get("lost", 0)) < limits.max_lost_reoffers:
                    nodes.append(node_id)
            elif now - (_number(last.get("handed_out_at")) or 0.0) > limits.stale_after_s:
                nodes.append(node_id)
    return sorted(nodes, key=lambda node_id: (order.get(node_id, 0), node_id))


def lost_for_good(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], *,
                  limits: Limits = DEFAULT_LIMITS) -> list[str]:
    """Nodes whose child a restart ended after ``limits.max_lost_reoffers`` offers (`MAX_LOST_REOFFERS` by default):
    not offered again; the parent settles them."""
    return [str(node["id"]) for node in record["nodes"] if derived[str(node["id"])].get("lost")
            and derived[str(node["id"])]["state"] == "handed_out"
            and not derived[str(node["id"])].get("lost_handoff")
            and int(node["attempts"][-1].get("lost", 0)) >= limits.max_lost_reoffers]


def stopped_nodes(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """The nodes whose child the person stopped and that wait for their resume, in record order."""
    return [str(node["id"]) for node in record["nodes"] if derived[str(node["id"])]["state"] == STOPPED]


def paused_say(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> str:
    """What the parent is told of a run the person holds, or of nodes they stopped; ``""`` when neither."""
    stopped = stopped_nodes(record, derived)
    one = len(stopped) == 1
    named = f"{'node' if one else 'nodes'} {', '.join(stopped)}"
    if record.get("paused_at") is not None and record.get("cancelled_at") is None:
        held = f" ({named} stopped mid-work)" if stopped else ""
        return (f"The person paused this run{held}: nothing is handed out and nothing is dispatched until they "
                f"resume it with {RESUME_HOW}. Do not dispatch, redo or work around it, and do not cancel it; settle "
                "only a node whose child came back on its own. If they ask you to continue, say that key.")
    if stopped:
        return (f"The person stopped the child of {named}: {'it is' if one else 'they are'} neither accepted nor "
                f"failed, and {'is' if one else 'are'} not offered again until they resume with {RESUME_HOW}. Do not "
                f"settle, repair or redo {'it' if one else 'them'}; the rest of the run goes on.")
    return ""


def _subagent_ids(value: object) -> list[str]:
    """``value`` as a list of plausible subagent ids: short one-line strings, in order, each once."""
    found: list[str] = []
    for item in value if isinstance(value, (list, tuple)) else []:
        if (isinstance(item, str) and 0 < len(item) <= MAX_SUBAGENT_ID_CHARS and not _CONTROL.search(item)
                and item not in found):
            found.append(item)
    return found


def _ask_stop(attempt: dict[str, Any], targets: Sequence[str], now: float) -> None:
    """Record on an open attempt that the person asked to stop ``targets``. The first ask's time stands: a child
    named later started after it, so its stop is after it too."""
    asked = attempt.get("stop_asked")
    at = _number(asked.get("at")) if isinstance(asked, Mapping) else None
    merged = stop_targets(attempt)
    merged.extend(target for target in targets if target not in merged)
    attempt["stop_asked"] = {"at": now if at is None else at, "children": merged[-MAX_STOP_TARGETS:]}


def _live_children(children: Sequence[Mapping[str, Any]]) -> list[str]:
    """The subagent ids among ``children`` that may still be running: no stop, not ended by a restart, and not one
    Hermes holds for its own resume (no interrupt reaches that one)."""
    return [str(child["subagent_id"]) for child in children
            if child.get("subagent_id") and not isinstance(child.get("stop"), Mapping) and not child.get("lost")
            and not isinstance(child.get("waiting_resume"), Mapping)]


def pause(record: dict[str, Any], children: Sequence[Mapping[str, Any]], now: float, *,
          also: Mapping[str, object] | None = None) -> dict[str, Any]:
    """Hold the run for the person and record which children they asked to stop. Stops nothing: the caller asks
    Hermes to interrupt the children this returns, after the record is written.

    The children are this run's own and no other's: every ledger child bound to one of its nodes that may still be
    running, and the ones ``also`` names per node id (children the TUI knows that have not started yet, so the ledger
    does not hold them). Each open attempt no coding owner and no parent lane holds records the ask (``stop_asked``),
    with no child when none took it yet. Pausing a paused run names and records the children again, so one that
    started since can be stopped too. Returns ``children`` as ``[{node, subagent_id}]``, ``resuming`` (nodes whose
    child Hermes will resume on its own, which no interrupt reaches) and ``already``.
    """
    if record.get("cancelled_at") is not None:
        raise DagRefusal("run_cancelled", "The run was cancelled; there is nothing to pause.")
    derived = derive(record, children, now)
    if run_state(record, derived) in FINISHED_STATES:
        raise DagRefusal("run_finished", "The run is over; there is nothing to pause.")
    bound = bound_children(children, str(record["run"]))
    named = also if isinstance(also, Mapping) else {}
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for node in record["nodes"]:
        node_id = str(node["id"])
        targets = _live_children(bound.get(node_id, []))
        targets.extend(target for target in _subagent_ids(named.get(node_id)) if target not in targets)
        attempts = node.get("attempts") or []
        last = attempts[-1] if attempts else None
        if (isinstance(last, dict) and attempt_open(last) and last.get("lane") not in ("fanout", "parent")
                and derived[node_id]["state"] in ("handed_out", "running")):
            _ask_stop(last, targets, now)
        for target in targets:
            if target not in seen:
                seen.add(target)
                found.append({"node": node_id, "subagent_id": target})
    already = record.get("paused_at") is not None
    if not already:
        record["paused_at"] = now
    record["updated_at"] = now
    return {"children": found, "already": already,
            "resuming": [str(node["id"]) for node in record["nodes"] if derived[str(node["id"])].get("waiting_resume")]}


def mark_stop(record: dict[str, Any], children: Sequence[Mapping[str, Any]], node_id: str, subagent_id: object,
              now: float) -> None:
    """Record that the person asked to stop one child of one node, before the TUI asks Hermes to interrupt it.

    Refused, and nothing recorded, when the node has no attempt out, when the ledger holds that child under another
    node or run, or when it already stopped: a stop Hermes observed before the ask is never the person's. A child the
    ledger does not hold yet (one still queued) is recorded, so its stop is read as theirs once it starts.
    """
    if record.get("cancelled_at") is not None:
        raise DagRefusal("run_cancelled", "The run was cancelled; nothing in it is out.")
    nodes = {str(node["id"]): node for node in record["nodes"]}
    if node_id not in nodes:
        raise DagRefusal("unknown_node", f"Node {node_id} is not in run {record['run']}.")
    targets = _subagent_ids([subagent_id])
    if not targets:
        raise DagRefusal("invalid_subagent", "Name the child to stop.")
    attempts = nodes[node_id].get("attempts") or []
    last = attempts[-1] if attempts else None
    state = derive(record, children, now)[node_id]["state"]
    if not isinstance(last, dict) or not attempt_open(last) or state not in ("handed_out", "running"):
        raise DagRefusal("node_not_out", f"Node {node_id} has no child running; there is nothing to stop.")
    known = [child for child in children if child.get("subagent_id") == targets[0]]
    mine = [child for child in bound_children(children, str(record["run"])).get(node_id, [])
            if child.get("subagent_id") == targets[0]]
    if known and not mine:
        raise DagRefusal("child_not_bound", f"That child does not run node {node_id}.")
    if mine and targets[0] not in _live_children(mine):
        raise DagRefusal("child_not_running", f"Node {node_id}'s child is not running; there is nothing to stop.")
    _ask_stop(last, targets, now)
    record["updated_at"] = now


def resume(record: dict[str, Any], children: Sequence[Mapping[str, Any]], now: float) -> dict[str, Any]:
    """The person's resume: lift the pause, and close each attempt they stopped so its node goes out again.

    Closed with the internal outcome `STOPPED` (no failure: `_root_failures` and `retry_count` do not read it): an
    attempt whose child the person stopped (`stopped_by_person`), and one the pause found out with no child that
    still has none, so it is offered at once and not after the stale mark. Every child the ledger holds for such a
    node joins the attempt's ``stop_asked``, which the next attempt will not bind (`_barred_children`). Left as it
    is: a node whose child was asked to stop and has not reported it (``stopping``; it reads `STOPPED` once it does,
    and waits for another resume), one Hermes holds for its own resume, and anything on the failure path. Returns
    ``redo`` as ``[(node id, the closed attempt's number)]``, ``stopping`` and ``was_paused``.
    """
    if record.get("cancelled_at") is not None:
        raise DagRefusal("run_cancelled", "The run was cancelled; it cannot be resumed.")
    derived = derive(record, children, now)
    bound = bound_children(children, str(record["run"]))
    redo: list[tuple[str, int]] = []
    stopping: list[str] = []
    for node in record["nodes"]:
        node_id = str(node["id"])
        attempts = node.get("attempts") or []
        last = attempts[-1] if attempts else None
        if not isinstance(last, dict) or not attempt_open(last) or not isinstance(last.get("stop_asked"), Mapping):
            continue
        info = derived[node_id]
        # Out with no child: the parent's turn was stopped before it dispatched the node, or the child was queued
        # and its interrupt left no ledger row. Either way nothing runs for it, so it goes out again.
        idle = (info["state"] == "handed_out" and last.get("lane") not in ("fanout", "parent")
                and not info.get("waiting_resume"))
        if info["state"] == STOPPED or idle:
            _ask_stop(last, [str(child["subagent_id"]) for child in bound.get(node_id, []) if child.get("subagent_id")],
                      now)
            dag_workspace.discard(record, last)
            last.update(settled_at=now, outcome=STOPPED, reason=STOPPED_REASON, provider_error=False)
            redo.append((node_id, int(last.get("n") or len(attempts))))
        elif info["state"] == "running":
            stopping.append(node_id)
    was_paused = record.pop("paused_at", None) is not None
    if not was_paused and not redo:
        raise DagRefusal("nothing_to_resume", "This run is not paused and no node of it was stopped by the person.")
    record["updated_at"] = now
    return {"redo": redo, "stopping": stopping, "was_paused": was_paused}


def opened_at(attempt: Mapping[str, Any]) -> float:
    """When the attempt first went out. Offering a node again moves ``handed_out_at`` but not this, so a node that
    keeps being offered and never taken still shows how long it has been open."""
    return _number(attempt.get("opened_at")) or _number(attempt.get("handed_out_at")) or 0.0


def open_for(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], now: float) -> dict[str, float]:
    """Seconds each open node (handed out, running, or returned and not settled) has been open, by node id."""
    return {str(node["id"]): max(0.0, now - opened_at(node["attempts"][-1])) for node in record["nodes"]
            if derived[str(node["id"])]["state"] in OPEN and node.get("attempts")}


def stuck(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], now: float, *,
          limits: Limits = DEFAULT_LIMITS) -> list[tuple[str, float]]:
    """Open nodes past ``limits.stuck_after_s``, oldest first, as ``(node id, seconds open)``; none when the mark is 0.

    Left out: a node whose child a restart ended (offered again, or settled past the bound, on its own line), one
    whose child Hermes will resume (a usage limit can hold it for hours), and one exported to a coding owner or
    left to the parent, which no delegate_task child runs.
    """
    if limits.stuck_after_s <= 0 or record.get("paused_at") is not None:
        return []  # a run the person holds is open because they said so, not because a child went quiet
    lanes = {str(node["id"]): (node.get("attempts") or [{}])[-1].get("lane") for node in record["nodes"]}
    found = [(node_id, age) for node_id, age in open_for(record, derived, now).items()
             if age > limits.stuck_after_s and not derived[node_id].get("lost")
             and not derived[node_id].get("waiting_resume")
             and lanes[node_id] not in ("fanout", "parent")]
    return sorted(found, key=lambda item: (-item[1], item[0]))


def _clock(epoch: float) -> str:
    """``HH:MM`` local time, as Hermes writes a resume time."""
    return time.strftime("%H:%M", time.localtime(epoch))


def age_text(seconds: float) -> str:
    """``9h 12m``, ``45m``, ``1h``: whole minutes, never under one."""
    minutes = max(1, int(seconds // 60))
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes}m"
    return f"{hours}h {minutes}m" if minutes else f"{hours}h"


def stuck_say(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
              found: Sequence[tuple[str, float]], limits: Limits = DEFAULT_LIMITS) -> str:
    """What the parent is told about stuck nodes: which, for how long, and what to check. ``""`` for none.

    A node no child took, one whose child still runs, and one whose child came back unsettled each get their own
    sentence, because each has a different thing to check.
    """
    mark = age_text(limits.stuck_after_s)
    by_state: dict[str, list[str]] = {"handed_out": [], "running": [], "returned": []}
    for node_id, age in found:
        by_state[str(derived[node_id]["state"])].append(f"{node_id} ({age_text(age)})")
    parts = []
    for state, named in by_state.items():
        if not named:
            continue
        one = len(named) == 1
        head = f"{'Node' if one else 'Nodes'} {', '.join(named)}"
        it, each = ("it", "it") if one else ("them", "each")
        if state == "handed_out":
            parts.append(
                f"{head} {'has' if one else 'have'} been out past the {mark} stuck mark with no child taking "
                f"{it}: the delegate_task call did not start one (a refused route does that). Dispatch the call "
                f"ready returns for {it}, or settle {each} failed if the route cannot run.")
        elif state == "running":
            parts.append(
                f"{head} {'has' if one else 'have'} run past the {mark} stuck mark: run delegate_task action=list, "
                f"and settle {each} failed and repair when no child of {it} is live there.")
        else:
            parts.append(
                f"{head} came back but {'is' if one else 'are'} still not settled past the {mark} stuck mark: read "
                f"{'its handoff' if one else 'each handoff'} and settle {each}.")
    return " ".join(parts)


def running_children(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
                     now: float) -> list[dict[str, Any]]:
    """Nodes with a live child: id, label, subagent id and seconds open, in record order.

    Cancel names these so the parent can stop each one instead of losing track
    of it: a cancelled record never settles them, and their results land in no
    handoff the run reads.
    """
    ages = open_for(record, derived, now)
    rows = []
    for node in record["nodes"]:
        node_id = str(node["id"])
        if derived[node_id]["state"] != "running":
            continue
        child = derived[node_id].get("child") or {}
        if not isinstance(child, Mapping) or isinstance(child.get("stop"), Mapping):
            continue
        subagent = child.get("subagent_id")
        if not subagent:
            continue
        rows.append({"id": node_id, "label": str(node["label"]), "subagent_id": str(subagent),
                     "open_for_s": int(ages.get(node_id, 0.0))})
    return rows


def resume_handle_for(attempts: Sequence[Mapping[str, Any]]) -> str:
    """The process identity a new attempt must resume, or ``""`` for fresh work.

    A park hands its ``handle`` to the wake attempt, and a provider-error retry
    replaces that attempt without ending the wait, so it inherits the attempt's
    ``resume_handle``. Only the immediately previous attempt is read: once a
    resumed attempt settles accepted, failed or blocked, its handle dies with it
    and later work on the node (a repair re-run, for instance) starts fresh
    instead of checking an unrelated old process.
    """
    if not attempts:
        return ""
    previous = attempts[-1]
    if previous.get("outcome") == "parked":
        return str(previous.get("handle") or "")
    if previous.get("outcome") in ("retry", STOPPED):
        # The person's stop replaces the attempt without ending the wait either.
        return str(previous.get("resume_handle") or "")
    return ""


def _past_stops(attempts: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """``attempts`` without the latest ones the person stopped: what the next attempt follows on from."""
    kept = list(attempts)
    while kept and kept[-1].get("outcome") == STOPPED:
        kept.pop()
    return kept


def on_fallback(attempts: Sequence[Mapping[str, Any]]) -> bool:
    """Whether a new attempt goes out on the route's fallback: the attempt it follows closed on a provider error.

    An attempt the person stopped is looked past, so a node on its fallback stays there, and one on its first route
    does not move to the fallback because the person paused it.
    """
    kept = _past_stops(attempts)
    return bool(kept) and kept[-1].get("outcome") == "retry"


def _barred_children(attempts: Sequence[Mapping[str, Any]]) -> list[str]:
    """The children a new attempt must not bind: the ones of the attempts the person stopped right before it."""
    barred: list[str] = []
    for item in attempts[len(_past_stops(attempts)):]:
        barred.extend(target for target in stop_targets(item) if target not in barred)
    return barred[-MAX_STOP_TARGETS:]


def hand_out(node: dict[str, Any], derived_state: str, now: float, *, lost: bool = False, token: bool = False,
             omh_home: Path | None = None, record: dict[str, Any] | None = None,
             read_workspace: dag_workspace.Reader | None = None) -> dict[str, Any]:
    """Write-ahead: the attempt exists before its goal leaves this tool, so a marker always finds it.

    ``lost``: the attempt is offered again because a restart ended its child, which the attempt counts.
    ``token`` (`wants_token`): a new attempt gets a random token its criterion lines must carry, so no line written
    for another attempt, earlier or later, counts for it. Offering the same attempt again keeps its token.
    """
    attempts = node.setdefault("attempts", [])
    selected = resolve_identity(str(node["identity"]), omh_home) if node.get("identity") else None
    if node.get("identity"):
        if selected is None:
            raise DagRefusal("identity_unavailable", "The selected identity is missing, disabled or ambiguous.")
        digest = selected["fingerprint"]["digest"]
        if any(item.get("identity_digest") and item["identity_digest"] != digest for item in attempts):
            raise DagRefusal("identity_config_changed", "The selected identity changed since this node was prepared.")
    if derived_state == "handed_out" and attempts:
        attempts[-1].setdefault("opened_at", attempts[-1].get("handed_out_at"))
        attempts[-1]["handed_out_at"] = now
        attempts[-1]["stage"] = "dispatched"
        attempts[-1]["reoffered"] = int(attempts[-1].get("reoffered", 0)) + 1
        if lost:
            attempts[-1]["lost"] = int(attempts[-1].get("lost", 0)) + 1
        return attempts[-1]
    attempt = {"n": len(attempts) + 1, "handed_out_at": now, "stage": "dispatched", "fallback": on_fallback(attempts),
               "settled_at": None, "outcome": "", "reason": "", "provider_error": False}
    handle = resume_handle_for(attempts)
    if handle:
        attempt["resume_handle"] = handle
    barred = _barred_children(attempts)
    if barred:
        attempt["not_children"] = barred
    if token:
        attempt["token"] = secrets.token_hex(ATTEMPT_TOKEN_BYTES)
    if selected is not None:
        attempt.update(identity=selected["reference"], identity_digest=selected["fingerprint"]["digest"])
    attempts.append(attempt)
    if record is not None and read_workspace is not None:
        dag_workspace.begin(record, node, attempt, read_workspace)
    return attempt


def reads_for(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], node: Mapping[str, Any]) -> list[str]:
    """The nodes whose handoff files ``node`` reads: its parents, a repaired parent replaced by its latest repair group."""
    groups = record.get("repairs") or {}
    reads: list[str] = []
    for parent in node["depends_on"]:
        if derived.get(parent, {}).get("state") == "repaired" and groups.get(parent):
            reads.extend(groups[parent][-1])
        else:
            reads.append(parent)
    return reads


def read_handoff_path(record: Mapping[str, Any], omh_home: Path, node_id: str) -> str:
    """Where a dependent reads ``node_id``'s handoff: the earlier run's file for a carried node, else its own."""
    node = next((item for item in record["nodes"] if str(item["id"]) == node_id), None)
    last = (node.get("attempts") or [None])[-1] if node is not None else None
    if isinstance(last, Mapping) and last.get("outcome") == CARRIED and isinstance(last.get("carried_from"), Mapping):
        return str(last["carried_from"]["handoff"])
    return node_handoff(record, omh_home, node_id)


def _fit(items: Sequence[str], limit: int, sep: str) -> tuple[list[str], int]:
    """The leading ``items`` whose ``sep`` join fits ``limit`` (the first always), and how many were left out."""
    shown = list(items[:1])
    for item in items[1:]:
        if len(sep.join([*shown, item])) > limit:
            break
        shown.append(item)
    return shown, len(items) - len(shown)


def _producer_focus(record: Mapping[str, Any], node: Mapping[str, Any], preceding: set[str]) -> list[str]:
    """``- id: focus`` for each producer a verify node follows (and their repairs) that was given a review focus, in
    run order. The verify node's own focus is its task's first line, so it is not listed here again."""
    holders = preceding | {str(node["id"])}
    return [f"- {item['id']}: {item['review_focus']}" for item in record["nodes"]
            if item.get("review_focus") and str(item["id"]) != str(node["id"]) and is_producer(item)
            and (str(item["id"]) in preceding or item.get("repairs") in holders)]


def _producer_scopes(record: Mapping[str, Any], node: Mapping[str, Any], preceding: set[str]) -> str:
    """``id: path, path; ...`` for the producers a verify node follows (and their repairs, and its own), cut at
    `SCOPE_MAP_CHARS` on whole paths and producers. A scope never identifies the actual writer."""
    holders = preceding | {str(node["id"])}
    rows = []
    for item in record["nodes"]:
        if is_producer(item) and (str(item["id"]) in preceding or item.get("repairs") in holders):
            paths, left = _fit(item["write_scope"], SCOPE_MAP_CHARS, ", ")
            rows.append(f"{item['id']}: {', '.join(paths)}" + (f" (+{left} more paths)" if left else ""))
    shown, left = _fit(rows, SCOPE_MAP_CHARS, "; ")
    return "; ".join(shown) + (f"; (+{left} more producers)" if left else "")


def _leftovers_line(record: Mapping[str, Any], node: Mapping[str, Any]) -> str:
    """A repair that writes starts from what earlier attempts left on disk (no rollback: the worktree is shared)."""
    root = _root(node)
    earlier = {root}
    for group in (record.get("repairs") or {}).get(root, [])[:max(0, int(node.get("cycle") or 1) - 1)]:
        earlier.update(group)
    paths = sorted({path for item in record["nodes"] if str(item["id"]) in earlier for path in item["write_scope"]})
    # `shlex.quote` is POSIX shell quoting; a Windows shell reads those quotes differently.
    shown, left = _fit([shlex.quote(path) for path in paths or node["write_scope"]], LEFTOVER_PATHS_CHARS, " ")
    more = f" (+{left} more paths)" if left else ""
    check = (f"if this is a git checkout, inspect `git status --short -- {' '.join(shown)}`{more} and "
             "`git diff HEAD` on the same paths")
    if not paths:  # the failed root declared no scope (a verify node): earlier nodes' edits sit in this one's
        return (f"Files in your SCOPE may already carry earlier nodes' edits: {check} before editing; keep what is "
                "right, undo what is wrong in your SCOPE.")
    return (f"The failed attempt's edits may still be on disk: {check} (or the files its handoff reported) before "
            "editing; keep what is right, undo what is wrong in your SCOPE.")


def stopped_handoff_name(node_id: str, attempt: int) -> str:
    """The file a stopped attempt's partial report is set aside as, beside the node's handoff (`resume`)."""
    return f"{node_id}.stopped-{attempt}.md"


def _stopped_line(record: Mapping[str, Any], node: Mapping[str, Any], stopped: Mapping[str, Any],
                  omh_home: Path) -> str:
    """What a fresh attempt is told when the person stopped the one before it: nothing of that attempt was accepted
    and nothing was rolled back, so it looks before it writes and repeats no side effect."""
    handoff = node_handoff(record, omh_home, str(node["id"]))
    # `shlex.quote` is POSIX shell quoting; a Windows shell reads those quotes differently.
    shown, left = _fit([shlex.quote(path) for path in node["write_scope"]], LEFTOVER_PATHS_CHARS, " ")
    more = f" (+{left} more paths)" if left else ""
    look = (f"if this is a git checkout, inspect `git status --short -- {' '.join(shown)}`{more} and `git diff HEAD` "
            "on the same paths" if shown else "look at what your SCOPE holds now")
    # Only a handoff on this host is ever set aside (`dag_tool.set_aside_handoff`), after the resume was recorded:
    # whether it was is read from the file being there, the one thing this module reads of a handoff.
    aside = Path(handoff).with_name(stopped_handoff_name(str(node["id"]), int(stopped.get("n") or 0)))
    if not record.get("handoff_root") and aside.is_file() and not aside.is_symlink():
        report = f"Its partial report is at {aside}: read it for what was done, not as a result."
    else:
        report = (f"If {handoff} is already there it is that attempt's partial report: read it for what was done, "
                  "then replace it with your own.")
    return ("The person stopped this node's earlier attempt mid-work. Nothing of it was accepted and nothing was "
            f"rolled back, so its edits may be on disk half done: before you change anything, {look}. {report} Keep "
            "what is right, finish or redo the rest, and do not repeat a side effect that already happened (a commit, "
            "a push, a migration, a message sent): check for it first. Then run VERIFY yourself; nothing the stopped "
            "attempt reported counts.")


def task_for(
    record: Mapping[str, Any], node: Mapping[str, Any], omh_home: Path, derived: Mapping[str, Mapping[str, Any]],
    *, hand_back: bool = True,
) -> dict[str, str]:
    """One `delegate_task` task: the marked goal, and the node's prompt with where to write and read handoffs.

    ``hand_back``: whether the node is told to hand a long wait back (`LONG_WAIT_LINE`). Not in a one-shot session:
    it ends with its turn, so a park there has no later turn to resume in and the child waits as it did before.

    The run-wide block (the run goal and the scope rule, the same bytes for every node) comes first and the node's own
    block after it, so sibling tasks of one run start with the same bytes and a provider prompt cache can serve that
    prefix.
    """
    run = str(record["run"])
    head: list[str] = []
    goal = record.get("goal")
    if isinstance(goal, str) and goal.strip():
        head.extend([
            f"Run goal (saved):\n{goal}\n",
            "The run goal is acceptance context, not permission to widen your SCOPE.",
            "",
        ])
    criteria = run_criteria(record)
    if criteria:
        # Every node reads what the verify node will judge the run by, not only the verify node: a builder that never
        # saw them finds out from a failed check, a repair group and a second verify later.
        head.extend([CRITERIA_HEAD_LINE, *(f"- {item['id']}: {item['text']}" for item in criteria), ""])
    # Only lines that are the same bytes for every node of the run, whatever its role, scope or attempts; a line
    # some nodes get and others do not belongs to the node block, or siblings part at that line.
    head.append("Stay inside your SCOPE: other parts of this run work at the same time. If you cannot finish, "
                "say plainly that you are blocked and why; do not report blocked work as done.")
    lines = [expand_handoffs(str(node["prompt"]), record, node, omh_home), ""]
    if node.get("review_focus"):
        lines.extend([f"{REVIEW_FOCUS_PREFIX}{node['review_focus']}", ""])
    contract = contract_lines(node)
    if contract:
        lines.extend([*contract, ""])
    attempts = node.get("attempts") or []
    if attempts and attempts[-1].get("resume_handle"):
        lines.extend([f"Resume the still-running wait: {attempts[-1]['resume_handle']}. "
                      "Check its result before starting any replacement work. What the earlier attempt left to do "
                      f"is in the handoff at {node_handoff(record, omh_home, str(node['id']))}: read it first, and "
                      "when you finish, write the handoff again, keeping what that attempt reported and dropping "
                      f"its `{PARKED_PREFIX}` line (a handoff that still has one is not accepted).", ""])
    if len(attempts) > 1 and attempts[-2].get("outcome") == STOPPED:
        lines.extend([_stopped_line(record, node, attempts[-2], omh_home), ""])
    # A provider-error retry replaces the attempt it follows, and so does the person's stop, so the brief looks past
    # both to the escalated one.
    closed = [item for item in attempts if item.get("outcome") and item.get("outcome") not in ("retry", STOPPED)]
    if closed and closed[-1].get("outcome") == "escalated":
        escalated = closed[-1]
        question = str(escalated.get("reason") or "").rstrip()
        # The question ends the sentence: add a full stop only when it carries no end mark of its own.
        stop = "" if question.endswith((".", "?", "!")) else "."
        lines.extend([f"Escalated from {escalated.get('escalated_from')} to {escalated.get('escalated_to')}. The "
                      f"previous attempt stopped on this question: {question}{stop} Read its handoff at "
                      f"{node_handoff(record, omh_home, str(node['id']))} for what it found, decide the question, "
                      "then do the task.", ""])
    cycle = int(node.get("cycle") or 0)
    if cycle >= REPLAN_CYCLE:
        root = _root(node)
        cap = repair_limit(record)
        earlier = {root}
        for group in (record.get("repairs") or {}).get(root, [])[:max(0, cycle - 1)]:
            earlier.update(group)
        failures = [
            (str(item["id"]), attempt)
            for item in record["nodes"] if str(item["id"]) in earlier
            for attempt in item.get("attempts") or [] if attempt.get("outcome") in ("failed", "blocked")
        ]
        failures.sort(key=lambda row: _number(row[1].get("settled_at")) or 0.0)
        recent = [
            (f"{attempt['outcome']} {node_id} attempt {attempt.get('n', 1)}: ",
             " ".join(str(attempt.get("reason") or "").split()),
             " (provider error)" if attempt.get("provider_error") else
             " (interrupted child)" if attempt.get("child_interrupted") else "")
            for node_id, attempt in failures[-6:]
        ]
        intro = (
            f"Re-plan: last repair cycle for {root}. Earlier failures (newest last):"
            if cycle == cap else
            f"Re-plan: repair cycle {cycle} of {cap} for {root}. Earlier failures (newest last):"
        )
        strategy_note = f"Changed strategy: {node['strategy']}" if node.get("strategy") else ""
        guidance = (
            "Do not retry the same approach; before editing, write two or three approaches that differ in kind "
            "into the handoff, rule out what the failures refute, and take the one that remains. "
            "Read earlier handoffs (<node id>.md beside your handoff) for evidence (test ids, errors, measurements), "
            "not for their plan. If every listed failure is an infrastructure cut (provider error, interrupted child), "
            "retrying the same approach is right; say so in the handoff."
        )
        # Keep the latest six identities, flags and a reason excerpt even for a long strategy.
        # The intro and guidance each end in a newline, followed by one blank line before Handoff.
        room = 1200 - len(intro) - len(guidance) - 3 - sum(
            len(prefix) + len(flag) + 1 for prefix, _, flag in recent
        )
        if strategy_note:
            available = max(0, room - 1 - 12 * len(recent))
            if len(strategy_note) > available:
                strategy_note = strategy_note[:available - 1] + "…" if available else ""
            room -= len(strategy_note) + 1
        reason_limit = max(0, room // max(1, len(recent)))
        evidence = [prefix + (reason if len(reason) <= reason_limit else reason[:max(0, reason_limit - 1)] + "…") + flag
                    for prefix, reason, flag in recent]
        lines.extend([intro, *evidence, *([strategy_note] if strategy_note else []), guidance, ""])
    lines.extend([
        f"Handoff: before you stop, write your report to {node_handoff(record, omh_home, str(node['id']))}: "
        "what you did, the files you changed, what VERIFY showed, and anything still open. The parent reads that "
        "file and your final message.",
        *([] if parks_left(node) and not hand_back else
          [LONG_WAIT_LINE if parks_left(node) else NO_PARK_LEFT_LINE]),
    ])
    if node["depends_on"]:
        reads = ", ".join(read_handoff_path(record, omh_home, parent) for parent in reads_for(record, derived, node))
        lines.append(f"Read first: {reads}. A missing file means that part did not finish: stop and say so.")
    if is_verification(node):
        parents = {str(item["id"]): item["depends_on"] for item in record["nodes"]}
        preceding = ancestors(str(node["id"]), parents)
        for baseline in record["nodes"]:
            if str(baseline["id"]) in preceding and is_baseline(baseline):
                lines.append(f"Baseline: Read {read_handoff_path(record, omh_home, str(baseline['id']))}. Exempt only a "
                             "failure it lists that you re-ran here with the same test id and assertion/error "
                             "signature, under a comparable command and environment at the pinned base and candidate "
                             "revisions; report it as pre-existing. A same-id failure that changed, missing evidence, "
                             "skipped or reduced coverage, collection/execution/exit errors, and security or mandatory "
                             "gates are never exempt: fail them. A baseline list does not make an unmet full-suite-green "
                             "goal done.")
        lines.append("Check the complete run goal, not only this node's local VERIFY. "
                     "Name each unmet or unobserved goal criterion; producer claims are not verification evidence.")
        focus = _producer_focus(record, node, preceding)
        if focus:
            lines.extend(["Review focus the producers were given (judge their work on these too):", *focus])
        carried = [str(item["id"]) for item in record["nodes"]
                   if str(item["id"]) in preceding and derived[str(item["id"])]["state"] == CARRIED]
        if carried:
            lines.append(f"Carried from run {record.get('carried_from')} without running again: {', '.join(carried)}. "
                         "Check their work as you check the rest; an earlier run's acceptance is no evidence here.")
        if criteria:
            # The engine reads these lines from the handoff (`criterion_statuses`); a criterion without one is unobserved.
            token = attempt_token(node)
            lines.extend([
                "Goal criteria:",
                *(f"- {item['id']}: {item['text']}" for item in criteria),
                *check_instructions(record),
                "In the handoff, write one line per criterion, each at the start of a line, with one status word:",
                f"CRITERION <id> #{token}: met | unmet | unobserved - <the command you ran and what it showed>",
                f"`#{token}` is this attempt's mark: a line without it, or with another, does not count. `met` needs "
                "that evidence after the dash. `unmet` means you ran the check and the outcome is not there; "
                "`unobserved` means the check could not run here, and the reason says why. Every criterion gets a "
                "line; one without a line counts as unobserved.",
            ])
        scopes = _producer_scopes(record, node, preceding)
        if scopes:
            lines.append("In the handoff, name for each failing check the producer whose declared write_scope holds "
                         f"its failing path, or `unattributed`: by declared scope, not proven cause. Scopes: {scopes}")
        if warning := dag_workspace.brief(record):
            lines.append(warning)
    if node.get("repairs") and node["write_scope"]:
        lines.append(_leftovers_line(record, node))
    if can_escalate(node):
        lines.append("If the task turns on a judgement you cannot settle with confidence (a design choice, a root "
                     "cause you cannot pin down), do not guess: before editing, write ESCALATE: <the question> and "
                     "what you found into the handoff, and stop.")
    if node["write_scope"] and not node.get("read_only"):
        # Parallel parts share the checkout's index and stash, so a whole-tree add or stash takes their files too.
        lines.append("Commit only your own SCOPE paths: stage them by name (`git add -- <paths>`), never `git add -A`, "
                     "`git add .` or `git commit -a`, and never `git stash`; the index and stash are shared with the "
                     "parallel parts.")
        if node_role(node) == DEFAULT_ROLE:
            lines.append(SHARED_MACHINE_LINE)
    # The marker ends the goal: Hermes previews each goal by its first 40 characters, and a person reads the label
    # there. It stays on the label's line, since Hermes prints `goal[:40]` as a one-line completion label.
    return {"goal": f"{node['label']} [dag:{run}/{node['id']}]", "context": "\n".join([*head, "", *lines])}


def retry_count(node: Mapping[str, Any]) -> int:
    """How many of the node's attempts since its last escalation ended in a provider-error retry: the index of its
    next model_map option. A new category starts from its first option."""
    attempts = list(node.get("attempts") or [])
    since = max((index for index, item in enumerate(attempts) if item.get("outcome") == "escalated"), default=-1)
    return sum(1 for item in attempts[since + 1:] if item.get("outcome") == "retry")


def can_escalate(node: Mapping[str, Any]) -> bool:
    """True when the node's category has a rung above it and it escalated fewer than `MAX_ESCALATIONS` times.

    A node pinned to an `identity` runs on that identity's own model chain whatever its category, so a climb would
    change only the label; such a node cannot escalate (the parent picks another identity instead)."""
    if node.get("identity"):
        return False
    return str(node.get("category")) in ESCALATION_LADDER and len(node.get("escalations") or []) < MAX_ESCALATIONS


def local_blocked(record: Mapping[str, Any], offered: Iterable[str], backend: Mapping[str, Any] | None) -> list[str]:
    """Offered nodes marked ``local`` that no local model can take now; they are held, never sent to another model.

    A local node runs only on a local option of Hermes' `model_map` backend
    (`category_local_options`), one per provider-error retry. Under any other
    backend, an unreadable one, or with every local option tried, OMH cannot
    tell where a child would run, so the node waits for the person.
    """
    nodes = {str(node["id"]): node for node in record["nodes"]}
    local_options = (backend or {}).get("local_options") or {}
    readable = str((backend or {}).get("backend") or "") == "model_map" and (backend or {}).get("status") == "read"
    blocked = []
    for node_id in offered:
        node = nodes[node_id]
        if not node.get("local"):
            continue
        identity = str(node.get("identity") or "")
        has_chain = bool(((backend or {}).get("identity_chains") or {}).get(identity))
        key = identity if has_chain else str(node["category"])
        identity_local = (backend or {}).get("identity_local_options") or {}
        source = identity_local if has_chain else local_options
        names = list(source.get(key) or []) if readable else []
        if retry_count(node) >= len(names):
            blocked.append(node_id)
    return blocked


def _call_route(
    category: str, fallback: bool, retries: int, backend: Mapping[str, Any] | None, local: bool = False,
    identity: str = ""
) -> tuple[dict[str, Any], str]:
    """The call's ``route`` and the model_map option its tasks carry (``""`` for none).

    Under `default` (or an unread backend: ``None``) the parent sets the
    route with `omh_delegate_route` as before. Under `model_map` the option
    goes on each task and no tool runs: a provider-error retry takes the
    category's next option. Any other backend gets nothing from OMH -- it
    never picks a `profile_routes` profile. A ``local`` call takes the
    category's local options only; `local_blocked` keeps a local node that
    has none out of every call.
    """
    name = str((backend or {}).get("backend") or "default")
    if name == "default":
        if identity:
            return {"tool": "omh_delegate_route", "action": "set", "category": category,
                    "identity": identity, "attempt": retries}, ""
        return {"tool": "omh_delegate_route", "action": "fallback" if fallback else "set", "category": category}, ""
    route: dict[str, Any] = {"backend": name, "category": category}
    if identity:
        route.update(identity=identity, attempt=retries)
    if local:
        route["local"] = True
    if name == "omh":  # `delegation_provider` reads the node off the goal's marker
        return {"backend": name, "status": "picked_in_code"}, ""
    if name != "model_map" or (backend or {}).get("status") != "read":
        route["status"] = "not_applied"
        return route, ""
    has_chain = bool(((backend or {}).get("identity_chains") or {}).get(identity))
    option_key = ("identity_local_options" if local else "identity_options") if has_chain else (
        "local_options" if local else "options")
    names = list(((backend or {}).get(option_key) or {}).get(identity if has_chain else category) or [])
    if retries < len(names):
        route.update(status="option_selected", option=names[retries])
        return route, names[retries]
    route["status"] = "options_exhausted" if names else "no_matching_option"
    return route, ""


def _releases(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], node_id: str) -> tuple[Any, ...]:
    """What ``node_id`` finishing lets start, as a key two nodes share only when nothing starts until both are done.

    The nodes still waiting that name it in ``depends_on``, and for a repair node its root and cycle: a root moves
    again only once its whole latest group is accepted (`derive`), so the members of one group release the same thing.
    """
    waiting = sorted(str(node["id"]) for node in record["nodes"]
                     if node_id in node["depends_on"] and derived[str(node["id"])]["state"] in ("waiting", "held"))
    node = next(item for item in record["nodes"] if str(item["id"]) == node_id)
    return (tuple(waiting), str(node.get("repairs") or ""), node.get("cycle") or 0)


def _apart(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]], chunk: Sequence[str]) -> list[list[str]]:
    """``chunk`` split by what each node releases (`_releases`), in the order its nodes came."""
    parts: dict[tuple[Any, ...], list[str]] = {}
    for node_id in chunk:
        parts.setdefault(_releases(record, derived, node_id), []).append(node_id)
    return list(parts.values())


def native_budget(record: Mapping[str, Any]) -> dict[str, int] | None:
    """Count the run's native delegate handouts from its write-ahead attempts, even after a restart.

    A reoffer hands out another task. Closed attempts are charged once per handout,
    including failed ones. A child running, lost or awaiting settlement still holds
    its unit. Parent work, external exports and carried nodes consume none.
    """
    budget = record.get("native_budget")
    if not budget:
        return None
    settled = reserved = verification = 0
    for node in record["nodes"]:
        for attempt in node["attempts"]:
            # An old handout can later return to the parent lane on one-shot exhaustion.
            # Count the offers made, irrespective of where the attempt eventually closes.
            count = attempt.get("native_handouts", 0)
            if attempt_open(attempt):
                reserved += count
            else:
                settled += count
            if is_verification(node):
                verification += count
    remaining = max(0, budget["limit"] - reserved - settled)
    return {**budget, "reserved": reserved, "settled": settled, "remaining": remaining,
            "protected_for_verify": max(0, budget["verify_reserve"] - verification)}


_CallKey = tuple[str, bool, int, bool, str]
_Chunk = tuple[_CallKey, list[str]]
_AGE_PRIORITY_SECONDS = 180


DurationRoute = tuple[str, str, str]  # provider, wire model, reasoning effort


def _duration_key(node: Mapping[str, Any], backend: str, option: str, route: DurationRoute) -> tuple[Any, ...]:
    return (node["category"], node_role(node), bool(node.get("local")), str(node.get("identity") or ""),
            backend, option, route)


def _child_duration_route(child: Mapping[str, Any], first: Mapping[str, Any]) -> DurationRoute | None:
    """Prefer Hermes' returned route. A default route needs the original provider snapshot as well."""
    observed = child.get("observed_route")
    if isinstance(observed, Mapping):
        if (observed.get("fallback_activated") or observed.get("refused")
                or observed.get("backend") != (first.get("backend") or "default")):
            return None
        provider, model = observed.get("provider"), observed.get("model")
        if provider and model:
            return str(provider), str(model), str(observed.get("reasoning_effort") or "")
        return None
    saved = first.get("duration_route")
    routed = child.get("route")
    if (not first.get("backend") and isinstance(saved, list) and len(saved) == 3 and all(
            isinstance(part, str) for part in saved) and isinstance(routed, Mapping)
            and routed.get("wire_model") == saved[1] and (routed.get("reasoning_effort") or "") == saved[2]):
        return saved[0], saved[1], saved[2]
    return None


def _observed_durations(
    record: Mapping[str, Any], omh_home: Path, children: Sequence[Mapping[str, Any]], now: float,
) -> dict[tuple[Any, ...], list[float]]:
    """Child start to observed return only, under this session and workspace. No parent wait or retries."""
    samples: dict[tuple[Any, ...], list[float]] = {}
    workspace = record.get("workspace_root")
    if not workspace or record.get("backend") or not children:
        return samples
    seen: set[str] = set()
    session = str(record["session_id"])
    history = [record, *(old for old, _ in session_runs(omh_home, session) if old["run"] != record["run"])]
    for run in history:
        if run.get("session_id") != session or run.get("workspace_root") != workspace or run.get("backend"):
            continue
        bound = bound_children(children, str(run["run"]))
        for node in run["nodes"]:
            attempts = node.get("attempts") or []
            if len(attempts) != 1:
                continue
            first = attempts[0]
            if first.get("outcome") != "accepted" or first.get("lane") or "opened_at" in first or first.get("reoffered"):
                continue
            child = attempt_child(first, bound.get(node["id"], []))
            if not child or child.get("resumes") or not _observed_return(first, child) or first["settled_at"] > now:
                continue
            identifier = str(child.get("subagent_id") or "")
            stop = child.get("stop")
            end = stop["observed_at"] if isinstance(stop, Mapping) else child["exit_observed_at"]
            elapsed = end - child["started_at"]
            if not identifier or identifier in seen or not 0 < elapsed <= 86_400:
                continue
            seen.add(identifier)
            actual = _child_duration_route(child, first)
            if actual is None:
                continue
            key = _duration_key(node, str(first.get("backend") or "default"), str(first.get("option") or ""), actual)
            samples.setdefault(key, []).append(elapsed)
    return samples


def _schedule_calls(
    chunks: list[_Chunk], record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
    children: Sequence[Mapping[str, Any]], omh_home: Path, now: float, backend: Mapping[str, Any] | None,
    free_slots: int, mode: str, report: dict[str, Any], *, joined: bool, routes: Mapping[str, DurationRoute],
) -> list[_Chunk]:
    """Rank only already-eligible, immutable call groups. Replays and joined turns keep the old order."""
    report.update(mode=mode, applied=False, reason="no_slot_contention")
    if free_slots <= 0 or len(chunks) <= free_slots:
        if chunks and free_slots <= 0:
            report["reason"] = "no_free_slot"
        return chunks
    nodes = {node["id"]: node for node in record["nodes"]}
    pending = {key: node for key, node in nodes.items() if derived[key]["state"] in ("ready", "waiting")}
    candidates = [key for _, members in chunks for key in members]
    if joined or any(key not in pending or nodes[key]["attempts"] for key in candidates):
        report["reason"] = "joined_or_reoffered"
        return chunks
    from statistics import median

    samples = _observed_durations(record, omh_home, children, now)
    estimates: dict[str, float] = {}
    for key, node in pending.items():
        route, option = _call_route(node["category"], False, 0, backend, bool(node.get("local")),
                                    str(node.get("identity") or ""))
        backend_name = str(route.get("backend") or "default")
        expected = routes.get(option or node["category"])
        if not expected or (not option and (node.get("identity") or backend_name != "default")):
            report["reason"] = "unknown_model_route" if samples else "insufficient_or_variable_history"
            return chunks
        times = samples.get(_duration_key(node, backend_name, option, expected), [])
        # Reject sparse or unstable history. A mixed confidence ranking would penalize unobserved work.
        if len(times) < 3 or max(times) > 2 * min(times):
            report["reason"] = "insufficient_or_variable_history"
            return chunks
        estimates[key] = median(times)
    remaining = dag_core.remaining_seconds(estimates, {key: node["depends_on"] for key, node in pending.items()})
    if not remaining:
        report["reason"] = "no_path"
        return chunks
    ready_since: dict[str, float] = {}
    defined = _number(record.get("defined_at"))
    for key in candidates:
        stamps = [defined, *(_number((nodes[parent]["attempts"] or [{}])[-1].get("settled_at"))
                             for parent in nodes[key]["depends_on"])]
        if any(stamp is None or stamp > now for stamp in stamps):
            report["reason"] = "unknown_ready_time"
            return chunks
        ready_since[key] = max(stamp for stamp in stamps if stamp is not None)

    def priority(chunk: _Chunk) -> tuple[float, float]:
        oldest = min(ready_since[key] for key in chunk[1])
        if now - oldest >= _AGE_PRIORITY_SECONDS:
            return (0, oldest)
        return (1, -max(remaining[key] for key in chunk[1]))

    ranked = sorted(chunks, key=priority)
    changed = ranked[:free_slots] != chunks[:free_slots]
    report.update(reason="longest_remaining_path", applied=mode == "duration" and changed,
                  baseline=[members for _, members in chunks], proposed=[members for _, members in ranked],
                  remaining_s={key: round(remaining[key], 3) for key in candidates},
                  aged=[key for key in candidates if now - ready_since[key] >= _AGE_PRIORITY_SECONDS])
    return ranked if report["applied"] else chunks


def calls_for(
    record: dict[str, Any], derived: Mapping[str, Mapping[str, Any]], *, free_slots: int, per_call: int,
    omh_home: Path, now: float, skip: Iterable[str] = (), task_budget: int | None = None,
    backend: Mapping[str, Any] | None = None, limits: Limits = DEFAULT_LIMITS, separate: bool = False,
    read_workspace: dag_workspace.Reader | None = None, together: bool = False,
    children: Sequence[Mapping[str, Any]] = (), scheduling: dict[str, Any] | None = None,
    held_for_budget: list[str] | None = None, duration_routes: Mapping[str, DurationRoute] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Ready nodes as `delegate_task` calls, one per category (and route fallback), at most ``free_slots`` calls.

    ``together``: nodes of every category share a call, under a backend that picks each task's model itself.

    ``separate``: Hermes answers a call once, when its slowest task ends (``delegation.independent_completions``
    off, its default), so a node that shares a call with a longer one is settled late and the nodes waiting on it
    alone start late. With it, the nodes of one category go in calls of their own wherever they release different
    work (`_releases`), while free slots allow: as many parts of a call as fit get calls of their own and the rest
    stay together, so a split never holds a node this same call would have sent unsplit. Not in a one-shot session
    (``task_budget``), whose calls are joined in the turn that makes them.

    Returns the calls, whose nodes are now handed out in ``record``, and the
    ready nodes left for a later call because no slot was free, or because
    the calls already carry ``task_budget`` tasks in all (a one-shot session's
    children left: every task costs one, a re-offered node's too). ``skip``
    are nodes that go elsewhere (an external coding owner's export).
    ``backend`` is Hermes' delegation backend as `omh_dag` read it
    (``backend``, ``status``, and per-category model_map ``options``); see
    `_call_route`.
    """
    nodes = {str(node["id"]): node for node in record["nodes"]}
    skipped = set(skip)
    # Under model_map the option is the retry count's: nodes on different retries go in different calls.
    by_option = str((backend or {}).get("backend") or "") == "model_map"
    # A fast run's verify node is the parent's own turn (`parent_nodes`): never in a call, whatever the caller skips.
    skipped |= set(parent_nodes(record))
    # A local node no local model can take is never handed out, whatever the caller skips.
    skipped |= set(local_blocked(record, offerable(record, derived, now, limits=limits), backend))
    groups: dict[tuple[str, bool, int, bool, str], list[str]] = {}
    for node_id in offerable(record, derived, now, limits=limits):
        if node_id in skipped:
            continue
        node = nodes[node_id]
        fallback = on_fallback(node.get("attempts") or [])
        identity = str(node.get("identity") or "")
        selected = resolve_identity(identity, omh_home) if identity else None
        if identity and selected is None:
            raise DagRefusal("identity_unavailable", "The selected identity is missing, disabled or ambiguous.")
        retries = retry_count(node) if by_option or identity else 0
        if (selected and selected["model_chain"] and not by_option
                and retries >= len(selected["model_chain"])):
            raise DagRefusal("identity_chain_exhausted", "This node has tried every entry in its identity chain.")
        key = (str(node["category"]), fallback, retries, bool(node.get("local")), identity)
        groups.setdefault(("", False, 0, False, identity) if together else key, []).append(node_id)
    calls: list[dict[str, Any]] = []
    held: list[str] = []
    size = max(1, per_call)
    left = None if task_budget is None else max(0, task_budget)
    planned = {key: [members[start:start + size] for start in range(0, len(members), size)]
               for key, members in groups.items()}
    if separate and task_budget is None:
        # Each extra call takes a slot, so a chunk gives up only as many parts as still fit beside every call
        # planned so far, and the parts left over stay in one call: nothing this `ready` would have sent is held.
        # The slots are the session's (`dag_tool.free_slots`): a split can take one another run's `ready` would
        # have found free, as a run with more categories always could.
        spare = max(0, free_slots - sum(len(chunks) for chunks in planned.values()))
        for key, chunks in planned.items():
            split: list[list[str]] = []
            for chunk in chunks:
                parts = _apart(record, derived, chunk)
                extra = min(len(parts) - 1, spare)
                spare -= extra
                split.extend(parts[:extra])
                split.append([node_id for part in parts[extra:] for node_id in part])
            planned[key] = split
    plan = list(planned.items())
    if limits.schedule in ("shadow", "duration"):
        ordered = _schedule_calls(
            [(key, chunk) for key, chunks in plan for chunk in chunks], record, derived, children,
            omh_home, now, backend, free_slots, limits.schedule, scheduling if scheduling is not None else {},
            joined=together or task_budget is not None, routes=duration_routes or {})
        plan = [(key, [chunk]) for key, chunk in ordered]
    budget = native_budget(record)
    for (category, fallback, retries, local, identity), chunks in plan:
        route, option = _call_route(category, fallback, retries, backend, local, identity)
        if identity and "backend" in route and route.get("status") != "option_selected":
            raise DagRefusal("identity_route_unavailable", "The backend cannot apply the selected identity's route.")
        for chunk in chunks:
            if left is not None:
                held.extend(chunk[left:])
                chunk = chunk[:left]
            if not chunk:
                continue
            if len(calls) >= free_slots:
                held.extend(chunk)
                continue
            if budget is not None:
                admitted: list[str] = []
                for node_id in chunk:
                    verify = is_verification(nodes[node_id])
                    protected = budget["protected_for_verify"]
                    if budget["remaining"] <= (0 if verify else protected):
                        (held_for_budget if held_for_budget is not None else held).append(node_id)
                        continue
                    budget["remaining"] -= 1
                    if verify and protected:
                        budget["protected_for_verify"] -= 1
                    admitted.append(node_id)
                chunk = admitted
                if not chunk:
                    continue
            if left is not None:
                left -= len(chunk)
            for node_id in chunk:
                attempt = hand_out(nodes[node_id], derived[node_id]["state"], now,
                                   lost=bool(derived[node_id].get("lost")), token=wants_token(record, nodes[node_id]),
                                   omh_home=omh_home, record=record, read_workspace=read_workspace)
                if duration_routes and category in duration_routes and not identity and "backend" not in route:
                    attempt["duration_route"] = list(duration_routes[category])
                if budget is not None:
                    attempt["native_handouts"] = attempt.get("native_handouts", 0) + 1
                if "backend" in route:
                    attempt.update(backend=route["backend"], option=option)
            tasks = [task_for(record, nodes[node_id], omh_home, derived, hand_back=task_budget is None)
                     for node_id in chunk]
            if option:
                tasks = [{**task, "option": option} for task in tasks]
            named = category or ", ".join(dict.fromkeys(str(nodes[node_id]["category"]) for node_id in chunk))
            call = {"category": named, "route": dict(route), "nodes": chunk, "tasks": tasks}
            if len(tasks) > 1:
                call["note"] = SAME_LAYER_NOTE
            if identity:
                call["identity"] = identity
            calls.append(call)
    return calls, held


# ── settling and repairing ───────────────────────────────────────────────


def parks_left(node: Mapping[str, Any]) -> int:
    """How many more times the node may settle ``parked`` (`MAX_PARKS` per node)."""
    return max(0, MAX_PARKS - sum(1 for item in node.get("attempts") or [] if item.get("outcome") == "parked"))


def wake(record: dict[str, Any], derived: Mapping[str, Mapping[str, Any]], node_id: str, now: float,
         handle: object = None) -> tuple[bool, str]:
    """The parent says a parked node's wait is over: it is offered now instead of at its ``wake_at``.

    The watcher the parent armed for the wait (a Hermes background process that notifies on exit) ends when the
    work does, usually well before the deadline the park named, and that notice is the turn this is called in. The
    attempt keeps the deadline it asked for (``wake_asked``) and takes ``now`` as its ``wake_at``, so every reader
    of the record (`offerable`, the turn-start line, the TUI) sees the node due with no rule of its own.

    Returns (whether the record changed, what to tell the parent when it did not). A notice can come late: the node
    went out at its deadline in another turn, or it went out, parked again on another wait, and this is the first
    wait's watcher. Neither is refused, since the same call still hands out whatever else is ready: a node that is
    not parked is left as it is, and so is a park whose ``handle`` is not the one the call names. A park already
    past its deadline is due as it is.

    A run the person paused takes the wake too: the wait ended whoever holds the run, nothing is handed out while
    it is held (`offerable`), and the node is due at the resume instead of at a deadline no notice comes for again.
    """
    nodes = {str(node["id"]): node for node in record["nodes"]}
    if node_id not in nodes:
        raise DagRefusal("unknown_node", f"Node {node_id} is not in run {record['run']}.")
    if record.get("cancelled_at") is not None:
        raise DagRefusal("run_cancelled", "The run was cancelled; nothing in it is handed out now.")
    if derived[node_id]["state"] != "parked":
        return False, (f"Node {node_id} is {derived[node_id]['state']}, not parked, so it had no wait left to end: "
                       "ready went on as it does without a node.")
    attempt = nodes[node_id]["attempts"][-1]
    # The say prints the handle in quotes; a copy that kept them is the same handle.
    waits_on = str(attempt.get("handle") or "").strip()
    if handle is not None and str(handle).strip().strip("\"'`").strip() != waits_on.strip("\"'`").strip():
        return False, (f"Node {node_id} is parked on {waits_on}, not on the wait this call names, so it stays "
                       "parked until that one ends or its wake_at comes.")
    deadline = _number(attempt.get("wake_at"))
    if deadline is not None and now >= deadline:
        return False, ""
    attempt.update(wake_asked=deadline, wake_at=now)
    return True, ""


def hands_a_wait_back(head: bytes) -> bool:
    """Whether a handoff's head has a line starting with `PARKED_PREFIX` outside a closed code fence."""
    return _handed_back_line(head, PARKED_PREFIX) is not None


def handoff_escalation(head: bytes) -> str | None:
    """The question of a handoff line starting with `ESCALATE_PREFIX` outside a closed code fence, else None."""
    line = _handed_back_line(head, ESCALATE_PREFIX, skip_empty=True)
    if line is None:
        return None
    question = line.split(ESCALATE_PREFIX, 1)[1].strip(" \t\r*_`")
    return question or None


def handoff_signal(head: bytes) -> str:
    """What a read handoff hands back to `settle` beside ``found``: a wait, an escalation, or nothing."""
    if hands_a_wait_back(head):
        return HANDOFF_PARKED
    question = handoff_escalation(head)
    return f"{HANDOFF_ESCALATE}:{question}" if question else ""


_LIST_ITEM_MARK: Final = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?= |$)")


def _open_containers(line: str) -> tuple[list[object], str]:
    """The block quote marks and list items a line opens, outermost first, and the text inside them.

    A quote is ``">"``; a list item is the column its content starts at, relative to the container before it
    (CommonMark: the mark, then one to four spaces; more than four, or none after the mark, counts as one).
    """
    chain: list[object] = []
    rest = line.expandtabs(4)
    while True:
        spaces = len(rest) - len(rest.lstrip(" "))
        body = rest[spaces:]
        if spaces > 3:
            return chain, rest
        if body.startswith(">"):
            chain.append(">")
            rest = body[2:] if body.startswith("> ") else body[1:]
            continue
        mark = _LIST_ITEM_MARK.match(body)
        if not mark:
            return chain, rest
        after = body[mark.end():]
        gap = len(after) - len(after.lstrip(" "))
        gap = 1 if not after.strip() or gap > 4 else gap
        chain.append(spaces + mark.end() + gap)
        rest = after[gap:]


def _continued(line: str, chain: list[object]) -> tuple[int, str]:
    """How many of the open containers ``chain`` holds ``line`` stays in, outermost first, and the text inside them.

    A quote needs its ``>``; a list item needs its content column, which a blank line keeps. Nothing else is
    stripped, so inside a fence a ``-`` or ``1.`` is content, not a new list item.
    """
    rest = line.expandtabs(4)
    for kept, container in enumerate(chain):
        spaces = len(rest) - len(rest.lstrip(" "))
        if container == ">":
            if spaces > 3 or rest[spaces:spaces + 1] != ">":
                return kept, rest
            rest = rest[spaces + 1:]
            rest = rest[1:] if rest.startswith(" ") else rest
        elif not rest.strip():
            rest = ""
        elif spaces < int(container):  # type: ignore[call-overload]
            return kept, rest
        else:
            rest = rest[int(container):]  # type: ignore[call-overload]
    return len(chain), rest


def _fence_run(text: str) -> str:
    """The fence mark (three or more backticks or tildes) ``text`` starts with after at most three spaces, else ""."""
    bare = text[len(text) - len(text.lstrip(" ")):] if len(text) - len(text.lstrip(" ")) <= 3 else ""
    if bare[:1] not in ("`", "~"):
        return ""
    run = len(bare) - len(bare.lstrip(bare[0]))
    return bare[:run] if run >= 3 else ""


def _handed_back_line(head: bytes, prefix: str, *, skip_empty: bool = False) -> str | None:
    """Whether a handoff's head has a line starting with ``prefix``: its child handed the work back.

    List, quote, emphasis and heading marks before it do not hide it (``- PARKED:``, ``**PARKED:**``); a sentence
    that only mentions the word is no hand-back, and neither is a line inside a fenced code block (a node that
    documents this protocol quotes one). Fences follow CommonMark: an opener is three or more backticks or tildes
    (a backtick fence's info holds no backtick, so ```` ```cmd``` ```` is inline code); it may sit in block quotes
    and nested list items, and its lines are read inside those same containers only, so a ``- ```` quoted in the
    block is content, not a new opener. It closes on a bare run of its own mark at least as long as the opener, in
    the same containers. Only a block that closes hides a line: a fence nothing closes (or whose list item or quote
    ends first) hides nothing, so unfinished work is never accepted. ``skip_empty``: a prefix with nothing after it
    is no hand-back, and the scan goes on.
    """
    fence = ""                      # the opening mark of the block the scan is in
    chain: list[object] = []        # the containers open on the last line (a fence's: those it opened in)
    inside: str | None = None       # a line of that block starts with the prefix
    for line in head.decode("utf-8", errors="replace").split("\n"):
        line = line.rstrip("\r")
        kept, rest = _continued(line, chain)
        if fence and kept == len(chain):
            run = _fence_run(rest)
            if run and run[0] == fence[0] and len(run) >= len(fence) and not rest.strip(" ")[len(run):]:
                fence, inside = "", None
                continue
            text = line.lstrip(" \t-*>#`_")
            if text.startswith(prefix) and not (skip_empty and not text[len(prefix):].strip(" \t*_`")):
                inside = inside or text
            continue
        if fence and inside:  # a list item or quote ended before a closer: the block never closed
            return inside
        fence = ""
        opened, rest = _open_containers(rest)
        chain = chain[:kept] + opened
        run = _fence_run(rest)
        if run and not (run[0] == "`" and "`" in rest.lstrip(" ")[len(run):]):
            fence, inside = run, None
            continue
        text = line.lstrip(" \t-*>#`_")
        if text.startswith(prefix) and not (skip_empty and not text[len(prefix):].strip(" \t*_`")):
            return text
    return inside if fence else None


def _park_deadline(value: object, now: float) -> float:
    deadline = _number(value)
    if isinstance(value, str):
        try:
            parsed = strict_fromisoformat(value)
            offset = parsed.utcoffset()
            if offset is not None and offset.total_seconds() == 0:
                deadline = parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            deadline = None
    if deadline is None or not 0 < deadline - now <= MAX_PARK_SECONDS:
        raise DagRefusal("invalid_wake_at",
                         "parked needs wake_at as UTC ISO-8601 or epoch, in the future and at most 24 hours ahead.")
    return deadline


def settle(
    record: dict[str, Any], derived: Mapping[str, Mapping[str, Any]], node_id: str, outcome: object, reason: object,
    provider_error: bool, *, read_handoff: Callable[[], tuple[bool, str]], now: float,
    handle: object = None, wake_at: object = None,
    read_criteria: Callable[[], tuple[bool, str, list[str]]] | None = None,
    read_workspace: dag_workspace.Reader | None = None,
    verify_observed_criteria: Callable[[Mapping[str, Any], Mapping[str, Any]], tuple[str, list[str], dict[str, dict[str, str]]]] | None = None,
) -> str:
    """Close the node's open attempt. Returns what happened: the outcome, or ``retry`` (a provider error's one retry).

    ``read_handoff`` answers (found, unread) and is called only for an
    ``accepted`` settle that every other check let through, so a settle
    refused for another reason reads nothing. ``unread`` names why the
    handoff could not be read where the child wrote it
    (`dag_tool.backend_handoff`): ``accepted`` then stands, and the attempt
    records ``handoff_checked: false`` with that reason.

    A verify node of a run with criteria is read with ``read_criteria``
    instead, which also answers the handoff's ``CRITERION`` lines, on an
    accepted, failed or blocked settle (not a provider error's retry). A
    handoff that was read records each criterion's status on the attempt
    (`criterion_statuses`); an ``accepted`` settle with one ``unmet`` is
    refused as ``criteria_unmet``, and with one ``unobserved`` as
    ``criteria_unobserved``. A missing handoff still refuses only
    ``accepted``, and an unread one records no statuses.
    """
    nodes = {str(node["id"]): node for node in record["nodes"]}
    if node_id not in nodes:
        raise DagRefusal("unknown_node", f"Node {node_id} is not in run {record['run']}.")
    if record.get("cancelled_at") is not None:
        raise DagRefusal("run_cancelled", "The run was cancelled; nothing in it settles now.")
    if outcome not in OUTCOMES:
        raise DagRefusal("invalid_outcome", "Settle a node as accepted, failed, blocked, parked or escalated.")
    info = derived[node_id]
    if info["state"] == STOPPED:
        raise DagRefusal(
            "stopped_by_person",
            f"The person stopped node {node_id}'s child, so its work is neither accepted nor failed and nothing "
            f"settles it: it runs again as a fresh attempt once they resume the run ({RESUME_HOW}). Do not settle, "
            "repair or redo it yourself.")
    if record.get("paused_at") is not None and info["state"] != "returned":
        # A child that came back by itself is settled as ever (its outcome is a fact, and nothing is handed out on
        # it). Anything still out is not: a child asked to stop that has not reported it, or the parent's own lane.
        raise DagRefusal(
            "run_paused",
            f"The person paused this run, and node {node_id} is still out, so nothing settles it now: they resume "
            f"the run with {RESUME_HOW}. Do not work on it, settle it or work around the pause.")
    if info["state"] not in OPEN:
        raise DagRefusal("node_not_out", f"Node {node_id} is {info['state']}, not out with a child; nothing to settle.")
    if outcome == "parked" and sum(1 for item in nodes[node_id]["attempts"]
                                   if item.get("outcome") == "parked") >= MAX_PARKS:
        raise DagRefusal("park_limit_reached",
                         f"Node {node_id} has parked {MAX_PARKS} times; settle it accepted, failed or blocked.")
    if outcome == "parked":
        if (not isinstance(handle, str) or not handle.strip() or len(handle) > MAX_HANDLE_CHARS
                or _CONTROL.search(handle) or any(char in handle for char in "\r\n\t")):
            raise DagRefusal("invalid_handle", "parked needs a nonempty handle of at most 120 characters on one line.")
        wake_at = _park_deadline(wake_at, now)
    if outcome == "escalated":
        result = _escalate(nodes[node_id], reason, now)
        dag_workspace.finish(record, nodes[node_id], outcome, child_tools(info["child"]), read_workspace)
        return result
    child = info["child"]
    waiting = info.get("waiting_resume")
    if isinstance(waiting, Mapping) and isinstance(child, Mapping):
        sid = child.get("subagent_id")
        when = (f"after its limit resets ({_clock(waiting['at'])})" if isinstance(waiting.get("at"), (int, float))
                else "once the gateway is up")
        raise DagRefusal(
            "child_resume_pending",
            f"Hermes will resume node {node_id}'s child {sid} {when}, on its own conversation and worktree, and its "
            f"result settles the node then. Wait for it; to give it up, call delegate_task(action='stop', "
            f"subagent_id='{sid}') first, then settle the node.",
        )
    stop = child.get("stop") if isinstance(child, Mapping) else None
    if outcome == "accepted" and isinstance(stop, Mapping) and stop.get("status") in CHILD_FAILURE_STOPS:
        raise DagRefusal(
            "child_reported_failure",
            f"Hermes reported node {node_id}'s child {stop.get('status')}; settle it failed or blocked, not accepted.",
        )
    ended = child_exit(child)
    if outcome == "accepted" and ended is not None and (ended.get("truncated") is True
                                                        or ended.get("exit_reason") == "max_iterations"):
        # Hermes keeps status "completed" for a child that ran out of iterations with a summary in hand; only
        # `exit_reason`/`truncated` say the budget ended it, not the work (#3309).
        raise DagRefusal(
            "child_budget_exhausted",
            f"Hermes reported node {node_id}'s child stopped on its iteration budget (exit_reason max_iterations), "
            "not because the work was done. Settle it failed and repair it with a smaller task, or blocked.",
        )
    if outcome == "accepted" and ended is not None and ended.get("schema_valid") is False:
        raise DagRefusal(
            "child_output_invalid",
            f"Hermes reported node {node_id}'s child answer does not satisfy the output schema it was given "
            "(schema_valid false). Settle it failed or blocked, not accepted.",
        )
    checked = [item["id"] for item in run_criteria(record) if item.get("check")]
    tools = child_tools(child)
    ran_verify = verify_ran(tools) if is_verification(nodes[node_id]) and tools is not None else None
    # Only declared checks have the independent receipt gate below.
    if ran_verify is False and checked and tools and "omh_gather_evidence" in tools:
        ran_verify = True
    if outcome == "accepted" and ran_verify is False:
        raise DagRefusal(
            "verify_never_ran",
            f"Hermes reported node {node_id}'s verify child ran tools ({', '.join(sorted(tools or ()))}) without "
            f"calling an execution tool ({', '.join(sorted(VERIFY_TOOLS))}), so VERIFY never ran. Settle it failed "
            "or blocked, not accepted.",
        )
    if reason and record.get("backend"):
        # A run on a Docker or SSH terminal checks the reason before its backend is asked, so a bad one sends nothing.
        _plain(reason, MAX_REASON_CHARS, "invalid_reason", "The reason is one short line.")
    retries = sum(1 for item in nodes[node_id]["attempts"] if item.get("outcome") == "retry")
    retrying = outcome == "failed" and bool(provider_error) and retries < MAX_PROVIDER_RETRIES
    ids = ([item["id"] for item in run_criteria(record)]
           if is_verification(nodes[node_id]) and outcome in ("accepted", "failed", "blocked") and not retrying else [])
    unread = ""
    statuses: dict[str, str] | None = None
    if outcome == "accepted" or ids:
        lines: list[str] = []
        if ids and read_criteria is not None:
            found, unread, lines = read_criteria()
        else:
            found, unread = read_handoff()
        handed_back = unread == HANDOFF_PARKED
        if unread.startswith(HANDOFF_ESCALATE + ":"):
            question, unread = unread.split(":", 1)[1], ""
            if outcome == "accepted":
                result = _escalate(nodes[node_id], question, now)
                dag_workspace.finish(record, nodes[node_id], "escalated", child_tools(child), read_workspace)
                return result
        if handed_back:
            unread = ""  # the file was read: only ``accepted`` minds the line
        if outcome == "accepted" and not found and not unread:
            attempts = nodes[node_id]["attempts"]
            after_stop = (" of this attempt (what the attempt the person stopped left does not count)"
                          if len(attempts) > 1 and attempts[-2].get("outcome") == STOPPED else "")
            raise DagRefusal(
                "handoff_missing",
                f"Node {node_id} has no handoff file{after_stop}, and the nodes after it read one. Write it from "
                "the child's result, or settle the node failed.",
            )
        if outcome == "accepted" and handed_back:
            raise DagRefusal(
                HANDOFF_PARKED,
                f"Node {node_id}'s handoff has a line starting `{PARKED_PREFIX}`: its child handed a wait back, or the "
                "attempt that resumed it never wrote its report, so the work is not shown finished. Settle it parked "
                "with that wait as the handle and a wake_at when the wait is still running; when the work is done, "
                "write the handoff from the child's result without that line and settle again; else settle it "
                "failed or blocked.",
            )
        if outcome == "accepted" and unread == HANDOFF_UNREADABLE:
            raise DagRefusal(
                HANDOFF_UNREADABLE,
                f"Node {node_id}'s handoff file is there but could not be opened as a plain file, so its criteria "
                "cannot be read. Fix the file (its permissions, or what replaced it) and settle again, or settle "
                "the node failed or blocked.",
            )
        if ids and found and not unread:
            statuses = criterion_statuses(lines, ids, attempt_token(nodes[node_id]))
    if outcome == "accepted" and statuses is not None:
        unmet = [key for key in ids if statuses[key] == "unmet"]
        unseen = [key for key in ids if statuses[key] == "unobserved"]
        again = _checked_again(nodes, nodes[node_id])
        if unmet:
            raise DagRefusal(
                "criteria_unmet",
                f"Node {node_id}'s handoff marks criteria {', '.join(unmet)} unmet, so it is not accepted. Settle it "
                f"failed, then repair it with nodes that fix the work; {again}.",
            )
        if unseen:
            raise DagRefusal(
                "criteria_unobserved",
                f"Node {node_id}'s handoff has no checked result of this attempt for criteria {', '.join(unseen)} (no "
                f"CRITERION line marked #{attempt_token(nodes[node_id])}, or met with no evidence), so it is not "
                f"accepted. Settle it failed and repair it so they are checked ({again}), or settle it blocked when "
                "they cannot be checked here.",
            )
    observed_summary: dict[str, dict[str, str]] = {}
    if outcome == "accepted" and is_verification(nodes[node_id]) and checked:
        if record.get("backend") or record.get("handoff_root"):
            raise DagRefusal("criteria_unobserved",
                             f"Checks {', '.join(checked)} are unobserved on a remote backend. Settle blocked.")
        if verify_observed_criteria is None:
            raise DagRefusal("criteria_evidence_missing", f"No runner evidence for {', '.join(checked)}.")
        try:
            ev_reason, ev_ids, observed_summary = verify_observed_criteria(record, nodes[node_id])
        except Exception as error:  # a runner or judge that errs proves nothing: fail closed
            raise DagRefusal("check_error", f"Node {node_id} cannot be accepted: the check runner failed "
                             f"({type(error).__name__}). Run the check again, or settle failed/blocked.") from None
        if ev_reason and ev_reason not in FAILURE_REASONS:
            ev_reason = "criteria_evidence_invalid"
        if not ev_reason:
            ev_ids = [cid for cid in checked if observed_summary.get(cid, {}).get("status") != "passed"]
            if ev_ids:
                ev_reason = "criteria_evidence_missing"
        if ev_reason:
            again = _checked_again(nodes, nodes[node_id])
            raise DagRefusal(
                ev_reason,
                f"Node {node_id} cannot be accepted: observed runner evidence for criteria {', '.join(ev_ids)} "
                f"failed validation ({ev_reason}) for attempt #{attempt_token(nodes[node_id])} on the current tree. "
                f"Run the declared check through a trusted runner on this exact tree ({again}), or settle failed/blocked.",
            )
    attempt = nodes[node_id]["attempts"][-1]
    note = _plain(reason, MAX_REASON_CHARS, "invalid_reason", "The reason is one short line.") if reason else ""
    dag_workspace.finish(record, nodes[node_id], outcome, tools, read_workspace)
    attempt.update(settled_at=now, stage="settled", reason=note, provider_error=bool(provider_error))
    if isinstance(stop, Mapping) and stop.get("status") == "interrupted":
        attempt["child_interrupted"] = True
    if ended is not None:
        # How the child ended, as Hermes reported it: the settled outcome is the parent's judgement beside it.
        attempt["child_exit"] = ended
    if tools is not None:
        attempt["child_tools"] = tools
        if ran_verify is not None:
            attempt["verify_ran"] = ran_verify
    if retrying:
        attempt["outcome"] = "retry"
        route = (child or {}).get("route") or {}
        if route.get("origin") == "omh":
            attempt["model"] = route["wire_model"]  # `delegation_provider` looks past it
        return "retry"
    attempt["outcome"] = outcome
    if outcome in ("failed", "blocked") and attempt.get("lane") not in ("fanout", "parent"):
        root = _root(nodes[node_id])
        used = len((record.get("repairs") or {}).get(root, []))
        if (MAX_REPAIR_CYCLES <= used < repair_limit(record) and is_producer(nodes[root])
                and _observed_return(attempt, child)):
            attempt["return_observed"] = True
    if outcome == "parked":
        attempt.update(handle=handle, wake_at=wake_at)
    if outcome == "accepted" and unread:
        attempt.update(handoff_checked=False, handoff_unread=unread)
    if statuses is not None:
        attempt["criteria"] = statuses  # the status words only: no evidence text, no handoff content
    if observed_summary:
        attempt["observed_criteria"] = observed_summary
    return str(outcome)


def settle_many(
    record: dict[str, Any], items: object, *, children: Sequence[Mapping[str, Any]],
    read_handoff_for: Callable[[str], tuple[bool, str]],
    read_criteria_for: Callable[[str], tuple[bool, str, list[str]]], now: float,
    read_workspace: dag_workspace.Reader | None = None,
    verify_observed_criteria: Callable[[Mapping[str, Any], Mapping[str, Any]], tuple[str, list[str], dict[str, dict[str, str]]]] | None = None,
) -> list[dict[str, str]]:
    """Close several nodes' open attempts in one call, all of them or none (``settles``).

    Each item is ``{node, outcome, reason?, provider_error?}`` with outcome
    ``accepted``, ``failed`` or ``blocked``; parked and escalated stay
    single-node settles, since each needs its own handle, deadline or
    question. Every item is validated and applied against a deep copy of the
    record, in the order given (each item sees the states the earlier ones
    left), and only when all of them close is the record replaced. A refused
    item raises its own refusal with a say that names the item, and the
    record is untouched: nothing of the call was recorded. Returns what each
    item closed as, ``[{"node": ..., "outcome": ...}]``.
    """
    if not isinstance(items, list) or not items:
        raise DagRefusal("invalid_settles",
                         "settles lists at least one item, each {node, outcome}; a single node settles with node and "
                         "outcome.")
    wanted: list[tuple[str, str, object, bool]] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, Mapping) or set(item) - BATCH_SETTLE_FIELDS:
            raise DagRefusal("invalid_settles",
                             f"Settle item {index} takes only node, outcome, reason and provider_error.")
        node_id = valid_id(item.get("node"), "invalid_settles", f"Settle item {index} names the node it closes.")
        outcome = item.get("outcome")
        if not isinstance(outcome, str) or outcome not in BATCH_OUTCOMES:
            raise DagRefusal(
                "invalid_settles",
                f"Settle item {index} ({node_id}) closes accepted, failed or blocked; parked and escalated settle one "
                "node per call.")
        provider_error = item.get("provider_error")
        if provider_error is not None and not isinstance(provider_error, bool):
            raise DagRefusal(
                "invalid_provider_error",
                f"Nothing was settled: settle item {index} ({node_id}) has provider_error that is not true or false, "
                "and it takes true or false. The items of one settle apply together or not at all, so this call "
                "recorded none of them.")
        wanted.append((node_id, outcome, item.get("reason"), bool(provider_error)))
    working = copy.deepcopy(dict(record))
    settled: list[dict[str, str]] = []
    for index, (node_id, outcome, reason, provider_error) in enumerate(wanted, start=1):
        try:
            happened = settle(
                working, derive(working, children, now), node_id, outcome, reason, provider_error,
                read_handoff=lambda node=node_id: read_handoff_for(node), now=now,
                read_criteria=lambda node=node_id: read_criteria_for(node),
                read_workspace=read_workspace, verify_observed_criteria=verify_observed_criteria)
        except DagRefusal as refusal:
            raise DagRefusal(
                refusal.reason,
                f"Nothing was settled: settle item {index} ({node_id}) was refused. {refusal.say} The items of one "
                "settle apply together or not at all, so this call recorded none of them.") from None
        settled.append({"node": node_id, "outcome": happened})
    working["updated_at"] = now
    record.clear()
    record.update(working)
    return settled


def _escalate(node: dict[str, Any], reason: object, now: float) -> str:
    """Close the open attempt as escalated and move the node one rung up `ESCALATION_LADDER`. No handoff is read."""
    node_id, category = str(node["id"]), str(node["category"])
    if not isinstance(reason, str) or not reason.strip():
        raise DagRefusal("escalation_needs_reason",
                         "escalated needs the question the child stopped on as the reason, one short line.")
    if node.get("identity"):
        raise DagRefusal("identity_node_cannot_escalate",
                         f"Node {node_id} runs on identity {node['identity']}, whose own model chain a category climb "
                         "would not change; settle it accepted, failed or blocked.")
    if category not in ESCALATION_LADDER:
        raise DagRefusal("no_higher_category",
                         f"Node {node_id} is on {category}, which has no category above it; settle it accepted, "
                         "failed or blocked.")
    if len(node.get("escalations") or []) >= MAX_ESCALATIONS:
        raise DagRefusal("escalation_limit_reached",
                         f"Node {node_id} has escalated {MAX_ESCALATIONS} times; settle it accepted, failed or "
                         "blocked.")
    note = _plain(reason, MAX_REASON_CHARS, "invalid_reason", "The reason is one short line.")
    higher = ESCALATION_LADDER[category]
    node["attempts"][-1].update(settled_at=now, stage="settled", outcome="escalated", reason=note, provider_error=False,
                                escalated_from=category, escalated_to=higher)
    node.setdefault("defined_category", category)
    node.setdefault("escalations", []).append({"from": category, "to": higher, "at": now})
    node["category"] = higher
    return "escalated"


def _checked_again(nodes: Mapping[str, Mapping[str, Any]], node: Mapping[str, Any]) -> str:
    """What runs the check again once a failed verify node's repair group passes, as `derive` decides it."""
    root = str(node.get("repairs") or "")
    if not root:
        return "this check runs again once they pass"
    if root in nodes and (is_verification(nodes[root]) or nodes[root].get("role_guess") == "verify"):
        return f"{root} runs again once they pass"
    parents = {key: item["depends_on"] for key, item in nodes.items()}
    later = sorted(key for key, item in nodes.items()
                   if is_verification(item) and item is not node and root in ancestors(key, parents))
    if later:
        return (f"this node is part of {root}'s repair group and does not run again; {', '.join(later)} "
                f"{'checks' if len(later) == 1 else 'check'} the work once they pass")
    return (f"this node is part of {root}'s repair group and does not run again, so put a role=verify node in the "
            "new group to check the work")


def handoff_unchecked(node: Mapping[str, Any]) -> bool:
    """True when the node's last attempt was accepted without its handoff read (``handoff_checked: false``)."""
    attempts = node.get("attempts") or []
    return bool(attempts) and isinstance(attempts[-1], Mapping) and attempts[-1].get("handoff_checked") is False


def _child_count(nodes: Sequence[Mapping[str, Any]], *, fast: bool) -> int:
    """How many of ``nodes`` cost a child. A fast run's verify node is the parent's own turn, so it costs none; every
    other node of a fast run, and every node of any other run, costs one."""
    return sum(1 for node in nodes if not (fast and is_verification(node)))


def _oneshot_graph_refusal(remaining: int, limit: int | None, spent: int, counted: int,
                           total: int | None = None) -> DagRefusal:
    """The refusal for a define whose graph needs more children than a one-shot session has left.

    ``counted``: the nodes that cost a child; ``total``: every node of the graph, given only when a fast run's verify
    node was counted out, so the say names both numbers.
    """
    used = (f" This session already started {spent} of its {limit}, so {remaining} "
            f"{'is' if remaining == 1 else 'are'} left." if spent else "")
    cut = (f"cut the graph to {remaining} or fewer" if remaining else "do the work in this session yourself")
    graph = (f"the graph has {counted}." if total is None or total == counted else
             f"the graph has {total} nodes, {counted} of which "
             f"{'needs' if counted == 1 else 'need'} a child (a fast run's verify node costs none).")
    return DagRefusal(
        "oneshot_budget_exceeded",
        f"This one-shot session may define at most {remaining} "
        f"{'node' if remaining == 1 else 'nodes'} (delegation.oneshot_max_children is {limit}), and "
        f"{graph}{used} A one-shot run has no later session: {cut}, or "
        "run the work interactively.",
    )


def _require_oneshot_room(record: Mapping[str, Any], added: Sequence[Mapping[str, Any]], remaining: int | None,
                          what: str) -> None:
    """Refuse a repair group or extend round that needs more children than a one-shot session has left.

    In a fast run only the nodes that cost a child are counted: its verify node is the parent's own turn.
    """
    if remaining is None:
        return
    counted = _child_count(added, fast=bool(record.get("fast")))
    if counted <= remaining:
        return
    fast = ("" if counted == len(added) else
            f" A fast run's verify node costs no child, so {counted} of its {len(added)} nodes "
            f"{'needs' if counted == 1 else 'need'} one.")
    raise DagRefusal(
        "oneshot_budget_exceeded",
        f"This one-shot session can start {remaining} more "
        f"{'child' if remaining == 1 else 'children'} (delegation.oneshot_max_children), and the {what} adds "
        f"{counted} {'node' if counted == 1 else 'nodes'}.{fast} Add {remaining} or fewer, or do the work in this "
        "session yourself and report what is open.",
    )


def _require_fast_verify(record: Mapping[str, Any], added: Sequence[Mapping[str, Any]]) -> None:
    """Refuse a verify node that a fast run cannot run: one naming an identity, or marked local.

    A fast run's verify node runs in the parent's own session (`parent_nodes`), which applies no identity's model and
    prompt policy and makes no local-only promise, so such a node is refused before it is recorded.
    """
    if not record.get("fast"):
        return
    for node in added:
        if not is_verification(node):
            continue
        if node.get("identity"):
            raise DagRefusal(
                "fast_verify_identity",
                f"Node {node['id']} is a verify node with identity {node['identity']}, and this run is fast: its verify "
                "node runs in this session, which cannot apply an identity's model and prompt policy. Remove the "
                "identity, or define the work as a new run without `fast` so that identity's child checks it.",
            )
        if node.get("local"):
            raise DagRefusal(
                "fast_verify_local",
                f"Node {node['id']} is a verify node marked local, and this run is fast: its verify node runs in this "
                "session, whose model has no local-only guarantee. Remove `local`, or define the work as a new run "
                "without `fast` so a local model's child checks it.",
            )


def _node_approach_signature(node: Mapping[str, Any]) -> tuple[Any, ...]:
    """Canonical approach signature of a node, independent of its node id."""
    return (
        node_role(node),
        str(node["category"]),
        str(node.get("owner") or ""),
        tuple(sorted(str(path) for path in (node.get("write_scope") or ()))),
        " ".join(str(node.get("prompt") or "").lower().split()),
    )


def _group_strategy_fingerprint(group_nodes: Sequence[Mapping[str, Any]]) -> str:
    """Hash each internal dependency by its approach and ancestry, retaining external input ids."""
    nodes = {str(node["id"]): node for node in group_nodes}
    parents = {key: node["depends_on"] for key, node in nodes.items()}
    order, stuck = dag_core.layer_of(list(nodes), parents)
    if stuck:
        raise DagRefusal("dependency_cycle", f"These nodes depend on each other in a circle: {', '.join(stuck)}.")
    hashes: dict[str, str] = {}
    for key in order:  # layer_of inserts parents before their dependents
        inputs = sorted(("internal", hashes[dep]) if dep in nodes else ("external", dep) for dep in parents[key])
        payload = (_node_approach_signature(nodes[key]), inputs)
        hashes[key] = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
    return hashlib.sha256(json.dumps(sorted(hashes.values())).encode()).hexdigest()[:16]


def _latest_cycle_is_infra_only(
    nodes: Mapping[str, Mapping[str, Any]], root: str, groups: Sequence[Sequence[str]],
) -> bool:
    """A later provider cut must not hide an ordinary failure in the same repair group."""
    members = [nodes[key] for key in groups[-1]]
    # A verifier that ran again after its fixes passed has a newer result than the group.
    if not _group_answers_last_failure(nodes[root], members, len(groups)):
        members = [nodes[root]]
    failures = [attempt for node in members for attempt in (node.get("attempts") or [])[-1:]
                if attempt.get("outcome") in ("blocked", "failed")]
    return bool(failures) and all(a.get("provider_error") or a.get("child_interrupted") for a in failures)


def _repair_made_progress(record: Mapping[str, Any], root: Mapping[str, Any]) -> bool:
    """Count newly met criteria without losing previous ones. Failure prose carries no progress evidence."""
    failures = [a for a in root.get("attempts") or [] if a.get("outcome") in ("failed", "blocked")]
    if len(failures) < 2:
        return False

    def met(attempt: Mapping[str, Any]) -> set[str]:
        statuses = attempt.get("criteria")
        if not isinstance(statuses, Mapping):
            return set()
        return {item["id"] for item in run_criteria(record)
                if checked_status(item, attempt, statuses.get(item["id"], "unobserved")) == "met"}

    return met(failures[-2]) < met(failures[-1])


def _observed_return(attempt: Mapping[str, Any], child: Mapping[str, Any] | None) -> bool:
    """Check the bound child once at settlement, without the normal binding slack."""
    if not child or child.get("lost"):
        return False
    offered = _number(attempt.get("handed_out_at"))
    started = _number(child.get("started_at"))
    settled = _number(attempt.get("settled_at"))
    if offered is None or started is None or settled is None or not offered <= started <= settled:
        return False
    stop = child.get("stop")
    if isinstance(stop, Mapping):
        returned = _number(stop.get("observed_at"))
    elif exit_of(child.get("exit")):
        returned = _number(child.get("exit_observed_at"))
    else:
        return False
    return returned is not None and started <= returned <= settled


def _extended_repair_block(
    nodes: Mapping[str, Mapping[str, Any]], root: str, groups: Sequence[Sequence[str]], node_id: str,
) -> str:
    """Only the failure still unanswered by the latest group can spend an extended scoped cycle."""
    if len(groups) < MAX_REPAIR_CYCLES or not is_producer(nodes[root]):
        return ""
    latest = [nodes[key] for key in groups[-1]]
    answered = _group_answers_last_failure(nodes[root], latest, len(groups))
    if node_id not in (groups[-1] if answered else [root]):
        return "stale_repair_target"
    attempt = nodes[node_id]["attempts"][-1]
    if attempt.get("lane") not in ("fanout", "parent") and attempt.get("return_observed") is not True:
        return "repair_evidence_missing"
    return ""


def repair_targets(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Open failures eligible for another cycle, in record order."""
    nodes = {str(node["id"]): node for node in record["nodes"]}
    targets = []
    for node_id in open_failures(record, derived):
        root = _root(nodes[node_id])
        groups = (record.get("repairs") or {}).get(root, [])
        if len(groups) < repair_limit(record) and not _extended_repair_block(nodes, root, groups, node_id):
            targets.append(node_id)
    return targets


def repair(
    record: dict[str, Any], derived: Mapping[str, Mapping[str, Any]], node_id: str, raw_nodes: object, now: float,
    *, oneshot_remaining: int | None = None, owners: Collection[str] = EXTERNAL_OWNERS,
    strategy: object = None,
) -> list[str]:
    """Add a group of repair nodes for a failed or blocked node. Returns the new ids.

    ``oneshot_remaining``: the children a one-shot session can still start; a group larger than that is refused.
    ``strategy``: optional short summary of what changed from the failed approach; required to avoid unchanged
    retry loops on extended budgets or repeated failures without progress.
    """
    nodes = {str(node["id"]): node for node in record["nodes"]}
    if node_id not in nodes:
        raise DagRefusal("unknown_node", f"Node {node_id} is not in run {record['run']}.")
    if record.get("cancelled_at") is not None:
        raise DagRefusal("run_cancelled", "The run was cancelled; start a new run instead.")
    if record.get("paused_at") is not None:
        raise DagRefusal(
            "run_paused", f"The person paused this run, so no node is added to it now: they resume it with "
                          f"{RESUME_HOW}.")
    if derived[node_id]["state"] not in ("failed", "blocked"):
        raise DagRefusal("not_failed", f"Node {node_id} is {derived[node_id]['state']}; only a failed or blocked node is repaired.")
    root = _root(nodes[node_id])
    cap = repair_limit(record)
    groups = (record.get("repairs") or {}).get(root, [])
    if len(groups) >= cap:
        raise DagRefusal(
            "repair_limit_reached",
            f"{root} has had {cap} repair cycles. Keep that failure and check omh_dag action=status "
            f"run={record['run']} for other work within the remaining limits.",
        )
    strategy_text = (
        _plain(strategy, MAX_STRATEGY_CHARS, "invalid_strategy",
               "strategy is one short line explaining what changed from the failed approach.")
        if strategy is not None else ""
    )
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise DagRefusal("empty_graph", "A repair needs at least one node.")
    block = _extended_repair_block(nodes, root, groups, node_id)
    if block == "stale_repair_target":
        raise DagRefusal(block, f"That failure of {node_id} is already covered. Check action=status for eligible work.")
    if block:
        raise DagRefusal(block, f"No child return was observed for {node_id}'s settled attempt. Check action=status "
                         "and report the missing result. An offer or a failure reason cannot authorize another cycle.")
    scope = None
    if len(groups) >= MAX_REPAIR_CYCLES and is_producer(nodes[root]):
        scope = nodes[root]["write_scope"]
        # Apply the effective scope before role, owner, overlap and strategy checks.
        raw_nodes = [
            {**raw, "write_scope": scope}
            if isinstance(raw, Mapping) and not raw.get("read_only") and raw.get("write_scope", []) == []
            else raw for raw in raw_nodes
        ]
    added = [_validated_node(raw, owners) for raw in raw_nodes]
    if scope:
        # A path is also a directory grant and globs can cross separators. Only reuse declared entries.
        for node in added:
            if not set(node["write_scope"]).issubset(scope):
                raise DagRefusal("repair_scope_expanded",
                                 f"Repair node {node['id']} must use only write_scope entries declared by {root}. "
                                 "Omit write_scope to inherit them or set read_only=true for a check.")
    require_named_roles(raw_nodes)
    require_prompt_markers(added)
    _require_fast_verify(record, added)
    if len(nodes) + len(added) > MAX_NODES:
        raise DagRefusal("too_many_nodes", f"A run holds at most {MAX_NODES} nodes.")
    group = {str(node["id"]) for node in added}
    accepted = {key for key, info in derived.items() if info["state"] in SATISFIED}
    for node in added:
        outside = [parent for parent in node["depends_on"] if parent not in group and parent not in accepted]
        if outside:
            raise DagRefusal(
                "repair_depends_on_open_node",
                f"Repair node {node['id']} may depend only on accepted nodes or its own group, not {', '.join(outside)}.",
            )
    runnable = {key for key, info in derived.items() if info["state"] in LIVE | {"ready", "waiting", "held"}}
    # The group runs before every node that waits on the root (they wait on the root, the root on the group), so a
    # dependent writing what the group writes is ordered, not an overlap.
    every = {str(node["id"]): node["depends_on"] for node in record["nodes"]}
    below = {key: sorted(group) for key in every if root in ancestors(key, every)}
    # A repair of new work must not reopen earlier scopes through an accepted dependency.
    continued = {key for round_ids in record.get("continuations", []) for key in round_ids}
    protected = {key for key, item in nodes.items() if _root(item) not in continued} if root in continued else set()
    _require_graph(list(record["nodes"]) + added, editable=group | runnable | protected,
                   involving=group, before=below, protected=protected, workspace_root=_scope_root(record))
    _require_oneshot_room(record, added, oneshot_remaining, "repair")
    next_cycle = len(groups) + 1
    new_fp = _group_strategy_fingerprint(added)
    if groups and not _latest_cycle_is_infra_only(nodes, root, groups):
        progressed = node_id == root and _repair_made_progress(record, nodes[root])
        prior_fps: set[str] = set()
        prior_strategies: set[str] = set()
        for prev_group in groups:
            prev_nodes = [nodes[nid] for nid in prev_group if nid in nodes]
            if not prev_nodes:
                continue
            stored_fp = str(prev_nodes[0].get("strategy_fingerprint") or "")
            prior_fps.add(stored_fp or _group_strategy_fingerprint(prev_nodes))
            for pn in prev_nodes:
                prev_strat = " ".join(str(pn.get("strategy") or "").lower().split())
                if prev_strat:
                    prior_strategies.add(prev_strat)
        norm_strategy = " ".join(strategy_text.lower().split())
        if norm_strategy and (norm_strategy in prior_strategies or (new_fp in prior_fps and not progressed)):
            raise DagRefusal(
                "unchanged_repair_strategy",
                "That repair repeats an earlier failed strategy without progress; provide a distinct strategy and "
                "changed approach.",
            )
        if cap > MAX_REPAIR_CYCLES and next_cycle >= REPLAN_CYCLE:
            if new_fp in prior_fps or (norm_strategy and norm_strategy in prior_strategies):
                raise DagRefusal(
                    "unchanged_repair_strategy",
                    "Repeating an unchanged repair approach without progress is refused; change the repair nodes and "
                    "state what changed in `strategy`.",
                )
            if not strategy_text and (not progressed or next_cycle > MAX_REPAIR_CYCLES):
                raise DagRefusal(
                    "unchanged_repair_strategy",
                    "Progress stalled on the prior failure: state what changed in `strategy` before spending another "
                    "repair cycle.",
                )
        elif cap == MAX_REPAIR_CYCLES and strategy is None and run_criteria(record) and not progressed and new_fp in prior_fps:
            raise DagRefusal(
                "unchanged_repair_strategy",
                "Unresolved criteria did not advance and the repair nodes repeat the prior failed attempt; change "
                "approach before retrying.",
            )
    for node in added:
        # ``answers``: the root's failure this group answers (`_group_answers_last_failure`); not in the digest.
        node.update(repairs=root, cycle=next_cycle, origin=f"repair:{root}", answers=_root_failures(nodes[root]),
                    strategy_fingerprint=new_fp)
        if strategy_text:
            node["strategy"] = strategy_text
        if nodes[root].get("role_guess") == "verify":
            node["reruns_root"] = True  # `derive` runs the root again once this group is accepted; not in the digest
    record["nodes"].extend(added)
    record.setdefault("repairs", {}).setdefault(root, []).append([str(node["id"]) for node in added])
    record["topology"] = topology(record["nodes"])
    record["lint"] = run_lint(record, defining=False)
    record["updated_at"] = now
    return [str(node["id"]) for node in added]


def extend_rounds_left(record: Mapping[str, Any]) -> int:
    return MAX_EXTEND_ROUNDS - len(record.get("extends") or [])


def continuation_guidance(run: str) -> str:
    """The parent still has to identify an admissible gap before it can extend the run."""
    return (
        "Check the remaining goal for authorized, previously unattempted independent work. "
        f"If any exists, call omh_dag action=extend run={run} once this turn and dispatch "
        "the returned work. Keep exhausted nodes failed. If none exists, report the unmet outcomes and why."
    )


def continuation_refusal_say(reason: str) -> str:
    messages = {
        "repair_evidence_missing": (
            "No child return was observed for the latest failed or blocked attempt by settlement. "
            "Report the missing evidence. Unspent repair cycles cannot authorize continuation."
        ),
        "continuation_limit_reached": (
            f"This stopped run already used its {MAX_STOPPED_CONTINUATIONS} post-exhaustion continuation round; "
            "report what is still open instead of extending again."
        ),
        "spend_limit_reached": "The run reached its configured spend limit, so post-exhaustion continuation is refused.",
        "spend_unobserved": "Child spend is incomplete. Check usage and pricing before continuing this run.",
        "invalid_spend_limit": "Set dag_max_spend_usd to a finite nonnegative number before continuing this run.",
        "spend_config_unreadable": "Check that the Hermes profile config.yaml is readable before continuing this run.",
        "oneshot_budget_exhausted": "The one-shot child budget is exhausted, so post-exhaustion continuation is refused.",
        "max_nodes_reached": f"This run already holds the maximum {MAX_NODES} nodes; no further continuation is admissible.",
    }
    return messages.get(reason, f"Post-exhaustion continuation is not admissible ({reason}); report what is still open.")


def extend(
    record: dict[str, Any], derived: Mapping[str, Mapping[str, Any]], raw_nodes: object, found_by: object, now: float,
    *, oneshot_remaining: int | None = None, criteria: object = None, owners: Collection[str] = EXTERNAL_OWNERS,
    spend_blocked_reason: str = "",
) -> list[str]:
    """Add a round of nodes to a run whose every node passed (`done`), or one bounded round of previously
    unattempted independent work after repair exhaustion (`stopped`).

    ``criteria`` adds goal criteria the run does not have yet (new ids only,
    `MAX_CRITERIA` in all); nothing rewrites or removes one.

    The new nodes may depend on the run's accepted nodes and on each other.
    The whole run then passes define's hard rejects: unknown or self edges, a
    cycle, `MAX_NODES` over every round, and a write scope a new node shares
    without an edge with any node of the run, finished ones included (a
    superseded repair node excepted). On a stopped run, every old scope
    stays protected even with an edge. ``found_by`` names the node whose check
    found the gap; without it, the run's last accepted verification node (or
    last exhausted/failed verification node on a stopped continuation).
    ``oneshot_remaining``: the children a one-shot session can still start;
    a round larger than that is refused. Returns the new ids.
    """
    nodes = {str(node["id"]): node for node in record["nodes"]}
    if record.get("cancelled_at") is not None:
        raise DagRefusal("run_cancelled", "The run was cancelled; start a new run instead.")
    if record.get("paused_at") is not None:
        raise DagRefusal(
            "run_paused", f"The person paused this run, so no node is added to it now: they resume it with "
                          f"{RESUME_HOW}.")
    state = run_state(record, derived)
    stopped = state == "stopped"
    if stopped:
        cont = continuation_status(
            record, derived, oneshot_remaining=oneshot_remaining, spend_blocked_reason=spend_blocked_reason,
        )
        if not cont["available"]:
            raise DagRefusal(cont["reason"], continuation_refusal_say(cont["reason"]))
    elif state != "done":
        raise DagRefusal(
            "run_not_done",
            f"The run is {state.replace('_', ' ')}. Finish the run or repair the failed node before extending it.",
        )
    rounds_key = "continuations" if stopped else "extends"
    rounds = record.get(rounds_key, [])
    if not stopped and len(rounds) >= MAX_EXTEND_ROUNDS:
        raise DagRefusal(
            "extend_limit_reached",
            f"This run has had {MAX_EXTEND_ROUNDS} extend rounds. Please report what is still open.",
        )
    if found_by not in (None, ""):
        origin = valid_id(found_by, "invalid_node_id", "Name the node whose check found the missing work.")
        if origin not in nodes:
            raise DagRefusal("unknown_node", f"Node {origin} is not in run {record['run']}.")
    else:
        outcomes = SATISFIED | {"failed", "blocked"} if stopped else SATISFIED
        checks = [key for key, node in nodes.items() if is_verification(node) and derived[key]["state"] in outcomes]
        origin = checks[-1] if checks else ""
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise DagRefusal("empty_graph", "An extend round needs at least one node.")
    added = [_validated_node(raw, owners) for raw in raw_nodes]
    require_named_roles(raw_nodes)
    require_prompt_markers(added)
    _require_fast_verify(record, added)
    if len(nodes) + len(added) > MAX_NODES:
        raise DagRefusal(
            "too_many_nodes", f"A run holds at most {MAX_NODES} nodes, extend rounds included; report what is open.")
    group = {str(node["id"]) for node in added}
    live = {key for key, info in derived.items() if info["state"] != "superseded"}
    # Validate all references before looking up dependency states. A stopped run also
    # protects the scopes of superseded repairs and the work they already attempted.
    _require_graph(list(record["nodes"]) + added, editable=None if stopped else live | group,
                   involving=group, protected=nodes.keys() if stopped else (), workspace_root=_scope_root(record))
    attempted = {_node_approach_signature(node) for node in record["nodes"]} if stopped else set()
    origin_tag = "extend:stopped" if stopped else "extend"
    for node in added:
        outside = [parent for parent in node["depends_on"]
                   if parent not in group and derived[parent]["state"] not in SATISFIED]
        if outside:
            raise DagRefusal(
                "extend_depends_on_open_node",
                f"Node {node['id']} may depend only on accepted nodes or on this round's own, not {', '.join(outside)}.",
            )
        if stopped and _node_approach_signature(node) in attempted:
            raise DagRefusal(
                "continuation_repeats_attempted_work",
                f"Node {node['id']} repeats work already in this run. Continue only with independent new work.",
            )
        node.update(origin=f"{origin_tag}:{len(rounds) + 1}", found_by=origin)
    _require_oneshot_room(record, added, oneshot_remaining, "extend round")
    more = (_validated_criteria(criteria, [item["id"] for item in run_criteria(record)],
                                strict=record.get("strict_checks") is True)
            if criteria is not None and criteria != [] else [])
    record["nodes"].extend(added)
    record.setdefault(rounds_key, []).append([str(node["id"]) for node in added])
    if more:
        record["criteria"] = [*run_criteria(record), *more]
    record["topology"] = topology(record["nodes"])
    record["lint"] = run_lint(record, defining=False)
    record["updated_at"] = now
    return [str(node["id"]) for node in added]


def node_rows(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]],
              now: float | None = None) -> list[dict[str, Any]]:
    """What `status` says per node: no prompt, no child output. With ``now``, an open node carries ``open_for_s``,
    the whole seconds since its attempt first went out."""
    ages = open_for(record, derived, now) if now is not None else {}
    rows = []
    for node in record["nodes"]:
        node_id = str(node["id"])
        info = derived[node_id]
        attempts = node.get("attempts") or []
        row: dict[str, Any] = {
            "id": node_id, "label": node["label"], "category": node["category"], "state": info["state"],
            "stage": info["stage"], "attempts": len(attempts), "depends_on": list(node["depends_on"]),
        }
        if info["waits_on"]:
            row["waits_on"] = list(info["waits_on"])
        if info["held_by"]:
            row["held_by"] = list(info["held_by"])
        if node.get("repairs"):
            row["repairs"] = node["repairs"]
        if node.get("origin", "define") != "define":
            row["origin"] = node["origin"]
        if node.get("found_by"):
            row["found_by"] = node["found_by"]
        if node.get("identity"):
            row["identity"] = node["identity"]
        if (attempts and info["state"] != CARRIED and not record.get("kanban_dispatch")
                and attempts[-1].get("lane") != "fanout"):
            row["workspace"] = dag_workspace.view(attempts[-1])
            previous = [dag_workspace.view(a) for a in attempts[:-1] if "workspace" in a]
            if previous:
                row["previous_workspaces"] = previous
        if attempts and attempts[-1].get("reason"):
            row["reason"] = attempts[-1]["reason"]
        if info["state"] == CARRIED and isinstance(attempts[-1].get("carried_from"), Mapping):
            row["carried_from"] = dict(attempts[-1]["carried_from"])
        if info["state"] == "accepted" and handoff_unchecked(node):
            row.update(handoff_checked=False, handoff_unread=str(attempts[-1].get("handoff_unread") or ""))
        if info["state"] == "parked":
            row.update(handle=attempts[-1]["handle"], wake_at=attempts[-1]["wake_at"])
        if info["state"] in ("failed", "blocked"):
            row["repair_cycles_left"] = cycles_left(record, node_id)
        if node.get("escalations"):
            row["escalations"] = len(node["escalations"])
            if node.get("defined_category"):
                row["defined_category"] = node["defined_category"]
        if info.get("lost_handoff"):
            row["lost_handoff"] = info["lost_handoff"]
        if info.get("waiting_resume"):
            row["waiting_resume"] = dict(info["waiting_resume"])
        if node_id in ages:
            row["open_for_s"] = int(ages[node_id])
        rows.append(row)
    return rows


# ── carrying accepted nodes forward on a re-run ──────────────────────────


def valid_base(value: object) -> str:
    """The base revision ``carry_forward`` names, or a refusal."""
    if not isinstance(value, str) or not _BASE.fullmatch(value.strip()):
        raise DagRefusal("invalid_carry_forward",
                         "carry_forward is the base revision this run builds on (a commit sha or tag, at most 64 "
                         "characters, no spaces); pass the same value on every run a later one may carry from.")
    return value.strip()


def _carry_key(node: Mapping[str, Any]) -> tuple[str, list[str], list[str], str]:
    """What must be equal for a node to be the same work: prompt digest, write scope, depends_on and role."""
    return (hashlib.sha256(str(node["prompt"]).encode("utf-8")).hexdigest(), sorted(node["write_scope"]),
            sorted(node["depends_on"]), node_role(node))


def _carry_from(record: Mapping[str, Any], prior: Mapping[str, Any], handoff_of: Callable[[Mapping[str, Any], str], str],
                now: float) -> tuple[dict[str, str], dict[str, str]]:
    """``({node: earlier handoff}, {node: why not})`` for carrying ``record``'s nodes from one earlier run."""
    earlier = {str(node["id"]): node for node in prior["nodes"]}
    states = derive(prior, [], now)
    carried: dict[str, str] = {}
    refused: dict[str, str] = {}
    for node in record["nodes"]:
        node_id = str(node["id"])
        old = earlier.get(node_id)
        key, old_key = _carry_key(node), _carry_key(old) if old is not None else None
        if is_verification(node) or node.get("role_guess") == "verify":
            refused[node_id] = "verify_runs_again"
        elif old is None or old.get("origin", "define") != "define":
            refused[node_id] = "not_in_prior_run"
        elif old_key is not None and key[0] != old_key[0]:
            refused[node_id] = "prompt_changed"
        elif old_key is not None and key[1] != old_key[1]:
            refused[node_id] = "write_scope_changed"
        elif old_key is not None and key[2] != old_key[2]:
            refused[node_id] = "depends_on_changed"
        elif old_key is not None and key[3] != old_key[3]:
            refused[node_id] = "role_changed"
        elif states[node_id]["state"] != "accepted":
            refused[node_id] = f"prior_{states[node_id]['state']}"
        elif handoff_unchecked(old):
            refused[node_id] = "prior_handoff_not_checked"
        elif not handoff_of(prior, node_id):
            refused[node_id] = "prior_handoff_missing"
        else:
            carried[node_id] = handoff_of(prior, node_id)
    # A node whose parent runs again builds on new work, so it runs again too.
    parents = {str(node["id"]): node["depends_on"] for node in record["nodes"]}
    moved = True
    while moved:
        moved = False
        for node_id in list(carried):
            if any(parent not in carried for parent in parents[node_id]):
                del carried[node_id]
                refused[node_id] = "parent_runs_again"
                moved = True
    return carried, refused


def carry_forward(record: dict[str, Any], base: str, earlier: Sequence[Mapping[str, Any]], *,
                  handoff_of: Callable[[Mapping[str, Any], str], str], now: float,
                  remote: bool = False) -> dict[str, Any]:
    """Record as ``carried`` the nodes an earlier run of the same goal and ``base`` already accepted. Returns what
    was carried, from which run, and why each other node was not.

    Only an earlier run with the same goal (spaces and case aside) and the same
    resolved workspace root (``workspace_root``; none known carries nothing),
    whose own define passed the same ``base``, counts, and neither run may write its
    handoffs in a Docker or SSH terminal (``remote``; an earlier ``backend``).
    Of those, the run carrying the most nodes, then the newest, is used. A node
    is carried only when the earlier one has its id, prompt, write scope,
    depends_on and role, was settled accepted with its handoff checked, and
    ``handoff_of`` finds that handoff (its path, or ``""``); never a verify
    node, and never a node whose parent runs again. ``record`` keeps ``base``
    either way, so a later run can carry from it.
    """
    record["carry_base"] = base
    goal = str(record.get("goal") or "").casefold()
    workspace = record.get("workspace_root")
    runs = [] if remote or not goal or not workspace else [
        prior for prior in earlier
        if prior.get("carry_base") == base and str(prior.get("goal") or "").casefold() == goal
        and prior.get("workspace_root") == workspace and not prior.get("backend") and not prior.get("handoff_root")]
    best: tuple[Mapping[str, Any], dict[str, str], dict[str, str]] | None = None
    for prior in runs:
        carried, refused = _carry_from(record, prior, handoff_of, now)
        if best is None or len(carried) > len(best[1]):
            best = (prior, carried, refused)
    if best is None:
        why = ("remote_terminal" if remote else "no_goal" if not goal else "no_workspace_root" if not workspace
               else "no_prior_run")
        return {"base": base, "from_run": "", "carried": [],
                "not_carried": [{"id": str(node["id"]), "reason": why} for node in record["nodes"]]}
    prior, carried, refused = best
    run = str(prior["run"])
    reason = f"accepted in run {run} with the same prompt, write_scope, depends_on and base {base}"
    for node in record["nodes"]:
        node_id = str(node["id"])
        if node_id in carried:
            node["attempts"] = [{"n": 1, "outcome": CARRIED, "settled_at": now, "reason": reason,
                                 "carried_from": {"run": run, "handoff": carried[node_id]}}]
    if carried:
        record["carried_from"] = run
    return {"base": base, "from_run": run,
            "carried": [{"id": node_id, "from_run": run, "reason": reason, "handoff": carried[node_id]}
                        for node_id in (str(node["id"]) for node in record["nodes"]) if node_id in carried],
            "not_carried": [{"id": node_id, "reason": why} for node_id, why in refused.items()]}


def carried_nodes(record: Mapping[str, Any], derived: Mapping[str, Mapping[str, Any]]) -> list[dict[str, str]]:
    """Every carried node with the run it came from and why, as define and status list them."""
    rows = []
    for node in record["nodes"]:
        if derived[str(node["id"])]["state"] == CARRIED:
            last = node["attempts"][-1]
            rows.append({"id": str(node["id"]), "from_run": str(last["carried_from"]["run"]),
                         "reason": str(last.get("reason") or ""), "handoff": str(last["carried_from"]["handoff"])})
    return rows

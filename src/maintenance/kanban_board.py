"""`omh hermes kanban`: every task on one Hermes Kanban board as `omh_kanban_board/v1` JSON.

The one shared read of the board for every OMH surface that draws it whole (omher's Kanban view first). The
rows come from `kanban_board_reader.read_kanban_board`, the same reader and SQL the HUD's lanes and
`omh coding status` use, opened read-only; this module only bounds and words them:

- `status` is Hermes' own word (`triage todo ready running blocked review done archived`, or `scheduled`);
  `lane` is the HUD's verdict for it (`_lane_state`: `queued running stale blocked done`).
- `evidence` is the evidence vocabulary's word (`omh.evidence.labels`, mirrored by `kanban_readback`): a done
  task is `reported done` (the worker's report about itself) unless Hermes' own exact-head PR acceptance
  receipt said `success`, which is `verified`; a task that never ran is `not run`; otherwise the latest run's
  word as `kanban_readback` maps run outcomes.
- `block_reason` (blocked, or routed to triage by the unblock-loop breaker) is the `reason` of the task's
  latest `blocked` / `block_loop_detected` event, `block_reason_source` names that event; `block_kind` is the
  typed kind Hermes keeps on the task (`tasks.block_kind`). A blocked task with no such event (the failure
  breaker parks a card untyped and appends none) has the task's `last_failure_error` as its reason, source
  `last_failure_error`.
- `contract` is the PR completion contract (`local-only`, `OWNER/REPO` or a PR URL, with its number) and the
  latest `pr_acceptance` receipt's classification (`ci`).
- `worker` is the worker's own session figures (`_worker_usage`) when the reader linked one.

Bounded: at most `BOARD_TASK_LIMIT` (500) tasks, newest first, text clipped like the reader clips it and
cleaned of control characters and credential-shaped text (`bounded_reason`), the whole answer under 1 MB.
Fail-open: no board is `state: no_board` with no tasks, a board older than the PR contract and typed blocks
is `state: needs_hermes` (`hermes_version_ok: false`, `min`), a board that would not answer is `unreadable`.
It runs no Hermes command, signals nothing and writes nothing.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Final

from ..evidence.labels import (
    CONFIDENCE_NOT_RUN,
    CONFIDENCE_REPORTED_DONE,
    CONFIDENCE_RUNNING,
    CONFIDENCE_VERIFIED,
)
from ..plugin_bundle.omh import kanban_board_reader as reader
from ..plugin_bundle.omh.kanban_readback import _CONFIDENCE_BY_RUN_OUTCOME, receipt_verifies
from .hermes_gateway_formats import bounded_reason, strip_controls

KANBAN_BOARD_SCHEMA: Final = "omh_kanban_board/v1"
# The Hermes release this read is written against (its kanban docs and `kanban_db` schema). A board without
# `reader.BOARD_COLUMNS` predates it, and the CLI says `needs_hermes` with this minimum.
MIN_HERMES: Final = "0.23.5"
OUTPUT_MAX: Final = 1 << 20  # omher's `OMH_READ_OUTPUT_MAX`: a longer answer would be refused there
STATES: Final = ("ok", "no_board", "needs_hermes", "unreadable", "refused")
# Hermes' board statuses (`kanban_workflow.DEFAULT_STATUSES` plus `scheduled`), the order a board draws them.
STATUSES: Final = ("triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done", "archived")
_TITLE_CHARS: Final = 160
_REASON_CHARS: Final = 300
# Hermes' typed block kinds that wait on a person (`VALID_BLOCK_KINDS`; the TUI's `HUMAN_BLOCKS` minus untyped).
_HUMAN_BLOCK_KINDS: Final = frozenset({"needs_input", "capability"})
_NAME_CHARS: Final = 64
_PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]{0,8})")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
_WORD = re.compile(r"[a-z][a-z0-9_]{0,39}")


def _word(value: Any) -> str:
    """A Hermes status, kind or outcome word, or `""` for anything that is not one."""
    text = str(value or "").strip().lower()
    return text if _WORD.fullmatch(text) else ""


def _name(value: Any, limit: int = _NAME_CHARS) -> str:
    return strip_controls(str(value or ""))[:limit]


def _epoch(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return int(value)


def _ids(values: Any) -> list[str]:
    return [value for value in values if isinstance(value, str) and _TASK_ID.fullmatch(value)] \
        if isinstance(values, list) else []


def _contract(task: dict[str, Any]) -> dict[str, Any] | None:
    """The PR completion contract and its latest acceptance receipt, or None for an undeclared task."""
    raw = str(task.get("completion_contract") or "").strip()
    receipt = task.get("acceptance_event") or {}
    if not raw and not receipt:
        return None
    contract: dict[str, Any] = {"kind": "local", "repo": "", "pr_url": "", "pr_number": None, "ci": ""}
    url = _PR_URL.fullmatch(raw) or _PR_URL.fullmatch(str(receipt.get("pr_url") or ""))
    if url:
        contract.update(kind="pr", repo=url[1], pr_url=url[0], pr_number=int(url[2]))
    elif _REPO.fullmatch(raw):
        contract.update(kind="repo", repo=raw)
    elif raw and raw != "local-only":
        contract["kind"] = "unknown"
    if receipt:
        contract["ci"] = _word(receipt.get("classification")) or "unknown"
    return contract


def _evidence(task: dict[str, Any], contract: dict[str, Any] | None) -> str:
    """The evidence word: `verified` on Hermes' exact-head PR acceptance or a valid verification receipt."""
    status = _word(task.get("status"))
    if not int(task.get("run_count") or 0):
        # A task closed by hand with no run (Hermes synthesizes a zero-length run then, so this is rare) is
        # still the board's own claim about itself.
        return CONFIDENCE_REPORTED_DONE if status in reader.FINISHED_STATUSES else CONFIDENCE_NOT_RUN
    if status in reader.FINISHED_STATUSES:
        receipt = task.get("acceptance_event") or {}
        if contract and contract["ci"] == "success" and receipt.get("ok") is True:
            return CONFIDENCE_VERIFIED
        if _verified_receipt(task):
            return CONFIDENCE_VERIFIED
        return CONFIDENCE_REPORTED_DONE
    outcome = _word(task.get("run_outcome"))
    if outcome:
        return _CONFIDENCE_BY_RUN_OUTCOME.get(outcome, CONFIDENCE_NOT_RUN)
    if _word(task.get("run_status")) == "running" or task.get("run_ended_at") is None:
        return CONFIDENCE_RUNNING
    return CONFIDENCE_NOT_RUN


def _verified_receipt(task: dict[str, Any]) -> dict[str, Any] | None:
    """The receipt the reader loaded for this task's run, when readback's own verdict on it is `verified`.

    The board judges nothing itself: card metadata, the reader's `verification_status` and a worker's claim
    never make a card `verified`.
    """
    receipt = task.get("verification_event")
    verified = receipt_verifies(
        receipt, task, run_id=task.get("verification_run_id"), head_sha=str(task.get("verification_head_sha") or "")
    )
    return receipt if verified else None


def _summary(task: dict[str, Any], evidence: str) -> str:
    """The done summary; its first line is `verified <sha12> n/n checks` only from readback's verdict."""
    receipt = _verified_receipt(task)
    if evidence == CONFIDENCE_VERIFIED and receipt:
        n = len(receipt["checks"])
        return f"verified {receipt['commit_sha'][:12]} {n}/{n} checks"
    return evidence


def _outer_messages(task: dict[str, Any], block: dict[str, Any]) -> list[dict[str, str]]:
    """A blocked card's question for the user, as exactly one user message; anything else stays internal.

    An explicit `question`/`ask` field on the block event is addressed to the user. Otherwise the reason reaches
    the user only when the producer typed the block as needing a human: Hermes `block_task` writes
    `{reason, kind, ...}` and its `needs_input` / `capability` kinds go "to blocked for a human"
    (`hermes kanban block --kind` help). Untyped (`initial_status`, goal-loop), `transient` and `dependency` reasons
    are status, and the failure breaker's `last_failure_error` is never read here.
    """
    if not block:
        return []
    event = task.get("blocked_event") or {}
    asked = next((event[k] for k in ("question", "ask") if isinstance(event.get(k), str) and event[k].strip()), "")
    reason = event.get("reason")
    if not asked and _word(event.get("kind")) in _HUMAN_BLOCK_KINDS and isinstance(reason, str) and reason.strip():
        asked = reason
    return [{"role": "user", "text": bounded_reason(asked, _REASON_CHARS)}] if asked else []


def _block(task: dict[str, Any]) -> dict[str, Any]:
    status = _word(task.get("status"))
    if status not in {"blocked", "triage"}:
        return {}
    event = task.get("blocked_event") or {}
    # A triage card is blocked only when the loop breaker routed it there; any other triage card is new work.
    if status == "triage" and event.get("event") != "block_loop_detected":
        return {}
    reason = event.get("reason") if isinstance(event.get("reason"), str) else ""
    source = _word(event.get("event")) if reason else ""
    if not reason and status == "blocked" and task.get("last_failure_error"):
        reason, source = str(task["last_failure_error"]), "last_failure_error"
    return {
        "block_reason": bounded_reason(reason, _REASON_CHARS) if reason else "",
        "block_reason_source": source,
        "block_kind": _word(task.get("block_kind")),
    }


def _worker(task: dict[str, Any]) -> dict[str, Any] | None:
    usage = task.get("usage")
    if not isinstance(usage, dict):
        return None
    model = _name(task.get("model_override")) or _name(usage.get("model"))
    worker: dict[str, Any] = {
        "model": model,
        "effort": _name(task.get("reasoning_effort"), 20) or _name(usage.get("effort"), 20),
        "tokens": int(usage.get("tokens") or 0),
        "turns": int(usage.get("turn_count") or 0),
        "tools": int(usage.get("tool_count") or 0),
        "match": _word(usage.get("match")),
    }
    if isinstance(usage.get("cost_usd"), (int, float)):
        worker["cost_usd"] = round(float(usage["cost_usd"]), 6)
    if usage.get("cost_status"):
        worker["cost_status"] = _word(usage["cost_status"])
    return worker


def board_task(task: dict[str, Any]) -> dict[str, Any] | None:
    """One raw `read_kanban_board` row in the payload's words, or None for a row whose id is not Hermes' shape."""
    identity = str(task.get("id") or "")
    if not _TASK_ID.fullmatch(identity):
        return None
    contract = _contract(task)
    row: dict[str, Any] = {
        "id": identity,
        "title": bounded_reason(str(task.get("title") or ""), _TITLE_CHARS),
        "status": _word(task.get("status")) or "unknown",
        "lane": _word(task.get("lane_state")) or "queued",
        "evidence": _evidence(task, contract),
        "assignee": _name(task.get("assignee")).lower(),
        "parents": _ids(task.get("parents")),
        "children": _ids(task.get("children")),
        "created_at": _epoch(task.get("created_at")),
        "updated_at": max(
            (v for v in (_epoch(task.get(k)) for k in ("created_at", "started_at", "last_heartbeat_at",
                                                        "completed_at", "run_ended_at")) if v is not None),
            default=None,
        ),
        "started_at": _epoch(task.get("started_at")),
        "completed_at": _epoch(task.get("completed_at")),
        "runs": int(task.get("run_count") or 0),
        "retry_pending": row_retry_pending(task),
        "contract": contract,
        "worker": _worker(task),
    }
    block = _block(task)
    row.update(block)
    row["summary"] = _summary(task, row["evidence"])
    row["outer_messages"] = _outer_messages(task, block)
    return row


def row_retry_pending(task: dict[str, Any]) -> bool:
    """The HUD's own rule (`_lane_row`): a queued row with a recorded failure is waiting for a retry."""
    return task.get("lane_state") == "queued" and bool(str(task.get("last_failure_error") or "").strip())


def counts_by_status(tasks: list[dict[str, Any]]) -> dict[str, int]:
    counts = {status: 0 for status in STATUSES}
    for task in tasks:
        counts[task["status"]] = counts.get(task["status"], 0) + 1
    return counts


def kanban_board_payload(
    hermes_home: Path,
    *,
    board: str = "",
    now: float | None = None,
    omh_home: Path | None = None,
) -> dict[str, Any]:
    """`omh hermes kanban`'s answer. `board` is a slug (checked by the reader); empty means the current board."""
    read = reader.read_kanban_board(
        hermes_home,
        now=now if now is not None else time.time(),
        board=board,
        omh_home=omh_home,
    )
    status = read["read_status"]
    state = {"read": "ok", "absent": "no_board", "old_schema": "needs_hermes", "refused": "refused"}.get(
        status, "unreadable")
    tasks = [row for row in (board_task(task) for task in read["tasks"]) if row is not None]
    payload: dict[str, Any] = {
        "schema_version": KANBAN_BOARD_SCHEMA,
        "state": state,
        "board": read["board"] if state != "refused" else "",
        "boards": reader.board_slugs(hermes_home),
        "hermes_version_ok": state != "needs_hermes",
        "min": MIN_HERMES,
        "dispatcher_presence": read["dispatcher_presence"],
        "selection_capped": read["selection_capped"],
        "tasks": tasks,
        "counts": counts_by_status(tasks),
    }
    return _fit(payload)


def _fit(payload: dict[str, Any]) -> dict[str, Any]:
    """Under `OUTPUT_MAX` serialized: drop the oldest tasks until it fits, saying so in `selection_capped`."""
    size = len(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    tasks = payload["tasks"]
    while size >= OUTPUT_MAX and tasks:
        dropped = tasks.pop()
        size -= len(json.dumps(dropped, sort_keys=True, separators=(",", ":")).encode("utf-8")) + 1
        payload["selection_capped"] = True
    payload["counts"] = counts_by_status(tasks)
    return payload

"""Stock-Hermes CLI client with OMH read-only SQLite snapshot checks.

This module is the OMH-side mutation layer for Kanban lifecycle, shaping, and
operations workflows. It never writes to SQLite directly, never requires
upstream Hermes changes, never falls back to ``--force``/``--delete``/``--rm``/
``--switch``, and never retries on unknown/timeout outcomes.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from typing import Any

from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from .history import history_path
from .kanban_actions import SLUG, TASK_ID, WORKER_FENCE_VARS

CONTRACT_VERSION = "hermes-kanban-stock-cli-v1"
EXPECTED_SCHEMA_VERSION = 1

# The same fence as the row actions (`kanban_actions.WORKER_FENCE_VARS`: workers, delegated children, cron), plus
# the run id a dispatched worker carries.
_FENCED_ENV_KEYS = (*WORKER_FENCE_VARS, "HERMES_KANBAN_RUN_ID")
# The CLI verbs OMH's lineage gate guards for the agent tools `kanban_complete` / `kanban_request_review`
# (`plugin_bundle/omh/kanban_lifecycle.evaluate_completion_gate`); the workspace must not be a way around it.
_LIFECYCLE_GATED = {"complete": "kanban_complete", "request-review": "kanban_request_review"}
_FORBIDDEN_FLAGS = frozenset({"--force", "--delete", "--rm", "--switch", "--reclaim", "--admission", "--board"})
_PLUGIN_BANNER_RE = re.compile(r"^\[[a-zA-Z0-9_.-]+\]\s+\d+\s+tools?\s+registered\b")

_BULK_OPERATIONS = frozenset({"comment", "assign", "set-model", "unblock", "promote"})
_STOCK_OPERATIONS = _BULK_OPERATIONS | {
    "request-review", "complete", "reopen-review", "create",
    "edit", "link", "unlink", "attach", "attach-rm", "queue-admission",
}

_STOCK_UNSUPPORTED: Mapping[str, str] = {
    "block": "Block is handoff-only: stock Hermes can clear a newly claimed worker run.",
    "schedule": "Schedule is handoff-only: stock Hermes can clear a newly claimed worker run.",
    "archive": "Archive is handoff-only: Hermes may terminate a worker that claims this ticket.",
    "reclaim": "Reclaim is handoff-only: stock Hermes cannot pin the worker run to reclaim.",
    "reassign": "Worker reassignment is handoff-only: stock Hermes cannot pin the worker run.",
    "request-changes": "Request changes is handoff-only: stock Hermes cannot pin the review run.",
    "set-reasoning-effort": "Per-task reasoning effort has no Hermes CLI command.",
    "restore-archived": "Restoring an archived ticket has no Hermes CLI command.",
}


def parse_json_stdout(raw: str) -> Any:
    """Parse JSON from Hermes stdout even when plugins emit leading log lines."""
    text = raw.strip()
    if not text:
        raise json.JSONDecodeError("Empty output", text, 0)
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        for idx, line in enumerate(lines):
            stripped = line.lstrip()
            if stripped.startswith(("{", "[")):
                candidate = "\n".join(lines[idx:])
                try:
                    return json.loads(candidate)
                except (ValueError, RecursionError):
                    continue
        raise


def clean_cli_message(stdout: str, stderr: str, *, fallback: str) -> str:
    """Pick the most informative CLI status/error line, ignoring plugin banners."""
    for blob in (stderr, stdout):
        lines = [
            line.strip()
            for line in (blob or "").splitlines()
            if line.strip() and not _PLUGIN_BANNER_RE.match(line.strip())
        ]
        if lines:
            return lines[-1][:240]
    for blob in (stderr, stdout):
        lines = [line.strip() for line in (blob or "").splitlines() if line.strip()]
        if lines:
            return lines[-1][:240]
    return fallback


def _has_forbidden_flag(args: Sequence[str]) -> str | None:
    for arg in args:
        if arg == "--":
            break
        flag = arg.partition("=")[0]
        if flag in _FORBIDDEN_FLAGS or flag.startswith("--expected-"):
            return flag
    return None


def _claim_matches(expected: str, actual: str) -> bool:
    if expected == actual:
        return True
    if expected == "claimed" and actual.startswith("run:"):
        return True
    return False


@dataclass(frozen=True)
class OperationCapability:
    action: str
    guarded: bool
    atomic_comment: bool = False
    post_commit_worker_signal: bool = False
    supports_bulk: bool = False


@dataclass(frozen=True)
class CapabilityProbe:
    supported: bool
    contract: str = ""
    schema_version: int = 0
    revision_algorithm: str = ""
    operations: Mapping[str, OperationCapability] = field(default_factory=dict)
    unsupported: Mapping[str, str] = field(default_factory=dict)
    reason: str = ""

    def supports(self, action: str) -> bool:
        if not self.supported:
            return False
        op = self.operations.get(action)
        return bool(op and op.guarded)

    def refusal_reason(self, action: str) -> str | None:
        if not self.supported:
            return self.reason or "Hermes CLI is unavailable."
        if action in self.unsupported:
            return self.unsupported[action]
        op = self.operations.get(action)
        if op is None or not op.guarded:
            return f"Action {action!r} is not supported on this Hermes host."
        return None


@dataclass(frozen=True)
class PreconditionPin:
    expected_status: str | None = None
    expected_revision: str | None = None
    expected_claim: str | None = None
    expected_parents: tuple[str, ...] = ()

    def is_empty(self) -> bool:
        return (
            self.expected_status is None
            and self.expected_revision is None
            and self.expected_claim is None
            and not self.expected_parents
        )

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any]) -> PreconditionPin:
        status = snapshot.get("status")
        revision = snapshot.get("revision")
        claim_lock = snapshot.get("claim_lock")
        run_id = snapshot.get("current_run_id")
        if run_id is not None:
            claim = f"run:{run_id}"
        elif claim_lock or snapshot.get("claimed") or snapshot.get("worker_pid"):
            claim = "claimed"
        else:
            claim = "none"
        raw_parents = snapshot.get("parents") or ()
        parents = tuple(
            str(p.get("id") if isinstance(p, Mapping) else p)
            for p in raw_parents
            if (p.get("id") if isinstance(p, Mapping) else p)
        )
        return cls(
            expected_status=str(status) if status is not None else None,
            expected_revision=str(revision) if revision is not None else None,
            expected_claim=claim,
            expected_parents=parents,
        )


@dataclass(frozen=True)
class TypedReceipt:
    ok: bool
    outcome: str
    action: str
    board: str
    task_id: str
    message: str
    conflict_code: str | None = None
    before: Mapping[str, Any] | None = None
    after: Mapping[str, Any] | None = None
    db_committed: bool | None = None
    comment_written: bool | None = None
    worker_signal: Any = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_conflict(self) -> bool:
        return self.outcome in ("conflict", "not_found")

    @property
    def is_unknown(self) -> bool:
        return self.outcome == "unknown"

    @property
    def is_partial(self) -> bool:
        return self.outcome == "partial"

def build_stock_capability_probe() -> CapabilityProbe:
    """Return capabilities supported directly by stock Hermes CLI."""
    ops = {
        name: OperationCapability(action=name, guarded=True, supports_bulk=name in _BULK_OPERATIONS)
        for name in _STOCK_OPERATIONS
    }
    return CapabilityProbe(
        supported=True,
        contract=CONTRACT_VERSION,
        schema_version=EXPECTED_SCHEMA_VERSION,
        revision_algorithm="omh-sqlite-snapshot-v1",
        operations=ops,
        unsupported=dict(_STOCK_UNSUPPORTED),
    )


def _resolve_root(environ: Mapping[str, str], kanban_home: str | None) -> Path:
    if kanban_home:
        return Path(kanban_home).expanduser().absolute()
    explicit = environ.get("HERMES_KANBAN_HOME", "").strip()
    if explicit:
        return Path(explicit).expanduser().absolute()
    history = history_path(environ)
    home = history.parent.expanduser() if history else Path.home() / ".hermes"
    base = home.parent.parent if home.parent.name == "profiles" else home
    return base.expanduser().absolute()


def _snapshot_revision(fingerprint: Mapping[str, Any]) -> str:
    encoded = json.dumps(fingerprint, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "omh:" + hashlib.sha256(encoded).hexdigest()[:16]


class GuardedHermesClient:
    """Stock-Hermes Kanban CLI client with OMH read-only SQLite pre-submit checks."""

    def __init__(
        self,
        environ: Mapping[str, str],
        *,
        kanban_home: str | None = None,
        hermes_cmd: Sequence[str] | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.env = dict(environ)
        self.root = _resolve_root(self.env, kanban_home)
        self.env["HERMES_KANBAN_HOME"] = str(self.root)
        raw_omh_home = self.env.get("OMH_HOME", "").strip()
        self.omh_home = Path(raw_omh_home).expanduser().absolute() if raw_omh_home else Path.home() / ".omh"
        self.fenced = any(self.env.get(key) for key in _FENCED_ENV_KEYS)
        self.hermes_cmd = tuple(hermes_cmd) if hermes_cmd else None
        self.timeout_s = timeout_s
        self._probe: CapabilityProbe | None = None

    def _board_db(self, board: str) -> Path | None:
        if not SLUG.fullmatch(board):
            return None
        if board == "default":
            return self.root / "kanban.db"
        return self.root / "kanban" / "boards" / board / "kanban.db"

    def _resolve_cmd(self) -> tuple[str, ...]:
        if self.hermes_cmd is not None:
            return self.hermes_cmd
        binary = shutil.which("hermes", path=self.env.get("PATH"))
        if not binary:
            raise FileNotFoundError("Hermes CLI was not found on PATH.")
        return (binary,)

    def _run_raw(self, *args: str) -> subprocess.CompletedProcess[str]:
        if self.fenced:
            raise PermissionError("Kanban is unavailable in a fenced worker environment.")
        cmd = [*self._resolve_cmd(), "kanban", *args]
        return subprocess.run(
            cmd,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.timeout_s,
            check=False,
        )

    def probe_capabilities(self, *, force_refresh: bool = False) -> CapabilityProbe:
        if self._probe is not None and not force_refresh:
            return self._probe
        if self.fenced:
            probe = CapabilityProbe(
                supported=False,
                reason="Kanban writes are unavailable in a fenced worker environment.",
            )
            self._probe = probe
            return probe
        try:
            self._resolve_cmd()
        except FileNotFoundError as exc:
            probe = CapabilityProbe(supported=False, reason=str(exc))
            self._probe = probe
            return probe
        probe = build_stock_capability_probe()
        self._probe = probe
        return probe

    def show_snapshot(self, board: str, task_id: str) -> Mapping[str, Any] | None:
        """Read a consistent ticket snapshot from read-only SQLite (zero subprocesses)."""
        if self.fenced or not TASK_ID.fullmatch(task_id):
            return None
        db_path = self._board_db(board)
        if db_path is None or db_path.is_symlink() or db_path.parent.is_symlink() or not db_path.is_file():
            return None
        try:
            conn = connect_readonly(db_path, timeout=0.25)
        except (OSError, sqlite3.Error):
            return None
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "tasks" not in tables:
                return None
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
            opt_cols = (
                ("body", "''"),
                ("priority", "0"),
                ("assignee", "''"),
                ("block_kind", "NULL"),
                ("claim_lock", "NULL"),
                ("worker_pid", "NULL"),
                ("current_run_id", "NULL"),
                ("model_override", "NULL"),
                ("provider_override", "NULL"),
                ("scheduled_until", "NULL"),
            )
            select_parts = ["id", "title", "status"] + [
                col if col in cols else f"{default} AS {col}"
                for col, default in opt_cols
            ]
            row = conn.execute(
                f"SELECT {', '.join(select_parts)} FROM tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                return None

            parent_ids: list[str] = []
            parent_rows: list[dict[str, str]] = []
            unsatisfied_parents: list[str] = []
            if "task_links" in tables:
                links = conn.execute(
                    "SELECT tl.parent_id, COALESCE(t.status, 'unknown') AS pstatus "
                    "FROM task_links tl LEFT JOIN tasks t ON t.id = tl.parent_id "
                    "WHERE tl.child_id = ? ORDER BY tl.parent_id",
                    (task_id,),
                ).fetchall()
                for pid, pstatus in links:
                    pid_s = str(pid)
                    pstatus_s = str(pstatus or "unknown")
                    parent_ids.append(pid_s)
                    parent_rows.append({"id": pid_s, "status": pstatus_s})
                    if pstatus_s not in ("done", "archived"):
                        unsatisfied_parents.append(pid_s)

            max_event_id = 0
            events: list[dict[str, Any]] = []
            if "task_events" in tables:
                ev_max = conn.execute(
                    "SELECT COALESCE(MAX(id), 0) FROM task_events WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                max_event_id = int(ev_max[0] or 0) if ev_max else 0
                ev_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(task_events)").fetchall()}
                run_col = "run_id" if "run_id" in ev_cols else "NULL AS run_id"
                raw_events = conn.execute(
                    f"SELECT id, {run_col}, kind, payload FROM task_events "
                    "WHERE task_id = ? ORDER BY id DESC LIMIT 30",
                    (task_id,),
                ).fetchall()
                for ev in reversed(raw_events):
                    payload_val: Any = ev["payload"]
                    if isinstance(payload_val, str) and payload_val.strip().startswith("{"):
                        try:
                            payload_val = json.loads(payload_val)
                        except (ValueError, RecursionError):
                            pass
                    events.append({
                        "id": ev["id"],
                        "run_id": ev["run_id"],
                        "kind": ev["kind"],
                        "payload": payload_val,
                    })

            comment_count = 0
            max_comment_id = 0
            if "task_comments" in tables:
                c_row = conn.execute(
                    "SELECT COUNT(*), COALESCE(MAX(id), 0) FROM task_comments WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                if c_row:
                    comment_count = int(c_row[0] or 0)
                    max_comment_id = int(c_row[1] or 0)

            attachment_count = 0
            max_attachment_id = 0
            if "task_attachments" in tables:
                a_row = conn.execute(
                    "SELECT COUNT(*), COALESCE(MAX(id), 0) FROM task_attachments WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                if a_row:
                    attachment_count = int(a_row[0] or 0)
                    max_attachment_id = int(a_row[1] or 0)

            claim_lock = row["claim_lock"]
            worker_pid = row["worker_pid"]
            current_run_id = row["current_run_id"]
            claimed = bool(claim_lock or worker_pid or current_run_id)

            fingerprint = {
                "id": str(row["id"]),
                "title": str(row["title"] or ""),
                "body": str(row["body"] or ""),
                "status": str(row["status"] or ""),
                "priority": int(row["priority"] or 0),
                "assignee": str(row["assignee"] or ""),
                "block_kind": row["block_kind"],
                "claim_lock": claim_lock,
                "worker_pid": worker_pid,
                "current_run_id": current_run_id,
                "model_override": row["model_override"],
                "provider_override": row["provider_override"],
                "scheduled_until": row["scheduled_until"],
                "parents": parent_rows,
                "max_event_id": max_event_id,
                "comment_count": comment_count,
                "max_comment_id": max_comment_id,
                "attachment_count": attachment_count,
                "max_attachment_id": max_attachment_id,
            }
            revision = _snapshot_revision(fingerprint)
            snap: dict[str, Any] = {
                "task_id": task_id,
                "id": task_id,
                "board": board,
                "title": str(row["title"] or ""),
                "body": str(row["body"] or ""),
                "status": str(row["status"] or ""),
                "priority": int(row["priority"] or 0),
                "assignee": str(row["assignee"] or ""),
                "block_kind": row["block_kind"],
                "claim_lock": claim_lock,
                "worker_pid": worker_pid,
                "current_run_id": current_run_id,
                "claimed": claimed,
                "model_override": row["model_override"],
                "provider_override": row["provider_override"],
                "scheduled_until": row["scheduled_until"],
                "parents": list(parent_ids),
                "unsatisfied_parents": list(unsatisfied_parents),
                "revision": revision,
            }
            return {
                **snap,
                "snapshot": snap,
                "task": snap,
                "parents": parent_rows,
                "unsatisfied_parents": list(unsatisfied_parents),
                "events": events,
            }
        except (OSError, sqlite3.Error):
            return None
        finally:
            conn.close()

    def _verify_pin(
        self,
        board: str,
        action: str,
        task_id: str,
        pin: PreconditionPin,
    ) -> tuple[Mapping[str, Any] | None, TypedReceipt | None]:
        """Re-read SQLite right before submitting to catch stale UI snapshots."""
        before_doc = self.show_snapshot(board, task_id)
        if before_doc is None:
            return None, TypedReceipt(
                ok=False,
                outcome="not_found",
                action=action,
                board=board,
                task_id=task_id,
                conflict_code="task_not_found",
                message=f"Ticket {task_id} was not found on board {board!r}.",
                db_committed=False,
                comment_written=False,
            )
        before_snap = before_doc.get("snapshot")
        if not isinstance(before_snap, Mapping):
            before_snap = before_doc
        current_pin = PreconditionPin.from_snapshot(before_snap)

        if pin.expected_status is not None and current_pin.expected_status != pin.expected_status:
            return before_snap, TypedReceipt(
                ok=False,
                outcome="conflict",
                action=action,
                board=board,
                task_id=task_id,
                conflict_code="status_mismatch",
                message=(
                    f"Ticket status changed ({pin.expected_status!r} -> {current_pin.expected_status!r}); "
                    "refresh before retrying."
                ),
                before=before_snap,
                db_committed=False,
                comment_written=False,
            )
        if (
            pin.expected_claim is not None
            and current_pin.expected_claim is not None
            and not _claim_matches(pin.expected_claim, current_pin.expected_claim)
        ):
            return before_snap, TypedReceipt(
                ok=False,
                outcome="conflict",
                action=action,
                board=board,
                task_id=task_id,
                conflict_code="claim_mismatch",
                message=(
                    f"Ticket claim changed ({pin.expected_claim!r} -> {current_pin.expected_claim!r}); "
                    "refresh before retrying."
                ),
                before=before_snap,
                db_committed=False,
                comment_written=False,
            )
        if pin.expected_parents and tuple(sorted(current_pin.expected_parents)) != tuple(sorted(pin.expected_parents)):
            return before_snap, TypedReceipt(
                ok=False,
                outcome="conflict",
                action=action,
                board=board,
                task_id=task_id,
                conflict_code="parents_mismatch",
                message="Ticket parent links changed; refresh before retrying.",
                before=before_snap,
                db_committed=False,
                comment_written=False,
            )
        if pin.expected_revision is not None and current_pin.expected_revision != pin.expected_revision:
            return before_snap, TypedReceipt(
                ok=False,
                outcome="conflict",
                action=action,
                board=board,
                task_id=task_id,
                conflict_code="revision_mismatch",
                message="Ticket changed since it was loaded; refresh before retrying.",
                before=before_snap,
                db_committed=False,
                comment_written=False,
            )
        return before_snap, None

    def _owns_attachment(self, board: str, task_id: str, args: Sequence[str]) -> bool:
        values = tuple(args)
        if len(values) != 2 or values[0] != "--" or not re.fullmatch(r"[1-9][0-9]{0,17}", values[1]):
            return False
        db_path = self._board_db(board)
        if db_path is None or db_path.is_symlink() or db_path.parent.is_symlink() or not db_path.is_file():
            return False
        try:
            db = connect_readonly(db_path, timeout=0.25)
            try:
                return db.execute(
                    "SELECT 1 FROM task_attachments WHERE id = ? AND task_id = ?",
                    (int(values[1]), task_id),
                ).fetchone() is not None
            finally:
                db.close()
        except (OSError, sqlite3.Error):
            return False

    def execute_guarded(
        self,
        board: str,
        action: str,
        args: Sequence[str],
        *,
        task_id: str,
        pin: PreconditionPin,
    ) -> TypedReceipt:
        probe = self.probe_capabilities()
        refusal = probe.refusal_reason(action)
        if refusal is not None:
            return TypedReceipt(
                ok=False,
                outcome="unsupported",
                action=action,
                board=board,
                task_id=task_id,
                message=refusal,
                db_committed=False,
                comment_written=False,
            )
        if not (SLUG.fullmatch(board) and TASK_ID.fullmatch(task_id) and pin.expected_revision and pin.expected_status):
            return TypedReceipt(
                ok=False,
                outcome="invalid_argument",
                action=action,
                board=board,
                task_id=task_id,
                message="Mutation requires a full board, ticket ID, and pinned ticket snapshot.",
                db_committed=False,
                comment_written=False,
            )
        forbidden = _has_forbidden_flag(args)
        if forbidden is not None:
            return TypedReceipt(
                ok=False,
                outcome="invalid_argument",
                action=action,
                board=board,
                task_id=task_id,
                message=f"Flag {forbidden!r} is disallowed from OMH Kanban actions.",
                db_committed=False,
                comment_written=False,
            )

        before_snap, conflict = self._verify_pin(board, action, task_id, pin)
        if conflict is not None:
            return conflict
        if action == "attach-rm" and not self._owns_attachment(board, task_id, args):
            return TypedReceipt(
                ok=False, outcome="invalid_argument", action=action, board=board, task_id=task_id,
                message="The attachment ID does not belong to this ticket on the pinned board.",
                db_committed=False, comment_written=False,
            )
        if (gated_tool := _LIFECYCLE_GATED.get(action)) is not None:
            # On demand: the gate pulls in the evidence runner, which browsing never needs.
            from ..plugin_bundle.omh.kanban_lifecycle import evaluate_completion_gate

            allowed, code, detail = evaluate_completion_gate(
                omh_home=self.omh_home, hermes_home=self.root, board=board, task_id=task_id, tool_name=gated_tool,
            )
            if not allowed:
                return TypedReceipt(
                    ok=False, outcome="unsupported", action=action, board=board, task_id=task_id,
                    conflict_code=code,
                    message=(f"OMH verification gate refused {action} ({code}): {detail}. "
                             f"Run `omh coding verify-task --board {board} --task-id {task_id}` first."),
                    before=before_snap, db_committed=False, comment_written=False,
                )

        try:
            proc = self._run_raw("--board", board, action, *args)
        except PermissionError as exc:
            return TypedReceipt(
                ok=False,
                outcome="unsupported",
                action=action,
                board=board,
                task_id=task_id,
                message=str(exc),
                before=before_snap,
                db_committed=False,
                comment_written=False,
            )
        except FileNotFoundError as exc:
            return TypedReceipt(
                ok=False,
                outcome="unsupported",
                action=action,
                board=board,
                task_id=task_id,
                message=str(exc),
                before=before_snap,
                db_committed=False,
                comment_written=False,
            )
        except subprocess.TimeoutExpired:
            return TypedReceipt(
                ok=False,
                outcome="unknown",
                action=action,
                board=board,
                task_id=task_id,
                message="Hermes timed out; refresh state before retrying — the write may have landed.",
                before=before_snap,
                db_committed=None,
                comment_written=None,
            )
        except OSError as exc:
            return TypedReceipt(
                ok=False,
                outcome="unknown",
                action=action,
                board=board,
                task_id=task_id,
                message=f"Could not invoke Hermes ({exc}); refresh state before retrying.",
                before=before_snap,
                db_committed=None,
                comment_written=None,
            )

        after_doc = self.show_snapshot(board, task_id)
        after_snap = (
            after_doc.get("snapshot")
            if isinstance(after_doc, Mapping) and isinstance(after_doc.get("snapshot"), Mapping)
            else after_doc
        )

        ok = proc.returncode == 0 and after_snap is not None
        if ok:
            message = clean_cli_message(proc.stdout, proc.stderr, fallback=f"Hermes accepted {action} for {task_id}.")
        else:
            detail = ("Hermes accepted the command, but OMH could not read back the ticket."
                      if proc.returncode == 0 else clean_cli_message(
                          proc.stdout, proc.stderr, fallback=f"Hermes exited with status {proc.returncode}."))
            message = f"{detail} Refresh to check the result before retrying."
        return TypedReceipt(
            ok=ok, outcome="applied" if ok else "unknown", action=action, board=board, task_id=task_id,
            message=message, before=before_snap, after=after_snap,
        )

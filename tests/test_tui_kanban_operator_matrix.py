"""Lane E tests: lifecycle/review policy matrix, form specs, and guarded CLI isolation."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from test_tui_kanban_actions import FixtureBoard
from omh.tui.kanban_actions import (
    ASSIGN,
    COMMENT,
    MODEL,
    SEND_BACK,
    UNBLOCK,
    KanbanClient,
    KanbanError,
    RefreshRequired,
    Ticket,
    TicketRef,
)
from omh.tui.kanban_guards import (
    CapabilityProbe,
    GuardedHermesClient,
    OperationCapability,
    TypedReceipt,
)
from omh.tui.kanban_lifecycle import (
    APPROVE_REVIEW,
    ARCHIVE,
    BLOCK,
    EFFORT,
    LIFECYCLE_FORM_SPECS,
    PROMOTE,
    REASSIGN,
    RECLAIM,
    REQUEST_CHANGES,
    REQUEST_REVIEW,
    RESTORE,
    SCHEDULE,
    UNASSIGN,
    WAKE,
    GuardedLifecycleExecutor,
    TicketLifecycleContext,
    build_cli_args,
    format_receipt_message,
    lifecycle_action_options,
)
from omh.tui.kanban_view import KanbanView

_CANDIDATE_SOURCE = os.environ.get("OMH_TEST_HERMES_CANDIDATE")
CANDIDATE_REPO = Path(_CANDIDATE_SOURCE) if _CANDIDATE_SOURCE else Path("/nonexistent/omh-hermes-candidate")
CANDIDATE_PYTHON = CANDIDATE_REPO / ".venv" / "bin" / "python"


def make_ticket(
    *,
    id: str = "t_00000001",
    board: str = "default",
    title: str = "Ticket",
    status: str = "ready",
    claimed: bool = False,
    block_kind: str | None = None,
    assignee: str = "",
) -> Ticket:
    return Ticket(
        ref=TicketRef(board, id),
        title=title,
        status=status,
        claimed=claimed,
        block_kind=block_kind,
        assignee=assignee,
    )


def _candidate_available() -> bool:
    return CANDIDATE_PYTHON.exists() and (CANDIDATE_REPO / "hermes_cli" / "kanban_preconditions.py").exists()


def _full_probe() -> CapabilityProbe:
    ops = {
        name: OperationCapability(
            action=name,
            guarded=True,
            atomic_comment=name in {"block", "schedule", "unblock", "reopen-review"},
            post_commit_worker_signal=name in {"reclaim", "reassign", "archive"},
        )
        for name in (
            "assign",
            "reassign",
            "reclaim",
            "set-model",
            "block",
            "schedule",
            "unblock",
            "promote",
            "request-review",
            "request-changes",
            "reopen-review",
            "complete",
            "archive",
            "comment",
        )
    }
    return CapabilityProbe(
        supported=True,
        contract="hermes-kanban-operator-preconditions-v1",
        schema_version=1,
        revision_algorithm="v1:sha256-24",
        operations=ops,
        unsupported={
            "set-reasoning-effort": "No CLI command exists for per-task reasoning_effort on this host.",
            "restore-archived": "No CLI command exists to restore an archived task on this host.",
        },
    )


class LifecyclePolicyMatrixTests(unittest.TestCase):
    def _opt_map(self, ticket, *, context=None, probe=None):
        opts = lifecycle_action_options(ticket, probe=probe or _full_probe(), context=context)
        return {o.action.key: o for o in opts}

    def test_single_policy_distinguishes_parked_and_claimed_review(self):
        parked = make_ticket(id="t_11111111", status="review", claimed=False)
        opts = self._opt_map(parked)
        self.assertTrue(opts[SEND_BACK.key].enabled)
        self.assertTrue(opts[APPROVE_REVIEW.key].enabled)
        self.assertTrue(opts[APPROVE_REVIEW.key].confirm)
        self.assertNotIn(REQUEST_CHANGES.key, opts)

        # Unsatisfied parents block approval but allow send-back.
        ctx_unsat = TicketLifecycleContext(
            status="review",
            claimed=False,
            parents_satisfied=False,
            unsatisfied_parents=("t_00000001",),
        )
        opts_unsat = self._opt_map(parked, context=ctx_unsat)
        self.assertTrue(opts_unsat[SEND_BACK.key].enabled)
        self.assertFalse(opts_unsat[APPROVE_REVIEW.key].enabled)
        self.assertIn("t_00000001", opts_unsat[APPROVE_REVIEW.key].disabled_reason)

        # Claimed review disables send-back and approve; exposes reclaim.
        claimed_review = make_ticket(id="t_11111112", status="review", claimed=True)
        opts_claimed = self._opt_map(claimed_review)
        self.assertFalse(opts_claimed[SEND_BACK.key].enabled)
        self.assertIn("claim", opts_claimed[SEND_BACK.key].disabled_reason.lower())
        self.assertFalse(opts_claimed[APPROVE_REVIEW.key].enabled)
        self.assertTrue(opts_claimed[RECLAIM.key].enabled)

    def test_active_review_run_exposes_request_changes_and_blocks_naive_assign(self):
        running = make_ticket(id="t_22222222", status="running", claimed=True, assignee="bot-a")
        ctx = TicketLifecycleContext(
            status="running",
            claimed=True,
            current_run_id=42,
            assignee="bot-a",
            active_review_run=True,
            has_implementer_provenance=True,
        )
        opts = self._opt_map(running, context=ctx)
        self.assertTrue(opts[REQUEST_CHANGES.key].enabled)
        self.assertFalse(opts[ASSIGN.key].enabled)
        self.assertIn("Reclaim", opts[ASSIGN.key].disabled_reason)
        self.assertTrue(opts[REASSIGN.key].enabled)
        self.assertTrue(opts[RECLAIM.key].enabled)
        self.assertFalse(opts[BLOCK.key].enabled)
        self.assertFalse(opts[SCHEDULE.key].enabled)
        self.assertFalse(opts[REQUEST_REVIEW.key].enabled)
        # Next-run model override stays available on running (applies next dispatch).
        self.assertTrue(opts[MODEL.key].enabled)

    def test_todo_and_blocked_parent_gating_and_unblock_vs_wake(self):
        todo = make_ticket(id="t_33333333", status="todo", claimed=False)
        opts_unsat = self._opt_map(
            todo,
            context=TicketLifecycleContext(
                status="todo",
                parents_satisfied=False,
                unsatisfied_parents=("t_99999999",),
            ),
        )
        self.assertFalse(opts_unsat[PROMOTE.key].enabled)
        self.assertIn("t_99999999", opts_unsat[PROMOTE.key].disabled_reason)
        self.assertTrue(opts_unsat[SCHEDULE.key].enabled)

        needs_you = make_ticket(id="t_44444444", status="blocked", block_kind="needs_input", claimed=False)
        opts_needs = self._opt_map(needs_you)
        self.assertTrue(opts_needs[UNBLOCK.key].enabled)
        self.assertNotIn(WAKE.key, opts_needs)

        dep_blocked = make_ticket(id="t_55555555", status="blocked", block_kind="dependency", claimed=False)
        opts_dep = self._opt_map(dep_blocked)
        self.assertTrue(opts_dep[WAKE.key].enabled)

        scheduled = make_ticket(id="t_66666666", status="scheduled", claimed=False)
        opts_sched = self._opt_map(scheduled)
        self.assertTrue(opts_sched[WAKE.key].enabled)

    def test_unsupported_effort_and_restore_and_older_host_fail_closed(self):
        ready = make_ticket(id="t_77777777", status="ready", assignee="bot-a")
        opts = self._opt_map(ready)
        self.assertFalse(opts[EFFORT.key].enabled)
        self.assertIn("reasoning_effort", opts[EFFORT.key].disabled_reason)
        self.assertTrue(opts[REQUEST_REVIEW.key].enabled)
        self.assertTrue(opts[UNASSIGN.key].enabled)

        archived = make_ticket(id="t_88888888", status="archived")
        opts_arch = self._opt_map(archived)
        self.assertFalse(opts_arch[RESTORE.key].enabled)
        self.assertIn("restore", opts_arch[RESTORE.key].disabled_reason.lower())
        self.assertFalse(opts_arch[ASSIGN.key].enabled)
        self.assertFalse(opts_arch[MODEL.key].enabled)

        # Older host without capabilities disables all guarded writes with probe reason.
        old_probe = CapabilityProbe(supported=False, reason="Hermes host lacks capabilities probe.")
        opts_old = self._opt_map(ready, probe=old_probe)
        self.assertFalse(opts_old[COMMENT.key].enabled)
        self.assertIn("capabilities", opts_old[COMMENT.key].disabled_reason)

    def test_kanban_view_consumes_single_lifecycle_policy_in_direct_and_details(self):
        board = FixtureBoard()
        review_ticket = make_ticket(id="t_12121212", status="review", claimed=False)
        board.tickets = [review_ticket]
        provider = lambda ticket, info: lifecycle_action_options(ticket, info, probe=_full_probe())  # noqa: E731
        from threading import Event

        from omh.tui.keys import CHAR, ENTER, Key

        wake = Event()
        view = KanbanView(board, wake.set, board.tickets, action_provider=provider)
        view.handle_key(Key(CHAR, "a"), 12)
        self.assertTrue(wake.wait(5))
        wake.clear()
        self.assertTrue(view.take())
        direct_keys = [o.action.key for o in view._action_options()]
        self.assertIn(APPROVE_REVIEW.key, direct_keys)
        self.assertIn(SEND_BACK.key, direct_keys)
        self.assertIn(ARCHIVE.key, direct_keys)
        self.assertTrue(all(key in LIFECYCLE_FORM_SPECS for key in direct_keys))
        view._back_to_list()
        view.handle_key(Key(ENTER), 12)
        self.assertTrue(wake.wait(5))
        wake.clear()
        self.assertTrue(view.take())
        view.handle_key(Key(CHAR, "a"), 12)
        self.assertTrue(wake.wait(5))
        self.assertTrue(view.take())
        self.assertEqual([o.action.key for o in view._action_options()], direct_keys)


class LifecycleFormAndCliArgTests(unittest.TestCase):
    def test_build_cli_args_rejects_unsafe_or_unsupported_inputs(self):
        review = make_ticket(id="t_11111111", status="review", claimed=False)
        ready = make_ticket(id="t_22222222", status="ready", claimed=False, assignee="bot-a")

        # Never allow approve/complete on a non-review ticket.
        with self.assertRaises(KanbanError):
            build_cli_args(APPROVE_REVIEW, ready, "looks good")

        # Approve on parked review builds `complete` without `--force`.
        cmd, argv = build_cli_args(APPROVE_REVIEW, review, "verified")
        self.assertEqual(cmd, "complete")
        self.assertNotIn("--force", argv)
        self.assertEqual(argv, ["t_11111111", "--result", "verified"])

        # Unsupported ops raise KanbanError immediately.
        with self.assertRaises(KanbanError):
            build_cli_args(EFFORT, ready, "high")
        with self.assertRaises(KanbanError):
            build_cli_args(RESTORE, make_ticket(id="t_33333333", status="archived"), "")

        # Block validates kind and reason; schedule validates duration/ISO.
        cmd, argv = build_cli_args(BLOCK, ready, {"kind": "capability", "reason": "Need GPU"})
        self.assertEqual((cmd, argv), ("block", ["--kind", "capability", "t_22222222", "Need GPU"]))
        with self.assertRaises(KanbanError):
            build_cli_args(BLOCK, ready, {"kind": "bogus", "reason": "x"})
        with self.assertRaises(KanbanError):
            build_cli_args(SCHEDULE, ready, {"until": "tomorrowish"})
        cmd, argv = build_cli_args(SCHEDULE, ready, {"until": "2026-12-10T09:00:00Z", "reason": "cooldown"})
        self.assertEqual((cmd, argv), ("schedule", ["--until", "2026-12-10T09:00:00Z", "t_22222222", "cooldown"]))

        # Unassign / Reassign / Model
        self.assertEqual(build_cli_args(UNASSIGN, ready, ""), ("assign", ["t_22222222", "none"]))
        self.assertEqual(
            build_cli_args(REASSIGN, ready, {"profile": "bot-b", "reason": "stuck"}, profiles=("bot-a", "bot-b")),
            ("reassign", ["t_22222222", "bot-b", "--reclaim", "--reason", "stuck"]),
        )
        self.assertEqual(
            build_cli_args(MODEL, ready, "openrouter::anthropic/claude-sonnet-4"),
            ("set-model", ["t_22222222", "--provider=openrouter", "anthropic/claude-sonnet-4"]),
        )


class IsolatedGuardedLifecycleIntegrationTests(unittest.TestCase):
    def setUp(self):
        if not _candidate_available():
            self.skipTest("Hermes candidate worktree not present.")
        self._tmp_dir = tempfile.mkdtemp(prefix="omh-kanban-e-")
        self.home = Path(self._tmp_dir) / "hermes-home"
        self.home.mkdir()
        self.kanban_home = self.home / "kanban"
        self.kanban_home.mkdir()
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["HERMES_HOME"] = str(self.home)
        self.env["HERMES_KANBAN_HOME"] = str(self.kanban_home)
        for key in ("HERMES_KANBAN_TASK", "HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_KANBAN_DB"):
            self.env.pop(key, None)

        self.cmd = (str(CANDIDATE_PYTHON), "-m", "hermes_cli.main")
        self.guard = GuardedHermesClient(self.env, kanban_home=self.kanban_home, hermes_cmd=self.cmd)
        self.read = KanbanClient(self.env)
        self.executor = GuardedLifecycleExecutor(self.read, self.guard)

        # Create a small profile directory so profile validation works if needed.
        (self.home / "profiles" / "alpha").mkdir(parents=True)
        (self.home / "profiles" / "beta").mkdir(parents=True)

        # Seed isolated board with parent + child + review + running tickets.
        self._cli("kanban", "init")
        self.parent_id = self._create_task("Parent task", status="todo")
        self.child_id = self._create_task("Child task", status="todo", parent=self.parent_id)
        self.work_id = self._create_task("Lifecycle work", status="ready")

    def tearDown(self):
        shutil.rmtree(self._tmp_dir, ignore_errors=True)

    def _cli(self, *args: str) -> str:
        proc = subprocess.run(
            [*self.cmd, *args],
            env=self.env,
            cwd=str(CANDIDATE_REPO),
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise AssertionError(f"CLI failed ({proc.returncode}): {args}\n{proc.stdout}\n{proc.stderr}")
        return proc.stdout

    def _create_task(self, title: str, *, status: str = "todo", parent: str | None = None) -> str:
        out = self._cli("kanban", "--board", "default", "create", title, "--json")
        data = json.loads(out)
        tid = data["id"]
        if parent:
            self._cli("kanban", "--board", "default", "link", parent, tid)
        if status == "ready" and data.get("status") != "ready":
            self._cli("kanban", "--board", "default", "promote", tid, "--json")
        return tid

    def _db_conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.kanban_home / "kanban.db")

    def test_full_lifecycle_transitions_and_parent_claim_guards(self):
        # 1. Parent incomplete blocks promote on child.
        child = self.read.state(TicketRef("default", self.child_id))
        ctx, pin = self.executor.inspect_context(child)
        self.assertFalse(ctx.parents_satisfied)
        opts = {o.action.key: o for o in lifecycle_action_options(child, probe=self.executor.capabilities(), context=ctx)}
        self.assertFalse(opts[PROMOTE.key].enabled)
        self.assertIn(self.parent_id, opts[PROMOTE.key].disabled_reason)

        # Direct guarded call also fails with RefreshRequired because policy refuses before write.
        with self.assertRaises(RefreshRequired):
            self.executor.execute(child, PROMOTE, "")

        # 2. Assign -> Model -> Block -> Wake -> Request review -> Send back -> Request review -> Approve -> Archive
        work = self.read.state(TicketRef("default", self.work_id))
        res = self.executor.execute(work, ASSIGN, "alpha", profiles=("alpha", "beta"))
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.assignee, "alpha")

        res = self.executor.execute(res.ticket, MODEL, "openrouter::anthropic/claude-sonnet-4")
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.provider, "openrouter")

        res = self.executor.execute(res.ticket, BLOCK, {"kind": "needs_input", "reason": "Need API key"})
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "blocked")

        res = self.executor.execute(res.ticket, UNBLOCK, "Key added")
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "ready")

        res = self.executor.execute(res.ticket, SCHEDULE, {"until": "2026-12-10T09:00:00Z", "reason": "Wait window"})
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "scheduled")

        res = self.executor.execute(res.ticket, WAKE, "Resume now")
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "ready")

        res = self.executor.execute(res.ticket, REQUEST_REVIEW, {"summary": "PR ready"})
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "review")

        res = self.executor.execute(res.ticket, SEND_BACK, "Add unit test")
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "ready")

        res = self.executor.execute(res.ticket, REQUEST_REVIEW, {"summary": "Unit test added"})
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "review")

        res = self.executor.execute(res.ticket, APPROVE_REVIEW, "LGTM")
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "done")

        res = self.executor.execute(res.ticket, ARCHIVE, "")
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "archived")

        # 3. Archived ticket disables restore with native reason and never executes mutator.
        arch_ctx, _ = self.executor.inspect_context(res.ticket)
        arch_opts = {
            o.action.key: o
            for o in lifecycle_action_options(res.ticket, probe=self.executor.capabilities(), context=arch_ctx)
        }
        self.assertFalse(arch_opts[RESTORE.key].enabled)
        self.assertIn("No CLI command", arch_opts[RESTORE.key].disabled_reason)

    def test_contention_conflict_and_unknown_timeout_do_not_retry(self):
        work = self.read.state(TicketRef("default", self.work_id))
        _, pin = self.executor.inspect_context(work)
        self.assertIsNotNone(pin)

        # Two concurrent operators with the same pin: block vs schedule.
        barrier = threading.Barrier(2)
        outcomes: list[str] = []

        def run_op(action, payload):
            barrier.wait(timeout=5)
            try:
                res = self.executor.execute(work, action, payload, pin=pin)
                outcomes.append(res.receipt.outcome)
            except RefreshRequired as exc:
                outcomes.append(f"refresh:{exc}")

        t1 = threading.Thread(target=run_op, args=(BLOCK, {"kind": "needs_input", "reason": "A"}))
        t2 = threading.Thread(target=run_op, args=(SCHEDULE, {"until": "2026-12-10T09:00:00Z", "reason": "B"}))
        t1.start()
        t2.start()
        t1.join(timeout=30)
        t2.join(timeout=30)

        self.assertEqual(len(outcomes), 2)
        self.assertEqual(sum(1 for o in outcomes if o == "applied"), 1)
        self.assertEqual(sum(1 for o in outcomes if o.startswith("refresh:")), 1)

        self.executor.capabilities()
        with mock.patch(
            "omh.tui.kanban_guards.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="hermes", timeout=30),
        ) as mocked_run:
            with self.assertRaises(RefreshRequired) as ctx_err:
                self.executor.execute(work, COMMENT, "check timeout", pin=pin)
            self.assertIn("unknown", str(ctx_err.exception).lower())
            self.assertEqual(mocked_run.call_count, 1)

    def test_partial_worker_signal_and_active_review_request_changes(self):
        # Set up a review task and claim it via a simulated active review run.
        work = self.read.state(TicketRef("default", self.work_id))
        self.executor.execute(work, ASSIGN, "alpha")
        work = self.read.state(work.ref)
        self.executor.execute(work, REQUEST_REVIEW, {"summary": "Ready for review"})

        with closing(self._db_conn()) as conn:
            conn.execute(
                "INSERT INTO task_runs (task_id, profile, status, started_at) VALUES (?, 'beta', 'running', '2026-12-09T00:00:00Z')",
                (self.work_id,),
            )
            run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "UPDATE tasks SET status='running', claim_lock='beta:123', worker_pid=999999, current_run_id=? WHERE id=?",
                (run_id, self.work_id),
            )
            conn.execute(
                "INSERT INTO task_events (task_id, kind, run_id, payload, created_at) VALUES (?, 'claimed', ?, ?, '2026-12-09T00:00:00Z')",
                (self.work_id, run_id, json.dumps({"source_status": "review"})),
            )
            conn.commit()

        active_review = self.read.state(work.ref)
        ctx, pin = self.executor.inspect_context(active_review)
        self.assertTrue(ctx.active_review_run)
        opts = {
            o.action.key: o
            for o in lifecycle_action_options(active_review, probe=self.executor.capabilities(), context=ctx)
        }
        self.assertTrue(opts[REQUEST_CHANGES.key].enabled)
        self.assertFalse(opts[ASSIGN.key].enabled)

        res = self.executor.execute(active_review, REQUEST_CHANGES, "Fix edge case", pin=pin)
        self.assertTrue(res.receipt.ok)
        self.assertEqual(res.ticket.status, "ready")
        self.assertEqual(res.ticket.assignee, "alpha")

        # Partial worker-signal receipt formatting & RefreshRequired behavior.
        partial_receipt = TypedReceipt(
            ok=False,
            outcome="partial",
            action="reclaim",
            board="default",
            task_id=self.work_id,
            message="Worker PID did not exit",
            db_committed=True,
            worker_signal={"status": "error"},
        )
        msg = format_receipt_message(RECLAIM, partial_receipt)
        self.assertIn("DB committed", msg)
        self.assertIn("worker signal", msg.lower())


if __name__ == "__main__":
    unittest.main()

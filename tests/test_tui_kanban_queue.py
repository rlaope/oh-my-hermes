"""Tests for native OMH TUI Queue for Hermes advisory preview, confirmation, and stock apply."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fixtures.kanban_full.build_fixture import SCHEMA_SQL
from omh.tui.kanban_actions import KanbanClient, Ticket, TicketRef
from omh.tui.kanban_guards import (
    CapabilityProbe,
    GuardedHermesClient,
    OperationCapability,
)
from omh.tui.kanban_query import BoardInfo
from omh.tui.kanban_ticket import (
    TicketEvidenceReader,
    TicketIntegration,
    TicketMutator,
    TriageCaptureSubpage,
)
from omh.tui.kanban_view import KanbanView
from omh.tui.keys import CHAR, ENTER, ESCAPE, Key
from _kanban_stock import isolated_stock_command, isolated_stock_env


class _StubClient(KanbanClient):
    def __init__(self, board: str = "demo") -> None:
        super().__init__({})
        self._board = board

    def board(self) -> str:
        return self._board

    def list(self, board: str | None = None) -> list[Ticket]:
        return []


class QueueForHermesFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HERMES_KANBAN_HOME": str(self.root)}
        self.board_dir = self.root / "kanban" / "boards" / "demo"
        self.board_dir.mkdir(parents=True)
        (self.board_dir / "board.json").write_text(
            json.dumps({"slug": "demo", "archived": False, "dispatch_enabled": True, "default_assignee": "worker1"}),
            encoding="utf-8",
        )
        self.db_path = self.board_dir / "kanban.db"
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript(SCHEMA_SQL)
            conn.execute(
                "INSERT INTO tasks (id, title, body, assignee, status, priority, created_at) "
                "VALUES ('t_00001111', 'Existing', '', 'worker1', 'ready', 0, 1000)"
            )
            conn.commit()
        finally:
            conn.close()
        self.guarded = GuardedHermesClient(self.env, kanban_home=str(self.root), hermes_cmd=["hermes-fake"])
        self.mutator = TicketMutator(self.guarded, environ=self.env, root=self.root)
        self.board_info = BoardInfo(
            slug="demo",
            path=self.board_dir,
            is_current=True,
            is_archived=False,
            dispatch_enabled=True,
            default_assignee="worker1",
        )

    def test_preview_and_apply_cli_flags_and_dispatch_wording(self) -> None:
        calls: list[tuple[str, ...]] = []

        def fake_raw(*args: str) -> subprocess.CompletedProcess[str]:
            calls.append(args)
            return subprocess.CompletedProcess(
                ["hermes", *args],
                0,
                stdout=json.dumps({"id": "t_1111aaaa", "status": "ready", "assignee": "default"}),
                stderr="",
            )

        with patch.object(self.guarded, "_run_raw", side_effect=fake_raw):
            preview = self.mutator.preview_queue_for_hermes(
                "demo", "Ship feature", body="details", priority=2, idempotency_key="req-123"
            )
            self.assertEqual(len(calls), 0)
            self.assertTrue(preview.ok)
            self.assertEqual(preview.outcome, "dry_run")
            self.assertEqual(preview.would_status, "ready")
            self.assertEqual(preview.effective_assignee, "")
            self.assertEqual(preview.owner_source, "hermes_default")
            self.assertFalse(preview.would_dispatch)
            self.assertIsNone(preview.dispatch_enabled)
            self.assertTrue(preview.policy_digest.startswith("omh:"))
            self.assertEqual(preview.draft_title, "Ship feature")
            self.assertEqual(preview.draft_body, "details")
            self.assertEqual(preview.draft_priority, 2)
            self.assertIn("Hermes profile config default", preview.dispatch_eligibility_note)
            self.assertIn("does not launch a worker", preview.dispatch_eligibility_note)
            self.assertNotIn("Eligible for gateway dispatch", preview.dispatch_eligibility_note)

            res = self.mutator.queue_for_hermes(
                "demo", "Ship feature", body="details", priority=2, preview=preview
            )
            self.assertTrue(res.ok)
            self.assertEqual(res.outcome, "applied")
            self.assertEqual(res.task_id, "t_1111aaaa")
            self.assertEqual(res.status, "ready")
            self.assertEqual(res.assignee, "default")
            self.assertTrue(res.db_committed)
            self.assertIn("no worker launched by OMH", res.message)
            self.assertNotIn("eligible for gateway dispatch", res.message)

        self.assertEqual(len(calls), 1)
        live_cmd = calls[0]
        self.assertNotIn("--dry-run", live_cmd)
        self.assertNotIn("--admission", live_cmd)
        self.assertIn("--idempotency-key", live_cmd)
        self.assertIn("req-123", live_cmd)
        self.assertEqual(live_cmd[-2:], ("--", "Ship feature"))

    def test_discrepancy_reporting_and_draft_drift_rejection(self) -> None:
        preview = self.mutator.preview_queue_for_hermes(
            "demo", "Ship feature", body="details", priority=2, assignee="worker1", idempotency_key="req-disc"
        )
        self.assertTrue(preview.ok)
        self.assertEqual(preview.effective_assignee, "worker1")

        # Draft drift is rejected before invoking stock CLI.
        with patch.object(self.guarded, "_run_raw") as run_mock:
            drifted = self.mutator.queue_for_hermes(
                "demo", "Changed title", body="details", priority=2, assignee="worker1", preview=preview
            )
        run_mock.assert_not_called()
        self.assertFalse(drifted.ok)
        self.assertEqual(drifted.outcome, "conflict")
        self.assertEqual(drifted.conflict_code, "draft_drift")

        # Actual create status/owner discrepancies are reported in message.
        with patch.object(
            self.guarded,
            "_run_raw",
            return_value=subprocess.CompletedProcess(
                ["hermes"],
                0,
                stdout=json.dumps({"id": "t_2222bbbb", "status": "todo", "assignee": "other"}),
                stderr="",
            ),
        ):
            res = self.mutator.queue_for_hermes(
                "demo", "Ship feature", body="details", priority=2, assignee="worker1", preview=preview
            )
        self.assertTrue(res.ok)
        self.assertEqual(res.status, "todo")
        self.assertEqual(res.assignee, "other")
        self.assertIn("expected status ready, got todo", res.message)
        self.assertIn("expected owner worker1, got other", res.message)

    def test_fail_closed_rejections_and_no_silent_retry(self) -> None:
        # Fenced worker host
        fenced_mutator = TicketMutator(
            self.guarded, environ={**self.env, "HERMES_KANBAN_TASK": "t_active"}, root=self.root
        )
        fenced_prev = fenced_mutator.preview_queue_for_hermes("demo", "Blocked")
        self.assertFalse(fenced_prev.ok)
        self.assertEqual(fenced_prev.outcome, "unsupported")
        self.assertEqual(fenced_prev.conflict_code, "fenced_worker")

        # Unsupported host (no queue-admission capability)
        with patch.object(
            self.guarded,
            "probe_capabilities",
            return_value=CapabilityProbe(
                supported=True,
                operations={"create": OperationCapability(action="create", guarded=True)},
            ),
        ):
            unsup = self.mutator.preview_queue_for_hermes("demo", "Old host")
            self.assertFalse(unsup.ok)
            self.assertEqual(unsup.outcome, "unsupported")

        # Missing parent fails closed locally
        missing_parent = self.mutator.preview_queue_for_hermes("demo", "Child", parents=("t_9999ffff",))
        self.assertFalse(missing_parent.ok)
        self.assertEqual(missing_parent.outcome, "conflict")
        self.assertEqual(missing_parent.conflict_code, "missing_parent")

        # Malformed or incomplete stock CLI payload on apply -> outcome="unknown", db_committed=None
        preview = self.mutator.preview_queue_for_hermes("demo", "Payload test", idempotency_key="k-bad")
        self.assertTrue(preview.ok)
        for label, stdout_text in (
            ("malformed_json", "{not-json"),
            ("non_mapping", "[]"),
            ("missing_id", json.dumps({"status": "ready"})),
        ):
            with self.subTest(case=label), patch.object(
                self.guarded,
                "_run_raw",
                return_value=subprocess.CompletedProcess(["hermes"], 0, stdout=stdout_text, stderr=""),
            ):
                res = self.mutator.queue_for_hermes("demo", "Payload test", preview=preview)
                self.assertFalse(res.ok)
                self.assertEqual(res.outcome, "unknown")
                self.assertIsNone(res.db_committed)

        # Timeout on live apply -> outcome="unknown", no retry, UI locks submission
        good_prev = self.mutator.preview_queue_for_hermes("demo", "Timeout task", idempotency_key="k-timeout")
        call_count = 0

        def timeout_raw(*_args: str) -> subprocess.CompletedProcess[str]:
            nonlocal call_count
            call_count += 1
            raise subprocess.TimeoutExpired(["hermes"], 15)

        with patch.object(self.guarded, "_run_raw", side_effect=timeout_raw):
            form = TriageCaptureSubpage("demo", self.board_info, self.mutator)
            for ch in "Timeout task":
                form.handle_key(Key(CHAR, ch), 20)
            form.queue_preview = good_prev
            form.queue_confirming = True
            form.handle_key(Key(CHAR, "y"), 20)
            self.assertEqual(call_count, 1)
            self.assertIsNotNone(form.last_result)
            assert form.last_result is not None
            self.assertEqual(form.last_result.outcome, "unknown")
            self.assertTrue(form._submit_locked)

    def test_tui_default_cancel_preserves_draft_and_ctrl_q_background_flow(self) -> None:
        view = KanbanView(
            _StubClient("demo"),
            tickets=[Ticket(TicketRef("demo", "t_00001111"), "Existing", "ready")],
            board="demo",
            wake=lambda: None,
        )
        reader = TicketEvidenceReader(self.env, root=self.root, guarded_client=self.guarded)
        integration = TicketIntegration(reader=reader, mutator=self.mutator)
        integration.on_create(view)
        self.assertEqual(view.page, "subpage")
        form = view._subpage
        self.assertIsInstance(form, TriageCaptureSubpage)
        assert isinstance(form, TriageCaptureSubpage)

        self.assertIn("Ctrl+P", " ".join(form.hints()))
        self.assertIn("Ctrl+Q", " ".join(form.hints()))
        for ch in "Queued draft":
            view.handle_key(Key(CHAR, ch), 24)

        preview_gate = threading.Event()
        real_preview = self.mutator.preview_queue_for_hermes

        def gated_preview(*args, **kwargs):
            preview_gate.wait(timeout=2)
            return real_preview(*args, **kwargs)

        def fake_raw(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                ["hermes", *args],
                0,
                stdout=json.dumps({"id": "t_2222bbbb", "status": "ready", "assignee": ""}),
                stderr="",
            )

        with (
            patch.object(self.mutator, "preview_queue_for_hermes", side_effect=gated_preview),
            patch.object(self.guarded, "_run_raw", side_effect=fake_raw),
        ):
            # 1. Trigger Ctrl+Q and cancel via Esc while pending -> draft preserved
            view.handle_key(Key(CHAR, "q", ctrl=True), 24)
            self.assertEqual(view.pending, "queue_preview")
            self.assertTrue(form.queue_preview_loading)
            view.handle_key(Key(ESCAPE), 24)
            self.assertFalse(form.queue_preview_loading)
            preview_gate.set()
            deadline = time.monotonic() + 2.0
            while view.pending and time.monotonic() < deadline:
                view.take()
                time.sleep(0.01)
            view.take()
            self.assertFalse(form.queue_confirming)
            self.assertEqual(form.title_composer.text, "Queued draft")

            # 2. Trigger Ctrl+Q again, let preview complete -> Enter defaults to Cancel
            view.handle_key(Key(CHAR, "q", ctrl=True), 24)
            deadline = time.monotonic() + 2.0
            while not form.queue_confirming and time.monotonic() < deadline:
                view.take()
                time.sleep(0.01)
            self.assertTrue(form.queue_confirming)
            view.handle_key(Key(ENTER), 24)
            self.assertFalse(form.queue_confirming)
            self.assertEqual(form.title_composer.text, "Queued draft")

            # 3. Trigger Ctrl+Q, confirm with 'y' -> background apply, closes subpage
            view.handle_key(Key(CHAR, "q", ctrl=True), 24)
            deadline = time.monotonic() + 2.0
            while not form.queue_confirming and time.monotonic() < deadline:
                view.take()
                time.sleep(0.01)
            view.handle_key(Key(CHAR, "y"), 24)
            deadline = time.monotonic() + 2.0
            while form.queue_applying and time.monotonic() < deadline:
                view.take()
                time.sleep(0.01)
            self.assertIsNotNone(form.last_result)
            assert form.last_result is not None
            self.assertTrue(form.last_result.ok)
            self.assertEqual(form.last_result.task_id, "t_2222bbbb")
            self.assertEqual(view.page, "list")
            self.assertIn("t_2222bbbb", view.message)


class LiveStockQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        cmd_info = isolated_stock_command()
        if cmd_info is None:
            self.skipTest("Isolated stock Hermes checkout not present")
        self.stock_cmd, self.stock_overrides = cmd_info

    def test_live_stock_preview_and_guarded_queue_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = isolated_stock_env(tmp, self.stock_overrides)

            def cli(*args: str) -> str:
                proc = subprocess.run(
                    [*self.stock_cmd, "kanban", *args],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                return proc.stdout

            (Path(tmp) / "config.yaml").write_text(
                "kanban:\n  default_assignee: default\n  dispatch_in_gateway: true\n",
                encoding="utf-8",
            )
            cli("boards", "create", "demo")
            guarded = GuardedHermesClient(
                env,
                kanban_home=tmp,
                hermes_cmd=list(self.stock_cmd),
            )
            mutator = TicketMutator(guarded, environ=env, root=Path(tmp))

            preview = mutator.preview_queue_for_hermes("demo", "Stock queued task", priority=1)
            self.assertTrue(preview.ok, preview.summary)
            self.assertEqual(preview.outcome, "dry_run")
            self.assertEqual(preview.would_status, "ready")
            self.assertEqual(preview.owner_source, "hermes_default")
            self.assertTrue(preview.policy_digest.startswith("omh:"))

            res = mutator.queue_for_hermes("demo", "Stock queued task", priority=1, preview=preview)
            self.assertTrue(res.ok, res.message)
            self.assertEqual(res.outcome, "applied")
            self.assertIsNotNone(res.task_id)
            self.assertEqual(res.status, "ready")

            # Re-running with same idempotency key after refreshing preview is idempotent_replay, not duplicate task
            replay_preview = mutator.preview_queue_for_hermes(
                "demo", "Stock queued task", priority=1, idempotency_key=preview.idempotency_key
            )
            self.assertTrue(replay_preview.ok, replay_preview.summary)
            self.assertTrue(replay_preview.idempotent_replay)
            self.assertEqual(replay_preview.existing_task_id, res.task_id)
            replay = mutator.queue_for_hermes("demo", "Stock queued task", priority=1, preview=replay_preview)
            self.assertTrue(replay.ok, replay.message)
            self.assertEqual(replay.outcome, "idempotent_replay")
            self.assertEqual(replay.task_id, res.task_id)


if __name__ == "__main__":
    unittest.main()

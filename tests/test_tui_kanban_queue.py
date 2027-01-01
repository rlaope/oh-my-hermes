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
from omh.tui.kanban_actions import TASK_ID, KanbanClient, KanbanError, Ticket, TicketRef
from omh.tui.kanban_guards import (
    CapabilityProbe,
    GuardedHermesClient,
    OperationCapability,
)
from omh.tui.kanban_query import (
    FILTER_STATUSES,
    BoardInfo,
    BoardQuery,
    clean_block_reason,
    count_needs_you_sqlite,
    effective_lens,
    extract_block_reason,
    first_summary_line,
    format_age,
    lens_accepts_status,
    parse_timestamp,
    query_all_boards_needs_you,
    query_board_sqlite,
    query_tickets_memory,
    row_summary_text,
)
from omh.tui.kanban_ticket import (
    TicketEvidenceReader,
    TicketIntegration,
    TicketMutator,
    TriageCaptureSubpage,
)
from omh.tui.kanban_view import KanbanView
from omh.tui.keys import CHAR, ENTER, ESCAPE, Key
from _assertions import assert_attributes, assert_contains, assert_excludes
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
            assert_attributes(self, preview, outcome="dry_run", would_status="ready", effective_assignee="")
            self.assertEqual(preview.owner_source, "hermes_default")
            self.assertFalse(preview.would_dispatch)
            self.assertIsNone(preview.dispatch_enabled)
            self.assertTrue(preview.policy_digest.startswith("omh:"))
            assert_attributes(self, preview, draft_title="Ship feature", draft_body="details", draft_priority=2)
            self.assertIn("Hermes profile config default", preview.dispatch_eligibility_note)
            self.assertIn("does not launch a worker", preview.dispatch_eligibility_note)
            self.assertNotIn("Eligible for gateway dispatch", preview.dispatch_eligibility_note)

            res = self.mutator.queue_for_hermes(
                "demo", "Ship feature", body="details", priority=2, preview=preview
            )
            self.assertTrue(res.ok)
            self.assertEqual(res.outcome, "applied")
            assert_attributes(self, res, task_id="t_1111aaaa", status="ready", assignee="default")
            self.assertTrue(res.db_committed)
            self.assertIn("no worker launched by OMH", res.message)
            self.assertNotIn("eligible for gateway dispatch", res.message)

        self.assertEqual(len(calls), 1)
        live_cmd = calls[0]
        assert_excludes(self, live_cmd, "--dry-run", "--admission")
        assert_contains(self, live_cmd, "--idempotency-key", "req-123")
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
        assert_attributes(self, drifted, outcome="conflict", conflict_code="draft_drift")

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
        assert_attributes(self, res, status="todo", assignee="other")
        self.assertIn("expected status ready, got todo", res.message)
        self.assertIn("expected owner worker1, got other", res.message)

    def test_fail_closed_rejections_and_no_silent_retry(self) -> None:
        # Fenced worker host
        fenced_mutator = TicketMutator(
            self.guarded, environ={**self.env, "HERMES_KANBAN_TASK": "t_active"}, root=self.root
        )
        fenced_prev = fenced_mutator.preview_queue_for_hermes("demo", "Blocked")
        self.assertFalse(fenced_prev.ok)
        assert_attributes(self, fenced_prev, outcome="unsupported", conflict_code="fenced_worker")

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
        assert_attributes(self, missing_parent, outcome="conflict", conflict_code="missing_parent")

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
            assert_attributes(self, preview, would_status="ready", owner_source="hermes_default")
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


def _create_board_db(path: Path, *, with_updated_at: bool = True) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA_SQL)
    if with_updated_at:
        conn.execute("ALTER TABLE tasks ADD COLUMN updated_at REAL")
    return conn


class KanbanStripDataLayerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HERMES_KANBAN_HOME": str(self.root)}

    def test_timestamp_age_and_summary_helpers(self) -> None:
        now = 1_700_000_000.0
        self.assertEqual(parse_timestamp(now), now)
        self.assertEqual(parse_timestamp(now * 1000.0), now)
        self.assertIsNotNone(parse_timestamp("2026-04-01T12:00:00Z"))
        self.assertIsNone(parse_timestamp(None))
        self.assertIsNone(parse_timestamp(False))
        self.assertIsNone(parse_timestamp(0))
        self.assertIsNone(parse_timestamp("not-a-date"))

        self.assertEqual(format_age(now - 42, now=now), "42s")
        self.assertEqual(format_age(now - 180, now=now), "3m")
        self.assertEqual(format_age(now - 7200, now=now), "2h")
        self.assertEqual(format_age(now - 86400 * 5, now=now), "5d")
        self.assertEqual(format_age(now - 86400 * 400, now=now), "1y")
        self.assertEqual(format_age(None, now=now), "")

        self.assertEqual(clean_block_reason("initial_status"), "")
        self.assertEqual(clean_block_reason("  INITIAL_STATUS  "), "")
        self.assertEqual(clean_block_reason("Need API token"), "Need API token")
        self.assertEqual(extract_block_reason(json.dumps({"reason": "initial_status"})), "")
        self.assertEqual(
            extract_block_reason(json.dumps({"reason": "  Need approval  "})),
            "Need approval",
        )
        self.assertEqual(first_summary_line("\n\n  First   line\twith spaces \nSecond line"), "First line with spaces")
        self.assertEqual(first_summary_line("abcdef", limit=4), "abc…")
        self.assertEqual(row_summary_text("initial_status", "\nReal body line\nMore"), "Real body line")
        self.assertEqual(row_summary_text("Waiting on deploy", "Body line"), "Waiting on deploy")

    def test_needs_you_count_distinguishes_zero_and_unavailable(self) -> None:
        client = KanbanClient(self.env)
        # Fresh default board with no DB yet is 0, not None.
        self.assertEqual(client.needs_you_count(), 0)
        self.assertEqual(client.needs_you_count("default"), 0)

        # Unknown named board without DB or board.json is unavailable (None).
        self.assertIsNone(client.needs_you_count("missing-board"))
        self.assertIsNone(client.needs_you_count("../bad"))

        # Initialized empty named board (board.json only) is 0.
        empty_dir = self.root / "kanban" / "boards" / "empty"
        empty_dir.mkdir(parents=True)
        (empty_dir / "board.json").write_text('{"slug":"empty","archived":false}', encoding="utf-8")
        self.assertEqual(client.needs_you_count("empty"), 0)

        # Real board with mixed tickets obeys exact `needs` lens rules.
        demo_db = self.root / "kanban" / "boards" / "demo" / "kanban.db"
        conn = _create_board_db(demo_db)
        try:
            conn.executemany(
                "INSERT INTO tasks (id, title, status, block_kind, claim_lock, worker_pid, current_run_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1700000000.0)",
                [
                    ("t_aaaa0001", "Needs default", "blocked", None, "", None, ""),
                    ("t_aaaa0002", "Needs input", "blocked", "needs_input", "", None, ""),
                    ("t_aaaa0003", "Needs cap", "blocked", "capability", "", None, ""),
                    ("t_aaaa0004", "Dep blocked", "blocked", "dependency", "", None, ""),
                    ("t_aaaa0005", "Claimed blocked", "blocked", "needs_input", "lock-1", None, ""),
                    ("t_aaaa0006", "Worker blocked", "blocked", "needs_input", "", 1234, ""),
                    ("t_aaaa0007", "Run blocked", "blocked", "needs_input", "", None, "run-9"),
                    ("t_aaaa0008", "Ready task", "ready", None, "", None, ""),
                    ("bad-id", "Malformed", "blocked", "needs_input", "", None, ""),
                ],
            )
            conn.commit()
            self.assertEqual(count_needs_you_sqlite(conn, TASK_ID), 3)
        finally:
            conn.close()
        self.assertEqual(client.needs_you_count("demo"), 3)

        # Board with valid DB and zero matching tickets returns 0.
        zero_db = self.root / "kanban" / "boards" / "zero" / "kanban.db"
        conn = _create_board_db(zero_db)
        try:
            conn.execute(
                "INSERT INTO tasks (id, title, status, created_at) VALUES ('t_bbbb0001', 'Ready', 'ready', 1700000000.0)"
            )
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(client.needs_you_count("zero"), 0)

        # Corrupt DB, missing schema, symlink, and fenced client all return None.
        corrupt_db = self.root / "kanban" / "boards" / "corrupt" / "kanban.db"
        corrupt_db.parent.mkdir(parents=True)
        corrupt_db.write_bytes(b"not a sqlite db")
        self.assertIsNone(client.needs_you_count("corrupt"))

        bad_schema_db = self.root / "kanban" / "boards" / "badschema" / "kanban.db"
        bad_schema_db.parent.mkdir(parents=True)
        c2 = sqlite3.connect(bad_schema_db)
        try:
            c2.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, status TEXT)")
            c2.commit()
            self.assertIsNone(count_needs_you_sqlite(c2, TASK_ID))
        finally:
            c2.close()
        self.assertIsNone(client.needs_you_count("badschema"))

        sym_dir = self.root / "kanban" / "boards" / "symboard"
        sym_dir.mkdir(parents=True)
        (sym_dir / "kanban.db").symlink_to(demo_db)
        self.assertIsNone(client.needs_you_count("symboard"))

        fenced = KanbanClient({**self.env, "HERMES_KANBAN_TASK": "t_aaaa0001"})
        self.assertIsNone(fenced.needs_you_count("demo"))

    def test_row_age_and_summary_never_shows_initial_status(self) -> None:
        now = 1_700_000_000.0
        db_path = self.root / "kanban.db"
        conn = _create_board_db(db_path, with_updated_at=True)
        try:
            conn.executemany(
                "INSERT INTO tasks (id, title, status, body, block_kind, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    ("t_11110001", "Real reason", "blocked", "Body fallback", "needs_input", now - 7200, now - 300),
                    ("t_11110002", "Placeholder reason", "blocked", "\n\nFirst real body line\nLine two", "needs_input", now - 3600, None),
                    ("t_11110003", "Triage item", "triage", "Triage summary text\nSecond line", None, now - 120, now - 30),
                ],
            )
            conn.executemany(
                "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, 'blocked', ?, ?)",
                [
                    ("t_11110001", json.dumps({"reason": "Old reason"}), now - 500),
                    ("t_11110001", json.dumps({"reason": "Need staging credentials\nsecond line"}), now - 400),
                    ("t_11110002", json.dumps({"reason": "Stale older reason"}), now - 300),
                    ("t_11110002", json.dumps({"reason": "initial_status"}), now - 200),
                ],
            )
            conn.commit()
            page = query_board_sqlite(
                conn,
                BoardQuery(board="default", lens="all"),
                None,
                TASK_ID,
                Ticket,
                TicketRef,
                now=now,
            )
        finally:
            conn.close()

        by_id = {t.ref.id: t for t in page.tickets}
        self.assertEqual(by_id["t_11110001"].summary, "Need staging credentials")
        self.assertEqual(by_id["t_11110001"].age, "5m")
        self.assertEqual(by_id["t_11110002"].summary, "First real body line")
        self.assertEqual(by_id["t_11110002"].age, "1h")
        self.assertEqual(by_id["t_11110003"].summary, "Triage summary text")
        self.assertEqual(by_id["t_11110003"].age, "30s")
        for ticket in page.tickets:
            self.assertNotIn("initial_status", ticket.summary.lower())
            self.assertEqual(len(ticket.checkpoint), 10)

        # Client `_read` (list and details) also drops `initial_status` and falls back to body.
        client = KanbanClient(self.env)
        listed = {t.ref.id: t for t in client.list("default")}
        self.assertEqual(listed["t_11110001"].summary, "Need staging credentials")
        self.assertEqual(listed["t_11110002"].summary, "First real body line")
        detailed = client._read("default", "t_11110002", details=True)[0]
        self.assertNotIn("initial_status", detailed.detail.lower())
        self.assertIn("First real body line", detailed.detail)

        # Schema without updated_at still computes age from created_at cleanly.
        legacy_db = self.root / "kanban" / "boards" / "legacy" / "kanban.db"
        lconn = _create_board_db(legacy_db, with_updated_at=False)
        try:
            lconn.execute(
                "INSERT INTO tasks (id, title, status, body, created_at) VALUES (?, ?, ?, ?, ?)",
                ("t_22220001", "Legacy", "ready", "Legacy body", now - 600),
            )
            lconn.commit()
            lpage = query_board_sqlite(
                lconn, BoardQuery(board="legacy", lens="all"), None, TASK_ID, Ticket, TicketRef, now=now
            )
        finally:
            lconn.close()
        self.assertEqual(lpage.tickets[0].age, "10m")
        self.assertEqual(lpage.tickets[0].summary, "Legacy body")

    def test_lens_and_status_filter_combinations_including_triage(self) -> None:
        self.assertIn("triage", FILTER_STATUSES)
        self.assertIn("todo", FILTER_STATUSES)
        self.assertEqual(effective_lens("all", "archived"), "archive")
        self.assertEqual(effective_lens("board", "archived"), "archive")
        self.assertEqual(effective_lens("all", "triage"), "all")
        self.assertTrue(lens_accepts_status("all", "triage"))
        self.assertTrue(lens_accepts_status("all", "archived"))
        self.assertTrue(lens_accepts_status("needs", "blocked"))
        self.assertFalse(lens_accepts_status("needs", "triage"))
        self.assertTrue(lens_accepts_status("running", "triage"))
        self.assertTrue(lens_accepts_status("scheduled", "triage"))
        self.assertFalse(lens_accepts_status("archive", "triage"))

        db_path = self.root / "kanban.db"
        conn = _create_board_db(db_path)
        try:
            conn.executemany(
                "INSERT INTO tasks (id, title, status, block_kind, claim_lock, scheduled_until, body, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1700000000.0)",
                [
                    ("t_33330001", "Triage plain", "triage", None, "", None, "triage body"),
                    ("t_33330002", "Triage claimed", "triage", None, "lock-a", None, "claimed triage"),
                    ("t_33330003", "Triage scheduled", "triage", None, "", 1_800_000_000, "scheduled triage"),
                    ("t_33330004", "Needs blocked", "blocked", "needs_input", "", None, "need human"),
                    ("t_33330005", "Dep blocked", "blocked", "dependency", "", None, "waiting dep"),
                    ("t_33330006", "Review item", "review", None, "", None, "ready for review"),
                    ("t_33330007", "Archived item", "archived", None, "", None, "old archived"),
                ],
            )
            conn.commit()
            all_tickets = query_board_sqlite(
                conn, BoardQuery(board="default", lens="all"), None, TASK_ID, Ticket, TicketRef
            ).tickets + query_board_sqlite(
                conn, BoardQuery(board="default", lens="archive"), None, TASK_ID, Ticket, TicketRef
            ).tickets

            cases = [
                ("all", "triage", {"t_33330001", "t_33330002", "t_33330003"}),
                ("all", " Triage ", {"t_33330001", "t_33330002", "t_33330003"}),
                ("all", "archived", {"t_33330007"}),
                ("needs", "blocked", {"t_33330004"}),
                ("needs", "triage", set()),
                ("review", "review", {"t_33330006"}),
                ("review", "triage", set()),
                ("running", "triage", {"t_33330002"}),
                ("scheduled", "triage", {"t_33330003"}),
                ("archive", "archived", {"t_33330007"}),
                ("archive", "triage", set()),
            ]
            for lens, status_filter, expected_ids in cases:
                q = BoardQuery(board="default", lens=lens, status_filter=status_filter)
                sql_res = query_board_sqlite(conn, q, None, TASK_ID, Ticket, TicketRef)
                mem_res = query_tickets_memory(all_tickets, q)
                self.assertEqual({t.ref.id for t in sql_res.tickets}, expected_ids, f"sql ({lens}, {status_filter})")
                self.assertEqual({t.ref.id for t in mem_res.tickets}, expected_ids, f"mem ({lens}, {status_filter})")
        finally:
            conn.close()

    def test_all_boards_needs_you_bounded_keyed_and_unreadable(self) -> None:
        now = 1_700_000_000.0
        # default board: 3 needs-you tickets (will be truncated at per_board_limit=2)
        default_db = self.root / "kanban.db"
        c0 = _create_board_db(default_db)
        try:
            c0.executemany(
                "INSERT INTO tasks (id, title, status, block_kind, body, priority, created_at) "
                "VALUES (?, ?, 'blocked', 'needs_input', ?, ?, ?)",
                [
                    ("t_44440001", "Shared ID on default", "Default body 1", 3, now - 60),
                    ("t_44440002", "Default two", "Default body 2", 2, now - 120),
                    ("t_44440003", "Default three", "Default body 3", 1, now - 180),
                ],
            )
            c0.execute(
                "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES ('t_44440001', 'blocked', ?, ?)",
                (json.dumps({"reason": "initial_status"}), now - 30),
            )
            c0.commit()
        finally:
            c0.close()

        # alpha board: reuses same ticket ID t_44440001 to verify (board, id) keying
        alpha_db = self.root / "kanban" / "boards" / "alpha" / "kanban.db"
        c1 = _create_board_db(alpha_db)
        try:
            c1.execute(
                "INSERT INTO tasks (id, title, status, block_kind, body, created_at) "
                "VALUES ('t_44440001', 'Shared ID on alpha', 'blocked', 'capability', 'Alpha body', ?)",
                (now - 300,),
            )
            c1.execute(
                "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES ('t_44440001', 'blocked', ?, ?)",
                (json.dumps({"reason": "Alpha needs capability"}), now - 250),
            )
            c1.commit()
        finally:
            c1.close()

        # empty board with board.json only: must stay read-only (no DB created)
        empty_dir = self.root / "kanban" / "boards" / "empty"
        empty_dir.mkdir(parents=True)
        (empty_dir / "board.json").write_text('{"slug":"empty","archived":false}', encoding="utf-8")

        # broken board with corrupt DB: reported in unreadable_boards
        broken_db = self.root / "kanban" / "boards" / "broken" / "kanban.db"
        broken_db.parent.mkdir(parents=True)
        broken_db.write_bytes(b"corrupt")

        # archived board: skipped
        arch_dir = self.root / "kanban" / "boards" / "oldarch"
        arch_dir.mkdir(parents=True)
        (arch_dir / "board.json").write_text('{"slug":"oldarch","archived":true}', encoding="utf-8")
        c_arch = _create_board_db(arch_dir / "kanban.db")
        try:
            c_arch.execute(
                "INSERT INTO tasks (id, title, status, block_kind, created_at) "
                "VALUES ('t_44449999', 'Archived board', 'blocked', 'needs_input', 1700000000.0)"
            )
            c_arch.commit()
        finally:
            c_arch.close()

        client = KanbanClient(self.env)
        res = client.all_boards_needs_you(per_board_limit=2, now=now)

        self.assertEqual(set(res.tickets.keys()), {("default", "t_44440001"), ("default", "t_44440002"), ("alpha", "t_44440001")})
        self.assertEqual(res.tickets[("default", "t_44440001")].summary, "Default body 1")
        self.assertEqual(res.tickets[("default", "t_44440001")].age, "1m")
        self.assertEqual(res.tickets[("alpha", "t_44440001")].summary, "Alpha needs capability")
        self.assertEqual(res.tickets[("alpha", "t_44440001")].age, "5m")
        self.assertEqual(res.board_counts, {"default": 3, "alpha": 1, "empty": 0})
        self.assertEqual(res.total_count, 4)
        self.assertEqual(res.truncated_boards, ("default",))
        self.assertEqual(res.unreadable_boards, ("broken",))
        self.assertFalse((empty_dir / "kanban.db").exists())

        # Direct query_all_boards_needs_you also reports symlinked board paths as unreadable.
        sym_dir = self.root / "kanban" / "boards" / "symlinked"
        sym_dir.mkdir(parents=True)
        (sym_dir / "kanban.db").symlink_to(default_db)
        direct = query_all_boards_needs_you(
            [BoardInfo(slug="symlinked", path=sym_dir / "kanban.db")],
            sqlite3.connect,
            TASK_ID,
            Ticket,
            TicketRef,
        )
        self.assertEqual(direct.unreadable_boards, ("symlinked",))
        self.assertEqual(direct.tickets, {})

        fenced = KanbanClient({**self.env, "HERMES_KANBAN_TASK": "t_44440001"})
        with self.assertRaises(KanbanError):
            fenced.all_boards_needs_you()


if __name__ == "__main__":
    unittest.main()

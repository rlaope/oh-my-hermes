"""Tests for Lane F: scoped board, bulk, copy-only recovery/archive handoffs, SQLite reads, and async."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

from omh.tui.kanban_actions import KanbanClient, RefreshRequired, Ticket, TicketRef
from omh.tui.kanban_guards import CapabilityProbe, OperationCapability, PreconditionPin, TypedReceipt
from omh.tui.kanban_lifecycle import (
    APPROVE_REVIEW,
    OUTCOME_PARTIAL,
    OUTCOME_STALE_CONFLICT,
    OUTCOME_UNKNOWN,
    PROMOTE,
    GuardedLifecycleExecutor,
    WriteOutcomeError,
    _ticket_from_receipt,
    classify_write_outcome,
    format_receipt_message,
)
from omh.tui.kanban_operations import (
    OPERATIONS_BY_KEY,
    PARITY_NOTES,
    BulkTarget,
    KanbanOperationsService,
    OperationReceipt,
    StaleSelectionError,
    open_operations_subpage,
    render_parity_markdown,
)
from omh.tui.kanban_view import KanbanView
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, RIGHT, Key
from omh.skin_pack import default_theme
from omh.tui.theme import build_theme


def _write_fake_hermes(directory: Path, script_body: str) -> list[str]:
    script = directory / "fake_hermes.py"
    script.write_text(textwrap.dedent(script_body), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return [sys.executable, str(script)]


def _ticket(
    task_id: str,
    *,
    board: str = "alpha-ops",
    status: str = "ready",
    claimed: bool = False,
    title: str = "Task",
) -> Ticket:
    return Ticket(
        ref=TicketRef(board, task_id),
        title=title,
        status=status,
        assignee="coder",
        claimed=claimed,
    )


def _seed_board_db(kanban_home: Path, board: str, rows: list[dict]) -> Path:
    if board == "default":
        db_path = kanban_home / "kanban.db"
    else:
        board_dir = kanban_home / "kanban" / "boards" / board
        board_dir.mkdir(parents=True, exist_ok=True)
        db_path = board_dir / "kanban.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                assignee TEXT,
                claim_lock TEXT,
                claim_expires REAL,
                worker_pid INTEGER,
                current_run_id INTEGER,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS task_links (
                parent_id TEXT NOT NULL,
                child_id TEXT NOT NULL,
                PRIMARY KEY (parent_id, child_id)
            );
            CREATE TABLE IF NOT EXISTS task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                run_id INTEGER,
                payload TEXT,
                created_at TEXT
            );
            """
        )
        for row in rows:
            conn.execute(
                """
                INSERT INTO tasks (id, title, status, assignee, claim_lock, claim_expires, worker_pid, current_run_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    row.get("title", "Task"),
                    row.get("status", "todo"),
                    row.get("assignee", ""),
                    row.get("claim_lock"),
                    row.get("claim_expires"),
                    row.get("worker_pid"),
                    row.get("current_run_id"),
                    row.get("updated_at", "2026-12-10T00:00:00Z"),
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return db_path


class KanbanOperationsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.kanban_home = self.root / "kanban_home"
        self.kanban_home.mkdir()
        (self.kanban_home / "kanban").mkdir()
        self.global_current = self.kanban_home / "kanban" / "current"
        self.global_current.write_text("default\n", encoding="utf-8")
        self.log_path = self.root / "invocations.jsonl"

    def _service(self, script_body: str, *, extra_env: dict[str, str] | None = None, copy_fn=None) -> KanbanOperationsService:
        cmd = _write_fake_hermes(self.root, script_body)
        env = {"PATH": os.environ.get("PATH", ""), "FAKE_LOG": str(self.log_path)}
        if extra_env:
            env.update(extra_env)
        return KanbanOperationsService(
            env,
            kanban_home=str(self.kanban_home),
            hermes_cmd=cmd,
            timeout_s=5.0,
            copy_fn=copy_fn,
        )

    def _logged_calls(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_mixed_bulk_results_over_frozen_targets_only(self) -> None:
        _seed_board_db(
            self.kanban_home,
            "alpha-ops",
            [
                {"id": "t_00000001", "status": "todo"},
                {"id": "t_00000002", "status": "ready"},  # status changed from todo -> conflict on pin
                {"id": "t_00000003", "status": "todo"},
            ],
        )
        service = self._service(
            """
            import json, os, sys
            args = sys.argv[1:]
            with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"args": args}) + "\\n")
            task_id = [a for a in args if a.startswith("t_")][0]
            if task_id == "t_00000001":
                print(json.dumps({"id": task_id, "status": "ready"}))
                sys.exit(0)
            print("not json at all")
            sys.exit(1)
            """
        )
        snap1 = service.guarded.show_snapshot("alpha-ops", "t_00000001")["snapshot"]
        snap3 = service.guarded.show_snapshot("alpha-ops", "t_00000003")["snapshot"]
        t1 = BulkTarget.from_ticket(_ticket("t_00000001", status="todo", claimed=False), revision=snap1["revision"])
        # Stale pin for t_00000002 (expects todo, live DB is ready)
        t2 = BulkTarget.from_ticket(_ticket("t_00000002", status="todo", claimed=False), revision="omh:stale")
        t3 = BulkTarget.from_ticket(_ticket("t_00000003", status="todo", claimed=False), revision=snap3["revision"])
        frozen = [t1, t2, t3]
        result = service.execute_bulk("promote", frozen)

        self.assertEqual([t.task_id for t in result.targets], ["t_00000001", "t_00000002", "t_00000003"])
        self.assertEqual([r.outcome for r in result.receipts], ["applied", "conflict", "unknown"])
        self.assertEqual(result.counts, {"applied": 1, "conflict": 1, "unknown": 1})
        self.assertTrue(result.refresh_required)
        self.assertIn("applied:1", result.summary_line())
        self.assertIn("conflict:1", result.summary_line())
        self.assertIn("unknown:1", result.summary_line())

    def test_claim_sensitive_recovery_and_archive_are_copy_only_handoffs(self) -> None:
        service = self._service("raise AssertionError('must not invoke Hermes CLI')")
        pin = PreconditionPin(expected_status="running", expected_claim="run:41")

        rec_reclaim = service.reclaim_worker("alpha-ops", "t_00000010", pin=pin, expected_run_id=41)
        self.assertFalse(rec_reclaim.ok)
        self.assertEqual(rec_reclaim.outcome, "unsupported")
        self.assertFalse(rec_reclaim.db_committed)
        self.assertIn("copy-only", rec_reclaim.message.lower())

        rec_reassign = service.reassign_worker("alpha-ops", "t_00000011", "reviewer", pin=pin, expected_run_id=41)
        self.assertFalse(rec_reassign.ok)
        self.assertEqual(rec_reassign.outcome, "unsupported")
        self.assertFalse(rec_reassign.db_committed)
        self.assertIn("copy-only", rec_reassign.message.lower())

        for op in ("worker_reclaim", "worker_reassign", "bulk_archive", "dispatch_dry_run"):
            with self.subTest(operation=op):
                spec = OPERATIONS_BY_KEY[op]
                self.assertEqual(spec.disposition, "supported_native_handoff")
                preview = service.preview_operation(op, "alpha-ops", task_id="t_00000010")
                self.assertEqual(preview.disposition, "supported_native_handoff")
                self.assertTrue(preview.handoff_command)
                self.assertIn("HERMES_KANBAN_HOME=", preview.handoff_command)
        self.assertEqual(self._logged_calls(), [])

    def test_read_board_view_uses_sqlite_readonly_without_subprocess(self) -> None:
        db_path = _seed_board_db(
            self.kanban_home,
            "alpha-ops",
            [
                {"id": "t_00000001", "status": "ready", "assignee": "alpha"},
                {"id": "t_00000002", "status": "running", "assignee": "alpha", "claim_lock": "alpha:1", "claim_expires": 1.0, "worker_pid": 123},
                {"id": "t_00000003", "status": "blocked", "assignee": ""},
            ],
        )
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.executemany(
                "INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)",
                [("t_00000001", "t_00000002"), ("t_ffffffff", "t_00000003")],
            )
        before = db_path.read_bytes()
        service = self._service("raise AssertionError('read_board_view must not spawn Hermes CLI')")

        r_stats = service.read_board_view("stats", "alpha-ops")
        self.assertTrue(r_stats.ok)
        self.assertEqual(r_stats.data["total"], 3)
        self.assertEqual(r_stats.data["claimed"], 1)
        self.assertEqual(r_stats.data["by_status"]["ready"], 1)

        r_assignees = service.read_board_view("assignees", "alpha-ops")
        self.assertTrue(r_assignees.ok)
        profiles = {item["profile"]: item for item in r_assignees.data["assignees"]}
        self.assertEqual(profiles["alpha"]["total"], 2)
        self.assertEqual(profiles["(unassigned)"]["total"], 1)

        r_diag = service.read_board_view("diagnostics", "alpha-ops")
        self.assertTrue(r_diag.ok)
        self.assertEqual(r_diag.data["running"], 1)
        self.assertEqual(r_diag.data["blocked"], 1)
        self.assertEqual(r_diag.data["expired_claims"], 1)
        self.assertEqual(r_diag.data["missing_parent_links"], 1)
        self.assertEqual(db_path.read_bytes(), before)

        r_dispatch = service.read_board_view("dispatch_dry_run", "alpha-ops")
        self.assertFalse(r_dispatch.ok)
        self.assertEqual(r_dispatch.outcome, "unsupported")
        self.assertIn("copy-only", r_dispatch.message.lower())
        self.assertEqual(self._logged_calls(), [])

    def test_unguarded_board_changes_are_pinned_handoffs_only(self) -> None:
        service = self._service("raise AssertionError('must not launch Hermes')")
        specs = ("board_create", "board_rename", "board_set_workdir", "board_archive", "board_export", "board_import")
        for operation in specs:
            with self.subTest(operation=operation):
                preview = service.preview_operation(operation, "alpha-ops")
                handoff = service.build_handoff(operation, "alpha-ops")
                self.assertEqual(preview.disposition, "supported_native_handoff")
                self.assertEqual(preview.handoff_command, handoff.command)
                self.assertIn("HERMES_KANBAN_HOME=", handoff.command)
                self.assertFalse(handoff.executed)
        archive = service.build_handoff("board_archive", "alpha-ops")
        self.assertIn("boards rm alpha-ops", archive.command)
        self.assertNotIn("--delete", archive.command)
        self.assertIn("clears the global board selection", archive.reason)
        self.assertFalse(service.build_handoff("board_archive", "default").command)
        self.assertFalse(service.build_handoff("board_archive", "../other").command)
        self.assertEqual(self._logged_calls(), [])
        self.assertEqual(self.global_current.read_text(encoding="utf-8"), "default\n")

    def test_unknown_async_state_and_locked_sqlite_never_retry(self) -> None:
        service = self._service("raise AssertionError('must not launch Hermes')")
        async_lost = service.resolve_async_outcome("op-2", "bulk_promote", "alpha-ops", None)
        self.assertTrue(async_lost.is_unknown)
        self.assertEqual(async_lost.status, "unknown")
        self.assertTrue(async_lost.refresh_required)

        _seed_board_db(self.kanban_home, "alpha-ops", [{"id": "t_00000001", "status": "todo"}])
        with mock.patch(
            "omh.tui.kanban_operations.connect_readonly",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            receipt = service.read_board_view("diagnostics", "alpha-ops")

        self.assertFalse(receipt.ok)
        self.assertEqual(receipt.outcome, "unknown")
        self.assertTrue(receipt.refresh_required)
        async_unknown = service.resolve_async_outcome("op-1", "diagnostics", "alpha-ops", receipt)
        self.assertTrue(async_unknown.is_unknown)
        self.assertEqual(async_unknown.status, "unknown")
        self.assertTrue(async_unknown.refresh_required)

    def test_effect_free_handoff_and_unsupported_refusals(self) -> None:
        copied: list[str] = []
        service = self._service(
            """
            import json, os, sys
            with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"args": sys.argv[1:]}) + "\\n")
            sys.exit(0)
            """,
            copy_fn=lambda cmd: copied.append(cmd) or True,
        )
        handoff = service.build_handoff("dispatch_tick", "alpha-ops", copy=True)
        self.assertFalse(handoff.executed)
        self.assertTrue(handoff.copied)
        self.assertIn("HERMES_KANBAN_HOME=", handoff.command)
        self.assertIn("--board alpha-ops dispatch", handoff.command)
        self.assertEqual(copied, [handoff.command])
        self.assertEqual(self._logged_calls(), [])

        for op in ("board_delete", "board_switch_global", "notify_subscribe", "async_specify", "async_swarm"):
            p = service.preview_operation(op, "alpha-ops", task_id="t_00000001")
            self.assertEqual(p.disposition, "supported_native_handoff")
            self.assertTrue(p.handoff_command)

        purge = service.preview_operation("archive_purge", "alpha-ops", task_id="t_00000001")
        self.assertEqual(purge.disposition, "unsupported")
        self.assertFalse(purge.handoff_command)
        self.assertIn("Permanent", purge.blocked_reason)

        for op in ("set_reasoning_effort", "restore_archived", "worker_claim", "worker_heartbeat"):
            p = service.preview_operation(op, "alpha-ops", task_id="t_00000001")
            self.assertTrue(p.blocked_reason)
            self.assertIn(p.disposition, ("unsupported", "system_owned"))

    def test_ui_subpage_default_cancel_and_typed_confirm_for_handoff_bulk_archive(self) -> None:
        copied: list[str] = []
        service = self._service(
            "raise AssertionError('bulk_archive handoff must not invoke Hermes CLI')",
            copy_fn=lambda cmd: copied.append(cmd) or True,
        )
        view = KanbanView(KanbanClient({"PATH": ""}), wake=lambda: None)
        view.board = "alpha-ops"
        t = BulkTarget.from_ticket(_ticket("t_00000001", claimed=False), revision="omh:abc")
        subpage = open_operations_subpage(view, service, selection=[t])
        self.assertEqual(view.page, "subpage")
        self.assertIs(view._subpage, subpage)

        # Board archive opens a handoff; Enter cannot launch it.
        archive_idx = next(i for i, spec in enumerate(subpage.catalog) if spec.key == "board_archive")
        for _ in range(archive_idx):
            subpage.handle_key(Key(DOWN), 24)
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(subpage.mode, "handoff")
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(self._logged_calls(), [])
        subpage.handle_key(Key(ESCAPE), 24)

        # Bulk archive preserves typed confirmation and yields a copy-only handoff (no CLI call).
        subpage.menu_index = next(i for i, spec in enumerate(subpage.catalog) if spec.key == "bulk_archive")
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(subpage.mode, "confirm")
        self.assertEqual(subpage.confirm_index, 0)
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(subpage.mode, "menu")

        subpage.handle_key(Key(ENTER), 24)
        subpage.handle_key(Key(RIGHT), 24)
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(subpage.mode, "typed")
        subpage.handle_key(Key(CHAR, char="x"), 24)
        subpage.handle_key(Key(ENTER), 24)
        self.assertTrue(subpage.confirm_mismatch)
        subpage.handle_key(Key(ESCAPE), 24)
        self.assertEqual(subpage.confirm_index, 0)

        subpage.handle_key(Key(RIGHT), 24)
        subpage.handle_key(Key(ENTER), 24)
        for char in "alpha-ops/1":
            subpage.handle_key(Key(CHAR, char=char), 24)
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(subpage.mode, "handoff")
        self.assertIsNotNone(subpage.last_handoff)
        self.assertIn("archive t_00000001", subpage.last_handoff.command)
        self.assertFalse(subpage.last_handoff.executed)
        self.assertEqual(self._logged_calls(), [])

        rendered = subpage.render_lines(80, 12, build_theme(default_theme()))
        self.assertTrue(rendered)
        subpage.handle_key(Key(ESCAPE), 24)
        self.assertEqual(subpage.mode, "menu")

    def test_fenced_env_refuses_operations_and_parity_markdown(self) -> None:
        service = self._service(
            "import sys; sys.exit(0)",
            extra_env={"HERMES_KANBAN_TASK": "t_00000099"},
        )
        r_stats = service.read_board_view("stats", "alpha-ops")
        self.assertFalse(r_stats.ok)
        self.assertEqual(r_stats.outcome, "refused")

        t = BulkTarget.from_ticket(_ticket("t_00000001"), run_id=12)
        r_bulk = service.execute_bulk("promote", [t])
        self.assertEqual(r_bulk.receipts[0].outcome, "refused")

        r_reclaim = service.reclaim_worker("alpha-ops", "t_00000001", pin=t.pin, expected_run_id=12)
        self.assertEqual(r_reclaim.outcome, "unsupported")

        md = render_parity_markdown()
        for key in PARITY_NOTES:
            self.assertIn(key, md)
        for key in OPERATIONS_BY_KEY:
            self.assertIn(key, md)
        self.assertIn("not atomic", md.lower())

    def test_lifecycle_distinct_stale_unknown_partial_outcomes_and_no_auto_retry(self) -> None:
        self.assertEqual(classify_write_outcome("conflict"), OUTCOME_STALE_CONFLICT)
        self.assertEqual(classify_write_outcome("not_found"), OUTCOME_STALE_CONFLICT)
        self.assertEqual(classify_write_outcome("unknown"), OUTCOME_UNKNOWN)
        self.assertEqual(classify_write_outcome("partial"), OUTCOME_PARTIAL)
        self.assertEqual(classify_write_outcome("applied"), "applied")

        ticket = _ticket("t_00000010", status="todo", claimed=False)
        pin = PreconditionPin(expected_status="todo", expected_claim="none", expected_revision="rev:1")
        probe = CapabilityProbe(
            supported=True,
            operations={
                "promote": OperationCapability("promote", guarded=True),
                "approve": OperationCapability("approve", guarded=True),
            },
        )

        cases = [
            (
                TypedReceipt(
                    ok=False,
                    outcome="conflict",
                    action="promote",
                    board="alpha-ops",
                    task_id="t_00000010",
                    conflict_code="status_mismatch",
                    message="status changed",
                    db_committed=False,
                ),
                OUTCOME_STALE_CONFLICT,
                False,  # keep_receipt
                True,   # allow_reconfirm_after_refresh
                "refresh read-only and confirm again",
            ),
            (
                TypedReceipt(
                    ok=False,
                    outcome="unknown",
                    action="promote",
                    board="alpha-ops",
                    task_id="t_00000010",
                    message="timed out waiting for hermes",
                ),
                OUTCOME_UNKNOWN,
                True,   # keep_receipt
                False,  # allow_reconfirm_after_refresh
                "keep this receipt and check state first",
            ),
            (
                TypedReceipt(
                    ok=False,
                    outcome="partial",
                    action="promote",
                    board="alpha-ops",
                    task_id="t_00000010",
                    message="signal failed",
                    db_committed=True,
                    worker_signal={"status": "failed"},
                ),
                OUTCOME_PARTIAL,
                True,   # keep_receipt
                False,  # allow_reconfirm_after_refresh
                "keep this receipt and check state first",
            ),
        ]

        messages: dict[str, str] = {}
        for receipt, expected_kind, expected_keep, expected_reconfirm, expected_phrase in cases:
            guard = mock.Mock()
            guard.probe_capabilities.return_value = probe
            guard.execute_guarded.return_value = receipt
            read_client = mock.Mock()
            read_client.fenced = False
            executor = GuardedLifecycleExecutor(read_client, guard)

            with self.assertRaises(WriteOutcomeError) as ctx:
                executor.execute(ticket, PROMOTE, "", pin=pin)
            err = ctx.exception
            self.assertIsInstance(err, RefreshRequired)
            self.assertEqual(err.outcome_kind, expected_kind)
            self.assertIs(err.receipt, receipt)
            self.assertEqual(err.keep_receipt, expected_keep)
            self.assertEqual(err.allow_reconfirm_after_refresh, expected_reconfirm)
            self.assertFalse(err.auto_retry_allowed)
            self.assertIn(expected_phrase, str(err).lower())
            if expected_kind in (OUTCOME_UNKNOWN, OUTCOME_PARTIAL):
                self.assertIn("never auto-retry", str(err).lower())
            guard.execute_guarded.assert_called_once()
            messages[expected_kind] = str(err)

        # Every class must produce a distinct user-facing message.
        self.assertEqual(len(set(messages.values())), 3)
        self.assertIn("db committed", messages[OUTCOME_PARTIAL].lower())
        self.assertIn("worker signal", messages[OUTCOME_PARTIAL].lower())
        self.assertIn("nothing was committed", messages[OUTCOME_STALE_CONFLICT].lower())
        self.assertNotEqual(
            format_receipt_message(APPROVE_REVIEW, cases[1][0]),
            format_receipt_message(APPROVE_REVIEW, cases[2][0]),
        )

    def test_lifecycle_refresh_readonly_and_ticket_from_receipt_preserves_fields(self) -> None:
        original = Ticket(
            ref=TicketRef("alpha-ops", "t_00000011"),
            title="Keep metadata",
            status="review",
            assignee="coder",
            claimed=True,
            model="claude-sonnet",
            provider="anthropic",
        )
        updated = Ticket(
            ref=TicketRef("alpha-ops", "t_00000011"),
            title="Keep metadata",
            status="ready",
            assignee="coder",
            claimed=False,
            model="claude-sonnet",
            provider="anthropic",
        )
        read_client = mock.Mock()
        read_client.state.return_value = updated
        guard = mock.Mock()
        guard.probe_capabilities.return_value = CapabilityProbe(
            supported=True,
            operations={"promote": OperationCapability("promote", guarded=True)},
        )
        guard.show_snapshot.return_value = {
            "snapshot": {"status": "ready", "revision": "rev:2", "claim_lock": None},
        }
        executor = GuardedLifecycleExecutor(read_client, guard)

        refreshed, pin, options = executor.refresh_readonly(original)
        self.assertEqual(refreshed.status, "ready")
        self.assertIsNotNone(pin)
        assert pin is not None
        self.assertEqual(pin.expected_status, "ready")
        self.assertTrue(options)
        guard.execute_guarded.assert_not_called()

        # _ticket_from_receipt must preserve prior claimed/model/provider when omitted in receipt.after.
        receipt = TypedReceipt(
            ok=True,
            outcome="applied",
            action="comment",
            board="alpha-ops",
            task_id="t_00000011",
            message="ok",
            after={"status": "review"},
        )
        rebuilt = _ticket_from_receipt(original.ref, original, receipt)
        self.assertTrue(rebuilt.claimed)
        self.assertEqual(rebuilt.model, "claude-sonnet")
        self.assertEqual(rebuilt.provider, "anthropic")

    def test_operations_stale_unknown_partial_classification_and_single_attempt(self) -> None:
        _seed_board_db(
            self.kanban_home,
            "alpha-ops",
            [
                {"id": "t_00000001", "status": "done"},  # stale vs todo
                {"id": "t_00000002", "status": "todo"},
            ],
        )
        service = self._service(
            """
            import json, os, sys
            with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"args": sys.argv[1:]}) + "\\n")
            if "t_00000002" in sys.argv:
                print("not-valid-json")
                sys.exit(2)
            print(json.dumps({"ok": True, "outcome": "applied"}))
            """
        )

        # pin_selection raises StaleSelectionError with stale-conflict metadata.
        stale_target = BulkTarget.from_ticket(_ticket("t_00000001", status="todo", claimed=False), revision="omh:stale")
        with self.assertRaises(StaleSelectionError) as pin_err:
            service.pin_selection("alpha-ops", (stale_target,))
        self.assertEqual(pin_err.exception.outcome_kind, OUTCOME_STALE_CONFLICT)
        self.assertTrue(pin_err.exception.allow_reconfirm_after_refresh)
        self.assertFalse(pin_err.exception.auto_retry_allowed)
        self.assertIn("refresh read-only and confirm again", str(pin_err.exception).lower())
        self.assertEqual(self._logged_calls(), [])

        # execute_bulk with all-stale -> stale-conflict, zero CLI writes.
        stale_bulk = service.execute_bulk("promote", [stale_target])
        self.assertEqual(stale_bulk.outcome_kind, OUTCOME_STALE_CONFLICT)
        self.assertTrue(stale_bulk.allow_reconfirm_after_refresh)
        self.assertFalse(stale_bulk.keep_receipt)
        self.assertFalse(stale_bulk.auto_retry_allowed)
        self.assertIn("refresh read-only and confirm again", stale_bulk.plain_message().lower())
        self.assertEqual(self._logged_calls(), [])

        # execute_bulk with unknown CLI response -> unknown, single attempt only (no retry).
        snap2 = service.guarded.show_snapshot("alpha-ops", "t_00000002")["snapshot"]
        unknown_target = BulkTarget.from_ticket(
            _ticket("t_00000002", status="todo", claimed=False),
            revision=snap2["revision"],
        )
        unknown_bulk = service.execute_bulk("promote", [unknown_target])
        self.assertEqual(unknown_bulk.outcome_kind, OUTCOME_UNKNOWN)
        self.assertTrue(unknown_bulk.keep_receipt)
        self.assertFalse(unknown_bulk.allow_reconfirm_after_refresh)
        self.assertFalse(unknown_bulk.auto_retry_allowed)
        self.assertIn("keep this receipt", unknown_bulk.plain_message().lower())
        self.assertIn("never auto-retry", unknown_bulk.plain_message().lower())
        self.assertEqual(len(self._logged_calls()), 1)

        # resolve_async_outcome classifies stale-conflict, unknown, and partial distinctly.
        stale_async = service.resolve_async_outcome(
            "op-stale",
            "promote",
            "alpha-ops",
            OperationReceipt(ok=False, outcome="conflict", operation="promote", board="alpha-ops", message="changed"),
        )
        unknown_async = service.resolve_async_outcome(
            "op-unk",
            "promote",
            "alpha-ops",
            OperationReceipt(ok=False, outcome="unknown", operation="promote", board="alpha-ops", message="timeout"),
        )
        partial_receipt = TypedReceipt(
            ok=False,
            outcome="partial",
            action="promote",
            board="alpha-ops",
            task_id="t_00000002",
            message="signal failed",
            db_committed=True,
            worker_signal={"status": "failed"},
        )
        partial_async = service.resolve_async_outcome("op-part", "promote", "alpha-ops", partial_receipt)

        self.assertEqual(stale_async.status, OUTCOME_STALE_CONFLICT)
        self.assertTrue(stale_async.allow_reconfirm_after_refresh)
        self.assertFalse(stale_async.keep_receipt)
        self.assertFalse(stale_async.auto_retry_allowed)
        self.assertIn("refresh read-only and confirm again", stale_async.message.lower())

        self.assertEqual(unknown_async.status, OUTCOME_UNKNOWN)
        self.assertTrue(unknown_async.keep_receipt)
        self.assertIsNotNone(unknown_async.receipt)
        self.assertFalse(unknown_async.allow_reconfirm_after_refresh)
        self.assertFalse(unknown_async.auto_retry_allowed)
        self.assertIn("keep this receipt", unknown_async.message.lower())

        self.assertEqual(partial_async.status, OUTCOME_PARTIAL)
        self.assertTrue(partial_async.keep_receipt)
        self.assertIsNotNone(partial_async.receipt)
        self.assertFalse(partial_async.allow_reconfirm_after_refresh)
        self.assertFalse(partial_async.auto_retry_allowed)
        self.assertIn("keep this receipt", partial_async.message.lower())
        self.assertEqual(len({stale_async.message, unknown_async.message, partial_async.message}), 3)

    def test_operation_preview_names_board_and_targets_before_choosing_including_empty_marks(self) -> None:
        service = self._service("import sys; sys.exit(0)")
        t1 = _ticket("t_00000001", board="alpha-ops", status="todo", title="First")
        t2 = _ticket("t_00000002", board="alpha-ops", status="todo", title="Second")
        bt1 = BulkTarget.from_ticket(t1)
        bt2 = BulkTarget.from_ticket(t2)

        # 1. Explicit marks preview names board and all marked ticket IDs.
        marked_preview = service.preview_operation("bulk_promote", "alpha-ops", targets=[bt1, bt2])
        self.assertEqual(marked_preview.selection_source, "marked")
        self.assertEqual(marked_preview.target_ids, ("t_00000001", "t_00000002"))
        self.assertIn("alpha-ops", marked_preview.scope_line)
        self.assertIn("t_00000001", marked_preview.scope_line)
        self.assertIn("t_00000002", marked_preview.scope_line)
        self.assertTrue(any("alpha-ops" in c and "t_00000001" in c for c in marked_preview.consequences))

        # 2. Empty marks with focus_target names board and focused ticket ID explicitly.
        focus_preview = service.preview_operation("bulk_promote", "alpha-ops", focus_target=bt1)
        self.assertEqual(focus_preview.selection_source, "focus")
        self.assertEqual(focus_preview.target_ids, ("t_00000001",))
        self.assertIn("alpha-ops", focus_preview.scope_line)
        self.assertIn("0 marked", focus_preview.scope_line)
        self.assertIn("t_00000001", focus_preview.scope_line)

        # 3. Empty marks and no focus names board and discloses no targets.
        empty_preview = service.preview_operation("bulk_promote", "alpha-ops")
        self.assertEqual(empty_preview.selection_source, "none")
        self.assertEqual(empty_preview.target_ids, ())
        self.assertIn("alpha-ops", empty_preview.scope_line)
        self.assertIn("none (0 marked)", empty_preview.scope_line)

        # 4. Subpage menu renders board + focused ticket ID BEFORE choosing when nothing is marked.
        theme = build_theme(default_theme())
        view_focus = KanbanView(KanbanClient({"PATH": ""}), wake=lambda: None, tickets=[t1, t2])
        view_focus.board = "alpha-ops"
        # Call with empty selection (nothing marked) — should pick up cursor focus.
        sub_focus = open_operations_subpage(view_focus, service, board="alpha-ops", selection=())
        self.assertEqual(sub_focus.mode, "menu")
        self.assertEqual(sub_focus.selection_source, "focus")
        live_preview = sub_focus.operation_preview()
        self.assertIsNotNone(live_preview)
        assert live_preview is not None
        self.assertEqual(live_preview.target_ids, ("t_00000001",))
        menu_text = "\n".join("".join(s.text for s in line) for line in sub_focus.render_lines(80, 12, theme))
        self.assertIn("alpha-ops", menu_text)
        self.assertIn("t_00000001", menu_text)
        self.assertIn("0 marked", menu_text)

        # Also verify app.py's existing pattern (selection=view.operation_tickets() when marked is empty).
        sub_app_focus = open_operations_subpage(
            view_focus,
            service,
            board="alpha-ops",
            selection=tuple(BulkTarget.from_ticket(t) for t in view_focus.operation_tickets()),
        )
        self.assertEqual(sub_app_focus.selection_source, "focus")
        self.assertIn("t_00000001", sub_app_focus.scope_summary())

        # Empty view (no marks, no focused ticket) still names board before choosing.
        view_empty = KanbanView(KanbanClient({"PATH": ""}), wake=lambda: None, tickets=[])
        view_empty.board = "alpha-ops"
        sub_empty = open_operations_subpage(view_empty, service, board="alpha-ops", selection=())
        empty_menu_text = "\n".join("".join(s.text for s in line) for line in sub_empty.render_lines(80, 12, theme))
        self.assertIn("alpha-ops", empty_menu_text)
        self.assertIn("none (0 marked)", empty_menu_text)

        # Narrow 40x12 render succeeds without raising and still names board/target.
        narrow_lines = sub_focus.render_lines(40, 12, theme)
        self.assertTrue(narrow_lines)
        narrow_text = "\n".join("".join(s.text for s in line) for line in narrow_lines)
        self.assertIn("alpha-ops", narrow_text)


if __name__ == "__main__":
    unittest.main()

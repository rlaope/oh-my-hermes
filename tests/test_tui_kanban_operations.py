"""Tests for Lane F: scoped board, bulk, worker recovery, async, and handoff operations."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import textwrap
import time
import unittest

from omh.tui.kanban_actions import KanbanClient, Ticket, TicketRef
from omh.tui.kanban_guards import PreconditionPin
from omh.tui.kanban_operations import (
    OPERATIONS_BY_KEY,
    PARITY_NOTES,
    BulkTarget,
    KanbanOperationsService,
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
    status: str = "in_progress",
    claimed: bool = True,
    title: str = "Task",
) -> Ticket:
    return Ticket(
        ref=TicketRef(board=board, id=task_id),
        title=title,
        status=status,
        assignee="coder",
        claimed=claimed,
    )


class KanbanOperationsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.kanban_home = self.root / "kanban_home"
        self.kanban_home.mkdir()
        (self.kanban_home / "kanban").mkdir()
        self.global_current = self.kanban_home / "kanban" / "current"
        self.global_current.write_text("default\n", encoding="utf-8")
        self.log_path = self.root / "invocations.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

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
        service = self._service(
            """
            import json, os, sys
            args = sys.argv[1:]
            with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"args": args}) + "\\n")
            if args[:2] == ["kanban", "capabilities"]:
                print(json.dumps({
                    "schema_version": 1,
                    "contract": "hermes-kanban-operator-preconditions-v1",
                    "operations": {
                        "promote": {"supported": True, "guarded": True, "worker_signal": False},
                    },
                }))
                sys.exit(0)
            # Determine task id from args
            task_id = [a for a in args if a.startswith("t_")][0]
            if task_id == "t_00000001":
                print(json.dumps({
                    "schema_version": 1,
                    "contract": "hermes-kanban-operator-preconditions-v1",
                    "ok": True,
                    "outcome": "applied",
                    "action": "promote",
                    "task_id": task_id,
                    "board": "alpha-ops",
                    "message": "promoted",
                    "side_effects": {"db_committed": True},
                }))
                sys.exit(0)
            if task_id == "t_00000002":
                print(json.dumps({
                    "schema_version": 1,
                    "contract": "hermes-kanban-operator-preconditions-v1",
                    "ok": False,
                    "outcome": "conflict",
                    "conflict_code": "status_mismatch",
                    "action": "promote",
                    "task_id": task_id,
                    "board": "alpha-ops",
                    "message": "status changed",
                    "side_effects": {"db_committed": False},
                }))
                sys.exit(2)
            print("not json at all")
            sys.exit(1)
            """
        )
        t1 = BulkTarget.from_ticket(_ticket("t_00000001", status="backlog", claimed=False), revision="v1:a")
        t2 = BulkTarget.from_ticket(_ticket("t_00000002", status="backlog", claimed=False), revision="v1:b")
        t3 = BulkTarget.from_ticket(_ticket("t_00000003", status="backlog", claimed=False), revision="v1:c")
        frozen = [t1, t2, t3]
        result = service.execute_bulk("promote", frozen)

        self.assertEqual([t.task_id for t in result.targets], ["t_00000001", "t_00000002", "t_00000003"])
        self.assertEqual([r.outcome for r in result.receipts], ["applied", "conflict", "unknown"])
        self.assertEqual(result.counts, {"applied": 1, "conflict": 1, "unknown": 1})
        self.assertTrue(result.refresh_required)
        self.assertIn("applied:1", result.summary_line())
        self.assertIn("conflict:1", result.summary_line())
        self.assertIn("unknown:1", result.summary_line())

    def test_stale_run_refusal_and_partial_worker_recovery(self) -> None:
        service = self._service(
            """
            import json, os, sys
            args = sys.argv[1:]
            with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"args": args}) + "\\n")
            if args[:2] == ["kanban", "capabilities"]:
                print(json.dumps({
                    "schema_version": 1,
                    "contract": "hermes-kanban-operator-preconditions-v1",
                    "operations": {
                        "reclaim": {"supported": True, "guarded": True, "worker_signal": True},
                        "reassign": {"supported": True, "guarded": True, "worker_signal": True},
                    },
                }))
                sys.exit(0)
            if "reclaim" in args and "t_00000010" in args:
                print(json.dumps({
                    "schema_version": 1,
                    "contract": "hermes-kanban-operator-preconditions-v1",
                    "ok": False,
                    "outcome": "conflict",
                    "conflict_code": "run_mismatch",
                    "action": "reclaim",
                    "task_id": "t_00000010",
                    "board": "alpha-ops",
                    "message": "expected run:41 but live run is 42",
                    "side_effects": {"db_committed": False},
                }))
                sys.exit(2)
            if "reassign" in args and "t_00000011" in args:
                print(json.dumps({
                    "schema_version": 1,
                    "contract": "hermes-kanban-operator-preconditions-v1",
                    "ok": False,
                    "outcome": "partial",
                    "action": "reassign",
                    "task_id": "t_00000011",
                    "board": "alpha-ops",
                    "message": "DB reassigned, worker signal failed",
                    "side_effects": {
                        "db_committed": True,
                        "worker_signal": {"attempted": True, "ok": False, "error": "EPERM"},
                    },
                }))
                sys.exit(1)
            sys.exit(1)
            """
        )
        # Missing run/claim pin is refused locally before any CLI call.
        no_pin = service.reclaim_worker(
            "alpha-ops",
            "t_00000010",
            pin=PreconditionPin(expected_status="in_progress", expected_claim="none"),
        )
        self.assertEqual(no_pin.outcome, "invalid_argument")
        self.assertFalse(no_pin.ok)

        # Mismatched expected_run_id vs pin is refused locally as run_mismatch.
        mismatch = service.reclaim_worker(
            "alpha-ops",
            "t_00000010",
            pin=PreconditionPin(expected_status="in_progress", expected_claim="run:99"),
            expected_run_id=41,
        )
        self.assertEqual(mismatch.outcome, "conflict")
        self.assertEqual(mismatch.conflict_code, "run_mismatch")
        self.assertEqual(self._logged_calls(), [])

        # Live CLI stale-run refusal.
        stale = service.reclaim_worker(
            "alpha-ops",
            "t_00000010",
            pin=PreconditionPin(expected_status="in_progress", expected_claim="run:41"),
            expected_run_id=41,
        )
        self.assertFalse(stale.ok)
        self.assertEqual(stale.outcome, "conflict")
        self.assertEqual(stale.conflict_code, "run_mismatch")
        self.assertFalse(stale.db_committed)

        # Post-commit worker signal failure surfaces as partial with db_committed=True.
        partial = service.reassign_worker(
            "alpha-ops",
            "t_00000011",
            "reviewer",
            pin=PreconditionPin(expected_status="in_progress", expected_claim="run:55"),
            expected_run_id=55,
        )
        self.assertFalse(partial.ok)
        self.assertEqual(partial.outcome, "partial")
        self.assertTrue(partial.db_committed)
        self.assertEqual(partial.worker_signal["error"], "EPERM")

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



    def test_unknown_async_state_and_timeout_never_retry(self) -> None:
        cmd = _write_fake_hermes(
            self.root,
            """
            import json, os, sys, time
            args = sys.argv[1:]
            with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"args": args}) + "\\n")
            time.sleep(1.5)
            """,
        )
        service = KanbanOperationsService(
            {"PATH": os.environ.get("PATH", ""), "FAKE_LOG": str(self.log_path)},
            kanban_home=str(self.kanban_home),
            hermes_cmd=cmd,
            timeout_s=0.1,
        )
        receipt = service.read_board_view("diagnostics", "alpha-ops")
        self.assertFalse(receipt.ok)
        self.assertEqual(receipt.outcome, "unknown")
        self.assertTrue(receipt.refresh_required)
        # Executed only once — never auto-retried.
        self.assertEqual(len(self._logged_calls()), 1)

        async_unknown = service.resolve_async_outcome("op-1", "diagnostics", "alpha-ops", receipt)
        self.assertTrue(async_unknown.is_unknown)
        self.assertEqual(async_unknown.status, "unknown")
        self.assertTrue(async_unknown.refresh_required)

        async_lost = service.resolve_async_outcome("op-2", "bulk_promote", "alpha-ops", None)
        self.assertTrue(async_lost.is_unknown)
        self.assertTrue(async_lost.refresh_required)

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
        # Zero CLI subprocesses were invoked for handoff.
        self.assertEqual(self._logged_calls(), [])

        # Hard delete, global switch, notify, and AI jobs are non-executing handoffs.
        for op in ("board_delete", "board_switch_global", "notify_subscribe", "async_specify", "async_swarm"):
            p = service.preview_operation(op, "alpha-ops", task_id="t_00000001")
            self.assertEqual(p.disposition, "supported_native_handoff")
            self.assertTrue(p.handoff_command)

        # Unsupported and system-owned operations are explicitly refused.
        for op in ("set_reasoning_effort", "restore_archived", "worker_claim", "worker_heartbeat"):
            p = service.preview_operation(op, "alpha-ops", task_id="t_00000001")
            self.assertTrue(p.blocked_reason)
            self.assertIn(p.disposition, ("unsupported", "system_owned"))

    def test_ui_subpage_default_cancel_and_callable_api(self) -> None:
        service = self._service(
            """
            import json, os, sys
            args = sys.argv[1:]
            with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"args": args}) + "\\n")
            contract = {"schema_version": 1, "contract": "hermes-kanban-operator-preconditions-v1"}
            if args[:2] == ["kanban", "capabilities"]:
                print(json.dumps({**contract, "operations": {"archive": {"supported": True, "guarded": True}}}))
            elif "show" in args:
                print(json.dumps({"snapshot": {"task_id": "t_00000001", "status": "in_progress",
                    "revision": "v1:a", "claimed": False}}))
            else:
                print(json.dumps({**contract, "board": "alpha-ops", "action": "archive",
                    "task_id": "t_00000001", "ok": True, "outcome": "applied", "message": "Archived",
                    "side_effects": {"db_committed": True}}))
            sys.exit(0)
            """
        )
        view = KanbanView(KanbanClient({"PATH": ""}), wake=lambda: None)
        view.board = "alpha-ops"
        t = BulkTarget.from_ticket(_ticket("t_00000001", claimed=False), revision="v1:a")
        subpage = open_operations_subpage(view, service, selection=[t])
        self.assertEqual(view.page, "subpage")
        self.assertIs(view._subpage, subpage)

        # The board operation opens a handoff. Enter cannot launch it.
        archive_idx = next(i for i, spec in enumerate(subpage.catalog) if spec.key == "board_archive")
        for _ in range(archive_idx):
            subpage.handle_key(Key(DOWN), 24)
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(subpage.mode, "handoff")
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(self._logged_calls(), [])
        subpage.handle_key(Key(ESCAPE), 24)
        subpage.menu_index = next(i for i, spec in enumerate(subpage.catalog) if spec.key == "bulk_archive")

        def poll_until_ready():
            deadline = time.monotonic() + 2.0
            while subpage.pending and time.monotonic() < deadline:
                subpage.poll()
                time.sleep(0.02)
            self.assertFalse(subpage.pending)

        def writes():
            return [call["args"] for call in self._logged_calls() if "archive" in call["args"]]

        subpage.handle_key(Key(ENTER), 24)
        poll_until_ready()
        self.assertEqual(subpage.mode, "confirm")
        self.assertEqual(subpage.confirm_index, 0)
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(subpage.mode, "menu")
        self.assertEqual(writes(), [])

        subpage.handle_key(Key(ENTER), 24)
        poll_until_ready()
        subpage.handle_key(Key(RIGHT), 24)
        subpage.handle_key(Key(ENTER), 24)
        self.assertEqual(subpage.mode, "typed")
        self.assertEqual(writes(), [])
        subpage.handle_key(Key(CHAR, char="x"), 24)
        subpage.handle_key(Key(ENTER), 24)
        self.assertTrue(subpage.confirm_mismatch)
        self.assertEqual(writes(), [])
        subpage.handle_key(Key(ESCAPE), 24)
        self.assertEqual(subpage.confirm_index, 0)
        subpage.handle_key(Key(RIGHT), 24)
        subpage.handle_key(Key(ENTER), 24)
        for char in "alpha-ops/1":
            subpage.handle_key(Key(CHAR, char=char), 24)
        subpage.handle_key(Key(ENTER), 24)
        poll_until_ready()
        self.assertEqual(subpage.mode, "result")
        self.assertEqual(subpage.last_bulk_result.counts, {"applied": 1})
        writes_sent = writes()
        self.assertEqual(len(writes_sent), 1)
        self.assertIn("t_00000001", writes_sent[0])
        self.assertNotIn("--rm", writes_sent[0])
        self.assertEqual(writes_sent[0][writes_sent[0].index("--expected-revision") + 1], "v1:a")

        # Render lines smoke check and Esc closes back to list.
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
        self.assertEqual(r_reclaim.outcome, "refused")

        md = render_parity_markdown()
        for key in PARITY_NOTES:
            self.assertIn(key, md)
        for key in OPERATIONS_BY_KEY:
            self.assertIn(key, md)


if __name__ == "__main__":
    unittest.main()

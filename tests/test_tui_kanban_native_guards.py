"""Tests for stock-Hermes Kanban client guards, pinning, ownership, and conservative outcomes."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from _kanban_stock import isolated_stock_command, isolated_stock_env
from fixtures.kanban_full.build_fixture import SCHEMA_SQL
from omh.tui.kanban_guards import (
    CONTRACT_VERSION,
    GuardedHermesClient,
    PreconditionPin,
)


def _create_fixture_board(root: Path, board: str = "demo") -> Path:
    board_dir = root / "kanban" / "boards" / board
    board_dir.mkdir(parents=True, exist_ok=True)
    (board_dir / "board.json").write_text(
        json.dumps(
            {
                "slug": board,
                "archived": False,
                "dispatch_enabled": True,
                "default_assignee": "worker1",
            }
        ),
        encoding="utf-8",
    )
    db_path = board_dir / "kanban.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO tasks (id, title, body, assignee, status, priority, created_at) "
            "VALUES ('t_1111aaaa', 'Primary task', 'Body', '', 'ready', 2, 1000)"
        )
        conn.execute(
            "INSERT INTO tasks (id, title, body, assignee, status, priority, created_at) "
            "VALUES ('t_2222bbbb', 'Other task', 'Other body', 'worker1', 'ready', 1, 1001)"
        )
        conn.execute(
            "INSERT INTO task_attachments (id, task_id, filename, stored_path, content_type, size, uploaded_by, created_at) "
            "VALUES (10, 't_1111aaaa', 'note.txt', '/tmp/note.txt', 'text/plain', 12, 'operator', 1000)"
        )
        conn.execute(
            "INSERT INTO task_attachments (id, task_id, filename, stored_path, content_type, size, uploaded_by, created_at) "
            "VALUES (20, 't_2222bbbb', 'other.txt', '/tmp/other.txt', 'text/plain', 8, 'operator', 1001)"
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


class StockCapabilityAndNoCapabilitiesCommandTests(unittest.TestCase):
    def test_probe_capabilities_never_invokes_capabilities_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_fixture_board(root, "demo")
            client = GuardedHermesClient(
                {"PATH": "/usr/bin:/bin"},
                kanban_home=str(root),
                hermes_cmd=["hermes-stock"],
            )
            with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
                probe = client.probe_capabilities()
            run_mock.assert_not_called()
            self.assertTrue(probe.supported)
            self.assertEqual(probe.contract, CONTRACT_VERSION)
            self.assertTrue(probe.supports("comment"))
            self.assertTrue(probe.supports("assign"))
            self.assertTrue(probe.supports("attach-rm"))
            for unsupported_op in (
                "reclaim",
                "request-changes",
                "archive",
                "set-reasoning-effort",
                "restore-archived",
            ):
                self.assertFalse(probe.supports(unsupported_op), unsupported_op)

    def test_missing_hermes_binary_fails_closed_without_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_fixture_board(root, "demo")
            client = GuardedHermesClient({"PATH": ""}, kanban_home=str(root))
            with (
                patch("omh.tui.kanban_guards.shutil.which", return_value=None),
                patch("omh.tui.kanban_guards.subprocess.run") as run_mock,
            ):
                probe = client.probe_capabilities()
                receipt = client.execute_guarded(
                    "demo",
                    "comment",
                    ["t_1111aaaa", "--", "hello"],
                    task_id="t_1111aaaa",
                    pin=PreconditionPin(expected_status="ready"),
                )
            run_mock.assert_not_called()
            self.assertFalse(probe.supported)
            self.assertFalse(receipt.ok)
            self.assertEqual(receipt.outcome, "unsupported")
            self.assertFalse(receipt.db_committed)


class UnsupportedAndFencedRefusalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="omh-guards-")))
        self.db_path = _create_fixture_board(self.root, "demo")
        self.client = GuardedHermesClient(
            {"PATH": "/usr/bin:/bin"},
            kanban_home=str(self.root),
            hermes_cmd=["hermes-stock"],
        )
        snap = self.client.show_snapshot("demo", "t_1111aaaa")
        assert snap is not None
        self.pin = PreconditionPin.from_snapshot(snap["snapshot"])

    def test_unsupported_actions_refused_with_zero_invocations(self) -> None:
        for action, args in (
            ("reclaim", ["t_1111aaaa"]),
            ("request-changes", ["--reason", "fix", "t_1111aaaa"]),
            ("archive", ["t_1111aaaa"]),
            ("set-reasoning-effort", ["t_1111aaaa", "high"]),
            ("restore-archived", ["t_1111aaaa"]),
        ):
            with self.subTest(action=action), patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
                receipt = self.client.execute_guarded(
                    "demo",
                    action,
                    args,
                    task_id="t_1111aaaa",
                    pin=self.pin,
                )
                run_mock.assert_not_called()
                self.assertFalse(receipt.ok)
                self.assertEqual(receipt.outcome, "unsupported")
                self.assertFalse(receipt.db_committed)

    def test_reassign_reclaim_refused_with_zero_invocations(self) -> None:
        with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
            receipt = self.client.execute_guarded(
                "demo",
                "reassign",
                ["--reclaim", "t_1111aaaa", "worker2"],
                task_id="t_1111aaaa",
                pin=self.pin,
            )
        run_mock.assert_not_called()
        self.assertFalse(receipt.ok)
        self.assertIn(receipt.outcome, ("unsupported", "invalid_argument"))
        self.assertFalse(receipt.db_committed)

    def test_fenced_environment_refuses_snapshot_probe_and_writes_with_zero_invocations(self) -> None:
        for env_key in ("HERMES_KANBAN_TASK", "HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_KANBAN_DB"):
            with self.subTest(env_key=env_key), patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
                fenced_client = GuardedHermesClient(
                    {"PATH": "/usr/bin:/bin", env_key: "1"},
                    kanban_home=str(self.root),
                    hermes_cmd=["hermes-stock"],
                )
                self.assertTrue(fenced_client.fenced)
                self.assertFalse(fenced_client.probe_capabilities().supported)
                self.assertIsNone(fenced_client.show_snapshot("demo", "t_1111aaaa"))
                receipt = fenced_client.execute_guarded(
                    "demo",
                    "comment",
                    ["t_1111aaaa", "--", "blocked"],
                    task_id="t_1111aaaa",
                    pin=self.pin,
                )
                run_mock.assert_not_called()
                self.assertFalse(receipt.ok)
                self.assertEqual(receipt.outcome, "unsupported")
                self.assertFalse(receipt.db_committed)


class PinningAndNoFlagLeakTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="omh-guards-pin-")))
        self.db_path = _create_fixture_board(self.root, "demo")
        self.client = GuardedHermesClient(
            {"PATH": "/usr/bin:/bin"},
            kanban_home=str(self.root),
            hermes_cmd=["hermes-stock"],
        )
        snap = self.client.show_snapshot("demo", "t_1111aaaa")
        assert snap is not None
        self.pin = PreconditionPin.from_snapshot(snap["snapshot"])

    def test_empty_pin_refused_with_zero_invocations(self) -> None:
        with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
            receipt = self.client.execute_guarded(
                "demo",
                "assign",
                ["t_1111aaaa", "alice"],
                task_id="t_1111aaaa",
                pin=PreconditionPin(),
            )
        run_mock.assert_not_called()
        self.assertFalse(receipt.ok)
        self.assertEqual(receipt.outcome, "invalid_argument")
        self.assertFalse(receipt.db_committed)

    def test_board_and_full_task_id_pinned_and_invalid_rejected_without_invocation(self) -> None:
        for bad_board, bad_id in (
            ("../escape", "t_1111aaaa"),
            ("", "t_1111aaaa"),
            ("Bad Board", "t_1111aaaa"),
            ("demo", "t_1111"),
            ("demo", "1111aaaa"),
            ("demo", "t_1111aaaaff"),
        ):
            with self.subTest(board=bad_board, task_id=bad_id), patch(
                "omh.tui.kanban_guards.subprocess.run"
            ) as run_mock:
                self.assertIsNone(self.client.show_snapshot(bad_board, bad_id))
                receipt = self.client.execute_guarded(
                    bad_board,
                    "comment",
                    [bad_id, "--", "hello"],
                    task_id=bad_id,
                    pin=self.pin,
                )
                run_mock.assert_not_called()
                self.assertFalse(receipt.ok)
                self.assertFalse(receipt.db_committed)

    def test_forbidden_flags_refused_and_no_expected_flag_leak(self) -> None:
        for flag in ("--force", "--force=1", "--delete", "--rm", "--switch"):
            with self.subTest(flag=flag), patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
                receipt = self.client.execute_guarded(
                    "demo",
                    "comment",
                    [flag, "t_1111aaaa", "--", "hi"],
                    task_id="t_1111aaaa",
                    pin=self.pin,
                )
                run_mock.assert_not_called()
                self.assertFalse(receipt.ok)
                self.assertEqual(receipt.outcome, "invalid_argument")
                self.assertFalse(receipt.db_committed)

        seen_cmds: list[list[str]] = []

        def fake_comment(cmd, **_kwargs):
            seen_cmds.append(list(cmd))
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute(
                    "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                    ("t_1111aaaa", "operator", "--quiet", 2000),
                )
                conn.commit()
            finally:
                conn.close()
            return subprocess.CompletedProcess(cmd, 0, stdout="Comment added", stderr="")

        with patch("omh.tui.kanban_guards.subprocess.run", side_effect=fake_comment):
            receipt = self.client.execute_guarded(
                "demo",
                "comment",
                ["t_1111aaaa", "--author", "operator", "--", "--quiet"],
                task_id="t_1111aaaa",
                pin=self.pin,
            )
        self.assertTrue(receipt.ok, receipt)
        self.assertEqual(len(seen_cmds), 1)
        cmd = seen_cmds[0]
        self.assertEqual(cmd[:5], ["hermes-stock", "kanban", "--board", "demo", "comment"])
        self.assertNotIn("capabilities", cmd)
        for leaked in (
            "--expected-status",
            "--expected-revision",
            "--expected-claim",
            "--expected-parents",
            "--force",
            "--delete",
            "--rm",
            "--switch",
        ):
            self.assertNotIn(leaked, cmd)

    def test_stale_pin_mutations_refused_with_zero_invocations(self) -> None:
        # 1. Status mismatch
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE tasks SET status = 'blocked' WHERE id = 't_1111aaaa'")
            conn.commit()
        finally:
            conn.close()
        with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
            r_status = self.client.execute_guarded(
                "demo", "comment", ["t_1111aaaa", "--", "hi"], task_id="t_1111aaaa", pin=self.pin
            )
        run_mock.assert_not_called()
        self.assertEqual(r_status.outcome, "conflict")
        self.assertEqual(r_status.conflict_code, "status_mismatch")
        self.assertFalse(r_status.db_committed)

        # Restore status; 2. Claim mismatch
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE tasks SET status = 'ready', claim_lock = 'lock-1' WHERE id = 't_1111aaaa'")
            conn.commit()
        finally:
            conn.close()
        with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
            r_claim = self.client.execute_guarded(
                "demo", "comment", ["t_1111aaaa", "--", "hi"], task_id="t_1111aaaa", pin=self.pin
            )
        run_mock.assert_not_called()
        self.assertEqual(r_claim.outcome, "conflict")
        self.assertEqual(r_claim.conflict_code, "claim_mismatch")

        # Restore claim; 3. Parents mismatch (pin has an expected parent, then link is removed)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE tasks SET claim_lock = NULL WHERE id = 't_1111aaaa'")
            conn.execute("INSERT INTO task_links (parent_id, child_id) VALUES ('t_2222bbbb', 't_1111aaaa')")
            conn.commit()
        finally:
            conn.close()
        parent_snap = self.client.show_snapshot("demo", "t_1111aaaa")
        assert parent_snap is not None
        parent_pin = PreconditionPin.from_snapshot(parent_snap["snapshot"])
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("DELETE FROM task_links WHERE child_id = 't_1111aaaa'")
            conn.commit()
        finally:
            conn.close()
        with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
            r_parents = self.client.execute_guarded(
                "demo", "comment", ["t_1111aaaa", "--", "hi"], task_id="t_1111aaaa", pin=parent_pin
            )
        run_mock.assert_not_called()
        self.assertEqual(r_parents.outcome, "conflict")
        self.assertEqual(r_parents.conflict_code, "parents_mismatch")

        # 4. Revision mismatch (new comment)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "INSERT INTO task_comments (task_id, author, body, created_at) VALUES ('t_1111aaaa', 'bob', 'note', 1500)"
            )
            conn.commit()
        finally:
            conn.close()
        with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
            r_rev = self.client.execute_guarded(
                "demo", "comment", ["t_1111aaaa", "--", "hi"], task_id="t_1111aaaa", pin=self.pin
            )
        run_mock.assert_not_called()
        self.assertEqual(r_rev.outcome, "conflict")
        self.assertEqual(r_rev.conflict_code, "revision_mismatch")

        # 5. Missing task
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("DELETE FROM tasks WHERE id = 't_1111aaaa'")
            conn.commit()
        finally:
            conn.close()
        with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
            r_missing = self.client.execute_guarded(
                "demo", "comment", ["t_1111aaaa", "--", "hi"], task_id="t_1111aaaa", pin=self.pin
            )
        run_mock.assert_not_called()
        self.assertEqual(r_missing.outcome, "not_found")
        self.assertEqual(r_missing.conflict_code, "task_not_found")


class AttachRmOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="omh-guards-attach-")))
        self.db_path = _create_fixture_board(self.root, "demo")
        self.client = GuardedHermesClient(
            {"PATH": "/usr/bin:/bin"},
            kanban_home=str(self.root),
            hermes_cmd=["hermes-stock"],
        )
        snap = self.client.show_snapshot("demo", "t_1111aaaa")
        assert snap is not None
        self.pin = PreconditionPin.from_snapshot(snap["snapshot"])

    def test_attach_rm_rejects_non_numeric_and_unowned_attachment_ids_without_invocation(self) -> None:
        for bad_args in (
            [],
            ["--", "not-a-number"],
            ["--", "-1"],
            ["--", "t_1111aaaa"],
            ["--", "20"],  # Owned by t_2222bbbb, not t_1111aaaa
            ["--", "999"],  # Does not exist
        ):
            with self.subTest(args=bad_args), patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
                receipt = self.client.execute_guarded(
                    "demo",
                    "attach-rm",
                    bad_args,
                    task_id="t_1111aaaa",
                    pin=self.pin,
                )
                run_mock.assert_not_called()
                self.assertFalse(receipt.ok)
                self.assertFalse(receipt.db_committed)

    def test_attach_rm_allows_numeric_id_owned_by_pinned_task(self) -> None:
        def fake_attach_rm(cmd, **_kwargs):
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("DELETE FROM task_attachments WHERE id = 10 AND task_id = 't_1111aaaa'")
                conn.commit()
            finally:
                conn.close()
            return subprocess.CompletedProcess(cmd, 0, stdout="Removed attachment 10", stderr="")

        with patch("omh.tui.kanban_guards.subprocess.run", side_effect=fake_attach_rm) as run_mock:
            receipt = self.client.execute_guarded(
                "demo",
                "attach-rm",
                ["--", "10"],
                task_id="t_1111aaaa",
                pin=self.pin,
            )
        run_mock.assert_called_once()
        self.assertTrue(receipt.ok, receipt)
        self.assertEqual(receipt.outcome, "applied")
        self.assertIsNot(receipt.db_committed, False)


class ConservativeUnknownOutcomeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="omh-guards-unknown-")))
        self.db_path = _create_fixture_board(self.root, "demo")
        self.client = GuardedHermesClient(
            {"PATH": "/usr/bin:/bin"},
            kanban_home=str(self.root),
            hermes_cmd=["hermes-stock"],
        )
        snap = self.client.show_snapshot("demo", "t_1111aaaa")
        assert snap is not None
        self.pin = PreconditionPin.from_snapshot(snap["snapshot"])

    def test_timeout_and_oserror_map_to_unknown_with_at_most_one_invocation(self) -> None:
        for exc in (subprocess.TimeoutExpired(["hermes-stock"], 30), OSError("spawn failed")):
            with self.subTest(exc=type(exc).__name__), patch(
                "omh.tui.kanban_guards.subprocess.run", side_effect=exc
            ) as run_mock:
                receipt = self.client.execute_guarded(
                    "demo",
                    "comment",
                    ["t_1111aaaa", "--", "hello"],
                    task_id="t_1111aaaa",
                    pin=self.pin,
                )
                self.assertEqual(run_mock.call_count, 1)
                self.assertFalse(receipt.ok)
                self.assertTrue(receipt.is_unknown)
                self.assertIsNone(receipt.db_committed)

    def test_zero_exit_with_unreadable_post_readback_maps_to_unknown(self) -> None:
        def fake_and_unlink(cmd, **_kwargs):
            self.db_path.unlink(missing_ok=True)
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        with patch("omh.tui.kanban_guards.subprocess.run", side_effect=fake_and_unlink) as run_mock:
            receipt = self.client.execute_guarded(
                "demo",
                "assign",
                ["t_1111aaaa", "alice"],
                task_id="t_1111aaaa",
                pin=self.pin,
            )
        self.assertEqual(run_mock.call_count, 1)
        self.assertFalse(receipt.ok)
        self.assertTrue(receipt.is_unknown)
        self.assertIsNone(receipt.db_committed)

    def test_nonzero_exit_maps_conservatively_to_unknown(self) -> None:
        with patch(
            "omh.tui.kanban_guards.subprocess.run",
            return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="Task has an active run / claimed"),
        ) as run_mock:
            receipt = self.client.execute_guarded(
                "demo",
                "unblock",
                ["--reason", "go", "t_1111aaaa"],
                task_id="t_1111aaaa",
                pin=self.pin,
            )
        self.assertEqual(run_mock.call_count, 1)
        self.assertFalse(receipt.ok)
        self.assertTrue(receipt.is_unknown)
        self.assertIsNone(receipt.db_committed)


class StockVerifiableMockMutationTests(unittest.TestCase):
    def test_mocked_stock_comment_and_assign_preserve_option_like_text(self) -> None:
        with tempfile.TemporaryDirectory(prefix="omh-guards-opt-") as tmp:
            root = Path(tmp)
            db_path = _create_fixture_board(root, "demo")
            client = GuardedHermesClient(
                {"PATH": "/usr/bin:/bin"},
                kanban_home=str(root),
                hermes_cmd=["hermes-stock"],
            )
            snap = client.show_snapshot("demo", "t_1111aaaa")
            assert snap is not None
            pin = PreconditionPin.from_snapshot(snap["snapshot"])

            def fake_comment(cmd, **_kwargs):
                body = cmd[-1]
                conn = sqlite3.connect(db_path)
                try:
                    conn.execute(
                        "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                        ("t_1111aaaa", "operator", body, 2000),
                    )
                    conn.commit()
                finally:
                    conn.close()
                return subprocess.CompletedProcess(cmd, 0, stdout="Added comment", stderr="")

            with patch("omh.tui.kanban_guards.subprocess.run", side_effect=fake_comment):
                r_comment = client.execute_guarded(
                    "demo",
                    "comment",
                    ["t_1111aaaa", "--author", "operator", "--", "--force"],
                    task_id="t_1111aaaa",
                    pin=pin,
                )
            self.assertTrue(r_comment.ok, r_comment)
            self.assertEqual(r_comment.outcome, "applied")
            self.assertIsNot(r_comment.db_committed, False)

            # Re-pin after comment and assign to option-like assignee name.
            snap2 = client.show_snapshot("demo", "t_1111aaaa")
            assert snap2 is not None
            pin2 = PreconditionPin.from_snapshot(snap2["snapshot"])

            def fake_assign(cmd, **_kwargs):
                assignee = cmd[-1]
                conn = sqlite3.connect(db_path)
                try:
                    conn.execute("UPDATE tasks SET assignee = ? WHERE id = 't_1111aaaa'", (assignee,))
                    conn.commit()
                finally:
                    conn.close()
                return subprocess.CompletedProcess(cmd, 0, stdout=f"Assigned to {assignee}", stderr="")

            with patch("omh.tui.kanban_guards.subprocess.run", side_effect=fake_assign):
                r_assign = client.execute_guarded(
                    "demo",
                    "assign",
                    ["--", "t_1111aaaa", "--worker"],
                    task_id="t_1111aaaa",
                    pin=pin2,
                )
            self.assertTrue(r_assign.ok, r_assign)
            self.assertEqual(r_assign.outcome, "applied")
            self.assertIsNot(r_assign.db_committed, False)
            assert r_assign.after is not None
            self.assertEqual(r_assign.after["assignee"], "--worker")


class StockHermesOptionalIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        resolved = isolated_stock_command()
        if not resolved:
            self.skipTest("A prebuilt stock Hermes checkout is not available")
        self.hermes_cmd, self.overrides = resolved

    def _cli(self, kanban_home: str, *args: str) -> str:
        proc = subprocess.run(
            [*self.hermes_cmd, "kanban", *args],
            env=isolated_stock_env(kanban_home, self.overrides),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return proc.stdout

    def test_stock_hermes_comment_and_assign_with_option_like_text_in_isolated_home(self) -> None:
        with tempfile.TemporaryDirectory(prefix="omh-stock-kanban-") as tmp:
            self._cli(tmp, "boards", "create", "demo")
            created = json.loads(
                self._cli(tmp, "--board", "demo", "create", "Stock guard", "--triage", "--json")
            )
            tid = created["id"]

            client = GuardedHermesClient(
                isolated_stock_env(tmp, self.overrides),
                kanban_home=tmp,
                hermes_cmd=self.hermes_cmd,
            )
            probe = client.probe_capabilities()
            self.assertTrue(probe.supported, probe.reason)
            self.assertFalse(probe.supports("reclaim"))
            self.assertFalse(probe.supports("request-changes"))
            self.assertFalse(probe.supports("archive"))

            snap = client.show_snapshot("demo", tid)
            self.assertIsNotNone(snap)
            assert snap is not None
            pin = PreconditionPin.from_snapshot(snap["snapshot"])

            applied = client.execute_guarded(
                "demo",
                "comment",
                ["--author", "operator", "--", tid, "--quiet"],
                task_id=tid,
                pin=pin,
            )
            self.assertTrue(applied.ok, applied)
            self.assertEqual(applied.outcome, "applied")
            self.assertIsNot(applied.db_committed, False)

            # Re-using the stale pin must fail before invoking stock CLI.
            stale = client.execute_guarded(
                "demo",
                "comment",
                ["--author", "operator", "--", tid, "--quiet"],
                task_id=tid,
                pin=pin,
            )
            self.assertFalse(stale.ok)
            self.assertEqual(stale.conflict_code, "revision_mismatch")
            self.assertFalse(stale.db_committed)

            db_path = Path(tmp) / "kanban" / "boards" / "demo" / "kanban.db"
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                bodies = [
                    r[0]
                    for r in conn.execute(
                        "SELECT body FROM task_comments WHERE task_id = ? ORDER BY id", (tid,)
                    ).fetchall()
                ]
            finally:
                conn.close()
            self.assertEqual(bodies, ["--quiet"])

            snap2 = client.show_snapshot("demo", tid)
            assert snap2 is not None
            pin2 = PreconditionPin.from_snapshot(snap2["snapshot"])
            assigned = client.execute_guarded(
                "demo",
                "assign",
                ["--", tid, "default"],
                task_id=tid,
                pin=pin2,
            )
            self.assertTrue(assigned.ok, assigned)
            self.assertEqual(assigned.outcome, "applied")
            self.assertIsNot(assigned.db_committed, False)
            snap3 = client.show_snapshot("demo", tid)
            assert snap3 is not None
            self.assertEqual(snap3["assignee"], "default")


class CarryMainContractTests(unittest.TestCase):
    """The workspace keeps main's Kanban contracts: lineage gate, worker fence, board.json, verification badge."""

    def setUp(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="omh-guards-carry-")))
        self.root, self.omh = tmp / "hermes", tmp / "omh"
        self.root.mkdir()
        self.omh.mkdir()
        db = sqlite3.connect(self.root / "kanban.db")
        try:
            db.executescript(SCHEMA_SQL)
            for tid in ("t_aaaa0001", "t_aaaa0002"):
                db.execute(
                    "INSERT INTO tasks (id, title, status, assignee, priority, created_at, workspace_kind, workspace_path) "
                    "VALUES (?, 'Review me', 'review', 'bot', 0, 1000, 'worktree', ?)",
                    (tid, str(tmp / "no-workspace")),
                )
            db.commit()
        finally:
            db.close()
        self.env = {"HERMES_KANBAN_HOME": str(self.root), "OMH_HOME": str(self.omh), "PATH": "/usr/bin:/bin"}

    def _client(self, env=None) -> GuardedHermesClient:
        return GuardedHermesClient(env or self.env, kanban_home=str(self.root), hermes_cmd=["hermes-stock"])

    def test_complete_and_request_review_keep_the_lineage_gate(self) -> None:
        from omh.plugin_bundle.omh.kanban_lifecycle import register_task_contract

        register_task_contract(
            omh_home=self.omh, board="default", task_id="t_aaaa0001", verify_required=True,
            verify_commands=[{"check_id": "unit", "tier": "unit", "argv": ["python3", "-B", "-m", "unittest", "t.py"]}],
            hermes_home=self.root,
        )
        client = self._client()
        done = subprocess.CompletedProcess(["hermes"], 0, stdout="ok", stderr="")
        for action, args in (("complete", ["--", "t_aaaa0001"]), ("request-review", ["--summary=x", "--", "t_aaaa0001"])):
            with self.subTest(action=action), patch("omh.tui.kanban_guards.subprocess.run", return_value=done) as run:
                snap = client.show_snapshot("default", "t_aaaa0001")
                assert snap is not None
                receipt = client.execute_guarded("default", action, args, task_id="t_aaaa0001",
                                                 pin=PreconditionPin.from_snapshot(snap["snapshot"]))
                run.assert_not_called()
                self.assertFalse(receipt.ok)
                self.assertFalse(receipt.db_committed)
                self.assertIn("verify-task", receipt.message)
        # A task with no OMH contract still completes as before.
        with patch("omh.tui.kanban_guards.subprocess.run", return_value=done) as run:
            snap = client.show_snapshot("default", "t_aaaa0002")
            assert snap is not None
            receipt = client.execute_guarded("default", "complete", ["--", "t_aaaa0002"], task_id="t_aaaa0002",
                                             pin=PreconditionPin.from_snapshot(snap["snapshot"]))
            run.assert_called_once()
            self.assertTrue(receipt.ok)

    def test_cron_worker_env_is_fenced_like_the_row_actions(self) -> None:
        from omh.tui.kanban_operations import KanbanOperationsService
        from omh.tui.kanban_ticket import TicketMutator

        for marker in ("HERMES_CRON_SESSION", "_HERMES_CRON_WORKER_BOOT"):
            env = {**self.env, marker: "1"}
            with self.subTest(marker=marker), patch("omh.tui.kanban_guards.subprocess.run") as run:
                guarded = self._client(env)
                self.assertTrue(guarded.fenced)
                self.assertFalse(guarded.probe_capabilities().supported)
                res = TicketMutator(guarded, environ=env, root=self.root).capture_triage("default", "from cron")
                self.assertFalse(res.ok)
                self.assertTrue(KanbanOperationsService(env, kanban_home=str(self.root), guarded_client=guarded).fenced)
                run.assert_not_called()

    def test_default_board_metadata_is_read_where_hermes_writes_it(self) -> None:
        from omh.tui.kanban_query import read_board_info

        meta = self.root / "kanban" / "boards" / "default"
        meta.mkdir(parents=True)
        (meta / "board.json").write_text(json.dumps({"default_assignee": "alpha", "dispatch_enabled": False}),
                                         encoding="utf-8")
        info = read_board_info(self.root, "default", "default")
        self.assertEqual(info.default_assignee, "alpha")
        self.assertIs(info.dispatch_enabled, False)
        self.assertEqual(info.path, self.root / "kanban.db")

    def test_workspace_page_carries_the_verification_badge(self) -> None:
        from omh.tui.kanban_actions import KanbanClient, TicketRef
        from omh.tui.kanban_query import BoardQuery

        db = sqlite3.connect(self.root / "kanban.db")
        try:
            db.execute("UPDATE tasks SET current_run_id = 1 WHERE id = 't_aaaa0001'")
            db.execute("INSERT INTO task_runs (id, task_id, profile, status, started_at) VALUES (1, 't_aaaa0001', 'bot', 'done', 1)")
            db.execute(
                "INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES ('t_aaaa0001', 1, 'verification_receipt', ?, 1)",
                (json.dumps({"ok": True, "run_id": 1, "commit_sha": "a" * 40}),),
            )
            db.commit()
        finally:
            db.close()
        client = KanbanClient(self.env)
        expected = client.state(TicketRef("default", "t_aaaa0001")).verification_status
        self.assertTrue(expected)
        page = client.query(BoardQuery(board="default", lens="all", limit=10))
        by_id = {t.ref.id: t.verification_status for t in page.tickets}
        self.assertEqual(by_id["t_aaaa0001"], expected)


if __name__ == "__main__":
    unittest.main()

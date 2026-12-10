"""Tests for fail-closed native Hermes Kanban guards and capability probing."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
import tempfile
import unittest
from unittest.mock import patch

from omh.tui.kanban_guards import (
    CONTRACT_VERSION,
    CapabilityProbe,
    GuardedHermesClient,
    PreconditionPin,
    TypedReceipt,
    parse_capabilities_payload,
)

_CANDIDATE_SOURCE = os.environ.get("OMH_TEST_HERMES_CANDIDATE")
CANDIDATE_REPO = Path(_CANDIDATE_SOURCE) if _CANDIDATE_SOURCE else Path("/nonexistent/omh-hermes-candidate")
CANDIDATE_PYTHON = CANDIDATE_REPO / ".venv" / "bin" / "python"


def _candidate_env(kanban_home: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("HERMES_", "OMH_")) and k not in {"PYTHONPATH", "VIRTUAL_ENV"}
    }
    env["HERMES_HOME"] = kanban_home
    env["HERMES_KANBAN_HOME"] = kanban_home
    env["PYTHONPATH"] = str(CANDIDATE_REPO)
    return env


class FailClosedMappingTests(unittest.TestCase):
    def test_older_host_without_capabilities_disables_guarded_writes(self):
        client = GuardedHermesClient({"PATH": "/usr/bin:/bin"}, hermes_cmd=["hermes-old"])
        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            return subprocess.CompletedProcess(
                cmd, 2, stdout="", stderr="error: invalid choice: 'capabilities'"
            )

        with patch("omh.tui.kanban_guards.subprocess.run", side_effect=fake_run):
            probe = client.probe_capabilities()
            self.assertFalse(probe.supported)
            self.assertIn("capabilities", probe.reason)
            receipt = client.execute_guarded(
                "default",
                "unblock",
                ["--reason", "go", "t_1234abcd"],
                task_id="t_1234abcd",
                pin=PreconditionPin(expected_status="blocked"),
            )
        self.assertFalse(receipt.ok)
        self.assertEqual(receipt.outcome, "unsupported")
        self.assertFalse(receipt.db_committed)
        self.assertEqual(len(calls), 1)  # Never attempted the write or --force fallback.

    def test_contract_mismatch_and_invalid_json_fail_closed(self):
        bad_json = parse_capabilities_payload("{not json")
        self.assertFalse(bad_json.supported)

        wrong_contract = parse_capabilities_payload(
            json.dumps({"schema_version": 1, "contract": "old-v0", "operations": {}})
        )
        self.assertFalse(wrong_contract.supported)
        self.assertIn("Incompatible", wrong_contract.reason)

    def test_empty_pin_refused_without_cli_call(self):
        client = GuardedHermesClient({"PATH": "/usr/bin:/bin"}, hermes_cmd=["hermes-cand"])
        client._probe = parse_capabilities_payload(
            json.dumps(
                {
                    "schema_version": 1,
                    "contract": CONTRACT_VERSION,
                    "operations": {"assign": {"guarded": True}},
                    "unsupported": {"set-reasoning-effort": "DB-only"},
                }
            )
        )
        with patch("omh.tui.kanban_guards.subprocess.run") as run_mock:
            receipt = client.execute_guarded(
                "default",
                "assign",
                ["t_1234abcd", "alice"],
                task_id="t_1234abcd",
                pin=PreconditionPin(),
            )
            unsupported = client.execute_guarded(
                "default",
                "set-reasoning-effort",
                ["t_1234abcd", "high"],
                task_id="t_1234abcd",
                pin=PreconditionPin(expected_status="ready"),
            )
        run_mock.assert_not_called()
        self.assertEqual(receipt.outcome, "invalid_argument")
        self.assertEqual(unsupported.outcome, "unsupported")
        self.assertIn("DB-only", unsupported.message)

    def test_receipt_must_match_the_pinned_action_board_and_ticket(self):
        client = GuardedHermesClient({"PATH": "/usr/bin:/bin"}, hermes_cmd=["hermes-cand"])
        client._probe = parse_capabilities_payload(json.dumps({
            "schema_version": 1,
            "contract": CONTRACT_VERSION,
            "operations": {"archive": {"guarded": True}},
        }))
        expected = {"action": "archive", "board": "default", "task_id": "t_1234abcd"}
        success = {**expected, "ok": True, "outcome": "applied", "side_effects": {"db_committed": True}}
        for payload in (
            {**success, "action": "unblock"},
            {**success, "board": "other"},
            {**success, "task_id": "t_ffffffff"},
            [{**success, "task_id": "t_ffffffff"}],
            {"ok": True},
        ):
            with self.subTest(payload=payload), patch(
                "omh.tui.kanban_guards.subprocess.run",
                return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(payload), stderr=""),
            ) as run:
                receipt = client.execute_guarded(
                    "default", "archive", ["t_1234abcd"],
                    task_id="t_1234abcd", pin=PreconditionPin(expected_status="ready"),
                )
                self.assertTrue(receipt.is_unknown)
                self.assertFalse(receipt.ok)
                self.assertIsNone(receipt.db_committed)
                self.assertEqual((receipt.action, receipt.board, receipt.task_id), tuple(expected.values()))
                run.assert_called_once()

    def test_timeout_maps_to_unknown_without_retry_and_partial_signal_maps_to_partial(self):
        client = GuardedHermesClient({"PATH": "/usr/bin:/bin"}, hermes_cmd=["hermes-cand"])
        client._probe = CapabilityProbe(supported=True, contract=CONTRACT_VERSION, schema_version=1)
        client._probe = parse_capabilities_payload(
            json.dumps(
                {
                    "schema_version": 1,
                    "contract": CONTRACT_VERSION,
                    "operations": {"reclaim": {"guarded": True, "post_commit_worker_signal": True}},
                }
            )
        )

        with patch(
            "omh.tui.kanban_guards.subprocess.run",
            side_effect=subprocess.TimeoutExpired(["hermes"], 30),
        ) as run_mock:
            timed_out = client.execute_guarded(
                "default",
                "reclaim",
                ["t_1234abcd"],
                task_id="t_1234abcd",
                pin=PreconditionPin(expected_status="running"),
            )
        self.assertEqual(run_mock.call_count, 1)  # No blind retry.
        self.assertFalse(timed_out.ok)
        self.assertTrue(timed_out.is_unknown)
        self.assertIsNone(timed_out.db_committed)

        partial_receipt = TypedReceipt.from_payload(
            {
                "ok": True,
                "outcome": "applied",
                "action": "reclaim",
                "board": "default",
                "task_id": "t_1234abcd",
                "message": "Reclaimed",
                "side_effects": {
                    "db_committed": True,
                    "comment_written": False,
                    "worker_signal": {"status": "error", "error": "EPERM"},
                },
            },
            action="reclaim",
            board="default",
            task_id="t_1234abcd",
        )
        self.assertFalse(partial_receipt.ok)
        self.assertTrue(partial_receipt.is_partial)
        self.assertTrue(partial_receipt.db_committed)


class IsolatedTwoClientBarrierTests(unittest.TestCase):
    def setUp(self) -> None:
        if not CANDIDATE_PYTHON.is_file():
            self.skipTest("Hermes candidate venv not present")

    def _new_client(self, kanban_home: str) -> GuardedHermesClient:
        return GuardedHermesClient(
            _candidate_env(kanban_home),
            kanban_home=kanban_home,
            hermes_cmd=[str(CANDIDATE_PYTHON), "-m", "hermes_cli.main"],
        )

    def _cli(self, kanban_home: str, *args: str) -> str:
        proc = subprocess.run(
            [str(CANDIDATE_PYTHON), "-m", "hermes_cli.main", "kanban", *args],
            env=_candidate_env(kanban_home),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return proc.stdout

    def _comment_count(self, kanban_home: str, board: str, task_id: str) -> int:
        db_path = Path(kanban_home) / "kanban" / "boards" / board / "kanban.db"
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return int(conn.execute("SELECT COUNT(*) FROM task_comments WHERE task_id = ?", (task_id,)).fetchone()[0])
        finally:
            conn.close()

    def test_guarded_comment_preserves_option_like_text_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._cli(tmp, "boards", "create", "demo")
            tid = json.loads(self._cli(tmp, "--board", "demo", "create", "Comment guard", "--triage", "--json"))["id"]
            client = self._new_client(tmp)
            snapshot = client.show_snapshot("demo", tid)
            assert snapshot is not None
            pin = PreconditionPin.from_snapshot(snapshot["snapshot"])
            args = [tid, "--author", "operator", "--", "--quiet"]
            applied = client.execute_guarded("demo", "comment", args, task_id=tid, pin=pin)
            self.assertTrue(applied.ok, applied)
            stale = client.execute_guarded("demo", "comment", args, task_id=tid, pin=pin)
            self.assertEqual(stale.conflict_code, "revision_mismatch", stale)
            final = client.show_snapshot("demo", tid)
            assert final is not None
            self.assertEqual([c["body"] for c in final["comments"]], ["--quiet"])

    def test_capability_probe_and_barrier_reopen_review_vs_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._cli(tmp, "boards", "create", "demo", "--switch")
            tid = json.loads(
                self._cli(tmp, "--board", "demo", "create", "Barrier review", "--assignee", "worker1", "--json")
            )["id"]
            self._cli(tmp, "--board", "demo", "request-review", "--summary", "ready", "--force", tid)

            c1 = self._new_client(tmp)
            c2 = self._new_client(tmp)
            probe = c1.probe_capabilities()
            self.assertTrue(probe.supported, probe.reason)
            self.assertEqual(probe.contract, CONTRACT_VERSION)
            self.assertTrue(probe.supports("reopen-review"))
            self.assertTrue(probe.supports("complete"))
            self.assertFalse(probe.supports("set-reasoning-effort"))
            self.assertFalse(probe.supports("restore-archived"))

            snap_doc = c1.show_snapshot("demo", tid)
            self.assertIsNotNone(snap_doc)
            assert snap_doc is not None
            pin = PreconditionPin.from_snapshot({**snap_doc["snapshot"], "revision": snap_doc["revision"]})

            barrier = Barrier(2)

            def run_reopen() -> TypedReceipt:
                barrier.wait(timeout=10)
                return c1.execute_guarded(
                    "demo", "reopen-review", ["--reason", "needs fix", tid], task_id=tid, pin=pin
                )

            def run_complete() -> TypedReceipt:
                barrier.wait(timeout=10)
                return c2.execute_guarded(
                    "demo", "complete", ["--result", "looks good", tid], task_id=tid, pin=pin
                )

            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(run_reopen)
                f2 = pool.submit(run_complete)
                r1 = f1.result(timeout=30)
                r2 = f2.result(timeout=30)

            outcomes = [r1, r2]
            winners = [r for r in outcomes if r.ok]
            losers = [r for r in outcomes if not r.ok]
            self.assertEqual(len(winners), 1, outcomes)
            self.assertEqual(len(losers), 1, outcomes)
            self.assertEqual(winners[0].outcome, "applied")
            self.assertTrue(losers[0].is_conflict)
            self.assertFalse(losers[0].db_committed)
            self.assertFalse(losers[0].comment_written)
            expected_comments = 1 if winners[0].action == "reopen-review" else 0
            self.assertEqual(self._comment_count(tmp, "demo", tid), expected_comments)

    def test_barrier_unblock_vs_archive_has_no_orphan_comment(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._cli(tmp, "boards", "create", "demo", "--switch")
            tid = json.loads(self._cli(tmp, "--board", "demo", "create", "Barrier block", "--json"))["id"]
            self._cli(tmp, "--board", "demo", "block", "--kind", "needs_input", tid, "Need date")

            c1 = self._new_client(tmp)
            c2 = self._new_client(tmp)
            before_comments = self._comment_count(tmp, "demo", tid)
            snap_doc = c1.show_snapshot("demo", tid)
            self.assertIsNotNone(snap_doc)
            assert snap_doc is not None
            pin = PreconditionPin.from_snapshot({**snap_doc["snapshot"], "revision": snap_doc["revision"]})

            barrier = Barrier(2)

            def run_unblock() -> TypedReceipt:
                barrier.wait(timeout=10)
                return c1.execute_guarded(
                    "demo", "unblock", ["--reason", "Dec 12", tid], task_id=tid, pin=pin
                )

            def run_archive() -> TypedReceipt:
                barrier.wait(timeout=10)
                return c2.execute_guarded("demo", "archive", [tid], task_id=tid, pin=pin)

            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(run_unblock)
                f2 = pool.submit(run_archive)
                r1 = f1.result(timeout=30)
                r2 = f2.result(timeout=30)

            outcomes = [r1, r2]
            winners = [r for r in outcomes if r.ok]
            losers = [r for r in outcomes if not r.ok]
            self.assertEqual(len(winners), 1, outcomes)
            self.assertEqual(len(losers), 1, outcomes)
            self.assertTrue(losers[0].is_conflict)
            self.assertFalse(losers[0].db_committed)
            self.assertFalse(losers[0].comment_written)
            expected_comments = before_comments + (1 if winners[0].action == "unblock" else 0)
            self.assertEqual(self._comment_count(tmp, "demo", tid), expected_comments)


if __name__ == "__main__":
    unittest.main()

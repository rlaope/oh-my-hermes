"""Unit tests for ``plugin_bundle.omh.turn_truth`` (Proposal 1 + Proposal 7 shared ledger)."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path

from _load_local_omh import load_local_package

load_local_package()

from omh.plugin_bundle.omh import claim_guard, pr_delivery, turn_truth  # noqa: E402


class TurnTruthLedgerTest(unittest.TestCase):
    def setUp(self) -> None:
        turn_truth.reset_for_tests()

    def tearDown(self) -> None:
        turn_truth.reset_for_tests()

    def test_strict_keying_never_falls_back_to_latest_turn(self) -> None:
        turn_truth.record_bound("sess-1", "turn-1", ["terminal", "read_file"])
        self.assertIsNotNone(turn_truth.get("sess-1", "turn-1"))
        self.assertIsNone(turn_truth.get("sess-1", "turn-2"))
        self.assertIsNone(turn_truth.get("sess-1", ""))
        self.assertIsNone(turn_truth.get("sess-1", None))
        self.assertIsNone(turn_truth.get("", "turn-1"))
        self.assertIsNone(turn_truth.get("sess-2", "turn-1"))

    def test_record_bound_accepts_strings_and_provider_tool_dicts(self) -> None:
        turn_truth.record_bound(
            "sess-a",
            "turn-a",
            [
                "read_file",
                {"type": "function", "function": {"name": "terminal"}},
                {"type": "function", "name": "patch"},
                "",
            ],
        )
        snap = turn_truth.get("sess-a", "turn-a")
        self.assertIsNotNone(snap)
        assert snap is not None
        self.assertEqual(snap.bound_tools, frozenset({"read_file", "terminal", "patch"}))

        # Subsequent call in the same turn replaces with the latest post-narrowing set.
        turn_truth.record_bound("sess-a", "turn-a", ["read_file"])
        snap2 = turn_truth.get("sess-a", "turn-a")
        assert snap2 is not None
        self.assertEqual(snap2.bound_tools, frozenset({"read_file"}))

    def test_record_gate_positional_and_keyword(self) -> None:
        turn_truth.record_gate("sess-1", "turn-1", "pr_delivery_gate", "terminal")
        turn_truth.record_gate("sess-1", "turn-1", "cron_policy_gate", tool_name="cronjob_manage", reason="unbounded")
        snap = turn_truth.get("sess-1", "turn-1")
        assert snap is not None
        self.assertEqual(len(snap.fired_gates), 2)
        self.assertEqual(snap.fired_gates[0].gate, "pr_delivery_gate")
        self.assertEqual(snap.fired_gates[0].tool_name, "terminal")
        self.assertEqual(snap.fired_gates[1].gate, "cron_policy_gate")
        self.assertEqual(snap.fired_gates[1].tool_name, "cronjob_manage")
        # Also recorded as a blocked failure receipt for bare-unverified / truthful-block checks.
        self.assertEqual(len(snap.receipts.failures_or_blocks), 2)
        self.assertTrue(all(r.kind == "blocked" for r in snap.receipts.failures_or_blocks))

    def test_blocked_before_execution_distinct_from_nonzero_exit(self) -> None:
        # 1. Hermes/OMH pre-execution block via post_tool_call
        turn_truth.record_tool({
            "session_id": "sess-b",
            "turn_id": "turn-1",
            "tool_name": "terminal",
            "args": {"command": "git push origin main"},
            "result": json.dumps({"error": "[OMH PR delivery] blocked", "executed": False}),
            "status": "blocked",
            "error_type": "plugin_block",
            "error_message": "[OMH PR delivery] blocked",
        })
        # 2. Hermes native effect_fence block
        turn_truth.record_tool({
            "session_id": "sess-b",
            "turn_id": "turn-1",
            "tool_name": "write_file",
            "args": {"path": "x.py"},
            "result": json.dumps({"error": "effect fence denied"}),
            "status": "blocked",
            "error_type": "effect_fence",
            "error_message": "effect fence denied",
        })
        snap = turn_truth.get("sess-b", "turn-1")
        assert snap is not None
        self.assertEqual(snap.executed_tools, frozenset())
        self.assertEqual(snap.failed_tools, ())
        self.assertEqual(snap.receipts.file_edits, ())
        self.assertEqual(snap.receipts.deliveries, ())
        self.assertEqual(len(snap.fired_gates), 2)
        self.assertTrue(all(r.kind == "blocked" for r in snap.receipts.failures_or_blocks))

        # 3. Real executed nonzero exit in another turn
        turn_truth.record_tool({
            "session_id": "sess-b",
            "turn_id": "turn-2",
            "tool_name": "terminal",
            "args": {"command": "pytest tests/test_demo.py"},
            "result": json.dumps({"output": "1 failed\nAssertionError: boom", "exit_code": 1}),
            "status": "error",
        })
        snap2 = turn_truth.get("sess-b", "turn-2")
        assert snap2 is not None
        self.assertIn("terminal", snap2.executed_tools)
        self.assertEqual(snap2.fired_gates, ())
        self.assertEqual(len(snap2.failed_tools), 1)
        self.assertEqual(snap2.failed_tools[0].kind, "nonzero_exit")
        self.assertEqual(snap2.failed_tools[0].exit_code, 1)
        self.assertEqual(len(snap2.receipts.test_checks), 1)
        self.assertEqual(snap2.receipts.test_checks[0].exit_code, 1)
        self.assertEqual(snap2.receipts.failures_or_blocks[0].kind, "nonzero_exit")

    def test_failed_or_incomplete_results_cannot_produce_passing_receipts(self) -> None:
        for i, (tool, args, result, status) in enumerate((
            ("terminal", {"command": "pytest tests"}, {"exit_code": 0, "timed_out": True}, "ok"),
            ("terminal", {"command": "pytest tests"}, {"exit_code": 0}, "error"),
            ("terminal", {"command": "pytest tests"}, {"exit_code": 0, "ok": False}, "ok"),
            ("terminal", {"command": "pytest" + " " * turn_truth.MAX_COMMAND_CHARS + "|| true"}, {"exit_code": 0}, "ok"),
            ("terminal", {"command": "git push --help"}, {"exit_code": 0}, "ok"),
            ("terminal", {"command": "git push origin branch"}, {"exit_code": 0, "output": "Everything up-to-date"}, "ok"),
            ("read_file", {"path": "app.py"}, {"success": False}, "ok"),
            ("omh_agent_board", {"action": "prepare"}, {"truth_level": "prepared_not_observed"}, "ok"),
            ("write_file", {"path": "app.py"}, {"executed": False}, "ok"),
        )):
            with self.subTest(tool=tool, i=i):
                tid = str(i)
                turn_truth.record_bound("s", tid, [tool])
                turn_truth.record_tool({"session_id": "s", "turn_id": tid, "tool_name": tool, "args": args,
                                        "result": json.dumps(result), "status": status})
                receipts = turn_truth.get("s", tid).receipts
                self.assertEqual(receipts.test_checks, ())
                self.assertEqual(receipts.file_edits, ())
                self.assertEqual(receipts.verifications, ())
                self.assertEqual(receipts.deliveries, ())

    def test_success_message_is_not_an_error(self) -> None:
        turn_truth.record_tool({"session_id": "s", "turn_id": "t", "tool_name": "patch", "args": {"path": "app.py"},
                                "result": {"success": True, "message": "Applied"}, "status": "ok"})
        truth = turn_truth.get("s", "t")
        self.assertEqual([rec.path for rec in truth.receipts.file_edits], ["app.py"])
        self.assertEqual(truth.failed_tools, ())

    def test_test_check_receipt_classification_and_negatives(self) -> None:
        # Unrelated exit-0 commands must NEVER produce test_checks or verifications.
        for cmd in ("echo ok", "ls -la", "true", "echo pytest passed", "pytest || true", "pytest | cat"):
            turn_truth.record_tool({
                "session_id": "s1",
                "turn_id": "t1",
                "tool_name": "terminal",
                "args": {"command": cmd},
                "result": json.dumps({"output": "ok", "exit_code": 0}),
                "status": "ok",
            })
        snap = turn_truth.get("s1", "t1")
        assert snap is not None
        self.assertEqual(snap.receipts.test_checks, ())
        self.assertEqual(snap.receipts.verifications, ())

        # Truncated or timed-out test run must NOT produce passing test receipt.
        turn_truth.record_tool({
            "session_id": "s1",
            "turn_id": "t1",
            "tool_name": "terminal",
            "args": {"command": "pytest tests/test_a.py"},
            "result": json.dumps({"output": "truncated", "exit_code": 0, "truncated": True}),
            "status": "ok",
        })
        snap_trunc = turn_truth.get("s1", "t1")
        assert snap_trunc is not None
        self.assertEqual(snap_trunc.receipts.test_checks, ())

        # Real direct test/check commands DO produce passing TestCheckReceipt.
        for idx, cmd in enumerate((
            "uv run pytest tests/test_a.py",
            "cd /tmp/repo && PYTHONPATH=tests python3 -m unittest tests/test_a.py",
            "uv run --group lint ruff check src/",
            "uv run python -m omh.cli docs navigation --check",
            "omh coding verify-task --board default --task-id t_1",
        ), start=2):
            tid = f"t{idx}"
            turn_truth.record_tool({
                "session_id": "s1",
                "turn_id": tid,
                "tool_name": "terminal",
                "args": {"command": cmd},
                "result": json.dumps({"output": "passed", "exit_code": 0}),
                "status": "ok",
            })
            sn = turn_truth.get("s1", tid)
            assert sn is not None
            self.assertEqual(len(sn.receipts.test_checks), 1, f"expected receipt for: {cmd}")
            self.assertEqual(sn.receipts.test_checks[0].exit_code, 0)

    def test_information_only_commands_cannot_verify_a_fix(self) -> None:
        for command, inspected in (
            ("python -m pytest --help", False), ("python --version", False),
            ("python -m pytest --collect-only", False), ("omh --help", False),
            ("uv run --help python -m pytest tests", False),
            ("cd app && env MODE=ci poetry run python -m pytest --co", False),
            ("uv run python -m omh.cli doctor -h", False), ("git diff --help", False),
            ("rg --version", False), ("python -m pytest --dry-run", False),
            ("git branch --list", True), ("git diff --check", True),
            ("uv run python inspect_change.py", True), ("rg changed app.py", True),
            ("python -m pytest tests", True),
        ):
            with self.subTest(command=command):
                context = {"session_id": "s", "turn_id": command, "status": "ok"}
                turn_truth.record_tool({**context, "tool_name": "patch", "args": {"path": "app.py"},
                                        "result": {"success": True}})
                turn_truth.record_tool({**context, "tool_name": "terminal", "args": {"command": command},
                                        "result": {"exit_code": 0}})
                truth = turn_truth.get("s", command)
                self.assertTrue(truth.receipts.file_edits)
                self.assertEqual(bool(truth.receipts.test_checks), command == "python -m pytest tests")
                self.assertEqual(bool(truth.receipts.verifications), inspected)
                gaps = claim_guard.detect_receipt_gaps("I fixed the bug and verified the change.", truth)
                self.assertEqual({gap.verb for gap in gaps}, set() if inspected else {"fixed", "verified"})

    def test_pr_delivery_receipt_grant_free_and_never_mutates_unattended_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home = Path(tmp) / "omh"
            hermes_home = Path(tmp) / "hermes"
            omh_home.mkdir()
            hermes_home.mkdir()
            # Grant OFF: attended gh pr create still records a DeliveryReceipt.
            turn_truth.record_tool({
                "session_id": "s-pr",
                "turn_id": "t-off",
                "omh_home": str(omh_home),
                "hermes_home": str(hermes_home),
                "tool_name": "terminal",
                "args": {"command": "gh pr create --title Demo --body Text"},
                "result": json.dumps({
                    "output": "Creating pull request\nhttps://github.com/example-org/example-repo/pull/17\n",
                    "exit_code": 0,
                }),
                "status": "ok",
            })
            snap = turn_truth.get("s-pr", "t-off")
            assert snap is not None
            self.assertEqual(len(snap.receipts.deliveries), 1)
            rec = snap.receipts.deliveries[0]
            self.assertEqual(rec.kind, "pr")
            self.assertEqual(rec.repo, "github.com/example-org/example-repo")
            self.assertEqual(rec.ref, "#17")
            self.assertEqual(rec.pr_url, "https://github.com/example-org/example-repo/pull/17")
            self.assertEqual(rec.exit_code, 0)

            # Verify unattended PR cap store was NEVER created or mutated.
            self.assertEqual(pr_delivery.opened_prs(omh_home, hermes_home), frozenset())
            self.assertFalse(pr_delivery.opened_prs_path(omh_home, hermes_home).exists())

            # Negative proofs: echoed URL, chained gh pr create, and --dry-run must NOT record a PR receipt.
            for bad_cmd in (
                "echo https://github.com/example-org/example-repo/pull/18",
                "gh pr create --title A --body B && echo done",
                "gh pr create --dry-run --title A --body B",
            ):
                turn_truth.record_tool({
                    "session_id": "s-pr",
                    "turn_id": "t-bad",
                    "tool_name": "terminal",
                    "args": {"command": bad_cmd},
                    "result": json.dumps({
                        "output": "https://github.com/example-org/example-repo/pull/18\n",
                        "exit_code": 0,
                    }),
                    "status": "ok",
                })
            snap_bad = turn_truth.get("s-pr", "t-bad")
            assert snap_bad is not None
            self.assertEqual(snap_bad.receipts.deliveries, ())

    def test_git_push_receipt_and_negatives(self) -> None:
        turn_truth.record_tool({
            "session_id": "s-push",
            "turn_id": "t-ok",
            "tool_name": "terminal",
            "args": {"command": "git push origin feature/x"},
            "result": json.dumps({
                "output": "To github.com:example-org/example-repo.git\n   aaaa111..bbbb222  feature/x -> feature/x\n",
                "exit_code": 0,
            }),
            "status": "ok",
        })
        snap = turn_truth.get("s-push", "t-ok")
        assert snap is not None
        self.assertEqual(len(snap.receipts.deliveries), 1)
        d = snap.receipts.deliveries[0]
        self.assertEqual(d.kind, "push")
        self.assertEqual(d.repo, "github.com:example-org/example-repo.git")
        self.assertEqual(d.ref, "feature/x")
        self.assertEqual(d.sha, "bbbb222")

        # --dry-run and git status must NOT create push receipts.
        for cmd in ("git push --dry-run origin feature/x", "git push -n origin feature/x", "git status"):
            turn_truth.record_tool({
                "session_id": "s-push",
                "turn_id": "t-no",
                "tool_name": "terminal",
                "args": {"command": cmd},
                "result": json.dumps({"output": "ok", "exit_code": 0}),
                "status": "ok",
            })
        snap_no = turn_truth.get("s-push", "t-no")
        assert snap_no is not None
        self.assertEqual(snap_no.receipts.deliveries, ())

    def test_strip_non_active_text_strips_quotes_fences_blockquotes_keeps_contractions(self) -> None:
        text = (
            "I don't have `terminal` here.\n"
            "> I don't have read_file here.\n"
            "```python\nI don't have patch here.\n```\n"
            'The log printed "I don\'t have web_search".\n'
            "The note said 'blocked by pr_delivery_gate'.\n"
            "Error string `I don't have write_file` was logged."
        )
        stripped = turn_truth.strip_non_active_text(text)
        self.assertIn("I don't have terminal here.", stripped)
        self.assertNotIn("read_file", stripped)
        self.assertNotIn("patch", stripped)
        self.assertNotIn("web_search", stripped)
        self.assertNotIn("pr_delivery_gate", stripped)
        self.assertNotIn("write_file", stripped)

    def test_resolve_active_turn_id_requires_exact_session_match(self) -> None:
        fake_mod = types.ModuleType(turn_truth.HERMES_TURN_AGENT_MODULE)
        agent = types.SimpleNamespace(session_id="sess-match", _current_turn_id="turn-99")
        fake_mod.get_active_subagent_parent = lambda: agent  # type: ignore[attr-defined]
        old = sys.modules.get(turn_truth.HERMES_TURN_AGENT_MODULE)
        sys.modules[turn_truth.HERMES_TURN_AGENT_MODULE] = fake_mod
        try:
            self.assertEqual(turn_truth.resolve_active_turn_id("sess-match"), "turn-99")
            self.assertIsNone(turn_truth.resolve_active_turn_id("sess-other"))
            self.assertIsNone(turn_truth.resolve_active_turn_id(""))
            agent._current_turn_id = ""
            self.assertIsNone(turn_truth.resolve_active_turn_id("sess-match"))
        finally:
            if old is None:
                sys.modules.pop(turn_truth.HERMES_TURN_AGENT_MODULE, None)
            else:
                sys.modules[turn_truth.HERMES_TURN_AGENT_MODULE] = old

    def test_cancellation_cleanup_bounded_size_and_thread_safety(self) -> None:
        # Bounded eviction
        for idx in range(turn_truth.MAX_TURNS + 20):
            turn_truth.record_bound("sess-evict", f"t-{idx}", ["read_file"])
        self.assertIsNone(turn_truth.get("sess-evict", "t-0"))
        self.assertIsNotNone(turn_truth.get("sess-evict", f"t-{turn_truth.MAX_TURNS + 19}"))

        # Cancellation cleanup
        turn_truth.clear_turn("sess-evict", f"t-{turn_truth.MAX_TURNS + 19}")
        self.assertIsNone(turn_truth.get("sess-evict", f"t-{turn_truth.MAX_TURNS + 19}"))
        turn_truth.clear_session("sess-evict")
        self.assertIsNone(turn_truth.get("sess-evict", f"t-{turn_truth.MAX_TURNS + 18}"))

        # Concurrent sessions under threads
        errors: list[BaseException] = []

        def worker(idx: int) -> None:
            try:
                sid = f"conc-sess-{idx}"
                tid = f"conc-turn-{idx}"
                turn_truth.record_bound(sid, tid, ["terminal", f"tool_{idx}"])
                turn_truth.record_gate(sid, tid, "pr_delivery_gate", "terminal")
                snap = turn_truth.get(sid, tid)
                assert snap is not None
                assert snap.bound_tools == frozenset({"terminal", f"tool_{idx}"})
                assert len(snap.fired_gates) == 1
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()

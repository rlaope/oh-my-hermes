from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

# Support both `-m unittest tests.test_local_long_horizon` and `-s tests` discovery.
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from _local_package import load_local_package  # noqa: E402

load_local_package()

from omh.plugin_bundle.omh import local_long_horizon as lh  # noqa: E402

SID = "sess-a"
FAIL_OUT = "FAILED tests/test_x.py::test_y - AssertionError\n1 failed, 3 passed\nexit_code: 1"
PASS_OUT = "4 passed in 0.12s\nexit_code: 0"


def _read(sid: str = SID, path: str = "src/app.py") -> dict:
    return lh.record_local_tool_outcome(sid, "read_file", {"path": path}, "line 1")


def _test(sid: str = SID, out: str = FAIL_OUT, cmd: str = "python -m pytest -q") -> dict:
    return lh.record_local_tool_outcome(sid, "terminal", {"command": cmd}, out)


def _patch(sid: str = SID) -> dict:
    return lh.record_local_tool_outcome(sid, "patch", {"path": "src/app.py"}, "ok")


class LongHorizonTestBase(unittest.TestCase):
    def setUp(self) -> None:
        lh.reset_session()
        self.addCleanup(lh.reset_session)


class RepeatLoopTests(LongHorizonTestBase):
    def test_loop_detected_at_threshold_three(self) -> None:
        self.assertEqual(lh.LOOP_THRESHOLD, 3)
        first = _read()
        second = _read()
        self.assertFalse(first["loop_detected"])
        self.assertFalse(second["loop_detected"])
        self.assertEqual(second["repeat_count"], 2)
        self.assertIsNone(lh.build_long_horizon_guidance(SID))
        third = _read()
        self.assertTrue(third["loop_detected"])
        self.assertEqual(third["repeat_count"], 3)
        self.assertEqual(third["turn_calls"], 3)
        guidance = lh.build_long_horizon_guidance(SID)
        self.assertIsNotNone(guidance)
        self.assertTrue(guidance.startswith(lh.GUARD_PREFIX))
        self.assertIn("read_file", guidance)
        self.assertIn("3 times", guidance)

    def test_args_are_normalized_whitespace_and_key_order(self) -> None:
        lh.record_local_tool_outcome(SID, "search_files", {"pattern": "foo", "path": "src"}, "")
        lh.record_local_tool_outcome(SID, "search_files", {"path": "src", "pattern": " foo "}, "")
        state = lh.record_local_tool_outcome(SID, "search_files", {"path": "src", "pattern": "foo"}, "")
        self.assertTrue(state["loop_detected"])

    def test_distinct_args_do_not_trigger(self) -> None:
        for path in ("a.py", "b.py", "c.py", "d.py"):
            state = _read(path=path)
            self.assertFalse(state["loop_detected"])
            self.assertEqual(state["repeat_count"], 1)
        self.assertIsNone(lh.build_long_horizon_guidance(SID))

    def test_same_args_different_tool_do_not_trigger(self) -> None:
        lh.record_local_tool_outcome(SID, "read_file", {"path": "a.py"}, "")
        lh.record_local_tool_outcome(SID, "search_files", {"path": "a.py"}, "")
        state = lh.record_local_tool_outcome(SID, "lsp_hover", {"path": "a.py"}, "")
        self.assertFalse(state["loop_detected"])

    def test_edit_resets_repeat_streak(self) -> None:
        _read()
        _read()
        self.assertTrue(_read()["loop_detected"])
        reset = _patch()
        self.assertFalse(reset["loop_detected"])
        self.assertEqual(reset["repeat_count"], 0)
        self.assertIsNone(lh.build_long_horizon_guidance(SID))
        self.assertEqual(_read()["repeat_count"], 1)

    def test_write_file_and_namespaced_edit_tools_reset(self) -> None:
        for tool in ("write_file", "mcp__x__patch", "str_replace_editor"):
            with self.subTest(tool=tool):
                _read()
                _read()
                _read()
                state = lh.record_local_tool_outcome(SID, tool, {"path": "a"}, "")
                self.assertEqual(state["repeat_count"], 0)

    def test_new_turn_hides_stale_loop_nudge(self) -> None:
        for _ in range(3):
            _read()
        self.assertIsNotNone(lh.build_long_horizon_guidance(SID, turn_calls=3))
        self.assertIsNone(lh.build_long_horizon_guidance(SID, turn_calls=0))


class TestFailureTrackingTests(LongHorizonTestBase):
    def test_pytest_failure_sets_state_and_guidance(self) -> None:
        state = _test()
        self.assertTrue(state["last_test_failed"])
        self.assertFalse(state["edited_since_last_test"])
        guidance = lh.build_long_horizon_guidance(SID)
        self.assertIn("last test run failed", guidance)

    def test_unittest_traceback_and_nonzero_exit(self) -> None:
        out = "Traceback (most recent call last):\nAssertionError: 1 != 2\nFAILED (failures=1)\nexit_code: 1"
        state = _test(out=out, cmd="python -m unittest tests.test_x -v")
        self.assertTrue(state["last_test_failed"])

    def test_json_exit_code_and_other_runners(self) -> None:
        cases = {
            "cargo test": '{"output": "test result: FAILED", "exit_code": 101}',
            "npm test": '{"output": "Tests: 1 failed", "exit_code": 1}',
            "go test ./...": "--- FAIL: TestX\nexit_code: 1",
            "npx vitest run": "1 failed\nexit_code: 1",
        }
        for cmd, out in cases.items():
            with self.subTest(cmd=cmd):
                lh.reset_session(SID)
                self.assertTrue(_test(cmd=cmd, out=out)["last_test_failed"])

    def test_gather_evidence_tool_is_a_test_call(self) -> None:
        state = lh.record_local_tool_outcome(
            SID, "omh_gather_evidence", {"commands": ["python3 -m unittest tests.test_x"]}, "exit_code: 2"
        )
        self.assertTrue(state["last_test_failed"])

    def test_is_error_counts_as_failure(self) -> None:
        self.assertFalse(_test(out="", cmd="pytest")["last_test_failed"])  # empty output is unclear
        state = lh.record_local_tool_outcome(SID, "terminal", {"command": "pytest"}, "", is_error=True)
        self.assertTrue(state["last_test_failed"])

    def test_unclear_output_without_signal_is_ignored(self) -> None:
        state = _test(out="collecting ...")
        self.assertFalse(state["last_test_failed"])

    def test_non_test_commands_never_touch_test_state(self) -> None:
        state = lh.record_local_tool_outcome(SID, "terminal", {"command": "ls -la"}, "FAILED\nexit_code: 1")
        self.assertFalse(state["last_test_failed"])

    def test_edit_after_failure_marks_edited_and_quiets_guidance(self) -> None:
        _test()
        state = _patch()
        self.assertTrue(state["last_test_failed"])
        self.assertTrue(state["edited_since_last_test"])
        self.assertIsNone(lh.build_long_horizon_guidance(SID))

    def test_failed_edit_does_not_count_as_edit(self) -> None:
        _test()
        state = lh.record_local_tool_outcome(SID, "patch", {"path": "a"}, "no match", is_error=True)
        self.assertFalse(state["edited_since_last_test"])

    def test_passing_run_clears_failure(self) -> None:
        _test()
        _patch()
        state = _test(out=PASS_OUT)
        self.assertFalse(state["last_test_failed"])
        self.assertFalse(state["edited_since_last_test"])
        self.assertIsNone(lh.build_long_horizon_guidance(SID))
        unittest_ok = _test(out="Ran 5 tests in 0.1s\n\nOK", cmd="python -m unittest")
        self.assertFalse(unittest_ok["last_test_failed"])


class FalseCompletionTests(LongHorizonTestBase):
    def test_claim_done_after_failed_test_is_flagged(self) -> None:
        _test()
        for text in (
            "All tests pass. The task is complete.",
            "Done — ready to merge.",
            "I fixed the bug.",
            "작업을 완료했습니다.",
            "문제를 해결했습니다.",
        ):
            with self.subTest(text=text):
                notice = lh.check_false_completion(SID, text)
                self.assertIsNotNone(notice)
                self.assertTrue(notice.startswith(lh.GUARD_PREFIX))
                self.assertIn("nothing has been changed", notice)

    def test_edited_but_not_retested_is_flagged(self) -> None:
        _test()
        _patch()
        notice = lh.check_false_completion(SID, "Fixed the assertion; task completed.")
        self.assertIsNotNone(notice)
        self.assertIn("not re-run", notice)

    def test_cleared_after_passing_rerun(self) -> None:
        _test()
        _patch()
        _test(out=PASS_OUT)
        self.assertIsNone(lh.check_false_completion(SID, "All tests pass, done."))

    def test_honest_blockers_are_not_flagged(self) -> None:
        _test()
        for text in (
            "I could not fix it: tests still fail with an AssertionError in test_y.",
            "Blocked: 1 test is still failing because the fixture needs a database.",
            "The change is done but test_y fails; this is not yet resolved.",
            "I was unable to make the suite pass.",
            "Partially done. Remaining failure in test_y needs your input.",
            "테스트가 아직 실패합니다. 원인은 DB 픽스처입니다.",
            "수정은 했지만 테스트가 실패해서 막혀 있습니다.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(lh.check_false_completion(SID, text))

    def test_no_claim_is_not_flagged(self) -> None:
        _test()
        self.assertIsNone(lh.check_false_completion(SID, "Next I will look at the fixture setup."))

    def test_tool_call_turns_are_never_flagged(self) -> None:
        _test()
        self.assertIsNone(lh.check_false_completion(SID, "Done.", has_tool_calls=True))

    def test_healthy_or_unknown_session_not_flagged(self) -> None:
        self.assertIsNone(lh.check_false_completion("unknown", "All done!"))
        _test(out=PASS_OUT)
        self.assertIsNone(lh.check_false_completion(SID, "All tests pass, completed."))

    def test_final_message_resets_turn_calls(self) -> None:
        _read()
        _read()
        lh.check_false_completion(SID, "looking")
        self.assertEqual(_read(path="other.py")["turn_calls"], 1)


class ContextPressureTests(LongHorizonTestBase):
    def test_nudge_above_75_percent(self) -> None:
        guidance = lh.build_long_horizon_guidance(
            SID, estimated_prompt_chars=4 * 7_600, context_limit_tokens=10_000
        )
        self.assertIsNotNone(guidance)
        self.assertIn("over 75% full", guidance)

    def test_silent_at_or_below_75_percent(self) -> None:
        for chars in (0, 4 * 5_000, 4 * 7_500):
            with self.subTest(chars=chars):
                self.assertIsNone(
                    lh.build_long_horizon_guidance(SID, estimated_prompt_chars=chars, context_limit_tokens=10_000)
                )

    def test_silent_without_context_limit(self) -> None:
        self.assertIsNone(lh.build_long_horizon_guidance(SID, estimated_prompt_chars=10_000_000))
        self.assertIsNone(
            lh.build_long_horizon_guidance(SID, estimated_prompt_chars=10_000_000, context_limit_tokens=0)
        )

    def test_healthy_session_has_zero_guidance(self) -> None:
        _read(path="a.py")
        _patch()
        _test(out=PASS_OUT)
        self.assertIsNone(
            lh.build_long_horizon_guidance(SID, estimated_prompt_chars=4 * 1_000, context_limit_tokens=32_768)
        )

    def test_conditions_combine_into_one_notice(self) -> None:
        _test()
        guidance = lh.build_long_horizon_guidance(SID, estimated_prompt_chars=4 * 9_000, context_limit_tokens=10_000)
        self.assertEqual(guidance.count(lh.GUARD_PREFIX), 1)
        self.assertIn("last test run failed", guidance)
        self.assertIn("over 75% full", guidance)


class SessionLifecycleTests(LongHorizonTestBase):
    def test_sessions_are_isolated(self) -> None:
        _test(sid="a")
        for _ in range(3):
            _read(sid="b")
        self.assertIn("last test run failed", lh.build_long_horizon_guidance("a"))
        self.assertNotIn("read_file", lh.build_long_horizon_guidance("a"))
        self.assertNotIn("last test run failed", lh.build_long_horizon_guidance("b"))

    def test_reset_single_and_all(self) -> None:
        _test(sid="a")
        _test(sid="b")
        lh.reset_session("a")
        self.assertIsNone(lh.build_long_horizon_guidance("a"))
        self.assertIsNotNone(lh.build_long_horizon_guidance("b"))
        lh.reset_session("missing")
        lh.reset_session()
        self.assertIsNone(lh.build_long_horizon_guidance("b"))

    def test_lru_evicts_least_recently_used(self) -> None:
        _test(sid="s0")
        for i in range(1, lh.MAX_SESSIONS):
            _read(sid=f"s{i}")
        lh.build_long_horizon_guidance("s0")  # touch s0 so s1 is oldest
        _read(sid="new")
        self.assertEqual(len(lh._SESSIONS), lh.MAX_SESSIONS)
        self.assertNotIn("s1", lh._SESSIONS)
        self.assertIn("s0", lh._SESSIONS)
        self.assertIsNotNone(lh.build_long_horizon_guidance("s0"))

    def test_read_only_calls_do_not_create_sessions(self) -> None:
        lh.build_long_horizon_guidance("ghost")
        lh.check_false_completion("ghost", "done")
        self.assertNotIn("ghost", lh._SESSIONS)

    def test_concurrent_recording_is_consistent(self) -> None:
        def worker() -> None:
            for _ in range(200):
                _read(sid="shared")

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        state = _read(sid="shared")
        self.assertEqual(state["turn_calls"], 1601)
        self.assertEqual(state["repeat_count"], 1601)


if __name__ == "__main__":
    unittest.main()

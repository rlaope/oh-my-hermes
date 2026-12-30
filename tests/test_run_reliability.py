"""Native observation-driven reliability without retry or provider assumptions."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import _load_local_omh  # noqa: F401
from omh.plugin_bundle.omh import run_reliability as r


class RunReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        r._STATES.clear()
        r._RECOVERY.clear()
        self.env = patch.dict("os.environ", {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def begin(self, session="s", model="hosted", **kwargs):
        return r.begin_turn(session, model, omh_home=self.home, **kwargs)

    def response(self, content="", **kwargs):
        r.observe_response(session_id="s", response={"assistant_message": {"content": content, "tool_calls": []}}, **kwargs)

    def test_healthy_hosted_and_local_quiet(self):
        for model in ("hosted", "local"):
            self.assertEqual(self.begin(model=model), "")
            self.response("Useful response", model=model)
            self.assertEqual(r.tool_feedback("s", tool_name="terminal", arguments={"command": "test"}, result="pass"), "")
            self.assertEqual(r.pending_feedback("s"), "")

    def test_repeat_tool_requires_same_arguments_and_output(self):
        self.begin()
        for i in range(4):
            self.assertEqual(r.tool_feedback("s", tool_name="terminal", arguments={"command": "poll"}, result=str(i)), "")
        self.assertEqual(r.tool_feedback("s", tool_name="terminal", arguments={"command": "poll"}, result="3"), "")
        self.assertIn("Stop that unchanged action", r.tool_feedback("s", tool_name="terminal", arguments={"command": "poll"}, result="3"))
        self.assertEqual(r.tool_feedback("s", tool_name="terminal", arguments={"command": "poll"}, result="3"), "")

    def test_response_failures_bounded_and_turn_isolated(self):
        self.begin(turn_id="t1")
        self.response("", turn_id="t2")
        self.assertEqual(r.pending_feedback("s"), "")
        self.response("", model="other")
        self.assertEqual(r.pending_feedback("s"), "")
        self.response("", turn_id="t1")
        self.assertIn("no usable", r.pending_feedback("s"))
        self.response("")
        self.assertEqual(r.pending_feedback("s"), "")
        self.response("partial", finish_reason="length")
        self.assertIn("smaller edit", r.pending_feedback("s"))
        for _ in range(3):
            self.response("same")
        self.assertIn("Repeated output", r.pending_feedback("s"))
        r.observe_error("s", error={"message": "connection lost"})
        self.assertEqual(r.pending_feedback("s"), "")

    def test_error_survives_process_state_loss_without_sensitive_text(self):
        self.env.stop()
        self.env = patch.dict("os.environ", {"OMH_RUN_RECOVERY_PERSIST": "1"}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.begin()
        r.observe_error("s", error={"message": "repetition secret-token /private/file"})
        files = list(self.home.glob("runtime/run_reliability/*.json"))
        if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
            self.assertEqual(files, [])
            self.assertIn("Repeated output", self.begin())
            return
        self.assertEqual(len(files), 1)
        payload = files[0].read_text()
        self.assertNotIn("secret-token", payload)
        self.assertNotIn("/private", payload)
        self.assertEqual(json.loads(payload)["reason"], "repetition")
        r._STATES.clear()
        r._RECOVERY.clear()
        self.assertIn("Previous interrupted/degraded turn", self.begin())
        self.assertEqual(self.begin(), "")

    def test_host_abort_without_post_hook_keeps_recovery_checkpoint(self):
        self.begin()
        r.observe_request("s", model="hosted", turn_id="native")
        r._STATES.clear()
        self.assertIn("no observed completion", self.begin())
        r.observe_request("s", model="hosted", turn_id="next")
        self.response("Completed and checked", turn_id="next")
        r._STATES.clear()
        self.assertEqual(self.begin(), "")

    def test_budget_uses_elapsed_time_and_does_not_reset_on_request(self):
        with patch.dict("os.environ", {"OMH_RUN_BUDGET_SECONDS": "100"}), patch.object(r.time, "monotonic", return_value=10):
            self.assertIn("100 seconds", self.begin())
        with patch.object(r.time, "monotonic", return_value=90):
            r.observe_request("s", model="hosted", turn_id="native")
            self.assertIn("20 seconds", r.pending_feedback("s"))
            self.assertEqual(r.pending_feedback("s"), "")
        with patch.object(r.time, "monotonic", return_value=120):
            self.assertIn("0 seconds", r.pending_feedback("s"))
            self.assertEqual(r.pending_feedback("s"), "")

    def test_default_memory_only_and_consumed_notices_do_not_recur(self):
        self.begin()
        r.observe_request("s", model="hosted")
        self.assertFalse((self.home / "runtime").exists())
        r.observe_error("s", error="empty")
        self.assertIn("no usable", r.pending_feedback("s"))
        self.assertEqual(self.begin(), "")

    def test_recovery_changes_same_model_pacing(self):
        self.begin()
        r.observe_error("s", error="repetition")
        self.assertIn("one small action", self.begin())
        self.assertEqual(r.tool_feedback("s", tool_name="terminal", arguments={}, result="same"), "")
        self.assertIn("Stop that unchanged action", r.tool_feedback("s", tool_name="terminal", arguments={}, result="same"))

    def test_oversized_observation_not_hashed_or_repeated(self):
        self.begin()
        for _ in range(4):
            self.assertEqual(r.tool_feedback("s", tool_name="terminal", result="x" * 100000), "")

    def test_persistence_rejects_symlink_directory(self):
        target = self.home / "outside"
        target.mkdir()
        if hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
            (self.home / "runtime").symlink_to(target, target_is_directory=True)
        with patch.dict("os.environ", {"OMH_RUN_RECOVERY_PERSIST": "1"}):
            self.begin()
            r.observe_request("s", model="hosted")
        self.assertEqual(list(target.iterdir()), [])

    def test_invalid_budget_and_missing_session_quiet(self):
        for value in ("", "nan", "inf", "-1", "oops"):
            with patch.dict("os.environ", {"OMH_RUN_BUDGET_SECONDS": value}):
                self.assertEqual(self.begin(), "")
        self.assertEqual(self.begin(session=""), "")
        self.assertEqual(r.tool_feedback("missing"), "")

    def test_session_and_model_receipts_are_separate(self):
        self.begin("one", "local")
        self.begin("two", "hosted")
        r.observe_error("one", model="local", error="empty")
        self.assertEqual(r.pending_feedback("two"), "")
        self.assertEqual(self.begin("one", "hosted"), "")
        self.assertIn("no usable", self.begin("one", "local"))


if __name__ == "__main__":
    unittest.main()

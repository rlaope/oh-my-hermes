"""#3721: identify a slow pre-tool stage without disclosing the call or changing its outcome."""

from __future__ import annotations

from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import _load_local_omh  # noqa: F401

from omh.plugin_bundle.omh.hooks import tool_hooks as hooks  # noqa: E402


class PreToolTimingTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.home = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(hooks, "monotonic", side_effect=lambda: self.now))
        self.enterContext(patch.object(hooks, "_warn_after", {}))
        self.snapshot = self.enterContext(patch.object(hooks, "snapshot_before_edit"))
        self.burst = self.enterContext(patch.object(hooks, "record_tool_call"))

    def invoke(self):
        return hooks.pre_tool_call(
            tool_name="sensitive-tool", args={"path": "private-path", "data": "secret"},
            session_id="private-session", tool_call_id="private-call", turn_id="private-turn",
            omh_home=self.home, hermes_home=self.home,
        )

    def delay(self, seconds, result=None):
        def finish(*args, **kwargs):
            self.now += seconds
            return result
        return finish

    def test_slow_snapshot_logs_only_the_stage_and_duration(self):
        self.snapshot.side_effect = self.delay(33)
        self.burst.side_effect = self.delay(2)
        with self.assertLogs(hooks._LOG, "WARNING") as logged:
            self.assertIsNone(self.invoke())
        self.burst.assert_called_once()
        self.assertEqual(logged.output, [
            "WARNING:omh.tool_hooks:slow pre_tool_call stage=consistency_snapshot elapsed_ms=33000",
        ])

    def test_binding_degradation_keeps_its_directive_and_redacts_the_error(self):
        def failed_binding(*args, **kwargs):
            self.now += 2
            raise RuntimeError("private-binding-error")

        with patch.object(hooks.runtime_paths, "plugin_homes", side_effect=failed_binding), \
                self.assertLogs(hooks._LOG, "WARNING") as logged:
            self.assertTrue(self.invoke()["omh_degradation"]["degraded"])
        self.burst.assert_not_called()
        self.assertEqual(logged.output, ["WARNING:omh.tool_hooks:slow pre_tool_call stage=profile_binding elapsed_ms=2000"])

    def test_slow_rule_refusal_survives_a_broken_log_sink(self):
        veto = {"action": "block", "message": "private-rule-text"}
        with patch.object(hooks, "toolcall_rule_directive", side_effect=self.delay(3, veto)), \
                patch.object(hooks._LOG, "warning", side_effect=AssertionError("host log handler failed")) as warn:
            refused = self.invoke()
            self.assertEqual({**refused, "message": refused["message"].partition("\n[omh_denial/v1] ")[0]}, veto)
        warn.assert_called_once_with("slow pre_tool_call stage=%s elapsed_ms=%d", "tool_rules", 3000)
        self.burst.assert_not_called()

    def test_fast_calls_are_quiet_and_each_stage_has_its_own_cooldown(self):
        self.burst.side_effect = self.delay(0.75)
        with self.assertNoLogs(hooks._LOG, "WARNING"):
            self.invoke()
        self.burst.side_effect = self.delay(1)
        with self.assertLogs(hooks._LOG, "WARNING") as logged:
            self.invoke()
            self.invoke()
            self.snapshot.side_effect = self.delay(2)
            self.invoke()
            self.snapshot.side_effect = None
            self.now += 60
            self.invoke()
        self.assertEqual([r.getMessage() for r in logged.records], [
            "slow pre_tool_call stage=tool_burst elapsed_ms=1000",
            "slow pre_tool_call stage=consistency_snapshot elapsed_ms=2000",
            "slow pre_tool_call stage=tool_burst elapsed_ms=1000",
        ])
        self.assertEqual(self.burst.call_count, 5)

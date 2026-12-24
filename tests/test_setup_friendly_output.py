"""Setup ends with a next action, not a control-plane tour."""
from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.commands import setup
from omh.commands.language import LANGUAGE_CODES, tr


class FriendlySetupOutputTests(unittest.TestCase):
    def payload(self):
        return {
            "steps": {"install": {"skills": ["a"]}, "profile": {"default_executor": "choose"}},
            "hermes_native": {"discovery_status": "config_registered_reload_required"},
            "operator_summary": {"status": "configured", "command_path": {"found": True, "path": "/bin/omh"}},
        }

    def render(self, payload, language="en"):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(setup, "_use_color", return_value=False):
            setup._print_setup_summary(payload, language=language)
        return output.getvalue()

    def test_success_has_one_clear_launch_action_in_every_locale(self):
        for language in LANGUAGE_CODES:
            with self.subTest(language=language):
                output = self.render(self.payload(), language)
                self.assertIn("`omh`", output)
                self.assertLessEqual(len(output.splitlines()), 12)
                self.assertIn("omh model-chains interview", output)
                self.assertNotIn("--default-executor", output)

    def test_preview_and_skipped_connection_do_not_offer_a_ready_launch(self):
        for status, discovery, dry_run in (
            ("dry_run", "dry_run_not_observed", True),
            ("skills_only", "not_registered_skip_apply", False),
        ):
            with self.subTest(status=status):
                payload = self.payload()
                payload["dry_run"] = dry_run
                payload["operator_summary"]["status"] = status
                payload["hermes_native"]["discovery_status"] = discovery
                output = self.render(payload)
                self.assertNotIn("Run `omh` to", output)
                self.assertIn("omh setup", output) if not dry_run else self.assertIn("--dry-run", output)

    def test_missing_command_and_profile_failures_keep_actionable_details(self):
        payload = self.payload()
        payload["operator_summary"]["command_path"] = {"found": False}
        payload["hermes_profiles"] = [{"profile": "work", "status": "failed", "error": "config write refused"}]
        output = self.render(payload)
        self.assertIn("PATH", output)
        self.assertIn("config write refused", output)
        self.assertIn("work", output)

    def test_the_title_follows_the_answer_and_the_menu_bar_line_does_not_change_it(self):
        for language in LANGUAGE_CODES:
            for status in ("answered", "no_answer", "late", "stopped", "not_tested"):
                with self.subTest(language=language, status=status):
                    payload = self.payload()
                    payload["steps"]["menubar"] = {"status": "installed"}
                    payload["agent_answer"] = {"status": status, "message": "the plain reason"}
                    if status == "not_tested":
                        del payload["agent_answer"]["message"]
                    output = self.render(payload, language)
                    self.assertIn(tr(language, f"setup_{status}"), output)
                    self.assertEqual("the plain reason" in output, status not in ("answered", "not_tested"))
                    self.assertEqual(tr(language, "agent_fix") in output, status == "no_answer")
                    self.assertEqual(tr(language, "agent_try_later") in output, status in ("late", "stopped"))


if __name__ == "__main__":
    unittest.main()

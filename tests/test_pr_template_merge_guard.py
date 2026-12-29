"""Check the repository template against the wording guard, not shell parsing."""

import unittest
from pathlib import Path

from src.plugin_bundle.omh.pr_delivery_gate import _asks_a_bot

TEMPLATE = Path(__file__).resolve().parents[1] / ".github/pull_request_template.md"


class TemplateMergeGuardTests(unittest.TestCase):
    def test_template_with_open_and_checked_boxes(self):
        template = TEMPLATE.read_text(encoding="utf-8")
        checked = template.replace("- [ ]", "- [x]")
        self.assertNotEqual(template, checked)
        for state, body in (("open", template), ("checked", checked)):
            with self.subTest(state=state, scope="lines"):
                self.assertEqual([line for line in body.splitlines() if _asks_a_bot(line)], [])
            with self.subTest(state=state, scope="body"):
                self.assertFalse(_asks_a_bot(body))
            with self.subTest(state=state, scope="appended command"):
                self.assertTrue(_asks_a_bot(body + "\n/merge"))

    def test_guard_still_flags_original_wording_and_commands(self):
        for text in (
            "- [ ] Prepared handoffs or plans are labeled `prepared_not_observed`, "
            "never as execution, review, CI, or merge evidence",
            "This is not merge evidence.",
            "/merge",
        ):
            with self.subTest(text=text):
                self.assertTrue(_asks_a_bot(text))

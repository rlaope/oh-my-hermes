"""Per-profile preferences reorder relevant, loadable suggestions only."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import skill_shortlist as shortlist  # noqa: E402
from omh.plugin_bundle.omh.hooks import llm_hooks  # noqa: E402

WORK = "Review customer support tickets and redact private data before sharing the export with a vendor."
PREFERENCE = "support-operations"
HIGH_SIGNAL = "The server needs tensor parallel inference on four GPUs to deploy our model."


class ProfileSuggestionsTests(unittest.TestCase):
    def setUp(self):
        self.names = shortlist.catalog_skill_names()
        self.assertIsNotNone(self.names)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def configure(self, value):
        (self.home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        skill_suggestions: " + value + "\n",
            encoding="utf-8",
        )

    def test_profile_orders_relevant_candidates_and_does_not_echo_setting_text(self):
        self.assertFalse(shortlist.skill_candidates_for_turn(HIGH_SIGNAL))
        chosen = shortlist.skill_candidates_for_turn(HIGH_SIGNAL, installed=self.names, suggestions="inference-serving")
        self.assertEqual([name for name, _ in chosen], ["omh-inference-serving"])
        self.configure(PREFERENCE + ",untrusted-data,jev-ask,maestro")
        pref = shortlist.profile_suggestions(self.home)
        self.assertEqual(shortlist.profile_suggestions(self.home / "unrelated"), "")
        default = shortlist.skill_candidates_for_turn(WORK, installed=self.names)
        ranked = shortlist.skill_candidates_for_turn(WORK, installed=self.names, suggestions=pref)
        self.assertEqual(ranked[0][0], "omh-support-operations")
        self.assertIn("profile pin", ranked[0][1])
        self.assertLessEqual(len(ranked), 3)
        self.assertNotIn("untrusted-data", str(ranked))
        self.assertNotEqual(default, ranked)
        self.configure("off")
        self.assertEqual(shortlist.profile_suggestions(self.home), "off")
        self.assertFalse(shortlist.skill_candidates_for_turn(WORK, installed=self.names, suggestions="off"))

    def test_user_choice_and_installation_precede_pins(self):
        for msg in ("OMH 스킬 쓰지 말고 ", "스킬 사용하지 마세요. ", "Do not use OMH skills. ", "Without skills, "):
            self.assertFalse(shortlist.skill_candidates_for_turn(msg + WORK, installed=self.names,
                             decided_workflows=("verification-gate",), suggestions=PREFERENCE))
        for msg in ("Thanks", "What is a GPU?", "How do I pair my phone with my headphones?"):
            self.assertFalse(shortlist.skill_candidates_for_turn(msg, installed=self.names,
                             suggestions="mobile-pair,inference-serving"))
        for available in (None, frozenset(), frozenset({"verification-gate"})):
            self.assertNotIn("profile pin", str(shortlist.skill_candidates_for_turn(
                WORK, installed=available, suggestions=PREFERENCE)))
        decided = ("verification-gate",)
        for pref in ("off", PREFERENCE):
            self.assertEqual(shortlist.skill_candidates_for_turn(WORK, suggestions=pref, installed=self.names,
                             decided_workflows=decided)[0][0], "omh-verification-gate")
        direct = {"hints": [{"id": "direct_workflow_invocation"}]}
        self.assertFalse(shortlist.skill_candidates_for_turn(WORK, suggestions=PREFERENCE,
                         installed=self.names, route_hint_payload=direct))

    def test_real_hook_uses_profile_only_when_loadable(self):
        self.configure(PREFERENCE)
        with patch.object(llm_hooks, "hermes_loadable_skill_names", return_value=self.names):
            for i, tools in enumerate((["skill_view"], ["terminal"])):
                result = llm_hooks.pre_llm_call(user_message=WORK, session_id=f"profile-test-{i}",
                         turn_id="t", platform="tui", is_first_turn=True, omh_home=str(self.home / "omh"),
                         hermes_home=str(self.home), tool_names=tools)
                self.assertEqual("profile pin" in (result or {}).get("context", ""), i == 0)

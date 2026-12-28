from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()

import _skill_contracts as contracts
import _skill_routes as routes

SKILL = "mobile-release"
REFERENCE_PATH = "references/mobile-release-method.md"


class MobileReleaseCatalogTests(unittest.TestCase):
    """#1568: signing, privacy, beta, staged rollout and hotfix are named outputs."""

    def test_the_five_store_gates_are_named_outputs(self) -> None:
        mine = contracts.definition(SKILL)
        self.assertEqual(
            mine.expected_outputs,
            (
                "signing_plan/v1",
                "privacy_declaration_check/v1",
                "beta_channel_plan/v1",
                "staged_rollout_plan/v1",
                "hotfix_plan/v1",
            ),
        )
        contracts.assert_one_expectation_per_output(self, mine)

    def test_the_halt_and_the_next_build_come_before_the_rollout(self) -> None:
        mine = contracts.definition(SKILL)
        self.assertTrue(mine.safety_rules[0].startswith("A store release cannot be rolled back"))
        rollout = next(line for line in mine.artifact_expectations if line.startswith("staged_rollout_plan/v1"))
        self.assertIn("thresholds that halt each step", rollout)
        hotfix = next(line for line in mine.artifact_expectations if line.startswith("hotfix_plan/v1"))
        self.assertIn("higher build number", hotfix)
        signing = next(line for line in mine.artifact_expectations if line.startswith("signing_plan/v1"))
        self.assertIn("never contains the secret itself", signing)

    def test_the_reference_gives_both_stores_every_gate(self) -> None:
        table = contracts.reference(SKILL, REFERENCE_PATH).split("## 1. Per-platform gates", 1)[1].split("## 2.", 1)[0]
        rows = [line for line in table.splitlines() if line.startswith("| ") and not line.startswith("| Gate") and "---" not in line]
        self.assertEqual([row.split("|")[1].strip() for row in rows], ["signing", "privacy", "beta", "rollout", "no rollback"])
        for row in rows:
            with self.subTest(gate=row.split("|")[1].strip()):
                self.assertTrue(all(cell.strip() for cell in row.strip("|").split("|")))
        body = contracts.body(SKILL)
        self.assertIn(REFERENCE_PATH, body)

    def test_release_cut_names_the_other_side(self) -> None:
        sibling = [text for text in contracts.definition("release-cut").do_not_use_when if f"`{SKILL}`" in text]
        self.assertEqual(len(sibling), 1)
        mine = contracts.definition(SKILL).do_not_use_when
        for other in ("release-cut", "deploy-and-monitor", "production-audit", "app-debugging"):
            with self.subTest(sibling=other):
                self.assertEqual(len([text for text in mine if f"`{other}`" in text]), 1)


class MobileReleaseRoutingTests(unittest.TestCase):
    def test_the_store_release_asks_dispatch_here(self) -> None:
        routes.assert_dispatch(self, SKILL, (
            "we are shipping 3.2 to the app store and google play next week",
            "our testflight build is stuck in beta review",
            "the play store staged rollout is at 20% and crashes went up, halt it and plan the fix",
            "set up code signing and provisioning profiles for the ios release",
            "update the privacy manifest for the required reason apis before we submit",
            "push a hotfix for the android release, the login crashes",
        ))

    def test_generic_releases_and_deploy_watching_keep_their_owners(self) -> None:
        routes.assert_selected_owners(self, (
            ("set up a staged rollout for the api release", "release-cut"),
            ("cut a release and tag it", "release-cut"),
            ("deploy the api that the ios app calls and keep an eye on release health", "deploy-and-monitor"),
        ))

    def test_the_same_words_elsewhere_stay_away(self) -> None:
        routes.assert_no_dispatch_or_candidate(self, SKILL, (
            "the play store on my phone will not open",
            "my google play gift card did not work",
            "the app store keeps asking for my password",
            "rotate the keystore for the kafka brokers",
            "my android phone battery drains fast",
        ))

    def test_everyday_phrases_need_a_word_of_release_work(self) -> None:
        routes.assert_withdrawals(self, SKILL, (
            ("the play store on my phone will not open", True),
            ("my google play gift card did not work", True),
            ("apple rejected our app store submission", False),
            ("we are shipping 3.2 to the app store and google play next week", False),
        ))


if __name__ == "__main__":
    unittest.main()

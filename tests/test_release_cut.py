from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()

import _skill_contracts as contracts
import _skill_routes as routes
from omh.plugin_bundle.omh.awareness import awareness_route_hint

SKILL = "release-cut"
WATCH = "deploy-and-monitor"
REFERENCE_PATH = "references/release-and-rollback-method.md"


class ReleaseCutCatalogTests(unittest.TestCase):
    def test_a_plan_is_not_ready_without_a_named_rollback_trigger_and_command(self) -> None:
        """#1693: readiness is a verdict over the rollback, decided before it is needed."""

        mine = contracts.definition(SKILL)
        rule = mine.safety_rules[0]
        self.assertTrue(
            rule.startswith("A release plan cannot be ready without a named rollback trigger and the exact command that performs it")
        )
        self.assertIn("release_readiness_verdict/v1", mine.expected_outputs)
        verdict = next(line for line in mine.artifact_expectations if line.startswith("release_readiness_verdict/v1"))
        self.assertIn("named rollback trigger and its exact command", verdict)
        trigger = next(line for line in mine.artifact_expectations if line.startswith("rollback_trigger/v1"))
        for field in ("signal and threshold", "exact command", "who runs it"):
            with self.subTest(field=field):
                self.assertIn(field, trigger)

    def test_the_cut_freezes_the_branch_until_the_tag_is_pushed(self) -> None:
        """This repository's own failure: a merge during the cut broke the atomic push."""

        mine = contracts.definition(SKILL)
        self.assertTrue(any("between starting a cut and its tag push" in rule for rule in mine.safety_rules))
        cut = contracts.reference(SKILL, REFERENCE_PATH).split("## 2. The cut sequence", 1)[1].split("## 3.", 1)[0]
        self.assertLess(cut.index("| 2 | Freeze the release branch"), cut.index("| 3 | Run the cut"))
        self.assertLess(cut.index("| 3 | Run the cut"), cut.index("| 4 | Pass the approval gate"))
        self.assertLess(cut.index("| 5 | Publish"), cut.index("| 6 | Curate the notes"))

    def test_the_boundary_with_the_deploy_watch_is_stated_from_both_sides(self) -> None:
        mine = contracts.definition(SKILL)
        self.assertEqual(len([text for text in mine.do_not_use_when if f"`{WATCH}`" in text]), 1)
        self.assertEqual(len([text for text in contracts.definition(WATCH).do_not_use_when if f"`{SKILL}`" in text]), 1)

    def test_the_method_lives_in_the_reference(self) -> None:
        reference = contracts.reference(SKILL, REFERENCE_PATH)
        for heading in ("## 2. The cut sequence", "## 3. Rollout stages", "## 4. Rollback trigger and command"):
            with self.subTest(heading=heading):
                self.assertIn(heading, reference)
        body = contracts.body(SKILL)
        self.assertIn(REFERENCE_PATH, body)
        self.assertNotIn("## 2. The cut sequence", body)


class ReleaseCutRoutingTests(unittest.TestCase):
    def test_the_issue_rows_dispatch_here(self) -> None:
        routes.assert_dispatch(self, SKILL, (
            "cut a release and tag it",
            "roll back the last deploy",
            "set up a canary for this service",
        ))

    def test_watching_a_deploy_stays_with_the_deploy_watch(self) -> None:
        self.assertEqual(
            routes.discord_route("deploy this service to staging and keep an eye on release health")["selected_skill"],
            WATCH,
        )
        route = routes.discord_route("watch metrics after the deploy")
        self.assertNotEqual(route["action"], "dispatch")
        self.assertEqual(route.get("candidate_skill"), WATCH)

    def test_the_same_words_outside_shipping_software_stay_away(self) -> None:
        for message in (
            "the band cut a release of their new album",
            "my canary stopped singing",
            "the release candidate for mayor spoke tonight",
            "roll back the carpet in the hallway",
        ):
            with self.subTest(message=message):
                route = routes.discord_route(message)
                self.assertNotEqual(route["action"], "dispatch")
                self.assertNotEqual(route.get("candidate_skill"), SKILL)
                self.assertNotEqual(awareness_route_hint(message).get("selected_workflow"), SKILL)


if __name__ == "__main__":
    unittest.main()

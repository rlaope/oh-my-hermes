from __future__ import annotations

import re
import unittest

from _local_package import load_local_package

load_local_package()

import _skill_contracts as contracts
import _skill_routes as routes
from omh.plugin_bundle.omh.awareness import awareness_route_hint
from omh.skills.packaging import builtin_skill_reference_templates

SKILL = "git-workflow"
REFERENCE_PATH = "references/git-repair-method.md"


def _skill_texts() -> list[str]:
    body = contracts.body(SKILL)
    references = [
        template.content for template in builtin_skill_reference_templates() if template.skill_name == SKILL
    ]
    return [body, *references]


class GitWorkflowCatalogTests(unittest.TestCase):
    def test_what_is_pushed_is_named_before_any_rewrite(self) -> None:
        """#1695: the inventory comes first, in the outputs and in the opening steps."""

        mine = contracts.definition(SKILL)
        self.assertEqual(mine.expected_outputs[0], "pushed_state_inventory/v1")
        self.assertIn("pushed", mine.opening_steps[0])
        self.assertTrue(any(rule.startswith("Name what is already pushed before planning any rewrite") for rule in mine.safety_rules))

    def test_every_force_push_is_leased(self) -> None:
        mine = contracts.definition(SKILL)
        self.assertTrue(any("`--force-with-lease`" in rule and "never part of the plan" in rule for rule in mine.safety_rules))
        # No shipped text for this skill offers an unleased force-push: the
        # only `--force` it may spell is the bare form it names to forbid.
        bare = re.compile(r"--force(?![-\w])")
        for text in _skill_texts():
            with self.subTest(text=text[:40]):
                offered = [m.start() for m in bare.finditer(text) if not text[: m.start()].endswith("bare `")]
                self.assertEqual(offered, [])

    def test_the_procedures_live_in_the_reference(self) -> None:
        reference = contracts.reference(SKILL, REFERENCE_PATH)
        for heading in ("Inventory what is pushed", "Conflicts", "Bisect", "History rewrite", "Stacked branches"):
            with self.subTest(heading=heading):
                self.assertIn(heading, reference)
        self.assertIn("never picked", reference)


class GitWorkflowRoutingTests(unittest.TestCase):
    def test_the_issue_rows_dispatch_here(self) -> None:
        for message in (
            "resolve this merge conflict",
            "bisect to find which commit broke it",
            "clean up this branch's history before review",
        ):
            with self.subTest(message=message):
                route = routes.discord_route(message)
                self.assertEqual(route["action"], "dispatch")
                self.assertEqual(route["selected_skill"], SKILL)
                self.assertEqual(awareness_route_hint(message).get("selected_workflow"), SKILL)

    def test_the_same_words_outside_a_repository_stay_away(self) -> None:
        for message in (
            "how do I bisect an angle with a compass",
            "force push the car out of the snow",
            "we need to resolve the conflict between the two teams",
            "cherry-pick the best apples at the orchard",
            "clean up my browser history",
            "the reflog of my feelings",
        ):
            with self.subTest(message=message):
                self.assertNotEqual(routes.discord_route(message)["action"], "dispatch")
                self.assertNotEqual(routes.discord_route(message).get("selected_skill"), SKILL)

    def test_siblings_keep_their_lanes(self) -> None:
        self.assertEqual(routes.discord_route("write the commit message")["selected_skill"], "commit-pr-authoring")
        self.assertEqual(
            routes.discord_route("the build is failing with a compile error")["selected_skill"], "build-failure-triage"
        )


if __name__ == "__main__":
    unittest.main()

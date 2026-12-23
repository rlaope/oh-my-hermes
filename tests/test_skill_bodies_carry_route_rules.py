"""Rules main's route block carried that no skill held after F7 now sit in the skill they belong to.

F7 stopped injecting `[OMH Route Hint]`. The final review (`review-kits/F7.md`,
"Final review (23f3f0596)", section 3) checked every kind of instruction the
block carried against every skill file and found seven that no skill holds:
dag-ulw's offer, cancel-or-run and control gates; code-review's reply-format
precedence; the one-checklist-tool rule for plan and ultraperf; and three
coding-handoff rules for ultrawork and maestro. Each rule is checked here in
the rendered SKILL.md, where the model reads it after `skill_view`.
"""

from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()
from omh.skills.render import builtin_skill_templates

RULES = {
    "dag-ulw": (
        "ask one short question whether to run it as a DAG",
        "ask one short question that names both readings",
        "do not define a new run",
    ),
    "code-review": ("a reply format the person set, such as a required last line, still comes last",),
    "plan": ("in ONE tool, never both", "exactly one item active", "never execution evidence"),
    "ultraperf": ("in ONE tool, never both", "exactly one item active", "never execution evidence"),
    "ultrawork": (
        "never turn an authorized merge or deploy into 'no merge'",
        "a delegated subtask finishing is not the goal finishing",
        "never write continuity into the product repo's `.omo` or `.omx`",
    ),
    "maestro": (
        "never turn an authorized merge or deploy into 'no merge'",
        "a delegated subtask finishing is not the goal finishing",
        "never write continuity into the product repo's `.omo` or `.omx`",
    ),
}


def _bodies() -> dict[str, str]:
    return {template.name: template.content for template in builtin_skill_templates()}


class RestoredRulesTests(unittest.TestCase):
    def test_each_rule_is_in_its_skill(self) -> None:
        bodies = _bodies()
        for skill, phrases in RULES.items():
            body = " ".join(bodies[skill].split()).lower()
            for phrase in phrases:
                with self.subTest(skill=skill, phrase=phrase):
                    self.assertIn(phrase.lower(), body)

    def test_the_dag_gates_come_before_define(self) -> None:
        body = " ".join(_bodies()["dag-ulw"].split())
        define = body.index("Plan the graph and call `omh_dag action=define`")
        for phrase in ("ask one short question whether to run it as a DAG", "do not define a new run"):
            with self.subTest(phrase=phrase):
                self.assertLess(body.index(phrase), define)

    def test_code_review_no_longer_contradicts_a_required_last_line(self) -> None:
        body = " ".join(_bodies()["code-review"].split())
        self.assertNotIn("End the result with a `Not checked` list:", body)


if __name__ == "__main__":
    unittest.main()

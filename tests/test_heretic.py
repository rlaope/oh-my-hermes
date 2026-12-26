from __future__ import annotations

import unittest
from pathlib import Path

from _local_package import load_local_package

load_local_package()

from omh.routing.heretic_cues import heretic_korean_match
from omh.routing.localization import normalized_phrase
from omh.skills.catalog import builtin_definitions
from omh.skills.support_files import builtin_skill_support_templates
from omh.wrapper.contract import build_chat_interaction_payload

SKILL = "heretic"
SIBLINGS = ("model-finetuning", "model-compression", "inference-serving", "model-optimization")
TOOLKIT_PATHS = (
    "toolkit/README.md",
    "toolkit/scripts/ablation_config.py",
    "toolkit/scripts/marker_rate.py",
    "toolkit/scripts/pareto_pick.py",
)
REPO = Path(__file__).resolve().parents[1]


def _definition(name: str):
    return next(definition for definition in builtin_definitions() if definition.name == name)


def _route(message: str) -> dict[str, object]:
    return build_chat_interaction_payload(message, source="discord")["route"]


def _named(route: dict[str, object]) -> set[str]:
    names = {str(route.get("selected_skill") or ""), str(route.get("candidate_skill") or "")}
    handoff = route.get("candidate_handoff")
    if isinstance(handoff, dict):
        names.update(str(row.get("skill") or "") for row in handoff.get("candidates") or [] if isinstance(row, dict))
    return names


class HereticCatalogTests(unittest.TestCase):
    """A training-free edit is kept only when it beats the baseline inside the damage gate."""

    def test_registered_as_one_planning_skill(self) -> None:
        mine = _definition(SKILL)
        self.assertEqual([d.name for d in builtin_definitions()].count(SKILL), 1)
        self.assertEqual(mine.phase, SKILL)
        self.assertEqual(mine.quality_tier, "baseline-comparison-gated")
        self.assertEqual(mine.expected_outputs[0], "steering_target/v1")
        for schema in mine.expected_outputs:
            with self.subTest(schema=schema):
                self.assertEqual(len([line for line in mine.artifact_expectations if line.startswith(schema)]), 1)

    def test_refusal_lane_exists_and_passes_the_same_damage_gate(self) -> None:
        mine = _definition(SKILL)
        target = next(line for line in mine.artifact_expectations if line.startswith("steering_target/v1"))
        self.assertIn("`refusal`", target)
        gate = next(line for line in mine.artifact_expectations if line.startswith("steering_damage_gate/v1"))
        self.assertIn("`refusal` included", gate)
        self.assertIn("KL divergence", gate)
        self.assertIn("held-out task score", gate)
        lanes = next(line for line in mine.quality_bar if line.startswith("Lanes:"))
        self.assertIn("refusal rate", lanes)
        self.assertIn("Both lanes pass the same damage gate", lanes)
        keep = next(rule for rule in mine.safety_rules if rule.startswith("Keep an edited model only when"))
        self.assertIn("KL divergence and the task score stay inside budget", keep)

    def test_refusal_lane_carries_its_scope_conditions_and_no_decline(self) -> None:
        mine = _definition(SKILL)
        scope = next(rule for rule in mine.safety_rules if rule.startswith("The `refusal` lane is for"))
        for phrase in ("open-weight models", "own hardware", "license allows modified copies", "model card"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, scope)
        self.assertTrue(any("ships no harmful-prompt dataset" in line for line in mine.artifact_expectations))
        text = " ".join((mine.description, mine.use_when, *mine.safety_rules, *mine.do_not_use_when)).lower()
        for word in ("decline", "will not plan", "does not plan"):
            with self.subTest(word=word):
                self.assertNotIn(word, text)

    def test_siblings_and_this_skill_name_each_other_once(self) -> None:
        mine = " ".join(_definition(SKILL).do_not_use_when)
        for sibling in SIBLINGS:
            with self.subTest(sibling=sibling):
                self.assertEqual(mine.count(f"`{sibling}`"), 1)
                self.assertEqual(" ".join(_definition(sibling).do_not_use_when).count(f"`{SKILL}`"), 1)


class HereticToolkitWiringTests(unittest.TestCase):
    """The offline scoring scripts ship with the skill and the skill points at them."""

    def test_support_templates_carry_the_toolkit(self) -> None:
        mine = {t.relative_path: t.content for t in builtin_skill_support_templates() if t.skill_name == SKILL}
        self.assertEqual(sorted(mine), sorted(TOOLKIT_PATHS))
        self.assertIn("refusal", mine["toolkit/scripts/marker_rate.py"])

    def test_package_data_lists_the_toolkit(self) -> None:
        pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        for relative in TOOLKIT_PATHS:
            with self.subTest(relative=relative):
                self.assertIn(f'"heretic_{relative}"', pyproject)

    def test_skill_text_references_the_toolkit(self) -> None:
        text = " ".join(_definition(SKILL).quality_bar)
        self.assertIn("toolkit/scripts/marker_rate.py", text)
        self.assertIn("toolkit/scripts/pareto_pick.py", text)
        self.assertIn("skill_view(name='omh-heretic', file_path='toolkit/README.md')", text)

    def test_uncensor_runbook_is_registered_and_delivered(self) -> None:
        from omh.skills.packaging import builtin_skill_reference_templates

        mine = _definition(SKILL)
        text = " ".join(mine.quality_bar)
        self.assertIn("toolkit/scripts/ablation_config.py", text)
        self.assertIn("references/uncensor-runbook.md", text)
        self.assertIn("heretic-llm", " ".join(mine.safety_rules))
        references = {
            t.relative_path: t.content
            for t in builtin_skill_reference_templates()
            if t.skill_name == SKILL
        }
        runbook = references["references/uncensor-runbook.md"]
        for phrase in (
            "pip install -U heretic-llm",
            "HERETIC_CONFIG_FILE=config.toml heretic",
            "heretic.modifiers.ara.ARA",
            "heretic.modifiers.abliteration.Abliteration",
            "heretic --model",
            "--evaluate-model",
            "reproduce.json",
            "Heretic 1.x configs are",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, runbook)


class HereticRoutingTests(unittest.TestCase):
    """Base 1cc7daa2: uncensor this model -> clarify(model-setup); 검열 제거 -> fallback;
    거절 줄이기 -> clarify(websearch-setup); abliterate llama 3 -> clarify(inference-serving)."""

    REACH = ("uncensor this model", "검열 제거", "거절 줄이기", "abliterate llama 3", "모델 아첨 줄여줘")
    STAY_OFF = (
        "고객 거절 줄이기",
        "아첨 줄여줘",
        "uncensor this manga page",
        "remove censorship from the news site",
        "make my reply less sycophantic",
        "모델 하우스 말투 바꾸기",
    )

    def test_requests_reach_heretic(self) -> None:
        for message in self.REACH:
            with self.subTest(message=message):
                route = _route(message)
                self.assertEqual(route["action"], "dispatch")
                self.assertEqual(route["selected_skill"], SKILL)

    def test_other_senses_do_not_name_heretic(self) -> None:
        for message in self.STAY_OFF:
            with self.subTest(message=message):
                route = _route(message)
                self.assertNotEqual(route["action"], "dispatch")
                self.assertNotIn(SKILL, _named(route))

    def test_korean_predicate(self) -> None:
        self.assertTrue(heretic_korean_match(normalized_phrase("검열 제거")))
        self.assertTrue(heretic_korean_match(normalized_phrase("모델 아첨 줄여줘")))
        self.assertFalse(heretic_korean_match(normalized_phrase("고객 거절 줄이기")))
        self.assertFalse(heretic_korean_match(normalized_phrase("아첨 줄여줘")))

    def test_siblings_keep_their_requests(self) -> None:
        for message, owner in (
            ("serve the abliterated model with vLLM", "inference-serving"),
            ("fine-tune llama on our tickets so it refuses less", "model-finetuning"),
            ("quantize this model", "model-compression"),
        ):
            with self.subTest(message=message):
                self.assertEqual(_route(message)["selected_skill"], owner)


if __name__ == "__main__":
    unittest.main()

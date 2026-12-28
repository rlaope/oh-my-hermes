from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()

import _skill_contracts as contracts
import _skill_routes as routes

SKILL = "model-finetuning"
REFERENCE_PATH = "references/finetuning-method.md"


class ModelFinetuningCatalogTests(unittest.TestCase):
    """#1567: not training is an answer, and promotion needs the untuned baseline."""

    def test_the_decision_comes_first_and_not_training_is_an_outcome(self) -> None:
        mine = contracts.definition(SKILL)
        self.assertEqual(mine.expected_outputs[0], "finetune_decision/v1")
        contracts.assert_one_expectation_per_output(self, mine)
        decision = next(line for line in mine.artifact_expectations if line.startswith("finetune_decision/v1"))
        self.assertIn("`do_not_finetune`", decision)
        self.assertIn("before any training step", decision)
        self.assertTrue(mine.safety_rules[0].startswith("Decide whether to fine-tune before any training step"))

    def test_promotion_requires_the_untuned_baseline_on_the_same_eval(self) -> None:
        mine = contracts.definition(SKILL)
        self.assertTrue(mine.safety_rules[1].startswith("Never promote a checkpoint on a standalone score"))
        gate = next(line for line in mine.artifact_expectations if line.startswith("checkpoint_promotion_gate/v1"))
        self.assertIn("beats the untuned baseline", gate)
        comparison = next(line for line in mine.artifact_expectations if line.startswith("baseline_comparison/v1"))
        self.assertIn("same held-out eval on the untuned baseline and each candidate", comparison)

    def test_the_reference_names_a_data_shape_and_a_failure_mode_for_each_method(self) -> None:
        table = contracts.reference(SKILL, REFERENCE_PATH).split("## 2. Choose the method", 1)[1].split("## 3.", 1)[0]
        rows = [line for line in table.splitlines() if line.startswith("| ") and not line.startswith("| Method") and "---" not in line]
        self.assertEqual([row.split("|")[1].strip() for row in rows], ["SFT", "DPO", "RLVR"])
        for row in rows:
            with self.subTest(method=row.split("|")[1].strip()):
                self.assertTrue(all(cell.strip() for cell in row.strip("|").split("|")))
        ladder = contracts.reference(SKILL, REFERENCE_PATH).split("## 1. Decide", 1)[1].split("## 2.", 1)[0]
        self.assertIn("`do_not_finetune`", ladder)
        body = contracts.body(SKILL)
        self.assertIn(REFERENCE_PATH, body)

    def test_llm_app_dev_names_the_other_side(self) -> None:
        sibling = [text for text in contracts.definition("llm-app-dev").do_not_use_when if f"`{SKILL}`" in text]
        self.assertEqual(len(sibling), 1)
        mine = contracts.definition(SKILL).do_not_use_when
        for other in ("model-optimization", "inference-serving", "llm-app-dev", "workflow-learning"):
            with self.subTest(sibling=other):
                self.assertEqual(len([text for text in mine if f"`{other}`" in text]), 1)


class ModelFinetuningRoutingTests(unittest.TestCase):
    def test_the_issue_row_and_the_finetuning_asks_dispatch_here(self) -> None:
        routes.assert_dispatch(self, SKILL, (
            "sft vs dpo for our summarization model",
            "should we fine-tune a model or is prompting enough",
            "fine-tune llama on our support tickets with sft then dpo",
            "compare the tuned model against the untuned baseline before we promote the checkpoint",
            "should we use rlvr or dpo for the math model",
            "train a lora adapter on our internal docs",
        ))

    def test_the_same_words_elsewhere_stay_away(self) -> None:
        routes.assert_no_dispatch_or_candidate(self, SKILL, (
            "fine-tune the wording of this email",
            "we should fine tune our hiring process",
            "our dpo needs a report on the new privacy rules",
            "set up a lora gateway for the soil sensors",
            "my workout needs some fine-tuning",
            "the apartment is 900 sft with two bedrooms",
            "my model airplane needs a new adapter",
            "tune the guitar before the show",
        ))

    def test_learning_from_a_run_stays_on_workflow_learning(self) -> None:
        route = routes.discord_route("learn from this run so the model picks the right workflow next time")
        self.assertEqual(route["selected_skill"], "workflow-learning")

    def test_everyday_phrases_need_a_word_of_model_training(self) -> None:
        routes.assert_withdrawals(self, SKILL, (
            ("fine-tune the wording of this email", True),
            ("our dpo needs a report on the new privacy rules", True),
            ("set up a lora gateway for the soil sensors", True),
            ("is fine-tuning worth it for our classifier", False),
            ("sft vs dpo for our summarization model", False),
            ("train a lora adapter on our internal docs", False),
        ))


if __name__ == "__main__":
    unittest.main()

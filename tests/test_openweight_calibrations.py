"""Wave-4 open-weight calibration coverage: Nemotron-3, DeepSeek V4.1 Flash, MiMo V2.6 Flash.

Kept only what the isolated Nous Portal A/B measured as non-regressing (seed
104729, 6 evaluation templates, candidate text verified in the request dump):
- deepseek local-main block gains the answer-shape rule (ctrl 6/6, cand 6/6);
- mimo gets a local-main family block (ctrl 6/6, cand 6/6).
The nemotron answer-shape rule was not kept: nemotron-3-super stopped at 3/6
templates on budget, and nemotron-3-nano's candidate arm failed E-REFERENCES
with invalid_final_json, the very failure the rule targets.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TESTS = Path(__file__).resolve().parent
for _p in (_TESTS, _TESTS.parent / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _local_package import load_local_package  # noqa: E402

load_local_package()

from omh.plugin_bundle.omh import calibration  # noqa: E402
from omh.plugin_bundle.omh.main_calibration import (  # noqa: E402
    LOCAL_MAIN_EXECUTION_CALIBRATIONS,
    MAIN_CALIBRATION_SECTION_MAX_CHARS,
    main_calibration_section,
)

SHAPE_RULE = "top-level keys are the task's own field names"

TARGETS = {
    "nvidia/nemotron-3-super-120b-a12b": "nemotron",
    "nvidia/nemotron-3-nano-30b-a3b": "nemotron",
    "deepseek/deepseek-v4.1-flash": "deepseek",
    "xiaomi/mimo-v2.6-flash": "mimo",
}


class OpenWeightResolutionTests(unittest.TestCase):
    def test_target_models_resolve_to_their_families(self) -> None:
        for model, family in TARGETS.items():
            with self.subTest(model=model):
                self.assertEqual(calibration._calibration_family(model), family)

    def test_worker_blocks_are_unchanged_for_the_four_models(self) -> None:
        self.assertEqual(
            calibration.calibration_entry_for_model("deepseek/deepseek-v4.1-flash")[0], "deepseek-v4.1-flash"
        )
        for model in ("nvidia/nemotron-3-super-120b-a12b", "nvidia/nemotron-3-nano-30b-a3b", "xiaomi/mimo-v2.6-flash"):
            with self.subTest(model=model):
                self.assertEqual(calibration.calibration_entry_for_model(model)[0], "generic")
                self.assertEqual(calibration.calibration_entry_for_model(model, composition=True)[0], "generic")

    def test_mimo_is_a_local_main_block_only(self) -> None:
        self.assertNotIn("mimo", calibration.HIGH_EFFORT_CALIBRATIONS)
        self.assertNotIn("mimo", calibration.MODEL_HIGH_EFFORT_CALIBRATIONS)
        self.assertIn("mimo", LOCAL_MAIN_EXECUTION_CALIBRATIONS)

    def test_unrelated_models_do_not_match_new_families(self) -> None:
        for model in ("mimosa-7b", "llama3.1:8b", "gemma4:31b", "mystery-model-9", "acme/nemo-7b"):
            with self.subTest(model=model):
                self.assertNotIn(calibration._calibration_family(model), {"nemotron", "mimo"})


class OpenWeightLocalMainBlockTests(unittest.TestCase):
    def _local(self, model: str) -> str:
        return main_calibration_section({"platform": "cli", "model": model, "provider": "ollama"})

    def test_local_main_blocks_for_the_four_models(self) -> None:
        for model, family in TARGETS.items():
            with self.subTest(model=model):
                self.assertEqual(self._local(model), LOCAL_MAIN_EXECUTION_CALIBRATIONS[family])

    def test_measured_shape_rule_kept_for_deepseek_and_mimo_only(self) -> None:
        self.assertIn(SHAPE_RULE, self._local("deepseek/deepseek-v4.1-flash"))
        self.assertIn(SHAPE_RULE, self._local("xiaomi/mimo-v2.6-flash"))
        self.assertIn("never a bare list", self._local("xiaomi/mimo-v2.6-flash"))
        for model in ("nvidia/nemotron-3-super-120b-a12b", "nvidia/nemotron-3-nano-30b-a3b"):
            with self.subTest(model=model):
                self.assertNotIn(SHAPE_RULE, self._local(model))

    def test_blocks_fit_the_section_cap(self) -> None:
        for family in ("deepseek", "mimo"):
            with self.subTest(family=family):
                self.assertLessEqual(len(LOCAL_MAIN_EXECUTION_CALIBRATIONS[family]), MAIN_CALIBRATION_SECTION_MAX_CHARS)

    def test_children_and_cloud_sessions_are_unaffected(self) -> None:
        for model in ("nvidia/nemotron-3-nano-30b-a3b", "xiaomi/mimo-v2.6-flash", "deepseek/deepseek-v4.1-flash"):
            with self.subTest(model=model):
                self.assertEqual(
                    main_calibration_section({"platform": "subagent", "model": model, "provider": "ollama"}), ""
                )
        self.assertEqual(main_calibration_section({"platform": "cli", "model": "gpt-6.2-sol", "provider": "openai"}), "")


if __name__ == "__main__":
    unittest.main()

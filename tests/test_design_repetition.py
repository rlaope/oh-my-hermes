"""A recurring decision is a review prompt, even when labels are incomplete."""

from __future__ import annotations

import unittest

from _assertions import assert_contains, assert_fields
from _cli_harness import assert_cli_clean, assert_cli_clean_json, run_cli
from omh.catalogs.design_repetition import prepare_design_repetition


class DesignRepetitionTests(unittest.TestCase):
    def test_partial_repeats_count_each_choice_once_per_eligible_family(self):
        samples = (("ops", "rail"), ("ops", "rail"), ("ops", "stack"), ("catalog", "stack"),
                   ("editor", "rail"), ("poster", "bleed"))
        result = prepare_design_repetition("layout", samples)
        assert_fields(self, result, eligible_family_count=4, distinct_choice_count=3,
                      finding="repeated_choices", repeated_choices=[
                          {"choice": "rail", "family_count": 2, "families": ["editor", "ops"]},
                          {"choice": "stack", "family_count": 2, "families": ["catalog", "ops"]},
                      ])
        self.assertEqual(result, prepare_design_repetition("layout", tuple(reversed(samples[1:]))))

    def test_locked_reuse_and_missing_observations_stay_out_of_repeats(self):
        args = ["design", "repetition", "--axis", "layout", "--sample", "checkout", "centered",
                "--sample", "ops", "centered", "--locked", "brand", "centered",
                "--missing", "onboarding", "--missing", "onboarding"]
        result = assert_cli_clean_json(self, run_cli([*args, "--json"], output_json=False))
        assert_fields(self, result, schema_version="design_repetition/v1", status="prepared_not_observed",
                      axis="layout", eligible_family_count=2, locked_pairs_excluded=1,
                      missing_families=["onboarding"], repeated_choices=[
                          {"choice": "centered", "family_count": 2, "families": ["checkout", "ops"]},
                      ])
        text = assert_cli_clean(self, run_cli(args, output_json=False))
        assert_contains(self, text, "centered in 2 families (checkout, ops)", "Excluded locked pairs 1",
                        "Missing families onboarding", result["method"], result["evidence_boundary"])

    def test_no_shared_label_requires_at_least_two_eligible_families(self):
        for samples in ((), (("queue", "fast"),) * 3):
            result = prepare_design_repetition("pace", samples, locked=(("tutorial", "fast"),))
            assert_fields(self, result, finding="insufficient_families", repeated_choices=[])
        result = prepare_design_repetition("pace", (("queue", "fast"), ("tutorial", "slow")),
                                           locked=(("intro", "fast"),), missing=("tour",))
        assert_fields(self, result, finding="no_shared_choice", repeated_choices=[], missing_families=["tour"])
        text = assert_cli_clean(self, run_cli(["design", "repetition", "--axis", "pace",
                                                "--missing", "review"], output_json=False))
        assert_contains(self, text, "at least two independent brief families", "Missing families review")

    def test_ambiguous_or_invalid_labels_produce_no_partial_report(self):
        args = ["design", "repetition", "--axis", "type"]
        for flags in ([], ["--sample", "a", "b", "--locked", "a", "b"],
                      ["--sample", "a", "b", "--missing", "a"], ["--locked", "a", "b", "--missing", "a"],
                      ["--axis", "tempo", "--missing", "a"], ["--sample", "a", "raw brief"],
                      ["--missing", "a" * 65], ["--locked", "a", "b\n"]):
            with self.subTest(flags=flags):
                status, out, err = run_cli([*args, *flags], output_json=False)
                self.assertNotEqual(status, 0)
                self.assertEqual(out, "")
                self.assertNotIn("raw brief", err)
        with self.assertRaises(ValueError):
            prepare_design_repetition("type", (("a", "b"),) * 1001)

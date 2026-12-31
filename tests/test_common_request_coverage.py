from __future__ import annotations

from copy import deepcopy
import unittest
from unittest.mock import patch

import _load_local_omh  # noqa: F401

from omh.quality.common_request_coverage import (
    build_common_request_coverage_demo,
    common_request_coverage_errors,
    format_common_request_coverage_summary,
)
from omh.quality.popular_plugin_coverage import (
    POPULAR_PLUGIN_COVERAGE_SCHEMA_VERSION,
    build_popular_plugin_coverage_demo,
    popular_plugin_coverage_errors,
)
from omh.quality.reported_rate import reported_rate_shape_errors


def _demo_with(passing: int, total: int) -> dict[str, object]:
    """Build the real payload over a synthetic corpus of one family."""

    def evaluate(index: int, *, source: str) -> dict[str, object]:
        return {
            "id": f"synthetic-{index}",
            "family": "synthetic",
            "passed": index < passing,
            "issues": [] if index < passing else ["forced"],
            "observed": {"workflow": "none", "route_action": "fallback", "kind": "direct"},
        }

    module = "omh.quality.common_request_coverage"
    with (
        patch(f"{module}.COMMON_REQUEST_COVERAGE_CASES", tuple(range(total))),
        patch(f"{module}._evaluate_case", evaluate),
    ):
        return build_common_request_coverage_demo(source="discord")


class CommonRequestCoverageTests(unittest.TestCase):
    def test_coverage_text_agrees_with_the_target_verdict(self) -> None:
        for passing, total, result, family, error in (
            # Rounds to the target but misses it: the fraction and the miss show.
            (
                113, 119,
                "Result: 113/119 cases passing (just under 95.0%; target 95.0% missed)",
                "- synthetic: needs attention; 113/119 (just under 95.0%)",
                "coverage_below_target: 113/119 is just under 95.0",
            ),
            # Every other measured rate keeps its wording.
            (
                94, 99,
                "Result: 94/99 cases passing (94.9%; target 95.0% missed)",
                "- synthetic: needs attention; 94/99 (94.9%)",
                "coverage_below_target: 94.9 < 95.0",
            ),
            (
                0, 5,
                "Result: 0/5 cases passing (0.0%; target 95.0% missed)",
                "- synthetic: needs attention; 0/5 (0.0%)",
                "coverage_below_target: 0.0 < 95.0",
            ),
            (
                19, 20,
                "Result: 19/20 cases passing (95.0%; target 95.0% met)",
                "- synthetic: ok; 19/20 (95.0%)",
                None,
            ),
            (
                0, 0,
                "Result: 0/0 cases passing (unmeasured; target 95.0% not met)",
                None,
                "coverage_below_target: unmeasured (0/0 cases); target 95.0",
            ),
        ):
            with self.subTest(passing=passing, total=total):
                payload = _demo_with(passing, total)
                lines = format_common_request_coverage_summary(payload).splitlines()
                self.assertIn(result, lines)
                self.assertEqual([line for line in lines if line.startswith("- synthetic: ")], [family] if family else [])
                errors = common_request_coverage_errors(payload)
                self.assertEqual(
                    [item for item in errors if item.startswith("coverage_below_target")], [error] if error else []
                )
                rate = payload["summary"]["coverage_rate"]
                self.assertEqual(reported_rate_shape_errors(rate), ())
                self.assertEqual(rate["percent"], round(passing * 100 / total, 1) if total else None)

    def test_an_empty_family_row_reads_unmeasured(self) -> None:
        payload = _demo_with(0, 0)
        payload["families"] = [
            {"family": "empty", "case_count": 0, "passing_count": 0, "coverage_percent": None, "target_met": False}
        ]
        self.assertIn(
            "- empty: needs attention; 0/0 (unmeasured)", format_common_request_coverage_summary(payload).splitlines()
        )

    def test_common_request_coverage_includes_weighted_popular_plugin_families(self) -> None:
        payload = build_common_request_coverage_demo(source="discord")

        self.assertEqual(common_request_coverage_errors(payload), [])
        summary = payload["summary"]
        self.assertEqual(summary["case_count"], 92)
        self.assertEqual(summary["popular_plugin_family_count"], 10)
        self.assertEqual(summary["popular_plugin_covered_family_count"], 10)
        self.assertEqual(summary["popular_plugin_weighted_coverage_percent"], 100.0)
        self.assertEqual(summary["popular_plugin_target_percent"], 95.0)

        plugin_coverage = payload["popular_plugin_coverage"]
        self.assertEqual(plugin_coverage["schema_version"], POPULAR_PLUGIN_COVERAGE_SCHEMA_VERSION)
        self.assertEqual(plugin_coverage["summary"]["total_weight"], 100)
        self.assertEqual(plugin_coverage["summary"]["covered_weight"], 100)
        self.assertGreater(
            plugin_coverage["summary"]["case_reference_count"],
            plugin_coverage["summary"]["unique_case_count"],
        )
        self.assertEqual(
            plugin_coverage["summary"]["covered_unique_case_count"],
            plugin_coverage["summary"]["unique_case_count"],
        )
        self.assertIn("plugin telemetry", plugin_coverage["claim_boundary"])

        human = format_common_request_coverage_summary(payload)
        self.assertIn("Popular plugin families: 10/10 (100.0%; target 95.0%)", human)

    def test_popular_plugin_failures_are_reported_through_common_request_gate(self) -> None:
        payload = build_common_request_coverage_demo(source="discord")
        cases = deepcopy(payload["cases"])
        for case in cases:
            if case["id"] == "research":
                case["passed"] = False
                case["issues"] = ["forced test failure"]
                break

        broken_plugin_coverage = build_popular_plugin_coverage_demo(cases=cases)
        self.assertTrue(
            any(
                "web_search_and_sources" in error
                for error in popular_plugin_coverage_errors(broken_plugin_coverage)
            )
        )

        broken_payload = dict(payload)
        broken_payload["popular_plugin_coverage"] = broken_plugin_coverage

        errors = common_request_coverage_errors(broken_payload)
        self.assertTrue(any("popular_plugin_coverage:" in error for error in errors))


if __name__ == "__main__":
    unittest.main()

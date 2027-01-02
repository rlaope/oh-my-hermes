from __future__ import annotations

from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import fields
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import _load_local_omh  # noqa: F401

from omh.commands.release import _print_release_evidence_bundle_summary
from omh.maintenance.release import ReleaseQualityEvidence, _product_readiness_report_from_evidence
from omh.quality.common_request_coverage import (
    build_common_request_coverage_demo,
    common_request_coverage_errors,
    format_common_request_coverage_summary,
)
from omh.quality.hermes_ux_quality import build_hermes_ux_quality_demo, format_hermes_ux_quality_summary
from omh.quality.popular_plugin_coverage import (
    POPULAR_PLUGIN_COVERAGE_SCHEMA_VERSION,
    build_popular_plugin_coverage_demo,
    popular_plugin_coverage_errors,
)
from omh.quality.reported_rate import reported_rate_shape_errors
from omh.system.paths import OmhPaths


def _demo_with(passing: int, total: int, target: float = 95.0) -> dict[str, object]:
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
        patch(f"{module}.COMMON_REQUEST_TARGET_PERCENT", target),
    ):
        return build_common_request_coverage_demo(source="discord")


def _target_errors(errors: list[str]) -> list[str]:
    return [item for item in errors if item.startswith("coverage_below_target")]


# passing, total, target, met, coverage text, target text, error
TARGET_BOUNDARIES = (
    (113, 119, 94.96, False, "just under 94.96%", "94.96%", "113/119 is just under 94.96"),
    (113, 119, 95.0, False, "just under 95.0%", "95.0%", "113/119 is just under 95.0"),
    (113, 119, 95.04, False, "95.0%", "95.04%", "95.0 < 95.04"),
    (1233, 10000, 12.34, False, "12.3%", "12.34%", "12.3 < 12.34"),
    (1234, 10000, 12.34, True, "12.34%", "12.34%", None),  # exact, though 12.3 on display
    (1234, 10000, 12.33, True, "just over 12.33%", "12.33%", None),  # met, though 12.3 on display
    (19, 20, 95.0, True, "95.0%", "95.0%", None),
    (19, 20, 95, True, "95.0%", "95.0%", None),
    (92, 92, 95.0, True, "100.0%", "95.0%", None),
    (0, 5, 0.0, True, "0.0%", "0.0%", None),
    (1, 5, 0.0, True, "20.0%", "0.0%", None),
    (0, 0, 95.0, False, "unmeasured", "95.0%", "unmeasured (0/0 cases); target 95.0"),
    (0, 0, 0.0, False, "unmeasured", "0.0%", "unmeasured (0/0 cases); target 0.0"),
)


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

    def test_every_report_states_the_same_coverage_at_a_target_boundary(self) -> None:
        for passing, total, target, met, coverage, goal, error in TARGET_BOUNDARIES:
            with self.subTest(passing=passing, total=total, target=target), TemporaryDirectory() as tmp:
                payload = _demo_with(passing, total, target)
                self.assertIs(payload["summary"]["target_met"], met)
                errors = [f"coverage_below_target: {error}"] if error else []
                self.assertEqual(_target_errors(common_request_coverage_errors(payload)), errors)

                lines = format_common_request_coverage_summary(payload).splitlines()
                status = "met" if met else "missed" if total else "not met"
                self.assertIn(f"Result: {passing}/{total} cases passing ({coverage}; target {goal} {status})", lines)
                if total:
                    family = "ok" if met else "needs attention"
                    self.assertIn(f"- synthetic: {family}; {passing}/{total} ({coverage})", lines)

                # The other reports stay empty; only the coverage gate is under test.
                evidence = {field.name: {} for field in fields(ReleaseQualityEvidence)}
                evidence["documentation_claims"] = {"ok": True, "claims": [], "selection": [], "claim_boundary": ""}
                ux = build_hermes_ux_quality_demo(
                    grounded_score={}, chat_card_coverage={}, route_hint_alignment={}, context_brief_coverage={},
                    routing_precision={}, native_competition={}, localized_chat_copy={}, router_fast_path={},
                    common_request_coverage=payload,
                )
                self.assertIn(
                    f"common requests {passing}/{total} ({coverage})", format_hermes_ux_quality_summary(ux)
                )
                product = _product_readiness_report_from_evidence(
                    release_version="1.0.1",
                    omh_command="omh",
                    evidence=ReleaseQualityEvidence(
                        **{**evidence, "common_request_coverage": payload, "hermes_ux": ux}
                    ),
                    paths=OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes"),
                )
                for report in (ux, product):
                    (gate,) = [row for row in report["gates"] if row["id"] == "common_request_coverage"]
                    self.assertTrue(
                        gate["summary"].startswith(
                            f"{passing}/{total} common request cases; coverage {coverage}; target {goal}; generic ack 0"
                        ),
                        gate["summary"],
                    )
                    self.assertEqual(_target_errors(gate["errors"]), errors)

                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    _print_release_evidence_bundle_summary(
                        {
                            "summary": {
                                "common_request_coverage_passing": passing,
                                "common_request_coverage_total": total,
                                "common_request_coverage_percent": payload["summary"]["coverage_percent"],
                                "common_request_coverage_target": payload["target_percent"],
                            }
                        }
                    )
                self.assertIn(
                    f"Common request coverage: {passing}/{total} ({coverage}; target {goal}; ", stdout.getvalue()
                )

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

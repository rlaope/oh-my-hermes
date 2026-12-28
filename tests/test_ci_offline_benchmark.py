"""CI integration contract for the offline live-model framework benchmark."""

from __future__ import annotations

from pathlib import Path
import statistics
import sys
import unittest

import _load_local_omh  # noqa: F401

from tools.test_sharding.plan import (  # noqa: E402
    PlanningInputs,
    build_plan,
    load_quarantine,
    load_timings,
)
from tools.test_sharding.static_inventory import discover_inventory  # noqa: E402
import test_live_model_benchmark_framework as wrapper  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
WRAPPER_PREFIX = "test_live_model_benchmark_framework."


class CiOfflineBenchmarkTests(unittest.TestCase):
    def test_wrapper_loader_isolated_from_preloaded_standard_statistics(self) -> None:
        sys.modules.pop(wrapper.UPSTREAM_MODULE_NAME, None)
        loaded = wrapper._load_upstream()

        self.assertTrue(hasattr(loaded, "OmhBenchmarkFrameworkTests"))
        self.assertTrue(hasattr(loaded, "OmhTargetedManifestAnalysisTests"))
        self.assertIs(sys.modules["statistics"], statistics)

    def test_static_ci_plan_assigns_every_wrapper_test_exactly_once(self) -> None:
        inventory = discover_inventory(ROOT / "tests")
        plan = build_plan(
            PlanningInputs(
                inventory,
                load_timings(ROOT / "tools/test_sharding/timings.json"),
                load_quarantine(ROOT / "tools/test_sharding/quarantine.json"),
            ),
            2,
        )
        assigned = [
            test_id
            for shard in plan.shards
            for test_id in shard
            if test_id.startswith(WRAPPER_PREFIX)
        ]
        assigned.extend(
            test_id
            for test_id in plan.quarantine
            if test_id.startswith(WRAPPER_PREFIX)
        )

        # Compare static scheduling with the actual unittest inventory so
        # adding a delegator cannot hide a missing or duplicated test ID.
        expected = [
            test.id()
            for suite in unittest.defaultTestLoader.loadTestsFromModule(wrapper)
            for test in suite
        ]
        self.assertTrue(expected)
        self.assertCountEqual(assigned, expected)
        self.assertTrue(
            all("benchmarks/live-model-tools" not in test_id for test_id in inventory)
        )

    def test_every_main_suite_lane_consumes_the_shared_exact_once_plan(self) -> None:
        workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

        self.assertIn("fromJSON('[\"3.11\"]') || fromJSON('[\"3.11\", \"3.13\"]')", workflow)
        self.assertIn("--lane windows-3.12 --shard", workflow)
        planner = workflow.split("  plan:", 1)[1].split("  test:", 1)[0]
        self.assertNotIn("pip install", planner)
        self.assertEqual(workflow.count("python tools/test_sharding/plan.py"), 1)
        self.assertIn("python tools/test_sharding/plan.py --shards 3 --shard0-offset 25", planner)
        self.assertIn("--out shard-plan/plan.json --workers 4", planner)
        self.assertIn("--primary-durations timings-history/linux.json", planner)
        self.assertIn("--primary-timings-out timings-history/linux.json", workflow)
        self.assertIn("--timings-out timings-history/timings.json", workflow)
        # Each lane runs its shard list and, in its last shard's job, the
        # serial quarantine -- both from the plan that lane was given.
        self.assertEqual(
            workflow.count("python tools/test_sharding/run.py --plan shard-plan/plan.json"),
            2,
        )
        self.assertIn("--lane linux-${{ matrix.python-version }} --quarantine", workflow)
        # The Windows lane runs its own 6-shard plan over the same inventory,
        # and the aggregate reconciles that lane against it.
        self.assertIn('if [ "$GITHUB_EVENT_NAME" = "pull_request" ]; then', planner)
        self.assertIn('git diff --name-only "origin/$GITHUB_BASE_REF...HEAD" > changed-paths.txt', planner)
        self.assertIn("set -- --changed-paths changed-paths.txt", planner)
        self.assertIn('--additional-plan 6 90 shard-plan/plan-windows.json "$@"', planner)
        self.assertEqual(
            workflow.count("python tools/test_sharding/run.py --plan shard-plan/plan-windows.json"),
            2,
        )
        self.assertIn("--lane windows-3.12 --quarantine", workflow)
        self.assertIn("--lane-plan windows-3.12=shard-plan/plan-windows.json", workflow)
        self.assertIn("needs: [test, test-windows]", workflow)
        self.assertNotIn("test-quarantine", workflow)

if __name__ == "__main__":
    unittest.main()

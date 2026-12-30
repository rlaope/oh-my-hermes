"""Failure containment for the paired-run local worktree adapter."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _paired_run_local_support import git

load_local_package()

from omh.coding.paired_run_dispatch import (  # noqa: E402
    ApprovalState,
    ArmDispatchTarget,
    CostTimeBound,
    DispatchBudgets,
    NamedConcurrencyBudget,
    PairedRunDispatchConfig,
    SharedResourceMode,
    plan_paired_run_dispatch,
)
from omh.coding.paired_run_execution_model import (  # noqa: E402
    ExecutionState,
    PairedRunExecutionOutcome,
)
from omh.coding.paired_run_local_models import PairedRunLocalRunnerConfig  # noqa: E402
from omh.coding import paired_run_local_worktrees  # noqa: E402
from omh.coding.paired_run_local_worktrees import execute_local_paired_plan  # noqa: E402
from omh.quality.paired_run_decision import build_paired_run_decision  # noqa: E402
from omh.quality.paired_run_model import (  # noqa: E402
    ArmRole,
    ArmSpec,
    BehaviorVerdict,
    InfrastructureStatus,
    PairedRunRequest,
    RunResultInput,
    TaskSpec,
)
from omh.system.paths import OmhPaths  # noqa: E402


def _decision(revision: str):
    task = TaskSpec("task-a", "criteria-a", "a" * 64)
    return build_paired_run_decision(
        PairedRunRequest(
            "decision-timeout",
            None,
            ArmSpec("baseline", "hermes", "model-a", ()),
            ArmSpec("variant", "hermes", "model-b", ()),
            (task,),
            2,
            30,
            revision,
            "2026-09-04T00:00:00Z",
            tuple(
                RunResultInput(
                    task.task_id,
                    arm,
                    InfrastructureStatus.NOT_OBSERVED,
                    BehaviorVerdict.NOT_OBSERVED,
                    None,
                )
                for arm in ArmRole
            ),
        )
    )


def _plan(decision, concurrency: int = 1):
    one = CostTimeBound(1, 1)
    targets = tuple(
        ArmDispatchTarget(arm, "hermes", "local", model, one, one)
        for arm, model in (
            (ArmRole.BASELINE, "model-a"),
            (ArmRole.VARIANT, "model-b"),
        )
    )
    return plan_paired_run_dispatch(
        decision.to_json(),
        PairedRunDispatchConfig(
            ApprovalState.APPROVED,
            False,
            SharedResourceMode.SERIALIZE,
            DispatchBudgets(
                concurrency,
                (NamedConcurrencyBudget("hermes", concurrency),),
                (NamedConcurrencyBudget("local", concurrency),),
                CostTimeBound(2, 2),
                CostTimeBound(2, 2),
            ),
            targets,
        ),
    )


class PairedRunLocalFailureTests(unittest.TestCase):
    def test_git_timeout_becomes_crashed_with_verified_partial_cleanup(self) -> None:
        with TemporaryDirectory(prefix="omh-paired-timeout-") as raw:
            root = Path(raw)
            repo = root / "repo"
            repo.mkdir()
            revision = "a" * 40
            decision = _decision(revision)
            plan = _plan(decision)
            paths = OmhPaths(root / ".omh", root / ".hermes")

            def time_out(_repo: Path, path: Path, _revision: str) -> int:
                path.mkdir()
                raise subprocess.TimeoutExpired(["git", "worktree", "add"], 1)

            def remove(_repo: Path, path: Path) -> int:
                path.rmdir()
                return 0

            with (
                patch(
                    "omh.coding.paired_run_local_worktrees._add_worktree",
                    side_effect=time_out,
                ),
                patch(
                    "omh.coding.paired_run_local_worktrees._remove_worktree",
                    side_effect=remove,
                ),
            ):
                report = execute_local_paired_plan(
                    plan,
                    decision,
                    {"task-a": "content"},
                    PairedRunLocalRunnerConfig(paths, repo, "provider"),
                )

            self.assertEqual(
                {item.state.value for item in report.receipts},
                {"crashed"},
            )
            self.assertTrue(
                all(item.cleanup_succeeded for item in report.receipts)
            )
            self.assertFalse(any(root.glob("repo-paired-run-*")))

    def test_concurrent_invocations_reserve_distinct_owned_worktree_parents(
        self,
    ) -> None:
        with TemporaryDirectory(prefix="omh-paired-ownership-") as raw:
            root = Path(raw)
            repo = root / "repo"
            repo.mkdir()
            revision = "a" * 40
            decision = _decision(revision)
            plan = _plan(decision)
            paths = OmhPaths(root / ".omh", root / ".hermes")
            barrier = Barrier(2)
            observed: list[Path] = []
            observed_lock = Lock()

            def fail_after_both_reserved(
                _repo: Path,
                path: Path,
                _revision: str,
            ) -> int:
                with observed_lock:
                    observed.append(path)
                barrier.wait(timeout=2)
                return 1

            with (
                patch(
                    "omh.coding.paired_run_local_worktrees._add_worktree",
                    side_effect=fail_after_both_reserved,
                ),
                patch(
                    "omh.coding.paired_run_local_worktrees._remove_worktree",
                    return_value=0,
                ),
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                runs = [
                    pool.submit(
                        execute_local_paired_plan,
                        plan,
                        decision,
                        {"task-a": "content"},
                        PairedRunLocalRunnerConfig(paths, repo, "provider"),
                    )
                    for _index in range(2)
                ]
                for run in runs:
                    run.result(timeout=5)

            parents = {path.parent for path in observed}
            self.assertEqual(len(observed), 4)
            self.assertEqual(len(parents), 2)
            self.assertTrue(
                all(
                    sum(path.parent == parent for path in observed) == 2
                    for parent in parents
                )
            )

    def test_worktree_git_calls_never_overlap_while_cells_run_together(self) -> None:
        # `git worktree add` and `remove` read every sibling's record under
        # .git/worktrees, and exit 128 on one that is half written or half removed.
        real_git = paired_run_local_worktrees.signal_safe_unit_runner
        guard = Lock()
        second_call = Event()
        running: list[str] = []
        overlaps: list[tuple[str, ...]] = []
        calls: list[str] = []
        cells_together = Barrier(2)

        def watched_git(argv, **options):
            with guard:
                calls.append(argv[2])
                running.append(argv[2])
                if len(running) > 1:
                    overlaps.append(tuple(running))
                    second_call.set()
            try:
                # Hold the call open, so an unserialized sibling always meets it.
                second_call.wait(timeout=0.3)
                return real_git(argv, **options)
            finally:
                with guard:
                    running.remove(argv[2])

        def cell_run(*_args):
            cells_together.wait(timeout=20)
            return PairedRunExecutionOutcome(ExecutionState.FAILED, None)

        with TemporaryDirectory(prefix="omh-paired-overlap-") as raw:
            root = Path(raw)
            repo = root / "repo"
            repo.mkdir()
            git(repo, "init", "-q")
            git(repo, "-c", "user.name=tests", "-c", "user.email=tests@example.test",
                "commit", "-q", "--allow-empty", "-m", "seed")
            decision = _decision(git(repo, "rev-parse", "HEAD"))
            with (
                patch.object(paired_run_local_worktrees, "signal_safe_unit_runner", watched_git),
                patch.object(paired_run_local_worktrees, "run_hermes_paired_cell", cell_run),
            ):
                report = execute_local_paired_plan(
                    _plan(decision, concurrency=2),
                    decision,
                    {"task-a": "content"},
                    PairedRunLocalRunnerConfig(
                        OmhPaths(root / ".omh", root / ".hermes"), repo, "provider"
                    ),
                )

        self.assertEqual(sorted(calls), ["add", "add", "remove", "remove"])
        self.assertEqual(overlaps, [])
        # Both cells passed the barrier: only the git calls take turns.
        self.assertEqual(
            [(item.state.value, item.crash_reason) for item in report.receipts],
            [("failed", None)] * 2,
        )


if __name__ == "__main__":
    unittest.main()

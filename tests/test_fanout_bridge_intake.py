"""Regression boundaries for executor runtime state and fanout intake."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.coding.fanout_dispatch import (  # noqa: E402
    _observed_clean_producer_head,
    _verification_worktree_revision,
    dispatch_fanout,
    fanout_child_environment,
)
from omh.coding.fanout_environment import resolve_child_environment  # noqa: E402
from omh.coding.fanout import build_fanout_contract  # noqa: E402
from omh.coding.fanout_artifacts import write_fanout_contract  # noqa: E402
from omh.coding.user_executors import load_user_executors  # noqa: E402
from omh.system.paths import OmhPaths  # noqa: E402
from _fanout_interrupt_flag import InterruptFlagIsolatedTestCase  # noqa: E402
from _verification_python import verification_python, verification_python_path  # noqa: E402
from test_fanout_dispatch import (  # noqa: E402
    _agent_runner, _git, _make_repo, _prompted_sidecar, _ready, _unit_result_payload,
)


class ProducerRuntimeStateTests(unittest.TestCase):
    def test_untracked_executor_runtime_state_does_not_hide_committed_head(self):
        with TemporaryDirectory() as tmp:
            repo, sha = _make_repo(Path(tmp))
            for root in (".omx", ".omc"):
                (repo / root / "state").mkdir(parents=True)
                (repo / root / "state" / "run.json").write_text("{}", encoding="utf-8")
                # Git quotes non-ASCII paths; the closed root still applies.
                (repo / root / "state" / "café.json").write_text("{}", encoding="utf-8")
            self.assertEqual(_observed_clean_producer_head(subprocess.run, repo), sha)
            # A check may read runtime state: it must not reuse a HEAD-only key.
            self.assertIsNone(_verification_worktree_revision(subprocess.run, repo))

    def test_untracked_product_files_and_root_prefixes_still_refuse_intake(self):
        for filename in (
            "output.txt", ".omxfoo/state.json", ".omc-other/state.json", ".omx", ".omc",
            "__pycache__/stray.py", "__pycache__/notes.txt", "__pycache__",
            "__pycache__foo/lib.cpython-312.pyc", "__pycache__/nested/lib.cpython-312.pyc",
        ):
            with self.subTest(filename=filename), TemporaryDirectory() as tmp:
                repo, _ = _make_repo(Path(tmp))
                target = repo / filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("uncommitted", encoding="utf-8")
                self.assertIsNone(_observed_clean_producer_head(subprocess.run, repo))

    def test_tracked_runtime_state_changes_still_refuse_intake(self):
        for root, leaf, renamed in (
            (".omx", "tracked.json", "renamed.json"),
            (".omc", "tracked.json", "renamed.json"),
            ("__pycache__", "tracked.cpython-312.pyc", "renamed.cpython-312.pyc"),
        ):
            for change in ("modified", "staged", "deleted", "renamed"):
                with self.subTest(root=root, change=change), TemporaryDirectory() as tmp:
                    repo, _ = _make_repo(Path(tmp))
                    target = repo / root / leaf
                    target.parent.mkdir()
                    target.write_text("base", encoding="utf-8")
                    _git(repo, "add", root)
                    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "track state")
                    if change == "deleted":
                        target.unlink()
                    elif change == "renamed":
                        _git(repo, "mv", str(target.relative_to(repo)), f"{root}/{renamed}")
                    else:
                        target.write_text("changed", encoding="utf-8")
                        if change == "staged":
                            _git(repo, "add", root)
                    self.assertIsNone(_observed_clean_producer_head(subprocess.run, repo))

    def test_untracked_python_bytecode_caches_do_not_hide_committed_head(self):
        with TemporaryDirectory() as tmp:
            repo, sha = _make_repo(Path(tmp))
            for rel in ("__pycache__/lib.cpython-312.pyc", "pkg/sub/__pycache__/mod.cpython-312.pyo",
                        "__pycache__/café.cpython-312.pyc"):
                target = repo / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"\x00\x01bytecode")
            self.assertEqual(_observed_clean_producer_head(subprocess.run, repo), sha)
            # Verification reuse still requires an exactly clean tree for HEAD^{tree}.
            self.assertIsNone(_verification_worktree_revision(subprocess.run, repo))

    def test_fanout_child_environment_defaults_pythondontwritebytecode_unless_denied(self):
        for purpose in ("owner", "verification"):
            decision = fanout_child_environment({"PATH": "/usr/bin"}, depth=0, fanout_id="f",
                                                unit_id="u", owner="codex", purpose=purpose)
            self.assertEqual(decision.environment.get("PYTHONDONTWRITEBYTECODE"), "1")
            self.assertIn("PYTHONDONTWRITEBYTECODE", decision.receipt["passed"])
            re_resolved = resolve_child_environment(decision.environment, owner="", purpose="verification")
            self.assertEqual(re_resolved.environment.get("PYTHONDONTWRITEBYTECODE"), "1")
        denied = fanout_child_environment({"PATH": "/usr/bin"}, depth=0, fanout_id="f", unit_id="u",
                                          owner="codex", declaration={"denied_names": ["PYTHONDONTWRITEBYTECODE"]})
        self.assertNotIn("PYTHONDONTWRITEBYTECODE", denied.environment)
        explicit = fanout_child_environment({"PATH": "/usr/bin", "PYTHONDONTWRITEBYTECODE": "0"},
                                            depth=0, fanout_id="f", unit_id="u", owner="codex")
        self.assertEqual(explicit.environment.get("PYTHONDONTWRITEBYTECODE"), "0")


class BridgeDispatchTests(InterruptFlagIsolatedTestCase):
    def _setup(self, tmp, owner="claude-code"):
        root = Path(tmp)
        paths = OmhPaths(omh_home=root / ".omh", hermes_home=root / ".hermes")
        repo, sha = _make_repo(root)
        goal = "Exercise the executor intake bridge"
        contract = write_fanout_contract(paths, build_fanout_contract(goal, [
            {"unit_id": "bridge", "owner": owner, "file_scope": ["result.txt"]},
        ]))
        return paths, repo, sha, goal, contract

    def test_claude_template_gets_only_its_own_intake_directory(self):
        for owner in ("claude-code", "codex"):
            with self.subTest(owner=owner), TemporaryDirectory() as tmp:
                paths, repo, sha, goal, contract = self._setup(tmp, owner)
                runner = _agent_runner()
                dispatch_fanout(paths, contract, goal_text=goal, repo_root=repo,
                                base_sha=sha, readiness=_ready, runner=runner)
                argv = runner.spawned[0]
                if owner == "claude-code":
                    self.assertIn("--add-dir", argv)
                    self.assertEqual(argv[argv.index("--add-dir") + 1], str(_prompted_sidecar(argv).parent))
                else:
                    self.assertNotIn("--add-dir", argv)

    def test_workspace_only_stale_readiness_is_reobserved_once(self):
        for owner in ("codex", "claude-code"):
            for dry_run in (False, True):
                with self.subTest(owner=owner, dry_run=dry_run), TemporaryDirectory() as tmp:
                    paths, repo, sha, goal, contract = self._setup(tmp, owner)
                    calls = []
                    def readiness(paths_, owner_, **kwargs):
                        calls.append((owner_, kwargs))
                        if kwargs.get("force"):
                            return {"status": "ready"}
                        return {"status": "stale", "pre_handoff_readiness": {"changed_axes": ["workspace"]}}
                    runner = _agent_runner()
                    result = dispatch_fanout(paths, contract, goal_text=goal, repo_root=repo,
                        base_sha=sha, readiness=readiness, runner=runner, dry_run=dry_run)["units"][0]
                    self.assertEqual(result["status"], "dry_run_planned" if dry_run else "completed")
                    self.assertEqual(calls, [(owner, {}), (owner, {"force": True})])
                    self.assertEqual(result["readiness_reobserved"], "workspace")

    def test_workspace_reobservation_that_is_not_ready_keeps_repair_card(self):
        with TemporaryDirectory() as tmp:
            paths, repo, sha, goal, contract = self._setup(tmp)
            card = {"changed_axes": ["permission"], "status": "prepared_not_observed"}
            readiness = mock.Mock(side_effect=[
                {"status": "stale", "pre_handoff_readiness": {"changed_axes": ["workspace"]}},
                {"status": "stale", "repair_card": card},
            ])
            runner = _agent_runner()
            result = dispatch_fanout(paths, contract, goal_text=goal, repo_root=repo,
                base_sha=sha, readiness=readiness, runner=runner)["units"][0]
            self.assertEqual(result["status"], "executor_not_ready")
            self.assertEqual(result["repair_card"], card)
            self.assertEqual(result["readiness_reobserved"], "workspace")
            self.assertEqual(readiness.call_count, 2)
            self.assertEqual(runner.spawned, [])

    def test_other_stale_axes_expired_and_unbound_readiness_are_not_reobserved(self):
        for status, axes in (
            ("stale", ["tool"]), ("stale", ["permission"]), ("stale", ["profile"]),
            ("stale", ["workspace", "tool"]), ("stale", []),
            ("expired", ["workspace"]), ("unbound", ["workspace"]),
            ("stale", None),
        ):
            with self.subTest(status=status, axes=axes), TemporaryDirectory() as tmp:
                paths, repo, sha, goal, contract = self._setup(tmp)
                card = {"changed_axes": axes, "status": "prepared_not_observed"}
                probe = {"status": status, "repair_card": card}
                if axes is not None:
                    probe["pre_handoff_readiness"] = {"changed_axes": axes}
                readiness = mock.Mock(return_value=probe)
                runner = _agent_runner()
                result = dispatch_fanout(paths, contract, goal_text=goal, repo_root=repo,
                    base_sha=sha, readiness=readiness, runner=runner)["units"][0]
                self.assertEqual(result["status"], "executor_not_ready")
                self.assertEqual(result["repair_card"], card)
                self.assertNotIn("readiness_reobserved", result)
                self.assertEqual(readiness.call_count, 1)
                self.assertEqual(runner.spawned, [])

    def test_patched_fixture_argv_is_not_given_claude_flags(self):
        with TemporaryDirectory() as tmp:
            paths, repo, sha, goal, contract = self._setup(tmp)
            runner = _agent_runner()
            fixture = ["python", "fixture.py", "keep-exact-arguments"]
            with mock.patch("omh.coding.fanout_dispatch.build_dispatch_argv", return_value=fixture):
                dispatch_fanout(paths, contract, goal_text=goal, repo_root=repo,
                                base_sha=sha, readiness=_ready, runner=runner)
            self.assertEqual(runner.spawned, [fixture])


class ExternalWorktreeCleanlinessTests(InterruptFlagIsolatedTestCase):
    """End-to-end worktree cleanliness regressions for external coding executors (#3287)."""

    def _run_external_unit(self, tmp: str, *, mode: str) -> tuple[dict[str, object], str, list[dict[str, str]]]:
        root = Path(tmp)
        routing = root / ".omh" / "routing"
        routing.mkdir(parents=True)
        (routing / "executors.toml").write_text(
            'schema_version = 1\n[executors.devin-fake]\n'
            'argv = ["devin-fake", "run", "--", "{prompt}"]\nversion = ["devin-fake", "--version"]\n',
            encoding="utf-8",
        )
        binaries = root / "bin"
        binaries.mkdir()
        (binaries / "devin-fake").write_text("#!/bin/sh\necho devin-fake 1.0\n", encoding="utf-8")
        (binaries / "devin-fake").chmod(0o755)
        paths = OmhPaths(omh_home=root / ".omh", hermes_home=root / ".hermes")
        repo, _ = _make_repo(root)
        (repo / "lib.py").write_text("def add(a, b): return a - b\n", encoding="utf-8")
        (repo / "test_lib.py").write_text("from lib import add\nassert add(2, 3) == 5\n", encoding="utf-8")
        _git(repo, "add", "lib.py", "test_lib.py")
        _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
        def rev(path: Path) -> str:
            return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(path), capture_output=True, text=True, check=True).stdout.strip()
        base_sha, py, goal = rev(repo), verification_python(), "Fix add() in lib.py so test_lib.py passes"
        contract = write_fanout_contract(paths, build_fanout_contract(goal, [{
            "unit_id": "fix-add", "owner": "devin-fake", "file_scope": ["lib.py"],
            "verification_commands": [f"{py} test_lib.py"],
        }], registry=load_user_executors(paths.omh_home)))
        seen_envs, committed_head = [], [""]

        def runner(argv, **kwargs):
            if argv[0] == "git":
                return subprocess.run(argv, **kwargs)
            seen_envs.append(dict(kwargs.get("env") or {}))
            if argv[0] == py:
                return subprocess.run(argv, **kwargs)
            worktree = Path(kwargs["cwd"])
            if mode == "no_commit":
                return subprocess.CompletedProcess(argv, 0, stdout="all done\n", stderr="")
            (worktree / "lib.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
            _git(worktree, "add", "--", "lib.py")
            _git(worktree, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "fix add")
            head = committed_head[0] = rev(worktree)
            if mode == "pycache":
                (worktree / "__pycache__").mkdir(exist_ok=True)
                (worktree / "__pycache__" / "lib.cpython-312.pyc").write_bytes(b"\x00pyc")
            elif mode == "untracked_source":
                (worktree / "scratch_helper.py").write_text("x = 1\n", encoding="utf-8")
            elif mode == "many_untracked":
                for idx in range(7):
                    (worktree / f"extra_{idx}.py").write_text(f"v = {idx}\n", encoding="utf-8")
            elif mode == "dirty_tracked":
                (worktree / "lib.py").write_text("def add(a, b): return a + b + 0\n", encoding="utf-8")
            sidecar = _prompted_sidecar(argv)
            sidecar.parent.mkdir(parents=True, exist_ok=True)
            sidecar.write_text(json.dumps(_unit_result_payload(contract, base_sha, unit_id="fix-add", head_sha=head)), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, stdout="done\n", stderr="")

        env = {**os.environ, "PATH": os.pathsep.join(
            p for p in (str(binaries), verification_python_path(), os.environ.get("PATH", "")) if p
        )}
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        with mock.patch.dict(os.environ, env, clear=True):
            summary = dispatch_fanout(paths, contract, goal_text=goal, repo_root=repo, base_sha=base_sha,
                                      readiness=_ready, runner=runner, run_verification=True,
                                      allow_unconfined=True, env=env)
        return summary["units"][0], committed_head[0], seen_envs

    @unittest.skipUnless(os.name == "posix", "external executor lane is POSIX only")
    def test_unit_with_untracked_pycache_completes_and_is_integration_ready(self):
        with TemporaryDirectory() as tmp:
            unit, _head, seen_envs = self._run_external_unit(tmp, mode="pycache")
        self.assertEqual((unit["status"], unit["unit_state"]), ("completed", "verified"), unit)
        self.assertTrue(unit["process_succeeded"] and unit["result_schema_valid"]
                        and unit["unit_verification_observed"] and unit["integration_ready"], unit)
        self.assertGreaterEqual(len(seen_envs), 2)
        self.assertTrue(all(env.get("PYTHONDONTWRITEBYTECODE") == "1" for env in seen_envs))

    @unittest.skipUnless(os.name == "posix", "external executor lane is POSIX only")
    def test_unit_with_commit_and_dirty_worktree_names_offending_paths(self):
        cases = (
            ("untracked_source", "worktree has untracked paths: scratch_helper.py", "scratch_helper.py"),
            ("many_untracked", "extra_0.py, extra_1.py, extra_2.py, extra_3.py, extra_4.py (+2 more)", ""),
            ("dirty_tracked", "worktree has uncommitted changes: lib.py", "lib.py"),
        )
        for mode, expected_reason, expected_err in cases:
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                unit, head, _ = self._run_external_unit(tmp, mode=mode)
                self.assertEqual(unit["status"], "failed", unit)
                self.assertFalse(unit["process_succeeded"] or unit["integration_ready"], unit)
                self.assertIn(head[:12], unit["reason"])
                self.assertIn(expected_reason, unit["reason"])
                self.assertNotIn("no clean descendant commit", unit["reason"])
                if expected_err:
                    self.assertIn(expected_err, unit.get("unit_result_error", ""))
                if mode == "many_untracked":
                    self.assertNotIn("extra_5.py", unit["reason"])

    @unittest.skipUnless(os.name == "posix", "external executor lane is POSIX only")
    def test_unit_without_any_commit_keeps_existing_no_clean_descendant_reason(self):
        with TemporaryDirectory() as tmp:
            unit, _head, _ = self._run_external_unit(tmp, mode="no_commit")
        self.assertEqual((unit["status"], unit["reason"]), ("failed",
            "the executor exited 0 but left no clean descendant commit in the unit worktree; "
            "its stdout is not evidence of an edit"))


if __name__ == "__main__":
    unittest.main()

"""Contract tests for revision-bound release evidence (issue #1280).

The release evidence bundle must bind the evidence it aggregates to the exact
source revision it was generated from: schema `omh_release_evidence_bundle/v2`
with a `source_identity` block, a deterministic input manifest, and a pure
verifier that re-computes and compares without ever writing or regenerating.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from _fixture_files import tree_bytes
from _test_temp_root import temporary_omh_workspace, temporary_path, temporary_profile_paths, temporary_root
from _cli_harness import assert_cli_ok, cli_homes, run_cli

from _release_identity_fixture import COMMIT, OTHER_COMMIT, OTHER_TREE, TREE, fake_git_runner
from omh.maintenance.release import release_evidence_bundle
from omh.maintenance.release_identity import (
    VERIFY_VERDICTS,
    build_input_manifest,
    probe_source_identity,
    verify_release_evidence_bundle,
)
from omh.paths import OmhPaths
from omh.plugin_bundle.omh import runtime_paths


def recorded_bundle(paths: OmhPaths, *, commit: str = COMMIT, tree: str = TREE, artifact: Path | None = None) -> dict:
    identity = probe_source_identity("/repo", runner=fake_git_runner(commit=commit, tree=tree))
    identity["input_manifest"] = build_input_manifest(source_identity=identity, paths=paths, artifact=artifact)
    return {
        "schema_version": "omh_release_evidence_bundle/v2",
        "version": "1.0.1",
        "source_identity": identity,
    }


def init_git_repo(root: Path, *, git_options: tuple[str, ...] = ()) -> None:
    git = ["git", *git_options]
    for command in (
        [*git, "init"],
        [*git, "config", "user.email", "omh-tests@example.test"],
        [*git, "config", "user.name", "OMH Tests"],
    ):
        subprocess.run(command, cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text("fixture\n", encoding="utf-8")
    subprocess.run([*git, "add", "README.md"], cwd=root, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-m", "fixture"], cwd=root, check=True, capture_output=True)


def snapshot_tree(root: Path) -> dict[str, bytes]:
    if not root.exists():
        return {}
    return tree_bytes(root, ordered=True)


def _versioned_bundle_args(*options: str) -> list[str]:
    return ["release", "evidence-bundle", "--version", "0.0.0", *options]


def _bundle_args(action: str, repository: str, *options: str) -> list[str]:
    return ["release", "evidence-bundle", action, "--repo-root", repository, *options]


class ReleaseRevisionBindingContractTests(unittest.TestCase):
    def test_evidence_bundle_is_v2_and_records_source_identity(self) -> None:
        with temporary_profile_paths(OmhPaths) as paths:

            payload = release_evidence_bundle(version="v1.0.1", omh_command="/tmp/omh command", paths=paths)

        self.assertEqual(payload.get("schema_version"), "omh_release_evidence_bundle/v2")
        self.assertIn("source_identity", payload)

    def test_v2_identity_records_full_hashes_for_a_clean_git_checkout(self) -> None:
        with temporary_profile_paths(OmhPaths) as paths:

            payload = release_evidence_bundle(
                version="v1.0.1",
                paths=paths,
                repo_root="/repo",
                runner=fake_git_runner(),
            )

        identity = payload["source_identity"]
        self.assertEqual(identity["schema_version"], "omh_release_source_identity/v1")
        self.assertEqual(identity["origin"], "git_checkout")
        self.assertEqual(identity["identity_status"], "available")
        self.assertEqual(identity["commit_sha"], COMMIT)
        self.assertEqual(identity["tree_sha"], TREE)
        self.assertIs(identity["dirty"], False)
        self.assertEqual(identity["dirty_file_count"], 0)
        # Source-only v2 evidence remains inspectable, not publication evidence.
        self.assertFalse(payload["publication_ready"])
        self.assertEqual(payload["status"], "ready")
        manifest = identity["input_manifest"]
        self.assertEqual(manifest["schema_version"], "omh_release_input_manifest/v1")
        self.assertEqual(manifest["source_tree_sha"], TREE)
        self.assertTrue(str(manifest["digest"]).startswith("sha256:"))

    def test_verify_verdict_vocabulary_is_closed(self) -> None:
        self.assertEqual(
            VERIFY_VERDICTS,
            ("matching", "dirty", "mismatched_revision", "stale", "unverifiable", "legacy_schema", "missing"),
        )

    def test_verify_matching_on_unchanged_inputs(self) -> None:
        with temporary_profile_paths(OmhPaths) as paths:
            bundle = recorded_bundle(paths)

            verdict = verify_release_evidence_bundle(bundle, repo_root="/repo", paths=paths, runner=fake_git_runner())

        self.assertEqual(verdict["verification"], "matching")
        self.assertEqual(verdict["schema_version"], "omh_release_evidence_verification/v1")
        self.assertEqual(verdict["reasons"], [])

    def test_dirty_tree_verifies_dirty_and_dominates_stale(self) -> None:
        with temporary_profile_paths(OmhPaths) as paths:
            bundle = recorded_bundle(paths)
            dirty_runner = fake_git_runner(tree=OTHER_TREE, porcelain=" M README.md\n?? scratch.txt\n")

            verdict = verify_release_evidence_bundle(bundle, repo_root="/repo", paths=paths, runner=dirty_runner)

        self.assertEqual(verdict["verification"], "dirty")

    def test_different_head_commit_is_mismatched_revision(self) -> None:
        with temporary_profile_paths(OmhPaths) as paths:
            bundle = recorded_bundle(paths)

            verdict = verify_release_evidence_bundle(
                bundle,
                repo_root="/repo",
                paths=paths,
                runner=fake_git_runner(commit=OTHER_COMMIT, tree=OTHER_TREE),
            )

        self.assertEqual(verdict["verification"], "mismatched_revision")

    def test_v1_bundle_gets_explicit_legacy_verdict_and_never_matches(self) -> None:
        legacy = {"schema_version": "omh_release_evidence_bundle/v1", "version": "1.0.1", "status": "ready"}
        with temporary_profile_paths(OmhPaths) as paths:

            verdict = verify_release_evidence_bundle(legacy, repo_root="/repo", paths=paths, runner=fake_git_runner())

        self.assertEqual(verdict["verification"], "legacy_schema")

    def test_verify_never_writes_or_regenerates(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            bundle = recorded_bundle(paths)
            before = snapshot_tree(Path(tmp))

            verdict = verify_release_evidence_bundle(bundle, repo_root="/repo", paths=paths, runner=fake_git_runner())

            self.assertEqual(verdict["verification"], "matching")
            self.assertEqual(snapshot_tree(Path(tmp)), before)

    def test_probe_uses_isolated_git_argv(self) -> None:
        calls: list[list[str]] = []
        delegate = fake_git_runner()

        def runner(command, **kwargs):
            calls.append(list(command))
            return delegate(command, **kwargs)

        identity = probe_source_identity("/repo", runner=runner)

        self.assertEqual(identity["identity_status"], "available")
        self.assertEqual(
            calls,
            [
                ["git", "-c", "core.fsmonitor=false", "rev-parse", "HEAD"],
                ["git", "-c", "core.fsmonitor=false", "rev-parse", "HEAD^{tree}"],
                [
                    "git",
                    "-c",
                    "core.fsmonitor=false",
                    "--no-optional-locks",
                    "status",
                    "--porcelain=v1",
                    "--untracked-files=all",
                ],
            ],
        )

    def test_probe_ignores_configured_fsmonitor_and_untracked_visibility(self) -> None:
        with temporary_path("repo") as repo:
            repo.mkdir()
            init_git_repo(repo)
            sentinel = repo / ".fsmonitor-ran"
            fsmonitor = repo / "fsmonitor-sentinel"
            fsmonitor.write_text("#!/bin/sh\n: > .fsmonitor-ran\n", encoding="utf-8")
            fsmonitor.chmod(0o700)
            subprocess.run(["git", "add", fsmonitor.name], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "add fsmonitor fixture"], cwd=repo, check=True)
            subprocess.run(["git", "config", "core.fsmonitor", str(fsmonitor)], cwd=repo, check=True)
            subprocess.run(["git", "config", "status.showUntrackedFiles", "no"], cwd=repo, check=True)
            (repo / "untracked.txt").write_text("must be detected\n", encoding="utf-8")

            identity = probe_source_identity(repo)

            self.assertEqual(identity["identity_status"], "available")
            self.assertFalse(sentinel.exists())
            self.assertIs(identity["dirty"], True)
            self.assertEqual(identity["dirty_file_count"], 1)

    def test_manifest_is_deterministic_and_carries_relative_paths_only(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            store = paths.use_case_artifacts_dir
            store.mkdir(parents=True)
            (store / "g1.json").write_text('{"goal": "g1"}\n', encoding="utf-8")
            identity = probe_source_identity("/repo", runner=fake_git_runner())

            first = build_input_manifest(source_identity=identity, paths=paths)
            second = build_input_manifest(source_identity=identity, paths=paths)

            self.assertEqual(first, second)
            self.assertEqual(first["digest"], second["digest"])
            entries = first["local_artifact_store"]["entries"]
            self.assertEqual([entry["path"] for entry in entries], ["artifacts/g1.json"])
            self.assertNotIn(str(Path(tmp)), json.dumps(first))

    def test_persisted_bundle_contains_no_absolute_paths(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")

            written = release_evidence_bundle(
                version="v1.0.1",
                omh_command="/tmp/omh command",
                paths=paths,
                write=True,
                repo_root="/repo",
                runner=fake_git_runner(),
            )

            artifact_path = Path(str(written["artifact_path"]))
            self.assertTrue(artifact_path.is_absolute())
            persisted_text = artifact_path.read_text(encoding="utf-8")
            persisted = json.loads(persisted_text)
            self.assertEqual(persisted["artifact_path"], artifact_path.name)
            self.assertNotIn(str(Path(tmp)), persisted_text)
            self.assertNotIn("/tmp/omh command", json.dumps(persisted["source_identity"]))
            index = json.loads(paths.release_evidence_index_path.read_text(encoding="utf-8"))
            self.assertEqual(index["latest_artifact_path"], artifact_path.name)
            self.assertEqual(index["entries"][0]["commit_sha"], COMMIT)
            self.assertEqual(index["entries"][0]["tree_sha"], TREE)


def _verify_bundle(path):
    return run_cli(_versioned_bundle_args("--verify", path, "--json"), output_json=False)


# Each of these can move a default home, so none may leak in from the developer's shell.
_HOME_OVERRIDES = (
    "HERMES_DATA_DIR_SUFFIX", "HERMES_HOME", "HOMEDRIVE", "HOMEPATH", "OMH_HOME", "OMH_SELF_UPDATE_GENERATION",
    "OMH_VENV_DIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
)


@contextmanager
def _profile_environment(profile: Path, **extra: str) -> Iterator[None]:
    environment = {name: value for name, value in os.environ.items() if name not in _HOME_OVERRIDES}
    environment.update(
        HOME=str(profile),
        USERPROFILE=str(profile),
        LOCALAPPDATA=str(profile / "AppData" / "Local"),
        APPDATA=str(profile / "AppData" / "Roaming"),
        **extra,
    )
    with patch.dict(os.environ, environment, clear=True):
        yield


@contextmanager
def _default_homes_under(profile: Path) -> Iterator[None]:
    """Resolve the default homes under `profile`, and refuse to run anything if one lands elsewhere.

    HOME and USERPROFILE are not enough: on Windows the default Hermes home is
    %LOCALAPPDATA%\\hermes, and the `omh_home` its config.yaml names outranks
    ~/.omh. This test once wrote its bundle into a developer's real store.
    """
    with _profile_environment(profile):
        omh_home, hermes_home = runtime_paths.resolve_homes()
        root = profile.resolve()
        if omh_home != root / ".omh" or not hermes_home.is_relative_to(root):
            raise AssertionError(f"default homes escape the test profile: {omh_home}, {hermes_home}")
        yield


def _name_store_in_hermes_config(profile: Path, store: Path, suffix: str = "") -> None:
    for hermes_home in (profile / "AppData" / "Local" / f"hermes{suffix}", profile / f".hermes{suffix}"):
        hermes_home.mkdir(parents=True)
        (hermes_home / "config.yaml").write_text(
            f"plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: '{store.as_posix()}'\n",
            encoding="utf-8",
        )


class ReleaseRevisionBindingCliContractTests(unittest.TestCase):
    @classmethod
    def _copy_initial_repository(cls, root: Path) -> None:
        seed = cls.__dict__.get("_repository_seed")
        if seed is None:
            seed = Path(cls.enterClassContext(TemporaryDirectory()))
            init_git_repo(seed, git_options=("-c", "maintenance.auto=false", "-c", "gc.auto=0"))
            cls._repository_seed = seed
            cls.addClassCleanup(delattr, cls, "_repository_seed")
        shutil.copytree(seed, root, dirs_exist_ok=True, symlinks=True)

    def test_default_homes_ignore_the_outer_profile_on_every_platform(self) -> None:
        for platform in ("win32", "linux"):
            for suffix in ("", "-dev"):
                with self.subTest(platform=platform, suffix=suffix), temporary_root(resolve=True) as root:
                    outer, store, home = root / "outer", root / "outer-store", root / "home"
                    _name_store_in_hermes_config(outer, store, suffix)
                    with (
                        patch.object(runtime_paths.sys, "platform", platform),
                        _profile_environment(outer, HERMES_DATA_DIR_SUFFIX=suffix),
                    ):
                        self.assertEqual(runtime_paths.resolve_homes()[0], store)
                        with _default_homes_under(home):
                            self.assertEqual(runtime_paths.resolve_homes()[0], home / ".omh")

    def test_default_homes_refuse_a_store_outside_the_test_profile(self) -> None:
        with temporary_root(resolve=True) as root:
            _name_store_in_hermes_config(root / "home", root / "outer-store")
            with self.assertRaisesRegex(AssertionError, "escape the test profile"):
                with _default_homes_under(root / "home"):
                    self.fail("the guard let the body run")

    def test_cli_default_home_resolves_missing_relative_omh_verify_path(self) -> None:
        with temporary_root() as root:
            outer, outer_store = root / "outer", root / "outer-store"
            _name_store_in_hermes_config(outer, outer_store)
            home = root / "home"
            repo = root / "repo"
            repo.mkdir()
            self._copy_initial_repository(repo)
            previous_cwd = Path.cwd()
            try:
                with _profile_environment(outer), _default_homes_under(home):
                    # Audit the source checkout; the README-only repo supplies the binding.
                    status, _, stderr = run_cli(
                        _versioned_bundle_args("--write", "--repo-root", str(repo), "--json"),
                        output_json=False,
                    )
                    configured = home / ".omh" / "runtime" / "release-evidence" / "0.0.0.json"
                    self.assertEqual(status, 0, stderr)
                    self.assertTrue(configured.is_file())
                    self.assertFalse((repo / ".omh").exists())
                    self.assertFalse(outer_store.exists())

                    os.chdir(repo)
                    status, stdout, stderr = _verify_bundle(".omh/runtime/release-evidence/0.0.0.json")
                    self.assertEqual(status, 0, stderr)
                    self.assertEqual(json.loads(stdout)["verification"], "matching")

                    literal = repo / ".omh" / "runtime" / "release-evidence" / "0.0.0.json"
                    literal.parent.mkdir(parents=True)
                    literal.write_text(
                        json.dumps({"schema_version": "omh_release_evidence_bundle/v1", "version": "0.0.0"}),
                        encoding="utf-8",
                    )
                    status, stdout, _ = _verify_bundle(".omh/runtime/release-evidence/0.0.0.json")
                    self.assertEqual(status, 1)
                    self.assertEqual(json.loads(stdout)["verification"], "legacy_schema")

                    status, stdout, _ = _verify_bundle("runtime/release-evidence/0.0.0.json")
                    self.assertEqual(status, 1)
                    self.assertEqual(json.loads(stdout)["verification"], "missing")
            finally:
                os.chdir(previous_cwd)

    def test_cli_missing_relative_omh_path_does_not_fall_back_to_an_arbitrarily_named_home(self) -> None:
        with temporary_root() as root:
            repo = root / "repo"
            repo.mkdir()
            self._copy_initial_repository(repo)
            base = cli_homes(root / "configured-omh-home", root / ".hermes")

            status, _, stderr = run_cli(
                base + _versioned_bundle_args("--write", "--repo-root", str(repo), "--json"),
                output_json=False,
            )
            self.assertEqual(status, 0, stderr)

            previous_cwd = Path.cwd()
            try:
                os.chdir(repo)
                status, stdout, _ = run_cli(
                    base + _versioned_bundle_args("--verify", ".omh/runtime/release-evidence/0.0.0.json", "--json"),
                    output_json=False,
                )
            finally:
                os.chdir(previous_cwd)

            self.assertEqual(status, 1)
            self.assertEqual(json.loads(stdout)["verification"], "missing")

    def test_cli_uses_version_filename_and_accepts_an_explicit_verify_path(self) -> None:
        with temporary_root() as root:
            repo = root / "repo"
            repo.mkdir()
            self._copy_initial_repository(repo)
            omh_home = root / ".omh"
            base = cli_homes(omh_home, root / ".hermes")
            previous_cwd = Path.cwd()
            try:
                # Audit the source checkout; the README-only repo supplies the binding.
                status, _, stderr = run_cli(
                    base + _versioned_bundle_args("--write", "--repo-root", str(repo), "--json"),
                    output_json=False,
                )
                canonical = omh_home / "runtime" / "release-evidence" / "0.0.0.json"
                self.assertTrue(canonical.is_file())
                self.assertEqual(status, 0, stderr)

                os.chdir(repo)
                status, stdout, stderr = run_cli(
                    base + _versioned_bundle_args("--verify", str(canonical), "--json"),
                    output_json=False,
                )
                self.assertEqual(status, 0, stderr)
                self.assertEqual(json.loads(stdout)["verification"], "matching")

                status, stdout, stderr = run_cli(
                    base + _versioned_bundle_args("--verify", "--json"),
                    output_json=False,
                )
                self.assertEqual(status, 0, stderr)
                self.assertEqual(json.loads(stdout)["verification"], "matching")

                missing = root / "missing.json"
                status, stdout, _ = run_cli(
                    base + _versioned_bundle_args("--verify", str(missing), "--json"),
                    output_json=False,
                )
                self.assertEqual(status, 1)
                self.assertEqual(json.loads(stdout)["verification"], "missing")

                with self.assertRaises(SystemExit):
                    run_cli(base + _versioned_bundle_args("--write", "--verify"), output_json=False)
            finally:
                os.chdir(previous_cwd)

    def test_cli_write_then_verify_maps_verdicts_to_exit_codes(self) -> None:
        with temporary_root() as root:
            repo = root / "repo"
            repo.mkdir()
            self._copy_initial_repository(repo)
            base = cli_homes(root / ".omh", root / ".hermes")

            status, stdout, stderr = run_cli(base + _bundle_args("--write", str(repo), "--json"), output_json=False)
            self.assertEqual(status, 0, stderr)
            written = json.loads(stdout)
            self.assertEqual(written["schema_version"], "omh_release_evidence_bundle/v2")
            self.assertEqual(written["source_identity"]["origin"], "git_checkout")
            self.assertFalse(written["publication_ready"])

            status, stdout, stderr = run_cli(base + _bundle_args("--verify", str(repo), "--json"), output_json=False)
            self.assertEqual(status, 0, stderr)
            verdict = json.loads(stdout)
            self.assertEqual(verdict["verification"], "matching")

            stdout = assert_cli_ok(self, run_cli(base + _bundle_args("--verify", str(repo)), output_json=False))
            self.assertIn("Verification: matching", stdout)

            (repo / "README.md").write_text("mutated\n", encoding="utf-8")
            status, stdout, stderr = run_cli(base + _bundle_args("--verify", str(repo), "--json"), output_json=False)
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(stdout)["verification"], "dirty")

            subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "second"], cwd=repo, check=True, capture_output=True)
            status, stdout, stderr = run_cli(base + _bundle_args("--verify", str(repo), "--json"), output_json=False)
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(stdout)["verification"], "mismatched_revision")

    def test_cli_verify_reports_missing_and_legacy_verdicts(self) -> None:
        with temporary_root() as root:
            repo = root / "repo"
            repo.mkdir()
            self._copy_initial_repository(repo)
            base = cli_homes(root / ".omh", root / ".hermes")

            status, stdout, _ = run_cli(base + _bundle_args("--verify", str(repo), "--json"), output_json=False)
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(stdout)["verification"], "missing")

            evidence_dir = root / ".omh" / "runtime" / "release-evidence"
            evidence_dir.mkdir(parents=True)
            from omh.version import __version__ as current_version

            legacy_path = evidence_dir / f"{current_version}.json"
            legacy_path.write_text(
                json.dumps({"schema_version": "omh_release_evidence_bundle/v1", "version": current_version}),
                encoding="utf-8",
            )
            status, stdout, _ = run_cli(base + _bundle_args("--verify", str(repo), "--json"), output_json=False)
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(stdout)["verification"], "legacy_schema")

    def test_cli_write_without_source_identity_is_not_publication_ready(self) -> None:
        with temporary_omh_workspace(cli_homes) as (root, base):

            previous_cwd = Path.cwd()
            try:
                os.chdir(root)
                status, stdout, _ = run_cli(
                    base + ["release", "evidence-bundle", "--write", "--json"], output_json=False
                )
            finally:
                os.chdir(previous_cwd)

            self.assertEqual(status, 1)
            payload = json.loads(stdout)
            self.assertEqual(payload["status"], "needs_attention")
            self.assertFalse(payload["publication_ready"])
            self.assertEqual(payload["source_identity"]["identity_status"], "unavailable")
            self.assertTrue(payload["written"])

    def test_cli_verify_never_writes(self) -> None:
        with temporary_root() as root:
            repo = root / "repo"
            repo.mkdir()
            self._copy_initial_repository(repo)
            base = cli_homes(root / ".omh", root / ".hermes")
            status, _, stderr = run_cli(base + _bundle_args("--write", str(repo), "--json"), output_json=False)
            self.assertEqual(status, 0, stderr)
            before = snapshot_tree(root / ".omh")

            status, _, _ = run_cli(base + _bundle_args("--verify", str(repo), "--json"), output_json=False)

            self.assertEqual(status, 0)
            self.assertEqual(snapshot_tree(root / ".omh"), before)


if __name__ == "__main__":
    unittest.main()

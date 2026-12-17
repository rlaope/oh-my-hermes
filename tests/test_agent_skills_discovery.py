"""Agent Skills host evidence: descriptors, receipts, matrix, command; no third-party host runs.

Every version probe here is a stub or a fixture script on a temporary PATH,
every discovery probe uses a stub or a temporary fixture script, and every
scan path is under a temporary project root or a temporary home. The tests
pin the contract: ``installed`` is observed from bytes against the adapter
manifest, no later stage is ever observed without a probe that observes it,
and a malformed or contradictory receipt raises.
"""

from __future__ import annotations

import contextlib
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import cached_property
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
import tempfile
import unittest
from unittest.mock import Mock, patch

from _cli_harness import run_cli
from _credential_fixtures import AWS_ACCESS_KEY_ID
from _platform_support import requires_posix, requires_posix_permissions, requires_symlinks
from omh.coding.executor_readiness import agent_cli_version, version_probed_agent_clis
from omh.coding.local_diagnostic_capture import BoundedDiagnosticCapture
from omh.quality import agent_skills_discovery as asd, opencode_skill_probe as probe
from omh.install.agent_skills_projection import agent_skill_files, agent_skills_manifest, install_agent_skills
from omh.quality.agent_skills_discovery import (
    DISCOVERED_REASONS,
    EVIDENCE_SCHEMA_VERSION,
    HOSTS,
    OBSERVED_CLAIM_BOUNDARY,
    PROBE_UNSUPPORTED,
    PROBE_UNSUPPORTED_AFTER_PROBE,
    RECEIPT_SCHEMA_VERSION,
    SCOPES,
    STAGES,
    STORED_CLAIM_BOUNDARY,
    CurrentPack,
    DiscoveryEvidenceError,
    DiscoveryProbeResult,
    ProbeDescriptor,
    StageRecord,
    _parse_opencode_skill_list,
    build_agent_skills_evidence,
    discovery_mechanism_for,
    format_agent_skills_evidence,
    load_evidence_receipts,
    parse_receipt,
    probe_descriptors,
    probe_unsupported_for,
    summarize_receipts,
)
from omh.skills.host_adapters import HOST_ADAPTERS, host_adapter, host_pack_files, source_digest

ROOT = Path(__file__).resolve().parents[1]
T0 = datetime(2026, 10, 14, 3, 0, 0, tzinfo=timezone.utc)
VERSIONS = {"claude": ("observed", "9.8.7"), "codex": ("executable_missing", None)}
PROBED = ("opencode", "repo")


def stub_probe(host: str) -> tuple[str, str | None]:
    return VERSIONS.get(host, ("executable_missing", None))


def skill_names(files: dict[str, str]) -> tuple[str, ...]:
    return tuple(
        sorted({path.split("/", 1)[0] for path in files if path.count("/") == 1 and path.endswith("/SKILL.md")})
    )


def discovery_result(reason: str, cleanup: str = "probe_temp_roots_removed") -> DiscoveryProbeResult:
    return DiscoveryProbeResult(StageRecord("discovered", DISCOVERED_REASONS[reason], reason, f"stub {reason}"), cleanup)


def listed_probe(descriptor, *, project_root, expected, **kwargs) -> DiscoveryProbeResult:
    return discovery_result("listed")


def ticking_clock():
    moments = iter(T0 + timedelta(seconds=index) for index in range(1000))
    return lambda: next(moments)


def tree(root: Path) -> dict[str, tuple[int, bytes | None]]:
    """Every entry under ``root`` (directories too) with its full mode and, for files, its bytes."""
    snapshot: dict[str, tuple[int, bytes | None]] = {}
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        snapshot[path.relative_to(root).as_posix()] = (mode, path.read_bytes() if stat.S_ISREG(mode) else None)
    return snapshot


def evidence(project: Path, home: Path, **kwargs):
    kwargs.setdefault("version_probe", stub_probe)
    kwargs.setdefault("clock", ticking_clock())
    return build_agent_skills_evidence(project_root=project, user_home=home, **kwargs)


def row(payload, host: str, scope: str) -> dict:
    return next(item for item in payload["matrix"] if item["host"] == host and item["scope"] == scope)


def receipt_of(payload, host: str, scope: str) -> dict:
    return next(item for item in payload["receipts"] if item["host"] == host and item["scope"] == scope)


class Roots(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / "project"
        self.home = Path(tmp.name) / "home"
        self.project.mkdir()
        self.home.mkdir()


class DescriptorTests(unittest.TestCase):
    def test_one_descriptor_per_adapter_host_and_scope_with_the_adapter_paths(self):
        descriptors = probe_descriptors(version_probed=())
        self.assertEqual([(d.host, d.scope) for d in descriptors], [(h, s) for h in HOSTS for s in SCOPES])
        self.assertEqual(set(HOSTS), {adapter.host for adapter in HOST_ADAPTERS})
        for descriptor in descriptors:
            adapter = host_adapter(descriptor.host)
            with self.subTest(host=descriptor.host, scope=descriptor.scope):
                expected = adapter.repo_path if descriptor.scope == "repo" else adapter.user_path
                self.assertEqual(descriptor.target_path, expected)
                self.assertEqual(descriptor.transform, adapter.transform)
                mechanism = discovery_mechanism_for(descriptor.host, descriptor.scope)
                self.assertEqual(descriptor.discovery_mechanism, mechanism)
                self.assertIs(descriptor.credential_required, mechanism == "none")
                self.assertEqual(descriptor.probe_unsupported, probe_unsupported_for(descriptor.host, descriptor.scope))

    def test_only_codex_and_opencode_repo_has_a_discovery_probe_and_only_it_is_credential_free(self):
        descriptors = probe_descriptors(version_probed=())
        probed = [(d.host, d.scope) for d in descriptors if d.discovery_mechanism != "none"]
        self.assertEqual(probed, [("codex", "repo"), PROBED])
        self.assertEqual(discovery_mechanism_for(*PROBED), "opencode_debug_skill")
        self.assertEqual(
            [d.host for d in descriptors if not d.credential_required], ["codex", PROBED[0]]
        )
        opencode = {d.scope: d for d in descriptors if d.host == "opencode"}
        self.assertEqual(opencode["repo"].discovery_mechanism, "opencode_debug_skill")
        self.assertIs(opencode["repo"].credential_required, False)
        self.assertEqual(opencode["repo"].probe_unsupported, PROBE_UNSUPPORTED_AFTER_PROBE["opencode"])
        self.assertEqual(opencode["user"].discovery_mechanism, "none")
        self.assertIs(opencode["user"].credential_required, True)
        self.assertEqual(opencode["user"].probe_unsupported, PROBE_UNSUPPORTED["opencode"])

    def test_every_adapter_host_has_a_probe_unsupported_reason(self):
        self.assertEqual(set(PROBE_UNSUPPORTED), {adapter.host for adapter in HOST_ADAPTERS})
        self.assertEqual(set(PROBE_UNSUPPORTED_AFTER_PROBE), {"codex", PROBED[0]})
        for descriptor in probe_descriptors(version_probed=()):
            self.assertTrue(descriptor.probe_unsupported.strip())
            self.assertLessEqual(len(descriptor.probe_unsupported), 240)

    def test_a_version_command_only_for_a_cli_the_readiness_probe_already_runs(self):
        only_claude = probe_descriptors(version_probed={"claude"})
        self.assertEqual({d.host for d in only_claude if d.version_command}, {"claude"})
        default = probe_descriptors()
        self.assertEqual(
            {d.host for d in default if d.version_command}, set(HOSTS) & version_probed_agent_clis()
        )
        for descriptor in default:
            if descriptor.version_command:
                self.assertEqual(descriptor.version_command, (descriptor.host, "--version"))

    def test_descriptor_rejects_contradictory_shapes(self):
        base = probe_descriptors(version_probed=())[0]
        fields = {name: getattr(base, name) for name in ProbeDescriptor.__slots__}
        for change in (
            {"credential_required": "false"},
            {"credential_required": None},
            {"probe_unsupported": ""},
            {"version_command": ("sh", "-c", "anything")},
            {"target_path": "/etc/skills"},
            {"target_path": "../skills"},
            {"host": "vim"},
            {"scope": "global"},
            {"discovery_mechanism": "model_mediated"},
            {"discovery_mechanism": "opencode_debug_skill"},
        ):
            with self.subTest(change=change), self.assertRaises(DiscoveryEvidenceError):
                ProbeDescriptor(**{**fields, **change})
        opencode_repo = next(
            d for d in probe_descriptors(version_probed=()) if (d.host, d.scope) == PROBED
        )
        self.assertEqual(opencode_repo.discovery_mechanism, "opencode_debug_skill")
        with self.assertRaises(DiscoveryEvidenceError):
            replace(opencode_repo, scope="user")
        with self.assertRaises(DiscoveryEvidenceError):
            replace(base, host="claude", discovery_mechanism="opencode_debug_skill")


@requires_posix
class AgentCliVersionTests(unittest.TestCase):
    """The reused readiness probe, against fixture scripts only."""

    def _script(self, directory: str, name: str, body: str) -> None:
        path = Path(directory) / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def test_a_cli_outside_the_readiness_set_is_never_resolved(self):
        self.assertNotIn("cursor", version_probed_agent_clis())
        with patch("omh.coding.executor_readiness.shutil.which", side_effect=AssertionError("resolved")):
            self.assertEqual(agent_cli_version("cursor"), ("no_approved_probe", None))

    def test_version_token_only_and_every_failure_status(self):
        with TemporaryDirectory() as bin_dir:
            with patch.dict(os.environ, {"PATH": bin_dir}):
                self.assertEqual(agent_cli_version("claude"), ("executable_missing", None))
                self._script(bin_dir, "claude", "echo '9.8.7 (Claude Code) and other words'")
                self.assertEqual(agent_cli_version("claude"), ("observed", "9.8.7"))
                self._script(bin_dir, "claude", "echo 'v1.2.3-beta.1'")
                self.assertEqual(agent_cli_version("claude"), ("observed", "1.2.3-beta.1"))
                self._script(bin_dir, "claude", "echo 'no version here'")
                self.assertEqual(agent_cli_version("claude"), ("output_unrecognized", None))
                self._script(bin_dir, "claude", "echo '9.8.7'; exit 3")
                self.assertEqual(agent_cli_version("claude"), ("probe_failed", None))


def valid_evidence() -> dict:
    with TemporaryDirectory() as tmp:
        project, home = Path(tmp) / "p", Path(tmp) / "h"
        project.mkdir()
        home.mkdir()
        install_agent_skills(project / ".claude/skills")
        return evidence(project, home)


class ReceiptParsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        payload = valid_evidence()
        cls.base = receipt_of(payload, "claude", "repo")
        cls.cursor = receipt_of(payload, "cursor", "repo")

    def payload(self) -> dict:
        return copy.deepcopy(self.base)

    def assertRejected(self, payload) -> None:
        with self.assertRaises(DiscoveryEvidenceError):
            parse_receipt(payload)

    def test_round_trip_through_json(self):
        receipt = parse_receipt(json.loads(json.dumps(self.base)))
        self.assertEqual(receipt.to_json(), self.base)
        self.assertEqual(receipt.highest_observed_stage(), "installed")
        self.assertEqual(self.base["schema_version"], RECEIPT_SCHEMA_VERSION)
        self.assertEqual(self.base["host_version"], "9.8.7")
        self.assertEqual(self.base["version_command"], ["claude", "--version"])

    def test_field_set_must_be_exact(self):
        extra = self.payload()
        extra["note"] = "anything"
        self.assertRejected(extra)
        for key in self.base:
            missing = self.payload()
            del missing[key]
            with self.subTest(missing=key):
                self.assertRejected(missing)
        self.assertRejected([self.base])

    def test_enumerated_fields_reject_unknown_values(self):
        for key, value in (
            ("schema_version", "omh_agent_skills_discovery/v0"),
            ("adapter_schema_version", "omh_host_adapter/v2"),
            ("host", "vim"),
            ("scope", "global"),
            ("os", "plan9"),
            ("transform", "rewrite"),
            ("discovery_mechanism", "model_mediated"),
            ("cleanup", "removed"),
            ("host_version_status", "maybe"),
        ):
            payload = self.payload()
            payload[key] = value
            with self.subTest(key=key):
                self.assertRejected(payload)

    def test_credential_required_must_be_a_real_bool(self):
        for value in ("false", "true", 0, 1, None):
            payload = self.payload()
            payload["credential_required"] = value
            with self.subTest(value=value):
                self.assertRejected(payload)

    def test_host_version_agrees_with_its_status_and_command(self):
        cases = (
            {"host_version": None},
            {"host_version": "latest"},
            {"host_version_status": "executable_missing"},
            {"host_version_status": "no_approved_probe", "host_version": None},
            {"version_command": ["sh", "-c", "claude --version"]},
            {"version_command": []},
        )
        for change in cases:
            payload = {**self.payload(), **change}
            with self.subTest(change=change):
                self.assertRejected(payload)

    def test_a_version_probe_only_for_a_cli_the_readiness_probe_runs(self):
        self.assertNotIn("cursor", version_probed_agent_clis())
        cursor = copy.deepcopy(self.cursor)
        self.assertEqual(cursor["host_version_status"], "no_approved_probe")
        self.assertIsNone(parse_receipt(cursor).host_version)
        forged = {
            **cursor, "host_version_status": "observed", "host_version": "1.0.0", "version_command": ["cursor", "--version"],
        }
        self.assertRejected(forged)
        unprobed_claude = {**self.payload(), "host_version_status": "no_approved_probe", "host_version": None, "version_command": []}
        self.assertRejected(unprobed_claude)

    def test_exactly_the_five_stages_in_order(self):
        payload = self.payload()
        payload["stages"] = payload["stages"][:4]
        self.assertRejected(payload)
        payload = self.payload()
        payload["stages"].append(dict(payload["stages"][0]))
        self.assertRejected(payload)
        payload = self.payload()
        payload["stages"][0], payload["stages"][1] = payload["stages"][1], payload["stages"][0]
        self.assertRejected(payload)
        payload = self.payload()
        payload["stages"][1]["stage"] = "installed"
        self.assertRejected(payload)
        payload = self.payload()
        payload["stages"][0]["stage"] = "teleported"
        self.assertRejected(payload)
        payload = self.payload()
        payload["stages"][0]["outcome"] = "passed"
        self.assertRejected(payload)
        payload = self.payload()
        payload["stages"][0]["extra"] = "x"
        self.assertRejected(payload)

    def test_each_stage_reason_fits_its_outcome(self):
        for reason in ("absent", "unreadable", "teleported"):
            payload = self.payload()
            payload["stages"][0]["reason"] = reason
            with self.subTest(reason=reason):
                self.assertRejected(payload)
        payload = self.payload()
        payload["stages"][2]["reason"] = "match"
        self.assertRejected(payload)
        payload = self.payload()
        payload["stages"][0].update(outcome="hold", reason="unreadable")
        self.assertEqual(parse_receipt(payload).stage("installed").reason, "unreadable")

    def test_no_later_stage_is_observed_or_held_without_a_probe_that_observes_it(self):
        for index, stage in enumerate(STAGES[1:], start=1):
            for outcome in ("observed", "hold"):
                payload = self.payload()
                payload["stages"][index]["outcome"] = outcome
                with self.subTest(stage=stage, outcome=outcome):
                    self.assertRejected(payload)

    def test_credential_like_and_oversized_text_fails_closed(self):
        payload = self.payload()
        payload["stages"][0]["detail"] = f"copied with {AWS_ACCESS_KEY_ID}"
        self.assertRejected(payload)
        payload = self.payload()
        payload["probe_unsupported"] = f"key {AWS_ACCESS_KEY_ID}"
        self.assertRejected(payload)
        payload = self.payload()
        payload["stages"][0]["detail"] = "x" * 241
        self.assertRejected(payload)

    def test_digests_paths_and_timestamps_are_validated(self):
        for key, value in (
            ("source_digest", "not-a-digest"),
            ("catalog_revision", "A" * 64),
            ("target_path", "/home/someone/.claude/skills"),
            ("target_path", "../.claude/skills"),
            ("target_path", "C:\\skills"),
            ("started_at", "2026-10-14 03:00:00"),
            ("ended_at", "2026-13-14T03:00:00Z"),
        ):
            payload = self.payload()
            payload[key] = value
            with self.subTest(key=key, value=value):
                self.assertRejected(payload)
        payload = self.payload()
        payload["started_at"], payload["ended_at"] = "2026-10-14T03:00:09Z", "2026-10-14T03:00:01Z"
        self.assertRejected(payload)


class ObservationTests(Roots):
    def test_nothing_installed_is_not_observed_everywhere_and_nothing_is_written(self):
        payload = evidence(self.project, self.home)
        self.assertEqual(payload["schema_version"], EVIDENCE_SCHEMA_VERSION)
        self.assertEqual(payload["receipt_source"], "observed")
        self.assertEqual(len(payload["receipts"]), len(HOSTS) * len(SCOPES))
        for receipt in payload["receipts"]:
            with self.subTest(host=receipt["host"], scope=receipt["scope"]):
                self.assertEqual([stage["outcome"] for stage in receipt["stages"]], ["not_observed"] * 5)
                self.assertEqual(receipt["cleanup"], "nothing_created")
        self.assertEqual(tree(self.project), {})
        self.assertEqual(tree(self.home), {})

    def test_installed_is_observed_from_bytes_per_scan_path_and_nothing_later_is(self):
        install_agent_skills(self.project / ".claude/skills")
        before = tree(self.project)
        payload = evidence(self.project, self.home)
        self.assertEqual(tree(self.project), before)
        claude = row(payload, "claude", "repo")
        self.assertEqual(claude["evidence_class"], "observed_through_installed")
        self.assertEqual(claude["highest_observed_stage"], "installed")
        self.assertEqual(claude["freshness"], "current")
        # The `.agents/skills` hosts scan a different path: the Claude copy is
        # not their installation.
        self.assertEqual(row(payload, "codex", "repo")["installed"], "not_observed")
        self.assertEqual(row(payload, "claude", "user")["installed"], "not_observed")
        receipt = receipt_of(payload, "claude", "repo")
        self.assertEqual([stage["outcome"] for stage in receipt["stages"][1:]], ["not_observed"] * 4)
        self.assertEqual(receipt["probe_unsupported"], PROBE_UNSUPPORTED["claude"])

    def test_receipt_binds_the_inventory_digest_and_the_pack_revision(self):
        files = agent_skill_files()
        payload = evidence(self.project, self.home)
        for host in HOSTS:
            committed = json.loads((ROOT / f".{host}" / "manifest.json").read_text(encoding="utf-8"))
            with self.subTest(host=host):
                # The adapter points at the pack's one inventory; the digest a
                # receipt binds is that inventory's, identical for every host.
                inventory = json.loads((ROOT / committed["source"] / committed["inventory"]).read_bytes())
                self.assertEqual(inventory["files"], agent_skills_manifest(host_pack_files(host, files))["files"])
                for scope in SCOPES:
                    receipt = receipt_of(payload, host, scope)
                    self.assertEqual(receipt["source_digest"], source_digest(inventory["files"]))
                    self.assertEqual(receipt["transform"], committed["transform"])
                    self.assertEqual(receipt["adapter_schema_version"], committed["schema_version"])
                    self.assertEqual(receipt["target_path"], committed["targets"][scope])
                    self.assertEqual(receipt["catalog_revision"], agent_skills_manifest(files)["catalog_revision"])

    def test_user_scope_reads_the_given_home_not_the_project_or_path_home(self):
        install_agent_skills(self.home / ".agents/skills")
        with patch("pathlib.Path.home", side_effect=AssertionError("real home read")):
            payload = evidence(self.project, self.home, scopes=("user",))
        self.assertEqual({item["scope"] for item in payload["matrix"]}, {"user"})
        self.assertEqual(row(payload, "codex", "user")["installed"], "observed")
        self.assertEqual(row(payload, "claude", "user")["installed"], "not_observed")
        self.assertEqual(tree(self.project), {})

    def test_a_partial_or_modified_pack_holds(self):
        install_agent_skills(self.project / ".agents/skills")
        (self.project / ".agents/skills/omh-plan/SKILL.md").write_bytes(b"edited\n")
        payload = evidence(self.project, self.home, scopes=("repo",))
        self.assertEqual(row(payload, "codex", "repo")["evidence_class"], "hold")
        self.assertEqual(row(payload, "codex", "repo")["installed_reason"], "modified")
        self.assertIn("0 missing, 1 differ", row(payload, "codex", "repo")["installed_detail"])
        self.assertEqual(payload["unread_scan_paths"], [])
        (self.project / ".agents/skills/omh-plan/SKILL.md").unlink()
        payload = evidence(self.project, self.home, scopes=("repo",))
        self.assertEqual(row(payload, "pi", "repo")["installed_reason"], "partial")
        self.assertIn("1 missing, 0 differ", row(payload, "pi", "repo")["installed_detail"])

    @requires_posix_permissions
    def test_an_unreadable_scan_directory_or_file_holds_as_unreadable(self):
        skills = self.project / ".claude/skills"
        install_agent_skills(skills)
        skill_file = skills / "omh-plan/SKILL.md"
        skills.chmod(0)
        self.addCleanup(skills.chmod, 0o755)
        payload = evidence(self.project, self.home, scopes=("repo",))
        self.assertEqual(row(payload, "claude", "repo")["installed"], "hold")
        self.assertEqual(row(payload, "claude", "repo")["installed_reason"], "unreadable")
        self.assertEqual(payload["unread_scan_paths"], [{"host": "claude", "scope": "repo"}])
        skills.chmod(0o755)
        skill_file.chmod(0)
        self.addCleanup(skill_file.chmod, 0o644)
        payload = evidence(self.project, self.home, scopes=("repo",))
        self.assertEqual(row(payload, "claude", "repo")["installed_reason"], "unreadable")

    def test_os_name_comes_from_sys_platform(self):
        from omh.quality import agent_skills_discovery as module

        for value, expected in (("win32", "windows"), ("darwin", "darwin"), ("linux", "linux"), ("freebsd14", "other")):
            with self.subTest(platform=value), patch.object(module.sys, "platform", value):
                self.assertEqual(module._os_name(), expected)
        self.assertNotIn("import platform", Path(module.__file__).read_text(encoding="utf-8"))

    def test_a_clock_step_backwards_does_not_void_the_run(self):
        moments = iter([T0 + timedelta(seconds=5), T0] * 100)
        payload = evidence(self.project, self.home, clock=lambda: next(moments))
        receipt = receipt_of(payload, "claude", "repo")
        self.assertEqual(receipt["started_at"], receipt["ended_at"])

    @requires_symlinks
    def test_a_symlinked_scan_path_holds_instead_of_following_it(self):
        elsewhere = self.home / "elsewhere"
        install_agent_skills(elsewhere)
        (self.project / ".claude").mkdir()
        (self.project / ".claude/skills").symlink_to(elsewhere, target_is_directory=True)
        payload = evidence(self.project, self.home, scopes=("repo",))
        self.assertEqual(row(payload, "claude", "repo")["installed"], "hold")
        self.assertEqual(row(payload, "claude", "repo")["installed_reason"], "symlink")
        self.assertIn("symlink", row(payload, "claude", "repo")["installed_detail"])

    @requires_symlinks
    def test_a_relative_root_still_refuses_a_symlinked_scan_path_parent(self):
        # The parent (`.claude`) is the symlink: `_checked_path` joins a
        # relative ancestor onto the root, so only an absolute root reaches it.
        from omh.quality.agent_skills_discovery import _installed_stage

        elsewhere = self.home / "elsewhere"
        install_agent_skills(elsewhere / "skills")
        (self.project / ".claude").symlink_to(elsewhere, target_is_directory=True)
        files = agent_skills_manifest(agent_skill_files())["files"]
        with contextlib.chdir(self.project.parent):
            stage = _installed_stage(Path(self.project.name), ".claude/skills", files)
        self.assertEqual((stage.outcome, stage.reason), ("hold", "symlink"))

    def test_an_existing_scan_directory_without_the_pack_is_absent(self):
        (self.project / ".agents/skills/someone-elses-skill").mkdir(parents=True)
        (self.project / ".agents/skills/someone-elses-skill/SKILL.md").write_bytes(b"---\nname: x\n---\n")
        payload = evidence(self.project, self.home, scopes=("repo",))
        codex = row(payload, "codex", "repo")
        self.assertEqual((codex["installed"], codex["installed_reason"]), ("not_observed", "absent"))
        self.assertIn("none of the", codex["installed_detail"])

    def test_hosts_sharing_a_scan_path_share_the_window_of_the_one_read(self):
        install_agent_skills(self.project / ".agents/skills")
        payload = evidence(self.project, self.home, scopes=("repo",))
        shared = [r for r in payload["receipts"] if r["target_path"] == ".agents/skills"]
        self.assertEqual(len(shared), len(HOSTS) - 1)
        self.assertEqual({(r["started_at"], r["ended_at"]) for r in shared}, {(shared[0]["started_at"], shared[0]["ended_at"])})
        claude = receipt_of(payload, "claude", "repo")
        self.assertNotEqual((claude["started_at"], claude["ended_at"]), (shared[0]["started_at"], shared[0]["ended_at"]))
        self.assertEqual({row(payload, r["host"], "repo")["observed_at"] for r in shared}, {shared[0]["started_at"]})

    def test_the_producer_refuses_to_emit_a_receipt_the_parser_rejects(self):
        with self.assertRaises(DiscoveryEvidenceError):
            evidence(self.project, self.home, version_probe=lambda host: ("observed", "not a version"))

    def test_version_probe_runs_once_per_host_and_only_for_approved_clis(self):
        asked: list[str] = []

        def probe(host: str):
            asked.append(host)
            return ("executable_missing", None)

        payload = evidence(self.project, self.home, version_probe=probe)
        approved = sorted(set(HOSTS) & version_probed_agent_clis())
        self.assertEqual(sorted(asked), approved)
        for host in sorted(set(HOSTS) - set(approved)):
            self.assertEqual(row(payload, host, "repo")["host_version_status"], "no_approved_probe")
            self.assertEqual(receipt_of(payload, host, "repo")["version_command"], [])


class MatrixTests(Roots):
    def setUp(self) -> None:
        super().setUp()
        install_agent_skills(self.project / ".claude/skills")
        self.payload = evidence(self.project, self.home)
        self.receipts = [parse_receipt(item) for item in self.payload["receipts"]]
        files = agent_skill_files()
        self.current = CurrentPack(
            catalog_revision=agent_skills_manifest(files)["catalog_revision"],
            source_digests={host: source_digest(agent_skills_manifest(host_pack_files(host, files))["files"])
                            for host in HOSTS},
            target_paths={(d.host, d.scope): d.target_path for d in probe_descriptors(version_probed=())},
            os=self.payload["current"]["os"],
            host_versions={"claude": "9.8.7"},
        )

    def claude_repo(self, current: CurrentPack) -> dict:
        rows = summarize_receipts(self.receipts, current=current)
        return next(r.to_json() for r in rows if (r.host, r.scope) == ("claude", "repo"))

    def test_matrix_is_deterministic_and_sorted_by_host_then_scope(self):
        first = summarize_receipts(self.receipts, current=self.current)
        second = summarize_receipts(reversed(self.receipts), current=self.current)
        self.assertEqual(first, second)
        self.assertEqual([(r.host, r.scope) for r in first], [(h, s) for h in HOSTS for s in SCOPES])

    def test_a_host_and_scope_without_a_receipt_is_an_explicit_row(self):
        rows = summarize_receipts(self.receipts[2:], current=self.current)
        missing = [r for r in rows if r.evidence_class == "no_receipt"]
        self.assertEqual([(r.host, r.scope) for r in missing], [(HOSTS[0], "repo"), (HOSTS[0], "user")])
        self.assertEqual({r.freshness for r in missing}, {"no_receipt"})
        self.assertEqual(len(rows), len(HOSTS) * len(SCOPES))

    def test_duplicate_receipts_fail_closed(self):
        with self.assertRaises(DiscoveryEvidenceError):
            summarize_receipts([*self.receipts, self.receipts[0]], current=self.current)

    def test_freshness_compares_digest_revision_scan_path_os_and_host_version(self):
        self.assertEqual(self.claude_repo(self.current)["freshness"], "current")
        changes = {
            "source_digests": {**self.current.source_digests, "claude": "c" * 64},
            "catalog_revision": "d" * 64,
            "target_paths": {**self.current.target_paths, ("claude", "repo"): ".claude/skills-v2"},
            "os": "elsewhere",
            "host_versions": {"claude": "9.8.8"},
        }
        for field, value in changes.items():
            with self.subTest(field=field):
                self.assertEqual(self.claude_repo(replace(self.current, **{field: value}))["freshness"], "stale")
        unobserved_now = replace(self.current, host_versions={})
        self.assertEqual(self.claude_repo(unobserved_now)["freshness"], "version_unverified")
        self.assertEqual(row(self.payload, "cursor", "repo")["freshness"], "version_unverified")


class CommandTests(Roots):
    def args(self, *extra: str) -> list[str]:
        return [
            "quality-evidence", "agent-skills", "--project-root", str(self.project), "--user-home", str(self.home), *extra,
        ]

    def receipts_args(self, path: str) -> list[str]:
        return ["quality-evidence", "agent-skills", "--receipts", path]

    def run_patched(self, args, probe=stub_probe, **kwargs):
        with patch("omh.coding.executor_readiness.agent_cli_version", side_effect=probe):
            return run_cli(args, **kwargs)

    def test_json_and_text_output(self):
        install_agent_skills(self.project / ".claude/skills")
        before = tree(self.project)
        status, stdout, stderr = self.run_patched(self.args("--json"), output_json=False)
        text_status, text_stdout, text_stderr = self.run_patched(self.args(), output_json=False)
        self.assertEqual((status, text_status), (0, 0), stderr + text_stderr)
        self.assertEqual(tree(self.project), before)
        self.assertEqual(tree(self.home), {})
        payload = json.loads(stdout)
        self.assertEqual(payload["schema_version"], EVIDENCE_SCHEMA_VERSION)
        self.assertEqual(len(payload["matrix"]), len(HOSTS) * len(SCOPES))
        self.assertEqual(row(payload, "claude", "repo")["evidence_class"], "observed_through_installed")
        self.assertEqual(payload["claim_boundary"], OBSERVED_CLAIM_BOUNDARY)
        self.assertEqual(payload["unread_scan_paths"], [])
        self.assertNotIn(str(self.project), stdout)
        self.assertNotIn(str(self.home), stdout)
        self.assertIn("observed_through_installed", text_stdout)
        self.assertIn("Boundary:", text_stdout)
        self.assertEqual(text_stdout.strip(), format_agent_skills_evidence(payload).strip())

    def test_one_scope(self):
        status, stdout, stderr = self.run_patched(self.args("--scope", "repo"))
        self.assertEqual(status, 0, stderr)
        self.assertEqual({item["scope"] for item in json.loads(stdout)["matrix"]}, {"repo"})

    def test_stored_receipts_report_freshness_against_the_host_version_now(self):
        install_agent_skills(self.project / ".claude/skills")
        status, stdout, stderr = self.run_patched(self.args())
        self.assertEqual(status, 0, stderr)
        saved = self.home.parent / "evidence.json"
        saved.write_text(stdout, encoding="utf-8", newline="")
        self.assertEqual(len(load_evidence_receipts(saved)), len(HOSTS) * len(SCOPES))

        same_status, same_stdout, _ = self.run_patched(self.receipts_args(str(saved)))
        upgraded = lambda host: ("observed", "9.9.0") if host == "claude" else stub_probe(host)
        moved_status, moved_stdout, _ = self.run_patched(self.receipts_args(str(saved)), probe=upgraded)

        self.assertEqual((same_status, moved_status), (0, 0))
        same = json.loads(same_stdout)
        self.assertEqual(same["receipt_source"], "stored")
        self.assertEqual(same["claim_boundary"], STORED_CLAIM_BOUNDARY)
        self.assertEqual(row(same, "claude", "repo")["freshness"], "current")
        self.assertEqual(row(json.loads(moved_stdout), "claude", "repo")["freshness"], "stale")

    def test_receipts_in_utf16_or_with_a_bom_load(self):
        status, stdout, stderr = self.run_patched(self.args())
        self.assertEqual(status, 0, stderr)
        for name, encoding in (("utf16.json", "utf-16"), ("bom.json", "utf-8-sig")):
            saved = self.home.parent / name
            saved.write_bytes(stdout.encode(encoding))
            with self.subTest(encoding=encoding):
                self.assertEqual(len(load_evidence_receipts(saved)), len(HOSTS) * len(SCOPES))

    def test_receipts_refuse_scan_path_options(self):
        saved = self.home.parent / "evidence.json"
        saved.write_text("{}", encoding="utf-8", newline="")
        for option, value in (("--project-root", self.project), ("--user-home", self.home)):
            with self.subTest(option=option):
                status, stdout, stderr = self.run_patched(
                    ["quality-evidence", "agent-skills", "--receipts", str(saved), option, str(value)]
                )
                self.assertEqual(status, 2)
                self.assertIn("--receipts reads no scan path", stderr)
                self.assertEqual(stdout.strip(), "")

    def test_a_missing_root_is_refused_not_reported_absent(self):
        missing = self.home.parent / "no-such-dir"
        for args in (
            ["quality-evidence", "agent-skills", "--project-root", str(missing), "--user-home", str(self.home)],
            ["quality-evidence", "agent-skills", "--project-root", str(self.project), "--user-home", str(missing)],
        ):
            with self.subTest(args=args):
                status, stdout, stderr = self.run_patched(args)
                self.assertEqual(status, 2)
                self.assertIn("is not a directory", stderr)
                self.assertEqual(stdout.strip(), "")
        self.assertFalse(missing.exists())

    def test_a_stored_unreadable_row_is_not_an_unread_path_of_this_run(self):
        status, stdout, stderr = self.run_patched(self.args())
        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)
        receipt = next(r for r in payload["receipts"] if (r["host"], r["scope"]) == ("claude", "repo"))
        receipt["stages"][0].update(outcome="hold", reason="unreadable", detail="scan path unreadable at .claude/skills")
        saved = self.home.parent / "unreadable.json"
        saved.write_text(json.dumps(payload), encoding="utf-8", newline="")
        stored_status, stored_stdout, stored_stderr = self.run_patched(self.receipts_args(str(saved)))
        self.assertEqual(stored_status, 0, stored_stderr)
        stored = json.loads(stored_stdout)
        self.assertEqual(row(stored, "claude", "repo")["installed_reason"], "unreadable")
        self.assertEqual(stored["unread_scan_paths"], [])

    @requires_posix_permissions
    def test_an_unreadable_scan_path_exits_three_with_the_matrix_printed(self):
        skills = self.project / ".claude/skills"
        install_agent_skills(skills)
        skills.chmod(0)
        self.addCleanup(skills.chmod, 0o755)
        status, stdout, stderr = self.run_patched(self.args())
        self.assertEqual(status, 3, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["unread_scan_paths"], [{"host": "claude", "scope": "repo"}])
        self.assertEqual(row(payload, "claude", "repo")["installed_reason"], "unreadable")

    def test_a_tampered_or_missing_receipts_file_is_an_error_not_a_matrix(self):
        status, stdout, _ = self.run_patched(self.args())
        payload = json.loads(stdout)
        payload["receipts"][0]["stages"][1]["outcome"] = "observed"
        tampered = self.home.parent / "tampered.json"
        tampered.write_text(json.dumps(payload), encoding="utf-8", newline="")

        bad_status, bad_stdout, bad_stderr = self.run_patched(self.receipts_args(str(tampered)))
        gone_status, gone_stdout, gone_stderr = self.run_patched(self.receipts_args(str(self.home / "nope.json")))

        self.assertEqual(bad_status, 2)
        self.assertIn("cannot be observed without a probe that observes it", bad_stderr)
        self.assertEqual(bad_stdout.strip(), "")
        self.assertEqual(gone_status, 2)
        self.assertIn("Agent Skills host evidence failed", gone_stderr)
        self.assertEqual(gone_stdout.strip(), "")


class CodexDiscoveryTests(Roots):
    """Synthetic protocol fixtures. No Codex installation or credentials required."""

    def setUp(self) -> None:
        super().setUp()
        root = self.project.parent.resolve()
        self.executable = str(root / "codex")
        # Redirect only the discovery module's two scratch allocations, not global tempfile.
        scratch = Mock(spec=tempfile)
        scratch.TemporaryDirectory.side_effect = lambda *, prefix, dir: TemporaryDirectory(prefix=prefix, dir=root)
        scratch.mkdtemp.side_effect = lambda *, prefix, dir: tempfile.mkdtemp(prefix=prefix, dir=root)
        self.enterContext(patch.object(asd, "tempfile", scratch))

    def frames(self, project, names=("sample",)):
        skills = [
            {"name": name, "scope": "repo", "enabled": True,
             "path": str(project / ".agents/skills" / name / "SKILL.md")}
            for name in names
        ]
        return [
            {"id": 1, "result": {"userAgent": "omh/0.174.0 (Linux)"}},
            {"id": 2, "result": {"data": [{"cwd": str(project), "skills": skills, "errors": []}]}},
        ]

    def encode(self, frames):
        return b"".join(json.dumps(frame).encode() + b"\n" for frame in frames)

    def test_strict_listing(self):
        def parse(data):
            return asd._parse_codex_skill_list(
                data, expected={"sample/SKILL.md": ""}, project=self.project,
                target_path=".agents/skills", version="0.174.0",
            )[0]

        good = self.frames(self.project)
        self.assertEqual(parse(self.encode(good)), "listed")
        self.assertEqual(parse(self.encode(self.frames(self.project, ()))), "absent")
        for change in (
            lambda a, b, c: a.update(userAgent="omh/0.174.01"),
            lambda a, b, c: b.update(cwd="/elsewhere"),
            lambda a, b, c: b.update(errors=["error"]),
            lambda a, b, c: b.pop("errors"),
            lambda a, b, c: b["skills"].append(c),
            lambda a, b, c: c.update(enabled=False),
            lambda a, b, c: c.update(enabled=1),
            lambda a, b, c: c.update(scope="user"),
            lambda a, b, c: c.update(path="/elsewhere/.agents/skills/sample/SKILL.md"),
            lambda a, b, c: c.pop("path"),
        ):
            frames = copy.deepcopy(good)
            batch = frames[1]["result"]["data"][0]
            change(frames[0]["result"], batch, batch["skills"][0])
            self.assertEqual(DISCOVERED_REASONS[parse(self.encode(frames))], "hold")
        for data in (
            b"\xff", b"[]", b"[" * 3000, self.encode(good[::-1]), self.encode(good[1:]),
            self.encode(good + [{"id": 3, "result": {}}]).replace(b"\n", b"\r", 1),
            self.encode(good + good), self.encode(good).replace(b'"id": 1', b'"id": true'),
            self.encode(good).replace(b'"id": 2', b'"id": 0, "id": 2'),
            self.encode(good).replace(b'"userAgent"', b'"invalid": NaN, "userAgent"'),
            self.encode(good).replace(b'"data"', b'"error": {}, "data"'),
            self.encode([good[0], {"id": 2, "result": {"data": good[1]["result"]["data"] * 2}}]),
            self.encode([good[0], dict(good[1], error={"message": "secret"})]),
        ):
            self.assertEqual(parse(data), "output_unrecognized")

    def test_cli_and_receipt(self):
        args = ["quality-evidence", "agent-skills", "--probe-codex", "--json"]
        for invalid in (["--scope", "user"], ["--receipts", "stored.json"]):
            status, _, error = run_cli(args + invalid, output_json=False)
            self.assertEqual(status, 2)
            self.assertIn("requires a live repo scan", error)
        install_agent_skills(self.project / ".agents/skills")
        (self.project / ".codex").mkdir()
        paths = []

        def listing(project, executable):
            paths.append(project)
            self.assertFalse((project / ".codex").exists())
            self.assertFalse(project.is_relative_to(self.project))
            self.assertEqual(
                {p.relative_to(project / ".agents/skills").as_posix(): p.read_bytes() for p in project.rglob("SKILL.md")},
                {name: body.encode() for name, body in agent_skill_files().items() if name.count("/") == 1 and name.endswith("/SKILL.md")},
            )
            self.assertTrue((project / ".git").is_dir())
            data = self.encode(self.frames(project, skill_names(agent_skill_files())))
            return 0, BoundedDiagnosticCapture(data, False)

        with patch.object(probe, "run_codex_listing", side_effect=listing), patch.object(
            probe, "run_codex_version", return_value=(0, BoundedDiagnosticCapture(b"codex-cli 0.174.0\n", False))
        ), patch.object(asd.shutil, "which", return_value=self.executable), patch(
            "omh.coding.executor_readiness.agent_cli_version", side_effect=stub_probe
        ), patch.object(probe, "run_listing", side_effect=AssertionError):
            status, output, error = run_cli(args + ["--project-root", str(self.project),
                                                    "--user-home", str(self.home)], output_json=False)
        self.assertEqual(status, 0, error)
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths[0].exists())
        self.assertNotIn(str(paths[0]), output)
        self.assertNotIn(str(self.project), output)
        self.assertEqual(json.loads(output)["scopes"], ["repo"])
        self.assertEqual(receipt_of(json.loads(output), "claude", "repo")["host_version_status"], "not_requested")
        receipt = receipt_of(json.loads(output), "codex", "repo")
        self.assertEqual(receipt["discovery_mechanism"], "codex_app_server_skills_list")
        self.assertEqual(parse_receipt(receipt).highest_observed_stage(), "discovered")
        for change in (dict(scope="user"), dict(host="opencode"), dict(credential_required=True),
                       dict(cleanup="nothing_created"), dict(host_version=None, host_version_status="probe_failed")):
            with self.assertRaises(DiscoveryEvidenceError):
                parse_receipt(dict(receipt, **change))


    def test_version_refuses_project_binary_and_malformed_capture(self):
        with patch.object(probe, "run_codex_version") as version:
            for binary in ("./codex", str(self.project / "codex"), None):
                self.assertIsNone(asd._codex_version(binary, self.project)[1])
            version.assert_not_called()
            for data, truncated in ((b"codex-cli 0.174.0", True), (b"other 0.174.0", False),
                                    (b"codex-cli 0.174.0\nprivate", False)):
                version.return_value = (0, BoundedDiagnosticCapture(data, truncated))
                self.assertIsNone(asd._codex_version(self.executable, self.project)[1])
                self.assertFalse(version.call_args.args[0].exists())

    def test_codex_failures_and_opt_in(self):
        install_agent_skills(self.project / ".agents/skills")
        with patch.object(probe, "run_codex_listing", side_effect=AssertionError):
            disabled = evidence(self.project, self.home)
            self.assertEqual(receipt_of(disabled, "codex", "repo")["stages"][1]["reason"], "probe_disabled")
            self.assertEqual(receipt_of(disabled, "codex", "user")["discovery_mechanism"], "none")
            absent = evidence(self.home, self.home, probe_codex=True, scopes=("repo",),
                              version_probe=lambda _: ("observed", "0.174.0"))
            self.assertEqual(receipt_of(absent, "codex", "repo")["stages"][1]["reason"], "pack_not_installed")
        with patch.object(asd.shutil, "which", return_value=self.executable):
            for failure in (TimeoutError(), OSError(), (1, BoundedDiagnosticCapture(b"", False)),
                            (0, BoundedDiagnosticCapture(b"private", True)), (0, BoundedDiagnosticCapture(b"{}", False))):
                with self.subTest(failure=failure), patch.object(
                    probe, "run_codex_listing", side_effect=[failure],
                ):
                    payload = evidence(self.project, self.home, probe_codex=True, scopes=("repo",),
                                       version_probe=lambda _: ("observed", "0.174.0"))
                    self.assertEqual(row(payload, "codex", "repo")["evidence_class"], "hold")
                    self.assertEqual(payload["unobserved_probes"][0]["host"], "codex")
                    self.assertNotIn("private", json.dumps(payload))

    def test_fence_failure_blocks_version_and_listing(self):
        install_agent_skills(self.project / ".agents/skills")
        with patch.object(probe, "prepare_diagnostic_analyzer_fence") as fence, patch.object(
            probe, "start_owned_process", side_effect=AssertionError("unconfined launch"),
        ), patch.object(asd.shutil, "which", return_value=self.executable), patch(
            "omh.coding.executor_readiness.agent_cli_version", side_effect=AssertionError("unconfined version"),
        ):
            fence.return_value.command.return_value = None
            payload = build_agent_skills_evidence(project_root=self.project, user_home=self.home,
                                                  scopes=("repo",), probe_codex=True)
            self.assertEqual(row(payload, "codex", "repo")["evidence_class"], "hold")
            self.assertEqual(payload["unobserved_probes"][0]["reason"], "version_probe_failed")
            fence.return_value.command.assert_called_once_with((self.executable, "--version"))

    @requires_posix
    def test_fixed_stdio_exchange_and_bounds_with_local_fixture(self):
        binary = self.home / "fixture"
        binary.write_text("""#!/usr/bin/env python3
import json, os, sys
assert sys.argv[1:] == ["app-server", "--listen", "stdio://"]
assert "OPENAI_API_KEY" not in os.environ
assert os.environ["CODEX_HOME"] == os.getcwd() + "/home/.codex"
first = json.loads(input())
assert first["id"] == 1 and first["method"] == "initialize"
assert first["params"]["capabilities"]["optOutNotificationMethods"] == ["remoteControl/status/changed"]
print(json.dumps({"id": 1, "result": {"userAgent": "omh/0.174.0"}}), flush=True)
assert json.loads(input()) == {"method": "initialized"}
assert json.loads(input()) == {"id": 2, "method": "skills/list", "params": {"cwds": [os.getcwd()], "forceReload": True}}
print(json.dumps({"id": 2, "result": {"data": []}}), flush=True)
assert not sys.stdin.read()
""", encoding="utf-8")
        binary.chmod(0o700)
        fence = Mock(allow_network=False)
        fence.command.side_effect = lambda argv: argv
        fence.command_environment.side_effect = lambda env: env
        with patch.dict(os.environ, {"OPENAI_API_KEY": "private", "CODEX_HOME": "outside"}), patch.object(
            probe, "prepare_diagnostic_analyzer_fence", return_value=fence,
        ):
            status, output = probe.run_codex_listing(self.project.resolve(), str(binary))
            self.assertEqual(status, 0)
            self.assertFalse(output.truncated)
            self.assertEqual([json.loads(line)["id"] for line in output.data.splitlines()], [1, 2])
            binary.write_text("#!/bin/sh\nIFS= read -r request || exit 1\nprintf '123456789\\n'\n", encoding="utf-8")
            with patch.object(probe, "OUTPUT_LIMIT", 5):
                _, output = probe.run_codex_listing(self.project / "large", str(binary))
            self.assertEqual((output.data, output.truncated), (b"12345", True))
            binary.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
            with patch.object(probe, "TIMEOUT_SECONDS", 0.1), self.assertRaises(TimeoutError):
                probe.run_codex_listing(self.project / "slow", str(binary))


class OpencodeDiscoveryProbeTests(Roots):
    """`opencode debug skill`: the parse, the child run, and the receipt that carries it."""

    target = ".agents/skills"

    def setUp(self) -> None:
        super().setUp()
        install_agent_skills(self.project / self.target)

    @cached_property
    def files(self) -> dict[str, str]:
        return agent_skill_files()

    @cached_property
    def names(self) -> tuple[str, ...]:
        return skill_names(self.files)

    @property
    def executable(self) -> str:
        return str(self.home.resolve() / "bin/opencode")

    def listing(self, names=None, *, target=None, extra=(), project=None) -> bytes:
        project = project or self.project
        target = self.target if target is None else target
        items = [{"name": "customize-opencode", "description": "built in", "location": "<built-in>", "content": "x"}]
        for name in self.names if names is None else names:
            items.append(
                {
                    "name": name,
                    "description": "d",
                    "location": str(project / target / name / "SKILL.md"),
                    "content": "body",
                }
            )
        items.extend(extra)
        return json.dumps(items).encode("utf-8")

    def completed(self, stdout: bytes, returncode: int = 0):
        return returncode, BoundedDiagnosticCapture(stdout[:probe.OUTPUT_LIMIT], len(stdout) > probe.OUTPUT_LIMIT)

    def run_observed(self, child: Mock):
        """One evidence run with the opencode child patched and its version observed."""
        with patch.object(probe, "run_listing", new=child), patch.object(
            asd.shutil, "which", return_value=self.executable
        ):
            return evidence(
                self.project,
                self.home,
                scopes=("repo",),
                probe_opencode=True, version_probe=lambda host: ("observed", "1.19.0"),
            )

    def test_parse_classifies_listed_absent_partial_outside_and_bad_output(self):
        parse = _parse_opencode_skill_list
        reason, detail = parse(self.listing(), expected=self.files, project=self.project, target_path=self.target)
        self.assertEqual((reason, DISCOVERED_REASONS[reason]), ("listed", "observed"))
        self.assertNotIn(str(self.project), detail)
        self.assertLessEqual(len(detail), 240)
        partial = parse(self.listing(self.names[1:]), expected=self.files, project=self.project, target_path=self.target)
        self.assertEqual((partial[0], DISCOVERED_REASONS[partial[0]]), ("partial", "hold"))
        outside = parse(self.listing(target=".opencode/skills"), expected=self.files, project=self.project, target_path=self.target)
        self.assertEqual((outside[0], DISCOVERED_REASONS[outside[0]]), ("location_outside_scan_path", "hold"))
        absent = parse(self.listing([]), expected=self.files, project=self.project, target_path=self.target)
        self.assertEqual((absent[0], DISCOVERED_REASONS[absent[0]]), ("absent", "not_observed"))
        for alternate in (self.project.parent / "other", Path("relative")):
            reason, _ = parse(
                self.listing(project=alternate), expected=self.files, project=self.project, target_path=self.target,
            )
            self.assertEqual(reason, "location_outside_scan_path")
        duplicate = {"name": self.names[0], "location": "/other/SKILL.md"}
        self.assertEqual(
            parse(self.listing(extra=[duplicate]), expected=self.files, project=self.project, target_path=self.target)[0],
            "location_outside_scan_path",
        )
        for bad in (
            b"[" * 3000 + b"]" * 3000,
            b"",
            b"not json",
            b"\xff\xfe\x00",
            b'{"name": "x", "location": "y"}',
            b'[{"name": 1, "location": "y"}]',
            b'[{"name": "x"}]',
        ):
            with self.subTest(bad=bad[:20]):
                self.assertEqual(parse(bad, expected=self.files, project=self.project, target_path=self.target)[0], "output_unrecognized")

    def test_a_listed_run_is_observed_through_discovered_and_leaves_nothing(self):
        calls = []
        (self.project / "opencode.json").write_text('{"plugin":["untrusted"]}', encoding="utf-8")
        (self.project / ".opencode/plugins").mkdir(parents=True)
        (self.project / ".opencode/plugins/x.js").write_text("throw Error()", encoding="utf-8")
        before = tree(self.project)

        def fake_run(project, executable):
            calls.append(project)
            self.assertEqual(executable, self.executable)
            self.assertNotEqual(project, self.project)
            self.assertFalse((project / "opencode.json").exists())
            self.assertFalse((project / ".opencode").exists())
            self.assertTrue((project / ".git").is_dir())
            for name in self.names:
                relative = f"{name}/SKILL.md"
                self.assertEqual((project / self.target / relative).read_bytes(), self.files[relative].encode())
            return self.completed(self.listing(project=project))

        payload = self.run_observed(Mock(side_effect=fake_run))
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0].exists())
        self.assertEqual(tree(self.project), before)
        receipt = receipt_of(payload, "opencode", "repo")
        self.assertEqual(row(payload, "opencode", "repo")["evidence_class"], "observed_through_discovered")
        self.assertEqual(row(payload, "opencode", "repo")["highest_observed_stage"], "discovered")
        self.assertEqual(receipt["discovery_mechanism"], "opencode_debug_skill")
        self.assertIs(receipt["credential_required"], False)
        self.assertEqual(receipt["cleanup"], "probe_temp_roots_removed")
        self.assertEqual(
            [(s["outcome"], s["reason"]) for s in receipt["stages"]],
            [
                ("observed", "match"),
                ("observed", "listed"),
                ("not_observed", "no_probe_for_this_stage"),
                ("not_observed", "no_probe_for_this_stage"),
                ("not_observed", "no_probe_for_this_stage"),
            ],
        )
        self.assertEqual(payload["unobserved_probes"], [])
        text = json.dumps(payload)
        self.assertNotIn(str(calls[0]), text)
        self.assertNotIn(str(self.project), text)

    def test_every_probe_failure_lands_in_its_known_outcome(self):
        cases = (
            ("nonzero", Mock(return_value=self.completed(b"", 3)), "probe_failed"),
            ("malformed", Mock(return_value=self.completed(b"nope")), "output_unrecognized"),
            (
                "oversize",
                Mock(return_value=self.completed(b"x" * (probe.OUTPUT_LIMIT + 1))),
                "output_unrecognized",
            ),
            ("timeout", Mock(side_effect=TimeoutError()), "probe_failed"),
            ("spawn", Mock(side_effect=OSError("boom")), "probe_failed"),
        )
        for label, child, reason in cases:
            with self.subTest(case=label):
                payload = self.run_observed(child)
                receipt = receipt_of(payload, "opencode", "repo")
                stage = receipt["stages"][1]
                self.assertEqual((stage["outcome"], stage["reason"]), ("hold", reason))
                self.assertEqual(receipt["cleanup"], "probe_temp_roots_removed")
                self.assertEqual(
                    payload["unobserved_probes"], [{"host": "opencode", "scope": "repo", "reason": reason}]
                )

    def test_no_probe_runs_when_the_binary_the_version_or_the_pack_is_missing(self):
        spawned = AssertionError("spawned")
        with patch.object(probe, "run_listing", side_effect=spawned), patch.object(asd.shutil, "which", return_value=None):
            payload = evidence(
                self.project, self.home, scopes=("repo",), probe_opencode=True, version_probe=lambda host: ("observed", "1.19.0")
            )
        receipt = receipt_of(payload, "opencode", "repo")
        self.assertEqual(
            (receipt["stages"][1]["outcome"], receipt["stages"][1]["reason"], receipt["cleanup"]),
            ("not_observed", "executable_missing", "nothing_created"),
        )
        self.assertEqual(payload["unobserved_probes"], [])
        with patch.object(probe, "run_listing", side_effect=spawned), patch.object(
            asd.shutil, "which", return_value=self.executable
        ):
            payload = evidence(
                self.project, self.home, scopes=("repo",), probe_opencode=True, version_probe=lambda host: ("executable_missing", None)
            )
        receipt = receipt_of(payload, "opencode", "repo")
        self.assertEqual(
            (receipt["stages"][1]["outcome"], receipt["stages"][1]["reason"], receipt["cleanup"]),
            ("not_observed", "host_version_unobserved", "nothing_created"),
        )
        bare = Path(self.project.parent) / "bare-project"
        bare.mkdir()
        with patch.object(probe, "run_listing", side_effect=spawned), patch.object(
            asd.shutil, "which", return_value=self.executable
        ):
            payload = evidence(bare, self.home, scopes=("repo",), probe_opencode=True, version_probe=lambda host: ("observed", "1.19.0"))
        receipt = receipt_of(payload, "opencode", "repo")
        self.assertEqual(
            (receipt["stages"][1]["outcome"], receipt["stages"][1]["reason"], receipt["cleanup"]),
            ("not_observed", "pack_not_installed", "nothing_created"),
        )

    def test_a_failed_cleanup_holds_and_is_named(self):
        created: list[str] = []
        real_mkdtemp = tempfile.mkdtemp

        def fake_mkdtemp(*args, **kwargs):
            path = real_mkdtemp(*args, **kwargs)
            created.append(path)
            return path

        self.addCleanup(lambda: [shutil.rmtree(path, ignore_errors=True) for path in created])
        with patch.object(asd.tempfile, "mkdtemp", side_effect=fake_mkdtemp), patch.object(
            asd.shutil, "rmtree", side_effect=OSError("busy")
        ):
            payload = self.run_observed(Mock(return_value=self.completed(self.listing())))
        receipt = receipt_of(payload, "opencode", "repo")
        self.assertEqual(
            (receipt["stages"][1]["outcome"], receipt["stages"][1]["reason"], receipt["cleanup"]),
            ("hold", "probe_failed", "probe_temp_roots_left"),
        )
        self.assertEqual(
            payload["unobserved_probes"], [{"host": "opencode", "scope": "repo", "reason": "probe_failed"}]
        )

    def test_parse_receipt_rejects_contradictory_probe_receipts(self):
        payload = evidence(
            self.project,
            self.home,
            probe_opencode=True, version_probe=lambda host: ("observed", "1.19.0"),
            discovery_probe=listed_probe,
        )
        base = receipt_of(payload, "opencode", "repo")
        minted = parse_receipt(base)
        self.assertEqual((minted.cleanup, minted.discovery_mechanism), ("probe_temp_roots_removed", "opencode_debug_skill"))
        self.assertEqual(minted.highest_observed_stage(), "discovered")

        def reject(mutate) -> None:
            bad = copy.deepcopy(base)
            mutate(bad)
            with self.assertRaises(DiscoveryEvidenceError):
                parse_receipt(bad)

        reject(lambda p: p.update(scope="user"))
        reject(lambda p: p.update(credential_required=True))
        reject(lambda p: p.update(target_path=".other/skills"))
        reject(lambda p: p.update(host_version=None, host_version_status="probe_failed"))
        reject(lambda p: p["stages"][0].update(outcome="not_observed", reason="absent"))
        reject(lambda p: p.update(host="claude"))
        reject(lambda p: p["stages"][1].update(outcome="hold"))
        reject(lambda p: p["stages"][1].update(reason="absent"))
        reject(lambda p: p["stages"][2].update(outcome="observed", reason="listed"))
        reject(lambda p: p["stages"][2].update(reason="probe_unsupported"))
        reject(lambda p: p.update(cleanup="probe_temp_roots_left"))
        reject(lambda p: p.update(cleanup="nothing_created"))
        reject(lambda p: p["stages"][1].update(outcome="not_observed", reason="pack_not_installed"))
        unprobed = receipt_of(payload, "opencode", "user")
        self.assertEqual(unprobed["discovery_mechanism"], "none")
        bad = copy.deepcopy(unprobed)
        bad["cleanup"] = "probe_temp_roots_removed"
        with self.assertRaises(DiscoveryEvidenceError):
            parse_receipt(bad)

    def test_command_exit_code_and_payload_carry_the_probe_result(self):
        args = [
            "quality-evidence", "agent-skills", "--project-root", str(self.project),
            "--user-home", str(self.home), "--scope", "repo", "--probe-opencode", "--json",
        ]
        version = lambda host: ("observed", "1.19.0") if host == "opencode" else ("executable_missing", None)
        with patch("omh.coding.executor_readiness.agent_cli_version", side_effect=version), patch.object(
            probe, "run_listing", side_effect=lambda project, _: self.completed(self.listing(project=project))
        ), patch.object(asd.shutil, "which", return_value=self.executable):
            status, stdout, stderr = run_cli(args, output_json=False)
        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(row(payload, "opencode", "repo")["evidence_class"], "observed_through_discovered")
        self.assertEqual(payload["unobserved_probes"], [])
        with patch("omh.coding.executor_readiness.agent_cli_version", side_effect=version), patch.object(
            probe, "run_listing", return_value=self.completed(b"", 1)
        ), patch.object(asd.shutil, "which", return_value=self.executable):
            status, stdout, stderr = run_cli(args, output_json=False)
        self.assertEqual(status, 3, stderr)
        payload = json.loads(stdout)
        self.assertEqual(
            payload["unobserved_probes"], [{"host": "opencode", "scope": "repo", "reason": "probe_failed"}]
        )

    def test_live_discovery_needs_explicit_opt_in_and_repo_scope(self):
        with patch.object(probe, "run_listing", side_effect=AssertionError("implicit launch")):
            payload = evidence(self.project, self.home, version_probe=lambda host: ("observed", "1.0.0"))
            receipt = receipt_of(payload, "opencode", "repo")
            self.assertEqual(receipt["stages"][1]["reason"], "probe_disabled")
            self.assertEqual(receipt["cleanup"], "nothing_created")
            self.assertIn("--probe-opencode", format_agent_skills_evidence(payload))
            for options in (["--scope", "user"], ["--receipts", "previous.json"]):
                status, _, stderr = run_cli(
                    ["quality-evidence", "agent-skills", "--probe-opencode", *options], output_json=False,
                )
                self.assertEqual(status, 2)
                self.assertIn("requires a live repo scan", stderr)

    def test_project_binary_cannot_run_even_during_the_version_check(self):
        def version(host):
            self.assertNotEqual(host, "opencode")
            return "executable_missing", None

        with patch("omh.coding.executor_readiness.agent_cli_version", side_effect=version), patch.object(
            asd.shutil, "which", return_value=str(self.project / "opencode"),
        ), patch.object(probe, "run_listing", side_effect=AssertionError("project executable")):
            payload = build_agent_skills_evidence(
                project_root=self.project, user_home=self.home, scopes=("repo",), probe_opencode=True,
            )
        receipt = receipt_of(payload, "opencode", "repo")
        self.assertEqual(receipt["host_version_status"], "probe_failed")
        self.assertEqual(receipt["stages"][1]["reason"], "host_version_unobserved")

    def test_refuses_project_binary_and_unavailable_scratch_space(self):
        for executable in ("./opencode", str(self.project / "opencode"), self.executable):
            with self.subTest(executable=executable), patch.object(
                asd.shutil, "which", return_value=executable,
            ), patch.object(asd.tempfile, "mkdtemp", side_effect=OSError("full")) as create:
                payload = evidence(
                    self.project, self.home, probe_opencode=True, version_probe=lambda _: ("observed", "1.2.3"),
                )
                self.assertEqual(create.called, executable == self.executable)
                self.assertEqual(
                    payload["unobserved_probes"], [{"host": "opencode", "scope": "repo", "reason": "probe_setup_failed"}],
                )
                self.assertEqual(receipt_of(payload, "opencode", "repo")["cleanup"], "nothing_created")

    def test_refuses_an_unavailable_network_fence(self):
        with patch.object(probe, "prepare_diagnostic_analyzer_fence") as prepare, patch.object(
            probe, "start_owned_process", side_effect=AssertionError("unconfined launch"),
        ):
            prepare.return_value.command.return_value = None
            payload = self.run_observed_with_fence()
            stage = receipt_of(payload, "opencode", "repo")["stages"][1]
            self.assertEqual(stage["reason"], "probe_failed")
            self.assertIn("sandbox", stage["detail"])

    def run_observed_with_fence(self):
        with patch.object(asd.shutil, "which", return_value=self.executable):
            return evidence(
                self.project, self.home, scopes=("repo",), probe_opencode=True,
                version_probe=lambda _: ("observed", "1.19.0"),
            )

    def test_only_the_fenced_listing_receives_the_scrubbed_environment(self):
        fence = Mock(allow_network=False)
        fence.command.return_value = ("fenced",)
        fence.command_environment.side_effect = lambda env: env
        with patch.dict(os.environ, {"TEST_TOKEN": "private", "OPENCODE_CONFIG": "outside"}), patch.object(
            probe, "prepare_diagnostic_analyzer_fence", return_value=fence,
        ) as prepare, patch.object(probe, "start_owned_process", side_effect=OSError("recorded")) as spawn:
            self.run_observed_with_fence()
        project, executable, env = prepare.call_args.args
        self.assertFalse(project.exists())
        self.assertEqual(executable, self.executable)
        self.assertEqual(prepare.call_args.kwargs, {})
        fence.command.assert_called_once_with((executable, "debug", "skill"))
        spawn.assert_called_once_with(
            ("fenced",), cwd=project, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.assertNotIn("TEST_TOKEN", env)
        self.assertNotIn("OPENCODE_CONFIG", env)
        self.assertEqual(env["OPENCODE_DISABLE_DEFAULT_PLUGINS"], "1")
        for key in ("HOME", "USERPROFILE", "TMPDIR", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            self.assertTrue(Path(env[key]).is_relative_to(project))

    @requires_posix
    def test_owned_local_fixture_limits_output_and_reaps_timeouts(self):
        binary = self.home / "opencode"
        fence = Mock(allow_network=False)
        fence.command.side_effect = lambda argv: argv
        fence.command_environment.side_effect = lambda env: env
        with patch.object(probe, "prepare_diagnostic_analyzer_fence", return_value=fence):
            binary.write_text("#!/bin/sh\nprintf 123456789\n", encoding="utf-8")
            binary.chmod(0o700)
            with patch.object(probe, "OUTPUT_LIMIT", 5):
                status, output = probe.run_listing(self.project / "one", str(binary))
            self.assertEqual((status, output.data, output.truncated), (0, b"12345", True))
            binary.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
            with patch.object(probe, "TIMEOUT_SECONDS", 0.1), self.assertRaises(TimeoutError):
                probe.run_listing(self.project / "two", str(binary))


if __name__ == "__main__":
    unittest.main()

"""Operator/agent CLI fan-in contracts for #1296, #1290, and #1295."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from argparse import Namespace
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _assertions import FALSY, TRUTHY, assert_attributes, assert_contains, assert_excludes, assert_field_checks, assert_fields
from _cli_harness import cli_entry, cli_homes, run_cli
from _work_artifact_shape_payloads import WorkArtifactShapeSessionPayloads

from omh.commands.paired_run import cmd_coding_paired_run_dispatch  # noqa: E402
from omh.commands.quick_help import format_quick_help  # noqa: E402
from omh.coding.paired_run_execution import PairedRunExecutionReport  # noqa: E402
from omh.quality.paired_run_decision import build_paired_run_decision  # noqa: E402
from omh.runtime.critical_path_health_models import (  # noqa: E402
    CRITICAL_PATH_HEALTH_SCHEMA_VERSION,
    CriticalPathEvidenceGap,
    CriticalPathHealthProjection,
)
from omh.runtime.critical_path_health_source_models import CriticalPathHealthSourceResult  # noqa: E402
from omh.quality.paired_run_model import (  # noqa: E402
    ArmRole,
    ArmSpec,
    BehaviorVerdict,
    InfrastructureStatus,
    PairedRunRequest,
    RunResultInput,
    TaskSpec,
)


class RuntimeHealthFanInCliTests(unittest.TestCase):
    def test_fanout_health_uses_v2_with_explicit_source_gaps(self) -> None:
        record = CriticalPathHealthProjection(
            CRITICAL_PATH_HEALTH_SCHEMA_VERSION,
            "fanout", "frozen", "omh", (), None, (), (),
            (CriticalPathEvidenceGap("", "missing_worker_result"),),
        )
        source = CriticalPathHealthSourceResult("fanout-missing", (), record, (("", "missing_worker_result"),))
        with patch(
            "omh.commands.run_health.project_fanout_critical_path_health",
            return_value=source,
            create=True,
        ):
            status, stdout, stderr = run_cli(
                ["runtime", "health-summary", "--run-id", "fanout-missing", "--json"], output_json=False
            )

        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["schema_version"], "run_health_summary/v2")
        section = payload["critical_path_health"]
        self.assertIsNone(section["metrics"])
        self.assertEqual(section["evidence_gaps"], [{"code": "missing_worker_result", "task_id": ""}])

    def test_legacy_input_remains_supported_and_cannot_mix_with_run_id(self) -> None:
        legacy = {
            "schema_version": "run_health_input/v1",
            "run_id": "legacy-run",
            "owner": "codex",
            "observed_at_ms": 1000,
            "events": [],
            "efficiency_claim": {"direction": "unclaimed", "baseline_ref": "", "evaluator_ref": ""},
        }
        with TemporaryDirectory() as raw:
            path = Path(raw) / "health.json"
            path.write_text(json.dumps(legacy), encoding="utf-8")
            status, stdout, stderr = run_cli(["runtime", "health-summary", "--input", str(path), "--json"])
            with self.assertRaises(SystemExit) as raised:
                run_cli(["runtime", "health-summary", "--input", str(path), "--run-id", "fanout-1"])

        self.assertEqual(status, 0, stderr)
        self.assertEqual(json.loads(stdout)["schema_version"], "run_health_summary/v1")
        self.assertEqual(raised.exception.code, 2)


class RuntimeArtifactShowShapeCliTests(unittest.TestCase):
    def _status_payload(self) -> dict[str, object]:
        fixture = WorkArtifactShapeSessionPayloads()
        return fixture._status_payload(runtime_handoff=fixture._runtime_handoff_status())

    def _show_shape(self, artifact: str = "handoff_prompt", *, session: str = "", format: str = "") -> tuple[int, str, str]:
        argv = ["runtime", "artifacts", "show-shape"]
        if session:
            argv.extend(["--session-id", session])
        argv.extend(["--artifact-id", artifact, "--lens", "flow"])
        if format:
            argv.extend(["--format", format])
        return run_cli([*argv, "--json"], output_json=False)

    def test_show_shape_without_session_selects_latest_matching_session_and_defaults_ascii(self) -> None:
        statuses = {
            "ws-earlier": self._status_payload(),
            "ws-latest": self._status_payload(),
        }
        with patch(
            "omh.wrapper.sessions.list_wrapper_sessions",
            return_value=[
                {"session_id": "ws-latest", "updated_at": "2026-09-04T12:00:00+00:00"},
                {"session_id": "ws-earlier", "updated_at": "2026-09-04T11:00:00+00:00"},
            ],
        ), patch(
            "omh.wrapper.sessions.build_wrapper_session_status",
            side_effect=lambda _paths, session_id: statuses[session_id],
        ):
            status, stdout, stderr = self._show_shape()

        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["selected_session_id"], "ws-latest")
        self.assertEqual(payload["shape"]["format"], "ascii")
        self.assertNotIn("selected_session", payload)

    def test_show_shape_uses_selected_action_and_gates_mermaid(self) -> None:
        with patch(
            "omh.wrapper.sessions.build_wrapper_session_status",
            return_value=self._status_payload(),
        ):
            status, stdout, stderr = self._show_shape("handoff_prompt", session="wsession-shape", format="mermaid")

        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)
        assert_fields(self, payload, action="show_work_artifact_shape", selected_session_id="wsession-shape")
        self.assertEqual(payload["shape"]["availability"], "unavailable")
        self.assertEqual(payload["shape"]["reason"], "mermaid_capability_not_observed")

    def test_show_shape_fails_when_no_current_session_contains_the_artifact(self) -> None:
        with patch("omh.wrapper.sessions.list_wrapper_sessions", return_value=[]):
            status, _stdout, stderr = self._show_shape()

        self.assertEqual(status, 2)
        self.assertIn("no current wrapper session contains artifact", stderr)

    def test_show_shape_returns_explicit_unavailable_for_unknown_artifact(self) -> None:
        with patch(
            "omh.wrapper.sessions.build_wrapper_session_status",
            return_value=self._status_payload(),
        ):
            status, stdout, stderr = self._show_shape("missing", session="wsession-shape", format="ascii")

        self.assertEqual(status, 0, stderr)
        self.assertEqual(json.loads(stdout)["shape"]["reason"], "unknown_artifact_id")


class PairedRunDispatchCliTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(TemporaryDirectory()))
        tasks = (TaskSpec("task-a", "criteria-a", "a" * 64),)
        request = PairedRunRequest(
            "decision-cli", None,
            ArmSpec("baseline", "hermes", "model-base", ()),
            ArmSpec("variant", "hermes", "model-variant", ("skill-a",)),
            tasks, 2, 60, "revision-cli", "2026-09-04T00:00:00Z",
            tuple(
                RunResultInput(task.task_id, arm, InfrastructureStatus.NOT_OBSERVED, BehaviorVerdict.NOT_OBSERVED, None)
                for task in tasks
                for arm in ArmRole
            ),
        )
        self.decision = root / "decision.json"
        self.decision.write_text(build_paired_run_decision(request).to_json(), encoding="utf-8")

    def _dispatch(self, *flags: str) -> tuple[int, str, str]:
        return run_cli(["coding", "paired-run", "dispatch", "--decision", str(self.decision), *flags], output_json=False)

    def test_dry_run_returns_an_inert_operator_plan(self) -> None:
        status, stdout, stderr = self._dispatch("--dry-run", "--json")
        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)
        assert_field_checks(self, payload, dry_run=TRUTHY, launch_authorized=FALSY, approval="required")
        self.assertEqual(
            payload["budgets"],
            {
                "global_concurrency": 2,
                "executor_concurrency": {"hermes": 2},
                "provider_concurrency": {"local": 2},
                "local_bound": {"cost_units": 2, "seconds": 60},
                "provider_bound": {"cost_units": 2, "seconds": 60},
            },
        )
        self.assertEqual(
            payload["isolation"],
            {
                "shared_resource_mode": "serialize",
                "shared_resource_keys": [],
                "launch_waves": [0],
            },
        )
        self.assertEqual(len(payload["cells"]), 2)

    def test_confirmed_dispatch_calls_only_the_injected_runner_boundary(self) -> None:
        calls = []

        def runner(plan):
            calls.append(plan)
            return PairedRunExecutionReport(plan, ())

        stdout = StringIO()
        with redirect_stdout(stdout):
            status = cmd_coding_paired_run_dispatch(
                Namespace(decision=str(self.decision), dry_run=False, confirm_dispatch=True),
                runner_boundary=runner,
            )

        self.assertEqual(status, 0)
        self.assertEqual(len(calls), 1)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["launch_authorized"])
        self.assertEqual(payload["execution"], {"decision_id": "decision-cli", "fan_in_ready": False, "cells": []})

    def test_real_dispatch_requires_explicit_confirmation(self) -> None:
        status, _stdout, stderr = self._dispatch()
        self.assertEqual(status, 2)
        self.assertIn("--confirm-dispatch", stderr)

    def test_confirmed_cli_dispatch_without_task_source_fails_honestly(self) -> None:
        status, _stdout, stderr = self._dispatch("--confirm-dispatch")
        self.assertEqual(status, 2)
        self.assertIn("--task-file", stderr)


class CliEntryAndRecoveryTests(unittest.TestCase):
    def _run_omh(self, argv: list[str], **env: str) -> subprocess.CompletedProcess[str]:
        # These cases exercise entry-point argument handling. The pipe, PTY and
        # import tests below and in test_cli_fast_dispatch use fresh processes.
        with TemporaryDirectory() as raw:
            env.setdefault("OMH_HOME", str(Path(raw) / "omh"))
            env.setdefault("HERMES_HOME", str(Path(raw) / "hermes"))
            return cli_entry(argv, COLUMNS="80", NO_COLOR="1", **env)

    def _error(self, argv: list[str], *messages: str) -> subprocess.CompletedProcess[str]:
        done = self._run_omh(argv)
        self.assertEqual(done.returncode, 2, argv)
        for message in messages:
            self.assertIn(message, done.stderr, argv)
        return done

    def test_grouped_quick_help_fits_within_40_lines_at_80_columns(self) -> None:
        for argv in (["--help"], ["-h"], ["help"]):
            with self.subTest(argv=argv):
                done = self._run_omh(argv)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stderr, "")
                lines = done.stdout.splitlines()
                self.assertLessEqual(len(lines), 40)
                self.assertTrue(all(len(line) <= 80 for line in lines), f"line >80 cols in {argv}")
                self.assertIn("Getting started & TUI:", done.stdout)
                self.assertIn("Status & diagnostics:", done.stdout)
                self.assertIn("Workflows & control plane:", done.stdout)
                self.assertIn("--help-all", done.stdout)
                self.assertNotIn("--format text|json", done.stdout)

    def test_quick_help_survives_a_redirected_legacy_code_page(self) -> None:
        # Fresh processes: an in-process StringIO never encodes. `--scope user`
        # sends the same text through the full parser instead of the shortcut.
        source = Path(__file__).resolve().parents[1] / "src"
        base = {key: value for key, value in os.environ.items() if key != "PYTHONUTF8"}
        with TemporaryDirectory() as raw:
            base.update(PYTHONPATH=str(source), OMH_HOME=str(Path(raw) / "omh"), HERMES_HOME=str(Path(raw) / "hermes"))
            for encoding in ("cp949", "utf-8"):
                for argv in (["--help"], ["-h"], ["help"], ["--scope", "user", "--help"]):
                    with self.subTest(encoding=encoding, argv=argv):
                        done = subprocess.run(
                            [sys.executable, "-P", "-m", "omh.cli", *argv],
                            capture_output=True, env={**base, "PYTHONIOENCODING": encoding}, timeout=60,
                        )
                        self.assertEqual(done.returncode, 0, done.stderr)
                        self.assertEqual(done.stderr, b"")
                        self.assertEqual(done.stdout.decode(encoding).splitlines(), format_quick_help().splitlines())
        self.assertTrue(format_quick_help().isascii())

    def test_full_inventory_help_lists_commands_and_aliases(self) -> None:
        for argv in (["--help-all"], ["help", "--all"]):
            with self.subTest(argv=argv):
                done = self._run_omh(argv)
                self.assertEqual(done.returncode, 0, done.stderr)
                for command in ("hud", "status", "model-chains", "model", "img-summary", "capability-policy", "conformance"):
                    self.assertIn(command, done.stdout)

    def test_omh_help_subcommand_and_typo_recovery(self) -> None:
        hud_help = self._run_omh(["help", "hud"])
        self.assertEqual(hud_help.returncode, 0, hud_help.stderr)
        self.assertIn("--graph", hud_help.stdout)

        self._error(["help", "doctr"], "Did you mean: doctor")

    def test_typo_recovery_suggestions_are_narrowly_scoped(self) -> None:
        bad_cmd = self._error(["doctr"], "invalid choice: 'doctr'", "Did you mean: doctor")
        self.assertNotIn("achievements", bad_cmd.stderr)
        self._error(["doctor", "--jsn"], "omh doctor: error: unrecognized arguments: --jsn", "Did you mean: --json?")

    def test_incomplete_command_groups_give_scoped_help(self) -> None:
        self._error(["capability-policy"], "missing subcommand", "status, disable, enable, default-build-owner, pr-delivery")
        self._error(["conformance"], "missing subcommand", "check")

    def test_theme_list_flag_and_hud_status_help_parity(self) -> None:
        themes = self._run_omh(["theme", "--list"])
        self.assertEqual(themes.returncode, 0, themes.stderr)
        self.assertIn("OMH TUI themes", themes.stdout)

        self._error(["theme", "status", "--list"], "unrecognized arguments: --list")
        self._error(["theme", "--list", "status"], "--list cannot be combined")

        hud_help = self._run_omh(["hud", "--help"])
        status_help = self._run_omh(["status", "--help"])
        self.assertEqual(hud_help.returncode, 0)
        self.assertEqual(status_help.returncode, 0)
        self.assertEqual(
            " ".join(status_help.stdout.replace("omh status", "omh hud").split()),
            " ".join(hud_help.stdout.split()),
        )

    def test_unambiguous_global_options_before_or_after_and_negative_double_dash(self) -> None:
        with TemporaryDirectory() as shared:
            shared_env = {"OMH_HOME": str(Path(shared) / "omh"), "HERMES_HOME": str(Path(shared) / "hermes")}
            before = self._run_omh(["--pretty", "hud", "--json"], **shared_env)
            after = self._run_omh(["hud", "--json", "--pretty"], **shared_env)
        self.assertEqual(before.returncode, 0, before.stderr)
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertEqual(after.stdout, before.stdout)

        # Subcommand-owned --scope is NOT hoisted; `install --scope repo` requires `--target agents`.
        self._error(["install", "--scope", "repo"], "--target agents")

        # `--` stops option parsing and global hoisting.
        neg_help = self._error(["--", "--help"])
        self.assertRegex(neg_help.stderr, r"invalid choice: '(?:--|--help)'")
        self.assertNotIn("Did you mean", neg_help.stderr)
        self.assertEqual(neg_help.stdout, "")
        self.assertNotIn("Did you mean", self._error(["doctor", "--", "--jsn"]).stderr)
        self._error(["doctor", "--", "--pretty"], "unrecognized arguments")

        # Bare flags cannot be combined with subcommands (before or after).
        self._error(["--profile", "work", "doctor"], "cannot be combined")
        self._error(["doctor", "--new"], "unrecognized arguments: --new")

    def test_mixed_global_local_parser_parity_order_boundaries_and_abbreviations(self) -> None:
        from omh.commands.fast_dispatch import build_fast_parser, hoist_unambiguous_global_options, registrar_for
        from omh.commands.main import build_parser

        full = build_parser()

        # 1. Preceding global option + subcommand-owned --scope (parser-only; never executes install).
        install_argv = ["--omh-home", "/tmp/omh-fixture", "install", "--scope", "repo", "--target", "agents"]
        install_fast = build_fast_parser(registrar_for(["install"]))
        full_install_norm = hoist_unambiguous_global_options(install_argv, full)
        fast_install_norm = hoist_unambiguous_global_options(install_argv, install_fast)
        self.assertEqual(full_install_norm, install_argv)
        self.assertEqual(fast_install_norm, install_argv)
        full_install_ns = full.parse_args(full_install_norm)
        fast_install_ns = install_fast.parse_args(fast_install_norm)
        self.assertEqual(vars(fast_install_ns), vars(full_install_ns))
        self.assertEqual(full_install_ns.omh_home, "/tmp/omh-fixture")
        self.assertIsNone(full_install_ns.scope)
        assert_attributes(self, full_install_ns, agents_scope="repo", target="agents")

        # 2. Repeated global option preserves left-to-right order (/tmp/last wins).
        hud_argv = ["--omh-home", "/tmp/first", "hud", "--omh-home", "/tmp/last", "--json"]
        hud_fast = build_fast_parser(registrar_for(["hud"]))
        full_hud_norm = hoist_unambiguous_global_options(hud_argv, full)
        fast_hud_norm = hoist_unambiguous_global_options(hud_argv, hud_fast)
        self.assertEqual(full_hud_norm, ["--omh-home", "/tmp/first", "--omh-home", "/tmp/last", "hud", "--json"])
        self.assertEqual(fast_hud_norm, full_hud_norm)
        full_hud_ns = full.parse_args(full_hud_norm)
        fast_hud_ns = hud_fast.parse_args(fast_hud_norm)
        self.assertEqual(vars(fast_hud_ns), vars(full_hud_ns))
        self.assertEqual(full_hud_ns.omh_home, "/tmp/last")
        self.assertTrue(full_hud_ns.json)

        # 3. Nested subcommand with global options before, between, and after.
        nested_cases = [
            (["--omh-home", "/tmp/fixture", "--pretty", "runtime", "status"], "runtime"),
            (["runtime", "--omh-home", "/tmp/fixture", "status", "--pretty"], "runtime"),
            (["runtime", "status", "--omh-home", "/tmp/fixture", "--pretty"], "runtime"),
            (
                ["--omh-home", "/tmp/fixture", "auto-resume", "shell", "install", "--shell", "bash", "--dry-run"],
                "auto-resume",
            ),
            (
                ["auto-resume", "shell", "install", "--shell", "bash", "--dry-run", "--omh-home", "/tmp/fixture"],
                "auto-resume",
            ),
        ]
        for argv, top_cmd in nested_cases:
            with self.subTest(argv=argv):
                fast_parser = build_fast_parser(registrar_for([top_cmd]))
                full_ns = full.parse_args(hoist_unambiguous_global_options(argv, full))
                fast_ns = fast_parser.parse_args(hoist_unambiguous_global_options(argv, fast_parser))
                self.assertEqual(vars(fast_ns), vars(full_ns))
                self.assertEqual(full_ns.omh_home, "/tmp/fixture")

        # 4. `--` boundary after valued global option must not consume `--` or hoist beyond `--`.
        boundary_argv = ["doctor", "--omh-home", "--", "--pretty"]
        doctor_fast = build_fast_parser(registrar_for(["doctor"]))
        self.assertEqual(hoist_unambiguous_global_options(boundary_argv, full), boundary_argv)
        self.assertEqual(hoist_unambiguous_global_options(boundary_argv, doctor_fast), boundary_argv)
        self._error(boundary_argv)
        self._error(["--omh-home", "--", "--help"])

        # 5. Scoped typo after preceding valued global option (and nested intervening global).
        self._error(
            ["--omh-home", "/tmp/fixture", "doctor", "--jsn"],
            "omh doctor: error: unrecognized arguments: --jsn", "Did you mean: --json?",
        )
        self._error(
            ["auto-resume", "--omh-home", "/tmp/fixture", "shell", "install", "--shll", "bash"],
            "omh auto-resume shell: error: unrecognized arguments: --shll", "Did you mean: --shell",
        )

        # 6. Accepted legacy prefixes keep their original scope; only exact
        # global names can gain the new after-command placement.
        abbreviated_install = ["--omh", "/tmp/fixture", "install", "--sc", "repo", "--target", "agents"]
        self.assertEqual(hoist_unambiguous_global_options(abbreviated_install, full), abbreviated_install)
        for parser in (full, install_fast):
            parsed = parser.parse_args(hoist_unambiguous_global_options(abbreviated_install, parser))
            assert_attributes(self, parsed, omh_home="/tmp/fixture", agents_scope="repo")
        for argv in (["--pret", "hud", "--js"], ["hud", "--js"]):
            with self.subTest(argv=argv):
                done = self._run_omh(argv)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIsInstance(json.loads(done.stdout), dict)
        for argv in (["doctor", "--omh", "/tmp/fixture"], ["hud", "--pret"], ["--p", "fixture", "hud"]):
            with self.subTest(argv=argv):
                self._error(argv)

        # 7. Hoisting must not supply a missing option value or join two
        # groups of values around a variable-length option.
        missing_value = ["install", "--target", "--omh-home", "/tmp/fixture", "agents"]
        varargs = ["coding", "run", "--goal", "first", "--pretty", "second"]
        coding_fast = build_fast_parser(registrar_for(["coding"]))
        for parser, argv in ((full, missing_value), (install_fast, missing_value), (full, varargs), (coding_fast, varargs)):
            with self.subTest(argv=argv, parser=parser):
                self.assertEqual(hoist_unambiguous_global_options(argv, parser), argv)


class CliOutputAndFormatTests(unittest.TestCase):
    def _homes(self) -> tuple[Path, list[str]]:
        root = Path(self.enterContext(TemporaryDirectory()))
        omh_home, hermes_home = root / ".omh", root / ".hermes"
        hermes_home.mkdir(parents=True, exist_ok=True)
        return omh_home, cli_homes(omh_home, hermes_home)

    @staticmethod
    def _env(**overrides: str) -> dict[str, str]:
        tests = Path(__file__).resolve().parent
        return {**os.environ, "PYTHONPATH": os.pathsep.join((str(tests.parent / "src"), str(tests))), **overrides}

    def _run_omh(self, argv: list[str], **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-P", "-m", "omh.cli", *argv], capture_output=True, text=True, env=self._env(**env),
        )

    def _stdout(self, argv: list[str], **env: str) -> str:
        done = self._run_omh(argv, **env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def _run_omh_pty(self, argv: list[str], **env: str) -> str:
        import pty
        import select

        master, slave = pty.openpty()
        chunks: list[bytes] = []
        try:
            with subprocess.Popen(
                [sys.executable, "-P", "-m", "omh.cli", *argv],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                env=self._env(COLUMNS="80", LINES="24", TERM="xterm-256color", **env),
                close_fds=True,
            ) as proc:
                os.close(slave)
                slave = -1
                deadline = time.monotonic() + 60.0
                try:
                    while True:
                        if time.monotonic() > deadline:
                            self.fail(f"omh {argv!r} did not finish on the pty within 60 s")
                        ready, _, _ = select.select([master], [], [], 5.0)
                        if not ready:
                            if proc.poll() is not None:
                                break
                            continue
                        try:
                            data = os.read(master, 4096)
                        except OSError:
                            break
                        if not data:
                            break
                        chunks.append(data)
                    code = proc.wait(timeout=15)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)
        finally:
            if slave >= 0:
                os.close(slave)
            os.close(master)
        out = b"".join(chunks).decode("utf-8", errors="replace").replace("\r\n", "\n")
        self.assertEqual(code, 0, out)
        return out

    def test_legacy_json_commands_keep_pipe_json_and_support_tty_summary_and_flags(self) -> None:
        omh_home, base = self._homes()

        # 1. Unflagged pipe remains JSON with exact schemas.
        harness_payload = json.loads(self._stdout(["harness", "list"]))
        self.assertEqual(harness_payload.get("schema_version"), "harness_list/v1")
        self.assertIn("harnesses", harness_payload)

        loop = [*base, "loop", "status"]
        runtime = [*base, "runtime", "status"]
        self.assertEqual(json.loads(self._stdout(loop)), {"invalid_loops": [], "loops": []})
        runtime_payload = json.loads(self._stdout(runtime))
        self.assertEqual(runtime_payload.get("schema_version"), 1)
        self.assertIn("runtime_dir", runtime_payload)
        self.assertIsNone(runtime_payload.get("state"))

        # 2. Explicit --format text works on pipes and contains no ANSI.
        for argv, marker in (
            (["harness", "list", "--format", "text"], "catalog; not observed runtime runs"),
            ([*loop, "--format", "text"], "No loop cycles recorded"),
            ([*runtime, "--format", "text"], "not initialized"),
        ):
            with self.subTest(argv=argv):
                stdout = self._stdout(argv)
                self.assertNotIn("\033[", stdout)
                self.assertIn(marker, " ".join(stdout.split()))

        # 3. Conflicting --json and --format text fails with exit 2.
        conflict = self._run_omh(["harness", "list", "--json", "--format", "text"])
        self.assertEqual(conflict.returncode, 2)
        self.assertIn("--json and --format text cannot be used together", conflict.stderr)

        # 4. OMH_OUTPUT=text / OMH_OUTPUT=json / OMH_JSON_PRETTY=1 env precedence.
        self.assertIn("OMH runtime status", self._stdout(runtime, OMH_OUTPUT="text"))
        self.assertIn('\n  "schema_version": 1', self._stdout([*runtime, "--json"], OMH_JSON_PRETTY="1"))

        # 5. Populated loop & runtime state render cleanly in text and preserve JSON.
        started = self._stdout(
            [
                *base,
                "loop",
                "start",
                "--loop-id",
                "loop-d12-check",
                "--goal-summary",
                "Verify D12 populated loop status",
                "--goal-reframe",
                "Verify D12 populated loop status",
                "--criterion",
                "Status renders cleanly",
                "--allow-unloopable",
            ]
        )
        self.assertEqual(json.loads(started)["loop"]["loop_id"], "loop-d12-check")
        (omh_home / "runtime").mkdir(parents=True, exist_ok=True)
        (omh_home / "runtime" / "state.json").write_text(
            json.dumps({"active_run_id": "run-d12-check"}),
            encoding="utf-8",
        )

        self.assertIn("loop-d12-check", self._stdout([*loop, "--format", "text"]))
        one = self._stdout([*loop, "--loop", "loop-d12-check", "--format", "text"])
        assert_contains(self, one, "loop-d12-check", "Completion claim allowed")
        self.assertIn("run-d12-check", self._stdout([*runtime, "--format", "text"]))

        # 6. Unknown harness includes actionable recovery hint.
        unknown = self._run_omh(["harness", "inspect", "does-not-exist"])
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("omh harness list", unknown.stderr)
        self.assertIn("omh harness inspect --help", unknown.stderr)

        # 7. PTY interactive stdout defaults to human text; --json / OMH_OUTPUT=json switch to JSON.
        if hasattr(os, "openpty"):
            for argv, expected in (
                (["harness", "list"], "OMH built-in harnesses"),
                (loop, "OMH loop status"),
                (runtime, "OMH runtime status"),
            ):
                with self.subTest(pty_argv=argv):
                    self.assertIn(expected, self._run_omh_pty(argv, NO_COLOR="1"))

            out_json = self._run_omh_pty([*runtime, "--json"])
            self.assertEqual(json.loads(out_json)["schema_version"], 1)
            out_env = self._run_omh_pty(loop, OMH_OUTPUT="json")
            self.assertIn("loop-d12-check", json.loads(out_env)["loops"][0]["loop_id"])

    def test_human_outputs_wrap_at_60_80_120_and_emit_no_ansi_on_pipes(self) -> None:
        from omh.tui.width import cell_width

        _, base = self._homes()

        commands = [
            [*base, "doctor"],
            [*base, "quickstart"],
            [*base, "probe"],
            ["capabilities", "summary"],
            ["harness", "list", "--format", "text"],
            [*base, "loop", "status", "--format", "text"],
            [*base, "runtime", "status", "--format", "text"],
        ]
        for width in (60, 80, 120):
            for argv in commands:
                with self.subTest(width=width, argv=argv):
                    done = self._run_omh(argv, COLUMNS=str(width))
                    self.assertIn(done.returncode, (0, 1), done.stderr)
                    self.assertNotIn("\033[", done.stdout)
                    for line in done.stdout.splitlines():
                        self.assertLessEqual(
                            cell_width(line),
                            width,
                            f"Line exceeded {width} cells: {line!r}",
                        )

    def test_broken_pipe_exits_quietly_without_traceback(self) -> None:
        with subprocess.Popen(
            [sys.executable, "-P", "-m", "omh.cli", "capabilities", "summary"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self._env(),
        ) as proc:
            try:
                assert proc.stdout is not None
                assert proc.stderr is not None
                proc.stdout.read(16)
                proc.stdout.close()
                _out, stderr_bytes = proc.communicate(timeout=30)
                code = proc.returncode
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
        stderr_text = stderr_bytes.decode("utf-8", errors="replace")
        assert_excludes(self, stderr_text, "BrokenPipeError", "Traceback")
        self.assertIn(code, (0, 141, -13))


if __name__ == "__main__":
    unittest.main()

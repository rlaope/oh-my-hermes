"""`omh setup` without a person: it asks nothing, records no choice, and refuses `--interactive` before any change."""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()

from omh.commands import setup as setup_cmd  # noqa: E402
from omh.commands.language import tr  # noqa: E402
from omh.commands.main import main  # noqa: E402
from omh.maintenance.update_check import (  # noqa: E402
    DEFAULT_UPDATE_CHECK_MODE,
    read_update_check_policy,
    update_check_policy_recorded,
)

class NonInteractiveRunTests(unittest.TestCase):
    """`--yes`, `--json`, and a run without a terminal record no choice nobody made."""

    def _base(self, root: Path) -> list[str]:
        return ["--omh-home", str(root / ".omh"), "--hermes-home", str(root / ".hermes")]

    def _assert_no_update_check_answer(self, root: Path) -> None:
        paths = setup_cmd._paths(
            argparse.Namespace(omh_home=str(root / ".omh"), hermes_home=str(root / ".hermes"), scope=None)
        )
        self.assertFalse(update_check_policy_recorded(paths))
        profile = json.loads(paths.setup_profile_path.read_text(encoding="utf-8"))
        self.assertNotIn("update_check", profile)
        self.assertEqual(read_update_check_policy(paths)["mode"], DEFAULT_UPDATE_CHECK_MODE)

    def test_yes_run_prints_the_apply_phase_only(self) -> None:
        with TemporaryDirectory() as tmp:
            status, stdout, stderr = run_cli(self._base(Path(tmp)) + ["setup", "--yes"], output_json=False)
            self.assertEqual(status, 0, stderr)
            self.assertIn(tr("en", "step_install_skills"), stdout)
            self._assert_no_update_check_answer(Path(tmp))

    def test_json_run_prints_no_headings(self) -> None:
        with TemporaryDirectory() as tmp:
            status, stdout, stderr = run_cli(self._base(Path(tmp)) + ["setup", "--json"], output_json=True)
            self.assertEqual(status, 0, stderr)
            self._assert_no_update_check_answer(Path(tmp))

    def test_plain_run_without_a_terminal_prints_no_headings(self) -> None:
        with TemporaryDirectory() as tmp:
            status, stdout, stderr = run_cli(self._base(Path(tmp)) + ["setup"], output_json=False)
            self.assertEqual(status, 0, stderr)
            self._assert_no_update_check_answer(Path(tmp))

    def _run_with_stdin(self, stdin, args: list[str]) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(os.environ), patch.object(sys, "stdin", stdin), redirect_stdout(stdout), redirect_stderr(stderr):
            os.environ.pop("OMH_OUTPUT", None)
            status = main(args)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_interactive_without_a_terminal_refuses_before_any_change(self) -> None:
        with open(os.devnull, encoding="utf-8") as devnull:
            for label, stdin in (("closed", None), ("devnull", devnull)):
                with self.subTest(stdin=label), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    status, stdout, stderr = self._run_with_stdin(
                        stdin, self._base(root) + ["setup", "--interactive", "--no-menubar"]
                    )
                    refusal = json.loads(stdout)
                    self.assertEqual(status, 1)
                    self.assertTrue(refusal["refused"])
                    self.assertEqual(refusal["refusal_reason"], "interactive_requires_terminal")
                    next_command = shlex.join(
                        ["omh", *self._base(root), "setup", "--no-menubar", "--no-interactive", "--json"]
                    )
                    self.assertEqual(refusal["next_command"], next_command)
                    self.assertIn(tr("en", "setup_interactive_needs_terminal", command=next_command), stderr)
                    paths = setup_cmd._paths(
                        argparse.Namespace(omh_home=str(root / ".omh"), hermes_home=str(root / ".hermes"), scope=None)
                    )
                    self.assertFalse(update_check_policy_recorded(paths))
                    self.assertFalse(paths.setup_profile_path.exists())

    def test_the_refusal_names_the_same_command_with_the_wizard_swapped_out(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "a dir with spaces"
            argv = [
                *self._base(root),
                "setup",
                "--model-setup",
                "--scope",
                "project",
                "--profile-pack",
                "engineering-delivery",
                "--inter",
                "--no-menubar",
            ]
            status, stdout, _stderr = self._run_with_stdin(None, argv)
            self.assertEqual(status, 1)
            next_command = json.loads(stdout)["next_command"]
            self.assertEqual(
                shlex.split(next_command),
                [
                    "omh",
                    *self._base(root),
                    "setup",
                    "--model-setup",
                    "--scope",
                    "project",
                    "--profile-pack",
                    "engineering-delivery",
                    "--no-menubar",
                    "--no-interactive",
                    "--json",
                ],
            )

    def test_the_refusal_prints_only_the_line_to_a_person_at_a_terminal(self) -> None:
        class _TerminalOut(io.StringIO):
            def isatty(self) -> bool:
                return True

        with TemporaryDirectory() as tmp:
            stdout, stderr = _TerminalOut(), io.StringIO()
            with patch.dict(os.environ), patch.object(sys, "stdin", None), redirect_stdout(stdout), redirect_stderr(stderr):
                os.environ.pop("OMH_OUTPUT", None)
                status = main(self._base(Path(tmp)) + ["setup", "--interactive", "--no-menubar"])
            self.assertEqual(status, 1)
            self.assertEqual(stdout.getvalue(), "")
            self.assertIn("needs a terminal on stdin", stderr.getvalue())

    def test_plain_run_with_closed_stdin_keeps_the_non_interactive_path(self) -> None:
        with TemporaryDirectory() as tmp:
            status, stdout, stderr = self._run_with_stdin(None, self._base(Path(tmp)) + ["setup", "--skip-test"])
            self.assertEqual(status, 0, stderr)
            self._assert_no_update_check_answer(Path(tmp))


if __name__ == "__main__":
    unittest.main()

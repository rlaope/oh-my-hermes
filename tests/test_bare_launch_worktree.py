"""Tests for bare `omh -w` / `--worktree` passthrough and exit-code lifecycle."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from omh.commands import bare_launch
from omh.commands.bare_launch import (
    _auto_resume_applies,
    _claim_dropped_session,
    _fallback_environment,
    _hermes_passthrough_argv,
    _relaunch_argv,
    bare_launch_args,
    run_bare_launch,
)
from omh.commands.fast_dispatch import run_command
from omh.commands.main import build_parser, format_quick_help
from omh.paths import resolve_paths
from omh.tui import app as tui_app
from omh.tui.launch import (
    CLOSED_EXIT,
    SESSION_FILE_ENV,
    TUI_LAUNCH_ENV_NAMES,
    WORKTREE_LAUNCH_ENV,
    omh_tui_environment,
)


class BareLaunchWorktreeParserTests(unittest.TestCase):
    def test_worktree_flag_parses_identically_in_bare_and_full_parsers(self) -> None:
        for argv, expected in (
            ([], None),
            (["-w"], True),
            (["--worktree"], True),
            (["-w", "-p", "work"], True),
            (["--worktree", "--new"], True),
        ):
            with self.subTest(argv=argv):
                light = bare_launch_args(argv)
                full = build_parser().parse_args(argv)
                self.assertIsNotNone(light)
                self.assertEqual(light.tui_worktree, expected)
                self.assertEqual(full.tui_worktree, expected)

    def test_worktree_with_subcommand_is_not_bare_and_is_refused(self) -> None:
        for argv in (["-w", "doctor"], ["--worktree", "doctor"]):
            with self.subTest(argv=argv):
                self.assertIsNone(bare_launch_args(argv))
                parsed = build_parser().parse_args(argv)
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    code = run_command(parsed, argv)
                self.assertEqual(code, 2)
                self.assertIn("--worktree", stderr.getvalue())

    def test_worktree_refuses_resume_and_continue(self) -> None:
        for argv in (
            ["-w", "--resume", "sess-1"],
            ["--worktree", "-r"],
            ["-w", "--continue"],
            ["--worktree", "-c", "notes"],
        ):
            with self.subTest(argv=argv):
                args = bare_launch_args(argv)
                self.assertIsNotNone(args)
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    code = run_bare_launch(args)
                self.assertEqual(code, 2)
                self.assertIn("--worktree", stderr.getvalue())

    def test_quick_help_mentions_worktree_flag(self) -> None:
        self.assertIn("-w/--worktree", format_quick_help())


class BareLaunchWorktreeLifecycleTests(unittest.TestCase):
    def test_passthrough_argv_forwards_worktree(self) -> None:
        args = bare_launch_args(["-w", "-p", "work"])
        self.assertIsNotNone(args)
        self.assertEqual(_hermes_passthrough_argv(args, tui=True), ["--profile", "work", "--tui", "--worktree"])
        self.assertEqual(_hermes_passthrough_argv(args, tui=False), ["--profile", "work", "--worktree"])

    def test_worktree_disables_auto_resume_and_claim(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = resolve_paths(str(root / "omh"), str(root / "hermes"))
            args = bare_launch_args(["-w"])
            self.assertIsNotNone(args)
            with patch("omh.maintenance.auto_resume_state.auto_resume_enabled", return_value=True):
                self.assertFalse(_auto_resume_applies(args, paths))
            self.assertEqual(_claim_dropped_session(args, paths), "")

    def test_relaunch_argv_omits_worktree(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = bare_launch_args(["-w", "--omh-home", str(root / "omh"), "--hermes-home", str(root / "hermes"), "-p", "work"])
            self.assertIsNotNone(args)
            with patch.object(bare_launch, "_nothing_said", return_value=False):
                argv = _relaunch_argv(args, ("sess-1", str(root / "hermes"), ()))
            self.assertNotIn("-w", argv)
            self.assertNotIn("--worktree", argv)
            self.assertEqual(
                argv,
                ["--omh-home", str(root / "omh"), "--hermes-home", str(root / "hermes"), "--profile", "work", "--resume", "sess-1"],
            )

    def test_relaunch_argv_keeps_worktree_for_a_new_session(self) -> None:
        # Nothing said before the update (or no session recorded): the relaunch opens a new session, which must
        # land in a new worktree again rather than in the checkout `omh -w` was started from.
        args = bare_launch_args(["-w", "-p", "work"])
        self.assertIsNotNone(args)
        self.assertEqual(_relaunch_argv(args, ("", "", ())), ["--profile", "work", "--worktree"])
        with patch.object(bare_launch, "_nothing_said", return_value=True):
            self.assertEqual(_relaunch_argv(args, ("sess-1", "/h", ())), ["--profile", "work", "--worktree"])
        plain = bare_launch_args(["-p", "work"])
        self.assertIsNotNone(plain)
        self.assertEqual(_relaunch_argv(plain, ("", "", ())), ["--profile", "work"])

    def test_worktree_launch_env_contract(self) -> None:
        self.assertIn(WORKTREE_LAUNCH_ENV, TUI_LAUNCH_ENV_NAMES)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_wt = omh_tui_environment(
                {WORKTREE_LAUNCH_ENV: "stale"},
                python=sys.executable,
                site=str(root),
                omh_home=root / "omh",
                fallback_sentinel=root / "fallback",
                session_file=root / "session",
                worktree=True,
            )
            self.assertEqual(env_wt.get(WORKTREE_LAUNCH_ENV), "1")

            env_plain = omh_tui_environment(
                {WORKTREE_LAUNCH_ENV: "1"},
                python=sys.executable,
                site=str(root),
                omh_home=root / "omh",
                fallback_sentinel=root / "fallback",
                session_file=root / "session",
                worktree=False,
            )
            self.assertNotIn(WORKTREE_LAUNCH_ENV, env_plain)

        with patch.dict(os.environ, {WORKTREE_LAUNCH_ENV: "1"}):
            self.assertNotIn(WORKTREE_LAUNCH_ENV, _fallback_environment(scrub=False))

    def test_tui_app_returns_0_on_clean_worktree_exit_and_closed_exit_otherwise(self) -> None:
        class FakeClient:
            def close(self, **_kwargs) -> None:
                return None

        class FakeTerminal:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def query_background(self):
                return (None, b"", 1)

        class FakeApp:
            farewell = ""
            client = None
            stored_id = "sess-1"

            def __init__(self, *_args, **_kwargs) -> None:
                self.terminal = FakeTerminal()

            def announce_graphics(self, *_args, **_kwargs) -> None:
                return None

            def adopt_background(self, *_args, **_kwargs) -> None:
                return None

            def clear_launch_screen(self, *_args, **_kwargs) -> None:
                return None

            def startup(self, **_kwargs) -> None:
                return None

            def run(self, *_args, **_kwargs) -> int:
                return 0

        class FakeWait:
            def __init__(self, *_args, **_kwargs) -> None:
                self.phase = ""

            def left(self) -> float:
                return 1.0

            def done(self) -> None:
                return None

        class FakeReady:
            payload: dict[str, object] = {}

        with TemporaryDirectory() as tmp:
            session_file = Path(tmp) / "omh-session.json"
            with (
                patch.object(tui_app, "_LaunchWait", FakeWait),
                patch.object(tui_app, "_open_session", return_value=(FakeClient(), FakeReady())),
                patch.object(tui_app, "App", FakeApp),
                patch.object(tui_app, "initial_theme", return_value=None),
                patch.object(tui_app, "watch_pulse_home", return_value=None),
            ):
                self.assertEqual(
                    tui_app._run(
                        FakeClient(),
                        {SESSION_FILE_ENV: str(session_file)},
                        tui_app._Told(io.StringIO()),
                        lambda: FakeTerminal(),
                        lambda *_a: None,
                        lambda *_a: FakeClient(),
                    ),
                    CLOSED_EXIT,
                )
                self.assertEqual(
                    tui_app._run(
                        FakeClient(),
                        {SESSION_FILE_ENV: str(session_file), WORKTREE_LAUNCH_ENV: "1"},
                        tui_app._Told(io.StringIO()),
                        lambda: FakeTerminal(),
                        lambda *_a: None,
                        lambda *_a: FakeClient(),
                    ),
                    0,
                )

    @unittest.skipIf(os.name == "nt", "fixture executable uses a POSIX shebang")
    def test_launch_hermes_tui_passes_worktree_env_and_prints_exit_card(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            record = root / "child.json"
            hermes = root / "hermes"
            hermes.write_text(
                f"#!{sys.executable}\nimport json, os, sys\n"
                f"with open({str(record)!r}, 'w') as out:\n"
                "    json.dump({'wt': os.environ.get('OMH_TUI_WORKTREE_LAUNCH'), 'argv': sys.argv[1:]}, out)\n",
                encoding="utf-8",
            )
            hermes.chmod(0o755)
            omh_home = root / "omh"
            hermes_home = root / "hermes_home"
            omh_home.mkdir()
            hermes_home.mkdir()
            args = bare_launch_args(["-w", "--omh-home", str(omh_home), "--hermes-home", str(hermes_home)])
            self.assertIsNotNone(args)
            card_calls: list[int] = []
            stdout = io.StringIO()
            stdout.isatty = lambda: True  # type: ignore[method-assign]
            with (
                patch("shutil.which", return_value=str(hermes)),
                patch.object(bare_launch, "stdin_is_tty", return_value=True),
                patch.object(bare_launch, "_run_startup_update_check"),
                patch.object(bare_launch, "_omh_tui_blocker", return_value=""),
                patch.object(bare_launch, "_own_runtime_home", return_value=None),
                patch.object(
                    bare_launch,
                    "_print_exit_card",
                    side_effect=lambda *_a, **_kw: card_calls.append(_a[4]),
                ),
                redirect_stdout(stdout),
            ):
                code = bare_launch._launch_hermes_tui(args)
            self.assertEqual(code, 0)
            self.assertEqual(card_calls, [0])
            recorded = json.loads(record.read_text(encoding="utf-8"))
            self.assertEqual(recorded["wt"], "1")
            self.assertEqual(recorded["argv"], ["--tui", "--worktree"])


if __name__ == "__main__":
    unittest.main()

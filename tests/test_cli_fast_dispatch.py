"""`omh <subcommand>` builds only that subcommand's parser, and reads argv exactly as the full parser does.

`omh.commands.fast_dispatch` maps each subcommand to the module that registers
it. These tests hold that map to `build_parser()`: the same names, each
building the same subparser, and the fast path landing on the same handler with
the same parsed values, so a new subcommand added to `build_parser()` without a
row here fails the first test rather than quietly taking the slow path.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import unittest

import _load_local_omh  # noqa: F401

from omh.commands.bare_launch import add_top_level_options  # noqa: E402
from omh.commands.fast_dispatch import SUBCOMMAND_REGISTRARS, build_fast_parser, registrar_for  # noqa: E402
from omh.commands.main import build_parser  # noqa: E402

# `status` is an alias `build_parser()` defines inline (it reuses `cmd_hud`); it
# has no registrar of its own and keeps taking the full parser.
INLINE_SUBCOMMANDS = frozenset({"status"})


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return dict(action.choices)


def _shape(parser: argparse.ArgumentParser) -> list[object]:
    """Compare argument order, validation, exclusive groups and bound handlers recursively."""
    # Some registrars create a fresh local handler for each parser.
    defaults = {key: getattr(value, "__code__", value) for key, value in parser._defaults.items()}
    shape: list[object] = [("defaults", defaults)]
    for group in parser._mutually_exclusive_groups:
        shape.append(("exclusive", group.required, tuple(a.dest for a in group._group_actions)))
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            shape.append(("sub", action.dest, action.required, tuple(action.choices),
                          {name: _shape(sub) for name, sub in action.choices.items()}))
        else:
            shape.append((tuple(action.option_strings), action.dest, action.nargs, action.choices, repr(action.default),
                          action.help, type(action).__name__, action.type, action.required, action.const, action.metavar))
    return shape


class FastDispatchTableTests(unittest.TestCase):
    def test_every_subcommand_has_a_registrar(self) -> None:
        full = set(_subparsers(build_parser()))
        self.assertEqual(full - set(SUBCOMMAND_REGISTRARS), set(INLINE_SUBCOMMANDS))
        self.assertEqual(set(SUBCOMMAND_REGISTRARS) - full, set())

    def test_each_registrar_builds_the_same_subparser(self) -> None:
        full = _subparsers(build_parser())
        for name in sorted(SUBCOMMAND_REGISTRARS):
            with self.subTest(subcommand=name):
                fast = _subparsers(build_fast_parser(registrar_for([name])))
                self.assertEqual(_shape(fast[name]), _shape(full[name]))

    def test_the_top_level_options_match(self) -> None:
        reference = argparse.ArgumentParser(prog="omh")
        add_top_level_options(reference)
        full = [a for a in _shape(build_parser()) if not (isinstance(a, tuple) and a[0] == "sub")]
        fast = [a for a in _shape(build_fast_parser(registrar_for(["hud"]))) if not (isinstance(a, tuple) and a[0] == "sub")]
        self.assertEqual(fast, full)
        self.assertEqual(fast, [a for a in _shape(reference)])

    def test_the_same_argv_parses_to_the_same_namespace(self) -> None:
        cases = [
            ["hud", "--limit", "5", "--preset", "full"],
            ["--pretty", "hud", "--json"],
            ["--omh-home", "/tmp/omh", "setup", "--dry-run"],
            ["--omh-home=/tmp/omh", "--hermes-home", "/tmp/hermes", "update", "--dry-run"],
            ["--scope", "project", "--pretty", "doctor", "--json"],
            ["--pretty", "chat", "route-hint", "review this PR", "--json"],
            ["runtime", "status"],
            ["memory", "status"],
            ["hud", "--json"],
            ["chat", "route", "review this PR"],
            ["doctor"],
            ["update-check", "status"],
            ["auto-resume", "shell", "install", "--shell", "bash", "--dry-run"],
        ]
        parser = build_parser()
        for argv in cases:
            with self.subTest(argv=argv):
                full = vars(parser.parse_args(argv))
                fast = vars(build_fast_parser(registrar_for(argv)).parse_args(argv))
                self.assertEqual(fast, full)

    def test_only_an_exact_subcommand_with_an_unambiguous_prefix_takes_the_fast_path(self) -> None:
        for argv in ([], ["--help"], ["--version"], ["--pretty"], ["--pre", "hud"], ["--pretty", "--help"],
                     ["--pretty", "hu"], ["--omh-home", "hud"], ["--omh-home"], ["--omh-home=/tmp/omh"],
                     ["--scope", "project"], ["hu"], ["status"], ["nope"]):
            with self.subTest(argv=argv):
                self.assertIsNone(registrar_for(argv))
        self.assertIsNotNone(registrar_for(["hud"]))
        self.assertIs(registrar_for(["--pretty", "hud"]), registrar_for(["hud"]))
        self.assertIs(registrar_for(["--omh-home", "/tmp/omh", "setup"]), registrar_for(["setup"]))
        self.assertIs(
            registrar_for(["--omh-home=/tmp/omh", "--hermes-home", "/tmp/h", "--scope=project", "update"]),
            registrar_for(["update"]),
        )


class FastDispatchImportTests(unittest.TestCase):
    def test_standalone_help_version_and_noninteractive_launch_avoid_installer_and_registry(self) -> None:
        probe = """
import contextlib, io, sys
from omh.cli import main
for argv in ([], ["-h"], ["--help"], ["help"], ["--version"], ["-V"]):
    with contextlib.redirect_stdout(io.StringIO()) as output:
        code = main(argv)
    if code or not output.getvalue():
        raise SystemExit(f"empty or failed response to {argv}")
    for name in ("omh.commands.main", "omh.install.installer", "omh.commands.common"):
        if name in sys.modules:
            raise SystemExit(f"{argv} loaded {name}")
"""
        done = subprocess.run([sys.executable, "-P", "-c", probe], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_codegraph_build_does_not_load_interactive_edit_routing(self) -> None:
        from tempfile import TemporaryDirectory

        probe = """
import sys
from omh.cli import main
if main(['codegraph', 'build', '--repo', sys.argv[1]]):
    raise SystemExit('build failed')
for name in ('omh.plugin_bundle.omh.codegraph_hint', 'omh.plugin_bundle.omh.reference_regions',
             'omh.plugin_bundle.omh.turn_budget', 'omh.commands.main'):
    if name in sys.modules:
        raise SystemExit(f'codegraph build loaded {name}')
"""
        with TemporaryDirectory() as repo, TemporaryDirectory() as home:
            done = subprocess.run(
                [sys.executable, "-P", "-c", probe, repo], capture_output=True, text=True, timeout=120,
                env={**os.environ, "OMH_HOME": home, "HERMES_HOME": os.path.join(home, "hermes")},
            )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_subcommand_does_not_import_the_full_command_tree(self) -> None:
        probe = (
            "import sys, contextlib, io\nfrom omh.cli import main\nbuf = io.StringIO()\n"
            "with contextlib.redirect_stdout(buf):\n    try:\n        main(['update-check', '--help'])\n"
            "    except SystemExit as exit_:\n        code = exit_.code\n"
            "print('command tree imported:', 'omh.commands.main' in sys.modules); sys.exit(code)"
        )
        done = subprocess.run(
            [sys.executable, "-P", "-c", probe], capture_output=True, text=True, timeout=120,
            env={**os.environ, "OMH_HOME": os.devnull},
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("command tree imported: False", done.stdout)

    def test_help_and_errors_print_what_the_full_parser_prints(self) -> None:
        from _cli_harness import cli_entry
        from omh.commands.main import main as full_main

        cases = (
            ["--help"], ["--version"], ["--pretty", "hud", "--help"], ["--pretty", "hud", "--limit", "x"],
            ["hud", "--help"], ["runtime", "--help"], ["runtime", "nope"], ["hud", "--limit", "x"],
        )
        env = {"COLUMNS": "100", "NO_COLOR": "1"}
        for argv in cases:
            with self.subTest(argv=argv):
                a = cli_entry(argv, full_main, **env)
                b = cli_entry(argv, **env)
                self.assertEqual((b.returncode, b.stdout, b.stderr), (a.returncode, a.stdout, a.stderr))


if __name__ == "__main__":
    unittest.main()

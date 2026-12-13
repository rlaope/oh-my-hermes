"""`omh`'s entry point (`omh.cli:main`).

A bare launch, an argv with only top-level options, opens the terminal from
`omh.commands.bare_launch` without importing the command tree. Standalone
help and version requests also avoid the registry. Every other
argv that opens with a known subcommand builds only that subcommand's parser
(`omh.commands.fast_dispatch`); every other argv goes to
`omh.commands.main.main`. This module used to star-import
`omh.commands.main`; its names are still reachable here, imported on first use.
"""

from __future__ import annotations

import sys
from typing import Any


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        # Limit shortcuts to complete requests. The full parser still owns mixed
        # options, abbreviations, command-specific help and the full inventory.
        if raw_argv in (["--help"], ["-h"], ["help"]):
            from ..commands.quick_help import format_quick_help

            print(format_quick_help())
            return 0
        if raw_argv in (["--version"], ["-V"]):
            from ..maintenance.build_identity import build_identity_summary, probe_build_identity

            print(build_identity_summary(probe_build_identity()))
            return 0
        from ..commands.bare_launch import bare_launch_args, run_bare_launch

        args = bare_launch_args(raw_argv)
        if args is not None:
            return run_bare_launch(args)
        # A subcommand imports only the module that registers it.
        from ..commands.fast_dispatch import fast_main

        ran = fast_main(raw_argv)
        if ran is not None:
            return ran
        from ..commands.main import main as command_main

        return command_main(raw_argv)
    except BrokenPipeError:
        from ..commands.common import _silence_broken_pipe

        _silence_broken_pipe()
        return 0


def __getattr__(name: str) -> Any:
    from ..commands import main as command_module

    return getattr(command_module, name)

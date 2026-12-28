from __future__ import annotations

import argparse
from pathlib import Path

from ..workflows.prompt_compatibility import audit_prompt_compatibility
from .common import _json_ok, _print_json as _print_json, add_command, command_errors


def cmd_ops_prompt_compatibility_audit(args: argparse.Namespace) -> int:
    with command_errors(OSError, ValueError):
        payload = audit_prompt_compatibility(
            tuple(Path(value) for value in args.path),
            existing_commands=tuple(args.existing_command or ()),
        )
    return _json_ok(payload)


def add_ops_prompt_compatibility_command(ops_sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    audit = add_command(
        ops_sub, "prompt-compatibility-audit", cmd_ops_prompt_compatibility_audit,
        "Audit explicitly named local prompt files without importing or registering slash commands.",
    )
    audit.add_argument("--path", action="append", required=True, help="Explicit local prompt file path to audit; directories are not discovered.")
    audit.add_argument(
        "--existing-command",
        action="append",
        help="Existing slash-command name to check for a normalized candidate collision.",
    )

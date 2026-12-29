from __future__ import annotations

import argparse
from pathlib import Path

from ..workflows.mcp_tool_name_compatibility import audit_mcp_tool_name_compatibility
from .common import _json_ok, _print_json as _print_json, add_command, command_errors


def cmd_harness_mcp_tool_name_compatibility(args: argparse.Namespace) -> int:
    with command_errors(OSError, ValueError):
        payload = audit_mcp_tool_name_compatibility(tuple(Path(value) for value in args.snapshot))
    return _json_ok(payload)


def add_harness_mcp_tool_name_compatibility_command(harness_sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    audit = add_command(
        harness_sub, "mcp-tool-name-compatibility", cmd_harness_mcp_tool_name_compatibility,
        "Audit supplied MCP tool-name snapshots before handoff without invoking or registering tools.",
    )
    audit.add_argument(
        "--snapshot", action="append", required=True,
        help="Explicit local metadata snapshot path; repeat for distinct target harnesses. No host discovery.",
    )

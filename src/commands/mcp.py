from __future__ import annotations

import argparse

from ..core.errors import OmhError
from ..mcp.host_config import MCP_HOST_CONFIG_INSTALL_HOSTS, install_mcp_host_config
from ..mcp_bridge import (
    MCP_HOST_CONFIG_RECIPE_HOSTS,
    MCP_HOST_SESSION_EVENTS,
    MCP_HOST_SESSION_STATUSES,
    build_mcp_host_config_recipe,
    build_mcp_manifest,
    read_mcp_host_sessions,
    record_mcp_host_session,
    run_stdio_mcp_server,
)
from .common import _paths, _json_ok, _print_json as _print_json, add_command, add_flag, add_group, command_errors


def cmd_mcp_manifest(args: argparse.Namespace) -> int:
    payload = build_mcp_manifest(
        _paths(args),
        command=args.command,
        include_absolute_homes=not args.portable,
    )
    return _json_ok(payload)


def cmd_mcp_config_recipe(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        payload = build_mcp_host_config_recipe(
            _paths(args),
            host=args.host,
            command=args.command,
            include_absolute_homes=not args.portable,
        )
    return _json_ok(payload)


def cmd_mcp_install(args: argparse.Namespace) -> int:
    raw_command = getattr(args, "server_command", getattr(args, "command", ""))
    command = str(raw_command or "").strip()
    if not command:
        raise OmhError("mcp install requires a non-empty --command")
    with command_errors(ValueError, OSError):
        payload = install_mcp_host_config(
            _paths(args),
            host=args.host,
            command=command,
            config_path=args.config_path,
            scope=args.scope,
            dry_run=bool(args.dry_run),
            portable=args.portable,
        )
    return _json_ok(payload)


def cmd_mcp_serve(args: argparse.Namespace) -> int:
    if getattr(args, 'agent_visit', None) is not None:
        import re

        if not re.fullmatch('[0-9a-f]{48}', args.agent_visit):
            raise OmhError('Invalid visit')
        return run_stdio_mcp_server(_paths(args), visit=args.agent_visit)
    return run_stdio_mcp_server(_paths(args))


def cmd_mcp_work(args: argparse.Namespace) -> int:
    """The Hermes terminal tool runs in the current session, unlike a process-wide MCP client."""
    import json
    import sys

    from ..mcp.agent_work import definitions, for_command
    from .common import _command_hermes_session_id

    with command_errors(ValueError, OSError, RecursionError):
        board = for_command(_paths(args), _command_hermes_session_id())
        if args.tool == 'list':
            return _json_ok(definitions())
        raw = sys.stdin.read(16385) if args.arguments == '-' else args.arguments
        if len(raw) > 16384:
            raise ValueError('Shared work request too large')
        return _json_ok(board.call(args.tool, json.loads(raw)))


def cmd_mcp_observe_host(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        observation = record_mcp_host_session(
            _paths(args),
            host=args.host,
            session_id=args.session_id,
            event=args.event,
            status=args.status,
            evidence_refs=args.evidence_ref or [],
            message=args.message or "",
            source=args.source or "wrapper",
            tool=args.tool or "",
        )
    return _json_ok({"observation": observation})


def cmd_mcp_sessions(args: argparse.Namespace) -> int:
    limit = int(args.limit)
    if limit < 1:
        raise OmhError("--limit must be at least 1")
    sessions, errors = read_mcp_host_sessions(_paths(args), limit=limit)
    return _json_ok(
        {
            "schema_version": "omh_mcp_host_sessions/v1",
            "sessions": sessions,
            "errors": errors,
            "claim_boundary": (
                "MCP host sessions are host/wrapper-supplied metadata. They do not prove connector "
                "execution, coding dispatch, implementation, review, CI, merge, or unrecorded tool calls."
            ),
        }
    )


def _add_mcp_commands(sub) -> None:
    mcp_sub = add_group(sub, "mcp", help="Expose the optional OMH MCP bridge manifest or stdio server for capable hosts.")

    manifest = add_command(
        mcp_sub, "manifest", cmd_mcp_manifest,
        "Print the OMH MCP bridge manifest/config snippet for a host that supports stdio MCP servers.",
    )
    manifest.add_argument(
        "--command",
        default="omh",
        help="Command path the MCP host should launch. Use an absolute installed omh path when needed.",
    )
    add_flag(manifest, "--portable", "Omit absolute --omh-home/--hermes-home args so the host inherits its environment.")

    config_recipe = add_command(
        mcp_sub, "config-recipe", cmd_mcp_config_recipe,
        "Print a host-specific copy-paste MCP config recipe without mutating host files.",
    )
    config_recipe.add_argument(
        "--host",
        default="generic",
        help=f"Target host recipe ({', '.join(MCP_HOST_CONFIG_RECIPE_HOSTS)}). Common aliases are accepted.",
    )
    config_recipe.add_argument(
        "--command",
        default="omh",
        help="Command path the MCP host should launch. Use an absolute installed omh path when needed.",
    )
    add_flag(config_recipe, "--portable", "Omit absolute --omh-home/--hermes-home args so the host inherits its environment.")

    install = add_command(mcp_sub, "install", cmd_mcp_install, "Write or preview the OMH MCP stdio server entry in a supported host config.")
    install.add_argument(
        "--host",
        choices=MCP_HOST_CONFIG_INSTALL_HOSTS,
        required=True,
        help=f"Target MCP host ({', '.join(MCP_HOST_CONFIG_INSTALL_HOSTS)}).",
    )
    install.add_argument(
        "--command",
        dest="server_command",
        default="omh",
        help="Command path the MCP host should launch. Use an absolute installed omh path when needed.",
    )
    install.add_argument(
        "--config-path",
        default=None,
        help="Explicit host config path to update instead of the host's default scope path.",
    )
    install.add_argument(
        "--scope",
        choices=("user", "project"),
        default="user",
        help="Config scope when --config-path is omitted (user or project).",
    )
    install.add_argument(
        "--portable",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Omit absolute --omh-home/--hermes-home args so the host inherits its environment. "
            "Defaults to true for --scope project and false for --scope user."
        ),
    )
    add_flag(install, "--dry-run", "Preview the install result without writing the target config file.")

    serve = add_command(mcp_sub, "serve", cmd_mcp_serve, "Run the stdio MCP bridge. This writes only JSON-RPC messages to stdout.")
    serve.add_argument('--agent-visit', help=argparse.SUPPRESS)

    work = add_command(mcp_sub, 'work', cmd_mcp_work, 'Read or update work in the current paired Hermes session.')
    work.add_argument('tool', help='Shared tool name, or list to show schemas.')
    work.add_argument('arguments', nargs='?', default='{}', help='JSON object or - for stdin.')

    observe_host = add_command(
        mcp_sub, "observe-host", cmd_mcp_observe_host,
        "Record host-observed MCP bridge load or session evidence without claiming execution.",
    )
    observe_host.add_argument("--host", required=True, help="Host or wrapper name that observed the MCP bridge.")
    observe_host.add_argument("--session", dest="session_id", required=True, help="Host session id or stable session reference.")
    observe_host.add_argument("--event", choices=MCP_HOST_SESSION_EVENTS, required=True)
    observe_host.add_argument("--status", choices=MCP_HOST_SESSION_STATUSES, default="observed")
    observe_host.add_argument("--source", default="wrapper", help="Observation source, such as wrapper, host, operator, or test.")
    observe_host.add_argument("--tool", default="", help="Tool name for tool_call observations.")
    observe_host.add_argument("--evidence-ref", action="append", help="Required for observed records; use host log/session/tool refs.")
    observe_host.add_argument("--message", default="", help="Short metadata-only summary. Do not pass raw prompts.")

    sessions = add_command(mcp_sub, "sessions", cmd_mcp_sessions, "List recent MCP host observation records.")
    sessions.add_argument("--limit", type=int, default=20)

"""`omh mobile`: the two commands the omh-mobile phone app runs over SSH (`docs/OMH-MOBILE.md`).

App-facing control plane, not a human workflow: `status` prints one
`omh_mobile_status/v1` payload, `session` opens the one tmux session named
`omh-mobile` running the OMH TUI, or the TUI alone where there is no tmux.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from typing import Any

from ..surfaces.mobile_status import MOBILE_SESSION_NAME, build_mobile_status_payload, tmux_path
from .common import _paths, _wants_json

NO_TMUX_NOTE = "omh mobile: tmux is not available here, so this session will not survive a dropped connection."


def cmd_mobile_status(args: argparse.Namespace) -> int:
    payload = build_mobile_status_payload(_paths(args))
    if _wants_json(args):
        _print_compact_json(payload)
    else:
        print(format_mobile_status(payload))
    return 0


def cmd_mobile_session(args: argparse.Namespace) -> int:
    argv, in_tmux = mobile_session_argv(args, platform=sys.platform, which=shutil.which)
    if args.print_command:
        _print_compact_json(argv)
        return 0
    if not in_tmux:
        print(NO_TMUX_NOTE, file=sys.stderr, flush=True)
    return _run_in_this_terminal(argv)


def _print_compact_json(data: object) -> None:
    """One line of JSON whatever `--pretty` or `OMH_JSON_PRETTY` say: the app reads it out of a login shell's stdout."""
    print(json.dumps(data, sort_keys=True, separators=(",", ":")), flush=True)


def mobile_session_argv(args: argparse.Namespace, *, platform: str, which) -> tuple[list[str], bool]:
    """The command `session` runs, and whether it runs inside tmux.

    The TUI is this interpreter's own `python -P -m omh.cli`, the same launch
    as a bare `omh` from this install, so a tmux server started with another
    PATH still opens this OMH. `tmux new-session -A` attaches when the session
    exists and ignores the command then.

    A `;` argument starts a second tmux command in the same call, run whether
    the session was made or attached: `set-option -t omh-mobile status off`
    hides tmux's status line in this session only (a phone has no row to
    spare), leaving the person's tmux config and other sessions as they are.
    """
    tui = [sys.executable, "-P", "-m", "omh.cli", *_home_options(args)]
    tmux = tmux_path(platform=platform, which=which)
    if tmux is None:
        return tui, False
    return [
        tmux, "new-session", "-A", "-s", MOBILE_SESSION_NAME, *tui,
        ";", "set-option", "-t", MOBILE_SESSION_NAME, "status", "off",
    ], True


def _home_options(args: argparse.Namespace) -> list[str]:
    options: list[str] = []
    for dest, flag in (("omh_home", "--omh-home"), ("hermes_home", "--hermes-home"), ("scope", "--scope")):
        value = getattr(args, dest, None)
        if value:
            options += [flag, str(value)]
    return options


def _run_in_this_terminal(argv: list[str]) -> int:
    """Run `argv` on this terminal and return its exit code.

    The child inherits the SSH terminal, so tmux (or the TUI) owns it while it
    runs. It is waited on with `Popen.wait`, as bare `omh` waits on Hermes: a
    Ctrl+C the child reads itself does not end the wait, and a dropped
    connection's SIGHUP reaches the child on its own.
    """
    try:
        child = subprocess.Popen(argv)
    except OSError as error:
        print(f"omh mobile: could not start {argv[0]} ({error}).", file=sys.stderr)
        return 1
    while True:
        try:
            return int(child.wait())
        except KeyboardInterrupt:
            continue


# ---------------------------------------------------------------------------
# text mode


def format_mobile_status(payload: dict[str, Any]) -> str:
    host = payload.get("host") or {}
    system = payload.get("system") or {}
    omh = payload.get("omh") or {}
    runs = payload.get("runs") or {}
    session = payload.get("session") or {}
    cpu = system.get("cpu") or {}
    memory = system.get("memory") or {}
    disk = system.get("disk") or {}

    loads = [cpu.get("load_1m"), cpu.get("load_5m"), cpu.get("load_15m")]
    load_text = " ".join(f"{value:.2f}" for value in loads) if all(v is not None for v in loads) else "unknown"
    lines = [
        f"{_known(host.get('name'))} ({_known(host.get('os'))} {_known(host.get('os_version'))}, "
        f"{_known(host.get('arch'))}), up {_duration(host.get('uptime_seconds'))}",
        f"CPU: {_known(cpu.get('cores'))} cores, load {load_text}",
        f"Memory: {_bytes_pair(memory)}",
        f"Disk {disk.get('path') or '?'}: {_bytes_pair(disk)}",
        f"Battery: {_battery(system.get('battery'))}",
        f"OMH: {omh.get('hud_line') or 'unknown'}",
    ]
    todo = omh.get("todo")
    if isinstance(todo, dict):
        lines.append(
            f"Todo: {todo.get('title') or 'untitled'} {_known(todo.get('done'))}/{_known(todo.get('total'))}"
            f" ({todo.get('status')})"
        )
    runs_line = ", ".join(part for part in (runs.get("headline"), runs.get("summary")) if part)
    lines.append(f"Runs: {runs_line or 'unknown'}")
    lines.append(f"Session {session.get('name') or MOBILE_SESSION_NAME}: {_session(session)}")
    return "\n".join(lines)


def _known(value: Any) -> str:
    return "unknown" if value is None else str(value)


def _duration(seconds: Any) -> str:
    if not isinstance(seconds, int):
        return "unknown"
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    return f"{days}d {hours}h" if days else f"{hours}h {minutes}m"


def _bytes_pair(row: dict[str, Any]) -> str:
    used, total = row.get("used_bytes"), row.get("total_bytes")
    if not isinstance(used, int) or not isinstance(total, int):
        return "unknown"
    gib = 1024**3
    return f"{used / gib:.1f} / {total / gib:.1f} GiB used"


def _battery(battery: Any) -> str:
    if not isinstance(battery, dict):
        return "none or unknown"
    percent = battery.get("percent")
    charging = battery.get("charging")
    state = "charging" if charging is True else "not charging" if charging is False else "state unknown"
    source = battery.get("source")
    return f"{_known(percent)}%, {state}" + (f", on {source}" if source else "")


def _session(session: dict[str, Any]) -> str:
    if not session.get("tmux_available"):
        return "tmux not available (the TUI runs without a lasting session)"
    exists = session.get("exists")
    if exists is None:
        return "tmux available, state unknown"
    if not exists:
        return "not running"
    return f"running, {_known(session.get('attached_clients'))} attached, since {_known(session.get('created_at'))}"


# ---------------------------------------------------------------------------
# parser


def _add_mobile_commands(sub) -> None:
    mobile = sub.add_parser(
        "mobile",
        help="App-facing: status and the terminal session for the omh-mobile phone app (over SSH).",
    )
    mobile_sub = mobile.add_subparsers(dest="mobile_command", required=True)

    status = mobile_sub.add_parser(
        "status",
        help="Print this computer's host, system, OMH and session state (omh_mobile_status/v1). Local reads only.",
    )
    status.add_argument(
        "--json", action="store_true", help="Print the omh_mobile_status/v1 payload as one line (never indented)."
    )
    status.set_defaults(func=cmd_mobile_status)

    session = mobile_sub.add_parser(
        "session",
        help=f"Attach to or create the tmux session `{MOBILE_SESSION_NAME}` running the OMH TUI.",
    )
    session.add_argument(
        "--print-command",
        action="store_true",
        help="Print the command it would run as a JSON array and exit.",
    )
    session.set_defaults(func=cmd_mobile_session)

"""`omh mobile`: the commands the omh-mobile phone app runs over SSH, and pairing it (`docs/OMH-MOBILE.md`).

App-facing control plane: `status` prints one `omh_mobile_status/v1` payload,
`session` opens the one tmux session named `omh-mobile` running the OMH TUI, or
the TUI alone where there is no tmux; `session --hermes` does the same for the
Hermes Agent TUI (`hermes --tui`) in the tmux session `hermes-mobile`. `pair` and `unpair` are the person's (or
their coding agent's): they add or remove the app's key line in
`~/.ssh/authorized_keys`. Its forced command `ssh-command` filters the initial
SSH request. The terminal grants interactive access as this account.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from ..surfaces import mobile_pair
from ..surfaces.mobile_status import (
    HERMES_MOBILE_SESSION_NAME,
    MOBILE_SESSION_NAME,
    build_mobile_status_payload,
    read_probe_file,
    run_probe,
    tmux_path,
)
from .common import _paths, _wants_json

NO_TMUX_NOTE = "omh mobile: tmux is not available here, so this session will not survive a dropped connection."
NO_HERMES_NOTE = "omh mobile: `hermes` is not on this computer's PATH, so the Hermes Agent TUI cannot open."


def cmd_mobile_status(args: argparse.Namespace) -> int:
    payload = build_mobile_status_payload(_paths(args))
    if _wants_json(args):
        _print_compact_json(payload)
    else:
        print(format_mobile_status(payload))
    return 0


def cmd_mobile_session(args: argparse.Namespace) -> int:
    if getattr(args, "hermes", False):
        return _cmd_hermes_session(args)
    argv, in_tmux = mobile_session_argv(args, platform=sys.platform, which=shutil.which)
    if args.print_command:
        _print_compact_json(argv)
        return 0
    if not in_tmux:
        print(NO_TMUX_NOTE, file=sys.stderr, flush=True)
    return _run_in_this_terminal(argv)


def _cmd_hermes_session(args: argparse.Namespace) -> int:
    session = hermes_session_argv(args, platform=sys.platform, which=shutil.which, environ=os.environ)
    if session is None:
        print(NO_HERMES_NOTE, file=sys.stderr, flush=True)
        return 127
    argv, in_tmux, home = session
    if args.print_command:
        _print_compact_json(argv)
        return 0
    if in_tmux:
        return _run_in_this_terminal(argv)
    print(NO_TMUX_NOTE, file=sys.stderr, flush=True)
    return _run_in_this_terminal(argv, env={**os.environ, "HERMES_HOME": home} if home else None)


def cmd_mobile_ssh_command(args: argparse.Namespace) -> int:
    """The forced command of a paired key: run the app command `SSH_ORIGINAL_COMMAND` names, refuse anything else."""
    original = os.environ.get("SSH_ORIGINAL_COMMAND")
    action = mobile_pair.app_command(original)
    if action is None:
        asked = "no command" if not original else repr(original[:200])
        print(
            "omh mobile: SSH accepts only `omh mobile status [--json]`, `omh mobile session` and "
            f"`omh mobile session --hermes` (asked: {asked}).",
            file=sys.stderr,
        )
        return 2
    if action in {"session", "session_hermes"}:
        args.print_command = False
        args.hermes = action == "session_hermes"
        return cmd_mobile_session(args)
    args.json = action == "status_json"
    return cmd_mobile_status(args)


def cmd_mobile_pair(args: argparse.Namespace) -> int:
    home = Path.home()
    invocation = mobile_pair.omh_invocation(sys.executable, _home_options(args))
    if args.list:
        if args.key:
            print("omh mobile pair: --list takes no key.", file=sys.stderr)
            return 2
        payload, code = mobile_pair.list_pairs(home=home, invocation=invocation)
        _print_payload(args, payload, format_pairs)
        return code
    if not args.key:
        print("omh mobile pair: preview the app's public key with "
              "omh mobile pair --dry-run 'ssh-ed25519 AAAA… omh-mobile'", file=sys.stderr)
        return 2
    facts = mobile_pair.connect_facts(
        platform=sys.platform, run=run_probe, read=read_probe_file, node_name=_node_name(),
        user=mobile_pair.account_name(),
    )
    payload, code = mobile_pair.pair(
        args.key, home=home, invocation=invocation, allow_interactive=args.allow_interactive,
        dry_run=args.dry_run, facts=facts, platform=sys.platform,
    )
    _print_payload(args, payload, format_pair)
    return code


def cmd_mobile_unpair(args: argparse.Namespace) -> int:
    payload, code = mobile_pair.unpair(args.key, home=Path.home(), remove_all=args.all, dry_run=args.dry_run)
    # Also when no phone is left in the file, so that a second run ends what an interrupted first one left open.
    if code == 0 and (payload["removed"] or payload["paired"] == 0):
        payload["connections"] = mobile_pair.end_phone_connections(
            run=run_probe, kill=os.kill, uid=os.getuid() if hasattr(os, "getuid") else -1, own_pid=os.getpid(),
            dry_run=args.dry_run,
        )
    _print_payload(args, payload, format_unpair)
    return code


def _node_name() -> str:
    try:
        return os.uname().nodename
    except AttributeError:
        return os.environ.get("COMPUTERNAME", "")


def _print_payload(args: argparse.Namespace, payload: dict[str, Any], text) -> None:
    if _wants_json(args):
        _print_compact_json(payload)
        return
    output = text(payload)
    stream = sys.stderr if payload.get("error") else sys.stdout
    print(output, file=stream)


def _print_compact_json(data: object) -> None:
    """One line of JSON whatever `--pretty` or `OMH_JSON_PRETTY` say: the app reads it out of a login shell's stdout."""
    print(json.dumps(data, sort_keys=True, separators=(",", ":")), flush=True)


def hermes_session_argv(
    args: argparse.Namespace, *, platform: str, which, environ,
) -> tuple[list[str], bool, str | None] | None:
    """The command `session --hermes` runs, whether it runs inside tmux, and the Hermes home it gives; None without
    `hermes` on PATH.

    Hermes Agent's own TUI, `<hermes> --tui`, `<hermes>` the absolute path
    `hermes` has on this PATH (the login PATH the app's commands run with), as
    the `hermes-mobile` tmux session: `-A` attaches when it exists, and the
    `;` tail hides tmux's status line in that session only, as
    `mobile_session_argv` does for `omh-mobile`. A new tmux session takes the
    tmux server's environment, not this one, so the Hermes home
    (`--hermes-home`, else `HERMES_HOME` here) goes in with `-e`; with
    neither, Hermes picks its own.
    """
    hermes = which("hermes")
    if not hermes:
        return None
    tui = [hermes if os.path.isabs(hermes) else os.path.abspath(hermes), "--tui"]
    home_option = getattr(args, "hermes_home", None) or environ.get("HERMES_HOME")
    home = os.path.expanduser(str(home_option)) if home_option else None
    tmux = tmux_path(platform=platform, which=which)
    if tmux is None:
        return tui, False, home
    env = ["-e", f"HERMES_HOME={home}"] if home else []
    return [
        tmux, "new-session", "-A", "-s", HERMES_MOBILE_SESSION_NAME, *env, *tui,
        ";", "set-option", "-t", HERMES_MOBILE_SESSION_NAME, "status", "off",
    ], True, home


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


def _run_in_this_terminal(argv: list[str], env: dict[str, str] | None = None) -> int:
    """Run `argv` on this terminal and return its exit code.

    The child inherits the SSH terminal, so tmux (or the TUI) owns it while it
    runs. It is waited on with `Popen.wait`, as bare `omh` waits on Hermes: a
    Ctrl+C the child reads itself does not end the wait, and a dropped
    connection's SIGHUP reaches the child on its own.
    """
    try:
        child = subprocess.Popen(argv) if env is None else subprocess.Popen(argv, env=env)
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


_HOST_KIND_NOTES = {
    "local_name": "this network",
    "host_name": "host name",
    "lan": "this network",
    "tailscale_name": "Tailscale MagicDNS name",
    "tailscale_range": "Tailscale or a similar VPN",
    "other": "",
}

_PAIR_HEADLINES = {
    "paired": "Paired: the phone's key is in {path}.",
    "updated": "Paired: updated the phone's key entry in {path}.",
    "already_paired": "Already paired: the phone's key is in {path}.",
}


def format_pair(payload: dict[str, Any]) -> str:
    error = payload.get("error")
    if error:
        return f"omh mobile pair: {error['message']}"
    status = payload["status"]
    headline = _PAIR_HEADLINES.get(status, status).format(path=payload["authorized_keys"])
    if payload["dry_run"]:
        verb = "would add or update" if status in {"paired", "updated"} else "would change nothing in"
        headline = f"Dry run: {verb} {payload['authorized_keys']}. The line:\n  {payload['line']}"
    remote = {True: "on", False: "off", None: "unknown"}[payload["remote_login_on"]]
    lines = [headline, payload["access_notice"], f"SSH server (Remote Login): {remote}", "", "Type these into the app:"]
    hosts = payload["host_candidates"]
    if hosts:
        first, rest = hosts[0], hosts[1:]
        lines.append(f"  host  {first['host']}")
        for row in rest:
            note = _HOST_KIND_NOTES.get(row["kind"], "")
            lines.append(f"        {row['host']}" + (f"  ({note})" if note else ""))
    else:
        lines.append("  host  (this computer's name or address on the phone's network)")
    lines += [f"  port  {payload['port']}", f"  user  {payload['user']}"]
    fingerprints = payload["host_key_fingerprints"]
    if fingerprints:
        lines += ["", "Pin the computer's key only if the app shows one of these:"]
        lines += [f"  {row['fingerprint']}  ({row['type']})" for row in fingerprints]
    steps = payload["next_steps"]
    if steps:
        lines += ["", "Next:"] + [f"  - {step}" for step in steps]
    return "\n".join(lines)


def format_pairs(payload: dict[str, Any]) -> str:
    if payload.get("error"):
        return f"omh mobile pair: {payload['error']['message']}"
    rows = payload["pairs"]
    if not rows:
        return f"No phone is paired in {payload['authorized_keys']}."
    lines = [payload["access_notice"], f"Tagged phone keys in {payload['authorized_keys']}:"]
    for row in rows:
        kind = "matches this OMH dispatcher" if row["matches_dispatcher"] else "different SSH options or command"
        lines.append(f"  line {row['line_number']}: {row['fingerprint']}  {kind}")
    return "\n".join(lines)


def format_unpair(payload: dict[str, Any]) -> str:
    if payload.get("error"):
        return f"omh mobile unpair: {payload['error']['message']}"
    removed = payload["removed"]
    if not removed:
        lines = [f"No matching phone key is paired in {payload['authorized_keys']}; the file is unchanged."]
    else:
        verb = "Would remove" if payload["dry_run"] else "Removed"
        lines = [f"{verb} {len(removed)} phone key line(s) from {payload['authorized_keys']}:"]
        lines += [f"  line {row['line_number']}: {row['fingerprint']}" for row in removed]
    connections = payload["connections"]
    if connections is not None:
        lines += _connection_lines(connections, dry_run=payload["dry_run"], paired=payload["paired"])
    return "\n".join(lines)


def _connection_lines(connections: dict[str, Any], *, dry_run: bool, paired: int) -> list[str]:
    if not connections["checked"]:
        return ["Could not list the open SSH connections. The phone may still be connected: end its connection "
                "yourself, or restart the computer."]
    lines = []
    ended = connections["ended"]
    if ended:
        lines.append(f"{'Would end' if dry_run else 'Ended'} {len(ended)} open phone connection(s).")
        if paired:
            lines.append("  SSH does not say which phone opened a connection, so this covers every phone. "
                         "A phone that is still paired can connect again.")
    for row in connections["still_open"]:
        why = ("this command runs inside it; it ends when you leave" if row["reason"] == "runs_this_command"
               else "it could not be ended")
        lines.append(f"Still open: phone connection, process {row['pid']}, open for {row['open_for']} ({why}).")
    if connections["others"]:
        lines.append("These SSH connections of your account run no phone command now, so omh left them open. "
                     "If you do not know one, end it with `kill <process>`:")
        lines += [f"  process {row['pid']}, open for {row['open_for']}" for row in connections["others"]]
    if not ended and not connections["still_open"]:
        lines.append("No open phone connection was found.")
    return lines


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
        "--hermes",
        action="store_true",
        help="Open the Hermes Agent TUI (`hermes --tui`) instead, in the tmux session "
        f"`{HERMES_MOBILE_SESSION_NAME}`.",
    )
    session.add_argument(
        "--print-command",
        action="store_true",
        help="Print the command it would run as a JSON array and exit.",
    )
    session.set_defaults(func=cmd_mobile_session)

    pair = mobile_sub.add_parser(
        "pair",
        allow_abbrev=False,
        help="Add a trusted phone's key to ~/.ssh/authorized_keys for interactive terminal access as this account.",
        description=mobile_pair.ACCESS_NOTICE,
    )
    pair.add_argument(
        "--allow-interactive", action="store_true",
        help="Approve interactive access as this account. Required to add or update a phone key.",
    )
    pair.add_argument("key", nargs="?", help="The line the app copies: 'ssh-ed25519 AAAA… omh-mobile' (in quotes).")
    pair.add_argument(
        "--list", action="store_true", help="List tagged keys and check their SSH options against this install."
    )
    pair.add_argument("--dry-run", action="store_true", help="Show what would change and change nothing.")
    pair.add_argument(
        "--json", action="store_true", help="Print one omh_mobile_pair/v1 or omh_mobile_pairs/v1 (--list) payload."
    )
    pair.set_defaults(func=cmd_mobile_pair)

    unpair = mobile_sub.add_parser(
        "unpair",
        help="Remove a paired phone key (only lines tagged omh-mobile) from ~/.ssh/authorized_keys and end open phone connections.",
    )
    unpair.add_argument("key", nargs="?", help="The phone's public key line or its SHA256: fingerprint.")
    unpair.add_argument("--all", action="store_true", help="Remove every line tagged omh-mobile.")
    unpair.add_argument("--dry-run", action="store_true", help="Show what would be removed and change nothing.")
    unpair.add_argument("--json", action="store_true", help="Print one omh_mobile_unpair/v1 payload (one line).")
    unpair.set_defaults(func=cmd_mobile_unpair)

    ssh_command = mobile_sub.add_parser(
        "ssh-command",
        help="The forced command of a paired key: runs `omh mobile status --json`, `omh mobile session` or "
        "`omh mobile session --hermes` as SSH_ORIGINAL_COMMAND names it, and refuses anything else.",
    )
    ssh_command.set_defaults(func=cmd_mobile_ssh_command)

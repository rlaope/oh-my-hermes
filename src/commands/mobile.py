"""`omh mobile`: what the omh-mobile phone app runs over SSH, and pairing it (`docs/OMH-MOBILE.md`).

App-facing control plane: `status` prints one `omh_mobile_status/v1` payload. `pair` and `unpair` are the person's (or
their coding agent's): they add or remove the app's key line in `~/.ssh/authorized_keys`. That line's forced command,
`ssh-command`, allows a phone `status` and the bot chat of the running omher, and nothing else.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from ..surfaces import mobile_chat, mobile_pair
from ..surfaces.mobile_status import build_mobile_status_payload, read_probe_file, run_probe
from .common import _paths, _wants_json

# What the app reads when omher cannot take the phone: closed, or its "Phone app" setting is off.
NO_OMHER = {"omher_chat": 0, "error": "omher_closed"}
# The same line for a phone whose key may not chat: removed here, or paired before the chat existed.
NOT_PAIRED = {"omher_chat": 0, "error": "not_paired"}
REMOVED_MESSAGE = "this phone was removed on the computer. Pair it again."


def cmd_mobile_status(args: argparse.Namespace) -> int:
    payload = build_mobile_status_payload(_paths(args))
    if _wants_json(args):
        _print_compact_json(payload)
    else:
        print(format_mobile_status(payload))
    return 0


def cmd_mobile_ssh_command(args: argparse.Namespace) -> int:
    """The forced command of a paired key: run the app command `SSH_ORIGINAL_COMMAND` names, refuse anything else."""
    original = os.environ.get("SSH_ORIGINAL_COMMAND")
    action = mobile_pair.app_command(original)
    if action is None:
        asked = "no command" if not original else repr(original[:200])
        print(
            f"omh mobile: SSH accepts only `omh mobile status [--json]` and `omh mobile chat` (asked: {asked}).",
            file=sys.stderr,
        )
        return 2
    if action == "old_session" or (action == "chat" and args.phone is None):
        # on the old app's terminal and in its error text alike
        return _refuse_phone(action, mobile_pair.OLD_KEY_MESSAGE)
    if args.phone is not None:
        line = mobile_pair.paired_phone(Path.home(), args.phone)
        if line is None:
            return _refuse_phone(action, REMOVED_MESSAGE)
        if action == "chat":
            return _chat(args.phone, line.name)
    elif not mobile_pair.old_phone_paired(Path.home()):
        return _refuse_phone(action, REMOVED_MESSAGE)
    args.json = action == "status_json"
    return cmd_mobile_status(args)


def _refuse_phone(action: str, message: str) -> int:
    if action == "chat":
        _print_compact_json(NOT_PAIRED)
    print(f"omh mobile: {message}", file=sys.stderr)
    return 2


def _chat(phone: str, name: str) -> int:
    if mobile_chat.join_omher(home=Path.home(), phone=phone, name=name, stdin=0, stdout=1):
        return 0
    _print_compact_json(NO_OMHER)
    return 3


def cmd_mobile_pair(args: argparse.Namespace) -> int:
    if args.allow_interactive:  # the command an app from before the chat copies; its key may have leaked
        print("omh mobile pair: --allow-interactive comes from an older omh-mobile app, which opened a terminal. "
              "Nothing changed. Install the new app and use the command it copies.", file=sys.stderr)
        return 2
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
        args.key, home=home, invocation=invocation,
        dry_run=args.dry_run, facts=facts, platform=sys.platform, name=args.name,
    )
    _print_payload(args, payload, format_pair)
    return code


def cmd_mobile_code(args: argparse.Namespace) -> int:
    facts = mobile_pair.connect_facts(
        platform=sys.platform, run=run_probe, read=read_probe_file, node_name=_node_name(),
        user=mobile_pair.account_name(),
    )
    payload = mobile_pair.connection_codes(facts, name=_node_name().removesuffix(".local"))
    _print_payload(args, payload, format_codes)
    return 0 if payload["codes"] or _wants_json(args) else 1


def format_codes(payload: dict[str, Any]) -> str:
    if not payload["codes"]:
        return "omh mobile code: this computer has no SSH host key or no address yet. Turn on its SSH server first."
    lines = ["Open one of these links on the phone, or paste it into Host in the app:"]
    return "\n".join(lines + [f"  {row['link']}" for row in payload["codes"]])


def cmd_mobile_unpair(args: argparse.Namespace) -> int:
    payload, code = mobile_pair.unpair(args.key, home=Path.home(), remove_all=args.all, dry_run=args.dry_run)
    # Also when no phone is left in the file, so that a second run ends what an interrupted first one left open.
    if code == 0 and (payload["removed"] or payload["paired"] == 0):
        payload["connections"] = mobile_pair.end_phone_connections(
            run=run_probe, kill=os.kill, uid=os.getuid() if hasattr(os, "getuid") else -1, own_pid=os.getpid(),
            dry_run=args.dry_run, fingerprint=None if args.all or not payload["paired"] else payload["removed"][0]["fingerprint"],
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


def _home_options(args: argparse.Namespace) -> list[str]:
    options: list[str] = []
    for dest, flag in (("omh_home", "--omh-home"), ("hermes_home", "--hermes-home"), ("scope", "--scope")):
        value = getattr(args, dest, None)
        if value:
            options += [flag, str(value)]
    return options


# ---------------------------------------------------------------------------
# text mode


def format_mobile_status(payload: dict[str, Any]) -> str:
    host = payload.get("host") or {}
    system = payload.get("system") or {}
    omh = payload.get("omh") or {}
    runs = payload.get("runs") or {}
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
    unlimited = any(row["opens_terminal"] for row in rows)
    lines = [] if unlimited else [payload["access_notice"]]  # it says that a phone gets no terminal
    lines.append(f"Tagged phone keys in {payload['authorized_keys']}:")
    for row in rows:
        kind = ("OPENS A FULL TERMINAL as your account; remove it: "
                + (f"omh mobile unpair {row['fingerprint']}" if row["fingerprint"] else "omh mobile unpair --all")
                if row["opens_terminal"]
                else "matches this OMH dispatcher" if row["matches_dispatcher"] else "different SSH options or command")
        name = f"  {row['name']}" if row["name"] else ""
        lines.append(f"  line {row['line_number']}: {row['fingerprint']}{name}  {kind}")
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
            lines.append("  This includes phones paired before keys had names, because SSH does not say which of them "
                         "a connection belongs to. One that is still paired can connect again.")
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
        help="App-facing: status and the bot chat for the omh-mobile phone app (over SSH).",
    )
    mobile_sub = mobile.add_subparsers(dest="mobile_command", required=True)

    status = mobile_sub.add_parser(
        "status",
        help="Print this computer's host, system and OMH state (omh_mobile_status/v1). Local reads only.",
    )
    status.add_argument(
        "--json", action="store_true", help="Print the omh_mobile_status/v1 payload as one line (never indented)."
    )
    status.set_defaults(func=cmd_mobile_status)

    pair = mobile_sub.add_parser(
        "pair",
        allow_abbrev=False,
        help="Add a trusted phone's key to ~/.ssh/authorized_keys so that it can chat with your bots.",
        description=mobile_pair.ACCESS_NOTICE,
    )
    pair.add_argument("key", nargs="?", help="The line the app copies: 'ssh-ed25519 AAAA… omh-mobile' (in quotes).")
    pair.add_argument(
        "--list", action="store_true", help="List tagged keys and check their SSH options against this install."
    )
    pair.add_argument("--name", default="", help="A name for this phone, to tell it from others.")
    pair.add_argument("--dry-run", action="store_true", help="Show what would change and change nothing.")
    pair.add_argument(
        "--json", action="store_true", help="Print one omh_mobile_pair/v1 or omh_mobile_pairs/v1 (--list) payload."
    )
    pair.add_argument("--allow-interactive", action="store_true", help=argparse.SUPPRESS)
    pair.set_defaults(func=cmd_mobile_pair)

    code = mobile_sub.add_parser(
        "code",
        help="Print links that fill in this computer's address and host key fingerprint in the app. Local reads only.",
    )
    code.add_argument("--json", action="store_true", help="Print one omh_mobile_code/v1 payload (one line).")
    code.set_defaults(func=cmd_mobile_code)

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
        help="The forced command of a paired key: runs `omh mobile status --json` or joins omher for the bot chat "
        "(`omh mobile chat`) as SSH_ORIGINAL_COMMAND names it, and refuses anything else.",
    )
    ssh_command.add_argument("--phone", help="The key's SHA256: fingerprint, written into its line by `omh mobile pair`.")
    ssh_command.set_defaults(func=cmd_mobile_ssh_command)

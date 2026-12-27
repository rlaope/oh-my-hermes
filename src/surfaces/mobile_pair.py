"""`omh mobile pair`: put the omh-mobile app's key in `~/.ssh/authorized_keys`, for the bot chat.

The person (or their coding agent) pastes the line the app copies, `omh mobile pair '<key>'`. This module validates
that one ed25519 public key, writes one tagged line for it, and reads what the person then types into the app: host
candidates, port, user and the host key fingerprints to compare when the app asks to pin (`docs/OMH-MOBILE.md`, The
link).

The line is

    command="exec $SHELL -lc '<python> -P -m omh.cli [homes] mobile ssh-command --phone <fingerprint>'",restrict
    ssh-ed25519 <key> omh-mobile [name]

(one line in the file), so sshd runs `omh mobile ssh-command` for whatever the phone asks, and `app_command()` allows
only `status` and `chat`, by exact match. There is no terminal. A key paired before the chat existed has no `--phone`:
it keeps `status` and gets nothing else. Every other line of the file is kept byte for byte; only lines tagged
`omh-mobile` are ever replaced or removed.

Host facts come from local reads and fixed read-only commands only (`launchctl print-disabled system`, `systemctl
is-active`, `scutil --get LocalHostName`, `ifconfig`, `ip -o -4 addr show`, `tailscale status --json`), run through
`run_probe` with no shell, no stdin and a two-second timeout. Nothing here opens a connection, not even to the loopback
SSH port, and nothing runs sudo or edits the SSH server's configuration.

Removing a key does not close what it already opened, so `omh mobile unpair` then ends this account's sshd processes that
run the phone's command (`end_phone_connections()`), found with one fixed `ps`.
"""

from __future__ import annotations

import base64
import binascii
import glob
import hashlib
import ipaddress
import json
import os
import re
import shlex
import signal
import struct
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from ..plugin_bundle.omh.net_scope import is_tailscale_address
from .mobile_status import Reader, Runner

PAIR_SCHEMA_VERSION = "omh_mobile_pair/v1"
PAIRS_SCHEMA_VERSION = "omh_mobile_pairs/v1"
UNPAIR_SCHEMA_VERSION = "omh_mobile_unpair/v1"
CODE_SCHEMA_VERSION = "omh_mobile_code/v1"

# The comment the app gives its key (`KEY_COMMENT` in apps/omh-mobile/src-tauri/src/keys.rs), and the tag that marks
# a line as the app's: `unpair` removes only lines whose comment starts with it.
KEY_TAG = "omh-mobile"
KEY_TYPE = "ssh-ed25519"
# `restrict` turns off the terminal, port, agent and X11 forwarding, ~/.ssh/rc and anything a later OpenSSH adds.
RESTRICTIONS = "restrict"
SSH_COMMAND = ("mobile", "ssh-command")
ACCESS_NOTICE = (
    "A paired phone can chat with your bots and allow what they ask for, once or for a session. Bots can run "
    "programs on this computer. The phone gets no terminal. Pair only a phone you trust."
)
OLD_KEY_MESSAGE = (
    "This phone was paired by an older omh-mobile app. The terminal was removed. Install the new app and pair again."
)
MAX_NAME = 40

# What the app sends (`$SHELL -lc '<command>'`, apps/omh-mobile/src-tauri/src/ssh.rs) and the bare commands, mapped
# to what `omh mobile ssh-command` runs. This filters the SSH request only.
_APP_COMMANDS = {
    "omh mobile status --json": "status_json",
    "omh mobile status": "status_text",
    "omh mobile chat": "chat",
    # what the app before the chat asks for; refused with OLD_KEY_MESSAGE
    "omh mobile session": "old_session",
    "omh mobile session --hermes": "old_session",
}

_COMMAND_OPTION = re.compile(r'(?:^|,)command="((?:[^"\\]|\\.)*)"', re.IGNORECASE)
_KEY_TYPE_PREFIXES = ("ssh-", "ecdsa-sha2-", "sk-ssh-", "sk-ecdsa-sha2-")
_ED25519_KEY_BYTES = 32


class PairError(Exception):
    """A refusal with a stable code for `--json` readers."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PublicKey:
    key_type: str
    blob_b64: str

    @property
    def fingerprint(self) -> str:
        return key_fingerprint(self.blob_b64)


def key_fingerprint(blob_b64: str) -> str:
    """`SHA256:<base64, no padding>` of the key blob, as `ssh-keygen -l` and the app print it."""
    digest = hashlib.sha256(base64.b64decode(blob_b64)).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def app_command(original: str | None) -> str | None:
    """Which of the app's commands `SSH_ORIGINAL_COMMAND` asks for, or None for anything else.

    Exact strings only: the app's `$SHELL -lc '<command>'` form and the bare command, nothing parsed out of a longer
    line, so no other argument, redirection or second command can ride along.
    """
    if original is None:
        return None
    text = original.strip()
    wrapper = "$SHELL -lc '"
    if text.startswith(wrapper) and text.endswith("'"):
        text = text[len(wrapper):-1]
    return _APP_COMMANDS.get(text)


# ---------------------------------------------------------------------------
# the key and the line


def parse_public_key(text: str) -> PublicKey:
    """The one ed25519 public key in `text`: `ssh-ed25519 <base64> [comment]`, nothing before it, one line."""
    stripped = text.strip()
    if not stripped:
        raise PairError("invalid_key", "No key given. Paste the line the app copies (it starts with ssh-ed25519).")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in stripped):
        raise PairError("invalid_key", "The key must be one line. Paste only the line the app copies.")
    parts = stripped.split()
    key_type = parts[0]
    if key_type != KEY_TYPE:
        if key_type.startswith(_KEY_TYPE_PREFIXES):
            raise PairError("invalid_key", f"Only {KEY_TYPE} keys are paired (the app's key is one); this is {key_type}.")
        raise PairError(
            "invalid_key",
            f"The line must start with {KEY_TYPE}; options or anything else before the key are not accepted.",
        )
    if len(parts) < 2:
        raise PairError("invalid_key", "The key has no key data after ssh-ed25519.")
    blob_b64 = parts[1]
    try:
        blob = base64.b64decode(blob_b64, validate=True)
    except (binascii.Error, ValueError):
        raise PairError("invalid_key", "The key data is not valid base64.") from None
    if not _is_ed25519_blob(blob):
        raise PairError("invalid_key", "The key data is not an ssh-ed25519 public key.")
    return PublicKey(KEY_TYPE, base64.b64encode(blob).decode("ascii"))


def _is_ed25519_blob(blob: bytes) -> bool:
    """`string "ssh-ed25519"` then `string <32 bytes>`, and nothing after (RFC 8709)."""
    name = KEY_TYPE.encode("ascii")
    expected = struct.pack(">I", len(name)) + name + struct.pack(">I", _ED25519_KEY_BYTES)
    return len(blob) == len(expected) + _ED25519_KEY_BYTES and blob.startswith(expected)


def omh_invocation(executable: str, home_options: list[str]) -> list[str]:
    """This install's `omh`, as the forced command runs it: its interpreter by absolute path, as `session` does."""
    return [executable, "-P", "-m", "omh.cli", *home_options]


def forced_command(invocation: list[str], fingerprint: str) -> str:
    """The shell line sshd runs for a paired key (through the account's shell, as `$SHELL -c <line>`).

    It starts the login shell, so the login PATH applies, and runs this install's `omh mobile ssh-command` there.
    `--phone` says which key it is: sshd does not tell the command, and the phone's own data is not trusted for it.
    """
    inner = shlex.join([*invocation, *SSH_COMMAND, "--phone", fingerprint])
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in inner) or "\\" in inner:
        raise PairError(
            "unsafe_path",
            "The path of this omh install has a backslash or a control character, which an authorized_keys "
            "command cannot carry safely.",
        )
    return "exec $SHELL -lc " + shlex.quote(inner)


def _dispatcher_options(command: str) -> str:
    """The exact options this install writes. Escape embedded quotes for authorized_keys."""
    quoted = command.replace('"', '\\"')
    return f'command="{quoted}",{RESTRICTIONS}'


def authorized_keys_line(key: PublicKey, command: str, name: str = "") -> str:
    return f"{_dispatcher_options(command)} {key.key_type} {key.blob_b64} {f'{KEY_TAG} {name}'.rstrip()}"


def phone_name(text: str) -> str:
    """The name the person gives a phone, as it may stand in the key line's comment."""
    name = " ".join(text.split())
    if len(name) > MAX_NAME or not name.isprintable():
        raise PairError("invalid_name", f"A phone's name is at most {MAX_NAME} letters, on one line.")
    return name


def paired_phone(home: Path, fingerprint: str) -> KeyLine | None:
    """The tagged line of this phone, or None: it was removed, and a connection it still has may start nothing."""
    try:
        rows = paired_lines(_read_lines(authorized_keys_path(home)))
    except OSError:
        return None
    return next((line for _number, line in rows if _fingerprint_of(line) == fingerprint), None)


def old_phone_paired(home: Path) -> bool:
    """Whether a key line from before the chat (no `--phone`) is left: such a key does not say which one it is."""
    try:
        lines = [parse_key_line(raw) for raw in _read_lines(authorized_keys_path(home))]
    except OSError:
        return False
    return any(line is not None and line.limited and "--phone " not in line.options for line in lines)


@dataclass(frozen=True)
class KeyLine:
    """One key line of an authorized_keys file: its options (may be empty), key and comment."""

    options: str
    key_type: str
    blob_b64: str
    comment: str

    @property
    def tagged(self) -> bool:
        return self.comment.split(" ", 1)[0] == KEY_TAG if self.comment else False

    @property
    def name(self) -> str:
        return self.comment.partition(" ")[2].strip() if self.tagged else ""

    @property
    def limited(self) -> bool:
        """The line makes sshd run `omh mobile ssh-command`. Without it (a key pasted by hand) the key opens a shell."""
        command = _COMMAND_OPTION.search(self.options)
        return command is not None and " ".join(SSH_COMMAND) in command[1]


def parse_key_line(line: str) -> KeyLine | None:
    """The key a line of authorized_keys holds; None for a blank line, a comment or a line it cannot read."""
    text = line.strip()
    if not text or text.startswith("#"):
        return None
    options = ""
    if not text.startswith(_KEY_TYPE_PREFIXES):
        end = _options_end(text)
        if end is None:
            return None
        options, text = text[:end], text[end:].lstrip()
    fields = text.split(None, 2)
    if len(fields) < 2 or not fields[0].startswith(_KEY_TYPE_PREFIXES):
        return None
    comment = fields[2].strip() if len(fields) == 3 else ""
    return KeyLine(options, fields[0], fields[1], comment)


def _options_end(text: str) -> int | None:
    """Index of the first whitespace outside double quotes (`\\"` inside quotes is a quote); None if there is none."""
    quoted = False
    index = 0
    while index < len(text):
        ch = text[index]
        if quoted and ch == "\\" and text[index + 1:index + 2] == '"':
            index += 2
            continue
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch in " \t":
            return index
        index += 1
    return None


# ---------------------------------------------------------------------------
# the authorized_keys file


def authorized_keys_path(home: Path) -> Path:
    return home / ".ssh" / "authorized_keys"


def _read_lines(path: Path) -> list[str]:
    """The file's lines with their line ends, decoded so that writing them back gives the same bytes."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    return data.decode("utf-8", errors="surrogateescape").splitlines(keepends=True)


def _encode(lines: list[str]) -> bytes:
    return "".join(lines).encode("utf-8", errors="surrogateescape")


@dataclass(frozen=True)
class Plan:
    status: str
    lines: list[str]
    line_numbers: list[int]

    @property
    def changes(self) -> bool:
        return self.status in {"paired", "updated", "unpaired"}


def plan_pair(lines: list[str], key: PublicKey, line: str) -> Plan:
    """What pairing `key` does to these lines: append, replace an older tagged line, nothing, or refuse.

    - The key is not there: the line is appended (a missing final newline is added first).
    - It is there as exactly this line: `already_paired`, nothing changes.
    - It is there only on lines tagged `omh-mobile` (an earlier pair, or the raw line pasted by hand): the first is
      replaced in place by this line and any other tagged copy is dropped (`updated`).
    - It is there on a tagged line from before the chat (no `--phone`): `old_key`. A debug build of the old app may
      have leaked that key, so it does not get the chat; the new app makes its own. `unlimited_key` when that line
      does not even run omh's command: the key opens a full terminal until the person removes it.
    - It is there on a line without the tag: `conflict`. That line belongs to the person; nothing changes.
    """
    matches = []
    for index, raw in enumerate(lines):
        parsed = parse_key_line(raw)
        if parsed is not None and parsed.key_type == key.key_type and parsed.blob_b64 == key.blob_b64:
            matches.append((index, raw, parsed))
    numbers = [index + 1 for index, _raw, _parsed in matches]
    if not matches:
        prefix = list(lines)
        if prefix and not prefix[-1].endswith(("\n", "\r")):
            prefix[-1] += "\n"
        return Plan("paired", [*prefix, line + "\n"], [len(prefix) + 1])
    if any(not parsed.tagged for _index, _raw, parsed in matches):
        return Plan("conflict", list(lines), [n for n, (_i, _r, p) in zip(numbers, matches) if not p.tagged])
    phone = f"--phone {key.fingerprint}"
    if any(phone not in parsed.options for _index, _raw, parsed in matches):
        unlimited = any(not parsed.limited for _index, _raw, parsed in matches)
        return Plan("unlimited_key" if unlimited else "old_key", list(lines), numbers)
    if len(matches) == 1 and matches[0][1].rstrip("\r\n") == line:
        return Plan("already_paired", list(lines), numbers)
    first = matches[0][0]
    drop = {index for index, _raw, _parsed in matches[1:]}
    ending = lines[first][len(lines[first].rstrip("\r\n")):] or "\n"
    updated = [line + ending if i == first else raw for i, raw in enumerate(lines) if i not in drop]
    return Plan("updated", updated, [first + 1])


def plan_unpair(lines: list[str], *, fingerprint: str | None) -> tuple[Plan, list[KeyLine]]:
    """Drop the tagged lines for `fingerprint`, or every tagged line when it is None. Untagged lines always stay."""
    kept: list[str] = []
    removed: list[KeyLine] = []
    numbers: list[int] = []
    for index, raw in enumerate(lines):
        parsed = parse_key_line(raw)
        if parsed is not None and parsed.tagged and (fingerprint is None or _fingerprint_of(parsed) == fingerprint):
            removed.append(parsed)
            numbers.append(index + 1)
        else:
            kept.append(raw)
    return Plan("unpaired" if removed else "not_paired", kept, numbers), removed


def paired_lines(lines: list[str]) -> list[tuple[int, KeyLine]]:
    return [(index + 1, parsed) for index, raw in enumerate(lines)
            if (parsed := parse_key_line(raw)) is not None and parsed.tagged]


def _fingerprint_of(line: KeyLine) -> str | None:
    try:
        return key_fingerprint(line.blob_b64)
    except (binascii.Error, ValueError):
        return None


def write_atomic(path: Path, data: bytes) -> Path:
    """Write `path` whole: a temporary file beside it, fsynced, then renamed over it.

    `~/.ssh` is made 0700 when missing. A new file is 0600; an existing one keeps its mode. When `path` is a link,
    its target is written, so a dotfiles link stays a link.
    """
    target = Path(os.path.realpath(path)) if path.is_symlink() else path
    directory = target.parent
    if not directory.exists():
        directory.mkdir(mode=0o700, parents=True)
        os.chmod(directory, 0o700)
    try:
        mode = target.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = 0o600
    fd, temp = tempfile.mkstemp(prefix=".authorized_keys.", dir=directory)
    done = False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        os.replace(temp, target)
        done = True
    finally:
        if not done:
            Path(temp).unlink(missing_ok=True)
    return target


def permission_warnings(path: Path) -> list[str]:
    """What would make sshd's StrictModes ignore the file: ~/.ssh or the file writable by group or others."""
    warnings = []
    for item, label in ((path.parent, "~/.ssh"), (path, "authorized_keys")):
        try:
            mode = item.stat().st_mode & 0o777
        except OSError:
            continue
        if mode & 0o022:
            fix = "chmod 700 ~/.ssh" if item == path.parent else "chmod 600 ~/.ssh/authorized_keys"
            warnings.append(f"{label} is writable by others ({oct(mode)}), so sshd ignores the key: run `{fix}`.")
    return warnings


# ---------------------------------------------------------------------------
# host facts: what to type into the app


_LAUNCHCTL_SSHD_RE = re.compile(r'"com\.openssh\.sshd"\s*=>\s*(\w+)')
_IFCONFIG_INET_RE = re.compile(r"^\s*inet\s+(\d+\.\d+\.\d+\.\d+)\b", re.MULTILINE)
_IP_ADDR_INET_RE = re.compile(r"\binet\s+(\d+\.\d+\.\d+\.\d+)/\d+")
_SSHD_PORT_RE = re.compile(r"^\s*Port\s+(\d+)\s*$", re.MULTILINE | re.IGNORECASE)
_HOSTNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$")
# macOS installs the CLI inside the app bundle; the standalone command is not always on PATH.
_TAILSCALE_MAC_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def remote_login_state(*, platform: str, run: Runner) -> bool | None:
    """Whether this computer's SSH server is on: True, False, or None when it cannot be read without sudo."""
    if platform == "darwin":
        result = run(["launchctl", "print-disabled", "system"])
        if result is None or result[0] != 0:
            return None
        match = _LAUNCHCTL_SSHD_RE.search(result[1])
        if match is None:
            return None
        # `enabled` (and `false`, "not disabled", on older macOS) is Remote Login on.
        return {"enabled": True, "false": True, "disabled": False, "true": False}.get(match.group(1))
    if platform.startswith("linux"):
        result = run(["systemctl", "is-active", "ssh.service", "sshd.service", "ssh.socket"])
        if result is None:
            return None
        states = result[1].split()
        if not states:
            return None
        return "active" in states
    return None


def ssh_port(*, platform: str, read: Reader) -> int:
    """22, or on Linux the first `Port` in sshd_config. macOS's launchd listens on 22 whatever sshd_config says."""
    if platform.startswith("linux"):
        for path in ["/etc/ssh/sshd_config", *sorted(glob.glob("/etc/ssh/sshd_config.d/*.conf"))]:
            text = read(path)
            match = _SSHD_PORT_RE.search(text or "")
            if match and 0 < int(match.group(1)) < 65536:
                return int(match.group(1))
    return 22


@dataclass(frozen=True)
class TailscaleInfo:
    """What `tailscale status --json` said about this node; `available` is False when it could not be read."""

    backend_state: str
    dns_name: str | None
    ips: frozenset[str]

    @property
    def running(self) -> bool:
        return self.backend_state == "Running"


def parse_tailscale_status(text: str) -> TailscaleInfo | None:
    """Read `BackendState` and `Self` from `tailscale status --json`; None on anything else."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("BackendState"), str):
        return None
    self_row = data.get("Self")
    if not isinstance(self_row, dict):
        self_row = {}
    dns = self_row.get("DNSName")
    dns_name = None
    if isinstance(dns, str):
        name = dns.strip().rstrip(".").lower()
        if name and len(name) <= 253 and _HOSTNAME_RE.match(name):
            dns_name = name
    raw_ips = self_row.get("TailscaleIPs")
    ips: set[str] = set()
    if isinstance(raw_ips, list):
        for value in raw_ips:
            if isinstance(value, str):
                try:
                    ips.add(str(ipaddress.ip_address(value.strip())))
                except ValueError:
                    continue
    return TailscaleInfo(backend_state=data["BackendState"], dns_name=dns_name, ips=frozenset(ips))


def tailscale_status(*, platform: str, run: Runner) -> TailscaleInfo | None:
    """`tailscale status --json`, or None when the CLI is missing, cannot reach the daemon, or prints other text."""
    result = run(["tailscale", "status", "--json"])
    if result is None and platform == "darwin":
        result = run([_TAILSCALE_MAC_APP, "status", "--json"])
    if result is None or result[0] != 0:
        return None
    return parse_tailscale_status(result[1])


def host_candidates(*, platform: str, run: Runner, node_name: str,
                    tailscale: TailscaleInfo | None = None) -> list[dict[str, str]]:
    """Names and IPv4 addresses the phone may reach this computer by, most useful first.

    When `tailscale status --json` works, its MagicDNS name (`tailscale_name`) comes after LAN addresses and before
    Tailscale IPs, and an address in `100.64.0.0/10` is only `tailscale_range` when Tailscale reports it as this
    node's own (`Self.TailscaleIPs`); any other address in that shared carrier-grade-NAT range is `other`.
    Without Tailscale status, the earlier `100.64.0.0/10` heuristic is kept.
    """
    if tailscale is None:
        tailscale = tailscale_status(platform=platform, run=run)
    candidates: list[dict[str, str]] = []
    addresses: list[str] = []
    if platform == "darwin":
        result = run(["scutil", "--get", "LocalHostName"])
        if result is not None and result[0] == 0 and result[1].strip():
            candidates.append({"host": result[1].strip() + ".local", "kind": "local_name"})
        result = run(["ifconfig"])
        if result is not None and result[0] == 0:
            addresses = _IFCONFIG_INET_RE.findall(result[1])
    elif platform.startswith("linux"):
        if node_name:
            candidates.append({"host": node_name, "kind": "host_name"})
        result = run(["ip", "-o", "-4", "addr", "show"])
        if result is not None and result[0] == 0:
            addresses = _IP_ADDR_INET_RE.findall(result[1])
    elif node_name:
        candidates.append({"host": node_name, "kind": "host_name"})
    ranked: list[tuple[int, dict[str, str]]] = []
    seen: set[str] = set()
    for text in addresses:
        try:
            address = ipaddress.ip_address(text)
        except ValueError:
            continue
        if text in seen or address.is_loopback or address.is_link_local or address.is_unspecified:
            continue
        seen.add(text)
        if is_tailscale_address(address):
            # Shared with carrier-grade NAT: only Tailscale's own report makes this a Tailscale address.
            if tailscale is not None and text not in tailscale.ips:
                ranked.append((3, {"host": text, "kind": "other"}))
            else:
                ranked.append((2, {"host": text, "kind": "tailscale_range"}))
        elif address.is_private:
            ranked.append((0, {"host": text, "kind": "lan"}))
        else:
            ranked.append((3, {"host": text, "kind": "other"}))
    if tailscale is not None and tailscale.running and tailscale.dns_name:
        ranked.append((1, {"host": tailscale.dns_name, "kind": "tailscale_name"}))
    candidates.extend(row for _rank, row in sorted(ranked, key=lambda pair: pair[0]))
    return candidates


def host_key_fingerprints(*, key_dir: str, read: Reader) -> list[dict[str, str]]:
    """The SHA256 fingerprint of each `ssh_host_*_key.pub`, ed25519 first (the key the app is usually shown)."""
    rows = []
    for path in sorted(glob.glob(os.path.join(key_dir, "ssh_host_*_key.pub"))):
        parsed = parse_key_line(read(path) or "")
        if parsed is None:
            continue
        fingerprint = _fingerprint_of(parsed)
        if fingerprint is not None:
            rows.append({"type": parsed.key_type, "fingerprint": fingerprint, "path": path})
    return sorted(rows, key=lambda row: (row["type"] != KEY_TYPE, row["type"]))


def account_name() -> str:
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, AttributeError):
        import getpass

        return getpass.getuser()


def connect_facts(*, platform: str, run: Runner, read: Reader, node_name: str, user: str,
                  key_dir: str = "/etc/ssh") -> dict[str, Any]:
    tailscale = tailscale_status(platform=platform, run=run)
    return {
        "host_candidates": host_candidates(platform=platform, run=run, node_name=node_name, tailscale=tailscale),
        "port": ssh_port(platform=platform, read=read),
        "user": user,
        "host_key_fingerprints": host_key_fingerprints(key_dir=key_dir, read=read),
        "remote_login_on": remote_login_state(platform=platform, run=run),
        "tailscale_running": None if tailscale is None else tailscale.running,
    }


def next_steps(*, platform: str, facts: dict[str, Any], status: str, warnings: list[str]) -> list[str]:
    """What the person still does: the steps that need sudo or a settings window are theirs, never run here."""
    steps = list(warnings)
    remote_login = facts["remote_login_on"]
    if remote_login is not True:
        if platform == "darwin":
            steps.append(
                "Turn on Remote Login: System Settings > General > Sharing > Remote Login (allow your user), "
                "or run `sudo systemsetup -setremotelogin on`."
            )
        elif platform.startswith("linux"):
            steps.append(
                "Install and start the SSH server, for example `sudo apt install openssh-server` then "
                "`sudo systemctl enable --now ssh` (the package and service names differ by distribution)."
            )
        else:
            steps.append("Make sure an SSH server is running on this computer for this user.")
        if remote_login is None:
            steps[-1] = "Could not tell whether the SSH server is on. " + steps[-1]
    if facts.get("tailscale_running") is False:
        steps.append(
            "Tailscale is not running on this computer. Start Tailscale, then run `omh mobile pair --dry-run` again "
            "to get its Tailscale name as a host candidate."
        )
    if status in {"paired", "updated", "already_paired"}:
        steps.append("In the app, enter one of the host candidates, the port and the user, then tap Check the computer.")
        if facts["host_key_fingerprints"]:
            steps.append("Pin the computer's key in the app only if the fingerprint it shows is one of the host key fingerprints.")
        else:
            steps.append(
                "No host key could be read yet (macOS makes them at the first SSH connection). After the app shows "
                "a fingerprint, compare it with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` before pinning."
            )
    return steps



def connection_codes(facts: dict[str, Any], *, name: str) -> dict[str, Any]:
    """The `omh_mobile_code/v1` payload: one `omhmobile://add` link for each host the phone may use.

    The app reads the link (`apps/omh-mobile/src-tauri/src/code.rs`), shows what it says and pins only a host key it
    names. Nothing in it is secret, and it lets no phone in: that takes `omh mobile pair`.
    """
    keys = [row["fingerprint"].removeprefix("SHA256:").translate(str.maketrans("+/", "-_"))
            for row in facts["host_key_fingerprints"][:3]]
    codes = []
    for row in facts["host_candidates"] if keys else []:
        query = [("v", "1"), ("n", name[:MAX_NAME] or row["host"][:MAX_NAME]), ("h", row["host"]),
                 ("p", str(facts["port"])), ("u", facts["user"]), *(("k", key) for key in keys)]
        codes.append({**row, "link": "omhmobile://add?" + urlencode(query, quote_via=quote)})
    return {
        "schema_version": CODE_SCHEMA_VERSION,
        "name": name,
        "user": facts["user"],
        "port": facts["port"],
        "remote_login_on": facts["remote_login_on"],
        "host_key_fingerprints": [row["fingerprint"] for row in facts["host_key_fingerprints"][:3]],
        "codes": codes,
    }


# ---------------------------------------------------------------------------
# the three operations, as payloads


def pair(key_text: str, *, home: Path, invocation: list[str], dry_run: bool, facts: dict[str, Any],
         platform: str, name: str = "") -> tuple[dict[str, Any], int]:
    """Pair the key: the `omh_mobile_pair/v1` payload and the exit code (0 paired, 1 refused or failed, 2 bad key)."""
    path = authorized_keys_path(home)
    payload: dict[str, Any] = {
        "schema_version": PAIR_SCHEMA_VERSION,
        "access_notice": ACCESS_NOTICE,
        "status": "error",
        "dry_run": dry_run,
        "changed": False,
        "authorized_keys": str(path),
        "line_numbers": [],
        "key_fingerprint": None,
        "line": None,
        **facts,
        "next_steps": [],
        "error": None,
    }
    try:
        key = parse_public_key(key_text)
        payload["key_fingerprint"] = key.fingerprint
        line = authorized_keys_line(key, forced_command(invocation, key.fingerprint), phone_name(name))
        payload["line"] = line
        plan = plan_pair(_read_lines(path), key, line)
    except PairError as error:
        payload["status"] = error.code
        payload["error"] = {"code": error.code, "message": error.message}
        return payload, 2 if error.code == "invalid_key" else 1
    except OSError as error:
        payload["error"] = {"code": "read_failed", "message": f"Could not read {path}: {error}"}
        return payload, 1
    payload["status"] = plan.status
    payload["line_numbers"] = plan.line_numbers
    if plan.status == "conflict":
        numbers = ", ".join(str(n) for n in plan.line_numbers)
        payload["error"] = {
            "code": "conflict",
            "message": f"This key is already in {path} (line {numbers}) without the {KEY_TAG} tag. That line is "
                       "yours, so it is left as it is: remove it, then pair again.",
        }
        return payload, 1
    if plan.status == "unlimited_key":
        payload["error"] = {
            "code": "unlimited_key",
            "message": f"This key still opens a full terminal as your account: its line in {path} was pasted by hand, "
                       f"without omh's limit. Remove it now with `omh mobile unpair {key.fingerprint}`, then install "
                       "the new app, which makes a new key, and pair again.",
        }
        return payload, 1
    if plan.status == "old_key":
        payload["error"] = {
            "code": "old_key",
            "message": f"{OLD_KEY_MESSAGE} The new app makes a new key. To remove this one: "
                       f"`omh mobile unpair {key.fingerprint}`.",
        }
        return payload, 1
    if plan.changes and not dry_run:
        try:
            write_atomic(path, _encode(plan.lines))
        except OSError as error:
            payload["status"] = "error"
            payload["error"] = {"code": "write_failed", "message": f"Could not write {path}: {error}"}
            return payload, 1
        payload["changed"] = True
    payload["next_steps"] = next_steps(platform=platform, facts=facts, status=plan.status,
                                       warnings=permission_warnings(path))
    return payload, 0


def list_pairs(*, home: Path, invocation: list[str]) -> tuple[dict[str, Any], int]:
    """Compare each tagged line's SSH options with the exact ones this installation would write."""
    path = authorized_keys_path(home)
    payload: dict[str, Any] = {
        "schema_version": PAIRS_SCHEMA_VERSION,
        "access_notice": ACCESS_NOTICE,
        "authorized_keys": str(path),
        "pairs": [],
        "error": None,
    }
    try:
        forced_command(invocation, "")  # refuses an install path that no key line can carry
        rows = paired_lines(_read_lines(path))
    except PairError as error:
        payload["error"] = {"code": error.code, "message": error.message}
        return payload, 1
    except OSError as error:
        payload["error"] = {"code": "read_failed", "message": f"Could not read {path}: {error}"}
        return payload, 1
    for number, line in rows:
        fingerprint = _fingerprint_of(line)
        payload["pairs"].append({
            "line_number": number, "key_type": line.key_type, "fingerprint": fingerprint, "name": line.name,
            "opens_terminal": not line.limited,
            "matches_dispatcher": fingerprint is not None
            and line.options == _dispatcher_options(forced_command(invocation, fingerprint)),
        })
    return payload, 0


def unpair(target: str | None, *, home: Path, remove_all: bool, dry_run: bool) -> tuple[dict[str, Any], int]:
    """Remove the tagged line for one key (its public line or `SHA256:` fingerprint), or every tagged line."""
    path = authorized_keys_path(home)
    payload: dict[str, Any] = {
        "schema_version": UNPAIR_SCHEMA_VERSION,
        "status": "error",
        "dry_run": dry_run,
        "changed": False,
        "authorized_keys": str(path),
        "removed": [],
        "paired": None,
        "connections": None,
        "error": None,
    }
    # Connections are looked for by account, so under `sudo` the phone's would be missed and none reported open.
    if hasattr(os, "geteuid") and home.exists() and home.stat().st_uid != os.geteuid():
        payload["status"] = "other_account"
        payload["error"] = {
            "code": "other_account",
            "message": f"{home} belongs to another account. Nothing changed. Run this as that account, without sudo.",
        }
        return payload, 1
    fingerprint: str | None = None
    try:
        if remove_all == bool(target):
            raise PairError("invalid_target", "Name one key (its public line or SHA256: fingerprint), or pass --all.")
        if target:
            text = target.strip()
            fingerprint = text if text.startswith("SHA256:") else parse_public_key(text).fingerprint
        plan, removed = plan_unpair(_read_lines(path), fingerprint=fingerprint)
    except PairError as error:
        payload["status"] = error.code
        payload["error"] = {"code": error.code, "message": error.message}
        return payload, 2
    except OSError as error:
        payload["error"] = {"code": "read_failed", "message": f"Could not read {path}: {error}"}
        return payload, 1
    payload["status"] = plan.status
    payload["removed"] = [
        {"line_number": number, "key_type": line.key_type, "fingerprint": _fingerprint_of(line)}
        for number, line in zip(plan.line_numbers, removed)
    ]
    payload["paired"] = len(paired_lines(plan.lines))
    if plan.changes and not dry_run:
        try:
            write_atomic(path, _encode(plan.lines))
        except OSError as error:
            payload["status"] = "error"
            payload["error"] = {"code": "write_failed", "message": f"Could not write {path}: {error}"}
            return payload, 1
        payload["changed"] = True
    return payload, 0


# ---------------------------------------------------------------------------
# open connections

PS_COMMAND = ["ps", "-axww", "-o", "pid=,ppid=,uid=,etime=,command="]
_CONNECTION_END_SECONDS = 2.0
_PHONE_COMMAND = re.compile(rf" -m omh\.cli .*(?<= ){' '.join(SSH_COMMAND)}(?: --phone (?P<phone>SHA256:[A-Za-z0-9+/]+))?$")


@dataclass(frozen=True)
class Process:
    pid: int
    ppid: int
    uid: int
    elapsed: str
    command: str

    @property
    def is_connection(self) -> bool:
        """The process sshd runs as the signed-in account for one connection; not its listener or privileged parent."""
        return self.command.startswith(("sshd: ", "sshd-session: ")) and "[" not in self.command

    @property
    def phone(self) -> str | None:
        """The fingerprint in the forced command of a paired key (or in the shell that starts it), as
        `forced_command()` writes it; "" for a key paired before that; None for any other process."""
        found = _PHONE_COMMAND.search(self.command)
        return (found["phone"] or "") if found else None


def parse_processes(text: str) -> dict[int, Process]:
    processes = {}
    for line in text.splitlines():
        fields = line.split(None, 4)
        if len(fields) == 5 and all(field.isdigit() for field in fields[:3]):
            pid, ppid, uid = (int(field) for field in fields[:3])
            processes[pid] = Process(pid, ppid, uid, fields[3], fields[4].strip())
    return processes


def end_phone_connections(*, run: Runner, kill: Callable[[int, int], None], uid: int, own_pid: int,
                          dry_run: bool, fingerprint: str | None = None) -> dict[str, Any]:
    """End this account's SSH connections that run a phone's command, and name every one that stays open.

    With `fingerprint` only that phone's, and those of keys paired before the line named the phone: sshd does not tell
    which key opened a connection, so all of these end, and one that is still paired connects again. A connection that
    runs nothing at the moment looks like any other SSH connection of the account: it is listed under `others`, never
    ended. It can start nothing any more, because `ssh-command` first looks the phone up in the file.
    """
    report: dict[str, Any] = {"checked": False, "ended": [], "still_open": [], "others": []}
    result = run(PS_COMMAND)
    if result is None or result[0] != 0:
        return report
    processes = parse_processes(result[1])
    report["checked"] = True
    connections = {pid for pid, process in processes.items() if process.uid == uid and process.is_connection}
    running = {process.ppid: process.phone for process in processes.values() if process.phone is not None}
    every_phone = connections & running.keys()
    phones = {pid for pid in every_phone if fingerprint is None or running[pid] in {"", fingerprint}}
    own: set[int] = set()
    pid = own_pid
    while pid in processes and pid not in own:
        own.add(pid)
        pid = processes[pid].ppid

    def row(number: int, **extra: str) -> dict[str, Any]:
        return {"pid": number, "open_for": processes[number].elapsed, **extra}

    report["others"] = [row(number) for number in sorted(connections - every_phone - own)]
    waiting = []
    for number in sorted(phones):
        if number in own:
            report["still_open"].append(row(number, reason="runs_this_command"))
        elif dry_run:
            report["ended"].append(row(number))
        else:
            try:
                kill(number, signal.SIGTERM)
                waiting.append(number)
            except ProcessLookupError:
                report["ended"].append(row(number))
            except OSError:
                report["still_open"].append(row(number, reason="could_not_end"))
    deadline = time.monotonic() + _CONNECTION_END_SECONDS
    while waiting:
        for number in list(waiting):
            try:
                kill(number, 0)
            except ProcessLookupError:
                waiting.remove(number)
                report["ended"].append(row(number))
            except OSError:
                pass
        if time.monotonic() >= deadline:
            break
        if waiting:
            time.sleep(0.05)
    report["still_open"] += [row(number, reason="could_not_end") for number in waiting]
    return report

"""Local Hermes bot inventory, opt-in profile documents and recorded model usage."""

from __future__ import annotations

import codecs
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import Lock
import time

from omh.tui import bot_board as board, profile_sessions as stores

_DOCUMENTS = {
    "USER.md": "memories/USER.md",
    "SOUL.md": "SOUL.md",
    "MEMORY.md": "memories/MEMORY.md",
    "AGENTS.md": "AGENTS.md",
}
_DOCUMENT_BYTES = 256 * 1024


def _home(profile):
    home = Path(profile["home"])
    if not home.is_absolute() or home.is_symlink() or home.parent.is_symlink() or (
        home.parent.name == "profiles" and home.parent.parent.is_symlink()
    ):
        raise OSError("Unsupported profile directory.")
    return home


_REPARSE_POINT = 0x0400


def _is_link(path):
    try:
        meta = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(meta.st_mode) or bool(getattr(meta, "st_file_attributes", 0) & _REPARSE_POINT)


def _regular(path, *, dir_fd=None):
    info = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError("Unsupported profile file.")
    return info


def _read(home, relative, limit):
    """Only fixed relative paths. Pin directories before opening the final component."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with ExitStack() as stack:
        path = home / relative
        name, folder = path, None
        if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
            folder = os.open(home, flags | os.O_DIRECTORY)
            stack.callback(os.close, folder)
            if path.parent != home:
                folder = os.open("memories", flags | os.O_DIRECTORY, dir_fd=folder)
                stack.callback(os.close, folder)
            name = path.name
        elif _is_link(home) or _is_link(path.parent) or _is_link(path):
            raise OSError("Linked document folder.")
        before = _regular(name, dir_fd=folder)
        with os.fdopen(os.open(name, flags, dir_fd=folder), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(before, opened) or opened.st_nlink != 1:
                raise OSError("Changed profile file.")
            return stream.read(limit + 1)


def _files(home):
    # Presence only. A refresh never reads the content of a person's documents.
    files = []
    for name, relative in _DOCUMENTS.items():
        path = home / relative
        try:
            if not _is_link(home) and not _is_link(path.parent) and not _is_link(path):
                _regular(path)
                files.append(name)
        except OSError:
            continue
    return files


def _display(home):
    try:
        data = _read(home, "profile.yaml", 65536)
        if len(data) <= 65536:
            return board._text(board._config_text(data.decode("utf-8-sig"), ("display_name",)))[:128]
    except (OSError, ValueError, RecursionError):
        pass
    return ""


def _gateway(home):
    """Only a running gateway with a matching process fingerprint can serve other profiles."""
    try:
        path = home / board.GATEWAY_STATE_FILE
        before = _regular(path)
        if before.st_size > board.GATEWAY_STATE_BYTES:
            raise ValueError()
        gateway = board.read_gateway(home)
        if gateway.elsewhere or gateway.problem:
            return None, "", "unknown"
        if not gateway.live or gateway.state == "stopped":
            return None, "", "offline"
        if not gateway.started or gateway.state != "running":
            return None, "", "unknown"
        # OMH 7.0's board verifies the process and writer stamps, but omits
        # code_version. Only project a version from that same file revision.
        record = json.loads(_read(home, board.GATEWAY_STATE_FILE, board.GATEWAY_STATE_BYTES))
        after = path.lstat()
        if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns:
            raise ValueError()
        if not isinstance(record, dict) or record.get("kind", "hermes-gateway") != "hermes-gateway":
            raise ValueError()
        version = record.get("code_version")
        if not isinstance(version, str) or not re.fullmatch(r"v?[0-9][A-Za-z0-9.+_-]{0,79}", version):
            version = ""
        return gateway, version, "online"
    except (OSError, ValueError, RecursionError, OverflowError):
        return None, "", "unknown"


def _platforms(gateway, name, host):
    result = []
    for platform in gateway.platforms:
        if not platform.current:
            continue
        # Unqualified keys are the launching profile's own listeners.
        owner, sep, key = platform.name.rpartition(":")
        if (owner if sep else host) != name or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key):
            continue
        state = platform.state if platform.state in board.PLATFORM_STATUSES else "unknown"
        result.append({"name": key, "state": state})
    return result


def _stamp(home):
    # The WAL can change for hours without an mtime update to the main file.
    stamps = []
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            meta = _regular(home / ("state.db" + suffix))
        except FileNotFoundError:
            if not suffix:
                return None
            stamps.append(None)
            continue
        # Reading a WAL updates its shared memory, so only track its identity.
        identity = meta.st_dev, meta.st_ino
        stamps.append(identity if suffix == "-shm" else (*identity, meta.st_size, meta.st_mtime_ns))
    return tuple(stamps)


def _label(value):
    # Never expose routing endpoints or their URL parameters as model labels.
    if not isinstance(value, str) or any(mark in value for mark in ("://", "?", "@", "=")):
        return ""
    return board._text(value)[:192]


def _number(value):
    return value if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0 else None


def _counter(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid usage counter.")
    return value


def _usage_rows(home, profile):
    # These counters include each main-loop and auxiliary delta once. The
    # sessions summary overlaps them and loses the route on a model switch.
    with stores._store(home) as (db, _):
        columns = stores._columns(db, "session_model_usage")
        if not columns:
            raise ValueError("No model accounting.")

        # Hermes stores an unknown cost as 0. A nonzero amount can also
        # predate cost_status or be an auxiliary estimate without a status.
        def cost(kind):
            field = kind + "_cost_usd"
            if field not in columns:
                return "NULL"
            status = f" OR cost_status = '{kind}'" if "cost_status" in columns else ""
            return f"SUM(CASE WHEN {field} > 0{status} THEN {field} END)"

        def total(col):
            return f"COALESCE(SUM({col}), 0)" if col in columns else "0"

        provider_col = "billing_provider" if "billing_provider" in columns else "''"
        first_col = "MIN(first_seen)" if "first_seen" in columns else "NULL"
        last_col = "MAX(last_seen)" if "last_seen" in columns else "NULL"
        rows = db.execute(f"""
            SELECT model, {provider_col}, {total('api_call_count')}, {total('input_tokens')}, {total('output_tokens')},
                   {total('cache_read_tokens')}, {total('cache_write_tokens')}, {total('reasoning_tokens')},
                   {cost('actual')}, {cost('estimated')}, {first_col}, {last_col}
            FROM session_model_usage GROUP BY model, {provider_col}
        """)
        return [
            {
                "profile": profile, "model": _label(model) or "unknown", "provider": _label(provider),
                "calls": _counter(calls), "input": _counter(inputs), "output": _counter(outputs),
                "cacheRead": _counter(cache_read), "cacheWrite": _counter(cache_write),
                "reasoning": _counter(reasoning), "actual": _number(actual),
                "estimated": _number(estimated), "first": _number(first), "last": _number(last),
            }
            for model, provider, calls, inputs, outputs, cache_read, cache_write, reasoning,
            actual, estimated, first, last in rows
        ]


class GatewayProfiles:
    def __init__(self, profiles):
        self.profiles = profiles
        self._starts = {}
        self._usage_cache = {}
        self._usage_lock = Lock()

    def snapshot(self):
        bots, hosts, owners, starts = {}, {}, {}, {}
        for name, profile in self.profiles.items():
            bot = bots[name] = {
                "name": name, "display": "", "model": profile.get("model", ""),
                "provider": profile.get("provider", ""), "omh": bool(profile.get("omh")),
                "host": "", "state": "unknown", "pid": None, "started": None,
                "agents": 0, "platforms": [], "files": [], "version": "", "running": False,
            }
            try:
                home = _home(profile)
            except OSError:
                continue
            bot.update(display=_display(home), files=_files(home))
            gateway, version, bot["state"] = _gateway(home)
            if gateway:
                # Linux converts boot ticks to wall time at every probe. Keep
                # the same epoch for sub-millisecond clock jitter so a poll
                # never changes a restart target or invalidates its revision.
                pid, started = self._starts.get(name, (None, 0))
                if pid != gateway.pid or abs(gateway.started - started) >= 0.001:
                    started = gateway.started
                starts[name] = gateway.pid, started
                hosts[name] = gateway, version
                for served in gateway.served:
                    owners.setdefault(served, set()).add(name)

        for name, bot in bots.items():
            host = name
            if name not in hosts:
                candidates = owners.get(name, set())
                if len(candidates) != 1:
                    continue
                host = next(iter(candidates))
                bot["state"] = "shared"
            gateway, version = hosts[host]
            bot.update(
                host=host, pid=gateway.pid, started=starts[host][1], version=version,
                # The host's count is process-wide. Never multiply it by its roster.
                agents=gateway.active_agents if name == host else 0,
                platforms=_platforms(gateway, name, host), running=gateway.restart_requested,
            )
        self._starts = starts
        return {"bots": list(bots.values())}

    def document(self, profile, name):
        if not isinstance(profile, str) or profile not in self.profiles:
            raise ValueError("Choose a registered Hermes profile.")
        if not isinstance(name, str) or name not in _DOCUMENTS:
            raise ValueError("Choose a supported profile document.")
        try:
            data = _read(_home(self.profiles[profile]), _DOCUMENTS[name], _DOCUMENT_BYTES)
            if b"\x00" in data:
                raise ValueError()
            truncated = len(data) > _DOCUMENT_BYTES
            decoder = codecs.getincrementaldecoder("utf-8-sig")()
            text = decoder.decode(data[:_DOCUMENT_BYTES], final=not truncated)
            return {"text": text.replace("\r\n", "\n").replace("\r", "\n"), "truncated": truncated}
        except (OSError, ValueError):
            raise ValueError("This profile document is unavailable.") from None

    def usage(self):
        rows, seen, issues = [], set(), 0
        with self._usage_lock:
            for name, profile in self.profiles.items():
                try:
                    home = _home(profile)
                    stamp = _stamp(home)
                    if not stamp or stamp[0][:2] in seen:
                        continue
                    seen.add(stamp[0][:2])
                    cached = self._usage_cache.get(name)
                    if not cached or cached[0] != stamp or time.monotonic() - cached[1] >= 30:
                        cached = stamp, time.monotonic(), _usage_rows(home, name)
                        self._usage_cache[name] = cached
                    rows.extend(dict(row) for row in cached[2])
                except (OSError, sqlite3.Error, ValueError, OverflowError):
                    issues += 1
        rows.sort(key=lambda row: -(row["last"] or 0))
        return {"rows": rows, "issues": issues}

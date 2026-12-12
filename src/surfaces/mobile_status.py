"""`omh_mobile_status/v1`: what the omh-mobile phone app shows about the computer it links to.

One payload with the host, its CPU, memory, disk and battery, a projection of
the HUD payload, a projection of the menu bar status payload, the state of
the one tmux session `omh mobile session` opens, and the newest DAG runs
(`docs/OMH-MOBILE.md`).

Everything is read on this computer: files under `/proc` and `/sys`, the
standard library, and a few fixed read-only commands (`sysctl`, `vm_stat`,
`pmset`, `tmux list-sessions`), each with a short timeout and no shell. No
network call. A value that cannot be observed is `None`, never `0` or `False`.
"""

from __future__ import annotations

import os
import platform as platform_module
import re
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..paths import OmhPaths

MOBILE_STATUS_SCHEMA_VERSION = "omh_mobile_status/v1"
MOBILE_SESSION_NAME = "omh-mobile"
# The tmux session `omh mobile session --hermes` opens: the Hermes Agent TUI, beside the omh one.
HERMES_MOBILE_SESSION_NAME = "hermes-mobile"
_PROBE_TIMEOUT_SECONDS = 2.0

# (returncode, stdout, stderr), or None when the command could not start or timed out.
Runner = Callable[[list[str]], "tuple[int, str, str] | None"]
# File text, or None when it cannot be read.
Reader = Callable[[str], "str | None"]


def run_probe(argv: list[str]) -> tuple[int, str, str] | None:
    """Run one fixed read-only command without a shell; None when it cannot start or overruns its timeout."""
    try:
        result = subprocess.run(
            argv,
            text=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=_PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None
    return result.returncode, result.stdout, result.stderr


def read_probe_file(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def build_mobile_status_payload(
    paths: OmhPaths,
    *,
    platform: str | None = None,
    run: Runner | None = None,
    read: Reader | None = None,
    which: Callable[[str], str | None] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The whole `omh_mobile_status/v1` payload; the HUD and menu bar parts come from their own producers.

    `platform`, `run`, `read`, `which` and `now` stand in for the host in tests; each defaults to the real one.
    """
    from ..hud import build_hud_payload
    from .menubar_status import build_menubar_status_payload

    platform = platform or sys.platform
    run = run or run_probe
    read = read or read_probe_file
    which = which or shutil.which
    moment = now or datetime.now(timezone.utc)
    return {
        "schema_version": MOBILE_STATUS_SCHEMA_VERSION,
        "generated_at": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": host_snapshot(platform=platform, run=run, read=read, now=moment),
        "system": system_snapshot(platform=platform, run=run, read=read),
        "omh": omh_projection(build_hud_payload(paths)),
        "runs": runs_projection(build_menubar_status_payload(paths)),
        "session": session_snapshot(platform=platform, run=run, which=which),
        "dag": dag_projection(paths),
    }


# ---------------------------------------------------------------------------
# host


def host_snapshot(*, platform: str, run: Runner, read: Reader, now: datetime) -> dict[str, Any]:
    return {
        "name": platform_module.node() or None,
        "os": platform,
        "os_version": platform_module.release() or None,
        "arch": platform_module.machine() or None,
        "uptime_seconds": _uptime_seconds(platform=platform, run=run, read=read, now=now),
    }


def _uptime_seconds(*, platform: str, run: Runner, read: Reader, now: datetime) -> int | None:
    if platform == "darwin":
        return _darwin_uptime(run, now)
    if platform.startswith("linux"):
        text = read("/proc/uptime")
        if text:
            try:
                return int(float(text.split()[0]))
            except (ValueError, IndexError):
                return None
        return None
    if platform == "win32":
        return _windows_uptime_seconds()
    return None


_BOOTTIME_RE = re.compile(r"\bsec\s*=\s*(\d+)")


def _darwin_uptime(run: Runner, now: datetime) -> int | None:
    result = run(["sysctl", "-n", "kern.boottime"])
    if result is None or result[0] != 0:
        return None
    match = _BOOTTIME_RE.search(result[1])
    if match is None:
        return None
    seconds = int(now.timestamp()) - int(match.group(1))
    return seconds if seconds >= 0 else None


# ---------------------------------------------------------------------------
# system


def system_snapshot(*, platform: str, run: Runner, read: Reader) -> dict[str, Any]:
    return {
        "cpu": _cpu(),
        "memory": _memory(platform=platform, run=run, read=read),
        "disk": _disk(platform),
        "battery": _battery(platform=platform, run=run, read=read),
    }


def _cpu() -> dict[str, Any]:
    load: tuple[float | None, float | None, float | None] = (None, None, None)
    getloadavg = getattr(os, "getloadavg", None)
    if getloadavg is not None:
        try:
            one, five, fifteen = getloadavg()
            load = (round(one, 2), round(five, 2), round(fifteen, 2))
        except OSError:
            pass
    return {"cores": os.cpu_count(), "load_1m": load[0], "load_5m": load[1], "load_15m": load[2]}


def _memory(*, platform: str, run: Runner, read: Reader) -> dict[str, Any]:
    total: int | None = None
    used: int | None = None
    if platform == "darwin":
        total, used = _darwin_memory(run)
    elif platform.startswith("linux"):
        total, used = _linux_memory(read("/proc/meminfo"))
    elif platform == "win32":
        total, used = _windows_memory()
    return {"total_bytes": total, "used_bytes": used}


def _darwin_memory(run: Runner) -> tuple[int | None, int | None]:
    total: int | None = None
    result = run(["sysctl", "-n", "hw.memsize"])
    if result is not None and result[0] == 0:
        try:
            total = int(result[1].strip())
        except ValueError:
            total = None
    stats = run(["vm_stat"])
    used = parse_vm_stat_used(stats[1]) if stats is not None and stats[0] == 0 else None
    return total, used


_PAGE_SIZE_RE = re.compile(r"page size of (\d+) bytes")
_VM_STAT_LINE_RE = re.compile(r"^(?P<name>[^:]+):\s+(?P<value>\d+)\.?$")
# Activity Monitor's "Memory Used": app (active) memory, wired memory and what the compressor holds.
_VM_STAT_USED_ROWS = ("Pages active", "Pages wired down", "Pages occupied by compressor")


def parse_vm_stat_used(text: str) -> int | None:
    page = _PAGE_SIZE_RE.search(text)
    if page is None:
        return None
    rows: dict[str, int] = {}
    for line in text.splitlines():
        match = _VM_STAT_LINE_RE.match(line.strip())
        if match is not None:
            rows[match.group("name").strip()] = int(match.group("value"))
    if not all(name in rows for name in _VM_STAT_USED_ROWS):
        return None
    return sum(rows[name] for name in _VM_STAT_USED_ROWS) * int(page.group(1))


def _linux_memory(text: str | None) -> tuple[int | None, int | None]:
    if not text:
        return None, None
    rows: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        fields = rest.split()
        if fields and fields[0].isdigit():
            rows[name.strip()] = int(fields[0]) * 1024  # /proc/meminfo counts kB
    total = rows.get("MemTotal")
    available = rows.get("MemAvailable")
    used = total - available if total is not None and available is not None else None
    return total, used


def _disk(platform: str) -> dict[str, Any]:
    path = (os.environ.get("SystemDrive") or "C:") + "\\" if platform == "win32" else "/"
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return {"path": path, "total_bytes": None, "used_bytes": None}
    return {"path": path, "total_bytes": usage.total, "used_bytes": usage.used}


def _battery(*, platform: str, run: Runner, read: Reader) -> dict[str, Any] | None:
    if platform == "darwin":
        result = run(["pmset", "-g", "batt"])
        return parse_pmset_battery(result[1]) if result is not None and result[0] == 0 else None
    if platform.startswith("linux"):
        return _linux_battery(read)
    if platform == "win32":
        return _windows_battery()
    return None


_PMSET_SOURCE_RE = re.compile(r"Now drawing from '([^']+)'")
_PMSET_BATTERY_RE = re.compile(r"InternalBattery[^\t]*\t\s*(\d+)%;\s*([^;]+)")
_PMSET_SOURCES = {"AC Power": "ac", "Battery Power": "battery", "UPS Power": "ups"}


def parse_pmset_battery(text: str) -> dict[str, Any] | None:
    """`pmset -g batt`; None on a Mac without an internal battery."""
    match = _PMSET_BATTERY_RE.search(text)
    if match is None:
        return None
    state = match.group(2).strip().lower()
    charging: bool | None
    if state in ("charging", "finishing charge"):
        charging = True
    elif state in ("discharging", "charged", "ac attached"):
        charging = False
    else:
        charging = None
    source = _PMSET_SOURCE_RE.search(text)
    return {
        "percent": int(match.group(1)),
        "charging": charging,
        "source": _PMSET_SOURCES.get(source.group(1)) if source is not None else None,
    }


_LINUX_POWER_SUPPLY = "/sys/class/power_supply"


def _linux_battery(read: Reader) -> dict[str, Any] | None:
    try:
        supplies = sorted(entry.name for entry in os.scandir(_LINUX_POWER_SUPPLY))
    except OSError:
        return None
    return linux_battery_from_supplies(supplies, read)


def linux_battery_from_supplies(supplies: list[str], read: Reader) -> dict[str, Any] | None:
    """The first system battery under `/sys/class/power_supply` (a mouse or headset reports `scope=Device`)."""

    def field(name: str, key: str) -> str | None:
        text = read(f"{_LINUX_POWER_SUPPLY}/{name}/{key}")
        return text.strip() if text is not None else None

    # External power can be a Mains supply or a USB one (a USB-C PD charger often shows as `type=USB` while the
    # "AC" Mains supply reads 0), so any online Mains or USB supply means the computer is on power.
    mains_online: bool | None = None
    battery: str | None = None
    for name in supplies:
        kind = field(name, "type")
        if kind in ("Mains", "USB"):
            online = field(name, "online")
            if online in ("0", "1"):
                mains_online = mains_online or online == "1"
        elif kind == "Battery" and battery is None and field(name, "scope") != "Device":
            battery = name
    if battery is None:
        return None
    capacity = field(battery, "capacity")
    status = (field(battery, "status") or "").lower()
    charging = True if status == "charging" else False if status in ("discharging", "full", "not charging") else None
    if mains_online is not None:
        source: str | None = "ac" if mains_online else "battery"
    elif status == "discharging":
        source = "battery"
    else:
        source = None
    return {
        "percent": int(capacity) if capacity is not None and capacity.isdigit() else None,
        "charging": charging,
        "source": source,
    }


# Windows: kernel32 through ctypes, the cheap standard-library route. Every failure is None.


def _windows_uptime_seconds() -> int | None:
    kernel32 = _windows_kernel32()
    if kernel32 is None:
        return None
    import ctypes

    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    return int(kernel32.GetTickCount64() // 1000)


def _windows_memory() -> tuple[int | None, int | None]:
    kernel32 = _windows_kernel32()
    if kernel32 is None:
        return None, None
    import ctypes

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(MemoryStatusEx)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None, None
    return int(status.ullTotalPhys), int(status.ullTotalPhys - status.ullAvailPhys)


def _windows_battery() -> dict[str, Any] | None:
    kernel32 = _windows_kernel32()
    if kernel32 is None:
        return None
    import ctypes

    class SystemPowerStatus(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_ubyte),
            ("BatteryFlag", ctypes.c_ubyte),
            ("BatteryLifePercent", ctypes.c_ubyte),
            ("SystemStatusFlag", ctypes.c_ubyte),
            ("BatteryLifeTime", ctypes.c_ulong),
            ("BatteryFullLifeTime", ctypes.c_ulong),
        ]

    status = SystemPowerStatus()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None
    return windows_battery_from_status(
        int(status.ACLineStatus), int(status.BatteryFlag), int(status.BatteryLifePercent)
    )


def windows_battery_from_status(ac_line: int, flag: int, percent: int) -> dict[str, Any] | None:
    """`SYSTEM_POWER_STATUS` fields: flag 128 is no system battery, 255 and percent 255 are unknown."""
    if flag == 128 or flag == 255:
        return None
    return {
        "percent": percent if percent <= 100 else None,
        "charging": bool(flag & 8),
        "source": {0: "battery", 1: "ac"}.get(ac_line),
    }


def _windows_kernel32() -> Any:
    try:
        import ctypes

        return ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
    except (ImportError, AttributeError, OSError):
        return None


# ---------------------------------------------------------------------------
# OMH and runs: projections of existing payloads, no claim of their own


def omh_projection(hud: dict[str, Any]) -> dict[str, Any]:
    """The phone card's part of `omh hud --json`: what it says, as it says it."""
    activity = hud.get("activity") if isinstance(hud.get("activity"), dict) else {}
    plugin = hud.get("plugin") if isinstance(hud.get("plugin"), dict) else {}
    display = hud.get("display") if isinstance(hud.get("display"), dict) else {}
    return {
        "version": hud.get("version") or None,
        "plugin": plugin.get("status") or None,
        "active": hud.get("active") if isinstance(hud.get("active"), bool) else None,
        "live": activity.get("live") if isinstance(activity.get("live"), bool) else None,
        "open_call_count": activity.get("open_call_count") if isinstance(activity.get("open_call_count"), int) else None,
        "todo": _todo_projection(hud.get("todo")),
        "hud_line": display.get("line") or None,
        "hud_schema": hud.get("schema_version") or None,
        "evidence_boundary": hud.get("evidence_boundary") or None,
    }


# The most list rows (todo items, DAG nodes) the payload carries, and the longest text of one: a phone widget shows
# a handful, and the payload stays one short line.
MOBILE_LIST_LIMIT = 12
_TEXT_LIMIT = 160


def _text(value: Any) -> str | None:
    return value[:_TEXT_LIMIT] if isinstance(value, str) and value.strip() else None


def _todo_projection(todo: Any) -> dict[str, Any] | None:
    if not isinstance(todo, dict) or todo.get("status") in (None, "", "absent"):
        return None
    counts = todo.get("counts") if isinstance(todo.get("counts"), dict) else {}
    items = todo.get("items") if isinstance(todo.get("items"), list) else []
    return {
        "title": todo.get("title") or None,
        "done": counts.get("done") if isinstance(counts.get("done"), int) else None,
        "total": counts.get("total") if isinstance(counts.get("total"), int) else None,
        "status": todo.get("status"),
        "items": [
            {"text": _text(item.get("text")), "state": _text(item.get("state")), "phase": _text(item.get("phase"))}
            for item in items
            if isinstance(item, dict) and _text(item.get("text"))
        ][:MOBILE_LIST_LIMIT],
        "updated_at": _text(todo.get("updated_at")),
    }


def runs_projection(menubar: dict[str, Any]) -> dict[str, Any]:
    """The phone card's part of `omh menubar status --json`: its headline, session counts and selected run."""
    display = menubar.get("display") if isinstance(menubar.get("display"), dict) else {}
    sessions = menubar.get("hermes_sessions") if isinstance(menubar.get("hermes_sessions"), dict) else {}
    executor = menubar.get("current_external_coding_executor")
    return {
        "menubar_schema": menubar.get("schema_version") or None,
        "headline": display.get("headline") or None,
        "summary": display.get("summary_line") or None,
        "hermes_sessions": (
            {key: sessions.get(key) for key in ("live", "open", "total")} if sessions.get("observed") is True else None
        ),
        "coding_run": (
            {key: executor.get(key) or None for key in ("run_id", "name", "status", "status_label")}
            if isinstance(executor, dict) and executor.get("selected") is True
            else None
        ),
        "evidence_boundary": menubar.get("evidence_boundary") or None,
    }


# ---------------------------------------------------------------------------
# DAG runs: the Desktop pane's run list, newest first

MOBILE_DAG_RUNS = 3
DAG_CLAIM_BOUNDARY = (
    "omh_dag run records as OMH's run store and Hermes' sessions report them (the Desktop pane's run list). "
    "Counts are node states, not execution, verification, review, CI or merge evidence."
)


def dag_projection(paths: OmhPaths, *, limit: int = MOBILE_DAG_RUNS) -> dict[str, Any] | None:
    """The newest `omh_dag` runs of this OMH home with their node counts, or None when there are none or none could
    be read."""
    from ..plugin_bundle.omh.desktop_runs import list_runs

    try:
        listed = list_runs(Path(paths.omh_home), Path(paths.hermes_home), limit=limit)
    except (OSError, ValueError, sqlite3.Error):
        return None
    runs = [run_projection(entry) for entry in listed.get("runs") or [] if isinstance(entry, dict)]
    if not runs:
        return None
    return {"runs": runs[:limit], "claim_boundary": DAG_CLAIM_BOUNDARY}


def run_projection(entry: dict[str, Any]) -> dict[str, Any]:
    counts = entry.get("counts") if isinstance(entry.get("counts"), dict) else {}
    return {
        "run": _text(entry.get("run")),
        "title": _text(entry.get("title")),
        "state": _text(entry.get("state")),
        "verdict": _text(entry.get("verdict")),
        "counts": {
            key: counts.get(key) if isinstance(counts.get(key), int) and not isinstance(counts.get(key), bool) else None
            for key in ("total", "done", "running", "failed", "waiting")
        },
        "updated_at": _seconds_to_iso(entry.get("updated")),
    }


def _seconds_to_iso(value: Any) -> str | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value != value or value <= 0:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# the mobile session


def tmux_path(*, platform: str, which: Callable[[str], str | None]) -> str | None:
    """The tmux the session runs in; None on Windows, which has none (`docs/OMH-MOBILE.md`, One session)."""
    if platform == "win32":
        return None
    return which("tmux")


_TMUX_SESSION_FORMAT = "#{session_name}\t#{session_attached}\t#{session_created}"
# tmux's answers when no server runs: none started yet, or its socket file is gone. Any other connect error
# (a socket it may not open, say) says nothing about the session, so the session fields stay null.
_TMUX_NO_SERVER = ("no server running", "No such file or directory")


def session_snapshot(*, platform: str, run: Runner, which: Callable[[str], str | None]) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "name": MOBILE_SESSION_NAME,
        "tmux_available": False,
        "exists": None,
        "attached_clients": None,
        "created_at": None,
    }
    tmux = tmux_path(platform=platform, which=which)
    if tmux is None:
        return snapshot
    snapshot["tmux_available"] = True
    result = run([tmux, "list-sessions", "-F", _TMUX_SESSION_FORMAT])
    if result is None:
        return snapshot
    returncode, stdout, stderr = result
    if returncode != 0:
        if any(marker in stderr for marker in _TMUX_NO_SERVER):
            snapshot["exists"] = False
        return snapshot
    snapshot["exists"] = False
    for line in stdout.splitlines():
        name, _, rest = line.partition("\t")
        if name != MOBILE_SESSION_NAME:
            continue
        attached, _, created = rest.partition("\t")
        snapshot["exists"] = True
        snapshot["attached_clients"] = int(attached) if attached.strip().isdigit() else None
        snapshot["created_at"] = _epoch_to_iso(created.strip())
        break
    return snapshot


def _epoch_to_iso(text: str) -> str | None:
    if not text.isdigit():
        return None
    return datetime.fromtimestamp(int(text), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

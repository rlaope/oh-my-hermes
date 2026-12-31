"""`/bots` and Ctrl+S: this machine's Hermes bots on one read-only board, full screen in the pager.

The board lists the Hermes home this TUI runs under, resolved as the input
history resolves it (`history.history_path`), and the root's every named
profile (`<root>/profiles/<name>/` that carries one of the files Hermes reads
as a profile's identity and has no deletion tombstone). It has three levels,
Enter going down one and ← or Esc up one. Every region is a rounded box in
the launch card's style (`_panel`), its columns divided by lines that meet
the edges in joints, in the delegation view's charset (`unicode`, or
`ascii`):

1. the profiles: a box of what they add up to (gateways up, agents running,
   the active sessions' tokens and cost), then one full-width card a row
   (`bot_box`), every card at one width on the same inner grid. Its top edge
   carries the gateway's mark, the name (and Hermes' `display_name` from
   `profile.yaml`) and, while the gateway runs, its uptime, agents and
   resident memory; its bottom edge the platforms as chips and a requested
   restart, a messaging platform known not to be connected first and in words
   (`discord ✗ failed to connect`, `✗ disconnected`, `✗ reconnecting`). Inside: a face drawn from the name (`avatar`), a divider, and the
   fields in two columns where the width allows (`model`, `now`, `tokens`,
   `cost` beside `24 h`, `memory`, `user`, `OMH`), else stacked in one: the
   configured default model and the newest session's model when it differs;
   that newest session's title, source and age; the active sessions' tokens
   and cost; their tokens by the hour each was last active as a sparkline, how
   many were active and how many are stored; Hermes' `MEMORY.md` and `USER.md`
   as gauges against their configured limits; and the record count of the OMH
   store `config.yaml` names. A narrow card gives up its least important
   pieces (`Piece` drop ranks) and never wraps;
2. one profile's sessions: that profile's box (`profile_box`: the gateway
   record in full, each messaging platform's state with since when, Hermes'
   reason and the fix when it is not connected, each other platform's error,
   each memory target's gauge with its exact figures, and sessions by source), then a table box, newest activity
   first, under a muted header row and a rule, one divider between the title
   and the figures, numbers right-aligned, the highlighted row marked `❯` with
   its title bold in the accent and its figures in the text colour (no fill,
   as every menu), and `SESSION_DROPS` given up in order when the title would run
   short. Delegated children (`source = 'subagent'`) are counted on level 1
   and not listed;
3. one session: a box of its source, messages, age, model, tokens and cost,
   then its last `MESSAGE_ROWS_READ` messages the model still sees, oldest of
   them first, in a second box: time and role in a column of their own, then
   the start of the text (one row for a tool result, in the tool's style; a
   few for the talk).

Tokens and cost are the totals each session's row records, so the active
sessions' sum is what those sessions spent in their lifetime, not in the last
24 hours alone: Hermes keeps no per-call time for them. A cost is summed only
over sessions Hermes priced (`cost_status` actual or estimated, `~` when any
is an estimate), and the sessions it could not price are counted beside it,
never as $0; the board labels these figures `lifetime` (`LIFETIME_WORD`).
Every column is optional: a store without one shows less, never a number it
did not read.

"Active in the last 24 hours" is what the board counts instead of open
sessions: a messaging gateway leaves `ended_at` unset on every chat it
served, so a Slack bot idle for weeks still reads as dozens of open sessions.
A session's activity is `last_activity_at`, else its start.

A gateway reads as running only when the process its record names is still
the one that wrote it. The pid is probed with signal 0 and nothing else, its
start-time fingerprint read as Hermes reads it (`/proc/<pid>/stat` field 22
on Linux, the kernel's start time in centiseconds on macOS, which is psutil's
`create_time() * 100`) and compared within Hermes' drift tolerance; a zombie,
or a recorded start time the process's own cannot be compared with, is not
running; and the record must name the home it was read from. A platform's state counts as now
only when the entry was stamped by that same process (`writer_pid` and
`writer_start_time`, Hermes' own ownership rule); otherwise it shows as what
was last recorded. A profile whose own gateway is not running but which the
default home's running gateway lists in `served_profiles` reads as served
by it.

A profile's messaging platforms come from the producer `omh doctor` reads
(`maintenance.gateway_health.bot_platforms`): the serving gateway's own record
entry first, else the newest gateway log line of that gateway's run, from the
bounded tails of the host's and the profile's own `logs/gateway.log`. A state
it cannot place now (an earlier run's line, a profile no gateway serves, a
failure the log cannot give to one profile) is "unknown", never connected and
never disconnected; a profile with no platform shows none.

Everything is read off the UI thread (`BoardReader`), every `BOARD_REFRESH_SECONDS`
and at once when the person moves, so a locked or huge `state.db` never holds a
frame. Each `state.db` is opened read-only (`connect_readonly`, a quarter-second
busy wait), only when it exists, and immutable when no connection has it open
(`_no_connection_open`). Only the sessions table is read whole, a row per session;
messages are read by the session's index with a `LIMIT`, their text cut in the
query. `config.yaml`, `profile.yaml` and the memory files are read only when regular files,
at most `CONFIG_BYTES` and `MEMORY_FILE_BYTES` of them (a bigger one is sized,
not read), `config.yaml` through OMH's block-YAML scan
(`runtime_paths.config_scalar_text`); the OMH store's records are counted
from its directory listing, never opened. A live gateway's resident memory
comes from `/proc/<pid>/statm` on Linux and `proc_pidinfo` on macOS, which
answers only for this user's processes. Nothing here writes a file, opens a
socket, calls the gateway, or signals
a process beyond that probe; a read of a store a connection has open takes its
read mark in that store's existing `-shm`, as every reader of it does. Every text
the board shows from those files is a bot's or a user's and is cleaned as
gateway text is (`markdown.clean_text`), whitespace folded to one line.

Keys: ↑↓ (j / k) move, PageUp / PageDown a page, g / G either end, Enter or →
open, ← / Esc / q back (on level 1, close), r read again now. On level 3 the
arrows scroll the messages, which open at the newest.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import struct
import sys
import threading
import time
from typing import Any, ClassVar, Literal

from ..maintenance.hermes_gateway_formats import LogCache
from ..plugin_bundle.omh import runtime_paths
from ..skin_pack import TUI_PROFILE, hex_to_rgb
from ..plugin_bundle.omh.hud_text import compact_count
from ..plugin_bundle.omh.iso_datetime import strict_fromisoformat
from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from .fuzzy import search_key
from .history import history_path
from .launch_card import _pad
from .keys import (
    BACKSPACE, CHAR, END, ENTER, ESCAPE, HOME, LEFT, PAGE_DOWN, PAGE_UP, RIGHT, TAB, Key, Paste, list_nav_step,
)
from .markdown import clean_text
from .pager import Pager
from .escapes import strip_escapes
from .prompts import CHOICE_MARK
from .session_picker import age_text, pointer
from .style import Line, Span, Style
from .theme import BLACK, EDGE_CONTRAST, WHITE, Theme, contrast_ratio, profile_style
from .width import (
    cell_width, cluster_width, clusters, clusters_as_written, line_width, truncate, truncate_line,
    without_last_cluster, wrap_line,
)

BOARD_TITLE = "Hermes bots"
WATCHES_TITLE = "Hermes watches"
BOARD_KEYS = "q close  ↑↓ move  Enter/l open  Tab/1/2 tab  / filter  r refresh"
WATCHES_KEYS = "q close  ↑↓ move  Enter/l detail  n new  Tab/1/2 tab  / filter  r refresh"
WATCH_REMEDIATION_KEYS = "e prepare worktree fix"
WATCH_DETAIL_KEYS = "q close  ←/h back  a actions  f draft fix  x draft run-once  / search  r refresh"
MESSAGE_KEYS = "q close  ←/h back  ↑↓ scroll  g/G ends  / search  r refresh"
TEMPLATE_SOURCE_KEYS = "←/h/Esc cancel  ↑↓/1-0 pick source  Enter/l next"
TEMPLATE_FORM_KEYS = "Esc back  Tab/↑↓ field  ←/→ interval  Enter stage prompt"
BOARD_REFRESH_SECONDS = 5.0
ACTIVE_WINDOW_SECONDS = 24 * 3600
ACTIVE_HOURS = 24
DEFAULT_PROFILE = "default"
SUBAGENT_SOURCE = "subagent"
PROFILE_CAP = 64
SESSION_ROWS_READ = 200
MESSAGE_ROWS_READ = 40
MESSAGE_CHARS_READ = 2000  # cut in the query: a tool result can be megabytes
TOOL_CALLS_CHARS_READ = 4000
MESSAGE_SHOWN_CHARS = 400
MESSAGE_SHOWN_ROWS = 3
GATEWAY_STATE_FILE = "gateway_state.json"
SUPERVISED_FLAG = "--external-supervisor"  # in a record's `argv`: a gateway an external supervisor runs
GATEWAY_STATE_BYTES = 1 << 20
_COMMIT_SHA = re.compile(r"[0-9a-f]{7,64}")
STATE_DB = "state.db"
STATE_DB_BUSY_SECONDS = 0.25
# The files Hermes reads as a profile's identity (`hermes_constants._PROFILE_IDENTITY_MARKERS`).
PROFILE_MARKERS = ("config.yaml", ".env", "SOUL.md", "profile.yaml", "auth.json", "state.db")
DELETED_PROFILES = ".deleted"  # where Hermes keeps a deleted profile's tombstone, beside the profile dirs
# Hermes' `START_TIME_DRIFT_TOLERANCE`: 2 s on either fingerprint scale (Linux ticks, macOS centiseconds).
START_TIME_TOLERANCE = 200
PID_LIMIT = 1 << 31
# Signal 0 is a probe only on POSIX: on Windows `os.kill(pid, 0)` sends CTRL_C_EVENT to the console group.
ON_POSIX = os.name == "posix"
# sysctl names and `kinfo_proc` layout on macOS (sys/sysctl.h, sys/proc.h), measured against psutil on arm64.
CTL_KERN, KERN_PROC, KERN_PROC_PID = 1, 14, 1
KINFO_PROC_BYTES = 1024  # room for the struct (648 bytes on arm64 and x86_64)
KINFO_STAT_OFFSET = 36  # `kp_proc.p_stat`, after the start-time union, two pointers and `p_flag`
SZOMB = 5
# `proc_pidinfo(PROC_PIDTASKINFO)` on macOS (sys/proc_info.h): `pti_resident_size` is the struct's second field.
PROC_PIDTASKINFO = 4
TASK_INFO_BYTES = 96
EPOCH_PLAUSIBLE = 946_684_800  # 2000-01-01: Hermes' floor for an epoch `updated_at` (`normalize_updated_at`)
CONFIG_FILE = "config.yaml"
PROFILE_META_FILE = "profile.yaml"  # Hermes' presentation metadata (`hermes_cli.profiles.read_profile_meta`)
CONFIG_BYTES = 1 << 20
# Hermes' built-in memory (`tools/memory_tool_store.py`): `<home>/memories/`, one file per target, entries joined by
# its `ENTRY_DELIMITER`, each target capped in characters by `memory.<limit key>` in config.yaml.
MEMORY_DIR = "memories"
MEMORY_TARGETS = (
    ("memory", "MEMORY.md", "memory_char_limit", "memory_enabled"),
    ("user", "USER.md", "user_char_limit", "user_profile_enabled"),
)
MEMORY_ENTRY_DELIMITER = "\n§\n"
MEMORY_FILE_BYTES = 1 << 20  # hundreds of times any limit: a bigger file is drift, sized and not read
YAML_FALSE = frozenset({"false", "no", "off", "0"})
OMH_RECORDS_CAP = 10_000
# `cost_status` values that carry a price (Hermes' `CostStatus`: actual, estimated, included, unknown).
PRICED_STATUSES = ("actual", "estimated")
INCLUDED_STATUS = "included"
# Level 2's table: its columns in order, the right-aligned ones, and what a narrow terminal gives up first.
SESSION_COLUMNS = ("model", "input", "output", "cost", "source", "age", "messages")
SESSION_RIGHT = frozenset({"input", "output", "cost", "age", "messages"})
SESSION_DROPS = (("source",), ("cost",), ("input", "output"))
SESSION_GAP = "  "
SESSION_TITLE_MIN = 16
SESSION_HEADERS = {"model": "model", "input": "in", "output": "out", "cost": "cost", "source": "source", "age": "age",
                   "messages": "msgs"}
MESSAGE_LEAD = 21  # level 3's time and role column: "10-26 13:52 " and the longest role, "assistant"
NOW_TITLE_MIN = 12  # a level-1 "now" row keeps its source and age only while its title has this much room
# Level 1's rows: the label column, the gaps a row's pieces keep, and its glyphs in each of the delegation view's
# charsets (`delegation_view.CHARSETS`).
LABEL_WIDTH = 8
FIT_GAP = 3  # the least gap before a row's right-pushed part
EDGE_WHY_RANK = 20  # a card's bottom edge gives up the gateway's explanation before its last chip
COST_RANK = 4
# The active sessions' tokens and cost are each session's lifetime totals (Hermes keeps no per-call time), and the
# board says so wherever it shows them.
LIFETIME_WORD = "lifetime"
TOTALS_LABELS = (f"{LIFETIME_WORD} of those active in 24 h: ", f"{LIFETIME_WORD} (active 24 h): ")
HIGHLIGHT_STEPS = 20  # the highlighted edge's one-way mix from the accent to black or white, in twentieths
SPARK_GAP = "   "
GAUGE_CELLS = 10
GAUGE_WARN, GAUGE_ERROR = 70, 90  # ok below 70 %, warn through 90 %, error past it
SPARK_GLYPHS = {"unicode": "▁▂▃▄▅▆▇█", "ascii": "_.,:-=+*#"}
# Every box's edges and joints, in the launch card's rounded style, and in each charset.
BOX_GLYPHS = {
    "unicode": {glyph: glyph for glyph in "╭╮╰╯─│┬┴├┤┼"},
    "ascii": {**{glyph: "+" for glyph in "╭╮╰╯┬┴├┤┼"}, "─": "-", "│": "|"},
}
# A bot's card: the right field column's width (the 24 h row: label, sparkline, gap, active and stored), the least
# the left one may have beside it (else the fields stack in one column), and the header box's rows with the gap after.
CARD_RIGHT = 59
CARD_LEFT_MIN = 40
BOARD_HEAD_ROWS = 4
# A bot's face: rows and cells, the narrowest box inside that still takes one, and its pixels in each charset (none,
# top, bottom, both).
AVATAR_ROWS, AVATAR_COLS = 4, 8
AVATAR_MIN_INNER = 44
AVATAR_GLYPHS = {"unicode": (" ", "▀", "▄", "█"), "ascii": (" ", "'", ",", "#")}
GAUGE_GLYPHS = {"unicode": ("▰", "▱"), "ascii": ("#", ".")}
CHIP_GLYPHS = {"unicode": ("●", "○"), "ascii": ("*", "o")}
DOWN_GLYPHS = {"unicode": "✗", "ascii": "x"}  # a messaging platform known not to be connected, beside its words
# Level 2's rows for one messaging platform: the most Hermes' reason and the fix may take before they are cut.
WHY_ROWS, FIX_ROWS = 2, 4
EDGE_RECONNECT_SECONDS = 600  # a reconnect Hermes runs by itself shows on a card's edge only after this long
GATEWAY_MARKS = {"unicode": {}, "ascii": {"●": "*", "○": "o", "◌": "?"}}  # a gateway's mark in a box's top edge  # a platform as its gateway runs it now, or as last recorded

GATEWAY_RUNNING = "running"
GATEWAY_STOPPED = "stopped"


@dataclass(frozen=True)
class Platform:
    name: str
    state: str
    error: str = ""
    needs_attention: bool = False
    current: bool = False  # stamped by the gateway process that runs now
    code: str = ""  # Hermes' `error_code` for the state, e.g. `discord_intents_required`


@dataclass(frozen=True)
class Gateway:
    state: str  # the record's `gateway_state`; "" with no readable record
    live: bool  # its process runs and is the one that wrote the record
    pid: int | None = None
    active_agents: int = 0
    exit_reason: str = ""
    elsewhere: str = ""  # the other home the record names; its pid means nothing here
    served: tuple[str, ...] = ()
    platforms: tuple[Platform, ...] = ()
    problem: str = ""  # why there is no record to read: missing, or unreadable
    started: float | None = None  # when its process started (epoch seconds), from the record; only while live
    updated: float | None = None  # the record's `updated_at` (epoch seconds)
    restart_requested: bool = False
    rss: int | None = None  # its live process's resident bytes, where the OS tells without a signal
    # Run with `--external-supervisor` (a custom supervisor's gateway): a restart then drains, letting running work
    # finish first (`gateway/run_shutdown.py` `_await_active_work_before_restart`). A gateway Hermes' own systemd or
    # launchd service runs has no such flag in its argv and drains too: Hermes' restart sends it SIGUSR1
    # (`hermes_cli/gateway.py` `_systemd_graceful_restart_action`). So False does not mean a restart interrupts it.
    supervised: bool = False
    code_sha: str = ""  # the commit Hermes stamps as the code this gateway runs (`code_sha`); "" when unstamped


# A bot's messaging platform as `maintenance.gateway_health.bot_platforms` reads it: the one producer behind
# `omh doctor`'s adapter lines, `omh hermes platforms` (omher) and this board. Only the three `PLATFORM_NOT_CONNECTED`
# statuses say "known not to be connected now"; `unknown` is never drawn as connected or as not connected.
PLATFORM_FAILED = "failed"  # it failed to connect
PLATFORM_DISCONNECTED = "disconnected"  # it was stopped, or stopped on a fatal error, and nothing later says it connected
PLATFORM_RECONNECTING = "reconnecting"  # Hermes waits to reconnect it, on its own
PLATFORM_UNKNOWN = "unknown"
PLATFORM_NOT_CONNECTED = (PLATFORM_FAILED, PLATFORM_DISCONNECTED, PLATFORM_RECONNECTING)
PLATFORM_STATUSES = ("connected", "degraded", "connecting", "disabled", *PLATFORM_NOT_CONNECTED, PLATFORM_UNKNOWN)


@dataclass(frozen=True)
class PlatformStatus:
    platform: str
    status: str  # one of PLATFORM_STATUSES
    attention: bool = False  # a person must act: Hermes will not retry it, or flags it as needing attention
    since: str = ""  # UTC: the first line of the serving gateway's run saying it is not connected, none connected after
    logged: str = ""  # UTC: the newest line about it ("<stamp> (local time)" when the stamp could not be placed)
    reason_kind: str = ""  # `hermes_gateway_formats`' REASON_* name; set only for a failure
    reason: str = ""  # Hermes' own words for it, bounded, without tokens, ids, emails or a URL's query
    guidance: str = ""  # Hermes' own guidance in its gateway record (`error_message`), bounded and cleaned the same way
    fix: str = ""  # what to do, in `omh doctor`'s words; OMH runs none of it
    restart: str = ""  # Hermes' command that restarts the gateway serving the profile, to copy
    intents: tuple[str, ...] = ()  # a privileged-intents refusal: the intents Hermes' own record says it requests
    unknown_why: str = ""  # for `unknown`: earlier_run, not_served, ambiguous or unknown_state


@dataclass(frozen=True)
class BotPlatforms:
    profile: str
    log: str  # its own gateway log: read, missing, unreadable or unrecognized
    platforms: tuple[PlatformStatus, ...] = ()


@dataclass(frozen=True)
class Usage:
    """Tokens and cost summed over sessions, as their rows in `state.db` record them."""

    input: int = 0
    output: int = 0
    cache_read: int | None = None  # None when the store records no cache reads
    cost: float | None = None  # over the sessions Hermes priced (`PRICED_STATUSES`); None when none was
    estimated: bool = False  # some of `cost` is Hermes' estimate
    included: int = 0  # sessions Hermes recorded as included in a plan
    unpriced: int = 0  # sessions with tokens and no price


@dataclass(frozen=True)
class MemoryFile:
    """One of Hermes' built-in memory targets, as its file and config.yaml say."""

    target: str  # "memory" or "user"
    entries: int = 0
    chars: int = 0
    limit: int | None = None  # its configured character limit; None when config.yaml does not say
    enabled: bool = True
    problem: str = ""  # why it could not be counted: unreadable, or too large to read (with its size)


@dataclass(frozen=True)
class Profile:
    name: str
    home: Path
    gateway: Gateway
    sources: tuple[tuple[str, int], ...] = ()  # session counts by source, most first
    active: int = 0  # sessions with activity in the last 24 hours
    last_activity: float | None = None
    store: str = ""  # why the sessions could not be read; "" when they were
    this_tui: bool = False
    display: str = ""  # Hermes' presentation-only `display_name` (`profile.yaml`); "" when it sets none
    model: str = ""  # the configured default model (`model.default` in config.yaml)
    provider: str = ""
    config: str = ""  # why config.yaml could not be read; "" when it was
    newest: SessionRow | None = None  # its newest session but delegated children, as level 2 lists it
    usage: Usage | None = None  # the active sessions' tokens; None when the store records none
    # Those tokens by the hour each session was last active, oldest of the `ACTIVE_HOURS` first; () without columns.
    hourly: tuple[int, ...] = ()
    memory: tuple[MemoryFile, ...] = ()
    omh_records: int | None = None  # record files in the OMH store config.yaml names; None when it names none
    omh: str = ""  # why that store's records could not be counted
    messaging: tuple[PlatformStatus, ...] = ()  # its messaging platforms' states (`gateway_health.bot_platforms`)
    watch_counts: Mapping[str, int] | None = None  # per-profile watch health counts, when cron jobs exist


@dataclass(frozen=True)
class SessionRow:
    id: str
    title: str
    source: str
    last_activity: float
    message_count: int
    model: str = ""
    usage: Usage | None = None


@dataclass(frozen=True)
class MessageRow:
    role: str
    text: str
    at: float


@dataclass(frozen=True)
class BoardView:
    """What the board shows: Bots tab (profiles -> sessions -> messages) or Watches tab (list -> detail)."""

    profile: str = ""
    session: str = ""
    tab: Literal["bots", "watches"] = "bots"
    watch_key: tuple[str, str] | None = None


@dataclass(frozen=True)
class BoardSnapshot:
    view: BoardView
    profiles: tuple[Profile, ...]
    sessions: tuple[SessionRow, ...] = ()  # one profile's, or, for a session's messages, that session's row
    unlisted: int = 0  # subagent sessions the profile has, not listed
    messages: tuple[MessageRow, ...] = ()
    problem: str = ""  # why the view's sessions or messages could not be read
    read_at: float = 0.0
    watches_view: Mapping[str, Any] | None = None


# ── where the homes are ───────────────────────────────────────────────────


def board_homes(environ: Mapping[str, str]) -> tuple[Path | None, list[tuple[str, Path]]]:
    """This TUI's Hermes home and every home on the board: the root (`default`), then each named profile by name."""
    history = history_path(environ)
    if history is None:
        return None, []
    current = history.parent
    root = current.parent.parent if current.parent.name == "profiles" else current
    homes = [(DEFAULT_PROFILE, root)]
    try:
        entries = sorted((root / "profiles").iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if len(homes) > PROFILE_CAP:
            break
        try:
            if entry.name.startswith(".") or entry.name == TUI_PROFILE or not entry.is_dir():
                continue  # the TUI's own runtime profile is no bot
            if (entry.parent / DELETED_PROFILES / entry.name).exists():
                continue
            if not any((entry / marker).is_file() for marker in PROFILE_MARKERS):
                continue
        except OSError:
            continue
        homes.append((entry.name, entry))
    return current, homes


def _same_path(first: Path, second: Path) -> bool:
    try:
        return first.resolve() == second.resolve()
    except (OSError, RuntimeError):
        return first == second


# ── the gateway record ────────────────────────────────────────────────────


def _pid(value: Any) -> int | None:
    # Never below 2 (signal 0 to 0 or -1 probes a process group or every process, and 1 is init), nor past a pid_t.
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 < value < PID_LIMIT else None


def _fingerprint_value(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return int(value)


def pid_exists(pid: int) -> bool:
    """Whether a process has `pid`: signal 0, which delivers nothing. Never called off POSIX."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # another user's process: it exists
    except OSError:
        return False
    return True


def process_facts(pid: int) -> tuple[int | None, bool]:
    """The process's start time on Hermes' fingerprint scale (None where it cannot be read), and whether it is a
    zombie, which Hermes' own `_pid_exists` counts as dead: it can no longer be a running gateway."""
    if sys.platform.startswith("linux"):
        try:
            fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
            return int(fields[19]), fields[0] == "Z"
        except (OSError, IndexError, ValueError):
            return None, False
    if sys.platform == "darwin":
        return _darwin_process_facts(pid)
    return None, False


def _darwin_process_facts(pid: int) -> tuple[int | None, bool]:
    """`sysctl(KERN_PROC_PID)`'s `kinfo_proc`, as psutil reads it: `p_starttime` in centiseconds (psutil's
    `create_time() * 100`) and `p_stat`.

    Read for any user's process, unlike `proc_pidinfo`, which answers nothing
    for another user's: a gateway pid the OS gave to such a process must still
    be told from the gateway. `p_starttime` is the struct's first field and
    `p_stat` (`SZOMB` for a zombie) is at `KINFO_STAT_OFFSET`.
    """
    import ctypes

    try:
        libc = ctypes.CDLL("/usr/lib/libc.dylib", use_errno=True)
    except OSError:
        return None, False
    mib = (ctypes.c_int * 4)(CTL_KERN, KERN_PROC, KERN_PROC_PID, pid)
    buffer = ctypes.create_string_buffer(KINFO_PROC_BYTES)
    size = ctypes.c_size_t(KINFO_PROC_BYTES)
    if libc.sysctl(mib, 4, buffer, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0 or size.value <= KINFO_STAT_OFFSET:
        return None, False  # no such process: the kernel answers with nothing
    seconds, microseconds = struct.unpack_from("qi", buffer.raw, 0)
    return round((seconds + microseconds / 1_000_000) * 100), buffer.raw[KINFO_STAT_OFFSET] == SZOMB


def started_at(fingerprint: int, now: float) -> float | None:
    """When a process with this start-time fingerprint started, in epoch seconds; None off Linux and macOS.

    macOS' fingerprint is the start time itself in centiseconds; Linux's is
    clock ticks since boot, which `CLOCK_BOOTTIME` turns into an age.
    """
    if sys.platform == "darwin":
        return fingerprint / 100
    if sys.platform.startswith("linux"):
        try:
            return now - (time.clock_gettime(time.CLOCK_BOOTTIME) - fingerprint / os.sysconf("SC_CLK_TCK"))
        except (AttributeError, OSError, ValueError):
            return None
    return None


def resident_bytes(pid: int) -> int | None:
    """The process's resident memory: `/proc/<pid>/statm` on Linux, `proc_pidinfo` on macOS; None where the OS
    does not say (another user's process on macOS, any other platform). Neither sends the process anything."""
    if sys.platform.startswith("linux"):
        try:
            return int(Path(f"/proc/{pid}/statm").read_text(encoding="utf-8").split()[1]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, IndexError, ValueError):
            return None
    if sys.platform != "darwin":
        return None
    import ctypes

    try:
        libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    except OSError:
        return None
    libproc.proc_pidinfo.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    buffer = ctypes.create_string_buffer(TASK_INFO_BYTES)
    if libproc.proc_pidinfo(pid, PROC_PIDTASKINFO, 0, buffer, TASK_INFO_BYTES) != TASK_INFO_BYTES:
        return None
    return struct.unpack_from("Q", buffer.raw, 8)[0]


def process_is_record(pid: int | None, recorded_start: Any) -> bool:
    """Whether `pid` runs and is the process that recorded `recorded_start`.

    As Hermes' own liveness check, a zombie is dead and a start time further
    from the recorded one than its tolerance is a pid the OS gave to another
    process. Stricter than it in one case: a recorded start time that cannot
    be compared, because the process's own cannot be read, is not taken as a
    match, so a board never calls a reused pid a running gateway. Only a
    record without a start time is taken on its pid alone.
    """
    if pid is None or not ON_POSIX or not pid_exists(pid):
        return False
    current, zombie = process_facts(pid)
    if zombie:
        return False
    recorded = _fingerprint_value(recorded_start)
    if recorded is None:
        return True
    return current is not None and abs(current - recorded) <= START_TIME_TOLERANCE


def _text(value: Any) -> str:
    """Text from a Hermes file, cleaned as gateway text is and folded to one line."""
    return " ".join(clean_text(value if isinstance(value, str) else "").split())


def _record_time(value: Any) -> float | None:
    """An `updated_at` as Hermes reads one (`normalize_updated_at`): ISO text (naive is UTC), or a plausible epoch."""
    if isinstance(value, str):
        raw = value.strip()
        try:
            parsed = strict_fromisoformat(raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw)
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    number = _fingerprint_value(value)
    return float(value) if number is not None and number >= EPOCH_PLAUSIBLE else None


def read_gateway(home: Path, now: float | None = None) -> Gateway:
    """The gateway `<home>/gateway_state.json` records, and whether its process still runs."""
    path = home / GATEWAY_STATE_FILE
    try:
        if not path.is_file():
            return Gateway("", False, problem="no gateway record")
        with path.open("rb") as handle:
            record = json.loads(handle.read(GATEWAY_STATE_BYTES))
    except (OSError, ValueError, RecursionError):
        return Gateway("", False, problem="gateway record unreadable")
    if not isinstance(record, dict):
        return Gateway("", False, problem="gateway record unreadable")
    pid = _pid(record.get("pid"))
    named = record.get("hermes_home")
    elsewhere = isinstance(named, str) and bool(named) and not _same_path(Path(named), home)
    live = not elsewhere and process_is_record(pid, record.get("start_time"))
    platforms: list[Platform] = []
    entries = record.get("platforms")
    for name, entry in sorted(entries.items())[:PROFILE_CAP] if isinstance(entries, dict) else ():
        if not isinstance(entry, dict):
            continue
        stamped = entry.get("writer_pid") == pid and entry.get("writer_start_time") == record.get("start_time")
        platforms.append(Platform(
            _text(name), _text(entry.get("state")) or "unknown", _text(entry.get("error_message")),
            entry.get("needs_attention") is True, live and stamped, _text(entry.get("error_code")),
        ))
    agents = record.get("active_agents")
    served = record.get("served_profiles")
    fingerprint = _fingerprint_value(record.get("start_time"))
    started = started_at(fingerprint, time.time() if now is None else now) if live and fingerprint is not None else None
    return Gateway(
        _text(record.get("gateway_state")) or "unknown", live, pid,
        agents if isinstance(agents, int) and not isinstance(agents, bool) and agents > 0 else 0,
        _text(record.get("exit_reason")),
        _text(named) if elsewhere else "",
        tuple(_text(name) for name in served if isinstance(name, str)) if isinstance(served, list) else (),
        tuple(platforms),
        started=started,
        updated=_record_time(record.get("updated_at")),
        restart_requested=record.get("restart_requested") is True,
        rss=resident_bytes(pid) if live and pid is not None else None,
        supervised=isinstance(argv := record.get("argv"), list) and SUPERVISED_FLAG in argv,
        code_sha=sha if isinstance(sha := record.get("code_sha"), str) and _COMMIT_SHA.fullmatch(sha) else "",
    )


# ── the session store ─────────────────────────────────────────────────────


def _store_problem(error: sqlite3.Error) -> str:
    code = getattr(error, "sqlite_errorcode", None)
    return "state.db busy" if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) else "state.db unreadable"


def _no_connection_open(path: Path) -> bool:
    """Whether no connection has the store at `path` open, read from the files beside it alone.

    A WAL store (every Hermes `state.db`) keeps a `-wal` and a `-shm` while any
    connection has it open, and the last one to close removes them; a
    rollback-journal store has a `-journal` only while it writes. A `mode=ro`
    open of a WAL store without them would create both and leave them there,
    so a store with none of them is opened immutable instead. A writer that
    opens it during the read can make that read fail, which costs one
    refresh; it cannot change the store. The store itself is never opened
    here: closing any descriptor on it would drop every SQLite lock this
    process holds on it (POSIX record locks are per process), the HUD reader's
    included.
    """
    try:
        return not any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))
    except OSError:
        return False


def _open_store(home: Path) -> sqlite3.Connection | str:
    """A read-only connection to `<home>/state.db`, or why there is none; no file is created beside it, or for it."""
    path = home / STATE_DB
    try:
        if not path.is_file():
            return "no state.db"
        connection = connect_readonly(path, timeout=STATE_DB_BUSY_SECONDS, immutable=_no_connection_open(path))
    except OSError:
        return "state.db unreadable"
    except sqlite3.Error as error:
        return _store_problem(error)
    # A row whose text is not UTF-8 is shown with replacement characters rather than failing the whole read.
    connection.text_factory = lambda raw: raw.decode("utf-8", "replace")
    return connection


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')}


def _activity(columns: set[str]) -> str:
    # One of two fixed literals, never caller text.
    return "COALESCE(last_activity_at, started_at)" if "last_activity_at" in columns else "started_at"


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if math.isfinite(value) else 0.0


def _usage_select(columns: set[str], *, row: bool = False) -> str | None:
    """`cost_status`, a count, how many have tokens, input, output, cache reads and cost, for this store's columns,
    summed for a `GROUP BY` or, with `row`, one session's own, as the `Usage` fold reads them; None when the store
    records no tokens. Fixed literals, never caller text."""
    if not {"input_tokens", "output_tokens"} <= columns:
        return None
    status = "cost_status" if "cost_status" in columns else "NULL"
    cache = "cache_read_tokens" if "cache_read_tokens" in columns else "NULL"
    costs = [name for name in ("actual_cost_usd", "estimated_cost_usd") if name in columns]
    cost = f"COALESCE({', '.join(costs)})" if len(costs) == 2 else costs[0] if costs else "NULL"
    parts = ("COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) > 0", "input_tokens", "output_tokens", cache, cost)
    summed = ", ".join(part if row else f"SUM({part})" for part in parts)
    return f"{status}, {'1' if row else 'COUNT(*)'}, {summed}"


def _usage(rows: Sequence[Sequence[Any]]) -> Usage:
    """Fold `_usage_select`'s rows (one per `cost_status`) into one `Usage`: a cost only where Hermes priced one."""
    input_tokens = output_tokens = included = unpriced = 0
    cache: int | None = None
    cost: float | None = None
    estimated = False
    for status, count, with_tokens, read_in, read_out, read_cache, spent in rows:
        input_tokens += int(_number(read_in))
        output_tokens += int(_number(read_out))
        if read_cache is not None:
            cache = (cache or 0) + int(_number(read_cache))
        status = _text(status)
        if status in PRICED_STATUSES and isinstance(spent, (int, float)) and math.isfinite(spent):
            cost = (cost or 0.0) + float(spent)
            estimated = estimated or status != "actual"
        elif status == INCLUDED_STATUS:
            included += int(_number(count))
        else:
            unpriced += int(_number(with_tokens))
    return Usage(input_tokens, output_tokens, cache, cost, estimated, included, unpriced)


def _bounded_text(path: Path, limit: int) -> tuple[str | None, str]:
    """A regular file's text when it is at most `limit` bytes, else None and why: "missing", "unreadable", or
    too large (with its size). Never reads past `limit` + 1 bytes."""
    try:
        if not path.is_file():
            return None, "missing" if not path.exists() else "unreadable"
        with path.open("rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            return None, f"too large to read ({_bytes_text(path.stat().st_size)})"
        return data.decode("utf-8-sig"), ""
    except (OSError, UnicodeDecodeError):
        return None, "unreadable"


def _config_text(config: str, key_path: tuple[str, ...]) -> str | None:
    try:
        return runtime_paths.config_scalar_text(config, key_path)
    except runtime_paths.RuntimeBindingError:
        return None


def _configured_model(config: str) -> tuple[str, str]:
    """The default model and provider config.yaml names, as Hermes reads `model` (a string, or `default`, else
    `model`, under it). Raises `RuntimeBindingError` on a shape the scan cannot follow."""
    def scalar(*key_path: str) -> str:
        value = _text(runtime_paths.config_scalar_text(config, key_path))
        if value[:1] in ("{", "["):  # a flow collection: empty is no value, anything else a shape not followed
            if value.replace(" ", "") in ("{}", "[]"):
                return ""
            raise runtime_paths.RuntimeBindingError("config.yaml uses an inline shape the board cannot follow")
        return value

    return scalar("model") or scalar("model", "default") or scalar("model", "model"), scalar("model", "provider")


def read_memory(home: Path, config: str | None) -> tuple[MemoryFile, ...]:
    """Hermes' built-in memory targets as `MemoryStore` counts them: entries split on its delimiter, characters
    of the entries joined again; each target's limit and switch from config.yaml when it says."""
    files = []
    for target, file_name, limit_key, switch_key in MEMORY_TARGETS:
        limit_text = _config_text(config, ("memory", limit_key)) if config is not None else None
        limit = int(limit_text) if limit_text is not None and limit_text.isascii() and limit_text.isdigit() else None
        switch = _config_text(config, ("memory", switch_key)) if config is not None else None
        enabled = switch is None or switch.strip().lower() not in YAML_FALSE
        text, problem = _bounded_text(home / MEMORY_DIR / file_name, MEMORY_FILE_BYTES)
        if problem and problem != "missing":
            files.append(MemoryFile(target, limit=limit, enabled=enabled, problem=problem))
            continue
        entries = [entry for entry in (part.strip() for part in (text or "").split(MEMORY_ENTRY_DELIMITER)) if entry]
        files.append(MemoryFile(target, len(entries), len(MEMORY_ENTRY_DELIMITER.join(entries)), limit, enabled))
    return tuple(files)


def read_omh_records(home: Path, config: str | None) -> tuple[int | None, str]:
    """How many record files the OMH store this profile's config.yaml names holds (`<store>/memory/records/*.json`,
    regular files only, as OMH's own index lists them; past `OMH_RECORDS_CAP` the count stops); (None, "") when
    config.yaml names no store.

    The store is the one the profile's own plugin binds, read as OMH's
    standalone lane reads it (`runtime_paths.standalone_omh_home_setting`);
    without that setting the board names none rather than guess `~/.omh`.
    """
    try:
        found, value = runtime_paths.standalone_omh_home_setting(config) if config is not None else (False, None)
        if not found or value is None:
            return None, ""
        store = runtime_paths.expand_path(value, hermes_home=home, relative_to=home)
    except runtime_paths.RuntimeBindingError:
        return None, "OMH store not resolvable"
    count = 0
    try:
        if not store.is_dir():
            return None, "OMH store not found"
        with os.scandir(store / "memory" / "records") as entries:
            for entry in entries:
                if entry.name.endswith(".json") and entry.is_file(follow_symlinks=False):
                    count += 1
                    if count > OMH_RECORDS_CAP:
                        break
    except FileNotFoundError:
        return 0, ""
    except OSError:
        return None, "OMH memory unreadable"
    return count, ""


def read_profile(name: str, home: Path, current: Path | None, now: float) -> Profile:
    """One profile's row: its gateway, model, memory, and its sessions counted by source from `state.db`."""
    gateway = read_gateway(home, now)
    this_tui = current is not None and _same_path(current, home)
    config, problem = _bounded_text(home / CONFIG_FILE, CONFIG_BYTES)
    model = provider = ""
    try:
        model, provider = _configured_model(config) if config is not None else ("", "")
    except runtime_paths.RuntimeBindingError:
        problem = "unreadable"
    records, omh = read_omh_records(home, config)
    meta, _meta_problem = _bounded_text(home / PROFILE_META_FILE, CONFIG_BYTES)
    about = {
        "display": _text(_config_text(meta, ("display_name",))) if meta is not None else "",
        "model": model, "provider": provider, "memory": read_memory(home, config), "omh_records": records, "omh": omh,
        "config": {"": "", "missing": f"no {CONFIG_FILE}"}.get(problem, f"{CONFIG_FILE} {problem}"),
    }
    opened = _open_store(home)
    if isinstance(opened, str):
        return Profile(name, home, gateway, store=opened, this_tui=this_tui, **about)
    try:
        columns = _columns(opened, "sessions")
        activity = _activity(columns)
        since = now - ACTIVE_WINDOW_SECONDS
        rows = opened.execute(
            f"SELECT source, COUNT(*), SUM(CASE WHEN {activity} >= ? THEN 1 ELSE 0 END), MAX({activity}) "
            "FROM sessions GROUP BY source",
            (since,),
        ).fetchall()
        usage_select = _usage_select(columns)
        usage = _usage(opened.execute(
            f"SELECT {usage_select} FROM sessions WHERE {activity} >= ? GROUP BY 1", (since,),
        ).fetchall()) if usage_select is not None else None
        hours = opened.execute(
            f"SELECT CAST((? - {activity}) / 3600 AS INTEGER), "
            "SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)) "
            f"FROM sessions WHERE {activity} >= ? GROUP BY 1",
            (now, since),
        ).fetchall() if usage_select is not None else None
        select, _activity_expression = _session_select(opened)
        newest = opened.execute(
            f"{select} WHERE source != ? ORDER BY {activity} DESC LIMIT 1", (SUBAGENT_SOURCE,),
        ).fetchone()
    except sqlite3.Error as error:
        return Profile(name, home, gateway, store=_store_problem(error), this_tui=this_tui, **about)
    finally:
        opened.close()
    sources = sorted(((_text(row[0]) or "unknown", int(_number(row[1]))) for row in rows), key=lambda item: (-item[1], item[0]))
    last = max((_number(row[3]) for row in rows), default=0.0)
    return Profile(
        name, home, gateway, tuple(sources), sum(int(_number(row[2])) for row in rows), last or None, this_tui=this_tui,
        newest=_session_row(newest) if newest is not None else None, usage=usage, hourly=_hourly(hours), **about,
    )


def _hourly(rows: Sequence[Sequence[Any]] | None) -> tuple[int, ...]:
    """`ACTIVE_HOURS` token sums, oldest hour first, from (hours ago, tokens) rows; () when there were no rows to
    read. A session stamped in the future (a clock that moved back) counts in the newest hour."""
    if rows is None:
        return ()
    buckets = [0] * ACTIVE_HOURS
    for ago, tokens in rows:
        hour = min(max(int(_number(ago)), 0), ACTIVE_HOURS - 1)
        buckets[ACTIVE_HOURS - 1 - hour] += int(_number(tokens))
    return tuple(buckets)


def read_sessions(home: Path) -> tuple[tuple[SessionRow, ...], int, str]:
    """A profile's sessions but delegated children, newest activity first; how many children; why none, if so."""
    opened = _open_store(home)
    if isinstance(opened, str):
        return (), 0, opened
    try:
        select, activity = _session_select(opened)
        rows = opened.execute(
            f"{select} WHERE source != ? ORDER BY {activity} DESC LIMIT ?", (SUBAGENT_SOURCE, SESSION_ROWS_READ),
        ).fetchall()
        unlisted = opened.execute("SELECT COUNT(*) FROM sessions WHERE source = ?", (SUBAGENT_SOURCE,)).fetchone()[0]
    except sqlite3.Error as error:
        return (), 0, _store_problem(error)
    finally:
        opened.close()
    return tuple(_session_row(row) for row in rows), int(_number(unlisted)), ""


def _session_select(connection: sqlite3.Connection) -> tuple[str, str]:
    """The `SELECT ... FROM sessions` a `_session_row` reads, and the activity expression, for this store's columns."""
    columns = _columns(connection, "sessions")
    activity = _activity(columns)
    # Fixed literals, never caller text.
    title = "title" if "title" in columns else "NULL"
    display = "display_name" if "display_name" in columns else "NULL"
    model = "model" if "model" in columns else "NULL"
    # A session's own `Usage` is the same fold over one row; `NULL` with no token columns makes it None.
    usage = _usage_select(columns, row=True) or "NULL"
    return f"SELECT id, source, {title}, {display}, message_count, {activity}, {model}, {usage} FROM sessions", activity


def _session_row(row: Sequence[Any]) -> SessionRow:
    usage = _usage((row[7:],)) if len(row) > 8 else None
    return SessionRow(
        str(row[0]), _text(row[2]) or _text(row[3]), _text(row[1]), _number(row[5]), int(_number(row[4])),
        _text(row[6]), usage,
    )


def _tool_names(tool_calls: Any) -> str:
    try:
        calls = json.loads(tool_calls) if isinstance(tool_calls, str) else None
    except (ValueError, RecursionError):
        return ""
    names = []
    for call in calls if isinstance(calls, list) else ():
        function = call.get("function") if isinstance(call, dict) else None
        name = function.get("name") if isinstance(function, dict) else call.get("name") if isinstance(call, dict) else None
        if isinstance(name, str):
            names.append(_text(name))
    return ", ".join(names)


def _message_text(role: str, content: Any, tool_name: Any, tool_calls: Any, keep_lines: bool = False) -> str:
    text = (
        "\n".join(map(_text, content.splitlines())).strip("\n")
        if keep_lines and isinstance(content, str) else _text(content)
    )
    if role == "tool" and _text(tool_name):
        return f"{_text(tool_name)}: {text}" if text else _text(tool_name)
    if not text and tool_calls:
        names = _tool_names(tool_calls)
        return f"(calls {names})" if names else "(tool call)"
    return text


def places_visible_session(columns: set[str]) -> str:
    """Filter sessions aliased as s for Places artifacts and their source transcripts, including cron runs."""
    # The picker itself imports the board's store helpers, so load its predicate only when reading a source.
    from .profile_sessions import visible_session

    shown = visible_session(columns)
    # Older delegated sessions can lack _delegate_from. A chat the person adopted or continued is their own.
    sources = [f"NULLIF(s.{name}, '')" for name in ("created_source", "source") if name in columns]
    if sources:
        source = f"COALESCE({', '.join(sources)}, '')"
        own = " AND ".join(
            "json_extract(CASE WHEN json_valid(s.model_config) THEN s.model_config ELSE '{}' END, "
            f"'$.{marker}') IS NULL" for marker in ("_reset_from", "_chat_adopted")
        ) if "model_config" in columns else "1"
        shown += f" AND NOT ({source} = 'subagent' AND {own})"
    return shown


def read_messages(
    home: Path, session_id: str, *, keep_lines: bool = False, visible_only: bool = False,
) -> tuple[tuple[MessageRow, ...], SessionRow | None, str]:
    """The session's last `MESSAGE_ROWS_READ` messages the model still sees, oldest of them first, and its row now."""
    opened = _open_store(home)
    if isinstance(opened, str):
        return (), None, opened
    try:
        shown = ""
        if visible_only:
            opened.execute("BEGIN")  # Session visibility and message content must share the same snapshot.
            shown = places_visible_session(_columns(opened, "sessions"))
        select, _activity_expression = _session_select(opened)
        found = opened.execute(f"{select} s WHERE s.id = ?{shown}", (session_id,)).fetchone()
        if visible_only and found is None:
            return (), None, ""
        live = " AND active = 1" if "active" in _columns(opened, "messages") else ""
        rows = opened.execute(
            "SELECT role, substr(content, 1, ?), tool_name, substr(tool_calls, 1, ?), timestamp FROM messages "
            f"WHERE session_id = ?{live} ORDER BY id DESC LIMIT ?",
            (MESSAGE_CHARS_READ, TOOL_CALLS_CHARS_READ, session_id, MESSAGE_ROWS_READ),
        ).fetchall()
    except sqlite3.Error as error:
        return (), None, _store_problem(error)
    finally:
        opened.close()
    messages = []
    for row in reversed(rows):
        role = _text(row[0]) or "unknown"
        messages.append(MessageRow(role, _message_text(role, row[1], row[2], row[3], keep_lines), _number(row[4])))
    return tuple(messages), _session_row(found) if found is not None else None, ""


_LOG_CACHE = LogCache()  # the board's reader thread is its only user


def read_messaging(root: Path) -> dict[str, tuple[PlatformStatus, ...]]:
    """Each profile's messaging platforms, from the one producer `omh doctor` and omher read too
    (`maintenance.gateway_health.bot_platforms`: the gateway records and the bounded tails of the gateway logs). A
    log unchanged since the last read is not read again (`LogCache`). A read that fails leaves every card without
    them, never the board without its cards."""
    from ..maintenance.gateway_health import bot_platforms  # it reads gateway records with this module's reader

    try:
        return {bot.profile: bot.platforms for bot in bot_platforms(root, log_reader=_LOG_CACHE.read)}
    except (OSError, ValueError):
        return {}


def read_watches(
    root: Path, now: float | None = None, *, omh_home: Path | None = None,
) -> dict[str, Any] | None:
    """Read cron proof and, on entry to watch detail, the local OMH intent links."""
    from ..maintenance.cron_proof import cron_proof_payload
    from ..maintenance.watch_view import build_watches_view

    try:
        payload = cron_proof_payload(root, now=now)
        intent_links = None
        if omh_home is not None:
            from ..system.paths import OmhPaths
            from ..workflows.recurring_intent_reconcile import watch_intent_links

            intent_links = watch_intent_links(OmhPaths(omh_home, root), payload)
        return build_watches_view(payload, intent_links=intent_links)
    except (OSError, ValueError, sqlite3.Error):
        return None


def _profile_watch_counts(watches_view: Mapping[str, Any] | None) -> dict[str, dict[str, int]]:
    if not watches_view:
        return {}
    out: dict[str, dict[str, int]] = {}
    for prof in watches_view.get("profiles") or ():
        if not isinstance(prof, Mapping):
            continue
        name = str(prof.get("profile") or "")
        jobs = prof.get("jobs") or ()
        if not name or not jobs:
            continue
        counts = {"total": 0, "needs_action": 0, "retrying_transient": 0, "healthy_quiet": 0, "paused": 0}
        for job in jobs:
            if not isinstance(job, Mapping):
                continue
            counts["total"] += 1
            state = str(job.get("consumer_health") or "healthy_quiet")
            if state in counts:
                counts[state] += 1
        if counts["total"]:
            out[name] = counts
    return out


def read_board(environ: Mapping[str, str], view: BoardView, now: float) -> BoardSnapshot:
    """Every profile's row, watches view, and what `view` opens: one profile's sessions, or one session's messages."""
    current, homes = board_homes(environ)
    messaging = read_messaging(homes[0][1]) if homes else {}
    store = None
    if view.watch_key is not None and homes:
        explicit_home = environ.get("OMH_HOME")
        store = Path(explicit_home) if explicit_home else Path.home() / ".omh"
    watches_view = read_watches(homes[0][1], now=now, omh_home=store) if homes else None
    watch_counts = _profile_watch_counts(watches_view)
    profiles = tuple(
        replace(
            read_profile(name, home, current, now),
            messaging=messaging.get(name, ()),
            watch_counts=watch_counts.get(name),
        )
        for name, home in homes
    )
    home = next((home for name, home in homes if name == view.profile), None)
    if not view.profile:
        return BoardSnapshot(view, profiles, read_at=now, watches_view=watches_view)
    if home is None:
        return BoardSnapshot(view, profiles, problem="that profile is gone", read_at=now, watches_view=watches_view)
    if view.session:
        messages, session, problem = read_messages(home, view.session)
        listed = (session,) if session is not None else ()
        return BoardSnapshot(view, profiles, listed, messages=messages, problem=problem, read_at=now,
                             watches_view=watches_view)
    sessions, unlisted, problem = read_sessions(home)
    return BoardSnapshot(view, profiles, sessions, unlisted, problem=problem, read_at=now,
                         watches_view=watches_view)


class BoardReader:
    """Reads the board off the UI thread and keeps the newest snapshot for `take()`.

    One reader serves every opening of the board in a TUI: `start` opens it
    (at the profiles, reading at once), `stop` pauses it when the board
    closes, and `close` ends the thread when the TUI does. While open it reads
    whenever `show` names another view or `refresh` asks, else every
    `BOARD_REFRESH_SECONDS`; a read finished after the view changed, or after
    the board closed, is dropped. Nothing waits for a read under way, so a
    read stuck on a stalled file system holds this one thread and never more:
    the board opened again shows "Reading…" until it returns.
    """

    def __init__(
        self,
        environ: Mapping[str, str],
        *,
        clock: Callable[[], float] = time.time,
        read: Callable[[Mapping[str, str], BoardView, float], BoardSnapshot] = read_board,
        interval: float | None = BOARD_REFRESH_SECONDS,
    ) -> None:
        self._interval = interval  # None: event/manual refresh only (Places Hub)
        self._environ = environ
        self._clock = clock
        self._read = read
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closing = threading.Event()
        self._thread: threading.Thread | None = None
        self._open = False
        self._view = BoardView()
        self._generation = 0
        self._pending: BoardSnapshot | None = None
        self.on_snapshot: Callable[[], None] | None = None

    def start(self, wake: Callable[[], None] | None = None) -> None:
        """Open the board at the profiles and read at once; `wake` is called, on the thread, after each kept read."""
        self.on_snapshot = wake
        with self._lock:
            self._open = True
            self._view = BoardView()
            self._generation += 1
            self._pending = None
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="omh-bot-board", daemon=True)
            self._thread.start()
        self._wake.set()

    def stop(self) -> None:
        """The board closed: read nothing until it opens again."""
        with self._lock:
            self._open = False
            self._generation += 1
            self._pending = None

    def close(self) -> None:
        """The TUI is leaving: the thread ends after the read under way, if any, without being waited for."""
        self.stop()
        self._closing.set()
        self._wake.set()

    def show(self, view: BoardView) -> None:
        with self._lock:
            if view == self._view:
                return
            self._view = view
            self._generation += 1
        self._wake.set()

    def refresh(self) -> None:
        self._wake.set()

    def take(self) -> BoardSnapshot | None:
        """The newest snapshot not yet taken, or None. Never blocks on a read."""
        with self._lock:
            snapshot, self._pending = self._pending, None
        return snapshot

    def poll_once(self) -> None:
        with self._lock:
            view, generation = self._view, self._generation
        try:
            snapshot = self._read(self._environ, view, self._clock())
        except Exception as error:  # noqa: BLE001 - classified in tests/test_broad_exception_policy.py
            problem = f"the board could not be read: {type(error).__name__}"
            snapshot = BoardSnapshot(view, (), problem=problem, read_at=self._clock())
        with self._lock:
            if generation != self._generation or not self._open:
                return
            self._pending = snapshot
        if self.on_snapshot is not None:
            self.on_snapshot()

    def _run(self) -> None:
        while not self._closing.is_set():
            self._wake.clear()
            with self._lock:
                reading = self._open
            if reading:
                self.poll_once()
                self._wake.wait(self._interval)
            else:
                self._wake.wait()  # closed: no read until `start` or `close` wakes it


# ── drawing ───────────────────────────────────────────────────────────────


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _entries(number: int) -> str:
    return f"{number} {'entry' if number == 1 else 'entries'}"


def _bytes_text(size: int) -> str:
    """`512 B`, `12 KB`, `1.5 MB`, `412 MB`, `1.2 GB`."""
    for unit, suffix in ((1 << 30, "GB"), (1 << 20, "MB"), (1 << 10, "KB")):
        if size >= unit:
            amount = size / unit
            return f"{amount:.0f} {suffix}" if amount >= 100 else f"{amount:.1f}".removesuffix(".0") + f" {suffix}"
    return f"{size} B"


def _duration_text(seconds: float) -> str:
    """`45s`, `12m`, `3h 20m`, `2d 4h`."""
    whole = max(0, int(seconds))
    if whole < 3600:
        return f"{whole}s" if whole < 60 else f"{whole // 60}m"
    if whole < 86400:
        return f"{whole // 3600}h {whole % 3600 // 60}m"
    return f"{whole // 86400}d {whole % 86400 // 3600}h"


def _cost_text(usage: Usage) -> str:
    """`$0.43`, `~$0.43` when any of it is Hermes' estimate, then `+ N unpriced` for sessions it priced none of;
    `cost unknown` when it priced none; `included` when every session was in a plan; "" with no session."""
    if usage.cost is not None:
        mark = "~" if usage.estimated else ""
        cost = f"{mark}<$0.01" if 0 < usage.cost < 0.005 else f"{mark}${usage.cost:,.2f}"
        return cost + (f" + {usage.unpriced} unpriced" if usage.unpriced else "")
    if usage.unpriced:
        return "cost unknown"
    return INCLUDED_STATUS if usage.included else ""


def _usage_text(usage: Usage) -> str:
    """`1.2M in · 34.5k out · 12.4M cache read · ~$4.12`, each part only where the store recorded it."""
    parts = [f"{compact_count(usage.input)} in", f"{compact_count(usage.output)} out"]
    if usage.cache_read is not None:
        parts.append(f"{compact_count(usage.cache_read)} cache read")
    cost = _cost_text(usage)
    return " · ".join([*parts, cost] if cost else parts)


def _short_model(model: str) -> str:
    """A model without its vendor prefix, as Hermes' own insights show one (`anthropic/claude-x` is `claude-x`)."""
    return model.rsplit("/", 1)[-1]


def _gateway_parts(profile: Profile, served_by: str, theme: Theme) -> tuple[str, list[str], Style]:
    """The gateway's glyph, what it says as whole parts (its state first, then why), and the style they take."""
    gateway = profile.gateway
    if gateway.problem:
        if served_by:
            return "●", [f"served by the {served_by} gateway"], theme.ok
        return "○", [gateway.problem], theme.warn if "unreadable" in gateway.problem else theme.muted
    if gateway.live:
        parts = [f"gateway {gateway.state}"]
        if gateway.pid is not None:
            parts.append(f"pid {gateway.pid}")
        if gateway.active_agents:
            parts.append(f"{_count(gateway.active_agents, 'agent')} running")
        return "●", parts, theme.ok if gateway.state == GATEWAY_RUNNING else theme.warn
    if served_by:
        return "●", [f"served by the {served_by} gateway"], theme.ok
    if gateway.elsewhere:
        return "◌", ["gateway not running here", f"its record is another home's ({gateway.elsewhere})"], theme.warn
    if gateway.state == GATEWAY_STOPPED:
        reason = f" ({gateway.exit_reason})" if gateway.exit_reason else ""
        return "○", [f"gateway stopped{reason}"], theme.muted
    pid = f"pid {gateway.pid} is gone" if gateway.pid is not None else "no pid recorded"
    return "◌", ["gateway not running", f"its record still says {gateway.state} ({pid})"], theme.warn


def _gateway_words(profile: Profile, served_by: str, theme: Theme) -> tuple[str, str, Style]:
    """The gateway's glyph, what it says in one line, and the style both take."""
    glyph, parts, style = _gateway_parts(profile, served_by, theme)
    return glyph, " · ".join(parts), style


# A row's piece: its drop rank (the highest goes first on a narrow row; 0 never goes), the gap before it, its spans.
Piece = tuple[int, str, tuple[Span, ...]]


def _served_by(profiles: Sequence[Profile], profile: Profile) -> str:
    """The default profile's name when its running gateway lists `profile` in `served_profiles`; else ""."""
    default = next((item for item in profiles if item.name == DEFAULT_PROFILE), None)
    if default is None or profile is default or not default.gateway.live:
        return ""
    return default.name if profile.name in default.gateway.served else ""


def _figure(number: str, unit: str, theme: Theme) -> tuple[Span, ...]:
    """A number to find at a glance, its unit quieter beside it."""
    return (Span(number, theme.user), Span(f" {unit}", theme.muted)) if unit else (Span(number, theme.user),)


def _usage_pieces(usage: Usage, theme: Theme, *, cached: bool = True, priced: bool = True) -> list[Piece]:
    """Tokens and (with `priced`) cost as row pieces: cache reads go first on a narrow row, then cost, then output,
    then input. The cost piece carries `COST_RANK`."""
    pieces: list[Piece] = [
        (2, " · ", _figure(compact_count(usage.input), "in", theme)),
        (3, " · ", _figure(compact_count(usage.output), "out", theme)),
    ]
    if cached and usage.cache_read is not None:
        pieces.append((6, " · ", _figure(compact_count(usage.cache_read), "cached", theme)))
    cost = _cost_text(usage) if priced else ""
    if cost:
        price, _plus, unpriced = cost.partition(" + ")
        figure = (Span(price, theme.user),) if usage.cost is not None else (Span(cost, theme.muted),)
        tail = (Span(f" + {unpriced}", theme.muted),) if usage.cost is not None and unpriced else ()
        pieces.append((COST_RANK, " · ", (*figure, *tail)))
    return pieces


def _fit(
    lead: Sequence[Span], pieces: Sequence[Piece], cols: int, right: Sequence[Piece] = (), first_gap: str = "",
) -> Line:
    """`lead`, then `pieces` each after its gap (the first one kept after `first_gap`), then `right` pushed to the
    row's end; while the row is wider than `cols`, the piece with the highest drop rank goes (rank 0 never does),
    on either side. Never more than one row."""
    left_kept, right_kept = [piece for piece in pieces if piece[2]], [piece for piece in right if piece[2]]

    def joined(kept: Sequence[Piece], first: str) -> list[Span]:
        spans: list[Span] = []
        for _rank, gap, piece in kept:
            spans += [Span(gap if spans else first), *piece]
        return [span for span in spans if span.text]

    while True:
        left, ends = [*lead, *joined(left_kept, first_gap)], joined(right_kept, "")
        room = cols - line_width(tuple(left)) - line_width(tuple(ends))
        droppable = [piece for piece in (*left_kept, *right_kept) if piece[0]]
        if room >= (FIT_GAP if ends else 0) or not droppable:
            break
        worst = max(droppable, key=lambda piece: piece[0])
        (left_kept if worst in left_kept else right_kept).remove(worst)
    pad = (Span(" " * room),) if ends and room > 0 else ()
    return truncate_line((*left, *pad, *ends), cols)


def _label(name: str, theme: Theme) -> tuple[Span, ...]:
    return (Span(name.ljust(LABEL_WIDTH), theme.muted),)


def _spark(hourly: Sequence[int], charset: str) -> str:
    """One cell per hour, its height the hour's share of the busiest one; an hour with none is the lowest cell."""
    steps = SPARK_GLYPHS[charset]
    peak = max(hourly, default=0)
    return "".join(steps[0] if not peak or not tokens else steps[max(1, round(tokens / peak * (len(steps) - 1)))]
                   for tokens in hourly)


def _gauge_style(percent: int, theme: Theme) -> Style:
    return theme.ok if percent < GAUGE_WARN else theme.warn if percent <= GAUGE_ERROR else theme.error


def _gauge(memory: MemoryFile, theme: Theme, charset: str) -> tuple[Span, ...]:
    """A target's use of its limit as `GAUGE_CELLS` cells and a percentage, coloured by how full it is; without a
    configured limit, its entry count; off, unreadable or too large as words."""
    if not memory.enabled:
        return (Span("off", theme.muted),)
    if memory.problem:
        return (Span(memory.problem, theme.warn),)
    if memory.limit is None or memory.limit <= 0:
        return _figure(str(memory.entries), "entry" if memory.entries == 1 else "entries", theme)
    percent = memory.chars * 100 // memory.limit
    filled = min(GAUGE_CELLS, max(1 if memory.chars else 0, percent // 10))
    full, empty = GAUGE_GLYPHS[charset]
    style = _gauge_style(percent, theme)
    return (Span(full * filled, style), Span(empty * (GAUGE_CELLS - filled), theme.dim), Span(f" {percent}%", style))


def _cells_line(cells: Sequence[tuple[str, Style]]) -> Line:
    """Cells, one character each ("" for the second cell of a wide one), as spans of one style each."""
    spans: list[Span] = []
    for character, style in cells:
        if spans and spans[-1].style == style:
            spans[-1] = Span(spans[-1].text + character, style)
        else:
            spans.append(Span(character, style))
    return tuple(spans)


def _place(cells: list[tuple[str, Style]], at: int, line: Line, stop: int) -> int:
    """Write `line` into `cells` from `at` and before `stop`, one grapheme cluster at a time, sized as `truncate_line`
    and `line_width` size it (a ZWJ family or a VS16 emoji is one two-cell cluster), a wide one taking its second
    cell as ""; where it ended. A cluster that would reach `stop` is not written, so a joint or a corner never is."""
    for span in line:
        for cluster in clusters(span.text):
            size = cluster_width(cluster)
            if size <= 0:
                continue
            if at + size > stop:
                return at
            cells[at] = (cluster, span.style)
            for extra in range(1, size):
                cells[at + extra] = ("", span.style)
            at += size
    return at


def _joints(widths: Sequence[int]) -> list[int]:
    """Where the separators between a box's columns fall, each column `width` wide plus a pad on either side."""
    at, joints = 0, []
    for width in widths[:-1]:
        at += width + 3
        joints.append(at)
    return joints


def _box_width(widths: Sequence[int]) -> int:
    return sum(width + 2 for width in widths) + len(widths) + 1


def _edge(kind: str, width: int, joints: Sequence[int], edge: Style, charset: str,
          left: Line = (), right: Line = (), after: int = 0) -> Line:
    """A box's top or bottom edge, or a rule across it (`kind`), with a tee wherever a column separator meets it;
    `left` set into it past `after` (a corner or a joint) and before the next joint, `right` before the far corner
    when it crosses no joint and clears `left`. A text that does not fit is cut to the room it has."""
    glyphs = BOX_GLYPHS[charset]
    first, last, tee = {"top": ("╭", "╮", "┬"), "bottom": ("╰", "╯", "┴"), "rule": ("├", "┤", "┼")}[kind]
    cells = [(glyphs["─"], edge)] * width
    cells[0], cells[-1] = (glyphs[first], edge), (glyphs[last], edge)
    for at in joints:
        cells[at] = (glyphs[tee], edge)
    end = after + 1
    stop = min([at for at in joints if at > after] + [width - 1])
    room = stop - (after + 3) - 2
    if left and room > 0:
        cells[after + 2] = (" ", edge)
        end = _place(cells, after + 3, truncate_line(left, room), stop - 1)
        cells[end] = (" ", edge)
    begin = width - 3 - line_width(right)
    if right and begin - 1 > end + 1 and not [at for at in joints if begin - 1 <= at <= width - 3]:
        cells[begin - 1] = (" ", edge)
        cells[_place(cells, begin, right, width - 3)] = (" ", edge)
    return _cells_line(cells)


def _box_row(columns: Sequence[tuple[Line, int]], edge: Style, charset: str) -> Line:
    """One row of a box: each column's line padded to its width, a pad either side, separators between them."""
    vertical = BOX_GLYPHS[charset]["│"]
    inner: list[Span] = []
    for number, (line, width) in enumerate(columns):
        if number:
            inner.append(Span(vertical, edge))
        inner += [Span(" "), *_pad(line, width), Span(" ")]
    return (Span(vertical, edge), *inner, Span(vertical, edge))


def _panel(widths: Sequence[int], rows: Sequence[Sequence[Line]], edge: Style, charset: str, *,
           top: tuple[Line, Line] = ((), ()), bottom: tuple[Line, Line] = ((), ()), after_first: bool = False,
           rules: Sequence[int] = ()) -> list[Line]:
    """A rounded box in the launch card's style (`launch_card.boxed`) with columns `widths` wide: its top and bottom
    edges carry `top` and `bottom` (left, right), the left part past the first column when `after_first`; a rule
    goes in before each row numbered in `rules`."""
    width = _box_width(widths)
    joints = _joints(widths)
    after = joints[0] if after_first and joints else 0
    lines = [_edge("top", width, joints, edge, charset, *top, after=after)]
    for number, row in enumerate(rows):
        if number in rules:
            lines.append(_edge("rule", width, joints, edge, charset))
        lines.append(_box_row(list(zip(row, widths)), edge, charset))
    lines.append(_edge("bottom", width, joints, edge, charset, *bottom, after=after))
    return lines


def avatar(name: str, charset: str = "unicode") -> list[str]:
    """`AVATAR_ROWS` rows of `AVATAR_COLS` cells drawn from `name` alone, as an identicon: a sha256 of the name lays
    out a mirrored grid of pixels, two to a cell (`▀`, `▄`, `█`). The same name draws the same face on every run."""
    # surrogatepass: a profile directory named in bytes that are not UTF-8 reaches here as a lone surrogate on Linux.
    digest = hashlib.sha256(name.encode("utf-8", "surrogatepass")).digest()
    half = AVATAR_COLS // 2
    bits = int.from_bytes(digest[:8], "big")
    pixels = [[bits >> (row * half + column) & 1 for column in range(half)] for row in range(2 * AVATAR_ROWS)]
    glyphs = AVATAR_GLYPHS[charset]
    rows = []
    for row in range(AVATAR_ROWS):
        left = "".join(glyphs[pixels[2 * row][column] + 2 * pixels[2 * row + 1][column]] for column in range(half))
        rows.append(left + left[::-1])
    return rows


def _avatar_style(name: str, theme: Theme) -> Style:
    """The face's colour (`theme.profile_style`): the same colour the sessions table gives this bot's group."""
    return profile_style(name, theme)


def _face_column(name: str, rows: int, theme: Theme, charset: str) -> list[Line]:
    style = _avatar_style(name, theme)
    face = avatar(name, charset)
    return [(Span(face[number], style),) if number < len(face) else () for number in range(rows)]


def _bot_title(profile: Profile, served_by: str, highlighted: bool, theme: Theme, charset: str) -> Line:
    glyph, _words, style = _gateway_words(profile, served_by, theme)
    glyph = GATEWAY_MARKS[charset].get(glyph, glyph)
    name = _text(profile.name)
    shown = f"{profile.display} ({name})" if profile.display and profile.display != name else name
    tag = (Span(" (this TUI)", theme.muted),) if profile.this_tui else ()
    return (Span(f"{glyph} ", style), Span(shown, replace(theme.user, underline=highlighted)), *tag)


def _bot_facts(profile: Profile, now: float, theme: Theme) -> Line:
    """The running gateway's uptime, agents and resident memory, for the box's top edge."""
    gateway = profile.gateway
    if not gateway.live:
        return ()
    facts: list[Line] = []
    if gateway.started is not None:
        facts.append((Span("up ", theme.muted), Span(_duration_text(now - gateway.started), theme.user)))
    if gateway.active_agents:
        facts.append(_figure(str(gateway.active_agents), "agent" if gateway.active_agents == 1 else "agents", theme))
    if gateway.rss is not None:
        amount, _space, unit = _bytes_text(gateway.rss).partition(" ")
        facts.append(_figure(amount, unit, theme))
    spans: list[Span] = []
    for fact in facts:
        spans += [*((Span(" · ", theme.muted),) if spans else ()), *fact]
    return tuple(spans)


def _bot_platforms(profile: Profile, served_by: str, width: int, theme: Theme, charset: str, spill: int = 0,
                   now: float | None = None) -> tuple[Line, Line]:
    """For the box's bottom edge: what the gateway says when it is not plainly running, each platform as a chip
    coloured by its state, and a restart Hermes was asked for; the last chips go first when they do not fit."""
    gateway = profile.gateway
    _glyph, parts, style = _gateway_parts(profile, served_by, theme)
    pieces: list[Piece] = []
    if not gateway.live or gateway.state != GATEWAY_RUNNING:
        # The state first and whole; the why after it (`its record still says ...`) goes before any chip does, and
        # level 2's box says it in full. Parts are built whole, never split out of rendered text.
        first, *why = parts
        pieces.append((0, "", (Span(first, style),)))
        pieces += [(EDGE_WHY_RANK + number, " · ", (Span(part, style),)) for number, part in enumerate(why)]
    if gateway.restart_requested:  # before the chips, so the chips stay one run however many spill on
        pieces.append((1, "  ", (Span("restart requested", theme.warn),)))
    down = {state.platform: state for state in profile.messaging if _edge_down(state, now)}
    # A platform known not to be connected says so in words, kept before every other chip goes.
    pieces += [(1, "  ", _down_chip(state, theme, charset)) for state in down.values()]
    live, stale = CHIP_GLYPHS[charset]
    for number, platform in enumerate(gateway.platforms):
        if platform.current and platform.name in down:
            continue  # its chip above says it in words
        if not platform.current:
            chip: tuple[Span, ...] = (Span(f"{platform.name} {stale}", theme.muted),)
        elif platform.error:
            chip = (Span(f"{platform.name} ", theme.text), Span(f"{live}!", theme.error))
        elif platform.needs_attention:
            chip = (Span(f"{platform.name} ", theme.text), Span(f"{live}!", theme.warn))
        else:
            chip = (Span(f"{platform.name} ", theme.text), Span(live, theme.ok if platform.state == "connected" else theme.warn))
        pieces.append((2 + number, "  ", chip))  # the last chip goes first
    kept = list(pieces)
    while line_width(_fit((), kept, 1 << 20)) > width and [piece for piece in kept if piece[0]]:
        kept.remove(max((piece for piece in kept if piece[0]), key=lambda piece: piece[0]))
    # The chips that did not fit go on past the next joint when the edge has a second segment (`spill`), still whole.
    over = [(rank, gap if number else "", chip) for number, (rank, gap, chip) in
            enumerate(piece for piece in pieces if piece not in kept and 2 <= piece[0] < EDGE_WHY_RANK)]
    return (_fit((), kept, width) if kept else (), _fit((), over, spill) if over and spill > 0 else ())


DOWN_WORDS = {PLATFORM_FAILED: "failed to connect", PLATFORM_DISCONNECTED: "disconnected",
              PLATFORM_RECONNECTING: "reconnecting"}
UNKNOWN_WORDS = {
    "earlier_run": "its last line is from an earlier gateway run",
    "not_served": "no running gateway serves it",
    "ambiguous": "a bot on its gateway failed to connect, and the log does not say which",
}


def _edge_down(state: PlatformStatus, now: float | None) -> bool:
    """Whether a card's edge names the platform: failed or disconnected at once; reconnecting only when Hermes flags it
    as needing a person or it has reconnected for EDGE_RECONNECT_SECONDS, so Hermes' routine reconnects stay quiet
    there (the profile's box says each at once)."""
    if state.status in (PLATFORM_FAILED, PLATFORM_DISCONNECTED):
        return True
    if state.status != PLATFORM_RECONNECTING:
        return False
    since = _utc_epoch(state.since)
    return state.attention or (now is not None and since is not None and now - since >= EDGE_RECONNECT_SECONDS)


def _down_style(state: PlatformStatus, theme: Theme) -> Style:
    return theme.warn if state.status == PLATFORM_RECONNECTING and not state.attention else theme.error


def _down_chip(state: PlatformStatus, theme: Theme, charset: str) -> tuple[Span, ...]:
    """`discord ✗ failed to connect`: the platform, a mark and the state in words, so colour is never the only sign."""
    return (Span(f"{_text(state.platform)} ", theme.text),
            Span(f"{DOWN_GLYPHS[charset]} {DOWN_WORDS[state.status]}", _down_style(state, theme)))


def _status_words(state: PlatformStatus, theme: Theme, charset: str) -> tuple[Span, ...]:
    if state.status in PLATFORM_NOT_CONNECTED:
        retries = " (Hermes retries it on its own)" if state.status == PLATFORM_RECONNECTING and not state.attention else ""
        return (Span(f"{DOWN_GLYPHS[charset]} {DOWN_WORDS[state.status]}{retries}", _down_style(state, theme)),)
    if state.status == PLATFORM_UNKNOWN:
        why = UNKNOWN_WORDS.get(state.unknown_why, "a state this board does not know")
        return (Span("unknown", theme.muted), Span(f": {why}", theme.muted))
    words = {"connected": ("connected", theme.ok), "degraded": ("connected, degraded", theme.warn),
             "connecting": ("connecting", theme.muted), "disabled": ("turned off by Hermes", theme.muted)}
    text, style = words.get(state.status, (state.status, theme.muted))
    return (Span(text, style),)


def _utc_epoch(text: str) -> float | None:
    """The producer's UTC time (`2020-01-02T03:04:05Z`) as epoch seconds; None for "" or a local-time stamp."""
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _wrapped_field(label: str, text: str, style: Style, room: int, rows: int, theme: Theme) -> list[Line]:
    """`text` under `label`, wrapped at the field's width to at most `rows` rows, the last one cut when more is left."""
    width = max(room - LABEL_WIDTH, 1)
    wrapped = wrap_line((Span(_text(text), style),), width)
    if len(wrapped) > rows:
        wrapped = [*wrapped[: rows - 1], truncate_line((*wrapped[rows - 1], Span(" …", style)), width)]
    blank = (Span(" " * LABEL_WIDTH),)
    return [truncate_line((*(_label(label, theme) if number == 0 else blank), *row), room)
            for number, row in enumerate(wrapped)]


def _messaging_rows(state: PlatformStatus, now: float, room: int, theme: Theme, charset: str) -> list[Line]:
    """Level 2's rows for one messaging platform: its state in words and since when, then for one that is not
    connected Hermes' reason and the fix, each wrapped, and Hermes' restart command for its gateway on a row of its
    own."""
    pieces: list[Piece] = [(0, "", _status_words(state, theme, charset))]
    since = _utc_epoch(state.since)
    if since is not None:
        pieces.append((2, " · ", (Span("since ", theme.muted),
                                  Span(f"{_clock_text(since)} ({age_text(since, now)})", theme.text))))
    rows = [_fit(_label(_text(state.platform), theme), pieces, room)]
    if state.reason and (state.status in PLATFORM_NOT_CONNECTED or state.unknown_why == "ambiguous"):
        rows += _wrapped_field("why", state.reason, theme.text, room, WHY_ROWS, theme)
    fix = state.fix if state.attention or state.status in PLATFORM_NOT_CONNECTED else ""
    if fix:
        rows += _wrapped_field("fix", fix, theme.text, room, FIX_ROWS, theme)
    if state.restart and (state.attention or state.status in (PLATFORM_FAILED, PLATFORM_DISCONNECTED)):
        # The command to copy on a row of its own, whole however the fix above was cut; OMH runs none of it.
        lead = () if fix else ((0, "", (Span("if it stays down: ", theme.muted),)),)
        rows.append(_fit(_label("restart", theme), [*lead, (0, "", (Span(_text(state.restart), theme.text),))], room))
    return rows


def _model_row(profile: Profile, cols: int, theme: Theme) -> Line:
    if profile.config:
        model: tuple[Span, ...] = (Span(profile.config, theme.muted if profile.config.startswith("no ") else theme.warn),)
    elif profile.model:
        model = (Span(profile.model, theme.user),)
    else:
        model = (Span("no default model configured", theme.muted),)
    pieces: list[Piece] = [(0, "", model)]
    if profile.provider and not profile.config:
        pieces.append((2, "  ", (Span(profile.provider, theme.muted),)))
    ran = profile.newest.model if profile.newest is not None else ""
    if ran and ran != profile.model:
        pieces.append((1, " · ", (Span("newest ", theme.muted), Span(ran, theme.text))))
    return _fit(_label("model", theme), pieces, cols)


def _now_row(session: SessionRow | None, now: float, cols: int, theme: Theme) -> Line:
    """The newest session: its title, cut with an ellipsis to the room it has, and its source and age pushed right."""
    lead = _label("now", theme)
    if session is None:
        return (*lead, Span("no session yet", theme.muted))
    where = " · ".join(part for part in (session.source, age_text(session.last_activity, now)) if part)
    room = cols - line_width(lead) - cell_width(where) - FIT_GAP
    if room < NOW_TITLE_MIN:
        where, room = "", cols - line_width(lead)
    title = truncate(session.title or _text(session.id), max(room, 0))
    gap = " " * (cols - line_width(lead) - cell_width(title) - cell_width(where)) if where else ""
    return (*lead, Span(title, theme.text), Span(gap), Span(where, theme.muted))


def _day_row(profile: Profile, now: float, cols: int, theme: Theme, charset: str) -> Line:
    """The last 24 hours: tokens by the hour each active session was last active, how many were, how many are stored."""
    lead = _label("24 h", theme)
    if profile.store:
        style = theme.muted if "no state.db" in profile.store else theme.warn
        return _fit(lead, [(0, "", (Span(f"sessions: {profile.store}", style),))], cols)
    total = sum(count for _source, count in profile.sources)
    stored = (1, " · ", _figure(f"{total:,}", "stored", theme))
    if not profile.active:
        last = f" · last active {age_text(profile.last_activity, now)}" if profile.last_activity else ""
        return _fit(lead, [(0, "", (Span(f"no activity{last}", theme.muted),)), stored], cols)
    pieces: list[Piece] = []
    if profile.hourly and any(profile.hourly):
        pieces.append((2, "", (Span(_spark(profile.hourly, charset), theme.running),)))
    pieces += [(0, SPARK_GAP if pieces else "", _figure(str(profile.active), "active", theme)), stored]
    return _fit(lead, pieces, cols)


def _tokens_row(profile: Profile, cols: int, theme: Theme) -> Line:
    if profile.usage is None or not profile.active:
        return ()
    pieces = [(rank, " " if number == 0 else gap, piece)
              for number, (rank, gap, piece) in enumerate(_usage_pieces(profile.usage, theme, priced=False))]
    return _fit(_label("tokens", theme), [(0, "", (Span(LIFETIME_WORD, theme.muted),)), *pieces], cols, first_gap="")


def _cost_row(profile: Profile, cols: int, theme: Theme) -> Line:
    if profile.usage is None or not profile.active:
        return ()
    pieces = [piece for piece in _usage_pieces(profile.usage, theme) if piece[0] == COST_RANK]
    lifetime = (0, "", (Span(LIFETIME_WORD, theme.muted),))
    return _fit(_label("cost", theme), [lifetime, *((0, " ", piece) for _rank, _gap, piece in pieces)], cols) if pieces else ()


def _memory_target_row(memory: MemoryFile, cols: int, theme: Theme, charset: str, exact: bool = False) -> Line:
    """A memory target's gauge; with `exact`, its entries and characters beside it, which give way first."""
    pieces: list[Piece] = [(0, "", _gauge(memory, theme, charset))]
    if exact and memory.enabled and not memory.problem and memory.limit is not None:
        pieces.append((1, "  ", _figure(str(memory.entries), "entry" if memory.entries == 1 else "entries", theme)))
        pieces.append((2, " · ", (Span(f"{memory.chars:,}", theme.user), Span(f"/{memory.limit:,} chars", theme.muted))))
    return _fit(_label("memory" if memory.target == "memory" else "user", theme), pieces, cols)


def _omh_row(profile: Profile, cols: int, theme: Theme) -> Line:
    if profile.omh_records is not None:
        shown = f"{OMH_RECORDS_CAP:,}+" if profile.omh_records > OMH_RECORDS_CAP else f"{profile.omh_records:,}"
        return _fit(_label("OMH", theme), [(0, "", _figure(shown, "record" if profile.omh_records == 1 else "records", theme))], cols)
    return _fit(_label("OMH", theme), [(0, "", (Span(profile.omh, theme.muted),))], cols) if profile.omh else ()


def _watches_row(profile: Profile, cols: int, theme: Theme) -> Line:
    counts = profile.watch_counts
    if not counts or not counts.get("total"):
        return ()
    pieces: list[Piece] = []
    order = (
        ("needs_action", "action", theme.warn, 0),
        ("retrying_transient", "retrying", theme.warn, 1),
        ("paused", "paused", theme.muted, 2),
        ("healthy_quiet", "quiet", theme.running, 3),
    )
    for key, word, style, rank in order:
        n = int(counts.get(key, 0))
        if n > 0:
            sep = " · " if pieces else ""
            pieces.append((rank, sep, (Span(f"{n} {word}", style),)))
    if not pieces:
        return ()
    return _fit(_label("watches", theme), pieces, cols)


def _card_widths(cols: int) -> tuple[list[int], bool, bool]:
    """A card's column widths at `cols`, whether it has a face, and whether its fields sit in two columns (the
    face, then `model` / `now` / `tokens` / `cost` beside `24 h` / `memory` / `user` / `OMH`) or one."""
    if cols - 4 < AVATAR_MIN_INNER:
        return [max(cols - 4, 1)], False, False
    left = cols - 18 - CARD_RIGHT
    if left >= CARD_LEFT_MIN:
        return [AVATAR_COLS, left, CARD_RIGHT], True, True
    return [AVATAR_COLS, cols - 15], True, False


def bot_box(profile: Profile, served_by: str, highlighted: bool, now: float, width: int, theme: Theme,
            charset: str = "unicode") -> list[Line]:
    """One bot's card, `width` wide: its name and gateway mark in the top edge with the running gateway's figures on
    its right; its face, a separator, and its fields in two columns where the width allows (one where it does not);
    its platforms in the bottom edge. Every card at one width has the same columns, so they line up down the page;
    the highlighted card's edge takes the theme's accent (`brand`), the others the rule's colour."""
    widths, faced, split = _card_widths(width)
    fields = widths[1:] if faced else widths
    left = [_model_row(profile, fields[0], theme), _now_row(profile.newest, now, fields[0], theme),
            _tokens_row(profile, fields[0], theme), _cost_row(profile, fields[0], theme)]
    right_width = fields[-1]
    right = [_day_row(profile, now, right_width, theme, charset),
             *(_memory_target_row(memory, right_width, theme, charset) for memory in profile.memory),
             _omh_row(profile, right_width, theme),
             *([_watches_row(profile, right_width, theme)] if profile.watch_counts else [])]
    if split:
        height = max(len(left), len(right), AVATAR_ROWS)
        columns = [left + [()] * (height - len(left)), right + [()] * (height - len(right))]
    else:
        stacked = left + right
        height = max(len(stacked), AVATAR_ROWS if faced else 0)
        columns = [stacked + [()] * (height - len(stacked))]
    if faced:
        columns.insert(0, _face_column(_text(profile.name), height, theme, charset))
    rows = [[column[number] for column in columns] for number in range(height)]
    edge = _highlight(theme) if highlighted else theme.rule
    top = (_bot_title(profile, served_by, highlighted, theme, charset), _bot_facts(profile, now, theme))
    joints = _joints(widths)
    spill = _box_width(widths) - joints[1] - 6 if split else 0  # past the second joint, before the far corner
    bottom = _bot_platforms(profile, served_by, _edge_room(widths, faced), theme, charset, spill, now)
    return _panel(widths, rows, edge, charset, top=top, bottom=bottom, after_first=faced)


def _highlight(theme: Theme) -> Style:
    """The highlighted card's edge: the theme's accent, moved away from the rule's colour until the two edges stand
    3:1 apart (WCAG's floor for a non-text mark), darker when the accent is the darker of the two and lighter when
    it is the lighter. One way only: where 3:1 is out of reach it ends at black or white, and never turns back
    toward the page, so on a mid-tone background the edge keeps the contrast the accent had there."""
    accent, rule = theme.brand.fg, theme.rule.fg
    start, against = hex_to_rgb(accent or ""), hex_to_rgb(rule or "")
    if start is None or against is None:
        return theme.brand
    ink = BLACK if contrast_ratio(accent, BLACK) < contrast_ratio(rule, BLACK) else WHITE
    end = hex_to_rgb(ink)
    for step in range(HIGHLIGHT_STEPS + 1):
        share = step / HIGHLIGHT_STEPS
        candidate = "#" + "".join(f"{round(a + (b - a) * share):02X}" for a, b in zip(start, end, strict=True))
        if contrast_ratio(candidate, rule) >= EDGE_CONTRAST:
            return replace(theme.brand, fg=candidate)
    return replace(theme.brand, fg=ink)


def _edge_room(widths: Sequence[int], after_first: bool) -> int:
    """How much text `_edge` sets into a box's edge: from past the first joint (or the corner) to the next one."""
    joints = _joints(widths)
    after = joints[0] if after_first and joints else 0
    stop = min([at for at in joints if at > after] + [_box_width(widths) - 1])
    return max(stop - (after + 3) - 2, 1)


def profile_box(profile: Profile, served_by: str, now: float, width: int, theme: Theme, charset: str = "unicode") -> list[Line]:
    """Level 2's header: the profile's card edges around its face and its record in full: the gateway (state, pid,
    how old), each messaging platform's state (its reason and fix wrapped beneath, at most `WHY_ROWS` and `FIX_ROWS`
    rows), each other platform's error, each memory target's gauge with its exact figures, and sessions by source.
    A narrow box gives up the least of these whole; nothing is cut mid-word but a reason or fix past its rows."""
    faced = width - 4 >= AVATAR_MIN_INNER
    widths = [AVATAR_COLS, width - 15] if faced else [max(width - 4, 1)]
    room = widths[-1]
    gateway = profile.gateway
    _glyph, words, style = _gateway_words(profile, served_by, theme)
    if gateway.live:  # in pieces, so a narrow box gives up the pid and the agents whole
        record: list[Piece] = [(0, "", (Span(gateway.state, style),))]
        if gateway.pid is not None:
            record.append((3, " · ", (Span("pid ", theme.muted), Span(str(gateway.pid), theme.text))))
        if gateway.active_agents:
            record.append((2, " · ", (Span(f"{_count(gateway.active_agents, 'agent')} running", style),)))
    else:
        record = [(0, "", (Span(words.removeprefix("gateway "), style),))]  # the label says "gateway"
    if gateway.updated is not None and not (gateway.problem or served_by or gateway.elsewhere):
        record.append((1, " · ", (Span("updated ", theme.muted), Span(age_text(gateway.updated, now), theme.text))))
    fields = [_fit(_label("gateway", theme), record, room)]
    said = {state.platform for state in profile.messaging}
    for platform in gateway.platforms:
        if platform.current and platform.error and platform.name not in said:
            fields.append(_fit(_label("error", theme), [(0, "", (Span(f"{platform.name}: {platform.error}", theme.error),))], room))
    for state in profile.messaging:
        fields += _messaging_rows(state, now, room, theme, charset)
    fields += [_memory_target_row(memory, room, theme, charset, exact=True) for memory in profile.memory]
    sources = [(1 + number, " · " if number else "", (Span(f"{source} ", theme.muted), Span(f"{count:,}", theme.user)))
               for number, (source, count) in enumerate(profile.sources)]
    if sources:
        fields.append(_fit(_label("sources", theme), sources, room))
    height = max(len(fields), AVATAR_ROWS if faced else 0)
    fields += [()] * (height - len(fields))
    columns = [_face_column(_text(profile.name), height, theme, charset), fields] if faced else [fields]
    rows = [[column[number] for column in columns] for number in range(height)]
    top = (_bot_title(profile, served_by, False, theme, charset), _bot_facts(profile, now, theme))
    bottom = _bot_platforms(profile, served_by, _edge_room(widths, faced), theme, charset, now=now)
    return _panel(widths, rows, theme.rule, charset, top=top, bottom=bottom, after_first=faced)


def _tab_top(active: Literal["bots", "watches"], theme: Theme) -> Line:
    bots_style = theme.heading if active == "bots" else theme.muted
    watches_style = theme.heading if active == "watches" else theme.muted
    return (Span("1 Bots", bots_style), Span(" · ", theme.muted), Span("2 Watches", watches_style))


def _board_head(profiles: Sequence[Profile], cols: int, theme: Theme, charset: str) -> list[Line]:
    """The board's title in a box of its own, around what every profile adds up to: gateways up, agents running,
    and the active sessions' tokens and cost."""
    width = max(cols - 4, 1)
    up = [profile.gateway for profile in profiles if profile.gateway.live]
    pieces: list[Piece] = [(0, "", _figure(str(len(profiles)), "profile" if len(profiles) == 1 else "profiles", theme))]
    if up:
        pieces.append((1, " · ", _figure(str(len(up)), "gateway up" if len(up) == 1 else "gateways up", theme)))
        agents = sum(gateway.active_agents for gateway in up)
        if agents:
            pieces.append((2, " · ", _figure(str(agents), "agent running" if agents == 1 else "agents running", theme)))
    usages = [profile.usage for profile in profiles if profile.usage is not None and profile.active]
    if usages:
        costs = [usage.cost for usage in usages if usage.cost is not None]
        total = Usage(
            sum(usage.input for usage in usages), sum(usage.output for usage in usages), None,
            sum(costs) if costs else None, any(usage.estimated for usage in usages),
            sum(usage.included for usage in usages), sum(usage.unpriced for usage in usages),
        )
        figures: list[Span] = []
        for number, (_rank, gap, piece) in enumerate(_usage_pieces(total, theme, cached=False)):
            figures += [*((Span(gap),) if number else ()), *piece]
        # The long label while it fits, the short one before the figures give way.
        for label in TOTALS_LABELS:
            day = (3, " · ", (Span(label, theme.muted), *figures))
            if line_width(_fit((), [*pieces, day], 1 << 20)) <= width:
                break
        pieces.append(day)
    return _panel([width], [[_fit((), pieces, width)]], theme.rule, charset,
                  top=((Span(BOARD_TITLE, theme.heading),), _tab_top("bots", theme)))


def profile_lines(
    profiles: Sequence[Profile], selected: int, now: float, cols: int, theme: Theme, charset: str = "unicode",
) -> tuple[list[Line], tuple[int, int]]:
    """Level 1's rows at `cols`, and the first and last row of the highlighted profile's card: the totals in their
    box, then one card a row, full width. `charset` is the delegation view's (`unicode` or `ascii`), for the box
    edges and joints, the faces, the gauges, the sparkline and the chips."""
    lines: list[Line] = [*_board_head(profiles, cols, theme, charset), ()]
    span = (0, 0)
    for index, profile in enumerate(profiles):
        first = len(lines)
        lines += bot_box(profile, _served_by(profiles, profile), index == selected, now, cols, theme, charset)
        if index == selected:
            span = (first, len(lines) - 1)
        lines.append(())
    if not profiles:
        lines.append((Span("No Hermes home was found.", theme.muted),))
    return [truncate_line(line, cols) for line in lines], span


def _session_table(sessions: Sequence[SessionRow], now: float) -> list[dict[str, str]]:
    """Each session's level-2 cells by column, the unit in the column's header; "" where the store recorded nothing."""
    table = []
    for row in sessions:
        usage = row.usage if row.usage is not None and (row.usage.input or row.usage.output) else None
        cost = _cost_text(usage) if usage is not None and (usage.cost is not None or usage.included) else ""
        table.append({
            "model": _short_model(row.model),
            "input": compact_count(usage.input) if usage is not None else "",
            "output": compact_count(usage.output) if usage is not None else "",
            "cost": cost,
            "source": row.source,
            "age": age_text(row.last_activity, now),
            "messages": str(row.message_count),
        })
    return table


def _column_width(table: Sequence[Mapping[str, str]], name: str) -> int:
    return max([cell_width(SESSION_HEADERS[name])] + [cell_width(cells[name]) for cells in table])


def _session_columns(table: Sequence[Mapping[str, str]], cols: int) -> list[str]:
    """The level-2 columns that fit beside a title of at least `SESSION_TITLE_MIN` cells in a table box `cols`
    wide: a column no row fills is left out, then `SESSION_DROPS` are given up in order until the title has room."""
    keep = [name for name in SESSION_COLUMNS if any(cells[name] for cells in table)]
    for dropped in ((), *SESSION_DROPS):
        keep = [name for name in keep if name not in dropped]
        block = sum(_column_width(table, name) for name in keep) + len(SESSION_GAP) * max(len(keep) - 1, 0)
        if cols - 7 - block - len(CHOICE_MARK) >= SESSION_TITLE_MIN:
            break
    return keep


def _session_block(cells: Mapping[str, str], keep: Sequence[str], table: Sequence[Mapping[str, str]], style: Style) -> Line:
    parts = []
    for name in keep:
        pad = " " * (_column_width(table, name) - cell_width(cells[name]))
        parts.append(pad + cells[name] if name in SESSION_RIGHT else cells[name] + pad)
    return (Span(SESSION_GAP.join(parts), style),)


def session_lines(
    snapshot: BoardSnapshot, selected: int, now: float, cols: int, theme: Theme, charset: str = "unicode",
) -> tuple[list[Line], tuple[int, int]]:
    """Level 2's rows at `cols`, and the highlighted session's row (twice): the profile's box, then the sessions in a
    table box of their own, a muted header row over a rule, a separator between the title and the figures, and the
    highlighted row's band from edge to edge."""
    view = snapshot.view
    lines: list[Line] = []
    profile = next((item for item in snapshot.profiles if item.name == view.profile), None)
    if profile is not None:
        lines += [*profile_box(profile, _served_by(snapshot.profiles, profile), now, cols, theme, charset), ()]
    # The table's title, whole pieces only: the box above already names the profile.
    pieces: list[Piece] = [(0, "", _figure(str(len(snapshot.sessions)), "session" if len(snapshot.sessions) == 1 else "sessions", theme)),
                           (2, ", ", (Span("newest activity first", theme.muted),))]
    if snapshot.unlisted:
        pieces.append((1, " · ", (Span(f"{_count(snapshot.unlisted, 'subagent session')} not listed", theme.muted),)))

    def head(room: int) -> Line:
        return _fit((), pieces, max(room, 1))

    if snapshot.problem or not snapshot.sessions:
        said = (Span(snapshot.problem, theme.warn),) if snapshot.problem else (Span("No sessions.", theme.muted),)
        lines += _panel([max(cols - 4, 1)], [[said]], theme.rule, charset, top=(head(cols - 6), ()))
        return [truncate_line(line, cols) for line in lines], (0, 0)
    table = _session_table(snapshot.sessions, now)
    keep = _session_columns(table, cols)
    block = sum(_column_width(table, name) for name in keep) + len(SESSION_GAP) * max(len(keep) - 1, 0)
    title_width = cols - 7 - block
    if not keep or title_width < SESSION_TITLE_MIN:
        keep, widths = [], [max(cols - 4, 1)]
    else:
        widths = [title_width, block]
    header = {name: SESSION_HEADERS[name] for name in SESSION_COLUMNS}
    rows: list[list[Line]] = [[(Span(" " * len(CHOICE_MARK) + "title", theme.muted),),
                               *([_session_block(header, keep, table, theme.muted)] if keep else [])]]
    for index, (row, cells) in enumerate(zip(snapshot.sessions, table)):
        highlighted = index == selected
        label = truncate(row.title or _text(row.id), max(widths[0] - len(CHOICE_MARK), 1))
        title = (pointer(highlighted, theme), Span(label, theme.menu_current if highlighted else theme.text))
        figures = theme.text if highlighted else theme.muted
        rows.append([title, *([_session_block(cells, keep, table, figures)] if keep else [])])
    drawn = _panel(widths, rows, theme.rule, charset, top=(head(widths[0] - 2 if keep else cols - 6), ()), rules=(1,))
    first = len(lines) + 3  # the top edge, the header row and its rule
    lines += drawn
    span = (first + selected, first + selected) if 0 <= selected < len(snapshot.sessions) else (0, 0)
    return [truncate_line(line, cols) for line in lines], span


def _clock_text(at: float) -> str:
    try:
        return datetime.fromtimestamp(at).strftime("%m-%d %H:%M") if at > 0 else "--"
    except (OverflowError, OSError, ValueError):
        return "--"


def inert_lines(
    text: str, cols: int, style: Style, *, preview_chars: int | None = None, shown_rows: int | None = None,
) -> list[Line]:
    """Wrap bounded plain text without interpreting links, media markers or markup."""
    from .places_store import sanitize_inert_text  # the store imports gateway health, which uses Bot Board

    clean, clipped = sanitize_inert_text(text)
    if preview_chars is not None and len(clean) > preview_chars:
        clean = "".join(clusters_as_written(clean[: preview_chars + 1])[:-1]) + "…"
        clipped = False  # the cut carries its own mark
    wrapped = [row for part in clean.split("\n") for row in (wrap_line((Span(part, style),), cols) or [()])]
    if shown_rows is not None and len(wrapped) > shown_rows:
        wrapped = wrapped[:shown_rows]
        clipped = True
    if clipped:
        wrapped[-1] = truncate_line((*truncate_line(wrapped[-1], max(cols - 2, 0)), Span(" …", style)), cols)
    return wrapped


def message_lines(
    snapshot: BoardSnapshot, session: SessionRow | None, now: float, cols: int, theme: Theme, charset: str = "unicode",
) -> list[Line]:
    """Level 3's rows at `cols`: the session in a box (who and where, its model, tokens and cost), then its messages
    in a second box, each one's time and role in a column of their own and its text's first rows beside them."""
    view = snapshot.view
    title = (session.title or session.id) if session is not None else view.session
    width = max(cols - 4, 1)
    about: list[list[Line]] = []
    if session is not None:
        facts = f"{session.source} · {_count(session.message_count, 'message')} · last active {age_text(session.last_activity, now)}"
        about.append([(Span(facts, theme.muted),)])
        ran = " · ".join(part for part in (session.model, _usage_text(session.usage) if session.usage is not None else "") if part)
        if ran:
            about.append([(Span(ran, theme.muted),)])
    head = (Span(_text(view.profile), theme.muted), Span(" › ", theme.muted), Span(_text(title), theme.heading))
    lines = _panel([width], about or [[()]], theme.rule, charset, top=(head, ()))
    lines.append(())
    tail = (Span(f"the last {MESSAGE_ROWS_READ} at most, oldest first", theme.muted),)
    if snapshot.problem or not snapshot.messages:
        said = (Span(snapshot.problem, theme.warn),) if snapshot.problem else (Span("No messages.", theme.muted),)
        lines += _panel([width], [[said]], theme.rule, charset, top=(tail, ()))
        return [truncate_line(line, cols) for line in lines]
    lead = MESSAGE_LEAD
    room = max(cols - 7 - lead, 8)
    roles = {"user": theme.user, "assistant": theme.label, "tool": theme.tool}
    rows: list[list[Line]] = []
    for message in snapshot.messages:
        role = _text(strip_escapes(message.role))
        style = theme.tool if role == "tool" else theme.text
        kept = 1 if role == "tool" else MESSAGE_SHOWN_ROWS
        wrapped = inert_lines(
            message.text or "(empty)", room, style if message.text else theme.muted,
            preview_chars=MESSAGE_SHOWN_CHARS, shown_rows=kept,
        )
        for number, row in enumerate(wrapped):
            who = (Span(f"{_clock_text(message.at)} ", theme.muted),
                   Span(role, roles.get(role, theme.muted))) if number == 0 else ()
            rows.append([who, row])
    lines += _panel([lead, room], rows, theme.rule, charset, top=((), tail))  # right: clear of the time column's joint
    return [truncate_line(line, cols) for line in lines]


def _find(keys: Sequence[str], key: str, index: int) -> int:
    """Where `key` is in `keys` now; where it was when it is gone (or none was chosen), kept in range."""
    if key in keys:
        return keys.index(key)
    return min(index, max(len(keys) - 1, 0))


def _find_watch(
    keys: Sequence[tuple[str, str]], key: tuple[str, str] | None, index: int,
) -> int:
    if key is not None and key in keys:
        return keys.index(key)
    return min(index, max(len(keys) - 1, 0))


def _filtered_profiles(profiles: Sequence[Profile], query: str) -> list[Profile]:
    q = search_key(query.strip())
    if not q:
        return list(profiles)
    matched: list[Profile] = []
    for p in profiles:
        haystack = search_key(" ".join(
            part for part in (
                p.name,
                p.display,
                p.model,
                p.newest.model if p.newest else "",
                p.newest.title if p.newest else "",
                p.newest.source if p.newest else "",
            ) if part
        ))
        if q in haystack:
            matched.append(p)
    return matched


def _ordered_watches(watches_view: Mapping[str, Any] | None, query: str = "") -> list[dict[str, Any]]:
    from ..maintenance.watch_view import CONSUMER_HEALTH_STATES

    if not watches_view:
        return []
    groups = watches_view.get("groups") or {}
    q = search_key(query.strip())
    items: list[dict[str, Any]] = []
    for state in CONSUMER_HEALTH_STATES:
        for job in groups.get(state) or ():
            if not isinstance(job, Mapping):
                continue
            if q:
                haystack = search_key(" ".join(
                    str(job.get(k) or "")
                    for k in ("profile", "name", "id", "subtext", "inferred_source", "schedule", "consumer_health")
                ))
                if q not in haystack:
                    continue
            items.append(dict(job))
    return items


def _watch_state_style(state: str, theme: Theme) -> Style:
    if state == "needs_action":
        return theme.error
    if state == "retrying_transient":
        return theme.warn
    if state == "healthy_quiet":
        return theme.running
    return theme.muted


def _filter_bar(query: str, active: bool, theme: Theme) -> Line:
    cursor = "_" if active else ""
    if not query and not active:
        return ()
    return (
        Span("Filter: ", theme.label),
        Span(f"{query}{cursor}", theme.text if query else theme.muted),
    )


def watches_lines(
    snapshot: BoardSnapshot,
    selected_key: tuple[str, str] | None,
    now: float,
    cols: int,
    theme: Theme,
    charset: str = "unicode",
    *,
    filter_query: str = "",
    filter_active: bool = False,
) -> tuple[list[Line], tuple[int, int], list[tuple[str, str]]]:
    """Watches tab rows at `cols`, grouped by the 4 consumer health states."""
    from ..maintenance.watch_view import (
        CONSUMER_HEALTH_LABELS, CONSUMER_HEALTH_STATES, NEVER_RAN_SUBTEXT, schedule_words,
    )

    width = max(cols - 4, 1)
    wv = snapshot.watches_view
    counts = (wv.get("counts") if wv else None) or {}
    total_jobs = int(counts.get("jobs", 0))
    total_profiles = int(counts.get("profiles", 0))
    pieces: list[Piece] = [
        (0, "", _figure(str(total_jobs), "watch" if total_jobs == 1 else "watches", theme)),
        (1, " across ", _figure(str(total_profiles), "profile" if total_profiles == 1 else "profiles", theme)),
    ]
    for rank, (key, word, style) in enumerate((
        ("needs_action", "action", theme.error),
        ("retrying_transient", "retrying", theme.warn),
        ("healthy_quiet", "quiet", theme.running),
        ("paused", "paused", theme.muted),
    ), start=2):
        n = int(counts.get(key, 0))
        if n > 0:
            pieces.append((rank, " · ", (Span(f"{n} {word}", style),)))
    lines: list[Line] = _panel(
        [width], [[_fit((), pieces, width)]], theme.rule, charset,
        top=((Span(WATCHES_TITLE, theme.heading),), _tab_top("watches", theme)),
    )
    fbar = _filter_bar(filter_query, filter_active, theme)
    if fbar:
        lines.append(fbar)
    lines.append(())

    ordered_keys: list[tuple[str, str]] = []
    if wv is None:
        lines.append((Span("Could not read cron watches.", theme.warn),))
        return [truncate_line(line, cols) for line in lines], (0, 0), ordered_keys

    ordered = _ordered_watches(wv, filter_query)
    if not ordered:
        msg = "No watches match the filter." if filter_query.strip() else "No watches or cron jobs found. Press n to draft a new watch."
        lines.append((Span(msg, theme.muted),))
        return [truncate_line(line, cols) for line in lines], (0, 0), ordered_keys

    by_state: dict[str, list[dict[str, Any]]] = {s: [] for s in CONSUMER_HEALTH_STATES}
    for job in ordered:
        st = str(job.get("consumer_health") or "healthy_quiet")
        by_state.setdefault(st, []).append(job)

    span = (0, 0)
    for state in CONSUMER_HEALTH_STATES:
        items = by_state.get(state) or []
        if not items:
            continue
        style = _watch_state_style(state, theme)
        label = CONSUMER_HEALTH_LABELS.get(state, state)
        lines.append((Span(f"{label} ({len(items)})", style),))
        for job in items:
            prof = str(job.get("profile") or DEFAULT_PROFILE)
            job_id = str(job.get("id") or "")
            key = (prof, job_id)
            ordered_keys.append(key)
            highlighted = selected_key == key
            name = str(job.get("name") or job_id or "unknown")
            sched_raw = str(job.get("schedule") or "").strip()
            sched = schedule_words(sched_raw) if sched_raw else ""
            title_parts: list[Span] = [
                pointer(highlighted, theme),
                Span(f"[{prof}] ", theme.muted),
                Span(name, theme.menu_current if highlighted else theme.text),
            ]
            if job_id and job_id != name:
                title_parts.append(Span(f" ({job_id})", theme.muted))
            if sched:
                title_parts.append(Span(f" — {sched}", theme.muted))
            subtext = str(job.get("subtext") or NEVER_RAN_SUBTEXT)
            first = len(lines)
            lines.append(tuple(title_parts))
            lines.append((Span("    ", theme.muted), Span(subtext, style if state in ("needs_action", "retrying_transient") else theme.muted)))
            if highlighted:
                span = (first, len(lines) - 1)
        lines.append(())
    return [truncate_line(line, cols) for line in lines], span, ordered_keys


def _find_watch_job(watches_view: Mapping[str, Any] | None, watch_key: tuple[str, str]) -> dict[str, Any] | None:
    if not watches_view:
        return None
    prof_target, id_target = watch_key
    for prof in watches_view.get("profiles") or ():
        if not isinstance(prof, Mapping):
            continue
        pname = str(prof.get("profile") or DEFAULT_PROFILE)
        if pname != prof_target:
            continue
        for job in prof.get("jobs") or ():
            if isinstance(job, Mapping) and str(job.get("id") or "") == id_target:
                return dict(job)
    return None


def watch_detail_lines(
    snapshot: BoardSnapshot,
    watch_key: tuple[str, str],
    now: float,
    cols: int,
    theme: Theme,
    charset: str = "unicode",
) -> list[Line]:
    """Activity & proof detail view for a single cron watch."""
    from ..maintenance.watch_view import (
        CONSUMER_HEALTH_LABELS, NEVER_RAN_SUBTEXT, infer_watch_source, reason_words, schedule_words,
        watch_intent_detail_rows,
    )

    width = max(cols - 4, 1)
    job = _find_watch_job(snapshot.watches_view, watch_key)
    if job is None:
        return [truncate_line(line, cols) for line in _panel(
            [width], [[(Span("Watch not found.", theme.warn),)]], theme.rule, charset,
            top=((Span("Activity & proof", theme.heading),), ()),
        )]

    prof = str(job.get("profile") or watch_key[0] or DEFAULT_PROFILE)
    job_id = str(job.get("id") or watch_key[1])
    name = str(job.get("name") or job_id)
    c_health = str(job.get("consumer_health") or "healthy_quiet")
    health_label = CONSUMER_HEALTH_LABELS.get(c_health, c_health)
    style = _watch_state_style(c_health, theme)
    subtext = str(job.get("subtext") or NEVER_RAN_SUBTEXT)
    sched_raw = str(job.get("schedule") or "").strip()
    sched = schedule_words(sched_raw) if sched_raw else ""
    exec_state = str(job.get("execution_state") or "no_recorded_execution")
    deliv_state = str(job.get("delivery_state") or "none")

    summary_rows: list[list[Line]] = [
        [(Span("State: ", theme.label), Span(health_label, style), Span(f" · {subtext}", theme.muted))],
        [(Span("Execution: ", theme.label), Span(exec_state, theme.text),
          Span("  ·  Delivery: ", theme.label), Span(deliv_state, theme.text))],
    ]
    summary_rows.extend(
        [(Span(f"{label}: ", theme.label), Span(value, theme.muted))]
        for label, value in watch_intent_detail_rows(job)
    )
    if sched:
        sched_text = f"{sched} ({sched_raw})" if sched_raw and sched != sched_raw else sched
        summary_rows.append([(Span("Schedule: ", theme.label), Span(sched_text, theme.text))])
    if job.get("never_ran"):
        summary_rows.append([(Span("Last run: ", theme.label), Span(NEVER_RAN_SUBTEXT, theme.muted))])
    elif job.get("last_run_at"):
        summary_rows.append([(Span("Last run: ", theme.label), Span(str(job["last_run_at"]), theme.text))])
    if job.get("next_run_at"):
        summary_rows.append([(Span("Next run: ", theme.label), Span(str(job["next_run_at"]), theme.text))])
    if job.get("monitor_script"):
        summary_rows.append([(Span("Monitor: ", theme.label), Span(str(job["monitor_script"]), theme.muted))])
    if job.get("deliver"):
        summary_rows.append([(Span("Deliver: ", theme.label), Span(str(job["deliver"]), theme.muted))])

    signal = job.get("monitor_signal")
    if isinstance(signal, Mapping):
        kind = str(signal.get("kind") or "").strip()
        code = str(signal.get("reason") or "").strip()
        source, family = infer_watch_source(job)
        words = reason_words(code, platform=source, family=family)
        tag = "silent-green" if signal.get("silent_green") else (kind or "signal")
        code_part = f" ({kind}: {code})" if kind and code else (f" ({code or kind})" if (code or kind) else "")
        summary_rows.append([(
            Span("Monitor signal: ", theme.label),
            Span(f"{tag}{code_part} — {words}", theme.warn if signal.get("silent_green") else theme.error),
        )])

    retry = job.get("retry_pending")
    if isinstance(retry, Mapping) and (retry.get("at") or retry.get("cause")):
        attempt = retry.get("attempt", 0)
        at = str(retry.get("at") or "").strip() or "soon"
        cause = str(retry.get("cause") or "").strip() or "transient"
        summary_rows.append([(
            Span("Retry: ", theme.label),
            Span(f"attempt {attempt}, next {at} ({cause})", theme.warn),
        )])

    head = (Span(_text(prof), theme.muted), Span(" › ", theme.muted), Span(_text(name), theme.heading))
    lines = _panel([width], summary_rows, theme.rule, charset, top=(head, (Span("Activity & proof", theme.muted),)))
    lines.append(())

    execs = [ex for ex in (job.get("executions") or ()) if isinstance(ex, Mapping)][:5]
    if not execs:
        run_rows: list[list[Line]] = [[(Span(NEVER_RAN_SUBTEXT, theme.muted),)]]
    else:
        run_rows = []
        for ex in execs:
            ex_id = str(ex.get("id") or "?")
            ex_status = str(ex.get("status") or "unknown")
            when = str(ex.get("finished_at") or ex.get("started_at") or ex.get("claimed_at") or "").strip()
            err = " ".join(str(ex.get("error") or "").split())
            row_spans: list[Span] = [
                Span(f"{ex_id} ", theme.muted),
                Span(ex_status, theme.running if ex_status in ("ok", "success", "done", "completed") else theme.warn),
            ]
            if when:
                row_spans.append(Span(f" · {when}", theme.muted))
            if err:
                row_spans.append(Span(f" — {err}", theme.error))
            run_rows.append([tuple(row_spans)])
    lines += _panel([width], run_rows, theme.rule, charset, top=((Span("Recent runs (last 5 max)", theme.heading),), ()))
    lines.append(())

    incidents = [inc for inc in (job.get("incidents") or ()) if isinstance(inc, Mapping)][:5]
    if not incidents:
        inc_rows: list[list[Line]] = [[(Span("No incidents recorded.", theme.muted),)]]
    else:
        inc_rows = []
        for inc in incidents:
            inc_id = str(inc.get("id") or "?")
            inc_state = str(inc.get("state") or "unknown")
            ftype = str(inc.get("failure_type") or "unknown")
            err = " ".join(str(inc.get("error") or "").split())
            row_spans = [
                Span(f"{inc_id} ", theme.muted),
                Span(f"[{inc_state}/{ftype}]", theme.warn),
            ]
            if err:
                row_spans.append(Span(f" {err}", theme.error))
            inc_rows.append([tuple(row_spans)])
    lines += _panel([width], inc_rows, theme.rule, charset, top=((Span("Incidents (last 5 max)", theme.heading),), ()))
    return [truncate_line(line, cols) for line in lines]


def _template_source_lines(selected_idx: int, cols: int, theme: Theme, charset: str = "unicode") -> list[Line]:
    from ..maintenance.watch_view import WATCH_SOURCE_META, WATCH_SOURCES

    width = max(cols - 4, 1)
    rows: list[list[Line]] = []
    for idx, src in enumerate(WATCH_SOURCES):
        meta = WATCH_SOURCE_META[src]
        num = "0" if idx == 9 else str(idx + 1)
        highlighted = idx == selected_idx
        rows.append([(
            pointer(highlighted, theme),
            Span(f"{num}. ", theme.muted),
            Span(meta.label, theme.menu_current if highlighted else theme.text),
            Span(f"  ({meta.target_placeholder})", theme.muted),
        )])
    lines = _panel(
        [width], rows, theme.rule, charset,
        top=((Span("New watch — pick a source", theme.heading),), (Span("10 sources", theme.muted),)),
    )
    return [truncate_line(line, cols) for line in lines]


def _template_form_lines(
    source_idx: int,
    field_idx: int,
    target: str,
    what: str,
    every_idx: int,
    cols: int,
    theme: Theme,
    charset: str = "unicode",
) -> list[Line]:
    from ..maintenance.watch_view import (
        WATCH_EVERY, WATCH_SOURCE_META, WATCH_SOURCES, build_watch_prompt, schedule_words,
    )

    src = WATCH_SOURCES[source_idx % len(WATCH_SOURCES)]
    meta = WATCH_SOURCE_META[src]
    minutes = WATCH_EVERY[every_idx % len(WATCH_EVERY)]
    width = max(cols - 4, 1)
    rows: list[list[Line]] = [
        [(
            pointer(field_idx == 0, theme),
            Span(f"{meta.target_label}: ", theme.label),
            Span(target if target else meta.target_placeholder, theme.text if target else theme.muted),
            Span("_" if field_idx == 0 else "", theme.text),
        )],
        [(
            pointer(field_idx == 1, theme),
            Span("Watch for: ", theme.label),
            Span(what if what else meta.what_placeholder, theme.text if what else theme.muted),
            Span("_" if field_idx == 1 else "", theme.text),
        )],
        [(
            pointer(field_idx == 2, theme),
            Span("Interval: ", theme.label),
            Span(f"< {schedule_words(f'every {minutes}m')} >", theme.menu_current if field_idx == 2 else theme.text),
        )],
    ]
    lines = _panel(
        [width], rows, theme.rule, charset,
        top=((Span(f"New watch — {meta.label}", theme.heading),), (Span("local draft only", theme.muted),)),
    )
    lines.append(())
    prompt = build_watch_prompt(
        src,
        target.strip() or meta.target_placeholder,
        what.strip() or meta.what_placeholder,
        minutes,
    )
    preview_rows = [[row] for row in wrap_line((Span(prompt, theme.text),), max(width - 2, 10))]
    lines += _panel(
        [width], preview_rows, theme.rule, charset,
        top=((Span("Prompt preview (staged into composer)", theme.muted),), ()),
    )
    return [truncate_line(line, cols) for line in lines]


def _show_nothing(view: BoardView) -> None:
    return None


def _refresh_nothing() -> None:
    return None


@dataclass
class BotBoard(Pager):
    """The board in the pager: the levels, the highlight on each, and the newest snapshot the reader delivered."""

    FOOTER_ROWS: ClassVar[int] = 2

    lines: list[Line] = field(default_factory=list)
    snapshot: BoardSnapshot | None = None
    show: Callable[[BoardView], None] = _show_nothing  # tells the reader what to read next
    refresh: Callable[[], None] = _refresh_nothing
    clock: Callable[[], float] = time.time
    view: BoardView = field(default_factory=BoardView)
    profile_index: int = 0
    session_index: int = 0
    watch_index: int = 0
    # What the highlight is on, by name and id: the lists re-sort by activity at every read, so an index alone
    # would slide to another row under the person's Enter.
    highlighted_profile: str = ""
    highlighted_session: str = ""
    highlighted_watch: tuple[str, str] | None = None
    opened: SessionRow | None = None  # the level-2 row level 3 shows, for its header until its own row is read
    pending_draft: str | None = None
    pending_watch_action_target: tuple[str, str] | None = None
    _span: tuple[int, int] = field(default=(0, 0), init=False, repr=False, compare=False)
    _head: int = field(default=2, init=False, repr=False, compare=False)  # the first item's row: the header is above
    _follow: bool = field(default=True, init=False, repr=False, compare=False)
    _to_bottom: bool = field(default=False, init=False, repr=False, compare=False)
    _filter_active: bool = field(default=False, init=False, repr=False, compare=False)
    _filters: dict[str, str] = field(default_factory=lambda: {"bots": "", "watches": ""}, init=False, repr=False, compare=False)
    _watch_keys: list[tuple[str, str]] = field(default_factory=list, init=False, repr=False, compare=False)
    _template_mode: Literal["", "source", "form"] = field(default="", init=False, repr=False, compare=False)
    _template_source_idx: int = field(default=0, init=False, repr=False, compare=False)
    _template_field_idx: int = field(default=0, init=False, repr=False, compare=False)
    _template_target: str = field(default="", init=False, repr=False, compare=False)
    _template_what: str = field(default="", init=False, repr=False, compare=False)
    _template_every_idx: int = field(default=0, init=False, repr=False, compare=False)

    def open_new_watch(self) -> None:
        self._clear_search()
        self._filter_active = False
        self._template_mode = "source"
        self._template_source_idx = 0
        self._template_field_idx = 0
        self._template_target = ""
        self._template_what = ""
        self._template_every_idx = 0
        self.top = 0

    def _active_filter(self) -> str:
        return self._filters.get(self.view.tab, "")

    def _set_active_filter(self, value: str) -> None:
        self._filters[self.view.tab] = value

    def take(self, snapshot: BoardSnapshot) -> None:
        self.snapshot = snapshot

    def _current(self) -> BoardSnapshot | None:
        """The newest snapshot when it was read for the view shown now."""
        snapshot = self.snapshot
        return snapshot if snapshot is not None and snapshot.view == self.view else None

    def _visible_profiles(self) -> list[Profile]:
        if self.snapshot is None:
            return []
        return _filtered_profiles(self.snapshot.profiles, self._filters.get("bots", ""))

    def _visible_watch_keys(self) -> list[tuple[str, str]]:
        if self.snapshot is None:
            return []
        items = _ordered_watches(self.snapshot.watches_view, self._filters.get("watches", ""))
        return [(str(j.get("profile") or DEFAULT_PROFILE), str(j.get("id") or "")) for j in items]

    def _count(self) -> int:
        snapshot = self.snapshot
        if snapshot is None:
            return 0
        if self.view.tab == "watches":
            if self.view.watch_key is not None:
                return 0
            return len(self._visible_watch_keys())
        if self.view.profile:
            current = self._current()
            return len(current.sessions) if current is not None else 0
        return len(self._visible_profiles())

    def _handle_template_key(self, event: Key) -> bool:
        from ..maintenance.watch_view import (
            WATCH_EVERY, WATCH_SOURCE_META, WATCH_SOURCES, build_watch_prompt,
        )

        char = event.char if event.name == CHAR and not event.ctrl and not event.alt else ""
        if self._template_mode == "source":
            if event.name in (ESCAPE, LEFT) or char in ("q", "h"):
                self._template_mode = ""
                self.top = 0
                return True
            if list_nav_step(event) == 1 or char == "j":
                self._template_source_idx = (self._template_source_idx + 1) % len(WATCH_SOURCES)
                return True
            if list_nav_step(event) == -1 or char == "k":
                self._template_source_idx = (self._template_source_idx - 1) % len(WATCH_SOURCES)
                return True
            if char and char in "1234567890":
                idx = 9 if char == "0" else int(char) - 1
                if 0 <= idx < len(WATCH_SOURCES):
                    self._template_source_idx = idx
                    self._template_mode = "form"
                    self._template_field_idx = 0
                    self.top = 0
                return True
            if event.name in (ENTER, RIGHT) or char == "l":
                self._template_mode = "form"
                self._template_field_idx = 0
                self.top = 0
                return True
            return True

        # _template_mode == "form"
        if event.name == ESCAPE:
            self._template_mode = "source"
            self.top = 0
            return True
        if event.name == TAB or list_nav_step(event) == 1:
            self._template_field_idx = (self._template_field_idx + 1) % 3
            return True
        if list_nav_step(event) == -1:
            self._template_field_idx = (self._template_field_idx - 1) % 3
            return True
        if event.name in (LEFT, RIGHT) and self._template_field_idx == 2:
            delta = 1 if event.name == RIGHT else -1
            self._template_every_idx = (self._template_every_idx + delta) % len(WATCH_EVERY)
            return True
        if event.name == BACKSPACE:
            if self._template_field_idx == 0:
                self._template_target = self._template_target[:-1]
            elif self._template_field_idx == 1:
                self._template_what = self._template_what[:-1]
            return True
        if event.name == ENTER:
            src = WATCH_SOURCES[self._template_source_idx % len(WATCH_SOURCES)]
            meta = WATCH_SOURCE_META[src]
            minutes = WATCH_EVERY[self._template_every_idx % len(WATCH_EVERY)]
            target = self._template_target.strip() or meta.target_placeholder
            what = self._template_what.strip() or meta.what_placeholder
            self.pending_draft = build_watch_prompt(src, target, what, minutes)
            return False
        if char and char.isprintable():
            if self._template_field_idx == 0:
                self._template_target += char
            elif self._template_field_idx == 1:
                self._template_what += char
        return True

    def _handle_filter_key(self, event: Key) -> bool:
        char = event.char if event.name == CHAR and not event.ctrl and not event.alt else ""
        if event.name == ESCAPE:
            self._set_active_filter("")
            self._filter_active = False
            self.top = 0
            self._follow = True
            return True
        if event.name == ENTER:
            self._filter_active = False
            return True
        if event.name == BACKSPACE:
            self._set_active_filter(without_last_cluster(self._active_filter()))
            self.top = 0
            self._follow = True
            return True
        if char and char.isprintable():
            self._set_active_filter(self._active_filter() + char)
            self.top = 0
            self._follow = True
        return True

    def _paste(self, text: str) -> None:
        """A bracketed paste types into the template field or the list filter that owns the keys, as one line."""
        line = "".join(char for char in " ".join(text.splitlines()) if char.isprintable())
        if not line:
            return
        if self._template_mode == "form":
            if self._template_field_idx == 0:
                self._template_target += line
            elif self._template_field_idx == 1:
                self._template_what += line
        elif self._filter_active and not self._template_mode:
            self._set_active_filter(self._active_filter() + line)
            self.top = 0
            self._follow = True

    def _switch_tab(self, tab: Literal["bots", "watches"]) -> None:
        if self.view.tab == tab and not self.view.profile and not self.view.session and self.view.watch_key is None:
            return
        self._filter_active = False
        self._go(BoardView(tab=tab))

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        """One key; False when the person closed the board."""
        if self.search_active:
            return super().handle_key(event, rows)
        if isinstance(event, Paste):
            self._paste(event.text)
            return True
        if not isinstance(event, Key):
            return True
        if self._template_mode:
            return self._handle_template_key(event)
        if self._filter_active:
            return self._handle_filter_key(event)
        char = event.char if event.name == CHAR and not event.ctrl and not event.alt else ""
        ctrl_char = event.char if event.name == CHAR and event.ctrl and not event.alt else ""

        # Esc clears an active detail search or list filter before _back().
        if event.name == ESCAPE and (self.view.session or self.view.watch_key is not None) and self._search_query:
            return super().handle_key(event, rows)
        if event.name == ESCAPE and self._at_list_level() and self._active_filter():
            self._set_active_filter("")
            self.top = 0
            self._follow = True
            return True

        if event.name in (ESCAPE, LEFT) or char in ("q", "h"):
            return self._back()
        if char == "r":
            self.refresh()
        elif event.name == TAB and self._at_list_level():
            self._switch_tab("watches" if self.view.tab == "bots" else "bots")
        elif char == "1" and self._at_list_level():
            self._switch_tab("bots")
        elif char == "2" and self._at_list_level():
            self._switch_tab("watches")
        elif char == "/" and self._at_list_level():
            self._filter_active = True
        elif char == "n" and self.view.tab == "watches" and self.view.watch_key is None:
            self.open_new_watch()
        elif char == "e" and self.view.watch_key is not None:
            return self._stage_watch_remediation()
        elif self.view.watch_key is not None and char in ("a", "f", "x"):
            return self._handoff_watch(char)
        elif event.name in (ENTER, RIGHT) or char == "l":
            self._open()
        elif self.view.session or self.view.watch_key is not None:
            return super().handle_key(event, rows)
        elif list_nav_step(event) == 1 or char == "j":
            self._move(1)
        elif list_nav_step(event) == -1 or char == "k":
            self._move(-1)
        elif ctrl_char == "d":
            self._move(max(self.body_rows(rows) // 2, 1))
        elif ctrl_char == "u":
            self._move(-max(self.body_rows(rows) // 2, 1))
        elif event.name == PAGE_DOWN or ctrl_char == "f":
            self._move(self.body_rows(rows))
        elif event.name == PAGE_UP or ctrl_char == "b":
            self._move(-self.body_rows(rows))
        elif event.name == HOME or char == "g":
            self._move(-self._count())
        elif event.name == END or char == "G":
            self._move(self._count())
        return True

    def _stage_watch_remediation(self) -> bool:
        if self.snapshot is None or self.view.watch_key is None:
            return True
        job = _find_watch_job(self.snapshot.watches_view, self.view.watch_key)
        if job is None or job.get("health_state") != "needs_action":
            return True
        from ..workflows.watch_remediation import WatchRemediationError, parse_watch_target

        try:
            profile, job_id = parse_watch_target(":".join(self.view.watch_key))
        except WatchRemediationError:
            return True
        self.pending_draft = (
            f"Prepare a worktree fix for the Hermes watch `{profile}:{job_id}`. "
            f"Read its local evidence with `omh watches remediate {profile}:{job_id}` without `--create-ticket`. "
            "Verify the repository and propose a fix and a test. Ask before opening a worktree, "
            "creating a triage ticket, or changing the watch."
        )
        return False

    def _handoff_watch(self, key: str) -> bool:
        target = self.view.watch_key
        if target is None or self.snapshot is None or _find_watch_job(self.snapshot.watches_view, target) is None:
            return True
        profile, job_id = target
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", profile) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", job_id,
        ):
            return True
        if key == "a":
            self.pending_watch_action_target = target
        elif key == "f":
            self.pending_draft = (
                f"Diagnose the Hermes watch with profile `{profile}` and job ID `{job_id}`. "
                "Compare the schedule, last execution, delivery, and open incidents. Explain the cause and "
                "propose a fix and a verification step. Ask before changing the watch."
            )
        else:
            self.pending_draft = (
                f"Run the Hermes watch with profile `{profile}` and job ID `{job_id}` once using the native "
                "cronjob run action. Verify the exact profile and job first; if they cannot be verified, stop. "
                "Report the observed admission or result without changing the schedule."
            )
        return False

    def _at_list_level(self) -> bool:
        if self.view.tab == "watches":
            return self.view.watch_key is None
        return not self.view.profile and not self.view.session

    def _move(self, step: int) -> None:
        last = max(self._count() - 1, 0)
        if self.view.tab == "watches":
            keys = self._visible_watch_keys()
            self.watch_index = min(max(self.watch_index + step, 0), last)
            if keys:
                self.highlighted_watch = keys[self.watch_index]
        elif self.view.profile:
            current = self._current()
            self.session_index = min(max(self.session_index + step, 0), last)
            if current is not None and current.sessions:
                self.highlighted_session = current.sessions[self.session_index].id
        else:
            profiles = self._visible_profiles()
            self.profile_index = min(max(self.profile_index + step, 0), last)
            if profiles:
                self.highlighted_profile = profiles[self.profile_index].name
        self._follow = True

    def _open(self) -> None:
        snapshot = self.snapshot
        if snapshot is None:
            return
        if self.view.tab == "watches":
            if self.view.watch_key is not None:
                return
            keys = self._visible_watch_keys()
            if keys and self.watch_index < len(keys):
                self.highlighted_watch = keys[self.watch_index]
                self._go(BoardView(tab="watches", watch_key=self.highlighted_watch))
            return
        if self.view.session:
            return
        if not self.view.profile:
            profiles = self._visible_profiles()
            if self.profile_index < len(profiles):
                self.highlighted_profile = profiles[self.profile_index].name
                self._go(BoardView(self.highlighted_profile))
                self.session_index, self.highlighted_session = 0, ""
            return
        current = self._current()
        if current is not None and self.session_index < len(current.sessions):
            self.opened = current.sessions[self.session_index]
            self.highlighted_session = self.opened.id
            self._go(BoardView(self.view.profile, self.opened.id))
            self._to_bottom = True

    def _back(self) -> bool:
        if self.view.tab == "watches":
            if self.view.watch_key is not None:
                self._go(BoardView(tab="watches"))
                return True
            return False
        if self.view.session:
            self._go(BoardView(self.view.profile))
        elif self.view.profile:
            self._go(BoardView())
        else:
            return False
        return True

    def _go(self, view: BoardView) -> None:
        self._clear_search()
        self.view = view
        self.top = 0
        self._follow = True
        self.show(view)

    def _page(self, cols: int, rows: int, theme: Theme) -> tuple[list[Line], str]:
        self._draw(cols, theme)
        body = self.body_rows(rows)
        if self._template_mode:
            return super()._page(cols, rows, theme)
        if self.view.tab == "watches":
            if self._follow and self.view.watch_key is None and self.snapshot is not None:
                self._follow = False
                first, last = self._span
                if first < self.top:
                    self.top = 0 if first <= self._head else first
                elif last >= self.top + body:
                    self.top = min(first, last - body + 1)
            return super()._page(cols, rows, theme)
        # Level 1 draws from any snapshot (every one carries the profiles); level 2 waits for its own read.
        drawn = self.snapshot is not None if not self.view.profile else self._current() is not None
        if self._to_bottom and self._current() is not None:
            self._to_bottom = False
            self.top = max(len(self.lines) - body, 0)
        elif self._follow and not self.view.session and drawn:
            self._follow = False
            first, last = self._span
            if first < self.top:
                self.top = 0 if first <= self._head else first  # the first item brings the header above it back
            elif last >= self.top + body:
                self.top = min(first, last - body + 1)
        return super()._page(cols, rows, theme)

    def _draw(self, cols: int, theme: Theme) -> None:
        if self._template_mode == "source":
            self.lines = _template_source_lines(self._template_source_idx, cols, theme)
            self._span = (0, 0)
            return
        if self._template_mode == "form":
            self.lines = _template_form_lines(
                self._template_source_idx,
                self._template_field_idx,
                self._template_target,
                self._template_what,
                self._template_every_idx,
                cols,
                theme,
            )
            self._span = (0, 0)
            return

        snapshot = self.snapshot
        now = self.clock()
        if snapshot is None:
            self.lines, self._span = [(Span("Reading…", theme.muted),)], (0, 0)
            return

        if self.view.tab == "watches":
            if self.view.watch_key is not None:
                self.lines = watch_detail_lines(snapshot, self.view.watch_key, now, cols, theme)
                self._span = (0, 0)
                return
            keys = self._visible_watch_keys()
            self.watch_index = _find_watch(keys, self.highlighted_watch, self.watch_index)
            selected_key = keys[self.watch_index] if keys else None
            if selected_key is not None:
                self.highlighted_watch = selected_key
            self.lines, self._span, self._watch_keys = watches_lines(
                snapshot,
                selected_key,
                now,
                cols,
                theme,
                filter_query=self._filters.get("watches", ""),
                filter_active=self._filter_active,
            )
            self._head = 4
            return

        visible_profiles = self._visible_profiles()
        self.profile_index = _find(
            [profile.name for profile in visible_profiles], self.highlighted_profile, self.profile_index,
        )
        if not snapshot.profiles and snapshot.problem:
            self.lines, self._span = [(Span(snapshot.problem, theme.warn),)], (0, 0)
            return
        if not self.view.profile:
            self.lines, self._span = profile_lines(visible_profiles, self.profile_index, now, cols, theme)
            fbar = _filter_bar(self._filters.get("bots", ""), self._filter_active, theme)
            if fbar:
                self.lines = [*self.lines[:BOARD_HEAD_ROWS], fbar, *self.lines[BOARD_HEAD_ROWS:]]
                self._span = (self._span[0] + 1, self._span[1] + 1)
                self._head = BOARD_HEAD_ROWS + 1
            else:
                self._head = BOARD_HEAD_ROWS
            return
        current = self._current()
        if current is None:
            self.lines, self._span = [(Span(f"{_text(self.view.profile)} · reading…", theme.muted),)], (0, 0)
            return
        if not self.view.session:
            self.session_index = _find([row.id for row in current.sessions], self.highlighted_session, self.session_index)
            self.lines, self._span = session_lines(current, self.session_index, now, cols, theme)
            self._head = self._span[0] - self.session_index  # the first session's row: the boxes above it are header
            return
        session = current.sessions[0] if current.sessions else self.opened  # the row as read now, else as opened
        self.lines, self._span = message_lines(current, session, now, cols, theme), (0, 0)

    def _apply_search_footer(self, footer: list[Line], theme: Theme) -> list[Line]:
        """Keep the bottom read-only status row intact while showing detail search on the keys row."""
        if len(footer) > 1:
            return [self._search_footer(theme), *footer[1:]]
        return super()._apply_search_footer(footer, theme)

    def footer(self, position: str, theme: Theme) -> list[Line]:
        """The keys, then the title, where the page is, and how old the reading is."""
        if self._template_mode == "source":
            keys = TEMPLATE_SOURCE_KEYS
        elif self._template_mode == "form":
            keys = TEMPLATE_FORM_KEYS
        elif self._filter_active:
            keys = f"Filter: {self._active_filter()}_  (Enter keep · Esc clear)"
        elif self.view.tab == "watches":
            keys = WATCH_DETAIL_KEYS if self.view.watch_key is not None else WATCHES_KEYS
            if self.view.watch_key is not None and self.snapshot is not None:
                job = _find_watch_job(self.snapshot.watches_view, self.view.watch_key)
                if job is not None and job.get("health_state") == "needs_action":
                    keys = f"{WATCH_REMEDIATION_KEYS}  {keys}"
        elif self.view.session:
            keys = MESSAGE_KEYS
        else:
            keys = BOARD_KEYS
        snapshot = self.snapshot
        age = f"read {age_text(snapshot.read_at, self.clock())}" if snapshot is not None else "reading…"
        refresh = f"every {BOARD_REFRESH_SECONDS:g} s"
        return [
            (Span(f" {keys} ", theme.status),),
            (Span(f" read-only · {self.title} · rows {position} · {age} · {refresh} ", theme.status),),
        ]

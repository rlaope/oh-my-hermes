"""What's new: a few lines on what changed in this version of OMH, said once after an update.

`WHATS_NEW` is written by hand in each release's prep PR, from that version's
`CHANGELOG.md` section: three to five of the changes a person sees, one line
each. `tests/test_tui_whats_new.py` fails when the package's own version has no
entry, so a release cannot ship without one.

The last version whose What's new this OMH home has seen is kept in
`<omh_home>/tui/whats-new.json`. A fresh session's launch shows the block under
the launch card when the running version differs from the recorded one, and
records the running one once the block is drawn, so it shows once. A home with
no record that has run the OMH TUI before (`EARLIER_TUI_STATE`: an install from
before this record existed) is shown the block too (owner, 2026-11-02); one
with no TUI state at all is a new install, which records the version and shows
nothing. `/whats-new` shows the block whenever it is asked for.
"""

from __future__ import annotations

from pathlib import Path

from ..system.local_store import atomic_write_json, read_json_object_result
from .style import Line, Span
from .theme import Theme
from .width import truncate_line, wrap_line

SHOWN_SCHEMA = "omh_tui_whats_new/v1"
HEADING = "What's new in v{version}"
BULLET = "  · "
SHORT_HINT = " · /whats-new lists it"
# Below this many columns (a phone's terminal), an item that does not fit goes on under itself instead of being cut.
WRAP_BELOW = 60
# What an OMH TUI that ran before writes under the OMH home, relative to it: the launch card's skills, written by
# every launch that names a Hermes profile, and by nothing but the TUI. Not `setup-profile.json`, which `omh setup`
# writes before a new install's first launch, nor `tui/theme.json`, which `omh theme` writes from the shell.
EARLIER_TUI_STATE = ("tui/launch-skills.json",)

WHATS_NEW: dict[str, tuple[str, ...]] = {
    "7.0.3": (
        "OMH flags stale tests and failures hidden by shell pipelines",
        "Single-query runs can suggest related files from earlier reads",
        "Interrupted coding runs get recovery guidance on the next turn",
        "The code graph now indexes JavaScript, Rust and Go",
        "Press Ctrl+E in /sessions or /resume to change a session’s project",
    ),
    "7.0.2": (
        "Handover replaces /persistent outcome for measured goals",
        "Review the measurement and token budget before approving a goal",
        "Project memory reuses checks within a lookup",
        "The code graph follows TypeScript and TSX imports",
        "DAG checks can compare a failing test with a passing control",
    ),
    "7.0.1": (
        "The code graph follows TypeScript and TSX imports",
        "DAG checks can compare a failing test with a passing control",
        "Focused local editing can flag Python patches that break a constraint",
        "Handover can track a measured goal within a token budget",
        "Handover replaces /persistent outcome for measured goals",
    ),
    "7.0.0": (
        "Ctrl+S opens Places: Inbox, Signals, Artifacts, Board and Bots",
        "omh handover on gives project work to a worker; your chat stays free",
        "The first message of a session carries 18% less OMH text",
        "Hermes lists two OMH skills; all others still work by name",
        "Twelve rarely used tools are gone; the release note has the list",
    ),
    "6.0.1": (
        "Follow Agents, DAG and Persistent in Slack, Discord and Telegram",
        "Large memory collections skip unrelated records at the start of a turn",
        "Your memory opt-out survives a plugin refresh",
        "DAG recognizes quiet pytest results and rejects skipped-only runs",
        "Kanban keeps tasks created in the same second in order across pages",
    ),
    "6.0.0": (
        "Keep one goal across retries with /persistent start <goal>",
        "Use /persistent background <goal> with a running Hermes gateway",
        "Run independent tasks with /agents or linked steps with /dag",
        "Follow Agents in cyan, DAG in violet and Persistent in mint",
        "Reviewed memory lookups reuse work and skip superseded values",
    ),
    "5.0.8": (
        "Opt-in Antigravity CLI executor preset: omh coding executors add agy",
        "Hermes 1.0.7 validates all OMH middleware declared in plugin.yaml",
        "omher 1.3.6: mid-turn photos, floating Details, and Kanban Rooms",
        "DAG guard holds Kanban review handoffs and keeps damaged run files",
        "Hardened JSONL framing, Codex TOML install, and Windows paths",
    ),
    "5.0.7": (
        "Hermes Desktop has three Celestials themes. Search for omh in Cmd/Ctrl+K",
        "The Desktop Agents panel can show subagents from all chats",
        "Alt+P remembers automatic proofreading after a successful check",
        "Paste or drop files into an omher Room to attach them to a draft",
    ),
    "5.0.6": (
        "Long text histories reopen without repeated image preview scans",
        "Use /kanban to open a board below the composer",
        "Enable next-prompt suggestions with omh theme suggest on",
        "omh update --set-channel release saves the stable update channel",
        "omher lets you preview thread answers in the main chat",
    ),
    "5.0.5": (
        "omher: Multi-Bot Rooms in the sidebar, with @mentions and routing",
        "omher adopts Hermes v1.0.0: Cloud machines, MCP panel, subagents",
        "Code review runs two model lanes, review-deep and review-wide",
        "Google AI Ultra models join the chains; Sign in with Google (AI Ultra)",
        "/watches: Hermes cron watches in four states; Space w opens it",
    ),
    "5.0.4": (
        "/model adds a 2-pane explorer with Roles, speed stats and inline keys",
        "Long-term memory gains SQLite hybrid search, entity graph & dreaming",
        "Shift+Tab stays in normal/plan; /yolo on asks before dropping prompts",
        "omher: Antigravity + API usage meters, +N overflow pill and Memory UI",
        "omher: bot threads survive Windows reboots; auth scopes to -p <bot>",
    ),
    "5.0.3": (
        "A Hermes Desktop theme and launch look: /theme desktop",
        "/diff opens a read-only pager on the workspace's Git diff",
        "/queue shows inputs Hermes still holds after a gateway restart",
        "Hermes Desktop: the DAG page lists runs across chats",
        "omher: each thread has its own model, and Diff takes comments",
    ),
    "5.0.2": (
        "Paste images and files into an omher bot's thread",
        "Pause and resume a whole DAG run from the tree",
        "/sessions lists every local Hermes profile, one block per bot",
        'A misread "be quiet" no longer silences a thread for good',
        "Slash commands typed mid-turn follow Claude Code",
    ),
    "5.0.1": (
        "/sessions lists your conversations, not cron or subagent runs",
        "The TUI follows Hermes' display.timestamps and display.show_cost",
        "Ctrl+V pastes the clipboard's text when there is no image",
        "In /dag, e opens the highlighted node's handoff",
        "omh doctor says why a bot went quiet",
    ),
    "5.0.0": (
        "A closed terminal's session comes back by itself on the next omh",
        "Code in the TUI reads in more than one colour; the accent is violet",
        "Asking to review a diff or PR runs the code-review discipline",
        "A mise-managed codex or python3 runs again in omh coding run",
    ),
    "4.0.9": (
        "Code review drops findings it can't show and lists what it didn't check",
        "A benchmark counts review false alarms and real bugs, OMH on vs off",
        "A re-run of the same dag can skip the nodes that already passed",
        "A message sent mid-turn gets a one-line answer before the next tool call",
    ),
    "4.0.8": (
        "Enter during a turn steers it now, as in Claude Code",
        "A drag copies clean, and the wheel scrolls the terminal's scrollback",
        "/resume looks like Claude Code's picker; /sessions renames and deletes",
        "/compact is one gauge row, and what you type meanwhile goes on after",
        "Bare /model lists the models you last switched to first",
    ),
    "4.0.7": (
        "The TUI runs on its own Hermes runtime, so bot restarts never pause it",
        "/gateway restart loads new OMH code and picks the session back up",
        "Tables are boxes, and a table wider than the screen wraps in its cells",
        "Attached images show a preview under the prompt that sends them",
        "Each finished subagent is briefed in the transcript as it ends",
    ),
    "4.0.6": (
        "The working glow around the screen's edge is gone",
        "Markdown tables are drawn as columns while a reply streams",
        "Scene looks colour the whole screen, chat area and composer included",
        "Vim mode changes the cursor shape: beam in INSERT, block in NORMAL",
        "After a plan is accepted, you can run it as a DAG",
    ),
    "4.0.5": (
        "One part of the screen that fails to draw no longer ends the session",
        "A slow or busy Hermes gateway no longer drops the running turn",
        "A paste that loses its paste markers no longer sends its first line",
        "Ctrl+N/P and Ctrl+J/K move through pickers, lists and menus",
        "The info line shows the OMH version and says when a newer one is out",
    ),
    "4.0.4": (
        "Vim mode in the composer: turn on Hermes' display.vim_mode",
        "Kanagawa Wave: a theme (omh theme use kanagawa) and a launch look",
        "A steer sent during a turn shows as a prompt row",
        "On Windows, OMH opens the Hermes home Hermes itself uses",
        "Named identities: a prompt and a model chain you pick per request",
    ),
}


def shown_path(omh_home: Path) -> Path:
    """Where the version last shown is kept: under the OMH home, beside the TUI's other choices."""
    return Path(omh_home) / "tui" / "whats-new.json"


def read_shown(omh_home: Path) -> str | None:
    """The version whose What's new this home last recorded; None when nothing this module wrote is there."""
    record, _error = read_json_object_result(shown_path(omh_home))
    if record is None or record.get("schema_version") != SHOWN_SCHEMA:
        return None
    version = record.get("version")
    return version if isinstance(version, str) else None


def is_due(omh_home: Path, version: str) -> bool:
    """Whether this launch shows `version`'s What's new: `version` has an entry and is not the recorded one, and the
    home either recorded another version or, recording none, has run the OMH TUI before. Writes nothing."""
    shown = read_shown(omh_home)
    if shown == version or not WHATS_NEW.get(version):
        return False
    return shown is not None or any((Path(omh_home) / name).exists() for name in EARLIER_TUI_STATE)


def record_shown(omh_home: Path, version: str) -> bool:
    """Record `version` as said; whether it was written (a home that cannot be written says it again next time)."""
    try:
        atomic_write_json(shown_path(omh_home), {"schema_version": SHOWN_SCHEMA, "version": version})
    except OSError:
        return False
    return True


def whats_new_text(version: str) -> str:
    """The block as plain text, for `/whats-new`; "" when `version` has no entry."""
    items = WHATS_NEW.get(version, ())
    return "\n".join([HEADING.format(version=version), *(BULLET.lstrip() + item for item in items)]) if items else ""


def whats_new_forms(version: str, theme: Theme, width: int) -> list[list[Line]]:
    """The block as drawn under the launch card, longest first, each row cut to `width`: the heading and its items,
    then the heading alone with the command that lists them (for a card that leaves fewer rows); [] when `version`
    has no entry."""
    items = WHATS_NEW.get(version, ())
    if not items:
        return []
    heading = Span(HEADING.format(version=version), theme.heading)
    whole: list[Line] = [(heading,), *((Span(BULLET, theme.dim), Span(item, theme.text)) for item in items)]
    if width < WRAP_BELOW and width > len(BULLET) + 8:
        indent = Span(" " * len(BULLET), theme.dim)
        whole = [(heading,)]
        for item in items:
            rows = wrap_line((Span(item, theme.text),), width - len(BULLET))
            whole += [(Span(BULLET, theme.dim) if i == 0 else indent, *row) for i, row in enumerate(rows)]
    short: list[Line] = [(heading, Span(SHORT_HINT, theme.hint))]
    return [[truncate_line(row, width) for row in form] for form in (whole, short)]

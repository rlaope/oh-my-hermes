"""The transcript of one OMH TUI session, and the rule for when its lines may leave the live region.

Inline scrollback: a line printed above the live region lives in
the terminal's own scrollback and is never repainted; only the live region
repaints. So the model answers three questions for the app loop:

- `take_stable_lines`: lines that will never change again. Each is returned
  once and then belongs to the terminal.
- `live_lines`: everything not yet taken, as it looks now (painted inside the
  live region every frame).
- `history_lines`: every block held, as `/history` shows them (its pager
  renders them a page at a time, with `block_rows`). At most `BLOCK_CAP`
  blocks are held; past it the oldest ones already taken are dropped
  (`dropped` counts them).

The invariant the tests hold: at any moment, the lines already taken followed
by `live_lines()` equal `history_lines(details=False)` at the same width
(unless `toggle_details` expanded the live block, or the cap dropped blocks,
or a Markdown table taller than the live region was released as it grew: those
rows keep the column widths they had when released, while `/history` and a
redraw recompute the widths over the whole table; no cell is lost or repeated).
Only the LAST block can still change; appending any block first closes the
one before it, so a block is flushed only after every block above it.

Assistant text opens with a bold `● ` in the text colour on its first row, and
every later row of that reply, however many flushes it arrives in, is indented
to match, so a reply reads as one block beside the dim `❯ ` of the prompt above
it. Two kinds of block hang on a rail in the left gutter (`RAIL`: a thin
bar `┃` in the block's colour and a space; a bar meets the ones above and
below it, so a block's rail is one line): your prompt's in dim grey, and
each tool call's in the launch look's `Theme.accent` (a failed or denied one's
red, as its band is; its mark says every other state). A reply has no rail
(owner, 2026-11-15): its `⚚ Hermes` header in the skin's accent, the banner's
colour (`Theme.brand`), starts at the left edge and its text sits at the
reply's indent, so it reads apart from the railed blocks. Nothing has a band behind it.

A slash command the person runs is a block of its own: `❯ /name arg` on the prompt's dim
rail, in the hint colour, then what it printed under `⎿`, each part in its level's colour
and, for a warning or an error, its glyph. Its echo stays live while the
command may still print (`close_command` ends that); what it says meanwhile
is its output (`command` names the command speaking). Typed while a block
is live (a running tool, a streaming reply), the echo is held under that
block, as a steer is, and written at the next boundary once the command is
over. A long output shows its first `OUTPUT_PREVIEW_ROWS` rows and a count
of the rest, which names Ctrl+O (`/history` shows it too).

Flush policy: a user or notice block flushes at once; assistant text flushes
per completed source line (a trailing blank line waits for the text after it,
so a reply that ends there leaves nothing to take back) and fully at
`message.complete`; the markdown state (an open fence) carries across the
flush boundary; thinking flushes as ONE collapsed row ("▸ thought for 4.2s");
a tool group flushes when the next block arrives (message text, thinking) or
at `message.complete`, as one row per call (`● name(argument summary)`, the
mark a shape and a colour per state, `TOOL_MARKS`, and the name bold in its
tool family's hue, `TOOL_FAMILIES`) with what it printed under `⎿`, two blank
rows between two calls (`CALL_GAP_ROWS`), no header over them; a read or a load
says in one line what it read instead (`_read_summary`), and an `omh_memory` or `omh_remember` recall that
found records lists them, a line each (`_recall_lines`), which one band of the
dag-ulw aura sweeps as the call completes, while its group is live and only
where the aura moves (`_glint_band`). A run of consecutive plumbing calls
(`PLUMBING_TOOLS`: loading a skill, reading tool details) folds into one row,
`● Loaded 4 skills + tool details · a, b, c, d  3.5s` (a failed one keeps its own
row, and the details view unfolds the run); a run of consecutive calls of one other tool folds into one row
over each call's command, `● terminal · 3 calls  0.9s` (`_runs_with`, `_run_rows`; a call with an answer, a diff, a
recall or a failure keeps its own row; a live run is never shorter than the lone call it grew from), and a shell call that
feeds a script through a heredoc reads `terminal(python3 script · 23 lines)`
(`_heredoc_summary`). A `delegate_task` call that hands out work is drawn, while it
runs and once it succeeds, as a launch: a count row and one branch per agent's
title and what it runs as (`_launched`, `RouteLabels`, `_launch_rows`), never folded into a run; its result shows
only in the details view, and its branches type themselves in while the render
is given a time (`live_lines`' `now`). A
`tool.generating` row (`◌`) is a draft: a `tool.start` takes over the first
unclaimed draft of its name, or else the first unclaimed draft of the
`tool_call` bridge (`gateway_contract.TOOL_CALL_BRIDGE`), whose call starts
under the name of the tool it reached. A draft no start took is dropped when
its group closes, so it is never written or counted, and a group left with no
calls shows nothing. An edit tool whose `tool.complete` carries
an `inline_diff` shows that diff under its row's `⎿` (`diff_view.py`): the first
`PREVIEW_LINES` diff lines and a count of the rest, which Ctrl+O's details
view (and `history_lines` with details) shows in full. Lines rendered at one width stay as they were taken; a
resize changes only what has not been taken yet.

A subagent that finishes is briefed as a block of its own (`AgentDoneBlock`, the
owner's ask of 2026-11-05, after Claude Code's `● Teammate @x finished`):
`● <name> finished  1m 35s · ↓1.8k`, the mark green only for a completed agent
(`● … failed` in red, `▪ … interrupted` and `○ … cancelled` muted); a dag
node's child is named by its role and its id as a handle, `● build @notify
finished` (the role plain, `@<id>` in a hue its node's place in its run
picks, `theme.agent_style`, the same on every row), with the node's label on
one muted row under it; then the first lines of its reply, or its error, in
at most two muted rows under the name, ending in `…` where it said more. The
app writes it as an aside (`add_aside`), so it waits under a streaming reply
or a running call and is written at the next block boundary, in the order the
agents finished. Past `AGENT_HELD_SHOWN` held at once, the live region folds
the older ones into one row (`_held_rows`); `/history` (`shown_blocks`) holds
every one whole meanwhile.

Two events do not mean what their names suggest, measured against Hermes
6c61c3e27d (the recorded fixtures and the gateway source):

- `thinking.delta` is the agent's spinner and wait text ("(⌐■_■) analyzing...",
  "" clears it; `tui_gateway/agent_callbacks.py::_agent_thinking_update` says
  "They are not reasoning blocks"). It sets `activity`, never a block.
- `reasoning.available` relays the assistant's own content, cut to 500 chars
  (`agent/turn_response_intake.py::_relay_thinking`); in every recorded turn it
  repeats the answer. It is ignored. Real reasoning arrives as `reasoning.delta`.

A MoA turn (`moa.*`) asks reference models before the aggregator answers.
Each `moa.reference` is a block of its own, a thinking row labelled
`◇ Reference 1/3 — <model>` whose text the details view shows, as Hermes' Ink
TUI keeps it; `moa.progress` and an aggregator `moa.phase` set `moa`, the
words the working row adds (`MoA: refs 2/3`, `MoA: aggregating…`), until the
turn ends.

Nothing here is written to disk.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
import json
import re
import time
from typing import Any

from ..plugin_bundle.omh.hud_text import compact_count, elapsed_text
from ..plugin_bundle.omh.next_prompt import split_next_prompt, visible_reply
from .a2ui_surface import surface_chart, surface_rows
from .dag_block import DagBlock, rows as dag_rows
from .diff_view import DIFF_FILE, FILE_ARROW, DiffLine, diff_rows, parse_inline_diff
from .escapes import strip_escapes
from .gateway import Event
from . import gateway_contract as contract
from .gateway_contract import TOOL_CALL_BRIDGE
from .inline_image import (
    MODE_DIRECT,
    MODE_KITTY,
    MODE_UNICODE,
    OMHER_MEDIA_COLS,
    OMHER_MEDIA_MAX_PER_REPLY,
    OMHER_MEDIA_ROWS,
    PREVIEW_KEEP,
    Preview,
    encode_omher_media,
    split_media_lines,
)
from .markdown import (
    GrowingLine,
    MarkdownState,
    clean_text,
    is_table_divider_cells,
    opens_table,
    split_table_row,
    table_block,
    render_growing,
    render_lines,
    wrap_prefixed,
)
from .motion import ENTER_SECONDS, ENTER_STAGGER, entered, entering
from .style import NO_COLOR, Line, Span, Style, fill, media_mark, media_of
from .slash import slash_spans, slash_token_ranges
from .theme import TOOL_FAMILIES, Theme, agent_style, kind_style, on_band
from .ui_chart import ChartSnapshot, ChartView
from .width import cell_width, cluster_width, clusters, line_width, truncate, truncate_left, truncate_line

TOOL_GENERATING = "generating"
TOOL_RUNNING = "running"
TOOL_OK = "ok"
TOOL_ERROR = "error"
TOOL_DENIED = "denied"
TOOL_INTERRUPTED = "interrupted"  # still open when its group closed: it never reported a result
TOOL_RECORDED = "recorded"  # a resumed session's call: Hermes' record says what ran, not how it ended

NOTICE_INFO = "info"
NOTICE_OK = "ok"  # something the person allowed went ahead
NOTICE_WARN = "warn"
NOTICE_ERROR = "error"
# What a command that failed printed: on the red band in the error colour, as a failed tool's output lines are,
# with no mark of its own (the command's `✗` line under it has the one mark).
OUTPUT_FAILED = "failed"
# A Hermes reply on `App`'s allow list, whose template marks one value per line: a line of a shape in TITLE_MARKS
# draws that value bold or in the code colour, as written (`_marked_spans`); any other line is drawn as written.
OUTPUT_MARKED = "marked"
# The lines Hermes bf0203a794 builds its /title reply from (`locales/en.yaml` gateway.title): (what opens the line, up
# to its mark; the mark that closes it; whether the value is code, not bold). `set_to` (:469) "✏️ Session title set:
# **{title}**"; `current_with_title` (:471) "📌 Session: `{session_id}`" then "Title: **{title}**"; `current_no_title`
# (:472) the same id line, then "No title set. Usage: `/title My Session Name`"; the last: the line a line of that
# shape must follow. A reply of no such shape (the slash
# worker's `cli.title.set` "Session title set: {title}", en.yaml:2533; a title refused as in use,
# hermes_state_titles.py:163) is drawn as written.
TITLE_MARKS = (
    ("✏️ Session title set: **", "**", False, ""),
    ("Title: **", "**", False, "📌 Session: `"),  # not the slash worker's `cli.title.current` "Title: {title}" (:2528)
    ("📌 Session: `", "`", True, ""),
    ("No title set. Usage: `", "`", True, "📌 Session: `"),
)

# How much of a final's first word `_settle_reply` looks for in a steered reply's streamed text: a bound, so the
# search stays linear in the reply's length.
FIRST_WORD_CHARS = 200

INTERRUPTED_NOTICE = "Interrupted."
# Hermes' cancellation sentinel (`agent/conversation_loop.py` `INTERRUPT_WAITING_FOR_MODEL_PREFIX` plus the elapsed
# time): the `final_response` of a turn stopped while it waited on the model. It is cancellation metadata, not prose,
# yet it reaches the TUI as a reply where Hermes does not strip it: a `message.complete` from a relay or an older
# gateway, a streamed delta, and the history row Hermes persists for that turn (resume, `session.history`). Only a
# reply that is the sentinel whole is dropped; the same words inside a longer answer stay.
INTERRUPT_SENTINEL = re.compile(r"Operation interrupted: waiting for model response \(\d+(?:\.\d+)?s elapsed\)\.?")


def is_interrupt_sentinel(text: str) -> bool:
    """`text` is Hermes' cancellation sentinel and nothing else (`INTERRUPT_SENTINEL`)."""
    return INTERRUPT_SENTINEL.fullmatch(text.strip()) is not None


INTERRUPT_SENTINEL_FIXED = "Operation interrupted: waiting for model response ("
INTERRUPT_SENTINEL_TAIL = "s elapsed)."


def may_become_interrupt_sentinel(text: str) -> bool:
    """`text`, a reply still streaming, is so far the start of `INTERRUPT_SENTINEL` and nothing else: it may yet
    turn out to be the sentinel, so its live block draws nothing until it diverges or the turn ends."""
    said = text.strip()
    if len(said) <= len(INTERRUPT_SENTINEL_FIXED):
        return INTERRUPT_SENTINEL_FIXED.startswith(said)
    if not said.startswith(INTERRUPT_SENTINEL_FIXED):
        return False
    elapsed = said[len(INTERRUPT_SENTINEL_FIXED) :]
    seconds = re.match(r"\d+(?:\.\d*)?", elapsed)
    if seconds is None:
        return False
    tail = elapsed[seconds.end() :]
    return not tail or not seconds.group().endswith(".") and INTERRUPT_SENTINEL_TAIL.startswith(tail)


# An interrupted turn the person did not stop (`Transcript.hermes_interrupted`): Hermes ended it itself, as when the
# session's lease was lost (Hermes #142161), and the person may want it to go on.
HERMES_INTERRUPTED_NOTICE = "Hermes interrupted this turn; send `continue` to go on."
# The same end when the TUI sends that `continue` itself after a short wait (`App._arm_auto_continue`).
HERMES_RESUMING_NOTICE = "Hermes interrupted this turn; sending `continue` in {seconds} s · Esc cancels"
FAILED_NOTICE = "The turn ended with an error."
# The first row a full redraw prints when `retake_tail` left the session's earlier blocks out; once the cap
# below has dropped blocks, /history no longer holds them all, and the row says how many it does.
LEFT_OUT_NOTICE = "⋯ {earlier} · /history shows all"
LEFT_OUT_DROPPED_NOTICE = "⋯ {earlier} · /history shows the last {held}"
# /history's first row once the cap below has dropped blocks.
DROPPED_NOTICE = "⋯ {earlier} no longer held"
# The most blocks a transcript holds (Hermes' own TUI keeps 800 messages). Past it the oldest blocks already
# printed are dropped: they stay in the terminal's scrollback until a full redraw clears it, and /history no
# longer has them.
BLOCK_CAP = 2000

USER_MARK = "❯ "  # the composer's mark (`composer.PROMPT`), dim, before your prompt's dim text, on its band
# A steer the person sent: SENT until Hermes answers, then QUEUED (Hermes took it: it reads it after its next
# tool call, or sends it as the next prompt while compressing, and says the same for both) or REFUSED. A steer into
# the main turn then stays QUEUED, under the live blocks, until the turn is past it (TAKEN: at the first tool that
# finishes, whose results carry it to the model, or when the turn ends or its session is left first). A subagent's
# steer stays QUEUED, as Hermes said. A steer reads as a prompt you sent (owner, 2026-10-30: as Claude Code shows
# one), dim while it waits and as any prompt once taken; only a refusal reads otherwise.
STEER_SENT = "sent"
STEER_QUEUED = "queued"
STEER_TAKEN = "taken"
STEER_REFUSED = "refused"
STEER_REFUSED_MARK = "⧗ "
COMMAND_MARK = USER_MARK  # a command the person ran, echoed in the hint colour above what it printed
# What a call or a command printed hangs under its row behind `  ⎿  `, and its later rows line up with the words.
OUTPUT_MARK = "⎿  "
OUTPUT_INDENT = "  "
# The rows a command's output shows under its echo; past them one row counts the rest (rows at that width, so the
# count changes with it), which Ctrl+O's details view shows.
OUTPUT_PREVIEW_ROWS = 12
# Blank rows between two calls of one group (a folded run of plumbing calls is one of them): one more than between two
# blocks, so a turn's calls read apart (owner's pick of 2026-11-09, after Claude Code's spacing).
CALL_GAP_ROWS = 2
OUTPUT_MORE = "… +{count} {noun} · ctrl+o shows all"
# What a tool's output or a diff cut short says after its count: the key whose view shows the rest.
SHOWS_ALL = " · ctrl+o shows all"
COLLAPSED_MARK = "▸"
EXPANDED_MARK = "▾"
ASSISTANT_MARK = "● "
ASSISTANT_INDENT = "  "
# Who a reply is from: a header row `⚚ Hermes · <model>` over the reply (owner's variant B of 2026-10-28); with
# ASSISTANT_HEADER False, variant A: `⚚ ` in the `● `'s place on the reply's first row and no header.
AGENT_MARK = "⚚"
AGENT_NAME = "Hermes"
ASSISTANT_HEADER = True
# A call's mark by its state: a shape of its own for each, in its state's colour, so the colour is never the only
# signal. Running in `running` (the delegation view's running blue), done green, failed or denied red; dim for a
# call cut off, one still being written, and a resumed session's call, whose outcome its record does not keep.
TOOL_MARKS = {
    TOOL_RUNNING: "○", TOOL_OK: "●", TOOL_ERROR: "✗", TOOL_DENIED: "✗", TOOL_INTERRUPTED: "▪", TOOL_RECORDED: "●",
    TOOL_GENERATING: "◌",
}
RAIL = "┃ "  # the left rail of a prompt or a tool call (a reply has none): a thin bar in the block's colour, and a space
RAIL_LIGHT = "│"  # your prompt's bar without colour, so it differs from a tool call's
GUTTER = Style(gutter=True)  # a rail's or a reply margin's cells, which the pager's copy leaves out
# A running tool's mark alternates the running blue and dim this often, counted from its own start, so calls that run
# side by side pulse each on its own. Only the live region is drawn with a clock; scrollback gets the settled mark.
PULSE_SECONDS = 0.5
# An `omh_memory` or `omh_remember` call that recalled something sweeps one band of the dag-ulw aura across its output
# rows as it completes, while its group is still live; it moves only where the aura does (`Transcript.live_lines`'s
# `glint`), and a row in scrollback is drawn as it always is. Both tools return the same recall result.
MEMORY_TOOLS = ("omh_memory", "omh_remember")
RECALL_GLINT_SECONDS = 0.9
RECALL_GLINT_CELLS = 8
RECALL_TYPE_CELLS = 12  # a recalled record's type column at most: its summary is what the row is for
DETAIL_INDENT = "  "
COLUMN_GAP = "  "


@dataclass
class UserBlock:
    text: str
    done: bool = True
    from_queue: bool = False
    # The command and skill names a `/name` token in `text` resolved to as it was sent, drawn bold in their colour;
    # for a prompt from the session's history (`recorded`), the names its catalog has (`resolve_recorded_prompts`).
    known: frozenset[str] = frozenset()
    recorded: bool = False
    images: tuple[str, ...] = ()  # the labels of the images it went with, `[Image #1]`, one `⎿` row each under it
    # What to draw under each label, by the same index: a checked preview (`inline_image.preview_from`), or None
    # (or nothing, for an image past the end) where there is none.
    previews: tuple[Preview | None, ...] = ()
    # While a preview for one of its images is still being rendered (`Transcript.stop_waiting` ends it): it is not
    # taken into scrollback, and the blocks after it wait in the live region with it. It is still `done`, so nothing
    # appended after it closes it as it closes a live block.
    waiting: bool = False


@dataclass
class SteerBlock:
    """A steer the person sent (`text`) and what came of it (`state`; for STEER_REFUSED, `outcome` says what).

    `agent` names the subagent it was for; "" is the main turn.
    """

    text: str
    state: str = STEER_SENT
    outcome: str = ""
    agent: str = ""
    done: bool = True
    images: tuple[str, ...] = ()  # a cut-in's image captions, drawn under it as under any prompt
    previews: tuple[Preview | None, ...] = ()
    from_colon: bool = False


@dataclass
class ImageBlock:
    """An image a tool made or looked at: its name, and its preview under it."""

    caption: str
    preview: Preview
    done: bool = True


@dataclass
class NoticeBlock:
    text: str
    level: str = NOTICE_INFO
    done: bool = True
    one_line: bool = False  # a background notice (`review_line`): one dim row, cut with `…`, never wrapped
    mark: str = ""  # a catch row's `✦ OMH`, drawn before `text` in the launch look's colours (`Theme.catch_mark`)


@dataclass
class CommandBlock:
    """A command the person ran (`command`, as typed), and what it printed under it, each part with its level.

    Open (`done` False) while the command may still print; the app closes it
    once the command's calls are answered, and appending any other block
    closes it too. `whole` keeps the output uncut.
    """

    command: str
    parts: list[tuple[str, str]] = field(default_factory=list)
    whole: bool = False
    done: bool = False


@dataclass
class AssistantBlock:
    text: str = ""
    done: bool = False
    model: str | None = ""  # the session's model as it began (`Transcript.model`); None: not known (a resumed reply)
    omher_media: bool = False  # emit inline OmherMedia blocks for `MEDIA:` paths once done
    # The rows the last full redraw measured for it once done, with what they were drawn from: (text, model,
    # omher_media, width, theme, rows), while it is inside that redraw's tail (`Transcript._measure_tail`). The next
    # redraw at that width and theme takes them as they are instead of wrapping the reply again.
    kept: tuple[str, str | None, bool, int, Theme, tuple[Line, ...]] | None = field(default=None, compare=False, repr=False)
    agent_name: str = AGENT_NAME  # fixed when the reply enters its transcript


@dataclass
class TurnSummaryBlock:
    """The line that closes a turn: how long it took, its tool calls, and what it wrote (None when unknown)."""

    seconds: float
    tools: int
    output_tokens: int | None = None
    done: bool = True
    waited: float = 0.0  # the part of `seconds` a question Hermes asked waited on the person
    clock: str = ""  # its local wall-clock start and end (`turn_clock`), under Hermes' `display.timestamps`; "" off


# How an agent's briefing (`AgentDoneBlock`) says it ended: its mark, and the word after its name. Only a completed
# agent's mark is green, as in the agent list (`subagents.DONE_MARK`): a failure's is red, the rest muted.
AGENT_FINISHED = "finished"
AGENT_FAILED = "failed"
AGENT_INTERRUPTED = "interrupted"
AGENT_CANCELLED = "cancelled"
AGENT_DONE_MARKS = {AGENT_FINISHED: "●", AGENT_FAILED: "●", AGENT_INTERRUPTED: "▪", AGENT_CANCELLED: "○"}
AGENT_SAID_ROWS = 2  # the most rows a briefing gives what the agent said
AGENT_SAID_LINES = 3  # its reply's first lines read for them: enough to fill them, and to know there was more
AGENT_SAID_INDENT = "  "  # under the name, past the mark and its space
AGENT_FACT_SEPARATOR = " · "
AGENT_SAID_CUT = "…"
# Briefings held under a live block (a running `delegate_task`) are drawn in the live region until its boundary: the
# newest `AGENT_HELD_SHOWN` whole, in what the live region's room leaves once the live block, the fold row and their
# spacers have theirs (and a quarter of the screen at most), and the rest as one muted row,
# `● 9 more finished · 1 failed`, so the running call stays on screen. All are written whole at the boundary.
AGENT_HELD_SHOWN = 3
AGENT_HELD_SHARE = 4  # the newest briefings drawn whole take at most 1/4 of the screen's rows
AGENT_HELD_RESERVE = 3  # the spacer above the held rows, the fold row and the spacer under it
AGENT_HELD_MORE = "{count} more {outcome}"


@dataclass
class AgentDoneBlock:
    """A subagent that finished, briefed in the transcript as its `subagent.complete` arrives: `● <name> finished`
    and its time and output tokens (`facts`), a dag node's label (`title`), then the first lines of its reply, or its
    error (`said`)."""

    name: str
    outcome: str = AGENT_FINISHED  # AGENT_FINISHED, AGENT_FAILED, AGENT_INTERRUPTED or AGENT_CANCELLED
    facts: tuple[str, ...] = ()  # `2m 14s`, `↓1.2k`: the row drops them from the last where it has no room
    said: tuple[str, ...] = ()  # its reply's or its error's lines, cleaned
    done: bool = True
    title: str = ""  # a dag node's label, on one dim row under a `name` that is the node's id; "" for none
    handle: bool = False  # `name` is a dag node's id, drawn `@<name>` in its own hue (`theme.agent_style`)
    role: str = ""  # a dag node's role (`build`, `verify`, …), plain, before the handle; "" for none
    node_index: int | None = None  # the node's place in its run's definition order, which picks the handle's hue


@dataclass
class ThinkingBlock:
    text: str = ""
    done: bool = False
    started_at: float | None = None
    ended_at: float | None = None
    label: str = ""  # a MoA reference's header, shown in place of "thought for"; "" for the model's own reasoning


@dataclass
class ToolRow:
    tool_id: str
    name: str
    args_summary: str = ""
    status: str = TOOL_GENERATING
    started_at: float | None = None
    duration_s: float | None = None
    summary: str = ""
    # An edit's `inline_diff` as Hermes sent it, UTF-8 encoded, parsed when drawn (`diff_lines`). Encoded, because
    # a str holding one character past Latin-1 (every Hermes diff has `┊` and `→`) takes two bytes for each of
    # its characters, which made the diff held as a str larger than the parsed lines; as bytes it is about half.
    # `surrogatepass` both ways: JSON can carry a lone surrogate, which plain UTF-8 refuses to encode.
    inline_diff: bytes = b""
    diff_root: str = ""  # the session's working directory, which the diff's file names are shown relative to
    # The parsed diff, kept while the row's group is live (it is drawn again on every change); None otherwise.
    held_lines: tuple[DiffLine, ...] | None = field(default=None, repr=False, compare=False)
    # The first lines of what the tool printed (`TOOL_OUTPUT_KEEP` at most; the last ones for a successful shell run),
    # and how many more it printed; for a failed tool, its error's first line.
    output: tuple[str, ...] = ()
    output_more: int = 0
    # What the person answered a question this call asked, as (words, notice level), drawn under its row.
    answers: list[tuple[str, str]] = field(default_factory=list)
    # An interpreter fed its script through a heredoc, `python3 script · 23 lines` (`_heredoc_summary`): shown in its
    # row instead of `args_summary`, which the details view shows.
    script: str = ""
    # When a memory recall that found records completed (`_recall`), on the transcript's clock; else None.
    recalled_at: float | None = None
    arrived: bool = False  # its launch rows stand whole (`Transcript.end_arrivals`)
    # `omh_ui` start arguments wait here until a successful tool.complete accepts them.
    pending_surface: object = None
    surface: object = None
    chart_call: bool = False
    anchor_id: str = ""
    # The titles of the agents a `delegate_task` call hands out, in order (`_launched`): drawn as a tree, one row each.
    lanes: tuple[str, ...] = ()
    lane_kinds: tuple[str, ...] = ()  # what each of `lanes` runs as (`RouteLabels.of`), "" where nothing says
    # It came after a lone finished call of its tool whose output was on screen: their live run keeps that output's
    # last rows while it has fewer rows than the lone call had (`_run_rows`), so it never gets shorter.
    after_output: bool = False

    def diff_lines(self, hold: bool = False) -> tuple[DiffLine, ...]:
        """The diff colour-stripped and classified, its file names relative to `diff_root`.

        With `hold` the lines are kept for the next call that holds; without,
        any kept lines are let go and the diff is parsed from its bytes.
        """
        if hold and self.held_lines is not None:
            return self.held_lines
        lines = tuple(
            DiffLine(line.kind, FILE_ARROW.join(_relative(self.diff_root, side) for side in line.text.split(FILE_ARROW)))
            if line.kind == DIFF_FILE
            else line
            for line in parse_inline_diff(self.inline_diff.decode("utf-8", "surrogatepass"))
        )
        self.held_lines = lines if hold else None
        return lines

    def answer_refused(self) -> bool:
        """Whether an answer under the row says the call was refused or its question closed unanswered
        (`✗ denied · …`, `✗ timed out · …`: one at `NOTICE_ERROR`)."""
        return any(level == NOTICE_ERROR for _text, level in self.answers)


@dataclass
class ToolGroup:
    tools: list[ToolRow] = field(default_factory=list)
    done: bool = False


Block = (
    UserBlock | AssistantBlock | ThinkingBlock | ToolGroup | NoticeBlock | CommandBlock | TurnSummaryBlock | SteerBlock
    | DagBlock | AgentDoneBlock | ChartSnapshot | ImageBlock
)


# ── payload reading ───────────────────────────────────────────────────────


def as_text(value: object) -> str:
    """`value` when it is a string, else "": how every gateway payload field is read."""
    return value if isinstance(value, str) else ""


def _first_line(text: str) -> str:
    for line in text.split("\n"):
        cleaned = clean_text(line).strip()
        if cleaned:
            return cleaned
    return ""


def _last_line(text: str) -> str:
    for line in reversed(text.split("\n")):
        cleaned = clean_text(line).strip()
        if cleaned:
            return cleaned
    return ""


def _is_blank(line: str) -> bool:
    if line.isprintable():  # nothing in it `clean_text` drops or expands: a streaming line is not cleaned each frame
        return not line.strip()
    return not clean_text(line).strip()


def _source_lines(text: str) -> list[str]:
    """`text` split into lines without the blank lines it opens with (a segment starts "\\n\\n")."""
    lines = text.split("\n")
    while len(lines) > 1 and _is_blank(lines[0]):
        lines.pop(0)
    return lines


def _without_trailing_blanks(lines: list[str]) -> list[str]:
    while lines and _is_blank(lines[-1]):
        lines.pop()
    return lines


def _display_lines(text: str) -> list[str]:
    """Every source line as it shows now, the unfinished last one included."""
    return _without_trailing_blanks(_source_lines(text))


_DIVIDER_MARKS = frozenset("|:- ")  # what a table's divider line is made of
# A line that may be a divider: its spaces any but a line break (a "\r" a CRLF reply leaves, a no-break or an
# ideographic space), with any control or bidi control `clean_text` drops (`is_unpainted`) taken as one. A prefilter
# only, `opens_table` decides. The `-` is required by a lookahead, not between two starred runs, so a long line of
# dashes that fails at its end is searched once, not once per dash. Escapes are stripped before the search.
# `_UNPAINTED` and `[^\S\n]` must stay disjoint (no \x1c-\x1f, no \x85: Python counts them as spaces): a character
# both alternatives take is matched two ways, and a line of them backtracks exponentially.
_UNPAINTED = "\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\u202a-\u202e\u2066-\u2069"
_DIVIDER_LINE = re.compile(
    rf"^(?=[^\n]*-)(?:[^\S\n]|[{_UNPAINTED}])*\|(?:[|:\-{_UNPAINTED}]|[^\S\n])*$", re.MULTILINE
)


def _table_row(line: str) -> bool:
    """`line` goes on a table: a row of two cells or more, or a divider."""
    cells = split_table_row(clean_text(line))
    return len(cells) >= 2 or is_table_divider_cells(cells)


def _stable_lines(
    text: str, final: bool = False, cap: int | None = None, height: Callable[[list[str]], int] | None = None
) -> list[str]:
    """The source lines that can no longer change: complete ones, minus trailing blanks.

    A trailing run of `|` lines is held back too: a header is decided only
    once its divider has arrived, and taken rows are never repainted. A held
    table of more than `cap` lines, or with a body row and more than `cap`
    rows by `height` (the rows the held lines draw: wrapped cells take
    several), is released as it grows.
    """
    *complete, partial = _source_lines(text)
    lines = _without_trailing_blanks(complete)
    if final:  # the last take, at exit: nothing is left to wait for, so a complete `|` row goes out
        return lines
    held = len(lines)
    while held and lines[held - 1].strip().startswith("|"):
        held -= 1

    def tall(at: int) -> bool:
        return cap is not None and (len(lines) - at > cap or height is not None and height(lines[at:]) > cap)

    if len(lines) - held > 2 and opens_table(lines[held], lines[held + 1]) and tall(held):
        # a table taller than the live region is released as it grows, on the columns it has. A next table in the
        # run (a header and its divider, the next table's held with them) is held on its own until it is tall too.
        # A released table's last row waits while the line after it may yet be a divider, as it is then the header
        # of a next table; with one row, the table waits whole, so its columns are laid out over that row too.
        last = held
        run = "\n".join(lines[held:])
        if strip_escapes(run) != run:  # a divider may carry escapes: search the lines as `clean_text` leaves them
            run = "\n".join(map(clean_text, lines[held:]))
        line_at, searched = held, 0
        for match in _DIVIDER_LINE.finditer(run):  # at C speed: a long run is searched on every take
            line_at += run.count("\n", searched, match.start())
            searched = match.start()
            at = line_at - 1  # the header the divider-shaped line may open a table on
            if at < held + 2 or not opens_table(lines[at], lines[at + 1]):
                continue
            # a divider-shaped header opens a table only where no table goes on (after a `|` line that is no row)
            if not is_table_divider_cells(split_table_row(clean_text(lines[at]))) or not _table_row(lines[at - 1]):
                last = at
        if last > held and not tall(last):
            return lines[:last]
        after = "".join(clean_text(partial).split())  # the line being written without its spaces, "" before any mark
        divider_yet = set(after) <= _DIVIDER_MARKS and after[:1] in ("", "|")
        if len(lines) - last > 2 and len(lines) == len(complete) and divider_yet:
            return lines[:-1] if len(lines) - last > 3 else lines[:last]
        return lines
    return _without_trailing_blanks(lines[:held])


def _extension(streamed: str, text: str) -> str | None:
    """What `text` adds past `streamed` when it opens with all of `streamed`, spaces and line breaks aside; None
    when it does not. One pass over each, so linear in their lengths."""
    at, end = 0, len(text)
    for ch in streamed:
        if ch.isspace():
            continue
        while at < end and text[at].isspace():
            at += 1
        if at == end or text[at] != ch:
            return None
        at += 1
    return text[at:].rstrip()


def _is_bare_error(text: str, error: str) -> bool:
    """True when the reply slot holds nothing but the backend's "Error: …" fallback (Ink's rule)."""
    stripped = text.strip()
    return not stripped or stripped == f"Error: {error}".strip() or stripped == error.strip()


_JSON = json.JSONDecoder()


def _decoded_result(result: object) -> object:
    """A tool result Hermes handed over as text, decoded when that text opens with a JSON object; else `result`.

    Hermes' TUI gateway decodes a result with `json.loads` and passes the text on when that fails, so a result
    with anything after its JSON (a notice appended for the model) or a result encoded twice arrives as a string,
    and its `output` was drawn as one escaped line: `{"status": "success", "output": "total 8\\ndrwx…`. The object
    at the front is read with `raw_decode`, a string it decodes to is read once more, and what follows the object
    is the model's, not the person's. Text that is not a JSON object stays text, and is drawn as it is.
    """
    if not isinstance(result, str):
        return result
    text = result.strip()
    for _depth in range(2):
        if not text.startswith(("{", '"')):
            return result
        try:
            value, _end = _JSON.raw_decode(text)
        except (ValueError, RecursionError):
            return result
        if isinstance(value, dict):
            return value
        if not isinstance(value, str):
            return result
        text = value.strip()
    return result


def tool_result_status(result: object) -> str:
    """ok / error / denied from a `tool.complete` result (the wire carries no status flag of its own).

    An approval the user denied comes back from the terminal tool as `status: "blocked"`
    (recorded: exit_code -1, `user_summary` "You denied this command — it did not run.");
    the approval gates' own dicts say `approved: false` / `user_consent: false`. A clarify
    question that went unanswered says how its wait ended in `outcome` (`UNANSWERED_OUTCOMES`).
    A kanban call that worked says `ok: true` beside the status its ticket landed in, `blocked` among them.
    """
    if not isinstance(result, dict):
        return TOOL_OK
    if (
        (result.get("status") == "blocked" and result.get("ok") is not True)
        or result.get("approved") is False or result.get("user_consent") is False
        or (isinstance(result.get("outcome"), str) and result["outcome"] in UNANSWERED_OUTCOMES)
    ):
        return TOOL_DENIED
    if result.get("error") or result.get("success") is False or result.get("status") == "error":
        return TOOL_ERROR
    exit_code = result.get("exit_code")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0:
        return TOOL_ERROR
    return TOOL_OK


def _ui_shown(result: object, status: str) -> bool:
    return status == TOOL_OK and isinstance(result, dict) and result.get("shown") is True


def _recall(name: str, result: object) -> dict[str, Any] | None:
    """The result of a completed call that recalled something, else None: an `omh_memory` or `omh_remember` recall
    whose result says it found records, read from the fields the tool writes (`action`, `status`, `record_count`),
    never from its words. Hermes hands a plugin tool's JSON over decoded; a string is decoded here."""
    if name not in MEMORY_TOOLS:
        return None
    try:
        found = json.loads(result) if isinstance(result, str) else result
    except (ValueError, RecursionError):
        return None
    if not isinstance(found, dict):
        return None
    count = found.get("record_count")
    if (found.get("action") == "recall" and found.get("status") == "found" and isinstance(count, int)
            and not isinstance(count, bool) and count > 0):
        return found
    return None


def _recall_lines(found: dict[str, Any]) -> tuple[str, ...]:
    """What a recall found, one line a record, from the records in its own result and nothing read anywhere else: its
    type, then its summary's first line (`decision  rotate refresh tokens per session`), the types padded to one
    column in terminal cells, a type cut to `RECALL_TYPE_CELLS` so the summary stays in sight. Both are written by a
    person or a model, so each goes through `_first_line` (escapes and control characters dropped, as for any tool
    output) and the row is cut to the width like any output row. A record with no summary is left out, and records
    that are not a list are none."""
    found_records = found.get("records")
    records = [(truncate(_first_line(as_text(record.get("record_type"))), RECALL_TYPE_CELLS),
                _first_line(as_text(record.get("summary"))))
               for record in (found_records if isinstance(found_records, list) else []) if isinstance(record, dict)]
    records = [(kind, summary) for kind, summary in records if summary]
    column = max((cell_width(kind) for kind, _summary in records), default=0)
    return tuple(f"{kind}{' ' * (column - cell_width(kind))}  {summary}" if column else summary
                 for kind, summary in records)


def _result_summary(payload: dict[str, Any]) -> str:
    summary = _first_line(as_text(payload.get("summary")))
    if summary:
        return summary
    result = payload.get("result")
    if isinstance(result, dict):
        for key in ("user_summary", "error", "output"):
            line = _first_line(as_text(result.get(key)))
            if line:
                return line
        return ""
    return _first_line(as_text(result))


# Hermes' tool bridge previews a call as a label, `<what> · <detail>` (6c61c3e27d `tools/tool_labels.py`), whose
# separator is the one the transcript puts between its own fields (`✻ 30s · 1 tool`).
BRIDGE_TOOLS = frozenset({"tool_call", "tool_search", "tool_describe"})
LABEL_SEPARATOR = " · "
# A dag-ulw node's goal and an omh_team helper's goal end with the marker that binds the child (`delegation_ledger`;
# a goal from before an update opens with it). Hermes' preview of a `delegate_task` call joins the goals, each cut to
# 40 characters (`2 tasks: Export API [dag:export/api] | Wire the export button to API [dag:ex...`), and a person
# reads the label: a whole marker goes wherever it is (a model may add text after it), and so does one the cut left a
# head of at the end of a goal, up to and including its `...`; the goal can end the row, or be followed by the `...` of
# Hermes' 80-character cut of the whole row. A head too short to name its kind (`[`, `[d`, `[omh`) goes only after the
# space OMH writes before a marker.
_GOAL_MARKERS = re.compile(
    r"\s?\[(?:dag:[a-z0-9][a-z0-9-]{0,31}/[a-z0-9][a-z0-9-]{0,31}|omh-team:[^\]|]{1,200})\]"
    r"|\s?\[(?:dag:[a-z0-9/-]*|omh-team:[a-z0-9/_-]*)\.\.\.(?=\s*\||[\s.]*\Z)"
    r"|\s\[(?:omh-team|omh-tea|omh-te|omh-t|omh-|omh|om|o|dag|da|d)?\.\.\.(?=\s*\||[\s.]*\Z)"
)


# The shell tools, and the interpreters among their commands that read a whole script from a heredoc on their stdin
# (`python3 - <<'PY'`): such a call is summarised by its interpreter and the script's length.
SHELL_TOOLS = TOOL_FAMILIES["shell"]
SCRIPT_INTERPRETERS = frozenset({"python", "python3", "node", "bash", "sh", "zsh", "ruby", "perl"})
_VERSIONED_PYTHON = re.compile(r"python3\.\d+")
# A heredoc's opener at the end of its line (`<<'PY'`, `<<-EOF`), never a here-string (`<<<`: no `<` before the
# two, and the word after them refuses a third) or a shift (`$((1<<3))`); `dash` is `<<-`'s (its terminator may be
# indented with tabs), `word` the terminator.
_HEREDOC = r"(?<!<)<<(?P<dash>-?)\s*(?P<quote>['\"]?)(?P<word>[A-Za-z_]\w*)(?P=quote)"
_HEREDOC_OPENER = re.compile(_HEREDOC + r"\s*$")
# A line as `_command_lines` reads it, left to right: arithmetic (`$(( 1 << n ))`, `((x << y))`) and a quoted string
# (`"a << b c"`, `'<<EOF'`), where `<<` is never a heredoc, then an `opener` anywhere (`cat <<'EOF' > notes.md`).
_SHELL_SPANS = re.compile(r"\$?\(\(.*?\)\)|'[^']*'|\"(?:[^\"\\]|\\.)*\"|(?P<opener>" + _HEREDOC + ")")
_COMMAND_SEPARATOR = re.compile(r"&&|\|\||;|\|")
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=\S*")
UV_RUN_VALUE_OPTIONS = frozenset({"--with", "--python", "-p", "--project", "--directory", "--group", "--extra",
                                  "--env-file"})


def _script_interpreter(segment: str) -> str:
    """The interpreter one command runs to read its script from stdin (`python3` in `FOO=1 uv run python3 -u -`),
    or "" when the command is anything else (`cat > a.py`, `git commit -F -`, `python3 tool.py`)."""
    words = segment.split()
    while words and _ENV_ASSIGNMENT.fullmatch(words[0]):
        words.pop(0)
    if words[:1] == ["env"]:
        words.pop(0)
        while words and (_ENV_ASSIGNMENT.fullmatch(words[0]) or words[0].startswith("-")):
            words.pop(0)
    if words[:2] == ["uv", "run"]:
        words = words[2:]
        while words and words[0].startswith("-"):
            if words.pop(0) in UV_RUN_VALUE_OPTIONS and words:
                words.pop(0)
    if not words or not all(word.startswith("-") for word in words[1:]):  # a script file is no stdin script
        return ""
    name = words[0].rsplit("/", 1)[-1]
    return name if name in SCRIPT_INTERPRETERS or _VERSIONED_PYTHON.fullmatch(name) else ""


def _ends_heredoc(line: str, opener: re.Match[str]) -> bool:
    """Whether `line` is the terminator `opener` names (tab-indented after `<<-`)."""
    return (line.lstrip("\t") if opener["dash"] else line).rstrip() == opener["word"]


def _command_lines(lines: list[str]) -> int:
    """The commands among shell lines, one a line: a line ending in `\\` and the next are one, and a blank line, a `#`
    comment and a heredoc's body (up to its terminator) are none."""
    count = at = 0
    while at < len(lines):
        line, at = lines[at], at + 1
        while line.endswith("\\") and at < len(lines):
            line, at = line[:-1] + lines[at], at + 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        count += 1
        for opener in (span for span in _SHELL_SPANS.finditer(line) if span["opener"]):
            while at < len(lines) and not _ends_heredoc(lines[at], opener):
                at += 1
            at += 1
    return count


def _heredoc_summary(payload: dict[str, Any]) -> str:
    """`python3 script · 23 lines` for a shell call whose heredoc feeds an interpreter its script, with
    `+ N commands` for the commands around it; "" for any other call, which shows its own command (`_call_summary`).

    The heredoc's opener may be on any line (`set -e` before it, `cd /repo &&`
    before the interpreter); the script is the lines between it and its
    terminator. The commands counted are those chained before the interpreter
    and the lines around the script as `_command_lines` counts them, so another
    heredoc's body, a continued line and a comment add none. Another command
    fed a heredoc (`cat > a.py <<'EOF'`, `git commit -F - <<'MSG'`,
    `gh pr create --body-file - <<'EOF'`), a here-string (`<<<`) and a shift
    (`$((1<<3))`) are not scripts.
    """
    args = payload.get("args")
    command = as_text(args.get("command")) if isinstance(args, dict) else ""
    if as_text(payload.get("name")) not in SHELL_TOOLS:
        return ""
    lines = command.rstrip("\n").split("\n")
    found = next(((index, opener) for index, line in enumerate(lines) if (opener := _HEREDOC_OPENER.search(line))),
                 None)
    if found is None:
        return ""
    index, opener = found
    head = index
    while head and lines[head - 1].endswith("\\"):  # the opener's command, continued from the lines above
        head -= 1
    continued = "".join(line[:-1] for line in lines[head:index])
    segments = _COMMAND_SEPARATOR.split(continued + lines[index][: opener.start()])
    interpreter = _script_interpreter(segments[-1])
    terminator = next((at for at in range(index + 1, len(lines)) if _ends_heredoc(lines[at], opener)), None)
    if not interpreter or terminator is None:
        return ""
    body = terminator - index - 1
    others = len(segments) - 1 + _command_lines(lines[:head]) + _command_lines(lines[terminator + 1 :])
    around = f" + {others} command{'' if others == 1 else 's'}" if others else ""
    return f"{interpreter} script · {body} line{'' if body == 1 else 's'}{around}"


def _args_summary(payload: dict[str, Any]) -> str:
    summary = _call_summary(payload)
    return _GOAL_MARKERS.sub("", summary).strip() if as_text(payload.get("name")) == "delegate_task" else summary


def _handed_out(payload: dict[str, Any]) -> list[Any]:
    """The tasks a `delegate_task` call hands out; [] for any other call and for its control actions."""
    args = payload.get("args")
    if as_text(payload.get("name")) != DELEGATE_TOOL or not isinstance(args, dict):
        return []
    if as_text(args.get("action")) not in ("", "spawn"):
        return []
    tasks = args.get("tasks")
    return tasks if isinstance(tasks, list) else [args]  # the older single-goal shape


def _launched(payload: dict[str, Any]) -> tuple[str, ...]:
    """The titles of the agents a `delegate_task` call hands out, as the agent rows name them (`short_title`); none
    for any other call, for its control actions (list, steer, stop, continue), and where a task has no goal: that
    call keeps the one-line row Hermes' own preview gives it."""
    from .subagents import short_title

    titles = tuple(clean_text(short_title(as_text(task.get("goal")))).strip() if isinstance(task, dict) else ""
                   for task in _handed_out(payload))
    return titles if titles and all(titles) else ()


class RouteLabels:
    """What each agent of a launch runs as, read from the turn's own calls: `(visual-engineering)` beside its title.

    Hermes' agents have no type, and no `delegate_task` frame names one. What OMH knows is the route. A dag node's
    child has the identity or category OMH gave its node, from the last `omh_dag` result that listed it: what the
    node is for, on any backend, also where no model of that category took it. Any other task has the role it names itself (`omh_role`, on OMH's delegation backend), else the identity or the mixture
    category that `omh_delegate_route` last set, which Hermes gives every task of the calls after it until the turn
    ends. Under a model_map backend a route is an `option` a task carries, so only a task that carries it is named
    by it, and an option chosen for two different routes names neither. A route not seen here, one that was
    cleared, and a category that says nothing (`unspecified-*`) leave the title alone.
    """

    def __init__(self) -> None:
        self._route = ""
        self._options: dict[str, str] = {}
        self._nodes: dict[tuple[str, str], str] = {}  # (run, node) to its label, for every dag run seen here

    def clear(self) -> None:
        """A turn's routes end with it; a dag node keeps its own."""
        self._route = ""
        self._options.clear()

    def observe_dag(self, result: object) -> None:
        """Take an `omh_dag` result's nodes."""
        if not isinstance(result, dict) or not isinstance(result.get("nodes"), list):
            return
        run = as_text(result.get("run"))
        self._nodes.update({(run, as_text(node.get("id"))): _route_label(node)
                            for node in result["nodes"] if isinstance(node, dict)})

    def observe(self, result: object) -> None:
        """Take an `omh_delegate_route` result; one that changed no route (an error, `status`) changes nothing."""
        if not isinstance(result, dict):
            return
        status = as_text(result.get("status"))
        label = _route_label(result)
        if status in ROUTE_SET_STATUSES:
            self._route = label
        elif status in ROUTE_CLEARED_STATUSES:
            self._route = ""
        elif status == "option_selected" and as_text(result.get("option")):
            option = as_text(result.get("option"))
            self._options[option] = label if self._options.get(option, label) == label else ""

    def of(self, payload: dict[str, Any]) -> tuple[str, ...]:
        """One label per agent `_launched` names for this call."""
        return tuple(self._label(task) for task in _handed_out(payload) if isinstance(task, dict))

    def _label(self, task: dict[str, Any]) -> str:
        from ..plugin_bundle.omh.delegation_ledger import dag_binding  # the ledger's own marker

        bound = dag_binding(task.get("goal"))
        if bound:  # a node no result listed here still runs on the route set for its call, but never on an option's
            return self._nodes.get((bound["run"], bound["node"]), self._route)
        return _one_word(task.get("omh_role")) or self._options.get(as_text(task.get("option")), "") or self._route


def _one_word(value: object) -> str:
    return clean_text(_first_line(as_text(value))).strip()


def _route_label(result: dict[str, Any]) -> str:
    """A route's identity without its `builtin:` or `custom:`, else its category, but for one that says nothing."""
    identity = _one_word(result.get("identity"))
    if identity:
        return identity.removeprefix("builtin:").removeprefix("custom:")
    category = _one_word(result.get("category"))
    return "" if category.startswith("unspecified-") else category


def _clarify_summary(payload: dict[str, Any]) -> str:
    """A clarify call's row: how many choices it offers (`3 choices`), or how many questions when it asks several,
    since the picker under it shows the question itself; "" when its arguments say neither, and the row then
    reads as any tool's (`_call_summary`)."""
    args = payload.get("args")
    questions = args.get("questions") if isinstance(args, dict) else None
    if not isinstance(questions, list) or not questions or not all(isinstance(q, dict) for q in questions):
        return ""
    if len(questions) > 1:
        return f"{len(questions)} questions"
    choices = questions[0].get("choices")
    count = sum(1 for choice in choices if isinstance(choice, str)) if isinstance(choices, list) else 0
    return f"{count} choice{'' if count == 1 else 's'}" if count else ""


def _call_summary(payload: dict[str, Any]) -> str:
    if as_text(payload.get("name")) == CLARIFY_TOOL:
        asked = _clarify_summary(payload)
        if asked:
            return asked
    context = _first_line(as_text(payload.get("context")))
    if context and as_text(payload.get("name")) in BRIDGE_TOOLS:
        return context.replace(LABEL_SEPARATOR, ": ", 1)  # the transcript's own field separator: `· 1 tool` is a count
    if context:
        return context
    args = payload.get("args")
    if isinstance(args, dict):
        for value in args.values():
            line = _first_line(as_text(value))
            if line:
                return line
    return ""


def _duration(payload: dict[str, Any], row: ToolRow, now: float, waited: float = 0.0) -> float | None:
    """How long the tool ran: Hermes' `duration_s`, else since its start, less the `waited` seconds a question
    it was blocked on waited on the person (both clocks count that wait; `Transcript.waited_within`)."""
    value = payload.get("duration_s")
    if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
        return max(0.0, float(value) - waited)
    if row.started_at is not None:
        return max(0.0, now - row.started_at - waited)
    return None


def _earlier(count: int) -> str:
    """`count` blocks, named for what they are: a prompt, a reply, a tool group, a notice and a turn's done line are
    an entry each, so a reply with its calls and its done line is several, and "messages" would count them wrong."""
    return f"{count} earlier {'entry' if count == 1 else 'entries'}"


# Where a tool's printed text is in its result, in order; a failed tool's error first.
_OUTPUT_KEYS = ("output", "stdout", "content", "text")
_ERROR_KEYS = ("error", "stderr", "user_summary", "output")
# A denied call says so in the person's words first; `error` there is what Hermes told the model.
_DENIED_KEYS = ("user_summary", "error", "output")
DENIED_LINE = "denied"  # a denied call whose result says nothing more
CLARIFY_TOOL = "clarify"  # the Hermes tool a clarify question comes from
# Hermes' clarify `outcome` for a question that went unanswered (beside `submitted`), worded for the row under its ✗.
UNANSWERED_OUTCOMES = {"cancelled": "cancelled", "timed_out": "timed out", "undelivered": "not delivered"}
TOOL_OUTPUT_ROWS = 3  # shown under a tool row; the details view shows up to TOOL_OUTPUT_KEEP
TOOL_OUTPUT_KEEP = 40
# The tools whose result is the text a process printed: a run's summary or its errors come last, so a successful
# call shows its end, as a failed one does (opencode's `collapse-tool-output.ts` collapses shell output to its tail).
PROCESS_OUTPUT_TOOLS = frozenset({"terminal", "execute_code"})


def _shows_tail(name: str, status: str) -> bool:
    """Whether the rows under a tool's name are the last lines it printed: a failed or denied tool's, or a
    successful run of a process-printing tool's (`PROCESS_OUTPUT_TOOLS`); every other tool shows its first."""
    return status in (TOOL_ERROR, TOOL_DENIED) or (status == TOOL_OK and name in PROCESS_OUTPUT_TOOLS)


def _tool_output(result: object, status: str, closed_said: bool = False, name: str = "") -> tuple[tuple[str, ...], int]:
    """(lines, how many more) of what a tool printed: its first lines; for a failed or denied tool, one line, its
    reason's first; for a successful `PROCESS_OUTPUT_TOOLS` call, its last lines.

    A failed tool whose result names no reason, only what it printed (Hermes' terminal tool reports a non-zero
    exit that way: `output` and `exit_code`, `error` None), gives the end of that instead, blank lines left out:
    a test run's summary is its last lines. `_output_rows` shows a failed tool's lines from their end.
    With `closed_said` (an answer under the row says how the question closed) an unanswered clarify gives no
    outcome word (`timed out`); a notice of Hermes' saying why is still its line.
    """
    if isinstance(result, str):
        found = [("text", result)]
    elif isinstance(result, dict):
        keys = _ERROR_KEYS if status == TOOL_ERROR else _DENIED_KEYS if status == TOOL_DENIED else _OUTPUT_KEYS
        found = [(key, as_text(result.get(key))) for key in keys]
        if status == TOOL_DENIED:  # a clarify question's: why its wait ended, else how
            outcome = "" if closed_said else UNANSWERED_OUTCOMES.get(as_text(result.get("outcome")), "")
            found.append(("notice", as_text(result.get("notice")) or outcome))
    else:
        return (), 0
    key, text = next(((key, candidate) for key, candidate in found if candidate.strip()), ("", ""))
    lines = [clean_text(line).rstrip() for line in text.split("\n")]
    while lines and not lines[-1].strip():
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    if status == TOOL_ERROR and key == "output":
        printed = [line for line in lines if line.strip()]
        return tuple(printed[-TOOL_OUTPUT_KEEP:]), max(len(printed) - TOOL_OUTPUT_KEEP, 0)
    if status in (TOOL_ERROR, TOOL_DENIED):
        return tuple(lines[:1]), 0
    if _shows_tail(name, status):
        return tuple(lines[-TOOL_OUTPUT_KEEP:]), max(len(lines) - TOOL_OUTPUT_KEEP, 0)
    return tuple(lines[:TOOL_OUTPUT_KEEP]), max(len(lines) - TOOL_OUTPUT_KEEP, 0)


# The file Hermes' `skill_view` names when it read the skill itself (its repeat-view stub says so too).
SKILL_FILE = "SKILL.md"


def _read_summary(name: str, result: object) -> tuple[str, ...]:
    """One line for what a read or a load returned, shown in place of its first lines; () for any other call.

    `read_file` counts the lines of its `content` (a binary or image read has
    none to count); `skill_view` names the skill, and the file in it when it
    read one; `search_files` gives its `total_count`, with `+` when that is a
    lower bound, as files when it listed only files, and the first line of
    Hermes' `warning` under it when it gave one.
    """
    if not isinstance(result, dict):
        return ()
    if name == "read_file":
        content = result.get("content")
        if not isinstance(content, str) or result.get("is_binary") or result.get("is_image"):
            return ()
        lines = content.split("\n")
        if lines[-1] == "":
            lines.pop()
        return (f"Read {len(lines)} line{'' if len(lines) == 1 else 's'}",)
    if name == "skill_view":
        skill = _first_line(as_text(result.get("name")))
        file = _first_line(as_text(result.get("file")))
        if not skill:
            return ()
        return (f"loaded {file} from skill {skill}" if file and file != SKILL_FILE else f"loaded skill {skill}",)
    if name == "search_files":
        total = result.get("total_count")
        if not isinstance(total, int) or isinstance(total, bool):
            return ()
        files = "files" in result and "matches" not in result and "matches_text" not in result
        noun = ("file" if total == 1 else "files") if files else ("match" if total == 1 else "matches")
        count = f"{total}{'+' if result.get('total_count_is_lower_bound') else ''} {noun}"
        warning = _first_line(as_text(result.get("warning")))
        return (count, warning) if warning else (count,)
    return ()


def _relative(root: str, path: str) -> str:
    """`path` relative to the directory `root` when it lies inside it."""
    root = root.rstrip("/")
    prefix = root + "/" if root else ""  # "/" itself is no prefix: every absolute path stays absolute
    return path[len(prefix):] if prefix and path.startswith(prefix) and len(path) > len(prefix) else path


def _find_row(group: ToolGroup, tool_id: str) -> ToolRow | None:
    for row in group.tools:
        if tool_id and row.tool_id == tool_id:
            return row
    return None


def _drafted_row(group: ToolGroup, name: str) -> ToolRow | None:
    """The first `tool.generating` row for `name` that no `tool.start` has claimed yet, else the first unclaimed
    draft of Hermes' `tool_call` bridge, whose call starts under the name of the tool it reached."""
    drafts = [row for row in group.tools if row.status == TOOL_GENERATING and not row.tool_id]
    named = next((row for row in drafts if row.name == name), None)
    return named or next((row for row in drafts if row.name == TOOL_CALL_BRIDGE), None)


# ── rendering ─────────────────────────────────────────────────────────────


def _text_rows(
    text: str, style: Style, first: Line, rest: Line, width: int, max_rows: int | None = None,
    marked: Theme | None = None,
) -> list[Line]:
    """Plain text (no markdown), each source line wrapped, `first` before the very first row; with `marked`, the
    theme a Hermes template's marks are drawn in (`_marked_spans`).

    Each source line wraps on its own, so with `max_rows` only the last lines
    that cover that many rows are wrapped; the rows end as all of them would.
    """
    wrapped: list[list[Line]] = []  # each source line's rows, the last line first
    count = 0
    lines = _without_trailing_blanks(_source_lines(text))
    for index in range(len(lines) - 1, -1, -1):
        if max_rows is not None and count >= max_rows:
            break
        source = lines[index]
        if _is_blank(source):
            rows: list[Line] = [()]  # never the first row: leading blank lines were dropped
        else:
            above = clean_text(lines[index - 1]) if index else ""
            spans = _marked_spans(clean_text(source), style, marked, above) if marked else (Span(clean_text(source),
                                                                                                  style),)
            rows = wrap_prefixed(spans, first if index == 0 else rest, rest, width)
        wrapped.append(rows)
        count += len(rows)
    return [row for rows in reversed(wrapped) for row in rows]


def _marked_spans(text: str, style: Style, theme: Theme, above: str = "") -> list[Span]:
    """A line of a Hermes reply on `App`'s allow list, under the line `above`: when it has the shape of one of
    TITLE_MARKS, the value its template marks is drawn bold or in the code colour, as written; any other line
    is drawn as written."""
    for opening, closing, code, under in TITLE_MARKS:
        if text.startswith(opening) and text.endswith(closing) and len(text) >= len(opening) + len(closing) and (
            above.startswith(under)
        ):
            value = text[len(opening) : len(text) - len(closing)]
            marked = theme.code if code else replace(style, bold=True)
            words = opening.rstrip("*`")
            return [span for span in (Span(words, style), Span(value, marked)) if span.text]
    return [Span(text, style)] if text else []


def _user_rows(
    block: UserBlock, width: int, theme: Theme, pending: bool = False, kitty_previews: bool = True,
) -> list[Line]:
    """Your prompt on a dim rail, behind a dim `❯`, in the muted colour (dim while it is a steer the turn has not
    taken in, `pending`); a `/name` that resolved to a command or skill bold in its colour (`slash_spans`);
    under it `  ⎿  [Image #1]` for each image it went with, and under that
    label the image's preview rows when it has one (a kitty one only with `kitty_previews`: its placeholders show
    the image only on the screen it was sent to, the main one). Every row, a wrapped or blank one too, runs on
    `theme.prompt_band` to the right edge, its words measured against the band (`on_band`); a preview cell keeps
    its own background (a half-block's lower colour) and takes the band only where it has none."""
    band = theme.prompt_band
    theme = on_band(theme, band) if band.bg is not None else theme
    inner = max(width - len(RAIL), 1)
    first, rest = (Span(USER_MARK, theme.dim),), (Span(" " * len(USER_MARK)),)
    rows: list[Line] = []
    for index, source in enumerate(_display_lines(block.text)):
        if _is_blank(source):
            rows.append(())
            continue
        spans = slash_spans(clean_text(source), block.known, theme.dim if pending else theme.muted, theme.slash)
        rows.extend(wrap_prefixed(spans, first if index == 0 else rest, rest, inner))
    previewed: set[int] = set()
    for index, label in enumerate(block.images):
        rows.append((*_output_leads(theme)[0], Span(label, theme.muted)))
        preview = block.previews[index] if index < len(block.previews) else None
        if preview is not None and (
            (kitty_previews and not (pending and preview.mode == MODE_DIRECT))
            or preview.mode not in (MODE_KITTY, MODE_DIRECT)
        ):
            indent = _output_leads(theme)[1]
            previewed.update(range(len(rows), len(rows) + len(preview.lines)))
            rows.extend((*indent, *line) for line in preview.lines)
    rows = [_within((*_rail(theme.dim, faint=True), *row), width) for row in rows]
    if band.bg is None:
        return rows
    return [_preview_banded(row, band) if index in previewed else _banded([row], band)[0] for index, row in enumerate(rows)]


def queued_prompt_rows(
    text: str, width: int, theme: Theme, images: tuple[str, ...] = (), previews: tuple[Preview | None, ...] = (),
) -> list[Line]:
    """A prompt waiting for the running turn, drawn where a sent prompt is, in the chat: on the prompt band, dim, with
    its images' labels and previews under it, as Claude Code draws a queued message."""
    return _user_rows(UserBlock(text, images=images, previews=previews), width, theme, pending=True)


def _awaits_answer(block: Block) -> bool:
    """A held block that is not finished yet: a steer Hermes has not answered, or one into the main turn that the
    turn has not read; a command still printing."""
    if isinstance(block, CommandBlock):
        return not block.done
    return isinstance(block, SteerBlock) and (
        block.state == STEER_SENT or (block.state == STEER_QUEUED and not block.agent)
    )


def _steer_rows(block: SteerBlock, width: int, theme: Theme) -> list[Line]:
    """A steer as the prompt it is (`_user_rows`), dim until the turn takes it in; or the refusal, in amber.

    A subagent's steer names it before the text, `<agent>: <text>`.
    """
    text = f"{block.agent}: {block.text}" if block.agent else block.text
    if block.state == STEER_REFUSED:
        return [truncate_line((Span(f"{STEER_REFUSED_MARK}{block.outcome} · {_first_line(text)}", theme.warn),), width)]
    pending = block.state == STEER_SENT or (block.state == STEER_QUEUED and not block.agent)
    return _user_rows(UserBlock(text, images=block.images, previews=block.previews), width, theme, pending)


def _notice_style(level: str, theme: Theme) -> tuple[str, Style]:
    if level == NOTICE_OK:
        return "✓ ", theme.ok
    if level == NOTICE_ERROR:
        return "✗ ", theme.error
    if level == NOTICE_WARN:
        return "⚠ ", theme.warn
    return "· ", theme.muted


def _banded(rows: list[Line], band: Style) -> list[Line]:
    """`rows` on `band`: every span on its background and an erase to the right edge, so a copy has no trailing spaces."""
    return [(*(Span(span.text, replace(span.style, bg=band.bg, depth=band.depth)) for span in row), fill(band)) for row in rows]


def _preview_banded(row: Line, band: Style) -> Line:
    """A preview row on `band`: a cell that has a background of its own keeps it, the rest take the band's."""
    return (
        *(span if span.style.bg is not None else Span(span.text, replace(span.style, bg=band.bg, depth=band.depth)) for span in row),
        fill(band),
    )


def _outcome_band(level: str, theme: Theme) -> Style | None:
    """The band behind a row of `level`: green for what the person allowed, red for an error; None for the rest,
    or when the theme paints no band (no background was reported)."""
    band = {NOTICE_OK: theme.ok_band, NOTICE_ERROR: theme.error_band, OUTPUT_FAILED: theme.error_band}.get(level)
    return band if band is not None and band.bg is not None else None


def _catch_mark(mark: str, theme: Theme) -> tuple[Span, ...]:
    """A catch row's mark and the space after it: each cell in turn through `theme.catch_mark` (the logo's colours),
    or all in `brand` for a theme that carries none."""
    steps = theme.catch_mark or (theme.brand,)
    return tuple(Span(cell, steps[min(index, len(steps) - 1)]) for index, cell in enumerate(f"{mark} "))


def _catch_words(theme: Theme) -> Style:
    """What a catch row says: the launch look's label colour, or `muted` for a theme that carries none."""
    return theme.catch_words if theme.catch_mark else theme.muted


def _image_rows(block: ImageBlock, width: int, theme: Theme, kitty_previews: bool = True) -> list[Line]:
    lead, indent = _output_leads(theme)
    rows = [_within((*lead, Span(block.caption, theme.muted)), width)]
    if kitty_previews or block.preview.mode == MODE_UNICODE:
        rows.extend((*indent, *line) for line in block.preview.lines)
    return rows


def _notice_rows(block: NoticeBlock, width: int, theme: Theme) -> list[Line]:
    if block.one_line:
        if block.mark:
            words = Span(" ".join(block.text.split()), _catch_words(theme))
            return [truncate_line((*_catch_mark(block.mark, theme), words), width)]
        return [truncate_line((Span(" ".join(block.text.split()), theme.faint),), width)]
    band = _outcome_band(block.level, theme)
    roles = on_band(theme, band) if band is not None else theme
    mark, style = _notice_style(block.level, roles)
    rows = _text_rows(block.text, style, (Span(mark, style),), (Span(" " * len(mark)),), width)
    return _banded(rows, band) if band is not None else rows


# Hermes' background review summary (`review.summary`): "💾 Self-improvement review: Skill 'x' created · Skill 'x'
# written (references/a.md) · Memory updated", in Hermes' English wording (`locales/en.yaml` display.review).
REVIEW_PREFIX = "💾"
REVIEW_LABEL = "Self-improvement review"  # Hermes' English label (`display.review.summary_callback`)
REVIEW_SKILL_RESULT = re.compile(r"Skill '(?P<name>[^']+)' (?P<verb>\w+)(?: \((?P<path>[^)]*)\))?$")
REVIEW_FILE_VERBS = {"written": "wrote", "removed": "removed"}


def review_line(text: str) -> str:
    """A background review summary as one row: what each skill went through, its name once, then the rest as Hermes
    worded it, `💾 skill x · created · wrote references/a.md · patched · Memory updated`. Hermes' English label
    (`REVIEW_LABEL`) is left out and parts that are only separators are dropped; text in another shape (another
    language) is otherwise kept as Hermes sent it."""
    body = text.strip().removeprefix(REVIEW_PREFIX).strip()
    head, colon, rest = body.partition(": ")
    said_by_hermes = colon and head.strip() == REVIEW_LABEL  # any other text before a colon is part of what it says
    parts = [part.strip() for part in (rest if said_by_hermes else body).split(" · ") if part.strip(" ·")]
    skills: dict[str, list[str]] = {}
    said: list[str] = []
    for part in parts:
        match = REVIEW_SKILL_RESULT.match(part)
        if match is None:
            said.append(part)
            continue
        verb, path = match["verb"], match["path"]
        done = f"{REVIEW_FILE_VERBS.get(verb, verb)} {path}" if path else verb
        if match["name"] not in skills:
            skills[match["name"]] = []
            said.append(match["name"])  # where the skill's words go, in the order Hermes said them
        if done not in skills[match["name"]]:
            skills[match["name"]].append(done)
    words = [f"skill {part} · {' · '.join(skills[part])}" if part in skills else part for part in said]
    return f"{REVIEW_PREFIX} {' · '.join(dict.fromkeys(words))}" if words else ""  # "" when it says nothing


TURN_DONE_MARK = "✻ "
# After a turn's wall-clock time, the part of it a question waited on the person, when that is a second or more.
TURN_WAITED = " ({elapsed} waiting on you)"
TURN_CLOCK_FORMAT = "%H:%M"  # the minute, as Hermes' own `display.timestamps` labels say it
TURN_CLOCK_ARROW = "→"


def turn_clock(started: float, ended: float, local: Callable[[float], time.struct_time] = time.localtime) -> str:
    """`10:42→10:44`: the local wall-clock minutes a turn started and ended at (epoch seconds); one minute alone,
    `10:42`, when both fall in it. A turn that runs past midnight reads `23:59→00:01`: the day is not said."""
    start, end = (time.strftime(TURN_CLOCK_FORMAT, local(at)) for at in (started, ended))
    return start if start == end else f"{start}{TURN_CLOCK_ARROW}{end}"


def _summary_rows(block: TurnSummaryBlock, width: int, theme: Theme) -> list[Line]:
    """`  ✻ 34s · 3 tools · ↓1.2k`: the turn's facts in one dim line under the reply's words (no tool count for none).

    The time is the turn's wall clock, with the wait on the person beside it
    (`✻ 30s (27s waiting on you)`) when that is a second or more, and the
    clock times it ran between after it (`✻ 1m 20s · 10:42→10:44 · 3 tools`)
    when the block carries them. A line too narrow for all of it drops whole
    facts, the tokens first, then the tools, then the clock times, then the
    wait; the time stays, and is cut at the edge only where it does not fit
    alone.
    """
    elapsed = elapsed_text(block.seconds)
    waited = TURN_WAITED.format(elapsed=elapsed_text(block.waited)) if int(block.waited) >= 1 else ""
    tools = f"{block.tools} tool{'' if block.tools == 1 else 's'}" if block.tools else ""
    written = f"↓{compact_count(block.output_tokens)}" if block.output_tokens else ""
    lead: Line = (Span(ASSISTANT_INDENT), Span(TURN_DONE_MARK, theme.dim))
    done: Line = ()
    took, clock = elapsed + waited, block.clock
    for facts in ((took, clock, tools, written), (took, clock, tools), (took, clock), (took,), (elapsed,)):
        done = (*lead, Span(" · ".join(fact for fact in facts if fact), theme.muted))
        if line_width(done) <= width:
            break
    return [truncate_line(done, width)]


_OUTPUT_GLYPHS = {NOTICE_WARN: "⚠ ", NOTICE_ERROR: "✗ "}


def _output_leads(theme: Theme) -> tuple[Line, Line]:
    """What goes before the first row of a call's or a command's output (`  ⎿  `), and before every later one."""
    return (Span(OUTPUT_INDENT), Span(OUTPUT_MARK, theme.dim)), (Span(OUTPUT_INDENT + " " * len(OUTPUT_MARK)),)


def _command_rows(block: CommandBlock, width: int, theme: Theme, expanded: bool) -> list[Line]:
    """`❯ /name arg` on the prompt's dim rail (a bare `❯` on the left edge is only ever the composer), then each part
    of its output under `⎿` in its level's colour (and glyph), cut unless `expanded`."""
    full, width = width, max(width - len(RAIL), 1)
    rows = wrap_prefixed((Span(block.command, theme.hint),), (Span(COMMAND_MARK, theme.dim),), (Span("  "),), width)
    rest = _output_leads(theme)[1]
    output: list[Line] = []
    for text, level in block.parts:
        band = _outcome_band(level, theme)
        roles = on_band(theme, band) if band is not None else theme
        style = {NOTICE_WARN: roles.warn, NOTICE_ERROR: roles.error, OUTPUT_FAILED: roles.error}.get(level, roles.text)
        lead = rest if output else _output_leads(roles)[0]
        part = _text_rows(_OUTPUT_GLYPHS.get(level, "") + text, style, lead, rest, width,
                          marked=roles if level == OUTPUT_MARKED else None)
        output.extend(_banded(part, band) if band is not None else part)
    if not expanded and not block.whole and len(output) > OUTPUT_PREVIEW_ROWS:
        hidden = len(output) - OUTPUT_PREVIEW_ROWS
        more = OUTPUT_MORE.format(count=hidden, noun="row" if hidden == 1 else "rows")  # rows at this width
        output = [*output[:OUTPUT_PREVIEW_ROWS], truncate_line((*rest, Span(more, theme.muted)), width)]
    return [_within((*_rail(theme.dim, faint=True), *row), full) for row in rows + output]


def _marked(rows: list[Line], opens_block: bool, theme: Theme, width: int, model: str | None = "",
            agent_name: str = AGENT_NAME) -> list[Line]:
    """Assistant rows with no rail (owner, 2026-11-15: a reply reads apart from the prompts and tool calls that hang
    on rails better without one of its own): every row at the reply's indent, a blank row left blank; none wider than
    `width`. A block opens with who wrote it: the header `⚚ Hermes · <model>` at the left edge (bold in the skin's
    accent, the model muted, its last path segment), the name over the text's column with the mark hanging left of
    it; or with ASSISTANT_HEADER False a `⚚ ` on its first row."""
    rest: Line = (Span(ASSISTANT_INDENT, GUTTER),)
    name = replace(theme.brand, bold=True)
    first, head = rest, []
    if opens_block and ASSISTANT_HEADER and rows:
        said = (Span(f" · {model.rsplit('/', 1)[-1]}", theme.muted),) if model else ()
        head = [_within((Span(f"{AGENT_MARK} {agent_name}", name), *said), width)]
    elif opens_block:
        first = (Span(f"{AGENT_MARK} ", name),)
    return head + [_within((*(first if opens_block and index == 0 else rest), *row), width) if row else ()
                   for index, row in enumerate(rows)]


def _reply_width(width: int) -> int:
    """The cells left for reply text beside its margin."""
    return max(1, width - len(ASSISTANT_INDENT))


def _omher_media_rows(paths: tuple[str, ...], width: int, theme: Theme, has_lead: bool) -> list[Line]:
    out: list[Line] = []
    gutter = replace(theme.muted, gutter=True)
    media_cols = max(8, min(OMHER_MEDIA_COLS, _reply_width(width)))
    for path in paths[:OMHER_MEDIA_MAX_PER_REPLY]:
        osc = encode_omher_media(path, cols=media_cols, rows=OMHER_MEDIA_ROWS, col=len(ASSISTANT_INDENT))
        if not osc:
            continue
        if has_lead or out:
            out.append(())
        out.append((media_mark(osc),))
        out.extend(() for _ in range(OMHER_MEDIA_ROWS - 1))
        out.append(_within((Span(ASSISTANT_INDENT, gutter), Span(path, theme.muted)), width))
    return out


def _assistant_rows(block: AssistantBlock, width: int, theme: Theme, kitty_previews: bool = True) -> list[Line]:
    if not block.done and may_become_interrupt_sentinel(block.text):
        return []  # it may yet be Hermes' cancellation sentinel, never painted as prose
    media_paths: tuple[str, ...] = ()
    text = block.text
    if block.done and block.omher_media and kitty_previews:
        cleaned, found = split_media_lines(block.text, limit=OMHER_MEDIA_MAX_PER_REPLY)
        if found:
            text, media_paths = cleaned, found
    rows = render_lines(_display_lines(text), MarkdownState(), _reply_width(width), theme)[0] if text or not media_paths else []
    out = _marked(rows, True, theme, width, block.model, block.agent_name) if rows else []
    if media_paths:
        out.extend(_omher_media_rows(media_paths, width, theme, has_lead=bool(out)))
    return out


def _tail_rows(block: Block, width: int, theme: Theme) -> list[Line]:
    """`block_rows` as a full redraw measures it: a finished reply's rows are kept on it (`AssistantBlock.kept`) and
    taken again while its text, model, omher_media, width and theme are the ones they were drawn from."""
    if not (isinstance(block, AssistantBlock) and block.done):
        return block_rows(block, width, theme)
    kept = block.kept
    if kept is not None and kept[0] == block.text and kept[1] == block.model and kept[2] == block.omher_media and kept[3] == width and kept[4] is theme:
        return list(kept[5])
    rows = block_rows(block, width, theme)
    block.kept = (block.text, block.model, block.omher_media, width, theme, tuple(rows))
    return rows


def _agent_done_rows(block: AgentDoneBlock, width: int, theme: Theme) -> list[Line]:
    """`● <name> finished  2m 14s · ↓1.2k`, then its `title` on one muted row when it has one (a dag node's label
    under the node's id, cut with `…`), then what it said in up to `AGENT_SAID_ROWS` muted rows under the name.

    The mark is green only for a completed agent (red for a failure, muted
    `▪` interrupted and `○` cancelled), and the word after the bold name says
    which, so colour is never the only signal. A `handle` is `@<name>` in the
    hue its node's place in its run picks (`node_index`; its name's hash
    without one, `agent_style`), whatever the outcome: the colour names the
    agent, not how it ended. A `role` goes before it, plain, as Claude Code's
    `Teammate`. A row too narrow drops the facts from the last, then cuts
    the name (a handle before the role); the word stays. What it said is
    drawn as the reply would be (`render_lines`: no `**`, `#` or backticks
    left), all in one muted tone, and the last row shown ends in `…` where
    more was said.
    """
    mark_style = {AGENT_FINISHED: theme.ok, AGENT_FAILED: theme.error}.get(block.outcome, theme.muted)
    word_style = {AGENT_FINISHED: theme.text, AGENT_FAILED: theme.error}.get(block.outcome, theme.muted)
    plain = theme.text if block.outcome in (AGENT_FINISHED, AGENT_FAILED) else theme.muted
    if block.handle:
        name_style = agent_style(block.name, theme, block.node_index)
    else:
        name_style = replace(plain, bold=True)
    shown = f"@{block.name}" if block.handle else block.name
    mark = f"{AGENT_DONE_MARKS.get(block.outcome, AGENT_DONE_MARKS[AGENT_CANCELLED])} "
    lead: Line = (Span(f"{block.role} ", plain),) if block.role else ()
    word = f" {block.outcome}"
    fixed = cell_width(mark) + line_width(lead) + cell_width(word)
    facts = ""
    for count in range(len(block.facts), -1, -1):
        facts = AGENT_FACT_SEPARATOR.join(block.facts[:count])
        if fixed + cell_width(shown) + (cell_width(COLUMN_GAP + facts) if facts else 0) <= width:
            break
    tail: Line = (Span(COLUMN_GAP + facts, theme.faint),) if facts else ()
    name = truncate(shown, max(width - fixed - line_width(tail), 1))
    rows = [truncate_line((Span(mark, mark_style), *lead, Span(name, name_style), Span(word, word_style), *tail),
                          width)]
    room = width - len(AGENT_SAID_INDENT)
    if room < 1:
        return rows
    if block.title:
        rows.append((Span(AGENT_SAID_INDENT), Span(truncate(block.title, room), theme.muted)))
    if not block.said:
        return rows
    said = render_lines(block.said[:AGENT_SAID_LINES], MarkdownState(), room, theme)[0]
    said = [row for row in said if row]
    more = len(said) > AGENT_SAID_ROWS or len(block.said) > AGENT_SAID_LINES
    # Cut to the room too: a wide character wrapped into fewer cells than it takes (a 1-cell room) still fits.
    said = [truncate_line(tuple(Span(span.text, theme.muted) for span in row), room) for row in said[:AGENT_SAID_ROWS]]
    if more and said:
        said[-1] = (*truncate_line(said[-1], room - 1, ellipsis=""), Span(AGENT_SAID_CUT, theme.muted))
    return rows + [(Span(AGENT_SAID_INDENT), *row) for row in said]


def _held_more_row(folded: list[AgentDoneBlock], width: int, theme: Theme, more: bool = True) -> Line:
    """The one muted row held briefings fold into, counted by outcome: `● 9 more finished · 1 failed` above the ones
    drawn whole, `● 2 finished · 1 failed` when none is (`more` False)."""
    counts = {outcome: sum(1 for block in folded if block.outcome == outcome) for outcome in AGENT_DONE_MARKS}
    parts = [(count, outcome) for outcome, count in counts.items() if count]
    said = [AGENT_HELD_MORE.format(count=count, outcome=outcome) if index == 0 and more else f"{count} {outcome}"
            for index, (count, outcome) in enumerate(parts)]
    return truncate_line((Span(f"{AGENT_DONE_MARKS[AGENT_FINISHED]} {AGENT_FACT_SEPARATOR.join(said)}", theme.muted),),
                         width)


def _seconds(value: float) -> str:
    return f"{value:.1f}s"


def _thinking_rows(
    block: ThinkingBlock, width: int, theme: Theme, expanded: bool, max_rows: int | None = None
) -> list[Line]:
    mark = EXPANDED_MARK if expanded else COLLAPSED_MARK
    if block.label:
        head: Line = (Span(f"{mark} {block.label}", theme.thinking),)
    elif block.done:
        header = f"{mark} thought"
        if block.started_at is not None and block.ended_at is not None:
            header += f" for {_seconds(max(0.0, block.ended_at - block.started_at))}"
        head = (Span(header, theme.thinking),)
    elif expanded:
        head = (Span(f"{mark} thinking…", theme.thinking),)
    else:
        head = (Span(f"{mark} thinking… ", theme.thinking), Span(_last_line(block.text), theme.muted))
    rows = [truncate_line(head, width)]
    if expanded:
        indent: Line = (Span(DETAIL_INDENT),)
        rows.extend(_text_rows(block.text, theme.thinking, indent, indent, width, max_rows))
    return rows


def _pulse_dim(tool: ToolRow, now: float | None) -> bool:
    """Whether a running tool's mark is in its dim half at `now`; never without a clock (scrollback, reduced motion)."""
    if now is None or tool.started_at is None:
        return False
    return int(max(0.0, now - tool.started_at) / PULSE_SECONDS) % 2 == 1


def _glint_band(tool: ToolRow, now: float | None) -> float | None:
    """How far the band sweeping a recall's output rows has gone at `now`, from 0 as the call completes to 1
    `RECALL_GLINT_SECONDS` later. None with no clock, for any other call, and once the sweep is over."""
    if now is None or tool.recalled_at is None:
        return None
    elapsed = now - tool.recalled_at
    return elapsed / RECALL_GLINT_SECONDS if 0 <= elapsed < RECALL_GLINT_SECONDS else None


def _glinted(text: str, style: Style, band: int, theme: Theme) -> list[Span]:
    """`text` in `style`, but its cells under the band (`RECALL_GLINT_CELLS` from `band`) in the aura's steps across
    the band, not bold: the words stay the words."""
    spans: list[Span] = []
    at = 0
    for cluster in clusters(text):  # a glyph is one style: an SGR inside a ZWJ family or after its base breaks it
        offset = at - band
        painted = style
        if 0 <= offset < RECALL_GLINT_CELLS and theme.aura:
            painted = replace(theme.aura[offset * (len(theme.aura) - 1) // (RECALL_GLINT_CELLS - 1)], bold=False)
        if spans and spans[-1].style == painted:
            spans[-1] = Span(spans[-1].text + cluster, painted)
        else:
            spans.append(Span(cluster, painted))
        at += cluster_width(cluster)
    return spans


def rail_cell(style: Style, faint: bool = False) -> Span:
    """A rail's cell: the thin bar `┃` in `style`'s colour (owner, 2026-10-30: the painted full cell of #2371 read too
    heavy; the README's `┃` is the look wanted). A terminal's own selection copies the bar; the pager's copy leaves
    the gutter out. Without colour a `faint` one (your prompt's, which its `❯` marks anyway) is the light `│`, so a
    tool call's bar still differs from it."""
    bar = RAIL_LIGHT if faint and style.depth == NO_COLOR else RAIL[0]
    return Span(bar, Style(fg=style.fg, depth=style.depth, gutter=True))


def _rail(style: Style, faint: bool = False) -> Line:
    """The rail's cells: the bar (`rail_cell`) and the space before the text."""
    return (rail_cell(style, faint), Span(RAIL[1:], GUTTER))


def _within(row: Line, width: int) -> Line:
    """`row` as it is, or cut to `width` on a terminal too narrow for the rail and what hangs on it."""
    if line_width(row) <= width:
        return row
    media = media_of(row)
    trimmed = truncate_line(row, width)
    return (*trimmed, media_mark(media)) if media is not None else trimmed


def _state_style(status: str, theme: Theme, dim: bool = False) -> Style:
    """A call's state as a colour: its mark's (its rail is `_rail_style`'s)."""
    if status == TOOL_OK:
        return theme.ok
    if status in (TOOL_ERROR, TOOL_DENIED):
        return theme.error  # the line under a denial says it was denied
    if status == TOOL_RUNNING:
        return theme.dim if dim else theme.running
    return theme.dim


def _rail_style(status: str, theme: Theme) -> Style:
    """A call's rail: red when it failed or was denied, as its band is, else the launch look's accent."""
    return theme.error if status in (TOOL_ERROR, TOOL_DENIED) else theme.accent


def _tool_mark(status: str, theme: Theme, dim: bool = False) -> Span:
    return Span(TOOL_MARKS.get(status, TOOL_MARKS[TOOL_GENERATING]), _state_style(status, theme, dim))


def _is_path(text: str) -> bool:
    """A single path argument (`/abs/x.py`, `~/x`, `./x`): its end names the file, so it is cut from the left."""
    return " " not in text and text.startswith(("/", "~/", "./", "../"))


def _tool_row(tool: ToolRow, width: int, theme: Theme, now: float | None = None, expanded: bool = False) -> Line:
    """One line per call: `● name(args summary)` and its duration; the mark pulses while it runs, given `now`, and
    the summary is cut first (a path from the left). An interpreter's heredoc script reads as its `script` summary,
    and as the command itself when `expanded`."""
    mark = _tool_mark(tool.status, theme, tool.status == TOOL_RUNNING and _pulse_dim(tool, now))
    head: Line = (mark, Span(" "), Span(tool.name, kind_style(tool.name, theme)))
    tail: Line = ()
    if tool.duration_s is not None:
        tail = (Span(COLUMN_GAP + _seconds(tool.duration_s), theme.faint),)
    room = width - line_width(head) - line_width(tail) - len("()")
    args: Line = ()
    shown = tool.script if tool.script and not expanded else tool.args_summary
    if shown and room > 1:
        cut = truncate_left if _is_path(shown) else truncate
        args = (Span(f"({cut(shown, room)})", theme.muted),)
    return truncate_line((*head, *args, *tail), width)


def _launch_name(title: str, kind: str, room: int, theme: Theme) -> Line:
    """`Audit the site (visual-engineering)`: a long title is cut before its label is, and a row too narrow for both
    keeps the title."""
    label = f" ({kind})" if kind else ""
    left = room - cell_width(label)
    if not label or left < min(cell_width(title), LAUNCH_TITLE_CELLS):
        return (Span(title, theme.user),)
    return (Span(truncate(title, left), theme.user), Span(label, theme.muted))


def _launch_rows(tool: ToolRow, width: int, theme: Theme, now: float | None, expanded: bool) -> list[Line]:
    """`● 5 agents launched  (↓ to manage)  0.7s`, then one branch per agent. Its rows stand at their full height
    from the first frame and type themselves in one after another while the call is live (`motion.entering`)."""
    count = len(tool.lanes)
    running = tool.status == TOOL_RUNNING
    noun = f" agent{'' if count == 1 else 's'} "
    word = "launching…" if running else "launched"
    mark = _tool_mark(tool.status, theme, running and _pulse_dim(tool, now))
    took: Line = (Span(COLUMN_GAP + _seconds(tool.duration_s), theme.faint),) if tool.duration_s is not None else ()
    hint: Line = () if running else (Span(LAUNCH_HINT, theme.hint),)
    count_style = replace(kind_style(tool.name, theme), bold=True)
    head: Line = (mark, Span(" "), Span(str(count), count_style), Span(noun + word, theme.text))
    if line_width((*head, *hint, *took)) > width:
        hint = ()
    rows = [truncate_line((*head, *hint, *took), width)]
    shown = tool.lanes if expanded or count <= LAUNCH_ROWS else tool.lanes[: LAUNCH_ROWS - 1]
    room = width - cell_width(OUTPUT_INDENT + LAUNCH_BRANCH)
    kinds = tool.lane_kinds if len(tool.lane_kinds) == count else ("",) * count
    names = [_launch_name(title, kind, room, theme) for title, kind in zip(shown, kinds)]
    if len(shown) < count:
        names.append((Span(f"+{count - len(shown)} more", theme.muted),))
    for index, name in enumerate(names):
        branch = LAUNCH_LAST if index == len(names) - 1 else LAUNCH_BRANCH
        row = truncate_line((Span(OUTPUT_INDENT + branch, theme.dim), *name), width)
        begins = tool.started_at + index * ENTER_STAGGER if tool.started_at is not None and not tool.arrived else None
        rows.append(entering(row, entered(begins, now), theme.accent, keep=1))
    return rows


def _output_rows(
    tool: ToolRow, width: int, theme: Theme, expanded: bool, now: float | None = None,
    leads: tuple[Line, Line] | None = None,
) -> list[Line]:
    """The tool's printed lines under its name, each cut to the width: three of them, or all kept with `expanded`.

    A failed tool's, and a successful shell run's, are its last ones, with the count of the rest above them
    (`_tool_output`). A denied call whose result gave no reason says
    `denied`, so a denial reads apart from a failure without colour, unless
    an answer under its row already says so (`ToolRow.answer_refused`).
    Given `now` (the live region, where the aura moves), a recall's rows
    carry the band that sweeps them once (`_glint_band`).
    """
    output = tool.output or ((DENIED_LINE,) if tool.status == TOOL_DENIED and not tool.answer_refused() else ())
    if not output:
        return []
    tail = _shows_tail(tool.name, tool.status)
    shown = output if expanded else output[-TOOL_OUTPUT_ROWS:] if tail else output[:TOOL_OUTPUT_ROWS]
    hidden = len(output) - len(shown) + tool.output_more
    first, rest = leads or _output_leads(theme)  # a failure's lines too: its mark and its rail say it failed
    texts = [Span(line, theme.faint) for line in shown]
    more = [Span(f"… +{hidden} line{'' if hidden == 1 else 's'}{SHOWS_ALL}", theme.faint)] if hidden else []
    ordered = [*more, *texts] if tail else [*texts, *more]
    swept = _glint_band(tool, now)
    band = None
    if swept is not None:  # it enters at the left of the words and leaves past the end of the longest
        extent = min(width - line_width(first), max(line_width((span,)) for span in ordered))
        band = int(swept * (extent + RECALL_GLINT_CELLS)) - RECALL_GLINT_CELLS
    return [truncate_line((*(rest if index else first),
                           *(_glinted(span.text, span.style, band, theme) if band is not None else (span,))), width)
            for index, span in enumerate(ordered)]


def _answer_rows(text: str, level: str, width: int, theme: Theme, marked: bool = True) -> list[Line]:
    """`  ⎿  ✓ allowed once · <command>`: what the person answered, under the call that asked, on its outcome's band;
    with no mark when not `marked` (the call's own row already says it failed: one `✗` per denial, round 2)."""
    band = _outcome_band(level, theme)
    roles = on_band(theme, band) if band is not None else theme
    mark, style = _notice_style(level, roles)
    mark = mark if marked else ""
    first, rest = _output_leads(roles)
    rows = _text_rows(text, style, (*first, Span(mark, style)), (*rest, Span(" " * len(mark))), width)
    return _banded(rows, band) if band is not None else rows


DELEGATE_TOOL = "delegate_task"
ROUTE_TOOL = "omh_delegate_route"
DAG_TOOL = "omh_dag"
# `omh_delegate_route` results after which the next agents run on its route, and after which they run on none.
ROUTE_SET_STATUSES = frozenset({"routed", "fell_back"})
# The last three left a value in place that is not OMH's, so no category describes it.
ROUTE_CLEARED_STATUSES = frozenset({"exhausted_to_inherit", "cleared", "restored", "chain_foreign_edit",
                                    "foreign_edit", "foreign_config", "unrecorded_value_not_ours"})
LAUNCH_HINT = "  (↓ to manage)"
LAUNCH_ROWS = 10  # the most branches a launch draws; ctrl+o shows all
LAUNCH_TITLE_CELLS = 20  # a title is never cut shorter than this for the label beside it
LAUNCH_BRANCH = "├─ "
LAUNCH_LAST = "└─ "

# The plumbing calls a run of which folds into one row: loading a skill (or a file in one), reading tool details.
UI_TOOL = "omh_ui"  # its panel is drawn from its arguments (`ToolRow.surface`)
PLUMBING_TOOLS = frozenset({"skill_view", "tool_describe"})
SKILL_TOOL = "skill_view"
FOLD_LABEL_SEPARATOR = " → "  # how Hermes labels a skill_view that read a file in a skill: `skill → references/x.md`


# The states of a call that joins a run: it did its work, does it, or is being written. A failed or refused call keeps
# its row and says why, and so does a cut-off one. A draft joins, so calls sent together are one run from their first
# frame: drawn apart until each started, they folded as they ran and left blank rows over the composer.
RUN_STATUSES = frozenset({TOOL_GENERATING, TOOL_OK, TOOL_RECORDED, TOOL_RUNNING})
UNSETTLED = frozenset({TOOL_GENERATING, TOOL_RUNNING})  # a run in either state says no total time yet


def _folds(tool: ToolRow) -> bool:
    """Whether a call joins a run of plumbing calls (`RUN_STATUSES`)."""
    return tool.name in PLUMBING_TOOLS and tool.status in RUN_STATUSES


def _runs_with(tool: ToolRow, before: ToolRow) -> bool:
    """Whether a call joins the run of same-tool calls `before` ends (the owner, 2026-11-20: six `terminal` calls in
    a row took twenty rows): the same tool, not a plumbing one, both in `RUN_STATUSES`, and neither with an
    answer under it, a diff, or recalled records (`_recall_lines`), which keep their own rows. A failed or refused
    call keeps its row and says why."""
    return (tool.name == before.name and not _folds(tool) and not tool.lanes and not before.lanes
            and all(call.status in RUN_STATUSES and not call.answers and not call.inline_diff
                    and call.recalled_at is None and call.surface is None and not call.chart_call for call in (tool, before)))


def _units(tools: list[ToolRow], fold: bool = True) -> list[list[ToolRow]]:
    """The calls as rows: each run of consecutive plumbing calls one unit, and each run of consecutive calls of one
    tool one unit (`_runs_with`), with `fold`; every other call a unit of its own."""
    units: list[list[ToolRow]] = []
    for tool in tools:
        if fold and units and ((_folds(tool) and _folds(units[-1][-1])) or _runs_with(tool, units[-1][-1])):
            units[-1].append(tool)
        else:
            units.append([tool])
    return units


def _drawn_tools(tools: list[ToolRow]) -> list[ToolRow]:
    """The group's calls that have rows: all but a draft of the `tool_call` bridge under another call. It names no
    tool yet, and the start that takes it may join the run above, which would take its rows away again."""
    return [tool for index, tool in enumerate(tools)
            if not index or tool.status != TOOL_GENERATING or tool.name != TOOL_CALL_BRIDGE]


def _follows_output(row: ToolRow, before: list[ToolRow]) -> bool:
    """Whether `row` joins a lone finished call, the last of `before`, whose output is on screen under it."""
    units = _units(_drawn_tools(before))
    return bool(units) and len(units[-1]) == 1 and bool(units[-1][0].output) and _runs_with(row, units[-1][0])


def _unit_status(unit: list[ToolRow]) -> str:
    """A unit's state: a folded run's is running while a member runs, then a draft's while one is still written, else
    its last member's."""
    states = [tool.status for tool in unit]
    return next((state for state in (TOOL_RUNNING, TOOL_GENERATING) if state in states), states[-1])


def _loaded_label(tool: ToolRow) -> str:
    """A skill_view's skill, and the file it read in it: `omh-routing/skill-common-rail.md`."""
    skill, _arrow, file = tool.args_summary.partition(FOLD_LABEL_SEPARATOR)
    return f"{skill}/{file.rsplit('/', 1)[-1]}" if file else skill


def _folded_row(unit: list[ToolRow], width: int, theme: Theme, now: float | None) -> Line:
    """One row for a run of plumbing calls: `● Loaded 4 skills + tool details · a, b, c, d  3.5s`.

    The time is the members' summed, once none is running; the names are
    cut first. What each member printed (`loaded skill …`) is not repeated.
    A draft is in the run but not in its count: it names nothing yet, and
    drafts alone read as one, `◌ skill_view`.
    """
    status = _unit_status(unit)
    running = next((tool for tool in unit if tool.status == TOOL_RUNNING), None)
    mark = _tool_mark(status, theme, running is not None and _pulse_dim(running, now))
    begun = [tool for tool in unit if tool.status != TOOL_GENERATING]
    if not begun:
        return _tool_row(unit[0], width, theme, now)
    skills = [tool for tool in begun if tool.name == SKILL_TOOL]
    words = f"Loaded {len(skills)} skill{'' if len(skills) == 1 else 's'}" if skills else "Read tool details"
    if skills and any(tool.name != SKILL_TOOL for tool in begun):
        words += " + tool details"
    head: Line = (mark, Span(" "), Span(words, kind_style(SKILL_TOOL, theme)))
    durations = [tool.duration_s for tool in unit if tool.duration_s is not None]
    tail: Line = (Span(COLUMN_GAP + _seconds(sum(durations)), theme.faint),) if durations and status not in UNSETTLED else ()
    names = ", ".join(label for label in (_loaded_label(tool) for tool in skills) if label)
    room = width - line_width(head) - line_width(tail) - len(LABEL_SEPARATOR)
    args: Line = (Span(LABEL_SEPARATOR + truncate(names, room), theme.muted),) if names and room > 1 else ()
    return truncate_line((*head, *args, *tail), width)


def _run_rows(unit: list[ToolRow], width: int, theme: Theme, now: float | None, live: bool = False) -> list[Line]:
    """A run of same-tool calls: `● terminal · 6 calls  3.1s`, then each call's command on its own row under `⎿`,
    its time after it, `…` for one the model still writes. What each printed is left out; the details view (ctrl+o)
    unfolds the run with it.

    A `live` run whose first call stood alone with its output keeps the last of those rows under that call, one fewer
    for each call that joins (`ToolRow.after_output`). Folded at once they left a band of blank rows over the
    composer until the reply came (the owner, 2026-12-24).
    """
    status = _unit_status(unit)
    running = next((tool for tool in unit if tool.status == TOOL_RUNNING), None)
    mark = _tool_mark(status, theme, running is not None and _pulse_dim(running, now))
    name = unit[0].name
    durations = [tool.duration_s for tool in unit if tool.duration_s is not None]
    tail: Line = (Span(COLUMN_GAP + _seconds(sum(durations)), theme.faint),) if durations and status not in UNSETTLED else ()
    head: Line = (mark, Span(" "), Span(name, kind_style(name, theme)), Span(f"{LABEL_SEPARATOR}{len(unit)} calls",
                                                                           theme.muted), *tail)
    first, rest = _output_leads(theme)
    rows = [truncate_line(head, width)]
    for index, tool in enumerate(unit):
        lead = rest if index else first
        took: Line = (Span(COLUMN_GAP + _seconds(tool.duration_s), theme.faint),) if tool.duration_s is not None else ()
        draft = tool.status == TOOL_GENERATING
        shown = "…" if draft else tool.script or tool.args_summary or name
        room = width - line_width(lead) - line_width(took)
        cut = truncate_left if _is_path(shown) else truncate
        style = theme.dim if draft or tool.status == TOOL_RUNNING and _pulse_dim(tool, now) else theme.muted
        rows.append(truncate_line((*lead, Span(cut(shown, max(room, 1)), style), *took), width))
    if live and unit[1].after_output:
        under = (*rest, Span("  "))
        kept = _output_rows(unit[0], width, theme, expanded=False, leads=(under, under))
        rows[2:2] = kept[len(unit):]
    return rows


def _tool_rows(
    group: ToolGroup, width: int, theme: Theme, expanded: bool, now: float | None = None, glint: bool = False,
) -> list[Line]:
    """Each call on a rail (`_rail_style`): its own row (what ran, on what), what the person answered it right
    under that, and what it printed under them, `CALL_GAP_ROWS` blank rows between two calls; a run of plumbing calls
    is one row, a call as the others are, unfolded again by `expanded`. A group with no call shows nothing. With
    `glint` (the aura moves) and `now`, a recall's output rows carry the band that sweeps them once."""
    inner = max(width - len(RAIL), 1)
    rows: list[Line] = []
    for unit in _units(_drawn_tools(group.tools), fold=not expanded):
        status = _unit_status(unit)
        if not expanded and _folds(unit[0]):
            own = [_folded_row(unit, inner, theme, now)]
        elif not expanded and len(unit) > 1:
            own = _run_rows(unit, inner, theme, now, live=not group.done)
        else:
            tool = unit[0]
            launched = tool.lanes and tool.status in (TOOL_RUNNING, TOOL_OK)
            own = (_launch_rows(tool, inner, theme, now, expanded) if launched
                   else [_tool_row(tool, inner, theme, now, expanded)])
            said = tool.status in (TOOL_ERROR, TOOL_DENIED)  # its own `✗` says it: the answer under it adds none
            own += [row for text, level in tool.answers
                    for row in _answer_rows(text, level, inner, theme, marked=not (said and level == NOTICE_ERROR))]
            if expanded and tool.summary and tool.summary not in tool.output[:1]:  # a failure's line is said once
                summary_first, summary_rest = _output_leads(theme)
                own.extend(wrap_prefixed((Span(tool.summary, theme.faint),), summary_first, summary_rest, inner))
            if tool.surface is not None:  # live charts have already moved from the tool row into the dock
                own.extend(surface_rows(tool.surface, inner, theme) or ())
            lines = tool.diff_lines(hold=not group.done) if tool.inline_diff else ()
            if lines:  # a diff keeps its own bands
                own.extend(diff_rows(lines, inner, theme, full=expanded, lead=_output_leads(theme)[0]))
            else:
                if not launched or expanded:  # Hermes' receipt (ids, transcript paths) is the model's: ctrl+o has it
                    own.extend(_output_rows(tool, inner, theme, expanded, now if glint else None))
        rail = _rail(_rail_style(status, theme))
        rows.extend([*([()] * CALL_GAP_ROWS if rows else []), *(_within((*rail, *row), width) for row in own)])
    return rows


def block_rows(
    block: Block, width: int, theme: Theme, expanded: bool = False, max_rows: int | None = None,
    now: float | None = None, glint: bool = False, kitty_previews: bool = True,
) -> list[Line]:
    """The rows one block shows at `width`; `expanded` adds thinking text, tool result summaries, whole diffs.
    Without `kitty_previews` (the pager, on the alternate screen) a prompt's kitty image previews are left out.

    `max_rows` lets a block whose rows end the same either way (thinking
    text) render only its last rows; the rows returned may start lower.
    `now` pulses running tools' marks; without it every mark is settled.
    With `glint` too, a recall's output rows carry their one band.
    """
    width = max(1, width)
    if isinstance(block, UserBlock):
        return _user_rows(block, width, theme, kitty_previews=kitty_previews)
    if isinstance(block, NoticeBlock):
        return _notice_rows(block, width, theme)
    if isinstance(block, ImageBlock):
        return _image_rows(block, width, theme, kitty_previews)
    if isinstance(block, CommandBlock):
        return _command_rows(block, width, theme, expanded)
    if isinstance(block, TurnSummaryBlock):
        return _summary_rows(block, width, theme)
    if isinstance(block, SteerBlock):
        return _steer_rows(block, width, theme)
    if isinstance(block, AssistantBlock):
        return _assistant_rows(block, width, theme, kitty_previews=kitty_previews)
    if isinstance(block, ThinkingBlock):
        return _thinking_rows(block, width, theme, expanded, max_rows)
    if isinstance(block, DagBlock):
        return dag_rows(block, width, theme)
    if isinstance(block, AgentDoneBlock):
        return _agent_done_rows(block, width, theme)
    if isinstance(block, ChartSnapshot):
        return block.chart.lines(width, theme, block.count, preview=block.count if expanded else 7)
    return _tool_rows(block, width, theme, expanded, now, glint)


# ── the model ─────────────────────────────────────────────────────────────


_RECOVERY_STATUS_RE = re.compile(
    r"\b(?:retrying(?:\s+automatically)?|temporarily\s+unavailable|auto-recovery|"
    r"reconnecting|auth_unavailable|no\s+auth\s+available|"
    r"no\s+response\s+from\s+provider|no\s+output\s+from\s+provider|"
    r"provider\s+unavailable|rate\s+limit(?:ed)?|overloaded)\b",
    re.IGNORECASE,
)


def is_recovery_status(text: str) -> bool:
    """Whether `text` is a provider retry, backoff, reconnect, or unavailability notice that must stay visible."""
    if not text:
        return False
    stripped = text.lstrip()
    if "OMH — recalled" in stripped or stripped.startswith(("◫ ", "🧠 OMH", "◈ OMH")):
        return False
    return bool(_RECOVERY_STATUS_RE.search(stripped))


class Transcript:
    """Blocks in order, the turn's transient state, and how far the terminal has been handed lines."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, under_output: bool = False, omher_media: bool = False) -> None:
        """`under_output`: its first lines go under lines already printed (another session's), so they open with
        the spacer every block opens with."""
        self.omher_media = omher_media
        self.cwd = ""  # the session's working directory; paths inside it are shown relative to it
        self.model = ""  # the session's model, named on the header of each reply begun under it
        self.agent_name = AGENT_NAME
        self.blocks: list[Block] = []
        self.chart_view: ChartView | None = None
        self.activity = ""  # spinner / wait text from thinking.delta; "" when none
        self.status = ""  # the last status.update text of the running turn; "" when none
        self.moa = ""  # a MoA turn's progress (`MoA: refs 2/3`), added to the working row; "" when none
        self._routes = RouteLabels()  # what the turn's next agents run as; Hermes puts the route back as a turn ends
        self.running = False
        # The app says, before each `message.complete`, whether it did not ask for the stop an `interrupted` status
        # reports (`App.interrupting`): then Hermes stopped the turn, and the notice says so.
        self.hermes_interrupted = False
        # The app says, before each `message.complete`, whether the person's stop was a cut-in (`App.cut_in`, the
        # send-now key on a prompt with images): that prompt goes next, so the stopped turn ends with no notice.
        self.cut_in_stop = False
        # Whether the app sends `continue` for such an end itself, and after how many seconds (0: it does not).
        self.hermes_resuming = 0.0
        self.details_expanded = False
        self._clock = clock
        self._waits: list[tuple[float, float]] = []  # questions' waits on the person that ended: (began, ended)
        self._waiting_since: float | None = None  # when the wait open now began
        self._turn_start = 0
        self._turn_active = False
        self._cursor = 0  # first block not fully taken
        self._cursor_lines = 0  # source lines of blocks[_cursor] already taken (assistant text)
        self._cursor_state = MarkdownState()  # markdown state after those lines
        self.last_taken_blocks: tuple[Block, ...] = ()
        self.painted_block_ids: set[int] = set()
        self.last_completed_assistant: AssistantBlock | None = None
        # The live reply as it streamed, `omh-next` block and all (`_on_message_delta`): its block shows hidden
        # (`visible_reply`), and the turn's end reads the suggestion it holds into `next_suggestion` ("" when none).
        self._streamed_raw = ""
        self.next_suggestion = ""
        self._taken_any = under_output  # whether any line has been taken (a spacer goes above the next block)
        self._left_out = 0  # blocks `retake_tail` left out: the next take opens with LEFT_OUT_NOTICE
        # The rows `retake_tail` measured for the blocks it keeps, from `_cursor` on, so the take after it does not
        # render them again: (version, width, theme, rows per block), good only while nothing has changed since.
        self._measured: tuple[int, int, Theme, list[list[Line]]] | None = None
        self.dropped = 0  # blocks BLOCK_CAP dropped from the front
        # Not on screen (main's while a subagent's session is shown): BLOCK_CAP also drops blocks never taken, which
        # nothing will take now; the full redraw on the way back draws from what remains.
        self.offscreen = False
        # Where the last take's lines hold the first row of the newest prompt in them (not the blank row above it);
        # None when that take held no prompt.
        # Blocks about a live one (a steer, an answer to Hermes, a command's echo), waiting for a block boundary
        # (`add_steer`, `add_command`).
        self._held: list[Block] = []
        self._steered = False  # the person sent a steer of their own since `message.start` (`_settle_reply`)
        # The command whose output is being written: a notice or an output lands under its echo while it is open.
        # `add_command` sets it; the app points it at the command whose handler or call answer is running.
        self.command: CommandBlock | None = None
        # Moves with every change to what `live_lines` draws; its last answer is kept with the version, width,
        # row limit and theme it was for, so a frame that changed nothing (a spinner tick) renders nothing.
        self._version = 0
        self._live_held: tuple[tuple[int, int, int | None, tuple[bool, ...]], Theme, list[Line]] | None = None
        self._growing = GrowingLine()  # the streaming line's rows above a cut, kept from frame to frame
        self._handlers: dict[str, Callable[[dict[str, Any]], None]] = {
            "message.start": self._on_message_start,
            "message.delta": self._on_message_delta,
            "message.interim": self._on_message_interim,
            "message.complete": self._on_message_complete,
            "thinking.delta": self._on_thinking_delta,
            "reasoning.delta": self._on_reasoning_delta,
            "reasoning.available": self._on_reasoning_available,
            "tool.generating": self._on_tool_generating,
            "tool.start": self._on_tool_start,
            "tool.complete": self._on_tool_complete,
            "status.update": self._on_status_update,
            "moa.reference": self._on_moa_reference,
            "moa.progress": self._on_moa_progress,
            "moa.phase": self._on_moa_phase,
        }

    # ── input ──

    def apply(self, event: Event) -> None:
        """Fold one gateway event into the transcript; other event types are not the transcript's."""
        handler = self._handlers.get(event.type)
        if handler is not None:
            handler(event.payload if isinstance(event.payload, dict) else {})
            self._version += 1

    def add_user(
        self, text: str, from_queue: bool = False, known: frozenset[str] = frozenset(), recorded: bool = False,
        images: tuple[str, ...] = (), previews: tuple[Preview | None, ...] = (), waiting: bool = False,
    ) -> UserBlock:
        """Your prompt, as the block it is; `known` names the commands and skills a `/name` in it is drawn for
        (`slash.known_names`); `recorded` for one from the session's history; `images` the labels of the images it
        went with, `previews` what is drawn under each; `waiting` holds it out of scrollback until `stop_waiting`."""
        block = UserBlock(text, from_queue=from_queue, known=known, recorded=recorded, images=images,
                          previews=previews, waiting=waiting)
        self._append(block)
        # A text-only history row cannot displace a preview. Scanning all older
        # blocks for each such row makes restoring a long session quadratic.
        if any(previews):
            self._keep_previews()
        return block

    def replace_user_text(self, block: UserBlock, text: str) -> None:
        """`block`, a prompt drawn in place of one not read yet (a subagent view's goal for its brief), takes the
        real `text`; the next full redraw prints it where it stood."""
        if block.text != text:
            block.text = text
            self._measured = None
            self._live_held = None
            self._version += 1

    def set_user_previews(self, lookup: Callable[[str], Preview | None]) -> None:
        """Every prompt not yet taken takes the preview `lookup` gives for each of its images (by what `images`
        holds for it; one it has already stays where `lookup` gives none); the live region draws them at the next frame. At most
        `PREVIEW_KEEP` prompts keep previews: an older one past them keeps only its labels."""
        for block in [*self.blocks[self._cursor :], *self._held]:
            if not isinstance(block, (UserBlock, SteerBlock)) or not block.images:
                continue
            old = block.previews
            previews = tuple(lookup(label) or (old[index] if index < len(old) else None)
                             for index, label in enumerate(block.images))
            if previews != old:
                block.previews = previews
                self._version += 1
        self._keep_previews()

    def stop_waiting(self, block: UserBlock) -> None:
        """`block` waits no more for its previews: the next take prints it, with what it has, and the blocks after it."""
        if block.waiting:
            block.waiting = False
            self._version += 1

    def _keep_previews(self) -> None:
        """Only the newest `PREVIEW_KEEP` prompts that have previews keep them."""
        kept = 0
        for block in reversed(self.blocks):
            if isinstance(block, UserBlock) and any(block.previews):
                kept += 1
                if kept > PREVIEW_KEEP:
                    block.previews = ()
                    self._version += 1

    def resolve_recorded_prompts(self, known: frozenset[str], width: int, theme: Theme, max_rows: int) -> bool:
        """The history's prompts take `known`, the session's catalog, which answers after they are drawn (`App.startup`
        draws a resumed session's history at once); True when a `/name` resolves otherwise now in one that
        `retake_tail(width, theme, max_rows)` prints again, so a full redraw shows it. One above that tail is
        only in /history, which draws it with `known` from now on."""
        moved = -1
        for index, block in enumerate(self.blocks):
            if isinstance(block, UserBlock) and block.recorded and block.known != known:
                if slash_token_ranges(block.text, block.known) != slash_token_ranges(block.text, known):
                    moved = index
                block.known = known
                self._version += 1
        return moved >= 0 and moved >= self._tail_start(width, theme, max_rows)

    def add_steer(
        self, text: str, agent: str = "", images: tuple[str, ...] = (), previews: tuple[Preview | None, ...] = (),
        *, from_colon: bool = False,
    ) -> SteerBlock:
        """A steer the person just sent, held until Hermes answers and the transcript reaches a block boundary.

        A steer never closes a live block (closing a tool group would mark its
        running calls cut off, and a streaming reply would split): it is shown
        under the live blocks and written into the transcript at the next
        boundary after Hermes answered, which for a steer Hermes reads after
        its next tool call is where it reads it. Change its `state` with
        `steer_answered`. `agent` names the subagent a steer from the agent
        list is for.
        """
        block = SteerBlock(text, agent=agent, images=images, previews=previews, from_colon=from_colon)
        self._steered = self._steered or not agent
        self._held.append(block)
        self._write_held()
        self._version += 1
        return block

    def add_answer(self, text: str, level: str, clarify: bool = False) -> None:
        """What the person answered Hermes (`✓ allowed once · <command>`), under the tool call it was about.

        A request does not name the call that asked, so the answer goes under
        the live group's last running call: its last running `clarify` for a
        clarify question's answer (`clarify`), its last running other call for
        the rest. With no such call it is a row of its own: a tool group still
        live has printed nothing yet, so it goes in above it; above any other
        live block it waits for the next boundary, as a steer does, rather than
        closing it.
        """
        group = self._live(ToolGroup)
        tools = group.tools if group is not None else []
        asked = [row for row in tools if row.status == TOOL_RUNNING and (row.name == CLARIFY_TOOL) == clarify]
        if asked:
            asked[-1].answers.append((text, level))
            self._version += 1
            return
        block = NoticeBlock(text, level)
        last = self.blocks[-1] if self.blocks else None
        if isinstance(last, ToolGroup) and not last.done and len(self.blocks) - 1 >= self._cursor:
            self.blocks.insert(len(self.blocks) - 1, block)
            self._version += 1
        else:
            self.add_aside(block)

    def held_steers(self) -> list[SteerBlock]:
        """The steer rows still held under the live blocks, in the order they were sent."""
        return [block for block in self._held if isinstance(block, SteerBlock)]

    def withdraw_steer(self, block: SteerBlock) -> None:
        """Take back a steer row still held under the live blocks (never written, so never in scrollback): a cut-in
        whose prompt now goes as a prompt of its own, or comes back to the composer."""
        kept = [held for held in self._held if held is not block]  # by identity: two rows of one text are equal
        if len(kept) != len(self._held):
            self._held = kept
            self._version += 1

    def steer_answered(self, block: SteerBlock, state: str, outcome: str = "") -> None:
        block.state, block.outcome = state, outcome
        self._write_held()
        self._version += 1

    def steer_redirected(self, block: SteerBlock) -> None:
        """Hermes redirected the turn with the steer: taken now, and a reply streaming is sealed where it was cut.

        A redirect during a model request cancels that request and retries
        it with the steer as a user message, and Hermes sends no boundary
        event between the two (one `message.start` per turn): left live, the
        retry's deltas would join the cut reply and the steer row would go
        under both. Sealed here, the row is written under the cut reply and
        the retry streams into a reply of its own. Reasoning streaming when
        the request was cut is sealed the same way, as a step's end seals it:
        its `thought for` stops counting, and the retry's reasoning opens a
        block of its own. A running tool is left as it is (Hermes holds the
        steer for that batch's results), and the row waits under it for the
        next boundary as any steer does.
        """
        if self._live(AssistantBlock) is not None or self._live(ThinkingBlock) is not None:
            self._close_live()
        self.steer_answered(block, STEER_TAKEN)

    def add_notice(self, text: str, level: str = NOTICE_INFO) -> None:
        """A notice; while `command` is set, that command's output instead: under its echo while the echo is open,
        else under a repeat of the echo, held like any aside (as `add_output` with `command`)."""
        command = self._open_command()
        if command is not None:
            command.parts.append((text, level))
            self._version += 1
        elif self.command is not None:
            self.add_aside(CommandBlock(self.command.command, [(text, level)], done=True))
        else:
            self._append(NoticeBlock(text, level))

    def add_command(self, command: str) -> CommandBlock:
        """Echo a command the person ran and make it `command`: what it prints lands under it until `close_command`.

        Over a live block (a running tool, a streaming reply) the echo is held
        under it, as a steer is, and written into the transcript at the next
        boundary once the command is over: a command typed during a turn never
        closes what is running.
        """
        block = CommandBlock(command)
        self.add_aside(block)
        self.command = block
        return block

    def add_output(self, text: str, level: str = NOTICE_INFO, *, command: str = "", whole: bool = False) -> None:
        """A command's output: under its open echo, or, once that echo has closed, under a repeat of `command`.

        With no echo open and no `command` named, it is a notice.
        """
        open_command = self._open_command()
        if open_command is not None:
            open_command.parts.append((text, level))
            open_command.whole = open_command.whole or whole
            self._version += 1
        elif command:
            self.add_aside(CommandBlock(command, [(text, level)], whole, done=True))
        else:
            self._append(NoticeBlock(text, level))

    def add_turn_summary(
        self, seconds: float, output_tokens: int | None, waited: float = 0.0, ended_at: float | None = None
    ) -> None:
        """Close the turn that just ended with its done line; its tool calls are counted from the turn's blocks.

        `waited` is the part of `seconds` questions waited on the person.
        `ended_at`, the wall clock (epoch seconds) as it ended, puts the
        clock times it ran between on the line (`turn_clock`); None leaves
        them off.

        A command typed during the turn whose echo is still held for Hermes'
        answer is written above the done line with what has arrived, and
        closed: what it prints later goes under a repeat of its echo.
        """
        tools = sum(len(block.tools) for block in self.blocks[self._turn_start :] if isinstance(block, ToolGroup))
        for block in self._held:
            if isinstance(block, CommandBlock):
                block.done = True
        seconds = max(seconds, 0.0)
        clock = turn_clock(ended_at - seconds, ended_at) if ended_at is not None else ""
        self._append(TurnSummaryBlock(seconds, tools, output_tokens, waited=max(waited, 0.0), clock=clock))

    def set_waiting(self, waiting: bool) -> None:
        """Whether a question Hermes asked waits on the person from now: a tool's duration leaves that time out."""
        now = self._clock()
        if waiting and self._waiting_since is None:
            self._waiting_since = now
        elif not waiting and self._waiting_since is not None:
            self._waits.append((self._waiting_since, now))
            self._waiting_since = None

    def waited_within(self, start: float, end: float) -> float:
        """Seconds of the waits on the person that began at or after `start` and ended by `end`.

        A request does not say which tool asked, and Hermes runs some calls
        side by side: only a wait a tool ran through whole can be one it was
        blocked on. One that began before it started, or ended after it
        finished, was another call's.
        """
        return sum(ended - began for began, ended in self._waits if began >= start and ended <= end)

    def close_command(self, block: CommandBlock | None = None) -> None:
        """A command is over (`block`, or the open `command`): its echo and output leave the live region at the next take."""
        command = block if block is not None else self._open_command()
        if command is not None and not command.done:
            command.done = True
            self._write_held()  # a steer sent with /steer goes under its echo; a held echo goes at a boundary
            self._version += 1

    def drop_output(self, block: CommandBlock | None, text: str) -> None:
        """Take the newest `text` back from under `block`'s echo while it is open: a row that only said a call was out,
        which the answer replaces. Nothing once the echo has closed (it may have reached scrollback)."""
        if block is None or block.done:
            return
        for index in range(len(block.parts) - 1, -1, -1):
            if block.parts[index][0] == text:
                del block.parts[index]
                self._version += 1
                return

    def withdraw_command(self) -> CommandBlock | None:
        """Take back the open command's echo, with nothing printed under it, for the row the command turned into.

        An open echo is never taken, so it has not reached scrollback. None,
        and the echo stays, when none is open or it holds output.
        """
        block = self._open_command()
        if block is None or block.parts:
            return None
        if self.blocks and self.blocks[-1] is block:
            self.blocks.pop()
        else:
            self._held = [held for held in self._held if held is not block]  # by identity: echoes of one line are equal
        self._version += 1
        return block

    def add_assistant(self, text: str) -> None:
        """A finished reply (a resumed session's history), rendered like a streamed one. The record does not say
        which model wrote it, so its header names none rather than the session's model now."""
        if text.strip() and not is_interrupt_sentinel(text):  # Hermes persists its cancellation sentinel as the reply
            self._append(AssistantBlock(text, done=True, model=None))

    def add_recorded_tools(
        self,
        messages: list[dict[str, Any]],
        anchor_ids: Sequence[str] | None = None,
    ) -> None:
        """A resumed session's tool calls (its history's `role: tool` messages) as one settled group, each drawn as a
        live call is (`● name(args)`) with a dim mark. Restore a kept edit diff or an accepted `omh_ui` surface
        under its call. Historical surfaces, including charts, have no live controls."""
        rows = []
        for idx, message in enumerate(messages):
            metadata = message.get("display_metadata")
            shown = metadata.get("tool_result_metadata") if isinstance(metadata, dict) else None
            diff = as_text(shown.get("inline_diff")) if isinstance(shown, dict) else ""
            name = _first_line(as_text(message.get("name"))) or "tool"
            tool_id = as_text(message.get("tool_call_id"))
            anchor_id = anchor_ids[idx] if anchor_ids is not None and idx < len(anchor_ids) else tool_id
            row = ToolRow(tool_id, name, "", TOOL_RECORDED, anchor_id=anchor_id)
            if name == UI_TOOL:
                result, args = _decoded_result(message.get("content")), message.get("args")
                if _ui_shown(result, tool_result_status(result)) and isinstance(args, dict):
                    row.surface = args.get("components")
            else:
                row.args_summary = self._display_args(_args_summary(message))
                row.script = _heredoc_summary(message)
                row.inline_diff, row.diff_root = diff.encode("utf-8", "surrogatepass"), self.cwd
            rows.append(row)
        if rows:
            self._append(ToolGroup(rows, done=True))

    def insert_saved_dag_blocks(self, items: Sequence[tuple[str, DagBlock]]) -> int:
        """Insert labeled saved `DagBlock`s after each item's latest retained eligible `ToolGroup`.

        Deduplicates by exact `(owner_session_id, run_id)` against both existing
        transcript `DagBlock`s (live or saved) and earlier items in the batch,
        keeping the latest entry. Returns the number of blocks inserted.
        """
        if not items:
            return 0

        def _identity(block: DagBlock) -> tuple[str, str]:
            run_id = block.run_id or str(block.graph.get("dag_run") or "")
            owner_id = block.owner_session_id or str(block.graph.get("owner_session_id") or "")
            return (owner_id, run_id)

        def _same_run(existing: tuple[str, str], candidate: tuple[str, str]) -> bool:
            ex_owner, ex_run = existing
            ca_owner, ca_run = candidate
            if not ex_run or not ca_run or ex_run != ca_run:
                return False
            if ex_owner and ca_owner:
                return ex_owner == ca_owner
            return True

        existing_ids = [
            _identity(block)
            for block in (*self.blocks, *self._held)
            if isinstance(block, DagBlock)
        ]

        # Deduplicate incoming items by exact run, keeping the latest anchor/block.
        deduped: list[tuple[str, DagBlock]] = []
        for anchor_id, block in items:
            cand_id = _identity(block)
            deduped = [(aid, blk) for aid, blk in deduped if not _same_run(_identity(blk), cand_id)]
            deduped.append((anchor_id, block))

        inserted = 0
        for anchor_id, block in deduped:
            if not anchor_id:
                continue
            cand_id = _identity(block)
            if any(_same_run(ex_id, cand_id) for ex_id in existing_ids):
                continue
            target_idx = -1
            for idx, existing in enumerate(self.blocks):
                if isinstance(existing, ToolGroup) and any(
                    (row.anchor_id or row.tool_id) == anchor_id for row in existing.tools
                ):
                    target_idx = idx
            if target_idx < 0:
                continue
            insert_at = target_idx + 1
            while insert_at < len(self.blocks) and isinstance(self.blocks[insert_at], DagBlock):
                insert_at += 1
            self.blocks.insert(insert_at, block)
            if insert_at <= self._turn_start:
                self._turn_start += 1
            if insert_at <= self._cursor:
                self._cursor += 1
            existing_ids.append(cand_id)
            inserted += 1

        if inserted:
            self._version += 1
            self._live_held = None
            self._measured = None
        return inserted

    def tool_running(self) -> bool:
        """Whether a tool of the live turn has started and not reported yet: Hermes sends nothing until it does."""
        group = self._live(ToolGroup)
        return group is not None and any(row.status == TOOL_RUNNING for row in group.tools)

    def lose_running_tools(self) -> None:
        """The live group's calls still running when events stopped reaching this screen (a replay gap, a dropped
        connection): their ends may be lost, so they read as interrupted and no longer hold back the silence notice
        (`tool_running`). The group stays open, so a `tool.complete` that does come still settles its row."""
        group = self._live(ToolGroup)
        for row in group.tools if group is not None else ():
            if row.status == TOOL_RUNNING:
                row.status = TOOL_INTERRUPTED

    def fail_turn(self, message: str) -> None:
        """A turn the gateway ended with a bare `error` event instead of `message.complete`.

        The live block closes as it stands, the error follows it, and the turn
        state clears, as `message.complete` with `status: error` would leave it.
        """
        self._close_live()
        self._append(NoticeBlock(message, NOTICE_ERROR))
        self.running = False
        self.activity = ""
        self.status = ""
        self.moa = ""

    def toggle_details(self) -> bool:
        """Expand or collapse the live block's details; blocks already taken never repaint."""
        self.details_expanded = not self.details_expanded
        self._version += 1
        return self.details_expanded

    # ── block bookkeeping ──

    def _live(self, kind: type) -> Any:
        last = self.blocks[-1] if self.blocks else None
        if isinstance(last, kind) and not last.done:
            return last
        return None

    def running_clarify_id(self) -> str:
        """The call id of the last `clarify` still running in the live tool group (the question being opened), or ""."""
        group = self._live(ToolGroup)
        rows = [row for row in group.tools if row.name == CLARIFY_TOOL and row.status == TOOL_RUNNING] if group else []
        return rows[-1].tool_id if rows else ""

    def _open_command(self) -> CommandBlock | None:
        """`command` while its echo is open and this transcript's; None otherwise."""
        block = self.command
        if block is None or block.done:
            return None
        if (self.blocks and self.blocks[-1] is block) or any(held is block for held in self._held):
            return block
        return None

    def add_aside(self, block: Block) -> None:
        """A block about what is live (a command's echo, a row the agent list writes): held under the live blocks
        until the next boundary, as a steer is; appended when nothing is live, so it never closes a running tool
        group or splits a streaming reply."""
        last = self.blocks[-1] if self.blocks else None
        if last is not None and not last.done:
            self._held.append(block)
            self._version += 1
        else:
            self._append(block)

    def _close_live(self) -> None:
        last = self.blocks[-1] if self.blocks else None
        if last is None or isinstance(last, ChartSnapshot) or last.done:
            return
        last.done = True
        if isinstance(last, ThinkingBlock):
            last.ended_at = self._clock()
        if isinstance(last, ToolGroup):
            # A draft no `tool.start` took never became a call: Hermes discarded that streamed attempt, or the turn
            # ended while the model was still writing it. Only a call that started can be cut off.
            last.tools = [row for row in last.tools if row.status != TOOL_GENERATING]
            for row in last.tools:
                if row.status == TOOL_RUNNING:
                    row.status = TOOL_INTERRUPTED

    def _append(self, block: Block) -> None:
        if isinstance(block, AssistantBlock):
            block.agent_name = self.agent_name
            if block.model == "":
                block.model = self.model
            if self.omher_media:
                block.omher_media = True
        self._close_live()
        self._write_held()
        self.blocks.append(block)
        self._version += 1
        self._drop_past_cap()

    def _write_held(self) -> None:
        """The held blocks that wait for nothing more (an answered steer, a finished command), into the transcript,
        when its last block is no longer live."""
        if self.blocks and not self.blocks[-1].done:
            return
        answered = [block for block in self._held if not _awaits_answer(block)]
        if answered:
            self._held = [block for block in self._held if _awaits_answer(block)]
            self.blocks.extend(answered)

    def _drop_past_cap(self) -> None:
        """Past `BLOCK_CAP`, drop the oldest blocks already taken (or left out); one not taken yet stays until it is.

        Runs after an append, a take and a retake, so a resumed session's
        history longer than the cap goes as soon as it is printed.
        """
        settled = len(self.blocks) - (1 if self.blocks and not self.blocks[-1].done else 0)
        drop = min(len(self.blocks) - BLOCK_CAP, settled if self.offscreen else self._cursor)
        if drop > 0:
            if drop > self._cursor:  # offscreen: blocks never taken go too, and the take starts over after them
                self._cursor, self._cursor_lines, self._cursor_state = drop, 0, MarkdownState()
            if self.painted_block_ids:
                self.painted_block_ids.difference_update(id(b) for b in self.blocks[:drop])
            del self.blocks[:drop]
            self._cursor -= drop
            self._turn_start = max(self._turn_start - drop, 0)
            self.dropped += drop
            self._version += 1

    def _tool_group(self) -> ToolGroup:
        group = self._live(ToolGroup)
        if group is None:
            group = ToolGroup()
            self._append(group)
        return group

    def _taken_lines_of(self, block: Block) -> int:
        at_cursor = self._cursor < len(self.blocks) and self.blocks[self._cursor] is block
        return self._cursor_lines if at_cursor else 0

    def _settle_text(self, block: AssistantBlock, text: str) -> None:
        """Adopt the gateway's authoritative text unless it contradicts lines already taken."""
        new_lines = _display_lines(text)
        old_lines = _display_lines(block.text)
        if not new_lines or new_lines == old_lines:
            return
        taken = self._taken_lines_of(block)
        if new_lines[:taken] == old_lines[:taken]:
            block.text = text

    def _settle_reply(self, block: AssistantBlock, text: str) -> None:
        """Settle the live reply on `text`, the gateway's last model call's; once the person steered this turn,
        without removing or rewriting any of what streamed.

        Hermes reads a steer before its next model call, and a reply that
        made no tool call is not sealed between the calls (no
        `message.interim`), while `message.complete` carries the last call's
        text only: adopting it would drop the earlier call the person read.
        So after a steer the streamed text stays as it is, the steer row goes
        under the reply where Hermes' answer put it, and of `text` only what
        it adds past the streamed text, spaces aside, is added (a footer
        Hermes appended, `_extension`). A `text` whose first word is nowhere
        in what streamed (a warning in place of a reply) shows under it as a
        block of its own. Without a steer, `text` is adopted (`_settle_text`).
        """
        if not self._steered:
            self._settle_text(block, text)
            return
        added = _extension(block.text, text)
        if added is not None:
            block.text += added
        elif text.split() and text.split(maxsplit=1)[0][:FIRST_WORD_CHARS] not in block.text:
            self._append(AssistantBlock(text))

    def _repeats_sealed_answer(self, text: str, live: AssistantBlock) -> bool:
        """`text` is the text of a sealed reply earlier in this turn, and not what is streaming live."""
        lines = _display_lines(text)
        if not lines or _display_lines(live.text) == lines:
            return False
        return any(
            isinstance(block, AssistantBlock) and block is not live and block.done and _display_lines(block.text) == lines
            for block in self.blocks[self._turn_start :]
        )

    def _repeats_turn_answer(self, text: str) -> bool:
        lines = _display_lines(text)
        return any(
            isinstance(block, AssistantBlock) and _display_lines(block.text) == lines
            for block in self.blocks[self._turn_start :]
        )

    # ── event handlers ──

    def _on_message_start(self, payload: dict[str, Any]) -> None:
        self.freeze_chart()
        self._close_live()
        self._turn_start = len(self.blocks)
        self._turn_active = True
        self.last_completed_assistant = None
        self.next_suggestion = ""  # a suggestion is the last turn's only
        self._streamed_raw = ""
        self._steered = False
        self._routes.clear()
        self.running = True

    def _clear_recovery_status(self) -> None:
        if self.status and is_recovery_status(self.status):
            self.status = ""

    def _on_message_delta(self, payload: dict[str, Any]) -> None:
        text = as_text(payload.get("text"))
        if not text:
            return
        self._clear_recovery_status()
        block = self._live(AssistantBlock)
        if block is None:
            block = AssistantBlock()
            self._append(block)
            self._streamed_raw = ""
        elif visible_reply(self._streamed_raw) != block.text:
            self._streamed_raw = block.text  # something else settled the block meanwhile: stream on from what it shows
        self._streamed_raw += text
        block.text = visible_reply(self._streamed_raw)

    def _on_message_interim(self, payload: dict[str, Any]) -> None:
        """Commentary the model wrote alongside tool calls: seal it as its own block."""
        text = as_text(payload.get("text"))
        block = self._live(AssistantBlock)
        if block is not None:
            if not payload.get("already_streamed"):
                self._settle_text(block, text)
            block.done = True
            return
        if text.strip() and not self._repeats_turn_answer(text):
            self._append(AssistantBlock(text, done=True))

    def _on_message_complete(self, payload: dict[str, Any]) -> None:
        self.last_completed_assistant = None
        turn_active = self._turn_active
        self._turn_active = False
        # The `omh-next` block is never prose: the suggestion is read from the final text, else from what streamed
        # (Hermes strips the block from the final text it keeps), and neither shows it.
        text, suggestion = split_next_prompt(as_text(payload.get("text")))
        live = self._live(AssistantBlock)
        streamed = split_next_prompt(self._streamed_raw)[1] if live is not None and self._streamed_raw else ""
        self.next_suggestion = suggestion or streamed
        self._streamed_raw = ""
        status = as_text(payload.get("status")) or "complete"
        error = as_text(payload.get("error"))
        bare_error = status == "error" and _is_bare_error(text, error)
        block = self._live(AssistantBlock)
        completed_block: AssistantBlock | None = None
        if status == "interrupted":
            # Hermes' cancellation sentinel as the whole reply, sent as the final text or streamed: never prose.
            if is_interrupt_sentinel(text):
                text = ""
            if block is not None and is_interrupt_sentinel(block.text) and not self._taken_lines_of(block):
                self.blocks.pop()
                self._version += 1
                block = None
        if (block is not None and not bare_error and payload.get("response_transformed")
                and self._repeats_sealed_answer(text, block)):
            # OMH's round-end check swaps a one-line "no further changes" reply
            # back to the answer the turn stopped with, which already shows here
            # as a sealed block: keep the streamed line rather than print it twice.
            # Only a reply Hermes marks as rewritten after streaming qualifies; a
            # model that says the same words twice is printed as it said them.
            pass
        elif block is not None and not bare_error:
            self._settle_reply(block, text)
            completed_block = block
        elif block is None and not bare_error and text.strip():
            if not self._repeats_turn_answer(text):
                completed_block = AssistantBlock(text)
                self._append(completed_block)
            elif turn_active:
                lines = _display_lines(text)
                completed_block = next(
                    (
                        b for b in reversed(self.blocks[self._turn_start :])
                        if isinstance(b, AssistantBlock) and _display_lines(b.text) == lines
                    ),
                    None,
                )
        self._close_live()
        if (status == "complete" and not payload.get("partial") and not payload.get("paused")
                and completed_block is not None and completed_block.done
                and completed_block.text.strip() and not is_interrupt_sentinel(completed_block.text)):
            self.last_completed_assistant = completed_block
        if status == "interrupted" and not (self.cut_in_stop and not self.hermes_interrupted):
            # A cut-in's stop says nothing (the prompt it sent goes next, as Claude Code's send-now); any other stop
            # the person asked for says `Interrupted.`, and Hermes' own its notice.
            if not self.hermes_interrupted:
                said = INTERRUPTED_NOTICE
            elif self.hermes_resuming:
                said = HERMES_RESUMING_NOTICE.format(seconds=f"{self.hermes_resuming:g}")
            else:
                said = HERMES_INTERRUPTED_NOTICE
            self._append(NoticeBlock(said, NOTICE_WARN))
        if status == "error":
            self._append(NoticeBlock(error.strip() or FAILED_NOTICE, NOTICE_ERROR))
        warning = as_text(payload.get("warning")).strip()
        if warning:
            self._append(NoticeBlock(warning, NOTICE_WARN))
        self.running = False
        self.activity = ""
        self.status = ""
        self.moa = ""

    def _on_thinking_delta(self, payload: dict[str, Any]) -> None:
        self.activity = _first_line(as_text(payload.get("text")))

    def _on_reasoning_delta(self, payload: dict[str, Any]) -> None:
        text = as_text(payload.get("text"))
        if not text:
            return
        self._clear_recovery_status()
        block = self._live(ThinkingBlock)
        if block is None:
            block = ThinkingBlock(started_at=self._clock())
            self._append(block)
        block.text += text

    def _on_moa_reference(self, payload: dict[str, Any]) -> None:
        label = _first_line(as_text(payload.get(contract.MOA_LABEL))) or "reference"
        index, count = payload.get(contract.MOA_INDEX), payload.get(contract.MOA_COUNT)
        known = all(isinstance(value, int) and not isinstance(value, bool) and value > 0 for value in (index, count))
        header = f"◇ Reference {index}/{count} — {label}" if known else f"◇ Reference — {label}"
        self._append(ThinkingBlock(text=as_text(payload.get(contract.MOA_TEXT)).strip(), done=True, label=header))

    def _on_moa_progress(self, payload: dict[str, Any]) -> None:
        done, total = payload.get(contract.MOA_REFS_DONE), payload.get(contract.MOA_REFS_TOTAL)
        if all(isinstance(value, int) and not isinstance(value, bool) for value in (done, total)):
            self.moa = f"MoA: refs {done}/{total}"

    def _on_moa_phase(self, payload: dict[str, Any]) -> None:
        if payload.get(contract.MOA_PHASE) == contract.MOA_PHASE_AGGREGATOR:
            self.moa = "MoA: aggregating…"

    def _on_reasoning_available(self, payload: dict[str, Any]) -> None:
        """Ignored: it relays the assistant's own content, so it would repeat the answer as thought."""

    def _on_tool_generating(self, payload: dict[str, Any]) -> None:
        name = _first_line(as_text(payload.get("name")))
        if name:
            group = self._tool_group()
            row = ToolRow(tool_id="", name=name)
            row.after_output = _follows_output(row, group.tools)
            group.tools.append(row)

    def _on_tool_start(self, payload: dict[str, Any]) -> None:
        self._clear_recovery_status()
        tool_id = as_text(payload.get("tool_id"))
        name = _first_line(as_text(payload.get("name"))) or "tool"
        group = self._tool_group()
        row = _find_row(group, tool_id) or _drafted_row(group, name)
        renamed = row is None or row.name != name  # a draft of the bridge learns its tool here
        if row is None:
            row = ToolRow(tool_id=tool_id, name=name)
            group.tools.append(row)
        row.tool_id = tool_id
        row.name = name
        if renamed:
            at = next(index for index, tool in enumerate(group.tools) if tool is row)
            row.after_output = _follows_output(row, group.tools[:at])
        row.status = TOOL_RUNNING
        row.started_at = self._clock()
        row.args_summary = self._display_args(_args_summary(payload))
        row.script = _heredoc_summary(payload)
        row.lanes, row.lane_kinds = _launched(payload), self._routes.of(payload)
        if name == UI_TOOL:
            args = payload.get("args")
            row.args_summary, row.surface = "", None
            row.pending_surface = args.get("components") if isinstance(args, dict) else None

    def _on_tool_complete(self, payload: dict[str, Any]) -> None:
        tool_id = as_text(payload.get("tool_id"))
        group = self._tool_group()
        row = _find_row(group, tool_id)
        if row is None:
            name = _first_line(as_text(payload.get("name"))) or "tool"
            row = ToolRow(tool_id=tool_id, name=name, args_summary=self._display_args(_args_summary(payload)),
                          script=_heredoc_summary(payload), lanes=_launched(payload), lane_kinds=self._routes.of(payload))
            group.tools.append(row)
        # A result may arrive undecoded (Hermes' `json.loads` refused it: a notice after the JSON, or JSON encoded
        # twice): its status and its lines are read from the decoded form, never from the escaped one-liner (#3396).
        result = _decoded_result(payload.get("result"))
        payload = {**payload, "result": result}
        row.status = tool_result_status(result)
        if row.name == ROUTE_TOOL:
            self._routes.observe(result)
        elif row.name == DAG_TOOL:
            self._routes.observe_dag(result)
        if isinstance(result, dict) and "results" in result:
            row.lanes = ()  # they ran to their end inside the call (a nested orchestrator's): nothing to manage
        if row.name == UI_TOOL:
            # A valid input may still fail to run. Draw only a panel the handler accepted.
            args = payload.get("args")
            row.args_summary = ""
            if _ui_shown(result, row.status):
                row.surface = args.get("components") if isinstance(args, dict) else row.pending_surface
            else:
                row.surface = None
            row.pending_surface = None
            if row.surface is not None and (chart := surface_chart(row.surface)) is not None:
                self.freeze_chart()
                self.chart_view = ChartView(chart)
                row.chart_call, row.surface = True, None
        now = self._clock()
        waited = self.waited_within(row.started_at, now) if row.started_at is not None else 0.0
        row.duration_s = _duration(payload, row, now, waited)
        row.summary = _result_summary(payload)
        recall = _recall(row.name, result) if row.status == TOOL_OK else None
        read = _recall_lines(recall) if recall is not None else (
            _read_summary(row.name, result) if row.status == TOOL_OK else ())
        row.output, row.output_more = (read, 0) if read else _tool_output(
            result, row.status, closed_said=row.answer_refused(), name=row.name
        )
        row.inline_diff, row.diff_root = as_text(payload.get("inline_diff")).encode("utf-8", "surrogatepass"), self.cwd
        row.held_lines = None
        row.recalled_at = now if recall is not None else None

    def _display_args(self, summary: str) -> str:
        return _relative(self.cwd, summary) if _is_path(summary) else summary

    def _on_status_update(self, payload: dict[str, Any]) -> None:
        text = _first_line(as_text(payload.get("text")))
        if text:
            self.status = text

    # ── output ──

    def take_stable_lines(
        self, width: int, theme: Theme, final: bool = False, live_rows: int | None = None
    ) -> list[Line]:
        """Lines that will never change, each returned once: print them above the live region.

        `final` is the take at exit: it also releases the `|` rows held back for a divider.
        `live_rows` is the height of the live region: a held table taller than half of it is released as it grows.
        A table released that way keeps the column widths it had when released; `/history` and redraws
        recompute them over the whole table.
        """
        taken: list[Line] = []
        taken_blocks: list[Block] = []
        start = (self._cursor, self._cursor_lines)
        measured, self._measured = self._measured, None
        held = measured[3] if measured and measured[:2] == (self._version, width) and measured[2] is theme else []
        first = self._cursor  # the block `held` starts at
        if self._left_out:
            earlier, self._left_out = _earlier(self._left_out), 0
            notice = (
                LEFT_OUT_DROPPED_NOTICE.format(earlier=earlier, held=len(self.blocks))
                if self.dropped
                else LEFT_OUT_NOTICE.format(earlier=earlier)
            )
            taken.append(truncate_line((Span(notice, theme.muted),), width))
            self._taken_any = True
            self._version += 1
        while self._cursor < len(self.blocks):
            block = self.blocks[self._cursor]
            index = self._cursor - first
            if isinstance(block, UserBlock) and block.waiting and not final:
                break  # it and what follows stay live until its previews answer (`stop_waiting`); at exit it goes
            rendered = False
            if isinstance(block, AssistantBlock) and not (block.done and index < len(held)):
                had_prior = self._cursor_lines > 0
                chunk = self._take_assistant(block, width, theme, final, live_rows)
                taken.extend(chunk)
                rendered = had_prior or bool(chunk)
            elif block.done:
                # A done reply taken from its first line is the rows `block_rows` gives it, as measured.
                rows = held[index] if index < len(held) else block_rows(block, width, theme)
                chunk = self._spaced(rows, opens_block=True)
                taken.extend(chunk)
                rendered = bool(chunk)
            if not block.done:
                break
            if rendered:
                taken_blocks.append(block)
            self._cursor += 1
            self._cursor_lines = 0
            self._cursor_state = MarkdownState()
        if (self._cursor, self._cursor_lines) != start:
            self._version += 1
        self._drop_past_cap()
        self.last_taken_blocks = tuple(taken_blocks)
        if taken_blocks and width > 0 and (live_rows is None or live_rows > 0):
            self.painted_block_ids.update(id(b) for b in taken_blocks)
        return taken

    def _take_assistant(
        self, block: AssistantBlock, width: int, theme: Theme, final: bool = False, live_rows: int | None = None
    ) -> list[Line]:
        if not block.done and may_become_interrupt_sentinel(block.text):
            # It may yet be Hermes' cancellation sentinel: nothing of it is taken until it diverges, and the exit's
            # final take drops it (a turn left before it ended on the sentinel prints no sentinel to the shell).
            return []
        cap = max(live_rows // 2, 4) if live_rows else None

        def height(run: list[str]) -> int:
            return len(table_block(run, 0, _reply_width(width), theme)[0])

        sources = _display_lines(block.text) if block.done else _stable_lines(block.text, final, cap, height)
        if block.done and block.omher_media and self._cursor_lines == 0:
            rows = _assistant_rows(block, width, theme, kitty_previews=True)
            self._cursor_lines = len(sources)
            return self._spaced(rows, opens_block=True)
        fresh = sources[self._cursor_lines :]
        ending = block.done or final  # nothing more of the reply will come: a table left open is closed
        media_paths = split_media_lines(block.text, limit=OMHER_MEDIA_MAX_PER_REPLY)[1] if (block.done and block.omher_media) else ()
        if not fresh and not (ending and self._cursor_state.table) and not media_paths:
            return []
        opens_block = self._cursor_lines == 0
        rows, state = render_lines(fresh, self._cursor_state, _reply_width(width), theme, closed=ending) if (fresh or (ending and self._cursor_state.table)) else ([], self._cursor_state)
        if opens_block and not rows and not media_paths:
            return []  # lines that draw no row (a code fence's opening line): the header waits for the first row
        self._cursor_state = state
        if not fresh:
            self._version += 1  # only the open table's bottom was taken: the live rows drawn with it are stale
        self._cursor_lines = len(sources)
        marked = _marked(rows, opens_block, theme, width, block.model, block.agent_name) if rows else []
        if media_paths:
            marked.extend(_omher_media_rows(media_paths, width, theme, has_lead=bool(marked or not opens_block)))
        return self._spaced(marked, opens_block)

    def _spaced(self, rows: list[Line], opens_block: bool) -> list[Line]:
        if not rows:
            return []
        spacer: list[Line] = [()] if opens_block and self._taken_any else []
        self._taken_any = True
        return spacer + rows

    def retake(self) -> None:
        """Forget which lines were taken: the next `take_stable_lines` returns the transcript from the top.

        For a full redraw at a new width, after the terminal's copy has been
        erased. Blocks are untouched; only the bookkeeping of what left the live
        region is reset, so every line is rendered again at the new width.
        """
        self._cursor = 0
        self._cursor_lines = 0
        self._cursor_state = MarkdownState()
        self._taken_any = False
        self._left_out = 0
        self.last_taken_blocks = ()
        self.painted_block_ids.clear()
        self._version += 1

    def turn_blocks_up_to(self, target: Block) -> list[Block]:
        """Current-turn blocks from `_turn_start` through `target` (inclusive), or empty if absent."""
        end_idx = next((i for i in range(len(self.blocks) - 1, -1, -1) if self.blocks[i] is target), -1)
        if end_idx < 0:
            return []
        start = min(self._turn_start, end_idx)
        return list(self.blocks[start : end_idx + 1])

    def live_block_ids(self) -> frozenset[int]:
        """IDs of blocks not yet fully taken into the terminal scrollback."""
        return frozenset(id(b) for b in self.blocks[self._cursor :])

    @property
    def taken_any(self) -> bool:
        """Whether any line has been taken, so what is shown next under them opens with a spacer row."""
        return self._taken_any

    @property
    def left_out(self) -> int:
        """How many blocks the next take counts in its opening row instead of showing (`retake_tail`)."""
        return self._left_out

    def retake_tail(self, width: int, theme: Theme, max_rows: int) -> None:
        """`retake`, keeping to the session's last `max_rows` rows at `width`: a full redraw costs that, not the session.

        The blocks are measured from the last finished one up, each with the
        blank row above it, and the next take starts at the first block that
        fits, so the cut always falls between blocks (a reply's markdown state
        starts over there, as it does for every reply). The last finished
        block is kept however tall it is, and the live block is never left
        out: it is the live region's. When blocks are left out, the next take
        opens with one row counting them, blocks `BLOCK_CAP` dropped included.
        """
        self.retake()
        cut, kept = self._measure_tail(width, theme, max_rows)
        self._cursor = cut
        self._left_out = cut + self.dropped
        self._drop_past_cap()  # before the take, so the row names how many /history still holds
        self._measured = (self._version, width, theme, kept)  # what was dropped lay above the cut

    def _tail_start(self, width: int, theme: Theme, max_rows: int) -> int:
        """The first block `retake_tail(width, theme, max_rows)` keeps."""
        return self._measure_tail(width, theme, max_rows)[0]

    def _measure_tail(self, width: int, theme: Theme, max_rows: int) -> tuple[int, list[list[Line]]]:
        """`_tail_start`, and the rows of each block from there to the live one, in order, as measuring rendered them.

        A reply above the cut lets go of the rows it kept, so what replies keep is about this tail's rows, not the
        session's (`/history` pages through `block_rows`, which keeps nothing).
        """
        end = len(self.blocks) - (1 if self.blocks and not self.blocks[-1].done else 0)
        cut, rows, kept = end, 0, []
        while cut > 0:
            block_lines = _tail_rows(self.blocks[cut - 1], width, theme)
            height = len(block_lines) + 1
            if rows + height > max_rows and cut < end:
                break
            rows += height
            cut -= 1
            kept.append(block_lines)
        kept.reverse()
        for block in self.blocks[:cut]:
            if isinstance(block, AssistantBlock):
                block.kept = None
        return cut, kept

    def live_lines(
        self, width: int, theme: Theme, max_rows: int | None = None, now: float | None = None, glint: bool = False,
        room: int | None = None,
    ) -> list[Line]:
        """Everything not yet taken, as it shows now: the streaming tail, live thinking, running tools.

        `room` is how many rows the live region gets above the working rows, for the briefings held under a live
        block (`_held_rows`); None leaves them a quarter of `max_rows`.

        With `max_rows`, only the blocks that reach into the last `max_rows`
        rows are rendered, and of live thinking text only its last rows: the
        rows returned end exactly as the whole tail does, and may start below
        its top. With `now` a running tool's mark pulses (`PULSE_SECONDS`),
        and with `glint` too (the dag-ulw aura moves on this terminal) a
        recall's output rows carry the band that sweeps them once.
        The answer is kept until the transcript changes, a mark turns or a band
        moves, so asking again with the same width, limit and theme renders nothing.
        """
        if not any(isinstance(block, AgentDoneBlock) for block in self._held):
            room = None  # read only for held briefings: a room that moved with none held renders nothing again
        key = (self._version, width, max_rows, room, self._pulses(now), self._glints(now if glint else None),
               self._arrivals(now))
        held = self._live_held
        if held is None or held[0] != key or held[1] is not theme:
            held = self._live_held = (key, theme, self._render_live(width, theme, max_rows, now, glint, room))
        return list(held[2])

    def _pulses(self, now: float | None) -> tuple[bool, ...]:
        """The pulse half of every running tool not yet taken: what a live render depends on beyond the version."""
        if now is None:
            return ()
        return tuple(
            _pulse_dim(tool, now)
            for block in self.blocks[self._cursor :]
            if isinstance(block, ToolGroup)
            for tool in block.tools
            if tool.status == TOOL_RUNNING
        )

    def open_calls(self, now: float) -> tuple[int, float]:
        """How many calls of this session's turn run now, and how long the oldest of them has."""
        began = [tool.started_at for block in self.blocks[self._cursor :] if isinstance(block, ToolGroup)
                 for tool in block.tools if tool.status == TOOL_RUNNING]
        return len(began), max((now - start for start in began if start is not None), default=0.0)

    def _arrivals(self, now: float | None) -> tuple[float, ...]:
        """How far each launch not yet taken has typed itself in: what a live render depends on beyond the pulses."""
        if now is None:
            return ()
        return tuple(entered(tool.started_at + index * ENTER_STAGGER, now)
                     for tool in self._live_launches() for index in range(min(len(tool.lanes), LAUNCH_ROWS)))

    def _live_launches(self) -> list[ToolRow]:
        return [tool for block in self.blocks[self._cursor :] if isinstance(block, ToolGroup)
                for tool in block.tools if tool.lanes and tool.started_at is not None and not tool.arrived]

    def end_arrivals(self) -> None:
        """Every launch in the live region stands whole from here on: nobody watches an unfocused window, and a row
        that was whole there does not type itself in again as the focus returns."""
        for tool in self._live_launches():
            tool.arrived = True

    def arriving(self, now: float) -> bool:
        """Whether a launch in the live region is still typing itself in: frames are due at its pace."""
        return any(now < tool.started_at + (min(len(tool.lanes), LAUNCH_ROWS) - 1) * ENTER_STAGGER + ENTER_SECONDS
                   for tool in self._live_launches())

    def _glints(self, now: float | None) -> tuple[float | None, ...]:
        """How far the band over every recall not yet taken has gone: what a live render depends on beyond the
        pulses."""
        if now is None:
            return ()
        return tuple(
            _glint_band(tool, now)
            for block in self.blocks[self._cursor :]
            if isinstance(block, ToolGroup)
            for tool in block.tools
            if tool.recalled_at is not None
        )

    def _render_live(
        self, width: int, theme: Theme, max_rows: int | None, now: float | None = None, glint: bool = False,
        room: int | None = None,
    ) -> list[Line]:
        """`live_lines` rendered, from the last block up until `max_rows` rows are covered (all of them for None).

        With briefings held and a `room`, the live block is rendered first, once, and its rows measured for
        `_held_rows`: a long streaming reply is not rendered whole again on every delta to size them."""
        rendered: list[tuple[bool, list[Line]]] = []  # (opens a block, its rows), the last block first
        ahead: tuple[bool, list[Line]] | None = None  # the live block's, rendered before the held rows
        last = len(self.blocks) - 1
        if (room is not None and last >= self._cursor and not self.blocks[last].done
                and any(isinstance(block, AgentDoneBlock) for block in self._held)):
            ahead = self._live_block_rows(last, width, theme, max_rows, now, glint)
        held = self._held_rows(width, theme, max_rows, room, len(ahead[1]) if ahead is not None else 0)
        rendered.extend(reversed(held))
        count = sum(len(rows) for _opens, rows in held)
        whole = True
        for index in range(last, self._cursor - 1, -1):
            if max_rows is not None and count >= max_rows:
                whole = False  # the blocks above are above the rows asked for
                break
            if index == last and ahead is not None:
                opens_block, block_lines = ahead
            else:
                opens_block, block_lines = self._live_block_rows(index, width, theme, max_rows, now, glint)
            if block_lines:
                rendered.append((opens_block, block_lines))
                count += len(block_lines)
        rows: list[Line] = []
        seen = self._taken_any if whole else True  # a spacer above the first block shown is past the limit
        for opens_block, block_lines in reversed(rendered):
            if opens_block and seen:
                rows.append(())
            rows.extend(block_lines)
            seen = True
        return rows

    def _live_block_rows(
        self, index: int, width: int, theme: Theme, max_rows: int | None, now: float | None, glint: bool,
    ) -> tuple[bool, list[Line]]:
        """Block `index`'s rows as the live region draws them, and whether it opens a block there (a reply the
        cursor took the start of continues one)."""
        block = self.blocks[index]
        if index == self._cursor and isinstance(block, AssistantBlock):
            if not block.done and may_become_interrupt_sentinel(block.text):
                return True, []  # it may yet be Hermes' cancellation sentinel: drawn once it diverges
            rest = _display_lines(block.text)[self._cursor_lines :]
            opens_block = self._cursor_lines == 0
            reply_rows = self._growing_rows(rest, _reply_width(width), theme)
            if max_rows is not None and len(reply_rows) > max_rows:  # its top rows are above the rows asked for
                reply_rows, opens_block = reply_rows[-max_rows:], False
            return opens_block, _marked(reply_rows, opens_block, theme, width, block.model, block.agent_name)
        # Only the last block can be live thinking, the one kind the limit shortens, so it gets all of it.
        return True, block_rows(block, width, theme, self.details_expanded and not block.done, max_rows, now, glint)

    def _held_rows(
        self, width: int, theme: Theme, max_rows: int | None, room: int | None, live: int = 0,
    ) -> list[tuple[bool, list[Line]]]:
        """The held blocks as the live region draws them, in order: every one whole but the briefings
        (`AgentDoneBlock`) past the newest `AGENT_HELD_SHOWN`, or past what fits, which fold into one row where the
        first of them stands (`_held_more_row`). What fits: `room` (the rows the live region gets above the working
        rows) less the live block's `live` rows and `AGENT_HELD_RESERVE`, and a quarter of `max_rows` at most; with no
        `room`, that quarter. The running call keeps its rows before the newest briefing is drawn whole, and before
        the fold row: where `room` holds the live block and the fold row but not the spacer above it, the fold row
        goes without it, and where it holds the live block alone, no briefing is drawn (all are still written at the
        boundary). A streaming reply is the exception: its top rows give way first (the region keeps the bottom
        rows), so with `room` for one row of it beside the fold row, the fold row stays. Only what is drawn is
        rendered."""
        briefings = [block for block in self._held if isinstance(block, AgentDoneBlock)]
        fits = max_rows // AGENT_HELD_SHARE if max_rows is not None else None
        spaced = True  # the fold row keeps the spacer above it
        if briefings and room is not None:
            spare = room - max(live, 1)
            reply = bool(self.blocks) and isinstance(self.blocks[-1], AssistantBlock) and not self.blocks[-1].done
            if spare < 1 and reply and room >= 2:
                spare = 1  # the fold row alone, without its spacer
            if spare < 1:
                briefings = []
            spaced = spare >= 2
            left = max(spare - AGENT_HELD_RESERVE, 0)
            fits = left if fits is None else min(fits, left)
        whole: dict[int, list[Line]] = {}
        used = 0
        for block in reversed(briefings[-AGENT_HELD_SHOWN:]):
            rows = block_rows(block, width, theme)
            if fits is not None and used + len(rows) + 1 > fits:
                break
            whole[id(block)] = rows
            used += len(rows) + 1
        folded = [block for block in briefings if id(block) not in whole]
        drawn: list[tuple[bool, list[Line]]] = []
        for block in self._held:
            if not isinstance(block, AgentDoneBlock):
                drawn.append((True, block_rows(block, width, theme)))
            elif id(block) in whole:
                drawn.append((True, whole[id(block)]))
            elif folded and block is folded[0]:
                drawn.append((spaced, [_held_more_row(folded, width, theme, more=bool(whole))]))
        return drawn

    def freeze_chart(self) -> None:
        """Move the selected range to the transcript once, without splitting a live block."""
        view, self.chart_view = self.chart_view, None
        if view is not None:
            self.add_aside(ChartSnapshot(view.chart, view.count))

    def shown_blocks(self) -> list[Block]:
        """Every block the transcript holds, in order: its blocks, then those held under the live block until its
        boundary (a steer, a command's echo, a briefing), as `/history` and the details view show them."""
        return [*self.blocks, *self._held]

    def _growing_rows(self, sources: list[str], width: int, theme: Theme) -> list[Line]:
        """The rows of a reply's untaken `sources`, the last of them the line still streaming: drawn through
        `_growing`, so a frame wraps only that line's last rows (`render_growing`).

        A trailing run of `|` lines whose next line is its divider renders as
        the table it is, re-derived from `sources` every frame.
        """
        if self._cursor_state.table and sources and sources[-1].strip().startswith("|"):
            # a table released to scrollback as it grew: the line still streaming hangs on the columns it was given
            return render_lines(sources, self._cursor_state, width, theme)[0]
        # The maximal trailing run of `|` lines, in source order.
        run_at = len(sources)
        while run_at > 0 and sources[run_at - 1].strip().startswith("|"):
            run_at -= 1
        if run_at < len(sources):
            rows, state = render_lines(sources[:run_at], self._cursor_state, width, theme)
            if not state.in_fence and run_at + 1 < len(sources) and opens_table(sources[run_at], sources[run_at + 1]):
                table_rows, consumed = table_block(sources[run_at:], 0, width, theme)
                rows.extend(table_rows)
                rest = sources[run_at + consumed :]
                if rest:
                    extra, _state = render_lines(rest, replace(state, list_indent=0), width, theme)
                    rows.extend(extra)
                return rows
            # Not decidable as a table yet (no divider behind the header, or
            # inside a fence): fall through to the normal growing render.
            rows, state = render_lines(sources[:-1], self._cursor_state, width, theme)
            if sources:
                rows += render_growing(sources[-1], state, width, theme, self._growing)[0]
            return rows
        rows, state = render_lines(sources[:-1], self._cursor_state, width, theme)
        if sources:
            rows += render_growing(sources[-1], state, width, theme, self._growing)[0]
        return rows

    def dropped_rows(self, width: int, theme: Theme, dropped: int | None = None) -> list[Line]:
        """/history's opening rows once `BLOCK_CAP` has dropped blocks (one counting them, then a blank one); else none.

        `dropped` is the count to name, `self.dropped` when None: a pager
        opened earlier names the count of the blocks it holds.
        """
        count = self.dropped if dropped is None else dropped
        if not count:
            return []
        return [truncate_line((Span(DROPPED_NOTICE.format(earlier=_earlier(count)), theme.muted),), width), ()]

    def history_lines(self, width: int, theme: Theme, details: bool = True) -> list[Line]:
        """Every block held at `width` (`shown_blocks`); `details` adds full thinking text, tool result summaries, whole
        diffs."""
        rows: list[Line] = []
        for block in self.shown_blocks():
            block_lines = block_rows(block, width, theme, expanded=details, kitty_previews=False)
            if block_lines:
                if rows:
                    rows.append(())
                rows.extend(block_lines)
        return rows

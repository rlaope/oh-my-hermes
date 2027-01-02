"""The OMH TUI's event loop and entry point.

`main` is what `python -m omh.tui` runs once Hermes' launcher has handed the
frontend its environment. Everything that can stop the TUI from starting is
settled before the first byte is drawn, and each such failure exits through
`request_fallback` (the file `omh` named, then `FALLBACK_EXIT`), so `omh`
opens Hermes' own terminal instead: a terminal that cannot run the TUI, a
gateway child that does not start or crashes, and a session call (create or
resume) this Hermes refuses or no longer understands. Not a gateway that is
there but not answering: one restarting, draining for a restart (Hermes'
`runtime_draining`, waited through up to the drain's cap, the shell's line
naming the work it lets finish), or silent past the wait is said and exits
1, since Hermes' own TUI would ask the same gateway. A resume Hermes refuses
as itself (not_found, permission_denied, ...) is said and exits 1 too:
Hermes' own TUI would open a new session in its place without a word. The busy
mode and the command catalog are asked for without waiting; drift in either
is met in the loop, as drift in any call is. An attach hand-off is refused
with exit 1 and a line naming `hermes --tui --resume <id>` (0 would make
`omh` print a resume hint for a session this TUI never opened). SIGTERM and SIGHUP leave through
`SystemExit(128 + signum)`, so the terminal is restored and the gateway reaped
as on any other exit.

`App` is the loop. One thread owns the terminal and every model: it waits
for input, a wake-up from the gateway client or a resize (`_read_timeout`
says until when), routes keys (the pager while it is open, then
Ctrl+O and Ctrl+L, an open prompt slot, the session picker, the agent list,
the mode, effort and key-list keys, the attachment keys and Esc, the
completion menu, the queue's Up, then the composer), takes everything the
gateway sent since the last step, takes the newest HUD snapshot, and
repaints when something changed or a spinner is due. For `MIN_FRAME_SECONDS`
after a frame it does not wait on the gateway, so a burst of events shares
the next frame while a key still draws at once. Calls made from the
loop go out with `GatewayClient.request` and their answers come back through
`poll`, so a slow slash command never freezes the screen.

Protocol rules, measured against Hermes' gateway and enforced here: every
server request is answered (a slot, or an immediate decline with a notice),
because over stdio the gateway otherwise waits out its whole deadline; events
whose envelope `session_id` is not the live session are dropped, except
`gateway.*` and withdrawals, which match by request id; the stored session id
is tracked from every `session.info` and written (id only, mode 0600) to
`HERMES_TUI_ACTIVE_SESSION_FILE`; typed text sent with Enter while a turn
runs steers it (`_on_composer`, as Claude Code does), and what a steer cannot
carry is queued in memory whatever Hermes' `display.busy_input_mode` says, a
slash command too (only the ones `slash.RUNS_DURING_TURN` names run at once:
`_run_slash`), and only Esc or `/stop` interrupts a turn.
The queue is the TUI's own (the gateway has no call that withdraws a prompt):
its prompts are listed above the composer's top rule, and Up on an empty
composer takes them back into the composer (a `!` line on its own, never
joined to a prompt: `_recall_queue`). A turn the person interrupts does not
start the next queued prompt: the queue comes back into the composer the
same way, and what stays queued waits for the person (`_hold_queue`).
Ctrl+Enter sends what the person typed into the running turn now
(`session.redirect`, as Hermes' own TUI sends busy input: a model request
under way is cut and retried with the text, a tool batch running gets it
with its results; `session.steer` only for an agent without redirect, or a
redirect refused between a tool batch and the next model call), and
`/steer <text>` sends Hermes' steer, read after the next tool call; on an
empty composer Ctrl+Enter, or Ctrl+J, sends the oldest queued prompt instead, the
person's own choice (`_send_queued_now`), and the TUI steers nothing on its
own. Text Hermes does not take joins the TUI's queue while the turn runs, as
anything sent then does, and goes as a prompt once it ends.
A steer answered after its session was left goes back to the composer
instead: the session now live never receives it.

When the gateway child exits on its own with a failure, the loop spawns it
again from the environment the launcher handed the TUI (`gateway_spawn`) and
resumes the session that was open, at most `RESPAWN_LIMIT` times in
`RESPAWN_WINDOW_SECONDS` (`App._respawn_gateway`); a normal exit, the
person's quit, an attach hand-off, or a crash past the limit ends the TUI as
described above. `/gateway restart` runs Hermes' own restart command once the
person confirms it (`gateway_restart.py`): no respawn starts while it runs,
and once it succeeded the same reattach runs, outside that limit. So does a
restart run elsewhere (another terminal, `omh update`, a service manager,
another screen's `/gateway restart`), told by the gateway's own record or the
attach child's not-ready exit: the screen waits, one status row counting,
and reattaches once the gateway is back.

The input modes and the reasoning effort are `modes.ModesMixin`'s, and the
subagent view, list and log are `agent_view.AgentViewMixin`'s; each
module's docstring holds their rules. `App` mixes both in.

The transcript, attachments, secrets, server-request frames and the
gateway's stderr stay in memory and on the person's own terminal; nothing
here writes them anywhere. Prompt text goes to one file only: each line the
person sends from the composer is appended to Hermes' own input history
(`history.py`), never an answer to a question Hermes asked. The other files
the TUI writes are metadata: that session file, what OMH's HUD reader (`panels.HudPoller`, its fan-out cache
under `<omh_home>/runtime/`) and the model-chain picker (`/omh-model`'s saved
chains) write under the OMH home, the models last switched to
(`model_picker.record_recent`), and an empty fallback marker at the path
`omh` named, which `omh` removes. An attached image is a file the
gateway resolves and stages itself (`image.attach`, `clipboard.paste`,
`input.detect_drop`); the TUI reads its bytes into memory once, has Hermes
let go of it at once (`image.detach`), and the composer holds an
`[Image #N]` token for it (`composer.py`). Hermes takes every image it holds
when it admits a turn, so it holds an image only while the prompt that goes
with it is sent: that prompt stages its own images from the TUI's bytes
(`image.attach_bytes`) once Hermes has taken the last prompt's, and nothing
else is staged until Hermes admits it (`_submit_prompt`, `_claimed`). A
deletion that takes a token takes its image with it, since nothing else
holds it.
"""

from __future__ import annotations

import base64
from collections import deque
import contextlib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
import errno
from functools import partial
import json
import math
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import signal
import stat
import sys
import time
from threading import Thread
from types import FrameType
import unicodedata
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol, TextIO
from concurrent.futures import Future

from ..plugin_bundle.omh.hud_text import elapsed_text
from ..plugin_bundle.omh.next_prompt import MODE_HERMES, state_suggestion, suggest_mode
from ..commands.theme_picker import (
    KEY_DOWN,
    KEY_ENTER,
    KEY_LEFT,
    KEY_NONE,
    KEY_QUIT,
    KEY_RIGHT,
    KEY_UP,
    plain_key,
)
from ..skin_pack import (
    SkinTheme,
    default_theme,
    effective_theme,
    hex_to_rgb,
    read_launch_choice,
    read_wallpaper_choice,
    theme_for_name,
    theme_for_skin_name,
    theme_names,
    theme_store_path,
    write_launch_choice,
    write_wallpaper_choice,
)
from . import gateway_contract as contract
from .composer import COMPLETE, EXIT, IMAGE_LABEL, INTERRUPT, NOTHING, PROMPT, SUBMIT, VIM_INSERT, VIM_NORMAL, VIM_REPLACE, VIM_VISUAL, Composer, ComposerAction
from .frame import INFO_INSET, MODE_ACCEPT, MODE_ACCEPT_PLAN, MODE_NORMAL, MODE_PLAN, MODE_SHELL, Frame, badge_forms, branch_forms, build_frame
from .git_status import GitWatcher
from .inline_image import (
    MODE_KITTY, PREVIEW_KEEP, PREVIEW_MAX_COLS, PREVIEW_MAX_ROWS, Preview, placed, preview_from,
)
from .history import SEARCH_ACCEPT, SEARCH_CANCEL, SEARCH_HINTS, HistorySearch, append_entry, history_path, load_history
from ..plugin_bundle.omh.console_choices import _pid_alive, session_graphics_marker
from .gateway import (
    graphics_marker,
    CANCEL_POLL_SECONDS,
    Event,
    GatewayCallError,
    GatewayCancelled,
    GatewayClient,
    GATEWAY_NOT_READY_EXIT,
    GatewayExited,
    GatewayTimeout,
    GatewayUnavailable,
    Response,
    ServerRequest,
    attach_refused,
    gateway_spawn,
)
from .gateway_restart import (
    DEFAULT_PROFILE,
    RestartImpact,
    RestartRun,
    duration_text,
    impact_lines,
    manual_command,
    read_impact,
    read_record,
    restart_spawn,
)
from .herdr import HerdrReporter
from .keys import (
    BACKSPACE,
    BURST_SECONDS,
    BUTTON_LEFT,
    CHAR,
    DELETE,
    DOWN,
    END,
    ENTER,
    ESCAPE,
    HOME,
    LEFT,
    MOUSE_REPORT_SECONDS,
    RIGHT,
    SSH_BURST_SECONDS,
    TAB,
    UP,
    WHEEL_DOWN,
    WHEEL_UP,
    Key,
    KeyDecoder,
    Mouse,
    Paste,
    list_nav_step,
)
from .generation_watch import GenerationWatch, watch_for
from .launch import (
    CLOSED_EXIT, PICK_SESSION_ENV, RELAUNCH_EXIT, RELAUNCH_FILE_ENV, RELAUNCH_MODE_AUTO,
    RELAUNCH_MODE_NEVER, RUNTIME_ENV, RUNTIME_OWN_VALUE, SESSION_FILE_ENV, UPDATED_ENV, UPDATED_PLAIN, UPDATED_PLAN,
    WORKTREE_LAUNCH_ENV, relaunch_mode, request_fallback, request_relaunch,
)
from .agent_view import (
    AGENT_STEER_LEFT_UNANSWERED_NOTICE, STEER_SAY, TAIL_ANSWER_SECONDS, AgentViewMixin, pause_dag_run, resume_dag_run,
    stop_dag_node,
)
from .aura import PLAIN, DraftAura
from .layout import Budget, choice_cap, is_tiny, slot_cap, tall_cap
from .markdown import clean_text
from .motion import ENTER_TICK_SECONDS, Arrival
from .modes import (
    COMPACT_MODEL_CELLS,
    BADGE_GAP,
    EFFORT_DEFAULT,
    HERMES_OWN_CYCLE,
    INFO_GAP,
    INFO_SEPARATOR,
    LABEL_SEPARATOR,
    NEXT_MODE,
    NO_SESSION_NOTICE,
    PENDING_MARK,
    QUEUE_HELD_SETTING_NOTICE,
    ModesMixin,
    chip_column,
    configured_effort,
    effort_words,
    info_line,
    model_forms,
)
from .pager import ALT_SCREEN_OFF, ALT_SCREEN_ON, ROW_END, HistoryPager, Pager, Selection, forget_cells, reversed_cells
from .pending_queue import PendingInput, PendingQueue
from .persistent_mode import PersistentMixin
from .model_picker import DISCONNECT_PROVIDER as MODEL_DISCONNECT_PROVIDER
from .model_picker import KEYS as MODEL_PICKER_KEYS
from .model_picker import OPEN_ROLES as MODEL_OPEN_ROLES
from .model_picker import PANE_MODELS as MODEL_PANE_MODELS
from .model_picker import PICK as MODEL_PICK
from .model_picker import SAVE_KEY as MODEL_SAVE_KEY
from .model_picker import (
    ModelPicker,
    RoleRow,
    model_rows,
    provider_entries,
    read_recent,
    record_recent,
    typed_switch_value,
)
from .model_speed import read_speed_stats, record_speed_sample
from . import dag_block
from .dag_history import DagHistoryContext, context_valid
from .dag_resume_reader import (
    DagResumeAnchor,
    DagResumeReader,
    DagResumeSnapshot,
    extract_eligible_dag_call,
)
from .dag_tree import TreeState
from .turn_ends import TURN_DONE, TURN_INTERRUPTED, TURN_OPEN, TURN_STOPPED, read_turn_end, record_turn_end
from .panels import (
    CATCH_MARK,
    SETTLED_NODE_STATES,
    HudPoller,
    HudSnapshot,
    catch_lines,
    dag_page_lines,
    dag_run_summary,
    graph_is_dag,
    hud_chips,
    panel_lines,
    plan_next_item,
    plan_room_collapsed,
    plan_state,
    plan_text,
)
from .dag_pager import DagPager
from .background import BackgroundProcess, askable, finished_forms, report_prompt, running_forms, tool_call
from .wait_kinds import Wait, classify, count_words, dag_wait, lane_wait, plain_counts, watching
from .clipboard import COPY_OSC52, COPY_PBCOPY, COPY_TOO_LARGE, HERDR_TOO_LARGE, SSH_VARIABLES, clipboard_text, copy_route, herdr_drops, pbcopy, tmux_client_over_ssh
from .prompts import CLOSED_CHOICES, FRAMED_FOOTER_MIN_ROWS, Answer, ImmediateAnswer, PromptSlot, TypeIt, open_request
from .faults import FaultLog
from .screen import (
    CARRIAGE_RETURN,
    CLEAR_SCREEN_AND_SCROLLBACK,
    CURSOR_HOME,
    CURSOR_SHAPE_BEAM,
    CURSOR_SHAPE_BLOCK,
    CURSOR_SHAPE_UNDERLINE,
    ERASE_SCROLLBACK,
    FLUSHED_KEPT,
    HIDE_CURSOR,
    SHOW_CURSOR,
    LiveRegion,
    cursor_up,
)
from .session_picker import DELETE as SESSION_DELETE
from .session_picker import (CURRENT_NOT_DELETED, FOLDER_BUSY, LOAD_OLDER, LOCAL_HISTORY, PICK, PROJECT_NEEDS_SHARED, RENAME,
                             SET_PROJECT, PickerAction, SessionPicker, SessionRow, active_waiting_ids, pointer, session_rows)
from .session_projects import Projects
from .rewind_picker import KEYS as REWIND_PICKER_KEYS
from .rewind_picker import PICK as REWIND_PICK
from .rewind_picker import RewindPicker, rewind_rows
from .shortcuts import KeysPager
from .silent_lead import read_silent_lead
from .watch_pulse import WatchPulsePoller, places_chip, watch_pulse_home
from .launch_card import Facts as LaunchFacts
from .live_sessions import DROPPED as SESSION_DROPPED
from .live_sessions import end_state_for_exit, record_end, record_live
from .launch_card import Paint as LaunchPaint
from .launch_card import (
    Skills,
    installed_omh_count,
    launch_card,
    preview,
    read_snapshot,
    skill_rows,
    write_snapshot,
)
from .launch_picker import CLOSE as LAUNCH_CLOSE
from .launch_picker import KEYS as LAUNCH_PICKER_KEYS
from .launch_picker import MOVE as LAUNCH_MOVE
from .launch_picker import PICK as LAUNCH_PICK
from .launch_picker import SUMMARIES as LAUNCH_SUMMARIES
from .launch_picker import LaunchPicker
from .slash import (
    CLASSIC,
    COMMANDS,
    MENU_COMMANDS,
    DROPPED,
    HERMES,
    LOCAL,
    RENAMED,
    TURN_BACK_COMMANDS,
    Completion,
    SlashCommand,
    SlashInvocation,
    catalog_categories,
    catalog_pairs,
    catalog_skill_count,
    catalog_skill_names,
    completions,
    dropped_notice,
    known_names,
    hermes_notice,
    parse_slash,
    MODEL_REFRESH_ARG,
    plan_invocation,
    runs_during_turn,
    skill_completions,
    slash_token_at,
)
from .style import CSI, NO_COLOR, TRUECOLOR, Line, Span, Style, color_depth
from .subagent_session import PLACEHOLDER as VIEW_PLACEHOLDER
from .subagent_session import DEST_MAIN, SubagentView, poll_due_at, rule_label
from .subagents import Hit, Roster
from .terminal import (
    INLINE_DIRECT,
    INLINE_KITTY,
    INLINE_UNICODE,
    Terminal,
    background_from_colorfgbg,
    background_restore,
    background_set,
    colorfgbg_names_dark,
    inline_graphics,
    supports_omher_media,
    terminal_name,
    terminal_supported,
)
from .theme import (
    BLACK,
    DEFAULT_LAUNCH,
    DEFAULT_THEME,
    EDGE_CONTRAST,
    LAUNCH_PRESETS,
    LIGHT_STAND_IN,
    TEXT_CONTRAST,
    WHITE,
    LaunchStyles,
    LogoPalette,
    Theme,
    aura_moves,
    build_theme,
    with_launch_look,
    with_prompt_band,
    is_light,
    launch_palette,
    launch_styles,
    launch_wordmark,
    lifted_colour,
    logo_lines,
    look_ground,
    readable_on,
    surface_for,
    theme_named,
    without_colour,
)
from .transcript import (
    OUTPUT_INDENT, OUTPUT_MARK,
    NOTICE_ERROR,
    NOTICE_INFO,
    NOTICE_OK,
    NOTICE_WARN,
    OUTPUT_FAILED,
    is_recovery_status,
    OUTPUT_MARKED,
    RAIL,
    STEER_QUEUED,
    STEER_REFUSED,
    STEER_TAKEN,
    AssistantBlock,
    CommandBlock,
    NoticeBlock,
    SteerBlock,
    ImageBlock,
    Transcript,
    UserBlock,
    as_text,
    block_rows,
    compact_count,
    may_become_interrupt_sentinel,
    review_line,
)
from . import proofread
from .terminal_shell import QUEUE_EDIT_HINT, QUEUE_HELD_HINT, live_tail, queue_lines
from .ui_chart import ChartPager, ChartView
from .update_notice import UpdateCheck, fetch_latest
from .update_notice_switch import update_check_off
from .wallpaper import TICK_SECONDS as WALLPAPER_TICK_SECONDS
from .wallpaper import SCENES, Cell, scene
from .whats_new import is_due as whats_new_due, read_shown, record_shown, whats_new_forms, whats_new_text
from .width import TAB_CELLS, cell_width, clusters, line_width, truncate, truncate_left, truncate_line, wrap_line
from ..version import __version__

# What `/dag` says, in one line and without opening the pager, when there is neither a live graph nor a saved run.
NO_DELEGATION_GRAPH = "No delegation graph: this session has no recent delegated work."

if TYPE_CHECKING:
    from .agent_switch import Link
    from .agent_sync import Sync
    from .bot_board import BoardReader, Gateway
    from .dag_history import DagHistoryReader
    from .kanban_view import KanbanView
    from .places_hub import ActionTarget, PlacesHub
    from .places_initiatives import InitiativeCard, InitiativePreferenceStore
    from .places_reader import PlacesReader, PlacesSnapshot
    from .places_store import InboxEntry, PlaceName
    from .watch_action_view import WatchActionStrip
    from . import profile_sessions
    from .session_seen_store import SessionSeenStore

# While the key decoder holds bytes (a lone ESC, half a sequence, an open paste), the loop reads with this
# timeout, and an empty read settles what is held only once input has been quiet for `FLUSH_SILENCE_SECONDS`:
# a wake-up for the gateway right after an ESC must not decide it before the rest of its sequence arrives.
READ_TIMEOUT_SECONDS = 0.05
FLUSH_SILENCE_SECONDS = 0.04
# Over SSH (an SSH variable is set) or in WSL (its variables are) a sequence's bytes can arrive further apart, from a
# jittery link or the WSL interop pipe: held bytes wait this long instead, so an arrow split there is not Esc and its
# letters, and Esc Esc does not clear the draft. Senpi waits as long there (`terminal.ts`).
REMOTE_FLUSH_SILENCE_SECONDS = 0.1
WSL_VARIABLES = ("WSL_DISTRO_NAME", "WSL_INTEROP")
TICK_SECONDS = 0.1
# With reduced motion nothing on screen moves but the elapsed time, which changes once a second.
REDUCED_TICK_SECONDS = 1.0
# The highlight that sweeps across what Hermes is doing on the working row, in clusters, one cluster a tick.
SWEEP_CLUSTERS = 3
# The working row's glyph, one a tick: Claude Code's `· ✢ ✳ ✶ ✻ ✽` up and back down, starting at the `✻` that
# reduced motion holds (frame 0).
# Keep frames as graphemes: VS15 makes the emoji-capable asterisk text, not a green emoji in Zellij.
WORKING_GLYPHS = ("✻", "✽", "✻", "✶", "✳\ufe0e", "✢", "·", "✢", "✳\ufe0e", "✶")
WORKING_VERB = "Working"  # the verb while Hermes says nothing it is doing
# The end of Hermes' own spinner text, `f"{face} {verb}..."` (6c61c3e27d `agent/turn_iteration_prep.py`).
SPINNER_DOTS = "..."
THINKING_EFFORT = "thinking with {} effort"
# The working row's tokens between Hermes' usage blocks: what the turn streamed, four characters a token and one per
# wide (CJK) character (`streamed_tokens`). Against the usage counter on deepseek-v4.1-flash and kimi-k3 it read
# 0.75-1.15 of English and Korean prose and about half of a turn of tool calls, whose framing never streams; each
# usage block puts the row back on the counter, and the done line is the counter's.
CHARS_PER_TOKEN = 4
CYCLE_TIP = "⇧⇥ turns on accept all, then plan mode"  # one of TIPS
# CYCLE_TIP's words while Hermes has approvals off on its own: Shift+Tab then turns plan mode on and off, nothing else.
HERMES_OWN_CYCLE_TIP = "⇧⇥ turns plan mode on and off"
# One under the working row a turn, in turn, from the keys table; on a terminal of TIP_MIN_ROWS rows or more.
TIPS = (
    "ctrl+o shows the whole transcript",
    CYCLE_TIP,
    "ctrl+t steps the reasoning effort",
    "esc esc between turns rewinds to an earlier prompt",
    "start a line with ! to run it in the shell",
    "ctrl+r searches your input history",
    "ctrl+p folds the plan to one row",
)
PLAN_FOLD_KEY = "ctrl+p"  # named on the plan's header; Ctrl+P is free in the composer and every mode
TIP_MIN_ROWS = 16
# Nothing due, nothing held: the loop still wakes this often. Gateway news and a new HUD snapshot wake it sooner.
IDLE_READ_SECONDS = 1.0
# For this long after a frame the loop does not wake for the gateway: what arrives meanwhile shares the next
# frame. Input still wakes it at once.
MIN_FRAME_SECONDS = 0.016
# A window drag sends a burst of SIGWINCH; redraw once the size has held this long.
RESIZE_SETTLE_SECONDS = 0.15
# A full redraw (a resize, Ctrl+L, /redraw, a switch, a resumed session) prints the transcript's last this many
# rows; the blocks above them are counted on one row instead (`Transcript.retake_tail`) and /history shows them.
REDRAW_TAIL_ROWS = 4000
EXIT_CONFIRM_SECONDS = 2.0
# Esc pressed twice within this long: with text, clears it into this session's history; on an empty composer
# between turns, opens the rewind picker. The info line says what the second press will do.
DOUBLE_ESCAPE_SECONDS = 0.8
ESCAPE_CLEAR = "clear"
ESCAPE_REWIND = "rewind"
ESCAPE_INTERRUPT = "interrupt"  # in vim mode only: Esc in NORMAL on an empty composer during a turn arms the interrupt
ESCAPE_AGAIN = "esc again to {}"
# What the info line says while a picked rewind waits to be sent, longest first: a narrow line takes the first that fits,
# so what sending it replaces and how to cancel it survive.
REWIND_SAY = (
    "⏪ rewind: sending replaces prompt #{ordinal} and everything after it · esc cancels",
    "⏪ sending replaces #{ordinal} and everything after it · esc cancels",
    "⏪ replaces #{ordinal} and later · esc cancels",
    "⏪ replaces #{ordinal}+ · esc",
)
REWIND_BUSY_NOTICE = "Rewind works between turns: let this one end, or interrupt it with Esc."
CHAINS_CLOSED_NOTICE = "Hermes asked you something, so /omh-model closed:"
# What the info line says while the draft spans lines on a terminal that has sent no key report, where Shift+Enter
# arrives as Enter and sends; longest first.
NEWLINE_KEYS = ("⏎ sends · \\⏎, alt+⏎ or ctrl+j adds a line", "\\⏎ or alt+⏎ adds a line", "alt+⏎ adds a line")
# Ctrl+J: a line feed from every terminal in raw mode, where Enter is a carriage return, so the send-now key no
# terminal folds into Enter: on an empty composer with a prompt queued during a turn it is `SEND_NOW_KEY`; anywhere
# else it adds a line.
STEER_FALLBACK_KEY = Key(CHAR, "j", ctrl=True)
SEND_NOW_KEY = Key(ENTER, ctrl=True)
# A composer line that starts with this is the person's own shell command (`shell.exec`), never a prompt.
SHELL_PREFIX = "!"
SHELL_USAGE = "Usage: !<command> runs it in Hermes' shell (30 s at most); its output is not sent to the model."
SHELL_REFUSED = 4005  # Hermes' answer to a dangerous or hardline command
REWIND_NONE_NOTICE = "No prompt to rewind to in this session yet."
# A list answered while another picker (or the history search) has the keys: it does not open over it.
LIST_TAKEN_NOTICE = "{command}'s list came while another one was open, so it did not open: run {command} again."
# `/model --refresh` asked while a bare `/model`'s list is on its way (or the other way round): one at a time.
LIST_LOADING_NOTICE = "A list is already on its way from Hermes: run {command} again once it opens."
# A draft typed while a prefill or a rewind's pick was on its way, kept before that text takes the composer.
DRAFT_KEPT_NOTICE = "What you had typed is in this session's history: Up brings it back."
# History holds text alone; undo puts the draft back whole.
DRAFT_WITH_IMAGES_KEPT_NOTICE = ("What you had typed is in this session's history: Up brings its text back. "
                                 "Ctrl+_ (undo) brings it back with its images.")
# A slash command's answer that came after the person switched away from the session it ran in.
SLASH_LEFT_NOTICE = "/{name} answered after you left its session, so nothing it returned ran here."
# The answers that act (send a prompt, fill the draft, run another command): none acts once its session was left.
SLASH_ACTING_KINDS = frozenset({"send", "skill", "prefill", "alias"})
REWIND_REFUSED_NOTICE = "Hermes did not rewind: {reason}. The screen shows the session as Hermes still has it."
# Said as Hermes refuses, over the screen from before the send, until Hermes' history redraws it.
REWIND_KEPT_NOTICE = "Hermes did not rewind: {reason}. The screen is back to how it was before you sent."
# Said when the session was cut but the prompt that replaces the cut part did not go (only attached to a shared gateway).
REWIND_CUT_NOTICE = "Hermes cut the session there but did not take the prompt: {reason}. The prompt is back in the composer."
REWIND_UNREAD_NOTICE ="Hermes did not send the session's history ({reason}), so the screen stays as it was before you sent."
REWIND_TURN_BACK_NOTICE = "/{name} went back in the session itself, so the rewind is cancelled."
# What a `config.set model` answer says, for `/model` and its picker.
MODEL_SWITCHED_NOTICE = "This session now runs {model}."
# Hermes persisted the switch (`scope: "global"`): its typed `/model` does so under `model.persist_switch_by_default`.
MODEL_GLOBAL_SCOPE = "global"
MODEL_SWITCHED_GLOBAL_NOTICE = "This session now runs {model}, and Hermes made it the default for new sessions too."
MODEL_DEFERRED_NOTICE = "This session switches to {model} when its next turn starts."
# Under the echo while the switch is out; the answer takes its place.
MODEL_SWITCHING_LINE = "switching to {model}…"
# The picker's highlighted row is the session's model and provider already: nothing is sent.
MODEL_ALREADY_NOTICE = "This session already runs {model}; nothing switched."
# Hermes drops a switch it held for the next turn when that turn starts (a guarded model, a failure) and says so only
# in a 12 s `notification.show` under this key (Hermes 2bd378ed1b `session_compression._apply_pending_model_switch`).
# The TUI writes it into the transcript instead, tied to the switch it said would happen.
MODEL_SWITCH_DROPPED_KEY = "model_switch.dropped"
MODEL_DROPPED_NOTICE = "The switch to {model} did not happen as the turn started: {reason}"
MODEL_DROPPED_OTHER_NOTICE = "A model switch held for this turn did not happen: {reason}"
# A guarded model (cost, data policy, a large context): Hermes answers `confirm_required` and switches nothing, and
# the TUI asks in the prompt slot as Hermes' own TUI asks (`openModelConfirmation`), keeping the session's model the
# first choice and the one selected. Only "switch anyway" sends the switch again, with `confirm_expensive_model`.
MODEL_CONFIRM_QUESTION = "{intro}{message}\nSwitch this session to {model}?"
MODEL_CONFIRM_QID = "confirm"
MODEL_KEEP_CHOICE = "Keep {current}"
MODEL_SWITCH_CHOICE = "Switch to {model} anyway"
MODEL_KEPT_NOTICE = "Model not switched: this session stays on {current}."
# The `session.info` routes kept for an outstanding /model switch to read its provider from (`info_routes`).
INFO_ROUTES_KEPT = 16
MODEL_CONFIRM_STALE_NOTICE = "Model not switched: the session changed before the confirmation landed; run /model again."
# A question the TUI asks itself goes through the slot like Hermes' own; its answer stays here (`_respond`).
LOCAL_QUESTION_PREFIX = "omh-local-"
MODEL_UNNAMED_NOTICE = "Hermes answered the switch without naming a model; the session runs what Hermes says next."
# Hermes' configured default changed while this session ran (`_check_default`); `route` is " (<provider>)" or "".
DEFAULT_SWITCHED_NOTICE = "Hermes' default model is now {model}{route}; this session switched to it."
DEFAULT_DEFERRED_NOTICE = "Hermes' default model is now {model}{route}; this session switches to it at its next turn."
DEFAULT_KEPT_NOTICE = "Hermes' default model is now {model}{route}; this session stays on {current}.{reason}"
DEFAULT_UNSAFE_NOTICE = (
    "Hermes' default model is now {model}{route}, a name the OMH TUI does not send as one word; this session stays "
    "on {current}. Pick it with /model."
)
# `/model` with a flag Hermes' shared gateway does not take from a session, in place of the refusal's code.
MODEL_OPTIONS_REFUSED = (
    "Hermes' shared gateway switches only this session's model, by name: `/model <name>` or "
    "`/model <name> --provider <slug>`, and /model alone lists them. It takes no --global or --once from a session: "
    "to change the default for new sessions, run `hermes model` in a terminal, and this session switches to it "
    "when its turn ends."
)
# Refusals that only say a turn came first: a switch to a moved default (`_switch_to_default`) is due again then.
TURN_CAME_FIRST_REASONS = frozenset({"revision_conflict", "stale_generation", "session_busy"})
SESSION_MOVED_SENTENCE = "The session changed while Hermes applied this (a turn or another edit came first): run it again."
# Hermes' refusal reasons (`data.reason`, else the message), each in words that say what to do instead. A shared
# gateway's refusal can carry a hint of its own (`data.detail`), which follows the sentence.
REFUSAL_SENTENCES = {
    "unsupported_command": (
        "Hermes' shared gateway does not run this command in a TUI session. Type / to see the ones it does, "
        "or run this one in Hermes' classic CLI (`hermes --cli`)."
    ),
    "unsupported_model_options": MODEL_OPTIONS_REFUSED,
    "model_resolution_failed": (
        "Hermes found no provider it is set up for that serves this model. Pick one from /model, or name the "
        "provider with `/model <name> --provider <slug>`."
    ),
    "session_busy": "A turn is running: try again once it ends, or interrupt it with Esc.",
    "revision_conflict": SESSION_MOVED_SENTENCE,
    "stale_generation": SESSION_MOVED_SENTENCE,
    "unknown_execution": "Hermes no longer knows the turn this was for: run it again.",
    "permission_denied": (
        "Hermes does not let this connection change that session: open it in Hermes' own TUI (`hermes --tui`) instead."
    ),
    "invalid_params": "Hermes did not take the arguments: /help lists what each command takes.",
    "nothing_to_compress": "There is nothing to compress yet: the session is still short.",
    "invalid_checkpoint": "No checkpoint has that number or hash: /rollback lists them.",
    "unsupported_terminal_backend": (
        "This session runs its commands in a container, so Hermes' checkpoints of this machine's files do not apply."
    ),
    "mcp_servers_unavailable": "No MCP server Hermes reconciled could connect.",
    "unsupported_compress_options": (
        "Hermes' /compress does not take that option: use /compress, /compress <focus>, /compress here [N] "
        "or /compress --preview."
    ),
}
TODOS_NONE_NOTICE = "No plan in this session yet: Hermes' todo tool writes one."
BG_WAKING_KEPT = 64  # the process ids `App.bg_waking` remembers, oldest dropped first
WATCH_PATTERN_KEPT = 200  # the characters of a watch pattern it keeps beside each, for the waiting row
QUESTION_VIEW_TITLE = "the open question (q goes back to it)"  # Ctrl+O's pager while Hermes asks something
# `/compress` (and `/compact`, its alias) while it runs: Hermes summarizes the older turns with a model call.
COMPRESS_COMMANDS = frozenset({"compress", "compact"})
COMPRESS_PREVIEW_FLAGS = frozenset({"--preview", "--dry-run"})
# The working row's verb while a `/compress` is out and no turn runs (`App._compressing_since`), as Claude Code words
# it; no notice under the echo repeats it (the owner, 2026-11-14). It offers no Esc: with no turn running Esc arms the
# rewind and sends no interrupt, so it does not stop a compression.
COMPRESSING_VERB = "Compacting conversation"
# The gauge on that row. Hermes reports no progress for a compression, so the gauge is a clock, not a measure: it eases
# toward COMPRESS_GAUGE_CEILING of its cells (`1 - e^(-t/COMPRESS_GAUGE_SECONDS)`), never full, and says no percent;
# the answer closes the row and Hermes' own report (`✓ Compressed: …`) says what changed.
COMPRESS_GAUGE_CELLS = 20
COMPRESS_GAUGE_SECONDS = 30.0
COMPRESS_GAUGE_CEILING = 0.9
# Between turns, while something the session waits on still runs (a background process Hermes will wake it for, a
# delegated child or dag-ulw node that wakes the parent as it ends), the working row says so, as it says a turn runs
# (the owner, 2026-11-05: "걍 Musing마냥 … 계속 나오게"): `✻ Waiting… (33m 47s · 1 agent · terminal)`. Since the
# owner's call of 2026-11-19 it names what the longest wait is (`wait_kinds`): `✻ Waiting for CI… (38m 0s · #2975 ·
# +1 test run · 1 agent)`; a wait nothing names keeps `Waiting`.
ALERT_WAIT_VERB = "Waiting"
# As the longest wait ends between turns and nothing else waits, one muted row says so for this long (on `clock`):
# `✓ Review finished (3m 2s)`, `✗ Review failed (…)` for a lane the graph says failed, and `· Tests ended (…)` for a
# process, whose checkpoint carries no exit code (`background.py`), so it is never called passed or failed.
WAIT_END_SECONDS = 3.0
WAIT_FINISHED = "✓"
WAIT_FAILED = "✗"
WAIT_ENDED = "·"
WAIT_UNNAMED = "Terminal"  # what the end line calls a process whose command names no kind
DAG_WAIT_KEY = "dag:"  # a dag-ulw run's wait, by the run's name (`App._waits`)
# How long a `/compress` is waited for: Hermes' own budget for it (`hermes_cli/gateway_client.py` COMPRESS_RPC_TIMEOUT,
# the compression ceiling plus slack), in place of `CALL_ANSWER_SECONDS`.
COMPRESS_ANSWER_SECONDS = 660.0
# The longest any call is waited for while a `/compress` is out (`App._compression_left`): the compression's whole
# budget, then the usual one, so no call waits on it without end.
HELD_ANSWER_SECONDS = COMPRESS_ANSWER_SECONDS + 120.0
# Past that the compression may still commit, so running /compress again could compress twice.
COMPRESS_UNANSWERED_NOTICE = (
    "Hermes has not answered /compress in {seconds:g} s; the OMH TUI stopped waiting, but the compression may still "
    "land. /context shows whether it did: run /compress again only if it did not."
)
# A command Hermes refused because a compression of this session is still running (`data.field`, as Ink reads it).
COMPRESSION_BUSY_NOTICE = "Hermes is compressing this session's context: run /{name} again once that ends."
COMPRESSION_FIELD = "compression"
# A command typed while a `/compress` this TUI sent is out: Hermes' shared gateway holds it until the compression
# commits, then runs it.
COMPRESSION_HELD_NOTICE = "Hermes runs /{name} once this session's compression ends."
# A `/bg` or `/btw` answer for a session other than the one shown: one started there before a switch.
SIDE_ANSWER_ELSEWHERE = "From session {session}: {line}"
# Leaving a session closes this connection's view of it, and the gateway sends a side answer to that view only.
SIDE_ANSWERS_LEFT_NOTICE = (
    "The answer of {tasks}, started in {session}, will not show here: leaving that session closed the view Hermes "
    "sends it to."
)
# The new session a `/branch` answer names (the gateway child's answer, after the owner's `session.mutate branch`).
BRANCHED_SESSION = "branched_session_id"
BRANCHED_NOTICE = "⑂ Branched: this is a new session copied from {parent}; `/sessions {parent}` goes back."
COLON_MUTATING_DRAFT_COMMANDS = frozenset({"branch", "undo", "retry"})
DRAFT_CONFIRM_CHANGED_NOTICE = "Session or draft changed; action canceled."
# Claude Code's /export saves the conversation; Hermes' writes a profile archive. Said once, then it runs.
EXPORT_NOTE = (
    "Hermes' /export writes a profile archive (config, skills, theme), not this transcript; /export again runs it. "
    "/history pages the transcript and /copy copies the last reply."
)
# While a prompt slot is open, every key is ignored when its first byte arrived
# before the slot opened (or its current question appeared) or less than this
# long after, so Enter, Esc, an arrow, a digit or text typed for the composer as
# the request arrives cannot answer it (an approval, a clarify, a value prompt)
# or go into its answer field, however late the decoder decides the key.
SLOT_ARM_SECONDS = 0.4
# The delay instead, counted from the slot's opening, when reports were on as it
# opened or went off less than `keys.MOUSE_REPORT_SECONDS` before: a report sent
# before the off can start arriving that long after it, and its ESC, stalled
# past the decoder's wait, is read as Esc.
REPORTING_SLOT_ARM_SECONDS = max(SLOT_ARM_SECONDS, MOUSE_REPORT_SECONDS)
# What a key typed inside the delay still does to the draft (`_early_edit`): text and its editing keys (the
# moves, the deletes, and Ctrl+A/E/U/K/W). Never a key that submits, interrupts, exits, completes or walks history.
EARLY_EDIT_KEYS = frozenset({BACKSPACE, DELETE, LEFT, RIGHT, HOME, END})
EARLY_EDIT_CTRL_CHARS = frozenset("aeukw")
STARTUP_TAIL_LINES = 10
INTERRUPTED_EXIT = 130
# How long a launch waits for the Hermes gateway before the TUI draws (`_LaunchWait`): for it to come up, and for it
# to open the session. A gateway that is not answering yet (`GatewayUnavailable.not_ready`: a restart, a refused
# socket) or that drops the launch's connection while the session opens is tried again within it, while the shell's
# terminal says what the launch waits for. Past it the launch says what to do and exits 1: Hermes' own TUI, the
# fallback, asks the same gateway, so it is opened only for a failure that is the OMH TUI's own (a crash of its
# attach child, a refusal of its contract).
LAUNCH_WAIT_SECONDS = 60.0
# A normal launch says nothing: the first waiting line comes only after this much quiet.
LAUNCH_WAIT_QUIET_SECONDS = 1.5
# The pause before a gateway that was not answering is tried again, and the least time left worth another try.
LAUNCH_RETRY_SECONDS = 1.0
LAUNCH_MIN_TRY_SECONDS = 5.0
# How many times a session call the gateway dropped as not ready is sent again on a new gateway, whatever time is left:
# each try may have opened a session on the gateway that went away.
SESSION_RETRY_LIMIT = 2
LAUNCH_CONNECTING = "omh: connecting to the Hermes gateway… ({seconds}s)"
LAUNCH_RESTARTING = "omh: the Hermes gateway is restarting; waiting… ({seconds}s)"
LAUNCH_OPENING = "omh: waiting for the Hermes gateway to open a session… ({seconds}s)"
LAUNCH_GAVE_UP = (
    "omh: the Hermes gateway did not answer within {seconds}s; it may still be restarting. "
    "Check it with `hermes gateway status`, then run `omh` again."
)
# A gateway draining for a restart (Hermes' `restart_requested` in its record, letting running work finish first, up
# to `agent.restart_after_turn_timeout`) refuses a new or resumed session as `runtime_draining` and answers no attach
# as ready. The launch waits through the drain and the restart that follows: its bound grows to the drain's cap once,
# the shell's line says what the gateway waits for, and a try is a session call or a spawn, so tries are paced slower.
RUNTIME_DRAINING = "runtime_draining"
LAUNCH_DRAIN_RETRY_SECONDS = 5.0
LAUNCH_DRAINING = (
    "omh: the Hermes gateway restarts after {work} (it allows up to {cap}); waiting… ({seconds}s) · "
    "ctrl+c leaves"
)
LAUNCH_DRAINING_WORK = ("its running work", "1 running turn", "{count} running turns")  # unknown, one, more
LAUNCH_DRAIN_GAVE_UP = (
    "omh: the Hermes gateway was still restarting after {seconds}s. "
    "Check it with `hermes gateway status`, then run `omh` again."
)
# Closing the gateway on exit: stdin EOF, then terminate, then kill. The live
# region is already cleared and the terminal restored before this wait starts.
CLOSE_GRACE_SECONDS = 0.5
TERMINATE_GRACE_SECONDS = 2.0
# By default these end the process without unwinding: the shell stays raw and the
# gateway is orphaned. Raised as SystemExit, they restore and reap on the way out.
# SIGBREAK is Windows' (Ctrl+Break, or the console window closed); a name the platform lacks is skipped.
EXIT_SIGNALS = ("SIGTERM", "SIGHUP", "SIGBREAK")

BANNER_BRAND = "⚚ OH-MY-HERMES"
NATIVE_WORD = "Native"  # the last word of the badge that starts the info line, in the launch look's colours
# The badge's `OMH`: a pale silver blue (owner, 2026-10-30), lifted to body-text contrast on the terminal's ground.
OMH_SILVER = "#C3D2E3"
# The block logo goes above the banner from this many rows (and as many columns as it is wide): its five rows and
# the blank under it leave the composer region its room there.
LOGO_MIN_ROWS = 24
# A fresh session says where the last one is (`session.list`), while nothing has been sent yet.
LAST_SESSION_LIMIT = 3
LAST_SESSION_NOTICE = "last session: {label} · /resume {id} reopens it"
PLACEHOLDER = "Ask Hermes anything"
# The opt-in next-prompt suggestion (`plugin_bundle/omh/next_prompt.py`) as the empty composer's ghost text: Tab, or
# Right, fills the composer with it; it is never sent for the person.
SUGGESTION_PLACEHOLDER = "{text}  · Tab"
# The launch card (`launch_card`): none (a resumed session, or after /new or a switch), live in the region until the
# first prompt is sent, then kept in scrollback above it, and printed again under the banner by a full redraw.
CARD_NONE = "none"
CARD_LIVE = "live"
SKILLS_WAIT_SECONDS = 5.0  # how long the card says loading when session.info never names skills
CARD_KEPT = "kept"
LAUNCH_UNKNOWN_NOTICE = "The launch look {name!r} saved in {path} is not one OMH has; spectrum is used."
LAUNCH_NO_NAME_NOTICE = "No theme or launch look named {name}. Themes: {themes}. Launch looks: {looks}."
LAUNCH_KEPT_NOTICE = "Launch look {name}, kept in {path}."
# The info line's update notice, beside the badge's version, while npm's latest release is newer (`update_notice`).
UPDATE_NOTICE = "v{latest} available"
UPDATE_NOTICE_HOW = " · omh update"
UPDATE_NOTICE_SHORT = "↑ v{latest}"  # what stays beside the version once the line narrows
# `omh update` installed another OMH generation under this TUI (`generation_watch`): the info line says so until it
# restarts, and the slot asks once, between turns, whether to restart now on it (`_offer_restart_when_due`). The
# answer defaults to not now. Restart leaves with `RELAUNCH_EXIT` once no turn runs and nothing typed waits, and
# `omh` opens the installed generation's TUI on the same session (`_relaunch_when_due`).
RESTART_TO_UPDATE = "restart to update"
UPDATE_RESTART_QUESTION = "OMH moved to {label}. Restart the TUI now to use it? This session reopens."
UPDATE_LATER_CHOICE = "Not now"
UPDATE_RESTART_CHOICE = "Restart the TUI"
UPDATE_LATER_NOTICE = "This TUI keeps running the OMH it started with. To use {label}, {how}."
UPDATE_LATER_HOW = "quit and run `{command}`"
UPDATE_LATER_HOW_PLAIN = "quit and open the OMH TUI again"
RELAUNCH_AFTER_TURN = "The TUI restarts on {label} once this turn ends."
RELAUNCH_AFTER_GATEWAY = "The TUI restarts on {label} once Hermes' gateway is back."
RELAUNCH_AFTER_DRAFT = "The TUI restarts on {label} once what you typed is sent or cleared."
# A `/bg` or `/btw` answer still out does not hold a restart, since a task may never answer: it is said instead.
RELAUNCH_LOSES_SIDE_ANSWERS = "The answer of {tasks} will not show after the restart: Hermes sends it only to this TUI's view."
RELAUNCH_AFTER_WAIT = "The TUI restarts on {label} once the work this session waits on ends."
RELAUNCH_CANCELLED = "OMH went back to the version this TUI runs, so it does not restart."
RELAUNCH_FAILED = "The TUI could not ask omh to restart it. To use {label}, quit and run `{command}`."
RELAUNCH_FAREWELL = "omh: restarting the OMH TUI on {label}…"
# A TUI that leaves because its gateway is gone prints what was typed and never sent under its farewell (`_lose_gateway`).
UNSENT_ON_LEAVE = "omh: what you typed was not sent, so here it is:\n{text}"
# In a TUI `omh` relaunched for an update (`UPDATED_ENV`) whose shared gateway still runs the old OMH plugin code: one
# line, and no second question (the owner, 2026-11-16: an update asks one restart question, the TUI's own).
GATEWAY_UPDATE_NOTICE = (
    "Hermes' gateway still runs the OMH plugin code it started with; /gateway restart loads the new code."
)
WHATS_NEW_NONE_NOTICE = "There is no What's new written for v{version}."
WALLPAPER_KEPT_NOTICE = "Living wallpaper {state}, kept in {path}."
WALLPAPER_SESSION_NOTICE = "Living wallpaper {state} for this session; there is no OMH home to keep it in."
WALLPAPER_SAVE_FAILED_NOTICE = "Living wallpaper {state} for this session; it could not be saved to {path}: {error}"
WALLPAPER_ENV_NOTICE = "Living wallpaper kept {state}; OMH_TUI_WALLPAPER=0 holds it off in this terminal."
WALLPAPER_UNAVAILABLE_NOTICE = ("Living wallpaper kept {state}; it shows only at truecolor, on a terminal that reported "
                                "its background colour.")
WALLPAPER_USAGE_NOTICE = "Use /wallpaper on or /wallpaper off; /wallpaper alone switches it."
WALLPAPER_SIDE_NOTICE = ("Living wallpaper held off: /theme {mode} names a {mode} background on a {side} "
                         "terminal, whose text colour would not read on a {mode} ground; /theme auto shows it again.")
TIMESTAMPS_NOTICE = ("Turn clock times {state} for this TUI run; `display.timestamps: true` in Hermes' config.yaml "
                     "keeps them on at every launch.")
TIMESTAMPS_STATUS_NOTICE = ("Turn clock times are {state}; /timestamps on or off sets them for this TUI run, "
                            "`display.timestamps: true` in Hermes' config.yaml at every launch.")
TIMESTAMPS_USAGE_NOTICE = ("Use /timestamps on or /timestamps off; /timestamps alone switches them, /timestamps status "
                           "says which.")
LAUNCH_SESSION_NOTICE = "Launch look {name} for this session; there is no OMH home to keep it in."
LAUNCH_SAVE_FAILED_NOTICE = "Launch look {name} for this session; it could not be saved to {path}: {error}"
LAUNCH_SWATCH_STEPS = 6  # the colours a look's swatch shows in the /theme picker
# The composer after an approval's tell row: what is sent goes into the running turn as a steer (`App._tell`).
TELL_PLACEHOLDER = "tell Hermes what to do instead"
TELL_SAY = (
    "↪ tell Hermes what to do instead · enter sends · esc cancels",
    "↪ tell Hermes what to do instead · esc cancels",
    "↪ tell Hermes · esc cancels",
    "↪ tell · esc",
)
BARE_HERMES_NOTE = "Bare `hermes` opens Hermes' own terminal."

# The context figure turns warn, then bad, on the info line.
CONTEXT_WARN_PERCENT = 80
CONTEXT_BAD_PERCENT = 95
# The info line's context gauge (owner, 2026-10-30): `ctx ━━━━──────── 37% 74k/200k`.
CONTEXT_GAUGE_CELLS = 12
CONTEXT_GAUGE_FILLED = "━"
CONTEXT_GAUGE_EMPTY = "─"

# What `/theme auto|light|dark` measures the roles against: the background the terminal reported (auto), or a
# light or a dark one whatever it reported.
BACKGROUND_AUTO = "auto"
BACKGROUND_LIGHT = "light"
BACKGROUND_DARK = "dark"
BACKGROUND_MODES = (BACKGROUND_AUTO, BACKGROUND_LIGHT, BACKGROUND_DARK)

STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_WAITING = "waiting on you"
WAIT_SHOWN_SECONDS = 60.0  # a framed clarify question's key row says how long it waited from this on
# What each state is in herdr's agent list, when the TUI runs in a herdr pane (`herdr.py`).
HERDR_STATES = {STATE_IDLE: "idle", STATE_RUNNING: "working", STATE_WAITING: "blocked"}
WAITING_GLYPH = "? "  # in place of the spinner while a question waits on the person
# The working row's words while the turn waits on the person, by the open slot's method; any other slot says
# STATE_WAITING. The title and herdr keep STATE_WAITING (`blocked`) for all of them.
WAITING_APPROVAL = "waiting for your approval"
WAITING_ANSWER = "waiting for your answer"

# The prompts waiting for the running turn are drawn in the chat, where a sent prompt is, above the working row: each
# on the prompt band, dim, its images under it, as Claude Code draws a queued message (owner, 2026-11-21: never as a
# `⧗` row over the composer). At most QUEUE_ROWS are drawn and `+N more` counts the rest. The row under the oldest
# says what the person can do with it: the key that sends it into the turn now (`session.redirect`, or a cut-in for
# one with images), Ctrl+Enter where the terminal tells it from Enter, else Ctrl+J; and Up, which takes it back.
QUEUE_GLYPH = "⧗ "  # only the width the rows under the composer line up with (`_image_wait_line`)
PAUSED_QUEUE_NOTICE = "Hermes paused this session after a lost turn. Run /queue to see how to recover it."
QUEUE_CONTROLS_SHARED_ONLY = (
    "/queue cancel and /queue discard act on inputs a shared Hermes gateway holds. This session has none: "
    "edit a line queued here with ↑."
)
SEND_NOW_HINT = "Queued · {key} to send now · ↑ to edit"
# The Hermes commands whose reply may be a template that marks its values (`OUTPUT_MARKED`): /title answers from
# `gateway/slash_commands_session.py::_handle_title_command` (Hermes bf0203a794, :976-996), whose lines
# `transcript.TITLE_MARKS` names; only a line of such a shape is drawn marked. Every other reply (a quick command's
# stdout, /history, /status, /tools, /usage) is data, shown as it is.
MARKED_REPLIES = frozenset({"title"})
SEND_NOW_KEYS = ("ctrl+j", "ctrl+enter")  # by `App.keyboard_protocol`
# After the person interrupts a turn the queue does not go on by itself: what Up would take back goes back into the
# composer, and what it would not (a queued `!` line and what follows it) stays queued, held, until the next prompt
# the person sends starts a turn, or Up takes it back.
QUEUE_BACK_NOTICE = "{why}: what you queued is back in the composer, not sent."
# The same while the draft is set aside behind a field (the tell row's, a question's answer): that is where it went.
QUEUE_BACK_HIDDEN_NOTICE = "{why}: what you queued is in your draft, which comes back when this field closes; not sent."
QUEUE_HELD_NOTICE = "{why}: what you queued waits, not sent, until your next prompt; ↑ takes it back."
INTERRUPTED_WHY = "Interrupted"
# A turn Hermes interrupted itself (`Transcript.hermes_interrupted`; a sleep past the session's turn lease, its liveness
# watchdog) goes on by itself: after AUTO_CONTINUE_SECONDS, in which Esc cancels, the TUI sends the `continue` the
# notice asks the person for, as typed. At most AUTO_CONTINUE_LIMIT times between two prompts of the person's own.
AUTO_CONTINUE_TEXT = "continue"
AUTO_CONTINUE_SECONDS = 3.0
# A turn end that leaves the queue to what Hermes runs next (`_turn_ended`) waits this long for that turn's
# `message.start`; without one the queue goes on (`_drain_when_hermes_next_missed`).
HERMES_NEXT_TURN_SECONDS = 5.0
AUTO_CONTINUE_LIMIT = 2
AUTO_CONTINUE_HELD_NOTICE = "Not resumed: {why}; send `continue` to go on."
AUTO_CONTINUE_ESCAPED = "Esc"
AUTO_CONTINUE_DRAFTED = "you typed a draft"
AUTO_CONTINUE_QUEUED = "a line is queued"
AUTO_CONTINUE_ASKED = "a question or picker is open"
AUTO_CONTINUE_SENT = "you sent a line"
AUTO_CONTINUE_LEFT = "the session changed"
AUTO_CONTINUE_UNSENT = "it did not go out"
# A session resumed (`omh --resume <id>`, `/resume`, the session picker) with work left goes on the same way: the row
# says why, and after AUTO_CONTINUE_SECONDS, in which Esc cancels, the same `continue` goes (`_offer_resume_continue`).
RESUME_CONTINUE_NOTICE = "Resuming: {why}; sending `continue` in {seconds} s · Esc cancels"
RESUME_NOT_SENT_NOTICE = "Reopened for the update: {why}. Nothing was sent; send `continue` to go on."
RESUME_WHY_INTERRUPTED = "Hermes interrupted its last turn"
RESUME_WHY_RUN = {  # `dag_open_run_nudge.RESUMABLE_REASONS`; {count} nodes of run {run}
    "returned": "DAG run {run} has {count} {nodes} back to settle",
    "lost": "DAG run {run} has {count} {nodes} a restart ended",
    "parked_due": "DAG run {run} has {count} parked {nodes} due",
    "out_no_child": "DAG run {run} has {count} {nodes} out with no child",
    "ready_idle": "DAG run {run} has {count} ready {nodes}",
}
RESPAWNED_WHY = "The Hermes gateway was restarted"
# Gateway crash recovery, bounded as Hermes' own TUI bounds it (ui-tui `app/gatewayRecovery.ts`): at most
# RESPAWN_LIMIT respawns in a sliding RESPAWN_WINDOW_SECONDS, each resuming the session that was open. Past that,
# or with no stored session to resume, the TUI leaves as it would without recovery.
RESPAWN_LIMIT = 3
RESPAWN_WINDOW_SECONDS = 60.0
# A respawn runs inside one loop step, so keys wait while the new gateway starts. Hermes' own TUI reports a gateway
# that sent no `gateway.ready` after 15 s (ui-tui `gatewayClient.ts` STARTUP_TIMEOUT_MS), and a gateway started again
# moments after the first one is warm, so an attempt gives up after that long, not the first start's minute. Hermes'
# TUI takes the time from STARTUP_TIMEOUT_ENV when it is set (milliseconds, at least 5 s, unset or 0 the default), and
# so does a respawn here (`respawn_ready_seconds`).
RESPAWN_READY_SECONDS = 15.0
STARTUP_TIMEOUT_ENV = "HERMES_TUI_STARTUP_TIMEOUT_MS"
STARTUP_TIMEOUT_MIN_SECONDS = 5.0
RESPAWN_NOTICE = (
    "{reason}: starting it again and resuming session {session} ({attempt} of {limit} in {window:g} s); "
    "you can keep typing, Enter waits until it is back, and ctrl+c leaves."
)
RESPAWNED_NOTICE = "Resumed session {session} on a new Hermes gateway."
RESPAWN_LEFT_REASON = "you left while the Hermes gateway was starting again"
API_KEY_ENTRY_CANCELLED_RECONNECT_NOTICE = "Gateway reconnected — API key entry was cancelled for safety."
API_KEY_ENTRY_CANCELLED_LOST_NOTICE = "Gateway disconnected — API key entry was cancelled for safety."
# Why a TUI that returned by itself still ended its session `dropped` (`App.end_reason`, `_record_session_end`): the
# gateway was lost under it (`_lose_gateway`), not left by the person, so a reopen may run the session again.
GATEWAY_LOST_END = "gateway_lost"
DROPPING_END_REASONS = frozenset({GATEWAY_LOST_END})
LEAVE_CHARS = ("c", "d")  # with Ctrl, read while a respawn waits: the person leaves (`App._respawn_cancel`)
TURN_LOST_NOTICE = "The running turn was lost when the Hermes gateway exited; it was not sent again."
# `/gateway restart` (`gateway_restart.py`): Hermes' own `hermes gateway restart`, run once the person confirms it in
# the slot, then the session reattached on the gateway that comes back. While it runs, a respawn waits for it, however
# long: the gateway is meant to go away, a service-run one only after letting running work finish (up to Hermes'
# `restart_after_turn_timeout`, 30 min by default), and a respawn started meanwhile would race Hermes' own start of the
# new one. Past GATEWAY_RESTART_SECONDS the TUI says it still waits, once; it never stops the command. Once the
# command ended, a gateway not answering yet is tried again each LAUNCH_RETRY_SECONDS for GATEWAY_REATTACH_SECONDS,
# outside the crash respawn's limit.
GATEWAY_RESTART_ARG = "restart"
GATEWAY_RESTART_SECONDS = 180.0
GATEWAY_REATTACH_SECONDS = 60.0
GATEWAY_RESTART_QUESTION = "Restart Hermes' gateway?"
GATEWAY_RESTART_CHOICE = "Restart"
# The TUI's own runtime (the default; `tui/own_runtime.py`): a gateway with no bot on it, which the restart stops;
# Hermes starts a fresh one, on the OMH generation installed now, when the TUI reattaches.
GATEWAY_OWN_RUNTIME_LEAD = "This TUI runs on its own Hermes runtime; the bots' gateway is not touched."
GATEWAY_OWN_RUNTIME_CHOICE = "Restart this TUI's runtime — loads new OMH code; no bot reconnects"
# A named profile the shared gateway serves: Hermes' restart of that profile alone, or of the whole gateway.
# Hermes re-serves the profile without waiting (`unserve_profile` does not drain), so its running turns stop at once.
GATEWAY_PROFILE_CHOICE = (
    "Restart this profile ({profile}) — its running turns stop now; only {profile} reconnects; no new OMH code"
)
GATEWAY_WHOLE_CHOICE = "Restart the whole gateway — every profile and bot reconnects; loads new OMH code"
GATEWAY_CANCEL_CHOICE = "Cancel"
GATEWAY_RESTART_CANCELLED = "Hermes' gateway was not restarted."


def gateway_restart_choices(profile: str, *, own: bool = False) -> tuple[str, ...]:
    """The answers `/gateway restart` offers: on the TUI's own runtime, its restart alone; for a named profile the
    shared gateway serves, that profile alone or the whole gateway; else the one restart. Cancel last."""
    if own:
        return (GATEWAY_OWN_RUNTIME_CHOICE, GATEWAY_CANCEL_CHOICE)
    if profile:
        return (GATEWAY_PROFILE_CHOICE.format(profile=profile), GATEWAY_WHOLE_CHOICE, GATEWAY_CANCEL_CHOICE)
    return (GATEWAY_RESTART_CHOICE, GATEWAY_CANCEL_CHOICE)
GATEWAY_RESTART_STDIO = (
    "/gateway restart restarts Hermes' shared gateway, and this session runs on Hermes' stdio entry in a process of "
    "its own; run `{command}` in a terminal for the messaging gateway."
)
GATEWAY_RESTART_UNREATTACHABLE = (
    "/gateway restart cannot reattach this screen to its session afterwards; run `{command}` in a terminal, "
    "then resume the session."
)
GATEWAY_RESTART_ALREADY = "Hermes' gateway is already restarting."
GATEWAY_RESTART_STARTED = "Restarting Hermes' gateway (`{command}`); this session reattaches once it is back."
GATEWAY_RESTART_FAILED = (
    "Hermes' gateway restart failed ({why}), so the gateway may not have restarted; run `{command}` in a terminal."
)
GATEWAY_RESTART_SLOW = (
    "Hermes' gateway restart is still running after {seconds:g} s, likely letting running work finish first; this "
    "screen reattaches once it ends. `hermes gateway status` shows where it is."
)
GATEWAY_RESTARTED_REASON = "Hermes' gateway restarted"
GATEWAY_REATTACHING_NOTICE = (
    "Hermes' gateway restarted: reattaching to session {session}; you can keep typing, Enter waits until it is back, "
    "and ctrl+c leaves."
)
GATEWAY_REATTACHED_NOTICE = "Hermes' gateway is back: reattached to session {session}."
GATEWAY_PROFILE_REATTACHED_NOTICE = "Reattached to session {session} after Hermes restarted profile {profile}."
GATEWAY_SAME_OWNER_NOTICE = (
    "Reattached to session {session}; Hermes' restart command finished, but the session's gateway owner is "
    "unchanged, so the gateway process may not have restarted (`hermes gateway status`)."
)
GATEWAY_UNKNOWN_OWNER_NOTICE = (
    "Reattached to session {session}; Hermes' restart command finished, but the gateway named no owner epoch, so "
    "this screen cannot tell whether it restarted (`hermes gateway status`)."
)
GATEWAY_NOW_RUNS_NOTICE = "Hermes' gateway now runs OMH {version}."
GATEWAY_NEW_PLUGIN = "the updated plugin"
GATEWAY_REATTACH_GAVE_UP = "Hermes' gateway did not come back within {seconds:g} s of its restart ({error})"
GATEWAY_RESTART_HELD_NOTICE = (
    "Hermes' gateway is restarting: what you sent is back in the composer, not sent; Esc or Ctrl+C still interrupts "
    "the running turn, and /stop goes."
)
GATEWAY_RESTARTING_SAY = ("restarting Hermes' gateway… {seconds}s", "restarting gateway… {seconds}s")
# A restart this screen did not ask for: `hermes gateway restart` in another terminal, `omh update`, a service manager,
# another screen's `/gateway restart` (`App._external_restart`). Told by the gateway's record (`gateway_state.json`,
# `record_verdict`: a restart asked, or a live process starting) or by the attach child's exit 69 (Hermes says the
# gateway is starting or draining, or its socket is not answering yet). The screen waits instead of spending the crash
# respawn's three tries in a second: while the record says a live process drains for a restart, a try goes every
# GATEWAY_REATTACH_MAX_PAUSE_SECONDS (Hermes' after-turn wait admits a client to answer a parked question; otherwise
# the child gets 69, and Hermes never starts a gateway beside a draining one) and the wait lasts as long as the drain,
# at most Hermes' `restart_after_turn_timeout` past the drop plus GATEWAY_EXTERNAL_REATTACH_SECONDS; otherwise tries
# pause 1, 2, 4, then GATEWAY_REATTACH_MAX_PAUSE_SECONDS, for GATEWAY_EXTERNAL_REATTACH_SECONDS. A try that fails any
# other way, or a resume the gateway refuses, spends one of the crash respawn's RESPAWN_LIMIT, so a refusal still ends
# the wait fast. A record saying the new one failed to start ends it at once. A record saying the gateway was stopped
# (no restart asked) is watched, with no try, for GATEWAY_STOP_WATCH_SECONDS: Hermes' own `hermes gateway restart`
# where no service runs the gateway stops it as `hermes gateway stop` does (a planned SIGTERM, `restart_requested`
# false) and starts the new one seconds later, so only a new live record tells the two apart. A new live record goes on
# as a restart run elsewhere; a record still stopped at the end ends the screen, and no try ever starts a gateway the
# person stopped.
GATEWAY_EXTERNAL_REATTACH_SECONDS = 150.0
GATEWAY_STOP_WATCH_SECONDS = 30.0
GATEWAY_STOP_WATCH_PAUSE_SECONDS = 1.0
GATEWAY_STOP_WATCH_NOTICE = (
    "Hermes' gateway stopped: waiting up to {seconds:g} s in case it is restarting, then reattaching to session "
    "{session}; you can keep typing, and ctrl+c leaves."
)
GATEWAY_REATTACH_MAX_PAUSE_SECONDS = 5.0
GATEWAY_EXTERNAL_REATTACHING_NOTICE = (
    "Hermes' gateway is restarting: reattaching to session {session} once it is back; you can keep typing, Enter "
    "waits until then, and ctrl+c leaves."
)
GATEWAY_EXTERNAL_GAVE_UP = "Hermes' gateway did not come back within {seconds:g} s ({error})"
GATEWAY_STOPPED_REASON = "Hermes' gateway is stopped; `hermes gateway start` starts it again"
GATEWAY_START_FAILED_REASON = "the new Hermes gateway did not start ({why})"
GATEWAY_REATTACH_SAY = ("Hermes' gateway is restarting… {elapsed} · ctrl+c leaves", "gateway restarting… {elapsed}")
# `gateway_state.json` `gateway_state`: letting running work finish, ended, a start that failed, a start under way.
DRAINING, STOPPED, STARTUP_FAILED, STARTING = "draining", "stopped", "startup_failed", "starting"
# What a gateway's record says of a drop (`record_verdict`).
RECORD_RESTARTING, RECORD_STOPPED, RECORD_FAILED = "restarting", "stopped", "failed"


def record_verdict(gateway: Gateway | None, seen: float | None = None) -> str:
    """What the record of the gateway serving the session says of a drop: `restarting` (a restart asked, Hermes'
    `restart_requested`, while it runs, drains or once it stopped; or a live process starting), `stopped` (stopped or
    draining to stop with no restart asked: Hermes' "shutdown"), `failed` (a start that failed, recorded after `seen`,
    the record's `updated` at the drop), or "" when it says nothing either way."""
    if gateway is None:
        return ""
    if gateway.restart_requested and (gateway.live or gateway.state in (DRAINING, STOPPED)):
        return RECORD_RESTARTING
    if gateway.live and gateway.state == STARTING:
        return RECORD_RESTARTING
    if gateway.state == STOPPED or (gateway.live and gateway.state == DRAINING):
        return RECORD_STOPPED
    if (not gateway.live and gateway.state == STARTUP_FAILED and gateway.updated is not None
            and (seen is None or gateway.updated > seen)):
        return RECORD_FAILED
    return ""
# What may still go while Hermes' gateway restarts: the stop of the running turn (the attach child answers it), and
# the TUI's own commands except the ones that call the gateway.
GATEWAY_RESTART_PASSES = frozenset({"stop"})
GATEWAY_RESTART_HELD_LOCAL = frozenset({"gateway", "new", "sessions", "steer", "model", "effort", "reasoning", "yolo",
                                        "reload-skills", "topup", "export", "rewind", "image", "paste"})
# The attach child's connection to Hermes' shared gateway ended (`gateway_attach.relay` exits 1): the gateway may still
# be running the session's turn, so a respawn resumes the session and reads whether it still runs before saying more.
CONNECTION_DROPPED_REASON = "the connection to Hermes' gateway dropped"
TURN_MAY_RUN = "; the turn may still be running"
RECONNECTED_NOTICE = "Reconnected to Hermes' gateway and resumed session {session}."
RECONNECTED_WHY = "The connection to Hermes' gateway dropped"
# The turn on a shared gateway that this screen stopped hearing from: the resume says it is over, or the TUI leaves.
TURN_ENDED_UNSEEN_NOTICE = (
    "The running turn ended while this screen was not receiving Hermes' events, so how it ended is not shown here."
)
TURN_LEFT_RUNNING_NOTICE = "This screen lost the running turn; Hermes may still be running it."
# `session.replay_gap`: the shared gateway dropped this screen's subscription for falling behind and resumed nothing.
REPLAY_GAP_REFUSED_NOTICE = (
    "Hermes stopped sending this session's events to this screen and did not resume it ({reason}); "
    "what it does next does not show here."
)
REPLAY_GAP_WHY = "Hermes stopped sending this session's events"
TURN_MOVED_NOTICE = "Hermes moved this session to {session}; what the running turn did before that does not show here."
REPLAY_GAP_UNANSWERED = "no answer in {seconds:g} s"
# The admission a resume's `pending` rows list that makes the turn live besides `running`: a started one, as Hermes'
# own TUI reads busy (ui-tui `submissionCore.ts`). Never a queued one: Hermes holds a queue behind an `unknown` head
# (a turn it lost) until someone settles that head (`gateway/session_authority.py`), so a queued row may never start.
LIVE_ADMISSIONS = frozenset({"started"})
# During a turn, the working row says how long nothing has come from the gateway, past this long, except while a tool
# runs: Hermes sends nothing between a terminal tool's start and its end, however long it takes. Only said, never acted
# on. Unlike Hermes' own TUI, which pings the gateway and counts from the last answer (`json-rpc-channel.ts`), this
# counts from the last thing the gateway sent, so it can only say how long it has been quiet, not that it is gone.
GATEWAY_SILENCE_SECONDS = 45.0
GATEWAY_SILENCE = "no word from Hermes' gateway for {seconds} s"
# A launch's `--resume` that Hermes refused as itself (not drift): said, and no other TUI opens a new session instead.
RESUME_REFUSED_AT_LAUNCH = (
    "omh: Hermes refused to resume session {session} ({code}: {message}).{sentence} Nothing was opened in its place."
)
# What a launch says for a refusal whose in-session sentence would send the person to `hermes --tui`, which answers
# the same refusal by opening a new session (Hermes #143907).
LAUNCH_RESUME_SENTENCES = {
    "permission_denied": (
        "Hermes does not let this connection open that session: open it where it was started "
        "(Hermes Desktop or the WebUI)."
    ),
}
QUESTION_LOST_NOTICE = "Hermes' {method} request closed unanswered: the gateway that asked has exited."
# Between the interrupt key and the end of the turn, the working row says so in place of the spinner.
INTERRUPTING = "interrupting…"

# Hermes answers `redirected` when the running turn has the text now: its row reads as any prompt you sent at once.
# It answers `queued` both when the running turn holds the steer (until its next tool call; `session.steer` only)
# and when it queues the text as the next prompt because the turn is still being built or it is compressing the
# context; the transcript's steer's dim prompt row above the working row is true of both, until a tool finishes or
# the turn ends and it reads as any prompt you sent. A steer it refuses says what became of the text instead.
STEER_REFUSED_OUTCOME = "{fallback} — Hermes refused the steer ({reason})"
STEER_FALLBACK_QUEUED = "queued"  # a turn still runs: the text waits in the TUI's queue for it to end
STEER_FALLBACK_SENT = "sent as a prompt"
STEER_FALLBACK_HEAD = "back at the head of the queue"  # a sent-now steer: the line it was, in its place
# A sent-now steer Hermes took but had not read when the turn stopped: Hermes dropped it, so its line is queued again.
SENT_NOW_DROPPED_OUTCOME = "back in the queue — the turn stopped before Hermes read it"
SENT_NOW_DROPPED_NOTICE = "The turn stopped before Hermes read {count} prompt{s} you sent now; back in the queue."
# A typed steer Hermes took but had not read when the turn stopped: dropped with the turn.
STEER_DROPPED_OUTCOME = "not read — the turn stopped first"
# A sent-now steer Hermes refused after the turn it was meant for ended and the next one started: queued again, it
# would run after a prompt sent later, so it goes back to the person instead.
STEER_FALLBACK_COMPOSER = "back in the composer"
SENT_NOW_LATE_NOTICE = (
    "Hermes refused a prompt you sent now after its turn had ended and the next one started; it is back in the "
    "composer, not sent."
)
STEER_REJECTED_REASON = "its turn had ended"  # Hermes' `rejected`: the agent was idle
# A steer with no answer is no refusal: Hermes may have taken it, so its text is never sent again but given back.
STEER_UNANSWERED_OUTCOME = "back in the composer — Hermes did not answer the steer in {seconds:g} s"
# One the gateway exited without answering is given back the same way, at once, as the respawn starts.
STEER_LOST_OUTCOME = "back in the composer — the Hermes gateway exited before it answered"
TELL_LOST_NOTICE = (
    "The Hermes gateway exited while you were telling it what to do instead; "
    "what you typed is back in the composer, not sent."
)
STEER_LOST_NOTICE = (
    "The Hermes gateway exited before it answered {count} steer{s}; the text is back in the composer, not sent again."
)
# What an approval's answer reads as in the transcript, and its colour: allowed in green, denied in red.
APPROVAL_OUTCOMES = {
    "once": ("allowed once", NOTICE_OK),
    "session": ("allowed for this session", NOTICE_OK),
    "always": ("always allow sent (Hermes saves it)", NOTICE_OK),  # the TUI sees the choice go, not the save
    "deny": ("denied", NOTICE_ERROR),
}
STEER_USAGE = "Usage: /steer <text to add to the running turn>"
STEER_LEFT_NOTICE = (
    "Hermes answered a steer after you left its session. "
    "Its text is back in the composer and was not sent to this one."
)
STEER_LEFT_UNANSWERED_NOTICE = (
    "Hermes did not answer a steer in {seconds:g} s, and you had left its session. "
    "Its text is back in the composer and was not sent to this one."
)

# On the way out while mouse reports may still be on their way (reporting on, or off for less than
# `keys.MOUSE_REPORT_SECONDS`): a cursor position request written after the off is answered after all of
# them (a terminal handles what it is sent in order), so input is read and dropped up to that answer,
# `ESC[<row>;<col>R`, instead of landing on the shell's prompt; for at most this long. The drain stops at
# the answer, so the bound costs nothing on a fast link and covers a round trip of up to a second.
EXIT_DRAIN_SECONDS = 1.0
CURSOR_POSITION_REQUEST = f"{CSI}6n"
# How long a call made from the loop is waited for: Hermes' own TUI gives every request 120 s
# (`HERMES_TUI_RPC_TIMEOUT_MS`), and a `subagent.tail` is asked again after `TAIL_ANSWER_SECONDS` anyway. Past
# it the call is forgotten (`App._expire_calls`) and an answer that still comes is dropped. Only the calls in
# QUIET_EXPIRY_METHODS, which a person never waits on, are forgotten without a notice.
CALL_ANSWER_SECONDS = 120.0
CALL_ANSWER_SECONDS_BY_METHOD = {"subagent.tail": TAIL_ANSWER_SECONDS}
QUIET_EXPIRY_METHODS = frozenset({"subagent.tail", "complete.path", "config.get", "image.render"})
CALL_EXPIRED_NOTICE = "Hermes has not answered {method} in {seconds:g} s; the OMH TUI stopped waiting for it."
CURSOR_REPORT_START = b"\x1b["
CURSOR_REPORT_FINAL = b"R"

# One BEL when a question opens, so a terminal in the background can flag the tab or bounce.
BELL = "\a"
QUESTION_ALERT_CHARS = 80  # the most of what Hermes asks that a question's notification says
BELL_ENV = "OMH_TUI_BELL"
BELL_OFF = "0"
# The living wallpaper (`wallpaper`): the launch look's ground as the terminal's background (OSC 11) and its scene
# moving in the blank cells, wherever the terminal reported its background at truecolor; `/wallpaper off` (kept under
# the OMH home) or OMH_TUI_WALLPAPER=0 turns it off, and the terminal's own background comes back at once.
WALLPAPER_ENV = "OMH_TUI_WALLPAPER"
WALLPAPER_OFF = "0"
# The main screen takes the mouse (`_screen_mouse`; the owner's decision of 2026-11-11, back from the one of 2026-11-06
# that left it to the terminal): a drag selects and copies without the rail and with the rows the TUI wrapped joined
# again; the wheel up hands the mouse to the terminal (`wheel_lent`), which scrolls its own scrollback, until the next
# key. OMH_TUI_MOUSE=0 leaves the wheel and selection to the terminal there: reports are asked for only while the
# agent list or the /theme picker takes clicks.
MOUSE_ENV = "OMH_TUI_MOUSE"
MOUSE_NATIVE = "0"
# A turn that ran this long ends with the terminal's attention signal (`attention_sequence`).
TURN_ALERT_SECONDS = 10.0
TURN_ALERT_TEXT = "Hermes finished a turn ({elapsed})"
# Terminals that show OSC 9 as a notification, and the TERM names whose form is OSC 777; elsewhere the bell.
OSC9_TERMINALS = frozenset({"iTerm.app", "WezTerm", "ghostty"})
OSC777_TERMS = ("foot", "rxvt")
# The terminal title (OSC 2), pushed onto xterm's title stack before the first one and popped on the way out.
TITLE_PUSH = f"{CSI}22;0t"
TITLE_POP = f"{CSI}23;0t"
# Every OSC string written here ends with ST, not BEL, so a BEL on the wire is only ever the bell itself.
STRING_TERMINATOR = "\x1b\\"
TITLE_SET = "\x1b]2;{}" + STRING_TERMINATOR
# The turn's progress (OSC 9;4): working (3, indeterminate) as the title's state turns running, done (0) as it leaves
# it, on change only. Written only where the terminal reads it as progress (`TERM_PROGRAM`, or Windows Terminal's or
# ConEmu's own variable); another terminal may print it. Inside omher the done is the turn end's signal: no bell.
PROGRESS_WORKING = "\x1b]9;4;3" + STRING_TERMINATOR
PROGRESS_DONE = "\x1b]9;4;0" + STRING_TERMINATOR
PROGRESS_TERMINALS = frozenset({"omher", "WezTerm", "ghostty", "iTerm.app"})
PROGRESS_ENV_MARKS = ("WT_SESSION", "ConEmuPID")
OMHER_TERMINAL = "omher"


def progress_understood(environ: Mapping[str, str]) -> bool:
    """Whether this terminal reads OSC 9;4 as progress: a `TERM_PROGRAM` that does, else Windows Terminal's or ConEmu's
    own variable, but only with no other `TERM_PROGRAM` named: VS Code or screen started inside Windows Terminal keeps
    `WT_SESSION`, and the terminal drawing the TUI is then that other one."""
    program = environ.get("TERM_PROGRAM", "")
    if program in PROGRESS_TERMINALS:
        return True
    return not program and any(environ.get(mark) for mark in PROGRESS_ENV_MARKS)


# The turn's state as an OSC 7501 Program Status report (`state=<word>:app=omh[:kind=<kind>]`, pairs joined by `:`):
# herdr-core, the terminal core behind the Herdr app, counts a pane as an agent only from these reports, and Herdr
# rings and posts its notice when one says `done` while the person looks elsewhere. `herdr.py`'s `herdr pane
# report-agent` reaches only the older herdr CLI (`HERDR_ENV`/`HERDR_PANE_ID`), which herdr-core does not set. Written
# where herdr-core runs the pane (`HC_TERMINAL_ID`), anywhere with OMH_TUI_PROGRAM_STATUS=1, never with =0; on change
# only, and `state=clear` on the way out (and on a stop) so the pane back at its shell is no agent.
PROGRAM_STATUS_ENV = "OMH_TUI_PROGRAM_STATUS"
PROGRAM_STATUS_MARK = "HC_TERMINAL_ID"
PROGRAM_STATUS_CLEAR = "\x1b]7501;state=clear" + STRING_TERMINATOR
# What a request waits on, by its method: an approval is permission, a password or a secret is auth, else a question.
PROGRAM_STATUS_KINDS = {"approval": "permission", "sudo": "auth", "secret": "auth"}


def program_status_understood(environ: Mapping[str, str]) -> bool:
    """Whether to write OSC 7501: OMH_TUI_PROGRAM_STATUS says so (1 on, 0 off), else a herdr-core pane's variable."""
    chosen = environ.get(PROGRAM_STATUS_ENV, "")
    if chosen in ("0", "1"):
        return chosen == "1"
    return bool(environ.get(PROGRAM_STATUS_MARK))


def program_status_sequence(word: str, kind: str = "") -> str:
    """One OSC 7501 report from app `omh`: `working`, `blocked` (with what it waits on) or `done`; never a msg."""
    tail = f":kind={kind}" if word == "blocked" and kind else ""
    return f"\x1b]7501;state={word}:app=omh{tail}" + STRING_TERMINATOR


TITLE_DEFAULT = "Hermes"
TITLE_CHARS = 80
# How many earlier sessions of this launch `omh`'s session file names (`opened`), newest kept.
OPENED_IDS_KEPT = 16
INFO_TITLE_CELLS = 24  # the session title at the head of the info line's right side, cut with `…` past this

# What a session id and a profile name have to look like before a farewell names them in a command to type back
# (Hermes' ids are `YYYYMMDD_HHMMSS_<hex>` or `local-<hex>`; its profile rule is `hermes_cli/profiles.py`'s).
RESUMABLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
PROFILE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
EXIT_HINT = "ctrl+c again to exit"  # on the info line while a second Ctrl+C would exit
INTERRUPT_HINT = "esc to interrupt"
# With vim mode on, Esc in NORMAL only arms the interrupt and a second sends it; in INSERT, Esc is NORMAL first.
VIM_INTERRUPT_HINT = "esc esc to interrupt"
OSC52_COPY = "\x1b]52;c;{}\x07"
# What a drag copied, on the pager footer's last row, or on the main screen the notice row above the composer, for
# COPY_NOTE_SECONDS. A copy that went out as OSC 52 to a terminal not known to honour it says it was sent, never that
# it was copied: no terminal answers one.
COPY_NOTE_SECONDS = 2.0
COPIED_NOTE = "copied {count} chars to clipboard"
COPY_SENT_NOTE = "copy sent ({why})"
# On the notice row when a selection on the main screen went because the rows under it changed (`_keep_selection_true`).
SELECTION_DROPPED_NOTE = "selection dropped: text moved"
OSC52_UNCONFIRMED = "terminal may not support OSC 52"
OSC52_IN_TMUX = "tmux passes it on only with set-clipboard on"
COPY_DROPPED_NOTE = "not copied ({why})"  # a copy herdr drops (`clipboard.HERDR_TOO_LARGE`), written all the same
# The completion menu's name column: at least this wide, wider for the longest name it lists (OMH skills are
# `omh-*` and `ulw-*` slugs) up to half the terminal; a name longer than that pushes only its own summary.
MENU_NAME_CELLS = 16
SESSION_LIST_LIMIT = 100  # visible rows per picker page; Ctrl+G extends the search to older pages
MAX_ACTIVE_LIST_PROFILES = 16  # cap sibling profile `session.active_list` probes per shared-gateway /sessions open
LOCAL_RESUME_PAGE_LIMIT = 5  # Ctrl+G can still load more
LOCAL_RESUME_WAIT_SECONDS = 4.0  # one budget for the whole lookup; then show read-only history
# The launcher resume picker has no echo; until Hermes answers, its loading row stands where the picker opens.
SESSIONS_LOADING_LINE = "Loading sessions…"
# Hermes lists the gateway profile's own store, newest first, and leaves archived, hidden (Bot Mode) and internal
# (kanban, one-shot, tool) sessions out (`tui_gateway/methods_session.py` `_listing_rows`).
SESSIONS_EMPTY_NOTICE = (
    "Hermes has no stored sessions to switch to; its list leaves out archived, hidden and kanban, one-shot or tool "
    "sessions."
)
SESSIONS_REFUSED_NOTICE = "Hermes did not list the stored sessions: {reason}."
# A rename or delete from the session picker answered once the picker had closed: said beside what runs.
SESSION_RENAMED_NOTICE = "Renamed session {session} to {title}."
SESSION_DELETED_NOTICE = "Deleted session {session}."
# On the picker's row when Hermes answered a rename or delete with nothing that says it was done.
SESSION_EDIT_UNCONFIRMED = "Hermes did not say it was done"
SESSION_EDIT_READ_ONLY = "another runtime owns this session; its history is read-only here"
# Under a message of a read-only session's history that Hermes cut to its start (`truncated` on the row).
TRANSCRIPT_ROW_CUT = "… (Hermes sent only the start of this message)"
SESSION_EDIT_UNANSWERED = "Hermes did not answer in {seconds:g} s"
SESSION_EDIT_NOT_SENT = "the OMH TUI did not send it"
SESSIONS_UNANSWERED_NOTICE = "Hermes did not answer the session list in {seconds:g} s; /resume asks again."
# While a switch (`/sessions <id>`, a pick, `/new`) waits on Hermes, under the queued prompts: a prompt sent then
# waits for the session it goes to (`App.switch_held`) and is sent there once it is live.
SWITCHING_LINE = "switching to {target}…"
# The loading row for one kind of list (`App._ask_list`); the others say `LIST_WAIT_LINE`.
LIST_WAIT_LINES = {"sessions": SESSIONS_LOADING_LINE}
NEW_SESSION_LINE = "starting a new session…"
SWITCH_HELD_SUFFIX = " · {count} prompt{s} wait{verb} for it"
# The prompts queued behind the old session's turn when the switch lands, and those held for a switch that did not.
QUEUE_BACK_SWITCH_NOTICE = (
    "{count} prompt{s} queued in the session you left went back to the composer; none was sent."
)
SWITCH_HELD_BACK_NOTICE = "The switch did not happen, so {count} prompt{s} held for it went back to the composer."
# A switch answered after a newer one: the session it opened is closed again.
STALE_SWITCH_NOTICE = "Closed session {session}, which opened after a newer switch."
# The owner's own refusal code (`attach/gateway_attach.py` REFUSED). Hermes' shared gateway answers it to a
# `session.resume` of a title, which it does not resolve, so `/sessions <title>` looks the title up after it.
RESUME_REFUSED = 4001
# What `/sessions <title>` says when the listed sessions hold no one session with that title: the picker opens
# filtered by it.
TITLE_SHARED_NOTICE = '{count} sessions are titled "{title}": pick one.'
TITLE_UNKNOWN_NOTICE = 'No session is titled "{title}": pick one, or change the filter.'
# The shapes of Hermes' session ids: a stored one (`20261028_101538_a1b2c3`) and a canonical local one
# (`local-` and hex, whole or as the 16-character hint). A typed target of that shape that no lookup finds is an id
# the owner refused, so its refusal is said rather than a title notice.
SESSION_ID_SHAPE = re.compile(r"\d{8}_\d{6}_[0-9a-f]+|local-[0-9a-f]{16,}")
# `complete.path` goes out once the `@` token has held still this long.
PATH_COMPLETE_DEBOUNCE_SECONDS = 0.12
# An image Hermes queued for a session the TUI has since left: the gateway holds it there, so no chip shows here.
ATTACH_LEFT_NOTICE = "Hermes queued {name} in the session you left, so it is not attached here."
# Ctrl+V found no image while the person had already sent: what they sent goes unchanged, the clipboard's text waits
CLIPBOARD_TEXT_HELD_NOTICE = "No image on the clipboard: its text is in the composer, not in what you sent."
# The most bytes of one image the TUI keeps for its token: what the gateway child stages at most (`gateway_attach`).
IMAGE_KEEP_BYTES = 20 * 1024 * 1024
# How long the echo of a prompt sent with images waits out of scrollback for their previews (`App._request_preview`)
# before it is printed with what it has.
PREVIEW_WAIT_SECONDS = 2.0
IMAGE_LABEL_NUMBERS = re.compile(r"\[Image #(\d+)\]")  # the numbers a resumed session's prompts already gave
IMAGE_ALREADY_NOTICE = "{label} is already this image, so it was not attached twice."
IMAGE_UNREADABLE_NOTICE = "{name} could not be read for its token (over 20 MB, or gone), so it is not attached."
IMAGE_NOT_SENT_NOTICE = "{label} did not go with the prompt: Hermes did not take it ({reason})."
IMAGES_KEPT_NOTICE = "{what} takes no image: {labels} stay in the composer for a prompt."
DETACH_FAILED_NOTICE = "Hermes did not let go of an image ({reason}); it may go with the next prompt."
# A prompt taken but not sent yet (its images were being staged) when the gateway or the session changed.
UNSENT_BACK_NOTICE = "{why}, so the prompt you sent did not go: it is back in the composer with its images."
UNSENT_BACK_RESPAWN = "Hermes' gateway restarted"
UNSENT_BACK_SWITCH = "The session changed"
# Under the queued prompts while a submit is held for the paste it was typed with, with the seconds from this on.
IMAGE_WAIT_LINE = "waiting for the image…"
IMAGE_WAIT_ELAPSED_SECONDS = 3.0
# In the same place while `/model`'s or `/rewind`'s list is on its way from Hermes.
LIST_WAIT_LINE = "waiting for Hermes…"
# The row a part of the frame that raised is drawn as (`App._drawn`), in the warning colour; /logs has its traceback.
FAULT_ROW = "{part} could not be drawn ({kind}); /logs has the traceback"
# Said once in the transcript, as a warning, the first time a background thread's exception goes to `faults`.
THREAD_FAULT_NOTICE = "A background thread raised; /logs has the traceback."
# Where the prompt that stages images stands (`App.claim`).
CLAIM_OPEN = "open"
CLAIM_STAGING = "staging"
CLAIM_SUBMITTED = "submitted"
CONNECTION_NOTICE = (
    "Hermes is waiting for an app connection, which only Hermes' Desktop app or `hermes --tui` can complete. "
    "Esc interrupts the turn."
)
# The events that show a submitted turn is one the TUI can follow: the first of them ends the drift watch
# (`App._watch_turn`). `session.info` and `session.usage` are left out: Hermes sends `session.info` after each
# `message.complete`, and on a session's first turn one also arrives after the prompt and before
# `message.start`, so it says nothing about whether this Hermes still sends the turn events the TUI reads.
TURN_PROGRESS_EVENTS = frozenset((*contract.TRANSCRIPT_EVENTS, *contract.SUBAGENT_EVENTS, "error"))
# Events of types the gateway contract does not declare that a submitted turn may bring, before any of
# TURN_PROGRESS_EVENTS, without a word; the next one shows UNKNOWN_EVENTS_NOTICE, unless every type the turn
# brought was named in an earlier notice of this run. Two, so one or two events of a new type that Hermes sends
# ahead of the usual ones say nothing.
UNKNOWN_EVENTS_BEFORE_NOTICE = 2
UNKNOWN_EVENT_NAME_CHARS = 40
UNKNOWN_EVENTS_NOTICE = (
    "This turn has brought no event the OMH TUI shows, only types it does not know ({types}), so Hermes may have "
    "changed its protocol; `omh doctor` shows the installed Hermes next to the one the TUI was built against. "
    "Esc interrupts the turn."
)
YOLO_NOTE = (
    "Hermes commands go to Hermes as you type them. /yolo on turns off Hermes' approval prompts for this session "
    "after confirmation, so the OMH TUI then has none to show; Shift+Tab cycles normal <-> plan and exits accept."
)
# The commands only Hermes' classic CLI runs, which completion leaves out (`slash.CLASSIC`).
CLASSIC_HELP = "Only Hermes' classic CLI (`hermes --cli`) runs {names}; typed here, Hermes says where to run each."
# The keys themselves are `shortcuts.SHORTCUTS`, drawn by `?` and /keys; /help only points there.
HELP_KEYS = "Keys: ? on an empty composer, or /keys, lists every key."
# What Enter does while a turn runs, whatever Hermes' `display.busy_input_mode` says (`App._run_slash`).
BUSY_HELP = (
    "During a turn, Enter steers typed text into the turn (or queues slash commands, ! lines, images, plan mode, "
    "and prompts behind queued lines); /stop, /steer, /queue, /btw, /bg and the commands about this terminal run at "
    "once. Esc (with a draft too, which stays) or /stop interrupts the turn."
)
MENU_ENGAGED_KEYS = ("↑↓/^N^P move · Tab/Enter take · Esc closes", "↑↓ move · Tab take · Esc", "Tab take · Esc")
MENU_MIDLINE_KEYS = ("↓/^N menu · Tab take · Esc", "↓ menu · Tab take · Esc", "Tab take · Esc")
STEER_NOW_SAY = ("Enter steers turn", "Enter steers")
QUEUE_ON_ENTER_SAY = ("Enter queues for turn end", "Enter queues")
QUEUE_PLAN_SAY = ("Enter queues in plan mode", "Enter queues")
TYPE_TO_STEER_SAY = ("Type to steer · /plan queues", "Type to steer")
SKILL_COMMANDS_NOTE = "{count} skill commands available: type / and part of a skill's name to find one."
# Hermes 6c61c3e27d's note for a skill whose name a built-in command takes (`agent/skill_commands.py`,
# `skill_command_collision_note`): the skill has no `/<name>` and runs as `/skill <name>`. `commands.catalog` joins
# the notes with "; " into its `warning`, and only when no discovery failed. `/help` lists them; no notice says them.
COLLISION_NOTE = re.compile(r"slash command /[^\s;]+ unavailable — name taken by built-in; use /skill [^;]+?(?=; slash command /|$)")
COLLISION_NOTES_HEADING = "Skills a built-in command's name takes:"
RELOAD_REFUSED_NOTICE = (
    "Hermes did not rescan its skills ({code}: {message}); a skill installed since the OMH TUI started runs as "
    "/<name> once it is restarted."
)
SETTINGS_REFUSED_NOTICE = (
    "Hermes did not send its settings ({code}: {message}), so the info line shows no effort from its config and "
    "the composer has no Vim mode."
)
CATALOG_REFUSED_NOTICE = (
    "Hermes did not send its command list ({code}: {message}), so completion and /help show only what the "
    "OMH TUI already knew; Hermes commands still run when typed."
)
GUIDE_KEY = "?"
# A notification's glyph by level, unless its text opens with a glyph of its own (Hermes writes most of them so).
NOTIFICATION_GLYPHS = {"info": "ℹ ", "warn": "⚠ ", "error": "✗ ", "success": "✓ "}
# What a refused call outside a command failed to do, in the words a person reads; the method and the JSON-RPC
# code stay out of the transcript. A refusal inside a command is Hermes' own words under the command's echo.
CALL_FAILED_PHRASES = {
    "prompt.submit": "take the prompt",
    "prompt.cancel": "cancel the queued input",
    "prompt.resolve_unknown": "settle the lost turn",
    "session.interrupt": "interrupt the turn",
    "image.detach": "remove the image",
    "slash.exec": "run the command",
    "command.dispatch": "run the command",
    "session.list": "list the stored sessions",
    "session.title": "rename the session",
    "session.project": "change the project",
    "session.delete": "delete the session",
}


class TerminalLike(Protocol):
    mouse_reporting: bool

    def __enter__(self) -> Any: ...
    def __exit__(self, *exc: object) -> Any: ...
    def size(self) -> tuple[int, int]: ...
    def query_background(self) -> tuple[str | None, bytes, int | None]: ...
    def query_cursor_row(self) -> tuple[bytes, int | None]: ...
    def resized(self) -> bool: ...
    def read(self, timeout: float, wake: int | None = None) -> bytes: ...
    def write(self, text: str) -> None: ...
    def set_mouse(self, enabled: bool, drag: bool = False) -> None: ...
    def set_cursor_shape(self, shape: str | None) -> None: ...
    def suspend(self) -> bool: ...


class PollerLike(Protocol):
    def start(self, wake: Callable[[], None] | None = None) -> None: ...
    def stop(self) -> None: ...
    def set_session(self, stored_id: str) -> None: ...
    def take(self) -> HudSnapshot | None: ...
    def refresh(self) -> int: ...
    def watch_tokens(self, session_ids: Sequence[str]) -> None: ...


@dataclass
class _DagResumeFence:
    """Replay and authority fence for an in-flight or deferred saved-DAG resume batch."""

    context: DagHistoryContext
    generation: int
    transcript: Transcript
    authority_epoch: object
    deferred: DagResumeSnapshot | None = None


@dataclass
class _Submission:
    """Join one local submit receipt to its message.start, whichever reaches the terminal first."""

    queued: bool
    admission_id: str = ""
    started_id: str | None = None  # None before a start, empty on legacy stdio
    accepted: bool | None = None  # None before the receipt
    paired: bool = False  # only a direct, local submission can acknowledge a shared checkpoint

    def receive(self, result: Mapping[str, Any], sid: str) -> None:
        status, ticket, ref = result.get("status"), result.get("admission_id"), result.get("ref")
        self.admission_id = ticket if isinstance(ticket, str) and ticket.strip() else ""
        # The owner acknowledges even an idle prompt as queued before it claims the turn. A receipt
        # alone is never a start, and a drained queue line does not qualify through this path.
        self.accepted = (
            (status in ("started", "streaming") or (
                status == contract.PROMPT_QUEUED and not self.queued and bool(self.admission_id)
            ))
            and (ref is None or (isinstance(ref, Mapping) and ref.get("session_id") == sid))
        )

    def rejected(self) -> bool:
        # Legacy stdio omits both IDs. A tagged start cannot belong to an untagged receipt.
        return self.accepted is False or (
            self.accepted is True and self.started_id is not None and self.started_id != self.admission_id
        )


@dataclass(frozen=True)
class _Pending:
    """A call sent from the loop: what to do with its result, and (optionally) with its error.

    `on_error` returns True when it handled the error; otherwise the error becomes a notice.
    """

    method: str
    on_result: Callable[[dict[str, Any]], None]
    on_error: Callable[[dict[str, Any]], bool] | None = None
    expires_at: float = math.inf  # on the app's clock: `_expire_calls` forgets the call then
    # The command it was made for (its handler, or the answer to one of its calls, was running): what its answer
    # says lands under that command's echo, which stays open until every call made for it is answered.
    command: CommandBlock | None = None
    # What an answer that never came settles, given the seconds it was waited for; None: a notice says so.
    on_expiry: Callable[[float], None] | None = None
    steer: SteerBlock | None = None  # the steer row it settles, given back at once if the gateway exits first
    seconds: float = CALL_ANSWER_SECONDS  # how long it is waited for, as its expiry notice says
    # A `/compress` call: Hermes' shared gateway serves this connection's calls one at a time, so every call sent
    # while it is out waits until the compression ends.
    compressing: bool = False
    # A session switch's call (`_switching`): what the row under the queue says while it is out, and which switch.
    switch: str = ""
    switch_seq: int = 0
    # A subagent view's open (`AgentViewMixin._open_agent`): a refusal of any kind, drift codes included (an older
    # Hermes rejects `lazy`), falls back on the agent's log instead of ending the session.
    watch: bool = False


@dataclass
class SentNow:
    """A queued prompt the send-now key steered into the turn and Hermes took, until the turn reads it."""

    line: QueuedLine
    block: SteerBlock


class CutIn(NamedTuple):
    """A prompt with images the send-now key sent while a turn ran (`App._cut_in`): the turn is stopped, `block` shows
    it above the working row meanwhile, and `line` goes as the next prompt the moment that turn ends."""

    line: QueuedLine
    block: SteerBlock


class SwitchHeld(NamedTuple):
    """What the person sent while a session switch was out (`App.switch_held`): submitted again, as sent, in the
    session the switch opens, or given back to the composer."""

    text: str
    shown: str = ""
    chips: tuple[tuple[str, str], ...] = ()
    images: tuple[Attachment, ...] = ()
    from_colon: bool = False
    is_command: bool | None = None
    typed: str = ""
    notice: str = ""


class QueuedLine(NamedTuple):
    """A line waiting for the running turn: what is sent, what the queue rows show, what Up puts back.

    `shell` says it is a `!` line the person sent, which runs with `shell.exec`; only `_shell_line` sets it, so
    a prompt whose text starts with `!` (a refused steer, a message Hermes composed) stays a prompt. `command` says
    it is a slash command sent during a turn (`_run_slash`), which runs as that command when it goes; `text` is
    then what was typed for it. `from_colon` says it came from the Vim NORMAL `:` command line (even after a
    command like `:skill` expanded into a prompt, or a busy `:steer` queued), so it is never given back to the
    composer.
    """

    text: str
    shown: str = ""  # "" shows `text`
    typed: str = ""  # "" puts `text` back
    shell: bool = False
    chips: tuple[tuple[str, str], ...] = ()  # the paste chips in `shown` (label, text), for Up to put back as chips
    notice: str = ""  # what the skill command that sent it said (Hermes' dispatch notice), shown under its row
    images: tuple[Attachment, ...] = ()  # the images it goes with, for Up to put back as tokens
    command: SlashInvocation | None = None
    from_colon: bool = False

    @property
    def alone(self) -> bool:
        """Whether Up takes it back on its own, never joined to another line: a `!` line, a colon-origin line, or a
        command the person typed (joined, a prompt would become its argument, or it a prompt's text)."""
        return self.shell or self.from_colon or (self.command is not None and not self.command.for_plan_mode)


@dataclass(frozen=True)
class Rewind:
    """A prompt picked to go back to: sending the composer truncates the session before `row_id`."""

    row_id: int
    ordinal: int
    before: tuple[dict[str, Any], ...]  # the history's messages before it: what the redraw shows above the new prompt


@dataclass
class GatewayRestart:
    """A confirmed `/gateway restart`: Hermes' command while it runs, then the reattach once it ended (`until` set)."""

    run: Any  # `gateway_restart.RestartRun`: `result()` is None until the command ended
    started: float  # on the app's clock
    command: str  # what the person runs in a terminal instead
    home: Path | None  # the home of the gateway's record, where its starts ledger and plugin bundle are
    stale: str | None  # `stale_bundle_version` before the restart: the OMH version the gateway had not loaded yet
    profile: str = ""  # the named profile Hermes restarts alone inside its shared gateway; "" for the whole gateway
    until: float | None = None  # the reattach's deadline, once Hermes' command finished
    output: tuple[str, ...] = ()  # the command's last lines, once it finished: said when the reattach cannot confirm
    slow_said: bool = False  # the one notice past GATEWAY_RESTART_SECONDS went
    external: bool = False  # a restart run elsewhere (`App._external_restart`): no command, `run` is None
    cap: float | None = None  # the latest a drain may stretch `until` to; None: no cap
    seen: float | None = None  # the record's `updated` at the drop: a failed start recorded later ends the wait


@dataclass(frozen=True)
class Notification:
    """One `notification.show` as the row above the composer shows it, until `expires_at` on the app's clock."""

    text: str
    level: str
    key: str
    expires_at: float = math.inf

    def style(self, theme: Theme) -> Style:
        return {"warn": theme.warn, "error": theme.error, "success": theme.ok}.get(self.level, theme.muted)

    def line(self, width: int, theme: Theme) -> Line:
        """The glyph (Hermes' own when the text opens with one) and the text, cut to `width`."""
        first = self.text[:1]
        own_glyph = bool(first) and not first.isalnum() and unicodedata.category(first)[0] in "SP"
        glyph = "" if own_glyph else NOTIFICATION_GLYPHS.get(self.level, NOTIFICATION_GLYPHS["info"])
        return truncate_line((Span(glyph + self.text, self.style(theme)),), width)


def notification_from(payload: Mapping[str, Any], now: float) -> Notification | None:
    """The row a `notification.show` payload shows; None without text. Only kind ttl expires, after `ttl_ms`."""
    text = " ".join(clean_text(as_text(payload.get(contract.NOTIFICATION_TEXT))).split())
    if not text:
        return None
    level = as_text(payload.get(contract.NOTIFICATION_LEVEL))
    ttl = payload.get(contract.NOTIFICATION_TTL_MS)
    expires_at = math.inf
    if as_text(payload.get(contract.NOTIFICATION_KIND)) == contract.NOTIFICATION_TTL_KIND and isinstance(ttl, int) \
            and not isinstance(ttl, bool) and ttl > 0:
        expires_at = now + ttl / 1000
    level = level if level in contract.NOTIFICATION_LEVELS else "info"
    return Notification(text, level, as_text(payload.get(contract.NOTIFICATION_KEY)), expires_at)


def reattach_pause_seconds(tries: int) -> float:
    """The pause after a reattach's `tries`-th try: 1 s, 2 s, 4 s, then `GATEWAY_REATTACH_MAX_PAUSE_SECONDS`."""
    return min(LAUNCH_RETRY_SECONDS * 2 ** max(min(tries, 8) - 1, 0), GATEWAY_REATTACH_MAX_PAUSE_SECONDS)


def respawn_ready_seconds(environ: Mapping[str, str]) -> float:
    """How long a respawned gateway may take to send `gateway.ready`: `STARTUP_TIMEOUT_ENV` read as Hermes' TUI reads
    it (`Math.max(5000, parseInt(value) || 15000)` ms), a whole number of milliseconds; anything else is the default."""
    try:
        milliseconds = int(environ.get(STARTUP_TIMEOUT_ENV, "").strip())
    except ValueError:
        milliseconds = 0
    return max(STARTUP_TIMEOUT_MIN_SECONDS, milliseconds / 1000 if milliseconds else RESPAWN_READY_SECONDS)


def goal_line(goal: Mapping[str, Any] | None, width: int, theme: Theme) -> Line | None:
    """Hermes' standing /goal on one row, worded as its Ink goal bar words it; None once it is done or cleared.

    `⊙ goal · 3/20 turns · <title>` while active; `⏳ goal parked · until 14:05
    · <reason> · 3/20 turns · <title>` (the time local, or `on session <id>`)
    while it waits on a barrier; `⏸ goal paused · <reason> · 3/20 turns ·
    <title>` while paused.
    """
    if not isinstance(goal, Mapping) or goal.get(contract.GOAL_STATUS) not in contract.GOAL_SHOWN_STATUSES:
        return None

    def whole(key: str) -> int:
        value = goal.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    def words(value: object) -> str:
        return " ".join(clean_text(as_text(value)).split())

    turns = f"{whole(contract.GOAL_TURNS_USED)}/{whole(contract.GOAL_MAX_TURNS)} turns"
    barrier = goal.get(contract.GOAL_WAIT_BARRIER) if goal.get(contract.GOAL_STATUS) == contract.GOAL_ACTIVE else None
    if isinstance(barrier, Mapping):
        until_at = barrier.get(contract.BARRIER_UNTIL_AT)
        if barrier.get(contract.BARRIER_TYPE) == contract.BARRIER_UNTIL and isinstance(until_at, int | float):
            wait = f"until {time.strftime('%H:%M', time.localtime(until_at))}"
        else:
            target = barrier.get(contract.BARRIER_TARGET)
            target_words = words(str(target)) if isinstance(target, str | int) else ""
            wait = f"on {words(barrier.get(contract.BARRIER_TYPE))} {target_words}"
        reason = words(barrier.get(contract.BARRIER_REASON))
        glyph, label, detail = "⏳", "goal parked", f"{wait}{f' · {reason}' if reason else ''} · {turns}"
    elif goal.get(contract.GOAL_STATUS) == contract.GOAL_PAUSED:
        reason = words(goal.get(contract.GOAL_PAUSED_REASON))
        glyph, label, detail = "⏸", "goal paused", f"{f'{reason} · ' if reason else ''}{turns}"
    else:
        glyph, label, detail = "⊙", "goal", turns
    line = (
        Span(f"{glyph} {label}", theme.running if glyph == "⊙" else theme.warn),  # an active goal runs
        Span(f" · {detail} · ", theme.muted),
        Span(words(goal.get(contract.GOAL_TITLE)), theme.text),
    )
    return truncate_line(line, width)


def goal_done_text(before: Mapping[str, Any] | None, goal: Mapping[str, Any] | None) -> str:
    """`goal done · 1h 20m · 7/20 turns · <title>` when a shown goal has just turned done, else "".

    The time is the goal's whole wall clock, from Hermes' own `created_at` to
    `updated_at`, so a goal that ran across many turns is not read off the
    last turn's `✻` line; it is left out when either stamp is missing or they
    run backwards. A goal first seen done (a resumed session) says nothing.
    """
    if not isinstance(before, Mapping) or before.get(contract.GOAL_STATUS) not in contract.GOAL_SHOWN_STATUSES:
        return ""
    if not isinstance(goal, Mapping) or goal.get(contract.GOAL_STATUS) != contract.GOAL_DONE:
        return ""

    def whole(key: str) -> int:
        value = goal.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    def stamp(key: str) -> float:
        value = goal.get(key)
        return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0

    started, ended = stamp(contract.GOAL_CREATED_AT), stamp(contract.GOAL_UPDATED_AT)
    took = elapsed_text(ended - started) if started > 0 and ended >= started else ""
    turns = f"{whole(contract.GOAL_TURNS_USED)}/{whole(contract.GOAL_MAX_TURNS)} turns"
    title = " ".join(clean_text(as_text(goal.get(contract.GOAL_TITLE))).split())
    return " · ".join(part for part in ("goal done", took, turns, title) if part)


def attention_sequence(environ: Mapping[str, str], message: str) -> str:
    """What asks for the person's attention on this terminal: OSC 9, OSC 777, or the bell, by its name."""
    text = clean_text(message)
    if terminal_name(environ) in OSC9_TERMINALS:
        return f"\x1b]9;{text}{STRING_TERMINATOR}"
    if environ.get("TERM", "").startswith(OSC777_TERMS):
        return f"\x1b]777;notify;OMH;{text}{STRING_TERMINATOR}"
    return BELL


def plain_sentence(message: str) -> str:
    """Hermes' message as a sentence: its first letter capitalised and a full stop when it ends without one."""
    text = message.strip() or "refused"
    text = text[:1].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else f"{text}."


def resumed_running(result: Mapping[str, Any]) -> bool:
    """Whether a create or resume answer has a turn running: `running`, or a `pending` admission Hermes has started
    (`LIVE_ADMISSIONS`); a queued one is not, until it starts."""
    pending = result.get("pending")
    rows = pending if isinstance(pending, list) else []
    return bool(result.get("running")) or any(
        isinstance(row, Mapping) and row.get("status") in LIVE_ADMISSIONS for row in rows
    )


def refusal_reason(error: Mapping[str, Any]) -> str:
    """A refusal's reason: the shared gateway's `data.reason`, else the message, which is the reason itself there."""
    data = error.get("data")
    reason = as_text(data.get("reason")) if isinstance(data, Mapping) else ""
    return reason or as_text(error.get("message")).strip()


def refusal_sentence(error: Mapping[str, Any]) -> str:
    """Explain known refusals, using Hermes' specific model diagnosis before the generic provider hint."""
    reason = refusal_reason(error)
    sentence = REFUSAL_SENTENCES.get(reason, "")
    data = error.get("data")
    detail = as_text(data.get("detail")).strip() if isinstance(data, Mapping) else ""
    if reason == "model_resolution_failed" and detail:
        return plain_sentence(detail)
    return f"{sentence} {plain_sentence(detail)}" if sentence and detail else sentence


# A resumed session's user rows Hermes wrote itself, not the person (`session_history.py` types them by
# `display_kind`): a background process or a delegation finishing, its own internal notice, a turn it resumed after a
# restart, a model or personality switch. Each is drawn as one dim row with Hermes' title for it
# (`display_metadata.display_text`) or the label here, as Hermes' own TUI draws them (`ui-tui` `domain/messages.ts`),
# never as a `❯` prompt the person sent.
MACHINE_ROW_LABELS = {
    "process_complete": "background process finished",
    "async_delegation_complete": "background agent work finished",
    "internal_notification": "Hermes notice",
    "auto_continue": "resumed interrupted turn",
    "model_switch": "model changed",
    "personality_switch": "personality changed",
}


# A row persisted before Hermes typed it (a turn killed mid-run never reached the stamp) keeps only its opening:
# these are Hermes' exact openings for the two (`conversation_compression_scaffolding`, `process_registry_notifications`).
MACHINE_ROW_OPENINGS = {
    "[IMPORTANT: Background process ": "process_complete",
    "[ASYNC DELEGATION BATCH COMPLETE — ": "async_delegation_complete",
}


def machine_row_line(message: Mapping[str, Any]) -> str:
    """The dim row a resumed user row Hermes wrote (`MACHINE_ROW_LABELS`) is drawn as; "" for the person's own."""
    kind = as_text(message.get("display_kind"))
    if not kind:
        text = as_text(message.get("text")).lstrip()
        kind = next((found for opening, found in MACHINE_ROW_OPENINGS.items() if text.startswith(opening)), "")
    label = MACHINE_ROW_LABELS.get(kind)
    if label is None:
        return ""
    meta = message.get("display_metadata")
    title = clean_text(as_text(meta.get("display_text"))).strip() if isinstance(meta, Mapping) else ""
    return f"↳ {title or label}"


def side_answer_line(kind: str, payload: Mapping[str, Any], text: str) -> str:
    """A `/bg` or `/btw` answer as Ink shows it: `[bg <task>] <text>`, `[btw "<question>"] <text>`."""
    if kind == "background.complete":
        return f"[bg {as_text(payload.get(contract.SIDE_ANSWER_TASK))}] {text}"
    question = clean_text(as_text(payload.get(contract.SIDE_ANSWER_QUESTION))).strip()
    return f'[btw "{question}"] {text}' if question else f"[btw] {text}"


@dataclass(frozen=True)
class Attachment:
    """An image the person attached: the path Hermes first staged it at, its name, and the bytes the TUI keeps."""

    path: str
    name: str
    size: str  # "1280×720", or "" when the gateway could not read the dimensions
    label: str = ""  # its composer token, `[Image #3]` (`composer.IMAGE_LABEL`)
    data: bytes = field(default=b"", repr=False, compare=False)  # its bytes, which the TUI stages with each prompt


@dataclass
class UnsentPrompt:
    """A prompt taken to send whose images are being staged, or that waits to stage them: what comes back to the
    draft (`text`, with `images` as tokens) if it is given back before it goes, which `cancelled` then says."""

    text: str
    images: tuple[Attachment, ...]
    cancelled: bool = False
    from_colon: bool = False
    queued_line: QueuedLine | None = None


@dataclass
class HeldSubmit:
    """A composer submit made while a paste, drop or `/image` it was typed with was still out: held, its text and
    images as sent (`text`, `shown`, `chips`, `images`; `steer` for Ctrl+Enter), until each such intake is answered,
    whose image then joins it (`App._join_held`), since `since`; `cancelled` once given back."""

    text: str
    shown: str
    chips: tuple[tuple[str, str], ...]
    images: tuple[Attachment, ...]
    steer: bool
    since: float
    cancelled: bool = False
    now: bool = False  # sent with the send-now key (Ctrl+Enter): with images it cuts in (`App._cut_in`)
    owner: str = ""  # the composer it was typed in: "" main's, else the agent id of the view shown then
    dest: tuple[str, str] = DEST_MAIN  # where Enter decided it goes (`AgentViewMixin._submit_dest`), kept while held


@dataclass
class Intake:
    """A call that has Hermes stage an image (`App._intake`): `running` once it went, and `held` the submit the
    person made while it was out, which its image joins."""

    running: bool = False
    held: HeldSubmit | None = None
    owner: str = ""  # the composer it was typed in: "" main's, else the agent id of the view shown then


@dataclass(frozen=True)
class PathItem:
    """One `complete.path` row: `text` replaces the `@` token, `display` and `meta` are what the menu shows."""

    text: str
    display: str
    meta: str


# ── small pure helpers ────────────────────────────────────────────────────


def model_switch_params(value: str, session_id: str, confirmed: bool = False) -> dict[str, Any]:
    """The `config.set model` call that switches `session_id` to `value`; `confirmed` once the person said to."""
    params: dict[str, Any] = {"key": contract.CONFIG_SET_MODEL, "value": value, "session_id": session_id}
    return {**params, "confirm_expensive_model": True} if confirmed else params


def config_mtime(result: Mapping[str, Any]) -> float | None:
    """The config file's mtime from a `config.get {key: "mtime"}` answer; None when it names none."""
    mtime = result.get("mtime")
    return float(mtime) if isinstance(mtime, (int, float)) and not isinstance(mtime, bool) else None


# The words a `display.vim_mode` written as a string turns modal editing on with; `hermes config set` writes a YAML
# boolean, so these only matter for a value typed into config.yaml by hand.
VIM_MODE_WORDS = frozenset({"true", "yes", "on", "1"})


def vim_mode(config_result: Mapping[str, Any]) -> bool:
    """`display.vim_mode` from a `config.get {key: "full"}` answer: off unless it is true (or a word for true).

    Hermes reads it as `bool(value)`, so a stray string such as `"false"`
    would turn its Vi mode on; here a string is on only when it says true,
    a number when it is not 0, and anything else, absent included, leaves the
    composer as it is without the setting.
    """
    config = config_result.get("config")
    display = config.get("display") if isinstance(config, dict) else None
    raw = display.get("vim_mode") if isinstance(display, dict) else None
    if isinstance(raw, str):
        return raw.strip().lower() in VIM_MODE_WORDS
    return isinstance(raw, int) and raw != 0  # True, or a number other than 0, as Hermes' `bool()` reads one


def display_on(config_result: Mapping[str, Any], key: str) -> bool:
    """Whether `display.<key>` is YAML true in a `config.get {key: "full"}` answer, as Hermes' own TUI reads
    `display.timestamps` (`=== true`); anything else, absent included, is off."""
    config = config_result.get("config")
    display = config.get("display") if isinstance(config, dict) else None
    return isinstance(display, dict) and display.get(key) is True


# The cost Hermes says below which a figure is said to four places, as its own labels do (`format_cost_label`).
COST_SUBCENT = 0.01


# The `cost_status` Hermes gives a total it could not price: it leaves `cost_usd` at 0.0, and its own label says n/a.
COST_UNKNOWN = "unknown"
# The `cost_status` of usage a subscription covers: no invoice follows it, so the line says that instead of a figure.
COST_INCLUDED = "included"


def cost_label(usage: object) -> str | None:
    """The session's cost as a usage block's `cost_usd` says it (`$0.42`, `$0.0046` under a cent, `$<0.0001` for a
    figure above 0 that rounds to none), with `~` before it when its `cost_status` is `estimated`, and `included`
    when it is `included`; None when the block carries no finite number of 0 or more there, or its `cost_status` is
    `unknown`, whose 0.0 is no price. OMH prices nothing: the figure is Hermes' own or none."""
    cost = usage.get("cost_usd") if isinstance(usage, dict) else None
    if not isinstance(cost, int | float) or isinstance(cost, bool) or not math.isfinite(cost) or cost < 0:
        return None
    status = usage.get("cost_status")
    if status == COST_UNKNOWN:
        return None
    if status == COST_INCLUDED:
        return COST_INCLUDED
    text = f"${cost:.4f}" if 0 < cost < COST_SUBCENT else f"${cost:.2f}"
    if text == "$0.0000":
        text = "$<0.0001"
    return f"~{text}" if status == "estimated" else text


def context_percent(usage: object) -> float | None:
    """How full the context is, 0 to 100, from a `session.usage` / `session.info` usage block: its percent, else
    used over max; None when it has no context figures (a used and a max above 0)."""
    if not isinstance(usage, dict):
        return None
    used = usage.get("context_used")
    limit = usage.get("context_max")
    if not isinstance(used, int | float) or not isinstance(limit, int | float) or limit <= 0:
        return None
    percent = usage.get("context_percent")
    if isinstance(percent, int | float) and not isinstance(percent, bool):
        return float(percent)
    return used / limit * 100


def first_line(text: str) -> str:
    """The first line of a prompt, for the rows that name it in one line."""
    return text.strip().split("\n", 1)[0]


def collision_notes(warning: str) -> tuple[str, ...]:
    """Hermes' built-in-name notes in a catalog `warning`, each as Hermes wrote it; () unless the warning is nothing
    but them (a discovery failure, or anything else, is not one)."""
    notes = tuple(match.group(0) for match in COLLISION_NOTE.finditer(warning))
    return notes if notes and "; ".join(notes) == warning else ()


def initial_theme(ready_payload: Mapping[str, Any], omh_home: str | None = None) -> Theme:
    """The theme `effective_theme` picks: saved under `omh_home`, else `gateway.ready`'s skin name, else sky."""
    skin = ready_payload.get("skin")
    name = as_text(skin.get("name")) if isinstance(skin, dict) else ""
    return build_theme(effective_theme(Path(omh_home) if omh_home else None, name)[0])


def short_path(path: str, home: str) -> str:
    """`path` with the home directory written as `~`."""
    home = home.rstrip("/")
    if home and path == home:
        return "~"
    if home and path.startswith(home + "/"):
        return "~" + path[len(home) :]
    return path


# Below this many cells the working directory says too little to be worth a column.
_BANNER_MIN_PATH_CELLS = 12


def banner_lines(*, cwd: str, resumed: str, theme: Theme, width: int, brand: Style | None = None) -> list[Line]:
    """The header flushed to scrollback once, before the first frame, and a blank row under it.

    The header is one row at `width`: the brand, the version, the session it
    resumed and the working directory, shortened from the left to what is
    left over (and dropped when that is too little); whatever still
    overflows is cut at the edge rather than wrapped. The model and the keys
    are the info line's.
    """
    facts = [f"resumed {resumed}"] if resumed else []

    def header(path: str) -> Line:
        shown = [*facts, path] if path else facts
        return (
            Span(BANNER_BRAND, brand or theme.brand),
            Span(f" v{__version__}", theme.muted),
            *(span for fact in shown for span in (Span(" · ", theme.dim), Span(fact, theme.text))),
        )

    room = width - line_width(header("")) - len(" · ")
    path = truncate_left(cwd, room) if cwd and room >= _BANNER_MIN_PATH_CELLS else ""
    return [truncate_line(header(path), width), ()]


def banner_logo(
    skin: SkinTheme, background: str | None, width: int, rows: int, depth: str = TRUECOLOR,
    palette: LogoPalette | None = None,
) -> list[Line]:
    """Fit the whole logo above the banner or let the banner carry the name alone."""
    if rows < LOGO_MIN_ROWS:
        return []
    look = palette or launch_palette(DEFAULT_LAUNCH, surface_for(skin, background))
    logo = logo_lines(skin, background, look, width=width, depth=depth)
    if not logo or width < max(line_width(row) for row in logo):
        return []
    return [*logo, ()]


def reduced_motion(environ: Mapping[str, str]) -> bool:
    """`OMH_TUI_REDUCED_MOTION` set to anything but 0, or `NO_COLOR` set: nothing pulses, sweeps or turns."""
    return environ.get("OMH_TUI_REDUCED_MOTION", "") not in ("", "0") or bool(environ.get("NO_COLOR"))


def usage_count(usage: object, key: str) -> int | None:
    """One counter of a Hermes usage block (`output`, `calls`); None when the block carries no such number."""
    value = usage.get(key) if isinstance(usage, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def streamed_tokens(text: str) -> float:
    """About how many tokens a model wrote to stream `text`: CHARS_PER_TOKEN characters a token, one per wide one."""
    wide = sum(1 for char in text if unicodedata.east_asian_width(char) in ("W", "F"))
    return (len(text) - wide) / CHARS_PER_TOKEN + wide


OMH_RECALL_GLYPH = "◫"
_LEGACY_RECALL_GLYPHS = frozenset({"🧠", "🧠\ufe0f", "🧠\ufe0e"})
_OMH_RECALL_STATUS_RE = re.compile(
    r"^(?:(?P<glyph><a?:[A-Za-z0-9_]+:\d+>|:[A-Za-z0-9_+-]+:|[^\sA-Za-z0-9]{1,8})\s+)?(?P<text>OMH\s+[—–-]\s+recalled\b.*)$"
)


def omh_recall_status_parts(text: str) -> tuple[str, str] | None:
    """Return ``(glyph, 'OMH — recalled …')`` for an OMH recall status line, else None.

    Normalizes legacy ``🧠``, bare recall lines, or Discord/Slack custom emoji
    tokens to ``◫``, while preserving explicit custom TUI glyphs (e.g. ``◈``).
    """
    match = _OMH_RECALL_STATUS_RE.match(text.strip())
    if not match:
        return None
    raw_glyph = (match.group("glyph") or "").strip()
    if (
        not raw_glyph
        or raw_glyph in _LEGACY_RECALL_GLYPHS
        or (raw_glyph.startswith("<") and raw_glyph.endswith(">"))
        or (raw_glyph.startswith(":") and raw_glyph.endswith(":"))
    ):
        glyph = OMH_RECALL_GLYPH
    else:
        glyph = raw_glyph
    return glyph, match.group("text")


def omh_recall_status_text(text: str) -> str | None:
    """Return ``'OMH — recalled …'`` when `text` is an OMH recall status line, else None."""
    parts = omh_recall_status_parts(text)
    return parts[1] if parts else None


def working_verb(text: str) -> str:
    """Hermes' activity text as the working row's verb, its first letter capitalised; "" when no words are left.

    Hermes' own spinner text is `"{face} {verb}..."`, a kaomoji and one or
    more words: of that shape only the words at its end made of letters alone
    are kept. It is that shape only when the words before them have no ASCII
    letter or digit, as no face Hermes or its skins ship has. Other text (a
    wait notice, `⏳ waiting on <model> — …`, a stall notice or a retry
    status that ends in dots too, a status) loses only the words before its
    first letter or digit. Trailing dots and ellipses go either way.
    """
    stripped = text.strip()
    words = stripped.rstrip(".…").split()
    start = len(words)  # where the words at the end made of letters alone begin
    while start and all(unicodedata.category(char)[0] in "LM" for char in words[start - 1]):
        start -= 1
    face = "".join(words[:start])
    if stripped.endswith(SPINNER_DOTS) and not any(char.isascii() and char.isalnum() for char in face):
        words = words[start:]
    else:
        while words and not any(char.isalnum() for char in words[0]):
            words.pop(0)
    verb = " ".join(words)
    return verb[:1].upper() + verb[1:]


def spinner_shaped(text: str) -> bool:
    """Whether `text` is Hermes' own spinner text, `"{face} {verb}..."`: words that are a verb, behind a face, or a
    notice of what the turn is doing now (a wait or a stall); a status that reports what happened is not."""
    stripped = text.strip()
    return bool(working_verb(stripped)) and stripped.endswith((SPINNER_DOTS, "…"))


_AUTORECOVER_NOTICE_RE = re.compile(
    r"^provider\s+temporarily\s+unavailable\s+[—-]\s+retrying\s+automatically\s+in\s+"
    r"(\d+(?:\.\d+)?s|\d+m(?:\s*\d+s)?)\s*\((cycle\s+\d+/\d+)\)",
    re.IGNORECASE,
)
_STOP_HINT_TAIL_RE = re.compile(
    r"\s*;\s*(?:press\s+esc\s+to\s+stop|send\s+/stop\s+to\s+cancel)\s*$",
    re.IGNORECASE,
)


def recovery_status_label(text: str) -> str:
    """Compact, English-first primary label for a provider retry/recovery status (omits duplicate stop hints)."""
    cleaned = _STOP_HINT_TAIL_RE.sub("", working_verb(text)).strip()
    if not cleaned:
        return WORKING_VERB
    match = _AUTORECOVER_NOTICE_RE.match(cleaned)
    if match:
        return f"Retrying in {match.group(1)} ({match.group(2)}) — provider unavailable"
    return cleaned


def working_spans(text: str, frame: int, theme: Theme) -> list[Span]:
    """What Hermes is doing, muted, with a bright highlight `SWEEP_CLUSTERS` wide at `frame`'s place; it sweeps
    across and starts over after a pause as long as itself. Frame 0 falls in that pause, so the first frame,
    the one reduced motion holds, shows no highlight."""
    units = clusters(text)
    head = frame % (len(units) + SWEEP_CLUSTERS * 2) - SWEEP_CLUSTERS
    start, end = max(head, 0), max(head + SWEEP_CLUSTERS, 0)
    parts = (("".join(units[:start]), theme.muted), ("".join(units[start:end]), replace(theme.text, bold=True)),
             ("".join(units[end:]), theme.muted))
    return [Span(part, style) for part, style in parts if part]


def attachment_from(result: Mapping[str, Any]) -> Attachment | None:
    """The chip for an image the gateway queued (`image.attach`, `clipboard.paste`, an image drop); None without a path."""
    path = as_text(result.get("path"))
    if not path:
        return None
    width, height = result.get("width"), result.get("height")
    sized = all(isinstance(value, int) and not isinstance(value, bool) and value > 0 for value in (width, height))
    return Attachment(path, as_text(result.get("name")) or os.path.basename(path) or path, f"{width}×{height}" if sized else "")


def image_caption(image: Attachment) -> str:
    """What a sent prompt's echo says of an image under it: `[Image #1] shot.png · 1280×720 · 84 KB` (no size when
    the gateway could not read the dimensions; at least 1 KB)."""
    facts = [image.name, image.size, f"{max(1, len(image.data) // 1024)} KB"]
    return f"{image.label} {' · '.join(fact for fact in facts if fact)}"


def caption_label(caption: str) -> str:
    """The `[Image #N]` token an echo's image caption (`image_caption`) opens with."""
    return caption[: caption.find("]") + 1] if "]" in caption else caption


def preview_at(preview: Preview, depth: str) -> Preview:
    """`preview` with every span painted at `depth`: `preview_from` builds its styles at truecolor, which a
    256-colour or 16-colour terminal must not be sent. Spans that were one stay one (`preview_from` shares a span
    among the cells of one look)."""
    painted: dict[Span, Span] = {}

    def at(span: Span) -> Span:
        found = painted.get(span)
        if found is None:
            found = painted[span] = Span(span.text, replace(span.style, depth=depth))
        return found

    return replace(preview, lines=tuple(tuple(at(span) for span in line) for line in preview.lines))


def read_image(path: str) -> bytes | None:
    """The bytes of the image file Hermes staged at `path`, read once so the TUI holds it; None when it cannot be read,
    is no regular file (a link is not followed, a FIFO never blocks the loop), is empty, or is over
    `IMAGE_KEEP_BYTES`, as `history.load_history` guards its read. Windows has no `O_NOFOLLOW`, so a link or other
    reparse point is refused by its own entry first."""
    try:
        entry = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_BINARY", 0))
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= IMAGE_KEEP_BYTES:
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(IMAGE_KEEP_BYTES + 1)
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)
    return data if 0 < len(data) <= IMAGE_KEEP_BYTES else None


def could_be_drop(text: str) -> bool:
    """Whether Hermes' drop detection (`cli._detect_file_drop`) could take `text` for a dropped file: stripped,
    optionally quoted, it starts with `/`, `~`, `./`, `../`, a drive (`C:\\` or `C:/`), or, unquoted, `file://`.
    Anything else is typed text, which Hermes always answers is no drop."""
    stripped = text.strip()
    quoted = stripped[:1] in ("'", '"')
    unquoted = stripped[1:] if quoted else stripped
    return (
        unquoted.startswith(("/", "~", "./", "../"))
        or (not quoted and unquoted.startswith("file://"))
        or (len(unquoted) >= 3 and unquoted[0].isalpha() and unquoted[1] == ":" and unquoted[2] in ("\\", "/"))
    )


def unescaped_drop(text: str) -> str:
    """A dropped POSIX path without the shell escapes the terminal put on it (`shot\\ \\(1\\).png`): Hermes reads only
    `\\ `. Anything else, a Windows path included, is returned as it is."""
    if not text.lstrip().startswith(("/", "~", "./", "../")):
        return text
    return re.sub(r"\\([^\w\n])", r"\1", text)


_SHOWN_IMAGES_CAP = 256


def _safe_graphics_dir(folder: str, *, create: bool) -> bool:
    """True only when `folder` (`<omh_home>/runtime/tui-graphics`) and its `runtime` parent are real directories."""
    if not folder:
        return False
    runtime_dir = os.path.dirname(folder)
    if not runtime_dir:
        return False
    try:
        if create:
            if os.path.lexists(runtime_dir):
                if not stat.S_ISDIR(os.lstat(runtime_dir).st_mode):
                    return False
            else:
                os.makedirs(runtime_dir, mode=0o700, exist_ok=True)
            if os.path.lexists(folder):
                if not stat.S_ISDIR(os.lstat(folder).st_mode):
                    return False
            else:
                os.mkdir(folder, 0o700)
        return stat.S_ISDIR(os.lstat(runtime_dir).st_mode) and stat.S_ISDIR(os.lstat(folder).st_mode)
    except OSError:
        return False


def _touch_graphics_marker(path: str) -> bool:
    """Create a graphics marker file with owner-only permissions, refusing symlinked directories or files."""
    if not path or not _safe_graphics_dir(os.path.dirname(path), create=True):
        return False
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        if not hasattr(os, "O_NOFOLLOW") and os.path.islink(path):
            return False
        fd = os.open(path, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return False
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def _unlink_graphics_marker(path: str) -> None:
    """Remove a graphics marker only when it is a regular file inside a non-symlinked `tui-graphics` directory."""
    if not path or not _safe_graphics_dir(os.path.dirname(path), create=False):
        return
    try:
        if stat.S_ISREG(os.lstat(path).st_mode):
            os.unlink(path)
    except OSError:
        pass


def _sweep_dead_graphics_markers(folder: str, limit: int = 64) -> None:
    """Best-effort cleanup of stale graphics markers whose owning TUI PID is no longer alive."""
    if not _safe_graphics_dir(folder, create=False):
        return
    checked = 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if checked >= limit:
                    break
                checked += 1
                name = entry.name
                pid_text = name.rpartition(".")[2] if name.startswith("s-") else name
                if not pid_text.isdigit():
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if not _pid_alive(int(pid_text)):
                    with contextlib.suppress(OSError):
                        os.unlink(entry.path)
    except OSError:
        pass


def with_label(text: str, label: str) -> str:
    """`text` with an image's `label` after it, a space between them unless it ends in one."""
    return f"{text}{'' if not text or text[-1].isspace() else ' '}{label}"


def _reply_level(invocation: SlashInvocation) -> str:
    """How Hermes' reply to `invocation` is shown: with its template's marks for a command in MARKED_REPLIES, as it
    is for every other."""
    return OUTPUT_MARKED if invocation.name.lower() in MARKED_REPLIES else NOTICE_INFO


def _tokens(images: Iterable[Attachment]) -> list[tuple[str, Attachment]]:
    """`images` as the composer takes them back as tokens (`Composer.replace`): each with its label."""
    return [(image.label, image) for image in images]


def path_items(result: Mapping[str, Any]) -> list[PathItem]:
    """The rows of a `complete.path` answer; rows without a `text` are skipped."""
    items = result.get("items")
    if not isinstance(items, list):
        return []
    return [
        PathItem(as_text(item.get("text")), as_text(item.get("display")), as_text(item.get("meta")))
        for item in items
        if isinstance(item, dict) and as_text(item.get("text"))
    ]


def at_token(text: str, caret: int) -> tuple[int, str]:
    """(start, word) of the whitespace-delimited word that ends at the caret, when it starts with `@`; else (caret, "")."""
    start = caret
    while start > 0 and not text[start - 1].isspace():
        start -= 1
    word = text[start:caret]
    return (start, word) if word.startswith("@") else (caret, "")


def resume_command(stored_id: str) -> str:
    return f"hermes --tui --resume {stored_id}" if stored_id else "hermes --tui"


def attach_message(environ: Mapping[str, str]) -> str:
    return (
        "omh: the OMH TUI does not attach to a gateway another runtime owns; "
        f"open it in Hermes' own terminal: {resume_command(environ.get('HERMES_TUI_RESUME', ''))}"
    )


def waiting_dag_run(omh_home: str | None, hermes_home: str | None, session: str) -> tuple[str, str, list[str]] | None:
    """The session's open dag-ulw run a turn would move with no node running (`dag_open_run_nudge.waiting_run`)."""
    from ..plugin_bundle.omh.dag_open_run_nudge import waiting_run

    if not omh_home or not hermes_home:
        return None
    return waiting_run(session_id=session, omh_home=omh_home, hermes_home=hermes_home)


def settled_dag_followup(omh_home: str, hermes_home: str, session: str, run: str) -> tuple[str, str, str] | None:
    """Recheck only the run this TUI saw settle in this parent turn."""
    from ..plugin_bundle.omh.dag_open_run_nudge import dag_followup

    if not omh_home or not hermes_home or not session or not run:
        return None
    return dag_followup(session_id=session, omh_home=omh_home, hermes_home=hermes_home, run=run)


def resume_run_why(reason: str, run: str, nodes: Sequence[str]) -> str:
    """What the resuming row says of a waiting run; "" for a reason a resume does not go on with."""
    template = RESUME_WHY_RUN.get(reason)
    count = len(nodes)
    return template.format(run=run, count=count, nodes="node" if count == 1 else "nodes") if template else ""


def write_active_session(path: str, stored_id: str, extra: Mapping[str, Any] | None = None) -> None:
    """Write `{"session_id": <stored id>}` (mode 0600) for the launcher's exit epilogue. Best effort.

    The id is all Hermes' file holds; `omh`'s (`SESSION_FILE_ENV`) also
    carries `extra`: `hermes_home`, the home whose state database holds the
    session, and `opened`, the sessions this launch had open before it. A
    failure costs the launcher its exit lines and nothing else.
    """
    if not path or not stored_id:
        return
    record = {"session_id": stored_id, **(extra or {})}
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(record))
        os.chmod(path, 0o600)
    except OSError:
        return


def _matches(request_id: str, params: Mapping[str, Any], ids: set[str]) -> bool:
    """Whether a withdrawal naming `ids` covers this request (its JSON-RPC id or an approval's own id)."""
    return request_id in ids or as_text(params.get("request_id")) in ids


def _early_edit(key: Key) -> bool:
    """Whether `key`, typed while a slot arms, goes on into the draft (`EARLY_EDIT_KEYS`)."""
    if key.name in EARLY_EDIT_KEYS:
        return True
    if key.name != CHAR or key.alt:
        return False
    return not key.ctrl or key.char in EARLY_EDIT_CTRL_CHARS


def _slot_owns(slot: PromptSlot, event: Key | Paste, composer_text: str) -> bool:
    """Whether a key goes to the open slot rather than the composer.

    A slot answered by picking (an approval, a clarify question's list) takes
    every key; the composer is hidden then. A slot answered with text takes
    only what the composer has no use for: Esc and Up and Down always (Up and
    Down take a clarify question's text field back to its list), and Ctrl+C
    on empty input (decline). Everything else types the answer.
    """
    if slot.picking:
        return True
    if not isinstance(event, Key):
        return False
    if event.name in (ESCAPE, UP, DOWN):
        return True
    if slot.method == "clarify" and event.name == CHAR and event.ctrl and event.char in ("n", "p") and not (
        event.alt or event.shift or event.reported_shift
    ):
        return True
    return not composer_text and event.name == CHAR and event.ctrl and event.char == "c"


def _menu_lines(entries: list[tuple[str, str]], index: int, width: int, max_rows: int, theme: Theme) -> list[Line]:
    """The completion menu (`(label, summary)` rows), scrolled so the highlighted entry is visible.

    No fill (`theme.menu`): the highlighted row has the pointer and its name bold in the accent, its summary in the
    text colour; every other name is in the command hue, not bold, and its summary muted, so the names read first.
    """
    if not entries or max_rows <= 0:
        return []
    start = min(max(index - max_rows + 1, 0), max(len(entries) - max_rows, 0))
    # Measured over every entry, not only the rows shown, so scrolling never moves the summary column.
    longest = max(cell_width(label) for label, _summary in entries) + 2
    name_cells = max(MENU_NAME_CELLS, min(longest, width // 2))
    rows: list[Line] = []
    for number in range(start, min(start + max_rows, len(entries))):
        label, summary = entries[number]
        current = number == index
        name = label + " " * max(name_cells - 1 - cell_width(label), 0)
        rows.append(truncate_line((
            pointer(current, theme),
            Span(name, theme.menu_current if current else replace(theme.menu_current, bold=False)),
            Span(f" {summary}", theme.text if current else theme.muted),
        ), width))
    return rows


_PICKER_KEYS = {UP: KEY_UP, DOWN: KEY_DOWN, LEFT: KEY_LEFT, RIGHT: KEY_RIGHT, ENTER: KEY_ENTER, ESCAPE: KEY_QUIT}


def _copied_part(line: Line) -> Line:
    """The spans of `line` a selection copies: all but its gutters (a rail, a rule, a key row's clock), so a gutter that
    changes on its own (a framed question's wait) never ends a selection over the text beside it."""
    return tuple(span for span in line if not span.style.gutter)


def picker_key(event: Key | Paste | Mouse) -> str:
    """One decoded key as an OMH picker's key token. Raw mode makes Ctrl+C a key, and it cancels like Esc."""
    if not isinstance(event, Key) or event.alt:
        return KEY_NONE
    if event.name != CHAR:
        return _PICKER_KEYS.get(event.name, KEY_NONE)
    if event.ctrl:
        if event.shift or event.reported_shift:
            return KEY_NONE
        return {"c": KEY_QUIT, "d": KEY_QUIT, "n": KEY_DOWN, "p": KEY_UP}.get(event.char, KEY_NONE)
    return plain_key(event.char)


def load_model_chain_roles(environ: Mapping[str, str]) -> list[RoleRow]:
    """Read OMH model-chain categories read-only for `/model`'s Roles view (zero disk writes)."""
    omh_home = (environ.get("OMH_HOME") or "").strip()
    if not omh_home:
        return []
    from ..catalogs.model_chain_table import CHAIN_SURFACE_PURPOSES, MODEL_DISPLAY_LABELS
    from ..coding.model_contracts import contract_effort_option
    from ..commands.model_chain_picker import effort_bar, row_status
    from ..plugin_bundle.omh.model_chain_picker import chain_from_entries, picker_rows

    hermes_home = (environ.get("HERMES_HOME") or "").strip() or None
    try:
        payload = picker_rows(
            omh_home,
            hermes_home=hermes_home,
            labels=MODEL_DISPLAY_LABELS,
            purposes=CHAIN_SURFACE_PURPOSES,
            contract_option=contract_effort_option,
        )
    except (OSError, ValueError):
        return []
    models_by_alias = {
        str(item["alias"]): item
        for item in payload.get("models", [])
        if isinstance(item, Mapping) and item.get("alias")
    }
    roles: list[RoleRow] = []
    for row in payload.get("rows", []):
        if not isinstance(row, Mapping):
            continue
        chain_entries_list = row.get("chain")
        if not isinstance(chain_entries_list, list) or not chain_entries_list:
            continue
        chain = chain_from_entries(chain_entries_list)
        head_alias, head_effort = chain[0]
        head_label = MODEL_DISPLAY_LABELS.get(head_alias, head_alias)
        model_info = models_by_alias.get(head_alias, {})
        allowed = tuple(model_info.get("efforts") or ())
        bar = effort_bar(head_effort, allowed) if allowed else "fixed"
        is_custom = row.get("type") == "custom"
        category = f"custom:{row['category']}" if is_custom else str(row.get("category") or "")
        state = row_status(row, chain, bool(row.get("enabled", True)))
        customized = (row.get("origin") == "override") or is_custom
        roles.append(RoleRow(
            category=category,
            purpose=str(row.get("purpose") or ""),
            head_model=head_label,
            effort=head_effort,
            effort_bar=bar,
            state=state,
            customized=customized,
        ))
    return roles


def run_model_chain_picker(
    environ: Mapping[str, str], theme: Theme, *, read_key: Callable[[], str], write: Callable[[str], None], width: int
) -> str:
    """`omh model-chains`' picker, driven through the TUI's own terminal; returns a one-line result.

    The rows and the validated save of `plugin_bundle/omh/model_chain_picker.py`,
    the same ones `omh model-chains` uses, painted by the CLI picker.
    `read_key`, `write` and `width` are the picker's seams, so the terminal
    stays in the TUI's raw mode: no terminal setting changes, and Ctrl+C
    reaches the picker as a key that cancels instead of a signal.
    """
    from ..catalogs.model_chain_table import CHAIN_SURFACE_PURPOSES, MODEL_DISPLAY_LABELS
    from ..coding.model_contracts import contract_effort_option
    from ..commands.model_chain_picker import run_picker
    from ..plugin_bundle.omh.model_chain_picker import apply_picker_changes, picker_rows

    omh_home = environ.get("OMH_HOME") or None
    hermes_home = environ.get("HERMES_HOME") or None
    try:
        payload = picker_rows(
            omh_home,
            hermes_home=hermes_home,
            labels=MODEL_DISPLAY_LABELS,
            purposes=CHAIN_SURFACE_PURPOSES,
            contract_option=contract_effort_option,
        )
    except (OSError, ValueError) as error:
        return f"/omh-model could not read the model chains: {error}"
    changes = run_picker(
        payload,
        read_key=read_key,
        write=write,
        use_color=not environ.get("NO_COLOR"),
        width=width,
        theme=theme,
        depth=color_depth(environ),
    )
    if changes is None:
        return f"Cancelled; {payload['path']} was not changed."
    if not changes:
        return "No model-chain changes."
    result = apply_picker_changes(omh_home, changes, hermes_home=hermes_home, contract_option=contract_effort_option)
    if "error" in result:
        return f"/omh-model did not save: {result['error']}"
    category_count = len(result.get("categories_changed", []))
    identity_count = len(result.get("identities_changed", []))
    parts = []
    if category_count:
        parts.append(f"{category_count} categor{'y' if category_count == 1 else 'ies'} to {result['path']}")
    if identity_count:
        parts.append(f"{identity_count} custom identit{'y' if identity_count == 1 else 'ies'}")
    warning = f" Warning: {result['warning']}." if result.get("warning") else ""
    return (
        f"Saved {' and '.join(parts)}. "
        f"New delegations use this order; running children keep theirs.{warning}"
    )


class ManualDraftCheck:
    """One explicit Alt+P in a guest main composer. No preference or dictionary writes.

    Keep the local client here with the main editor. The guest supplies only
    its visible composer and ownership key, never a URL or prebuilt request.
    """

    def __init__(self) -> None:
        self.worker = proofread.Worker()
        self.job: proofread.Job | None = None
        self.review: proofread.Review | None = None

    def request(self, composer: Composer, owner: tuple) -> str:
        if composer.pending or composer.visual:
            return "Finish the current edit before checking the draft."
        if self.job is None:
            job = proofread.prepare(composer, owner, os.environ)
            if isinstance(job, str):
                return job
            if self.worker.start(job):
                self.job = job
        return "Checking this draft locally…"

    def poll(self, composer: Composer, owner: tuple, *, foreground: bool) -> str | None:
        if not self.job or not (outcome := self.worker.take()):
            return None
        job, self.job = self.job, None
        if (outcome.job is not job or not foreground or composer.pending or composer.visual
                or not job.snapshot.matches(composer, owner)):
            return None
        corrections = proofread.corrections(outcome.issues)
        if not corrections:
            return outcome.error or "No suggested corrections."
        self.review = proofread.Review(job.snapshot, corrections, armed_until=time.monotonic() + proofread.ARM_SECONDS)
        return ""

    def key(self, event: Key | Paste, composer: Composer, owner: tuple, *, visible: bool) -> bool:
        """Return whether an explicitly reviewed correction changed the draft."""
        review = self.review
        if not review or not review.snapshot.matches(composer, owner):
            self.review = None
            return False
        if not visible and isinstance(event, Key) and event.name == ENTER:
            return False
        if not (choice := review.handle_key(event)):
            return False
        self.review = None
        if choice[0] != "accept":
            return False
        issue = review.issue
        composer.replace(issue.start, issue.end, choice[1])
        if review.accepted(len(choice[1]) - len(issue.original), proofread.Snapshot.capture(composer, owner)):
            self.review = review
        return True


# ── the loop ──────────────────────────────────────────────────────────────


class App(ModesMixin, AgentViewMixin, PersistentMixin):
    """The OMH TUI after its gateway started: `startup()` opens the session, `run()` is the loop."""

    def __init__(
        self,
        terminal: TerminalLike,
        client: GatewayClient,
        environ: Mapping[str, str],
        *,
        poller: PollerLike,
        theme: Theme = DEFAULT_THEME,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        pick_model_chains: Callable[..., str] = run_model_chain_picker,
        make_client: Callable[..., GatewayClient] | None = None,
        git: GitWatcher | None = None,
        watch_pulse: WatchPulsePoller | None = None,
        fetch_latest: Callable[[], str] = fetch_latest,
        contain_faults: bool = False,
        read_clipboard_text: Callable[[], str | None] | None = None,
    ) -> None:
        self.terminal = terminal
        # The launched TUI's (`main`, `_run`): a part of the frame that raises is one warn row (`_drawn`), and while `run`
        # loops, thread tracebacks, warnings and stray writes go to `faults`, never onto the live region. Left off,
        # as every test that builds an App or drives `main` leaves it, a render error raises: no bug is hidden there.
        self.contain_faults = contain_faults
        self.faults = FaultLog()  # shown by /logs after the gateway's stderr
        self.faults.wake = self._wake_loop  # a background thread's exception is said at once (`_take_thread_fault`)
        self.git = git  # the session directory's branch for the row under the info line; None draws no branch
        self.watch_pulse = watch_pulse  # alert-only cron watch chip off the main thread; None draws no chip
        self._places_change_events = False
        self._places_view_invalidator: Callable[[str], None] | None = None
        self._places_inbox = self._places_signals = 0
        self._places_reader: PlacesReader | None = None
        self._places_bots: BoardReader | None = None
        self._places_callbacks: SimpleQueue[Callable[[], None]] | None = None
        self._places_cancel_landing: Callable[[], None] | None = None
        self._places_visit: tuple[Path, PlacesHub] | None = None  # stamped when Places closes
        self._places_last: PlaceName | None = None
        self._places_cache: dict[PlaceName, PlacesSnapshot] = {}
        self._places_prefs: dict[tuple[Path | None, str], InitiativePreferenceStore] = {}
        self._places_seen_inbox: set[str] | None = None
        self._places_promotion = False
        self._places_promotion_receipt: SimpleQueue[str] = SimpleQueue()
        self.client = client
        # What spawns a gateway again after a crash (`_respawn_gateway`); None: a crash ends the TUI.
        self.make_client = make_client
        self.respawned_at: list[float] = []  # when each respawn in the window began, on `clock`
        self.respawn_reason = ""  # the gateway is gone, for this reason, and a respawn is due after this step
        self.respawn_not_ready = False  # and its child said the gateway is not answering yet (`GATEWAY_NOT_READY_EXIT`)
        # While a reattach waits (`_respawn_gateway`): since when, for the status row, and the second it last drew.
        # After `/gateway restart` the row counts from the command's start; after a restart run elsewhere, from the drop.
        self.reattach_since: float | None = None
        self.reattach_shown = -1
        # A confirmed `/gateway restart` (`GatewayRestart`): while Hermes' command runs, a respawn waits for it; once
        # it finished, the next respawn reattaches until `until`. The three after it are the seams tests replace.
        self.gateway_restart: GatewayRestart | None = None
        self.start_restart: Callable[..., Any] = RestartRun
        self.read_restart_impact: Callable[[Mapping[str, str], str], RestartImpact] = read_impact
        self.read_gateway_record: Callable[[Mapping[str, str], str], Gateway | None] = read_record
        self.sleep: Callable[[float], None] = time.sleep  # the pause between a reattach's tries
        self.environ = environ
        self.motion = not reduced_motion(environ)
        self.color_depth = color_depth(environ)  # the delegation graph's depth; at `NO_COLOR`, no colour anywhere
        self.poller = poller
        self.theme = self._painted(theme)
        self.clock = clock
        self.wall_clock = wall_clock
        self.pick_model_chains = pick_model_chains
        self.transcript = Transcript(clock, omher_media=supports_omher_media(self.environ))
        self.dag_ends: set[tuple[str, int]] = set()  # the dag-ulw run ends already printed (`dag_block.moment`)
        self.dag_end_due: dict[str, str] = {}  # run -> its end's title, printed when the turn ends (`_dag_moment`)
        self.read_dag_graph = dag_block.read_graph
        self.read_waiting_run = waiting_dag_run
        self.read_dag_followup = settled_dag_followup
        self.turn_edits = dag_block.TurnEdits()
        self.turn_dag_run: str | None = None  # None disallows recovery, "" has seen no settlement this turn
        self.auto_dag: tuple[str, str, str] | None = None  # run, progress token and bounded instruction
        self.last_dag_sent: tuple[str, str, str] | None = None  # stored session, run and progress token
        # The person's pause, single-child stop and resume of a dag-ulw run: the run's record under the OMH home
        # (`plugin_bundle/omh/dag_pause.py`), written before Hermes is asked to interrupt anything.
        self.pause_dag_run = pause_dag_run
        self.resume_dag_run = resume_dag_run
        self.stop_dag_node = stop_dag_node
        self.composer = Composer()
        # Hermes' own input history: read once here, and every line the person sends appended (`history.py`).
        self.history_file = history_path(environ)
        if self.history_file is not None:
            self.composer.history = load_history(self.history_file)
            self.composer.on_record = self._remember
        self.search: HistorySearch | None = None  # Ctrl+R's search, while it has the keys
        self.escape_armed: tuple[str, float] | None = None  # (what a second Esc does, when the first came)
        self.rewind_picker: RewindPicker | None = None
        self.proofread_worker = proofread.Worker()
        omh_home = self._omh_home()
        self.proofread_dictionary = omh_home / proofread.DICTIONARY_FILE if omh_home is not None else None
        self.proofread_config = omh_home / proofread.CONFIG_FILE if omh_home is not None else None
        self.proofread_preference_task = proofread.FileTask()
        self.proofread_preference: bool | None = None
        # None until the first draft's background read settles. A successful Alt+P can arrive before it.
        self.proofread_preference_initializable: bool | None = False if self.proofread_config is None else None
        self.proofread_preference_requested = False
        # Read on the first check and again as results come in, off the screen's thread (`proofread.FileTask`):
        # a bad dictionary never blocks ordinary proofreading or gets overwritten on save.
        self.proofread_words: frozenset[str] = frozenset()
        self.proofread_words_print: tuple | None = proofread.UNKNOWN
        self.proofread_dictionary_task = proofread.FileTask()
        self.proofread_dictionary_kind = ""  # "read" or "save": what the pending task does
        self.proofread_dictionary_save: tuple[str, bool] | None = None  # (word, add) waiting for the task
        self.proofread_open_waits = False  # Alt+P's review opens once the dictionary read in flight lands
        self.proofread_review: proofread.Review | None = None
        self.proofread_job: proofread.Job | None = None
        self.proofread_snapshot: proofread.Snapshot | None = None
        self.proofread_issues: tuple[proofread.Issue, ...] = ()
        self.proofread_due: float | None = None
        self.proofread_checked = False
        self.proofread_intent = False
        self.proofread_status = ""
        self.proofread_retry = 0.0
        self.proofread_failures = 0
        self.rewind_messages: list[dict[str, Any]] = []  # the history the picker was opened over
        self.rewind: Rewind | None = None  # a picked prompt waiting to be sent again
        self.model_picker: ModelPicker | None = None  # bare /model's list of what Hermes offers
        self._provider_ops_inflight: dict[str, tuple[object, str]] = {}  # slug -> (token, busy_message)
        self._model_refresh_seq = 0  # monotonic tag so stale post-connect/disconnect model.options answers are ignored
        self._respawn_drop_input = False  # True during a respawn that cancelled masked secret entry: drop keystrokes
        self._respawn_key_entry_cancelled = False  # True during a respawn that cancelled `/model` API-key entry
        # The model a switch was deferred to (Hermes makes it as the next turn starts) and `turns_ended` then; None
        # once it is over. A drop Hermes reports names it (`_model_switch_dropped`).
        self.model_deferred: tuple[str, int] | None = None
        self.model_asked: str = ""
        self.model_confirm_id: str = ""
        # Every (model, provider) a `session.info` named, in arrival order, and how many came before the first one
        # kept; Hermes' stdio entry says a switched route there before it answers `config.set`, whose answer names no
        # provider. Each switch reads only the routes said after it went out (`_switch_model` notes the count), so a
        # second /model sent while the first is out cannot take the first one's route away.
        self.info_routes: list[tuple[str, str]] = []
        self.info_routes_dropped = 0
        # Hermes' configured default model and provider (a sessionless `model.options`) when last read, and the
        # config file's mtime then; None until read. A default that moves is switched to (`_check_default`).
        self.default_route: tuple[str, str] | None = None
        self.config_mtime: float | None = None
        self.default_due: tuple[str, str] | None = None  # a moved default not switched to yet: a turn ran
        self.default_asked = False  # a read or a switch for it is out
        # A prompt sent while no turn runs, held until the default is checked (`_start_turn`): its text, its send,
        # and the session it was typed in, the only one it may go to.
        self.starting: tuple[str, Callable[[], None], str] | None = None
        self.starting_images: tuple[Attachment, ...] = ()  # the images of the prompt `starting` holds
        self.starting_from_colon = False
        self.local_questions: dict[str, Callable[[dict[str, Any]], None]] = {}  # asked in the slot, by request id
        self.local_serial = 0
        self.chains_open = False  # /omh-model's picker has the terminal (`_omh_model`)
        self.chains_closing = False  # a server request arrived while it was open: its next read cancels it
        self.export_said = False  # EXPORT_NOTE has been said: the next /export runs
        self.interrupt_armed: str | None = None  # the agent a first `x` in the list asked about
        self.pause_armed: str | None = None  # the dag run (`dag_tree.run_key`) a first `x` on its row asked about
        self.pause_tallies: list[dict[str, Any]] = []  # pauses whose interrupts Hermes has not all answered yet
        self.agent_steer: str | None = None  # the agent `s` picked: the next line sent is its steer
        self.viewing: SubagentView | None = None  # the subagent whose session is on the main screen; None: main's
        self.view_opening: str | None = None  # the agent an open's read is out for; another Enter replaces it
        self.view_open_seq = 0  # the latest open's number: only its answer may show a view (`_view_opened`)
        # A subagent view's draft left unsent, by agent: it comes back when that agent's view opens again; an agent
        # the roster drops takes its draft with it (`_prune_child_drafts`).
        self.child_drafts: dict[str, Composer] = {}
        # Watch sids stale open answers carried while a newer open of the same agent is out: closed once that open
        # is decided, unless the view it shows owns one (`_close_stale_watches`).
        self.view_stale_watches: set[str] = set()
        over_ssh = any(environ.get(name) for name in SSH_VARIABLES)
        remote = over_ssh or any(environ.get(name) for name in WSL_VARIABLES)
        self.remote = remote  # input crosses a link that can split a mouse report (`_report_may_follow`)
        self.flush_silence = REMOTE_FLUSH_SILENCE_SECONDS if remote else FLUSH_SILENCE_SECONDS
        self.decoder = KeyDecoder(clock, SSH_BURST_SECONDS if over_ssh else BURST_SECONDS)
        # The living wallpaper is wanted (`/wallpaper`); `_wallpaper_shown` says whether it can show. It needs the
        # background the terminal answered the startup query with (`background_answered`), which it puts back on the
        # way out; `ground_set` is the colour it set the terminal's background to, None while the terminal has its own.
        self.wallpaper = self._saved_wallpaper()
        self.background_answered: str | None = None
        self.ground_set: str | None = None
        self.rows_ground: str | None = None  # the ground the session's rows were printed on (set by a full redraw)
        self.ambient_at = 0.0  # when the wallpaper's cells were last painted, on `clock`
        self._take_size()
        self.region = self._new_region()
        self.sid = ""
        self.stored_id = ""
        self.agent_context = ""
        self.agent_drafts: dict[tuple[str, str, str], Composer] = {}
        self.agent_capabilities: dict[str, tuple[str, ...]] = {}
        self.agent_sync: Sync | None = None
        self.agent_arrived = False
        self.agent_input_changed = False
        self._graphics_announced = False
        self._graphics_session_marker = ""
        self._session_generation = 0
        self._rewind_picker_from_colon = False
        self._session_picker_from_colon = False
        # Whether the session runs on Hermes' shared gateway (its answer named this connection's view), not the stdio
        # entry of an older Hermes.
        self.shared_gateway = False
        self.side_tasks: dict[str, str] = {}  # a `/bg` or `/btw` task whose answer has not arrived -> its session
        self.opened_ids: list[str] = []  # the sessions this launch had open before `stored_id`, oldest first
        self.model = ""
        self.model_provider = ""
        self.context_percent: float | None = None
        self.context_used: float | None = None  # the tokens the context holds and the most it can, with the percent
        self.context_max: float | None = None
        # What the info line shows (`mode`): accept while Hermes has approvals off, the TUI's own plan flag.
        self.approvals_off = False
        self.plan_mode = environ.get(UPDATED_ENV) == UPDATED_PLAN  # a TUI left in plan mode for an update's restart
        self.yolo_by_tui = False  # the approvals off shown are the TUI's own confirmed `on`, not Hermes' own
        self.hermes_approvals_said = False  # HERMES_APPROVALS_NOTICE was shown in this session
        self.effort = ""  # the reasoning effort the info line shows; "" shows none
        # The effort Hermes' config sets (`configured_effort`), from the last `config.get`: what a session that has
        # not said its own starts with, the launch session and each one opened later (`_adopt_session`).
        self.effort_configured = ""
        # Hermes' `display.timestamps` and `display.show_cost`, as the last `config.get` said them; `/timestamps`
        # sets the clock times for this run (`timestamps_said`), over what any later read says.
        self.timestamps_configured = False
        self.timestamps_said: bool | None = None
        self.show_cost = False
        self.session_cost = ""  # the session's cost as Hermes' usage last said it (`cost_label`); "" while it says none
        self.effort_said = False  # the shown effort is the session's own (its info, or a level set and confirmed)
        # The level the route sends for `effort_sent_for` when Hermes said it clamps it (`effort_shown`); "" when not.
        self.effort_sent = self.effort_sent_for = ""
        self.mode_request_open = False  # a yolo call is out: Shift+Tab presses wait for its answer
        self.mode_asked = ""  # the mode the yolo call out leads to (`ModesMixin.mode_pending`)
        self.mode_target: str | None = None  # where Shift+Tab presses made while it is out lead (`_settle_mode_target`)
        self.yolo_confirm_id: str | None = None  # pending local confirmation for `/yolo on`
        self.yolo_reported: bool | None = None  # `session.info`'s yolo since the last yolo call went out
        self.yolo_confirmed_at: float | None = None  # when Hermes confirmed the TUI's on; None once one session.info was held
        self.effort_asked = ""  # the newest effort still waiting for Hermes' answer; the next Ctrl+T steps on from it
        self._model_switch_seq = 0
        self._effort_switch_seq = 0
        # What `commands.catalog` last said, bound to the live session: completion and `/help` read it.
        self.catalog: list[tuple[str, str]] = []
        self.catalog_request: int | None = None  # the current read, pending only while its id is in self.pending
        self.catalog_received = False
        self.catalog_skills: frozenset[str] = frozenset()  # which catalog names are skills (`catalog_skill_names`)
        # Every name a typed `/name` resolves to (`slash.known_names`): drawn bold in its colour in the composer,
        # and your prompt's row. The TUI's own commands until the catalog arrives.
        self.known_slash = known_names()
        self.catalog_categories: list[tuple[str, list[str]]] = []
        self.skill_count = 0
        self.catalog_warning = ""  # the last warning shown, so a re-read repeats none
        self.catalog_collisions: tuple[str, ...] = ()  # Hermes' built-in-name notes, which /help lists
        self.slot: PromptSlot | None = None
        self.painted_approval: tuple[str, tuple[int, int], int] | None = None  # request, size, highlighted row
        self.approval_visible_at = 0.0  # separate from the opening delay: a late paint must not defer Esc
        self.colon: Composer | None = None
        self.colon_menu_index = 0
        self.slot_opened_at = 0.0  # when the open slot opened, or its last early key came (`_slot_arming`)
        # `/model`'s and `/rewind`'s list calls, by kind and session: the params each went with, and the call.
        self.list_asked: dict[tuple[str, str], tuple[dict[str, Any], _Pending]] = {}
        self.slot_arm_seconds = SLOT_ARM_SECONDS  # the open slot's arm delay, fixed as it opened
        # The person's draft, set aside whole (text, caret, paste chips) while a slot answered with text has a
        # composer of its own; it is the composer again when that slot closes.
        self.slot_draft: Composer | None = None
        # The person's draft, set aside while the composer takes what to tell Hermes after an approval's tell row.
        self.tell_draft: Composer | None = None
        self.tell_turn_runs = False  # the turn whose approval the open tell field denied has not ended (`_tell`)
        self.tell_owner = ""  # the session whose approval opened the tell field: a continued child's watch sid, or main's
        self.waiting_requests: deque[ServerRequest] = deque()
        self.queued: deque[QueuedLine] = deque()
        self.pending_queue = PendingQueue()  # Hermes' persisted queue, not the TUI's unsent lines
        # Prompts sent while a session switch waits (`_switching`): sent in the session it opens, or given back.
        self.switch_held: list[SwitchHeld] = []
        self.switch_seq = 0  # the newest switch asked for; an older one's answer is stale
        self.switch_counter = 0  # hands out switch numbers, only ever up: `switch_seq` may go back to one still out
        self.switch_targets: dict[int, str] = {}  # each switch's target (a stored id or a title), by its seq
        self.switch_notices: list[str] = []  # said once no switch is out, in the transcript the last one left
        self.switch_drain_due = False  # the queue held still while a switch was out (`_drain_queue`)
        # The composer's text as `/sessions` asked for its list: what differs when the picker opens was typed meanwhile.
        self.list_asked_draft: str | None = None
        self.profile_inventory: profile_sessions.Inventory | None = None
        self.profile_read: tuple[SessionPicker, Future[profile_sessions.Inventory]] | None = None
        self.profile_history: tuple[SessionPicker, SessionRow, Future[dict[str, Any]]] | None = None
        self.seen_store: SessionSeenStore | None = None
        self._seen_store_closed = False
        self.last_seen_ack: Future[bool] | None = None
        self._pending_transcript_acks: list[tuple[str, str, Any, profile_sessions.RenderedRowProof]] = []
        self._pending_turn_candidates: dict[
            tuple[str, str],
            list[tuple[tuple[int, ...], list[tuple[Any, profile_sessions.RenderedRowProof]]]],
        ] = {}
        self._requested_session_ids: dict[tuple[str, str], str] = {}
        self._resume_window_starts: dict[tuple[str, str], int] = {}
        self.sent_now: list[SentNow] = []  # sent-now steers Hermes took and the turn has not read yet
        self.cut_in: CutIn | None = None  # a prompt with images sent now: it goes once the turn it stopped ends
        self.command_cut_in = False  # the send-now key stopped the turn for the queued command at the queue's head
        self.unread_steers: list[SteerBlock] = []  # every steer into the main turn Hermes took and it has not read
        # Redirects Hermes answered `queued`: its own next prompt, read only after the turn and cleared by a stop, so
        # no tool finishing settles them (`_track_sent_now`); the line, for a sent-now one.
        self.hermes_queued: list[tuple[SteerBlock, QueuedLine | None]] = []
        self.hermes_next_due: float | None = None  # the queue waits for the turn Hermes runs next until then
        self.turns_ended = 0  # turns of this TUI that ended: a steer remembers which turn it was meant for
        self.queue_held = False  # the queue waits for the person after an interrupt (`_hold_queue`)
        # The calls a queued command made since the queue ran it, and the calls their answers made: the queue goes on
        # once none is out (`_queued_command_out`); None when no queued command ran since the queue last went on.
        self.queue_command_calls: set[int] | None = None
        self.queue_command_open = False  # that command, or the answer to one of its calls, is running now
        self.interrupting = False  # the person interrupted the running turn and Hermes has not ended it yet
        # The person asked for the running turn to stop another way (`/stop`):
        # an `interrupted` end is theirs, not Hermes' own (`Transcript.hermes_interrupted`).
        self.stop_asked = False
        # The `continue` the TUI sends itself for a turn Hermes interrupted: the session it is for (its stored id) and
        # when it goes (`_auto_continue_when_due`); None when none waits. `auto_continues` counts those sent since the
        # person's own last prompt (AUTO_CONTINUE_LIMIT).
        self.auto_continue: tuple[str, float] | None = None
        self.auto_continues = 0
        # The opt-in next-prompt suggestion (`OMH_SUGGEST`, `omh theme suggest`; off by default): its mode, read once,
        # and the suggestion the last turn's end armed, with the session it is for; None when there is none. A turn
        # that starts, another session, Esc and any key but Tab or Right drop it; it only ever fills the composer.
        self.suggest_mode = suggest_mode(self.environ, self._omh_home())
        self.suggestion: tuple[str, str] | None = None
        # The running turn is one this TUI submitted (a prompt was out at its `message.start`): only such a turn goes on
        # by itself. Another client's Stop on a shared gateway, or Hermes' voice barge-in, ends one the TUI never sent.
        self.turn_ours = False
        self.submission: _Submission | None = None
        self.auto_continue_out = False  # the TUI's own `continue` went to be sent and its turn has not started yet
        self.lifecycle_seen = 0  # the live session's `message.start` and `message.complete` events, counted
        self.inbound_at = 0.0  # when the gateway last sent anything (`GATEWAY_SILENCE_SECONDS`)
        self.authority_epoch: object = None  # the shared gateway's epoch the last create or resume answered
        self.turn_pending = False  # a prompt went out and its turn has not started (or ended) yet
        # The undeclared event types the submitted turn has brought before any of TURN_PROGRESS_EVENTS; None
        # before the first prompt, once the watch ends, and after the notice (`_watch_turn`).
        self.turn_unknown: list[str] | None = None
        self.turn_unknown_count = 0
        # Every undeclared type a notice has named, for the life of this TUI and its gateway, whatever the session.
        self.unknown_named: set[str] = set()
        # While a slash command the person typed runs (its handler, or the answer to a call made for it), a call made
        # is that command's (`Transcript.command` says which), and its echo stays open until every such call is
        # answered (`_run_slash`).
        self.pending: dict[int, _Pending] = {}
        # Keys read while something else had the loop (a respawn's waits, the cursor query after fg), acted on by the
        # next `_take_input` in the order they were typed.
        self.held_input: list[Key | Paste | Mouse] = []
        self.menu_index = 0
        # The composer text Esc or a history recall (Up/Down, vim `j`/`k`, Ctrl+R) closed the `/` menu on; it stays
        # closed over that text, so a recalled `/model` walks on with Up/Down and sends as it is on Enter.
        self.menu_closed: str | None = None
        # The composer text the person's own typing left (a printable key or Backspace), else None: a mid-line `/name`
        # opens the menu only over it, so a recalled, pasted or loaded text opens none until the next typed key.
        self.menu_typed: str | None = None
        # (text, token start) of the mid-line menu Down moved into; until then Up and Down are the composer's and
        # Enter sends the line (`_menu_moves`, `_menu_enter`).
        self.menu_engaged: tuple[str, int] | None = None
        # Where the open completion menu is drawn: under the composer (True) or in the slot above it (False); None
        # while no menu is open. Decided as it opens and kept while it stays open (`_place_menu`).
        self.menu_below: bool | None = None
        self.menu_under: list[Line] = []  # the menu's rows as `_slot_lines` last made them, while it is drawn under
        self.panel_shown = False  # the plan panel was in the slot `_slot_lines` last made: it gets its blank rows
        self.plan_folded = False  # Ctrl+P: the plan is its header alone, for the rest of the session
        self.plan_room_collapsed = False  # the plan the slot drew last was its header alone for want of rows
        self.tail_spacer = False  # `_tail` put a blank row above the working row, the first row to give way
        self.badge_cache: tuple[object, tuple[Line, ...]] = (None, ())  # `_badge_forms`' last forms and their key
        self.kanban_rows: tuple[Mapping[str, Any], ...] = ()
        self.kanban_row_refs: dict[int, Any] = {}
        self.kanban_clickable: dict[int, Any] = {}
        self.kanban_focus: KanbanView | None = None
        self.kanban_suspended: KanbanView | None = None
        # Drafts that lost the single resume slot, and unresolved write outcomes; both outlive a view.
        self.kanban_parked: list[KanbanView] = []
        self.kanban_blocked_actions: dict[tuple[Any, str], Any] = {}
        self.kanban_needs_you: int | None = None
        self.kanban_needs_known = False
        self.kanban_needs_board_present = False
        self.kanban_needs_board = ""
        self._kanban_needs_results: SimpleQueue[tuple[str, int | None, bool]] = SimpleQueue()
        self._kanban_needs_pending = False
        self._kanban_needs_at = -1e9
        self._kanban_needs_thread: Thread | None = None
        self.watch_actions: WatchActionStrip | None = None
        self.kanban_room = 0
        self.pager: Pager | None = None
        self.copy_noted_at: float | None = None  # when the pager's footer or `copy_note` started saying what a copy did
        self.copy_note: Notification | None = None  # what a copy on the main screen did, on the notice row meanwhile
        # The main screen's selection, by the rows the live region printed (`LiveRegion.doc_row`), each selected row's
        # line as the screen showed it when the mouse last moved it (`_keep_selection_true`).
        self.selection = Selection()
        self.selected_lines: dict[int, Line] = {}
        self.button_held = False  # a press on the main screen or in a pager whose release has not come
        self.copied_at: float | None = None  # when the last drag on the main screen copied, on `clock`
        self.report_at: float | None = None  # when the last mouse report was decoded, on `clock`
        self.platform = sys.platform  # where `copy_route` looks for `pbcopy`
        self.pbcopy: Callable[[str], bool] = partial(pbcopy, environ=environ)
        self.tmux_over_ssh: Callable[[Mapping[str, str]], bool] = tmux_client_over_ssh  # `copy_route`'s tmux question
        # The clipboard's text a Ctrl+V pastes when Hermes found no image there (`clipboard_text`); tests pass their own
        self.read_clipboard_text: Callable[[], str | None] = read_clipboard_text or (lambda: clipboard_text(
            self.environ, self.platform, lambda env: self.tmux_over_ssh(env)))
        self.question_view: Pager | None = None  # the pager Ctrl+O opened over the open question, while it is open
        # What reads the bot board (Ctrl+S, `/bots`) off this thread: made when it first opens, kept for the session
        # and paused while the board is closed, so a read stuck on a stalled file system never adds a thread.
        self.board_reader: BoardReader | None = None
        self.make_board_reader: Callable[..., BoardReader] | None = None  # `bot_board.BoardReader` when None
        self.dag_history_reader: DagHistoryReader | None = None
        self.make_dag_history_reader: Callable[..., DagHistoryReader] | None = None
        self.dag_resume_reader: DagResumeReader | None = None
        self.make_dag_resume_reader: Callable[..., DagResumeReader] | None = None
        self.dag_resume_pending: _DagResumeFence | None = None
        self.session_cwd = ""
        self.diff_reader: Any = None
        self.make_diff_reader: Callable[..., Any] | None = None
        # What a clarify question shows above it when the model wrote its explanation only as reasoning; a test seam.
        self.read_silent_lead: Callable[[str, str, str], str] = read_silent_lead
        self.redraw_after_pager = False  # a full redraw the main screen is owed once the pager is left
        # The wheel turned up on the main screen: reports are off, so the terminal scrolls its own scrollback as in any
        # shell, until the next key or paste takes them back (`_take_main_mouse`).
        self.wheel_lent = False
        self.hud: HudSnapshot | None = None
        self.goal: Mapping[str, Any] | None = None  # Hermes' standing /goal, as its last `session.control.update` said
        self.retired_plan = ""  # the text of a finished plan the panel no longer draws (`_retire_finished_plan`)
        self.plan_seen_open = False  # the panel has had a plan with an item left since the last one retired
        # The session and the highest catch `seq` this transcript has accounted for (`_print_catches`).
        self.catch_seen: tuple[str, int] | None = None
        # The background-process row (`background`): the session whose processes these are, the ones still running
        # (oldest first), when each was last seen with no turn running and nothing to wake the session on its exit
        # (on `clock`), and the ones that then ended unreported, in the order they ended, with when the first did
        # (on `wall_clock`).
        self.bg_session = ""
        self.bg_running: tuple[BackgroundProcess, ...] = ()
        self.bg_quiet: dict[str, float] = {}
        # The background processes a `terminal` result said Hermes will wake the session for (`notify_on_complete`
        # true, or watch patterns), by Hermes' process id, each with its first watch pattern ("" for none): Hermes
        # writes `processes.json` at the spawn, before it sets those flags, so the checkpoint says neither until
        # something else rewrites it (`_take_waking`).
        self.bg_waking: dict[str, str] = {}
        self.bg_done: tuple[tuple[BackgroundProcess, ...], float] | None = None
        self.bg_drawn: int | None = None  # the row's clock second the last frame showed (`_background_second`)
        self.bg_on_info = False  # whether the info line `_info_line` last made has the row (it can give way: `info_line`)
        self.bg_row_shown = False  # whether the last frame drew it (a frame can be too short for the info line)
        # The poller's refresh count at the last turn's end: an older read may predate that end (`_take_background`).
        self.bg_after = 0
        self.notification: Notification | None = None  # Hermes' out-of-band notice, shown above the composer
        self.exit_armed_at: float | None = None
        self.exit_armed_by_interrupt = False  # whether the press that armed it interrupted a turn (`_exit_said`)
        self.exit_code: int | None = None
        self.end_reason = ""  # set where the TUI ends a session it did not choose to leave (`DROPPING_END_REASONS`)
        self.farewell = ""
        self.banner_facts: dict[str, str] | None = None  # the header, flushed above the next frame
        self.banner_record: dict[str, str] | None = None  # kept, so a full redraw can print it again
        self.logo_due = False  # the block logo goes above the banner flushed next
        self.in_launch_session = True  # the logo is the start's: it is not repeated for /new or a switch
        self.launch_look = DEFAULT_LAUNCH  # the launch look the logo, the banner's title and the card are drawn in
        self.launch_picker: LaunchPicker | None = None  # /theme's picker, while open; its highlight is previewed
        self.card_state = CARD_NONE
        self.kept_card: tuple[LaunchFacts, Skills | None] | None = None
        self.card_room = 0  # the rows the live card was last fitted to: the form it is kept in once the prompt goes
        self.whats_new = ""  # the version whose What's new goes under the launch card: once, after an update
        self.whats_new_recorded = False  # it was drawn, and recorded as said (`_card_lines`)
        # The once-a-day ask for npm's latest release (`run` starts it; None while off or without an OMH home), and
        # what asks.
        self.update_check: UpdateCheck | None = None
        self.fetch_latest = fetch_latest
        # The installed OMH generation (`generation_watch`), read from this process's own venv at its start; None off
        # an installer generation. `installed` is the generation `current` names when it is not this TUI's own, with
        # its label; the slot asks about it once (`update_asked`), and a Restart picked waits in `relaunch_label`
        # until no turn runs (`relaunch_said`: the hold last said).
        self.generation_watch: GenerationWatch | None = watch_for(sys.prefix)
        self.installed = ""
        self.installed_label = ""
        self.update_asked = ""
        self.update_question = ""  # the open question's request id (`_ask_locally`), to close it if the pointer returns
        self.relaunch_label = ""
        self.relaunch_said = ""
        # Hermes' skills, regrouped for the card: the last launch's (last-known) from startup, the session's once
        # `session.info` says.
        self.session_skills: Skills | None = None
        self.skills_due: float | None = None
        # The Hermes profile `session.create` named: the snapshot's key with the Hermes home; "" when it named none.
        self.launch_profile = ""
        self.snapshot_kept: Skills | None = None  # the skills this process last wrote to the snapshot
        self.last_session_row: Any = None  # the last stored session, for the card while it is live
        self.redraw_at: float | None = None  # when a settled resize redraws everything
        self.busy_since = 0.0  # when the running turn (or the prompt still waiting for it) started
        self.turn_speed_start: float | None = None  # wall-monotonic start for observed TTFT telemetry
        self.turn_first_token_at: float | None = None  # first streamed token timestamp for TTFT & decode tok/s
        self.turn_usage_seen = False  # True once a real turn usage block with output tokens arrived
        self.turn_had_tool = False  # True once a tool event ran in this turn (excludes tool latency from tok/s)
        self.tip_turn: float | None = None  # the turn (its `busy_since`) whose working row shows TIPS[tip_index]
        self.tip_index = -1  # moves on as the next turn's working row first shows a tip
        self.turn_waited = 0.0  # the part of that turn questions waited on the person, the waits that ended
        self.waiting_since: float | None = None  # when the open question (or the first of those back to back) opened
        self.image_count = 0  # the highest `[Image #N]` this run gave or a resumed session's history holds
        # Hermes holds an image only from its staging for a prompt until it admits that prompt's turn: `staged` are
        # the paths it named for the last prompt.submit. `claim` says where the prompt that stages images stands: none
        # out (CLAIM_OPEN), its images being staged (CLAIM_STAGING), or sent and not yet taken (CLAIM_SUBMITTED); off
        # CLAIM_OPEN, what would stage another image or send another prompt waits in `after_claim` (`_after_claim`),
        # each with whether it sends a prompt, which also waits for the `intakes` (stagings a paste, a drop or
        # `/image` made, until their answers have sent the detach). `unsent` are the prompts taken that have not
        # gone as prompt.submit yet, which Esc, a session switch or a new gateway gives back (`_give_back_unsent`).
        self.staged: list[str] = []
        self.claim = CLAIM_OPEN
        self.after_claim: deque[tuple[bool, Callable[[], None]]] = deque()
        self.intakes: list[Intake] = []
        self.intake_answering: Intake | None = None  # the intake whose answer is being handled (`_take_attachment`)
        self.held_submits: list[HeldSubmit] = []  # submits waiting on the pastes they were typed with
        self.unsent: list[UnsentPrompt] = []
        self.image_epoch = 0  # moves on with each new gateway or session: a staging answered after it sends nothing
        # The preview of each attached image Hermes rendered (`_request_preview`), by its `[Image #N]` label, at most
        # PREVIEW_KEEP of the newest, without the transmit; and the kitty image ids already sent to the terminal.
        self.previews: dict[str, Preview] = {}
        self.shown_images: dict[tuple[str, int, int], None] = {}  # tool images drawn, by file revision (bounded)
        self.inline_placed: set[int] = set()  # sent to the main screen's image store, the one its placeholders show
        self.rendering: set[str] = set()  # the labels whose `image.render` is still out
        # Echoes of prompts sent with an image still rendering, each with the transcript it is in and the time it is
        # printed by at the latest (`_release_previews`).
        self.preview_waits: list[tuple[Transcript, UserBlock, float]] = []
        # Kitty transmits answered while the alternate screen was up: written once the main screen is back.
        self.transmits_owed: list[tuple[int, str]] = []
        self.picker: SessionPicker | None = None
        self.path_word = ""  # the `@` token `complete.path` was last scheduled for
        self.path_due: float | None = None  # when that call goes out (debounced)
        self.path_seq = 0  # the newest call; an answer to an older one is stale
        self.path_items: list[PathItem] = []
        self.connection_ops: set[str] = set()  # `connection.request` operations already named in a notice
        self.roster = Roster()  # the running turn's subagents
        self.list_selected: str | None = None  # the agent list's highlighted row while the list has the keys
        self.listed: tuple[str, ...] = ()  # the agent id of each list row as the agent view last drew them, top first
        self.tree_selected: str | None = None  # the dag tree's highlighted row while the tree has the keys
        self.tree_arrival = Arrival()  # the dag tree's rows as they come on screen
        self.dock_moved = False  # the last frame drew the agent view with its motion on (`_dock_moves`)
        self.tree_folds: dict[str, bool] = {}  # the dag tree's rows the person folded (False) or opened (True)
        self.tree_run = ""  # the run those folds belong to (`dag_tree.run_key`); a new run, or session, starts none
        self.tree_second = -1  # the whole wall second the tree's clocks were last drawn at (`_tree_second_due`)
        self.alert_second = -1  # the same for the wait's row (`_pending_wait`)
        # The longest wait the last frame named, with the session it was this one's in, and the end line its end left
        # (glyph, words, when on `clock`) while nothing else waits (`_wait_state`).
        self.wait_primary: tuple[str, Wait] | None = None
        self.wait_end: tuple[str, str, float] | None = None
        self.wait_askable: dict[str, bool] = {}  # whether each waited-on process's end can be seen (`askable`)
        self.tree_state: TreeState | None = None  # what the tree's keys need, as the agent view last drew it
        # The dag run that is over, which the view no longer draws, and when its graph had last moved (`_run_gone`)
        self.retired_run: tuple[str, float] | None = None
        self.tree_size = (0, 0)  # the width and the rows the agent view last drew the tree in
        self.log_agent = ""  # the agent whose log the pager shows; "" for every other pager
        self.tail_asked_at: float | None = None  # when the last `subagent.tail` went out
        self.tail_open = False  # that call has no answer yet
        self.tail_misses: dict[str, int] = {}  # agent id -> answers in a row without a tail
        # The cells a click opens, as last drawn: rows above the region's last row → the entries on that row.
        self.clickable: dict[int, tuple[Hit, ...]] = {}
        self.chart_clickable: tuple[ChartView, int, tuple[Hit, ...]] | None = None
        self.frame_budget: Budget | None = None  # the rows the last frame gave each part of the region
        self.frame_tall = False  # the last frame drew the `/resume` cards past an ordinary slot's cap (`tall_cap`)
        self.frame_busy = False  # the last frame was drawn while a turn ran
        # The rows the agent view wanted, the rows it got and the tail's working rows in the last frame drawn while a
        # turn ran (`_held_view_rows`).
        self.view_hold: tuple[int, int, int] | None = None
        # Until the first prompt the region reaches the screen's last row (`_render`): the launch's logo and banner on
        # top, the composer on the bottom rows, the rows between them empty.
        self.launch_layout = True
        self.mouse_off_at: float | None = None  # when `_set_mouse` last turned reports off; None before that
        self.wake: int | None = None  # the gateway client's wake descriptor, which `run` selects on with the input
        self.input_at = 0.0  # when input last arrived, on `clock`
        self.background: str | None = None  # the terminal's background as it reported it; None when it did not
        self.background_named_dark = False  # no colour reported, but `COLORFGBG` named the background dark
        self.usage_output: int | None = None  # the session's `output` counter, as the last usage block said
        self.usage_calls: int | None = None  # its `calls` counter, from the same block
        self.turn_output_base: int | None = None  # that counter as the running turn began
        self.turn_calls_base: int | None = None  # and the calls counter then
        # The counter was seen starting over at a turn (`_take_usage`), so every later turn counts from 0.
        self.usage_restarts = False
        self.turn_streamed = 0.0  # what the turn streamed since the counter last moved, in tokens (`streamed_tokens`)
        self.turn_shown = 0  # the most tokens the working row has said this turn: it never goes back
        self.spinner_verb = ""  # Hermes' last spinner verb this turn: it stays in the verb slot while a status says more
        self.session_title = ""  # Hermes' auto-title for the session (`session.title`)
        self.shown_title: str | None = None  # the terminal title last written
        self.title_words = ""  # what that title was cut from: the same words need no new cut
        # The info line's right side last composed: what it showed, and the theme and HUD snapshot it was composed with.
        self.info_held: tuple[tuple[object, ...], Theme, HudSnapshot | None, tuple[Line, ...], frozenset[Line]] | None = None
        self.title_pushed = False
        self.progress_shown = False  # OSC 9;4 working was the last progress written (`_write_progress`)
        # The last OSC 7501 report written (`_write_program_status`): its state word and kind; None: nothing reported
        self.program_status_shown: tuple[str, str] | None = None
        self.herdr = HerdrReporter(self.environ)  # the title's state, told to herdr inside a herdr pane
        self.background_mode = BACKGROUND_AUTO
        self.dirty = True
        self.last_render = -math.inf

    # ── startup ──

    def startup(self, wait: Callable[[], bool] | None = None, timeout: float = CALL_ANSWER_SECONDS) -> None:
        """Open or resume the session, then ask for Hermes' settings and for the session's command catalog.

        `wait` and `timeout` are the session call's `cancel` and deadline (`_run` passes its `_LaunchWait`, which
        says on the shell's terminal what the launch waits for and never cancels).

        Only the session call is awaited: the first frame needs nothing else.
        The settings (`config.get`) and the catalog (asked for after the
        session and naming it, because Hermes discovers project-local skills
        for the session's workspace) are answered in the loop like any call
        made during the session. The session call waits
        `CALL_ANSWER_SECONDS`, as Hermes' own TUI waits for its calls. Raises
        `GatewayCallError`, `GatewayTimeout` or `GatewayUnavailable` from the
        session call; the caller turns each into `FALLBACK_EXIT`, except a
        resume Hermes refused as itself (`RESUME_REFUSED_AT_LAUNCH`).
        """
        resume = self.environ.get("HERMES_TUI_RESUME", "")
        waiting: dict[str, Any] = {"timeout": timeout} if wait is None else {"timeout": timeout, "cancel": wait}
        if resume:
            result = self.client.call("session.resume", {"session_id": resume, "cols": self.size[0]}, **waiting)
        else:
            result = self.client.call("session.create", self._create_params(), **waiting)
        info = result.get("info")
        self.launch_profile = as_text(info.get("profile_name")) if isinstance(info, dict) else ""
        home = self._snapshot_home()
        # Last-known until the session's own skills: its create answer's info (a shared gateway's carries them
        # all), or the session.info after Hermes' build (a lazy create's names none).
        self.session_skills = read_snapshot(home, *self._snapshot_key()) if home is not None else None
        self._adopt_session(result, fallback_stored=resume)
        self._request("config.get", {"key": "full"}, self._take_settings, self._on_settings_refused)
        self._refresh_catalog()
        pick = not resume and self.environ.get(PICK_SESSION_ENV) == "1"  # a bare `omh --resume`: pick one at once
        if not resume and not pick:
            self._ask_last_session()
            self._whats_new_on_launch()
        self._read_default()
        self.banner_record = self._banner_record(result, resumed=self.stored_id if resume else "")
        self.banner_facts = dict(self.banner_record)
        self.logo_due = True
        self._load_launch_look()
        self.card_state = CARD_NONE if resume else CARD_LIVE
        if not resume and self.session_skills is None:
            self.skills_due = self.clock() + SKILLS_WAIT_SECONDS
        if resume:
            proofs: list[tuple[Any, profile_sessions.RenderedRowProof]] = []
            self._draw_history(result.get("messages"), out_proofs=proofs)
            self._queue_resume_acks(result, proofs, requested_target=resume)
            self._notice_paused_queue()
        relaunched = self.environ.get(UPDATED_ENV) in (UPDATED_PLAIN, UPDATED_PLAN)
        # After an update the gateway's old code is said once, as the line that names `/gateway restart`: the launch
        # hint saying the same with Hermes' terminal command is left out then.
        stale = relaunched and self._gateway_left_on_old_code()
        self._say_gateway_health(skip_stale=stale)  # under a resumed session's history, where the launch's screen ends
        if stale:
            self.transcript.add_notice(GATEWAY_UPDATE_NOTICE, NOTICE_WARN)
        self._redeliver(result.get("open_requests"))
        self.agent_arrived = self._receive_agent_handoff()
        if self.agent_arrived:
            return  # no implicit continue on a handoff, even for a session with unfinished work
        if resume and relaunched:
            self._say_work_left(result)
        elif resume:
            self._offer_resume_continue(result)
        if pick:
            self._sessions("")

    def _snapshot_home(self) -> Path | None:
        """Where the launch card's skills snapshot is kept; None without an OMH home, or when `session.create` named
        no profile to key it by (then it is neither read nor written)."""
        return self._omh_home() if self.launch_profile else None

    def _snapshot_key(self) -> tuple[str, str]:
        """The Hermes home and profile the launch card's skills snapshot is for: another one's skills are never drawn."""
        return self.environ.get("HERMES_HOME", ""), self.launch_profile

    def _omh_home(self) -> Path | None:
        home = (self.environ.get("OMH_HOME") or "").strip()
        return Path(home) if home else None

    def _seen_store(self) -> SessionSeenStore | None:
        from .session_seen_store import SessionSeenStore, seen_db_path

        if self._seen_store_closed:
            return None
        db_path = seen_db_path(self._omh_home())
        if db_path is None:
            return None
        if self.seen_store is None or self.seen_store.path != db_path:
            if self.seen_store is not None:
                self.seen_store.close(wait=True)
            self.seen_store = SessionSeenStore(db_path)
        return self.seen_store

    def _gateway_provenance_ok(
        self,
        result: Mapping[str, Any] | None = None,
        *,
        profile: str,
        session_id: str,
        resume: bool = False,
    ) -> bool:
        if any((self.environ.get(key) or "").strip() for key in contract.STRIPPED_GATEWAY_ENV):
            return False
        if not profile or not session_id or not self.launch_profile or profile != self.launch_profile:
            return False
        if result is not None:
            info = result.get("info")
            if resume:
                if not isinstance(info, Mapping):
                    return False
                info_profile = as_text(info.get("profile_name")).strip()
                if not info_profile or info_profile != profile:
                    return False
            else:
                if result.get("subagent_id"):
                    return False
                if isinstance(info, Mapping):
                    info_profile = as_text(info.get("profile_name")).strip()
                    if info_profile and info_profile != profile:
                        return False
            res_profile = as_text(result.get("profile")).strip()
            if res_profile and res_profile != profile:
                return False
            if resume:
                stored_sid = as_text(result.get("stored_session_id")).strip()
                if stored_sid:
                    res_sid = stored_sid
                else:
                    resumed_sid = as_text(result.get("resumed")).strip()
                    key_sid = as_text(result.get("session_key")).strip()
                    if resumed_sid and key_sid and key_sid != resumed_sid:
                        return False
                    res_sid = resumed_sid or key_sid
            else:
                res_sid = as_text(result.get("session_id")).strip()
            if not res_sid or res_sid != session_id:
                return False
        return True

    def _queue_resume_acks(
        self,
        result: Mapping[str, Any],
        proofs: Sequence[tuple[Any, profile_sessions.RenderedRowProof]],
        *,
        requested_target: str = "",
    ) -> None:
        if (
            not proofs
            or result.get("hydrating")
            or result.get("messages_omitted")
            or not self._gateway_provenance_ok(
                result, profile=self.launch_profile, session_id=self.stored_id, resume=True
            )
        ):
            return
        key = (self.launch_profile, self.stored_id)
        if requested_target:
            self._requested_session_ids[key] = requested_target
        live_ids = self.transcript.live_block_ids()
        truncated_before_tail = False
        first_live_rid: int | None = None
        for block, proof in proofs:
            if id(block) in live_ids:
                if first_live_rid is None:
                    first_live_rid = proof.row_id
                self._pending_transcript_acks.append((self.launch_profile, self.stored_id, block, proof))
            else:
                truncated_before_tail = True
        if truncated_before_tail and first_live_rid is not None:
            self._resume_window_starts[key] = first_live_rid
        else:
            self._resume_window_starts.pop(key, None)

    def _clear_pending_seen_acks(self) -> None:
        self._pending_transcript_acks.clear()
        self._pending_turn_candidates.clear()
        self._resume_window_starts.clear()

    def _ack_rendered_rows(
        self,
        *,
        profile: str,
        session_id: str,
        row_ids: Sequence[int],
        row_proofs: Sequence[profile_sessions.RenderedRowProof] | None = None,
        require_active_home: bool = True,
        expected_identity: tuple[int, int] | None = None,
        requested_session_id: str | None = None,
        window_start_id: int | None = None,
        turn_candidates: Sequence[tuple[Sequence[int], Sequence[profile_sessions.RenderedRowProof]]] | None = None,
        coalesce_key: object | None = None,
    ) -> Future[bool] | None:
        from . import profile_sessions

        store = self._seen_store()
        if store is None or not profile or not session_id or not row_ids:
            return None
        ids = tuple(row_ids)
        proofs = tuple(row_proofs) if row_proofs is not None else None
        candidates = (
            tuple((tuple(mids), tuple(mproofs)) for mids, mproofs in turn_candidates)
            if turn_candidates
            else None
        )
        environ = dict(self.environ)

        def _run_ack() -> bool:
            return profile_sessions.ack_rendered_rows(
                environ,
                profile=profile,
                session_id=session_id,
                row_ids=ids,
                row_proofs=proofs,
                require_active_home=require_active_home,
                expected_identity=expected_identity,
                seen_store=store,
                requested_session_id=requested_session_id,
                window_start_id=window_start_id,
                turn_candidates=candidates,
            )

        if coalesce_key is not None:
            future = store.submit_coalesced(coalesce_key, _run_ack, wake=self._wake_loop)
        else:
            future = store.submit(_run_ack, wake=self._wake_loop)
        if future is not None:
            self.last_seen_ack = future
        return future

    def _flush_pending_transcript_acks(self, cols: int, rows: int) -> None:
        if (not self._pending_transcript_acks or self.pager is not None
                or self._screen_transcript() is not self.transcript or cols <= 0 or rows <= 0):
            return
        pending = self._pending_transcript_acks
        self._pending_transcript_acks = []
        taken_ids = {id(block) for block in self.transcript.last_taken_blocks}
        painted_ids = self.transcript.painted_block_ids
        live_ids = self.transcript.live_block_ids()
        grouped: dict[tuple[str, str], list[profile_sessions.RenderedRowProof]] = {}
        remaining: list[tuple[str, str, object, profile_sessions.RenderedRowProof]] = []
        for profile, session_id, block, proof in pending:
            if profile != self.launch_profile or session_id != self.stored_id:
                continue
            if isinstance(block, (UserBlock, AssistantBlock)) and block.text != proof.text:
                continue
            block_id = id(block)
            if block_id in taken_ids or (proof.role == "user" and block_id in painted_ids):
                grouped.setdefault((profile, session_id), []).append(proof)
            elif block_id in live_ids:
                remaining.append((profile, session_id, block, proof))
        self._pending_transcript_acks = remaining
        remaining_keys = {(profile, session_id) for profile, session_id, _b, _p in remaining}
        for (profile, session_id), proofs in grouped.items():
            key = (profile, session_id)
            turn_candidates: list[tuple[tuple[int, ...], list[profile_sessions.RenderedRowProof]]] = []
            kept_turn_batches: list[tuple[tuple[int, ...], list[tuple[Any, profile_sessions.RenderedRowProof]]]] = []
            for mid_ids, mid_items in self._pending_turn_candidates.get(key, ()):
                ready_mid: list[profile_sessions.RenderedRowProof] = []
                pending_mid: list[tuple[Any, profile_sessions.RenderedRowProof]] = []
                for mid_block, mid_proof in mid_items:
                    if isinstance(mid_block, (UserBlock, AssistantBlock)) and mid_block.text != mid_proof.text:
                        continue
                    mid_bid = id(mid_block)
                    if mid_bid in taken_ids or mid_bid in painted_ids:
                        ready_mid.append(mid_proof)
                    elif mid_bid in live_ids:
                        pending_mid.append((mid_block, mid_proof))
                if ready_mid:
                    turn_candidates.append((mid_ids, ready_mid))
                if pending_mid:
                    kept_turn_batches.append((mid_ids, pending_mid))
            if kept_turn_batches:
                self._pending_turn_candidates[key] = kept_turn_batches
            else:
                self._pending_turn_candidates.pop(key, None)

            if key in remaining_keys:
                req_sid = self._requested_session_ids.get(key)
                win_start = self._resume_window_starts.get(key)
            else:
                req_sid = self._requested_session_ids.pop(key, None)
                win_start = self._resume_window_starts.pop(key, None)
            self._ack_rendered_rows(
                profile=profile,
                session_id=session_id,
                row_ids=[proof.row_id for proof in proofs],
                row_proofs=proofs,
                requested_session_id=req_sid,
                window_start_id=win_start,
                turn_candidates=turn_candidates or None,
            )

    def _load_launch_look(self) -> None:
        """The launch look saved under the OMH home; a name OMH does not have is said once, and spectrum used."""
        home = self._omh_home()
        saved = read_launch_choice(home) if home is not None else None
        if saved is None:
            return
        if saved.strip().lower() in LAUNCH_PRESETS:  # a hand-edited `GRAPHITE` is graphite; it is written lowercase
            self.launch_look = saved.strip().lower()
            self.theme = self._themed()
        elif home is not None:
            self.transcript.add_notice(LAUNCH_UNKNOWN_NOTICE.format(name=saved, path=theme_store_path(home)), NOTICE_WARN)

    def _say_gateway_health(self, skip_stale: bool = False) -> None:
        """Say once, at launch, why Hermes' gateway needs a restart and the command, read from its files alone.

        The shared gateway's files are in the root home; a profile running its
        own gateway has them in its own. Nothing is restarted, and nothing
        is said when the files show nothing (`gateway_notices`). `skip_stale`
        leaves out the old-plugin-code hint, which a TUI relaunched for an
        update says itself (`GATEWAY_UPDATE_NOTICE`).
        """
        from ..maintenance.hermes_gateway import (
            NOTICE_STALE_BUNDLE,
            gateway_notice_home,
            gateway_notices,
            local_proxy_auth_notice,
        )

        history = history_path(self.environ)
        if history is None:
            return
        current = history.parent
        root = current.parent.parent if current.parent.name == "profiles" else current
        homes = [gateway_notice_home(root)]
        if current != root:
            homes.append(gateway_notice_home(current, current.name))
        for home, label, command in homes:
            for notice in gateway_notices(home, label=label, restart_command=command):
                if not (skip_stale and notice.kind == NOTICE_STALE_BUNDLE):
                    self.transcript.add_notice(notice.launch_text or notice.text, NOTICE_WARN)
        proxy_notice = local_proxy_auth_notice(current)
        if proxy_notice is not None:
            self.transcript.add_notice(proxy_notice.text, NOTICE_WARN)

    def _whats_new_on_launch(self) -> None:
        """Put this version's What's new under the launch card when it is due (`whats_new.is_due`), to be recorded as
        said once it is drawn; a new install, or a version with no entry, records the version now and shows nothing."""
        home = self._omh_home()
        if home is None:
            return
        if whats_new_due(home, __version__):
            self.whats_new = __version__
        elif read_shown(home) != __version__:
            record_shown(home, __version__)

    def _start_update_check(self) -> None:
        """Name a newer release beside the badge: the one kept under the OMH home at once, and npm's latest, asked on
        a thread, once its day is up; nothing at all while it is off or without an OMH home to keep the answer in."""
        home = self._omh_home()
        if home is None or update_check_off(self.environ, home):
            return
        self.update_check = UpdateCheck(home, __version__, fetch=self.fetch_latest, now=self.wall_clock)
        self.update_check.start(self._wake_loop)

    def _take_thread_fault(self) -> None:
        """The first background-thread exception `faults` kept, said once in the transcript as a warning."""
        if self.faults.take_thread_fault():
            self.transcript.add_notice(THREAD_FAULT_NOTICE, NOTICE_WARN)
            self.dirty = True

    def _take_update_check(self) -> None:
        if self.update_check is not None and self.update_check.take():
            self.dirty = True

    def _update_notice(self) -> tuple[Line, ...]:
        """While a newer release is known, the info line's update notice, longest first: `v4.0.5 available · omh
        update` (the warning colour, then the hint's), then `↑ v4.0.5` (the warning colour). Once `omh update`
        installed another generation under this TUI, `restart to update` in its place: what npm has is not news then.
        """
        if self.installed:
            return ((Span(RESTART_TO_UPDATE, self.theme.warn),),)
        latest = self.update_check.latest if self.update_check is not None else ""
        if not latest:
            return ()
        warn, hint = self.theme.warn, self.theme.hint
        return ((Span(UPDATE_NOTICE.format(latest=latest), warn), Span(UPDATE_NOTICE_HOW, hint)),
                (Span(UPDATE_NOTICE_SHORT.format(latest=latest), warn),))

    def _ask_last_session(self) -> None:
        """Ask for the stored sessions, to say under the banner where the last one is; a refusal says nothing."""
        self._request("session.list", {"limit": LAST_SESSION_LIMIT}, self._on_last_session, lambda error: True)

    def _on_last_session(self, result: Mapping[str, Any]) -> None:
        """Name the newest other session that has messages, unless the person has started already."""
        started = any(not isinstance(block, NoticeBlock) for block in self.transcript.blocks)
        row = next((row for row in session_rows(result) if row.id != self.stored_id and row.message_count > 0), None)
        if row is not None and not started and self.card_state == CARD_LIVE:
            self.last_session_row = row  # the card says it
            self.dirty = True
        elif row is not None and not started:
            self.transcript.add_notice(LAST_SESSION_NOTICE.format(label=row.label, id=row.id))

    def _banner_record(self, result: Mapping[str, Any], resumed: str) -> dict[str, str]:
        info = result.get("info")
        cwd = (as_text(info.get("cwd")) if isinstance(info, dict) else "") or self._create_params().get("cwd", "")
        return {"cwd": short_path(cwd, self.environ.get("HOME", "")), "resumed": resumed}

    def _redeliver(self, open_requests: object) -> None:
        """A resumed session's open requests, delivered as live ones."""
        for entry in open_requests if isinstance(open_requests, list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and isinstance(entry.get("method"), str):
                params = entry.get("params")
                self._on_server_request(ServerRequest(entry["id"], entry["method"], params if isinstance(params, dict) else {}))

    def _draw_history(
        self,
        messages: object,
        into: Transcript | None = None,
        *,
        out_proofs: list[tuple[Any, profile_sessions.RenderedRowProof]] | None = None,
    ) -> None:
        """A resumed session's earlier turns as transcript blocks: prompts, replies, and each tool call one row as
        a live call draws it (`Transcript.add_recorded_tools`); the calls between two messages with words are one
        group, with no row between them. A user row Hermes wrote itself (`machine_row_line`) is one dim row, not
        a prompt.

        Only the last `REDRAW_TAIL_ROWS` rows of them are printed; /history shows the rest. `into` draws them into
        another transcript (a subagent view's) after what it holds, printing nothing, and leaves main's image count.
        """
        if not isinstance(messages, list):
            return
        from . import profile_sessions

        transcript = into if into is not None else self.transcript
        tools: list[dict[str, Any]] = []
        tool_anchors: list[str] = []
        anchors: list[DagResumeAnchor] = []
        for msg_idx, message in enumerate(messages):
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            if role == "tool":
                tools.append(message)
                anchor_id = as_text(message.get("tool_call_id")) or f"msg-{msg_idx}"
                tool_anchors.append(anchor_id)
                if into is None:
                    anchor = extract_eligible_dag_call(message, anchor_id=anchor_id)
                    if anchor is not None:
                        anchors.append(anchor)
                continue
            text = as_text(message.get("text"))
            if role not in ("user", "assistant") or not text.strip():
                continue
            if tools:
                transcript.add_recorded_tools(tools, anchor_ids=tool_anchors)
                tools = []
                tool_anchors = []
            before_last = transcript.blocks[-1] if transcript.blocks else None
            machine = machine_row_line(message) if role == "user" else ""
            if machine:
                transcript.add_aside(NoticeBlock(machine, one_line=True))
            elif role == "user":
                transcript.add_user(text, known=self.known_slash, recorded=True)
                if into is not None:
                    continue
                # Its `[Image #N]` labels are taken: the next image this run attaches is numbered past them.
                self.image_count = max([self.image_count, *map(int, IMAGE_LABEL_NUMBERS.findall(text))])
            else:
                transcript.add_assistant(text)
            if into is None and out_proofs is not None and transcript.blocks and transcript.blocks[-1] is not before_last:
                rid = message.get("row_id")
                if isinstance(rid, int) and not isinstance(rid, bool) and rid > 0:
                    out_proofs.append((
                        transcript.blocks[-1],
                        profile_sessions.RenderedRowProof(
                            row_id=rid,
                            role=role,
                            text=text,
                            display_kind=as_text(message.get("display_kind")),
                        ),
                    ))
        if tools:
            transcript.add_recorded_tools(tools, anchor_ids=tool_anchors)
        if into is None:
            self.transcript.retake_tail(self.size[0], self.theme, REDRAW_TAIL_ROWS)
            self._schedule_dag_resume(anchors)

    def _take_settings(self, result: dict[str, Any]) -> None:
        """`config.get`'s answer: the effort its config sets, shown until the session says its own (Hermes sends it
        once it has built the session's agent, which it starts as the session opens) and kept for the sessions opened
        later. A level the session said stays (`effort_said`), even one equal to the config's; one the config set
        before is replaced. Vim mode (`display.vim_mode`) goes to the main composer only, the one that holds the draft
        even while a question's or a tell row's own composer has the keys; an answer that leaves it as it was leaves
        its editing mode as it was too. `display.timestamps` puts the clock times on each turn's done line and
        `display.show_cost` the session's cost on the info line, when Hermes' usage says one (`cost_label`).
        `display.busy_input_mode` is not read: whatever it says, what is sent during a turn waits in the TUI's queue
        (`_send_prompt`, `_run_slash`)."""
        self.timestamps_configured = display_on(result, "timestamps")
        self.show_cost = display_on(result, "show_cost")
        self.effort_configured = configured_effort(result)
        if not self.effort_said:
            self.effort = self.effort_configured
        draft = self._draft()
        if draft.vim != vim_mode(result):
            draft.set_vim(not draft.vim)
        # A question asked before the setting arrived: its open field follows.
        if self.slot is not None and self.slot.method == "clarify" and self.composer.vim != draft.vim:
            self.composer.set_vim(draft.vim)

    def _on_settings_refused(self, error: dict[str, Any]) -> bool:
        """A refused `config.get`, drift included (`contract.OPTIONAL_METHODS`): a notice says what goes without it."""
        message = as_text(error.get("message")) or "refused"
        self.transcript.add_notice(SETTINGS_REFUSED_NOTICE.format(code=error.get("code"), message=message), NOTICE_WARN)
        return True

    def _catalog_params(self) -> dict[str, Any]:
        return {"session_id": self.sid} if self.sid else {}

    def _take_catalog(self, result: Mapping[str, Any]) -> None:
        """Keep what completion and `/help` read from a `commands.catalog` result; a new warning is a notice.

        Hermes' warning says skill, quick-command or plugin discovery failed,
        or, when nothing failed, names the skills that share a built-in
        command's name and run only as `/skill <name>` (`collision_notes`).
        Only a failure is a notice: those notes come with every catalog Hermes'
        own bundled skills collide in, so they are kept for `/help` instead.
        """
        self.catalog_received = True
        self.catalog = catalog_pairs(result)
        self.catalog_skills = catalog_skill_names(result)
        self.known_slash = known_names(self.catalog)
        if self.transcript.resolve_recorded_prompts(self.known_slash, self.size[0], self.theme, REDRAW_TAIL_ROWS):
            self._full_redraw()  # a resumed prompt printed before the catalog answered draws its `/skill` now
        self.catalog_categories = catalog_categories(result)
        self.skill_count = catalog_skill_count(result)
        warning = as_text(result.get("warning")).strip()
        self.catalog_collisions = collision_notes(warning)
        if self.catalog_collisions:
            warning = ""
        if warning and warning != self.catalog_warning:
            self.transcript.add_notice(f"Hermes' command catalog: {warning}", NOTICE_WARN)
        self.catalog_warning = warning
        self.dirty = True  # the launch card can show the skill command count before session.info arrives

    def _refresh_catalog(self) -> None:
        """Ask for the command catalog of the live session; an answer for a session since left is dropped.

        A refusal, drift included (`contract.OPTIONAL_METHODS`), keeps the
        catalog the TUI has and says so: completion and `/help` then list
        only what it already knew, and the session goes on.
        """
        sid, generation = self.sid, self._session_generation
        self.catalog_received = False

        def current() -> bool:
            return sid == self.sid and generation == self._session_generation and request == self.catalog_request

        request = self.catalog_request = self._request(
            "commands.catalog",
            self._catalog_params(),
            lambda result: self._take_catalog(result) if current() else None,
            lambda error: self._on_catalog_refused(sid, error) if current() else True,
        )

    def _on_catalog_refused(self, sid: str, error: dict[str, Any]) -> bool:
        if sid == self.sid:
            message = as_text(error.get("message")) or "refused"
            self.transcript.add_notice(CATALOG_REFUSED_NOTICE.format(code=error.get("code"), message=message), NOTICE_WARN)
        return True

    def _create_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {"cols": self.size[0]}
        cwd = self.environ.get("HERMES_TUI_CWD") or self.environ.get("HERMES_CWD")
        if cwd:
            params["cwd"] = cwd
        return params

    def _adopt_session(self, result: Mapping[str, Any], fallback_stored: str = "") -> None:
        self._reset_places_scope()
        self._close_profile_picker()
        self._hold_persistent("Session changed")
        self.persistent_turn = None
        self.submission = None
        self._drop_dag_followup()
        if self.starting is not None and self.starting[2] != as_text(result.get("session_id")):
            # A prompt held for the default check was typed in the session being left: back to the draft.
            if not self.starting_from_colon:
                self._give_back_prompt(self.starting[0], self.starting_images)
            self.starting, self.starting_images, self.starting_from_colon = None, (), False
        self.sid = as_text(result.get("session_id"))
        self._session_generation += 1
        self._rewind_picker_from_colon = False
        self._session_picker_from_colon = False
        self.shared_gateway = bool(as_text(result.get("subscription_id")))
        self.pending_queue = PendingQueue()
        if self.shared_gateway:
            self.pending_queue.update(result, self.sid)
        info = result.get("info")
        self.model = as_text(info.get("model")) if isinstance(info, dict) else ""
        self.model_provider = as_text(info.get("provider")).strip() if isinstance(info, dict) else ""
        # The next session.usage says how full this session is.
        self.context_percent = self.context_used = self.context_max = None
        # The token counter is the session's own. An answer with none opened a session in which no API call has ended
        # on this gateway yet (Hermes sends its first usage block after one), so the counter stands at 0.
        usage = info.get("usage") if isinstance(info, dict) else None
        self.session_cost = cost_label(usage) or ""  # the cost is the session's own too
        self.usage_output = usage_count(usage, "output")
        self.usage_calls = usage_count(usage, "calls")
        if self.usage_output is None:
            self.usage_output = self.usage_calls = 0
        self.turn_output_base = self.turn_calls_base = None
        self.usage_restarts = False
        self.turn_streamed, self.turn_shown = 0.0, 0
        cwd = as_text(info.get("cwd")) if isinstance(info, dict) else ""
        self.session_cwd = cwd if cwd and os.path.isabs(cwd) else ""
        self._invalidate_diff_pager("session changed")
        self.transcript.cwd = cwd or str(self._create_params().get("cwd", ""))
        self.turn_pending = resumed_running(result)
        self.authority_epoch = result.get("authority_epoch")
        self.interrupting = self.queue_held = self.stop_asked = self.command_cut_in = False  # about the session left
        self.sent_now = []  # steers into the session being left: theirs to settle
        self._settle_unread_steers(STEER_TAKEN)
        self._settle_hermes_queued()
        self.hermes_next_due = None  # a wait for the left session's next turn
        self.turn_unknown = None  # the drift watch was for a turn of the session being left
        self.busy_since = self.clock()
        self.turn_speed_start = None
        self.turn_first_token_at = None
        self.turn_usage_seen = False
        self.turn_had_tool = False
        self.turn_waited = 0.0
        # Accept belongs to the session being left; this one says its own, here or in its first session.info.
        # Plan is the TUI's flag and stays as it was.
        self.mode_request_open = False
        self.mode_target = None
        if self.yolo_confirm_id is not None:
            confirm_id, self.yolo_confirm_id = self.yolo_confirm_id, None
            self.local_questions.pop(confirm_id, None)
            # It may still wait behind a question Hermes asked; it must not open in the session switched to.
            self.waiting_requests = deque(request for request in self.waiting_requests if request.id != confirm_id)
            if self.slot is not None and self.slot.request_id == confirm_id:
                self._close_slot()
        self.yolo_reported = None
        self.notification = None  # Hermes' notices are the session's
        self.session_title = ""
        self.rewind = self.rewind_picker = None  # a rewind names a row of the session being left
        if self.model_picker is not None:
            self.model_picker.cancel_key_entry()
            self.model_picker = None  # belongs to the session being left (clears in-flight key entry/busy state)
        self._provider_ops_inflight.clear()
        self.model_deferred = None
        self.model_asked = ""
        if self.model_confirm_id:
            confirm_id, self.model_confirm_id = self.model_confirm_id, ""
            self.local_questions.pop(confirm_id, None)
            self.waiting_requests = deque(request for request in self.waiting_requests if request.id != confirm_id)
            if self.slot is not None and self.slot.request_id == confirm_id:
                self._close_slot()
        self._model_switch_seq += 1
        self.colon = None
        self.colon_menu_index = 0
        self._leave_tell()  # what to tell Hermes was for a turn of the session being left
        self.approvals_off = self.yolo_by_tui = self.hermes_approvals_said = False
        self.effort_asked = ""
        self._effort_switch_seq += 1
        self.effort = self.effort_configured  # until this session says its own (Hermes' lazy info names none)
        self.effort_said = False
        self.effort_sent = self.effort_sent_for = ""
        self._take_session_state(info if isinstance(info, dict) else {})
        self._take_skills(info if isinstance(info, dict) else {}, opening=True)
        self._take_title(info if isinstance(info, dict) else {})
        if not self.launch_profile and isinstance(info, dict):
            info_profile = as_text(info.get("profile_name")).strip()
            if info_profile:
                self.launch_profile = info_profile
        stored = as_text(result.get("stored_session_id"))
        if not stored and fallback_stored:
            stored = as_text(result.get("resumed")) or as_text(result.get("session_key"))
        self._adopt_stored(stored or fallback_stored)
        self.turn_ours = self.auto_continue_out = False  # about the session being left; a reconnect carries its own
        if self.auto_continue is not None and self.auto_continue[0] != (self.stored_id or self.sid):
            self._hold_auto_continue(AUTO_CONTINUE_LEFT)  # `/new`, `/resume`, a new stored id: not that turn's session

    def _adopt_stored(self, stored: str) -> None:
        if not stored or stored == self.stored_id:
            return
        if self.stored_id and self.stored_id not in self.opened_ids:
            self.opened_ids = [*self.opened_ids, self.stored_id][-OPENED_IDS_KEPT:]
        self._hold_persistent("Stored session changed")
        left, self.stored_id = self.stored_id, stored
        self._close_agent_sync()
        self.agent_drafts.clear()
        self.agent_context = ""
        self._restore_persistent()
        self._stop_dag_history_reader()
        self._cancel_dag_resume()
        self._invalidate_diff_pager("session changed")
        self._record_live(left)
        self.shown_images.clear()
        self._sync_graphics_session_marker()
        self._forget_waits()  # the waits and their end line were the session being left
        write_active_session(self.environ.get("HERMES_TUI_ACTIVE_SESSION_FILE", ""), stored)
        hermes_home = self.environ.get("HERMES_HOME", "")
        if hermes_home:  # `omh` reads the session's row there once the TUI exits
            opened = [stored_id for stored_id in self.opened_ids if stored_id != stored]
            write_active_session(self.environ.get(SESSION_FILE_ENV, ""), stored,
                                 {"hermes_home": hermes_home, "opened": opened})
        self.poller.set_session(stored)

    def _record_live(self, left: str) -> None:
        """This TUI now runs `stored_id`, in the OMH home's session record (`live_sessions`); the session it left is
        closed there. Without an OMH home or a Hermes home nothing is recorded."""
        home, hermes_home = self._omh_home(), self.environ.get("HERMES_HOME", "")
        if home is None or not hermes_home:
            return
        cwd = (self.environ.get("HERMES_TUI_CWD") or self.environ.get("HERMES_CWD") or self.environ.get("TERMINAL_CWD")
               or self.transcript.cwd)
        if not cwd:
            try:
                cwd = os.getcwd()
            except OSError:
                cwd = ""
        record_live(home, self.stored_id, hermes_home, cwd, self.environ, previous=left)

    # ── loop ──

    def adopt_background(self, answered: str | None, environ: Mapping[str, str] | None = None) -> None:
        """The background the terminal answered, else what `COLORFGBG` in `environ` names: the theme is measured
        against it from now on (`_surface`). None of either is no background reported."""
        named = environ or {}
        self.background_answered = answered if answered and hex_to_rgb(answered) else None
        self.background = answered or background_from_colorfgbg(named)
        self.background_named_dark = self.background is None and colorfgbg_names_dark(named)
        self.theme = self._themed()
        self.rows_ground = self._ground()

    def clear_launch_screen(self, row: int | None) -> None:
        """Push the rows above the cursor off the screen, erase the scrollback, and start the region on the top row.

        From the cursor's row, `rows - 1` line feeds reach the screen's last
        row and then scroll exactly the rows above the cursor off the top, into
        scrollback, whichever row the cursor was on; relative moves bring the
        cursor back to the top row, which is where the first frame starts (the
        row the cursor was on is erased by that frame, as at any launch). With
        `row` 1 (the launch's cursor position report put the cursor on the top
        row) nothing is above it, and nothing is pushed. Then ED 3 erases the
        scrollback, those rows and the shell's older output with them, so
        scrolling up stops at the session's top row (the owner, 2026-10-22),
        as it does after a full redraw (`_full_redraw`) and at the start of
        Hermes' own TUI in its default alternate-screen mode (its main-screen
        native mode, `display.tui_native`, writes only a line feed). A
        terminal that ignores ED 3 keeps them one scroll up. After a switch from
        another agent nothing is erased: that chat stays above this one.
        """
        if self.agent_arrived:
            self.adopt_cursor_row(row)
            return
        rows = self.size[1]
        if rows < 2 or self.region.height:
            return
        push = "" if row == 1 else "\n" * (rows - 1) + cursor_up(rows - 1) + CARRIAGE_RETURN
        self.terminal.write(push + ERASE_SCROLLBACK)
        self.region = self._new_region(at_top=True)

    def adopt_cursor_row(self, row: int | None) -> None:
        """The 1-based row the terminal reported its cursor on after a stop: the region knows its place from the next frame.

        None (no report) or a row outside the screen leaves the place unknown,
        as without the report, until output has pushed it to certainty.
        """
        if row is not None and 1 <= row <= self.size[1] and not self.region.height:
            self.region = self._new_region(start_row=row - 1)

    @property
    def model(self) -> str:
        return self.model_name

    @model.setter
    def model(self, value: str) -> None:
        """The session's model; the transcript names it on each reply begun under it."""
        self.model_name = value
        self.transcript.model = value

    def _painted(self, theme: Theme) -> Theme:
        """`theme` as this terminal paints it: without colour at the `NO_COLOR` depth (`style.color_depth`)."""
        return without_colour(theme) if self.color_depth == NO_COLOR else theme

    def _themed(self) -> Theme:
        """The skin's theme against the background, with the shown launch look's band behind a sent prompt and the
        roles it owns (`with_launch_look`, its bands and footer bar on the ground of a look with a scene), painted."""
        skin, surface, look = self._skin(), self._surface(), self._shown_look()
        banded = with_prompt_band(build_theme(skin, surface), skin, surface, look)
        looked = with_launch_look(banded, skin, surface, look, scene=look in SCENES and self._ground() is not None)
        if self._ground() is not None and self.background_answered is not None:
            # On the wallpaper's ground: the rows printed now outlive it (they show on the terminal's own background
            # after exit), so every word and mark also keeps its floor against that.
            looked = readable_on(looked, skin, surface, self.background_answered)
        return self._painted(looked)

    def _skin(self) -> SkinTheme:
        return theme_for_name(self.theme.name) or default_theme()

    def _surface(self) -> str | None:
        """What the theme is measured against: the reported background, a dark one `COLORFGBG` named, or a light or
        dark one `/theme` forced; while the living wallpaper shows, the look's ground the terminal was set to."""
        ground = self._ground()
        if ground is not None:
            return ground
        reported = self.background
        if self.background_mode == BACKGROUND_LIGHT:
            return reported if reported and is_light(reported) else LIGHT_STAND_IN
        if self.background_mode == BACKGROUND_DARK or self.background_named_dark:
            # The palette's status-bar background stands in for a dark one the person or `COLORFGBG` named: named, it
            # is no guess, so the bands that need a known background are painted (None would read as nothing reported).
            return reported if reported and not is_light(reported) else surface_for(self._skin(), None)
        return reported

    def run(self, typed: bytes = b"") -> int:
        """Run until the person quits or the gateway is gone for good (`_respawn_gateway`); the exit code.

        `typed` is input that arrived before the loop started (while the
        background query waited); it is read before the first frame. The live
        region is cleared before this returns; closing the gateway is the
        caller's, after it has handed the terminal back.
        """
        # Entered before the threads start, left after `_shutdown` drew the last frame: a crash's traceback is then
        # Python's to print, on the shell's terminal once the caller restored it.
        with self.faults.contained() if self.contain_faults else nullcontext():
            self.wake = self.client.wake_fd()
            self.poller.start(self._wake_loop)  # a new HUD snapshot wakes the loop as gateway news does
            self._poll_kanban_needs()
            if self.git is not None:
                self.git.start(self._wake_loop)  # so does a branch or a file count that moved
            if self.watch_pulse is not None:
                self.watch_pulse.start(self._wake_loop)  # and a cron watch that needs action
            self._start_update_check()  # and npm's answer about the latest release
            try:
                if typed:
                    if self.agent_arrived:
                        # Discard the old keys, not the start of a paste whose tail may arrive after paint.
                        self.agent_input_changed = True
                    self._take_input(typed)
                self._render_when_due()  # the first frame does not wait for a first read
                while self.exit_code is None:
                    self._step()
            finally:
                self._shutdown()
        return self.exit_code

    def _step(self) -> None:
        if self.terminal.resized():
            self._on_resize()
        timeout, pace = self._read_timeout(), self.last_render + MIN_FRAME_SECONDS - self.clock()
        try:
            started = self.clock()
            data = self.terminal.read(timeout, self.wake)
            if pace > 0 and not data:
                # A frame was just drawn: gateway news waits out the interval, input does not. The wait is one read
                # for the whole timeout; only a wake-up that cut it short sleeps out what is left of the interval.
                left = min(timeout, pace) - (self.clock() - started)
                if left > 0:
                    data = self.terminal.read(left)
        except EOFError:
            self.exit_code = 0
            return
        if self.terminal.resized():  # one that ended the read: nothing in this step is drawn at the old size
            self._on_resize()
        self._take_input(data)
        if self.exit_code is not None:
            return
        self._drain_gateway()
        self._take_gateway_restart()
        if self.respawn_reason and not self._restart_running():
            self._respawn_gateway()
        if self.exit_code is not None:
            return
        self._auto_continue_when_due()  # after the gateway's news: a turn started meanwhile drops it
        self._drain_when_hermes_next_missed()  # likewise: the turn Hermes runs next starting drops the wait
        self._expire_calls()
        self._drain_after_queued_command()  # after the keys and the expiries: a pick or a call given up settles it
        self._release_previews()
        self._expire_notification()
        self._expire_escape()
        self._expire_exit()
        self._track_path_token()
        self._ask_path_completion_when_due()
        self._ask_tail_when_due()
        self._poll_view_when_due()
        self._take_hud()
        self._take_watch_pulse()
        if self.watch_actions is not None and self.watch_actions.take():
            result = self.watch_actions.result
            if result is not None:
                if self.watch_pulse is not None:
                    self.watch_pulse.refresh()
                # Only the adapter's bounded, terminal-clean result belongs in the main view.
                from .markdown import clean_text

                self.transcript.add_notice(clean_text(result.summary)[:400])
                for finding in result.findings[1:5]:
                    self.transcript.add_notice(clean_text(finding)[:400])
            self.dirty = True
        self._take_board()
        self._take_places()
        self._take_dag_history()
        self._take_dag_resume()
        self._take_diff()
        self._take_profile_sessions()
        self._take_persistent_background()
        self._take_kanban_needs()
        if self.kanban_focus is not None and self.kanban_focus.take():
            self._sync_kanban_needs_from_view(self.kanban_focus)
            self.dirty = True
        if self.kanban_suspended is not None and self.kanban_suspended.take():
            self._sync_kanban_needs_from_view(self.kanban_suspended)
            self.dirty = True
        for parked in self.kanban_parked:
            if parked.take():
                self.dirty = True
        self._take_update_check()
        self._take_proofread()
        self._watch_generation()
        self._offer_restart_when_due()
        self._relaunch_when_due()
        if self.exit_code is not None:
            return
        self._take_thread_fault()
        self._render_when_due()

    def _take_input(self, data: bytes) -> None:
        """Decode `data` and act on each key; an empty read settles held bytes once input has been quiet long enough.

        Keys a respawn read while it waited (`held_input`) come before the ones
        read now; keys read while one of these waited (the cursor query after
        fg) come after the keys before them.
        """
        if data:
            self.input_at = self.clock()
            events = self.decoder.feed(data)
            if self.decoder.unfocused_at is not None or b"\x1b[O" in data:
                if self.watch_actions is not None:
                    self.watch_actions.disarm()
                hub = self._places_hub()
                if hub is not None:
                    hub.disarm()
        elif self.clock() - self.input_at >= self.flush_silence:
            # A report the terminal sent before an off may still be on its way: the decoder waits for it.
            events = self.decoder.flush(self._report_may_follow(), self.mouse_off_at)
        else:
            events = []
        pending, self.held_input = [*self.held_input, *events], []
        if self.agent_input_changed:
            # The new editor has not painted yet. Decode, but never act on old input.
            self.dirty = True
            return
        while pending:
            for event in pending:
                self.dirty = True
                self._on_input(event)
                if self.agent_input_changed:
                    self.held_input.clear()
                    return  # no trailing Enter from the previous editor may send a handoff
                if self.exit_code is not None:
                    return
            pending, self.held_input = self.held_input, []

    def _read_timeout(self) -> float:
        """How long the next read may wait: until the soonest thing the loop has to do without new input.

        Input, a wake-up from the gateway client and a resize end the wait
        sooner. Held key bytes, a spinner tick while a turn runs or the panel
        is live, the next second of the background row's clock, the settled
        resize, the debounced path completion and the next agent tail call
        each set a deadline; without one it is `IDLE_READ_SECONDS`.
        """
        now = self.clock()
        due = [now + IDLE_READ_SECONDS]
        if self.skills_due is not None:
            due.append(self.skills_due)
        if self.decoder.holding or self.agent_input_changed:
            due.append(now + READ_TIMEOUT_SECONDS)
        if self.redraw_at is not None:
            due.append(self.redraw_at)
        elif self._busy() or self._compressing_since() is not None or self._panel_live() or self._aura_live() \
                or self._tree_spins() or self.held_submits or self._view_working():
            due.append(self.last_render + self._tick_seconds())
        elif (dock := self._dock_tick()) is not None:
            due.append(self.last_render + dock)
        if self.redraw_at is None and (background := self._background_due_at()) is not None:
            due.append(background)  # the background row's clock: once a second, on the second
        if self.redraw_at is None and (tree := self._tree_second_due_at()) is not None:
            due.append(tree)  # the times on the dag tree's rows, the same way
        if self.redraw_at is None and self._wallpaper_moves():
            due.append(self.ambient_at + WALLPAPER_TICK_SECONDS)
        if self.path_due is not None and self.sid:
            due.append(self.path_due)
        if (self.proofread_due is not None and not self.proofread_worker.pending
                and not self.proofread_preference_task.pending):
            due.append(max(self.proofread_due, self.proofread_retry))
        if self._persistent_waiting() and self.redraw_at is None:
            due.append(self.last_render + 1)
            if not self.decoder.holding and self.starting is None:
                due.append(now + self.persistent.due_in())
        if self.auto_continue is not None and not self.decoder.holding:  # a held Esc has its own deadline above
            due.append(self.auto_continue[1])
        if self.hermes_next_due is not None:
            due.append(self.hermes_next_due)
        tail = self._tail_due_at()
        if tail is not None:
            due.append(tail)
        polled = poll_due_at(self.viewing, self.clock())
        if polled is not None:
            due.append(polled)
        if self.redraw_at is None and isinstance(self.pager, DagPager):
            evidence_due = self.pager.evidence_due_at()
            if evidence_due is not None:
                due.append(evidence_due)
        if self.notification is not None and self.notification.expires_at < math.inf:
            due.append(self.notification.expires_at)
        if self.wait_end is not None:
            due.append(self.wait_end[2] + WAIT_END_SECONDS)  # the wait's end line goes on time
        due.extend(until for _transcript, _block, until in self.preview_waits)
        if self.copy_noted_at is not None:
            due.append(self.copy_noted_at + COPY_NOTE_SECONDS)
        if self.escape_armed is not None:
            due.append(self.escape_armed[1] + DOUBLE_ESCAPE_SECONDS)
        if self.exit_armed_at is not None:
            due.append(self.exit_armed_at + EXIT_CONFIRM_SECONDS)
        if self._restart_running():  # the info line's seconds, which also reach the "still running" notice on time
            started = self.gateway_restart.started  # type: ignore[union-attr]
            due.append(started + math.floor(now - started) + 1)
        picker = self.picker
        if picker is not None and picker.opening_local is not None:
            due.append(picker.open_deadline)
        return max(min(due) - now, 0.0)

    def _expire_notification(self) -> None:
        """Take a ttl notification off the screen once its time is up."""
        if self.notification is not None and self.clock() >= self.notification.expires_at:
            self.notification = None
            self.dirty = True
        if self.wait_end is not None and self.clock() >= self.wait_end[2] + WAIT_END_SECONDS:
            self.wait_end = None
            self.dirty = True
        if self.copy_noted_at is not None and self.clock() - self.copy_noted_at >= COPY_NOTE_SECONDS:
            self.copy_noted_at = None
            self.copy_note = None
            if self.pager is not None:
                self.pager.note = ()
            self.dirty = True

    def _shutdown(self) -> None:
        """Hand the screen back to the shell, then stop the HUD poller, turn off yolo the TUI set and release herdr.

        The terminal writes come first (reports off, the alternate screen
        left, the live region erased whatever the last lines' rendering
        raises), and the other steps run whatever those raise, so a failing
        step never leaves the shell on the alternate screen or with reports
        on. A hung-up terminal (SIGHUP, a closed window) refuses every write
        with EIO and has no screen to hand back: that ends the writes quietly,
        as in `Terminal._restore`, and the exit already under way (the
        signal's SystemExit) is the one that propagates.
        """
        self._hold_persistent("Terminal closed")
        reports_may_arrive = self._reports_may_arrive()  # read before the off below starts a new grace period
        try:
            self._restore_ground()  # first: whatever fails after it, the terminal has its own background back
            self._restore_cursor_shape()
            self._set_mouse(False)
            if self.pager is not None:
                self.pager = None
                self._stop_board_reader()
                self._stop_dag_history_reader()
                self._stop_diff_reader()
                self.terminal.write(ALT_SCREEN_OFF + SHOW_CURSOR)
                self._write_owed_transmits()  # the echo the last take prints may show it
                if self.redraw_after_pager:  # owed while it showed: what is left is the session as it now stands
                    self.redraw_after_pager = False
                    self._full_redraw()
            cols = self.size[0]
            try:
                self.transcript.freeze_chart()
                stable = self.transcript.take_stable_lines(cols, self.theme, final=True)
                if stable:
                    self.region.flush_above(stable, cols, self.size[1])
            finally:
                self.region.clear(self.size[1])  # the rows on the screen on the terminal's own background
                self._write_progress(False)  # a turn cut short by the exit (or a last frame that failed) is not left working
                self._clear_program_status()  # nor left listed as an agent
            if self.title_pushed:
                self.terminal.write(TITLE_POP)  # the title the shell had
                self.title_pushed = False
            if reports_may_arrive:
                self._discard_late_reports()
        except OSError as error:
            if error.errno != errno.EIO:
                raise
        finally:
            try:
                self.poller.stop()
                self._close_agent_sync()
                if self.git is not None:
                    self.git.stop()
                if self.watch_pulse is not None:
                    self.watch_pulse.stop()
                self._stop_places()
                if self.kanban_focus is not None:
                    self.kanban_focus.stop_live_follow()
                if self.kanban_suspended is not None:
                    self.kanban_suspended.stop_live_follow()
                if self._kanban_needs_thread is not None and self._kanban_needs_thread.is_alive():
                    self._kanban_needs_thread.join(timeout=0.5)
                if self.board_reader is not None:
                    self.board_reader.close()
                if self.dag_history_reader is not None:
                    self.dag_history_reader.close()
                if self.dag_resume_reader is not None:
                    self.dag_resume_reader.close()
                if self.diff_reader is not None:
                    self.diff_reader.close()
                self._seen_store_closed = True
                self._clear_pending_seen_acks()
                if self.seen_store is not None:
                    self.seen_store.close(wait=True)
            finally:
                try:
                    if self.sid:  # the gateway may outlive the TUI by its close grace, or longer
                        self._turn_off_yolo_set_here(self.sid)
                finally:
                    self.herdr.release()  # herdr keeps the pane's agent after the TUI exits until told

    def _set_mouse(self, enabled: bool, drag: bool = False) -> None:
        """Turn mouse reports on or off (with a held button's motion, `drag`), noting when they went off: reports sent
        before the off still arrive after it."""
        was_on = self.terminal.mouse_reporting
        self.terminal.set_mouse(enabled, drag)
        if was_on and not self.terminal.mouse_reporting:
            self.mouse_off_at = self.clock()
        if not enabled:
            self.button_held = False  # no release comes for a press once reports are off (a resize, Ctrl+Z, a picker)

    def _report_may_follow(self) -> bool:
        """Whether a lone ESC the decoder holds may be the start of a mouse report, so it waits
        `keys.REPORTING_ESCAPE_SECONDS` for the rest before it is Esc.

        With `OMH_TUI_MOUSE=0`, whenever reporting is on (the agent list, the
        /theme picker, a pager). Where the main screen takes the mouse
        (the default), reporting is on nearly all the time, and a wait on every Esc
        would slow interrupting a turn and leaving vim's INSERT on every
        terminal that sends Esc as one byte. There it waits only where a report
        can come split: over SSH or WSL (`remote`), while a button is held (a
        drag's motion keeps coming), and for `keys.MOUSE_REPORT_SECONDS` after
        the last report (a wheel turn, a second click). A report on a local
        terminal is written whole and read in one read, so elsewhere a lone
        ESC is Esc at the first silence, as with reporting off.
        """
        if not self.terminal.mouse_reporting:
            return False
        if not self._takes_mouse() or self.remote or self.button_held:
            return True
        return self.report_at is not None and self.clock() - self.report_at < MOUSE_REPORT_SECONDS

    def _reports_may_arrive(self) -> bool:
        """Whether a mouse report may still arrive: reporting is on, or went off less than `MOUSE_REPORT_SECONDS` ago."""
        off_at = self.mouse_off_at
        return self.terminal.mouse_reporting or (off_at is not None and self.clock() - off_at < MOUSE_REPORT_SECONDS)

    def _discard_late_reports(self) -> None:
        """Ask for the cursor position, then read and drop input up to the answer, for at most `EXIT_DRAIN_SECONDS`.

        Runs only when a report may still be on its way as the TUI leaves:
        reporting was on as the shutdown began, or went off less than
        `MOUSE_REPORT_SECONDS` before it. Otherwise nothing is asked, so no
        answer can reach the shell. The terminal answers the request only
        once it has acted on everything sent before it, so every report comes
        ahead of the answer, and the drain stops the moment the answer is
        read. Keys typed in that window are discarded with the reports: they
        are bytes the closing TUI has already read, and it acts on no input
        any more. A terminal that does not answer within the bound ends the
        drain there, as a read that waited out the time left does, and its
        answer, if it comes later, reaches the shell as `ESC[<row>;<col>R`. A
        read a resize signal ends early with nothing read does not end it.
        That takes a round trip over a second just after a click, on a link
        where the reports the drain exists for would reach the shell too: one
        late answer is the price of dropping every report ahead of it.
        """
        self.terminal.write(CURSOR_POSITION_REQUEST)
        deadline = self.clock() + EXIT_DRAIN_SECONDS
        seen = b""
        while (left := deadline - self.clock()) > 0:
            try:
                data = self.terminal.read(left)
            except EOFError:
                return  # the terminal hung up: nothing more is coming
            if not data:
                continue  # waited out (the loop ends) or ended early by a resize signal (it reads on)
            seen = seen[-32:] + data  # the last read's tail too: an answer can be split across two reads
            if _holds_cursor_report(seen):
                return

    def _busy(self) -> bool:
        return self.transcript.running or self.turn_pending

    def _wake_loop(self) -> None:
        """Make the live gateway client's descriptor readable, from any thread: the HUD poller's wake-up."""
        self.client.wake()

    # ── gateway ──

    def _request(
        self,
        method: str,
        params: dict[str, Any],
        on_result: Callable[[dict[str, Any]], None],
        on_error: Callable[[dict[str, Any]], bool] | None = None,
        on_expiry: Callable[[float], None] | None = None,
        steer: SteerBlock | None = None,
        seconds: float | None = None,
        compressing: bool = False,
        switch: str = "",
        switch_seq: int = 0,
        watch: bool = False,
    ) -> int | None:
        """Send `method`; the request id it went as, None when nothing went out. `switch` and `switch_seq` mark a
        session switch's call (`_switching`)."""
        try:
            request_id = self.client.request(method, params)
        except GatewayUnavailable as error:
            self._gateway_gone(str(error))
            return None
        except ValueError as error:  # the gateway contract refused the call (`contract.call_problem`): nothing went out
            self.transcript.add_notice(f"The OMH TUI did not send {method}: {error}.", NOTICE_ERROR)
            return None
        seconds = seconds or CALL_ANSWER_SECONDS_BY_METHOD.get(method, CALL_ANSWER_SECONDS)
        held = self._compression_left()
        if held is not None:  # it waits behind the compression, then gets its own budget, never past HELD_ANSWER_SECONDS
            seconds = min(held + seconds, HELD_ANSWER_SECONDS)
        self.pending[request_id] = _Pending(
            method, on_result, on_error, self.clock() + seconds, self.transcript.command, on_expiry, steer, seconds,
            compressing, switch, switch_seq, watch,
        )
        if self.queue_command_open and self.queue_command_calls is not None:
            self.queue_command_calls.add(request_id)
        return request_id

    def _expire_calls(self) -> None:
        """Forget every call unanswered past its `expires_at`, here and in the client, saying so for most.

        Neither of its handlers runs: an answer that never came is not a
        refusal, and state that waits on one (a yolo call still unanswered)
        stays as it was. A call with an `on_expiry` (a steer, whose row and
        text wait on the answer) is settled by it instead, given the seconds the
        call was waited for (more than its own budget when it was held behind a
        `/compress`), and says so itself.
        """
        now = self.clock()
        if self.skills_due is not None and now >= self.skills_due:
            self.skills_due = None
            self.dirty = True
        for request_id, call in [(rid, call) for rid, call in self.pending.items() if now >= call.expires_at]:
            del self.pending[request_id]
            if call.switch and call.method in ("session.resume", "session.create"):
                self.switch_targets.pop(call.switch_seq, None)  # it is over: what it opens late is nobody's target
                # Still listened for, quietly, one more wait: a session it opens late is closed again (`_stale_switch`).
                self.pending[request_id] = _Pending(
                    call.method, lambda result: self._stale_switch(-1, result), lambda error: True,
                    now + call.seconds, None, lambda seconds: None, seconds=call.seconds,
                )
            else:
                self.client.forget(request_id)
            if call.on_expiry is not None:
                call.on_expiry(call.seconds)
            elif call.method not in QUIET_EXPIRY_METHODS:
                self._say_unanswered(call.command, call.method, call.seconds)
            self._command_call_done(call)
            self._compression_settled(call)
        self._settle_switch_held()

    def _say_unanswered(self, command: CommandBlock | None, method: str, seconds: float) -> None:
        """CALL_EXPIRED_NOTICE for a `method` call unanswered in `seconds`: under the echo of the `command` it was made
        for, else beside what runs."""
        notice = CALL_EXPIRED_NOTICE.format(method=method, seconds=seconds)
        if command is None:
            self.transcript.add_aside(NoticeBlock(notice, NOTICE_WARN))  # never closes what runs
        else:
            with self._for_command(command):  # under the echo of the command it was made for
                self.transcript.add_notice(notice, NOTICE_WARN)

    @contextmanager
    def _for_command(self, command: CommandBlock | None) -> Iterator[None]:
        """While inside, what is said lands under `command`'s echo while it is open, and a call made is its call."""
        transcript = self.transcript
        outer, transcript.command = transcript.command, command
        try:
            yield
        finally:
            transcript.command = outer

    def _command_call_done(self, call: _Pending) -> None:
        """A command's call is answered or forgotten: once none made for it is left, the command's echo closes."""
        command = call.command
        if command is not None and not any(pending.command is command for pending in self.pending.values()):
            self.transcript.close_command(command)

    def _respond(self, answer: Answer) -> None:
        local = self.local_questions.pop(answer.request_id, None)
        if local is not None:  # a question the TUI asked itself (`_ask_locally`): nothing goes to Hermes
            local(answer.frame)
            return
        try:
            self.client.respond(answer.request_id, answer.frame)
        except GatewayUnavailable as error:
            self._gateway_gone(str(error))

    def _gateway_gone(self, reason: str, code: int | None = None) -> None:
        """The gateway child is gone: a respawn is due once this step ends, where one is allowed, else the TUI leaves.

        Never after a normal exit (code 0), once the person is leaving, without
        a way to spawn one, or when the launcher handed over a gateway another
        runtime owns (`HERMES_TUI_GATEWAY_URL`, refused before any spawn).
        """
        if self.exit_code is not None or self.respawn_reason:
            return
        if self.make_client is None or code == 0 or attach_refused(self.environ):
            self._lose_gateway(reason)
            return
        self.respawn_reason = reason
        self.respawn_not_ready = code == GATEWAY_NOT_READY_EXIT

    def _respawn_gateway(self) -> None:
        """Spawn the gateway again, as the launcher's environment says, and resume the session that was open.

        The open question and the ones waiting behind it close unanswered,
        since the gateway that asked is gone; a running turn is reported lost
        and never sent again, except on a shared gateway, where it may still
        run: it stays open while the resume's `running` says so, and is said
        over otherwise; the queue is held as after an interrupt
        (`_hold_queue`). At most `RESPAWN_LIMIT` respawns in
        `RESPAWN_WINDOW_SECONDS`, each saying so; a gateway that does not start
        again, or exits before it resumed the session, uses one and the next is
        tried, as Hermes' own TUI keeps its recovery target (ui-tui
        `gatewayRecovery.ts`). Past the limit, without a stored session, or
        when the new gateway refuses the resume or does not answer it, the TUI
        leaves as it would without recovery (`_lose_gateway`). Calls the old gateway had
        not answered are settled at once (`_settle_lost_calls`), and the new
        client's request ids start past theirs.

        One child at a time: the old gateway is reaped before a new one is
        spawned (it may still run, after a write it refused or an exit whose
        code never came), and each new client is the app's `client` from the
        moment it is made, so whatever ends the TUI while it starts or resumes
        (SIGTERM, SIGHUP) leaves it to `_run`, which reaps it. While a new
        gateway starts or resumes, Ctrl+C or Ctrl+D ends the TUI as an exhausted
        respawn does (`_respawn_cancel`), the new child reaped; other keys read
        meanwhile wait for the loop.

        After a `/gateway restart` Hermes finished (`GatewayRestart.until`), the
        gateway is meant to have gone: it is the same reattach, outside that
        limit and said as the restart's, and a gateway that is not answering
        yet, or that refuses or does not answer the resume, is tried again,
        pausing longer each time (`_reattach_pause`), until `until`. A restart
        run elsewhere is the same reattach (`_external_restart`), entered at
        the drop or at a try's not-ready exit; there a try that fails another
        way, or a refused resume, spends one of the crash respawn's tries, and a
        record saying the new gateway failed to start ends it at once. A record
        saying the gateway was stopped (no restart asked), at the drop or during
        the wait, is watched with no try for `GATEWAY_STOP_WATCH_SECONDS` (a try
        would start a stopped service, and Hermes' restart without a service
        stops it the same way before it starts the new one): a new live record
        goes on as a restart run elsewhere, one still stopped ends it. While
        the record says a live process drains for a restart, a try goes every
        `GATEWAY_REATTACH_MAX_PAUSE_SECONDS` and the wait lasts as long as the
        drain, up to `cap`. One status row counts the wait
        (`GATEWAY_REATTACH_SAY`).
        """
        self._reset_places_scope()
        self._places_change_events = False
        self._hold_persistent("Gateway disconnected")
        key_entry_cancelled = self.model_picker is not None and bool(self.model_picker.key_entry_slug)
        masked_prompt_active = self.composer.masked or (self.slot is not None and self.slot.masked)
        drop_secret_input = key_entry_cancelled or masked_prompt_active
        if key_entry_cancelled:
            assert self.model_picker is not None
            self.model_picker.cancel_key_entry()
            self.model_picker.notice = ""
        if drop_secret_input:
            self.held_input.clear()
            self.decoder.clear_pending()
        self._respawn_drop_input = drop_secret_input
        self._respawn_key_entry_cancelled = key_entry_cancelled
        try:
            self._respawn_gateway_body(key_entry_cancelled=key_entry_cancelled)
        finally:
            if drop_secret_input:
                self.held_input.clear()
                self.decoder.clear_pending()
            self._respawn_drop_input = False
            self._respawn_key_entry_cancelled = False

    def _respawn_gateway_body(self, *, key_entry_cancelled: bool = False) -> None:
        reason, self.respawn_reason = self.respawn_reason, ""
        not_ready, self.respawn_not_ready = self.respawn_not_ready, False
        ongoing = self.gateway_restart
        restart = ongoing if ongoing is not None and ongoing.until is not None else None
        if restart is not None:
            self.gateway_restart = None
        else:
            restart = self._external_restart(not_ready)
        stored = self.stored_id
        busy = self._busy()
        # On a shared gateway the turn may run on without this child: it stays open until the resume says (`running`).
        kept = busy and self.shared_gateway
        # What the kept turn carries over a reconnect: its clock, and a stop the person already asked for.
        epoch, since, waited, stopping, ours = self.authority_epoch, self.busy_since, self.turn_waited, (
            self.interrupting, self.stop_asked), self.turn_ours

        def lose(why: str) -> None:
            self.reattach_since = None
            if kept:  # the live block goes to the scrollback as it stands
                self.transcript.fail_turn(TURN_LEFT_RUNNING_NOTICE)
            self._lose_gateway(why)

        def spend() -> bool:
            """One of the crash respawn's tries, if one is left in the window."""
            now = self.clock()
            self.respawned_at = [at for at in self.respawned_at if now - at < RESPAWN_WINDOW_SECONDS]
            if len(self.respawned_at) >= RESPAWN_LIMIT:
                return False
            self.respawned_at.append(now)
            return True

        def wait() -> bool:
            """The pause before the next try: longer after each, the longest while the gateway drains."""
            nonlocal tries
            tries += 1
            pause = GATEWAY_REATTACH_MAX_PAUSE_SECONDS if draining else reattach_pause_seconds(tries)
            return self._reattach_pause(restart.until, pause)  # type: ignore[union-attr, arg-type]

        def gave_up(restart: GatewayRestart, error: str) -> str:
            if restart.external:
                return GATEWAY_EXTERNAL_GAVE_UP.format(seconds=GATEWAY_EXTERNAL_REATTACH_SECONDS, error=error)
            return GATEWAY_REATTACH_GAVE_UP.format(seconds=GATEWAY_REATTACH_SECONDS, error=error)

        self._close_questions_unanswered()
        if busy and not kept:
            self.transcript.fail_turn(TURN_LOST_NOTICE)
        self.turn_pending = self.interrupting = False
        self._lose_roster()  # they stay in the agent view, so the HUD's agents block does not take them up instead
        self.list_selected = None
        if self.viewing is not None:  # its watch session went with the old gateway: back to main, drafts restored
            self._leave_view(close=False)
        self._cancel_view_open()
        first_id = max(self.pending, default=0) + 1
        self._settle_lost_calls()
        self.default_asked = False  # a read or switch for Hermes' default went with the old gateway: ask again
        # The new gateway holds no image, and a staging the old one did not answer sends nothing; what waited for the
        # old one's admission goes with it, as its running turn does. The next send stages from the TUI's bytes.
        self._reset_staging(UNSENT_BACK_RESPAWN)
        if self.starting is not None:  # the prompt it held never went: back to the draft, never sent again
            if not self.starting_from_colon:
                self._give_back_prompt(self.starting[0], self.starting_images)
            self.starting, self.starting_images, self.starting_from_colon = None, (), False
        self._give_back_tell()
        old: GatewayClient | None = self.client
        said = False
        tries = 0  # the reattach's tries so far: each pause after one is longer (`_reattach_pause`)
        draining = False
        # While a stopped record is watched (GATEWAY_STOP_WATCH_SECONDS): its end, and the record's `updated` then.
        stop_until: float | None = None
        stop_seen: float | None = None
        while True:
            now = self.clock()
            draining = False
            if restart is None or restart.external:
                # A gateway stopped on purpose is not started again by a try; a new one that failed to start says why.
                record = self.read_gateway_record(self.environ, self.launch_profile) if self.shared_gateway else None
                verdict = record_verdict(record, restart.seen if restart is not None else stop_seen)
                if verdict == RECORD_STOPPED:
                    # No try while it is stopped: Hermes' own restart without a service starts the new one itself.
                    if stop_until is None:
                        stop_until, stop_seen = now + GATEWAY_STOP_WATCH_SECONDS, record.updated  # type: ignore[union-attr]
                        self.transcript.add_notice(GATEWAY_STOP_WATCH_NOTICE.format(
                            seconds=GATEWAY_STOP_WATCH_SECONDS, session=stored), NOTICE_WARN)
                        self.reattach_since, self.reattach_shown = now, -1
                        self.dirty = True
                        self._render_when_due()
                    if not stored or now >= stop_until:
                        lose(GATEWAY_STOPPED_REASON)
                        return
                    if old is not None:  # the dropped child goes now: nothing is tried while the record says stopped
                        old.close(grace=CLOSE_GRACE_SECONDS, terminate_grace=TERMINATE_GRACE_SECONDS)
                        old = None
                    if not self._reattach_pause(stop_until, GATEWAY_STOP_WATCH_PAUSE_SECONDS):
                        lose(RESPAWN_LEFT_REASON)
                        return
                    continue
                if verdict == RECORD_FAILED and (restart is not None or stop_until is not None):
                    lose(GATEWAY_START_FAILED_REASON.format(why=record.exit_reason or STARTUP_FAILED))  # type: ignore[union-attr]
                    return
                if stop_until is not None and restart is None:
                    # The stopped gateway has a live record again: the restart Hermes ran, reattached as one run elsewhere.
                    restart = self._external_restart(True)
            if restart is not None:
                # A live gateway draining for a restart refuses new work, but its after-turn wait admits a client to
                # answer a parked question: tried at the longest pause, the wait lasting as long as the drain.
                draining = self._gateway_draining()
                if draining:
                    longer = now + (GATEWAY_EXTERNAL_REATTACH_SECONDS if restart.external else GATEWAY_REATTACH_SECONDS)
                    longer = longer if restart.cap is None else min(longer, restart.cap)
                    restart.until = max(restart.until, longer)  # type: ignore[type-var]
                if not stored or now >= restart.until:  # type: ignore[operator]
                    lose(gave_up(restart, reason))
                    return
                if not said:
                    notice = GATEWAY_EXTERNAL_REATTACHING_NOTICE if restart.external else GATEWAY_REATTACHING_NOTICE
                    self.transcript.add_notice(notice.format(session=stored), NOTICE_WARN)
                    self.reattach_since, self.reattach_shown = restart.started, -1
                said = True
            else:
                if not stored or not spend():
                    lose(reason)
                    return
                self.transcript.add_notice(RESPAWN_NOTICE.format(
                    reason=reason[:1].upper() + reason[1:], session=stored, attempt=len(self.respawned_at),
                    limit=RESPAWN_LIMIT, window=RESPAWN_WINDOW_SECONDS,
                ), NOTICE_WARN)
            self.dirty = True
            self._render_when_due()  # the notice shows while the old gateway is reaped and the new one starts
            if self.redraw_at is not None:  # a resize waits to settle, and what follows blocks: redraw now instead
                self.redraw_at = self.clock()
                self._render_when_due()
            if old is not None:  # reaped before a new one is spawned, once the screen says why the TUI waits
                old.close(grace=CLOSE_GRACE_SECONDS, terminate_grace=TERMINATE_GRACE_SECONDS)
                old = None
            ready = respawn_ready_seconds(self.environ)
            if restart is not None:
                ready = max(min(ready, restart.until - self.clock()), CANCEL_POLL_SECONDS)  # type: ignore[operator]
            try:
                self.client = self.make_client(gateway_spawn(self.environ), first_id=first_id)
                gateway_ready = self.client.start(ready_timeout=ready, cancel=self._respawn_cancel)
            except GatewayCancelled:  # `start` reaped its child
                lose(RESPAWN_LEFT_REASON)
                return
            except (GatewayUnavailable, GatewayCallError) as error:
                reason = f"the new Hermes gateway did not start ({error})"
                waits = isinstance(error, GatewayUnavailable) and error.not_ready
                if restart is None and waits:  # Hermes says it is starting or draining: a restart, not a crash
                    restart = self._external_restart(True)
                elif restart is not None and restart.external and not waits and not spend():
                    lose(reason)
                    return
                if restart is not None and not wait():
                    lose(RESPAWN_LEFT_REASON)
                    return
                continue
            try:
                result = self.client.call(
                    "session.resume", {"session_id": stored, "cols": self.size[0]}, timeout=CALL_ANSWER_SECONDS,
                    cancel=self._respawn_cancel,
                )
            except GatewayCancelled:
                self.client.close(grace=CLOSE_GRACE_SECONDS, terminate_grace=TERMINATE_GRACE_SECONDS)
                lose(RESPAWN_LEFT_REASON)
                return
            except GatewayUnavailable as error:  # it exited too: the next attempt resumes the same session
                self.client.close(grace=CLOSE_GRACE_SECONDS, terminate_grace=TERMINATE_GRACE_SECONDS)
                reason = f"the new Hermes gateway exited before it resumed session {stored} ({error})"
                if restart is None and error.not_ready:  # a going-away close: the gateway restarts
                    restart = self._external_restart(True)
                elif restart is not None and restart.external and not error.not_ready and not spend():
                    lose(reason)
                    return
                if restart is not None and not wait():
                    lose(RESPAWN_LEFT_REASON)
                    return
                continue
            except (GatewayCallError, GatewayTimeout) as error:
                self.client.close(grace=CLOSE_GRACE_SECONDS, terminate_grace=TERMINATE_GRACE_SECONDS)
                if restart is None:
                    lose(f"the new Hermes gateway did not resume session {stored} ({error})")
                    return
                # A gateway just back may refuse or not answer yet: tried again until the reattach's deadline.
                reason = f"the new Hermes gateway did not resume session {stored} ({error})"
                # A refusal is an answer, not a gateway that is not up yet: after a restart run elsewhere it spends a
                # crash try; a resume left unanswered keeps waiting.
                if restart.external and isinstance(error, GatewayCallError) and not spend():
                    lose(reason)
                    return
                if not wait():
                    lose(RESPAWN_LEFT_REASON)
                    return
                continue
            break
        self.reattach_since = None
        self.wake = self.client.wake_fd()
        self.inbound_at = self.clock()
        self._adopt_session(result, fallback_stored=stored)
        self._places_change_events = isinstance(gateway_ready, Event) and gateway_ready.payload.get("change_events") is True
        if self.watch_pulse is not None:
            self.watch_pulse.refresh()  # the connection may have missed changes while away
        # A different authority epoch is a gateway that started again, whatever the child's exit said: the turn went
        # with the old one. The same epoch (or none said) is the same gateway over a new connection.
        restarted = epoch is not None and self.authority_epoch is not None and epoch != self.authority_epoch
        reconnected = self.shared_gateway and not restarted
        if kept and restarted:
            self.transcript.fail_turn(TURN_LOST_NOTICE)
        elif kept and not self.turn_pending:  # the resume says it no longer runs: it ended while this screen was away
            self.transcript.fail_turn(TURN_ENDED_UNSEEN_NOTICE)
        elif kept:  # it runs on: the same turn, so the same clock, the stop the person asked for and whose it is
            self.busy_since, self.turn_waited = since, waited
            self.interrupting, self.stop_asked = stopping
            self.turn_ours = ours
        if restart is not None:
            self._say_restarted(restart, epoch)
        else:
            self.transcript.add_notice(
                (RECONNECTED_NOTICE if reconnected else RESPAWNED_NOTICE).format(session=self.stored_id), NOTICE_OK
            )
        if key_entry_cancelled:
            self.transcript.add_notice(API_KEY_ENTRY_CANCELLED_RECONNECT_NOTICE, NOTICE_WARN)
        self._hold_queue(RECONNECTED_WHY if reconnected else RESPAWNED_WHY)
        self._notice_paused_queue()
        self._request("config.get", {"key": "full"}, self._take_settings, self._on_settings_refused)
        self._refresh_catalog()
        self._redeliver(result.get("open_requests"))

    def _resume_after_gap(self) -> None:
        """`session.replay_gap`: the shared gateway dropped this screen's subscription for falling behind, and sends
        nothing more for the session until it is resumed. Resume it again, as Hermes' own TUI does (`resumeById`): the
        resume subscribes anew, and its `running` says whether the turn the screen shows is still going.

        Hermes subscribes the new view before it answers, so the turn's own events can arrive ahead of the answer:
        the answer's `running` is then older than they are, and they decide (`lifecycle_seen`)."""
        sid, seen = self.sid, self.lifecycle_seen
        queue, pending = self.pending_queue, self.pending_queue.rows
        queue.listed = []
        queue.current = False  # an old list cannot authorize edits across a gap
        self._request(
            "session.resume",
            {"session_id": self.stored_id or sid, "cols": self.size[0]},
            lambda result: self._on_gap_resumed(sid, seen, result, queue, pending),
            lambda error: self._on_gap_resume_refused(sid, error),
            lambda seconds: self._on_gap_resume_refused(sid, {"message": REPLAY_GAP_UNANSWERED.format(seconds=seconds)}),
        )

    def _on_gap_resumed(
        self, sid: str, seen: int, result: dict[str, Any], queue: PendingQueue, pending: list[PendingInput],
    ) -> None:
        """The turn shown runs on while the answer says it runs; one that ended unseen closes, and the queue goes on.

        An answer for a session since left leaves the view it opened (`session.close`, a detach on the shared
        gateway). One that names a newer id for the session (a compression's tip) moves the screen to that id."""
        answered = as_text(result.get("session_id"))
        if sid != self.sid:
            if answered and answered != self.sid:
                self._request("session.close", {"session_id": answered}, lambda _result: None, lambda _error: True)
            return
        if queue is not self.pending_queue:
            return
        info = result.get("info")
        if answered and answered != self.sid:
            # Hermes moved the session to a newer id (a compression's tip). Its events under that id were dropped until
            # now, so neither `seen` nor `running` says what the shown turn did: it closes, and its later events show.
            self._reset_places_scope()
            self.sid = answered
            self._session_generation += 1
            self.pending_queue = PendingQueue()
            self._update_pending_queue(result)
            self._provider_ops_inflight.clear()
            if self.model_picker is not None and self.model_picker.busy_provider:
                self.model_picker.busy_provider = ""
                self.model_picker.busy_message = ""
                self.model_picker.notice = ""
                self.dirty = True
            cwd = as_text(info.get("cwd")) if isinstance(info, dict) else ""
            self.session_cwd = cwd if cwd and os.path.isabs(cwd) else ""
            self._invalidate_diff_pager("session changed")
            if self._busy():
                if self.transcript.running:
                    self.transcript.fail_turn(TURN_MOVED_NOTICE.format(session=answered))
                else:
                    self.transcript.add_notice(TURN_MOVED_NOTICE.format(session=answered), NOTICE_WARN)
                self.turn_pending = False
                if not resumed_running(result):
                    self._turn_ended()
            return
        if pending is queue.rows:  # don't replace a pending fanout received since the request
            self._update_pending_queue(result)
        if isinstance(info, dict) and "cwd" in info:
            raw_cwd = as_text(info.get("cwd"))
            new_cwd = raw_cwd if raw_cwd and os.path.isabs(raw_cwd) else ""
            if new_cwd != self.session_cwd:
                self.session_cwd = new_cwd
                self._invalidate_diff_pager("session workspace changed" if new_cwd else "session workspace unknown")
        if self.lifecycle_seen != seen:  # the turn's own events came after the resume went out: they are newer
            return
        running = resumed_running(result)
        if self._busy() and not running:
            if self.transcript.running:
                self.transcript.fail_turn(TURN_ENDED_UNSEEN_NOTICE)
            else:
                self.transcript.add_notice(TURN_ENDED_UNSEEN_NOTICE, NOTICE_WARN)
            self.turn_pending = False
            self._turn_ended()
        elif running and not self._busy():  # a turn started while the events did not arrive
            self.turn_pending = True
            self.busy_since = self.clock()
            self._forget_waits()  # a turn starts: the last wait and its end line were the idle session's
        elif running:  # it runs on, but a tool's end may have been lost with the events
            self.transcript.lose_running_tools()

    def _on_gap_resume_refused(self, sid: str, error: dict[str, Any]) -> bool:
        """No new view, so nothing more of the session comes: its turn closes as one this screen lost, and the queue
        waits for the person, as when a respawn gives up."""
        if sid != self.sid:
            return True
        reason = as_text(error.get("message")).strip() or "refused"
        self.transcript.add_notice(REPLAY_GAP_REFUSED_NOTICE.format(reason=reason), NOTICE_WARN)
        if self._busy():
            if self.transcript.running:
                self.transcript.fail_turn(TURN_LEFT_RUNNING_NOTICE)
            else:
                self.transcript.add_notice(TURN_LEFT_RUNNING_NOTICE, NOTICE_WARN)
            self.turn_pending = self.interrupting = self.stop_asked = False
            self._hold_queue(REPLAY_GAP_WHY)
        return True

    def _settle_lost_calls(self) -> None:
        """The calls the exited gateway never answered, settled now rather than when their wait runs out.

        A steer's row closes and its text comes back to the draft, never sent
        again (Hermes may have taken it), with one notice for them all; every
        other call is forgotten without one, and the echo of a command it was
        made for closes.
        """
        self._close_profile_picker()
        calls = list(self.pending.values())
        self.pending.clear()
        if self.queue_command_calls is not None:  # settled with the rest: the next gateway's ids start over
            self.queue_command_calls.clear()
        steers = 0
        colon_steers = 0
        for call in calls:
            if call.steer is not None:
                self.transcript.steer_answered(call.steer, STEER_REFUSED, STEER_LOST_OUTCOME)
                if call.steer.from_colon:
                    colon_steers += 1
                else:
                    self._give_back(call.steer.text)
                    steers += 1
            if call.command is not None:
                self.transcript.close_command(call.command)
        if steers:
            self.transcript.add_notice(STEER_LOST_NOTICE.format(count=steers, s="" if steers == 1 else "s"), NOTICE_WARN)
        if colon_steers:
            noun = "steer" if colon_steers == 1 else "steers"
            self.transcript.add_notice(
                f"The Hermes gateway exited before it answered {colon_steers} colon {noun}; not sent again.",
                NOTICE_WARN,
            )
        self._pause_calls_lost()  # a pause is said even when its interrupts will never be answered
        self._provider_ops_inflight.clear()
        self.model_asked = ""
        self.effort_asked = ""
        self._model_switch_seq += 1
        self._effort_switch_seq += 1
        if self.model_picker is not None and self.model_picker.busy_provider:
            self.model_picker.busy_provider = ""
            self.model_picker.busy_message = ""
            self.model_picker.notice = ""
            self.dirty = True
        self._settle_switch_held()

    # ── a restart onto the generation `omh update` installed ──

    def _watch_generation(self) -> None:
        """Read the installed generation when due (`GenerationWatch.poll`): another than this TUI's own is named on the
        info line and asked about once; its own again (an update rolled back) clears both, and a restart picked for
        the other one does not happen."""
        watch = self.generation_watch
        if watch is None:
            return
        name = watch.poll(self.clock())
        if name is None:
            return
        self.dirty = True
        if name == watch.running:
            open_question = self.slot is not None and self.slot.request_id == self.update_question
            if self.relaunch_label or open_question:
                self.transcript.add_notice(RELAUNCH_CANCELLED)
            self.installed = self.installed_label = self.relaunch_label = self.relaunch_said = ""
            if open_question:  # nothing is left to ask about; moved on again, it is asked again
                self.update_asked = ""
                self._answer(self.slot.decline())
            return
        self.installed, self.installed_label = name, watch.label(name)
        if self.relaunch_label:  # the restart picked goes onto the generation installed now
            self.relaunch_label = self.installed_label

    def _offer_restart_when_due(self) -> None:
        """Ask once per installed generation whether to restart on it, only when a restart could go at once
        (`_relaunch_hold`): the question never lands in a turn, on another question, or under what is being typed. A
        TUI `omh` cannot relaunch (`RELAUNCH_FILE_ENV` unset) only shows the info line's hint."""
        if not self.installed or self.update_asked == self.installed or self.relaunch_label:
            return
        if not self.environ.get(RELAUNCH_FILE_ENV) or self.exit_code is not None:
            return
        if self._relaunch_hold() is not None:
            return
        mode = relaunch_mode(self.environ, self._omh_home())
        if mode == RELAUNCH_MODE_NEVER:
            return
        if mode == RELAUNCH_MODE_AUTO:
            self.update_asked = self.installed
            self.relaunch_label = self.installed_label
            return
        self.update_asked = asked = self.installed
        label = self.installed_label

        def decided(choice: str) -> None:
            if self.installed != asked:  # the pointer moved while this was open: a newer one is asked about in turn
                return
            if choice == UPDATE_RESTART_CHOICE:
                self.relaunch_label = self.installed_label
                return
            command = self._omh_resume_command()
            how = UPDATE_LATER_HOW.format(command=command) if command else UPDATE_LATER_HOW_PLAIN
            self.transcript.add_notice(UPDATE_LATER_NOTICE.format(how=how, label=label))

        question = "\n".join(filter(None, (UPDATE_RESTART_QUESTION.format(label=label), self._side_answers_lost())))
        self.update_question = self._ask_locally(question, (UPDATE_LATER_CHOICE, UPDATE_RESTART_CHOICE), decided)

    def _side_answers_lost(self) -> str:
        """What a restart now loses of this session's `/bg` and `/btw` answers, as a sentence; "" for none."""
        left = sorted(task for task, sid in self.side_tasks.items() if self.sid and sid == self.sid)
        return RELAUNCH_LOSES_SIDE_ANSWERS.format(tasks=", ".join(left)) if left else ""

    def _relaunch_hold(self, *, keep_draft: bool = False) -> str | None:
        """Why a restart waits, as a notice to say once ("" to wait without one: another question is open, a session
        switch that may move the id the restart resumes is out, or the person reads a pager or picks from a list);
        None when it can go now.

        A turn counts from before it starts: the `continue` the TUI is about to send (`auto_continue`), Hermes' next
        prompt (`hermes_next_due`), and a `/compress` that may rotate the session. What runs between turns counts
        too: what the session waits on, which wakes it (`_pending_wait`), and a `!` line or a slash command whose
        answer is out. A `/bg` or `/btw` task does not: it may never answer (`_side_answers_lost`)."""
        if self._busy() or self.auto_continue is not None or self._persistent_waiting() or self.hermes_next_due is not None \
                or self._compressing_since() is not None:
            return RELAUNCH_AFTER_TURN
        if self.gateway_restart is not None or self.respawn_reason:
            return RELAUNCH_AFTER_GATEWAY
        if self.watch_actions is not None and self.watch_actions.working:
            return ""
        if self.persistent_background is not None or self.split_ready is not None:  # its receipt, and a DAG after it
            return ""
        if self.slot is not None or self._switching() or self.pager is not None or self.chains_open or any(
                (self.picker, self.model_picker, self.launch_picker, self.rewind_picker)):
            return ""
        if self._pending_wait() is not None or any(call.command is not None for call in self.pending.values()):
            return RELAUNCH_AFTER_WAIT
        if self._auto_continue_held(keep_draft=keep_draft):  # queued work, a rewind or a held submit
            return RELAUNCH_AFTER_DRAFT
        return None

    def _relaunch_when_due(self) -> None:
        """Leave with `RELAUNCH_EXIT` for the restart picked, once nothing holds it (`_relaunch_hold`), after creating
        the file that makes the 78 a request (`request_relaunch`); `omh` then opens the installed generation's TUI on
        this session. A file that cannot be created ends nothing and says how to restart by hand."""
        if not self.relaunch_label or self.exit_code is not None:
            return
        hold = self._relaunch_hold()
        if hold is not None:
            if hold and hold != self.relaunch_said:
                self.relaunch_said = hold
                self.transcript.add_notice(hold.format(label=self.relaunch_label))
                self.dirty = True
            return
        label, self.relaunch_label = self.relaunch_label, ""
        if not request_relaunch(self.environ, plan_mode=self.plan_mode):
            command = self._omh_resume_command() or "omh"
            self.transcript.add_notice(RELAUNCH_FAILED.format(command=command, label=label), NOTICE_WARN)
            self.dirty = True
            return
        self.farewell = " ".join(filter(None, (RELAUNCH_FAREWELL.format(label=label), self._side_answers_lost())))
        self.exit_code = RELAUNCH_EXIT

    def _gateway_left_on_old_code(self) -> bool:
        """In a TUI `omh` relaunched for an update (`UPDATED_ENV`): whether the shared gateway it attached to has not
        loaded the OMH plugin bundle installed now (`stale_bundle_version`, the hint's own evidence). The TUI then
        says so in one line (`GATEWAY_UPDATE_NOTICE`) and asks nothing: the update's one question was the TUI's own
        restart. A gateway of the TUI's own (Hermes' stdio entry) started with this TUI and runs the new code
        already; a gateway with no live record is not named."""
        if not self.shared_gateway or not self.stored_id:
            return False
        from ..maintenance.hermes_gateway import stale_bundle_version

        impact = self.read_restart_impact(self.environ, self.launch_profile)
        return impact.home is not None and stale_bundle_version(impact.home) is not None

    # ── /gateway restart ──

    def _gateway_command(
        self, arg: str, *, from_colon: bool = False, approved_draft: tuple[str, int, object] | None = None,
    ) -> None:
        """`/gateway restart`: ask, naming what the restart interrupts, then run Hermes' own restart and reattach.
        `/gateway` with anything else is Hermes' (its alias of `/platforms`), sent as typed.

        A named profile the shared gateway serves is asked which restart: Hermes' own for the profile, which only
        re-serves it inside the shared process, or the whole gateway (`-p default`), the one that loads new code."""
        if arg.strip().lower() != GATEWAY_RESTART_ARG:
            self._route_slash(
                SlashInvocation("gateway", arg, None, from_colon=from_colon, approved_draft=approved_draft), 0,
            )
            return
        command = manual_command(self.launch_profile)
        if self.gateway_restart is not None:
            self.transcript.add_notice(GATEWAY_RESTART_ALREADY)
            return
        if not self.shared_gateway:
            self.transcript.add_notice(GATEWAY_RESTART_STDIO.format(command=command), NOTICE_WARN)
            return
        if self.make_client is None or attach_refused(self.environ) or not self.stored_id:
            self.transcript.add_notice(GATEWAY_RESTART_UNREATTACHABLE.format(command=command), NOTICE_WARN)
            return
        impact = self.read_restart_impact(self.environ, self.launch_profile)
        profile = impact.profile
        own = self.environ.get(RUNTIME_ENV) == RUNTIME_OWN_VALUE  # the TUI's own runtime: no profile, no bots
        alone = GATEWAY_PROFILE_CHOICE.format(profile=profile) if profile else ""
        choices = gateway_restart_choices(profile, own=own)

        def decided(choice: str) -> None:
            if profile and choice == alone:
                self._start_gateway_restart(impact, profile, command, profile)
            elif choice in (GATEWAY_WHOLE_CHOICE, GATEWAY_RESTART_CHOICE, GATEWAY_OWN_RUNTIME_CHOICE):
                whole = DEFAULT_PROFILE if profile else self.launch_profile
                self._start_gateway_restart(impact, whole, manual_command(whole, explicit=bool(profile)), "")
            else:
                self.transcript.add_notice(GATEWAY_RESTART_CANCELLED)

        lead = [GATEWAY_OWN_RUNTIME_LEAD] if own else []
        question = "\n".join([*lead, *impact_lines(impact, self._busy()), GATEWAY_RESTART_QUESTION])
        self._ask_locally(question, choices, decided)

    def _start_gateway_restart(self, impact: RestartImpact, target: str, command: str, alone: str) -> None:
        """Run Hermes' restart command for profile `target` (`alone`: the named profile it restarts by itself); the
        loop takes its end (`_take_gateway_restart`). Nothing when the gateway is already gone or a restart runs."""
        if self.gateway_restart is not None or self.respawn_reason or self.exit_code is not None:
            return
        from ..maintenance.hermes_gateway import stale_bundle_version

        stale = stale_bundle_version(impact.home) if impact.home is not None and not alone else None
        run = self.start_restart(restart_spawn(self.environ, target), self._wake_loop)
        self.gateway_restart = GatewayRestart(run, self.clock(), command, impact.home, stale, alone)
        self.transcript.add_notice(GATEWAY_RESTART_STARTED.format(command=command))
        self.dirty = True

    def _external_restart(self, not_ready: bool) -> GatewayRestart | None:
        """The reattach for a restart this screen did not ask for, when the attach child said the gateway is not
        answering yet (`not_ready`) or the gateway's record says it drains, was asked to restart, or starts; None
        otherwise, and on a gateway of the TUI's own (Hermes' stdio entry) or with no session to resume. The OMH
        version the gateway had not loaded is read now, from its record's home, for the note once it is back."""
        if not self.shared_gateway or not self.stored_id:
            return None
        record = self.read_gateway_record(self.environ, self.launch_profile)
        verdict = record_verdict(record)
        if verdict in (RECORD_STOPPED, RECORD_FAILED) or not (not_ready or verdict == RECORD_RESTARTING):
            return None
        from ..maintenance.hermes_gateway import stale_bundle_version

        impact = self.read_restart_impact(self.environ, self.launch_profile)
        stale = stale_bundle_version(impact.home) if impact.home is not None else None
        now = self.clock()
        return GatewayRestart(None, now, manual_command(self.launch_profile), impact.home, stale,
                              until=now + GATEWAY_EXTERNAL_REATTACH_SECONDS, external=True,
                              cap=now + impact.wait_seconds + GATEWAY_EXTERNAL_REATTACH_SECONDS,
                              seen=record.updated if record is not None else None)

    def _gateway_draining(self) -> bool:
        """Whether the record of the gateway serving this session says its process still runs with a restart asked
        (Hermes' `restart_requested`: letting running work finish first). A dead pid's record drains nothing."""
        gateway = self.read_gateway_record(self.environ, self.launch_profile)
        return gateway is not None and gateway.live and gateway.restart_requested

    def _restart_running(self) -> bool:
        """Whether Hermes' restart command still runs: a respawn waits meanwhile, however long it takes."""
        return self.gateway_restart is not None and self.gateway_restart.until is None

    def _take_gateway_restart(self) -> None:
        """Hermes' restart command ended: on success the session reattaches (now, through `_respawn_gateway`, even
        when this child is still connected: the gateway it reaches may be the old one); on a failure it says so with
        the command to run instead, and a gateway that went away meanwhile is respawned as after any crash. Past
        `GATEWAY_RESTART_SECONDS` it says once that it still waits, and keeps waiting."""
        restart = self.gateway_restart
        if restart is None or restart.until is not None:
            return
        result = restart.run.result()
        if result is None:
            if not restart.slow_said and self.clock() - restart.started >= GATEWAY_RESTART_SECONDS:
                restart.slow_said = True
                self.transcript.add_notice(GATEWAY_RESTART_SLOW.format(seconds=GATEWAY_RESTART_SECONDS), NOTICE_WARN)
                self.dirty = True
            return
        self.dirty = True
        if result.returncode != 0:
            self.gateway_restart = None
            why = result.error or f"exit code {result.returncode}"
            self.transcript.add_notice(GATEWAY_RESTART_FAILED.format(why=why, command=restart.command), NOTICE_ERROR)
            self._show_restart_output(restart, result.output)
            return
        restart.output = result.output
        restart.until = self.clock() + GATEWAY_REATTACH_SECONDS
        if not self.respawn_reason:
            self.respawn_reason = GATEWAY_RESTARTED_REASON

    def _show_restart_output(self, restart: GatewayRestart, output: tuple[str, ...]) -> None:
        """Hermes' own last lines from the restart command: its refusal, what failed, or what it did."""
        if output:
            self._show_output(f"`{restart.command}`", "\n".join(clean_text(line) for line in output), level=NOTICE_WARN)

    def _say_restarted(self, restart: GatewayRestart, before: object) -> None:
        """The reattach after `/gateway restart` landed. Exit 0 alone proves no restart (Hermes exits 0 on paths that
        restarted nothing), so only a changed owner epoch says the gateway is back; the same or an unnamed one says
        so with Hermes' own lines. The newer OMH is named when the gateway's starts ledger moved past the bundle's
        install (`stale_bundle_version`). A restart run elsewhere names no command: an unchanged or unnamed owner is
        the same gateway over a new connection."""
        session, after = self.stored_id, self.authority_epoch
        if restart.external and (before is None or after is None or before == after):
            self.transcript.add_notice(RECONNECTED_NOTICE.format(session=session), NOTICE_OK)
            return
        if restart.profile:
            self.transcript.add_notice(
                GATEWAY_PROFILE_REATTACHED_NOTICE.format(session=session, profile=restart.profile), NOTICE_OK)
            self._show_restart_output(restart, restart.output)
            return
        if before is None or after is None:
            self.transcript.add_notice(GATEWAY_UNKNOWN_OWNER_NOTICE.format(session=session), NOTICE_WARN)
            self._show_restart_output(restart, restart.output)
            return
        if before == after:
            self.transcript.add_notice(GATEWAY_SAME_OWNER_NOTICE.format(session=session), NOTICE_WARN)
            self._show_restart_output(restart, restart.output)
            return
        self.transcript.add_notice(GATEWAY_REATTACHED_NOTICE.format(session=session), NOTICE_OK)
        if restart.stale is None or restart.home is None:
            return
        from ..maintenance.hermes_gateway import stale_bundle_version

        if stale_bundle_version(restart.home) is None:
            self.transcript.add_notice(GATEWAY_NOW_RUNS_NOTICE.format(version=restart.stale or GATEWAY_NEW_PLUGIN),
                                       NOTICE_OK)

    def _passes_restart(self, seen: str) -> bool:
        """Whether a line the person sends goes while Hermes' gateway restarts: `/stop`, `/gateway restart` (which
        says one runs), and the TUI's own commands that call nothing in the gateway."""
        line = None if seen.startswith(SHELL_PREFIX) else parse_slash(seen)
        if line is None:
            return False
        if line.command is None or line.command.route != LOCAL:
            return line.name.lower() in GATEWAY_RESTART_PASSES
        if line.command.name == "gateway":
            return line.arg.strip().lower() == GATEWAY_RESTART_ARG
        return line.command.name not in GATEWAY_RESTART_HELD_LOCAL

    def _reattach_pause(self, until: float, pause: float) -> bool:
        """The wait before a reattach tries again, `pause` long and never past `until`; False once the person leaves
        (Ctrl+C, Ctrl+D)."""
        end = min(self.clock() + pause, until)
        while (left := end - self.clock()) > 0:
            if self._respawn_cancel():
                return False
            self.sleep(min(left, CANCEL_POLL_SECONDS))
        return True

    def _respawn_cancel(self) -> bool:
        """Asked while a respawn waits on the new gateway: True once the person pressed Ctrl+C or Ctrl+D, or the
        terminal hung up. Text and its editing keys go into the composer at once and are drawn
        (`_types_while_waiting`); every other key read meanwhile is kept for the loop, in order (`held_input`). While a
        reattach waits, its status row is drawn again each second."""
        if self.reattach_since is not None:
            second = int(self.clock() - self.reattach_since)
            if second != self.reattach_shown:
                self.reattach_shown, self.dirty = second, True
                self._render_when_due()
        try:
            data = self.terminal.read(0.0)
        except EOFError:
            return True
        if not data:
            return False
        self.input_at = self.clock()
        typed = False
        drop_input = (
            self._respawn_drop_input
            or (self.model_picker is not None and bool(self.model_picker.key_entry_slug))
            or self.composer.masked
            or (self.slot is not None and self.slot.masked)
        )
        for event in self.decoder.feed(data):
            leaves = isinstance(event, Key) and event.name == CHAR and event.ctrl and not event.alt
            if leaves and event.char in LEAVE_CHARS:
                return True
            if drop_input:
                continue
            if self._types_while_waiting(event):
                self._edit(self.composer, event)  # type: ignore[arg-type]
                typed = True
            else:
                self.held_input.append(event)
        if typed:
            self.dirty = True
            self._render_when_due()
        return False

    def _types_while_waiting(self, event: Key | Paste | Mouse) -> bool:
        """Whether a key read while a respawn waits goes into the composer at once, so what is typed shows: text and its
        editing keys (`_early_edit`), into an open composer in insert mode, while no earlier key is held. Everything
        else (Enter, a paste, a key for a picker) waits for the loop, in order, as does every key after one that
        waits."""
        if self.held_input or not isinstance(event, Key) or not self._composer_open():
            return False
        if self.composer.normal or self.composer.pending or self.composer.visual:
            return False
        if event.name == CHAR and event.char == GUIDE_KEY and not self.composer.text:
            return False  # `?` on an empty composer opens the key list (`_guide_key`) once the loop reads it
        return _early_edit(event)

    def _give_back_tell(self) -> None:
        """An open tell field closes with the gateway its deny went to; what was typed in it goes back to the draft,
        never sent, with a notice, as a lost steer's text does."""
        if self.tell_draft is None:
            return
        typed = self.composer.expanded()
        self._leave_tell()
        if typed.strip():
            self._give_back(typed)
            self.transcript.add_notice(TELL_LOST_NOTICE, NOTICE_WARN)

    def _close_questions_unanswered(self) -> None:
        """Close the open question and drop the waiting ones without an answer: the gateway that asked is gone."""
        self.waiting_requests.clear()
        self.local_questions.clear()  # a model confirmation is about a switch the old gateway never made
        self._return_split()
        self.yolo_confirm_id = None
        self.model_confirm_id = ""
        slot = self.slot
        if slot is not None:
            self._close_slot()
            self.transcript.add_notice(QUESTION_LOST_NOTICE.format(method=slot.method), NOTICE_WARN)

    def _lose_gateway(self, reason: str, *, dropped: bool = True) -> None:
        """Leave with exit 1 because the gateway is gone; the session ends `dropped` (a reopen may run it), unless
        the person left while it restarted or `dropped` is False (a gateway that answers but refuses the protocol)."""
        if self.exit_code is not None:
            return
        masked_prompt_active = self.composer.masked or (self.slot is not None and self.slot.masked)
        if self.model_picker is not None and self.model_picker.key_entry_slug:
            self.model_picker.cancel_key_entry()
            self.held_input.clear()
            self.decoder.clear_pending()
            self.transcript.add_notice(API_KEY_ENTRY_CANCELLED_LOST_NOTICE, NOTICE_WARN)
        elif self._respawn_key_entry_cancelled:
            self.held_input.clear()
            self.decoder.clear_pending()
            self.transcript.add_notice(API_KEY_ENTRY_CANCELLED_LOST_NOTICE, NOTICE_WARN)
        elif self._respawn_drop_input:
            self.held_input.clear()
            self.decoder.clear_pending()
        if masked_prompt_active:
            self.held_input.clear()
            self.decoder.clear_pending()
            if self.composer.masked:
                self.composer._clear()
        self._invalidate_diff_pager("gateway disconnected")
        if dropped and reason != RESPAWN_LEFT_REASON:
            self.end_reason = GATEWAY_LOST_END
        self.transcript.add_notice(f"{reason}.", NOTICE_ERROR)
        omh_way = self._omh_resume_command()
        if omh_way:
            self.farewell = f"omh: {reason}. Resume the session: {omh_way}"
        else:
            self.farewell = f"omh: {reason}. Resume the session in Hermes' own terminal: {resume_command(self.stored_id)}"
        unsent = self._unsent_text()
        if unsent:  # what was typed and never sent is not lost with the screen: it is printed with the farewell
            self.farewell += "\n" + UNSENT_ON_LEAVE.format(text=unsent)
        self.exit_code = 1

    def _unsent_text(self) -> str:
        """What the person typed and never sent, as they typed it: the composer's draft, then the text of keys held
        while a respawn waited (`held_input`, an Enter there a line break); "" for none."""
        held: list[str] = []
        masked_prompt_active = self.composer.masked or (self.slot is not None and self.slot.masked)
        suppress_held = (
            self._respawn_drop_input
            or (self.model_picker is not None and bool(self.model_picker.key_entry_slug))
            or masked_prompt_active
        )
        if not suppress_held:
            for event in self.held_input:
                if isinstance(event, Paste):
                    held.append(event.text)
                elif isinstance(event, Key) and event.name == CHAR and not event.ctrl and not event.alt and event.char:
                    held.append(event.char)
                elif isinstance(event, Key) and event.name == ENTER and not event.alt:
                    held.append("\n")
        if self.composer.masked:
            draft = (
                self.slot_draft.expanded()
                if self.slot_draft is not None and not self.slot_draft.masked and self.slot_draft.text
                else ""
            )
        else:
            draft = self.composer.expanded() if self.composer.text else ""
        return (draft + "".join(held)).strip("\n")

    def _omh_resume_command(self) -> str:
        """`omh --resume <id>` for the open session when `omh` launched the TUI (`SESSION_FILE_ENV`), with `-p` for a
        named profile; "" otherwise, or when the id or the profile could not be typed back as they are."""
        if not self.environ.get(SESSION_FILE_ENV) or not RESUMABLE_ID.fullmatch(self.stored_id):
            return ""
        profile = self.launch_profile
        if profile in ("", "default", "custom"):
            return f"omh --resume {self.stored_id}"
        return f"omh -p {profile} --resume {self.stored_id}" if PROFILE_NAME.fullmatch(profile) else ""

    def _drain_gateway(self) -> None:
        for item in self.client.poll():
            self.dirty = True
            self.inbound_at = self.clock()
            if isinstance(item, Event):
                self._on_event(item)
            elif isinstance(item, ServerRequest):
                self._on_server_request(item)
            elif isinstance(item, Response):
                self._on_response(item)
            elif isinstance(item, GatewayExited):
                if self.shared_gateway and item.returncode == 1:  # the attach child's connection ended, not the gateway
                    reason = CONNECTION_DROPPED_REASON + (TURN_MAY_RUN if self._busy() else "")
                else:
                    reason = f"the Hermes gateway exited (code {item.returncode})"
                self._gateway_gone(reason, item.returncode)
            if self.exit_code is not None or self.respawn_reason:
                return

    def _on_response(self, response: Response) -> None:
        pending = self.pending.pop(response.id, None)
        if pending is None:
            return
        opened = self.queue_command_open
        # A call its answer makes is the queued command's too, as `/compress`'s `command.dispatch` fallback is.
        self.queue_command_open = opened or response.id in (self.queue_command_calls or ())
        try:
            with self._for_command(pending.command):  # a call made from here is the command's too
                self._answer_call(pending, response)
        finally:
            self.queue_command_open = opened
            self._command_call_done(pending)
            self._settle_switch_held()
            self._drain_after_queued_command()
            self._compression_settled(pending)

    def _answer_call(self, pending: _Pending, response: Response) -> None:
        if response.error is None:
            pending.on_result(response.result or {})
            return
        error = response.error
        if contract.is_drift_error(error) and pending.method not in contract.OPTIONAL_METHODS and not pending.watch:
            self._lose_gateway(
                f"this Hermes refused {pending.method} ({error.get('code')}); "
                "it no longer speaks the protocol the OMH TUI was built for",
                dropped=False,  # it answers: reopening would meet the same refusal
            )
            return
        if pending.on_error is not None and pending.on_error(error):
            return
        message = as_text(error.get("message")) or "refused"
        sentence = refusal_sentence(error)  # a reason code in words, never the code itself
        if pending.command is not None:
            self.transcript.add_notice(sentence or plain_sentence(message), NOTICE_ERROR)  # under the command's echo
            return
        phrase = CALL_FAILED_PHRASES.get(pending.method, f"complete {pending.method}")
        reason = message.strip().rstrip(".")
        said = f"Hermes did not {phrase}. {sentence}" if sentence else f"Hermes did not {phrase}: {reason}."
        self.transcript.add_notice(said, NOTICE_ERROR)

    @property
    def places_live(self) -> bool:
        """Whether the attached session authority advertises native change events."""
        return self.shared_gateway and self._places_change_events and not self.respawn_reason

    def request_places(
        self, method: str, params: dict[str, Any],
        on_result: Callable[[dict[str, Any]], None], on_unavailable: Callable[[str], None],
    ) -> int | None:
        """Request an optional projection without printing into Chat. Errors are for the calling view to show.

        `inbox.read` is a mutation: call it only after the person explicitly confirms the target.
        """
        if method not in contract.PLACES_METHODS:
            raise ValueError(f"not a Places RPC: {method}")
        problem = contract.call_problem(method, params)
        if problem:
            raise ValueError(problem)
        if not self.shared_gateway or self.respawn_reason:
            on_unavailable("source_unavailable")
            return None

        def refused(error: dict[str, Any]) -> bool:
            data = error.get("data")
            reason = as_text(data.get("reason")) if isinstance(data, Mapping) else ""
            if reason != "permission_denied" and contract.is_drift_error(error):
                on_unavailable("source_unavailable")
            else:
                on_unavailable(reason or "request_failed")
            return True

        request = self._request(method, params, on_result, on_error=refused,
                                on_expiry=lambda _seconds: on_unavailable("request_timeout"))
        if request is None:
            on_unavailable("source_unavailable")
        return request

    def set_places_view_invalidator(self, invalidate: Callable[[str], None]) -> None:
        """Register a read-only refresh callback for the current pager, after showing it."""
        if self.pager is None:
            raise RuntimeError("Places invalidation needs an open pager")
        self._places_view_invalidator = invalidate

    def set_places_counts(self, *, inbox: int = 0, signals: int = 0) -> None:
        """Set the quiet chip counts from projections, not from event payloads."""
        if (inbox, signals) != (self._places_inbox, self._places_signals):
            self._places_inbox, self._places_signals = inbox, signals
            self.dirty = True

    def _invalidate_places(self, event: Event) -> None:
        # Plugin events are session-scoped; the three stock change notices are gateway-wide.
        if event.type.startswith("plugin.") and event.session_id and event.session_id != self.sid:
            return
        self.poller.refresh()
        if self.watch_pulse is not None and event.type in ("cron.changed", "sessions.changed"):
            self.watch_pulse.refresh()  # earlier than its own slow poll, which other profiles' watches still need
        if self._places_reader is None and (self._places_inbox or self._places_signals):
            from .places_reader import _EVENT_TO_VIEWS

            # Nothing reads for the chip while Places is closed: a count this event may have made wrong goes.
            stale = _EVENT_TO_VIEWS.get(event.type, ())
            self.set_places_counts(inbox=0 if "inbox" in stale else self._places_inbox,
                                   signals=0 if "signals" in stale else self._places_signals)
        if self.board_reader is not None and self.pager is not None:
            from .bot_board import BotBoard

            if isinstance(self.pager, BotBoard):
                self.board_reader.refresh()
        if self.pager is not None and self._places_view_invalidator is not None:
            self._places_view_invalidator(event.type)

    def _on_event(self, event: Event) -> None:
        if event.type in contract.PLACES_CHANGE_EVENTS:
            self._invalidate_places(event)
            return
        payload = event.payload
        if event.type in ("request.cancel", "approval.cancelled"):
            # Matched by request id whatever the envelope says: a request from a session this TUI is
            # leaving (a switch, `/new`) stays open here until its withdrawal arrives.
            self._on_withdrawn(payload)
            return
        if event.type in contract.SIDE_ANSWER_EVENTS and event.session_id != self.sid:
            self._side_answer(event.type, payload, event.session_id)  # a /bg started before a switch: never dropped
            return
        if event.type == "skills.changed":  # gateway-wide (no session): a skill was installed or removed elsewhere
            # A burst asks once: a catalog still unanswered is read after the change that was broadcast before it.
            if self.sid and not any(call.method == "commands.catalog" for call in self.pending.values()):
                self._refresh_catalog()
            return
        view = self.viewing
        if view is not None and view.watch_sid and event.session_id == view.watch_sid:
            self._view_event(view, event)  # the viewed child's mirrored events: its transcript's, never main's
            if event.type == "tool.complete" and self.slot is not None:
                view.transcript.freeze_chart()
            return
        if not event.type.startswith(contract.GATEWAY_SCOPED_EVENT_PREFIX) and event.session_id != self.sid:
            return
        self._watch_turn(event.type)
        if self.submission is not None and event.type in (
            "tool.generating", "tool.start", "tool.complete", "message.complete",
        ):
            ticket = self.submission.admission_id
            declared = payload.get("admission_id", ticket) if isinstance(payload, Mapping) else ticket
            if (ticket or self.submission.started_id or event.admission_id or declared) and (
                not ticket or self.submission.started_id != ticket or event.admission_id != ticket or declared != ticket
            ):
                self.submission.accepted = False
                self._check_submission()
        if event.type in ("error", "session.replay_gap"):
            self._hold_persistent("Gateway error or replay gap")
            self._drop_dag_followup()
        if event.type == "session.info":
            self._on_session_info(payload)
        elif event.type == "session.replay_gap":
            self._resume_after_gap()
        elif event.type == "session.usage":
            self._take_usage(payload.get("usage"), from_turn=True)
        elif event.type == "connection.request":
            self._hold_persistent("Hermes requested a connection")
            self._on_connection_request(payload)
        elif event.type == "error":
            self._on_error_event(as_text(payload.get("message")) or "The gateway reported an error.")
        elif event.type == "notification.show":
            if as_text(payload.get(contract.NOTIFICATION_KEY)) == MODEL_SWITCH_DROPPED_KEY:
                self._model_switch_dropped(payload)
            else:
                self.notification = notification_from(payload, self.clock()) or self.notification
        elif event.type == "review.summary":
            line = review_line(clean_text(as_text(payload.get(contract.REVIEW_SUMMARY_TEXT))))
            if line:  # one dim row, whenever it comes (it can come during the next turn): it closes nothing
                self.transcript.add_aside(NoticeBlock(line, one_line=True))
        elif event.type in contract.SIDE_ANSWER_EVENTS:
            self._side_answer(event.type, payload)
        elif event.type == "session.control.update":
            control = payload.get(contract.SESSION_CONTROL)
            goal = control.get(contract.CONTROL_GOAL) if isinstance(control, Mapping) else None
            done = goal_done_text(self.goal, goal if isinstance(goal, Mapping) else None)
            if done:
                self.transcript.add_aside(NoticeBlock(done, NOTICE_OK))  # the row goes; its total stays in the scrollback
            self.goal = goal if isinstance(goal, Mapping) else None
            if self.goal is not None:
                self._hold_persistent("Hermes goal in control")
                self._drop_dag_followup()
        elif event.type == "todo.updated":
            # Hermes' plan changed: the OMH plugin projected it into the session's record as the tool finished
            # (post_tool_call runs before Hermes emits this), so the HUD is read now instead of at its next poll.
            self.poller.refresh()
        elif event.type == "session.title":
            self.session_title = " ".join(clean_text(as_text(payload.get(contract.SESSION_TITLE))).split())
        elif event.type == "notification.clear":
            key = as_text(payload.get(contract.NOTIFICATION_KEY))
            if self.notification is not None and key and self.notification.key == key:
                self.notification = None  # a clear for another key, or a late one, leaves a newer notice
        elif event.type.startswith(contract.SUBAGENT_EVENT_PREFIX):
            finished = self.roster.apply(event.type, payload, self.clock())  # folds what it knows; raises on nothing
            if finished is not None:
                self._brief_finished(finished)
            self._view_frame(event.type, payload)  # the working row of the agent on screen
            if isinstance(payload, Mapping):  # a new frame for an agent: its tail is asked for again
                self.tail_misses.pop(as_text(payload.get("subagent_id")), None)
        else:
            if event.type in ("message.start", "message.complete"):
                self.lifecycle_seen += 1
            steer_next = False
            paired = False
            if event.type == "message.complete":  # before the reply closes: a steer row goes where it went before
                status = as_text(payload.get("status")) if isinstance(payload, Mapping) else ""
                steer_next = self._settle_steers_at_turn_end() and not self.stop_asked and status != "interrupted"
                # A stop the person asked for in no way (Esc, `/stop`) is Hermes' own.
                self.transcript.hermes_interrupted = not (self.interrupting or self.stop_asked)  # `_turn_ended` spends it
                self.transcript.cut_in_stop = self.cut_in is not None or self.command_cut_in  # a cut-in's stop is quiet
                self._note_turn(self._turn_end(payload))
                if self.persistent_turn is not None:
                    self._finish_persistent(payload)
                    self.turn_ours = False  # neither ordinary recovery path may follow a persistent turn
                # _arm_auto_continue consumes turn_ours. Take ownership before it does, after admission checks.
                paired = bool(self.turn_ours and self.submission and self.submission.paired
                              and self.submission.started_id is not None and not self.submission.rejected()
                              and not (self.stop_asked or self.interrupting or self.cut_in or self.command_cut_in)
                              and isinstance(payload, Mapping) and payload.get('status') in (None, 'complete', 'ok')
                              and not any(payload.get(k) for k in ('error', 'partial', 'paused', 'failure_reason', 'unsaved')))
                self.transcript.hermes_resuming = self._arm_auto_continue(payload)
            self.transcript.apply(event)
            if event.type in ("tool.generating", "tool.start", "tool.complete"):
                self.turn_had_tool = True
                if self.turn_dag_run is not None and isinstance(payload, Mapping):
                    self.turn_edits.observe(event.type, payload)
            if event.type == "tool.complete" and self.slot is not None:
                self.transcript.freeze_chart()
            self._track_sent_now(event.type)
            self._count_streamed(event.type, payload)
            if event.type == "tool.complete" and isinstance(payload, Mapping):
                if self.turn_dag_run is not None:
                    self.turn_dag_run = dag_block.settled_run(payload, self.turn_dag_run)
                self._observe_persistent(payload)
                self._dag_moment(payload)
                self._take_waking(payload)
                self._show_tool_image(payload)
            if event.type in ("tool.complete", "message.complete") and self.git is not None:
                self.git.refresh()  # a tool or the turn may have changed the files or the branch
            if event.type == "message.start":
                if self.claim == CLAIM_SUBMITTED:
                    self._claimed()  # Hermes admitted the turn, so it took what was staged for it
                self.bg_done = None  # the session is awake: the row's offer was for an idle one
                # A turn started (this TUI's prompt, another client's): a `continue` that waited is not sent into it.
                self.auto_continue, self.auto_continue_out = None, False
                self.suggestion = None  # a suggestion is for the turn it came from, never one running
                self.hermes_next_due = None  # Hermes' next prompt, or any turn: the queue goes at its end
                self.turn_ours = self.turn_pending
                if self.submission is not None:
                    self.submission.started_id = event.admission_id
                    self._check_submission()
                if not self.turn_ours or self.persistent_turn is None:
                    self._hold_persistent("Another turn started")
                self.auto_dag = None
                if not self.turn_ours or self.goal is not None:
                    self.turn_dag_run = None
                self._note_turn(TURN_OPEN)  # its end, once seen, says how it ended (`turn_ends`)
                if not self.turn_pending:  # a turn this TUI did not start (a resumed one, a server queue)
                    self.busy_since = self.clock()
                    self._forget_waits()  # a turn starts: the last wait and its end line were the idle session's
                    self.turn_waited = 0.0
                    self._count_from_here()
                self.turn_pending = False
                self._interrupt_persistent()
            elif event.type == "message.complete":
                self.turn_pending = False
                if paired and self._sync_here() and self.agent_sync:
                    self.agent_sync.complete(self.transcript)
                self._take_usage(payload.get("usage"), from_turn=True)
                self._record_turn_speed(payload)
                self._dag_ends_due()
                self._retire_finished_plan()  # above the done line: the turn that finished the plan ends here
                seconds = self.clock() - self.busy_since
                ended_at = self.wall_clock() if self._timestamps_shown() else None
                self.transcript.add_turn_summary(seconds, self._turn_tokens(), self._turn_wait(), ended_at)
                self._alert_turn_end(seconds)
                self._turn_ended(failed=isinstance(payload, Mapping) and as_text(payload.get("status")) == "error",
                                 steer_next=steer_next)
                self._arm_dag_followup(payload)
                self._arm_suggestion(payload)
                assistant_block = self.transcript.last_completed_assistant
                self.transcript.last_completed_assistant = None
                persisted = payload.get("persisted_turn") if isinstance(payload, Mapping) else None
                complete_status = as_text(payload.get("status")) if isinstance(payload, Mapping) else ""
                if (isinstance(persisted, Mapping) and persisted.get("complete") is True
                        and (not complete_status or complete_status == "complete")
                        and not (isinstance(payload, Mapping) and (payload.get("partial") or payload.get("paused")))
                        and assistant_block is not None and assistant_block.done and assistant_block.text.strip()
                        and self._gateway_provenance_ok(profile=self.launch_profile, session_id=self.stored_id)):
                    final_rid = persisted.get("final_assistant_row_id")
                    if isinstance(final_rid, int) and not isinstance(final_rid, bool) and final_rid > 0:
                        from . import profile_sessions

                        row_ids = persisted.get("row_ids")
                        valid_row_ids = (
                            isinstance(row_ids, list)
                            and len(row_ids) >= 2
                            and row_ids[-1] == final_rid
                            and all(isinstance(rid, int) and not isinstance(rid, bool) and rid > 0 for rid in row_ids)
                        )
                        if valid_row_ids:
                            turn_blocks = self.transcript.turn_blocks_up_to(assistant_block)
                            blocks = self.transcript.blocks
                            turn_start = min(self.transcript._turn_start, len(blocks))
                            first_user: UserBlock | None = None
                            for b in reversed(blocks[:turn_start]):
                                if isinstance(b, AssistantBlock):
                                    break
                                if isinstance(b, UserBlock) and not b.recorded:
                                    first_user = b
                                    break
                            if first_user is None:
                                first_user = next(
                                    (b for b in turn_blocks if isinstance(b, UserBlock) and not b.recorded),
                                    None,
                                )
                            if first_user is not None:
                                self._pending_transcript_acks.append((
                                    self.launch_profile,
                                    self.stored_id,
                                    first_user,
                                    profile_sessions.RenderedRowProof(
                                        row_id=row_ids[0],
                                        role="user",
                                        text=first_user.text,
                                    ),
                                ))
                            if len(row_ids) > 2:
                                mid_blocks: list[tuple[Any, profile_sessions.RenderedRowProof]] = []
                                for b in turn_blocks:
                                    if b is first_user or b is assistant_block:
                                        continue
                                    if isinstance(b, UserBlock) and not b.recorded and b.text.strip():
                                        mid_blocks.append((
                                            b,
                                            profile_sessions.RenderedRowProof(
                                                row_id=0,
                                                role="user",
                                                text=b.text,
                                            ),
                                        ))
                                    elif isinstance(b, AssistantBlock) and b.text.strip():
                                        mid_blocks.append((
                                            b,
                                            profile_sessions.RenderedRowProof(
                                                row_id=0,
                                                role="assistant",
                                                text=b.text,
                                            ),
                                        ))
                                if mid_blocks:
                                    self._pending_turn_candidates.setdefault(
                                        (self.launch_profile, self.stored_id), []
                                    ).append((tuple(row_ids[1:-1]), mid_blocks))
                        self._pending_transcript_acks.append((
                            self.launch_profile,
                            self.stored_id,
                            assistant_block,
                            profile_sessions.RenderedRowProof(
                                row_id=final_rid,
                                role="assistant",
                                text=assistant_block.text,
                            ),
                        ))

    def _dag_moment(self, payload: Mapping[str, Any]) -> None:
        """An `omh_dag` call that defined, repaired, extended or ended a run prints the run's graph (`dag_block`)."""
        found = dag_block.moment(payload, self.dag_ends)
        if found is None:
            return
        title, run, _added = found
        if title.startswith(dag_block.END):
            # The end waits for the turn's end: a goal check that extends the run in the same turn moves it on, and
            # the extend's block shows that instead of an end the person never saw happen.
            self.dag_end_due[run] = title
            return
        self.dag_end_due.pop(run, None)
        graph = self._read_dag_graph()
        if graph is not None:
            self.transcript.add_aside(dag_block.DagBlock(title, graph, added=tuple(_added)))

    def _dag_ends_due(self) -> None:
        """The run ends this turn reached, each printed once if its run is still over as the turn ends."""
        due, self.dag_end_due = self.dag_end_due, {}
        for title in due.values():
            graph = self._read_dag_graph()
            if graph is not None and not graph.get("dag_open"):
                self.transcript.add_aside(dag_block.DagBlock(title, graph))
                # The view under the composer goes in the frame that prints the end: this read is fresher than the
                # panel's payload, which can still show a lane running.
                self._retire_finished_run(graph)

    def _read_dag_graph(self) -> Mapping[str, Any] | None:
        return self.read_dag_graph(self.environ.get("OMH_HOME") or None, self.environ.get("HERMES_HOME") or None,
                                   self.stored_id)

    def _alert_question(self, slot: PromptSlot) -> None:
        """Once per request, as its slot opens (the wait is on the person), however many questions a clarify carries:
        the bell an approval always rang, and where the terminal shows the turn end's notification (OSC 9 or 777)
        that too, saying what Hermes asks; none with OMH_TUI_BELL=0."""
        if self.environ.get(BELL_ENV) == BELL_OFF:
            return
        signal = attention_sequence(self.environ, truncate(slot.attention(), QUESTION_ALERT_CHARS))
        self.terminal.write(BELL if signal == BELL or self._window_focused() else BELL + signal)

    def _alert_turn_end(self, seconds: float) -> None:
        """A turn of `TURN_ALERT_SECONDS` or more ends with the terminal's attention signal, unless OMH_TUI_BELL=0.
        Inside omher nothing: the progress done (`_write_progress`) is the signal, and omher marks the row itself."""
        if (seconds < TURN_ALERT_SECONDS or self.environ.get(BELL_ENV) == BELL_OFF
                or self.environ.get("TERM_PROGRAM") == OMHER_TERMINAL):
            return
        signal = attention_sequence(self.environ, TURN_ALERT_TEXT.format(elapsed=elapsed_text(seconds)))
        self.terminal.write(BELL if self._window_focused() else signal)

    def _window_focused(self) -> bool:
        """Whether the terminal said it has focus (a focus report arrived and none since took it away): then a desktop
        notification (OSC 9 or 777) would only repeat what the person sees, and the bell alone is rung. Never reported
        is unknown, not focused: the full signal, as before."""
        return self.decoder.focus_seen and self.decoder.unfocused_at is None

    def _write_title(self) -> None:
        """The terminal title, `<session title> · <state>`, written only when it changed (the first one pushes the old)."""
        state = STATE_WAITING if self.slot is not None else STATE_RUNNING if self._busy() else STATE_IDLE
        self.herdr.report(HERDR_STATES[state])
        self._write_progress(state == STATE_RUNNING)
        self._write_program_status(state)
        words = f"{self.session_title or TITLE_DEFAULT} · {state}"
        if words == self.title_words:
            return  # every frame asks; most change nothing here
        self.title_words = words
        title = truncate_left(words, TITLE_CHARS)
        if title == self.shown_title:
            return
        self.shown_title = title
        push = "" if self.title_pushed else TITLE_PUSH
        self.title_pushed = True
        self.terminal.write(push + TITLE_SET.format(title))  # the session title was cleaned as it arrived

    def _write_progress(self, working: bool) -> None:
        """OSC 9;4 working or done, written only when it changes and only on a terminal that reads it as progress
        (`PROGRESS_TERMINALS`, `PROGRESS_ENV_MARKS`). It is state, not a ring: OMH_TUI_BELL=0 keeps it."""
        if working == self.progress_shown or not progress_understood(self.environ):
            return
        self.progress_shown = working
        self.terminal.write(PROGRESS_WORKING if working else PROGRESS_DONE)

    def _write_program_status(self, state: str) -> None:
        """The title's state as OSC 7501 (`program_status_understood`), on change only: `working` while a turn runs,
        `blocked` with what an open request waits on, `done` once either ends. Idle before any report says nothing:
        a launch that has not worked has no turn to call finished."""
        if not program_status_understood(self.environ):
            return
        if state == STATE_RUNNING:
            shown = ("working", "")
        elif state == STATE_WAITING:
            method = self.slot.method if self.slot is not None else ""
            shown = ("blocked", PROGRAM_STATUS_KINDS.get(method, "question"))
        elif self.program_status_shown is not None:
            shown = ("done", "")
        else:
            return
        if shown == self.program_status_shown:
            return
        self.program_status_shown = shown
        self.terminal.write(program_status_sequence(*shown))

    def _clear_program_status(self) -> None:
        """`state=clear` once anything was reported: a pane back at its shell is no agent (the way out, a stop)."""
        if self.program_status_shown is None:
            return
        self.program_status_shown = None
        self.terminal.write(PROGRAM_STATUS_CLEAR)

    def _watch_turn(self, event_type: str) -> None:
        """Say once when a submitted turn has brought no event it shows, only types the contract does not declare.

        The first of TURN_PROGRESS_EVENTS ends the watch for the turn, and so
        does a turn that is no longer pending (refused) and a session change
        (`_adopt_session`); any other declared type, and a gateway-scoped one,
        neither counts nor ends it. The count starts again with every turn,
        but a turn whose undeclared types were all named before says nothing:
        a Hermes that streams a new harmless type ahead of every turn would
        otherwise repeat the notice on each one. A turn whose events Hermes
        renamed would otherwise only look like one that never finishes.
        """
        unknown = self.turn_unknown
        if unknown is None or event_type.startswith(contract.GATEWAY_SCOPED_EVENT_PREFIX):
            return
        if event_type in TURN_PROGRESS_EVENTS or not self.turn_pending:
            self.turn_unknown = None
            return
        if event_type in contract.HANDLED_EVENTS or event_type in contract.UNREAD_EVENTS:
            return
        if event_type not in unknown:
            unknown.append(event_type)
        self.turn_unknown_count += 1
        if self.turn_unknown_count > UNKNOWN_EVENTS_BEFORE_NOTICE:
            if not self.unknown_named.issuperset(unknown):
                types = ", ".join(clean_text(name)[:UNKNOWN_EVENT_NAME_CHARS] for name in unknown)
                self.transcript.add_notice(UNKNOWN_EVENTS_NOTICE.format(types=types), NOTICE_WARN)
                self.unknown_named.update(unknown)
            self.turn_unknown = None

    def _on_error_event(self, message: str) -> None:
        """A bare `error` event; during a turn it ends that turn.

        Hermes sends no `message.complete` after it refuses a turn (another
        process owns the session) or cancels one before the agent was ready, so
        the turn closes here and the queue moves on, as Ink's `recordError` does
        (unless the person interrupted the turn: `_turn_ended`).
        """
        if not self._busy():
            self.transcript.add_notice(message, NOTICE_ERROR)
            return
        self._settle_steers_at_turn_end()
        self.transcript.fail_turn(message)
        self.turn_pending = False
        self._turn_ended(failed=True)

    def _on_connection_request(self, payload: Mapping[str, Any]) -> None:
        """Hermes waits on an app connection the TUI cannot complete; say so once per operation."""
        operation = as_text(payload.get("op_id"))
        if operation in self.connection_ops:
            return
        self.connection_ops.add(operation)
        self.transcript.add_notice(CONNECTION_NOTICE, NOTICE_WARN)

    def _on_session_info(self, payload: Mapping[str, Any]) -> None:
        if "cwd" in payload:
            raw_cwd = as_text(payload.get("cwd"))
            new_cwd = raw_cwd if raw_cwd and os.path.isabs(raw_cwd) else ""
            if new_cwd != self.session_cwd:
                self.session_cwd = new_cwd
                self._invalidate_diff_pager("session workspace changed" if new_cwd else "session workspace unknown")
        self._take_skills(payload)
        self._take_title(payload)
        new_model = as_text(payload.get("model")).strip()
        provider_word = as_text(payload.get("provider")).strip()
        if provider_word:
            self.model_provider = provider_word
        elif new_model and new_model != self.model:
            self.model_provider = ""
        self.model = new_model or self.model
        route = (new_model, provider_word)
        if all(route):
            self.info_routes.append(route)
            if len(self.info_routes) > INFO_ROUTES_KEPT:
                del self.info_routes[0]
                self.info_routes_dropped += 1
        self._take_usage(payload.get("usage"))
        self._take_session_state(payload)
        # `running` is not read: the previous turn's closing `running: false` arrives after
        # `message.complete`, by which time a queued prompt may already be pending.
        self._adopt_stored(as_text(payload.get("stored_session_id")))
        self._update_pending_queue(payload)

    def _take_title(self, info: Mapping[str, Any]) -> None:
        """The title a session's info names (a resumed session's, or one Hermes named since); one naming none, as a
        lazy info does, leaves the shown one. `session.title` says a rename as it happens."""
        title = " ".join(clean_text(as_text(info.get(contract.SESSION_TITLE))).split())
        if title:
            self.session_title = title

    def _take_skills(self, info: Mapping[str, Any], *, opening: bool = False) -> None:
        """A lazy build can report an empty placeholder. A full report supersedes even a populated snapshot.

        Legacy stdio creates may omit the lazy flag. A shared gateway can send its only report in the create
        answer. A later missing or malformed field says nothing about skills the session already reported.
        """
        skills = info.get("skills")
        if not isinstance(skills, dict) or not all(
            isinstance(key, str) and isinstance(names, list) and all(isinstance(n, str) and n.strip() for n in names)
            for key, names in skills.items()
        ):
            return
        if not any(skills.values()) and (info.get("lazy") or (opening and not self.shared_gateway and "lazy" not in info)):
            return
        self.skills_due = None
        # An empty scan also occurs on discovery errors. It cannot establish a stale install path.
        rows = skill_rows(skills) if any(skills.values()) else Skills((), 0, (), 0)
        omh_home = self._omh_home()
        if omh_home is not None and (rows.omh or rows.hermes):
            hermes_home = self.history_file.parent if self.history_file is not None else None  # this profile's
            rows = replace(rows, omh_installed=installed_omh_count(omh_home, hermes_home))
        home = self._snapshot_home()
        # What the next launch draws first, kept only when this info names the profile the launch opened on.
        same_profile = info.get("profile_name") == self.launch_profile
        if home is not None and same_profile and rows != self.snapshot_kept:
            write_snapshot(home, *self._snapshot_key(), rows)
            self.snapshot_kept = rows
        self.session_skills = rows
        self.dirty = True

    def _take_usage(self, usage: object, *, from_turn: bool = False) -> None:
        """A usage block with context figures replaces the shown ones; one without leaves them. Its `output` counts tokens.

        A block with a `cost_usd` number replaces the session's cost (`cost_label`); one without leaves it.

        A turn's tokens are the `output` counter's rise from where it stood as
        the turn began. The counter has started over when a block reads less
        than that, or reads more with no more `calls` than then: the turn
        counts from 0, and so does every later turn of the session. Hermes
        bf0203a794's gateway starts both counters over at every turn (each
        turn's `calls` begins at 1 again), so a turn's first block can read 50
        after the last turn's 9. A turn that began with no counter known (one
        already running when its session was opened) counts from the first
        block it brings. A block that moves the counter replaces the estimate
        of what streamed before it.
        """
        self.session_cost = cost_label(usage) or self.session_cost
        percent = context_percent(usage)
        if percent is not None and isinstance(usage, dict):
            self.context_percent = percent
            self.context_used, self.context_max = usage["context_used"], usage["context_max"]
        output, calls = usage_count(usage, "output"), usage_count(usage, "calls")
        if output is None:
            return
        base, calls_base = self.turn_output_base, self.turn_calls_base
        if base is None:
            if self._busy():
                self.turn_output_base, self.turn_calls_base = output, calls
        elif output < base or (output != base and calls is not None and calls_base is not None and calls <= calls_base):
            self.turn_output_base, self.turn_calls_base = 0, 0
            self.usage_restarts = True
        if output != self.usage_output:
            self.turn_streamed = 0.0
        self.usage_output, self.usage_calls = output, calls
        if from_turn:
            self.turn_usage_seen = True
        self._raise_shown()

    def _count_from_here(self) -> None:
        """A turn begins: its tokens count from the counter as it stands, or from 0 once the counter has started over."""
        self.turn_output_base = 0 if self.usage_restarts else self.usage_output
        self.turn_calls_base = 0 if self.usage_restarts else self.usage_calls
        self.turn_streamed, self.turn_shown = 0.0, 0
        self.turn_speed_start = self.busy_since
        self.turn_first_token_at = None
        self.turn_usage_seen = False
        self.turn_had_tool = False
        self.spinner_verb = ""

    def _current_provider(self) -> str:
        """The live session's active provider slug, when known from `session.info` or a confirmed switch."""
        if self.model_provider:
            return self.model_provider
        if self.model:
            return next((prov for named, prov in reversed(self.info_routes) if named == self.model), "")
        return ""

    def _record_turn_speed(self, payload: object) -> None:
        """Record real observed TTFT and decode tok/s on clean single-call turn completion."""
        if not isinstance(payload, Mapping) or not self.turn_usage_seen:
            return
        if self.interrupting or self.stop_asked or self.turn_had_tool or self._turn_wait() > 0:
            return
        if (
            self.usage_calls is not None
            and self.turn_calls_base is not None
            and (self.usage_calls - self.turn_calls_base) > 1
        ):
            return
        status = as_text(payload.get("status"))
        if status not in ("", "complete") or payload.get("partial") or payload.get("paused"):
            return
        home = self._omh_home()
        model = self.model.strip()
        provider = self._current_provider()
        started = self.turn_speed_start
        first_at = self.turn_first_token_at
        tokens = self._turn_tokens()
        if home is None or not model or not provider or started is None or first_at is None or tokens is None or tokens <= 0:
            return
        ttft_s = first_at - started
        decode_s = self.clock() - first_at
        if ttft_s <= 0 or decode_s <= 0:
            return
        record_speed_sample(home, model, provider, ttft_s, tokens / decode_s)

    def _count_streamed(self, event_type: str, payload: object) -> None:
        """What the model wrote, as it reaches the TUI during a turn: the reply and the reasoning as they stream,
        commentary that did not stream, and a tool call's arguments as the call starts (Hermes streams only its name).

        With Hermes' `display.show_reasoning` off no reasoning streams, so a
        turn that thinks counts only at its next usage block.
        """
        if not self._busy() or not isinstance(payload, Mapping):
            return
        if event_type in ("message.delta", "reasoning.delta", "thinking.delta"):
            text = as_text(payload.get("text"))
            if text and self.turn_speed_start is not None and self.turn_first_token_at is None:
                self.turn_first_token_at = self.clock()
            if event_type == "thinking.delta":
                return
        elif event_type == "message.interim" and not payload.get("already_streamed"):
            text = as_text(payload.get("text"))
        elif event_type == "tool.start" and payload.get("args"):
            text = json.dumps(payload.get("args"), ensure_ascii=False)
        else:
            return
        self.turn_streamed += streamed_tokens(text)
        self._raise_shown()

    def _raise_shown(self) -> None:
        """The working row's tokens: the counter's rise and what streamed since it last moved, never fewer than it said."""
        self.turn_shown = max(self.turn_shown, (self._turn_tokens() or 0) + math.ceil(self.turn_streamed))

    def _turn_tokens(self) -> int | None:
        """What the running (or just ended) turn has written, by the usage counter; None before it has written any."""
        if self.usage_output is None or self.turn_output_base is None:
            return None
        written = self.usage_output - self.turn_output_base
        return written if written > 0 else None

    def _on_withdrawn(self, payload: Mapping[str, Any]) -> None:
        ids = {as_text(payload.get("id"))} - {""}
        request_ids = payload.get("request_ids")
        if isinstance(request_ids, list):
            ids.update(value for value in request_ids if isinstance(value, str) and value)
        self.waiting_requests = deque(
            request for request in self.waiting_requests if not _matches(request.id, request.params, ids)
        )
        slot = self.slot
        if slot is not None and _matches(slot.request_id, slot.params, ids):
            self._close_slot()
            self.transcript.add_answer(slot.withdrawn_outcome(as_text(payload.get("reason"))), NOTICE_ERROR,
                                       clarify=slot.method == "clarify")

    # ── server requests and the prompt slot ──

    def _on_server_request(self, request: ServerRequest) -> None:
        """Open `request` in the slot, or queue it behind the open one; one the TUI cannot show is declined at once."""
        self._hold_persistent("Hermes requested a decision")
        self._drop_dag_followup()  # a decision belongs to the person even if the request later disappears
        opened = open_request(request.id, request.method, request.params)
        if isinstance(opened, ImmediateAnswer):
            self._respond(opened.answer)
            self.transcript.add_notice(opened.notice, NOTICE_WARN)
            return
        if self.slot is not None:
            self.waiting_requests.append(request)
            return
        self._screen_transcript().freeze_chart()
        if (self.viewing is not None or self.view_opening is not None) and self._request_owner(request.params) == self.sid:
            self.transcript.freeze_chart()
            self._leave_view()  # main's question is answered on main's screen, the drafts as they were, an open dropped
        if self.pager is not None:
            self._leave_pager()
        if self.chains_open:
            self.chains_closing = True  # the picker cancels at its next read; the question shows once it has closed
        self.slot = opened
        self.painted_approval = None
        if opened.method == "clarify":
            # Once, as it opens: the reasoning the model wrote in place of a reply before this call (`silent_lead`).
            opened.silent_lead = self.read_silent_lead(
                self.environ.get("HERMES_HOME", ""), self.stored_id, self.transcript.running_clarify_id())
        self.slot_opened_at = self.clock()
        if self.waiting_since is None:
            self.waiting_since = self.slot_opened_at
            self.transcript.set_waiting(True)
        self.slot_arm_seconds = REPORTING_SLOT_ARM_SECONDS if self._reports_may_arrive() else SLOT_ARM_SECONDS
        self._settle_list()  # a question has the keys now: the agent list gives them up
        self._settle_kanban()
        self._alert_question(opened)
        self.composer._drop_pending()
        if opened.wants_text:
            # An answer to Hermes is typed into a composer of its own, which records no history.
            self.slot_draft, self.composer = self.composer, self._answer_composer(opened)

    def _answer_composer(self, slot: PromptSlot) -> Composer:
        """A composer for `slot`'s typed answer. A clarify question's is modal as the draft set aside is; secrets and
        codes stay plain."""
        composer = Composer(masked=slot.masked, records_history=False)
        if slot.method == "clarify" and self._draft().vim:
            composer.set_vim(True)
        return composer

    def _modal_field(self) -> bool:
        """Whether a clarify question's text field is open and modal (`display.vim_mode`)."""
        return (
            self.slot is not None and self.slot.method == "clarify" and not self.slot.picking and self.composer.vim
        )

    def _field_grammar(self, event: Key | Paste) -> bool:
        """Whether a modal clarify field's Vim grammar takes `event` ahead of the question (`_slot_owns`): the Esc that
        leaves INSERT, and every key after a half-typed command or in VISUAL. A paste drops a half-typed command and
        goes the usual way, as on the draft. In plain NORMAL, Esc, Up and Down are the question's again."""
        if not self._modal_field():
            return False
        composer = self.composer
        if not composer.normal:
            return isinstance(event, Key) and event.name == ESCAPE
        if not (composer.pending or composer.visual):
            return False
        if isinstance(event, Paste):
            composer._drop_pending()  # a paste goes in as on the draft
            return False
        if event.name == CHAR and event.ctrl and not event.alt and event.char == "v":
            composer._drop_pending()  # Ctrl+V ends a command and a selection; a field reads no clipboard
            composer._clear_visual()
            return False
        return True

    def _request_owner(self, params: Mapping[str, Any]) -> str:
        """The session a server request came from: its `session_id`, main's when it names none."""
        return as_text(params.get("session_id")) or self.sid

    def _answer(self, answer: Answer) -> None:
        owner = self._request_owner(self.slot.params) if self.slot is not None else self.sid
        self._respond(answer)
        if answer.stops and owner != self.sid:  # a continued child's own question: its deny stops that child only
            self._request("session.interrupt", {"session_id": owner}, lambda result: None, lambda error: True)
        elif answer.stops and self._busy():
            self._interrupt()  # after the deny, so the tool Hermes holds wakes up denied before the turn stops
        self._note_approval(answer)
        self._note_question(answer)
        if answer.tell:
            self._open_tell(owner)  # before the slot closes: a question waiting behind it then sets this composer aside
        self._close_slot()

    def _note_question(self, answer: Answer) -> None:
        """What the person answered a clarify, sudo or secret question, under the call it was about: in green
        what they gave, in red a cancel, a decline or a skip (`PromptSlot.outcomes`; never a value typed masked)."""
        if self.slot is not None:
            clarify = self.slot.method == "clarify"
            for answered, words in self.slot.outcomes(answer.frame):
                self.transcript.add_answer(words, NOTICE_OK if answered else NOTICE_ERROR, clarify=clarify)

    def _note_approval(self, answer: Answer) -> None:
        """An approval's answer, in green or red, under the tool call it was about: what the person decided."""
        slot = self.slot
        result = answer.frame.get("result")
        choice = result.get("choice") if slot is not None and slot.method == "approval" and isinstance(result, dict) else None
        if choice in APPROVAL_OUTCOMES:
            command = first_line(as_text(slot.params.get("command"))).expandtabs(TAB_CELLS) if slot is not None else ""
            outcome, level = APPROVAL_OUTCOMES[choice]
            self.transcript.add_answer(f"{outcome} · {command}" if command else outcome, level)

    def _close_slot(self) -> None:
        """The slot goes and the draft comes back as it was; a request that waited behind it opens at once.

        Nothing draws a frame in between, so a waiting question that hides the
        composer opens with it still hidden.
        """
        slot, self.slot = self.slot, None
        if self.pager is not None and self.pager is self.question_view:
            self._leave_pager()  # it paged the question that just closed
        self.question_view = None
        if slot is not None and self.slot_draft is not None:
            self.composer, self.slot_draft = self.slot_draft, None
        self.composer._drop_pending()
        while self.slot is None and self.waiting_requests:
            self._on_server_request(self.waiting_requests.popleft())
        if self.slot is None and self.waiting_since is not None:  # nothing waits on the person any more
            self.turn_waited += self.clock() - self.waiting_since
            self.waiting_since = None
            self.transcript.set_waiting(False)

    def _open_tell(self, owner: str = "") -> None:
        """After an approval's tell row sent the deny: the draft is set aside and the composer, labelled on the mode
        row, takes what the person tells Hermes instead (`_tell`). It shares the draft's history.

        Picked while the field is already open (the turn went on and asked
        again), it keeps that field and what is typed in it: the composer
        there is the field, not the draft.
        """
        if self.tell_draft is not None:
            return
        self.tell_owner = owner if owner != self.sid else ""  # a continued child's: its own turn, not main's
        self.tell_turn_runs = self._busy() if not self.tell_owner else False
        draft = self.composer
        draft._drop_pending()
        self.tell_draft = draft
        self.composer = Composer(history=draft.history, on_record=draft.on_record)

    def _leave_tell(self) -> None:
        """The draft comes back; what was typed to tell Hermes and not sent stays in this session's history (Up)."""
        if self.tell_draft is None:
            return
        typed = self.composer.expanded()
        self.composer, self.tell_draft = self.tell_draft, None
        self.composer._drop_pending()
        self.composer.record(typed, sent=False)

    def _tell(
        self, text: str, shown: str = "", chips: tuple[tuple[str, str], ...] = (), images: Sequence[Attachment] = ()
    ) -> None:
        """What the person sent after the tell row: the draft comes back and the text goes into the turn whose
        approval was denied as a steer, the way Ctrl+Enter sends it (`_steer_or_submit`). Once that turn has ended
        it is an ordinary prompt, queued behind any turn that started since (a queued prompt's), so it never steers
        another turn. An empty send leaves the composer waiting for the text."""
        if not text.strip():
            return
        self._leave_tell()
        owner, self.tell_owner = self.tell_owner, ""
        if owner:  # a continued child asked: what to do instead goes to that child's session, never main's turn
            self._tell_child(owner, text, shown, images)
            return
        if self.tell_turn_runs:
            self._steer_or_submit(text, shown, chips, images)
        else:
            self._submit(text, shown, chips, images=images)

    def _turn_wait(self) -> float:
        """Seconds questions have waited on the person in the running (or just ended) turn, the open wait included."""
        return self.turn_waited + (self.clock() - self.waiting_since if self.waiting_since is not None else 0.0)

    def _decline_all_requests(self) -> int:
        """Answer every open and waiting request with its decline frame (the session is going away); how many."""
        declined = 0
        # The waiting ones first: closing the open slot would open the next one.
        while self.waiting_requests:
            request = self.waiting_requests.popleft()
            opened = open_request(request.id, request.method, request.params)
            self._respond(opened.answer if isinstance(opened, ImmediateAnswer) else opened.decline())
            declined += 1
        if self.slot is not None:
            self._answer(self.slot.decline())
            declined += 1
        return declined

    # ── input ──

    def _set_composer(self, text: str) -> None:
        self.composer.replace(0, len(self.composer.text), text)

    def _on_input(self, event: Key | Paste | Mouse) -> None:
        """One input event. While a queued command is out (`_queued_command_out`), a key for a picker or a question
        is that command's too: the call a pick or an answer makes (`/model`'s `config.set`) holds the queue."""
        opened = self.queue_command_open
        if self.queue_command_calls is not None and (self.slot is not None or self._front_picker() is not None):
            self.queue_command_open = True
        try:
            self._on_event_input(event)
        finally:
            self.queue_command_open = opened
            self._sync_proofread()

    def _on_event_input(self, event: Key | Paste | Mouse) -> None:
        if self._places_reader is None:
            self._settle_kanban()
        if self.watch_actions is not None and not self._watch_actions_available():
            self.watch_actions.disarm()
        if self._close_stale_chart_pager():
            return  # this input belonged to the old chart, not the composer or its replacement
        if self.proofread_review is not None and not self._proofread_foreground():
            self._close_proofread()
        if (self.proofread_review is None and isinstance(event, Key) and event.name == ENTER
                and self._proofread_foreground()
                and self.clock() < getattr(self, "proofread_enter_until", 0)):
            self.proofread_enter_until = self.clock() + proofread.ARM_SECONDS
            return  # require a quiet interval after closing; buffered/repeated Enter cannot send
        if self.proofread_review is not None:
            self._proofread_key(event)
            return
        if self.proofread_job is not None and not self.proofread_job.snapshot.matches(
            self.composer, self._proofread_owner(),
        ):
            self.proofread_job = None
        if isinstance(event, Mouse):
            self.report_at = self.clock()
            if not event.motion and event.button not in (WHEEL_UP, WHEEL_DOWN):
                self.button_held = event.pressed
            if self.launch_picker is not None:
                self._launch_picker_click(event)
            elif self.pager is not None:
                self._pager_mouse(event)
            elif not self._chart_click(event):
                self._on_mouse(event)  # never a key: whatever it is, it types nothing
            return
        self.wheel_lent = False  # the screen's mouse is the TUI's again from the next frame: a drag copies clean
        if self._copy_key_dropped(event):
            return
        self._drop_selection()  # it is of the screen as it is, which a key may move
        if self.pager is not None:
            if self._places_cancel_landing is not None:
                self._places_cancel_landing()
            self.pager.clear_selection()  # it is of the page on the screen, which a key may move
            if self.log_agent and isinstance(event, Key) and event.name in (LEFT, RIGHT):
                self._step_agent_log(-1 if event.name == LEFT else 1)
            elif not self.pager.handle_key(event, self.size[1]):
                self._leave_pager()
            return
        if self.watch_actions is not None and self._watch_actions_available():
            strip = self.watch_actions
            if strip.confirming is None and isinstance(event, Key) and self._busy() and (
                event.name == ESCAPE or (event.name == CHAR and event.ctrl and not event.alt and event.char == "c")
            ):
                # Nothing armed and a turn running: Esc and Ctrl+C stop it in one press, as on main. The strip steps
                # aside unless a Hermes call is in flight, whose outcome it still owes. Between turns both only close
                # the strip (`WatchActionStrip.handle_key`), so a kept chat draft is never cleared by them.
                if not strip.working:
                    self.watch_actions = None
                self.dirty = True
            else:
                if not isinstance(event, Key):
                    strip.disarm()  # a paste only takes a confirmation back, as any other key does
                elif not self._display_key(event) and not strip.handle_key(event):
                    self.watch_actions = None
                self.dirty = True
                return
        if self.kanban_focus is not None and self._kanban_available() and (
            self._kanban_display_key(event) or self._kanban_interrupts(event)
        ):
            return  # main's display keys, and Esc's stop while an uncancellable write is in flight
        if self.kanban_focus is not None and self._kanban_key(event):
            return
        if self.slot is None and self._front_picker() is not None:
            self.composer._drop_pending()  # the picker owns input, including display keys that return below
        if (not self.composer.visual or self.slot is not None or self._front_picker() is not None) and (
            self._display_key(event)
        ):
            return
        if isinstance(event, Key) and event.name == CHAR and event.ctrl and event.char == "c" and (
            self.composer.pending and self._exit_said()
        ):
            # The second Ctrl+C exits over a half-typed command too (a find target, an operator, a count). Any other
            # Ctrl+C over one only drops it, as in Vim; over the leader it does what it does unarmed (below).
            self.composer._drop_pending()
        if self.slot is None and self.composer.normal and self.composer._prefix in ("f", "F", "t", "T") and (
            self._front_picker() is None
        ):
            # A search target owns even global shortcuts; keep picker acquisition and Paste's usual route.
            if self.picker is not None and self._picker_arms(event):
                self.composer._drop_pending()
                self._picker_key(event)
                return
            if isinstance(event, Key) and event.name == ESCAPE:
                self._escape(event)  # drops the target as any pending command's Esc does, holding a waiting continue
                return
            if isinstance(event, Paste) or (self.composer.visual and (
                event.name == ENTER or (event.name == CHAR and event.ctrl and not event.alt and event.char == "v")
            )):
                self.composer._drop_pending()
            else:
                self._on_composer(self._edit(self.composer, event), event)
                return  # Composer keeps shared Ctrl undo/redo; every other non-target is consumed.
        if self.composer.leader and isinstance(event, Key) and event.name == CHAR and event.ctrl and event.char == "c":
            self.composer._drop_pending()  # Ctrl+C does what it does unarmed, a question's text field included
        if self.slot is not None and self._slot_arming(event):
            return  # in the first moment of a question every key is ignored: nothing typed, cleared or sent
        if (isinstance(event, Key) and event.name == CHAR and event.alt and not event.ctrl
                and event.char.lower() == "p" and not self.composer.pending and not self.composer.visual
                and self.pager is None and self._front_picker() is None and self.colon is None
                and self.list_selected is None and self.tree_selected is None
                and (self.slot is None or (self.slot.method == "clarify" and not self.slot.picking))):
            self._sync_proofread()
            if self.proofread_checked:
                self._remember_proofread_preference()
                self._refresh_proofread_dictionary()  # another window may have saved a word since
                self._open_proofread_issue()
            else:
                self.proofread_intent = True
                self._start_proofread()
            return
        if self._field_grammar(event):
            self._on_composer(self._edit(self.composer, event), event)
            return
        if self.slot is not None and _slot_owns(self.slot, event, self.composer.text):
            question = self.slot.question_index
            self._sync_draft(self.slot)  # the clarify field's words, which a Submit row sends
            answer = self.slot.handle_key(event)
            if isinstance(answer, TypeIt):
                self.composer.handle(answer.key)  # the key that opened the clarify's text field is its first text
            elif answer is not None:
                if self.slot.method == "approval" and not answer.stops and not answer.tell:
                    # A resize, a clipped/faulted card, or arrows in the same input batch as Enter.
                    # Discard the key. Never replay it when that scope becomes visible.
                    if not isinstance(event, Key) or self.painted_approval != (self.slot.request_id, self.size, self.slot.selected):
                        return
                    # A resize can arrive while a batch is being decoded, after the loop's resize check.
                    if self.terminal.resized() or self.terminal.size() != self.size:
                        self._on_resize()
                        return
                    arrived = self.clock() if event.arrived_at is None else event.arrived_at
                    if arrived - self.approval_visible_at < self.slot_arm_seconds:
                        self.approval_visible_at = max(self.approval_visible_at, arrived)
                        return
                self._answer(answer)
            else:
                self._next_question(question)
            return
        front = self._front_picker() if self.slot is None else None
        if front is None and self.slot is None and self.picker is not None and self._picker_arms(event):
            self.composer._drop_pending()
            self._picker_key(event)
            return
        if front is not None:  # the one drawn (`_slot_lines`) has the keys
            if front is self.launch_picker:
                self._launch_picker_key(event)
            elif front is self.picker:
                self._picker_key(event)
            elif front is self.search:
                self._search_key(event)
            elif front is self.rewind_picker:
                self._rewind_picker_key(event)
            else:
                self._model_picker_key(event)
            return
        if self.slot is None and self.colon is not None and self._composer_open():
            self._colon_key(event)
            return
        if self._colon_trigger(event):
            self.colon = Composer(vim=False)
            self.colon_menu_index = 0
            self.escape_armed = None
            return
        if self._block_pending_submit(event):
            return
        if self.slot is None and self.composer.normal and not self.composer.visual and self.composer._prefix in ("g", "r"):
            # The g/r grammar owns its follower after picker/slot/display policy,
            # just like a literal find. Clipboard and Paste keep native intake;
            # Enter and other invalid followers are consumed by Composer.
            if isinstance(event, Paste) or (event.name == CHAR and event.ctrl and not event.alt and event.char == "v"):
                self.composer._drop_pending()
            else:
                if not self._escape(event):
                    self._on_composer(self._edit(self.composer, event), event)
                return
        if self.slot is None and self.composer.visual:
            self.escape_armed = None
            if self._attachment_input(event) or self._escape(event) or self._send_now_key(event):
                return
            self._on_composer(self._edit(self.composer, event), event,
                              steer=isinstance(event, Key) and event.name == ENTER and event.ctrl)
            return
        if self.slot is None and self.list_selected is None and self.tree_selected is None and self._leader_key(event):
            return
        if self.slot is None and (self._agent_list_key(event) or self._kanban_key(event)):
            return
        if self.slot is None and event == Key(CHAR, 'g', alt=True):
            # A shortcut leaves the live editor intact, including its paste tokens and undo history.
            self._antigravity('', keep_draft=True)
            return
        if self.slot is None and (
            self._mode_key(event) or self._effort_key(event) or self._guide_key(event) or self._search_open_key(event)
            or self._sessions_key(event) or self._board_key(event) or self._plan_fold_key(event)
        ):
            return
        if self.slot is None and (self._attachment_input(event) or self._escape(event)):
            return
        if self.slot is None and isinstance(event, Key) and (self._menu_moves(event) or self._menu_enter(event)):
            return
        if self._chart_range_key(event) or (self.slot is None and self._recall_queue(event)):
            return
        # The send-now key, as Claude Code's: while a turn runs, on an empty composer with a prompt queued that can be
        # sent, Ctrl+Enter (or Ctrl+J, where Ctrl+Enter may arrive as Enter) sends the oldest queued prompt into the
        # turn. Anywhere else Ctrl+J adds a line, and Ctrl+Enter with text typed steers that text.
        if self._send_now_key(event):
            return
        # The second Ctrl+C leaves even over text while the info line names it (`_exit_said`): the queue an interrupt
        # gives back lands in the composer between the presses, and clearing it there would leave the TUI open. Any
        # Ctrl+C the composer would take (Shift or Alt too) counts. What the composer holds is not kept on exit; what
        # was sent or queued is in Hermes' history, where Up finds it. With a submit held for its paste the press
        # does not exit (`_exit_said`): it clears the draft as ever, and the held submit still goes.
        if isinstance(event, Key) and event.name == CHAR and event.ctrl and event.char == "c" and (
            self.composer.text and self._exit_said()
        ):
            self.exit_code = 0
            return
        action = self._edit(self.composer, event)
        self._on_composer(action, event, steer=isinstance(event, Key) and event.name == ENTER and event.ctrl)

    def _send_now_key(self, event: Key | Paste) -> bool:
        """Keep empty-draft queued send policy shared by ordinary and visual input."""
        if event in (SEND_NOW_KEY, STEER_FALLBACK_KEY) and not self.composer.text and self._steer_keys_live() and (
            self._queue_head_sends_now()
        ) and self.viewing is None:  # main's queued head never goes from a subagent's session
            if (
                self.queued
                and (self.queued[0].command is None or self.queued[0].command.for_plan_mode)
                and (reason := self._pending_setting_block())
            ):
                self.transcript.add_notice(reason, NOTICE_WARN)
                return True
            self.composer._clear_visual()
            self._send_queued_now()
            return True
        return False

    def _colon_active(self) -> bool:
        """Whether the Vim NORMAL `:` command line currently owns input."""
        return self.colon is not None and self.slot is None and self._composer_open()

    def _colon_trigger(self, event: Key | Paste) -> bool:
        """Whether `event` opens the Vim NORMAL `:` command line without mutating the draft."""
        return (
            self.colon is None
            and self.pager is None
            and self.proofread_review is None
            and self._composer_open()
            and self.composer.normal
            and not self.composer.visual
            and not self.composer.pending
            and isinstance(event, Key)
            and event.name == CHAR
            and not event.ctrl
            and not event.alt
            and event.char == ":"
        )

    def _colon_key(self, event: Key | Paste) -> None:
        """Handle a key or paste while the Vim NORMAL `:` command line is open."""
        colon = self.colon
        if colon is None:
            return
        if isinstance(event, Key):
            if event.name == ESCAPE or (event.name == CHAR and event.ctrl and not event.alt and event.char == "c"):
                self.colon = None
                self.colon_menu_index = 0
                return
            if event.name == TAB and not event.ctrl and not event.alt and not event.shift:
                self._colon_accept_completion()
                return
            step = list_nav_step(event)
            if step != 0 or event.name in (UP, DOWN):
                rows = self._colon_menu_rows()
                if rows:
                    delta = step if step != 0 else (-1 if event.name == UP else 1)
                    self.colon_menu_index = min(max(self.colon_menu_index + delta, 0), len(rows) - 1)
                return
            if event.name == ENTER:
                if (event.alt or event.shift) or self._colon_menu_enter():
                    return
                self._colon_dispatch()
                return
            if event.name == CHAR and event.ctrl and not event.alt and event.char == "j":
                return
        elif isinstance(event, Paste):
            flat = " ".join(event.text.splitlines())
            event = Paste(flat)
        before = colon.text
        colon.handle(event)
        if colon.take_bell() and self.environ.get(BELL_ENV) != BELL_OFF:
            self.terminal.write(BELL)
        if colon.text != before:
            self.colon_menu_index = 0

    def _colon_menu_token(self) -> tuple[int, int, str] | None:
        """`(start, end, typed)` for slash completion in `self.colon`, normalizing at most one leading `/`."""
        if self.colon is None:
            return None
        text = self.colon.text
        stripped = text.lstrip()
        if not stripped or stripped.startswith("//"):
            return None
        lead = len(text) - len(stripped)
        if stripped.startswith("/"):
            return lead + 1, len(text), stripped[1:]
        return lead, len(text), stripped

    def _colon_menu_entries(self) -> list[Completion]:
        """Slash completions for the active `:` command line."""
        token = self._colon_menu_token()
        if token is None:
            return []
        _start, _end, typed = token
        command, space, look = typed.partition(" ")
        if space and command.lower() == "theme":
            return [Completion(f"theme {name}", LAUNCH_SUMMARIES[name]) for name in LAUNCH_PRESETS
                    if name.startswith(look.lower()) and name != look.lower()]
        if space or "/" in command:
            return []
        return completions(command, self.catalog)

    def _colon_menu_rows(self) -> list[tuple[str, str]]:
        return [(f"/{entry.name}", entry.summary) for entry in self._colon_menu_entries()]

    def _colon_menu_enter(self) -> bool:
        """Accept a highlighted completion on Enter when it would change the command name; otherwise dispatch."""
        entries = self._colon_menu_entries()
        token = self._colon_menu_token()
        if not entries or token is None:
            return False
        typed = token[2]
        name = entries[min(self.colon_menu_index, len(entries) - 1)].name
        invocation = parse_slash(f"/{typed}")
        whole = typed.lower() in {entry.name.lower() for entry in entries}
        whole = whole or (invocation is not None and invocation.command is not None)
        if name.lower() == typed.lower() or (whole and self.colon_menu_index == 0):
            return False
        self._colon_accept_completion()
        return True

    def _colon_accept_completion(self) -> None:
        colon = self.colon
        if colon is None:
            return
        entries = self._colon_menu_entries()
        token = self._colon_menu_token()
        if not entries or token is None:
            return
        start, end, _typed = token
        name = entries[min(self.colon_menu_index, len(entries) - 1)].name
        colon.replace(start, end, f"{name} ")
        self.colon_menu_index = 0

    def _colon_dispatch(self) -> None:
        """Normalize, validate, and dispatch the `:` command line without mutating `self.composer`."""
        colon = self.colon
        self.colon = None
        self.colon_menu_index = 0
        if colon is None:
            return
        raw = colon.text.strip()
        if not raw:
            return
        normalized = raw[1:] if raw.startswith("/") else raw
        invocation = parse_slash(f"/{normalized}")
        if invocation is None:
            self.transcript.add_notice(f"Unknown command: :{raw}", NOTICE_WARN)
            return
        if invocation.command is None and invocation.name.lower() not in self.known_slash:
            if not self.catalog and not self.catalog_received:
                message = ("Command catalog still loading…" if self.catalog_request in self.pending
                           else "Command catalog unavailable.")
                self.transcript.add_notice(message, NOTICE_WARN)
            else:
                self.transcript.add_notice(f"Unknown command: /{invocation.name}", NOTICE_WARN)
            return
        self._submit_slash(invocation, echo=f"/{invocation.text}", from_colon=True)

    def _render_colon_line(self, cols: int) -> tuple[Line, int]:
        """Single-line `:` prompt with horizontal scrolling and exact cursor column."""
        colon = self.colon
        if colon is None or cols <= 0:
            return (), 0
        text = colon.text
        caret = min(max(colon.caret, 0), len(text))
        avail = max(cols - 1, 0)
        if avail == 0:
            return (Span(":", self.theme.accent),), 0
        if cell_width(text) < avail:
            shown = text
            col = 1 + cell_width(text[:caret])
        else:
            start = caret
            used = 0
            budget = max(avail - 1, 0)
            while start > 0:
                ch = text[start - 1]
                w = cell_width(ch)
                if used + w > budget:
                    break
                used += w
                start -= 1
            end = start
            total = 0
            while end < len(text):
                w = cell_width(text[end])
                if total + w > avail:
                    break
                total += w
                end += 1
            shown = text[start:end]
            col = 1 + cell_width(text[start:caret])
        line: Line = (Span(":", self.theme.accent), Span(shown, self.theme.text)) if shown else (Span(":", self.theme.accent),)
        return line, min(max(col, 0), max(cols - 1, 0))

    def _proofread_foreground(self) -> bool:
        return (self.pager is None and self._front_picker() is None
                and not self.composer.pending and not self.composer.visual
                and self.list_selected is None and self.tree_selected is None
                and (self.slot is None or (self.slot.method == "clarify" and not self.slot.picking)))

    def _close_proofread(self) -> None:
        self.proofread_review = None
        self.proofread_enter_until = self.clock() + proofread.ARM_SECONDS
        self.dirty = True

    def _proofread_owner(self) -> tuple:
        slot = self.slot
        return (self.sid, id(slot) if slot is not None else None,
                slot.request_id if slot is not None else None,
                slot.question_index if slot is not None else None,
                slot.typing if slot is not None else None, self.slot_opened_at,
                id(self.pager), id(self._front_picker()), self.list_selected, self.tree_selected,
                self._proofread_foreground())

    def _sync_proofread(self) -> None:
        """Invalidate on edit or foreground change, never on cursor motion alone."""
        owner = self._proofread_owner()
        if self.proofread_snapshot is not None and self.proofread_snapshot.matches(self.composer, owner):
            return
        had_display = bool(self.proofread_issues or self.proofread_status)
        self.proofread_snapshot = proofread.Snapshot.capture(self.composer, owner)
        self.proofread_job = None
        self.proofread_issues = ()
        self.proofread_checked = False
        self.proofread_intent = False
        self.proofread_open_waits = False
        self.proofread_status = ""
        self.proofread_due = None
        if (self._proofread_foreground() and not self.composer.masked and self.composer.text
                and self._proofread_auto() is not False
                and isinstance(proofread.prepare(self.composer, owner, self.environ), proofread.Job)):
            path = self.proofread_config
            task = self.proofread_preference_task
            if path is not None and self.proofread_preference_initializable is None and not task.pending:
                task.start(lambda: (*proofread.auto_preference(path), False), self._wake_loop)
            # Keep the debounce anchored to the edit, but never send before a saved opt-out is known.
            self.proofread_due = self.clock() + 0.6
        if had_display:
            self.dirty = True

    def _proofread_auto(self) -> bool | None:
        """None while resolving the preference. Only a confirmed True allows an automatic request."""
        if self.proofread_preference_task.pending or self.proofread_preference_initializable is None:
            return None
        if self.proofread_preference is not None:
            return self.proofread_preference
        return self.environ.get("OMH_PROOFREAD") == "1"

    def _remember_proofread_preference(self) -> None:
        path = self.proofread_config
        if self.proofread_preference_initializable is None:
            self.proofread_preference_requested = True
        elif path is not None and self.proofread_preference_initializable:
            self.proofread_preference_task.start(lambda: proofread.remember_auto_preference(path), self._wake_loop)

    def _take_proofread_preference(self) -> None:
        result = self.proofread_preference_task.take()
        if result is None:
            return
        ok, value = result
        if ok:
            self.proofread_preference, self.proofread_preference_initializable, created = value  # type: ignore[misc]
            if created:
                self.transcript.add_notice(proofread.AUTO_ENABLED_NOTICE.format(path=self.proofread_config))
                self.dirty = True
        else:
            self.proofread_preference_initializable = False
        if self.proofread_preference_requested:
            self.proofread_preference_requested = False
            self._remember_proofread_preference()
        if self._proofread_auto() is False:
            self.proofread_due = None

    def _start_proofread(self) -> None:
        if self.proofread_worker.pending:
            return  # the latest generation waits for the one in flight
        self.proofread_due = None
        job = proofread.prepare(self.composer, self._proofread_owner(), self.environ)
        if isinstance(job, str):
            status = job if self.proofread_intent else ""
            if status != self.proofread_status:
                self.proofread_status = status
                self.dirty = True
            self.proofread_intent = False
            return
        self.proofread_job = job
        self.proofread_worker.start(job, self._wake_loop)
        self._refresh_proofread_dictionary()  # read beside the request, not before it

    def _proofread_spellings(self) -> list[proofread.Issue]:
        return proofread.spellings(self.proofread_issues) if self.proofread_dictionary is not None else []

    def _proofread_at_cursor(self) -> tuple[proofread.Issue | None, proofread.Issue | None]:
        """The correction and the dictionary spelling at the cursor, each chosen from its own list, so a spelling
        with no replacement never hides a correction and a saved one stays reachable to remove."""
        if (not self._proofread_foreground() or self.composer.masked or self.proofread_snapshot is None
                or not self.proofread_snapshot.matches(self.composer, self._proofread_owner())):
            return None, None
        caret = self.composer.caret

        def at(issues: list[proofread.Issue]) -> proofread.Issue | None:
            return (next((issue for issue in issues if issue.start <= caret < issue.end), None)
                    or next((issue for issue in issues if issue.end == caret), None))

        return at(proofread.corrections(self.proofread_issues, self.proofread_words)), at(self._proofread_spellings())

    def _proofread_marks(self) -> tuple[tuple[int, int], ...]:
        self._sync_proofread()
        shown = proofread.corrections(self.proofread_issues, self.proofread_words) + [
            issue for issue in self._proofread_spellings() if issue.word not in self.proofread_words]
        return tuple(sorted({(issue.start, issue.end) for issue in shown}))

    def _open_proofread_issue(self) -> None:
        self.proofread_intent = False
        self.proofread_open_waits = self.proofread_dictionary_task.pending or self.proofread_dictionary_save is not None
        if self.proofread_open_waits:
            return  # opens when the dictionary lands (`_take_proofread_dictionary`)
        correction, spelling = self._proofread_at_cursor()
        issue = correction or spelling
        if issue is None:
            self.proofread_status = "No correction at cursor · Alt+P checks"
        else:
            word = spelling.word if spelling is not None else None
            action = "" if word is None else "remove_word" if word in self.proofread_words else "add_word"
            self.proofread_review = proofread.Review(
                proofread.Snapshot.capture(self.composer, self._proofread_owner()), [issue],
                self.clock() + proofread.ARM_SECONDS, dictionary_action=action, word=word,
            )
        self.dirty = True

    def _refresh_proofread_dictionary(self) -> None:
        """Reread the dictionary on its own thread when the file changed, another window's save included."""
        path = self.proofread_dictionary
        if path is None or self.proofread_dictionary_task.pending:
            return
        known = self.proofread_words_print
        self.proofread_dictionary_kind = "read"
        self.proofread_dictionary_task.start(lambda: proofread.read_dictionary(path, known), self._wake_loop)

    def _take_proofread_dictionary(self) -> None:
        """A finished dictionary read or save, then the save waiting for it, or the review Alt+P asked for."""
        result = self.proofread_dictionary_task.take()
        if result is not None:
            ok, value = result
            if ok and value is not None:
                self.proofread_words, self.proofread_words_print = value  # type: ignore[misc]
            elif not ok:
                self.proofread_words_print = proofread.UNKNOWN  # read again next time; keep what was known
            if self.proofread_dictionary_kind == "save":
                if not ok:
                    self.proofread_status = proofread.DICTIONARY_ERROR
                elif self.proofread_status == proofread.DICTIONARY_ERROR:
                    self.proofread_status = ""
            self.dirty = True
        path = self.proofread_dictionary
        if self.proofread_dictionary_save is not None and path is not None:
            if not self.proofread_dictionary_task.pending:
                word, add = self.proofread_dictionary_save
                self.proofread_dictionary_save = None
                self.proofread_dictionary_kind = "save"
                self.proofread_dictionary_task.start(
                    lambda: proofread.update_dictionary(path, word, add=add), self._wake_loop)
        elif (result is not None and self.proofread_open_waits and self.proofread_checked
              and self.proofread_review is None and not self.proofread_dictionary_task.pending):
            self._open_proofread_issue()

    def _take_proofread(self) -> None:
        self._sync_proofread()
        self._take_proofread_preference()
        self._take_proofread_dictionary()
        review = self.proofread_review
        if review is not None and not review.snapshot.matches(self.composer, self._proofread_owner()):
            self._close_proofread()
            self.dirty = True
        outcome = self.proofread_worker.take()
        if outcome is None:
            if (self.proofread_due is not None and self.clock() >= max(self.proofread_due, self.proofread_retry)
                    and self.proofread_review is None and self._proofread_auto()):
                self._start_proofread()
            return
        valid = self._proofread_foreground() and outcome.job is self.proofread_job and outcome.job.snapshot.matches(
            self.composer, self._proofread_owner(),
        )
        self.proofread_job = None
        if not valid:
            if self.proofread_intent:
                self._start_proofread()
            return
        self.dirty = True
        if outcome.error:
            self.proofread_status = "Local proofreader unavailable · Alt+P retries"
            self.proofread_failures = min(self.proofread_failures + 1, 4)
            self.proofread_retry = self.clock() + min(5 * 2 ** (self.proofread_failures - 1), 30)
            self.proofread_due = self.proofread_retry if self._proofread_auto() is not False else None
            self.proofread_intent = False
            return
        self.proofread_failures = 0
        self.proofread_retry = 0
        self.proofread_status = ""
        self.proofread_checked = True
        self.proofread_issues = tuple(outcome.issues)
        self._refresh_proofread_dictionary()
        if self.proofread_intent:
            self._remember_proofread_preference()
            self._open_proofread_issue()

    def _proofread_key(self, event: Key | Paste | Mouse) -> None:
        review = self.proofread_review
        if review is None:
            return
        if not review.snapshot.matches(self.composer, self._proofread_owner()):
            self._close_proofread()
            return  # the stale overlay still consumes this key; Enter never falls through
        if isinstance(event, Mouse):
            return
        if isinstance(event, Key) and event.name == CHAR and event.ctrl and not event.alt and event.char == "_":
            self._close_proofread()
            self._edit(self.composer, event)  # undo exactly one correction; remaining offsets are invalid
            return
        action = review.handle_key(event, self.clock())
        if action is None:
            return
        kind, value = action
        issue = review.issue
        if kind == "accept":
            self.composer.replace(issue.start, issue.end, value)
        elif kind in ("add_word", "remove_word") and review.word is not None and self.proofread_dictionary is not None:
            self.proofread_dictionary_save = (review.word, kind == "add_word")
            self._take_proofread_dictionary()  # saves on the dictionary's thread; the key never waits on its lock
        self._close_proofread()

    def _edit(self, composer: Composer, event: Key | Paste) -> ComposerAction:
        """`event` to `composer`, the person's own key: an edit reopens the `/` menu at its top; a history recall keeps
        it closed over the recalled text (`menu_closed`) until the next edit."""
        if composer is self.composer and self.suggestion is not None:
            bare = isinstance(event, Key) and not (event.ctrl or event.alt or event.shift or event.reported_shift)
            if bare and event.name == RIGHT and self._fill_suggestion():  # type: ignore[union-attr]
                return NOTHING
            if not (bare and event.name == TAB):  # type: ignore[union-attr]
                self.suggestion = None  # any key but Tab, which fills it (`_accept_completion`), drops it
        before, editing, visual = composer.text, composer.normal, composer.visual
        before_history = composer.history_index
        action = composer.handle(event)
        if composer.take_bell() and self.environ.get(BELL_ENV) != BELL_OFF:
            self.terminal.write(BELL)
        recalled = (
            composer is self.composer
            and composer.history_index != before_history
            and isinstance(event, Key)
            and (
                event.name in (UP, DOWN)
                or (editing and event.name == CHAR and not event.ctrl and not event.alt and event.char in ("j", "k"))
            )
        )
        if recalled or (action.kind == SUBMIT and composer.text):  # a draft given back opens no menu, as one recalled
            self.menu_index = 0
            self.menu_closed = composer.text or None
            self.menu_typed = None
            if composer.text != before:
                self.escape_armed = None
        elif composer.text != before:
            self.menu_index = 0
            self.menu_closed = None
            if composer is self.composer:
                typed = isinstance(event, Key) and (
                    event.name == BACKSPACE or (event.name == CHAR and not event.ctrl and not event.alt)
                )
                self.menu_typed = composer.text if typed else None
            self.escape_armed = None  # an edit takes back what a second Esc would have done
        elif composer.normal != editing:
            self.escape_armed = None  # so does a change of vim mode's editing mode (`i` between two Escs)
        elif visual or composer.visual:
            self.escape_armed = None  # selected motions and consumed followers are editing too
        return action

    def _front_picker(self) -> object | None:
        """The picker (or the history search) that is drawn and has the keys: one order for both, so a key never goes
        to a picker the screen does not show."""
        session = self.picker if self.picker is not None and not self.picker.waiting else None  # one waiting has none
        for picker in (self.launch_picker, session, self.search, self.rewind_picker, self.model_picker):
            if picker is not None:
                return picker
        return None

    def _picker_taken(self, command: str) -> bool:
        """Whether a list `command` asked for came while another picker is open: it then does not open, and says so."""
        if self._front_picker() is None and self.picker is None:  # a session picker waiting for typing is open too
            return False
        self.transcript.add_aside(NoticeBlock(LIST_TAKEN_NOTICE.format(command=command), NOTICE_WARN))
        return True

    def _ask_list(
        self, kind: str, command: str, method: str, params: dict[str, Any], on_result: Callable[[dict[str, Any]], None],
        on_error: Callable[[dict[str, Any]], bool] | None = None, on_expiry: Callable[[float], None] | None = None,
    ) -> bool:
        """Ask Hermes for `/model`'s or `/rewind`'s list (`kind`) for this session, once: while one is on its way,
        asking again with the same params sends nothing, asking with others says it is loading (`command` names it),
        and the slot says `waiting for Hermes…` (`_list_waiting`). A session left keeps its own call: it never holds
        up the list asked for in the session switched to. True while a list with these params is on its way."""
        calls = list(self.pending.values())
        self.list_asked = {key: asked for key, asked in self.list_asked.items() if any(c is asked[1] for c in calls)}
        asked = self.list_asked.get((kind, self.sid))
        if asked is not None:
            if asked[0] != params:
                self.transcript.add_aside(NoticeBlock(LIST_LOADING_NOTICE.format(command=command), NOTICE_WARN))
            return asked[0] == params
        request_id = self._request(method, params, on_result, on_error, on_expiry)
        call = self.pending.get(request_id) if request_id is not None else None
        if call is not None:
            self.list_asked[(kind, self.sid)] = (params, call)
        return call is not None

    def _list_waiting_kind(self) -> str:
        """The kind of the list `_ask_list` made for this session that is still out (`LIST_WAIT_LINES`); "" for none.

        /model's is none of them: its picker opens at once and says it waits itself (`ModelPicker.loading`), and once
        Esc closed it the list it waited for is nobody's.
        """
        return next((kind for kind in ("sessions", "rewind") if self._list_waiting(kind)), "")

    def _list_waiting(self, kind: str = "") -> bool:
        """Whether a list call `_ask_list` made for this session (of `kind`, or of either) is still out."""
        calls = list(self.pending.values())
        return any(
            sid == self.sid and (not kind or asked_kind == kind) and any(call is asked[1] for call in calls)
            for (asked_kind, sid), asked in self.list_asked.items()
        )

    def _keep_draft(self, draft: Composer, replacing: str) -> None:
        """Text that arrived on its own is about to replace `draft`: what the person typed there, unless it is that
        same text, goes to this session's history first, and a notice says what brings it back."""
        typed = draft.expanded()
        if typed.strip() and typed.strip() != replacing.strip():
            draft.record(typed, sent=False)
            self.transcript.add_notice(DRAFT_WITH_IMAGES_KEPT_NOTICE if draft.images else DRAFT_KEPT_NOTICE)

    def _remember(self, text: str) -> None:
        """A line the composer recorded goes to the end of Hermes' history file too (best effort)."""
        if self.history_file is not None:
            append_entry(self.history_file, text)

    def _leader_matches(self, event: Key | Paste, *chars: str) -> bool:
        """Take an unmodified NORMAL follower only while the main composer owns the keys."""
        if not (
            self.slot is None and self._front_picker() is None
            and self.list_selected is None and self.tree_selected is None and self.proofread_review is None
            and self.composer.normal and self.composer.leader
            and isinstance(event, Key) and event.name == CHAR and event.char in chars
            and not (event.ctrl or event.alt or event.shift or event.reported_shift)
        ):
            return False
        self.composer._drop_pending()
        return True

    def _leader_key(self, event: Key | Paste) -> bool:
        """Resolve the pending leader before any global key or editing command can take its follower."""
        if not (self.composer.normal and self.composer.leader):
            return False
        if isinstance(event, Paste):
            self.composer._drop_pending()
            if self._attachment_input(event):
                return True
            self._on_composer(self._edit(self.composer, event), event)
            return True
        if isinstance(event, Key) and event.name == ENTER and not (
            event.ctrl or event.alt or event.shift or event.reported_shift
        ):
            self.composer._drop_pending()
            self.escape_armed = None
            if not self.composer.text and self._steer_keys_live() and self._queue_head_steers() and self.viewing is None:
                if (
                    self.queued
                    and (self.queued[0].command is None or self.queued[0].command.for_plan_mode)
                    and (reason := self._pending_setting_block())
                ):
                    self.transcript.add_notice(reason, NOTICE_WARN)
                else:
                    self._send_queued_now()
            elif (
                self.slot is None and self.tell_draft is None and self.viewing is None and self.composer.text.strip()
                and parse_slash(self.composer.text) is None and not self.composer.text.startswith(SHELL_PREFIX)
                and (reason := self._pending_setting_block())
            ):
                self.transcript.add_notice(reason, NOTICE_WARN)
            else:
                self._on_composer(self._edit(self.composer, event), event, steer=True)
            return True
        if isinstance(event, Key) and event.name == ESCAPE:
            return self._escape(event)
        if (
            self.slot is None and self._front_picker() is None
            and self.list_selected is None and self.tree_selected is None and self.proofread_review is None
            and isinstance(event, Key) and event.name == TAB
            and not (event.ctrl or event.alt or event.shift or event.reported_shift)
        ):
            self.composer._drop_pending()
            self._mode_key(Key(TAB, shift=True))
            return True
        if not isinstance(event, Key) or event.name != CHAR or event.ctrl or event.alt or event.shift or event.reported_shift:
            self._on_composer(self._edit(self.composer, event), event)
            return True
        if self._sessions_key(event) or self._board_key(event) or self._plan_fold_key(event) or self._search_open_key(event):
            return True
        if self._leader_matches(event, "m"):
            self._model("")
        elif self._leader_matches(event, "u"):
            self._rewind("")
        elif self._leader_matches(event, "y"):
            self._copy("")
        elif self._leader_matches(event, "d"):
            self._diff("")
        elif self._leader_matches(event, "t"):
            self._effort_key(Key(CHAR, "t", ctrl=True))
        elif self._leader_matches(event, "c"):
            self.escape_armed = None
            if self.viewing is not None:
                pass  # main's stop key: main's turn stops from the main screen only
            elif self._busy():
                self._stop_turn()
            elif self.composer.text:
                self.composer.record(self.composer.expanded(), sent=False)
                self._set_composer("")
        else:
            # Composer consumes every unmatched Key (modified keys included); Paste keeps its usual behavior.
            self._on_composer(self._edit(self.composer, event), event)
        return True

    def _leader_armed(self) -> bool:
        """Whether Vim NORMAL Space leader currently owns the next keystroke."""
        return (
            self.composer.normal
            and self.composer.leader
            and self.slot is None
            and self.proofread_review is None
            and self._front_picker() is None
            and self.list_selected is None
            and self.tree_selected is None
        )

    def _leader_mode_label(self) -> str:
        """What `Space Tab` (`_cycle_mode`) will do next on main's normal -> accept -> plan -> normal cycle."""
        if self.mode_request_open:
            next_mode = NEXT_MODE.get(self.mode_target or self.mode_asked, MODE_NORMAL)
            return {
                MODE_NORMAL: "normal mode",
                MODE_ACCEPT: "accept (no approvals)",
                MODE_ACCEPT_PLAN: "plan mode",
                MODE_PLAN: "plan mode",
            }.get(next_mode, "normal mode")
        if self.approvals_off_by_hermes:
            return "normal mode" if self.plan_mode else "plan mode"
        if self.approvals_off:
            return "exit accept"
        if self.plan_mode:
            return "normal mode"
        return "accept (no approvals)"

    def _has_copyable_reply(self) -> bool:
        """Whether `/copy` (`Space y`) currently has a completed/visible assistant reply to copy."""
        last = next((block for block in reversed(self.transcript.blocks) if isinstance(block, AssistantBlock)
                     and (block.done or not may_become_interrupt_sentinel(block.text))), None)
        return last is not None and bool(last.text.strip())

    def _leader_followers(self) -> tuple[tuple[str, str], ...]:
        """Applicable Space leader followers in fixed order, matching actual dispatch predicates."""
        items: list[tuple[str, str]] = []
        if self.picker is None:
            items.append(("s", "sessions"))
        items.append(("r", "history"))
        items.append(("m", "model"))
        items.append(("b", "bots"))
        items.append(("w", "watches"))
        if not self._busy() and bool(self.sid):
            items.append(("u", "rewind"))
        if self._has_copyable_reply():
            items.append(("y", "copy"))
        if bool(self.session_cwd):
            items.append(("d", "diff"))
        menu_open = bool(self._menu_rows())
        payload = self.hud.payload if self.hud is not None else None
        if not menu_open and plan_state(payload) == "open" and self.panel_shown and not self.plan_room_collapsed:
            items.append(("p", "expand plan" if self.plan_folded else "fold plan"))
        items.append(("t", "effort"))
        if not menu_open:
            items.append(("Tab", self._leader_mode_label()))
        if self.viewing is None and (self._busy() or bool(self.composer.text)):
            items.append(("c", "interrupt" if self._busy() else "clear"))
        if not self.composer.text.strip():
            if not self.composer.text and self._steer_keys_live() and self._queue_head_steers() and self.viewing is None:
                items.append(("Enter", "steer queued"))
        else:
            seen = self.composer.shown()
            if (
                self.viewing is None
                and not (self.tell_draft is not None and self.agent_steer is None and self.rewind is None)
                and self._busy()
                and bool(seen.strip())
                and parse_slash(seen) is None
                and not seen.startswith(SHELL_PREFIX)
            ):
                if not self.composer.images:
                    enter_label = "steer"
                elif self.sid and self.agent_steer is None and self.rewind is None and self.cut_in is None:
                    enter_label = "send now"
                else:
                    enter_label = "send"
            else:
                enter_label = "send"
            items.append(("Enter", enter_label))
        items.append(("Esc", "cancel"))
        return tuple(items)

    def _leader_inline_forms(self) -> tuple[str, ...]:
        """Space follower hints for the info line at every width, longest first."""
        followers = self._leader_followers()
        head = followers[:-1]
        esc = followers[-1]
        forms: list[str] = [" · ".join(f"{k} {d}" for k, d in followers)]
        for k in range(len(head), 0, -1):
            rem = len(head) - k
            parts = [*(f"{key} {desc}" for key, desc in head[:k]), f"{esc[0]} {esc[1]}"]
            if rem:
                parts.append(f"+{rem} in Vim help")
            forms.append(" · ".join(parts))
        if head:
            first_key, first_desc = head[0]
            forms.append(f"{first_key} {first_desc} · {esc[0]} {esc[1]} · +{len(head) - 1}" if len(head) > 1
                         else f"{first_key} {first_desc} · {esc[0]} {esc[1]}")
            forms.append(f"{esc[0]} {esc[1]} · +{len(head)} in Vim help")
            forms.append(f"{esc[0]} {esc[1]} · +{len(head)}")
        forms.append(f"{esc[0]} {esc[1]}")
        forms.append(f"+{len(followers)} in Vim help")
        return tuple(dict.fromkeys(forms))

    def _search_open_key(self, event: Key | Paste) -> bool:
        """Ctrl+R opens the search over the composer's history in the slot; in vim mode's NORMAL it is the composer's
        redo."""
        leader = self._leader_matches(event, "r", "/")
        if not leader and (not isinstance(event, Key) or event != Key(CHAR, "r", ctrl=True) or self.composer.normal):
            return False
        self.search = HistorySearch(list(self.composer.history), self.composer.text)
        return True

    def _sessions_key(self, event: Key | Paste) -> bool:
        """Ctrl+X opens the all-profile table; leader+s retains the Gateway picker."""
        if isinstance(event, Key) and event == Key(CHAR, "x", ctrl=True):
            self._profile_sessions()
            return True
        if self._leader_matches(event, "s"):
            self._sessions("")
            return True
        return False

    def _plan_fold_key(self, event: Key | Paste) -> bool:
        """Ctrl+P folds the plan to its header or expands it, for the rest of the session (a new plan keeps the
        choice); a key that does nothing is the composer's while no plan shows, and while the plan is its header
        alone for want of rows, where neither folding nor expanding it changes what shows (its header offers no key)."""
        leader = self._leader_matches(event, "p")
        if not leader and (not isinstance(event, Key) or event != Key(CHAR, "p", ctrl=True)):
            return False
        if self._menu_rows():
            return leader
        payload = self.hud.payload if self.hud is not None else None
        if plan_state(payload) != "open" or not self.panel_shown:  # a menu over the plan: nothing to fold where seen
            return leader
        if self.plan_room_collapsed:
            return leader
        self.plan_folded = not self.plan_folded
        self.dirty = True
        return True

    def _board_key(self, event: Key | Paste) -> bool:
        """Ctrl+S opens Places; the existing Space b / Space w links stay deterministic."""
        if self._leader_matches(event, "w"):
            self._watches("")
        elif self._leader_matches(event, "b"):
            self._bots("")
        elif event == Key(CHAR, "s", ctrl=True):
            self._open_places()
        else:
            return False
        return True

    def _search_key(self, event: Key | Paste | Mouse) -> None:
        """A key for the open search: Enter puts the match in the composer, Esc leaves it as it was."""
        search = self.search
        if search is None or isinstance(event, Mouse):
            return
        action = search.handle_key(event)
        if action == SEARCH_ACCEPT:
            match = search.current()
            if match is not None:
                self.composer.recall(match)
            self.menu_index = 0
            self.menu_closed = self.composer.text or None
            self.menu_typed = None
        if action in (SEARCH_ACCEPT, SEARCH_CANCEL):
            self.search = None

    def _sync_draft(self, slot: PromptSlot) -> None:
        """The open question's text field (the composer while a slot is open) to `slot`: as shown, and as Enter in
        the field sends it, pastes whole (`Composer.expanded`)."""
        slot.draft, slot.draft_sent = self.composer.shown(), self.composer.expanded()
        slot.draft_before = self.composer._labelled(self.composer.text[: self.composer.caret])

        def shown_at(at: int) -> int:
            return len(self.composer._labelled(self.composer.text[:at]).replace("\r\n", " "))

        slot.draft_marks = tuple((shown_at(start), shown_at(end)) for start, end in self._proofread_marks())
        span = self.composer.visual_span
        slot.draft_selection = (shown_at(span[0]), shown_at(span[1])) if span else None
        slot.field_insert = self.composer.vim and not self.composer.normal
        slot.field_normal = self.composer.vim and self.composer.normal

    def _next_question(self, question: int) -> None:
        """After a key or a submit the open slot took, from its question number `question`: if it moved on.

        The next question's text field starts empty (what was typed for the
        last one is not its answer), and the question arms as a fresh slot
        does, so a key or an Enter meant for the last one cannot answer it.
        """
        if self.slot is None:
            return
        if self.slot.question_index != question:
            if self.composer.vim:
                self.composer = self._answer_composer(self.slot)  # a new field: INSERT, no undo into the last answer
            else:
                self._set_composer("")
            self.slot_opened_at = self.clock()
        elif self.slot.picking and self.composer.normal:
            self.composer.set_vim(True)  # back on the list: the field reopens in INSERT

    def _slot_arming(self, event: Key | Paste) -> bool:
        """Whether `event` came too early for the open slot (`SLOT_ARM_SECONDS`): it then answers nothing, whatever it is,
        and the delay starts again from it, so the slot arms only after that long with no key.

        Timed from when the key's first byte arrived, not from when it was
        decided: an Esc waits up to `keys.REPORTING_ESCAPE_SECONDS` for a
        report's `[` after the question turned reports off, and an Esc pressed
        for the composer must not answer the question it then meets. A key
        that arrived before the slot opened, or before its current question
        appeared (`_next_question`), is early too. A key the decoder
        did not make carries no arrival and is timed from now. A slot that
        opened while a report could still arrive waits
        `REPORTING_SLOT_ARM_SECONDS` instead.
        """
        if self.slot is None:
            return False
        arrived_at = event.arrived_at if isinstance(event, Key) else None
        arrived = self.clock() if arrived_at is None else arrived_at
        if arrived - self.slot_opened_at >= self.slot_arm_seconds:
            return False
        # Early: the slot arms only after a quiet gap, so a person still typing when it opened answers nothing. What
        # they typed, and their edits to it (`_early_edit`), go on into the composer they were typing in, never into
        # the answer; any other key does nothing. Under the reporting delay nothing is typed: a late report's tail
        # can decode as keys (`[`, `<`, digits, `M`).
        self.slot_opened_at = max(self.slot_opened_at, arrived)  # timed from the last early key from here on
        if self.slot_arm_seconds > SLOT_ARM_SECONDS:
            return True
        composer = self.slot_draft if self.slot_draft is not None else self.composer  # the one on screen as it opened
        if isinstance(event, Paste):
            if not self._attachment_input(event):  # a drop-shaped paste is a drop, as on the composer
                self._edit(composer, event)
        elif _early_edit(event) and not composer.normal:
            self._edit(composer, event)
        return True

    def _on_composer(self, action: ComposerAction, event: Key | Paste, steer: bool = False) -> None:
        """Act on what the composer made of `event`; `steer` says the key was Ctrl+Enter. A submit's image tokens go
        with it, to the prompt it sends."""
        if action.kind == SUBMIT:
            # Enter steers a running turn with typed text, as Claude Code's does: the text shows as a sent prompt
            # above the working row at once, never as a queued `⧗` row. What a steer cannot carry (a slash command,
            # a `!` line, images) still queues for the turn's end (`_steer_or_submit`).
            # Plan mode keeps Enter's queue: a plan request must not land in a turn that can edit. So does a queue
            # already holding lines: what is sent goes behind them, in the order it was sent. And so does a prompt
            # sent before Hermes has started the turn (`message.start`): there is no turn yet to steer.
            now = steer  # the send-now key itself (Ctrl+Enter): a prompt with images cuts in (`_steer_or_submit`)
            steer = steer or (
                self.transcript.running and self._steer_keys_live() and not self.plan_mode and not self.queued
                and bool(action.text.strip())
            )
            images = tuple(image for _label, image in action.images if isinstance(image, Attachment))
            if self.slot is None and action.text.strip() and not action.shown.startswith("/"):
                self._screen_transcript().freeze_chart()
            dest = self._submit_dest() if self.slot is None else DEST_MAIN  # decided once, here; a hold keeps it
            if dest != DEST_MAIN:  # the subagent on screen or the one `s` picked: never main, under the view's policy
                self._submit_to_child(dest, action, images, steer, now)
                return
            if self.slot is None and self.tell_draft is None and self._hold_submit(action, images, steer, now):
                return  # it goes once the pastes it was typed with are answered, with their images
            if self.slot is not None:
                question = self.slot.question_index
                answer = self.slot.submit_text(action.text)
                if answer is not None:
                    self._answer(answer)
                else:
                    self._next_question(question)
            elif self.tell_draft is not None and self.agent_steer is None and self.rewind is None:
                self._tell(action.text, action.shown, action.chips, images)
            elif steer:
                self._steer_or_submit(action.text, action.shown, action.chips, images, now=now)
            elif not action.text and self._background_live() and self.bg_done is not None and self.agent_steer is None \
                    and self.rewind is None:
                self._report_background()
            else:
                self._submit(action.text, action.shown, action.chips, images=images)
        elif action.kind == INTERRUPT:
            self._interrupt_or_exit()
        elif action.kind == EXIT:
            self.exit_code = 0
        elif action.kind == COMPLETE and self.slot is None:
            self._accept_completion()

    def _display_key(self, event: Key | Paste) -> bool:
        """Ctrl+O (the details view), Ctrl+L (redraw) and Ctrl+Z (suspend) work whatever has the keys; True when it
        was one.

        Ctrl+O while Hermes asks something pages that question whole instead
        and answers nothing (`_question_view`).
        """
        if not isinstance(event, Key) or event.name != CHAR or not event.ctrl or event.alt or event.char not in ("o", "l", "z"):
            return False
        if self.composer.pending:
            self.composer._drop_pending()  # it works over an armed Vim leader or a half-typed command, which it drops
        if event.char == "o":
            if self.colon is not None:
                self.colon = None
                self.colon_menu_index = 0
            if (dock := self._chart_dock()) is not None:
                self._show_pager(ChartPager(dock[0]))
            elif self.slot is None:
                self._details_view()
            else:
                self._question_view()
        elif event.char == "l":
            self._redraw("")
        else:
            self._suspend()
        return True

    def _suspend(self) -> None:
        """Ctrl+Z: the live region is erased and the job stopped (`Terminal.suspend`); once the shell continues it,
        the region is drawn anew under whatever the shell printed meanwhile. Nothing happens without SIGTSTP.

        Scrollback is left as it is (no full redraw), so what the person did in
        the shell stays readable above the session's rows. The terminal's own
        background is back while the job is stopped (`_restore_ground`), and the
        first frame after sets the wallpaper's again. The shell's window
        title is back while the job is stopped (popped, and pushed again by the
        next frame). Continued, the TUI asks the terminal for the cursor row
        (`adopt_cursor_row`), so the region knows its place from its first
        frame; keys typed while that query waited are read after
        the keys that came in the same read as the Ctrl+Z (`held_input`).
        """
        if getattr(signal, "SIGTSTP", None) is None:
            return
        if self.watch_actions is not None:
            self.watch_actions.disarm()
        self._set_mouse(False)
        self.selection.forget()  # its rows are painted as they were flushed (`LiveRegion.clear`); the next region has none
        # The session's rows on the screen go back on the terminal's own background (and on a standard terminal follow
        # OSC 11 again): the region made at the resume has none of them to paint on a new ground.
        self.region.set_ground(None)
        self.region.clear(self.size[1])
        self._restore_ground()  # the shell's own background while stopped; the first frame after sets it again
        self._restore_cursor_shape()  # likewise the shell's own cursor
        self._write_progress(False)  # the shell's tab is not left working while the TUI is stopped
        self._clear_program_status()  # nor listed as an agent; the next turn reports again
        if self.title_pushed:
            self.terminal.write(TITLE_POP)
            self.title_pushed, self.shown_title, self.title_words = False, None, ""
        self.terminal.suspend()
        self._take_size()
        typed, row = self.terminal.query_cursor_row()
        self.region = self._new_region()
        self.adopt_cursor_row(row)
        self.dirty = True
        if typed:
            self.input_at = self.clock()
            self.held_input.extend(self.decoder.feed(typed))

    def _attachment_input(self, event: Key | Paste) -> bool:
        """Ctrl+V, an empty paste, and a one-line paste shaped like a path (a drop); True when handled.

        A terminal with no text to paste may send an empty paste when the clipboard holds an image (Cmd+V), so
        that asks Hermes for the image.

        Only a paste Hermes could take for a drop (`could_be_drop`) waits on
        its answer. Any other paste is typed at once, in order with the keys
        around it: Termius sends every syllable a Korean (or other) input
        method commits as its own bracketed paste, and the space typed after
        one must not land before it.
        """
        if isinstance(event, Paste):
            if not event.text:
                if self.slot is not None:
                    return True
                self.composer._clear_visual()
                self.composer._invalidate_reselection()
                self._paste("")
                return True
            if "\n" in event.text or not could_be_drop(event.text) or not self.sid:
                return False
            sid, text = self.sid, event.text
            self._intake(  # an image drop stages: as `/image` waits, so does this
                "input.detect_drop",
                {"session_id": sid, "text": unescaped_drop(text)},
                lambda result: self._on_drop(sid, text, result),
                lambda error: self._on_drop_refused(text),
            )
            return True
        if event.name == CHAR and event.ctrl and not event.alt and event.char == "v":
            self.composer._clear_visual()
            self.composer._invalidate_reselection()
            self._paste("", text_too=True)
            return True
        return False

    def _escape(self, event: Key | Paste) -> bool:
        """Esc: closes the `/` or the `@` menu, cancels a picked agent steer (what was typed stays, a draft like any other),
        cancels a rewind, interrupts a running turn, as Claude Code's Esc does, with a draft in the composer too, which
        stays as it is.

        Otherwise it arms a second press within `DOUBLE_ESCAPE_SECONDS`: with
        text between turns, the second clears it into this session's history (a
        draft is no line sent, so it stays out of Hermes' history file); on an
        empty composer between turns, the second opens the rewind picker.

        In vim mode Esc in INSERT goes to NORMAL and closes the `/` or the
        `@` menu (neither opens in NORMAL), and in NORMAL it first drops a
        half-typed command (`d`, `3`, `g`); either way it takes back what a
        second Esc would have done. Only then does it do any of the above, so a
        second Esc arms what a first does without vim mode, except that on an
        empty composer during a turn it too only arms: the interrupt is the
        second press, as Esc is easily pressed twice to leave INSERT. With text
        during a turn, vim mode's Esc Esc clears it, as between turns.
        """
        if not isinstance(event, Key) or event.name != ESCAPE:
            return False
        if self.viewing is None and self.persistent is not None and (
            self.persistent.state in ("waiting", "armed") or (self.persistent.state == "active" and not self._busy())
        ):
            self._hold_persistent("Esc pressed")
            return True
        if self.composer.vim and (not self.composer.normal or self.composer.pending or self.composer.visual):
            self.composer.handle(event)
            self.path_items = []
            self.escape_armed = None
            if self.auto_continue is not None:  # one Esc cancels the wait in INSERT too
                self._hold_auto_continue(AUTO_CONTINUE_ESCAPED)
            return True
        if self.path_items:
            self.path_items = []
            return True
        if self._menu_entries():
            self.menu_closed = self.composer.text
            return True
        if self._live_suggestion():
            self.suggestion = None  # dismissed: Esc does nothing else this press
            return True
        if self._chart_dock() is not None:
            self._screen_transcript().freeze_chart()
            if not self._busy():  # during a turn the same press still does what it does with no chart docked
                self.escape_armed = None
                return True
        if self.viewing is not None or self.view_opening is not None:
            self._leave_view()  # back to main; stopping main's turn is Esc's on the main screen only
            return True
        if self.auto_continue is not None:
            self._hold_auto_continue(AUTO_CONTINUE_ESCAPED)
            return True
        if self.agent_steer is not None:
            self.agent_steer = None
            return True
        if self.rewind is not None:
            self.rewind = None
            self._set_composer("")
            return True
        if self.tell_draft is not None:
            self._leave_tell()  # the deny went as the row was picked; nothing more is sent
            return True
        if not self.composer.text and self._give_back_held(self._screen_owner()):
            return True  # what was held for its paste comes back, unsent
        if self._busy() and not self.composer.vim:  # the draft stays: Enter queues it, so Esc is the one-key stop
            self._stop_turn()
            return True
        if not self.composer.text and self._busy():
            kind = ESCAPE_INTERRUPT
        else:
            kind = ESCAPE_CLEAR if self.composer.text else ESCAPE_REWIND
        armed, now = self.escape_armed, self.clock()
        if armed is None or armed[0] != kind or now - armed[1] > DOUBLE_ESCAPE_SECONDS:
            self.escape_armed = (kind, now)
            return True
        self.escape_armed = None
        if kind == ESCAPE_CLEAR:
            self.composer.record(self.composer.expanded(), sent=False)  # a chip's text, not its label
            self._set_composer("")
        elif kind == ESCAPE_INTERRUPT:
            self._stop_turn()
        else:
            self._rewind("")
        return True

    def _exit_said(self) -> bool:
        """Whether a Ctrl+C exits now, which is when the info line says `EXIT_HINT`: an exit armed inside its window,
        no submit held for its paste (Ctrl+C gives that back, or clears the draft, first), and no question, picker,
        agent list or tree open. A steer, rewind or tell names its own keys first, unless the press that armed
        the exit interrupted a turn: then the second press leaves from there too."""
        return (
            self.exit_armed_at is not None and self.clock() - self.exit_armed_at <= EXIT_CONFIRM_SECONDS
            and not self._screen_held() and self.slot is None and not self._picker_keys()
            and self.list_selected is None and self.tree_selected is None
            and (self.exit_armed_by_interrupt or (
                self.roster.agents.get(self.agent_steer or "") is None and self.rewind is None
                and self.tell_draft is None
            ))
        )

    def _expire_exit(self) -> None:
        """Forget a first Ctrl+C once the second can no longer exit, so the info line stops naming it."""
        if self.exit_armed_at is not None and self.clock() - self.exit_armed_at > EXIT_CONFIRM_SECONDS:
            self.exit_armed_at = None
            self.dirty = True

    def _expire_escape(self) -> None:
        """Forget a first Esc once the second can no longer come, so the info line stops naming it."""
        if self.escape_armed is not None and self.clock() - self.escape_armed[1] > DOUBLE_ESCAPE_SECONDS:
            self.escape_armed = None
            self.dirty = True

    # ── rewind ──

    def _rewind(self, arg: str, *, from_colon: bool = False) -> None:
        """`/rewind` (and Esc Esc): between turns, list this session's prompts to go back to.

        It has no echo, so what it says during a turn waits under what runs rather than close it.
        """
        if self._busy():
            self.transcript.add_aside(NoticeBlock(REWIND_BUSY_NOTICE, NOTICE_WARN))
        elif not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
        else:
            sid = self.sid
            session_gen = self._session_generation
            self._ask_list(
                "rewind", "/rewind", "session.history", {"session_id": sid},
                lambda result: self._open_rewind_picker(sid, result, session_gen=session_gen, from_colon=from_colon),
            )

    def _open_rewind_picker(
        self, sid: str, result: dict[str, Any], *, session_gen: int | None = None, from_colon: bool = False,
    ) -> None:
        """The list came: it opens unless the session was left, a turn started meanwhile, or a picker is open."""
        if sid != self.sid or (session_gen is not None and session_gen != self._session_generation) or self.rewind_picker is not None:
            return
        if self._busy():
            self.transcript.add_aside(NoticeBlock(REWIND_BUSY_NOTICE, NOTICE_WARN))
            return
        if self._picker_taken("/rewind"):
            return
        raw = result.get("messages")
        messages = [message for message in raw if isinstance(message, dict)] if isinstance(raw, list) else []
        rows = rewind_rows({"messages": messages})  # indexed over the very list a cut slices
        if not rows:
            self.transcript.add_notice(REWIND_NONE_NOTICE)
            return
        self.rewind_messages = messages
        self._rewind_picker_from_colon = from_colon
        self.rewind_picker = RewindPicker(rows)
        self._settle_list()

    def _rewind_picker_key(self, event: Key | Paste | Mouse) -> None:
        """A key for the open rewind picker: the prompt picked comes back into the composer, to edit and send."""
        picker = self.rewind_picker
        if picker is None or isinstance(event, Mouse):
            return
        action = picker.handle_key(event)
        if action is None:
            return
        from_colon = self._rewind_picker_from_colon
        self._rewind_picker_from_colon = False
        self.rewind_picker = None
        if action.kind == REWIND_PICK and action.row is not None:
            row = action.row
            if from_colon and self._live_draft_nonempty():
                def apply_rewind(draft: Composer, _approved: tuple[str, int, object]) -> None:
                    before = tuple(self.rewind_messages[: row.index]) if row.index <= len(self.rewind_messages) else ()
                    self.rewind = Rewind(row.row_id, row.ordinal, before)
                    self._keep_draft(draft, row.text)
                    draft.replace(0, len(draft.text), row.text)

                self._confirm_draft_effect(
                    "Replace the current draft with the selected prompt for rewind?",
                    "Replace draft",
                    apply_rewind,
                )
                return
            before = tuple(self.rewind_messages[: row.index]) if row.index <= len(self.rewind_messages) else ()
            self.rewind = Rewind(row.row_id, row.ordinal, before)
            self._keep_draft(self.composer, row.text)
            self._set_composer(row.text)

    # ── Claude Code's commands: /todos, /model, /export ──

    def _todos(self, arg: str) -> None:
        """The whole plan the panel shows a window of, under the echo."""
        text = plan_text(self.hud.payload if self.hud is not None else None)
        if text:
            self._show_output("/todos", text, whole=True)
        else:
            self.transcript.add_notice(TODOS_NONE_NOTICE)

    def _model(
        self, arg: str, *, from_colon: bool = False, approved_draft: tuple[str, int, object] | None = None,
    ) -> None:
        """`/model <name> [--provider <slug>]` switches this session as Hermes' own TUI does (`config.set model`).

        Bare, or with `--refresh` alone, it opens a picker of what Hermes
        offers this session, at once even during a turn (Claude Code's `/model` does; a pick then is Hermes' deferred
        switch, `MODEL_DEFERRED_NOTICE`), asked again of the providers for
        `--refresh`. Any other flag (`--global`, `--once`) is Hermes' own
        `/model` as typed, which a shared gateway refuses (`_on_slash_refused`); typed during a turn it waits for the
        turn's end (`slash.model_runs_during_turn`).
        """
        refresh = arg.strip() == MODEL_REFRESH_ARG
        value = typed_switch_value(arg) if arg and not refresh else ""
        if value:
            self._switch_model(value)
        elif arg and not refresh:
            self._route_slash(
                SlashInvocation("model", arg, None, from_colon=from_colon, approved_draft=approved_draft), 0,
            )
        elif not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
        else:
            sid = self.sid
            params: dict[str, Any] = {"session_id": sid, "include_unconfigured": True}
            if refresh:
                params["refresh"] = True
            typed = f"/model {MODEL_REFRESH_ARG}" if refresh else "/model"
            asked = self._ask_list(
                "model", typed, "model.options", params, lambda result: self._model_list_came(sid, result),
                lambda error: self._model_list_failed(sid, error, params, typed), self._model_list_unanswered,
            )
            if asked and self.model_picker is None and self._front_picker() is None:
                # Open at once, loading: what is typed while the list is out is its filter, not a prompt.
                self.model_picker = ModelPicker([], current=self.model, loading=True)

    def _switch_model(self, value: str, confirmed: bool = False) -> None:
        """Switch this session to `value` (`gateway_contract.model_switch_value`); the answer says what Hermes did.

        `confirmed`: the person picked "switch anyway" for the guarded target Hermes asked about.
        """
        if not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
            return
        sid = self.sid
        gen = self._session_generation
        self._model_switch_seq += 1
        seq = self._model_switch_seq
        params = model_switch_params(value, sid, confirmed)
        echo = self.transcript.command
        target_model = (contract.model_switch_parts(value) or (value, ""))[0]
        line = MODEL_SWITCHING_LINE.format(model=target_model)

        def settled() -> None:
            self.transcript.drop_output(echo, line)

        def refused(error: dict[str, Any]) -> bool:
            settled()
            if sid != self.sid or gen != self._session_generation or seq != self._model_switch_seq:
                return True
            self.model_asked = ""
            if self.queued:
                self.queue_held = True
                self.transcript.add_notice(QUEUE_HELD_SETTING_NOTICE, NOTICE_WARN)
            if self.shared_gateway and refusal_reason(error) == "unknown_execution":
                self.transcript.add_notice("A lost turn is blocking the model switch. Run /queue first.", NOTICE_WARN)
                return True
            return False

        def unanswered(seconds: float) -> None:
            settled()
            is_current = sid == self.sid and gen == self._session_generation and seq == self._model_switch_seq
            if is_current:
                self.model_asked = ""
            with self._for_command(echo):
                self.transcript.add_notice(CALL_EXPIRED_NOTICE.format(method="config.set", seconds=seconds), NOTICE_WARN)
            if is_current and self.queued:
                self.queue_held = True
                self.transcript.add_notice(QUEUE_HELD_SETTING_NOTICE, NOTICE_WARN)

        # An info said before this switch went out names the route being left, not the one Hermes confirms for it.
        since = self.info_routes_dropped + len(self.info_routes)
        self.model_asked = target_model

        def on_result(result: dict[str, Any]) -> None:
            settled()
            self._on_model_switched(sid, value, confirmed, result, since, gen=gen, seq=seq)

        sent = self._request("config.set", params, on_result, refused, unanswered)
        if sent is None:
            if seq == self._model_switch_seq and self.model_asked == target_model:
                self.model_asked = ""
        elif echo is not None and not echo.done:
            self.transcript.add_notice(line)  # under the echo until the answer takes its place

    def _on_model_switched(
        self, sid: str, value: str, confirmed: bool, result: dict[str, Any], since: int = -1,
        *, gen: int | None = None, seq: int | None = None,
    ) -> None:
        """A `config.set model` answer: switched (for this session, or as Hermes' default too), switched at the next
        turn, or not until the person confirms."""
        if sid != self.sid or (gen is not None and gen != self._session_generation):
            return  # the person left that session
        if seq is not None and seq != self._model_switch_seq:
            # A newer switch superseded this one in the same session: leave current model/queue state alone,
            # but still record a completed switch route in recent models so rapid back-to-back switches keep it.
            if not result.get("confirm_required") and not result.get("deferred"):
                model = as_text(result.get("value")).strip()
                if model:
                    self._remember_model(
                        model, as_text(result.get("provider")).strip(), value, since, update_current=False,
                    )
            return
        self.model_asked = ""
        if result.get("confirm_required"):
            if confirmed:  # a turn or another switch landed between the ask and the yes
                self.transcript.add_notice(MODEL_CONFIRM_STALE_NOTICE, NOTICE_WARN)
                if self.queued:
                    self.queue_held = True
                    self.transcript.add_notice(QUEUE_HELD_SETTING_NOTICE, NOTICE_WARN)
            elif sid == self.sid:
                model = (contract.model_switch_parts(value) or (value, ""))[0]
                current = self.model or "its model"
                self._confirm_model(
                    result, "", model, current, lambda: self._switch_model(value, confirmed=True),
                    lambda: self.transcript.add_notice(MODEL_KEPT_NOTICE.format(current=current)),
                    manage_queue=True,
                )
            return
        if sid != self.sid:
            return  # the person left that session: what it runs now is no news in this one
        model = as_text(result.get("value")).strip()
        if not model:
            self.transcript.add_notice(MODEL_UNNAMED_NOTICE, NOTICE_WARN)
            if self.queued:
                self.queue_held = True
                self.transcript.add_notice(QUEUE_HELD_SETTING_NOTICE, NOTICE_WARN)
            return
        if result.get("deferred"):
            self.model_deferred = (model, self.turns_ended)
            self.transcript.add_notice(MODEL_DEFERRED_NOTICE.format(model=model))
            if not self._pending_setting_block():
                self._drain_unless_busy()
            return
        self.model = model
        self.model_deferred = None
        self.dirty = True
        self._remember_model(model, as_text(result.get("provider")).strip(), value, since)
        global_scope = result.get("scope") == MODEL_GLOBAL_SCOPE
        self.transcript.add_notice((MODEL_SWITCHED_GLOBAL_NOTICE if global_scope else MODEL_SWITCHED_NOTICE).format(model=model))
        warning = as_text(result.get("warning")).strip()
        if warning:
            self.transcript.add_notice(warning, NOTICE_WARN)
        if not self._pending_setting_block():
            self._drain_unless_busy()

    def _remember_model(
        self, model: str, provider: str, value: str, since: int = -1, *, update_current: bool = True,
    ) -> None:
        """A switch Hermes made to `model`, the model its answer named (an alias sent resolves to it), goes to the front
        of the OMH home's recent list (`model_picker.record_recent`), which bare /model shows first.

        The provider is Hermes' too: its answer's (the attach adapter passes the shared owner's), else the one the
        `session.info` said after this switch went out (`since`, a count of infos) named with that model (the stdio
        entry's), else the one `value` sent, which Hermes switched on. A switch none of them names a provider for, or
        a launch without an OMH home, records nothing.
        """
        home = self._omh_home()
        if not provider and since >= 0:
            heard = self.info_routes[max(since - self.info_routes_dropped, 0):]
            provider = next((said for named, said in reversed(heard) if named == model), "")
        provider = provider or (contract.model_switch_parts(value) or ("", ""))[1]
        if provider and update_current:
            self.model_provider = provider
        if home is not None and provider:
            record_recent(home, model, provider)

    def _confirm_model(
        self, result: Mapping[str, Any], intro: str, model: str, current: str,
        switch: Callable[[], None], keep: Callable[[], None],
        *, manage_queue: bool = False,
    ) -> None:
        """Ask in the slot whether to switch to the guarded `model` Hermes named, in Hermes' words; keep is first."""
        message = as_text(result.get("confirm_message")).strip() or "Hermes guards this model."
        keep_choice, switch_choice = MODEL_KEEP_CHOICE.format(current=current), MODEL_SWITCH_CHOICE.format(model=model)
        req_id: list[str] = []
        expected_sid = self.sid
        expected_gen = self._session_generation
        expected_seq = self._model_switch_seq

        def decided(choice: str) -> None:
            if req_id and self.model_confirm_id == req_id[0]:
                self.model_confirm_id = ""
            if (
                self.sid != expected_sid
                or self._session_generation != expected_gen
                or (manage_queue and self._model_switch_seq != expected_seq)
            ):
                return
            if choice == switch_choice:
                switch()
                if manage_queue and not self._pending_setting_block():
                    self._drain_unless_busy()
            else:
                keep()
                if manage_queue and self.queued and self.queue_command_calls is None:
                    self.queue_held = True
                    self.transcript.add_notice(QUEUE_HELD_SETTING_NOTICE, NOTICE_WARN)

        question = MODEL_CONFIRM_QUESTION.format(intro=intro, message=message, model=model)
        created = self._ask_locally(question, (keep_choice, switch_choice), decided)
        req_id.append(created)
        self.model_confirm_id = created

    def _ask_locally(self, question: str, choices: tuple[str, ...], decided: Callable[[str], None]) -> str:
        """Ask the person a question of the TUI's own in the prompt slot, with only `choices` to answer it; its
        request id.

        It opens, waits behind an open question and arms like any question
        Hermes asks; `decided` gets the choice picked, or "" for Esc (and for
        a session the person leaves, which declines what is open).
        """
        self.local_serial += 1
        request_id = f"{LOCAL_QUESTION_PREFIX}{self.local_serial}"

        def answered(frame: dict[str, Any]) -> None:
            result = frame.get("result")
            answers = result.get("answers") if isinstance(result, dict) else None
            decided(as_text(answers.get(MODEL_CONFIRM_QID)) if isinstance(answers, dict) else "")

        self.local_questions[request_id] = answered
        params = {"questions": [
            {"qid": MODEL_CONFIRM_QID, "question": question, "choices": list(choices), CLOSED_CHOICES: True},
        ]}
        self._on_server_request(ServerRequest(request_id, "clarify", params))
        return request_id

    def _live_draft_nonempty(self, draft: Composer | None = None) -> bool:
        target = self._draft() if draft is None else draft
        return bool(target.text or target.pastes or target.images)

    def _draft_version(self, draft: Composer | None = None) -> tuple[int, str, tuple[tuple[str, str], ...], tuple[str, ...]]:
        target = self._draft() if draft is None else draft
        return (
            target.__dict__.get("_generation", 0),
            target.text,
            tuple(sorted(target.pastes.items())),
            tuple(sorted(target.images.keys())),
        )

    def _confirm_draft_effect(
        self,
        question: str,
        proceed_choice: str,
        proceed: Callable[[Composer, tuple[str, int, object]], None],
        *,
        on_cancel: Callable[[], None] | None = None,
        draft: Composer | None = None,
    ) -> None:
        """Gate a colon-origin or draft-replacing effect behind `_ask_locally`, revalidating session and draft."""
        expected_sid = self.sid
        expected_gen = self._session_generation
        expected_draft = self._draft() if draft is None else draft
        expected_ver = self._draft_version(expected_draft)
        approved = (expected_sid, expected_gen, expected_ver)

        def decided(choice: str) -> None:
            if choice != proceed_choice:
                if on_cancel is not None:
                    on_cancel()
                return
            if (
                self.sid != expected_sid
                or self._session_generation != expected_gen
                or self._draft() is not expected_draft
                or self._draft_version(expected_draft) != expected_ver
            ):
                self.transcript.add_notice(DRAFT_CONFIRM_CHANGED_NOTICE, NOTICE_WARN)
                if on_cancel is not None:
                    on_cancel()
                return
            proceed(expected_draft, approved)

        self._ask_locally(question, ("Keep draft", proceed_choice), decided)

    # ── Hermes' configured default model ──

    def _read_default(self) -> None:
        """At the launch: the config file's mtime, and Hermes' configured default model, which a move is measured from.

        Hermes sends no event when its config changes, so the mtime
        (`config.get mtime`, which Hermes' own TUI polls) says when to read the
        default again (`_check_default`): a `model.options` that names no
        session, whose `model` and `provider` are then the profile's default.
        Both go at once, so the launch's calls do not wait on each other.
        """
        self.default_asked = True
        self._request("config.get", {"key": "mtime"}, self._seed_mtime, lambda _error: True)
        self._ask_default()

    def _ask_default(self) -> None:
        self._request("model.options", {}, self._take_default, self._default_unread, on_expiry=self._default_unread)

    def _seed_mtime(self, result: dict[str, Any]) -> None:
        self.config_mtime = config_mtime(result)

    def _default_unread(self, _error: object = None) -> bool:
        """A read refused or unanswered: the default stays as last read, and the next turn's end asks again."""
        self.default_asked = False
        self._default_settled()
        return True

    def _default_settled(self) -> None:
        """Nothing is out for the default any more: the prompt held for it (`_start_turn`) goes now.

        Only into the session it was typed in: once another is open, it goes back to the draft instead.
        """
        start, self.starting = self.starting, None
        images, self.starting_images = self.starting_images, ()
        from_colon, self.starting_from_colon = self.starting_from_colon, False
        if start is None:
            return
        text, send, sid = start
        if sid != self.sid:
            if not from_colon:
                self._give_back(text, images)
        elif self.pending_queue.paused:
            if not from_colon:
                self._give_back_prompt(text, images)
            self._notice_paused_queue()
        else:
            send()

    def _start_turn(
        self, text: str, start: Callable[[], None], line: QueuedLine | None = None, images: Sequence[Attachment] = (),
        *, from_colon: bool = False,
    ) -> None:
        """Start a turn with `start` once Hermes' default model is checked, so the turn runs on the default it has.

        A config edited while no turn ran (another terminal, an editor, a bot)
        would otherwise reach only the turn after this one. The check is the
        turn's end's (`_check_default`): the mtime, then the default and the
        switch only when the mtime moved. A guarded default's question holds
        the prompt until the person answers it, and the prompt then goes on
        the model they chose. Prompts sent meanwhile queue behind it
        (`_send_prompt`). Until the launch's read has answered there is nothing
        to measure a move from, so the first prompt never waits on it. The
        `images` it goes with come back with it if it never goes.

        A prompt already held there is never replaced: one asked to start
        meanwhile goes back to the head of the queue (`line`, the queue's
        line it came from, its images with it) or, with none, to the draft,
        its images tokens again.
        """
        colon = from_colon or (line is not None and line.from_colon)
        if self.pending_queue.paused:
            if not colon:
                self._give_back_prompt(text, images)
            self._notice_paused_queue()
            return
        if self.starting is not None:
            if line is not None:
                self.queued.appendleft(line)
            elif colon:
                self.queued.appendleft(QueuedLine(text, images=tuple(images), from_colon=True))
            else:
                self._give_back(text, images)
            return
        if self.default_route is None:
            start()
            return
        self.starting = (text, start, self.sid)
        self.starting_images = tuple(images)
        self.starting_from_colon = colon
        if not self.default_asked:  # one that is out settles into this start
            self._check_default()

    def _take_default(self, result: dict[str, Any]) -> None:
        """The default as Hermes has it now; one that moved since the last read is switched to (`_switch_to_default`).

        The first read is only where later ones are measured from: a
        session that runs another model than the default (one picked with
        /model, or a resumed one) is left on it until the default itself moves.
        """
        self.default_asked = False
        route = (as_text(result.get("model")).strip(), as_text(result.get("provider")).strip())
        before, self.default_route = self.default_route, route
        if before is not None and route != before and route[0]:
            self.default_due = route
            self._switch_to_default()
        if not self.default_asked:
            self._default_settled()

    def _check_default(self) -> None:
        """At a turn's end, whether Hermes' default model moved during it, or the switch to it a turn held back.

        Off when the launch's read did not come back: there is nothing to
        measure a move from. A config file whose mtime did not move (or a
        Hermes that gives none) is not read again.
        """
        if self.default_asked:
            return
        if self.default_route is None:
            self._default_settled()
            return
        if self.default_due is not None:
            self._switch_to_default()
            if not self.default_asked:
                self._default_settled()
            return
        self.default_asked = True
        self._request(
            "config.get", {"key": "mtime"}, self._take_mtime, self._default_unread, on_expiry=self._default_unread
        )

    def _take_mtime(self, result: dict[str, Any]) -> None:
        mtime = config_mtime(result)
        if mtime == self.config_mtime:
            self.default_asked = False
            self._default_settled()
            return
        self.config_mtime = mtime
        self._ask_default()

    def _switch_to_default(self) -> None:
        """Switch the session to the default that moved, the way a /model pick does; never while a turn runs.

        A turn that runs keeps the switch due for its end. A session already
        on that model (a `/model --global` moved both) is left as it is.
        """
        due = self.default_due
        if due is None or self._busy() or not self.sid:
            return
        self.default_due = None
        model, provider = due
        current = self.model
        if model == current:
            return
        facts = {"model": model, "route": f" ({provider})" if provider else "", "current": current or "its model"}
        value = contract.model_switch_value(model, provider)
        if not value:
            self.transcript.add_aside(NoticeBlock(DEFAULT_UNSAFE_NOTICE.format(**facts), NOTICE_WARN))
            return
        self._send_default_switch(due, facts, value)

    def _send_default_switch(self, due: tuple[str, str], facts: dict[str, str], value: str, confirmed: bool = False) -> None:
        sid = self.sid
        self.default_asked = True
        self._request(
            "config.set",
            model_switch_params(value, sid, confirmed),
            lambda result: self._on_default_switched(sid, due, facts, value, confirmed, result),
            lambda error: self._on_default_refused(due, facts, error),
            on_expiry=self._default_unread,
        )

    def _on_default_switched(
        self, sid: str, due: tuple[str, str], facts: dict[str, str], value: str, confirmed: bool, result: dict[str, Any]
    ) -> None:
        """A switch to the moved default, answered: made, made at the next turn, or asked about first (guarded)."""
        self.default_asked = False
        model = as_text(result.get("value")).strip()
        if result.get("confirm_required"):
            if confirmed or sid != self.sid:
                reason = f" {MODEL_CONFIRM_STALE_NOTICE}" if confirmed else ""
                self.transcript.add_aside(NoticeBlock(DEFAULT_KEPT_NOTICE.format(**facts, reason=reason), NOTICE_WARN))
                self._default_settled()
                return

            def keep() -> None:
                self.transcript.add_aside(NoticeBlock(DEFAULT_KEPT_NOTICE.format(**facts, reason=""), NOTICE_WARN))
                self._default_settled()

            intro = f"Hermes' default model is now {facts['model']}{facts['route']}. "
            self._confirm_model(
                result, intro, facts["model"], facts["current"],
                lambda: self._send_default_switch(due, facts, value, confirmed=True), keep,
            )
            return  # a prompt held for the check waits for the answer
        if not model:
            self.transcript.add_aside(NoticeBlock(MODEL_UNNAMED_NOTICE, NOTICE_WARN))
        elif result.get("deferred"):
            self.model_deferred = (model, self.turns_ended)
            self.transcript.add_aside(NoticeBlock(DEFAULT_DEFERRED_NOTICE.format(**facts)))
        else:
            if sid == self.sid:
                self.model = model
                self.dirty = True
            self.transcript.add_aside(NoticeBlock(DEFAULT_SWITCHED_NOTICE.format(**{**facts, "model": model})))
        self._default_settled()

    def _on_default_refused(self, due: tuple[str, str], facts: dict[str, str], error: dict[str, Any]) -> bool:
        """Hermes refused the switch: the session stays where it was, and the notice says why in words.

        A refusal that only says a turn came first (a prompt sent as the last
        one ended) says nothing, and the switch is due again at that turn's end.
        """
        self.default_asked = False
        if refusal_reason(error) in TURN_CAME_FIRST_REASONS:
            self.default_due = due
        else:
            reason = refusal_sentence(error) or plain_sentence(as_text(error.get("message")))
            self.transcript.add_aside(NoticeBlock(DEFAULT_KEPT_NOTICE.format(**facts, reason=f" {reason}"), NOTICE_WARN))
        self._default_settled()
        return True

    def _model_switch_dropped(self, payload: Mapping[str, Any]) -> None:
        """Hermes dropped the switch it held for this turn: a lasting row, naming the switch the TUI said would come."""
        reason = " ".join(clean_text(as_text(payload.get(contract.NOTIFICATION_TEXT))).split()) or "Hermes gave no reason."
        deferred, self.model_deferred = self.model_deferred, None
        if deferred is not None and self.turns_ended - deferred[1] <= 1:  # made for this turn, not an older one
            text = MODEL_DROPPED_NOTICE.format(model=deferred[0], reason=reason)
        else:
            text = MODEL_DROPPED_OTHER_NOTICE.format(reason=reason)
        self.transcript.add_aside(NoticeBlock(text, NOTICE_WARN))

    def _model_list_came(self, sid: str, result: dict[str, Any]) -> None:
        """The list bare /model asked for came: it fills the picker that opened loading, keeping what was typed into its
        filter. Nothing opens once that picker was closed (Esc), or in a session left meanwhile."""
        picker = self.model_picker
        if sid != self.sid or picker is None or not picker.loading:
            return
        self.model_picker = None
        self._open_model_picker(sid, result, picker.query)

    def _model_list_failed(
        self, sid: str = "", error: dict[str, Any] | None = None, params: dict[str, Any] | None = None,
        typed: str = "/model",
    ) -> bool:
        """The list was refused: if an older Hermes rejected `include_unconfigured` (4000), retry once without it
        (or stay silent if the loading picker was already closed); otherwise close a loading picker and report
        the refusal as for any call."""
        if (
            params is not None
            and params.get("include_unconfigured")
            and error is not None
            and error.get("code") == contract.PARAM_REJECTED
        ):
            if sid != self.sid or self.model_picker is None or not self.model_picker.loading:
                return True
            fallback = {key: value for key, value in params.items() if key != "include_unconfigured"}
            self.list_asked.pop(("model", sid), None)
            asked = self._ask_list(
                "model", typed, "model.options", fallback, lambda result: self._model_list_came(sid, result),
                lambda err: self._model_list_failed(sid, err, fallback, typed), self._model_list_unanswered,
            )
            if asked:
                return True
            self.model_picker = None
            return False
        if self.model_picker is not None and self.model_picker.loading:
            self.model_picker = None
        return False

    def _model_list_unanswered(self, seconds: float) -> None:
        self._model_list_failed()
        self.transcript.add_aside(NoticeBlock(CALL_EXPIRED_NOTICE.format(method="model.options", seconds=seconds),
                                              NOTICE_WARN))

    def _open_model_picker(self, sid: str, result: dict[str, Any], query: str = "") -> None:
        """The list came: it opens unless the session was left or a picker is open, during a turn too, as Claude
        Code's `/model` does: a pick then is Hermes' deferred switch, from the next turn (`MODEL_DEFERRED_NOTICE`).
        `query` is what was typed into the picker while it loaded."""
        if (sid != self.sid or self.model_picker is not None) or self._picker_taken("/model"):
            return
        home = self._omh_home()
        speed = read_speed_stats(home) if home is not None else {}
        rows = model_rows(result, speed_stats=speed)
        roles = load_model_chain_roles(self.environ) if home is not None else []
        self.model_picker = ModelPicker(
            rows,
            current=as_text(result.get("model")) or self.model,
            current_provider=as_text(result.get("provider")).strip() or self.model_provider,
            recent=read_recent(home) if home is not None else [],
            providers=provider_entries(result, rows),
            roles=roles,
            speed_stats=speed,
        )
        if query:
            self.model_picker.query = query
            self.model_picker.index = 0
        if self._provider_ops_inflight:
            inflight_slug, (_token, inflight_msg) = next(iter(self._provider_ops_inflight.items()))
            self.model_picker.busy_provider = inflight_slug
            self.model_picker.busy_message = inflight_msg
            self.model_picker.notice = inflight_msg
        self._settle_list()

    def _model_picker_key(self, event: Key | Paste | Mouse) -> None:
        """A key for the open model picker: pick a model, open `/omh-model` Roles, or connect/disconnect a provider."""
        picker = self.model_picker
        if picker is None or isinstance(event, Mouse):
            return
        action = picker.handle_key(event)
        if action is None:
            return
        if action.kind == MODEL_OPEN_ROLES:
            self.model_picker = None
            self._omh_model("")
            return
        if action.kind == MODEL_SAVE_KEY:
            self._model_save_key(picker, action.provider_slug, action.secret)
            return
        if action.kind == MODEL_DISCONNECT_PROVIDER:
            self._model_disconnect(picker, action.provider_slug)
            return
        picker.cancel_key_entry()
        self.model_picker = None
        row = action.row
        if action.kind != MODEL_PICK or row is None:
            return
        if row.current:
            self.transcript.add_aside(NoticeBlock(MODEL_ALREADY_NOTICE.format(model=row.model)))
            return
        value = row.arg
        self._as_command(f"/model {row.model}", lambda: self._switch_model(value))

    def _finish_provider_op(self, slug: str, op_token: object) -> None:
        current = self._provider_ops_inflight.get(slug)
        if current is not None and current[0] is op_token:
            self._provider_ops_inflight.pop(slug, None)

    def _clear_reopened_picker_busy(self, slug: str, notice: str = "") -> None:
        picker = self.model_picker
        if picker is None or picker.busy_provider != slug:
            return
        if self._provider_ops_inflight:
            next_slug, (_token, next_msg) = next(iter(self._provider_ops_inflight.items()))
            picker.busy_provider = next_slug
            picker.busy_message = next_msg
            picker.notice = next_msg
        else:
            picker.busy_provider = ""
            picker.busy_message = ""
            if notice:
                picker.notice = notice

    def _refresh_model_picker(
        self,
        picker: ModelPicker,
        sid: str,
        *,
        focus_provider: str = "",
        focus_pane: str = "",
    ) -> None:
        """Re-hydrate an open `ModelPicker` from `model.options` after an inline connect or disconnect."""
        if not sid or self.sid != sid or self.model_picker is not picker:
            return
        self._model_refresh_seq += 1
        seq = self._model_refresh_seq
        started_provider = picker.selected_provider
        started_roles = picker.roles_active
        started_pane = picker.pane

        def send_options(include_unconfigured: bool) -> None:
            params: dict[str, Any] = {"session_id": sid}
            if include_unconfigured:
                params["include_unconfigured"] = True

            def on_result(result: dict[str, Any]) -> None:
                if seq != self._model_refresh_seq or self.sid != sid or self.model_picker is not picker:
                    return
                if picker.busy_provider:
                    return
                moved = picker.roles_active != started_roles or picker.selected_provider != started_provider
                pane_changed = picker.pane != started_pane
                if picker.key_entry_slug:
                    picker.refresh_from_options(result)
                elif moved or pane_changed:
                    picker.refresh_from_options(
                        result,
                        keep_provider=picker.selected_provider,
                        keep_pane=picker.pane,
                        notice=picker.notice,
                    )
                else:
                    picker.refresh_from_options(
                        result,
                        keep_provider=focus_provider or picker.selected_provider,
                        keep_pane=focus_pane or picker.pane,
                        notice=picker.notice,
                    )
                self.dirty = True

            def on_error(error: dict[str, Any]) -> bool:
                if (
                    include_unconfigured
                    and error.get("code") == contract.PARAM_REJECTED
                    and seq == self._model_refresh_seq
                    and self.sid == sid
                    and self.model_picker is picker
                ):
                    send_options(include_unconfigured=False)
                return True

            self._request("model.options", params, on_result, on_error, lambda _seconds: None)

        send_options(include_unconfigured=True)

    def _model_save_key(self, picker: ModelPicker, slug: str, secret: str) -> None:
        """Send `model.save_key` to Hermes for an unconfigured provider without logging or storing the secret."""
        sid = self.sid
        entry = next((p for p in picker.providers if p.slug == slug), None)
        name = entry.name if entry is not None else slug
        if slug in self._provider_ops_inflight:
            picker.busy_provider = slug
            picker.busy_message = self._provider_ops_inflight[slug][1]
            picker.notice = picker.busy_message
            self.dirty = True
            return
        busy_msg = f"Connecting {name}…"
        op_token = object()
        self._provider_ops_inflight[slug] = (op_token, busy_msg)
        picker.busy_provider = slug
        picker.busy_message = busy_msg
        picker.notice = busy_msg
        params: dict[str, Any] = {"slug": slug, "api_key": secret}
        if sid:
            params["session_id"] = sid

        def on_result(result: dict[str, Any]) -> None:
            self._finish_provider_op(slug, op_token)
            if self.sid != sid:
                return
            provider_data = result.get("provider")
            if self.model_picker is picker:
                if isinstance(provider_data, Mapping):
                    picker.apply_connected_provider(provider_data)
                else:
                    picker.busy_provider = ""
                    picker.busy_message = ""
                    picker.notice = f"Connected {name}"
                self.dirty = True
                self._refresh_model_picker(picker, sid, focus_provider=slug, focus_pane=MODEL_PANE_MODELS)
                return
            display_name = (
                as_text(provider_data.get("name")).strip() if isinstance(provider_data, Mapping) else ""
            ) or name
            models = provider_data.get("models") if isinstance(provider_data, Mapping) else None
            model_count = sum(1 for item in models if isinstance(item, str) and item.strip()) if isinstance(models, list) else 0
            msg = f"Connected {display_name} ({model_count} models)." if model_count else f"Connected {display_name}."
            self.transcript.add_aside(NoticeBlock(msg, NOTICE_OK))
            self._clear_reopened_picker_busy(slug, notice=msg)
            if self.model_picker is not None and not self.model_picker.loading:
                self._refresh_model_picker(
                    self.model_picker,
                    sid,
                    focus_provider=self.model_picker.selected_provider,
                    focus_pane=self.model_picker.pane,
                )
            self.dirty = True

        on_error, on_expiry = self._provider_op_failure_handlers(
            picker,
            sid,
            slug,
            op_token,
            unsupported_msg="This Hermes version does not support inline key setup — run `hermes model`",
            default_error=f"Could not connect {name}.",
            timeout_prefix=f"Connecting {name}",
        )

        sent = self._request("model.save_key", params, on_result, on_error, on_expiry)
        if sent is None:
            self._cancel_unsent_provider_op(picker, slug, op_token)

    def _provider_op_failure_handlers(
        self,
        picker: ModelPicker,
        sid: str,
        slug: str,
        op_token: object,
        *,
        unsupported_msg: str,
        default_error: str,
        timeout_prefix: str,
    ) -> tuple[Callable[[dict[str, Any]], bool], Callable[[float], None]]:
        def report(msg: str) -> None:
            if self.model_picker is picker:
                picker.busy_provider = ""
                picker.busy_message = ""
                picker.notice = msg
            else:
                self._clear_reopened_picker_busy(slug, notice=msg)
                self.transcript.add_aside(NoticeBlock(msg, NOTICE_WARN))
            self.dirty = True

        def on_error(error: dict[str, Any]) -> bool:
            self._finish_provider_op(slug, op_token)
            if self.sid != sid:
                return True
            msg = (
                unsupported_msg
                if error.get("code") == contract.METHOD_NOT_FOUND
                else (plain_sentence(as_text(error.get("message"))) or default_error)
            )
            report(msg)
            return True

        def on_expiry(seconds: float) -> None:
            self._finish_provider_op(slug, op_token)
            if self.sid != sid:
                return
            report(f"{timeout_prefix} timed out after {int(seconds)}s")

        return on_error, on_expiry

    def _cancel_unsent_provider_op(self, picker: ModelPicker, slug: str, op_token: object) -> None:
        self._finish_provider_op(slug, op_token)
        if self.model_picker is picker:
            picker.busy_provider = ""
            picker.busy_message = ""
            picker.notice = ""
            self.dirty = True

    def _model_disconnect(self, picker: ModelPicker, slug: str) -> None:
        """Send `model.disconnect` to Hermes after 2-press Ctrl+D confirmation in `/model`."""
        sid = self.sid
        entry = next((p for p in picker.providers if p.slug == slug), None)
        name = entry.name if entry is not None else slug
        was_current = (slug == self.model_provider) or (slug == picker.current_provider) or bool(entry and entry.is_current)
        if slug in self._provider_ops_inflight:
            picker.busy_provider = slug
            picker.busy_message = self._provider_ops_inflight[slug][1]
            picker.notice = picker.busy_message
            self.dirty = True
            return
        busy_msg = f"Disconnecting {name}…"
        op_token = object()
        self._provider_ops_inflight[slug] = (op_token, busy_msg)
        picker.busy_provider = slug
        picker.busy_message = busy_msg
        picker.notice = busy_msg
        params: dict[str, Any] = {"slug": slug}
        if sid:
            params["session_id"] = sid

        def on_result(result: dict[str, Any]) -> None:
            self._finish_provider_op(slug, op_token)
            if self.sid != sid:
                return
            display_name = as_text(result.get("name")).strip() or name
            if self.model_picker is picker:
                picker.apply_disconnected_provider(slug, display_name, was_current=was_current)
                self.dirty = True
                self._refresh_model_picker(picker, sid, focus_provider=slug, focus_pane=picker.pane)
                return
            msg = (
                f"Disconnected {display_name} (active model) — pick another model or reconnect."
                if was_current
                else f"Disconnected {display_name}."
            )
            self.transcript.add_aside(NoticeBlock(msg, NOTICE_WARN if was_current else NOTICE_INFO))
            self._clear_reopened_picker_busy(slug, notice=msg)
            if self.model_picker is not None and not self.model_picker.loading:
                self._refresh_model_picker(
                    self.model_picker,
                    sid,
                    focus_provider=self.model_picker.selected_provider,
                    focus_pane=self.model_picker.pane,
                )
            self.dirty = True

        on_error, on_expiry = self._provider_op_failure_handlers(
            picker,
            sid,
            slug,
            op_token,
            unsupported_msg="This Hermes version does not support inline disconnect — run `hermes model`",
            default_error=f"Could not disconnect {name}.",
            timeout_prefix=f"Disconnecting {name}",
        )

        sent = self._request("model.disconnect", params, on_result, on_error, on_expiry)
        if sent is None:
            self._cancel_unsent_provider_op(picker, slug, op_token)

    def _reasoning_command(
        self, arg: str, *, from_colon: bool = False, approved_draft: tuple[str, int, object] | None = None,
    ) -> None:
        """`/reasoning <level>` sets this session's effort as `/effort <level>` does: `slash.exec` would run it in a
        worker apart from the live agent, which keeps its effort. Anything else (alone, `show`, `--global`, `reset`)
        is Hermes' `/reasoning` as typed."""
        if arg.strip().lower() in contract.REASONING_LEVELS:
            self._effort_command(arg)
        else:
            self._route_slash(
                SlashInvocation("reasoning", arg, None, from_colon=from_colon, approved_draft=approved_draft), 0,
            )

    def _export(
        self, arg: str, *, from_colon: bool = False, approved_draft: tuple[str, int, object] | None = None,
    ) -> None:
        """Hermes' /export, once the person has been told it is a profile archive and not the transcript."""
        if not self.export_said:
            self.export_said = True
            self.transcript.add_notice(EXPORT_NOTE)
            return
        self._route_slash(
            SlashInvocation("export", arg, None, from_colon=from_colon, approved_draft=approved_draft), 0,
        )

    def _send_rewind(
        self, text: str, shown: str = "", typed: str = "", notice: str = "", images: Sequence[Attachment] = (),
        *, from_colon: bool = False,
    ) -> None:
        """Send `text` in place of the picked prompt: Hermes drops it and what came after, and the screen restarts there.

        The transcript is rebuilt from the history above the cut (as a resumed
        session's is drawn), the new prompt goes as `prompt.submit` with
        `truncate_before_row_id` and `confirm_truncate`, and the screen is
        redrawn. Plan mode does not wrap it: a truncation is a `prompt.submit`.
        For a prompt a command sent, `typed` is the command and `notice` what
        it said, under the new row. When a turn started before it went, the
        text (the command, for a command's prompt) goes back after the draft
        and nothing is cut; when Hermes refuses the cut, the screen goes back
        to how it was before the send and nothing comes back to the draft.

        It goes ahead of lines already queued, also while the queue waits for
        the turn Hermes runs next (`hermes_next_due`), where a prompt joins the
        queue: queued behind them, its cut would drop the turns they start.
        They follow its turn.
        """
        rewind, self.rewind = self.rewind, None
        if rewind is None:
            return
        if reason := self._pending_setting_block():
            self.rewind = rewind
            if not from_colon:
                self._give_back(typed or text, images)
            self.transcript.add_notice(reason, NOTICE_WARN)
            return
        if self._busy():  # a turn started meanwhile: the row it names may be gone by its end
            self.transcript.add_notice(REWIND_BUSY_NOTICE, NOTICE_WARN)
            if not from_colon:
                self._give_back(typed or text, images)
            return
        kept = self.transcript  # the screen before the cut, put back if Hermes refuses it
        self._restart_transcript(list(rewind.before))
        self._submit_prompt(text, shown, truncate=rewind.row_id, before_cut=kept, notice=notice, typed=typed,
                            images=images, from_colon=from_colon)
        self._full_redraw()

    def _restart_transcript(self, messages: list[dict[str, Any]]) -> None:
        """A fresh transcript holding `messages` as a resumed session's history is drawn."""
        self._cancel_dag_resume()
        self._clear_pending_seen_acks()
        cwd = self.transcript.cwd
        self.transcript = Transcript(self.clock, omher_media=supports_omher_media(self.environ))
        self.transcript.cwd = cwd
        self._draw_history(messages)

    def _on_rewind_refused(
        self, sid: str, kept: Transcript, error: dict[str, Any], text: str = "", images: Sequence[Attachment] = (),
        *, from_colon: bool = False,
    ) -> bool:
        """The rewound prompt did not start a turn: the screen goes back to `kept`, as it was before the send.

        Then it is redrawn from the history Hermes sends; if that read fails,
        or is not answered, the screen from before the send stays, and the
        notices say which. A prompt queued behind the rewind goes only once
        that is settled, so the redraw does not wipe its echo. Hermes still
        holds the images staged for it: they are detached (`_release_staged`). An error whose `data` says `rewound` (the shared-gateway
        child cut the session, then Hermes refused the prompt) is not
        "Hermes kept its history": the notice says the cut happened, and what
        the person typed (`text`: for a skill, the command, not the message it
        expanded to) goes back to the draft as a refused steer's does
        (`_give_back`), after a draft begun since rather than over it, its
        images tokens again.
        """
        if sid != self.sid:
            self._on_submit_error(error)
            return True
        reason = (as_text(error.get("message")) or "refused").strip().rstrip(".")
        data = error.get("data")
        cut = isinstance(data, dict) and data.get("rewound") is True
        self._cancel_dag_resume()
        self._clear_pending_seen_acks()
        self.transcript = kept
        self._full_redraw()
        self._release_staged()
        if cut and not from_colon:
            self._give_back(text, images)  # what the person typed, after any draft begun since: never over it
        self.transcript.add_notice((REWIND_CUT_NOTICE if cut else REWIND_KEPT_NOTICE).format(reason=reason), NOTICE_WARN)
        self.turn_pending = False  # no turn starts; the queue waits for the history read
        after = (REWIND_CUT_NOTICE if cut else REWIND_REFUSED_NOTICE).format(reason=reason)
        self._request(
            "session.history",
            {"session_id": sid},
            lambda result: self._redraw_from_history(sid, result, after),
            lambda history_error: self._history_unread(sid, history_error),
            lambda seconds: self._history_unread(sid, {"message": f"no answer in {seconds:g} s"}),
        )
        return True

    def _redraw_from_history(self, sid: str, result: Mapping[str, Any], notice: str) -> None:
        """The screen redrawn from the history Hermes sent, under `notice` (one without messages changes nothing);
        then the next queued line goes, unless a turn started meanwhile."""
        messages = result.get("messages")
        if sid != self.sid:
            return
        if isinstance(messages, list):
            self._restart_transcript([message for message in messages if isinstance(message, dict)])
            self._full_redraw()
            self.transcript.add_notice(notice, NOTICE_WARN)
        self._drain_unless_busy()

    def _history_unread(self, sid: str, error: Mapping[str, Any]) -> bool:
        """No history to redraw from (`error` says why): the screen stays, says so, and the next queued line goes."""
        if sid == self.sid:
            reason = (as_text(error.get("message")) or "refused").strip().rstrip(".")
            self.transcript.add_notice(REWIND_UNREAD_NOTICE.format(reason=reason), NOTICE_WARN)
            self._drain_unless_busy()
        return True

    def _drain_unless_busy(self) -> None:
        """Send the next queued line now, unless a turn runs: then it goes when that turn ends, as any queued line.
        While the queue waits for the turn Hermes runs next (`hermes_next_due`) it goes at that turn's end, or when
        the wait runs out (`_drain_when_hermes_next_missed`)."""
        if not self._busy() and self.hermes_next_due is None:
            self._drain_queue()

    def _interrupt(self) -> None:
        """Ask Hermes to stop the running turn; the working row says `interrupting…` until the turn ends.

        A prompt taken but not sent yet (its images still staging, or waiting
        to) is not sent: it comes back to the draft with its tokens
        (`_give_back_unsent`), or, over a draft the person typed (Esc stops a
        turn with one), to the head of the queue, held, so the draft stays as
        it is; and with no turn running or sent besides it,
        nothing is asked of Hermes. Lines queued behind it are held, as after
        any interrupt (`_hold_queue`): no turn ends to send them on.
        """
        self._hold_persistent("Turn interrupted")
        if self._give_back_unsent(keep_draft=bool(self._draft().text)) and not (
            self.transcript.running or self.claim == CLAIM_SUBMITTED
        ):
            self.turn_pending = False
            if self.queued and not self.queue_held:
                self._hold_queue(INTERRUPTED_WHY)
            return
        self.command_cut_in = False  # a stop asked again: the queue waits for the person, the cut-in command with it
        if self.sid:
            self.interrupting = True
            self._note_turn(TURN_STOPPED)
            self._request("session.interrupt", {"session_id": self.sid}, lambda result: None, self._on_interrupt_refused)

    def _stop_turn(self) -> None:
        """The person's stop key (Esc, Ctrl+C, the leader's `c`): `_interrupt`, and, the first time it asks Hermes,
        a line saying what the stop did not reach. It stops the parent's turn only; the children an open dag-ulw run
        has out go on, and the line says how many and where to pause them (`_say_children_running`)."""
        asked = self.interrupting
        self._interrupt()
        if self.interrupting and not asked:
            self._say_children_running()

    def _on_interrupt_refused(self, error: dict[str, Any]) -> bool:
        """Hermes did not stop the turn: the spinner comes back, and the refusal is said as any refused call is."""
        self.interrupting = self.command_cut_in = False
        return False

    def _interrupt_or_exit(self) -> None:
        """Ctrl+C on empty input: interrupt a running turn, and exit on a second press within 2 s.

        With no turn running and a submit held for its paste, it gives that
        submit back instead, as Esc does, and arms nothing (`_give_back_held`);
        while a turn runs, the interrupt gives it back (`_give_back_unsent`).

        The press that interrupts arms the exit too, so the second one leaves
        whether or not the turn has stopped yet (`interrupting…` can last).
        """
        self._hold_persistent("Ctrl+C pressed")
        now = self.clock()
        if not self._busy() and self._give_back_held(self._screen_owner()):
            self.dirty = True  # a submit held for its paste comes back, as Esc gives it; this press arms no exit
            return
        if self._exit_said():  # only while the info line says so
            self.exit_code = 0
            return
        busy = self._busy() and self.viewing is None  # main's turn stops from the main screen only
        if busy:
            self._stop_turn()
        self.exit_armed_at = now  # the info line says so until the second press can no longer come
        self.exit_armed_by_interrupt = busy
        self.dirty = True

    def _menu_entries(self) -> list[Completion]:
        """Completions for what the `/` menu completes (`_menu_token`), unless Esc or history recall closed them over
        this text; none in vim mode's NORMAL. A leading `/` offers every command and skill; a mid-line `/name` only the
        skills, by prefix and substring (`skill_completions`), since a built-in command means something only at the
        line's start."""
        text = self.composer.text
        token = None if self.slot is not None or self.composer.normal or text == self.menu_closed else self._menu_token()
        if token is None:
            return []
        _start, _end, typed, leading = token
        command, space, look = typed.partition(" ")
        if leading and space and command.lower() == "theme":
            # `/theme <look>`: the launch looks, by what is typed of one
            return [Completion(f"theme {name}", LAUNCH_SUMMARIES[name]) for name in LAUNCH_PRESETS
                    if name.startswith(look.lower()) and name != look.lower()]
        if space or "/" in command:
            return []
        if leading:
            return completions(command, self.catalog)
        return skill_completions(command, self.catalog, self.catalog_skills)

    def _menu_token(self) -> tuple[int, int, str, bool] | None:
        """(start, end, typed, leading) of what the `/` menu completes, `typed` without its slash.

        `leading` is the whole input when it is a `/word` and nothing else, or `/theme ` and part of one word, as
        before. Otherwise it is the `/name` at the caret, typed at the input's start or after whitespace
        (`slash_token_at`), as Claude Code opens its menu mid-line, and only over text the person's own typing left
        (`menu_typed`): history recall, a paste or a loaded draft opens none until the next typed key.
        """
        text = self.composer.text
        if text.startswith("/"):
            command, space, typed = text[1:].partition(" ")
            if not any(ch.isspace() for ch in text) or (
                space and command.lower() == "theme" and not any(ch.isspace() for ch in typed)
            ):
                return 0, len(text), text[1:], True
        token = slash_token_at(text, self.composer.caret) if text == self.menu_typed else None
        return None if token is None else (*token, False)

    def _menu_engaged(self, token: tuple[int, int, str, bool]) -> bool:
        """Whether Down moved into this mid-line menu; a leading `/` menu has the keys from the start."""
        return token[3] or self.menu_engaged == (self.composer.text, token[0])

    def _menu_rows(self) -> list[tuple[str, str]]:
        """The open completion menu as `(label, summary)` rows: slash commands, else `@` paths."""
        if self._colon_active():
            return self._colon_menu_rows()
        entries = self._menu_entries()
        if entries:
            return [(f"/{entry.name}", entry.summary) for entry in entries]
        if self.composer.normal:  # NORMAL's caret sits on a character: the `@` word under it is not what was typed
            return []
        return [(item.display or item.text, item.meta) for item in self.path_items]

    def _menu_moves(self, key: Key) -> bool:
        """Up and Down (or Ctrl+P/Ctrl+N) move the open completion menu's highlight, stopping at either end as every list does."""
        step = list_nav_step(key)
        if step == 0 and key.name not in (UP, DOWN):
            return False
        rows = self._menu_rows()
        if not rows:
            return False
        delta = step if step != 0 else (-1 if key.name == UP else 1)
        token = self._menu_token() if self._menu_entries() else None
        if token is not None and not self._menu_engaged(token):
            # A mid-line menu leaves Up to history and the caret; Down moves into it, and from then on it has both.
            if delta < 0:
                return False
            self.menu_engaged = (self.composer.text, token[0])
        self.menu_index = min(max(self.menu_index + delta, 0), len(rows) - 1)
        return True

    def _menu_enter(self, key: Key) -> bool:
        """Enter on an open completion menu takes the highlighted row, as Tab does, when that changes what is typed.

        Ink's rule (`completionToApplyOnSubmit`): the line is sent instead when
        the row would only add the space after a command typed in full, and
        when the typed word is a command's whole name (an alias included)
        while the highlight is still on the first row. A mid-line menu takes
        the row only once Down moved into it; until then Enter sends the line
        as typed, so a prompt holding `/opt` is never rewritten. Alt+Enter and
        Shift+Enter add a line, menu or not.
        """
        if key.name != ENTER or key.alt or key.shift or not self._menu_rows():
            return False
        entries, token = self._menu_entries(), self._menu_token()
        if entries and token is not None:
            if not self._menu_engaged(token):
                return False
            typed = token[2]
            invocation = parse_slash(f"/{typed}")
            name = entries[min(self.menu_index, len(entries) - 1)].name
            whole = typed.lower() in {entry.name.lower() for entry in entries}  # a name in any case, as it resolves
            whole = whole or (invocation is not None and invocation.command is not None)
            if name.lower() == typed.lower() or (whole and self.menu_index == 0):
                return False
        else:
            word = at_token(self.composer.text, self.composer.caret)[1]
            if not word or self.path_items[min(self.menu_index, len(self.path_items) - 1)].text == word:
                return False
        self._accept_completion()
        return True

    def _accept_completion(self) -> None:
        if self._fill_suggestion():  # an empty composer only, so an open `/` or `@` menu keeps Tab
            return
        entries, token = self._menu_entries(), self._menu_token()
        if entries and token is not None:
            # Only the token is replaced; the text on both sides stays. A space already after it is the one the
            # pick adds; a newline or tab already ends the word, so none is added before it.
            start, end, _typed, _leading = token
            following = self.composer.text[end : end + 1]
            if following == " ":
                end += 1
            trail = "" if following.isspace() and following != " " else " "
            self.composer.replace(start, end, f"/{entries[min(self.menu_index, len(entries) - 1)].name}{trail}")
            return
        start, word = at_token(self.composer.text, self.composer.caret)
        if not self.path_items or not word or self.composer.normal:
            return
        item = self.path_items[min(self.menu_index, len(self.path_items) - 1)]
        self.composer.replace(start, self.composer.caret, item.text)
        self.path_items = []
        if not item.text.endswith("/"):
            self.path_word = item.text  # an accepted file closes the menu; a folder lists its contents next

    def _track_path_token(self) -> None:
        """Schedule `complete.path` for the `@` token at the caret once it holds still; drop the menu without one."""
        open_ = self._composer_open() and not self._colon_active() and not self.composer.normal  # no menu in vim NORMAL
        word = at_token(self.composer.text, self.composer.caret)[1] if open_ else ""
        if word == self.path_word:
            return
        self.path_word = word
        if word:
            self.path_due = self.clock() + PATH_COMPLETE_DEBOUNCE_SECONDS
        else:
            self.path_due = None
            self.path_items = []

    def _ask_path_completion_when_due(self) -> None:
        if self.path_due is None or self.clock() < self.path_due or not self.sid:
            return
        self.path_due = None
        self.path_seq += 1
        seq, word = self.path_seq, self.path_word
        self._request(
            "complete.path",
            {"word": word, "session_id": self.sid},
            lambda result: self._on_path_items(seq, word, result),
            lambda error: True,  # completion is advisory; a failed lookup offers nothing
        )

    def _on_path_items(self, seq: int, word: str, result: dict[str, Any]) -> None:
        if seq != self.path_seq or word != self.path_word:
            return  # the token moved on while this answer was on its way
        self.path_items = path_items(result)
        self.menu_index = 0

    # ── prompts ──

    def _pending_setting_block(self) -> str:
        """Why a non-slash prompt must wait before sending: an unconfirmed model switch, an in-flight model switch,
        or an in-flight reasoning effort change. Busy-turn `model_deferred` does NOT block."""
        if self.model_confirm_id and (
            (self.slot is not None and self.slot.request_id == self.model_confirm_id)
            or self.model_confirm_id in self.local_questions
        ):
            return "Finish confirming the model switch before sending."
        if self.model_asked:
            return f"Waiting for model switch to {self.model_asked} to finish before sending."
        if self.effort_asked:
            return f"Waiting for reasoning effort change to {self.effort_asked} to finish before sending."
        return ""

    def _block_pending_submit(self, event: Key | Paste) -> bool:
        """Intercept Enter on a non-slash composer draft while a non-deferred model/effort change is pending."""
        if (
            not isinstance(event, Key) or event.name != ENTER or event.alt or event.shift
            or self.slot is not None or self.tell_draft is not None or self.colon is not None
            or self.viewing is not None or self.composer.pending
            or not self._composer_open() or self._menu_rows()
        ):
            return False
        if not self.composer.text.strip() or parse_slash(self.composer.text) is not None or self.composer.text.startswith(SHELL_PREFIX):
            return False
        reason = self._pending_setting_block()
        if not reason:
            return False
        self.transcript.add_notice(reason, NOTICE_WARN)
        return True

    def _submit_slash(
        self,
        invocation: SlashInvocation,
        *,
        echo: str = "",
        chips: tuple[tuple[str, str], ...] = (),
        rewind: object | None = None,
        images: Sequence[Attachment] = (),
        from_colon: bool = False,
        give_back_text: str = "",
    ) -> None:
        """Shared slash-only admission helper for both `_submit` and `:` command-line dispatch."""
        seen = echo or f"/{invocation.text}"
        if not invocation.persistent and not invocation.workspace_view:
            self._hold_persistent("Another command was entered")
        self.auto_continues = 0
        self._cancel_auto_continue(AUTO_CONTINUE_SENT)
        self.auto_continue_out = False
        if self._restart_running() and not self._passes_restart(seen):
            if not from_colon:
                self._give_back(give_back_text or seen, images)
            self.transcript.add_notice(GATEWAY_RESTART_HELD_NOTICE, NOTICE_WARN)
            return
        if self._switching():
            local = invocation.command is not None and invocation.command.route == LOCAL
            if not local:
                held_text = f"/{invocation.text}" if from_colon else (give_back_text or seen)
                self.switch_held.append(SwitchHeld(
                    held_text, seen, () if from_colon else tuple(chips), () if from_colon else tuple(images),
                    from_colon=from_colon, is_command=True,
                ))
                return
        self._run_slash(
            replace(
                invocation,
                rewind=None if from_colon else rewind,
                images=() if from_colon else tuple(images),
                from_colon=from_colon,
            ),
            echo=seen,
            chips=() if from_colon else chips,
        )

    def _submit(
        self, text: str, shown: str = "", chips: tuple[tuple[str, str], ...] = (), images: Sequence[Attachment] = (),
        *, direct: bool = True, split: bool = True,
    ) -> None:
        """Send what the composer submitted; `shown` is its compact form (paste chips), which the transcript shows.

        `chips` are the chips in `shown` (label, text): a prompt queued behind the turn keeps them for Up. `images` go
        with the prompt it sends; a line that sends none (a `!` line, a subagent's steer) gives their tokens back
        (`_keep_images`).

        Whether the line is a `!` shell line or a slash command is read from
        what the composer showed, never from a chip's text: a paste that
        starts with `!` or `/` is a prompt. Chips are expanded only in what is
        sent: a shell line's command, a command's argument. A chip glued to
        the command's name leaves the name as shown.
        """
        if not text.strip():
            return
        seen = shown or text
        if not seen.startswith(SHELL_PREFIX):
            invocation = parse_slash(seen)
            if invocation is not None:
                if direct and split and self._ask_split(text, seen, chips, images):
                    return
                if invocation.persistent:
                    if not direct:
                        self._give_back(text, images)
                        return
                    if text == self.suggested_input or seen != text:
                        self.suggested_input = ""
                        self._persistent_notice("Type /persistent directly without a suggestion or paste chip.", NOTICE_WARN)
                        return
                sent = parse_slash(text)
                if sent is None or sent.name != invocation.name:
                    sent = invocation
                # A picked rewind or agent stays picked under a command; a prompt the command sends replaces the rewind's.
                self._submit_slash(
                    sent, echo=f"/{invocation.text}", chips=chips, rewind=self.rewind, images=images,
                    from_colon=False, give_back_text=text,
                )
                return
        if direct and self._persistent_input(text, shown, tuple(images)):
            return
        self._hold_persistent("New prompt")
        self.auto_continues = 0  # the person sent something: the next turn Hermes interrupts may go on by itself again
        self._cancel_auto_continue(AUTO_CONTINUE_SENT)  # whatever it is (a prompt, `/stop`, `/help`, `/new`)
        self.auto_continue_out = False  # a `continue` given back from here on may be the person's own
        if self._restart_running() and not self._passes_restart(seen):
            self._give_back(text, images)
            self.transcript.add_notice(GATEWAY_RESTART_HELD_NOTICE, NOTICE_WARN)
            return
        if self._switching():  # never into the session being left: what goes to a session goes where the switch lands
            self.switch_held.append(SwitchHeld(text, shown, tuple(chips), tuple(images)))
            return
        if seen.startswith(SHELL_PREFIX):
            self._keep_images(images, SHELL_PREFIX + " line")
            self._shell_line(text, seen)  # a chip holds no `!` of its own, so the sent text starts with it too
            return
        if self.rewind is not None:
            self._send_rewind(text, shown, images=images)
        else:
            self._send_typed(text, shown=shown, chips=chips, images=images, sync=self.agent_sync if direct else None)

    def _send_typed(
        self, text: str, shown: str = "", chips: tuple[tuple[str, str], ...] = (), images: Sequence[Attachment] = (),
        *, sync: Sync | None = None,
    ) -> None:
        """A prompt the person typed and sent: in plan mode as `/plan <text>`, the way a typed `/plan` goes."""
        if reason := self._pending_setting_block():
            self._give_back(text, images)
            self.transcript.add_notice(reason, NOTICE_WARN)
            return
        if self.plan_mode:
            self._run_slash(replace(plan_invocation(text), images=tuple(images)))
        else:
            self._send_prompt(text, shown=shown, chips=chips, images=images, sync=sync)

    def _keep_images(self, images: Sequence[Attachment], what: str) -> None:
        """`what` sends no prompt, so it takes no image: the tokens of `images` go back to the draft, and a notice
        says so."""
        if not images:
            return
        labels = " ".join(image.label for image in images)
        self._give_back(labels + " ", images)  # a space after them, as a token goes in
        self.transcript.add_notice(IMAGES_KEPT_NOTICE.format(what=what, labels=labels))

    def _send_prompt(
        self, text: str, shown: str = "", typed: str = "", chips: tuple[tuple[str, str], ...] = (), notice: str = "",
        images: Sequence[Attachment] = (), *, from_colon: bool = False, sync: Sync | None = None,
    ) -> None:
        """Send `text`, or queue it behind the running turn; `typed` is what Up puts back in the composer.

        While a turn runs it always queues, whatever Hermes' `display.busy_input_mode` says: it never interrupts
        or steers a turn (Enter's typed text steers before it gets here, `_on_composer`; Esc and `/stop` interrupt,
        the send-now key and `/steer` steer). `notice` goes under
        its row (`_submit_prompt`). One that starts a turn waits for Hermes' default model to be checked
        (`_start_turn`), and what is sent while that wait is on queues behind it (`_queue_waits`); a queue the
        person holds (`queue_held`) waits for this very prompt to go on. `images` go with it, queued too.
        """
        images = tuple(images)
        if not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
            self._keep_images(images, "A prompt with no session")
            return
        if reason := self._pending_setting_block():
            if not from_colon:
                self._give_back(typed or text, images)
            self.transcript.add_notice(reason, NOTICE_WARN)
            return
        if self._queue_waits() or self._compression_left() is not None:
            # A prompt sent while a `/compress` is out waits in the queue, never steering (no turn runs to steer), and
            # goes by itself once the compression settles (`_compression_settled`), on either gateway entry: the
            # stdio one would refuse it as busy, and the shared one would hold it unseen behind the compression.
            self.queued.append(QueuedLine(
                text, shown, typed, chips=chips, notice=notice, images=images, from_colon=from_colon,
            ))
            return
        # The prompt of a command the queue ran goes as the queue's lines go; from here the turn it starts holds the
        # queue (`_busy`, `starting`), not its calls.
        queued, self.queue_command_open = self.queue_command_open, False
        line = (
            QueuedLine(text, shown, typed, chips=chips, notice=notice, images=images, from_colon=True)
            if from_colon else None
        )
        try:
            self._start_turn(
                typed or text,
                lambda: self._submit_prompt(
                    text, shown, queued=queued, notice=notice, images=images, typed=typed, from_colon=from_colon,
                    sync=sync,
                ),
                line=line,
                images=images,
                from_colon=from_colon,
            )
        finally:
            self.queue_command_open = queued

    def _queue_waits(self) -> bool:
        """Whether what is sent now goes behind the queue: a turn runs, a prompt waits for the default-model check
        (`starting`), the queue waits for the turn Hermes runs next (`hermes_next_due`) or, with lines still queued,
        for the queued command that ran to be answered (`_queued_command_out`), unless this is that command's own
        prompt."""
        if self._busy() or self.starting is not None:
            return True
        if self.queue_held:  # the person holds the queue: what they send now goes on, and the queue behind it
            return False
        return self.hermes_next_due is not None or (
            bool(self.queued) and self.queue_command_calls is not None and not self.queue_command_open
        )

    def _submit_prompt(
        self, text: str, shown: str = "", queued: bool = False, truncate: int | None = None,
        before_cut: Transcript | None = None, notice: str = "", typed: str = "", images: Sequence[Attachment] = (),
        *, from_colon: bool = False, sync: Sync | None = None,
    ) -> None:
        """Send one prompt; `queued` says the queue sent it.

        `truncate` names the row a rewind cuts the session before, and
        `before_cut` the transcript from before that cut, which a refusal puts back.
        `notice` is what the skill command that sent it said, under its row whenever it goes. `typed` is
        what the person typed for it (a skill command, not the skill message it expanded to), which a
        rewind refused after its cut gives back.

        `images` are the ones it goes with. Hermes holds no image between
        sends, and takes every image it holds when it admits a turn, which can
        be well after `prompt.submit` (an agent still building) or at once (one
        built). So the prompt waits until no other prompt's images are out and
        no paste, drop or `/image` waits on its answer and detach
        (`_after_claim`); then its images are staged (`image.attach_bytes`),
        nothing else is staged or sent until Hermes has taken them, and it goes
        once each staging is answered. Its echo lists, as `⎿ [Image #N]`, the
        images whose staging Hermes answered. Until it goes it is `unsent`:
        Esc, a session switch or a new gateway gives it back to the draft.
        """
        self.transcript.freeze_chart()
        self._settle_claim()
        self.turn_pending = True  # a prompt sent meanwhile goes behind this one
        self.busy_since = self.clock()
        self._forget_waits()  # a turn starts: the last wait and its end line were the idle session's
        queued_line = (
            QueuedLine(text, shown, typed, notice=notice, images=tuple(images), from_colon=True)
            if from_colon else None
        )
        unsent = UnsentPrompt(typed or text, tuple(images), from_colon=from_colon, queued_line=queued_line)
        self.unsent.append(unsent)
        self._after_claim(lambda: self._stage_images(
            unsent, lambda taken, paths: self._send_submit(text, shown, queued, truncate, before_cut, notice, typed,
                                                            taken, paths, from_colon=from_colon, sync=sync)), sends=True)

    def _send_submit(
        self, text: str, shown: str, queued: bool, truncate: int | None, before_cut: Transcript | None, notice: str,
        typed: str, images: Sequence[Attachment], paths: Sequence[str], *, from_colon: bool = False, sync: Sync | None = None,
    ) -> None:
        """`prompt.submit`, with `images` staged in Hermes under `paths`; nothing else is staged until Hermes has
        taken them (`_claimed`)."""
        waiting = any(image.label in self.rendering for image in images)
        echo = self.transcript.add_user(shown or text, from_queue=queued, known=self.known_slash,
                                        images=tuple(image_caption(image) for image in images),
                                        previews=tuple(self.previews.get(image.label) for image in images),
                                        waiting=waiting)
        if waiting:  # its previews are still rendering: it is printed once they answer, or at most this much later
            self.preview_waits.append((self.transcript, echo, self.clock() + PREVIEW_WAIT_SECONDS))
        self.launch_layout = False
        if notice:
            self.transcript.add_aside(NoticeBlock(notice))
        if not queued:
            self.queue_held = False  # the person started a turn: the queue goes on behind it
        self._clear_roster()  # the agents shown were the last turn's
        self.bg_done = None  # a turn starts: the finished row's offer was for an idle session
        self.turn_pending = True
        self._forget_waits()  # a turn starts: the last wait and its end line were the idle session's
        self.turn_unknown, self.turn_unknown_count = [], 0
        self.busy_since = self.clock()
        self.turn_speed_start = None
        self.turn_first_token_at = None
        self.turn_usage_seen = False
        self.turn_had_tool = False
        self.turn_waited = 0.0
        self._count_from_here()
        self.staged, self.claim = list(paths), CLAIM_SUBMITTED
        # Adopting a busy session also sets turn_pending. Only a local submission allows recovery.
        self.turn_edits = dag_block.TurnEdits()
        self.turn_dag_run = "" if self.goal is None and self.persistent_turn is None else None
        params: dict[str, Any] = {"session_id": self.sid, "text": text}
        submission = self.submission = _Submission(queued)
        if sync and sync is self.agent_sync and not queued and self._sync_here():
            from .agent_sync import ERRORS, NOTICE

            try:
                params['text'] = sync.prompt(text)
                submission.paired = True
            except ERRORS:
                self._close_agent_sync()
                self.transcript.add_notice(NOTICE, NOTICE_WARN)
        if queued:
            params["queued"] = True  # the busy path holds a drained prompt; it never redirects or steers it
        if truncate is not None:
            params.update(truncate_before_row_id=truncate, confirm_truncate=True)  # the person picked this row
            sid, kept = self.sid, before_cut or self.transcript
            self._request(
                "prompt.submit", params, lambda result: self._on_submitted(result, submission),
                lambda error: self._on_rewind_refused(
                    sid, kept, error, typed or text, tuple(images), from_colon=from_colon,
                ),
            )
            return
        self._request("prompt.submit", params, lambda result: self._on_submitted(result, submission), self._on_submit_error)

    def _after_claim(self, run: Callable[[], None], sends: bool = False) -> None:
        """Run `run`, which stages an image (or, `sends`, stages a prompt's images and sends it), now or once nothing
        it could mix with is out (`_pump_claims`), after whatever waits already."""
        self._settle_claim()
        self.after_claim.append((sends, run))
        self._pump_claims()

    def _pump_claims(self) -> None:
        """What waits goes, in order, while no prompt's images are out; a prompt also waits for the `intakes` out."""
        while self.after_claim and self.claim == CLAIM_OPEN:
            sends, run = self.after_claim[0]
            if sends and any(intake.running for intake in self.intakes):
                return
            self.after_claim.popleft()
            run()

    def _intake(
        self, method: str, params: dict[str, Any], on_result: Callable[[dict[str, Any]], None],
        on_error: Callable[[dict[str, Any]], bool],
    ) -> None:
        """A call that has Hermes stage an image (`clipboard.paste`, `image.attach`, `input.detect_drop`): it goes once
        no prompt's images are out, and no prompt goes until it is answered, its answer having sent the detach
        (`_take_attachment`), or until it has none in its time."""

        intake = Intake(owner=self._screen_owner())
        self.intakes.append(intake)

        def run() -> None:
            intake.running = True

            def done() -> None:
                if intake in self.intakes:
                    self.intakes.remove(intake)
                    self._release_held()
                    self._pump_claims()

            def result(answer: dict[str, Any]) -> None:
                self.intake_answering = intake
                try:
                    on_result(answer)
                finally:
                    self.intake_answering = None
                done()

            def error(refusal: dict[str, Any]) -> bool:
                self.intake_answering = intake
                try:
                    handled = on_error(refusal)
                finally:
                    self.intake_answering = None
                done()
                return handled

            self._request(method, params, result, error, lambda _seconds: done())

        self._after_claim(run)

    def _settle_claim(self) -> None:
        """No turn is awaited any more (the person interrupted one Hermes never admitted, and nothing ended it): what
        was staged for it is detached, so nothing waits on an admission that will not come."""
        if self.claim == CLAIM_SUBMITTED and not self._busy():
            self._release_staged()

    def _claimed(self) -> None:
        """Hermes holds no image any more: the last prompt.submit's turn was admitted (`message.start`), its answer
        says it is queued with its images, it was refused (`_release_staged`), or a cancelled prompt's stagings were
        detached. What waited goes, in order, until a prompt is out again."""
        self.staged, self.claim = [], CLAIM_OPEN
        self._pump_claims()

    def _check_submission(self) -> None:
        submission = self.submission
        if submission is None:
            return
        if submission.rejected():
            if self.agent_sync:
                self.agent_sync.discard()
            self.turn_ours = self.persistent_admitted = False
            self._hold_persistent("Hermes did not admit this prompt")
            self._drop_dag_followup()
        elif self.persistent_turn is not None and submission.accepted and submission.started_id is not None:
            # A late admission still lets Stop interrupt our turn, even after the controller stopped.
            self.persistent_admitted = self.turn_ours
            mode = self.persistent
            if self.turn_ours and mode is not None and mode.state == "active" and not mode.admitted():
                self._hold_persistent("Could not confirm persistent admission")

    def _on_submitted(self, result: dict[str, Any], submission: _Submission) -> None:
        """The owner's queued receipt takes the staged images. Only the matching start takes the turn."""
        if submission is not self.submission:
            return
        submission.receive(result, self.sid)
        self._check_submission()
        self._interrupt_persistent()
        if as_text(result.get("status")) != "streaming" and self.claim == CLAIM_SUBMITTED:
            self._claimed()

    def _release_staged(self) -> None:
        """A prompt.submit that ended without Hermes admitting its turn: Hermes keeps what was staged for it, so it is
        detached, by the paths Hermes named. Nothing to do while a prompt is still staging: it is not sent yet."""
        if self.claim == CLAIM_STAGING:
            return
        self._detach(self.staged)
        self._claimed()

    def _detach(self, paths: Sequence[str]) -> None:
        for path in paths:
            self._request("image.detach", {"session_id": self.sid, "path": path}, lambda result: None,
                          self._detach_failed)

    def _stage_images(
        self, unsent: UnsentPrompt, then: Callable[[list[Attachment], list[str]], None]
    ) -> None:
        """Stage each of the prompt's images in Hermes from the bytes the TUI keeps (`image.attach_bytes`);
        `then(taken, paths)` once every one is answered, with the images Hermes took and the paths it named. A
        refusal or no answer is a notice, and that image is not sent. A prompt given back meanwhile sends nothing,
        and what Hermes took for it is detached."""
        if unsent.cancelled:
            return
        self.claim = CLAIM_STAGING
        sid, epoch, answers, images = self.sid, self.image_epoch, {}, unsent.images

        def answered(image: Attachment, path: str) -> None:
            answers[image.label] = path
            if len(answers) < len(images) or epoch != self.image_epoch:
                return  # a new gateway or session: it was given back, and the claim started again (`_reset_staging`)
            taken = [image for image in images if answers[image.label]]
            paths = [answers[image.label] for image in taken]
            if unsent.cancelled or sid != self.sid:
                self._detach(paths)
                self._claimed()
                return
            self.unsent.remove(unsent)
            then(taken, paths)

        if not images:
            self.unsent.remove(unsent)
            then([], [])
            return
        for image in images:
            self._request(
                "image.attach_bytes",
                {"session_id": sid, "filename": image.name,
                 "content_base64": base64.b64encode(image.data).decode("ascii")},
                lambda result, image=image: answered(image, as_text(result.get("path"))),
                lambda error, image=image: self._stage_refused(image, error, answered),
                lambda _seconds, image=image: self._stage_refused(image, {"message": "no answer"}, answered),
            )

    def _stage_refused(
        self, image: Attachment, error: dict[str, Any], answered: Callable[[Attachment, str], None]
    ) -> bool:
        self.transcript.add_notice(IMAGE_NOT_SENT_NOTICE.format(
            label=image.label, reason=(as_text(error.get("message")) or "refused").rstrip(".")), NOTICE_WARN)
        answered(image, "")
        return True

    def _give_back_unsent(self, keep_draft: bool = False) -> bool:
        """Every prompt taken but not sent goes back to the draft, its images tokens again; True when one did. One
        staging is detached once its answers come (`_stage_images`).

        `keep_draft` leaves the draft as it is: each goes back to the head of
        the queue instead, in order (a command's prompt as the command typed),
        and a submit held for its pastes is left to go when they answer, behind
        the turn as anything sent during one.
        """
        unsent, self.unsent = [prompt for prompt in self.unsent if not prompt.cancelled], []
        for prompt in unsent:
            prompt.cancelled = True
        cut, self.cut_in = self.cut_in, None
        cut_returned = False
        if cut is not None:  # a cut-in not sent yet: it goes back as any unsent prompt, its row with it
            self.transcript.withdraw_steer(cut.block)
            line = cut.line
            if keep_draft:
                self.queued.appendleft(line)
                cut_returned = True
            elif not (line.from_colon or (line.command is not None and line.command.from_colon)):
                self._give_back(line.text, line.images)
                cut_returned = True
            if not unsent:
                return cut_returned
        if keep_draft:
            for prompt in reversed(unsent):
                if prompt.queued_line is not None:
                    self.queued.appendleft(prompt.queued_line)
                else:
                    self.queued.appendleft(QueuedLine(
                        prompt.text, images=prompt.images,
                        command=None if prompt.from_colon else parse_slash(prompt.text),
                        from_colon=prompt.from_colon,
                    ))
            return bool(unsent)
        returned = cut_returned
        for prompt in unsent:
            if not prompt.from_colon:
                self._give_back_prompt(prompt.text, prompt.images)
                returned = True
        return self._give_back_held() or returned

    def _screen_held(self) -> list[HeldSubmit]:
        """The submits held for their pastes that the composer on screen owns (`_screen_owner`)."""
        owner = self._screen_owner()
        return [submit for submit in self.held_submits if not submit.cancelled and submit.owner == owner]

    def _give_back_held(self, owner: str | None = None) -> bool:
        """Every submit held for its pastes (only `owner`'s, when given) goes back to the composer it was typed in,
        its images tokens again; True when one did."""
        held = [submit for submit in self.held_submits if not submit.cancelled and owner in (None, submit.owner)]
        self.held_submits = [submit for submit in self.held_submits if not submit.cancelled and submit not in held]
        for submit in held:
            submit.cancelled = True
            self._give_back_to_owner(submit.owner, submit.text, submit.images)
        return bool(held)

    def _hold_submit(
        self, action: ComposerAction, images: tuple[Attachment, ...], steer: bool, now: bool = False,
        dest: tuple[str, str] = DEST_MAIN,
    ) -> bool:
        """A submit made while a paste, drop or `/image` typed before it is still out, or behind one held so, waits
        (`held_submits`): the image each such intake answers joins it, and it goes once they are all answered
        (`_release_held`), as if sent then. True when it was held."""
        owner = self._screen_owner()  # only the pastes typed in this same composer hold it, behind its own held ones
        out = [intake for intake in self.intakes if intake.held is None and intake.owner == owner]
        if not out and not any(not submit.cancelled and submit.owner == owner for submit in self.held_submits):
            return False
        if not owner:
            self._cancel_auto_continue(AUTO_CONTINUE_SENT)  # main's submit, though it waits for its pastes
        held = HeldSubmit(action.text, action.shown, action.chips, images, steer, self.clock(), now=now, owner=owner,
                          dest=dest)
        for intake in out:
            intake.held = held
        self.held_submits.append(held)
        return True

    def _join_held(self, intake: Intake | None, attachment: Attachment) -> bool:
        """Put `attachment` into the submit held for `intake`, its label after the submit's text; True when one is."""
        held = intake.held if intake is not None else None
        if held is None or held.cancelled or held not in self.held_submits:
            return False
        held.text = with_label(held.text, attachment.label)
        held.shown = with_label(held.shown, attachment.label) if held.shown else ""
        held.images = (*held.images, attachment)
        return True

    def _release_held(self) -> None:
        """Once no intake a composer's held submits wait on is out, that composer's held submits go, in order, to the
        destination Enter decided (`dest`), as Enter or Ctrl+Enter sends; another composer's wait on their own."""
        waiting = {intake.owner for intake in self.intakes if intake.held is not None and not intake.held.cancelled}
        live = [submit for submit in self.held_submits if not submit.cancelled]
        self.held_submits = [submit for submit in live if submit.owner in waiting]
        for submit in live:
            if submit.owner in waiting:
                continue
            if submit.dest != DEST_MAIN:  # a subagent's: there under the view's policy, or back where it was typed
                self._send_to_dest(submit.dest, submit.owner, submit.text, submit.shown, submit.images)
                continue
            if submit.steer:
                self._steer_or_submit(submit.text, submit.shown, submit.chips, submit.images, now=submit.now)
            else:
                self._submit(submit.text, submit.shown, submit.chips, images=submit.images)

    def _image_wait_line(self, cols: int) -> Line | None:
        """`waiting for the image…`, muted, while a submit is held for a paste, drop or `/image` still out, with how
        long once it is `IMAGE_WAIT_ELAPSED_SECONDS` or more; None otherwise."""
        since = [submit.since for submit in self._screen_held()]
        if not since:
            return None
        seconds = self.clock() - min(since)
        text = IMAGE_WAIT_LINE if seconds < IMAGE_WAIT_ELAPSED_SECONDS else f"{IMAGE_WAIT_LINE} {seconds:.0f}s"
        return truncate_line((Span(" " * cell_width(QUEUE_GLYPH)), Span(text, self.theme.muted)), cols)

    def _reset_staging(self, why: str) -> None:
        """A new gateway or session holds no image: a staging answered after this sends nothing (`image_epoch`), what
        waited goes nowhere, and a prompt not sent yet comes back to the draft with a notice."""
        if self._give_back_unsent():
            self.transcript.add_notice(UNSENT_BACK_NOTICE.format(why=why), NOTICE_WARN)
        self.image_epoch += 1
        self.rendering.clear()  # an answer to a render out now is dropped (`image_epoch`): no echo waits for it
        self._release_previews()
        self.after_claim.clear()
        self.intakes = []
        self.staged, self.claim = [], CLAIM_OPEN

    def _detach_failed(self, error: dict[str, Any]) -> bool:
        self.transcript.add_notice(DETACH_FAILED_NOTICE.format(
            reason=(as_text(error.get("message")) or "refused").rstrip(".")), NOTICE_WARN)
        return True

    def _on_submit_error(self, error: dict[str, Any]) -> bool:
        """A refused prompt.submit: no turn will start, so the next queued prompt goes now, in order. Hermes keeps
        what was staged for it, which `_turn_ended` detaches."""
        self._hold_persistent("Prompt refused")
        self.turn_pending = False
        self._turn_ended()
        return False

    def _turn_ended(self, failed: bool = False, steer_next: bool = False) -> None:
        """The turn is over: the next queued line goes, unless the person interrupted it (`_hold_queue`) or Hermes
        runs something next: a redirect it queued (`hermes_queued`) or a steer an end nobody stopped left unread
        (`steer_next`). The line goes after that turn.

        Only a turn that did not fail holds the queue: one that `failed` (an `error` `message.complete`, a bare
        `error`) can end before the agent was ready, with nothing drained, so the queue goes on as after any turn.
        A held queue waits HERMES_NEXT_TURN_SECONDS for that turn to start. The wait also runs out when the turn's
        last model call read the steer (`turn_iteration_prep.py`, no tool finishing to say so): nothing starts.

        Then whether Hermes' default model moved (`_check_default`); a queued
        prompt that goes waits for that check before its turn starts (`_start_turn`).
        """
        self.persistent_turn = None
        if self.agent_sync:
            self.agent_sync.discard()
        self.submission = None
        self.tell_turn_runs = False  # an open tell field now says what to do after this turn, not in it
        self.stop_asked = False  # whichever way the turn ended, a stop asked for it is spent
        self.turn_speed_start = None
        self.turn_first_token_at = None
        self.turn_usage_seen = False
        self.turn_had_tool = False
        self.turns_ended += 1
        # A turn ended before Hermes admitted it (refused, cancelled while the agent built) left what was staged for
        # it: detached. After `message.start` nothing is left (`_claimed` emptied `staged`).
        self._release_staged()
        self.bg_after = self.poller.refresh()  # the background row stamps what still runs now (`_take_background`)
        if self.cut_in is not None:
            # The turn a cut-in stopped is over: the prompt goes now, and the queue goes on behind it, as behind any
            # prompt the person sends. Steers the turn had not read go back to the queue's head first.
            self.interrupting = False
            self._fold_unread_into_cut_in()
            self._send_cut_in()
            self._check_default()
            return
        if self.interrupting and self.command_cut_in and self.queued and self.queued[0].command is not None:
            # The person sent a queued command now: it runs first, then the queue goes on behind it, as behind a
            # cut-in prompt. Steers the turn had not read go back right behind the command.
            self._requeue_unread_steers()
            self.interrupting = self.command_cut_in = False
            self._drain_queue()
            self._check_default()
            return
        self.command_cut_in = False
        if self.interrupting:
            self.interrupting = False
            self._hold_queue(INTERRUPTED_WHY)
        else:
            self.sent_now = []  # the turn ended on its own: Hermes passes a steer it held on as the next turn
            self._settle_unread_steers(STEER_TAKEN)
            hermes_runs_next = (bool(self.hermes_queued) or steer_next) and not failed
            self._settle_hermes_queued()
            # A redirect Hermes queued or a steer left unread is its own next prompt, which it starts as this turn
            # ends: a queued line sent now could start ahead of it. The queue goes on when that turn ends (a turn this
            # TUI did not start).
            if hermes_runs_next:
                self.hermes_next_due = self.clock() + HERMES_NEXT_TURN_SECONDS
            else:
                self._drain_queue()
        self._check_default()

    def _hold_queue(self, why: str) -> None:
        """A turn ended that the person stopped (or that a gateway restart lost): the queue does not go on by itself,
        as Claude Code's does not after an interrupt. `why` opens the notice.

        With an empty draft (`_draft`, which may be set aside behind a field),
        what Up would take back goes back into it, in order
        (`_take_back_queue`); what is left, a queued `!` line and what
        follows it, or the whole queue when the person typed a draft
        meanwhile, stays queued and held until the next prompt they send
        starts a turn (`_submit_prompt`) or Up takes it back. A notice says
        which.
        """
        self._requeue_unread_steers()
        if not self.queued:
            return
        draft = self._draft()
        if not draft.text:
            head = self.queued[0]
            if head.from_colon or (head.command is not None and head.command.from_colon):
                dropped = self.queued.popleft()
                self.command_cut_in = False
                if not self.queued:
                    self.queue_held = False
                if dropped.command is not None:
                    self.transcript.add_notice(f"{why} — cancelled queued :{dropped.command.text}.")
                else:
                    label = (dropped.typed or dropped.shown or "").lstrip("/")
                    detail = f":{label}" if label else "colon prompt"
                    self.transcript.add_notice(f"{why} — cancelled queued {detail}.")
            else:
                self._take_back_queue(draft)
                notice = QUEUE_BACK_NOTICE if draft is self.composer else QUEUE_BACK_HIDDEN_NOTICE
                self.transcript.add_notice(notice.format(why=why))
        if self.queued:
            self.queue_held = True
            self.transcript.add_notice(QUEUE_HELD_NOTICE.format(why=why))

    def _drop_dag_followup(self) -> None:
        self.turn_dag_run = None
        if self.auto_dag is not None:
            self.auto_dag = self.auto_continue = None

    def _automatic_prompt_held(self, *, allow_children: bool = False) -> bool:
        """Never compete with a standing Hermes goal, a child, a pending input or a user decision."""
        return bool(
            not self.sid or not self.stored_id or self.goal is not None or self.plan_mode or self.viewing is not None
            or self._restart_running() or self.respawn_reason or self.pager is not None or self.colon is not None
            or self._queue_waits() or self._switching() or self._auto_continue_held() or self._pending_setting_block()
            or not self._composer_open() or self.pending_queue.paused or self._compression_left() is not None
            or self.claim != CLAIM_OPEN or self.after_claim or any(item.running for item in self.intakes)
            or (not allow_children and any(agent.finished_at is None for agent in self.roster.agents.values()))
        )

    def _dag_step(self, run: str) -> tuple[str, str, str] | None:
        if self._automatic_prompt_held() or self.auto_continues >= AUTO_CONTINUE_LIMIT:
            return None
        step = self.read_dag_followup(self.environ.get("OMH_HOME", ""), self.environ.get("HERMES_HOME", ""),
                                      self.stored_id, run)
        if step and step[0] == run and self.last_dag_sent != (self.stored_id, run, step[1]):
            return step
        return None

    def _arm_dag_followup(self, payload: object) -> None:
        """A tool-only turn can end without Hermes ever offering its pre_verify hook."""
        run, self.turn_dag_run = self.turn_dag_run, None
        if (not run or self.turn_edits.held() or not isinstance(payload, Mapping) or payload.get("status") != "complete"
                or any(payload.get(k) for k in ("error", "partial", "paused", "failure_reason", "unsaved"))):
            return
        self.auto_dag = self._dag_step(run)
        if self.auto_dag:
            self.auto_continue = (self.stored_id, self.clock() + AUTO_CONTINUE_SECONDS)
            self.transcript.add_notice(
                f"Continuing DAG {run} in {AUTO_CONTINUE_SECONDS:g} s · Esc cancels", NOTICE_WARN)

    def _send_dag_followup(self, session: str, step: tuple[str, str, str]) -> None:
        """The default-model check may have taken time. Re-read state immediately before admission."""
        if self.auto_dag is not step or self.stored_id != session or self._dag_step(step[0]) != step:
            if self.auto_dag is step:
                self.auto_dag = None
            if not self._busy() and not self.hermes_next_due:
                self._drain_queue()
            return
        self.auto_continues += 1
        self.auto_dag = None
        self.last_dag_sent = (session, step[0], step[1])
        self._submit_prompt(step[2])

    def _arm_auto_continue(self, payload: Any) -> float:
        """At a `message.complete`: whether this end is a turn Hermes interrupted itself that the TUI goes on with, and
        then after how many seconds (0.0 when it does not).

        Hermes' frame names no cause (tui_gateway/prompt_turn.py `_result_status`), so the cause is what the TUI
        did not do: no Esc, `/stop` or interrupting prompt was asked for the turn (`Transcript.hermes_interrupted`).
        Only a turn this TUI submitted (`turn_ours`) counts: another client's stop looks the same from here.
        An end carrying an error is not one, nor one past AUTO_CONTINUE_LIMIT. Nor is one the person has moved past
        already: a draft, a queued line (it goes now, `_turn_ended`, or after the turn Hermes runs for a redirect
        it queued, `hermes_queued`), a picked rewind or agent steer, an open question; then the notice asks for
        `continue` as before.
        """
        self.auto_continue = None
        ours, self.turn_ours, self.auto_continue_out = self.turn_ours, False, False
        if not ours or self.stop_asked or self.interrupting or self.hermes_queued or self.cut_in is not None:
            self.turn_dag_run = None
        if not ours or not isinstance(payload, Mapping) or as_text(payload.get("status")) != "interrupted":
            return 0.0
        if not self.transcript.hermes_interrupted or as_text(payload.get("error")).strip():
            return 0.0
        if self.auto_continues >= AUTO_CONTINUE_LIMIT or not self.sid or self._auto_continue_held():
            return 0.0
        self.auto_continue = (self.stored_id or self.sid, self.clock() + AUTO_CONTINUE_SECONDS)
        return AUTO_CONTINUE_SECONDS

    def _auto_continue_held(self, *, keep_draft: bool = False) -> str:
        """Why the person's own state holds a `continue` the TUI would send itself; "" when nothing does."""
        # Main's own state only: a view's draft, `s` or held submit is that subagent's.
        if (not keep_draft and self._draft().text.strip()) or (self.agent_steer is not None and self.viewing is None) \
                or self.rewind is not None:
            return AUTO_CONTINUE_DRAFTED
        if self.pending_queue.rows or self.queued or self.starting is not None or any(
            not submit.cancelled and not submit.owner for submit in self.held_submits
        ):
            return AUTO_CONTINUE_QUEUED
        if self.slot is not None or self.tell_draft is not None:
            return AUTO_CONTINUE_ASKED
        return ""

    def _hold_auto_continue(self, why: str) -> None:
        """The `continue` that waited is not sent; the transcript says so and what the person can send instead."""
        self.auto_continue = None
        self.auto_dag = None
        self.transcript.add_notice(AUTO_CONTINUE_HELD_NOTICE.format(why=why), NOTICE_WARN)
        self.dirty = True

    def _auto_continue_when_due(self) -> None:
        """Send the waiting `continue` once its wait is over, as the person's typed `continue` goes (`_send_typed`).

        A turn that started (`message.start`), a submit of the person's (`_submit`, `_hold_submit`) and another
        session opened (`_adopt_session`) have dropped it before this; a turn still running or another session
        open by then drops it silently all the same. A draft, a queued line or an open question typed meanwhile
        holds it, said in a notice. A reconnect to the same session keeps it (its stored id is the same).
        """
        self._persistent_when_due()
        if self.auto_continue is None or self.clock() < self.auto_continue[1]:
            return
        if self.decoder.holding:  # a lone Esc is held until input is quiet: it may be the person's cancel
            return
        session, _due = self.auto_continue
        self.auto_continue = None
        if (self.stored_id or self.sid) != session or not self.sid or self._busy() or self._switching():
            return
        why = self._auto_continue_held()
        if why:
            self._hold_auto_continue(why)
            return
        if self.auto_dag is not None:
            step = self.auto_dag
            if self._queue_waits() or self.pending_queue.paused:
                self._drop_dag_followup()
                return
            # No person-authored draft to restore if the session closes during the default check.
            self._start_turn("", lambda: self._send_dag_followup(session, step))
            return
        self.auto_continues += 1
        self.dirty = True
        self._send_typed(AUTO_CONTINUE_TEXT)
        self.auto_continue_out = True

    def _drain_when_hermes_next_missed(self) -> None:
        """The queue held for what Hermes runs next goes on when that turn did not start in time (a drain Hermes
        cancelled says nothing, a steer the last model call read starts none); a turn started meanwhile
        (`message.start`) or another session cleared the wait."""
        if self.hermes_next_due is None or self.clock() < self.hermes_next_due:
            return
        self.hermes_next_due = None
        if not self._busy():
            self.dirty = True
            self._drain_queue()

    def _cancel_auto_continue(self, why: str) -> None:
        """The person did something that moves past the waiting `continue`: it is not sent, and a notice says why."""
        if self.auto_continue is not None:
            self._hold_auto_continue(why)
        self._drop_dag_followup()

    def _arm_suggestion(self, payload: Any) -> None:
        """At a `message.complete`: the next-prompt suggestion for this session, while the feature is on (off by
        default) and the turn completed. `hermes` mode takes the reply's own `omh-next` block (`Transcript.
        next_suggestion`), else, as `state` mode always does, one built from OMH's state with no model call.
        It shows only while the person's own state leaves it room (`_live_suggestion`)."""
        self.suggestion = None
        if self._persistent_waiting() or not self.suggest_mode or not self.sid or not isinstance(payload, Mapping):
            return
        status = as_text(payload.get("status")) or "complete"
        if status != "complete" or payload.get("partial") or payload.get("paused"):
            return
        text = self.transcript.next_suggestion if self.suggest_mode == MODE_HERMES else ""
        if not text:
            text = self._state_suggestion()
        if text:
            self.suggestion = (text, self.stored_id or self.sid)

    def _state_suggestion(self) -> str:
        """A suggestion from OMH's own state for this session: its DAG run (paused, or open), else its plan's next item."""
        graph = self._read_dag_graph()
        payload = self.hud.payload if self.hud is not None else None
        return state_suggestion(
            dag_open=bool(graph and graph.get("dag_open")), dag_paused=bool(graph and graph.get("dag_paused")),
            plan_item=plan_next_item(payload),
        )

    def _live_suggestion(self) -> str:
        """The suggestion the empty main composer shows, or "": only for the session it came from, between turns, with
        the composer the person's (no question, picker, view or redirect), and nothing of theirs pending (a draft, a
        queued line, an open question: `_auto_continue_held`)."""
        if self.suggestion is None:
            return ""
        text, session = self.suggestion
        if not self.sid or session != (self.stored_id or self.sid) or self.composer.text or self.composer.normal:
            return ""
        if self.viewing is not None or self.tell_draft is not None or not self._composer_open() or self._busy():
            return ""
        return "" if self._auto_continue_held() else text

    def _fill_suggestion(self) -> bool:
        """Tab or Right on the empty composer: the live suggestion fills it (one undo step) and is spent; True when it
        did. Nothing is sent: Enter stays the person's."""
        text = self._live_suggestion()
        if not text:
            return False
        self.suggestion = None
        self.suggested_input = text
        self.composer.replace(0, 0, text)
        return True

    def _give_back_prompt(self, text: str, images: Sequence[Attachment] = ()) -> None:
        """A prompt that never went goes back to the draft (`_give_back`); the TUI's own `continue` is no draft of the
        person's, so it is dropped instead and a notice says to send it."""
        if self.auto_continue_out and text == AUTO_CONTINUE_TEXT and not images:
            self.auto_continue_out = False
            self.transcript.add_notice(AUTO_CONTINUE_HELD_NOTICE.format(why=AUTO_CONTINUE_UNSENT), NOTICE_WARN)
            return
        self._give_back(text, images)

    def _turn_end(self, payload: Any) -> str:
        """How the turn a `message.complete` ends ended, as `turn_ends` keeps it (before `_arm_auto_continue` spends
        `turn_ours`): the person's stop, Hermes' own interrupt of a turn this TUI sent, or anything else."""
        status = as_text(payload.get("status")) if isinstance(payload, Mapping) else ""
        if status != "interrupted":
            return TURN_DONE
        if not self.transcript.hermes_interrupted:
            return TURN_STOPPED
        if self.turn_ours and not as_text(payload.get("error")).strip():
            return TURN_INTERRUPTED
        return TURN_DONE

    def _note_turn(self, end: str) -> None:
        """Keep how the live session's last turn ended under the OMH home (`turn_ends`), for a later resume."""
        home = self._omh_home()
        if home is not None and self.stored_id:
            record_turn_end(home, self.stored_id, end, self.wall_clock())

    def _resume_evidence(self, result: Mapping[str, Any]) -> str:
        """Why the session a resume just opened has work to go on with, as the resuming row says it; "" for none.

        Never one Hermes goes on with itself (`auto_continue`: a turn a process death cut, which Hermes submits
        again); a session with a turn running is busy, which `_offer_resume_continue` checks. Then, by how this home's
        TUIs saw its last turn end (`turn_ends`): the person's stop never; Hermes' own interrupt of a turn a TUI sent
        does. Otherwise an open dag-ulw run that a turn would move with no node running does, whatever the last turn
        did: a run's parent turn ends while the run waits on its children, and a restart can end those children.
        """
        if self.persistent is not None and self.persistent.state in ("active", "armed", "waiting", "paused"):
            return ""
        if result.get("auto_continue") is not None or not self.stored_id:
            return ""
        home = self._omh_home()
        end = read_turn_end(home, self.stored_id) if home is not None else None
        if end == TURN_STOPPED:
            return ""
        if end == TURN_INTERRUPTED:
            return RESUME_WHY_INTERRUPTED
        found = self.read_waiting_run(self.environ.get("OMH_HOME") or None, self.environ.get("HERMES_HOME") or None,
                                      self.stored_id)
        return resume_run_why(*found) if found is not None else ""

    def _say_work_left(self, result: Mapping[str, Any]) -> None:
        """A session `omh` reopened for an update (`UPDATED_ENV`): the person asked for the update, not for a turn, so
        what a resume would go on with is only said. A `continue` already armed held that restart back
        (`_relaunch_hold`), so none is lost here."""
        why = self._resume_evidence(result)
        if why and not self._busy():
            self.transcript.add_notice(RESUME_NOT_SENT_NOTICE.format(why=why), NOTICE_WARN)
            self.dirty = True

    def _offer_resume_continue(self, result: Mapping[str, Any]) -> None:
        """A session just resumed with work left (`_resume_evidence`) goes on by itself, as a turn Hermes interrupted
        does (`_auto_continue_when_due`): the row says why, and Esc in the wait cancels it. Held, with no row, by what
        holds that one (a draft, a queued line, an open question, the AUTO_CONTINUE_LIMIT) and by a turn running
        (the resume's `running`: its own turn still going, or another client's)."""
        if self._busy() or self._switching() or not self.sid or self.auto_continues >= AUTO_CONTINUE_LIMIT \
                or self._auto_continue_held():
            return
        why = self._resume_evidence(result)
        if not why:
            return
        self.auto_continue = (self.stored_id, self.clock() + AUTO_CONTINUE_SECONDS)
        self.transcript.add_notice(
            RESUME_CONTINUE_NOTICE.format(why=why, seconds=f"{AUTO_CONTINUE_SECONDS:g}"), NOTICE_WARN)
        self.dirty = True

    def _drain_queue(self) -> None:
        """Send the next queued line: a prompt starts the next turn; a `!` line runs, and the one after waits for it;
        a slash command runs, and the one after waits until it is answered (`_queued_command_out`).

        Which it is comes from the entry's `shell` and `command`, never from its text. A held queue waits
        (`_hold_queue`), and so does one behind a prompt held for the default-model check (`starting`): that prompt
        starts the next turn.
        """
        if self.queued and self._switching():  # the session it was queued in is being left
            self.switch_drain_due = True
            return
        if self.queued and self.sid and not self.queue_held and not self.pending_queue.paused and self.starting is None \
                and not self._queued_command_out() and self._compression_left() is None \
                and not self._pending_setting_block():
            line = self.queued.popleft()
            self.auto_continues = 0  # a line the person queued
            if line.shell:
                self._run_shell(line.text[len(SHELL_PREFIX) :].strip(), drain_after=True, echo=line.shown)
            elif line.command is not None:
                self._run_queued_command(line.command, line.shown)
            else:
                self._start_turn(line.typed or line.text,
                                 lambda: self._submit_prompt(line.text, line.shown, queued=True, notice=line.notice,
                                                             images=line.images, typed=line.typed,
                                                             from_colon=line.from_colon),
                                 line, line.images, from_colon=line.from_colon)

    def _run_queued_command(self, invocation: SlashInvocation, echo: str) -> None:
        """Run a command the queue held, as it would have run when typed; the queue goes on once it is answered.

        A command that leaves for another session (`/new`, `/resume <id>`) takes what was queued after it there:
        those lines were sent after it, so they go where it lands, as what is sent during a switch goes
        (`switch_held`), and come back to the composer if it opens nothing.
        """
        self.queue_command_calls, self.queue_command_open = set(), True
        try:
            self._run_slash(invocation, echo=echo, drained=True)
        finally:
            self.queue_command_open = False
        if self._switching():
            for line in self.queued:
                colon = line.from_colon or (line.command is not None and line.command.from_colon)
                typed = line.typed or line.text
                self.switch_held.append(SwitchHeld(
                    line.text if colon else typed,
                    line.shown if colon else ("" if line.typed else line.shown),
                    () if (line.typed or colon) else line.chips,
                    line.images,
                    from_colon=colon,
                    is_command=line.command is not None,
                    typed=line.typed,
                    notice=line.notice,
                ))
            self.queued.clear()
        elif not self._queued_command_out():
            self._drain_unless_busy()

    def _queued_command_out(self) -> bool:
        """Whether the queued command that ran last is still out: a call it made (or one its answers, or a pick or
        an answer in what it opened, made) waits for Hermes, or a picker, a question (`/model`'s guarded-model
        confirm) or a picked rewind it opened waits for the person. Once nothing is, it is over."""
        calls = self.queue_command_calls
        if calls is None:
            return False
        if any(request_id in self.pending for request_id in calls) or self._front_picker() is not None \
                or self.picker is not None or self.rewind is not None or self.slot is not None or self.waiting_requests:
            return True
        self.queue_command_calls = None
        return False

    def _drain_after_queued_command(self) -> None:
        """The queue goes on once the queued command that ran is over (`_queued_command_out`)."""
        if self.queue_command_calls is not None and not self._queued_command_out():
            self._drain_unless_busy()

    # ── `!` shell lines ──

    def _shell_line(self, text: str, shown: str = "") -> None:
        """A `!command` the person sent: run it now, or after the running turn, as a command waits in Claude Code, or
        behind the lines queued for after the turn Hermes runs next (`hermes_next_due`).

        `shown` is the line as the composer showed it (paste chips), which the echo shows.
        """
        command = text[len(SHELL_PREFIX) :].strip()
        echo = SHELL_PREFIX + shown[len(SHELL_PREFIX) :].strip() if shown and shown != text else ""
        if not command:
            self.transcript.add_notice(SHELL_USAGE, NOTICE_WARN)
        elif self._busy() or (self.hermes_next_due is not None and self.queued and not self.queue_held):
            self.queued.append(QueuedLine(text, echo, shell=True))
        else:
            self._run_shell(command, echo=echo)

    def _run_shell(self, command: str, drain_after: bool = False, echo: str = "") -> None:
        """`shell.exec` with the command the person typed, echoed as `> !command`; its output lands under the echo.

        `echo` is the line as the composer showed it, when paste chips made it
        differ. `drain_after` sends the next queued line once Hermes answered,
        so a prompt queued behind it does not start a turn under its output;
        a turn that started while it ran keeps that line for its end.
        """
        echo = echo or f"{SHELL_PREFIX}{command}"

        def run() -> None:
            self._request(
                "shell.exec",
                {"command": command},
                lambda result: self._on_shell_result(echo, result, drain_after),
                lambda error: self._on_shell_refused(echo, error, drain_after),
            )

        self._as_command(echo, run)

    def _on_shell_result(self, echo: str, result: Mapping[str, Any], drain_after: bool) -> None:
        """What it printed (stdout, then stderr), then its exit code when it failed or printed nothing.

        A failure's printed lines are on the red band with its exit line, as a failed tool's output is.
        """
        printed = [text for text in (as_text(result.get("stdout")), as_text(result.get("stderr"))) if text.strip()]
        code = result.get("code")
        code = code if isinstance(code, int) and not isinstance(code, bool) else None
        for text in printed:
            self.transcript.add_output(text.rstrip("\n"), OUTPUT_FAILED if code != 0 else NOTICE_INFO, command=echo)
        if code != 0:
            self.transcript.add_output(f"exit {code if code is not None else '?'}", NOTICE_ERROR, command=echo)
        elif not printed:
            self.transcript.add_output("exit 0", command=echo)
        if drain_after:
            self._drain_unless_busy()

    def _on_shell_refused(self, echo: str, error: Mapping[str, Any], drain_after: bool) -> bool:
        """Hermes' own words: a refusal of a dangerous command (4005) is a warning, a timeout or failure an error."""
        level = NOTICE_WARN if error.get("code") == SHELL_REFUSED else NOTICE_ERROR
        self.transcript.add_output(plain_sentence(as_text(error.get("message"))), level, command=echo)
        if drain_after:
            self._drain_unless_busy()
        return True

    def _recall_queue(self, event: Key | Paste) -> bool:
        """Up on an empty composer takes the queued prompts back into it, one per line, up to a queued `!` line or
        command, which comes back on its own as a `!` line does.

        Each comes back as what was typed for it: a prompt a slash command
        built as that command line, a prompt plan mode wrapped as the text
        typed in plan mode. Enter then submits the composer as one text, as it
        submits anything typed: if the text starts with a slash command it
        goes as that command, whose text is everything after the slash, later
        lines included; otherwise it goes as one prompt (in plan mode as
        `/plan <text>`), with a command on any later line as plain text in it.
        A `!` line is never merged with another line, since sent as one text
        the shell would run them all: when it is next in the queue it comes
        back alone, and otherwise the prompts before it come back and it stays
        queued, with everything after it. A line sent again while the turn
        still runs joins the queue at its end.
        The composer decides again what the text it gets back shows, as for
        anything typed. So a prompt that comes back first and was a paste chip
        whose text starts with `!` comes back as it was shown, its chips chips
        again (`Composer.restore`) and the words typed beside them text (one
        chip holding its text where the queue kept no chips), and the
        composer shows a prompt, as it did when it was sent; any other
        prompt whose text starts with `!` (a refused steer's) shows as a `!`
        line, and Enter then runs it as one.
        With nothing queued Up is the composer's: it walks the input history.
        """
        if not isinstance(event, Key) or event.name != UP or self.composer.text or not self.queued or self.viewing:
            return False  # in a subagent's session main's queue is not the composer's to take
        self._take_back_queue(self.composer)
        return True

    def _take_back_queue(self, composer: Composer) -> None:
        """Put the queue's next lines into the empty `composer`, as `_recall_queue` says; the hold ends with the queue."""
        self.command_cut_in = False
        taken = [self.queued.popleft()]
        while self.queued and not taken[0].alone and not self.queued[0].alone:
            taken.append(self.queued.popleft())
        first = taken[0]
        if first.from_colon or (first.command is not None and first.command.from_colon):
            if not self.queued:
                self.queue_held = False
            if first.command is not None:
                self.transcript.add_notice(f"Cancelled queued :{first.command.text}.")
            else:
                label = (first.typed or first.shown or "").lstrip("/")
                detail = f":{label}" if label else "colon prompt"
                self.transcript.add_notice(f"Cancelled queued {detail}.")
            return
        if first.alone and first.command is not None and first.chips:  # a typed command: its chips again, as typed
            composer.restore(first.shown, first.chips, _tokens(first.images))
        elif not first.shell and not first.typed and first.shown and first.text.startswith(SHELL_PREFIX):
            # Its chips again, never a `!` line the composer would run; without them, one chip holding its text.
            if first.chips:
                composer.restore(first.shown, first.chips, _tokens(first.images))
            else:
                composer.handle(Paste(first.text))
            for line in taken[1:]:
                composer.replace(composer.caret, composer.caret, "\n" + (line.typed or line.text), _tokens(line.images))
        else:
            composer.replace(0, len(composer.text), "\n".join(line.typed or line.text for line in taken),
                             _tokens(image for line in taken for image in line.images))
        if not self.queued:
            self.queue_held = False

    # ── steering ──

    def _steer_keys_live(self) -> bool:
        """Whether the send-now key can act now: a turn runs, and no question, picked agent steer or rewind, or tell
        row takes what is sent."""
        return self._busy() and self.slot is None and (
            self.agent_steer is None and self.rewind is None and self.tell_draft is None
        )

    def _queue_head_steers(self) -> bool:
        """Whether the oldest queued line is a prompt the person typed as it is, which the send-now key can steer with.

        A queued `!` line, a slash command (one plan mode wrote included: a
        plan request must not land in a turn that can edit) and a prompt a
        command built (a skill's) wait for the turn's end, and the lines
        behind them too, so the queue keeps its order: each of those is a
        shell line, has a command or has a `typed` form. So does a prompt
        with images: a steer is text alone.
        """
        head = self.queued[0] if self.queued else None
        return head is not None and not head.shell and head.command is None and not head.typed and not head.images

    def _queue_head_sends_now(self) -> bool:
        """Whether the send-now key can send the oldest queued line now: a prompt it steers with
        (`_queue_head_steers`), or a typed prompt with images or a slash command, which cut in (`_cut_in`) as the same
        key does on a prompt with images in the composer: the turn stops and the line runs the moment it ends, as
        Claude Code's `ctrl+x ctrl+s` runs a queued `/context`. Enter queued it; the queue row says the key sends it
        now, as Claude Code's does. A queued `!` line and a prompt a command built (a skill's) still wait."""
        if self._queue_head_steers():
            return True
        head = self.queued[0] if self.queued else None
        typed_command = head is not None and head.command is not None and not head.command.for_plan_mode
        cuts_in = head is not None and not head.shell and not head.typed and (bool(head.images) or typed_command)
        return cuts_in and bool(self.sid) and self.cut_in is None and not self.command_cut_in

    def _send_queued_now(self) -> None:
        """The send-now key: the oldest queued prompt leaves the queue and goes into the running turn as a steer, or,
        with images or as a slash command, cuts in (`_cut_in`): the turn stops and the line goes when it ends.

        A steer Hermes does not take goes back to the head of the queue as
        it was (`_steer_refused`); one it took but had not read when the turn
        stopped goes back there too (`_requeue_unread_steers`).
        """
        line = self.queued.popleft()
        if line.command is not None:  # with its images too: the queue runs it as it would have (`_cut_in_command`)
            self._cut_in_command(line)
            return
        if line.images:
            self._cut_in(line.text, line.shown, line.chips, line.images)
            return
        self._steer(line.text, line)

    def _cut_in_command(self, line: QueuedLine) -> None:
        """The send-now key on a queued slash command: stop the turn and run the command first when it ends, ahead of
        the rest of the queue, as Claude Code's `ctrl+x ctrl+s` does with a queued `/context`. It runs then as the
        queue runs it (`_run_queued_command`); its row stays where it was meanwhile, at the queue's head, so Up, a
        stop or a switch treat it as any queued line. With nothing to stop after all it runs now."""
        self.queued.appendleft(line)
        if not self._busy():
            self._drain_queue()
            return
        self._interrupt()
        # Still running: the turn's end runs it (`_turn_ended`). Not (only a prompt not sent yet was stopped): the
        # queue went where any stop sends it (`_hold_queue`), the command with it.
        self.command_cut_in = self._busy()

    def _steer_or_submit(
        self, text: str, shown: str = "", chips: tuple[tuple[str, str], ...] = (), images: Sequence[Attachment] = (),
        now: bool = False,
    ) -> None:
        """Ctrl+Enter: steer the running turn with the typed text. Idle, or on a slash command or a `!` line, it is
        Enter. A line with images cannot be a steer (Hermes takes text alone into a running turn): sent with the
        send-now key itself (`now`) it cuts in (`_cut_in`); sent with Enter it queues for the turn's end.

        As for Enter, what the line is comes from what the composer showed (`shown`, paste chips unexpanded).
        """
        seen = shown or text
        typed = self._busy() and seen.strip() and parse_slash(seen) is None and not seen.startswith(SHELL_PREFIX)
        if typed and self._persistent_input(text, shown, tuple(images)):
            return
        if typed and (reason := self._pending_setting_block()):
            self._give_back(text, images)
            self.transcript.add_notice(reason, NOTICE_WARN)
            return
        if typed and not images:
            self._steer(text)
        elif typed and now and self.sid and self.agent_steer is None and self.rewind is None and self.cut_in is None:
            self._cut_in(text, shown, chips, tuple(images))
        else:
            self._submit(text, shown, chips, images=images)

    def _cut_in(self, text: str, shown: str, chips: tuple[tuple[str, str], ...], images: tuple[Attachment, ...]) -> None:
        """The send-now key on a prompt with images while a turn runs: stop that turn and send the prompt the moment
        it ends, as Hermes' own TUI does with busy input (`busy_input_mode: interrupt`).

        Hermes' redirect and steer carry text alone, and a `prompt.submit`
        with images during a turn only queues behind it, so the prompt waits
        for the turn it stopped (`_turn_ended`, `_send_cut_in`). Meanwhile it
        shows as the prompt it is, dim, above the working row, where a steer
        shows, never as a queued `⧗` row. Stopping again (Esc, `/stop`), a
        session switch or a new gateway gives it back to the composer
        (`_give_back_unsent`).
        """
        self._interrupt()
        line = QueuedLine(text, shown, chips=chips, images=images)
        if not self._busy():  # nothing ran to stop after all (only a prompt not sent yet): it goes now
            self._submit(text, shown, chips, images=images)
            return
        self.cut_in = CutIn(line, self.transcript.add_steer(
            shown or text, images=tuple(image_caption(image) for image in images),
            previews=tuple(self.previews.get(image.label) for image in images)))

    def _fold_unread_into_cut_in(self) -> None:
        """The turn a cut-in stopped ended before reading what the person sent into it earlier: those steers were
        sent before the cut-in, so they go with it, ahead of its text, in the order they were sent, as one prompt
        with its images. Their rows leave the chat, the cut-in's row stands for them, and nothing is dropped or
        put back in the queue (a cut-in never lands ahead of what was sent before it)."""
        cut = self.cut_in
        if cut is None:
            return
        held, self.hermes_queued = self.hermes_queued, []
        sent, self.sent_now = self.sent_now, []
        unread, self.unread_steers = self.unread_steers, []
        texts: dict[int, str] = {}
        for item in sent:
            texts[id(item.block)] = item.line.typed or item.line.text
        for block, line in held:
            texts[id(block)] = (line.typed or line.text) if line is not None else block.text
        for block in unread:
            if block.state == STEER_QUEUED and not block.agent:
                texts.setdefault(id(block), block.text)
        ordered = [block for block in self.transcript.held_steers() if id(block) in texts]
        if not ordered:
            return
        for block in ordered:
            self.transcript.withdraw_steer(block)
        earlier = [texts[id(block)] for block in ordered]
        line = cut.line
        text = "\n".join([*earlier, line.text])
        shown = "\n".join([*earlier, line.shown or line.text])
        self.transcript.withdraw_steer(cut.block)
        self.cut_in = CutIn(line._replace(text=text, shown=shown), self.transcript.add_steer(
            shown, images=cut.block.images, previews=cut.block.previews))

    def _send_cut_in(self) -> None:
        """The turn a cut-in stopped is over: its row leaves, and the prompt goes as Enter sends one, images too."""
        cut, self.cut_in = self.cut_in, None
        if cut is None:
            return
        self.transcript.withdraw_steer(cut.block)
        self._submit(cut.line.text, cut.line.shown, cut.line.chips, images=cut.line.images, direct=False)

    def _steer_command(self, arg: str, *, from_colon: bool = False) -> None:
        """`/steer <text>`: what Ctrl+Enter does, on any terminal. Idle, the text goes as a prompt: in place of the
        picked one when a rewind is picked, as Enter sends it."""
        if not arg:
            self.transcript.add_aside(NoticeBlock(STEER_USAGE, NOTICE_WARN))  # no echo: it must not close what runs
        elif self._busy():
            if reason := self._pending_setting_block():
                if not from_colon:
                    self._give_back(arg)
                self.transcript.add_notice(reason, NOTICE_WARN)
                return
            self._steer(arg, method="session.steer", from_colon=from_colon)  # Hermes' /steer: after the next tool call, never interrupting
        elif from_colon:
            self._send_prompt(arg, from_colon=True)
        elif self.rewind is not None:
            self._send_rewind(arg)
        else:
            self._send_typed(arg)

    def _steer(
        self, text: str, queued: QueuedLine | None = None, method: str = "session.redirect", *, from_colon: bool = False,
    ) -> None:
        """Send `text` into the running turn now. Its only callers pass what the person typed and sent; `queued` is
        the queue's line the send-now key took it from.

        The send-now key goes as `session.redirect`, as Hermes' own TUI sends
        busy input (`ui-tui/src/app/useSubmission.ts`): a `session.steer` only
        holds the text for the end of a tool batch or the next model call, so
        one sent while the model writes its final answer arrived after the
        turn, as the next prompt. An agent without redirect
        (REDIRECT_UNSUPPORTED) gets the steer instead (`_on_steer_refused`),
        and so does a redirect `rejected` while its turn still runs
        (`_on_steered`). `/steer` is Hermes' steer, sent as it is.

        A stop in the instant between Hermes taking a redirect and the
        retried request reading it clears the redirect with the turn; the row
        already reads as taken. Hermes answers no event that would tell.
        """
        if not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
            return
        sid, turn = self.sid, self.turns_ended  # `turn`: which turn it was meant for, by the turns ended before it
        # A redirect or steer can change the answer before its acknowledgement arrives.
        # A later fallback must not disqualify a different turn.
        if self.submission and self.submission.paired:
            self.submission.paired = False
            if self.agent_sync:
                self.agent_sync.discard()
        colon = from_colon or (queued is not None and queued.from_colon)
        block = self.transcript.add_steer(text, from_colon=colon)  # `↪ steer · <text>` under the live blocks, until Hermes answers
        self._send_steer(method, sid, block, queued, turn)

    def _send_steer(self, method: str, sid: str, block: SteerBlock, queued: QueuedLine | None, turn: int) -> None:
        self._request(
            method,
            {"session_id": sid, "text": block.text},
            lambda result: self._on_steered(sid, block, result, queued, turn, method),
            lambda error: self._on_steer_refused(sid, block, error, queued, turn, method),
            lambda seconds: self._on_steer_unanswered(sid, block, seconds),
            steer=block,
        )

    def _on_steered(
        self, sid: str, block: SteerBlock, result: dict[str, Any], queued: QueuedLine | None = None, turn: int = 0,
        method: str = "session.steer",
    ) -> None:
        """Hermes answered. `redirected`: the turn has the text now, read as any prompt sent (an interrupt after it
        has nothing to give back). A redirect `rejected` while its turn still runs (between a tool batch and the next
        model call) goes again as a steer, its row and turn kept. A redirect `queued` is Hermes' own next prompt
        (`hermes_queued`); a steer `queued` is held until the turn reads it (`unread_steers`, `sent_now`)."""
        status = as_text(result.get("status"))
        redirect = method == "session.redirect"
        if sid != self.sid:
            self._steer_back(block.text, from_colon=block.from_colon)
        elif status == contract.STEER_REJECTED and redirect and self._busy() and turn == self.turns_ended:
            self._send_steer("session.steer", sid, block, queued, turn)
        elif status == contract.STEER_REJECTED:
            self._steer_refused(block, STEER_REJECTED_REASON, queued, turn)
        elif turn != self.turns_ended or not self._busy():
            # A late acknowledgement belongs to the original turn. Settle its
            # row without cutting the current stream or holding its queue.
            self.transcript.steer_answered(block, STEER_TAKEN)
        elif status == contract.STEER_REDIRECTED:
            self.transcript.steer_redirected(block)
        elif redirect:
            self.transcript.steer_answered(block, STEER_QUEUED)
            self.hermes_queued.append((block, queued))
        else:
            self.transcript.steer_answered(block, STEER_QUEUED)  # held under the live blocks until read
            self.unread_steers.append(block)
            if queued is not None:  # Hermes holds it until a tool batch ends (`_track_sent_now`)
                self.sent_now.append(SentNow(queued, block))

    def _on_steer_refused(
        self, sid: str, block: SteerBlock, error: dict[str, Any], queued: QueuedLine | None = None, turn: int = 0,
        method: str = "session.steer",
    ) -> bool:
        """Hermes could not steer (an agent still starting, or one that takes no steer): the text is the next prompt.
        An unsupported redirect goes again as a steer only while its original turn is running."""
        if sid != self.sid:
            self._steer_back(block.text, from_colon=block.from_colon)
            return True
        if (method == "session.redirect" and error.get("code") == contract.REDIRECT_UNSUPPORTED
                and self._busy() and turn == self.turns_ended):
            self._send_steer("session.steer", sid, block, queued, turn)
            return True
        self._steer_refused(block, as_text(error.get("message")) or "refused", queued, turn)  # Hermes' words
        return True

    def _track_sent_now(self, event_type: str) -> None:
        """Forget a sent-now steer once the turn has read it: at the first tool that finishes after Hermes took it.
        Only a steer's `queued` answer is tracked here; a `redirected` one is settled when it comes (`_on_steered`),
        and a redirect's `queued` when the turn ends (`hermes_queued`).

        Hermes joins a held steer to the results of the tool batch running
        when it came, when that batch is finalized, and finalizes it even when
        the batch is interrupted (bf0203a794 `_finalize_tool_batch`); it drops
        the steer only when the turn stops with no batch ended after it. A
        model delta before any tool finished says nothing: that request was
        under way before the steer came.
        """
        if event_type == "tool.complete":
            self.sent_now = []
            self._settle_unread_steers(STEER_TAKEN)

    def _settle_steers_at_turn_end(self) -> bool:
        """The turn ends: a `queued` steer it stopped before reading was dropped (`_requeue_unread_steers`); one still
        unread when it ended on its own Hermes took, read before a later model call or sent as the next prompt, which
        the answer says, as `_turn_ended` comes after the reply closes. A `redirected` one was never unread."""
        if self.interrupting:
            self._fold_unread_into_cut_in()  # a cut-in takes what it stopped the turn before reading, ahead of it
            self._requeue_unread_steers()
            return False
        left_unread = bool(self.unread_steers)
        self._settle_unread_steers(STEER_TAKEN)
        return left_unread

    def _settle_unread_steers(self, state: str, outcome: str = "") -> None:
        """The steers the turn had not read say what came of them, and leave the live region at the next boundary."""
        unread, self.unread_steers = self.unread_steers, []
        for block in unread:
            if block.state == STEER_QUEUED:  # a sent-now steer requeued is settled already
                self.transcript.steer_answered(block, state, outcome)

    def _settle_hermes_queued(self) -> None:
        """The turn ended on its own (or its session was left): Hermes runs the redirects it queued as its next
        prompt."""
        held, self.hermes_queued = self.hermes_queued, []
        for block, _line in held:
            self.transcript.steer_answered(block, STEER_TAKEN)

    def _requeue_unread_steers(self) -> None:
        """The turn stopped: a sent-now steer Hermes took but had not read was dropped with it, and a redirect it
        queued as its next prompt was cleared, so its line goes back to the head of the queue, in order, its row says
        so, and a notice names how many. A typed one's row says the turn stopped before reading it."""
        held, self.hermes_queued = self.hermes_queued, []
        unread = [*self.sent_now, *(SentNow(line, block) for block, line in held if line is not None)]
        self.sent_now = []
        command = (self.queued.popleft()
                   if self.command_cut_in and self.queued and self.queued[0].command is not None else None)
        for sent in reversed(unread):
            self.queued.appendleft(sent.line)
            self.transcript.steer_answered(sent.block, STEER_REFUSED, SENT_NOW_DROPPED_OUTCOME)
        if command is not None:
            self.queued.appendleft(command)
        for block, line in held:
            if line is None:
                self.transcript.steer_answered(block, STEER_REFUSED, STEER_DROPPED_OUTCOME)
        self._settle_unread_steers(STEER_REFUSED, STEER_DROPPED_OUTCOME)
        if unread:
            count = len(unread)
            self.transcript.add_notice(SENT_NOW_DROPPED_NOTICE.format(count=count, s="" if count == 1 else "s"),
                                       NOTICE_WARN)

    def _on_steer_unanswered(self, sid: str, block: SteerBlock, seconds: float) -> None:
        """No answer in the `seconds` the call was waited for: the text comes back to the person and the row leaves.

        Hermes may have taken the steer, so its text is never sent or queued again.
        """
        if sid != self.sid:
            self._steer_back(block.text, STEER_LEFT_UNANSWERED_NOTICE.format(seconds=seconds), from_colon=block.from_colon)
        else:
            self._steer_unanswered(block, seconds)

    def _on_agent_steer_unanswered(self, sid: str, session: str, block: SteerBlock, seconds: float, owner: str = "") -> None:
        """An agent steer with no answer in `seconds`: as the main steer's, and if `sid`, the session it went to, was
        left, a notice names the agent and `session`. `owner`: the composer it was typed in, which its text goes
        back to (`_give_back_from`)."""
        if sid != self.sid:
            said = AGENT_STEER_LEFT_UNANSWERED_NOTICE.format(name=block.agent, seconds=seconds, session=session)
            self._steer_back(block.text, said, owner, from_colon=block.from_colon)
        else:
            self._steer_unanswered(block, seconds, owner)

    def _steer_unanswered(self, block: SteerBlock, seconds: float, owner: str = "") -> None:
        """A steer, the main turn's or an agent's, unanswered in the `seconds` its call was waited for: its row says
        so and its text is given back."""
        self.transcript.steer_answered(block, STEER_REFUSED, STEER_UNANSWERED_OUTCOME.format(seconds=seconds))
        if not block.from_colon:
            self._give_back_from(owner, block.text)

    def _give_back_from(self, owner: str, text: str) -> None:
        """Text not taken back to the composer it was typed in: main's draft for "", else that agent's
        (`_give_back_to_owner`)."""
        if not owner:
            self._give_back(text)
        else:
            self._give_back_to_owner(owner, text)

    def _steer_refused(self, block: SteerBlock, reason: str, queued: QueuedLine | None = None, turn: int = 0) -> None:
        """The steer says what became of its text (with Hermes' `reason`), which goes as the next prompt.

        While a turn runs it waits in the TUI's queue, as anything sent then does;
        only an idle session gets it as a prompt at once. A sent-now steer
        (`queued`) goes back to the head of the queue as the line it was, its
        wrapper and chips kept, never wrapped again by the mode now on;
        unless the turn it was meant for (`turn`, the turns ended before it was
        sent) has ended and the next has started, or is held for the
        default-model check (`starting`), a prompt sent after it:
        queued again it would run after that one, so it goes back to the
        composer, with a notice.
        """
        # A prompt held for the default-model check (`starting`) is the next turn already: as good as running.
        later = self._busy() or self.starting is not None
        if turn != self.turns_ended and later:
            self.transcript.steer_answered(
                block, STEER_REFUSED, STEER_REFUSED_OUTCOME.format(fallback=STEER_FALLBACK_COMPOSER, reason=reason)
            )
            if queued is None:
                if not block.from_colon:
                    self._give_back(block.text)
            elif not (queued.from_colon or block.from_colon or (queued.command is not None and queued.command.from_colon)):
                self._give_back(queued.text)
            self.transcript.add_aside(NoticeBlock(SENT_NOW_LATE_NOTICE, NOTICE_WARN))
            return
        if queued is not None:
            self.queued.appendleft(queued)
            fallback = STEER_FALLBACK_HEAD if later or self.queue_held else STEER_FALLBACK_SENT
            self.transcript.steer_answered(block, STEER_REFUSED, STEER_REFUSED_OUTCOME.format(fallback=fallback, reason=reason))
            if not later:
                self._drain_queue()
            return
        fallback = STEER_FALLBACK_QUEUED if self._busy() else STEER_FALLBACK_SENT
        self.transcript.steer_answered(block, STEER_REFUSED, STEER_REFUSED_OUTCOME.format(fallback=fallback, reason=reason))
        if block.from_colon:
            self._send_prompt(block.text, from_colon=True)
        else:
            self._send_typed(block.text)

    def _steer_back(
        self, text: str, notice: str = STEER_LEFT_NOTICE, owner: str = "", *, from_colon: bool = False,
    ) -> None:
        """A steer settled after its session was left: the text returns to the person, never to the live session."""
        if not from_colon:
            self._give_back_from(owner, text)
        self.transcript.add_aside(NoticeBlock(notice, NOTICE_WARN))

    def _draft(self) -> Composer:
        """The person's draft: the composer, or the one set aside while a question has a composer of its own.

        Text that arrives on its own (a steer given back, a drop's answer, an
        image's remainder, a command's prefill) goes here, never into an
        answer to Hermes.
        """
        if self.viewing is not None and self.viewing.main_draft is not None:
            return self.viewing.main_draft  # a subagent's session is on screen: main's draft is the one set aside
        return self._screen_draft()

    def _screen_draft(self) -> Composer:
        """The draft of the screen shown (main's, or a subagent view's own): the composer, or the one set aside while a
        question or a tell row has a composer of its own."""
        if self.tell_draft is not None:
            return self.tell_draft
        return self.slot_draft if self.slot_draft is not None else self.composer

    def _give_back(self, text: str, images: Sequence[Attachment] = (), into: Composer | None = None) -> None:
        """A steer's text back to the person, never into an answer to Hermes: on a line of its own after the draft
        (`_draft`, or `into`), its `images` tokens again. Its paste chips stay, and so does its caret while the draft
        is not drawn."""
        draft = into if into is not None else self._draft()
        caret, end = draft.caret, len(draft.text)
        draft.replace(end, end, f"\n{text}" if draft.text else text, _tokens(images))
        if draft is not self.composer or self._composer_hidden():
            draft.caret = caret  # a hidden draft comes back as the person left it, the text after its end

    # ── slash commands ──

    def _run_slash(
        self, invocation: SlashInvocation, depth: int = 0, echo: str = "", drained: bool = False,
        chips: tuple[tuple[str, str], ...] = (),
    ) -> None:
        """Run a slash command; one the person typed is echoed first, and stays open while its calls are out.

        Everything it says while open (a notice, its output) lands under the
        echo, which is `echo` when paste chips made the line shown differ. A
        command plan mode wrote around a prompt is no command the person ran,
        and an alias's target runs under the alias's echo.

        Sent while a turn runs (`_queue_waits`), it waits in the queue as a
        prompt does, whatever Hermes' busy mode, and runs in order once the
        turn ends (`drained`: the queue runs it now); only the commands
        `runs_during_turn` names run at once. A queued one keeps the paste
        `chips` in `echo` for Up.
        """
        if not depth and not drained and not runs_during_turn(invocation) and self._queue_waits():
            images = tuple(img for img in invocation.images if isinstance(img, Attachment))
            self.queued.append(QueuedLine(
                invocation.typed, echo or invocation.shown, chips=tuple(chips),
                images=images, command=invocation, from_colon=invocation.from_colon,
            ))
            return
        command = invocation.command
        echoed = command is None or (command.echo and (bool(invocation.arg) or command.echo_bare))
        if depth or invocation.for_plan_mode or not echoed:
            self._route_slash(invocation, depth)
            return
        self._as_command(echo or f"/{invocation.text}", lambda: self._route_slash(invocation, depth))

    def _as_command(self, echo: str, run: Callable[[], None]) -> None:
        """Echo `echo` and run `run` as that command: its calls keep the echo open until they are answered."""
        transcript = self.transcript
        outer = transcript.command
        block = transcript.add_command(echo)
        try:
            run()
        finally:
            transcript.command = outer
        if not any(pending.command is block for pending in self.pending.values()):
            transcript.close_command(block)

    def _workflow_conflict(self, invocation: SlashInvocation) -> bool:
        """A user or plugin command at the skill's name would run first. Never select it by shortcut."""
        target = invocation.workflow
        if not target or not any(name.lstrip("/").lower() == target for _, names in self.catalog_categories
                                 for name in names):
            return False
        self.transcript.add_notice(
            f"/{invocation.name} cannot start this workflow. Another Hermes command uses /{target}.", NOTICE_WARN)
        self._keep_images(invocation.images, f"/{invocation.name}")
        return True

    def _route_slash(self, invocation: SlashInvocation, depth: int) -> None:
        if self._workflow_conflict(invocation):
            return
        command = invocation.command
        if command is not None and command.route == RENAMED:
            self._route_slash(SlashInvocation(command.target, invocation.arg, None, rewind=invocation.rewind,
                                              images=invocation.images, from_colon=invocation.from_colon,
                                              approved_draft=invocation.approved_draft), depth)
            return
        if command is not None and command.route in (LOCAL, HERMES, DROPPED) or not self.sid:
            if command is not None and command.route == LOCAL:
                if command.name == "persistent":
                    self._persistent_slash(invocation.typed, invocation.images, depth)
                elif command.name == "sessions" and not invocation.arg:
                    self._profile_sessions(from_colon=invocation.from_colon)
                elif command.name == "sessions":
                    self._sessions(invocation.arg, from_colon=invocation.from_colon)
                elif command.name == "new":
                    self._new_session(invocation.arg, from_colon=invocation.from_colon)
                elif command.name == "rewind":
                    self._rewind(invocation.arg, from_colon=invocation.from_colon)
                elif command.name == "quit":
                    self._quit(invocation.arg, from_colon=invocation.from_colon)
                elif command.name == "steer":
                    self._steer_command(invocation.arg, from_colon=invocation.from_colon)
                elif command.name == "model":
                    self._model(invocation.arg, from_colon=invocation.from_colon,
                                approved_draft=invocation.approved_draft)
                elif command.name == "reasoning":
                    self._reasoning_command(invocation.arg, from_colon=invocation.from_colon,
                                            approved_draft=invocation.approved_draft)
                elif command.name == "export":
                    self._export(invocation.arg, from_colon=invocation.from_colon,
                                 approved_draft=invocation.approved_draft)
                elif command.name == "gateway":
                    self._gateway_command(invocation.arg, from_colon=invocation.from_colon,
                                          approved_draft=invocation.approved_draft)
                elif command.name == "topup":
                    self._topup(invocation.arg, from_colon=invocation.from_colon,
                                approved_draft=invocation.approved_draft)
                else:
                    self._local_handlers()[command.name](invocation.arg)
            elif command is not None and command.route == HERMES:
                self.transcript.add_notice(hermes_notice(command))
            elif command is not None and command.route == DROPPED:
                self.transcript.add_notice(dropped_notice(command))
            else:
                self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
            self._keep_images(invocation.images, f"/{invocation.name}")  # none of these sends a prompt
        else:
            lowered = invocation.name.lower()
            if (
                invocation.from_colon
                and invocation.approved_draft is None
                and lowered in COLON_MUTATING_DRAFT_COMMANDS
                and self._live_draft_nonempty()
            ):
                questions = {
                    "branch": ("Leave the current session with an unsent draft and branch?", "Branch session"),
                    "undo": ("Undo the last turn and replace the current draft?", "Undo and replace"),
                    "retry": ("Retry the last turn? This mutates the session.", "Retry turn"),
                }
                question, proceed_choice = questions[lowered]
                self._confirm_draft_effect(
                    question,
                    proceed_choice,
                    lambda _draft, approved: self._route_slash(replace(invocation, approved_draft=approved), depth),
                )
                return
            compressing = lowered in COMPRESS_COMMANDS
            preview = bool(COMPRESS_PREVIEW_FLAGS & {word.lower() for word in invocation.arg.split()})
            held = not compressing and self._compression_left() is not None
            if held and self.shared_gateway:  # the stdio entry refuses a turn-back as busy instead
                self.transcript.add_notice(COMPRESSION_HELD_NOTICE.format(name=invocation.name))
            echo = self.transcript.command
            if lowered == "stop" and self._busy():
                self.stop_asked = True  # the turn it interrupts ends `interrupted`: the person's stop
                self.command_cut_in = False  # the queue waits for the person, a cut-in command with it
                self._note_turn(TURN_STOPPED)
            sid = self.sid
            session_gen = self._session_generation
            wire = f"{invocation.workflow} {invocation.arg}" if invocation.workflow else invocation.text
            self._request(
                "slash.exec",
                {"command": wire, "session_id": sid},
                lambda result: self._on_slash_result(invocation, result, depth, sid, session_gen=session_gen),
                lambda error: self._on_slash_refused(invocation, error, depth, sid, session_gen=session_gen),
                (lambda seconds: self._compress_unanswered(echo, seconds)) if compressing else None,
                seconds=COMPRESS_ANSWER_SECONDS if compressing else None,
                compressing=compressing and not preview,
            )

    def _compression_left(self) -> float | None:
        """The seconds left on the latest `/compress` this TUI sent and still waits on; None when none is out.

        Hermes' shared gateway serves a connection's calls one at a time and
        runs `/compress` inline, so a call sent meanwhile (a command, its
        `command.dispatch` fallback, a prompt, an interrupt) is answered only
        once the compression ends: it gets this much more, and an answer that
        still comes (/undo's draft, /retry's prompt) is shown rather than
        dropped while Hermes acts on it anyway."""
        ends = [call.expires_at for call in self.pending.values() if call.compressing]
        return float(math.ceil(max(0.0, max(ends) - self.clock()))) if ends else None

    def _compression_settled(self, call: _Pending) -> None:
        """A `/compress` call was answered (or refused, or given up on): once no other is out, the prompts queued
        while it ran go on by themselves, the oldest first, as after a turn."""
        if call.compressing and self._compression_left() is None:
            self._drain_unless_busy()

    def _compressing_since(self) -> float | None:
        """When the earliest `/compress` this TUI still waits on was sent, while no turn runs; None otherwise.

        The tail then draws a working row of its own for it (`_tail`), its
        clock counting from this, until the report or the unanswered notice
        lands. `_busy` stays False for it, so a prompt
        still goes out as it did."""
        if self._busy():
            return None
        sent = [call.expires_at - call.seconds for call in self.pending.values() if call.compressing]
        return min(sent) if sent else None

    def _compress_unanswered(self, echo: CommandBlock | None, seconds: float) -> None:
        """A `/compress` unanswered in the `seconds` it was waited for (more than `COMPRESS_ANSWER_SECONDS` when it
        was sent behind another one): said under its echo, and nothing is sent again."""
        with self._for_command(echo):
            self.transcript.add_notice(COMPRESS_UNANSWERED_NOTICE.format(seconds=seconds), NOTICE_WARN)

    def _on_slash_refused(
        self, invocation: SlashInvocation, error: dict[str, Any], depth: int, sid: str, *, session_gen: int | None = None,
    ) -> bool:
        """`slash.exec` refusing a command `command.dispatch` owns (4018) falls back to it, as Ink does, in the
        session `sid` it ran in: once the person has left it, nothing is asked.

        A shared gateway runs no `/model` through `slash.exec`: one with a flag
        it does not take from a session is refused there, in `/model`'s own words.
        """
        if invocation.name.lower() == "model" and refusal_reason(error) == "unsupported_command":
            self.transcript.add_notice(MODEL_OPTIONS_REFUSED, NOTICE_ERROR)
            self._keep_images(invocation.images, f"/{invocation.name}")
            return True
        data = error.get("data")
        field = data.get("field") if isinstance(data, Mapping) else None
        if refusal_reason(error) == "session_busy" and field == COMPRESSION_FIELD:
            self.transcript.add_notice(COMPRESSION_BUSY_NOTICE.format(name=invocation.name), NOTICE_WARN)
            self._keep_images(invocation.images, f"/{invocation.name}")
            return True
        if error.get("code") != contract.NOT_MINE:
            self._keep_images(invocation.images, f"/{invocation.name}")
            return False
        if self._slash_left(invocation, sid, session_gen=session_gen):
            self._keep_images(invocation.images, f"/{invocation.name}")
            return True
        if self._workflow_conflict(invocation):  # a catalog refresh may have arrived since slash.exec
            return True
        self._request(
            "command.dispatch",
            {"name": invocation.workflow or invocation.name, "arg": invocation.arg, "session_id": sid},
            lambda result: self._on_dispatch(invocation, result, depth, sid, session_gen=session_gen),
        )
        return True

    def _side_answer(self, kind: str, payload: Mapping[str, Any], origin: str = "") -> None:
        """A `/bg` or `/btw` answer, its lines kept and each made safe to show; one for a session other than this one
        (started there before a switch) names that session."""
        self.side_tasks.pop(as_text(payload.get(contract.SIDE_ANSWER_TASK)), None)
        text = "\n".join(clean_text(line) for line in as_text(payload.get(contract.SIDE_ANSWER_TEXT)).splitlines())
        text = text.strip()
        if text:
            line = side_answer_line(kind, payload, text)
            self.transcript.add_aside(NoticeBlock(SIDE_ANSWER_ELSEWHERE.format(session=origin, line=line) if origin
                                                  else line))

    def _topup(
        self, arg: str, *, from_colon: bool = False, approved_draft: tuple[str, int, object] | None = None,
    ) -> None:
        """Hermes' /topup: the balance and the portal link on a shared gateway, where it is a read. Hermes' stdio
        entry runs it in its CLI worker, whose top-up menus are interactive, so there it is Hermes' own terminal's."""
        if self.shared_gateway:
            self._route_slash(
                SlashInvocation("topup", arg, None, from_colon=from_colon, approved_draft=approved_draft), 0,
            )
        else:
            self.transcript.add_notice(hermes_notice(SlashCommand("topup", HERMES, "")))

    def _slash_left(self, invocation: SlashInvocation, sid: str, *, session_gen: int | None = None) -> bool:
        """Whether the person left `sid`, where `invocation` ran, before its answer: then what it returned does nothing
        here (no prompt, no draft, no alias, no branch), and a notice says so. Output is still shown, plain or an
        `exec`'s (`_on_dispatch`), under the echo repeated in the session now live."""
        if sid == self.sid and (session_gen is None or session_gen == self._session_generation):
            return False
        with self._for_command(None):  # the echo it was answered under is the left session's
            self.transcript.add_aside(NoticeBlock(SLASH_LEFT_NOTICE.format(name=invocation.name), NOTICE_WARN))
        return True

    def _on_slash_result(
        self, invocation: SlashInvocation, result: dict[str, Any], depth: int, sid: str, *, session_gen: int | None = None,
    ) -> None:
        if result.get("type"):
            self._on_dispatch(invocation, result, depth, sid, session_gen=session_gen)
            return
        body = as_text(result.get("output")) or f"/{invocation.name}: no output"
        warning = as_text(result.get("warning"))
        self._show_output(f"/{invocation.text}", f"warning: {warning}\n{body}" if warning else body,
                          level=_reply_level(invocation))
        self._keep_images(invocation.images, f"/{invocation.name}")  # it printed: no prompt took them

    def _on_dispatch(
        self,
        invocation: SlashInvocation,
        result: dict[str, Any],
        depth: int,
        sid: str | None = None,
        *,
        session_gen: int | None = None,
    ) -> None:
        """What `command.dispatch` (or `slash.exec`) made of a command run in session `sid` (None: this one): the
        prompt it sends takes the invocation's images; any other outcome gives their tokens back (`_keep_images`).

        Answered after the person left `sid`, output is shown as ever and a
        side task stays that session's; nothing else it returned runs here
        (`_slash_left`)."""
        sid = self.sid if sid is None else sid
        stale = sid != self.sid or (session_gen is not None and session_gen != self._session_generation)
        kind = as_text(result.get("type"))
        if kind in ("exec", "plugin"):
            self._show_output(f"/{invocation.text}", as_text(result.get("output")) or "(no output)",
                              level=_reply_level(invocation))
            self._keep_images(invocation.images, f"/{invocation.name}")
            task = as_text(result.get(contract.SIDE_ANSWER_TASK))
            if task and sid:
                self.side_tasks[task] = sid
            child = as_text(result.get(BRANCHED_SESSION))
            # /branch made a new session: the TUI goes there, as Ink does, unless the person left the one it ran in.
            if child and self.sid and not self._slash_left(invocation, sid, session_gen=session_gen):
                notice_text = BRANCHED_NOTICE.format(parent=self.stored_id)
                if (
                    invocation.from_colon
                    and self._live_draft_nonempty()
                    and invocation.approved_draft != (self.sid, self._session_generation, self._draft_version(self._draft()))
                ):
                    self._confirm_draft_effect(
                        "Leave the current session with an unsent draft?",
                        "Switch session",
                        lambda _draft, _approved: self._switch_session(child, notice_text),
                    )
                else:
                    self._switch_session(child, notice_text)
            return
        if stale:
            other = as_text(result.get("output")) or as_text(result.get("display"))
            if other and kind not in SLASH_ACTING_KINDS:
                self._show_output(f"/{invocation.text}", other, level=_reply_level(invocation))
            else:
                self._slash_left(invocation, sid, session_gen=session_gen)
            self._keep_images(invocation.images, f"/{invocation.name}")
            return
        if kind == "alias":
            target = as_text(result.get("target")).lstrip("/")
            aliased = parse_slash(f"/{target} {invocation.arg}") if target and depth == 0 else None
            if aliased is not None:
                self._run_slash(
                    replace(
                        aliased,
                        rewind=invocation.rewind,
                        images=invocation.images,
                        from_colon=invocation.from_colon,
                        approved_draft=invocation.approved_draft,
                    ),
                    depth + 1,
                )
            else:
                self.transcript.add_notice(f"/{invocation.name}: the alias did not resolve.", NOTICE_WARN)
                self._keep_images(invocation.images, f"/{invocation.name}")
            return
        notice = as_text(result.get("notice")).strip()
        message = as_text(result.get("message"))
        display = as_text(result.get("display")).strip()
        if invocation.workflow and kind == "skill":
            display = self.transcript.command.command if self.transcript.command is not None else invocation.typed
        sends = kind in ("send", "skill") and bool(message.strip())
        shows_command = kind == "skill" or bool(display)  # a built-in's bare send (/plan, /retry) shows what it sends
        echo = self.transcript.withdraw_command() if sends and shows_command and self.sid else None
        rewinds = sends and invocation.rewind is not None and invocation.rewind is self.rewind  # the pick it went with
        if invocation.name.lower() in TURN_BACK_COMMANDS:  # Hermes lowercases a name before it routes it: /Retry too
            # An answer means Hermes' /retry or /undo took the last turn(s) back already, so a pick (the one it went
            # with, or one made while it was out) or an open picker names the session as it was before: both go, and
            # what it answers goes plain (/retry's prompt, /undo's draft), as without a rewind.
            if self.rewind is not None or self.rewind_picker is not None:
                self.transcript.add_notice(REWIND_TURN_BACK_NOTICE.format(name=invocation.name))
            rewinds, self.rewind, self.rewind_picker = False, None, None
        if echo is not None or rewinds:
            # One row for the skill the person ran: the prompt's, with Hermes' `display` for it (`/name arg`) or else
            # the echo's text, never the skill body sent; the dispatch's notice goes under it. The prompt is then the
            # person's, as a typed one is: its call is not the echo's. Sent with a rewind picked, it goes in place
            # of the picked prompt, as a typed one then does, and the screen restarts at the cut with it.
            with self._for_command(None):
                shown = display or (echo.command if echo is not None else invocation.shown)
                if rewinds:
                    self._send_rewind(message, shown, typed=invocation.typed, notice=notice, images=invocation.images,
                                      from_colon=invocation.from_colon)
                else:
                    self._send_prompt(message, shown, typed=invocation.typed, notice=notice, images=invocation.images,
                                      from_colon=invocation.from_colon)
            return
        if notice:
            self.transcript.add_notice(notice)
        if sends:
            shown = display or invocation.shown
            self._send_prompt(message, shown, typed=invocation.typed, images=invocation.images,
                              from_colon=invocation.from_colon)
            return
        if kind in ("send", "skill"):
            self.transcript.add_notice(f"/{invocation.name}: empty message", NOTICE_WARN)
        elif kind == "prefill":
            if message:
                draft = self._draft()
                if (
                    invocation.from_colon
                    and self._live_draft_nonempty(draft)
                    and invocation.approved_draft != (self.sid, self._session_generation, self._draft_version(draft))
                ):
                    def apply_prefill(target_draft: Composer, _approved: tuple[str, int, object]) -> None:
                        self._keep_draft(target_draft, message)
                        target_draft.replace(0, len(target_draft.text), message)

                    self._confirm_draft_effect(
                        f"Replace the current draft with /{invocation.name}?",
                        "Replace draft",
                        apply_prefill,
                        draft=draft,
                    )
                else:
                    self._keep_draft(draft, message)
                    draft.replace(0, len(draft.text), message)
        else:
            other = as_text(result.get("output")) or as_text(result.get("display"))
            if other:
                self._show_output(f"/{invocation.text}", other, level=_reply_level(invocation))
        self._keep_images(invocation.images, f"/{invocation.name}")  # after a prefill, so it keeps them

    def _show_output(self, command: str, text: str, whole: bool = False, level: str = NOTICE_INFO) -> None:
        """A command's output, in the transcript under its echo (`command` repeats the echo once it has closed).

        However long it is: a long one shows its first rows and a count of the
        rest, which /history shows, unless `whole`. The pager opens only when
        the person asks for one, so output answered while a view has the
        alternate screen waits in the transcript until they leave it.
        """
        self.transcript.add_output(text, level, command=command, whole=whole)

    def _agent_location(self):
        """The homes and folder both agents share here; None while the session's folder is not on this machine."""
        from ..paths import OmhPaths

        home, hermes = self._omh_home(), self.environ.get("HERMES_HOME")
        cwd = self.session_cwd or self.transcript.cwd or self.environ.get("HERMES_TUI_CWD") or ""
        if not home or not hermes or not os.path.isabs(cwd) or not os.path.isdir(cwd):
            return None
        return OmhPaths(home, Path(hermes)), Path(cwd)

    def _receive_agent_handoff(self) -> bool:
        marker = self.environ.get(SESSION_FILE_ENV)
        if not marker or not os.path.lexists(Path(marker).with_name("agent-handoff")):
            return False
        from .agent_switch import AgentError, arrival

        try:
            location = self._agent_location()
            link = arrival(Path(marker), *location, self.stored_id) if location else None
        except AgentError as error:
            self.transcript.add_notice(str(error), NOTICE_WARN)
            return True
        if link is None:
            self.transcript.add_notice("Agent destination changed. No context transferred.", NOTICE_WARN)
            return True
        problem = link.pair(self.stored_id, link.agy) if link.agy else ""
        self._agent_left("Switched to Hermes", link, problem)
        return True

    def _close_agent_sync(self) -> None:
        if self.agent_sync:
            self.agent_sync.close()
            self.agent_sync = None

    def _sync_here(self) -> bool:
        if self.agent_sync:
            link = self.agent_sync.link
            if self.stored_id == link.hermes and self._agent_location() == (link.paths, link.cwd):
                return True
            self._close_agent_sync()
        return False

    def _agent_left(self, said: str, link: Link, problem: str = "") -> None:
        """Say where the person is after agy, and offer its messages for review; nothing is sent."""
        from .agent_switch import offer

        if link.account != "main":
            said += f" · /antigravity {link.account} to return"
        if link.detached:
            said += " · original pairing unchanged"
        elif link.agy:
            said += f" · linked to Antigravity {link.agy}"
        self.transcript.add_notice(said)
        if problem:
            self.transcript.add_notice(problem, NOTICE_WARN)
        self.agent_context = link.context
        self._close_agent_sync()
        if link.sync and link.agy and not problem:
            from .agent_sync import ERRORS, NOTICE, Sync

            self.agent_sync = Sync(link, 'hermes')
            try:
                self.agent_sync.open()
                if self.agent_sync.paused:
                    self.transcript.add_notice('Sync paused for this pair. Use /sync resume or /sync off.')
                else:
                    self.agent_sync.current()
                    self.transcript.add_notice('Sync active · changes join your next message. /antigravity sync off to stop.')
                    from .agent_runtime import AgentRuntime

                    if handoff := AgentRuntime('hermes', link.paths, link.cwd).prepare(self.agent_sync):
                        self.transcript.add_notice(handoff[0] + ' · /sync handoff to review')
                    if self.agent_context:
                        self.transcript.add_notice(offer('Antigravity'))
            except ERRORS:
                self._close_agent_sync()
                self.transcript.add_notice(NOTICE, NOTICE_WARN)
        elif self.agent_context:
            self.transcript.add_notice(offer("Antigravity"))
        if link.workflow:
            from .antigravity_work import workflow

            if (not workflow(link.workflow) or problem or self._agent_location() != (link.paths, link.cwd)
                    or (link.hermes and link.hermes != self.stored_id) or self._relaunch_hold() is not None
                    or self._draft().images or self._draft().text or self.viewing is not None):
                self.transcript.add_notice("Hermes destination busy or changed. No workflow staged.", NOTICE_WARN)
            else:
                self._give_back(link.workflow)
                self.agent_input_changed = True
                self.transcript.add_notice("Workflow draft only. Review and press Enter in Hermes to run it.")

    def _runtime_command(self, name: str, arg: str) -> None:
        from .agent_runtime import AgentRuntime

        location = self._agent_location()
        if not location or self.viewing is not None:
            self.transcript.add_notice('Use this control in the main chat with a local workspace.', NOTICE_WARN)
            return
        runtime = AgentRuntime('hermes', *location)
        if name == '/defaults':
            def apply(key: str, value: str) -> None:
                if key == 'model':
                    self._switch_model(value)
                else:
                    self._effort_command(value)

            effort = self.effort_shown
            lines = runtime.defaults(arg, {'model': self.model, 'thought_level': '' if effort == EFFORT_DEFAULT else effort}, apply)
        elif name == '/sync' and arg == 'off':
            self._close_agent_sync()
            lines = ['Sync off. Stored checkpoints remain private to this pair.']
        else:
            lines = runtime.report(self.agent_sync if self._sync_here() else None, name, arg)
        if lines:
            self._show_output(name, '\n'.join(lines), whole=True)

    def _antigravity(self, arg: str, *, keep_draft: bool = False) -> None:
        from .antigravity_accounts import MAIN, names, valid_name
        from .antigravity_session import AgentError

        arg = arg.strip()
        if arg == 'sync off':
            self._close_agent_sync()
            self.transcript.add_notice('Sync off. Stored checkpoints remain private to this pair.')
            return
        if arg == "accounts":
            try:
                self.transcript.add_notice("Local folders (not sign-in status): " + ", ".join(names()) +
                                           ". Use /antigravity NAME to open one or sign in.")
            except AgentError as error:
                self.transcript.add_notice(str(error), NOTICE_WARN)
            return
        if arg not in ("", "context") and not valid_name(arg):
            self.transcript.add_notice("Use /antigravity [name], /antigravity accounts or /antigravity context. Nothing sent.")
            return
        if (self.viewing is not None or self._relaunch_hold(keep_draft=keep_draft) is not None
                or (self._draft().images and not keep_draft) or (keep_draft and self._pending_setting_block())):
            self.transcript.add_notice("Use /antigravity at an idle main prompt with no queued work or draft.", NOTICE_WARN)
            return
        if arg == "context":
            if self.agent_context:
                self._give_back(self.agent_context)
                self.agent_input_changed = True
                self.transcript.add_notice("Draft only. Review, edit and add your request before sending.")
            else:
                self.transcript.add_notice("No Antigravity messages to quote yet.")
            return
        from .agent_switch import for_hermes
        from .antigravity import visit

        location = self._agent_location()
        if not location:
            self.transcript.add_notice("This session's folder is not on this machine, so agy cannot open it.", NOTICE_WARN)
            return
        self.agent_input_changed = True
        if self.decoder.holding or self.decoder.paste_pending:
            # Keep a partial paste with its original decoder, not the tool offer.
            self.transcript.add_notice("Input still arriving. Try /antigravity again after the paste.", NOTICE_WARN)
            return
        self._set_mouse(False)
        self.selection.forget()
        self.region.clear(self.size[1])
        try:
            link = for_hermes(*location, self.stored_id, self.transcript, account=arg or MAIN)
            link.effort = self.effort_shown
            link.drafts = self.agent_drafts
            draft = self._draft()
            link.vim = draft.vim
            link.capabilities = self.agent_capabilities
            link.pending_count = getattr(self.client, 'pending_count', None)
            link.hermes_draft = bool(draft.text or draft.images or draft.history_index is not None)
            link.timestamps = self._timestamps_shown()
            link.wallpaper = self._wallpaper_shown()
            link.look, link.light, link.motion = self._shown_look(), self._ground_light(), self.motion
            self._close_agent_sync()
            if visit(self.terminal, link):
                self._agent_left("Back in Hermes", link)
        except AgentError as error:
            self.transcript.add_notice(str(error), NOTICE_WARN)
        finally:
            self._take_size()
            self.region = self._new_region()
            self.dirty = True

    def _local_handlers(self) -> dict[str, Callable[[str], None]]:
        return {
            "antigravity": self._antigravity,
            "workspace": lambda arg: self._runtime_command('/workspace', arg),
            "sync": lambda arg: self._runtime_command('/sync', arg),
            "defaults": lambda arg: self._runtime_command('/defaults', arg),
            "help": self._help,
            "keys": self._keys,
            "whats-new": self._whats_new_command,
            "quit": self._quit,
            "new": self._new_session,
            "redraw": self._redraw,
            "history": self._history,
            "rewind": self._rewind,
            "todos": self._todos,
            "model": self._model,
            "export": self._export,
            "details": self._details,
            "queue": self._show_queue,
            "steer": self._steer_command,
            "effort": self._effort_command,
            "reasoning": self._reasoning_command,
            "yolo": self._yolo_command,
            "logs": self._logs,
            "diff": self._diff,
            "dag": self._dag,
            "places": self._places_link,
            "inbox": lambda _arg: self._open_places("inbox"),
            "signals": lambda _arg: self._open_places("signals"),
            "artifacts": lambda _arg: self._open_places("artifacts"),
            "bots": self._bots,
            "watches": self._watches,
            "kanban": self._kanban,
            "copy": self._copy,
            "theme": self._theme,
            "wallpaper": self._wallpaper_command,
            "timestamps": self._timestamps_command,
            "omh-model": self._omh_model,
            "reload-skills": self._reload_skills,
            "topup": self._topup,
            "gateway": self._gateway_command,
            "sessions": self._sessions,
            "image": self._image,
            "paste": self._paste,
        }

    def _help(self, arg: str) -> None:
        """The TUI's commands, Hermes' by category, how many skill commands there are and, in Hermes' words, which
        skills a built-in command's name takes; paged when long."""
        local = MENU_COMMANDS
        width = max(len(command.name) for command in local)
        rows = ["OMH TUI commands:"]
        rows += [f"/{command.name:<{width}} {command.summary}" for command in local]
        if self.catalog_categories:
            rows.append("Hermes commands:")
            rows += [f"  {category}: {' '.join(names)}" for category, names in self.catalog_categories]
        else:
            rows.append("Hermes commands: none listed.")
        rows.append(CLASSIC_HELP.format(names=" ".join(f"/{c.name}" for c in COMMANDS if c.route == CLASSIC)))
        if self.skill_count:
            rows.append(SKILL_COMMANDS_NOTE.format(count=self.skill_count))
        if self.catalog_collisions:
            rows.append(COLLISION_NOTES_HEADING)
            rows += [f"  {note}" for note in self.catalog_collisions]
        rows.append(YOLO_NOTE)
        rows.append(BUSY_HELP)
        rows.append(HELP_KEYS)
        rows.append(BARE_HERMES_NOTE)
        if self.terminal.size()[0] < 80:
            telemetry = self._telemetry_detail()
            if telemetry:
                rows.append(telemetry)
        self._show_output("/help", "\n".join(rows), whole=True)

    def _telemetry_detail(self) -> str:
        """Full session telemetry for narrow terminals where the bottom line hides or compacts fields."""
        parts: list[str] = []
        if self.model:
            parts.append(f"model {self.model}")
        if self.context_percent is not None:
            ctx = f"ctx {self.context_percent:.0f}%"
            if self.context_used is not None and self.context_max is not None:
                ctx += f" ({compact_count(self.context_used)}/{compact_count(self.context_max)})"
            parts.append(ctx)
        if self.effort_shown:
            parts.append(effort_words(self.effort_shown))
        if self.approvals_off:
            parts.append("approvals off (accept all)")
        if self.plan_mode:
            parts.append("plan mode on")
        return "Session: " + " · ".join(parts) if parts else ""

    def _whats_new_command(self, arg: str) -> None:
        """`/whats-new`: this version's What's new under the echo, whenever it is asked for."""
        text = whats_new_text(__version__)
        if text:
            self._show_output("/whats-new", text, whole=True)
        else:
            self.transcript.add_notice(WHATS_NEW_NONE_NOTICE.format(version=__version__))

    def _reload_skills(self, arg: str) -> None:
        """Hermes re-scans its skills for this session, then the catalog is read again, as Ink's /reload-skills does.

        Runs here rather than through `slash.exec`: Hermes runs those in a
        separate per-session worker process, and only the gateway's own
        `skills.reload` clears the skill commands `command.dispatch` reads.
        """
        if not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
            return
        self._request("skills.reload", {"session_id": self.sid}, self._on_skills_reloaded, self._on_reload_refused)

    def _on_skills_reloaded(self, result: dict[str, Any]) -> None:
        self._show_output("/reload-skills", as_text(result.get("output")) or "Skills reloaded.")
        self._refresh_catalog()

    def _on_reload_refused(self, error: dict[str, Any]) -> bool:
        """A refused rescan, drift included (`contract.OPTIONAL_METHODS`): a notice, and the session goes on."""
        message = as_text(error.get("message")) or "refused"
        self.transcript.add_notice(RELOAD_REFUSED_NOTICE.format(code=error.get("code"), message=message), NOTICE_WARN)
        return True

    def _guide_key(self, event: Key | Paste) -> bool:
        """`?` on an empty composer opens the key list; with anything typed it is a character."""
        plain = isinstance(event, Key) and event.name == CHAR and not event.ctrl and not event.alt
        if not plain or event.char != GUIDE_KEY or self.composer.text:
            return False
        self._keys("")
        return True

    def _keys(self, arg: str) -> None:
        """The key list on the alternate screen; q or Esc leaves, f toggles overview/full, v Vim help."""
        word = arg.strip().lower()
        vim = word in ("vim", "vi")
        full = word in ("full", "all", "ref", "reference")
        self._show_pager(KeysPager(self.size[0], self.theme, full=full, vim=vim))

    def _quit(self, arg: str, *, from_colon: bool = False) -> None:
        """Close the session first, so Hermes ends its runtime before the gateway reads end of input."""
        if from_colon and self._live_draft_nonempty():
            self._confirm_draft_effect(
                "Leave the current session with an unsent draft?",
                "Quit",
                lambda _draft, _approved: self._quit(arg, from_colon=False),
            )
            return
        self.yolo_confirm_id = None
        self.local_questions.clear()
        if self.sid:
            self._turn_off_yolo_set_here(self.sid)
            self._request("session.close", {"session_id": self.sid}, lambda result: None, lambda error: True)
        self.exit_code = 0

    def _new_session(self, arg: str, *, from_colon: bool = False) -> None:
        """Create the new session first; the current one closes only once that worked."""
        if not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
            return
        if from_colon and self._live_draft_nonempty():
            self._confirm_draft_effect(
                "Leave the current session with an unsent draft and start a new one?",
                "New session",
                lambda _draft, _approved: self._new_session(arg, from_colon=False),
            )
            return
        self._cancel_view_open()  # a subagent open still out belongs to the session being left
        self.switch_counter += 1
        seq = self.switch_seq = self.switch_counter
        self._request(
            "session.create", self._create_params(), lambda result: self._on_new_session(result, seq),
            lambda error: self._on_create_refused(error, seq), switch=NEW_SESSION_LINE, switch_seq=seq,
        )

    def _on_new_session(self, result: dict[str, Any], seq: int | None = None) -> None:
        if seq is not None and self._stale_switch(seq, result):
            return
        declined = self._enter_session(result)
        self.banner_record = self._banner_record(result, resumed="")  # a later full redraw names this session
        self.transcript.add_notice(f"New session {self.stored_id}.")
        self._notice_declined(declined)
        self._refresh_catalog()
        self._carry_switch_held()

    def _on_create_refused(self, error: dict[str, Any], seq: int | None = None) -> bool:
        if seq is not None and seq != self.switch_seq:
            return True
        message = as_text(error.get("message")) or "refused"
        self.transcript.add_notice(
            f"Could not start a new session ({error.get('code')}): {message}. Still in {self.stored_id}.", NOTICE_WARN
        )
        return True

    def _enter_session(self, result: Mapping[str, Any], fallback_stored: str = "") -> int:
        """Leave the current session for the one `result` opened; how many of its requests were declined.

        The old session's open requests are declined, yolo the TUI set there
        is turned off, and its runtime closed; everything that belonged to it
        (transcript, queue, attachments, HUD snapshot,
        subagents) is dropped before the new one is adopted.
        The caller says so in the new transcript, after its own notice.
        """
        if isinstance(self.pager, ChartPager):
            self._leave_pager()
        self._leave_view(redraw=False)  # its watch session closes before the session it belongs to
        old = self.sid
        self.in_launch_session = False
        self.card_state = CARD_NONE
        self.kept_card = None
        self.session_skills = self.skills_due = None
        declined = self._decline_all_requests()
        leaving = bool(old) and old != as_text(result.get("session_id"))
        left = sorted(task for task, sid in self.side_tasks.items() if leaving and sid == old)
        if leaving:
            self._turn_off_yolo_set_here(old)
            self._request("session.close", {"session_id": old}, lambda result: None, lambda error: True)
        if self._release_previews(everything=True) and self.pager is None:
            # An echo that waited for its previews is printed before its transcript goes, as it would have been.
            stable = self.transcript.take_stable_lines(self.size[0], self.theme, live_rows=self.size[1])
            if stable:
                self.region.flush_above(stable, self.size[0], self.size[1])
        self._clear_pending_seen_acks()
        self.transcript = Transcript(self.clock, under_output=self.transcript.taken_any, omher_media=supports_omher_media(self.environ))
        self._cancel_dag_resume()
        if left:
            self.transcript.add_notice(SIDE_ANSWERS_LEFT_NOTICE.format(tasks=", ".join(left), session=old), NOTICE_WARN)
            for task in left:
                del self.side_tasks[task]
        if self.queued:  # what waited for the old session's turn is not sent into the new one
            back = list(self.queued)
            self.queued.clear()
            returned = 0
            for line in back:
                if line.from_colon or (line.command is not None and line.command.from_colon):
                    continue
                self._give_back(line.typed or line.text, line.images)
                returned += 1
            if returned:
                self.transcript.add_notice(
                    QUEUE_BACK_SWITCH_NOTICE.format(count=returned, s="" if returned == 1 else "s"), NOTICE_WARN
                )
        # Hermes held nothing of a draft's or the queue's images; what it staged for a prompt went with that session.
        self._reset_staging(UNSENT_BACK_SWITCH)
        self.hud = None
        self.goal = None
        self.retired_plan, self.plan_seen_open = "", False
        self._clear_roster()
        self.tree_folds, self.tree_run = {}, ""  # a run of the same name in the next session starts unfolded
        self.retired_run = None  # a run of the same name in the next session is drawn
        self.pause_armed = None  # a pause asked of one session's run confirms nothing in the next
        self._adopt_session(result, fallback_stored)
        return declined

    def _notice_declined(self, declined: int) -> None:
        if declined:
            noun = "request" if declined == 1 else "requests"
            self.transcript.add_notice(f"Declined {declined} open {noun} from the session you left.", NOTICE_WARN)

    # ── switching sessions ──

    def _close_profile_picker(self) -> None:
        if self.picker is not None and self.picker.profiles is not None:
            self.picker = None
            self.profile_inventory = None
            self.dirty = True

    def _profile_sessions(self, *, from_colon: bool = False) -> None:
        """Bare /sessions combines one authenticated list with a foreground-only local observer."""
        from . import profile_sessions

        if not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
            return
        if self._picker_taken("/sessions"):
            return
        if self.profile_read is not None and not self.profile_read[1].done():
            self.transcript.add_aside(NoticeBlock("Local sessions are still loading. Try /sessions again shortly."))
            return
        profile = self.launch_profile  # only the gateway's session info names its effective profile
        picker = SessionPicker([], current=self.stored_id, profiles=(), gateway_profile=profile, gateway_loading=True,
                               projects=Projects(self.environ, gateway_profile=profile), project_editable=self.shared_gateway,
                               inventory_status="Reading local profiles…", gateway_status="Waiting for Hermes…")
        self._session_picker_from_colon = from_colon
        self.picker = picker
        self.profile_inventory = None
        self._settle_list()
        pending_ack = self.last_seen_ack

        def _read_inventory() -> profile_sessions.Inventory:
            if pending_ack is not None and not pending_ack.done():
                try:
                    pending_ack.result(timeout=1.0)
                except (OSError, TimeoutError, RuntimeError):
                    pass
            return profile_sessions.Inventory.read(self.environ)

        self.profile_read = picker, profile_sessions.background(_read_inventory, self._wake_loop)

        def done(result: dict[str, Any]) -> None:
            if self.picker is picker:
                picker.gateway_loading = False
                picker.gateway_status = ""
                picker.add_older(session_rows(result, profile=profile), as_text(result.get("next_page")))
                self._resolve_picker_open(picker)

        def problem(message: str) -> None:
            if self.picker is picker:
                picker.gateway_loading = False
                picker.gateway_status = message
                self._resolve_picker_open(picker, failed=True)
                self.dirty = True

        def refused(error: dict[str, Any]) -> bool:
            problem("Gateway list unavailable: " + (plain_sentence(as_text(error.get("message"))) or "refused"))
            return True

        params = {"limit": SESSION_LIST_LIMIT}
        if self.shared_gateway:
            params["incremental"] = True
        if self._request("session.list", params, done, refused,
                         lambda _seconds: problem("Gateway list did not answer")) is None:
            problem("Gateway list unavailable")
        elif self.picker is picker and self.sid:
            self._ask_active_waiting(picker, profile, include_profile=self.shared_gateway and bool(profile))

    def _ask_active_waiting(self, picker: SessionPicker, profile: str, *, include_profile: bool) -> None:
        params: dict[str, Any] = {}
        if self.stored_id:
            params["current_session_id"] = self.stored_id
        if include_profile and profile:
            params["profile"] = profile

        def done(result: dict[str, Any]) -> None:
            if self.picker is picker:
                picker.set_waiting(profile, active_waiting_ids(result))
                self.dirty = True

        self._request(
            "session.active_list",
            params,
            done,
            lambda _error: True,
            lambda _seconds: None,
        )

    def _take_profile_sessions(self) -> None:
        reading = self.profile_read
        if reading is not None and reading[1].done():
            self.profile_read = None
            picker, future = reading
            if picker is self.picker:
                if future.cancelled() or future.exception() is not None:
                    picker.inventory_status = "Partial local history · profile read failed"
                else:
                    inventory = future.result()
                    self.profile_inventory = inventory
                    picker.add_local(inventory.profiles, inventory.rows)
                    problems = ", ".join(inventory.problems)
                    picker.inventory_status = f"Partial local history · {problems}" if problems else ""
                    if self.shared_gateway and self.sid:
                        sibling_profiles = {row.profile for row in inventory.rows} - {"", picker.gateway_profile}
                        candidates = [name for name in inventory.profiles if name in sibling_profiles]
                        for other_profile in candidates[:MAX_ACTIVE_LIST_PROFILES]:
                            self._ask_active_waiting(picker, other_profile, include_profile=True)
                self.dirty = True
        picker = self.picker
        if picker is not None and picker.opening_local is not None and self.clock() >= picker.open_deadline:
            self._resolve_picker_open(picker)
        history = self.profile_history
        if history is not None and history[2].done():
            self.profile_history = None
            picker, row, future = history
            if picker is self.picker:
                selected = picker.selected()
                if (self.slot is not None or self.pager is not None or self.proofread_review is not None
                        or self._front_picker() is not picker or selected is None
                        or (selected.local is not row.local
                            and (selected.local is not None or not picker.same_lineage(row, selected)))):
                    picker.history_status = ""
                    self.dirty = True
                    return
                if future.cancelled() or future.exception() is not None:
                    result = {"problem": "Local session history unavailable"}
                else:
                    result = future.result()
                picker.history_status = as_text(result.get("problem"))
                if not picker.history_status:
                    self.picker = None
                    self.profile_inventory = None
                    self._show_session_history(row, result, local=True)
                self.dirty = True

    def _sessions(self, arg: str, *, from_colon: bool = False) -> None:
        self.list_asked_draft = self.composer.text
        if not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
        elif arg:
            if from_colon and arg != self.stored_id and self._live_draft_nonempty():
                self._confirm_draft_effect(
                    f"Leave the current session with an unsent draft and resume {arg}?",
                    "Resume session",
                    lambda _draft, _approved: self._switch_session(arg, by_title=True),
                )
            else:
                self._switch_session(arg, by_title=True)
        else:  # once per session while it is out (`_ask_list`)
            self._ask_list(
                "sessions",
                "/resume",
                "session.list",
                {"limit": SESSION_LIST_LIMIT},
                lambda result: self._open_session_picker(result, from_colon=from_colon),
                self._session_list_refused,
                self._session_list_unanswered,
            )

    def _sessions_loading(self) -> bool:
        """Whether a bare `/sessions` list call is out (`SESSIONS_LOADING_LINE`)."""
        return self._list_waiting("sessions")

    def _open_session_picker(self, result: dict[str, Any], *, from_colon: bool = False) -> None:
        """The picker over the listed sessions, its filter empty: what was typed while the list was out stays in the
        composer, which comes back as it was when the picker closes. With none listed, a notice; bare /sessions has
        no echo, so during a turn it is drawn under what runs."""
        if self.picker is not None:  # one already open keeps its highlight and filter
            return
        rows, next_page = session_rows(result), as_text(result.get("next_page"))
        if not rows and not next_page:
            self.transcript.add_aside(NoticeBlock(SESSIONS_EMPTY_NOTICE))
        elif not self._picker_taken("/resume"):
            self._open_picker(rows, next_page=next_page, from_colon=from_colon)

    def _open_picker(
        self, rows: list[SessionRow], query: str = "", *, next_page: str = "", from_colon: bool = False,
    ) -> None:
        """Open the session picker over `rows`. When the person typed into the composer while its list was out, it
        waits (`SessionPicker.waiting`): typing stays in the composer, and only a key of the picker's own, or an
        empty composer, hands it the keys (`_picker_arms`)."""
        draft = self.composer.text
        typed = bool(draft) and self.list_asked_draft is not None and draft != self.list_asked_draft
        self.list_asked_draft = None
        self._session_picker_from_colon = from_colon
        self.picker = SessionPicker(rows, current=self.stored_id, query=query, waiting=typed, next_page=next_page,
                                    projects=Projects(self.environ, gateway_profile=self.launch_profile),
                                    project_editable=self.shared_gateway)
        self._settle_list()

    def _picker_arms(self, event: Key | Paste) -> bool:
        """Whether `event` hands a waiting session picker the keys: Up, Down, Ctrl+N, Ctrl+P, Esc or Ctrl+C. Anything else stays the
        composer's, Enter included (it sends what was typed), and so does the next prompt typed after it: a prompt
        being typed never becomes the filter, as its filter row says."""
        picker = self.picker
        if picker is None:
            return False
        own = isinstance(event, Key) and (
            event.name in (UP, DOWN, ESCAPE) or (event.name == CHAR and event.ctrl and (
                event.char == "c" or (event.char in ("n", "p") and not (event.alt or event.shift or event.reported_shift))
            ))
        )
        if own:
            picker.waiting = False
            return True
        return False

    def _switching(self) -> str:
        """What the newest session switch still out says (`SWITCHING_LINE`, `NEW_SESSION_LINE`); "" with none out.
        Read from the open calls, so it ends with the switch's last call however that ends."""
        return next((call.switch for call in reversed(self.pending.values())
                     if call.switch and call.switch_seq == self.switch_seq), "")

    def _switch_line(self, cols: int) -> Line | None:
        said = self._switching()
        if not said:
            return None
        count = len(self.switch_held)
        if count:
            said += SWITCH_HELD_SUFFIX.format(count=count, s="" if count == 1 else "s", verb="s" if count == 1 else "")
        return truncate_line((Span(" " * cell_width(QUEUE_GLYPH)), Span(said, self.theme.muted)), cols)

    def _settle_switch_held(self) -> None:
        """Once no switch is out: what was sent for a switch that opened nothing goes back to the composer, with a
        notice; what older switches said is said, in the transcript the last one left; the queue held still while
        it was out goes on."""
        if self._switching():
            return
        out = {call.switch_seq for call in self.pending.values() if call.switch}
        self.switch_targets = {seq: target for seq, target in self.switch_targets.items() if seq in out}
        held, self.switch_held = self.switch_held, []
        returned = 0
        for line in held:
            if line.from_colon:
                continue
            self._give_back(line.text, line.images)
            returned += 1
        if returned:
            self.transcript.add_notice(
                SWITCH_HELD_BACK_NOTICE.format(count=returned, s="" if returned == 1 else "s"), NOTICE_WARN
            )
        said, self.switch_notices = self.switch_notices, []
        for notice in said:
            self.transcript.add_notice(notice, NOTICE_WARN)
        if self.switch_drain_due:
            self.switch_drain_due = False
            if not self._busy():
                self._drain_queue()

    def _carry_switch_held(self) -> None:
        """What was sent while the switch waited, submitted again in order in the session it opened (a prompt, a plan
        mode prompt, a slash or skill command, a `!` line), as if sent there."""
        held, self.switch_held = self.switch_held, []
        for line in held:
            if line.from_colon:
                if line.is_command is not False:
                    invocation = parse_slash(line.shown or line.text)
                    if invocation is not None:
                        self._submit_slash(invocation, echo=f"/{invocation.text}", from_colon=True)
                        continue
                    if line.is_command:
                        continue
                self._send_prompt(
                    line.text, line.shown, typed=line.typed, chips=line.chips,
                    notice=line.notice, images=line.images, from_colon=True,
                )
            else:
                self._submit(line.text, line.shown, line.chips, line.images, direct=False)

    def _stale_switch(self, seq: int, result: Mapping[str, Any]) -> bool:
        """Whether `seq` is an older switch than the newest; a session its answer opened is closed again, saying so."""
        if seq == self.switch_seq:
            return False
        opened = as_text(result.get("session_id"))
        stored = as_text(result.get("stored_session_id")) or opened
        # Never the session the TUI is in, nor the one the newest switch goes to: on Hermes' shared gateway a
        # session's live id is its stored id, so a close there would detach the view the newest switch opens.
        newest = self.switch_targets.get(self.switch_seq, "")
        if opened and opened != self.sid and newest not in (opened, stored):
            self._request("session.close", {"session_id": opened}, lambda result: None, lambda error: True)
            self.switch_notices.append(STALE_SWITCH_NOTICE.format(session=stored))
        return True

    def _session_list_refused(self, error: dict[str, Any]) -> bool:
        reason = (as_text(error.get("message")) or "refused").strip().rstrip(".")
        self.transcript.add_aside(NoticeBlock(SESSIONS_REFUSED_NOTICE.format(reason=reason), NOTICE_WARN))
        return True

    def _session_list_unanswered(self, seconds: float) -> None:
        self.transcript.add_aside(NoticeBlock(SESSIONS_UNANSWERED_NOTICE.format(seconds=seconds), NOTICE_WARN))

    def _picker_key(self, event: Key | Paste) -> None:
        if self.picker is None:
            return
        picker = self.picker
        action = picker.handle_key(event)
        if picker.opening_local is not None and (
            picker.selected() is not picker.opening_local or picker.renaming or picker.arming
        ):
            picker.opening_local = None
            picker.history_status = ""
        if action is None:
            return
        if action.kind == LOAD_OLDER:
            self._older_sessions(picker)
            return
        if action.kind == LOCAL_HISTORY:
            row = picker.selected()
            if (row is not None and row.local is action.local and self.profile_history is None
                    and picker.opening_local is None):
                if picker.can_check_resume(row):
                    picker.opening_local = row
                    picker.open_pages_left = LOCAL_RESUME_PAGE_LIMIT
                    picker.open_deadline = self.clock() + LOCAL_RESUME_WAIT_SECONDS
                    picker.history_status = "Checking whether Hermes can resume this session…"
                    self._resolve_picker_open(picker)
                else:
                    self._read_local_picker_history(picker, row)
            return
        if action.kind in (RENAME, SESSION_DELETE, SET_PROJECT):  # the picker stays open, its row saying how the call went
            row = next((row for row in self.picker.rows if row.id == action.session_id), None)
            if row is None or row.local is not None:
                return
            if row.read_only:
                self._edit_refused(self.picker, row.id, SESSION_EDIT_READ_ONLY)
                return
            edit = self._set_project if action.kind == SET_PROJECT else self._edit_session
            edit(self.picker, action)
            return
        if action.kind == PICK:
            row = picker.selected()
            if row is not None and row.local is None and row.id == action.session_id:
                self._open_picker_row(row)
                return
        self.picker = None
        self.profile_inventory = None
        self._session_picker_from_colon = False

    def _open_picker_row(self, row: SessionRow) -> None:
        from_colon = self._session_picker_from_colon
        self._session_picker_from_colon = False
        self.picker = None
        self.profile_inventory = None
        if row.read_only:
            self._read_session(row)
        elif from_colon and row.id != self.stored_id and self._live_draft_nonempty():
            self._confirm_draft_effect(
                f"Leave the current session with an unsent draft and resume {row.label or row.id}?",
                "Resume session",
                lambda _draft, _approved: self._switch_session(row.id, label=row.label),
            )
        else:
            self._switch_session(row.id, label=row.label)

    def _read_local_picker_history(self, picker: SessionPicker, row: SessionRow) -> None:
        from . import profile_sessions

        inventory = self.profile_inventory
        if inventory is not None and self.profile_history is None:
            picker.history_status = "Reading local history…"
            self.dirty = True
            self.profile_history = picker, row, profile_sessions.background(
                lambda: inventory.transcript(self.environ, row.local), self._wake_loop)

    def _resolve_picker_open(self, picker: SessionPicker, *, failed: bool = False) -> None:
        """Find the requested local row in the authenticated list before opening it."""
        local = picker.opening_local
        if local is None:
            return
        selected = picker.selected()
        if (self.picker is not picker or self._front_picker() is not picker or self.slot is not None
                or self.pager is not None or self.proofread_review is not None or selected is None
                or (selected is not local and (selected.local is not None or not picker.same_lineage(local, selected)))):
            picker.opening_local = None
            picker.history_status = ""
            return
        if selected is local and not failed and self.clock() < picker.open_deadline:
            if picker.gateway_loading or picker.loading_older:
                return
            if picker.next_page and picker.open_pages_left:
                picker.open_pages_left -= 1
                self._older_sessions(picker)
                return
        picker.opening_local = None
        picker.history_status = ""
        if selected.local is not None:
            self._read_local_picker_history(picker, selected)
        else:
            self._open_picker_row(selected)

    def _older_sessions(self, picker: SessionPicker) -> None:
        """Only the open picker that requested a page may receive it."""
        profile = self.launch_profile if picker.profiles is not None else ""

        def done(result: dict[str, Any]) -> None:
            if self.picker is picker:
                picker.add_older(session_rows(result, profile=profile), as_text(result.get("next_page")))
                self._resolve_picker_open(picker)

        def problem(message: str) -> None:
            if self.picker is picker:
                picker.loading_older = False
                picker.older_problem = message
                self._resolve_picker_open(picker, failed=True)

        def refused(error: dict[str, Any]) -> bool:
            reason = plain_sentence(as_text(error.get("message"))) or "Hermes refused the page"
            problem(f"Could not load older sessions: {reason.rstrip('.')}. Ctrl+G retries")
            return True

        picker.older_problem = ""
        picker.loading_older = self._request(
            "session.list", {"page": picker.next_page}, done, refused,
            lambda seconds: problem(f"No answer after {seconds:g} s. Ctrl+G retries"),
        ) is not None
        if not picker.loading_older:
            problem("Could not request older sessions. Ctrl+G retries")

    def _read_session(self, row: SessionRow) -> None:
        """`row`'s history in a pager, read from its owner without resuming it: `session.transcript` mounts the
        stored transcript read-only, so no agent is built and no session is taken over. It is how a session another
        runtime persisted open stays listable here; resuming it is that runtime's to allow."""
        def refused(error: dict[str, Any]) -> bool:
            self.transcript.add_notice(
                f"Hermes did not show {row.label}: {error.get('message') or error.get('code') or 'refused'}.",
                NOTICE_ERROR,
            )
            return True

        self._request(
            "session.transcript",
            {"session_id": row.id, "order": "latest", "limit": 500},
            lambda result: self._show_session_history(row, result),
            refused,
            seconds=CALL_ANSWER_SECONDS,
        )

    def _show_session_history(self, row: SessionRow, result: dict[str, Any], *, local: bool = False) -> None:
        from . import profile_sessions

        messages = result.get(contract.TRANSCRIPT_ROWS)
        lines: list[Line] = []
        tracked_rows: list[tuple[int, int, profile_sessions.RenderedRowProof | None]] = []
        wrap_width = max(self.size[0], 1)
        for message in messages if isinstance(messages, list) else []:
            if not isinstance(message, dict):
                continue
            role = as_text(message.get("role")) or "?"
            content = [clean_text(line).rstrip() for line in as_text(
                message.get("text", message.get("content"))).splitlines()]
            while content and not content[0]:
                content.pop(0)
            while content and not content[-1]:
                content.pop()
            if content:
                if lines:
                    lines.append(())
                start_line = len(lines)
                lines.extend(wrap_line((Span(f"{role}: ", Style(bold=True)), Span(content[0])), wrap_width))
                for extra in content[1:]:
                    lines.extend(wrap_line((Span(extra),), wrap_width))
                truncated = message.get(contract.TRANSCRIPT_ROW_TRUNCATED) is True
                if truncated:
                    lines.append((Span(TRANSCRIPT_ROW_CUT),))
                end_line = len(lines)
                row_kind = message.get("row_kind")
                if (local or row_kind in (None, "", "message")) and role in ("user", "assistant"):
                    rid = message.get("row_id")
                    if not truncated and isinstance(rid, int) and not isinstance(rid, bool) and rid > 0:
                        tracked_rows.append((
                            start_line,
                            end_line,
                            profile_sessions.RenderedRowProof(
                                row_id=rid,
                                role=role,
                                text="\n".join(content),
                                display_kind=as_text(message.get("display_kind")),
                            ),
                        ))
                    else:
                        tracked_rows.append((start_line, end_line, None))
        if local and result.get("older"):
            lines.append((Span("Newest transcript page shown; older history remains in the local profile."),))
        elif result.get(contract.TRANSCRIPT_NEXT_CURSOR):
            lines.append((Span("Newest transcript page shown; older history remains on the server."),))
        if not lines:
            self.transcript.add_aside(NoticeBlock(f"No messages stored for {row.label}."))
            return
        shift = 0
        if local and self.launch_profile and row.profile != self.launch_profile and PROFILE_NAME.fullmatch(row.profile):
            lines[:0] = [(Span(f"To try resuming in this profile, open `omh -p {row.profile}` and use /sessions."),), ()]
            shift = 2
        if shift:
            tracked_rows = [(s + shift, e + shift, proof) for s, e, proof in tracked_rows]

        profile = f"{row.profile} · " if local else ""
        pager = Pager(f"Read-only · {profile}{row.label}", lines)
        if any(proof is not None for _s, _e, proof in tracked_rows):
            ack_profile = ""
            ack_sid = ""
            ack_require_active = True
            ack_identity: tuple[int, int] | None = None
            can_ack = False
            if local:
                store_identity = result.get("store_identity")
                sid = as_text(result.get("session_id"))
                local_profile = as_text(result.get("profile")) or row.profile
                if local_profile and sid and isinstance(store_identity, tuple) and len(store_identity) == 2:
                    ack_profile = local_profile
                    ack_sid = sid
                    ack_require_active = False
                    ack_identity = store_identity
                    can_ack = True
            else:
                gateway_profile = row.profile or self.launch_profile
                if self._gateway_provenance_ok(result, profile=gateway_profile, session_id=row.id):
                    ack_profile = gateway_profile
                    ack_sid = row.id
                    ack_require_active = True
                    can_ack = True
            if can_ack:
                painted_lines: set[int] = set()
                acked_indices: set[int] = set()
                acked_proofs: list[profile_sessions.RenderedRowProof] = []
                pager_window_start = (
                    tracked_rows[0][2].row_id
                    if local and result.get("older") and tracked_rows and tracked_rows[0][2] is not None
                    else None
                )

                def _on_pager_paint(top: int, end: int, cols: int) -> None:
                    if self.pager is not pager or cols <= 0 or end <= top:
                        return
                    for line_idx in range(max(0, top), min(len(lines), end)):
                        if line_width(lines[line_idx]) <= cols:
                            painted_lines.add(line_idx)
                    grew = False
                    for idx, (s, e, proof) in enumerate(tracked_rows):
                        if proof is None:
                            break
                        if not all(line_idx in painted_lines for line_idx in range(s, e)):
                            break
                        if idx not in acked_indices:
                            acked_indices.add(idx)
                            acked_proofs.append(proof)
                            grew = True
                    if grew:
                        snapshot_proofs = list(acked_proofs)
                        self._ack_rendered_rows(
                            profile=ack_profile,
                            session_id=ack_sid,
                            row_ids=[proof.row_id for proof in snapshot_proofs],
                            row_proofs=snapshot_proofs,
                            require_active_home=ack_require_active,
                            expected_identity=ack_identity,
                            window_start_id=pager_window_start,
                            coalesce_key=("pager", ack_profile, ack_sid),
                        )

                pager.on_paint = _on_pager_paint

        self._show_pager(pager)

    def _edit_session(self, picker: SessionPicker, action: PickerAction) -> None:
        """A rename (`session.title`) or a delete (`session.delete`) the person asked for in the session picker, on
        their keys only. The session this TUI is in is renamed by its live id, which Hermes' stdio entry needs; any
        other by its stored id, which that entry refuses for a session not open there, and the refusal is said on
        the row: the TUI does not open a session to rename it. Attached to a shared gateway, the gateway child sends
        either as the owner's revision-fenced `session.mutate`. The answer updates the row, removes it, or says
        Hermes' refusal on it; with the picker closed meanwhile, a notice says it instead."""
        target = action.session_id
        renaming = action.kind == RENAME
        row = next((row for row in picker.rows if row.local is None and row.id == target), None)
        if row is None or row.read_only:
            return
        if not renaming and (target in (self.sid, self.stored_id)
                             or picker.profiles is not None and self.stored_id in row.lineage):
            self._edit_refused(picker, target, CURRENT_NOT_DELETED)
            return
        sent = self.sid if target == self.stored_id and self.sid else target
        params: dict[str, Any]
        method, params = (("session.title", {"session_id": sent, "title": action.title}) if renaming
                          else ("session.delete", {"session_id": sent}))
        if action.lost_turn is not None:
            if not self.shared_gateway:
                return
            if action.lost_turn.get("session_id") in (self.sid, self.stored_id):
                self._edit_refused(picker, target, CURRENT_NOT_DELETED)
                return
            params["discard_lost_turn"] = action.lost_turn

        def done(result: dict[str, Any]) -> None:
            title = " ".join(clean_text(as_text(result.get("title"))).split())
            confirmed = bool(title) if renaming else as_text(result.get("deleted")) == sent  # as Ink reads `deleted`
            if not confirmed:
                if not self._edit_refused(picker, target, SESSION_EDIT_UNCONFIRMED):
                    self.transcript.add_aside(NoticeBlock(
                        f"Hermes did not {CALL_FAILED_PHRASES[method]}: {SESSION_EDIT_UNCONFIRMED}.", NOTICE_WARN))
                return
            if renaming and target == self.stored_id:
                self.session_title = title
            shown = picker is self.picker and (picker.renamed(target, title) if renaming else picker.deleted(target))
            if not shown:
                said = (SESSION_RENAMED_NOTICE.format(session=target, title=title) if renaming
                        else SESSION_DELETED_NOTICE.format(session=target))
                self.transcript.add_aside(NoticeBlock(said))

        def refused(error: dict[str, Any]) -> bool:
            if (not renaming and action.lost_turn is None and self.shared_gateway
                    and refusal_reason(error) == "unknown_execution"):
                message = "Lost turn: open this session and run /queue before deleting"
                data = error.get("data")
                lost = data.get("lost_turn") if isinstance(data, dict) else None
                if (self._front_picker() is picker and self.slot is None and self.pager is None
                        and isinstance(lost, dict) and not contract.call_problem(
                            "session.delete", {"session_id": sent, "discard_lost_turn": lost})):
                    return picker.refused(target, message, lost_turn=lost)
                return self._edit_refused(picker, target, message)
            message = (refusal_sentence(error) or plain_sentence(as_text(error.get("message")))).rstrip(".")
            return self._edit_refused(picker, target, message)

        def unanswered(seconds: float) -> None:
            if not self._edit_refused(picker, target, SESSION_EDIT_UNANSWERED.format(seconds=seconds)):
                self._say_unanswered(None, method, seconds)

        if self._request(method, params, done, refused, unanswered) is not None:
            picker.asked(action)
        else:
            picker.refused(target, SESSION_EDIT_NOT_SENT)

    def _set_project(self, picker: SessionPicker, action: PickerAction) -> None:
        """Ctrl+E's pick: the gateway child's `session.project`, the owner's membership edit and, only with
        "move folder too", its workspace move. A folder never moves under a running turn."""
        target = action.session_id
        row = next((row for row in picker.rows if row.local is None and row.id == target), None)
        if row is None or row.read_only:
            return
        if not self.shared_gateway:
            self._edit_refused(picker, target, PROJECT_NEEDS_SHARED)
            return
        current = target in (self.sid, self.stored_id) or self.stored_id in row.lineage
        if action.folder and (self._busy() if current else row.running):
            self._edit_refused(picker, target, FOLDER_BUSY)
            return
        params = {"session_id": self.sid if current and self.sid else target,
                  "project_id": action.project_id}
        if action.folder:
            params["cwd"] = action.folder

        def done(_result: dict[str, Any]) -> None:
            picker.project_answered(target)

        def refused(error: dict[str, Any]) -> bool:
            picker.project_answered(target)
            message = (refusal_sentence(error) or plain_sentence(as_text(error.get("message")))).rstrip(".")
            if not self._edit_refused(picker, target, message):
                self.transcript.add_aside(NoticeBlock(f"Project update: {message}.", NOTICE_WARN))
            return True

        def unanswered(seconds: float) -> None:
            picker.project_answered(target)
            if not self._edit_refused(picker, target, SESSION_EDIT_UNANSWERED.format(seconds=seconds)):
                self._say_unanswered(None, "session.project", seconds)

        if self._request("session.project", params, done, refused, unanswered) is not None:
            picker.asked(action)
        else:
            picker.refused(target, SESSION_EDIT_NOT_SENT)

    def _edit_refused(self, picker: SessionPicker, target: str, message: str) -> bool:
        """`message` on `target`'s row while that picker is open; False when it closed (the caller says it)."""
        return picker is self.picker and picker.refused(target, message)

    def _switch_session(
        self, target: str, notice: str = "", by_title: bool = False, label: str = "", seq: int | None = None,
    ) -> None:
        """Resume `target` (a stored id or an exact title); the current session closes once that worked, and `notice`
        is said on the redrawn screen. `by_title`: the person typed `target`, so a refusal may be a title the gateway
        does not resolve (`_on_resume_refused`). `label` names it on the switching row. `seq` continues the switch
        it numbers (a title lookup's, whose callers drop it once a newer one was asked for); None asks for a new one,
        or makes one already out to the same target the newest again."""
        self._cancel_view_open()  # a subagent open still out belongs to the session being left
        if seq is None:
            out = {call.switch_seq for call in self.pending.values() if call.switch}
            again = next((number for number in sorted(out, reverse=True) if self.switch_targets.get(number) == target),
                         None)
            if again is not None:  # that switch is out already: it is the newest again, and nothing more is sent
                self.switch_seq = again
                return
            self.switch_counter += 1
            seq = self.switch_seq = self.switch_counter
        self.switch_targets[seq] = target  # a title lookup's resolved id replaces the title it was asked by
        if target == self.stored_id:  # a switch back: any other still out is stale, and what it held goes here
            self.transcript.add_notice(f"Already in session {target}.")
            self._carry_switch_held()
            return
        self._request(
            "session.resume",
            {"session_id": target, "cols": self.size[0]},
            lambda result: self._on_session_resumed(target, result, notice, seq),
            lambda error: self._on_resume_refused(target, error, notice, by_title, seq),
            switch=SWITCHING_LINE.format(target=label or target), switch_seq=seq,
        )

    def _on_session_resumed(self, target: str, result: dict[str, Any], notice: str = "", seq: int = 0) -> None:
        """Leave the old session and redraw the screen as the resumed one.

        Hermes resolves a title or a compressed ancestor to the session
        already live and answers with that session's id. That is no switch:
        nothing is left, declined or reset, so the yolo the TUI set there is
        still the TUI's to turn off.
        """
        if self._stale_switch(seq, result):
            return
        if as_text(result.get("session_id")) == self.sid:
            self.transcript.add_notice(f"Already in session {self.stored_id}.")
            self._carry_switch_held()  # what was sent meanwhile goes in the session it is in
            return
        declined = self._enter_session(result, fallback_stored=target)
        proofs: list[tuple[Any, profile_sessions.RenderedRowProof]] = []
        self._draw_history(result.get("messages"), out_proofs=proofs)
        self._notice_declined(declined)
        self._notice_paused_queue()
        self.banner_record = self._banner_record(result, resumed=self.stored_id)
        self._full_redraw()
        self._queue_resume_acks(result, proofs, requested_target=target)
        if notice:
            self.transcript.add_notice(notice)
        self._redeliver(result.get("open_requests"))
        self._refresh_catalog()  # its workspace may hold project-local skills the last one did not
        self._carry_switch_held()
        self._offer_resume_continue(result)

    def _on_resume_refused(
        self, target: str, error: dict[str, Any], notice: str = "", by_title: bool = False, seq: int | None = None,
    ) -> bool:
        """Say the refusal, and stay. A typed target the owner refused (`RESUME_REFUSED`) is looked up as a title
        first (`_resume_looked_up`): Hermes' shared gateway resumes ids only, where its stdio entry also took an exact
        title. A refusal of a switch older than the newest (`seq`) says nothing."""
        if seq is not None and seq != self.switch_seq:
            return True
        if by_title and error.get("code") == RESUME_REFUSED:
            seq = self.switch_seq
            self._request(
                "session.list", {"title": target},
                lambda result: self._resume_looked_up(target, error, result, notice, seq),
                lambda _lookup: self._scan_titles(target, error, notice, seq),
                switch=SWITCHING_LINE.format(target=target), switch_seq=seq,
            )
            return True
        message = as_text(error.get("message")) or "refused"
        self.transcript.add_notice(
            f"Could not switch to {target} ({error.get('code')}): {message}. Still in {self.stored_id}.", NOTICE_WARN
        )
        return True

    def _resume_looked_up(
        self, target: str, error: dict[str, Any], result: dict[str, Any], notice: str, seq: int = 0,
    ) -> None:
        """The owner's exact-title lookup (`session.list` `title`, over its whole store), after it refused `target`
        as an id.

        The session that has `target` as its id was refused as itself, so the
        refusal is said. One session titled exactly `target` (or whose lineage
        is, `root_title`) is resumed by the id it answers with. Anything else,
        a gateway that ignored `title` and listed as usual included, goes to
        the listing's scan (`_scan_titles`).
        """
        if seq != self.switch_seq:
            return
        rows = [row for row in result.get("sessions") or [] if isinstance(row, dict)]
        if any(target in (row.get("id"), row.get("resolved_id")) for row in rows):
            self._on_resume_refused(target, error)
            return
        titled = [row for row in rows if target in (row.get("title"), row.get("root_title"))]
        found = as_text(titled[0].get("resolved_id")) or as_text(titled[0].get("id")) if len(titled) == 1 else ""
        if found:
            projected = session_rows({"sessions": titled})
            if projected and projected[0].read_only:
                self._read_session(projected[0])
            else:
                self._switch_session(found, notice, label=target, seq=seq)
        else:
            self._scan_titles(target, error, notice, seq)

    def _scan_titles(self, target: str, error: dict[str, Any], notice: str, seq: int = 0) -> None:
        """Look `target` up among the listed sessions (`_resume_titled`); a listing that fails says the refusal."""
        if seq != self.switch_seq:
            return
        self._request(
            "session.list", {"limit": SESSION_LIST_LIMIT},
            lambda result: self._resume_titled(target, error, result, notice, seq),
            lambda _listing: self._on_resume_refused(target, error, seq=seq),
            switch=SWITCHING_LINE.format(target=target), switch_seq=seq,
        )

    def _resume_titled(
        self, title: str, error: dict[str, Any], result: dict[str, Any], notice: str, seq: int = 0,
    ) -> None:
        """`title` against the listed sessions, after the owner refused it as an id and found no one session with it.

        A listed session with that id was refused as itself, so the refusal
        is said. Otherwise the one session titled `title` is resumed by its
        id, matching case first and then ignoring it. Several with that title
        (they differ only in case: Hermes refuses an exact duplicate), or none,
        open the picker filtered by `title` and say how many matched; with no
        session listed at all, or none matching a target shaped as a session id
        (`SESSION_ID_SHAPE`), the refusal is said.
        """
        if seq != self.switch_seq:
            return
        rows = session_rows(result)
        if not rows or any(row.id == title for row in rows):
            self._on_resume_refused(title, error)
            return
        matched = [row for row in rows if row.title == title] or [
            row for row in rows if row.title.casefold() == title.casefold()
        ]
        if len(matched) == 1:
            if matched[0].read_only:
                self._read_session(matched[0])
            else:
                self._switch_session(matched[0].id, notice, label=matched[0].label, seq=seq)
            return
        if not matched and SESSION_ID_SHAPE.fullmatch(title):
            self._on_resume_refused(title, error)
            return
        said = TITLE_SHARED_NOTICE if matched else TITLE_UNKNOWN_NOTICE
        self.transcript.add_notice(said.format(count=len(matched), title=title), NOTICE_WARN)
        self._open_picker(rows, query=title, next_page=as_text(result.get("next_page")))

    # ── attachments ──

    def _image(self, arg: str) -> None:
        if not arg:
            self.transcript.add_notice("Usage: /image <path to an image file>", NOTICE_WARN)
        elif not self.sid:
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
        else:
            sid = self.sid
            self._intake(
                "image.attach",
                {"session_id": sid, "path": arg},
                lambda result: self._on_image_attached(sid, result),
                lambda error: self._attach_failed("/image", error),
            )

    def _paste(self, arg: str, text_too: bool = False) -> None:
        """`/paste`, and Ctrl+V (`text_too`): the clipboard's image as a token; for Ctrl+V with no image there, the
        clipboard's text as a paste, as a terminal that pastes on Ctrl+V itself would have (`clipboard_text`)."""
        if not self.sid:
            if text_too and self._paste_clipboard_text():
                return
            self.transcript.add_notice(NO_SESSION_NOTICE, NOTICE_WARN)
            return
        sid = self.sid
        self._intake(
            "clipboard.paste",
            {"session_id": sid},
            lambda result: self._on_clipboard_pasted(sid, result, text_too),
            # Hermes could not look for an image (its clipboard helper missing): Ctrl+V still pastes the text
            lambda error: (text_too and sid == self.sid and self._paste_clipboard_text()) or self._attach_failed("/paste", error),
        )

    def _paste_clipboard_text(self) -> bool:
        """The clipboard's text into the draft as a paste; False when there is none. A submit the person sent while the
        Ctrl+V was out goes as it was: text they never saw is not added to it, it waits in the draft, and a notice says
        so."""
        text = self.read_clipboard_text()
        if not text:
            return False
        held = self.intake_answering.held if self.intake_answering is not None else None
        if held is not None and not held.cancelled and held in self.held_submits:
            self._draft().handle(Paste(text))
            self.transcript.add_notice(CLIPBOARD_TEXT_HELD_NOTICE)
            return True
        self._paste_back(text)
        return True

    def _take_attachment(self, sid: str, attachment: Attachment) -> None:
        """An image Hermes staged for `sid` becomes the TUI's: its bytes are read from the path Hermes named, Hermes
        is told to let go of it (`image.detach`, by that path), and an `[Image #N]` token for it goes at the draft's
        caret, or, when the person sent while it was out, into that held submit (`_join_held`); for a session since
        left, bytes the TUI cannot read, or an image that prompt already holds (`_attached_label`), a notice instead."""
        data = read_image(attachment.path)
        self._request("image.detach", {"session_id": sid, "path": attachment.path}, lambda result: None,
                      self._detach_failed)
        if sid != self.sid:
            self.transcript.add_notice(ATTACH_LEFT_NOTICE.format(name=attachment.name), NOTICE_WARN)
            return
        if self._intake_draft() is None:
            return  # typed in the view of an agent no longer listed: detached, and nowhere to go
        if data is None:
            self.transcript.add_notice(IMAGE_UNREADABLE_NOTICE.format(name=attachment.name), NOTICE_WARN)
            return
        label = self._attached_label(data)
        if label:
            self.transcript.add_aside(NoticeBlock(IMAGE_ALREADY_NOTICE.format(label=label)))  # never closes what runs
            return
        self.image_count += 1
        attachment = replace(attachment, label=IMAGE_LABEL.format(number=self.image_count), data=data)
        self._request_preview(attachment)
        if not self._join_held(self.intake_answering, attachment):
            self._into_intake_draft(image=attachment)

    def _attached_label(self, data: bytes) -> str:
        """The label of the image with these very bytes in the prompt the answered intake's image would join (the
        submit held for it, else its draft); "" for none. A second Ctrl+V sent one screenshot as two images (the
        owner, 2026-12-24)."""
        held = self.intake_answering.held if self.intake_answering is not None else None
        if held is not None and not held.cancelled and held in self.held_submits:
            images = held.images
        else:
            draft = self._intake_draft()
            images = () if draft is None else tuple(
                image for token, (_label, image) in draft.images.items() if token in draft.text)
        return next((image.label for image in images if isinstance(image, Attachment) and image.data == data), "")

    def _request_preview(self, attachment: Attachment) -> None:
        """Ask Hermes to render `attachment` for the prompt echo (`image.render`, by the path it staged it at): kitty
        placeholders where they paint at truecolor, else half-blocks; none under `NO_COLOR` or without a session. An
        answer after a new gateway or session (`image_epoch`), one that draws nothing, a refusal (a Hermes without
        the method) and no answer at all say nothing."""
        if self.color_depth == NO_COLOR or not self.sid:
            return
        epoch, label = self.image_epoch, attachment.label
        request_id = self._render_image(
            attachment.path, lambda terminal, result: self._on_preview(epoch, label, terminal, result),
            over=lambda: self._preview_over(label),
        )
        if request_id is not None:
            self.rendering.add(label)

    def _render_image(
        self, path: str, answer: Callable[[str, dict[str, Any]], None], over: Callable[[], object] = lambda: None,
    ) -> object:
        """`image.render` for `path` in the form this terminal draws; `answer` gets that form and the result."""
        terminal = inline_graphics(self.environ)
        if terminal == INLINE_KITTY and self.color_depth != TRUECOLOR:
            terminal = INLINE_UNICODE
        elif terminal != INLINE_KITTY and getattr(self.terminal, "kitty_graphics", False):
            terminal = INLINE_DIRECT
        cols = max(1, min(PREVIEW_MAX_COLS, self.size[0] - len(RAIL) - len(OUTPUT_INDENT) - len(OUTPUT_MARK)))
        kitty = terminal != INLINE_UNICODE
        # Graphics only for a kitty ask: Hermes answers half-blocks when it is told no graphics, even where its own
        # `display.inline_images` names kitty. A picture placed directly stays within the screen it is placed on.
        params = {"path": path, "cols": cols, "rows": max(1, min(PREVIEW_MAX_ROWS, self.size[1] - 4)),
                  "graphics": kitty, "terminal": INLINE_KITTY if kitty else INLINE_UNICODE}
        return self._request(
            "image.render", params, lambda result: answer(terminal, result),
            on_error=lambda error: over(), on_expiry=lambda seconds: over(),
        )

    def _preview_of(self, asked: str, result: dict[str, Any], column: int) -> Preview | None:
        """The preview to keep from an `image.render` answer, painted at the TUI's colour depth: a kitty image goes to
        the main screen once (its transmit, checked by `preview_from`) and only its placeholder rows are kept, or,
        asked for direct placement, the picture travels with its rows, `column` cells in. A kitty answer to a
        half-block ask is dropped: the terminal cannot show it."""
        preview = preview_from(result)
        if preview is None or (preview.mode == MODE_KITTY and asked == INLINE_UNICODE):
            return None
        preview = preview_at(preview, self.color_depth)
        if preview.mode != MODE_KITTY:
            return preview
        if asked == INLINE_DIRECT:
            max_cols = max(1, self.size[0] - column)
            return placed(preview, column, getattr(self.terminal, "cell_ratio", lambda: 2.0)(), max_cols=max_cols)
        self._send_transmit(preview.image_id, preview.transmit)
        return replace(preview, transmit="")

    def _show_tool_image(self, payload: Mapping[str, Any]) -> None:
        """The image a tool call made or looked at (`image_path`), under the call; once per revision of the file."""
        if payload.get("is_error"):
            return
        path = payload.get("image_path")
        if not isinstance(path, str) or not path or self.color_depth == NO_COLOR or not self.sid:
            return
        try:
            found = os.stat(path)
        except (OSError, ValueError):
            return
        if not stat.S_ISREG(found.st_mode):
            return
        revision = (path, found.st_mtime_ns, found.st_size)
        if revision in self.shown_images:
            return
        self.shown_images[revision] = None
        while len(self.shown_images) > _SHOWN_IMAGES_CAP:
            del self.shown_images[next(iter(self.shown_images))]
        epoch = self.image_epoch

        def answer(asked: str, result: dict[str, Any]) -> None:
            if epoch != self.image_epoch:
                return
            preview = self._preview_of(asked, result, len(OUTPUT_INDENT) + len(OUTPUT_MARK))
            if preview is not None:
                caption = clean_text(os.path.basename(path)) or "image"
                self.transcript.add_aside(ImageBlock(caption, preview))
                self.dirty = True

        self._render_image(path, answer)

    def _draws_images(self) -> bool:
        return self.color_depth != NO_COLOR and bool(
            getattr(self.terminal, "kitty_graphics", False)
            or inline_graphics(self.environ) == INLINE_KITTY
            or supports_omher_media(self.environ)
        )

    def _sync_graphics_session_marker(self) -> None:
        target = ""
        session_key = self.stored_id or getattr(self, "sid", "")
        if self._graphics_announced and self._draws_images() and session_key:
            home = self._omh_home()
            if home is not None:
                target = session_graphics_marker(str(home), session_key, os.getpid())
        if self._graphics_session_marker and self._graphics_session_marker != target:
            _unlink_graphics_marker(self._graphics_session_marker)
            self._graphics_session_marker = ""
        if target and target != self._graphics_session_marker:
            if _touch_graphics_marker(target):
                self._graphics_session_marker = target

    def clear_graphics(self) -> None:
        """Remove this TUI's per-session graphics marker on exit."""
        if self._graphics_session_marker:
            _unlink_graphics_marker(self._graphics_session_marker)
            self._graphics_session_marker = ""

    def announce_graphics(self, path: str) -> None:
        """Leave `path` and the active session marker behind while this terminal draws pictures: the OMH plugin, in
        the gateway, asks for visual follow-ups only then (`visuals_line`)."""
        self._graphics_announced = True
        if not self._draws_images():
            return
        if path:
            _sweep_dead_graphics_markers(os.path.dirname(path))
            _touch_graphics_marker(path)
        self._sync_graphics_session_marker()

    def _preview_over(self, label: str) -> bool:
        """The render for `label` is over (answered, refused or unanswered): an echo that waited for it may print."""
        self.rendering.discard(label)
        self._release_previews()
        return True

    def _on_preview(self, epoch: int, label: str, asked: str, result: dict[str, Any]) -> None:
        """Keep the preview Hermes rendered for the image `label` names, painted at the TUI's colour depth; a kitty
        image goes to the main screen once (its transmit, checked by `preview_from`), and only its placeholder rows
        are kept. A kitty answer to a half-block ask (`asked`) is dropped: the terminal cannot show it. A prompt
        already sent with that image shows it too while its echo is not yet printed."""
        column = len(RAIL) + len(OUTPUT_INDENT) + len(OUTPUT_MARK)
        preview = self._preview_of(asked, result, column) if epoch == self.image_epoch else None
        if preview is not None:
            self.previews.pop(label, None)
            self.previews[label] = preview
            while len(self.previews) > PREVIEW_KEEP:
                del self.previews[next(iter(self.previews))]
            self.transcript.set_user_previews(lambda caption: self.previews.get(caption_label(caption)))
        self._preview_over(label)

    def _send_transmit(self, image_id: int, transmit: str) -> None:
        """Write a kitty image to the terminal once, on the main screen: while the pager or a picker holds the
        alternate screen (whose image store is another, cleared as it is entered) it is owed until that closes."""
        if image_id in self.inline_placed or any(owed == image_id for owed, _transmit in self.transmits_owed):
            return
        if self.pager is not None or self.chains_open:
            self.transmits_owed.append((image_id, transmit))
            return
        self.terminal.write(transmit)
        self.inline_placed.add(image_id)

    def _write_owed_transmits(self) -> None:
        """The kitty images answered while the alternate screen was up, now that the main screen is back."""
        owed, self.transmits_owed = self.transmits_owed, []
        for image_id, transmit in owed:
            self._send_transmit(image_id, transmit)

    def _release_previews(self, everything: bool = False) -> bool:
        """Let go of each echo whose previews are all answered (or refused, or expired), or that has waited
        `PREVIEW_WAIT_SECONDS`, or of every one (`everything`): the next take prints it. True when one went."""
        now, released = self.clock(), False
        for wait in list(self.preview_waits):
            transcript, block, until = wait
            if everything or now >= until or not any(caption_label(image) in self.rendering for image in block.images):
                self.preview_waits.remove(wait)
                transcript.stop_waiting(block)
                released = True
        if released:
            self.dirty = True
        return released

    def _on_image_attached(self, sid: str, result: dict[str, Any]) -> None:
        attachment = attachment_from(result) if result.get("attached") is True else None
        if attachment is None:
            self.transcript.add_notice("/image: Hermes did not attach the file.", NOTICE_WARN)
            return
        self._take_attachment(sid, attachment)
        remainder = as_text(result.get("remainder")).strip()
        if remainder:  # `/image shot.png what is this?` keeps the question for the person to send
            self._into_intake_draft(remainder)

    def _on_clipboard_pasted(self, sid: str, result: dict[str, Any], text_too: bool = False) -> None:
        attachment = attachment_from(result) if result.get("attached") is True else None
        if attachment is None:
            if text_too and sid == self.sid and self._paste_clipboard_text():
                return
            self.transcript.add_notice(as_text(result.get("message")) or "No image found in the clipboard.")
        else:
            self._take_attachment(sid, attachment)

    def _attach_failed(self, command: str, error: dict[str, Any]) -> bool:
        message = as_text(error.get("message")) or "not attached"
        self.transcript.add_notice(f"{command}: {message} ({error.get('code')}).", NOTICE_WARN)
        return True

    def _on_drop(self, sid: str, text: str, result: dict[str, Any]) -> None:
        """An image drop is a token (`_take_attachment`), nothing typed; a file drop types its reference; else the paste.

        Text goes to the draft (`_draft`) whichever session is live: it is the
        person's paste, sent nowhere yet; or into the submit the person made
        while it was out (`_paste_back`). An image Hermes queued for a session
        since left is a notice (`_take_attachment`).
        """
        if result.get("matched") is True and result.get("is_image") is True:
            attachment = attachment_from(result)
            if attachment is not None:
                self._take_attachment(sid, attachment)
            return
        if result.get("matched") is True and as_text(result.get("text")):
            text = as_text(result.get("text"))
        self._paste_back(text)

    def _on_drop_refused(self, text: str) -> bool:
        self._paste_back(text)
        return True

    def _paste_back(self, text: str) -> None:
        """A one-line paste that was no image goes where it was typed: into the submit held for it when the person
        sent before it was answered (`_join_held`), else into the draft."""
        held = self.intake_answering.held if self.intake_answering is not None else None
        if held is not None and not held.cancelled and held in self.held_submits:
            held.text += text
            held.shown = held.shown + text if held.shown else ""
            return
        self._into_intake_draft(text)

    def _intake_draft(self) -> Composer | None:
        """Where what an intake answers goes: the draft of the composer it was typed in (`_owner_draft`); None for one
        typed in the view of an agent no longer listed, whose intakes were dropped with it."""
        intake = self.intake_answering
        return self._owner_draft(intake.owner) if intake is not None else self._draft()

    def _into_intake_draft(self, text: str = "", image: Attachment | None = None) -> None:
        """`text` (or `image`'s token) into the intake's draft (`_intake_draft`): at the caret of a draft in use, after
        a kept child draft's text on a new line (what is kept for an agent is only ever added to); nowhere for an
        agent no longer listed."""
        draft = self._intake_draft()
        if draft is None:
            return
        kept = any(draft is child for child in self.child_drafts.values())
        if image is not None:
            if kept:
                self._give_back(image.label, [image], into=draft)
            else:
                draft.insert_image(image.label, image)
        elif kept:
            self._give_back(text, into=draft)
        else:
            draft.handle(Paste(text))

    def _redraw(self, arg: str) -> None:
        self._full_redraw()

    def _history(self, arg: str) -> None:
        """The blocks held now in a pager that renders each one, details shown, only when a page reaches it; with
        nothing to show, a notice. The transcript on screen (`_screen_transcript`): the viewed subagent's in its
        session view."""
        transcript = self._screen_transcript()
        blocks, dropped = transcript.shown_blocks(), transcript.dropped  # what the pager holds, as it opens

        def rows(index: int, width: int, theme: Theme) -> list[Line]:
            # The alternate screen's image store holds no kitty image: a kitty preview is its caption only there.
            shown = block_rows(blocks[index], width, theme, expanded=True, kitty_previews=False)
            return [*transcript.dropped_rows(width, theme, dropped), *shown] if index == 0 else shown

        pager = HistoryPager("history", count=len(blocks), render=rows)
        # Stops at the first block with rows, the first one but for a reply that was only a line break, and
        # keeps what it rendered for the first frame.
        if pager.shows_nothing(self.size[0], self.theme):
            transcript.add_notice("Nothing in this session's transcript yet.")
            return
        self._show_pager(pager)

    def _details_view(self) -> None:
        """The whole transcript with every detail (thinking, tool output, whole diffs) in the pager, at its end."""
        self._history("")
        if isinstance(self.pager, HistoryPager):
            self.pager.handle_key(Key(END), self.size[1])

    def _question_view(self) -> None:
        """The open question in the pager, every row of it (a long command whole); q or Esc goes back to it as it
        was, with nothing answered, and the pager closes with the question (`_close_slot`)."""
        if self.slot is not None:
            self._sync_draft(self.slot)
            lines = self.slot.whole_lines(self.size[0], self.theme, len(self.waiting_requests))
            self._show_pager(Pager(QUESTION_VIEW_TITLE, lines))
            self.question_view = self.pager

    def _details(self, arg: str) -> None:
        # No notice: its echo is held under a live block (`Transcript.add_command`), the only block the toggle changes.
        self.transcript.toggle_details()

    def _notice_paused_queue(self) -> None:
        if self.pending_queue.paused:
            self.transcript.add_notice(PAUSED_QUEUE_NOTICE, NOTICE_WARN)

    def _update_pending_queue(self, payload: Mapping[str, Any]) -> None:
        if self.shared_gateway:
            was_paused = self.pending_queue.paused
            self.pending_queue.update(payload, self.sid)
            if not was_paused:
                self._notice_paused_queue()

    def _show_queue(self, arg: str) -> None:
        if arg:
            self._edit_pending_queue(arg)
            return
        rows = []
        if self.queued:
            local_label = "Queued in this terminal" if self.pending_queue.rows else "Queued"
            rows.append(f"{local_label} (sent one at a time as each turn ends):")
            rows.extend(f"{number}. {line.shown or line.text}" for number, line in enumerate(self.queued, start=1))
        self.pending_queue.listed = pending = self.pending_queue.rows if self.pending_queue.current else []
        if self.pending_queue.rows and not self.pending_queue.current:
            rows.append("Hermes has not refreshed its queue. Run /queue again after reconnecting.")
        if pending:
            # Both lists count from 1, and only this one takes a number: a local line is edited with ↑.
            rows.append("Held by Hermes (its own numbers; /queue cancel and /queue discard act on this list only):")
            for number, line in enumerate(pending, start=1):
                label, verb = ("lost in restart", "discard") if line.lost else ("queued", "cancel")
                rows.append(f"{number}. [{label}] {line.text}  (/queue {verb} {number})")
            if self.pending_queue.paused:
                rows.append("Discarding a lost turn can start the inputs behind it. Cancel those first if unwanted.")
        self.transcript.add_notice("\n".join(rows) or "Nothing is queued.")

    def _edit_pending_queue(self, arg: str) -> None:
        matched = re.fullmatch(r"(cancel|discard) ([1-9][0-9]{0,5})", " ".join(arg.split()))
        if matched is None:
            self.transcript.add_notice("Usage: /queue, /queue cancel N, or /queue discard N.", NOTICE_WARN)
            return
        if not self.shared_gateway:  # the legacy stdio gateway lists no pending input, so there is nothing to select
            self.transcript.add_notice(QUEUE_CONTROLS_SHARED_ONLY, NOTICE_WARN)
            return
        queue, sid = self.pending_queue, self.sid
        verb, number = matched.groups()
        index = int(number) - 1
        line = queue.listed[index] if index < len(queue.listed) else None
        if not sid or self._switching() or not queue.current or line is None or line not in queue.rows:
            self.transcript.add_notice("That Hermes queue entry is no longer selected. Run /queue again.", NOTICE_WARN)
            return
        if line.lost != (verb == "discard"):
            self.transcript.add_notice("Use cancel for queued input and discard for a lost turn.", NOTICE_WARN)
            return
        if any(call.method in ("prompt.cancel", "prompt.resolve_unknown") for call in self.pending.values()):
            self.transcript.add_notice("Hermes has not answered the previous queue change yet.", NOTICE_WARN)
            return
        params: dict[str, Any] = {"session_id": sid, "admission_id": line.admission_id}
        if line.lost:
            params["execution_generation"] = line.generation
        method = "prompt.resolve_unknown" if line.lost else "prompt.cancel"

        def done(result: dict[str, Any]) -> None:
            if queue is not self.pending_queue or sid != self.sid:
                return
            ref = result.get("ref")
            if (result.get("status") != "terminal" or result.get("admission_id") != line.admission_id
                    or not isinstance(ref, dict) or ref.get("session_id") != sid):
                self.transcript.add_notice("Hermes did not confirm the queue change. Run /queue to check.", NOTICE_WARN)
            elif not line.lost and result.get("outcome") != "cancelled":
                self.transcript.add_notice("Hermes reports that input already finished.")
            else:
                self.transcript.add_notice("Lost turn settled." if line.lost else "Queued input cancelled.", NOTICE_OK)

        def unanswered(seconds: float) -> None:
            if queue is self.pending_queue and sid == self.sid:
                self.transcript.add_notice(f"No queue receipt after {seconds:g} s. Run /queue to check.", NOTICE_WARN)

        self._request(method, params, done, lambda _error: queue is not self.pending_queue or sid != self.sid, unanswered)

    def _logs(self, arg: str) -> None:
        own = self.faults.lines()  # the TUI's own (`FaultLog`), after the gateway's
        tail = self.client.stderr_tail() + own
        if tail:
            title = "gateway and OMH TUI stderr (memory only)" if own else "gateway stderr (memory only)"
            # As painted: escapes and controls gone and tabs as spaces, so a cell is the column it shows on.
            self._open_pager(title, [(Span(clean_text(line)),) for line in tail])
        else:  # /logs has no echo: during a turn this waits under what runs
            self.transcript.add_aside(NoticeBlock("The gateway has written nothing to stderr."))

    def _dag(self, arg: str) -> None:
        """The session's delegation graph as boxes in the pager (`DagPager`), drawn from the HUD's newest read at
        every frame or from persisted run history when no live graph is active; it sends nothing anywhere."""
        from .dag_history import DagHistoryContext, DagHistoryReader, context_valid

        hud_payload = self.hud.payload if self.hud is not None else None
        has_live = dag_page_lines(hud_payload, self.size[0], self.theme) is not None
        stored = self.stored_id
        home = self.environ.get("OMH_HOME") or ""
        hermes_home = self.environ.get("HERMES_HOME") or ""
        ctx = DagHistoryContext(omh_home=home, hermes_home=hermes_home, session_id=stored)
        history_enabled = context_valid(ctx)
        if not has_live and not history_enabled:
            # /dag has no echo: during a turn this waits under what runs
            self.transcript.add_aside(NoticeBlock(NO_DELEGATION_GRAPH))
            return
        from .dag_evidence import read_handoff, read_step_evidence

        if history_enabled and self.dag_history_reader is None:
            self.dag_history_reader = (self.make_dag_history_reader or DagHistoryReader)(clock=self.wall_clock)
        reader = self.dag_history_reader if history_enabled else None

        def _same_session() -> bool:
            return (
                bool(stored)
                and self.stored_id == stored
                and (self.environ.get("OMH_HOME") or "") == home
                and (self.environ.get("HERMES_HOME") or "") == hermes_home
            )

        def _select_pin(pin: Any) -> None:
            if reader is not None and _same_session():
                reader.select(ctx, pin=pin)

        def _refresh_history() -> None:
            if reader is not None and _same_session():
                reader.refresh()

        self._show_pager(DagPager(
            "delegation graph",
            payload=lambda: self.hud.payload if self.hud is not None else None,
            read_handoff=lambda node: read_handoff(home, stored, node),
            read_handoff_for_pin=lambda node, owner: read_handoff(
                home, stored, node, owner_session_id=owner, hermes_home=hermes_home or None
            ),
            read_step_evidence=lambda node: read_step_evidence(home, stored, node),
            read_step_evidence_for_pin=lambda node, owner: read_step_evidence(
                home, stored, node, owner_session_id=owner, hermes_home=hermes_home or None
            ),
            same_session=_same_session,
            read_at=lambda: self.hud.received_at if self.hud is not None else None,
            depth=self.color_depth,
            clock=self.wall_clock,  # the HUD poller stamps its reads with the wall clock
            monotonic_clock=self.clock,
            aura=self._aura_phase,
            history_enabled=history_enabled,
            on_select_pin=_select_pin if reader is not None else None,
            on_refresh_history=_refresh_history if reader is not None else None,
        ))
        if reader is not None:
            reader.start(ctx, wake=self._wake_loop)

    def _open_dag_evidence(self, node_key: str) -> bool:
        """Open DagPager directly on one persisted node's exact attempt-scoped evidence."""
        from copy import deepcopy

        from .dag_evidence import read_handoff, read_step_evidence, selected_node
        from .dag_pager import DagPager

        stored = self.stored_id
        if not stored:
            return False
        payload = self.hud.payload if self.hud is not None else None
        if selected_node(payload, node_key, allow_settled=True) is None:
            return False
        frozen_payload = deepcopy(payload)
        frozen_read_at = self.hud.received_at if self.hud is not None else None
        home = self.environ.get("OMH_HOME") or ""
        hermes_home = self.environ.get("HERMES_HOME") or ""

        def _same_session() -> bool:
            return (
                bool(stored)
                and self.stored_id == stored
                and (self.environ.get("OMH_HOME") or "") == home
                and (self.environ.get("HERMES_HOME") or "") == hermes_home
            )

        self._show_pager(DagPager(
            "delegation graph",
            payload=lambda: frozen_payload,
            read_handoff=lambda node: read_handoff(home, stored, node),
            read_handoff_for_pin=lambda node, owner: read_handoff(
                home, stored, node, owner_session_id=owner, hermes_home=hermes_home or None
            ),
            read_step_evidence=lambda node: read_step_evidence(home, stored, node),
            read_step_evidence_for_pin=lambda node, owner: read_step_evidence(
                home, stored, node, owner_session_id=owner, hermes_home=hermes_home or None
            ),
            same_session=_same_session,
            read_at=lambda: frozen_read_at,
            depth=self.color_depth,
            clock=self.wall_clock,
            monotonic_clock=self.clock,
            aura=self._aura_phase,
            node=node_key,
            initial_evidence=True,
        ))
        return True

    def _take_dag_history(self) -> None:
        reader = self.dag_history_reader
        snapshot = reader.take() if reader is not None else None
        if snapshot is None:
            return
        if isinstance(self.pager, DagPager) and snapshot.context.session_id == self.stored_id:
            if (
                snapshot.context.omh_home == (self.environ.get("OMH_HOME") or "")
                and snapshot.context.hermes_home == (self.environ.get("HERMES_HOME") or "")
            ):
                if self.pager.take_history(snapshot):
                    self.dirty = True
                if snapshot.status == "empty" and self.pager.nothing_to_show():
                    # No live graph and no saved run: `/dag` says so in one line, as it did before history.
                    self._leave_pager()
                    self.transcript.add_aside(NoticeBlock(NO_DELEGATION_GRAPH))
                    self.dirty = True

    def _stop_dag_history_reader(self) -> None:
        if self.dag_history_reader is not None:
            self.dag_history_reader.stop()

    def _dag_resume_context(self) -> DagHistoryContext:
        return DagHistoryContext(
            omh_home=self.environ.get("OMH_HOME") or "",
            hermes_home=self.environ.get("HERMES_HOME") or "",
            session_id=self.stored_id,
        )

    def _cancel_dag_resume(self) -> None:
        self.dag_resume_pending = None
        if self.dag_resume_reader is not None:
            self.dag_resume_reader.cancel()

    def _schedule_dag_resume(self, anchors: list[DagResumeAnchor]) -> None:
        self._cancel_dag_resume()
        if not anchors or self.viewing is not None:
            return
        ctx = self._dag_resume_context()
        if not context_valid(ctx):
            return
        if self.dag_resume_reader is None:
            self.dag_resume_reader = (self.make_dag_resume_reader or DagResumeReader)(clock=self.wall_clock)
        generation = self.dag_resume_reader.request(ctx, anchors, wake=self._wake_loop)
        if generation <= 0:
            return
        self.dag_resume_pending = _DagResumeFence(
            context=ctx,
            generation=generation,
            transcript=self.transcript,
            authority_epoch=self.authority_epoch,
        )

    def _take_dag_resume(self) -> None:
        pending = self.dag_resume_pending
        reader = self.dag_resume_reader
        if pending is None or reader is None:
            return
        if (
            pending.transcript is not self.transcript
            or pending.authority_epoch != self.authority_epoch
            or pending.context != self._dag_resume_context()
        ):
            self._cancel_dag_resume()
            return
        snapshot = pending.deferred
        if snapshot is None:
            snapshot = reader.take(expected_context=pending.context, min_generation=pending.generation)
            if snapshot is None or snapshot.generation != pending.generation:
                return
            pending.deferred = snapshot
        if self.viewing is not None or self.pager is not None or self._busy():
            return
        self.dag_resume_pending = None
        if snapshot.status != "ok" or not snapshot.items:
            return
        to_insert: list[tuple[str, dag_block.DagBlock]] = []
        for item in snapshot.items:
            if item.status != "ok" or item.graph is None:
                continue
            run_id = item.resolved_pin.run_id if item.resolved_pin is not None else item.anchor.run_id
            owner_id = (
                item.resolved_pin.owner_session_id
                if item.resolved_pin is not None
                else item.anchor.owner_session_id
            )
            title = dag_block.saved_title(item.graph, run_id=run_id)
            block = dag_block.DagBlock(
                title,
                item.graph,
                done=True,
                saved=True,
                run_id=run_id,
                owner_session_id=owner_id,
            )
            to_insert.append((item.anchor.anchor_id, block))
        if not to_insert:
            return
        if self.transcript.insert_saved_dag_blocks(to_insert):
            self._full_redraw()
            self.dirty = True

    def _stop_diff_reader(self) -> None:
        if self.diff_reader is not None:
            self.diff_reader.stop()

    def _invalidate_diff_pager(self, reason: str) -> None:
        self._stop_diff_reader()
        from .diff_pager import DiffPager

        if isinstance(self.pager, DiffPager):
            self.pager.invalidate_workspace(reason)
            self.dirty = True

    def _diff(self, arg: str) -> None:
        """Open the active session workspace's read-only Git diff in a pager (`DiffPager`)."""
        from .diff_pager import DIFF_TITLE, DIFF_USAGE, DiffContext, DiffMode, DiffPager, DiffReader, parse_diff_arg

        mode = parse_diff_arg(arg)
        if mode is None:
            self.transcript.add_notice(DIFF_USAGE, NOTICE_WARN)
            return
        if not self.session_cwd:
            self.transcript.add_notice("Diff unavailable · session workspace unknown", NOTICE_WARN)
            return
        if self.diff_reader is None:
            self.diff_reader = (self.make_diff_reader or DiffReader)(environ=self.environ, clock=self.wall_clock)
        reader = self.diff_reader
        sid = self.sid
        cwd = self.session_cwd

        def _on_mode_change(new_mode: DiffMode) -> None:
            if not self.session_cwd or self.sid != sid or self.session_cwd != cwd:
                self._invalidate_diff_pager("session workspace changed" if self.session_cwd else "session workspace unknown")
                return
            reader.select(DiffContext(sid, cwd, new_mode))

        def _on_refresh() -> None:
            if not self.session_cwd or self.sid != sid or self.session_cwd != cwd:
                self._invalidate_diff_pager("session workspace changed" if self.session_cwd else "session workspace unknown")
                return
            reader.refresh()

        pager = DiffPager(
            DIFF_TITLE,
            session_id=sid,
            cwd=cwd,
            mode=mode,
            home=self.environ.get("HOME", ""),
            clock=self.wall_clock,
            on_mode_change=_on_mode_change,
            on_refresh=_on_refresh,
        )
        self._show_pager(pager)
        reader.start(DiffContext(sid, cwd, mode), wake=self._wake_loop)

    def _take_diff(self) -> None:
        reader = self.diff_reader
        if reader is None:
            return
        from .diff_pager import DiffPager

        if not isinstance(self.pager, DiffPager):
            reader.take()
            return
        snapshot = reader.take(self.pager.current_context())
        if snapshot is None:
            return
        if snapshot.context.session_id == self.sid and snapshot.context.cwd == self.session_cwd:
            if self.pager.apply_snapshot(snapshot):
                self.dirty = True

    def _places_hub(self) -> PlacesHub | None:
        if self._places_reader is None:
            return None
        from .places_hub import PlacesHub

        return self.pager if isinstance(self.pager, PlacesHub) else None

    def _places_link(self, arg: str) -> None:
        from .places_store import PLACES_ORDER

        wanted = arg.strip().lower()
        place = next((place for place in PLACES_ORDER if place == wanted), None)
        if wanted and place is None:
            self.transcript.add_notice("Use /places [inbox|signals|artifacts|board|bots].")
        else:
            self._open_places(place)

    def _open_places(self, place: PlaceName | None = None) -> None:
        from .places_hub import ITEM_CHANGED, SIZE_NOTICE, PlacesHub
        from .places_initiatives import (
            InitiativePreferenceStore, preferences_path, rank_ctrl_s_landing, read_visits, visits_path)
        from .places_reader import PlacesReader

        if not PlacesHub.fits(*self.size):
            self.transcript.add_notice(SIZE_NOTICE)
            return
        home = self.history_file.parent.expanduser() if self.history_file is not None else None
        profile = self.launch_profile or (home.name if home and home.parent.name == "profiles" else "default")
        principal = str(home or "")
        epoch = str(self._session_generation)
        prefs_path = preferences_path(self._omh_home(), profile)
        prefs_key = (prefs_path, profile)
        prefs = self._places_prefs.get(prefs_key)
        if prefs is None:
            prefs = InitiativePreferenceStore()
            self._places_prefs[prefs_key] = prefs
        previous = {name: snap for name, snap in self._places_cache.items()
                    if (snap.fence.profile, snap.fence.principal, snap.fence.connection_epoch)
                    == (profile, principal, epoch)}
        fallback = self._places_last or "bots"
        selected = place or fallback
        rank_pending = place is None
        rank_reads: dict[PlaceName, PlacesSnapshot] = {}
        callbacks: SimpleQueue[Callable[[], None]] = SimpleQueue()

        def soon(callback: Callable[[], None]) -> None:
            callbacks.put(callback)
            self._wake_loop()

        def ticket_board() -> str | None:
            from .kanban_actions import KanbanClient

            return KanbanClient(self.environ).ticket_board()

        # Only this alternate screen owns these callbacks. Closing drops the queue and fences off pending RPCs.
        reader = PlacesReader(home=home, profile=profile, principal=principal, connection_epoch=epoch,
                              session_id=self.sid, rpc_request=self.request_places if self.shared_gateway else None,
                              preferences=prefs, preferences_path=prefs_path, ticket_board=ticket_board,
                              expected_inode=next((s.inspection.root_inode for s in previous.values()
                                                   if s.inspection.ok), None),
                              call_soon=soon, on_snapshot=lambda snap: soon(lambda: accept(snap)))
        armed: tuple[str, str, ActionTarget, PlacesSnapshot, Composer, object, int] | None = None
        bots_started = False
        board_busy = board_again = False

        def current(snap: PlacesSnapshot) -> bool:
            return self.pager is hub and self._places_reader is reader and snap.fence == reader.current_fence()

        def live_root(snap: PlacesSnapshot) -> bool:
            from .places_store import inspect_canonical_scope

            return snap.inspection.ok and inspect_canonical_scope(
                home, profile=profile, principal=principal, connection_epoch=epoch,
                expected_inode=snap.inspection.root_inode,
            ) == snap.inspection

        def accept(snap: PlacesSnapshot) -> None:
            nonlocal bots_started, board_busy, board_again, rank_pending
            active = reader.current_fence()
            if active is None or replace(active, view=snap.view) != snap.fence or snap is not reader.take(snap.view):
                return
            if snap.view in ("inbox", "signals"):
                first = False
                rank_reads[snap.view] = snap
                if len(rank_reads) == 2:
                    first, rank_pending = rank_pending, False
                    # Both reads must be of the same profile and connection: rows never cross a scope change.
                    scopes = {(read.fence.profile, read.fence.principal, read.fence.connection_epoch)
                              for read in rank_reads.values()}
                    if len(scopes) == 1 and all(read.inspection.ok for read in rank_reads.values()):
                        hub.take_needs(rank_reads["inbox"], rank_reads["signals"])
                        self.dirty = True
                if first:
                    inbox, signals = rank_reads["inbox"], rank_reads["signals"]
                    if signals.inspection.ok:
                        old_signals = self._places_cache.get("signals")
                        self._places_cache["signals"] = signals
                        self._count_places(signals, old_signals)
                    decision = rank_ctrl_s_landing(
                        inbox=inbox.inbox if inbox.inspection.ok else None,
                        initiatives=signals.initiatives if signals.inspection.ok else (), last_place=fallback,
                    )
                    if decision.target_id is not None:
                        hub._landing = (decision.place, decision.target_id)
                    if decision.place != hub.place:
                        hub.select_place(decision.place)
                    hub.show_needs()
            if not current(snap):
                return
            old = self._places_cache.get(snap.view)
            if not snap.inspection.ok:
                self._places_cache.clear()
                self.set_places_counts()
            else:
                self._places_cache[snap.view] = snap
            self._count_places(snap, old)
            hub.take(snap)
            self.dirty = True
            if not snap.inspection.ok:
                if self._places_bots is not None:
                    self._places_bots.stop()
                bots_started = False
                return
            if snap.view == "bots":
                from .bot_board import BoardReader

                if self._places_bots is None:
                    self._places_bots = (self.make_board_reader or BoardReader)(
                        self.environ, clock=self.wall_clock, interval=None,
                    )
                if not bots_started:
                    self._places_bots.start(self._wake_loop)
                    self._places_bots.show(hub.bot_view)
                    bots_started = True
                else:
                    self._places_bots.refresh()
            elif snap.view == "signals":
                hub.ticket_board_ok = bool(snap.signals and snap.signals.ticket_board)
            elif snap.view == "board":
                if board_busy:
                    board_again = True
                    return
                from .kanban_actions import IO_ERRORS, KanbanClient, KanbanError

                board_busy = True

                def finish(tickets: Sequence[Any], banner: str) -> None:
                    nonlocal board_busy, board_again
                    board_busy = False
                    if current(snap):
                        valid = live_root(snap)
                        hub.take_board(tickets if valid else (), banner=banner if valid
                                       else "Canonical scope changed; reopen Places.")
                        self.dirty = True
                    if board_again and hub.place == "board" and (latest := reader.take()) is not None:
                        board_again = False
                        accept(latest)

                def read_board() -> None:
                    try:
                        client = KanbanClient(self.environ)
                        tickets, banner = client.list(client.board(), details=True), ""
                    except (KanbanError, *IO_ERRORS):
                        tickets, banner = [], "Kanban Board unavailable."
                    soon(lambda: finish(tickets, banner))

                Thread(target=read_board, name="omh-places-board", daemon=True).start()

        def select(name: PlaceName) -> None:
            nonlocal armed, bots_started, rank_pending
            rank_pending = False
            armed = None
            self._places_last = name
            if self._places_bots is not None and name != "bots":
                self._places_bots.stop()
                bots_started = False
            reader.open(name)

        def bot_view(view: Any) -> None:
            if bots_started and self._places_bots is not None:
                self._places_bots.show(view)

        def invalidate(event: str) -> None:
            if not self.places_live:
                return
            # An open question stays: the hub withdraws it if the read this starts changes the item it is about.
            if hub.place == "bots" and event in ("sessions.changed", "cron.changed", "bot_relay.outbox.pending"):
                reader.refresh()
            else:
                reader.invalidate(event)

        def action_state(
            key: str, target: ActionTarget,
        ) -> tuple[str, str, ActionTarget, PlacesSnapshot, Composer, object, int] | None:
            snap = reader.take()
            if snap is None or not current(snap) or not live_root(snap) or self.decoder.unfocused_at is not None:
                return None
            draft = self._draft()
            prompt = self._places_action_prompt(key, target, snap)
            return (prompt, key, target, snap, draft, self._draft_version(draft), draft.caret) if prompt else None

        def prepare(key: str, target: ActionTarget) -> str | None:
            nonlocal armed
            armed = action_state(key, target)
            return armed[0] if armed is not None else None

        def confirm(key: str, target: ActionTarget) -> None:
            nonlocal armed
            expected, armed = armed, None
            state = action_state(key, target)
            # A newer read of the same scope may have come between the question and `y`. The question must still be
            # the same one, about this very target as that read has it, over the same draft.
            if (expected is not None and state is not None and state[:3] == expected[:3]
                    and state[3].fence == expected[3].fence and state[4] is expected[4] and state[5:] == expected[5:]):
                self._run_places_action(key, target, state[3], reader, hub)
            else:
                hub.say(ITEM_CHANGED)

        def cancel_landing() -> None:
            nonlocal rank_pending
            rank_pending = False

        hub = PlacesHub(selected, on_place=select, on_refresh=lambda name: reader.refresh(name), on_bot_view=bot_view,
                        on_inbox_detail=lambda entry: self._places_detail(entry, reader, hub, soon),
                        on_source_transcript=lambda row, sid: self._places_source_transcript(row, sid, reader, hub, soon, live_root),
                        prepare_action=prepare, on_confirm=confirm,
                        on_copy=lambda text: self._copy_selection(text).text,
                        visited=read_visits(visits_path(prefs_path)) if prefs_path is not None else None)
        hub.ticket_board_ok = False
        hub.resize(*self.size)
        self._show_pager(hub)
        self._places_reader, self._places_callbacks = reader, callbacks
        self._places_visit = (visits_path(prefs_path), hub) if prefs_path is not None else None
        self.set_places_view_invalidator(invalidate)
        select(selected)
        self._places_cancel_landing = cancel_landing
        if place is None:
            rank_pending = True
            for name in ("inbox", "signals"):
                if name != selected:
                    reader.refresh(name)

    def _count_places(self, snap: PlacesSnapshot, previous: PlacesSnapshot | None) -> None:
        # The first authoritative Inbox read is a baseline, not a batch of new notifications.
        inbox, signals = self._places_inbox, self._places_signals
        if snap.view == "inbox":
            inbox = 0
            if snap.inbox is not None and snap.inbox.source_state.status == "ok" and not snap.inbox.read_only_fallback:
                ids = {row.id for row in snap.inbox.items if row.unread}
                if self._places_seen_inbox is None:
                    self._places_seen_inbox = ids
                else:
                    self._places_seen_inbox.intersection_update(ids)
                inbox = max(0, snap.inbox.unread_count - len(self._places_seen_inbox))
                if previous is None:
                    inbox = 0
        elif snap.view == "signals":
            # A watch that needs action is the chip's own count already (`watch_pulse`).
            signals = (sum(card.status == "active" and card.source != "watch" for card in snap.initiatives)
                       if snap.inspection.ok else 0)
        self.set_places_counts(inbox=inbox, signals=signals)

    def _take_places(self) -> None:
        try:
            receipt = self._places_promotion_receipt.get_nowait()
        except Empty:
            pass
        else:
            self._places_promotion = False
            self.transcript.add_notice(receipt)
            self.dirty = True
        callbacks = self._places_callbacks
        if callbacks is None:
            return
        for _ in range(32):
            try:
                callback = callbacks.get_nowait()
            except Empty:
                break
            callback()
            if callbacks is not self._places_callbacks:
                return
        else:
            self._wake_loop()
        hub = self._places_hub()
        reader = self._places_reader
        if hub is None or reader is None or self._places_bots is None or hub.place != "bots":
            return
        scope, board = reader.take(), self._places_bots.take()
        if (scope is not None and scope.fence == reader.current_fence() and scope.inspection.ok
                and board is not None):
            self.dirty |= hub.take_bots(board)

    def _stop_places(self) -> None:
        self._places_view_invalidator = None
        if self._places_visit is not None:
            path, hub = self._places_visit
            self._places_visit = None
            if hub.looked and self._places_reader is not None:
                self._places_reader.save_visits(path, hub.looked)
        if self._places_reader is not None:
            self._places_reader.stop()
        if self._places_bots is not None:
            self._places_bots.close()
        self._places_reader = self._places_bots = self._places_callbacks = None
        self._places_cancel_landing = None
        if not self.places_live:
            self.set_places_counts()  # no event would say when they stop being true

    def _reset_places_scope(self) -> None:
        if self._places_reader is not None:
            self._leave_pager()
        self._places_cache.clear()
        self._places_seen_inbox = None
        self.set_places_counts()

    def _places_detail(
        self, entry: InboxEntry, reader: PlacesReader, hub: PlacesHub,
        soon: Callable[[Callable[[], None]], None],
    ) -> None:
        from .bot_board import MessageRow, read_messages
        from .places_store import sanitize_inline, sanitize_inert_text

        snap = reader.take()
        if snap is None or snap.fence != reader.current_fence() or not snap.inspection.ok:
            return
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", entry.session_id):
            return

        def show(messages: Sequence[MessageRow], *, error: str = "") -> None:
            if (hub is self.pager and reader.current_fence() == snap.fence
                    and hub.take_inbox_transcript(entry, messages, error=error)):
                self.dirty = True

        if entry.source == "gateway":
            def answer(result: dict[str, Any]) -> None:
                rows = result.get(contract.TRANSCRIPT_ROWS)
                if isinstance(rows, list):
                    show(tuple(MessageRow(sanitize_inline(row.get("role")), sanitize_inert_text(
                        # A tool display row has no `text`: Hermes sends its name and a short argument preview.
                        (as_text(row.get("text", row.get("content")))
                         or ": ".join(filter(None, (as_text(row.get("name")), as_text(row.get("context"))))))[:8192],
                    )[0], 0.0) for row in rows[-40:] if isinstance(row, dict)))
                else:
                    show((), error="malformed transcript response")

            def refused(error: dict[str, Any]) -> bool:
                show((), error=as_text(error.get("message")) or "request refused")
                return True

            self._request("session.transcript", {"session_id": entry.session_id, "limit": 40, "order": "latest"},
                          answer, refused, on_expiry=lambda _seconds: show((), error="request timed out"))
        elif (home := snap.inspection.resolved_root) is not None:
            def read_local() -> None:
                messages, _, problem = read_messages(home, entry.session_id, keep_lines=True)
                soon(lambda: show(messages, error=problem))

            Thread(target=read_local, name="omh-places-transcript", daemon=True).start()

    def _places_source_transcript(
        self, row_id: str, session_id: str, reader: PlacesReader, hub: PlacesHub,
        soon: Callable[[Callable[[], None]], None], live_root: Callable[[PlacesSnapshot], bool],
    ) -> None:
        from .bot_board import read_messages

        snap = reader.take()
        if snap is None or snap.fence != reader.current_fence() or not live_root(snap):
            return
        home = snap.inspection.resolved_root

        def read_local() -> None:
            if home is None:
                messages, session, problem = (), None, "its store is not on this machine"
            else:
                messages, session, problem = read_messages(home, session_id, keep_lines=True, visible_only=True)
            if session is None and not problem:
                problem = "that chat is no longer stored"

            def show() -> None:
                if (hub is self.pager and reader.current_fence() == snap.fence
                        and reader.take() is snap and live_root(snap)
                        and hub.take_source_transcript(row_id, session_id, messages, error=problem)):
                    self.dirty = True

            soon(show)

        Thread(target=read_local, name="omh-places-transcript", daemon=True).start()

    def _places_action_prompt(self, key: str, target: ActionTarget, snap: PlacesSnapshot) -> str | None:
        from .places_initiatives import InitiativeCard
        from .places_store import InboxEntry

        if snap.status not in ("ok", "no_change"):
            return None
        if key in ("m", "n") and isinstance(target, InboxEntry):
            if (snap.inbox is None or target not in snap.inbox.items or target.profile != snap.fence.profile
                    or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", target.session_id)):
                return None
            if key == "m":
                if (self.places_live and target.source == "gateway" and target.can_mark_read and not target.running
                        and not snap.inbox.read_only_fallback and target.unread):
                    return "Mark this Inbox run read?"
            elif (self.sid and not self._switching() and self.slot is None and not self.waiting_requests
                  and not self._busy() and not self.queued and not self.intakes and self.viewing is None):
                return "Start a new empty chat? It only names this run; your draft stays."
        if key == "s" and self._places_draft_text(target, snap):
            return ("Replace your unsent draft with this reference?" if self._live_draft_nonempty()
                    else "Stage this reference in the composer without sending?")
        if (isinstance(target, InitiativeCard) and target in snap.initiatives
                and target.profile == snap.fence.profile and target.connection_epoch == snap.fence.connection_epoch):
            if target.muted:
                return "Unmute this signal rule here? What it hid shows again." if key == "u" else None
            if target.dismissed:
                return "Bring this dismissed signal back?" if key == "u" else None
            if target.status != "active":
                return None
            if key == "d":
                return "Dismiss this signal here? It comes back if it happens again."
            if key == "z":
                return "Snooze this signal here for 24 hours, repeats included? u wakes it."
            if key == "u":
                return ("Mute this suggestion rule? Underlying reports stay readable."
                        if target.source == "suggestion"
                        else "Mute this signal rule here? Underlying reports stay readable.")
            if key == "p" and target.structured_diagnosis and not self._places_promotion:
                if snap.signals is not None and snap.signals.ticket_board:
                    return f"Board {snap.signals.ticket_board}: create a triage ticket from this verified signal?"
        return None

    @staticmethod
    def _places_draft_text(target: ActionTarget, snap: PlacesSnapshot) -> str:
        from .places_initiatives import InitiativeCard
        from .places_store import ArtifactEntry, InboxEntry, sanitize_inline, sanitize_inert_text

        if isinstance(target, InboxEntry) and snap.inbox is not None and target in snap.inbox.items:
            title, text, ref = target.job_name, target.preview, target.session_id
        elif isinstance(target, ArtifactEntry) and snap.artifacts is not None and target in snap.artifacts.items:
            title, text, ref = target.title, target.preview_text, target.id
        elif isinstance(target, InitiativeCard) and target in snap.initiatives:
            title, text, ref = target.title, target.summary, target.incident_key
        else:
            return ""
        return sanitize_inert_text(f"Places reference: {sanitize_inline(title)} ({sanitize_inline(ref)})\n\n{text}")[0].rstrip()

    def _run_places_action(
        self, key: str, target: ActionTarget, snap: PlacesSnapshot, reader: PlacesReader, hub: PlacesHub,
    ) -> None:
        from .places_initiatives import InitiativeCard
        from .places_store import InboxEntry

        if key == "m" and isinstance(target, InboxEntry):
            def done(_result: dict[str, Any]) -> None:
                # Even if the pager closed during the write, don't rank this stale row on the next open.
                if self._places_cache.get("inbox") is snap:
                    self._places_cache.pop("inbox", None)
                    self.set_places_counts(signals=self._places_signals)
                if hub is self.pager and reader.current_fence() == snap.fence:
                    reader.refresh()

            def refused(_reason: str) -> None:
                said = "Could not mark this Inbox run read."
                if hub is self.pager:
                    hub.say(said)
                else:
                    self.transcript.add_notice(said)
                self.dirty = True

            self.request_places("inbox.read", {"profile": target.profile, "session_id": target.session_id, "read": True},
                                done, refused)
        elif key == "n" and isinstance(target, InboxEntry):
            self._leave_pager()
            self._new_places_chat(target)
        elif key == "s":
            text = self._places_draft_text(target, snap)
            self._leave_pager()
            draft = self._draft()
            self._keep_draft(draft, text)
            draft.replace(0, len(draft.text), text)
            if draft.vim:
                draft.set_vim(True)
        elif key in ("d", "u", "z") and isinstance(target, InitiativeCard):
            from .places_initiatives import project_initiatives

            action = ("dismiss" if key == "d" else "snooze" if key == "z" else "unmute" if target.muted
                      else "restore" if target.dismissed else "mute")

            def warn_unwritable() -> None:
                said = "Saved signal preference in memory only; could not write preferences file."
                hub.say(said)
                self.transcript.add_notice(said)
                self.dirty = True

            committed = reader.apply_preference(action, target, on_save_error=warn_unwritable)
            if committed is None:
                dismissed, muted_keys = reader.preferences.snapshot()
                initiatives = project_initiatives(
                    snap.signals,
                    previous=snap.initiatives,
                    dismissed=dismissed,
                    muted_keys=muted_keys,
                    profile=snap.fence.profile,
                    connection_epoch=snap.fence.connection_epoch,
                    canonical_lineage=snap.fence.principal,
                )
                committed = replace(snap, initiatives=initiatives)
            old = self._places_cache.get("signals")
            self._places_cache["signals"] = committed
            self._count_places(committed, old)
            hub.take(committed)
        elif key == "p" and isinstance(target, InitiativeCard):
            self._promote_places_signal(target, snap)
        self.dirty = True

    def _new_places_chat(self, entry: InboxEntry) -> None:
        from .places_store import sanitize_inline

        owner = self.sid, self._session_generation
        self._cancel_view_open()
        self.switch_counter += 1
        seq = self.switch_seq = self.switch_counter

        def opened(result: dict[str, Any]) -> None:
            if self._stale_switch(seq, result):
                return
            if (owner != (self.sid, self._session_generation) or self.slot is not None or self.waiting_requests
                    or self._busy() or self.queued or self.intakes or self.switch_held):
                if (opened_id := as_text(result.get("session_id"))) and opened_id != self.sid:
                    self._request("session.close", {"session_id": opened_id}, lambda _result: None, lambda _error: True)
                self.transcript.add_notice("Chat changed while opening a new session. Kept the current session.")
                return
            self._on_new_session(result, seq)
            self.transcript.add_notice(f"Inbox reference: {sanitize_inline(entry.job_name)} ({entry.session_id}).")

        self._request("session.create", self._create_params(), opened,
                      lambda error: self._on_create_refused(error, seq), switch=NEW_SESSION_LINE, switch_seq=seq)

    def _promote_places_signal(self, target: InitiativeCard, snap: PlacesSnapshot) -> None:
        from hashlib import sha256
        from .kanban_actions import IO_ERRORS, KanbanClient, KanbanError, TITLE_LIMIT
        from .places_initiatives import durable_card_key
        from .places_store import sanitize_inline

        title = sanitize_inline(target.title, max_chars=TITLE_LIMIT) or "Places signal"
        body = self._places_draft_text(target, snap)
        key = "places-" + sha256(durable_card_key(target).encode()).hexdigest()
        client = KanbanClient(self.environ)
        board = snap.signals.ticket_board if snap.signals else None
        if not board:
            return
        self._places_promotion = True

        def promote() -> None:
            from .places_store import inspect_canonical_scope

            try:
                verdict = inspect_canonical_scope(
                    snap.inspection.resolved_root, profile=snap.fence.profile, principal=snap.fence.principal,
                    connection_epoch=snap.fence.connection_epoch, expected_inode=snap.inspection.root_inode,
                )
                if not verdict.ok or client.ticket_board() != board:
                    raise KanbanError(f"Canonical scope or {board} board is unavailable or no longer current.")
                result = client.create_triage_worktree_ticket(
                    board=board, title=title, body=body, idempotency_key=key, require_worktree=False)
                notice = f"Kanban triage ticket: {board}:{sanitize_inline(result.get('task_id'))}."
            except (KanbanError, *IO_ERRORS) as error:
                notice = f"Could not promote the signal: {sanitize_inline(error)}"
            self._places_promotion_receipt.put(notice)
            self._wake_loop()

        Thread(target=promote, name="omh-places-promote", daemon=True).start()

    def _bots(self, arg: str) -> None:
        """This machine's Hermes profiles, their gateways and sessions, read-only, in the pager (`BotBoard`).

        What it shows is read by a `BoardReader` thread for as long as the
        board is open; nothing it does is sent anywhere.
        """
        from .bot_board import BoardReader, BotBoard  # on demand: a session that never opens the board never loads it

        if self.board_reader is None:
            self.board_reader = (self.make_board_reader or BoardReader)(self.environ, clock=self.wall_clock)
        reader = self.board_reader
        self._show_pager(BotBoard("bots", show=reader.show, refresh=reader.refresh, clock=self.wall_clock))
        reader.start(self._wake_loop)

    def _watches(self, arg: str) -> None:
        """Browse watches or open an explicitly targeted action strip."""
        mode, _, target = arg.strip().partition(" ")
        if mode.lower() == "act":
            profile, sep, job_id = target.strip().partition(":")
            if not sep or not profile or not job_id:
                self.transcript.add_notice("Use /watches act PROFILE:JOB_ID, or press a in Watch detail.")
                return
            self._open_watch_actions(profile, job_id)
            return
        from .bot_board import BoardReader, BoardView, BotBoard  # on demand, like `_bots`

        if self.board_reader is None:
            self.board_reader = (self.make_board_reader or BoardReader)(self.environ, clock=self.wall_clock)
        reader = self.board_reader
        board = BotBoard(
            "bots",
            show=reader.show,
            refresh=reader.refresh,
            clock=self.wall_clock,
            view=BoardView(tab="watches"),
        )
        if arg.strip().lower() == "new":
            board.open_new_watch()
        self._show_pager(board)
        reader.start(self._wake_loop)
        reader.show(board.view)

    def _watch_actions_available(self) -> bool:
        return self.size[0] >= 40 and self._kanban_available() and self.kanban_focus is None

    def _open_watch_actions(self, profile: str, job_id: str) -> None:
        if not self._watch_actions_available():
            self.transcript.add_notice("Watch actions need a terminal at least 40 columns wide and room beneath the composer.")
            return
        if self.watch_actions is not None and self.watch_actions.working:
            self.transcript.add_notice("A watch action is already in progress.")
            return
        from .launch import BOTS_HOME_ENV
        from .watch_action_view import WatchActionStrip
        from .watch_actions import WatchActions

        root = self.environ.get(BOTS_HOME_ENV) or self.environ.get("HERMES_HOME")
        if not root:
            self.transcript.add_notice("The Hermes home for watch actions is unavailable.")
            return
        self.watch_actions = WatchActionStrip(WatchActions(Path(root), self.environ), profile, job_id, self._wake_loop)
        self.escape_armed = None
        self.dirty = True

    def _stage_watch_draft(self, prompt: str) -> None:
        """Stage a new-watch prompt into the composer in INSERT mode, guarding any live draft."""
        def apply(draft: Composer, _approved: object = None) -> None:
            draft.replace(0, len(draft.text), prompt)
            if draft.vim:
                draft.set_vim(True)
            self.dirty = True

        if self._live_draft_nonempty():
            self._confirm_draft_effect(
                "Replace the current draft with the watch prompt?",
                "Replace draft",
                apply,
            )
            return
        apply(self._draft())

    def _take_watch_pulse(self) -> None:
        if self.watch_pulse is not None and self.watch_pulse.take():
            self.dirty = True

    def _kanban_help_text(self) -> str:
        return "\n".join((
            "Kanban commands:",
            "  /kanban                     Open inline board workspace (or resume paused/saved workspace)",
            "  /kanban needs               Open Needs You lens (keeps any saved draft)",
            "  /kanban all                 Open read-only all-boards Needs You (/kanban needs all)",
            "  /kanban ticket [BOARD/]ID   Inspect a ticket directly on its board",
            "  /kanban board BOARD         Open and pin a board locally",
            "  /kanban new [BOARD]         Open the inline ticket creation form",
            "  /kanban resume              Resume the suspended workspace or saved draft",
            "  /kanban help                Show this help",
            "",
            "Strip & workspace keys:",
            "  Down (last composer line) enters Kanban keeping your chat draft and caret.",
            "  w expands the strip on the same ticket; i stages BOARD/ID into the composer (never sends).",
            "  Enter inspect · l Runs · J/K next/prev ticket · 1-6 lens · B previous board · N all boards · ? keys · Esc back.",
        ))

    def _activate_kanban_view(self, view: KanbanView) -> None:
        previous = self.kanban_focus
        if previous is not None and previous is not view:
            self._suspend_kanban(previous)
        if (
            self.kanban_suspended is not None
            and self.kanban_suspended is not view
            and not self.kanban_suspended.has_active_draft
        ):
            self.kanban_suspended.stop_live_follow()
            self.kanban_suspended = None
            self._refill_kanban_slot()
        self.kanban_focus = view
        self.escape_armed = None
        self.dirty = True

    def _expand_kanban_ticket(self, client: Any, ref: Any) -> None:
        from .kanban_actions import Ticket

        current = self.kanban_focus
        if (
            current is not None
            and not current.activity
            and current.page == "list"
            and current.board == ref.board
            and any(t.ref == ref for t in current._visible())
        ):
            current._keep_selection(Ticket(ref, "", ""))
            self.dirty = True
            return
        seed = current.target() if current is not None else None
        selected = seed if seed is not None and seed.ref == ref else Ticket(ref, "", "")
        expanded = self._build_kanban_view(client, board=ref.board)
        expanded.selected = selected
        expanded.expand_ref = ref
        self._activate_kanban_view(expanded)

    def _stage_kanban_ticket(self, ref: Any) -> None:
        token = f"{ref.board}/{ref.id}"
        view = self.kanban_focus
        if self.composer.masked:
            if view is not None:
                view.message = "Cannot stage a ticket reference into a masked prompt."
            return
        existing = self.composer.text
        prefix = " " if existing and not existing[-1].isspace() else ""
        end = len(existing)
        self.composer.replace(end, end, prefix + token)
        if view is not None:
            view.message = f"Staged {token} in composer (not sent)."
        self.dirty = True

    def _kanban(self, arg: str) -> None:
        from .kanban_actions import SLUG, TASK_ID, KanbanClient, KanbanError, Ticket, TicketRef  # on demand

        parts = arg.strip().split()
        cmd = parts[0].lower() if parts else ""
        usage = "Use /kanban [needs | all | ticket [BOARD/]ID | board BOARD | new [BOARD] | resume | help]."
        if cmd in ("help", "?") and len(parts) == 1:
            self._show_output("/kanban help", self._kanban_help_text(), whole=True)
            return
        valid = (
            (cmd == "" and not parts)
            or (cmd in ("needs", "resume", "all") and len(parts) == 1)
            or (cmd == "needs" and len(parts) == 2 and parts[1].lower() == "all")
            or (cmd in ("ticket", "board") and len(parts) == 2)
            or (cmd == "new" and len(parts) in (1, 2))
        )
        if not valid:
            self.transcript.add_notice(usage)
            return
        self._settle_kanban()
        if not self._kanban_available():
            self.transcript.add_notice("Kanban needs room beneath the composer.")
            return
        if cmd == "resume" or (cmd == "" and self.kanban_suspended is not None):
            if self.kanban_suspended is None:
                self.transcript.add_notice("No suspended Kanban workspace to resume.")
                return
            resumed = self.kanban_suspended
            previous = self.kanban_focus
            if previous is not None and previous is not resumed:
                previous.stop_live_follow()
                self.kanban_suspended = previous if previous.has_active_draft else None
            else:
                self.kanban_suspended = None
            self._refill_kanban_slot()
            self.kanban_focus = resumed
            self.escape_armed = None
            self.dirty = True
            return
        client = KanbanClient(self.environ)
        if cmd == "all" or (cmd == "needs" and len(parts) == 2):
            seed = Ticket(TicketRef("default", "t_00000000"), "", "")
            view = self._build_kanban_view(client, (seed,), needs_you=True)
            view.tickets.clear()
            view.needs_you_count = None
            view.total_matching = 0
            view.board_total = 0
            view.board, view._board_unloaded = "", True
            view._load_all_boards()
            self._activate_kanban_view(view)
            return
        if cmd == "board":
            board_slug = parts[1]
            if not SLUG.fullmatch(board_slug):
                self.transcript.add_notice("Invalid board name.")
                return
            self._activate_kanban_view(self._build_kanban_view(client, board=board_slug))
            return
        if cmd == "ticket":
            raw_target = parts[1]
            if "/" in raw_target:
                board_slug, _, ticket_id = raw_target.partition("/")
                if not SLUG.fullmatch(board_slug) or not TASK_ID.fullmatch(ticket_id):
                    self.transcript.add_notice("Use /kanban ticket [BOARD/]ID with a valid board and ticket ID.")
                    return
            else:
                ticket_id = raw_target
                if not TASK_ID.fullmatch(ticket_id):
                    self.transcript.add_notice("Use /kanban ticket [BOARD/]ID with a valid ticket ID.")
                    return
                board_slug = (
                    (self.kanban_focus.board if self.kanban_focus is not None else "")
                    or (self.kanban_suspended.board if self.kanban_suspended is not None else "")
                )
                if not board_slug:
                    try:
                        board_slug = client.board()
                    except KanbanError as error:
                        self.transcript.add_notice(str(error), NOTICE_WARN)
                        return
            ref = TicketRef(board_slug, ticket_id)
            view = self._build_kanban_view(client, (Ticket(ref, ticket_id, ""),), board=board_slug)
            view.tickets.clear()
            view._board_unloaded = True
            view.needs_you_count = None
            view.total_matching = 0
            view.board_total = 0
            view._load_inspector_board = True
            view.open_inspector(ref)
            self._activate_kanban_view(view)
            return
        if cmd == "new":
            if len(parts) == 2:
                board_slug = parts[1]
                if not SLUG.fullmatch(board_slug):
                    self.transcript.add_notice("Invalid board name.")
                    return
            else:
                board_slug = (
                    (self.kanban_focus.board if self.kanban_focus is not None else "")
                    or (self.kanban_suspended.board if self.kanban_suspended is not None else "")
                )
                if not board_slug:
                    try:
                        board_slug = client.board()
                    except KanbanError as error:
                        self.transcript.add_notice(str(error), NOTICE_WARN)
                        return
            seed = Ticket(TicketRef(board_slug, "t_00000000"), "", "")
            view = self._build_kanban_view(client, (seed,), board=board_slug)
            view.tickets.clear()
            view._board_unloaded = True
            view.needs_you_count = None
            view.total_matching = 0
            view.board_total = 0
            if view.on_create is None:
                self.transcript.add_notice("Ticket creation is unavailable here.")
                return
            try:
                view.on_create(view)
            except KanbanError as error:
                self.transcript.add_notice(str(error), NOTICE_WARN)
                return
            self._activate_kanban_view(view)
            return
        self._activate_kanban_view(self._build_kanban_view(client, needs_you=cmd == "needs"))

    def _build_kanban_view(
        self,
        client: Any,
        tickets: Sequence[Any] = (),
        *,
        activity: bool = False,
        needs_you: bool = False,
        board: str = "",
    ) -> KanbanView:
        from .kanban_view import KanbanView

        def on_expand(ref: Any) -> None:
            self._expand_kanban_ticket(client, ref)

        if not hasattr(client, "root"):
            return KanbanView(
                client,  # type: ignore[arg-type]
                self._wake_loop,
                tickets,  # type: ignore[arg-type]
                activity=activity,
                needs_you=needs_you,
                board=board,
                on_expand=on_expand,
                on_stage_ticket=self._stage_kanban_ticket,
                blocked_actions=self.kanban_blocked_actions,
            )

        from .kanban_guards import GuardedHermesClient, PreconditionPin
        from .kanban_lifecycle import GuardedLifecycleExecutor, make_lifecycle_action_provider
        from .kanban_operations import BulkTarget, KanbanOperationsService, open_operations_subpage
        from .kanban_ticket import create_ticket_integration

        kanban_root = getattr(client, "root", None)
        kanban_home = str(kanban_root) if kanban_root is not None else None
        guard_client = GuardedHermesClient(self.environ, kanban_home=kanban_home)
        ticket_int = create_ticket_integration(
            self.environ,
            root=kanban_root,
            guarded_client=guard_client,
        )
        lifecycle_exec = GuardedLifecycleExecutor(client, guard_client)  # type: ignore[arg-type]
        lifecycle_provider = make_lifecycle_action_provider(guard_client)
        ops_service = KanbanOperationsService(
            self.environ,
            kanban_home=kanban_home,
            guarded_client=guard_client,
            copy_fn=lambda command: self._copy_selection(command).level == "success",
        )
        _ticket_only_keys = frozenset({"drilldown", "edit", "link", "attach"})

        def action_provider(ticket: object, board_info: object = None) -> tuple[object, ...]:
            opts = list(lifecycle_provider(ticket, board_info))  # type: ignore[arg-type]
            seen = {o.action.key for o in opts}
            for opt in ticket_int.action_provider(ticket, board_info):  # type: ignore[arg-type]
                if opt.action.key in _ticket_only_keys and opt.action.key not in seen:
                    opts.append(opt)
                    seen.add(opt.action.key)
            return tuple(opts)

        def on_action(view: KanbanView, ticket: object, chosen: object) -> bool:
            return ticket_int.open_action(view, ticket.ref, chosen.action.key)  # type: ignore[attr-defined]

        def action_executor(
            ticket: object, action: object, text: str, pin: PreconditionPin | None,
        ) -> tuple[object | None, str]:
            if pin is None:
                from .kanban_actions import RefreshRequired

                raise RefreshRequired("Nothing was submitted: reopen actions to load a fresh ticket snapshot.")
            profiles = tuple(client.profiles()) if action.key in {"assign", "reassign"} else ()  # type: ignore[attr-defined]
            res = lifecycle_exec.execute(ticket, action, text, pin=pin, profiles=profiles)  # type: ignore[arg-type]
            return (res.ticket, res.message)

        def on_operations(view: KanbanView) -> None:
            current = view.current()
            focus_target = BulkTarget.from_ticket(current) if current is not None else None
            if view.marked:
                selection = tuple(BulkTarget.from_ticket(ticket) for ticket in view.operation_tickets())
                source = "marked"
            elif focus_target is not None:
                selection = (focus_target,)
                source = "focus"
            else:
                selection = ()
                source = "none"
            board_slug = view.board or (client.board() if hasattr(client, "board") else "default")
            open_operations_subpage(
                view,
                ops_service,
                board=board_slug,
                selection=selection,
                focus_target=focus_target,
                selection_source=source,
            )

        return KanbanView(
            client,  # type: ignore[arg-type]
            self._wake_loop,
            tickets,  # type: ignore[arg-type]
            activity=activity,
            needs_you=needs_you,
            board=board,
            action_provider=action_provider,  # type: ignore[arg-type]
            detail_loader=ticket_int.load_detail,
            on_create=ticket_int.on_create,
            on_action=on_action,
            action_executor=action_executor,  # type: ignore[arg-type]
            on_operations=on_operations,
            on_expand=on_expand,
            on_stage_ticket=self._stage_kanban_ticket,
            blocked_actions=self.kanban_blocked_actions,
        )

    def _kanban_available(self) -> bool:
        cols, rows = self.size
        view = self.kanban_focus
        if view is not None and view.activity:
            payload = self.hud.payload if self.hud is not None else None
            if self.roster.agents or graph_is_dag(payload):
                return False  # the roster or DAG owns the strip now, not an invisible ticket
        return (self._composer_open() and self.pager is None and self.colon is None and self.proofread_review is None
                and not self._menu_rows() and self.tell_draft is None and self.agent_steer is None
                and self.rewind is None and not self.composer.visual and not self.composer.pending
                and rows >= 7 and not is_tiny(rows, cols))

    def _composer_down_would_move(self) -> bool:
        """Whether plain Down would move within the composer (another visual/logical row) or step history."""
        composer = self.composer
        if not composer.masked and composer.history_index is not None:
            return True
        if not composer.text:
            return False
        from .composer import _cluster_index, _locate

        if composer._avail is not None:
            shape, rows = composer._rows(composer._avail)
        else:
            shape = composer._measured()
            shape, rows = composer._rows(sum(width or 0 for width in shape.widths) + 1)
        row, _col = _locate(rows, shape.widths, _cluster_index(shape.bounds, composer.caret))
        return row + 1 < len(rows)

    def _kanban_can_open(self) -> bool:
        if self.kanban_focus is not None or not self._kanban_available():
            return False
        payload = self.hud.payload if self.hud is not None else None
        if self.roster.agents or (
            isinstance(payload, Mapping)
            and not payload.get("error")
            and graph_is_dag(payload)
            and not (dag_run_summary(payload["delegation_graph"]) or self._run_gone(payload["delegation_graph"]))
        ):
            return False
        return not self._composer_down_would_move()

    @staticmethod
    def _kanban_view_has_typed_draft(view: KanbanView) -> bool:
        if view.page == "form" and view.form is not None:
            return bool(view.form.text)
        if view.page == "subpage" and view._subpage is not None:
            for attr in ("title_composer", "body_composer", "composer", "_composer", "input_composer", "confirm_composer"):
                field = getattr(view._subpage, attr, None)
                if field is not None and getattr(field, "text", ""):
                    return True
        return False

    def _suspend_kanban(self, view: KanbanView) -> None:
        view.stop_live_follow()
        if not view.activity or view.has_active_draft:
            keep_existing = (
                self.kanban_suspended is not None
                and self.kanban_suspended is not view
                and self.kanban_suspended.has_active_draft
                and (
                    not view.has_active_draft
                    or self._kanban_view_has_typed_draft(self.kanban_suspended)
                    or not self._kanban_view_has_typed_draft(view)
                )
            )
            loser = view if keep_existing else self.kanban_suspended
            if not keep_existing:
                self.kanban_suspended = view
                if view in self.kanban_parked:
                    self.kanban_parked.remove(view)
            if loser is not None and loser is not self.kanban_suspended:
                loser.stop_live_follow()
                if (loser.writing or self._kanban_view_has_typed_draft(loser)) and loser not in self.kanban_parked:
                    self.kanban_parked.append(loser)
                    self.transcript.add_notice("Two Kanban drafts are kept: /kanban resume brings back each in turn.")

    def _refill_kanban_slot(self) -> None:
        if self.kanban_suspended is None and self.kanban_parked:
            self.kanban_suspended = self.kanban_parked.pop()

    def _settle_kanban(self) -> None:
        view = self.kanban_focus
        if view is not None and not view.writing and not self._kanban_available():
            self._suspend_kanban(view)
            self.kanban_focus = None

    def _poll_kanban_needs(self, *, force: bool = False) -> None:
        now = self.clock()
        if self._kanban_needs_pending or (not force and now - self._kanban_needs_at < 2.0):
            return
        self._kanban_needs_pending = True
        self._kanban_needs_at = now
        environ = dict(self.environ)
        pinned = ""
        if self.kanban_focus is not None and self.kanban_focus.board:
            pinned = self.kanban_focus.board
        elif self.kanban_suspended is not None and self.kanban_suspended.board:
            pinned = self.kanban_suspended.board
        elif self.hud is not None and isinstance(self.hud.payload, Mapping):
            kanban_meta = self.hud.payload.get("kanban")
            if isinstance(kanban_meta, Mapping) and isinstance(kanban_meta.get("board"), str):
                pinned = kanban_meta["board"].strip()
        results = self._kanban_needs_results
        wake = self._wake_loop

        def read() -> None:
            from .kanban_actions import KanbanClient, KanbanError

            board = pinned
            count: int | None = None
            present = True
            try:
                client = KanbanClient(environ)
                present = False
                if not board:
                    try:
                        board = client.board()
                    except KanbanError:
                        board = ""
                if board and not client.fenced:
                    try:
                        path = client._path(board)
                        present = (
                            not path.is_symlink()
                            and not path.parent.is_symlink()
                            and (path.is_file() or path.with_name("board.json").is_file())
                        )
                    except (KanbanError, OSError):
                        present = False
                count = client.needs_you_count(board or None)
                if count is None:
                    present = True
            except (KanbanError, OSError):
                count = None
                present = True
            finally:
                results.put((board, count, present))
                wake()

        thread = Thread(target=read, name="omh-kanban-needs", daemon=True)
        self._kanban_needs_thread = thread
        thread.start()

    def _take_kanban_needs(self) -> None:
        latest: tuple[str, int | None, bool] | None = None
        while True:
            try:
                latest = self._kanban_needs_results.get_nowait()
            except Empty:
                break
        if latest is None:
            return
        self._kanban_needs_pending = False
        board, count, present = latest
        changed = (
            not self.kanban_needs_known
            or self.kanban_needs_board != board
            or self.kanban_needs_you != count
            or self.kanban_needs_board_present != present
        )
        self.kanban_needs_board = board
        self.kanban_needs_you = count
        self.kanban_needs_board_present = present
        self.kanban_needs_known = True
        if changed:
            self.dirty = True

    def _sync_kanban_needs_from_view(self, view: KanbanView) -> None:
        if view.needs_you_count is not None:
            self.kanban_needs_board = view.board or self.kanban_needs_board
            self.kanban_needs_you = view.needs_you_count
            self.kanban_needs_board_present = True
            self.kanban_needs_known = True
        elif not view.activity and view.problem:
            self.kanban_needs_board = view.board or self.kanban_needs_board
            self.kanban_needs_you = None
            self.kanban_needs_board_present = True
            self.kanban_needs_known = True
        if view.message and view.activity:
            self._poll_kanban_needs(force=True)

    def _kanban_display_key(self, event: Key | Paste) -> bool:
        """Ctrl+L and Ctrl+Z work over the Kanban strip as they do whatever has the keys (`_display_key`); Ctrl+O
        too, except over open controls, where the details view would close the strip and drop a half-typed reply."""
        view = self.kanban_focus
        if view is None or (view.has_controls and isinstance(event, Key) and event.char == "o"):
            return False
        return self._display_key(event)

    def _kanban_interrupts(self, event: Key | Paste) -> bool:
        """Esc while a ticket write is in flight and a turn runs: the write cannot be cancelled and keeps its
        receipt, so the press does what it does with no strip, which is to stop the turn (`_escape`)."""
        view = self.kanban_focus
        if view is None or not view.writing or not isinstance(event, Key) or event.name != ESCAPE:
            return False
        return self._busy() and self._escape(event)

    def _kanban_key(self, event: Key | Paste) -> bool:
        self._settle_kanban()
        view = self.kanban_focus
        if view is not None:
            if not self._kanban_available():
                return False
            if not view.handle_key(event, max(self.kanban_room, 1)):
                view.stop_live_follow()
                self.kanban_focus = None
                if not view.activity or view.message:
                    self._poll_kanban_needs(force=True)
            return True
        if not isinstance(event, Key):
            return False
        enter = (event.name == DOWN and not event.ctrl and not event.alt and not event.shift) or (
            not self.composer.text and event.char == "n" and list_nav_step(event) == 1
        )
        if not enter or not self.kanban_rows or not self._kanban_can_open():
            return False
        from .kanban_actions import KanbanClient  # on demand
        from .kanban_view import activity_tickets

        tickets = activity_tickets(self.kanban_rows)
        if not tickets:
            return False
        self.kanban_focus = self._build_kanban_view(KanbanClient(self.environ), tickets, activity=True)
        self.escape_armed = None
        return True

    def _click_kanban_row(self, ref: Any) -> bool:
        self._settle_kanban()
        if not self._kanban_available():
            return False
        view = self.kanban_focus
        if view is not None:
            if view.click_ticket(ref):
                self.escape_armed = None
                self.dirty = True
                return True
            return False
        if not self.kanban_rows:
            return False
        from .kanban_actions import KanbanClient  # on demand
        from .kanban_view import activity_tickets

        tickets = activity_tickets(self.kanban_rows)
        if not any(ticket.ref == ref for ticket in tickets):
            return False
        view = self._build_kanban_view(KanbanClient(self.environ), tickets, activity=True)
        if not view.click_ticket(ref):
            return False
        self.kanban_focus = view
        self.escape_armed = None
        self.dirty = True
        return True

    def _take_board(self) -> None:
        reader = self.board_reader
        snapshot = reader.take() if reader is not None else None
        if snapshot is None:
            return
        from .bot_board import BotBoard  # loaded once `_bots` made the reader

        if isinstance(self.pager, BotBoard):
            self.pager.take(snapshot)
            self.dirty = True

    def _stop_board_reader(self) -> None:
        if self.board_reader is not None:
            self.board_reader.stop()

    def _copy(self, arg: str) -> None:
        # A reply held back as a possible cancellation sentinel is not on the screen, so not the one to copy.
        last = next((block for block in reversed(self.transcript.blocks) if isinstance(block, AssistantBlock)
                     and (block.done or not may_become_interrupt_sentinel(block.text))), None)
        if last is None or not last.text.strip():
            self.transcript.add_notice("No reply to copy yet.")
            return
        # "replace", as `Terminal.write` encodes: a lone surrogate (JSON can carry one) is copied as the "?" the
        # screen shows, not as bytes that are no UTF-8 for the terminal to put on the clipboard.
        data = last.text.strip().encode("utf-8", "replace")
        self.terminal.write(OSC52_COPY.format(base64.b64encode(data).decode("ascii")))
        if herdr_drops(self.environ, len(data)):
            self.transcript.add_notice(f"Not copied ({HERDR_TOO_LARGE}).", NOTICE_WARN)
            return
        self.transcript.add_notice("Copied the last reply to the clipboard (OSC 52; the terminal must allow it).")

    def _pager_mouse(self, event: Mouse) -> None:
        """A report while the pager is open: the pager scrolls or selects, and what a drag or a double or triple click
        picked goes to the clipboard, its footer saying what happened (`_copy_selection`)."""
        pager = self.pager
        if pager is None:
            return
        text = pager.handle_mouse(event, self.size[1], self.clock())
        self.dirty = True
        if text:
            pager.note = self._copy_selection(text).line(self.size[0], self.theme)
            self.copy_noted_at = self.clock()

    def _screen_mouse(self, event: Mouse) -> None:
        """A report on the main screen while it takes the mouse (`_takes_mouse`), not a click the agent list or the
        /theme picker took: the pager's selection over the rows the live region printed.

        The wheel up hands the mouse to the terminal (`wheel_lent`): reports go
        off, so the next notches scroll the terminal's own scrollback, as in
        any shell, and the next key takes them back; the wheel down does
        nothing, nor does the wheel while a drag is under way or over the
        agent list. A press starts a drag, or picks a word or a
        row (`Selection`); the text a release or a double or triple click picks
        goes to the clipboard without the rail or any other gutter cell, and
        the notice row says what the copy did. Rows are read only where
        `LiveRegion.doc_row` is certain of them, never guessed: a press on a
        row it is not (the shell's output above the session, an earlier
        region's after Ctrl+Z) selects nothing and opens nothing (only Ctrl+O
        opens the transcript view); a drag carried over such
        a row stops at the nearest row it is certain of, and one under the
        region's last row is on that row. Nothing happens while the screen is
        being redrawn for a new size, a pager is open or the TUI does not
        take the mouse.
        """
        rows = self.size[1]
        if not self._takes_mouse() or self.pager is not None or self.redraw_at is not None:
            return
        last = self.region.last_row(rows)
        if last is None:
            return
        now = self.clock()
        selection = self.selection
        if event.button in (WHEEL_UP, WHEEL_DOWN):
            over_list = last - (event.y - 1) in self.clickable  # the agent list's rows: the wheel does nothing there
            if event.pressed and event.button == WHEEL_UP and not selection.dragging and not over_list:
                self._drop_selection()
                self.wheel_lent = True
                self._set_mouse(False)  # this notch is spent; the terminal scrolls on the next ones
            return
        row = min(event.y - 1, last)  # a report counts from 1; one under the region is on its last row
        stable = self._last_stable_doc()
        if event.button == BUTTON_LEFT and event.pressed and not event.motion:
            doc = self.region.doc_row(row, rows)
            if doc is not None and doc > stable:
                doc = None  # a live row that changes on its own (the working row, the info line): nothing to select
            self._copied(selection.press(None if doc is None else (doc, event.x - 1), now, self._printed_line))
        elif event.motion and event.pressed:
            doc = next((found for at in range(row, last + 1) if (found := self.region.doc_row(at, rows)) is not None),
                       None)
            if doc is not None:
                # Over a live row that changes on its own, the drag runs to the end of the last row that does not.
                selection.move((doc, event.x - 1) if doc <= stable else (stable, ROW_END))
        elif not event.pressed:
            self._copied(selection.release(now, self._printed_line))
        self._note_selected_lines()
        self.dirty = True

    def _last_stable_doc(self) -> int:
        """The last printed row a drag on the main screen may hold (`LiveRegion.doc_row`): never the info line or the
        agent view under it, and while a turn runs never the working row, its tip or anything under them, which
        change every tick and would drop the selection (`_keep_selection_true`) as soon as a drag reached them."""
        budget, first = self.frame_budget, self.region.flushed_rows
        if budget is None:
            return first - 1
        limit = budget.total - budget.agents - budget.agents_gap - budget.info  # the info line's row
        working = min(self._working_rows(), budget.tail)
        if working:
            limit = min(limit, budget.tail + budget.pad - working)
        return first + limit - 1

    def _note_selected_lines(self) -> None:
        """Keep each selected row's text as the screen shows it now, to tell later whether the row still shows it."""
        held = self.selection.rows
        self.selected_lines = {} if held is None else {
            doc: _copied_part(self.region.doc_line(doc) or ()) for doc in range(held[0], held[1] + 1)}

    def _keep_selection_true(self, stable: Sequence[Line], lines: Sequence[Line]) -> None:
        """Before a frame that flushes `stable` and draws `lines`: let the main screen's selection go, copying nothing,
        where it would no longer hold what the screen showed when it was made.

        A row keeps its number (`LiveRegion.doc_row`) while lines leave the
        region's top for the rows above it, but the region's own rows are only
        a frame: a notice flushed above the region, a new tail row or the
        composer growing puts other lines at the same numbers. So each
        selected row's line is compared with the one the frame leaves there;
        any difference ends the selection, highlight and all, and a drag still
        held copies nothing on release. A selection already copied (released)
        goes at the first frame that flushes, which would otherwise paint its
        rows above the region plain and reversed again for every flush.
        """
        held = self.selection.rows
        if held is None:
            return
        if not self.selection.dragging and stable:
            self._drop_selection()
            return
        first = self.region.flushed_rows
        for doc in range(held[0], held[1] + 1):
            index = doc - first
            if index < 0:  # a row above the region: as flushed, unless this frame's flush pushes it out of what is kept
                after = self.region.doc_line(doc) if first + len(stable) - doc <= FLUSHED_KEPT else None
            elif index < len(stable):
                after = stable[index]
            else:
                after = lines[index - len(stable)] if index - len(stable) < len(lines) else None
            if (None if after is None else _copied_part(after)) != self.selected_lines.get(doc):
                if self.selection.dragging:  # nothing copied yet: say why the release will copy nothing
                    self.copy_note = Notification(SELECTION_DROPPED_NOTE, "warn", "")
                    self.copy_noted_at = self.clock()
                self._drop_selection()  # a released one already copied: it goes quietly, its copy notice stays
                return

    def _copy_key_dropped(self, event: Key | Paste | Mouse) -> bool:
        """The first Ctrl+C within COPY_NOTE_SECONDS of a drag that copied on the main screen only lets the selection go:
        on a terminal that copies with Ctrl+C (Windows Terminal, VS Code), the person pressing it after a drag means
        to copy, not to interrupt the turn, clear the draft or arm the exit. True when it did."""
        if not (isinstance(event, Key) and event.name == CHAR and event.ctrl and event.char == "c" and not event.alt):
            return False
        copied, self.copied_at = self.copied_at, None
        if self.pager is not None or copied is None or self.clock() - copied >= COPY_NOTE_SECONDS:
            return False
        self.selection.clear()
        self.selected_lines = {}
        self.copy_note = None
        self.dirty = True
        return True

    def _printed_line(self, doc: int) -> Line:
        """Printed row `doc`'s line, for the main screen's selection; () for one the live region no longer holds."""
        return self.region.doc_line(doc) or ()

    def _copied(self, text: str) -> None:
        """`text`, picked on the main screen, to the clipboard, the notice row saying what that did; nothing for ""."""
        if text:
            self.copy_note = self._copy_selection(text)
            self.copy_noted_at = self.copied_at = self.clock()

    def _drop_selection(self) -> None:
        """Let the main screen's selection go; the next frame paints its rows as they were."""
        if self.selection.rows is not None:
            self.selection.clear()
            self.selected_lines = {}
            self.dirty = True

    def _selection_marks(self) -> dict[int, tuple[int, int]]:
        """The main screen's selection as the live region shows it: its first and last column on each printed row."""
        held = self.selection.rows
        if held is None:
            return {}
        return {doc: span for doc in range(held[0], held[1] + 1) if (span := self.selection.span_on(doc)) is not None}

    def _takes_mouse(self) -> bool:
        """Whether the main screen takes the mouse (a drag selects, the wheel up hands it to the terminal until the next
        key): unless OMH_TUI_MOUSE=0 leaves the wheel and selection to the terminal there."""
        return self.environ.get(MOUSE_ENV) != MOUSE_NATIVE

    def _take_main_mouse(self, clicks: bool) -> None:
        """Mouse reports on the main screen after a frame: with a held button's motion wherever the TUI takes the mouse
        (`_takes_mouse`), else only while something takes `clicks` (the agent list, the /theme picker), and either way
        only while the row a report lands on is certain; none while the wheel lent the mouse to the terminal."""
        certain = self.region.last_row(self.size[1]) is not None
        if self._takes_mouse():
            self._set_mouse(certain and not self.wheel_lent, drag=True)
        else:
            self._set_mouse(clicks and certain)

    def _copy_selection(self, text: str) -> Notification:
        """Put `text` on the clipboard by `copy_route`, and the notice that says so: copied when OSC 52 went to a
        terminal that honours it or `pbcopy` succeeded, sent otherwise (OSC 52 is never answered, so nothing confirms
        it)."""
        # "replace", as `_copy` encodes: a lone surrogate is copied as the "?" the screen shows.
        data = text.encode("utf-8", "replace")
        route = copy_route(self.environ, self.platform, self.tmux_over_ssh, len(data))
        if route == COPY_PBCOPY and self.pbcopy(text):
            confirmed = True
        else:
            self.terminal.write(OSC52_COPY.format(base64.b64encode(data).decode("ascii")))
            confirmed = route == COPY_OSC52
        if confirmed:
            return Notification(COPIED_NOTE.format(count=len(text)), "success", "")
        if route == COPY_TOO_LARGE:
            return Notification(COPY_DROPPED_NOTE.format(why=HERDR_TOO_LARGE), "warn", "")
        why = OSC52_IN_TMUX if self.environ.get("TMUX") else OSC52_UNCONFIRMED
        return Notification(COPY_SENT_NOTE.format(why=why), "warn", "")

    def _theme(self, arg: str) -> None:
        """`/theme <name>` picks a palette, `/theme auto|light|dark` the background it is measured against; alone, both.

        Either redraws the screen, so the rows above are repainted in it.
        """
        choice = arg.strip().lower()
        if not choice:
            self.launch_picker = LaunchPicker(self.launch_look)
            self.dirty = True
            return
        if choice in LAUNCH_PRESETS:
            self._keep_launch_look(choice)
            return
        if choice in BACKGROUND_MODES:
            self.background_mode = choice
        elif theme_for_name(arg) or theme_for_skin_name(arg):
            self.theme = theme_named(arg)
        else:
            self.transcript.add_notice(LAUNCH_NO_NAME_NOTICE.format(
                name=arg, themes=", ".join(theme_names()), looks=", ".join(LAUNCH_PRESETS)), NOTICE_WARN)
            return
        self.theme = self._themed()
        if choice in BACKGROUND_MODES:
            self.transcript.add_notice(f"Theme {self.theme.name} {self._background_text()}.")
            if self._wallpaper_side_held():
                self._say_wallpaper_side_held()
        else:
            self.transcript.add_notice(f"Theme {self.theme.name} applies to this session; `omh theme` keeps it.")
        self._full_redraw()

    def _shown_look(self) -> str:
        """The launch look drawn now: the /theme picker's highlight while it is open, else the one in use."""
        return self.launch_picker.highlighted if self.launch_picker is not None else self.launch_look

    def _badge_forms(self) -> tuple[Line, ...]:
        """`[⚚ OMH Native]` in the shown look and its shorter forms (`frame.badge_forms`), for the info line's left
        end; none on a tiny terminal, which keeps its one line for what the keys do. Built again only when the look or
        the theme changed."""
        if is_tiny(self.size[1], self.size[0]):
            return ()
        key = (self._shown_look(), self.theme, self.color_depth)
        if self.badge_cache[0] == key:
            return self.badge_cache[1]
        background = self._surface()
        surface = surface_for(self._skin(), background)
        ink = BLACK if is_light(surface) else WHITE
        palette = launch_palette(self._shown_look(), surface)
        if palette.sweep or palette.faces:  # the spectrum's hues across the letters, or the look's own colour
            native = launch_wordmark(NATIVE_WORD, self._skin(), background, palette)
        else:  # graphite: its turquoise, the one hue it has
            native = (Span(NATIVE_WORD, Style(fg=lifted_colour(palette.spark, surface, TEXT_CONTRAST, ink), bold=True)),)
        name = Style(fg=lifted_colour(OMH_SILVER, surface, TEXT_CONTRAST, ink), depth=self.color_depth)
        if self.color_depth == NO_COLOR:
            native = tuple(Span(span.text, replace(span.style, depth=NO_COLOR)) for span in native)
        forms = badge_forms(self.theme, self._launch_paint().look.brand, native, name, __version__)
        self.badge_cache = (key, forms)
        return forms

    def _launch_paint(self) -> LaunchPaint:
        """The shown look's card colours against the theme's background, painted at this terminal's depth."""
        background = self._surface()
        palette = launch_palette(self._shown_look(), surface_for(self._skin(), background))
        look = launch_styles(self._skin(), background, palette)
        if self.color_depth == NO_COLOR:
            look = LaunchStyles(*(replace(style, depth=NO_COLOR) for style in (look.brand, look.label, look.edge)))
        return LaunchPaint(self.theme, look)

    def _launch_facts(self) -> LaunchFacts:
        row = self.last_session_row
        return LaunchFacts(
            model=self.model, effort=self.effort, session=self.stored_id,
            last_title=row.label if row is not None else "", last_id=row.id if row is not None else "",
            last_count=row.message_count if row is not None else 0,
            skills_pending=self.launch_layout and self.skills_due is not None and self.clock() < self.skills_due,
            skill_commands=self.skill_count if self.catalog_received and not self.catalog_warning else 0,
        )

    def _card_lines(self, cols: int, room: int) -> list[Line]:
        """Refit the card to the current width and look, preserving the facts it entered scrollback with."""
        facts, skills = self.kept_card or (self._launch_facts(), self.session_skills)
        look, paint = self._shown_look(), self._launch_paint()
        # What's new under the card, a blank row between: its longest form the card still fits beside in some form.
        news_forms = whats_new_forms(self.whats_new, self.theme, cols) if self.whats_new else ()
        for compact_fallback in (False, True):
            for news in news_forms:
                card = launch_card(
                    look, facts, paint, cols, room - len(news) - 1, skills,
                    compact_fallback=compact_fallback,
                )
                if card:
                    home = self._omh_home()
                    if not self.whats_new_recorded and home is not None:  # said: drawn, in either form; tried once
                        record_shown(home, self.whats_new)
                        self.whats_new_recorded = True
                    return [*card, (), *news]
        return launch_card(look, facts, paint, cols, room, skills)

    def _launch_swatches(self) -> dict[str, tuple[Style, ...]]:
        """Each launch look's colours for its row in the /theme picker, each lifted to a glyph's 3:1; while the living
        wallpaper shows, on the ground that look gives (`_ground`): its own, or the terminal's for the default look."""
        surface = surface_for(self._skin(), self._surface())
        swatches = {}
        for name in LAUNCH_PRESETS:
            palette = launch_palette(name, surface)
            ground = None
            if self._wallpaper_shown():
                ground = look_ground(name, self._ground_light()) if name in SCENES else self.background_answered
            behind = ground or surface
            ink = BLACK if is_light(behind) else WHITE
            colours = palette.faces or palette.sweep or (*palette.greys[:1], *palette.whites[:2], palette.spark)
            step = max(len(colours) // LAUNCH_SWATCH_STEPS, 1)
            swatches[name] = tuple(
                Style(fg=lifted_colour(colour, behind, EDGE_CONTRAST, ink), bg=ground, depth=self.color_depth)
                for colour in colours[::step][:LAUNCH_SWATCH_STEPS]
            )
        return swatches

    def _keep_launch_look(self, name: str) -> None:
        """Use launch look `name` from now on, save it under the OMH home, and draw the logo and the card in it."""
        self.launch_look = name
        self.theme = self._themed()
        home = self._omh_home()
        if home is None:
            self.transcript.add_notice(LAUNCH_SESSION_NOTICE.format(name=name))
        else:
            try:
                path = write_launch_choice(home, name)
            except OSError as error:
                self.transcript.add_notice(
                    LAUNCH_SAVE_FAILED_NOTICE.format(name=name, path=self._shown_path(theme_store_path(home)), error=error),
                    NOTICE_WARN)
            else:
                self.transcript.add_notice(LAUNCH_KEPT_NOTICE.format(name=name, path=self._shown_path(path)))
        self._redraw_launch()

    def _shown_path(self, path: object) -> str:
        """A file the TUI wrote, as a notice names it: under the home directory as `~/…`, so it fits a row.

        Both sides are resolved before they are compared, so a home spelled another way (Windows' `RUNNER~1` short
        name, a symlink) still matches, and the part under it is written with `/` on every platform."""
        home = self.environ.get("HOME", "")
        if home:
            try:
                under = Path(str(path)).resolve().relative_to(Path(home).resolve())
            except ValueError:
                pass
            else:
                return "~/" + under.as_posix() if under.parts else "~"
        return str(path)

    def _preview_launch(self) -> None:
        """Draw the shown look where it shows: on the launch screen, the logo by a full redraw and the live card in
        the region; past it, the compact preview above the picker (`_launch_preview`) needs only the next frame. Where
        the wallpaper shows, the next frame sets the highlighted look's ground (OSC 11) and nothing more: the session
        is printed again on a new ground once, as the picker closes (`_redraw_launch`, `_close_launch_preview`)."""
        self.theme = self._themed()  # a sent prompt's band in the shown look
        if self.card_state == CARD_LIVE:
            self._full_redraw()
        self.dirty = True

    def _close_launch_preview(self) -> None:
        """The /theme picker closed on Esc after a move: the look in use is drawn again, and the session printed
        again only where that is needed (the launch card shows, or the ground differs from the one its rows are on)."""
        self.theme = self._themed()
        if self.card_state == CARD_LIVE or self._ground() != self.rows_ground:
            self._full_redraw()
        self.dirty = True

    def _redraw_launch(self) -> None:
        """Draw a look kept: as the preview does, and once the launch is past it, the logo and the kept card in
        scrollback again by a full redraw while the whole session still fits one, as `/theme <name>` repaints; and
        wherever the wallpaper's ground is no longer the one the session's rows were printed on."""
        if self.card_state == CARD_LIVE or (self.in_launch_session and not self.transcript.left_out) \
                or self._ground() != self.rows_ground:
            self._full_redraw()
        self.dirty = True

    def _launch_preview(self, cols: int) -> list[Line]:
        """The highlighted look in four rows: its wordmark and its card's frame."""
        background = self._surface()
        palette = launch_palette(self._shown_look(), surface_for(self._skin(), background))
        mark = launch_wordmark(BANNER_BRAND, self._skin(), background, palette)
        if self.color_depth == NO_COLOR:
            mark = tuple(Span(span.text, replace(span.style, depth=NO_COLOR)) for span in mark)
        return preview(self._shown_look(), self._launch_facts(), self._launch_paint(), mark, cols, self.session_skills)

    def _launch_picker_key(self, event: Key | Paste | Mouse) -> None:
        """A key for the open /theme picker: a move previews the highlighted look, Enter keeps it, Esc puts the one in
        use back."""
        picker = self.launch_picker
        if picker is None or isinstance(event, Mouse):
            return
        action = picker.handle_key(event)
        if action == LAUNCH_MOVE:
            self._preview_launch()
        elif action == LAUNCH_PICK:
            self.launch_picker = None
            self._keep_launch_look(picker.highlighted)
        elif action == LAUNCH_CLOSE:
            self.launch_picker = None
            if picker.highlighted != picker.current:
                self._close_launch_preview()
        elif action is not None:
            self.dirty = True
            return
        self.dirty = True

    def _take_launch_clickable(self, budget: Budget, cols: int, rows: int) -> None:
        """The /theme picker's look rows as the cells a click moves the highlight to, counted up from the region's
        last row like the agent list's, with mouse reports on while it is open."""
        picker = self.launch_picker
        first = budget.slot_top + (picker.first_row if picker is not None else 1)
        top = picker.top if picker is not None else 0  # the look on the first row shown, the list scrolled
        last = budget.total - 1
        self.clickable = {
            last - (first + index - top): (Hit(0, cols, f"launch:{index}"),)
            for index in range(top, len(LAUNCH_PRESETS)) if first + index - top < budget.slot_top + budget.slot
        }
        self._take_main_mouse(bool(self.clickable))

    def _launch_picker_click(self, event: Mouse) -> None:
        """A plain left press on one of the picker's look rows highlights that look and previews it."""
        picker = self.launch_picker
        plain = event.button == BUTTON_LEFT and event.pressed and not (event.motion or event.shift or event.alt or event.ctrl)
        last = self.region.last_row(self.size[1])
        if picker is None or not plain or last is None or self.redraw_at is not None:
            return
        above, column = last - (event.y - 1), event.x - 1  # a report counts from 1
        target = next((hit.subagent_id for hit in self.clickable.get(above, ()) if hit.start <= column < hit.end), "")
        if target.startswith("launch:") and picker.move_to(int(target.split(":", 1)[1])) == LAUNCH_MOVE:
            self._preview_launch()

    def _background_text(self) -> str:
        """How the theme's background was chosen, for `/theme`'s notices."""
        if self.background_mode != BACKGROUND_AUTO:
            return f"on a {self.background_mode} background for this session; /theme auto follows the terminal again"
        if self.background_named_dark:
            return "follows the terminal's background (a dark one, as COLORFGBG names it)"
        if self.background is None:
            return "follows the terminal's background (none reported, so a dark one is assumed)"
        tone = "light" if is_light(self.background) else "dark"
        return f"follows the terminal's background ({self.background}, a {tone} one)"

    def _omh_model(self, arg: str) -> None:
        """Run the model-chain picker on the alternate screen, over the TUI's own raw terminal.

        The main screen (scrollback and the live region) stays untouched underneath
        and comes back as it was, so the picker leaves no frame behind; only a resize
        while it was open needs the full redraw. The gateway is still read while it is
        open (`_picker_reader`): a streaming reply goes on into the transcript underneath,
        and a server request closes the picker, as it closes the pager, with nothing
        saved; the question opens once the picker's screen is gone. Nothing is answered
        for the person either way.
        """
        before = self.size
        self._set_mouse(False)  # the agent list is not on the picker's screen; the next frame asks again
        self.terminal.write(ALT_SCREEN_ON + CURSOR_HOME + HIDE_CURSOR)
        self.chains_open, self.chains_closing = True, False
        try:
            message = self.pick_model_chains(
                self.environ,
                self.theme,
                read_key=self._picker_reader(),
                # Raw mode writes "\n" as a bare line feed; the picker's lines need a carriage return too.
                write=lambda text: self.terminal.write(text.replace("\n", "\r\n")),
                width=self.size[0],
            )
        finally:
            self.terminal.write(ALT_SCREEN_OFF + self._caret_visibility())
            closed_for_question, self.chains_open, self.chains_closing = self.chains_closing, False, False
            self._write_owed_transmits()
        self._take_size()
        if self.size != before:
            self._full_redraw()
        self.dirty = True
        self.transcript.add_notice(f"{CHAINS_CLOSED_NOTICE} {message}" if closed_for_question else message)

    def _picker_reader(self) -> Callable[[], str]:
        """A picker's `read_key` over the TUI's terminal and key decoder; a hung-up terminal cancels.

        The decoder is told what the loop tells it, so a report sent before
        the picker's off still types nothing and its ESC does not cancel. As
        in the loop, an empty read settles held bytes only once input has been
        quiet for `flush_silence`: a resize signal ends a read early
        with nothing read, and must not turn an arrow's ESC into Esc. Between
        reads it takes what the gateway sent, as the loop would, so nothing
        waits on the picker; once a server request has come (or the gateway is
        gone) the next key it hands the picker is the one that cancels.
        """
        pending: deque[Key | Paste | Mouse] = deque()

        def read_key() -> str:
            while not pending:
                if self.chains_closing or self.exit_code is not None or self.respawn_reason:
                    return KEY_QUIT
                try:
                    data = self.terminal.read(READ_TIMEOUT_SECONDS, self.wake)
                except EOFError:
                    return KEY_QUIT
                if data:
                    self.input_at = self.clock()
                    pending.extend(self.decoder.feed(data))
                elif self.clock() - self.input_at >= self.flush_silence:
                    pending.extend(self.decoder.flush(self._report_may_follow(), self.mouse_off_at))
                self._drain_gateway()
            return picker_key(pending.popleft())

        return read_key

    def _caret_visibility(self) -> str:
        """The cursor as the live region's last frame left it, for the main screen coming back from the alternate one."""
        return HIDE_CURSOR if self.region.caret_hidden else SHOW_CURSOR

    # ── pager ──

    def _open_pager(self, title: str, lines: list[Line]) -> None:
        """`lines` in a pager on the alternate screen (`_show_pager`)."""
        self._show_pager(Pager(title, lines))

    def _show_pager(self, pager: Pager) -> None:
        """`pager` on the alternate screen; a pager already open is replaced without switching to that screen again.

        A second `ALT_SCREEN_ON` would save the main screen's cursor over the
        one saved on the way in. It is no agent's log: `_open_agent_log` names
        the agent once this returns.
        """
        if self.watch_actions is not None:
            self.watch_actions.disarm()
        if self.pager is None:
            self.terminal.write(ALT_SCREEN_ON)
        self._drop_selection()  # the main screen comes back with it, and the next frame there paints it off
        self._stop_places()
        self._stop_board_reader()  # a board this replaces reads no more
        self._stop_dag_history_reader()  # a pager this replaces reads no more
        self._stop_diff_reader()  # a diff pager this replaces reads no more
        self.pager = pager
        self.log_agent = ""
        self.composer._drop_pending()

    def _close_stale_chart_pager(self) -> bool:
        if isinstance(self.pager, ChartPager) and self.pager.view is not self._screen_transcript().chart_view:
            self._leave_pager()
            return True
        return False

    def _leave_pager(self) -> None:
        pending_draft = getattr(self.pager, "pending_draft", None)
        watch_target = getattr(self.pager, "pending_watch_action_target", None)
        self._stop_places()
        self.pager = None
        forget_cells()  # what the pager measured for its selection goes with it
        self.log_agent = ""
        self._stop_board_reader()
        self._stop_dag_history_reader()
        self._stop_diff_reader()
        self.terminal.write(ALT_SCREEN_OFF + self._caret_visibility())
        self._write_owed_transmits()
        self.composer._drop_pending()
        if isinstance(pending_draft, str) and pending_draft:
            self._stage_watch_draft(pending_draft)
        if watch_target is not None:
            self._open_watch_actions(*watch_target)
        if self.redraw_after_pager:
            self.redraw_after_pager = False
            self._full_redraw()

    # ── drawing ──

    def _on_resize(self) -> None:
        """Note the new size; the redraw waits until the size settles (`_redraw_when_settled`).

        A terminal reflows its own rows when its width changes, so the live
        region's relative bookkeeping no longer matches the screen and any
        in-place repaint leaves the old frame behind in scrollback. The only
        clean answer is a full redraw from the transcript kept in memory.
        Mouse reports go off at once, since what is on screen until then is
        the old layout reflowed; the settled redraw's frame turns them back
        on if it still has an agent to click.
        """
        self._set_mouse(False)
        # The terminal reflowed the rows a selection was painted on; the full redraw erases them.
        self.painted_approval = None
        self.selection.forget()
        self.selected_lines = {}
        self.region.forget_marks()
        if self.watch_actions is not None:
            self.watch_actions.disarm()
        self._take_size()
        self.dirty = True
        hub = self._places_hub()
        if hub is not None:
            hub.disarm()
            if not hub.resize(*self.size):
                from .places_hub import SIZE_NOTICE

                self._leave_pager()
                self.transcript.add_notice(SIZE_NOTICE)
        if self.pager is not None:
            self.redraw_after_pager = True
            return
        self.redraw_at = self.clock() + RESIZE_SETTLE_SECONDS

    def _redraw_when_settled(self) -> None:
        """The settled size redraws the session, even one back where it was printed: a shrink and restore close
        together (a tab shown again, a split laid out again) reaches the loop as one signal at the old size, and the
        terminal has reflowed its rows by then."""
        if self.redraw_at is not None and self.clock() >= self.redraw_at:
            self.redraw_at = None
            self._full_redraw()

    def _full_redraw(self) -> None:
        """Erase screen and scrollback, then print the session again at the current width.

        The banner and the transcript's last `REDRAW_TAIL_ROWS` rows are
        rendered anew (`Transcript.retake_tail`), under one row counting the
        entries above them, so nothing wrapped at the old width survives, no
        earlier frame is left in scrollback, and a long session costs a redraw
        no more than that. Scrollback from before the TUI started is erased
        with it. At an unchanged width the rows come out the same, so a
        finished reply's wrapped rows (`AssistantBlock.kept`) and a flushed
        row's bytes (`screen._flushed_row`) are taken as kept.
        """
        if self.pager is not None:
            # Erasing from the alternate screen leaves the main screen's rows (and, on some terminals, its scrollback)
            # in place, so the session printed again under them would show twice: the main screen is redrawn once
            # the pager is left instead, and the pager stays as it is.
            self.redraw_after_pager = True
            return
        # The clear homes the cursor, so the next first frame starts on the screen's top row; it goes out in that
        # frame's synchronized update, so the blank screen never shows.
        self.region = self._new_region(at_top=True, lead=CLEAR_SCREEN_AND_SCROLLBACK)
        self.selection.forget()  # its rows were the old region's, which the clear erases with the highlight on them
        self.rows_ground = self._ground()
        self._screen_transcript().retake_tail(self.size[0], self.theme, REDRAW_TAIL_ROWS)
        if self.banner_record is not None and self.viewing is None:  # a subagent's session opens under no banner
            self.banner_facts = dict(self.banner_record)
            # The logo comes back only on top of the whole session it opened, never above a cut.
            self.logo_due = self.in_launch_session and not self.transcript.left_out
        self.dirty = True

    def _take_hud(self) -> None:
        # The subagents whose output tokens the poller's next read takes from state.db, on its thread, not this one.
        self.poller.watch_tokens(self.roster.token_sessions(self.clock()))
        snapshot = self.poller.take()
        if snapshot is not None and snapshot.session_id == self.stored_id:
            self.hud = snapshot
            self._prune_kept_lanes()  # a run a new turn read as open may be over in this payload
            self.roster.ingest_tokens(snapshot.output_tokens)
            self.dirty = True
            self._retire_finished_plan()
            self._print_catches()
            self._take_background(snapshot)
            self._poll_kanban_needs()

    def _print_catches(self) -> None:
        """One row per catch OMH made in this session since the last payload (`catch_lines`), as it happens.

        The first payload of a session only sets the mark: a resumed or
        attached session does not replay the catches it made before it was
        opened here. The empty snapshot a switch delivers is no payload, and an
        error payload says nothing about which catches exist, so the mark is set
        by the first readable read of the session. A `seq` below the mark means
        the ledger started over (deleted or unreadable): the mark moves down to
        it, so new catches print again instead of waiting for the old count.
        """
        hud = self.hud
        catches = catch_lines(hud.payload) if hud is not None else None
        if hud is None or catches is None:
            return
        newest = max((seq for seq, _ in catches), default=-1)
        if self.catch_seen is None or self.catch_seen[0] != hud.session_id or newest < self.catch_seen[1]:
            self.catch_seen = (hud.session_id, newest)
            return
        seen = self.catch_seen[1]
        for seq, line in catches:
            if seq > seen and line:
                self.transcript.add_aside(NoticeBlock(line, one_line=True, mark=CATCH_MARK))
        self.catch_seen = (hud.session_id, max(seen, newest))

    def _take_background(self, snapshot: HudSnapshot) -> None:
        """The session's background processes from this read, and whether one ended unreported.

        One ended unreported when it was last seen with no turn running since,
        nothing could wake the session on its exit, its end could be asked
        (`askable`), and no turn runs now. The row then says it finished and
        the bell rings once; one that ends before that offer is taken joins
        it. A process that ended while a turn ran just goes, and so does one
        Hermes may report: `notify_on_complete` on, or watch patterns, which
        Hermes turns into a completion notice in memory once they stop
        matching (`process_registry`), with no checkpoint rewrite to show it.
        One whose end cannot be asked just goes too, since its row also drops
        when another interpreter rewrites the file. Another session's read
        starts over and reports nothing. The first read after each turn is
        always delivered (`_turn_ended` refreshes the poller), so a process
        first seen during a turn is stamped quiet once it is over. Only a read
        that started after that refresh stamps: one taken during the turn and
        handed over after it may list a process that has since ended.
        The empty snapshot a switch delivers decides nothing: the row stays
        hidden until the first read of the session says whether it continues
        the one the row was for (`HudSnapshot.earlier`, a rotation), which
        keeps the row, or not, which starts over. A read that failed
        (`HudSnapshot.failed`) decides nothing either: no end, no quiet stamp,
        no change of session.
        """
        if snapshot.payload is None or snapshot.failed:  # a failed read read nothing new (`HudPoller._read_failed`)
            return
        if snapshot.session_id != self.bg_session:
            if self.bg_session not in snapshot.earlier:
                self.bg_running, self.bg_quiet, self.bg_done = (), {}, None
            self.bg_session = snapshot.session_id
        processes = self._with_waking(snapshot.processes)
        running = {process.proc_id for process in processes}
        ended = tuple(
            process for process in self.bg_running
            if process.proc_id not in running and not process.notify and not process.watched and askable(process)
            and self.bg_quiet.get(process.proc_id, -math.inf) > self.busy_since
        )
        if ended and not self._busy():
            done, at = self.bg_done or ((), self.wall_clock())
            self.bg_done = (done + ended, at)
            self._alert_background(ended[0])
        self.bg_running = processes
        self.bg_quiet = {key: at for key, at in self.bg_quiet.items() if key in running}
        if not self._busy() and snapshot.refreshes >= self.bg_after:
            self.bg_quiet.update((process.proc_id, self.clock()) for process in self.bg_running)

    def _take_waking(self, payload: Mapping[str, Any]) -> None:
        """A `terminal` call's result that started a background process Hermes will wake the session for: its process
        id joins `bg_waking`, which `_with_waking` applies to every later read of the checkpoint. Only the result
        Hermes sent says so; `notify_on_complete` is false there when Hermes could not arm it (a subagent, a session
        that cannot take a completion), and then nothing is taken."""
        if as_text(payload.get("name")) != "terminal":
            return
        result = payload.get("result")
        if not isinstance(result, Mapping):
            return
        proc_id = result.get("session_id")
        watch = result.get("watch_patterns")
        wakes = result.get("notify_on_complete") is True or (
            isinstance(watch, list) and any(isinstance(item, str) and item for item in watch))
        if isinstance(proc_id, str) and proc_id.startswith("proc_") and wakes:
            # The first pattern, for `Watching for "<pattern>"` (`wait_kinds.watching` cuts it to its cells).
            pattern = next((item for item in watch if isinstance(item, str) and item), "") if isinstance(
                watch, list) else ""
            self.bg_waking[proc_id] = pattern[:WATCH_PATTERN_KEPT]
            while len(self.bg_waking) > BG_WAKING_KEPT:
                del self.bg_waking[next(iter(self.bg_waking))]
            if self.bg_running:
                self.bg_running = self._with_waking(self.bg_running)
                self.dirty = True

    def _with_waking(self, processes: tuple[BackgroundProcess, ...]) -> tuple[BackgroundProcess, ...]:
        """`processes` with `notify` set on each one a `terminal` result said Hermes will wake the session for."""
        return tuple(replace(process, notify=True) if process.proc_id in self.bg_waking and not (
            process.notify or process.watched) else process for process in processes)

    def _alert_background(self, process: BackgroundProcess) -> None:
        """The bell a question rings (`_alert_question`), once, as a process ends unreported; none with OMH_TUI_BELL=0."""
        if self.environ.get(BELL_ENV) == BELL_OFF:
            return
        signal = attention_sequence(self.environ, truncate(f"{tool_call(process)} finished", QUESTION_ALERT_CHARS))
        self.terminal.write(BELL if signal == BELL or self._window_focused() else BELL + signal)

    def _report_background(self) -> None:
        """Enter on an empty composer while the row says a process finished: the one prompt that tells the session, and
        the row goes."""
        done = self.bg_done
        if done is None:
            return
        self.bg_done = None
        self.dirty = True
        self._send_prompt(report_prompt(done[0]))  # every process the row counts

    def _background_forms(self) -> tuple[Line, ...]:
        """The background-process row's forms on the info line, longest first: the first process that ended unreported
        (and how many more did), else the running one most at risk of going unnoticed (the newest Hermes will not
        wake the session for), else none."""
        if not self._background_live():
            return ()
        if self.bg_done is not None:
            done, at = self.bg_done
            return finished_forms(done[0], ago=self.wall_clock() - at, theme=self.theme, more=len(done) - 1)
        shown = self._background_shown()
        # The glyph steps with the clock beside it, on the same second, so the row alone never needs a faster frame.
        step = max(0, int(self.wall_clock() - shown.started_at)) if self.motion else 0
        glyph = WORKING_GLYPHS[step % len(WORKING_GLYPHS)]
        return running_forms(
            shown, more=len(self.bg_running) - 1, now=self.wall_clock(), glyph=glyph, turn_runs=self._busy(),
            theme=self.theme,
        )

    def _background_shown(self) -> BackgroundProcess:
        """The running process the row names: the newest Hermes will not wake the session for, else the newest."""
        quiet = [process for process in self.bg_running if not process.notify and not process.watched]
        return (quiet or list(self.bg_running))[-1]

    def _background_live(self) -> bool:
        """Whether the background-process row shows, so its spinner turns and its clock ticks: not after a switch
        until a read of the session switched to has decided whether the row is its (`_take_background`)."""
        return self.bg_session == self.stored_id and (bool(self.bg_running) or self.bg_done is not None)

    def _background_covered(self) -> bool:
        """Whether the row is not on screen: the last frame did not draw it (an info line too narrow for it or for
        anything but the keys, a frame with no info line: `bg_row_shown`), or something hides it now
        (`_background_hidden`)."""
        return not self.bg_row_shown or self._background_hidden()

    def _background_hidden(self) -> bool:
        """Whether the info line leaves the row out: a question or a picker has the keys (the line says theirs, and
        Enter is theirs), or the pager covers the screen."""
        return self.pager is not None or any(
            surface is not None
            for surface in (self.slot, self.launch_picker, self.picker, self.search, self.rewind_picker,
                            self.model_picker)
        )

    def _background_second(self) -> int | None:
        """The whole seconds the row's clock shows (how long the process has run, or since it finished), or None
        when no row is visible (`_background_covered`). A frame is due for the row only when this changes."""
        if self._background_covered() or not self._background_live():
            return None
        since = self.bg_done[1] if self.bg_done is not None else self._background_shown().started_at
        return max(0, int(self.wall_clock() - since))

    def _background_due(self) -> bool:
        second = self._background_second()
        return second is not None and second != self.bg_drawn

    def _background_due_at(self) -> float | None:
        """When, on the loop's clock, the row's clock next shows another second; None with no row visible."""
        if self._background_second() is None:
            return None
        since = self.bg_done[1] if self.bg_done is not None else self._background_shown().started_at
        return self.clock() + 1.0 - (self.wall_clock() - since) % 1.0

    def _retire_finished_plan(self) -> None:
        """Stop drawing a plan whose every item is done, once no turn runs, as Claude Code's list goes once done.

        A plan the panel showed with an item left also leaves its final state
        in the transcript; one that was already finished when the session
        opened only goes. A plan with another text (a new one) is drawn again.
        """
        payload = self.hud.payload if self.hud is not None else None
        state = plan_state(payload)
        if state == "open":
            self.plan_seen_open = True
        elif state == "done" and not self._busy():
            text = plan_text(payload)
            if text != self.retired_plan:
                self.retired_plan = text
                if self.plan_seen_open:
                    self.transcript.add_notice(text)
                self.plan_seen_open = False

    def _panel_live(self) -> bool:
        payload = self.hud.payload if self.hud is not None else None
        return isinstance(payload, Mapping) and bool(payload.get("active"))

    def _tree_spins(self) -> bool:
        """Whether the dag tree the last frame drew moves (a running or parked node's spinner, a waiting row's dots,
        `dag_tree.TreeState.moves`), or the wait's row turns (`_pending_wait`): with motion on and the window
        focused, also between turns. Unfocused their motion holds (`_ambient_clock`), so nothing ticks for it at the
        spinner's pace."""
        return self.motion and self.decoder.unfocused_at is None and (
            self.tree_state is not None and self.tree_state.moves or self._pending_wait() is not None)

    def _dock_tick(self) -> float | None:
        """Seconds between two frames for what the rows under the info line do on their own, or None.

        Children run in the background, so their rows go on after the parent's turn ended. With motion on and the
        window focused that is the spinner's pace, faster while a row arrives, and one more frame once a finished
        row's light is out (`last_render` was drawn lit). Otherwise only the clocks of agents still running or
        waiting count on, once a second: they are content, as the dag tree's are (`_tree_second_due_at`). A frame
        caught mid-motion as the window lost focus is followed by one that stands whole (`dock_moved`), and a view
        with no room for a row asks for nothing."""
        if self.pager is not None or self.frame_budget is not None and not self.frame_budget.agents:
            return None
        moving = self._dock_moves()
        mid = moving or self.dock_moved
        if mid and self.tree_arrival.moving(self.last_render):
            return self._tick_seconds()
        if self.tree_state is not None:
            return None
        if mid and (self.roster.arriving(self.last_render) or self.roster.settling(self.last_render)):
            return self._tick_seconds()
        if moving and self.roster.running_count():
            return self._tick_seconds()
        return REDUCED_TICK_SECONDS if self.roster.open_count() else None

    def _dock_due(self, now: float) -> bool:
        tick = self._dock_tick()
        return tick is not None and now - self.last_render >= tick

    def _tree_second_due_at(self) -> float | None:
        """When, on the loop's clock, a time on the tree's rows or the wait's row next shows another second
        (`TreeState.clocks`, `_pending_wait`: content that counts on focused or not); None without one."""
        if not (self.tree_state is not None and self.tree_state.clocks) and self._pending_wait() is None:
            return None
        return self.clock() + 1.0 - self.wall_clock() % 1.0

    def _tree_second_due(self) -> bool:
        second = int(self.wall_clock())
        return (self.tree_state is not None and self.tree_state.clocks and second != self.tree_second
                or self._pending_wait() is not None and second != self.alert_second)

    def _composer_preview(self) -> DraftAura:
        """Only a visible, directly typed main draft can preview a workflow."""
        if (self._composer_hidden() or self.list_selected is not None or self.tree_selected is not None
                or self.viewing is not None or self.slot is not None or self.tell_draft is not None
                or self.composer.text == self.suggested_input):
            return PLAIN
        return self.composer.workflow_preview(
            policy=self.persistent_preview_policy,
            armed=self.persistent is not None and self.persistent.state == "armed",
        )

    def _aura_live(self) -> bool:
        """Only a visible moving gradient needs a clock. Static previews do not schedule frames."""
        return self.motion and self.color_depth == TRUECOLOR and self._aura_moves(self._composer_preview().kind)

    def _take_size(self) -> None:
        """The terminal's size now (`size`)."""
        self.size = self.terminal.size()

    def _wallpaper_shown(self) -> bool:
        """Whether the living wallpaper shows: wanted (`/wallpaper`), not held off by OMH_TUI_WALLPAPER=0, at the
        truecolor depth (so not under NO_COLOR), on a terminal that answered the startup background query, whose
        colour is what it puts back, and not where `/theme light` or `dark` names the other side from the terminal's
        own background: the terminal's foreground (body text) is picked for its own background, and a ground of
        the other lightness would leave it unreadable."""
        answered = self.background_answered
        return (self.wallpaper and self.environ.get(WALLPAPER_ENV) != WALLPAPER_OFF
                and answered is not None and self.color_depth == TRUECOLOR
                and (self.background_mode == BACKGROUND_AUTO
                     or (self.background_mode == BACKGROUND_LIGHT) == is_light(answered)))

    def _wallpaper_side_held(self) -> bool:
        """Whether the wallpaper would show but for `/theme light` or `dark` naming the other side from the terminal's
        own background."""
        answered = self.background_answered
        return (self.wallpaper and self.environ.get(WALLPAPER_ENV) != WALLPAPER_OFF and answered is not None
                and self.color_depth == TRUECOLOR and self.background_mode != BACKGROUND_AUTO
                and (self.background_mode == BACKGROUND_LIGHT) != is_light(answered))

    def _say_wallpaper_side_held(self) -> None:
        side = "light" if self.background_answered is not None and is_light(self.background_answered) else "dark"
        self.transcript.add_notice(WALLPAPER_SIDE_NOTICE.format(mode=self.background_mode, side=side))

    def _ground_light(self) -> bool:
        """Whether the wallpaper takes the look's light ground: the terminal's own background is light, so its
        foreground, picked for that background, stays readable on the ground."""
        return self.background_answered is not None and is_light(self.background_answered)

    def _ground(self) -> str | None:
        """The background the living wallpaper gives the terminal now, the shown look's ground (the /theme picker's
        highlight while it is open), or None where it does not show. A look with no scene (the default look) takes
        the terminal's own background as its ground (owner, 2026-10-30). A look with a scene takes its own, and the
        rows erase on it (`_erase_ground`): Otty gives an OSC 11 background only to the cells written after it, so
        the cells an erase cleared kept its own black (owner, 2026-11-04: painted on every terminal)."""
        if not self._wallpaper_shown():
            return None
        look = self._shown_look()
        return look_ground(look, self._ground_light()) if look in SCENES else self.background_answered

    def _sync_ground(self) -> None:
        """Set the terminal's background to the ground of a look with a scene where that changed (OSC 11), or put the
        terminal's own back where the wallpaper went or the look has no scene (`_restore_ground`). The default look's
        ground is the terminal's own, and it is never written: a terminal that draws a picture or a see-through window
        behind its text (omher) takes any OSC 11, its own colour too, as a solid background over it."""
        ground = self._ground()
        if ground is None or self._shown_look() not in SCENES:
            self._restore_ground()
            return
        if ground != self.ground_set:
            self.terminal.write(background_set(ground))
            self.ground_set = ground
        self.region.set_ground(self._erase_ground())

    def _erase_ground(self) -> str | None:
        """The ground the rows erase on (`screen.on_ground`): a look with a scene's, while the terminal's background
        is set to it, so a terminal that clears a cell with its own colour (Otty) shows the ground there too. None
        for the default look, whose ground is the terminal's own, and wherever the wallpaper does not show (NO_COLOR,
        256 and 16 colours, `/wallpaper off`) or the terminal has its own background back (exit, Ctrl+Z). Rows that
        reached the scrollback keep it after exit, until they are printed again (owner, 2026-11-04)."""
        ground = self.ground_set
        return ground if ground is not None and self._shown_look() in SCENES else None

    def _sync_cursor_shape(self) -> None:
        """Keep modal and non-modal typing carets stable; hidden selection cursors use the terminal default."""
        if self._colon_active():
            self.terminal.set_cursor_shape(CURSOR_SHAPE_BEAM)
            return
        label = (self.composer.vim_label if self._composer_open() or self._modal_field()
                 or (self.picker is not None and self.picker.waiting) else "")
        shape = None
        if label in (VIM_NORMAL, f"{VIM_NORMAL} · SPC", VIM_VISUAL, "VISUAL LINE"):
            shape = CURSOR_SHAPE_BLOCK
        elif label == VIM_REPLACE:
            shape = CURSOR_SHAPE_UNDERLINE
        elif label == VIM_INSERT or (self._draft().vim and (
            (self.slot is not None and not self.slot.picking) or self.search is not None
            or self.picker is not None or self.rewind_picker is not None or self.model_picker is not None
        )):
            shape = CURSOR_SHAPE_BEAM
        self.terminal.set_cursor_shape(shape)  # the terminal writes only a change

    def _restore_cursor_shape(self) -> None:
        """Put the terminal's own cursor shape back (a no-op if vim mode set none): on every way out and at a stop."""
        self.terminal.set_cursor_shape(None)

    def _restore_ground(self) -> None:
        """Put the terminal's own background back if the wallpaper set another: on every way out (`_shutdown`), at a
        stop (`_suspend`, set again by the first frame after), and when the wallpaper goes."""
        self.region.set_ground(None)  # the rows still to come (the last ones at exit) erase on the terminal's own
        if self.ground_set is not None and self.background_answered is not None:
            self.ground_set = None
            self.terminal.write(background_restore(self.background_answered, self.environ.get("TERM_PROGRAM", "")))

    def _ambient(self) -> tuple[Cell, ...] | None:
        """The wallpaper's lit cells on the whole screen at the clock's time, still at one moment with reduced
        motion; None where the wallpaper does not show."""
        if self._ground() is None:
            return None
        seconds = self._ambient_clock() if self.motion else 0.0
        return scene(self._shown_look(), *self.size, seconds, self._ground_light())

    def _wallpaper_moves(self) -> bool:
        """Whether the wallpaper's own tick paints now: it shows, with motion on, the look has a scene (the default
        look keeps only its ground, so an idle screen on it never wakes to paint nothing), no pager or settling
        resize holds the screen, the composer is empty, and the terminal window has focus (`_ambient_clock`). While
        someone types (an IME's pre-edit sits at the caret), no tick moves or hides the cursor; the frames their
        keys draw still bring the scene along."""
        return (self.motion and self.pager is None and self.redraw_at is None and not self.composer.text
                and self.decoder.unfocused_at is None and self._ground() is not None
                and self._shown_look() in SCENES)

    def _ambient_clock(self) -> float:
        """The time the ambience (the wallpaper's scene) is drawn at: the clock's, or, while
        the terminal window does not have focus (its focus-out report, `KeyDecoder.unfocused_at`), the moment it
        lost it. So the ambience holds still unseen and no tick wakes the loop for it, and the first frame after
        focus comes back is the one it would have drawn at that time anyway."""
        unfocused_at = self.decoder.unfocused_at
        return self.clock() if unfocused_at is None else unfocused_at

    def _saved_wallpaper(self) -> bool:
        """Whether the living wallpaper is wanted: as saved under the OMH home, else on."""
        home = self._omh_home()
        saved = read_wallpaper_choice(home) if home is not None else None
        return True if saved is None else saved

    def _wallpaper_command(self, arg: str) -> None:
        """`/wallpaper on|off` turns the living wallpaper on or off and keeps that under the OMH home; alone, switches
        it. The theme is measured against another background, so the session is drawn again in it."""
        choice = arg.strip().lower()
        if choice not in ("", "on", "off"):
            self.transcript.add_notice(WALLPAPER_USAGE_NOTICE, NOTICE_WARN)
            return
        self.wallpaper = not self.wallpaper if not choice else choice == "on"
        state = "on" if self.wallpaper else "off"
        home = self._omh_home()
        if home is None:
            self.transcript.add_notice(WALLPAPER_SESSION_NOTICE.format(state=state))
        else:
            try:
                path = write_wallpaper_choice(home, self.wallpaper)
            except OSError as error:
                self.transcript.add_notice(WALLPAPER_SAVE_FAILED_NOTICE.format(
                    state=state, path=self._shown_path(theme_store_path(home)), error=error), NOTICE_WARN)
            else:
                self.transcript.add_notice(WALLPAPER_KEPT_NOTICE.format(state=state, path=self._shown_path(path)))
        if self.wallpaper and self.environ.get(WALLPAPER_ENV) == WALLPAPER_OFF:
            self.transcript.add_notice(WALLPAPER_ENV_NOTICE.format(state=state))
        elif self.wallpaper and self._wallpaper_side_held():
            self._say_wallpaper_side_held()
        elif self.wallpaper and not self._wallpaper_shown():
            self.transcript.add_notice(WALLPAPER_UNAVAILABLE_NOTICE.format(state=state))
        self.theme = self._themed()
        self._sync_ground()  # off: the terminal's own background is back before anything else is drawn
        self._full_redraw()
        self.dirty = True

    def _timestamps_shown(self) -> bool:
        """Whether a turn's done line carries its clock times: as `/timestamps` set them, else Hermes' config."""
        return self.timestamps_configured if self.timestamps_said is None else self.timestamps_said

    def _timestamps_command(self, arg: str) -> None:
        """`/timestamps on|off` puts the clock times on each turn's done line as the turn ends, the running one's
        included, for this run only (the config is the person's: OMH writes no display key); alone, switches them;
        `status` says which they are."""
        choice = arg.strip().lower()
        if choice == "status":
            state = "on" if self._timestamps_shown() else "off"
            self.transcript.add_notice(TIMESTAMPS_STATUS_NOTICE.format(state=state))
            return
        if choice not in ("", "on", "off"):
            self.transcript.add_notice(TIMESTAMPS_USAGE_NOTICE, NOTICE_WARN)
            return
        self.timestamps_said = not self._timestamps_shown() if not choice else choice == "on"
        self.transcript.add_notice(TIMESTAMPS_NOTICE.format(state="on" if self.timestamps_said else "off"))

    def _new_region(self, **place: Any) -> LiveRegion:
        """A live region for the screen as it is now."""
        return LiveRegion(self.terminal.write, highlight=reversed_cells, **place)

    def _aura_moves(self, kind: str = "dag") -> bool:
        """Whether this workflow can animate on this terminal: the truecolor depth, motion on, and a background its
        band shows on (`theme.aura_moves`). Where it does not, nothing draws it but the composer's still look."""
        return self.motion and self.color_depth == TRUECOLOR and aura_moves(self.theme, kind)

    def _aura_phase(self) -> int | None:
        """The phase a running dag-ulw node's aura stands at (`dag_tree`, `/dag`), or None where the aura does not
        move: those surfaces then draw the node as they always have."""
        return self._spinner_frame() if self._aura_moves() else None

    def _evidence_due(self) -> bool:
        return isinstance(self.pager, DagPager) and self.pager.evidence_due()

    def _render_when_due(self) -> None:
        if self.terminal.resized():  # one that came during this step's work: no frame is drawn at the old size
            self._on_resize()
        self._redraw_when_settled()
        if self.redraw_at is not None:
            return  # the screen is mid-reflow; the settled redraw paints it
        now = self.clock()
        due = (self._busy() or self._compressing_since() is not None or self._panel_live() or self._aura_live()
               or self._tree_spins() or bool(self.held_submits) or self._view_working()
               ) and now - self.last_render >= self._tick_seconds()  # the same set `_read_timeout` waits on
        due = due or self._dock_due(now) or (self._persistent_waiting() and now - self.last_render >= 1)
        if not (self.dirty or due or self._background_due() or self._tree_second_due() or self._evidence_due()):
            if self._wallpaper_moves() and now - self.ambient_at >= WALLPAPER_TICK_SECONDS:
                self.ambient_at = now  # only the wallpaper's cells that moved: no frame is built
                self.region.paint_ambient(self._ambient() or (), self.size[1])
            return
        self.dirty = False
        self.last_render = now
        self._render()
        self.bg_drawn = self._background_second()  # after the frame, which says whether the row is on screen

    def _drawn(self, part: str, draw: Callable[[], list[Line]], cols: int) -> list[Line]:
        """`draw()`'s rows, the frame's `part` (named as the warn row says it).

        In the launched TUI (`contain_faults`) a `draw` that raises is one row in the warning colour naming `part`
        and the exception's class, its traceback kept once in `faults` (/logs), so one part's bug costs that part,
        not the session: the rest of the frame is drawn, the keys go where they went, and the next frame tries
        `draw` again. Anywhere else it raises.
        """
        if not self.contain_faults:
            return draw()
        try:
            return draw()
        except Exception as error:  # classified in tests/test_broad_exception_policy.py: drawn as the warn row
            self.faults.fault(part, error)
            row = FAULT_ROW.format(part=part, kind=type(error).__name__)
            return [truncate_line((Span(row, self.theme.warn),), cols)]

    def _render(self) -> None:
        self._close_stale_chart_pager()
        cols, rows = self.size
        self._settle_list()
        if self._places_reader is None:
            self._settle_kanban()
        watch_strip = self.watch_actions if self._watch_actions_available() else None
        if watch_strip is None and self.watch_actions is not None:
            self.watch_actions.disarm()
        self._write_title()
        self._sync_ground()
        self._sync_cursor_shape()
        if self.pager is not None:
            self.bg_row_shown = False
            self.clickable = {}
            self.chart_clickable = None
            self._set_mouse(True, drag=True)  # the alternate screen has no scrollback to take: the pager scrolls itself
            self._refresh_agent_log()
            pager = self.pager
            if pager is not None:
                rendered = pager.frame(*self.size, self.theme, self._erase_ground())
                if rendered:
                    self.terminal.write(rendered)
                    if self.pager is pager and pager.on_paint is not None and pager.last_viewport is not None:
                        top, end, painted_cols = pager.last_viewport
                        pager.on_paint(top, end, painted_cols)
            return
        stable = self._screen_transcript().take_stable_lines(cols, self.theme, live_rows=self.size[1])
        head: list[Line] = []
        if self.banner_facts is not None:
            background = self._surface()
            palette = launch_palette(self._shown_look(), surface_for(self._skin(), background))
            if self.logo_due:
                head = banner_logo(self._skin(), background, cols, rows, self.color_depth, palette)
            head += banner_lines(**self.banner_facts, theme=self.theme, width=cols, brand=self._launch_paint().look.brand)
            if self.card_state == CARD_KEPT and self.logo_due:  # a redraw of the whole session prints it again
                head += [*self._card_lines(cols, self.card_room), ()]
            self.banner_facts = None
        if self.card_state == CARD_LIVE and not self.launch_layout:
            # Keep data, not rendered rows. Late session and catalog answers can still update the theme preview.
            self.kept_card = self._launch_facts(), self.session_skills
            head += [*self._card_lines(cols, self.card_room), ()]
            self.card_state = CARD_KEPT
        if head:
            stable = head + stable
        if not self._menu_rows():
            self.menu_below = None
        # On the screen's last row the region keeps its height (what the flush below covers aside), so what shrinks
        # becomes pad rows under the live block and the composer stays on the bottom rows; above it, the region
        # follows the content. Where the region's place is not certain it counts as above.
        pinned = self.region.last_row(rows) == rows - 1
        min_height = max(self.region.height - len(stable), 0) if pinned else 0
        # The frame a turn ends with, on the bottom rows: the turn's last frame. Its working rows, their spacer and
        # the done line balance out, but the blank row over the plan has nothing in this frame to take its row, so
        # kept it would stand as a blank row between the done line and the composer. The region gives it up and
        # the composer rises by it (below, once the frame is built).
        ended = self.frame_budget if pinned and self.frame_busy and not self._busy() else None
        top = self.region.top_row(rows)
        if not pinned and self.launch_layout and top is not None:
            # Until the first prompt the launch fills the screen: the rows under the banner pad the region down to the
            # last row, so the composer stands on the bottom rows from the first frame and the pinned rule keeps it.
            min_height = max(rows - min(top + len(stable), rows - 1), 0)
        colon_active = self._colon_active()
        colon_line, colon_col = self._render_colon_line(cols) if colon_active else ((), 0)
        if self.slot is not None:
            self.slot.approval_readable = False  # even a contained layout failure must disarm a previous frame
        slot_lines = self._drawn("the rows above the composer", lambda: self._slot_lines(cols, rows), cols)
        below_lines = [colon_line, *self.menu_under] if colon_active else self.menu_under
        agent_lines = self._drawn("the agent view", lambda: self._agent_view(cols, rows), cols)
        build = partial(
            build_frame,
            cols=cols,
            rows=rows,
            min_height=min_height,
            composer=None if self._composer_hidden() else self.composer,
            # the list, or the dag tree, under the info line has the keys
            composer_blank=self.list_selected is not None or self.tree_selected is not None,
            info=self._drawn("the info line", lambda: [self._info_line(cols)], cols)[0],
            tail=self._drawn("the live transcript", lambda: self._tail(cols), cols),
            tail_spacer=self.tail_spacer,  # read after `_tail` made it
            slot=slot_lines,
            # The plan breathes: a blank row over it (where the tail does not end blank) and one between it and the rule.
            gaps=(self.panel_shown, self.panel_shown),
            gap_reserve=1 + int(rows >= TIP_MIN_ROWS),  # the working row and its tip, kept free as the turn ends
            below=below_lines,
            below_caret=(0, colon_col) if colon_active else None,
            agents=agent_lines,
            tail_floor=self._working_rows(),
            known_slash=self.known_slash,
            diagnostics=self._proofread_marks(),
            aura=self._spinner_frame() if self._aura_live() else 0,
            aura_depth=self.color_depth,
            preview=self._composer_preview(),
            text_question=self.slot is not None and not self.slot.picking,
            slot_caret=self._slot_caret(),  # read after `_slot_lines` drew the picker it comes from
            slot_limit=tall_cap(rows, cols) if (self._picker_cards() or self._model_explorer()) else 0,
            theme=self.theme,
            mode=self._display_mode(),
            placeholder=self._placeholder() if self._composer_open() else "",
            rule_label=rule_label(self.viewing.name) if self.viewing is not None else "",
        )
        frame = build()
        if ended is not None and frame.budget.gaps[0] < ended.gaps[0]:  # the tail now ends blank, its own gap
            min_height = max(min_height - (ended.gaps[0] - frame.budget.gaps[0]), 0)
            build = partial(build, min_height=min_height)
            frame = build()
        if self._place_menu(rows, len(stable), frame):
            slot = self._drawn("the rows above the composer", lambda: self._slot_lines(cols, rows), cols)
            below = [colon_line, *self.menu_under] if colon_active else self.menu_under
            build = partial(build, slot=slot, below=below)
            frame = build()
        wanted, busy = len(build.keywords["agents"]), self._busy()
        room = frame.budget.agents
        if not busy and pinned:
            room = min(room, self._held_view_rows(wanted, frame.budget, rows))
        elif not busy:
            self.view_hold = None  # above the bottom rows the composer follows the content: nothing to keep
        if room < wanted:
            # A full slot and a tall composer left the view fewer rows than its cap, or on the bottom rows it leaves
            # the working rows the ended turn kept: drawn again to fit them, so its last row (the count of what it
            # cannot show) is never the one cut.
            agents = self._drawn("the agent view", lambda: self._agent_view(cols, rows, room), cols)
            info = self._drawn("the info line", lambda: [self._info_line(cols)], cols)[0]
            build = partial(build, agents=agents, info=info)
            frame = build()
        # The agent view gave rows up on the bottom rows (a dag run's layer folded or settled, its run ended and the
        # tree went): the bottom is exactly as tall as what it draws (the owner, 2026-11-04). The region's top moves
        # down by them, the rows above it painted again that much lower (`screen.LiveRegion._lower`), so no row
        # stays blank under the view or between the transcript and the composer, and the composer moves down. Where
        # the region
        # cannot (its place not certain, or it did not flush every row above it), they stay pad rows as before.
        padded = None  # the frame as it would be with its pad rows, should the region turn out unable to lower
        given = 0 if self.frame_budget is None else (
            self.frame_budget.agents + self.frame_budget.agents_gap - frame.budget.agents - frame.budget.agents_gap)
        if pinned and given > 0:
            smaller = partial(build, min_height=max(min_height - given, 0))
            shrunk = smaller()
            if self.region.can_lower(rows, max(self.region.height - len(stable) - shrunk.height, 0)):
                padded, build, frame = build, smaller, shrunk
        # The `/resume` cards closed (or fell back to the list) on the bottom rows: the rows they took past an
        # ordinary slot are given back the same way, the transcript painted down over them, so closing the picker
        # never leaves a band of blank rows between the transcript and the composer.
        tall = bool(build.keywords.get("slot_limit"))
        if (pinned and padded is None and self.frame_tall and not tall and self.frame_budget is not None
                and frame.budget.slot < self.frame_budget.slot):
            given = self.frame_budget.slot - frame.budget.slot
            smaller = partial(build, min_height=max(min_height - given, 0))
            shrunk = smaller()
            if self.region.can_lower(rows, max(self.region.height - len(stable) - shrunk.height, 0)):
                padded, build, frame = build, smaller, shrunk
        if self.card_state == CARD_LIVE and self.launch_layout and min_height > 0:
            # The card goes at the region's top, under what is flushed above it (and the spacer the tail opens with
            # after a notice), and blank rows take the rest down to the composer, so the region still reaches the
            # last row and no pad goes above the card.
            room = min_height - (frame.budget.total - frame.budget.pad)
            card = self._card_lines(cols, room - 1)  # a blank row stays over the composer's rule
            self.card_room = max(room - 1, 0)
            if card:
                build = partial(build, tail=[*build.keywords["tail"], *card, *([()] * (room - len(card)))])
                frame = build()
        # Flushed before the frame, the lines cover the region's top rows, where the lines leaving
        # the tail were drawn (a settled tool group is those same rows, moved above the region), and
        # the frame is drawn under them. Flush and frame are one write, so no screen between them shows.
        # The wallpaper paints the blank tails of the rows above the region too, the transcript's included, so it stays
        # in view over a full session (owner's choice of 2026-10-29; `screen` names what that costs a selection).
        lower = max(self.region.height - len(stable) - frame.height, 0) if padded is not None else 0
        if lower and not self.region.can_lower(rows, lower):  # the frame grew again: pad as before
            build = padded
            frame = build()
            lower = 0
        # Fitting the agent rows can release Kanban focus, so use the final owner for both marks.
        kanban_owns_keys = self.kanban_focus is not None and self._kanban_available()
        if kanban_owns_keys:
            frame = build(prompt=" " * cell_width(PROMPT))
        self._keep_selection_true(stable, frame.lines)
        cursor = None if watch_strip or kanban_owns_keys else frame.cursor
        self.region.render(frame.lines, cursor, cols, flush=stable, screen_rows=rows, ambient=self._ambient(),
                           ambient_above=True, marks=self._selection_marks(), lower=lower)
        if self.agent_input_changed:
            # Also cover a separate read queued during the switch or first paint.
            # Keep a partial paste in the decoder until its tail has been discarded.
            self.held_input.clear()
            try:
                while data := self.terminal.read(0):
                    self.decoder.feed(data)
            except EOFError:
                self.exit_code = 0
            self.agent_input_changed = self.decoder.holding or self.decoder.paste_pending
        if self.slot is not None and self.slot.method == "approval":
            if (self.slot.approval_readable and self.redraw_at is None
                    and frame.budget.slot == len(slot_lines) and slot_lines):
                if self.painted_approval is None:
                    # A delayed first paint (including reflow) must not consume the quiet interval.
                    self.approval_visible_at = self.clock()
                self.painted_approval = (self.slot.request_id, self.size, self.slot.selected)
            else:
                self.painted_approval = None
        if watch_strip is not None and frame.budget.info and self.decoder.unfocused_at is None:
            watch_strip.mark_painted(self.clock())
        self._flush_pending_transcript_acks(cols, rows)
        self.ambient_at = self.clock()
        self.frame_budget = frame.budget
        self.frame_tall = tall
        self.bg_row_shown = self.bg_on_info and frame.budget.info > 0  # the row is on the info line (`_info_line`)
        self.frame_busy = busy
        if busy:
            self.view_hold = (wanted, frame.budget.agents, self._working_rows())
        self._take_clickable(frame.budget, self._clickable_rows())
        self.chart_clickable = None
        if (dock := self._chart_dock()) is not None and frame.budget.slot:
            chart, room = dock
            control, hits = chart.controls(cols, self.theme) if chart.dock_has_controls(room) else ((), ())
            if hits and frame.lines[frame.budget.slot_top] == control:
                self.chart_clickable = chart, frame.budget.total - 1 - frame.budget.slot_top, hits
        self._take_main_mouse(bool(
            self.clickable or self.chart_clickable or (self.kanban_clickable and self.kanban_focus is not None)
        ))
        if self.launch_picker is not None:
            self._take_launch_clickable(frame.budget, cols, rows)

    def _place_menu(self, rows: int, flushed: int, frame: Frame) -> bool:
        """Where the open completion menu goes with `frame`; True when that changed, so the frame is built again.

        A menu that opens goes under the composer where the region's place is
        certain and, with the menu at its tallest (`slot_cap`), the region
        would still end short of the screen's last row once `flushed` lines
        and the frame are drawn: there the composer and the caret stay where
        they are, as under Claude Code's menu. On the bottom rows (where that
        end is the screen's last row already), close to them, or where the
        place is unknown, it opens above the composer as before. Filtering it
        never moves it. Output that brings a region holding it under the
        composer to the screen's last row takes it above in the same frame, so
        the composer reaches the bottom rows with that output and closing the
        menu there moves nothing (the region keeps its height).
        """
        if not self._menu_rows():
            return False
        if self.menu_below is None:
            tallest = frame.height + slot_cap(rows, self.size[0]) - frame.budget.slot - frame.budget.below
            self.menu_below = (
                self.region.top_row(rows) is not None
                and self.region.rows_above(rows, flushed, tallest) + tallest <= rows - 1
            )
            return self.menu_below
        if self.menu_below and self.region.rows_above(rows, flushed, frame.height) + frame.height > rows - 1:
            self.menu_below = False
            return True
        return False

    def _placeholder(self) -> str:
        """What an empty composer says: `Message @<name>…` while a subagent's session is on screen."""
        if self.tell_draft is not None:
            return TELL_PLACEHOLDER
        suggestion = self._live_suggestion()
        if suggestion:
            return SUGGESTION_PLACEHOLDER.format(text=suggestion)
        return VIEW_PLACEHOLDER.format(name=self.viewing.name) if self.viewing is not None else PLACEHOLDER

    def _screen_transcript(self) -> Transcript:
        """The transcript the main screen shows: the viewed subagent's, else main's, which folds every main event
        either way."""
        return self.viewing.transcript if self.viewing is not None else self.transcript

    def _display_mode(self) -> str:
        """What the info line shows: the shell while the composer holds a `!` line for Hermes' shell, else the input mode."""
        if self._composer_open() and self.composer.text.startswith(SHELL_PREFIX):
            return MODE_SHELL
        return self.mode

    def _composer_open(self) -> bool:
        """Whether the composer takes the keys for a prompt: no question, picker, search or agent list has them."""
        return (
            self.slot is None and self.picker is None and self.search is None and self.rewind_picker is None
            and self.model_picker is None and self.list_selected is None and self.tree_selected is None
            and self.launch_picker is None
        )

    def _composer_hidden(self) -> bool:
        """Whether the frame draws no composer: the person picks from a list, so nothing is typed into it.

        A question answered by picking (`PromptSlot.picking`), the session,
        rewind and model pickers, whose filter is a row of their own, and the
        history search, whose query row is. The completion menus keep it, and
        the agent list keeps its rows, drawn blank (`build_frame`'s
        `composer_blank`).
        """
        if self.slot is not None:
            return self.slot.picking or self.slot.inline_field
        return (
            (self.picker is not None and not self.picker.waiting) or self.rewind_picker is not None
            or self.model_picker is not None
            or self.search is not None or self.launch_picker is not None
        )

    _VIM_PENDING_MAX_CELLS = 8

    def _vim_editing_label(self) -> str:
        """Editing mode and bounded pending Vim grammar when the composer owns keys."""
        owns = (self._composer_open() and self.kanban_focus is None) or (self._modal_field() and self.pager is None) or (
            self.picker is not None and self.picker.waiting
            and self.slot is None and self.search is None and self.rewind_picker is None
            and self.model_picker is None and self.list_selected is None and self.tree_selected is None
            and self.launch_picker is None
        )
        if not owns:
            return ""
        label = self.composer.vim_label
        pending = self.composer.vim_pending
        if not label or not pending or (label == VIM_REPLACE and pending == "r"):
            return label
        cue = pending if cell_width(pending) <= self._VIM_PENDING_MAX_CELLS else "…"
        return f"{label}{LABEL_SEPARATOR}{cue}"

    def _info_line(self, cols: int) -> Line:
        """The info line, saying what the next key does when that is not the usual (a rewind, Esc's or Ctrl+C's second press).

        A picked steer or rewind keeps room for its last form but one, the shortest that still names what it
        acts on: the agent count (`_agent_chip`, after the mode's label) drops its `↓ agents`, then goes, before
        that would be cut. The right side (`_info_right`) gives way before either. A terminal too small for the
        agent view counts the agents without `↓ agents`: the list cannot open there. While the list is open it
        shows the agents itself, and the line says its keys. The line starts `_info_inset()` cells in.
        """
        inset = self._info_inset()
        if self.watch_actions is not None and self._watch_actions_available():
            label = "Watch · "
            hint = self.watch_actions.inline_hint(max(0, cols - inset - cell_width(label)))
            return (Span(" " * inset), Span(label, self.theme.menu_current), Span(hint, self.theme.text))
        say: str | tuple[str, ...] = ""
        say_style = None
        armed = self.escape_armed
        steered = self.roster.agents.get(self.agent_steer or "")
        picker_keys = self._picker_keys()
        if self.proofread_review is not None:
            say = proofread.KEYS
        elif self.slot is not None:
            # A framed clarify question says its keys on its own row, immediately inside its bottom rule
            # (`PromptSlot.framed`),
            # when the slot has the rows for it; on a shorter one the info line says them, as for any question.
            framed_keys = self.slot.framed and self._slot_cap(cols, self.size[1]) >= FRAMED_FOOTER_MIN_ROWS
            say = "" if framed_keys else self.slot.keys_while(self._busy())
            if self.slot.method == "approval" and not self.slot.approval_readable:
                if self.slot.has_approval_target():
                    say = ("resize to allow · ctrl+o shows all · esc denies", "resize to allow · esc denies", "resize to allow", "resize")
                else:
                    say = ("no target provided · esc denies", "esc denies")
        elif self._picker_cards():
            say = ""  # the `/resume` cards wrap their keys under the list, as Claude Code's picker does
        elif picker_keys:
            say = picker_keys
        elif self.list_selected is not None:
            say, say_style = self._agent_list_say()
        elif self.tree_selected is not None:
            say, say_style = self._tree_say()
        elif self.kanban_focus is not None and self._kanban_available():
            say, say_style = self.kanban_focus.inline_hints(), self.theme.hint
        elif self._exit_said():  # over a steer, rewind or tell only after an interrupt (`_exit_said`)
            say = EXIT_HINT
        elif steered is not None:
            say, say_style = tuple(form.format(name=steered.name) for form in STEER_SAY), self.theme.muted
        elif self.rewind is not None:
            say, say_style = tuple(form.format(ordinal=self.rewind.ordinal) for form in REWIND_SAY), self.theme.warn
        elif self.tell_draft is not None:
            say, say_style = TELL_SAY, self.theme.muted
        elif armed is not None and self.clock() - armed[1] <= DOUBLE_ESCAPE_SECONDS:
            say = ESCAPE_AGAIN.format(armed[0])
        elif self.reattach_since is not None:
            seconds = max(int(self.clock() - self.reattach_since), 0)
            elapsed = f"{seconds // 60}:{seconds % 60:02d}"
            say, say_style = tuple(form.format(elapsed=elapsed) for form in GATEWAY_REATTACH_SAY), self.theme.warn
        elif self._restart_running():
            seconds = int(self.clock() - self.gateway_restart.started)  # type: ignore[union-attr]
            say, say_style = tuple(form.format(seconds=seconds) for form in GATEWAY_RESTARTING_SAY), self.theme.warn
        elif self._menu_rows():
            say = self._menu_focus_keys()
        elif self._colon_active():
            say = ("Enter run · Tab complete · Esc cancel", "Enter run · Esc cancel")
        elif self._newline_keys_due():
            say = NEWLINE_KEYS
        if not say and (dock := self._chart_dock()) is not None:
            chart, room = dock
            say = "← → range · ^O zoom · Esc closes" if chart.dock_has_controls(room) else "^O zoom · Esc closes"
        if not say and self._proofread_foreground():
            correction, spelling = self._proofread_at_cursor()
            if (correction is None and spelling is None) or self.proofread_status == proofread.DICTIONARY_ERROR:
                say = self.proofread_status
            elif correction is not None:
                say = proofread.HINT_CORRECT
            else:
                say = proofread.HINT_REMOVE if spelling.word in self.proofread_words else proofread.HINT_ADD
        leader_hint = not say and self._leader_armed()
        if leader_hint:
            say = self._leader_inline_forms()
        if not say and self._busy() and self._composer_open():
            say = self._busy_send_keys()
        badge = self._badge_forms()
        # A tiny terminal keeps its one line for the keys, as it does without the badge (`_badge_forms`).
        background = self._background_forms() if badge and not self._background_hidden() else ()
        # The count is sized on the whole line: the badge, the branch and the background-process row give way before
        # the count does (`info_line`).
        # Vim mode's INSERT or NORMAL (with bounded pending grammar), while the main composer owns keys.
        editing = self._vim_editing_label()
        # While a yolo call is out, the mode Shift+Tab presses lead to, dimmed (`mode_label`); the shell's own label wins.
        mode = self._display_mode()
        pending = mode != MODE_SHELL and bool(self.mode_pending)
        mode = self.mode_pending if pending else mode
        room = cols - inset - chip_column(mode, self.theme, editing, pending)
        if leader_hint and cols >= 80 and self.model and isinstance(say, tuple):
            # Choose a shorter hint before the full first form crowds the model off the line.
            names = model_forms(self.model)
            badge_width = line_width(badge[0]) + BADGE_GAP if badge else 0
            budget = room - badge_width - INFO_GAP - (cell_width(names[-1]) if names else 0)
            say = tuple(form for form in say if cell_width(form) <= budget) or say
        if isinstance(say, tuple) and say:
            room -= cell_width(LABEL_SEPARATOR + say[max(len(say) - 2, 0)])
        listing = self.list_selected is not None or self.tree_selected is not None
        chip = self._agent_chip(room) if not listing or self.slot is not None else ()
        right_forms, right_full = self._info_right_with_full_count()
        if self._busy():
            right_full = frozenset()
        line = info_line(
            mode=mode,
            width=cols - inset,
            theme=self.theme,
            right=right_forms,
            chip=chip,
            say=say,
            say_style=say_style,
            # While Hermes has approvals off on its own, Shift+Tab turns plan on and off and nothing else.
            cycle=HERMES_OWN_CYCLE.get(mode, "") if self.approvals_off_by_hermes else "",
            badge=badge,
            branch=branch_forms(self.git.state, self.theme) if self.git is not None and badge else (),
            background=background,
            watch=places_chip(
                self.theme, watches=self.watch_pulse.state.needs_action if self.watch_pulse is not None else 0,
                inbox=self._places_inbox, signals=self._places_signals,
            ) if badge else (),
            right_spare=int(bool(self.session_title)),  # the title goes before the row does (`_compose_info_right`)
            right_full=right_full,
            editing=editing,
            notice=self._update_notice(),
            pending=pending,
        )
        # Whether the row's form made it onto the line: what keeps its clock ticking (`_background_second`).
        words = "".join(span.text for span in line)
        self.bg_on_info = any("".join(span.text for span in form) in words for form in background)
        return (Span(" " * inset), *line) if inset and line else line

    def _info_inset(self) -> int:
        """Cells before the info line's text: `INFO_INSET` under the composer's rule; none on a tiny
        terminal, which draws no rule."""
        return 0 if is_tiny(self.size[1], self.size[0]) else INFO_INSET

    def _newline_keys_due(self) -> bool:
        """Whether the info line names the keys that add a line: the draft spans lines (typed, or a pasted chip of them)
        on a terminal that has sent no key report, where Shift+Enter would send it; idle, in normal mode."""
        return (
            not self.keyboard_protocol and self._composer_open() and not self._busy()
            and self._display_mode() == MODE_NORMAL and "\n" in self.composer.expanded()
        )

    def _slot_caret(self) -> tuple[int, int] | None:
        """The open picker's caret, at the end of its filter row (its last render's), or the history search's, at
        the end of its query; None with neither open.

        A question answered by picking has none: no key types anywhere there. A framed question whose text field is
        open has it on the field's row, where what is typed shows (`PromptSlot.inline_field`).
        """
        if self.slot is not None:
            return self.slot.caret if self.slot.inline_field else None
        picker = self._front_picker()
        return picker.caret if picker is not None and picker is not self.launch_picker else None  # type: ignore[attr-defined]

    def _menu_focus_keys(self) -> tuple[str, ...]:
        """Keys for an open `/` or `@` completion menu on the info line."""
        entries, token = self._menu_entries(), self._menu_token()
        if entries and token is not None and not self._menu_engaged(token):
            return MENU_MIDLINE_KEYS
        return MENU_ENGAGED_KEYS

    def _busy_send_keys(self) -> tuple[str, ...]:
        """Active-turn send/steer/queue cue on the info line when the composer is open."""
        seen = self.composer.shown()
        if self.composer.text.strip():
            can_steer = (
                self.transcript.running and self._steer_keys_live() and not self.plan_mode and not self.queued
                and not seen.startswith(("/", "!")) and not self.composer.images
            )
            return STEER_NOW_SAY if can_steer else QUEUE_ON_ENTER_SAY
        if self.plan_mode:
            return QUEUE_PLAN_SAY
        if self.transcript.running and self._steer_keys_live() and not self.queued:
            return TYPE_TO_STEER_SAY
        return ()

    def _picker_keys(self) -> tuple[str, ...]:
        """The open picker's or search's keys, said on the info line in place of the composer's; () with neither open."""
        if self.proofread_review is not None:
            return proofread.KEYS
        picker = self._front_picker()
        if picker is None:
            return ()
        if picker is self.launch_picker:
            return LAUNCH_PICKER_KEYS
        if picker is self.picker:
            return self.picker.keys()
        if picker is self.search:
            return SEARCH_HINTS
        if picker is self.model_picker:
            return self.model_picker.keys(explorer=self._model_explorer())
        return REWIND_PICKER_KEYS if picker is self.rewind_picker else MODEL_PICKER_KEYS

    def _interrupt_hint(self) -> str:
        """What the working row says Esc does to the turn: one Esc, or with vim mode on two from NORMAL and none
        offered from INSERT, where Esc goes to NORMAL."""
        if not self.composer.vim:
            return INTERRUPT_HINT
        return VIM_INTERRUPT_HINT if self.composer.normal else ""

    def _esc_interrupts(self) -> bool:
        """Whether the working row offers Esc for the interrupt: Esc interrupts the running turn now, nothing else
        taking it (`_escape`, and what has the keys), and no interrupt is on its way yet.

        So the screen gives Esc one meaning: a question, a picker, the search, the agent list, a picked steer or
        rewind, the `/` and `@` menus and, in vim mode, a draft each take it. While `interrupting…` shows, Esc still
        asks again.
        """
        return (
            self._busy() and self._composer_open() and self.list_selected is None and not self.path_items
            and not self._menu_entries() and self.agent_steer is None and self.rewind is None
            and self.tell_draft is None and not (self.composer.vim and self.composer.text) and not self.interrupting
        )

    # ── subagents ──

    def _spinner_frame(self) -> int:
        """The frame every spinner and sweep shows now; the first, always, with reduced motion."""
        return int(self.clock() / TICK_SECONDS) if self.motion else 0

    def _held_frame(self) -> int:
        """The spinner's frame at `_ambient_clock`: as `_spinner_frame` while the window has focus, held at the
        moment it lost it while not (the dag tree's motion, `agent_view._tree_view`)."""
        return int(self._ambient_clock() / TICK_SECONDS) if self.motion else 0

    def _tick_seconds(self) -> float:
        """How often the loop paints while something moves: each spinner step, once a second with reduced motion; at
        `ENTER_TICK_SECONDS` for the fraction of a second rows take to arrive."""
        if not self.motion:
            return REDUCED_TICK_SECONDS
        arriving = self.pager is None and self.decoder.unfocused_at is None and (
            self.roster.arriving(self.clock()) or self.transcript.arriving(self.clock())
            or self.tree_arrival.moving(self.clock()))
        return ENTER_TICK_SECONDS if arriving else TICK_SECONDS

    @property
    def keyboard_protocol(self) -> bool:
        """Whether Ctrl+Enter reaches the TUI apart from Enter: the terminal answered the kitty keyboard query with
        the flag pushed on, or a key has arrived as a CSI u or modifyOtherKeys report.

        Asking the terminal for those reports is not enough, since a terminal
        on the list can ignore the request and send Ctrl+Enter as Enter. So
        the row under the queued prompts names Ctrl+J, which every terminal
        sends apart from Enter, until one of those, and Ctrl+Enter from then
        on: from the first frame on a terminal that answers the query.
        """
        return self.decoder.protocol_reported

    def _tail(self, cols: int) -> list[Line]:
        self.tail_spacer = False  # until the rows below say otherwise: a tail that raises (`_drawn`) has no spacer
        if self.viewing is not None:
            return self._view_tail(self.viewing, cols)
        now = self.clock()
        # Never more than the screen; running tools' marks pulse unless motion is reduced. Briefings held under a live
        # block get what the last frame left the tail above its working rows (`Transcript.live_lines`'s `room`).
        budget = self.frame_budget
        room = (None if budget is None
                else self.size[1] - (budget.total - budget.tail - budget.pad) - budget.floor - 1)
        if self.decoder.unfocused_at is not None:
            self.transcript.end_arrivals()
        lines = live_tail(self.transcript, cols, self.size[1], self.theme, self._queued_rows(cols),
                          now=now if self.motion else None, glint=self._aura_moves(), room=room)
        compressing = self._compressing_since()
        alert = self._pending_wait() if compressing is None else None
        ended = self._wait_end_shown() if compressing is None and alert is None else None
        # A blank row above the working row, as between two blocks; the frame drops it first when rows are short.
        self.tail_spacer = (self._busy() or compressing is not None or alert is not None or ended is not None) and bool(
            lines) and bool(lines[-1])
        if self.tail_spacer:
            lines.append(())
        if self._busy() and self.waiting_since is not None:
            # The turn waits on the person: no spinner, and one clock, the wait's. A framed clarify question
            # carries that clock on its own key row (`PromptSlot.framed`), where the person is looking, as
            # Hermes' 60-minute clarify timeout makes it worth seeing; this row would only repeat it.
            if not self._framed_wait():
                waited = elapsed_text(now - self.waiting_since)
                row = (Span(WAITING_GLYPH, self.theme.user), Span(self._waiting_words(), self.theme.text),
                       Span(f" ({waited})", self.theme.muted))
                lines.append(truncate_line(row, cols))
        elif self._busy() and self.interrupting:
            elapsed = elapsed_text(now - (self.busy_since or now))
            written = f" · ↓{compact_count(self.turn_shown)} tokens" if self.turn_shown else ""
            row = (Span(WORKING_GLYPHS[0], self.theme.warn), Span(" "), Span(INTERRUPTING, self.theme.warn),
                   Span(f" ({elapsed}{written})", self.theme.muted))
            lines.append(truncate_line(row, cols))
        elif self._busy():
            # Keep OMH Native TUI spinner verbs English-only (ignore localized non-ASCII spinner verbs from Hermes
            # like Korean "숙고 중" when `display.language` is non-English). When Hermes reports a provider retry or
            # auto-recovery backoff on `status.update`, promote it to the primary warn slot instead of hiding it as a
            # dim tail that gets dropped on split panes while leaving `Working… (… · thinking with high effort)`.
            activity_is_spinner = spinner_shaped(self.transcript.activity)
            raw_spun = working_verb(self.transcript.activity) if activity_is_spinner else ""
            has_non_ascii_letter = any(
                unicodedata.category(ch)[0] in "LM" and not ch.isascii() for ch in raw_spun
            )
            spun = raw_spun if (raw_spun and not has_non_ascii_letter) else ""
            self.spinner_verb = spun or self.spinner_verb
            verb = self.spinner_verb or WORKING_VERB
            recovery_source = self.transcript.status if (not self.transcript.tool_running() and is_recovery_status(self.transcript.status)) else ""
            frame = self._spinner_frame()
            elapsed = elapsed_text(now - (self.busy_since or now))
            written = f"↓{compact_count(self.turn_shown)} tokens" if self.turn_shown else ""
            interrupt = self._interrupt_hint() if self._esc_interrupts() else ""  # else Esc means something else now
            if recovery_source:
                recovery_text = f"{recovery_status_label(recovery_source)}…"
                lead = (Span(WORKING_GLYPHS[frame % len(WORKING_GLYPHS)], self.theme.warn), Span(" "),
                        Span(recovery_text, self.theme.warn))
                row: Line = lead
                for facts in ((elapsed, written, interrupt), (elapsed, interrupt), (interrupt,)):
                    joined = " · ".join(fact for fact in facts if fact)
                    candidate = (*lead, *((Span(f" ({joined})", self.theme.muted),) if joined else ()))
                    if line_width(candidate) <= cols:
                        row = candidate
                        break
                lines.append(truncate_line(row, cols))
                tip = self._tip_line(cols)
                if tip is not None:
                    lines.append(tip)
                return lines
            raw_status = self.transcript.status if self.transcript.status.strip() else ("" if activity_is_spinner else self.transcript.activity)
            recall_parts = omh_recall_status_parts(raw_status)
            said = (recall_parts[1] if recall_parts else "") or working_verb(self.transcript.status) or ("" if activity_is_spinner else working_verb(self.transcript.activity))
            text = f"{verb}…"
            if self.transcript.moa:
                text = f"{text} · {self.transcript.moa}"
            effort = ""
            if self.effort in contract.REASONING_LEVELS and self.effort != "none":  # `none` is thinking off
                effort = THINKING_EFFORT.format(self.effort_shown)
            lead = (Span(WORKING_GLYPHS[frame % len(WORKING_GLYPHS)], self.theme.accent), Span(" "),
                    *working_spans(text, frame, self.theme))
            # A narrow row drops whole facts, the effort first (the info line says it where it has room), then the
            # tokens, the time, and the interrupt last; only a verb too long for the row alone is cut at the edge.
            row = lead
            if recall_parts:
                recall_glyph, recall_text = recall_parts
                status: Line = (
                    Span(" · ", self.theme.faint),
                    Span(recall_glyph, self.theme.accent),
                    Span(f" {recall_text}", self.theme.faint),
                )
            elif said:
                status = (Span(f" · {said}", self.theme.faint),)
            else:
                status = ()
            silent = now - max(self.inbound_at, self.busy_since or now)
            if silent >= GATEWAY_SILENCE_SECONDS and not self.transcript.tool_running():  # in place of the status
                status = (Span(f" · {GATEWAY_SILENCE.format(seconds=int(silent))}", self.theme.warn),)
            for facts, tail in (((elapsed, written, effort, interrupt), status), ((elapsed, written, effort, interrupt), ()),
                                ((elapsed, written, interrupt), ()), ((elapsed, interrupt), ()), ((interrupt,), ())):
                joined = " · ".join(fact for fact in facts if fact)
                candidate = (*lead, *((Span(f" ({joined})", self.theme.muted),) if joined else ()), *tail)
                if line_width(candidate) <= cols:
                    row = candidate
                    break
            lines.append(truncate_line(row, cols))
            tip = self._tip_line(cols)
            if tip is not None:
                lines.append(tip)
        elif compressing is not None:
            # A `/compress` out with no turn running: the spinner, a gauge and its clock, so the wait reads as alive,
            # then a blank row so it does not sit on the composer's rule (the owner, 2026-11-14).
            lines.append(self._compress_row(now - compressing, cols))
            lines.append(())
        elif alert is not None:
            # What the session waits on between turns, named (`_wait_row`); then, for a moment, that it ended.
            lines.append(self._wait_row(alert, cols))
            self.alert_second = int(self.wall_clock())
        elif ended is not None:
            glyph, words, _at = ended
            lines.append(truncate_line((Span(f"{glyph} {words}", self.theme.muted),), cols))
        return lines

    def _view_tail(self, view: SubagentView, cols: int) -> list[Line]:
        """The live rows of a subagent's session on screen, and its own working row while it (or a turn continued
        on its watch session) runs: the spinner, `Working…`, its time and output tokens, as main's row reads."""
        now = self.clock()
        if self.decoder.unfocused_at is not None:
            view.transcript.end_arrivals()
        lines = view.transcript.live_lines(cols, self.theme, max_rows=self.size[1], now=now if self.motion else None)
        if not lines and view.transcript.taken_any:
            lines = [()]
        if not self._view_working():
            return lines
        self.tail_spacer = bool(lines) and bool(lines[-1])
        if self.tail_spacer:
            lines.append(())
        agent = self.roster.agents.get(view.subagent_id)
        frame = self._spinner_frame()
        facts = [elapsed_text(agent.elapsed(now))] if agent is not None else []
        if agent is not None and agent.output_tokens:
            facts.append(f"↓{compact_count(agent.output_tokens)} tokens")
        row: Line = (Span(WORKING_GLYPHS[frame % len(WORKING_GLYPHS)], self.theme.accent), Span(" "),
                     *working_spans(f"{WORKING_VERB}…", frame, self.theme),
                     *((Span(f" ({' · '.join(facts)})", self.theme.muted),) if facts else ()))
        lines.append(truncate_line(row, cols))
        return lines

    def _view_working(self) -> bool:
        """Whether the subagent on screen runs: its own run, or a turn continued on its watch session."""
        return self.viewing is not None and (self.viewing.running or self.viewing.turn_running)

    def _queued_rows(self, cols: int) -> list[Line]:
        """The queued prompts in the chat, above the working row (`queue_lines`), with what the oldest offers: the
        send-now key while it can send it now, else Up; `Held` once a stopped turn held the queue."""
        if not self.queued:
            return []
        if self.queue_held:
            hint = QUEUE_HELD_HINT
        elif self._steer_keys_live() and self._queue_head_sends_now():
            hint = SEND_NOW_HINT.format(key=SEND_NOW_KEYS[self.keyboard_protocol])
        else:
            hint = QUEUE_EDIT_HINT
        prompts = [(line.shown or line.text, tuple(image_caption(image) for image in line.images),
                    tuple(self.previews.get(image.label) for image in line.images)) for line in self.queued]
        return queue_lines(prompts, cols, self.theme, hint)

    def _wait_row(self, waits: tuple[Wait, ...], cols: int) -> Line:
        """What the session waits on: the working row's spinner, the longest wait's verb (`Waiting for CI…`, plain
        `Waiting…` where nothing names it, `wait_kinds`), then its clock, its detail and the other waits counted
        (`+1 test run · 1 agent`, `+4 agents` where the longest is itself an agent, so the row and the agent view add
        up to one number; a primary nothing names is counted with them, as the row always counted). A narrow
        row drops the counts' kind words (back to `1 agent · terminal`), then the detail, then reads as it did before
        it named anything, `Waiting… (<clock> · 1 agent · terminal)`, cut at the edge only past that. The spinner
        holds while the window is unfocused (#2542); the clock counts on."""
        primary = waits[0]
        counted = waits if primary.kind is None else waits[1:]
        clock = elapsed_text(primary.seconds)
        verb = primary.kind.verb if primary.kind is not None else ALERT_WAIT_VERB
        detail = [primary.kind.detail] if primary.kind is not None and primary.kind.detail else []
        frame = self._held_frame()
        spinner = (Span(WORKING_GLYPHS[frame % len(WORKING_GLYPHS)], self.theme.accent), Span(" "))
        beside = primary.agent and counted is not waits
        forms = ((verb, [clock, *detail, *count_words(counted, beside)]),
                 (verb, [clock, *detail, *plain_counts(counted, beside)]),
                 (verb, [clock, *plain_counts(counted, beside)]), (ALERT_WAIT_VERB, [clock, *plain_counts(waits)]))
        row: Line = ()
        for said, facts in forms:
            row = (*spinner, *working_spans(f"{said}…", frame, self.theme),
                   Span(f" ({' · '.join(facts)})", self.theme.muted))
            if line_width(row) <= cols:
                return row
        return truncate_line(row, cols)

    def _pending_wait(self) -> tuple[Wait, ...] | None:
        """What the session waits on between turns, longest first (`wait_kinds.Wait`: its seconds and what it is);
        None during a turn and when nothing it waits on runs. Read from structure only, never from what the model said:
        - the session's background processes still running that Hermes will wake it for (`notify_on_complete`, or
          `watch_patterns` on a match), as their checkpoint records, none once one ended unreported (the info line
          offers its result): each named by its command's words in command position (`wait_kinds.classify`), or by
          the first pattern its `terminal` result armed (`Watching for "<pattern>"`);
        - the delegated children still running, which wake the parent as they end: the running or stuck lanes of the
          delegation graph the HUD reads (a dag-ulw node, a `delegate_task` child), each with the graph's time
          counted on since the HUD read it. A dag-ulw run is one wait, `Running <run name>` with its nodes' states
          counted (`wait_kinds.dag_wait`); a child is named by its category or role (`wait_kinds.lane_wait`).
        As a side effect it keeps the longest wait it last saw, and when that wait ends with nothing else waiting it
        leaves the end line `_tail` draws for WAIT_END_SECONDS (`wait_end`)."""
        if self._busy():
            self.wait_primary, self.wait_end = None, None  # never shown during a turn, nor carried across one
            return None
        waits = self._waits()
        seen = self.wait_primary
        if seen is not None and seen[0] == self.stored_id and all(wait.key != seen[1].key for wait in waits):
            self.wait_end = None if waits else self._wait_ended(seen[1])
        self.wait_primary = (self.stored_id, waits[0]) if waits else None
        if waits:
            self.wait_end = None  # a later wait still running: the row goes straight back to it
        return tuple(waits) or None

    def _waits(self) -> list[Wait]:
        """Every wait `_pending_wait` names, longest first (a tie keeps processes first, then the graph's order)."""
        wall = self.wall_clock()
        waits: list[Wait] = []
        if self.bg_done is None and self._background_live():
            for process in self.bg_running:
                if not (process.notify or process.watched):
                    continue
                pattern = self.bg_waking.get(process.proc_id, "")
                kind = watching(pattern) if pattern else classify(process.command, started_at=process.started_at,
                                                                     now=wall)
                waits.append(Wait(process.proc_id, wall - process.started_at, kind))
                self.wait_askable[process.proc_id] = askable(process)
                while len(self.wait_askable) > BG_WAKING_KEPT:
                    del self.wait_askable[next(iter(self.wait_askable))]
        payload = self.hud.payload if self.hud is not None else None
        graph = payload.get("delegation_graph") if isinstance(payload, Mapping) and not payload.get("error") else None
        # A run its end print retired is over, whatever this read of the HUD still says (`_run_gone`).
        live = isinstance(graph, Mapping) and graph.get("status") == "active" and not (
            graph_is_dag(payload) and self._run_gone(graph))
        nodes = [node for node in graph.get("nodes") or [] if isinstance(node, Mapping) and node.get("kind") != "root"
                 ] if live else []
        read_at = self.hud.received_at if self.hud is not None else 0.0
        since = wall - read_at if 0 < read_at <= wall else 0.0

        def seconds(lane: Mapping[str, Any]) -> float:
            elapsed = lane.get("elapsed_seconds")
            return float(elapsed) + since if isinstance(elapsed, int | float) and not isinstance(elapsed, bool) else 0.0

        def running(lane: Mapping[str, Any]) -> bool:
            return lane.get("state") in ("running", "stuck")

        dag = graph_is_dag(payload) and isinstance(graph, Mapping)
        run = [node for node in nodes if dag and node.get("outside_dag") is not True]
        if any(running(node) for node in run):
            out = [node for node in run if running(node)]
            name = str(graph.get("name") or "")  # type: ignore[union-attr]
            waits.append(Wait(f"{DAG_WAIT_KEY}{name}", max(seconds(node) for node in out), dag_wait(name, run),
                              tuple(str(node.get("id")) for node in out)))
        for lane in nodes:
            if running(lane) and not (dag and lane.get("outside_dag") is not True):
                waits.append(Wait(f"lane:{lane.get('id')}", seconds(lane), lane_wait(lane), (str(lane.get("id")),)))
        return sorted(waits, key=lambda wait: -wait.seconds)

    def _wait_ended(self, wait: Wait) -> tuple[str, str, float] | None:
        """The end line for `wait`, which left the waits: `✓ <Kind> finished (<elapsed>)`, `✗ <Kind> failed (…)` for a
        lane the graph now says failed, `· <Kind> ended (…)` for a process (its checkpoint has no exit code) or a lane
        interrupted or unknown. The elapsed is the wait's own time as the row last showed it. None where its end is
        not seen: a process still in the checkpoint (it only stopped counting, as when another one ended unreported),
        or a lane the graph no longer lists or still lists running (a HUD read that failed reads no graph)."""
        label = wait.kind.label if wait.kind is not None else WAIT_UNNAMED
        took = elapsed_text(wait.seconds)
        if not wait.agent:
            if any(process.proc_id == wait.key for process in self.bg_running):
                return None
            # Only a process OMH could ask about (`askable`, pid and start time) is said to have ended: off that,
            # a row gone from the checkpoint may be one another Hermes writer dropped while it runs.
            if not self.wait_askable.get(wait.key, False):
                return None
            return WAIT_ENDED, f"{label} ended ({took})", self.clock()
        payload = self.hud.payload if self.hud is not None else None
        graph = payload.get("delegation_graph") if isinstance(payload, Mapping) and not payload.get("error") else None
        states = {str(node.get("id")): node.get("state") for node in (graph.get("nodes") or [] if isinstance(
            graph, Mapping) else []) if isinstance(node, Mapping)}
        now = [states.get(lane) for lane in wait.lanes]
        # Only a settled lane has ended: a parked or held dag node reads `waiting`, which is not over (`_DAG_VIEW`).
        if any(state not in SETTLED_NODE_STATES for state in now):
            return None
        if wait.key.startswith(DAG_WAIT_KEY):
            # The whole run ticks only when the panel's own summary would call it over (every lane settled, none
            # hidden, the run not open), and then with every lane's state, an earlier failure included.
            if not isinstance(graph, Mapping) or not dag_run_summary(graph):
                label = f"{label}: {len(now)} node{'' if len(now) == 1 else 's'}"
            else:
                now = [node.get("state") for node in graph.get("nodes") or [] if isinstance(node, Mapping)
                       and node.get("kind") != "root" and node.get("outside_dag") is not True]
        if "failed" in now:
            return WAIT_FAILED, f"{label} failed ({took})", self.clock()
        if any(state in ("interrupted", "unknown") for state in now):
            return WAIT_ENDED, f"{label} ended ({took})", self.clock()
        return WAIT_FINISHED, f"{label} finished ({took})", self.clock()

    def _forget_waits(self) -> None:
        """Drop the wait last seen and its end line: a turn started or the session changed, so neither is this idle
        stretch's any more. Called where the change happens, not on a repaint, since several events (a whole turn,
        start to end) can arrive between two frames."""
        self.wait_primary, self.wait_end = None, None

    def _wait_end_shown(self) -> tuple[str, str, float] | None:
        """The end line `_tail` draws (`wait_end`) while its WAIT_END_SECONDS last, between turns; else None."""
        end = self.wait_end
        if end is None or self._busy() or self.clock() - end[2] >= WAIT_END_SECONDS:
            return None
        return end

    def _waiting_words(self) -> str:
        """What the working row says while the turn waits on the person: an approval and a clarify question by name,
        anything else (a sudo or secret prompt) STATE_WAITING."""
        method = self.slot.method if self.slot is not None else ""
        return WAITING_APPROVAL if method == "approval" else WAITING_ANSWER if method == "clarify" else STATE_WAITING

    def _compress_row(self, waited: float, cols: int) -> Line:
        """`✻ Compacting conversation… ━━━━━━────── (11s)`: the gauge is the time waited eased toward
        COMPRESS_GAUGE_CEILING, never a measure Hermes gave. A narrow row drops the gauge first, then the clock."""
        frame = self._spinner_frame()
        lead = (Span(WORKING_GLYPHS[frame % len(WORKING_GLYPHS)], self.theme.accent), Span(" "),
                *working_spans(f"{COMPRESSING_VERB}…", frame, self.theme))
        part = COMPRESS_GAUGE_CEILING * (1.0 - math.exp(-max(waited, 0.0) / COMPRESS_GAUGE_SECONDS))
        filled = min(COMPRESS_GAUGE_CELLS - 1, int(part * COMPRESS_GAUGE_CELLS))
        gauge = (Span(" "), Span(CONTEXT_GAUGE_FILLED * filled, self.theme.accent),
                 Span(CONTEXT_GAUGE_EMPTY * (COMPRESS_GAUGE_CELLS - filled), self.theme.dim))
        clock = (Span(f" ({elapsed_text(waited)})", self.theme.muted),)
        for candidate in ((*lead, *gauge, *clock), (*lead, *clock), lead):
            row = tuple(span for span in candidate if span.text)
            if line_width(row) <= cols:
                return row
        return truncate_line(lead, cols)

    def _working_rows(self) -> int:
        """The tail's last rows that say a turn runs, as `_tail` draws them: the working (or waiting, or
        interrupting) row, and the tip under the working row from TIP_MIN_ROWS rows. The agent view leaves the tail
        these (`layout.allocate`'s `tail_floor`), so a short terminal never loses the row saying a turn runs. While
        a subagent's session is on screen, its own working row alone."""
        if self.viewing is not None:
            return int(self._view_working())
        if not self._busy():  # the compression's row and the blank row under it, or the wait's row or its end line
            if self._compressing_since() is not None:
                return 2
            return int(self._pending_wait() is not None or self._wait_end_shown() is not None)
        if self._framed_wait():
            return 0  # `_tail` draws no row: the framed question's key row carries the wait's clock
        return 1 + int(self.size[1] >= TIP_MIN_ROWS and self.waiting_since is None and not self.interrupting)

    def _framed_wait(self) -> bool:
        """Whether the turn waits on a framed clarify question (`PromptSlot.framed`), whose key row says how long it
        has waited, so `_tail` draws no waiting row and `_working_rows` counts none."""
        return self._busy() and self.waiting_since is not None and self.slot is not None and self.slot.framed

    def _tip_line(self, cols: int) -> Line | None:
        """The working row's tip, `  ⎿  Tip: …`, the same all turn and the next one in TIPS the turn after; None on a
        terminal under TIP_MIN_ROWS rows. CYCLE_TIP reads HERMES_OWN_CYCLE_TIP while Hermes has approvals off on its own.

        It is the tail's last row, and the region gives the slot (a question, a
        picker, a menu, the plan) and the agent view their rows before the tail's,
        so the tip takes a row from the transcript above it, never from them;
        and it stays while they open, so the rows under it do not move.
        """
        if self.size[1] < TIP_MIN_ROWS:
            return None
        if self.tip_turn != self.busy_since:
            self.tip_turn, self.tip_index = self.busy_since, self.tip_index + 1
        tip = TIPS[self.tip_index % len(TIPS)]
        if tip == CYCLE_TIP and self.approvals_off_by_hermes:
            tip = HERMES_OWN_CYCLE_TIP
        return truncate_line(
            (Span(OUTPUT_INDENT), Span(OUTPUT_MARK, self.theme.dim), Span(f"Tip: {tip}", self.theme.hint)), cols
        )

    def _slot_cap(self, cols: int, rows: int) -> int:
        """The rows the slot may take; with the composer hidden it has the composer frame's rows too
        (`layout.choice_cap`)."""
        cap = choice_cap(rows, cols) if self._composer_hidden() else slot_cap(rows, cols)
        if self._picker_cards() or self._model_explorer():
            cap = max(cap, tall_cap(rows, cols))
        if self.slot is not None:
            cap = max(cap, 1)  # on a tiny terminal a question answered with text keeps a row for its label (`allocate`)
        return cap

    def _picker_cards(self) -> bool:
        """Whether the session picker is drawn as Claude Code's resume picker (`SessionPicker.card_lines`), taking
        most of the screen (`layout.tall_cap`): it has the keys, no question is over it, and the cards fit."""
        if self.slot is not None or self.picker is None or self._front_picker() is not self.picker:
            return False
        cols, rows = self.size
        return self.picker.fits_cards(cols, tall_cap(rows, cols))

    def _model_explorer(self) -> bool:
        """Whether `/model` is drawn as the 2-pane Model Explorer (`ModelPicker.explorer_lines`), taking most of the
        screen (`layout.tall_cap`): it has the keys, no question is over it, and the terminal has room."""
        if self.slot is not None or self.model_picker is None or self._front_picker() is not self.model_picker:
            return False
        cols, rows = self.size
        return self.model_picker.fits_explorer(cols, tall_cap(rows, cols))

    def _chart_dock(self, room: int | None = None) -> tuple[ChartView, int] | None:
        chart = self._screen_transcript().chart_view
        if (chart is None or not self._composer_open() or self.proofread_review is not None or self._menu_rows()
                or self.tell_draft is not None or self.rewind is not None or self.agent_steer is not None):
            return None
        if room is None:
            cols, rows = self.size
            cap = self._slot_cap(cols, rows)
            room = cap - len(self._slot_status_lines(cols, cap))
        return (chart, room) if room > 0 else None

    def _chart_range_key(self, event: Key | Paste) -> bool:
        if (not isinstance(event, Key) or event.name not in (LEFT, RIGHT) or event.ctrl or event.alt or event.shift
                or self.composer.text or self.composer.pending or self.composer.visual):
            return False
        dock = self._chart_dock()
        if dock is None:
            return False
        chart, room = dock
        if not chart.dock_has_controls(room):
            return False
        chart.step(event.name)
        self.escape_armed = None
        return True

    def _chart_click(self, event: Mouse) -> bool:
        if (self.chart_clickable is None or self.redraw_at is not None or event.button != BUTTON_LEFT
                or not event.pressed or event.motion or event.shift or event.alt or event.ctrl):
            return False
        chart, above, hits = self.chart_clickable
        last = self.region.last_row(self.size[1])
        dock = self._chart_dock()
        if (last is None or last - (event.y - 1) != above
                or dock is None or chart is not dock[0] or not chart.dock_has_controls(dock[1])):
            return False
        for hit in hits:
            if hit.start <= event.x - 1 < hit.end:
                chart.index = int(hit.subagent_id)
                self._drop_selection()
                self.dirty = True
                return True
        return False

    def _slot_lines(self, cols: int, rows: int) -> list[Line]:
        """The slot's rows, at most `_slot_cap`."""
        cap = self._slot_cap(cols, rows)
        self.menu_under = []
        self.panel_shown = False  # the plan panel is in the slot (`_menu_or_panel_lines`): it gets its blank rows
        if cap <= 0:
            return []
        # The info line says a question's or a picker's keys at every height; their rows do not.
        if self.proofread_review is not None:
            return self.proofread_review.lines(cols, self.theme, cap, self.composer)
        if self.slot is not None:
            # Hermes gives up on a clarify after an hour, so the key row says how long it has waited once that
            # is a minute or more (`WAIT_SHOWN_SECONDS`); a fresh question says nothing about time.
            seconds = self.clock() - self.waiting_since if self.waiting_since is not None else 0.0
            waited = elapsed_text(seconds) if seconds >= WAIT_SHOWN_SECONDS else ""
            self._sync_draft(self.slot)  # the clarify field's words, shown on its row while the list has focus
            return self.slot.lines(cols, self.theme, cap, waiting=len(self.waiting_requests), waited=waited)
        front = self._front_picker()  # the one `_on_input` gives the keys to
        if front is not None and front is self.launch_picker:
            shown = [] if self.card_state == CARD_LIVE else self._launch_preview(cols)
            return self.launch_picker.lines(cols, self.theme, cap, self._launch_swatches(), shown)
        if self.picker is not None and (front is self.picker or front is None):  # one waiting is drawn too
            if self._picker_cards():
                return self.picker.card_lines(cols, self.theme, cap, self.wall_clock())
            return self.picker.lines(cols, self.theme, cap, self.wall_clock())
        if front is not None and front is self.search:
            return self.search.lines(cols, self.theme, cap)
        if front is not None and front is self.rewind_picker:
            return self.rewind_picker.lines(cols, self.theme, cap, self.wall_clock())
        if self.model_picker is not None:
            if self._model_explorer():
                return self.model_picker.explorer_lines(cols, self.theme, cap)
            return self.model_picker.lines(cols, self.theme, cap)
        status = self._slot_status_lines(cols, cap)
        room = cap - len(status)
        if (dock := self._chart_dock(room)) is not None:
            chart, chart_room = dock
            self.panel_shown = self.plan_room_collapsed = False
            return chart.dock(cols, self.theme, chart_room) + status
        menu = self._drawn("the menu or HUD panel", lambda: self._menu_or_panel_lines(cols, room), cols)
        if self.menu_below:  # the menu goes under the composer, and the panel stays away as it does for the menu
            self.menu_under, menu = menu, []
            self.panel_shown = False
        return menu + status

    def _slot_status_lines(self, cols: int, cap: int) -> list[Line]:
        # Nothing has the keys, or the agent list under the info line has them (the slot keeps its rows then, so
        # nothing moves): the `waiting for the image…` row takes the slot's last row, right above the composer's top
        # rule, while a submit is held for a paste, Hermes' notification the row above it, Hermes' standing goal the
        # row above that, and the menu or the plan gets the rows left. The queued prompts are in the chat, above the
        # working row (`_queued_rows`). The background-process row is on the info line under the composer
        # (`_info_line`).
        found = self._image_wait_line(cols)
        waiting = [found] if found is not None else []
        switching = self._switch_line(cols)
        if switching is not None:
            waiting.append(switching)
        loading = self._list_waiting_kind()
        if loading:  # `/resume`'s or `/rewind`'s list is on its way
            line = LIST_WAIT_LINES.get(loading, LIST_WAIT_LINE)
            waiting.append(truncate_line((Span(" " * cell_width(QUEUE_GLYPH)), Span(line, self.theme.muted)), cols))
        taken = len(waiting)
        # What a copy just did, for COPY_NOTE_SECONDS, then Hermes' own notice: neither hides the other.
        said = [note for note in (self.copy_note, self.notification) if note is not None][: max(cap - taken, 0)]
        notice = [note.line(cols, self.theme) for note in said]
        shown = goal_line(self.goal, cols, self.theme) or self._persistent_line(cols)
        goal = [shown] if shown is not None and cap > taken + len(notice) else []
        return goal + notice + waiting

    def _menu_or_panel_lines(self, cols: int, cap: int) -> list[Line]:
        if cap <= 0:
            return []
        rows = self._menu_rows()
        if rows:
            index = self.colon_menu_index if self._colon_active() else self.menu_index
            return _menu_lines(rows, min(index, len(rows) - 1), cols, cap, self.theme)
        payload = self.hud.payload if self.hud is not None else None
        if payload is None:
            return []
        show_plan = not self.retired_plan or plan_text(payload) != self.retired_plan
        lines = panel_lines(
            payload, cols, cap, self.theme, self.wall_clock(), received_at=self.hud.received_at,
            show_agents=False, show_graph=False,  # the agent view under the info line draws them
            show_plan=show_plan,
            motion=self.motion,
            color_depth=self.color_depth,
            plan_folded=self.plan_folded,
            fold_key=PLAN_FOLD_KEY,
        )
        self.panel_shown = bool(lines)
        self.plan_room_collapsed = show_plan and plan_room_collapsed(payload, cap)
        return lines

    def _context_style(self) -> Style:
        percent = self.context_percent if self.context_percent is not None else 0.0
        if percent >= CONTEXT_BAD_PERCENT:
            return self.theme.error
        return self.theme.warn if percent >= CONTEXT_WARN_PERCENT else self.theme.muted

    def _context_forms(self) -> list[Line]:
        """The context's forms, longest first: `ctx ━━━━──────── 37% 74k/200k`, then without the token counts (used
        over the most the context holds), then `ctx 37%`; none before Hermes sent context figures.

        The filled cells and the percent turn warn from `CONTEXT_WARN_PERCENT`
        full and error from `CONTEXT_BAD_PERCENT`; under `NO_COLOR` the
        filled and the empty cells still tell the part used.
        """
        percent = self.context_percent
        if percent is None:
            return []
        style = self._context_style()
        filled = min(CONTEXT_GAUGE_CELLS, max(0, int(percent * CONTEXT_GAUGE_CELLS / 100 + 0.5)))
        spans = (
            Span("ctx ", self.theme.muted),
            Span(CONTEXT_GAUGE_FILLED * filled, style),
            Span(CONTEXT_GAUGE_EMPTY * (CONTEXT_GAUGE_CELLS - filled), self.theme.dim),
            Span(f" {percent:.0f}%", style),
        )
        gauge: Line = tuple(span for span in spans if span.text)
        forms = [gauge, (Span(f"ctx {percent:.0f}%", style),), (Span(f"{percent:.0f}%", style),)]
        if self.context_used is not None and self.context_max is not None:
            counts = f" {compact_count(self.context_used)}/{compact_count(self.context_max)}"
            forms.insert(0, (*gauge, Span(counts, self.theme.muted)))
        return forms

    def _info_right(self) -> tuple[Line, ...]:
        """The info line's right side, composed again only when something it shows changed (a spinner tick changes nothing).

        Its forms are the same at every width; `info_line` picks the one that fits.
        """
        return self._info_right_with_full_count()[0]

    def _info_right_with_full_count(self) -> tuple[tuple[Line, ...], frozenset[Line]]:
        """Cached right-side forms and the subset keeping full telemetry."""
        pending_model = self.model_asked or (self.model_deferred[0] if self.model_deferred is not None else "")
        shown = (self.model, pending_model, self.context_percent, self.context_used, self.context_max,
                 self.effort_shown, self.effort_asked, self._busy(), self.slot is not None, self.session_title,
                 self.transcript.open_calls(0.0),  # how many, and which is the oldest: its start, negated
                 self.show_cost and self.session_cost)
        held = self.info_held
        if held is not None and held[0] == shown and held[1] is self.theme and held[2] is self.hud:
            return held[3], held[4]
        forms, full_set = self._compose_info_right_with_full_count()
        self.info_held = (shown, self.theme, self.hud, forms, full_set)
        return forms, full_set

    def _compose_info_right(self) -> tuple[Line, ...]:
        """The right side's forms, longest first: the session's title, the HUD's chips, the model, the context and the
        effort, then less."""
        forms, _full_count = self._compose_info_right_with_full_count()
        return forms

    def _compose_info_right_with_full_count(self) -> tuple[tuple[Line, ...], frozenset[Line]]:
        """The right side's forms, longest first, and the subset keeping full telemetry (model, context, effort)."""
        payload = self.hud.payload if self.hud is not None else None
        chips = list(hud_chips(payload, self.theme, turn_runs=self._busy(), question_waits=self.slot is not None,
                               own_calls=self.transcript.open_calls(self.clock())))
        contexts = self._context_forms() or [()]
        asked = self.effort_asked
        effort: Line = (
            (Span(effort_words(asked) + PENDING_MARK, self.theme.dim),) if asked
            else (Span(effort_words(self.effort_shown), self.theme.muted),)
        )
        effort_compact: Line = (
            (Span(effort_words(asked, compact=True) + PENDING_MARK, self.theme.dim),) if asked
            else (Span(effort_words(self.effort_shown, compact=True), self.theme.muted),)
        )
        pending_model = self.model_asked or (self.model_deferred[0] if self.model_deferred is not None else "")
        model_shown = pending_model or self.model
        model_style = self.theme.dim if pending_model else self.theme.muted
        model_mark = PENDING_MARK if pending_model else ""
        models: list[Line] = [(Span(name + model_mark, model_style),) for name in model_forms(model_shown)]
        short = models[-1] if models else ()
        compact_name = truncate(model_forms(model_shown)[-1], COMPACT_MODEL_CELLS) if models else ""
        compact_model: Line = (Span(compact_name + model_mark, model_style),) if compact_name else ()
        model_variants = [short] if not compact_model or compact_model == short else [short, compact_model]
        full_fields = [[*chips, model, contexts[0], effort] for model in models]
        full_fields += [[*chips, short, context, effort] for context in contexts[1:-1]]
        compact_full_fields = [
            *([[*chips, short, contexts[-1], effort]] if len(contexts) > 1 else []),
            *([*chips, m, context, effort_compact] for m in model_variants for context in contexts[1:]),
        ]
        degraded_fields = [
            [*chips, short, effort],
            [*chips, short],
            [*chips, contexts[0], effort],
            *([*chips, context] for context in contexts[:-1]),
            chips,
        ]
        if self.show_cost and self.session_cost:
            cost: Line = (Span(self.session_cost, self.theme.muted),)
            full_fields = [[*full_fields[0], cost], *full_fields]
        forms: list[Line] = []
        for parts in [*full_fields, *degraded_fields, *compact_full_fields]:
            joined: Line = ()
            for part in (part for part in parts if part):
                joined += ((Span(INFO_SEPARATOR, self.theme.dim),) if joined else ()) + part
            if joined and joined not in forms:
                forms.append(joined)
        if self.session_title:
            title: Line = (Span(truncate(self.session_title, INFO_TITLE_CELLS), self.theme.muted),)
            forms.insert(0, (*title, Span(INFO_SEPARATOR, self.theme.dim), *forms[0]) if forms else title)
        full_set = set()
        for parts in [*full_fields, *compact_full_fields]:
            joined = ()
            for part in (part for part in parts if part):
                joined += ((Span(INFO_SEPARATOR, self.theme.dim),) if joined else ()) + part
            if joined:
                full_set.add(joined)
        if self.session_title and forms:
            full_set.add(forms[0])
        return tuple(forms), frozenset(full_set)


# ── entry point ───────────────────────────────────────────────────────────


def _holds_cursor_report(data: bytes) -> bool:
    """Whether `data` holds a cursor position report: `ESC[`, a row, `;`, a column and `R`."""
    start = data.find(CURSOR_REPORT_START)
    while start >= 0:
        end = data.find(CURSOR_REPORT_FINAL, start)
        if end < 0:
            return False
        row, separator, column = data[start + len(CURSOR_REPORT_START) : end].partition(b";")
        if separator and row.isdigit() and column.isdigit():
            return True
        start = data.find(CURSOR_REPORT_START, start + 1)
    return False


def _exit_on_signal(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


def _install_exit_signals() -> dict[int, Any]:
    """Route `EXIT_SIGNALS` through SystemExit; the handlers they replace."""
    previous: dict[int, Any] = {}
    for name in EXIT_SIGNALS:
        signum = getattr(signal, name, None)
        if signum is None:
            continue
        try:
            previous[signum] = signal.signal(signum, _exit_on_signal)
        except ValueError:
            break  # handlers can only be installed from the main thread
    return previous


def _restore_signals(previous: Mapping[int, Any]) -> None:
    for signum, handler in previous.items():
        signal.signal(signum, handler if handler is not None else signal.SIG_DFL)


def _say(stream: TextIO, text: str) -> None:
    """One line to the shell, after the terminal is restored; gateway text in it is cleaned of escapes and controls."""
    stream.write(clean_text(text) + "\n")
    stream.flush()


class _Told:
    """`main`'s stderr, keeping what it said there: a fallback hands that to `omh` (`request_fallback`).

    Hermes' own TUI, which `omh` opens next, clears the screen those lines
    were on, so `omh` says them again once it closes.
    """

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self.lines: list[str] = []

    def write(self, text: str) -> int:
        self.lines.append(text)
        return self.stream.write(text)

    def flush(self) -> None:
        self.stream.flush()

    def said(self) -> str:
        return "".join(self.lines)


class _LaunchWait:
    """What a launch says on the shell's terminal while it waits for the Hermes gateway, before the TUI draws.

    Called as the `cancel` of the gateway start and of the session call, which ask it every `CANCEL_POLL_SECONDS`;
    it never cancels. Quiet for `LAUNCH_WAIT_QUIET_SECONDS`, so a normal launch says nothing; then one line, the
    phase and the seconds waited, rewritten in place on a terminal (written once per phase anywhere else).
    It writes to the stream itself, not through `_Told`: a fallback says again why the TUI did not start, never
    the countdown. `done` erases the line before anything else is said or drawn.

    `read_impact` reads the record of the gateway the launch waits for (`gateway_restart.read_impact`): a gateway
    draining for a restart is waited through (`restarting`), with the bound grown once to the drain's cap and the
    line saying what it lets finish. `gave_up` is set once the bound ran out on a gateway that was there but not
    answering: the launch then exits rather than falling back.
    """

    def __init__(
        self, stream: TextIO, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
        read_impact: Callable[[], RestartImpact] | None = None,
    ) -> None:
        self.stream = stream
        self.clock = clock
        self.sleep = sleep
        self.read_impact = read_impact
        self.started = clock()
        self.bound = LAUNCH_WAIT_SECONDS
        self.drain_cap: float | None = None  # the drain's cap once a draining gateway was seen; grown into `bound` once
        self.gave_up = False
        self.phase = LAUNCH_CONNECTING
        self.shown = ""  # the line on the terminal now; "" when none is
        self.said: list[str] = []  # each phase's first line, in order
        self.broken = False  # a write failed: nothing more is shown

    def waited(self) -> float:
        return self.clock() - self.started

    def left(self) -> float:
        return max(self.bound - self.waited(), 0.0)

    def can_retry(self) -> bool:
        return self.left() >= LAUNCH_MIN_TRY_SECONDS

    def restarting(self, refused: bool = False) -> bool:
        """Whether the gateway drains for a restart: its record says so (a live process with a restart asked), or
        `refused` says Hermes just refused the session as `runtime_draining`. Then the phase names the work it lets
        finish and the bound grows, once, to that drain's cap (`restart_after_turn_timeout`, Hermes' default without
        a readable record) plus the launch's own wait for the restart after it. With no live record to read, a drain
        once seen is still the phase; a record that says otherwise (the gateway stopped, or starting again) ends it."""
        impact = self.read_impact() if self.read_impact is not None else RestartImpact(None, None)
        gateway = impact.gateway
        draining = refused or (gateway is not None and gateway.live and gateway.restart_requested) or (
            gateway is None and self.drain_cap is not None)
        if not draining:
            return False
        if self.drain_cap is None:
            self.drain_cap = impact.wait_seconds
            self.bound = max(self.bound, self.waited() + self.drain_cap + LAUNCH_WAIT_SECONDS)
        count = gateway.active_agents if gateway is not None else 0
        work = LAUNCH_DRAINING_WORK[min(count, 2)].format(count=count)
        self.phase = LAUNCH_DRAINING.format(work=work, cap=duration_text(self.drain_cap), seconds="{seconds}")
        return True

    def _tty_columns(self) -> int | None:
        try:
            return os.get_terminal_size(self.stream.fileno()).columns
        except (OSError, ValueError, AttributeError):
            return None

    def __call__(self) -> bool:
        waited = self.waited()
        if waited < LAUNCH_WAIT_QUIET_SECONDS or self.broken:
            return False
        seconds = int(waited)
        line = self.phase.format(seconds=seconds)
        tty = _is_tty(self.stream)
        cols = self._tty_columns() if tty else None
        display = line
        if cols is not None and cell_width(line) >= cols:
            # Keep the live counter visible even when the description is clipped.
            prefix = f"{seconds}s · "
            width = max(cols - 1, 0)
            detail = self.phase.removeprefix("omh: ").split(" ({seconds}s)", 1)[0]
            display = truncate(prefix, width) + truncate(detail, max(width - cell_width(prefix), 0))
        if not self.said or self.said[-1] != self.phase:
            self.said.append(self.phase)
        elif not tty or display == self.shown:
            return False
        self._write(f"\r\x1b[2K{display}" if tty else line + "\n")
        self.shown = display if tty and not self.broken else ""
        return False

    def _write(self, text: str) -> None:
        """Best effort: a stream that fails once (closed, or its terminal gone) is not written to again."""
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):
            self.broken = True

    def pause(self, seconds: float = LAUNCH_RETRY_SECONDS) -> None:
        """The wait before trying again, saying that the gateway is restarting; a gateway draining for its restart
        is said as such (`restarting`), and paced at `LAUNCH_DRAIN_RETRY_SECONDS`."""
        if self.restarting():
            seconds = max(seconds, LAUNCH_DRAIN_RETRY_SECONDS)
        else:
            self.phase = LAUNCH_RESTARTING
        until = self.clock() + seconds
        while (remaining := until - self.clock()) > 0:
            self()
            self.sleep(min(remaining, CANCEL_POLL_SECONDS))
        self()

    def done(self) -> None:
        if self.shown and not self.broken:
            self._write("\r\x1b[2K")
        self.shown = ""


def _is_tty(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):  # no isatty, or a closed stream
        return False


def _start_gateway(
    client: GatewayClient, stderr: TextIO, wait: _LaunchWait | None = None, retry: bool = False
) -> Event | GatewayUnavailable | None:
    """The gateway's ready event; the error when it is not answering yet, `retry` is asked for and `wait` leaves
    time to try again; None after saying why it did not start."""
    try:
        if wait is None:
            return client.start()
        return client.start(ready_timeout=max(wait.left(), CANCEL_POLL_SECONDS), cancel=wait)
    except GatewayUnavailable as error:
        if wait is not None and retry and error.not_ready and wait.can_retry():
            return error
        if wait is not None:
            wait.done()
            if error.not_ready or not wait.left():
                wait.gave_up = True  # there, not answering: Hermes' own TUI would meet the same, so no fallback
                _say(stderr, LAUNCH_GAVE_UP.format(seconds=math.ceil(wait.waited())))
        _say(stderr, f"omh: the Hermes gateway did not start: {error}")
        for line in error.stderr_tail[-STARTUP_TAIL_LINES:]:
            _say(stderr, f"  {clean_text(line)}")  # the gateway's own text: no escape reaches the shell
    except GatewayCallError as error:
        if wait is not None:
            wait.done()
        _say(stderr, f"omh: the Hermes gateway refused the OMH TUI: {error}")
    return None


def _open_session(
    client: GatewayClient,
    stderr: _Told,
    wait: _LaunchWait,
    respawn: Callable[[], GatewayClient] | None,
) -> tuple[GatewayClient, Event] | GatewayClient:
    """The client whose gateway sent `gateway.ready`, with that event; the last client tried, alone, after saying why
    none did. A gateway that is not answering yet is closed and a new one spawned (`respawn`) while `wait` allows."""
    while True:
        ready = _start_gateway(client, stderr, wait, retry=respawn is not None)
        if not isinstance(ready, GatewayUnavailable):
            return client if ready is None else (client, ready)
        assert respawn is not None  # `_start_gateway` returns the error only when asked to retry
        wait.pause()
        try:
            client = respawn()
        except GatewayUnavailable as error:
            wait.done()
            _say(stderr, f"omh: the Hermes gateway did not start: {error}")
            return client


def _run(
    client: GatewayClient,
    environ: Mapping[str, str],
    stderr: _Told,
    open_terminal: Callable[[], TerminalLike],
    make_poller: Callable[[str | None, str | None], PollerLike],
    make_client: Callable[..., GatewayClient] | None = None,
    make_git: Callable[[str], GitWatcher] = GitWatcher,
    fetch_latest: Callable[[], str] = fetch_latest,
    contain_faults: bool = True,
    built: list[App] | None = None,
) -> int:
    """Start the gateway, open the session, then run the loop on the raw terminal; the exit code.

    `make_client` spawns a gateway again after a crash (`App._respawn_gateway`), and, before the TUI draws, in
    place of one that was not answering yet (`_LaunchWait`). A session the person closed exits `CLOSED_EXIT`
    rather than 0 when `omh` launched the TUI (`SESSION_FILE_ENV` set): `omh` prints the exit card, Hermes'
    launcher prints nothing, and the shell still sees 0. The `App` built here is appended to `built`, so `main` can
    record how its session ended however `_run` leaves.
    """
    first = client
    # Past `_Told`: the countdown is not re-said. The record read is the gateway's that serves the launcher's home.
    wait = _LaunchWait(getattr(stderr, "stream", stderr), read_impact=lambda: read_impact(environ, ""))
    spawned: list[GatewayClient] = []  # the clients spawned here in place of one that was not answering

    def spawn_again() -> GatewayClient:
        assert make_client is not None
        spawned.append(make_client(gateway_spawn(environ)))
        return spawned[-1]

    respawn = spawn_again if make_client is not None else None
    app: App | None = None
    session_retries = 0
    try:
        while True:
            opened = _open_session(client, stderr, wait, respawn)
            if not isinstance(opened, tuple):
                client = opened
                return 1 if wait.gave_up else request_fallback(environ, stderr.said())
            client, ready = opened
            if app is None:
                app = App(
                    open_terminal(),
                    client,
                    environ,
                    # The HUD reads the home the session runs on: its state database and the `processes.json` its
                    # background terminals land in. On the TUI's own runtime that is the TUI home, never the bots'
                    # (`BOTS_HOME_ENV`, which only the bot board reads).
                    poller=make_poller(environ.get("OMH_HOME") or None, environ.get("HERMES_HOME") or None),
                    theme=initial_theme(ready.payload, environ.get("OMH_HOME") or None),
                    make_client=make_client,
                    # The session's directory as the launcher names it; with none named, no branch (never the TUI's
                    # own cwd). TERMINAL_CWD is the attach entry's own fallback for the session directory
                    # (`gateway_attach`).
                    git=make_git(cwd) if (cwd := environ.get("HERMES_TUI_CWD") or environ.get("HERMES_CWD")
                                          or environ.get("TERMINAL_CWD")) else None,
                    watch_pulse=(
                        WatchPulsePoller(bots_home)
                        if (bots_home := watch_pulse_home(environ)) is not None
                        else None
                    ),
                    fetch_latest=fetch_latest,
                    contain_faults=contain_faults,
                )
                if built is not None:
                    built.append(app)
            app.client = client
            app._places_change_events = ready.payload.get("change_events") is True
            wait.phase = LAUNCH_OPENING
            try:
                while True:
                    try:
                        app.startup(wait=wait, timeout=max(wait.left(), CALL_ANSWER_SECONDS))
                        break
                    except GatewayCallError as error:
                        # Hermes drains for a restart: the gateway is live and admits no session until it has let
                        # its running work finish, stopped and come back. Asked again on this client while the wait
                        # allows; the stop then ends this client as not ready, and the respawn below reattaches.
                        if error.reason != RUNTIME_DRAINING or not wait.restarting(refused=True) or not wait.can_retry():
                            raise
                        wait.pause(LAUNCH_DRAIN_RETRY_SECONDS)
                break
            except GatewayUnavailable as error:
                failure: GatewayUnavailable = error
            except (GatewayCallError, GatewayTimeout) as error:
                wait.done()
                if isinstance(error, GatewayCallError) and error.reason == RUNTIME_DRAINING:
                    _say(stderr, LAUNCH_DRAIN_GAVE_UP.format(seconds=math.ceil(wait.waited())))
                    return 1
                resume = environ.get("HERMES_TUI_RESUME", "")
                if resume and isinstance(error, GatewayCallError) and not error.drift:
                    # Hermes refused this session as itself (not_found, permission_denied, ...): its own TUI, the
                    # fallback, would print the code and open a new session in its place without a word (#143907).
                    refusal = {"code": error.code, "message": error.message}
                    sentence = LAUNCH_RESUME_SENTENCES.get(refusal_reason(refusal)) or refusal_sentence(refusal)
                    _say(stderr, RESUME_REFUSED_AT_LAUNCH.format(
                        session=resume, code=error.code, message=error.message.strip() or "refused",
                        sentence=f" {sentence}" if sentence else "",
                    ))
                    return 1
                _say(stderr, f"omh: the OMH TUI could not open a Hermes session: {error}")
                if isinstance(error, GatewayTimeout):  # there, not answering: Hermes' own TUI would wait the same
                    _say(stderr, LAUNCH_GAVE_UP.format(seconds=math.ceil(wait.waited())))
                    return 1
                return request_fallback(environ, stderr.said())
            # The gateway went away as not ready while the session opened (a restart's going-away close): another
            # try, at most `SESSION_RETRY_LIMIT`; past that, or past the wait, the launch gives up as on a gateway
            # that never answered. Any other exit (a crash answering the call) falls back at once.
            if respawn is not None and failure.not_ready and wait.can_retry() and session_retries < SESSION_RETRY_LIMIT:
                session_retries += 1
                client.close(grace=CLOSE_GRACE_SECONDS, terminate_grace=CLOSE_GRACE_SECONDS)
                wait.pause()
                wait.phase = LAUNCH_CONNECTING
                try:
                    client = respawn()
                    continue
                except GatewayUnavailable as error:
                    failure = error
            wait.done()
            _say(stderr, f"omh: the OMH TUI could not open a Hermes session: {failure}")
            if failure.not_ready:
                _say(stderr, LAUNCH_GAVE_UP.format(seconds=math.ceil(wait.waited())))
                return 1
            return request_fallback(environ, stderr.said())
        wait.done()
        terminal = app.terminal
        with terminal:
            background, typed, row = terminal.query_background()
            app.adopt_background(background, environ)
            app.announce_graphics(graphics_marker(environ))
            # Started: the shell's rows and the launcher's warnings are pushed off the screen and erased with the scrollback.
            app.clear_launch_screen(row)
            code = app.run(typed)
    finally:
        wait.done()  # however the launch ends (Ctrl+C, a signal, an error), the waiting line does not stay on the shell
        # The gateways spawned here or after a crash; the caller reaps the first one. A closed one returns at once.
        for spawned_client in dict.fromkeys([*spawned, *([app.client] if app is not None else [])]):
            if spawned_client is not first:
                spawned_client.close(grace=CLOSE_GRACE_SECONDS, terminate_grace=TERMINATE_GRACE_SECONDS)
    if app.farewell:
        _say(stderr, app.farewell)
    return CLOSED_EXIT if code == 0 and environ.get(SESSION_FILE_ENV) and not environ.get(WORKTREE_LAUNCH_ENV) else code


def main(
    environ: Mapping[str, str],
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    open_terminal: Callable[[], TerminalLike] | None = None,
    make_client: Callable[..., GatewayClient] = GatewayClient,
    make_poller: Callable[[str | None, str | None], PollerLike] = HudPoller,
    fetch_latest: Callable[[], str] = fetch_latest,
    contain_faults: bool = True,
) -> int:
    """Start the OMH TUI and return its exit code (`FALLBACK_EXIT` when it could not start). `fetch_latest` is what
    asks npm for the latest release (`update_notice`). `contain_faults` is `App`'s; a test that drives the launch
    passes False, so a render bug there raises."""
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    stderr = _Told(sys.stderr if stderr is None else stderr)
    if not terminal_supported(stdin, stdout, environ):
        _say(stderr, "omh: this terminal cannot run the OMH TUI; opening Hermes' own terminal instead.")
        return request_fallback(environ, stderr.said())
    if attach_refused(environ):
        _say(stderr, attach_message(environ))
        return 1
    marker = graphics_marker(environ)
    _unlink_graphics_marker(marker)  # an earlier process with this pid
    try:
        client = make_client(gateway_spawn(environ))
    except GatewayUnavailable as error:
        _say(stderr, f"omh: the Hermes gateway did not start: {error}")
        return request_fallback(environ, stderr.said())
    previous_handlers = _install_exit_signals()
    built: list[App] = []
    code: int | None = None  # None past the end of `try`: an exit signal or an uncaught error ended the TUI
    signalled = False
    try:
        # The terminal picks its key reports from the environment the TUI was given (TERM_PROGRAM and kin).
        code = _run(
            client, environ, stderr, open_terminal or (lambda: Terminal(environ=environ)), make_poller, make_client,
            fetch_latest=fetch_latest, contain_faults=contain_faults, built=built,
        )
        return code
    except KeyboardInterrupt:
        # Ctrl+C is a signal, not a key, until the terminal goes raw: while the gateway starts
        # and the session opens. The child is reaped below either way.
        _say(stderr, "omh: the OMH TUI was interrupted.")
        code = INTERRUPTED_EXIT
        return code
    except SystemExit:
        signalled = True  # `EXIT_SIGNALS`: a hang-up, SIGTERM or SIGBREAK (`_exit_on_signal`)
        raise
    finally:
        # The screen has settled and the terminal is the shell's again; only now wait on the child.
        try:
            client.close(grace=CLOSE_GRACE_SECONDS, terminate_grace=TERMINATE_GRACE_SECONDS)
        finally:
            _restore_signals(previous_handlers)
            _unlink_graphics_marker(marker)
            if built and hasattr(built[-1], "clear_graphics"):
                built[-1].clear_graphics()
            _record_session_end(environ, built, code, signalled)


def _record_session_end(environ: Mapping[str, str], built: Sequence[App], code: int | None, signalled: bool) -> None:
    """How the open session ended, in the OMH home's session record: `dropped` after an exit signal, a crash or a
    lost gateway (`DROPPING_END_REASONS`), so a reopen may run it again, else `closed`
    (`live_sessions.end_state_for_exit`). Best effort, bounded wait."""
    home = environ.get("OMH_HOME") or ""
    if home and built and built[-1].stored_id:
        app = built[-1]
        state = SESSION_DROPPED if app.end_reason in DROPPING_END_REASONS else end_state_for_exit(code, signalled)
        record_end(Path(home), app.stored_id, state)

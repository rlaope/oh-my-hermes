"""The OMH TUI's subagent views over `subagents.Roster`: the agent view, the agent list, one agent's log, mixed into `App`.

Subagents: every `subagent.*` event of the live session is folded into one
`subagents.Roster`, which a new session empties and a new turn empties of
all but the open dag run's lanes. The agent view
stands under the info line, always expanded, while there are agents (the
owner's call of 2026-10-21, after Claude Code's agent list): `● main` and one
row per agent, or the dag run's folding tree (`dag_tree`) while the
conversation's delegation graph is a DAG run, or, with no roster, the HUD's
agents block (`panels`). The
info line counts them (`3 agents · ↓ agents`). Down on an empty composer gives
the keys to the view's rows, which become a list the person picks from as
from a picker: the composer's rows are drawn blank while it is open (so
nothing moves), and the info line says its keys. Every key goes to the list
then; a key it does not bind does nothing. Enter or a click shows that
agent's session on the main screen (`subagent_session`, `_open_agent`): what
the person sends there goes to it, Esc or the list's `main` row goes back, and
where Hermes refuses the read the agent's log opens in the pager instead. In a
dag run Down gives the keys to the tree
instead (`_tree_key`): its rows fold and unfold, and Enter, `x` and `s` act
on the highlighted node's child as the list's keys do. The tree's top row is
the run's own: `x` there (once a second `x` confirms) pauses the whole run and
`r` resumes it (`_run_key_action`). A pause is the person's and is recorded
before anything is interrupted (`plugin_bundle/omh/dag_pause.py`, the one
write this module makes outside Hermes' gateway): the run's record names the
children to stop, the TUI asks Hermes to interrupt exactly those with
`subagent.interrupt`, and the parent's turn is stopped as Esc stops it. The log is
read-only: `subagent.tail` is asked for the open agent while it runs, at most
every `TAIL_POLL_SECONDS`, and no more once `TAIL_MISSES_BEFORE_STOP` answers
in a row had no tail, until that agent sends a frame; nothing is sent to a
subagent but what the person types (`x`, `s`, a line in its session view). On the main screen the OMH TUI takes the mouse wherever the row a
report lands on is certain (the owner's decision of 2026-11-11, back from the
one of 2026-11-06): a drag selects and copies without the rail, and the wheel
up hands the mouse to the terminal until the next key (`App._screen_mouse`). With `OMH_TUI_MOUSE=0`
reports are on only while the agent list (or the dag tree) has the keys, and
the wheel and a drag are the terminal's. A pager, an agent's log among them,
takes them for its own wheel and drag (`pager`). A plain left click on a list
row opens that agent's log, or on the list's main row leaves the list; on a
tree row it takes the highlight, and on a node's row opens its child's log;
any other report goes to the main screen's selection where it takes the
mouse, and does nothing where it does not. Reports the terminal sent before it acted on an off
arrive after it, so `_set_mouse` notes when reporting went off and the
decoder is told: a report that starts arriving while reporting is on, or
within `keys.MOUSE_REPORT_SECONDS` after the off, types nothing if it
arrives whole within 0.8 s of its first byte, split across reads or not.
When the pause right after its first byte outlasts
`keys.REPORTING_ESCAPE_SECONDS`, that ESC is Esc, and the rest is dropped
only if it arrives within `keys.MOUSE_REPORT_SECONDS` after that. One that
starts later and is split right after its `ESC` or `ESC[` is read as keys
(`keys`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from . import gateway_contract as contract
from .background import tool_call
from .keys import BUTTON_LEFT, CHAR, DOWN, ENTER, ESCAPE, LEFT, RIGHT, UP, Key, Mouse, Paste, list_nav_step
from .layout import Budget, agent_view_cap, is_tiny, max_height, under_composer
from ..plugin_bundle.omh.hud_text import compact_count, elapsed_text
from .dag_tree import RUN_KEY, TreeState, bound_node, run_key, tree_lines
from .panels import (
    RUNNING_NODE_STATES, agent_view_count, agent_view_keep, dag_run_summary, graph_is_dag, panel_lines,
)
from .composer import Composer
from .prompts import CHOICE_MARK
from .style import Line, Span, Style
from . import subagent_session as view_state
from .subagent_session import (
    CONTINUE_REFUSED, DEST_MAIN, DEST_STEER, DEST_VIEW, FROM_MAIN, READ_GAVE_UP, REFUSED_FOR_STEER, REFUSED_WHILE_VIEWING,
    TELL_CHILD_LEFT, VIEW_TEXT_KEPT, VIEW_REFUSED_ARMED, VIEW_TEXT_DROPPED, SEND_CONTINUE, SEND_STEER, SEND_UNSUPPORTED, STILL_RUNNING,
    UNSUPPORTED_LINE, WIRE_POLL, WIRE_WATCH, SubagentView, mark_rows,
)
from .subagents import (
    COMPLETED, ENDED, FINISHED_STATUSES, INTERRUPTED, MAIN_ID, OPEN_MARK, RUNNING, TOKENS_MARK, Agent, Hit, short_title,
)
from .width import cell_width
from .transcript import (
    AGENT_CANCELLED, AGENT_FAILED, AGENT_FINISHED, AGENT_INTERRUPTED, NOTICE_WARN, STEER_QUEUED, STEER_REFUSED,
    AgentDoneBlock, NoticeBlock, SteerBlock, Transcript, as_text,
)
from .turn_ends import TURN_STOPPED

if TYPE_CHECKING:
    from .kanban_view import KanbanView
    from .theme import Theme

# The prompt `r` sends once the run's record is resumed: the word the TUI already sends to go on with a run
# (`App.AUTO_CONTINUE_TEXT`), as the person would type it.
RESUME_PROMPT = "continue"

# The list Down opens (the agent view's rows, `layout.agent_view_cap` of them; a longer roster scrolls), and one
# agent's log in the pager.
CHIP_SEPARATOR = " · "  # between the agent count and what Down opens, on the info line
# Its keys, on the info line while it is open, longest first: each keeps the two action keys and the way back.
AGENT_LIST_HINT = "↑↓ select · ⏎ view · x stop · s steer · esc back"
AGENT_LIST_HINTS = (
    AGENT_LIST_HINT, "⏎ view · x stop · s steer · esc back", "⏎ view · x stop · esc back", "x stop · esc back",
)
# The dag tree's keys, the same way: each keeps the fold keys, the two action keys and the way back while it fits.
TREE_HINT = "↑↓ select · ←/→ or space fold · ⏎ view · x interrupt · s steer · esc back"
TREE_HINTS = (
    TREE_HINT, "←/→ fold · ⏎ view · x interrupt · s steer · esc back", "←/→ fold · x interrupt · s steer · esc back",
    "←/→ fold · esc back",
)
TREE_EVIDENCE_HINT = "↑↓ select · ←/→ or space fold · ⏎/e evidence · esc back"
TREE_EVIDENCE_HINTS = (
    TREE_EVIDENCE_HINT,
    "←/→ fold · ⏎/e evidence · esc back",
    "⏎/e evidence · esc back",
)
_SETTLED_TREE_STATES = frozenset({"done", "failed", "interrupted", "unknown"})
# The run's own row (the tree's top one, `dag_tree.RUN_KEY`): its keys, longest first, while the run goes on and
# while the person holds it.
RUN_HINT = "↑↓ select · x pause run · r resume · esc back"
RUN_HINTS = (RUN_HINT, "x pause run · r resume · esc back", "x pause run · esc back")
RUN_PAUSED_HINT = "↑↓ select · r resume run · x interrupt its children again · esc back"
RUN_PAUSED_HINTS = (RUN_PAUSED_HINT, "r resume run · x interrupt again · esc back", "r resume run · esc back")
# What the info line says once `x` asked on the run's row, longest first.
PAUSE_CONFIRMS = (
    "x again pauses run {name}: interrupts its children and stops this turn · any other key cancels",
    "x again pauses run {name} · any other key cancels", "x again pauses run {name}", "x again pauses",
)
PAUSE_AGAIN_CONFIRMS = (
    "x again interrupts the children run {name} still has · any other key cancels",
    "x again interrupts run {name}'s children", "x again interrupts",
)
# The info line's chip while the person holds the run and the tree does not have the keys, longest first.
PAUSED_CHIPS = ("run paused · ↓ then r resumes", "run paused · ↓ r", "run paused")
# The fewest rows a tree takes the keys in: its highlight between a count above and one below. Under it Down opens the
# agent list in the view's rows, as it did before the tree.
MIN_TREE_ROWS = 3
# The most rows a dag run's tree takes under the composer, and never more than a third of the screen
# (`layout.agent_view_cap`). The owner, 2026-11-04: 17 rows was too big and 8 too little and too cramped; 16 holds a
# small run whole with its blank rows (the 6-node run in 14 at 150x42), and on a taller screen the tree stops growing
# there, `/dag` drawing the whole graph.
TREE_ROWS = 16
# What the info line says once `x` asked, longest first.
INTERRUPT_CONFIRM = "x again interrupts {name} · any other key cancels"
INTERRUPT_CONFIRMS = (INTERRUPT_CONFIRM, "x again interrupts {name}", "x again interrupts")
LEAVE_KEYS = frozenset({"q"})  # with Esc, Left and Ctrl+C, the plain keys that leave the list
# What the info line says while `s` has picked an agent, longest first: a narrow line takes the first that fits.
STEER_SAY = (
    "↪ steering {name}: enter sends it to that agent · esc cancels",
    "↪ steering {name} · enter sends · esc cancels",
    "↪ steering {name} · esc cancels",
    "↪ steer · esc cancels",
)
AGENT_FINISHED_NOTICE = "{name} has finished; there is nothing to {action}."
# How a finished agent's briefing names its end, by its status; every failure status is a failure.
AGENT_OUTCOMES = {COMPLETED: AGENT_FINISHED, INTERRUPTED: AGENT_INTERRUPTED, ENDED: AGENT_CANCELLED}
# An agent steer that settled after its session was left, as the main steer's notices say it, naming the agent and
# the session it was for.
AGENT_STEER_LEFT_NOTICE = (
    "Hermes answered the steer for {name} after you left session {session}. "
    "Its text is back in the composer and was not sent to this one."
)
AGENT_STEER_LEFT_UNANSWERED_NOTICE = (
    "Hermes did not answer the steer for {name} in {seconds:g} s, and you had left session {session}. "
    "Its text is back in the composer and was not sent to this one."
)
AGENT_INTERRUPTED_NOTICE = "Interrupted {name}."
# The same for a dag node's child whose stop the run recorded as the person's (`dag_pause.stop_node`).
AGENT_NODE_STOPPED_NOTICE = "Interrupted {name}. Once it has stopped, r on the run row runs its node again."
AGENT_STOP_UNRECORDED_NOTICE = (
    "The run could not record that you stopped {name} ({reason}), so it will read its stop as a failure."
)
# A pause, said once every interrupt it asked for was answered (or at once with none to ask). `{asked}` says what
# Hermes answered, never that a child has stopped: taking the request is all an answer says.
RUN_PAUSED_NOTICE = (
    "Paused dag run {name}: {asked}. Nothing more of it is handed out; r on the run row resumes it, and the "
    "stopped nodes then run again."
)
RUN_PAUSED_KEPT = " A child Hermes did not interrupt keeps running; x on the run row asks again."
RUN_NO_CHILD = "no child of it was running"
RUN_NOT_PAUSED_NOTICE = "Run {name} was not paused: {say} Nothing was interrupted."
RUN_RESUMED_NOTICE = "Resumed dag run {name}: {redo}.{stopping}"
RUN_NOT_RESUMED_NOTICE = "Run {name} was not resumed: {say}"
RUN_STILL_STOPPING = " {count} {children} not reported {its} stop yet; press r again once the tree shows {them} stopped."
# After Esc stopped the parent's turn while children of an open run still run.
CHILDREN_RUNNING_NOTICE = (
    "{count} {children} of dag run {name} {keep} running. To pause them all: ↓ into the tree, ↑ to its top row "
    "(the run row), x twice. A prompt you send goes on with the run."
)
# What the control answers with when there is no home or stored session to record under.
NO_STORE_SAY = "There is no OMH home or stored session to record it under."
# A pause with no live session: its children could not be asked to stop, so it is not recorded either.
NO_SESSION_SAY = "There is no live Hermes session to interrupt its children through."
# Why an interrupt a pause asked for was never answered: the gateway that held it is gone.
INTERRUPT_LOST = "Hermes went away before it answered"
AGENT_ALREADY_DONE_NOTICE = "{name} had already finished."
AGENT_INTERRUPT_REFUSED_NOTICE = "Hermes did not interrupt {name}: {reason}."
# A refused agent steer's row says what became of its text (`transcript.SteerBlock`'s outcome), with Hermes' reason
# when it gave one. Hermes refuses one for an agent that has finished or has no tool call left to take it at.
AGENT_STEER_REFUSED = "back in the composer — Hermes did not take the steer"
AGENT_STEER_REFUSED_BECAUSE = AGENT_STEER_REFUSED + " ({reason})"
AGENT_LOG_KEYS = "←/→ agents"
TAIL_POLL_SECONDS = 2.0
# What a subagent view's open answer needs from 4009 on a continue: Hermes refuses a turn on a running session so.
SESSION_BUSY = 4009
# Hermes answers `available: false` while an agent's log is not there yet, as it starts. Five answers in a row
# like that (ten seconds at the pace above) stop the calls for that agent, so one whose `subagent.complete`
# never comes is not asked forever; a new frame for it asks again.
TAIL_MISSES_BEFORE_STOP = 5
# A call with no answer this long no longer holds the next one back; its answer, if it still comes, is dropped.
TAIL_ANSWER_SECONDS = 10.0


def _changed_at(graph: Mapping[str, Any]) -> float:
    """When `graph` last moved (`delegation_graph`'s `changed_at`: its last start, stop or run-record write); 0 when
    the graph does not say."""
    changed = graph.get("changed_at")
    return float(changed) if isinstance(changed, int | float) and not isinstance(changed, bool) else 0.0


def _nearest_shown(state: TreeState, key: str, before: TreeState | None = None) -> str:
    """The row nearest above `key` that `state` still shows (its node, layer or `more` row), else the tree's first;
    `before`, the tree as last drawn, knows where a node that left the graph since stood."""
    parents = {**(before.parent if before is not None else {}), **state.parent}
    while key and key not in state.order:
        key = parents.get(key, "")
    return key or state.first


def _no_store() -> dict[str, Any]:
    return {"status": "refused", "reason": "no_store", "say": NO_STORE_SAY}


def pause_dag_run(omh_home: str | None, hermes_home: str | None, session: str, run: str,
                  also: Mapping[str, Sequence[str]]) -> Mapping[str, Any]:
    """Record the person's pause of `run` (`dag_pause.pause_run`); refused with no home or session to record under,
    so nothing is ever read or written in a home this TUI was not started on."""
    from ..plugin_bundle.omh.dag_pause import pause_run

    if not omh_home or not hermes_home or not session:
        return _no_store()
    return pause_run(omh_home, hermes_home, session, run, also=also)


def stop_dag_node(omh_home: str | None, hermes_home: str | None, session: str, run: str, node: str,
                  subagent_id: str) -> Mapping[str, Any]:
    """Record that the person asked to stop one node's child (`dag_pause.stop_node`)."""
    from ..plugin_bundle.omh.dag_pause import stop_node

    if not omh_home or not hermes_home or not session:
        return _no_store()
    return stop_node(omh_home, hermes_home, session, run, node, subagent_id)


def resume_dag_run(omh_home: str | None, hermes_home: str | None, session: str, run: str) -> Mapping[str, Any]:
    """Record the person's resume of `run` (`dag_pause.resume_run`)."""
    from ..plugin_bundle.omh.dag_pause import resume_run

    if not omh_home or not hermes_home or not session:
        return _no_store()
    return resume_run(omh_home, hermes_home, session, run)


def graph_run(graph: Mapping[str, Any]) -> str:
    """The one dag-ulw run `graph` draws, by its id; "" when it draws none, or more than one."""
    key = run_key(graph)
    return key[2:] if key.startswith("d:") and " " not in key and ":" not in key[2:] else ""


def _plural(count: int, one: str, many: str) -> str:
    return one if count == 1 else many


def _non_kanban_agent_count(payload: Any) -> int:
    """`agent_view_count(payload)` excluding Kanban board rows, which have their own Needs You chip."""
    total = agent_view_count(payload)
    if total <= 0 or not isinstance(payload, Mapping) or not payload.get("active"):
        return total
    subagents = payload.get("subagents")
    rows = subagents.get("rows") if isinstance(subagents, Mapping) else None
    visible_kanban = (
        sum(1 for row in rows if isinstance(row, Mapping) and row.get("lane_backend") == "kanban")
        if isinstance(rows, Sequence) and not isinstance(rows, (str, bytes))
        else 0
    )
    kanban_meta = payload.get("kanban")
    meta_total = (
        kanban_meta.get("rows_total")
        if isinstance(kanban_meta, Mapping)
        and isinstance(kanban_meta.get("rows_total"), int)
        and not isinstance(kanban_meta.get("rows_total"), bool)
        else 0
    )
    return max(0, total - max(visible_kanban, meta_total))


class AgentViewMixin:
    """`App`'s subagent view, list and log.

    The state it reads and writes is set in `App.__init__`, `mode` is
    `ModesMixin`'s, and the methods it calls without defining them are `App`'s.
    """

    if TYPE_CHECKING:
        theme: Theme
        kanban_focus: KanbanView | None

        def _kanban_available(self) -> bool: ...

    def _agent_view(self, cols: int, rows: int, room: int | None = None) -> list[Line]:
        """The agent view under the info line (and in `room` rows at most, when given); the open agent list in the
        same rows, noting each row's agent id in `listed`.

        While the conversation's delegation graph is a DAG run its folding
        tree (`_tree_view`) is the view, in up to `TREE_ROWS` rows (a third
        of a short screen) from the start and no more rows than the tree has
        (the owner wants the graph in sight while it runs, and the area under
        the composer small); Down gives the tree the keys. A run
        that is over leaves the view as its turn ends (`_run_gone`): its end
        print in the transcript holds its final graph. Otherwise the roster's
        rows while it holds agents, else the HUD's agents block and the tree,
        each in `layout.agent_view_cap`.
        """
        self.listed = ()
        self.kanban_rows = ()
        self.kanban_row_refs = {}
        self.kanban_room = 0
        self.tree_state = None
        self.dock_moved = self._dock_moves()
        self._settle_kanban()
        view = self.kanban_focus
        if view is not None and room == 0 and not view.writing:
            self._suspend_kanban(view)
            self.kanban_focus = view = None
        if view is not None and self._kanban_available() and not view.activity:
            cap = self._inline_kanban_cap(rows, cols, room)
            lines = view.board_lines(cols, cap, self.theme)
            self.kanban_row_refs = dict(view.rendered_ticket_rows)
            return lines
        payload = self.hud.payload if self.hud is not None else None
        valid = isinstance(payload, Mapping) and not payload.get("error")  # else the slot says the reader failed
        frame, now = self._spinner_frame(), self.clock()
        if valid and graph_is_dag(payload):
            graph = payload["delegation_graph"]
            if not self._busy() and dag_run_summary(graph):
                self._retire_finished_run(graph)
            if self._run_gone(graph):
                # The view stands for the dag run while its graph is one; once it is over that is nothing at all.
                self.tree_selected = self.list_selected = None
                return []
            cap = self._view_cap(rows, cols, min(TREE_ROWS, rows // 3), room)
            lines = self._tree_view(payload, cols, cap)
            if self.list_selected is None:
                return lines
            listed, self.listed = self.roster.list_lines(cols, self.theme, self.list_selected, frame, len(lines), now)
            return listed + [()] * (len(lines) - len(listed))
        self.tree_selected = None  # no tree is drawn to hold the keys
        if self.roster.agents:
            running = self.roster.running_count()
            aura = self._held_frame() if running and self._aura_moves("agents") else None
            cap = self._view_cap(rows, cols, 1 + running + int(len(self.roster.agents) > running), room)
            viewing = self.viewing.subagent_id if self.viewing is not None else None
            if self.list_selected is not None:
                lines, self.listed = self.roster.list_lines(
                    cols, self.theme, self.list_selected, frame, cap, now, aura=aura, motion=self.dock_moved,
                )
                return lines if viewing is None else mark_rows(lines, self.listed, viewing, self.list_selected, self.theme)
            if viewing is not None and viewing in self.roster.agents:
                # The list's rows stay in sight, the viewed one pointed at and kept on screen (`mark_rows`).
                lines, shown = self.roster.list_lines(cols, self.theme, viewing, frame, cap, now, aura=aura,
                                                      motion=self.dock_moved)
                return mark_rows(lines, shown, viewing, None, self.theme)
            return self.roster.view_lines(cols, self.theme, frame, cap, now, aura=aura, motion=self.dock_moved)
        if not isinstance(payload, Mapping) or payload.get("error"):
            if view is not None and view.activity and self._kanban_available():
                if view.has_controls:
                    cap = self._inline_kanban_cap(rows, cols, room)
                    return view.board_lines(cols, cap, self.theme)
                view.stop_live_follow()
                self.kanban_focus = None
            return []
        cap = self._view_cap(rows, cols, agent_view_keep(payload, cols), room)
        if view is None or not self._kanban_available():
            return self._hud_view(payload, cols, cap)
        return self._kanban_activity(payload, view, cols, rows, cap, room)

    def _dock_moves(self) -> bool:
        """Whether rows of the view arrive and light up: with motion on, while the window is focused."""
        return self.motion and self.decoder.unfocused_at is None

    def _run_gone(self, graph: Mapping[str, Any]) -> bool:
        """Whether the view no longer draws `graph`'s dag run (the owner, 2026-10-26: a finished run stayed under the
        composer until the next prompt). It is over (`panels.dag_run_summary`) and no turn runs, or it was retired
        (`_retire_finished_run`) and has not moved since: a payload older than the end print that retired it still
        shows a lane running, and a later turn reads the same run over. A run whose every lane settled mid-turn
        keeps its tree (each layer shut) until the turn ends, and its end print with it. A run an
        extend or a repair moved on after its end (a newer `changed_at`, still open) is drawn again."""
        if not self._busy() and dag_run_summary(graph):
            return True
        if self.retired_run is None:
            return False
        key, changed = self.retired_run
        return run_key(graph) == key and (bool(dag_run_summary(graph)) or _changed_at(graph) <= changed)

    def _retire_finished_run(self, graph: Mapping[str, Any]) -> None:
        """Stop drawing `graph`'s dag run, which is over: as the turn ends with it over (`_agent_view`), or as its
        end print reads it over afresh (`App._dag_ends_due`) while the panel's payload may be older. Its children
        leave the roster with it, so the roster's rows do not take its place once its graph lingers out of the HUD.
        The rows its tree took go with it: on the bottom rows the region's top moves down by them (`App._render`)."""
        key, changed = run_key(graph), _changed_at(graph)
        self.retired_run = (key, changed)
        self._forget_agents(self.roster.drop_runs(frozenset(key.split())))

    def _tree_view(self, payload: Mapping[str, Any], cols: int, cap: int) -> list[Line]:
        """A dag run's folding tree (`dag_tree`) in `cap` rows, noting what its keys need in `tree_state`."""
        graph = payload["delegation_graph"]
        keys_free = (
            self.slot is None and self.picker is None and self.rewind_picker is None and self.model_picker is None
            and self.search is None
        )
        if cap < MIN_TREE_ROWS or not keys_free:
            self.tree_selected = None  # a question, a picker or the search has the keys now, or no room for a highlight
        if cap <= 0:
            return []
        frame, now = self._spinner_frame(), self.clock()
        self.tree_size = (cols, cap)
        folds = self._tree_folds(graph)

        processes = {process.proc_id: (tool_call(process), process.started_at) for process in self.bg_running}
        # The spinner and the waiting dots are the tree's motion: held while the window is unfocused, as the
        # ambience is (`_ambient_clock`, #2542). The times on its rows are content and count on at `wall`.
        frame, beat, wall = self._held_frame(), int(self._ambient_clock()) if self.motion else None, self.wall_clock()

        def draw() -> tuple[list[Line], TreeState]:
            return tree_lines(graph, self.roster, cols, cap, self.theme, frame, folds, self.tree_selected,
                              self.color_depth, now, self._aura_phase(), processes, wall, self.hud.received_at, beat)

        lines, self.tree_state = draw()
        self.tree_second = int(wall)
        if self.tree_selected is not None and self.tree_selected not in self.tree_state.order:
            # A fold hid the highlighted row, or its node left the graph: the nearest row above it still shown.
            self.tree_selected = _nearest_shown(self.tree_state, self.tree_selected)
            lines, self.tree_state = draw()
        # A layer that opens types its rows in, as a batch of agents does.
        return self.tree_arrival.draw(run_key(graph), lines, self.tree_state.rows, now, self.theme.user, self.dock_moved)

    def _tree_folds(self, graph: Mapping[str, Any]) -> dict[str, bool]:
        """The person's folds for `graph`'s run: they belong to one run (a layer's key is only its label), so a new run
        starts with none."""
        run = run_key(graph)
        if run != self.tree_run:
            self.tree_folds, self.tree_run = {}, run
        return self.tree_folds

    def _tree_state_now(self) -> TreeState | None:
        """The tree the last frame drew, laid out again with the folds and the highlight as they are now: keys read
        in one batch arrive between two frames, and each must see what the one before it did."""
        payload = self.hud.payload if self.hud is not None else None
        valid = isinstance(payload, Mapping) and not payload.get("error")
        if self.tree_state is None or not valid or not graph_is_dag(payload):
            return None
        cols, cap = self.tree_size
        graph = payload["delegation_graph"]
        return tree_lines(
            graph, self.roster, cols, cap, self.theme, 0, self._tree_folds(graph), self.tree_selected, now=self.clock(),
        )[1]

    def _tree_available(self) -> bool:
        """Whether Down can give the tree the keys: the last frame drew one, and nothing else holds the keys (a
        question, a picker, the history search, the agent list)."""
        return (
            self.tree_state is not None and bool(self.tree_state.order) and self.tree_size[1] >= MIN_TREE_ROWS
            and self.slot is None and self.picker is None and self.rewind_picker is None and self.model_picker is None
            and self.search is None and self.list_selected is None
        )

    def _tree_say(self) -> tuple[tuple[str, ...], Style]:
        """What the info line says while the tree has the keys: its keys, or, once `x` asked, the confirmation."""
        agents = self.tree_state.agents if self.tree_state is not None else {}
        armed = self.roster.agents.get(self.interrupt_armed or "")
        if armed is not None and agents.get(self.tree_selected or "") == armed.subagent_id:
            return tuple(form.format(name=armed.name) for form in INTERRUPT_CONFIRMS), self.theme.warn
        graph = self._dag_graph() if self.tree_selected == RUN_KEY else None
        if graph is not None and graph_run(graph):  # the run's own keys, where they act: one run, by its id
            paused = graph.get("dag_paused") is True
            if self.pause_armed is not None and self.pause_armed == run_key(graph):
                forms = PAUSE_AGAIN_CONFIRMS if paused else PAUSE_CONFIRMS
                return tuple(form.format(name=self._run_name(graph)) for form in forms), self.theme.warn
            return (RUN_PAUSED_HINTS if paused else RUN_HINTS), self.theme.hint
        key = self.tree_selected or ""
        if key and agents.get(key) is None and self._settled_persisted_node(key) is not None and self.stored_id:
            return TREE_EVIDENCE_HINTS, self.theme.hint
        return TREE_HINTS, self.theme.hint

    def _persisted_dag_node(self, key: str) -> Mapping[str, Any] | None:
        from .dag_evidence import selected_node

        payload = self.hud.payload if self.hud is not None else None
        return selected_node(payload, key, allow_settled=True)

    def _settled_persisted_node(self, key: str) -> Mapping[str, Any] | None:
        node = self._persisted_dag_node(key)
        if node is None:
            return None
        state = node.get("state")
        if not isinstance(state, str) or state not in _SETTLED_TREE_STATES:
            return None
        return node

    def _dag_graph(self) -> Mapping[str, Any] | None:
        """The conversation's dag run as the HUD last read it, or None when its graph is not one."""
        payload = self.hud.payload if self.hud is not None else None
        if not isinstance(payload, Mapping) or payload.get("error") or not graph_is_dag(payload):
            return None
        return payload["delegation_graph"]

    def _run_name(self, graph: Mapping[str, Any]) -> str:
        return " ".join(as_text(graph.get("name")).split()) or graph_run(graph) or "dag"

    def _tree_key(self, event: Key | Paste) -> bool:
        """The dag tree's keys; True when the tree took the key, which it does with every key while it has them.

        Down on an empty composer gives the tree the keys, on its first
        running node, while one is drawn and no completion menu is open.
        Then Up and Down move over the layer, node and `N more` rows shown,
        stopping at either end. Left shuts the highlighted row, or on a shut
        one goes to its parent; Right opens it (an `N more` row gives way to
        the nodes it held, the first of them highlighted); Space flips it.
        On a node a child ran for, Enter opens that child's log (over the
        tree: leaving the log comes back to it), and `x` (once a second `x`
        confirms) and `s` interrupt and steer it as the agent list's keys
        do (`_agent_action`); on any other row they do nothing, so a key
        has one meaning wherever the highlight is. The top row is the run's
        own: `x` there asks, and a second `x` pauses the whole run, and `r`
        resumes it (`_run_key_action`); a paused run's tree opens on that
        row. Esc, `q` or Ctrl+C
        leaves, and so does an Alt chord in the legacy encoding, which is
        then read as it would have been (`_agent_list_key`); any other key
        does nothing. A fold is kept in `tree_folds` and wins over the
        default and over shutting rows to fit, for as long as the run lasts
        (`_tree_folds`). A key that finds its highlighted row gone (a
        payload hid it since the last frame) moves the highlight to the
        nearest row still shown and does nothing else.
        """
        name = event.name if isinstance(event, Key) else ""  # a paste is no key of the tree's
        if self.tree_selected is None and not (
            name == DOWN or (isinstance(event, Key) and event.char == "n" and list_nav_step(event) == 1)
        ):
            return False
        if isinstance(event, Key) and name == CHAR and event.alt and not event.protocol:
            self.tree_selected = None  # a legacy Alt chord is also Esc and a key: it leaves, as the list's does
            return False
        state = self._tree_state_now()
        if self.tree_selected is None:
            if state is None or self.composer.text or self._menu_rows() or not self._tree_available():
                return False
            # No question outlives the keys leaving the tree: an `x` asked before does not confirm one asked now.
            self.interrupt_armed = self.pause_armed = None
            graph = self._dag_graph()
            held = graph is not None and graph.get("dag_paused") is True and RUN_KEY in state.order
            self.tree_selected = RUN_KEY if held else state.first  # a paused run opens on the row `r` resumes it from
            return True
        armed, self.interrupt_armed = self.interrupt_armed, None  # any key ends a question it did not answer
        armed_run, self.pause_armed = self.pause_armed, None
        if state is None:  # no tree is drawn now (the run is over, or the graph left the HUD): the keys go back
            self.tree_selected = None
            return True
        if self.tree_selected not in state.order:
            # A payload since the last frame hid the highlighted row: the highlight moves to the nearest row still shown
            # and the key is spent on that, so no key acts on a row the person did not see highlighted.
            self.tree_selected = _nearest_shown(state, self.tree_selected, self.tree_state)
            return True
        key = self.tree_selected
        expanded = state.expanded.get(key, False)
        action = event.char if isinstance(event, Key) and name == CHAR and not event.ctrl and not event.alt else ""
        agent = state.agents.get(key)
        step = list_nav_step(event)
        if step != 0 or name in (UP, DOWN):
            delta = step if step != 0 else (-1 if name == UP else 1)
            at = state.order.index(key) + delta
            self.tree_selected = state.order[min(max(at, 0), len(state.order) - 1)]
        elif name == LEFT:
            if expanded:
                self.tree_folds[key] = False
            elif state.parent.get(key) in state.order:
                self.tree_selected = state.parent[key]
        elif name == RIGHT or action == " ":
            if key in state.foldable and (name != RIGHT or not expanded):
                self.tree_folds[key] = not expanded
                if not expanded:
                    self.tree_selected = state.reveals.get(key, key)  # an `N more` row gives way to its nodes
        elif name == ENTER:
            if agent is not None:
                self._open_agent(agent)
            elif self._settled_persisted_node(key) is not None and self.stored_id:
                self._open_dag_evidence(key)
        elif action == "e":
            if self._persisted_dag_node(key) is not None and self.stored_id:
                self._open_dag_evidence(key)
        elif key == RUN_KEY and action in ("x", "r"):
            self._run_key_action(action, armed_run)
        elif action in ("x", "s"):
            if agent is not None:
                self._agent_action(action, agent, armed)
        elif name == ESCAPE or action in LEAVE_KEYS or (
            isinstance(event, Key) and name == CHAR and event.ctrl and event.char == "c"  # Shift or Alt too
        ):
            self.tree_selected = None
        return True

    def _open_dag_nodes(self) -> frozenset[str]:
        """The node ids of the conversation's dag run while it is open (a DAG graph whose lanes have not all settled,
        and not retired, `_run_gone`): the lanes whose agents a new turn keeps (`Roster.clear`)."""
        payload = self.hud.payload if self.hud is not None else None
        if not isinstance(payload, Mapping) or payload.get("error") or not graph_is_dag(payload):
            return frozenset()
        graph = payload["delegation_graph"]
        if dag_run_summary(graph) or self._run_gone(graph):
            return frozenset()
        nodes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
        lanes = (node for node in nodes if isinstance(node, Mapping) and node.get("kind") != "root")
        return frozenset(str(node.get("id")) for node in lanes)

    def _view_cap(self, rows: int, cols: int, keep: int, room: int | None) -> int:
        """`layout.agent_view_cap` for `keep` rows, and no more than `room` when given."""
        cap = agent_view_cap(rows, cols, keep)
        return cap if room is None else min(cap, room)

    def _held_view_rows(self, wanted: int, budget: Budget, rows: int) -> int:
        """The most rows the view takes, wanting `wanted`, once a turn has ended and while the region is on the
        screen's last row, in a frame laid out as `budget` on a terminal of `rows` rows.

        While a turn runs the tail keeps its working rows (`layout.allocate`'s
        `tail_floor`), and on the bottom rows the composer stands right above
        the view: a view that took them once the turn ended pulled the
        composer up, and gave them back at the next turn. So only those rows
        are held: the view gets what the slot, the menu and the composer open
        now leave it, less the working rows, and never fewer rows than the
        turn's last frame gave it. A squeeze that was open as the turn ended
        (a draft, a menu, a question) is not held once it closes. The held
        rows stay blank above the composer, as rows the content gives up do
        (`layout`). A view that wants fewer rows gives them up at once; one
        that wants more than it did then drops the hold, so it does not snap
        back when it later wants fewer. An idle frame drawn above the bottom
        rows drops it too (`_render`). That covers a turn drawn there (the
        next frame is not on the bottom rows either) and a size change (the
        full redraw after it starts a new region, not on the bottom rows).
        Emptying the roster drops it as well (`_clear_roster`): `/new` keeps
        the region where it is.
        """
        if self.view_hold is None:
            return wanted
        last_wanted, last_given, working = self.view_hold
        if wanted > last_wanted:
            self.view_hold = None
            return wanted
        # What allocate left the view and the tail under the parts placed before them (`layout.allocate`).
        left = max_height(rows) - (
            budget.composer + budget.info + budget.bottom_rule + budget.rule + budget.below + budget.slot
        )
        return max(last_given, left - working)

    def _inline_kanban_cap(self, rows: int, cols: int, room: int | None) -> int:
        view = self.kanban_focus
        if view is not None and not view.activity:
            min_tail = 1 if rows < 20 else 2
            frame_rows = 3 + under_composer(rows, cols)
            cap = max(max_height(rows) - frame_rows - min_tail, 2)
        else:
            cap = max(agent_view_cap(rows, cols, rows // 3), 2)
        cap = cap if room is None else min(cap, room)
        self.kanban_room = max(0, cap - 1)
        return cap

    def _kanban_activity(self, payload: Mapping[str, Any], view: KanbanView, cols: int, rows: int,
                         cap: int, room: int | None) -> list[Line]:
        from .kanban_view import activity_ticket, activity_tickets

        target_index = -1

        def selected_rows(shown: Sequence[Mapping[str, Any]]) -> None:
            self._take_kanban_rows(shown)
            view.sync_activity(activity_tickets(self.kanban_rows))
            view.rendered_ticket_rows = dict(self.kanban_row_refs)

        def decorate(row: Mapping[str, Any], line: Line) -> Line:
            nonlocal target_index, index
            index += 1
            item, target = activity_ticket(row), view.target()
            if item is None or target is None or item.ref != target.ref:
                return line
            target_index = index
            # Give the existing row an inset focus marker; its status glyph and columns stay put.
            mark = Span(CHOICE_MARK.strip(), self.theme.menu_current)
            if line[0].text.startswith(" "):
                return (mark, Span(line[0].text[1:], line[0].style), *line[1:])
            return (mark, *line)

        index = 0  # the agents header is row zero
        lines = self._hud_view(payload, cols, cap, on_rows=selected_rows, decorate=decorate)
        if not self.kanban_rows:
            view.sync_activity([])
            view.rendered_ticket_rows.clear()
            self.kanban_row_refs = {}
        target = view.target()
        if target is None:
            view.stop_live_follow()
            self.kanban_focus = None
            return lines
        full = self._inline_kanban_cap(rows, cols, room)
        controls = view.inline_lines(cols, self.kanban_room, self.theme)
        if view.has_controls:
            view.rendered_ticket_rows.clear()
            self.kanban_row_refs = {}
        if target_index < 0:
            if not view.has_controls or full < 1:
                return lines
            # A poll may remove the chosen row while it is being edited. Keep
            # the pinned ticket visible; never silently move to another row.
            anchor = view.anchor(target, self.theme, cols)
            return [anchor, *controls][:full]
        if not controls:
            return lines
        # Controls go directly below their row. Trim only the surrounding
        # activity when the terminal cannot fit it alongside the controls.
        if target_index + 1 + len(controls) > full:
            start = max(0, target_index + 1 + len(controls) - full)
        else:
            start = 0
        head = lines[start:target_index + 1]
        # The click targets move with their rows.
        moved = ((index + (len(controls) if index > target_index else 0) - start, ref)
                 for index, ref in self.kanban_row_refs.items())
        self.kanban_row_refs = {index: ref for index, ref in moved if 0 <= index < full}
        view.rendered_ticket_rows = dict(self.kanban_row_refs)
        return [*head, *controls, *lines[target_index + 1:]][:full]

    def _hud_view(self, payload: Mapping[str, Any], cols: int, cap: int, show_agents: bool = True, *,
                  on_rows: Callable[[Sequence[Mapping[str, Any]]], None] | None = None,
                  decorate: Callable[[Mapping[str, Any], Line], Line] | None = None) -> list[Line]:
        """The HUD's agents block (unless `show_agents` is False) and the delegation tree, in `cap` rows."""
        if cap <= 0:
            return []
        return panel_lines(
            payload, cols, cap, self.theme, self.wall_clock(), received_at=self.hud.received_at,
            show_plan=False, show_agents=show_agents, agents_inset=self._info_inset(),
            motion=self.motion, color_depth=self.color_depth, on_activity_rows=on_rows or self._take_kanban_rows,
            decorate_activity=decorate,
            agents_aura=self._held_frame() if decorate is None and self._aura_moves("agents") else None,
        )

    def _take_kanban_rows(self, rows: Sequence[Mapping[str, Any]]) -> None:
        from .kanban_view import activity_ticket

        kept: list[Mapping[str, Any]] = []
        refs: dict[int, Any] = {}
        for index, row in enumerate(rows):
            if row.get("lane_backend") == "kanban" and row.get("full_task_id"):
                kept.append(row)
                ticket = activity_ticket(row)
                if ticket is not None:
                    refs[index + 1] = ticket.ref
        self.kanban_rows = tuple(kept)
        self.kanban_row_refs = refs

    def _kanban_needs_chip(self) -> str:
        if self.kanban_focus is not None and self._kanban_available():
            return ""
        if not self.kanban_needs_known:
            return ""
        if self.kanban_needs_you is None:
            return "Needs You ?"
        if self.kanban_needs_you > 0:
            return f"{self.kanban_needs_you:,} Needs You"
        if self.kanban_needs_board_present or self.kanban_rows or self.kanban_suspended is not None:
            return "0 Needs You"
        return ""

    def _kanban_hidden_by_agents(self, payload: Any) -> bool:
        if self.kanban_focus is not None and not self.kanban_focus.activity:
            return False
        in_dag = isinstance(payload, Mapping) and not payload.get("error") and graph_is_dag(payload)
        if in_dag:
            graph = payload["delegation_graph"]
            in_dag = not (dag_run_summary(graph) or self._run_gone(graph))
        if not (self.roster.agents or in_dag):
            return False
        if self.kanban_suspended is not None or self._kanban_needs_chip():
            return True
        if isinstance(payload, Mapping) and not payload.get("error"):
            kanban_meta = payload.get("kanban")
            if (
                isinstance(kanban_meta, Mapping)
                and isinstance(kanban_meta.get("rows_total"), int)
                and not isinstance(kanban_meta.get("rows_total"), bool)
                and kanban_meta["rows_total"] > 0
            ):
                return True
            subagents = payload.get("subagents")
            rows = subagents.get("rows") if isinstance(subagents, Mapping) else None
            if isinstance(rows, Sequence) and not isinstance(rows, (str, bytes)):
                if any(isinstance(row, Mapping) and row.get("lane_backend") == "kanban" for row in rows):
                    return True
        return False

    def _kanban_suspended_forms(self) -> tuple[str, ...]:
        if self.kanban_suspended is None:
            return ()
        if self.kanban_suspended.has_active_draft:
            return (
                "Kanban draft saved · /kanban resume",
                "Kanban saved · /kanban resume",
                "/kanban resume",
            )
        return ("Kanban paused · /kanban resume", "/kanban resume")

    def _agent_chip(self, room: int) -> Line:
        """The info line's count of the agents the view under it stands for, in `room` cells: `3 agents · ↓ agents`
        while Down would open their list, else the count alone; nothing with no agent, or no room for the count.

        Kanban tickets carry their own board-scoped Needs You chip (with unavailable distinct from zero), and when
        a DAG/roster hides Kanban or a Kanban form is suspended the chip discloses that with the way back.
        """
        payload = self.hud.payload if self.hud is not None else None
        if isinstance(payload, Mapping) and not payload.get("error") and graph_is_dag(payload):
            graph = payload["delegation_graph"]
            lanes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
            running = sum(1 for node in lanes if isinstance(node, Mapping) and node.get("kind") != "root"
                          and node.get("state") in RUNNING_NODE_STATES)
            gone = dag_run_summary(graph) or self._run_gone(graph)
            count = f"{running:,} agent{'' if running == 1 else 's'}" if running and not gone else ""
            if graph.get("dag_paused") is True and not gone:
                # The person holds the run: the line says so, and the keys that resume it, while the tree lacks them.
                opens = self._tree_available() and not self.composer.text and not self._menu_rows()
                paused_forms = list(PAUSED_CHIPS if opens else PAUSED_CHIPS[-1:])
                if self.kanban_suspended is not None:
                    suffixes = self._kanban_suspended_forms()
                    paused_forms = [
                        *(f"{base}{CHIP_SEPARATOR}{suffix}" for base in paused_forms for suffix in suffixes),
                        *paused_forms,
                    ]
                elif self._kanban_hidden_by_agents(payload):
                    paused_forms = [
                        *(f"{base}{CHIP_SEPARATOR}Kanban hidden · /kanban" for base in paused_forms),
                        *(f"{base}{CHIP_SEPARATOR}/kanban" for base in paused_forms),
                        *paused_forms,
                    ]
                held = next((form for form in paused_forms if cell_width(form) <= room), "")
                return (Span(held, self.theme.warn),) if held else ()
        else:
            count = self.roster.count_text()
        if not count and not graph_is_dag(payload):
            number = _non_kanban_agent_count(payload)
            count = f"{number:,} agent{'' if number == 1 else 's'}" if number else ""
        opens = (self._list_available() or self._tree_available()) and not self.composer.text and not self._menu_rows()
        kanban = bool(self.kanban_rows) and self._kanban_can_open()
        needs = self._kanban_needs_chip()
        hidden = self._kanban_hidden_by_agents(payload)
        suspended = self._kanban_suspended_forms()
        forms: list[str] = []
        if not count:
            if suspended:
                if needs:
                    forms.extend(f"{needs}{CHIP_SEPARATOR}{form}" for form in suspended)
                forms.extend(suspended)
                if needs:
                    forms.append(needs)
            elif hidden:
                if needs:
                    forms.extend((
                        f"{needs} (hidden · /kanban)",
                        f"{needs}{CHIP_SEPARATOR}/kanban",
                        needs,
                    ))
                else:
                    forms.extend(("Kanban hidden · /kanban", "/kanban"))
            elif needs and kanban:
                forms.extend((f"{needs}{CHIP_SEPARATOR}↓ Kanban", needs, "↓ Kanban"))
            elif needs:
                forms.append(needs)
            elif kanban:
                forms.append("↓ Kanban")
        else:
            base = f"{count}{CHIP_SEPARATOR}{OPEN_MARK}" if opens else count
            if suspended:
                for form in suspended:
                    if opens and needs:
                        forms.append(f"{base}{CHIP_SEPARATOR}{needs}{CHIP_SEPARATOR}{form}")
                    if opens:
                        forms.append(f"{base}{CHIP_SEPARATOR}{form}")
                    if needs:
                        forms.append(f"{count}{CHIP_SEPARATOR}{needs}{CHIP_SEPARATOR}{form}")
                    forms.append(f"{count}{CHIP_SEPARATOR}{form}")
                if opens:
                    forms.append(base)
                forms.append(count)
            elif hidden:
                if needs:
                    if opens:
                        forms.append(f"{base}{CHIP_SEPARATOR}{needs} (hidden · /kanban)")
                        forms.append(f"{base}{CHIP_SEPARATOR}{needs}{CHIP_SEPARATOR}/kanban")
                    forms.append(f"{count}{CHIP_SEPARATOR}{needs} (hidden · /kanban)")
                    forms.append(f"{count}{CHIP_SEPARATOR}{needs}{CHIP_SEPARATOR}/kanban")
                    forms.append(f"{count}{CHIP_SEPARATOR}{needs}")
                else:
                    if opens:
                        forms.append(f"{base}{CHIP_SEPARATOR}Kanban hidden · /kanban")
                    forms.append(f"{count}{CHIP_SEPARATOR}Kanban hidden · /kanban")
                    forms.append(f"{count}{CHIP_SEPARATOR}/kanban")
                if opens:
                    forms.append(base)
                forms.append(count)
            elif opens:
                if needs:
                    forms.append(f"{base}{CHIP_SEPARATOR}{needs}")
                forms.extend((base, count))
            elif needs and kanban:
                forms.extend((
                    f"{count}{CHIP_SEPARATOR}{needs}{CHIP_SEPARATOR}↓ Kanban",
                    f"{count}{CHIP_SEPARATOR}{needs}",
                    f"{count}{CHIP_SEPARATOR}↓ Kanban",
                    count,
                ))
            elif needs:
                forms.extend((f"{count}{CHIP_SEPARATOR}{needs}", count))
            elif kanban:
                forms.extend((f"{count}{CHIP_SEPARATOR}↓ Kanban", "↓ Kanban", count))
            else:
                forms.append(count)
        shown = next((form for form in forms if cell_width(form) <= room), "")
        return (Span(shown, self.theme.hint),) if shown else ()

    def _agent_list_say(self) -> tuple[tuple[str, ...], Style]:
        """What the info line says while the list is open: its keys, or, once `x` asked, the confirmation in warn."""
        armed = self.roster.agents.get(self.interrupt_armed or "") if self.interrupt_armed == self.list_selected else None
        if armed is not None:
            return tuple(form.format(name=armed.name) for form in INTERRUPT_CONFIRMS), self.theme.warn
        return AGENT_LIST_HINTS, self.theme.hint

    def _clickable_rows(self) -> Sequence[str]:
        """What a click on each of the view's rows selects, top first: the list's agent ids while it is open, the tree's
        row keys while it has the keys ("" for a row a click does nothing on), else nothing."""
        if self.tree_selected is not None and self.tree_state is not None:
            return self.tree_state.rows
        return self.listed

    def _take_clickable(self, budget: Budget, listed: Sequence[str]) -> None:
        """Note the agent list's rows a click opens in the frame just drawn (or the dag tree's rows, while the tree has
        the keys), and ask for mouse reports while one of them is open, or wherever the main screen takes the mouse
        (`_take_main_mouse`).

        The list is the agent view's rows, from its first, under the info
        line: the region's last rows. A list row is clickable from edge to
        edge, and so is a tree row (one with nothing to select does nothing
        when clicked); nothing else is, the info line's count included. Reports stay
        off while the region's place on the screen is not certain, since no
        click could be read then.
        """
        cols, rows = self.size
        shown = listed[: budget.agents]
        # Counted up from the region's last row, the view's last.
        self.clickable = {budget.agents - 1 - index: (Hit(0, cols, row_id),)
                          for index, row_id in enumerate(shown)}
        if self.slot is not None or self.pager is not None or budget.agents <= 0 or not self.kanban_row_refs:
            self.kanban_clickable = {}
        else:
            self.kanban_clickable = {
                budget.agents - 1 - index: ref
                for index, ref in self.kanban_row_refs.items()
                if 0 <= index < budget.agents
            }

    def _list_available(self) -> bool:
        """Whether the agent list can be shown: agents to list, a terminal with room for the agent view (the info
        line says its keys), and nothing else holding the keys (a question, a picker, the history search)."""
        cols, rows = self.size
        return (
            bool(self.roster.agents) and not is_tiny(rows, cols) and self.slot is None and self.picker is None
            and self.rewind_picker is None and self.model_picker is None and self.search is None
        )

    def _settle_list(self) -> None:
        """Take the keys back from a list that can no longer be shown; keep its highlight on a row it still has."""
        if self.list_selected is None:
            return
        if not self._list_available():
            self.list_selected = None
        elif self.list_selected not in self.roster.agents:
            self.list_selected = MAIN_ID

    def _agent_list_key(self, event: Key | Paste) -> bool:
        """The agent list's keys; True when the list took the key, which it does with every key while it is open.

        Down on an empty composer gives the list the keys, on the first
        agent, while there is one to list and no completion menu is open.
        Then Up and Down move, stopping at either end; Enter opens the
        highlighted agent's log (on main it only leaves); Esc, Left, `q` or
        Ctrl+C leaves; and on an agent `x` asks to interrupt it (a second `x`
        does) and `s` makes the next line sent its steer (`_agent_action`).
        Any other key, a paste or a sequence the decoder has no name for
        does nothing, so nothing typed with the list open reaches the
        composer (with mouse reports on, a terminal that answers in the
        legacy encoding sends such a sequence for every click). The one
        exception is an Alt chord in the legacy encoding, whose bytes are also
        Esc and a key arriving in one read: it leaves, as Esc does, and is then
        read as it would have been, so the key after the Esc is typed.
        """
        if self._tree_key(event):
            return True
        self._settle_list()
        name = event.name if isinstance(event, Key) else ""  # a paste is no key of the list's
        if self.list_selected is None:
            enter_list = name == DOWN or (
                isinstance(event, Key) and event.char == "n" and list_nav_step(event) == 1
            )
            if not enter_list or self.composer.text or self._menu_rows() or not self._list_available():
                return False
            self.list_selected = next(iter(self.roster.agents))
            return True
        armed, self.interrupt_armed = self.interrupt_armed, None  # any key ends a question it did not answer
        if isinstance(event, Key) and name == CHAR and event.alt and not event.protocol:
            self.list_selected = None
            return False
        action = event.char if isinstance(event, Key) and name == CHAR and not event.ctrl and not event.alt else ""
        if action in ("x", "s") and self.list_selected != MAIN_ID:
            self._agent_action(action, self.list_selected, armed)
        elif (step := list_nav_step(event)) != 0 or name in (UP, DOWN):
            delta = step if step != 0 else (-1 if name == UP else 1)
            ids = self.roster.ids()
            row = ids.index(self.list_selected) + delta
            self.list_selected = ids[min(max(row, 0), len(ids) - 1)]
        elif name == ENTER and self.list_selected != MAIN_ID:
            self._open_agent(self.list_selected)  # its session on the main screen, else its log over the list
        elif name == ENTER and (self.viewing is not None or self.view_opening is not None):
            self.list_selected = None  # main's row: back to main, an open still out dropped
            self._leave_view()
        elif name in (ENTER, ESCAPE, LEFT) or action in LEAVE_KEYS or (
            isinstance(event, Key) and name == CHAR and event.ctrl and event.char == "c"  # Shift or Alt too
        ):
            self.list_selected = None
        return True

    def _agent_action(self, action: str, subagent_id: str, armed: str | None) -> None:
        """`x` (once a second `x` confirms) interrupts the highlighted agent; `s` makes the next line sent its steer."""
        agent = self.roster.agents.get(subagent_id)
        if agent is None:
            return
        if agent.status in FINISHED_STATUSES:
            verb = "interrupt" if action == "x" else "steer"
            self.transcript.add_aside(NoticeBlock(AGENT_FINISHED_NOTICE.format(name=agent.name, action=verb)))
        elif action == "s":
            self.agent_steer = subagent_id
            self.list_selected = self.tree_selected = None  # the composer has the keys for the text
        elif armed == subagent_id:
            self._interrupt_agent(subagent_id, agent.name)
        else:
            self.interrupt_armed = subagent_id

    def _interrupt_agent(self, subagent_id: str, name: str) -> None:
        """Ask Hermes to interrupt one agent. For a dag node's child the run records first that the person asked
        (`_record_node_stop`), so its stop is not read as a failure; Hermes' answer says it took the request, or that
        the agent had already finished, never that it has stopped."""
        if not self.sid:
            return
        taken = AGENT_NODE_STOPPED_NOTICE if self._record_node_stop(subagent_id, name) else AGENT_INTERRUPTED_NOTICE
        self._request(
            "subagent.interrupt",
            {"session_id": self.sid, "subagent_id": subagent_id},
            lambda result: self.transcript.add_aside(NoticeBlock(
                (taken if result.get("found") is True else AGENT_ALREADY_DONE_NOTICE).format(name=name)
            )),
            lambda error: self._agent_refused(
                AGENT_INTERRUPT_REFUSED_NOTICE.format(name=name, reason=(as_text(error.get("message")) or "refused").rstrip("."))
            ),
        )

    def _record_node_stop(self, subagent_id: str, name: str) -> bool:
        """Record in the open dag run that the person asked to stop this child of one of its nodes; True when it is
        recorded. An agent no node of the drawn run is bound to records nothing and says nothing; a child whose ask
        could not be recorded is said, since the run will then read its stop as a failure."""
        graph = self._dag_graph()
        agent = self.roster.agents.get(subagent_id)
        run = graph_run(graph) if graph is not None else ""
        if graph is None or agent is None or not run or not agent.dag_node.startswith(f"d:{run}:"):
            return False
        node = agent.dag_node.rpartition(":")[2]
        result = self.stop_dag_node(self.environ.get("OMH_HOME") or None, self.environ.get("HERMES_HOME") or None,
                                    self.stored_id, run, node, subagent_id)
        if as_text(result.get("status")) == "recorded":
            return True
        reason = (as_text(result.get("say")) or as_text(result.get("reason")) or "refused").rstrip(".")
        self.transcript.add_aside(NoticeBlock(AGENT_STOP_UNRECORDED_NOTICE.format(name=name, reason=reason), NOTICE_WARN))
        return False

    # ── the run's own row: pause and resume ──

    def _run_agents(self, graph: Mapping[str, Any], run: str) -> dict[str, list[str]]:
        """The roster's agents of `run` that have not finished, by the node each is bound to: the children the
        ledger may not hold yet (one still queued), which the pause names so their stop can be told from a failure.
        Another run's agents and helpers beside the run are never in it."""
        found: dict[str, list[str]] = {}
        prefix = f"d:{run}:"
        for agent in self.roster.agents.values():
            if agent.status not in FINISHED_STATUSES and agent.dag_node.startswith(prefix):
                found.setdefault(agent.dag_node[len(prefix):], []).append(agent.subagent_id)
        return found

    def _run_key_action(self, action: str, armed_run: str | None) -> None:
        """`x` on the run's row asks, and a second `x` for the same run pauses it; `r` resumes it.

        The question is the run's: one asked of a run the HUD has since replaced confirms nothing, and the `x`
        that finds another run asks again.
        """
        graph = self._dag_graph()
        run = graph_run(graph) if graph is not None else ""
        if graph is None or not run:
            return
        if action == "r":
            self._resume_run(graph, run)
        elif armed_run == run_key(graph):
            self._pause_run(graph, run)
        else:
            self.pause_armed = run_key(graph)

    def _pause_run(self, graph: Mapping[str, Any], run: str) -> None:
        """Pause `run`: record it, then interrupt the children the record names, then stop the parent's turn.

        In that order. The record comes first (`dag_pause.pause_run`): it gates every hand-out and names who was
        asked to stop, and when it cannot be written nothing is interrupted, since a child stopped with no record
        would read as a failure and spend a repair. The children are the record's own list (this run's ledger
        children and the roster's unfinished ones it was given), never another run's. Then the parent: a running turn
        is stopped as Esc stops it; with none running Hermes is still told, so its own latch keeps a child's
        completion from opening a turn until the person next sends something.
        """
        name = self._run_name(graph)
        if not self.sid:
            # Nothing could be asked to stop, so nothing is recorded: a recorded ask no interrupt follows would read
            # a later stop of that child as the person's.
            self.transcript.add_aside(NoticeBlock(RUN_NOT_PAUSED_NOTICE.format(name=name, say=NO_SESSION_SAY),
                                                  NOTICE_WARN))
            return
        result = self.pause_dag_run(self.environ.get("OMH_HOME") or None, self.environ.get("HERMES_HOME") or None,
                                    self.stored_id, run, self._run_agents(graph, run))
        if as_text(result.get("status")) != "paused":
            say = as_text(result.get("say")) or as_text(result.get("reason")) or "the record refused it."
            self.transcript.add_aside(NoticeBlock(RUN_NOT_PAUSED_NOTICE.format(name=name, say=say), NOTICE_WARN))
            return
        listed = result.get("children")
        children = [as_text(item.get("subagent_id")) for item in listed if isinstance(item, Mapping)] \
            if isinstance(listed, list) else []
        children = [child for child in dict.fromkeys(children) if child]
        # The pause itself stops the parent's turn. `x` again on a run already paused only reaches the children it
        # still has: a turn running then is one the person started since, and it is theirs.
        if result.get("already") is not True and self._busy():
            self._interrupt()
        if not self._busy() and not self.interrupting:
            # No turn runs (none did, or only a prompt not sent yet was stopped): Hermes is told all the same, so
            # its latch keeps a child's completion from opening a turn.
            self._note_turn(TURN_STOPPED)
            self._request("session.interrupt", {"session_id": self.sid}, lambda result: None, lambda error: True)
        tally = {"name": name, "left": len(children), "taken": 0, "gone": 0, "refused": []}
        if not children:
            self._say_paused(tally)
            return
        self.pause_tallies.append(tally)
        for child in children:
            self._ask_pause_interrupt(child, tally)

    def _ask_pause_interrupt(self, subagent_id: str, tally: dict[str, Any]) -> None:
        """One `subagent.interrupt` of a pause; its answer, refusal or silence is counted, and the last one says the
        pause (`_say_paused`)."""

        def counted(key: str, reason: str = "") -> None:
            if tally["left"] <= 0:
                return  # already said (`_pause_calls_lost`): a late answer changes nothing the person was told
            if key == "refused":
                tally["refused"].append(reason)
            else:
                tally[key] += 1
            tally["left"] -= 1
            if tally["left"] == 0:
                self._say_paused(tally)

        def refused(error: Mapping[str, Any]) -> bool:
            counted("refused", (as_text(error.get("message")) or "refused").rstrip("."))
            return True

        sent = self._request(
            "subagent.interrupt", {"session_id": self.sid, "subagent_id": subagent_id},
            lambda result: counted("taken" if result.get("found") is True else "gone"), refused,
            lambda _seconds: counted("refused", "Hermes did not answer"),
        )
        if sent is None:
            counted("refused", "it was not sent")

    def _pause_calls_lost(self) -> None:
        """The gateway went away with interrupts of a pause unanswered: each open pause is said now, its unanswered
        children counted as not interrupted, since no answer for them can come."""
        tallies, self.pause_tallies = self.pause_tallies, []
        for tally in tallies:
            if tally["left"] > 0:
                tally["refused"].extend([INTERRUPT_LOST] * tally["left"])
                tally["left"] = 0
                self._say_paused(tally)

    def _say_paused(self, tally: Mapping[str, Any]) -> None:
        self.pause_tallies = [item for item in self.pause_tallies if item is not tally]
        taken, gone, refused = tally["taken"], tally["gone"], list(tally["refused"])
        parts = []
        if taken:
            parts.append(f"Hermes took the interrupt for {taken} {_plural(taken, 'child', 'children')}")
        if gone:
            parts.append(f"{gone} had already finished")
        if refused:
            reasons = ", ".join(dict.fromkeys(refused))
            parts.append(f"{len(refused)} {_plural(len(refused), 'was', 'were')} not interrupted ({reasons})")
        text = RUN_PAUSED_NOTICE.format(name=tally["name"], asked=", ".join(parts) or RUN_NO_CHILD)
        self.transcript.add_aside(NoticeBlock(text + (RUN_PAUSED_KEPT if refused else ""),
                                              NOTICE_WARN if refused else ""))
        self.dirty = True

    def _resume_run(self, graph: Mapping[str, Any], run: str) -> None:
        """Resume `run`: record it (`dag_pause.resume_run`), then send the prompt that goes on with it, as typed and
        queued behind a running turn as any prompt is. A resume the record refused sends nothing."""
        name = self._run_name(graph)
        result = self.resume_dag_run(self.environ.get("OMH_HOME") or None, self.environ.get("HERMES_HOME") or None,
                                     self.stored_id, run)
        if as_text(result.get("status")) != "resumed":
            say = as_text(result.get("say")) or as_text(result.get("reason")) or "the record refused it."
            level = "" if as_text(result.get("reason")) == "nothing_to_resume" else NOTICE_WARN
            self.transcript.add_aside(NoticeBlock(RUN_NOT_RESUMED_NOTICE.format(name=name, say=say), level))
            return
        redo = len(result.get("redo") or ())
        waiting = len(result.get("stopping") or ())
        said = (f"{redo} stopped {_plural(redo, 'node runs', 'nodes run')} again as "
                f"{_plural(redo, 'a fresh attempt', 'fresh attempts')}" if redo else "no node had been stopped")
        stopping = RUN_STILL_STOPPING.format(
            count=waiting, children=_plural(waiting, "child has", "children have"), its=_plural(waiting, "its", "their"),
            them=_plural(waiting, "it", "them")) if waiting else ""
        self.transcript.add_aside(NoticeBlock(RUN_RESUMED_NOTICE.format(name=name, redo=said, stopping=stopping)))
        self.tree_selected = None  # the composer has the keys again, as after any prompt
        self._send_prompt(RESUME_PROMPT)

    def _say_children_running(self) -> None:
        """After Esc stopped the parent's turn: how many children of the open dag run go on, and how to pause them.
        Said only when children do run; a paused run's are already being stopped."""
        graph = self._dag_graph()
        if graph is None or graph.get("dag_paused") is True or dag_run_summary(graph) or self._run_gone(graph):
            return
        lanes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
        run = graph_run(graph)
        # A node counts once: the graph reads it as running, or the roster holds an unfinished child of it (one
        # Hermes has queued runs too, once a slot frees).
        out = {as_text(node.get("id")) for node in lanes if isinstance(node, Mapping) and node.get("kind") != "root"
               and node.get("outside_dag") is not True and node.get("state") in RUNNING_NODE_STATES}
        out |= {f"d:{run}:{node}" for node in self._run_agents(graph, run)} if run else set()
        running = len(out)
        if running:
            self.transcript.add_aside(NoticeBlock(CHILDREN_RUNNING_NOTICE.format(
                count=running, children=_plural(running, "child", "children"), name=self._run_name(graph),
                keep=_plural(running, "keeps", "keep"))))

    def _agent_refused(self, notice: str) -> bool:
        self.transcript.add_aside(NoticeBlock(notice, NOTICE_WARN))
        return True

    def _steer_agent(self, subagent_id: str, text: str, owner: str = "") -> None:
        """Send `text`, the line the person typed after `s`, to the agent they picked (`subagent_id`, decided at Enter);
        what cannot go or is not taken goes back to the composer it was typed in (`owner`, `_owner_draft`), never
        into main's queue."""
        agent = self.roster.agents.get(subagent_id)
        if agent is None or agent.status in FINISHED_STATUSES or not self.sid:
            name = agent.name if agent is not None else "That agent"
            self._owner_transcript(owner).add_aside(
                NoticeBlock(AGENT_FINISHED_NOTICE.format(name=name, action="steer"), NOTICE_WARN))
            self._give_back_from(owner, text)
            return
        block = self.transcript.add_steer(text, agent=agent.name)  # held under what runs, as the main steer is
        sid, session = self.sid, self.stored_id or self.sid
        self._request(
            "subagent.steer",
            {"session_id": sid, "subagent_id": agent.subagent_id, "text": text},
            lambda result: self._on_agent_steered(sid, session, block, result, owner=owner),
            lambda error: self._on_agent_steered(sid, session, block, {}, as_text(error.get("message")).strip().rstrip("."),
                                                 owner=owner),
            lambda seconds: self._on_agent_steer_unanswered(sid, session, block, seconds, owner),  # back, never resent
            steer=block,
        )

    def _on_agent_steered(
        self, sid: str, session: str, block: SteerBlock, result: Mapping[str, Any], reason: str = "", owner: str = "",
    ) -> bool:
        """Hermes' answer to an agent steer: taken, or refused (with `reason` when Hermes gave one) and given back.

        Settled after `sid`, the session it went to, was left (named `session`), whatever the answer, its text
        comes back with a notice saying so, as the main steer's does.
        """
        if sid != self.sid:
            self._steer_back(block.text, AGENT_STEER_LEFT_NOTICE.format(name=block.agent, session=session), owner)
            return True
        if as_text(result.get("status")) == contract.STEER_QUEUED:
            self.transcript.steer_answered(block, STEER_QUEUED)
        else:
            said = AGENT_STEER_REFUSED_BECAUSE.format(reason=reason) if reason else AGENT_STEER_REFUSED
            self.transcript.steer_answered(block, STEER_REFUSED, said)
            self._give_back_from(owner, block.text)
        return True

    def _on_mouse(self, event: Mouse) -> None:
        """A plain left press on an agent's row of the list opens that agent's log, and on a dag tree row moves the
        highlight there and opens the node's child's log if it has one; any other report is the main screen's
        (`_screen_mouse`).

        The one other thing a click does is leave the list, from its main
        row, which has no log. `clickable` holds the cells of the last frame
        a click opens and is empty whenever the TUI has not asked for
        reports, so a report another program left on opens nothing. The
        report's row is read against the region's last row, and dropped while
        that row is not certain, while a question Hermes asked has the keys,
        or while the screen is being redrawn for a new size.
        """
        plain = event.button == BUTTON_LEFT and event.pressed and not (event.motion or event.shift or event.alt or event.ctrl)
        last = self.region.last_row(self.size[1])
        if not plain or last is None or self.pager is not None or self.slot is not None or self.redraw_at is not None:
            self._screen_mouse(event)
            return
        above, column = last - (event.y - 1), event.x - 1  # a report counts from 1
        target = next((hit.subagent_id for hit in self.clickable.get(above, ()) if hit.start <= column < hit.end), None)
        if target is None:
            kanban_ref = self.kanban_clickable.get(above) if 0 <= column < self.size[0] else None
            if kanban_ref is not None and self._click_kanban_row(kanban_ref):
                return
            self._screen_mouse(event)
            return
        if self.tree_selected is not None:  # a dag tree row: it takes the highlight, and a node's child its log opens
            if not target:
                return  # a count or blank row selects nothing
            self.tree_selected = target
            agent = self.tree_state.agents.get(target) if self.tree_state is not None else None
            if agent is not None:
                self._open_agent(agent)
            elif self._settled_persisted_node(target) is not None and self.stored_id:
                self._open_dag_evidence(target)
            return
        if self.list_selected is not None:
            self.list_selected = target if target != MAIN_ID else None  # main has no log: the click leaves the list
        if target != MAIN_ID:
            self._open_agent(target)
        elif self.viewing is not None or self.view_opening is not None:
            self._leave_view()  # main's row: back to main, an open still out dropped

    # ── one subagent's session on the main screen (`subagent_session`) ──

    def _open_agent(self, subagent_id: str) -> None:
        """Show `subagent_id`'s session on the main screen, as Claude Code shows a teammate's; its log in the pager
        where the view cannot open (no session, no child session yet, or a read Hermes refuses: `_view_opened`).

        The read goes by the wire (`subagent_session.wire_for`): a lazy watch of the child's session on Hermes'
        stdio entry, a `session.transcript` read of its rows on the shared gateway; never a plain resume of the
        child. The agent already on screen only gives the composer the keys back."""
        agent = self.roster.agents.get(subagent_id)
        if agent is None:
            return
        if self.viewing is not None and self.viewing.subagent_id == subagent_id:
            self.list_selected = self.tree_selected = None
            return
        if self.rewind is not None or self.tell_draft is not None:
            self.transcript.add_notice(VIEW_REFUSED_ARMED, NOTICE_WARN)  # finish or cancel it first (NB1)
            self.list_selected = self.tree_selected = None
            return
        if not self.sid or not agent.child_session_id:
            self._open_agent_log(subagent_id)
            return
        if self.view_opening == subagent_id:
            return  # its open is out already: one intent, one read
        wire = view_state.wire_for(self.shared_gateway)
        method, params = view_state.open_call(wire, self.sid, subagent_id, agent.child_session_id, self.size[0])
        self.view_opening = subagent_id
        self.view_open_seq += 1
        sid, seq = self.sid, self.view_open_seq
        self._request(
            method, params,
            lambda result: self._view_opened(sid, seq, subagent_id, wire, result),
            lambda error: self._view_refused(sid, seq, subagent_id),
            lambda _seconds: self._view_refused(sid, seq, subagent_id),  # no answer: the log, as for a refusal
            watch=True,
        )

    def _open_wanted(self, sid: str, seq: int) -> bool:
        """Whether an open's answer is the latest open's, still wanted: none since replaced or cancelled it (`main`,
        Esc, a switch, `/new`, a respawn: `_cancel_view_open`), in the session it was asked in."""
        return self.view_opening is not None and seq == self.view_open_seq and sid == self.sid

    def _cancel_view_open(self) -> None:
        """Drop the open still out: its answer, when it comes, shows nothing (`_open_wanted`)."""
        self.view_opening = None
        self.view_open_seq += 1

    def _close_watch(self, watch: str) -> None:
        """`session.close` of a watch session an answer opened that no view shows; never the one the shown view owns
        (Hermes hands the same live watch sid to a second lazy resume of a child)."""
        if watch and (self.viewing is None or self.viewing.watch_sid != watch):
            self._request("session.close", {"session_id": watch}, lambda _result: None, lambda _error: True)

    def _view_refused(self, sid: str, seq: int, subagent_id: str) -> bool:
        """A refused open, of any kind: the agent's log in the pager, as before the view, if it is still wanted."""
        if self._open_wanted(sid, seq):
            self.view_opening = None
            self._open_agent_log(subagent_id)
        self._close_stale_watches(subagent_id)
        return True

    def _close_stale_watches(self, subagent_id: str) -> None:
        """Close the watch sids stale open answers left undecided, once no newer open of `subagent_id` is out; never
        one the shown view owns (`_close_watch`)."""
        if self.view_opening == subagent_id:
            return
        watches, self.view_stale_watches = self.view_stale_watches, set()
        for watch in sorted(watches):
            self._close_watch(watch)

    def _view_opened(self, sid: str, seq: int, subagent_id: str, wire: str, result: Mapping[str, Any]) -> None:
        """An open's answer: the view, filled from the history or rows it read, on the main screen. One that reads no
        view (`subagent_session.read_refused`) opens the agent's log instead. One that is not the latest open's, or
        was cancelled (`_open_wanted`), is dropped, and the watch session it opened closed unless the shown view owns
        it."""
        watch = as_text(result.get("session_id")) if wire == WIRE_WATCH else ""
        if not self._open_wanted(sid, seq):
            if watch and sid == self.sid and self.view_opening == subagent_id:
                self.view_stale_watches.add(watch)  # the newer open may get this very sid: decide at its answer
            else:
                self._close_watch(watch)
                self._close_stale_watches(subagent_id)
            return
        self.view_opening = None
        agent = self.roster.agents.get(subagent_id)
        if view_state.read_refused(wire, result) or agent is None:
            self._close_watch(watch)
            self._close_stale_watches(subagent_id)
            self._open_agent_log(subagent_id)
            return
        if self.viewing is not None:
            self._leave_view(redraw=False)
        # The roster's end wins: a read the host answered before it delivered the end still says running (R1-D6).
        stale = result.get(contract.TRANSCRIPT_RUNNING) is True and agent.status in FINISHED_STATUSES
        view = SubagentView(subagent_id, agent.name, sid, wire, Transcript(self.clock), watch_sid=watch,
                            running=result.get(contract.TRANSCRIPT_RUNNING) is True and not stale,
                            cursor=as_text(result.get(contract.TRANSCRIPT_NEXT_CURSOR)), polled_at=self.clock())
        view.transcript.cwd = self.transcript.cwd
        rows = result.get("messages") if wire == WIRE_WATCH else result.get(contract.TRANSCRIPT_ROWS)
        self._fill_view(view, rows, agent.goal)
        if wire == WIRE_POLL and not view.running:  # a finished child: its pages are read until an empty one
            view.pages_left = view_state.CATCH_UP_PAGES - 1  # the open's own read was one, sent after the end
            # A read answered before the end never says caught up: its rows may stop short of the last reply.
            if not view_state.page_read(view, counts=True, empty=view_state.caught_up(result) and not stale):
                self._read_spent(view)
        main = self._screen_draft()  # whatever the composer holds now is main's: set aside whole, the view's comes in
        main._drop_pending()
        child = self.child_drafts.pop(subagent_id, None) or Composer(history=main.history, on_record=main.on_record)
        child.set_vim(main.vim)
        view.main_draft = self._swap_draft(child)
        self.viewing = view
        self.transcript.offscreen = True  # main keeps folding, bounded by BLOCK_CAP, until it is shown again
        self.list_selected = self.tree_selected = None  # the composer has the keys: what is typed goes to the agent
        self._close_stale_watches(subagent_id)
        self._full_redraw()

    def _fill_view(self, view: SubagentView, rows: object, goal: str) -> None:
        """`view`'s transcript from the top: `› From main`, the brief (the goal, until a read brings its row, which
        then takes its place: `_on_view_rows`), then the rows read, drawn as a resumed session's are
        (`App._draw_history`). The rebuilt transcript holds no echo of a steer sent from the view, so every stored
        row is drawn and none is matched against an echo (`sent_steers` starts over)."""
        messages = view_state.message_rows(rows)
        view.transcript = Transcript(self.clock)
        view.transcript.cwd = self.transcript.cwd
        view.transcript.add_aside(NoticeBlock(FROM_MAIN, one_line=True))
        view.brief_pending, view.brief_block = False, None
        view.sent_steers.clear()
        if not view_state.has_brief(messages) and goal.strip():
            view.brief_block = view.transcript.add_user(goal, recorded=True)
            view.brief_pending = True
        self._draw_history(messages, into=view.transcript)

    def _leave_view(self, redraw: bool = True, close: bool = True) -> None:
        """Back to main: main's draft comes back exactly as the view set it aside, the view's unsent draft is kept for
        its agent (`child_drafts`), the watch session closes (the shared gateway's read holds none; `close` False when
        it went with the gateway), and main's transcript, which folded every main event meanwhile, is drawn again. An
        open still out is dropped as it answers."""
        self._cancel_view_open()
        self.agent_steer = None  # a picked `s` belongs to the composer that armed it
        view, self.viewing = self.viewing, None
        if view is None:
            return
        self.transcript.offscreen = False
        tell_text, tell_images = "", []
        if self.tell_draft is not None and self.tell_owner and self.tell_owner == view.watch_sid:
            # The child's tell field leaves with its view: its text is kept for that child, never main's (R2-F3).
            tell = self.composer
            tell._drop_pending()
            tell_text, tell_images = tell.expanded(), [image for _label, image in tell.images.values()]
            self.composer, self.tell_draft, self.tell_owner = self.tell_draft, None, ""
        if view.main_draft is not None:
            child = self._swap_draft(view.main_draft)
            child._drop_pending()
            if child.text.strip() or child.images:
                kept = self.child_drafts.get(view.subagent_id)
                if kept is None:
                    self.child_drafts[view.subagent_id] = child
                else:  # a late refusal kept text for it already: both stay, this draft on a new line after it
                    self._give_back(child.expanded(), [image for _label, image in child.images.values()], into=kept)
            view.main_draft = None
        if tell_text.strip() or tell_images:
            kept = self.child_drafts.setdefault(view.subagent_id, Composer(history=self.composer.history,
                                                                            on_record=self.composer.on_record))
            self._give_back(tell_text, tell_images, into=kept)
        view.sent_steers.clear()
        if view.watch_sid and close:
            self._request("session.close", {"session_id": view.watch_sid}, lambda _result: None, lambda _error: True)
        if redraw:
            self._full_redraw()

    def _swap_draft(self, draft: Composer) -> Composer:
        """Put `draft` where the screen's draft stands (`App._screen_draft`: the composer, or the one a question's or a
        tell row's own composer set aside) and hand back the one it replaces. A picked `s` belongs to the composer
        that armed it, so it goes."""
        self.agent_steer = None
        if self.tell_draft is not None:
            old, self.tell_draft = self.tell_draft, draft
        elif self.slot_draft is not None:
            old, self.slot_draft = self.slot_draft, draft
        else:
            old, self.composer = self.composer, draft
        return old

    def _screen_owner(self) -> str:
        """Who owns the composer on screen: "" for main, else the agent id of the view shown."""
        return self.viewing.subagent_id if self.viewing is not None else ""

    def _owner_draft(self, owner: str) -> Composer | None:
        """The draft of the composer `owner` typed in: main's (`_draft`, set aside while a view is shown) for "";
        for an agent, the composer of whichever view of it is on screen now, else its kept draft (`child_drafts`),
        which comes back whole when its view opens again; None for an agent no longer listed."""
        if not owner:
            return self._draft()
        if self.viewing is not None and self.viewing.subagent_id == owner:
            return self._screen_draft()
        if owner not in self.roster.agents:
            return None
        return self.child_drafts.setdefault(owner, Composer())

    def _owner_transcript(self, owner: str) -> Transcript:
        """Where a notice about what `owner` typed shows: the view of that agent while it is on screen, else main's."""
        if owner and self.viewing is not None and self.viewing.subagent_id == owner:
            return self.viewing.transcript
        return self.transcript

    def _give_back_to_owner(self, owner: str, text: str, images: Sequence[Any] = (), name: str = "") -> None:
        """Text not sent or not taken goes back to the composer it was typed in (`_owner_draft`), after its draft on
        a new line; for an agent no longer listed, one notice on main's screen holds it."""
        draft = self._owner_draft(owner)
        if draft is None:
            agent_name = name or owner
            self.transcript.add_notice(VIEW_TEXT_DROPPED.format(name=agent_name, text=text), NOTICE_WARN)
            return
        self._give_back(text, images, into=draft)

    def _give_back_to_view(self, view: SubagentView, text: str, images: Sequence[Any] = ()) -> None:
        """Text a view sent and its agent did not take goes back to that agent's composer (`_give_back_to_owner`),
        never into main's draft."""
        self._give_back_to_owner(view.subagent_id, text, images, view.name)

    def _prune_child_drafts(self) -> None:
        """Drop what agents the roster no longer holds owned: their kept drafts, so they stay as few as the roster's
        agents, and the pastes and drops typed in their views (an image staged for one is detached as it answers,
        `App._take_attachment`); a submit held for those goes back as `_release_held` decides."""
        for subagent_id in [key for key in self.child_drafts if key not in self.roster.agents]:
            del self.child_drafts[subagent_id]
        gone = [intake for intake in self.intakes if intake.owner and intake.owner not in self.roster.agents]
        for intake in gone:
            self.intakes.remove(intake)
        for owner in {intake.owner for intake in gone}:
            # A submit held for an image that will never join it goes back whole, never as its text alone (D12).
            self._give_back_held(owner)
        if gone:
            self._release_held()
            self._pump_claims()

    def _view_event(self, view: SubagentView, event: Any) -> None:
        """An event of the viewed child's watch session (Hermes mirrors its `message.*`, `reasoning.*` and `tool.*`
        there): folded into the view's transcript, never main's. A turn continued on it runs from its
        `message.start` to its `message.complete`."""
        if event.type == "message.start" and not view.running:
            view.turn_running = True
        view.transcript.apply(event)
        if event.type == "message.complete":
            view.turn_running = False
        elif event.type == "error":
            view.turn_running = False
            view.transcript.add_notice(as_text(event.payload.get("message")) or "The gateway reported an error.",
                                       NOTICE_WARN)
        self.dirty = True

    def _view_frame(self, event_type: str, payload: object) -> None:
        """A parent `subagent.*` frame for the agent on screen: its working row runs until its `subagent.complete`;
        on the shared gateway that end schedules a read of its last rows (`poll_due_at`: never a second read while
        one is out, still at most one a second)."""
        view = self.viewing
        if view is None or not isinstance(payload, Mapping) or as_text(payload.get("subagent_id")) != view.subagent_id:
            return
        if event_type == contract.SUBAGENT_COMPLETE:
            # On the shared gateway the next paced read reads its last rows; a read out now was sent before the end.
            view_state.child_ended(view, after=view.read_seq)

    def _poll_view_when_due(self) -> None:
        """`session.transcript` for the subagent on screen on the shared gateway, when `poll_due_at` says: while it
        runs at most one read a second, one at a time; once it ended, its pages one after another until an empty
        one. A read unanswered for `POLL_ANSWER_SECONDS` is forgotten (here and in the client) before the next goes."""
        view = self.viewing
        due = view_state.poll_due_at(view, self.clock())
        if view is None or due is None or self.clock() < due:
            return
        if view.poll_open and view.read_id is not None:
            self.pending.pop(view.read_id, None)
            self.client.forget(view.read_id)
            view.poll_open, view.read_id = False, None
        if not view.running and view.pages_left <= 0:
            self._read_spent(view)  # the post-end reads are all sent: none more goes
            return
        self._poll_view(view)

    def _poll_view(self, view: SubagentView) -> None:
        """One read from the view's cursor, fenced: only the latest read's answer, asked from the cursor the view
        still holds, applies (`_on_view_rows`)."""
        view.read_seq += 1
        seq, cursor = view.read_seq, view.cursor
        view.polled_at, view.poll_open, view.read_now = self.clock(), True, False
        if not view.running:
            view.pages_left -= 1  # a post-end read spends its one of `CATCH_UP_PAGES` as it goes, answered or not
        view.read_id = self._request(
            "session.transcript", view_state.read_params(view.parent_sid, view.subagent_id, cursor),
            lambda result: self._on_view_rows(view, seq, cursor, result),
            lambda error: self._on_view_rows(view, seq, cursor, {}),
        )

    def _on_view_rows(self, view: SubagentView, seq: int, cursor: str, result: Mapping[str, Any]) -> bool:
        """A read's answer: the new rows drawn in the view (the real brief in the goal's place), or all of them again
        on `reset`. Only the latest read's, asked from the view's cursor now, applies; one for a view since left, or
        with no rows to read (a refusal), changes nothing on screen. The cursor only moves forward and `running`
        only from true to false (`child_ended`)."""
        if seq != view.read_seq:
            return True
        view.poll_open, view.read_id = False, None
        if self.viewing is not view or cursor != view.cursor:
            return True
        if result.get(contract.TRANSCRIPT_AVAILABLE) is not True:
            if not view.running and view.pages_left <= 0:
                self._read_spent(view)  # a refused post-end read was spent as it went
            return True
        rows = view_state.message_rows(result.get(contract.TRANSCRIPT_ROWS))
        if result.get(contract.TRANSCRIPT_RESET) is True:
            agent = self.roster.agents.get(view.subagent_id)
            self._fill_view(view, rows, agent.goal if agent is not None else "")
            self._full_redraw()
        else:
            kept, brief = view_state.unseen_rows(view, rows)
            if brief is not None and view.brief_block is not None and brief.strip():
                view.transcript.replace_user_text(view.brief_block, brief)  # the brief in the goal's place, once
                self._full_redraw()
            self._draw_history(kept, into=view.transcript)
        view.cursor = as_text(result.get(contract.TRANSCRIPT_NEXT_CURSOR)) or view.cursor
        if result.get(contract.TRANSCRIPT_RUNNING) is not True:
            view_state.child_ended(view, after=seq - 1)  # the host samples `running` before it reads: this read counts
        # Caught up only on the wire's own empty `rows`, and only from a read sent after the end was seen.
        if not view_state.page_read(view, counts=seq > view.ended_seq, empty=view_state.caught_up(result)):
            self._read_spent(view)
        self.dirty = True
        return True

    def _read_spent(self, view: SubagentView) -> None:
        """Once the child ended and its `CATCH_UP_PAGES` post-end reads are all sent before an empty page: no read
        more goes, and one dim line in the view says the rest could not be read."""
        if view.running or view.pages_left > 0 or view.gave_up:
            return
        view.gave_up = True
        view.transcript.add_aside(NoticeBlock(READ_GAVE_UP.format(name=view.name), one_line=True))
        self.dirty = True

    def _send_to_view(self, text: str, shown: str, images: Sequence[Any]) -> None:
        """A line sent while a subagent's session is on screen goes to that subagent: a steer while it runs (or while a
        turn continued on its watch session runs); once it ended, a turn that continues its own conversation on
        Hermes' stdio entry, and on the shared gateway, which cannot, one dim row saying so with the text kept. A
        slash command, a `!` line or an image is main's: refused with one notice, the text kept."""
        view = self.viewing
        if view is None or not text.strip():
            return
        seen = shown or text
        if images or seen.startswith("!") or seen.startswith("/"):  # an image refuses the whole prompt: nothing goes
            view.transcript.add_notice(REFUSED_WHILE_VIEWING.format(name=view.name), NOTICE_WARN)
            self._give_back_to_view(view, text, images)
            return
        kind = view_state.send_kind(view)
        if kind == SEND_UNSUPPORTED:
            view.transcript.add_aside(NoticeBlock(UNSUPPORTED_LINE.format(name=view.name), one_line=True))
            self._give_back_to_view(view, text)
            return
        if kind == SEND_CONTINUE:
            view.transcript.add_user(text)
            view.turn_running = True
            self._request(
                "prompt.submit", {"session_id": view.watch_sid, "text": text}, lambda _result: None,
                lambda error: self._continue_refused(view, text, error),
                lambda seconds: self._continue_refused(view, text, {"message": f"no answer in {seconds:g} s"}),
                watch=True,
            )
            return
        block = view.transcript.add_steer(text, agent=view.name)
        if view.wire == WIRE_POLL:  # only a transcript read brings a steer's stored row back; stdio has none to match
            view.sent_steers.append(text)
            del view.sent_steers[:-view_state.SENT_STEERS_CAP]
        if kind == SEND_STEER:
            method, params = "subagent.steer", {"session_id": view.parent_sid, "subagent_id": view.subagent_id,
                                                "text": text}
        else:
            method, params = "session.steer", {"session_id": view.watch_sid, "text": text}
        self._request(
            method, params,
            lambda result: self._view_steered(view, block, result),
            lambda error: self._view_steered(view, block, {}, as_text(error.get("message")).strip().rstrip(".")),
            lambda seconds: self._view_steered(view, block, {}, f"no answer in {seconds:g} s"),
            steer=block, watch=True,
        )

    def _submit_dest(self) -> tuple[str, str]:
        """Where Enter sends what the composer holds, decided once, at Enter: the agent `s` picked (it wins), else the
        subagent on screen, else main (a tell row on screen takes it for main's or the asking child's turn)."""
        if self.agent_steer is not None:
            return (DEST_STEER, self.agent_steer)
        if self.viewing is not None and self.tell_draft is None:
            return (DEST_VIEW, self.viewing.subagent_id)
        return DEST_MAIN

    def _submit_to_child(
        self, dest: tuple[str, str], action: Any, images: Sequence[Any], steer: bool, now: bool,
    ) -> None:
        """Enter on a subagent destination (`_submit_dest`): the child's policy first (`_child_refuses`: the whole
        prompt refused, its text kept), then held behind this composer's own pastes still out (`App._hold_submit`,
        the destination kept with it), else sent (`_send_to_dest`). The `s` that picked it is spent once it goes."""
        if not action.text.strip():
            return
        owner = self._screen_owner()
        if self._child_refuses(dest, owner, action.text, action.shown, images):
            return
        if dest[0] == DEST_STEER:
            self.agent_steer = None
        if self._hold_submit(action, tuple(images), steer, now, dest=dest):
            return
        self._send_to_dest(dest, owner, action.text, action.shown, images)

    def _child_refuses(self, dest: tuple[str, str], owner: str, text: str, shown: str, images: Sequence[Any]) -> bool:
        """A child takes text alone: a slash command, a `!` line or any image refuses the whole prompt with one
        notice where it was typed, and the text goes back to that composer (`_give_back_to_owner`). True when
        refused."""
        seen = shown or text
        if not (images or seen.startswith("!") or seen.startswith("/")):
            return False
        kind, subagent_id = dest
        agent = self.roster.agents.get(subagent_id)
        name = agent.name if agent is not None else "that agent"
        notice = REFUSED_WHILE_VIEWING if kind == DEST_VIEW else REFUSED_FOR_STEER
        self._owner_transcript(owner).add_notice(notice.format(name=name), NOTICE_WARN)
        self._give_back_to_owner(owner, text, images, name)
        return True

    def _send_to_dest(self, dest: tuple[str, str], owner: str, text: str, shown: str, images: Sequence[Any]) -> None:
        """A child submit goes where Enter decided (`dest`), under the child's policy (`_child_refuses`): to the view
        of that agent while it is on screen (`_send_to_view`), to the agent `s` picked as its steer
        (`_steer_agent`); a view since left, or an agent gone, gives it back to the composer it was typed in, with a
        notice, never into main's queue."""
        if self._child_refuses(dest, owner, text, shown, images):
            return
        kind, subagent_id = dest
        if kind == DEST_STEER:
            self._steer_agent(subagent_id, text, owner)
        elif self.viewing is not None and self.viewing.subagent_id == subagent_id:
            self._send_to_view(text, shown, ())
        else:
            agent = self.roster.agents.get(subagent_id)
            name = agent.name if agent is not None else subagent_id
            if agent is not None:
                self.transcript.add_notice(VIEW_TEXT_KEPT.format(name=name), NOTICE_WARN)
            self._give_back_to_owner(owner, text, (), name)

    def _tell_child(self, watch: str, text: str, shown: str, images: Sequence[Any]) -> None:
        """What to tell a continued child instead of the approval it was denied: to that child's own session, the
        watch sid that asked, as main's tell goes into main's turn (`session.redirect` while its turn runs, a turn
        continued with `prompt.submit` once it ended); main's busy state plays no part. Refused or not taken, it
        goes back to that view's composer."""
        view = self.viewing if self.viewing is not None and self.viewing.watch_sid == watch else None
        if view is None:
            self.transcript.add_notice(TELL_CHILD_LEFT, NOTICE_WARN)
            self._give_back(text, images)
            return
        if self._child_refuses((DEST_VIEW, view.subagent_id), view.subagent_id, text, shown, images):
            return
        if not view.turn_running:
            self._send_to_view(text, shown, ())  # its turn ended: a continue on the watch sid
            return
        block = view.transcript.add_steer(text, agent=view.name)
        self._request(
            "session.redirect", {"session_id": watch, "text": text},
            lambda result: self._view_steered(view, block, {"status": contract.STEER_QUEUED} if as_text(
                result.get("status")) in (contract.STEER_REDIRECTED, contract.STEER_QUEUED) else result),
            lambda error: self._view_steered(view, block, {}, as_text(error.get("message")).strip().rstrip(".")),
            lambda seconds: self._view_steered(view, block, {}, f"no answer in {seconds:g} s"),
            steer=block, watch=True,
        )

    def _view_steered(self, view: SubagentView, block: SteerBlock, result: Mapping[str, Any], reason: str = "") -> bool:
        """Hermes' answer to a steer sent from the view: taken, or refused and its text back in the composer."""
        if as_text(result.get("status")) == contract.STEER_QUEUED:
            view.transcript.steer_answered(block, STEER_QUEUED)
            return True
        said = AGENT_STEER_REFUSED_BECAUSE.format(reason=reason) if reason else AGENT_STEER_REFUSED
        view.transcript.steer_answered(block, STEER_REFUSED, said)
        if block.text in view.sent_steers:
            view.sent_steers.remove(block.text)
        self._give_back_to_view(view, block.text)
        return True

    def _continue_refused(self, view: SubagentView, text: str, error: Mapping[str, Any]) -> bool:
        """A continue Hermes refused (4009 while the child still runs) or never answered: the turn is not running,
        one notice says so, and the text goes back where it was typed (`_give_back_to_view`); the next Enter decides
        steer or continue from the real state."""
        view.turn_running = False
        if error.get("code") == SESSION_BUSY:
            notice = STILL_RUNNING.format(name=view.name)
        else:
            reason = (as_text(error.get("message")) or "refused").strip().rstrip(".")
            notice = CONTINUE_REFUSED.format(name=view.name, reason=reason)
        view.transcript.add_notice(notice, NOTICE_WARN)
        self._give_back_to_view(view, text)
        return True

    def _open_agent_log(self, subagent_id: str) -> None:
        """One agent's log on the alternate screen, opened at its newest rows; nothing for an agent no longer held."""
        if subagent_id not in self.roster.agents:
            return
        self._cancel_view_open()  # the latest pick is this log: no open still out may show a view behind it
        self._open_pager("", [])
        self.log_agent = subagent_id
        self._refresh_agent_log(to_end=True)

    def _step_agent_log(self, step: int) -> None:
        """Left and Right in the log view: the agent before or after this one, stopping at either end."""
        ids = tuple(self.roster.agents)
        if self.log_agent not in ids:
            return
        self.log_agent = ids[min(max(ids.index(self.log_agent) + step, 0), len(ids) - 1)]
        if self.list_selected is not None:
            self.list_selected = self.log_agent  # leaving the log comes back to the row it shows
        node = next((key for key, agent in (self.tree_state.agents if self.tree_state else {}).items()
                     if agent == self.log_agent), None)
        if self.tree_selected is not None and node is not None:
            self.tree_selected = node
        self._refresh_agent_log(to_end=True)

    def _refresh_agent_log(self, to_end: bool = False) -> None:
        """Rebuild the open log from the roster; a view on its last page stays on it as rows arrive.

        An agent the roster no longer holds (a new turn began) keeps the rows
        last drawn.
        """
        agent = self.roster.agents.get(self.log_agent)
        if self.pager is None or agent is None:
            return
        cols, rows = self.size
        at_end = self.pager.top >= len(self.pager.lines) - self.pager.body_rows(rows)
        self.pager.title = f"{agent.name} · {AGENT_LOG_KEYS}"
        self.pager.lines = self.roster.log_lines(agent.subagent_id, cols, self.theme, self.clock())
        if to_end or at_end:
            self.pager.top = len(self.pager.lines)  # past the end: the pager shows the last full page

    def _tail_due_at(self) -> float | None:
        """When `_ask_tail_when_due` may next send a call, on the app's clock; None while it sends none."""
        agent = self.roster.agents.get(self.log_agent) if self.pager is not None else None
        if agent is None or agent.status != RUNNING or not self.sid:
            return None
        if self.tail_misses.get(agent.subagent_id, 0) >= TAIL_MISSES_BEFORE_STOP:
            return None
        if self.tail_asked_at is None:
            return self.clock()
        return self.tail_asked_at + (TAIL_ANSWER_SECONDS if self.tail_open else TAIL_POLL_SECONDS)

    def _ask_tail_when_due(self) -> None:
        """`subagent.tail` for the agent whose log is open, while it runs: at most one call every `TAIL_POLL_SECONDS`.

        The pace is the view's, not each agent's: the first call goes out as
        a log opens unless one went out less than `TAIL_POLL_SECONDS` before,
        and moving to another agent does not bring the next call forward.
        None goes out while the last has had no answer for less than
        `TAIL_ANSWER_SECONDS`, for an agent that is not running, for one whose
        last `TAIL_MISSES_BEFORE_STOP` answers had no tail and that sent no
        frame since, or without a session.
        """
        agent = self.roster.agents.get(self.log_agent) if self.pager is not None else None
        if agent is None or agent.status != RUNNING or not self.sid:
            return
        if self.tail_misses.get(agent.subagent_id, 0) >= TAIL_MISSES_BEFORE_STOP:
            return
        now = self.clock()
        if self.tail_asked_at is not None:
            since = now - self.tail_asked_at
            if since < TAIL_POLL_SECONDS or (self.tail_open and since < TAIL_ANSWER_SECONDS):
                return
        # A call still out timed out: forgetting it drops its answer (`_on_response` ignores an id not in `pending`).
        self._forget_tail_calls()
        self.tail_asked_at, self.tail_open = now, True
        sid, subagent_id = self.sid, agent.subagent_id
        self._request(
            "subagent.tail",
            {"session_id": sid, "subagent_id": subagent_id},
            lambda result: self._on_tail(sid, subagent_id, result),
            lambda error: self._on_tail(sid, subagent_id, {}),  # the log keeps what the events gave it
        )

    def _clear_roster(self) -> None:
        """Drop the agents and every piece of tail bookkeeping and pending action that names them, and the view's
        hold (`_held_view_rows`). The open dag run's lanes stay (`_open_dag_nodes`): their children outlive the turn
        that sent them, and the tree's rows under each node read them."""
        viewed = self.roster.agents.get(self.viewing.subagent_id) if self.viewing is not None else None
        self.roster.clear(self._open_dag_nodes())
        if viewed is not None and viewed.subagent_id not in self.roster.agents:
            self.roster.agents[viewed.subagent_id] = viewed  # the agent on screen stays listed until it is left (NB2)
        self.view_hold = None
        self._drop_agent_actions()
        self._prune_child_drafts()

    def _prune_kept_lanes(self) -> None:
        """Drop the lanes a new turn kept for a dag run (`_clear_roster`) once a payload shows that run over (its
        graph one summary line, `panels.dag_run_summary`): the payload the turn read was a stale one. A payload that
        shows no run (no session, a graph that lingered out of the HUD, one the HUD could not read) shows nothing
        over, so nothing goes. Only that run's lanes go, its superseded ones included; another run's stay."""
        payload = self.hud.payload if self.hud is not None else None
        if not isinstance(payload, Mapping) or payload.get("error") or not graph_is_dag(payload):
            return
        graph = payload["delegation_graph"]
        if not dag_run_summary(graph):
            return
        nodes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
        ids = (str(node.get("id")) for node in nodes if isinstance(node, Mapping))
        # By run, not by node: a kept lane whose node left the drawing (a superseded repair) belongs to the run too.
        runs = frozenset(node_id.rpartition(":")[0] for node_id in ids if node_id.startswith("d:"))
        self._forget_agents(self.roster.drop_kept(runs))

    def _brief_finished(self, agent: Agent) -> None:
        """Brief an agent its `subagent.complete` just finished in the transcript (`transcript.AgentDoneBlock`), with
        its time, its output tokens and what it said. A dag node's child is named by the node's role and id, as Claude
        Code names a teammate (`● build @notify finished`, the owner's pick of 2026-11-05): the role as the graph
        records it (none for a graph that records none), the id `@<id>` in a hue of its own, and the node's label on a
        row of its own under it (none when the label is empty or the id itself). Until the HUD's graph holds the node,
        the id is the one its goal's `[dag:<run>/<node>]` marker names (`Agent.dag_node`), with no role and its short
        title on the row under it. Any other agent is named by its short title, as the list names it, with no such
        row, no role and no `@`: Hermes' subagent frames carry no name to make a handle of (`subagents`). Held
        under what is live and written at the next block boundary (`Transcript.add_aside`), so it never splits a
        streaming reply or cuts off a running call."""
        payload = self.hud.payload if self.hud is not None else None
        handle = title = role = ""
        node_index: int | None = None
        if isinstance(payload, Mapping) and not payload.get("error") and graph_is_dag(payload):
            handle, title, role, node_index = bound_node(payload["delegation_graph"], self.roster, agent)
        if not handle and agent.dag_node:
            handle, title = agent.dag_node.rpartition(":")[2], short_title(agent.goal)
        if title.casefold() == handle.casefold():
            title = ""
        tokens = f"{TOKENS_MARK}{compact_count(agent.output_tokens)}" if agent.output_tokens else ""
        elapsed = agent.elapsed(self.clock())
        facts = tuple(fact for fact in (elapsed_text(elapsed) if elapsed >= 1 else "", tokens) if fact)  # no `0s`
        outcome = AGENT_OUTCOMES.get(agent.status, AGENT_FAILED)
        self.transcript.add_aside(AgentDoneBlock(handle or short_title(agent.goal) or agent.name, outcome, facts,
                                                 agent.reply, title=title, handle=bool(handle), role=role,
                                                 node_index=node_index))

    def _forget_agents(self, dropped: frozenset[str]) -> None:
        """Forget a pending `x`, a picked steer and the tail misses of the agents the roster just `dropped`."""
        if self.interrupt_armed in dropped:
            self.interrupt_armed = None
        if self.agent_steer in dropped:
            self.agent_steer = None
        for subagent_id in dropped:
            self.tail_misses.pop(subagent_id, None)
        self._prune_child_drafts()

    def _lose_roster(self) -> None:
        """The gateway exited: the agents stay listed as they were, those not finished marked interrupted, and every
        piece of tail bookkeeping and pending action that names them is dropped."""
        self.roster.lose_unfinished(self.clock())
        self._drop_agent_actions()

    def _drop_agent_actions(self) -> None:
        """Forget a pending `x`, a picked steer and the tail calls and timers: nothing may act on an agent now."""
        self.interrupt_armed = self.agent_steer = None
        self.tail_misses.clear()
        self._forget_tail_calls()  # an answer still on its way is for an agent the TUI no longer reads
        self.tail_asked_at, self.tail_open = None, False

    def _forget_tail_calls(self) -> None:
        """Drop the `subagent.tail` calls still waiting for an answer, here and in the client, so neither grows."""
        for request_id in [rid for rid, call in self.pending.items() if call.method == "subagent.tail"]:
            del self.pending[request_id]
            self.client.forget(request_id)

    def _on_tail(self, sid: str, subagent_id: str, result: Mapping[str, Any]) -> bool:
        """A `subagent.tail` answer: read only when Hermes has a tail, for an agent still running in this session.

        A tail that arrives after its agent finished would replace the reply
        its `subagent.complete` put in the log, so it is dropped. An answer
        without a tail (`available` anything but true, or an error) counts
        towards `TAIL_MISSES_BEFORE_STOP`. An answer to a call that timed out
        (`TAIL_ANSWER_SECONDS`) never reaches here: the call after it forgot it.
        """
        self.tail_open = False
        if result.get(contract.TAIL_AVAILABLE) is not True:
            self.tail_misses[subagent_id] = self.tail_misses.get(subagent_id, 0) + 1
            return True
        self.tail_misses.pop(subagent_id, None)
        agent = self.roster.agents.get(subagent_id)
        if sid == self.sid and agent is not None and agent.status == RUNNING:
            text, truncated = as_text(result.get(contract.TAIL_TEXT)), result.get(contract.TAIL_TRUNCATED) is True
            self.roster.ingest_tail(subagent_id, text, truncated)
        return True
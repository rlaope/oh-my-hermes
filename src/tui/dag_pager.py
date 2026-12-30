"""`/dag`: the conversation's delegation graph as boxes, full screen in the pager, live and keyboard-driven.

The pager reads the HUD's newest payload at every frame (`payload`), so a
node that starts, finishes or fails while it is open is drawn as it changes.
When the newest payload holds no active graph (it settled and aged out, or
the HUD stopped reading), the last drawing stays, under a line saying it is
not live and how long ago its payload was read (`read_at`, the HUD's own read
time; failing that, when the pager first drew that payload), never how long
ago it was last redrawn.
It draws what `panels.dag_page_lines` draws (the boxes, Dependencies, Node
details) at its own `Focus`: the highlighted node, the folded ones and
whether Node details are shown. A running node's box takes the dag-ulw aura
where it moves (`aura`, the phase the app's tick stands at), so the page is
drawn again each tick while one runs. Nothing it does is sent anywhere: no key
here reaches the gateway, a child or a chat.

Keys: Tab / n the next box, Shift-Tab / p the one before, in reading order
(frontier by frontier, left to right); Space / Enter fold or unfold the
highlighted box; d Node details on or off; e opens or closes selected-node
evidence, r rereads the current view; ↑↓ (j / k) a line, PageUp /
PageDown (b) a page, g / G either end. The graph opens on the first running
node, else the first box. h opens Runs; ↑↓, PageUp / PageDown, Home / End and the
wheel move its highlight, which the page follows, and Enter picks an exact run
from this conversation. The highlight stays on its run while the list changes
under it; when that run leaves the list the footer says so and Enter opens
nothing until a key picks another. Esc backs out of the picker or evidence, and
q closes the pager.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import time
from typing import TYPE_CHECKING, Any, ClassVar

from .dag_evidence import evidence, evidence_lines, selected_node
from .keys import CHAR, END, ENTER, ESCAPE, HOME, PAGE_DOWN, PAGE_UP, TAB, Key, Paste, list_nav_step
from .pager import Pager
from .panels import dag_page_lines
from .style import TRUECOLOR, Line, Span
from .theme import Theme
from .width import truncate_line

if TYPE_CHECKING:
    from .dag_evidence import StepEvidence
    from .dag_history import DagHistorySnapshot, DagRunPin

DAG_KEYS = "q Close  Tab/n next  Shift-Tab/p prev  Space/Enter fold  d Details  ↑↓ Scroll"
RUNNING_STATES = ("running", "stuck")
# A saved run's state (`dag_run.run_state`, or `unavailable`) in the Runs list. Only `done` takes the check mark.
RUN_GLYPHS = {"running": "●", "done": "✓", "paused": "▪", "needs_repair": "!", "stopped": "✗", "cancelled": "⊘",
              "unavailable": "?"}
EVIDENCE_REFRESH_SECONDS = 1.0


def _no_payload() -> Any:
    return None


def _no_read_time() -> float | None:
    return None


def _no_aura() -> int | None:
    return None


def _no_handoff(_node: str) -> str:
    return ""


def _same_session() -> bool:
    return True


@dataclass
class DagPager(Pager):
    FOOTER_ROWS: ClassVar[int] = 2
    SEARCHABLE: ClassVar[bool] = False

    lines: list[Line] = field(default_factory=list)
    payload: Callable[[], Any] = _no_payload
    read_at: Callable[[], float | None] = _no_read_time  # when the newest payload was read, on `clock`'s timeline
    depth: str = TRUECOLOR
    clock: Callable[[], float] = time.time
    aura: Callable[[], int | None] = _no_aura  # the dag-ulw aura's phase now, None where it does not move
    node: str = ""  # the highlighted box's node id; "" until the first frame picks one
    folded: frozenset[str] = frozenset()
    details: bool = True
    read_handoff: Callable[[str], str] = _no_handoff
    same_session: Callable[[], bool] = _same_session
    history_enabled: bool = False
    on_select_pin: Callable[[DagRunPin | None], None] | None = None
    on_refresh_history: Callable[[], None] | None = None
    read_handoff_for_pin: Callable[[str, str], str] | None = None
    read_step_evidence: Callable[[str], StepEvidence | None] | None = None
    read_step_evidence_for_pin: Callable[[str, str], StepEvidence | None] | None = None
    initial_evidence: bool = False
    monotonic_clock: Callable[[], float] = time.monotonic
    evidence_refresh_seconds: float = EVIDENCE_REFRESH_SECONDS
    _evidence: bool = field(default=False, init=False)
    _direct_evidence: bool = field(default=False, init=False, repr=False, compare=False)
    _evidence_key: tuple[str, str, float | None] | None = field(default=None, init=False)
    _evidence_read_at: float | None = field(default=None, init=False, repr=False, compare=False)
    _handoff: str = field(default="", init=False)
    _step_evidence: StepEvidence | None = field(default=None, init=False, repr=False, compare=False)
    _evidence_frame: tuple[Any, ...] | None = field(default=None, init=False)
    _graph_top: int = field(default=0, init=False)
    _picker: bool = field(default=False, init=False, repr=False, compare=False)
    # The highlighted run, (kind, pin) as `_picker_items` lists it; None until the first listed one takes it.
    _picker_pick: tuple[str, DagRunPin | None] | None = field(default=None, init=False, repr=False, compare=False)
    _picker_index: int = field(default=0, init=False, repr=False, compare=False)  # where it was last listed
    _runs: tuple[dict[str, Any], ...] = field(default=(), init=False, repr=False, compare=False)
    _runs_truncated: bool = field(default=False, init=False, repr=False, compare=False)
    _history_status: str = field(default="", init=False, repr=False, compare=False)
    _history_error: str = field(default="", init=False, repr=False, compare=False)
    _pinned: DagRunPin | None = field(default=None, init=False, repr=False, compare=False)
    _user_pinned: bool = field(default=False, init=False, repr=False, compare=False)
    _prefer_live: bool = field(default=False, init=False, repr=False, compare=False)
    _saved_graph: dict[str, Any] | None = field(default=None, init=False, repr=False, compare=False)
    _saved_pin: DagRunPin | None = field(default=None, init=False, repr=False, compare=False)
    _saved_read_at: float | None = field(default=None, init=False, repr=False, compare=False)
    _saved_last_seen: tuple[dict[str, Any], DagRunPin, float, str] | None = field(
        default=None, init=False, repr=False, compare=False)
    _saved_missing: tuple[DagRunPin | None, str] | None = field(default=None, init=False, repr=False, compare=False)
    # The boxes of the last drawing, (node id, first line, last line) in reading order, and what it was drawn for.
    _boxes: tuple[tuple[str, int, int], ...] = field(default=(), init=False, repr=False, compare=False)
    _drawn: tuple[Any, ...] | None = field(default=None, init=False, repr=False, compare=False)
    # The last drawing of an active graph, when its payload was read, that payload, and the aura phase it was drawn
    # at: kept once the graph is gone.
    _live: tuple[list[Line], tuple[tuple[str, int, int], ...], float, Any, int | None] | None = field(
        default=None, init=False, repr=False, compare=False)
    _follow: bool = field(default=True, init=False, repr=False, compare=False)  # scroll to the highlight next frame

    def __post_init__(self) -> None:
        if self.initial_evidence and self.node:
            self._evidence = True
            self._direct_evidence = True

    def take_history(self, snapshot: DagHistorySnapshot) -> bool:
        """Apply a history snapshot if it still matches current session and pin."""
        from .dag_history import pins_match

        if not self.same_session():
            return False
        if self._user_pinned and self._pinned is not None:
            if snapshot.requested_pin != self._pinned and not pins_match(snapshot.resolved_pin, self._pinned):
                return False
        self._runs = snapshot.runs
        self._runs_truncated = snapshot.truncated
        self._history_status = snapshot.status
        self._history_error = snapshot.error
        if snapshot.status == "ok" and snapshot.graph is not None and snapshot.resolved_pin is not None:
            if not self._user_pinned and self._pinned is None and not self._prefer_live:
                self._pinned = snapshot.resolved_pin
            self._saved_graph = snapshot.graph
            self._saved_pin = snapshot.resolved_pin
            self._saved_read_at = snapshot.read_at
            self._saved_last_seen = (snapshot.graph, snapshot.resolved_pin, snapshot.read_at, "")
            self._saved_missing = None
            self._drawn = None
        elif snapshot.status == "unavailable":
            if (
                self._saved_last_seen is not None
                and self._pinned is not None
                and pins_match(self._saved_last_seen[1], self._pinned)
                and (snapshot.requested_pin is None or snapshot.requested_pin == self._pinned)
            ):
                kept_graph, kept_pin, kept_at, _ = self._saved_last_seen
                self._saved_last_seen = (kept_graph, kept_pin, kept_at, snapshot.error or "unavailable")
                self._saved_graph = None
                self._saved_missing = None
            else:
                self._saved_graph = None
                self._saved_last_seen = None
                self._saved_missing = (self._pinned, snapshot.error or "unavailable")
            self._drawn = None
        elif snapshot.status == "missing":
            self._saved_graph = None
            self._saved_last_seen = None
            self._saved_missing = (self._pinned, snapshot.error or "not_found")
            self._drawn = None
        elif snapshot.status == "empty":
            self._saved_graph = None
            self._saved_last_seen = None
            self._saved_missing = None
            self._drawn = None
        return True

    def nothing_to_show(self) -> bool:
        """True while the pager holds no live graph, no saved or last-seen run, no pin and no open picker: what an
        empty history leaves, which `/dag` reports in one line instead of an empty full screen."""
        hud = self.payload()
        graph = hud.get("delegation_graph") if isinstance(hud, Mapping) else None
        live = isinstance(graph, Mapping) and graph.get("status") in ("active", "settled")
        return not (live or self._live is not None or self._picker or self._evidence or self._user_pinned
                    or self._runs or self._saved_graph is not None or self._saved_last_seen is not None)

    def _has_runs_picker(self) -> bool:
        return bool(self._runs) or self.history_enabled

    def _picker_items(self) -> list[tuple[str, DagRunPin | None, Any]]:
        from .dag_history import pin_from_graph, pin_from_run

        items: list[tuple[str, DagRunPin | None, Any]] = []
        hud = self.payload()
        hud_graph = hud.get("delegation_graph") if isinstance(hud, Mapping) else None
        if isinstance(hud_graph, Mapping) and hud_graph.get("status") in ("active", "settled"):
            items.append(("live", pin_from_graph(hud_graph), hud_graph))
        for run in self._runs:
            pin = pin_from_run(run)
            if pin is not None:  # a run with no identity cannot be opened
                items.append(("run", pin, run))
        return items

    def _picker_at(self, items: list[tuple[str, DagRunPin | None, Any]]) -> int | None:
        """Where the highlighted run is listed now; None when it is not, never another run in its place."""
        from .dag_history import pins_match

        if not items:
            return None
        if self._picker_pick is None:
            self._picker_pick = items[0][:2]
        kind, pin = self._picker_pick
        same = [at for at, (_kind, other, _data) in enumerate(items) if other == pin or pins_match(other, pin)]
        if not same:
            self._picker_index = min(self._picker_index, len(items))
            return None
        # A run can be both live and saved: its own row first, else the other one.
        self._picker_index = next((at for at in same if items[at][0] == kind), same[0])
        self._picker_pick = items[self._picker_index][:2]
        return self._picker_index

    def _scroll(self, step: int, rows: int) -> None:
        """Scroll the page; in Runs, move the highlight instead (`Pager` sends the wheel here too)."""
        if not self._picker:
            super()._scroll(step, rows)
            return
        items = self._picker_items()
        if not items:
            return
        at = self._picker_at(items)
        if at is None:  # from the gap it left: down takes the run now in its place, up the one above
            at = self._picker_index - (step > 0)
        self._picker_index = min(max(at + step, 0), len(items) - 1)
        self._picker_pick = items[self._picker_index][:2]

    def _open_picker(self) -> None:
        self._picker = True
        self._graph_top = self.top
        items = self._picker_items()
        self._picker_index = 0
        self._picker_pick = ("run", self._pinned) if self._user_pinned and self._pinned is not None else None
        if items and self._picker_at(items) is None:
            self._picker_pick = None
        self._drawn = None
        self.clear_selection()

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        """One key; False when the person left. Moves the highlight, folds, switches Node details, or scrolls."""
        if not isinstance(event, Key):
            return True
        char = event.char if event.name == CHAR and not event.ctrl and not event.alt else ""
        ctrl_char = event.char if event.name == CHAR and event.ctrl and not event.alt else ""
        if self._picker:
            return self._handle_picker_key(event, char, rows)
        if event.name == ESCAPE:
            if self._evidence:
                if self._direct_evidence:
                    return False
                self._toggle_evidence()
                return True
            return False
        if char == "q":
            return False
        if not self._evidence and char == "h" and self._has_runs_picker():
            self._open_picker()
        elif not self._evidence and char == "r" and self.on_refresh_history is not None:
            self.on_refresh_history()
        elif char == "e":
            self._toggle_evidence()
        elif self._evidence and char == "r":
            self._evidence_key = None
        elif not self._evidence and ((event.name == TAB and not event.shift) or char == "n"):
            self._step(1)
        elif not self._evidence and ((event.name == TAB and event.shift) or char == "p"):
            self._step(-1)
        elif not self._evidence and (event.name == ENTER or char == " "):
            if self.node:
                self.folded = self.folded ^ {self.node}
                self._follow = True
        elif not self._evidence and char == "d":
            self.details = not self.details
        elif list_nav_step(event) == 1 or char == "j":
            self._scroll(1, rows)
        elif list_nav_step(event) == -1 or char == "k":
            self._scroll(-1, rows)
        elif ctrl_char == "d":
            self._scroll(max(self.body_rows(rows) // 2, 1), rows)
        elif ctrl_char == "u":
            self._scroll(-max(self.body_rows(rows) // 2, 1), rows)
        elif event.name == PAGE_DOWN or ctrl_char == "f":
            self._scroll(self.body_rows(rows), rows)
        elif event.name == PAGE_UP or char == "b" or ctrl_char == "b":
            self._scroll(-self.body_rows(rows), rows)
        elif event.name == HOME or char == "g":
            self._scroll_to_end(False, rows)
        elif event.name == END or char == "G":
            self._scroll_to_end(True, rows)
        return True

    def _handle_picker_key(self, event: Key, char: str, rows: int) -> bool:
        if char == "q":
            return False
        if event.name == ESCAPE:
            self._picker = False
            self.top = self._graph_top
            self._drawn = None
            self.clear_selection()
            return True
        items = self._picker_items()
        nav = list_nav_step(event)
        if nav == 1 or char in ("j", "n"):
            self._scroll(1, rows)
        elif nav == -1 or char in ("k", "p"):
            self._scroll(-1, rows)
        elif event.name in (PAGE_DOWN, PAGE_UP):
            self._scroll(self.body_rows(rows) * (1 if event.name == PAGE_DOWN else -1), rows)
        elif event.name in (HOME, END):
            self._scroll(len(items) * (1 if event.name == END else -1), rows)
        elif char == "r" and self.on_refresh_history is not None:
            self.on_refresh_history()
        elif event.name == ENTER or char == " ":
            from .dag_history import pins_match

            at = self._picker_at(items)
            if at is not None:
                kind, pin, _data = items[at]
                if kind == "live":
                    self._prefer_live = True
                    self._user_pinned = False
                    self._pinned = None
                    self._saved_missing = None
                    self._picker = False
                    self._drawn = None
                    self.top = 0
                    if self.on_select_pin is not None:
                        self.on_select_pin(None)
                elif pin is not None:
                    self._prefer_live = False
                    self._user_pinned = True
                    self._pinned = pin
                    if not pins_match(self._saved_pin, pin):
                        self._saved_graph = None
                        self._saved_pin = None
                        self.node = ""
                        self._boxes = ()
                    if self._saved_last_seen is not None and not pins_match(self._saved_last_seen[1], pin):
                        self._saved_last_seen = None
                    self._saved_missing = None
                    self._picker = False
                    self._drawn = None
                    self.top = 0
                    if self.on_select_pin is not None:
                        self.on_select_pin(pin)
            self.clear_selection()
        return True

    def _active_payload_and_owner(self) -> tuple[Any, str, bool]:
        """Return `(payload, owner_session_id, is_saved)` for the currently displayed view."""
        from .dag_history import pin_from_graph, pins_match

        hud_payload = self.payload()
        hud_graph = hud_payload.get("delegation_graph") if isinstance(hud_payload, Mapping) else None
        hud_active = (
            isinstance(hud_graph, Mapping)
            and hud_graph.get("status") in ("active", "settled")
        )
        if self._prefer_live:
            owner = str(hud_graph.get("owner_session_id") or "") if isinstance(hud_graph, Mapping) else ""
            return hud_payload, owner, False
        if self._user_pinned and self._pinned is not None:
            hud_pin = pin_from_graph(hud_graph) if isinstance(hud_graph, Mapping) else None
            if hud_active and hud_pin is not None and pins_match(hud_pin, self._pinned) and self.same_session():
                return hud_payload, self._pinned.owner_session_id, False
            if self._saved_missing is not None and self._saved_missing[0] == self._pinned:
                return None, "", False
            if self._saved_graph is not None and pins_match(self._saved_pin, self._pinned):
                return {"delegation_graph": self._saved_graph}, self._pinned.owner_session_id, True
            if self._saved_last_seen is not None and pins_match(self._saved_last_seen[1], self._pinned):
                return {"delegation_graph": self._saved_last_seen[0]}, self._pinned.owner_session_id, True
            return None, "", False
        if hud_active:
            owner = str(hud_graph.get("owner_session_id") or "") if isinstance(hud_graph, Mapping) else ""
            return hud_payload, owner, False
        if self._saved_missing is not None:
            return None, "", False
        if self._saved_graph is not None and self._saved_pin is not None:
            return {"delegation_graph": self._saved_graph}, self._saved_pin.owner_session_id, True
        if self._saved_last_seen is not None:
            return {"delegation_graph": self._saved_last_seen[0]}, self._saved_last_seen[1].owner_session_id, True
        return hud_payload, "", False

    @staticmethod
    def _allow_settled_payload(active_payload: Any, is_saved: bool) -> bool:
        if is_saved:
            return True
        graph = active_payload.get("delegation_graph") if isinstance(active_payload, Mapping) else None
        return isinstance(graph, Mapping) and graph.get("status") == "settled"

    def _toggle_evidence(self) -> None:
        if self._evidence:
            self._evidence = False
            self._direct_evidence = False
            self.top = self._graph_top
            self._drawn = None
            self._handoff, self._step_evidence, self._evidence_key, self._evidence_frame = "", None, None, None
            self._evidence_read_at = None
        else:
            active_payload, _owner, is_saved = self._active_payload_and_owner()
            allow_settled = self._allow_settled_payload(active_payload, is_saved)
            if self.same_session() and selected_node(active_payload, self.node, allow_settled=allow_settled) is not None:
                self._graph_top = self.top
                self._evidence = True
                self._direct_evidence = False
                self.top = 0
        self.clear_selection()

    def _step(self, step: int) -> None:
        order = [node_id for node_id, _top, _bottom in self._boxes]
        if not order:
            return
        at = order.index(self.node) if self.node in order else -step
        self.node = order[(at + step) % len(order)]
        self._follow = True

    def _page(self, cols: int, rows: int, theme: Theme) -> tuple[list[Line], str]:
        if self._picker:
            items = self._picker_items()
            at = self._picker_at(items)
            self._draw_picker(items, at, cols, theme)
            if items:
                row = self._picker_index + 1  # under the header, which the first run brings back
                self.top = max(min(self.top, row if row > 1 else 0), row - self.body_rows(rows) + 1)
            shown, _rows = super()._page(cols, rows, theme)
            position = f"{0 if at is None else at + 1}/{len(items)}"
            if items and at is None and self._picker_pick is not None:
                pin = self._picker_pick[1]
                position += f" · no longer listed: {pin.run_id if pin is not None else 'live run'}"
            return shown, position
        if self._evidence:
            self._draw_evidence(cols, theme)
            return super()._page(cols, rows, theme)
        self._draw(cols, theme)
        if self._follow:
            self._follow = False
            box = next(((top, bottom) for node_id, top, bottom in self._boxes if node_id == self.node), None)
            if box is not None:
                body = self.body_rows(rows)
                if box[0] < self.top:
                    self.top = box[0]
                elif box[1] >= self.top + body:
                    self.top = min(box[0], box[1] - body + 1)
        return super()._page(cols, rows, theme)

    def evidence_due_at(self) -> float | None:
        """Monotonic deadline for the next bounded evidence reread; None when evidence is closed or invalid."""
        if not self._evidence or self._picker or self.evidence_refresh_seconds <= 0 or not self.same_session():
            return None
        active_payload, _owner, is_saved = self._active_payload_and_owner()
        allow_settled = self._allow_settled_payload(active_payload, is_saved)
        if selected_node(active_payload, self.node, allow_settled=allow_settled) is None:
            return None
        if self._evidence_read_at is None:
            return self.monotonic_clock()
        return self._evidence_read_at + self.evidence_refresh_seconds

    def evidence_due(self) -> bool:
        """True when an open, valid evidence view has reached its monotonic reread deadline."""
        due_at = self.evidence_due_at()
        return due_at is not None and self.monotonic_clock() >= due_at

    def _draw_evidence(self, cols: int, theme: Theme) -> None:
        active_payload, owner, is_saved = self._active_payload_and_owner()
        allow_settled = self._allow_settled_payload(active_payload, is_saved)
        node = selected_node(active_payload, self.node, allow_settled=allow_settled) if self.same_session() else None
        if node is None:
            self._handoff, self._step_evidence, self._evidence_key, self._evidence_frame = "", None, None, None
            self._evidence_read_at = None
            self.lines = [(Span("Evidence unavailable · node is no longer in the current session graph", theme.muted),)]
            return
        stamp = self._saved_read_at if is_saved else self.read_at()
        key = (self.node, owner, stamp)
        now = self.monotonic_clock()
        timer_due = (
            self.evidence_refresh_seconds > 0
            and (self._evidence_read_at is None or now - self._evidence_read_at >= self.evidence_refresh_seconds)
        )
        if self._evidence_key != key or timer_due:
            step: StepEvidence | None = None
            if owner and self.read_step_evidence_for_pin is not None:
                step = self.read_step_evidence_for_pin(self.node, owner)
            elif self.read_step_evidence is not None:
                step = self.read_step_evidence(self.node)
            if step is not None:
                handoff = step.handoff
            elif owner and self.read_handoff_for_pin is not None:
                handoff = self.read_handoff_for_pin(self.node, owner)
            else:
                handoff = self.read_handoff(self.node)
            self._handoff, self._step_evidence, self._evidence_key = handoff, step, key
            self._evidence_read_at = now
        frame = (node, self._handoff, self._step_evidence, cols, theme)
        if self._evidence_frame != frame:
            self.lines = evidence_lines(*evidence(node, self._handoff, step=self._step_evidence), cols, theme)
            self._evidence_frame = frame

    def _draw_picker(
        self, items: list[tuple[str, DagRunPin | None, Any]], at: int | None, cols: int, theme: Theme
    ) -> None:
        from ..plugin_bundle.omh.hud_text import elapsed_text
        from .dag_history import pins_match

        lines: list[Line] = []
        if not items:
            if self._history_status == "empty":
                lines.append((Span("Empty · no saved DAG runs in this conversation", theme.muted),))
            elif self._history_status == "unavailable":
                lines.append((Span(f"Unavailable · {self._history_error or 'cannot read history'}", theme.muted),))
            else:
                lines.append((Span("Reading saved runs…", theme.muted),))
            self.lines = lines
            return
        header = f"Runs · {len(self._runs)} saved" + (" (truncated)" if self._runs_truncated else "")
        lines.append((Span(header, theme.muted),))
        now = self.clock()
        for idx, (kind, pin, data) in enumerate(items):
            selected = idx == at
            pointer = "> " if selected else "  "
            style = theme.menu_current if selected else theme.menu
            if kind == "live":
                name = str(data.get("name") or data.get("dag_run") or "ad-hoc")
                text = f"{pointer}[Live] {name}"
            else:
                pruned = bool(data.get("ledger_pruned"))
                state = str(data.get("state") or "settled")
                glyph = RUN_GLYPHS.get(state, "·")
                tag = f"[{state.replace('_', ' ')}]"
                if pruned:
                    tag += " [pruned >24h]"
                name = str(data.get("name") or data.get("run") or "")
                run_id = str(data.get("run") or "")
                owner = str(data.get("owner_session_id") or "")
                updated = float(data.get("updated_at") or 0.0)
                age = f"{elapsed_text(max(0.0, now - updated))} ago" if updated > 0 else ""
                nodes = int(data.get("nodes") or 0)
                pinned_mark = " *" if self._user_pinned and pins_match(pin, self._pinned) else ""
                # State and age lead: a long or wide (CJK) name is what the cut takes, never the state.
                text = f"{pointer}{glyph} {tag} · {age}{pinned_mark} · {name} ({run_id}) · {nodes}n · {owner[:16]}"
            lines.append(truncate_line((Span(text, style),), max(1, cols)))
        self.lines = lines

    def _draw(self, cols: int, theme: Theme) -> None:
        """Draw the current live, saved, last-seen, unavailable, or empty DAG view."""
        from ..plugin_bundle.omh.delegation_view import Focus
        from ..plugin_bundle.omh.hud_text import elapsed_text
        from .dag_history import pins_match

        active_payload, owner, is_saved = self._active_payload_and_owner()
        if is_saved and active_payload is not None:
            saved_graph = active_payload.get("delegation_graph", {})
            run_id = str(saved_graph.get("dag_run") or "")
            # Saved / Last seen views never animate a live aura spinner.
            phase = None
            is_last_seen = (
                self._saved_last_seen is not None
                and self._saved_graph is None
                and pins_match(self._saved_last_seen[1], self._pinned or self._saved_last_seen[1])
            )
            if is_last_seen and self._saved_last_seen is not None:
                read_at = self._saved_last_seen[2]
                reason = self._saved_last_seen[3]
                age = elapsed_text(max(0.0, self.clock() - read_at))
                banner = f"Last seen · {run_id} · last update {age} ago" + (f" ({reason})" if reason else "")
                lines, boxes = self._render_graph_lines(active_payload, cols, theme, Focus, None)
                self.lines = [(Span(banner, theme.muted),), *lines]
                self._boxes = tuple((node_id, top + 1, bottom + 1) for node_id, top, bottom in boxes)
                self._drawn = None
                return
            focus = ("saved", run_id, owner, cols, theme, self.depth, self.node, self.folded, self.details)
            if self._drawn is not None and self._drawn[0] is saved_graph and self._drawn[1:] == focus:
                return
            lines, boxes = self._render_graph_lines(active_payload, cols, theme, Focus, phase)
            pruned_note = " · ledger pruned >24h" if (
                bool(saved_graph.get("ledger_pruned"))
                or any(
                    isinstance(n, Mapping) and "pruned" in str(n.get("status") or "").lower()
                    for n in (saved_graph.get("nodes") or [])
                )
            ) else ""
            banner = f"Saved run · {run_id} · {owner}{pruned_note}"
            self.lines = [(Span(banner, theme.muted),), *lines]
            self._boxes = tuple((node_id, top + 1, bottom + 1) for node_id, top, bottom in boxes)
            self._drawn = (saved_graph, *focus)
            return

        if self._saved_missing is not None and not self._prefer_live:
            pin, reason = self._saved_missing
            label = pin.run_id if pin is not None else "run"
            self.lines = [(Span(f"Unavailable · pinned {label} ({reason})", theme.muted),)]
            self._boxes = ()
            self._drawn = None
            return

        if self._user_pinned and self._pinned is not None and not self._prefer_live and active_payload is None:
            self.lines = [(Span(f"Reading pinned run {self._pinned.run_id}…", theme.muted),)]
            self._boxes = ()
            self._drawn = None
            return

        payload = self.payload()
        # Only a running box takes the aura: a graph with none is drawn once, not every tick.
        phase = self.aura() if _running(payload) else None
        focus = (cols, theme, self.depth, self.node, self.folded, self.details, phase)
        if self._drawn is not None and self._drawn[0] is payload and self._drawn[1:] == focus:
            return
        drawn = dag_page_lines(payload, cols, theme, self.depth, Focus(self.node, self.folded, self.details), phase)
        if drawn is None:
            if self._live is not None and (not self.history_enabled or self._prefer_live or not self._runs):
                lines, boxes, read_at, last, painted = self._live
                still = None if painted is None else dag_page_lines(
                    last, cols, theme, self.depth, Focus(self.node, self.folded, self.details))
                if still is not None:  # nothing runs on a page that is not live: its boxes stand still
                    lines, boxes = still[0], tuple(still[1].boxes)
                    self._live = (lines, boxes, read_at, last, None)
                note = f"not live · last update {elapsed_text(self.clock() - read_at)} ago"
                self.lines = [(Span(note, theme.muted),), *lines]
                self._boxes = tuple((node_id, top + 1, bottom + 1) for node_id, top, bottom in boxes)
                self._drawn = None  # the note's age moves with the clock: drawn again every frame
                return
            if self.history_enabled:
                if self._history_status == "empty":
                    self.lines = [(Span("Empty · no saved DAG runs in this conversation", theme.muted),)]
                elif self._history_status == "unavailable":
                    self.lines = [(Span(f"Unavailable · {self._history_error or 'cannot read history'}", theme.muted),)]
                else:
                    self.lines = [(Span("Reading saved runs…", theme.muted),)]
                self._boxes = ()
                self._drawn = None
                return
            hud_graph = payload.get("delegation_graph") if isinstance(payload, Mapping) else None
            if isinstance(hud_graph, Mapping) and hud_graph.get("status") == "settled" and hud_graph.get("nodes"):
                lines, boxes = self._render_graph_lines(payload, cols, theme, Focus, None)
                if lines:
                    self.lines, self._boxes = lines, boxes
                    self._drawn = (payload, cols, theme, self.depth, self.node, self.folded, self.details, None)
                    return
            self.lines = [(Span("Graph unavailable · no active delegation graph", theme.muted),)]
            self._boxes = ()
            self._drawn = None
            return
        lines, view = drawn
        boxes = tuple(view.boxes)
        ids = [node_id for node_id, _top, _bottom in boxes]
        if boxes and self.node not in ids:
            # The first frame, or the highlighted node left the graph: the first running node, else the first box.
            running = [node_id for node_id in ids if _state(payload, node_id) in RUNNING_STATES]
            self.node = (running or ids)[0]
            self._follow = True
            lines, view = dag_page_lines(payload, cols, theme, self.depth, Focus(self.node, self.folded, self.details),
                                         phase)
            boxes = tuple(view.boxes)
        self.lines, self._boxes = lines, boxes
        self._drawn = (payload, cols, theme, self.depth, self.node, self.folded, self.details, phase)
        # A redraw of the same payload (a key, a resize) keeps its read time: the note says how old the data is.
        if self._live is not None and self._live[3] is payload:
            read_at = self._live[2]
        else:
            stamp = self.read_at()
            read_at = stamp if isinstance(stamp, (int, float)) else self.clock()
        self._live = (lines, boxes, read_at, payload, phase)

    def _render_graph_lines(
        self, payload: Any, cols: int, theme: Theme, focus_cls: Any, phase: int | None
    ) -> tuple[list[Line], tuple[tuple[str, int, int], ...]]:
        render_payload = payload
        graph = payload.get("delegation_graph") if isinstance(payload, Mapping) else None
        if isinstance(graph, Mapping) and graph.get("status") == "settled" and graph.get("nodes"):
            render_payload = {**payload, "delegation_graph": {**graph, "status": "active"}}
        drawn = dag_page_lines(
            render_payload, cols, theme, self.depth, focus_cls(self.node, self.folded, self.details), phase
        )
        if drawn is None:
            return [], ()
        lines, view = drawn
        boxes = tuple(view.boxes)
        ids = [node_id for node_id, _top, _bottom in boxes]
        if boxes and self.node not in ids:
            running = [node_id for node_id in ids if _state(payload, node_id) in RUNNING_STATES]
            self.node = (running or ids)[0]
            self._follow = True
            drawn2 = dag_page_lines(
                render_payload, cols, theme, self.depth, focus_cls(self.node, self.folded, self.details), phase
            )
            if drawn2 is not None:
                lines, view = drawn2
                boxes = tuple(view.boxes)
        return lines, boxes

    def footer(self, position: str, theme: Theme) -> list[Line]:
        """The keys, then the title and the rows the page shows (in Runs, the highlighted run's place)."""
        if self._picker:
            keys = "q Close  Enter Select  Esc Back  ↑↓ Move  r Refresh  PgUp/PgDn Page  Home/End"
            return [(Span(f" {keys} ", theme.status),), (Span(f" dag runs · {position} ", theme.status),)]
        if self._evidence:
            keys = (
                "q Close  Esc Back  e Graph  r Refresh  ↑↓ Scroll"
                if self._direct_evidence
                else "q Close  e Graph  r Refresh  ↑↓ Scroll"
            )
            title = "node evidence"
        else:
            keys, title = DAG_KEYS, self.title
            active_payload, _owner, is_saved = self._active_payload_and_owner()
            allow_settled = self._allow_settled_payload(active_payload, is_saved)
            if self.same_session() and selected_node(active_payload, self.node, allow_settled=allow_settled) is not None:
                keys = "e Evidence  " + keys
            if self._has_runs_picker():
                keys = "h Runs  " + keys
        return [(Span(f" {keys} ", theme.status),), (Span(f" {title} · rows {position} ", theme.status),)]


def _running(payload: Any) -> bool:
    graph = payload.get("delegation_graph") if isinstance(payload, Mapping) else None
    nodes = graph.get("nodes") if isinstance(graph, Mapping) else None
    nodes = nodes if isinstance(nodes, list) else []
    return any(isinstance(node, Mapping) and node.get("state") == "running" for node in nodes)


def _state(payload: Any, node_id: str) -> str:
    graph = payload.get("delegation_graph") if isinstance(payload, Mapping) else None
    nodes = graph.get("nodes") if isinstance(graph, Mapping) else None
    for node in nodes if isinstance(nodes, list) else []:
        if isinstance(node, Mapping) and node.get("id") == node_id:
            return str(node.get("state"))
    return ""

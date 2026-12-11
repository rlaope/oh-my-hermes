"""Kanban focus and ticket controls in the chat screen’s activity strip."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from queue import Empty, SimpleQueue
from threading import Thread

from .composer import Composer
from .kanban_actions import ASSIGN, MODEL, Action, BOARD_LIMIT, INPUT_LIMIT, IO_ERRORS, KanbanClient, KanbanError
from .kanban_actions import RefreshRequired, Ticket, TicketRef, actions
from .keys import CHAR, END, ENTER, ESCAPE, HOME, LEFT, PAGE_DOWN, PAGE_UP, TAB, Key, Paste, list_nav_step
from .markdown import clean_text
from .style import Line, Span, Style
from .theme import Theme
from .width import truncate_line, wrap_line


def _line(text: str, style: Style) -> Line:
    return (Span(clean_text(text), style),)


@dataclass(frozen=True)
class _Board:
    board: str
    tickets: list[Ticket]


def activity_ticket(row: Mapping[str, object]) -> Ticket | None:
    if row.get("lane_backend") != "kanban":
        return None
    try:
        ref = TicketRef(str(row.get("board", "")), str(row.get("full_task_id", "")))
    except KanbanError:
        return None
    raw_status = row.get("verification_status", "")
    raw_sha = row.get("verified_commit_sha", "")
    return Ticket(
        ref,
        str(row.get("action", "")),
        str(row.get("native_status", "")),
        str(row.get("assignee", "")),
        verification_status=str(raw_status) if raw_status is not None else "",
        verified_commit_sha=str(raw_sha) if raw_sha is not None else "",
    )


def activity_tickets(rows: Sequence[Mapping[str, object]]) -> list[Ticket]:
    return [ticket for row in rows if (ticket := activity_ticket(row)) is not None]


class KanbanView:
    def __init__(self, client: KanbanClient, wake: Callable[[], None], tickets: Sequence[Ticket] = (),
                 *, needs_you: bool = False, activity: bool = False) -> None:
        self.activity = activity
        self.top = 0
        self.client, self.wake = client, wake
        self.board = tickets[0].ref.board if tickets else ""
        self.tickets = list(tickets)
        self.tab = "needs" if needs_you else "board"
        self.index = self.first = self.action_index = 0
        self.page = "list"
        self.details_top = 0
        self.tab_positions: dict[str, Ticket] = {}
        self.actions_back = "list"
        self.details_size = 0
        self.selected: Ticket | None = None
        self.form: Composer | None = None
        self.action: Action | None = None
        self.profile_index = 0
        self.refresh_required = False
        self.problem = self.message = ""
        self.pending = ""
        self.results: SimpleQueue = SimpleQueue()
        if not tickets:
            self._load()

    @property
    def writing(self) -> bool:
        return self.pending == "write"

    def _work(self, kind: str, call: Callable) -> None:
        self.pending = kind
        self.problem = ""
        self.refresh_required = False
        results = self.results

        def run() -> None:
            try:
                value = call()
            except (*IO_ERRORS, ValueError, TypeError, KeyError) as error:
                if isinstance(error, KanbanError):
                    value = error
                elif kind == "write":
                    value = RefreshRequired("Could not complete the Hermes Kanban action. Refresh before retrying.")
                else:
                    value = KanbanError("Could not read Hermes Kanban. Try refreshing.")
            results.put((kind, value))
            self.wake()

        Thread(target=run, name="omh-kanban", daemon=True).start()

    def _load(self) -> None:
        pinned = self.board

        def load() -> _Board:
            board = pinned or self.client.board()
            return _Board(board, self.client.list(board))

        self._work("list", load)

    def _visible(self) -> list[Ticket]:
        if self.tab == "needs":
            return [ticket for ticket in self.tickets if ticket.needs_you]
        return self.tickets

    def _keep_selection(self, old: Ticket | None) -> None:
        shown = self._visible()
        self.index = next((i for i, item in enumerate(shown) if old and item.ref == old.ref),
                          min(self.index, max(0, len(shown) - 1)))

    def take(self) -> bool:
        try:
            kind, value = self.results.get_nowait()
        except Empty:
            return False
        self.pending = ""
        if isinstance(value, KanbanError):
            self.problem, self.message = str(value), ""
            self.refresh_required = isinstance(value, RefreshRequired)
        elif isinstance(value, _Board):
            self.board, self.tickets = value.board, value.tickets
            self._keep_selection(self.selected)
            self.selected = None
        elif kind == "write":
            self.tickets = [value if item.ref == value.ref else item for item in self.tickets]
            self._keep_selection(value)
            assert self.action is not None
            if self.action.key == ASSIGN.key:
                self.message = f"Assigned to {value.assignee or 'no bot'} · {value.status}"
            elif self.action == MODEL:
                model = ":".join(filter(None, (value.provider, value.model)))
                self.message = f"Next-run model: {model or 'profile default'}"
            else:
                effect = {"comment": "Comment posted", "unblock": "Reply posted & unblocked", "send_back": "Sent back"}
                self.message = f"{effect[self.action.key]} · now {value.status}"
            self._back_to_list()
        else:
            self.selected = value
        return True

    def sync_activity(self, tickets: list[Ticket]) -> None:
        """Follow visible HUD rows by identity; never retarget open controls."""
        if self.page == "list":
            previous = self.current()
            self.tickets = tickets
            self._keep_selection(previous)

    def current(self) -> Ticket | None:
        items = self._visible()
        return items[self.index] if self.index < min(BOARD_LIMIT, len(items)) else None

    @property
    def has_controls(self) -> bool:
        return self.page != "list"

    def target(self) -> Ticket | None:
        return self.selected if self.has_controls else self.current()

    def _open(self, page: str) -> None:
        ticket = self.target()
        if ticket is None:
            return
        self.page, self.selected, self.top, self.action_index = page, ticket, 0, 0
        self.message = ""
        self._work("ticket", lambda: self.client.show(ticket.ref))

    def _submit(self, text: str) -> None:
        action, ticket = self.action, self.selected
        assert action is not None and ticket is not None
        if not text.strip() or len(text) > INPUT_LIMIT:
            self.problem = f"Enter {action.field.lower()} (1–{INPUT_LIMIT} characters)."
        else:
            self._work("write", lambda: self.client.apply(ticket, action, text))

    def _back_to_list(self) -> None:
        self.page, self.form, self.action = "list", None, None
        self.action_index = self.top = 0
        self.actions_back = "list"
        self.problem = ""
        self.refresh_required = False

    def _switch_tab(self, target: str) -> None:
        old = self.current()
        if old is not None:
            self.tab_positions[self.tab] = old
        self.tab = target
        self.index = self.first = 0
        self.selected = self.tab_positions.get(target)
        self.message = ""
        self._load()

    def _profiles(self) -> tuple[str, ...]:
        ticket = self.selected
        return tuple(name for name in ticket.profiles if name != ticket.assignee) if ticket else ()

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        name = event.name if isinstance(event, Key) else ""
        unmodified = isinstance(event, Key) and not (event.ctrl or event.alt)
        char = event.char if isinstance(event, Key) and name == CHAR and unmodified else ""
        cancel = name == ESCAPE or (isinstance(event, Key) and event.ctrl and not event.alt and event.char == "c")
        plain = isinstance(event, Key) and unmodified and not event.shift
        enter = name == ENTER and plain
        step = list_nav_step(event) if isinstance(event, Key) else 0
        step = step or (1 if char == "j" else -1 if char == "k" else 0)
        if self.pending:
            # A launched write cannot be cancelled. Do not let an extra Enter
            # submit a second write. A ticket read may be abandoned without
            # closing the board, but its late result must not change the page.
            if cancel and not self.writing:
                if self.page == "list":
                    return False
                self.results = SimpleQueue()
                self.pending = ""
                if self.page == "actions" and self.actions_back == "details":
                    self.page, self.top, self.actions_back = "details", self.details_top, "list"
                else:
                    self._back_to_list()
            return True
        if self.page in ("form", "profiles"):
            if self.refresh_required:
                if cancel:
                    self._back_to_list()
                return True
            if cancel:
                self.page, self.form, self.problem = "actions", None, ""
            elif self.page == "profiles":
                profiles = self._profiles()
                if step:
                    self.profile_index = min(max(0, self.profile_index + step), max(0, len(profiles) - 1))
                elif enter and profiles:
                    self._submit(profiles[self.profile_index])
            else:
                assert self.form is not None
                if enter:
                    self._submit(self.form.expanded())
                elif isinstance(event, Paste) or name != ENTER or (isinstance(event, Key) and (event.shift or event.alt)):
                    self.form.handle(event)
                    self.problem = ""
            return True
        if cancel or (plain and name == LEFT) or char == "q":
            if self.page == "list":
                return False
            if self.page == "actions" and self.actions_back == "details":
                self.page, self.top, self.actions_back = "details", self.details_top, "list"
                self.problem = ""
            else:
                self._back_to_list()
            return True
        if self.page == "details":
            if char == "a" and not self.problem and self.selected is not None:
                ref = self.selected.ref
                self.details_top = self.top
                self.actions_back = "details"
                self.page, self.top, self.action_index = "actions", 0, 0
                self._work("ticket", lambda: self.client.show(ref))
            elif char == "r" and self.problem:
                self._open("details")
            else:
                size = max(rows, 1)
                scroll = size if name == PAGE_DOWN else -size if name == PAGE_UP else step
                last = max(self.details_size - size, 0)
                self.top = 0 if name == HOME else last if name == END else min(max(self.top + scroll, 0), last)
        elif self.page == "actions":
            choices = actions(self.selected) if self.selected and not self.problem else ()
            if char == "r" and self.problem:
                self._open("actions")
            elif step:
                self.action_index = min(max(0, self.action_index + step), max(0, len(choices) - 1))
            elif enter and choices:
                self.action = choices[self.action_index]
                if self.action.key == ASSIGN.key:
                    self.profile_index = 0
                    self.page = "profiles"
                else:
                    self.page, self.form = "form", Composer(records_history=False)
        elif self.problem and char != "r":
            return True  # a failed list read must not leave invisible rows actionable
        elif char == "a":
            self._open("actions")
        elif enter:
            self._open("details")
        elif not self.activity and ((name == TAB and unmodified) or char == "n"):
            self._switch_tab("board" if self.tab == "needs" else "needs")
        elif not self.activity and char == "r":
            self.selected, self.message = self.current(), ""
            self._load()
        else:
            count = min(len(self._visible()), BOARD_LIMIT)
            if plain and name in (PAGE_DOWN, PAGE_UP):
                step = max(1, rows) * (1 if name == PAGE_DOWN else -1)
            if step:
                self.message = ""
            index = 0 if plain and name == HOME else count - 1 if plain and name == END else self.index + step
            self.index = min(max(index, 0), max(count - 1, 0))
        return True

    def inline_hints(self) -> tuple[str, ...]:
        if self.writing:
            return ("Submitting to Hermes…", "Submitting…")
        if self.pending:
            return ("Esc back · reading Kanban…", "Esc back")
        if self.refresh_required:
            return ("Esc back · reopen actions", "Esc back")
        if self.problem and self.page in {"list", "details", "actions"}:
            return ("r retry · Esc back", "Esc back")
        if self.page == "form":
            label = self.action.label if self.action else "Action"
            return (f"{label} · Enter submit · Shift+Enter line · Esc back",
                    "Enter submit · Esc back", "↵ submit · Esc")
        if self.page in {"actions", "profiles"}:
            return ("↑↓ choose · Enter continue · Esc back", "↵ continue · Esc")
        if self.page == "details":
            return ("↑↓ scroll · a actions · Esc back", "a actions · Esc")
        if not self.activity:
            return ("↑↓ select · a actions · Enter details · Tab views · r refresh · Esc back",
                    "a actions · Enter details · Esc", "a actions · Esc")
        return ("↑↓ select · a actions · Enter details · Esc back",
                "a actions · Enter details · Esc", "a actions · Esc")

    @staticmethod
    def _verification_badge(status: str) -> str:
        if status in {"verified", "unverified", "failed"}:
            return f"[{status}]"
        return ""

    @staticmethod
    def _ticket_line(item: Ticket, cols: int, tag: str, style: Style, status_style: Style) -> Line:
        badge = KanbanView._verification_badge(item.verification_status)
        badge_suffix = f" {badge}" if badge and cols >= 36 else ""
        status = f" · {item.status}{badge_suffix}" if cols >= 36 else ""
        title = truncate_line(_line(item.title, style), max(0, cols - len(tag) - len(status)))
        return (Span(tag, style), *title, Span(status, status_style))

    @staticmethod
    def anchor(item: Ticket, theme: Theme, cols: int) -> Line:
        return KanbanView._ticket_line(item, cols, " › " if cols < 36 else "  › ",
                                       theme.menu_current, theme.menu_current)

    def board_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        if room < 1:
            return []
        if self.has_controls:
            ticket = self.target()
            assert ticket is not None
            return [self.anchor(ticket, theme, cols), *self.inline_lines(cols, room - 1, theme)]
        return self._list_lines(cols, room, theme)

    def _list_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        """The explicit board/Needs You command, still below the composer."""
        title = "Needs You" if self.tab == "needs" else "Kanban"
        items = self._visible()[:BOARD_LIMIT]
        count = f" · {self.index + 1}/{len(items)}" if items and not (self.pending or self.problem) else ""
        head = _line(f"  {title} · {self.board or 'Current board'}{count}", theme.heading)
        if self.pending or self.problem:
            return [head, _line(f"  {self.problem or 'Reading board…'}", theme.warn if self.problem else theme.hint)][-room:]
        if not items:
            empty = "No blocked tickets need your input." if self.tab == "needs" else "No tickets on this board."
            rows = [head, _line(f"  {empty}", theme.hint)]
            if self.message:
                rows.append(_line(f"  {self.message}", theme.ok))
            return rows[-room:]
        prefix = [head, _line(f"  {self.message}", theme.ok)] if self.message and room > 2 else [head] if room > 1 else []
        capacity = room - len(prefix)
        self.first = max(0, min(self.first, self.index, max(0, len(items) - capacity)), self.index - capacity + 1)
        for i in range(self.first, min(len(items), self.first + capacity)):
            item, active = items[i], i == self.index
            mark = "›" if active else " "
            style = theme.menu_current if active else theme.text
            prefix.append(self._ticket_line(item, cols, f"  {mark} [bot] ", style,
                                            theme.menu_current if active else theme.hint))
        return prefix

    def inline_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        if room < 1:
            return []
        width = max(1, cols - 4)

        def note(text: str, style: Style) -> Line:
            return (Span("    "), Span(clean_text(text), style))

        def wrap(text: str, style: Style) -> list[Line]:
            return [(Span("    "), *row) for source in text.split("\n")
                    for row in wrap_line(_line(source, style), width)]

        def window(lines: list[Line], focus: int) -> list[Line]:
            start = max(0, focus - room + 1)
            return lines[start:start + room]

        if self.problem:
            return wrap(self.problem, theme.warn)[:room]
        if self.pending:
            return [note("Submitting to Hermes…" if self.writing else "Reading ticket…", theme.hint)]
        if self.page == "list":
            return [note(self.message, theme.ok)] if self.message else []
        ticket = self.selected
        assert ticket is not None
        if self.page == "details":
            model = ":".join(filter(None, (ticket.provider, ticket.model)))
            badge = self._verification_badge(ticket.verification_status)
            header = f"{ticket.status.title()} · {ticket.assignee or 'Unassigned'}"
            if badge:
                header += f" · {badge}"
            if ticket.verification_status == "verified" and ticket.verified_commit_sha:
                header += f" ({ticket.verified_commit_sha[:12]})"
            text = [header]
            if model:
                text.append(f"Next run: {model}")
            text.extend([ticket.detail or "No ticket notes yet.", *ticket.updates])
            lines = wrap("\n".join(text), theme.text)
            self.details_size = len(lines)
            self.top = min(self.top, max(0, len(lines) - room))
            return lines[self.top:self.top + room]
        if self.page == "actions":
            choices = actions(ticket)
            if not choices:
                return wrap("Read-only while claimed, running, or archived.", theme.hint)[:room]
            lines = [note(f"{'›' if i == self.action_index else ' '} {action.label}",
                          theme.menu_current if i == self.action_index else theme.menu)
                     for i, action in enumerate(choices)]
            if ticket.needs_you and ticket.detail:
                lines += wrap(ticket.detail[:220], theme.hint)
            return window(lines, self.action_index)
        if self.page == "profiles":
            profiles = self._profiles()
            if not profiles:
                return [note("No other local bots found.", theme.hint)]
            return window([note(f"{'›' if i == self.profile_index else ' '} {profile}",
                                theme.menu_current if i == self.profile_index else theme.menu)
                           for i, profile in enumerate(profiles)], self.profile_index)
        assert self.form is not None and self.action is not None
        text, at = self.form.text, self.form.caret
        label = self.action.field
        if self.action == MODEL and not text:
            label = "Model (provider::model or none)"
        before, after = f"{label}: {text[:at]}", text[at:]
        lines = wrap(f"{before}▏{after}", theme.text)
        # Mirror the same wrapping before the caret, so a pasted ▏ is just text.
        focus = len(wrap(f"{before}▏", theme.text)) - 1
        return window(lines, focus)
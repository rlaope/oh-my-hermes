"""Kanban focus, expanded workspace, and ticket controls in the chat screen's activity strip."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from typing import Protocol

from .composer import Composer
from .kanban_actions import (
    ASSIGN,
    MODEL,
    Action,
    INPUT_LIMIT,
    IO_ERRORS,
    KanbanClient,
    KanbanError,
    RefreshRequired,
    Ticket,
    TicketRef,
    actions,
)
from .kanban_guards import PreconditionPin
from .kanban_query import LENSES, BoardInfo, BoardQuery, PageResult, query_tickets_memory
from .keys import CHAR, END, ENTER, ESCAPE, HOME, LEFT, PAGE_DOWN, PAGE_UP, TAB, Key, Paste, list_nav_step
from .markdown import clean_text
from .prompts import CHOICE_MARK
from .style import Line, Span, Style
from .theme import Theme
from .width import truncate_line, wrap_line


def _line(text: str, style: Style) -> Line:
    return (Span(clean_text(text), style),)


@dataclass(frozen=True)
class ActionOption:
    action: Action
    enabled: bool = True
    disabled_reason: str = ""
    category: str = "general"
    confirm: bool = False
    pin: PreconditionPin | None = None


class SubpageHandler(Protocol):
    name: str

    def handle_key(self, event: Key | Paste, rows: int) -> bool: ...
    def render_lines(self, cols: int, room: int, theme: Theme) -> list[Line]: ...
    def hints(self) -> tuple[str, ...]: ...


@dataclass(frozen=True)
class DraftSnapshot:
    board: str
    ticket_ref: TicketRef | None
    action: Action | None
    text: str
    caret: int
    pastes: dict[str, str]
    orphaned: bool = False


@dataclass
class BoardSessionState:
    lens: str = "all"
    search: str = ""
    status_filter: str = ""
    owner_filter: str = ""
    project_filter: str = ""
    tenant_filter: str = ""
    selected_id: str | None = None
    index: int = 0


@dataclass(frozen=True)
class _BoardsLoaded:
    boards: list[BoardInfo]
    generation: int


DetailRenderer = Callable[[int, Theme], Sequence[Line]]


@dataclass(frozen=True)
class _TicketLoaded:
    ticket: Ticket
    generation: int
    action_options: tuple[ActionOption, ...] | None = None
    render_detail: DetailRenderer | None = None


@dataclass(frozen=True)
class _SubpageLoaded:
    handler: SubpageHandler
    generation: int
    back_page: str


@dataclass(frozen=True)
class _WriteResult:
    ticket: Ticket | None
    message: str


@dataclass(frozen=True)
class _SubpageWorkResult:
    value: object
    on_result: Callable[[object], None]
    generation: int


def default_action_options(ticket: Ticket, _board_info: BoardInfo | None = None) -> tuple[ActionOption, ...]:
    return tuple(ActionOption(action=a, enabled=True) for a in actions(ticket))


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


_FILTER_STATUSES = ("", "blocked", "review", "ready", "todo", "running", "done", "archived")


class KanbanView:
    def __init__(
        self,
        client: KanbanClient,
        wake: Callable[[], None],
        tickets: Sequence[Ticket] = (),
        *,
        needs_you: bool = False,
        activity: bool = False,
        board: str = "",
        page_size: int = 50,
        action_provider: Callable[[Ticket, BoardInfo | None], Sequence[ActionOption]] | None = None,
        detail_provider: Callable[[Ticket, int, Theme], Sequence[Line]] | None = None,
        detail_loader: Callable[[Ticket], DetailRenderer] | None = None,
        on_create: Callable[[KanbanView], None] | None = None,
        on_action: Callable[[KanbanView, Ticket, ActionOption], bool] | None = None,
        action_executor: Callable[[Ticket, Action, str, PreconditionPin | None], tuple[Ticket | None, str]] | None = None,
        on_operations: Callable[[KanbanView], None] | None = None,
    ) -> None:
        self.activity = activity
        self.top = 0
        self.client, self.wake = client, wake
        self.board = board or (tickets[0].ref.board if tickets else "")
        self.board_info: BoardInfo | None = None
        self.available_boards: list[BoardInfo] = []
        self.board_picker_index = 0
        self.tickets = list(tickets)
        self.lens = "needs" if needs_you else "all"
        self.search_query = ""
        self.search_composer: Composer | None = None
        self.status_filter = ""
        self.owner_filter = ""
        self.project_filter = ""
        self.tenant_filter = ""
        self.filter_index = 0
        self.page_size = max(10, page_size)
        self.next_cursor: tuple[int, int | float, int | float, str] | None = None
        self.has_more = False
        self.total_matching = len(self.tickets)
        self.board_total = len(self.tickets)
        self.needs_you_count = sum(1 for t in self.tickets if t.needs_you)
        self.archive_count = sum(1 for t in self.tickets if t.status == "archived")
        self.exact_totals = True
        self.generation = 0
        self.board_states: dict[str, BoardSessionState] = {}
        self.marked: dict[TicketRef, Ticket] = {}
        self.index = self.first = self.action_index = 0
        self.page = "list"
        self.details_top = 0
        self.detail_stack: list[TicketRef] = []
        self.tab_positions: dict[str, Ticket] = {}
        self.actions_back = "list"
        self.details_size = 0
        self.selected: Ticket | None = None
        self.form: Composer | None = None
        self.action: Action | None = None
        self.action_option: ActionOption | None = None
        self.confirming_action = False
        self.pending_submit_text: str | None = None
        self._cached_action_options_key: tuple[str, str, tuple[object, ...]] | None = None
        self._cached_action_options: tuple[ActionOption, ...] | None = None
        self.profile_index = 0
        self.refresh_required = False
        self.form_suspended_by_size = False
        self.draft_orphaned = False
        self.problem = self.message = ""
        self.pending = ""
        self.results: SimpleQueue = SimpleQueue()
        self.action_provider = action_provider or default_action_options
        self.detail_provider = detail_provider
        self.detail_loader = detail_loader
        self._render_detail: DetailRenderer | None = None
        self.on_create = on_create
        self.on_action = on_action
        self.action_executor = action_executor
        self.on_operations = on_operations
        self._subpage: SubpageHandler | None = None
        self._subpage_back = "list"
        if not tickets:
            self._load()

    @property
    def tab(self) -> str:
        """Backward-compatible alias: 'needs' for Needs You lens, 'board' otherwise."""
        return "needs" if self.lens == "needs" else "board"

    @tab.setter
    def tab(self, value: str) -> None:
        self.lens = "needs" if value == "needs" else "all"

    @property
    def writing(self) -> bool:
        return self.pending in {"write", "queue_apply"}

    @property
    def has_active_draft(self) -> bool:
        return self.page in {"form", "profiles", "subpage"}

    def snapshot_draft(self) -> DraftSnapshot | None:
        if self.page != "form" or self.form is None:
            return None
        return DraftSnapshot(
            board=self.board,
            ticket_ref=self.selected.ref if self.selected else None,
            action=self.action,
            text=self.form.text,
            caret=self.form.caret,
            pastes=dict(self.form.pastes),
            orphaned=self.draft_orphaned,
        )

    def mark_target_orphaned(self) -> None:
        self.draft_orphaned = True
        self.problem = "Ticket is no longer on this board. Draft kept — Esc to discard."

    def open_subpage(self, handler: SubpageHandler, *, back_page: str = "list") -> None:
        self._subpage = handler
        self._subpage_back = back_page
        self.page = "subpage"
        self.problem = ""

    def load_subpage(self, load: Callable[[], SubpageHandler]) -> None:
        """Load pinned evidence in a worker; only the UI loop may open the pane."""
        generation, back_page = self.generation, self.page
        self._work("subpage", lambda: _SubpageLoaded(load(), generation, back_page))

    def run_subpage_work(
        self,
        kind: str,
        call: Callable[[], object],
        on_result: Callable[[object], None],
    ) -> None:
        """Offload subpage capability/CLI I/O onto KanbanView's background queue."""
        generation = self.generation
        self._work(kind, lambda: _SubpageWorkResult(call(), on_result, generation))

    def close_subpage(self) -> None:
        self._subpage = None
        self.page = self._subpage_back

    def request_refresh(self) -> None:
        if not self.activity:
            if not self.has_controls:
                self.selected = self.current()
            self._load()

    def open_ticket_detail(self, ref: TicketRef) -> None:
        if self.selected is not None:
            self.detail_stack.append(self.selected.ref)
        self.page = "details"
        self.top = 0
        self.message = ""
        gen = self.generation
        self._work("ticket", lambda: self._load_detail(ref, gen))

    def _load_detail(self, ref: TicketRef, generation: int) -> _TicketLoaded:
        ticket = self.client.show(ref)
        renderer = self.detail_loader(ticket) if self.detail_loader is not None else None
        return _TicketLoaded(ticket, generation, render_detail=renderer)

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
                elif kind in {"write", "queue_apply"}:
                    value = RefreshRequired("Could not complete the Hermes Kanban action. Refresh before retrying.")
                else:
                    value = KanbanError("Could not read Hermes Kanban. Try refreshing.")
            results.put((kind, value))
            self.wake()

        Thread(target=run, name="omh-kanban", daemon=True).start()

    def _current_query(self, *, cursor: tuple[int, int | float, int | float, str] | None = None) -> BoardQuery:
        return BoardQuery(
            board=self.board,
            lens=self.lens,
            search=self.search_query,
            status_filter=self.status_filter,
            owner_filter=self.owner_filter,
            project_filter=self.project_filter,
            tenant_filter=self.tenant_filter,
            limit=self.page_size,
            cursor=cursor,
            generation=self.generation,
        )

    def _load(self, *, append: bool = False) -> None:
        if not append:
            self.generation += 1
        gen = self.generation
        pinned = self.board
        cursor = self.next_cursor if append else None
        q = replace(self._current_query(cursor=cursor), generation=gen)

        def load() -> PageResult:
            board = pinned or self.client.board()
            board_q = replace(q, board=board)
            if hasattr(self.client, "query"):
                return self.client.query(board_q)
            raw = self.client.list(board)
            return query_tickets_memory(raw, board_q, exact_totals=True)

        self._work("page" if append else "list", load)

    def _load_boards(self) -> None:
        self.generation += 1
        gen = self.generation

        def load() -> _BoardsLoaded:
            if hasattr(self.client, "boards"):
                return _BoardsLoaded(self.client.boards(), gen)
            slug = self.board or self.client.board()
            return _BoardsLoaded([BoardInfo(slug=slug, path=self.client._path(slug) if hasattr(self.client, "_path") else Path(slug), is_current=True)], gen)

        self._work("boards", load)

    def _visible(self) -> list[Ticket]:
        if self.activity and self.lens == "needs":
            return [ticket for ticket in self.tickets if ticket.needs_you]
        if not hasattr(self.client, "query") and self.tickets:
            # In-memory test fixtures passed directly to __init__
            q = replace(self._current_query(), limit=max(len(self.tickets), self.page_size))
            return query_tickets_memory(self.tickets, q).tickets
        return self.tickets

    def _keep_selection(self, old: Ticket | None) -> None:
        shown = self._visible()
        self.index = next(
            (i for i, item in enumerate(shown) if old and item.ref == old.ref),
            min(self.index, max(0, len(shown) - 1)),
        )

    def operation_tickets(self) -> tuple[Ticket, ...]:
        """Snapshot explicit marks; the cursor is the fallback only with no marks."""
        if self.marked:
            return tuple(self.marked.values())
        current = self.current()
        return (current,) if current is not None else ()

    def _toggle_mark(self) -> None:
        current = self.current()
        if current is None or self.problem:
            return
        if current.ref in self.marked:
            del self.marked[current.ref]
        elif len(self.marked) < 20:
            self.marked[current.ref] = current
        else:
            self.message = "Selection limit: 20 tickets. Unmark one or press x to clear."
            return
        self.message = f"{len(self.marked)} marked · o operations · x clear marks" if self.marked else "Marks cleared."

    def _save_board_state(self) -> None:
        if not self.board:
            return
        cur = self.current()
        self.board_states[self.board] = BoardSessionState(
            lens=self.lens,
            search=self.search_query,
            status_filter=self.status_filter,
            owner_filter=self.owner_filter,
            project_filter=self.project_filter,
            tenant_filter=self.tenant_filter,
            selected_id=cur.ref.id if cur else None,
            index=self.index,
        )

    def _restore_board_state(self, board: str) -> None:
        state = self.board_states.get(board)
        if state is None:
            self.lens = "all"
            self.search_query = ""
            self.status_filter = ""
            self.owner_filter = ""
            self.project_filter = ""
            self.tenant_filter = ""
            self.index = self.first = 0
            self.selected = None
            return
        self.lens = state.lens
        self.search_query = state.search
        self.status_filter = state.status_filter
        self.owner_filter = state.owner_filter
        self.project_filter = state.project_filter
        self.tenant_filter = state.tenant_filter
        self.index = state.index
        self.first = 0
        self.selected = (
            Ticket(TicketRef(board, state.selected_id), "", "")
            if state.selected_id
            else None
        )

    def take(self) -> bool:
        try:
            kind, value = self.results.get_nowait()
        except Empty:
            return False
        self.pending = ""
        if isinstance(value, KanbanError):
            if self.page == "subpage" and (on_err := getattr(self._subpage, "on_work_error", None)) is not None:
                on_err(str(value), refresh_required=isinstance(value, RefreshRequired))
                return True
            self.problem, self.message = str(value), ""
            self.refresh_required = isinstance(value, RefreshRequired)
            return True
        if isinstance(value, PageResult):
            if value.generation != self.generation:
                return False
            self.board = value.board
            self.board_info = value.board_info
            self.next_cursor = value.next_cursor
            self.has_more = value.has_more
            self.total_matching = value.total_matching
            self.board_total = value.board_total
            self.needs_you_count = value.needs_you_count
            self.archive_count = value.archive_count
            self.exact_totals = value.exact_totals
            if kind == "page":
                seen = {t.ref.id for t in self.tickets}
                self.tickets.extend(t for t in value.tickets if t.ref.id not in seen)
            else:
                self.tickets = value.tickets
                if self.has_controls:
                    # A refreshed page is not proof of deletion: filters and sort order can hide the target.
                    # Keep the exact opened target and snapshot; Hermes will reject a stale write.
                    if self.selected is not None and self.selected.ref.board != value.board:
                        self.mark_target_orphaned()
                else:
                    self._keep_selection(self.selected)
                    self.selected = None
            return True
        if isinstance(value, _BoardsLoaded):
            if value.generation != self.generation:
                return False
            self.available_boards = value.boards
            self.board_picker_index = next(
                (i for i, b in enumerate(value.boards) if b.slug == self.board), 0
            )
            return True
        if isinstance(value, _TicketLoaded):
            if value.generation != self.generation:
                return False
            self.selected = value.ticket
            if value.action_options is not None:
                self._cached_action_options_key = self._action_cache_key(value.ticket)
                self._cached_action_options = value.action_options
            else:
                self._cached_action_options_key = None
                self._cached_action_options = None
                self._render_detail = value.render_detail
            return True
        if isinstance(value, _SubpageLoaded):
            if value.generation != self.generation:
                return False
            self.open_subpage(value.handler, back_page=value.back_page)
            return True
        if isinstance(value, _SubpageWorkResult):
            if value.generation != self.generation:
                return False
            value.on_result(value.value)
            return True
        if isinstance(value, _WriteResult):
            if value.ticket is not None:
                self.tickets = [value.ticket if item.ref == value.ticket.ref else item for item in self.tickets]
                self._keep_selection(value.ticket)
            self.message = value.message
            self._back_to_list()
            return True
        if kind == "write":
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
                self.message = f"{effect.get(self.action.key, 'Updated')} · now {value.status}"
            self._back_to_list()
            return True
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
        return items[self.index] if 0 <= self.index < len(items) else None

    @property
    def has_controls(self) -> bool:
        return self.page != "list"

    def target(self) -> Ticket | None:
        return self.selected if self.has_controls else self.current()

    def _action_cache_key(self, ticket: Ticket) -> tuple[str, str, tuple[object, ...]]:
        return (ticket.ref.board, ticket.ref.id, ticket.checkpoint)

    def _open(self, page: str) -> None:
        ticket = self.target()
        if ticket is None:
            return
        self.page, self.selected, self.top, self.action_index = page, ticket, 0, 0
        self.action_option = None
        self.confirming_action = False
        self.pending_submit_text = None
        self._cached_action_options_key = None
        self._cached_action_options = None
        if page == "details":
            self.detail_stack.clear()
        self.message = ""
        gen = self.generation
        board_info = self.board_info

        def load_ticket() -> _TicketLoaded:
            if page == "details":
                return self._load_detail(ticket.ref, gen)
            loaded = self.client.show(ticket.ref)
            return _TicketLoaded(loaded, gen, tuple(self.action_provider(loaded, board_info)))

        self._work("ticket", load_ticket)

    def _submit(self, text: str, *, confirmed: bool = False) -> None:
        action, ticket = self.action, self.selected
        assert action is not None and ticket is not None
        if self.draft_orphaned or self.form_suspended_by_size:
            return
        if self.action_option is not None and not self.action_option.enabled:
            return
        optional_empty = self.action_executor is not None and action.key in {
            "wake", "promote", "request_review", "approve_review", "reclaim", "unassign", "archive",
        }
        if (not text.strip() and not optional_empty) or len(text) > INPUT_LIMIT:
            self.problem = f"Enter {action.field.lower()} (1–{INPUT_LIMIT} characters)."
            return
        if self.action_option is not None and self.action_option.confirm and not confirmed:
            self.confirming_action = True
            self.pending_submit_text = text
            self.problem = ""
            return
        self.confirming_action = False
        self.pending_submit_text = None
        if (executor := self.action_executor) is not None:
            pin = self.action_option.pin if self.action_option is not None else None
            self._work("write", lambda: _WriteResult(*executor(ticket, action, text, pin)))
        else:
            self._work("write", lambda: self.client.apply(ticket, action, text))

    def _back_to_list(self) -> None:
        self.page, self.form, self.action = "list", None, None
        self.action_option = None
        self.confirming_action = False
        self.pending_submit_text = None
        self._cached_action_options_key = None
        self._cached_action_options = None
        self._render_detail = None
        self.action_index = self.top = 0
        self.actions_back = "list"
        self.detail_stack.clear()
        self._subpage = None
        self.problem = ""
        self.refresh_required = False
        self.form_suspended_by_size = False
        self.draft_orphaned = False

    def _switch_tab(self, target: str) -> None:
        old = self.current()
        if old is not None:
            self.tab_positions[self.lens] = old
        self.lens = "all" if target == "board" else target
        self.index = self.first = 0
        self.selected = self.tab_positions.get(self.lens)
        self.message = ""
        self._load()

    def _cycle_lens(self, step: int) -> None:
        keys = [k for k, _ in LENSES]
        cur = self.lens if self.lens in keys else "all"
        nxt = keys[(keys.index(cur) + step) % len(keys)]
        self._switch_tab(nxt)

    def _profiles(self) -> tuple[str, ...]:
        ticket = self.selected
        return tuple(name for name in ticket.profiles if name != ticket.assignee) if ticket else ()

    def _action_options(self) -> Sequence[ActionOption]:
        if not self.selected or self.problem:
            return ()
        key = self._action_cache_key(self.selected)
        if self._cached_action_options is not None and self._cached_action_options_key == key:
            return self._cached_action_options
        return ()  # only the background ticket load may resolve an action snapshot

    def _maybe_page_more(self) -> None:
        if not self.activity and self.has_more and not self.pending:
            shown = self._visible()
            if self.index >= max(0, len(shown) - 5):
                self._load(append=True)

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
            if cancel and not self.writing:
                if self.page == "list":
                    return False
                self.results = SimpleQueue()
                pending, self.pending = self.pending, ""
                if pending == "subpage":
                    return True  # the action menu is the pane's immediate parent
                if pending == "queue_preview":
                    if (cancel_preview := getattr(self._subpage, "cancel_pending_preview", None)) is not None:
                        cancel_preview()
                    return True
                if self.page == "actions" and self.actions_back == "details":
                    self.page, self.top, self.actions_back = "details", self.details_top, "list"
                else:
                    self._back_to_list()
            return True

        if self.page == "subpage" and self._subpage is not None:
            if not self._subpage.handle_key(event, rows):
                self.close_subpage()
            return True

        if self.page == "search":
            assert self.search_composer is not None
            if cancel:
                self.page, self.search_composer = "list", None
                return True
            if enter:
                self.search_query = self.search_composer.expanded().strip()
                self.page, self.search_composer = "list", None
                self.index = self.first = 0
                self._load()
                return True
            self.search_composer.handle(event)
            return True

        if self.page == "boards":
            if cancel:
                self.page = "list"
                return True
            if step and self.available_boards:
                self.board_picker_index = min(max(0, self.board_picker_index + step), len(self.available_boards) - 1)
            elif enter and self.available_boards:
                chosen = self.available_boards[self.board_picker_index]
                self.page = "list"
                if chosen.slug != self.board:
                    self._save_board_state()
                    self.marked.clear()
                    self.message = ""
                    self.board = chosen.slug
                    self.board_info = chosen
                    self._restore_board_state(chosen.slug)
                    self._load()
            return True

        if self.page == "filters":
            if cancel:
                self.page = "list"
                return True
            if char == "x":
                self.status_filter = self.owner_filter = self.project_filter = self.tenant_filter = ""
                self.page = "list"
                self.index = self.first = 0
                self._load()
            elif step:
                self.filter_index = (self.filter_index + step) % len(_FILTER_STATUSES)
            elif enter:
                self.status_filter = _FILTER_STATUSES[self.filter_index]
                self.page = "list"
                self.index = self.first = 0
                self._load()
            return True

        if self.page == "help":
            if cancel or char in ("?", "q") or enter:
                self.page = "list"
            return True

        if self.page in ("form", "profiles"):
            if self.refresh_required or self.draft_orphaned:
                if cancel:
                    self._back_to_list()
                return True
            if self.confirming_action:
                if cancel or char in ("n", "N"):
                    self.confirming_action = False
                    self.pending_submit_text = None
                    return True
                if char in ("y", "Y"):
                    text = self.pending_submit_text or ""
                    self._submit(text, confirmed=True)
                    return True
                if enter:
                    self.confirming_action = False
                    self.pending_submit_text = None
                    return True
                return True
            if cancel:
                self.page, self.form, self.problem = "actions", None, ""
                self.action_option = None
                self.confirming_action = False
                self.pending_submit_text = None
                self.form_suspended_by_size = False
            elif self.page == "profiles":
                profiles = self._profiles()
                if step:
                    self.profile_index = min(max(0, self.profile_index + step), max(0, len(profiles) - 1))
                elif enter and profiles:
                    self._submit(profiles[self.profile_index])
            else:
                assert self.form is not None
                if self.form_suspended_by_size:
                    return True
                if enter:
                    self._submit(self.form.expanded())
                elif isinstance(event, Paste) or name != ENTER or (isinstance(event, Key) and (event.shift or event.alt)):
                    self.form.handle(event)
                    self.problem = ""
            return True

        if cancel or (plain and name == LEFT) or char == "q":
            if self.page == "list":
                return False
            if self.page == "details" and self.detail_stack:
                prev_ref = self.detail_stack.pop()
                self.top = 0
                gen = self.generation
                self._work("ticket", lambda: self._load_detail(prev_ref, gen))
                return True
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
                self.action_option = None
                self.confirming_action = False
                self.pending_submit_text = None
                self._cached_action_options_key = None
                self._cached_action_options = None
                gen = self.generation
                board_info = self.board_info

                def load_actions_from_details() -> _TicketLoaded:
                    loaded = self.client.show(ref)
                    return _TicketLoaded(loaded, gen, tuple(self.action_provider(loaded, board_info)))

                self._work("ticket", load_actions_from_details)
            elif char == "r" and self.problem:
                self._open("details")
            else:
                size = max(rows, 1)
                scroll = size if name == PAGE_DOWN else -size if name == PAGE_UP else step
                last = max(self.details_size - size, 0)
                self.top = 0 if name == HOME else last if name == END else min(max(self.top + scroll, 0), last)
        elif self.page == "actions":
            opts = self._action_options()
            if char == "r" and self.problem:
                self._open("actions")
            elif step:
                self.action_index = min(max(0, self.action_index + step), max(0, len(opts) - 1))
            elif enter and opts:
                chosen = opts[self.action_index]
                if not chosen.enabled:
                    self.problem = chosen.disabled_reason or f"{chosen.action.label} is unavailable here."
                    return True
                if self.on_action is not None and self.selected is not None and self.on_action(self, self.selected, chosen):
                    return True
                self.action = chosen.action
                self.action_option = chosen
                self.confirming_action = False
                self.pending_submit_text = None
                if self.action.key in {ASSIGN.key, "reassign"}:
                    self.profile_index = 0
                    self.page = "profiles"
                else:
                    self.page, self.form = "form", Composer(records_history=False)
                    self.draft_orphaned = False
                    self.form_suspended_by_size = False
        elif self.problem and char != "r":
            return True
        elif char == "a":
            self._open("actions")
        elif enter:
            self._open("details")
        elif not self.activity and isinstance(event, Key) and name == TAB and unmodified:
            self._cycle_lens(-1 if event.shift else 1)
        elif not self.activity and char == "n":
            self._switch_tab("all" if self.lens == "needs" else "needs")
        elif not self.activity and char == "b":
            self.page = "boards"
            self._load_boards()
        elif not self.activity and char == "/":
            self.page = "search"
            self.search_composer = Composer(records_history=False)
            if self.search_query:
                self.search_composer.replace(0, 0, self.search_query)
        elif not self.activity and char == "f":
            self.page = "filters"
            self.filter_index = _FILTER_STATUSES.index(self.status_filter) if self.status_filter in _FILTER_STATUSES else 0
        elif not self.activity and char == "?":
            self.page = "help"
        elif not self.activity and char == "c":
            if self.on_create is not None:
                self.on_create(self)
            else:
                self.message = "Create ticket: await Lane D shaping form or use hermes kanban create."
        elif not self.activity and plain and char == " ":
            self._toggle_mark()
        elif not self.activity and char == "x":
            self.marked.clear()
            self.message = "Marks cleared."
        elif not self.activity and char == "o":
            if self.on_operations is not None:
                self.on_operations(self)
            else:
                self.message = "Board/worker operations require a Hermes workspace."
        elif not self.activity and char == "r":
            self.selected, self.message = self.current(), ""
            self._load()
        else:
            count = len(self._visible())
            if plain and name in (PAGE_DOWN, PAGE_UP):
                step = max(1, rows) * (1 if name == PAGE_DOWN else -1)
            if step:
                self.message = ""
            index = 0 if plain and name == HOME else max(0, count - 1) if plain and name == END else self.index + step
            self.index = min(max(index, 0), max(count - 1, 0))
            self._maybe_page_more()
        return True

    def inline_hints(self) -> tuple[str, ...]:
        if self.writing:
            return ("Submitting to Hermes…", "Submitting…")
        if self.pending:
            return ("Esc back · reading Kanban…", "Esc back")
        if self.refresh_required or self.draft_orphaned:
            return ("Esc back · reopen actions", "Esc back")
        if self.problem and self.page in {"list", "details", "actions"}:
            return ("r retry · Esc back", "Esc back")
        if self.page == "subpage" and self._subpage is not None:
            return self._subpage.hints()
        if self.page == "search":
            return ("Enter search · Esc cancel", "Enter search · Esc")
        if self.page == "boards":
            return ("↑↓ choose board · Enter pin locally · Esc back", "Enter pin · Esc")
        if self.page == "filters":
            return ("↑↓ status · Enter apply · x clear · Esc back", "Enter apply · Esc")
        if self.page == "help":
            return ("Esc or ? close help", "Esc close")
        if self.page == "form":
            if self.form_suspended_by_size:
                return ("Terminal too small · resize to submit · Esc back", "Esc back")
            if self.confirming_action:
                label = self.action.label if self.action else "Action"
                return (f"Confirm {label}? y confirm · Enter/Esc cancel", "y confirm · Esc cancel")
            label = self.action.label if self.action else "Action"
            return (f"{label} · Enter submit · Shift+Enter line · Esc back",
                    "Enter submit · Esc back", "↵ submit · Esc")
        if self.page in {"actions", "profiles"}:
            if self.page == "profiles" and self.confirming_action:
                label = self.action.label if self.action else "Action"
                return (f"Confirm {label}? y confirm · Enter/Esc cancel", "y confirm · Esc cancel")
            return ("↑↓ choose · Enter continue · Esc back", "↵ continue · Esc")
        if self.page == "details":
            return ("↑↓ scroll · a actions · Esc back", "a actions · Esc")
        if not self.activity:
            return ("↑↓ select · a actions · Enter details · Tab lens · / search · b board · f filter · c create · Space mark · o ops · ? · Esc",
                    "a actions · Enter details · Space mark · o ops · Esc", "a actions · Esc")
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
        inset = " " if cols < 36 else "  "
        return KanbanView._ticket_line(item, cols, inset + CHOICE_MARK,
                                       theme.menu_current, theme.menu_current)

    def board_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        if room < 1:
            return []
        if self.page == "subpage" and self._subpage is not None:
            return self._subpage.render_lines(cols, room, theme)
        if self.page in ("boards", "search", "filters", "help"):
            return self._workspace_overlay_lines(cols, room, theme)
        if self.has_controls:
            ticket = self.target()
            assert ticket is not None
            return [self.anchor(ticket, theme, cols), *self.inline_lines(cols, room - 1, theme)]
        return self._list_lines(cols, room, theme)

    def _lens_label(self) -> str:
        return dict(LENSES).get(self.lens, "Kanban")

    def _header_line(self, cols: int, theme: Theme) -> Line:
        lens_name = "Needs You" if self.lens == "needs" else (
            "Kanban" if self.lens == "all" else f"Kanban · {self._lens_label()}"
        )
        board_name = self.board or "Current board"
        pin_tag = " (pinned)" if self.board_info and not self.board_info.is_current else ""
        items = self._visible()
        total = self.total_matching if hasattr(self.client, "query") else len(items)
        count = ""
        if items and not (self.pending == "list" or self.problem):
            total_str = f"{total:,}" if self.exact_totals else f"{total:,}+"
            count = f" · {self.index + 1}/{total_str}"
            if self.board_total and total != self.board_total:
                count += f" of {self.board_total:,}"
        needs_badge = f" · {self.needs_you_count:,} Needs You" if self.needs_you_count and self.lens != "needs" and cols >= 60 else ""
        filter_bits = []
        if self.search_query:
            filter_bits.append(f"/{self.search_query}")
        if self.status_filter:
            filter_bits.append(f"status:{self.status_filter}")
        filter_str = f" · {' '.join(filter_bits)}" if filter_bits else ""
        policy = ""
        if cols >= 80 and self.board_info is not None:
            d_val = "on" if self.board_info.dispatch_enabled is True else "off" if self.board_info.dispatch_enabled is False else "?"
            a_val = self.board_info.default_assignee or ("none" if self.board_info.default_assignee == "" else "?")
            policy = f" · dispatch:{d_val} owner:{a_val}"
        marked = f" · {len(self.marked)} marked" if self.marked else ""
        text = f"  {lens_name} · {board_name}{pin_tag}{marked}{count}{needs_badge}{filter_str}{policy}"
        return truncate_line(_line(text, theme.heading), cols)

    def _list_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        """The explicit expanded board/lens view, still below the composer."""
        head = self._header_line(cols, theme)
        items = self._visible()
        if self.pending == "list" or self.problem:
            return [head, _line(f"  {self.problem or 'Reading board…'}", theme.warn if self.problem else theme.hint)][-room:]
        if not items:
            if self.search_query or self.status_filter:
                empty = "No matching tickets for current search/filter."
            elif self.lens == "needs":
                empty = "No blocked tickets need your input."
            else:
                empty = f"No tickets in {self._lens_label()}."
            rows = [head, _line(f"  {empty}", theme.hint)]
            if self.message:
                rows.append(_line(f"  {self.message}", theme.ok))
            return rows[-room:]
        prefix = [head, _line(f"  {self.message}", theme.ok)] if self.message and room > 2 else [head] if room > 1 else []
        capacity = room - len(prefix)
        self.first = max(0, min(self.first, self.index, max(0, len(items) - capacity)), self.index - capacity + 1)
        for i in range(self.first, min(len(items), self.first + capacity)):
            item, active = items[i], i == self.index
            mark = CHOICE_MARK if active else "  "
            style = theme.menu_current if active else theme.text
            row_tag = "[x]" if item.ref in self.marked else "[bot]"
            prefix.append(self._ticket_line(item, cols, f"  {mark}{row_tag} ", style,
                                            theme.menu_current if active else theme.hint))
        return prefix

    def _workspace_overlay_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        if self.page == "search":
            assert self.search_composer is not None
            text, at = self.search_composer.text, self.search_composer.caret
            head = _line(f"  Search {self.board or 'board'} (all tickets + archive)", theme.heading)
            prompt = _line(f"  / {text[:at]}▏{text[at:]}", theme.text)
            hint = _line("  Matches ID, title, body, owner, project. Empty clears.", theme.hint)
            return [head, prompt, hint][:room]
        if self.page == "boards":
            head = _line("  Boards (pin locally; global kanban/current unchanged)", theme.heading)
            if self.pending == "boards":
                return [head, _line("  Discovering boards…", theme.hint)][:room]
            if not self.available_boards:
                return [head, _line("  No boards found.", theme.hint)][:room]
            lines = [head]
            cap = max(1, room - 1)
            start = max(0, min(self.board_picker_index, len(self.available_boards) - cap))
            for i in range(start, min(len(self.available_boards), start + cap)):
                b = self.available_boards[i]
                mark = CHOICE_MARK if i == self.board_picker_index else "  "
                tags = []
                if b.is_current:
                    tags.append("current")
                if b.slug == self.board:
                    tags.append("pinned")
                d_val = "dispatch:on" if b.dispatch_enabled is True else "dispatch:off" if b.dispatch_enabled is False else "dispatch:?"
                tags.append(d_val)
                label = f"  {mark}{b.slug} ({', '.join(tags)})"
                lines.append(truncate_line(_line(label, theme.menu_current if i == self.board_picker_index else theme.text), cols))
            return lines[:room]
        if self.page == "filters":
            head = _line(f"  Filter {self.board or 'board'} by status (x clears all)", theme.heading)
            lines = [head]
            cap = max(1, room - 1)
            start = max(0, min(self.filter_index, len(_FILTER_STATUSES) - cap))
            for i in range(start, min(len(_FILTER_STATUSES), start + cap)):
                st = _FILTER_STATUSES[i] or "(any status)"
                mark = CHOICE_MARK if i == self.filter_index else "  "
                lines.append(_line(f"  {mark}{st}", theme.menu_current if i == self.filter_index else theme.text))
            return lines[:room]
        # help
        help_rows = [
            _line("  Kanban Keys", theme.heading),
            _line("  ↑↓/jk select · a actions · Enter details · Esc back", theme.text),
            _line("  Tab/n lens · b board · / search · f filter · c create · r refresh", theme.text),
            _line("  Space mark · x clear marks · o operations (marks or current ticket)", theme.text),
        ]
        return help_rows[:room]

    def inline_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        if room < 1:
            if self.page == "form":
                self.form_suspended_by_size = True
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
        if self.page == "subpage" and self._subpage is not None:
            return self._subpage.render_lines(cols, room, theme)
        ticket = self.selected
        assert ticket is not None
        if self.page == "details":
            if self._render_detail is not None:
                lines = list(self._render_detail(cols, theme))
            elif self.detail_provider is not None:
                lines = list(self.detail_provider(ticket, cols, theme))
            else:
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
            opts = self._action_options()
            if not opts:
                return wrap("Read-only while claimed, running, or archived.", theme.hint)[:room]
            lines = []
            for i, opt in enumerate(opts):
                mark = CHOICE_MARK if i == self.action_index else "  "
                if opt.enabled:
                    style = theme.menu_current if i == self.action_index else theme.menu
                    lines.append(note(f"{mark}{opt.action.label}", style))
                else:
                    reason = f" ({opt.disabled_reason})" if opt.disabled_reason else " (unavailable)"
                    lines.append(truncate_line(note(f"{mark}{opt.action.label}{reason}", theme.hint), cols))
            if ticket.needs_you and ticket.detail:
                lines += wrap(ticket.detail[:220], theme.hint)
            return window(lines, self.action_index)
        if self.page == "profiles":
            if self.confirming_action and self.action is not None:
                target_profile = self.pending_submit_text or ""
                return wrap(
                    f"Confirm {self.action.label} → {target_profile} on {ticket.ref.board}/{ticket.ref.id}? "
                    f"Press y to confirm, or Enter/Esc to cancel (Cancel default).",
                    theme.warn,
                )[:room]
            profiles = self._profiles()
            if not profiles:
                return [note("No other local bots found.", theme.hint)]
            return window([note(f"{CHOICE_MARK if i == self.profile_index else '  '}{profile}",
                                theme.menu_current if i == self.profile_index else theme.menu)
                           for i, profile in enumerate(profiles)], self.profile_index)
        assert self.form is not None and self.action is not None
        if cols < 20:
            self.form_suspended_by_size = True
            return [note("Form paused: terminal too small (draft kept).", theme.warn)]
        self.form_suspended_by_size = False
        if self.confirming_action:
            pending_text = (self.pending_submit_text or "").strip()
            summary = f" ({pending_text[:40]})" if pending_text else ""
            return wrap(
                f"Confirm {self.action.label}{summary} on {ticket.ref.board}/{ticket.ref.id}? "
                f"Press y to confirm, or Enter/Esc to cancel (Cancel default).",
                theme.warn,
            )[:room]
        text, at = self.form.text, self.form.caret
        label = self.action.field
        if self.action == MODEL and not text:
            label = "Model (provider::model or none)"
        before, after = f"{label}: {text[:at]}", text[at:]
        lines = wrap(f"{before}▏{after}", theme.text)
        focus = len(wrap(f"{before}▏", theme.text)) - 1
        return window(lines, focus)

"""Kanban focus, expanded workspace, and ticket controls in the chat screen's activity strip."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread, Timer
from typing import TYPE_CHECKING, Protocol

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
from .kanban_query import (
    FILTER_STATUSES,
    LENSES,
    AllBoardsNeedsYouResult,
    BoardInfo,
    BoardQuery,
    PageResult,
    format_age,
    lens_accepts_status,
    query_tickets_memory,
    row_summary_text,
)
from .keys import CHAR, END, ENTER, ESCAPE, HOME, LEFT, PAGE_DOWN, PAGE_UP, TAB, Key, Paste, list_nav_step
from .markdown import clean_text
from .prompts import CHOICE_MARK
from .style import Line, Span, Style
from .theme import Theme
from .width import cell_width, truncate_line, wrap_line

if TYPE_CHECKING:
    from .kanban_guards import TypedReceipt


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
        str(row.get("assignee") or ""),
        block_kind=str(row.get("block_kind") or ""),
        claimed=bool(row.get("claimed")),
        age=str(row.get("age") or "") or format_age(row.get("updated_at") or row.get("created_at")),
        summary=row_summary_text(row.get("summary") or row.get("block_reason"), row.get("body")),
        verification_status=str(raw_status) if raw_status is not None else "",
        verified_commit_sha=str(raw_sha) if raw_sha is not None else "",
    )


def activity_tickets(rows: Sequence[Mapping[str, object]]) -> list[Ticket]:
    return [ticket for row in rows if (ticket := activity_ticket(row)) is not None]


_FILTER_STATUSES = ("", "blocked", *(status for status in FILTER_STATUSES if status not in ("", "blocked")))
_SHORTCUTS = {"u": ("unblock",), "y": ("approve_review",), "g": ("assign", "reassign")}
_SEARCH_DELAY = 0.18
_MARK_LIMIT = 20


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
        on_expand: Callable[[TicketRef], None] | None = None,
        on_stage_ticket: Callable[[TicketRef], None] | None = None,
        blocked_actions: dict[tuple[TicketRef, str], tuple[str, TypedReceipt | None]] | None = None,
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
        self._search_before: tuple[str, Ticket | None, int, int] | None = None
        self._search_timer: Timer | None = None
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
        self.needs_you_count: int | None = (
            None if activity or not tickets else sum(t.needs_you for t in self.tickets)
        )
        self.archive_count = sum(1 for t in self.tickets if t.status == "archived")
        self.exact_totals = True
        self.generation = 0
        self.board_states: dict[str, BoardSessionState] = {}
        self.marked: dict[TicketRef, Ticket] = {}
        self.previous_board = ""
        self.all_boards: AllBoardsNeedsYouResult | None = None
        self._all_before: tuple[int, int] = (0, 0)
        self._load_inspector_board = False
        self.rendered_ticket_rows: dict[int, TicketRef] = {}
        self.index = self.first = self.action_index = 0
        self.page = "list"
        self._reconfirm = False
        self.expand_ref: TicketRef | None = None
        self._board_unloaded = False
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
        self.on_expand = on_expand
        self.on_stage_ticket = on_stage_ticket
        self.inspector_tab = "overview"
        self._quick_action: tuple[str, ...] = ()
        self._draft_back = "actions"
        self._refreshing_action = False
        self._blocked_actions: dict[tuple[TicketRef, str], tuple[str, TypedReceipt | None]] = (
            {} if blocked_actions is None else blocked_actions
        )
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
        return self.pending in {"write", "queue_apply"} or bool(
            self.page == "subpage" and getattr(self._subpage, "writing", False)
        )

    @property
    def has_active_draft(self) -> bool:
        return self.page in {"form", "profiles"} or (
            self.page == "subpage" and not self._is_inspector()
        )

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
        self.stop_live_follow()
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
        self.stop_live_follow()
        self._subpage = None
        self.page = self._subpage_back
        self._load_if_unloaded()
        if self.page == "list":
            self._keep_selection(self.selected)
            self.selected = None

    def stop_live_follow(self) -> None:
        """The host calls this when hiding or dropping the inline view."""
        if self._is_inspector() and (stop := getattr(self._subpage, "stop_follow", None)):
            stop()

    def _is_inspector(self) -> bool:
        return getattr(self._subpage, "name", None) == "ticket_drilldown"

    def open_inspector(self, ref: TicketRef, *, tab: str = "overview") -> None:
        """Open a read-only ticket by its full, board-qualified identity."""
        self.stop_live_follow()
        self._subpage = None
        self.selected = next((ticket for ticket in self.tickets if ticket.ref == ref), Ticket(ref, "", ""))
        self._keep_selection(self.selected)
        self.page = "inspect"
        self.inspector_tab = tab
        if self.on_action and self.on_action(self, self.selected, ActionOption(
            Action("drilldown", "Inspect ticket", "Read-only evidence", ""),
        )):
            return
        self.page = "details"
        self.open_ticket_detail(ref)
        self.detail_stack.clear()

    def click_ticket(self, ref: TicketRef) -> bool:
        """Open only a ticket from the current list; never replace open controls."""
        if self.pending or self.problem or self.page not in {"list", "all_boards"}:
            return False
        for index, ticket in enumerate(self._visible()):
            if ticket.ref == ref:
                self.index = index
                if self.page == "all_boards":
                    self._open_cross_board(ticket)
                else:
                    self._inspect_current()
                return True
        return False

    def _inspect_current(self, tab: str = "overview") -> None:
        if (ticket := self.current()) is not None:
            if self.on_action is None:
                self._open("details")
            else:
                self.open_inspector(ticket.ref, tab=tab)

    def _step_inspector(self, delta: int) -> None:
        items = self._visible()
        if not items or self.selected is None:
            return
        index = next((i for i, ticket in enumerate(items) if ticket.ref == self.selected.ref), None)
        if index is not None and 0 <= index + delta < len(items):
            self.open_inspector(items[index + delta].ref, tab=self._subpage.active_tab)
        elif delta > 0 and self.has_more and not self.pending:
            self._load(append=True)

    def _switch_board(self, board: str, *, load: bool = True) -> None:
        if board == self.board:
            return
        self._save_board_state()
        self.previous_board, self.board = self.board, board
        self.marked.clear()
        self.tab_positions.clear()
        self.message = ""
        self.tickets = []
        self.board_info = None
        self.needs_you_count = None
        self.has_more, self.next_cursor = False, None
        self._restore_board_state(board)
        if load:
            self._load()

    def _load_all_boards(self) -> None:
        get_needs = getattr(self.client, "all_boards_needs_you", None)
        if get_needs is None:
            self.message = "All-boards Needs You is unavailable."
            return
        if self.page != "all_boards":
            self._all_before = self.index, self.first
            self.index = self.first = 0
            self.page = "all_boards"
        self._work("all_boards", get_needs)

    def _leave_all_boards(self, *, load: bool = True) -> None:
        self.page = "list"
        self.index, self.first = self._all_before
        self.all_boards = None
        self.problem = ""
        if load:
            self._load_if_unloaded()

    def _load_if_unloaded(self) -> None:
        """A view opened on something other than its board reads that board on the way back to it."""
        if self._board_unloaded and self.page == "list":
            self._load()

    def _open_cross_board(self, ticket: Ticket) -> None:
        self._leave_all_boards(load=False)
        self._board_unloaded = False
        changed = ticket.ref.board != self.board
        self._switch_board(ticket.ref.board, load=False)
        self._load_inspector_board = changed
        self.open_inspector(ticket.ref)

    def _cancel_search_timer(self) -> None:
        if self._search_timer is not None:
            self._search_timer.cancel()
            self._search_timer = None
        # Invalidate both queued and in-flight results, including failed reads.
        self.results = SimpleQueue()
        self.pending = ""

    def _search_key(self, event: Key | Paste, *, cancel: bool, enter: bool) -> None:
        assert self.search_composer is not None and self._search_before is not None
        if cancel or enter:
            old_query, old_ticket, index, first = self._search_before
            query = old_query if cancel else self.search_composer.expanded().strip()
            reload = query != self.search_query or bool(self.pending or self.problem)
            self._cancel_search_timer()
            self.search_query = query
            self.page, self.search_composer, self._search_before = "list", None, None
            if cancel:
                self.selected, self.index, self.first = old_ticket, index, first
                if not reload:
                    self._keep_selection(old_ticket)
                    self.selected = None
            if reload:
                self._load()
            return
        before = self.search_composer.expanded().strip()
        self.search_composer.handle(event)
        query = self.search_composer.expanded().strip()
        if query == before:
            return
        self._cancel_search_timer()
        self.pending, self.problem = "search_debounce", ""
        results = self.results

        def ready() -> None:
            results.put(("search_debounce", query))
            self.wake()

        self._search_timer = Timer(_SEARCH_DELAY, ready)
        self._search_timer.daemon = True
        self._search_timer.start()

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
                    from .kanban_lifecycle import WriteOutcomeError

                    value = WriteOutcomeError(
                        "Could not complete the Hermes Kanban action. Outcome unknown; check ticket state before continuing.",
                        outcome_kind="unknown",
                    )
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
            self._board_unloaded = False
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
        if self.page == "all_boards":
            return list(self.all_boards.tickets.values()) if self.all_boards is not None else []
        if (self.activity or not hasattr(self.client, "query")) and self.tickets:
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
        if self.page != "list":
            return ()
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
        elif len(self.marked) < _MARK_LIMIT:
            self.marked[current.ref] = current
        else:
            self.message = "Selection limit: 20 tickets. Unmark one or press x to clear."
            return
        self.message = f"{len(self.marked)} marked · o operations · x clear marks" if self.marked else "Marks cleared."

    def _mark_visible(self) -> None:
        visible = {ticket.ref: ticket for ticket in self._visible()}
        refs = dict.fromkeys(self.rendered_ticket_rows.values())
        added = skipped = 0
        for ref in refs:
            if ref in self.marked or ref not in visible:
                continue
            if len(self.marked) == _MARK_LIMIT:
                skipped += 1
                continue
            self.marked[ref] = visible[ref]
            added += 1
        self.message = f"{added} added · {len(self.marked)} marked" + (f" · {skipped} over limit" if skipped else "")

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
        if kind == "search_debounce":
            self._search_timer = None
            self.search_query = value
            self.index = self.first = 0
            self._load()
            return True
        if isinstance(value, AllBoardsNeedsYouResult):
            old = self.current()
            self.all_boards = value
            self._keep_selection(old)
            return True
        if isinstance(value, KanbanError):
            # Local import: lifecycle option construction also uses this module.
            from .kanban_lifecycle import WriteOutcomeError

            self._quick_action = ()
            self._refreshing_action = False
            if isinstance(value, WriteOutcomeError) and value.keep_receipt and self.selected and self.action:
                self._blocked_actions[self.selected.ref, self.action.key] = (str(value), value.receipt)
            if self.page == "subpage" and (on_err := getattr(self._subpage, "on_work_error", None)) is not None:
                on_err(str(value), refresh_required=isinstance(value, RefreshRequired))
                return True
            self.problem, self.message = str(value), ""
            self.refresh_required = isinstance(value, RefreshRequired) or kind == "action_refresh"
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
                if self.expand_ref is not None:
                    ref, self.expand_ref = self.expand_ref, None
                    if any(t.ref == ref for t in self._visible()):
                        self._keep_selection(Ticket(ref, "", ""))
                        self.selected = None
                    else:
                        # Outside this page: open it exactly, never act on an unrelated cursor row.
                        self.open_inspector(ref)
                elif self.page == "search":
                    self._keep_selection(None)
                elif self.has_controls:
                    # A refreshed page is not proof of deletion: filters and sort order can hide the target.
                    # Keep the exact opened target and snapshot; Hermes will reject a stale write.
                    if self.selected is not None and self.selected.ref.board != value.board:
                        self.mark_target_orphaned()
                    elif self._is_inspector():
                        self._keep_selection(self.selected)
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
                if self._refreshing_action:
                    self._refreshing_action = False
                    option = next((opt for opt in value.action_options if opt.action == self.action), None)
                    if option is None or not option.enabled:
                        self.refresh_required = True
                        self.problem = (option.disabled_reason if option else "") or "Action no longer available. Draft kept."
                    else:
                        self.action_option = option
                        self._reconfirm = True
                        self.message = "Refreshed read-only. Review the draft and confirm again."
                        if self.page == "profiles":
                            self.profile_index = 0
                elif self._quick_action:
                    keys, self._quick_action = self._quick_action, ()
                    option = next((opt for key in keys for opt in value.action_options if opt.action.key == key), None)
                    if option is None:
                        self.problem = "Shortcut unavailable for this ticket. Press a to check actions."
                        self.page = "list"
                        self.message, self.problem = self.problem, ""
                    elif not option.enabled:
                        self.page = "list"
                        self.message = option.disabled_reason or f"{option.action.label} is unavailable here."
                    else:
                        self._choose_action(option, back="list")
            else:
                self._cached_action_options_key = None
                self._cached_action_options = None
                self._render_detail = value.render_detail
            return True
        if isinstance(value, _SubpageLoaded):
            if value.generation != self.generation:
                return False
            back = "list" if value.back_page == "inspect" else value.back_page
            self.open_subpage(value.handler, back_page=back)
            if self._load_inspector_board:
                self._load_inspector_board = False
                self.request_refresh()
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
        self._reconfirm = False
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

    def _choose_action(self, option: ActionOption, *, back: str = "actions") -> None:
        if not option.enabled:
            self.problem = option.disabled_reason or f"{option.action.label} is unavailable here."
            return
        if self.selected and (blocked := self._blocked_actions.get((self.selected.ref, option.action.key))):
            self.problem = blocked[0]
            return
        if self.on_action is not None and self.selected is not None and self.on_action(self, self.selected, option):
            return
        self.action, self.action_option = option.action, option
        self._draft_back = back
        self.confirming_action = self._reconfirm = False
        self.pending_submit_text = None
        if option.action.key in {ASSIGN.key, "reassign"}:
            self.profile_index = 0
            self.page = "profiles"
        else:
            self.page, self.form = "form", Composer(records_history=False)
            self.draft_orphaned = self.form_suspended_by_size = False

    def _refresh_failed_action(self) -> None:
        assert self.selected is not None
        ref, board_info, generation = self.selected.ref, self.board_info, self.generation
        self._refreshing_action = True

        def read() -> _TicketLoaded:
            ticket = self.client.show(ref)
            return _TicketLoaded(ticket, generation, tuple(self.action_provider(ticket, board_info)))

        self._work("action_refresh", read)

    def _submit(self, text: str, *, confirmed: bool = False) -> None:
        action, ticket = self.action, self.selected
        assert action is not None and ticket is not None
        if self.refresh_required or self.draft_orphaned or self.form_suspended_by_size:
            return
        if (blocked := self._blocked_actions.get((ticket.ref, action.key))) is not None:
            self.problem = blocked[0]
            return
        if self.action_option is not None and not self.action_option.enabled:
            return
        optional_empty = self.action_executor is not None and action.key in {
            "wake", "promote", "request_review", "approve_review", "reclaim", "unassign", "archive",
        }
        if (not text.strip() and not optional_empty) or len(text) > INPUT_LIMIT:
            self.problem = f"Enter {action.field.lower()} (1–{INPUT_LIMIT} characters)."
            return
        if (self._reconfirm or (self.action_option is not None and self.action_option.confirm)) and not confirmed:
            self.confirming_action = True
            self.pending_submit_text = text
            self.problem = ""
            return
        self.confirming_action = False
        self._reconfirm = False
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
        self._reconfirm = False
        self.pending_submit_text = None
        self._cached_action_options_key = None
        self._cached_action_options = None
        self._render_detail = None
        self.action_index = self.top = 0
        self.actions_back = "list"
        self.detail_stack.clear()
        self.stop_live_follow()
        self._subpage = None
        self._quick_action = ()
        self._refreshing_action = False
        self.problem = ""
        self.refresh_required = False
        self.form_suspended_by_size = False
        self.draft_orphaned = False
        self._load_if_unloaded()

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
        step = step or (1 if char in ("j", "J") else -1 if char in ("k", "K") else 0)

        if self.page == "search":
            self._search_key(event, cancel=cancel, enter=enter)
            return True

        if self.pending:
            if cancel and not self.writing:
                if self.page == "list":
                    return False
                self.results = SimpleQueue()
                pending, self.pending = self.pending, ""
                if pending == "subpage" and self.page != "inspect":
                    return True  # the action menu is the pane's immediate parent
                if self.page == "all_boards":
                    self._leave_all_boards()
                    return True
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
            if self._is_inspector() and char in ("J", "K"):
                self._step_inspector(1 if char == "J" else -1)
            elif self._is_inspector() and char in ("i", "w"):
                self._ticket_hook(char)
            elif not self._subpage.handle_key(Key(ESCAPE) if cancel else event, rows):
                self.close_subpage()
            return True

        if self.page == "all_boards":
            if cancel or char in ("q", "N"):
                self._leave_all_boards()
            elif char == "r":
                self._load_all_boards()
            elif not self.problem:
                if enter and (ticket := self.current()) is not None:
                    self._open_cross_board(ticket)
                elif char == "i":
                    self._ticket_hook(char)
                elif plain and name in (PAGE_DOWN, PAGE_UP):
                    self._move_index(max(1, rows) * (1 if name == PAGE_DOWN else -1))
                elif step:
                    self._move_index(step)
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
                self._switch_board(chosen.slug)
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
            elif step or name in (PAGE_UP, PAGE_DOWN):
                self.top = max(0, self.top + (step or (1 if name == PAGE_DOWN else -1) * max(1, rows)))
            return True

        if self.page in ("form", "profiles"):
            if self.refresh_required or self.draft_orphaned:
                if cancel:
                    self._back_to_list()
                elif char == "r" and self.refresh_required and not self.draft_orphaned and self.selected and self.action:
                    if (self.selected.ref, self.action.key) not in self._blocked_actions:
                        self.confirming_action, self.pending_submit_text = False, None
                        self._refresh_failed_action()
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
                if self._draft_back == "list":
                    self._back_to_list()
                    return True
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

        if self.page == "inspect" and self.problem and char == "r" and self.selected:
            self.open_inspector(self.selected.ref, tab=self.inspector_tab)
        elif self.page == "details":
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
                self.inspector_tab = "overview"
                self._choose_action(opts[self.action_index])
        elif self.problem and char != "r":
            return True
        elif char == "a":
            self._open("actions")
        elif char in _SHORTCUTS:
            if self.current() is not None:
                self._quick_action = _SHORTCUTS[char]
                self._open("actions")
        elif char in ("i", "w"):
            self._ticket_hook(char)
        elif enter or char == "l":
            self._inspect_current("runs" if char == "l" else "overview")
        elif not self.activity and char and char in "123456":
            self._switch_tab(LENSES[int(char) - 1][0])
        elif not self.activity and char == "B":
            if self.previous_board:
                self._switch_board(self.previous_board)
            else:
                self.message = "No previous board. Use b to choose a board."
        elif not self.activity and char == "N":
            self._load_all_boards()
        elif not self.activity and isinstance(event, Key) and name == TAB and unmodified:
            self._cycle_lens(-1 if event.shift else 1)
        elif not self.activity and char == "n":
            self._switch_tab("all" if self.lens == "needs" else "needs")
        elif not self.activity and char == "b":
            self.page = "boards"
            self._load_boards()
        elif not self.activity and char == "/":
            self._search_before = self.search_query, self.current(), self.index, self.first
            self.page = "search"
            self.search_composer = Composer(records_history=False)
            if self.search_query:
                self.search_composer.replace(0, 0, self.search_query)
        elif not self.activity and char == "f":
            self.page = "filters"
            self.filter_index = _FILTER_STATUSES.index(self.status_filter) if self.status_filter in _FILTER_STATUSES else 0
        elif not self.activity and char == "?":
            self.page, self.top = "help", 0
        elif not self.activity and char == "c":
            if self.on_create is not None:
                self.on_create(self)
            else:
                self.message = "Create ticket: await Lane D shaping form or use hermes kanban create."
        elif plain and char == " ":
            self._toggle_mark()
        elif char == "M":
            self._mark_visible()
        elif char == "x":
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

    def _move_index(self, step: int) -> None:
        self.index = min(max(0, self.index + step), max(0, len(self._visible()) - 1))

    def _ticket_hook(self, key: str) -> None:
        ticket = self.target() if self.page != "all_boards" else self.current()
        callback = self.on_expand if key == "w" else self.on_stage_ticket
        if ticket is not None and callback is not None:
            callback(ticket.ref)
        elif ticket is not None:
            self.message = "Expand is unavailable." if key == "w" else "Chat staging is unavailable."

    def inline_hints(self) -> tuple[str, ...]:
        if self.writing:
            return ("Submitting to Hermes…", "Submitting…")
        if self.page == "search":
            return ("Live search · Enter keep · Esc restore", "↵ keep · Esc restore")
        if self.pending:
            return ("Reading Kanban… · Esc back", "Esc back")
        if self.refresh_required or self.draft_orphaned:
            if self.selected and self.action and (self.selected.ref, self.action.key) in self._blocked_actions:
                return ("Check ticket state · Esc discards draft, keeps receipt", "Esc discards draft")
            if self.draft_orphaned:
                return ("Target changed · Esc discards draft", "Esc discards draft")
            if self.page in {"form", "profiles"}:
                return ("r read-only refresh · Esc discards draft", "r refresh · Esc discard")
        if self.problem and self.page in {"list", "details", "actions", "inspect"}:
            return ("r retry · Esc back", "Esc back")
        if self.page == "subpage" and self._subpage is not None:
            return self._subpage.hints()
        if self.page == "all_boards":
            return ("Read-only · Enter open on its board · r refresh · Esc board", "↵ open · Esc board")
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
                    "Enter submit · Esc discards draft", "↵ submit · Esc discard")
        if self.page in {"actions", "profiles"}:
            if self.page == "profiles" and self.confirming_action:
                label = self.action.label if self.action else "Action"
                return (f"Confirm {label}? y confirm · Enter/Esc cancel", "y confirm · Esc cancel")
            return ("↑↓ choose · Enter continue · Esc back", "↵ continue · Esc")
        if self.page == "details":
            return ("↑↓ scroll · a actions · Esc back", "a actions · Esc")
        if not self.activity:
            return ("Enter inspect · l Runs · a actions · / search · 1–6 lens · ? keys · Esc composer",
                    "↵ inspect · a actions · ? keys · Esc", "a actions · Esc composer")
        extra = " · w expand" if self.on_expand else ""
        return (f"↑↓ select · Enter inspect · l Runs · a actions{extra} · Esc composer",
                f"↵ inspect{extra} · Esc", "a actions · Esc")

    @staticmethod
    def _verification_badge(status: str) -> str:
        if status in {"verified", "unverified", "failed"}:
            return f"[{status}]"
        return ""

    @staticmethod
    def _ticket_line(item: Ticket, cols: int, tag: str, style: Style, status_style: Style) -> Line:
        badge = KanbanView._verification_badge(item.verification_status)
        badge_suffix = f" {badge}" if badge and cols >= 36 else ""
        status = f" · {item.status}{badge_suffix}" if item.status and cols >= 36 else ""
        short_id = item.ref.id if len(item.ref.id) <= 14 else f"{item.ref.id[:4]}…{item.ref.id[-9:]}"
        identity = short_id + (f" {item.age}" if item.age else "")
        prefix = f"{tag}{identity} "
        room = cols - cell_width(prefix) - cell_width(status)
        if room < 4:
            status = ""
            room = cols - cell_width(prefix)
        label = item.title
        if item.summary and room >= 12:
            title_width = max(5, room // 2)
            title = truncate_line(_line(label, style), title_width)
            remainder = room - sum(cell_width(span.text) for span in title) - 3
            summary = truncate_line(_line(item.summary, status_style), remainder)
            row = (Span(prefix, style), *title, Span(" · ", status_style), *summary, Span(status, status_style))
        else:
            row = (Span(prefix, style), *truncate_line(_line(label, style), max(0, room)), Span(status, status_style))
        return truncate_line(row, cols)

    def activity_line(self, item: Ticket, theme: Theme, cols: int) -> Line:
        """Render a HUD ticket using the same metadata as the workspace list."""
        target = self.target()
        active = target is not None and target.ref == item.ref
        mark = CHOICE_MARK if active else "  "
        tag = "[x]" if item.ref in self.marked else "[bot]"
        style = theme.menu_current if active else theme.text
        return self._ticket_line(item, cols, f"  {mark}{tag} ", style, style if active else theme.hint)

    @staticmethod
    def anchor(item: Ticket, theme: Theme, cols: int) -> Line:
        inset = " " if cols < 36 else "  "
        if cols < 36:
            # At very small sizes the separate controls carry the exact target.
            # Keep the anchored title readable while editing a long draft.
            return truncate_line(_line(f"{inset}{CHOICE_MARK}{item.title}", theme.menu_current), cols)
        return KanbanView._ticket_line(item, cols, inset + CHOICE_MARK,
                                       theme.menu_current, theme.menu_current)

    def board_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        self.rendered_ticket_rows.clear()
        if room < 1:
            return []
        if self.page == "all_boards":
            return self._all_board_lines(cols, room, theme)
        if self.page == "subpage" and self._subpage is not None:
            return self._subpage.render_lines(cols, room, theme)
        if self.page in ("boards", "search", "filters", "help"):
            return self._workspace_overlay_lines(cols, room, theme)
        if self.has_controls:
            ticket = self.target()
            if ticket is None:
                return []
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
        needs = "?" if self.needs_you_count is None else f"{self.needs_you_count:,}"
        needs_badge = f" · Needs You: {needs}"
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
        if self.pending in {"list", "search_debounce"} or self.problem:
            return [head, _line(f"  {self.problem or 'Reading board…'}", theme.warn if self.problem else theme.hint)][-room:]
        if not items:
            if self.status_filter and not lens_accepts_status(self.lens, self.status_filter):
                empty = f"{self._lens_label()} excludes status {self.status_filter}. Change lens or filter."
            elif self.search_query or self.status_filter:
                empty = f"No matches in {self._lens_label()} with current search/status."
            elif self.lens == "needs":
                empty = "No blocked tickets need your input."
            else:
                empty = f"No tickets in {self._lens_label()}."
            rows = [head, _line(f"  {empty}", theme.hint)]
            if self.message:
                rows.append(_line(f"  {self.message}", theme.ok))
            return rows[-room:]
        prefix = [head, _line(f"  {self.message}", theme.ok)] if self.message and room > 2 else [head] if room > 1 else []
        return self._render_ticket_rows(items, prefix, cols, room, theme)

    def _render_ticket_rows(
        self, items: list[Ticket], prefix: list[Line], cols: int, room: int, theme: Theme,
    ) -> list[Line]:
        capacity = room - len(prefix)
        self.first = max(0, min(self.first, self.index, max(0, len(items) - capacity)), self.index - capacity + 1)
        for i in range(self.first, min(len(items), self.first + capacity)):
            item, active = items[i], i == self.index
            mark = CHOICE_MARK if active else "  "
            style = theme.menu_current if active else theme.text
            tag = item.ref.board if self.page == "all_boards" else "[x]" if item.ref in self.marked else "[bot]"
            if self.page != "search":
                self.rendered_ticket_rows[len(prefix)] = item.ref
            prefix.append(self._ticket_line(item, cols, f"  {mark}{tag} ", style,
                                            theme.menu_current if active else theme.hint))
        return prefix

    def _all_board_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        result = self.all_boards
        title = "All boards · Needs You (read-only)"
        if result is not None:
            title += f" · {sum(result.board_counts.values()):,} on readable boards"
        lines = [_line(f"  {title}", theme.heading)]
        if self.pending or self.problem or result is None:
            lines.append(_line(f"  {self.problem or 'Reading boards…'}", theme.hint))
            return [truncate_line(line, cols) for line in lines[:room]]
        else:
            if result.unreadable_boards:
                boards = ", ".join(result.unreadable_boards)
                lines.append(_line(f"  Unreadable ({len(result.unreadable_boards)}): {boards}", theme.warn))
            if result.truncated_boards:
                boards = ", ".join(result.truncated_boards)
                lines.append(_line(f"  Row limit ({len(result.truncated_boards)}): {boards}", theme.hint))
            if not result.tickets:
                lines.append(_line("  No Needs You tickets on readable boards.", theme.hint))
        prefix = [truncate_line(line, cols) for line in lines[:room]]
        return self._render_ticket_rows(self._visible(), prefix, cols, room, theme) if len(prefix) < room else prefix

    def _workspace_overlay_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        if self.page == "search":
            assert self.search_composer is not None
            text, at = self.search_composer.text, self.search_composer.caret
            prompt = truncate_line(_line(f"  / {text[:at]}▏{text[at:]}", theme.text), cols)
            return [prompt, *self._list_lines(cols, room - 1, theme)] if room > 1 else [prompt]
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
            head = truncate_line(_line(f"  {self._lens_label()} ∩ status · x clear", theme.heading), cols)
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
            _line("  Enter inspect · l Runs · J/K ticket", theme.text),
            _line("  1–6 lens · Tab/n cycle · / search", theme.text),
            _line("  f status within lens · b board · B previous", theme.text),
            _line("  a actions · u reply · y approve · g assign", theme.text),
            _line("  Space mark · M visible · x clear · o operations", theme.text),
            _line("  N all boards · i stage · w expand", theme.text),
            _line("  c create · r refresh · Esc back", theme.text),
            _line("  Copy items do not write. Unavailable items explain why.", theme.hint),
        ]
        start = min(self.top, max(0, len(help_rows) - room))
        return [truncate_line(line, cols) for line in help_rows[start:start + room]]

    def inline_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        if room < 1:
            if self.page in {"form", "profiles"}:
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
            scope = truncate_line(note(f"Actions · {ticket.ref.board}/{ticket.ref.id}", theme.heading), cols)
            if room == 1:
                if not opts:
                    return [scope]
                opt = opts[self.action_index]
                return [truncate_line(_line(f"{CHOICE_MARK}{ticket.ref.board}/{ticket.ref.id} {opt.action.label}",
                                            theme.menu_current if opt.enabled else theme.hint), cols)]
            if not opts:
                return [scope, *wrap("No actions available for this ticket.", theme.hint)[:room - 1]]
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
            start = max(0, self.action_index - room + 2)
            return [scope, *lines[start:start + room - 1]]
        if self.page == "profiles":
            self.form_suspended_by_size = False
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

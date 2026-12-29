"""The `/sessions` picker: Hermes' stored sessions in the slot, filtered as you type.

`session.list` answers with the person's stored sessions, most recently
active first. The picker groups them under a muted heading for the local day
each started (`DAY_GROUPS`: today, yesterday, the rest of the past week,
earlier), keeping Hermes' order inside a group, and shows each as one row: its
title, or the first prompt when it has no title, then its age and its message
count, each right-aligned in a column of its own. It marks the session this
TUI is in and returns the id the person picked. Its last row is the filter
(`filter_line`), drawn where the composer is, which the app hides while a
picker is open. It holds no IO: the app sends the list call, feeds keys in,
and runs the switch with the id it gets back.

Keys: Up/Down move one session, PageUp/PageDown one page, past the headings;
printable text filters (exact titles, title prefixes, other title substrings,
first prompt or id, then fuzzy matches, ignoring case), keeping groups
within each match level, and Backspace takes a filter
character back; Enter picks the highlighted row; Esc or Ctrl+C closes.
Ctrl+G loads older conversations when offered; the filter applies to all loaded rows.

Ctrl+R renames the highlighted session: the filter row becomes its title,
prefilled with the one it has, Enter asks for the rename (`RENAME`, an empty
title is refused here) and Esc or Ctrl+C puts the filter back. Ctrl+D deletes
it: the first press says on the row that a second deletes, the second asks for
the delete (`DELETE`), and any other key takes the first back. If a lost
turn blocks the delete, the row can ask for a third Ctrl+D to discard that
turn and any counted queued inputs, then delete. The session this TUI is in
is never deleted here, and its row says so. The app sends
the call and tells the picker how it went (`renamed`, `deleted`, `refused`):
a refusal stays on the row until the next key, as opencode's session list
does (`packages/tui/src/component/dialog-session-list.tsx`).

`/resume` draws it as Claude Code draws its own resume picker (`lines(...,
cards=True)`, where the app gives it most of the screen, `layout.tall_cap`):
an inset rule, `Resume session (3 of 12)`, the filter in a rounded search box
with the caret in it, then one card per session, its name on one row and
`2 days ago · 14 messages · tui` muted under it (each wrapped onto a second
row when long, `CARD_WRAP_ROWS`), a blank row between two cards, under the
same day headings, and its keys wrapped under the list (`CARD_KEYS`, which
the info line then leaves out). `↑` and `↓` stand in the pointer's column of
the first and last card shown while more sit above or below. Where the cards
do not fit (`fits_cards`: two cards and the keys, `CARDS_MIN_COLS` columns)
it falls back to the one-row list over the filter row above.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
import math

from .composer import PROMPT
from .frame import RULE, rule_line
from .fuzzy import subsequence_tail
from .keys import BACKSPACE, CHAR, DOWN, ENTER, ESCAPE, PAGE_DOWN, PAGE_UP, TAB, UP, Key, Paste, list_nav_step
from .prompts import CHOICE_MARK
from .session_projects import Project, Projects
from .style import Line, Span, Style
from .theme import Theme, profile_style
from .width import cell_width, truncate, truncate_line, wrap

PICK = "pick"
LOCAL_HISTORY = "local_history"
CLOSE = "close"
LOAD_OLDER = "load_older"
RENAME = "rename"  # with the session's stored id and the title typed for it
DELETE = "delete"  # with the session's stored id, once a second Ctrl+D confirmed it
CURRENT_MARK = "●"
# Its keys, longest first: on the info line while it is open.
KEYS = (
    "↑↓ move · enter switches · ctrl+r renames · ctrl+d deletes · esc closes",
    "↑↓ move · enter switches · esc closes", "↑↓ enter switches · esc closes", "esc closes",
)
# Its keys while the filter row is a session's title (Ctrl+R).
RENAME_KEYS = ("enter renames · esc cancels", "esc cancels")
SET_PROJECT = "set-project"
SAVING_PROJECT = "saving project…"
REMOVE_PROJECT = "Remove from project"
FOLDER_GONE = "Folder is gone: Hermes moves it too"
FOLDER_STAYS = "Folder stays · Tab: move folder too"
FOLDER_MOVES = "[x] Move folder too · Tab: keep it"
CHOOSE_PLACEHOLDER = "Type to find a project"
CHOOSE_KEYS = ("enter sets · tab moves folder too · esc back", "enter sets · tab folder · esc back", "esc back")
PROJECT_NEEDS_SHARED = "Projects change only through the shared Hermes gateway"
FOLDER_BUSY = "Turn running: nothing changed. Move the folder when it ends"
RENAME_PLACEHOLDER = "type the session's new title"
# What a row says in place of its age and message count.
DELETE_CONFIRM = "press ctrl+d again to delete"
DISCARD_DELETE_CONFIRM = "Ctrl+D: delete, discard lost turn"
DISCARD_QUEUE_DELETE_CONFIRM = "Ctrl+D: delete, discard turn+{count} queued"
CURRENT_NOT_DELETED = "the session you are in is not deleted from here"
EMPTY_TITLE = "a title cannot be empty"
RENAMING = "renaming…"
DELETING = "deleting…"
DISCARDING = "discarding inputs and deleting…"
FILTER_PROMPT = PROMPT  # the composer's mark, on the row that stands where the composer was
FILTER_PLACEHOLDER = "type to filter"
# The filter row while the picker waits for typing to stop before it takes keys (`SessionPicker.waiting`).
WAITING_PLACEHOLDER = "↑↓ to pick · keep typing to stay in your prompt"
# The sessions' day groups, by the local calendar day a session started: today, yesterday, the five days before
# (the past week), and everything older or of no known start.
DAY_GROUPS = ("Today", "Yesterday", "Previous 7 days", "Earlier")
# The session this TUI is in heads the list under a group of its own: Hermes' rows carry no last activity, so by its
# start a long session resumed today would sink under `Earlier`.
CURRENT_GROUP = "Current"
CURRENT_LABEL = "this session"  # the current session's name while it has no title, in place of its id
# A start time past this many seconds is in milliseconds (1e11 s is past the year 5000).
MILLISECONDS_FROM = 1e11
# A picker draws a rule under its header, and then one over its filter row, while it keeps at least this many list
# rows: one more row of room never shows one fewer row of list.
RULED_MIN_ROWS = 3
# Its rules are set in by one cell on each side, as its header is, so no row of it starts as the composer's rules do.
RULE_INSET = " "
# Between a session row's age column and its message-count column.
COLUMN_GAP = "   "
# The card layout (`lines(..., cards=True)`), Claude Code's resume picker: its header, the search box's glyph and
# placeholder (and the rename's), the cards' indent, and the least room it is drawn in.
CARDS_TITLE = "Resume session"
SEARCH_GLYPH = "⌕ "
SEARCH_PLACEHOLDER = "Search…"
RENAME_GLYPH = "✎ "
CARD_INDENT = "  "
MORE_ABOVE = "↑ "
MORE_BELOW = "↓ "
META_SEPARATOR = " · "
CARDS_HEAD_ROWS = 6  # the rule, the header, the box's three rows and the blank row under it
CARDS_TWO_ROWS = 5  # two cards and the blank row between them: the least list the cards are drawn with
CARD_WRAP_ROWS = 2  # the rows a card's name, and then its facts, wrap onto before the rest is cut with `…`
CARDS_MIN_COLS = 30
# The cards' keys, wrapped at the separators under the list as Claude Code wraps its own (the info line then says
# none): while the search box filters, and while it holds a new title (Ctrl+R).
CARD_KEYS = ("↑↓ to move", "Enter to switch", "Ctrl+R to rename", "Ctrl+D to delete", "Type to search", "Esc to cancel")
CARD_RENAME_KEYS = ("Enter to rename", "Esc to cancel")
READ_ONLY_META = "read-only"  # a card's facts for a session another runtime holds open (`SessionRow.read_only`)


@dataclass(frozen=True)
class SessionRow:
    id: str
    title: str
    preview: str
    started_at: float
    message_count: int
    # The conversation's latest activity, which orders the rows: a listed session is as new as its last message,
    # not as its start.
    activity_at: float = 0.0
    # The gateway can explicitly deny resume and editing while still supplying history.
    resumable: bool = True
    owner_runtime: str = ""
    source: str = ""  # where it was started (`tui`, `cli`, a messaging platform), as `session.list` names it
    profile: str = ""
    lineage: frozenset[str] = frozenset()
    local: object | None = None  # picker-local capability; local rows never carry a gateway id
    running: bool = False  # gateway-reported turn activity, not whether another viewer has the session open
    unseen: bool = False  # OMH-only unseen visible conversation activity in a verified local store
    needs_you: bool = False  # authoritative `session.active_list` status == "waiting"

    @property
    def key(self) -> object:
        return self.local if self.local is not None else self.id

    @property
    def label(self) -> str:
        """What the row is called: the title, else the first prompt, else the id."""
        return (self.title or self.preview or self.id).strip().split("\n", 1)[0]

    @property
    def read_only(self) -> bool:
        """Whether this row lacks gateway authorization to resume or edit."""
        return self.local is not None or not self.resumable or self.owner_runtime == "other"


@dataclass(frozen=True)
class PickerAction:
    kind: str  # PICK, CLOSE, LOAD_OLDER, RENAME, DELETE or SET_PROJECT
    session_id: str = ""
    title: str = ""  # RENAME's new title
    local: object | None = None
    lost_turn: dict[str, object] | None = None  # DELETE's optional, explicitly confirmed paused inputs
    project_id: str = ""  # SET_PROJECT's target; "" takes the session out of its project
    folder: str = ""  # SET_PROJECT's "move folder too": the project's primary folder, else ""


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def _seconds(value: object) -> float:
    """A start time in seconds: one given in milliseconds is scaled down, and one no calendar holds (inf, nan, a
    year past 9999) is unknown, 0."""
    number = _number(value)
    number = number / 1000 if number > MILLISECONDS_FROM else number
    if not math.isfinite(number):
        return 0.0
    try:
        date.fromtimestamp(number)
    except (ValueError, OverflowError, OSError):
        return 0.0
    return number


def session_rows(result: Mapping[str, object], *, profile: str = "") -> list[SessionRow]:
    """The rows of a `session.list` answer, in its order; rows without an id are skipped."""
    sessions = result.get("sessions")
    if not isinstance(sessions, list):
        return []
    rows: list[SessionRow] = []
    for entry in sessions:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
            continue
        title = entry.get("title")
        preview = entry.get("preview")
        source = entry.get("source")
        names = [entry.get(key) for key in ("id", "resolved_id", "_lineage_root_id")]
        if isinstance(entry.get("_lineage_ids"), list):
            names.extend(entry["_lineage_ids"])
        rows.append(
            SessionRow(
                id=entry["id"],
                title=title if isinstance(title, str) else "",
                preview=preview if isinstance(preview, str) else "",
                started_at=_seconds(entry.get("started_at")),
                message_count=int(_number(entry.get("message_count"))),
                # The activity the gateway child merged (`activity_at`), else a shared gateway's own picker field
                # (`last_active_at`, what a stock Hermes answers `picker: true` with), else the start.
                activity_at=_seconds(entry.get("activity_at")) or _seconds(entry.get("last_active_at"))
                or _seconds(entry.get("started_at")),
                resumable=entry.get("resumable") is not False,
                owner_runtime=entry["owner_runtime"] if isinstance(entry.get("owner_runtime"), str) else "",
                running=entry.get("running") is True,
                source=" ".join(source.split())[:24] if isinstance(source, str) else "",
                profile=profile,
                lineage=frozenset(name for name in names if isinstance(name, str) and name),
            )
        )
    return rows


def active_waiting_ids(result: Mapping[str, object]) -> frozenset[str]:
    """Session ids and keys from a `session.active_list` answer whose status is `waiting`."""
    sessions = result.get("sessions")
    if not isinstance(sessions, list):
        return frozenset()
    ids: set[str] = set()
    for entry in sessions:
        if not isinstance(entry, dict) or entry.get("status") != "waiting":
            continue
        for field_name in ("id", "session_key"):
            value = entry.get(field_name)
            if isinstance(value, str) and value:
                ids.add(value)
    return frozenset(ids)


def day_group(started_at: float, now: float) -> int:
    """Which of `DAY_GROUPS` a session that started at `started_at` is in at `now`, by the local calendar."""
    if started_at <= 0:
        return len(DAY_GROUPS) - 1
    try:
        days = (date.fromtimestamp(now) - date.fromtimestamp(started_at)).days
    except (ValueError, OverflowError, OSError):  # a start no calendar holds is no known start
        return len(DAY_GROUPS) - 1
    return 0 if days <= 0 else 1 if days == 1 else 2 if days < 7 else 3


def age_text(started_at: float, now: float) -> str:
    """`just now`, `5m ago`, `3h ago`, `2d ago`; "" when the start time is unknown (none, or not a finite number)."""
    if not math.isfinite(started_at) or started_at <= 0:
        return ""
    seconds = max(0, int(now - started_at))
    for size, suffix in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{suffix} ago"
    return "just now"


def age_words(started_at: float, now: float) -> str:
    """The card's age, in words as Claude Code's picker says it: `just now`, `5 minutes ago`, `1 hour ago`, `3 days
    ago`, `2 weeks ago`, `4 months ago`, `1 year ago`; "" when the start time is unknown."""
    if not math.isfinite(started_at) or started_at <= 0:
        return ""
    seconds = max(0, int(now - started_at))
    days = seconds // 86400
    for count, unit in ((days // 365, "year"), (days // 30, "month"), (days // 7 if days >= 7 else 0, "week"),
                        (days, "day"), (seconds // 3600, "hour"), (seconds // 60, "minute")):
        if count >= 1:
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return "just now"


def filter_line(query: str, width: int, theme: Theme, placeholder: str = FILTER_PLACEHOLDER) -> Line:
    """A picker's last row: what typing filters it by, or how to start, after the composer's prompt glyph."""
    typed = Span(query, theme.text) if query else Span(placeholder, theme.hint)
    return truncate_line((Span(FILTER_PROMPT, theme.prompt), typed), width)


def pointer(highlighted: bool, theme: Theme) -> Span:
    """A menu or picker row's first column: `❯` on the highlighted row (the choice prompts' mark), blank on the rest."""
    return Span(CHOICE_MARK if highlighted else " " * len(CHOICE_MARK), theme.menu_current)


def picker_row(
    highlighted: bool, lead: str, label: str, meta: str, width: int, theme: Theme, meta_style: Style | None = None,
) -> Line:
    """One picker row, with no fill (`theme.menu`): the pointer, `lead` (a mark or a number) and `label`, then `meta`
    set right. The highlighted row's name is bold in the accent and its meta in the text colour; every other row's
    meta is muted. `meta_style`, when given, is the meta's on every row (a note the row says)."""
    name = theme.menu_current if highlighted else theme.menu
    words = meta_style or (theme.text if highlighted else theme.muted)
    head = pointer(highlighted, theme)
    meta = f" {meta} " if meta else " "
    room = width - cell_width(head.text) - cell_width(lead) - cell_width(meta)
    if room < 8:
        return truncate_line((head, Span(lead + label, name)), width)
    label = truncate(label, room)
    return (head, Span(lead + label, name), Span(" " * (room - cell_width(label)) + meta, words))


def note_row(highlighted: bool, lead: str, label: str, note: str, width: int, theme: Theme, style: Style) -> Line:
    """A row's note beside its label, or alone on the row where both do not fit: a note can ask for the key
    that deletes, so it never drops."""
    head = pointer(highlighted, theme)
    if width - cell_width(head.text) - cell_width(lead) - cell_width(f" {note} ") < 8:
        return truncate_line((head, Span(note, style)), width)
    return picker_row(highlighted, lead, label, note, width, theme, style)


def picker_rule(width: int, theme: Theme) -> Line:
    """A picker's rule: `RULE` across `width` but for `RULE_INSET` at either end, muted."""
    inset = cell_width(RULE_INSET)
    return (Span(RULE_INSET + RULE * max(width - 2 * inset, 0), theme.muted),)


@dataclass(frozen=True)
class PickerFrame:
    lines: list[Line]
    caret: tuple[int, int] | None  # (row, col) at the end of the filter row's text; None with no filter row drawn
    page: int  # list rows shown: what PageUp and PageDown move by


def picker_frame(
    head: Line,
    count: int,
    index: int,
    row: Callable[[int], Line],
    empty: str,
    query: str,
    width: int,
    theme: Theme,
    max_rows: int,
    heading: Callable[[int], bool] | None = None,
    placeholder: str = FILTER_PLACEHOLDER,
    framed: bool = False,
) -> PickerFrame:
    """A picker's rows within `max_rows`, the same for every picker.

    A header (`head`), the `count` list rows `row` draws scrolled so the
    highlighted `index` shows (`empty` when there are none), then the
    filter row, its caret at the end of what was typed so an IME pre-edit
    shows there. A rule (`picker_rule`) sets the list off from the header,
    and then one from the filter row, while `RULED_MIN_ROWS` list rows
    still fit; with less room the rules go first. With two rows or fewer
    the header goes too, so the highlighted row stays. A list row that
    only heads the rows after it (`heading`) is never the last row shown
    while its rows are below: that row is left blank instead, so the list
    never scrolls a heading above the highlighted row out of view and the
    frame keeps its height.
    """
    if max_rows <= 0:
        return PickerFrame([], None, 1)
    current = (lambda number: truncate_line(row(number), width)) if count else (lambda number: (Span(empty, theme.muted),))
    caret = min(cell_width(FILTER_PROMPT) + cell_width(query), max(width - 1, 0))
    if max_rows <= 2:
        lines = [current(index), filter_line(query, width, theme, placeholder)][:max_rows]
        return PickerFrame(lines, (1, caret) if max_rows == 2 else None, 1)
    header = truncate_line(head, width)
    rule = picker_rule(width, theme)
    above = [rule] if max_rows - 3 >= RULED_MIN_ROWS else []
    below = [rule] if max_rows - 4 >= RULED_MIN_ROWS else []
    foot: list[Line] = []
    if framed and below and max_rows - 5 >= RULED_MIN_ROWS:
        # `framed`: the filter row stands where the composer did, so it sits in the composer's own frame: its rules
        # full width in the rule colour, one over the row and one under it.
        below = [rule_line(width, theme)]
        foot = [rule_line(width, theme)]
    body = max_rows - 2 - len(above) - len(below) - len(foot)
    start = min(max(index - body + 1, 0), max(count - body, 0))
    end = min(start + body, count)
    rows = [current(number) for number in range(start, end)] if count else [current(0)]
    if heading is not None and end < count and end - 1 != index and heading(end - 1):
        rows[-1] = ()
    lines = [header, *above, *rows, *below, filter_line(query, width, theme, placeholder)]
    return PickerFrame([*lines, *foot], (len(lines) - 1, caret), body)


def _ctrl(event: Key | Paste, char: str) -> bool:
    """Whether `event` is Ctrl+`char`, with no Alt."""
    return isinstance(event, Key) and event.name == CHAR and event.ctrl and not event.alt and event.char == char


def _messages(count: int, digits: int) -> str:
    """`12 messages`, the count right-aligned in `digits` cells and `1 message ` padded to the plural's width."""
    return f"{count:>{digits}} message{' ' if count == 1 else 's'}"


def _matches(needle: str, value: str) -> bool:
    """Check for scattered characters after literal matches have already been ranked."""
    value = value.casefold()
    if len(needle) > len(value):
        return False
    start = 0
    for char in needle:
        at = value.find(char, start)
        if at < 0:
            return False
        start = at + 1
    return True


_FUZZY = 4


def _match_rank(needle: str, row: SessionRow, *, table: bool) -> int:
    """Rank literal matches first. Callers verify scattered matches separately."""
    title = row.title.strip().casefold()
    if title == needle:
        return 0
    if title.startswith(needle):
        return 1
    if needle in title:
        return 2
    if needle in row.preview.casefold() or needle in row.id.casefold():
        return 3
    if table and any(needle in name.casefold() for name in row.lineage if name != row.id):
        return 3
    return _FUZZY


def _match_groups(rows: list[SessionRow], needle: str, *, table: bool) -> list[list[SessionRow]]:
    """Keep the usual profile or day ordering within each level of relevance."""
    if not needle:
        return [rows]
    groups: list[list[SessionRow]] = [[] for _ in range(_FUZZY + 1)]
    for row in rows:
        groups[_match_rank(needle, row, table=table)].append(row)
    if table:
        # Thousands of local rows: check for a subsequence without building a score matrix.
        groups[_FUZZY] = [row for row in groups[_FUZZY] if any(
            _matches(needle, value) for value in (row.title, row.preview, row.id, *row.lineage))]
    else:
        groups[_FUZZY] = subsequence_tail(groups[_FUZZY], needle, lambda row: (row.title, row.preview, row.id))
    return [group for group in groups if group]


@dataclass
class SessionPicker:
    rows: list[SessionRow]
    current: str  # the stored id of the session this TUI is in
    query: str = ""
    index: int = 0
    page: int = 1  # rows the last render showed; PageUp/PageDown move by this many
    caret: tuple[int, int] | None = None  # the last render's caret, at the end of its filter row
    now: float = 0.0  # the last render's clock, which the day groups count from; 0 keeps the list order
    # Opened while the person was typing: keys go on to the composer until typing stops (`App._picker_takes`).
    waiting: bool = False
    renaming: str = ""  # the id whose title the filter row holds (Ctrl+R); "" while it filters
    title: str = ""  # the title typed for `renaming`
    arming: str = ""  # the id a first Ctrl+D asked about; a second deletes it
    awaiting_discard: str = ""  # a delete in flight whose refusal the person is still waiting on
    discard: PickerAction | None = None  # armed by that refusal, consumed by the next picker key
    notes: dict[str, str] = field(default_factory=dict)  # id -> what its row says until the next key
    out: dict[str, str] = field(default_factory=dict)  # id -> RENAMING or DELETING while its call is out
    card_height: int = 0  # the tallest the cards have been drawn (`card_lines`), which they keep while open
    next_page: str = ""  # the shared-gateway child's opaque continuation, not the owner's cursor
    loading_older: bool = False
    older_problem: str = ""
    profiles: tuple[str, ...] | None = None  # None is the unchanged /resume picker; () is inventory loading
    profile_index: int = 0  # 0 is All local profiles
    inventory_status: str = ""
    gateway_status: str = ""
    history_status: str = ""
    gateway_loading: bool = False
    gateway_profile: str = ""
    opening_local: SessionRow | None = None
    open_pages_left: int = 0
    open_deadline: float = 0.0  # only armed while opening_local is set
    deleted_inventory: set[tuple[str, str]] = field(default_factory=set)
    waiting_by_profile: dict[str, frozenset[str]] = field(default_factory=dict)
    projects: Projects | None = None  # None draws no project column
    project_editable: bool = True  # the shared gateway child alone implements session.project
    choosing: str = ""  # the id Ctrl+E is picking a project for; "" while it lists sessions
    choice: int = 0
    choice_query: str = ""
    move_folder: bool = False
    _focus_on_arrival: bool = field(default=True, init=False, repr=False)
    _status_row: bool = field(default=False, init=False, repr=False)
    _table_cache: tuple[tuple[str, str, str], list[SessionRow]] | None = field(
        default=None, init=False, repr=False, compare=False)

    @property
    def scoped_profile(self) -> str:
        return self.profiles[self.profile_index - 1] if self.profiles and self.profile_index else ""

    @property
    def partial(self) -> bool:
        return self.inventory_status.startswith("Partial") or self.gateway_status.startswith(
            ("Gateway list unavailable", "Gateway list did not answer"))

    def selected(self) -> SessionRow | None:
        shown = self.visible()
        return shown[min(self.index, len(shown) - 1)] if shown else None

    @staticmethod
    def same_lineage(left: SessionRow, right: SessionRow) -> bool:
        return bool(left.profile and left.profile == right.profile and left.lineage & right.lineage)

    def _restore_selection(self, selected: SessionRow | None) -> None:
        shown = self.visible()
        if self.profiles is not None and self._focus_on_arrival and not self.query:
            for i, row in enumerate(shown):
                if self._current(row):
                    self.index = i
                    self._focus_on_arrival = False
                    return
        self.index = next((i for i, row in enumerate(shown) if selected is not None and (
            row.key == selected.key or self.same_lineage(row, selected))), 0)
        if self._focus_on_arrival and self.query and self.index:
            # A stronger match may arrive with the other half of the inventory.
            needle, table = self.query.casefold(), self.profiles is not None
            if _match_rank(needle, shown[0], table=table) < _match_rank(needle, shown[self.index], table=table):
                self.index = 0

    def add_local(self, profiles: list[str], rows: list[SessionRow]) -> None:
        """Only the authenticated list contributes actions; matching local rows supply display metadata."""
        selected = self.selected()
        self.profiles = tuple(profiles)
        owner_rows, self.rows = self.rows, [row for row in rows if not self._inventory_deleted(row)]
        self._merge_gateway(owner_rows)
        self._restore_selection(selected)

    def _inventory_deleted(self, row: SessionRow) -> bool:
        return any((row.profile, name) in self.deleted_inventory for name in row.lineage)

    def _merge_gateway(self, rows: list[SessionRow]) -> None:
        self._table_cache = None
        existing = {row.id: i for i, row in enumerate(self.rows) if row.local is None}
        local_by_name = {(row.profile, name): row for row in self.rows if row.local is not None for name in row.lineage}
        gateway_by_name = {(row.profile, name): i for i, row in enumerate(self.rows) if row.local is None and row.profile
                           for name in row.lineage}
        claimed: set[object] = set()
        for row in rows:
            if (self.profiles is None and row.id in existing) or self._inventory_deleted(row):
                continue
            incoming_id = row.id
            locals_by_key = {local_by_name[(row.profile, name)].key: local_by_name[(row.profile, name)]
                             for name in sorted(row.lineage) if (row.profile, name) in local_by_name}
            for local in locals_by_key.values():
                claimed.add(local.key)
                row = replace(row, title=row.title or local.title, preview=row.preview or local.preview,
                              source=row.source or local.source, activity_at=max(row.activity_at, local.activity_at),
                              lineage=row.lineage | local.lineage, running=row.running or local.running,
                              unseen=row.unseen or local.unseen)
            same = {gateway_by_name[(row.profile, name)] for name in row.lineage if (row.profile, name) in gateway_by_name}
            if incoming_id in existing:
                same.add(existing[incoming_id])
            if same:
                index = min(same, key=lambda i: (self.rows[i].id != self.current, i))
                read_only = row.read_only or any(self.rows[i].read_only for i in same)
                for duplicate in same - {index}:
                    other = self.rows[duplicate]
                    claimed.add(other.key)
                    row = replace(row, lineage=row.lineage | other.lineage)
                    for known_id, known_index in existing.items():
                        if known_index == duplicate:
                            existing[known_id] = index
                previous = self.rows[index]
                row = replace(previous, title=previous.title or row.title, preview=previous.preview or row.preview,
                              source=previous.source or row.source, activity_at=max(previous.activity_at, row.activity_at),
                              lineage=previous.lineage | row.lineage, resumable=not read_only,
                              running=previous.running or row.running or any(self.rows[i].running for i in same),
                              unseen=previous.unseen or row.unseen or any(self.rows[i].unseen for i in same))
                self.rows[index] = row
            else:
                index = len(self.rows)
                self.rows.append(row)
            existing[incoming_id] = index
            if row.profile:
                gateway_by_name.update(((row.profile, name), index) for name in row.lineage)
        self.rows = [row for row in self.rows if row.key not in claimed]
        if self.waiting_by_profile:
            self.rows = [
                replace(row, needs_you=self._matches_waiting(row, self.waiting_by_profile[row.profile]))
                if row.profile in self.waiting_by_profile else row
                for row in self.rows
            ]

    @staticmethod
    def _matches_waiting(row: SessionRow, waiting: frozenset[str]) -> bool:
        return bool(row.id in waiting or (row.lineage & waiting))

    def _needs_you(self, row: SessionRow) -> bool:
        return row.needs_you

    def set_waiting(self, profile: str, waiting_ids: Iterable[str]) -> None:
        """Apply an authoritative `session.active_list` waiting snapshot for `profile`, clearing any stale tags."""
        waiting = frozenset(name for name in waiting_ids if isinstance(name, str) and name)
        selected = self.selected()
        self.waiting_by_profile[profile] = waiting
        self._table_cache = None
        self.rows = [
            replace(row, needs_you=self._matches_waiting(row, waiting)) if row.profile == profile else row
            for row in self.rows
        ]
        self._restore_selection(selected)

    def add_older(self, rows: list[SessionRow], next_page: str) -> None:
        """Merge a gateway page, preserving selection once the initial highlight is set."""
        selected = self.selected()
        self._merge_gateway(rows)
        self.next_page, self.loading_older, self.older_problem = next_page, False, ""
        self._restore_selection(selected)

    def _older_hint(self) -> str:
        if self.loading_older:
            return "Loading older sessions…"
        if self.older_problem:
            return self.older_problem
        return "Ctrl+G loads older" if self.next_page else ""

    def visible(self) -> list[SessionRow]:
        """Filtered rows in table order, or in day groups for the gateway-only picker."""
        scope = self.scoped_profile
        if self.profiles is not None:
            cache_key = (scope, self.query.casefold(), self.current)
            if self._table_cache is not None and self._table_cache[0] == cache_key:
                return self._table_cache[1]
            rows = [row for row in self.rows if row.profile == scope] if scope else self.rows
            shown = [row for group in _match_groups(rows, cache_key[1], table=True)
                     for row in self._table_order(group, scope)]
            self._table_cache = cache_key, shown
            return shown
        groups = _match_groups(self.rows, self.query.casefold(), table=False)
        return [row for group in groups for row in (sorted(group, key=self._rank) if self.now > 0 else group)]

    def _table_order(self, rows: list[SessionRow], scope: str) -> list[SessionRow]:
        shown = sorted(rows, key=lambda row: (
            not self._needs_you(row), bool(scope) and not self._current(row), -(row.activity_at or row.started_at)))
        if not scope:
            # First encounter ranks each profile by its newest row in that section, before promoting current.
            tagged: dict[str, list[SessionRow]] = {}
            untagged: dict[str, list[SessionRow]] = {}
            for row in shown:
                (tagged if self._needs_you(row) else untagged).setdefault(row.profile, []).append(row)
            shown = [
                row for section in (tagged, untagged) for group in section.values()
                for row in sorted(group, key=self._current, reverse=True)
            ]
        return shown

    def _current(self, row: SessionRow) -> bool:
        if row.local is None:
            return row.id == self.current or (self.profiles is not None and self.current in row.lineage)
        return (self.profiles is not None and bool(self.gateway_profile) and row.profile == self.gateway_profile
                and bool(self.current) and self.current in row.lineage)

    def _rank(self, row: SessionRow) -> int:
        return -1 if row.id == self.current else day_group(row.activity_at or row.started_at, self.now)

    def _group(self, row: SessionRow) -> str:
        return CURRENT_GROUP if row.id == self.current else DAY_GROUPS[day_group(row.activity_at or row.started_at, self.now)]

    def handle_key(self, event: Key | Paste) -> PickerAction | None:
        """Apply one key; a `PickerAction` when the person picked a row, closed the picker, or asked for a rename or
        a delete (the picker stays open for those)."""
        self.notes.clear()  # what a row said lasts until the next key
        deleting = _ctrl(event, "d")
        if not deleting:
            self.awaiting_discard = ""
        discard, self.discard = self.discard, None
        if discard is not None:  # as a first Ctrl+D: any other key takes the offer back and does nothing more
            row = self.selected()
            if (deleting and row is not None and row.id == discard.session_id and not row.read_only
                    and not self._current(row)):
                return discard
            return None
        if self.renaming:
            return self._title_key(event)
        if self.choosing:
            return self._choice_key(event)
        if self.arming:  # any key but a second Ctrl+D takes the first back, and does nothing more
            armed, self.arming = self.arming, ""
            return PickerAction(DELETE, armed) if deleting else None
        if isinstance(event, Paste):
            self._filter(self.query + event.text.split("\n", 1)[0])
            return None
        if event.name == ESCAPE or _ctrl(event, "c"):
            return PickerAction(CLOSE)
        if _ctrl(event, "g") and self.next_page and not self.loading_older:
            self._focus_on_arrival = False
            return PickerAction(LOAD_OLDER)
        if self.profiles and event.name == TAB and not (event.alt or event.ctrl):
            self._focus_on_arrival = False
            selected = self.selected()
            self.profile_index = (self.profile_index + (-1 if event.shift else 1)) % (1 + len(self.profiles))
            self._restore_selection(selected)
            return None
        shown = self.visible()
        if _ctrl(event, "e") and not (event.shift or event.reported_shift) and self.projects is not None:
            self._focus_on_arrival = False
            if shown:
                row = shown[min(self.index, len(shown) - 1)]
                if not row.read_only:
                    if not self.project_editable:
                        self.notes[row.id] = PROJECT_NEEDS_SHARED
                    elif row.id in self.out:
                        self.notes[row.id] = self.out[row.id]
                    else:
                        self.projects.forget()
                        self.choosing, self.choice_query, self.move_folder = row.id, "", False
                        project = self.projects.project((row.id, *sorted(row.lineage)), row.profile)
                        self.choice = next((i for i, p in enumerate(self.choices()) if p and p == project), 0)
            return None
        renaming = _ctrl(event, "r")
        if renaming or deleting:
            self._focus_on_arrival = False
            if shown:
                self._edit(shown[min(self.index, len(shown) - 1)], rename=renaming)
            return None
        if event.name == ENTER:
            self._focus_on_arrival = False
            if not shown:
                return None
            row = shown[min(self.index, len(shown) - 1)]
            if self.out.get(row.id) == DISCARDING:
                return None
            return PickerAction(LOCAL_HISTORY, local=row.local) if row.local is not None else PickerAction(PICK, row.id)
        steps = {UP: -1, DOWN: 1, PAGE_UP: -self.page, PAGE_DOWN: self.page}
        step = list_nav_step(event) or steps.get(event.name, 0)
        if step:
            self._focus_on_arrival = False
            if shown:
                self.index = min(max(self.index + step, 0), len(shown) - 1)
        elif event.name == BACKSPACE:
            self._filter(self.query[:-1])
        elif event.name == CHAR and not event.ctrl and not event.alt:
            self._filter(self.query + event.char)
        return None

    def _filter(self, query: str) -> None:
        self._focus_on_arrival = bool(query)
        self.query = query
        self.index = 0

    def _edit(self, row: SessionRow, rename: bool) -> None:
        """Ctrl+R or Ctrl+D on `row`: the title field, or the delete's first press. A row whose call is still out
        takes neither, and the current session is not deleted."""
        if row.local is not None:
            return
        if row.id in self.out:
            self.notes[row.id] = self.out[row.id]
        elif rename:
            self.renaming, self.title = row.id, row.title
        elif self._current(row):
            self.notes[row.id] = CURRENT_NOT_DELETED
        else:
            self.arming = row.id

    def _title_key(self, event: Key | Paste) -> PickerAction | None:
        """A key while the filter row is `renaming`'s title: typing edits it, Enter asks for the rename, Esc or
        Ctrl+C puts the filter back."""
        if isinstance(event, Paste):
            self.title += event.text.split("\n", 1)[0]
        elif event.name == ESCAPE or _ctrl(event, "c"):
            self.renaming = self.title = ""
        elif event.name == ENTER:
            title = " ".join(self.title.split())
            if not title:
                self.notes[self.renaming] = EMPTY_TITLE
                return None
            target, self.renaming, self.title = self.renaming, "", ""
            self.out[target] = RENAMING
            return PickerAction(RENAME, target, title)
        elif event.name == BACKSPACE:
            self.title = self.title[:-1]
        elif event.name == CHAR and not event.ctrl and not event.alt:
            self.title += event.char
        return None

    def project_name(self, row: SessionRow) -> str:
        return self.projects.name((row.id, *sorted(row.lineage)), row.profile) if self.projects is not None else ""

    def choices(self) -> list[Project | None]:
        """What Ctrl+E offers, filtered as typed: the live projects, then None (remove) for a row that has one."""
        if self.projects is None:
            return []
        needle = self.choice_query.casefold()
        row = next((row for row in self.rows if row.id == self.choosing), None)
        if not row or row.read_only or (row.profile and row.profile != self.projects.profile):
            return []
        ids = (self.choosing, *sorted(row.lineage))
        found: list[Project | None] = [p for p in self.projects.offered(ids) if needle in p.name.casefold()]
        if self.project_name(row) and needle in REMOVE_PROJECT.casefold():
            found.append(None)
        return found

    def _folder_gone(self, project: Project) -> bool:
        row = next((row for row in self.rows if row.id == self.choosing), None)
        ids = (self.choosing, *sorted(row.lineage if row else ()))
        return self.projects is not None and self.projects.folder_gone(ids, project.primary)

    def _choice_key(self, event: Key | Paste) -> PickerAction | None:
        options = self.choices()
        self.choice = min(self.choice, max(len(options) - 1, 0))
        picked = options[self.choice] if options else None
        if isinstance(event, Paste):
            self.choice_query, self.choice = self.choice_query + event.text.split("\n", 1)[0], 0
        elif event.name == ESCAPE or _ctrl(event, "c"):
            self.choosing = ""
        elif event.name == TAB and not (event.shift or event.alt or event.ctrl):
            if picked and picked.primary and not self._folder_gone(picked):
                self.move_folder = not self.move_folder
        elif event.name == ENTER:
            if options:
                moves = picked is not None and (self.move_folder or self._folder_gone(picked))
                folder = picked.primary if moves else ""
                target, self.choosing = self.choosing, ""
                return PickerAction(SET_PROJECT, target, project_id=picked.id if picked else "", folder=folder)
        elif event.name == BACKSPACE:
            self.choice_query, self.choice = self.choice_query[:-1], 0
        elif step := list_nav_step(event) or {UP: -1, DOWN: 1, PAGE_UP: -self.page, PAGE_DOWN: self.page}.get(event.name, 0):
            self.choice = min(max(self.choice + step, 0), max(len(options) - 1, 0))
        elif event.name == CHAR and not event.ctrl and not event.alt:
            self.choice_query, self.choice = self.choice_query + event.char, 0
        return None

    def _chooser(self, width: int, theme: Theme, max_rows: int) -> list[Line]:
        options = self.choices()
        self.choice = min(self.choice, max(len(options) - 1, 0))
        row = next((row for row in self.rows if row.id == self.choosing), None)
        picked = options[self.choice] if options else None
        folder = ("" if picked is None or not picked.primary
                  else FOLDER_GONE if self._folder_gone(picked)
                  else FOLDER_MOVES if self.move_folder else FOLDER_STAYS)

        if max_rows < 3:
            folder = ""  # never displace the selection or its filter on a tiny terminal
        assigned = (self.projects.project((row.id, *sorted(row.lineage)), row.profile)
                    if row and self.projects else None)

        def line(number: int) -> Line:
            option, on = options[number], number == self.choice
            current = option is not None and option == assigned
            lead = f"{CURRENT_MARK if current else ' '} "
            if option is None:
                return picker_row(on, lead, REMOVE_PROJECT, "", width, theme)
            return picker_row(on, lead, option.name, "" if option.primary else "no folder", width, theme)

        head = f" Project for {row.label if row else self.choosing}"
        frame = picker_frame((Span(truncate(head, width), theme.heading),), len(options), self.choice, line,
                             " No matching projects", self.choice_query, width, theme, max_rows - int(bool(folder)),
                             placeholder=CHOOSE_PLACEHOLDER, framed=True)
        self.page = frame.page
        prefix = [truncate_line((Span(f" {folder}", theme.warn if self.move_folder else theme.muted),), width)] if folder else []
        frame.lines[1:1] = prefix
        self.caret = (frame.caret[0] + len(prefix), frame.caret[1]) if frame.caret else None
        return frame.lines

    def project_answered(self, session_id: str) -> None:
        """Hermes answered a project change: read the stores again, whatever it said."""
        self.out.pop(session_id, None)
        self._table_cache = None
        if self.projects is not None:
            self.projects.forget()

    def can_check_resume(self, row: SessionRow) -> bool:
        return (row.local is not None and bool(self.gateway_profile) and row.profile == self.gateway_profile
                and (self.gateway_loading or self.loading_older or bool(self.next_page)))

    def keys(self) -> tuple[str, ...]:
        """What the info line says its keys are: `RENAME_KEYS` while the filter row is a title, else `KEYS`."""
        if self.renaming:
            return RENAME_KEYS
        if self.choosing:
            return CHOOSE_KEYS
        hint = self._older_hint()
        row = self.selected()
        project_key = self.project_editable and self.projects is not None and row and not row.read_only
        if self.profiles is not None:
            action = ""
            if row is not None:
                action = ("Enter checks for resume" if self.can_check_resume(row)
                          else "Enter opens read-only history" if row.read_only else "Enter switches")
            activity = ("Needs you" if row and self._needs_you(row)
                        else "Turn running" if row and row.running and not self._current(row) else "")
            paging = "Loading older…" if self.loading_older else "Ctrl+G older" if self.next_page else ""
            partial = "Partial" if self.partial else ""
            short = " · ".join(part for part in (activity, action, "Tab/Shift+Tab profiles", paging, partial, "Esc closes") if part)
            edits = "Ctrl+R rename · Ctrl+D delete" if row and not row.read_only else ""
            if project_key:
                edits = f"Ctrl+E project · {edits}"
            long = " · ".join(part for part in (activity, action, "Tab/Shift+Tab profiles", hint, edits, partial, "Esc closes") if part)
            compact = " · ".join(part for part in (activity, action, paging, partial) if part)
            condensed = "Enter reads history · Partial" if row and row.read_only and partial else compact
            variants = long, short, compact, condensed, partial or action or "Esc closes"
            return (long, f"{short} · Ctrl+E project", *variants[1:]) if project_key else variants
        keys = (f"{KEYS[0]} · {hint}", f"↑↓ move · {hint} · esc closes", hint, *KEYS) if hint else KEYS
        return (f"Ctrl+E project · {keys[0]}", f"Ctrl+E project · {keys[1]}", *keys) if project_key else keys

    def asked(self, action: PickerAction) -> None:
        """`action`'s call went out: its row says so until the answer (`renamed`, `deleted`, `refused`)."""
        if action.kind == SET_PROJECT:
            self.out[action.session_id] = SAVING_PROJECT
        elif action.kind == RENAME:
            self.out[action.session_id] = RENAMING
        elif action.lost_turn is not None:
            self.out[action.session_id] = DISCARDING
        else:
            self.out[action.session_id] = DELETING
            self.awaiting_discard = action.session_id

    def renamed(self, session_id: str, title: str) -> bool:
        """Hermes renamed `session_id` to `title`: its row says the new title. False when no row has that id."""
        self._table_cache = None
        self.out.pop(session_id, None)
        found = False
        for number, row in enumerate(self.rows):
            if row.id == session_id:
                self.rows[number], found = replace(row, title=title), True
        return found

    def deleted(self, session_id: str) -> bool:
        """Hermes deleted `session_id`: its row goes. False when no row had that id."""
        self._table_cache = None
        self.out.pop(session_id, None)
        if self.awaiting_discard == session_id:
            self.awaiting_discard = ""
        kept = []
        for row in self.rows:
            # An older page can fold the requested gateway id into another row before the reply arrives.
            alias = self.profiles is not None and row.local is None and session_id in row.lineage
            if row.id != session_id and not alias:
                kept.append(row)
            elif self.profiles is not None:
                self.deleted_inventory.update((row.profile, name) for name in row.lineage)
        found, self.rows = len(kept) != len(self.rows), kept
        if self.arming == session_id:
            self.arming = ""
        return found

    def refused(self, session_id: str, message: str, *, lost_turn: dict[str, object] | None = None) -> bool:
        """Hermes refused the call for `session_id`: its row says `message` until the next key. False when no row
        has that id."""
        self.out.pop(session_id, None)
        if self.awaiting_discard == session_id:
            self.awaiting_discard = ""
            row = self.selected() if lost_turn is not None else None
            if (lost_turn is not None and row is not None and row.id == session_id
                    and not row.read_only and not self._current(row)):
                self.discard = PickerAction(DELETE, session_id, lost_turn=lost_turn)
                message = DISCARD_DELETE_CONFIRM
                queued = lost_turn.get("queued_admission_ids")
                if isinstance(queued, list) and queued:
                    count = len(queued)
                    message = DISCARD_QUEUE_DELETE_CONFIRM.format(count=count)
        if not any(row.id == session_id for row in self.rows):
            return False
        self.notes[session_id] = message
        return True

    def lines(self, width: int, theme: Theme, max_rows: int, now: float) -> list[Line]:
        """A header row, the filtered rows under their day groups' headings scrolled so the highlighted one shows,
        then the filter row (`picker_frame`)."""
        if self.choosing:
            return self._chooser(width, theme, max_rows)
        if self.profiles is not None:
            return self._table(width, theme, max_rows, now)
        self.now = now
        shown = self.visible()
        self.index = min(self.index, max(len(shown) - 1, 0))
        entries: list[SessionRow | str] = []  # a session's row, or a day group's heading before its first
        previous = ""
        for row in shown:
            group = self._group(row)
            if group != previous:
                entries.append(group)
                previous = group
            entries.append(row)
        ages = max((cell_width(age_text(row.activity_at or row.started_at, now)) for row in shown), default=0)
        digits = max((len(str(row.message_count)) for row in shown), default=1)
        title = f" Sessions ({len(shown)}/{len(self.rows)})" if self.query else f" Sessions ({len(self.rows)})"
        renamed = next((row for row in self.rows if row.id == self.renaming), None)
        if renamed is not None:
            title = f" Rename {renamed.label if renamed.title or renamed.id != self.current else CURRENT_LABEL}"
        placeholder = WAITING_PLACEHOLDER if self.waiting else FILTER_PLACEHOLDER
        highlighted = entries.index(shown[self.index]) if shown else 0
        frame = picker_frame(
            (Span(title, theme.heading),), len(entries), highlighted,
            lambda number: self._entry(entries[number], number == highlighted, width, theme, now, ages, digits),
            " no session matches the filter" if self.rows else " Hermes listed no stored sessions",
            self.title if renamed is not None else self.query, width, theme, max_rows,
            lambda number: isinstance(entries[number], str),
            RENAME_PLACEHOLDER if renamed is not None else placeholder,
        )
        self.page, self.caret = frame.page, frame.caret
        return frame.lines

    def _table(self, width: int, theme: Theme, max_rows: int, now: float) -> list[Line]:
        """Under All local profiles, separate bot blocks with a blank line and show each bot's name in its bot-board
        colour with a session count. One bot's scope (Tab) is a plain list under the column header. A running turn in
        another session says `running` in the Last active column, in running blue when unselected."""
        shown = self.visible()
        self.index = min(self.index, max(len(shown) - 1, 0))
        scope = self.scoped_profile
        head = f" Sessions · {scope or 'All local profiles'} ({len(shown)})"
        status = " · ".join(part for part in (self.history_status, self.gateway_status, self.inventory_status,
                                               self.older_problem) if part)
        renamed = next((row for row in self.rows if self.renaming and row.id == self.renaming), None)
        if renamed is not None:
            status = f"Rename {renamed.label}"
        inset = cell_width(CHOICE_MARK) + 2
        columns = []
        if self.projects is not None and width >= 34:
            columns.append(("Project", _project_width(width)))
        if width >= (68 if self.projects is not None else 52) or (scope and width >= (55 if self.projects is not None else 39)):
            columns.append(("Source", min(18, width // 7)))
        if width >= 28:
            has_needs_you = any(self._needs_you(row) for row in shown)
            columns.append(("Last active" if width >= 48 else "Active", 11 if width >= 48 else (9 if has_needs_you else 8)))
        title_width = width - inset - sum(size + 2 for _, size in columns)

        def cells(
            label: str,
            facts: list[tuple[str, Style]],
            style: Style,
            highlighted: bool = False,
            *,
            unseen: bool = False,
        ) -> Line:
            badge_text = "New"
            badge_space = cell_width(badge_text) + 1
            show_badge = unseen and title_width >= badge_space + 4
            label_room = max(title_width - badge_space, 1) if show_badge else max(title_width, 1)
            value = truncate(label, label_room)
            parts = [Span(value, style)]
            used = cell_width(value)
            if show_badge:
                badge_style = replace(style, fg=theme.ok.fg, bold=True) if highlighted else replace(theme.ok, bold=True)
                parts.append(Span(" " + badge_text, badge_style))
                used += badge_space
            for idx, ((fact, fact_style), (_, size)) in enumerate(zip(facts, columns)):
                fact_value = truncate(fact, size)
                padding = max(title_width - used, 0) if idx == 0 else 0
                parts.append(Span(" " * (padding + 2), style if highlighted else theme.muted))
                if highlighted:
                    fact_style = replace(style, fg=fact_style.fg) if fact_style == theme.warn else style
                parts.append(Span(fact_value + " " * (size - cell_width(fact_value)), fact_style))
            return tuple(parts)

        # the list: a session row, or a bot's heading (its name), or the blank row between two bots
        entries: list[SessionRow | tuple[str, str, int]] = []
        heading_at = -1
        heading_profile = ""
        block_count = 0
        for row in shown:
            if not scope and (not entries or isinstance(entries[-1], SessionRow) and entries[-1].profile != row.profile):
                if heading_at >= 0:
                    entries[heading_at] = ("bot", heading_profile, block_count)
                if entries:
                    entries.append(("blank", "", 0))
                heading_at = len(entries)
                heading_profile = row.profile
                entries.append(("bot", heading_profile, 0))
                block_count = 0
            entries.append(row)
            block_count += 1
        if heading_at >= 0:
            entries[heading_at] = ("bot", heading_profile, block_count)
        highlighted = entries.index(shown[self.index]) if shown else 0

        def row_line(number: int) -> Line:
            entry = entries[number]
            if not isinstance(entry, SessionRow):
                kind, profile, count = entry
                if kind == "blank":
                    return ()
                name = profile or "Unknown profile"
                return (Span(" " * inset), Span(name, replace(profile_style(name, theme), bold=True)),
                        Span(f"  {count} session{'' if count == 1 else 's'}", theme.muted))
            row = entry
            on = number == highlighted
            mark = CURRENT_MARK if self._current(row) else " "
            style = theme.menu_current if on else theme.menu
            note = self.notes.get(row.id) or (DELETE_CONFIRM if row.id and row.id == self.arming else self.out.get(row.id))
            if note:
                return note_row(on, f"{mark} ", row.label, note, width, theme, theme.warn)
            if self._needs_you(row):
                active = ("needs you", theme.warn)
            elif row.running and not self._current(row):
                active = ("running", theme.running)
            else:
                active = (age_text(row.activity_at or row.started_at, now) or "—", theme.muted)
            facts = {"Source": (row.source or "—", theme.muted),
                     "Project": (self.project_name(row), theme.muted)}
            return (pointer(on, theme), Span(f"{mark} ", style),
                    *cells(row.label, [facts.get(name, active) for name, _ in columns], style, on,
                           unseen=row.unseen and not self._current(row)))

        headers = max_rows >= 5
        # Once shown, the status row stays (blank when there is nothing to say), so the list never moves up a row
        # when `Waiting for Hermes…` clears and the highlighted row stays where it was drawn.
        extra_status = max_rows >= 6 and bool(status or self._status_row)
        self._status_row = self._status_row or extra_status
        if status and not extra_status:
            head = f" Partial ·{head}" if self.partial else f"{head} · {status}"
        frame = picker_frame((Span(head, theme.heading),), len(entries), highlighted, row_line,
                             " No matching sessions" if self.query else
                             # an incremental page can come back empty while older history remains
                             " None on this page yet · Ctrl+G loads older" if self.next_page else
                             " No sessions in this view",
                             self.title if renamed is not None else self.query, width, theme,
                             max_rows - int(headers) - int(extra_status),
                             heading=lambda number: not isinstance(entries[number], SessionRow),
                             placeholder=RENAME_PLACEHOLDER if renamed else
                             WAITING_PLACEHOLDER if self.waiting else FILTER_PLACEHOLDER, framed=True)
        prefix: list[Line] = []
        if extra_status:
            prefix.append(truncate_line((Span(f" {status}", theme.warn),), width) if status else ())
        if headers:
            prefix.append(truncate_line((Span(" " * inset), *cells("Title / preview", [(name, theme.muted) for name, _ in columns],
                                                                  theme.muted)), width))
        frame.lines[1:1] = prefix
        self.page = frame.page
        self.caret = (frame.caret[0] + len(prefix), frame.caret[1]) if frame.caret else None
        return frame.lines

    def _entry(
        self, entry: SessionRow | str, highlighted: bool, width: int, theme: Theme, now: float, ages: int, digits: int
    ) -> Line:
        """A day group's heading, muted where the rows' titles start, or a session's row: its age and message count
        right-aligned in columns `ages` and `digits` wide."""
        if isinstance(entry, str):
            inset = cell_width(CHOICE_MARK) + cell_width(f"{CURRENT_MARK} ")
            return (Span(" " * inset, theme.muted), Span(entry, theme.muted))
        current = entry.id == self.current
        label = CURRENT_LABEL if current and not entry.title.strip() else entry.label
        lead = f"{CURRENT_MARK if current else ' '} "
        note = self.notes.get(entry.id) or (DELETE_CONFIRM if entry.id == self.arming else self.out.get(entry.id, ""))
        if note:
            style = theme.warn if entry.id == self.arming or entry.id not in self.out else theme.muted
            return note_row(highlighted, lead, label, note, width, theme, style)
        age = f"{age_text(entry.activity_at or entry.started_at, now):>{ages}}{COLUMN_GAP}" if ages else ""
        meta = age + _messages(entry.message_count, digits)
        if self.projects is not None:
            size = _project_width(width)
            project = truncate(self.project_name(entry), size)
            if width < 60:  # the project outranks the message count where both do not fit
                meta = age.rstrip()
            meta = project + " " * (size - cell_width(project)) + COLUMN_GAP + meta
        return picker_row(highlighted, lead, label, meta, width, theme)

    def fits_cards(self, width: int, max_rows: int) -> bool:
        """Whether the card layout (`card_lines`) has room: `CARDS_MIN_COLS` columns, its head, two cards and its
        wrapped keys in `max_rows`, and the picker taking the keys (one waiting for typing to stop sits over the
        composer, so it stays a list)."""
        if self.profiles is not None or self.choosing or self.waiting or width < CARDS_MIN_COLS:
            return False
        return max_rows >= CARDS_HEAD_ROWS + CARDS_TWO_ROWS + 1 + len(self._key_rows(width))

    def _key_rows(self, width: int) -> list[str]:
        """The cards' keys (`CARD_KEYS`, `CARD_RENAME_KEYS`) wrapped into rows of the card's width, broken only
        between two keys; a key wider than a row is cut."""
        room = _card_room(width)
        rows: list[str] = []
        hint = self._older_hint()
        row = self.selected()
        project = ("Ctrl+E project",) if self.project_editable and self.projects and row and not row.read_only else ()
        keys = CARD_RENAME_KEYS if self.renaming else (*CARD_KEYS, *project, *((hint,) if hint else ()))
        for key in keys:
            joined = f"{rows[-1]}{META_SEPARATOR}{key}" if rows else key
            if rows and cell_width(joined) <= room:
                rows[-1] = joined
            else:
                rows.append(truncate(key, room))
        return rows

    def card_lines(self, width: int, theme: Theme, max_rows: int, now: float) -> list[Line]:
        """Claude Code's resume picker: an inset rule, `Resume session (n of m)`, the filter in a rounded search box
        with the caret in it, then a card per session under its day heading, scrolled so the highlighted card
        shows; as tall as what it holds, never past `max_rows`. The list (`lines`) where it does not fit."""
        if not self.fits_cards(width, max_rows):
            return self.lines(width, theme, max_rows, now)
        self.now = now
        shown = self.visible()
        self.index = min(self.index, max(len(shown) - 1, 0))
        renamed = next((row for row in self.rows if row.id == self.renaming), None)
        edge = theme.rule if theme.rule.fg else theme.muted  # the look's edge colour, the composer's rules' own
        rule = (Span(RULE_INSET + RULE * max(width - 2 * cell_width(RULE_INSET), 0), edge),)
        if renamed is not None:
            name = renamed.label if renamed.title or renamed.id != self.current else CURRENT_LABEL
            header: Line = (Span(CARD_INDENT), Span("Rename ", theme.heading), Span(name, theme.text))
        else:
            count = f" ({self.index + 1} of {len(shown)})" if shown else f" (0 of {len(self.rows)})"
            header = (Span(CARD_INDENT), Span(CARDS_TITLE, theme.heading), Span(count, theme.muted))
        box, caret_col = self._search_box(width, theme, renamed is not None)
        head = [truncate_line(rule, width), truncate_line(header, width), *box]
        # The body: (mark, rest) rows, the mark the two cells where the pointer, `↑` or `↓` goes.
        body: list[tuple[str, Line]] = []
        spans: list[tuple[int, int]] = []  # each session's (first row, end row) in `body`, heading included
        group = ""
        for number, row in enumerate(shown):
            if body:
                body.append(("", ()))  # a blank row between two cards
            first = len(body)  # the card's top, its heading's row when it opens a group
            heading = self._group(row) if self.now > 0 else ""
            if heading and heading != group:
                group = heading
                body.append(("", (Span(heading, theme.muted),)))
            highlighted = number == self.index
            title = self._card_title(row, highlighted, width, theme)
            body.append((CHOICE_MARK if highlighted else "", title[0]))
            body.extend(("", part) for part in (*title[1:], *self._card_meta(row, width, theme, now)))
            spans.append((first, len(body)))
        if not shown:
            empty = " no session matches the filter" if self.rows else " Hermes listed no stored sessions"
            body.append(("", (Span(empty.strip(), theme.muted),)))
        keys = self._key_rows(width)
        # The list's rows: what the head (and the blank row under the box) and the keys (and the blank over them)
        # leave.
        room = max(max_rows - len(head) - 1 - 1 - len(keys), 1)
        start = 0
        if spans:
            top, end = spans[self.index]
            start = min(max(end - room, 0), top)
        window = body[start:start + room]
        while len(window) > 1 and not window[-1][1]:  # never end on the blank row between two cards
            window.pop()
        more_below = start + len(window) < len(body)
        self.page = max(room // 3, 1)
        lines: list[Line] = [*head, ()]
        for number, (mark, rest) in enumerate(window):
            if not mark and number == 0 and start > 0:
                mark = MORE_ABOVE
            elif not mark and number == len(window) - 1 and more_below:
                mark = MORE_BELOW
            style = theme.menu_current if mark == CHOICE_MARK else theme.muted
            lead = (Span(CARD_INDENT), Span(mark or " " * cell_width(CHOICE_MARK), style)) if rest or mark else ()
            lines.append(truncate_line((*lead, *rest), width) if lead else ())
        # As tall as the tallest it has been, so the search box stays where it was while a filter narrows the list
        # (Claude Code's picker holds its height too); never past `max_rows`. The keys stay under the list's room.
        self.card_height = min(max(self.card_height, len(lines)), max_rows - 1 - len(keys))
        lines += [()] * (self.card_height - len(lines))
        indent = Span(CARD_INDENT + " " * cell_width(CHOICE_MARK))
        lines += [(), *((indent, Span(row, theme.muted)) for row in keys)]
        self.caret = (3, min(caret_col, max(width - 1, 0)))
        return lines

    def _search_box(self, width: int, theme: Theme, renaming: bool) -> tuple[list[Line], int]:
        """The rounded box the filter (or, on Ctrl+R, the new title) is typed in, and the caret's column in it: the
        end of what was typed, its head cut with `…` when it is wider than the box."""
        edge = theme.dim
        inner = max(width - 2 * cell_width(CARD_INDENT) - 2, 4)  # between the box's side edges
        glyph = RENAME_GLYPH if renaming else SEARCH_GLYPH
        typed = self.title if renaming else self.query
        placeholder = RENAME_PLACEHOLDER if renaming else (WAITING_PLACEHOLDER if self.waiting else SEARCH_PLACEHOLDER)
        room = max(inner - 2 - cell_width(glyph), 1)  # a space inside either edge
        text = typed
        while text and cell_width(text) > room - 1:  # the caret's cell stays inside the box
            text = text[1:]
        if text != typed:
            text = "…" + text[1:] if len(text) > 1 else "…"
        words = Span(text, theme.text) if typed else Span(truncate(placeholder, room), theme.muted)
        fill = " " * max(inner - 2 - cell_width(glyph) - cell_width(words.text), 0)
        top = (Span(CARD_INDENT), Span("╭" + "─" * inner + "╮", edge))
        middle = (Span(CARD_INDENT), Span("│", edge), Span(" "), Span(glyph, theme.muted), words, Span(fill + " "),
                  Span("│", edge))
        bottom = (Span(CARD_INDENT), Span("╰" + "─" * inner + "╯", edge))
        caret = cell_width(CARD_INDENT) + 2 + cell_width(glyph) + (cell_width(text) if typed else 0)
        return [top, middle, bottom], caret

    def _card_title(self, row: SessionRow, highlighted: bool, width: int, theme: Theme) -> list[Line]:
        """A card's name, wrapped onto a second row when it is wider than the card (cut there with `…` past
        `CARD_WRAP_ROWS`), in the accent while highlighted."""
        label = CURRENT_LABEL if row.id == self.current and not row.title.strip() else row.label
        return _wrapped(label, theme.menu_current if highlighted else theme.menu, width)

    def _card_meta(self, row: SessionRow, width: int, theme: Theme, now: float) -> list[Line]:
        """A card's facts, muted: `● this session · 2 days ago · 14 messages · tui`, wrapped as the name is, or what
        the row says until the next key (a delete's first press, a call out, a refusal) in its own colour."""
        note = self.notes.get(row.id) or (DELETE_CONFIRM if row.id == self.arming else self.out.get(row.id, ""))
        if note:
            style = theme.warn if row.id == self.arming or row.id not in self.out else theme.muted
            return _wrapped(note, style, width)
        count = f"{row.message_count} message{'' if row.message_count == 1 else 's'}"
        parts = [self.project_name(row), age_words(row.activity_at or row.started_at, now), count, row.source,
                 READ_ONLY_META if row.read_only else ""]
        if row.id == self.current:
            parts.insert(0, f"{CURRENT_MARK} {CURRENT_LABEL}")
        return _wrapped(META_SEPARATOR.join(part for part in parts if part), theme.muted, width)


def _project_width(width: int) -> int:
    return min(18, max(8, width // 6))


def _card_room(width: int) -> int:
    """The cells a card's text has: the width less the indent on both sides and the pointer's column."""
    return max(width - 2 * cell_width(CARD_INDENT) - cell_width(CHOICE_MARK), 1)


def _wrapped(text: str, style: Style, width: int) -> list[Line]:
    """`text` wrapped to a card's room in at most `CARD_WRAP_ROWS` rows, the last cut with `…` when more is left."""
    room = _card_room(width)
    rows = wrap(text, room) or [""]
    if len(rows) > CARD_WRAP_ROWS:
        rows = [*rows[: CARD_WRAP_ROWS - 1], truncate(" ".join(rows[CARD_WRAP_ROWS - 1:]), room)]
    return [(Span(part, style),) for part in rows]

"""Read-only Places shell. App owns readers, canonical fences and confirmed actions."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import zip_longest
from typing import TypeAlias

from .bot_board import (
    MESSAGE_CHARS_READ, MESSAGE_ROWS_READ, BoardSnapshot, BoardView, MessageRow, Profile, SessionRow, _gateway_parts,
    _served_by, inert_lines,
)
from .kanban_actions import Ticket
from .keys import BACKSPACE, CHAR, END, ENTER, ESCAPE, HOME, LEFT, PAGE_DOWN, PAGE_UP, RIGHT, Key, Mouse, Paste, list_nav_step
from .layout import max_height
from .pager import Pager
from .places_initiatives import (
    _FAILED_DELIVERY_OUTCOMES, _FAILURE_EXECUTION_STATUSES, InitiativeCard, UrgencyTier, cron_job_names, cron_title,
    mute_rule_key,
)
from .places_reader import PlacesSnapshot
from .places_store import PLACES_ORDER, ArtifactEntry, InboxEntry, PlaceName, sanitize_inline
from .session_picker import pointer
from .style import Line, Span
from .theme import DEFAULT_THEME, Theme
from .width import line_width, truncate, truncate_line, wrap, wrap_line

MIN_COLS, MIN_ROWS, SPLIT_COLS = 40, 10, 100
SIZE_NOTICE = "Places needs at least 40 × 10."
_MD_LINK = re.compile(r"\[([^\]\n]*)\]\((?:https?|file)://[^)\s]*\)")
_MD_MARKS = re.compile(r"\*\*|`|^#{1,6} +", re.MULTILINE)
STATE_COLS = 14  # columns a state keeps beside a long title
_MD_LINK = re.compile(r"\[([^\]\n]*)\]\((?:https?|file)://[^)\s]*\)")
_MD_MARKS = re.compile(r"\*\*|`|^#{1,6} +", re.MULTILINE)
# Tab names under 58 columns, sized so five tabs fit in 40.
_SHORT_TABS = {"inbox": "Inb", "signals": "Sig", "artifacts": "Art", "board": "Brd", "bots": "Bot"}
_EMPTY = {
    "inbox": "No runs yet. Cron results land here.",
    "signals": "Nothing needs you. Failures and watches land here.",
    "artifacts": "No files or tool output yet. r reads again.",
    "board": "No tickets. Add one with /kanban.",
    "bots": "No bots found. r reads again.",
}
# Why a key asked nothing, said where the person is looking.
_REFUSED = {
    "d": "Only an active signal can be dismissed.",
    "e": "This job has no earlier runs.",
    "m": "Only an unread, finished run on a live gateway can be marked read.",
    "n": "A new chat opens from an Inbox run, once Chat is idle.",
    "p": "A ticket needs an active, verified signal and a usable current board, one at a time.",
    "s": "This row has nothing to stage.",
    "t": "This row does not say which chat it came from.",
    "u": "Only a signal can be muted or unmuted.",
    "z": "Only an active signal can be snoozed.",
}
ITEM_CHANGED = "Something changed, so nothing was done. Look again."
ActionTarget: TypeAlias = InboxEntry | InitiativeCard | ArtifactEntry | Ticket | None


@dataclass(frozen=True)
class _Item:
    id: str
    title: str
    state: str
    glyph: str
    text: str = ""
    meta: str = ""
    target: ActionTarget = None
    next_view: BoardView | None = None
    messages: tuple[MessageRow, ...] = ()
    detail_error: str = ""
    ref: str = ""  # what `c` copies when the target does not say
    job: str = ""  # set on the row that stands for a job with earlier runs
    at: float = 0.0  # when it last happened, to mark what is new since the last visit


@dataclass
class _Pane:
    items: tuple[_Item, ...] = ()
    index: int = 0
    top: int = 0
    detail_top: int = 0
    detail: bool = False
    new_below: bool = False
    banner: str = "Reading…"
    notice: str = ""
    loading: bool = False
    help: bool = False

    @property
    def selected(self) -> _Item | None:
        return self.items[self.index] if self.items else None

    def replace(self, items: tuple[_Item, ...]) -> None:
        old = self.selected
        anchor = self.items[self.top].id if self.top < len(self.items) else None
        indices = {row.id: i for i, row in enumerate(items)}
        wanted = old.id if old else None
        if old is not None and wanted not in indices and isinstance(old.target, InboxEntry):
            # A job's first second run turns its row into a job row, and the last but one turns it back.
            wanted = next((row.id for row in items if row.id == _job(old.target)
                           or getattr(row.target, "id", None) == old.target.id), wanted)
        self.index = indices.get(wanted, min(self.index, max(0, len(items) - 1))) if old else 0
        self.top = indices.get(anchor, min(self.top, max(0, len(items) - 1)))
        self.items = items
        current = self.selected
        if (old is None or current is None or current.id != old.id
                or (current.job and getattr(old.target, "id", None) != getattr(current.target, "id", None))):
            self.detail_top = 0
            self.new_below = False
            self.detail = False
        elif ((old.messages and len(current.messages) > len(old.messages)
               and current.messages[:len(old.messages)] == old.messages)
              or (old.text and len(current.text) > len(old.text) and current.text.startswith(old.text))):
            self.new_below = True
        if current is not None and current.messages and (old is None or old.id != current.id or not old.messages):
            self.detail_top = 10**6  # a transcript opens on its newest message; drawing clamps this


def _age(at: float) -> str:
    seconds = max(0, int(time.time() - at))
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    return f"{seconds // 3600}h ago" if seconds < 86400 else f"{seconds // 86400}d ago"


def _session_title(row: SessionRow) -> str:
    if row.title:
        return row.title
    when = time.strftime(" · %m-%d %H:%M", time.localtime(row.last_activity)) if row.last_activity else ""
    return f"Untitled session{when}"


def _plain(text: str) -> str:
    """Markdown with its marks taken out. Still inert: a link keeps its label and is never made clickable."""
    text = _MD_LINK.sub(r"\1", text)
    return _MD_MARKS.sub("", text)


def _age(at: float) -> str:
    seconds = max(0, int(time.time() - at))
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    return f"{seconds // 3600}h ago" if seconds < 86400 else f"{seconds // 86400}d ago"


def _session_title(row: SessionRow) -> str:
    if row.title:
        return row.title
    when = time.strftime(" · %m-%d %H:%M", time.localtime(row.last_activity)) if row.last_activity else ""
    return f"Untitled session{when}"


def _inbox_item(entry: InboxEntry) -> _Item:
    state, glyph = ("Running", "○") if entry.running else ("Unread", "◆") if entry.unread else ("Read", "●")
    # Runs of one job differ by when they landed and what they said first.
    said = next((line.strip(" #*->`|") for line in entry.preview.splitlines() if line.strip(" #*->`|=_")), "")
    title = " · ".join(filter(None, (entry.job_name or entry.job_id, _age(entry.delivered_at), said)))
    return _Item(entry.id, title, state, glyph, entry.preview,
                 f"{entry.source} · session …{entry.session_id[-8:]}", entry,
                 at=entry.delivered_at or 0.0)


def _job(entry: InboxEntry) -> str:
    return f"job:{entry.profile}:{entry.job_id}" if entry.job_id else entry.id


def _inbox_items(entries: Sequence[InboxEntry], open_jobs: set[str]) -> list[_Item]:
    """One row per job, standing for its latest run; `open_jobs` also lists the earlier ones under it."""
    jobs: dict[str, list[InboxEntry]] = {}
    for entry in entries:
        jobs.setdefault(_job(entry), []).append(entry)
    rows: list[_Item] = []
    for key, runs in jobs.items():
        latest, *earlier = sorted(runs, key=lambda run: -run.delivered_at)
        head = _inbox_item(latest)
        if not earlier:
            rows.append(head)
            continue
        name = latest.job_name or latest.job_id
        # The count sits in the reserved state column, where a long title cannot cut it off.
        unread = sum(run.unread and not run.running for run in runs)
        if unread and not latest.running:
            head = replace(head, state=f"{unread}/{len(runs)} unread", glyph="◆")
        else:
            head = replace(head, state=f"{head.state} ×{len(runs)}")
        rows.append(replace(head, id=key, job=key))
        if key in open_jobs:
            for run in earlier:
                row = _inbox_item(run)
                rows.append(replace(row, title=f"↳ {row.title.removeprefix(f'{name} · ')}"))
    return rows


def _artifact_item(entry: ArtifactEntry) -> _Item:
    state = "Oversized" if entry.oversized else "Preview clipped" if entry.preview_truncated else ""
    size = f" · {entry.size_bytes:,} bytes" if entry.size_bytes is not None else ""
    meta = f"{entry.kind.replace('_', ' ')} · {entry.content_type}{size} · {entry.source}"
    text = "\n\n".join(filter(None, (entry.reference_path, entry.preview_text)))
    # The tool's name says nothing: name the file, else what the output starts with.
    said = next((line.strip(" #*->`|") for line in entry.preview_text.splitlines() if line.strip(" #*->`|=_{}[],")), "")
    name = "/".join(entry.reference_path.rstrip("/").split("/")[-2:]) if entry.reference_path else said
    age = ""
    if entry.created_at:
        age = time.strftime("%m-%d %H:%M", time.localtime(entry.created_at))
    title = " · ".join(filter(None, (name or entry.title, age)))
    return _Item(entry.id, title, state, "!" if entry.oversized else "·", text, meta, entry, at=entry.created_at or 0.0)


_URGENT_FIRST = "✗!◆○●·"
_NEEDS_KEYS = ("q close", "Enter open", "j/k move", "1–5 place", "r refresh")


def _card_glyph(card: InitiativeCard) -> str:
    if card.status == "resolved":
        return "●"
    if card.urgency == UrgencyTier.FAILURE_OR_WATCH:
        return "✗" if card.source in ("cron_incident", "cron_execution") else "!"
    return "!" if card.urgency == UrgencyTier.WAITING_OR_REVIEW else "·"


def _watch_glyph(health: str) -> str:
    return {"needs_action": "!", "retrying_transient": "○", "healthy_quiet": "●"}.get(health, "·")


def _execution_glyph(status: str, error: str, delivery: str) -> str:
    if error or status in _FAILURE_EXECUTION_STATUSES or delivery.strip().lower() in _FAILED_DELIVERY_OUTCOMES:
        return "✗"
    return {"claimed": "○", "running": "○", "completed": "●"}.get(status, "·")


_URGENT_FIRST = "✗!◆○●·"


def _card_glyph(card: InitiativeCard) -> str:
    if card.status == "resolved":
        return "●"
    if card.urgency == UrgencyTier.FAILURE_OR_WATCH:
        return "✗" if card.source in ("cron_incident", "cron_execution") else "!"
    return "!" if card.urgency == UrgencyTier.WAITING_OR_REVIEW else "·"


def _watch_glyph(health: str) -> str:
    return {"needs_action": "!", "retrying_transient": "○", "healthy_quiet": "●"}.get(health, "·")


def _execution_glyph(status: str, error: str, delivery: str) -> str:
    if error or status in _FAILURE_EXECUTION_STATUSES or delivery.strip().lower() in _FAILED_DELIVERY_OUTCOMES:
        return "✗"
    return {"claimed": "○", "running": "○", "completed": "●"}.get(status, "·")


def _signal_items(snapshot: PlacesSnapshot) -> tuple[_Item, ...]:
    covered = {(card.source, card.incident_key) for card in snapshot.initiatives if card.place == "signals"}
    rows = [_Item(card.id, card.title, card.status, _card_glyph(card), card.summary, card.attribution, card,
                  at=card.last_seen_at or 0.0)
            for card in snapshot.initiatives if card.place == "signals" and not (card.dismissed or card.muted)]
    # One row per muted rule, last: what it hides stays out of the way, and `u` there takes the mute back.
    muted: dict[str, InitiativeCard] = {}
    for card in snapshot.initiatives:
        if card.place == "signals" and card.muted:
            muted.setdefault(mute_rule_key(card), card)
    signals = snapshot.signals
    if signals is not None:
        names = cron_job_names(signals)
        rows.extend(_Item(f"watch:{row.id}", row.job_name, row.health, _watch_glyph(row.health), row.summary)
                    for row in signals.watches if ("watch", f"watch:{row.job_id}") not in covered)
        rows.extend(_Item(f"incident:{row.id}", cron_title(names, row.profile, row.job_id,
                          row.last_seen_at or row.first_seen_at, row.error),
                          row.state, "●" if row.state in ("resolved", "closed") else "✗", row.error,
                          f"{row.failure_type} · {row.job_id}", ref=row.job_id,
                          at=row.last_seen_at or row.first_seen_at or 0.0)
                    for row in signals.incidents
                    if ("cron_incident", f"incident:{row.job_id}:{row.error_sig}") not in covered)
        rows.extend(_Item(f"execution:{row.execution_id}", cron_title(names, row.profile, row.job_id,
                          row.ended_at or row.started_at, row.error), row.status,
                          _execution_glyph(row.status, row.error, row.delivery_outcome), row.error,
                          f"{row.delivery_outcome or row.source} · {row.job_id}", ref=row.job_id,
                          at=row.ended_at or row.started_at or 0.0)
                    for row in signals.executions
                    if ("cron_execution", f"exec:{row.job_id}:{row.execution_id}") not in covered)
        rows.extend(_Item(f"suggestion:{row.id}", row.title, row.status, "!" if row.status == "pending" else "·", row.description, row.source, at=row.created_at or 0.0)
                    for row in signals.suggestions
                    if ("suggestion", f"suggestion:{row.dedup_key}") not in covered)
        rows.extend(_Item(f"conduit:{row.id}", row.title, "Unavailable" if row.encrypted_or_unavailable else row.kind,
                          "·", "" if row.encrypted_or_unavailable else row.text, row.source)
                    for row in signals.conduit_events
                    if ("conduit_inbox", f"conduit:{row.id}") not in covered)
    # A dismissal stays listed, dimmed, so `u` can take it back.
    rows.extend(_Item(f"dismissed:{card.id}", f"{'Snoozed' if card.snoozed_until else 'Dismissed'}: {card.title}",
                      time.strftime("until %H:%M", time.localtime(card.snoozed_until)) if card.snoozed_until else "",
                      "·", card.summary, card.attribution, card)
                for card in snapshot.initiatives if card.place == "signals" and card.dismissed and not card.muted)
    rows.extend(_Item(f"muted:{rule}", f"Muted: {card.title}", "", "·", card.summary, card.attribution, card)
                for rule, card in muted.items())
    # What failed or needs you leads, quiet and paused rows close the list; ties keep their order.
    return tuple(sorted(rows, key=lambda item: _URGENT_FIRST.index(item.glyph)))


def _bot_item(profile: Profile, profiles: Sequence[Profile]) -> _Item:
    """A profile's row, its gateway in the bot board's words: a record left by a dead one never reads as running."""
    _, (state, *why), style = _gateway_parts(profile, _served_by(profiles, profile), DEFAULT_THEME)
    count = "" if profile.store else f"{profile.active} {'session' if profile.active == 1 else 'sessions'} active in 24 h"
    return _Item(profile.name, (profile.display or profile.name) + (" (this TUI)" if profile.this_tui else ""), state,
                 "!" if style == DEFAULT_THEME.warn else "·", profile.store,
                 " · ".join(filter(None, (*why, count, profile.model))), next_view=BoardView(profile.name))


class PlacesHub(Pager):
    """One alt screen; callbacks are synchronous UI dispatch, never I/O in frame()."""

    FOOTER_ROWS = 2
    SEARCHABLE = False

    def __init__(
        self,
        place: PlaceName = "inbox",
        *,
        target_id: str | None = None,
        on_place: Callable[[PlaceName], None] | None = None,
        on_refresh: Callable[[PlaceName], None] | None = None,
        on_bot_view: Callable[[BoardView], None] | None = None,
        on_inbox_detail: Callable[[InboxEntry], None] | None = None,
        prepare_action: Callable[[str, ActionTarget], str | None] | None = None,
        on_confirm: Callable[[str, ActionTarget], None] | None = None,
                 on_copy: Callable[[str], str] | None = None,
        visited: Mapping[PlaceName, float] | None = None,
        on_source_transcript: Callable[[str, str], None] | None = None,
    ) -> None:
        super().__init__("Places", ())
        self.place = place
        self.on_place = on_place
        self.on_refresh = on_refresh
        self.on_bot_view = on_bot_view
        self.on_inbox_detail = on_inbox_detail
        self.on_source_transcript = on_source_transcript
        self.prepare_action = prepare_action
        self.on_confirm = on_confirm
        self.on_copy = on_copy
        self.visited = dict(visited or {})  # when each place was last looked at; never touches read state
        self.looked: set[PlaceName] = set()  # places shown this time, to stamp on close
        self.bot_view = BoardView()
        self._panes: dict[PlaceName, _Pane] = {name: _Pane() for name in PLACES_ORDER if name != "bots"}
        self._bot_panes: dict[BoardView, _Pane] = {self.bot_view: _Pane()}
        self._scope_ok = True
        self.ticket_board_ok = True  # the owner reads the board off the UI thread; the footer only shows its answer
        self._landing = (place, target_id) if target_id is not None else None
        self._confirmation: tuple[str, _Item | None, str] | None = None
        self._runs: tuple[InboxEntry, ...] = ()  # the last Inbox read, to fold and unfold without another
        self._open_jobs: set[str] = set()
        self._said = ""  # what the last key or answer came to, until the next key
        self._pointer_x = 0  # column of the last mouse report
        self.needs = _Pane(banner="")  # the cross-tab "Needs you" rows; an overlay on a tab, not a sixth one
        self.in_needs = False
        self._open_landed = False
        self._query, self._typing = "", False
        self._dimensions: tuple[int, int] | None = None
        self._scope: tuple[str, str, str] | None = None
        self._generation = -1

    @staticmethod
    def fits(cols: int, rows: int) -> bool:
        return cols >= MIN_COLS and rows >= MIN_ROWS

    @property
    def _pane(self) -> _Pane:
        return self._bot_panes[self.bot_view] if self.place == "bots" else self._panes[self.place]

    @property
    def selected_id(self) -> str | None:
        row = self._pane.selected
        return row.id if row is not None else None

    def disarm(self) -> None:
        self._confirmation = None

    def say(self, text: str) -> None:
        self._said = text

    def resize(self, cols: int, rows: int) -> bool:
        """Call on SIGWINCH before dispatching subsequent input; false means leave for Chat."""
        dimensions = (cols, rows)
        if dimensions != self._dimensions:
            self.disarm()
            self.clear_selection()
            self._dimensions = dimensions
        return self.fits(cols, rows)

    def select_place(self, place: PlaceName) -> None:
        if place == self.place:
            return
        self.disarm()
        self.clear_selection()
        self.place = place
        if self._landing is not None and self._landing[0] != place:
            self._landing, self._open_landed = None, False  # the person went elsewhere
        # Retain anchors but conceal cached content until the new read passes its fence.
        self._pane.loading = True
        if self.on_place is not None:
            self.on_place(place)

    def take(self, snapshot: PlacesSnapshot) -> bool:
        if snapshot.view != self.place or snapshot.fence.view != snapshot.view:
            return False
        fence = snapshot.fence
        if fence.generation < self._generation:
            return False
        self._generation = fence.generation
        scope = (fence.profile, fence.principal, fence.connection_epoch)
        if self._scope is not None and self._scope != scope:
            self.disarm()
            self.clear_selection()
            self._panes = {name: _Pane() for name in PLACES_ORDER if name != "bots"}
            self._bot_panes = {self.bot_view: _Pane()}
            self._landing = None
            self._runs, self._open_jobs = (), set()
            self.needs, self.in_needs = _Pane(banner=""), False
            self.visited, self.looked = {}, set()
        self._scope = scope
        self._scope_ok = snapshot.inspection.ok
        pane = self._pane
        if self.place not in ("bots", "board"):
            pane.loading = False
        pane.banner = snapshot.banner or {
            "source_unavailable": "Source unavailable · r retries", "hold": "Updates held by a changed profile · r retries",
            "absent": "Nothing to read here yet · r checks again",
        }.get(snapshot.status, "")
        if not snapshot.inspection.ok:
            self.disarm()
            self.needs, self.in_needs = _Pane(banner=""), False
            pane.replace(())
            pane.loading = False
            pane.notice = ""
            pane.banner = pane.banner or "Source unavailable · r retries"
            return True
        if snapshot.view == "inbox":
            inbox = snapshot.inbox
            pane.notice = ""
            if inbox is None:
                self._runs = ()
                self._replace(())
            else:
                pane.notice = f"{inbox.unread_count} unread"
                if inbox.read_only_fallback:
                    pane.notice = f"Read-only; mark-read unavailable · {pane.notice}"
                if self._landing is not None and self._landing[0] == "inbox":
                    # Landing on an earlier run opens its job, so the run it names is on screen.
                    wanted = next((run for run in inbox.items if run.id == self._landing[1]), None)
                    if wanted is not None and any(_job(run) == _job(wanted) and run.delivered_at > wanted.delivered_at
                                                  for run in inbox.items):
                        self._open_jobs.add(_job(wanted))
                self._runs = tuple(inbox.items)
                self._replace(self._inbox_rows())
        elif snapshot.view == "signals":
            self._replace(_signal_items(snapshot))
        elif snapshot.view == "artifacts":
            pane.notice = "Read-only · previews are inert"
            self._replace(tuple(_artifact_item(row) for row in snapshot.artifacts.items) if snapshot.artifacts else ())
        return True

    def _inbox_rows(self) -> tuple[_Item, ...]:
        """The Inbox rows, keeping a transcript already read for a run that has not changed."""
        old = {row.target.id: row for row in self._pane.items if isinstance(row.target, InboxEntry)}
        return tuple(
            replace(row, messages=old[row.target.id].messages, detail_error=old[row.target.id].detail_error)
            if row.target.id in old and old[row.target.id].target == row.target else row
            for row in _inbox_items(self._runs, self._open_jobs)
        )

    def _replace(self, items: tuple[_Item, ...]) -> None:
        pane = self._pane
        pane.loading = False
        if self.place != "inbox":  # a source transcript already read survives a refresh of its row
            read = {row.id: row for row in pane.items if row.messages or row.detail_error}
            items = tuple(
                replace(row, messages=old.messages, detail_error=old.detail_error)
                if not (row.messages or row.detail_error) and (old := read.get(row.id)) is not None
                and getattr(old.target, "session_id", "") == getattr(row.target, "session_id", "") else row
                for row in items
            )
        pane.replace(items)
        if self._landing is not None and self._landing[0] == self.place and items:
            _, target_id = self._landing
            pane.index = next((i for i, row in enumerate(items)
                               if target_id in (row.id, getattr(row.target, "id", None))), pane.index)
            self._landing = None
            if self._open_landed:  # chosen from Needs you: one key reaches what it says
                self._open_landed = False
                self._open_row()
        if self._confirmation is not None and not self._still_selected(self._confirmation[1]):
            self.disarm()
            self.say(ITEM_CHANGED)

    def take_needs(self, inbox: PlacesSnapshot, signals: PlacesSnapshot) -> None:
        """What failed or waits, worst and newest first, then each job with an unread run."""
        tiers = (int(UrgencyTier.FAILURE_OR_WATCH), int(UrgencyTier.WAITING_OR_REVIEW))
        cards = [row for row in _signal_items(signals) if isinstance(row.target, InitiativeCard)
                 and row.target.status == "active" and row.target.urgency in tiers]
        cards.sort(key=lambda row: (row.target.urgency, -row.at, row.id))
        runs = inbox.inbox.items if inbox.inbox is not None else ()
        unread = [row for row in _inbox_items(runs, set()) if row.glyph == "◆"]
        self.needs.replace((*cards, *sorted(unread, key=lambda row: -row.at)))

    def show_needs(self) -> None:
        if self.needs.items:
            self.disarm()
            self.clear_selection()
            self.in_needs, self._query, self._typing = True, "", False

    def _open_row(self) -> None:
        row = self._pane.selected
        if row is None:
            return
        self._pane.detail = True
        if row.messages:
            self._pane.detail_top = 10**6
        if self.on_inbox_detail is not None and isinstance(row.target, InboxEntry):
            self.on_inbox_detail(row.target)

    def _needs_key(self, event: Key, rows: int) -> bool | None:
        """Keys on Needs you; None hands a place key on to the tabs."""
        char = event.char if event.name == CHAR and not event.ctrl and not event.alt else ""
        pane = self.needs
        if char == "q" or event.name == ESCAPE:
            return False
        if char and char in "12345[]":
            self.in_needs = False
            return None
        if event.name in (ENTER, RIGHT) or char == "l":
            row = pane.selected
            if row is not None:
                place: PlaceName = "inbox" if isinstance(row.target, InboxEntry) else "signals"
                self.in_needs, self._open_landed = False, True
                self._landing = (place, row.target.id if place == "inbox" else row.id)
                if place != self.place:
                    self.select_place(place)
                elif not self._pane.loading:
                    self._replace(self._pane.items)
        elif char == "r" and self.on_refresh is not None:
            self.on_refresh("inbox")
            self.on_refresh("signals")
        elif char == "?":
            pane.help = not pane.help
        elif pane.items:
            step = list_nav_step(event) or {"j": 1, "k": -1, " ": self._room(rows), "b": -self._room(rows)}.get(char, 0)
            end, start = event.name == END or char == "G", event.name == HOME or char == "g"
            if step or end or start:
                index = len(pane.items) - 1 if end else 0 if start else pane.index + step
                pane.index = max(0, min(index, len(pane.items) - 1))
        return True

    def _still_selected(self, asked: _Item | None) -> bool:
        """Whether the item a question was asked about is still the selected one, unchanged. A transcript that
        arrived for it meanwhile changes what is shown beside it, not the item."""
        now = self._pane.selected
        return asked is not None and now is not None and (asked.id, asked.target) == (now.id, now.target)

    def take_board(self, tickets: Sequence[Ticket], *, banner: str = "") -> bool:
        """Take existing Kanban reader rows. App owns board generation and action routing."""
        if self.place != "board" or not self._scope_ok:
            return False
        self._pane.banner = banner
        self._pane.notice = "Read-only · use /kanban for ticket actions"
        self._replace(tuple(_Item(f"{t.ref.board}:{t.ref.id}", t.title, t.status,
                                  "!" if t.needs_you else "○" if t.status == "running" else "·",
                                  "\n\n".join(filter(None, (t.detail, *t.updates))),
                                  f"{t.ref.board} · {t.ref.id} · {t.assignee or 'Unassigned'}", t)
                            for t in tickets))
        return True

    def take_bots(self, snapshot: BoardSnapshot) -> bool:
        if self.place != "bots" or not self._scope_ok or snapshot.view != self.bot_view or snapshot.view.tab != "bots":
            return False
        self._pane.banner = snapshot.problem
        self._pane.notice = "Read-only · r refresh"
        view = snapshot.view
        if view.session:
            session = next((row for row in snapshot.sessions if row.id == view.session), None)
            rows = (_Item(view.session, _session_title(session) if session else "Untitled session",
                          "Transcript", "·", meta=f"Profile: {view.profile}", messages=snapshot.messages),)
        elif view.profile:
            rows = tuple(_Item(row.id, _session_title(row), row.source, "·",
                               meta=f"{row.message_count} messages · {row.model}",
                               next_view=BoardView(view.profile, row.id)) for row in snapshot.sessions)
            if snapshot.unlisted:
                self._pane.notice = f"{snapshot.unlisted} delegated sessions not listed · {self._pane.notice}"
        else:
            rows = tuple(_bot_item(row, snapshot.profiles) for row in snapshot.profiles)
        self._replace(rows)
        if view.session:
            self._pane.detail = True
        return True

    def take_inbox_transcript(
        self, entry: InboxEntry, messages: Sequence[MessageRow], *, error: str = ""
    ) -> bool:
        """Accept a fenced read-only transcript for the currently selected Inbox entry."""
        if (self.place != "inbox" or self._pane.loading or not self._scope_ok
                or self._pane.selected is None or self._pane.selected.target != entry):
            return False
        pane = self._pane
        clean_error = sanitize_inline(error, max_chars=240)
        self._replace(tuple(
            replace(row, messages=tuple(messages), detail_error=clean_error) if row.target == entry else row
            for row in pane.items
        ))
        return True

    def _source_session(self) -> str:
        """The chat the selected artifact or signal says it came from; empty when it does not say."""
        row = None if self._pane.loading else self._pane.selected
        if (self.on_source_transcript is None or row is None
                or not isinstance(row.target, (ArtifactEntry, InitiativeCard))):
            return ""
        session = row.target.session_id
        return session if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", session) else ""

    def take_source_transcript(
        self, row_id: str, messages: Sequence[MessageRow], *, error: str = ""
    ) -> bool:
        """Accept the read-only transcript asked for with `t`, while its row is still the selected one."""
        if (self.place == "inbox" or self._pane.loading or not self._scope_ok
                or self._pane.selected is None or self._pane.selected.id != row_id):
            return False
        clean_error = sanitize_inline(error, max_chars=240)
        self._replace(tuple(
            replace(row, messages=tuple(messages), detail_error=clean_error) if row.id == row_id else row
            for row in self._pane.items
        ))
        return True

    def _show_bots(self, view: BoardView) -> None:
        self.disarm()
        self.clear_selection()
        self.bot_view = view
        self._bot_panes.setdefault(view, _Pane()).loading = True
        if self.on_bot_view is not None:
            self.on_bot_view(view)

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if not isinstance(event, Key):
            return True
        if event.name != "focus-out":
            self.say("")
        if self.in_needs:
            handled = self._needs_key(event, rows)
            if handled is not None:
                return handled
        char = event.char if event.name == CHAR and not event.ctrl and not event.alt else ""
        if self._typing:  # every printable key is part of the search, q and the digits included
            if event.name == ESCAPE:
                self._typing, self._query = False, ""
            elif event.name == ENTER:
                self._typing = False
            elif event.name == BACKSPACE or char:
                self._query = self._query[:-1] if event.name == BACKSPACE else self._query + char
                self._seek(0)
            return True
        if char == "0" and self.needs.items and not self._typing:
            self.show_needs()
            return True
        if char == "/" and self._pane.items and not self._pane.loading:
            self.disarm()
            self._pane.detail = False
            self._typing, self._query = True, ""
            return True
        if self._query and self._confirmation is None:
            if char in ("n", "N"):
                self._seek(1 if char == "n" else -1)
                return True
            if event.name == ESCAPE:
                self._query = ""
                return True
        if char == "q":
            self.disarm()
            return False
        if self._dimensions is not None and not self.fits(*self._dimensions):
            return False
        if event.name == "focus-out":
            self.disarm()
            return True
        pane = self._pane
        if self._confirmation is not None:
            action, item, _ = self._confirmation
            self.disarm()
            if char == "y":
                if self._still_selected(item) and self.on_confirm is not None:
                    self.on_confirm(action, item.target if item else None)
                return True
            self.say("Cancelled")
            # A key that moves still moves; every other key only cancels.
            if not (list_nav_step(event) or event.name in (PAGE_UP, PAGE_DOWN, HOME, END)
                    or (char and char in "12345[]jkgG b")):
                return True
        if char and char in "12345[]":
            self.disarm()
            self._query = ""
            index = PLACES_ORDER.index(self.place)
            self.select_place(PLACES_ORDER[(index + (1 if char == "]" else -1)) % len(PLACES_ORDER)]
                              if char in "[]" else PLACES_ORDER[int(char) - 1])
        elif pane.loading and event.name not in (ESCAPE, LEFT) and char not in ("h", "r"):
            return True
        elif event.name in (ESCAPE, LEFT) or char == "h":
            if self.place == "bots" and self.bot_view.session:
                self._show_bots(BoardView(self.bot_view.profile))
            elif pane.detail:
                pane.detail = False
                self.clear_selection()
            elif self.place == "bots" and self.bot_view.profile:
                self._show_bots(BoardView())
            elif event.name == ESCAPE:
                return False
        elif event.name in (ENTER, RIGHT) or char == "l":
            row = pane.selected
            if row is not None:
                self.clear_selection()
                split = self._dimensions is not None and self._dimensions[0] >= SPLIT_COLS
                if row.next_view is not None and (pane.detail or split):
                    self._show_bots(row.next_view)
                else:
                    self._open_row()
        elif char == "?":
            self._pane.help = not self._pane.help
        elif char == "c" and self.on_copy is not None:
            found = self._copyable()
            self.say(self.on_copy(found[1]) if found else "This row has nothing to copy.")
        elif char == "e" and self.place == "inbox":
            item = pane.selected
            # From a job row or one of its earlier runs: fold or unfold that job, and stay on its row.
            key = _job(item.target) if item is not None and isinstance(item.target, InboxEntry) else ""
            head = next((i for i, row in enumerate(pane.items) if key and row.job == key), None)
            if head is None:
                self.say(_REFUSED["e"])
            else:
                self.disarm()
                self.clear_selection()
                self._open_jobs ^= {key}
                pane.index = head
                self._replace(self._inbox_rows())
        elif char == "t" and self.place in ("signals", "artifacts"):
            row, session = pane.selected, self._source_session()
            if row is None or not session:
                self.say(_REFUSED["t"])
            else:
                self.disarm()
                self.clear_selection()
                pane.detail = True
                if row.messages:
                    pane.detail_top = 10**6
                self.on_source_transcript(row.id, session)
        elif char == "r":
            if self.on_refresh is not None:
                self.on_refresh(self.place)
        elif char in ("d", "m", "n", "p", "s", "u", "z") and self.prepare_action is not None and self.on_confirm is not None:
            item = pane.selected
            target = item.target if item else None
            if char == "m" and "mark-read unavailable" in pane.notice:
                return True  # the notice already says why
            if char == "m" and not self._can_mark_read(target):
                prompt = None
            elif char in ("d", "u", "z") and not (self.place == "signals" and isinstance(target, InitiativeCard)):
                prompt = None
            else:
                prompt = self.prepare_action(char, target)
            if prompt:
                self._confirmation = (char, item, prompt)
            else:
                self.say(_REFUSED[char])
        else:
            step = list_nav_step(event) or {"j": 1, "k": -1, " ": self._room(rows), "b": -self._room(rows)}.get(char, 0)
            if event.name in (PAGE_UP, PAGE_DOWN):
                step = self._room(rows) * (1 if event.name == PAGE_DOWN else -1)
            end = event.name == END or char == "G"
            start = event.name == HOME or char == "g"
            if step or end or start:
                self.clear_selection()
                if pane.detail:
                    pane.detail_top = max(0, 10**6 if end else 0 if start else pane.detail_top + step)
                elif pane.items:
                    index = len(pane.items) - 1 if end else 0 if start else pane.index + step
                    index = max(0, min(index, len(pane.items) - 1))
                    if index != pane.index:
                        pane.index = index
                        pane.detail_top = 0
                        pane.new_below = False
        return True

    def _matches(self) -> list[int]:
        needle = self._query.casefold()
        return [i for i, row in enumerate(self._pane.items) if needle and needle in f"{row.title} {row.state}".casefold()]

    def _seek(self, step: int) -> None:
        """Select the next match: the current row or after it while typing (step 0), else one match on or back."""
        pane, found = self._pane, self._matches()
        if not found:
            return
        if step < 0:
            index = next((i for i in reversed(found) if i < pane.index), found[-1])
        else:
            index = next((i for i in found if i >= pane.index + step), found[0])
        if index != pane.index:
            pane.index, pane.detail_top, pane.new_below = index, 0, False

    def handle_mouse(self, event: Mouse, rows: int, now: float) -> str:
        if event.pressed:
            self.disarm()
        self._pointer_x = event.x
        return super().handle_mouse(event, rows, now)

    def _scroll(self, step: int, rows: int) -> None:
        # Pager delegates wheel input here. Split view scrolls the pane under the pointer.
        pane = self._pane
        if self.in_needs:
            self.needs.index = min(max(self.needs.index + step, 0), max(0, len(self.needs.items) - 1))
            return
        if pane.loading:
            return
        self.disarm()
        detail = pane.detail
        cols = self._dimensions[0] if self._dimensions else 0
        if cols >= SPLIT_COLS:
            detail = self._pointer_x > cols * 37 // 100
        if detail:
            pane.detail_top = max(0, pane.detail_top + step)
        elif pane.items:
            index = min(max(pane.index + step, 0), len(pane.items) - 1)
            if index != pane.index:
                # The detail now shows a row nobody opened, so focus returns to the list.
                pane.index, pane.detail_top, pane.new_below, pane.detail = index, 0, False, False

    def _room(self, rows: int) -> int:
        return max(1, max_height(rows) - self.FOOTER_ROWS - 1)

    def _page(self, cols: int, rows: int, theme: Theme) -> tuple[list[Line], str]:
        if not self.resize(cols, rows):
            return [(Span(SIZE_NOTICE, theme.muted),)], ""
        pane = self._pane
        tabs: list[Span] = []
        for number, name in enumerate(PLACES_ORDER, 1):
            if cols >= 58:
                label = f"[{number}] {name.title()}  "
            else:
                label = f"[{number}]{name.title() if name == self.place else _SHORT_TABS[name]} "
            tabs.append(Span(label,
                             theme.menu_current if name == self.place and not self.in_needs else theme.menu))
        header = [tuple(tabs), (Span("─" * cols, theme.rule),)]
        if self.in_needs:
            room = self._room(rows)
            if self.needs.help:
                listed = [wrap_line((Span(key, theme.text),), cols)[0]
                          for key in (*_NEEDS_KEYS, "0 back here from a tab", "? close this")]
                return header + listed[:room], ""
            title = (Span(f"Needs you · {len(self.needs.items)}", theme.heading),)
            return header + [title, *self._master(cols, room - 1, theme, self.needs)], ""
        if pane.loading:
            return header + [(Span("Reading…", theme.muted),)], ""
        self.looked.add(self.place)  # only what was on screen; Needs you covering a tab does not count
        room = self._room(rows)
        if pane.help:
            keys = ["q close", "Esc/h back", "1-5 [ ] change place", "j/k g/G PgUp/PgDn move", "Enter/l open", "r refresh",
                    *self._action_keys(), "y confirm", "? close this"]
            listed = [wrap_line((Span(key, theme.text),), cols)[0] for key in keys]
            if len(listed) > room:  # a short screen gets them side by side
                listed = [(Span(line, theme.text),) for line in wrap(" · ".join(keys), cols)][:room]
            return header + listed, ""
        split = cols >= SPLIT_COLS
        left = cols * 37 // 100 if split else cols
        master = self._master(left, room, theme) if split or not pane.detail else []
        if not split and not pane.detail:
            return header + master, ""
        detail = self._detail(cols - left - 1 if split else cols, room, theme)
        if not split:
            return header + detail, ""
        combined = [(*a, Span(" " * max(0, left - line_width(a))), Span("│", theme.rule), *b)
                    for a, b in zip_longest(master, detail, fillvalue=())]
        return header + combined, ""

    def _master(self, cols: int, room: int, theme: Theme, needs: _Pane | None = None) -> list[Line]:
        pane = needs or self._pane
        lead = [(Span(sanitize_inline(pane.banner), theme.muted),)] if pane.banner else []
        if not pane.items:
            empty = "Nothing needs you." if needs else _EMPTY[self.place]
            return lead or [(Span(line, theme.muted),) for line in wrap(empty, cols)]
        visible = max(1, room - len(lead))
        pane.top = min(pane.top, max(0, len(pane.items) - visible))
        pane.top = min(max(pane.top, pane.index - visible + 1), pane.index)
        for index, item in enumerate(pane.items[pane.top:pane.top + visible], pane.top):
            current = index == pane.index
            status = {"○": theme.running, "✗": theme.error, "!": theme.warn, "◆": theme.hint}.get(item.glyph, theme.muted)
            # One pane is focused and says so; the other keeps a dim mark of where it was.
            away = pane.detail and self._dimensions is not None and self._dimensions[0] >= SPLIT_COLS
            mark = Span("› ", theme.muted) if current and away else pointer(current, theme)
            head = (mark, Span(f"{item.glyph} ", status),
                    Span(sanitize_inline(item.title), theme.menu_current if current else theme.text))
            # A long title gives way to the state: the state keeps STATE_COLS, or whatever a short title leaves it.
            state = sanitize_inline(item.state).replace("_", " ")
            seen = self.visited.get(("inbox" if isinstance(item.target, InboxEntry) else "signals")
                                    if needs else self.place)
            if seen is not None and item.at > seen:  # a word, so it reads without colour
                state = f"new · {state}" if len(state) <= STATE_COLS - 6 else f"new {state}"
            state = truncate(state, max(STATE_COLS, cols - line_width(head) - 2))
            tail = (Span(f"  {state}", theme.muted),) if state else ()
            lead.append((*truncate_line(head, cols - line_width(tail)), *tail))
        return [truncate_line(row, cols) for row in lead]

    def _detail(self, cols: int, room: int, theme: Theme) -> list[Line]:
        pane = self._pane
        row = pane.selected
        if row is None:
            return []
        focused = pane.detail and self._dimensions is not None and self._dimensions[0] >= SPLIT_COLS
        head = Span("❯" if focused else " ", theme.menu_current)
        # The whole title, wrapped: the list cuts it, so this is where it is read.
        title = wrap_line((head, Span(sanitize_inline(row.title), theme.heading)), cols)[:max(1, room // 2)]
        body = inert_lines(row.meta, cols, theme.muted) if row.meta else []
        if row.next_view is not None:
            body.append((Span("Enter open sessions" if row.next_view.session == "" else "Enter open transcript", theme.hint),))
        body.extend(inert_lines(_plain(row.text), cols, theme.text) if row.text else [])
        if len(row.messages) >= MESSAGE_ROWS_READ:
            body.append((Span(f"Only the last {MESSAGE_ROWS_READ} messages are shown.", theme.muted),))
        for message in row.messages:
            role = sanitize_inline(message.role)
            if role == "tool":  # one line: the answer is what gets read
                body.append(truncate_line((Span(f"tool {sanitize_inline(message.text)}", theme.muted),), cols))
                continue
            cut = "…" if len(message.text) >= MESSAGE_CHARS_READ else ""
            body += [(), (Span(role, theme.label),), *inert_lines(_plain(message.text) + cut, cols, theme.text)]
        if row.detail_error:
            body += [(), *inert_lines(f"Transcript unavailable: {row.detail_error}", cols, theme.warn)]
        if not row.text and not row.messages and not row.detail_error and row.next_view is None:
            body.append((Span("No preview available.", theme.muted),))
        visible = max(1, room - len(title))
        last_top = max(0, len(body) - visible)
        pane.detail_top = min(pane.detail_top, last_top)
        if pane.detail_top == last_top:
            pane.new_below = False
        return [*title, *body[pane.detail_top:pane.detail_top + visible]]

    def _can_mark_read(self, target: ActionTarget) -> bool:
        return (isinstance(target, InboxEntry) and target.can_mark_read and target.unread and not target.running
                and "mark-read unavailable" not in self._pane.notice)

    def _copyable(self) -> tuple[str, str] | None:
        """What `c` copies from the selected row, as (label, one inert line). Nothing is opened or run."""
        row = None if self._pane.loading else self._pane.selected
        if row is None:
            return None
        target = row.target
        if isinstance(target, ArtifactEntry) and target.reference_path:
            label, text = "path", target.reference_path
        elif isinstance(target, InboxEntry):
            label, text = "id", target.session_id
        elif isinstance(target, InitiativeCard):
            label, text = "id", target.session_id or target.job_id
        elif isinstance(target, Ticket):
            label, text = "id", target.ref.id
        else:
            label, text = "id", row.ref
        # A newline pasted into a shell runs what precedes it, so the copy is always one clean line.
        text = sanitize_inline(text)
        return (label, text) if text else None

    def _action_keys(self) -> tuple[str, ...]:
        """The keys that act on the selected row."""
        found = self._copyable() if self.on_copy is not None else None
        return (*self._row_actions(), *(("t transcript",) if self._source_session() else ()),
                *((f"c copy {found[0]}",) if found else ()))

    def _row_actions(self) -> tuple[str, ...]:
        target = self._pane.selected.target if self._pane.selected is not None and not self._pane.loading else None
        if isinstance(target, InitiativeCard):
            if target.muted:
                return ("u unmute", "s stage")
            if target.dismissed:
                return ("u wake" if target.snoozed_until else "u restore", "s stage")
            act = ("d/u dismiss/mute",) if target.status == "active" else ()
            ticket = act and target.structured_diagnosis and self.ticket_board_ok
            # Snooze goes last: on 80 columns it gives way to `p ticket`, and `?` still lists it.
            return (*act, "s stage", *(("p ticket",) if ticket else ()), *(("z snooze",) if act else ()))
        if isinstance(target, InboxEntry):
            job = _job(target)
            grouped = any(row.job == job for row in self._pane.items)
            fold = ("e fold runs" if job in self._open_jobs else "e earlier runs",) if grouped else ()
            return (*fold, *(("m read",) if self._can_mark_read(target) else ()), "n new chat", "s stage")
        return ("s stage",) if isinstance(target, ArtifactEntry) else ()

    def footer(self, position: str, theme: Theme) -> list[Line]:
        pane = self._pane
        if self.in_needs:
            named = list(_NEEDS_KEYS)
            cols = self._dimensions[0] if self._dimensions else 80
            while len(named) > 1 and len(" · ".join((*named, "? more"))) + 1 > cols:
                named.pop()
            return [(), (Span(f" {' · '.join((*named, '? more'))}", theme.status),)]
        if self._confirmation is not None:
            hint = " [y/Esc]"
            notice = sanitize_inline(self._confirmation[2])
            if self._dimensions is not None:  # the answer keys must survive a narrow screen
                cols = self._dimensions[0]
                asked = wrap_line((Span(notice + hint, theme.warn),), cols - 1)
                if len(asked) == 2 and self.fits(*self._dimensions):
                    return [(Span(" ", theme.warn), *row) for row in asked]  # no other key acts now
                notice = truncate(notice, cols - len(hint) - 1)
            notice += hint
            style = theme.warn
        else:
            notices = [] if pane.loading else [pane.notice]
            if pane.new_below and not pane.loading:
                notices.insert(0, "new below")
            if not pane.loading and pane.items:
                if self._typing or self._query:
                    found = self._matches()
                    at = found.index(pane.index) + 1 if pane.index in found else 0
                    hits = f"match {at}/{len(found)}, n/N" if found else "no match"
                    notices.insert(0, f"/{self._query}" + ("" if self._typing and not self._query else f"  {hits}"))
                elif self._dimensions is not None and len(pane.items) > self._room(self._dimensions[1]):
                    notices.insert(0, f"{pane.index + 1}/{len(pane.items)}")
            notice = self._said or " · ".join(filter(None, notices))
            style = theme.warn if self._said else theme.muted
        step, move = ("", "") if pane.loading else ("Esc back", "j/k scroll") if pane.detail else ("Enter open", "j/k move")
        # What acts on this row comes before what works everywhere; a key that does not fit goes whole, last first.
        named = ["q close", "1–5 place", step, *self._action_keys(), "r refresh", move]
        while self._dimensions is not None and len(named) > 1 and len(" · ".join((*named, "? more"))) + 1 > self._dimensions[0]:
            # The place numbers are on the tabs, so their hint goes before a key that acts on the row.
            named.remove("1–5 place") if "1–5 place" in named else named.pop()
        keys = " · ".join((*named, "? more"))
        if self._dimensions is not None and not self.fits(*self._dimensions):
            return [(), (Span("q close", theme.status),)]
        return [(Span(f" {notice}", style),), (Span(f" {keys}", theme.status),)]

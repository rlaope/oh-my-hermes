"""Local Antigravity inspection. No agent transport or history mutation."""
from __future__ import annotations

import base64
from bisect import bisect_left
from collections.abc import Callable, Iterator
import os
from pathlib import Path
import sys
from threading import Event, Lock, Thread

from ..plugin_bundle.omh.next_prompt import split_next_prompt
from . import clipboard
from .diff_pager import DIFF_TITLE, DIFF_USAGE, DiffContext, DiffPager, DiffReader, parse_diff_arg
from .escapes import strip_escapes
from .fuzzy import search_key
from .history import SEARCH_ACCEPT, SEARCH_CANCEL, HistorySearch, _shown_line
from .keys import BACKSPACE, CHAR, END, ENTER, ESCAPE, HOME, PAGE_DOWN, PAGE_UP, RIGHT, Key, Paste
from .markdown import clean_text
from .pager import HistoryPager, Pager
from .session_picker import picker_frame, picker_row
from .style import Line, Span
from .theme import Theme
from .transcript import NOTICE_WARN, AssistantBlock, NoticeBlock, Transcript, UserBlock, block_rows, is_interrupt_sentinel
from .width import truncate_line, without_last_cluster, wrap

_FILTER_LIMIT = 256
_LIVE_INTERVAL = 2.0
Message = UserBlock | AssistantBlock


def _messages(transcript: Transcript, *, prompts_only: bool = False, copy: bool = False,
              completed: AssistantBlock | None = None) -> Iterator[Message]:
    """Newest first, detached from the live blocks. Keep only settled dialogue text.

    Never carry previews, tool results, reasoning or the raw stream into a
    picker. Strip whole control strings before cleaning individual lines: an
    OSC payload can itself span lines.
    """
    for block in reversed(transcript.blocks):
        if not isinstance(block, (UserBlock, AssistantBlock)) or not block.done:
            continue
        if prompts_only and isinstance(block, AssistantBlock):
            continue
        # A closed stream may be interrupted, failed or just separated from its final
        # answer by a tool. Only explicit recorded answers or a confirmed reply qualify.
        if copy and (not isinstance(block, AssistantBlock) or (block.model is not None and block is not completed)):
            continue
        text = "\n".join(clean_text(part) for part in strip_escapes(block.text).split("\n"))
        if isinstance(block, AssistantBlock):
            text, _ = split_next_prompt(text)
            if text.strip() and not is_interrupt_sentinel(text):
                yield AssistantBlock(text, done=True, model=None, agent_name="Antigravity")
        elif text.strip():
            yield UserBlock(text)


def _report_lines(lines: list[str]) -> list[str]:
    return [clean_text(line) for line in strip_escapes("\n".join(lines)).split("\n")]


class _LiveReport:
    """One worker and one reply slot per opening, even for the same title."""

    def __init__(self, reader: Callable[[], list[str]]) -> None:
        self._lock = Lock()
        self._request = Event()
        self._request.set()
        self._closed = False
        self._pending: list[str] | None = None
        Thread(target=self._run, args=(reader,), name="agy-status", daemon=True).start()

    def _run(self, reader: Callable[[], list[str]]) -> None:
        while True:
            self._request.wait(_LIVE_INTERVAL)
            with self._lock:
                if self._closed:
                    return
                self._request.clear()
            # No lock, terminal access or mutable browser state in the read.
            try:
                lines = reader()
                if not isinstance(lines, list):
                    raise TypeError("Expected report lines")
                reply = _report_lines(lines) if lines else ["No status to show."]
            except (OSError, ValueError, TypeError, LookupError, RuntimeError, OverflowError):
                reply = ["Status unavailable · r retry"]  # never display exception details
            with self._lock:
                if self._closed:
                    return
                # Only this worker clears the event. An r during a slow read
                # supersedes its answer and schedules exactly one follow-up.
                if not self._request.is_set():
                    self._pending = reply

    def refresh(self) -> None:
        with self._lock:
            self._pending = None
            self._request.set()

    def take(self) -> list[str] | None:
        with self._lock:
            reply, self._pending = self._pending, None
            return reply

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._pending = None
            self._request.set()  # don't join a reader that may still be in local I/O


def _valid_input(key: Key | Paste, query: str) -> bool:
    if isinstance(key, Key) and (key.name != CHAR or key.ctrl or key.alt):
        return True
    text = key.text if isinstance(key, Paste) else key.char
    return len(query) + len(text) <= _FILTER_LIMIT and text.isprintable()


class _Pages(HistoryPager):
    """Use the shared pager's search keys, with hits in lazy (block, row) coordinates."""

    SEARCHABLE = True

    def __init__(self, title: str, items: list[Message] | list[str]) -> None:
        self.items = items
        self._hits: list[tuple[int, int]] = []
        super().__init__(title, count=len(items), render=self._render)

    def _render(self, index: int, width: int, theme: Theme) -> list[Line]:
        item = self.items[index]
        if isinstance(item, str):
            style = theme.brand if not index else theme.text
            return [(Span(part, style),) for part in wrap(item, width)]
        if self.title == "History" and isinstance(item, UserBlock):
            item = UserBlock("You: " + item.text)  # label only; never part of a recalled prompt
        return block_rows(item, width, theme, expanded=True, kitty_previews=False)

    def _find_matches(self, query: str) -> list[int]:
        self._hits = []
        if not query or self._drawn is None:
            return []
        # Don't materialize the whole transcript on each key. Only potential
        # matches need layout, including separate hits within a long reply.
        needle = search_key(query)
        for index, item in enumerate(self.items):
            text = item if isinstance(item, str) else item.text
            if needle in search_key(text):
                for offset, row in enumerate(self._rows(index, *self._drawn)):
                    if needle in search_key("".join(span.text for span in row)):
                        self._hits.append((index, offset))
        return [item for item, _ in self._hits]

    def _update_search_matches(self, rows: int, *, jump: bool) -> None:
        self._search_matches = self._find_matches(self._search_query)
        self._search_index = bisect_left(self._hits, (self.item, self.offset)) % len(self._hits) if self._hits else -1
        if jump:
            self._jump_to_match(rows)

    def _jump_to_match(self, rows: int) -> None:
        if 0 <= self._search_index < len(self._hits):
            self.item, self.offset = self._hits[self._search_index]
            self._step, self._to_end = 0, None
            self._settle_if_drawn(rows)

    def replace_report(self, lines: list[str], rows: int) -> bool:
        """Anchor the viewport and the selected search hit independently."""
        if lines == self.items:
            return False

        def anchor(index: int) -> int:
            # Reports have text, not IDs. Prefer the same row nearest its old
            # position, otherwise keep its ordinal, clamped if the list shrank.
            same = (i for i, line in enumerate(lines) if line == self.items[index])
            return min(same, key=lambda i: abs(i - index), default=min(index, len(lines) - 1))

        selected = None
        if self._search_matches:
            item, offset = self._hits[self._search_index]
            selected = anchor(item), offset
        self.item = anchor(self.item)
        self.items, self.count = lines, len(lines)
        self._kept_for = None  # forget cached blocks and the last page, not navigation state
        if self._drawn is not None:
            self._keep_for(*self._drawn)
            self._settle_if_drawn(rows)
            if self._search_query:
                self._update_search_matches(rows, jump=selected is None)
                if selected in self._hits:
                    self._search_index = self._hits.index(selected)
        return True

    def _page(self, cols: int, rows: int, theme: Theme) -> tuple[list[Line], str]:
        if self._search_query and self._drawn != (cols, theme):
            # A search can arrive in the same input batch as the command.
            self._keep_for(cols, theme)
            self._drawn = (cols, theme)
            self._update_search_matches(rows, jump=True)
        return super()._page(cols, rows, theme)


class Browser:
    """One chat's browser. The view owns the editor and all submission decisions."""

    def __init__(self, transcript: Transcript, cwd: Path | str, write: Callable[[str], None] | None) -> None:
        self.transcript = transcript
        self.cwd = str(cwd)
        self.write = write
        self.caret: tuple[int, int] | None = None
        self._name = ""
        self.drill = ''
        self._pager: Pager | None = None
        self._reader: DiffReader | None = None
        self._live: _LiveReport | None = None
        self._workspace = ""
        self._items: list[Message] = []
        self._history: _Pages | None = None
        self._rewind: HistorySearch | None = None
        self._query = ""
        self._page = 1
        self._height = 1
        self._small = False

    @property
    def active(self) -> bool:
        return bool(self._name)

    def open(self, name: str, arg: str = "", *, completed: AssistantBlock | None = None) -> bool:
        """True if handled here, including a refused local command."""
        if name not in ("/history", "/rewind", "/copy", "/diff"):
            return False
        self.close()
        if name == "/copy":
            # An aside, not add_notice: don't seal a streaming block for feedback.
            self.transcript.add_aside(self._copy(arg, completed))
        elif name == "/diff":
            self._diff(arg)
        else:
            self._name = name
            self._items = list(_messages(self.transcript, prompts_only=name == "/rewind"))
            self._items.reverse()  # oldest first for both HistoryPager and HistorySearch
            query = clean_text(arg)[:_FILTER_LIMIT]
            if name == "/rewind":
                self._prompts(query)
            else:
                self._filter(query)
        return True

    def report(self, title: str, lines: list[str]) -> None:
        self.close()
        self._name = "report"
        self._pager = _Pages(clean_text(title), _report_lines(lines))

    def live(self, title: str, reader: Callable[[], list[str]]) -> None:
        """Open a status pager. Supply a bounded, read-only callback scoped to this visit.

        It runs off the input thread immediately, periodically and on r. A read
        may finish after close; it must not update the view or perform actions.
        """
        self.report(title, ["Loading…"])
        self._workspace = str(self.transcript.cwd)
        self._live = _LiveReport(reader)

    def _copy(self, arg: str, completed: AssistantBlock | None) -> NoticeBlock:
        if arg.strip():
            return NoticeBlock("Usage: /copy", NOTICE_WARN)
        if self.write is None:
            return NoticeBlock("Clipboard unavailable in this view.", NOTICE_WARN)
        text = next((m.text for m in _messages(self.transcript, copy=True, completed=completed)), "")
        if not text:
            return NoticeBlock("No reply to copy yet.")
        data = text.encode("utf-8", "replace")
        route = clipboard.copy_route(os.environ, sys.platform, size=len(data))
        if route == clipboard.COPY_TOO_LARGE:
            return NoticeBlock(f"Not copied ({clipboard.HERDR_TOO_LARGE}).", NOTICE_WARN)
        if route != clipboard.COPY_PBCOPY or not clipboard.pbcopy(text, os.environ):
            self.write(f"\x1b]52;c;{base64.b64encode(data).decode('ascii')}\a")
            if route != clipboard.COPY_OSC52:
                return NoticeBlock("Sent the reply via OSC 52. Clipboard delivery unconfirmed.", NOTICE_WARN)
        return NoticeBlock("Copied the last completed reply to the clipboard.")

    def _diff(self, arg: str) -> None:
        mode = parse_diff_arg(arg)
        if mode is None:
            self.transcript.add_aside(NoticeBlock(DIFF_USAGE, NOTICE_WARN))
            return
        self._workspace = str(self.transcript.cwd)
        if not os.path.isabs(self.cwd) or (self._workspace and self._workspace != self.cwd):
            self.transcript.add_aside(NoticeBlock("Diff unavailable · session workspace unknown", NOTICE_WARN))
            return
        # One worker per open pager. Neither its snapshots nor a late read
        # can be reused by a different chat, even in the same directory.
        self._name = "/diff"
        self._reader = reader = DiffReader()
        cwd = self.cwd
        self._pager = DiffPager(
            DIFF_TITLE, session_id="antigravity", cwd=cwd, mode=mode,
            on_mode_change=lambda selected: reader.select(DiffContext("antigravity", cwd, selected)),
            on_refresh=reader.refresh,
        )
        reader.start(self._pager.current_context())

    def poll(self) -> bool:
        """Install a ready local snapshot; tell the foreground loop whether to repaint."""
        reader, pager = self._reader, self._pager
        if self._live is not None and isinstance(pager, _Pages):
            if str(self.transcript.cwd) != self._workspace:
                self._live.close()
                self._live = None
                pager.replace_report(["Status unavailable · session workspace changed"], self._height)
                return True
            lines = self._live.take()
            return lines is not None and pager.replace_report(lines, self._height)
        if reader is None or not isinstance(pager, DiffPager):
            return False
        if str(self.transcript.cwd) != self._workspace:
            reader.close()
            self._reader = None
            pager.invalidate_workspace("session workspace changed")
            return True
        snapshot = reader.take(pager.current_context(), min_generation=reader.generation())
        return snapshot is not None and pager.apply_snapshot(snapshot)

    def close(self) -> None:
        """Dismiss the browser, also on view teardown or a session change."""
        if self._live is not None:
            self._live.close()
            self._live = None
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        self._name = self._query = ""
        self.drill = ''
        self._pager = self.caret = None
        self._items = []
        self._history = self._rewind = None
        self._page = 1
        self._small = False

    def _filter(self, query: str) -> None:
        self._query = query
        needle = search_key(query)
        matches = [item for item in self._items if needle in search_key(item.text)] if query else self._items
        self._pager = self._history = _Pages("History", matches)

    def _prompts(self, query: str) -> None:
        self._name = "/rewind"
        self._pager = self._history = None
        prompts = [m.text for m in self._items if isinstance(m, UserBlock)]
        self._rewind = HistorySearch(prompts, "", query=query)

    def _picker_lines(self, cols: int, theme: Theme) -> list[Line]:
        search = self._rewind
        assert search is not None
        matches = search.matches()
        count = len(matches)
        head = (Span(f" Rewind · edit only, history stays  {search.skip + 1 if count else 0}/{count}", theme.brand),)

        def row(number: int) -> Line:
            label = _shown_line(matches[number], search_key(search.query), cols - 3)
            return picker_row(number == search.skip, "", label[:cols * 2], "", cols, theme)

        empty = " No matches · Backspace to edit" if search.entries else " No prompts yet"
        frame = picker_frame(head, count, search.skip, row, empty, search.query, cols, theme, self._height - 1)
        self._page, self.caret = frame.page, frame.caret
        return [*frame.lines, (Span(" Enter edit text · → read · Ctrl+R older · ↑↓ move · Esc back", theme.hint),)]

    def _pager_lines(self, pager: Pager, cols: int, theme: Theme) -> list[Line]:
        # Use the pager's layout, never frame(): the outer live region owns
        # cursor positioning and terminal writes, including on resize.
        size = (cols, self._height)
        if isinstance(pager, DiffPager) and pager._size and pager._size != size:
            # Keep the end in view on resize. _page clamps top to the new
            # last page *after* rewrapping the diff at the new width.
            if pager.top > 0 and pager.top == pager._last_top(pager._size[1]):
                pager.top = sys.maxsize
        pager._size = size
        body, position = pager._page(cols, self._height, theme)
        if isinstance(pager, _Pages):
            if pager is self._history:
                if not body:
                    body = [(Span(" No matches · Backspace to edit" if self._items else " No messages yet", theme.muted),)]
                action = "Enter read · Ctrl+R edit"
                if self._query:
                    action = f"Filter: {self._query} · {action}"
            else:
                action = "j/k line · space/b page · g/G ends"
                if self.drill:
                    action = '→ inspect · ' + action
                if self._live is not None:
                    action = "Live · r refresh · " + action
            footer = [(Span(f" q back · {pager.title} · / search · {action} · {position}", theme.hint),)]
        else:
            footer = pager.footer(position, theme)
        if pager.search_active or pager._search_query:
            footer = pager._apply_search_footer(footer, theme)
        return [*body, *footer]

    def lines(self, cols: int, rows: int, theme: Theme) -> list[Line]:
        """Return slot rows with one row left for the view's info line."""
        self.poll()
        self.caret = None
        self._height = rows - 1
        self._small = cols < 18 or rows < 5
        if not self.active or cols <= 0 or self._height < 1:
            return []
        if self._small:
            lines = [(Span("Enlarge · Esc back", theme.warn),)]
        elif self._pager is not None:
            lines = self._pager_lines(self._pager, cols, theme)
        else:
            lines = self._picker_lines(cols, theme)
        return [truncate_line(line, cols) for line in lines]

    def _prompt_key(self, key: Key | Paste) -> str | None:
        search = self._rewind
        assert search is not None
        if not _valid_input(key, search.query):
            return None
        if isinstance(key, Key) and key.name == ENTER and (key != Key(ENTER) or not search.current()):
            return None
        if key == Key(RIGHT):
            if prompt := search.current():
                self._pager = _Pages("message", [UserBlock(prompt)])
        elif key in (Key(HOME), Key(END), Key(PAGE_UP), Key(PAGE_DOWN)):
            last = max(0, len(search.matches()) - 1)
            moves = {Key(HOME): -last, Key(END): last, Key(PAGE_UP): -self._page, Key(PAGE_DOWN): self._page}
            search.skip = min(last, max(0, search.skip + moves[key]))
        else:
            action = search.handle_key(key)
            if action in (SEARCH_ACCEPT, SEARCH_CANCEL):
                self.close()
                return search.current() if action == SEARCH_ACCEPT else None
        return None

    def _history_key(self, pager: _Pages, key: Key | Paste) -> bool:
        if key == Key(CHAR, "r", ctrl=True):
            self._prompts(pager._search_query or self._query)
        elif key in (Key(ENTER), Key(RIGHT)) and pager.items:
            index = pager._search_matches[pager._search_index] if pager._search_matches else pager.item
            self._pager = _Pages("message", [pager.items[index]])
        elif key == Key(BACKSPACE):
            self._filter(without_last_cluster(self._query))
        elif isinstance(key, Paste) or (
            key.name == CHAR and not (key.ctrl or key.alt) and key.char not in "jk bGg/qnN"
        ):
            if _valid_input(key, self._query):
                self._filter(self._query + (key.text if isinstance(key, Paste) else key.char))
        else:
            return False
        return True

    def drill_target(self) -> str:
        if self._name == 'report' and self._pager and not self._small and not self._pager.search_active:
            return self.drill
        return ''

    def key(self, key: Key | Paste) -> str | None:
        """Only plain Enter on a rewind row returns text for the person to edit."""
        if not self.active:
            return None
        pager = self._pager
        if key == Key(CHAR, "c", ctrl=True) or (pager is None and key == Key(CHAR, "d", ctrl=True)):
            self.close()
        elif self._small and key != Key(ESCAPE):
            return None
        elif pager is None:
            return self._prompt_key(key)
        elif self._live is not None and key == Key(CHAR, "r") and not pager.search_active:
            if str(self.transcript.cwd) == self._workspace:
                self._live.refresh()
            else:
                self.poll()
        else:
            self.poll()
            if pager.search_active:
                if not _valid_input(key, pager._search_query):
                    return None
            elif pager is self._history and self._history_key(pager, key):
                return None
            if not pager.handle_key(key, self._height):
                if pager is self._history or self._name in ("/diff", "report"):
                    self.close()
                else:
                    self._pager = self._history
        return None

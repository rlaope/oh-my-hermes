"""Local Antigravity inspection. No agent transport or history mutation."""
from __future__ import annotations

import base64
from collections.abc import Callable, Iterator
import os
from pathlib import Path
import sys

from ..plugin_bundle.omh.next_prompt import split_next_prompt
from . import clipboard
from .diff_pager import DIFF_TITLE, DIFF_USAGE, DiffContext, DiffPager, DiffReader, parse_diff_arg
from .escapes import strip_escapes
from .fuzzy import search_key
from .keys import BACKSPACE, CHAR, END, ENTER, ESCAPE, HOME, PAGE_DOWN, PAGE_UP, RIGHT, Key, Paste, list_nav_step
from .markdown import clean_text
from .pager import HistoryPager, Pager
from .session_picker import picker_frame, picker_row
from .style import Line, Span
from .theme import Theme
from .transcript import NOTICE_WARN, AssistantBlock, NoticeBlock, Transcript, UserBlock, block_rows, is_interrupt_sentinel
from .width import truncate_line, without_last_cluster, wrap

_FILTER_LIMIT = 256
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


class Browser:
    """One chat's browser. The view owns the editor and all submission decisions."""

    def __init__(self, transcript: Transcript, cwd: Path | str, write: Callable[[str], None] | None) -> None:
        self.transcript = transcript
        self.cwd = str(cwd)
        self.write = write
        self.caret: tuple[int, int] | None = None
        self._name = ""
        self._pager: Pager | None = None
        self._reader: DiffReader | None = None
        self._workspace = ""
        self._items: list[Message] = []
        self._matches: list[Message] = []
        self._query = ""
        self._index = 0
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
            self._filter(clean_text(arg)[:_FILTER_LIMIT])
        return True

    def report(self, title: str, lines: list[str]) -> None:
        self.close()
        self._name = "report"

        def render(index: int, width: int, theme: Theme) -> list[Line]:
            style = theme.brand if not index else theme.text
            return [(Span(part, style),) for part in wrap(lines[index], max(1, width))]

        self._pager = HistoryPager(title, count=len(lines), render=render)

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
        """The foreground loop can mark its frame dirty when a Git read arrives."""
        reader, pager = self._reader, self._pager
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
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        self._name = self._query = ""
        self._pager = self.caret = None
        self._items = []
        self._matches = []
        self._page = 1
        self._small = False

    def _filter(self, query: str) -> None:
        self._query = query
        self._index = 0
        needle = search_key(query)
        self._matches = [item for item in self._items if not needle or needle in search_key(item.text)]

    def _picker_lines(self, cols: int, theme: Theme) -> list[Line]:
        rewind = self._name == "/rewind"
        title = "Rewind · edit only, history stays" if rewind else "History"
        action = "Enter edit text · → read" if rewind else "Enter read"
        count = len(self._matches)
        head = (Span(f" {title}  {self._index + 1 if count else 0}/{count}", theme.brand),)

        def row(number: int) -> Line:
            message = self._matches[number]
            role = "" if rewind else "You: " if isinstance(message, UserBlock) else "Antigravity: "
            label = message.text.strip().split("\n", 1)[0]
            return picker_row(number == self._index, role, label[:cols * 2], "", cols, theme)

        empty = " No matches · Backspace to edit" if self._items else " No prompts yet" if rewind else " No messages yet"
        frame = picker_frame(head, count, self._index, row, empty, self._query, cols, theme, self._height - 1)
        self._page, self.caret = frame.page, frame.caret
        return [*frame.lines, (Span(f" {action} · ↑↓ move · Esc back", theme.hint),)]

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
        if isinstance(pager, HistoryPager):
            return [*body, (Span(" Esc back · ↑↓ scroll · PgUp/PgDn · Home/End", theme.hint),)]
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

    def key(self, key: Key | Paste) -> str | None:
        """Only plain Enter on a rewind row returns text for the person to edit."""
        if not self.active:
            return None
        if key == Key(CHAR, "c", ctrl=True) or (self._pager is None and key == Key(CHAR, "d", ctrl=True)):
            self.close()
        elif self._pager is not None:
            self.poll()
            if self._pager.search_active and (isinstance(key, Paste) or key.name == CHAR):
                text = key.text if isinstance(key, Paste) else key.char
                if len(text) + len(self._pager._search_query) > _FILTER_LIMIT or not text.isprintable():
                    return None
            if not self._pager.handle_key(key, self._height):
                if isinstance(self._pager, DiffPager) or self._name == "report":
                    self.close()
                else:
                    self._pager = None
        elif key == Key(ESCAPE):
            self.close()
        elif self._small:
            return None
        elif key in (Key(ENTER), Key(RIGHT)) and self._matches:
            message = self._matches[self._index]
            if key == Key(ENTER) and self._name == "/rewind" and isinstance(message, UserBlock):
                self.close()
                return message.text
            self._pager = HistoryPager(
                "message", count=1, render=lambda _, width, theme: block_rows(message, width, theme, kitty_previews=False),
            )
        elif key == Key(BACKSPACE):
            self._filter(without_last_cluster(self._query))
        elif isinstance(key, Paste) or key.name == CHAR and not (key.ctrl or key.alt):
            text = key.text if isinstance(key, Paste) else key.char
            if len(text) + len(self._query) <= _FILTER_LIMIT and text.isprintable():
                self._filter(self._query + text)
        elif self._matches:
            last = len(self._matches) - 1
            moves = {Key(HOME): -last, Key(END): last, Key(PAGE_UP): -self._page, Key(PAGE_DOWN): self._page}
            step = moves.get(key, list_nav_step(key))
            self._index = min(last, max(0, self._index + step))
        return None

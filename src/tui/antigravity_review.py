"""Supplemental tool input excerpts. The full escaped request must follow them."""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import islice
import json

from .antigravity_session import MAX_PERMISSION, Session
from .keys import CHAR, ENTER, ESCAPE, RIGHT, Key, Paste
from .style import Line, Span
from .theme import Theme
from .width import truncate_line, wrap


@dataclass
class ModeReview:
    """An explicit native session policy change, never a response to a pending call."""
    current: str
    target: str
    label: str
    size: tuple[int, int] | None = None
    selected: bool = False
    painted: bool = False
    usable: bool = False

    def lines(self, cols: int, rows: int, theme: Theme) -> list[Line]:
        if self.size != (cols, rows):
            self.size, self.selected = (cols, rows), False
        effect = {
            'default': 'Ask before edits and commands according to your native settings.',
            'accept-edits': 'Approve workspace file edits without asking.',
            'auto': 'Approve edits and safe commands without asking. Ask before irreversible actions.',
            'plan': 'Plan before executing. This is not a read-only guarantee.',
        }[self.target]
        body = [*wrap(f"Change agy mode: {self.current} → {self.target}", max(1, cols)),
                *wrap(effect, max(1, cols)), *wrap("Applies to this agy session, not Hermes.", max(1, cols))]
        self.usable = cols >= 32 and rows >= len(body) + 3
        self.painted = self.selected and self.usable
        if not self.usable:
            self.selected = False
            return [truncate_line((Span('Enlarge · Esc back', theme.warn),), cols)]
        choice = '  Cancel     › Apply' if self.selected else '› Cancel       Apply'
        return [*((Span(line, theme.warn),) for line in body), (Span(choice, theme.user),)]

    def key(self, event: Key | Paste, chat: Session) -> bool:
        if event in (Key(ESCAPE), Key(CHAR, 'c', ctrl=True), Key(CHAR, 'd', ctrl=True)):
            return True
        if event == Key(ENTER):
            if not self.selected:
                return self.usable
            if not self.painted:
                return False
            if (chat.selected.get('mode') != self.current or chat.choices.get('mode', {}).get(self.target) != self.label
                    or not chat.configure('mode', self.target, reviewed=True)):
                chat.transcript.add_notice('The available settings changed. Reopen /permissions.')
            return True
        self.selected = event == Key(RIGHT) and self.usable
        self.painted = False
        return False


_MAX_ROWS = 8
_FIELDS = (
    ("Command", ("CommandLine", "command", "cmd")),
    ("Cwd", ("Cwd", "cwd", "WorkingDirectory")),
    ("File", ("Path", "path", "filePath", "file_path", "filepath", "TargetFile", "AbsolutePath")),
    ("Content", ("Content", "content", "CodeContent", "FileContents")),
)
_EDITS = (
    ("OldString", "NewString"), ("old_string", "new_string"), ("oldString", "newString"),
    ("OldText", "NewText"), ("oldText", "newText"), ("OldContent", "NewContent"),
    ("TargetContent", "ReplacementContent"),
)


def _quote(text: str) -> str:
    # Clip before encoding, never inside an escape. Keep quotes and the omission
    # mark separate so even a literal ellipsis in the input is unambiguous.
    size = 64
    while len(quoted := json.dumps(text[:size], ensure_ascii=True)) > 66:
        size //= 2
    return quoted + (" ..." if len(text) > size else "")


def _common(left: Sequence[str], right: Sequence[str]) -> int:
    for index, (old, new) in enumerate(zip(left, right)):
        if old != new:
            return index
    return min(len(left), len(right))


def _diff(old: str, new: str) -> Iterator[str]:
    # One changed span, not a patch. Stripping only the shared ends keeps even
    # repetitive inputs linear. Quote line endings so a final newline is visible.
    if old == new:
        return
    left, right = old.splitlines(keepends=True), new.splitlines(keepends=True)
    start = _common(left, right)
    while len(left) > start and len(right) > start and left[-1] == right[-1]:
        left.pop()
        right.pop()
    skip = 0
    if start < min(len(left), len(right)) and _quote(left[start]) == _quote(right[start]):
        skip = _common(left[start], right[start])
    for sign, lines in (("-", left), ("+", right)):
        for i, line in enumerate(lines[start:start + 2]):
            if not i and skip:
                yield f"{sign} ... {_quote(line[skip:])}"
            else:
                yield f"{sign} {_quote(line)}"
        if len(lines) > start + 2:
            yield f"{sign} ... ({len(lines) - start - 2} more lines)"


def _records(value: object) -> Iterator[dict]:
    if isinstance(value, list):
        for item in value[:_MAX_ROWS + 1]:
            if isinstance(item, dict):
                yield item


def _edits(args: dict) -> Iterator[str]:
    for before, after in _EDITS:
        old, new = args.get(before), args.get(after)
        if isinstance(old, str) and isinstance(new, str):
            yield from _diff(old, new)


def _rows(call: dict) -> Iterator[str]:
    # agy normally repeats its input. Never choose a winner or pair fields
    # across different sources. Titles and summaries are not arguments.
    raw, args = call.get("rawInput"), call.get("args")
    if raw is not None and args is not None and raw != args:
        yield "Preview omitted: args and rawInput differ."
        return
    data = raw if raw is not None else args
    paths = set()
    if isinstance(data, dict):
        for label, keys in _FIELDS:
            for key in keys:
                value = data.get(key)
                if isinstance(value, str):
                    if label == "File":
                        paths.add(value)
                    yield f"{label}: {_quote(value)}"
        yield from _edits(data)
        for key in ("Edits", "edits", "ReplacementChunks"):
            for edit in _records(data.get(key)):
                yield from _edits(edit)

    for block in _records(call.get("content")):
        path, old, new = block.get("path"), block.get("oldText"), block.get("newText")
        if block.get("type") != "diff" or not isinstance(path, str) or not path:
            continue
        if isinstance(new, str) and (old is None or isinstance(old, str)):
            paths.add(path)
            yield f"Diff: {_quote(path)}"
            yield from _diff(old or "", new)
    for location in _records(call.get("locations")):
        path = location.get("path")
        if isinstance(path, str) and path and path not in paths:
            paths.add(path)
            yield f"Location: {_quote(path)}"


def preview(detail: str) -> list[str]:
    """Return at most eight printable ASCII rows of up to 80 cells each."""
    if not isinstance(detail, str) or len(detail) > MAX_PERMISSION:
        return []
    try:
        call = json.loads(detail)
        if not isinstance(call, dict):
            return []
        rows = list(islice(_rows(call), _MAX_ROWS + 1))
    except (ValueError, RecursionError):
        return []
    if len(rows) > _MAX_ROWS:
        rows[_MAX_ROWS - 1:] = ["... more in full request"]
    return rows

"""In-memory editor for session-scoped ACP v1 elicitation/create forms, never approvals."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import unicodedata

from ..system.metadata_safety import is_secret_value_shaped, is_sensitive_metadata_text
from .composer import Composer
from .fuzzy import search_key
from .keys import CHAR, ENTER, ESCAPE, LEFT, PAGE_DOWN, PAGE_UP, TAB, Key, Paste, list_nav_step
from .markdown import clean_text
from .style import Line, Span
from .theme import Theme
from .width import cell_width, truncate_line, wrap

_MAX_FIELDS = 8
_MAX_OPTIONS = 24
_MAX_TEXT = 2048
# This is a conservative screen for recognizable prompts, not a way to grant a capability.
_NOT_A_QUESTION = re.compile(
    r"\b(?:url|uri|oauth|auth|login|passphrase|passcode|otp|pin|2fa|mfa|bearer|api key|private key|"
    r"recovery code|verification code|one time code|sign in|log in|credit card|card number|payment|"
    r"permissions?|allow|deny|grant|(?:may|can|should) i (?:run|execute|delete|write|install|proceed)|"
    r"approve|approval|authorize|authorise|sudo|command|execute|action|tool call|reject once|reject always)\b"
    r"|://|\b(?:mailto|javascript|data):"
)


def _record(value: object, *keys: str) -> dict:
    """Reject unsupported constraints instead of silently dropping them. Never interpret or echo metadata."""
    if (not isinstance(value, dict) or len(value) > len(keys) + 1 or not value.keys() <= {*keys, "_meta"}
            or (value.get("_meta") is not None and not isinstance(value["_meta"], dict))):
        raise ValueError("Unsupported form data")
    return {key: value[key] for key in keys if value.get(key) is not None}


def _label(value: object, limit: int = 512, *, exact: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Invalid form label")
    text = " ".join(clean_text(value.replace("\n", " ").replace("\r", " ")).split())
    if not text.isprintable() or not cell_width(text) or (exact and text != value):
        raise ValueError("Unreadable form label")
    normalized = unicodedata.normalize("NFKC", text)
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", normalized).casefold()
    if is_sensitive_metadata_text(normalized) or _NOT_A_QUESTION.search(re.sub(r"[_ -]+", " ", words)):
        raise ValueError("Not a non-sensitive question")
    return text


def _bounds(spec: dict, unit: str, cap: int) -> tuple[int, int]:
    low, high = spec.get("min" + unit, 0), spec.get("max" + unit, cap)
    if type(low) is not int or type(high) is not int or not 0 <= low <= high or low > cap or not high:
        raise ValueError("Invalid form limits")
    return low, min(cap, high)


def _choices(spec: dict, titled: str) -> dict[str, str]:
    """Map wire values to inert captions; never recover a value by matching a displayed title."""
    entries = spec.get(titled, spec.get("enum"))
    if (not isinstance(entries, list) or not 1 <= len(entries) <= _MAX_OPTIONS
            or (titled in spec and "enum" in spec)):
        raise ValueError("Invalid choices")
    options = {}
    labels = set()
    for item in entries:
        if titled in spec:
            option = _record(item, "const", "title", "description")
            value = _label(option.get("const"), exact=True)
            title = _label(option.get("title"))
            description = " · " + _label(option["description"]) if "description" in option else ""
        else:
            value = title = _label(item, exact=True)
            description = ""
        if value in options or search_key(title) in labels:
            raise ValueError("Ambiguous choices")
        labels.add(search_key(title))
        options[value] = title + (f" ({value})" if title != value else "") + description
    return options


@dataclass
class _Field:
    name: str
    label: str
    required: bool
    minimum: int
    maximum: int
    editor: Composer | None = None
    options: dict[str, str] = field(default_factory=dict)
    multiple: bool = False
    checked: set[str] = field(default_factory=set)
    cursor: int = 0
    skipped: bool = False

    @classmethod
    def read(cls, name: str, value: object, required: bool) -> _Field:
        _label(name, 128, exact=True)
        multiple = isinstance(value, dict) and value.get("type") == "array"
        keys = (("minItems", "maxItems", "items") if multiple else
                ("minLength", "maxLength", "enum", "oneOf", "pattern", "format"))
        spec = _record(value, "type", "title", "description", "default", *keys)
        if not multiple and (spec.get("type") != "string" or "pattern" in spec or "format" in spec):
            raise ValueError("Unsupported question type")
        title = _label(spec.get("title", name))
        label = title if name == title else f"{title} ({name})"
        if "description" in spec:
            label += " · " + _label(spec["description"])
        if multiple:
            items = _record(spec.get("items"), "type", "enum", "anyOf")
            # ACP v1: plain items have type:string; titled items omit type and use anyOf.
            if ("anyOf" in items and "type" in items) or ("enum" in items and items.get("type") != "string"):
                raise ValueError("Invalid multi-select items")
            options = _choices(items, "anyOf")
            low, high = _bounds(spec, "Items", len(options))
            selected = spec.get("default", [])
            if (not isinstance(selected, list) or len(selected) > high or ("default" in spec and len(selected) < low)
                    or any(not isinstance(x, str) or x not in options for x in selected)
                    or len(set(selected)) != len(selected)):
                raise ValueError("Invalid default choices")
            return cls(name, label, required, low, high, options=options, multiple=True, checked=set(selected))
        low, high = _bounds(spec, "Length", _MAX_TEXT)
        if "enum" in spec or "oneOf" in spec:
            options = _choices(spec, "oneOf")
            default = spec.get("default", next(iter(options)))
            if (not isinstance(default, str) or default not in options
                    or any(not low <= len(x) <= high for x in options)):
                raise ValueError("Invalid single-select choices")
            return cls(name, label, required, low, high, options=options, cursor=list(options).index(default))
        text = spec.get("default", "")
        if "default" in spec:
            if not isinstance(text, str) or not low <= len(text) <= high:
                raise ValueError("Invalid text default")
            if text:
                _label(text, high, exact=True)
        editor = Composer(text, len(text), records_history=False)
        return cls(name, label, required, low, high, editor=editor)

    def answer(self) -> str | list[str] | None:
        if self.skipped:
            return None
        if self.editor:
            return self.editor.text if self.editor.text.strip() else None
        if self.multiple:
            return [v for v in self.options if v in self.checked] or None
        return list(self.options)[self.cursor]

    def review(self) -> str:
        answer = self.answer()
        if answer is None:
            return "(skipped)"
        value = json.dumps(answer, ensure_ascii=False)
        if self.options:
            selected = answer if isinstance(answer, list) else [answer]
            captions = [self.options[v] for v in selected if self.options[v] != v]
            if captions:
                value += " · " + ", ".join(captions)
        return value

    def problem(self) -> str:
        answer = self.answer()
        if not answer and not self.required:
            return ""
        if self.multiple:
            if len(self.checked) < max(1, self.minimum):
                return f"Select {max(1, self.minimum)}–{self.maximum} choices"
            return ""
        if self.options:
            return ""
        if not answer or not cell_width(answer.strip()) or len(answer) < self.minimum:
            return f"Enter {max(1, self.minimum)}–{self.maximum} characters"
        if is_secret_value_shaped(answer):
            return "Do not enter credentials"
        return ""

    def edit(self, key: Key | Paste) -> str:
        assert self.editor is not None
        if isinstance(key, Paste) or (key.name == CHAR and not key.ctrl and not key.alt):
            text = key.text if isinstance(key, Paste) else key.char
            if len(text) + len(self.editor.text) > self.maximum or not text.isprintable():
                return f"One line · max {self.maximum} characters"
            if isinstance(key, Paste):  # No hidden paste chip in the form or its review.
                self.editor.replace(self.editor.caret, self.editor.caret, text)
            else:
                self.editor.handle(key)
        elif key.name != ENTER and not key.alt and not (key.ctrl and key.char == "j"):
            self.editor.handle(key)
        return ""


class Question:
    """The caller owns session/request correlation and drains buffered input on generation changes."""

    def __init__(self, message: str, fields: list[_Field]) -> None:
        self._message, self._fields = message, fields
        self._index = 0  # one past the last field is review
        self._visible = self._closed = False
        self._error = ""
        self._size: tuple[int, int] | None = None
        self._page = self._last = 0
        self._follow = self._can_choose = False
        self.caret: tuple[int, int] | None = None
        self.generation = 0

    @classmethod
    def read(cls, params: dict) -> Question:
        data = _record(params, "mode", "sessionId", "toolCallId", "message", "requestedSchema")
        if data.get("mode") != "form":
            raise ValueError("Expected a form")
        for identity in (data.get("sessionId"), data.get("toolCallId", "-")):
            if not isinstance(identity, str) or not 0 < len(identity) <= 256 or not identity.isprintable() or not identity.strip():
                raise ValueError("Invalid form scope")
        schema = _record(data.get("requestedSchema"), "type", "title", "description", "properties", "required")
        props = schema.get("properties")
        if schema.get("type", "object") != "object" or not isinstance(props, dict) or not 1 <= len(props) <= _MAX_FIELDS:
            raise ValueError("Expected bounded form properties")
        required = schema.get("required", [])
        if (not isinstance(required, list) or len(required) > len(props)
                or any(not isinstance(k, str) or k not in props for k in required) or len(set(required)) != len(required)):
            raise ValueError("Invalid required fields")
        message = _label(data.get("message"), 2048)
        for key in ("title", "description"):
            if key in schema:
                message += " · " + _label(schema[key])
        fields = [_Field.read(k, v, k in required) for k, v in props.items()]
        if len({search_key(f.name) for f in fields}) != len(fields):
            raise ValueError("Ambiguous field names")
        return cls(message, fields)

    def _change(self, index: int, *, page: int = 0, follow: bool = False) -> None:
        self._index, self._page, self._follow = index, page, follow
        self._visible = False
        self._error = ""
        self.generation += 1

    def lines(self, cols: int, rows: int, theme: Theme) -> list[Line]:
        """Use terminal dimensions. Reserve the frame's info line and bottom row."""
        self.caret = None
        self._visible = False
        if self._closed:
            return []
        if self._size is not None and self._size != (cols, rows):
            # Never carry a confirmation or page offset across a reflow.
            self._change(min(self._index, len(self._fields) - 1))
        self._size = cols, rows
        if cols < 32 or rows < 8:
            return [truncate_line((Span("Enlarge · Esc cancel", theme.warn),), max(cols, 0))]

        reviewing = self._index == len(self._fields)
        heading = "Review answers" if reviewing else f"Question {self._index + 1}/{len(self._fields)}"
        body = [(Span(line, theme.text),) for line in wrap(self._message, cols)]
        draft: list[Line] = []
        cursor_row = None
        capacity = rows - 5  # header, controls and cancel row always stay on screen
        if reviewing:
            for item in self._fields:
                body.extend((Span(line, theme.user),) for line in wrap(f"{item.label}: {item.review()}", cols))
            hint = "← edit · Enter send"
        else:
            field = self._fields[self._index]
            label = field.label + (" · required" if field.required else " · optional")
            body.extend((Span(line, theme.user),) for line in wrap(label, cols))
            hint = "Enter review" if self._index + 1 == len(self._fields) else "Enter next"
            if field.editor:
                height = 2 if rows >= 10 else 1
                capacity -= height
                draft, (row, col) = field.editor.render(cols - 1, height, prompt_style=theme.prompt)
            else:
                for i, (value, caption) in enumerate(field.options.items()):
                    focus = i == field.cursor
                    if focus:
                        cursor_row = len(body)
                    mark = "[x] " if value in field.checked else "[ ] " if field.multiple else ""
                    style = theme.menu_current if focus else theme.menu
                    body.extend((Span(line, style),) for line in wrap(("› " if focus else "  ") + mark + caption, cols))
                hint = ("↑↓ · Space toggle · " if field.multiple else "↑↓ choose · ") + hint
            if not field.required:
                hint += " · Tab skip"
            if self._index:
                hint += " · Shift+Tab back"

        hints = wrap(hint, cols)
        capacity -= len(hints) - 1
        self._last = (len(body) - 1) // capacity
        if self._follow and cursor_row is not None:
            self._page = cursor_row // capacity
            self._follow = False
        start = self._page * capacity
        self._can_choose = cursor_row is None or start <= cursor_row < start + capacity
        footer = "Ctrl+D decline · Esc cancel"
        if self._last:
            phase = "Review" if reviewing else f"Q{self._index + 1}/{len(self._fields)}"
            heading = f"{phase} · {self._page + 1}/{self._last + 1}"
            footer = "PgUp/PgDn · " + footer if cols >= 40 else "PgUp/PgDn ^D decline Esc cancel"
            if reviewing and self._page != self._last:
                hints = ["← edit · PgDn more"]
            elif not self._can_choose:
                hints = ["↑↓ focus · PgUp/PgDn to read"]
        lines = [(Span("Antigravity · " + heading, theme.brand),), *body[start:start + capacity]]
        if draft:
            self.caret = (len(lines) + row, col)
            lines.extend(draft)
            if cols >= len(footer) + 13:
                footer += " · No secrets"
        if self._error:
            lines.append((Span(self._error, theme.warn),))
        else:
            lines.extend((Span(text, theme.accent),) for text in hints)
        lines.append((Span(footer, theme.muted),))
        self._visible = True
        return [truncate_line(line, cols) for line in lines]

    def key(self, key: Key | Paste) -> dict | None:
        if self._closed:
            return None
        if key in (Key(ESCAPE), Key(CHAR, "c", ctrl=True)):
            self._closed = True
            return {"action": "cancel"}
        if not self._visible:
            return None
        if key == Key(CHAR, "d", ctrl=True):
            self._closed = True
            return {"action": "decline"}
        reviewing = self._index == len(self._fields)
        if key in (Key(PAGE_UP), Key(PAGE_DOWN)):
            page = self._page + (1 if key == Key(PAGE_DOWN) else -1)
            if 0 <= page <= self._last:
                self._change(self._index, page=page)
        elif self._index and (key == Key(TAB, shift=True) or (reviewing and key == Key(LEFT))):
            self._change(self._index - 1)
        elif reviewing:
            if key == Key(ENTER) and self._page == self._last:
                self._closed = True
                return {"action": "accept", "content": {f.name: a for f in self._fields if (a := f.answer()) is not None}}
        else:
            field = self._fields[self._index]
            if key == Key(TAB) and not field.required:
                field.skipped = True
                self._change(self._index + 1)
            elif key == Key(ENTER) and self._can_choose:
                field.skipped = False
                self._error = field.problem()
                if not self._error:
                    self._change(self._index + 1)
            elif field.editor:
                self._error = field.edit(key)
            elif step := list_nav_step(key):
                if 0 <= field.cursor + step < len(field.options):
                    field.cursor += step
                    self._change(self._index, follow=True)
            elif field.multiple and key == Key(CHAR, " ") and self._can_choose:
                value = list(field.options)[field.cursor]
                if value not in field.checked and len(field.checked) >= field.maximum:
                    self._error = f"Select at most {field.maximum} choices"
                else:
                    field.checked.symmetric_difference_update({value})
                    self._change(self._index, follow=True)
        return None

"""Bounded display projections of Antigravity ACP updates. Never replay them as dialogue."""
from __future__ import annotations

from dataclasses import dataclass
from difflib import unified_diff
from itertools import islice
import re
from typing import Any

from ..system.metadata_safety import is_secret_value_shaped
from .diff_view import FILE_ARROW
from .escapes import strip_escapes

_OUTPUT = 8192
_DIFF = 16384
_WORKER_TOOLS = frozenset({"agent", "worker", "subagent", "sub_agent", "spawn_agent", "run_agent",
                           "run_subagent", "start_subagent", "delegate_task", "invoke_subagent"})
_AUTH = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY|\bBearer\s+\S|\bya29\.\S|"
    r'''(?:auth(?:orization)?|cookie|password|passwd|token|secret|(?:api|access|private)[_-]?key)["']?\s*[:=]''',
    re.IGNORECASE,
)


def display_text(value: object, limit: int, *, lines: bool = False) -> str:
    """Strip terminal sequences across lines and make remaining controls visible, including bidi."""
    if not isinstance(value, str):
        return ""
    text = strip_escapes(value[:limit])
    if _AUTH.search(text) or is_secret_value_shaped(text):
        return "[redacted]"
    if not text.isprintable():
        text = "".join(c if c.isprintable() or (lines and c == "\n") else ascii(c)[1:-1] for c in text)
    return text[:limit - 1] + "…" if len(value) > limit or len(text) > limit else text


def _locations(rows: list) -> str:
    labels = []
    for row in rows[:8]:
        if not isinstance(row, dict) or not (path := display_text(row.get("path"), 256)):
            continue
        line = row.get("line")
        labels.append(f"{path}:{line}" if type(line) is int and 0 <= line < 2**32 else path)
    return display_text(", ".join(labels), 512)


def _diff(item: dict) -> str:
    """Use the transcript's inline-diff format. Never open the named file or diff truncated inputs."""
    path = display_text(item.get("path"), 256)
    before, after = item.get("oldText"), item.get("newText")
    if before is None:
        before = ""
    if not path or not isinstance(before, str) or not isinstance(after, str) or before == after:
        return ""
    header = f"a/{path}{FILE_ARROW}b/{path}\n"
    # Bound both the work and the displayed result: SequenceMatcher can be quadratic in line count.
    if max(len(before), len(after)) > _DIFF or max(before.count("\n"), after.count("\n")) > 512:
        return header + "Diff too large to preview."
    old, new = (display_text(part, _DIFF, lines=True) for part in (before, after))
    changes = unified_diff(old.splitlines(), new.splitlines(), lineterm="")
    return header + ("\n".join(islice(changes, 2, None)) or "No visible text changes.")


@dataclass
class ToolActivity:
    """Last reported state, never a live worker handle or a copy of the tool's input/output."""
    turn: int
    name: str
    title: str
    follow: bool
    status: str = ""
    review: str = ""

    @property
    def finished(self) -> bool:
        return self.status in ("completed", "failed")

    def observe(self, status: object, review: str) -> None:
        if status in ("pending", "in_progress", "completed", "failed"):
            self.status = status
        if review:
            self.review = review

    def row(self) -> str:
        # The status describes this call, not the success of a child it may have launched.
        kind = "worker tool" if self.name.lower() in _WORKER_TOOLS else "tool"
        state = self.status.replace("_", " ") or "status not reported"
        parts = (f"Turn {self.turn}", f"{kind} {self.name}", f"last reported: {state}", self.review, self.title)
        return " · ".join(part for part in parts if part)


@dataclass
class ToolDetail:
    """Only ACP's display fields, not rawInput, rawOutput, authentication data or binary resources."""
    name: str
    locations: str = ""
    output: str = ""
    diff: str = ""
    review: str = ""

    def update(self, update: dict) -> None:
        if isinstance(locations := update.get("locations"), list):
            self.locations = _locations(locations)
        # Content replaces the previous snapshot. A status-only update keeps the last one.
        if not isinstance(items := update.get("content"), list):
            return
        text, diffs = [], []
        remaining = _OUTPUT + 1
        for item in items[:32]:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "diff" and len(diffs) < 4:
                if change := _diff(item):
                    diffs.append(change)
            elif item.get("type") == "content" and remaining > 0:
                block = item.get("content")
                if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                    text.append(block["text"][:remaining])
                    remaining -= len(text[-1]) + 1
        self.output = display_text("\n".join(text), _OUTPUT, lines=True)
        self.diff = display_text("\n".join(diffs), _DIFF, lines=True)

    def completion(self, success: bool) -> dict[str, Any]:
        # The renderer shows the diff in place of output; keep a short result with it in expanded view.
        output = self.output or ("" if success else "Tool failed.")
        summary = self.locations
        if self.diff and output:
            # A summary identical to the first output line is suppressed by the transcript.
            label = summary or ("Result" if success else "Error")
            summary = f"{label} · {display_text(output, 320)}"
        if self.review:
            summary = f"{self.review} · {summary}" if summary else self.review
        return {"name": self.name, "summary": summary, "inline_diff": self.diff,
                "result": {"success": success, "output": output}}

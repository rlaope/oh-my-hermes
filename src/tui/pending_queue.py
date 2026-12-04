"""The shared gateway's pending inputs, separate from unsent TUI drafts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .markdown import clean_text


@dataclass(frozen=True)
class PendingInput:
    admission_id: str
    generation: int | None  # only a lost execution has one; queued inputs have no claim yet
    text: str

    @property
    def lost(self) -> bool:
        return self.generation is not None


@dataclass
class PendingQueue:
    rows: list[PendingInput] = field(default_factory=list)
    current: bool = False  # a replay gap invalidates edits until the owner gives a new full list
    # A number in `/queue cancel N` names the row the person saw, not the row now at that position.
    listed: list[PendingInput] = field(default_factory=list)

    @property
    def paused(self) -> bool:
        return any(row.lost for row in self.rows)

    def update(self, snapshot: Mapping[str, object], session_id: str) -> None:
        """Only a full `pending` array replaces the projection; ordinary session info often omits it."""
        raw = snapshot.get("pending")
        if not isinstance(raw, list):
            return
        rows = []
        for row in raw:
            if not isinstance(row, dict) or row.get("status") not in ("queued", "unknown"):
                continue
            ref, admission_id = row.get("ref"), row.get("admission_id")
            if ref is not None and (not isinstance(ref, dict) or ref.get("session_id") != session_id):
                continue
            if not isinstance(admission_id, str) or not admission_id.strip():
                continue
            lost = row["status"] == "unknown"
            generation = row.get("execution_generation")
            if lost and (type(generation) is not int or generation < 1):
                continue
            text = row.get("text")
            shown = " ".join(clean_text(text[:240]).split()) if isinstance(text, str) else ""
            if row.get("display_kind") == "hidden":
                shown = "[hidden input]"
            rows.append(PendingInput(admission_id, generation if lost else None, shown or "[no text]"))
        self.rows = rows
        self.current = True

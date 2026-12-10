"""Main-screen watch controls. Opening the strip never submits an action."""
from __future__ import annotations

from collections.abc import Callable
from queue import Empty, SimpleQueue
from threading import Thread

from .keys import CHAR, DOWN, ENTER, ESCAPE, UP, Key
from .markdown import clean_text
from .watch_actions import WatchActionError, WatchActionResult, WatchActions, WatchSnapshot

_ACTIONS = ("pause", "resume", "cancel", "ack-incident", "doctor")


class WatchActionStrip:
    def __init__(self, client: WatchActions, profile: str, job_id: str, wake: Callable[[], None]) -> None:
        self.client = client
        self.profile = profile
        self.job_id = job_id
        self.wake = wake
        self.snapshot: WatchSnapshot | None = None
        self.choice = 0
        self.confirming: tuple[str, str | None] | None = None
        self.result: WatchActionResult | None = None
        self.message = ""
        self.working = False
        self._results: SimpleQueue[WatchSnapshot | WatchActionResult | WatchActionError] = SimpleQueue()
        self.refresh()

    def _start(self, call: Callable[[], WatchSnapshot | WatchActionResult]) -> None:
        self.working = True
        self.message = ""
        self.result = None

        def worker() -> None:
            try:
                result = call()
            except (WatchActionError, OSError) as exc:
                result = WatchActionError(str(exc))
            self._results.put(result)
            self.wake()

        Thread(target=worker, daemon=True, name="omh-watch-action").start()

    def refresh(self) -> None:
        self.snapshot = None
        self._start(lambda: self.client.snapshot(self.profile, self.job_id))

    def take(self) -> bool:
        try:
            result = self._results.get_nowait()
        except Empty:
            return False
        self.working = False
        if isinstance(result, WatchActionError):
            self.snapshot = None
            self.message = clean_text(str(result))[:400]
        elif isinstance(result, WatchSnapshot):
            self.snapshot = result
        else:
            self.result = result
            self.snapshot = None  # reconfirm from a fresh read for every subsequent action
            self.message = clean_text(result.summary)[:400]
        return True

    def handle_key(self, event: Key) -> bool:
        """Return false only when the strip should close."""
        char = event.char if event.name == CHAR and not (event.ctrl or event.alt) else ""
        if self.working:
            return True
        if event.name == ESCAPE or char == "q":
            if self.confirming is None:
                return False
            self.confirming = None
        elif self.confirming is not None:
            if event.name == ENTER and self.snapshot is not None:
                action, incident = self.confirming
                checkpoint = self.snapshot.checkpoint
                self.confirming = None
                self._start(lambda: self.client.execute(
                    action, self.profile, self.job_id, checkpoint=checkpoint, incident_id=incident,
                ))
        elif char == "r":
            self.refresh()
        elif self.snapshot is not None:
            if event.name in (UP, DOWN) or char in ("j", "k"):
                step = -1 if event.name == UP or char == "k" else 1
                self.choice = (self.choice + step) % len(_ACTIONS)
            elif event.name == ENTER:
                action = _ACTIONS[self.choice]
                incidents = self.snapshot.open_incident_ids
                if action == "ack-incident" and len(incidents) != 1:
                    self.message = "Select an exact incident via the CLI; this watch does not have exactly one open incident."
                else:
                    self.message = ""
                    self.confirming = (action, incidents[0] if action == "ack-incident" else None)
        return True

    def inline_hints(self) -> tuple[str, ...]:
        target = f"{self.profile}:{self.job_id}"
        if self.working:
            return (f"Watch {target}: waiting for Hermes…", "Watch: waiting for Hermes…")
        if self.confirming:
            action, incident = self.confirming
            what = f"{action} {incident or target}"
            return (f"Confirm {what}? Enter confirm · Esc back", f"{what}? Enter / Esc")
        if self.message:
            return (f"{self.message}  r refresh · q close", "Watch: r refresh · q close")
        if self.snapshot:
            action = _ACTIONS[self.choice]
            health = self.snapshot.health_state.replace("_", " ")
            detail = clean_text(self.snapshot.last_error or self.snapshot.last_delivery_error)[:200]
            if not detail and self.snapshot.open_incident_ids:
                detail = f"{len(self.snapshot.open_incident_ids)} open incident(s)"
            status = f"{health}: {detail}" if detail else health
            return (f"{action}  ↑↓ choose · Enter select · q close  |  {target}: {status}",
                    f"{action} · ↑↓ / Enter / q")
        return ("Watch actions: r refresh · q close",)

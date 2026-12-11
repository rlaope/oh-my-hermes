"""Main-screen watch controls. Opening the strip never submits an action."""
from __future__ import annotations

from collections.abc import Callable
from queue import Empty, SimpleQueue
from threading import Thread

from ..maintenance.watch_view import CONSUMER_HEALTH_LABELS
from .keys import CHAR, DOWN, ENTER, ESCAPE, UP, Key
from .markdown import clean_text
from .watch_actions import RefreshRequired, WatchActionError, WatchActionResult, WatchActions, WatchSnapshot
from .width import cell_width, truncate

_ACTIONS = (
    ("pause", "Pause schedule", "Pause"),
    ("resume", "Resume schedule", "Resume"),
    ("cancel", "Cancel active run", "Cancel run"),
    ("ack-incident", "Acknowledge incident", "Ack incident"),
    ("doctor", "Check watch health", "Check health"),
)
_OUTCOME_LABELS = {
    "changed": "Changed", "noop": "No change", "ok": "Check passed", "findings": "Issues found",
    "timed_out": "Outcome unknown", "unverified": "Outcome unknown", "failed": "Action failed",
}


class WatchActionStrip:
    def __init__(self, client: WatchActions, profile: str, job_id: str, wake: Callable[[], None]) -> None:
        self.client = client
        self.profile = profile
        self.job_id = job_id
        self.wake = wake
        self.snapshot: WatchSnapshot | None = None
        self.choice = 0
        self.confirming: tuple[str, str | None] | None = None
        self._painted_at: float | None = None
        self.result: WatchActionResult | None = None
        self.message = ""
        self.outcome = ""
        self.working = False
        self._results: SimpleQueue[WatchSnapshot | WatchActionResult | WatchActionError] = SimpleQueue()
        self.refresh()

    def _start(self, call: Callable[[], WatchSnapshot | WatchActionResult]) -> None:
        self.working = True
        self.message = ""
        self.outcome = ""
        self.result = None

        def worker() -> None:
            result: WatchSnapshot | WatchActionResult | WatchActionError = WatchActionError(
                "Could not complete the watch action. Refresh to check its current state."
            )
            try:
                result = call()
            except WatchActionError as exc:
                result = exc
            except (OSError, ValueError, TypeError, KeyError) as exc:
                result = WatchActionError(str(exc))
            finally:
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
            self.outcome = "State changed" if isinstance(result, RefreshRequired) else "Watch unavailable"
        elif isinstance(result, WatchSnapshot):
            self.snapshot = result
        else:
            self.result = result
            self.snapshot = None  # reconfirm from a fresh read for every subsequent action
            self.message = clean_text(result.summary)[:400]
            self.outcome = _OUTCOME_LABELS.get(result.status, "Check result")
        return True

    def disarm(self) -> None:
        self.confirming = None
        self._painted_at = None

    def mark_painted(self, at: float) -> None:
        if self.confirming is not None and self._painted_at is None:
            self._painted_at = at

    def handle_key(self, event: Key) -> bool:
        """Return false only when the strip should close."""
        char = event.char if event.name == CHAR and not (event.ctrl or event.alt) else ""
        ctrl_c = event.name == CHAR and event.ctrl and not event.alt and event.char == "c"
        if self.working:
            return True
        if event.name == ESCAPE or char == "q" or ctrl_c:
            if self.confirming is None:
                return False
            self.disarm()
        elif self.confirming is not None:
            fresh = self._painted_at is not None and (
                event.arrived_at is None or event.arrived_at > self._painted_at
            )
            if char == "y" and fresh and self.snapshot is not None:
                action, incident = self.confirming
                checkpoint = self.snapshot.checkpoint
                self.disarm()
                self._start(lambda: self.client.execute(
                    action, self.profile, self.job_id, checkpoint=checkpoint, incident_id=incident,
                ))
            elif char != "y":
                self.disarm()  # any other key only takes the confirmation back, as `SessionPicker.arming` does
        elif char == "r":
            self.refresh()
        elif self.snapshot is not None:
            if event.name in (UP, DOWN) or char in ("j", "k"):
                step = -1 if event.name == UP or char == "k" else 1
                self.choice = (self.choice + step) % len(_ACTIONS)
            elif event.name == ENTER:
                action, _, _ = _ACTIONS[self.choice]
                incidents = self.snapshot.open_incident_ids
                if action == "ack-incident" and len(incidents) != 1:
                    self.message = "Use the CLI to select an exact incident."
                    self.outcome = "No incident" if not incidents else "Multiple incidents"
                else:
                    self.message = ""
                    self.outcome = ""
                    self.confirming = (action, incidents[0] if action == "ack-incident" else None)
        return True

    def inline_hint(self, width: int) -> str:
        target = f"{self.profile}:{self.job_id}"
        _, label, short = _ACTIONS[self.choice]
        if self.working:
            forms = (f"Waiting for Hermes: {target}", "Waiting for Hermes…")
        elif self.confirming:
            _, incident = self.confirming
            forms = (
                f"{label}: {incident or target} · y confirm · Esc back",
                f"{short} {incident or target}? y · Esc",
                f"{short}? y confirm · Esc",
            )
        elif self.message:
            forms = (f"{self.message} · r refresh · q close", f"{self.outcome} · r refresh · q exit")
        elif self.snapshot:
            raw = self.snapshot.health_state
            health = CONSUMER_HEALTH_LABELS.get(raw, raw.replace("_", " ").capitalize())
            detail = clean_text(self.snapshot.last_error or self.snapshot.last_delivery_error)[:200]
            if not detail and self.snapshot.open_incident_ids:
                detail = f"{len(self.snapshot.open_incident_ids)} open incident(s)"
            status = f"{health}: {detail}" if detail else health
            forms = (f"{label} · ↑↓ choose · Enter select · q close | {target}: {status}",
                     f"{label} · ↑↓ choose · Enter select · q close | {target}: {health}",
                     f"{short} · {target} · ↑↓ · Enter · q",
                     f"{short} · ↑↓ · Enter · q")
        else:
            forms = ("r refresh · q exit",)
        return next((form for form in forms if cell_width(form) <= width), truncate(forms[-1], width))

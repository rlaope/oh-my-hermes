"""Terminal Persistent Mode. Only the main composer's direct input can authorize a run.

The session's gateway still owns every turn. A controller can request one next prompt after
a matching, admitted turn. Background work belongs to a separate, explicitly requested Hermes Kanban task.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
from typing import TYPE_CHECKING, Any

from ..plugin_bundle.omh import persistent_input
from .aura import aura_text
from .markdown import clean_text
from .motion import METER_CELLS, share_meter
from .style import Line, Span
from .theme import workflow_aura
from .transcript import NOTICE_INFO, NOTICE_WARN, NoticeBlock, as_text
from .turn_ends import TURN_STOPPED
from .width import line_width, truncate_line

if TYPE_CHECKING:
    from concurrent.futures import Future

    from ..plugin_bundle.omh.persistent import Persistent


PERSISTENT_LABEL = "Persistent"
# The state in a glyph as well as a word: a loop under way, one holding for its next round, one stopped.
PERSISTENT_MARKS = {"active": "↻", "waiting": "↻", "armed": "○", "paused": "▪"}


class PersistentMixin:
    persistent: Persistent | None = None
    persistent_turn: object | None = None
    persistent_admitted = False
    persistent_preview_policy = "explicit"
    suggested_input = ""
    persistent_wait: tuple[float, float] = (0.0, 0.0)  # when the countdown shown ends, and the seconds it began with
    persistent_background: tuple[str, str, Future[str]] | None = None

    def _restore_persistent(self, *, requested: bool = False) -> None:
        home, hermes = self._omh_home(), self.environ.get("HERMES_HOME")
        self.persistent = None
        # Snapshot profile preferences at session boundaries, never from an animation tick.
        self.persistent_preview_policy = persistent_input.policy(hermes)
        if home and hermes and self.stored_id:
            if not requested and not persistent_input.state_path(home, hermes, self.stored_id).is_file():
                return
            from ..plugin_bundle.omh.persistent import Persistent

            self.persistent = Persistent(home, hermes, self.stored_id, clock=self.wall_clock)

    def _persistent_waiting(self) -> bool:
        return self.persistent is not None and self.persistent.state == "waiting"

    def _hold_persistent(self, reason: str) -> None:
        mode = self.persistent
        if mode is not None and mode.state in ("active", "waiting", "armed"):
            mode.hold(reason)
            self.dirty = True

    def _persistent_notice(self, text: str, level: str = NOTICE_INFO) -> None:
        if self.transcript.command is not None:
            self.transcript.add_notice(text, level)
        else:
            # A control entered mid-stream, or a terminal verdict, must not seal a partial reply.
            self.transcript.add_aside(NoticeBlock(text, level))

    def _persistent_line(self, cols: int) -> Line | None:
        """The Persistent row over the composer: its state, one meter, then the facts, the ones to act on first.

        The meter is the share of the run's budget used (its rounds or its minutes, whichever is further along), or,
        while it waits, the countdown to the next round draining; an armed or paused row has none. A narrow row loses facts from the end, and the
        meter only once it has no room beside the state."""
        mode = self.persistent
        if mode is None or mode.state not in ("armed", "active", "waiting", "paused"):
            return None
        theme, status = self.theme, mode.status()
        budget = max(status["rounds"] / max(status["max_rounds"], 1),
                     status["elapsed_seconds"] / max(status["max_seconds"], 1))
        spent = f"{status['rounds']}/{status['max_rounds']} rounds · " \
                f"{status['elapsed_seconds'] // 60}/{status['max_seconds'] // 60} min"
        share: float | None = min(budget, 1.0)
        if mode.state == "waiting":
            left = mode.due_in()
            began = self.persistent_wait
            ends = self.wall_clock() + left
            if abs(began[0] - ends) > 0.5:  # another wait: a new round, a retry or a new loop
                began = self.persistent_wait = ends, max(left, 1.0)
            share = left / began[1]
            state = f"next round in {status['wait_seconds']}s"
            facts = ["Esc pauses", spent, status["progress"], f"review {status['review']}", status["strategy"],
                     status["reason"]]
        elif mode.state == "paused":
            share, state = None, "paused"
            facts = [status["reason"], "/persistent resume", spent]
        elif mode.state == "armed":
            share, state = None, "armed"
            facts = ["your next message is the objective", "/persistent stop cancels"]
        else:
            state = "working"
            facts = [spent, status["progress"], f"review {status['review']}", status["strategy"], status["reason"]]
        moves = mode.state != "paused" and self._aura_moves("persistent")
        # Keep countdown, progress and control hints steady. Only an active turn already ticking moves.
        phase = self._held_frame() if mode.state == "active" and self._busy() else 0
        base, glint = workflow_aura(theme, "persistent")
        label = aura_text(PERSISTENT_LABEL, base, glint, phase) if moves else [Span(PERSISTENT_LABEL, theme.label)]
        mark = Span(PERSISTENT_MARKS[mode.state] + " ", theme.warn if mode.state == "paused" else theme.label)
        head: Line = (mark, *label, Span(f" {state}", theme.warn if mode.state == "paused" else theme.text))
        meter: Line = ()
        if share is not None:
            meter = (Span("  "), *share_meter(share, base[len(base) // 2] if base else theme.label, theme.dim))
            if line_width(head) + METER_CELLS + 2 > cols:
                meter = ()
        said = " · ".join(fact for fact in (" ".join(clean_text(str(fact)).split()) for fact in facts) if fact)
        return truncate_line((*head, *meter, Span(f"  {said}", theme.muted)), cols)

    def _persistent_slash(self, text: str, images: tuple, depth: int) -> None:
        if depth:
            self._persistent_notice("Type /persistent directly to control the session.", NOTICE_WARN)
            return
        home = self.environ.get("HERMES_HOME")
        if not home:
            self._persistent_notice("Persistent mode needs a local, stored Hermes session.", NOTICE_WARN)
            return
        policy = self.persistent_preview_policy = persistent_input.policy(home)
        self._persistent_command(persistent_input.parse(text, policy=policy), text, images)

    def _persistent_input(self, text: str, shown: str, images: tuple) -> bool:
        """Direct non-command input, before a busy turn can turn it into a steer."""
        suggested, self.suggested_input = self.suggested_input, ""
        if text == suggested:
            self._hold_persistent("New prompt")
            return False
        if (shown or text).strip().startswith(("/", "!")):
            return False
        # Match the grammar first, so ordinary prompts and paste chips never cause a profile read.
        control = persistent_input.parse(text, policy="natural") if not shown or shown == text else None
        if control is not None:
            self.persistent_preview_policy = persistent_input.policy(self.environ.get("HERMES_HOME"))
            if self.persistent_preview_policy != "natural":
                control = None
        if control is None and self.persistent is not None and self.persistent.state == "armed":
            control = ("start", text)
        if control is None:
            self._hold_persistent("New prompt")
            return False
        self._cancel_auto_continue("new input")
        self._persistent_command(control, text, images)
        return True

    def _persistent_command(self, control: tuple[str, str] | None, text: str, images: tuple = ()) -> None:
        if control is None or control[0] in ("help", "invalid"):
            self._persistent_notice(persistent_input.HELP)
            return
        action, objective = control
        if action == "disabled":
            self._hold_persistent(persistent_input.DISABLED)
            self._persistent_notice(persistent_input.DISABLED, NOTICE_WARN)
            return
        if action in ("background", "task"):
            self._start_persistent_background(objective, images, lookup=action == "task")
            return
        if self.persistent is None:
            self._restore_persistent(requested=True)
        mode = self.persistent
        if mode is None or not self.sid:
            if not text.startswith("/"):
                self._give_back(text, images)
            self._persistent_notice("Persistent mode needs a local, stored Hermes session.", NOTICE_WARN)
            return
        if action in ("start", "resume"):
            if action == "start" and mode.state in ("active", "waiting"):
                self._hold_persistent("Another objective was requested")
            if images or self._automatic_prompt_held():
                if not text.startswith("/"):
                    self._give_back(text, images)
                self._persistent_notice(
                    "Persistent mode needs an idle main session with no standing goal, draft, images or pending input.",
                    NOTICE_WARN)
                return
            self.auto_continues = 0
            self.suggestion = None
        prompt = mode.command(action, objective)
        self._persistent_notice(mode.line())
        if action == "stop" and mode.state == "stopped":
            if not self._busy():
                self._note_turn(TURN_STOPPED)  # a waiting DAG cannot restart itself on the next launch
            self._interrupt_persistent()
        if not prompt and action == "start" and objective and not text.startswith("/"):
            self._give_back(text, images)
        if prompt:
            self._start_turn("", lambda: self._send_persistent(mode, prompt, objective))

    def _start_persistent_background(self, objective: str, images: tuple, *, lookup: bool = False) -> None:
        """Inspect or submit one local request off the event loop. Only Hermes can dispatch the task."""
        if self.persistent_background is not None:
            self._persistent_notice("Waiting for the previous Hermes Kanban receipt.", NOTICE_WARN)
            return
        if not lookup and (images or self._automatic_prompt_held() or not self.environ.get("HERMES_HOME")
                           or (self.persistent is not None and self.persistent.state in ("active", "armed", "waiting"))):
            self._persistent_notice(
                "Background work needs an idle stored session, a text objective and no active foreground goal.",
                NOTICE_WARN)
            return
        from concurrent.futures import ThreadPoolExecutor

        from .kanban_actions import KanbanClient

        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="omh-persistent-kanban")
        try:
            client = KanbanClient(self.environ)
            if lookup:
                future = worker.submit(client.persistent_task_status, self.launch_profile, objective)
            else:
                future = worker.submit(client.create_persistent_task, self.launch_profile, self.stored_id, objective)
        finally:
            worker.shutdown(wait=False)
        self.persistent_background = self.stored_id, self.launch_profile, future
        future.add_done_callback(lambda _finished: self._wake_loop())
        if not lookup:
            self._persistent_notice("Requesting a separate Hermes Kanban task. Wait for its receipt before closing.")

    def _take_persistent_background(self) -> None:
        pending = self.persistent_background
        if pending is None or not pending[2].done():
            return
        self.persistent_background = None
        session, profile, future = pending
        if session != self.stored_id or profile != self.launch_profile:
            return
        if future.cancelled() or future.exception() is not None:
            self._persistent_notice("No confirmed task receipt. Check /kanban before retrying.", NOTICE_WARN)
        else:
            self._persistent_notice(future.result())
        self.dirty = True

    def _interrupt_persistent(self) -> None:
        # A stop may precede either the admission receipt or message.start. It may never stop a foreign turn.
        if (self.persistent is not None and self.persistent.state == "stopped" and self.persistent_turn is not None
                and self.turn_ours and self.persistent_admitted and not self.interrupting):
            self._stop_turn()

    def _send_persistent(self, mode: Persistent, prompt: str = "", shown: str = "") -> None:
        """A model check can wait on a picker. Recheck ownership and every hold before taking a round."""
        if mode is not self.persistent or mode.state != ("active" if prompt else "waiting"):
            self._drain_unless_busy()
            return
        if prompt and persistent_input.policy(self.environ.get("HERMES_HOME")) == "off":
            self._hold_persistent(persistent_input.DISABLED)
            self._drain_unless_busy()
            return
        if self._automatic_prompt_held(allow_children=not prompt) or self.decoder.holding:
            self._hold_persistent("Another task, draft or decision needs attention")
            self._drain_unless_busy()
            return
        if not prompt:
            prompt = mode.take(live_child=any(agent.finished_at is None for agent in self.roster.agents.values()))
        if not prompt:
            if mode.state != "waiting":
                self._persistent_notice(mode.line())
            self.dirty = True
            return
        self.persistent_turn = object()
        self.persistent_admitted = False
        self._submit_prompt(prompt, shown=shown or mode.line())

    def _persistent_when_due(self) -> None:
        mode = self.persistent
        if (mode is None or mode.state != "waiting" or self.decoder.holding
                or self.starting is not None or mode.due_in() > 0):
            return
        if self._automatic_prompt_held(allow_children=True):
            self._hold_persistent("Another task, draft or decision needs attention")
            return
        self._start_turn("", lambda: self._send_persistent(mode))

    def _observe_persistent(self, payload: Mapping[str, Any]) -> None:
        mode = self.persistent
        if mode is not None and mode.state == "active" and self.persistent_turn is not None and self.turn_ours:
            if not self.persistent_admitted:
                self._hold_persistent("Missing admission receipt")
                return
            result = payload.get("result")
            if payload.get("is_error") is True:
                # Preserve denials and approval requests, but the executor's failure wins over a success-shaped body.
                if isinstance(result, str):
                    try:
                        result = json.loads(result)
                    except (ValueError, RecursionError):
                        result = None
                result = {**(result if isinstance(result, Mapping) else {}), "error": "Tool failed"}
            mode.observe(as_text(payload.get("name")), result, payload.get("args"))

    def _finish_persistent(self, payload: Mapping[str, Any]) -> None:
        """A paused or stopped turn still belongs to this mode, so ordinary recovery must stay off."""
        mode = self.persistent
        if mode is None or mode.state != "active":
            return
        status = as_text(payload.get("status"))
        if (not self.persistent_admitted or not self.turn_ours or self.stop_asked or self.interrupting
                or self.hermes_queued or self.cut_in is not None or self.goal is not None
                or status not in ("complete", "error") or payload.get("paused") or payload.get("unsaved")
                or payload.get("partial") or self._auto_continue_held()):
            self._hold_persistent("Turn interrupted or awaiting input")
            return
        error = as_text(payload.get("error")) or as_text(payload.get("failure_reason"))
        mode.finish(error or as_text(payload.get("text")), error=bool(error) or status == "error")
        if mode.state != "waiting":
            self._persistent_notice(mode.line())
        self.dirty = True

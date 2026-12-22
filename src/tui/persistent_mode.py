"""Terminal Persistent Mode. Only the main composer's direct input can authorize a run.

The session's gateway still owns every turn. A controller can request one next prompt after
a matching, admitted turn. Background work belongs to a separate, explicitly requested Hermes Kanban task.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import TYPE_CHECKING, Any

from ..plugin_bundle.omh import persistent_input
from .aura import aura_text
from .markdown import clean_text
from .mode_split import ModeSplit, split_modes
from .motion import METER_CELLS, share_meter
from .style import Line, Span
from .theme import workflow_aura
from .transcript import NOTICE_INFO, NOTICE_WARN, NoticeBlock, as_text
from .turn_ends import TURN_STOPPED
from .width import line_width, truncate, truncate_line

if TYPE_CHECKING:
    from concurrent.futures import Future

    from ..plugin_bundle.omh.persistent import Persistent


PERSISTENT_LABEL = "Persistent"
PERSISTENT_IDLE_NOTICE = (
    "Persistent mode needs an idle main session with no standing goal, draft, images or pending input.")
# One message that names two modes (`mode_split`): the parts are shown before either starts.
SPLIT_BOTH, SPLIT_ONE, SPLIT_KEEP = "Start both", "Send as one message", "Keep draft"
SPLIT_QUESTION = ("This message names two modes.\nDAG, here: {dag}\nPersistent, in the background: {goal}\n"
                  "{note}")
SPLIT_FOLDER = "The background task works in its own temporary folder, not in this one. Give it full paths."
SPLIT_OFF = "Persistent is off in this profile, so the two cannot start separately."
SPLIT_PASTED = "This message has a paste chip, so the two cannot start separately from it."
SPLIT_IMAGE = "A background task cannot take an image, so the two cannot start separately."
SPLIT_PART_CELLS = 160  # of each part in that question
SPLIT_UNCONFIRMED_NOTICE = "The DAG was not started. The message is back in the input."
SPLIT_HELD_NOTICE = ("The background task is queued. The DAG was not started because this session is in use. "
                     "Its command is back in the input.")
SPLIT_LEFT_NOTICE = ("The background task is queued from the previous session. Check /kanban. The DAG was not started. "
                     "Its command is back in the input.")
# The state in a glyph as well as a word: a loop under way, one holding for its next round, one stopped.
PERSISTENT_MARKS = {"active": "↻", "waiting": "↻", "armed": "○", "paused": "▪"}


def _image_tokens(images: tuple) -> list[tuple[str, Any]]:
    return [(image.label, image) for image in images]


class PersistentMixin:
    persistent: Persistent | None = None
    persistent_turn: object | None = None
    persistent_admitted = False
    persistent_preview_policy = "explicit"
    suggested_input = ""
    persistent_wait: tuple[float, float] = (0.0, 0.0)  # when the countdown shown ends, and the seconds it began with
    persistent_background: tuple[str, str, Future[str]] | None = None
    # What the person chose to send, until its question has closed: with the split, or None to send it whole.
    split_ready: tuple[ModeSplit | None, str, str, tuple, tuple] | None = None
    split_asked: Sequence[tuple[str, str, tuple, tuple]] = ()  # the messages whose question is open or waits to open
    split_waits: tuple[str, str, tuple] | None = None  # a split message, its DAG command and images, until the receipt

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
                self._persistent_notice(PERSISTENT_IDLE_NOTICE, NOTICE_WARN)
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

    def _ask_split(self, text: str, shown: str, chips: tuple, images: Any) -> bool:
        """Whether the message names a DAG and a Persistent goal, which the person then starts, sends whole or takes
        back. Only typed words can start a goal, so a part with a paste chip or an image can only go whole."""
        split = split_modes(shown)
        if split is None or text == self.suggested_input:
            return False
        kept = tuple(images)
        blocked = ""
        if persistent_input.policy(self.environ.get("HERMES_HOME")) == "off":
            blocked = SPLIT_OFF
        elif shown != text:
            blocked = SPLIT_PASTED
        elif any(image.label and image.label in split.goal for image in kept):
            blocked = SPLIT_IMAGE

        asked = text, shown, chips, kept
        # A Persistent start takes neither a chip nor an image, so with it in front the whole message cannot go either.
        whole = shown.lstrip()[:4].casefold() == "/dag" or not (blocked or kept)
        choices = (*(() if blocked else (SPLIT_BOTH,)), *((SPLIT_ONE,) if whole else ()), SPLIT_KEEP)
        if choices == (SPLIT_KEEP,):
            self._give_back_shown(*asked)
            self._persistent_notice(blocked, NOTICE_WARN)
            return True

        def decided(choice: str) -> None:
            self.split_asked.remove(asked)
            if choice not in (SPLIT_BOTH, SPLIT_ONE):
                self._give_back_shown(*asked)
                return
            # The question is still open here, and an open question holds a Persistent start.
            self.split_ready = split if choice == SPLIT_BOTH else None, text, shown, chips, kept
            self._wake_loop()

        dag, goal = (truncate(" ".join(clean_text(part).split()), SPLIT_PART_CELLS)
                     for part in (split.dag.split(maxsplit=1)[1], split.goal))
        self.split_asked = [*self.split_asked, asked]
        self._ask_locally(SPLIT_QUESTION.format(dag=dag, goal=goal, note=blocked or SPLIT_FOLDER),
                          choices, decided)
        return True

    def _return_split(self) -> None:
        """The gateway went away with the question open, so nobody will answer it: the message comes back."""
        asked, self.split_asked = self.split_asked, ()
        for message in asked:
            self._give_back_shown(*message)

    def _give_back_shown(self, text: str, shown: str, chips: tuple, images: tuple) -> None:
        """Back as it was typed: into an empty draft its paste chips are chips again, so they still count as pasted."""
        draft = self._draft()
        if chips and not draft.text:
            draft.restore(shown, chips, _image_tokens(images))
        else:
            self._give_back(text, images)

    def _send_whole(self, text: str, shown: str, chips: tuple, images: tuple) -> None:
        """The message as it was typed. A refused Persistent command says why and leaves the text to nobody, so what
        did not start comes back."""
        pending = self.persistent_background
        control = None if text.lstrip()[:4].casefold() == "/dag" else persistent_input.parse(text)
        self._submit(text, shown, chips, images, split=False)
        if control is None:
            return
        if control[0] == "background":
            started = self.persistent_background is not None and self.persistent_background is not pending
        else:
            started = self.persistent is not None and self.persistent.state == "active"
        if not started and text not in self._draft().expanded():
            self._give_back_shown(text, shown, chips, images)

    def _start_split(self, split: ModeSplit, text: str, images: tuple) -> None:
        """The background goal first: starting it needs the idle session that the DAG is about to take."""
        waiting = self.persistent_background
        self._start_persistent_background(split.goal, ())
        if self.persistent_background is None or self.persistent_background is waiting:
            self._give_back(text, images)  # refused, and the reason is on screen
            return
        self.split_waits = text, split.dag, images

    def _finish_split(self, *, receipt: bool, left: bool = False) -> None:
        """The DAG once Hermes confirmed the background task. The wait can take seconds, so the session must still be
        this one and idle: a turn, a draft, a picked rewind or a session switch since then gets the command back."""
        waits, self.split_waits = self.split_waits, None
        if waits is None:
            return
        text, dag, images = waits
        if not receipt:
            self._give_back(text, images)
            self._persistent_notice(SPLIT_UNCONFIRMED_NOTICE, NOTICE_WARN)
        elif left or self._automatic_prompt_held():
            self._give_back(dag, images)
            self._persistent_notice(SPLIT_LEFT_NOTICE if left else SPLIT_HELD_NOTICE, NOTICE_WARN)
        else:
            self._submit(dag, images=images, split=False)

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
        if self.split_ready is not None:
            (split, text, shown, chips, images), self.split_ready = self.split_ready, None
            if split is None:
                self._send_whole(text, shown, chips, images)
            else:
                self._start_split(split, text, images)
        pending = self.persistent_background
        if pending is None or not pending[2].done():
            return
        self.persistent_background = None
        session, profile, future = pending
        from ..plugin_bundle.omh.persistent_background import RECEIPT

        confirmed = (not future.cancelled() and future.exception() is None and future.result().startswith(RECEIPT))
        if session != self.stored_id or profile != self.launch_profile:
            self._finish_split(receipt=confirmed, left=True)
            return
        if future.cancelled() or future.exception() is not None:
            self._persistent_notice("No confirmed task receipt. Check /kanban before retrying.", NOTICE_WARN)
            self._finish_split(receipt=False)
        else:
            self._persistent_notice(future.result())
            self._finish_split(receipt=confirmed)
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

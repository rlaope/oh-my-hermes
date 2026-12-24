"""Steering, input modes, effort, the queue rows, the key guide and the approval bell.

Two harnesses. Most cases drive an `App` whose gateway client only records:
the test sends keys through `App._on_input`, reads the calls the app made, and
hands back the answer it wants through `App._on_response`, so a refusal, a
wrong scope or a late answer is one line. Every recorded call is checked
against the gateway contract the way `GatewayClient` checks it before a byte
is written. The end-to-end cases run `main` against the replay gateway from
`test_tui_app`, with `session.redirect` and `config.set` answered from the
scenario's answer table in Hermes 6c61c3e27d's shapes.
"""

from __future__ import annotations

import ast
import base64
from collections import deque
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
from unittest.mock import patch

from _tui_gateway_replay import Scenario, spans
from _tui_lines import composer_text, INFO_INSET, line_text, lines_text, rule_edges, RULE_ROW, without_badge
from test_tui_app import (
    INTERRUPTED,
    LIVE_ID,
    NO_TERMIOS,
    UNREAD_DEFAULT,
    AppTestCase,
    FakePoller,
    ScriptedTerminal,
    TYPED_AHEAD,
    Step,
    startup_answers,
    info_row_of,
)
from omh.tui import app as app_module
from omh.tui import gateway_contract as contract
from omh.tui import modes as modes_module
from omh.tui import screen as screen_module
from omh.tui import transcript as transcript_module
from omh.tui.app import (
    ATTACH_LEFT_NOTICE, OSC52_COPY, QUEUE_EDIT_HINT, QUEUE_HELD_HINT, RESIZE_SETTLE_SECONDS, SEND_NOW_HINT,
    SLOT_ARM_SECONDS, STEER_FALLBACK_KEY, App, QueuedLine, queue_lines,
)
from omh.tui.frame import MODE_ACCEPT, MODE_ACCEPT_PLAN, MODE_NORMAL, MODE_PLAN
from omh.tui.gateway import Event, GatewayUnavailable, Response, ServerRequest
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, TAB, UP, Key, KeyDecoder, Paste
from omh.tui.layout import MIN_COLS, MIN_ROWS, slot_cap
from omh.tui.modes import EFFORT_CYCLE
from omh.tui.pager import Pager
from omh.tui.screen import CLEAR_SCREEN_AND_SCROLLBACK
from omh.tui.session_picker import SessionPicker, SessionRow
from omh.tui.slash import RUNS_DURING_TURN, parse_slash, plan_invocation
from omh.tui.style import Style
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import (
    NOTICE_ERROR,
    NOTICE_WARN,
    STEER_SENT,
    AssistantBlock,
    CommandBlock,
    NoticeBlock,
    SteerBlock,
    ThinkingBlock,
    UserBlock,
    block_rows,
    queued_prompt_rows,
)
from omh.tui.width import line_width

SID = "live-1"
CTRL_ENTER = Key(ENTER, ctrl=True)
CTRL_ENTER_BYTES = b"\x1b[13;5u"  # kitty CSI u; modifyOtherKeys sends ESC[27;5;13~
SHIFT_TAB = Key(TAB, shift=True)
SHIFT_TAB_BYTES = b"\x1b[Z"
# Hermes 6c61c3e27d's answers to the per-session switch (`_set_yolo`, methods_config_set.py).
YOLO_IS_ON = {"key": "yolo", "value": "1", "scope": "session"}
YOLO_IS_OFF = {"key": "yolo", "value": "0", "scope": "session"}
YOLO_ON_CALL = ("config.set", {"key": "yolo", "session_id": SID, "value": "on"})
YOLO_OFF_CALL = ("config.set", {"key": "yolo", "session_id": SID, "value": "off"})
CTRL_T = Key(CHAR, "t", ctrl=True)
PLAN_PROMPT = "[/plan — plan mode]\n\nFor this turn, you are in PLAN MODE.\n\nTask to plan:\nfix the flaky test\n"


class RecordingClient:
    """What `App` needs from a gateway client, kept in memory; nothing is spawned."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.answers: list[tuple[str, dict]] = []
        self.inbox: list[object] = []  # what the next `poll` hands the loop
        self.forgotten: list[int] = []  # request ids the app stopped waiting for

    def poll(self) -> list[object]:
        items, self.inbox = self.inbox, []
        return items

    def wake_fd(self) -> None:
        return None  # nothing to select on: a test drives the loop's reads itself

    def wake(self) -> None:
        pass  # no descriptor to make readable

    def request(self, method: str, params: dict) -> int:
        problem = contract.call_problem(method, params)
        if problem:
            raise ValueError(problem)
        self.calls.append((method, params))
        return len(self.calls)

    def respond(self, request_id: str, frame: dict) -> None:
        self.answers.append((request_id, frame))

    def forget(self, request_id: int) -> None:
        self.forgotten.append(request_id)

    def named(self, method: str) -> list[dict]:
        return [params for name, params in self.calls if name == method]


def make_app(*, busy: bool = False, rows: int = 24, cols: int = 80, **options: object) -> tuple[App, RecordingClient]:
    client = RecordingClient()
    # The living wallpaper paints the blank cells and the update notice asks npm; their own tests turn them on (the
    # update notice's with its fetch injected). The main screen's mouse (a drag selects, the wheel up hands it to the
    # terminal) is left to the terminal as `OMH_TUI_MOUSE=0` leaves it, which is the behaviour these tests pin
    # byte for byte; `tests/test_tui_main_mouse.py` turns it on.
    environ = {"OMH_TUI_WALLPAPER": "0", "OMH_TUI_UPDATE_CHECK": "0", "OMH_TUI_MOUSE": "0",
               **options.pop("environ", {})}  # type: ignore[dict-item]
    # Never the machine's real clipboard: a Ctrl+V that finds no image reads no text unless a test hands one in.
    options.setdefault("read_clipboard_text", lambda: None)
    app = App(ScriptedTerminal(rows, cols), client, environ, poller=FakePoller(), **options)  # type: ignore[arg-type]
    app.sid = SID
    app.turn_pending = busy
    # A dag tree's rows are all there from their first frame: most of these clocks stand still, so a row that types
    # itself in never would be (`tests/test_tui_live_dock.py` pins the arrival, with the app's own `Arrival`).
    app.tree_arrival.draw = lambda _of, lines, *_rest: list(lines)  # type: ignore[method-assign]
    app.launch_layout = False  # a session past its launch; the launch's full-screen frame is OpeningTests' (real loop)
    return app, client


def type_text(app: App, text: str) -> None:
    for char in text:
        app._on_input(Key(CHAR, char))


def answer(app: App, client: RecordingClient, result: dict | None = None, error: dict | None = None) -> None:
    """Answer the newest call. A redirect `rejected` while its turn runs goes again as a steer, answered the same
    (`test_a_redirect_rejected_mid_turn_goes_again_as_a_steer` answers the two apart)."""
    sent = len(client.calls)
    app._on_response(Response(sent, result, error))
    if ((result or {}).get("status") == "rejected" and client.calls[sent - 1][0] == "session.redirect"
            and len(client.calls) > sent and client.calls[-1][0] == "session.steer"):
        app._on_response(Response(len(client.calls), result, None))


def call_id(client: RecordingClient, method: str) -> int:
    """The id `client` gave the newest `method` call, for an answer that does not come right after its call."""
    return max(number for number, (name, _params) in enumerate(client.calls, 1) if name == method)


# An agent without active-turn redirect: the send-now key's `session.redirect` goes again as `session.steer`.
NO_REDIRECT = {"code": 4010, "message": "agent does not support active-turn redirect"}


def show_mode(app: App, mode: str) -> None:
    """Put `app` in `mode` as the composer shows it: accept (approvals off), plan (the TUI's flag), or both."""
    app.approvals_off = mode in (MODE_ACCEPT, MODE_ACCEPT_PLAN)
    app.plan_mode = mode in (MODE_PLAN, MODE_ACCEPT_PLAN)


def notices(app: App, level: str | None = None) -> list[str]:
    """What the transcript said, in order: each notice, and each part of a command's output under its echo."""
    said: list[str] = []
    for block in app.transcript.blocks:
        if isinstance(block, NoticeBlock):
            parts = [(block.text, block.level)]
        elif isinstance(block, CommandBlock):
            parts = block.parts
        else:
            continue
        said += [text for text, kind in parts if level is None or kind == level]
    return said


def steers_of(blocks: list) -> list[str]:
    return [line_text(row) for block in blocks if isinstance(block, SteerBlock) for row in block_rows(block, 100, DEFAULT_THEME)]


def steers(app: App) -> list[str]:
    """The rows of the steers Hermes answered, written or still held under the tail until the turn reads them (one
    Hermes has not answered yet is held too, and left out)."""
    blocks = [*app.transcript.blocks, *app.transcript._held]
    return steers_of([block for block in blocks if not (isinstance(block, SteerBlock) and block.state == STEER_SENT)])


class SteerTests(unittest.TestCase):
    def test_ctrl_enter_during_a_turn_steers_with_the_typed_text(self) -> None:
        app, client = make_app(busy=True)
        type_text(app, "use the other file")
        app._on_input(CTRL_ENTER)
        self.assertEqual(client.calls, [("session.redirect", {"session_id": SID, "text": "use the other file"})])
        self.assertEqual(app.composer.text, "")
        self.assertEqual(steers(app), [])  # nothing is claimed before Hermes answers
        self.assertIn("┃ ❯ use the other file", lines_text(app.transcript.live_lines(80, DEFAULT_THEME)))
        answer(app, client, {"status": "queued", "text": "use the other file"})
        self.assertEqual(steers(app), ["┃ ❯ use the other file"])
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertFalse(app.queued)

    def test_a_steer_of_two_lines_shows_both(self) -> None:
        app, client = make_app(busy=True)
        type_text(app, "first line")
        app._on_input(Key(ENTER, shift=True))
        type_text(app, "second line")
        app._on_input(CTRL_ENTER)
        self.assertEqual(client.named("session.redirect"), [{"session_id": SID, "text": "first line\nsecond line"}])
        answer(app, client, {"status": "queued", "text": "first line\nsecond line"})
        self.assertEqual(steers(app), ["┃ ❯ first line", "┃   second line"])  # every line, as the prompt it is

    def test_ctrl_enter_while_idle_is_enter(self) -> None:
        sent = []
        for key in (Key(ENTER), CTRL_ENTER):
            app, client = make_app()
            type_text(app, "a prompt")
            app._on_input(key)
            sent.append(client.calls)
        self.assertEqual(sent[0], [("prompt.submit", {"session_id": SID, "text": "a prompt"})])
        self.assertEqual(sent[1], sent[0])

    def test_a_rejected_steer_goes_as_a_normal_prompt(self) -> None:
        # The turn ended before the text arrived: idle by the time the answer is read, so it is sent now.
        app, client = make_app(busy=True)
        type_text(app, "too late")
        app._on_input(CTRL_ENTER)
        app.turn_pending = False
        answer(app, client, {"status": "rejected", "text": "too late"})
        self.assertEqual(client.calls[1:], [("prompt.submit", {"session_id": SID, "text": "too late"})])
        self.assertEqual(notices(app), [])

    def test_a_rejected_steer_while_the_tui_still_waits_on_a_turn_joins_the_queue(self) -> None:
        app, client = make_app(busy=True)
        type_text(app, "too early")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "rejected", "text": "too early"})
        self.assertEqual([text for text, *_ in app.queued], ["too early"])
        self.assertEqual(client.named("prompt.submit"), [])

    def test_a_steer_hermes_cannot_take_is_not_lost(self) -> None:
        # 4010 twice: the agent takes neither a redirect nor a steer.
        app, client = make_app(busy=True)
        type_text(app, "keep this")
        app._on_input(CTRL_ENTER)
        answer(app, client, error=NO_REDIRECT)
        answer(app, client, error={"code": 4010, "message": "agent does not support steer"})
        self.assertEqual([text for text, *_ in app.queued], ["keep this"])
        (warning,) = steers(app)
        self.assertEqual(warning, "⧗ queued — Hermes refused the steer (agent does not support steer) · keep this")

    def test_a_steer_hermes_does_not_take_never_interrupts_the_turn(self) -> None:
        # Sent as a prompt.submit mid-turn, Hermes' `interrupt` or `steer` busy mode would redirect the turn.
        refusals = {"rejected": {"result": {"status": "rejected", "text": "and the docs"}},
                    "4010": {"error": {"code": 4010, "message": "agent does not support steer"}}}
        for name, frame in refusals.items():
            with self.subTest(refusal=name):
                app, client = make_app(busy=True)
                type_text(app, "and the docs")
                app._on_input(CTRL_ENTER)
                if name == "4010":
                    answer(app, client, error=NO_REDIRECT)
                answer(app, client, frame.get("result"), frame.get("error"))
                self.assertEqual(client.named("prompt.submit"), [])
                self.assertEqual([text for text, *_ in app.queued], ["and the docs"])
                app._on_event(Event("message.complete", SID, {"text": "done"}))  # the turn ends: it goes now
                self.assertEqual(
                    client.named("prompt.submit"), [{"session_id": SID, "text": "and the docs", "queued": True}]
                )

    def test_a_steer_refused_once_the_session_is_idle_goes_as_a_prompt_at_once(self) -> None:
        app, client = make_app(busy=True)
        type_text(app, "too late")
        app._on_input(CTRL_ENTER)
        app.turn_pending = False
        answer(app, client, error=NO_REDIRECT)
        answer(app, client, error={"code": 4010, "message": "agent does not support steer"})
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "too late"}])
        self.assertIn("sent as a prompt — Hermes refused the steer (agent", steers(app)[0])

    def test_in_plan_mode_the_refused_steer_waits_as_the_plan_command(self) -> None:
        app, client = make_app(busy=True)
        show_mode(app, MODE_PLAN)
        type_text(app, "fix the flaky test")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "rejected", "text": "fix the flaky test"})
        self.assertEqual(client.named("slash.exec"), [])  # /plan waits for the turn's end, as any command does
        self.assertEqual([text for text, *_ in app.queued], ["fix the flaky test"])
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertEqual(client.calls[-1], ("slash.exec", {"command": "plan fix the flaky test", "session_id": SID}))
        answer(app, client, {"type": "send", "message": PLAN_PROMPT})
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": PLAN_PROMPT, "queued": True}])

    def test_the_notice_for_a_taken_steer_is_true_of_both_things_hermes_means_by_queued(self) -> None:
        # Hermes 6c61c3e27d answers {"status": "queued", "text": ...} when the turn takes the steer
        # (_apply_correction) and when it queues the text as the next prompt during compression.
        app, client = make_app(busy=True)
        type_text(app, "check the tests too")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "queued", "text": "check the tests too"})
        (row,) = steers(app)
        self.assertEqual(row, "┃ ❯ check the tests too")
        self.assertNotIn("applied", row)

    def test_ctrl_enter_with_nothing_typed_sends_nothing(self) -> None:
        app, client = make_app(busy=True)
        app._on_input(CTRL_ENTER)
        type_text(app, "   ")
        app._on_input(CTRL_ENTER)
        self.assertEqual(client.calls, [])

    def test_ctrl_enter_on_a_slash_command_runs_the_command(self) -> None:
        app, client = make_app(busy=True)
        type_text(app, "/queue")
        app._on_input(CTRL_ENTER)
        self.assertEqual(client.calls, [])
        self.assertEqual(notices(app), ["Nothing is queued."])

    def test_ctrl_enter_answers_an_open_question_instead_of_steering(self) -> None:
        now = [100.0]
        app, client = make_app(busy=True, clock=lambda: now[0])
        app._on_server_request(ServerRequest("srq-1", "vault.code", {}))
        now[0] += SLOT_ARM_SECONDS
        type_text(app, "123456")
        app._on_input(CTRL_ENTER)
        self.assertEqual(client.answers, [("srq-1", {"result": {"value": "123456"}})])
        self.assertEqual(client.calls, [])

    def test_the_steer_command_steers_a_running_turn_and_sends_a_prompt_when_idle(self) -> None:
        app, client = make_app(busy=True)
        type_text(app, "/steer check the tests too")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [("session.steer", {"session_id": SID, "text": "check the tests too"})])
        answer(app, client, {"status": "queued", "text": "check the tests too"})
        self.assertEqual(steers(app), ["┃ ❯ check the tests too"])

        app, client = make_app()
        type_text(app, "/steer check the tests too")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [("prompt.submit", {"session_id": SID, "text": "check the tests too"})])

    def test_the_steer_command_without_text_says_how_and_sends_nothing(self) -> None:
        for busy in (True, False):
            with self.subTest(busy=busy):
                app, client = make_app(busy=busy)
                type_text(app, "/steer")
                app._on_input(Key(ENTER))
                self.assertEqual(client.calls, [])
                self.assertEqual(notices(app, NOTICE_WARN), ["Usage: /steer <text to add to the running turn>"])

    def test_a_queued_prompt_is_sent_as_a_prompt_never_as_a_steer(self) -> None:
        app, client = make_app(busy=True)
        type_text(app, "wait for the turn")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])
        app.turn_pending = False
        app._drain_queue()
        self.assertEqual(
            client.calls, [("prompt.submit", {"session_id": SID, "text": "wait for the turn", "queued": True})]
        )

    def test_a_steer_answered_after_its_session_was_left_comes_back_to_the_composer(self) -> None:
        answers = {
            "rejected": ({"status": "rejected", "text": "keep this"}, None),
            "refused": (None, {"code": 4010, "message": "agent does not support steer"}),
            "taken": ({"status": "queued", "text": "keep this"}, None),
        }
        for name, (result, error) in answers.items():
            for leave in ("new", "switch"):
                with self.subTest(answer=name, leave=leave):
                    app, client = make_app(busy=True)
                    type_text(app, "keep this")
                    app._on_input(CTRL_ENTER)
                    steer = len(client.calls)
                    if leave == "new":
                        app._on_new_session({"session_id": "live-2", "stored_session_id": "stored-2"})
                    else:
                        app._on_session_resumed("stored-2", {"session_id": "live-2", "stored_session_id": "stored-2"})
                    app._on_response(Response(steer, result, error))
                    # The new session's catalog is asked for too; nothing goes to either session for the steer.
                    self.assertEqual(
                        [method for method, _params in client.calls[steer:]], ["session.close", "commands.catalog"]
                    )
                    self.assertEqual(app.composer.text, "keep this")
                    self.assertFalse(app.queued)
                    self.assertIn(app_module.STEER_LEFT_NOTICE, notices(app, NOTICE_WARN))
                    self.assertFalse(any("queued by Hermes" in text for text in notices(app)))

    def test_a_steer_unanswered_after_its_session_was_left_comes_back_and_nothing_is_sent(self) -> None:
        for leave in ("new", "switch"):
            with self.subTest(leave=leave):
                now = [100.0]
                app, client = make_app(busy=True, clock=lambda: now[0])
                type_text(app, "keep this")
                app._on_input(CTRL_ENTER)
                steer = len(client.calls)
                if leave == "new":
                    app._on_new_session({"session_id": "live-2", "stored_session_id": "stored-2"})
                else:
                    app._on_session_resumed("stored-2", {"session_id": "live-2", "stored_session_id": "stored-2"})
                now[0] += 3600
                app._expire_calls()
                self.assertEqual(
                    [method for method, _params in client.calls[steer:]], ["session.close", "commands.catalog"]
                )
                self.assertEqual(app.composer.text, "keep this")
                self.assertFalse(app.queued)
                said = app_module.STEER_LEFT_UNANSWERED_NOTICE.format(seconds=app_module.CALL_ANSWER_SECONDS)
                self.assertIn(said, notices(app, NOTICE_WARN))  # said in the session now live

    def test_a_steer_that_comes_back_never_lands_in_an_answer_or_over_a_draft(self) -> None:
        now = [100.0]
        app, client = make_app(busy=True, clock=lambda: now[0])
        type_text(app, "keep this")
        app._on_input(CTRL_ENTER)
        steer = len(client.calls)
        app._on_new_session({"session_id": "live-2", "stored_session_id": "stored-2"})
        type_text(app, "a draft")
        app._on_server_request(ServerRequest("srq-1", "sudo", {"command": "apt install x"}))
        app._on_response(Response(steer, {"status": "rejected", "text": "keep this"}, None))
        self.assertEqual(app.composer.text, "")  # the composer holds the answer to the question now
        now[0] += SLOT_ARM_SECONDS
        app._on_input(Key(ENTER))
        self.assertEqual(client.answers, [("srq-1", {"result": {"value": ""}})])
        self.assertEqual(app.composer.text, "a draft\nkeep this")

        app, client = make_app(busy=True)  # no question open: the text goes after the draft being typed
        type_text(app, "keep this")
        app._on_input(CTRL_ENTER)
        steer = len(client.calls)
        app._on_new_session({"session_id": "live-2", "stored_session_id": "stored-2"})
        type_text(app, "a draft")
        app._on_response(Response(steer, None, {"code": 4010, "message": "agent does not support steer"}))
        self.assertEqual(app.composer.text, "a draft\nkeep this")

    def test_the_send_now_key_is_ctrl_enter_only_once_the_terminal_has_sent_a_report(self) -> None:
        app, _client = make_app(busy=True)
        app.terminal.keyboard_protocol = True  # type: ignore[attr-defined]  # asked, as on an allowlisted terminal
        self.assertIsNone(send_now_row(app))  # nothing queued: no row, and the info line names no steer key
        self.assertNotIn("steer", info_row_of(drawn(app)))
        for event in app.decoder.feed(b"x\r"):  # a terminal that ignored the request: Ctrl+Enter comes as Enter
            app._on_input(event)
        self.assertEqual(send_now_row(app), "  ⎿  Queued · ctrl+j to send now · ↑ to edit")
        for event in app.decoder.feed(b"\x1b[108;5u"):  # Ctrl+L, as kitty reports it (Esc would interrupt the turn)
            app._on_input(event)
        self.assertEqual(send_now_row(app), "  ⎿  Queued · ctrl+enter to send now · ↑ to edit")

    def test_a_kitty_flags_answer_names_ctrl_enter_before_any_key_and_types_nothing(self) -> None:
        for answer, key in ((b"\x1b[?1u", "ctrl+enter"), (b"\x1b[?0u", "ctrl+j")):
            with self.subTest(answer=answer):
                app, _client = make_app(busy=True)
                type_text(app, "ab")
                app._take_input(answer)  # the start-up query's answer, or one that came after its wait
                type_text(app, "c")
                self.assertEqual(app.composer.text, "abc")
                app._on_input(Key(ENTER))  # queued behind the turn
                self.assertEqual(send_now_row(app), f"  ⎿  Queued · {key} to send now · ↑ to edit")

    def test_the_send_now_key_steers_with_the_oldest_queued_prompt_and_takes_it_off_the_queue(self) -> None:
        for data in (CTRL_ENTER_BYTES, b"\n", b"\x1b[27;5;13~"):  # Ctrl+Enter reported, Ctrl+J, modifyOtherKeys
            with self.subTest(data=data):
                app, client = make_app(busy=True)
                queue(app, "first queued", "second queued")
                app._take_input(data)
                self.assertEqual(client.calls, [("session.redirect", {"session_id": SID, "text": "first queued"})])
                self.assertEqual([line.text for line in app.queued], ["second queued"])
                self.assertIn("┃ ❯ first queued", lines_text(app.transcript.live_lines(80, DEFAULT_THEME)))
                answer(app, client, {"status": "queued", "text": "first queued"})
                self.assertEqual(steers(app), ["┃ ❯ first queued"])

    def test_a_refused_send_now_goes_back_to_the_head_of_the_queue_as_it_was(self) -> None:
        for refusal in ({"error": {"code": 4010, "message": "agent does not support steer"}},
                        {"result": {"status": "rejected", "text": "first queued"}}):
            with self.subTest(refusal=refusal):
                app, client = make_app(busy=True)
                first = QueuedLine("first queued", "first ⟨chip⟩", chips=(("⟨chip⟩", "queued"),))
                app.queued.extend([first, QueuedLine("second queued")])
                app._on_input(CTRL_ENTER)
                app.plan_mode = True  # a mode switched on since: the line is not wrapped again
                if "error" in refusal:
                    answer(app, client, error=NO_REDIRECT)
                answer(app, client, refusal.get("result"), refusal.get("error"))
                self.assertIs(app.queued[0], first)
                self.assertEqual([line.text for line in app.queued], ["first queued", "second queued"])
                self.assertIn("back at the head of the queue", steers(app)[0])

    def test_the_send_now_key_leaves_a_shell_line_or_a_command_s_prompt_queued_and_shows_no_row(self) -> None:
        for head in (QueuedLine("ls", "!ls", shell=True), QueuedLine("skill prompt", typed="/myskill go")):
            with self.subTest(head=head):
                app, client = make_app(busy=True)
                app.queued.extend([head, QueuedLine("later")])
                self.assertIsNone(send_now_row(app))
                app._on_input(CTRL_ENTER)
                self.assertEqual((client.calls, len(app.queued)), ([], 2))

    def test_a_plan_mode_prompt_keeps_its_place_and_shows_no_row(self) -> None:
        # A plan request must not land in a turn that can edit: it waits, as a `!` line and a skill's prompt do.
        app, client = make_app(busy=True)
        app.queued.extend([QueuedLine(PLAN_PROMPT, typed="fix the flaky test"), QueuedLine("later")])
        self.assertIsNone(send_now_row(app))
        for event in (CTRL_ENTER, STEER_FALLBACK_KEY):
            app._on_input(event)
        self.assertEqual((client.calls, len(app.queued)), ([], 2))

    def test_the_send_now_key_needs_an_empty_composer_and_no_rewind_or_tell_row(self) -> None:
        app, client = make_app(busy=True)
        queue(app, "queued meanwhile")
        type_text(app, "x")
        app._on_input(STEER_FALLBACK_KEY)  # text typed: Ctrl+J adds a line, and nothing leaves the queue
        self.assertEqual((app.composer.text, client.calls, len(app.queued)), ("x\n", [], 1))
        for picked in ("rewind", "tell_draft"):
            with self.subTest(picked=picked):
                app, client = make_app(busy=True)
                queue(app, "queued meanwhile")
                # A picked rewind, or an open tell row, takes what is sent.
                if picked == "rewind":
                    app.rewind = mock.sentinel.picked
                else:
                    app.tell_draft = mock.sentinel.picked
                app._on_input(STEER_FALLBACK_KEY)
                self.assertEqual((client.calls, len(app.queued)), ([], 1))

    def sent_now_then_stopped(self, *events: str, before_stop=None) -> tuple[App, list[str]]:
        """Queue two prompts, send the first now and have Hermes take it, then `events`, then stop the turn: the
        composer's text afterwards and the warnings said."""
        app, client = make_app(busy=True)
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, error=NO_REDIRECT)  # held as a steer: the agent takes no redirect
        answer(app, client, {"status": "queued", "text": "first queued"})
        for kind in events:
            app._on_event(Event(kind, SID, {"tool_id": "t1", "name": "terminal", "text": "x"}))
        if before_stop is not None:
            before_stop(app)
        app.interrupting = True
        app._on_event(Event("message.complete", app.sid, {"text": "stopped"}))  # the turn of the session live now
        return app, notices(app, NOTICE_WARN)

    def test_a_sent_now_steer_the_turn_had_not_read_comes_back_when_the_turn_is_stopped(self) -> None:
        said = app_module.SENT_NOW_DROPPED_NOTICE.format(count=1, s="")
        # No tool finished after Hermes took it, a model delta included: that request was under way before the steer.
        for events in ((), ("message.delta",), ("tool.start", "reasoning.delta")):
            with self.subTest(events=events):
                app, warned = self.sent_now_then_stopped(*events)
                self.assertEqual(app.composer.text, "first queued\nsecond queued")  # queued again, ahead of the rest
                self.assertIn(said, warned)

    def test_a_sent_now_steer_counts_as_read_at_the_first_tool_that_finishes(self) -> None:
        # Hermes joins it to the batch's results when the batch is finalized, an interrupted batch included.
        app, warned = self.sent_now_then_stopped("tool.complete")
        self.assertEqual(app.composer.text, "second queued")
        self.assertNotIn(app_module.SENT_NOW_DROPPED_NOTICE.format(count=1, s=""), warned)

    def test_send_now_goes_as_a_redirect_so_it_lands_in_the_running_turn(self) -> None:
        # Owner, 2026-11-06: a Ctrl+Enter steer arrived after the turn. `session.steer` only holds the text for the
        # end of a tool batch or the next model call; while the model writes its final answer neither comes, and
        # Hermes sent it as the next prompt. `session.redirect` cuts that model request and retries it with the text.
        for typed, queued in (("use the other file", ()), ("", ("first queued", "second queued"))):
            with self.subTest(typed=typed):
                app, client = make_app(busy=True)
                queue(app, *queued)
                type_text(app, typed)
                app._on_input(CTRL_ENTER)
                self.assertEqual(client.calls, [("session.redirect", {"session_id": SID, "text": typed or queued[0]})])

    def test_a_redirected_send_now_is_taken_at_once_and_a_stop_does_not_give_it_back(self) -> None:
        # `redirected`: Hermes appended it as a user message to the turn, or holds it for the tool batch running,
        # whose results carry it even when the batch is stopped. Nothing is left for the TUI to queue or send again.
        for typed in ("use the other file", ""):
            with self.subTest(typed=typed):
                app, client = make_app(busy=True)
                queue(app, "first queued", "second queued")
                if typed:
                    type_text(app, typed)
                app._on_input(CTRL_ENTER)
                text = typed or "first queued"
                answer(app, client, {"status": "redirected", "text": text})
                self.assertEqual(steers(app), [f"┃ ❯ {text}"])  # read as any prompt sent, without a tool finishing
                self.assertEqual((app.unread_steers, app.sent_now), ([], []))
                app.interrupting = True
                app._on_event(Event("message.complete", SID, {"text": "stopped"}))
                left = ["first queued", "second queued"][0 if typed else 1:]
                self.assertEqual(app.composer.text, "\n".join(left))  # the line sent now is not among them
                self.assertNotIn(app_module.SENT_NOW_DROPPED_NOTICE.format(count=1, s=""), notices(app, NOTICE_WARN))
                self.assertEqual(client.named("prompt.submit"), [])

    def test_a_send_now_hermes_queued_as_its_next_prompt_is_never_sent_again(self) -> None:
        # A redirect while the turn is still being built, or while Hermes compresses the context, is `queued` as
        # Hermes' own next prompt: the turn ending on its own sends it, so the TUI sends nothing for it, and the
        # rest of the queue waits for that turn: sent at this turn's end, a queued line could start ahead of it.
        app, client = make_app(busy=True)
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "queued", "text": "first queued"})
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertEqual([line.text for line in app.queued], ["second queued"])
        app._on_event(Event("message.start", SID, {}))  # Hermes runs the redirect it queued
        app._on_event(Event("message.complete", SID, {"text": "redirected answer"}))
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "second queued", "queued": True}])
        self.assertEqual(client.named("session.redirect"), [{"session_id": SID, "text": "first queued"}])

    def test_a_failed_turn_end_sends_the_queue_on_even_with_a_redirect_hermes_queued(self) -> None:
        # Hermes answers `queued` mostly while the turn is still being built; a build that fails ends the turn with an
        # error `message.complete` (agent_init_failed) or a bare `error`, and Hermes drains nothing after either.
        ends = {
            "error complete": Event("message.complete", SID, {"status": "error", "text": "", "error": "init failed"}),
            "bare error": Event("error", SID, {"message": "Session no longer running before the agent was ready"}),
        }
        for name, end in ends.items():
            with self.subTest(end=name):
                app, client = make_app(busy=True)
                queue(app, "first queued", "second queued")
                app._on_input(CTRL_ENTER)
                answer(app, client, {"status": "queued", "text": "first queued"})
                app._on_event(end)
                self.assertEqual(client.named("prompt.submit"),
                                 [{"session_id": SID, "text": "second queued", "queued": True}])
                self.assertIsNone(app.hermes_next_due)

    def test_a_held_queue_goes_on_when_hermes_queued_turn_never_starts(self) -> None:
        # A drain Hermes cancels says nothing: after HERMES_NEXT_TURN_SECONDS without a `message.start` the queue goes.
        now = [100.0]
        app, client = make_app(busy=True, clock=lambda: now[0])
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "queued", "text": "first queued"})
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertEqual(app.hermes_next_due, 100.0 + app_module.HERMES_NEXT_TURN_SECONDS)
        now[0] += app_module.HERMES_NEXT_TURN_SECONDS - 0.5
        app._drain_when_hermes_next_missed()
        self.assertEqual(client.named("prompt.submit"), [])
        now[0] += 1.0
        app._drain_when_hermes_next_missed()
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "second queued", "queued": True}])
        self.assertIsNone(app.hermes_next_due)
        # Started in time, Hermes' turn clears the wait: nothing goes until that turn ends.
        now[0] = 200.0
        app, client = make_app(busy=True, clock=lambda: now[0])
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "queued", "text": "first queued"})
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        app._on_event(Event("message.start", SID, {}))
        now[0] += 60.0
        app._drain_when_hermes_next_missed()
        self.assertEqual(client.named("prompt.submit"), [])

    def redirect_hermes_queued(self) -> tuple[App, RecordingClient, list[float]]:
        """A turn ended leaving the queue to the redirect Hermes queued: the App, its client, and its clock."""
        now = [100.0]
        app, client = make_app(busy=True, clock=lambda: now[0])
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "queued", "text": "first queued"})
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertEqual(app.hermes_next_due, 100.0 + app_module.HERMES_NEXT_TURN_SECONDS)
        return app, client, now

    def test_the_read_loop_itself_sends_the_held_queue_on_when_the_wait_runs_out(self) -> None:
        app, client, now = self.redirect_hermes_queued()
        now[0] = app.hermes_next_due - 1.5

        def read(timeout: float, wake: int | None = None) -> bytes:
            now[0] += 1.0
            return b""

        with mock.patch.object(app.terminal, "read", read):
            app._step()
            self.assertEqual(client.named("prompt.submit"), [])  # half a second short
            app._step()
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "second queued", "queued": True}])
        self.assertIsNone(app.hermes_next_due)

    def test_the_read_loop_wakes_for_the_end_of_the_wait_not_at_its_idle_second(self) -> None:
        app, _client, now = self.redirect_hermes_queued()
        now[0] = app.hermes_next_due - 0.25
        self.assertAlmostEqual(app._read_timeout(), 0.25)

    def steer_left_unread(self, how: str, *lines: str) -> tuple[App, RecordingClient, list[float]]:
        """A turn running, `lines` queued behind, and a steer Hermes took that the turn has not read: one the person
        typed, or the queue's head sent now by an agent that takes no redirect."""
        now = [100.0]
        app, client = make_app(busy=True, clock=lambda: now[0])
        app._on_event(Event("message.start", SID, {}))
        if how == "typed":
            queue(app, *lines)
            type_text(app, "/steer use the other file")
            app._on_input(Key(ENTER))
            answer(app, client, {"status": "queued", "text": "use the other file"})
        else:
            queue(app, "first queued", *lines)
            app._on_input(CTRL_ENTER)
            answer(app, client, error=NO_REDIRECT)
            answer(app, client, {"status": "queued", "text": "first queued"})
        self.assertEqual(len(app.unread_steers), 1)
        return app, client, now

    def test_a_steer_left_unread_is_hermes_next_prompt_so_the_queue_waits_for_that_turn(self) -> None:
        # Hermes hands a steer no tool batch read back from the turn (`pending_steer`) and queues it as its next
        # prompt as the turn ends: a queued line sent then could start ahead of it, or merge with it.
        for how in ("typed", "sent now"):
            with self.subTest(how=how):
                app, client, _now = self.steer_left_unread(how, "later line")
                app._on_event(Event("message.complete", SID, {"text": "done"}))
                self.assertEqual(client.named("prompt.submit"), [])
                self.assertEqual([line.text for line in app.queued], ["later line"])
                self.assertEqual(app.hermes_next_due, 100.0 + app_module.HERMES_NEXT_TURN_SECONDS)
                self.assertEqual(app.unread_steers, [])  # the row still settles at the turn's end
                app._on_event(Event("message.start", SID, {}))  # Hermes runs the steer
                self.assertIsNone(app.hermes_next_due)
                app._on_event(Event("message.complete", SID, {"text": "steered answer"}))
                self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "later line", "queued": True}])

    def test_a_stopped_end_with_a_steer_unread_sends_the_queue_on_at_once(self) -> None:
        # Only an end nobody stopped holds the queue. `/stop` asks without setting `interrupting`, and an `interrupted`
        # status with no stop asked is Hermes' or another client's.
        for name, stop, payload in (("/stop, interrupted", True, {"text": "stopped", "status": "interrupted"}),
                                    ("/stop, complete", True, {"text": "done", "status": "complete"}),
                                    ("not asked, interrupted", False, {"text": "x", "status": "interrupted"})):
            with self.subTest(end=name):
                app, client, _now = self.steer_left_unread("typed", "later line")
                if stop:
                    type_text(app, "/stop")
                    app._on_input(Key(ENTER))
                    self.assertEqual((app.stop_asked, app.interrupting), (True, False))
                app._on_event(Event("message.complete", SID, payload))
                self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "later line", "queued": True}])
                self.assertIsNone(app.hermes_next_due)

    def test_a_line_sent_during_the_wait_stays_behind_the_older_queued_lines(self) -> None:
        def sent(client: RecordingClient) -> list[str]:
            return [params["text"] for params in client.named("prompt.submit")]

        for how in ("the turn Hermes runs next", "the wait running out"):
            with self.subTest(goes_after=how):
                app, client, now = self.steer_left_unread("typed", "older queued line")
                app._on_event(Event("message.complete", SID, {"text": "done"}))
                type_text(app, "new line")
                app._on_input(Key(ENTER))
                self.assertEqual(sent(client), [])
                self.assertEqual([line.text for line in app.queued], ["older queued line", "new line"])
                if how == "the wait running out":
                    now[0] += app_module.HERMES_NEXT_TURN_SECONDS
                    app._drain_when_hermes_next_missed()
                else:
                    app._on_event(Event("message.start", SID, {}))
                    app._on_event(Event("message.complete", SID, {"text": "steered answer"}))
                self.assertEqual(sent(client), ["older queued line"])
                app._on_event(Event("message.start", SID, {}))
                app._on_event(Event("message.complete", SID, {"text": "older answer"}))
                self.assertEqual(sent(client), ["older queued line", "new line"])
                self.assertEqual(list(app.queued), [])

    def test_a_line_sent_during_the_wait_with_nothing_queued_goes_when_the_wait_runs_out(self) -> None:
        app, client, now = self.steer_left_unread("typed")
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        type_text(app, "new line")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit"), [])
        now[0] += app_module.HERMES_NEXT_TURN_SECONDS
        app._drain_when_hermes_next_missed()
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "new line", "queued": True}])

    def test_a_line_sent_during_the_wait_is_not_stranded_behind_a_held_queue(self) -> None:
        # A held queue waits for the person's next prompt to start a turn, so that prompt cannot join it: the backstop
        # would not send it, and nothing else would.
        app, client, _now = self.steer_left_unread("typed", "held line")
        app.queue_held = True
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertIsNotNone(app.hermes_next_due)
        type_text(app, "new line")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "new line"}])
        self.assertEqual([line.text for line in app.queued], ["held line"])
        self.assertFalse(app.queue_held)

    def test_a_shell_line_sent_during_the_wait_stays_behind_the_older_queued_lines(self) -> None:
        app, client, now = self.steer_left_unread("typed", "older queued line")
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        type_text(app, "!make clean")
        app._on_input(Key(ENTER))
        self.assertEqual((client.named("shell.exec"), client.named("prompt.submit")), ([], []))
        self.assertEqual([line.text for line in app.queued], ["older queued line", "!make clean"])
        now[0] += app_module.HERMES_NEXT_TURN_SECONDS
        app._drain_when_hermes_next_missed()
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "older queued line", "queued": True}])
        self.assertEqual(client.named("shell.exec"), [])
        app._on_event(Event("message.start", SID, {}))
        app._on_event(Event("message.complete", SID, {"text": "older answer"}))
        self.assertEqual([params["command"] for params in client.named("shell.exec")], ["make clean"])

    def test_a_shell_line_sent_during_the_wait_runs_at_once_with_nothing_ahead_of_it_to_keep(self) -> None:
        for held in (False, True):
            with self.subTest(queue_held=held):
                app, client, _now = self.steer_left_unread("typed", *(("held line",) if held else ()))
                app.queue_held = held
                app._on_event(Event("message.complete", SID, {"text": "done"}))
                self.assertIsNotNone(app.hermes_next_due)
                type_text(app, "!make clean")
                app._on_input(Key(ENTER))
                self.assertEqual([params["command"] for params in client.named("shell.exec")], ["make clean"])

    def test_a_steer_the_last_model_call_read_starts_no_turn_so_the_queue_waits_out_the_backstop(self) -> None:
        # Hermes drains a steer into the request it is about to make, which no `tool.complete` says: the TUI cannot
        # tell this end from one with a next prompt coming. Nothing starts, and the queue goes when the wait is over.
        app, client, now = self.steer_left_unread("typed", "later line")
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertEqual(client.named("prompt.submit"), [])
        now[0] += app_module.HERMES_NEXT_TURN_SECONDS
        app._drain_when_hermes_next_missed()
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "later line", "queued": True}])

    def test_no_steer_left_unread_sends_the_queue_on_at_once(self) -> None:
        app, client = make_app(busy=True)
        app._on_event(Event("message.start", SID, {}))
        queue(app, "later line")
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "later line", "queued": True}])
        self.assertIsNone(app.hermes_next_due)

    def test_a_steer_a_tool_batch_read_sends_the_queue_on_at_once(self) -> None:
        for how in ("typed", "sent now"):
            with self.subTest(how=how):
                app, client, _now = self.steer_left_unread(how, "later line")
                app._on_event(Event("tool.complete", SID, {"tool_id": "t1", "name": "terminal", "result": {"output": ""}}))
                app._on_event(Event("message.complete", SID, {"text": "done"}))
                self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "later line", "queued": True}])
                self.assertIsNone(app.hermes_next_due)

    def test_a_stopped_turn_with_a_steer_unread_gives_it_back_and_holds_no_wait(self) -> None:
        for how, draft, said in (("typed", "later line", False), ("sent now", "first queued\nlater line", True)):
            with self.subTest(how=how):
                app, client, _now = self.steer_left_unread(how, "later line")
                app.interrupting = True
                app._on_event(Event("message.complete", SID, {"text": "stopped"}))
                self.assertEqual(app.composer.text, draft)
                self.assertEqual(app_module.SENT_NOW_DROPPED_NOTICE.format(count=1, s="") in notices(app, NOTICE_WARN), said)
                self.assertEqual(client.named("prompt.submit"), [])
                self.assertIsNone(app.hermes_next_due)

    def test_a_failed_turn_with_a_steer_unread_sends_the_queue_on_and_the_next_end_does_not_wait(self) -> None:
        ends = {
            "error complete": Event("message.complete", SID, {"status": "error", "text": "", "error": "boom"}),
            "bare error": Event("error", SID, {"message": "Session no longer running before the agent was ready"}),
        }
        for name, end in ends.items():
            with self.subTest(end=name):
                app, client, _now = self.steer_left_unread("typed", "second line", "third line")
                app._on_event(end)
                self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "second line", "queued": True}])
                self.assertIsNone(app.hermes_next_due)
                app._on_event(Event("message.start", SID, {}))
                app._on_event(Event("message.complete", SID, {"text": "done"}))
                self.assertEqual(client.named("prompt.submit")[-1], {"session_id": SID, "text": "third line", "queued": True})

    def test_a_queued_answer_after_its_turn_ended_does_not_hold_the_next_turns_queue(self) -> None:
        # `message.complete` came before the redirect's answer: the queue went on, and the late `queued` belongs to the
        # turn that ended, not to the one the TUI started since.
        app, client = make_app(busy=True)
        queue(app, "first queued", "second queued", "third queued")
        app._on_input(CTRL_ENTER)
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "second queued", "queued": True}])
        app._on_response(Response(call_id(client, "session.redirect"), {"status": "queued", "text": "first queued"}, None))
        self.assertEqual(app.hermes_queued, [])
        self.assertIn("┃ ❯ first queued", steers(app))
        app._on_event(Event("message.start", SID, {}))
        app._on_event(Event("message.complete", SID, {"text": "second done"}))
        self.assertEqual(client.named("prompt.submit")[-1], {"session_id": SID, "text": "third queued", "queued": True})

    def test_a_turn_end_without_a_redirect_hermes_queued_still_sends_the_next_queued_line(self) -> None:
        # The negative case: a redirect Hermes took into the turn (`redirected`) leaves Hermes nothing to run next.
        app, client = make_app(busy=True)
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "redirected", "text": "first queued"})
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "second queued", "queued": True}])

    def test_an_agent_without_redirect_gets_the_send_now_as_a_steer(self) -> None:
        # 4010 on `session.redirect`: the agent has no active-turn redirect, and may still take a steer.
        app, client = make_app(busy=True)
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, error=NO_REDIRECT)
        self.assertEqual(client.calls[1:], [("session.steer", {"session_id": SID, "text": "first queued"})])
        self.assertEqual(steers(app), [])  # one row, still waiting on the steer's answer
        answer(app, client, {"status": "queued", "text": "first queued"})
        self.assertEqual(steers(app), ["┃ ❯ first queued"])
        self.assertEqual([sent.line.text for sent in app.sent_now], ["first queued"])  # held until a tool finishes
        self.assertEqual([line.text for line in app.queued], ["second queued"])

    def test_a_redirect_refused_otherwise_is_not_sent_again_as_a_steer(self) -> None:
        # An error other than 4010: the line goes back to the head of the queue, as a refused steer's did.
        app, client = make_app(busy=True)
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, error={"code": 5000, "message": "redirect failed: boom"})
        self.assertEqual(client.named("session.steer"), [])
        self.assertEqual([line.text for line in app.queued], ["first queued", "second queued"])
        self.assertIn("back at the head of the queue", steers(app)[0])

    def test_a_redirect_rejected_mid_turn_goes_again_as_a_steer(self) -> None:
        # Between a tool batch and the next model call no request is under way to cut, so Hermes rejects the
        # redirect while the turn runs; a steer is read before that next call. Same row, same turn.
        for status, held in (("queued", ["first queued"]), ("rejected", [])):
            with self.subTest(status=status):
                app, client = make_app(busy=True)
                queue(app, "first queued", "second queued")
                app._on_input(CTRL_ENTER)
                app._on_response(Response(call_id(client, "session.redirect"), {"status": "rejected", "text": "first queued"}, None))
                self.assertEqual(client.calls[1:], [("session.steer", {"session_id": SID, "text": "first queued"})])
                self.assertEqual(steers(app), [])  # one row, still waiting on the steer's answer
                app._on_response(Response(call_id(client, "session.steer"), {"status": status, "text": "first queued"}, None))
                self.assertEqual([sent.line.text for sent in app.sent_now], held)
                self.assertEqual(len(app.queued), 2 - len(held))
        app, client = make_app(busy=True)  # idle by the answer: the turn it was meant for ended, nothing to steer
        type_text(app, "too late")
        app._on_input(CTRL_ENTER)
        app.turn_pending = False
        answer(app, client, {"status": "rejected", "text": "too late"})
        self.assertEqual(client.calls[1:], [("prompt.submit", {"session_id": SID, "text": "too late"})])

    def test_a_redirect_hermes_queued_comes_back_on_a_stop_even_after_a_tool_finished(self) -> None:
        # Hermes' own next prompt is read only after the turn, and a stop clears it: no tool finishing settles it.
        app, client = make_app(busy=True)
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "queued", "text": "first queued"})
        app._on_event(Event("tool.complete", SID, {"tool_id": "t1", "name": "terminal", "result": {"output": ""}}))
        self.assertEqual(len(app.hermes_queued), 1)
        app.interrupting = True
        app._on_event(Event("message.complete", SID, {"text": "stopped"}))
        self.assertEqual(app.composer.text, "first queued\nsecond queued")  # back at the head, ahead of the rest
        self.assertIn(app_module.SENT_NOW_DROPPED_NOTICE.format(count=1, s=""), notices(app, NOTICE_WARN))
        self.assertEqual(app.hermes_queued, [])

    def test_a_redirect_cuts_the_streaming_reply_and_the_retry_streams_under_the_steer(self) -> None:
        # Hermes sends no boundary between the cut request and its retry: sealed when the redirect is answered, the
        # cut reply, the steer row and the retried reply read in that order instead of one glued reply.
        app, client = make_app(busy=True)
        app._on_event(Event("message.start", SID, {}))
        app._on_event(Event("message.delta", SID, {"text": "partial"}))
        type_text(app, "use the other file")
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "redirected", "text": "use the other file"})
        app._on_event(Event("message.delta", SID, {"text": "retried"}))
        app._on_event(Event("message.complete", SID, {"text": "retried"}))
        shown = [(type(block).__name__, getattr(block, "text", "")) for block in app.transcript.blocks
                 if isinstance(block, (AssistantBlock, SteerBlock))]
        self.assertEqual(shown, [("AssistantBlock", "partial"), ("SteerBlock", "use the other file"),
                                 ("AssistantBlock", "retried")])

    def test_a_redirect_seals_the_reasoning_streaming_and_the_retry_reasons_in_a_block_of_its_own(self) -> None:
        # As a step's end seals it: the cut reasoning stops counting, and the retry's reasoning does not join it.
        app, client = make_app(busy=True)
        now = [10.0]
        app.transcript._clock = lambda: now[0]
        app._on_event(Event("message.start", SID, {}))
        app._on_event(Event("reasoning.delta", SID, {"text": "thinking about it"}))
        type_text(app, "use the other file")
        app._on_input(CTRL_ENTER)
        now[0] = 14.0
        answer(app, client, {"status": "redirected", "text": "use the other file"})
        (cut,) = [block for block in app.transcript.blocks if isinstance(block, ThinkingBlock)]
        self.assertEqual((cut.done, cut.ended_at), (True, 14.0))
        app._on_event(Event("reasoning.delta", SID, {"text": "the other file"}))
        shown = [(type(block).__name__, getattr(block, "text", "")) for block in app.transcript.blocks
                 if isinstance(block, (ThinkingBlock, SteerBlock))]
        self.assertEqual(shown, [("ThinkingBlock", "thinking about it"), ("SteerBlock", "use the other file"),
                                 ("ThinkingBlock", "the other file")])

    def typed_steer(self, *events: str) -> tuple[App, SteerBlock]:
        """A turn running, a steer typed and taken by Hermes, then `events`: the App and the steer's block."""
        app, client = make_app(busy=True)
        app._on_event(Event("message.start", SID, {}))
        type_text(app, "/steer use the other file")  # Hermes' steer, held until a tool carries it
        app._on_input(Key(ENTER))
        answer(app, client, {"status": "queued", "text": "use the other file"})
        for kind in events:
            app._on_event(Event(kind, SID, {"tool_id": "t1", "name": "terminal", "text": "x"}))
        (block,) = [block for block in [*app.transcript.blocks, *app.transcript._held] if isinstance(block, SteerBlock)]
        return app, block

    def test_a_taken_steer_waits_dim_above_the_working_row_until_a_tool_carries_it_then_reads_as_a_prompt(self) -> None:
        # Owner, 2026-10-30: a steer must be easy to see, and read naturally, as Claude Code shows one.
        app, block = self.typed_steer("tool.start")
        self.assertIn(block, app.transcript._held)  # under the live blocks, not written into the transcript yet
        self.assertEqual(lines_text(app.transcript.live_lines(80, DEFAULT_THEME))[-1],
                         "┃ ❯ use the other file")
        def words(block: SteerBlock) -> Style:
            (style,) = {span.style for span in block_rows(block, 100, DEFAULT_THEME)[0] if "other" in span.text}
            return style

        self.assertEqual(words(block), DEFAULT_THEME.dim)  # a prompt not taken in yet: dim, as Claude Code shows one
        app._on_event(Event("tool.complete", SID, {"tool_id": "t1", "name": "terminal", "result": {"output": ""}}))
        self.assertEqual(steers(app), ["┃ ❯ use the other file"])
        self.assertEqual(words(block), DEFAULT_THEME.muted)  # then as any prompt you sent
        self.assertEqual(block_rows(block, 100, DEFAULT_THEME), block_rows(UserBlock("use the other file"), 100, DEFAULT_THEME))
        self.assertEqual(app.unread_steers, [])

    def test_a_steer_no_tool_carried_is_written_above_the_turn_s_summary(self) -> None:
        app, block = self.typed_steer("message.delta")  # streams "x"
        app._on_event(Event("message.complete", SID, {"text": "x", "status": "complete"}))
        self.assertEqual(steers(app), ["┃ ❯ use the other file"])
        kinds = [type(item).__name__ for item in app.transcript.blocks]
        self.assertEqual(kinds[-3:], ["AssistantBlock", "SteerBlock", "TurnSummaryBlock"])
        self.assertEqual(app.transcript._held, [])

    def test_a_steer_answered_after_its_turn_ended_never_waits_on_an_idle_screen(self) -> None:
        app, client = make_app(busy=True)
        type_text(app, "use the other file")
        app._on_input(CTRL_ENTER)
        app._on_event(Event("message.complete", SID, {"text": "done", "status": "complete"}))
        answer(app, client, {"status": "queued", "text": "use the other file"})
        self.assertEqual(steers(app), ["┃ ❯ use the other file"])
        self.assertEqual(app.transcript._held, [])

    def test_a_steer_the_turn_was_stopped_before_reading_says_so(self) -> None:
        app, block = self.typed_steer("tool.start")
        app.interrupting = True
        app._on_event(Event("message.complete", SID, {"text": "stopped"}))
        self.assertEqual(steers(app), ["⧗ not read — the turn stopped first · use the other file"])
        self.assertEqual(app.transcript._held, [])

    def test_a_steer_handed_on_or_left_behind_is_never_queued_again(self) -> None:
        def ended_on_its_own(app: App) -> None:  # Hermes passes a held steer on as the next turn, which starts now
            app._on_event(Event("message.complete", SID, {"text": "done"}))
            app.turn_pending = True

        def switched(app: App) -> None:
            app._on_new_session({"session_id": "live-2", "stored_session_id": "stored-2"})
            app.turn_pending = True

        for name, step in (("ended", ended_on_its_own), ("switched", switched)):
            with self.subTest(name):
                app, warned = self.sent_now_then_stopped(before_stop=step)
                self.assertNotIn("first queued", app.composer.text)
                self.assertNotIn(app_module.SENT_NOW_DROPPED_NOTICE.format(count=1, s=""), warned)

    def test_a_send_now_refused_after_its_turn_ended_and_the_next_began_goes_back_to_the_composer(self) -> None:
        app, client = make_app(busy=True)
        queue(app, "first queued", "second queued")
        app._on_input(CTRL_ENTER)
        steer = len(client.calls)
        app._on_event(Event("message.complete", SID, {"text": "done"}))  # the turn ends; "second queued" starts
        app._on_response(Response(steer, {"status": "rejected", "text": "first queued"}, None))
        self.assertTrue(app._busy())
        self.assertEqual(app.composer.text, "first queued")  # not queued behind a prompt sent after it
        self.assertEqual(list(app.queued), [])
        self.assertIn(app_module.SENT_NOW_LATE_NOTICE, notices(app, NOTICE_WARN))
        self.assertIn("back in the composer", steers(app)[0])

    def test_a_late_refusal_while_the_next_prompt_waits_on_the_default_check_drops_nothing(self) -> None:
        # review-2372 HIGH: with a default route read, the drained prompt waits in `starting` for `config.get mtime`,
        # `_busy()` is False then, and a refusal answered in that window must not take its place.
        app, client = make_app(busy=True)
        app.default_route = ("some/model", "provider")
        queue(app, "A first", "B second")
        app._on_input(CTRL_ENTER)
        steer = len(client.calls)
        app._on_event(Event("message.complete", SID, {"text": "done"}))  # the turn ends; B waits on the check
        self.assertEqual(client.calls[-1], ("config.get", {"key": "mtime"}))
        self.assertIsNotNone(app.starting)
        app._on_response(Response(steer, {"status": "rejected", "text": "A first"}, None))
        self.assertEqual(app.composer.text, "A first")  # back to the person, never ahead of B
        self.assertEqual(list(app.queued), [])
        self.assertIn(app_module.SENT_NOW_LATE_NOTICE, notices(app, NOTICE_WARN))
        app._on_response(Response(len(client.calls), {"mtime": app.config_mtime}, None))
        self.assertEqual(client.calls[-1], ("prompt.submit", {"session_id": SID, "text": "B second", "queued": True}))

    def test_a_prompt_held_for_the_default_check_is_never_replaced(self) -> None:
        app, client = make_app()
        app.default_route = ("some/model", "provider")
        sent: list[str] = []
        app._start_turn("B second", lambda: sent.append("B"))
        held = app.starting
        later = QueuedLine("C third")
        app._start_turn("C third", lambda: sent.append("C"), later)
        app._start_turn("D typed", lambda: sent.append("D"))
        self.assertIs(app.starting, held)
        self.assertIs(app.queued[0], later)  # a queue's line goes back to its head
        self.assertEqual(app.composer.text, "D typed")  # one with no line goes back to the draft
        queue(app, "E fifth")
        app._drain_queue()  # the queue waits behind the held prompt
        self.assertIs(app.starting, held)
        self.assertEqual([line.text for line in app.queued], ["C third", "E fifth"])
        self.assertEqual(sent, [])

    def test_no_send_now_row_between_turns_or_while_the_queue_is_held(self) -> None:
        app, _client = make_app()
        queue(app, "later")
        self.assertIsNone(send_now_row(app))
        self.assertIn("  ⎿  Queued · ↑ to edit", [row.rstrip() for row in drawn(app)])  # between turns: Up only
        app.turn_pending = True
        self.assertEqual(send_now_row(app), "  ⎿  Queued · ctrl+j to send now · ↑ to edit")
        app.queue_held = True  # a stopped turn held it: the row says why it waits, not the send-now key
        self.assertIsNone(send_now_row(app))
        self.assertIn("  ⎿  Held · ↑ to edit", [row.rstrip() for row in drawn(app)])
        app.turn_pending = False
        self.assertIsNone(send_now_row(app))
        self.assertIn("  ⎿  Held · ↑ to edit", [row.rstrip() for row in drawn(app)])

    def test_ctrl_j_with_text_adds_a_line_during_a_turn_and_ctrl_enter_steers_it(self) -> None:
        for data in (b"\n", b"\x1b[106;5u", b"\x1b[27;5;106~"):  # a line feed, or Ctrl+J as either report sends it
            with self.subTest(data=data):
                app, client = make_app(busy=True)
                queue(app, "queued meanwhile")
                type_text(app, "use the other file")
                app._take_input(data)
                self.assertEqual((app.composer.text, client.calls), ("use the other file\n", []))  # a line, as idle
        app, client = make_app(busy=True)
        queue(app, "queued meanwhile")
        type_text(app, "use the other file")
        app._take_input(CTRL_ENTER_BYTES)  # Ctrl+Enter with text steers the text; the queue stays as it was
        self.assertEqual(client.calls, [("session.redirect", {"session_id": SID, "text": "use the other file"})])
        self.assertEqual([line.text for line in app.queued], ["queued meanwhile"])
        app, client = make_app()
        type_text(app, "first")
        app._take_input(b"\n")
        self.assertEqual((app.composer.text, client.calls), ("first\n", []))

    def test_ctrl_j_steers_nothing_while_a_question_or_a_picked_agent_steer_takes_what_is_sent(self) -> None:
        now = [100.0]
        app, client = make_app(busy=True, clock=lambda: now[0])
        app._on_server_request(ServerRequest("srq-1", "vault.code", {}))
        now[0] += SLOT_ARM_SECONDS
        type_text(app, "12")
        app._on_input(STEER_FALLBACK_KEY)
        self.assertEqual((client.answers, client.calls), ([], []))

        app, client = make_app(busy=True)
        app.agent_steer = "sub-1"  # `s` in the agent list picked a subagent: Enter sends the line to it
        type_text(app, "first")
        app._on_input(STEER_FALLBACK_KEY)
        self.assertEqual((app.composer.text, client.calls), ("first\n", []))  # a line, as between turns

    def test_only_ctrl_enter_and_the_steer_command_can_steer(self) -> None:
        # Steer text is what the person typed and sent, so the main turn's steer has one sender with three callers:
        # `_steer` sends it, and only a refused redirect sends it again as `session.steer`.
        tree = ast.parse(Path(app_module.__file__).read_text(encoding="utf-8"))
        callers: set[str] = set()
        senders: set[str] = set()
        methods: set[str] = set()
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if isinstance(node, ast.Constant) and node.value in ("session.steer", "session.redirect"):
                    methods.add(function.name)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_steer":
                    callers.add(function.name)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_send_steer":
                    senders.add(function.name)
        # `/steer` names Hermes' steer; a redirect refused (4010) or rejected mid-turn goes again as one.
        self.assertEqual(methods, {"_steer", "_steer_command", "_on_steered", "_on_steer_refused"})
        self.assertEqual(senders, {"_steer", "_on_steered", "_on_steer_refused"})
        self.assertEqual(callers, {"_steer_or_submit", "_steer_command", "_send_queued_now"})


class BusyQueueTests(unittest.TestCase):
    """While a turn runs, Enter steers it with typed text (as Claude Code does) and queues what a steer cannot carry,
    slash commands too, whatever Hermes' busy mode says; only the commands `slash.RUNS_DURING_TURN` names run at
    once, and only Esc or /stop interrupts."""

    TURN_METHODS = ("session.interrupt", "session.redirect", "session.steer", "prompt.submit")

    def settings(self, mode: str | None) -> tuple[App, RecordingClient]:
        """A busy app whose `config.get` answered with `mode` as `display.busy_input_mode` (None: no key)."""
        app, client = make_app(busy=True)
        display = {} if mode is None else {"busy_input_mode": mode}
        app._take_settings({"config": {"display": display}})
        return app, client

    def turn_calls(self, client: RecordingClient) -> list[tuple[str, dict]]:
        return [(method, params) for method, params in client.calls if method in self.TURN_METHODS]

    def end_turn(self, app: App) -> None:
        app._on_event(Event("message.complete", SID, {"text": "done"}))

    def test_enter_during_a_turn_queues_whatever_the_busy_mode_and_never_touches_the_turn(self) -> None:
        # Before Hermes starts the turn (no `message.start` yet) there is no turn to steer: Enter queues.
        for mode in ("queue", "steer", "interrupt", None):
            with self.subTest(busy_input_mode=mode):
                app, client = self.settings(mode)
                type_text(app, "and the docs")
                app._on_input(Key(ENTER))
                self.assertEqual(self.turn_calls(client), [])  # no interrupt, redirect, steer or submit
                self.assertFalse(app.stop_asked)
                self.assertEqual([line.text for line in app.queued], ["and the docs"])
                self.assertEqual(send_now_row(app), "  ⎿  Queued · ctrl+j to send now · ↑ to edit")
                self.end_turn(app)
                self.assertEqual(self.turn_calls(client),
                                 [("prompt.submit", {"session_id": SID, "text": "and the docs", "queued": True})])

    def started(self, mode: str | None = None) -> tuple[App, RecordingClient]:
        """A busy app whose turn Hermes has started (`message.start`), with a tool running."""
        app, client = self.settings(mode)
        app._on_event(Event("message.start", SID, {}))
        app._on_event(Event("tool.start", SID, {"tool_id": "t1", "name": "terminal", "context": "sleep 30"}))
        return app, client

    def test_enter_in_a_started_turn_steers_typed_text_as_claude_code_does(self) -> None:
        # Owner, 2026-11-11: text sent mid-turn reads as a prompt above the working row at once, not a queued row.
        for mode in ("queue", "steer", "interrupt", None):
            with self.subTest(busy_input_mode=mode):
                app, client = self.started(mode)
                type_text(app, "and the docs")
                app._on_input(Key(ENTER))
                self.assertEqual(self.turn_calls(client),
                                 [("session.redirect", {"session_id": SID, "text": "and the docs"})])
                self.assertFalse(app.stop_asked)
                self.assertEqual(app.queued, deque())
                self.assertIsNone(send_now_row(app))  # nothing queued: no `to send now` row
                screen = drawn(app)
                self.assertIn("┃ ❯ and the docs", [line.rstrip() for line in screen])
                self.assertFalse(any(line.startswith("⧗") for line in screen))
                self.assertEqual(app.composer.text, "")

    def test_enter_in_a_started_turn_queues_what_a_steer_cannot_carry(self) -> None:
        # A slash command or `!` line queues for the turn's end; so does a prompt in plan mode, and one sent behind
        # lines already queued, which keeps the order they were sent in.
        cases = (("/compress", False, ()), ("!ls", False, ()), ("plan this", True, ()), ("after it", False, ("first",)))
        for text, plan, ahead in cases:
            with self.subTest(text=text):
                app, client = self.started()
                app.plan_mode = plan
                queue(app, *ahead)
                type_text(app, text)
                app._on_input(Key(ENTER))
                self.assertEqual(client.named("session.redirect"), [])
                self.assertEqual(client.named("session.steer"), [])
                self.assertEqual(len(app.queued), len(ahead) + 1)

    def test_enter_on_an_empty_composer_in_a_started_turn_sends_nothing(self) -> None:
        app, client = self.started()
        app._on_input(Key(ENTER))
        self.assertEqual(self.turn_calls(client), [])
        self.assertEqual(app.queued, deque())

    def test_a_command_typed_during_a_turn_waits_and_runs_in_order_once_it_ends(self) -> None:
        for mode in ("queue", "interrupt"):
            with self.subTest(busy_input_mode=mode):
                app, client = self.settings(mode)
                type_text(app, "/compress")
                app._on_input(Key(ENTER))
                type_text(app, "and then this")
                app._on_input(Key(ENTER))
                self.assertEqual(client.named("slash.exec"), [])
                self.assertEqual([line.shown or line.text for line in app.queued], ["/compress", "and then this"])
                # the oldest is a command: the send-now key stops the turn for it (Claude Code's ctrl+x ctrl+s)
                self.assertEqual(send_now_row(app), "  ⎿  Queued · ctrl+j to send now · ↑ to edit")
                self.end_turn(app)
                self.assertEqual(client.calls[-1], ("slash.exec", {"command": "compress", "session_id": SID}))
                self.assertEqual(client.named("prompt.submit"), [])  # the prompt waits for the compression's answer
                self.assertEqual([line.text for line in app.queued], ["and then this"])
                answer(app, client, {"output": "Compressed 40 messages."})  # no loop step: the answer drains
                self.assertEqual(client.named("prompt.submit"),
                                 [{"session_id": SID, "text": "and then this", "queued": True}])
                self.assertEqual(app.queued, deque())
                answer(app, client, {"status": "streaming"})  # the prompt's own answer sends nothing more
                self.assertEqual(len(client.named("prompt.submit")), 1)
                self.assertEqual(len(client.named("slash.exec")), 1)

    def compress_out_with_b_queued(self) -> tuple[App, RecordingClient]:
        """[/compress, B] queued; the turn ended, so /compress went and is still out."""
        app, client = make_app(busy=True)
        for text in ("/compress", "B"):
            type_text(app, text)
            app._on_input(Key(ENTER))
        self.end_turn(app)
        self.assertEqual(client.calls[-1], ("slash.exec", {"command": "compress", "session_id": SID}))
        return app, client

    def test_a_turn_that_ends_while_a_queued_command_is_out_sends_nothing_past_it(self) -> None:
        app, client = self.compress_out_with_b_queued()
        app._on_event(Event("message.start", SID, {}))  # a turn of Hermes' own, while /compress is out
        self.end_turn(app)
        self.assertEqual(client.named("prompt.submit"), [])
        answer(app, client, {"output": "Compressed."})
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "B", "queued": True}])

    def test_what_is_sent_while_a_queued_command_is_out_goes_behind_the_queue(self) -> None:
        app, client = self.compress_out_with_b_queued()
        type_text(app, "C")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertEqual([line.text for line in app.queued], ["B", "C"])
        answer(app, client, {"output": "Compressed."})
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "B", "queued": True}])
        self.assertEqual([line.text for line in app.queued], ["C"])  # behind B's turn

    def test_up_takes_a_queued_command_back_with_its_paste_chips(self) -> None:
        app, _client = make_app(busy=True)
        type_text(app, "/compress ")
        app._on_input(Paste("focus on the auth module\nand its tests\nand its fixtures\nand nothing else"))
        typed = app.composer.text
        self.assertIn("[Pasted", typed)
        app._on_input(Key(ENTER))
        (line,) = app.queued
        self.assertEqual(line.shown, typed)
        self.assertTrue(line.text.startswith("/compress focus on the auth module"))
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, typed)  # the chip again, not its text
        self.assertEqual(app.composer.expanded(), line.text)

    def test_a_command_with_nothing_out_lets_the_next_line_go_at_once(self) -> None:
        app, client = make_app(busy=True)
        for text in ("/details", "/frobnicate", "next"):
            type_text(app, text)
            app._on_input(Key(ENTER))
        self.assertEqual([line.text for line in app.queued], ["/frobnicate", "next"])  # /details ran at once
        self.end_turn(app)
        self.assertEqual(client.named("slash.exec"), [{"command": "frobnicate", "session_id": SID}])
        self.assertEqual(client.named("prompt.submit"), [])
        answer(app, client, error={"code": 4018, "message": "not mine"})  # falls back to command.dispatch
        self.assertEqual(client.calls[-1], ("command.dispatch", {"name": "frobnicate", "arg": "", "session_id": SID}))
        self.assertEqual(client.named("prompt.submit"), [])  # the fallback is the command's too: still out
        answer(app, client, {"type": "exec", "output": "done"})
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "next", "queued": True}])

    def test_every_command_on_the_allow_list_runs_at_once_during_a_turn(self) -> None:
        self.assertEqual(RUNS_DURING_TURN, frozenset({
            "stop", "steer", "queue", "persistent", "btw", "bg", "help", "keys", "whats-new", "redraw", "history", "todos",
            "details", "logs", "dag", "diff", "bots", "places", "inbox", "signals", "artifacts", "watches", "kanban", "copy", "theme", "wallpaper", "image", "paste",
            "gateway", "quit",
            "yolo", "effort", "timestamps", "usage", "status",
        }))
        # The TUI's aliases and the commands that only say where they run or that they mean nothing here run too.
        for name in (*sorted(RUNS_DURING_TURN), "q", "s", "exit", "whatsnew", "voice", "agents", "mouse", "worktree",
                     "snapshot", "cost", "model"):
            with self.subTest(name=name):
                app, client = make_app(busy=True)
                with patch.object(App, "_route_slash") as ran:
                    # Only the viewers are immediate. A named task must wait for its own turn.
                    type_text(app, f"/{name}" if name in ("dag", "agents") else f"/{name} x")
                    app._on_input(Key(ENTER))
                self.assertEqual(app.queued, deque())
                (call,) = ran.call_args_list
                self.assertEqual(call.args[0].name, name)

    def test_workflow_tasks_wait_behind_a_live_turn_and_retain_their_original_spelling(self) -> None:
        for name, target in (("dag", "dag-ulw"), ("agents", "ulw-work")):
            with self.subTest(name=name):
                app, client = make_app(busy=True)
                line = f"/{name} Fix the parser"
                type_text(app, line)
                app._on_input(Key(ENTER))
                self.assertFalse(client.named("slash.exec"))
                self.assertEqual([item.text for item in app.queued], [line])
                self.end_turn(app)
                self.assertEqual(client.named("slash.exec"), [{"command": f"{target} Fix the parser", "session_id": SID}])

    def test_yolo_effort_and_a_reasoning_level_set_the_session_at_once_during_a_turn_and_when_idle(self) -> None:
        # The typed forms of Ctrl+T's calls go at once; `/yolo` opens local confirmation first, then sends one `config.set`.
        for typed, call in (("/effort high", effort_call("high")),
                            ("/reasoning high", effort_call("high")), ("/Reasoning HIGH", effort_call("high"))):
            for busy in (True, False):
                with self.subTest(typed=typed, busy=busy):
                    app, client = make_app(busy=busy)
                    type_text(app, typed)
                    app._on_input(Key(ENTER))
                    self.assertEqual(app.queued, deque())
                    self.assertEqual(client.calls, [call])
                    self.assertEqual(self.turn_calls(client), [])
        for busy in (True, False):
            with self.subTest(typed="/yolo", busy=busy):
                now = [100.0]
                app, client = make_app(busy=busy, clock=lambda: now[0])
                confirm_yolo(app, arg="", allow=True, clock=now)
                self.assertEqual(app.queued, deque())
                self.assertEqual(client.calls, [YOLO_ON_CALL])
                self.assertEqual(self.turn_calls(client), [])

    def test_reasoning_without_a_level_waits_for_the_turn_as_hermes_own_command(self) -> None:
        for typed in ("/reasoning", "/reasoning hide", "/reasoning show", "/reasoning high --global"):
            with self.subTest(typed=typed):
                app, client = make_app(busy=True)
                type_text(app, typed)
                app._on_input(Key(ENTER))
                self.assertEqual([line.text for line in app.queued], [typed])
                self.assertEqual(client.calls, [])
                self.end_turn(app)
                self.assertEqual(client.named("slash.exec"), [{"command": typed[1:], "session_id": SID}])

    def test_stop_btw_and_bg_reach_hermes_during_the_turn(self) -> None:
        for typed in ("/stop", "/btw what was that file", "/bg write the changelog"):
            with self.subTest(typed=typed):
                app, client = make_app(busy=True)
                type_text(app, typed)
                app._on_input(Key(ENTER))
                self.assertEqual(client.named("slash.exec"), [{"command": typed[1:], "session_id": SID}])
                self.assertEqual(app.queued, deque())
                self.assertEqual(app.stop_asked, typed == "/stop")

    def test_every_other_command_queues_during_a_turn_and_runs_at_once_when_idle(self) -> None:
        # Claude Code queues /context, /help, /config, /compact, /clear, /resume and /export mid-turn (2.1.332).
        typed = ("/compress", "/compact here 4", "/new", "/clear", "/undo", "/retry", "/resume", "/sessions s-2",
                 "/model gpt-5.5 --global", "/model x --once", "/rewind", "/plan fix it", "/reasoning", "/reasoning hide",
                 "/context", "/omh-model", "/reload-skills", "/export", "/frobnicate", "/omh-codebase-uml map it",
                 "/Compress")
        for text in typed:
            with self.subTest(text=text):
                app, client = make_app(busy=True)
                with patch.object(App, "_route_slash") as ran:
                    type_text(app, text)
                    app._on_input(Key(ENTER))
                    self.assertEqual(ran.call_args_list, [])
                    self.assertEqual([(line.text, line.command is not None) for line in app.queued], [(text, True)])
                    self.assertEqual(self.turn_calls(client), [])
                idle, _client = make_app()
                with patch.object(App, "_route_slash") as ran:
                    type_text(idle, text)
                    idle._on_input(Key(ENTER))
                self.assertEqual(idle.queued, deque())
                self.assertEqual(len(ran.call_args_list), 1)

    def test_the_send_now_key_on_a_queued_command_stops_the_turn_and_runs_it_first(self) -> None:
        # Claude Code (2.1.332): a queued /context with ctrl+x ctrl+s stops the turn and the command runs at once.
        for data in (CTRL_ENTER_BYTES, b"\n"):
            with self.subTest(data=data):
                app, client = make_app(busy=True)
                for text in ("/compress", "a prompt"):
                    type_text(app, text)
                    app._on_input(Key(ENTER))
                self.assertEqual(send_now_row(app), "  ⎿  Queued · ctrl+j to send now · ↑ to edit")
                for event in app.decoder.feed(data):
                    app._on_input(event)
                self.assertFalse(app._queue_head_steers())  # never a steer: the command is no text for the turn
                self.assertEqual(self.turn_calls(client), [("session.interrupt", {"session_id": SID})])
                self.assertEqual([line.text for line in app.queued], ["/compress", "a prompt"])  # still its row
                app._on_event(Event("message.complete", SID, {"text": "half", "status": "interrupted"}))
                self.assertEqual(client.calls[-1], ("slash.exec", {"command": "compress", "session_id": SID}))
                self.assertFalse(app.queue_held)  # the queue goes on behind it, nothing handed back
                self.assertEqual(app.composer.text, "")
                self.assertFalse(any("Interrupted" in text for text in notices(app)))  # quiet, as a cut-in is
                answer(app, client, {"output": "Compressed 40 messages."})
                self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "a prompt", "queued": True}])

    def test_a_stop_asked_after_the_send_now_key_holds_the_queue_with_the_command(self) -> None:
        for stop in ("esc", "/stop"):
            with self.subTest(stop=stop):
                app, client = make_app(busy=True)
                for text in ("/compress", "a prompt"):
                    type_text(app, text)
                    app._on_input(Key(ENTER))
                app._on_input(CTRL_ENTER)
                self.assertTrue(app.command_cut_in)
                if stop == "esc":
                    app._interrupt()
                else:
                    app._run_slash(parse_slash("/stop"))
                self.assertFalse(app.command_cut_in)
                app._on_event(Event("message.complete", SID, {"text": "half", "status": "interrupted"}))
                self.assertEqual(client.named("slash.exec")[-1:] if stop == "/stop" else client.named("slash.exec"),
                                 [{"command": "stop", "session_id": SID}] if stop == "/stop" else [])
                self.assertEqual(client.named("prompt.submit"), [])

    def test_a_command_cut_in_runs_ahead_of_an_unread_sent_now_steer(self) -> None:
        app, client = make_app(busy=True)
        for text in ("first", "/compress", "second"):
            type_text(app, text)
            app._on_input(Key(ENTER))
        app._on_input(CTRL_ENTER)
        answer(app, client, {"status": "queued", "text": "first"})
        app._on_input(CTRL_ENTER)
        self.assertTrue(app.command_cut_in)
        self.assertFalse(app._queue_head_sends_now())
        app._on_input(CTRL_ENTER)
        self.assertEqual(client.named("session.interrupt"), [{"session_id": SID}])
        app._on_event(Event("message.complete", SID, {"text": "half", "status": "interrupted"}))
        self.assertEqual(client.calls[-1], ("slash.exec", {"command": "compress", "session_id": SID}))
        self.assertFalse(app.queue_held)
        self.assertEqual(app.composer.text, "")
        self.assertEqual([line.text for line in app.queued], ["first", "second"])
        answer(app, client, {"output": "Compressed 40 messages."})
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "first", "queued": True}])

    def test_up_after_the_send_now_key_cancels_the_command_cut_in(self) -> None:
        app, client = make_app(busy=True)
        for text in ("/compress", "/context"):
            type_text(app, text)
            app._on_input(Key(ENTER))
        app._on_input(CTRL_ENTER)
        self.assertTrue(app.command_cut_in)
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "/compress")
        self.assertFalse(app.command_cut_in)
        app._on_event(Event("message.complete", SID, {"text": "half", "status": "interrupted"}))
        self.assertEqual(client.named("slash.exec"), [])
        self.assertTrue(app.queue_held)
        self.assertEqual([line.text for line in app.queued], ["/context"])

    def test_the_send_now_key_leaves_a_plan_mode_command_waiting(self) -> None:
        app, client = make_app(busy=True)
        show_mode(app, MODE_PLAN)
        type_text(app, "fix the flaky test")
        app._on_input(Key(ENTER))
        self.assertFalse(app._queue_head_sends_now())
        app._on_input(CTRL_ENTER)
        self.assertEqual(self.turn_calls(client), [])

    def test_a_plan_mode_prompt_during_a_turn_waits_as_its_plan_command(self) -> None:
        app, client = make_app(busy=True)
        show_mode(app, MODE_PLAN)
        type_text(app, "fix the flaky test")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])
        self.assertEqual([line.text for line in app.queued], ["fix the flaky test"])
        self.assertFalse(app._queue_head_steers())  # a plan request never lands in a turn that can edit
        self.end_turn(app)
        self.assertEqual(client.calls[-1], ("slash.exec", {"command": "plan fix the flaky test", "session_id": SID}))
        answer(app, client, {"type": "send", "message": PLAN_PROMPT})
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": PLAN_PROMPT, "queued": True}])

    def test_up_takes_a_queued_command_back_on_its_own(self) -> None:
        app, _client = make_app(busy=True)
        for text in ("/compress", "first", "second", "/context", "third"):
            type_text(app, text)
            app._on_input(Key(ENTER))
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "/compress")  # never joined: joined, the prompts would be its argument
        app.composer.replace(0, len(app.composer.text), "")
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "first\nsecond")  # the prompts up to the next command
        self.assertEqual([line.text for line in app.queued], ["/context", "third"])

    def test_lines_queued_after_a_new_session_command_go_into_the_session_it_opens(self) -> None:
        app, client = make_app(busy=True)
        for text in ("/new", "hello there"):
            type_text(app, text)
            app._on_input(Key(ENTER))
        self.end_turn(app)
        self.assertEqual(client.calls[-1][0], "session.create")
        self.assertEqual(app.queued, deque())
        self.assertEqual([line.text for line in app.switch_held], ["hello there"])
        answer(app, client, {"session_id": "live-2", "stored_session_id": "stored-2", "info": {"model": "m"}})
        self.assertEqual(client.named("prompt.submit"), [{"session_id": "live-2", "text": "hello there", "queued": True}])

    def test_idle_a_command_runs_at_once(self) -> None:
        app, client = make_app()
        type_text(app, "/compress")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("slash.exec"), [{"command": "compress", "session_id": SID}])
        self.assertEqual(app.queued, deque())


@unittest.skipIf(NO_TERMIOS, "the OMH TUI needs termios")
class DocumentedSteerTests(unittest.TestCase):
    """What INSTALLATION and the OMH TUI boundary page say a steer does, held to the code."""

    ROOT = Path(__file__).resolve().parents[1]

    def prose(self, name: str) -> str:
        return " ".join((self.ROOT / name).read_text(encoding="utf-8").split())

    def test_the_label_and_the_fallback_are_the_ones_the_code_uses(self) -> None:
        installation = self.prose("docs/INSTALLATION.md")
        self.assertIn("a dim prompt row (`❯ <text>`)", installation)
        self.assertIn("joins the OMH TUI's own queue (`⧗`) and goes when the turn ends, as everything sent during a "
                      "turn does, so it never interrupts the turn", installation)
        self.assertNotIn("`↪ steered:`", installation)
        unanswered = app_module.STEER_UNANSWERED_OUTCOME.format(seconds=app_module.CALL_ANSWER_SECONDS)
        self.assertIn(f"`⧗ {unanswered} · <text>`", installation)  # given back, never sent again
        self.assertIn("A steer Hermes does not take waits in the TUI's own queue for the running turn to end, as "
                      "everything sent during a turn does, so it never interrupts that turn.",
                      self.prose("docs/OMH-TUI-BOUNDARY.md"))
        seconds = f"{app_module.CALL_ANSWER_SECONDS:g}"
        self.assertIn(f"A steer Hermes does not answer within its answer budget ({seconds} s, longer when held behind a "
                      "/compress) goes back to the composer and is never re-sent.",
                      self.prose("docs/OMH-TUI-BOUNDARY.md"))


class DocumentedApprovalsToggleTests(unittest.TestCase):
    """CONTEXT.md's OMH TUI entry names the one switch the TUI sets in Hermes, and how far it reaches."""

    def test_the_glossary_entry_names_the_per_session_toggle(self) -> None:
        text = " ".join((Path(__file__).resolve().parents[1] / "CONTEXT.md").read_text(encoding="utf-8").split())
        entry = text[text.index("**OMH TUI**:") : text.index("**Hermes gateway protocol**:")]
        self.assertIn(
            "Shift+Tab may turn on Hermes' per-session yolo, so Hermes stops asking for approvals in that one session "
            "(a `config.set` naming the session, never `approvals.mode`), and the TUI sends that session an explicit "
            "off before it leaves it.",
            entry,
        )

    def test_the_boundary_and_the_changelog_say_when_accept_shows_and_when_the_off_goes(self) -> None:
        root = Path(__file__).resolve().parents[1]
        agents = " ".join((root / "docs/OMH-TUI-BOUNDARY.md").read_text(encoding="utf-8").split())
        changelog = " ".join((root / "CHANGELOG.md").read_text(encoding="utf-8").split())
        self.assertIn("Leaving a session it turned yolo on for, or whose yolo call is still unanswered", agents)
        self.assertIn(
            "is shown on the composer once Hermes confirms it, or when Hermes confirms neither it nor the switch back "
            "off, and the TUI sends that session an explicit off before it leaves it,",
            changelog,
        )
        self.assertNotIn("switched off again before the TUI leaves", changelog)  # it sends the off; it does not wait
        self.assertIn("(a steer Hermes does not take waits in the queue for the turn to end)", changelog)


@unittest.skipIf(NO_TERMIOS, "the OMH TUI needs termios")
class SteerReplayTests(AppTestCase):
    def steer_run(self, status: str, *segments: str) -> object:
        answers = (*startup_answers(UNREAD_DEFAULT), ("session.redirect", {"result": {"status": status, "text": "second prompt"}}))
        return self.prepare(Scenario("session", spans("session", "startup", "create", *segments), answers=answers))

    def test_ctrl_enter_as_a_key_report_steers_and_the_notice_lands(self) -> None:
        run = self.steer_run("queued", "plain_turn")
        terminal = run.terminal
        terminal.script(
            # One read: Ctrl+Enter lands while the first prompt's turn is pending.
            Step(b"first prompt\rsecond prompt" + CTRL_ENTER_BYTES, when=terminal.idle, label="idle"),
            Step(b"\x04", when=lambda: "┃ ❯ second prompt" in terminal.history() and terminal.idle(), label="steered"),
        )
        self.run_main(run)
        self.assert_clean_run(run)
        (steer,) = run.calls("session.redirect")
        self.assertEqual(steer["params"], {"session_id": LIVE_ID, "text": "second prompt"})
        self.assertEqual(len(run.calls("prompt.submit")), 1)

    def test_ctrl_j_from_a_terminal_that_sends_it_as_a_line_feed_steers(self) -> None:
        run = self.steer_run("queued", "plain_turn")
        terminal = run.terminal
        terminal.script(
            # One read: a second prompt queued while the first prompt's turn is pending, then Ctrl+J, a bare line
            # feed in raw mode, on the empty composer: it sends the queued prompt now.
            Step(TYPED_AHEAD + b"first prompt\rsecond prompt\r\n", when=terminal.idle, label="idle"),
            Step(b"\x04", when=lambda: "┃ ❯ second prompt" in terminal.history() and terminal.idle(), label="steered"),
        )
        self.run_main(run)
        self.assert_clean_run(run)
        (steer,) = run.calls("session.redirect")
        self.assertEqual(steer["params"], {"session_id": LIVE_ID, "text": "second prompt"})
        self.assertEqual(len(run.calls("prompt.submit")), 1)

    def test_a_rejected_steer_is_submitted_once_the_turn_is_over(self) -> None:
        run = self.steer_run("rejected", "plain_turn", "smart_approved_turn")
        terminal = run.terminal
        terminal.script(
            Step(b"first prompt\rsecond prompt" + CTRL_ENTER_BYTES, when=terminal.idle, label="idle"),
            Step(b"\x04", when=lambda: "cleanly)." in terminal.history() and terminal.idle(), label="turn 2"),
        )
        self.run_main(run)
        self.assert_clean_run(run)
        first, second = run.calls("prompt.submit")
        self.assertEqual(first["params"], {"session_id": LIVE_ID, "text": "first prompt"})
        self.assertEqual(second["params"], {"session_id": LIVE_ID, "text": "second prompt"})
        self.assertNotIn("queued by Hermes", terminal.history())


def session_info(app: App, **payload: object) -> None:
    app._on_event(Event("session.info", app.sid, dict(payload)))


def confirm_yolo(app: App, *, arg: str = "on", allow: bool = True, clock: object | None = None) -> None:
    """Invoke `/yolo [arg]` and answer the local confirmation dialog."""
    type_text(app, f"/yolo {arg}".rstrip())
    app._on_input(Key(ENTER))
    if clock is not None and hasattr(clock, "__getitem__"):
        clock[0] += app_module.REPORTING_SLOT_ARM_SECONDS + 0.1  # type: ignore[index]
    if allow:
        app._on_input(Key(DOWN))
    app._on_input(Key(ENTER))


def in_accept(**options: object) -> tuple[App, RecordingClient]:
    """An app Hermes confirmed accept for via explicit `/yolo on`, with the calls so far forgotten."""
    now = [100.0]
    clock_opt = options.pop("clock", None)
    if clock_opt is None:
        options["clock"] = lambda: now[0]
        clock_list: object | None = now
    else:
        clock_list = None
    app, client = make_app(**options)
    confirm_yolo(app, arg="on", allow=True, clock=clock_list)
    answer(app, client, YOLO_IS_ON)
    client.calls.clear()
    app.transcript.blocks.clear()
    return app, client


class ModeCycleTests(unittest.TestCase):
    def test_shift_tab_cycles_normal_plan_normal_and_never_enables_accept(self) -> None:
        app, client = make_app()
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls, [])
        self.assertEqual(app.mode, MODE_PLAN)

        app._on_input(SHIFT_TAB)
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertEqual(client.calls, [])
        self.assertEqual(notices(app), [])

    def test_shift_tab_repeat_never_enables_accept(self) -> None:
        app, client = make_app()
        for step in range(10):
            app._on_input(SHIFT_TAB)
            self.assertEqual(app.mode, MODE_PLAN if step % 2 == 0 else MODE_NORMAL)
            self.assertFalse(app.approvals_off)
        self.assertEqual(client.calls, [])

        app, client = in_accept()
        app._on_input(SHIFT_TAB)
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)
        for step in range(10):
            app._on_input(SHIFT_TAB)
            self.assertIn(app.mode, (MODE_NORMAL, MODE_PLAN))
            self.assertFalse(app.approvals_off)
        self.assertEqual(client.calls, [YOLO_OFF_CALL])

    def test_shift_tab_exits_accept_to_plan_and_never_re_enters_accept(self) -> None:
        app, client = in_accept()
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls, [YOLO_OFF_CALL])
        self.assertEqual(app.mode, MODE_ACCEPT)  # plan waits for the off to be confirmed
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)

        app._on_input(SHIFT_TAB)
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertEqual(client.calls, [YOLO_OFF_CALL])

        for _ in range(4):
            app._on_input(SHIFT_TAB)
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertEqual(client.calls, [YOLO_OFF_CALL])  # rapid repeats never enable accept

    def test_the_screen_states_the_approval_mode_once_in_the_info_lines_words_whatever_the_hud_read(self) -> None:
        # The audit's case (D4): the mode row said approvals off while the status line, reading Hermes' saved state
        # through the HUD, still said `yolo mode: off`. The info line carries both now, and only the mode's words.
        from test_tui_panels import hud_payload

        from omh.tui.panels import HudSnapshot

        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        app.stored_id = "stored"
        for enabled in (False, True):
            with self.subTest(hud_says_yolo=enabled):
                payload = hud_payload()
                payload["yolo"] = {"status": "observed", "enabled": enabled}
                app.hud = HudSnapshot("stored", payload, 100.0)
                if app.mode != MODE_ACCEPT:
                    confirm_yolo(app, arg="on", allow=True, clock=now)
                    answer(app, client, YOLO_IS_ON)
                    app.transcript.blocks.clear()
                screen = drawn(app)
                self.assertFalse([row for row in screen if "yolo" in row], screen)
                self.assertEqual([without_badge(row) for row in screen if "accept all on" in row], [info_row_of(screen)])

    def test_a_yolo_answer_that_is_not_this_session_only_is_a_failure(self) -> None:
        refusals = {
            "scope global": {"key": "yolo", "value": "1", "scope": "global"},
            "no scope": {"key": "yolo", "value": "1"},
            "value off": {"key": "yolo", "value": "0", "scope": "session"},
            "value missing": {"key": "yolo", "scope": "session"},
            "value true": {"key": "yolo", "value": True, "scope": "session"},
        }
        for name, result in refusals.items():
            with self.subTest(name):
                now = [100.0]
                app, client = make_app(clock=lambda: now[0])
                confirm_yolo(app, arg="on", allow=True, clock=now)
                app.transcript.blocks.clear()
                answer(app, client, result)
                self.assertEqual(app.mode, MODE_NORMAL)
                self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])  # the explicit off
                (notice,) = notices(app, NOTICE_ERROR)
                self.assertIn("Accept all stays off", notice)
                answer(app, client, YOLO_IS_OFF)
                self.assertEqual(len(notices(app)), 1)
                self.assertEqual(len(client.calls), 2)

    def test_a_failed_on_returns_to_normal_even_after_a_session_info_said_on(self) -> None:
        # Whatever Hermes reported meanwhile, a call that did not confirm "this session only" shows nothing on.
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        session_info(app, yolo=True)
        answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])

    def test_the_answer_cannot_show_the_switch_stayed_on_one_session_so_the_call_must(self) -> None:
        # Hermes 6c61c3e27d's sessionless branch sets HERMES_YOLO_MODE for the gateway process and answers
        # exactly what the session branch answers, so the answer check passes it; the guards are on the call.
        sessionless_answer = {"key": "yolo", "value": "1", "scope": "session"}
        self.assertEqual(modes_module.yolo_answer_problem(sessionless_answer, True), "")
        self.assertIn("session id", contract.call_problem("config.set", {"key": "yolo", "value": "on"}))
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        self.assertEqual(client.calls, [("config.set", {"key": "yolo", "session_id": SID, "value": "on"})])

    def test_an_error_answer_to_accept_is_a_failure_too(self) -> None:
        # 5001 can follow a switch that was already flipped, so the explicit off still goes out.
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        answer(app, client, error={"code": 5001, "message": "boom"})
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])
        (notice,) = notices(app, NOTICE_ERROR)
        self.assertIn("5001: boom", notice)

    def test_a_switch_back_hermes_does_not_confirm_is_said_and_not_retried(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
        answer(app, client, {"key": "yolo", "value": "1", "scope": "session"})
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(len(notices(app, NOTICE_ERROR)), 2)
        self.assertIn("did not confirm the switch back", notices(app)[-1])

    def test_a_switch_back_that_fails_shows_accept_again_the_safe_way(self) -> None:
        failures = {
            "an error": {"error": {"code": 5001, "message": "boom"}},
            "an unconfirmed answer": {"result": {"key": "yolo", "value": "1", "scope": "session"}},
        }
        for name, frame in failures.items():
            with self.subTest(name):
                now = [100.0]
                app, client = make_app(clock=lambda: now[0])
                confirm_yolo(app, arg="on", allow=True, clock=now)
                answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
                self.assertEqual(app.mode, MODE_NORMAL)
                app._on_response(Response(2, frame.get("result"), frame.get("error")))
                self.assertEqual(app.mode, MODE_ACCEPT)
                notice = notices(app, NOTICE_ERROR)[-1]
                self.assertIn("did not confirm the switch back", notice)
                self.assertNotIn("config.set failed", " ".join(notices(app)))  # handled, not the generic error
                sent = len(client.calls)
                app._on_input(SHIFT_TAB)  # and the key asks for the off again
                self.assertEqual(client.calls[sent:], [YOLO_OFF_CALL])

    def test_a_switch_back_answered_after_the_session_was_left_changes_nothing_shown(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
        app._adopt_session({"session_id": "live-2", "info": {}})
        said = notices(app)
        app._on_response(Response(2, None, {"code": 5001, "message": "boom"}))
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertEqual(notices(app), said)  # and says nothing: "accept all is shown again" is not true here

    def test_shift_tab_waits_for_the_switch_back_as_for_any_yolo_call(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)
        app._on_input(SHIFT_TAB)
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])

    def test_without_a_session_nothing_is_sent(self) -> None:
        app, client = make_app()
        app.sid = ""
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls, [])
        self.assertEqual(app.mode, MODE_PLAN)
        self.assertEqual(notices(app), [])
        self.assertFalse(app.mode_request_open)

    def test_an_off_hermes_does_not_confirm_leaves_accept_shown(self) -> None:
        for name, result, error in (
            ("still on", YOLO_IS_ON, None),
            ("scope global", {"key": "yolo", "value": "0", "scope": "global"}, None),
            ("error", None, {"code": 4001, "message": "session not found"}),
        ):
            with self.subTest(name):
                app, client = in_accept()
                app._on_input(SHIFT_TAB)
                answer(app, client, result, error)
                self.assertEqual(app.mode, MODE_ACCEPT)
                self.assertEqual(client.calls, [YOLO_OFF_CALL])  # no loop of further calls
                (notice,) = notices(app, NOTICE_ERROR)
                self.assertIn("may still be on", notice)

    def test_an_off_while_hermes_still_reports_approvals_off_keeps_accept_beside_plan(self) -> None:
        # approvals.mode off, or --yolo: the session switch is off and Hermes still asks nothing.
        app, client = in_accept()
        app._on_input(SHIFT_TAB)
        session_info(app, yolo=True)
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_ACCEPT_PLAN)  # the press reached plan, and approvals off stays shown
        (notice,) = notices(app, NOTICE_WARN)
        self.assertIn("Hermes itself has approvals off", notice)
        # From here the approvals are Hermes' own: the key moves plan alone, sends nothing, says nothing more.
        for expected in (MODE_ACCEPT, MODE_ACCEPT_PLAN, MODE_ACCEPT):
            app._on_input(SHIFT_TAB)
            self.assertEqual(app.mode, expected)
        self.assertEqual(client.calls, [YOLO_OFF_CALL])
        self.assertEqual(len(notices(app)), 1)

    def test_the_session_info_that_precedes_a_confirmed_off_does_not_cost_plan(self) -> None:
        app, client = in_accept()
        app._on_input(SHIFT_TAB)
        session_info(app, yolo=False)  # Hermes emits it before it answers the call
        self.assertEqual(app.mode, MODE_NORMAL)
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)
        self.assertEqual(notices(app), [])

    def test_a_second_shift_tab_waits_for_the_first_answer(self) -> None:
        app, client = in_accept()
        app._on_input(SHIFT_TAB)
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls, [YOLO_OFF_CALL])
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_NORMAL)
        app._on_input(SHIFT_TAB)
        self.assertEqual(app.mode, MODE_PLAN)
        self.assertEqual(client.calls, [YOLO_OFF_CALL])

    def test_shift_tab_does_nothing_while_something_else_has_the_keys(self) -> None:
        def approval(app: App) -> None:
            app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))

        def question(app: App) -> None:
            app._on_server_request(ServerRequest("srq-1", "sudo", {"command": "apt install x"}))

        def menu(app: App) -> None:
            type_text(app, "/he")

        def picker(app: App) -> None:
            app.picker = SessionPicker([SessionRow("stored-1", "a title", "", 0.0, 1)], current="")

        def pager(app: App) -> None:
            app.pager = Pager("history", [])

        for opened in (approval, question, menu, picker, pager):
            with self.subTest(opened.__name__):
                now = [100.0]
                app, client = make_app(clock=lambda: now[0])
                opened(app)
                now[0] += SLOT_ARM_SECONDS
                app._on_input(SHIFT_TAB)
                self.assertEqual(client.calls, [])
                self.assertEqual(client.answers, [])
                self.assertEqual(app.mode, MODE_NORMAL)

    def test_only_shift_tab_itself_cycles_a_ctrl_or_alt_chord_on_it_does_nothing(self) -> None:
        # Kitty CSI u and xterm modifyOtherKeys forms of Ctrl+Shift+Tab, Alt+Shift+Tab and Ctrl+Alt+Shift+Tab.
        for chord in (b"\x1b[9;6u", b"\x1b[27;6;9~", b"\x1b[9;4u", b"\x1b[27;4;9~", b"\x1b[9;8u"):
            with self.subTest(chord=chord):
                app, client = make_app()
                (key,) = KeyDecoder().feed(chord)
                self.assertEqual((key.name, key.shift, key.ctrl or key.alt), (TAB, True, True))
                app._on_input(key)
                self.assertEqual(client.calls, [])
                self.assertEqual(app.mode, MODE_NORMAL)
        for plain in (SHIFT_TAB_BYTES, b"\x1b[9;2u", b"\x1b[27;2;9~"):
            with self.subTest(plain=plain):
                app, client = make_app()
                (key,) = KeyDecoder().feed(plain)
                app._on_input(key)
                self.assertEqual(app.mode, MODE_PLAN)
                self.assertEqual(client.calls, [])

    def test_every_call_the_mode_and_effort_scenarios_send_passes_the_contract_check(self) -> None:
        # The recording client checks each call as GatewayClient does and raises; this one only records,
        # so a call the check would refuse reaches the assertion below instead of stopping the scenario.
        class Unchecked(RecordingClient):
            def request(self, method: str, params: dict) -> int:
                self.calls.append((method, dict(params)))
                return len(self.calls)

        def cycle(app: App, client: RecordingClient, now: list[float]) -> None:
            confirm_yolo(app, arg="on", allow=True, clock=now)
            session_info(app, yolo=True)
            answer(app, client, YOLO_IS_ON)
            now[0] += 0.5
            session_info(app, yolo=False)  # held: within the settle window of the confirmed on
            app._on_input(SHIFT_TAB)
            session_info(app, yolo=False)
            answer(app, client, YOLO_IS_OFF)
            app._on_input(SHIFT_TAB)

        def refused_on(app: App, client: RecordingClient, now: list[float]) -> None:
            confirm_yolo(app, arg="on", allow=True, clock=now)
            answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
            answer(app, client, {"key": "yolo", "value": "1", "scope": "session"})  # the switch back fails too
            app._on_input(SHIFT_TAB)
            answer(app, client, error={"code": 5001, "message": "boom"})

        def stuck_off(app: App, client: RecordingClient, now: list[float]) -> None:
            confirm_yolo(app, arg="on", allow=True, clock=now)
            answer(app, client, YOLO_IS_ON)
            app._on_input(SHIFT_TAB)
            answer(app, client, error={"code": 4001, "message": "session not found"})
            app._on_input(SHIFT_TAB)
            session_info(app, yolo=True)
            answer(app, client, YOLO_IS_OFF)
            for _ in range(3):
                app._on_input(SHIFT_TAB)  # Hermes' own approvals from here: plan alone

        def hermes_own(app: App, client: RecordingClient, now: list[float]) -> None:
            session_info(app, yolo=True)
            for _ in range(3):
                app._on_input(SHIFT_TAB)
            session_info(app, yolo=False)
            app._on_input(SHIFT_TAB)
            app._on_input(SHIFT_TAB)

        def left_mid_call(app: App, client: RecordingClient, now: list[float]) -> None:
            confirm_yolo(app, arg="on", allow=True, clock=now)
            app._on_input(CTRL_T)
            app._adopt_session({"session_id": "live-2", "info": {"yolo": False}})
            app._on_response(Response(1, YOLO_IS_ON, None))
            app._on_response(Response(2, effort_set("low"), None))
            app._on_input(SHIFT_TAB)
            app._on_input(CTRL_T)

        def effort(app: App, client: RecordingClient, now: list[float]) -> None:
            for _ in range(3):
                app._on_input(CTRL_T)
                answer(app, client, effort_set(client.calls[-1][1]["value"]))
            for level in ("ultra", "none", "minimal", "show", "high --global"):
                type_text(app, f"/effort {level}")
                app._on_input(Key(ENTER))

        sent: list[tuple[str, dict]] = []
        for scenario in (cycle, refused_on, stuck_off, hermes_own, left_mid_call, effort):
            with self.subTest(scenario=scenario.__name__):
                now = [100.0]
                client = Unchecked()
                app = App(ScriptedTerminal(24, 80), client, {"OMH_TUI_MOUSE": "0"}, poller=FakePoller(),  # type: ignore[arg-type]
                          clock=lambda: now[0])
                app.sid = SID
                scenario(app, client, now)
                for method, params in client.calls:
                    self.assertEqual(contract.call_problem(method, params), "", (method, params))
                sent += client.calls
        configs = [params for method, params in sent if method == "config.set"]
        self.assertEqual(
            {(params["key"], params["value"]) for params in configs},
            {("yolo", "on"), ("yolo", "off"), ("reasoning", "low"), ("reasoning", "medium"), ("reasoning", "high"),
             ("reasoning", "ultra"), ("reasoning", "none"), ("reasoning", "minimal")},
        )
        self.assertEqual({params["session_id"] for params in configs}, {SID, "live-2"})


class ExitHintTests(unittest.TestCase):
    def test_a_first_ctrl_c_says_so_on_the_info_line_for_two_seconds_and_writes_nothing(self) -> None:
        from omh.tui.app import EXIT_CONFIRM_SECONDS, EXIT_HINT

        now = [100.0]
        app, _client = make_app(clock=lambda: now[0])
        resting = drawn(app)
        app._on_input(Key(CHAR, "c", ctrl=True))
        screen = drawn(app)
        self.assertIn(EXIT_HINT, info_row_of(screen))  # the info line, as the Esc-armed message is
        self.assertEqual(notices(app), [])  # nothing left in the transcript or the scrollback
        self.assertIsNone(app.exit_code)
        now[0] += EXIT_CONFIRM_SECONDS - 0.5
        self.assertAlmostEqual(app._read_timeout(), 0.5)  # the loop wakes when the window ends, not a second later
        now[0] += 0.6
        app.dirty = False
        app._expire_exit()
        self.assertEqual((app.dirty, app.exit_armed_at), (True, None))  # so that wake repaints the row without it
        self.assertEqual(drawn(app), resting)
        app._on_input(Key(CHAR, "c", ctrl=True))  # the window passed: this press arms again
        self.assertIsNone(app.exit_code)
        now[0] += EXIT_CONFIRM_SECONDS / 2
        app._on_input(Key(CHAR, "c", ctrl=True))
        self.assertEqual(app.exit_code, 0)


class HermesOwnApprovalsTests(unittest.TestCase):
    """Approvals Hermes turned off on its own: accept stays shown, and Shift+Tab moves plan alone."""

    def test_shift_tab_turns_plan_on_and_off_and_sends_nothing(self) -> None:
        app, client = make_app()
        session_info(app, yolo=True)  # approvals.mode off, --yolo, or a /yolo typed to Hermes
        self.assertEqual(app.mode, MODE_ACCEPT)
        for expected in (MODE_ACCEPT_PLAN, MODE_ACCEPT, MODE_ACCEPT_PLAN):
            app._on_input(SHIFT_TAB)
            self.assertEqual(app.mode, expected)
        self.assertEqual(client.calls, [])
        (notice,) = notices(app)
        self.assertEqual(notice, modes_module.HERMES_APPROVALS_NOTICE)
        type_text(app, "fix the flaky test")
        app._on_input(Key(ENTER))  # plan is on, so the prompt goes as /plan
        self.assertEqual(client.calls, [("slash.exec", {"command": "plan fix the flaky test", "session_id": SID})])

    def test_the_notice_is_said_once_per_session(self) -> None:
        app, _client = make_app()
        session_info(app, yolo=True)
        for _ in range(4):
            app._on_input(SHIFT_TAB)
        app._adopt_session({"session_id": "live-2", "info": {"yolo": True}})
        app._on_input(SHIFT_TAB)
        app._on_input(SHIFT_TAB)
        self.assertEqual(notices(app), [modes_module.HERMES_APPROVALS_NOTICE] * 2)

    def test_approvals_turned_back_on_and_off_again_without_the_tui_are_hermes_own(self) -> None:
        # The TUI's on, then a /yolo typed to Hermes turns approvals on, and another turns them off again.
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        answer(app, client, YOLO_IS_ON)
        now[0] += 10
        session_info(app, yolo=False)
        session_info(app, yolo=True)
        app._on_input(SHIFT_TAB)
        self.assertEqual((app.mode, client.calls), (MODE_ACCEPT_PLAN, [YOLO_ON_CALL]))

    def test_once_hermes_turns_them_back_on_the_cycle_is_the_tuis_again(self) -> None:
        app, client = make_app()
        session_info(app, yolo=True)
        app._on_input(SHIFT_TAB)
        session_info(app, yolo=False)  # approvals.mode set back, or /yolo again
        self.assertEqual(app.mode, MODE_PLAN)
        app._on_input(SHIFT_TAB)
        self.assertEqual((app.mode, client.calls), (MODE_NORMAL, []))
        app._on_input(SHIFT_TAB)
        self.assertEqual((app.mode, client.calls), (MODE_PLAN, []))

    def test_approvals_the_tui_turned_off_are_still_the_tuis_to_turn_back_on(self) -> None:
        # Hermes emits session.info with yolo true before it answers the call that turned it on.
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        session_info(app, yolo=True)
        answer(app, client, YOLO_IS_ON)
        app.transcript.blocks.clear()
        session_info(app, yolo=True)
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])
        self.assertEqual(notices(app), [])

    def test_both_labels_show_on_the_info_line_at_every_height_and_the_box_stays_as_it_is(self) -> None:
        app, _client = make_app()
        session_info(app, yolo=True)
        app._on_input(SHIFT_TAB)
        screen = drawn(app)
        # Hermes has approvals off on its own: Shift+Tab only turns plan back off, and the line says so.
        self.assertTrue(info_row_of(screen).startswith(INFO_INSET + "⏵⏵ accept all on · ⏸ plan mode on (⇧⇥ plan off)"),
                        screen)
        top, bottom = rule_edges(80)  # the composer's two rules are the same row, above and under it
        self.assertEqual(screen.count(top), 2)  # no mode recolours or redraws the composer's rules
        short, _client = make_app(rows=9)
        session_info(short, yolo=True)
        short._on_input(SHIFT_TAB)
        self.assertTrue(info_row_of(drawn(short)).startswith(INFO_INSET + "⏵⏵ accept all on · ⏸ plan mode on"))


class StaleSessionInfoTests(unittest.TestCase):
    """A session.info Hermes built before a confirmed on, written after its answer, cannot show normal by itself."""

    def confirmed_on(self) -> tuple[App, RecordingClient, list[float]]:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        session_info(app, yolo=True)  # the one Hermes emits inside the call, before it answers
        answer(app, client, YOLO_IS_ON)
        return app, client, now

    def test_one_saying_on_within_two_seconds_waits_for_the_next_and_asks_nothing(self) -> None:
        self.assertEqual(modes_module.YOLO_SETTLE_SECONDS, 2.0)
        app, client, now = self.confirmed_on()
        now[0] += 1.9
        session_info(app, yolo=False)
        self.assertEqual(app.mode, MODE_ACCEPT)
        self.assertEqual(client.calls, [YOLO_ON_CALL])  # Hermes has no per-session read to ask
        session_info(app, yolo=False)  # the next one decides
        self.assertEqual(app.mode, MODE_NORMAL)
        app._on_input(SHIFT_TAB)  # Shift+Tab cycles to plan, never re-enabling approvals off
        self.assertEqual(app.mode, MODE_PLAN)
        self.assertEqual(client.calls, [YOLO_ON_CALL])

    def test_a_snapshot_agreeing_with_the_switch_does_not_use_the_hold_up(self) -> None:
        app, _client, now = self.confirmed_on()
        now[0] += 0.5
        session_info(app, yolo=True)
        session_info(app, yolo=False)
        self.assertEqual(app.mode, MODE_ACCEPT)

    def test_from_two_seconds_on_a_session_info_decides_at_once(self) -> None:
        app, _client, now = self.confirmed_on()
        now[0] += 2.0
        session_info(app, yolo=False)
        self.assertEqual(app.mode, MODE_NORMAL)

    def test_after_a_confirmed_off_approvals_off_is_shown_at_once(self) -> None:
        app, client, now = self.confirmed_on()
        now[0] += 3
        app._on_input(SHIFT_TAB)
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)
        now[0] += 0.5
        session_info(app, yolo=True)  # in doubt the composer shows accept
        self.assertEqual(app.mode, MODE_ACCEPT_PLAN)

    def test_the_off_a_press_sends_is_not_held_against_the_on_before_it(self) -> None:
        app, client, now = self.confirmed_on()
        now[0] += 0.5
        app._on_input(SHIFT_TAB)
        session_info(app, yolo=False)  # the off's own session.info, before its answer
        self.assertEqual(app.mode, MODE_NORMAL)
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)


class ModeFollowsHermesTests(unittest.TestCase):
    def test_session_info_decides_whether_accept_is_shown(self) -> None:
        app, _client = make_app()
        session_info(app, yolo=True)
        self.assertEqual(app.mode, MODE_ACCEPT)
        session_info(app, yolo=False)
        self.assertEqual(app.mode, MODE_NORMAL)
        show_mode(app, MODE_PLAN)
        session_info(app, yolo=False)
        self.assertEqual(app.mode, MODE_PLAN)
        session_info(app, yolo=True)  # approvals off is shown, and the TUI's own plan flag stays on beside it
        self.assertEqual(app.mode, MODE_ACCEPT_PLAN)
        session_info(app, yolo=False)
        self.assertEqual(app.mode, MODE_PLAN)

    def test_a_session_info_without_a_yolo_word_changes_nothing(self) -> None:
        for payload in ({}, {"yolo": None}, {"yolo": "1"}, {"yolo": 1}):
            for mode in (MODE_NORMAL, MODE_ACCEPT, MODE_PLAN):
                with self.subTest(payload=payload, mode=mode):
                    app, _client = make_app()
                    show_mode(app, mode)
                    session_info(app, **payload)
                    self.assertEqual(app.mode, mode)

    def test_another_sessions_info_is_not_this_sessions_mode(self) -> None:
        app, _client = make_app()
        app._on_event(Event("session.info", "someone-else", {"yolo": True}))
        self.assertEqual(app.mode, MODE_NORMAL)

    def test_a_new_session_starts_from_what_its_own_info_says(self) -> None:
        for info, expected in (({}, MODE_NORMAL), ({"yolo": False}, MODE_NORMAL), ({"yolo": True}, MODE_ACCEPT)):
            with self.subTest(info=info):
                app, _client = in_accept()
                app._adopt_session({"session_id": "live-2", "info": info})
                self.assertEqual(app.mode, expected)

    def test_plan_stays_on_across_a_new_session(self) -> None:
        app, _client = make_app()
        show_mode(app, MODE_PLAN)
        app._adopt_session({"session_id": "live-2", "info": {}})
        self.assertEqual(app.mode, MODE_PLAN)

    def test_an_answer_for_a_session_already_left_changes_nothing(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        app.transcript.blocks.clear()
        app._adopt_session({"session_id": "live-2", "info": {}})
        answer(app, client, YOLO_IS_ON)
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertEqual(notices(app), [])
        app._on_input(SHIFT_TAB)  # and the new session's key is not stuck behind the old call
        self.assertEqual(app.mode, MODE_PLAN)
        self.assertEqual(client.calls, [YOLO_ON_CALL])


class LeavingTurnsYoloOffTests(unittest.TestCase):
    """Hermes keeps a messaging-gateway session's yolo through session.close, so the TUI turns off what it set."""

    NEW = {"session_id": "live-2", "info": {}}

    def methods(self, client: RecordingClient, start: int = 0) -> list[str]:
        return [method for method, _params in client.calls[start:]]

    def answer_call(self, app: App, client: RecordingClient, call: tuple[str, dict], **frame: object) -> None:
        app._on_response(Response(client.calls.index(call) + 1, frame.get("result"), frame.get("error")))

    def test_a_new_session_sends_off_for_the_old_one_before_closing_it(self) -> None:
        app, client = in_accept()
        app._new_session("")
        answer(app, client, self.NEW)
        self.assertEqual(
            client.calls[1:],
            [YOLO_OFF_CALL, ("session.close", {"session_id": SID}), ("commands.catalog", {"session_id": "live-2"})],
        )
        self.answer_call(app, client, YOLO_OFF_CALL, result=YOLO_IS_OFF)
        self.assertEqual(notices(app, NOTICE_ERROR), [])
        self.assertEqual((app.sid, app.mode), ("live-2", MODE_NORMAL))

    def test_a_switch_does_too_and_an_off_hermes_does_not_confirm_is_a_notice_in_the_new_transcript(self) -> None:
        for frame in ({"error": {"code": 5001, "message": "boom"}}, {"result": YOLO_IS_ON}, {"result": {"value": "0"}}):
            with self.subTest(frame=frame):
                app, client = in_accept()
                app._switch_session("stored-2")
                answer(app, client, {**self.NEW, "stored_session_id": "stored-2", "messages": []})
                self.assertEqual(self.methods(client, 1), ["config.set", "session.close", "commands.catalog"])
                self.assertEqual(client.calls[1], YOLO_OFF_CALL)
                self.answer_call(app, client, YOLO_OFF_CALL, **frame)
                (notice,) = notices(app, NOTICE_ERROR)
                self.assertIn("the session you left", notice)
                self.assertEqual(app.sid, "live-2")  # the switch was never held up

    def test_a_yolo_call_still_out_gets_an_off_after_it(self) -> None:
        for on in (True, False):
            with self.subTest(on=on):
                now = [100.0]
                if not on:
                    app, client = in_accept()
                    app._on_input(SHIFT_TAB)  # off from accept; no answer yet
                else:
                    app, client = make_app(clock=lambda: now[0])
                    confirm_yolo(app, arg="on", allow=True, clock=now)  # on from /yolo; no answer yet
                app._enter_session(self.NEW)
                self.assertEqual(client.calls[-2:], [YOLO_OFF_CALL, ("session.close", {"session_id": SID})])

    def test_a_switch_back_still_out_counts_as_possibly_on_and_its_answer_lands_nowhere(self) -> None:
        unconfirmed = {"key": "yolo", "value": "1", "scope": "session"}
        for frame in ({"error": {"code": 5001, "message": "boom"}}, {"result": unconfirmed}, {"result": YOLO_IS_OFF}):
            with self.subTest(frame=frame):
                now = [100.0]
                app, client = make_app(clock=lambda: now[0])
                confirm_yolo(app, arg="on", allow=True, clock=now)
                answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})  # refused: the switch-back goes out
                app._enter_session(self.NEW)
                self.assertEqual(client.calls[2:], [YOLO_OFF_CALL, ("session.close", {"session_id": SID})])
                app._on_response(Response(2, frame.get("result"), frame.get("error")))  # the switch-back's answer
                self.assertEqual(notices(app), [])
                self.assertEqual((app.sid, app.mode), ("live-2", MODE_NORMAL))

    def test_nothing_is_sent_for_yolo_the_tui_did_not_set(self) -> None:
        for hermes_own in (False, True):
            with self.subTest(hermes_own=hermes_own):
                app, client = make_app()
                if hermes_own:
                    session_info(app, yolo=True)  # approvals off for Hermes' own reasons
                app._enter_session(self.NEW)
                self.assertEqual(self.methods(client), ["session.close"])

    def test_quit_sends_off_before_the_close_and_the_exit_does_not_send_it_again(self) -> None:
        app, client = in_accept()
        app._quit("")
        app._shutdown()
        self.assertEqual(client.calls, [YOLO_OFF_CALL, ("session.close", {"session_id": SID})])

    def test_any_other_exit_sends_off_for_the_open_session_and_waits_for_no_answer(self) -> None:
        app, client = in_accept()
        app.exit_code = 0  # Ctrl+D, Ctrl+C twice, SIGTERM: the loop ends without /quit
        app._shutdown()
        self.assertEqual(client.calls, [YOLO_OFF_CALL])

    def test_an_exit_with_the_gateway_gone_still_ends(self) -> None:
        app, client = in_accept()
        app.exit_code = 1

        def gone(method: str, params: dict) -> int:
            raise GatewayUnavailable("the gateway stopped reading its input")

        client.request = gone  # type: ignore[method-assign]
        app._shutdown()
        self.assertEqual(app.exit_code, 1)


class LeftSessionStateTests(unittest.TestCase):
    """What the session being left still has on its way, or kept, after `/new` or a switch."""

    NEW = {"session_id": "live-2", "stored_session_id": "stored-2", "info": {"model": "m2", "cwd": "/p"}}
    SHOT = {"attached": True, "path": "/h/images/shot.png", "name": "shot.png", "width": 4, "height": 3}

    def left_with_call(self, start: object) -> tuple[App, RecordingClient, int]:
        """`start(app)` sends a call in the first session; `/new` opens another before the call's answer."""
        app, client = make_app()
        start(app)
        pending = len(client.calls)
        app._new_session("")
        answer(app, client, self.NEW)
        self.assertEqual(app.sid, "live-2")
        return app, client, pending

    def test_a_new_session_after_a_resumed_launch_no_longer_says_resumed(self) -> None:
        app, client = make_app()
        app.stored_id = "stored-old"
        app.banner_record = {"cwd": "~/p", "resumed": "stored-old"}
        app._new_session("")
        answer(app, client, self.NEW)
        self.assertEqual(app.banner_record, {"cwd": "/p", "resumed": ""})
        app._redraw("")
        self.assertEqual(app.banner_facts, {"cwd": "/p", "resumed": ""})

    def test_an_image_attached_in_the_session_left_is_no_chip_here_and_says_so(self) -> None:
        for start, result in (
            (lambda app: app._image("shot.png what is this?"), {**self.SHOT, "remainder": "what is this?"}),
            (lambda app: app._paste(""), self.SHOT),
            (lambda app: app._on_input(Paste("/h/shot.png")), {**self.SHOT, "matched": True, "is_image": True}),
        ):
            with self.subTest(result=result):
                app, client, pending = self.left_with_call(start)
                app._on_response(Response(pending, result, None))
                self.assertEqual(app.composer.images, {})
                self.assertIn(("image.detach", {"session_id": SID, "path": "/h/images/shot.png"}), client.calls)
                self.assertEqual(notices(app, NOTICE_WARN)[-1], ATTACH_LEFT_NOTICE.format(name="shot.png"))
                # The question typed after the path is the person's own words: it comes back to the composer.
                self.assertEqual(app.composer.text, result.get("remainder", ""))

    def test_a_dropped_path_that_is_no_image_still_types_its_text_after_a_switch(self) -> None:
        app, client, pending = self.left_with_call(lambda app: app._on_input(Paste("/h/notes.txt")))
        app._on_response(Response(pending, {"matched": True, "is_image": False, "text": "[file: notes.txt]"}, None))
        self.assertEqual((app.composer.text, app.composer.images), ("[file: notes.txt]", {}))

    def test_in_the_same_session_the_image_is_a_token(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            path = Path(home, "shot.png")
            path.write_bytes(b"\x89PNG\r\n\x1a\n")
            app, client = make_app()
            app._image("shot.png")
            answer(app, client, {**self.SHOT, "path": str(path)})
        ((label, image),) = app.composer.images.values()
        self.assertEqual((label, image.name, image.data), ("[Image #1]", "shot.png", b"\x89PNG\r\n\x1a\n"))
        # Hermes is told to let go of it; the preview asked after it (`image.render`) is `test_tui_inline_image_app`'s.
        self.assertEqual(client.calls[-2], ("image.detach", {"session_id": SID, "path": str(path)}))
        self.assertEqual(notices(app), [])


class CopyTests(unittest.TestCase):
    def test_a_reply_with_a_lone_surrogate_is_copied_as_the_screen_draws_it(self) -> None:
        # JSON can carry an escaped lone surrogate; the terminal write draws it as "?", and so does the copy.
        reply = "caf\udce9 au lait"
        app, _client = make_app()
        app.transcript.blocks.append(AssistantBlock(reply, done=True))
        type_text(app, "/copy")
        app._on_input(Key(ENTER))
        frames = [text for text in app.terminal.writes if text.startswith("\x1b]52;")]  # type: ignore[attr-defined]
        drawn = reply.encode("utf-8", "replace")  # what Terminal.write sends for the reply
        self.assertEqual(drawn, b"caf? au lait")
        self.assertEqual(frames, [OSC52_COPY.format(base64.b64encode(drawn).decode("ascii"))])
        self.assertIsNone(app.exit_code)


class LiveTailTickTests(unittest.TestCase):
    def test_a_spinner_tick_with_nothing_new_renders_no_transcript_row_again(self) -> None:
        now = [100.0]
        app, _client = make_app(busy=True, clock=lambda: now[0])
        app._on_event(Event("message.start", SID, {}))
        app._on_event(Event("message.delta", SID, {"text": "a paragraph that is still streaming " * 12}))
        first = drawn(app)
        now[0] += 0.15  # the next spinner frame
        fail = AssertionError("the live tail was rendered again")
        with patch("omh.tui.transcript.render_lines", side_effect=fail), patch("omh.tui.transcript.block_rows", side_effect=fail):
            ticked = drawn(app)
        self.assertNotEqual(ticked, first)  # the spinner moved
        self.assertEqual([row for row in ticked if "streaming" in row], [row for row in first if "streaming" in row])


class StartupWaitsOnlyForTheSessionTests(unittest.TestCase):
    """The first frame needs the session alone: the settings and the catalog are answered in the loop."""

    def test_only_the_session_call_is_awaited(self) -> None:
        class Blocking(RecordingClient):
            def __init__(self) -> None:
                super().__init__()
                self.awaited: list[str] = []

            def call(self, method: str, params: dict, timeout: float = 30.0) -> dict:
                self.awaited.append(method)
                return {"session_id": SID, "stored_session_id": "stored-1", "info": {"model": "m"}}

        client = Blocking()
        app = App(ScriptedTerminal(), client, {}, poller=FakePoller())  # type: ignore[arg-type]
        app.startup()
        self.assertEqual(client.awaited, ["session.create"])
        self.assertEqual(
            [method for method, _params in client.calls],
            ["config.get", "commands.catalog", "session.list", "config.get", "model.options"],  # the default's two last
        )
        type_text(app, "/")
        self.assertTrue(app._menu_rows())  # no catalog yet: the TUI's own commands still complete


class RedrawTailTests(unittest.TestCase):
    def test_a_full_redraw_prints_only_the_last_rows_under_a_row_counting_the_rest(self) -> None:
        app, _client = make_app(rows=24, cols=80)
        for number in range(40):
            app.transcript.add_notice(f"notice {number}")
        drawn(app)
        with patch("omh.tui.app.REDRAW_TAIL_ROWS", 10):
            app._full_redraw()
        drawn(app)
        shown = "\n".join(app.terminal.screen.history())  # type: ignore[attr-defined]
        self.assertIn("⋯ 35 earlier entries · /history shows all", shown)
        self.assertNotIn("notice 34\n", shown)
        self.assertIn("notice 39", shown)

    def test_installation_names_the_tail_the_code_keeps(self) -> None:
        from pathlib import Path

        from omh.tui.app import REDRAW_TAIL_ROWS

        prose = " ".join((Path(__file__).resolve().parents[1] / "docs/INSTALLATION.md").read_text(encoding="utf-8").split())
        self.assertIn(f"prints the session's last {REDRAW_TAIL_ROWS:,} rows again", prose)

    def test_installation_names_the_block_cap_the_code_keeps(self) -> None:
        from pathlib import Path

        from omh.tui.transcript import BLOCK_CAP

        prose = " ".join((Path(__file__).resolve().parents[1] / "docs/INSTALLATION.md").read_text(encoding="utf-8").split())
        self.assertIn(f"holds a session's last {BLOCK_CAP:,} entries", prose)

    def test_history_opens_with_a_row_counting_the_entries_the_cap_dropped(self) -> None:
        app, _client = make_app(rows=24, cols=80)
        with patch("omh.tui.transcript.BLOCK_CAP", 10):
            for number in range(25):
                app.transcript.add_notice(f"notice {number}")
                drawn(app)  # printed, so the cap may drop it
        app._history("")
        shown = [line.rstrip() for line in drawn(app)]
        self.assertEqual(shown[:3], ["⋯ 15 earlier entries no longer held", "", "· notice 15"])
        self.assertEqual(shown[20:23], ["· notice 24", "", ""])  # the row, a blank, then the 10 notices held, spaced
        self.assertIn("history · 1-10/10 entries", shown[-1])

    def test_a_drop_while_history_is_open_leaves_its_count_as_it_opened(self) -> None:
        app, _client = make_app(rows=24, cols=80)
        with patch("omh.tui.transcript.BLOCK_CAP", 10):
            for number in range(25):
                app.transcript.add_notice(f"notice {number}")
                drawn(app)
            app._history("")
            for number in range(25, 30):  # five more printed under the pager: the cap drops five more
                app.transcript.add_notice(f"notice {number}")
                app.transcript.take_stable_lines(80, DEFAULT_THEME)
            self.assertEqual(app.transcript.dropped, 20)
            shown = [line.rstrip() for line in drawn(app)]
        self.assertEqual(shown[:3], ["⋯ 15 earlier entries no longer held", "", "· notice 15"])

    def test_history_renders_its_first_block_once_for_the_check_and_the_first_page(self) -> None:
        app, _client = make_app(rows=24, cols=80)
        for number in range(3):
            app.transcript.add_notice(f"notice {number}")
        first = app.transcript.blocks[0]
        real = app_module.block_rows
        rendered: list[object] = []

        def counting(block: object, *args: object, **kwargs: object) -> list:
            rendered.append(block)
            return real(block, *args, **kwargs)

        with patch("omh.tui.app.block_rows", counting):
            app._history("")
            drawn(app)
        self.assertEqual(sum(block is first for block in rendered), 1)

    def test_history_with_no_row_to_show_says_so_instead_of_opening(self) -> None:
        app, _client = make_app(rows=24, cols=80)
        app.transcript.blocks.append(AssistantBlock("\n", done=True))  # a reply that was only a line break
        app._history("")
        self.assertIsNone(app.pager)
        self.assertEqual(app.transcript.blocks[-1].text, "Nothing in this session's transcript yet.")

    def test_a_resumed_sessions_history_is_kept_to_the_tail_too(self) -> None:
        app, _client = make_app(rows=24, cols=80)
        messages = [{"role": "user", "text": f"question {number}"} for number in range(40)]
        with patch("omh.tui.app.REDRAW_TAIL_ROWS", 6):
            app._draw_history(messages)
        taken = [line for line in app.transcript.take_stable_lines(80, DEFAULT_THEME) if line]
        self.assertEqual(taken[0][0].text, "⋯ 37 earlier entries · /history shows all")
        self.assertEqual([line_text(line) for line in taken[1:]], ["┃ ❯ question 37", "┃ ❯ question 38", "┃ ❯ question 39"])  # each prompt on its rail


class RedrawKeptRowsTests(unittest.TestCase):
    """A full redraw at an unchanged width writes what one with nothing kept writes, without wrapping a finished
    reply or painting a flushed row again; at a new width every row is laid out anew."""

    REPLY = ("## Answer {turn}\n\n한국어 문장입니다 — 폭이 두 칸인 글자 🎉\n\n- item **bold** with `code`\n\n"
             "```python\ndef fib(n: int) -> int:\n    return n\n```\n\n" + "lorem ipsum dolor sit amet " * 6)

    def session(self, cols: int = 80) -> tuple[App, list[float]]:
        """A resumed session of 30 turns, drawn, with nothing kept from another test."""
        now = [100.0]
        app, _client = make_app(rows=24, cols=cols, clock=lambda: now[0])
        messages: list[dict] = []
        for turn in range(30):
            messages.append({"role": "user", "text": f"question {turn}: 한국어 질문 🎯"})
            messages.append({"role": "tool", "name": "terminal", "tool_call_id": f"t{turn}", "text": "ok",
                             "args": {"command": "ls -la"}})
            messages.append({"role": "assistant", "text": self.REPLY.format(turn=turn)})
        screen_module._flushed_row.cache_clear()
        app._draw_history(messages)
        drawn(app)
        return app, now

    def redraw(self, app: App) -> tuple[str, int]:
        """The bytes a full redraw and its frame write, and how many times it wrapped markdown."""
        terminal = app.terminal
        start = len(terminal.writes)  # type: ignore[attr-defined]
        with patch("omh.tui.transcript.render_lines", wraps=transcript_module.render_lines) as wrapped:
            app._full_redraw()
            drawn(app)
        return "".join(terminal.writes[start:]), wrapped.call_count  # type: ignore[attr-defined]

    def forget(self, app: App) -> None:
        """Nothing kept: every reply is wrapped and every row painted as if never drawn."""
        screen_module._flushed_row.cache_clear()
        for block in app.transcript.blocks:
            if isinstance(block, AssistantBlock):
                block.kept = None

    def test_the_rows_kept_outnumber_the_rows_a_redraw_prints(self) -> None:
        # Kept by recency: a redraw that printed more rows than are kept would find none of them kept the next time.
        self.assertGreater(screen_module.FLUSHED_ROWS_KEPT, app_module.REDRAW_TAIL_ROWS)

    def test_a_redraw_at_the_same_width_writes_the_bytes_of_one_with_nothing_kept(self) -> None:
        app, _now = self.session()
        self.forget(app)
        cold, wrapped = self.redraw(app)
        self.assertEqual(wrapped, 30)
        before = screen_module._flushed_row.cache_info()
        kept, wrapped = self.redraw(app)
        after = screen_module._flushed_row.cache_info()
        self.assertEqual(wrapped, 0)
        self.assertEqual(after.misses, before.misses)  # no flushed row painted again
        self.assertEqual(kept, cold)
        self.assertIn(CLEAR_SCREEN_AND_SCROLLBACK, kept)

    def test_a_same_size_settled_resize_prints_the_session_as_it_was(self) -> None:
        app, now = self.session()
        shown = app.terminal.screen.history()  # type: ignore[attr-defined]
        self.assertTrue(any("question 0:" in row for row in shown))  # the whole session: scrollback and screen
        app._on_resize()
        now[0] += RESIZE_SETTLE_SECONDS
        with patch("omh.tui.transcript.render_lines", wraps=transcript_module.render_lines) as wrapped:
            app._redraw_when_settled()
            drawn(app)
        self.assertEqual(wrapped.call_count, 0)
        self.assertEqual(app.terminal.screen.history(), shown)  # type: ignore[attr-defined]

    def test_a_same_size_settle_keeps_more_of_a_long_session_than_the_old_tail(self) -> None:
        # The tail was 3,000 rows: a long session's scrollback fell to about that on every tab switch.
        now = [100.0]
        app, _client = make_app(rows=24, cols=80, clock=lambda: now[0])
        replies = (app_module.REDRAW_TAIL_ROWS + 1000) // 11  # 11 rows a reply: its name, 9 rows, a blank one
        for number in range(replies):
            app.transcript.blocks.append(AssistantBlock("\n".join(f"reply {number} row {row}" for row in range(9)), done=True))
            if number % 50 == 0:
                drawn(app)  # printed as it goes, so the BLOCK_CAP may drop what scrolled off
        drawn(app)
        self.assertGreater(len(app.terminal.screen.history()), app_module.REDRAW_TAIL_ROWS + 900)  # type: ignore[attr-defined]
        app._on_resize()
        now[0] += RESIZE_SETTLE_SECONDS
        app._redraw_when_settled()
        drawn(app)
        kept = app.terminal.screen.history()  # type: ignore[attr-defined]
        self.assertGreater(len(kept), 3000 + 24)
        self.assertGreaterEqual(len(kept), app_module.REDRAW_TAIL_ROWS - 11)  # the cut falls between replies
        self.assertTrue(kept[0].startswith("⋯ ") and "earlier entries" in kept[0])
        self.assertIn(f"  reply {replies - 1} row 8", kept)

    def test_a_redraw_at_a_new_width_lays_every_row_out_as_a_session_drawn_there(self) -> None:
        app, _now = self.session(cols=80)
        self.redraw(app)  # everything kept at 80 columns
        app.terminal.screen.resize(24, 60)  # type: ignore[attr-defined]
        app._take_size()
        self.redraw(app)
        narrowed = app.terminal.screen.history()  # type: ignore[attr-defined]
        there, _now = self.session(cols=60)
        self.forget(there)
        self.redraw(there)
        self.assertEqual(narrowed, there.terminal.screen.history())  # type: ignore[attr-defined]
        self.assertTrue(all(len(row) <= 60 for row in narrowed))


class CallExpiryTests(unittest.TestCase):
    """A call the gateway never answers is forgotten after a while, in the app and in the client, without running its handlers."""

    def test_an_unanswered_call_is_forgotten_with_a_notice_and_a_late_answer_changes_nothing(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        seen: list[object] = []
        app._request("session.list", {"limit": 5}, seen.append, lambda error: seen.append(error) or True)
        now[0] += app_module.CALL_ANSWER_SECONDS - 0.5
        app._expire_calls()
        self.assertEqual((len(app.pending), client.forgotten), (1, []))
        now[0] += 0.5
        app._expire_calls()
        self.assertEqual((app.pending, client.forgotten), ({}, [1]))
        self.assertEqual(notices(app, NOTICE_WARN), ["Hermes has not answered session.list in 120 s; the OMH TUI stopped waiting for it."])
        answer(app, client, {"sessions": []})
        self.assertEqual(seen, [])  # neither handler ran: no answer is not a refusal

    def test_calls_nobody_waits_on_are_forgotten_without_a_word_a_tail_after_its_own_window(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        app._request("complete.path", {"word": "./s", "session_id": SID}, lambda result: None, lambda error: True)
        app._request("config.get", {"key": "full"}, lambda result: None, lambda error: True)
        app._request("subagent.tail", {"session_id": SID, "subagent_id": "a1"}, lambda result: None)
        now[0] += app_module.TAIL_ANSWER_SECONDS
        app._expire_calls()
        self.assertEqual(sorted(call.method for call in app.pending.values()), ["complete.path", "config.get"])
        now[0] += app_module.CALL_ANSWER_SECONDS
        app._expire_calls()
        self.assertEqual((app.pending, sorted(client.forgotten)), ({}, [1, 2, 3]))
        self.assertEqual(notices(app), [])

    def test_the_loop_expires_calls_on_every_step(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        app._request("session.list", {"limit": 5}, lambda result: None)
        now[0] += app_module.CALL_ANSWER_SECONDS
        app.terminal.deadline = time.monotonic() + 10.0  # type: ignore[attr-defined]  # an empty read, not an EOF
        app._step()
        self.assertEqual((app.pending, client.forgotten), ({}, [1]))


class LazyHistoryTests(unittest.TestCase):
    def test_history_renders_only_the_blocks_its_pages_reach_with_their_details(self) -> None:
        from omh.tui import transcript as transcript_module

        app, _client = make_app(rows=24, cols=80)
        for number in range(500):
            app.transcript.add_notice(f"notice {number}")
        drawn(app)
        rendered: list[object] = []

        def counting(block: object, *args: object, **kwargs: object) -> object:
            rendered.append(kwargs.get("expanded"))
            return transcript_module.block_rows(block, *args, **kwargs)  # type: ignore[arg-type]

        with patch("omh.tui.app.block_rows", side_effect=counting):
            app._history("")
            shown = [line.rstrip() for line in drawn(app)]
        self.assertEqual(shown[0], "· notice 0")
        self.assertIn("history · 1-12/500 entries", shown[-1])
        self.assertLess(len(rendered), 30)  # the first page and the last, not 500 blocks
        self.assertEqual(set(rendered), {True})  # thinking text, result summaries and whole diffs


class ResumingTheLiveSessionTests(unittest.TestCase):
    """Hermes 6c61c3e27d resolves a title to the session already live and answers with its id (`_resume_reuse_live`)."""

    APPROVAL = ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"})

    def resume(self, app: App, client: RecordingClient, session_id: str) -> list[str]:
        """`/sessions <title>` answered with `session_id`; the methods it sent after the resume."""
        app.stored_id = "stored-1"
        app._switch_session("my title")
        sent = len(client.calls)
        answer(app, client, {"session_id": session_id, "stored_session_id": "stored-1", "messages": [], "info": {}})
        return [method for method, _params in client.calls[sent:]]

    def test_it_is_no_switch_and_shift_tab_still_turns_off_the_yolo_the_tui_set(self) -> None:
        app, client = in_accept()
        self.assertEqual(self.resume(app, client, SID), [])
        self.assertEqual(notices(app)[-1], "Already in session stored-1.")
        self.assertEqual((app.sid, app.mode, app.yolo_by_tui), (SID, MODE_ACCEPT, True))
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls[-1], YOLO_OFF_CALL)

    def test_quit_then_sends_the_off_before_the_close(self) -> None:
        app, client = in_accept()
        self.resume(app, client, SID)
        sent = len(client.calls)
        app._quit("")
        self.assertEqual(client.calls[sent:], [YOLO_OFF_CALL, ("session.close", {"session_id": SID})])

    def test_a_yolo_call_still_out_still_holds_shift_tab(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)  # on, unanswered
        self.resume(app, client, SID)
        self.assertTrue(app.mode_request_open)
        sent = len(client.calls)
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls[sent:], [])

    def test_an_open_approval_in_that_session_is_not_declined(self) -> None:
        app, client = make_app()
        app._on_server_request(self.APPROVAL)
        self.resume(app, client, SID)
        self.assertEqual(client.answers, [])
        self.assertIsNotNone(app.slot)
        self.assertEqual(app.slot.request_id, "srq-1")  # type: ignore[union-attr]

    def test_a_real_switch_still_turns_off_declines_and_closes(self) -> None:
        app, client = in_accept()
        app._on_server_request(self.APPROVAL)
        self.assertEqual(self.resume(app, client, "live-2"), ["config.set", "session.close", "commands.catalog"])
        self.assertEqual(client.calls[-3:-1], [YOLO_OFF_CALL, ("session.close", {"session_id": SID})])
        self.assertEqual(client.answers, [("srq-1", {"result": {"choice": "deny"}})])
        self.assertEqual((app.sid, app.mode, app.slot), ("live-2", MODE_NORMAL, None))
        self.assertNotIn("Already in session stored-1.", notices(app))


class PlanModeTests(unittest.TestCase):
    def plan_app(self, busy: bool = False) -> tuple[App, RecordingClient]:
        app, client = make_app(busy=busy)
        show_mode(app, MODE_PLAN)
        return app, client

    def test_a_prompt_goes_as_slash_plan_through_the_slash_command_path(self) -> None:
        app, client = self.plan_app()
        type_text(app, "fix the flaky test")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [("slash.exec", {"command": "plan fix the flaky test", "session_id": SID})])
        answer(app, client, error={"code": contract.NOT_MINE, "message": "pending-input command"})
        self.assertEqual(
            client.calls[1], ("command.dispatch", {"name": "plan", "arg": "fix the flaky test", "session_id": SID})
        )
        answer(app, client, {"type": "send", "message": PLAN_PROMPT})
        self.assertEqual(client.calls[2], ("prompt.submit", {"session_id": SID, "text": PLAN_PROMPT}))
        shown = [block.text for block in app.transcript.blocks if isinstance(block, UserBlock)]
        self.assertEqual(shown, ["/plan fix the flaky test"])

    def test_a_typed_slash_plan_in_normal_mode_keeps_showing_what_hermes_built(self) -> None:
        app, client = make_app()
        type_text(app, "/plan fix the flaky test")
        app._on_input(Key(ENTER))
        answer(app, client, error={"code": contract.NOT_MINE, "message": "pending-input command"})
        answer(app, client, {"type": "send", "message": PLAN_PROMPT})
        shown = [block.text for block in app.transcript.blocks if isinstance(block, UserBlock)]
        self.assertEqual(shown, [PLAN_PROMPT])

    def test_normal_and_accept_send_the_prompt_as_typed(self) -> None:
        for mode in (MODE_NORMAL, MODE_ACCEPT):
            with self.subTest(mode=mode):
                app, client = make_app()
                show_mode(app, mode)
                type_text(app, "fix the flaky test")
                app._on_input(Key(ENTER))
                self.assertEqual(client.calls, [("prompt.submit", {"session_id": SID, "text": "fix the flaky test"})])

    def test_a_slash_command_typed_in_plan_mode_is_not_wrapped(self) -> None:
        app, client = self.plan_app()
        type_text(app, "/queue")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])
        self.assertEqual(notices(app), ["Nothing is queued."])

    def test_an_answer_to_a_question_is_never_wrapped(self) -> None:
        requests = (
            ("clarify", {"questions": [{"qid": "q0", "question": "Which?", "choices": []}]},
             {"result": {"answers": {"q0": "the blue one"}}}),
            ("sudo", {"command": "apt install x"}, {"result": {"value": "the blue one"}}),
            ("secret", {"env_var": "TOKEN_X"}, {"result": {"value": "the blue one"}}),
            ("vault.code", {}, {"result": {"value": "the blue one"}}),
        )
        for method, params, expected in requests:
            with self.subTest(method=method):
                now = [100.0]
                app, client = make_app(clock=lambda: now[0])
                show_mode(app, MODE_PLAN)
                app._on_server_request(ServerRequest("srq-1", method, params))
                now[0] += SLOT_ARM_SECONDS
                type_text(app, "the blue one")
                app._on_input(Key(ENTER))
                self.assertEqual(client.answers, [("srq-1", expected)])
                self.assertEqual(client.calls, [])

    def test_a_steer_in_plan_mode_is_sent_as_typed_and_its_fallback_is_a_plan_prompt(self) -> None:
        app, client = self.plan_app(busy=True)
        type_text(app, "also the docs")
        app._on_input(CTRL_ENTER)
        self.assertEqual(client.calls, [("session.redirect", {"session_id": SID, "text": "also the docs"})])
        app.turn_pending = False
        answer(app, client, {"status": "rejected", "text": "also the docs"})
        self.assertEqual(client.calls[1], ("slash.exec", {"command": "plan also the docs", "session_id": SID}))

    def test_slash_plan_is_a_command_hermes_runs_not_one_the_tui_turns_away(self) -> None:
        for invocation in (parse_slash("/plan fix it"), plan_invocation("fix it")):
            with self.subTest(invocation=invocation):
                self.assertIsNotNone(invocation)
                self.assertIsNone(invocation.command)  # unrouted: it goes to slash.exec
                self.assertEqual(invocation.text, "plan fix it")
        self.assertEqual(plan_invocation("  two\nlines \n").shown, "/plan two\nlines")


def effort_call(level: str, sid: str = SID) -> tuple[str, dict]:
    return ("config.set", {"key": "reasoning", "session_id": sid, "value": level})


def effort_set(level: str) -> dict:
    """Hermes 6c61c3e27d's answer to a session effort (`_set_reasoning`): the word it took."""
    return {"key": "reasoning", "value": level}


class EffortTests(unittest.TestCase):
    def test_ctrl_t_steps_the_effort_and_shows_it_once_hermes_confirms(self) -> None:
        app, client = make_app()
        seen = []
        for _ in range(len(EFFORT_CYCLE) + 1):
            app._on_input(CTRL_T)
            asked = client.calls[-1][1]["value"]
            self.assertNotEqual(app.effort, asked)  # shown only once Hermes answers
            answer(app, client, effort_set(asked))
            self.assertEqual(app.effort, asked)
            seen.append(asked)
        self.assertEqual(seen, ["low", "medium", "high", "xhigh", "max", "low"])
        self.assertEqual(client.calls, [effort_call(level) for level in seen])
        self.assertEqual(notices(app), [])

    def test_a_level_outside_the_cycle_steps_to_low(self) -> None:
        for level in ("", "none", "minimal", "ultra", "something-new"):
            with self.subTest(level=level):
                app, client = make_app()
                app.effort = level
                app._on_input(CTRL_T)
                self.assertEqual(client.calls, [effort_call("low")])

    def test_presses_before_the_answer_step_on_from_what_was_asked(self) -> None:
        app, client = make_app()
        app.effort = "low"
        app._on_input(CTRL_T)
        app._on_input(CTRL_T)
        self.assertEqual(client.calls, [effort_call("medium"), effort_call("high")])
        app._on_response(Response(1, effort_set("medium"), None))
        # Stale superseded effort callback (seq 1 while seq 2 is pending) is ignored
        self.assertEqual(app.effort, "low")
        self.assertEqual(app.effort_asked, "high")
        app._on_response(Response(2, effort_set("high"), None))
        self.assertEqual(app.effort, "high")
        app._on_input(CTRL_T)
        self.assertEqual(client.calls[-1], effort_call("xhigh"))

    def test_a_refused_effort_says_so_and_leaves_the_display(self) -> None:
        refusals = (
            ("an error", None, {"code": 4002, "message": "unknown reasoning value: low"}),
            ("another level", effort_set("medium"), None),
            ("no value", {"key": "reasoning"}, None),
        )
        for name, result, error in refusals:
            with self.subTest(name):
                app, client = make_app()
                app.effort = "high"
                app._on_input(CTRL_T)
                answer(app, client, result, error)
                self.assertEqual(app.effort, "high")
                (notice,) = notices(app, NOTICE_WARN)
                self.assertIn("did not set the reasoning effort to xhigh", notice)
                app._on_input(CTRL_T)  # and the next press asks for the same step again
                self.assertEqual(client.calls[-1], effort_call("xhigh"))

    def test_ctrl_t_does_nothing_while_a_question_is_open_or_without_a_session(self) -> None:
        for method, params in (("approval", {"command": "rm -rf ./x"}), ("sudo", {"command": "apt install x"})):
            with self.subTest(method=method):
                now = [100.0]
                app, client = make_app(clock=lambda: now[0])
                app._on_server_request(ServerRequest("srq-1", method, params))
                now[0] += SLOT_ARM_SECONDS
                app._on_input(CTRL_T)
                self.assertEqual((client.calls, client.answers), ([], []))
                self.assertEqual(app.composer.text, "")
        app, client = make_app()
        app.sid = ""
        app._on_input(CTRL_T)
        self.assertEqual(client.calls, [])
        self.assertEqual(len(notices(app, NOTICE_WARN)), 1)

    def test_session_info_is_where_the_shown_effort_comes_from(self) -> None:
        app, _client = make_app()
        session_info(app, reasoning_effort="high")
        self.assertEqual(app.effort, "high")
        session_info(app, reasoning_effort="none", yolo=False)
        self.assertEqual(app.effort, "none")
        for payload in ({}, {"reasoning_effort": None}, {"reasoning_effort": 3}):
            session_info(app, **payload)
            self.assertEqual(app.effort, "none")
        session_info(app, reasoning_effort="")  # Hermes' word for the provider's default
        self.assertEqual(app.effort, modes_module.EFFORT_DEFAULT)

    def test_a_level_the_route_clamps_shows_as_the_level_it_sends(self) -> None:
        """`/effort ultra` on a route that sends max (Hermes' `reasoning_effort_wire`): the info line and the reply say
        max is what goes out, never that ultra runs; a route that sends the level as asked says nothing more."""
        app, client = make_app()
        type_text(app, "/effort ultra")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls[-1], effort_call("ultra"))
        session_info(app, reasoning_effort="ultra", reasoning_effort_wire="max")  # Hermes emits it before answering
        answer(app, client, effort_set("ultra"))
        self.assertEqual(notices(app)[-1], "Reasoning effort ultra for this session; this route sends max.")
        self.assertIn("effort max", line_text(app._info_line(100)))
        self.assertNotIn("ultra", line_text(app._info_line(100)))
        type_text(app, "/effort")
        app._on_input(Key(ENTER))
        self.assertIn("Reasoning effort ultra; this route sends max.", notices(app)[-1])
        type_text(app, "/effort high")
        app._on_input(Key(ENTER))
        session_info(app, reasoning_effort="high", reasoning_effort_wire="high")
        answer(app, client, effort_set("high"))
        self.assertEqual(notices(app)[-1], "Reasoning effort high for this session.")
        self.assertIn("effort high", line_text(app._info_line(100)))
        # an older Hermes names no wire level: the effort itself
        session_info(app, reasoning_effort="ultra")
        self.assertIn("effort ultra", line_text(app._info_line(100)))

    def started_with(self, config: dict) -> tuple[App, RecordingClient]:
        """A launched app whose `session.create` answered Hermes' lazy info (no effort), then `config.get` `config`."""

        class Lazy(RecordingClient):
            def call(self, method: str, params: dict, timeout: float = 30.0) -> dict:
                return {"session_id": SID, "stored_session_id": "stored-1", "info": {"model": "m", "lazy": True}}

        client = Lazy()
        app = App(ScriptedTerminal(), client, {}, poller=FakePoller())  # type: ignore[arg-type]
        app.startup()
        self.assertEqual(app.effort, "")
        app._on_response(Response(1, {"config": config}, None))  # the config.get the launch already asks
        return app, client

    def test_before_the_first_prompt_the_configured_effort_is_shown_and_ctrl_t_steps_from_it(self) -> None:
        # The re-review: no session.info names the effort before Hermes has built the session's agent.
        def hint(app: App) -> str:
            return line_text(app._info_line(100))

        app, client = self.started_with({"agent": {"reasoning_effort": "high"}})
        self.assertIn("effort high", hint(app))
        app._on_input(CTRL_T)
        self.assertEqual(client.calls[-1], effort_call("xhigh"))
        for config, shown in (({}, "default"), ({"agent": {"reasoning_effort": ""}}, "default"),
                              ({"agent": {"reasoning_effort": False}}, "none"), ({"agent": {"reasoning_effort": "HIGH "}}, "high"),
                              ({"agent": {"reasoning_effort": {"enabled": False}}}, "none"),
                              ({"agent": {"reasoning_effort": {"effort": "max"}}}, "max"),
                              ({"agent": {"reasoning_effort": "hgih"}}, "default")):  # Hermes falls back as for unset
            with self.subTest(config=config):
                app, _client = self.started_with(config)
                self.assertIn(f"effort {shown}", hint(app))

    def test_a_per_model_override_or_the_sessions_own_word_wins_over_the_global_setting(self) -> None:
        app, _client = self.started_with({"agent": {"reasoning_effort": "high", "reasoning_overrides": {"m": "low"}}})
        self.assertEqual(app.effort, "")  # which entry matches the model is Hermes' to decide: no level is claimed
        app, _client = self.started_with({"agent": {"reasoning_effort": "high"}})
        session_info(app, reasoning_effort="medium")
        self.assertEqual(app.effort, "medium")
        late, _client = make_app()
        session_info(late, reasoning_effort="low")
        late._take_settings({"config": {"agent": {"reasoning_effort": "high"}}})  # an answer after the session spoke
        self.assertEqual(late.effort, "low")

    def test_a_new_session_or_a_cold_switch_shows_the_configured_effort_again_and_ctrl_t_steps_from_it(self) -> None:
        # The round-4 verification: /new and a switch adopt the new session's lazy info, which names no effort, and
        # no config.get goes out for them; the level the config set is still the one the new session starts with.
        def hint(app: App) -> str:
            return line_text(app._info_line(100))

        lazy = {"session_id": "live-2", "stored_session_id": "stored-2", "info": {"model": "m", "lazy": True}}
        for leave in ("new", "switch"):
            with self.subTest(leave=leave):
                app, client = self.started_with({"agent": {"reasoning_effort": "high"}})
                app._on_input(CTRL_T)
                answer(app, client, effort_set("xhigh"))  # this session's own level, not the config's
                self.assertIn("effort xhigh", hint(app))
                sent = len(client.calls)
                if leave == "new":
                    app._on_new_session(lazy)
                else:
                    app._on_session_resumed("stored-2", {**lazy, "messages": []})
                self.assertIn("effort high", hint(app))
                self.assertNotIn("config.get", [method for method, _params in client.calls[sent:]])
                app._on_input(CTRL_T)
                self.assertEqual(client.calls[-1], effort_call("xhigh", sid="live-2"))

    def test_after_a_session_change_its_own_word_still_wins_and_overrides_still_claim_nothing(self) -> None:
        app, _client = self.started_with({"agent": {"reasoning_effort": "high"}})
        for said, shown in (("low", "low"), ("", modes_module.EFFORT_DEFAULT)):
            with self.subTest(said=said):
                app._on_session_resumed(
                    "stored-2", {"session_id": f"live-{said}", "stored_session_id": f"stored-{said}",
                                 "info": {"reasoning_effort": said}, "messages": []})
                self.assertEqual(app.effort, shown)
        app, _client = self.started_with({"agent": {"reasoning_effort": "high", "reasoning_overrides": {"m": "low"}}})
        app._on_new_session({"session_id": "live-2", "stored_session_id": "stored-2", "info": {"lazy": True}})
        self.assertEqual(app.effort, "")
        # A respawn adopts the resumed session, then asks config.get again: a level the config changed to replaces
        # the one carried over, which was the config's too.
        app, _client = self.started_with({"agent": {"reasoning_effort": "high"}})
        app._adopt_session({"session_id": "live-2", "stored_session_id": "stored-1", "info": {"lazy": True}})
        self.assertEqual(app.effort, "high")
        app._take_settings({"config": {"agent": {"reasoning_effort": "low"}}})
        self.assertEqual(app.effort, "low")

    def test_a_level_the_session_said_stays_over_a_later_config_read_even_when_it_matched_the_old_config(self) -> None:
        # The round-5 verification: told apart by value, a session's `high` equal to the config's `high` read as the
        # config's, and the next config read (a respawn's) replaced it.
        for respawned in (False, True):
            for said in ("session.info", "ctrl+t"):
                with self.subTest(respawned=respawned, said=said):
                    app, client = self.started_with({"agent": {"reasoning_effort": "high"}})
                    if respawned:  # the resumed session, adopted before the fresh config.get is answered
                        app._adopt_session({"session_id": SID, "stored_session_id": "stored-1", "info": {"lazy": True}})
                    if said == "session.info":
                        session_info(app, reasoning_effort="high")
                    else:  # a level the person set for this session and Hermes confirmed
                        app._set_effort("high")
                        answer(app, client, effort_set("high"))
                    app._take_settings({"config": {"agent": {"reasoning_effort": "low"}}})
                    self.assertEqual(app.effort, "high")
        # The other way round: a session adopted after the old one said its level starts from the config's, which the
        # fresh config read then replaces.
        app, _client = self.started_with({"agent": {"reasoning_effort": "high"}})
        session_info(app, reasoning_effort="max")
        app._adopt_session({"session_id": SID, "stored_session_id": "stored-1", "info": {"lazy": True}})
        self.assertEqual(app.effort, "high")
        app._take_settings({"config": {"agent": {"reasoning_effort": "low"}}})
        self.assertEqual(app.effort, "low")

    def test_the_hint_names_the_sessions_effort_from_the_start_and_ctrl_t_steps_from_it(self) -> None:
        # Hermes 6c61c3e27d sends the session's effort in the session.info that follows the agent's build, before
        # any turn: a configured level, or "" where none is configured and the route's own default applies.
        def hint(app: App) -> str:
            return line_text(app._info_line(100))

        app, client = make_app()
        self.assertTrue(hint(app).endswith("ctrl+t effort"))  # no word from Hermes yet (the lazy info carries none)
        self.assertNotIn("effort ", hint(app).replace("ctrl+t effort", ""))
        session_info(app, reasoning_effort="high")
        self.assertIn("effort high", hint(app))
        app._on_input(CTRL_T)
        self.assertEqual(client.calls[-1], effort_call("xhigh"))  # one step up from the level shown
        app, client = make_app()
        session_info(app, reasoning_effort="")
        self.assertIn("effort default", hint(app))  # never a level Hermes did not name
        app._on_input(CTRL_T)
        self.assertEqual(client.calls[-1], effort_call("low"))  # the default is no step of the cycle

    def test_a_new_session_shows_its_own_effort(self) -> None:
        app, client = make_app()
        app.effort = "high"
        app._on_input(CTRL_T)
        app._adopt_session({"session_id": "live-2", "info": {}})
        self.assertEqual(app.effort, "")
        answer(app, client, effort_set("xhigh"))  # the session left answers late
        self.assertEqual(app.effort, "")
        app._adopt_session({"session_id": "live-3", "info": {"reasoning_effort": "max"}})
        self.assertEqual(app.effort, "max")
        app._on_input(CTRL_T)
        self.assertEqual(client.calls[-1], effort_call("low", "live-3"))

    def test_the_effort_command_takes_any_hermes_level(self) -> None:
        for level in contract.REASONING_LEVELS:
            with self.subTest(level=level):
                app, client = make_app()
                type_text(app, f"/effort {level.upper()}")
                app._on_input(Key(ENTER))
                self.assertEqual(client.calls, [effort_call(level)])
                answer(app, client, effort_set(level))
                self.assertEqual(app.effort, level)

    def test_the_effort_command_sends_nothing_that_is_not_a_level(self) -> None:
        # show, hide, on, off, full and clamp are display settings under the same Hermes key.
        for word in ("show", "hide", "on", "off", "full", "clamp", "hgih", "high --global"):
            with self.subTest(word=word):
                app, client = make_app()
                type_text(app, f"/effort {word}")
                app._on_input(Key(ENTER))
                self.assertEqual(client.calls, [])
                (notice,) = notices(app, NOTICE_WARN)
                self.assertIn("none, minimal, low, medium, high, xhigh, max, ultra", notice)

    def test_the_effort_command_alone_names_the_level_shown(self) -> None:
        app, client = make_app()
        app.effort = "high"
        type_text(app, "/effort")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])
        (notice,) = notices(app)
        self.assertIn("Reasoning effort high.", notice)
        app, _client = make_app()
        session_info(app, reasoning_effort="")
        type_text(app, "/effort")
        app._on_input(Key(ENTER))
        (notice,) = notices(app)
        self.assertIn("Hermes sets no reasoning effort for this session, so the provider's default applies.", notice)


def send_now_row(app: App) -> str | None:
    """The row under the oldest queued prompt that names the send-now key, as drawn; None when there is none."""
    return next((line.rstrip() for line in drawn(app) if "to send now" in line), None)


def drawn(app: App) -> list[str]:
    """The screen after one repaint."""
    app._render()
    return app.terminal.screen.lines()  # type: ignore[attr-defined]


def composer_index(screen: list[str]) -> int:
    """The composer's first row: the one under the top rule (terminals of 6 rows and 20 columns or more)."""
    return next(index for index, line in enumerate(screen) if line.startswith(RULE_ROW)) + 1


def queue(app: App, *prompts: str) -> None:
    for prompt in prompts:
        app.queued.append(QueuedLine(prompt))


class QueueLinesTests(unittest.TestCase):
    """The queued prompts as the chat draws them above the working row (owner, 2026-11-21): a blank row, then each as a
    prompt on its band, dim, its images under it; the hint under the oldest; three at most, then `+N more`."""

    def rows(self, prompts: list[str], width: int = 40, hint: str = QUEUE_EDIT_HINT) -> list[str]:
        return [line_text(line) for line in queue_lines([(text, (), ()) for text in prompts], width, DEFAULT_THEME, hint)]

    def test_nothing_queued_draws_nothing(self) -> None:
        self.assertEqual(self.rows([]), [])
        self.assertEqual(self.rows(["a prompt"], hint=""), ["", "┃ ❯ a prompt"])  # no hint, no hint row

    def test_each_prompt_is_a_prompt_row_and_the_oldest_carries_the_hint(self) -> None:
        self.assertEqual(self.rows(["fix the failing test"]), ["", "┃ ❯ fix the failing test", "  ⎿  Queued · ↑ to edit"])
        rows = self.rows(["fix the failing test", "then update the changelog"])
        self.assertEqual(rows, ["", "┃ ❯ fix the failing test", "  ⎿  Queued · ↑ to edit", "", "┃ ❯ then update the changelog"])

    def test_the_prompt_is_drawn_as_a_prompt_not_yet_taken_and_the_hint_is_a_hint(self) -> None:
        blank, *prompt, hint = queue_lines([("fix it", (), ())], 40, DEFAULT_THEME)
        self.assertEqual(blank, ())
        self.assertEqual(prompt, queued_prompt_rows("fix it", 40, DEFAULT_THEME))
        self.assertEqual(prompt, transcript_module._user_rows(UserBlock("fix it"), 40, DEFAULT_THEME, pending=True))
        words = next(span for span in prompt[0] if span.text == "fix it")
        self.assertEqual((words.style.fg, words.style.bg), (DEFAULT_THEME.dim.fg, DEFAULT_THEME.prompt_band.bg))
        self.assertEqual([(span.text.strip(), span.style) for span in hint if span.text.strip()],
                         [("⎿", DEFAULT_THEME.dim), ("Queued · ↑ to edit", DEFAULT_THEME.hint)])

    def test_more_than_three_are_counted_on_a_last_row(self) -> None:
        rows = self.rows(["one", "two", "three", "four", "five"])
        self.assertEqual(rows, ["", "┃ ❯ one", "  ⎿  Queued · ↑ to edit", "", "┃ ❯ two", "", "┃ ❯ three", "  +2 more"])
        self.assertEqual(len(self.rows(["one", "two", "three"])), 7)  # exactly three need no count
        self.assertFalse(any("more" in row for row in self.rows(["one", "two", "three"])))

    def test_a_prompt_shows_its_first_three_lines_then_an_ellipsis(self) -> None:
        self.assertEqual(self.rows(["\nfirst line\nsecond line"], width=30),
                         ["", "┃ ❯ first line", "┃   second line", "  ⎿  Queued · ↑ to edit"])
        self.assertEqual(self.rows(["one\ntwo\nthree\nfour\nfive"], width=30),
                         ["", "┃ ❯ one", "┃   two", "┃   three", "┃   …", "  ⎿  Queued · ↑ to edit"])

    def test_the_hint_names_what_the_oldest_offers_and_goes_under_it_alone(self) -> None:
        prompts = ["one", "two", "three"]
        self.assertEqual(self.rows(prompts, hint=QUEUE_HELD_HINT)[2], "  ⎿  Held · ↑ to edit")
        rows = self.rows(prompts, width=60, hint=SEND_NOW_HINT.format(key="ctrl+enter"))
        self.assertEqual(rows[2], "  ⎿  Queued · ctrl+enter to send now · ↑ to edit")
        self.assertEqual([row for row in rows if "⎿" in row], [rows[2]])

    def test_each_prompt_carries_its_image_labels_under_it(self) -> None:
        lines = queue_lines([("look", ("[Image #1] a.png",), (None,)), ("and this", ("[Image #2] b.png",), (None,))],
                            40, DEFAULT_THEME)
        self.assertEqual(lines_text(lines), ["", "┃ ❯ look", "┃   ⎿  [Image #1] a.png", "  ⎿  Queued · ↑ to edit",
                                             "", "┃ ❯ and this", "┃   ⎿  [Image #2] b.png"])

    def test_no_row_is_wider_than_the_terminal_and_a_long_prompt_wraps_whole(self) -> None:
        prompts = ["a prompt that goes on for a good while longer than any terminal here is wide. " * 2] * 5
        for width in range(20, 121):
            lines = queue_lines([(text, (), ()) for text in prompts], width, DEFAULT_THEME)
            texts = lines_text(lines)
            with self.subTest(width=width):
                self.assertTrue(all(line_width(line) <= width for line in lines))
                hint = next(index for index, text in enumerate(texts) if text.startswith("  ⎿"))
                self.assertGreater(hint, 2)  # the oldest wrapped onto rows of its own, never cut to one
                self.assertTrue(all(text.startswith("┃") for text in texts[1:hint]), texts)
                self.assertFalse(any("…" in text for text in texts[1:hint]), texts)
                self.assertTrue(texts[hint].startswith("  ⎿  Queued"), texts)  # under the oldest's last row
                if width >= len("  ⎿  Queued · ↑ to edit"):
                    self.assertEqual(texts[hint], "  ⎿  Queued · ↑ to edit")
                self.assertEqual(texts[-1], "  +2 more")

    def test_text_hermes_built_cannot_carry_an_escape_onto_the_row(self) -> None:
        rows = self.rows(["\x1b[31mred\x1b[0m \x07alert\ttab"], width=40)
        self.assertTrue(rows[1].startswith("┃ ❯ red alert"), rows)
        self.assertFalse(any("\x1b" in row or "\x07" in row for row in rows), rows)


class QueueTests(unittest.TestCase):
    def test_queued_prompts_sit_above_the_working_row_and_never_take_a_slot_row(self) -> None:
        # Owner, 2026-11-21: the queue is drawn in the chat, above the working row, never in the slot over the
        # composer's top rule; so the slot (the menu here) keeps every row it had and no blank row opens under it.
        for rows, cols in ((7, 40), (9, 40), (10, 80), (12, 80), (24, 80), (40, 120)):
            for menu in (False, True):
                with self.subTest(rows=rows, cols=cols, menu=menu):
                    app, _client = make_app(busy=True, rows=rows, cols=cols)
                    for count in (1, 2, 3, 6):
                        app.queued.clear()
                        if menu:
                            app.composer.replace(0, len(app.composer.text), "/")
                        empty_slot = lines_text(app._slot_lines(cols, rows))
                        queue(app, *(f"prompt {number}" for number in range(count)))
                        self.assertEqual(lines_text(app._slot_lines(cols, rows)), empty_slot)
                        screen = [row.rstrip() for row in drawn(app)]
                        top = composer_index(screen) - 1
                        working = [index for index, row in enumerate(screen[:top]) if "Working…" in row]
                        if not working:  # a menu on a tiny terminal leaves the tail no row
                            continue
                        between = screen[working[0] + 1 : top]  # the tip, the menu: never a queued row
                        self.assertTrue(all(between), screen)
                        self.assertFalse(any("prompt " in row or "Queued ·" in row or "more" in row for row in between))
                        if menu and not working[0]:  # the menu leaves the tail only the working row (9 rows)
                            continue
                        last = next(row for row in reversed(screen[: working[0]]) if row)
                        expected = {1: "  ⎿  Queued", 2: "┃ ❯ prompt 1", 3: "┃ ❯ prompt 2", 6: "  +3 more"}[count]
                        self.assertTrue(last.startswith(expected), screen)

    def test_the_rows_sit_right_above_the_working_row_not_over_the_composer(self) -> None:
        app, _client = make_app(busy=True)
        queue(app, "fix the failing test", "then update the changelog")
        screen = [row.rstrip() for row in drawn(app)]
        top = composer_index(screen)
        working = next(index for index, row in enumerate(screen) if "esc to interrupt" in row)
        self.assertEqual(screen[working - 5 : working], [
            "┃ ❯ fix the failing test",
            "  ⎿  Queued · ctrl+j to send now · ↑ to edit",  # under the oldest, the keys
            "",
            "┃ ❯ then update the changelog",
            "",
        ])
        self.assertTrue(screen[working + 1].startswith("  ⎿  Tip: "), screen)  # the turn's tip stays under its row
        self.assertEqual(screen[working + 2], rule_edges(80)[0].rstrip())  # then the composer's top edge, nothing between
        self.assertEqual(working + 3, top)

    def test_a_completion_menu_keeps_every_slot_row_and_the_queue_stays_in_the_chat(self) -> None:
        app, _client = make_app(busy=True, rows=24)
        queue(app, "one", "two", "three", "four")
        type_text(app, "/")
        lines = [line_text(line) for line in app._slot_lines(80, 24)]
        self.assertEqual(len(lines), slot_cap(24, 80))
        self.assertTrue(all(line.lstrip("❯ ").startswith("/") for line in lines), lines)  # the menu has the slot alone
        screen = [row.rstrip() for row in drawn(app)]
        working = next(index for index, row in enumerate(screen) if "Working…" in row)
        self.assertEqual(screen[working - 8 : working], [
            "┃ ❯ one", "  ⎿  Queued · ctrl+j to send now · ↑ to edit", "", "┃ ❯ two", "", "┃ ❯ three", "  +1 more", "",
        ])

    def test_a_question_or_the_session_picker_leaves_the_rows_above_the_working_row(self) -> None:
        # The rows are the chat's now, so a question or the picker does not hide them; Up still leaves them alone
        # (`test_up_does_nothing_to_the_queue_while_something_else_has_the_keys`).
        def placed(screen: list[str], row_words: str) -> None:
            rows = [row.rstrip() for row in screen]
            mark = next(index for index, row in enumerate(rows) if row_words in row)  # the working or waiting row
            self.assertIn("┃ ❯ fix the failing test", rows[:mark], rows)
            self.assertNotIn("┃ ❯ fix the failing test", rows[mark:], rows)
            self.assertFalse(any("Queued ·" in row for row in rows[mark:]), rows)

        app, _client = make_app(busy=True)
        queue(app, "fix the failing test")
        placed(drawn(app), "Working…")
        app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))
        placed(drawn(app), "? waiting for your approval")
        app._answer(app.slot.decline())  # type: ignore[union-attr]
        app.picker = SessionPicker([SessionRow("stored-1", "a title", "", 0.0, 1)], current="")
        screen = drawn(app)
        placed(screen, "Working…")
        self.assertTrue(any("Resume session" in row for row in screen))

    def test_up_on_an_empty_composer_takes_every_queued_prompt_back(self) -> None:
        app, client = make_app(busy=True)
        queue(app, "fix the failing test", "then update\nthe changelog", "and push")
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "fix the failing test\nthen update\nthe changelog\nand push")
        self.assertFalse(app.queued)
        self.assertEqual(client.calls, [])
        self.assertNotIn("⧗", "\n".join(drawn(app)))

    def test_up_with_nothing_queued_still_walks_the_input_history(self) -> None:
        app, _client = make_app()
        type_text(app, "an earlier prompt")
        app._on_input(Key(ENTER))
        self.assertEqual(app.composer.text, "")
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "an earlier prompt")

    def test_up_with_text_in_the_composer_leaves_the_queue_alone(self) -> None:
        app, _client = make_app(busy=True)
        queue(app, "queued")
        type_text(app, "a draft")
        app._on_input(Key(UP))
        self.assertEqual([text for text, *_ in app.queued], ["queued"])
        self.assertNotIn("queued", app.composer.text)

    def test_down_and_other_keys_do_not_take_the_queue_back(self) -> None:
        app, _client = make_app(busy=True)
        queue(app, "queued")
        for key in (Key(DOWN), Key(TAB), Key(CHAR, "k", ctrl=True)):
            app._on_input(key)
        self.assertEqual((len(app.queued), app.composer.text), (1, ""))

    def test_up_does_nothing_to_the_queue_while_something_else_has_the_keys(self) -> None:
        def approval(app: App) -> None:
            app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))

        def question(app: App) -> None:
            choices = {"questions": [{"qid": "q0", "question": "Which?", "choices": ["red", "blue"]}]}
            app._on_server_request(ServerRequest("srq-1", "clarify", choices))

        def picker(app: App) -> None:
            app.picker = SessionPicker([SessionRow("stored-1", "a title", "", 0.0, 1)], current="")

        def pager(app: App) -> None:
            app.pager = Pager("history", [])

        for opened in (approval, question, picker, pager):
            with self.subTest(opened.__name__):
                now = [100.0]
                app, client = make_app(busy=True, clock=lambda: now[0])
                queue(app, "queued")
                opened(app)
                now[0] += SLOT_ARM_SECONDS
                app._on_input(Key(UP))
                self.assertEqual([text for text, *_ in app.queued], ["queued"])
                self.assertEqual(app.composer.text, "")
                self.assertEqual((client.calls, client.answers), ([], []))

    def test_up_then_enter_on_an_approval_with_prompts_queued_still_denies(self) -> None:
        now = [100.0]
        app, client = make_app(busy=True, clock=lambda: now[0])
        queue(app, "queued")
        app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))
        now[0] += SLOT_ARM_SECONDS
        app._on_input(Key(UP))
        app._on_input(Key(ENTER))
        self.assertEqual(client.answers, [("srq-1", {"result": {"choice": "deny"}})])
        self.assertEqual(len(app.queued), 1)

    def test_up_then_enter_puts_the_prompts_back_in_the_queue_as_one(self) -> None:
        app, client = make_app(busy=True)
        queue(app, "first", "second")
        app._on_input(Key(UP))
        app._on_input(Key(ENTER))
        self.assertEqual([text for text, *_ in app.queued], ["first\nsecond"])
        self.assertEqual(client.calls, [])

    def test_recalled_prompts_go_as_one_text_and_only_a_first_line_command_runs(self) -> None:
        # What the recall docstring says Enter does with them: one submission, as for anything typed.
        app, client = make_app(busy=True)
        app.queued.extend([QueuedLine("plain prompt"), QueuedLine("a long skill prompt", "learn: the build", "/learn the build")])
        app._on_input(Key(UP))
        app.turn_pending = False
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [("prompt.submit", {"session_id": SID, "text": "plain prompt\n/learn the build"})])

        app, client = make_app(busy=True)
        app.queued.extend([QueuedLine("a long skill prompt", "learn: the build", "/learn the build"), QueuedLine("plain prompt")])
        app._on_input(Key(UP))
        app.turn_pending = False
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [("slash.exec", {"command": "learn the build\nplain prompt", "session_id": SID})])

    def test_a_prompt_a_command_built_comes_back_as_what_was_typed(self) -> None:
        # Plan mode wrote /plan around the prompt, so the prompt comes back; a typed command comes back as typed, on
        # its own: joined to the line before, it would be that prompt's text.
        app, client = make_app(busy=True)
        show_mode(app, MODE_PLAN)
        type_text(app, "fix the flaky test")
        app._on_input(Key(ENTER))
        show_mode(app, MODE_NORMAL)
        type_text(app, "/learn the build")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])  # both wait for the turn's end
        self.assertEqual([(line.text, line.shown) for line in app.queued],
                         [("fix the flaky test", "/plan fix the flaky test"), ("/learn the build", "/learn the build")])
        self.assertEqual(app._slot_lines(80, 24), [])  # the queue is drawn in the chat, not over the composer
        rows = lines_text(app._queued_rows(80))
        self.assertEqual(rows[1], "┃ ❯ /plan fix the flaky test")
        self.assertTrue(rows[2].startswith("  ⎿  Queued"), rows)
        self.assertEqual(rows[3:], ["", "┃ ❯ /learn the build"])
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "fix the flaky test")
        app.composer.replace(0, len(app.composer.text), "")
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "/learn the build")

    def test_a_skill_prompt_queued_behind_a_turn_comes_back_as_the_command_typed(self) -> None:
        app, client = make_app()
        type_text(app, "/learn the build")
        app._on_input(Key(ENTER))  # no turn runs: it goes now
        app.turn_pending = True  # a turn started before Hermes answered
        answer(app, client, error={"code": contract.NOT_MINE, "message": "pending-input command"})
        answer(app, client, {"type": "skill", "message": "a long skill prompt", "display": "learn: the build"})
        self.assertEqual(list(app.queued), [QueuedLine("a long skill prompt", "learn: the build", "/learn the build")])
        self.assertEqual(lines_text(app._queued_rows(80))[1], "┃ ❯ learn: the build")
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "/learn the build")


class InfoLineModeTests(unittest.TestCase):
    """The info line under the composer says the mode at every height and width; the rules never change with it."""

    def info(self, mode: str, rows: int, cols: int = 80) -> str:
        app, _client = make_app(rows=rows, cols=cols)
        show_mode(app, mode)
        app.yolo_by_tui = app.approvals_off  # accept as the TUI turns it on, so Shift+Tab walks every mode
        return info_row_of(drawn(app))

    def test_every_height_with_an_info_line_says_the_mode_on_it(self) -> None:
        # From 3 rows: a 2-row terminal has room for the composer alone and draws no info line at all. Under the rules
        # the line starts where the composer's text does; a tiny terminal draws no rules, and there it starts on the edge.
        for rows in (3, 5, 6, 7, 9, 10, 24):
            with self.subTest(rows=rows):
                inset = INFO_INSET if rows >= MIN_ROWS else ""
                self.assertTrue(self.info(MODE_ACCEPT, rows).startswith(inset + "⏵⏵ accept all on (⇧⇥ to cycle)"))
                self.assertTrue(self.info(MODE_PLAN, rows).startswith(inset + "⏸ plan mode on (⇧⇥ to cycle)"))
                self.assertFalse(self.info(MODE_NORMAL, rows).strip().startswith(("⏵", "⏸")))  # normal says no mode

    def test_a_narrow_terminal_keeps_the_label_whole(self) -> None:
        for cols in (19, 20, 30):
            with self.subTest(cols=cols):
                inset = INFO_INSET if cols >= MIN_COLS else ""
                self.assertTrue(self.info(MODE_ACCEPT, 24, cols).startswith(inset + "⏵⏵ accept all on"))
                self.assertTrue(self.info(MODE_PLAN, 24, cols).startswith(inset + "⏸ plan mode on"))

    def test_the_label_takes_the_modes_colour_and_reads_on_every_palette_and_background(self) -> None:
        from dataclasses import replace

        from omh.skin_pack import default_theme, theme_for_name, theme_names
        from omh.tui.theme import TEXT_CONTRAST, contrast_ratio, surface_for, theme_named

        for name in theme_names():
            for background in (None, "#FFFFFF", "#F6F1E6", "#1E1E1E", "#000000"):
                theme = theme_named(name, background)
                surface = surface_for(theme_for_name(name) or default_theme(), background)
                for mode, colour, label in ((MODE_ACCEPT, theme.mode_accept, "⏵⏵ accept all on"),
                                            (MODE_PLAN, theme.mode_plan, "⏸ plan mode on")):
                    with self.subTest(theme=name, background=background, mode=mode):
                        app, _client = make_app(rows=9, theme=theme)
                        show_mode(app, mode)
                        chip = next(span for span in app._info_line(80) if span.text == label)
                        self.assertEqual(chip.style, replace(colour, bold=True))
                        self.assertIsNone(chip.style.bg)  # no band: the line sits on the terminal's background
                        self.assertGreaterEqual(contrast_ratio(chip.style.fg, surface), TEXT_CONTRAST)


def bells(app_or_terminal: object) -> int:
    terminal = getattr(app_or_terminal, "terminal", app_or_terminal)
    return "".join(terminal.writes).count("\a")  # type: ignore[attr-defined]


class BellTests(unittest.TestCase):
    APPROVAL = ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"})

    def test_an_approval_opening_rings_once(self) -> None:
        app, _client = make_app(busy=True)
        self.assertEqual(bells(app), 0)
        app._on_server_request(self.APPROVAL)
        self.assertEqual(bells(app), 1)
        for _ in range(3):  # repaints of the open slot ring nothing more
            drawn(app)
        self.assertEqual(bells(app), 1)

    def test_omh_tui_bell_0_keeps_it_quiet_and_nothing_else_does(self) -> None:
        for value, expected in (("0", 0), ("1", 1), ("", 1), ("off", 1), ("00", 1)):
            with self.subTest(value=value):
                app, _client = make_app(busy=True, environ={"OMH_TUI_BELL": value})
                app._on_server_request(self.APPROVAL)
                self.assertEqual(bells(app), expected)
                self.assertIsNotNone(app.slot)  # quiet or not, the approval is shown

    def test_every_question_rings_once_and_a_request_the_tui_cannot_show_does_not(self) -> None:
        requests = (
            ("clarify", {"questions": [{"qid": "q0", "question": "Which?", "choices": ["red", "blue"]}]}, 1),
            ("sudo", {"command": "apt install x"}, 1),
            ("secret", {"env_var": "TOKEN_X"}, 1),
            ("vault.code", {}, 1),
            ("vault.unlock_prompt", {}, 0),
            ("terminal.read", {}, 0),
        )
        for method, params, expected in requests:
            with self.subTest(method=method):
                app, _client = make_app(busy=True)
                app._on_server_request(ServerRequest("srq-1", method, params))
                self.assertEqual(bells(app), expected)

    def test_an_approval_waiting_behind_another_rings_when_its_own_slot_opens(self) -> None:
        now = [100.0]
        app, client = make_app(busy=True, clock=lambda: now[0])
        app._on_server_request(self.APPROVAL)
        app._on_server_request(ServerRequest("srq-2", "approval", {"command": "rm -rf ./y"}))
        self.assertEqual(bells(app), 1)
        now[0] += SLOT_ARM_SECONDS
        app._on_input(Key(CHAR, "d"))
        self.assertEqual([request_id for request_id, _frame in client.answers], ["srq-1"])
        self.assertEqual(bells(app), 2)

    def test_a_withdrawn_approval_rings_nothing_more(self) -> None:
        app, _client = make_app(busy=True)
        app._on_server_request(self.APPROVAL)
        app._on_event(Event("request.cancel", app.sid, {"id": "srq-1", "reason": "timeout"}))
        self.assertIsNone(app.slot)
        self.assertEqual(bells(app), 1)


@unittest.skipIf(NO_TERMIOS, "the OMH TUI needs termios")
class BellReplayTests(AppTestCase):
    def test_the_recorded_approval_rings_once_and_omh_tui_bell_0_not_at_all(self) -> None:
        for env, expected in (({}, 1), ({"OMH_TUI_BELL": "0"}, 0)):
            with self.subTest(env=env):
                run = self.prepare(
                    Scenario("approval", spans("approval", "startup", "create", "approval_turn"),
                             answers=(*startup_answers(), INTERRUPTED)),
                    env=env,
                )
                terminal = run.terminal
                terminal.script(
                    Step(b"Run rm -rf ./omh-m0-probe-dir\r", when=terminal.idle, label="idle"),
                    Step(when=terminal.shows("Hermes asks to run"), label="the approval slot"),
                    Step(
                        b"d",
                        when=lambda terminal=terminal: time.monotonic() - terminal.fired["the approval slot"]
                        > SLOT_ARM_SECONDS + 0.05,
                        label="armed",
                    ),
                    Step(b"\x04", when=lambda terminal=terminal: "proceed." in terminal.history() and terminal.idle(),
                         label="end"),
                )
                self.run_main(run)
                self.assert_clean_run(run)
                self.assertEqual(bells(terminal), expected)


@unittest.skipIf(NO_TERMIOS, "the OMH TUI needs termios")
class ModeReplayTests(AppTestCase):
    def test_queued_prompts_show_above_the_working_row_and_up_takes_them_back_unsent(self) -> None:
        run = self.prepare(
            Scenario("session", spans("session", "startup", "create", "interrupted_turn"), answers=startup_answers())
        )
        terminal = run.terminal

        terminal.script(
            # Type ahead in one read, before the gateway can report message.start: these prompts queue while the
            # first turn is pending. Once it has started, Enter steers instead; waiting only for the working row
            # raced that event (the row is shown while the turn is pending too).
            # The replay holds this turn open until it sees session.interrupt.
            Step(TYPED_AHEAD + b"Write the numbers from 1 to 300, one per line, nothing else.\r"
                 b"second prompt\rthird prompt\r", when=terminal.idle, label="idle"),
            Step(b"\x1b[A", when=terminal.shows("┃ ❯ third prompt"), capture="queued", label="queued"),
            # The queued row reads `┃ ❯ second prompt` too: wait for the composer's own row.
            Step(b"\x03", when=lambda: any(row.startswith("❯ second prompt") for row in terminal.screen.lines()),
                 capture="recalled", label="recalled"),
            Step(b"\x03", when=lambda: not terminal.shows("third prompt")(), label="cleared"),
            Step(b"\x04", when=lambda: "Interrupted." in terminal.history() and terminal.idle(), label="end"),
        )
        self.run_main(run)
        self.assert_clean_run(run)  # a prompt.submit for either queued prompt would be a replay mismatch
        self.assertEqual(len(run.calls("prompt.submit")), 1)
        queued, recalled = (terminal.captures[name] for name in ("queued", "recalled"))
        rows = [row.rstrip() for row in queued]
        top = composer_index(rows)
        working = next(index for index, row in enumerate(rows) if "esc to interrupt" in row)
        second = rows.index("┃ ❯ second prompt")
        self.assertEqual(rows[second + 1], "  ⎿  Queued · ctrl+j to send now · ↑ to edit")  # the keys, under the oldest
        self.assertLess(second, rows.index("┃ ❯ third prompt"))
        self.assertLess(rows.index("┃ ❯ third prompt"), working)  # in the chat, above the working row
        self.assertFalse(any("prompt" in row for row in rows[working + 1 : top - 1]), rows)  # nothing over the composer
        self.assertNotIn("queued", info_row_of(queued))
        self.assertFalse(any(row.startswith("┃ ❯ third prompt") or "Queued ·" in row for row in recalled), recalled)
        self.assertEqual(composer_text(recalled[composer_index(recalled) + 1]).strip(), "third prompt")
        self.assertNotIn("queued", info_row_of(recalled))

    def test_ctrl_t_shows_the_effort_hermes_confirmed_on_the_info_line(self) -> None:
        answers = (*startup_answers(), ("config.set", {"result": effort_set("low")}))
        run = self.prepare(Scenario("session", spans("session", "startup", "create"), answers=answers))
        terminal = run.terminal
        terminal.script(
            Step(b"\x14", when=terminal.idle, capture="before", label="idle"),
            Step(b"\x04", when=terminal.shows("effort low"), label="the effort"),
        )
        self.run_main(run)
        self.assert_clean_run(run)
        (call,) = run.calls("config.set")
        self.assertEqual(call["params"], {"key": "reasoning", "session_id": LIVE_ID, "value": "low"})
        # The level is absent until Hermes names one.
        self.assertNotIn("effort low", "\n".join(terminal.captures["before"]))

    def test_shift_tab_walks_the_modes_and_the_frame_shows_each(self) -> None:
        answers = (*startup_answers(),)
        run = self.prepare(Scenario("session", spans("session", "startup", "create"), answers=answers))
        terminal = run.terminal
        terminal.script(
            Step(SHIFT_TAB_BYTES, when=terminal.idle, capture="normal", label="idle"),
            Step(SHIFT_TAB_BYTES, when=terminal.shows("⏸ plan mode on"), capture="plan", label="plan"),
            Step(b"\x04", when=lambda: not terminal.shows("plan mode on")() and terminal.idle(), label="normal again"),
        )
        self.run_main(run)
        self.assert_clean_run(run)
        self.assertEqual(run.calls("config.set"), [])
        top, _bottom = rule_edges(80)  # the composer's two rules are the same row, above and under it
        for name in ("normal", "plan"):  # the rules are the same in every mode
            screen = terminal.captures[name]
            self.assertEqual(screen.count(top), 2, screen)

    def test_a_plan_mode_prompt_reaches_hermes_as_the_prompt_slash_plan_builds(self) -> None:
        answers = (
            *startup_answers(),
            ("slash.exec", {"error": {"code": 4018, "message": "pending-input command"}}),
            ("command.dispatch", {"result": {"type": "send", "message": PLAN_PROMPT}}),
        )
        run = self.prepare(Scenario("session", spans("session", "startup", "create", "plain_turn"), answers=answers))
        terminal = run.terminal
        terminal.script(
            Step(SHIFT_TAB_BYTES, when=terminal.idle, label="normal -> plan"),
            Step(b"fix the flaky test\r", when=terminal.shows("⏸ plan mode on"), label="send plan prompt"),
            Step(b"\x04", when=lambda: "later." in terminal.history() and terminal.idle(), label="the reply"),
        )
        self.run_main(run)
        self.assert_clean_run(run)
        (dispatch,) = run.calls("command.dispatch")
        self.assertEqual(dispatch["params"], {"name": "plan", "arg": "fix the flaky test", "session_id": LIVE_ID})
        (submitted,) = run.calls("prompt.submit")
        self.assertEqual(submitted["params"], {"session_id": LIVE_ID, "text": PLAN_PROMPT})
        self.assertIn("❯ /plan fix the flaky test", terminal.history())
        self.assertNotIn("PLAN MODE", terminal.history())


class LeaderLabelTests(unittest.TestCase):
    def armed(self):
        app, _client = make_app()
        app.composer.set_vim(True)
        app._on_input(Key(ESCAPE))
        app._on_input(Key(CHAR, " "))
        return app

    def test_leader_arms_updates_vim_label(self) -> None:
        app = self.armed()
        self.assertTrue(app.composer.leader)
        self.assertEqual(app.composer.vim_label, "NORMAL · SPC")

    def test_leader_disarm_restores_vim_label(self) -> None:
        for follower in (Key(ESCAPE), Key(CHAR, "z"), Key(CHAR, "p")):
            with self.subTest(follower=follower):
                app = self.armed()
                app._on_input(follower)
                self.assertFalse(app.composer.leader)
                self.assertEqual(app.composer.vim_label, "NORMAL")

    def test_chip_column_with_leader_label(self) -> None:
        app = self.armed()
        for mode in (MODE_NORMAL, MODE_ACCEPT, MODE_PLAN):
            with self.subTest(mode=mode):
                label = modes_module.editing_label(app.composer.vim_label, mode, DEFAULT_THEME)
                self.assertIn("NORMAL · SPC", line_text(label))
                self.assertEqual(modes_module.chip_column(mode, DEFAULT_THEME, app.composer.vim_label),
                                 line_width(label) + 3)
                self.assertEqual(
                    modes_module.chip_column(mode, DEFAULT_THEME, "NORMAL · SPC")
                    - modes_module.chip_column(mode, DEFAULT_THEME, "NORMAL"), 6)

    def test_info_line_renders_whole_leader_label_without_clipping(self) -> None:
        app = self.armed()
        for width in (20, 40, 80):
            with self.subTest(width=width):
                line = app._info_line(width)
                self.assertIn("NORMAL · SPC", line_text(line))
                self.assertLessEqual(line_width(line), width)



def info_of(app: App) -> str:
    return info_row_of(drawn(app))


class YoloCommandTests(unittest.TestCase):
    """`/yolo` goes through Shift+Tab's per-session call, never `slash.exec`: Hermes runs that in a worker apart from
    the live agent, which then kept asking, and left a flag a later resume turned approvals off by (audit A, 1)."""

    def run_yolo(self, app: App, arg: str = "") -> None:
        type_text(app, f"/yolo {arg}".rstrip())
        app._on_input(Key(ENTER))

    def test_bare_yolo_requires_confirmation_then_turns_approvals_off_and_back_on(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        self.run_yolo(app)
        self.assertEqual(client.calls, [])
        self.assertIsNotNone(app.yolo_confirm_id)
        now[0] += app_module.REPORTING_SLOT_ARM_SECONDS + 0.1
        app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [YOLO_ON_CALL])
        answer(app, client, YOLO_IS_ON)
        self.assertEqual((app.mode, app.yolo_by_tui), (MODE_ACCEPT, True))
        self.assertIn(modes_module.YOLO_ON_NOTICE, notices(app))
        self.run_yolo(app)
        self.assertEqual(client.calls[-1], YOLO_OFF_CALL)
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_NORMAL)  # /yolo leaves plan as it was; only Shift+Tab steps on to plan
        self.assertEqual(notices(app)[-1], modes_module.YOLO_OFF_NOTICE)
        self.assertEqual([method for method, _params in client.calls], ["config.set", "config.set"])  # no slash.exec

    def test_cancelling_yolo_confirmation_sends_nothing(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=False, clock=now)
        self.assertEqual(client.calls, [])
        self.assertEqual(app.mode, MODE_NORMAL)
        self.assertIsNone(app.yolo_confirm_id)
        self.assertIn(modes_module.YOLO_CANCELLED_NOTICE, notices(app))

    def test_escape_switch_disconnect_and_quit_clean_up_yolo_confirmation(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        self.run_yolo(app, "on")
        self.assertIsNotNone(app.yolo_confirm_id)
        now[0] += app_module.REPORTING_SLOT_ARM_SECONDS + 0.1
        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.yolo_confirm_id)
        self.assertEqual(client.calls, [])

        self.run_yolo(app, "on")
        self.assertIsNotNone(app.yolo_confirm_id)
        app._adopt_session({"session_id": "live-2", "info": {}})
        self.assertIsNone(app.yolo_confirm_id)
        now[0] += app_module.REPORTING_SLOT_ARM_SECONDS + 0.1
        app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])

        self.run_yolo(app, "on")
        self.assertIsNotNone(app.yolo_confirm_id)
        app._close_questions_unanswered()
        self.assertIsNone(app.yolo_confirm_id)

        self.run_yolo(app, "on")
        self.assertIsNotNone(app.yolo_confirm_id)
        app._quit("")
        self.assertIsNone(app.yolo_confirm_id)
        self.assertEqual(client.calls, [("session.close", {"session_id": "live-2"})])

    def test_a_yolo_confirmation_waiting_behind_a_question_does_not_open_in_the_next_session(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))
        app._yolo_command("on")  # the open approval owns the keys, so the command is run as the slash dispatch runs it
        self.assertEqual([request.id for request in app.waiting_requests], [app.yolo_confirm_id])
        app._adopt_session({"session_id": "live-2", "info": {}})
        self.assertIsNone(app.yolo_confirm_id)
        self.assertEqual(list(app.waiting_requests), [])
        app._close_slot()  # the old session's approval goes; nothing of the left session may open after it
        self.assertIsNone(app.slot)
        self.assertEqual(client.calls, [])

    def test_yolo_off_keeps_plan_on(self) -> None:
        app, client = in_accept()
        app.plan_mode = True
        self.run_yolo(app, "off")
        self.assertEqual(client.calls, [YOLO_OFF_CALL])
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)

    def test_yolo_on_already_on_an_unknown_word_and_a_call_out_send_nothing(self) -> None:
        app, client = in_accept()
        self.run_yolo(app, "on")
        self.assertEqual(client.calls, [])
        self.assertEqual(notices(app)[-1], modes_module.YOLO_ALREADY_NOTICE.format(state="off"))
        self.run_yolo(app, "maybe")
        self.assertEqual(client.calls, [])
        self.assertEqual(notices(app)[-1], modes_module.YOLO_USAGE_NOTICE.format(arg="maybe"))
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        self.run_yolo(app, "off")
        self.assertEqual((client.calls, notices(app)[-1]), ([], modes_module.YOLO_ALREADY_NOTICE.format(state="on")))
        confirm_yolo(app, arg="on", allow=True, clock=now)
        self.run_yolo(app)
        self.assertEqual(client.calls, [YOLO_ON_CALL])
        self.assertEqual(notices(app)[-1], modes_module.YOLO_WAIT_NOTICE)

    def test_the_tui_turns_off_what_yolo_turned_on_before_it_leaves_the_session(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="", allow=True, clock=now)
        answer(app, client, YOLO_IS_ON)
        app._new_session("")
        answer(app, client, {"session_id": "live-2", "info": {}})
        self.assertIn(YOLO_OFF_CALL, client.calls[1:])  # so a resume does not find approvals off

    def test_a_refused_yolo_says_so_and_shows_accept_off(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="", allow=True, clock=now)
        answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
        self.assertNotIn(modes_module.YOLO_ON_NOTICE, notices(app))
        self.assertTrue(any("did not turn approvals off" in text for text in notices(app, NOTICE_ERROR)))
        self.assertEqual(client.calls[-1], YOLO_OFF_CALL)  # the explicit switch-back


class ReasoningCommandTests(unittest.TestCase):
    """`/reasoning <level>` sets the live session's effort as `/effort` does (audit A, 1); its other forms are Hermes'."""

    def test_a_level_goes_as_config_set_and_says_the_level_set(self) -> None:
        app, client = make_app()
        type_text(app, "/reasoning high")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [effort_call("high")])
        answer(app, client, effort_set("high"))
        self.assertEqual(app.effort, "high")
        self.assertEqual(notices(app), [modes_module.EFFORT_SET_NOTICE.format("high")])

    def test_anything_but_a_level_still_goes_to_hermes_as_typed(self) -> None:
        for typed in ("/reasoning", "/reasoning hide", "/reasoning high --global", "/reasoning reset"):
            with self.subTest(typed=typed):
                app, client = make_app()
                type_text(app, typed)
                app._on_input(Key(ENTER))
                self.assertEqual(client.calls, [("slash.exec", {"command": typed[1:], "session_id": SID})])


class ShiftTabWhileYoloCallOutTests(unittest.TestCase):
    """Presses made while a yolo call is out are counted, shown at once, and applied once it is answered (audit A, 2;
    audit B, 8): never left on accept all when the person pressed past it."""

    def test_a_press_while_yolo_on_call_out_ends_in_plan(self) -> None:
        now = [100.0]
        app, client = make_app(cols=120, clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        self.assertIn("⏵⏵ accept all on…", info_of(app))  # dimmed at once, before Hermes answers
        app._on_input(SHIFT_TAB)
        self.assertIn("⏸ plan mode on…", info_of(app))
        self.assertEqual(client.calls, [YOLO_ON_CALL])  # one call out at a time
        answer(app, client, YOLO_IS_ON)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])  # on its way to plan, not left in accept
        self.assertIn("⏸ plan mode on…", info_of(app))
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)
        self.assertIn("⏸ plan mode on (", info_of(app))
        self.assertNotIn("…", info_of(app).split("  ")[0])

    def test_two_presses_while_yolo_on_call_out_end_in_normal_with_approvals_on(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        for _ in range(2):
            app._on_input(SHIFT_TAB)
        self.assertIn("⏵⏵ accept all off…", info_of(app))
        answer(app, client, YOLO_IS_ON)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual((app.mode, app.approvals_off), (MODE_NORMAL, False))

    def test_presses_from_accept_cycle_plan_and_normal_and_never_re_enter_accept(self) -> None:
        app, client = in_accept()
        app._on_input(SHIFT_TAB)  # off, heading for plan
        for _ in range(2):
            app._on_input(SHIFT_TAB)  # plan → normal → plan (never accept)
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(client.calls, [YOLO_OFF_CALL])
        self.assertEqual(app.mode, MODE_PLAN)

    def test_presses_after_a_call_that_confirms_nothing_are_dropped(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        app._on_input(SHIFT_TAB)
        answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])  # only the switch-back
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])
        self.assertEqual(app.mode, MODE_NORMAL)

    def test_presses_kept_for_an_unanswered_call_are_dropped(self) -> None:
        # Two presses lead back to normal; were that target kept past the expiry, the fresh press's plan would be
        # carried on to normal once its off is answered.
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        for _ in range(2):
            app._on_input(SHIFT_TAB)
        now[0] += 3600
        app._expire_calls()
        app.transcript.blocks.clear()
        self.assertEqual(app.mode, MODE_ACCEPT)  # unanswered: approvals may be off, shown as the TUI's own
        app._on_input(SHIFT_TAB)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])  # exactly one call for the fresh press
        self.assertEqual(app.mode, MODE_PLAN)

    def test_presses_while_the_switch_back_is_out_are_applied_once_it_is_confirmed(self) -> None:
        now = [100.0]
        app, client = make_app(cols=120, clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})  # refused: the switch-back goes
        app._on_input(SHIFT_TAB)
        self.assertIn("⏸ plan mode on…", info_of(app))
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])  # never re-enters accept
        self.assertEqual(app.mode, MODE_PLAN)

    def test_presses_while_a_failed_switch_back_was_out_are_dropped(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        confirm_yolo(app, arg="on", allow=True, clock=now)
        answer(app, client, {"key": "yolo", "value": "1", "scope": "global"})
        app._on_input(SHIFT_TAB)
        answer(app, client, None, {"code": 5001, "message": "boom"})
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL])
        self.assertEqual(app.mode, MODE_ACCEPT)  # approvals may be off: shown, and nothing more is sent
        self.assertNotIn("…", info_of(app))
        # The press made during it (to plan) is gone: a fresh press goes from accept to plan, and nothing after.
        app._on_input(SHIFT_TAB)
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(client.calls, [YOLO_ON_CALL, YOLO_OFF_CALL, YOLO_OFF_CALL])
        self.assertEqual(app.mode, MODE_PLAN)

    def test_a_single_press_from_accept_still_waits_for_hermes_before_the_mode_changes(self) -> None:
        app, client = in_accept()
        app._on_input(SHIFT_TAB)
        self.assertEqual(app.mode, MODE_ACCEPT)  # what Shift+Tab gates on is still the confirmed mode
        answer(app, client, YOLO_IS_OFF)
        self.assertEqual(app.mode, MODE_PLAN)
        self.assertNotIn("…", info_of(app))


class EffortFeedbackTests(unittest.TestCase):
    """A typed `/effort <level>` says the outcome under its echo; Ctrl+T stays footer-only; both show the level asked
    for, dimmed with `…`, until Hermes answers (audit B, 8 and 12)."""

    def test_a_typed_effort_says_the_level_set_and_ctrl_t_says_nothing(self) -> None:
        app, client = make_app()
        type_text(app, "/effort high")
        app._on_input(Key(ENTER))
        self.assertIn("effort high…", info_of(app))
        answer(app, client, effort_set("high"))
        self.assertEqual(notices(app), [modes_module.EFFORT_SET_NOTICE.format("high")])
        self.assertIn("effort high", info_of(app))
        self.assertNotIn("effort high…", info_of(app))
        app._on_input(CTRL_T)
        self.assertIn("effort xhigh…", info_of(app))
        answer(app, client, effort_set("xhigh"))
        self.assertEqual(notices(app), [modes_module.EFFORT_SET_NOTICE.format("high")])

    def test_an_unanswered_effort_stops_showing_as_asked_for(self) -> None:
        for typed in (True, False):
            with self.subTest(typed=typed):
                now = [100.0]
                app, client = make_app(clock=lambda: now[0])
                app.effort = "medium"
                if typed:
                    type_text(app, "/effort high")
                    app._on_input(Key(ENTER))
                else:
                    app._on_input(CTRL_T)
                asked = client.calls[-1][1]["value"]
                self.assertIn(f"effort {asked}…", info_of(app))
                now[0] += 3600
                app._expire_calls()
                self.assertEqual(app.effort_asked, "")
                self.assertIn("effort medium", info_of(app))
                self.assertNotIn("…", info_of(app))
                seconds = app_module.CALL_ANSWER_SECONDS_BY_METHOD.get("config.set", app_module.CALL_ANSWER_SECONDS)
                self.assertEqual(notices(app), [app_module.CALL_EXPIRED_NOTICE.format(method="config.set",
                                                                                      seconds=seconds)])

    def test_an_expiry_leaves_a_newer_level_asked_for(self) -> None:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0])
        app.effort = "low"
        app._on_input(CTRL_T)  # medium
        now[0] += 3600
        app._on_input(CTRL_T)  # high, asked after the first went out
        app._expire_calls()  # only the first has run out
        self.assertEqual(app.effort_asked, "high")
        self.assertIn("effort high…", info_of(app))

    def test_a_refused_typed_effort_says_only_the_refusal(self) -> None:
        app, client = make_app()
        type_text(app, "/effort high")
        app._on_input(Key(ENTER))
        answer(app, client, None, {"code": 4002, "message": "unknown reasoning value: high"})
        (said,) = notices(app)
        self.assertIn("did not set the reasoning effort to high", said)
        self.assertNotIn("…", info_of(app))


class InfoLineKeepsTheModelTests(unittest.TestCase):
    """At 120 columns a mode label used to leave no model on the line (audit B, 9): the context goes first."""

    MODEL = "deepseek/deepseek-v4.1-flash-ultrafast"

    def test_the_model_stays_beside_either_mode_label(self) -> None:
        for mode in (MODE_NORMAL, MODE_ACCEPT, MODE_PLAN, MODE_ACCEPT_PLAN):
            with self.subTest(mode=mode):
                app, _client = make_app(cols=120)
                app.model, app.effort = self.MODEL, "default"
                app._take_usage({"context_used": 100, "context_max": 128_000, "context_percent": 0})
                show_mode(app, mode)
                app.yolo_by_tui = app.approvals_off
                self.assertIn("v4.1-flash-ultrafast", info_of(app))

    def test_80_cols_retains_warning_model_context_and_effort_with_long_inputs(self) -> None:
        for mode in (MODE_ACCEPT, MODE_ACCEPT_PLAN):
            with self.subTest(mode=mode):
                app, _client = make_app(cols=80)
                app.model = self.MODEL
                app.effort = "high"
                app.branch = "feature/really-long-branch-name-that-should-yield"
                app._take_usage({"context_used": 64_000, "context_max": 128_000, "context_percent": 50})
                show_mode(app, mode)
                app.yolo_by_tui = True
                line = info_of(app)
                self.assertIn("⏵⏵ accept", line)
                self.assertIn("50%", line)
                self.assertIn("high", line)
                self.assertIn("v4.1-flash", line)

    def test_widths_40_60_80_120_ansi_and_no_color_and_smaller_widths_expose_detail(self) -> None:
        import re

        for no_color in (False, True):
            env = {"NO_COLOR": "1"} if no_color else {}
            for cols in (40, 60, 80, 120):
                with self.subTest(cols=cols, no_color=no_color):
                    app, _client = make_app(cols=cols, environ=env)
                    app.model = self.MODEL
                    app.effort = "high"
                    app._take_usage({"context_used": 64_000, "context_max": 128_000, "context_percent": 50})
                    show_mode(app, MODE_ACCEPT)
                    app.yolo_by_tui = True
                    line = info_of(app)
                    self.assertLessEqual(modes_module.cell_width(line), cols)
                    self.assertIn("⏵⏵ accept", line)
                    app._render()
                    raw = "".join(app.terminal.writes)  # type: ignore[attr-defined]
                    if no_color:
                        self.assertIsNone(re.search(r"\x1b\[(?:3|4|9|10)\d", raw), raw)
                    else:
                        self.assertIsNotNone(re.search(r"\x1b\[(?:3|4|9|10)\d", raw), raw)
                    if cols in (40, 60):
                        type_text(app, "/help")
                        app._on_input(Key(ENTER))
                        help_text = re.sub(r"\s*\n┃?\s*", "", "\n".join(drawn(app)))
                        self.assertIn("v4.1-flash-ultrafast", help_text)
                        self.assertIn("50%", help_text)
                        self.assertIn("high", help_text)


if __name__ == "__main__":
    unittest.main()

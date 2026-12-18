"""The turn's state as OSC 7501 Program Status, for herdr-core (the Herdr app's terminal core).

herdr-core counts a pane as an agent only from OSC 7501 reports, and Herdr
rings and posts its notice when one says `done` while the person looks
elsewhere. Where herdr-core runs the pane (`HC_TERMINAL_ID`), or anywhere with
`OMH_TUI_PROGRAM_STATUS=1`, the TUI says `working` once as its title's state
turns running, `blocked` with what an open request waits on, and `done` once
either ends, never per frame; idle before any report says nothing. The way out
and a stop write `state=clear` once something was said. `=0`, and every other
terminal, get nothing.
"""

from __future__ import annotations

import unittest
from unittest import mock

from omh.tui import app as app_module
from omh.tui.app import program_status_sequence, program_status_understood
from omh.tui.gateway import ServerRequest
from test_tui_modes import drawn, make_app

HERDR_CORE = {"HC_TERMINAL_ID": "t7"}
WORKING = "\x1b]7501;state=working:app=omh\x1b\\"
DONE = "\x1b]7501;state=done:app=omh\x1b\\"
CLEAR = "\x1b]7501;state=clear\x1b\\"
REPORT = "\x1b]7501;"
APPROVAL = ServerRequest("srq-1", "approval", {"command": "rm -rf ./x", "description": "recursive delete"})
CLARIFY = ServerRequest("srq-2", "clarify", {"questions": [{"qid": "q1", "question": "Which?", "choices": ["a", "b"]}]})
SECRET = ServerRequest("srq-3", "secret", {"env_var": "TOKEN"})


def writes(app) -> str:
    return "".join(app.terminal.writes)


def blocked(kind: str) -> str:
    return f"\x1b]7501;state=blocked:app=omh:kind={kind}\x1b\\"


class SequenceTests(unittest.TestCase):
    def test_the_exact_bytes(self) -> None:
        self.assertEqual(program_status_sequence("working"), WORKING)
        self.assertEqual(program_status_sequence("done"), DONE)
        self.assertEqual(program_status_sequence("blocked", "permission"), blocked("permission"))
        self.assertEqual(program_status_sequence("done", "question"), DONE)  # a kind belongs to blocked only

    def test_who_gets_it(self) -> None:
        self.assertTrue(program_status_understood(HERDR_CORE))
        self.assertTrue(program_status_understood({"OMH_TUI_PROGRAM_STATUS": "1"}))
        self.assertFalse(program_status_understood({**HERDR_CORE, "OMH_TUI_PROGRAM_STATUS": "0"}))
        for environ in ({}, {"HC_TERMINAL_ID": ""}, {"TERM_PROGRAM": "ghostty"}, {"HERDR_ENV": "1", "HERDR_PANE_ID": "p1"}):
            with self.subTest(environ=environ):
                self.assertFalse(program_status_understood(environ))


class ReportTests(unittest.TestCase):
    def test_working_and_done_are_written_once_per_change(self) -> None:
        app, _client = make_app(environ=HERDR_CORE)
        drawn(app)
        drawn(app)
        self.assertNotIn(REPORT, writes(app))  # idle from the start: no turn to call finished
        app.turn_pending = True
        for _frame in range(3):
            drawn(app)
        app.turn_pending = False
        for _frame in range(3):
            drawn(app)
        self.assertEqual(writes(app).count(WORKING), 1)
        self.assertEqual(writes(app).count(DONE), 1)
        self.assertLess(writes(app).index(WORKING), writes(app).index(DONE))
        app.turn_pending = True
        drawn(app)
        self.assertEqual(writes(app).count(WORKING), 2)

    def test_a_request_says_what_it_waits_on_and_its_answer_ends_it(self) -> None:
        for request, kind in ((APPROVAL, "permission"), (CLARIFY, "question"), (SECRET, "auth")):
            with self.subTest(method=request.method):
                app, _client = make_app(busy=True, environ=HERDR_CORE)
                drawn(app)
                app._on_server_request(request)
                drawn(app)
                drawn(app)
                self.assertEqual(writes(app).count(blocked(kind)), 1)
                app.slot = None
                app.turn_pending = False
                drawn(app)
                self.assertEqual(writes(app).count(DONE), 1)
                self.assertLess(writes(app).index(blocked(kind)), writes(app).index(DONE))

    def test_the_way_out_clears_what_was_said(self) -> None:
        app, _client = make_app(busy=True, environ=HERDR_CORE)
        drawn(app)
        app._shutdown()
        self.assertEqual(writes(app).count(CLEAR), 1)
        self.assertLess(writes(app).index(WORKING), writes(app).index(CLEAR))

    def test_the_way_out_says_nothing_when_nothing_was_said(self) -> None:
        app, _client = make_app(environ=HERDR_CORE)
        drawn(app)
        app._shutdown()
        self.assertNotIn(REPORT, writes(app))

    def test_a_stop_clears_and_the_next_turn_reports_again(self) -> None:
        app, _client = make_app(busy=True, environ=HERDR_CORE)
        drawn(app)
        app.terminal.suspend = lambda: None  # type: ignore[method-assign]
        app.terminal.query_cursor_row = lambda: (b"", 1)  # type: ignore[method-assign]
        with mock.patch.object(app_module.signal, "SIGTSTP", 20, create=True):
            app._suspend()
        self.assertEqual(writes(app).count(CLEAR), 1)
        app.turn_pending = False
        drawn(app)
        self.assertNotIn(DONE, writes(app))  # nothing reported since the clear: no turn to call finished
        app.turn_pending = True
        drawn(app)
        self.assertEqual(writes(app).count(WORKING), 2)

    def test_elsewhere_and_held_off_get_nothing(self) -> None:
        for environ in ({}, {"TERM_PROGRAM": "ghostty"}, {**HERDR_CORE, "OMH_TUI_PROGRAM_STATUS": "0"}):
            with self.subTest(environ=environ):
                app, _client = make_app(busy=True, environ=environ)
                drawn(app)
                app._on_server_request(APPROVAL)
                drawn(app)
                app.slot = None
                app.turn_pending = False
                drawn(app)
                app._shutdown()
                self.assertNotIn(REPORT, writes(app))

    def test_asked_for_anywhere(self) -> None:
        app, _client = make_app(busy=True, environ={"OMH_TUI_PROGRAM_STATUS": "1"})
        drawn(app)
        app.turn_pending = False
        drawn(app)
        self.assertEqual(writes(app).count(WORKING), 1)
        self.assertEqual(writes(app).count(DONE), 1)


if __name__ == "__main__":
    unittest.main()

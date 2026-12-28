"""A resumed session with work left goes on by itself in the OMH TUI.

`omh --resume <id>` (the launch's `session.resume`) and `/resume` or the
session picker (`_on_session_resumed`) open a stored session. When the turn
it left was one Hermes interrupted itself, as the TUI that saw it end wrote
under the OMH home (`turn_ends`), or when the session holds an open dag-ulw
run a turn would move with no node running (`dag_open_run_nudge.waiting_run`),
the TUI says why and sends `continue` after `AUTO_CONTINUE_SECONDS`, the way
#2557 goes on with a turn Hermes interrupted while it watched. Never for the
person's own stop, a session with a turn running, one Hermes resubmits itself
(`auto_continue`), a draft or an open question. The last class reads a real
run record in a temporary home over a recording client: no gateway runs.
"""

from __future__ import annotations

import tempfile
import time
import unittest
from contextlib import nullcontext
from itertools import count
from pathlib import Path
from unittest import mock

from _delegation_state import PARENT, homes
from _platform_support import requires_enforced_file_lock, requires_posix_permissions
from test_capability_toggles import save_while_another_saves
from test_dag_open_run_nudge import stored
from test_dag_tool import node
from test_local_store_locking import disk_fails
from test_tui_app import FakePoller, ScriptedTerminal
from test_tui_choice_ui import drawn
from test_tui_gateway_recovery import HERMES_STOPPED, sent, streaming, wait_out
from test_tui_modes import SID, RecordingClient, answer, make_app, notices, type_text
from omh.plugin_bundle.omh.dag_open_run_nudge import RESUMABLE_REASONS, waiting_run
from omh.system import local_store
from omh.system.local_store import file_lock
from omh.tui import turn_ends
from omh.tui.app import (
    AUTO_CONTINUE_ESCAPED,
    AUTO_CONTINUE_HELD_NOTICE,
    AUTO_CONTINUE_LIMIT,
    AUTO_CONTINUE_SECONDS,
    RESUME_CONTINUE_NOTICE,
    RESUME_WHY_INTERRUPTED,
    App,
    resume_run_why,
)
from omh.tui.gateway import Event, ServerRequest
from omh.tui.keys import ENTER, ESCAPE, Key
from omh.tui.turn_ends import (
    MAX_SESSIONS,
    TURN_DONE,
    TURN_INTERRUPTED,
    TURN_OPEN,
    TURN_STOPPED,
    read_turn_end,
    record_turn_end,
    turn_ends_path,
)

STORED = "20261105_010101_resumed"


def resuming(why: str) -> str:
    return RESUME_CONTINUE_NOTICE.format(why=why, seconds=f"{AUTO_CONTINUE_SECONDS:g}")


class ResumeClient(RecordingClient):
    """Answers the launch's blocking `session.resume` with `resumed`."""

    def __init__(self, resumed: dict) -> None:
        super().__init__()
        self.resumed = resumed

    def call(self, method: str, params: dict, timeout: float = 30.0, cancel: object = None) -> dict:
        self.calls.append((method, params))
        return self.resumed


def answered(stored_id: str = STORED, **extra: object) -> dict:
    return {"session_id": SID, "stored_session_id": stored_id, "info": {"model": "m", "cwd": "/p"}, "messages": [
        {"role": "user", "text": "build the feature"}, {"role": "tool", "name": "terminal", "context": "make"}],
        **extra}


def launched(omh_home: Path, *, run: tuple[str, str, list[str]] | None = None, stored_id: str = STORED,
             hermes_home: str = "/no/hermes", **extra: object) -> tuple[App, ResumeClient, list[float]]:
    """`omh --resume <stored_id>` on the test's clock; `run` is what the dag-ulw read finds (None: nothing)."""
    now = [100.0]
    client = ResumeClient(answered(stored_id, **extra))
    environ = {"OMH_HOME": str(omh_home), "HERMES_HOME": hermes_home, "HERMES_TUI_RESUME": stored_id,
               "OMH_TUI_WALLPAPER": "0", "OMH_TUI_UPDATE_CHECK": "0"}
    app = App(ScriptedTerminal(24, 80), client, environ, poller=FakePoller(), clock=lambda: now[0])  # type: ignore[arg-type]
    app.read_waiting_run = lambda _omh, _hermes, _session: run  # type: ignore[method-assign]
    app.startup()
    return app, client, now


class Home(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / ".omh"
        ticks = count(100.0)  # one clock for every window; a coarse one can give a stop and the next prompt one time
        self.wall_clock = lambda: next(ticks)


class LaunchResumeTests(Home):
    """`omh --resume <id>`. Mutation: drop a guard in `_resume_evidence` or `_offer_resume_continue`."""

    def test_a_session_whose_turn_hermes_interrupted_goes_on(self) -> None:
        record_turn_end(self.home, STORED, TURN_INTERRUPTED, 1.0)
        app, client, now = launched(self.home)
        self.assertIn(resuming(RESUME_WHY_INTERRUPTED), notices(app))
        wait_out(app, now, AUTO_CONTINUE_SECONDS - 0.5)
        self.assertEqual(sent(client), [])
        wait_out(app, now, 0.5)
        self.assertEqual(sent(client), ["continue"])
        self.assertEqual(client.named("prompt.submit")[0]["session_id"], SID)

    def test_an_open_dag_run_goes_on_after_a_turn_that_completed(self) -> None:
        record_turn_end(self.home, STORED, TURN_DONE, 1.0)  # a run's parent turn ends while the run waits
        app, client, now = launched(self.home, run=("ready_idle", "feat", ["a", "b", "c"]))
        self.assertIn(resuming("DAG run feat has 3 ready nodes"), notices(app))
        wait_out(app, now)
        self.assertEqual(sent(client), ["continue"])

    def test_a_session_no_tui_recorded_goes_on_for_its_open_run(self) -> None:
        app, client, now = launched(self.home, run=("lost", "feat", ["a"]))
        self.assertIn(resuming("DAG run feat has 1 node a restart ended"), notices(app))
        wait_out(app, now)
        self.assertEqual(sent(client), ["continue"])

    def test_the_persons_stop_is_never_resumed_even_with_an_open_run(self) -> None:
        record_turn_end(self.home, STORED, TURN_STOPPED, 1.0)
        app, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
        self.assertFalse([line for line in notices(app) if line.startswith("Resuming")])
        wait_out(app, now)
        self.assertEqual(sent(client), [])

    @requires_enforced_file_lock
    def test_a_stop_outlives_another_sessions_turn_end_in_the_same_moment(self) -> None:
        """Mutation: read turn-ends.json before the lock: the stopped session sends `continue`."""
        record_turn_end(self.home, STORED, TURN_OPEN, 1.0)
        save_while_another_saves(lambda: record_turn_end(self.home, "another", TURN_DONE, 2.0),
                                 lambda: record_turn_end(self.home, STORED, TURN_STOPPED, 2.0))
        app, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
        wait_out(app, now)
        self.assertEqual(sent(client), [])
        self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)
        self.assertEqual(read_turn_end(self.home, "another"), TURN_DONE)

    @requires_enforced_file_lock
    def test_a_stop_outlives_an_older_write_of_its_own_session(self) -> None:
        """Mutation: drop every stop kept beside the record once an end is written: the stop is gone and it goes on."""
        write = local_store.atomic_write_json
        for before in (0, 2):
            with self.subTest(before=before), mock.patch.object(self, "home", self.home / str(before)):
                for _ in range(before):
                    with file_lock(turn_ends_path(self.home)):
                        record_turn_end(self.home, STORED, TURN_STOPPED, 0.5)

                def stopped_right_after(path, value, **kwargs):
                    write(path, value, **kwargs)  # the record says open; its writer still holds the lock
                    self.assertTrue(record_turn_end(self.home, STORED, TURN_STOPPED, 2.0))

                with mock.patch.object(local_store, "atomic_write_json", stopped_right_after):
                    record_turn_end(self.home, STORED, TURN_OPEN, 1.0, 1.0)
                app, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
                wait_out(app, now)
                self.assertEqual((sent(client), len(list(self.home.rglob("stopped-*")))), ([], 1))

    def test_a_stop_outlives_an_end_that_waited_for_it(self) -> None:
        """Mutation: write every end over the stop it finds: a turn that began before the stop starts the session again."""
        record_turn_end(self.home, STORED, TURN_STOPPED, 2.0)
        self.assertTrue(record_turn_end(self.home, STORED, TURN_OPEN, 1.0))  # it began first and got the lock second
        app, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
        wait_out(app, now)
        self.assertEqual(sent(client), [])
        for sent_at, end in ((2.0, TURN_STOPPED), (2.5, TURN_OPEN)):  # a prompt of the same tick, and a later one
            record_turn_end(self.home, STORED, TURN_OPEN, 3.0, sent_at)
            self.assertEqual(read_turn_end(self.home, STORED), end)

    @requires_enforced_file_lock
    def test_a_stop_kept_beside_the_record_outlives_an_older_end(self) -> None:
        """Mutation: drop every stop beside the record that was there before the write, whatever its time."""
        record_turn_end(self.home, STORED, TURN_OPEN, 1.0)
        with file_lock(turn_ends_path(self.home)):
            self.assertTrue(record_turn_end(self.home, STORED, TURN_STOPPED, 2.0))
        for at in (1.0, 2.0):  # it began before the stop, or in the same tick of the clock
            self.assertTrue(record_turn_end(self.home, STORED, TURN_INTERRUPTED, at))
            self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)
        self.assertTrue(record_turn_end(self.home, STORED, TURN_OPEN, 3.0, 2.5))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_OPEN)

    @requires_enforced_file_lock
    def test_a_stop_that_moves_into_the_record_while_a_resume_looks_is_seen(self) -> None:
        """Mutation: read the record before the stops beside it: the stop is in neither, and the session goes on."""
        for place in ("read_json_object_result", "_own_stops"):
            for moved in ("before", "after"):
                with self.subTest(place=place, moved=moved), mock.patch.object(self, "home", self.home / place / moved):
                    record_turn_end(self.home, STORED, TURN_OPEN, 1.0)
                    with file_lock(turn_ends_path(self.home)):
                        self.assertTrue(record_turn_end(self.home, STORED, TURN_STOPPED, 2.0))
                    read, waiting = getattr(turn_ends, place), [True]

                    def look(*args):
                        found = read(*args) if moved == "after" else None
                        if waiting:
                            waiting.clear()
                            self.assertTrue(record_turn_end(self.home, STORED, TURN_STOPPED, 3.0))  # Hermes says it stopped
                        return found if moved == "after" else read(*args)

                    with mock.patch.object(turn_ends, place, look):
                        app, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
                        wait_out(app, now)
                    self.assertEqual(sent(client), [])

    def test_a_stop_in_the_record_outlives_an_end_of_the_same_tick(self) -> None:
        record_turn_end(self.home, STORED, TURN_STOPPED, 2.0)
        self.assertTrue(record_turn_end(self.home, STORED, TURN_INTERRUPTED, 2.0))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)

    @requires_posix_permissions
    def test_a_folder_that_cannot_be_reached_may_hold_a_stop(self) -> None:
        """Mutation: ask `exists()`, which says no where it may not look."""
        self.assertIsNone(read_turn_end(self.home, STORED))
        with mock.patch.object(local_store, "_acquire_os_file_lock", side_effect=local_store.FileLockTimeout("held")):
            self.assertTrue(record_turn_end(self.home, STORED, TURN_STOPPED, 1.0))
        self.addCleanup(self.home.chmod, 0o700)
        self.home.chmod(0o600)
        self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)

    def test_a_folder_that_cannot_be_listed_may_hold_a_stop(self) -> None:
        """Mutation: take a failed listing for an empty one."""
        record_turn_end(self.home, STORED, TURN_OPEN, 1.0)
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError):
            self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)

    def test_nothing_left_is_never_resumed(self) -> None:
        for end in (TURN_DONE, TURN_OPEN, None):
            with self.subTest(end=end):
                home = self.home / str(end)
                if end is not None:
                    record_turn_end(home, STORED, end, 1.0)
                app, client, now = launched(home)
                self.assertIsNone(app.auto_continue)
                wait_out(app, now)
                self.assertEqual(sent(client), [])

    def test_a_turn_running_is_never_resumed(self) -> None:
        # Its own turn still going, or another client's: either way the session is busy and the TUI attaches only.
        record_turn_end(self.home, STORED, TURN_INTERRUPTED, 1.0)
        app, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]), running=True)
        self.assertIsNone(app.auto_continue)
        wait_out(app, now)
        self.assertEqual(sent(client), [])

    def test_a_turn_hermes_resubmits_itself_is_not_resumed_twice(self) -> None:
        record_turn_end(self.home, STORED, TURN_INTERRUPTED, 1.0)
        app, client, now = launched(self.home, auto_continue={"scheduled": True})
        self.assertIsNone(app.auto_continue)
        wait_out(app, now)
        self.assertEqual(sent(client), [])

    def test_esc_in_the_wait_cancels_it(self) -> None:
        record_turn_end(self.home, STORED, TURN_INTERRUPTED, 1.0)
        app, client, now = launched(self.home)
        app._on_input(Key(ESCAPE))
        self.assertEqual(notices(app)[-1], AUTO_CONTINUE_HELD_NOTICE.format(why=AUTO_CONTINUE_ESCAPED))
        wait_out(app, now)
        self.assertEqual(sent(client), [])

    def test_an_open_question_holds_it_without_a_row(self) -> None:
        record_turn_end(self.home, STORED, TURN_INTERRUPTED, 1.0)
        open_request = {"id": "srq-1", "method": "approval", "params": {"command": "rm -rf ./x"}}
        app, client, now = launched(self.home, open_requests=[open_request])
        self.assertIsNotNone(app.slot)  # Hermes asks the person something: that is theirs to answer first
        self.assertIsNone(app.auto_continue)
        self.assertFalse([line for line in notices(app) if line.startswith("Resuming")])
        wait_out(app, now)
        self.assertEqual(sent(client), [])

    def test_past_the_limit_it_is_not_resumed(self) -> None:
        record_turn_end(self.home, STORED, TURN_INTERRUPTED, 1.0)
        app, _client, _now = launched(self.home)
        app.auto_continue = None
        app.auto_continues = AUTO_CONTINUE_LIMIT
        app._offer_resume_continue(answered())
        self.assertIsNone(app.auto_continue)

    def test_a_draft_typed_in_the_wait_holds_it(self) -> None:
        record_turn_end(self.home, STORED, TURN_INTERRUPTED, 1.0)
        app, client, now = launched(self.home)
        type_text(app, "wait")
        wait_out(app, now)
        self.assertEqual(sent(client), [])
        self.assertEqual(app.composer.text, "wait")


class SwitchResumeTests(Home):
    """`/sessions <id>` (and `/resume`, the picker): the same, once the session it opened is drawn."""

    def switched(self, **extra: object) -> tuple[App, RecordingClient, list[float]]:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0], environ={"OMH_HOME": str(self.home), "HERMES_HOME": "/h"})
        app.stored_id = "stored-before"
        app.read_waiting_run = lambda _omh, _hermes, _session: extra.pop("run", None)  # type: ignore[method-assign]
        type_text(app, f"/sessions {STORED}")
        app._on_input(Key(ENTER))
        answer(app, client, {**answered(), "session_id": "live-3", **extra})
        self.assertEqual(app.stored_id, STORED)
        return app, client, now

    def test_a_switch_to_a_session_hermes_interrupted_goes_on(self) -> None:
        record_turn_end(self.home, STORED, TURN_INTERRUPTED, 1.0)
        app, client, now = self.switched()
        self.assertIn(resuming(RESUME_WHY_INTERRUPTED), notices(app))
        wait_out(app, now)
        self.assertEqual(sent(client), ["continue"])
        self.assertEqual(client.named("prompt.submit")[0]["session_id"], "live-3")

    def test_a_switch_to_a_session_with_an_open_run_goes_on(self) -> None:
        app, client, now = self.switched(run=("parked_due", "feat", ["a"]))
        self.assertIn(resuming("DAG run feat has 1 parked node due"), notices(app))
        wait_out(app, now)
        self.assertEqual(sent(client), ["continue"])

    def test_a_switch_to_a_session_the_person_stopped_does_not(self) -> None:
        record_turn_end(self.home, STORED, TURN_STOPPED, 1.0)
        app, client, now = self.switched(run=("ready_idle", "feat", ["a"]))
        wait_out(app, now)
        self.assertEqual(sent(client), [])


class TurnEndRecordTests(Home):
    """What the TUI writes as each turn of the live session ends. Mutation: write the wrong end, or none."""

    def app(self) -> tuple[App, RecordingClient, list[float]]:
        now = [100.0]
        app, client = make_app(clock=lambda: now[0], wall_clock=self.wall_clock, environ={"OMH_HOME": str(self.home)})
        app.stored_id = STORED
        return app, client, now

    def test_a_turn_started_is_open_until_its_end_is_seen(self) -> None:
        app, _client, _now = self.app()
        streaming(app, ours=True)
        self.assertEqual(read_turn_end(self.home, STORED), TURN_OPEN)

    def test_hermes_interrupting_a_turn_this_tui_sent_is_kept(self) -> None:
        app, _client, _now = self.app()
        streaming(app, ours=True)
        app._on_event(Event("message.complete", SID, dict(HERMES_STOPPED)))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_INTERRUPTED)

    def test_another_clients_interrupted_turn_is_not_kept_as_one(self) -> None:
        app, _client, _now = self.app()
        streaming(app)
        app._on_event(Event("message.complete", SID, dict(HERMES_STOPPED)))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_DONE)

    def test_an_interrupt_with_an_error_is_not_kept_as_one(self) -> None:
        app, _client, _now = self.app()
        streaming(app, ours=True)
        app._on_event(Event("message.complete", SID, {**HERMES_STOPPED, "error": "provider down"}))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_DONE)

    def test_a_completed_turn_is_done(self) -> None:
        app, _client, _now = self.app()
        streaming(app, ours=True)
        app._on_event(Event("message.complete", SID, {"text": "done", "status": "complete"}))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_DONE)

    def test_the_persons_esc_is_kept_as_they_press_it(self) -> None:
        app, _client, _now = self.app()
        streaming(app, ours=True)
        app._on_input(Key(ESCAPE))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)  # before Hermes ends it: the TUI may quit
        app._on_event(Event("message.complete", SID, dict(HERMES_STOPPED)))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)

    def test_the_persons_stop_command_is_kept_as_they_send_it(self) -> None:
        app, _client, _now = self.app()
        streaming(app, ours=True)
        type_text(app, "/stop")
        app._on_input(Key(ENTER))
        self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)

    @requires_enforced_file_lock
    def test_a_stop_over_a_held_record_goes_out_at_once_and_holds_after_a_restart(self) -> None:
        """Mutation: wait for the shared record on a stop, or keep the stop only there."""
        def esc(app):
            app._on_input(Key(ESCAPE))

        def command(app):
            type_text(app, "/stop")
            app._on_input(Key(ENTER))

        for number, (stop, method) in enumerate(((esc, "session.interrupt"), (command, "slash.exec"))):
            with self.subTest(method=method), mock.patch.object(self, "home", self.home / str(number)):
                app, client, _now = self.app()
                streaming(app, ours=True)
                with (file_lock(turn_ends_path(self.home)),
                      mock.patch.object(local_store.time, "sleep", side_effect=AssertionError("the stop waits"))):
                    stop(app)
                self.assertEqual(len(client.named(method)), 1)
                resumed, other, now = launched(self.home, run=("ready_idle", "feat", ["a"]))  # it quit before the end
                wait_out(resumed, now)
                self.assertEqual(sent(other), [])
                app._on_event(Event("message.complete", SID, dict(HERMES_STOPPED)))
                app._send_prompt("go on")
                answer(app, client, {"status": "streaming"})
                streaming(app)  # a new turn: the stop is over
                app._on_event(Event("message.complete", SID, {"text": "done", "status": "complete"}))
                self.assertEqual(read_turn_end(self.home, STORED), TURN_DONE)
                self.assertEqual([path.name for path in turn_ends_path(self.home).parent.glob("*stopped*")], [])

    def test_a_stop_holds_when_the_tui_dies_right_after_sending_it(self) -> None:
        """Mutation: send the interrupt first and keep the stop after it."""
        def esc(app, now):
            app._on_input(Key(ESCAPE))

        def command(app, now):
            type_text(app, "/stop")
            app._on_input(Key(ENTER))

        def deny(app, now):
            app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))
            now[0] += 60.0
            app._on_input(Key(ESCAPE))

        stops = {"esc": (esc, "session.interrupt"), "stop": (command, "slash.exec"), "deny": (deny, "session.interrupt")}
        for name, (stop, method) in stops.items():
            with self.subTest(stop=name), mock.patch.object(self, "home", self.home / name):
                app, client, now = self.app()
                streaming(app, ours=True)
                send = client.request

                def send_and_die(asked, params):
                    number = send(asked, params)
                    if asked == method:
                        raise KeyboardInterrupt
                    return number

                with mock.patch.object(client, "request", send_and_die), self.assertRaises(KeyboardInterrupt):
                    stop(app, now)
                resumed, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
                wait_out(resumed, now)
                self.assertEqual(sent(client), [])

    @requires_enforced_file_lock
    def test_a_stop_stands_whatever_another_window_tells_late(self) -> None:
        """Mutations: let any start later on the clock take the stop back, or one whose turn has another id."""
        end, done = (Event("message.complete", SID, told) for told in (dict(HERMES_STOPPED), {"text": "done", "status": "complete"}))
        for beside in (False, True):
            for named in (True, False):  # an older Hermes names no turn
                with self.subTest(beside=beside, named=named), mock.patch.object(self, "home", self.home / f"{beside}{named}"):
                    first, second, third = (Event("message.start", SID, {"turn_id": turn} if named else {}) for turn in "abc")
                    (app, _client, _now), (hung, client, _now) = self.app(), self.app()
                    for event in (first, done, second):
                        app._on_event(event)
                    with file_lock(turn_ends_path(self.home)) if beside else nullcontext():
                        app._on_input(Key(ESCAPE))
                    for event in (first, done, second, end, third):  # nothing says that the third is a later turn
                        hung._on_event(event)
                        self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)
                    resumed, other, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
                    wait_out(resumed, now)
                    self.assertEqual(sent(other), [])

                    hung._on_event(done)
                    hung._send_prompt("go on")
                    self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)  # Hermes may refuse it
                    answer(hung, client, {"status": "streaming"})
                    hung._on_event(third)
                    self.assertEqual(read_turn_end(self.home, STORED), TURN_OPEN)
                    hung._on_event(done)
                    self.assertEqual(read_turn_end(self.home, STORED), TURN_DONE)

    def test_a_prompt_that_started_no_turn_after_the_stop_does_not_end_it(self) -> None:
        """Mutations: end the stop with the prompt itself, with one refused, or with one sent before the stop."""
        start, done = Event("message.start", SID, {}), Event("message.complete", SID, {"text": "done", "status": "complete"})
        for name in ("sent before", "refused", "another session"):
            with self.subTest(name), mock.patch.object(self, "home", self.home / name):
                app, client, _now = self.app()
                if name == "sent before":
                    app._send_prompt("go on")
                    app._on_input(Key(ESCAPE))
                else:
                    streaming(app, ours=True)
                    app._on_input(Key(ESCAPE))
                    app._on_event(done)
                    app._send_prompt("go on")
                    if name == "refused":
                        app._on_submit_error({"message": "no provider"})
                    else:
                        app._adopt_session(answered(running=True))  # its own turn runs, and not this prompt's
                app._on_event(start)
                self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)

    def test_a_stop_ends_when_hermes_took_the_prompt_and_its_turn_started_in_either_order(self) -> None:
        """Mutations: end it at the start before the answer; never look again at an answer that comes after the start;
        leave the prompt's own time out."""
        def start(ticket: str = ""):
            return lambda app, client: app._on_event(Event("message.start", SID, {}, admission_id=ticket))

        def told(status: str, ticket: str = ""):
            return lambda app, client: answer(app, client, {"status": status, **({"admission_id": ticket} if ticket else {})})

        def refused(app, client):
            answer(app, client, error={"message": "no provider"})

        def stop(app, client):
            app._on_input(Key(ESCAPE))

        cases = {  # what comes after the prompt, and how the session stands after each
            "answer, start": ((told("streaming"), TURN_STOPPED), (start(), TURN_OPEN)),
            "start, answer": ((start(), TURN_STOPPED), (told("streaming"), TURN_OPEN)),
            "another start, refusal": ((start(), TURN_STOPPED), (refused, TURN_STOPPED)),
            "refusal, another start": ((refused, TURN_STOPPED), (start(), TURN_STOPPED)),
            "another start, held for later": ((start(), TURN_STOPPED), (told("queued"), TURN_STOPPED)),
            "start, stop again, answer": ((start(), TURN_STOPPED), (stop, TURN_STOPPED), (told("streaming"), TURN_STOPPED)),
            "shared: answer, another start, ours": ((told("queued", "ours"), TURN_STOPPED), (start("other"), TURN_STOPPED), (start("ours"), TURN_OPEN)),
            "shared: another start, answer, ours": ((start("other"), TURN_STOPPED), (told("queued", "ours"), TURN_STOPPED), (start("ours"), TURN_OPEN)),
            "shared: a start of nobody, answer": ((start(), TURN_STOPPED), (told("queued", "ours"), TURN_STOPPED)),
        }
        for name, steps in cases.items():
            with self.subTest(name), mock.patch.object(self, "home", self.home / name.replace(": ", "-").replace(", ", "-")):
                app, client, _now = self.app()
                streaming(app, ours=True)
                app._on_input(Key(ESCAPE))
                app._on_event(Event("message.complete", SID, dict(HERMES_STOPPED)))
                app._send_prompt("go on")
                for number, (step, stands) in enumerate(steps):
                    step(app, client)
                    self.assertEqual(read_turn_end(self.home, STORED), stands, number)
                if stands == TURN_STOPPED:
                    resumed, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
                    wait_out(resumed, now)
                    self.assertEqual(sent(client), [])

    def test_a_disk_that_fails_may_hold_a_stop(self) -> None:
        """Mutation: ask `exists()` first: another session's save starts from nothing, and the stop is gone."""
        record_turn_end(self.home, STORED, TURN_STOPPED, 1.0)
        with disk_fails(turn_ends_path(self.home)):
            self.assertFalse(record_turn_end(self.home, "another", TURN_DONE, 2.0))
            self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)
        self.assertEqual(read_turn_end(self.home, STORED), TURN_STOPPED)

    def test_a_stop_that_cannot_be_kept_is_said_and_still_goes_out(self) -> None:
        """Mutation: drop the answer of `record_turn_end`, or send nothing without it."""
        for typed in ("", "/stop"):
            with self.subTest(typed=typed):
                app, client, _now = self.app()
                streaming(app, ours=True)
                type_text(app, typed)
                with mock.patch("omh.tui.app.record_turn_end", return_value=False):
                    app._on_input(Key(ENTER if typed else ESCAPE))
                self.assertEqual(len(client.named("slash.exec" if typed else "session.interrupt")), 1)
                self.assertIn("The stop could not be saved", " ".join(drawn(app)))

    def test_a_prompt_sent_during_a_turn_is_no_stop_whatever_the_busy_mode(self) -> None:
        app, _client, _now = self.app()
        app._take_settings({"config": {"display": {"busy_input_mode": "interrupt"}}})
        streaming(app, ours=True)
        app._send_prompt("do this instead")
        self.assertEqual(read_turn_end(self.home, STORED), TURN_OPEN)  # it waits in the queue: the turn runs on

    def test_with_no_omh_home_nothing_is_written(self) -> None:
        app, _client = make_app()
        app.stored_id = STORED
        streaming(app, ours=True)
        app._on_event(Event("message.complete", SID, dict(HERMES_STOPPED)))
        self.assertFalse(turn_ends_path(self.home).exists())


class TurnEndsStoreTests(Home):
    def test_the_newest_sessions_are_kept(self) -> None:
        for index in range(MAX_SESSIONS + 3):
            record_turn_end(self.home, f"s{index}", TURN_DONE, float(index))
        self.assertIsNone(read_turn_end(self.home, "s0"))
        self.assertEqual(read_turn_end(self.home, f"s{MAX_SESSIONS + 2}"), TURN_DONE)
        record_turn_end(self.home, "s3", TURN_INTERRUPTED, 0.0)  # rewritten: the newest again
        for index in range(MAX_SESSIONS - 1):
            record_turn_end(self.home, f"t{index}", TURN_DONE, 0.0)
        self.assertEqual(read_turn_end(self.home, "s3"), TURN_INTERRUPTED)

    def test_one_busy_session_does_not_push_the_others_out(self) -> None:
        record_turn_end(self.home, "quiet", TURN_INTERRUPTED, 0.0)
        for index in range(MAX_SESSIONS * 2):
            record_turn_end(self.home, "busy", TURN_OPEN if index % 2 else TURN_DONE, float(index))
        self.assertEqual(read_turn_end(self.home, "quiet"), TURN_INTERRUPTED)
        self.assertEqual(read_turn_end(self.home, "busy"), TURN_OPEN)

    def test_a_record_of_another_shape_reads_as_none(self) -> None:
        path = turn_ends_path(self.home)
        path.parent.mkdir(parents=True)
        for text in ('{"schema_version": "other/v9", "sessions": [{"id": "x", "end": "interrupted"}]}',
                     '{"schema_version": "omh_tui_turn_ends/v1", "sessions": [{"id": "x", "end": "elsewhere"}]}',
                     '{"schema_version": "omh_tui_turn_ends/v1", "sessions": {"x": {"end": "interrupted"}}}'):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                self.assertIsNone(read_turn_end(self.home, "x"))

    def test_a_broken_record_is_left_alone_and_no_session_goes_on_over_it(self) -> None:
        """It may hold a stop. Mutation: read a broken record as an absent one."""
        path = turn_ends_path(self.home)
        path.parent.mkdir(parents=True)
        for broken in ("{,}", "not json", "[]"):
            with self.subTest(broken=broken):
                path.write_text(broken, encoding="utf-8")
                self.assertFalse(record_turn_end(self.home, STORED, TURN_DONE, 0.0))
                self.assertEqual(path.read_text(encoding="utf-8"), broken)
                app, client, now = launched(self.home, run=("ready_idle", "feat", ["a"]))
                wait_out(app, now)
                self.assertEqual(sent(client), [])

    def test_an_unknown_end_or_no_id_is_not_written(self) -> None:
        self.assertFalse(record_turn_end(self.home, STORED, "elsewhere", 0.0))
        self.assertFalse(record_turn_end(self.home, "", TURN_DONE, 0.0))
        self.assertFalse(turn_ends_path(self.home).exists())


class RunWhyTests(unittest.TestCase):
    def test_every_resumable_reason_says_its_run_and_count(self) -> None:
        for reason in RESUMABLE_REASONS:
            with self.subTest(reason=reason):
                said = resume_run_why(reason, "feat", ["a", "b"])
                self.assertIn("DAG run feat", said)
                self.assertIn("2 ", said)
        self.assertEqual(resume_run_why("needs_repair", "feat", ["a"]), "")
        self.assertEqual(resume_run_why("stuck", "feat", ["a"]), "")


class RealRunRecordTests(unittest.TestCase):
    """A headless repro: a stored session whose dag-ulw run has ready nodes nobody handed out, in temporary homes,
    resumed by an OMH TUI over a recording client; the run is read by the real reader, as the TUI reads it."""

    def test_a_resumed_session_with_ready_nodes_goes_on_with_continue(self) -> None:
        moment = time.time()
        with homes() as home:
            stored(home, [node("a"), node("b"), node("c")], moment)
            self.assertEqual(waiting_run(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes),
                                         now=moment), ("ready_idle", "feat", ["a", "b", "c"]))
            now = [100.0]
            client = ResumeClient(answered(PARENT))
            environ = {"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes), "HERMES_TUI_RESUME": PARENT,
                       "OMH_TUI_WALLPAPER": "0", "OMH_TUI_UPDATE_CHECK": "0"}
            app = App(ScriptedTerminal(24, 80), client, environ, poller=FakePoller(), clock=lambda: now[0])  # type: ignore[arg-type]
            app.startup()
            self.assertIn(resuming("DAG run feat has 3 ready nodes"), notices(app))
            wait_out(app, now)
            self.assertEqual(sent(client), ["continue"])

    def test_a_run_that_needs_repair_is_left_to_the_person(self) -> None:
        moment = time.time()
        with homes() as home:
            record = stored(home, [node("a")], moment, out={"a": {}})
            record["nodes"][0]["attempts"][-1].update(settled_at=moment, outcome="failed", reason="tests failed")
            from omh.plugin_bundle.omh import dag_run

            dag_run.write_run(dag_run.record_path(home.omh, PARENT, "feat"), record)
            self.assertEqual(dag_run.run_state(record, dag_run.derive(record, [], moment)), "needs_repair")
            self.assertIsNone(waiting_run(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes),
                                          now=moment))

    def test_no_home_or_no_session_reads_nothing(self) -> None:
        self.assertIsNone(waiting_run(session_id="", omh_home="/o", hermes_home="/h"))
        self.assertIsNone(waiting_run(session_id=PARENT, omh_home="", hermes_home="/h"))
        with homes() as home:
            self.assertIsNone(waiting_run(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes)))


if __name__ == "__main__":
    unittest.main()

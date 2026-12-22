"""One message that names both `/dag` and `/persistent start`: shown in two parts, and started only when asked."""
from __future__ import annotations

import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from _delegation_state import PARENT, homes
from test_dag_repair_budget_and_continuation import _write_settings
from test_tui_gateway_recovery import sent
from test_tui_modes import drawn, make_app, notices, type_text
from test_tui_muscle_memory import send
from test_tui_respawn import crash, crashing
from omh.tui.app import Attachment, CLAIM_OPEN, Rewind
from omh.tui.aura import draft_aura
from omh.tui.keys import DOWN, ENTER, ESCAPE, Key
from omh.tui.mode_split import split_modes

BOTH = "/dag Fix the login /persistent start Get the tests green"
CARD = '{"id":"t_1234abcd","status":"ready"}'


class SplitTests(unittest.TestCase):
    def test_each_command_keeps_its_own_task_in_either_order(self) -> None:
        for text, dag, goal in (
            (BOTH, "/dag Fix the login", "Get the tests green"),
            ("/persistent start 테스트 고쳐줘\n/dag 로그인 고쳐줘", "/dag 로그인 고쳐줘", "테스트 고쳐줘"),
            ("/dag Fix the login, /persistent background Verify the build", "/dag Fix the login", "Verify the build"),
            ("/dag Fix the login, and then /persistent start Verify it", "/dag Fix the login", "Verify it"),
            ("/dag 로그인 고쳐줘 그리고 /persistent start 테스트 고쳐줘", "/dag 로그인 고쳐줘", "테스트 고쳐줘"),
            ("/dag Fix the brand /persistent start Verify it", "/dag Fix the brand", "Verify it"),
        ):
            with self.subTest(text=text):
                split = split_modes(text)
                self.assertEqual((split.dag, split.goal), (dag, goal))

    def test_one_command_or_an_unclear_message_stays_whole(self) -> None:
        for text in ("/dag Fix the login", "/persistent start Fix the login", "/dag Fix a /persistent stop",
                     "/dag Document \"run /persistent start X\" in README", "/dag Fix a `/persistent start b",
                     "/dag Quote this\n> /persistent start Fix b", "/dag Explain “run /persistent start Fix b”",
                     "/dag Fix\n~~~\n/persistent start Fix b\n~~~",
                     "/dag Fix a /dag Fix b /persistent start c", "Then /dag Fix a /persistent start Fix b",
                     "/dag status /persistent start Fix b", "/dag Fix src/persistent start",
                     "Do the login as a dag and the tests as persistent", ""):
            with self.subTest(text=text):
                self.assertIsNone(split_modes(text))

    def test_a_long_run_of_blanks_or_joins_costs_nothing(self) -> None:
        for run in (" " * 5000, "\n" * 5000, " , ;" * 2000, " and" * 2000):
            started = time.perf_counter()
            split = split_modes(f"/dag Fix a{run}b /persistent start Fix c{run}d")
            self.assertLess(time.perf_counter() - started, 2.0)
            self.assertIsNotNone(split)

    def test_each_marker_has_its_own_mode_in_the_draft(self) -> None:
        aura = draft_aura(BOTH)
        self.assertEqual((aura.kind, aura.also.kind), ("dag", "persistent"))
        self.assertEqual([BOTH[slice(*mode.ranges[0])] for mode in (aura, aura.also)], ["/dag", "/persistent start"])
        self.assertIsNone(draft_aura(BOTH, policy="off").also)
        self.assertIsNone(draft_aura("/dag Fix the login").also)


class AskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = home = self.enterContext(homes())
        self.now = [1000.0]
        self.app, self.client = make_app(clock=lambda: self.now[0], wall_clock=lambda: self.now[0], environ={
            "OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)})
        self.app._adopt_stored(PARENT)
        self.enterContext(patch("omh.tui.kanban_actions.shutil.which", return_value="/bin/hermes"))
        self.enterContext(patch("omh.tui.kanban_actions.subprocess.run", side_effect=self.create))
        self.code, self.goals = 0, []
        self.answered = threading.Event()  # Hermes answers only when a test says so
        self.addCleanup(self.answered.set)

    def create(self, argv, **kwargs):
        self.goals.append(kwargs["input"].rsplit("Objective:\n", 1)[1])
        self.answered.wait(5)
        return subprocess.CompletedProcess(argv, self.code, CARD)

    def press(self, *keys: str) -> None:
        self.screen = "\n".join(drawn(self.app))
        self.now[0] += 5.0  # past the moment a new question ignores keys
        for key in keys:
            self.app._on_input(Key(key))
        self.app._take_persistent_background()  # as the loop's next step does

    def receipt(self) -> None:
        self.answered.set()
        self.app.persistent_background[2].exception(timeout=5)
        self.app._take_persistent_background()
        self.assertIsNone(self.app.persistent_background)

    def dags(self) -> list[str]:
        return [call for call in map(str, self.client.calls) if "Fix the login" in call]

    def test_enter_starts_the_background_goal_and_then_the_dag(self) -> None:
        send(self.app, BOTH)
        self.assertIsNotNone(self.app.slot)
        self.assertFalse(self.dags())
        self.press(ENTER)
        for shown in ("DAG, here: Fix the login", "in the background: Get the tests green", "temporary folder",
                      "Start both", "Send as one message", "Keep draft"):
            self.assertIn(shown, self.screen)
        self.assertIsNotNone(self.app.split_waits, "the DAG waits for the receipt")
        self.assertFalse(self.dags())
        self.receipt()
        self.assertEqual(self.goals, ["Get the tests green"])
        self.assertTrue(self.dags())
        self.assertNotIn("/persistent", "".join(self.dags()))
        self.assertEqual(self.app.composer.text, "")

    def test_esc_gives_the_message_back_and_starts_nothing(self) -> None:
        send(self.app, BOTH)
        self.press(ESCAPE)
        self.assertEqual(self.app.composer.text, BOTH)
        self.assertFalse(self.goals or self.dags())

    def test_it_can_still_go_as_one_message(self) -> None:
        send(self.app, BOTH)
        self.press(DOWN, ENTER)
        self.assertFalse(self.goals)
        self.assertIn("/persistent start", "".join(self.dags()))

    def test_a_persistent_command_can_still_go_as_one_message(self) -> None:
        send(self.app, "/persistent start Get the tests green /dag Fix the login")
        self.press(DOWN, ENTER)
        self.assertEqual(self.app.persistent.state, "active")
        self.assertIn("/dag Fix the login", "".join(sent(self.client)))
        self.assertFalse(self.goals)

    def test_an_ordinary_dag_is_never_asked_about(self) -> None:
        send(self.app, "/dag Fix the login")
        self.assertIsNone(self.app.slot)
        self.assertTrue(self.dags())

    def test_an_unconfirmed_receipt_gives_the_message_back(self) -> None:
        self.code = 1
        send(self.app, BOTH)
        self.press(ENTER)
        self.receipt()
        self.assertEqual(self.app.composer.text, BOTH)
        self.assertFalse(self.dags())
        self.assertIn("The DAG was not started", notices(self.app)[-1])

    def test_a_busy_session_refuses_both(self) -> None:
        self.app.goal = object()
        self.app._start_split(split_modes(BOTH), BOTH, ())
        self.assertEqual(self.app.composer.text, BOTH)
        self.assertFalse(self.goals or self.dags())

    def test_another_session_never_gets_the_dag(self) -> None:
        send(self.app, BOTH)
        self.press(ENTER)
        self.app.stored_id = "another"
        self.receipt()
        self.assertFalse(self.dags())
        self.assertEqual(self.app.composer.text, "/dag Fix the login", "sending the goal again would queue it twice")
        self.assertIn("previous session", notices(self.app)[-1])

    def test_a_session_in_use_when_the_receipt_lands_gets_the_dag_back(self) -> None:
        def draft() -> None:
            type_text(self.app, "half")

        def switching() -> None:
            send(self.app, "/new")
            self.assertTrue(self.app._switching())

        def rewind() -> None:
            self.app.rewind = Rewind(row_id=7, ordinal=0, before=())

        def turn() -> None:
            send(self.app, "Another prompt")

        def plan() -> None:
            self.app.plan_mode = True

        for change in (draft, switching, rewind, turn, plan):
            with self.subTest(change=change.__name__):
                self.setUp()
                send(self.app, BOTH)
                self.press(ENTER)
                change()
                self.receipt()
                self.assertEqual(self.goals, ["Get the tests green"])
                self.assertFalse(self.dags() or self.app.switch_held or self.app.queued)
                self.assertTrue(self.app.composer.text.endswith("/dag Fix the login"))
                self.assertIn("this session is in use", " ".join(" ".join(drawn(self.app)).split()))

    def test_the_message_comes_back_when_the_gateway_drops_under_the_question(self) -> None:
        app, old = crashing()[:2]
        app.stored_id = app.stored_id or PARENT
        send(app, BOTH)
        self.assertIsNotNone(app.slot)
        crash(app, old, 1)
        self.assertEqual(app._draft().text, BOTH)

    def test_a_part_that_cannot_run_in_the_background_only_goes_whole(self) -> None:
        def pasted() -> None:
            shown = "/dag Fix the login /persistent start [Pasted text #1]"
            self.app._submit(shown.replace("[Pasted text #1]", "a\nb"), shown, (("[Pasted text #1]", "a\nb"),))

        def image() -> None:
            text = "/dag Fix the login /persistent start Match [Image #1]"
            self.app._submit(text, images=(Attachment("/x.png", "x.png", "", "[Image #1]"),))

        def off() -> None:
            _write_settings(self.home, persistent_mode="off")
            send(self.app, BOTH)

        for ask, why in ((pasted, "has a paste chip"), (image, "cannot take an image"), (off, "Persistent is off")):
            with self.subTest(ask=ask.__name__):
                self.setUp()
                ask()
                self.press(ESCAPE)
                self.assertIn(why, self.screen)
                self.assertNotIn("Start both", self.screen)
                self.assertIn("Send as one message", self.screen)
                self.assertEqual(bool(self.app.composer.pastes), ask is pasted, "a chip comes back as a chip")
                self.assertTrue(self.app.composer.text.startswith("/dag Fix the login /persistent start"))
                self.assertFalse(self.goals or self.dags())

    def test_a_persistent_command_first_is_never_offered_a_choice_that_fails(self) -> None:
        text = "/persistent start Get the tests green /dag Match [Image #1]"
        picture = (Attachment("/x.png", "x.png", "", "[Image #1]"),)
        self.app._submit(text, images=picture)
        self.press(ESCAPE)
        self.assertIn("Start both", self.screen)
        self.assertNotIn("Send as one message", self.screen)
        self.assertEqual((self.app.composer.expanded(), len(self.app.composer.images)), (text, 1))

        self.setUp()
        _write_settings(self.home, persistent_mode="off")
        text = "/persistent start Get the tests green /dag Fix the login"
        send(self.app, text)
        self.assertIsNone(self.app.slot, "nothing is left to choose")
        self.assertEqual(self.app.composer.text, text)
        self.assertIn("Persistent is off", notices(self.app)[-1])

    def test_a_refused_whole_message_comes_back(self) -> None:
        text = "/persistent start Get the tests green /dag Fix the login"
        send(self.app, text)
        self.app.goal = object()
        self.press(DOWN, ENTER)
        self.assertEqual(self.app.composer.text, text)
        self.assertFalse(sent(self.client) or self.goals)

    def test_a_paused_goal_or_a_pending_receipt_returns_the_whole_message(self) -> None:
        send(self.app, "/persistent start Check the service")
        self.app._hold_persistent("Esc pressed")
        self.app.claim = CLAIM_OPEN
        self.app._send_whole(*self.typed("/persistent start Get the tests green /dag Fix the login"))
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertEqual(len(sent(self.client)), 1)

        self.setUp()
        send(self.app, "/persistent background Check the service")
        self.app._send_whole(*self.typed("/persistent background Get the tests green /dag Fix the login"))
        self.assertIn("previous", notices(self.app)[-1])
        self.receipt()
        self.assertEqual(self.goals, ["Check the service"])

    def typed(self, text: str) -> tuple:
        self.addCleanup(lambda app=self.app: self.assertEqual(app.composer.text, text))
        return text, text, (), ()

    def test_two_open_questions_both_come_back(self) -> None:
        other = "/dag Fix the logout /persistent start Verify it"
        self.app._submit(BOTH)
        self.app._submit(other)
        self.app._close_questions_unanswered()
        self.assertEqual(self.app.composer.text, f"{BOTH}\n{other}")

    def test_a_relaunch_waits_for_the_receipt(self) -> None:
        self.assertIsNone(self.app._relaunch_hold())
        send(self.app, BOTH)
        self.press(ENTER)
        self.assertIsNotNone(self.app._relaunch_hold())
        self.receipt()


if __name__ == "__main__":
    unittest.main()

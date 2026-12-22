"""One message that names both `/dag` and `/persistent start`: shown in two parts, and started only when asked."""
from __future__ import annotations

import subprocess
import unittest
from unittest.mock import patch

from _delegation_state import PARENT, homes
from test_tui_gateway_recovery import sent
from test_tui_modes import drawn, make_app, notices
from test_tui_muscle_memory import send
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
        ):
            with self.subTest(text=text):
                split = split_modes(text)
                self.assertEqual((split.dag, split.goal), (dag, goal))

    def test_one_command_or_an_unclear_message_stays_whole(self) -> None:
        for text in ("/dag Fix the login", "/persistent start Fix the login", "/dag Fix a /persistent stop",
                     "/dag Document \"run /persistent start X\" in README", "/dag Fix a `/persistent start b",
                     "/dag Fix a /dag Fix b /persistent start c", "Then /dag Fix a /persistent start Fix b",
                     "/dag status /persistent start Fix b", "/dag Fix src/persistent start",
                     "Do the login as a dag and the tests as persistent", ""):
            with self.subTest(text=text):
                self.assertIsNone(split_modes(text))

    def test_each_marker_has_its_own_mode_in_the_draft(self) -> None:
        aura = draft_aura(BOTH)
        self.assertEqual((aura.kind, aura.also.kind), ("dag", "persistent"))
        self.assertEqual([BOTH[slice(*mode.ranges[0])] for mode in (aura, aura.also)], ["/dag", "/persistent start"])
        self.assertIsNone(draft_aura(BOTH, policy="off").also)
        self.assertIsNone(draft_aura("/dag Fix the login").also)


class AskTests(unittest.TestCase):
    def setUp(self) -> None:
        home = self.enterContext(homes())
        self.now = [1000.0]
        self.app, self.client = make_app(clock=lambda: self.now[0], wall_clock=lambda: self.now[0], environ={
            "OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)})
        self.app._adopt_stored(PARENT)
        self.enterContext(patch("omh.tui.kanban_actions.shutil.which", return_value="/bin/hermes"))
        self.enterContext(patch("omh.tui.kanban_actions.subprocess.run", side_effect=self.create))
        self.code, self.goals = 0, []

    def create(self, argv, **kwargs):
        self.goals.append(kwargs["input"].rsplit("Objective:\n", 1)[1])
        return subprocess.CompletedProcess(argv, self.code, CARD)

    def press(self, *keys: str) -> None:
        self.screen = "\n".join(drawn(self.app))
        self.now[0] += 5.0  # past the moment a new question ignores keys
        for key in keys:
            self.app._on_input(Key(key))
        self.app._take_persistent_background()  # as the loop's next step does

    def receipt(self) -> None:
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
        self.assertIn("Nothing was started", notices(self.app)[-1])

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
        self.assertEqual(self.app.composer.text, BOTH)


if __name__ == "__main__":
    unittest.main()

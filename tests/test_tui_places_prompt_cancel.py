from __future__ import annotations

import unittest

from test_tui_places_hub import RUN, draw, inbox, press, snapshot

from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import InboxEntry


class PromptCancelTests(unittest.TestCase):
    def test_a_cancelled_prompt_says_so_and_a_move_key_still_moves(self) -> None:
        outcomes: list[object] = []
        hub = PlacesHub(prepare_action=lambda key, target: "Mark read?",
                        on_confirm=lambda key, target: outcomes.append(target))
        second = InboxEntry("second", "other", "evening", "Evening report", 1, "Run preview", True, False)
        hub.take(snapshot(inbox=inbox(RUN, second)))
        draw(hub)
        press(hub, "m")
        press(hub, "x")
        self.assertIn("Cancelled", draw(hub))
        press(hub, "m")
        press(hub, "j")
        screen = draw(hub)
        self.assertIn("Cancelled", screen)
        self.assertNotIn("[y/Esc]", screen)
        press(hub, "m")
        press(hub, "y")
        self.assertEqual(outcomes, [second])


if __name__ == "__main__":
    unittest.main()

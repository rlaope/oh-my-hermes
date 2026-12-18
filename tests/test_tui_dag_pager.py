"""DagPager key bindings: Ctrl+D/U/F/B scrolling, idempotent g/gg, and opt-out of / search."""

from __future__ import annotations

import unittest

from omh.tui.dag_pager import DagPager
from omh.tui.keys import CHAR, Key
from omh.tui.style import Span
from omh.tui.theme import DEFAULT_THEME as THEME


def _sample_payload() -> dict:
    return {
        "run_id": "run-1",
        "goal": "Test DAG",
        "nodes": [
            {"id": "n1", "title": "Node 1", "state": "done", "owner": "a", "depends_on": []},
            {"id": "n2", "title": "Node 2", "state": "running", "owner": "b", "depends_on": ["n1"]},
        ],
    }


class DagPagerKeyTests(unittest.TestCase):
    def test_dag_pager_ctrl_dufb_g_and_search_opt_out(self) -> None:
        pager = DagPager(
            title="dag",
            lines=[(Span(f"row {i}"),) for i in range(60)],
            payload=_sample_payload,
        )
        self.assertFalse(pager.SEARCHABLE)
        # First frame populates boxes/lines
        pager.frame(80, 12, THEME)  # body_rows(12) = 10, half = 5
        pager.lines = [(Span(f"row {i}"),) for i in range(60)]

        self.assertTrue(pager.handle_key(Key(CHAR, "d", ctrl=True), 12))
        self.assertEqual(pager.top, 5)
        self.assertTrue(pager.handle_key(Key(CHAR, "u", ctrl=True), 12))
        self.assertEqual(pager.top, 0)
        self.assertTrue(pager.handle_key(Key(CHAR, "f", ctrl=True), 12))
        self.assertEqual(pager.top, 10)
        self.assertTrue(pager.handle_key(Key(CHAR, "b", ctrl=True), 12))
        self.assertEqual(pager.top, 0)

        pager.top = 12
        self.assertTrue(pager.handle_key(Key(CHAR, "g"), 12))
        self.assertEqual(pager.top, 0)
        self.assertTrue(pager.handle_key(Key(CHAR, "g"), 12))
        self.assertEqual(pager.top, 0)

        # '/' does not enter search mode on DagPager, and 'n'/'p' remain box-step (not search)
        self.assertTrue(pager.handle_key(Key(CHAR, "/"), 12))
        self.assertFalse(pager.search_active)
        self.assertEqual(pager._search_query, "")
        self.assertTrue(pager.handle_key(Key(CHAR, "n"), 12))
        self.assertTrue(pager.handle_key(Key(CHAR, "p"), 12))


if __name__ == "__main__":
    unittest.main()

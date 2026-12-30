"""The `/dag` Runs list says each saved run's own state: a glyph and a word per state, the check mark for done alone."""
from __future__ import annotations

import unittest

import _load_local_omh  # noqa: F401

from _delegation_state import PARENT, homes  # noqa: E402
from omh.plugin_bundle.omh.delegation_graph import list_dag_history  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import LEDGER_MAX_AGE_SECONDS  # noqa: E402
from omh.tui.dag_history import DagHistoryContext, DagHistorySnapshot  # noqa: E402
from omh.tui.dag_pager import RUN_GLYPHS, DagPager  # noqa: E402
from omh.tui.keys import CHAR, Key  # noqa: E402
from omh.tui.theme import DEFAULT_THEME  # noqa: E402
from omh.tui.width import cell_width  # noqa: E402
from test_dag_pause import RUN, PauseTestCase, at, open_run, pause, resume, stopped  # noqa: E402


def picker_rows(runs: list[dict], now: float) -> list[str]:
    """The Runs list's rows (its header aside) for these saved runs, as the pager draws them."""
    pager = DagPager(title="dag", clock=lambda: now, history_enabled=True)
    context = DagHistoryContext(omh_home="/omh", hermes_home="/hermes", session_id=PARENT)
    pager.take_history(DagHistorySnapshot(1, context, None, None, "ok", "", tuple(runs), False, None, now))
    pager.handle_key(Key(CHAR, "h"), 20)
    lines, _position = pager._page(120, 20, DEFAULT_THEME)
    return ["".join(span.text for span in line) for line in lines if line][1:len(runs) + 1]


def entry(state: str, **more: object) -> dict:
    return {"run": "r1", "owner_session_id": PARENT, "name": "Export", "state": state, "active": False, "nodes": 3,
            "updated_at": 100.0, "ledger_pruned": False, **more}


class RunStatusRowTests(PauseTestCase):
    def test_every_state_has_its_own_glyph_and_word(self) -> None:
        expected = {"running": "● [running]", "done": "✓ [done]", "paused": "▪ [paused]",
                    "needs_repair": "! [needs repair]", "stopped": "✗ [stopped]", "cancelled": "⊘ [cancelled]",
                    "unavailable": "? [unavailable]"}
        self.assertEqual(set(expected), set(RUN_GLYPHS))
        self.assertEqual(len(set(RUN_GLYPHS.values())), len(RUN_GLYPHS))
        for state, words in expected.items():
            for active in (False, True):  # the word is the state's, whatever the list sorts as active
                with self.subTest(state=state, active=active):
                    [row] = picker_rows([entry(state, active=active)], 200.0)
                    self.assertIn(f"> {words} · ", row)
        self.assertEqual({cell_width(glyph) for glyph in RUN_GLYPHS.values()}, {1})

    def test_a_state_this_pager_does_not_know_is_never_drawn_as_done(self) -> None:
        for state in ("settled", "archived"):
            [row] = picker_rows([entry(state)], 200.0)
            self.assertIn(f"· [{state}]", row)
            self.assertNotIn("✓", row)

    def test_a_pruned_run_keeps_its_state_beside_the_note(self) -> None:
        [row] = picker_rows([entry("cancelled", ledger_pruned=True)], 200.0)
        self.assertIn("⊘ [cancelled] [pruned >24h] · ", row)

    def test_real_saved_runs_through_pause_resume_and_cancel(self) -> None:
        with homes() as home:
            def row(moment: float) -> str:
                [drawn] = picker_rows(list_dag_history(home.omh, home.hermes, PARENT, now=moment)["runs"], moment)
                return drawn

            open_run(home, self.t0)
            self.assertIn("● [running]", row(self.t0 + 7))
            pause(home, self.t0 + 10)
            for node_id in ("b", "c"):
                stopped(home, node_id, "interrupted", self.t0 + 11)
            self.assertIn("▪ [paused]", row(self.t0 + 12))
            resume(home, self.t0 + 20)
            self.assertIn("● [running]", row(self.t0 + 21))
            at(self.t0 + 30, action="cancel", run=RUN)
            self.assertIn("⊘ [cancelled]", row(self.t0 + 31))

    def test_a_real_run_whose_child_records_are_gone_says_unavailable(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            for path in (home.omh / "runtime").rglob("*.json"):
                if "dag" not in path.relative_to(home.omh / "runtime").parts:
                    path.unlink()  # the ledger, as its own pruning leaves it
            later = self.t0 + LEDGER_MAX_AGE_SECONDS + 60
            [drawn] = picker_rows(list_dag_history(home.omh, home.hermes, PARENT, now=later)["runs"], later)
            self.assertIn("? [unavailable] [pruned >24h]", drawn)


if __name__ == "__main__":
    unittest.main()

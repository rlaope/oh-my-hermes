"""Regressions for the deep review of the inline Kanban strip, one class of failure per test."""
from __future__ import annotations

import sqlite3
import sys
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace

# The card runs this file by path, which does not put tests/ on the import path.
sys.path.insert(0, str(Path(__file__).parent))

from omh.tui.kanban_actions import UNBLOCK, TicketRef
from omh.tui.kanban_lifecycle import WriteOutcomeError, make_lifecycle_action_provider
from omh.tui.kanban_query import load_block_reasons_sqlite
from omh.tui.kanban_view import ActionOption, KanbanView
from omh.tui.keys import BUTTON_LEFT, CHAR, ENTER, ESCAPE, PAGE_DOWN, UP, Key, Mouse

from test_tui_kanban_actions import BLOCKED, READY, RETRY, FixtureBoard, key, make_app, set_hud, settled
from test_tui_choice_ui import drawn
from omh.tui.kanban_ticket import BoundedLog, BoundedSlice, TicketDrilldownSubpage


def _view(app, client, **kwargs):
    wake = Event()
    view = KanbanView(client, wake.set, (), **kwargs)
    app.kanban_focus = view
    view._load()
    _drain(view, wake)
    return view, wake


def _drain(view, wake) -> None:
    """Take results until the newest load lands; a superseded one is discarded by `take`."""
    while view.pending:
        assert wake.wait(2), "background read did not complete"
        wake.clear()
        while not view.results.empty():
            view.take()


class _Subpage:
    writing = False

    def __init__(self) -> None:
        self.keys: list[str] = []
        self.confirming = True

    def handle_key(self, event, rows) -> bool:
        self.keys.append(event.name)
        if self.confirming:
            self.confirming = False
            return True
        return self.writing

    def poll(self) -> bool:
        return False


class KanbanHardeningTests(unittest.TestCase):
    def test_subpage_handles_escape_before_the_parent_closes_it(self) -> None:
        app, _ = make_app()
        view, _ = _view(app, FixtureBoard())
        page = view._subpage = _Subpage()
        view.page = "subpage"

        key(app, ESCAPE)
        self.assertEqual(("subpage", [ESCAPE]), (view.page, page.keys))
        page.writing = True
        self.assertTrue(view.writing)
        key(app, ESCAPE)
        self.assertEqual("subpage", view.page)
        page.writing = False
        key(app, ESCAPE)
        self.assertEqual("list", view.page)

    def test_operations_write_keeps_its_page_and_a_read_does_not(self) -> None:
        from omh.tui.kanban_operations import KanbanOperationsSubpage

        page = KanbanOperationsSubpage(object(), "demo")
        page.pending = True
        self.assertFalse(page.handle_key(Key(ESCAPE), 10))
        page._writing = True
        self.assertTrue(page.writing)
        self.assertTrue(page.handle_key(Key(ESCAPE), 10))

    def test_triage_confirmation_escape_keeps_draft_and_applying_blocks_close(self) -> None:
        from omh.tui.kanban_ticket import TriageCaptureSubpage

        app, _ = make_app()
        view, _ = _view(app, FixtureBoard())
        page = TriageCaptureSubpage("demo", None, object())
        page.title_composer.replace(0, 0, "Keep this draft")
        page.confirming = True
        view._subpage = page
        view.page = "subpage"

        key(app, ESCAPE)
        self.assertEqual(("subpage", False, "Keep this draft"), (view.page, page.confirming, page.title_composer.text))
        page.triage_applying = True
        self.assertTrue(view.writing)
        key(app, ESCAPE)
        self.assertEqual("subpage", view.page)
        page.triage_applying = False
        key(app, ESCAPE)
        self.assertEqual("list", view.page)

    def test_unknown_outcome_guard_survives_a_new_view(self) -> None:
        class Lost(FixtureBoard):
            def apply(self, ticket, action, text):
                self.writes.append(action.key)
                raise WriteOutcomeError("Outcome unknown", outcome_kind="unknown")

        guards: dict = {}
        app, _ = make_app()
        client = Lost()
        option = ActionOption(UNBLOCK)
        view, wake = _view(app, client, blocked_actions=guards)
        view.selected = BLOCKED
        view._choose_action(option)
        view._submit("go")
        settled(view, wake)

        again, _ = _view(app, client, blocked_actions=guards)
        again.selected = BLOCKED
        again._choose_action(option)
        self.assertEqual(("list", "Outcome unknown", ["unblock"]), (again.page, again.problem, client.writes))

    def test_quick_unblock_and_assign_need_confirmation(self) -> None:
        class Unsupported:
            def probe_capabilities(self):
                return SimpleNamespace(supported=False, refusal_reason=lambda _action: "stub")

        provider = make_lifecycle_action_provider(Unsupported())
        options = {o.action.key: o for t in (BLOCKED, READY) for o in provider(t, None)}
        for name in ("unblock", "assign"):
            self.assertTrue(options[name].confirm, name)

    def test_stale_refresh_needs_a_fresh_confirmation(self) -> None:
        class Stale(FixtureBoard):
            def apply(self, ticket, action, text):
                self.writes.append(action.key)
                raise WriteOutcomeError("Ticket changed", outcome_kind="stale_conflict")

        app, _ = make_app()
        client = Stale()
        view, wake = _view(app, client, action_provider=lambda _t, _b: (ActionOption(UNBLOCK),))
        view.selected = BLOCKED
        view._choose_action(ActionOption(UNBLOCK))
        view.form.replace(0, 0, "go")
        key(app, ENTER)
        settled(view, wake)
        key(app, CHAR, "r")
        settled(view, wake)
        key(app, ENTER)
        self.assertEqual((True, ["unblock"]), (view.confirming_action, client.writes))
        key(app, CHAR, "y")
        settled(view, wake)
        self.assertEqual(["unblock", "unblock"], client.writes)

    def test_second_typed_draft_is_parked_not_dropped(self) -> None:
        from omh.tui.composer import Composer

        app, _ = make_app()
        views = []
        for text in ("first", "second"):
            view, _ = _view(app, FixtureBoard())
            view.page, view.form = "form", Composer(records_history=False)
            view.form.replace(0, 0, text)
            views.append(view)
            app._suspend_kanban(view)
            app.kanban_focus = None

        resumed = []
        for _ in views:
            app._kanban("resume")
            resumed.append(app.kanban_focus.form.text)
            app.kanban_focus.page = "list"
            app.kanban_focus = None
        self.assertEqual(["first", "second"], resumed)

    def test_expanding_a_ticket_beyond_page_one_opens_that_ticket(self) -> None:
        app, _ = make_app()
        client = FixtureBoard()
        wake = Event()
        app._wake_loop = wake.set
        far = TicketRef("demo", "t_9999abcd")
        client.show = lambda ref: replace(READY, ref=ref)
        app._expand_kanban_ticket(client, far)
        view = app.kanban_focus
        view.wake = wake.set
        view._load()
        _drain(view, wake)
        self.assertEqual(far, view.target().ref)
        self.assertNotIn(far, [t.ref for t in (BLOCKED, READY, RETRY)])

    def test_all_boards_escape_lands_on_a_loaded_current_board(self) -> None:
        app, _ = make_app()
        view, wake = _view(app, FixtureBoard())
        view.tickets.clear()
        view.board, view._board_unloaded = "", True
        view.page = "all_boards"
        key(app, ESCAPE)
        settled(view, wake)
        self.assertEqual(("list", "demo", 3), (view.page, view.board, len(view.tickets)))

    def test_click_targets_follow_rows_shifted_by_the_staging_notice(self) -> None:
        app, _ = make_app(cols=100, rows=24)
        key(app, CHAR, "l", ctrl=True)
        set_hud(app, BLOCKED, READY, RETRY)
        drawn(app)
        above, ref = max(app.kanban_clickable.items())
        app._on_mouse(Mouse(BUTTON_LEFT, 5, app.region.last_row(app.size[1]) - above + 1, pressed=True))
        view = app.kanban_focus
        view.page, view.selected = "list", None
        view.activity, view.selected = True, BLOCKED
        app._stage_kanban_ticket(BLOCKED.ref)
        screen = drawn(app)
        titles = {t.ref: t.title for t in (BLOCKED, READY, RETRY)}
        self.assertTrue(app.kanban_clickable)
        for above, ref in app.kanban_clickable.items():
            self.assertIn(titles[ref], screen[app.region.last_row(app.size[1]) - above])

    def test_a_finished_follow_stays_on_the_last_log_lines(self) -> None:
        ref = TicketRef("demo", "t_2222bbbb")
        log = BoundedLog("\n".join(f"line {n}" for n in range(60)), 600, False, True)
        empty = BoundedSlice(items=(), total=0, limit=0, has_more=False)
        evidence = SimpleNamespace(
            snapshot=SimpleNamespace(ref=ref, current_run_id=1), log_tail=log, runs=empty)
        woke = Event()
        page = TicketDrilldownSubpage(evidence, tab="runs", poll=lambda *_: (log, False), wake=woke.set)
        page.handle_key(Key(CHAR, "f"), 10)
        assert woke.wait(2)
        theme = make_app()[0].theme
        text = lambda: "\n".join("".join(s.text for s in row) for row in page.render_lines(80, 10, theme))
        self.assertIn("line 59", text())
        for _ in range(30):
            page.handle_key(Key(PAGE_DOWN), 10)
        bottom = text()
        page.handle_key(Key(UP), 10)
        self.assertNotEqual(bottom, text())

    def test_leaving_a_subpage_reads_a_board_that_was_never_loaded(self) -> None:
        app, _ = make_app()
        for leave in ("close_subpage", "_back_to_list"):
            wake = Event()
            view = KanbanView(FixtureBoard(), wake.set, (BLOCKED,))
            view.tickets.clear()
            view._board_unloaded = True
            view.open_subpage(_Subpage())
            getattr(view, leave)()
            _drain(view, wake)
            self.assertEqual(3, len(view.tickets), leave)

    def test_block_reason_read_returns_one_row_per_ticket(self) -> None:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE task_events (id INTEGER PRIMARY KEY, task_id TEXT, kind TEXT, payload TEXT)")
            db.executemany(
                "INSERT INTO task_events (task_id, kind, payload) VALUES (?, 'blocked', ?)",
                [("a", f'{{"reason": "old {n}"}}') for n in range(2000)] + [("a", '{"reason": "newest"}')],
            )
            read: list[int] = []

            class Counting:
                def execute(self, sql, args=()):
                    rows = db.execute(sql, args).fetchall()
                    if "payload" in sql:
                        read.append(len(rows))
                    return db.execute(sql, args)

            reasons = load_block_reasons_sqlite(Counting(), ["a"])
        self.assertIn("newest", reasons["a"])
        self.assertEqual([1], read)


if __name__ == "__main__":
    unittest.main()

"""Direct Kanban actions, prompt focus, and rendered operator states."""
from dataclasses import replace
import json
import os
import shutil
import subprocess
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from omh.tui.gateway import ServerRequest
from omh.tui.gateway_contract import SUBAGENT_START
from omh.tui.kanban_actions import COMMENT, MODEL, SEND_BACK, UNBLOCK, KanbanClient, RefreshRequired, Ticket, TicketRef, actions
from omh.tui.kanban_view import KanbanView
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, TAB, UP, Key, Paste
from omh.tui.panels import HudSnapshot
from omh.tui.prompts import CHOICE_MARK
from test_tui_modes import composer_index, drawn, make_app, type_text


READY = Ticket(TicketRef("demo", "t_1234abcd"), "Plan the next release", "ready", profiles=("default", "writer"))
BLOCKED = Ticket(TicketRef("demo", "t_2345abcd"), "Confirm the rollout date 確認", "blocked",
                 block_kind="needs_input", detail="Which date can we publish?")
RETRY = Ticket(TicketRef("demo", "t_3456abcd"), "Wait for the next retry", "blocked", block_kind="transient")


class FixtureBoard:
    def __init__(self):
        self.tickets = [BLOCKED, READY, RETRY]
        self.writes = []

    def board(self):
        return "demo"

    def list(self, board):
        assert board == "demo"
        return list(self.tickets)

    def show(self, ref):
        return next(ticket for ticket in self.tickets if ticket.ref == ref)

    def apply(self, ticket, action, text):
        self.writes.append((ticket.ref, action.key, text))
        refreshed = replace(ticket, status="ready") if action == UNBLOCK else replace(ticket, assignee=text)
        self.tickets = [refreshed if item.ref == ticket.ref else item for item in self.tickets]
        return refreshed


def set_hud(app, *tickets):
    app.hud = HudSnapshot(app.stored_id, {
        "privacy": "metadata_only", "active": True, "subagents": {"rows": [
            {"lane_backend": "kanban", "board": t.ref.board, "task_id": t.ref.id[2:],
             "full_task_id": t.ref.id, "action": t.title, "native_status": t.status,
             "state": "blocked" if t.status == "blocked" else "queued"} for t in tickets
        ]},
    }, app.wall_clock())


def open_board(app, client, *, needs=False, visible=False):
    wake = Event()
    view = KanbanView(client, wake.set, [BLOCKED, READY] if visible else (), needs_you=needs)
    app.kanban_focus = view
    return view, wake


def settled(view, wake):
    assert wake.wait(2), "background read did not complete"
    wake.clear()
    assert view.take()


def key(app, name, char="", **mods):
    app._on_input(Key(name, char, **mods))


class KanbanActionsTests(unittest.TestCase):
    def test_direct_actions_and_optional_details_share_the_same_ticket_without_touching_chat(self):
        app, gateway = make_app()
        chat = app.composer
        type_text(app, "unsent chat")
        app._on_input(Paste("\n".join(["draft attachment text"] * 12)))
        draft = chat.text, chat.caret, chat.expanded(), dict(chat.pastes)
        client = FixtureBoard()
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        self.assertEqual(view.page, "actions")
        self.assertEqual(view.selected.ref, BLOCKED.ref)
        screen = "\n".join(drawn(app))
        self.assertIn("Reply & unblock", screen)
        self.assertIn("Which date can we publish?", screen)
        key(app, ENTER)
        key(app, ENTER)  # empty is not a submit
        self.assertFalse(client.writes)
        type_text(app, "December 12")
        key(app, ENTER, shift=True)
        type_text(app, "After noon")
        key(app, ENTER)
        key(app, ENTER)  # one in flight, not a duplicate
        settled(view, wake)
        self.assertEqual(client.writes, [(BLOCKED.ref, "unblock", "December 12\nAfter noon")])
        self.assertIn("Reply posted & unblocked", "\n".join(drawn(app)))
        key(app, ENTER)
        settled(view, wake)
        self.assertEqual(view.page, "details")
        key(app, CHAR, "a")
        settled(view, wake)
        self.assertEqual(view.page, "actions")
        self.assertEqual(view.selected.ref, BLOCKED.ref)
        key(app, ESCAPE)
        self.assertEqual(view.page, "details")
        key(app, ESCAPE)
        self.assertEqual(view.current().ref, BLOCKED.ref)
        key(app, ESCAPE)
        self.assertIsNone(app.pager)
        self.assertIsNone(app.kanban_focus)
        self.assertIs(app.composer, chat)
        self.assertEqual((chat.text, chat.caret, chat.expanded(), dict(chat.pastes)), draft)
        self.assertFalse(any(method.startswith("prompt.") for method, *_ in gateway.calls))

    def test_needs_you_filters_retries_and_assign_picker_names_bots(self):
        app, _ = make_app()
        client = FixtureBoard()
        view, wake = open_board(app, client, needs=True)
        settled(view, wake)
        screen = "\n".join(drawn(app))
        self.assertIn("Needs You", screen)
        self.assertIn(BLOCKED.title, screen)
        self.assertNotIn(READY.title, screen)
        self.assertNotIn(RETRY.title, screen)
        key(app, CHAR, "n")
        settled(view, wake)
        key(app, DOWN)
        key(app, CHAR, "a")
        settled(view, wake)
        menu = drawn(app)
        self.assertIn(f"    {CHOICE_MARK}Assign bot", menu)
        key(app, DOWN)
        menu = drawn(app)
        self.assertIn(f"    {CHOICE_MARK}Set next-run model", menu)
        self.assertIn("      Assign bot", menu)
        key(app, UP)
        key(app, ENTER)
        self.assertEqual(view.page, "profiles")
        profiles = drawn(app)
        self.assertIn(f"    {CHOICE_MARK}default", profiles)
        self.assertIn("      writer", profiles)
        key(app, DOWN)
        profiles = drawn(app)
        self.assertIn(f"    {CHOICE_MARK}writer", profiles)
        self.assertIn("      default", profiles)
        key(app, ENTER)
        settled(view, wake)
        self.assertEqual(client.writes, [(READY.ref, "assign", "writer")])
        self.assertIn("Assigned to writer", "\n".join(drawn(app)))

    def test_approval_preempts_kanban_without_submitting_either_surface(self):
        app, gateway = make_app()
        client = FixtureBoard()
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "Unsubmitted reply")
        app._on_server_request(ServerRequest("srq-1", "approval", {"command": "example"}))
        key(app, ENTER)
        self.assertIsNone(app.kanban_focus)
        self.assertIsNotNone(app.slot)
        self.assertFalse(client.writes)
        self.assertFalse(gateway.answers)

    def test_hud_refresh_preserves_selection_by_ticket_identity(self):
        app, _ = make_app()
        set_hud(app, BLOCKED, READY)
        drawn(app)
        key(app, DOWN)
        view = app.kanban_focus
        self.assertIsNotNone(view)
        key(app, DOWN)
        self.assertEqual(view.current().ref, READY.ref)
        set_hud(app, READY, BLOCKED)
        drawn(app)
        self.assertEqual(view.current().ref, READY.ref)

    def test_long_inline_listing_tracks_focus_and_keeps_ticket_state_visible(self):
        for cols, rows in ((48, 16), (80, 24), (120, 36)):
            with self.subTest(cols=cols, rows=rows):
                app, _ = make_app(cols=cols, rows=rows)
                client = FixtureBoard()
                client.tickets = [
                    replace(BLOCKED, ref=TicketRef("demo", f"t_{i:08x}"), title=f"{i:02} {'確認' * 80}")
                    for i in range(1, 31)
                ]
                view, wake = open_board(app, client, needs=True)
                settled(view, wake)
                for i in range(1, 31):
                    if i > 1:
                        key(app, DOWN)
                    screen = drawn(app)
                    active, = [line for line in screen if line.startswith(f"  {CHOICE_MARK}[bot] ")]
                    self.assertIn(f"[bot] {i:02} ", active)
                    self.assertIn("… · blocked", active)
                    self.assertIn(f"{i}/30", "\n".join(screen))
                key(app, CHAR, "a")
                settled(view, wake)
                screen = drawn(app)
                self.assertTrue(any(line.startswith(f"  {CHOICE_MARK}30 ") and "… · blocked" in line for line in screen))
                self.assertTrue(any("Reply & unblock" in line for line in screen))
                self.assertFalse(app.terminal.screen.alternate)
                self.assertEqual(view.selected.ref, client.tickets[-1].ref)
                self.assertFalse(client.writes)
                key(app, ESCAPE)
                self.assertEqual(view.current().ref, client.tickets[-1].ref)

    def test_board_and_needs_tabs_keep_the_board_selection(self):
        app, _ = make_app()
        view, wake = open_board(app, FixtureBoard(), visible=True)
        key(app, DOWN)
        key(app, TAB)
        settled(view, wake)
        self.assertEqual(view.tab, "needs")
        self.assertEqual(view.current(), BLOCKED)
        key(app, TAB, shift=True)
        settled(view, wake)
        self.assertEqual(view.tab, "board")
        self.assertEqual(view.current(), READY)

    def test_failed_refresh_cannot_open_an_invisible_ticket(self):
        app, _ = make_app()
        client = FixtureBoard()
        view, wake = open_board(app, client, visible=True)

        def offline(_board):
            raise OSError("fixture read error")

        client.list = offline
        key(app, CHAR, "r")
        settled(view, wake)
        self.assertIn("r retry", "\n".join(drawn(app)))
        key(app, CHAR, "a")
        key(app, ENTER)
        self.assertEqual(view.page, "list")
        self.assertFalse(view.pending)
        self.assertFalse(client.writes)

    def test_long_reply_keeps_the_target_and_a_stale_error_visible_on_seven_rows(self):
        app, _ = make_app(cols=28, rows=7)
        client = FixtureBoard()

        def changed(ticket, action, text):
            raise RefreshRequired("Ticket changed. Nothing was submitted. Reopen actions to see its new state.")

        client.apply = changed
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        for word in ("First line", "Second line", "Third line", "Fourth line", "Last line"):
            type_text(app, word)
            key(app, ENTER, shift=True)
        type_text(app, "End of the reply")
        frame = "\n".join(drawn(app))
        self.assertIn("Confirm the rollout date", frame)
        self.assertIn("End of the reply", frame)
        key(app, ENTER)
        settled(view, wake)
        frame = "\n".join(drawn(app))
        self.assertIn("Ticket changed", frame)
        self.assertIn("Esc", frame)
        self.assertFalse(client.writes)

    def test_unblocking_last_needs_you_ticket_keeps_the_receipt_visible(self):
        app, _ = make_app()
        view, wake = open_board(app, FixtureBoard(), needs=True)
        settled(view, wake)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "Use December 12")
        key(app, ENTER)
        settled(view, wake)
        screen = "\n".join(drawn(app))
        self.assertIn("Reply posted & unblocked", screen)
        self.assertIn("No blocked tickets need your input.", screen)

    def test_escape_cancels_a_read_not_the_board_and_ignores_late_result(self):
        app, _ = make_app()
        client = FixtureBoard()
        original = client.show
        entered, release = Event(), Event()

        def show(ref):
            if ref == BLOCKED.ref:
                entered.set()
                assert release.wait(2)
            return original(ref)

        client.show = show
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        self.assertTrue(entered.wait(2))
        key(app, ESCAPE)
        self.assertIs(app.kanban_focus, view)
        self.assertEqual(view.page, "list")
        key(app, DOWN)
        key(app, ENTER)
        settled(view, wake)
        self.assertEqual(view.selected.ref, READY.ref)
        release.set()
        self.assertTrue(wake.wait(2))
        self.assertFalse(view.take())
        self.assertEqual(view.selected.ref, READY.ref)

    def test_stale_outcome_cannot_resubmit_without_reopening_actions(self):
        app, _ = make_app()
        client = FixtureBoard()
        client.apply = lambda *args: (_ for _ in ()).throw(RefreshRequired("Ticket changed. Nothing was submitted."))
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "A note")
        key(app, ENTER)
        settled(view, wake)
        self.assertIn("Nothing was submitted", "\n".join(drawn(app)))
        key(app, ENTER)
        self.assertFalse(view.writing)
        key(app, ESCAPE)
        self.assertEqual(view.page, "list")
        self.assertEqual(view.current().ref, BLOCKED.ref)

    def test_unexpected_write_failure_reports_action_not_read_error(self):
        app, _ = make_app()
        client = FixtureBoard()

        def boom(*_args):
            raise OSError("spawn failed")

        client.apply = boom
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "A note")
        key(app, ENTER)
        settled(view, wake)
        screen = "\n".join(drawn(app))
        self.assertIn("Could not complete the Hermes Kanban action.", screen)
        self.assertTrue(view.refresh_required)

    def test_width_appropriate_footer_and_unicode_row(self):
        for cols, rows in ((80, 24), (120, 40), (28, 7)):
            with self.subTest(cols=cols, rows=rows):
                app, _ = make_app(cols=cols, rows=rows)
                view, wake = open_board(app, FixtureBoard(), visible=True)
                listing = drawn(app)
                self.assertIn("a actions", "\n".join(listing))
                self.assertTrue(any(line.startswith(f"  {CHOICE_MARK}[bot] Confirm the") for line in listing))
                key(app, DOWN)
                self.assertEqual(view.current(), READY)
                listing = drawn(app)
                if cols >= 36:
                    self.assertIn(f"  {CHOICE_MARK}[bot] {READY.title} · ready", listing)
                    self.assertIn(f"    [bot] {BLOCKED.title} · blocked", listing)
                else:
                    self.assertTrue(any(line.startswith(f"  {CHOICE_MARK}[bot] Plan the next") for line in listing))
                key(app, CHAR, "a")
                settled(view, wake)
                menu = drawn(app)
                anchor = (f"  {CHOICE_MARK}{READY.title} · ready" if cols >= 36 else f" {CHOICE_MARK}{READY.title}")
                self.assertIn(anchor, menu)
                self.assertIn(f"    {CHOICE_MARK}Assign bot", menu)
                self.assertIn("Esc", "\n".join(menu))
                key(app, ESCAPE)
                key(app, UP)
                key(app, CHAR, "a")
                settled(view, wake)
                key(app, ENTER)
                type_text(app, "December 12")
                form = "\n".join(drawn(app))
                self.assertIn("Confirm the rollout date", form)
                self.assertIn("December 12", form)
                self.assertTrue("Enter submit" in form or "↵ submit" in form)

    def test_down_focuses_the_rendered_row_and_a_opens_inline_actions(self):
        for nav in (Key(DOWN), Key(CHAR, "n", ctrl=True)):
            with self.subTest(nav=nav):
                app, gateway = make_app(wall_clock=lambda: 1000.0)
                client = FixtureBoard()
                key(app, CHAR, "a")
                self.assertEqual(app.composer.text, "a")
                app.composer.replace(0, 1, "")
                app._on_input(nav)
                self.assertIsNone(app.kanban_focus)
                app.transcript.add_notice("Transcript stays in view")
                set_hud(app, BLOCKED, READY)
                before = drawn(app)
                self.assertIn("↓ Kanban", "\n".join(before))
                self.assertEqual(before[composer_index(before)].rstrip(), "❯ Ask Hermes anything")
                self.assertTrue(app.terminal.screen.cursor_visible)
                row = next(line for line in before if "2345abcd" in line)
                ready = next(line for line in before if "1234abcd" in line)
                mark = CHOICE_MARK.strip()
                key(app, DOWN, alt=True)
                self.assertIsNone(app.kanban_focus)
                with patch("omh.tui.kanban_actions.KanbanClient", return_value=client):
                    app._on_input(nav)
                view = app.kanban_focus
                self.assertIsNotNone(view)
                self.assertIsNone(app.pager)
                self.assertEqual(view.current().ref, BLOCKED.ref)
                focused = drawn(app)
                self.assertEqual(focused[composer_index(focused)].rstrip(), "  Ask Hermes anything")
                self.assertFalse(app.terminal.screen.cursor_visible)
                self.assertIn("Transcript stays in view", "\n".join(focused))
                self.assertIn(mark + row[1:], focused)
                self.assertIn(ready, focused)
                key(app, DOWN)
                focused = drawn(app)
                self.assertIn(row, focused)
                self.assertIn(mark + ready[1:], focused)
                key(app, UP)
                self.assertFalse(client.writes)
                wake = Event()
                view.wake = wake.set
                key(app, CHAR, "a")
                settled(view, wake)
                menu = drawn(app)
                i = next(i for i, line in enumerate(menu) if "2345abcd" in line)
                self.assertIn("Reply & unblock", menu[i + 1])
                self.assertIn("Ask Hermes anything", "\n".join(menu))
                self.assertIn("Transcript stays in view", "\n".join(menu))
                self.assertIsNone(app.pager)
                self.assertFalse(app.terminal.screen.alternate)
                key(app, ENTER)
                type_text(app, "December 12")
                self.assertIn("Reply: December 12", "\n".join(drawn(app)))
                self.assertEqual(app.composer.text, "")
                key(app, ENTER)
                settled(view, wake)
                self.assertEqual(client.writes, [(BLOCKED.ref, "unblock", "December 12")])
                self.assertIn("Reply posted & unblocked", "\n".join(drawn(app)))
                key(app, ESCAPE)
                self.assertIsNone(app.kanban_focus)
                after = drawn(app)
                self.assertEqual(after[composer_index(after)].rstrip(), "❯ Ask Hermes anything")
                self.assertTrue(app.terminal.screen.cursor_visible)
                self.assertIn(row, after)
                self.assertEqual([line for line in before if "[bot]" in line],
                                 [line for line in after if "[bot]" in line])
                with patch("omh.tui.kanban_actions.KanbanClient", return_value=client):
                    app._on_input(nav)
                details = app.kanban_focus
                self.assertIsNotNone(details)
                details.wake = wake.set
                key(app, ENTER)
                settled(details, wake)
                self.assertEqual(details.page, "details")
                self.assertEqual(details.selected.ref, BLOCKED.ref)
                self.assertEqual(len(client.writes), 1)
                self.assertFalse(any(method.startswith("prompt.") for method, *_ in gateway.calls))

    def test_hidden_activity_cannot_keep_kanban_keyboard_focus(self):
        for replaced_by_roster in (False, True):
            with self.subTest(replaced_by_roster=replaced_by_roster):
                app, _ = make_app()
                set_hud(app, BLOCKED)
                drawn(app)
                key(app, DOWN)
                self.assertIsNotNone(app.kanban_focus)
                if replaced_by_roster:
                    app.roster.apply(SUBAGENT_START, {"subagent_id": "sa-fixture", "goal": "Other work"}, app.clock())
                else:
                    set_hud(app)
                self.assertNotIn("a actions", "\n".join(drawn(app)))
                self.assertIsNone(app.kanban_focus)
                key(app, CHAR, "a")
                self.assertEqual(app.composer.text, "a")

    def test_display_keys_keep_their_meaning_over_focused_rows(self):
        # Ctrl+O, Ctrl+L and Ctrl+Z work whatever has the keys on main (`_display_key`); focused rows must not eat them.
        for char, method in (("o", "_details_view"), ("l", "_redraw"), ("z", "_suspend")):
            with self.subTest(key=f"Ctrl+{char.upper()}"):
                app, _ = make_app()
                set_hud(app, BLOCKED, READY)
                drawn(app)
                with patch("omh.tui.kanban_actions.KanbanClient", return_value=FixtureBoard()):
                    key(app, DOWN)
                self.assertIsNotNone(app.kanban_focus)
                with patch.object(type(app), method) as ran:
                    key(app, CHAR, char, ctrl=True)
                self.assertEqual(ran.call_count, 1)

    def test_ctrl_o_over_an_open_reply_keeps_the_reply(self):
        app, _ = make_app()
        view, wake = open_board(app, FixtureBoard(), visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "half a reply")
        with patch.object(type(app), "_details_view") as details:
            key(app, CHAR, "o", ctrl=True)
        details.assert_not_called()
        self.assertIs(app.kanban_focus, view)
        self.assertEqual(view.form.text, "half a reply")

    def test_escape_during_an_in_flight_write_still_stops_the_turn(self):
        class SlowBoard(FixtureBoard):
            def __init__(self):
                super().__init__()
                self.gate = Event()

            def apply(self, ticket, action, text):
                self.gate.wait(5)
                return super().apply(ticket, action, text)

        app, gateway = make_app(busy=True)
        board = SlowBoard()
        self.addCleanup(board.gate.set)
        view, wake = open_board(app, board, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "December 12")
        key(app, ENTER)
        self.assertTrue(view.writing)
        key(app, ESCAPE)
        self.assertEqual([method for method, _ in gateway.calls if method == "session.interrupt"], ["session.interrupt"])
        self.assertIs(app.kanban_focus, view)  # the write cannot be cancelled: its receipt still lands here
        board.gate.set()
        settled(view, wake)
        self.assertEqual(board.writes, [(BLOCKED.ref, "unblock", "December 12")])
        self.assertIn("Reply posted & unblocked", view.message)

    def test_slash_kanban_opens_at_once_during_a_turn(self):
        app, _ = make_app(busy=True)
        wake = Event()
        app._wake_loop = wake.set
        with patch("omh.tui.kanban_actions.KanbanClient", return_value=FixtureBoard()):
            type_text(app, "/kanban needs")
            key(app, ENTER)
        self.assertEqual(list(app.queued), [])
        view = app.kanban_focus
        self.assertIsNotNone(view)
        settled(view, wake)
        self.assertIn("Needs You", "\n".join(drawn(app)))

    def test_slash_opens_needs_you_on_the_chat_screen(self):
        app, _ = make_app()
        client = FixtureBoard()
        wake = Event()
        app._wake_loop = wake.set
        with patch("omh.tui.kanban_actions.KanbanClient", return_value=client):
            type_text(app, "/kanban needs")
            key(app, ENTER)
        view = app.kanban_focus
        self.assertIsNotNone(view)
        settled(view, wake)
        frame = "\n".join(drawn(app))
        self.assertIn("Needs You", frame)
        self.assertIn("Ask Hermes anything", frame)
        self.assertIsNone(app.pager)


class RealHermesKanbanTests(unittest.TestCase):
    def _isolated_board(self):
        binary = shutil.which("hermes")
        if binary is None:
            self.skipTest("Hermes CLI not on PATH")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("HERMES_", "OMH_")) and key not in {"PYTHONPATH", "VIRTUAL_ENV"}}
        # Pin only HERMES_KANBAN_HOME so Hermes uses the already-prepared default install environment.
        env["HERMES_KANBAN_HOME"] = tmp.name
        # That default home also holds the developer's plugins, which every CLI call would load: seconds each,
        # enough on a loaded machine to pass the timeout. Safe mode skips them and keeps the prepared environment.
        env["HERMES_SAFE_MODE"] = "1"

        def cli(*args):
            out = subprocess.run([binary, "kanban", *args], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr or out.stdout)
            return out.stdout

        cli("boards", "create", "demo", "--switch")
        cli("boards", "create", "other")
        ref = TicketRef("demo", json.loads(cli("--board", "demo", "create", "Fixture", "--assignee", "default", "--json"))["id"])
        return KanbanClient(env), cli, ref

    def test_real_hermes_review_and_model_and_pinned_board(self):
        client, cli, ref = self._isolated_board()
        self.assertEqual(client.board(), "demo")
        self.assertEqual(client.show(ref).status, "ready")
        alias = client.apply(client.show(ref), MODEL, "example/model:free")
        self.assertEqual(alias.model, "example/model:free")
        self.assertFalse(alias.provider)
        explicit = client.apply(alias, MODEL, "openrouter::example/model:free")
        self.assertEqual(explicit.model, "example/model:free")
        self.assertEqual(explicit.provider, "openrouter")
        reset = client.apply(explicit, MODEL, "none")
        self.assertFalse(reset.model)
        self.assertFalse(reset.provider)
        cli("--board", "demo", "request-review", "--summary", "Fixture evidence", ref.id)
        review = client.show(ref)
        self.assertEqual(tuple(a.key for a in actions(review)), ("send_back", "comment"))
        cli("boards", "switch", "other")
        self.assertEqual(client.board(), "other")
        self.assertEqual(client.apply(review, SEND_BACK, "One change").status, "ready")
        self.assertTrue(any("One change" in update for update in client.show(ref).updates))
        self.assertEqual(client.list("other"), [])

    def test_hermes_stale_block_rejected_without_orphan_comment(self):
        client, cli, ref = self._isolated_board()
        cli("--board", "demo", "block", "--kind", "needs_input", ref.id, "Need a date")
        blocked = client.show(ref)
        self.assertTrue(blocked.needs_you)
        self.assertIn(UNBLOCK, actions(blocked))
        cli("--board", "demo", "unblock", ref.id)
        with self.assertRaisesRegex(RefreshRequired, "Ticket changed"):
            client.apply(blocked, UNBLOCK, "Stale answer")
        # Re-blocking with a different kind keeps it in blocked (same kind escalates to triage).
        cli("--board", "demo", "block", "--kind", "capability", ref.id, "New blocker")
        with self.assertRaisesRegex(RefreshRequired, "Ticket changed"):
            client.apply(blocked, UNBLOCK, "Also stale")
        self.assertEqual(client.apply(client.show(ref), UNBLOCK, "-Final answer").status, "ready")
        readback = client.show(ref)
        self.assertTrue(any("-Final answer" in note for note in readback.updates))
        self.assertFalse(any("Stale answer" in note or "Also stale" in note for note in readback.updates))
        client.apply(readback, COMMENT, "--a literal comment")
        self.assertTrue(any("--a literal comment" in note for note in client.show(ref).updates))


class TuiVerificationBadgeTests(unittest.TestCase):
    """ORP-3: TUI renders verification_status badges from in-memory fields only."""

    def test_activity_ticket_and_view_render_verification_badges(self) -> None:
        from omh.tui.kanban_view import KanbanView, activity_ticket
        from omh.tui.theme import DEFAULT_THEME

        def line_text(line) -> str:
            return "".join(span.text for span in line)

        for status in ("verified", "unverified", "failed"):
            row = {
                "lane_backend": "kanban",
                "board": "demo",
                "full_task_id": "t_1a2b3c4d",
                "action": "Verify receipt",
                "native_status": "review",
                "assignee": "mbot",
                "verification_status": status,
                "verified_commit_sha": "0123456789abcdef0123456789abcdef01234567",
            }
            ticket = activity_ticket(row)
            self.assertIsNotNone(ticket)
            assert ticket is not None
            self.assertEqual(ticket.verification_status, status)
            rendered = line_text(
                KanbanView._ticket_line(ticket, 80, "  › [bot] ", DEFAULT_THEME.text, DEFAULT_THEME.hint)
            )
            self.assertIn(f"[{status}]", rendered)

            view = KanbanView(KanbanClient({}), lambda: None, [ticket], activity=True)
            view.page = "details"
            view.selected = ticket
            detail_text = "\n".join(line_text(line) for line in view.inline_lines(80, 10, DEFAULT_THEME))
            self.assertIn(f"[{status}]", detail_text)
            if status == "verified":
                self.assertIn("0123456789ab", detail_text)

    def test_kanban_client_read_projects_verification_receipt_readonly(self) -> None:
        from pathlib import Path
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "kanban" / "boards" / "demo" / "kanban.db"
            db_path.parent.mkdir(parents=True)
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    "CREATE TABLE tasks ("
                    "id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT, "
                    "block_kind TEXT, claim_lock TEXT, worker_pid INTEGER, current_run_id INTEGER, "
                    "model_override TEXT, provider_override TEXT, priority INTEGER DEFAULT 0, "
                    "created_at REAL DEFAULT 1.0, updated_at REAL DEFAULT 1.0)"
                )
                conn.execute(
                    "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, started_at REAL, metadata TEXT)"
                )
                conn.execute(
                    "CREATE TABLE task_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, kind TEXT, payload TEXT)"
                )
                conn.execute(
                    "INSERT INTO tasks (id, title, status, assignee, current_run_id, updated_at) "
                    "VALUES ('t_1a2b3c4d', 'Verified', 'done', 'mbot', 7, 1.0)"
                )
                conn.execute(
                    "INSERT INTO task_runs (id, task_id, started_at, metadata) VALUES (7, 't_1a2b3c4d', 1.0, ?)",
                    (json.dumps({"head_sha": "0123456789abcdef0123456789abcdef01234567"}),),
                )
                receipt = {
                    "schema_version": "kanban_verification_receipt/v1",
                    "task_id": "t_1a2b3c4d",
                    "run_id": 7,
                    "commit_sha": "0123456789abcdef0123456789abcdef01234567",
                    "snapshot_mode": "detached_commit",
                    "dirty": False,
                    "checks_digest": "a" * 64,
                    "checks": [{
                        "check_id": "unit", "tier": "unit", "exit_code": 0,
                        "duration_ms": 10, "status": "passed", "artifact_refs": [],
                    }],
                    "ok": True,
                    "verified_at": "2026-12-10T10:00:00Z",
                }
                conn.execute(
                    "INSERT INTO task_events (task_id, kind, payload) VALUES ('t_1a2b3c4d', 'verification_receipt', ?)",
                    (json.dumps(receipt),),
                )
                conn.commit()
            finally:
                conn.close()
            client = KanbanClient({"HERMES_KANBAN_HOME": tmp})
            tickets = client.list("demo")
            self.assertEqual(len(tickets), 1)
            self.assertEqual(tickets[0].verification_status, "verified")
            self.assertEqual(tickets[0].verified_commit_sha, "0123456789abcdef0123456789abcdef01234567")


if __name__ == "__main__":
    unittest.main()

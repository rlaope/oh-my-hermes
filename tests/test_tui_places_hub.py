from __future__ import annotations

from _assertions import assert_contains, assert_excludes
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch
import tempfile
import time

from omh.tui.bot_board import BoardSnapshot, BoardView, Gateway, MessageRow, Profile, SessionRow
from omh.tui.escapes import strip_escapes
from omh.tui.kanban_actions import Ticket, TicketRef
from omh.tui.keys import CHAR, END, ENTER, ESCAPE, PAGE_DOWN, Key
from omh.tui.places_hub import SIZE_NOTICE, PlacesHub
from omh.tui.places_initiatives import (
    InitiativeCard, InitiativePreferenceStore, durable_card_key, project_initiatives, read_visits, visits_path,
    write_visits,
)
from omh.tui.places_reader import PlacesSnapshot, ReaderFence
from omh.tui.places_store import (
    ArtifactEntry, ArtifactsProjection, ExecutionRecord, InboxEntry, InboxProjection, InspectionVerdict,
    SignalsProjection, SourceState, SuggestionRecord, WatchSignalRecord,
)
from omh.tui.theme import DEFAULT_THEME, without_colour


OK = SourceState("fixture", "ok")
RUN = InboxEntry("run", "session", "job", "Morning report", 1, "Run preview", True, False)


def inbox(*rows: InboxEntry, fallback: bool = False) -> InboxProjection:
    return InboxProjection(rows, sum(row.unread for row in rows), OK, fallback)


def snapshot(view="inbox", **changes) -> PlacesSnapshot:
    return replace(PlacesSnapshot(view, ReaderFence("default", "local", "epoch", 1, view),
                                  InspectionVerdict("RESOLVED", "default", "local", "epoch"), "ok"), **changes)


def press(hub: PlacesHub, key: str, rows: int = 24) -> bool:
    return hub.handle_key(Key(CHAR, key), rows)


def draw(hub: PlacesHub, cols: int = 80, rows: int = 24, theme=DEFAULT_THEME) -> str:
    hub.invalidate()
    return strip_escapes(hub.frame(cols, rows, theme))


class PlacesHubTests(unittest.TestCase):
    def test_t_reads_the_source_chat_only_where_the_row_names_it(self) -> None:
        asked: list[tuple[str, str]] = []
        rows = (ArtifactEntry("a", "tool_output", "terminal output", "state.db", None, session_id="s-1"),
                ArtifactEntry("b", "conduit_page", "Page", "conduit", None))
        hub = PlacesHub("artifacts", on_source_transcript=lambda row, sid: asked.append((row, sid)))
        hub.take(snapshot("artifacts", artifacts=ArtifactsProjection(rows, OK)))
        self.assertIn("t transcript", draw(hub))
        press(hub, "t")
        self.assertEqual(asked, [("a", "s-1")])
        self.assertTrue(hub.take_source_transcript("a", (MessageRow("assistant", "the source answer", 0.0),)))
        self.assertIn("the source answer", draw(hub))
        hub.take(snapshot("artifacts", artifacts=ArtifactsProjection(rows, OK)))
        self.assertIn("the source answer", draw(hub))
        press(hub, "h")
        press(hub, "j")
        self.assertNotIn("t transcript", draw(hub))
        press(hub, "t")
        self.assertEqual(len(asked), 1)

    def test_c_copies_one_clean_line_from_the_selected_row(self) -> None:
        copied: list[str] = []
        path = ArtifactEntry("a", "tool_output", "Report", "tool", None, reference_path="/tmp/re\nport.md")
        for place, changes, label, want in (
            ("inbox", {"inbox": inbox(RUN)}, "c copy id", "session"),
            ("artifacts", {"artifacts": ArtifactsProjection((path,))}, "c copy path", "/tmp/re port.md"),
        ):
            with self.subTest(place=place):
                hub = PlacesHub(place, on_copy=lambda text: copied.append(text) or "Copied")
                hub.take(snapshot(place, **changes))
                self.assertIn(label, draw(hub, 120, 40))
                press(hub, "c")
                self.assertNotIn("\n", copied[-1])
                self.assertEqual(copied[-1].split(), want.split())
                self.assertIn("Copied", draw(hub, 120, 40))

    def test_c_says_so_when_there_is_nothing_to_copy(self) -> None:
        copied: list[str] = []
        bare = ArtifactEntry("a", "tool_output", "Report", "tool", None, preview_text="text only")
        hub = PlacesHub("artifacts", on_copy=lambda text: copied.append(text) or "Copied")
        hub.take(snapshot("artifacts", artifacts=ArtifactsProjection((bare,))))
        self.assertNotIn("c copy", draw(hub, 120, 40))
        press(hub, "c")
        self.assertEqual(copied, [])
        self.assertIn("nothing to copy", draw(hub, 120, 40))

    def test_one_row_per_job_and_e_unfolds_the_earlier_runs(self) -> None:
        runs = tuple(replace(RUN, id=f"run{n}", session_id=f"session{n}", delivered_at=n,
                             preview=f"result {n}", unread=n < 3) for n in (3, 2, 1))
        hub = PlacesHub("inbox")
        hub.take(snapshot(inbox=inbox(*runs)))
        folded = draw(hub, 80, 24)
        assert_contains(self, folded, "result 3", "2/3 unread", "e earlier runs")
        assert_excludes(self, folded, "result 2", "result 1")
        press(hub, "e")
        assert_contains(self, draw(hub, 80, 24), "↳", "result 2", "result 1", "e fold runs")
        press(hub, "j")
        press(hub, "e")  # from an earlier run it folds back to the job row
        self.assertEqual(hub.selected_id, "job:default:job")
        assert_excludes(self, draw(hub, 80, 24), "result 2")

    def test_the_selection_follows_a_job_that_gains_its_second_run(self) -> None:
        other = replace(RUN, id="other", job_id="other", job_name="Other job", delivered_at=5)
        first = replace(RUN, id="run1", delivered_at=1)
        hub = PlacesHub("inbox")
        hub.take(snapshot(inbox=inbox(other, first)))
        press(hub, "j")
        hub.take(snapshot(inbox=inbox(replace(RUN, id="run2", delivered_at=9), other, first)))
        self.assertEqual(hub.selected_id, "job:default:job")

    def test_the_job_row_stays_selected_when_a_new_run_lands(self) -> None:
        other = replace(RUN, id="other", job_id="other", job_name="Other job", delivered_at=5)
        first = replace(RUN, id="run1", delivered_at=1)
        second = replace(RUN, id="run2", delivered_at=2)
        hub = PlacesHub("inbox")
        hub.take(snapshot(inbox=inbox(other, second, first)))
        press(hub, "j")
        newest = replace(RUN, id="run9", delivered_at=9, preview="newest result")
        hub.take(snapshot(inbox=inbox(newest, other, second, first)))
        self.assertEqual(hub.selected_id, "job:default:job")
        assert_contains(self, draw(hub, 80, 24), "newest result", "3/3 unread")

    def test_compact_split_tiny_and_exit_first(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        compact = draw(hub)
        for label in ("[1] Inbox", "[2] Signals", "[3] Artifacts", "[4] Board", "[5] Bots"):
            self.assertIn(label, compact)
        self.assertIn("◆ Morning report", compact)
        assert_excludes(self, compact, "│")
        hub.handle_key(Key(ENTER), 24)
        self.assertIn("Run preview", draw(hub))
        self.assertTrue(hub.handle_key(Key(ESCAPE), 24))
        split = draw(hub, 120, 40)
        assert_contains(self, split, "│", "◆ Morning report", "Run preview", "q close · 1–5")
        self.assertEqual(hub.selected_id, RUN.id)
        tiny = draw(hub, 39, 9)
        self.assertIn(SIZE_NOTICE, tiny)
        self.assertNotIn("Morning report", tiny)
        self.assertFalse(hub.fits(39, 9))
        self.assertFalse(press(hub, "q"))

    def test_artifact_markup_and_hostile_controls_are_inert_in_each_layout(self) -> None:
        artifact = ArtifactEntry("artifact", "conduit_page", "Page", "conduit", None, preview_text=(
            "\x1b]8;;osc-secret\x07你好👩‍💻\x1b]8;;\x07\x1b[45m\x00\u202e\x1b_Gkitty-secret\x1b\\\n"
            "MEDIA:/tmp/report.png\n<script>not executed</script>"
        ))
        hub = PlacesHub("artifacts")
        hub.take(snapshot("artifacts", artifacts=ArtifactsProjection((artifact,))))
        hub.handle_key(Key(ENTER), 24)
        for cols, rows in ((80, 24), (120, 40)):
            with self.subTest(cols=cols):
                hub.invalidate()
                frame = hub.frame(cols, rows, DEFAULT_THEME)
                assert_contains(self, frame, "你好👩‍💻", "MEDIA:/tmp/report.png", "<script>not executed</script>")
                for bad in ("\x1b_G", "\x1b]8;", "kitty-secret", "osc-secret", "\x00", "\u202e", "[45m"):
                    self.assertNotIn(bad, frame)

    def test_no_color_and_reduced_motion_have_identical_settled_content(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN, replace(RUN, id="running", job_id="other", unread=False, running=True))))
        base = draw(hub, 120, 40)
        for env, theme in (({"NO_COLOR": "1"}, without_colour(DEFAULT_THEME)),
                           ({"OMH_TUI_REDUCED_MOTION": "1"}, DEFAULT_THEME)):
            with self.subTest(env=env), patch.dict("os.environ", env):
                self.assertEqual(draw(hub, 120, 40, theme), base)
                self.assertEqual(hub.frame(120, 40, theme), "")
        assert_contains(self, base, "◆", "○")

    def test_refresh_preserves_stable_selection_and_visible_list_anchor(self) -> None:
        rows = tuple(replace(RUN, id=str(n), job_id=f"job{n}", job_name=f"item-{n:02}") for n in range(50))
        hub = PlacesHub(target_id="30")
        hub.take(snapshot(inbox=inbox(*rows)))
        before = draw(hub)
        self.assertIn("❯ ◆ item-30", before)
        refreshed = (replace(RUN, id="new", job_id="prepended", job_name="Prepended"), *rows)
        hub.take(snapshot(inbox=inbox(*refreshed)))
        self.assertEqual(draw(hub), before.replace("31/50", "32/51").replace("50 unread", "51 unread"))
        self.assertEqual(hub.selected_id, "30")

    def test_transcript_append_keeps_anchor_until_user_scrolls_to_new_content(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        hub.handle_key(Key(ENTER), 24)
        messages = tuple(MessageRow("assistant", f"old message {n}", n) for n in range(30))
        self.assertTrue(hub.take_inbox_transcript(RUN, messages))
        draw(hub)
        press(hub, "g")
        draw(hub)
        hub.handle_key(Key(PAGE_DOWN), 24)
        before = draw(hub)
        self.assertNotIn("old message 0", before)
        hub.take_inbox_transcript(RUN, (*messages, MessageRow("user", "new message", 31)))
        after = draw(hub)
        self.assertIn("new below", after)
        self.assertNotIn("new message", after)
        self.assertIn("old message 10", before)
        self.assertIn("old message 10", after)
        hub.handle_key(Key(END), 24)
        tail = draw(hub)
        self.assertNotIn("new below", tail)
        self.assertIn("new message", tail)

    def test_first_transcript_load_is_not_new_below_even_after_esc(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        hub.handle_key(Key(ENTER), 24)
        messages = tuple(MessageRow("assistant", f"old message {n}", n) for n in range(30))
        self.assertTrue(hub.take_inbox_transcript(RUN, messages))
        self.assertNotIn("new below", draw(hub))
        hub.handle_key(Key(ESCAPE), 24)
        self.assertNotIn("new below", draw(hub))

    def test_confirmation_only_fires_on_fresh_y_and_disarms_on_boundaries(self) -> None:
        outcomes = []
        hub = PlacesHub(prepare_action=lambda key, target: "Mark read?",
                        on_confirm=lambda key, target: outcomes.append((key, target)))
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub)
        for cancel in (lambda: hub.handle_key(Key(ESCAPE), 24),
                       lambda: hub.handle_key(Key("focus-out"), 24),
                       lambda: hub.resize(120, 40),
                       lambda: press(hub, "2")):
            press(hub, "m")
            self.assertIn("Mark read? [y/Esc]", draw(hub))
            self.assertFalse(outcomes)
            cancel()
            press(hub, "y")
            self.assertFalse(outcomes)
            draw(hub)  # settle the new viewport before arming again
        press(hub, "1")
        hub.take(snapshot(inbox=inbox(RUN)))
        press(hub, "m")
        press(hub, "y")
        press(hub, "y")
        self.assertEqual(outcomes, [("m", RUN)])
        hub.take(snapshot(inbox=inbox(RUN, fallback=True)))
        press(hub, "m")
        self.assertIn("Read-only; mark-read unavailable", draw(hub))
        self.assertNotIn("[y/Esc]", draw(hub))

    def test_long_confirmation_keeps_its_answer_keys_on_narrow_screens(self) -> None:
        prompt = "Start a new chat about this run? " + "Your unsent draft stays. " * 4
        hub = PlacesHub(prepare_action=lambda key, target: prompt, on_confirm=lambda key, target: None)
        hub.take(snapshot(inbox=inbox(RUN)))
        for cols, rows in ((80, 24), (40, 10), (120, 40)):
            draw(hub, cols, rows)
            press(hub, "n", rows)
            self.assertIn("[y/Esc]", draw(hub, cols, rows))
            hub.handle_key(Key(ESCAPE), rows)

    def test_confirmation_question_wraps_whole_at_the_smallest_size(self) -> None:
        prompt = "Board team: create a triage ticket from this verified signal?"
        hub = PlacesHub(prepare_action=lambda key, target: prompt, on_confirm=lambda key, target: None)
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub, 40, 10)
        press(hub, "n", 10)
        shown = " ".join(draw(hub, 40, 10).split())
        self.assertIn(f"{prompt} [y/Esc]", shown)
        self.assertNotIn("q close", shown)

    def test_signal_glyphs_follow_health_and_put_what_needs_you_first(self) -> None:
        hub = PlacesHub()
        press(hub, "2")
        watches = tuple(WatchSignalRecord(name, name, name, health, "Summary") for name, health in (
            ("Napping", "paused"), ("Fine", "healthy_quiet"), ("Retrying", "retrying_transient"),
            ("Broken", "needs_action"),
        ))
        hub.take(snapshot("signals", signals=SignalsProjection(watches=watches)))
        shown = draw(hub)
        order = [shown.index(row) for row in ("! Broken", "○ Retrying", "● Fine", "· Napping")]
        self.assertEqual(order, sorted(order))

    def test_consumer_tabs_delegate_and_bots_drill_into_read_only_transcript(self) -> None:
        places, views = [], []
        hub = PlacesHub(on_place=places.append, on_bot_view=views.append)
        press(hub, "2")
        watch = WatchSignalRecord("watch", "job", "Daily watch", "needs_action", "Watch failed")
        hub.take(snapshot("signals", signals=SignalsProjection(watches=(watch,)), banner="Kept earlier data"))
        self.assertIn("Kept earlier data", draw(hub))
        self.assertIn("! Daily watch", draw(hub))
        press(hub, "]")
        press(hub, "]")
        hub.take(snapshot("board"))
        ticket = Ticket(TicketRef("default", "t_12345678"), "Review docs", "review", detail="Ticket detail")
        hub.take_board([ticket])
        self.assertIn("Ticket detail", draw(hub, 120, 40))
        press(hub, "5")
        hub.take(snapshot("bots"))
        profile = Profile("default", Path("/unused"), Gateway("running", True), display="Hermes")
        hub.take_bots(BoardSnapshot(BoardView(), (profile,)))
        self.assertIn("Hermes", draw(hub))
        for _ in range(2):
            hub.handle_key(Key(ENTER), 24)
        self.assertEqual(views, [BoardView("default")])
        session = SessionRow("session", "A session", "cli", 0, 1)
        hub.take_bots(BoardSnapshot(views[-1], (profile,), sessions=(session,)))
        for _ in range(2):
            hub.handle_key(Key(ENTER), 24)
        self.assertEqual(views[-1], BoardView("default", "session"))
        hub.take_bots(BoardSnapshot(views[-1], (profile,), (session,), messages=(MessageRow("user", "A message", 0),)))
        self.assertIn("A message", draw(hub))
        hub.handle_key(Key(ESCAPE), 24)
        self.assertEqual(views[-1], BoardView("default"))
        self.assertEqual(places, ["signals", "artifacts", "board", "bots"])

    def test_refresh_and_scope_failure_do_not_expose_stale_rows(self) -> None:
        refreshes = []
        hub = PlacesHub(on_refresh=refreshes.append)
        hub.take(snapshot(inbox=inbox(RUN)))
        press(hub, "r")
        self.assertEqual(refreshes, ["inbox"])
        press(hub, "2")
        press(hub, "1")
        self.assertNotIn("Morning report", draw(hub))
        denied = InspectionVerdict("ROTATED", "default", "local", "epoch", reason="scope changed")
        hub.take(snapshot(inspection=denied, status="source_unavailable", banner="Scope changed"))
        self.assertIn("Scope changed", draw(hub))
        self.assertNotIn("Morning report", draw(hub))

    def test_signals_dismiss_and_mute_confirm_disarm_and_hide_covered_rows(self) -> None:
        outcomes: list[tuple[str, object]] = []
        prompts = {"d": "Dismiss this signal locally?", "u": "Mute this suggestion rule?"}
        hub = PlacesHub("signals", prepare_action=lambda key, target: prompts.get(key),
                        on_confirm=lambda key, target: outcomes.append((key, target)))
        sug = SuggestionRecord("sug-1", "Weekly digest", "Add digest", "cron", "weekly-digest", "pending", 1.0)
        clean_exec = ExecutionRecord("exec-ok", "nightly", "completed", "cron", 1.0, 2.0, "", "delivered")
        card = InitiativeCard("default|epoch|local|suggestion|suggestion:weekly-digest", "suggestion:weekly-digest",
                              "suggestion", "signals", 2, "Pending suggestion: Weekly digest", "Add digest",
                              "cron_suggestions/default/cron/sug-1", connection_epoch="epoch")
        signals = SignalsProjection(executions=(clean_exec,), suggestions=(sug,), source_states=(OK,))
        hub.take(snapshot("signals", signals=signals, initiatives=(card,)))
        rendered = draw(hub)
        assert_contains(self, rendered, "Pending suggestion: Weekly digest", "d/u dismiss/mute")
        for key in ("d", "u"):
            for cancel in (lambda: hub.handle_key(Key(ESCAPE), 24),
                           lambda: hub.handle_key(Key("focus-out"), 24),
                           lambda: hub.resize(120, 40),
                           lambda: press(hub, "1")):
                press(hub, key)
                self.assertIn(f"{prompts[key]} [y/Esc]", draw(hub))
                cancel()
                press(hub, "y")
                self.assertFalse(outcomes)
                if hub.place != "signals":
                    press(hub, "2")
                    hub.take(snapshot("signals", signals=signals, initiatives=(card,)))
                draw(hub)
        press(hub, "d")
        press(hub, "y")
        press(hub, "y")
        press(hub, "u")
        press(hub, "y")
        self.assertEqual(outcomes, [("d", card), ("u", card)])
        # A muted card is one quiet last row, its covered raw suggestion gone; the clean report stays readable.
        muted_card = replace(card, status="muted", muted=True)
        hub.take(snapshot("signals", signals=signals, initiatives=(muted_card,)))
        after = draw(hub)
        self.assertEqual(after.count("Weekly digest"), 1)
        self.assertIn("· Muted: Pending suggestion: Weekly digest", after)
        self.assertLess(after.index("Unnamed cron job"), after.index("Weekly digest"))
        # Non-card rows cannot arm d/u.
        press(hub, "d")
        self.assertIn("Only an active signal can be dismissed.", draw(hub))
        press(hub, "u")
        self.assertNotIn("[y/Esc]", draw(hub))

    def test_one_muted_row_per_rule_offers_to_take_the_mute_back(self) -> None:
        def card(run: int, status: str = "muted") -> InitiativeCard:
            return InitiativeCard(f"c{run}", f"exec:nightly:{run}", "cron_execution", "signals", 1, f"야간 백업 실패 {run}",
                                  "boom", "cron", status=status, muted=status == "muted", job_id="nightly")

        asked = []
        hub = PlacesHub("signals", prepare_action=lambda key, target: asked.append((key, target)) or "Unmute?",
                        on_confirm=lambda key, target: None)
        hub.take(snapshot("signals", signals=SignalsProjection(), initiatives=(card(2), card(1))))
        shown = draw(hub)
        self.assertEqual(shown.count("Muted"), 1)
        assert_contains(self, shown, "Muted: 야간 백업 실패 2", "u unmute")
        self.assertNotIn("dismiss", shown)
        press(hub, "u")
        self.assertEqual(asked, [("u", card(2))])

    def test_a_dead_gateway_never_reads_as_running(self) -> None:
        hub = PlacesHub("bots")
        hub.take(snapshot("bots"))
        dead = Profile("default", Path("/unused"), Gateway("running", False, 4242), active=1)
        live = Profile("work", Path("/unused"), Gateway("running", True, 77), active=2, model="glm-5")
        served = Profile("side", Path("/unused"), Gateway("", False, problem="no gateway record"))
        hub.take_bots(BoardSnapshot(BoardView(), (dead, live, served)))
        shown = draw(hub, 120, 40)
        self.assertIn("! default  gateway not running", shown)
        self.assertIn("its record still says running (pid 4242 is gone)", " ".join(shown.replace("│", " ").split()))
        assert_contains(self, shown, "· work  gateway running", "· side  no gateway record")
        press(hub, "j")
        self.assertIn("pid 77 · 2 sessions active in 24 h · glm-5", draw(hub, 120, 40))
        # Served by the default home's live gateway, as the bot board says it.
        host = replace(live, name="default", gateway=Gateway("running", True, 77, served=("side",)))
        hub.take_bots(BoardSnapshot(BoardView(), (host, served)))
        self.assertIn("· side  served by the default gateway", draw(hub, 120, 40))

    def test_a_refresh_keeps_the_question_only_while_its_item_is_the_same(self) -> None:
        done = []
        hub = PlacesHub(prepare_action=lambda key, target: "Mark read?", on_confirm=lambda key, target: done.append(target))
        other = replace(RUN, id="other", job_id="other", session_id="other", job_name="Other run")
        hub.take(snapshot(inbox=inbox(RUN, other)))
        draw(hub)
        press(hub, "m")
        hub.take(snapshot(inbox=inbox(replace(other, id="new", job_id="new", session_id="new"), RUN, other), fetched_at=9.0))
        hub.take_inbox_transcript(RUN, (MessageRow("assistant", "arrived meanwhile", 0),))
        self.assertIn("Mark read? [y/Esc]", draw(hub))
        press(hub, "y")
        press(hub, "y")
        self.assertEqual(done, [RUN])
        # The item changed, or another one took its place: the question goes, and says so.
        for rows in ((replace(RUN, preview="Changed"), other), (other,)):
            hub.take(snapshot(inbox=inbox(RUN, other)))
            hub._pane.index = 0
            press(hub, "m")
            hub.take(snapshot(inbox=inbox(*rows)))
            self.assertIn("Something changed, so nothing was done.", draw(hub))
            press(hub, "y")
            self.assertEqual(done, [RUN])

    def test_footer_names_the_keys_of_the_selected_row(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        self.assertIn("m read · n new chat · s stage", draw(hub))
        hub.take(snapshot(inbox=inbox(replace(RUN, unread=False))))
        self.assertNotIn("m read", draw(hub))
        # At 80 columns every key of the row is whole, and what works everywhere gives way.
        card = InitiativeCard("c", "job:nightly", "cron_execution", "signals", 1, "야간 백업", "boom", "cron",
                              status="active", structured_diagnosis=True)
        hub = PlacesHub("signals")
        hub.take(snapshot("signals", signals=SignalsProjection(), initiatives=(card,)))
        self.assertTrue(draw(hub).rstrip().endswith("Enter open · d/u dismiss/mute · s stage · p ticket · ? more"))
        self.assertTrue(draw(hub, 120, 40).rstrip().endswith("p ticket · z snooze · r refresh · j/k move · ? more"))
        hub.ticket_board_ok = False
        self.assertNotIn("p ticket", draw(hub, 120, 40))

    def test_mouse_press_disarms_confirmation_and_detail_error_renders(self) -> None:
        from omh.tui.keys import BUTTON_LEFT, Mouse

        outcomes: list[tuple[str, object]] = []
        hub = PlacesHub("inbox", prepare_action=lambda key, target: "Mark read?" if key == "m" else None,
                        on_confirm=lambda key, target: outcomes.append((key, target)))
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub)
        press(hub, "m")
        self.assertIn("Mark read? [y/Esc]", draw(hub))
        hub.handle_mouse(Mouse(BUTTON_LEFT, 5, 5, True, False), 24, 1.0)
        press(hub, "y")
        self.assertFalse(outcomes)
        hub.handle_key(Key(ENTER), 24)
        self.assertTrue(hub.take_inbox_transcript(RUN, (), error="request timed out"))
        self.assertIn("Transcript unavailable: request timed out", draw(hub))

    def test_runs_of_one_job_differ_by_age_and_first_line(self) -> None:
        first = InboxEntry("a", "s1", "job", "Digest", 1, "## Disk is full\nmore", True, False)
        second = InboxEntry("b", "s2", "digest2", "Digest", 1, "\nAll green", True, False)
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(first, second)))
        screen = draw(hub, 80, 24)
        self.assertRegex(screen, r"Digest · \d+d ago · Disk is full")
        self.assertRegex(screen, r"Digest · \d+d ago · All green")

    def test_an_untitled_session_and_an_inbox_session_show_no_raw_id(self) -> None:
        raw = "local-dbc09a3ee2498a77c72575835b016f5c634231185940afdcef13b936f0d33b50"
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(InboxEntry("a", raw, "job", "Digest", 1, "p", True, False))))
        screen = draw(hub, 120, 24)
        self.assertNotIn(raw[:20], screen)
        self.assertIn("session …f0d33b50", screen)
        from omh.tui.places_hub import _session_title
        self.assertRegex(_session_title(SessionRow(raw, "", "cli", 1_800_000_000.0, 2)), r"^Untitled session · \d\d-\d\d")

    def test_artifact_rows_are_named_by_file_or_first_line(self) -> None:
        rows = (ArtifactEntry("a", "tool_output", "terminal output", "s", 1_800_000_000.0, preview_text="\n{\nbuild failed"),
                ArtifactEntry("b", "tool_output", "write_file output", "s", None, reference_path="/x/reports/audit.md"))
        hub = PlacesHub("artifacts")
        hub.take(snapshot("artifacts", artifacts=ArtifactsProjection(rows, OK)))
        screen = draw(hub, 80, 24)
        self.assertIn("build failed · ", screen)
        self.assertIn("reports/audit.md", screen)
        self.assertNotIn("terminal output", screen)

    def test_a_long_title_is_cut_before_the_state_and_wraps_in_the_detail(self) -> None:
        title = "Watch needs action: " + "a very long job name " * 4 + "END"
        watch = WatchSignalRecord("w", "job", title, "healthy_quiet", "summary")
        hub = PlacesHub("signals")
        hub.take(snapshot("signals", signals=SignalsProjection((watch,))))
        screen = draw(hub, 100, 24)
        row = next(line for line in screen.splitlines() if "Watch needs" in line)
        self.assertIn("healthy", row.split("│")[0])
        self.assertIn("END", screen)

    def test_split_view_marks_the_focused_pane_without_colour(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        theme = without_colour(DEFAULT_THEME)
        self.assertIn("❯ ◆ Morning report", draw(hub, 120, 24, theme))
        hub.handle_key(Key(ENTER), 24)
        screen = draw(hub, 120, 24, theme)
        self.assertIn("› ◆ Morning report", screen)
        self.assertIn("│❯Morning report", screen)

    def test_wheel_scrolls_the_split_pane_under_the_pointer(self) -> None:
        from omh.tui.keys import WHEEL_DOWN, Mouse

        long = replace(RUN, preview="head\n" + "\n".join(f"line {number:02d}" for number in range(60)))
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(long, InboxEntry("second", "other", "evening", "Evening report", 1, "Run preview", True, False))))
        draw(hub, 120, 24)
        hub.handle_mouse(Mouse(WHEEL_DOWN, 100, 8, True, False), 24, 1.0)
        screen = draw(hub, 120, 24)
        self.assertNotIn("line 00", screen)
        self.assertEqual(hub._pane.index, 0)
        hub.handle_key(Key(ENTER), 24)
        hub.handle_mouse(Mouse(WHEEL_DOWN, 5, 8, True, False), 24, 2.0)
        self.assertEqual((hub._pane.index, hub._pane.detail), (1, False))

    def test_a_transcript_opens_on_its_newest_message_and_says_what_is_left_out(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub)
        hub.handle_key(Key(ENTER), 24)
        messages = tuple(MessageRow("assistant", f"step {number:02d}", 1.0) for number in range(40))
        self.assertTrue(hub.take_inbox_transcript(RUN, messages))
        screen = draw(hub)
        self.assertIn("step 39", screen)
        self.assertNotIn("step 00", screen)
        press(hub, "g")
        self.assertIn("Only the last 40 messages are shown.", draw(hub))

    def test_detail_reads_without_markdown_marks_and_folds_tool_rows(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub)
        hub.handle_key(Key(ENTER), 24)
        messages = (MessageRow("tool", "terminal " + "x" * 400, 1.0),
                    MessageRow("assistant", "## Result\n**bold** `cmd` [the PR](https://example.test/1)", 2.0))
        self.assertTrue(hub.take_inbox_transcript(RUN, messages))
        screen = draw(hub)
        self.assertIn("bold cmd the PR", screen)
        for mark in ("**", "`", "##", "https://"):
            self.assertNotIn(mark, screen)
        self.assertLess(screen.count("x"), 90)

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

    def test_long_lists_show_a_position_and_slash_searches_them(self) -> None:
        rows = tuple(InboxEntry(f"r{n}", "s", f"job{n}", f"Report {n:02d}", 1, "p", True, False) for n in range(40))
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(*rows)))
        self.assertIn("1/40", draw(hub))
        for key in "/report 3":
            press(hub, key)
        self.assertEqual(hub.selected_id, "r30")
        hub.handle_key(Key(ENTER), 24)
        press(hub, "n")
        self.assertEqual(hub.selected_id, "r31")
        press(hub, "N")
        self.assertEqual(hub.selected_id, "r30")
        self.assertIn("match 1/10", draw(hub))
        self.assertTrue(hub.handle_key(Key(ESCAPE), 24))
        self.assertNotIn("match", draw(hub))

    def test_the_footer_keeps_more_and_question_mark_lists_every_key(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        footer = draw(hub, 40, 10).splitlines()[-1]
        self.assertIn("q close", draw(hub, 40, 10))
        self.assertIn("? more", footer)
        press(hub, "?", 10)
        screen = draw(hub, 40, 10)
        for key in ("m read", "n new chat", "s stage", "r refresh"):
            self.assertIn(key, screen)
        press(hub, "?", 10)
        self.assertIn("Morning report", draw(hub, 40, 10))

    def test_every_tab_keeps_a_name_on_narrow_screens(self) -> None:
        for place, expected in (("artifacts", "[1]Inb [2]Sig [3]Artifacts [4]Brd [5]Bot"),
                                ("inbox", "[1]Inbox [2]Sig [3]Art [4]Brd [5]Bot")):
            hub = PlacesHub(place)
            self.assertIn(expected, draw(hub, 40, 10))
        self.assertIn("[5] Bots", draw(PlacesHub(), 58, 20))

    def test_loading_and_empty_screens_say_what_works(self) -> None:
        hub = PlacesHub()
        press(hub, "2")
        screen = draw(hub)
        self.assertIn("Reading…", screen)
        self.assertNotIn("Enter open", screen)
        self.assertNotIn("j/k", screen)
        hub.take(snapshot("signals"))
        self.assertIn("Nothing needs you.", draw(hub))

    def test_a_snooze_hides_repeats_until_it_ends_and_u_wakes_it(self) -> None:
        card = InitiativeCard("c", "job:n", "cron_execution", "signals", 1, "Backup failed", "boom", "cron",
                              last_seen_at=5.0)
        store = InitiativePreferenceStore()
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "prefs.json"
            self.assertTrue(store.snooze(durable_card_key(card), time.time() + 3600))
            self.assertTrue(store.save(path))
            reloaded = InitiativePreferenceStore()
            reloaded.sync(path)

        def projected(seen: float, later: float = 0) -> InitiativeCard:
            return project_initiatives(previous=(replace(card, last_seen_at=seen),),
                                       muted_keys=reloaded.snapshot()[1], now=time.time() + later)[0]

        self.assertEqual(projected(9999.0).status, "dismissed")  # a repeat stays hidden
        self.assertEqual(projected(9999.0, later=7200).status, "active")
        hub = PlacesHub("signals", prepare_action=lambda key, target: "Sure?", on_confirm=lambda key, target: None)
        hub.take(snapshot("signals", signals=SignalsProjection(), initiatives=(projected(5.0),)))
        screen = draw(hub, 120, 40)
        assert_contains(self, screen, "Snoozed: Backup failed", "until ", "u wake")
        self.assertTrue(reloaded.restore(durable_card_key(card)))
        self.assertEqual(projected(5.0).status, "active")

    def test_z_is_offered_only_on_an_active_signal(self) -> None:
        card = InitiativeCard("c", "job:n", "cron_execution", "signals", 1, "Backup failed", "boom", "cron")
        asked: list[str] = []
        hub = PlacesHub("signals", prepare_action=lambda key, target: asked.append(key) or "Snooze?",
                        on_confirm=lambda key, target: None)
        hub.take(snapshot("signals", signals=SignalsProjection(), initiatives=(card,)))
        self.assertIn("z snooze", draw(hub, 120, 40))
        press(hub, "z")
        self.assertEqual(asked, ["z"])
        self.assertIn("Snooze? [y/Esc]", draw(hub, 120, 40))

    def test_rows_newer_than_the_last_visit_say_new_and_stay_unread(self) -> None:
        old = replace(RUN, id="old", job_id="old", job_name="Old job", delivered_at=10)
        fresh = replace(RUN, id="fresh", job_id="fresh", job_name="Fresh job", delivered_at=30)
        hub = PlacesHub("inbox", visited={"inbox": 20.0})
        hub.take(snapshot(inbox=inbox(fresh, old)))
        screen = draw(hub, 80, 24)
        self.assertEqual(screen.count("new · Unread"), 1)
        self.assertIn("new · Unread", screen.split("Old job")[0])  # on the newer row only
        self.assertEqual(screen.count("Unread"), 2)  # looking marked nothing read
        self.assertEqual(hub.looked, {"inbox"})
        first = PlacesHub("inbox")  # no earlier visit: nothing is called new
        first.take(snapshot(inbox=inbox(fresh, old)))
        assert_excludes(self, draw(first, 80, 24), "new · ")

    def test_visits_survive_a_reload_and_a_broken_file_marks_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = visits_path(Path(root) / "default.json")
            self.assertEqual(read_visits(path), {})
            write_visits(path, {"inbox": 5.0})
            write_visits(path, {"signals": 7.0})
            self.assertEqual(read_visits(path), {"inbox": 5.0, "signals": 7.0})
            path.write_text("{half", encoding="utf-8")
            self.assertEqual(read_visits(path), {})

    def test_needs_you_lists_both_tabs_and_enter_opens_the_row(self) -> None:
        card = InitiativeCard(id="card", incident_key="card", source="cron_incident", place="signals", urgency=1,
                              title="Backup failed", summary="disk full", attribution="cron")
        hub = PlacesHub("signals")
        hub.take_needs(snapshot(inbox=inbox(RUN)), snapshot("signals", initiatives=(card,)))
        hub.show_needs()
        screen = draw(hub, 80, 24)
        self.assertLess(screen.index("Backup failed"), screen.index("Morning report"))  # failure before unread
        assert_contains(self, screen, "Needs you · 2", "Enter open", "q close")
        assert_excludes(self, screen, "Reading…")
        press(hub, "j")
        hub.handle_key(Key(ENTER, ""), 24)
        self.assertEqual(hub.place, "inbox")
        hub.take(snapshot(inbox=inbox(RUN)))
        self.assertTrue(hub._pane.detail)
        self.assertEqual(hub._pane.selected.target, RUN)
        press(hub, "0")
        assert_contains(self, draw(hub, 40, 10), "Needs you", "q close")
        press(hub, "3")
        assert_excludes(self, draw(hub, 80, 24), "Needs you")

    def test_a_dismissed_signal_can_be_brought_back(self) -> None:
        store = InitiativePreferenceStore()
        store.dismiss("key", 5.0)
        self.assertTrue(store.restore("key"))
        self.assertEqual(store.snapshot()[0], {})
        card = InitiativeCard("c", "job:n", "cron_execution", "signals", 1, "Backup failed", "boom", "cron",
                              status="dismissed", dismissed=True)
        hub = PlacesHub("signals")
        hub.take(snapshot("signals", signals=SignalsProjection(), initiatives=(card,)))
        screen = draw(hub)
        self.assertIn("Dismissed: Backup failed", screen)
        self.assertIn("u restore", screen)

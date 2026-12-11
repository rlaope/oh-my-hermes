"""Unified BotBoard Watches tab, Activity & proof detail, `/` filter, 10-source template picker, and `/watches`."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from omh.maintenance.watch_view import (
    CONSUMER_HEALTH_LABELS,
    CONSUMER_HEALTH_STATES,
    NEVER_RAN_SUBTEXT,
    WATCH_SOURCES,
    build_watches_view,
)
from omh.tui.bot_board import (
    BoardSnapshot,
    BoardView,
    BotBoard,
    Gateway,
    Profile,
    read_watches,
    watch_detail_lines,
    watches_lines,
)
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, RIGHT, TAB, Key, Paste
from omh.tui.theme import DEFAULT_THEME
from test_tui_bot_board import FakeReader, FixtureRoot, NOW, commands, lines_text, send
from test_tui_modes import make_app


def _sample_proof_payload() -> dict:
    return {
        "schema_version": "omh_cron_proof/v1",
        "hermes_root": "/tmp/hermes",
        "generated_at": "2026-12-09T06:00:00Z",
        "state": "ok",
        "profiles": [
            {
                "profile": "default",
                "state": "ok",
                "jobs": [
                    {
                        "id": "job-action",
                        "name": "Slack #ops watch",
                        "schedule": "every 5m",
                        "enabled": True,
                        "health_state": "needs_action",
                        "execution_state": "ok",
                        "delivery_state": "silent_green",
                        "monitor_script": "channel_watch_slack.py",
                        "deliver": "telegram:123",
                        "last_run_at": "2026-12-09T05:55:00Z",
                        "next_run_at": "2026-12-09T06:00:00Z",
                        "monitor_signal": {
                            "kind": "refused",
                            "reason": "not_in_channel",
                            "silent_green": True,
                        },
                        "executions": [
                            {"id": f"ex-{i}", "status": "ok", "finished_at": f"2026-12-09T05:{50 - i}:00Z"}
                            for i in range(7)
                        ],
                        "incidents": [
                            {
                                "id": f"inc-{i}",
                                "state": "open",
                                "failure_type": "silent_green",
                                "error": f"err-{i}",
                            }
                            for i in range(6)
                        ],
                    },
                    {
                        "id": "job-retry",
                        "name": "GitHub CI watch",
                        "schedule": "every 15m",
                        "enabled": True,
                        "health_state": "retrying_transient",
                        "execution_state": "retrying",
                        "delivery_state": "pending",
                        "retry_pending": {"attempt": 2, "at": "06:05Z", "cause": "429 rate limit"},
                    },
                    {
                        "id": "job-never",
                        "name": "Linear urgent watch",
                        "schedule": "every 60m",
                        "enabled": True,
                        "health_state": "never_ran",
                        "execution_state": "no_recorded_execution",
                        "delivery_state": "none",
                    },
                ],
            },
            {
                "profile": "mbot",
                "state": "ok",
                "jobs": [
                    {
                        "id": "job-paused",
                        "name": "Gmail vip watch",
                        "schedule": "0 9 * * 1-5",
                        "enabled": False,
                        "paused_reason": "user paused",
                        "health_state": "paused",
                        "execution_state": "no_recorded_execution",
                        "delivery_state": "none",
                    },
                ],
            },
        ],
    }


def _sample_snapshot(view: BoardView | None = None) -> BoardSnapshot:
    v = view or BoardView()
    wv = build_watches_view(_sample_proof_payload())
    profiles = (
        Profile(
            name="default",
            home=Path("/tmp/hermes"),
            gateway=Gateway("running", True, pid=101),
            model="anthropic/claude-sonnet-4",
            watch_counts={"total": 3, "needs_action": 1, "retrying_transient": 1, "healthy_quiet": 1, "paused": 0},
        ),
        Profile(
            name="mbot",
            home=Path("/tmp/hermes/profiles/mbot"),
            gateway=Gateway("stopped", False),
            model="openai/gpt-5",
            watch_counts={"total": 1, "needs_action": 0, "retrying_transient": 0, "healthy_quiet": 0, "paused": 1},
        ),
    )
    return BoardSnapshot(v, profiles, read_at=NOW, watches_view=wv)


class WatchesUnitTests(unittest.TestCase):
    def test_board_view_backward_compatible_defaults(self) -> None:
        v0 = BoardView()
        self.assertEqual((v0.profile, v0.session, v0.tab, v0.watch_key), ("", "", "bots", None))
        v1 = BoardView("default", "s1")
        self.assertEqual((v1.profile, v1.session, v1.tab, v1.watch_key), ("default", "s1", "bots", None))

    def test_read_watches_soft_fails_on_io_and_sqlite_errors(self) -> None:
        for exc in (OSError("boom"), ValueError("bad"), sqlite3.OperationalError("locked")):
            with self.subTest(exc=exc):
                with patch("omh.maintenance.cron_proof.cron_proof_payload", side_effect=exc):
                    self.assertIsNone(read_watches(Path("/tmp/hermes"), now=NOW))

    def test_watches_tab_renders_four_consumer_groups_and_truthful_never_ran(self) -> None:
        snap = _sample_snapshot(BoardView(tab="watches"))
        lines, _span, keys = watches_lines(snap, ("default", "job-action"), NOW, 120, DEFAULT_THEME)
        text = "\n".join(lines_text(lines))
        positions = [text.index(CONSUMER_HEALTH_LABELS[s]) for s in CONSUMER_HEALTH_STATES]
        self.assertEqual(positions, sorted(positions))
        self.assertIn(NEVER_RAN_SUBTEXT, text)
        self.assertIn("Silent-green", text)
        self.assertEqual(
            keys,
            [
                ("default", "job-action"),
                ("default", "job-retry"),
                ("default", "job-never"),
                ("mbot", "job-paused"),
            ],
        )

    def test_watch_detail_shows_execution_vs_delivery_signal_retry_and_bounded_runs_incidents(self) -> None:
        snap = _sample_snapshot(BoardView(tab="watches", watch_key=("default", "job-action")))
        text = "\n".join(lines_text(watch_detail_lines(snap, ("default", "job-action"), NOW, 120, DEFAULT_THEME)))
        self.assertIn("Activity & proof", text)
        self.assertIn("Execution: ok", text)
        self.assertIn("Delivery: silent_green", text)
        self.assertIn("silent-green (refused: not_in_channel)", text)
        self.assertIn("ex-0", text)
        self.assertIn("ex-4", text)
        self.assertNotIn("ex-5", text)
        self.assertIn("inc-0", text)
        self.assertIn("inc-4", text)
        self.assertNotIn("inc-5", text)

        never_text = "\n".join(lines_text(watch_detail_lines(snap, ("default", "job-never"), NOW, 120, DEFAULT_THEME)))
        self.assertIn(NEVER_RAN_SUBTEXT, never_text)

        retry_text = "\n".join(lines_text(watch_detail_lines(snap, ("default", "job-retry"), NOW, 120, DEFAULT_THEME)))
        self.assertIn("attempt 2", retry_text)
        self.assertIn("429 rate limit", retry_text)

    def test_watch_detail_reads_local_intent_link(self) -> None:
        from tempfile import TemporaryDirectory
        from omh.system.paths import OmhPaths
        from omh.workflows.recurring_intents import bind_recurring_intent_cron, build_recurring_intent, write_recurring_intent

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = OmhPaths(root / "omh", root / "hermes")
            intent = bind_recurring_intent_cron(
                build_recurring_intent("check daily", intent_id="daily-intent"),
                profile="default", job_id="job-action", bound_by="operator", binding_surface="cli",
            )
            write_recurring_intent(paths, intent)
            with patch("omh.maintenance.cron_proof.cron_proof_payload", return_value=_sample_proof_payload()):
                view = read_watches(paths.hermes_home, now=NOW, omh_home=paths.omh_home)
            key = ("default", "job-action")
            snapshot = BoardSnapshot(BoardView(tab="watches", watch_key=key), (), watches_view=view)
            text = "\n".join(lines_text(watch_detail_lines(snapshot, key, NOW, 120, DEFAULT_THEME)))
            self.assertIn("Recurring intent: daily-intent", text)
            self.assertIn("Drift: paused_mismatch", text)

    def test_only_watch_detail_resolves_the_local_intent_store(self) -> None:
        from omh.tui.bot_board import read_board

        root = Path("/fixture/hermes")
        home = Path("/fixture/home")
        explicit = Path("/fixture/explicit-omh")
        with (
            patch("omh.tui.bot_board.board_homes", return_value=("default", [("default", root)])),
            patch("omh.tui.bot_board.read_messaging", return_value={}),
            patch("omh.tui.bot_board.read_profile", return_value=Profile("default", root, Gateway("running", True))),
            patch("omh.tui.bot_board.read_watches", return_value=None) as watches,
            patch.object(Path, "home", return_value=home),
        ):
            browse = BoardView(tab="watches")
            detail = BoardView(tab="watches", watch_key=("default", "job-action"))
            read_board({}, browse, NOW)
            watches.assert_called_once_with(root, now=NOW, omh_home=None)
            watches.reset_mock()
            read_board({}, detail, NOW)
            watches.assert_called_once_with(root, now=NOW, omh_home=home / ".omh")
            watches.reset_mock()
            read_board({"OMH_HOME": str(explicit)}, detail, NOW)
            watches.assert_called_once_with(root, now=NOW, omh_home=explicit)

    def test_tabs_hl_filter_esc_and_highlight_preservation_across_refresh(self) -> None:
        views: list[BoardView] = []
        board = BotBoard("bots", show=views.append, clock=lambda: NOW)
        board.take(_sample_snapshot())

        # Tab / 1 / 2 switching
        board.handle_key(Key(TAB), 24)
        self.assertEqual(board.view.tab, "watches")
        board.handle_key(Key(CHAR, "1"), 24)
        self.assertEqual(board.view.tab, "bots")
        board.handle_key(Key(CHAR, "2"), 24)
        self.assertEqual(board.view.tab, "watches")

        # Navigate to second watch, open with l, go back with h
        board.take(_sample_snapshot(board.view))
        board.frame(100, 24, DEFAULT_THEME)
        board.handle_key(Key(DOWN), 24)
        self.assertEqual(board.highlighted_watch, ("default", "job-retry"))
        board.handle_key(Key(CHAR, "l"), 24)
        self.assertEqual(board.view.watch_key, ("default", "job-retry"))
        board.handle_key(Key(CHAR, "h"), 24)
        self.assertIsNone(board.view.watch_key)

        # Refresh preserves highlight by (profile, job_id)
        board.take(_sample_snapshot(board.view))
        board.frame(100, 24, DEFAULT_THEME)
        self.assertEqual(board.highlighted_watch, ("default", "job-retry"))

        # `/` live-filter, Enter keeps filter, first Esc clears filter before _back()
        board.handle_key(Key(CHAR, "/"), 24)
        for ch in "paused":
            board.handle_key(Key(CHAR, ch), 24)
        board.handle_key(Key(ENTER), 24)
        board.frame(100, 24, DEFAULT_THEME)
        self.assertEqual(board._visible_watch_keys(), [("mbot", "job-paused")])
        self.assertTrue(board.handle_key(Key(ESCAPE), 24))
        self.assertEqual(board._active_filter(), "")
        self.assertFalse(board.handle_key(Key(ESCAPE), 24))

        # Bots tab `/` filter + Esc clears filter
        board.view = BoardView(tab="bots")
        board.take(_sample_snapshot(board.view))
        board.handle_key(Key(CHAR, "/"), 24)
        for ch in "mbot":
            board.handle_key(Key(CHAR, ch), 24)
        board.handle_key(Key(ENTER), 24)
        self.assertEqual([p.name for p in board._visible_profiles()], ["mbot"])
        self.assertTrue(board.handle_key(Key(ESCAPE), 24))
        self.assertEqual(board._active_filter(), "")

    def test_footer_always_contains_read_only(self) -> None:
        board = BotBoard("bots", clock=lambda: NOW)
        board.take(_sample_snapshot())
        for setup in (
            lambda: setattr(board, "view", BoardView(tab="bots")),
            lambda: setattr(board, "view", BoardView(tab="watches")),
            lambda: setattr(board, "view", BoardView(tab="watches", watch_key=("default", "job-action"))),
            board.open_new_watch,
        ):
            setup()
            footer_text = "\n".join(lines_text(board.footer("1-10/10", DEFAULT_THEME)))
            self.assertIn("read-only", footer_text)
            self.assertIn("read-only", lines_text(board.footer("1-10/10", DEFAULT_THEME))[1][:20])

    def test_watch_detail_stages_worktree_remediation_only_for_needs_action(self) -> None:
        for key, should_stage in (("job-action", True), ("job-quiet", False)):
            with self.subTest(key=key):
                board = BotBoard("bots", view=BoardView(tab="watches", watch_key=("default", key)))
                board.take(_sample_snapshot(board.view))
                self.assertEqual(board.handle_key(Key(CHAR, "e"), 24), not should_stage)
                if should_stage:
                    self.assertIn("omh watches remediate default:job-action", board.pending_draft or "")
                    self.assertIn("without `--create-ticket`", board.pending_draft or "")
                else:
                    self.assertIsNone(board.pending_draft)
                self.assertIn("read-only", "\n".join(lines_text(board.footer("1-6/6", DEFAULT_THEME))))

    def test_watch_detail_hands_off_actions_and_stages_drafts_without_running_them(self) -> None:
        target = ("default", "job-action")
        for key in ("a", "f", "x"):
            with self.subTest(key=key):
                refresh = Mock()
                board = BotBoard("bots", view=BoardView(tab="watches", watch_key=target), refresh=refresh)
                board.take(_sample_snapshot(board.view))
                self.assertFalse(board.handle_key(Key(CHAR, key), 24))
                if key == "a":
                    self.assertEqual(board.pending_watch_action_target, target)
                    self.assertIsNone(board.pending_draft)
                else:
                    self.assertIsNone(board.pending_watch_action_target)
                    self.assertIn("`job-action`", board.pending_draft or "")
                    self.assertIn("`default`", board.pending_draft or "")
                refresh.assert_not_called()

    def test_narrow_watch_detail_keeps_read_only_visible(self) -> None:
        board = BotBoard("bots", view=BoardView(tab="watches", watch_key=("default", "job-action")))
        board.take(_sample_snapshot(board.view))
        self.assertIn("read-only", board.frame(40, 20, DEFAULT_THEME))

    def test_watch_detail_slash_search_preserves_keys_and_read_only_footer(self) -> None:
        refreshes = 0

        def on_refresh() -> None:
            nonlocal refreshes
            refreshes += 1

        board = BotBoard(
            "bots",
            refresh=on_refresh,
            clock=lambda: NOW,
            view=BoardView(tab="watches", watch_key=("default", "job-action")),
        )
        board.take(_sample_snapshot(board.view))
        board.frame(100, 12, DEFAULT_THEME)

        # Typing `/` enters search; `q`, `h`, `r`, `1`, `2` stay in search query instead of navigating/refreshing
        self.assertTrue(board.handle_key(Key(CHAR, "/"), 12))
        self.assertTrue(board.search_active)
        for ch in "qh1r":
            self.assertTrue(board.handle_key(Key(CHAR, ch), 12))
        self.assertEqual(board.view.watch_key, ("default", "job-action"))
        self.assertEqual(refreshes, 0)
        self.assertEqual(board._search_query, "qh1r")

        # Cancel, then search for real detail text (`token_rejected` / `Recent runs`) and verify read-only stays intact
        self.assertTrue(board.handle_key(Key(ESCAPE), 12))
        self.assertFalse(board.search_active)
        self.assertEqual(board.view.watch_key, ("default", "job-action"))

        self.assertTrue(board.handle_key(Key(CHAR, "/"), 12))
        for ch in "token":
            self.assertTrue(board.handle_key(Key(CHAR, ch), 12))
        self.assertTrue(board.handle_key(Key(ENTER), 12))
        self.assertFalse(board.search_active)
        self.assertEqual(board._search_query, "token")
        rendered = board.frame(100, 12, DEFAULT_THEME)
        self.assertIn("/token", rendered)
        self.assertIn("read-only", rendered)

        # First Esc clears committed search before second Esc backs out to Watches list
        self.assertTrue(board.handle_key(Key(ESCAPE), 12))
        self.assertEqual(board._search_query, "")
        self.assertEqual(board.view.watch_key, ("default", "job-action"))
        self.assertTrue(board.handle_key(Key(ESCAPE), 12))
        self.assertIsNone(board.view.watch_key)

    def test_list_level_ctrl_d_u_f_b_navigation(self) -> None:
        board = BotBoard("bots", clock=lambda: NOW, view=BoardView(tab="watches"))
        board.take(_sample_snapshot(board.view))
        board.frame(100, 6, DEFAULT_THEME)
        self.assertEqual(board.watch_index, 0)
        board.handle_key(Key(CHAR, "d", ctrl=True), 6)
        self.assertGreater(board.watch_index, 0)
        board.handle_key(Key(CHAR, "u", ctrl=True), 6)
        self.assertEqual(board.watch_index, 0)
        board.handle_key(Key(CHAR, "f", ctrl=True), 6)
        self.assertGreater(board.watch_index, 0)
        board.handle_key(Key(CHAR, "b", ctrl=True), 6)
        self.assertEqual(board.watch_index, 0)

    def test_template_picker_lists_10_sources_and_stages_prompt(self) -> None:
        board = BotBoard("bots", clock=lambda: NOW, view=BoardView(tab="watches"))
        board.take(_sample_snapshot(board.view))
        board.handle_key(Key(CHAR, "n"), 24)
        board.frame(100, 30, DEFAULT_THEME)
        source_screen = "\n".join(lines_text(board.lines))
        self.assertIn("10 sources", source_screen)
        self.assertEqual(len(WATCH_SOURCES), 10)
        # Pick source 1 (Slack)
        board.handle_key(Key(CHAR, "1"), 24)
        # Type target "#ops", Tab to What, type "outages", Tab to Interval, Right -> 15m
        for ch in "#ops":
            board.handle_key(Key(CHAR, ch), 24)
        board.handle_key(Key(TAB), 24)
        for ch in "outages":
            board.handle_key(Key(CHAR, ch), 24)
        board.handle_key(Key(TAB), 24)
        board.handle_key(Key(RIGHT), 24)
        board.frame(100, 30, DEFAULT_THEME)
        # Enter stages prompt and returns False (closes board)
        self.assertFalse(board.handle_key(Key(ENTER), 24))
        self.assertEqual(
            board.pending_draft,
            "Watch Slack #ops and tell me first when a post is about: outages. Check every 15 min.",
        )

    def test_a_paste_types_into_the_template_field_and_the_list_filter(self) -> None:
        board = BotBoard("bots", clock=lambda: NOW, view=BoardView(tab="watches"))
        board.take(_sample_snapshot(board.view))
        board.handle_key(Key(CHAR, "/"), 24)
        board.handle_key(Key(CHAR, "a"), 24)
        board.handle_key(Paste("lpha\nbeta"), 24)
        self.assertEqual(board._active_filter(), "alpha beta")
        board.handle_key(Key(ESCAPE), 24)
        board.handle_key(Key(CHAR, "n"), 24)
        board.handle_key(Key(CHAR, "1"), 24)  # Slack: the target field owns the keys
        board.handle_key(Paste("https://x.slack.com/archives/C1"), 24)
        board.handle_key(Key(TAB), 24)
        board.handle_key(Paste("outages"), 24)
        self.assertFalse(board.handle_key(Key(ENTER), 24))
        self.assertEqual(
            board.pending_draft,
            "Watch Slack https://x.slack.com/archives/C1 and tell me first when a post is about: outages. "
            "Check every 5 min.",
        )

    def test_template_picker_enter_opens_selected_source_form(self) -> None:
        board = BotBoard("bots", clock=lambda: NOW, view=BoardView(tab="watches"))
        board.take(_sample_snapshot(board.view))
        board.handle_key(Key(CHAR, "n"), 24)
        # Move down twice (Slack -> Discord -> GitHub) and open form via Enter
        board.handle_key(Key(CHAR, "j"), 24)
        board.handle_key(Key(CHAR, "j"), 24)
        self.assertTrue(board.handle_key(Key(ENTER), 24))
        board.frame(100, 30, DEFAULT_THEME)
        form_screen = "\n".join(lines_text(board.lines))
        self.assertIn("GitHub", form_screen)
        self.assertIn("Target", form_screen)


class WatchesAppTests(FixtureRoot):
    def app(self):
        FakeReader.instances = []
        app, client = make_app(environ=self.environ)
        app.make_board_reader = FakeReader
        return app, client

    def test_watches_command_opens_watches_tab_with_zero_gateway_calls(self) -> None:
        app, client = self.app()
        send(app, "/watches")
        self.assertIsInstance(app.pager, BotBoard)
        self.assertEqual(app.pager.view.tab, "watches")
        self.assertEqual(commands(app), [])
        self.assertEqual(client.calls, [])

    def test_watches_new_stages_into_vim_insert_and_guards_live_draft(self) -> None:
        app, client = self.app()
        app.composer.set_vim(True)

        # Empty draft: stages directly and enters Vim INSERT mode even if composer was in NORMAL
        send(app, "/watches new")
        self.assertIsInstance(app.pager, BotBoard)
        app.composer.normal = True
        app._on_input(Key(CHAR, "1"))  # Slack
        app._on_input(Key(ENTER))  # stage placeholder prompt
        self.assertIsNone(app.pager)
        self.assertTrue(app.composer.text.startswith("Watch Slack "))
        self.assertTrue(app.composer.vim)
        self.assertFalse(app.composer.normal)
        self.assertEqual(client.calls, [])

        # Live draft non-empty (e.g. entered via `n` from Watches tab or `:watches new`):
        # Cancel / Keep draft preserves live draft
        app.composer.replace(0, len(app.composer.text), "existing draft")
        app._watches("new")
        app._on_input(Key(CHAR, "1"))
        app._on_input(Key(ENTER))
        self.assertTrue(app.local_questions, "confirm prompt must guard live draft")
        app.slot_opened_at = 0.0  # past slot arming guard
        app._on_input(Key(ENTER))  # answer confirm prompt (Keep draft)
        self.assertEqual(app._draft().text, "existing draft")

        # Live draft non-empty: Replace draft overwrites and enters Vim INSERT mode
        app._watches("new")
        app._draft().normal = True
        app._on_input(Key(CHAR, "3"))  # GitHub
        app._on_input(Key(ENTER))
        app.slot_opened_at = 0.0  # past slot arming guard
        app._on_input(Key(DOWN))  # Replace draft
        app._on_input(Key(ENTER))
        self.assertTrue(app._draft().text.startswith("Watch GitHub PR/CI "))
        self.assertTrue(app._draft().vim)
        self.assertFalse(app._draft().normal)
        self.assertEqual(client.calls, [])

    def test_watches_lazy_import_does_not_load_bot_board_until_opened(self) -> None:
        code = (
            "import sys\nfrom test_tui_modes import make_app\n"
            "app, _client = make_app()\napp._take_board()\napp._render()\n"
            "print('omh.tui.bot_board' in sys.modules)"
        )
        done = subprocess.run(
            [sys.executable, "-P", "-c", code],
            capture_output=True,
            text=True,
            timeout=120,
            env={
                **os.environ,
                "PYTHONPATH": os.pathsep.join([str(Path(__file__).parent), os.environ.get("PYTHONPATH", "")]),
            },
        )
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "False"), done.stderr)


if __name__ == "__main__":
    unittest.main()

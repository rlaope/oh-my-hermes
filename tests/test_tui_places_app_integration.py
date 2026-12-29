"""Drive Places through App input, gateway dispatch, and the UI callback drain."""
from dataclasses import replace
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from _assertions import assert_contains
from _kanban_stock import isolated_stock_command, isolated_stock_env
from _test_temp_root import make_test_tempdir
from test_tui_modes import make_app
from test_tui_muscle_memory import answer_call, send, sent
from test_tui_late_answers import RESUMED_B, run
from omh.tui.app import DRAFT_KEPT_NOTICE, DRAFT_WITH_IMAGES_KEPT_NOTICE, Attachment
from omh.tui.gateway import Event, Response, ServerRequest
from omh.tui.keys import CHAR, ENTER, ESCAPE, Key
from omh.tui.places_hub import PlacesHub
from test_tui_bot_board import write_store
from omh.tui.places_initiatives import InitiativeCard, InitiativePreferenceStore, preferences_path, read_visits, visits_path


class PlacesAppTests(unittest.TestCase):
    def setUp(self):
        root = make_test_tempdir(prefix="places-app-")
        self.addCleanup(root.cleanup)
        self.home = Path(root.name)
        self.app, self.client = make_app(environ={"HERMES_HOME": root.name, "OMH_HOME": root.name})
        self.app.shared_gateway = self.app._places_change_events = True
        self.addCleanup(self.app._stop_places)

    def key(self, char, *, ctrl=False):
        self.app._on_input(Key(CHAR, char, ctrl=ctrl))

    def until(self, predicate):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self.app._take_places()
            if predicate():
                return
            time.sleep(0.005)
        self.fail(f"Places did not settle; gateway methods: {[method for method, _ in self.client.calls]}")

    def inbox(self, title="Morning report", *, count=1, running=False):
        self.until(lambda: len(sent(self.client, "inbox.list")) == count)
        answer_call(self.app, self.client, "inbox.list", {"items": [{"session_id": "run-1",
            "job_name": title, "preview": "Reference preview", "unread": True, "running": running}],
            "unread_count": 1})
        self.until(lambda: self.app.pager is not None and self.app.pager.place == "inbox"
                   and self.app._places_cache.get("inbox") is not None
                   and self.app._places_cache["inbox"].inbox.items[0].job_name == title)

    def test_open_live_refresh_close_and_slash_links(self):
        send(self.app, "/inbox")
        self.inbox()
        self.assertIsInstance(self.app.pager, PlacesHub)
        self.app._on_event(Event("cron.changed", None, {"job_name": "not projection data"}))
        self.inbox("Updated report", count=2)
        self.app._render()
        self.assertIn("Updated report", "\n".join(self.app.terminal.screen.lines()))
        screen = "\n".join(self.app.terminal.screen.lines())
        self.assertIn("1 unread", screen)
        self.assertNotIn("continuation", screen)
        reader = self.app._places_reader
        self.key("q")
        self.assertIsNone(self.app.pager)
        self.assertIsNone(reader.current_fence())
        self.app._on_event(Event("cron.changed", None, {}))
        self.app._take_places()
        self.assertEqual(len(sent(self.client, "inbox.list")), 2)
        for command, place in (("/signals", "signals"), ("/artifacts", "artifacts"),
                               ("/places board", "board"), ("/places bots", "bots")):
            with self.subTest(command=command):
                send(self.app, command)
                self.assertEqual(self.app.pager.place, place)
                self.key("q")

    def test_board_preview_shows_the_ticket_body_and_comments(self):
        with sqlite3.connect(self.home / "kanban.db") as db:
            db.executescript("""
                CREATE TABLE tasks (id TEXT, title TEXT, status TEXT, assignee TEXT, block_kind TEXT,
                    claim_lock TEXT, worker_pid INTEGER, current_run_id INTEGER, model_override TEXT,
                    provider_override TEXT, priority INTEGER, created_at INTEGER, body TEXT, result TEXT,
                    last_failure_error TEXT);
                CREATE TABLE task_runs (id INTEGER, task_id TEXT, summary TEXT, started_at INTEGER,
                    ended_at INTEGER, metadata TEXT);
                CREATE TABLE task_comments (id INTEGER, task_id TEXT, author TEXT, body TEXT, created_at INTEGER);
                CREATE TABLE task_events (id INTEGER, task_id TEXT, kind TEXT, payload TEXT, run_id INTEGER);
                INSERT INTO tasks (id, title, status, body) VALUES
                    ('t_1234abcd', 'Plan the release', 'todo', 'Ship the changelog first');
                INSERT INTO task_comments VALUES (1, 't_1234abcd', 'writer', 'Draft is ready', 1);
            """)
        db.close()
        for cols, keys in ((120, ()), (80, (ENTER,))):  # split previews at once; narrow after Enter
            with self.subTest(cols=cols):
                self.app, self.client = make_app(cols=cols, environ={"HERMES_HOME": str(self.home),
                                                                    "OMH_HOME": str(self.home)})
                self.addCleanup(self.app._stop_places)
                send(self.app, "/places board")

                def screen():
                    self.app._render()
                    return "\n".join(self.app.terminal.screen.lines())

                self.until(lambda: "Plan the release" in screen())
                for key in keys:
                    self.app._on_input(Key(key, ""))
                assert_contains(self, screen(), "Ship the changelog first", "writer: Draft is ready")

    def test_ctrl_s_ranks_unread_and_preserves_composer(self):
        self.app.composer.replace(0, 0, "unsent draft")
        self.app.composer.caret = 3
        before = self.app._draft_version(), self.app.composer.caret, tuple(self.app.queued), self.app.slot
        self.key("s", ctrl=True)
        self.until(lambda: len(sent(self.client, "inbox.list")) == 1)
        answer_call(self.app, self.client, "inbox.list", {"items": [{"session_id": "run-1",
            "job_name": "Morning report", "unread": True}], "unread_count": 1})
        self.until(lambda: self.app.pager.place == "inbox")
        self.key("3")
        self.key("q")
        self.assertEqual((self.app._draft_version(), self.app.composer.caret, tuple(self.app.queued), self.app.slot), before)

    def test_ctrl_s_opens_needs_you_and_enter_opens_the_run(self):
        self.key("s", ctrl=True)
        row = {"session_id": "run-1", "job_name": "Morning report", "unread": True}
        self.until(lambda: len(sent(self.client, "inbox.list")) == 1)
        answer_call(self.app, self.client, "inbox.list", {"items": [row], "unread_count": 1})
        self.until(lambda: self.app.pager.in_needs)
        self.app._render()
        screen = "\n".join(self.app.terminal.screen.lines())
        assert_contains(self, screen, "Needs you · 1", "Morning report", "Enter open")
        self.app._on_input(Key(ENTER, ""))
        self.assertFalse(self.app.pager.in_needs)
        self.assertEqual(self.app.pager.place, "inbox")

    def test_bare_places_lands_by_urgency_like_ctrl_s(self):
        self.app._places_last = "board"
        send(self.app, "/places")
        self.until(lambda: len(sent(self.client, "inbox.list")) == 1)
        answer_call(self.app, self.client, "inbox.list", {"items": [], "unread_count": 0})
        self.until(lambda: "signals" in self.app._places_cache)  # cached once both reads are ranked
        self.assertEqual(self.app.pager.place, "board")  # nothing urgent: the last Place, not Inbox

    def test_t_on_a_tool_output_shows_the_chat_it_came_from(self):
        write_store(self.home, [("s-src", "cli", "Release notes", 1_800_000_000.0, 1_800_000_000.0, 2)], [
            ("s-src", "tool", "build failed in step 3", "terminal", None, 1_800_000_000.0, 1),
            ("s-src", "assistant", "I reverted the flag and it passes", None, None, 1_800_000_001.0, 1),
        ])
        app, client = make_app(cols=80, environ={"HERMES_HOME": str(self.home), "OMH_HOME": str(self.home)})
        self.app, self.client = app, client
        self.addCleanup(app._stop_places)
        send(app, "/artifacts")

        def screen():
            app._render()
            return "\n".join(app.terminal.screen.lines())

        self.until(lambda: "t transcript" in screen())
        self.key("t")
        self.until(lambda: "I reverted the flag and it passes" in screen())
        self.assertFalse(sent(client, "session.resume"))

    def test_tool_rows_in_a_run_transcript_show_their_name_and_preview(self):
        send(self.app, "/inbox")
        self.inbox()
        self.app._on_input(Key(ENTER, ""))
        self.until(lambda: len(sent(self.client, "session.transcript")) == 1)
        answer_call(self.app, self.client, "session.transcript", {"rows": [
            {"role": "tool", "name": "terminal", "context": "pytest -q"},
            {"role": "assistant", "text": "Report ready"}]})
        self.app._render()
        screen = "\n".join(self.app.terminal.screen.lines())
        assert_contains(self, screen, "terminal: pytest -q", "Report ready")

    def test_mark_read_requires_fresh_confirmation_and_refuses_running_row(self):
        send(self.app, "/inbox")
        self.inbox(running=True)
        self.key("m")
        self.key("y")
        self.assertFalse(sent(self.client, "inbox.read"))
        self.app._on_event(Event("sessions.changed", None, {}))
        self.inbox("Finished report", count=2)
        self.key("m")
        self.assertFalse(sent(self.client, "inbox.read"))
        self.key("y")
        self.key("y")
        self.assertEqual(len(sent(self.client, "inbox.read")), 1)
        self.assertEqual(sent(self.client, "inbox.read")[0]["session_id"], "run-1")

    def test_an_event_keeps_the_question_and_y_acts_once_on_the_item_shown(self):
        send(self.app, "/inbox")
        self.inbox()
        self.app._render()
        self.key("m")
        self.app._on_event(Event("sessions.changed", None, {}))
        self.app._render()
        self.assertIn("Mark this Inbox run read? [y/Esc]", "\n".join(self.app.terminal.screen.lines()))
        self.inbox(count=2)  # the read the event started, with the same run in it
        for _ in range(3):
            self.key("y")
        self.assertEqual([row["session_id"] for row in sent(self.client, "inbox.read")], ["run-1"])
        # Refused by the gateway: said here, where the person is, not behind Places in Chat.
        answer_call(self.app, self.client, "inbox.read", error={"code": -32000, "message": "no"})
        self.app._render()
        self.assertIn("Could not mark this Inbox run read.", "\n".join(self.app.terminal.screen.lines()))

    def test_an_event_that_changes_the_item_withdraws_the_question_and_says_so(self):
        send(self.app, "/inbox")
        self.inbox()
        self.app._render()
        self.key("m")
        self.app._on_event(Event("sessions.changed", None, {}))
        self.inbox("Another report", count=2)
        self.app._render()
        self.assertIn("Something changed, so nothing was done.", "\n".join(self.app.terminal.screen.lines()))
        self.key("y")
        self.assertFalse(sent(self.client, "inbox.read"))

    def test_a_half_typed_vim_command_ends_at_places_and_the_draft_stays(self):
        composer = self.app.composer
        composer.replace(0, 0, "hello world again")
        composer.set_vim(True)
        self.app._on_input(Key(ESCAPE))
        for pending in ("d", "2d", "c"):
            with self.subTest(pending=pending):
                composer.caret = 6
                for char in pending:
                    self.key(char)
                self.key("s", ctrl=True)
                self.assertIsInstance(self.app.pager, PlacesHub)
                self.key("q")
                self.assertEqual((composer.text, composer.caret), ("hello world again", 6))
                self.key("w")
                self.assertEqual((composer.text, composer.caret), ("hello world again", 12))

    def test_closed_places_drops_a_count_an_event_made_doubtful(self):
        send(self.app, "/signals")
        self.key("q")
        self.app.set_places_counts(inbox=3, signals=2)
        self.app._on_event(Event("sessions.changed", None, {}))
        self.assertEqual((self.app._places_inbox, self.app._places_signals), (0, 2))
        self.app._on_event(Event("cron.changed", None, {}))
        self.assertEqual((self.app._places_inbox, self.app._places_signals), (0, 0))
        # With no live events nothing would ever take the count back, so it does not outlive the hub.
        self.app._places_change_events = False
        send(self.app, "/signals")
        self.app.set_places_counts(signals=2)
        self.key("q")
        self.assertEqual(self.app._places_signals, 0)

    def test_new_chat_question_says_the_chat_is_empty(self):
        send(self.app, "/inbox")
        self.inbox()
        self.app._render()
        self.key("n")
        self.app._render()
        self.assertIn("Start a new empty chat? It only names this run; your draft stays. [y/Esc]",
                      "\n".join(self.app.terminal.screen.lines()))

    def test_staging_requires_confirmation_and_revalidates_changed_draft(self):
        send(self.app, "/inbox")
        self.inbox()
        self.app.composer.replace(0, 0, "my draft")
        self.key("s")
        self.assertEqual(self.app.composer.text, "my draft")
        self.app.composer.replace(0, 2, "our")
        self.key("y")
        self.assertEqual(self.app.composer.text, "our draft")
        self.key("s")
        self.key("y")
        self.assertIsNone(self.app.pager)
        self.assertIn("Reference preview", self.app.composer.text)
        self.assertEqual([method for method, _ in self.client.calls], ["inbox.list"])

    def test_new_chat_never_resumes_or_sends_the_run(self):
        send(self.app, "/inbox")
        self.inbox()
        self.key("n")
        self.assertFalse(sent(self.client, "session.create"))
        self.key("y")
        self.assertIsNone(self.app.pager)
        self.assertEqual([method for method, _ in self.client.calls], ["inbox.list", "session.create"])
        self.assertNotIn("run-1", str(sent(self.client, "session.create")[0]))

    def test_new_chat_is_refused_while_a_reply_runs(self):
        send(self.app, "a question")
        self.assertTrue(self.app._busy())
        send(self.app, "/inbox")
        self.inbox()
        self.key("n")
        self.app._render()
        self.assertIn("A new chat opens from an Inbox run, once Chat is idle.",
                      "\n".join(self.app.terminal.screen.lines()))
        self.key("y")
        self.assertIsInstance(self.app.pager, PlacesHub)
        self.assertFalse(sent(self.client, "session.create"))

    def test_an_approval_closes_places_and_no_key_typed_there_answers_it(self):
        send(self.app, "/inbox")
        self.inbox()
        self.key("m")
        self.app._on_server_request(ServerRequest("srq-1", "approval", {
            "session_id": self.app.sid, "command": "rm -rf ./build", "description": "recursive delete"}))
        self.assertIsNone(self.app.pager)
        self.assertIsNone(self.app._places_reader)
        self.key("y")
        self.assertIsNotNone(self.app.slot)
        self.assertFalse(sent(self.client, "inbox.read"))
        self.app._render()
        self.assertIn("rm -rf ./build", "\n".join(self.app.terminal.screen.lines()))

    def test_a_session_switch_closes_places(self):
        rid = run(self.app, "/sessions s-b")
        send(self.app, "/signals")
        self.app.set_places_counts(inbox=1, signals=1)
        self.assertIsInstance(self.app.pager, PlacesHub)
        self.app._on_response(Response(rid, dict(RESUMED_B), None))
        self.assertEqual(self.app.sid, "live-b")
        self.assertIsNone(self.app.pager)
        self.assertIsNone(self.app._places_reader)
        self.assertEqual((self.app._places_inbox, self.app._places_signals), (0, 0))

    def test_staging_keeps_the_draft_and_says_what_brings_it_back(self):
        composer = self.app.composer
        for with_image in (False, True):
            with self.subTest(with_image=with_image):
                composer.replace(0, len(composer.text), "my draft ")
                if with_image:
                    composer.insert_image("[Image #1]", Attachment("/tmp/shot.png", "shot.png", "", label="[Image #1]"))
                draft = composer.text, dict(composer.images)
                send_count = len(sent(self.client, "inbox.list"))
                self.app._open_places("inbox")
                self.inbox(count=send_count + 1)
                self.key("s")
                self.key("y")
                self.assertIn("Reference preview", composer.text)
                self.assertEqual(composer.history[-1], "my draft [Image #1]" if with_image else "my draft")
                notices = [block.text for block in self.app.transcript.blocks if hasattr(block, "text")]
                self.assertEqual(notices[-1], DRAFT_WITH_IMAGES_KEPT_NOTICE if with_image else DRAFT_KEPT_NOTICE)
                self.key("_", ctrl=True)
                self.assertEqual((composer.text, composer.images), draft)

    def test_a_failing_watch_is_on_the_chip_once(self):
        send(self.app, "/signals")
        self.until(lambda: self.app._places_reader.take() is not None)
        snap = self.app._places_reader.take()
        watch = InitiativeCard("w", "watch:job", "watch", "signals", 1, "Watch needs action", "", "watch/default/job")
        incident = InitiativeCard("i", "incident:job", "cron_incident", "signals", 1, "Cron incident", "", "cron")
        for cards, signals in (((watch,), 0), ((watch, incident), 1)):
            self.app._count_places(replace(snap, initiatives=cards), None)
            self.assertEqual(self.app._places_signals, signals)

    def _board(self, slug, **meta):
        directory = self.home / "kanban" / "boards" / slug
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "board.json").write_text(json.dumps(meta), encoding="utf-8")

    def _select_board(self, slug):
        (self.home / "kanban").mkdir(exist_ok=True)
        (self.home / "kanban" / "current").write_text(slug, encoding="utf-8")

    def _diagnosed_signal(self):
        send(self.app, "/signals")
        self.until(lambda: self.app._places_cache.get("signals") is not None)
        reader = self.app._places_reader
        snap = reader.take()
        card = InitiativeCard("watch-1", "watch:job", "watch", "signals", 1, "Watch failed", "Diagnosed",
                              "watch/default/job", connection_epoch=snap.fence.connection_epoch,
                              structured_diagnosis=True)
        snap = replace(snap, initiatives=(card,), status="ok")
        patcher = patch.object(reader, "take", return_value=snap)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app.pager.take(snap)

    def _screen(self):
        self.app._render()
        return "\n".join(self.app.terminal.screen.lines())

    def _promotion_notices(self):
        return [block.text for block in self.app.transcript.blocks if "Kanban" in getattr(block, "text", "")
                or "promote" in getattr(block, "text", "")]

    def test_promotion_names_and_targets_the_current_board_after_confirmation(self):
        self._board("team", default_workdir=str(self.home))
        self._select_board("team")
        with patch("omh.tui.kanban_actions.KanbanClient.create_triage_worktree_ticket",
                   return_value={"task_id": "ticket-123"}) as create:
            self._diagnosed_signal()
            self.until(lambda: "p ticket" in self._screen())
            self.key("p")
            self.assertIn("Board team: create a triage ticket", self._screen())
            create.assert_not_called()
            self.key("y")
            self.until(lambda: not self.app._places_promotion)
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs["board"], "team")
        self.assertNotIn("assignee", create.call_args.kwargs)
        self.assertIn("team:ticket-123", self._promotion_notices()[-1])

    def test_no_usable_board_hides_the_key_and_creates_nothing(self):
        def archived():
            self._board("team", archived=True, default_workdir=str(self.home))
            self._select_board("team")

        def broken():
            self._select_board("gone")

        def fenced():
            self._board("team", default_workdir=str(self.home))
            self._select_board("team")
            self.app.environ = {**self.app.environ, "HERMES_KANBAN_TASK": "t_12345678"}

        for name, arrange in (("archived", archived), ("broken", broken), ("fenced", fenced)):
            with self.subTest(name):
                self.setUp()
                arrange()
                with patch("omh.tui.kanban_actions.KanbanClient.create_triage_worktree_ticket") as create:
                    self._diagnosed_signal()
                    for thread in threading.enumerate():
                        if thread.name == "omh-places-ticket-board":
                            thread.join(3)
                    self.app._take_places()
                    self.assertIn("s stage", self._screen())
                    self.assertNotIn("p ticket", self._screen())
                    self.key("p")
                    self.assertNotIn("[y/Esc]", self._screen())
                    self.key("y")
                    self.assertFalse(self.app._places_promotion)
                create.assert_not_called()

    def test_board_with_no_repository_still_offers_the_key(self):
        self._board("team")
        self._select_board("team")
        self._diagnosed_signal()
        self.until(lambda: "p ticket" in self._screen())
        self.key("p")
        self.assertIn("Board team: create a triage ticket", self._screen())

    def test_board_switched_between_question_and_y_creates_nothing(self):
        self._board("team", default_workdir=str(self.home))
        self._board("other", default_workdir=str(self.home))
        self._select_board("team")
        with patch("omh.tui.kanban_actions.KanbanClient.create_triage_worktree_ticket") as create:
            self._diagnosed_signal()
            self.key("p")
            self._select_board("other")
            self.key("y")
            self.assertFalse(self.app._places_promotion)
            self.assertIn("Something changed, so nothing was done.", self._screen())
        create.assert_not_called()

    def test_promotion_creates_the_ticket_through_stock_hermes_on_a_temporary_home(self):
        self._promote_through_stock("--default-workdir", str(self.home), workspace="worktree")

    def test_board_with_no_repository_gets_a_plain_triage_ticket_from_stock_hermes(self):
        self._promote_through_stock(workspace="scratch")

    def _promote_through_stock(self, *board_args, workspace):
        stock = isolated_stock_command()
        if stock is None or os.name == "nt":
            self.skipTest("Isolated stock Hermes checkout not present")
        command, overrides = stock
        env = isolated_stock_env(self.home, overrides)
        wrapper = self.home / "bin" / "hermes"
        wrapper.parent.mkdir()
        wrapper.write_text(f'#!/bin/sh\nexec {shlex.join(command)} "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)

        def cli(*args):
            done = subprocess.run([*command, "kanban", *args], env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
            return done.stdout

        cli("boards", "create", "team", *board_args, "--switch")
        self.app.environ = {**env, "OMH_HOME": str(self.home),
                            "PATH": f"{wrapper.parent}{os.pathsep}{env.get('PATH', '')}"}
        self._diagnosed_signal()
        self.key("p")
        self.assertIn("Board team:", self._screen())
        self.key("y")
        deadline = time.monotonic() + 60
        while self.app._places_promotion and time.monotonic() < deadline:
            self.app._take_places()
            time.sleep(0.02)
        self.assertIn("Kanban triage ticket: team:", self._promotion_notices()[-1])
        tasks = json.loads(cli("--board", "team", "list", "--json"))
        self.assertEqual(
            [(t["title"], t["status"], t["assignee"], t["workspace_kind"]) for t in tasks],
            [("Watch failed", "triage", None, workspace)])

    def test_standalone_is_read_only_and_ignores_live_events(self):
        self.app.shared_gateway = self.app._places_change_events = False
        send(self.app, "/inbox")
        self.until(lambda: self.app._places_cache.get("inbox") is not None)
        reader = self.app._places_reader
        with patch.object(reader, "invalidate", wraps=reader.invalidate) as invalidate:
            self.app._on_event(Event("cron.changed", None, {}))
            invalidate.assert_not_called()
        self.key("m")
        self.key("y")
        self.assertEqual(self.client.calls, [])

    @staticmethod
    def _seed_signals_home(hermes_home: Path) -> None:
        cron_dir = hermes_home / "cron"
        cron_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(cron_dir / "executions.db")
        try:
            conn.execute(
                "CREATE TABLE cron_incidents ("
                "id TEXT, job_id TEXT, error_sig TEXT, state TEXT, failure_type TEXT, "
                "first_seen_at TEXT, last_seen_at TEXT, error TEXT, output_file TEXT, commit_sha TEXT)"
            )
            conn.execute(
                "INSERT INTO cron_incidents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "inc-1",
                    "nightly-backup",
                    "disk-full",
                    "open",
                    "runtime",
                    "2026-12-23T08:00:00+00:00",
                    "2026-12-23T09:00:00+00:00",
                    "Backup disk full",
                    "",
                    "",
                ),
            )
            conn.execute(
                "CREATE TABLE executions ("
                "id TEXT, job_id TEXT, status TEXT, source TEXT, started_at TEXT, "
                "finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT, commit_sha TEXT)"
            )
            conn.execute(
                "INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "exec-clean-1",
                    "daily-report",
                    "completed",
                    "cron",
                    "2026-12-23T07:00:00+00:00",
                    "2026-12-23T07:05:00+00:00",
                    "",
                    "delivered",
                    "",
                    "",
                ),
            )
            conn.commit()
        finally:
            conn.close()
        (cron_dir / "suggestions.json").write_text(
            json.dumps([
                {
                    "id": "sug-1",
                    "title": "Add weekly digest",
                    "description": "Summarize weekly cron reports",
                    "source": "cron",
                    "dedup_key": "weekly-digest",
                    "status": "pending",
                    "created_at": "2026-12-23T10:00:00+00:00",
                }
            ]),
            encoding="utf-8",
        )

    def test_signals_dismiss_and_mute_confirm_persist_and_reload_from_disk(self):
        hermes_dir = make_test_tempdir(prefix="places-hermes-")
        omh_dir = make_test_tempdir(prefix="places-omh-")
        self.addCleanup(hermes_dir.cleanup)
        self.addCleanup(omh_dir.cleanup)
        hermes_home = Path(hermes_dir.name)
        omh_home = Path(omh_dir.name)
        self._seed_signals_home(hermes_home)

        app, client = make_app(environ={"HERMES_HOME": str(hermes_home), "OMH_HOME": str(omh_home)})
        app.shared_gateway = app._places_change_events = True
        self.addCleanup(app._stop_places)

        def press_on(target_app, char, *, ctrl=False):
            target_app._on_input(Key(CHAR, char, ctrl=ctrl))

        def wait_on(target_app, predicate):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                target_app._take_places()
                if predicate():
                    return
                time.sleep(0.005)
            self.fail("Places did not settle")

        def screen_text(target_app) -> str:
            target_app._render()
            return "\n".join(target_app.terminal.screen.lines())

        send(app, "/signals")
        wait_on(app, lambda: app._places_cache.get("signals") is not None and len(app._places_cache["signals"].initiatives) == 2)
        self.assertEqual(app._places_signals, 2)
        before = screen_text(app)
        self.assertIn("Backup disk full", before)
        assert_contains(self, before, "Pending suggestion: Add weekly digest", "Unnamed cron job · ")

        def resize_terminal() -> None:
            app.terminal.screen.resize(40, 120)
            app._on_resize()

        # Confirmation must disarm on Esc, focus loss, resize, and Place switch.
        for cancel in (
            lambda: app._on_input(Key(ESCAPE)),
            lambda: app._on_input(Key("focus-out")),
            resize_terminal,
            lambda: press_on(app, "1"),
        ):
            press_on(app, "d")
            self.assertIn("Dismiss this signal here? It comes back if it happens again. [y/Esc]", screen_text(app))
            cancel()
            press_on(app, "y")
            if app.pager.place != "signals":
                press_on(app, "2")
                wait_on(app, lambda: app.pager.place == "signals" and not app.pager._pane.loading)
        self.assertEqual(app._places_signals, 2)

        # Snooze it through the app, wake it from its row at the end, and it is back.
        press_on(app, "z")
        self.assertIn("Snooze this signal here for 24 hours, repeats included? u wakes it. [y/Esc]", screen_text(app))
        press_on(app, "y")
        self.assertIn("Snoozed: Unnamed cron", screen_text(app))
        self.assertEqual(app._places_signals, 1)
        press_on(app, "G")
        press_on(app, "u")
        press_on(app, "y")
        self.assertNotIn("Snoozed:", screen_text(app))
        self.assertEqual(app._places_signals, 2)
        press_on(app, "g")

        # Dismiss the first active signal (cron incident) through real hub key handling.
        press_on(app, "d")
        press_on(app, "y")
        after_dismiss = screen_text(app)
        self.assertIn("Dismissed: Unnamed cron job", after_dismiss)
        self.assertIn("Pending suggestion: Add weekly digest", after_dismiss)
        self.assertEqual(app._places_signals, 1)

        # Mute the pending suggestion rule through real hub key handling.
        press_on(app, "u")
        self.assertIn("Underlying reports stay readable. [y/Esc]", screen_text(app))
        press_on(app, "y")
        after_mute = screen_text(app)
        self.assertIn("Muted: Pending suggestion: Add weekly", after_mute)
        # Underlying completed report remains readable in Signals and Inbox.
        self.assertIn("daily-report", after_mute)
        self.assertEqual(app._places_signals, 0)

        reader = app._places_reader
        assert reader is not None
        self.assertTrue(reader.wait_idle())
        press_on(app, "q")
        # Closing remembers which places were looked at, so the next open can mark what is new.
        prefs = preferences_path(omh_home, "default")
        assert prefs is not None
        self.assertIn("signals", read_visits(visits_path(prefs)))
        # Quiet chip in Chat reflects the 0 active signals count.
        self.assertEqual((app._places_inbox, app._places_signals), (0, 0))

        # Preferences persisted strictly under OMH_HOME (never Hermes config or SQLite DB).
        prefs_file = preferences_path(omh_home, "default")
        assert prefs_file is not None
        self.assertTrue(prefs_file.is_file())
        self.assertFalse((hermes_home / "tui").exists())
        reloaded_store = InitiativePreferenceStore()
        reloaded_store.sync(prefs_file)
        dismissed, muted_keys = reloaded_store.snapshot()
        self.assertEqual(len(dismissed), 1)
        self.assertIn("profile:default|suggestion:weekly-digest", muted_keys)

        # Restart with a fresh App instance: preferences reload from disk off render thread and still hold.
        app2, client2 = make_app(environ={"HERMES_HOME": str(hermes_home), "OMH_HOME": str(omh_home)})
        app2.shared_gateway = app2._places_change_events = True
        self.addCleanup(app2._stop_places)
        send(app2, "/signals")
        wait_on(app2, lambda: app2._places_cache.get("signals") is not None)
        restarted_screen = screen_text(app2)
        self.assertIn("Dismissed: Unnamed cron job", restarted_screen)
        assert_contains(self, restarted_screen, "Muted: Pending suggestion: Add weekly", "Unnamed cron job · ")
        self.assertEqual(app2._places_signals, 0)
        # `u` on the muted row takes the mute back, here and on disk; muting it again keeps the rest of this test.
        press_on(app2, "G")
        for asked, count in (("Unmute this signal rule here? What it hid shows again. [y/Esc]", 1),
                             ("Underlying reports stay readable. [y/Esc]", 0)):
            press_on(app2, "u")
            self.assertIn(asked, screen_text(app2))
            press_on(app2, "y")
            self.assertEqual(app2._places_signals, count)
            assert app2._places_reader is not None
            self.assertTrue(app2._places_reader.wait_idle())
            reloaded_store.sync(prefs_file)
            self.assertEqual(len(reloaded_store.snapshot()[1]), 1 - count)
            press_on(app2, "g")
        press_on(app2, "q")

        # Ctrl+S ranking skips dismissed/muted signals and lands on unread Inbox (keeping Inbox report readable).
        press_on(app2, "s", ctrl=True)
        # The first read ranks the landing; arriving on Inbox re-reads it under a new fence.
        for reads in (1, 2):
            wait_on(app2, lambda: len(sent(client2, "inbox.list")) == reads)
            answer_call(app2, client2, "inbox.list", {
                "items": [{"session_id": "run-1", "job_name": "Weekly digest report",
                           "preview": "Underlying report body", "unread": True}],
                "unread_count": 1,
            })
        wait_on(app2, lambda: app2.pager is not None and app2.pager.place == "inbox" and not app2.pager._pane.loading)
        self.assertIn("Weekly digest report", screen_text(app2))
        press_on(app2, "q")

        # Profile scoping: another profile does not inherit default's dismiss/mute preferences.
        work_app, _ = make_app(environ={"HERMES_HOME": str(hermes_home), "OMH_HOME": str(omh_home)})
        work_app.launch_profile = "work"
        self.addCleanup(work_app._stop_places)
        send(work_app, "/signals")
        wait_on(work_app, lambda: work_app._places_cache.get("signals") is not None)
        self.assertEqual(work_app._places_signals, 2)
        work_screen = screen_text(work_app)
        assert_contains(self, work_screen, "Backup disk full", "Add weekly digest")
        press_on(work_app, "q")

        # Corrupt preference file degrades safely without crashing.
        prefs_file.write_text("{corrupt json", encoding="utf-8")
        corrupt_app, _ = make_app(environ={"HERMES_HOME": str(hermes_home), "OMH_HOME": str(omh_home)})
        self.addCleanup(corrupt_app._stop_places)
        send(corrupt_app, "/signals")
        wait_on(corrupt_app, lambda: corrupt_app._places_cache.get("signals") is not None)
        self.assertEqual(corrupt_app._places_signals, 2)
        press_on(corrupt_app, "q")

        # Unwritable (symlink) preference target fails safely in memory and notices without crashing.
        prefs_file.unlink()
        decoy = omh_home / "decoy.json"
        decoy.write_text("{}", encoding="utf-8")
        prefs_file.symlink_to(decoy)
        ro_app, _ = make_app(environ={"HERMES_HOME": str(hermes_home), "OMH_HOME": str(omh_home)})
        self.addCleanup(ro_app._stop_places)
        send(ro_app, "/signals")
        wait_on(ro_app, lambda: ro_app._places_cache.get("signals") is not None)
        press_on(ro_app, "d")
        press_on(ro_app, "y")
        self.assertEqual(ro_app._places_signals, 1)
        assert ro_app._places_reader is not None
        self.assertTrue(ro_app._places_reader.wait_idle())
        wait_on(ro_app, lambda: any("memory only" in str(b) for b in ro_app.transcript.blocks))
        self.assertEqual(decoy.read_text(encoding="utf-8"), "{}")

    def test_inbox_detail_error_renders_and_new_chat_preserves_images_and_respects_intakes(self):
        from omh.tui.app import Attachment, Intake

        send(self.app, "/inbox")
        self.inbox()
        self.app._on_input(Key(ENTER, ""))
        self.until(lambda: len(sent(self.client, "session.transcript")) == 1)
        answer_call(self.app, self.client, "session.transcript", error={"code": -32000, "message": "db locked"})
        self.app._render()
        self.assertIn("Transcript unavailable: db locked", "\n".join(self.app.terminal.screen.lines()))

        # Attached draft image stays in composer across `n`, while an in-flight intake blocks `n`.
        img = Attachment("/tmp/a.png", "a.png", "1x1", label="[Image #1]", data=b"png")
        self.app.composer.insert_image("[Image #1]", img)
        self.app.intakes.append(Intake(owner=self.app._screen_owner()))
        self.key("n")
        self.key("y")
        self.assertFalse(sent(self.client, "session.create"))
        self.app.intakes.clear()
        self.key("n")
        self.key("y")
        self.until(lambda: len(sent(self.client, "session.create")) == 1)
        answer_call(self.app, self.client, "session.create", {"session_id": "new-s2", "stored_id": "new-s2"})
        self.assertEqual(list(self.app.composer.images.values()), [("[Image #1]", img)])

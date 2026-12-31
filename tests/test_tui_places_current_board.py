from __future__ import annotations

from dataclasses import replace
import json
import os
import shlex
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from _kanban_stock import isolated_stock_command, isolated_stock_env
from test_tui_muscle_memory import send
import test_tui_places_app_integration as app_integration_tests
from test_tui_places_hub import draw, snapshot

from omh.tui.places_hub import PlacesHub
from omh.tui.places_initiatives import InitiativeCard
from omh.tui.places_store import SignalsProjection


class CurrentBoardAppTests(unittest.TestCase):
    key = app_integration_tests.PlacesAppTests.__dict__["key"]
    setUp = app_integration_tests.PlacesAppTests.__dict__["setUp"]
    until = app_integration_tests.PlacesAppTests.__dict__["until"]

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

        def bad_workdir():
            self._board("team", default_workdir="~omh_unknown_user_0302/missing")
            self._select_board("team")

        def fenced():
            self._board("team", default_workdir=str(self.home))
            self._select_board("team")
            self.app.environ = {**self.app.environ, "HERMES_KANBAN_TASK": "t_12345678"}

        for name, arrange in (("archived", archived), ("broken", broken), ("bad_workdir", bad_workdir),
                              ("fenced", fenced)):
            with self.subTest(name):
                self.setUp()
                arrange()
                with patch("omh.tui.kanban_actions.KanbanClient.create_triage_worktree_ticket") as create:
                    self._diagnosed_signal()
                    self.assertIn("s stage", self._screen())
                    self.assertNotIn("p ticket", self._screen())
                    self.key("p")
                    self.assertNotIn("[y/Esc]", self._screen())
                    self.key("y")
                    self.assertFalse(self.app._places_promotion)
                create.assert_not_called()

    def test_ticket_checks_run_on_the_signal_reader_and_promotion_workers_only(self):
        calls = []

        def probe():
            calls.append(threading.current_thread().name)
            return "team"

        with (patch("omh.tui.kanban_actions.KanbanClient.ticket_board", side_effect=probe),
              patch("omh.tui.kanban_actions.KanbanClient.create_triage_worktree_ticket",
                    return_value={"task_id": "test-123"}) as create):
            self._diagnosed_signal()
            self.key("p")
            self.assertIn("Board team:", self._screen())
            self.assertEqual(calls, ["omh-places-reader"])
            self.key("y")
            self.until(lambda: not self.app._places_promotion)
            self.assertEqual(calls, ["omh-places-reader", "omh-places-promote"])
            create.assert_called_once()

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
            self.until(lambda: not self.app._places_promotion)
            self.assertIn("no longer current", self._promotion_notices()[-1])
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


class CurrentBoardFooterTests(unittest.TestCase):
    def test_footer_drops_the_ticket_key_without_a_usable_board(self):
        card = InitiativeCard("c", "job:nightly", "cron_execution", "signals", 1, "Nightly", "boom", "cron",
                              status="active", structured_diagnosis=True)
        hub = PlacesHub("signals")
        hub.take(snapshot("signals", signals=SignalsProjection(), initiatives=(card,)))
        self.assertIn("p ticket", draw(hub, 120, 40))
        hub.ticket_board_ok = False
        self.assertNotIn("p ticket", draw(hub, 120, 40))


if __name__ == "__main__":
    unittest.main()

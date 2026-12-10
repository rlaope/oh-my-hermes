from __future__ import annotations

from pathlib import Path
from threading import Event, get_ident
import unittest
from unittest.mock import Mock, patch

from omh.tui.keys import CHAR, ENTER, ESCAPE, Key
from omh.tui.watch_action_view import WatchActionStrip
from omh.tui.watch_actions import RefreshRequired, WatchActionResult, WatchSnapshot
from test_tui_bot_board import FixtureRoot, send
from test_tui_modes import make_app


def snapshot() -> WatchSnapshot:
    return WatchSnapshot(
        profile="default", job_id="job-action", name="CI watch", enabled=True,
        health_state="needs_action", execution_state="failed", delivery_state="none",
        last_status="failed", last_error="Permission denied", last_delivery_error="", paused_at="",
        paused_reason="", open_incident_ids=("incident-1",), latest_execution_id="run-1", checkpoint=("proof",),
    )


class WatchActionStripTests(unittest.TestCase):
    def setUp(self) -> None:
        self.wake = Event()
        self.client = Mock()
        self.client.snapshot.return_value = snapshot()
        self.strip = WatchActionStrip(self.client, "default", "job-action", self.wake.set)
        self.take()

    def take(self) -> None:
        self.assertTrue(self.wake.wait(3))
        self.wake.clear()
        self.assertTrue(self.strip.take())

    def test_confirmed_action_uses_checkpoint_off_ui_thread(self) -> None:
        ui_thread = get_ident()
        threads = []

        def execute(*args, **kwargs):
            threads.append(get_ident())
            return WatchActionResult("pause", "default", "job-action", None, "changed", True, 0, (), "Paused", "")

        self.client.execute.side_effect = execute
        self.strip.handle_key(Key(ENTER))
        self.assertIn("Confirm pause default:job-action", self.strip.inline_hints()[0])
        self.client.execute.assert_not_called()
        self.strip.handle_key(Key(ESCAPE))
        self.client.execute.assert_not_called()
        self.strip.handle_key(Key(ENTER))
        self.strip.handle_key(Key(ENTER))
        self.take()
        self.client.execute.assert_called_once_with("pause", "default", "job-action", checkpoint=("proof",), incident_id=None)
        self.assertNotEqual(threads, [ui_thread])
        self.assertIn("Paused", self.strip.inline_hints()[0])

    def test_stale_snapshot_requires_refresh_and_a_new_confirmation(self) -> None:
        self.client.execute.side_effect = RefreshRequired("Watch state changed. Nothing was submitted.")
        self.strip.handle_key(Key(ENTER))
        self.strip.handle_key(Key(ENTER))
        self.take()
        self.assertIn("Nothing was submitted", self.strip.inline_hints()[0])
        self.strip.handle_key(Key(ENTER))
        self.client.execute.assert_called_once()
        self.strip.handle_key(Key(CHAR, "r"))
        self.take()
        self.strip.handle_key(Key(ENTER))
        self.client.execute.assert_called_once()


class WatchActionAppTests(FixtureRoot):
    def test_watches_act_opens_strip_without_changing_the_gateway(self) -> None:
        environ = dict(self.environ, OMH_TUI_BOTS_HOME=str(Path("/bots-root")))
        app, client = make_app(environ=environ)
        with patch("omh.tui.watch_actions.WatchActions") as actions:
            actions.return_value.snapshot.return_value = snapshot()
            send(app, "/watches act default:job-action")
            self.assertIsNotNone(app.watch_actions)
            self.assertIsNone(app.pager)
            self.assertEqual(client.calls, [])
            actions.assert_called_once_with(Path("/bots-root"), app.environ)
            actions.return_value.execute.assert_not_called()

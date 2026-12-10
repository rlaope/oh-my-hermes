from __future__ import annotations

from pathlib import Path
from threading import Event, get_ident
import unittest
from unittest.mock import Mock, patch

from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, Key
from _tui_lines import line_text
from omh.tui.watch_action_view import WatchActionStrip
from omh.tui.watch_actions import RefreshRequired, WatchActionResult, WatchSnapshot
from test_tui_bot_board import FixtureRoot, send
from test_tui_modes import make_app, type_text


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
        self.assertIn("Pause schedule: default:job-action", self.strip.inline_hint(100))
        self.client.execute.assert_not_called()
        self.strip.handle_key(Key(ESCAPE))
        self.client.execute.assert_not_called()
        self.strip.handle_key(Key(ENTER))
        self.strip.handle_key(Key(ENTER))
        self.strip.handle_key(Key(CHAR, "y"))
        self.client.execute.assert_not_called()
        self.strip.mark_painted(10)
        self.strip.handle_key(Key(CHAR, "y", arrived_at=9))
        self.client.execute.assert_not_called()
        self.strip.handle_key(Key(CHAR, "y", arrived_at=11))
        self.take()
        self.client.execute.assert_called_once_with("pause", "default", "job-action", checkpoint=("proof",), incident_id=None)
        self.assertNotEqual(threads, [ui_thread])
        self.assertIn("Paused", self.strip.inline_hint(110))

    def test_stale_snapshot_requires_refresh_and_a_new_confirmation(self) -> None:
        self.client.execute.side_effect = RefreshRequired("Watch state changed. Nothing was submitted.")
        self.strip.handle_key(Key(ENTER))
        self.strip.handle_key(Key(ENTER))
        self.strip.handle_key(Key(CHAR, "y"))
        self.client.execute.assert_not_called()
        self.strip.mark_painted(10)
        self.strip.handle_key(Key(CHAR, "y", arrived_at=9))
        self.client.execute.assert_not_called()
        self.strip.handle_key(Key(CHAR, "y", arrived_at=11))
        self.take()
        self.assertIn("Nothing was submitted", self.strip.inline_hint(110))
        self.strip.handle_key(Key(ENTER))
        self.client.execute.assert_called_once()
        self.strip.handle_key(Key(CHAR, "r"))
        self.take()
        self.strip.handle_key(Key(ENTER))
        self.client.execute.assert_called_once()


class WatchActionAppTests(FixtureRoot):
    def test_visible_confirmation_owns_focus_and_draft_survives_resize(self) -> None:
        app, gateway = make_app(cols=40, environ={**self.environ, "NO_COLOR": "1"})
        client = Mock()
        client.snapshot.return_value = snapshot()
        ready = Event()
        strip = WatchActionStrip(client, "default", "job-action", ready.set)
        self.assertTrue(ready.wait(3))
        self.assertTrue(strip.take())
        type_text(app, "keep this draft")
        app.composer.set_vim(True)
        app.watch_actions = strip
        app._on_input(Key(DOWN))
        app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        row = line_text(app._info_line(40))
        self.assertIn("Watch", row)
        self.assertIn("Cancel run? y confirm · Esc", row)
        self.assertNotIn("INSERT", row)
        app._on_input(Key(CHAR, "y"))
        client.execute.assert_not_called()
        app._render()
        with patch.object(app.terminal, "size", return_value=(30, 6)):
            app._on_resize()
        self.assertIsNone(strip.confirming)
        with patch.object(app.terminal, "size", return_value=(40, 24)):
            app._on_resize()
        app._on_input(Key(CHAR, "y"))
        client.execute.assert_not_called()
        self.assertEqual(app.composer.text, "keep this draft")
        self.assertEqual(gateway.calls, [])

    def test_focus_out_disarms_and_timeout_keeps_recovery_visible(self) -> None:
        app, _ = make_app(cols=40, environ=self.environ)
        client = Mock()
        client.snapshot.return_value = snapshot()
        ready = Event()
        strip = WatchActionStrip(client, "default", "job-action", ready.set)
        self.assertTrue(ready.wait(3))
        self.assertTrue(strip.take())
        app.watch_actions = strip
        app._on_input(Key(ENTER))
        app._render()
        app._take_input(b"\x1b[O")
        self.assertIsNone(strip.confirming)
        app._take_input(b"\x1b[Iy")
        client.execute.assert_not_called()
        app._on_input(Key(ENTER))
        app._render()
        app._take_input(b"\x1b[O\x1b[Iy")
        self.assertIsNone(strip.confirming)
        client.execute.assert_not_called()
        strip.message = "Hermes timed out running cron pause. Refresh to check the outcome before retrying."
        strip.outcome = "Outcome unknown"
        row = line_text(app._info_line(40))
        self.assertIn("Outcome unknown", row)
        self.assertIn("r refresh", row)

    def test_worker_value_error_clears_working_state(self) -> None:
        client = Mock()
        client.snapshot.side_effect = ValueError("malformed payload")
        ready = Event()
        strip = WatchActionStrip(client, "default", "job-action", ready.set)
        self.assertTrue(ready.wait(3))
        self.assertTrue(strip.take())
        self.assertFalse(strip.working)
        self.assertEqual(strip.outcome, "Watch unavailable")
        self.assertIn("malformed payload", strip.message)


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

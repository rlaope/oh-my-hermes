"""Tests for `omh.tui.watch_pulse` and the info line's alert-only watch chip."""

from __future__ import annotations

import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from _tui_lines import line_text
from omh.skin_pack import default_theme
from omh.tui.frame import MODE_ACCEPT, MODE_NORMAL, badge_forms, branch_forms
from omh.tui.git_status import GitState
from omh.tui.modes import info_line
from omh.tui.style import Span
from omh.tui.theme import build_theme
from omh.tui.watch_pulse import (
    WatchPulsePoller,
    WatchPulseState,
    places_chip,
    read_watch_pulse,
    watch_chip,
    watch_fingerprint,
)
from omh.tui.width import line_width


def _payload_with_needs_action(count: int) -> dict:
    jobs = [
        {
            "job_id": f"job-{i}",
            "name": f"Watch {i}",
            "enabled": True,
            "health_state": "needs_action",
            "execution_state": "failed",
            "delivery_state": "none",
        }
        for i in range(count)
    ]
    return {
        "schema_version": "omh_cron_proof/v1",
        "hermes_root": "/tmp/hermes",
        "generated_at": "2026-12-09T00:00:00Z",
        "state": "needs_action" if count else "healthy",
        "profiles": [{"profile": "default", "jobs": jobs}],
    }


class WatchPulseTests(unittest.TestCase):
    def test_watch_pulse_does_not_import_bot_board(self) -> None:
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        done = subprocess.run(
            [
                sys.executable,
                "-P",
                "-c",
                "import sys, omh.tui.watch_pulse; assert 'omh.tui.bot_board' not in sys.modules",
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_watch_chip_emits_zero_cells_when_healthy_and_warn_when_alerting(self) -> None:
        theme = build_theme(default_theme(), "#0E151E")
        self.assertEqual(watch_chip(0, theme), ())
        self.assertEqual(line_width(watch_chip(0, theme)), 0)
        self.assertEqual(watch_chip(-1, theme), ())

        one = watch_chip(1, theme)
        self.assertEqual(line_text(one), "! 1 watch · Ctrl+S")
        self.assertEqual(one[0].style, theme.warn)

        many = watch_chip(3, theme)
        self.assertEqual(line_text(many), "! 3 watches · Ctrl+S")
        self.assertEqual(many[0].style, theme.warn)

    def test_read_watch_pulse_is_stat_fingerprint_gated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / ".hermes"
            home.mkdir()
            calls = 0

            def fake_payload(_home: Path) -> dict:
                nonlocal calls
                calls += 1
                return _payload_with_needs_action(2)

            # No cron files yet -> payload reader must not be called.
            state = read_watch_pulse(home, payload_reader=fake_payload)
            self.assertEqual(state, WatchPulseState(needs_action=0, fingerprint=()))
            self.assertEqual(calls, 0)

            # Create jobs.json -> payload reader called once.
            cron_dir = home / "cron"
            cron_dir.mkdir()
            jobs_file = cron_dir / "jobs.json"
            jobs_file.write_text(json.dumps({"jobs": []}), encoding="utf-8")

            state = read_watch_pulse(home, previous=state, payload_reader=fake_payload)
            self.assertEqual(state.needs_action, 2)
            self.assertEqual(calls, 1)
            self.assertTrue(state.fingerprint)

            # Unchanged files -> payload reader skipped.
            state2 = read_watch_pulse(home, previous=state, payload_reader=fake_payload)
            self.assertEqual(state2, state)
            self.assertEqual(calls, 1)

            # New WAL file changes fingerprint -> payload reader called again.
            wal_file = cron_dir / "executions.db-wal"
            wal_file.write_bytes(b"wal-data")
            self.assertNotEqual(watch_fingerprint(home), state.fingerprint)
            state3 = read_watch_pulse(home, previous=state2, payload_reader=fake_payload)
            self.assertEqual(calls, 2)
            self.assertNotEqual(state3.fingerprint, state2.fingerprint)

            # Removing all cron files resets to 0 without calling payload reader.
            jobs_file.unlink()
            wal_file.unlink()
            state4 = read_watch_pulse(home, previous=state3, payload_reader=fake_payload)
            self.assertEqual(state4, WatchPulseState(needs_action=0, fingerprint=()))
            self.assertEqual(calls, 2)

    def test_a_delivery_that_fails_later_raises_the_chip_without_another_file_moving(self) -> None:
        # Hermes records a failed delivery only in `cron/deliveries.db`; jobs.json and executions.db stay as they were.
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            cron = Path(tmp) / ".hermes" / "cron"
            cron.mkdir(parents=True)
            (cron / "jobs.json").write_text(json.dumps({"jobs": [{
                "id": "j1", "name": "j1", "schedule": "every 5m", "enabled": True,
                "last_run_at": "2026-12-09T08:00:00Z", "last_status": "ok",
            }]}), encoding="utf-8")
            executions = sqlite3.connect(str(cron / "executions.db"))
            executions.execute(
                "CREATE TABLE executions (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, status TEXT NOT NULL, "
                "claimed_at TEXT NOT NULL, finished_at TEXT, error TEXT, delivery_outcome TEXT)"
            )
            executions.execute("INSERT INTO executions (id, job_id, status, claimed_at, finished_at) "
                               "VALUES ('e1', 'j1', 'ok', '2026-12-09T08:00:00Z', '2026-12-09T08:00:05Z')")
            executions.commit()
            executions.close()
            deliveries_path = cron / "deliveries.db"
            deliveries = sqlite3.connect(str(deliveries_path))
            deliveries.execute(
                "CREATE TABLE deliveries (execution_id TEXT PRIMARY KEY, status TEXT NOT NULL, "
                "created_at TEXT NOT NULL, finished_at TEXT, error TEXT)"
            )
            deliveries.execute("INSERT INTO deliveries VALUES ('e1', 'pending', '2026-12-09T08:00:06Z', NULL, NULL)")
            deliveries.commit()
            deliveries.close()
            before = read_watch_pulse(cron.parent)
            self.assertEqual(before.needs_action, 0)

            deliveries = sqlite3.connect(str(deliveries_path))
            deliveries.execute("UPDATE deliveries SET status = 'failed', error = 'not_in_channel'")
            deliveries.commit()
            deliveries.close()
            stamp = deliveries_path.stat().st_mtime_ns + 2_000_000_000  # a coarse-mtime filesystem still sees a move
            os.utime(deliveries_path, ns=(stamp, stamp))

            after = read_watch_pulse(cron.parent, previous=before)
            self.assertEqual(after.needs_action, 1)

    def test_poller_wakes_on_alert_change_and_stops_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            woke = threading.Event()
            reads = 0
            states = [
                WatchPulseState(needs_action=2, fingerprint=(("default", "jobs.json", 1, 10),)),
                WatchPulseState(needs_action=2, fingerprint=(("default", "jobs.json", 1, 10),)),
            ]

            def fake_read(_home: Path, prev: WatchPulseState | None) -> WatchPulseState:
                nonlocal reads
                reads += 1
                return states[min(reads - 1, len(states) - 1)]

            poller = WatchPulsePoller(home, read=fake_read, interval=0.05, max_backoff=0.1, min_gap=0.01)
            try:
                poller.start(woke.set)
                self.assertTrue(woke.wait(timeout=2.0))
                self.assertEqual(poller.state.needs_action, 2)
                self.assertTrue(poller.take())
                self.assertFalse(poller.take())
            finally:
                poller.stop(timeout=2.0)
            self.assertGreaterEqual(reads, 1)

    def test_info_line_watch_chip_sheds_before_branch_and_badge(self) -> None:
        theme = build_theme(default_theme(), "#0E151E")
        badge = badge_forms(theme, theme.accent, (Span("Native", theme.text),), theme.muted, "0.1.0")
        branch = branch_forms(GitState("main", 0, 0), theme)
        chip = watch_chip(2, theme)

        # Wide terminal shows badge, branch, and watch chip.
        wide = info_line(
            mode=MODE_NORMAL,
            width=120,
            theme=theme,
            badge=badge,
            branch=branch,
            watch=chip,
        )
        wide_text = line_text(wide)
        self.assertIn("! 2 watches · Ctrl+S", wide_text)
        self.assertIn("main", wide_text)
        self.assertIn("OMH", wide_text)

        # Zero cells when watch=().
        healthy = info_line(
            mode=MODE_NORMAL,
            width=120,
            theme=theme,
            badge=badge,
            branch=branch,
            watch=(),
        )
        self.assertNotIn("watch", line_text(healthy))

        # Narrow width where badge + branch fit, but badge + branch + watch do not:
        # watch chip must shed BEFORE branch and badge.
        badge_w = line_width(badge[0])
        branch_w = line_width(branch[0])
        narrow_width = badge_w + 2 + branch_w + 2  # fits badge + branch, not watch chip
        narrow = info_line(
            mode=MODE_NORMAL,
            width=narrow_width,
            theme=theme,
            badge=badge,
            branch=branch,
            watch=chip,
        )
        narrow_text = line_text(narrow)
        self.assertNotIn("! 2 watches", narrow_text)
        self.assertIn("main", narrow_text)
        self.assertIn("OMH", narrow_text)

        # Also works in accept mode with right telemetry.
        accept_wide = info_line(
            mode=MODE_ACCEPT,
            width=120,
            theme=theme,
            badge=badge,
            branch=branch,
            watch=chip,
            right=((Span("gpt-5", theme.muted),),),
        )
        self.assertIn("! 2 watches · Ctrl+S", line_text(accept_wide))

    def test_watch_fingerprint_tracks_monitor_output_and_skips_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cron_dir = home / "cron"
            out_dir = cron_dir / "output" / "job1"
            out_dir.mkdir(parents=True)
            (cron_dir / "jobs.json").write_text("{}", encoding="utf-8")
            fp1 = watch_fingerprint(home)
            mon = out_dir / "monitor_last_output.txt"
            mon.write_text("error reason=bad_token\n", encoding="utf-8")
            fp2 = watch_fingerprint(home)
            self.assertNotEqual(fp1, fp2)
            # Symlinked profile dir is skipped safely
            outside = home / "outside"
            outside.mkdir()
            (outside / "config.yaml").write_text("x: 1\n", encoding="utf-8")
            (outside / "cron").mkdir()
            (outside / "cron" / "jobs.json").write_text("{}", encoding="utf-8")
            profiles = home / "profiles"
            profiles.mkdir()
            (profiles / "linked").symlink_to(outside)
            self.assertEqual(watch_fingerprint(home), fp2)

    def test_live_change_events_leave_the_slow_poll_on_for_other_profiles(self) -> None:
        from unittest.mock import patch
        from test_tui_modes import make_app

        class Started(Exception):
            """The app got as far as starting its readers."""

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            work = root / "profiles" / "work"

            def record(home: Path, status: str) -> None:
                job = {"id": "j1", "name": "nightly", "enabled": True, "last_status": status}
                (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [job]}), encoding="utf-8")

            for home in (root, work):
                (home / "cron").mkdir(parents=True)
                (home / "config.yaml").write_text("x: 1\n", encoding="utf-8")
                record(home, "ok")
            app, _client = make_app(environ={"HERMES_HOME": str(root)})
            app.shared_gateway = app._places_change_events = True
            self.assertTrue(app.places_live)
            app.contain_faults = False
            app.watch_pulse = WatchPulsePoller(root, interval=0.05, max_backoff=0.1, min_gap=0.01)
            try:
                with patch.object(app, "_start_update_check", side_effect=Started), self.assertRaises(Started):
                    app.run()
                deadline = time.monotonic() + 5
                while not app.watch_pulse.state.fingerprint and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(app.watch_pulse.state.fingerprint, "the first read, every job fine")
                record(work, "error")  # another profile's job failed: no event of the active home says so
                deadline = time.monotonic() + 5
                while not app.watch_pulse.state.needs_action and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(app.watch_pulse.state.needs_action, 1)
            finally:
                app.watch_pulse.stop()
                app.poller.stop()

    def test_refresh_reads_before_the_poll_is_due(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            read = threading.Event()

            def snapshot(_home: Path, prev: WatchPulseState | None) -> WatchPulseState:
                return WatchPulseState(needs_action=1 + (prev.needs_action if prev else 0))

            worker = WatchPulsePoller(Path(tmp), read=snapshot, interval=60, min_gap=0.01)
            try:
                worker.start(read.set)
                self.assertTrue(read.wait(2))
                read.clear()
                worker.refresh()
                self.assertTrue(read.wait(2))
            finally:
                worker.stop()

    def test_passive_places_events_refresh_readers_without_touching_coding_state(self) -> None:
        from unittest.mock import Mock
        from test_tui_modes import make_app, type_text
        from omh.tui.app import QueuedLine
        from omh.tui.gateway import Event, ServerRequest
        from omh.tui.pager import Pager

        app, client = make_app(busy=True)
        app.watch_pulse = Mock(spec=WatchPulsePoller)
        app.poller.refresh = Mock()
        type_text(app, "unsent draft")
        app.composer.caret = 3
        app.queued.append(QueuedLine("queued prompt"))
        app._on_server_request(ServerRequest("approve-1", "approval", {"command": "pwd"}))
        slot = app.slot
        self.assertIsNotNone(slot)
        view = Pager("Places", (), top=3)
        app._show_pager(view)
        events: list[str] = []
        app.set_places_view_invalidator(events.append)
        before = (app.composer._state(), list(app.queued), list(app.transcript.blocks), list(client.answers))
        for event in ("cron.changed", "sessions.changed", "bot_relay.outbox.pending"):
            app._on_event(Event(event, None, {}))
        for event in ("plugin.card", "plugin.omh.dag.changed", "plugin.omh.kanban.changed"):
            app._on_event(Event(event, "other-session", {}))
            app._on_event(Event(event, app.sid, {}))
        self.assertEqual(events, ["cron.changed", "sessions.changed", "bot_relay.outbox.pending",
                                  "plugin.card", "plugin.omh.dag.changed", "plugin.omh.kanban.changed"])
        self.assertEqual(app.watch_pulse.refresh.call_count, 2)
        self.assertEqual(app.poller.refresh.call_count, 6)
        self.assertEqual((app.composer._state(), list(app.queued), list(app.transcript.blocks), list(client.answers)),
                         before)
        self.assertIs(app.slot, slot)
        self.assertIs(app.pager, view)
        self.assertEqual(view.top, 3)
        app._show_pager(Pager("Replacement", ()))
        app._on_event(Event("cron.changed", None, {}))
        self.assertEqual(len(events), 6)
        app.set_places_view_invalidator(events.append)
        app._leave_pager()
        app._on_event(Event("sessions.changed", None, {}))
        self.assertEqual(len(events), 6)

    def test_places_counts_share_one_quiet_chip(self) -> None:
        theme = build_theme(default_theme(), "#0E151E")
        self.assertEqual(places_chip(theme), ())
        quiet = places_chip(theme, inbox=4, signals=1)
        self.assertEqual(line_text(quiet), "1 signal · 4 unread · Ctrl+S")
        self.assertEqual(quiet[0].style, theme.muted)
        combined = places_chip(theme, watches=2, inbox=4, signals=1)
        self.assertEqual(line_text(combined), "! 2 watches · 1 signal · 4 unread · Ctrl+S")
        self.assertEqual(combined[0].style, theme.warn)

    def test_poller_survives_transient_read_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            woke = threading.Event()
            calls = 0

            def flaky_read(_home: Path, prev: WatchPulseState | None) -> WatchPulseState:
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise OSError("transient")
                return WatchPulseState(needs_action=1, fingerprint=(("default", "jobs.json", 2, 10),))

            poller = WatchPulsePoller(home, read=flaky_read, interval=0.02, max_backoff=0.04, min_gap=0.01)
            try:
                poller.start(woke.set)
                self.assertTrue(woke.wait(timeout=2.0))
                self.assertEqual(poller.state.needs_action, 1)
            finally:
                poller.stop(timeout=2.0)

    def test_app_renders_watch_chip_and_keeps_idle_timeout_untouched(self) -> None:
        from test_tui_modes import make_app

        app, _client = make_app(cols=120, rows=24)
        idle_before = app._read_timeout()
        with tempfile.TemporaryDirectory() as tmp:
            poller = WatchPulsePoller(
                Path(tmp),
                read=lambda _h, _p: WatchPulseState(needs_action=2, fingerprint=(("default", "jobs.json", 1, 1),)),
                interval=60.0,
            )
            poller.state = WatchPulseState(needs_action=2, fingerprint=(("default", "jobs.json", 1, 1),))
            app.watch_pulse = poller
            self.assertEqual(app._read_timeout(), idle_before)
            rendered = line_text(app._info_line(120))
            self.assertIn("! 2 watches · Ctrl+S", rendered)
            poller.state = WatchPulseState(needs_action=0, fingerprint=())
            quiet = line_text(app._info_line(120))
            self.assertNotIn("watch", quiet)


if __name__ == "__main__":
    unittest.main()

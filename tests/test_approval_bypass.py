"""Contracts for effective approval-bypass (yolo) observation.

The Shift+Tab yolo toggle lives only in the host process's
``tools.approval`` session state, so the HUD reports what the plugin's
``pre_llm_call`` and ``pre_tool_call`` hooks last observed in-process.
The ledger stores one boolean and a timestamp, at the top and per session
under a truncated sha256 of the session id (pseudonymous), never a command
or prompt; an unobserved or stale ledger projects idle so the widget renders
nothing rather than a guess.
"""

import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

from omh.plugin_bundle.omh.approval_bypass import (
    APPROVAL_BYPASS_FRESH_SECONDS,
    APPROVAL_BYPASS_REFRESH_SECONDS,
    APPROVAL_BYPASS_SESSION_LIMIT,
    approval_bypass_path,
    effective_approval_bypass,
    latest_approval_bypass,
    record_approval_bypass,
    session_digest,
)
from omh.plugin_bundle.omh import approval_bypass
from omh.plugin_bundle.omh.runtime_reader import read_omh_hud

NOW = 1_787_040_000.0


class ApprovalBypassLedgerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = str(Path(self._tmp.name) / "omh")

    def _install_host_approval(self, enabled: bool) -> None:
        previous = {name: sys.modules.get(name) for name in ("tools", "tools.approval")}

        def restore():
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module

        self.addCleanup(restore)
        tools_module = types.ModuleType("tools")
        approval_module = types.ModuleType("tools.approval")
        approval_module.is_approval_bypass_active = lambda: enabled
        tools_module.approval = approval_module
        sys.modules["tools"] = tools_module
        sys.modules["tools.approval"] = approval_module

    def test_an_enabled_observation_projects_on(self):
        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, now=NOW)
        state = latest_approval_bypass(self.home, now=NOW + 5)
        self.assertEqual(state["status"], "observed")
        self.assertTrue(state["enabled"])
        self.assertIn("never approval", state["claim_boundary"])

    def test_a_disabled_observation_projects_off(self):
        self._install_host_approval(False)
        record_approval_bypass(omh_home=self.home, now=NOW)
        state = latest_approval_bypass(self.home, now=NOW + 5)
        self.assertEqual(state["status"], "observed")
        self.assertFalse(state["enabled"])

    def test_without_the_host_surface_nothing_is_recorded(self):
        # No tools.approval in this process: the hook records nothing rather
        # than a guess, and the projection stays idle.
        record_approval_bypass(omh_home=self.home, now=NOW)
        self.assertFalse(approval_bypass_path(self.home).exists())
        self.assertEqual(latest_approval_bypass(self.home, now=NOW)["status"], "idle")

    def test_a_stale_observation_expires_to_idle(self):
        # A host restart resets the in-memory flag without any hook firing,
        # so an old observation must stop claiming a state no process holds.
        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, now=NOW)
        fresh = latest_approval_bypass(self.home, now=NOW + APPROVAL_BYPASS_FRESH_SECONDS - 1)
        self.assertEqual(fresh["status"], "observed")
        stale = latest_approval_bypass(self.home, now=NOW + APPROVAL_BYPASS_FRESH_SECONDS + 1)
        self.assertEqual(stale["status"], "idle")

    def test_the_ledger_stores_metadata_only(self):
        import json

        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, now=NOW)
        record = json.loads(approval_bypass_path(self.home).read_text(encoding="utf-8"))
        self.assertEqual(
            sorted(record), ["claim_boundary", "enabled", "observed_ts", "on_observed_ts", "schema_version", "sessions"]
        )

    def test_a_session_entry_is_keyed_by_digest_and_holds_only_the_flag(self):
        import json

        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, session_id="local-secret-session", now=NOW)
        raw = approval_bypass_path(self.home).read_text(encoding="utf-8")
        self.assertNotIn("local-secret-session", raw)
        sessions = json.loads(raw)["sessions"]
        self.assertEqual(list(sessions), [session_digest("local-secret-session")])
        self.assertEqual(sessions[session_digest("local-secret-session")], {"enabled": True, "observed_ts": NOW})

    def test_another_sessions_tick_does_not_answer_for_the_named_session(self):
        # One gateway runs many sessions; a subagent with yolo off ticking last must not turn the pane's chip off.
        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, session_id="main", now=NOW)
        self._install_host_approval(False)
        record_approval_bypass(omh_home=self.home, session_id="child", now=NOW + 1)
        self.assertTrue(latest_approval_bypass(self.home, session_id="main", now=NOW + 2)["enabled"])
        self.assertFalse(latest_approval_bypass(self.home, session_id="child", now=NOW + 2)["enabled"])
        # A reader naming no session keeps the newest tick, as before.
        self.assertFalse(latest_approval_bypass(self.home, now=NOW + 2)["enabled"])
        # A session that never ticked reads the gateway's newest ON (main's, 2 s ago), marked as the gateway's: a
        # wrong ON over a wrong OFF.
        unseen = latest_approval_bypass(self.home, session_id="unseen", now=NOW + 2)
        self.assertEqual((unseen["enabled"], unseen["scope"]), (True, "gateway"))
        hermes = str(Path(self._tmp.name) / "hermes")
        self.assertTrue(effective_approval_bypass(self.home, hermes, session_id="main", now=NOW + 2)["enabled"])

    def test_the_ledger_keeps_a_bounded_number_of_sessions(self):
        import json

        self._install_host_approval(True)
        for index in range(APPROVAL_BYPASS_SESSION_LIMIT + 5):
            record_approval_bypass(omh_home=self.home, session_id=f"s{index}", now=NOW + index)
        sessions = json.loads(approval_bypass_path(self.home).read_text(encoding="utf-8"))["sessions"]
        self.assertEqual(len(sessions), APPROVAL_BYPASS_SESSION_LIMIT)
        self.assertNotIn(session_digest("s0"), sessions)
        self.assertIn(session_digest(f"s{APPROVAL_BYPASS_SESSION_LIMIT + 4}"), sessions)

    def test_an_on_session_outlives_a_crowd_of_off_sessions_ticking_after_it(self):
        """Mutation: evict by stamp alone, so 64 children of a fanout push the bypassed parent out and it reads idle."""
        import json

        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, session_id="parent", now=NOW)
        # The parent keeps working: unchanged, its entry is not rewritten until the refresh is due.
        record_approval_bypass(omh_home=self.home, session_id="parent", now=NOW + 1)
        self._install_host_approval(False)
        for index in range(APPROVAL_BYPASS_SESSION_LIMIT + 5):
            record_approval_bypass(omh_home=self.home, session_id=f"child-{index}", now=NOW + 2 + index)
        sessions = json.loads(approval_bypass_path(self.home).read_text(encoding="utf-8"))["sessions"]
        self.assertEqual(len(sessions), APPROVAL_BYPASS_SESSION_LIMIT)
        self.assertIn(session_digest("parent"), sessions)
        state = latest_approval_bypass(self.home, session_id="parent", now=NOW + 100)
        self.assertEqual((state["status"], state["enabled"]), ("observed", True))
        self.assertNotIn("scope", state, "the parent's own entry answered")
        # Among the OFF entries the oldest went first.
        self.assertNotIn(session_digest("child-0"), sessions)
        self.assertIn(session_digest(f"child-{APPROVAL_BYPASS_SESSION_LIMIT + 4}"), sessions)

    def test_a_session_the_ledger_lost_reads_the_gateways_fresh_on_never_idle(self):
        """Mutation: answer idle on a scoped miss, so a bypassed session pushed out by 64 others shows no chip."""
        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, session_id="parent", now=NOW)
        for index in range(APPROVAL_BYPASS_SESSION_LIMIT):
            record_approval_bypass(omh_home=self.home, session_id=f"cron-{index}", now=NOW + 1 + index)
        state = latest_approval_bypass(self.home, session_id="parent", now=NOW + 100)
        self.assertEqual((state["status"], state["enabled"], state["scope"]), ("observed", True, "gateway"))
        hermes = str(Path(self._tmp.name) / "hermes")
        self.assertTrue(effective_approval_bypass(self.home, hermes, session_id="parent", now=NOW + 100)["enabled"])
        # Right after an install, before the named session ticks: the record has no entries yet.
        self._install_host_approval(True)
        other = str(Path(self._tmp.name) / "fresh")
        record_approval_bypass(omh_home=other, now=NOW)
        self.assertTrue(latest_approval_bypass(other, session_id="not-yet", now=NOW + 5)["enabled"])
        # An OFF written after it does not hide that ON: the newest ON any session was seen in answers, whoever
        # wrote last, until it is older than the freshness window.
        self._install_host_approval(False)
        record_approval_bypass(omh_home=other, session_id="off-writer", now=NOW + 6)
        self.assertTrue(latest_approval_bypass(other, session_id="not-yet", now=NOW + 7)["enabled"])
        self.assertFalse(latest_approval_bypass(other, now=NOW + 7)["enabled"], "unscoped: the newest observation")
        self.assertEqual(
            latest_approval_bypass(other, session_id="not-yet", now=NOW + APPROVAL_BYPASS_FRESH_SECONDS + 1)["status"],
            "idle",
        )
        self.assertEqual(
            latest_approval_bypass(self.home, session_id="parent", now=NOW + APPROVAL_BYPASS_FRESH_SECONDS + 200)["status"],
            "idle",
        )
        # A home where no session was ever seen ON: nothing speaks for the session, idle.
        never = str(Path(self._tmp.name) / "never")
        record_approval_bypass(omh_home=never, session_id="off-only", now=NOW)
        self.assertEqual(latest_approval_bypass(never, session_id="not-yet", now=NOW + 1)["status"], "idle")

    def test_an_evicted_on_session_reads_on_although_an_off_session_wrote_last(self):
        """Mutation: answer a scoped miss from the last writer, so 65 ON sessions then one OFF tick read `idle`."""
        import json

        self._install_host_approval(True)
        for index in range(APPROVAL_BYPASS_SESSION_LIMIT + 1):
            record_approval_bypass(omh_home=self.home, session_id=f"on-{index}", now=NOW + index)
        self._install_host_approval(False)
        record_approval_bypass(omh_home=self.home, session_id="off-x", now=NOW + 70)
        record = json.loads(approval_bypass_path(self.home).read_text(encoding="utf-8"))
        self.assertNotIn(session_digest("on-0"), record["sessions"])
        self.assertIs(record["enabled"], False)
        state = latest_approval_bypass(self.home, session_id="on-0", now=NOW + 72)
        self.assertEqual((state["status"], state["enabled"], state["scope"]), ("observed", True, "gateway"))

    def test_a_week_old_on_entry_never_pushes_out_a_session_ticking_now(self):
        """Mutation: rank stale entries with the fresh ones, so 64 week-old ONs evict a fresh OFF on every tick (a
        lock and a rewrite per hook call) and leave it reading whichever session wrote last."""
        import json
        from unittest import mock

        from omh.plugin_bundle.omh import approval_bypass

        self._install_host_approval(True)
        week_ago = NOW - 7 * 86400
        for index in range(APPROVAL_BYPASS_SESSION_LIMIT):
            record_approval_bypass(omh_home=self.home, session_id=f"old-{index}", now=week_ago + index)
        self._install_host_approval(False)
        with mock.patch.object(approval_bypass, "_write_delivery_record",
                               wraps=approval_bypass._write_delivery_record) as writes:
            for tick in range(10):
                record_approval_bypass(omh_home=self.home, session_id="fresh-off", now=NOW + tick)
        self.assertEqual(writes.call_count, 1, "unchanged ticks after the first write nothing")
        sessions = json.loads(approval_bypass_path(self.home).read_text(encoding="utf-8"))["sessions"]
        self.assertEqual(list(sessions), [session_digest("fresh-off")], "the stale entries were dropped")
        # An ON session writing last does not speak for it: its own OFF answers.
        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, session_id="on-new", now=NOW + 20)
        state = latest_approval_bypass(self.home, session_id="fresh-off", now=NOW + 21)
        self.assertEqual((state["status"], state["enabled"]), ("observed", False))
        self.assertNotIn("scope", state)

    def test_a_ledger_written_before_the_on_stamp_reads_as_it_did(self):
        """An older ledger has no `on_observed_ts`: a fresh ON at its top still answers a scoped miss, an OFF does
        not, nothing raises, and the next write carries that ON forward."""
        import json

        path = approval_bypass_path(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        for enabled, expected in ((True, ("observed", True)), (False, ("idle", None))):
            with self.subTest(enabled=enabled):
                path.write_text(json.dumps({
                    "schema_version": "omh_approval_bypass/v1", "enabled": enabled, "observed_ts": NOW,
                    "claim_boundary": approval_bypass.APPROVAL_BYPASS_CLAIM_BOUNDARY,
                }), encoding="utf-8")
                state = latest_approval_bypass(self.home, session_id="named", now=NOW + 1)
                self.assertEqual((state["status"], state.get("enabled")), expected)
        path.write_text(json.dumps({
            "schema_version": "omh_approval_bypass/v1", "enabled": True, "observed_ts": NOW,
            "claim_boundary": approval_bypass.APPROVAL_BYPASS_CLAIM_BOUNDARY, "sessions": {},
        }), encoding="utf-8")
        self._install_host_approval(False)
        record_approval_bypass(omh_home=self.home, session_id="off-writer", now=NOW + 2)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["on_observed_ts"], NOW)
        self.assertTrue(latest_approval_bypass(self.home, session_id="named", now=NOW + 3)["enabled"])

    def test_a_hostile_session_id_or_record_never_raises_out_of_the_hook(self):
        """Mutation: encode the id strictly, or read a stamp with a bare ``float``; Hermes blocks a call whose
        ``pre_tool_call`` raises, so every tool call of the session would fail closed."""
        import json

        self._install_host_approval(True)
        self.assertIsNone(record_approval_bypass(omh_home=self.home, session_id="x\ud800", now=NOW))
        for odd in (5, b"x", ["a"]):
            self.assertIsNone(record_approval_bypass(omh_home=self.home, session_id=odd, now=NOW))
            self.assertEqual(latest_approval_bypass(self.home, session_id=odd, now=NOW)["status"], "observed")
        self.assertTrue(latest_approval_bypass(self.home, session_id="x\ud800", now=NOW + 1)["enabled"])
        path = approval_bypass_path(self.home)
        huge = "1" + "0" * 400
        for text in (
            "[" * 100_000 + "]" * 100_000,
            '{"schema_version": "omh_approval_bypass/v1", "enabled": true, "observed_ts": %s, "sessions": {}}' % huge,
            '{"schema_version": "omh_approval_bypass/v1", "enabled": true, "observed_ts": 1e300, "sessions": {}}',
            json.dumps({"schema_version": "omh_approval_bypass/v1", "enabled": True, "observed_ts": NOW,
                        "sessions": {session_digest("s"): {"enabled": True, "observed_ts": 0}}}).replace(
                '"observed_ts": 0', f'"observed_ts": {huge}'),
        ):
            with self.subTest(text=text[:60]):
                path.write_text(text, encoding="utf-8")
                self.assertEqual(latest_approval_bypass(self.home, session_id="s", now=NOW)["status"] in
                                 ("idle", "observed"), True)
                self.assertIsNone(record_approval_bypass(omh_home=self.home, session_id="s", now=NOW))
                self.assertTrue(latest_approval_bypass(self.home, session_id="s", now=NOW + 1)["enabled"])

    def test_the_hud_payload_carries_the_state(self):
        self._install_host_approval(True)
        record_approval_bypass(omh_home=self.home, now=time.time())
        hermes = str(Path(self._tmp.name) / "hermes")
        payload = read_omh_hud(self.home, hermes)
        self.assertEqual(payload["yolo"]["status"], "observed")
        self.assertTrue(payload["yolo"]["enabled"])
        self.assertEqual(payload["privacy"], "metadata_only")

    def test_both_hooks_tick_the_ledger(self):
        from omh.plugin_bundle.omh.hooks.llm_hooks import pre_llm_call
        from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call

        self._install_host_approval(True)
        pre_tool_call(tool_name="terminal", omh_home=self.home)
        self.assertTrue(approval_bypass_path(self.home).exists())
        approval_bypass_path(self.home).unlink()
        pre_llm_call(user_message="hello", omh_home=self.home, include_omh_awareness=False)
        self.assertTrue(approval_bypass_path(self.home).exists())

    def test_tool_hook_falls_back_to_task_id_for_the_session_ledger(self):
        from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call

        self._install_host_approval(True)
        pre_tool_call(tool_name="terminal", task_id="task-session", omh_home=self.home)
        state = latest_approval_bypass(self.home, session_id="task-session", now=time.time())
        self.assertEqual(state["status"], "observed")
        self.assertTrue(state["enabled"])


class ApprovalBypassWriteEconomyTest(unittest.TestCase):
    """An unchanged observation costs no write.

    The hooks observe this flag twice per tool call and once per turn, and
    it changes when a person presses Shift+Tab -- so nearly every one of
    those locks, temp files and renames wrote bytes identical to the ones
    already on disk. The skip is safe only because the timestamp is
    load-bearing in exactly one place, `latest_approval_bypass`'s
    `APPROVAL_BYPASS_FRESH_SECONDS` cut, and a bounded refresh keeps that
    cut answerable. No other reader reads the stamp: the widget renders
    `status` and `enabled`, and the permission rehearsal reads the same two.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = str(Path(self._tmp.name) / "omh")
        self.host_enabled = True
        previous = {name: sys.modules.get(name) for name in ("tools", "tools.approval")}

        def restore():
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module

        self.addCleanup(restore)
        tools_module = types.ModuleType("tools")
        approval_module = types.ModuleType("tools.approval")
        approval_module.is_approval_bypass_active = lambda: self.host_enabled
        tools_module.approval = approval_module
        sys.modules["tools"] = tools_module
        sys.modules["tools.approval"] = approval_module

    def _generation(self):
        """Something that changes on a write and not otherwise."""
        path = approval_bypass_path(self.home)
        stat = path.stat()
        return (stat.st_ino, stat.st_size, path.read_bytes())

    def test_repeated_identical_observations_produce_one_write(self):
        record_approval_bypass(omh_home=self.home, now=NOW)
        first = self._generation()
        for offset in range(1, 200):
            record_approval_bypass(omh_home=self.home, now=NOW + offset)
        self.assertEqual(self._generation(), first)
        # And the state it is still serving is the right one.
        self.assertTrue(latest_approval_bypass(self.home, now=NOW + 199)["enabled"])

    def test_a_changed_value_writes_immediately(self):
        record_approval_bypass(omh_home=self.home, now=NOW)
        first = self._generation()
        self.host_enabled = False
        record_approval_bypass(omh_home=self.home, now=NOW + 1)
        self.assertNotEqual(self._generation(), first)
        self.assertFalse(latest_approval_bypass(self.home, now=NOW + 2)["enabled"])

    def test_an_unchanged_value_is_refreshed_before_it_can_expire(self):
        record_approval_bypass(omh_home=self.home, now=NOW)
        first = self._generation()
        record_approval_bypass(omh_home=self.home, now=NOW + APPROVAL_BYPASS_REFRESH_SECONDS - 1)
        self.assertEqual(self._generation(), first)
        record_approval_bypass(omh_home=self.home, now=NOW + APPROVAL_BYPASS_REFRESH_SECONDS + 1)
        self.assertNotEqual(self._generation(), first)
        # The whole point of the refresh: the record can never age into the
        # staleness cut while the hooks are still observing it.
        self.assertLess(APPROVAL_BYPASS_REFRESH_SECONDS, APPROVAL_BYPASS_FRESH_SECONDS)

    def test_a_deleted_or_corrupt_record_is_rewritten(self):
        record_approval_bypass(omh_home=self.home, now=NOW)
        approval_bypass_path(self.home).unlink()
        record_approval_bypass(omh_home=self.home, now=NOW + 1)
        self.assertTrue(approval_bypass_path(self.home).exists())
        approval_bypass_path(self.home).write_text("{not json", encoding="utf-8")
        record_approval_bypass(omh_home=self.home, now=NOW + 2)
        self.assertEqual(latest_approval_bypass(self.home, now=NOW + 3)["status"], "observed")

    def test_a_clock_that_moved_backwards_does_not_freeze_the_record(self):
        record_approval_bypass(omh_home=self.home, now=NOW)
        first = self._generation()
        record_approval_bypass(omh_home=self.home, now=NOW - 60)
        self.assertNotEqual(self._generation(), first)


if __name__ == "__main__":
    unittest.main()


class HostStateYoloTest(unittest.TestCase):
    """The HUD reads the host's persisted /yolo surfaces in real time.

    A host that persists the toggle writes the session row's
    model_config.yolo_mode (the classic CLI does; the Modern TUI gains the
    same persist upstream), so the reader projects that row for the most
    recently active LIVE TUI session — scoped by source, liveness, and the
    ledger's freshness bound so a foreign or dead row can never answer for
    the session a widget is rendering ("yolomode onoff 실시간 반영이 안됨").
    The hook ledger answers whenever no persisted surface speaks.
    """

    def setUp(self):
        import sqlite3

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.omh_home = str(Path(self._tmp.name) / "omh")
        self.hermes_home = Path(self._tmp.name) / "hermes"
        self.hermes_home.mkdir()
        self._sqlite3 = sqlite3

    def _build_db(self, rows):
        """rows: (id, config, activity, source='tui', ended_at=None, archived=0, hidden=0)."""
        connection = self._sqlite3.connect(self.hermes_home / "state.db")
        connection.executescript(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY, source TEXT, model TEXT,
                model_config TEXT, started_at REAL NOT NULL,
                last_activity_at REAL, ended_at REAL,
                archived INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0
            );
            """
        )
        import json as json_module

        for row in rows:
            session_id, config, activity = row[0], row[1], row[2]
            source = row[3] if len(row) > 3 else "tui"
            ended_at = row[4] if len(row) > 4 else None
            raw = (
                config
                if isinstance(config, (str, int, type(None)))
                else json_module.dumps(config)
            )
            connection.execute(
                "INSERT INTO sessions (id, source, model, model_config, started_at,"
                " last_activity_at, ended_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (session_id, source, "gpt-5.6-sol", raw, activity - 100, activity, ended_at),
            )
        connection.commit()
        connection.close()

    def _write_ledger(self, enabled: bool, *, observed_ts: float) -> None:
        approval_bypass_path(self.omh_home).parent.mkdir(parents=True, exist_ok=True)
        approval_bypass_path(self.omh_home).write_text(
            '{"schema_version": "omh_approval_bypass/v1", '
            f'"enabled": {"true" if enabled else "false"}, '
            f'"observed_ts": {observed_ts}}}',
            encoding="utf-8",
        )

    def _effective(self):
        return effective_approval_bypass(self.omh_home, str(self.hermes_home), now=NOW)

    def test_a_persisted_toggle_projects_on_without_any_hook_observation(self):
        self._build_db([("s1", {"yolo_mode": True}, NOW - 60)])
        state = self._effective()
        self.assertEqual(state["status"], "observed")
        self.assertTrue(state["enabled"])
        self.assertEqual(state["source"], "host_state")

    def test_a_named_session_requires_a_fresh_live_tui_row(self):
        self._build_db([("stale", {"yolo_mode": True}, NOW - 7 * 3600)])
        self._write_ledger(False, observed_ts=NOW - 30)
        state = effective_approval_bypass(
            self.omh_home, str(self.hermes_home), session_id="stale", now=NOW
        )
        self.assertEqual(state["status"], "idle")
        # With the gateway's newest tick a fresh ON, the stale row still does not answer; the gateway's ON does,
        # marked as the gateway's, since the ledger holds no entry for this session.
        self._write_ledger(True, observed_ts=NOW - 30)
        state = effective_approval_bypass(
            self.omh_home, str(self.hermes_home), session_id="stale", now=NOW
        )
        self.assertNotIn("source", state)
        self.assertEqual((state["enabled"], state["scope"]), (True, "gateway"))

    def test_a_toggle_off_beats_a_stale_hook_observation(self):
        # The reported bug: the ledger observed ON at the last turn, the
        # user toggled OFF between turns, and the HUD kept saying on.
        self._write_ledger(True, observed_ts=NOW - 30)
        self._build_db([("s1", {"yolo_mode": False}, NOW - 60)])
        state = self._effective()
        self.assertEqual(state["status"], "observed")
        self.assertFalse(state["enabled"])

    def test_only_a_live_tui_row_may_answer(self):
        # A cron --yolo run and a closed TUI must never flip the display of
        # the session a widget is actually rendering.
        self._build_db(
            [
                ("cron", {"yolo_mode": True}, NOW - 5, "tool"),
                ("closed", {"yolo_mode": True}, NOW - 10, "tui", NOW - 9),
                ("cli", {"yolo_mode": True}, NOW - 15, "cli"),
                ("live", {"yolo_mode": False}, NOW - 60),
            ]
        )
        state = self._effective()
        self.assertFalse(state["enabled"])
        self.assertEqual(state["source"], "host_state")

    def test_an_old_stamped_row_never_dominates_the_ledger(self):
        # The freshest live TUI row is beyond the freshness bound: a stamp
        # from a long-dead session says nothing about today.
        self._build_db([("old", {"yolo_mode": True}, NOW - 7 * 3600)])
        self._write_ledger(False, observed_ts=NOW - 30)
        state = self._effective()
        self.assertFalse(state["enabled"])
        self.assertNotIn("source", state)

    def test_a_child_row_is_skipped_and_the_next_live_row_answers(self):
        self._build_db(
            [
                ("child", {"yolo_mode": True, "_delegate_from": "main"}, NOW - 5),
                ("main", {"yolo_mode": False}, NOW - 60),
            ]
        )
        self.assertFalse(self._effective()["enabled"])

    def test_a_crowd_of_live_children_cannot_push_the_main_row_out(self):
        # Delegate children are source='tui' too; the WHERE-level skip keeps
        # them from consuming the row limit ahead of the eligible session.
        rows = [
            (f"child-{index}", {"yolo_mode": True, "_delegate_from": "main"}, NOW - index)
            for index in range(40)
        ]
        rows.append(("main", {"yolo_mode": False}, NOW - 300))
        self._build_db(rows)
        state = self._effective()
        self.assertFalse(state["enabled"])
        self.assertEqual(state["source"], "host_state")

    def test_an_undecodable_row_is_skipped_and_the_next_row_answers(self):
        # A BLOB model_config exercises the decode guard; the eligible row
        # below it still answers instead of the whole read failing.
        import sqlite3

        self._build_db([("main", {"yolo_mode": False}, NOW - 60)])
        connection = self._sqlite3.connect(self.hermes_home / "state.db")
        connection.execute(
            "INSERT INTO sessions (id, source, model, model_config, started_at,"
            " last_activity_at) VALUES (?, 'tui', 'm', ?, ?, ?)",
            ("blob", sqlite3.Binary(b"\x00\xff\xfe"), NOW - 200, NOW - 5),
        )
        connection.commit()
        connection.close()
        self.assertFalse(self._effective()["enabled"])

    def test_an_unstamped_newest_session_falls_back_to_the_ledger(self):
        self._build_db([("s1", {}, NOW - 60)])
        self._write_ledger(True, observed_ts=NOW - 30)
        state = self._effective()
        self.assertEqual(state["status"], "observed")
        self.assertTrue(state["enabled"])
        self.assertNotIn("source", state)

    def test_the_row_activity_timestamp_is_carried_not_restamped(self):
        self._build_db([("s1", {"yolo_mode": True}, NOW - 60)])
        state = self._effective()
        from datetime import datetime, timezone

        expected = (
            datetime.fromtimestamp(NOW - 60, tz=timezone.utc)
            .isoformat()
            .replace("+00:00", "Z")
        )
        self.assertEqual(state["observed_at"], expected)

    def test_approvals_mode_off_dominates_a_toggled_off_row(self):
        # The host's own /yolo refuses to override approvals.mode: off, so
        # the projection must not either.
        (self.hermes_home / "config.yaml").write_text(
            "approvals:\n  mode: off\n", encoding="utf-8"
        )
        self._build_db([("s1", {"yolo_mode": False}, NOW - 60)])
        state = self._effective()
        self.assertTrue(state["enabled"])

    def test_a_nested_or_manual_mode_never_reads_as_bypass(self):
        # approvals.tools.mode is a different key; mode: manual is not off;
        # a QUOTED 'false'/'no' is a plain string the host normalizes to
        # manual, so it must never read as the bypass.
        for content in (
            "approvals:\n  tools:\n    mode: off\n  mode: manual\n",
            "approvals:\n  mode: manual\n",
            "approvals:\n  mode: 'false'\n",
            "approvals:\n  mode: \"no\"\n",
            "other:\n  mode: off\n",
            "# approvals:\n#   mode: off\n",
        ):
            with self.subTest(content=content):
                (self.hermes_home / "config.yaml").write_text(content, encoding="utf-8")
                state = self._effective()
                self.assertEqual(state["status"], "idle")

    def test_a_bare_yaml_boolean_mode_reads_as_the_bypass_it_is(self):
        # YAML 1.1 reads bare false/no/off as boolean False and the host
        # normalizer maps False back to "off" — quoting is what opts out.
        for content in (
            "approvals:\n  mode: false\n",
            "approvals:\n  mode: no\n",
        ):
            with self.subTest(content=content):
                (self.hermes_home / "config.yaml").write_text(content, encoding="utf-8")
                self.assertTrue(self._effective()["enabled"])

    def test_unreadable_state_never_breaks_the_projection(self):
        for prepare in (
            lambda: (self.hermes_home / "state.db").write_bytes(b"not a database"),
            lambda: self._build_db([("s1", 42, NOW - 60)]),  # non-str model_config
            lambda: None,  # missing db entirely
        ):
            with self.subTest(prepare=prepare):
                db = self.hermes_home / "state.db"
                if db.exists():
                    db.unlink()
                prepare()
                state = self._effective()
                self.assertEqual(state["status"], "idle")

    def test_the_host_state_projection_carries_its_claim_boundary(self):
        self._build_db([("s1", {"yolo_mode": True}, NOW - 60)])
        state = self._effective()
        self.assertIn("never approval, execution", state["claim_boundary"])
        self.assertIn("real-time", state["claim_boundary"])

    def test_the_hud_payload_reads_the_persisted_toggle(self):
        # read_omh_hud runs on the wall clock, so the fixture row must be
        # fresh relative to it (the other cases pin the clock via now=NOW).
        self._build_db([("s1", {"yolo_mode": True}, time.time() - 60)])
        payload = read_omh_hud(self.omh_home, str(self.hermes_home))
        self.assertEqual(payload["yolo"]["status"], "observed")
        self.assertTrue(payload["yolo"]["enabled"])

    def test_host_session_invalid_activity_timestamps_are_rejected_without_raising(self):
        """Mutation: check isinstance(activity, (int, float)) instead of _tick(), so nan/inf/10**400/1e300
        crash datetime.fromtimestamp and True passes as 1.0."""
        from unittest import mock

        for bad_activity in (float("nan"), float("inf"), 10**400, 1e300, True):
            rows = [{"id": "s1", "model_config": {"yolo_mode": True}, "activity": bad_activity}]
            for session_id in ("", "s1"):
                with self.subTest(activity=bad_activity, session_id=session_id):
                    with mock.patch.object(
                        approval_bypass, "live_tui_session_rows", return_value=rows
                    ):
                        # now=100.0 puts True (1.0) inside the freshness window if not rejected.
                        state = effective_approval_bypass(
                            self.omh_home, str(self.hermes_home), session_id=session_id, now=100.0
                        )
                    self.assertEqual(state["status"], "idle")

    def test_host_session_negative_activity_timestamp_clamps_to_epoch(self):
        from unittest import mock

        rows = [{"id": "s1", "model_config": {"yolo_mode": True}, "activity": -10.0}]
        for session_id in ("", "s1"):
            with self.subTest(session_id=session_id):
                with mock.patch.object(
                    approval_bypass, "live_tui_session_rows", return_value=rows
                ):
                    state = effective_approval_bypass(
                        self.omh_home, str(self.hermes_home), session_id=session_id, now=10.0
                    )
                self.assertEqual(state["status"], "observed")
                self.assertTrue(state["enabled"])
                self.assertEqual(state["observed_at"], "1970-01-01T00:00:00Z")

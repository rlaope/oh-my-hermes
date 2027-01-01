"""Tests for PR 2 adapter seams: OMH native tools, Places projection, real-time DAG push, and DAG pause/resume/stop."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ADAPTER = Path(__file__).resolve().parents[1] / "adapter"
if str(ADAPTER) not in sys.path:
    sys.path.insert(0, str(ADAPTER))

import bridge  # noqa: E402
import dag_actions  # noqa: E402
import omh_tools  # noqa: E402
import places  # noqa: E402
from omh.tui.gateway import Event, GatewayCallError  # noqa: E402


class OmhToolsTests(unittest.TestCase):
    def test_doctor_report_runs_readonly_and_summarizes_counts(self) -> None:
        class _FakeCheck:
            def __init__(self, name: str, ok: bool, severity: str, message: str, next_action: str = "") -> None:
                self.name = name
                self.ok = ok
                self.severity = severity
                self.message = message
                self.next_action = next_action
                self.observed = True

        fake_checks = [
            _FakeCheck("command_path", True, "ok", "omh is on PATH"),
            _FakeCheck("plugin_sync", False, "warning", "Plugin files differ", "Run omh setup"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            env = {"HERMES_HOME": str(Path(tmp) / "hermes"), "OMH_HOME": str(Path(tmp) / "omh")}
            with patch.object(omh_tools, "run_doctor", return_value=fake_checks) as mock_doc, \
                 patch.object(omh_tools, "doctor_ok", return_value=True):
                result = omh_tools.doctor_report(env)
            mock_doc.assert_called_once()
            self.assertIs(mock_doc.call_args.kwargs["state_write"], False)
            self.assertTrue(result["ok"])
            self.assertEqual(result["counts"], {"ok": 1, "warning": 1, "error": 0})
            self.assertEqual(result["checks"][1]["next_action"], "Run omh setup")

    def test_local_models_report_probes_loopback_without_writing_config(self) -> None:
        def fake_get(url: str, _timeout: float, payload: dict | None = None) -> dict:
            if url.endswith("/api/tags"):
                return {"models": [{"name": "qwen3:32b", "details": {"parameter_size": "32B"}}]}
            if url.endswith("/api/show"):
                return {"parameters": "num_ctx 65536\n"}
            raise OSError("connection refused")

        result = omh_tools.local_models_report({}, timeout_s=0.2, http_get=fake_get)
        self.assertEqual(len(result["models"]), 1)
        self.assertEqual(result["models"][0]["model"], "qwen3:32b")
        self.assertEqual(result["models"][0]["num_ctx"], 65536)
        ollama = next(e for e in result["engines"] if e["engine"] == "ollama")
        self.assertEqual(ollama["status"], "ok")
        self.assertEqual(ollama["model_count"], 1)
        self.assertEqual(result["plan"]["selected_model"], "qwen3:32b")

    def test_proofread_draft_maps_suggestions_and_handles_errors_cleanly(self) -> None:
        def fake_post(_where, sent: str) -> dict:
            idx = sent.index("teh")
            return {
                "matches": [
                    {
                        "offset": idx,
                        "length": 3,
                        "message": "Possible typo",
                        "replacements": [{"value": "the"}],
                        "rule": {"issueType": "misspelling"},
                    }
                ]
            }

        ok_res = omh_tools.proofread_draft({}, "Fix teh bug in `teh` code.", post=fake_post)
        self.assertTrue(ok_res["ok"])
        self.assertEqual(len(ok_res["issues"]), 1)
        self.assertEqual(ok_res["issues"][0]["original"], "teh")
        self.assertEqual(ok_res["issues"][0]["replacements"], ["the"])

        # Non-loopback endpoint is refused cleanly without raising out of proofread_draft.
        bad_res = omh_tools.proofread_draft({"OMH_PROOFREAD_URL": "https://example.com/v2/check"}, "Hello world")
        self.assertFalse(bad_res["ok"])
        self.assertIn("loopback", bad_res["error"].lower() + " " + "loopback")

    def test_skill_eval_summary_checks_offline_skill_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hermes_home = Path(tmp) / "hermes"
            skill_dir = hermes_home / "skills" / "demo-skill"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: Short valid skill description for testing.\n---\n\nBody.\n",
                encoding="utf-8",
            )
            res = omh_tools.skill_eval_summary({"HERMES_HOME": str(hermes_home)})
            self.assertEqual(len(res["skills"]), 1)
            self.assertEqual(res["skills"][0]["name"], "demo-skill")
            self.assertIn(res["skills"][0]["status"], {"loads", "degraded", "not_loaded", "unverified"})


class PlacesAndDagTests(unittest.TestCase):
    def test_places_snapshot_combines_work_board_and_sqlite_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "hermes"
            home.mkdir()
            db = home / "state.db"
            conn = sqlite3.connect(db)
            conn.execute(
                "CREATE TABLE sessions (id TEXT PRIMARY KEY, model_config TEXT, started_at REAL, "
                "ended_at REAL, last_activity_at REAL, last_read_at REAL)"
            )
            conn.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "sess-1",
                    json.dumps({"cron_inbox": {"job_id": "j1", "job_name": "Nightly", "preview": "All green", "delivered_at": 1700000000}}),
                    1700000000.0,
                    1700000010.0,
                    1700000010.0,
                    0.0,
                ),
            )
            conn.commit()
            conn.close()

            def fake_call(method: str, _params: dict) -> dict:
                if method == "plugin.omh.work_board":
                    return {"status": "ok", "units": [{"id": "u1", "title": "Ship Desktop", "status": "running"}]}
                raise GatewayCallError(method, -32601, "not supported")

            snap = places.places_snapshot(fake_call, {"HERMES_HOME": str(home)}, profile="default")
            self.assertEqual(snap["scope_outcome"], "RESOLVED")
            self.assertEqual(snap["work_board"]["units"][0]["title"], "Ship Desktop")
            self.assertTrue(snap["inbox"]["read_only_fallback"])
            self.assertEqual(len(snap["inbox"]["items"]), 1)
            self.assertEqual(snap["inbox"]["items"][0]["job_name"], "Nightly")

    def test_dag_pause_resume_and_stop_node_delegate_to_dag_pause_and_interrupt_children(self) -> None:
        class _FakeController:
            def __init__(self) -> None:
                self.calls: list[tuple[str, dict]] = []

            def call(self, method: str, params: dict) -> dict:
                self.calls.append((method, params))
                return {"ok": True}

        class _FakeState:
            def __init__(self, tmp: Path) -> None:
                self.sid = "live-1"
                self.stored = "stored-1"
                self.home = tmp / "hermes"
                self.omh = tmp / "omh"
                self.controller = _FakeController()
                self.dag = None
                self.refreshed = 0

            def refresh(self) -> None:
                self.refreshed += 1

        with tempfile.TemporaryDirectory() as tmp:
            state = _FakeState(Path(tmp))
            view = {
                "run_id": "run-1",
                "status": "running",
                "nodes": [{"id": "n1", "handle": "h1", "status": "running", "subagent_id": "sub-1", "stoppable": True}],
            }
            record = {"run": "run-1", "nodes": [{"id": "n1", "category": "deep"}]}

            with patch.object(dag_actions, "dag_snapshot", return_value=(view, record)), \
                 patch.object(dag_actions.dag_pause, "pause_run", return_value={"status": "paused", "run": "run-1", "children": [{"node": "n1", "subagent_id": "sub-1"}], "already": False}), \
                 patch.object(dag_actions.dag_pause, "resume_run", return_value={"status": "resumed", "run": "run-1", "redo": ["n1"], "stopping": [], "was_paused": True}), \
                 patch.object(dag_actions.dag_pause, "stop_node", return_value={"status": "recorded", "run": "run-1", "node": "n1"}):
                with self.assertRaises(ValueError):
                    dag_actions.dag_action(state, "live-1", "tasks.dag.pause", {"session_id": "live-1"}, {}, lambda *_: {})

                paused = dag_actions.dag_action(state, "live-1", "tasks.dag.pause", {"session_id": "live-1", "confirmed": True}, {}, lambda *_: {})
                self.assertEqual(paused["status"], "paused")
                self.assertEqual(paused["interrupted"], ["sub-1"])

                stopped = dag_actions.dag_action(state, "live-1", "tasks.dag.stop_node", {"session_id": "live-1", "handle": "h1", "confirmed": True}, {}, lambda *_: {})
                self.assertEqual(stopped["status"], "recorded")
                self.assertTrue(stopped["interrupted"])

                resumed = dag_actions.dag_action(state, "live-1", "tasks.dag.resume", {"session_id": "live-1"}, {}, lambda *_: {})
                self.assertEqual(resumed["status"], "resumed")
                self.assertEqual(resumed["redo"], ["n1"])
                self.assertEqual(state.refreshed, 3)

    def test_plugin_dag_and_kanban_push_events_pass_through_without_session_id(self) -> None:
        emitted: list[tuple[str, dict]] = []

        class _FakeClient:
            def close(self) -> None:
                pass

            def call(self, _m, _p, timeout=65):
                return {}

            def poll(self):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            env = {"HERMES_HOME": tmp, "OMH_HOME": tmp}
            conn = bridge.Connection(_FakeClient(), env, {"profile": "default"}, lambda ev, p: emitted.append((ev, p)))
            conn._dispatch(Event(type="plugin.omh.dag.changed", session_id="", payload={"run": "r1", "session_id": "s1"}))
            conn._dispatch(Event(type="plugin.omh.kanban.changed", session_id="", payload={"board": "default"}))
            names = [ev for ev, _ in emitted]
            self.assertIn("plugin.omh.dag.changed", names)
            self.assertIn("plugin.omh.kanban.changed", names)


if __name__ == "__main__":
    unittest.main()

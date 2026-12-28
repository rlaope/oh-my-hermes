"""Real OS PTY tests for inline saved DAG snapshot rendering on startup resume.

Runs `omh.tui.app.main` in a child process on an OS pty with `_tui_gateway_replay`
and throwaway homes holding a real saved DAG record, verifying:
- wide PTY (120 cols) renders labeled Saved DAG snapshot boxes and edges
  while preserving ordinary Markdown tables;
- narrow PTY (48 cols) renders the labeled Saved DAG snapshot as a tree.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import unittest

from _delegation_state import PARENT, homes
from _tui_gateway_replay import Scenario, materialize, recorded_answer, spans
from _tui_pty import dag_terminal
from omh.plugin_bundle.omh.dag_run import DAG_SCHEMA_VERSION, record_path

NOW = 1_800_000_000.0


def _write_saved_run(omh_home: Path, session_id: str, run_id: str, *, name: str) -> None:
    path = record_path(omh_home, session_id, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "schema_version": DAG_SCHEMA_VERSION,
        "run": run_id,
        "session_id": session_id,
        "name": name,
        "created_at": NOW - 10.0,
        "updated_at": NOW,
        "repairs": {},
        "nodes": [
            {
                "id": "step-1",
                "label": "Build Core",
                "prompt": "Build core",
                "category": "quick",
                "depends_on": [],
                "write_scope": [],
                "attempts": [
                    {
                        "n": 1,
                        "handed_out_at": NOW - 5.0,
                        "settled_at": NOW,
                        "outcome": "accepted",
                        "token": "tok-1",
                    }
                ],
            },
            {
                "id": "step-2",
                "label": "Verify Core",
                "prompt": "Verify core",
                "category": "quick",
                "depends_on": ["step-1"],
                "write_scope": [],
                "attempts": [
                    {
                        "n": 1,
                        "handed_out_at": NOW - 4.0,
                        "settled_at": NOW,
                        "outcome": "accepted",
                        "token": "tok-2",
                    }
                ],
            },
        ],
    }
    path.write_text(json.dumps(record), encoding="utf-8")


def _run_pty_resume(
    test: unittest.TestCase,
    *,
    cols: int,
    rows: int,
    run_id: str,
    run_name: str,
    wait_for_pred,
    wait_label: str,
) -> tuple[str, str]:
    if importlib.util.find_spec("termios") is None:
        test.skipTest("the OMH TUI needs termios")
    with homes() as home:
        home.session(PARENT, "claude-opus-5-5")
        _write_saved_run(home.omh, PARENT, run_id, name=run_name)
        root = home.omh.parent
        messages = [
            {"role": "user", "text": "Resume my DAG run"},
            {
                "role": "tool",
                "name": "omh_dag",
                "tool_call_id": f"tc-{run_id}",
                "args": {
                    "action": "define",
                    "run": run_id,
                    "owner_session_id": PARENT,
                },
            },
            {
                "role": "assistant",
                "text": "Summary:\n\n| Item | State |\n| --- | --- |\n| Alpha | Ready |\n",
            },
        ]
        materialize(
            root,
            Scenario(
                "session",
                spans("session", "startup"),
                answers=(
                    ("config.get", {"result": {"config": {}}}),
                    ("config.get", {"result": {"mtime": 100.0}}),
                    ("commands.catalog", recorded_answer("session", "commands_catalog")),
                    ("session.list", recorded_answer("session", "session_list")),
                    ("model.options", recorded_answer("parity", "model_options")),
                    (
                        "session.resume",
                        {
                            "result": {
                                "session_id": "live-pty-resumed",
                                "stored_session_id": PARENT,
                                "message_count": len(messages),
                                "messages": messages,
                                "info": {
                                    "model": "claude-opus-5-5",
                                    "tools": {},
                                    "skills": {},
                                    "cwd": str(root),
                                    "lazy": True,
                                },
                            }
                        },
                    ),
                ),
            ),
        )
        with dag_terminal(test, home, cols, rows, resume=PARENT) as session:
            session.wait_for(lambda: wait_for_pred(session.text()), wait_label)
            return session.text(), session.diagnostic()


class DagResumePtyTests(unittest.TestCase):
    def test_wide_pty_startup_resume_draws_saved_dag_boxes_and_edges(self) -> None:
        rendered, diag = _run_pty_resume(
            self,
            cols=120,
            rows=48,
            run_id="run-pty-wide",
            run_name="Wide Pty Plan",
            wait_for_pred=lambda s: (
                "Saved DAG snapshot" in s
                and "run-pty-wide" in s
                and "Build Core" in s
                and "Verify Core" in s
                and "Alpha" in s
            ),
            wait_label="wide saved DAG snapshot and markdown table",
        )
        self.assertIn("Saved DAG snapshot", rendered, diag)
        self.assertIn("run-pty-wide", rendered, diag)
        self.assertIn("┌", rendered, diag)
        self.assertIn("└", rendered, diag)
        self.assertIn("▼", rendered, diag)
        self.assertIn("Alpha", rendered, diag)
        self.assertIn("Ready", rendered, diag)
        self.assertNotIn("DAG plan", rendered, diag)
        self.assertNotIn("end ·", rendered, diag)

    def test_narrow_pty_startup_resume_draws_saved_dag_tree(self) -> None:
        rendered, diag = _run_pty_resume(
            self,
            cols=48,
            rows=44,
            run_id="run-pty-narrow",
            run_name="Narrow Pty Plan",
            wait_for_pred=lambda s: (
                "Saved DAG snapshot" in s
                and "run-pty-narrow" in s
                and "Build Core" in s
                and "Verify Core" in s
            ),
            wait_label="narrow saved DAG snapshot tree",
        )
        self.assertIn("Saved DAG snapshot", rendered, diag)
        self.assertIn("run-pty-narrow", rendered, diag)
        self.assertTrue("├─" in rendered or "└─" in rendered, diag)
        self.assertNotIn("DAG plan", rendered, diag)
        self.assertNotIn("end ·", rendered, diag)


if __name__ == "__main__":
    unittest.main()

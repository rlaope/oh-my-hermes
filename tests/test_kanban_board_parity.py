"""K4 parity: one board, the same status and evidence words on every surface that draws it.

The same fixture board goes through the OMH HUD's lane read (`read_kanban_lanes`), the OMH TUI's agent rows
(`panel_lines`, which shows Hermes' own status word for a board lane), `omh coding status`'s Hermes worker rows
(`_hermes_workers` / `_hermes_state_text`, the evidence word) and `omh hermes kanban` (`kanban_board_payload`), and
each surface's word for each task must match the board payload's. The board payload, passed through the omher bridge's
own field check (`kanban_board_rows`), is written as `apps/omher/src/lib/__fixtures__/kanban-board.json` with the words
every surface agreed on; omher's `kanbanBoard.test.ts` feeds that same file to `groupForBot` / `taskLabel` and asserts
the same words. The fixture is pinned here byte for byte, so a change on any side fails one of the two tests.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _local_package import load_local_package
from _tui_lines import line_text

load_local_package()

from omh.coding import status_board  # noqa: E402
from omh.maintenance.kanban_board import kanban_board_payload  # noqa: E402
from omh.plugin_bundle.omh.kanban_board_reader import read_kanban_lanes  # noqa: E402
from omh.plugin_bundle.omh.runtime_reader import read_omh_hud  # noqa: E402
from omh.system.paths import OmhPaths  # noqa: E402
from omh.tui.panels import panel_lines  # noqa: E402
from omh.tui.theme import DEFAULT_THEME  # noqa: E402
from test_kanban_board_cli import NOW, build, run, task  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "apps" / "omher" / "src" / "lib" / "__fixtures__" / "kanban-board.json"
BRIDGE = ROOT / "apps" / "omher" / "bridge" / "omher_bridge.py"

# Open tasks only, so the HUD's lane read (open lanes plus the lingering finished ones) sees every one of them.
TASKS = [
    task("t_par00001", "running", title="Build the board read", assignee="kami", started_at=NOW - 300, worker_pid=7,
         last_heartbeat_at=NOW - 2, created_at=NOW - 500),
    task("t_par00002", "blocked", title="Wait on CI", assignee="kami", block_kind="needs_input", created_at=NOW - 400),
    task("t_par00003", "ready", title="Write the notes", assignee="friren", created_at=NOW - 300),
    task("t_par00004", "done", title="Plan it", assignee="kami", created_at=NOW - 200, completed_at=NOW - 60),
]
RUNS = [run("t_par00001", None, started_at=NOW - 300), run("t_par00002", "blocked"), run("t_par00004", "completed")]
EVENTS = [("t_par00002", "blocked", {"reason": "CI on #3300", "kind": "needs_input"})]
# What every surface must say for each task: Hermes' status word and OMH's evidence word.
WORDS = {
    "t_par00001": ("running", "running"),
    "t_par00002": ("blocked", "blocked"),
    "t_par00003": ("ready", "not run"),
    "t_par00004": ("done", "reported done"),
}


def _bridge():
    spec = importlib.util.spec_from_file_location("omher_bridge_kanban_parity", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    sys.modules["omher_bridge_kanban_parity"] = module
    spec.loader.exec_module(module)
    return module


class KanbanWordParity(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hermes = self.root / ".hermes"
        self.omh = self.root / ".omh"
        self.hermes.mkdir()
        env = mock.patch.dict(os.environ, {"HOME": str(self.root), "OMH_HOME": str(self.omh),
                                           "HERMES_HOME": str(self.hermes), "HERMES_KANBAN_HOME": "",
                                           "HERMES_KANBAN_BOARD": ""})
        env.start()
        self.addCleanup(env.stop)
        clock = mock.patch("omh.plugin_bundle.omh.kanban_board_reader.time.time", return_value=float(NOW))
        clock.start()
        self.addCleanup(clock.stop)
        build(self.hermes / "kanban.db", tasks=TASKS, runs=RUNS, events=EVENTS)

    def board(self) -> dict:
        return kanban_board_payload(self.hermes, now=NOW)

    def test_the_board_payload_says_the_words(self) -> None:
        got = {row["id"]: (row["status"], row["evidence"]) for row in self.board()["tasks"]}
        self.assertEqual(got, WORDS)

    def test_the_hud_lanes_and_the_tui_rows_say_the_same_status(self) -> None:
        lanes = read_kanban_lanes(self.hermes, now=NOW, limit=8)
        by_title = {row["action"]: row["native_status"] for row in lanes["rows"]}
        titles = {row["id"]: row["title"] for row in self.board()["tasks"]}
        for identity, (status, _) in WORDS.items():
            self.assertEqual(by_title[titles[identity]], status, identity)
        hud = read_omh_hud(self.omh, self.hermes, status={"runs": []})
        lines = [line_text(line) for line in panel_lines(hud, 160, 30, DEFAULT_THEME, float(NOW))]
        for identity, (status, _) in WORDS.items():
            line = next(text for text in lines if titles[identity] in text)
            self.assertIn(f"{status} ", line, identity)  # the TUI tail keeps Hermes' own status word

    def test_omh_coding_status_says_the_same_words(self) -> None:
        # `omh coding status` prints one word per worker: OMH's evidence word where the lane has one (running,
        # blocked, reported done), else the lane's own word (`queued`, `stale`). The board payload carries both, so
        # the status board's word is the payload's lane word through the same table, and wherever it is an evidence
        # word it is the payload's evidence word.
        from omh.evidence.labels import CONFIDENCES

        paths = OmhPaths(omh_home=self.omh, hermes_home=self.hermes)
        workers = status_board._hermes_workers(paths, "2027-01-15T08:00:00Z", limit=16)
        rows = [row for row in workers["rows"] if row["source"] == status_board.SOURCE_HERMES_KANBAN]
        board = {row["title"]: row for row in self.board()["tasks"]}
        said = {board[row["summary"]]["id"]: status_board._hermes_state_text(row) for row in rows}
        self.assertEqual(set(said), set(WORDS))
        for row in board.values():
            word = said[row["id"]]
            self.assertEqual(word, status_board._HERMES_STATE_TEXT[row["lane"]], row["id"])
            if word in CONFIDENCES:
                self.assertEqual(word, row["evidence"], row["id"])
        self.assertEqual(said["t_par00003"], "queued")  # a never-run task: lane `queued`, evidence `not run`

    def test_the_omher_fixture_is_this_board_through_the_bridge(self) -> None:
        kept = _bridge().kanban_board_rows(json.dumps(self.board()))
        fixture = json.dumps({"read": {"omh": "ok", "board": kept},
                              "words": {k: {"status": s, "evidence": e} for k, (s, e) in WORDS.items()}},
                             indent=2, sort_keys=True) + "\n"
        if os.environ.get("OMH_WRITE_KANBAN_FIXTURE") == "1":
            FIXTURE.write_text(fixture, encoding="utf-8")
        self.assertEqual(FIXTURE.read_text(encoding="utf-8"), fixture,
                         "re-derive with OMH_WRITE_KANBAN_FIXTURE=1 and run kanbanBoard.test.ts")


class VerificationReceiptGoldenParityTests(unittest.TestCase):
    """VRC-6 / ORP-1..3: 6 golden fixtures match across board_reader, readback, and TUI."""

    _COMMIT_SHA = "0123456789abcdef0123456789abcdef01234567"
    _STALE_SHA = "1111111111111111111111111111111111111111"

    def test_golden_fixtures_parity_across_reader_readback_and_tui(self) -> None:
        from omh.plugin_bundle.omh.kanban_readback import KANBAN_READBACK_KEY, transform_kanban_readback
        from omh.tui.kanban_view import activity_ticket

        def receipt(run_id=42, commit_sha=None, snapshot_mode="detached_commit", dirty=False, ok=True, status="passed", exit_code=0):
            return {
                "schema_version": "kanban_verification_receipt/v1",
                "task_id": "t_1a2b3c4d",
                "run_id": run_id,
                "commit_sha": commit_sha or self._COMMIT_SHA,
                "snapshot_mode": snapshot_mode,
                "dirty": dirty,
                "checks_digest": "a" * 64,
                "checks": [{
                    "check_id": "unit_tests",
                    "tier": "unit",
                    "exit_code": exit_code,
                    "duration_ms": 1240,
                    "status": status,
                    "artifact_refs": [] if ok else ["attachments/t_1a2b3c4d/run_42_unit_tests.log"],
                }],
                "ok": ok,
                "verified_at": "2026-12-10T12:00:00Z",
            }

        cases = [
            ("valid_pass", receipt(), "verified", "verified"),
            ("check_fail", receipt(ok=False, status="failed", exit_code=1), "failed", "reported done"),
            ("dirty_rejected", receipt(snapshot_mode="clean_worktree", dirty=True, ok=False), "failed", "reported done"),
            ("contradictory_ok_failed_status", receipt(ok=True, status="failed", exit_code=1), "unverified", "reported done"),
            ("contradictory_ok_nonzero_exit", receipt(ok=True, status="passed", exit_code=1), "unverified", "reported done"),
            ("stale_run_id", receipt(run_id=41), "unverified", "reported done"),
            ("stale_commit_sha", receipt(commit_sha=self._STALE_SHA), "unverified", "reported done"),
            ("spoofed_metadata", None, "none", "reported done"),
        ]
        for name, ev, expected_lane_status, expected_readback_conf in cases:
            with self.subTest(fixture=name), tempfile.TemporaryDirectory() as tmp:
                hermes = Path(tmp)
                runs = [{"id": 42, "task_id": "t_1a2b3c4d", "status": "completed", "started_at": NOW - 20, "outcome": "completed",
                         "metadata": json.dumps({"verification_receipt": receipt()}) if ev is None else json.dumps({"head_sha": self._COMMIT_SHA})}]
                events = [("t_1a2b3c4d", "verification_receipt", ev)] if ev else []
                build(hermes / "kanban.db", tasks=[{"id": "t_1a2b3c4d", "title": "Golden", "status": "review", "created_at": NOW - 30, "started_at": NOW - 20}], runs=runs, events=events)
                lanes = read_kanban_lanes(hermes, now=NOW)
                row = lanes["rows"][0]
                self.assertEqual(row["verification_status"], expected_lane_status)
                ticket = activity_ticket(row)
                self.assertIsNotNone(ticket)
                assert ticket is not None
                self.assertEqual(ticket.verification_status, expected_lane_status)

                show_json = json.dumps({
                    "ok": True,
                    "task": {"id": "t_1a2b3c4d", "title": "Golden", "status": "done"},
                    "runs": [{"id": 42, "task_id": "t_1a2b3c4d", "status": "completed", "outcome": "completed", "head_sha": self._COMMIT_SHA}],
                    "comments": [],
                    "events": [{"id": 1, "task_id": "t_1a2b3c4d", "run_id": 42, "kind": "verification_receipt", "payload": ev}] if ev else [],
                })
                transformed = transform_kanban_readback("kanban_show", show_json)
                self.assertIsNotNone(transformed)
                _, body = transformed.split("\n", 1)
                self.assertEqual(json.loads(body)[KANBAN_READBACK_KEY]["confidence"], expected_readback_conf)


if __name__ == "__main__":
    unittest.main()

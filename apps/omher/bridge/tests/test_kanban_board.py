"""The Hermes Kanban board (`bots.kanban_board`, BOUNDARY rule 77): one more entry in rule 43's `OMH_READS` table,
`omh --hermes-home <root> hermes kanban`, run through `run_omh_read`; the bridge keeps only checked, clipped fields of
its answer and opens no board itself. No Hermes, no real `omh`: the read is faked."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402


def task(**over) -> dict:
    base = {"id": "t_0a1b2c3d", "title": "Ship the board read", "status": "blocked", "lane": "blocked",
            "evidence": "blocked", "assignee": "kami", "parents": ["t_00000001"], "children": [],
            "created_at": 1_800_000_000, "updated_at": 1_800_000_100, "started_at": 1_800_000_010,
            "completed_at": None, "runs": 1, "retry_pending": False,
            "contract": {"kind": "pr", "repo": "rlaope/oh-my-hermes", "pr_url": "https://github.com/rlaope/oh-my-hermes/pull/3300",
                         "pr_number": 3300, "ci": "pending"},
            "worker": {"model": "gpt-5.6-sol", "effort": "high", "tokens": 1234, "turns": 3, "tools": 4, "match": "worker_session_id"},
            "block_reason": "CI on #3300", "block_reason_source": "blocked", "block_kind": "needs_input"}
    base.update(over)
    return base


def answer(*tasks: dict, **over) -> str:
    base = {"schema_version": "omh_kanban_board/v1", "state": "ok", "board": "default", "boards": ["default", "ops"],
            "hermes_version_ok": True, "min": "0.23.5", "dispatcher_presence": "observed", "selection_capped": False,
            "tasks": list(tasks), "counts": {}}
    base.update(over)
    return json.dumps(base)


class Answer(unittest.TestCase):
    def test_every_field_is_kept_checked(self):
        board = ob.kanban_board_rows(answer(task()))
        self.assertEqual((board["state"], board["board"], board["boards"], board["dispatcher_presence"]),
                         ("ok", "default", ["default", "ops"], "observed"))
        self.assertEqual((board["hermes_version_ok"], board["min"], board["selection_capped"]), (True, "0.23.5", False))
        [row] = board["tasks"]
        expected = {k: v for k, v in task().items()}
        expected["worker"] = {k: v for k, v in expected["worker"].items() if k != "match"}
        self.assertEqual(row, expected)

    def test_a_value_of_an_unknown_shape_is_dropped_or_read_safe(self):
        board = ob.kanban_board_rows(answer(
            task(id="../etc"),  # not a task id: no row
            task(id="t_00000002", status="exploded", lane="flying", evidence="shipped!", assignee="Kami Bot",
                 title="a\x1b[31mred\x07 title " + "x" * 500, parents=["t_1", "../x", 5], runs=-1,
                 contract={"kind": "pr", "pr_url": "javascript:alert(1)", "repo": "a b", "ci": "Bad CI"},
                 worker={"model": "m\u202e", "tokens": "lots", "cost_usd": True},
                 block_reason="r" * 900, block_reason_source="Some Source", block_kind=7, body="secret body",
                 result="secret result", comments=["c"]),
        ))
        [row] = board["tasks"]
        self.assertEqual((row["status"], row["lane"], row["evidence"], row["assignee"]),
                         ("unknown", "queued", "not run", ""))  # an unknown word never reads as done
        self.assertNotIn("\x1b", row["title"])
        self.assertLessEqual(len(row["title"]), 160)
        self.assertEqual(row["parents"], ["t_1"])
        self.assertEqual(row["runs"], 0)
        self.assertEqual(row["contract"], {"kind": "unknown", "repo": "", "pr_url": "", "pr_number": None, "ci": ""})
        self.assertEqual(row["worker"], {"model": "m", "effort": "", "tokens": 0, "turns": 0, "tools": 0})
        self.assertLessEqual(len(row["block_reason"]), 300)
        self.assertEqual((row["block_reason_source"], row["block_kind"]), ("", ""))
        for gone in ("body", "result", "comments"):
            self.assertNotIn(gone, row)

    def test_the_board_states_pass_and_needs_hermes_says_its_minimum(self):
        for state in ("no_board", "needs_hermes", "unreadable", "refused"):
            self.assertEqual(ob.kanban_board_rows(answer(state=state))["state"], state)
        old = ob.kanban_board_rows(answer(state="needs_hermes", hermes_version_ok=False))
        self.assertEqual((old["hermes_version_ok"], old["min"]), (False, "0.23.5"))
        self.assertEqual(ob.kanban_board_rows(answer(board="../x", boards=["Ops", "ops"]))["boards"], ["ops"])

    def test_anything_but_the_board_is_no_answer(self):
        for out in (None, "", "not json", answer(schema_version="x/v9"), answer(state="sort-of"),
                    json.dumps({"schema_version": "omh_kanban_board/v1", "state": "ok"}),
                    "x" * (ob.OMH_READ_OUTPUT_MAX + 1)):
            self.assertIsNone(ob.kanban_board_rows(out), str(out)[:40])

    def test_at_most_five_hundred_tasks(self):
        board = ob.kanban_board_rows(answer(*(task(id=f"t_{i:08x}") for i in range(600))))
        self.assertEqual(len(board["tasks"]), ob.KANBAN_TASKS_MAX)


class Op(unittest.TestCase):
    def bridge(self):
        return ob.Bridge(token="t", hermes_home=Path(tempfile.gettempdir()))

    def test_the_one_fixed_argv(self):
        home = Path("/h") / ".hermes"
        self.assertEqual(ob.OMH_READS["kanban_board"], ("hermes", "kanban"))
        self.assertEqual(ob.omh_read_argv("/x/omh", home, "kanban_board"),
                         ["/x/omh", "--hermes-home", str(home), "hermes", "kanban"])

    def test_the_op_reads_through_rule_43s_runner_and_takes_nothing_from_the_page(self):
        seen = []

        def read(omh, home, key, timeout=None):
            seen.append((omh, key))
            return answer(task())

        with mock.patch.object(ob, "omh_path", lambda *a, **k: "/u/bin/omh"), mock.patch.object(ob, "run_omh_read", read):
            got = asyncio.run(self.bridge().op_bots_kanban_board({"board": "../x", "argv": ["rm"]}))
        self.assertEqual(seen, [("/u/bin/omh", "kanban_board")])
        self.assertEqual((got["omh"], got["board"]["state"], [t["id"] for t in got["board"]["tasks"]]),
                         ("ok", "ok", ["t_0a1b2c3d"]))

    def test_missing_and_unavailable_omh(self):
        with mock.patch.object(ob, "omh_path", lambda *a, **k: None):
            self.assertEqual(asyncio.run(self.bridge().op_bots_kanban_board({})), {"omh": "missing", "board": None})
        # an omh from before the board read exits non-zero (argparse), which run_omh_read answers as None
        with mock.patch.object(ob, "omh_path", lambda *a, **k: "/u/bin/omh"), \
                mock.patch.object(ob, "run_omh_read", lambda *a, **k: None):
            self.assertEqual(asyncio.run(self.bridge().op_bots_kanban_board({})), {"omh": "unavailable", "board": None})

    def test_never_forwarded_to_a_peer(self):
        self.assertNotIn("bots.kanban_board", ob.PEER_FORWARD)


if __name__ == "__main__":
    unittest.main()

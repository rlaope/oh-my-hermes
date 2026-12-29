"""The run row's pause and resume keys pressed in the production TUI over an OS pty.

The real `omh.tui.app.main` runs in a child process on a pty; its gateway is the replay fake
(`_tui_gateway_replay`), and its homes are throwaway ones holding a real dag-ulw record and delegation ledger. The
test presses the keys a person presses (Down, Up, `x`, `x`, `r`) and reads back three things: the screen, the frames
the TUI sent Hermes, and the run's record on disk. No model is called and no real home is read or written.
"""
from __future__ import annotations

import importlib.util
import time
import unittest

from _delegation_state import PARENT, homes, stop
from _tui_gateway_replay import Scenario, materialize, recorded_answer, spans
from _tui_pty import dag_terminal
from test_dag_pause import GRAPH, RUN, at, attempts, child, record_of
from test_dag_tool import handoff, slots_table

DOWN, UP = b"\x1b[B", b"\x1b[A"
COLUMNS, ROWS = 120, 44


class RunRowPtyTests(unittest.TestCase):
    def test_x_twice_pauses_the_run_and_r_resumes_it(self) -> None:
        if importlib.util.find_spec("termios") is None:
            self.skipTest("the OMH TUI needs termios")
        t0 = time.time() - 600
        with homes() as home:
            slots_table(home)
            self.assertEqual(at(t0, action="define", run=RUN, name="Feature", goal="ship the feature",
                                nodes=GRAPH)["status"], "ok")
            for key in ("a", "b", "c"):
                child(home, key, t0 + 1)
            stop(home, "child-a", "completed", now=t0 + 5)
            handoff(home, RUN, "a")
            self.assertEqual(at(t0 + 6, action="settle", run=RUN, node="a", outcome="accepted")["status"], "ok")

            root = home.omh.parent
            materialize(root, Scenario("session", spans("session", "startup"), answers=(
                ("config.get", {"result": {"config": {}}}),
                ("config.get", {"result": {"mtime": 100.0}}),
                ("commands.catalog", recorded_answer("session", "commands_catalog")),
                ("session.list", recorded_answer("session", "session_list")),
                ("model.options", recorded_answer("parity", "model_options")),
                ("session.create", {"result": {
                    "session_id": "live-pty", "stored_session_id": PARENT, "message_count": 0, "messages": [],
                    "info": {"model": "m", "tools": {}, "skills": {}, "cwd": str(root), "lazy": True},
                }}),
                ("session.interrupt", {"result": {"ok": True}}),
                ("subagent.interrupt", {"result": {"found": True}}),
                ("prompt.submit", {"result": {"status": "streaming", "user_row_id": 1}}),
            )))
            with dag_terminal(self, home, COLUMNS, ROWS) as session:
                # The HUD reads the scratch homes and draws the run's tree, its own row on top.
                session.wait_for(lambda: "DAG · Feature" in session.text(), "the run's tree")
                self.assertNotIn("paused", session.text().split("DAG · Feature", 1)[1].splitlines()[0], session.diagnostic())

                session.send(DOWN)  # the tree takes the keys, on a running node's row
                for _ in range(12):
                    if "x pause run" in session.text():
                        break
                    session.send(UP)
                self.assertIn("x pause run", session.text(), session.diagnostic())

                session.send(b"x")
                self.assertIn("x again pauses run Feature", session.text(), session.diagnostic())
                self.assertIsNone(record_of(home).get("paused_at"), "one x asks; it pauses nothing")
                self.assertEqual(session.sent("subagent.interrupt"), [], session.diagnostic())

                session.send(b"x")
                session.wait_for(lambda: "Paused dag run Feature" in session.text(), "the pause notice")
                self.assertIsNotNone(record_of(home).get("paused_at"), session.diagnostic())
                self.assertEqual(sorted(params["subagent_id"] for params in session.sent("subagent.interrupt")),
                                 ["sa-b", "sa-c"], session.diagnostic())
                self.assertEqual(session.sent("session.interrupt"), [{"session_id": "live-pty"}], session.diagnostic())
                self.assertIn("Hermes took the interrupt for 2 children", " ".join(session.text().split()), session.diagnostic())
                self.assertEqual(attempts(home, "b")[-1]["stop_asked"]["children"], ["sa-b"])
                self.assertEqual(session.sent("prompt.submit"), [], "a pause sends no prompt")

                # Hermes reports both children interrupted; the next HUD read draws the run as paused.
                moment = time.time()
                stop(home, "child-b", "interrupted", now=moment)
                stop(home, "child-c", "interrupted", now=moment)
                session.wait_for(lambda: "DAG · Feature" in session.text()
                         and "paused" in session.text().split("DAG · Feature")[-1].splitlines()[0], "the paused run row")
                self.assertEqual(at(time.time(), action="ready", run=RUN)["calls"], [], "a paused run hands nothing out")
                self.assertEqual(session.sent("prompt.submit"), [], "nothing resumed the run by itself")

                if "r resume run" not in session.text():  # the keys may have gone back to the composer meanwhile
                    session.send(DOWN)
                self.assertIn("r resume run", session.text(), session.diagnostic())
                session.send(b"r")
                session.wait_for(lambda: "Resumed dag run Feature" in session.text(), "the resume notice")
                self.assertIsNone(record_of(home).get("paused_at"), session.diagnostic())
                self.assertEqual([params["text"] for params in session.sent("prompt.submit")], ["continue"], session.diagnostic())
                self.assertEqual([item["outcome"] for item in attempts(home, "b")], ["interrupted"])
                self.assertEqual(len(attempts(home, "a")), 1, "the accepted node is not touched")
                self.assertEqual(record_of(home)["repairs"], {})
                ready = at(time.time() + 1, action="ready", run=RUN)
                self.assertEqual(sorted(key for call in ready["calls"] for key in call["nodes"]), ["b", "c"])
                self.assertIsNone(session.child.poll(), session.diagnostic())


if __name__ == "__main__":
    unittest.main()

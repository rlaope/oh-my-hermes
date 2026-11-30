"""The run row's pause and resume keys pressed in the production TUI over an OS pty.

The real `omh.tui.app.main` runs in a child process on a pty; its gateway is the replay fake
(`_tui_gateway_replay`), and its homes are throwaway ones holding a real dag-ulw record and delegation ledger. The
test presses the keys a person presses (Down, Up, `x`, `x`, `r`) and reads back three things: the screen, the frames
the TUI sent Hermes, and the run's record on disk. No model is called and no real home is read or written.
"""
from __future__ import annotations

import codecs
import importlib.util
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time
import unittest

from _delegation_state import PARENT, homes, stop
from _tui_gateway_replay import Scenario, client_frames, materialize, recorded_answer, replay_env, spans
from _vt_screen import VTScreen
from test_dag_pause import GRAPH, RUN, at, attempts, child, record_of
from test_dag_tool import handoff, slots_table

DOWN, UP = b"\x1b[B", b"\x1b[A"
COLUMNS, ROWS = 120, 44


class RunRowPtyTests(unittest.TestCase):
    def test_x_twice_pauses_the_run_and_r_resumes_it(self) -> None:
        if importlib.util.find_spec("termios") is None:
            self.skipTest("the OMH TUI needs termios")
        import pty
        import termios

        repo = Path(__file__).resolve().parents[1]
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
            env = replay_env(root)
            env.update(HOME=str(root), HERMES_HOME=str(home.hermes), OMH_HOME=str(home.omh), HERMES_CWD=str(root),
                       TERM="xterm-256color", TERM_PROGRAM="Apple_Terminal",
                       PYTHONPATH=os.pathsep.join((str(repo), str(repo / "tests"))), PYTHONDONTWRITEBYTECODE="1",
                       OMH_TUI_UPDATE_CHECK="0", OMH_NO_TUI="0", OMH_TUI_KEYBOARD="legacy")
            master, slave = pty.openpty()
            termios.tcsetwinsize(slave, (ROWS, COLUMNS))
            screen = VTScreen(rows=ROWS, cols=COLUMNS)
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            raw = bytearray()
            child_process = None

            def text() -> str:
                return "\n".join(screen.lines())

            def diagnostic() -> str:
                return (f"SCREEN:\n{text()}\nRPC: {[frame.get('method') for frame in client_frames(root)]!r}"
                        f"\nRAW: {raw.decode('utf-8', 'replace')[-3000:]}")

            def pump(seconds: float = 0.12) -> None:
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    if select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
                        try:
                            chunk = os.read(master, 65536)
                        except OSError:
                            break
                        if not chunk:
                            break
                        raw.extend(chunk)
                        screen.feed(decoder.decode(chunk))

            def wait_for(found, what: str, seconds: float = 20.0) -> None:
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    pump()
                    if found():
                        return
                    if child_process is not None and child_process.poll() is not None:
                        break
                self.fail(f"never saw {what}\n{diagnostic()}")

            def send(data: bytes) -> None:
                os.write(master, data)
                pump(0.25)

            def sent(method: str) -> list[dict]:
                return [frame["params"] for frame in client_frames(root) if frame.get("method") == method]

            try:
                child_process = subprocess.Popen(
                    [sys.executable, "-B", "-c", "import os; from omh.tui.app import main; "
                     "raise SystemExit(main(os.environ, fetch_latest=lambda: '', contain_faults=False))"],
                    cwd=repo, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                )
                os.close(slave)
                slave = None
                # The HUD reads the scratch homes and draws the run's tree, its own row on top.
                wait_for(lambda: "DAG · Feature" in text(), "the run's tree")
                self.assertNotIn("paused", text().split("DAG · Feature", 1)[1].splitlines()[0], diagnostic())

                send(DOWN)  # the tree takes the keys, on a running node's row
                for _ in range(12):
                    if "x pause run" in text():
                        break
                    send(UP)
                self.assertIn("x pause run", text(), diagnostic())

                send(b"x")
                self.assertIn("x again pauses run Feature", text(), diagnostic())
                self.assertIsNone(record_of(home).get("paused_at"), "one x asks; it pauses nothing")
                self.assertEqual(sent("subagent.interrupt"), [], diagnostic())

                send(b"x")
                wait_for(lambda: "Paused dag run Feature" in text(), "the pause notice")
                self.assertIsNotNone(record_of(home).get("paused_at"), diagnostic())
                self.assertEqual(sorted(params["subagent_id"] for params in sent("subagent.interrupt")),
                                 ["sa-b", "sa-c"], diagnostic())
                self.assertEqual(sent("session.interrupt"), [{"session_id": "live-pty"}], diagnostic())
                self.assertIn("Hermes took the interrupt for 2 children", " ".join(text().split()), diagnostic())
                self.assertEqual(attempts(home, "b")[-1]["stop_asked"]["children"], ["sa-b"])
                self.assertEqual(sent("prompt.submit"), [], "a pause sends no prompt")

                # Hermes reports both children interrupted; the next HUD read draws the run as paused.
                moment = time.time()
                stop(home, "child-b", "interrupted", now=moment)
                stop(home, "child-c", "interrupted", now=moment)
                wait_for(lambda: "DAG · Feature" in text()
                         and "paused" in text().split("DAG · Feature")[-1].splitlines()[0], "the paused run row")
                self.assertEqual(at(time.time(), action="ready", run=RUN)["calls"], [], "a paused run hands nothing out")
                self.assertEqual(sent("prompt.submit"), [], "nothing resumed the run by itself")

                if "r resume run" not in text():  # the keys may have gone back to the composer meanwhile
                    send(DOWN)
                self.assertIn("r resume run", text(), diagnostic())
                send(b"r")
                wait_for(lambda: "Resumed dag run Feature" in text(), "the resume notice")
                self.assertIsNone(record_of(home).get("paused_at"), diagnostic())
                self.assertEqual([params["text"] for params in sent("prompt.submit")], ["continue"], diagnostic())
                self.assertEqual([item["outcome"] for item in attempts(home, "b")], ["interrupted"])
                self.assertEqual(len(attempts(home, "a")), 1, "the accepted node is not touched")
                self.assertEqual(record_of(home)["repairs"], {})
                ready = at(time.time() + 1, action="ready", run=RUN)
                self.assertEqual(sorted(key for call in ready["calls"] for key in call["nodes"]), ["b", "c"])
                self.assertIsNone(child_process.poll(), diagnostic())
            finally:
                if child_process is not None:
                    if child_process.poll() is None:
                        try:
                            os.killpg(child_process.pid, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                        try:
                            child_process.wait(timeout=4)
                        except subprocess.TimeoutExpired:
                            os.killpg(child_process.pid, signal.SIGKILL)
                            child_process.wait(timeout=4)
                    else:
                        child_process.wait(timeout=4)
                os.close(master)
                if slave is not None:
                    os.close(slave)


if __name__ == "__main__":
    unittest.main()

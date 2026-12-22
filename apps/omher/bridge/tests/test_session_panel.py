"""Read-only terminal session right-panel bridge ops (Rule 92):
`panel.session_terminal`, `panel.session_worktrees`, `panel.session_diff`, `runs.session_list`, `runs.session_get`.
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

LINK = "n32pofgdmq"
SID = "local-session-panel-1"
OTHER_SID = "local-session-panel-2"


def make_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE sessions (id TEXT PRIMARY KEY, parent_session_id TEXT, model TEXT, billing_provider TEXT,
                               started_at REAL, ended_at REAL, end_reason TEXT, title TEXT, source TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,
                               tool_calls TEXT, tool_name TEXT, tool_call_id TEXT, timestamp REAL);
        """
    )
    con.execute("INSERT INTO sessions VALUES (?, NULL, 'claude-x', 'anthropic', 100.0, NULL, NULL, 'Panel test', 'tui')", (SID,))
    con.execute("INSERT INTO sessions VALUES (?, NULL, 'claude-x', 'anthropic', 100.0, NULL, NULL, 'Other', 'tui')", (OTHER_SID,))
    call1 = json.dumps([{"id": "c1", "function": {"name": "terminal", "arguments": json.dumps({"command": "echo mine"})}}])
    call2 = json.dumps([{"id": "c2", "function": {"name": "terminal", "arguments": json.dumps({"command": "echo other"})}}])
    con.executemany(
        "INSERT INTO messages (session_id, role, content, tool_calls, tool_name, tool_call_id, timestamp) VALUES (?,?,?,?,?,?,?)",
        [
            (SID, "assistant", "", call1, None, None, 101.0),
            (SID, "tool", json.dumps({"output": "mine\n", "exit_code": 0, "cwd": "/tmp"}), None, "terminal", "c1", 102.0),
            (OTHER_SID, "assistant", "", call2, None, None, 103.0),
            (OTHER_SID, "tool", json.dumps({"output": "other\n", "exit_code": 0, "cwd": "/tmp"}), None, "terminal", "c2", 104.0),
        ],
    )
    con.commit()
    con.close()


class SessionPanelOps(unittest.IsolatedAsyncioTestCase):
    async def test_session_terminal_and_runs_are_scoped_to_link_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh = root / "omh"
            hermes = root / "hermes"
            profile = hermes / "profiles" / "omh-tui"
            make_db(profile / "state.db")
            (omh / "tui").mkdir(parents=True, exist_ok=True)
            key = f"OMHER_TERMINAL_LINK={LINK}"
            (omh / "tui" / "live-sessions.json").write_text(
                json.dumps({
                    "sessions": [{
                        "session_id": SID,
                        "hermes_home": str(profile),
                        "cwd": str(root),
                        "terminal_key": key,
                        "state": "live",
                        "owners": [{"pid": 1, "boot": "b", "terminal_key": key}],
                    }]
                }),
                encoding="utf-8",
            )
            br = ob.Bridge(token="x" * 32, hermes_home=hermes)
            for op in (
                "panel.session_terminal",
                "panel.session_worktrees",
                "panel.session_diff",
                "runs.session_list",
                "runs.session_get",
            ):
                self.assertIn(op, br.ops)
            br.node_sessions = ob.NodeSessions(homes={"omh": omh, "hermes": hermes})

            got = await br.op_panel_session_terminal({"link": LINK})
            self.assertEqual([r["command"] for r in got["runs"]], ["echo mine"])

            # bad link is refused; unknown link returns empty runs
            with self.assertRaises(ob.BridgeError) as cm:
                await br.op_panel_session_terminal({"link": "../bad"})
            self.assertEqual(cm.exception.code, "bad_request")
            empty = await br.op_panel_session_terminal({"link": "abcdefgh23"})
            self.assertEqual(empty, {"runs": []})

            listed = await br.op_runs_session_list({"link": LINK})
            self.assertEqual(listed, {"runs": []})
            with self.assertRaises(ob.BridgeError) as cm2:
                await br.op_runs_session_get({"link": LINK, "run": "dag:missing"})
            self.assertEqual(cm2.exception.code, "not_found")

    async def test_folder_worktrees_and_diff_reject_paths_outside_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            outside = Path(tmp) / "outside"
            repo.mkdir()
            outside.mkdir()
            env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "a.txt").write_text("one\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, env=env, check=True)
            (repo / "a.txt").write_text("two\n", encoding="utf-8")

            br = ob.Bridge(token="x" * 32, hermes_home=Path(tmp))
            wt = await br.op_panel_session_worktrees({"cwd": str(repo)})
            self.assertEqual(len(wt["worktrees"]), 1)
            wt_path = wt["worktrees"][0]["path"]
            diff = await br.op_panel_session_diff({"cwd": str(repo), "path": wt_path})
            self.assertEqual(diff["scope"], "uncommitted")
            self.assertIn("+two", diff["patch"])

            with self.assertRaises(ob.BridgeError) as cm:
                await br.op_panel_session_diff({"cwd": str(repo), "path": str(outside)})
            self.assertEqual(cm.exception.code, "not_found")


if __name__ == "__main__":
    unittest.main()

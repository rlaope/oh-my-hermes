"""`runs.node_session` for an oh-my-hermes terminal (`omh:<link id>`), read-only and with no bot.

The fixtures are small copies of what an OMH TUI keeps on a computer that runs it:
- `<omh home>/tui/live-sessions.json`: `sessions[]` of `{session_id, hermes_home, cwd, terminal_key, state, owners[]}`;
  a terminal's key is `OMHER_TERMINAL_LINK=<link id>`, the variable omher starts its `omh` terminals with.
- `<hermes root>/profiles/<name>/state.db`: Hermes' own tables `sessions` and `messages` (only the columns read here;
  `active` 0 marks a message a rewind or compaction took out of the conversation, `display_kind` `hidden` a quiet one).
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

LINK = "n32pofgdmq"
OTHER = "kjd7v2wqjq"
SID = "local-a7168bb9564c6466ba4b12539d4dd6bcf93597fd9c26826b0875097acc46c4e5"
SID2 = "local-eca97bdfd5a4d958f85e77bf833cf114401053bb120db2be25158294f3ea2ecd"
SECRET = "sk-" + "liveTokenABCDEFGH1234"
CALL = json.dumps([{"id": "c1", "function": {"name": "search_files", "arguments": json.dumps({"pattern": "retry"})}}])


def make_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE sessions (id TEXT PRIMARY KEY, parent_session_id TEXT, model TEXT, billing_provider TEXT,
                               started_at REAL, ended_at REAL, end_reason TEXT, title TEXT, source TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,
                               tool_calls TEXT, tool_name TEXT, tool_call_id TEXT, timestamp REAL,
                               active INTEGER DEFAULT 1, display_kind TEXT, reasoning TEXT);
        """
    )
    con.execute("INSERT INTO sessions VALUES (?, NULL, 'claude-x', 'anthropic', 100.0, NULL, NULL, 'Upload retry', 'local')", (SID,))
    con.execute("INSERT INTO sessions VALUES (?, NULL, 'claude-x', 'anthropic', 200.0, 300.0, 'tui_close', NULL, 'tui')", (SID2,))
    rows = [
        (SID, "user", "Which test covers the retry of a failed upload?", None, None, None, 101.0, 1, None),
        (SID, "assistant", "", CALL, None, None, 102.0, 1, None),
        (SID, "tool", "tests/test_upload.py:41: def test_retry", None, "search_files", "c1", 103.0, 1, None),
        (SID, "assistant", f"**Found it.** key {SECRET}", None, None, None, 104.0, 1, None),
        (SID, "user", "an old question a rewind took out", None, None, None, 99.0, 0, None),
        (SID, "assistant", "a quiet note", None, None, None, 105.0, 1, "hidden"),
        (SID2, "user", "the second session's question", None, None, None, 201.0, 1, None),
    ]
    con.executemany("INSERT INTO messages (session_id, role, content, tool_calls, tool_name, tool_call_id, timestamp, active,"
                    " display_kind) VALUES (?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


class OmhChat(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.omh = root / "omh"
        self.hermes = root / "hermes"
        self.profile = self.hermes / "profiles" / "omh-tui"
        make_db(self.profile / "state.db")
        ob.NodeSessions._OMH_PARSED.clear()
        self.write([self.entry(SID, LINK, "live")])
        self.ns = ob.NodeSessions(homes={"omh": self.omh, "hermes": self.hermes})

    def entry(self, sid, link, state, home=None, **extra):
        key = f"OMHER_TERMINAL_LINK={link}"
        owners = [{"pid": 1, "boot": "b", "terminal_key": key}] if state == "live" else []
        return {"session_id": sid, "hermes_home": str(home or self.profile), "cwd": "/root", "terminal_key": key,
                "updated_at": "2026-12-01T00:00:00Z", "state": state, "owners": owners, **extra}

    def write(self, entries):
        (self.omh / "tui").mkdir(parents=True, exist_ok=True)
        (self.omh / "tui" / "live-sessions.json").write_text(
            json.dumps({"schema_version": "omh_tui_live_sessions/v1", "sessions": entries}), encoding="utf-8")

    def read(self, link=LINK):
        return self.ns.read(None, None, None, None, f"omh:{link}")["session"]

    def code(self, link=LINK):
        with self.assertRaises(ob.BridgeError) as cm:
            self.read(link)
        return cm.exception.code

    def test_the_link_names_the_session_and_it_reads_as_a_chat(self):
        s = self.read()
        self.assertEqual(s["kind"], "omh")
        self.assertEqual(s["ref"], f"omh:{LINK}")
        self.assertEqual([i["type"] for i in s["items"]], ["user", "step", "assistant"])
        self.assertEqual(s["items"][0]["text"], "Which test covers the retry of a failed upload?")
        step = s["items"][1]
        self.assertEqual((step["tool"], step["ok"]), ("search_files", True))
        self.assertIn("test_retry", step["result"])
        self.assertEqual(s["title"], "Upload retry")
        self.assertEqual(s["state"], "running")

    def test_only_the_messages_hermes_still_counts_and_a_secret_is_masked(self):
        s = self.read()
        text = json.dumps(s)
        self.assertNotIn("a rewind took out", text)
        self.assertNotIn("a quiet note", text)
        self.assertNotIn(SECRET, text)
        self.assertIn("••••", s["items"][-1]["text"])

    def test_a_session_moved_by_new_or_resume_is_followed(self):
        self.write([self.entry(SID, LINK, "closed"), self.entry(SID2, LINK, "live")])
        self.assertEqual(self.read()["items"][0]["text"], "the second session's question")
        # a finished entry is what a terminal that quit shows, the newest one; a live one of the link wins over it
        self.write([self.entry(SID2, LINK, "live"), self.entry(SID, LINK, "closed")])
        self.assertEqual(self.read()["items"][0]["text"], "the second session's question")
        self.write([self.entry(SID2, LINK, "closed"), self.entry(SID, LINK, "dropped")])
        self.assertEqual(self.read()["items"][0]["text"], "Which test covers the retry of a failed upload?")
        self.assertEqual(self.read()["state"], "running")

    def test_a_closed_session_reads_as_done(self):
        self.write([self.entry(SID2, LINK, "closed")])
        self.assertEqual(self.read()["state"], "done")

    def test_another_terminals_session_is_never_read(self):
        self.write([self.entry(SID, OTHER, "live")])
        self.assertEqual(self.code(), "not_found")
        self.assertEqual(self.read(OTHER)["items"][0]["type"], "user")

    def test_no_entry_yet_is_not_found_and_a_bad_link_is_refused(self):
        self.write([])
        self.assertEqual(self.code(), "not_found")
        for bad in ("short", "UPPERCASE1", "abcdefgh!!", "a" * 11, "0123456789"):
            with self.assertRaises(ob.BridgeError) as cm:
                self.ns.read(None, None, None, None, f"omh:{bad}")
            self.assertIn(cm.exception.code, ("bad_request",), bad)
        with self.assertRaises(ob.BridgeError):
            self.ns.read(None, None, None, None, "omh:../../etc/pas")

    def test_a_profile_outside_hermes_root_is_not_read(self):
        outside = Path(self.tmp.name) / "elsewhere"
        make_db(outside / "state.db")
        self.write([self.entry(SID, LINK, "live", home=outside)])
        self.assertEqual(self.code(), "not_found")
        deep = self.profile / "nested"
        make_db(deep / "state.db")
        self.write([self.entry(SID, LINK, "live", home=deep)])
        self.assertEqual(self.code(), "not_found")
        self.write([self.entry(SID, LINK, "live", home=self.profile / ".." / ".." / ".." / "elsewhere")])
        self.assertEqual(self.code(), "not_found")

    def test_a_symlinked_profile_or_state_db_is_not_followed(self):
        outside = Path(self.tmp.name) / "elsewhere"
        make_db(outside / "state.db")
        link = self.hermes / "profiles" / "linked"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.write([self.entry(SID, LINK, "live", home=link)])
        self.assertEqual(self.code(), "not_found")
        sneaky = self.hermes / "profiles" / "sneaky"
        sneaky.mkdir()
        try:
            os.symlink(outside / "state.db", sneaky / "state.db")
        except OSError:
            self.skipTest("symlinks unavailable")
        self.write([self.entry(SID, LINK, "live", home=sneaky)])
        self.assertEqual(self.code(), "not_found")

    def test_hermes_root_itself_is_allowed(self):
        make_db(self.hermes / "state.db")
        self.write([self.entry(SID, LINK, "live", home=self.hermes)])
        self.assertEqual(self.read()["kind"], "omh")

    def test_a_bad_file_or_session_id_reads_as_none(self):
        (self.omh / "tui" / "live-sessions.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.code(), "not_found")
        self.write([self.entry("../../x", LINK, "live")])
        self.assertEqual(self.code(), "not_found")
        self.write([self.entry("local-" + "0" * 64, LINK, "live")])
        self.assertEqual(self.code(), "not_found")  # an entry whose session the state.db does not hold
        real = self.omh / "tui" / "real.json"
        real.write_text(json.dumps({"sessions": [self.entry(SID, LINK, "live")]}), encoding="utf-8")
        live = self.omh / "tui" / "live-sessions.json"
        live.unlink()
        try:
            os.symlink(real, live)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.code(), "not_found")

    def test_an_unchanged_session_is_not_parsed_again_and_a_new_message_is(self):
        calls = []
        original = ob.NodeSessions.hermes_read

        def counting(self, *a, **k):
            calls.append(1)
            return original(self, *a, **k)

        ob.NodeSessions.hermes_read = counting
        self.addCleanup(setattr, ob.NodeSessions, "hermes_read", original)
        first = self.read()
        second = self.read()
        self.assertEqual(len(calls), 1)
        self.assertEqual(first, second)
        second["items"].clear()  # a caller's change never reaches the cache
        self.assertEqual(len(self.read()["items"]), 3)
        # another session of the same state.db moving does not matter to this one
        con = sqlite3.connect(self.profile / "state.db")
        con.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', 'other', 1)", (SID2,))
        con.commit()
        self.read()
        self.assertEqual(len(calls), 1)
        con.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'assistant', 'one more', 106)", (SID,))
        con.commit()
        con.close()
        self.assertEqual(self.read()["items"][-1]["text"], "one more")
        self.assertEqual(len(calls), 2)

    def test_a_row_retired_hidden_or_rewritten_in_place_is_read_again(self):
        self.assertEqual(self.read()["items"][0]["text"], "Which test covers the retry of a failed upload?")
        con = sqlite3.connect(self.profile / "state.db")
        first = con.execute("SELECT MIN(id) FROM messages WHERE session_id = ?", (SID,)).fetchone()[0]
        con.execute("UPDATE messages SET content = 'Which test covers a retried upload, really?' WHERE id = ?", (first,))
        con.commit()
        self.assertEqual(self.read()["items"][0]["text"], "Which test covers a retried upload, really?")
        n = len(self.read()["items"])
        con.execute("UPDATE messages SET display_kind = 'hidden' WHERE id = ?", (first,))
        con.commit()
        self.assertEqual(len(self.read()["items"]), n - 1)
        con.execute("UPDATE messages SET display_kind = NULL, active = 0 WHERE id = ?", (first,))
        con.commit()
        con.close()
        self.assertNotIn("Which test covers a retried upload, really?", [i.get("text") for i in self.read()["items"]])

    def test_a_shared_session_another_terminal_left_last_is_not_shown_here(self):
        # terminal LINK held X with OTHER, moved on with /new to SID2 and closed; OTHER still holds X live and, having
        # touched it last, its key is X's top terminal_key. LINK's chat shows SID2, the session it had last.
        x = self.entry(SID, OTHER, "live")
        x["owners"] = [{"pid": 2, "boot": "b", "terminal_key": f"OMHER_TERMINAL_LINK={OTHER}"}]
        x["terminal_key"] = f"OMHER_TERMINAL_LINK={LINK}"
        self.write([x, self.entry(SID2, LINK, "closed")])
        self.assertEqual(self.ns.omh_entry(LINK)[1], SID2)
        self.assertEqual(self.ns.omh_entry(OTHER)[1], SID)

    def test_the_newest_items_are_kept_and_no_sub_agent_card_is_drawn(self):
        con = sqlite3.connect(self.profile / "state.db")
        con.executemany("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', ?, ?)",
                        [(SID, f"turn {n}", 200.0 + n) for n in range(ob.NS_ITEMS + 50)])
        con.execute("INSERT INTO sessions VALUES ('sub1', ?, 'm', 'p', 150.0, NULL, NULL, NULL, 'subagent')", (SID,))
        con.commit()
        con.close()
        s = self.read()
        self.assertEqual(len(s["items"]), ob.NS_ITEMS)
        self.assertEqual(s["items"][-1]["text"], f"turn {ob.NS_ITEMS + 49}")
        self.assertEqual(s["children"], [])
        self.assertFalse([i for i in s["items"] if i["type"] == "child"])

    def test_the_read_writes_nothing(self):
        before = (self.profile / "state.db").read_bytes()
        live = (self.omh / "tui" / "live-sessions.json").read_bytes()
        self.read()
        self.assertEqual((self.profile / "state.db").read_bytes(), before)
        self.assertEqual((self.omh / "tui" / "live-sessions.json").read_bytes(), live)
        self.assertEqual(sorted(p.name for p in self.profile.iterdir()), ["state.db"])

    def test_omh_read_emits_no_sqlite_deprecation_warning(self):
        import warnings
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            self.read()
        sqlite_warns = [w for w in caught if "named parameter" in str(w.message) or "qmark" in str(w.message)]
        self.assertEqual(sqlite_warns, [])


class OmhRefs(unittest.TestCase):
    def test_the_ref_is_a_cli_kind_that_needs_no_bot(self):
        self.assertIn("omh", ob.NS_CLI_KINDS)
        self.assertTrue(ob.NS_REF.match("omh:n32pofgdmq"))
        self.assertIn("omh", ob.cli_homes({"OMH_HOME": "/x/omh"}))
        self.assertEqual(ob.cli_homes({"OMH_HOME": "/x/omh"})["omh"], Path("/x/omh"))


if __name__ == "__main__":
    unittest.main()

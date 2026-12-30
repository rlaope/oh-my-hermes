"""`runs.node_session`: one node's session as a chat, read-only (Hermes child from the bot's own state.db; Claude
Code / Codex sessions from the CLI homes). Fixtures: two real kami subagent sessions, trimmed and redacted, and one
real fanout units file (fixtures/node_session)."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from symlink_support import CAN_SYMLINK, NO_SYMLINK  # noqa: E402

FIX = HERE / "fixtures" / "node_session"
AT = 1793634000.0  # 2026-11-02T15:40:00Z, the transcripts' default start
SECRET = "sk-" + "liveTokenABCDEFGH1234"


def make_profile(root: Path, plant_secret: bool = True) -> Path:
    prof = root / "profiles" / "kami"
    prof.mkdir(parents=True)
    data = json.loads((FIX / "subagents.json").read_text(encoding="utf-8"))
    con = sqlite3.connect(prof / "state.db")
    con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, parent_session_id TEXT, model TEXT,"
                " billing_provider TEXT, started_at REAL, ended_at REAL, end_reason TEXT, title TEXT)")
    con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,"
                " tool_calls TEXT, tool_name TEXT, tool_call_id TEXT, timestamp REAL, reasoning TEXT,"
                " reasoning_content TEXT)")
    for s in data["sessions"]:
        con.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)", tuple(s[k] for k in (
            "id", "source", "parent_session_id", "model", "billing_provider", "started_at", "ended_at", "end_reason",
            "title")))
    # the bot's own sessions those subagents ran under (rule 15: a ref is read only through such a lineage)
    for parent, source in (("local-3bd80316ea6eacd3e888009bce3974ddc49efef85f0d7acfeb64ce37cb07a241", "local"),
                           ("20261108_213859_c9a97486", "discord")):
        con.execute("INSERT INTO sessions (id, source, title) VALUES (?,?,?)", (parent, source, "main"))
    first_tool = True
    for m in data["messages"]:
        content = m["content"]
        if plant_secret and m["role"] == "tool" and first_tool:
            content = f"export OPENAI_API_KEY={SECRET}\n" + (content or "")
            first_tool = False
        con.execute("INSERT INTO messages (session_id, role, content, tool_calls, tool_name, tool_call_id, timestamp,"
                    " reasoning, reasoning_content) VALUES (?,?,?,?,?,?,?,?,?)",
                    (m["session_id"], m["role"], content, m["tool_calls"], m["tool_name"], m["tool_call_id"],
                     m["timestamp"], "PRIVATE-THINKING " + str(m.get("reasoning") or ""),
                     "PRIVATE-THINKING " + str(m.get("reasoning_content") or "")))
    con.commit()
    con.close()
    return prof


def bot_of(prof: Path) -> dict:
    return {"name": "kami", "path": prof, "display_name": "Kami"}


class HermesChild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.prof = make_profile(self.root)
        self.ns = ob.NodeSessions(homes={"claude": self.root / "claude", "codex": self.root / "codex"})

    def tearDown(self):
        self.tmp.cleanup()

    def test_found_by_dag_mark_and_read(self):
        sid = self.ns.hermes_find(self.prof, goal_mark="[dag:omher-channel-watch/collector]")
        self.assertEqual(sid, "20261115_210457_2b5242")
        s = self.ns.hermes_read(self.prof, sid, "Kami")
        self.assertEqual(s["kind"], "hermes")
        self.assertEqual(s["model"], "claude-opus-5-5")
        self.assertEqual(s["parent"], "Kami")
        # prompt = first user message, the dag marker taken out
        self.assertEqual(s["prompt"], "Slack/Discord collector script")
        self.assertEqual(s["items"][0]["type"], "user")
        # steps in order, each a tool with its input and matching result
        self.assertGreaterEqual(len(s["steps"]), 8)
        self.assertTrue(all(st["tool"] == "terminal" for st in s["steps"]))
        self.assertIn("command", s["steps"][0]["input"])
        self.assertIn("channel watch dag run", s["steps"][0]["result"])
        # the answer is the child's last words, the last item
        self.assertTrue(s["answer"].startswith("The collector is built"))
        self.assertEqual(s["items"][-1]["type"], "assistant")

    def test_long_sessions_keep_the_first_prompt_and_last_answer_with_their_tail(self):
        sid = "20261115_210457_2b5242"
        for n in (400, 4001):
            with self.subTest(steps=n):
                with closing(sqlite3.connect(self.prof / "state.db")) as con:
                    con.execute("DELETE FROM messages WHERE session_id = ?", (sid,))
                    rows = [("user", "start"), *(("assistant", f"step {i}") for i in range(n)),
                            ("assistant", "last answer"), ("user", "trailing steer")]
                    con.executemany("INSERT INTO messages(session_id, role, content) VALUES (?, ?, ?)",
                                    ((sid, role, text) for role, text in rows))
                    con.commit()
                result = self.ns.hermes_read(self.prof, sid)
                self.assertEqual(len(result["items"]), ob.NS_ITEMS)
                self.assertEqual(result["prompt"], "start")
                self.assertEqual(result["answer"], "last answer")
                self.assertEqual([item["text"] for item in result["items"][-2:]], ["last answer", "trailing steer"])

    def test_trailing_steps_cannot_hide_a_session_answer(self):
        items = [{"type": "user", "text": "start"}, {"type": "assistant", "text": "answer"}]
        items.extend({"type": "step", "tool": str(i)} for i in range(ob.NS_ITEMS + 1))
        result = ob._ns_finish("codex", items)
        self.assertEqual(result["answer"], "answer")
        self.assertEqual(result["items"][1]["text"], "answer")
        self.assertEqual(result["items"][-1]["tool"], str(ob.NS_ITEMS))

    def test_secret_masked_and_clipped(self):
        sid = self.ns.hermes_find(self.prof, goal_mark="[dag:omher-channel-watch/collector]")
        dump = json.dumps(self.ns.hermes_read(self.prof, sid), ensure_ascii=False)
        self.assertTrue(SECRET not in dump, "secret leaked")
        self.assertTrue("••••" in dump, "mask missing")
        s = self.ns.hermes_read(self.prof, sid)
        for st in s["steps"]:
            self.assertLessEqual(len(st["input"].encode()), ob.NS_CLIP + 40)
            self.assertLessEqual(len(st["result"].encode()), ob.NS_CLIP + 40)

    def test_thinking_absent(self):
        for sid in ("20261115_210457_2b5242", "20261114_171334_22863c"):
            dump = json.dumps(self.ns.hermes_read(self.prof, sid), ensure_ascii=False)
            self.assertTrue("PRIVATE-THINKING" not in dump, "thinking leaked")

    def test_codex_model_child_is_still_hermes(self):
        s = self.ns.hermes_read(self.prof, "20261114_171334_22863c")
        self.assertEqual(s["kind"], "hermes")
        self.assertEqual(s["provider"], "openai-codex")
        self.assertEqual([x["tool"] for x in s["steps"][:2]], ["read_file", "read_file"])
        self.assertIn("PR #2876", s["answer"])

    def test_children_listed(self):
        con = sqlite3.connect(self.prof / "state.db")
        con.execute("INSERT INTO sessions VALUES ('20261115_210600_aaaaaa','subagent','20261115_210457_2b5242',"
                    "'glm-5','og',1794744400,1794744500,'agent_close','Subagent: grandchild')")
        con.execute("INSERT INTO messages (session_id, role, content) VALUES ('20261115_210600_aaaaaa','user','Count lines')")
        con.execute("INSERT INTO messages (session_id, role, content) VALUES ('20261115_210600_aaaaaa','assistant','42 lines')")
        con.commit()
        con.close()
        s = self.ns.hermes_read(self.prof, "20261115_210457_2b5242")
        kid = s["children"][0]
        self.assertEqual(kid["ref"], "hermes:20261115_210600_aaaaaa")
        self.assertEqual((kid["goal"], kid["summary"], kid["state"]), ("Count lines", "42 lines", "done"))
        again = self.ns.read(bot_of(self.prof), None, None, None, kid["ref"])["session"]
        self.assertEqual(again["prompt"], "Count lines")

    def test_db_opened_read_only(self):
        before = (self.prof / "state.db").stat().st_mtime_ns
        self.ns.hermes_read(self.prof, "20261115_210457_2b5242")
        self.assertEqual((self.prof / "state.db").stat().st_mtime_ns, before)
        self.assertFalse((self.prof / "state.db-wal").exists())

    def test_bad_ref_refused(self):
        for ref in ("hermes:../../etc", "claude:../x/y", "nope:1", "claude-sub:a/b"):
            with self.assertRaises(ob.BridgeError):
                self.ns.read(bot_of(self.prof), None, None, None, ref)

    def test_every_string_field_masked(self):
        """F1: a token in the session title, a child's first message (its goal) or last words (its summary), a
        grandchild's goal, or the parent's name never leaves the bridge whole."""
        planted = "sk-" + "PLANTEDfake0123456789"
        sid = "20261115_210457_2b5242"
        con = sqlite3.connect(self.prof / "state.db")
        con.execute("UPDATE sessions SET title=? WHERE id=?", ("Subagent " + planted, sid))
        con.execute("INSERT INTO sessions VALUES ('grandchild','subagent',?,'claude-opus-5-5','claude-proxy',"
                    "1794744400,1794744500,'agent_close','child')", (sid,))
        con.execute("INSERT INTO messages (session_id, role, content) VALUES ('grandchild','user',?)", ("Check " + planted,))
        con.execute("INSERT INTO messages (session_id, role, content) VALUES ('grandchild','assistant',?)", ("Used " + planted,))
        con.execute("INSERT INTO sessions VALUES ('great','subagent','grandchild','glm-5','og',1794744410,NULL,NULL,'x')")
        con.execute("INSERT INTO messages (session_id, role, content) VALUES ('great','user',?)", ("Deeper " + planted,))
        con.commit()
        con.close()
        for got in (self.ns.hermes_read(self.prof, sid, "Kami " + planted),
                    self.ns.read(bot_of(self.prof), None, None, None, "hermes:grandchild")["session"]):
            dump = json.dumps(got, ensure_ascii=False)
            self.assertFalse(planted in dump, "planted token leaked")
            self.assertIn("••••", dump)
        s = self.ns.hermes_read(self.prof, sid)
        self.assertEqual(s["title"], "Subagent ••••")
        self.assertEqual((s["children"][0]["goal"], s["children"][0]["summary"]), ("Check ••••", "Used ••••"))

    def test_ref_reads_only_the_bots_own_subagents(self):
        """F2 (BOUNDARY rule 15): a `hermes:` ref reads only a subagent session whose parent chain reaches one of the
        bot's own sessions; a Discord chat, an orphaned child or a child of a missing parent is not found."""
        con = sqlite3.connect(self.prof / "state.db")
        con.execute("INSERT INTO sessions VALUES ('unrelated','discord',NULL,'claude','x',1,2,'done','Other chat')")
        con.execute("INSERT INTO messages (session_id, role, content) VALUES ('unrelated','user','UNRELATED_PRIVATE')")
        con.execute("INSERT INTO sessions VALUES ('orphan','subagent','gone-parent','m','p',1,2,'done','Orphan')")
        con.execute("INSERT INTO sessions VALUES ('main-1','tui',NULL,'m','p',1,NULL,NULL,'main')")
        con.execute("INSERT INTO sessions VALUES ('kid-1','subagent','main-1','m','p',2,3,'done','Kid')")
        con.execute("INSERT INTO messages (session_id, role, content) VALUES ('kid-1','user','Kid work')")
        con.execute("INSERT INTO sessions VALUES ('loop-a','subagent','loop-b','m','p',1,2,'done','a')")
        con.execute("INSERT INTO sessions VALUES ('loop-b','subagent','loop-a','m','p',1,2,'done','b')")
        con.commit()
        con.close()
        for ref in ("hermes:unrelated", "hermes:orphan", "hermes:main-1", "hermes:loop-a", "hermes:missing"):
            with self.assertRaises(ob.BridgeError) as cm:
                self.ns.read(bot_of(self.prof), None, None, None, ref)
            self.assertEqual(cm.exception.code, "not_found", ref)
        self.assertEqual(self.ns.read(bot_of(self.prof), None, None, None, "hermes:kid-1")["session"]["prompt"], "Kid work")


def write_claude(home: Path, folder: str, sid: str, prompt: str, tool_cmd: str, answer: str, ts="2026-11-02T15:40:00Z"):
    d = home / "projects" / ob.claude_slug(folder)
    d.mkdir(parents=True, exist_ok=True)
    lines = [
        {"type": "user", "timestamp": ts, "cwd": folder, "sessionId": sid, "message": {"role": "user", "content": prompt}},
        {"type": "assistant", "timestamp": ts, "cwd": folder, "message": {"model": "claude-opus-5-5", "role": "assistant",
         "content": [{"type": "thinking", "thinking": "PRIVATE-THINKING"},
                     {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": tool_cmd}}]}},
        {"type": "user", "timestamp": ts, "cwd": folder, "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "tu1", "content": f"ok token {SECRET}"}]}},
        {"type": "assistant", "timestamp": ts, "cwd": folder, "message": {"model": "claude-opus-5-5", "role": "assistant",
         "content": [{"type": "text", "text": answer}]}},
    ]
    p = d / f"{sid}.jsonl"
    p.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    return p


def write_codex(home: Path, folder: str, tid: str, prompt: str, cmd: str, answer: str, ts="2026-11-02T15:40:00Z"):
    d = home / "sessions" / "2026" / "11" / "02"
    d.mkdir(parents=True, exist_ok=True)
    lines = [
        {"timestamp": ts, "type": "session_meta", "payload": {"id": tid, "timestamp": ts, "cwd": folder}},
        {"timestamp": ts, "type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "# AGENTS.md instructions\nnoise"}]}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": prompt}]}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "reasoning", "summary": [{"text": "PRIVATE-THINKING"}]}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
         "arguments": json.dumps({"cmd": cmd}), "call_id": "c1"}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "function_call_output", "call_id": "c1",
         "output": "Process exited with code 0"}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": answer}]}},
        {"timestamp": ts, "type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": answer}},
    ]
    p = d / f"rollout-{ts[:19].replace(':', '-')}-{tid}.jsonl"
    p.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    return p


class CliSessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.claude, self.codex = self.root / "claude", self.root / "codex"
        self.ns = ob.NodeSessions(homes={"claude": self.claude, "codex": self.codex})
        self.wt = str(self.root / "wt" / "codex-coexist-t1")
        os.makedirs(self.wt)

    def tearDown(self):
        self.tmp.cleanup()

    def test_claude_read(self):
        p = write_claude(self.claude, self.wt, "s1", "Fix the fence", "pytest -q", "Fence fixed.")
        s = self.ns.claude_read(p, "claude:x/s1", "Kami")
        self.assertEqual((s["kind"], s["prompt"], s["answer"]), ("claude", "Fix the fence", "Fence fixed."))
        self.assertEqual(s["steps"][0]["tool"], "Bash")
        self.assertIn("pytest -q", s["steps"][0]["input"])
        dump = json.dumps(s)
        self.assertNotIn("PRIVATE-THINKING", dump)
        self.assertNotIn(SECRET, dump)

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_symlinked_transcript_refused(self):
        real = write_claude(self.root / "elsewhere", self.wt, "s2", "secret prompt", "ls", "x")
        d = self.claude / "projects" / ob.claude_slug(self.wt)
        d.mkdir(parents=True)
        link = d / "s2.jsonl"
        link.symlink_to(real)
        with self.assertRaises(ob.BridgeError) as cm:
            self.ns.claude_read(link, "claude:x/s2")
        self.assertEqual(cm.exception.code, "linked")
        self.assertIsNone(self.ns.claude_find(self.wt, AT, "secret prompt"))
        # a ref through the op is refused the same way
        with self.assertRaises(ob.BridgeError) as cm2:
            self.ns.read({"name": "kami", "path": self.root}, None, None, None, f"claude:{d.name}/s2")
        self.assertEqual(cm2.exception.code, "linked")

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_symlinked_projects_and_subdir_refused_with_linked_code(self):
        slug = ob.claude_slug(self.wt)
        real_claude = self.root / "real_claude"
        write_claude(real_claude, self.wt, "s-proj", "secret prompt", "ls", "hidden answer")

        # 1. Linked `projects` folder pointing to a real directory containing the transcript
        cfg_linked = self.root / "cfg_linked"
        cfg_linked.mkdir()
        (cfg_linked / "projects").symlink_to(real_claude / "projects", target_is_directory=True)
        ns_linked = ob.NodeSessions(homes={"claude": cfg_linked, "codex": self.codex})
        ref = f"claude:{slug}/s-proj"
        path = cfg_linked / "projects" / slug / "s-proj.jsonl"
        with self.assertRaises(ob.BridgeError) as cm:
            ns_linked.claude_read(path, ref)
        self.assertEqual(cm.exception.code, "linked")
        self.assertNotIn(str(self.root), cm.exception.message)
        self.assertNotIn("secret", cm.exception.message)
        with self.assertRaises(ob.BridgeError) as cm2:
            ns_linked.read(None, None, None, None, ref)
        self.assertEqual(cm2.exception.code, "linked")
        self.assertIsNone(ns_linked.claude_find(self.wt, AT, "secret prompt"))

        # 2. Dangling symlinked `projects` folder still reports `linked` without following
        cfg_dangling = self.root / "cfg_dangling"
        cfg_dangling.mkdir()
        (cfg_dangling / "projects").symlink_to(self.root / "does-not-exist", target_is_directory=True)
        ns_dangling = ob.NodeSessions(homes={"claude": cfg_dangling, "codex": self.codex})
        with self.assertRaises(ob.BridgeError) as cm3:
            ns_dangling.read(None, None, None, None, ref)
        self.assertEqual(cm3.exception.code, "linked")

        # 3. Linked project subfolder (`projects/<slug> -> elsewhere`) reports `linked`
        cfg_sub = self.root / "cfg_sub"
        (cfg_sub / "projects").mkdir(parents=True)
        (cfg_sub / "projects" / slug).symlink_to(real_claude / "projects" / slug, target_is_directory=True)
        ns_sub = ob.NodeSessions(homes={"claude": cfg_sub, "codex": self.codex})
        with self.assertRaises(ob.BridgeError) as cm4:
            ns_sub.read(None, None, None, None, ref)
        self.assertEqual(cm4.exception.code, "linked")
        self.assertIsNone(ns_sub.claude_find(self.wt, AT, "secret prompt"))

        # 4. Symlinked CLAUDE_CONFIG_DIR whose `projects/` child is a real directory still reads normally
        cfg_home_link = self.root / "cfg_home_link"
        cfg_home_link.symlink_to(real_claude, target_is_directory=True)
        ns_home_link = ob.NodeSessions(homes={"claude": cfg_home_link, "codex": self.codex})
        sess = ns_home_link.read(None, None, None, None, ref)["session"]
        self.assertEqual(sess["prompt"], "secret prompt")

        # 5. Real `projects` folder with missing transcript stays `not_found`
        missing_ref = f"claude:{slug}/missing-session"
        with self.assertRaises(ob.BridgeError) as cm5:
            ns_home_link.claude_read(cfg_home_link / "projects" / slug / "missing-session.jsonl", missing_ref)
        self.assertEqual(cm5.exception.code, "not_found")

        # 6. DAG fanout node with executor=claude returns why="linked" when `projects` is a symlink
        omh = self.root / "omh"
        run_dir = omh / "runtime" / "dag" / "20261102_235818_fcfb1bdd-96bc7f91f27a766c" / "claude-run"
        run_dir.mkdir(parents=True)
        b_dir = omh / "runtime" / "runs" / "fanout-1234567890ab-n1" / "executor_progress"
        b_dir.mkdir(parents=True)
        (run_dir / "fanout-1234567890ab-units.json").write_text(json.dumps({
            "units": [{"unit_id": "n1", "owner": "claude", "title": "Fix"}],
        }), encoding="utf-8")
        (b_dir / "binding.json").write_text(json.dumps({
            "executor": "claude",
            "created_at": "2026-11-02T15:39:03Z",
            "correlation_aliases": [{"kind": "worktree", "value": self.wt}],
        }), encoding="utf-8")

        class _FakeRuns:
            def get(self, _bot, _prof, _run_id):
                return {"run": {"nodes": [{"id": "n1", "executor": "claude", "started": AT}]}}

        prof = self.root / "profiles" / "kami"
        prof.mkdir(parents=True)
        (prof / "config.yaml").write_text(
            f"plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: {json.dumps(str(omh))}\n",
            encoding="utf-8",
        )
        fanout_res = ns_linked.read(
            {"name": "kami", "path": prof, "display_name": "Kami"},
            _FakeRuns(),
            "dag:20261102_235818_fcfb1bdd-96bc7f91f27a766c/claude-run",
            "n1",
            None,
        )
        self.assertEqual(fanout_res, {"session": None, "why": "linked", "executor": "claude"})

    def test_other_folders_session_not_picked(self):
        other = str(self.root / "wt" / "codex-coexist-t1-other")
        os.makedirs(other)
        write_claude(self.claude, other, "s3", "My work", "ls", "Other answer")
        self.assertIsNone(self.ns.claude_find(self.wt, AT, "My work"))
        mine = write_claude(self.claude, self.wt, "s4", "My work", "ls", "My answer")
        self.assertEqual(self.ns.claude_find(self.wt, AT, "My work"), mine)

    def test_claude_find_matches_prompt_and_start_never_newest(self):
        """F3: two transcripts in exactly one folder; the unrelated one is newer. The unit's own (its first user
        message is the unit's prompt, started near the unit's start) is found; without a matching prompt, none."""
        wanted = write_claude(self.claude, self.wt, "wanted", "Overall goal: correct prompt\nmore", "pwd", "right")
        other = write_claude(self.claude, self.wt, "other", "different prompt", "pwd", "wrong", ts="2026-11-02T15:41:40Z")
        os.utime(wanted, (AT, AT))
        os.utime(other, (AT + 100, AT + 100))
        self.assertEqual(self.ns.claude_find(self.wt, AT, "correct prompt\nmore"), wanted)
        self.assertEqual(self.ns.claude_find(self.wt, AT, "  correct   prompt more [dag:r/n]"), wanted)
        # no prompt to match, or a prompt nobody got: none (the UI says "not on this computer"), never the newest
        self.assertIsNone(self.ns.claude_find(self.wt, AT))
        self.assertIsNone(self.ns.claude_find(self.wt, AT, "a prompt nobody got"))
        # outside [since - 1 min, since + 15 min]: none
        self.assertIsNone(self.ns.claude_find(self.wt, AT - 16 * 60, "correct prompt"))  # 16 min after
        self.assertIsNone(self.ns.claude_find(self.wt, AT + 2 * 60, "correct prompt"))  # started 2 min before
        # two with the same prompt: the one whose start is closest to `since`
        near = write_claude(self.claude, self.wt, "near", "correct prompt", "pwd", "near", ts="2026-11-02T15:40:30Z")
        write_claude(self.claude, self.wt, "far", "correct prompt", "pwd", "far", ts="2026-11-02T15:45:00Z")
        self.assertEqual(self.ns.claude_find(self.wt, AT + 40, "correct prompt"), near)

    def test_codex_find_matches_prompt_and_start_never_newest(self):
        """F3, Codex: the same rule over rollouts of one folder (the harness preamble is not the first prompt)."""
        mine = write_codex(self.codex, self.wt, "t-mine", "Do t1 please", "ls", "done")
        later = write_codex(self.codex, self.wt, "t-later", "Other job", "ls", "no", ts="2026-11-02T15:42:00Z")
        self.assertEqual(self.ns.codex_find(self.wt, AT, prompt="Do t1 please"), mine)
        self.assertIsNone(self.ns.codex_find(self.wt, AT))
        self.assertIsNone(self.ns.codex_find(self.wt, AT, prompt="# AGENTS.md instructions"))
        self.assertIsNone(self.ns.codex_find(self.wt, AT + 20 * 60, prompt="Other job"))
        self.assertEqual(self.ns.codex_find(self.wt, AT + 120, prompt="Other job"), later)
        twin = write_codex(self.codex, self.wt, "t-twin", "Do t1 please", "ls", "again", ts="2026-11-02T15:44:00Z")
        self.assertEqual(self.ns.codex_find(self.wt, AT + 200, prompt="Do t1 please"), twin)

    def test_codex_read_and_find_by_worktree(self):
        write_codex(self.codex, str(self.root / "wt" / "other"), "t-other", "Other", "ls", "no")
        p = write_codex(self.codex, self.wt, "t-mine", "Codex skill discovery reads .agents/skills", "pytest tests/x.py",
                        "Discovery reads .agents/skills now.")
        self.assertEqual(self.ns.codex_find(self.wt, AT, prompt="Codex skill discovery reads .agents/skills"), p)
        s = self.ns.codex_read(p, "Kami")
        self.assertEqual(s["kind"], "codex")
        self.assertEqual(s["prompt"], "Codex skill discovery reads .agents/skills")
        self.assertEqual([x["tool"] for x in s["steps"]], ["exec_command"])
        self.assertIn("pytest tests/x.py", s["steps"][0]["input"])
        self.assertEqual(s["answer"], "Discovery reads .agents/skills now.")
        self.assertNotIn("PRIVATE-THINKING", json.dumps(s))
        self.assertNotIn("AGENTS.md", json.dumps(s["items"]))

    def test_fanout_node_resolves_to_codex_session(self):
        """A dag node owned by codex: units file -> binding worktree -> that folder's rollout."""
        omh = self.root / "omh"
        run_dir = omh / "runtime" / "dag" / "20261102_235818_fcfb1bdd-96bc7f91f27a766c" / "codex-coexist"
        run_dir.mkdir(parents=True)
        (run_dir / "fanout-a1692394be85-units.json").write_text((FIX / "fanout-a1692394be85-units.json").read_text())
        (run_dir / "fanout-a1692394be85-goal.txt").write_text("Codex coexistence fixes.\n## t1-hermes\nDo t1\n")
        b = omh / "runtime" / "runs" / "fanout-a1692394be85-t1-hermes" / "executor_progress"
        b.mkdir(parents=True)
        (b / "binding.json").write_text(json.dumps({"executor": "codex", "created_at": "2026-11-02T15:39:03Z",
                                                    "correlation_aliases": [{"kind": "worktree", "value": self.wt}]}))
        got = self.ns.fanout_binding(omh, run_dir, "t1-hermes")
        self.assertEqual((got["owner"], got["worktree"]), ("codex", self.wt))
        self.assertIsNone(self.ns.fanout_binding(omh, run_dir, "t9-none"))
        p = write_codex(self.codex, self.wt, "t-mine", "Overall goal: Codex coexistence fixes.\n## t1-hermes\nDo t1\n"
                        "Work unit: Codex skill discovery", "ls", "done t1")
        self.assertEqual(self.ns.codex_find(got["worktree"], got["since"], prompt=got["goal"]), p)


class Op(unittest.IsolatedAsyncioTestCase):
    async def test_op_registered_and_validates(self):
        with tempfile.TemporaryDirectory() as t:
            br = ob.Bridge(token="x" * 32, hermes_home=Path(t))
            self.assertIn("runs.node_session", br.ops)
            self.assertIn("runs.node_session", ob.PEER_FORWARD)
            with self.assertRaises(ob.BridgeError):
                await br.op_runs_node_session({"bot": "nobody", "run": "r", "node": "n"})

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    async def test_node_session_sub_reports_linked_separately_from_missing_file(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            wt = str(root / "wt")
            os.makedirs(wt)
            slug = ob.claude_slug(wt)
            real_claude = root / "real_claude"
            write_claude(real_claude, wt, "s1", "hello", "ls", "world")

            cfg_linked = root / "cfg_linked"
            cfg_linked.mkdir()
            (cfg_linked / "projects").symlink_to(real_claude / "projects", target_is_directory=True)

            cfg_dangling = root / "cfg_dangling"
            cfg_dangling.mkdir()
            (cfg_dangling / "projects").symlink_to(root / "gone", target_is_directory=True)

            cfg_sub = root / "cfg_sub"
            (cfg_sub / "projects").mkdir(parents=True)
            (cfg_sub / "projects" / slug).symlink_to(real_claude / "projects" / slug, target_is_directory=True)

            cfg_file = root / "cfg_file"
            (cfg_file / "projects" / slug).mkdir(parents=True)
            (cfg_file / "projects" / slug / "s1.jsonl").symlink_to(real_claude / "projects" / slug / "s1.jsonl")

            cfg_home_link = root / "cfg_home_link"
            cfg_home_link.symlink_to(real_claude, target_is_directory=True)

            br = ob.Bridge(token="x" * 32, hermes_home=root / "hermes")
            ws = object()
            br.clients.add(ws)
            ref = f"claude:{slug}/s1"
            try:
                for label, home in (
                    ("projects-link", cfg_linked),
                    ("projects-dangling", cfg_dangling),
                    ("subdir-link", cfg_sub),
                    ("file-link", cfg_file),
                ):
                    with self.subTest(case=label):
                        br.node_sessions = ob.NodeSessions(homes={"claude": home, "codex": root / "codex"})
                        sub_id = f"sub-{label}"
                        try:
                            res = await br.op_runs_node_session_sub({"sub_id": sub_id, "ref": ref}, ws)
                        finally:
                            await br.op_runs_node_session_sub({"sub_id": sub_id, "action": "unsubscribe"}, ws)
                        self.assertEqual(res, {"subscribed": True, "sub_id": sub_id, "session": None, "why": "linked"})

                # Missing file under real `projects/` keeps `{session: null}` with no `why`
                br.node_sessions = ob.NodeSessions(homes={"claude": real_claude, "codex": root / "codex"})
                try:
                    empty = await br.op_runs_node_session_sub(
                        {"sub_id": "sub-empty", "ref": f"claude:{slug}/no-such-file"}, ws
                    )
                finally:
                    await br.op_runs_node_session_sub({"sub_id": "sub-empty", "action": "unsubscribe"}, ws)
                self.assertEqual(empty, {"subscribed": True, "sub_id": "sub-empty", "session": None})
                self.assertNotIn("why", empty)

                # Symlinked CLAUDE_CONFIG_DIR itself with real `projects/` still loads the session
                br.node_sessions = ob.NodeSessions(homes={"claude": cfg_home_link, "codex": root / "codex"})
                try:
                    ok = await br.op_runs_node_session_sub({"sub_id": "sub-home-link", "ref": ref}, ws)
                finally:
                    await br.op_runs_node_session_sub({"sub_id": "sub-home-link", "action": "unsubscribe"}, ws)
                self.assertTrue(ok["subscribed"])
                self.assertEqual(ok["session"]["prompt"], "hello")
            finally:
                br.clients.discard(ws)


if __name__ == "__main__":
    unittest.main()

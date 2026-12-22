"""`runs.node_session` for an Antigravity CLI (`agy:<id>`) or OmO (`omo:<id>`) conversation, read-only and with no bot.

The fixtures are small copies of the shapes seen in real files on a computer that runs both tools:
- agy: `~/.gemini/antigravity-cli/conversations/<id>.db`, SQLite, table `steps(idx, step_type, status, step_payload)`;
  each payload is a protobuf blob (step type 14 the person's message, 15 the agent's turn, 132 a tool's run).
- OmO: `~/.omo/agent/sessions/<folder named for the cwd>/<start time>_<id>.jsonl`, one JSON object a line.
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

AGY_ID = "8929053e-d7ab-4de1-a002-9c4a22cae38b"
OMO_ID = "01a21a53-e763-72a3-8922-75bec6b01c6c"
SECRET = "sk-" + "liveTokenABCDEFGH1234"


# ---- a minimal protobuf writer, enough to build what agy wrote
def _v(n: int) -> bytes:
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _f(num: int, val) -> bytes:
    if isinstance(val, int):
        return _v(num << 3) + _v(val)
    raw = val.encode() if isinstance(val, str) else val
    return _v(num << 3 | 2) + _v(len(raw)) + raw


def _meta(sec: int, status: int = 2, extra: bytes = b"") -> bytes:
    return _f(5, _f(1, _f(1, sec) + _f(2, 500000000)) + _f(3, status) + extra)


def user_step(sec: int, text: str) -> bytes:
    return _f(1, 14) + _f(4, 3) + _meta(sec) + _f(19, _f(2, text) + _f(3, _f(1, text)))


def agent_step(sec: int, said: str = "", thinking: str = "", calls: tuple = ()) -> bytes:
    body = (_f(1, said) if said else b"") + (_f(3, thinking) if thinking else b"") + (_f(8, said) if said else b"")
    for cid, name, args in calls:
        body += _f(7, _f(1, cid) + _f(2, name) + _f(3, args))
    return _f(1, 15) + _f(4, 3) + _meta(sec) + _f(20, body)


def tool_step(sec: int, cid: str, name: str, args: str, out: str, status: int = 3) -> bytes:
    return (_f(1, 132) + _f(4, status) + _meta(sec, extra=_f(4, _f(1, cid) + _f(2, name) + _f(3, args)))
            + _f(140, _f(1, _f(1, "CommandLine") + _f(2, "ls")) + _f(2, _f(1, out))))


def make_agy(home: Path, steps: list[tuple[int, bytes]], sid: str = AGY_ID) -> Path:
    conv = home / "conversations"
    conv.mkdir(parents=True, exist_ok=True)
    path = conv / f"{sid}.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE steps (idx integer, step_type integer NOT NULL DEFAULT 0, status integer NOT NULL DEFAULT 0,"
                " has_subtrajectory numeric NOT NULL DEFAULT false, metadata blob, step_payload blob,"
                " step_format integer NOT NULL DEFAULT 0, PRIMARY KEY (idx))")
    for i, (typ, blob) in enumerate(steps):
        con.execute("INSERT INTO steps (idx, step_type, status, step_payload) VALUES (?,?,?,?)", (i, typ, 6 if b"boom" in blob else 3, blob))
    con.commit()
    con.close()
    return path


def make_omo(home: Path, lines: list[dict], sid: str = OMO_ID, folder: str = "--root-work-RELAS--") -> Path:
    d = home / "agent" / "sessions" / folder
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"2026-11-27T00-07-16-067Z_{sid}.jsonl"
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
    return path


def msg(role: str, content, ts: str = "2026-11-27T00:07:43.836Z", **extra) -> dict:
    return {"type": "message", "id": "x", "timestamp": ts, "message": {"role": role, "content": content, **extra}}


class Agy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "agy"
        self.ns = ob.NodeSessions(homes={"agy": self.home, "omo": self.root / "omo"})
        self.steps = [
            (14, user_step(1795100602, "서버 상태 점검해줘")),
            (101, _f(1, 101) + _f(4, 3) + _f(114, "checkpoint")),
            (15, agent_step(1795100606, thinking="I should look at the server.", calls=(("call_1", "run_command", '{"CommandLine":"uptime"}'),))),
            (132, tool_step(1795100607, "call_1", "run_command", '{"CommandLine":"uptime"}', "up 3 days")),
            (15, agent_step(1795100608, calls=(("call_2", "read_file", '{"Path":"/x"}'), ("call_3", "run_command", '{"CommandLine":"false"}')))),
            (132, tool_step(1795100609, "call_2", "read_file", '{"Path":"/x"}', f"export KEY={SECRET}")),
            (132, tool_step(1795100610, "call_3", "run_command", '{"CommandLine":"false"}', "boom", status=6)),
            (15, agent_step(1795100611, said="서버는 정상입니다.", thinking="private reasoning")),
        ]
        self.path = make_agy(self.home, self.steps)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, sid: str = AGY_ID) -> dict:
        return self.ns.read(None, None, None, None, f"agy:{sid}")["session"]

    def test_a_conversation_reads_as_user_assistant_and_steps_in_order(self):
        got = self.read()
        self.assertEqual(got["kind"], "agy")
        self.assertEqual(got["ref"], f"agy:{AGY_ID}")
        self.assertEqual([(i["type"], i.get("tool")) for i in got["items"]],
                         [("user", None), ("step", "run_command"), ("step", "read_file"), ("step", "run_command"), ("assistant", None)])
        self.assertEqual((got["prompt"], got["answer"]), ("서버 상태 점검해줘", "서버는 정상입니다."))
        self.assertEqual(got["started"], 1795100602.5)
        self.assertEqual(got["ended"], 1795100611.5)

    def test_a_tool_call_takes_its_result_and_a_failed_run_is_not_ok(self):
        steps = [i for i in self.read()["items"] if i["type"] == "step"]
        self.assertEqual(json.loads(steps[0]["input"]), {"CommandLine": "uptime"})
        self.assertEqual((steps[0]["result"], steps[0]["ok"]), ("up 3 days", True))
        self.assertEqual((steps[2]["result"], steps[2]["ok"]), ("boom", False))

    def test_reasoning_and_unknown_steps_are_never_shown_and_secrets_are_masked(self):
        text = json.dumps(self.read(), ensure_ascii=False)
        for hidden in ("private reasoning", "I should look at the server", "checkpoint", SECRET):
            self.assertNotIn(hidden, text)

    def test_the_ref_is_checked_and_a_missing_conversation_is_not_found(self):
        for ref in ("agy:../x", "agy:abc", "agy:" + AGY_ID + "/x", "agy:" + AGY_ID.upper()):
            with self.assertRaises(ob.BridgeError) as e:
                self.ns.read(None, None, None, None, ref)
            self.assertEqual(e.exception.code, "bad_request", ref)
        with self.assertRaises(ob.BridgeError) as e:
            self.read("11111111-2222-3333-4444-555555555555")
        self.assertEqual(e.exception.code, "not_found")

    def test_a_symlinked_or_foreign_file_is_refused(self):
        other = self.root / "other.db"
        other.write_bytes(self.path.read_bytes())
        sid = "22222222-2222-3333-4444-555555555555"
        try:
            os.symlink(other, self.home / "conversations" / f"{sid}.db")
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ob.BridgeError) as e:
            self.read(sid)
        self.assertEqual(e.exception.code, "not_found")
        with self.assertRaises(ob.BridgeError):
            self.ns.agy_read(other, "agy:x")

    def test_a_file_that_is_not_a_conversation_is_not_found_not_a_crash(self):
        sid = "33333333-2222-3333-4444-555555555555"
        (self.home / "conversations" / f"{sid}.db").write_bytes(b"not sqlite at all")
        with self.assertRaises(ob.BridgeError) as e:
            self.read(sid)
        self.assertEqual(e.exception.code, "not_found")

    def test_a_damaged_step_is_skipped_and_the_rest_still_reads(self):
        con = sqlite3.connect(self.path)
        con.execute("INSERT INTO steps (idx, step_type, status, step_payload) VALUES (99, 14, 3, ?)", (b"\xff\xff\xff",))
        con.commit()
        con.close()
        self.assertEqual(len(self.read()["items"]), 5)

    def test_an_unchanged_file_is_not_parsed_again_and_a_changed_one_is(self):
        calls = []
        real = ob.NodeSessions._agy_parse
        ob.NodeSessions._OWN_PARSED.clear()
        ob.NodeSessions._agy_parse = staticmethod(lambda p: calls.append(p) or real(p))
        try:
            first = self.read()
            self.assertEqual(self.read(), first)
            self.assertEqual(len(calls), 1)
            con = sqlite3.connect(self.path)
            con.execute("INSERT INTO steps (idx, step_type, status, step_payload) VALUES (50, 14, 3, ?)",
                        (user_step(1795100700, "더 있어?"),))
            con.commit()
            con.close()
            self.assertEqual(self.read()["answer"], "서버는 정상입니다.")
            self.assertEqual(self.read()["items"][-1]["text"], "더 있어?")
            self.assertEqual(len(calls), 2)
        finally:
            ob.NodeSessions._agy_parse = staticmethod(real)

    def test_a_long_conversation_keeps_its_newest_items(self):
        many = [(14, user_step(1795100000 + i, f"m{i}")) for i in range(ob.NS_ITEMS + 30)]
        sid = "44444444-2222-3333-4444-555555555555"
        make_agy(self.home, many, sid)
        items = self.read(sid)["items"]
        self.assertEqual((len(items), items[-1]["text"]), (ob.NS_ITEMS, f"m{ob.NS_ITEMS + 29}"))

    def test_the_home_is_the_antigravity_cli_folder(self):
        self.assertEqual(ob.cli_homes({})["agy"], Path.home() / ".gemini" / "antigravity-cli")


class Omo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "omo"
        self.ns = ob.NodeSessions(homes={"omo": self.home, "agy": self.root / "agy"})
        self.lines = [
            {"type": "session", "version": 3, "id": OMO_ID, "timestamp": "2026-11-27T00:07:16.067Z", "cwd": "/home/you/code/app"},
            {"type": "model_change", "id": "a", "parentId": None, "timestamp": "2026-11-27T00:07:16.586Z", "provider": "p", "modelId": "gpt-6.2-astra"},
            {"type": "custom_message", "customType": "omo-ultrawork:directive", "content": "harness note that is not the person's"},
            {"type": "custom", "customType": "pi-rules.scan", "data": {}},
            msg("user", [{"type": "text", "text": "마크다운 파일로 제공해줘"}]),
            msg("assistant", [{"type": "thinking", "thinking": "private reasoning"},
                              {"type": "text", "text": "먼저 확인하겠습니다."},
                              {"type": "toolCall", "id": "call_1|fc_1", "name": "bash", "arguments": {"command": "ls"}},
                              {"type": "toolCall", "id": "call_2|fc_2", "name": "read", "arguments": {"path": "/x"}}],
                model="gpt-6.2-astra"),
            msg("toolResult", [{"type": "text", "text": "a.md\nb.md"}], toolCallId="call_1|fc_1", toolName="bash"),
            msg("toolResult", [{"type": "text", "text": f"token {SECRET}"}], toolCallId="call_2|fc_2", toolName="read", isError=True),
            msg("assistant", [{"type": "text", "text": "끝났습니다."}]),
        ]
        self.path = make_omo(self.home, self.lines)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, sid: str = OMO_ID) -> dict:
        return self.ns.read(None, None, None, None, f"omo:{sid}")["session"]

    def test_a_session_reads_as_user_assistant_and_steps_in_order(self):
        got = self.read()
        self.assertEqual((got["kind"], got["ref"], got["model"], got["cwd"]), ("omo", f"omo:{OMO_ID}", "gpt-6.2-astra", "/home/you/code/app"))
        self.assertEqual([(i["type"], i.get("tool")) for i in got["items"]],
                         [("user", None), ("assistant", None), ("step", "bash"), ("step", "read"), ("assistant", None)])
        self.assertEqual((got["prompt"], got["answer"]), ("마크다운 파일로 제공해줘", "끝났습니다."))

    def test_a_tool_call_takes_its_result_by_id_and_an_error_is_not_ok(self):
        a, b = [i for i in self.read()["items"] if i["type"] == "step"]
        self.assertEqual((json.loads(a["input"]), a["result"], a["ok"]), ({"command": "ls"}, "a.md\nb.md", True))
        self.assertFalse(b["ok"])

    def test_reasoning_and_the_harnesss_own_lines_are_never_shown_and_secrets_are_masked(self):
        text = json.dumps(self.read(), ensure_ascii=False)
        for hidden in ("private reasoning", "harness note", SECRET):
            self.assertNotIn(hidden, text)

    def test_the_file_is_found_by_id_in_any_folder_and_the_ref_is_checked(self):
        other = "55555555-2222-3333-4444-555555555555"
        make_omo(self.home, self.lines, other, folder="--root--")
        self.assertEqual(self.read(other)["kind"], "omo")
        for ref in ("omo:../x", "omo:*", "omo:" + OMO_ID + "/x"):
            with self.assertRaises(ob.BridgeError) as e:
                self.ns.read(None, None, None, None, ref)
            self.assertEqual(e.exception.code, "bad_request", ref)
        with self.assertRaises(ob.BridgeError) as e:
            self.read("66666666-2222-3333-4444-555555555555")
        self.assertEqual(e.exception.code, "not_found")

    def test_a_symlinked_file_is_not_found(self):
        real = self.path.with_name("2026-11-27T00-07-16-067Z_77777777-2222-3333-4444-555555555555.real")
        real.write_bytes(self.path.read_bytes())
        sid = "77777777-2222-3333-4444-555555555555"
        try:
            os.symlink(real, self.path.with_name(f"2026-11-27T00-07-16-067Z_{sid}.jsonl"))
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ob.BridgeError) as e:
            self.read(sid)
        self.assertEqual(e.exception.code, "not_found")

    def test_a_torn_line_is_skipped_and_a_long_session_keeps_its_newest_items(self):
        sid = "88888888-2222-3333-4444-555555555555"
        lines = [msg("user", [{"type": "text", "text": f"m{i}"}]) for i in range(ob.NS_ITEMS + 10)]
        path = make_omo(self.home, lines, sid)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write('{"type":"message","message":{"role":"user","content":[{"type":"te')
        items = self.read(sid)["items"]
        self.assertEqual((len(items), items[-1]["text"]), (ob.NS_ITEMS, f"m{ob.NS_ITEMS + 9}"))

    def test_the_home_is_the_omo_folder(self):
        self.assertEqual(ob.cli_homes({})["omo"], Path.home() / ".omo")


class Op(unittest.IsolatedAsyncioTestCase):
    async def test_the_op_takes_an_agy_or_omo_ref_alone_but_still_needs_a_bot_for_hermes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_agy(root / "agy", [(14, user_step(1795100602, "hello"))])
            make_omo(root / "omo", [msg("user", [{"type": "text", "text": "hi omo"}])])
            br = ob.Bridge(token="x" * 32, hermes_home=root)
            br.node_sessions = ob.NodeSessions(homes={"agy": root / "agy", "omo": root / "omo"})
            self.assertEqual((await br.op_runs_node_session({"ref": f"agy:{AGY_ID}"}))["session"]["prompt"], "hello")
            self.assertEqual((await br.op_runs_node_session({"ref": f"omo:{OMO_ID}"}))["session"]["prompt"], "hi omo")
            with self.assertRaises(ob.BridgeError) as e:
                await br.op_runs_node_session({"bot": "nobody", "ref": f"agy:{AGY_ID}"})
            self.assertEqual(e.exception.code, "unknown_bot")


if __name__ == "__main__":
    unittest.main()

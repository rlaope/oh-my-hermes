"""Rule 103: only measured completions can give a restored step a duration."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase, MAIN_RUNTIME, MAIN_STORED  # noqa: E402
from test_threads import HermesStore, ThreadEnv, ok  # noqa: E402
from test_work_log import batch, call, result  # noqa: E402


class ToolDurationFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / ob.TOOL_DURATIONS

    def save(self, cid, ms, profile="profile-one"):
        key = ob._duration_key(ob._work_hash("admission-one")[:24], ob._work_hash(cid)[:24], "terminal")
        ob._update_durations(self.home, profile, "chat-one", key=key, ms=ms)

    def test_positive_bounded_milliseconds_only(self):
        for value in (None, True, "1", -1, 0, 10**1000, float("inf"), float("nan")):
            self.assertIsNone(ob._tool_ms(value))
        self.assertEqual(ob._tool_ms(0.0001), 1)
        self.assertEqual(ob._tool_ms(0.375), 375)
        self.assertEqual(ob._tool_ms(ob.TOOL_MS_MAX / 1000), ob.TOOL_MS_MAX)

    def test_only_hashes_and_ms_are_retained_once_and_removal_is_scoped(self):
        with mock.patch.object(ob, "TOOL_DURATIONS_MAX", 2):
            self.save("the-first-call", 123)
            self.save("the-first-call", 789)
            self.assertEqual(list(ob._read_durations(self.home).values()), [123])
            self.save("the-other-call", 41, "other")
            self.save("the-last-call", 42)
            doc = json.loads(self.path.read_bytes())
            self.assertEqual(set(doc), {"version", "ms"})
            self.assertEqual(list(doc["ms"].values()), [41, 42])
            for key in doc["ms"]:
                self.assertRegex(key, r"^(?:[0-9a-f]{24}\.){4}[0-9a-f]{24}$")
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            ob._update_durations(self.home, "profile-one")
            self.assertEqual(list(ob._read_durations(self.home).values()), [41])

    def test_invalid_records_and_unknown_files_cannot_supply_a_time(self):
        self.save("real", 125)
        key = next(iter(ob._read_durations(self.home)))
        for value in (0, -1, 2**31, 1.2, True, "10", None):
            self.path.write_text(json.dumps({"version": 1, "ms": {key: value, "extra": 15}}))
            self.assertEqual(ob._read_durations(self.home), {})
        for bad in ("{", "[]", '{"version":2,"ms":{}}', "a" * (ob.MEMORY_FILE_BYTES + 1)):
            self.path.write_text(bad)
            with self.assertLogs(level="WARNING"):
                self.save("new", 50)
                self.assertEqual(ob._chat_durations(self.home, "profile-one", "chat-one"), {})
            self.assertEqual(self.path.read_text(), bad)

    def test_link_is_neither_followed_nor_replaced(self):
        target = self.home / "unrelated"
        target.write_text("kept")
        try:
            self.path.symlink_to(target)
        except OSError:
            if os.name != "nt":
                raise
            return  # Windows without symlink privileges
        with self.assertLogs(level="WARNING"):
            self.save("call", 25)
            self.assertEqual(ob._chat_durations(self.home, "profile-one", "chat-one"), {})
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_text(), "kept")


def transcript(*ids, admission="adm"):
    # Identical commands run in parallel. Neither their text nor the order of results identifies them.
    return [
        {"role": "user", "message_id": admission, "text": "Check"},
        batch(*(call(cid, "terminal", {"command": "printf check"}) for cid in ids)),
        *(result(cid, content='{"exit_code":0}') for cid in reversed(ids)),
        {"role": "assistant", "text": "Ready", "row_id": 42},
    ]


class ToolDurationHistory(BridgeCase):
    async def test_thread_restart_matches_each_completion_and_archive_forgets_it(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", key="parallel"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="Check"))
            c = env.clients["kami"]
            route = {"sid": f"rt-{tid}", "admission_id": "adm"}
            c.push("message.start", **route)
            for cid in ("slow", "fast"):
                c.push("tool.start", {"tool_id": cid, "name": "terminal", "args": {"command": "printf check"}}, **route)
            for cid, seconds in (("fast", 0.052), ("slow", 2.455)):
                c.push("tool.complete", {"tool_id": cid, "name": "terminal", "duration_s": seconds}, **route)
            c.push("message.complete", {"text": "Ready"}, **route)
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertEqual([e["ms"] for e in s.events if e["event"] == "tool.end"], [52, 2455])
            store.rows[tid]["messages"] = transcript("slow", "fast")

        async with ThreadEnv(store) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            ok(await s.req("thread.list", bot="kami"))

            async def steps(thread):
                rows = ok(await s.req("thread.open", bot="kami", thread=thread))["messages"]
                found = rows[-1]["work_log"]["steps"]
                self.assertEqual(len(found), 2)
                return found

            self.assertEqual([step.get("ms") for step in await steps(tid)], [2455, 52])
            store.rows[tid]["messages"][1]["tool_calls"][0] = call("slow", "read_file", {"path": "example"})
            self.assertEqual([step.get("ms") for step in await steps(tid)], [None, 52])
            other = ok(await s.req("thread.create", bot="kami", key="other"))["thread"]
            store.rows[other]["messages"] = transcript("slow", "fast")
            self.assertTrue(all("ms" not in step for step in await steps(other)))
            store.rows[tid]["messages"] = transcript("slow", "fast", admission="another")
            self.assertTrue(all("ms" not in step for step in await steps(tid)))
            self.assertEqual(env.clients["kami"].find("prompt.submit"), [])
            ok(await s.req("thread.remove", bot="kami", thread=tid))
            self.assertEqual(ob._chat_durations(env.bridge.omher_home, "kami", tid), {})

    async def test_main_restart_keeps_completed_steps_during_and_after_the_turn(self):
        store = HermesStore()
        durations = {"ok": 0.125, "missing": None, "zero": 0, "bool": True, "negative": -1, "large": 2147484}
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            c.push("message.start", admission_id="adm")
            for cid, value in durations.items():
                tool = {"tool_id": cid, "name": "terminal"}
                c.push("tool.start", tool, admission_id="adm")
                timing = {} if value is None else {"duration_s": value}
                c.push("tool.complete", {**tool, **timing}, admission_id="adm")
            await s.until(lambda ev: sum(e["event"] == "tool.end" for e in ev) == len(durations))

        rows = transcript(*durations)
        snap = {"session_id": MAIN_RUNTIME, "stored_session_id": MAIN_STORED, "running": True,
                "pending": [{"status": "started", "admission_id": "adm", "text": "Check"}], "messages": rows[:-1]}
        async with ThreadEnv(store, profiles=("kami", "other"), answers={"session.resume": snap}) as env:
            s = await self.open(env)
            active = ok(await s.req("chat.open", bot="kami"))["active_work"]
            self.assertEqual(len(active["steps"]), len(durations))
            self.assertEqual(active["steps"][0].get("ms"), 125)
            self.assertTrue(all("ms" not in step for step in active["steps"][1:]))
            snap.update(running=False, pending=[], messages=rows)
            finished = ok(await s.req("chat.open", bot="kami"))["messages"][-1]["work_log"]
            self.assertEqual(finished, active)
            other = ok(await s.req("chat.open", bot="other"))["messages"][-1]["work_log"]
            self.assertEqual(len(other["steps"]), len(durations))
            self.assertTrue(all("ms" not in step for step in other["steps"]))

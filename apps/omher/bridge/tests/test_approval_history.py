"""A receipt records an observed choice. It never becomes a new request or a grant."""
from __future__ import annotations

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
from test_bridge import BridgeCase, Env, MAIN_RUNTIME, MAIN_STORED, GatewayRPCError  # noqa: E402
from test_threads import HermesStore, ThreadEnv, ok  # noqa: E402


def transcript(aid="turn-a"):
    return [
        {"role": "user", "row_id": 1, "message_id": aid, "text": "Check"},
        {"role": "assistant", "row_id": 2, "tool_calls": [
            {"id": "t", "function": {"name": "terminal", "arguments": {"command": "printf approved"}}}]},
        {"role": "tool", "row_id": 3, "tool_call_id": "t", "content": '{"exit_code":0,"output":"secret"}'},
        {"role": "assistant", "row_id": 4, "text": "Ready"},
    ]


def confirmed(params):
    return {"status": "resolved", "prompt_id": params["prompt_id"]}


class ApprovalHistory(BridgeCase):
    async def test_running_work_survives_reattach_without_replaying_the_previous_choice(self):
        rows = transcript()[:-1] + [
            {"role": "assistant", "tool_calls": [{"id": "pending", "function": {
                "name": "terminal", "arguments": {"command": "# Check again\nprintf another"}}}]},
        ]
        snap = {"session_id": MAIN_RUNTIME, "stored_session_id": MAIN_STORED, "running": True,
                "messages": rows, "pending": [{"status": "started", "admission_id": "turn-a", "text": "Check"}]}
        async with Env(answers={"session.resume": snap}) as env:
            receipt = ob._work_receipt("kami", MAIN_STORED, "turn-a", "old", "printf approved")
            ob._update_approvals(env.bridge.omher_home, "kami", receipt={**receipt, "choice": "once"})
            s = await self.open(env)
            result = ok(await s.req("chat.open", bot="kami"))
            self.assertEqual(result["active_label"], "Check again")
            log = result["active_work"]
            self.assertEqual([step["detail"] for step in log["steps"]], ["printf approved"])
            self.assertEqual(log["approvals"], [{"choice": "once", "command": "printf approved",
                                                "receipt_key": ob._work_hash("old")}])
            self.assertNotIn("another", json.dumps(result))
            self.assertFalse(any(e["event"] == "approval.request" for e in s.events))
            snap["prompts"] = [{"prompt_id": "waiting", "execution_generation": 4, "command": "printf another"}]
            asked = ok(await s.req("chat.open", bot="kami"))
            await s.until(lambda ev: any(e["event"] == "approval.request" for e in ev))
            self.assertNotIn("active_label", asked)
            self.assertEqual(asked["active_work"], log)
            self.assertEqual([e["request_id"] for e in s.events if e["event"] == "approval.request"], ["waiting"])
            client = env.clients["kami"]
            self.assertEqual(client.find("prompt.submit") + client.find("approval.respond"), [])

    async def test_thread_reopens_with_the_earlier_step_then_moves_it_under_the_answer(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", key="running"))["thread"]
            client = env.clients["kami"]
            rpc = client.rpc
            running = True

            async def read(method, **params):
                if method == "session.resume" and params["session_id"] == tid:
                    return {"session_id": f"rt-{tid}", "stored_session_id": tid, "running": running,
                            "pending": [{"status": "started", "admission_id": "turn-a", "text": "Check"}] if running else [],
                            "messages": transcript()[:-1] if running else transcript()}
                return await rpc(method, **params)

            with mock.patch.object(client, "rpc", read):
                first = ok(await s.req("thread.open", bot="kami", thread=tid))
                self.assertEqual([step["name"] for step in first["active_work"]["steps"]], ["terminal"])
                self.assertEqual([m["text"] for m in first["messages"]], ["Check"])
                running = False
                last = ok(await s.req("thread.open", bot="kami", thread=tid))
                self.assertNotIn("active_work", last)
                self.assertEqual(last["messages"][-1]["work_log"], first["active_work"])
            self.assertEqual(client.find("prompt.submit") + client.find("approval.respond"), [])

    async def test_restart_reopens_the_same_thread_with_inert_receipts_and_does_not_reissue_the_prompts(self):
        store = HermesStore()
        async with ThreadEnv(store, answers={"approval.respond": confirmed}) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", key="approval-test"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="Check"))
            c = env.clients["kami"]
            c.push("message.start", sid=f"rt-{tid}", admission_id="turn-a")
            for pid, command, choice in (("ask1", "<terminal> (plugin approval rule)", "once"),
                                         ("ask2", "printf approved", "session"),
                                         ("ask3", "other secret command", "deny")):
                c.push("approval.request", {"prompt_id": pid, "command": command, "choices": ["once", "session", "deny"]},
                       sid=f"rt-{tid}", admission_id="turn-a")
                await s.until(lambda ev: any(e.get("request_id") == pid for e in ev))
                ok(await s.req("approval.respond", bot="kami", session=tid, request_id=pid, choice=choice))
            c.push("message.complete", {"text": None, "persisted_turn": {"final_assistant_row_id": 4}},
                   sid=f"rt-{tid}", admission_id="turn-a")
            await s.until(lambda ev: any(e.get("answer_id") == "4" for e in ev))
            store.rows[tid]["messages"] = transcript()
            self.assertEqual(len(c.find("approval.respond")), 3)
            keys = [e["receipt_key"] for e in s.events if e["event"] == "approval.request"]
            self.assertEqual(keys, [ob._work_hash(pid) for pid in ("ask1", "ask2", "ask3")])
            path = env.bridge.omher_home / ob.APPROVAL_HISTORY
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            for raw in ("other secret", "printf", "approved", "ask1", "turn-a", "kami", tid):
                self.assertNotIn(raw, path.read_text())
            self.assertEqual(ob._chat_receipts(path.parent, "kami", MAIN_STORED), {})
            self.assertEqual(ob._chat_receipts(path.parent, "other", tid), {})
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            ok(await s.req("thread.list", bot="kami"))
            for _ in range(2):
                rows = ok(await s.req("thread.open", bot="kami", thread=tid))["messages"]
                self.assertEqual([m["text"] for m in rows], ["Check", "Ready"])
                work = rows[-1]["work_log"]
                self.assertEqual(len(work["steps"]), 1)
                self.assertEqual(work["approvals"], [
                    {"choice": "once", "command": "<terminal> (plugin approval rule)", "receipt_key": keys[0]},
                    {"choice": "session", "command": "printf approved", "receipt_key": keys[1]},
                    {"choice": "deny", "command": "", "receipt_key": keys[2]},
                ])
            store.rows[tid]["messages"] = transcript("new-admission")
            other = ok(await s.req("thread.open", bot="kami", thread=tid))["messages"][-1]
            self.assertEqual(other["work_log"]["approvals"], [])
            c = env.clients["kami"]
            self.assertEqual(c.find("approval.respond") + c.find("prompt.submit"), [])
            self.assertFalse(any(e["event"] == "approval.request" for e in s.events))
            ok(await s.req("thread.remove", bot="kami", thread=tid))
            self.assertEqual(ob._read_approvals(env.bridge.omher_home), [])

    async def test_resumed_pending_approval_is_not_history_until_the_gateway_confirms_it(self):
        snap = {"session_id": MAIN_RUNTIME, "stored_session_id": MAIN_STORED, "running": True,
                "messages": [], "pending": [{"status": "started", "admission_id": "turn-a", "text": "Check"}],
                "prompts": [{"prompt_id": "in-flight", "execution_generation": 4, "command": "printf approved"}]}
        async with Env(answers={"session.resume": snap, "approval.respond": confirmed}) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            await s.until(lambda ev: any(e["event"] == "approval.request" for e in ev))
            self.assertEqual(ob._read_approvals(env.bridge.omher_home), [])
            ok(await s.req("approval.respond", bot="kami", request_id="in-flight", choice="once"))
            snap.update(running=False, messages=transcript(), prompts=[], pending=[])
            result = ok(await s.req("chat.open", bot="kami"))
            self.assertEqual(result["messages"][-1]["work_log"]["approvals"], [
                {"choice": "once", "command": "printf approved", "receipt_key": ob._work_hash("in-flight")}])
            self.assertEqual(len(env.clients["kami"].find("approval.respond")), 1)

    async def test_unconfirmed_elsewhere_and_unobserved_answers_never_become_decisions(self):
        async with Env() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            for n, reply in enumerate((GatewayRPCError(), {}, {"status": "already_resolved", "prompt_id": "p2"},
                                       {"status": "resolved", "prompt_id": "wrong"}, confirmed)):
                pid = f"p{n}"
                c.answers["approval.respond"] = reply
                if n != 4:
                    c.push("approval.request", {"prompt_id": pid, "command": "printf approved"}, admission_id="turn-a")
                    await s.until(lambda ev: any(e.get("request_id") == pid for e in ev))
                response = await s.req("approval.respond", bot="kami", request_id=pid, choice="once")
                if n in (0, 2):
                    self.assertFalse(response["ok"])
                self.assertEqual(ob._read_approvals(env.bridge.omher_home), [])


class ReceiptFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / ob.APPROVAL_HISTORY

    def save(self, pid, bot="bot"):
        receipt = ob._work_receipt(bot, "chat", "admission", pid, "printf ok")
        ob._update_approvals(self.home, bot, receipt={**receipt, "choice": "once"})

    def test_duplicate_bounded_and_delete_one_profile(self):
        with mock.patch.object(ob, "APPROVAL_HISTORY_MAX", 2):
            self.save("1")
            self.save("1")
            self.assertEqual(len(ob._read_approvals(self.home)), 1)
            self.save("2", "other")
            self.save("3")
            self.assertEqual([r["prompt"] for r in ob._read_approvals(self.home)], [ob._work_hash("2"), ob._work_hash("3")])
            ob._update_approvals(self.home, "bot")
            self.assertEqual([r["prompt"] for r in ob._read_approvals(self.home)], [ob._work_hash("2")])

    def test_bad_or_newer_document_is_neither_rendered_nor_overwritten(self):
        for bad in ("{", "[" * 1500, json.dumps({"version": 2, "receipts": []}), "a" * (ob.MEMORY_FILE_BYTES + 1)):
            self.path.write_text(bad)
            with self.assertLogs(level="WARNING"):
                self.assertEqual(ob._chat_receipts(self.home, "bot", "chat"), {})
                self.save("1")
            self.assertEqual(self.path.read_text(), bad)

    def test_link_is_neither_followed_nor_replaced(self):
        target = self.home / "other"
        target.write_text("unrelated")
        try:
            self.path.symlink_to(target)
        except OSError:
            if os.name != "nt":
                raise
            return  # Windows without the create-symlink privilege
        with self.assertLogs(level="WARNING"):
            self.assertEqual(ob._chat_receipts(self.home, "bot", "chat"), {})
            self.save("1")
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_text(), "unrelated")

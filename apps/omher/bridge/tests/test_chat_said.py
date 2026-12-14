"""A message the person sent from another page or another device shows on this one (`chat.said`). Each device runs
its own bridge and they share only the profile's Hermes gateway, which sends a chat's pending list to every bridge
attached to it. A page that did not send drew the bot's answer and never the question: nothing of a turn carried the
person's words. The fakes push that pending list as Hermes does (queued, then its turn's start, then started). No
Hermes, no network beyond loopback."""
from __future__ import annotations

import asyncio
import sys
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase, Env, MAIN_RUNTIME, MAIN_STORED  # noqa: E402
from test_lost_turn import LedgerEnv  # noqa: E402
from test_threads import ThreadEnv, ok  # noqa: E402

PHONE = "5b0c7c1e-7d0a-4c63-9a55-0d3f3f2f9a01"  # an input id another device's bridge minted
LATER = "9f1d2a44-0b6e-4f0e-8a51-6f2f6c1f7b02"


def row(aid: str, text: str, input_id: str = PHONE, status: str = "queued", sequence: int = 1, **extra) -> dict:
    """One admission of Hermes' pending list, as `session.info` and a `session.resume` snapshot carry it."""
    return {"admission_id": aid, "input_id": input_id, "text": text, "status": status, "sequence": sequence,
            "steering": False, "controls": [], **extra}


def said(s) -> list[dict]:
    return [e for e in s.events if e["event"] == "chat.said"]


async def settle(s, n: int = 8) -> None:
    """Let the bridge handle what was pushed: a request it answers was read after every frame pushed before it."""
    for _ in range(n):
        await asyncio.sleep(0.01)
    await s.req("hello")


class AnotherDevice(BridgeCase):
    async def test_a_message_this_bridge_did_not_send_is_said_once_before_its_turn(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            c = env.clients["kami"]
            c.push("session.info", {"pending": [row("a1", "하나, 둘, 셋. 내 목소리 들려?")]})
            c.push("message.start", {})
            c.push("session.info", {"pending": [row("a1", "하나, 둘, 셋. 내 목소리 들려?", status="started")]})
            c.push("message.start", {})  # Hermes sends a turn's start again on a second socket
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            await settle(s)
            self.assertEqual(said(s), [{"event": "chat.said", "bot": "kami", "id": "q-a1", "input_id": PHONE,
                                        "text": "하나, 둘, 셋. 내 목소리 들려?"}])
            kinds = s.kinds()
            self.assertLess(kinds.index("chat.said"), kinds.index("turn.start"))

    async def test_every_page_of_this_bridge_gets_it(self):
        async with Env() as env:
            a, b = await self.open(env), await self.open(env)
            await a.req("chat.open", bot="kami")
            await b.req("chat.open", bot="kami")
            env.clients["kami"].push("session.info", {"pending": [row("a1", "from the phone")]})
            await settle(a)
            await settle(b)
            self.assertEqual([e["text"] for e in said(a)], ["from the phone"])
            self.assertEqual(said(a), said(b))

    async def test_a_message_first_seen_started_is_said_as_read(self):
        """The queued list can be dropped for a newer one: the first sight of a message may be `started`."""
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            c = env.clients["kami"]
            c.push("message.start", {})
            c.push("session.info", {"pending": [row("a1", "late list", status="started")]})
            await settle(s)
            self.assertEqual([(e["id"], e["text"], e.get("queued")) for e in said(s)], [("s-a1", "late list", None)])

    async def test_a_message_behind_a_running_turn_is_said_waiting(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            c = env.clients["kami"]
            c.push("session.info", {"pending": [row("a1", "first")]})
            c.push("message.start", {})
            c.push("session.info", {"pending": [row("a1", "first", status="started"),
                                                row("a2", "second", LATER, sequence=2)]})
            await settle(s)
            self.assertEqual([(e["id"], e["text"], e.get("queued")) for e in said(s)],
                             [("q-a1", "first", None), ("q-a2", "second", True)])

    async def test_only_the_words_the_person_typed_are_said(self):
        """The sending bridge appended its notes before the submit; they come off as a read's rows take them off."""
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            wire = f"맥미니에 SSH 키 추가해줘\n\n{ob.PEER_HINT}\n\n{ob.THREAD_HINT_SHORT}"
            env.clients["kami"].push("session.info", {"pending": [row("a1", wire)]})
            await settle(s)
            self.assertEqual([e["text"] for e in said(s)], ["맥미니에 SSH 키 추가해줘"])

    async def test_what_is_not_a_persons_send_is_never_said(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            rows = [
                row("m1", "[teammate] hi", "bot:" + "a" * 32),               # a teammate's delivery
                row("m2", "process done", '["completion", "proc_1"]'),        # a background completion
                row("m3", "cron says", "cron-job-7"),                         # no bridge-minted input id
                row("m4", "no input id at all", None),
                row("m5", "joins the running turn", LATER, steering=True),    # shown as that turn's steer
                row("m6", "lost in a restart", LATER, status="unknown", execution_generation=3),
                row("m7", "an automation", LATER, automation=True),
                row("m8", "hidden", LATER, display_kind="hidden"),
            ]
            env.clients["kami"].push("session.info", {"pending": [{**r, "sequence": n} for n, r in enumerate(rows)]})
            await settle(s)
            self.assertEqual(said(s), [])


class ThisBridge(BridgeCase):
    def submits(self, c, told) -> None:
        """`prompt.submit` as Hermes answers it: the pending list reaches the bridge, and is said to ``told`` (the
        page that did not send), before the receipt comes back."""
        plain = c.rpc

        async def rpc(method, *, _timeout=None, **params):
            if method != "prompt.submit":
                return await plain(method, _timeout=_timeout, **params)
            c.calls.append((method, params))
            c.push("session.info", {"pending": [row("adm1", params["text"], params["input_id"])]})
            c.push("message.start", {})
            c.push("session.info", {"pending": [row("adm1", params["text"], params["input_id"], "started")]})
            await told.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            return {"status": "queued", "admission_id": "adm1", "execution_generation": 4}
        c.rpc = rpc

    async def test_the_page_that_sent_is_not_told_and_the_other_page_is(self):
        async with Env() as env:
            a, b = await self.open(env), await self.open(env)
            await a.req("chat.open", bot="kami")
            await b.req("chat.open", bot="kami")
            self.submits(env.clients["kami"], b)
            r = await a.req("chat.send", bot="kami", text="hello from A")
            await settle(a)
            self.assertEqual(said(a), [])  # it drew its own bubble when the person typed it
            self.assertEqual(said(b), [{"event": "chat.said", "bot": "kami", "id": "q-adm1",
                                        "input_id": r["result"]["input_id"], "text": "hello from A"}])
            self.assertLess(b.kinds().index("chat.said"), b.kinds().index("turn.start"))
            self.assertEqual(env.bridge.sent_by, {})  # nothing kept of a send once it was said

    async def test_a_page_that_left_is_forgotten(self):
        async with Env() as env:
            a = await self.open(env)
            await a.req("chat.open", bot="kami")
            await a.req("chat.send", bot="kami", text="hi")  # the default fake says no pending list: it stays listed
            self.assertEqual(len(env.bridge.sent_by), 1)
            await a.ws.close()
            for _ in range(50):
                if not env.bridge.sent_by:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(env.bridge.sent_by, {})

    async def test_a_send_hermes_refused_is_not_remembered(self):
        async with Env(answers={"prompt.submit": RuntimeError("gateway busy")}) as env:
            a = await self.open(env)
            await a.req("chat.open", bot="kami")
            self.assertFalse((await a.req("chat.send", bot="kami", text="hi"))["ok"])
            self.assertEqual(env.bridge.sent_by, {})


class Reads(BridgeCase):
    def snapshot(self, pending: list[dict], messages: list[dict], running: bool) -> dict:
        return {"session_id": MAIN_RUNTIME, "stored_session_id": MAIN_STORED, "running": running, "messages": messages,
                "pending": pending, "info": {"model": "m", "provider": "p", "reasoning_effort": "high"}, "revision": 7,
                "execution_generation": 3, "prompts": []}

    async def test_a_turn_the_read_already_shows_saved_is_not_said_later(self):
        """Hermes names the running turn in every later pending list; its row is in the transcript the read gave."""
        saved = [{"role": "user", "text": "saved already", "timestamp": 100.0, "row_id": 41}]
        snap = self.snapshot([row("a1", "saved already", status="started")], saved, True)
        async with Env(answers={"session.resume": snap}) as env:
            s = await self.open(env)
            opened = (await s.req("chat.open", bot="kami"))["result"]
            self.assertEqual([(m["id"], m["text"]) for m in opened["messages"]], [("41", "saved already")])
            env.clients["kami"].push("session.info", {"pending": [row("a1", "saved already", status="started"),
                                                                  row("a2", "next one", LATER, sequence=2)]})
            await settle(s)
            self.assertEqual([(e["id"], e["text"], e.get("queued")) for e in said(s)], [("q-a2", "next one", True)])

    async def test_a_message_the_read_shows_unsaved_has_the_same_id_as_its_row(self):
        """Said to the pages already open, and to the reading page with the id its reply gives the row: one bubble."""
        snap = self.snapshot([row("a1", "not saved yet", status="started")], [], True)
        async with Env(answers={"session.resume": snap}) as env:
            s = await self.open(env)
            opened = (await s.req("chat.open", bot="kami"))["result"]
            self.assertEqual([(m["id"], m["text"]) for m in opened["messages"]], [("s-a1", "not saved yet")])
            self.assertEqual([(e["id"], e["text"]) for e in said(s)], [("s-a1", "not saved yet")])
            env.clients["kami"].push("session.info", {"pending": [row("a1", "not saved yet", status="started")]})
            await s.req("chat.open", bot="kami")
            await settle(s)
            self.assertEqual(len(said(s)), 1)

    async def test_a_new_chat_says_its_messages_again(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            conn = env.bridge.conns["kami"]
            env.clients["kami"].push("session.info", {"pending": [row("a1", "before the reset")]})
            await settle(s)
            self.assertEqual(list(conn.said), ["a1"])
            self.assertTrue((await s.req("chat.reset", bot="kami"))["ok"])
            self.assertEqual(conn.said, {})
            s.events.clear()
            c = env.clients["kami"]
            c.push("session.info", {"pending": [row("a1", "the new chat's first")]}, sid=conn.main_id)
            c.push("session.info", {"pending": [row("a1", "the new chat's first", status="started")]}, sid=conn.main_id)
            await settle(s)
            self.assertEqual([(e["id"], e["text"]) for e in said(s)], [("q-a1", "the new chat's first")])

    async def test_a_message_behind_a_lost_turn_is_said_waiting(self):
        """Hermes holds every later message behind a turn it lost in a restart, until that turn is discarded."""
        async with LedgerEnv() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            await s.req("chat.send", bot="kami", text="hello")
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            await env.restart_after_crash()
            s = await self.open(env)
            opened = (await s.req("chat.open", bot="kami"))["result"]
            self.assertEqual(opened["lost"], [{"id": "a1", "text": "hello"}])
            env.clients["kami"].push("session.info", {"pending": [
                row("a1", "hello", LATER, "unknown", 1, execution_generation=4), row("a2", "you there?", sequence=2)]})
            await settle(s)
            self.assertEqual([(e["id"], e["text"], e.get("queued")) for e in said(s)], [("q-a2", "you there?", True)])

    async def test_a_message_first_seen_queued_in_a_running_turn_waits(self):
        """The list that named the running turn was dropped for a newer one: only the waiting message is in it."""
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            c = env.clients["kami"]
            c.push("message.start", {})
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            c.push("session.info", {"pending": [row("a2", "behind the turn")]})
            await settle(s)
            self.assertEqual([(e["id"], e.get("queued")) for e in said(s)], [("q-a2", True)])

    async def test_the_place_the_person_pointed_at_is_said_with_it(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            wire = f"여기에 답해줘\n\n{ob.reply_block('slack:C1:171.5', '#ops')}"
            env.clients["kami"].push("session.info", {"pending": [row("a1", wire)]})
            await settle(s)
            self.assertEqual([(e["text"], e.get("reply_to")) for e in said(s)],
                             [("여기에 답해줘", {"target": "slack:C1:171.5", "label": "#ops"})])


class OtherChats(BridgeCase):
    async def test_a_threads_message_is_said_in_that_thread(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", key="t1"))["thread"]
            env.clients["kami"].push("session.info", {"pending": [row("a1", "in the thread")]}, sid=f"rt-{tid}")
            await settle(s)
            self.assertEqual(said(s), [{"event": "chat.said", "bot": "kami", "session": tid, "id": "q-a1",
                                        "input_id": PHONE, "text": "in the thread"}])

    async def test_a_thread_read_that_shows_a_turn_saved_does_not_say_it_later(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", key="t1"))["thread"]
            c = env.clients["kami"]
            plain = c.rpc

            async def rpc(method, *, _timeout=None, **params):
                snap = await plain(method, _timeout=_timeout, **params)
                if method == "session.resume" and str(params.get("session_id", "")).endswith(tid):
                    snap = {**snap, "running": True, "pending": [row("a1", "saved in the thread", status="started")],
                            "messages": [{"role": "user", "text": "saved in the thread", "timestamp": 100.0, "row_id": 51}]}
                return snap
            c.rpc = rpc
            opened = ok(await s.req("thread.open", bot="kami", thread=tid))
            self.assertEqual([(m["id"], m["text"]) for m in opened["messages"]], [("51", "saved in the thread")])
            c.push("session.info", {"pending": [row("a1", "saved in the thread", status="started"),
                                                row("a2", "next in the thread", LATER, sequence=2)]}, sid=f"rt-{tid}")
            await settle(s)
            self.assertEqual([(e["session"], e["id"], e["text"]) for e in said(s)], [(tid, "q-a2", "next in the thread")])

    async def test_an_oh_my_her_read_that_shows_a_turn_saved_does_not_say_it_later(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            conn = env.bridge.conns["kami"]
            env.bridge._keep_chat(conn, ob.FolderChat("her-1", "", "rt-her-1", "stored-her-1", kind="her"))
            c = env.clients["kami"]
            c.answers["session.resume"] = lambda p: {
                "session_id": "rt-her-1", "stored_session_id": "stored-her-1", "running": True, "info": {},
                "pending": [row("a1", "saved in her", status="started")],
                "messages": [{"role": "user", "text": "saved in her", "timestamp": 100.0, "row_id": 61}]}
            opened = ok(await s.req("her.open", bot="kami"))
            self.assertEqual([(m["id"], m["text"]) for m in opened["messages"]], [("61", "saved in her")])
            c.push("session.info", {"pending": [row("a1", "saved in her", status="started")]}, sid="rt-her-1")
            await settle(s)
            self.assertEqual(said(s), [])

    async def test_the_task_the_bridge_sent_for_the_bot_is_not_a_message(self):
        """A thread the bot opened: its task goes out before omher's record names its input id."""
        async with ThreadEnv() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", key="t1"))["thread"]
            env.bridge.conns["kami"].folders[tid].split = True
            task = ob.split_task_text("find the 502", "why is it down")
            env.clients["kami"].push("session.info", {"pending": [row("a1", task, str(uuid.uuid4())),
                                                                  row("a2", "and my own words", LATER, sequence=2)]},
                                     sid=f"rt-{tid}")
            await settle(s)
            self.assertEqual([e["text"] for e in said(s)], ["and my own words"])

    async def test_an_oh_my_her_message_is_said_without_its_note(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            conn = env.bridge.conns["kami"]
            env.bridge._keep_chat(conn, ob.FolderChat("her-1", "", "rt-her-1", "stored-her-1", kind="her"))
            env.clients["kami"].push("session.info", {"pending": [row("a1", f"{ob.HER_NOTE}\n\n안녕")]}, sid="rt-her-1")
            await settle(s)
            self.assertEqual([(e["session"], e["text"]) for e in said(s)], [("her-1", "안녕")])

    async def test_a_folder_chat_says_nothing(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            conn = env.bridge.conns["kami"]
            env.bridge._keep_chat(conn, ob.FolderChat("f1", "/tmp", "rt-folder-1", "stored-folder-1"))
            env.clients["kami"].push("session.info", {"pending": [row("a1", "in a folder")]}, sid="rt-folder-1")
            await settle(s)
            self.assertEqual(said(s), [])


if __name__ == "__main__":
    unittest.main()

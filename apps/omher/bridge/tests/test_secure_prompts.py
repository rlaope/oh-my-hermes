"""Hermes' secure prompts (OMHER-BOUNDARY rule 121): a card, one answer into the response frame, and no copy of it."""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase, Env, MAIN_RUNTIME, MAIN_STORED, Session  # noqa: E402
from test_folder_resume import ResumeEnv  # noqa: E402
from test_threads import ThreadEnv  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

CANARY = "c4nary-Pa55 w0rd-\ube44\ubc00"
LOGIN = {"origin": "https://login.example.test:8443", "site": "login.example.test:8443"}
PROMPTS = {
    "vault.save_login": LOGIN,
    "vault.code": {"site": "login.example.test", "hint": "the text message"},
    "vault.unlock_prompt": {"backend": "bitwarden", "display_name": "Bitwarden"},
    "secret": {"env_var": "DEMO_API_KEY", "prompt": "Paste your key", "metadata": {"skill_name": "demo", "help": "See the site"}},
    "sudo": {"command": "sudo true"},
}


def typed(kind: str, text: str = CANARY) -> dict:
    return {"identifier": "person@example.test", "password": text} if kind == "vault.save_login" else {"value": text}


def ask(rid: str, kind: str, sid: str = MAIN_RUNTIME, **params) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "method": kind, "params": {"session_id": sid, **PROMPTS[kind], **params}}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


SHIPPED_WAYS = ob.SECURE_WAYS


class SecureCase(BridgeCase):
    ways = frozenset({"tailscale", "local"})  # a phone over Tailscale may type, which is off in what ships (`AsShipped`)

    async def asyncSetUp(self):
        for name, value in (("SECURE_POLL", 0.01), ("SECURE_CONFIRM", 0.2), ("SECURE_WAYS", self.ways)):
            patch = mock.patch.object(ob, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    async def page(self, env, *, phone=False, ready=True, push=False, way="tailscale") -> Session:
        headers = [*([("X-Omher-Client", "phone")] if phone or push else []), *([("X-Omher-Push", "1")] if push else []),
                   *([("X-Omher-Way", w) for w in ([way] if isinstance(way, str) else way)] if phone or push else [])]
        ws = await connect(env.url(), proxy=None, additional_headers=headers or None)
        self.addAsyncCleanup(ws.close)
        s = Session(ws)
        self.addCleanup(s.task.cancel)
        if ready and not push:
            self.assertTrue((await s.req("secure.ready"))["ok"])
        return s

    def gateway(self, env, *, settle: str | None = "resolved", fail=False, socket=False) -> list[dict]:
        """The bot's fake gateway takes response frames and, as Hermes does, says how the request ended. ``socket``: it
        has only ``.websocket.send``, as Hermes' own ``GatewayClient`` does."""
        client, sent = env.clients["kami"], []

        async def send_response(frame):
            if fail:
                raise OSError(f"broken pipe while writing {frame}")
            sent.append(frame)
            if settle and "result" in frame:
                self.cancel(env, frame["id"], settle)

        async def send(text):
            await send_response(json.loads(text))

        client.websocket = SimpleNamespace(send=send)
        if socket:
            client.__dict__.pop("send_response", None)
            self.assertFalse(hasattr(client, "send_response"))
        else:
            client.send_response = send_response
        return sent

    @staticmethod
    def cancel(env, rid, reason, sid=MAIN_RUNTIME):
        env.clients["kami"].push("request.cancel", {"id": rid, "method": "x", "reason": reason}, sid)

    async def raised(self, env, s, rid, kind, **params) -> dict:
        env.clients["kami"].events.put_nowait(ask(rid, kind, **params))
        await s.until(lambda ev: any(e["event"] == "secure.request" and e["request_id"] == rid for e in ev))
        return next(e for e in s.events if e["event"] == "secure.request" and e["request_id"] == rid)

    async def declined(self, sent, rid):
        for _ in range(300):
            if any(f["id"] == rid for f in sent):
                break
            await asyncio.sleep(0.01)
        self.assertEqual([f["error"]["code"] for f in sent if f["id"] == rid], [-32601])

    async def waiting(self, s, rid) -> dict:
        await s.until(lambda ev: any(e["event"] == "secure.waiting" and e["request_id"] == rid for e in ev))
        return next(e for e in s.events if e["event"] == "secure.waiting" and e["request_id"] == rid)

    def only_waiting(self, event, rid, kind):
        """All a phone hears of a prompt it cannot answer."""
        self.assertEqual({k: v for k, v in event.items() if k != "left_s"},
                         {"event": "secure.waiting", "bot": "kami", "request_id": rid, "kind": kind})

    @staticmethod
    def expired(s, rid):
        return [e["reason"] for e in s.events if e["event"] == "prompt.expired" and e["request_id"] == rid]


class Answering(SecureCase):
    async def test_each_prompt_is_drawn_and_its_value_becomes_the_response(self):
        cards = {
            "vault.save_login": {"origin": LOGIN["origin"], "host": LOGIN["site"], "left_s": 180.0},
            "vault.code": {"host": "login.example.test", "words": "the text message", "left_s": 180.0},
            "vault.unlock_prompt": {"name": "Bitwarden", "left_s": 120.0, "computer_only": True},
            "secret": {"env_var": "DEMO_API_KEY", "skill": "demo", "words": "Paste your key\nSee the site",
                       "left_s": 120.0, "computer_only": True},
            "sudo": {"command": "sudo true", "left_s": 120.0, "computer_only": True},
        }
        self.assertEqual(set(cards), set(ob.SECURE_TIMEOUTS))
        async with Env() as env:
            env.bridge.clock = Clock()
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for kind, card in cards.items():
                with self.subTest(kind=kind):
                    rid = f"srq-{kind}"
                    drawn = await self.raised(env, s, rid, kind)
                    self.assertEqual(drawn, {"event": "secure.request", "bot": "kami", "request_id": rid, "kind": kind, **card})
                    r = await s.req("secure.respond", bot="kami", request_id=rid, kind=kind, **typed(kind))
                    self.assertEqual(r["result"], {"status": "taken"})
                    frame = sent[-1]
                    self.assertEqual((frame["id"], set(frame["result"])), (rid, {"value"}))
                    value = frame["result"]["value"]
                    if kind == "vault.save_login":
                        self.assertEqual(json.loads(value), {"identifier": "person@example.test", "password": CANARY})
                    else:
                        self.assertEqual(value, CANARY)
                    self.assertEqual(self.expired(s, rid), ["resolved"])
            self.assertEqual(len(sent), len(cards))

    async def test_a_decline_is_an_empty_value(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for kind in PROMPTS:
                with self.subTest(kind=kind):
                    await self.raised(env, s, f"srq-{kind}", kind)
                    r = await s.req("secure.respond", bot="kami", request_id=f"srq-{kind}", kind=kind, decline=True)
                    self.assertEqual(r["result"], {"status": "declined"})
                    self.assertEqual(sent[-1]["result"], {"value": ""})

    async def test_an_answer_is_taken_once(self):
        async with Env() as env:
            s, other = await self.page(env), await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env, settle=None)
            await self.raised(env, s, "srq-1", "vault.code")
            both = await asyncio.gather(
                s.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", value="111111"),
                other.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", value="222222"))
            self.assertEqual(sorted(r["ok"] for r in both), [False, True])
            self.assertEqual(next(r for r in both if not r["ok"])["error"]["code"], "busy")
            self.assertEqual(next(r for r in both if r["ok"])["result"], {"status": "unconfirmed"})
            again = await s.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", value="333333")
            self.assertEqual(again["error"]["code"], "not_open")
            self.assertEqual(len(sent), 1)

    async def test_only_the_bot_the_chat_and_the_kind_it_was_raised_for(self):
        async with Env(profiles=("kami", "sena")) as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            await s.req("chat.open", bot="sena")
            sent = self.gateway(env)
            await self.raised(env, s, "srq-1", "vault.code")
            good = {"bot": "kami", "request_id": "srq-1", "kind": "vault.code", "value": "123456"}
            for wrong in ({"bot": "sena"}, {"bot": "ghost"}, {"bot": None}, {"bot": ["kami"]}, {"session": "stored-folder-0"},
                          {"kind": "sudo"}, {"kind": None}, {"request_id": "srq-2"}, {"request_id": {}}):
                with self.subTest(wrong=wrong):
                    r = await s.req("secure.respond", **{**good, **wrong})
                    self.assertEqual(r["error"]["code"], "not_open")
            self.assertEqual(sent, [])
            self.assertTrue((await s.req("secure.respond", **good))["ok"])

    async def test_a_value_hermes_would_not_take_is_refused_and_the_card_stays_open(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            await self.raised(env, s, "srq-1", "vault.save_login")
            await self.raised(env, s, "srq-2", "secret")
            for bad in ({}, {"identifier": "a"}, {"identifier": "", "password": "x"}, {"identifier": "a", "password": " "},
                        {"identifier": "a", "password": "x\ny"}, {"identifier": "a", "password": "x" * 4097},
                        {"identifier": "a", "password": 5}, {"identifier": "a", "password": "\ud800"}, {"decline": "yes"}):
                with self.subTest(bad=bad):
                    r = await s.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.save_login", **bad)
                    self.assertEqual(r["error"]["code"], "bad_value")
            r = await s.req("secure.respond", bot="kami", request_id="srq-2", kind="secret", value="a\nEVIL=1")
            self.assertEqual(r["error"]["code"], "bad_value")
            self.assertEqual(sent, [])
            r = await s.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.save_login",
                            identifier=" me ", password=" spaced ")
            self.assertTrue(r["ok"])
            self.assertEqual(json.loads(sent[0]["result"]["value"]), {"identifier": "me", "password": " spaced "})

    async def test_a_folder_chats_prompt_is_drawn_and_answered_there(self):
        with tempfile.TemporaryDirectory() as folder:
            async with Env() as env:
                s = await self.page(env)
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                sent = self.gateway(env)
                drawn = await self.raised(env, s, "srq-1", "vault.code", sid="rt-folder-0")
                self.assertEqual(drawn["session"], fid)
                good = {"bot": "kami", "request_id": "srq-1", "kind": "vault.code", "value": "123456"}
                self.assertEqual((await s.req("secure.respond", **good))["error"]["code"], "not_open")
                self.assertTrue((await s.req("secure.respond", **good, session=fid))["ok"])
                self.assertEqual(sent[0]["result"], {"value": "123456"})


class Ending(SecureCase):
    async def test_hermes_withdraws_it(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for reason, said in (("timeout", "timeout"), ("interrupted", "cancelled"), ("resolved", "resolved")):
                await self.raised(env, s, f"srq-{reason}", "vault.code")
                self.cancel(env, f"srq-{reason}", reason)
                await s.until(lambda ev: self.expired(s, f"srq-{reason}"))
                self.assertEqual(self.expired(s, f"srq-{reason}"), [said])
                r = await s.req("secure.respond", bot="kami", request_id=f"srq-{reason}", kind="vault.code", value="1")
                self.assertEqual(r["error"]["code"], "not_open")
            self.assertEqual(sent, [])

    async def test_the_deadline_closes_the_card_and_refuses_a_late_answer(self):
        async with Env() as env:
            clock = env.bridge.clock = Clock()
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            with mock.patch.object(ob, "SECURE_POLL", 3600):
                await self.raised(env, s, "srq-1", "sudo")
                clock.now += 120
                r = await s.req("secure.respond", bot="kami", request_id="srq-1", kind="sudo", value="x")
                self.assertEqual(r["error"]["code"], "expired")
            await self.raised(env, s, "srq-2", "vault.save_login")
            clock.now += 179
            await asyncio.sleep(0.05)
            self.assertEqual(self.expired(s, "srq-2"), [])
            clock.now += 1
            await s.until(lambda ev: self.expired(s, "srq-2"))
            self.assertEqual(self.expired(s, "srq-2"), ["timeout"])
            self.assertEqual(sent, [])

    async def test_an_answer_on_its_way_at_the_deadline_is_left_to_hermes(self):
        async with Env() as env:
            clock = env.bridge.clock = Clock()
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env, settle=None)
            await self.raised(env, s, "srq-1", "vault.code")
            with mock.patch.object(ob, "SECURE_CONFIRM", 30):
                answer = asyncio.create_task(s.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", value="1"))
                while not sent:
                    await asyncio.sleep(0.01)
                clock.now += 180
                await asyncio.sleep(0.1)  # ten rounds of the guard
                self.assertEqual((self.expired(s, "srq-1"), answer.done()), ([], False))
                self.cancel(env, "srq-1", "resolved")
                self.assertEqual((await answer)["result"], {"status": "taken"})

    async def test_an_answer_that_crosses_the_end_is_said_to_be_late(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            self.gateway(env, settle="timeout")
            await self.raised(env, s, "srq-1", "vault.code")
            r = await s.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", value="1")
            self.assertEqual(r["error"]["code"], "expired")

    async def test_a_failed_write_is_not_repeated_and_the_card_can_be_typed_again(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            self.gateway(env, fail=True)
            await self.raised(env, s, "srq-1", "vault.code")
            r = await s.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", value=CANARY)
            self.assertEqual(r["error"], {"code": "not_sent", "message": "The answer did not reach Hermes."})
            sent = self.gateway(env)
            await asyncio.sleep(0.1)
            self.assertEqual(sent, [])
            self.assertTrue((await s.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", value="2"))["ok"])
            self.assertEqual([f["result"]["value"] for f in sent], ["2"])

    async def test_a_lost_gateway_closes_the_card(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            await self.raised(env, s, "srq-1", "vault.code")
            conn = env.bridge.conns["kami"]
            await env.bridge._drop(conn)
            await s.until(lambda ev: self.expired(s, "srq-1"))
            self.assertEqual((self.expired(s, "srq-1"), conn.secure), (["cancelled"], {}))


    async def test_a_prompt_in_the_main_chat_holds_persistent_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            async with Env() as env:
                s = await self.page(env)
                await s.req("chat.open", bot="kami")
                await s.req("folder.open", bot="kami", cwd=folder)
                self.gateway(env)
                mode = env.bridge.conns["kami"].persistent = mock.Mock()
                await self.raised(env, s, "srq-1", "vault.code", sid="rt-folder-0")
                mode.hold.assert_not_called()  # another chat's prompt does not wait on this one
                await self.raised(env, s, "srq-2", "vault.code")
                mode.hold.assert_called_once_with("A decision needs your attention")
                env.bridge.conns["kami"].persistent = None


class WhoCanAnswer(SecureCase):
    async def test_declined_at_once_when_no_page_can_draw_it(self):
        async with Env() as env:
            s = await self.page(env, ready=False)  # an older page, or one that is not a secure context
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for kind in PROMPTS:
                env.clients["kami"].events.put_nowait(ask(f"srq-{kind}", kind))
                await self.declined(sent, f"srq-{kind}")
            self.assertFalse([e for e in s.events if e["event"] == "secure.request"])
            r = await s.req("secure.respond", bot="kami", request_id="srq-sudo", kind="sudo", value="x")
            self.assertEqual(r["error"]["code"], "not_open")

    async def test_a_phone_page_that_never_said_it_is_ready_hears_that_a_bot_waits_and_no_more(self):
        async with Env() as env:
            phone = await self.page(env, phone=True, ready=False)
            await phone.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for kind in PROMPTS:  # only a phone is connected: the bot is told at once
                env.clients["kami"].events.put_nowait(ask(f"alone-{kind}", kind))
                await self.declined(sent, f"alone-{kind}")
            self.assertEqual((env.bridge.secure_pages, env.bridge.conns["kami"].secure), ({}, {}))
            sent.clear()
            s = await self.page(env)
            for kind in PROMPTS:
                with self.subTest(kind=kind):
                    await self.raised(env, s, f"srq-{kind}", kind)
                    self.only_waiting(await self.waiting(phone, f"srq-{kind}"), f"srq-{kind}", kind)
                    for answer in (typed(kind), {"decline": True}):
                        r = await phone.req("secure.respond", bot="kami", request_id=f"srq-{kind}", kind=kind, **answer)
                        self.assertEqual(r["error"]["code"], "forbidden")
            self.assertEqual(sent, [])
            self.assertFalse([e for e in phone.events if e["event"] == "secure.request"])

    async def test_a_ready_phone_gets_the_card_of_a_login_and_a_code_only(self):
        self.assertEqual(ob.SECURE_PHONE_KINDS, {"vault.save_login", "vault.code"})
        async with Env() as env:
            phone = await self.page(env, phone=True)
            await phone.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for kind in PROMPTS:
                if kind not in ob.SECURE_PHONE_KINDS:
                    env.clients["kami"].events.put_nowait(ask(f"alone-{kind}", kind))
                    await self.declined(sent, f"alone-{kind}")
            sent.clear()
            s = await self.page(env)
            for kind in PROMPTS:
                with self.subTest(kind=kind):
                    rid, card = f"srq-{kind}", await self.raised(env, s, f"srq-{kind}", kind)
                    if kind in ob.SECURE_PHONE_KINDS:
                        await phone.until(lambda ev: any(e.get("request_id") == rid for e in ev))  # noqa: B023
                        self.assertEqual([e for e in phone.events if e.get("request_id") == rid], [card])
                    else:
                        self.only_waiting(await self.waiting(phone, rid), rid, kind)
                    r = await phone.req("secure.respond", bot="kami", request_id=rid, kind=kind, **typed(kind))
                    self.assertEqual(r["ok"], kind in ob.SECURE_PHONE_KINDS)
                    if not r["ok"]:  # nor under the name of a kind it may answer
                        r = await phone.req("secure.respond", bot="kami", request_id=rid, kind="vault.code", value="1")
                        self.assertEqual(r["error"]["code"], "not_open")
            self.assertEqual({f["id"] for f in sent}, {"srq-vault.save_login", "srq-vault.code"})

    async def test_a_phone_on_a_way_that_others_can_read_takes_nothing(self):
        for way, code in (("cloudflare", "way_cloudflare"), ("unknown", "way_unknown"), ("", "way_unknown"), ("TAILSCALE", "way_unknown"),
                          ([], "way_unknown"), (["tailscale", "cloudflare"], "way_unknown"), (["local", "local"], "way_unknown")):
            with self.subTest(way=way):
                async with Env() as env:
                    phone = await self.page(env, phone=True, ready=False, way=way)
                    self.assertEqual((await phone.req("secure.ready"))["error"]["code"], code)
                    await phone.req("chat.open", bot="kami")
                    sent = self.gateway(env)
                    env.clients["kami"].events.put_nowait(ask("alone", "vault.code"))
                    await self.declined(sent, "alone")  # it is no page that can take one
                    s = await self.page(env)
                    for kind in sorted(ob.SECURE_PHONE_KINDS):
                        await self.raised(env, s, f"srq-{kind}", kind)
                        self.only_waiting(await self.waiting(phone, f"srq-{kind}"), f"srq-{kind}", kind)
                        for answer in (typed(kind), {"decline": True}):
                            r = await phone.req("secure.respond", bot="kami", request_id=f"srq-{kind}", kind=kind, **answer)
                            self.assertEqual(r["error"]["code"], code)
                    self.assertEqual([f["id"] for f in sent], ["alone"])

    async def test_a_page_that_never_said_it_is_ready_cannot_answer(self):
        async with Env() as env:
            s, old = await self.page(env), await self.page(env, ready=False)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            await self.raised(env, s, "srq-1", "vault.code")
            r = await old.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", value="1")
            self.assertEqual(r["error"]["code"], "forbidden")
            self.assertEqual(sent, [])

    async def test_an_open_card_waits_for_a_reload_and_no_longer(self):
        async with Env() as env:
            clock = env.bridge.clock = Clock()
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            await self.raised(env, s, "srq-1", "vault.code")
            await s.ws.close()
            await asyncio.sleep(0.05)
            clock.now += ob.SECURE_GRACE - 1
            await asyncio.sleep(0.05)
            self.assertEqual(sent, [])
            back = await self.page(env)
            await asyncio.sleep(0.05)
            clock.now += ob.SECURE_GRACE
            await asyncio.sleep(0.05)
            self.assertEqual(sent, [])
            await back.ws.close()
            await asyncio.sleep(0.05)
            clock.now += ob.SECURE_GRACE
            await self.declined(sent, "srq-1")
            self.assertEqual(env.bridge.conns["kami"].secure, {})

    async def test_a_new_prompt_during_a_reload_waits_for_the_page(self):
        async with Env() as env:
            clock = env.bridge.clock = Clock()
            s, phone = await self.page(env), await self.page(env, phone=True)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            await phone.ws.close()
            await s.ws.close()
            await asyncio.sleep(0.05)
            env.clients["kami"].events.put_nowait(ask("srq-1", "sudo"))
            await asyncio.sleep(0.05)
            self.assertEqual((sent, set(env.bridge.conns["kami"].secure)), ([], {"srq-1"}))
            clock.now += ob.SECURE_GRACE
            await self.declined(sent, "srq-1")
            env.clients["kami"].events.put_nowait(ask("srq-2", "sudo"))  # the page is gone, not reloading
            await self.declined(sent, "srq-2")
            phone = await self.page(env, phone=True)
            await phone.ws.close()
            await asyncio.sleep(0.05)
            env.clients["kami"].events.put_nowait(ask("srq-3", "sudo"))  # a phone that reloads could not answer it
            env.clients["kami"].events.put_nowait(ask("srq-4", "vault.code"))
            await self.declined(sent, "srq-3")
            self.assertEqual(set(env.bridge.conns["kami"].secure), {"srq-4"})  # a code it could
            await asyncio.sleep(0.05)
            clock.now += ob.SECURE_GRACE
            await self.declined(sent, "srq-4")

    async def test_a_chat_has_only_so_many_open_at_once(self):
        with tempfile.TemporaryDirectory() as folder:
            async with Env() as env:
                s = await self.page(env)
                await s.req("chat.open", bot="kami")
                await s.req("folder.open", bot="kami", cwd=folder)
                sent = self.gateway(env)
                for n in range(ob.SECURE_MAX):
                    await self.raised(env, s, f"srq-{n}", "vault.code")
                env.clients["kami"].events.put_nowait(ask("srq-over", "vault.code"))
                await self.declined(sent, "srq-over")
                self.assertEqual(len(env.bridge.conns["kami"].secure), ob.SECURE_MAX)
                await self.raised(env, s, "srq-folder", "vault.code", sid="rt-folder-0")  # another chat of the bot still can ask
                await s.req("secure.respond", bot="kami", request_id="srq-0", kind="vault.code", value="1")
                await self.raised(env, s, "srq-next", "vault.code")

    async def test_a_bot_has_a_ceiling_over_its_chats_that_never_stops_the_main_one(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ob, "SECURE_BOT_MAX", 3):
            async with Env() as env:
                s = await self.page(env)
                await s.req("chat.open", bot="kami")
                for name in ("a", "b"):
                    (Path(folder) / name).mkdir()
                    await s.req("folder.open", bot="kami", cwd=str(Path(folder) / name))
                sent = self.gateway(env)
                await self.raised(env, s, "srq-main", "vault.code")  # does not count
                for n, chat in enumerate((0, 0, 1)):
                    await self.raised(env, s, f"srq-{n}", "vault.code", sid=f"rt-folder-{chat}")
                for chat in (0, 1):
                    env.clients["kami"].events.put_nowait(ask(f"srq-over-{chat}", "vault.code", sid=f"rt-folder-{chat}"))
                    await self.declined(sent, f"srq-over-{chat}")
                await self.raised(env, s, "srq-main-2", "vault.code")

    async def test_a_prompt_of_no_chat_of_ours_is_declined(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for n, sid in enumerate(("rt-elsewhere", "", None)):
                env.clients["kami"].events.put_nowait(ask(f"srq-{n}", "vault.code", sid=sid))
                await self.declined(sent, f"srq-{n}")

    async def test_read_only_never_takes_one(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            env.bridge.read_only = True
            env.clients["kami"].events.put_nowait(ask("srq-1", "vault.code"))
            await self.declined(sent, "srq-1")

    async def test_another_computers_bot_is_refused_here(self):
        bridge = ob.Bridge(token="t")
        self.assertIn("secure.respond", ob.PEER_REFUSED)
        self.assertNotIn("secure.ready", ob.PEER_FORWARD)
        link = ob.PeerLink("mac", "Mac mini", "demo@host.example", "ws://127.0.0.1:1/?token=" + "0" * 32)
        with mock.patch.object(bridge, "emit", mock.AsyncMock()) as emit:
            await bridge._peer_event(link, {"event": "secure.request", "bot": "kami", "request_id": "srq-1", "kind": "sudo"})
            emit.assert_not_awaited()

    async def test_neither_op_reaches_another_computer(self):
        async with Env() as env:
            s = await self.page(env)
            link = ob.PeerLink("mac", "Mac mini", "demo@host.example", "ws://127.0.0.1:1/?token=" + "0" * 32)
            with mock.patch.dict(env.bridge.peers, {"mac": link}), mock.patch.object(link, "call", mock.AsyncMock()) as call:
                for op in ("secure.ready", "secure.respond"):
                    r = await s.req(op, bot="mac:kami", request_id="srq-1", kind="sudo", value=CANARY)
                    self.assertEqual(r["error"]["code"], "remote_bot")
                    self.assertNotIn(CANARY, json.dumps(r))
                call.assert_not_awaited()


class AsShipped(SecureCase):
    """No phone may type a login or a code yet. A browser on the computer itself still may."""
    ways = SHIPPED_WAYS

    async def test_a_tailscale_phone_hears_only_that_a_bot_waits(self):
        self.assertEqual(SHIPPED_WAYS, {"local"})
        async with Env() as env:
            s, phone = await self.page(env), await self.page(env, phone=True, ready=False)
            r = await phone.req("secure.ready")
            self.assertEqual(r["error"]["code"], "way_unknown")
            self.assertIn("coming soon", r["error"]["message"])
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for kind in sorted(ob.SECURE_PHONE_KINDS):
                rid = f"srq-{kind}"
                await self.raised(env, s, rid, kind)
                self.only_waiting(await self.waiting(phone, rid), rid, kind)
                for answer in (typed(kind), {"decline": True}):
                    r = await phone.req("secure.respond", bot="kami", request_id=rid, kind=kind, **answer)
                    self.assertEqual(r["error"]["code"], "way_unknown")
                self.assertEqual([f["id"] for f in sent if f["id"] == rid], [])
                r = await s.req("secure.respond", bot="kami", request_id=rid, kind=kind, **typed(kind))
                self.assertTrue(r["ok"])  # the computer's own card takes it as before
            self.assertEqual({f["id"] for f in sent}, {f"srq-{kind}" for kind in ob.SECURE_PHONE_KINDS})

    async def test_no_notice_goes_out_and_no_bot_waits_for_a_phone(self):
        for way in ("tailscale", "cloudflare", "unknown", []):
            with self.subTest(way=way):
                async with Env() as env:
                    push = await self.page(env, push=True, way=way)
                    phone = await self.page(env, phone=True, ready=False)
                    await push.req("chat.open", bot="kami")
                    sent = self.gateway(env)
                    env.clients["kami"].events.put_nowait(ask("alone", "vault.code"))
                    await self.declined(sent, "alone")
                    self.assertEqual(env.bridge.conns["kami"].secure, {})
                    s = await self.page(env)
                    await self.raised(env, s, "srq-1", "vault.code")
                    self.only_waiting(await self.waiting(phone, "srq-1"), "srq-1", "vault.code")
                    await push.req("chat.open", bot="kami")
                    self.assertEqual([e for e in push.events if e["event"].startswith("secure.")], [])

    async def test_a_browser_on_the_computer_may_type(self):
        async with Env() as env:
            local = await self.page(env, phone=True, way="local")
            await local.req("chat.open", bot="kami")
            sent = self.gateway(env)
            await self.raised(env, local, "srq-1", "vault.code")
            r = await local.req("secure.respond", bot="kami", request_id="srq-1", kind="vault.code", **typed("vault.code"))
            self.assertEqual((r["ok"], [f["id"] for f in sent]), (True, ["srq-1"]))


class ToldOnAPhone(SecureCase):
    """`secure.hold`: a login or a code waits for a phone only when a push service took the notice of it."""

    async def told(self, env, kind="vault.save_login", rid="srq-1"):
        """The push watcher alone is connected, and Hermes asks."""
        push = await self.page(env, push=True)
        await push.req("chat.open", bot="kami")
        sent = self.gateway(env)
        env.clients["kami"].events.put_nowait(ask(rid, kind))
        return push, sent, {"bot": "kami", "request_id": rid, "kind": kind}

    async def test_it_waits_for_hermes_own_time_and_no_longer(self):
        clock = Clock()
        async with Env() as env:
            env.bridge.clock = clock
            push, sent, to = await self.told(env)
            self.only_waiting(await self.waiting(push, "srq-1"), "srq-1", to["kind"])
            self.assertEqual((await push.req("secure.hold", **to, accepted=True))["result"], {"held": True})
            clock.now += 170
            await asyncio.sleep(0.05)
            self.assertEqual((sent, self.expired(push, "srq-1")), ([], []))
            phone = await self.page(env, phone=True)  # the person opened the notice
            r = await phone.req("secure.respond", **to, **typed(to["kind"]))
            self.assertEqual(r["result"]["status"], "taken")
            env.clients["kami"].events.put_nowait(ask("srq-2", "vault.code"))
            await phone.until(lambda ev: any(e.get("request_id") == "srq-2" for e in ev))
            await push.req("secure.hold", bot="kami", request_id="srq-2", kind="vault.code", accepted=True)
            clock.now += 180
            await phone.until(lambda ev: any(e["event"] == "prompt.expired" and e["request_id"] == "srq-2" for e in ev))
            self.assertEqual(self.expired(phone, "srq-2"), ["timeout"])

    async def test_nobody_told_is_declined_at_once(self):
        async with Env() as env:
            push, sent, to = await self.told(env)
            await self.waiting(push, "srq-1")
            self.assertEqual((await push.req("secure.hold", **to, accepted=False))["result"], {"held": False})
            await self.declined(sent, "srq-1")
            self.assertEqual(self.expired(push, "srq-1"), ["cancelled"])

    async def test_a_watcher_that_says_nothing_or_goes_holds_it_for_the_grace_only(self):
        for leaves in (False, True):
            with self.subTest(leaves=leaves):
                clock = Clock()
                async with Env() as env:
                    env.bridge.clock = clock
                    push, sent, to = await self.told(env)
                    await self.waiting(push, "srq-1")
                    if leaves:  # the web server stopped: no phone can open the page any more
                        await push.req("secure.hold", **to, accepted=True)
                        await push.ws.close()
                    await asyncio.sleep(0.05)
                    self.assertEqual(sent, [])
                    clock.now += ob.SECURE_GRACE
                    await self.declined(sent, "srq-1")

    async def test_the_computers_own_kinds_never_wait_for_a_phone(self):
        async with Env() as env:
            push = await self.page(env, push=True)
            await push.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for kind in sorted(set(PROMPTS) - ob.SECURE_PHONE_KINDS):
                env.clients["kami"].events.put_nowait(ask(f"srq-{kind}", kind))
                await self.declined(sent, f"srq-{kind}")
            s = await self.page(env)
            await self.raised(env, s, "srq-1", "sudo")
            r = await push.req("secure.hold", bot="kami", request_id="srq-1", kind="sudo", accepted=True)
            self.assertEqual(r["error"]["code"], "forbidden")

    async def test_it_ends_when_somebody_answers_or_declines_elsewhere(self):
        async with Env() as env:
            push, sent, to = await self.told(env)
            await self.waiting(push, "srq-1")
            await push.req("secure.hold", **to, accepted=True)
            self.cancel(env, "srq-1", "resolved")
            await push.until(lambda ev: any(e["event"] == "prompt.expired" for e in ev))
            self.assertEqual((self.expired(push, "srq-1"), sent), (["resolved"], []))
            self.assertEqual((await push.req("secure.hold", **to, accepted=True))["error"]["code"], "not_open")

    async def test_no_notice_accepted_leaves_an_open_page_its_card(self):
        async with Env() as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            push = await self.page(env, push=True)
            sent = self.gateway(env)
            await self.raised(env, s, "srq-1", "vault.code")
            await push.req("secure.hold", bot="kami", request_id="srq-1", kind="vault.code", accepted=False)
            await asyncio.sleep(0.05)
            self.assertEqual((sent, self.expired(s, "srq-1")), ([], []))

    async def test_only_the_watcher_may_hold_and_it_may_do_nothing_else_here(self):
        async with Env() as env:
            push, sent, to = await self.told(env)
            await self.waiting(push, "srq-1")
            for name, page in (("computer", await self.page(env)), ("phone", await self.page(env, phone=True))):
                with self.subTest(page=name):
                    r = await page.req("secure.hold", **to, accepted=True)
                    self.assertEqual(r["error"]["code"], "forbidden")
            self.assertFalse(env.bridge.conns["kami"].secure["srq-1"].held)
            for op, more in (("secure.ready", {}), ("secure.respond", {**to, **typed(to["kind"])})):
                with self.subTest(op=op):
                    self.assertEqual((await push.req(op, **more))["error"]["code"], "forbidden")
            for wrong in ({"bot": "kami:x"}, {"kind": "vault.code"}, {"session": "other"}, {"request_id": "srq-9"}, {"accepted": "yes"}):
                with self.subTest(wrong=wrong):
                    self.assertFalse((await push.req("secure.hold", **{**to, "accepted": True, **wrong}))["ok"])
            self.assertEqual(sent, [])
            self.assertFalse(env.bridge.conns["kami"].secure["srq-1"].held)

    async def test_a_marker_without_the_phone_mark_or_twice_is_no_watcher(self):
        async with Env() as env:
            for headers in ([("X-Omher-Push", "1")], [("X-Omher-Client", "phone"), ("X-Omher-Push", "2")],
                            [("X-Omher-Client", "phone"), ("X-Omher-Push", "1"), ("X-Omher-Push", "1")]):
                ws = await connect(env.url(), proxy=None, additional_headers=headers)
                self.addAsyncCleanup(ws.close)
                s = Session(ws)
                self.addCleanup(s.task.cancel)
                r = await s.req("secure.hold", bot="kami", request_id="srq-1", kind="vault.code", accepted=True)
                self.assertEqual(r["error"]["code"], "forbidden", headers)


class Replay(SecureCase):
    def snap(self, *asks):
        return {"session_id": MAIN_RUNTIME, "stored_session_id": MAIN_STORED, "running": True, "execution_generation": 5,
                "messages": [], "prompts": [], "open_requests": [{k: a[k] for k in ("id", "method", "params")} for a in asks]}

    async def test_every_prompt_comes_back_after_a_reload_with_the_time_that_is_left(self):
        asks = [ask(f"srq-{kind}", kind) for kind in PROMPTS]
        async with Env() as env:
            clock = env.bridge.clock = Clock()
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            sent = self.gateway(env)
            for kind in PROMPTS:
                await self.raised(env, s, f"srq-{kind}", kind)
            clock.now += 50
            await s.ws.close()
            env.clients["kami"].answers["session.resume"] = self.snap(*asks)
            back = await self.page(env)
            await back.req("chat.open", bot="kami")
            await back.until(lambda ev: sum(e["event"] == "secure.request" for e in ev) == len(PROMPTS))
            left = {e["kind"]: e["left_s"] for e in back.events if e["event"] == "secure.request"}
            self.assertEqual(left, {k: t - 50 for k, t in ob.SECURE_TIMEOUTS.items()})
            r = await back.req("secure.respond", bot="kami", request_id="srq-secret", kind="secret", value="v")
            self.assertEqual((r["result"], len(sent)), ({"status": "taken"}, 1))

    async def test_a_prompt_older_than_this_bridge_says_no_time(self):
        async with Env(answers={"session.resume": self.snap(ask("srq-1", "vault.save_login"))}) as env:
            s = await self.page(env)
            await s.req("chat.open", bot="kami")
            await s.until(lambda ev: any(e["event"] == "secure.request" for e in ev))
            self.assertNotIn("left_s", next(e for e in s.events if e["event"] == "secure.request"))

    async def test_a_prompt_that_ended_during_the_read_is_not_drawn(self):
        async with Env(answers={"session.resume": self.snap(ask("srq-1", "vault.code"), ask("srq-2", "vault.code"))}) as env:
            bridge = env.bridge
            with mock.patch.object(bridge, "emit", mock.AsyncMock()) as emit:
                reply = await bridge.op_chat_open({"bot": "kami"})
                conn = bridge.conns["kami"]
                await bridge._on_frame(conn, {"jsonrpc": "2.0", "method": "event", "params": {
                    "type": "request.cancel", "session_id": MAIN_RUNTIME, "payload": {"id": "srq-1", "reason": "timeout"}}})
                await reply.after()
                drawn = [c.kwargs["request_id"] for c in emit.await_args_list if c.args[0] == "secure.request"]
            self.assertEqual((drawn, set(conn.secure)), (["srq-2"], {"srq-2"}))

    async def chat_replay(self, env, op, **params):
        """Opens a chat beside the main one whose session holds two prompts. One ends while the chat is being read:
        only the other is drawn, in that chat."""
        bridge = env.bridge
        conn = await bridge._conn("kami")
        client, read = env.clients["kami"], env.clients["kami"].rpc

        async def rpc(method, **kw):
            out = await read(method, **kw)
            if method == "session.resume" and kw["session_id"] != MAIN_STORED:
                asks = [ask(rid, "vault.code", sid=out["session_id"]) for rid in ("srq-1", "srq-2")]
                out = {**out, "open_requests": [{k: a[k] for k in ("id", "method", "params")} for a in asks]}
            return out

        with mock.patch.object(client, "rpc", rpc), mock.patch.object(bridge, "emit", mock.AsyncMock()) as emit:
            reply = await op({"bot": "kami", **params})
            chat = next(iter(conn.folders.values()))
            await bridge._on_frame(conn, {"jsonrpc": "2.0", "method": "event", "params": {
                "type": "request.cancel", "session_id": chat.runtime_id, "payload": {"id": "srq-1", "reason": "timeout"}}})
            await reply.after()
            drawn = [(c.kwargs["request_id"], c.kwargs["session"]) for c in emit.await_args_list if c.args[0] == "secure.request"]
        self.assertEqual((drawn, set(conn.secure)), ([("srq-2", chat.id)], {"srq-2"}))

    async def test_a_folder_chat_hands_over_what_is_still_open(self):
        with tempfile.TemporaryDirectory() as folder:
            async with ResumeEnv() as env:
                env.saved([("stored-folder-0", "tui", ob.FOLDER_CHAT_PREFIX + Path(folder).name, folder)])
                env.recorded((folder, "stored-folder-0"))
                await self.chat_replay(env, env.bridge.op_folder_resume, cwd=folder, stored="stored-folder-0")

    async def test_the_companion_chat_hands_over_what_is_still_open(self):
        async with ResumeEnv(sessions=[{"id": "stored-her", "title": ob.HER_TITLE, "source": "tui"}]) as env:
            await self.chat_replay(env, env.bridge.op_her_open)

    async def test_a_thread_hands_over_what_is_still_open(self):
        async with ThreadEnv() as env:
            s = await self.page(env)
            made = (await s.req("thread.create", bot="kami", key="press1"))["result"]
            await self.chat_replay(env, env.bridge.op_thread_open, thread=made["thread"])


class SiteLine(SecureCase):
    def test_the_site_comes_from_the_origin_and_shows_its_ascii_name(self):
        for origin, host, reads in (
            ("https://example.com", "example.com", None),
            ("http://127.0.0.1:8123", "127.0.0.1:8123", None),
            ("https://[::1]:9", "[::1]:9", None),
            ("https://EXAMPLE.com", "example.com", None),
            ("https://\u0430pple.com", "xn--pple-43d.com", "\u0430pple.com"),
            ("https://xn--pple-43d.com", "xn--pple-43d.com", "\u0430pple.com"),
        ):
            with self.subTest(origin=origin):
                site = ob.secure_site(origin)
                self.assertEqual((site["host"], site.get("reads_as")), (host, reads))
                self.assertTrue(site["origin"].isascii())

    def test_an_unreadable_site_has_no_card(self):
        for origin in (None, 5, "", "example.com", "file:///etc", "javascript:alert(1)", "https://", "https://a@b.test",
                       "https://a.com/login", "https://a.com?x", "https://a.com#x", "https://a b.com", "https://a.com\n",
                       "https://a.com:99999", "https://a\u202eb.com", "https://" + "a" * 600):
            with self.subTest(origin=origin):
                self.assertIsNone(ob.secure_site(origin))
        self.assertIsNone(ob.secure_card("vault.code", {"site": "a.com/x"}))
        self.assertIsNone(ob.secure_card("vault.code", {"site": "Your bank"}))
        self.assertIsNone(ob.secure_card("secret", {"env_var": "A=B", "prompt": "x"}))
        self.assertIsNone(ob.secure_card("sudo", {"command": "x" * (ob.SECURE_COMMAND_MAX + 1)}))

    def test_the_site_name_beside_the_origin_is_never_used(self):
        card = ob.secure_card("vault.save_login", {"origin": "https://evil.test", "site": "bank.example"})
        self.assertEqual(card, {"origin": "https://evil.test", "host": "evil.test"})

    def test_written_words_are_one_bounded_plain_line(self):
        card = ob.secure_card("secret", {"env_var": "K", "prompt": "a\n\u202eb\x1b[31m" + "x" * 900})
        self.assertTrue(card["words"].startswith("a b [31m"))
        self.assertEqual(len(card["words"]), 300)


class NoCopies(SecureCase):
    async def test_the_value_is_in_no_event_reply_log_output_file_or_object(self):
        """The canary goes through every path: taken, refused, a write that fails, a late answer, a lost link; with a
        client that has ``send_response`` and with one that has only the socket, as Hermes' own does."""
        for socket in (False, True):
            with self.subTest(socket=socket), tempfile.TemporaryDirectory() as place:
                await self.walk(Path(place), socket)

    async def walk(self, place: Path, socket: bool):
        records: list[str] = []

        class Keep(logging.Handler):
            def emit(self, record):
                records.append(self.format(record))

        keep, root, wire = Keep(logging.DEBUG), logging.getLogger(), logging.getLogger("websockets")
        levels = root.level, wire.level
        out, asks, replies = io.StringIO(), [], []
        for name in ("home", "tmp"):
            (place / name).mkdir()
        env_vars = {"HOME": str(place / "home"), "USERPROFILE": str(place / "home"),
                    **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(place / "tmp"))}
        root.setLevel(logging.DEBUG)
        wire.setLevel(logging.INFO)  # at DEBUG the library writes every frame of both ends; the bridge runs it at INFO
        root.addHandler(keep)
        try:
            with (mock.patch.dict(os.environ, env_vars), mock.patch.object(tempfile, "tempdir", str(place / "tmp")),
                  contextlib.redirect_stdout(out), contextlib.redirect_stderr(out)):
                async with Env() as env:
                    self.assertTrue(env.home.is_relative_to(place))
                    s, watcher = await self.page(env), await self.page(env, phone=True)
                    await s.req("chat.open", bot="kami")
                    conn = env.bridge.conns["kami"]
                    for kind in PROMPTS:
                        for name, gateway, params in (
                            ("taken", {}, typed(kind)),
                            ("failed", {"fail": True}, typed(kind)),
                            ("late", {"settle": "timeout"}, typed(kind)),
                            ("quiet", {"settle": None}, typed(kind)),
                            ("refused", {}, typed(kind, CANARY + "\n")),
                            ("surrogate", {}, typed(kind, CANARY + "\ud800")),
                            ("closed", {}, {**typed(kind), "session": "nope"}),
                        ):
                            sent = self.gateway(env, **gateway, socket=socket)
                            rid = f"srq-{name}-{kind}"
                            await self.raised(env, s, rid, kind)
                            asks.append(conn.secure[rid])
                            replies.append(await s.req("secure.respond", bot="kami", request_id=rid, kind=kind, **params))
                            self.assertEqual(len(sent), name in ("taken", "late", "quiet"))
                            self.cancel(env, rid, "interrupted")  # the bot may have only so many open
                            await s.until(lambda ev: self.expired(s, rid))
                    replies.append(await s.req("secure.nope", **typed("sudo")))
                    replies.append(await s.req("secure.respond", **typed("sudo")))
                    await env.bridge._drop(conn)
                    await asyncio.sleep(0.05)
                    files = "".join(f"{f}\n{f.read_text(errors='replace')}" for f in place.rglob("*") if f.is_file())
                    kept = repr([vars(x) for x in (*asks, conn, env.bridge)]) + repr(
                        [v for v in vars(ob).values() if isinstance(v, (str, bytes, dict, list, set, tuple))])
        finally:
            root.removeHandler(keep)
            root.setLevel(levels[0])
            wire.setLevel(levels[1])
        self.assertEqual(sum(r["ok"] for r in replies), 2 * len(PROMPTS))
        self.assertEqual(len(asks), 7 * len(PROMPTS))
        places = {"events": json.dumps([s.events, watcher.events], ensure_ascii=False),
                  "replies": json.dumps(replies, ensure_ascii=False), "log": "\n".join(records),
                  "output": out.getvalue(), "files": files, "objects": kept}
        for where, seen in places.items():
            for piece in (CANARY, CANARY.encode("unicode_escape").decode(), "c4nary", "person@example.test"):
                self.assertFalse(piece in seen, f"a typed value is in the {where}")

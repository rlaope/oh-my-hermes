"""Bridge tests: a FakeGateway stands in for Hermes' gateway (no Hermes, no network beyond loopback)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
import time
import types
import unittest
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypeVar
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from symlink_support import CAN_SYMLINK, NO_SYMLINK  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402
from websockets.exceptions import InvalidStatus  # noqa: E402

FIXTURE = HERE / "real-turn-events.json"
TOKEN = "t0ken"
MAIN_STORED = "local-main-stored"
MAIN_RUNTIME = "rt-main"


class GatewayRPCError(Exception):  # same class name Hermes uses; the bridge matches on the name
    def __init__(self, reason="request_failed", data=None):
        super().__init__(reason)
        self.data = data or {}


# What Hermes' canonical gateway (`/api/ws`, the one `connect_gateway` dials) does not serve: these are the older
# tui gateway's verbs. A FakeClient refuses them as that gateway does unless it is built with `legacy=True`.
LEGACY_ONLY = frozenset({"session.title", "session.archive", "session.close"})
# session.create params the canonical gateway refuses with `invalid_params` (its contract forbids unknown keys)
CANONICAL_CREATE_REFUSES = frozenset({"idempotency_key"})


class GatewayClientError(ValueError):
    pass


class FakeClient:
    """The slice of ``GatewayClient`` the bridge uses: ``rpc`` and ``events``."""

    def __init__(self, name: str, *, bot_chat: bool = True, sessions=None, history=None, caps=None, lacks=(), ready=None,
                 model_replies=None, resume_bumps=False, legacy=False, slow=(), keeps_created=False, answers=None,
                 source=None):
        self.name = name
        # method -> its answer (a dict, a callable of the params, or an exception to raise), before the defaults below
        self.answers = dict(answers or {})
        self.slow = frozenset(slow)  # methods that answer after a short wait, so two requests overlap in them
        self.keeps_created = keeps_created  # a main-chat session.create makes a Bot Chat the next session.list finds
        self.legacy = legacy  # True: the older tui gateway (session.title/archive/close, idempotency_key)
        # session.mutate "model" answers in order (Hermes' selection guard refusals); the echo once they run out
        self.model_replies = list(model_replies or [])
        self.resume_bumps = resume_bumps  # each session.resume moves the revision, as a real gateway's may
        # setup.runtime_check answers in order (a dict, or an exception to raise); the last one repeats
        self.ready = list(ready) if ready else [{"ok": True, "provider": "claude-proxy", "model": "claude-opus-5-5", "source": "pool"}]
        self.lacks = set(lacks)  # methods this gateway does not have: they fail as Hermes' do, `unknown_method`
        self.caps = caps if caps is not None else {}  # client.capabilities answer, or an exception to raise
        self.events: asyncio.Queue = asyncio.Queue()
        self.calls: list[tuple[str, dict]] = []
        self.bot_chat = bot_chat
        self.sessions = sessions if sessions is not None else []
        self.active: list[dict] = []
        self.history = history or {}
        self.model_info = {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning_effort": "high"}
        if source is not None:  # the session's creating surface, as Hermes' snapshot `info.source` names it
            self.model_info["source"] = source
        self.revision = 7

    def find(self, method: str) -> list[dict]:
        return [p for m, p in self.calls if m == method]

    def refuse(self, method: str, params: dict) -> None:
        """Refuse what the gateway this fake stands for refuses, before answering anything."""
        if method in self.lacks:
            raise GatewayRPCError("unknown_method", {"reason": "unknown_method"})
        if self.legacy:
            if method == "session.mutate" or (method == "session.create" and "request_id" in params):
                raise GatewayRPCError("unknown_method" if method == "session.mutate" else "request_failed")
            return
        if method in LEGACY_ONLY:
            raise GatewayRPCError("unknown_method", {"reason": "unknown_method"})
        bad = sorted(CANONICAL_CREATE_REFUSES & set(params)) if method == "session.create" else []
        if bad:
            raise GatewayRPCError("invalid_params", {"reason": "invalid_params", "fields": bad})

    async def rpc(self, method, *, _timeout=None, **params):
        self.calls.append((method, params))
        if method in self.slow:
            await asyncio.sleep(0.05)
        self.refuse(method, params)
        if method in self.answers:
            answer = self.answers[method]
            answer = answer(params) if callable(answer) else answer
            if isinstance(answer, Exception):
                raise answer
            return answer
        if method == "session.list":
            if params.get("title") == ob.BOT_CHAT_TITLE:
                rows = [{"id": MAIN_STORED, "title": ob.BOT_CHAT_TITLE, "source": "tui"}] if self.bot_chat else []
                return {"sessions": rows, "scope": "stored"}
            rows = [dict(r) for r in self.sessions]
            return {"sessions": rows, "scope": params.get("scope", "live")}
        if method == "session.active_list":
            return {"sessions": self.active}
        if method == "session.resume":
            if self.resume_bumps:
                self.revision += 1
            return {"session_id": MAIN_RUNTIME, "stored_session_id": params["session_id"], "running": False,
                    "messages": [
                        {"role": "user", "text": "hi", "timestamp": 100.5, "row_id": 1},
                        {"role": "tool", "text": "{}", "timestamp": 101.0, "row_id": 2},
                        {"role": "assistant", "text": "hello", "timestamp": 102.0, "row_id": 3},
                        {"role": "user", "text": "secret", "display_kind": "hidden", "row_id": 4}],
                    "info": dict(self.model_info), "revision": self.revision, "execution_generation": 3,
                    "prompts": []}
        if method == "setup.runtime_check":
            answer = self.ready.pop(0) if len(self.ready) > 1 else self.ready[0]
            if isinstance(answer, Exception):
                raise answer
            return dict(answer)
        if method == "client.capabilities":
            if isinstance(self.caps, Exception):
                raise self.caps
            return dict(self.caps)
        if method == "clarify.lock":
            return {"status": "ok", "remaining": []}
        if method == "session.create":
            if params.get("cwd"):  # a folder chat (SESSIONS > oh-my-hermes)
                n = len(self.find("session.create")) - 1
                return {"session_id": f"rt-folder-{n}", "stored_session_id": f"stored-folder-{n}", "messages": [],
                        "subscription_id": f"sub-folder-{n}",
                        "info": {**self.model_info, "cwd": params["cwd"]}, "revision": 0, "execution_generation": 0}
            if self.keeps_created:
                self.bot_chat = True
            return {"session_id": MAIN_RUNTIME, "stored_session_id": MAIN_STORED, "messages": [],
                    "info": dict(self.model_info), "revision": 0, "execution_generation": 0}
        if method == "session.title":
            return {"title": params["title"]}
        if method == "session.history":
            return {"count": len(self.history.get(params["session_id"], [])),
                    "messages": self.history.get(params["session_id"], [])}
        if method == "prompt.submit":
            return {"status": "started", "admission_id": "adm1", "execution_generation": 4}
        if method == "profiles.list":
            return {"profiles": [{"name": "kami", "display_name": "Kami!", "model": "m", "provider": "p",
                                  "description": "d"}]}
        if method == "model.options":
            return {"providers": [{"slug": "claude-proxy", "name": "Claude", "models": ["claude-opus-5-5", "x"]}],
                    "model": "claude-opus-5-5", "provider": "claude-proxy"}
        if method == "session.mutate":
            if params["operation"] == "model" and self.model_replies:
                return self.model_replies.pop(0)
            return {"session_id": params["session_id"], "operation": params["operation"]}
        if method == "image.attach_bytes":
            if params["content_base64"] == "bad":
                return {"attached": False, "message": "unsupported image"}
            return {"attached": True, "path": "/h/images/upload_1.png", "text": "[User attached image: upload_1.png]"}
        if method == "pdf.attach":  # Hermes' own handler looks in its own table, which holds no gateway session
            raise GatewayRPCError("request_failed")
        if method == "file.attach":
            return {"attached": True, "name": params["name"], "ref_text": f"@file:attachments/{params['name']}"}
        if method == "cron.manage":
            if params.get("action") == "add" and params.get("schedule") == "whenever":
                return {"success": False, "error": "Invalid schedule 'whenever'. Use: 30m, every 2h, 0 9 * * *"}
            if params.get("action") == "add":
                return {"success": True, "job_id": "new1", "name": params.get("name")}
            return {"success": True, "job": {"id": params.get("name")}}
        if method == "plugins.manage":
            act = params.get("action")
            if act == "list":
                return {"plugins": [
                    {"name": "homeassistant", "key": "homeassistant", "version": "1.0", "description": "Home devices",
                     "source": "user", "status": "enabled", "tools": ["ha_on", "ha_off"], "catalog_name": "homeassistant",
                     "catalog_tier": "official", "settings_schema": []},
                    {"name": "browserbase", "key": "browserbase", "description": "Cloud browser", "source": "bundled",
                     "status": "not enabled", "tools": [], "settings_schema": [
                         {"key": "api_key", "type": "secret", "env": "BROWSERBASE_API_KEY", "has_value": False}]}]}
            if act == "inspect":
                return {"ok": True, "agent": True, "desktop": False, "sha": "abc1234def", "warnings": []}
            if act == "install":
                return {"ok": True, "plugin_name": params.get("catalog_name"), "enabled": True, "restart_required": True}
            return {"ok": True, "name": params.get("name") or params.get("key")}
        return {}

    def hold_rpc(self, operation: str) -> asyncio.Event:
        """Block this operation on this client until the test releases the gate."""
        gate = asyncio.Event()
        real = self.rpc

        async def held(method, **params):
            if method == operation:
                await gate.wait()
            return await real(method, **params)

        self.rpc = held
        return gate

    def push(self, typ: str, payload: dict | None = None, sid: str = MAIN_RUNTIME, **extra) -> None:
        self.events.put_nowait({"jsonrpc": "2.0", "method": "event",
                                "params": {"type": typ, "session_id": sid, "payload": payload or {}, **extra}})


def rewind_answers(runtime: str, stored: str, messages: list[dict], *, rewound_count: int) -> dict:
    """A main chat snapshot and its successful rewind to the next revision."""
    return {
        "session.resume": {
            "session_id": runtime,
            "stored_session_id": stored,
            "running": False,
            "messages": messages,
            "info": {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning_effort": "high"},
            "revision": 7,
            "execution_generation": 3,
            "prompts": [],
        },
        "session.mutate": {
            "session_id": runtime,
            "operation": "rewind",
            "revision": 8,
            "execution_generation": 4,
            "rewound_count": rewound_count,
        },
    }


class Env:
    """A temp Hermes home with the profiles given, a Bridge on a loopback port and a FakeClient per profile."""

    def __init__(self, profiles=("kami",), *, fail=(), **client_kw):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "config.yaml").write_text("model:\n  default: base-model\n  provider: base-prov\n")
        for p in profiles:
            d = self.home / "profiles" / p
            d.mkdir(parents=True)
            (d / "config.yaml").write_text("model:\n  default: claude-opus-5-5\n  provider: claude-proxy\nagent:\n  reasoning_effort: high\n")
        (self.home / "profiles" / "kami" / "profile.yaml").write_text('description: "Kami bot"\n') if "kami" in profiles else None
        self.fail = set(fail)
        self.client_kw = client_kw
        self.clients: dict[str, FakeClient] = {}
        self.connects: list[str] = []
        # profiles whose gateway Hermes' discovery reads ready (none by default: nothing reattaches by itself)
        self.ready: set[str] = set()
        self.probes: list[str] = []
        self.endpoints: list = []
        self.on_probe = None
        # omher's own folder inside the temp home: folder.open records its chats there, never in the real ~/.omher
        self.bridge = ob.Bridge(token=TOKEN, hermes_home=self.home, gateway_factory=self.factory, poll_s=3600,
                                omher_home=self.home / ".omher", gateway_probe=self.probe)

    async def probe(self, path: Path) -> bool:
        name = "default" if path == self.home else path.name
        self.probes.append(name)
        found = f"endpoint-{name}" if name in self.ready else None
        if self.on_probe is not None:
            self.on_probe(name)  # what happens while discovery answers
        return found  # what Hermes' discovery found ready

    async def factory(self, stack, path: Path, endpoint=None):
        name = "default" if path == self.home else path.name
        self.connects.append(name)
        self.endpoints.append(endpoint)  # None: connect_gateway() may start a gateway; else dials that owner as-is
        if name in self.fail:
            raise OSError("gateway refused")
        c = self.clients[name] = FakeClient(name, **self.client_kw)
        return c

    async def __aenter__(self):
        self.port = await self.bridge.start(port=0, watch=False)
        return self

    async def __aexit__(self, *exc):
        await self.bridge.close()
        self.tmp.cleanup()

    def url(self, token=TOKEN):
        return f"ws://127.0.0.1:{self.port}/?token={token}"


class Session:
    """A websocket client that separates replies from events."""

    def __init__(self, ws):
        self.ws, self.n = ws, 0
        self.events: list[dict] = []
        self.orphans: list[dict] = []
        self._replies: dict[str, asyncio.Future] = {}
        self.task = asyncio.ensure_future(self._read())

    async def _read(self):
        try:
            async for raw in self.ws:
                f = json.loads(raw)
                if "event" in f:
                    self.events.append(f)
                else:
                    fut = self._replies.get(f.get("id"))
                    if fut is None or fut.done():
                        self.orphans.append(f)  # a reply to no pending request (e.g. a frame with no usable id)
                    else:
                        fut.set_result(f)
        except Exception:
            pass

    async def req(self, op: str, **params) -> dict:
        self.n += 1
        rid = f"r{self.n}"
        fut = self._replies.setdefault(rid, asyncio.get_running_loop().create_future())
        await self.ws.send(json.dumps({"id": rid, "op": op, **params}))
        return await asyncio.wait_for(fut, 5)

    async def until(self, pred, timeout=5.0):
        end = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < end:
            if pred(self.events):
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"timed out; events so far: {[e['event'] for e in self.events]}")

    def kinds(self, skip=("bot.status",)):
        return [e["event"] for e in self.events if e["event"] not in skip]


_Env = TypeVar("_Env", bound=Env)


class BridgeCase(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def connected(self, env: _Env) -> AsyncIterator[tuple[_Env, Session]]:
        """Start this test's isolated bridge and open its usual client before yielding either."""
        async with env as active:
            yield active, await self.open(active)

    @asynccontextmanager
    async def kami_chat(self, env: _Env) -> AsyncIterator[tuple[_Env, Session]]:
        """A connected client that has sent chat.open. Tests checking its reply use connected directly."""
        async with self.connected(env) as (active, session):
            await session.req("chat.open", bot="kami")
            yield active, session

    async def open(self, env: Env) -> Session:
        ws = await connect(env.url(), proxy=None)
        self.addAsyncCleanup(ws.close)
        s = Session(ws)
        self.addCleanup(s.task.cancel)
        return s


class ProtocolBasics(BridgeCase):
    async def test_hello(self):
        async with self.connected(Env()) as (env, s):
            r = await s.req("hello")
            self.assertTrue(r["ok"])
            self.assertEqual(r["result"]["bridge"], "real")
            self.assertEqual(r["result"]["version"], ob.VERSION)
            self.assertEqual(r["result"]["hermes"]["home"], str(env.home))

    async def test_wrong_token_is_refused(self):
        async with Env() as env:
            with self.assertRaises(InvalidStatus) as cm:
                async with connect(env.url("nope"), proxy=None):
                    pass
            self.assertEqual(cm.exception.response.status_code, 403)
            with self.assertRaises(InvalidStatus):
                async with connect(f"ws://127.0.0.1:{env.port}/", proxy=None):
                    pass

    async def test_binds_loopback_only(self):
        async with Env() as env:
            host = env.bridge.server.sockets[0].getsockname()[0]
            self.assertEqual(host, "127.0.0.1")

    async def test_bad_frames_reply_bad_request_and_connection_survives(self):
        async with self.connected(Env()) as (env, s):
            for raw in ("not json", "[1,2]", json.dumps({"op": "hello"}), json.dumps({"id": 5, "op": "hello"}),
                        json.dumps({"id": "x"})):
                await s.ws.send(raw)
            await s.ws.send(json.dumps({"id": "has-id", "op": 5}))
            for _ in range(300):
                if len(s.orphans) >= 6:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(len(s.orphans), 6)  # every bad frame got exactly one bad_request reply
            self.assertEqual(sorted(str(f["id"]) for f in s.orphans), ["None"] * 4 + ["has-id", "x"])
            for f in s.orphans:
                self.assertFalse(f["ok"])
                self.assertEqual(f["error"]["code"], "bad_request")
            self.assertTrue((await s.req("hello"))["ok"])  # still alive
            r = await s.req("no.such.op")
            self.assertEqual(r["error"]["code"], "unknown_op")
            r = await s.req("chat.open")  # no bot
            self.assertEqual(r["error"]["code"], "bad_request")
            r = await s.req("chat.open", bot="ghost")
            self.assertEqual(r["error"]["code"], "unknown_bot")

    async def test_offline_bot_replies_bot_offline(self):
        async with self.connected(Env(fail=("kami",))) as (env, s):
            r = await s.req("chat.open", bot="kami")
            self.assertFalse(r["ok"])
            self.assertEqual(r["error"]["code"], "bot_offline")
            r = await s.req("chat.send", bot="kami", text="hi")
            self.assertEqual(r["error"]["code"], "bot_offline")
            bots = (await s.req("bots.list"))["result"]["bots"]
            self.assertEqual([b["status"] for b in bots if b["name"] == "kami"], ["offline"])
            self.assertEqual(env.connects.count("kami"), 1)  # the cooldown stops a reconnect storm


class BotsAndChat(BridgeCase):
    async def test_bots_list_does_not_start_gateways(self):
        async with self.connected(Env(("kami", "deepseek"))) as (env, s):
            bots = (await s.req("bots.list"))["result"]["bots"]
            self.assertEqual(env.connects, [])
            by = {b["name"]: b for b in bots}
            self.assertEqual(set(by), {"default", "kami", "deepseek"})
            self.assertEqual(by["default"]["display_name"], "Hermes")
            self.assertTrue(by["default"]["is_default"])
            self.assertEqual(by["deepseek"]["display_name"], "Deepseek")
            self.assertEqual(by["kami"]["description"], "Kami bot")
            self.assertEqual(by["kami"]["model"], "claude-opus-5-5")
            self.assertTrue(all(b["status"] == "offline" and b["running"] is False for b in bots))

    async def test_chat_open_existing_bot_chat(self):
        async with self.connected(Env()) as (env, s):
            r = await s.req("chat.open", bot="kami")
            self.assertTrue(r["ok"], r)
            res = r["result"]
            c = env.clients["kami"]
            self.assertEqual(c.find("session.list")[0], {"title": "Bot Chat", "include_hidden": True, "limit": 5})
            self.assertEqual(c.find("session.resume"), [{"session_id": MAIN_STORED}])
            self.assertEqual(c.find("session.create"), [])
            self.assertEqual(res["session_id"], MAIN_RUNTIME)
            self.assertEqual([(m["role"], m["text"]) for m in res["messages"]], [("user", "hi"), ("assistant", "hello")])
            self.assertEqual(res["messages"][0]["ts"], 100.5)
            self.assertEqual((res["model"], res["provider"], res["reasoning"]), ("claude-opus-5-5", "claude-proxy", "high"))
            self.assertFalse(res["running"])
            bots = (await s.req("bots.list"))["result"]["bots"]
            kami = [b for b in bots if b["name"] == "kami"][0]
            self.assertEqual(kami["status"], "online")
            self.assertEqual(kami["display_name"], "Kami!")  # live profiles.list wins once a gateway is attached

    async def test_chat_open_existing_only_never_creates_a_bot_chat(self):
        # a bot outside the sidebar list is asked for its waiting prompts; asking must not make its Bot Chat
        async with self.connected(Env(bot_chat=False)) as (env, s):
            r = await s.req("chat.open", bot="kami", existing_only=True)
            self.assertFalse(r["ok"], r)
            self.assertEqual(r["error"]["code"], "not_found")
            c = env.clients["kami"]
            self.assertEqual(c.find("session.create"), [])
            self.assertEqual(c.find("session.title"), [])

    async def test_chat_open_existing_only_resumes_an_existing_bot_chat(self):
        async with self.connected(Env()) as (env, s):
            r = await s.req("chat.open", bot="kami", existing_only=True)
            self.assertTrue(r["ok"], r)
            c = env.clients["kami"]
            self.assertEqual(c.find("session.resume"), [{"session_id": MAIN_STORED}])
            self.assertEqual(c.find("session.create"), [])

    async def test_chat_open_creates_missing_bot_chat(self):
        async with self.connected(Env(bot_chat=False)) as (env, s):
            r = await s.req("chat.open", bot="kami")
            self.assertTrue(r["ok"], r)
            c = env.clients["kami"]
            create = c.find("session.create")
            self.assertEqual(len(create), 1)
            self.assertEqual(create[0]["title"], "Bot Chat")
            self.assertTrue(create[0]["follow_profile_config"])
            self.assertEqual(c.find("session.resume"), [])
            self.assertEqual(c.find("session.title"), [])  # the canonical gateway has no session.title
            [named] = c.find("session.mutate")
            self.assertEqual((named["session_id"], named["operation"], named["payload"], named["expected_revision"]),
                             (MAIN_RUNTIME, "rename", {"title": "Bot Chat"}, 0))
            self.assertEqual(r["result"]["session_id"], MAIN_RUNTIME)
            self.assertEqual(r["result"]["messages"], [])

    async def test_chat_send_passes_input_id_and_only_the_main_id(self):
        async with self.connected(Env()) as (env, s):
            r = await s.req("chat.send", bot="kami", text="hello there")  # no chat.open first: the bridge attaches itself
            self.assertTrue(r["ok"], r)
            c = env.clients["kami"]
            sub = c.find("prompt.submit")
            self.assertEqual(len(sub), 1)
            self.assertEqual(sub[0]["session_id"], MAIN_RUNTIME)
            self.assertEqual(sub[0]["text"], "hello there")
            self.assertRegex(sub[0]["input_id"], r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
            self.assertEqual(r["result"], {"input_id": sub[0]["input_id"], "admission_key": ob._work_hash("adm1")[:24]})
            # a client-supplied session_id is ignored, never forwarded
            r = await s.req("chat.send", bot="kami", text="again", session_id="20261108_235229_aaaf70c4")
            self.assertTrue(r["ok"])
            self.assertEqual({p["session_id"] for p in c.find("prompt.submit")}, {MAIN_RUNTIME})
            self.assertEqual((await s.req("chat.send", bot="kami", text="  "))["error"]["code"], "bad_request")

    async def test_interrupt_and_responses_target_the_main_chat(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            c.push("approval.request", {"prompt_id": "ap1", "kind": "approval", "execution_generation": 5,
                                        "command": "rm -rf /tmp/x", "description": "Delete files",
                                        "cwd": "/tmp/project", "choices": ["once", "deny"]})
            c.push("clarify.request", {"prompt_id": "cl1", "kind": "clarify", "execution_generation": 5,
                                       "question": "Which one?", "choices": ["a", "b"]})
            await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
            ap = [e for e in s.events if e["event"] == "approval.request"][0]
            self.assertEqual(ap["cwd"], "/tmp/project")
            self.assertEqual((ap["bot"], ap["request_id"], ap["command"], ap["title"], ap["choices"]),
                             ("kami", "ap1", "rm -rf /tmp/x", "Delete files", ["once", "deny"]))
            cl = [e for e in s.events if e["event"] == "clarify.request"][0]
            self.assertEqual((cl["request_id"], cl["question"], cl["choices"]), ("cl1", "Which one?", ["a", "b"]))
            self.assertTrue((await s.req("approval.respond", bot="kami", request_id="ap1", choice="once"))["ok"])
            self.assertTrue((await s.req("clarify.respond", bot="kami", request_id="cl1", answer="a"))["ok"])
            self.assertTrue((await s.req("chat.interrupt", bot="kami"))["ok"])
            self.assertEqual(c.find("approval.respond"),
                             [{"session_id": MAIN_RUNTIME, "prompt_id": "ap1", "choice": "once", "execution_generation": 5}])
            self.assertEqual(c.find("clarify.respond"),
                             [{"session_id": MAIN_RUNTIME, "prompt_id": "cl1", "answer": "a", "execution_generation": 5}])
            self.assertEqual(len(c.find("session.interrupt")), 1)
            self.assertEqual(c.find("session.interrupt")[0]["session_id"], MAIN_RUNTIME)
            bad = await s.req("approval.respond", bot="kami", request_id="ap1", choice="maybe")
            self.assertEqual(bad["error"]["code"], "bad_request")

    async def test_approval_masks_a_supplied_folder_and_omits_missing_or_invalid_folders(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            cases = {"valid": {"cwd": "/tmp/my  project/token=sample"}, "missing": {}, "empty": {"cwd": ""},
                     "blank": {"cwd": " \t\n"}, "invalid": {"cwd": {"path": "/tmp/hidden"}}}
            for pid, fields in cases.items():
                c.push("approval.request", {"prompt_id": pid, "kind": "approval", "execution_generation": 5,
                                            "command": "pwd", **fields})
            await s.until(lambda ev: sum(e["event"] == "approval.request" for e in ev) == len(cases))
            asks = {e["request_id"]: e for e in s.events if e["event"] == "approval.request"}
            self.assertEqual(asks.keys(), cases.keys())
            self.assertEqual(asks["valid"]["cwd"], "/tmp/my  project/token=••••")
            for pid in cases.keys() - {"valid"}:
                self.assertNotIn("cwd", asks[pid], pid)

    async def test_set_model_uses_session_mutate_on_the_main_chat(self):
        async with self.connected(Env()) as (env, s):
            r = await s.req("chat.set_model", bot="kami", model="claude-sonnet-5-5", provider="claude-proxy", reasoning="low")
            self.assertTrue(r["ok"], r)
            muts = env.clients["kami"].find("session.mutate")
            self.assertEqual([(m["operation"], m["payload"]) for m in muts],
                             [("model", {"model": "claude-sonnet-5-5", "provider": "claude-proxy"}),
                              ("reasoning", {"effort": "low"})])
            for m in muts:
                self.assertEqual(m["session_id"], MAIN_RUNTIME)
                self.assertEqual((m["expected_revision"], m["expected_generation"]), (7, 3))
            self.assertEqual((await s.req("chat.set_model", bot="kami", reasoning="turbo"))["error"]["code"], "bad_request")
            self.assertEqual((await s.req("chat.set_model", bot="kami"))["error"]["code"], "bad_request")

    GUARD = {"status": "confirmation_required", "confirm": "tok-1", "confirm_message": "Switch to a 1M-context model?"}

    def model_mutates(self, env: Env) -> list[dict]:
        return [m for m in env.clients["kami"].find("session.mutate") if m["operation"] == "model"]

    async def test_a_guarded_pick_is_resent_once_with_the_token_on_the_same_fence(self):
        """The pick in the picker is the confirmation: Hermes' token rides a second mutate on the first one's fence."""
        async with self.connected(Env(model_replies=[self.GUARD], resume_bumps=True)) as (env, s):
            r = await s.req("chat.set_model", bot="kami", model="claude-sonnet-5-5", provider="claude-proxy")
            self.assertTrue(r["ok"], r)
            muts = self.model_mutates(env)
            self.assertEqual([m["payload"] for m in muts],
                             [{"model": "claude-sonnet-5-5", "provider": "claude-proxy"},
                              {"model": "claude-sonnet-5-5", "provider": "claude-proxy", "confirm": "tok-1"}])
            fences = {(m["session_id"], m["expected_revision"], m["expected_generation"]) for m in muts}
            self.assertEqual(len(fences), 1, fences)  # a fresh session.resume between them would stale the token
            self.assertNotEqual(muts[0]["request_id"], muts[1]["request_id"])

    async def test_a_guard_without_a_token_is_refused_after_one_mutate(self):
        async with self.connected(Env(model_replies=[{"status": "confirmation_required", "confirm_message": "needs a yes"}])) as (env, s):
            r = await s.req("chat.set_model", bot="kami", model="claude-sonnet-5-5")
            self.assertEqual(r["error"]["code"], "confirmation_required", r)
            self.assertEqual(len(self.model_mutates(env)), 1)

    async def test_a_guard_that_refuses_the_token_too_is_refused_not_retried(self):
        async with self.connected(Env(model_replies=[self.GUARD, dict(self.GUARD, confirm="tok-2")])) as (env, s):
            r = await s.req("chat.set_model", bot="kami", model="claude-sonnet-5-5")
            self.assertEqual(r["error"]["code"], "confirmation_required", r)
            self.assertEqual([m["payload"].get("confirm") for m in self.model_mutates(env)], [None, "tok-1"])

    async def test_set_model_omits_messages_and_reuses_cached_fence_with_conflict_retry(self):
        """After chat.open caches the fence, chat.set_model skips the pre-mutate session.resume, passes
        omit_messages=True on its post-mutate read, and retries once on revision_conflict using error data."""
        async with self.connected(Env()) as (env, s):
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            before_resumes = len(c.find("session.resume"))
            r = await s.req("chat.set_model", bot="kami", model="claude-sonnet-5-5", provider="claude-proxy")
            self.assertTrue(r["ok"], r)
            added = c.find("session.resume")[before_resumes:]
            self.assertEqual(len(added), 1)
            self.assertIs(added[0].get("omit_messages"), True)
            self.assertEqual(c.find("session.mutate")[-1]["expected_revision"], 7)

            # Simulate a stale cached fence: first mutate refuses with fresh (revision, generation) in error data.
            attempts = 0

            def conflict_once(params):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise GatewayRPCError("revision_conflict", {"revision": 11, "execution_generation": 4})
                return {"session_id": params["session_id"], "operation": params["operation"], "revision": 12, "execution_generation": 4}

            c.answers["session.mutate"] = conflict_once
            before_resumes2 = len(c.find("session.resume"))
            r2 = await s.req("chat.set_model", bot="kami", model="claude-opus-5-5", provider="claude-proxy")
            self.assertTrue(r2["ok"], r2)
            self.assertEqual(attempts, 2)
            muts = c.find("session.mutate")[-2:]
            self.assertEqual((muts[0]["expected_revision"], muts[0]["expected_generation"]), (7, 3))
            self.assertEqual((muts[1]["expected_revision"], muts[1]["expected_generation"]), (11, 4))
            added2 = c.find("session.resume")[before_resumes2:]
            self.assertEqual(len(added2), 1)
            self.assertIs(added2[0].get("omit_messages"), True)

    async def test_models_options_omits_messages_and_coalesces_concurrent_calls(self):
        """Concurrent models.options calls share one gateway round-trip and never fetch the chat transcript."""
        async with self.connected(Env(slow=("model.options",))) as (env, s):
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            before_resumes = len(c.find("session.resume"))
            r1, r2 = await asyncio.gather(s.req("models.options", bot="kami"), s.req("models.options", bot="kami"))
            self.assertTrue(r1["ok"] and r2["ok"])
            self.assertEqual(len(c.find("model.options")), 1)
            added = c.find("session.resume")[before_resumes:]
            self.assertEqual(len(added), 1)
            self.assertIs(added[0].get("omit_messages"), True)

    async def test_models_options_current_is_the_main_sessions_live_model(self):
        """`model.options` names the profile default; a session-level switch shows only in session.resume's info."""
        async with self.connected(Env()) as (env, s):
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            c.model_info = {"model": "claude-sonnet-5-5", "provider": "other-proxy", "reasoning_effort": "low"}
            current = (await s.req("models.options", bot="kami"))["result"]["current"]
            self.assertEqual(current, {"model": "claude-sonnet-5-5", "provider": "other-proxy", "reasoning": "low",
                                       "reasoning_wire": ""})
            c.model_info = {"reasoning_effort": "low"}  # an info without the route falls back to the profile default
            current = (await s.req("models.options", bot="kami"))["result"]["current"]
            self.assertEqual(current, {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning": "low",
                                       "reasoning_wire": ""})

    LADDER = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
    COMPAT = ("none", "minimal", "low", "medium", "high", "xhigh", "max")  # Hermes' OPENAI_COMPAT_WIRE_EFFORTS

    def hermes_route(self, calls: list | None = None, routes=None):
        """sys.modules patched with a Hermes whose `agent.reasoning_effort.route_supported_efforts` answers as the
        real one (openai-codex: its model's set plus `ultra` on the app-server runtime; else the OpenAI-compatible
        set), recording each call in *calls*."""
        def route_supported_efforts(provider, model, api_mode=None, base_url=None):
            if calls is not None:
                calls.append((provider, model, api_mode, base_url))
            if routes is not None:
                return routes(provider, model, api_mode, base_url)
            if provider == "openai-codex":
                base = ("none", "low", "medium", "high", "xhigh", "max") if model.startswith("gpt-6") else \
                    ("none", "low", "medium", "high", "xhigh")
                return (*base, "ultra") if api_mode == "codex_app_server" and "max" in base else base
            return self.COMPAT
        return mock.patch.dict(sys.modules, {
            "hermes_constants": types.SimpleNamespace(VALID_REASONING_EFFORTS=self.LADDER),
            "agent": types.ModuleType("agent"),
            "agent.reasoning_effort": types.SimpleNamespace(route_supported_efforts=route_supported_efforts)})

    async def test_models_options_shape(self):
        # pinned: the levels are the ones Hermes says the bot's route sends, in the installed Hermes' order
        calls: list = []
        with self.hermes_route(calls):
            async with self.connected(Env()) as (env, s):
                r = (await s.req("models.options", bot="kami"))["result"]
                # `id`: the provider as a backup chain compares it (rule 71)
                self.assertEqual(r["providers"], [{"slug": "claude-proxy", "name": "Claude", "models": ["claude-opus-5-5", "x"],
                                                   "id": ob.fallback_provider_id("claude-proxy")}])
                self.assertEqual(r["current"]["model"], "claude-opus-5-5")
                # a Claude route: no ultra next to max (Hermes clamps ultra to max there)
                self.assertEqual(r["reasoning_levels"], list(self.COMPAT))
                self.assertEqual(calls, [("claude-proxy", "claude-opus-5-5", None, None)])

    async def test_models_options_works_each_provider_id_out_once_and_clips_it(self):
        """Hermes' normalize_provider scans the profiles' overlays: models.options asks it once per provider for the
        bridge's life, not each time the model picker opens, and the id is cleaned and clipped as fallback.get's are."""
        asked: list = []

        def provider_id(slug):
            asked.append(slug)
            return "proxy\x1b[31m-" + "x" * 300, True
        with self.hermes_route(), mock.patch.object(ob, "provider_lookup", provider_id):
            async with self.connected(Env()) as (env, s):
                for _ in range(3):
                    r = (await s.req("models.options", bot="kami"))["result"]
                    self.assertEqual(r["providers"][0]["id"], ob._platform_text("proxy\x1b[31m-" + "x" * 300, 128))
                self.assertEqual(len(r["providers"][0]["id"]), 128)
                self.assertEqual(asked, ["claude-proxy"])

    async def test_models_options_keeps_no_provider_id_from_a_failed_lookup(self):
        """A lookup where Hermes' normalize_provider raised gives the lowercase id for that call only: the next
        models.options asks Hermes again, as fallback.set does, so the picker never keeps an alias the save refuses."""
        answers = [RuntimeError("overlay scan failed"), "anthropic"]
        normalize = mock.Mock(side_effect=answers)
        providers = types.SimpleNamespace(normalize_provider=normalize)
        with self.hermes_route(), mock.patch.dict(sys.modules, {"hermes_cli": types.ModuleType("hermes_cli"), "hermes_cli.providers": providers}):
            async with self.connected(Env()) as (env, s):
                ids = []
                for _ in range(3):
                    ids.append((await s.req("models.options", bot="kami"))["result"]["providers"][0]["id"])
                self.assertEqual(ids, ["claude-proxy", "anthropic", "anthropic"])
                self.assertEqual(normalize.call_count, 2)

    async def test_the_levels_follow_the_sessions_live_route(self):
        """The session's live model and provider decide, else the profile default; `ultra` is offered only on the
        codex app-server runtime with a model whose ladder reaches max, and a legacy codex model offers no max."""
        calls: list = []
        with self.hermes_route(calls):
            async with Env() as env:
                cfg = env.home / "profiles" / "kami" / "config.yaml"
                cfg.write_text("model:\n  default: gpt-6-sol\n  provider: openai-codex\n  openai_runtime: codex_app_server\n"
                               "  base_url: https://chatgpt.example/backend/\n")
                s = await self.open(env)
                self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
                c = env.clients["kami"]
                c.model_info = {"model": "gpt-6-sol", "provider": "openai-codex", "reasoning_effort": "ultra",
                                "reasoning_effort_wire": "ultra"}
                r = (await s.req("models.options", bot="kami"))["result"]
                self.assertEqual(r["reasoning_levels"], ["none", "low", "medium", "high", "xhigh", "max", "ultra"])
                self.assertEqual(calls[-1], ("openai-codex", "gpt-6-sol", "codex_app_server", "https://chatgpt.example/backend"))
                c.model_info = {**c.model_info, "model": "gpt-5.5"}
                r = (await s.req("models.options", bot="kami"))["result"]
                self.assertEqual(r["reasoning_levels"], ["none", "low", "medium", "high", "xhigh"])
                # without the runtime switch the same model's route has no ultra
                cfg.write_text("model:\n  default: gpt-6-sol\n  provider: openai-codex\n")
                c.model_info = {**c.model_info, "model": "gpt-6-sol"}
                r = (await s.req("models.options", bot="kami"))["result"]
                self.assertEqual(r["reasoning_levels"], ["none", "low", "medium", "high", "xhigh", "max"])
                self.assertEqual(calls[-1], ("openai-codex", "gpt-6-sol", None, None))
                # a session on another provider: the profile's base_url (for openai-codex) is not that provider's
                cfg.write_text("model:\n  default: gpt-6-sol\n  provider: openai-codex\n  openai_runtime: codex_app_server\n"
                               "  base_url: https://chatgpt.example/backend\n")
                c.model_info = {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning_effort": "max"}
                r = (await s.req("models.options", bot="kami"))["result"]
                self.assertEqual(r["reasoning_levels"], list(self.COMPAT))
                self.assertEqual(calls[-1], ("claude-proxy", "claude-opus-5-5", "codex_app_server", None))

    async def test_set_model_answers_the_new_routes_levels(self):
        """Switching the model in the picker answers the levels of the route it switched to, at once."""
        with self.hermes_route():
            async with self.connected(Env()) as (env, s):
                self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
                c = env.clients["kami"]
                r = (await s.req("chat.set_model", bot="kami", reasoning="max"))["result"]
                self.assertEqual(r["reasoning_levels"], list(self.COMPAT))
                c.model_info = {"model": "gpt-6-sol", "provider": "openai-codex", "reasoning_effort": "max"}
                r = (await s.req("chat.set_model", bot="kami", model="gpt-6-sol", provider="openai-codex"))["result"]
                self.assertEqual(r["reasoning_levels"], ["none", "low", "medium", "high", "xhigh", "max"])

    async def test_the_level_the_route_sends_rides_with_the_pick(self):
        """Hermes clamps `ultra` to `max` on most routes (`reasoning_effort_wire`): chat.open, models.options and
        chat.set_model carry it as `reasoning_wire` so the picker selects the level actually sent. A saved level the
        route clamps stays settable (Hermes clamps it), though the picker no longer offers it."""
        with self.hermes_route():
            async with self.connected(Env()) as (env, s):
                opened = (await s.req("chat.open", bot="kami"))["result"]
                self.assertEqual(opened["reasoning_wire"], "")  # an info without the field: Hermes did not say
                c = env.clients["kami"]
                c.model_info = {**c.model_info, "reasoning_effort": "ultra", "reasoning_effort_wire": "max"}
                r = (await s.req("models.options", bot="kami"))["result"]
                self.assertEqual((r["current"]["reasoning"], r["current"]["reasoning_wire"]), ("ultra", "max"))
                self.assertNotIn("ultra", r["reasoning_levels"])
                r = (await s.req("chat.set_model", bot="kami", reasoning="ultra"))["result"]
                self.assertEqual((r["reasoning"], r["reasoning_wire"]), ("ultra", "max"))
                self.assertEqual([m["payload"] for m in c.find("session.mutate")], [{"effort": "ultra"}])
                self.assertEqual((await s.req("chat.open", bot="kami"))["result"]["reasoning_wire"], "max")

    async def test_reasoning_levels_are_the_installed_hermes_ones(self):
        """A level that the installed Hermes does not name is refused before any mutation; one it names but the
        route clamps is not (Hermes clamps it)."""
        older = types.SimpleNamespace(VALID_REASONING_EFFORTS=("minimal", "low", "medium", "high", "xhigh"))
        with mock.patch.dict(sys.modules, {"hermes_constants": older, "agent.reasoning_effort": None}):
            async with self.connected(Env()) as (env, s):
                r = (await s.req("models.options", bot="kami"))["result"]
                # a Hermes without the per-route clamp: its whole ladder
                self.assertEqual(r["reasoning_levels"], ["none", "minimal", "low", "medium", "high", "xhigh"])
                for level in ("max", "ultra"):
                    bad = await s.req("chat.set_model", bot="kami", reasoning=level)
                    self.assertEqual(bad["error"]["code"], "bad_request", level)
                self.assertEqual(env.clients["kami"].find("session.mutate"), [])
                self.assertTrue((await s.req("chat.set_model", bot="kami", reasoning="minimal"))["ok"])
        with self.hermes_route(routes=lambda *a: ("none", "low", "medium", "high")):
            async with self.connected(Env()) as (env, s):
                self.assertEqual((await s.req("models.options", bot="kami"))["result"]["reasoning_levels"],
                                 ["none", "low", "medium", "high"])
                self.assertTrue((await s.req("chat.set_model", bot="kami", reasoning="xhigh"))["ok"])
                self.assertEqual((await s.req("chat.set_model", bot="kami", reasoning="turbo"))["error"]["code"], "bad_request")
        # A Hermes that names no tuple: Hermes' full ladder (its gateway is the judge of what it accepts).
        with mock.patch.dict(sys.modules, {"hermes_constants": types.SimpleNamespace()}):
            self.assertEqual(ob.reasoning_levels(), ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"])
        with mock.patch.dict(sys.modules, {"hermes_constants": None}):  # not importable at all
            self.assertEqual(ob.reasoning_levels(), list(ob.REASONING_LEVELS))

    def test_route_levels_fall_back_to_the_ladder(self):
        """No per-route answer to trust (not importable, raising, or naming nothing the ladder has): the ladder."""
        with mock.patch.dict(sys.modules, {"hermes_constants": types.SimpleNamespace(VALID_REASONING_EFFORTS=self.LADDER),
                                           "agent.reasoning_effort": None}):
            self.assertEqual(ob.route_reasoning_levels("claude-proxy", "claude-opus-5-5"), ["none", *self.LADDER])

        def boom(*a):
            raise RuntimeError("no catalog")
        for routes in (boom, lambda *a: ("bespoke-1", "bespoke-2")):
            with self.hermes_route(routes=routes):
                self.assertEqual(ob.route_reasoning_levels("custom", "m"), ["none", *self.LADDER])

    def test_none_is_offered_only_where_the_route_sends_it(self):
        """A Codex Astra-family route (Hermes' CODEX_ASTRA_EFFORTS: low..max, no none) cannot send none, so it is not
        offered there; a route whose set has none offers it first."""
        astra = ("low", "medium", "high", "xhigh", "max")
        with self.hermes_route(routes=lambda *a: astra):
            self.assertEqual(ob.route_reasoning_levels("openai-codex", "gpt-6-astra"), list(astra))
        with self.hermes_route(routes=lambda *a: ("none", *astra)):
            self.assertEqual(ob.route_reasoning_levels("openai-codex", "gpt-6-sol"), ["none", *astra])

    async def test_a_saved_none_on_a_route_without_it_is_not_offered(self):
        """`none` saved from elsewhere on an Astra route: the session's level stays `none` (Hermes keeps the model's
        default effort and sends no wire level), and the route's levels do not offer it."""
        astra = ("low", "medium", "high", "xhigh", "max")
        with self.hermes_route(routes=lambda *a: astra):
            async with self.connected(Env()) as (env, s):
                self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
                c = env.clients["kami"]
                c.model_info = {"model": "gpt-6-astra", "provider": "openai-codex", "reasoning_effort": "none",
                                "reasoning_effort_wire": ""}
                r = (await s.req("models.options", bot="kami"))["result"]
                self.assertEqual((r["current"]["reasoning"], r["current"]["reasoning_wire"]), ("none", ""))
                self.assertEqual(r["reasoning_levels"], list(astra))

    def test_route_of_reads_the_runtime_like_hermes(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "config.yaml").write_text("model:\n  provider: openai\n  openai_runtime: Codex_App_Server\n  base_url: http://h/v1/\n")
            self.assertEqual(ob.route_of(d, "openai"), ("codex_app_server", "http://h/v1"))
            self.assertEqual(ob.route_of(d, "openai-codex"), ("codex_app_server", None))
            # the runtime rides along for any provider: Hermes' route_supported_efforts reads it for openai-codex only
            self.assertEqual(ob.route_of(d, "claude-proxy"), ("codex_app_server", None))
            (d / "config.yaml").write_text("model: plain\n")
            self.assertEqual(ob.route_of(d, "openai"), (None, None))
            self.assertEqual(ob.route_of(None, "openai"), (None, None))

    async def test_a_gateway_that_refuses_the_level_answers_its_error(self):
        """An older gateway refusing `ultra` is an error the picker shows, never a silent success."""
        async with self.connected(Env()) as (env, s):
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            real = c.rpc

            async def rpc(method, **params):
                if method == "session.mutate" and params.get("operation") == "reasoning":
                    c.calls.append((method, params))
                    raise GatewayRPCError("invalid_params", {"reason": "invalid_params"})
                return await real(method, **params)
            c.rpc = rpc
            r = await s.req("chat.set_model", bot="kami", reasoning="ultra")
            self.assertFalse(r["ok"], r)
            self.assertEqual(r["error"]["code"], "invalid_params")
            self.assertEqual([m["payload"] for m in c.find("session.mutate")], [{"effort": "ultra"}])


class BotsReady(BridgeCase):
    """bots.ready: the bot's own setup.runtime_check, read-only, answered as {ok, provider, model, error}."""

    NOT_READY = {"ok": False, "error": "Hermes is not connected to any AI provider yet. Run `hermes model` to pick one."}

    async def test_ready_bot(self):
        async with self.connected(Env()) as (env, s):
            r = (await s.req("bots.ready", bot="kami"))["result"]
            self.assertEqual(r, {"ok": True, "provider": "claude-proxy", "model": "claude-opus-5-5", "error": ""})
            c = env.clients["kami"]
            self.assertEqual(c.find("setup.runtime_check"), [{}])
            # read-only: no chat is opened, nothing is changed
            for m in ("session.create", "session.mutate", "prompt.submit", "config.set"):
                self.assertEqual(c.find(m), [], m)

    async def test_not_ready_bot_carries_hermes_error(self):
        async with self.connected(Env(ready=[self.NOT_READY])) as (env, s):
            r = (await s.req("bots.ready", bot="kami"))["result"]
            self.assertEqual(r, {"ok": False, "provider": "", "model": "", "error": self.NOT_READY["error"]})

    async def test_a_sign_in_provider_asks_the_strict_check(self):
        async with self.connected(Env()) as (env, s):
            for pid in ("openai-codex", "anthropic", "nous"):
                self.assertTrue((await s.req("bots.ready", bot="kami", provider=pid))["ok"])
            self.assertEqual(env.clients["kami"].find("setup.runtime_check"),
                             [{"provider": "openai-codex"}, {"provider": "anthropic"}, {"provider": "nous"}])
            for bad in ("", 3, "anthropic --x", "Nous", "-x", "a/b", "$(id)"):
                r = await s.req("bots.ready", bot="kami", provider=bad)
                self.assertEqual(r["error"]["code"], "bad_request", bad)
            self.assertEqual((await s.req("bots.ready", bot="ghost"))["error"]["code"], "unknown_bot")

    async def test_still_checking_is_asked_again_then_reported_unknown(self):
        busy = GatewayRPCError("readiness_in_progress")
        with mock.patch.object(ob, "READY_RETRY", (0.0, 0.0, None)):
            async with self.connected(Env(ready=[busy, self.NOT_READY])) as (env, s):
                r = (await s.req("bots.ready", bot="kami"))["result"]
                self.assertFalse(r["ok"])
                self.assertEqual(len(env.clients["kami"].find("setup.runtime_check")), 2)
            async with self.connected(Env(ready=[busy])) as (env, s):
                r = (await s.req("bots.ready", bot="kami"))["result"]
                self.assertEqual((r["ok"], r.get("unknown")), (True, True))
                self.assertEqual(len(env.clients["kami"].find("setup.runtime_check")), 3)

    async def test_an_older_gateway_without_the_probe_shows_no_block(self):
        async with self.connected(Env(lacks={"setup.runtime_check"})) as (env, s):
            r = (await s.req("bots.ready", bot="kami"))["result"]
            self.assertEqual((r["ok"], r.get("unknown")), (True, True))

    async def test_an_offline_bot_is_an_error_not_a_verdict(self):
        async with self.connected(Env(fail={"kami"})) as (env, s):
            self.assertEqual((await s.req("bots.ready", bot="kami"))["error"]["code"], "bot_offline")


class GatewayRequests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bridge = ob.Bridge(token=TOKEN)
        self.conn = ob.Conn({"name": "kami"})
        self.send = mock.AsyncMock()
        self.conn.client = types.SimpleNamespace(send_response=self.send)

    async def test_unsupported_request_declines_once_on_the_receiving_connection(self):
        for method, rid in (("plugin.request", "probe-1"), ("unknown.method", 0), ("plugin.request", None)):
            with self.subTest(method=method, rid=rid):
                self.send.reset_mock()
                await self.bridge._on_frame(self.conn, {
                    "jsonrpc": "2.0", "method": method, "id": rid,
                    "params": {"session_id": "demo", "plugin": "example", "name": "ping", "payload": {}},
                })
                self.send.assert_awaited_once_with({
                    "jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"},
                })

    async def test_pending_decline_does_not_consume_a_second_connections_request(self):
        # Gateway IDs are connection-local. Force a reply on the second
        # connection to finish before the first one, without sleeps.
        other = ob.Conn({"name": "second"})
        other_send = mock.AsyncMock()
        other.client = types.SimpleNamespace(send_response=other_send)
        self.bridge.conns.update({self.conn.name: self.conn, other.name: other})
        entered, release = asyncio.Event(), asyncio.Event()

        async def blocked_send(frame):
            entered.set()
            await release.wait()

        self.send.side_effect = blocked_send
        request = {"jsonrpc": "2.0", "method": "plugin.request", "id": 0}
        reply = {"jsonrpc": "2.0", "id": 0, "error": {"code": -32601, "message": "Method not found"}}
        async with asyncio.timeout(5):
            pending = asyncio.create_task(self.bridge._on_frame(self.conn, request.copy()))
            try:
                await entered.wait()
                await self.bridge._on_frame(other, {"jsonrpc": "2.0", "method": "plugin.request"})
                other_send.assert_not_awaited()
                await self.bridge._on_frame(other, request.copy())
                other_send.assert_awaited_once_with(reply)
                self.assertFalse(pending.done())
            finally:
                release.set()
                await pending
        self.send.assert_awaited_once_with(reply)
        other_send.assert_awaited_once_with(reply)

    async def test_only_requests_with_valid_ids_get_a_reply(self):
        await self.bridge._on_frame(self.conn, {"jsonrpc": "2.0", "method": "plugin.request", "params": {}})
        await self.bridge._on_frame(self.conn, {"jsonrpc": "2.0", "id": "probe-1", "result": {}})
        await self.bridge._on_frame(self.conn, {"jsonrpc": "2.0", "method": "plugin.request", "id": True})
        self.send.assert_not_awaited()

    async def test_event_with_an_id_still_reaches_its_handler(self):
        self.bridge.emit = mock.AsyncMock()
        await self.bridge._on_frame(self.conn, {
            "jsonrpc": "2.0", "method": "event", "id": "event-1", "params": {"type": "sessions.changed"},
        })
        self.bridge.emit.assert_awaited_once_with("elsewhere.update", "kami")
        self.send.assert_not_awaited()


class EventMapping(BridgeCase):
    def fixture_frames(self):
        return json.loads(FIXTURE.read_text(encoding="utf-8"))

    async def test_real_turn_maps_to_protocol_events(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            for ev in self.fixture_frames():
                c.push(ev["type"], ev["payload"], execution_generation=1)
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            ev = [e for e in s.events if e["event"] != "bot.status"]
            kinds = [e["event"] for e in ev]
            self.assertEqual(kinds[0], "turn.start")
            self.assertEqual(kinds[-1], "turn.end")
            self.assertEqual(kinds[-2], "message")
            self.assertEqual(kinds.count("turn.start"), 1)
            self.assertEqual(kinds.count("turn.end"), 1)
            self.assertTrue(all(e["bot"] == "kami" for e in ev))
            st = [e for e in ev if e["event"] == "status"]
            self.assertEqual([e["text"] for e in st], ["🧠 OMH — recalled 6 memories"])
            self.assertEqual(kinds.count("thinking"), 1)  # throttled to 1 per second
            ts = [e for e in ev if e["event"] == "tool.start"][0]
            self.assertEqual((ts["tool_id"], ts["name"], ts["detail"]), ("toolu_015CxWBfJRCfcovenJzxsdNd", "terminal", "echo omher-probe"))
            te = [e for e in ev if e["event"] == "tool.end"][0]
            self.assertEqual((te["tool_id"], te["name"], te["ok"], te["ms"]), ("toolu_015CxWBfJRCfcovenJzxsdNd", "terminal", True, 152))
            self.assertLess(kinds.index("tool.start"), kinds.index("tool.end"))
            deltas = "".join(e["text"] for e in ev if e["event"] == "delta")
            self.assertEqual(deltas, "\n\n`echo omher-probe` 실행 결과 `omher-probe`가 출력됐고 exit code는 0입니다.")
            msg = [e for e in ev if e["event"] == "message"][0]
            self.assertEqual(msg["text"], "`echo omher-probe` 실행 결과 `omher-probe`가 출력됐고 exit code는 0입니다.")
            self.assertEqual(msg["id"], "48182")
            self.assertEqual([e for e in ev if e["event"] == "turn.end"][0]["outcome"], "done")
            self.assertNotIn("skill", kinds)
            running = [(e["status"], e["running"]) for e in s.events if e["event"] == "bot.status"]
            self.assertEqual(running[-2:], [("online", True), ("online", False)])

    async def test_a_real_fan_out_becomes_subagent_events_clipped_with_no_thinking_text(self):
        """kami's Bot Chat, one real turn asking two subagents for `date +%F` and `uname -s` (gateway frames as
        recorded; the two `subagent.complete` frames came after the parent's turn ended and are rebuilt from the
        children's own task logs, `rebuilt_from_task_log`)."""
        frames = json.loads((HERE / "fixtures" / "real-subagent-turn.json").read_text(encoding="utf-8"))
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            for f in frames:
                c.push(f["type"], f["payload"], execution_generation=1)
            await s.until(lambda ev: sum(e["event"] == "subagent" and e.get("state") == "done" for e in ev) == 2)
            ev = [e for e in s.events if e["event"] != "bot.status"]
            sub = [e for e in ev if e["event"] == "subagent"]
            # every subagent.* frame but none dropped: 2 spawn, 2 start, 3 thinking, 1 tool, 2 complete
            self.assertEqual([e["state"] for e in sub], ["queued", "queued", "running", "running", "thinking", "thinking",
                                                        "running", "thinking", "done", "done"])
            self.assertEqual({e["id"] for e in sub}, {"sa-0-ab7aca17", "sa-1-0a3ce8a1"})
            self.assertEqual({(e["index"], e["count"]) for e in sub}, {(0, 2), (1, 2)})
            self.assertTrue(all(e["bot"] == "kami" and "session" not in e for e in sub))
            first = sub[0]
            self.assertEqual(set(first), {"event", "bot", "id", "index", "count", "goal", "model", "state"})
            self.assertEqual(first["model"], "claude-fable-5-2")
            started = [e for e in sub if e["state"] == "running" and "step" not in e]
            self.assertEqual({e["delegation"] for e in started}, {"deleg_40dc82e8"})
            # the goal, clipped: no frame's text runs past the caps
            self.assertTrue(all(len(e["goal"]) <= ob.SUBAGENT_GOAL for e in sub))
            self.assertTrue(first["goal"].startswith("Run the shell command `date +%F` in the terminal"))
            tool = next(e for e in sub if e.get("tool"))
            self.assertEqual((tool["id"], tool["tool"], tool["step"]), ("sa-1-0a3ce8a1", "terminal", "uname -s"))
            # thinking: the state only, never a text field
            self.assertTrue(all(set(e) & {"text", "step", "summary"} == set() for e in sub if e["state"] == "thinking"))
            done = {e["id"]: e for e in sub if e["state"] == "done"}
            self.assertEqual((done["sa-0-ab7aca17"]["summary"], done["sa-0-ab7aca17"]["seconds"]), ("2026-11-11", 8.8))
            self.assertEqual((done["sa-1-0a3ce8a1"]["summary"], done["sa-1-0a3ce8a1"]["seconds"]), ("Darwin", 6.1))
            # the parent's turn: one start, one end; the late subagent frames open no second turn
            kinds = [e["event"] for e in ev]
            self.assertEqual((kinds.count("turn.start"), kinds.count("turn.end")), (1, 1))
            self.assertLess(kinds.index("turn.end"), max(i for i, k in enumerate(kinds) if k == "subagent"))
            ts = next(e for e in ev if e["event"] == "tool.start")
            self.assertEqual(ts["name"], "delegate_task")
            self.assertLess(kinds.index("tool.start"), kinds.index("subagent"))

    def test_subagent_fields_clip_every_text_and_take_the_dag_mark_off_the_goal(self):
        long = "x" * 900
        f = ob.subagent_fields("subagent.start", {"subagent_id": "sa-0", "task_index": 0, "task_count": 3,
                                                  "goal": "[dag:docs-dark/contrast] Check the contrast " + long,
                                                  "delegation_id": "deleg_1", "model": "m" * 300})
        self.assertEqual(f["dag"], {"run": "docs-dark", "node": "contrast"})
        self.assertTrue(f["goal"].startswith("Check the contrast"))
        self.assertEqual((len(f["goal"]), len(f["model"])), (ob.SUBAGENT_GOAL, 80))
        t = ob.subagent_fields("subagent.tool", {"subagent_id": "sa-0", "tool_name": "terminal", "text": long})
        self.assertEqual(len(t["step"]), ob.SUBAGENT_STEP)
        for field in ("tool_preview", "text"):
            t = ob.subagent_fields("subagent.tool", {"subagent_id": "sa-0", "tool_name": "terminal",
                                                     field: "echo credential=sample\n  date"})
            self.assertEqual(t["step"], "echo credential=•••• date")
        c = ob.subagent_fields("subagent.complete", {"subagent_id": "sa-0", "status": "failed", "summary": long,
                                                     "duration_seconds": 12.345, "output_tail": [long]})
        self.assertEqual((c["state"], len(c["summary"]), c["seconds"]), ("failed", ob.SUBAGENT_SUMMARY, 12.3))
        self.assertNotIn("output_tail", c)
        th = ob.subagent_fields("subagent.thinking", {"subagent_id": "sa-0", "text": "my secret chain of thought"})
        self.assertNotIn("my secret", json.dumps(th))
        pr = ob.subagent_fields("subagent.progress", {"subagent_id": "sa-0", "text": "🔀 [1] read_file, terminal"})
        self.assertEqual(pr["step"], "[1] read_file, terminal")
        self.assertIsNone(ob.subagent_fields("subagent.text", {"subagent_id": "sa-0", "text": "tok"}))
        self.assertIsNone(ob.subagent_fields("subagent.start", {"goal": "no id"}))
        self.assertEqual(ob.subagent_fields("subagent.complete", {"subagent_id": "s", "status": "interrupted"})["state"],
                         "cancelled")

    async def test_subagent_events_of_another_session_are_not_forwarded(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            c.push("subagent.start", {"subagent_id": "sa-x", "goal": "elsewhere"}, sid="someone-else")
            c.push("subagent.start", {"subagent_id": "sa-y", "goal": "mine"})
            await s.until(lambda ev: any(e["event"] == "subagent" for e in ev))
            await asyncio.sleep(0.05)
            self.assertEqual([e["id"] for e in s.events if e["event"] == "subagent"], ["sa-y"])

    async def test_skill_view_also_emits_skill(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            c.push("tool.start", {"tool_id": "t1", "name": "skill_view", "context": "omh-plan", "args": {"name": "omh-plan"}})
            c.push("tool.start", {"tool_id": "t2", "name": "terminal", "context": "x" * 400})
            await s.until(lambda ev: sum(e["event"] == "tool.start" for e in ev) == 2)
            skills = [e for e in s.events if e["event"] == "skill"]
            self.assertEqual([e["name"] for e in skills], ["omh-plan"])
            details = [e["detail"] for e in s.events if e["event"] == "tool.start"]
            self.assertEqual(len(details[1]), 160)

    async def test_terminal_comment_command_and_fallback_are_masked_in_the_step(self):
        key = "password=hunter2"
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "x",
                                  "args": {"command": f"# Checking the environment with {key}\nuname -a && node -v"}})
            c.push("tool.start", {"tool_id": "t2", "name": "terminal", "context": "x", "args": {"command": "ls -la"}})
            c.push("tool.start", {"tool_id": "t3", "name": "terminal", "context": "x", "args": {"command": "#!/bin/sh\nls"}})
            c.push("tool.start", {"tool_id": "t4", "name": "read_file", "context": "x", "args": {"path": "# a.txt"}})
            c.push("tool.start", {"tool_id": "t5", "name": "terminal", "context": f"env {key}"})
            await s.until(lambda ev: sum(e["event"] == "tool.start" for e in ev) == 5)
            starts = [e for e in s.events if e["event"] == "tool.start"]
            self.assertEqual(starts[0]["label"], "Checking the environment with password=••••")
            self.assertNotIn("hunter2", starts[0]["label"])
            self.assertEqual(starts[0]["detail"], "# Checking the environment with password=•••• uname -a && node -v")
            self.assertEqual(starts[0]["detail"][starts[0]["command_at"]:], "uname -a && node -v")
            self.assertFalse(any("command_at" in start for start in starts[1:]))
            saved = ob._work_step("t1", {"name": "terminal", "arguments": {"command": "uname"}}, {})
            self.assertEqual(starts[0]["work_key"], saved["id"])
            self.assertNotEqual(starts[1]["work_key"], saved["id"])
            self.assertNotIn("hunter2", json.dumps(starts))
            self.assertEqual(starts[1]["detail"], "ls -la")
            self.assertEqual(starts[4]["detail"], "env password=••••")
            for e in starts[1:]:
                self.assertNotIn("label", e)

    async def test_older_peer_terminal_previews_are_masked_and_bounded_again(self):
        async with self.connected(Env()) as (env, s):
            await s.req("hello")
            link = ob.PeerLink("mac", "Mac", "remote", "")
            link.threads["kami"] = {"thread-1"}
            event = {"event": "tool.start", "bot": "kami", "session": "thread-1", "name": "terminal"}
            await env.bridge._peer_event(link, {
                **event, "tool_id": "t1", "label": "Run password=hunter2\n" + "x" * 100,
                "detail": "echo api_key=sample\n" + "y" * 300, "context": "secret=ignored",
                "args": {"command": "token=ignored"},
            })
            await env.bridge._peer_event(link, {**event, "tool_id": "t2", "label": [], "detail": {"bad": "data"}})
            await s.until(lambda ev: sum(e["event"] == "tool.start" for e in ev) == 2)
            first, second = [e for e in s.events if e["event"] == "tool.start"]
            self.assertEqual(first, {**event, "bot": "mac:kami", "tool_id": "t1",
                                     "label": ("Run password=•••• " + "x" * 100)[:59] + "…",
                                     "detail": ("echo api_key=•••• " + "y" * 300)[:159] + "…"})
            self.assertEqual(second, {**event, "bot": "mac:kami", "tool_id": "t2", "detail": ""})
            await env.bridge._peer_event(link, {"event": "subagent", "bot": "kami", "id": "sa-0",
                                                "tool": "terminal", "step": "env token=example " + "z" * 200})
            await s.until(lambda ev: any(e["event"] == "subagent" for e in ev))
            child = next(e for e in s.events if e["event"] == "subagent")
            self.assertEqual(child["step"], ("env token=•••• " + "z" * 200)[:119] + "…")

    async def test_interrupted_and_error_outcomes(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            c.push("message.start")
            c.push("message.complete", {"text": "", "status": "interrupted"})
            c.push("message.start")
            c.push("message.complete", {"text": "", "status": "error", "error": "boom"})
            await s.until(lambda ev: sum(e["event"] == "turn.end" for e in ev) == 2)
            ends = [e for e in s.events if e["event"] == "turn.end"]
            self.assertEqual([e["outcome"] for e in ends], ["interrupted", "error"])
            self.assertEqual(ends[1]["error"], "boom")
            self.assertNotIn("message", s.kinds())  # empty text -> no message event

    async def test_events_of_other_sessions_are_dropped(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            for sid in ("20261108_235229_aaaf70c4", "some-slack-runtime"):
                c.push("message.start", sid=sid)
                c.push("tool.start", {"tool_id": "x", "name": "terminal", "context": "leak"}, sid=sid)
                c.push("message.delta", {"text": "leak"}, sid=sid)
                c.push("message.complete", {"text": "leak"}, sid=sid)
            c.push("message.start")  # a sentinel from the main chat
            c.push("message.delta", {"text": "mine"})
            await s.until(lambda ev: any(e["event"] == "delta" for e in ev))
            self.assertEqual([e["text"] for e in s.events if e["event"] == "delta"], ["mine"])
            self.assertNotIn("tool.start", s.kinds())
            self.assertNotIn("message", s.kinds())
            self.assertEqual(s.kinds().count("turn.start"), 1)
            self.assertIn("elsewhere.update", s.kinds())  # another session moving only refreshes the elsewhere list

    async def test_gateway_loss_turns_the_bot_offline_and_ends_the_turn(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            c.push("message.start")
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            c.events.put_nowait(GatewayClientError("Gateway disconnected; turn outcome is unknown."))
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            end = [e for e in s.events if e["event"] == "turn.end"][0]
            self.assertEqual(end["outcome"], "error")
            last = [e for e in s.events if e["event"] == "bot.status"][-1]
            self.assertEqual((last["status"], last["running"]), ("offline", False))
            self.assertEqual((await s.req("chat.send", bot="kami", text="x"))["error"]["code"], "bot_offline")


class ExternalRestart(BridgeCase):
    """A gateway that went away without omher restarting it (`hermes update` pausing it, a crash and relaunch, a
    `hermes gateway restart` from a terminal): the bot comes back by itself and its open chats re-read
    (`bot.restarted`), as after omher's own restart. Only Hermes' discovery is asked while it is away; nothing is
    started (BOUNDARY rule 39)."""

    @staticmethod
    def restarted(s: Session, bot: str) -> list[dict]:
        return [e for e in s.events if e["event"] == "bot.restarted" and e["bot"] == bot]

    async def test_an_update_paused_gateway_reattaches_every_bot_once_it_is_ready_again(self):
        with mock.patch.object(ob, "RECOVER_POLL", (0.01, 0.02)):
            async with self.kami_chat(Env(("kami",))) as (env, s):
                await s.req("chat.open", bot="default")  # the other row: never selected again after the update
                for name in ("kami", "default"):
                    env.clients[name].events.put_nowait(GatewayClientError("Gateway disconnected"))
                await s.until(lambda ev: sum(e["event"] == "bot.status" and e["status"] == "offline" for e in ev) >= 2)
                # draining for the update: discovery is asked, nothing is dialled or started
                await s.until(lambda ev: env.probes.count("kami") >= 3 and env.probes.count("default") >= 3)
                self.assertEqual((env.connects.count("kami"), env.connects.count("default")), (1, 1))
                env.ready = {"kami", "default"}
                await s.until(lambda ev: self.restarted(s, "kami") and self.restarted(s, "default"))
                for name in ("kami", "default"):
                    self.assertEqual([e["ok"] for e in self.restarted(s, name)], [True])
                    last = [e for e in s.events if e["event"] == "bot.status" and e["bot"] == name][-1]
                    self.assertEqual(last["status"], "online")
                    self.assertEqual(env.connects.count(name), 2)
                # the open chat reads its history again from the same Bot Chat
                r = await s.req("chat.open", bot="kami")
                self.assertEqual([m["text"] for m in r["result"]["messages"]], ["hi", "hello"])
                await asyncio.sleep(0.1)
                self.assertEqual(len(self.restarted(s, "kami")), 1)  # once back, it stops looking

    async def test_a_chat_first_opened_while_draining_is_reread_when_the_bot_answers_again(self):
        """The observed run: the chat was opened while the gateway drained for the update, then the person's next
        message reconnected the bot. That reconnect says so, so the chat re-reads and drops its stale error."""
        now = [1000.0]
        async with Env(("kami",), fail=("kami",)) as env:
            env.bridge.clock = lambda: now[0]
            s = await self.open(env)
            r = await s.req("chat.open", bot="kami")
            self.assertEqual(r["error"]["code"], "bot_offline")
            env.fail.clear()
            now[0] += ob.OFFLINE_COOLDOWN + 1
            self.assertTrue((await s.req("chat.send", bot="kami", text="after the update"))["ok"])
            await s.until(lambda ev: self.restarted(s, "kami"))
            self.assertEqual([e["ok"] for e in self.restarted(s, "kami")], [True])

    async def test_a_bot_that_stays_away_is_only_looked_for(self):
        with mock.patch.object(ob, "RECOVER_POLL", (0.01, 0.02)):
            async with self.connected(Env(("kami",), fail=("kami",))) as (env, s):
                self.assertEqual((await s.req("chat.open", bot="kami"))["error"]["code"], "bot_offline")
                await s.until(lambda ev: env.probes.count("kami") >= 5)
                self.assertEqual(env.connects.count("kami"), 1)  # only the person's own open dialled it
                self.assertEqual(self.restarted(s, "kami"), [])

    async def test_omhers_own_restart_is_announced_once(self):
        with mock.patch.object(ob, "RECOVER_POLL", (0.01, 0.02)):
            async with Env(("kami",)) as env:
                env.ready = {"kami", "default"}
                s = await self.open(env)
                await s.req("chat.open", bot="kami")
                env.clients["kami"].events.put_nowait(GatewayClientError("Gateway disconnected"))
                await s.until(lambda ev: self.restarted(s, "kami"))
                env.bridge._reattaching.add("kami")  # as `bots.restart` does before it runs Hermes' restart
                env.clients["kami"].events.put_nowait(GatewayClientError("Gateway disconnected"))
                await s.until(lambda ev: sum(e["event"] == "bot.status" and e["bot"] == "kami"
                                             and e["status"] == "offline" for e in ev) >= 2)
                await asyncio.sleep(0.1)
                self.assertEqual(len(self.restarted(s, "kami")), 1)  # the restart's own reattach says it, not this
                with mock.patch.object(ob, "RESTART_POLL", 0.01):
                    await env.bridge._reattach(["kami"])
                await s.until(lambda ev: len(self.restarted(s, "kami")) >= 2)
                self.assertEqual([e["ok"] for e in self.restarted(s, "kami")], [True, True])
                await asyncio.sleep(0.1)
                self.assertEqual(len(self.restarted(s, "kami")), 2)


class ExternalRestartReview(BridgeCase):
    """Review of the first cut (#3055): the reattach must not make a second Bot Chat, must never dial in a way that
    can start a gateway, and must not cut short omher's own Restart."""

    @staticmethod
    def restarted(s: Session, bot: str) -> list[dict]:
        return [e for e in s.events if e["event"] == "bot.restarted" and e["bot"] == bot]

    async def test_a_send_and_the_apps_reread_after_a_reconnect_make_one_bot_chat(self):
        """The person's message reconnects a bot that has no Bot Chat yet, and the app answers the reconnect with
        chat.open: both look for the Bot Chat at once. Only one may create it, and both use the same main id."""
        now = [1000.0]
        async with Env(("kami",), fail=("kami",), bot_chat=False, keeps_created=True,
                       slow=("session.list", "session.create")) as env:
            env.bridge.clock = lambda: now[0]
            s = await self.open(env)
            self.assertEqual((await s.req("chat.open", bot="kami"))["error"]["code"], "bot_offline")
            env.fail.clear()
            now[0] += ob.OFFLINE_COOLDOWN + 1
            sent, opened = await asyncio.gather(s.req("chat.send", bot="kami", text="after the update"),
                                                s.req("chat.open", bot="kami"))
            self.assertTrue(sent["ok"], sent)
            self.assertTrue(opened["ok"], opened)
            c = env.clients["kami"]
            mains = [p for p in c.find("session.create") if not p.get("cwd")]
            self.assertEqual(len(mains), 1, "two Bot Chats were made")
            submit = c.find("prompt.submit")
            self.assertEqual([p["session_id"] for p in submit], [opened["result"]["session_id"]])
            self.assertEqual(env.bridge.conns["kami"].main_ids, {MAIN_RUNTIME, MAIN_STORED})

    async def test_recovery_dials_only_the_owner_discovery_found(self):
        with mock.patch.object(ob, "RECOVER_POLL", (0.01, 0.02)):
            async with self.kami_chat(Env(("kami",))) as (env, s):
                env.clients["kami"].events.put_nowait(GatewayClientError("Gateway disconnected"))
                await s.until(lambda ev: env.probes.count("kami") >= 2)
                env.ready = {"kami"}
                await s.until(lambda ev: self.restarted(s, "kami"))
                # the person's open may start a gateway (None); the reattach only dials the discovered owner
                self.assertEqual(env.endpoints, [None, "endpoint-kami"])

    async def test_recovery_through_hermes_never_reaches_a_starting_dial(self):
        """The real `_default_probe` and `_default_connect` against stand-ins for Hermes' modules: recovery dials
        `connect_gateway(endpoint=<discovered>)`, which never starts a gateway; on a Hermes whose
        connect_gateway takes no endpoint it stops looking instead of dialling the way that starts one; and while an
        update holds the install (Hermes' `_update_fenced`) a ready gateway is not dialled."""
        import contextlib as cl
        for case in ("endpoint", "no endpoint", "update fence"):
            with self.subTest(case=case):
                has_endpoint = case != "no endpoint"
                fence: list = []
                dials: list = []
                ensured: list = []

                @cl.asynccontextmanager
                async def with_endpoint(endpoint=None, subject=None):
                    dials.append(endpoint)
                    if endpoint is None:
                        ensured.append(os.environ.get("HERMES_HOME"))  # ensure_gateway_runtime: may start one
                    yield FakeClient("kami")

                @cl.asynccontextmanager
                async def without_endpoint():
                    dials.append(None)
                    ensured.append(os.environ.get("HERMES_HOME"))
                    yield FakeClient("kami")

                class Found:
                    state, endpoint = "ready", "owner-endpoint"
                client_mod = types.ModuleType("hermes_cli.gateway_client")
                client_mod.connect_gateway = with_endpoint if has_endpoint else without_endpoint
                runtime_mod = types.ModuleType("hermes_cli.gateway_runtime")
                runtime_mod.discover_gateway_endpoint = lambda home, **kw: Found()
                if case == "update fence":
                    def update_fenced(homes):
                        fence.append(sorted(str(h) for h in homes))
                        return True
                    runtime_mod._update_fenced = update_fenced
                pkg = types.ModuleType("hermes_cli")
                pkg.gateway_client, pkg.gateway_runtime = client_mod, runtime_mod
                fakes = {"hermes_cli": pkg, "hermes_cli.gateway_client": client_mod,
                         "hermes_cli.gateway_runtime": runtime_mod}
                with mock.patch.dict(sys.modules, fakes), mock.patch.object(ob, "RECOVER_POLL", (0.01, 0.02)), \
                        mock.patch.dict(os.environ, {}):
                    env = Env(("kami",))
                    env.bridge = ob.Bridge(token=TOKEN, hermes_home=env.home, poll_s=3600,
                                           omher_home=env.home / ".omher")
                    async with env:
                        conn = env.bridge.conns["kami"] = ob.Conn(env.bridge._bot("kami"))
                        env.bridge._lost(conn)  # its gateway went away
                        for _ in range(50):
                            await asyncio.sleep(0.01)
                        if case == "endpoint":
                            self.assertTrue(conn.connected)
                            self.assertEqual(dials, ["owner-endpoint"])
                        elif case == "update fence":
                            self.assertFalse(conn.connected)
                            self.assertEqual(dials, [])
                            # the profile's own home and the Hermes root, where `hermes update` puts its marker
                            self.assertEqual(fence[0], sorted([str(env.home / "profiles" / "kami"), str(env.home)]))
                            self.assertIn("kami", env.bridge._recovering)  # it keeps looking until the update ends
                        else:
                            self.assertFalse(conn.connected)
                            self.assertEqual(dials, [])
                            self.assertNotIn("kami", env.bridge._recovering)  # it stopped looking
                        self.assertEqual(ensured, [])

    async def test_a_request_during_omhers_own_restart_does_not_say_restarted(self):
        with mock.patch.object(ob, "RECOVER_POLL", (0.01, 0.02)), mock.patch.object(ob, "RESTART_POLL", 0.05):
            async with self.kami_chat(Env(("kami",))) as (env, s):
                env.bridge._reattaching.add("kami")  # as `bots.restart` does before it runs Hermes' restart
                env.clients["kami"].events.put_nowait(GatewayClientError("Gateway disconnected"))
                await s.until(lambda ev: any(e["event"] == "bot.status" and e["status"] == "offline" for e in ev))
                env.bridge.conns["kami"].failed_at = 0.0  # past the cooldown
                # a poll or a list read attaches the bot while Hermes' restart still runs
                self.assertTrue((await s.req("models.options", bot="kami"))["ok"])
                await asyncio.sleep(0.05)
                self.assertEqual(self.restarted(s, "kami"), [])
                await env.bridge._reattach(["kami"])
                await s.until(lambda ev: self.restarted(s, "kami"))
                await asyncio.sleep(0.1)
                self.assertEqual([e["ok"] for e in self.restarted(s, "kami")], [True])

    async def test_a_second_loss_is_looked_for_from_the_short_wait_again(self):
        with mock.patch.object(ob, "RECOVER_POLL", (0.004, 60.0)):
            async with self.kami_chat(Env(("kami",))) as (env, s):
                env.clients["kami"].events.put_nowait(GatewayClientError("Gateway disconnected"))
                # a long outage: after 9 looks the next wait is 0.004 * 2**9 s, about 2 s, and the one after that,
                # which a look that went on after the bot came back would sleep first, is about 4 s
                await s.until(lambda ev: env.probes.count("kami") >= 9, timeout=10.0)
                env.ready = {"kami"}
                await s.until(lambda ev: self.restarted(s, "kami"), timeout=10.0)
                # back: the look ends at once (well inside the ~4 s it would otherwise sleep)
                await s.until(lambda ev: "kami" not in env.bridge._recovering, timeout=2.0)
                env.clients["kami"].events.put_nowait(GatewayClientError("Gateway disconnected"))
                # the next loss is a new look from the short wait
                await s.until(lambda ev: len(self.restarted(s, "kami")) >= 2, timeout=2.0)

    async def test_a_restart_that_begins_while_discovery_answers_keeps_the_bot(self):
        """`_recover` looks at `_reattaching` again once discovery has answered: a Restart pressed meanwhile attaches
        the bot itself."""
        with mock.patch.object(ob, "RECOVER_POLL", (0.01, 0.02)):
            async with self.kami_chat(Env(("kami",))) as (env, s):
                env.ready = {"kami"}
                env.on_probe = lambda name: env.bridge._reattaching.add(name)
                env.clients["kami"].events.put_nowait(GatewayClientError("Gateway disconnected"))
                await s.until(lambda ev: env.probes.count("kami") >= 1)
                await asyncio.sleep(0.2)
                self.assertEqual(env.connects.count("kami"), 1)  # the look did not attach it
                self.assertEqual(self.restarted(s, "kami"), [])

    async def test_a_restart_that_does_not_say_ok_still_announces_a_bot_a_request_attached(self):
        """Bot offline, its chat's open failed; the person presses Start; while Hermes' restart runs a request
        attaches the bot (so `bot.restarted` waits for the restart); then the restart fails, is refused or raises, so
        no `_reattach` runs. The bot is attached, so the chat must still hear it and re-read."""
        for how in ("failed", "refused", "raises"):
            with self.subTest(how=how):
                async with self.connected(Env(("kami",), fail=("kami",))) as (env, s):
                    self.assertEqual((await s.req("chat.open", bot="kami"))["error"]["code"], "bot_offline")
                    env.fail.clear()
                    env.bridge.conns["kami"].failed_at = 0.0
                    started = asyncio.Event()
                    go = __import__("threading").Event()
                    loop = asyncio.get_running_loop()

                    def restart(*a, **kw):  # Hermes' restart, still running while the request below attaches
                        loop.call_soon_threadsafe(started.set)
                        go.wait(5)
                        if how == "raises":
                            raise RuntimeError("restart command broke")
                        return {"outcome": how, "line": "Hermes said no", **({"work": []} if how == "refused" else {})}
                    with mock.patch.object(ob, "run_hermes_restart", restart), \
                            mock.patch.object(ob, "hermes_path", lambda *a, **k: "/stub/hermes"):
                        pressed = asyncio.ensure_future(s.req("bots.restart", bot="kami"))
                        await asyncio.wait_for(started.wait(), 5)
                        self.assertTrue((await s.req("models.options", bot="kami"))["ok"])
                        self.assertEqual(self.restarted(s, "kami"), [])  # the restart says it, not this request
                        go.set()
                        r = await pressed
                    self.assertNotEqual((r.get("result") or {}).get("outcome"), "ok")
                    await s.until(lambda ev: self.restarted(s, "kami"))
                    await asyncio.sleep(0.05)
                    self.assertEqual([e["ok"] for e in self.restarted(s, "kami")], [True])
                    conn = env.bridge.conns["kami"]
                    self.assertEqual((conn.connected, conn.lost), (True, False))
                    self.assertEqual(env.bridge._reattaching, set())


class NeedsYou(BridgeCase):
    """Asks raised while omher looks elsewhere: an interview (one clarify request with several questions),
    expiry when the gateway stops waiting, and the clarify_batch flag on submit only when the gateway offers it."""

    QUESTIONS = [{"qid": "q1", "question": "Who reads it?", "choices": ["Users", "Devs"], "multi_select": False},
                 {"qid": "q2", "question": "Sections?", "choices": ["Fixes", "Thanks"], "multi_select": True},
                 {"qid": "q3", "question": "Leave anything out?", "choices": None, "multi_select": False}]

    def ask(self, c, rid="srq-abc123", sid=MAIN_RUNTIME, questions=None, **extra):
        c.events.put_nowait({"jsonrpc": "2.0", "id": rid, "method": "clarify",
                             "params": {"session_id": sid, "questions": questions or self.QUESTIONS, **extra}})

    async def test_batch_clarify_is_one_interview_answered_by_locking_each_question(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            self.ask(c, rid="srq-foreign", sid="20261108_235229_aaaf70c4")  # another session's ask: not ours
            self.ask(c)
            await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
            asks = [e for e in s.events if e["event"] == "clarify.request"]
            self.assertEqual(len(asks), 1)
            self.assertEqual(asks[0]["request_id"], "srq-abc123")
            self.assertEqual(asks[0]["question"], "Who reads it?")
            self.assertEqual([q["qid"] for q in asks[0]["questions"]], ["q1", "q2", "q3"])
            self.assertTrue(asks[0]["questions"][1]["multi_select"])
            self.assertNotIn("choices", asks[0]["questions"][2])
            r = await s.req("clarify.respond", bot="kami", request_id="srq-abc123",
                            answers={"q1": "Users", "q2": None, "q3": "the beta"})
            self.assertTrue(r["ok"], r)
            self.assertEqual(c.find("clarify.lock"), [
                {"request_id": "srq-abc123", "question_id": "q1", "answer": "Users"},
                {"request_id": "srq-abc123", "question_id": "q2", "answer": None},
                {"request_id": "srq-abc123", "question_id": "q3", "answer": "the beta"}])
            self.assertEqual(c.find("clarify.respond"), [])
            bad = await s.req("clarify.respond", bot="kami", request_id="x", answers={"q1": 3})
            self.assertEqual(bad["error"]["code"], "bad_request")

    async def test_an_answer_hermes_no_longer_waits_for_is_refused_and_closes_the_card(self):
        # Hermes 1.0.6 answers a lock after the wait's end with {"status": "expired"}, as a result
        for cancel_first in (False, True):
            async with self.kami_chat(Env(answers={"clarify.lock": {"status": "expired"}})) as (env, s):
                c = env.clients["kami"]
                self.ask(c)
                await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
                if cancel_first:
                    def lock(_params, conn=env.bridge.conns["kami"]):
                        conn.batches.pop("srq-abc123")  # its request.cancel was read while the lock was out
                        return {"status": "expired"}
                    c.answers["clarify.lock"] = lock
                r = await s.req("clarify.respond", bot="kami", request_id="srq-abc123", answers={"q1": "Users"})
                self.assertEqual(r["error"]["code"], "already_resolved")
                self.assertEqual(len(c.find("clarify.lock")), 1)  # nothing is sent after the first refusal
                self.assertEqual([e["reason"] for e in s.events if e["event"] == "prompt.expired"],
                                 [] if cancel_first else ["cancelled"])

    async def interview(self, env, config=None, **ask):
        if config is not None:
            (env.home / "profiles" / "kami" / "config.yaml").write_text(config)
        s = await self.open(env)
        await s.req("chat.open", bot="kami")
        self.ask(env.clients["kami"], **ask)
        await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
        return s, env.clients["kami"]

    async def save(self, s, *, question_id, rev=None, **p):
        """clarify.save as a page sends it: with the newest revision it was told of, unless the test names one."""
        if rev is None:
            rev = max([e["rev"] for e in s.events if e["event"] == "clarify.saved" and e["question_id"] == question_id]
                      + [e.get("revs", {}).get(question_id, 0) for e in s.events if e["event"] == "clarify.request"] + [0])
        return await s.req("clarify.save", bot="kami", question_id=question_id, rev=rev, **p)

    @staticmethod
    def locks(c):
        return [(p["question_id"], p["answer"]) for p in c.find("clarify.lock")]

    async def test_picks_are_saved_one_by_one_and_never_submit_the_set(self):
        async with Env() as env:
            t = [1000.0]
            env.bridge.clock = lambda: t[0]
            s, c = await self.interview(env, "agent:\n  clarify_timeout: 300\n")
            card = [e for e in s.events if e["event"] == "clarify.request"][0]
            self.assertEqual((card["left_s"], card["saves"], card.get("answers")), (300.0, "timeout", None))

            async def save(qid, answer, rid="srq-abc123"):
                return await self.save(s, request_id=rid, question_id=qid, answer=answer)
            for qid, answer in (("q1", "Users"), ("q1", "Devs"), ("q3", None), ("q2", '["Fixes"]'), ("q3", "the beta")):
                self.assertTrue((await save(qid, answer))["ok"])
            # a changed pick is locked again; the last open question stays here, as its lock would submit
            self.assertEqual(self.locks(c), [("q1", "Users"), ("q1", "Devs"), ("q2", '["Fixes"]')])
            for bad, code in ((("q9", "x"), "bad_request"), (("q1", 3), "bad_request"), (("q1", "x", "srq-other"), "already_resolved")):
                self.assertEqual((await save(*bad))["error"]["code"], code)
            # the chat is read again (a reload): every pick is back, with the time that is really left
            c.answers["session.resume"] = lambda p: {"session_id": MAIN_RUNTIME, "messages": [], "open_requests": [
                {"id": "srq-abc123", "method": "clarify", "params": {"session_id": MAIN_RUNTIME, "questions": self.QUESTIONS,
                                                                     "answers": {"q1": "Devs", "q2": '["Fixes"]'}}}]}
            t[0] += 60
            s.events.clear()
            await s.req("chat.open", bot="kami")
            await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
            card = [e for e in s.events if e["event"] == "clarify.request"][0]
            self.assertEqual(card["answers"], {"q1": "Devs", "q2": '["Fixes"]', "q3": "the beta"})
            self.assertEqual((card["left_s"], card["saves"]), (240.0, "timeout"))
            # Submit locks what is new or changed, the open question last
            r = await s.req("clarify.respond", bot="kami", request_id="srq-abc123",
                            answers={"q1": "Devs", "q2": None, "q3": "the beta"})
            self.assertTrue(r["ok"], r)
            self.assertEqual(self.locks(c)[3:], [("q2", None), ("q3", "the beta")])
            self.assertEqual(env.bridge._interviews, {})

    async def test_submit_sends_the_open_question_last_wherever_it_stands(self):
        async with Env() as env:
            s, c = await self.interview(env)
            for qid, answer in (("q2", '["Fixes"]'), ("q3", "the beta")):
                await self.save(s, request_id="srq-abc123", question_id=qid, answer=answer)
            r = await s.req("clarify.respond", bot="kami", request_id="srq-abc123",
                            answers={"q1": "Users", "q2": '["Fixes"]', "q3": "changed"})
            self.assertTrue(r["ok"], r)
            # q1 first would have ended the ask before the change to q3 arrived
            self.assertEqual(self.locks(c)[2:], [("q3", "changed"), ("q1", "Users")])

    async def test_the_last_pick_goes_to_the_bot_just_before_time_runs_out(self):
        for picked, want in (({"q1": "Users", "q2": '["Fixes"]', "q3": "the beta"},
                              [("q1", "Users"), ("q2", '["Fixes"]'), ("q3", "the beta")]),
                             ({"q1": "Users"}, [("q1", "Users")]), ({}, [])):
            async with Env() as env:
                with mock.patch.object(ob, "INTERVIEW_LEAD", 0.6):
                    s, c = await self.interview(env, "clarify:\n  timeout: 1\nagent:\n  clarify_timeout: 300\n")
                    for qid, answer in picked.items():
                        self.assertTrue((await self.save(s, request_id="srq-abc123", question_id=qid, answer=answer))["ok"])
                    await asyncio.sleep(0.7)
                    self.assertEqual(self.locks(c), want)
                    # that lock was a Submit: the card is answered, with what went, and nothing is left to send again
                    self.assertEqual([(e["reason"], e.get("answers")) for e in s.events if e["event"] == "prompt.expired"],
                                     [("resolved", picked)] if len(want) == 3 else [])

    async def test_a_set_the_bridge_hands_over_says_what_went_a_skipped_question_too(self):
        for cancel_first in (False, True):
            with self.subTest(cancel_first=cancel_first):
                async with Env() as env:
                    with mock.patch.object(ob, "INTERVIEW_LEAD", 0.6):
                        s, c = await self.interview(env, "clarify:\n  timeout: 1\n")
                        for qid, answer in (("q1", "Users"), ("q2", '["Fixes"]'), ("q2", None), ("q3", "the beta")):
                            await self.save(s, request_id="srq-abc123", question_id=qid, answer=answer)
                        if cancel_first:  # Hermes' request.cancel is read before the reply to the lock
                            call = env.bridge._call

                            async def slow(conn, method, **params):
                                got = await call(conn, method, **params)
                                if method == "clarify.lock":
                                    c.events.put_nowait({"jsonrpc": "2.0", "method": "event", "params": {
                                        "type": "request.cancel", "session_id": MAIN_RUNTIME, "payload": {"id": "srq-abc123", "reason": "resolved"}}})
                                    await asyncio.sleep(0.05)
                                return got
                            env.bridge._call = slow
                        await asyncio.sleep(0.8)
                    self.assertEqual([(e["reason"], e.get("answers")) for e in s.events if e["event"] == "prompt.expired"],
                                     [("resolved", {"q1": "Users", "q2": None, "q3": "the beta"})])
                    self.assertEqual(env.bridge._interviews, {})

    async def test_an_older_pick_never_replaces_a_newer_one_of_another_page(self):
        async with Env() as env:
            a, c = await self.interview(env, "clarify:\n  timeout: 300\n")
            b = await self.open(env)
            await b.req("chat.open", bot="kami")
            to = {"bot": "kami", "request_id": "srq-abc123"}
            for qid, answer in (("q1", "Users"), ("q2", '["Fixes"]')):
                self.assertEqual((await a.req("clarify.save", **to, question_id=qid, answer=answer, rev=0))["result"], {"saved": True, "rev": 1})
            await b.until(lambda ev: sum(e["event"] == "clarify.saved" for e in ev) == 2)  # the other page is told
            for qid, answer in (("q1", "Devs"), ("q2", None)):
                self.assertEqual((await b.req("clarify.save", **to, question_id=qid, answer=answer, rev=1))["result"], {"saved": True, "rev": 2})
            n = len(self.locks(c))
            # the first page slept through that and sends what it still shows: refused, and told what is newer
            for qid, old, new in (("q1", "Users", "Devs"), ("q2", '["Fixes"]', None)):
                r = await a.req("clarify.save", **to, question_id=qid, answer=old, rev=1)
                self.assertEqual(r["result"], {"saved": False, "rev": 2, "answer": new})
            self.assertEqual(len(self.locks(c)), n)
            self.assertEqual((await a.req("clarify.save", **to, question_id="q1", answer="x"))["error"]["code"], "bad_request")
            b.events.clear()
            self.replay(c, {"q1": "Devs"})
            await b.req("chat.open", bot="kami")
            await b.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
            card = [e for e in b.events if e["event"] == "clarify.request"][0]
            self.assertEqual((card["answers"], card["revs"]), ({"q1": "Devs"}, {"q1": 2, "q2": 2}))

    async def test_a_timeout_says_what_the_bot_got(self):
        async with Env() as env:
            s, c = await self.interview(env, "clarify:\n  timeout: 300\n")
            for qid, answer in (("q1", "Users"), ("q2", '["Fixes"]'), ("q2", None)):
                await self.save(s, request_id="srq-abc123", question_id=qid, answer=answer)
            c.push("request.cancel", {"id": "srq-abc123", "reason": "timeout"})
            await s.until(lambda ev: any(e["event"] == "prompt.expired" for e in ev))
            end = [e for e in s.events if e["event"] == "prompt.expired"][0]
            self.assertEqual((end["reason"], end["got"], end.get("answers")), ("timeout", {"q1": "Users"}, None))

    async def test_a_last_pick_hermes_no_longer_takes_is_a_timeout(self):
        async with Env() as env:
            with mock.patch.object(ob, "INTERVIEW_LEAD", 0.6):
                s, c = await self.interview(env, "clarify:\n  timeout: 1\n", questions=self.QUESTIONS[2:])
                await self.save(s, request_id="srq-abc123", question_id="q3", answer="the beta")
                c.answers["clarify.lock"] = {"status": "expired"}
                await asyncio.sleep(0.7)
            self.assertEqual([(e["reason"], e.get("answers")) for e in s.events if e["event"] == "prompt.expired"], [("timeout", None)])

    async def test_a_timer_that_wakes_before_its_time_still_ends_the_wait(self):
        """asyncio may wake a timer up to one clock step early (16 ms on Windows). Here the clock stands still, so it
        never says that the time is up."""
        for expired in (True, False):
            with self.subTest(expired=expired):
                async with Env() as env:
                    env.bridge.clock = lambda: 1000.0
                    with mock.patch.object(ob, "INTERVIEW_LEAD", 0.6):
                        s, c = await self.interview(env, "clarify:\n  timeout: 1\n", questions=self.QUESTIONS[2:])
                        if expired:  # the pick was there, and Hermes takes it no longer
                            c.answers["clarify.lock"] = {"status": "expired"}
                            await self.save(s, request_id="srq-abc123", question_id="q3", answer="the beta")
                            self.assertEqual(self.locks(c), [])
                        await asyncio.sleep(0.7)
                        if not expired:  # a pick made after the hand-over: no timer is left to take it along
                            self.assertEqual(self.locks(c), [])
                            await self.save(s, request_id="srq-abc123", question_id="q3", answer="the beta")
                    self.assertEqual(self.locks(c), [("q3", "the beta")])
                    self.assertEqual([(e["reason"], e.get("answers")) for e in s.events if e["event"] == "prompt.expired"],
                                     [("timeout", None)] if expired else [("resolved", {"q3": "the beta"})])

    def replay(self, c, answers, questions=None):
        """The next read of the main chat hands the ask over again, as Hermes does."""
        c.answers["session.resume"] = lambda p: {"session_id": MAIN_RUNTIME, "messages": [], "open_requests": [
            {"id": "srq-abc123", "method": "clarify", "params": {"session_id": MAIN_RUNTIME, "questions": questions or self.QUESTIONS, "answers": answers}}]}

    async def test_an_ask_from_before_this_bridge_promises_nothing_and_holds_the_picks(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            self.replay(c, {"q1": "Devs"})
            await s.req("chat.open", bot="kami")
            await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
            card = [e for e in s.events if e["event"] == "clarify.request"][0]
            self.assertEqual((card.get("left_s"), card["saves"], card["answers"]), (None, "submit", {"q1": "Devs"}))
            for qid, answer in (("q2", '["Fixes"]'), ("q3", "the beta"), ("q1", "Users")):
                self.assertTrue((await self.save(s, request_id="srq-abc123", question_id=qid, answer=answer))["ok"])
            # only the one Hermes has already is brought up to date: it would hand over the old pick
            self.assertEqual(self.locks(c), [("q1", "Users")])

    async def test_a_question_that_asks_for_a_secret_is_not_kept(self):
        async with Env() as env:
            asks = [self.QUESTIONS[0], {"qid": "q2", "question": "What is the API key?", "choices": None}]
            s, c = await self.interview(env, "clarify:\n  timeout: 300\n", questions=asks)
            r = await self.save(s, request_id="srq-abc123", question_id="q2", answer="made-up")
            self.assertEqual(r["error"]["code"], "bad_request")
            self.assertNotIn("made-up", json.dumps(r))
            iv = env.bridge._interviews[("kami", "srq-abc123")]
            self.assertEqual((iv.held, iv.locked, self.locks(c)), ({}, {}, []))

    def test_the_bridge_and_the_page_know_a_secret_by_the_same_words(self):
        cards = Path(ob.__file__).parents[1] / "src" / "chat" / "cards"
        words = json.loads((cards / "secretWords.json").read_text(encoding="utf-8"))
        self.assertEqual(words, {"any_case": list(ob.SECRET_WORDS), "exact_case": list(ob.SECRET_NAMES)})
        for q, want in json.loads((cards / "secretWords.cases.json").read_text(encoding="utf-8")).items():
            self.assertEqual(ob.asks_secret(q), want, q)

    async def test_picks_go_with_their_ask(self):
        for how in ("drop", "turn", "cancel"):
            with self.subTest(how=how):
                async with Env() as env:
                    s, c = await self.interview(env, "clarify:\n  timeout: 300\n", questions=self.QUESTIONS[2:])
                    await self.save(s, request_id="srq-abc123", question_id="q3", answer="the beta")
                    iv, conn = env.bridge._interviews[("kami", "srq-abc123")], env.bridge.conns["kami"]
                    self.assertEqual(iv.held, {"q3": "the beta"})
                    if how == "drop":
                        await env.bridge._drop(conn)
                    elif how == "turn":
                        await env.bridge._end_turn(conn, "done")
                    else:
                        c.push("request.cancel", {"id": "srq-abc123", "reason": "cancelled"})
                        await s.until(lambda ev: any(e["event"] == "prompt.expired" for e in ev))
                    self.assertEqual((env.bridge._interviews, iv.held, iv.locked), ({}, {}, {}))

    async def test_picks_of_a_folder_chat_go_when_it_is_closed_or_the_link_drops(self):
        for how in ("close", "drop"):
            with self.subTest(how=how), tempfile.TemporaryDirectory() as folder:
                async with self.kami_chat(Env()) as (env, s):
                    fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                    conn = env.bridge.conns["kami"]
                    self.ask(env.clients["kami"], sid=conn.folders[fid].runtime_id, questions=self.QUESTIONS[2:])
                    await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
                    self.assertTrue((await self.save(s, session=fid, request_id="srq-abc123", question_id="q3", answer="x"))["ok"])
                    iv = env.bridge._interviews[("kami", "srq-abc123")]
                    if how == "close":
                        await s.req("folder.close", bot="kami", session=fid)
                    else:
                        await env.bridge._drop(conn)
                    self.assertEqual((env.bridge._interviews, iv.held), ({}, {}))

    async def test_a_full_store_never_drops_the_picks_of_an_open_ask(self):
        async with Env() as env:
            with mock.patch.object(ob, "INTERVIEWS_MAX", 2):
                old = env.bridge._interviews[("kami", "gone")] = ob.Interview(["q1"], None)
                s, c = await self.interview(env, "clarify:\n  timeout: 300\n")
                for rid in ("srq-2", "srq-3"):
                    self.ask(c, rid=rid)
                    await s.until(lambda ev, rid=rid: any(e.get("request_id") == rid for e in ev))
                self.assertEqual(sorted(r for _, r in env.bridge._interviews), ["srq-2", "srq-abc123"])
                self.assertIsNot(env.bridge._interviews.get(("kami", "gone")), old)
                # the one there is no room for says nothing about keeping picks; it is answered with Submit as before
                card = [e for e in s.events if e.get("request_id") == "srq-3"][0]
                self.assertEqual((card.get("saves"), card.get("left_s")), (None, 300.0))
                self.assertTrue((await s.req("clarify.respond", bot="kami", request_id="srq-3", answers={"q1": "Users"}))["ok"])

    async def test_without_a_known_end_nothing_goes_to_the_bot_before_submit(self):
        async with Env() as env:
            s, c = await self.interview(env, "agent:\n  clarify_timeout: 0\n")
            card = [e for e in s.events if e["event"] == "clarify.request"][0]
            self.assertEqual((card.get("left_s"), card["saves"]), (None, "submit"))
            for qid, answer in (("q1", "Users"), ("q3", "the beta")):
                self.assertTrue((await self.save(s, request_id="srq-abc123", question_id=qid, answer=answer))["ok"])
            self.assertEqual(self.locks(c), [])

    def test_the_waiting_time_is_read_as_hermes_reads_it(self):
        with tempfile.TemporaryDirectory() as d:
            for text, want in ((None, 90.0), ("agent:\n  clarify_timeout: 300\n", 300.0), ("agent:\n  clarify_timeout: x\n", 90.0),
                               ("clarify:\n  timeout: 20\nagent:\n  clarify_timeout: 300\n", 20.0),
                               ("agent:\n  clarify_timeout: -1\n", None), ("a: [", None),
                               ("agent:\n  clarify_timeout: .inf\n", 90.0), ("clarify:\n  timeout: .nan\n", 90.0)):
                if text is not None:
                    (Path(d) / "config.yaml").write_text(text)
                self.assertEqual(ob.clarify_limit(Path(d)), want, text)

    async def test_a_single_question_batch_keeps_its_choices(self):
        async with self.kami_chat(Env()) as (env, s):
            c = env.clients["kami"]
            self.ask(c, questions=self.QUESTIONS[1:2])
            await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
            ask = [e for e in s.events if e["event"] == "clarify.request"][0]
            self.assertEqual((ask["question"], ask["choices"], ask["multi_select"]), ("Sections?", ["Fixes", "Thanks"], True))
            self.assertNotIn("questions", ask)
            self.assertTrue((await s.req("clarify.respond", bot="kami", request_id="srq-abc123", answer='["Fixes"]'))["ok"])
            self.assertEqual(c.find("clarify.lock"), [{"request_id": "srq-abc123", "question_id": "q2", "answer": '["Fixes"]'}])

    async def test_settled_or_cancelled_asks_expire_with_a_reason(self):
        async with Env() as env:
            t = [1000.0]
            env.bridge.clock = lambda: t[0]
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            c = env.clients["kami"]
            c.push("approval.request", {"prompt_id": "ap1", "kind": "approval", "execution_generation": 5,
                                        "command": "rm -rf build/", "choices": ["once", "deny"], "timeout_s": 60})
            c.push("clarify.request", {"prompt_id": "cl1", "kind": "clarify", "execution_generation": 5,
                                       "question": "Which?", "choices": ["a"], "timeout_s": 300})
            await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
            ap = [e for e in s.events if e["event"] == "approval.request"][0]
            self.assertEqual(ap["timeout_s"], 60)
            t[0] = 1061.0
            c.push("approval.settled", {"prompt_id": "ap1", "execution_generation": 5})  # past its 60 s: timed out
            c.push("clarify.settled", {"prompt_id": "cl1", "execution_generation": 5})   # early: answered elsewhere
            c.push("approval.settled", {"prompt_id": "never-seen", "execution_generation": 5})
            self.ask(c, rid="srq-iv")
            await s.until(lambda ev: any(e["event"] == "clarify.request" and e["request_id"] == "srq-iv" for e in ev))
            c.push("request.cancel", {"id": "srq-iv", "method": "clarify", "reason": "timeout"})
            c.push("request.cancel", {"id": "srq-unknown", "method": "sudo", "reason": "timeout"})
            await s.until(lambda ev: sum(e["event"] == "prompt.expired" for e in ev) == 3)
            await asyncio.sleep(0.05)
            got = [(e["request_id"], e["reason"]) for e in s.events if e["event"] == "prompt.expired"]
            self.assertEqual(got, [("ap1", "timeout"), ("cl1", "resolved"), ("srq-iv", "timeout")])
            # an expired ask cannot be answered through omher any more
            r = await s.req("clarify.respond", bot="kami", request_id="srq-iv", answers={"q1": "Users"})
            self.assertTrue(r["ok"])
            self.assertEqual(c.find("clarify.lock"), [])

    async def test_submit_declares_clarify_batch_only_when_the_gateway_offers_it(self):
        for caps, want in (({"canonical_clarify_batch": True}, True), ({}, False),
                           (GatewayRPCError("unknown_method"), False)):
            async with self.connected(Env(caps=caps)) as (env, s):
                for text in ("one", "two"):
                    self.assertTrue((await s.req("chat.send", bot="kami", text=text))["ok"])
                c = env.clients["kami"]
                self.assertEqual(c.find("client.capabilities"), [{"client": ob.OMHER_CLIENT}])  # asked once, no flags
                subs = c.find("prompt.submit")
                self.assertEqual([p.get("clarify_batch") for p in subs], [True, True] if want else [None, None])
                self.assertEqual({p["session_id"] for p in subs}, {MAIN_RUNTIME})


class Elsewhere(BridgeCase):
    SESSIONS = [
        {"id": "s-slack", "title": "gateway 502", "source": "slack", "started_at": 1000.0, "message_count": 12, "running": True},
        {"id": "s-discord", "title": "", "source": "discord", "started_at": 3000.0, "message_count": 3, "running": False},
        {"id": "s-tui", "title": "local", "source": "tui", "started_at": 5000.0, "message_count": 1},
        {"id": "s-cli", "title": "cli", "source": "cli", "started_at": 5000.0},
        {"id": "s-omher", "title": "mine", "source": "omher", "started_at": 5000.0},
        {"id": MAIN_STORED, "title": "Bot Chat", "source": "telegram", "started_at": 6000.0},
        {"id": "s-cron", "title": "nightly", "source": "cron", "started_at": 2000.0, "message_count": 2},
    ]

    async def test_filtering_labels_order_and_dedupe(self):
        async with Env(sessions=[dict(r) for r in self.SESSIONS]) as env:
            env.client_kw  # noqa: B018
            s = await self.open(env)
            r = await s.req("elsewhere.list", bot="kami")
            self.assertTrue(r["ok"], r)
            rows = r["result"]["sessions"]
            self.assertEqual([a["id"] for a in rows], ["s-discord", "s-cron", "s-slack"])  # newest first, local+main out, deduped
            by = {a["id"]: a for a in rows}
            self.assertEqual(by["s-discord"]["label"], "Discord session")  # empty title -> "<Source> session"
            self.assertEqual(by["s-discord"]["title"], "")
            self.assertEqual(by["s-slack"]["label"], "gateway 502")
            self.assertTrue(by["s-slack"]["running"])
            self.assertEqual(by["s-slack"]["message_count"], 12)
            for a in rows:
                self.assertEqual(set(a), {"id", "source", "label", "title", "started_at", "last_active", "message_count", "running", "url", "place", "last_reply", "last_reply_at", "reply_target"})
                self.assertTrue(a["label"])

    async def test_active_list_adds_live_sessions_and_caps_at_twenty(self):
        many = [{"id": f"s{i}", "title": f"t{i}", "source": "slack", "started_at": float(i)} for i in range(30)]
        async with self.kami_chat(Env(sessions=many)) as (env, s):
            env.clients["kami"].active = [{"id": "live-only", "title": "live", "source": "discord", "started_at": 99.0,
                                           "last_active": 500.0, "message_count": 4, "status": "streaming"}]
            rows = (await s.req("elsewhere.list", bot="kami"))["result"]["sessions"]
            self.assertEqual(len(rows), 20)
            self.assertEqual(rows[0]["id"], "live-only")
            self.assertTrue(rows[0]["running"])
            self.assertEqual(rows[0]["last_active"], 500.0)
            self.assertEqual(rows[1]["id"], "s29")


class Routines(BridgeCase):
    def write_jobs(self, env: Env, jobs):
        p = env.home / "profiles" / "kami" / "cron"
        p.mkdir(exist_ok=True)
        f = p / "jobs.json"
        f.write_text(json.dumps({"jobs": jobs}))
        st = f.stat()
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000 * (getattr(self, "_bump", 0) + 1)))
        self._bump = getattr(self, "_bump", 0) + 1

    JOB = {"id": "j1", "name": "daily", "schedule_display": "0 9 * * *", "next_run_at": "2026-11-10T09:00:00+09:00",
           "last_run_at": "2026-11-09T09:00:01+09:00", "last_status": "ok", "enabled": True}

    async def test_routines_list_reads_jobs_json(self):
        async with Env() as env:
            self.write_jobs(env, [dict(self.JOB), {"id": "j2", "name": "off", "schedule": {"display": "weekly"}, "enabled": False}])
            s = await self.open(env)
            rows = (await s.req("routines.list", bot="kami"))["result"]["routines"]
            self.assertEqual(rows[0], {"id": "j1", "name": "daily", "schedule": "0 9 * * *", "next_run_at": "2026-11-10T09:00:00+09:00",
                                       "last_run_at": "2026-11-09T09:00:01+09:00", "last_status": "ok", "enabled": True})
            self.assertEqual((rows[1]["schedule"], rows[1]["enabled"], rows[1]["last_run_at"]), ("weekly", False, None))
            self.assertEqual(env.connects, [])  # files only, no gateway
            self.assertEqual((await s.req("routines.list", bot="default"))["result"]["routines"], [])

    async def test_bare_list_format_is_accepted(self):
        async with Env() as env:
            (env.home / "profiles" / "kami" / "cron").mkdir()
            (env.home / "profiles" / "kami" / "cron" / "jobs.json").write_text(json.dumps([dict(self.JOB)]))
            self.assertEqual([r["id"] for r in ob.read_routines(env.home / "profiles" / "kami")], ["j1"])

    async def test_changed_last_run_emits_routine_ran(self):
        async with Env() as env:
            self.write_jobs(env, [dict(self.JOB)])
            s = await self.open(env)
            self.assertEqual(env.bridge.poll_routines(), [])  # first look is the baseline
            self.assertEqual(env.bridge.poll_routines(), [])  # unchanged mtime
            self.write_jobs(env, [{**self.JOB, "last_run_at": "2026-11-10T09:00:02+09:00", "last_status": "error"}])
            self.assertEqual(await env.bridge.poll_routines_once(), 1)
            await s.until(lambda ev: any(e["event"] == "routine.ran" for e in ev))
            ev = [e for e in s.events if e["event"] == "routine.ran"][0]
            self.assertEqual((ev["bot"], ev["routine_id"], ev["name"], ev["status"]), ("kami", "j1", "daily", "error"))
            self.assertAlmostEqual(ev["ts"], 1794268802.0, delta=1)
            self.write_jobs(env, [{**self.JOB, "last_run_at": "2026-11-10T09:00:02+09:00", "last_status": "error", "enabled": False}])
            self.assertEqual(env.bridge.poll_routines(), [])  # same last_run_at -> not a new run
            self.write_jobs(env, [{**self.JOB, "last_run_at": "2026-11-10T09:00:02+09:00"},
                                  {"id": "j9", "name": "new", "last_run_at": "2026-11-10T10:00:00+09:00", "last_status": "ok"}])
            self.assertEqual([j["id"] for _, j in env.bridge.poll_routines()], ["j9"])


class Automations(BridgeCase):
    """The Automations page: jobs read from jobs.json; every change through the bot's own `cron.manage`."""

    JOB = {"id": "j1", "name": "PR digest", "prompt": "Summarise open PRs\nin five lines", "schedule": {"kind": "cron",
           "expr": "0 9 * * 1-5", "display": "0 9 * * 1-5"}, "schedule_display": "0 9 * * 1-5", "enabled": True,
           "state": "scheduled", "deliver": "origin", "repeat": {"times": None, "completed": 4},
           "origin": {"platform": "discord", "chat_id": "1", "chat_name": "OMH Community / #cron / thread"},
           "created_at": "2026-11-03T09:00:00+09:00", "next_run_at": "2026-11-12T09:00:00+09:00",
           "last_run_at": "2026-11-11T09:00:00+09:00", "last_status": "error", "last_error": "timeout"}

    write_jobs = Routines.write_jobs

    async def test_list_tags_each_bot_and_reads_detail_fields(self):
        async with Env(profiles=("kami", "friren")) as env:
            self.write_jobs(env, [dict(self.JOB), {"id": "j2", "name": "off", "enabled": False, "state": "paused",
                                                   "deliver": "bot-chat:kami", "repeat": {"times": 1, "completed": 0}}])
            s = await self.open(env)
            rows = (await s.req("automations.list"))["result"]["automations"]
            self.assertEqual([(r["bot"], r["id"]) for r in rows], [("kami", "j1"), ("kami", "j2")])
            a = rows[0]
            self.assertEqual((a["prompt"], a["deliver"], a["origin"], a["last_error"], a["repeat"], a["paused"]),
                             ("Summarise open PRs\nin five lines", "origin", {"platform": "discord", "place": "#cron"},
                              "timeout", {"times": None, "completed": 4}, False))
            self.assertEqual((rows[1]["paused"], rows[1]["deliver"], rows[1]["repeat"]), (True, "bot-chat:kami", {"times": 1, "completed": 0}))
            self.assertEqual((a["script"], rows[1]["script"]), (None, None))

    async def test_a_script_job_names_its_script_file_only(self):
        """A no-agent job has no prompt; the page shows the script's file name, never its folder."""
        async with Env() as env:
            self.write_jobs(env, [{"id": "s1", "name": "sso", "prompt": "", "script": "/Users/x/scripts/refresh.sh", "no_agent": True}])
            s = await self.open(env)
            row = (await s.req("automations.list"))["result"]["automations"][0]
            self.assertEqual((row["prompt"], row["script"]), ("", "refresh.sh"))
            self.assertEqual(env.connects, [])  # a file read, no gateway

    async def test_writes_go_only_through_cron_manage_with_the_job_id(self):
        async with Env() as env:
            self.write_jobs(env, [dict(self.JOB)])
            s = await self.open(env)
            for op in ("automations.pause", "automations.resume", "automations.remove"):
                self.assertTrue((await s.req(op, bot="kami", job="j1"))["ok"], op)
            r = await s.req("automations.add", bot="kami", name="Digest", schedule="every weekday at 9",
                            prompt="Summarise PRs", deliver="bot-chat:kami")
            self.assertEqual(r["result"], {"job": "new1", "name": "Digest"})
            calls = [(m, p) for m, p in env.clients["kami"].calls if m not in ("client.capabilities",)]
            self.assertEqual(calls, [
                ("cron.manage", {"action": "pause", "name": "j1"}), ("cron.manage", {"action": "resume", "name": "j1"}),
                ("cron.manage", {"action": "remove", "name": "j1"}),
                ("cron.manage", {"action": "add", "name": "Digest", "schedule": "every weekday at 9",
                                 "prompt": "Summarise PRs", "deliver": "bot-chat:kami"})])

    async def test_refusals_and_bad_input_come_back_as_one_line(self):
        async with Env() as env:
            self.write_jobs(env, [dict(self.JOB)])
            s = await self.open(env)
            r = await s.req("automations.add", bot="kami", name="x", schedule="whenever", prompt="y")
            self.assertEqual(r["error"]["code"], "cron_refused")
            self.assertIn("Invalid schedule 'whenever'", r["error"]["message"])
            for bad in ({"job": "nope"}, {"job": "../j1"}, {}):
                self.assertFalse((await s.req("automations.pause", bot="kami", **bad))["ok"], bad)
            r = await s.req("automations.add", bot="kami", name="x", schedule="30m", prompt="y", deliver="discord:1")
            self.assertEqual(r["error"]["code"], "bad_request")
            self.assertEqual([p["action"] for m, p in env.clients["kami"].calls if m == "cron.manage"], ["add"])

    async def test_an_offline_bot_is_one_short_error(self):
        async with Env(fail=("kami",)) as env:
            self.write_jobs(env, [dict(self.JOB)])
            s = await self.open(env)
            r = await s.req("automations.pause", bot="kami", job="j1")
            self.assertEqual(r["error"]["code"], "bot_offline")

    async def test_poll_emits_update_and_added_for_new_ids_but_not_for_omher_own(self):
        async with Env() as env:
            self.write_jobs(env, [dict(self.JOB)])
            s = await self.open(env)
            env.bridge.poll_routines()  # baseline
            self.write_jobs(env, [dict(self.JOB), {"id": "j7", "name": "Made in chat", "schedule_display": "every 30m",
                                                   "deliver": "bot-chat:kami", "created_at": "2026-11-11T10:00:00+09:00"}])
            await env.bridge.poll_routines_once()
            await s.until(lambda ev: any(e["event"] == "routine.added" for e in ev))
            added = [e for e in s.events if e["event"] == "routine.added"]
            self.assertEqual([(e["bot"], e["routine_id"], e["name"], e["schedule"], e["deliver"]) for e in added],
                             [("kami", "j7", "Made in chat", "every 30m", "bot-chat:kami")])
            self.assertIn("routines.update", s.kinds())
            # a job omher added itself through cron.manage is not announced as the bot's
            env.bridge._own_jobs.add(("kami", "j8"))
            self.write_jobs(env, [dict(self.JOB), {"id": "j7", "name": "Made in chat"}, {"id": "j8", "name": "mine"}])
            await env.bridge.poll_routines_once()
            await asyncio.sleep(0.05)
            self.assertEqual(len([e for e in s.events if e["event"] == "routine.added"]), 1)

    async def test_cron_changed_from_the_gateway_triggers_a_reread(self):
        async with Env() as env:
            self.write_jobs(env, [dict(self.JOB)])
            s = await self.open(env)
            env.bridge.poll_routines()
            await s.req("chat.open", bot="kami")
            self.write_jobs(env, [dict(self.JOB), {"id": "j5", "name": "fresh"}])
            env.clients["kami"].push("cron.changed", sid="")
            await s.until(lambda ev: any(e["event"] == "routine.added" for e in ev))

    def test_jobs_json_is_never_opened_for_writing(self):
        """BOUNDARY rule 24: the bridge reads jobs.json and never writes it; changes go through cron.manage."""
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        import ast
        tree = ast.parse(src)
        jobs_fns = {fn.name for fn in ast.walk(tree) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and any(isinstance(c, ast.Constant) and c.value == "jobs.json" for c in ast.walk(fn))}
        self.assertEqual(jobs_fns, {"_read_jobs", "poll_routines"})
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name in jobs_fns:
                body = ast.unparse(fn)
                for bad in ("write_text", "write_bytes", "open(", "unlink", "rename", "replace(", "os.remove"):
                    self.assertNotIn(bad, body, f"{fn.name}: {bad}")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cron"
            p.mkdir()
            (p / "jobs.json").write_text(json.dumps({"jobs": [dict(self.JOB)]}))
            real_open = open
            modes = []

            def spy(file, mode="r", *a, **k):
                modes.append((str(file), mode))
                return real_open(file, mode, *a, **k)
            with mock.patch("builtins.open", spy), mock.patch("io.open", spy):
                ob.read_automations(Path(tmp))
                ob.read_routines(Path(tmp))
            self.assertTrue(all("w" not in m and "a" not in m and "+" not in m for _, m in modes), modes)

    def test_the_only_gateway_writes_are_cron_and_plugins_manage_with_allowed_actions(self):
        """Every `cron.manage` / `plugins.manage` call site goes through `_cron` / `_plugins`, which refuse any
        action outside the allow-lists (no run, update_all, settings, install from a Git URL)."""
        import ast
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        owners = {}
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for c in ast.walk(fn):
                    if isinstance(c, ast.Constant) and c.value in ("cron.manage", "plugins.manage"):
                        owners.setdefault(c.value, set()).add(fn.name)
        self.assertEqual(owners, {"cron.manage": {"_cron"}, "plugins.manage": {"_plugins"}})
        self.assertEqual(ob.CRON_ACTIONS, {"add", "pause", "resume", "remove"})
        self.assertEqual(ob.PLUGIN_ACTIONS, {"list", "toggle", "inspect", "install", "update", "remove"})
        for name in ("identifier", "repo", "settings", "update_all", "auto_update", "force", "install_desktop"):
            self.assertNotIn(f'"{name}"', src[src.index("async def _cron("):src.index("def poll_routines(")], name)


class Plugins(BridgeCase):
    CATALOG = {"generated_at": "2026-11-11T00:00:00Z", "entries": [
        {"name": "babysit", "repo": "https://github.com/x/babysit", "sha": "a" * 40, "description": "Watches logs",
         "tier": "community", "category": "automation", "version": "0.2.0",
         "capabilities": {"provides_tools": ["watch_log", "stop_watch"], "provides_hooks": ["on_end"], "requires_env": []}},
        {"name": "homeassistant", "repo": "r", "description": "Home devices", "tier": "official", "category": "platform",
         "capabilities": {"provides_tools": ["ha_on"], "provides_hooks": [], "requires_env": ["HASS_TOKEN"]}},
        {"name": "or-picker", "description": "gone", "tier": "community", "category": "models"}],
        "removed": [{"name": "or-picker", "reason": "folded"}]}

    def write_catalog(self, env: Env, where="profile"):
        d = (env.home / "profiles" / "kami" / "cache") if where == "profile" else (env.home / "cache")
        d.mkdir(parents=True, exist_ok=True)
        (d / "plugin-catalog.json").write_text(json.dumps(self.CATALOG))

    async def test_catalog_reads_the_cache_drops_removed_and_ranks_official_first(self):
        async with self.connected(Env()) as (env, s):
            r = (await s.req("plugins.catalog", bot="kami"))["result"]
            self.assertEqual((r["total"], r["entries"]), (0, []))  # no cache: empty, the page asks the bot
            self.write_catalog(env, "root")
            r = (await s.req("plugins.catalog", bot="kami"))["result"]
            self.assertEqual([e["name"] for e in r["entries"]], ["homeassistant", "babysit"])
            self.assertEqual(r["categories"]["automation"], 1)
            self.assertEqual((await s.req("plugins.catalog", bot="kami", query="logs"))["result"]["matched"], 1)
            self.assertEqual((await s.req("plugins.catalog", bot="kami", category="platform"))["result"]["matched"], 1)
            self.assertFalse((await s.req("plugins.catalog", bot="kami", category="nope"))["ok"])
            self.assertEqual(env.connects, [])

    async def test_install_inspects_first_and_passes_the_inspected_sha(self):
        async with Env() as env:
            self.write_catalog(env)
            s = await self.open(env)
            ins = (await s.req("plugins.inspect", bot="kami", catalog_name="babysit"))["result"]
            self.assertEqual((ins["sha"], ins["entry"]["tools"], ins["entry"]["hooks"]), ("abc1234def", ["watch_log", "stop_watch"], ["on_end"]))
            r = (await s.req("plugins.install", bot="kami", catalog_name="babysit", inspected_sha=ins["sha"]))["result"]
            self.assertEqual((r["name"], r["restart_required"]), ("babysit", True))
            self.assertFalse((await s.req("plugins.install", bot="kami", catalog_name="babysit"))["ok"])  # no sha
            self.assertFalse((await s.req("plugins.inspect", bot="kami", catalog_name="not-there"))["ok"])
            # a Git URL or `owner/repo` never reaches Hermes: the catalog by name only (BOUNDARY rule 25)
            for src in ("https://github.com/x/babysit", "x/babysit", "git@github.com:x/babysit.git"):
                r = await s.req("plugins.install", bot="kami", catalog_name=src, inspected_sha="abc1234")
                self.assertEqual(r["error"]["code"], "bad_request", src)
                self.assertEqual((await s.req("plugins.inspect", bot="kami", catalog_name=src))["error"]["code"], "bad_request")
            calls = [p for m, p in env.clients["kami"].calls if m == "plugins.manage"]
            self.assertEqual(calls, [{"action": "inspect", "catalog_name": "babysit"},
                                     {"action": "install", "catalog_name": "babysit", "enable": True, "inspected_sha": "abc1234def"}])

    async def test_list_toggle_update_remove_through_plugins_manage(self):
        async with Env() as env:
            self.write_catalog(env)
            s = await self.open(env)
            rows = (await s.req("plugins.list", bot="kami"))["result"]["plugins"]
            self.assertEqual([(r["name"], r["enabled"], r["tier"], r["needs_env"]) for r in rows],
                             [("homeassistant", True, "official", []), ("browserbase", False, "bundled", ["BROWSERBASE_API_KEY"])])
            # live_tools: what the plugin registered in the running gateway (Hermes' loader record), never the catalog
            self.assertEqual([r["live_tools"] for r in rows], [2, 0])
            self.assertTrue((await s.req("plugins.toggle", bot="kami", key="homeassistant", enable=False))["ok"])
            self.assertFalse((await s.req("plugins.toggle", bot="kami", key="homeassistant"))["ok"])
            self.assertTrue((await s.req("plugins.update", bot="kami", name="homeassistant"))["ok"])
            self.assertTrue((await s.req("plugins.remove", bot="kami", name="homeassistant"))["ok"])
            acts = [p for m, p in env.clients["kami"].calls if m == "plugins.manage"]
            self.assertEqual(acts, [{"action": "list"}, {"action": "toggle", "key": "homeassistant", "enable": False},
                                    {"action": "update", "name": "homeassistant"}, {"action": "remove", "name": "homeassistant"}])

    async def test_a_new_plugin_folder_emits_plugin_added_once(self):
        async with Env() as env:
            self.write_catalog(env)
            s = await self.open(env)
            env.bridge.poll_plugins()  # baseline
            (env.home / "profiles" / "kami" / "plugins" / "babysit").mkdir(parents=True)
            self.assertEqual(await env.bridge.poll_plugins_once(), 1)
            await s.until(lambda ev: any(e["event"] == "plugin.added" for e in ev))
            ev = [e for e in s.events if e["event"] == "plugin.added"][0]
            self.assertEqual((ev["bot"], ev["name"], ev["tools"], ev["hooks"]), ("kami", "babysit", 2, 1))
            self.assertEqual(await env.bridge.poll_plugins_once(), 0)
            env.bridge._own_plugins.add(("kami", "mine"))
            (env.home / "profiles" / "kami" / "plugins" / "mine").mkdir()
            self.assertEqual(await env.bridge.poll_plugins_once(), 0)


# What Hermes' gateway answers (caafe5389a, read from a real daemon): `/goal <text>` and `/goal status` through
# `slash.exec`, the goal through `session.control.read`, and `goal.pause` through `session.control`.
GOAL_SET = {"type": "send", "message": "search spacex", "display": "/goal search spacex",
            "notice": "\u2299 Goal set (20-turn budget): search spacex\nI'll keep working until the goal is done."}
GOAL_STATUS = {"type": "exec", "output": "\u2299 Goal (active, 0/20 turns): search spacex"}


def goal_control(status):
    goal = None if status is None else {"title": "search spacex", "status": status, "turns_used": 4, "max_turns": 20}
    return {"control": {"goal": goal, "loop": None, "heartbeat": None, "revision": "r1"}}


GOAL_PAUSED = {**goal_control("paused"), "dispatch": {"type": "exec", "output": "\u23f8 Goal paused: search spacex",
                                                      "notice": None, "message": None, "display": None}}


class GoalCommand(BridgeCase):
    """`/goal` goes through Hermes' own `slash.exec` (sent as a prompt, Hermes answered "Goal set" and never started
    the goal), and Stop during an active goal pauses it before the interrupt (else Hermes' judge starts the next
    turn)."""

    async def test_goal_set_answers_then_submits_the_turn_hermes_hands_back(self):
        async with self.kami_chat(Env(answers={"slash.exec": GOAL_SET})) as (env, s):
            r = await s.req("chat.send", bot="kami", text="/goal search spacex")
            self.assertTrue(r["ok"], r)
            c = env.clients["kami"]
            self.assertEqual(c.find("slash.exec"), [{"session_id": MAIN_RUNTIME, "command": "goal search spacex"}])
            [sub] = c.find("prompt.submit")
            self.assertEqual((sub["session_id"], sub["text"]), (MAIN_RUNTIME, "search spacex"))  # the goal's first turn
            self.assertEqual(r["result"], {"input_id": sub["input_id"], "admission_key": ob._work_hash("adm1")[:24]})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertEqual(s.kinds(), ["turn.start", "message", "turn.end"])
            note = [e for e in s.events if e["event"] == "message"][0]
            self.assertTrue(note["text"].startswith("\u2299 Goal set (20-turn budget): search spacex"), note)
            self.assertLess([m for m, _ in c.calls].index("slash.exec"), [m for m, _ in c.calls].index("prompt.submit"))

    async def test_goal_notice_is_not_the_admitted_turn(self):
        async with self.kami_chat(Env(answers={"slash.exec": GOAL_SET})) as (env, s):
            r = await s.req("chat.send", bot="kami", text="/goal search spacex")
            env.clients["kami"].push("message.start", {}, admission_id="adm1")
            await s.until(lambda ev: sum(e["event"] == "turn.start" for e in ev) == 2)
            note, work = [e for e in s.events if e["event"] == "turn.start"]
            self.assertIs(note.get("goal_pending"), True)
            self.assertNotIn("admission_key", note)
            self.assertNotIn("admission_id", work)
            self.assertEqual(work.get("admission_key"), r["result"]["admission_key"])

    async def test_goal_status_answers_and_starts_no_turn(self):
        async with self.connected(Env(answers={"slash.exec": GOAL_STATUS})) as (env, s):
            r = await s.req("chat.send", bot="kami", text="  /GOAL status")
            self.assertTrue(r["ok"], r)
            c = env.clients["kami"]
            self.assertEqual(c.find("slash.exec")[0]["command"], "GOAL status")
            self.assertEqual(c.find("prompt.submit"), [])
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertEqual([e["text"] for e in s.events if e["event"] == "message"], [GOAL_STATUS["output"]])
            self.assertIs(next(e for e in s.events if e["event"] == "turn.start").get("goal_pending"), False)

    async def test_a_gateway_without_slash_exec_gets_the_text_as_typed(self):
        async with self.connected(Env(lacks=("slash.exec",))) as (env, s):
            self.assertTrue((await s.req("chat.send", bot="kami", text="/goal search spacex"))["ok"])
            self.assertEqual([p["text"] for p in env.clients["kami"].find("prompt.submit")], ["/goal search spacex"])

    async def test_other_commands_still_go_as_typed(self):
        async with self.connected(Env(answers={"slash.exec": GOAL_SET})) as (env, s):
            for text in ("/goals", "/usage", "/subgoal add x", "goal search spacex"):
                self.assertTrue((await s.req("chat.send", bot="kami", text=text))["ok"])
            c = env.clients["kami"]
            self.assertEqual(c.find("slash.exec"), [])
            self.assertEqual([p["text"] for p in c.find("prompt.submit")][:3], ["/goals", "/usage", "/subgoal add x"])

    async def test_usage_during_a_turn_runs_beside_it_and_its_answer_is_no_message_of_the_turn(self):
        # Claude Code runs /cost and /status mid-turn: `chat.command` runs them through the same `slash.exec`, at once,
        # and their answer is `command.output`, never the running turn's `message` (rule 48)
        usage = {"type": "exec", "output": "Session tokens: 1,234 in \u00b7 567 out"}
        async with self.kami_chat(Env(answers={"slash.exec": usage})) as (env, s):
            c = env.clients["kami"]
            c.push("message.start")
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            r = await s.req("chat.command", bot="kami", text="/usage")
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"], {})
            self.assertEqual(c.find("slash.exec"), [{"session_id": MAIN_RUNTIME, "command": "usage"}])
            self.assertEqual(c.find("prompt.submit"), [])
            self.assertEqual(c.find("session.interrupt"), [])
            await s.until(lambda ev: any(e["event"] == "command.output" for e in ev))
            [out] = [e for e in s.events if e["event"] == "command.output"]
            self.assertEqual((out["text"], out["command"]), (usage["output"], "/usage"))
            self.assertNotIn("turn.end", s.kinds())  # the running turn goes on
            self.assertNotIn("message", s.kinds())

    async def test_chat_command_takes_only_usage_and_status(self):
        async with self.kami_chat(Env(answers={"slash.exec": GOAL_STATUS})) as (env, s):
            for text in ("/goal x", "/model gpt-5.4", "/compress", "/context", "usage", "/usages", 7, ""):
                with self.subTest(text=text):
                    r = await s.req("chat.command", bot="kami", text=text)
                    self.assertFalse(r["ok"], r)
                    self.assertEqual(r["error"]["code"], "bad_request")
            self.assertEqual(env.clients["kami"].find("slash.exec"), [])
            self.assertTrue((await s.req("chat.command", bot="kami", text="/STATUS"))["ok"])
            self.assertEqual(env.clients["kami"].find("slash.exec"), [{"session_id": MAIN_RUNTIME, "command": "STATUS"}])

    async def test_chat_command_on_a_gateway_without_slash_exec_says_so_and_sends_nothing(self):
        async with self.connected(Env(lacks=("slash.exec",))) as (env, s):
            r = await s.req("chat.command", bot="kami", text="/usage")
            self.assertFalse(r["ok"], r)
            self.assertEqual(r["error"]["code"], "unsupported")
            self.assertEqual(env.clients["kami"].find("prompt.submit"), [])

    async def test_a_refused_goal_command_fails_the_send_and_submits_nothing(self):
        async with self.connected(Env(answers={"slash.exec": GatewayRPCError("unsupported_command")})) as (env, s):
            r = await s.req("chat.send", bot="kami", text="/goal search spacex")
            self.assertFalse(r["ok"], r)
            self.assertEqual(env.clients["kami"].find("prompt.submit"), [])

    async def test_stop_does_not_follow_a_new_turn_while_reading_the_goal(self):
        async with self.kami_chat(Env(answers={"session.control.read": goal_control("active")})) as (env, s):
            c = env.clients["kami"]
            c.push("message.start", {}, execution_generation=4)
            await s.until(lambda ev: "turn.start" in s.kinds())
            rpc = c.rpc

            async def switch_turn(method, **params):
                if method == "session.control.read":
                    c.push("message.complete", {"text": "done", "status": "complete"}, execution_generation=4)
                    c.push("message.start", {}, execution_generation=5)
                    await s.until(lambda ev: s.kinds().count("turn.start") == 2)
                return await rpc(method, **params)

            with mock.patch.object(c, "rpc", switch_turn):
                self.assertTrue((await s.req("chat.interrupt", bot="kami"))["ok"])
            self.assertEqual(c.find("session.interrupt"), [])
            self.assertEqual(c.find("session.control"), [])

    async def test_stop_pauses_an_active_goal_before_the_interrupt(self):
        async with self.kami_chat(Env(answers={"session.control.read": goal_control("active"), "session.control": GOAL_PAUSED})) as (env, s):
            c = env.clients["kami"]
            c.push("message.start", {}, execution_generation=9)
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            self.assertTrue((await s.req("chat.interrupt", bot="kami"))["ok"])
            calls = [m for m, _ in c.calls if m.startswith("session.control") or m == "session.interrupt"]
            self.assertEqual(calls, ["session.control.read", "session.control", "session.interrupt"])
            self.assertEqual(c.find("session.control"), [{"session_id": MAIN_RUNTIME, "action": "goal.pause"}])
            self.assertEqual(c.find("session.interrupt"), [{"session_id": MAIN_RUNTIME, "execution_generation": 9}])
            await s.until(lambda ev: any(e["event"] == "message" for e in ev))
            notes = [e["text"] for e in s.events if e["event"] == "message"]
            self.assertEqual(notes, ["\u23f8 Goal paused: search spacex"])
            self.assertNotIn("turn.end", s.kinds())  # the note joins the running turn; Hermes ends that turn itself

    async def test_stop_leaves_a_goal_that_is_not_active_and_still_interrupts(self):
        for read in (goal_control("paused"), goal_control("done"), goal_control(None), {},
                     GatewayRPCError("unknown_method", {"reason": "unknown_method"})):
            with self.subTest(read=read):
                async with self.connected(Env(answers={"session.control.read": read, "session.control": GOAL_PAUSED})) as (env, s):
                    self.assertTrue((await s.req("chat.interrupt", bot="kami"))["ok"])
                    c = env.clients["kami"]
                    self.assertEqual(c.find("session.control"), [])
                    self.assertEqual(len(c.find("session.interrupt")), 1)

    async def test_a_refused_pause_still_interrupts(self):
        async with Env(answers={"session.control.read": goal_control("active"),
                                "session.control": GatewayRPCError("busy")}) as env:
            s = await self.open(env)
            self.assertTrue((await s.req("chat.interrupt", bot="kami"))["ok"])
            c = env.clients["kami"]
            self.assertEqual(len(c.find("session.interrupt")), 1)
            self.assertFalse(any(e["event"] == "message" for e in s.events))


class ReadOnlyRule(BridgeCase):
    """No Hermes call that attaches to or writes a session may carry any id but the bot's main chat."""

    GUARDED = ("prompt.submit", "session.resume", "session.interrupt", "approval.respond", "clarify.respond",
               "session.mutate", "session.title", "session.steer", "session.redirect", "session.activate",
               "image.attach_bytes", "pdf.attach", "file.attach", "slash.exec", "session.control",
               "session.control.read")

    async def test_no_guarded_call_carries_a_foreign_session_id(self):
        foreign = "20261108_235229_aaaf70c4"
        hist = {foreign: [{"role": "user", "text": "[A | Slack user <@U1>] hi", "timestamp": 1.0}]}
        sessions = [{"id": foreign, "title": "slack thing", "source": "slack", "started_at": 1.0, "running": True}]
        async with self.connected(Env(sessions=sessions, history=hist)) as (env, s):
            for op, kw in [("chat.open", {}), ("chat.send", {"text": "hi", "session_id": foreign}),
                           ("elsewhere.list", {}),
                           ("chat.interrupt", {"session_id": foreign}),
                           ("approval.respond", {"request_id": "ap-x", "choice": "deny", "session_id": foreign}),
                           ("clarify.respond", {"request_id": "cl-x", "answer": "x", "session_id": foreign}),
                           ("chat.set_model", {"reasoning": "low", "session_id": foreign}),
                           ("chat.attach", {"kind": "image", "name": "a.png", "data_base64": "iVBO", "session_id": foreign}),
                           ("models.options", {}), ("routines.list", {})]:
                await s.req(op, bot="kami", **kw)
            c = env.clients["kami"]
            allowed = {MAIN_RUNTIME, MAIN_STORED}
            seen = 0
            for method, params in c.calls:
                if method in self.GUARDED:
                    seen += 1
                    self.assertIn(params.get("session_id"), allowed, f"{method} carried {params.get('session_id')}")
                for k, v in params.items():  # and the foreign id appears nowhere but a history read
                    if v == foreign:
                        self.assertEqual(method, "session.history", f"{method}.{k}")
            self.assertGreaterEqual(seen, 7)
            self.assertEqual(len(c.find("prompt.submit")), 1)

    def test_one_gateway_submit_for_chat_or_bound_thread_ticket(self):
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"prompt\.submit", src)), 1)
        sites = re.findall(r"self\._submit\(([^)]*)\)", src)
        self.assertEqual(sites, [
            "conn, main, text, input_id, queued, attachments=attachments, voice=voice_opts",
            "conn, main, relay.PREFIX + ticket, ticket, queued=True",
        ])

    def test_bridge_makes_no_model_or_http_call(self):
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        # Whole words: the gateway's own `open_requests` snapshot key is not the `requests` library.
        for needle in ("urllib.request", "requests", "httpx", "aiohttp"):
            self.assertIsNone(re.search(rf"\b{re.escape(needle)}\b", src), needle)
        # `openai` (voice notice, rule 54) and `anthropic` (Hermes `session_model_usage.billing_provider` slug)
        # appear as provider ids only: neither client library is ever imported or called.
        # One exception, the quoted host name `.openai.azure.com`: rule 126 compares an address from the settings with it, as
        # Hermes gives such a host the OpenAI key. It is text only, nothing connects to it from here.
        client = r"\b(?:import openai|from openai|openai\.(?!azure\.com\"))"
        self.assertIsNone(re.search(client, src))
        for use in ("import openai", "from openai import OpenAI", "openai.chat.completions", "openai.AzureOpenAI(", "openai.azure.chat"):
            self.assertIsNotNone(re.search(client, use), use)
        self.assertIsNone(re.search(r"\b(?:import anthropic|from anthropic|anthropic\.)", src))
        # HTTP stays in the audited voice, emoji, cloud, ACP and rule 102 component metadata readers.
        # tests/test_omher_boundary.py pins each function and connection type.
        self.assertEqual(
            re.findall(r"^\s*import http\.client$", src, re.M),
            ["    import http.client"] * 5,
        )

    def test_the_only_programs_it_runs_are_read_only_git_one_gh_read_and_hermes_restart(self):
        """BOUNDARY rules 10, 21 and 29: `git` reads in _git, `gh pr view` in gh_pr_view (RunsPr pins its argv), and
        Hermes' own `gateway restart` for one bot in run_hermes_restart (RestartArgv pins its argv)."""
        import ast
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        uses = []
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for n in ast.walk(fn):
                    if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "subprocess" \
                            and n.attr in ("run", "Popen", "call", "check_call", "check_output"):
                        uses.append(fn.name)
        # _hermes_run: rule 24's one `hermes -p <bot> cron create` for the briefing (test_brief_setup pins its argv);
        # _run_usage_cli: read-only `ocx status --json` / `agy usage --json` quota probes for Settings › Usage;
        # _run_hermes_argv: rule 41's `hermes -p <bot> mcp install|login|remove <name>` (test_apps pins its argv) and
        # rule 44's `hermes -p default profile create <name> --no-alias` (test_bot_create pins it), each built by its own
        # checked argv function; _run_omh: rules 43, 44 and 77's read-only `omh` argvs from OMH_READS and rule 44's `omh apply` (test_platforms
        # and test_bot_create pin the table); _windows_kill_tree: rule 48's one fixed System32 `taskkill.exe /T /F /PID <pid>` that
        # `_stop_run` runs on Windows (test_stop_run pins its argv); _git_capped: the argv _git built, read with an
        # output cap (rule 62's one `git status`; test_folder_git pins that _git is its only caller); run_hermes_kanban:
        # rule 74's `hermes -p <bot> kanban list|show|comment|unblock` (test_kanban_items pins kanban_argv);
        # _git_ship and _ship_gh: rule 93's ship row, the only git writes and `gh auth status` / `gh pr create`
        # (test_diff_ship runs them against real repositories);
        # _run_gh_capped: rule 117's read-only PR inspection; _probe_agent_version: rule 118's allow-listed `--version`
        # Rule 96: one fixed interpreter/script; no profile or request data in argv.
        backend = next(fn for fn in tree.body if isinstance(fn, ast.FunctionDef) and fn.name == "_suggestion_profile_backend")
        call, = [n for n in ast.walk(backend) if isinstance(n, ast.Call) and ast.unparse(n.func) == "subprocess.run"]
        self.assertEqual([ast.unparse(arg) for arg in call.args],
                         ["[sys.executable, '-B', '-P', '-X', 'utf8', '-c', _SUGGESTION_PROFILE_SCRIPT]"])
        self.assertNotIn("shell", [kw.arg for kw in call.keywords])
        self.assertEqual(uses, ["_suggestion_profile_backend", "_git", "_git_capped", "_git_ship", "_ship_gh", "_run_gh_capped", "_run_omh", "_run_usage_cli", "_hermes_run", "gh_pr_view",
                                "run_hermes_restart", "_windows_kill_tree", "_run_hermes_argv", "run_hermes_kanban", "_probe_agent_version"])
        self.assertNotIn("create_subprocess", src)
        self.assertNotIn("os.system", src)
        self.assertEqual(ob.GIT_READS, {("worktree", "list"), ("rev-parse",), ("status",), ("diff",), ("log",),
                                        ("merge-base",), ("version",), ("config",)})
        for bad in (["push"], ["commit", "-m", "x"], ["checkout", "main"], ["worktree", "add", "x"], ["reset", "--hard"],
                    ["apply"], ["clean", "-fd"], ["config", "user.name", "x"], ["config", "--list"],
                    ["config", "--get-regexp", "x"]):
            with self.assertRaises(ValueError, msg=bad):
                ob._git(bad, ".")


class FolderChats(BridgeCase):
    """SESSIONS > oh-my-hermes: a Hermes chat in a picked folder, through the same event path as the bot chat."""

    async def test_open_send_events_answer_and_close(self):
        with tempfile.TemporaryDirectory() as folder:
            async with self.connected(Env()) as (env, s):
                r = await s.req("folder.open", bot="kami", cwd=folder)
                self.assertTrue(r["ok"], r)
                fid = r["result"]["session"]
                self.assertEqual(r["result"]["cwd"], folder)
                c = env.clients["kami"]
                create = c.find("session.create")
                self.assertEqual(len(create), 1)
                self.assertEqual(create[0]["cwd"], folder)
                self.assertTrue(create[0]["cwd_explicit"])
                self.assertEqual(create[0]["title"], "omher · " + Path(folder).name)
                self.assertEqual(c.find("session.list"), [])  # never looks for or touches the Bot Chat

                await s.req("chat.send", bot="kami", session=fid, text="list the files")
                sub = c.find("prompt.submit")
                self.assertEqual([x["session_id"] for x in sub], ["rt-folder-0"])
                # the folder chat's events carry its id; the main chat's do not
                c.push("message.start", {}, sid="rt-folder-0")
                c.push("tool.start", {"tool_id": "t1", "name": "terminal", "args": {"command": "ls"}}, sid="rt-folder-0")
                c.push("approval.request", {"prompt_id": "ap9", "command": "rm x", "description": "Delete", "choices": ["once", "deny"]},
                       sid="rt-folder-0", execution_generation=2)
                await s.until(lambda ev: any(e["event"] == "approval.request" for e in ev))
                folder_ev = [e for e in s.events if e["event"] in ("turn.start", "tool.start", "approval.request")]
                self.assertTrue(all(e.get("session") == fid for e in folder_ev), folder_ev)
                self.assertNotIn("bot.status", [e["event"] for e in s.events if e.get("session")])
                r = await s.req("approval.respond", bot="kami", session=fid, request_id="ap9", choice="once")
                self.assertTrue(r["ok"], r)
                self.assertEqual(c.find("approval.respond")[-1], {"session_id": "rt-folder-0", "prompt_id": "ap9", "choice": "once",
                                                                  "execution_generation": 2})
                await s.req("chat.interrupt", bot="kami", session=fid)
                self.assertEqual(c.find("session.interrupt")[-1]["session_id"], "rt-folder-0")
                c.push("message.complete", {"text": "two files", "status": "complete"}, sid="rt-folder-0")
                await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
                msg = [e for e in s.events if e["event"] == "message"][0]
                self.assertEqual((msg["session"], msg["text"]), (fid, "two files"))

                self.assertTrue((await s.req("folder.close", bot="kami", session=fid))["ok"])
                self.assertEqual(c.find("session.detach"), [{"session_id": "rt-folder-0", "subscription_id": "sub-folder-0",
                                                             "end_reason": "omher_close"}])
                self.assertEqual(c.find("session.close"), [])
                r = await s.req("chat.send", bot="kami", session=fid, text="again")
                self.assertEqual(r["error"]["code"], "not_found")
                self.assertEqual(len(c.find("prompt.submit")), 1)

    async def test_close_ends_the_hermes_conversation_on_a_gateway_without_session_close(self):
        """Hermes 0.23's gateway has `session.detach` and no `session.close`: closing the folder chat detaches the
        subscription `session.create` gave, as a close (`end_reason`), so Hermes ends the conversation, and the
        close reports no error. A gateway that has no `session.detach` gets `session.close`, as before."""
        with tempfile.TemporaryDirectory() as folder:
            async with self.connected(Env()) as (env, s):  # the canonical gateway: no session.close at all
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                c = env.clients["kami"]
                r = await s.req("folder.close", bot="kami", session=fid)
                self.assertTrue(r["ok"], r)
                self.assertEqual([m for m, _ in c.calls if m in ("session.detach", "session.close")], ["session.detach"])
                self.assertEqual(c.find("session.detach")[0], {"session_id": "rt-folder-0", "subscription_id": "sub-folder-0",
                                                               "end_reason": "omher_close"})
            async with self.connected(Env(lacks={"session.detach"}, legacy=True)) as (env, s):
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                c = env.clients["kami"]
                r = await s.req("folder.close", bot="kami", session=fid)
                self.assertTrue(r["ok"], r)
                self.assertEqual([m for m, _ in c.calls if m in ("session.detach", "session.close")], ["session.detach", "session.close"])
                self.assertEqual(c.find("session.close"), [{"session_id": "rt-folder-0"}])
            # any other refusal of the detach is the close's error, and nothing else is tried
            async with self.connected(Env()) as (env, s):
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                c = env.clients["kami"]
                real_rpc = c.rpc

                async def refuse(method, **params):
                    if method == "session.detach":
                        c.calls.append((method, params))
                        raise GatewayRPCError("invalid_params")
                    return await real_rpc(method, **params)

                c.rpc = refuse
                r = await s.req("folder.close", bot="kami", session=fid)
                self.assertEqual(r["error"]["code"], "invalid_params")
                self.assertEqual(c.find("session.close"), [])

    async def test_hermes_titles_reach_the_folder_chat_and_the_create_name_does_not(self):
        with tempfile.TemporaryDirectory() as folder:
            async with self.connected(Env()) as (env, s):
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                c = env.clients["kami"]
                c.push("session.title", {"session_id": "rt-folder-0", "title": "omher · " + Path(folder).name}, sid="rt-folder-0")
                c.push("session.title", {"session_id": "rt-folder-0", "title": "Fix the  login\nredirect"}, sid="rt-folder-0")
                c.push("session.title", {"session_id": "main", "title": "Bot Chat"})
                await s.until(lambda ev: any(e["event"] == "session.title" for e in ev))
                titles = [e for e in s.events if e["event"] == "session.title"]
                self.assertEqual([(e["bot"], e["session"], e["title"]) for e in titles], [("kami", fid, "Fix the login redirect")])

    async def test_refuses_bad_folders_and_foreign_ids(self):
        async with self.connected(Env()) as (env, s):
            for cwd in (None, "", "relative/dir", "/no/such/folder/x9", 5):
                r = await s.req("folder.open", bot="kami", cwd=cwd)
                self.assertEqual(r["error"]["code"], "bad_request", cwd)
            for op, kw in (("chat.send", {"text": "x"}), ("chat.interrupt", {}), ("folder.close", {}),
                           ("approval.respond", {"request_id": "a", "choice": "deny"})):
                for sid in ("20261108_235229_aaaf70c4", MAIN_RUNTIME, "rt-folder-0", 3):
                    r = await s.req(op, bot="kami", session=sid, **kw)
                    self.assertEqual(r["error"]["code"], "not_found", (op, sid))
            c = env.clients["kami"]
            self.assertEqual(c.find("prompt.submit"), [])
            self.assertEqual(c.find("session.close"), [])
            self.assertEqual(c.find("session.create"), [])

    async def test_folder_chat_asks_share_the_needs_you_path(self):
        """A folder chat's asks take the main chat's path: clarify_batch on submit, an interview answered by
        clarify.lock per question, timeouts and expiry, all tagged with the folder chat and kept apart from
        the main chat's."""
        with tempfile.TemporaryDirectory() as folder:
            async with Env(caps={"canonical_clarify_batch": True}) as env:
                t = [1000.0]
                env.bridge.clock = lambda: t[0]
                s = await self.open(env)
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                c = env.clients["kami"]
                self.assertTrue((await s.req("chat.send", bot="kami", session=fid, text="plan it"))["ok"])
                self.assertEqual([(p["session_id"], p.get("clarify_batch")) for p in c.find("prompt.submit")],
                                 [("rt-folder-0", True)])
                c.events.put_nowait({"jsonrpc": "2.0", "id": "srq-f", "method": "clarify",
                                     "params": {"session_id": "rt-folder-0", "timeout_s": 120,
                                                "questions": NeedsYou.QUESTIONS[:2]}})
                c.push("approval.request", {"prompt_id": "apf", "command": "rm x", "choices": ["once", "deny"],
                                            "timeout_s": 30}, sid="rt-folder-0", execution_generation=3)
                await s.until(lambda ev: any(e["event"] == "approval.request" for e in ev))
                await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
                iv = [e for e in s.events if e["event"] == "clarify.request"][0]
                self.assertEqual((iv["session"], iv["request_id"], iv["timeout_s"]), (fid, "srq-f", 120))
                self.assertEqual([q["qid"] for q in iv["questions"]], ["q1", "q2"])
                # answered without `session`, the id is the main chat's business: no lock, nothing reaches the folder chat
                await s.req("clarify.respond", bot="kami", request_id="srq-f", answers={"q1": "x"})
                self.assertEqual(c.find("clarify.lock"), [])
                self.assertEqual({p["session_id"] for p in c.find("clarify.respond")}, {MAIN_RUNTIME})
                r = await s.req("clarify.respond", bot="kami", session=fid, request_id="srq-f",
                                answers={"q1": "Users", "q2": None})
                self.assertTrue(r["ok"], r)
                self.assertEqual(c.find("clarify.lock"), [
                    {"request_id": "srq-f", "question_id": "q1", "answer": "Users"},
                    {"request_id": "srq-f", "question_id": "q2", "answer": None}])
                self.assertNotIn("rt-folder-0", {p["session_id"] for p in c.find("clarify.respond")})
                # the approval goes unanswered past its 30 s: settled -> expired as a timeout, tagged
                t[0] = 1031.0
                c.push("approval.settled", {"prompt_id": "apf"}, sid="rt-folder-0")
                await s.until(lambda ev: any(e["event"] == "prompt.expired" for e in ev))
                exp = [e for e in s.events if e["event"] == "prompt.expired"]
                self.assertEqual([(e["request_id"], e["reason"], e.get("session")) for e in exp], [("apf", "timeout", fid)])

    async def test_gateway_loss_closes_folder_chats(self):
        with tempfile.TemporaryDirectory() as folder:
            async with self.connected(Env()) as (env, s):
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                c = env.clients["kami"]
                c.push("message.start", {}, sid="rt-folder-0")
                await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
                c.events.put_nowait(GatewayClientError("gateway went away"))
                await s.until(lambda ev: any(e["event"] == "folder.closed" for e in ev))
                end = [e for e in s.events if e["event"] == "turn.end" and e.get("session") == fid]
                self.assertEqual(end[0]["outcome"], "error")


class Attach(BridgeCase):
    """chat.attach: Hermes' own attach calls, in the main chat only, with the bytes the app sent."""

    async def test_each_kind_takes_its_hermes_call_with_the_main_id(self):
        async with self.connected(Env()) as (env, s):
            img = await s.req("chat.attach", bot="kami", kind="image", name="a.png", data_base64="iVBO")
            pdf = await s.req("chat.attach", bot="kami", kind="pdf", name="r.pdf", data_base64="JVBERi0=")
            fil = await s.req("chat.attach", bot="kami", kind="file", name="clip.mp4", data_base64="AAAA",
                              session_id="20261108_235229_aaaf70c4", path="/etc/hosts")
            self.assertEqual(img["result"], {"kind": "image", "name": "a.png", "text": "[User attached image: upload_1.png]",
                                             "ref_text": ""})
            self.assertEqual((pdf["result"]["kind"], pdf["result"]["ref_text"]), ("pdf", "@file:attachments/r.pdf"))
            self.assertEqual(fil["result"]["ref_text"], "@file:attachments/clip.mp4")
            c = env.clients["kami"]
            self.assertEqual(c.find("image.attach_bytes"), [{"session_id": MAIN_RUNTIME, "content_base64": "iVBO", "filename": "a.png"}])
            # the client's session_id and path are never forwarded: bytes only, main chat only
            self.assertEqual(c.find("file.attach"), [
                {"session_id": MAIN_RUNTIME, "name": "r.pdf", "data_url": "data:application/octet-stream;base64,JVBERi0="},
                {"session_id": MAIN_RUNTIME, "name": "clip.mp4", "data_url": "data:application/octet-stream;base64,AAAA"}])
            self.assertEqual(c.find("prompt.submit"), [])  # attaching never sends

    async def test_refusals(self):
        async with self.connected(Env()) as (env, s):
            bad = await s.req("chat.attach", bot="kami", kind="image", name="a.png", data_base64="bad")
            self.assertEqual(bad["error"]["code"], "attach_failed")
            self.assertIn("unsupported image", bad["error"]["message"])
            for kw in ({"kind": "exe", "name": "a", "data_base64": "AA"}, {"kind": "file", "name": "", "data_base64": "AA"},
                       {"kind": "file", "name": "a"}):
                r = await s.req("chat.attach", bot="kami", **kw)
                self.assertEqual(r["error"]["code"], "bad_request", kw)
            big = await s.req("chat.attach", bot="kami", kind="file", name="big.bin", data_base64="A" * (ob.ATTACH_B64_MAX + 4))
            self.assertEqual(big["error"]["code"], "too_big")
            # only the well-formed one reached Hermes
            self.assertEqual([m for m, _ in env.clients["kami"].calls if "attach" in m], ["image.attach_bytes"])

    async def test_canonical_image_attachments_are_forwarded_on_prompt_submit(self):
        """Canonical Hermes image.attach_bytes is staging-only ({path, mime}); chat.attach returns an
        opaque attachment_id and chat.send resolves it into prompt.submit's attachments list."""
        import base64
        png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode()
        jpg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 16).decode()
        webp_b64 = base64.b64encode(b"RIFF\x10\x00\x00\x00WEBP" + b"\x00" * 8).decode()
        data_url_png = f"  data:image/png;base64,{png_b64}"
        with tempfile.TemporaryDirectory() as folder:
            async with self.connected(Env()) as (env, s):
                # warm the connection so env.clients["kami"] exists before installing the canonical RPC hook
                self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
                c = env.clients["kami"]
                orig_rpc = c.rpc
                staged_n = 0

                async def canonical_rpc(method, **params):
                    nonlocal staged_n
                    if method == "image.attach_bytes":
                        c.calls.append((method, params))
                        staged_n += 1
                        ext = Path(params.get("filename") or "x.png").suffix.lower()
                        mime = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}[ext]
                        return {"attached": True, "path": f"/h/cache/images/upload_{staged_n}{ext}",
                                "mime": mime, "text": f"[User attached image: upload_{staged_n}{ext}]"}
                    return await orig_rpc(method, **params)

                c.rpc = canonical_rpc
                # messenger drags: extensionless PNG, Windows .jfif JPEG, WebP misnamed as .png, data-URL PNG
                a1 = await s.req("chat.attach", bot="kami", kind="image", name="pasted", data_base64=png_b64)
                a2 = await s.req("chat.attach", bot="kami", kind="image", name="table.jfif", data_base64=jpg_b64)
                a3 = await s.req("chat.attach", bot="kami", kind="image", name="discord.png", data_base64=webp_b64)
                a4 = await s.req("chat.attach", bot="kami", kind="image", name="clip", data_base64=data_url_png)
                # filenames sent to Hermes match actual magic bytes
                self.assertEqual([p["filename"] for p in c.find("image.attach_bytes")],
                                 ["pasted.png", "table.jpg", "discord.webp", "clip.png"])
                ids = [r["result"]["attachment_id"] for r in (a1, a2, a3, a4)]
                self.assertTrue(all(isinstance(x, str) and x for x in ids))
                # host paths are never exposed back to the page
                for r in (a1, a2, a3, a4):
                    self.assertNotIn("path", r["result"])

                # duplicate attachment_id is refused without consuming the token
                dup = await s.req("chat.send", bot="kami", text="dup", attachment_ids=[ids[0], ids[0]])
                self.assertEqual(dup["error"]["code"], "bad_request")

                # cross-session replay: an image staged on main is refused on a folder chat
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                cross = await s.req("chat.send", bot="kami", session=fid, text="steal", attachment_ids=[ids[0]])
                self.assertEqual(cross["error"]["code"], "bad_request")

                # send a1 + a2; leave a3 + a4 unused to verify abandoned attaches never leak to later sends
                sent = await s.req("chat.send", bot="kami", text="[User attached image: upload_1.png]",
                                   attachment_ids=ids[:2])
                self.assertTrue(sent["ok"])
                submits = c.find("prompt.submit")
                self.assertEqual(submits[-1]["attachments"], [
                    {"path": "/h/cache/images/upload_1.png", "mime": "image/png"},
                    {"path": "/h/cache/images/upload_2.jpg", "mime": "image/jpeg"},
                ])

                # single-use: re-sending a consumed id is refused
                reused = await s.req("chat.send", bot="kami", text="again", attachment_ids=[ids[0]])
                self.assertEqual(reused["error"]["code"], "bad_request")

                # plain message afterwards does not pick up abandoned a3/a4: it says it takes none. A submit without the
                # field takes every staged picture (session_controls.submission), and an empty list is refused
                plain = await s.req("chat.send", bot="kami", text="plain text")
                self.assertTrue(plain["ok"])
                self.assertEqual(c.find("prompt.submit")[-1].get("attachments", "missing"), None)

                # >10 image attachments per message is refused without burning the staged tokens
                many = []
                for i in range(ob.MAX_PROMPT_ATTACHMENTS + 1):
                    r = await s.req("chat.attach", bot="kami", kind="image", name=f"m{i}.png", data_base64=png_b64)
                    many.append(r["result"]["attachment_id"])
                over = await s.req("chat.send", bot="kami", text="too many", attachment_ids=many)
                self.assertEqual(over["error"]["code"], "bad_request")
                ok10 = await s.req("chat.send", bot="kami", text="exact 10", attachment_ids=many[:ob.MAX_PROMPT_ATTACHMENTS])
                self.assertTrue(ok10["ok"])
                self.assertEqual(len(c.find("prompt.submit")[-1]["attachments"]), ob.MAX_PROMPT_ATTACHMENTS)

                # FIFO eviction beyond MAX_STAGED_ATTACHMENTS (64)
                evict_first = (await s.req("chat.attach", bot="kami", kind="image", name="old.png", data_base64=png_b64))["result"]["attachment_id"]
                for i in range(ob.MAX_STAGED_ATTACHMENTS):
                    await s.req("chat.attach", bot="kami", kind="image", name=f"f{i}.png", data_base64=png_b64)
                evicted = await s.req("chat.send", bot="kami", text="old", attachment_ids=[evict_first])
                self.assertEqual(evicted["error"]["code"], "bad_request")

                # disconnect (_drop) clears staged_attachments so pre-disconnect tokens are rejected after reconnect
                pre_drop = (await s.req("chat.attach", bot="kami", kind="image", name="drop.png", data_base64=png_b64))["result"]["attachment_id"]
                await env.bridge._drop(env.bridge.conns["kami"], emit=False)
                self.assertEqual(env.bridge.conns["kami"].staged_attachments, {})
                after_drop = await s.req("chat.send", bot="kami", text="stale", attachment_ids=[pre_drop])
                self.assertEqual(after_drop["error"]["code"], "bad_request")

                # a client-supplied path/unknown id is refused and never reaches prompt.submit
                bogus = await s.req("chat.send", bot="kami", text="hi", attachment_ids=["/etc/passwd"])
                self.assertEqual(bogus["error"]["code"], "bad_request")
                # slash commands cannot carry attachments
                slash = await s.req("chat.send", bot="kami", text="/help", attachment_ids=[ids[2]])
                self.assertEqual(slash["error"]["code"], "bad_request")


class Discovery(unittest.TestCase):
    def test_discover_bots_reads_files(self):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            (home / "config.yaml").write_text("model: plain-model\n")
            (home / "profiles" / "a").mkdir(parents=True)
            (home / "profiles" / "a" / "config.yaml").write_text("model:\n  default: m\n  provider: p\n")
            (home / "profiles" / "a" / "profile.yaml").write_text("display_name: Alpha\ndescription: first\n")
            (home / "profiles" / "junk").mkdir()  # no config.yaml -> not a profile
            bots = {b["name"]: b for b in ob.discover_bots(home)}
            self.assertEqual(set(bots), {"default", "a"})
            self.assertEqual((bots["default"]["display_name"], bots["default"]["model"]), ("Hermes", "plain-model"))
            self.assertEqual((bots["a"]["display_name"], bots["a"]["description"], bots["a"]["provider"]), ("Alpha", "first", "p"))

    def test_parsed_yaml_is_cached_until_the_file_changes(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "config.yaml"
            path.write_text("model: one\n", encoding="utf-8")
            first = ob._load_yaml(path)
            self.assertEqual(first, {"model": "one"})
            self.assertIs(ob._load_yaml(path), first)  # unchanged file: no second parse
            st = path.stat()
            path.write_text("model: two\n", encoding="utf-8")  # same size: only the mtime tells them apart
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
            self.assertEqual(ob._load_yaml(path), {"model": "two"})
            path.unlink()
            self.assertEqual(ob._load_yaml(path), {})


if __name__ == "__main__":
    unittest.main()


class HermesPath(unittest.TestCase):
    """D1: starting a gateway imports Hermes' top-level modules (hermes_dir_acl, …) that its venv does
    not install; the bridge must put the checkout on sys.path even when `hermes_cli` already imports."""

    def test_root_is_added_even_when_hermes_cli_imports(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            path: list = ["/somewhere/site-packages"]
            omher_bridge.ensure_hermes_on_path(Path(d), path)
            self.assertEqual(path[0], d)
            omher_bridge.ensure_hermes_on_path(Path(d), path)
            self.assertEqual(path.count(d), 1)

    def test_missing_root_is_ignored(self):
        import omher_bridge
        path: list = []
        omher_bridge.ensure_hermes_on_path(Path("/nonexistent/hermes-agent"), path)
        self.assertEqual(path, [])

    def test_pm_install_activates_its_committed_dependencies(self):
        import types
        import omher_bridge
        calls: list = []
        envs = types.ModuleType("pm.environments")
        setattr(envs, "activate_dependencies", calls.append)
        with mock.patch.dict(sys.modules, {"pm": types.ModuleType("pm"), "pm.environments": envs}):
            omher_bridge.activate_hermes_dependencies(Path("/h/hermes-agent"))
        self.assertEqual(calls, [Path("/h/hermes-agent")])

    def test_install_without_pm_keeps_its_own_path(self):
        import omher_bridge
        with mock.patch.dict(sys.modules, {"pm": None, "pm.environments": None}):
            omher_bridge.activate_hermes_dependencies(Path("/h/hermes-agent"))

    def test_read_only_uri_survives_odd_folder_names(self):
        import sqlite3
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            # '#', '%' and spaces are legal everywhere; '?' only outside Windows
            folder = Path(d) / ("a b#c%e@f" if os.name == "nt" else "a b#c?d%e@f")
            folder.mkdir()
            db = folder / "state.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE t (x)")
            con.execute("INSERT INTO t VALUES (1)")
            con.commit()
            con.close()
            uri = omher_bridge.ro_uri(db)
            self.assertTrue(uri.startswith("file:///") or uri.startswith("file://"), uri)
            self.assertTrue(uri.endswith("?mode=ro"), uri)
            ro = sqlite3.connect(uri, uri=True)
            try:
                self.assertEqual(ro.execute("SELECT x FROM t").fetchall(), [(1,)])
                with self.assertRaises(sqlite3.OperationalError):
                    ro.execute("INSERT INTO t VALUES (2)")
            finally:
                ro.close()

    def test_default_home_follows_hermes_on_each_platform(self):
        import omher_bridge
        home = omher_bridge.default_hermes_home
        self.assertEqual(home({}, "darwin"), Path.home() / ".hermes")
        self.assertEqual(home({}, "linux"), Path.home() / ".hermes")
        self.assertEqual(home({"LOCALAPPDATA": "C:/Users/k/AppData/Local"}, "win32"),
                         Path("C:/Users/k/AppData/Local") / "hermes")
        self.assertEqual(home({}, "win32"), Path.home() / "AppData" / "Local" / "hermes")
        self.assertEqual(home({"HERMES_HOME": "/srv/h", "LOCALAPPDATA": "C:/L"}, "win32"), Path("/srv/h"))
        self.assertEqual(home({"HERMES_HOME": "  "}, "darwin"), Path.home() / ".hermes")

    def test_a_url_in_the_last_reply_stays_readable(self):
        import omher_bridge
        g = omher_bridge.reply_gist
        self.assertEqual(g("배포가 끝나면 https://omher.app/docs/skills/ 에서 열립니다."),
                         "배포가 끝나면 omher.app/docs/skills 에서 열립니다.")
        long = "See https://github.com/rlaope/oh-my-hermes/pull/2705/files?diff=split&w=1 for the diff."
        self.assertEqual(g(long), "See github.com for the diff.")
        self.assertEqual(g("Link: [the PR](https://x.y/1) is up."), "Link: the PR is up.")

    def test_a_url_stops_at_the_korean_particle_glued_to_it(self):
        g = ob.reply_gist
        self.assertEqual(g("자세한 건 https://github.com/rlaope/oh-my-hermes/pull/2695에서 확인하세요."),
                         "자세한 건 github.com/rlaope/oh-my-hermes/pull/2695에서 확인하세요.")
        # a path over 40 chars is cut to its host, and the particle still stays
        self.assertEqual(g("자세한 건 https://github.com/rlaope/oh-my-hermes/pull/2695/files에서 확인하세요."),
                         "자세한 건 github.com에서 확인하세요.")
        self.assertEqual(g("https://omher.app/docs를 보세요"), "omher.app/docs를 보세요")

    def test_markdown_strip_leaves_underscores_inside_urls(self):
        g = ob.reply_gist
        self.assertEqual(g("Repo: https://github.com/foo_bar/baz_qux is __new__."),
                         "Repo: github.com/foo_bar/baz_qux is new.")
        self.assertEqual(g("**https://x.y/a_b**"), "x.y/a_b")

    def test_files_the_bot_sent_show_as_clip_and_name_never_a_path(self):
        g = ob.reply_gist
        self.assertEqual(g("Here is the chart.\n\nMEDIA:/Users/k/media/chart_v2.png\nMEDIA:/Users/k/report.zip"),
                         "Here is the chart. \U0001f4ce chart_v2.png \U0001f4ce report.zip")
        self.assertEqual(g("MEDIA:C:\\Users\\k\\shot.png"), "\U0001f4ce shot.png")
        self.assertNotIn("/Users/k", g("Done:\nMEDIA:/Users/k/media/a.png"))
        # a MEDIA line inside fenced code is text, as the UI and media.read read it
        self.assertEqual(g("```\nMEDIA:/a/b.png\n```"), "MEDIA:/a/b.png")

    def test_query_and_fragment_are_never_shown(self):
        g = ob.reply_gist
        self.assertEqual(g("Open https://example.com/p?token=abc123 now"), "Open example.com/p now")
        self.assertEqual(g("Open https://example.com?token=abc123"), "Open example.com")
        self.assertEqual(g("See https://x.y/doc#secret-part."), "See x.y/doc.")
        self.assertNotIn("abc123", g("https://a.b/c?x=1&token=abc123#f"))

    def test_trailing_punctuation_and_brackets_stay_outside_the_url(self):
        g = ob.reply_gist
        self.assertEqual(g("(see https://x.y/a)"), "(see x.y/a)")
        self.assertEqual(g("Done: https://x.y/a."), "Done: x.y/a.")
        self.assertEqual(g("Read https://en.wikipedia.org/wiki/Foo_(bar), then go."),
                         "Read en.wikipedia.org/wiki/Foo_(bar), then go.")
        self.assertEqual(g("끝 (https://x.y/a)."), "끝 (x.y/a).")

    def test_a_profile_home_shows_every_bot(self):
        # omher started from a profile-scoped shell (HERMES_HOME=<root>/profiles/kami) must still list the root
        # Hermes and every profile, not only that one profile as "Hermes".
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / ".hermes"
            (root / "profiles" / "kami").mkdir(parents=True)
            (root / "config.yaml").write_text("model: a\n", encoding="utf-8")
            (root / "profiles" / "kami" / "config.yaml").write_text("model: b\n", encoding="utf-8")
            home = omher_bridge.default_hermes_home({"HERMES_HOME": str(root / "profiles" / "kami")}, "darwin")
            self.assertEqual(home, root)
            self.assertEqual([b["name"] for b in omher_bridge.discover_bots(home)], ["default", "kami"])
            # a custom home that only looks like a profile (no root config) is kept as given
            lone = Path(d) / "x" / "profiles" / "p"
            lone.mkdir(parents=True)
            self.assertEqual(omher_bridge.default_hermes_home({"HERMES_HOME": str(lone)}, "darwin"), lone)

    def test_signal_setup_survives_a_loop_without_signal_handlers(self):
        import omher_bridge

        class WindowsLoop:
            def add_signal_handler(self, *a):
                raise NotImplementedError

        omher_bridge._stop_on_signals(WindowsLoop(), asyncio.Event())  # must not raise

    def test_default_root_on_windows_reads_scripts_python(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "hermes-agent"
            (root / "hermes_cli").mkdir(parents=True)
            (root / "venv" / "Scripts").mkdir(parents=True)
            real = sys.executable
            try:
                sys.executable = str(root / "venv" / "Scripts" / "python.exe")
                self.assertEqual(omher_bridge._default_hermes_root(), root)
            finally:
                sys.executable = real

    def test_default_root_comes_from_the_hermes_app_whose_python_runs_the_bridge(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            payload = Path(d) / "Hermes Agent.app" / "Contents" / "Resources" / "agent-payload"
            root = payload / "hermes-agent"
            (root / "hermes_cli").mkdir(parents=True)
            exe = payload / "tools" / "python-3.14.9" / "bin" / "python3"
            manifest = payload / "manifest.json"
            home = Path(d) / "home"
            with mock.patch.object(sys, "executable", str(exe)), \
                    mock.patch.dict(os.environ, {"HERMES_HOME": str(home)}):
                manifest.write_text(json.dumps({"repo": "hermes-agent"}), encoding="utf-8")
                self.assertEqual(omher_bridge._default_hermes_root(), root)
                # a manifest that is damaged or names a folder outside the app is not followed
                for bad in ("{", "[]", "{}", '{"repo": 3}', '{"repo": ".."}', '{"repo": "/tmp"}', '{"repo": "a/b"}',
                            '{"repo": "gone"}'):
                    manifest.write_text(bad, encoding="utf-8")
                    self.assertEqual(omher_bridge._default_hermes_root(), home / "hermes-agent", bad)

    @unittest.skipIf(os.name == "nt", "the app's launcher is a POSIX script")
    def test_the_hermes_command_of_the_app_is_found_without_a_path(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            for parent, found in (("agent-payload", True), ("elsewhere", False)):
                root = Path(d) / parent / "hermes-agent"
                root.mkdir(parents=True)
                launcher = root.parent / "bin" / "hermes"
                launcher.parent.mkdir()
                launcher.write_text("#!/bin/sh\n", encoding="utf-8")
                launcher.chmod(0o755)
                got = omher_bridge.hermes_path(which=lambda _: None, root=root)
                self.assertEqual(got, str(launcher) if found else None)

    def test_default_root_comes_from_the_interpreter_venv(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "hermes-agent"
            (root / "hermes_cli").mkdir(parents=True)
            (root / "venv" / "bin").mkdir(parents=True)
            fake = root / "venv" / "bin" / "python"
            real = sys.executable
            try:
                sys.executable = str(fake)
                self.assertEqual(omher_bridge._default_hermes_root(), root)
            finally:
                sys.executable = real


class ToolDetail(unittest.TestCase):
    """The activity line shows what actually ran, not Hermes' summary ("date + 1 command")."""

    def test_terminal_shows_the_real_command(self):
        import omher_bridge
        self.assertEqual(omher_bridge.tool_detail("terminal", {"command": "date &&\n  sw_vers -productVersion"},
                                                  "date + 1 command"), "date && sw_vers -productVersion")

    def test_terminal_preview_masks_before_clipping_the_command_or_its_fallback(self):
        # The token would be too short to recognise if the preview were clipped first.
        prefix = "echo " + "u" * 148 + " "
        code = prefix + "ghp_" + "X" * 36
        for args, context in (({"command": code}, "ignored"), ({}, code), ({"command": " "}, code)):
            self.assertEqual(ob.tool_detail("terminal", args, context), prefix + "••••")
        self.assertEqual(ob.tool_detail("terminal", {}, "env pass\x1b[31mword=sample\x1b[0m\n  date"),
                         "env password=•••• date")
        self.assertEqual(ob.tool_detail("terminal", {"command": "echo ghp_XXXX\n" + "X" * 32}, ""), "echo ••••")

    def test_path_url_query_and_helper_goal(self):
        import omher_bridge
        self.assertEqual(omher_bridge.tool_detail("read_file", {"path": "gateway/run.py"}, "run.py"), "gateway/run.py")
        self.assertEqual(omher_bridge.tool_detail("web_extract", {"urls": ["https://a.b/c"]}, "a.b"), "https://a.b/c")
        self.assertEqual(omher_bridge.tool_detail("delegate_task", {"tasks": [{"goal": "Fix A"}, {"goal": "Fix B"}]},
                                                  "2 tasks"), "Fix A (+1 more)")

    def test_rename_shows_both_names_never_the_path(self):
        args = {"path": "pkg/core.py", "line": 3, "symbol": "LIMIT", "new_name": "CAP"}
        self.assertEqual(ob.tool_detail("lsp_rename", args, "pkg/core.py"), "LIMIT → CAP")
        self.assertEqual(ob.tool_detail("lsp_rename", {**args, "apply": True}, ""), "LIMIT → CAP")
        # nothing is written then, so the line does not claim a rename
        self.assertEqual(ob.tool_detail("lsp_rename", {**args, "apply": False}, ""), "LIMIT → CAP (preview)")
        # without both names no line at all: Hermes' own preview is the path, which reads as a renamed file
        for bad in ({}, {**args, "symbol": " "}, {**args, "new_name": None}, {**args, "new_name": ["CAP"]}):
            self.assertEqual(ob.tool_detail("lsp_rename", bad, "pkg/core.py"), "")

    def test_rename_masks_cleans_and_bounds_each_name(self):
        key = "ghp_" + "X" * 36
        self.assertEqual(ob.tool_detail("lsp_rename", {"symbol": key, "new_name": "a\x1b[31mb\n c"}, ""), "•••• → ab c")
        longest = ob.tool_detail("lsp_rename", {"symbol": "a" * 500, "new_name": "b" * 500, "apply": False}, "")
        self.assertEqual(longest, "a" * 59 + "… → " + "b" * 59 + "… (preview)")
        self.assertLess(len(longest), ob.TOOL_DETAIL_MAX)

    def test_unknown_tool_or_missing_arg_keeps_hermes_context_and_clips(self):
        import omher_bridge
        self.assertEqual(omher_bridge.tool_detail("mystery", {}, "ctx"), "ctx")
        self.assertEqual(omher_bridge.tool_detail("terminal", {}, "fallback"), "fallback")
        self.assertEqual(len(omher_bridge.tool_detail("terminal", {"command": "x" * 500}, "")), 160)


class OriginLinks(unittest.TestCase):
    """Elsewhere sessions link to their thread; the origin comes from the profile's state.db, read-only."""

    def _db(self, d: Path, rows, messages=()):
        import sqlite3
        con = sqlite3.connect(d / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, origin_json TEXT)")
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL)")
        con.executemany("INSERT INTO sessions VALUES (?, ?)", [(i, json.dumps(o) if o else None) for i, o in rows])
        con.executemany("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)", messages)
        con.commit()
        con.close()

    def test_last_reply_is_the_bots_latest_answer_as_plain_text(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            self._db(Path(d), [("s1", {"platform": "slack", "chat_id": "C1"}), ("s2", None)], [
                ("s1", "assistant", "old answer", 1.0),
                ("s1", "user", "question", 2.0),
                ("s1", "assistant", "**배포 끝났습니다.** <@U1> [PR](https://x/y)를 보세요.\n\n- detail", 3.0),
                ("s1", "assistant", "   ", 4.0),
                ("s2", "user", "only a question", 1.0),
            ])
            f = omher_bridge.read_session_facts(Path(d), ["s1", "s2"])
        self.assertEqual(f["s1"]["last_reply"], "배포 끝났습니다. PR를 보세요.")
        self.assertEqual(f["s1"]["last_reply_at"], 3.0)
        self.assertNotIn("s2", f)

    def test_reply_gist_clips_at_a_sentence(self):
        import omher_bridge
        long = "첫 문장입니다. " * 10 + "x" * 300
        g = omher_bridge.reply_gist(long, n=100)
        self.assertTrue(g.endswith("다."), g)
        self.assertLessEqual(len(g), 100)
        self.assertEqual(omher_bridge.reply_gist("y" * 300, n=50), "y" * 50 + "…")

    def test_slack_and_discord_links_and_places(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            self._db(Path(d), [
                ("s1", {"platform": "slack", "chat_id": "C9", "chat_name": "product-web", "thread_id": "1794186944.520669",
                        "guild_id": "T5"}),
                ("d1", {"platform": "discord", "chat_id": "456", "guild_id": "123",
                        "chat_name": "Oh-My-Hermes Community / #cron / long thread title"}),
                ("c1", None),
            ])
            o = omher_bridge.read_origins(Path(d), ["s1", "d1", "c1", "missing"])
        self.assertEqual(set(o), {"s1", "d1"})
        self.assertEqual(omher_bridge.origin_link("slack", o["s1"]),
                         ("slack://channel?team=T5&id=C9&thread_ts=1794186944.520669", "#product-web"))
        self.assertEqual(omher_bridge.origin_link("discord", o["d1"]), ("https://discord.com/channels/123/456", "#cron"))
        self.assertEqual(omher_bridge.origin_link("cron", {}), (None, None))

    def test_db_is_opened_read_only(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            self._db(Path(d), [("s1", {"platform": "slack", "chat_id": "C1"})])
            before = (Path(d) / "state.db").stat().st_mtime_ns
            omher_bridge.read_origins(Path(d), ["s1"])
            self.assertEqual((Path(d) / "state.db").stat().st_mtime_ns, before)

    def test_missing_db_gives_nothing(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(omher_bridge.read_origins(Path(d), ["x"]), {})


class LinkPlaces(unittest.TestCase):
    """links.places: channel names for Slack / Discord link chips, from the bot's own sessions' origins, read-only."""

    def _db(self, d: Path, origins, messages=False):
        import sqlite3
        con = sqlite3.connect(d / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, origin_json TEXT)")
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT)")
        con.executemany("INSERT INTO sessions VALUES (?, ?)",
                        [(f"s{i}", o if isinstance(o, str) or o is None else json.dumps(o)) for i, o in enumerate(origins)])
        if messages:
            con.execute("INSERT INTO messages (session_id, role, content) VALUES ('s0', 'user', '#secret-channel C9')")
        con.commit()
        con.close()

    def test_names_slack_and_discord_channels_by_id(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            self._db(Path(d), [
                {"platform": "slack", "chat_id": "C0000000001", "chat_name": "docs-harness-ai-agent-loop", "thread_id": "1.2"},
                {"platform": "slack", "chat_id": "C2", "chat_name": "#already-hashed"},
                {"platform": "slack", "chat_id": "D0000000001", "chat_name": "Slack", "chat_type": "dm"},
                {"platform": "discord", "chat_id": "1100000000000000020", "parent_chat_id": "1100000000000000010",
                 "chat_name": "Oh-My-Hermes Community / #cron / https://github.com/x 이 피알 확인"},
                {"platform": "discord", "chat_id": "77", "chat_name": "#general"},
                {"platform": "telegram", "chat_id": "5", "chat_name": "Reading"},
                {"platform": "slack", "chat_id": "bad id!", "chat_name": "x"},
                {"platform": "slack", "chat_id": "C3"},
                "not json", None,
            ], messages=True)
            p = omher_bridge.read_link_places(Path(d))
        self.assertEqual(p["slack"], {"C0000000001": "#docs-harness-ai-agent-loop", "C2": "#already-hashed"})
        self.assertEqual(p["discord"], {"1100000000000000020": "#cron", "1100000000000000010": "#cron", "77": "#general"})
        self.assertEqual(set(p), {"slack", "discord"})

    def test_newest_session_wins_and_names_are_short(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            self._db(Path(d), [{"platform": "slack", "chat_id": "C1", "chat_name": "old-name"},
                               {"platform": "slack", "chat_id": "C1", "chat_name": "new-name"},
                               {"platform": "slack", "chat_id": "C2", "chat_name": "x" * 200}])
            p = omher_bridge.read_link_places(Path(d))
        self.assertEqual(p["slack"]["C1"], "#new-name")
        self.assertEqual(len(p["slack"]["C2"]), 60)

    def test_read_only_missing_db_and_no_message_read(self):
        import omher_bridge
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(omher_bridge.read_link_places(Path(d)), {"slack": {}, "discord": {}})
            self._db(Path(d), [{"platform": "slack", "chat_id": "C1", "chat_name": "a"}], messages=True)
            before = (Path(d) / "state.db").stat().st_mtime_ns
            omher_bridge.read_link_places(Path(d))
            self.assertEqual((Path(d) / "state.db").stat().st_mtime_ns, before)
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        body = src[src.index("def read_link_places"):src.index("def reply_block")]
        self.assertNotIn("messages", body.split('"""')[2])  # the query reads sessions only
        for bad in ("urllib", "http", "socket", "subprocess", ".write", "INSERT", "UPDATE", "DELETE"):
            self.assertNotIn(bad, body.split('"""')[2], bad)

    def test_op_is_registered(self):
        import omher_bridge as ob
        self.assertIn("links.places", ob.Bridge(token=TOKEN, hermes_home=Path(tempfile.gettempdir())).ops)


PNG_1PX = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/"
           "iZk9HQAAAABJRU5ErkJggg==")


class BotIdentity(BridgeCase):
    """Rename and picture: the only profile writes, both presentation-only; facts are read-only."""

    async def test_rename_sets_only_the_display_name_and_keeps_the_rest(self):
        async with self.connected(Env()) as (env, s):
            meta = env.home / "profiles" / "kami" / "profile.yaml"
            r = await s.req("bots.rename", bot="kami", name="  Kami   the Helper ")
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"]["display_name"], "Kami the Helper")
            text = meta.read_text(encoding="utf-8")
            self.assertIn("display_name: Kami the Helper", text)
            self.assertIn("Kami bot", text)  # the description written by Env survives
            await s.until(lambda ev: any(e["event"] == "bots.update" and e["bot"] == "kami" for e in ev))
            bots = (await s.req("bots.list"))["result"]["bots"]
            self.assertEqual(next(b for b in bots if b["name"] == "kami")["display_name"], "Kami the Helper")
            self.assertTrue((env.home / "profiles" / "kami").is_dir())  # the id and folder never move
            # empty goes back to the profile's own name
            r = await s.req("bots.rename", bot="kami", name="")
            self.assertEqual(r["result"]["display_name"], "Kami")
            self.assertNotIn("display_name", meta.read_text(encoding="utf-8"))

    async def test_rename_refuses_bad_input(self):
        async with self.connected(Env()) as (env, s):
            for name, code in [("x" * 65, "bad_request"), (12, "bad_request")]:
                r = await s.req("bots.rename", bot="kami", name=name)
                self.assertEqual(r["error"]["code"], code)
            r = await s.req("bots.rename", bot="ghost", name="x")
            self.assertEqual(r["error"]["code"], "unknown_bot")
            self.assertFalse((env.home / "profiles" / "kami" / "profile.yaml").read_text(encoding="utf-8").count("display_name"))

    async def test_picture_goes_through_hermes_set_asset_when_the_gateway_runs(self):
        async with self.connected(Env()) as (env, s):
            r = await s.req("bots.set_avatar", bot="kami", data=PNG_1PX)
            self.assertTrue(r["ok"], r)
            calls = env.clients["kami"].find("profiles.set_asset")
            self.assertEqual(calls, [{"name": "kami", "asset": "avatar", "data": PNG_1PX}])
            r = await s.req("bots.set_avatar", bot="kami", clear=True)
            self.assertEqual(env.clients["kami"].find("profiles.set_asset")[-1], {"name": "kami", "asset": "avatar", "clear": True})

    async def test_picture_is_written_the_same_way_when_the_gateway_is_down(self):
        async with self.connected(Env(fail=("kami",))) as (env, s):
            r = await s.req("bots.set_avatar", bot="kami", data=PNG_1PX)
            self.assertTrue(r["ok"], r)
            pic = env.home / "profiles" / "kami" / "assets" / "avatar.png"
            self.assertTrue(pic.read_bytes().startswith(b"\x89PNG"))
            self.assertIsInstance(r["result"]["avatar_rev"], int)
            got = (await s.req("bots.avatar", bot="kami"))["result"]
            self.assertEqual(got["data"], PNG_1PX)
            bots = (await s.req("bots.list"))["result"]["bots"]
            self.assertEqual(next(b for b in bots if b["name"] == "kami")["avatar_rev"], r["result"]["avatar_rev"])
            # not an image: refused, the old picture stays
            bad = "data:image/png;base64," + __import__("base64").b64encode(b"GIF89a....").decode()
            r = await s.req("bots.set_avatar", bot="kami", data=bad)
            self.assertEqual(r["error"]["code"], "bad_request")
            self.assertTrue(pic.is_file())
            r = await s.req("bots.set_avatar", bot="kami", data="https://example.com/x.png")
            self.assertEqual(r["error"]["code"], "bad_request")
            await s.req("bots.set_avatar", bot="kami", clear=True)
            self.assertFalse(pic.exists())
            self.assertEqual((await s.req("bots.avatar", bot="kami"))["result"], {"rev": None, "data": None})

    async def test_info_counts_sessions_per_place_from_a_read_only_db(self):
        import sqlite3
        async with Env() as env:
            d = env.home / "profiles" / "kami"
            con = sqlite3.connect(d / "state.db")
            con.execute("CREATE TABLE sessions (id TEXT, source TEXT, started_at REAL, last_activity_at REAL)")
            con.executemany("INSERT INTO sessions VALUES (?,?,?,?)", [
                ("a", "slack", 100.0, 150.0), ("b", "slack", 200.0, None), ("c", "discord", 50.0, 400.0),
                ("d", "subagent", 10.0, 900.0), ("e", "tui", 5.0, 999.0)])
            con.commit()
            con.close()
            (d / "skills" / "x").mkdir(parents=True)
            (d / "skills" / "x" / "SKILL.md").write_text("x")
            before = (d / "state.db").stat().st_mtime_ns
            s = await self.open(env)
            r = (await s.req("bots.info", bot="kami"))["result"]
            self.assertEqual(r["places"], {"slack": 2, "discord": 1})
            self.assertEqual(list(r["places"]), ["slack", "discord"])  # most first
            self.assertEqual((r["first_active"], r["last_active"]), (50.0, 400.0))  # subagent/tui ignored
            self.assertEqual((r["skills"], r["routines"]), (1, 0))
            self.assertEqual((d / "state.db").stat().st_mtime_ns, before)
            r = (await s.req("bots.info", bot="default"))["result"]
            self.assertEqual(r["places"], {})


class Skills(BridgeCase):
    """`skills.list`: each skill's `/command` slug and one-line description from its SKILL.md frontmatter, read-only."""

    FILES = {
        "plan/SKILL.md": "---\nname: plan\ndescription: Plan the work before doing it.\n---\n# Plan\n",
        "dev/review/SKILL.md": '---\nname: "review"\ndescription: "Review a diff: \\"axes\\" first"\n---\n',
        "quoted/SKILL.md": "---\nname: 'it''s'\ndescription: 'Single quoted'\n---\n",
        "folded/SKILL.md": "---\nname: folded\ndescription: >\n  First line of a folded text\n  second line\nlicense: MIT\n---\n",
        "literal/SKILL.md": "---\ndescription: |\n  Literal first line\n  more\n---\n",  # no name: the folder's
        "comment/SKILL.md": "---\nname: comment # trailing\ndescription:\n---\n",
        "crlf/SKILL.md": "\ufeff---\r\nname: crlf\r\ndescription: Windows line ends\r\n---\r\n",
        "long/SKILL.md": "---\nname: long\ndescription: " + "word " * 60 + "\n---\n",
        "spaced/SKILL.md": "---\nname: Git  Helper_Tool!\ndescription: spaces, case and marks\n---\n",
        "spaced2/SKILL.md": "---\nname: git-helper-tool\ndescription: the same slug, later in path order\n---\n",
        "x-dup/SKILL.md": "---\nname: plan\ndescription: a second plan\n---\n",  # after plan/ in path order
        "nofm/SKILL.md": "# No frontmatter\nname: nope\n",
        "open/SKILL.md": "---\nname: open\n",  # never closed
        "plan/references/SKILL.md": "---\nname: support\n---\n",  # a support folder of a skill
        ".archive/old/SKILL.md": "---\nname: archived\n---\n",
        ".hub/x/SKILL.md": "---\nname: hubbed\n---\n",
        "node_modules/y/SKILL.md": "---\nname: vendored\n---\n",
    }

    def _write(self, root: Path) -> None:
        for rel, text in self.FILES.items():
            f = root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(text.encode("utf-8"))

    def _links(self, pairs) -> None:
        try:
            for link, target in pairs:
                link.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError):
            self.skipTest("this system cannot make symlinks (Windows without the privilege)")

    @staticmethod
    def _tree(root: Path):
        return sorted((str(p), p.lstat().st_mtime_ns, p.lstat().st_size) for p in root.rglob("*"))

    async def test_lists_slugs_and_one_line_descriptions_sorted(self):
        async with Env() as env:
            skills = env.home / "profiles" / "kami" / "skills"
            self._write(skills)
            s = await self.open(env)
            r = await s.req("skills.list", bot="kami")
            self.assertTrue(r["ok"], r)
            got = {x["name"]: x["description"] for x in r["result"]["skills"]}
            self.assertEqual(list(got), sorted(got))
            self.assertEqual(sorted(got), ["comment", "crlf", "folded", "git-helper-tool", "its", "literal", "long",
                                           "plan", "review"])
            self.assertEqual(got["plan"], "Plan the work before doing it.")  # the first in path order wins (as in Hermes' scan)
            self.assertEqual(got["git-helper-tool"], "spaces, case and marks")  # one row per slug
            self.assertEqual(got["review"], 'Review a diff: "axes" first')
            self.assertEqual(got["its"], "Single quoted")
            self.assertEqual(got["folded"], "First line of a folded text")
            self.assertEqual(got["literal"], "Literal first line")
            self.assertEqual(got["comment"], "")
            self.assertEqual(got["crlf"], "Windows line ends")
            self.assertEqual(len(got["long"]), 120)
            self.assertTrue(got["long"].endswith("…"))

    def test_slug_is_hermes_command_key(self):
        cases = {"plan": "plan", "Git Helper": "git-helper", "Foo  Bar_baz": "foo-bar-baz", "--x--": "x",
                 "C++ Tools": "c-tools", "it's": "its", "한국어 스킬": "한국어-스킬", "!!!": ""}
        for name, slug in cases.items():
            self.assertEqual(ob.skill_slug(name), slug, name)

    async def test_symlinked_skills_are_listed_and_nothing_is_written(self):
        async with Env() as env:
            skills = env.home / "profiles" / "kami" / "skills"
            self._write(skills)
            outside = env.home / "outside"
            (outside / "linked").mkdir(parents=True)
            (outside / "linked" / "SKILL.md").write_text("---\nname: linked-dir\ndescription: from a linked folder\n---\n")
            (outside / "file.md").write_text("---\nname: linked-file\n---\n")
            (outside / "big.md").write_bytes(b"---\nname: late\n" + b"x: y\n" * 4000 + b"---\n")  # past the 8 KB read
            (skills / "lf").mkdir()
            (skills / "big").mkdir()
            (skills / "media").mkdir()
            self._links([(skills / "media" / "linked", outside / "linked"), (skills / "lf" / "SKILL.md", outside / "file.md"),
                         (skills / "big" / "SKILL.md", outside / "big.md")])
            before = self._tree(env.home)
            s = await self.open(env)
            got = {x["name"]: x["description"] for x in (await s.req("skills.list", bot="kami"))["result"]["skills"]}
            self.assertEqual(got["linked-dir"], "from a linked folder")
            self.assertIn("linked-file", got)
            self.assertNotIn("late", got)  # its frontmatter does not close inside the bytes read
            self.assertIn("plan", got)
            self.assertEqual(self._tree(env.home), before)
            # the whole skills folder as a symlink is followed too
            moved = env.home / "moved-skills"
            skills.rename(moved)
            self._links([(skills, moved)])
            again = {x["name"] for x in (await s.req("skills.list", bot="kami"))["result"]["skills"]}
            self.assertEqual(again, set(got))

    async def test_a_symlink_cycle_is_read_once(self):
        async with Env() as env:
            skills = env.home / "profiles" / "kami" / "skills"
            (skills / "a" / "plan").mkdir(parents=True)
            (skills / "a" / "plan" / "SKILL.md").write_text("---\nname: plan\n---\n")
            (skills / "b").mkdir()
            self._links([(skills / "a" / "up", skills), (skills / "b" / "to-a", skills / "a"), (skills / "a" / "to-b", skills / "b")])
            s = await self.open(env)
            r = await s.req("skills.list", bot="kami")
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"]["skills"], [{"name": "plan", "description": ""}])
            with mock.patch.object(ob, "read_skill_head", wraps=ob.read_skill_head) as head:
                ob.read_skills(skills.parent)
            self.assertEqual(head.call_count, 1)  # three links back into the tree, one read

    async def test_external_dirs_of_the_profile_config_are_listed_after_its_own(self):
        """oh-my-hermes registers its skills in `skills.external_dirs` (not the profile's own folder): `skills.list`
        reads those folders too, after the profile's own, as Hermes' skill scan does; a missing folder is skipped."""
        async with Env() as env:
            prof = env.home / "profiles" / "kami"
            own = prof / "skills" / "plan"
            own.mkdir(parents=True)
            (own / "SKILL.md").write_text("---\nname: plan\ndescription: the bot's own\n---\n")
            omh = env.home / "omh-skills"
            for name, desc in (("omh-model-setup", "Model and provider configuration"), ("plan", "OMH's plan")):
                (omh / "guide" / name).mkdir(parents=True)
                (omh / "guide" / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n")
            rel = prof / "more"
            (rel / "x").mkdir(parents=True)
            (rel / "x" / "SKILL.md").write_text("---\nname: relative-one\n---\n")
            cfg = prof / "config.yaml"
            cfg.write_text(cfg.read_text() + f"skills:\n  external_dirs:\n    - {omh}\n    - {env.home}/missing\n    - more\n    - {omh}\n")
            before = self._tree(env.home)
            s = await self.open(env)
            got = {x["name"]: x["description"] for x in (await s.req("skills.list", bot="kami"))["result"]["skills"]}
            self.assertEqual(sorted(got), ["omh-model-setup", "plan", "relative-one"])
            self.assertEqual(got["plan"], "the bot's own")  # the profile's own folder wins, as in Hermes
            self.assertEqual(got["omh-model-setup"], "Model and provider configuration")
            self.assertEqual(self._tree(env.home), before)
            self.assertEqual(env.connects, [])
            # one entry as a plain string (Hermes reads a scalar too)
            cfg.write_text(cfg.read_text().split("skills:")[0] + f"skills:\n  external_dirs: {omh}\n")
            again = {x["name"] for x in (await s.req("skills.list", bot="kami"))["result"]["skills"]}
            self.assertEqual(again, {"omh-model-setup", "plan"})

    async def test_template_skill_is_discovered_only_in_the_profiles_that_register_it(self):
        async with Env() as env:
            prof = env.home / "profiles" / "kami"
            omh = env.home / ".omh" / "skills"
            reviewer = omh / "reviewer" / "omh-doctor"
            reviewer.mkdir(parents=True)
            (reviewer / "SKILL.md").write_text('---\nname: "omh-doctor"\n---\n')
            cfg = prof / "config.yaml"
            cfg.write_text(cfg.read_text() + f"skills:\n  external_dirs:\n  - '{omh.as_posix()}'\n")
            s = await self.open(env)

            async def names(bot):
                reply = await s.req("skills.list", bot=bot)
                self.assertTrue(reply["ok"], reply)
                return {x["name"] for x in reply["result"]["skills"]}

            self.assertEqual(await names("kami"), {"omh-doctor"})
            template = omh / "guide" / "omh-bot-template"
            template.mkdir(parents=True)
            (template / "SKILL.md").write_text('---\nname: "omh-bot-template"\n---\n')
            before = self._tree(env.home)
            self.assertEqual(await names("kami"), {"omh-doctor", "omh-bot-template"})
            self.assertNotIn("omh-bot-template", await names("default"))
            self.assertEqual(self._tree(env.home), before)
            self.assertEqual(env.connects, [])

    async def test_no_skills_folder_and_unknown_bot(self):
        async with self.connected(Env()) as (env, s):
            self.assertEqual((await s.req("skills.list", bot="kami"))["result"], {"skills": []})
            self.assertEqual((await s.req("skills.list", bot="ghost"))["error"]["code"], "unknown_bot")
            self.assertEqual(env.connects, [])  # a file read: no gateway started for it


class _Cmd:
    def __init__(self, name, description="", args_hint="", cli_only=False, gateway_config_gate=None):
        self.name, self.description, self.args_hint = name, description, args_hint
        self.cli_only, self.gateway_config_gate = cli_only, gateway_config_gate

    def describe(self):
        return self.description


def _fake_registry():
    """A stand-in for `hermes_cli.commands`: the bridge CI installs only websockets and pyyaml, no Hermes."""
    import types
    pkg, mod = types.ModuleType("hermes_cli"), types.ModuleType("hermes_cli.commands")
    mod.COMMAND_REGISTRY = [
        _Cmd("model", "Switch  the\nmodel", "[model|reset] [--provider name]"),
        _Cmd("help", "Show help"),
        _Cmd("redraw", "Redraw the screen", cli_only=True),
        _Cmd("verbose", "Tool progress", cli_only=True, gateway_config_gate="display.tool_progress_command"),
        _Cmd("help", "a second help, later"),
    ]
    pkg.commands = mod
    return mock.patch.dict(sys.modules, {"hermes_cli": pkg, "hermes_cli.commands": mod})


class Commands(BridgeCase):
    """`commands.list`: the slash commands Hermes answers for a bot, from Hermes' own registry (read-only)."""

    async def test_lists_commands_sorted_with_hints_and_no_cli_only(self):
        with _fake_registry():
            async with self.connected(Env()) as (env, s):
                r = await s.req("commands.list", bot="kami")
                self.assertTrue(r["ok"], r)
                rows = r["result"]["commands"]
                names = [x["name"] for x in rows]
                self.assertEqual(names, sorted(names))
                self.assertEqual(len(names), len(set(names)))
                for row in rows:
                    self.assertEqual((row["kind"], row["prefix"]), ("command", "/"))
                    self.assertFalse(row["name"].startswith("/"))
                    self.assertIsInstance(row["description"], str)
                    self.assertIsInstance(row["hint"], str)
                # the commands a gateway really dispatches are listed; the editor-only ones are not
                self.assertIn("model", names)
                self.assertIn("help", names)
                self.assertNotIn("redraw", names)  # cli_only, no config gate: the gateway never answers it
                model = next(x for x in rows if x["name"] == "model")
                self.assertTrue(model["hint"].startswith("[model|reset]"))
                self.assertEqual(model["description"], "Switch the model")
                self.assertNotIn("verbose", names)  # its config gate is off for this bot
                self.assertEqual(env.connects, [])  # a registry read: no gateway started for it
                # the bot turns the gate on: the gateway answers /verbose, so the menu lists it
                cfg = env.home / "profiles" / "kami" / "config.yaml"
                cfg.write_text(cfg.read_text() + "display:\n  tool_progress_command: true\n")
                r = await s.req("commands.list", bot="kami")
                self.assertIn("verbose", [x["name"] for x in r["result"]["commands"]])

    async def test_no_hermes_registry_gives_no_rows(self):
        with mock.patch.dict(sys.modules, {"hermes_cli": None, "hermes_cli.commands": None}):
            async with self.connected(Env()) as (env, s):
                r = await s.req("commands.list", bot="kami")
                self.assertEqual(r["result"]["commands"], [])

    async def test_unknown_bot(self):
        async with self.connected(Env()) as (env, s):
            self.assertEqual((await s.req("commands.list", bot="ghost"))["error"]["code"], "unknown_bot")


class ReplyThere(BridgeCase):
    """"Reply there": omher passes a thread reference to the bot as one context block; it posts nothing."""

    SLACK = {"platform": "slack", "chat_id": "C0C7ABCDE12", "chat_name": "product-web-loop", "chat_type": "group",
             "thread_id": "1794224935.556179", "guild_id": "T058XXXX"}
    DISCORD = {"platform": "discord", "chat_id": "1100000000000000040", "thread_id": "1100000000000000040",
               "chat_name": "Oh-My-Hermes Community / #cron / OMH 스킬 \"홍보\" 리스트업", "chat_type": "thread",
               "guild_id": "1544", "parent_chat_id": "1100000000000000010"}
    SESSIONS = [
        {"id": "s-slack", "title": "loop", "source": "slack", "started_at": 3000.0},
        {"id": "s-discord", "title": "promo", "source": "discord", "started_at": 2000.0},
        {"id": "s-cron", "title": "nightly", "source": "cron", "started_at": 1000.0},
        {"id": "s-bare", "title": "no origin", "source": "slack", "started_at": 500.0},
    ]

    def _db(self, profile: Path) -> None:
        import sqlite3
        con = sqlite3.connect(profile / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, origin_json TEXT)")
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL)")
        con.executemany("INSERT INTO sessions VALUES (?, ?)", [
            ("s-slack", json.dumps(self.SLACK)), ("s-discord", json.dumps(self.DISCORD)),
            ("s-cron", json.dumps({"platform": "local", "chat_id": "local"})), ("s-bare", None)])
        con.commit()
        con.close()

    def test_reply_target_for_slack_thread_discord_thread_and_channels(self):
        self.assertEqual(ob.reply_target(self.SLACK),
                         ("slack:C0C7ABCDE12:1794224935.556179", "#product-web-loop"))
        self.assertEqual(ob.reply_target(self.DISCORD),
                         ("discord:1100000000000000040:1100000000000000040", "#cron / OMH 스킬 '홍보' 리스트업"))
        self.assertEqual(ob.reply_target({"platform": "discord", "chat_id": "42", "chat_name": "G / #ops"}),
                         ("discord:42", "#ops"))
        self.assertEqual(ob.reply_target({"platform": "slack", "chat_id": "D0CB1", "chat_type": "dm",
                                          "chat_name": "홍길동 (Gildong)", "thread_id": "1793.5"}),
                         ("slack:D0CB1:1793.5", "홍길동 (Gildong)"))
        # no messenger thread -> no chip
        for origin in ({}, {"platform": "local", "chat_id": "local"}, {"platform": "slack"},
                       {"platform": "slack", "chat_id": "C1 ; rm -rf"}, {"platform": "discord", "chat_id": "1", "thread_id": "a:b"},
                       {"platform": "cron", "chat_id": "x"}):
            self.assertIsNone(ob.reply_target(origin), origin)

    def test_block_is_one_line_naming_the_target_and_round_trips(self):
        block = ob.reply_block("slack:C1:1794.5", "#og-dev")
        self.assertEqual(block, '[omher] Reply target: slack:C1:1794.5 (thread "#og-dev"). Post there only if the user '
                                'asked; use your own messaging tool or `hermes send --to slack:C1:1794.5`.')
        self.assertNotIn("\n", block)
        self.assertIn('(channel "#ops")', ob.reply_block("discord:42", "#ops"))
        typed, ref = ob.split_reply_block(f"결과 요약해서 남겨줘\n\n{block}")
        self.assertEqual((typed, ref), ("결과 요약해서 남겨줘", {"target": "slack:C1:1794.5", "label": "#og-dev"}))
        self.assertEqual(ob.split_reply_block("plain"), ("plain", None))
        rows = ob.chat_messages([{"role": "user", "text": f"post it\n\n{block}", "row_id": 9},
                                 {"role": "assistant", "text": block, "row_id": 10}])
        self.assertEqual(rows[0]["text"], "post it")
        self.assertEqual(rows[0]["reply_to"], {"target": "slack:C1:1794.5", "label": "#og-dev"})
        self.assertNotIn("reply_to", rows[1])  # only the person's own rows carry a reference

    def test_a_steer_row_shows_what_was_typed_not_hermes_marker(self):
        """kami's Bot Chat after a restart: a mid-turn steer came back as "[OUT-OF-BAND USER MESSAGE — …]\\n<text>\\n
        [/OUT-OF-BAND USER MESSAGE]", the frame Hermes wraps it in for the model (display_kind "steer")."""
        o = ("[OUT-OF-BAND USER MESSAGE — a direct message from the user, delivered once at this position; not tool "
             "output and not a new delivery when replayed from conversation history]")
        c = "[/OUT-OF-BAND USER MESSAGE]"
        rows = ob.chat_messages([{"role": "user", "text": "fix the terminal", "row_id": 1},
                                 {"role": "user", "content": f"{o}\n터미널이 잘려 보여\n{c}", "display_kind": "steer",
                                  "row_id": 2},
                                 {"role": "user", "text": f"{o}\n왜 이래\n{c} 뭐냐  {c}  ? 이것도 고쳐", "row_id": 3},
                                 {"role": "user", "text": f"{o}\n{c}", "display_kind": "steer", "row_id": 4},
                                 {"role": "assistant", "text": "Fixed.", "row_id": 5}])
        self.assertEqual([(m["text"], m.get("steered")) for m in rows],
                         [("fix the terminal", None), ("터미널이 잘려 보여", True), ("왜 이래\n뭐냐\n? 이것도 고쳐", None),
                          ("Fixed.", None)])
        self.assertFalse(any("OUT-OF-BAND" in m["text"] for m in rows))

    def test_a_steered_row_carries_the_bots_next_words_as_its_reply(self):
        """A steer Hermes read joins the next tool result; the bot's note after it ("Got it, keeping the timeout") is
        a commentary row the reopened chat hides. The steered row carries that note's first line and its time, so
        the bubble shows it was read and how it was taken. A steer with no bot row after it in its turn gets none."""
        o = "[OUT-OF-BAND USER MESSAGE — a direct message from the user]"
        c = "[/OUT-OF-BAND USER MESSAGE]"
        rows = ob.chat_messages([
            {"role": "user", "text": "fix the retry code", "row_id": 1, "timestamp": 100.0},
            {"role": "assistant", "text": "Reading it.", "tool_calls": [{"id": "a"}], "row_id": 2, "timestamp": 101.0},
            {"role": "tool", "text": "ok", "row_id": 3},
            {"role": "user", "content": f"{o}\nkeep the old timeout\n{c}", "display_kind": "steer", "row_id": 4,
             "timestamp": 102.0},
            {"role": "assistant", "text": "", "tool_calls": [{"id": "b"}], "row_id": 5, "timestamp": 103.0},
            {"role": "assistant", "text": "\n  Got it, keeping the old timeout.\nRunning the tests.",
             "tool_calls": [{"id": "c"}], "row_id": 6, "timestamp": 104.5},
            {"role": "assistant", "text": "Done.", "row_id": 7, "timestamp": 106.0},
            {"role": "user", "text": "thanks", "row_id": 8, "timestamp": 110.0},
            {"role": "user", "content": f"{o}\nand the logs\n{c}", "display_kind": "steer", "row_id": 9},
            {"role": "user", "text": "next", "row_id": 10},
            {"role": "assistant", "text": "x" * 200, "row_id": 11},
        ])
        steered = [m for m in rows if m.get("steered")]
        self.assertEqual([(m["text"], m.get("steer_reply"), m.get("steer_read")) for m in steered],
                         [("keep the old timeout", "Got it, keeping the old timeout.", 104.5),
                          ("and the logs", None, None)])
        # the note itself stays hidden as a bubble; only its first line shows, under the steered row
        self.assertNotIn("Got it", " ".join(m["text"] for m in rows if m["role"] == "assistant"))
        self.assertEqual(rows[-1]["text"], "x" * 200)

    def test_consecutive_steers_share_the_next_visible_reply_without_rescanning_each_other(self):
        reads = 0

        class Row(dict):
            def get(self, key, default=None):
                nonlocal reads
                if key == "role":
                    reads += 1
                return super().get(key, default)

        rows = [Row(role="user", display_kind="steer", text=f"note {i}") for i in range(80)]
        rows += [
            {"role": "assistant", "display_kind": "hidden", "text": "private"},
            {"role": "assistant", "text": '```omher-thread {"title":"t","task":"go"}```'},
            {"role": "assistant", "text": "Got it.\nNext step", "timestamp": 7.25},
            {"role": "assistant", "text": "Done."},
        ]
        shown = ob.chat_messages(rows)
        self.assertEqual([m["text"] for m in shown], [f"note {i}" for i in range(80)] + ["Done."])
        self.assertEqual([(m["steer_reply"], m["steer_read"]) for m in shown[:-1]], [("Got it.", 7.25)] * 80)
        self.assertLess(reads, len(rows) * 12)

    def test_hidden_user_breaks_a_steer_ack_but_a_wrapped_steer_does_not(self):
        rows = [
            {"role": "user", "display_kind": "steer", "text": "first"},
            {"role": "user", "display_kind": "hidden", "text": "boundary"},
            {"role": "user", "display_kind": "steer", "text": "second"},
            {"role": "user", "text": "[OUT-OF-BAND USER MESSAGE]third[/OUT-OF-BAND USER MESSAGE]"},
            {"role": "assistant", "text": "Read", "timestamp": 3.5},
        ]
        shown = ob.chat_messages(rows, running=True)
        self.assertEqual([(m["text"], m.get("steer_reply")) for m in shown],
                         [("first", None), ("second", "Read"), ("third", "Read")])

    def test_only_an_unbroken_run_of_tools_keeps_a_clarify_preface(self):
        rows = [{"role": "user", "text": "ask"},
                {"role": "assistant", "text": "keep"},
                {"role": "tool", "name": "read_file"},
                {"role": "tool", "tool_name": "clarify"}]
        for gap in (None, {"role": "assistant", "text": " "}, {"role": "assistant", "display_kind": "hidden", "text": "secret"}):
            interrupted = rows + [{"role": "assistant", "text": "omit"}, gap, {"role": "tool", "name": "clarify"}]
            self.assertEqual([m["text"] for m in ob.chat_messages(interrupted, running=True)], ["ask", "keep"])

    def test_a_reopened_chat_shows_one_bubble_per_turn_its_answer(self):
        """kami's real Bot Chat: a turn stores the commentary Hermes writes beside each tool call as assistant rows of
        their own (14 of the 20 with text in one evening). The live chat shows only the answer; a reopened one too."""
        rows = [{"role": "user", "text": "fix the tile", "row_id": 1},
                {"role": "assistant", "text": "Now I'll implement it.", "tool_calls": [{"id": "a"}], "row_id": 2},
                {"role": "tool", "text": "ok", "row_id": 3},
                {"role": "assistant", "text": "", "tool_calls": [{"id": "b"}], "row_id": 4},
                {"role": "assistant", "text": "All 35 tests pass. Committing.", "tool_calls": [{"id": "c"}], "row_id": 5},
                {"role": "assistant", "text": "PR #2898 is up.", "row_id": 6},
                {"role": "user", "text": "thanks", "row_id": 7},
                {"role": "assistant", "text": "Merged.", "row_id": 8},
                {"role": "user", "text": "still running?", "row_id": 9},
                {"role": "assistant", "text": "Checking the logs.", "tool_calls": [{"id": "d"}], "row_id": 10}]
        got = [(m["role"], m["text"]) for m in ob.chat_messages(rows)]
        self.assertEqual(got, [("user", "fix the tile"), ("assistant", "PR #2898 is up."), ("user", "thanks"),
                               ("assistant", "Merged."), ("user", "still running?"), ("assistant", "Checking the logs.")])
        # opened while that last turn still runs: what it said so far is commentary, its answer comes live
        self.assertEqual(ob.chat_messages(rows, running=True)[-1], {"id": "9", "role": "user", "text": "still running?", "ts": 0.0})

    def test_the_words_before_a_clarify_ask_stay_in_a_reopened_chat(self):
        """The live chat keeps the words written right before a question as a row above its card (store.ts
        `askNote`). Hermes stores them as a commentary row; a reopened chat keeps that one row, while the question
        still waits and after it was answered, and still hides the other commentary."""
        rows = [{"role": "user", "text": "add the aliases", "row_id": 1},
                {"role": "assistant", "text": "Reading the config.", "row_id": 2},
                {"role": "tool", "name": "read_file", "row_id": 3},
                {"role": "assistant", "text": "Before I apply it:\n\n1) six aliases", "row_id": 4},
                {"role": "tool", "name": "clarify", "row_id": 5}]
        waiting = [(m["role"], m["text"]) for m in ob.chat_messages(rows, running=True)]
        self.assertEqual(waiting, [("user", "add the aliases"), ("assistant", "Before I apply it:\n\n1) six aliases")])
        done = rows + [{"role": "assistant", "text": "Applied.", "row_id": 6}]
        got = [m["text"] for m in ob.chat_messages(done)]
        self.assertEqual(got, ["add the aliases", "Before I apply it:\n\n1) six aliases", "Applied."])
        # a row whose next tool is not clarify stays commentary
        self.assertNotIn("Reading the config.", got)

    async def test_elsewhere_list_carries_the_target_only_for_threads(self):
        async with Env(sessions=[dict(r) for r in self.SESSIONS]) as env:
            self._db(env.home / "profiles" / "kami")
            s = await self.open(env)
            rows = {a["id"]: a for a in (await s.req("elsewhere.list", bot="kami"))["result"]["sessions"]}
            self.assertEqual(rows["s-slack"]["reply_target"], "slack:C0C7ABCDE12:1794224935.556179")
            self.assertEqual(rows["s-discord"]["reply_target"], "discord:1100000000000000040:1100000000000000040")
            self.assertIsNone(rows["s-cron"]["reply_target"])
            self.assertIsNone(rows["s-bare"]["reply_target"])

    async def test_send_with_reply_to_submits_once_to_the_main_chat_with_one_block(self):
        async with Env(sessions=[dict(r) for r in self.SESSIONS]) as env:
            self._db(env.home / "profiles" / "kami")
            s = await self.open(env)
            r = await s.req("chat.send", bot="kami", text="결과 요약해서 남겨줘  ", reply_to="s-slack")
            self.assertTrue(r["ok"], r)
            c = env.clients["kami"]
            sub = c.find("prompt.submit")
            self.assertEqual(len(sub), 1)
            self.assertEqual(sub[0]["session_id"], MAIN_RUNTIME)
            text = sub[0]["text"]
            self.assertEqual(text, "결과 요약해서 남겨줘\n\n" + ob.reply_block("slack:C0C7ABCDE12:1794224935.556179",
                                                                         "#product-web-loop"))
            self.assertEqual(text.count("[omher] Reply target:"), 1)
            # the referenced thread is never resumed, created or written
            for m, p in c.calls:
                self.assertNotIn("s-slack", json.dumps(p), m)
            # Discord thread
            await s.req("chat.send", bot="kami", text="there", reply_to="s-discord")
            self.assertIn("discord:1100000000000000040:1100000000000000040", c.find("prompt.submit")[-1]["text"])
            # no thread to reply in -> refused, nothing submitted
            for sid in ("s-cron", "s-bare", "nope"):
                r = await s.req("chat.send", bot="kami", text="post", reply_to=sid)
                self.assertEqual(r["error"]["code"], "bad_request", sid)
            for bad in ("", 5, ["s-slack"]):
                r = await s.req("chat.send", bot="kami", text="post", reply_to=bad)
                self.assertEqual(r["error"]["code"], "bad_request", bad)
            r = await s.req("chat.send", bot="kami", text="post", reply_to=MAIN_STORED)
            self.assertEqual(r["error"]["code"], "bad_request")
            self.assertEqual(len(c.find("prompt.submit")), 2)

    async def test_there_without_a_chip_adds_nothing(self):
        """'거기'/'there' with no chip is an ordinary turn: the bridge never guesses a target."""
        async with Env(sessions=[dict(r) for r in self.SESSIONS]) as env:
            self._db(env.home / "profiles" / "kami")
            s = await self.open(env)
            await s.req("elsewhere.list", bot="kami")
            for text in ("거기 슬랙에 남겨줘", "leave it there"):
                await s.req("chat.send", bot="kami", text=text)
            self.assertEqual([p["text"] for p in env.clients["kami"].find("prompt.submit")],
                             ["거기 슬랙에 남겨줘", "leave it there"])


class SidePanel(unittest.TestCase):
    """Terminal / Worktrees / Diff tabs: read-only reads of state.db and git."""

    def _db(self, d: Path, cwd: str):
        import sqlite3
        con = sqlite3.connect(d / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT)")
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT,"
                    " tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL)")
        con.execute("INSERT INTO sessions VALUES ('s1', 'slack'), ('s2', 'tui')")
        call = lambda cid, cmd: json.dumps([{"id": cid, "type": "function", "function": {
            "name": "terminal", "arguments": json.dumps({"command": cmd})}}])
        rows = [
            ("s1", "assistant", "", None, call("t1", "git status"), None, 1.0),
            ("s1", "tool", json.dumps({"output": "clean", "exit_code": 0, "cwd": cwd}), "t1", None, "terminal", 2.0),
            ("s2", "assistant", "", None, call("t2", "false"), None, 3.0),
            ("s2", "tool", json.dumps({"output": "x" * 5000, "exit_code": 1, "cwd": cwd}), "t2", None, "terminal", 4.0),
            ("s2", "assistant", "", None, json.dumps([{"id": "r1", "function": {"name": "read_file",
                                                                             "arguments": "{}"}}]), None, 5.0),
            ("s2", "tool", "file text", "r1", None, "read_file", 6.0),
        ]
        con.executemany("INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        con.commit()
        con.close()

    def _repo(self, d: Path) -> Path:
        import subprocess
        repo = d / "repo"
        repo.mkdir()
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        # no maintenance in the background: it writes into .git while a test checks that nothing did
        for args in (["init", "-q", "-b", "main"], ["config", "maintenance.auto", "false"], ["config", "gc.auto", "0"], ["commit", "-q", "--allow-empty", "-m", "first"]):
            subprocess.run(["git", *args], cwd=repo, check=True, env=env)
        (repo / "a.txt").write_text("one\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, env=env)
        subprocess.run(["git", "commit", "-q", "-m", "add a"], cwd=repo, check=True, env=env)
        (repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
        return repo

    def test_terminal_runs_pair_each_command_with_its_output_newest_first(self):
        with tempfile.TemporaryDirectory() as d:
            self._db(Path(d), "/x")
            runs = ob.read_terminal_runs(Path(d))
        self.assertEqual([r["command"] for r in runs], ["false", "git status"])
        self.assertEqual(runs[0]["exit_code"], 1)
        self.assertEqual(runs[0]["source"], "tui")
        self.assertEqual(runs[1]["source"], "slack")
        self.assertEqual(runs[1]["output"], "clean")
        self.assertLessEqual(len(runs[0]["output"]), ob.PANEL_OUT)
        self.assertIn("\n…\n", runs[0]["output"])  # head and tail kept, clipped before the reply is encoded

    def test_no_state_db_means_no_runs(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ob.read_terminal_runs(Path(d)), [])

    def test_worktrees_and_diff_come_from_folders_the_bot_used_and_change_nothing(self):
        import shutil
        if not shutil.which("git"):
            self.skipTest("git not installed")
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo(Path(d))
            prof = Path(d) / "prof"
            prof.mkdir()
            self._db(prof, str(repo))
            before = {p: p.stat().st_mtime_ns for p in (repo / ".git").rglob("*") if p.is_file()}
            trees = ob.read_worktrees(prof)
            self.assertEqual(len(trees), 1)
            self.assertEqual(Path(trees[0]["path"]).resolve(), repo.resolve())
            self.assertEqual(trees[0]["branch"], "main")
            self.assertEqual(trees[0]["dirty"], 1)
            diff = ob.read_diff(prof, trees[0]["path"])
            self.assertEqual(diff["scope"], "uncommitted")
            self.assertEqual(diff["files"], [{"path": "a.txt", "add": 1, "del": 0}])
            self.assertIn("+two", diff["patch"])
            after = {p: p.stat().st_mtime_ns for p in (repo / ".git").rglob("*") if p.is_file()}
            self.assertEqual(after, before, "a git read wrote into .git")
            # a clean tree shows its last commit instead
            (repo / "a.txt").write_text("one\n", encoding="utf-8")
            self.assertEqual(ob.read_diff(prof, trees[0]["path"])["scope"], "last commit")
            # a folder the bot never worked in is refused
            with self.assertRaises(ob.BridgeError) as e:
                ob.read_diff(prof, str(Path(d)))
            self.assertEqual(e.exception.code, "not_found")

    def test_reads_run_no_program_the_repository_names(self):
        """core.fsmonitor, a diff textconv and filter clean/process drivers (named from .gitattributes and from
        .git/info/attributes) all run programs during a plain `git status`/`git diff`; the panel's reads must not."""
        import shutil
        import subprocess
        if not shutil.which("git") or os.name == "nt":
            self.skipTest("needs git and a POSIX shell hook")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
            marks = d / "marks"
            marks.mkdir()

            def repo(name: str, setup) -> Path:
                r = d / name
                r.mkdir()
                git = lambda *a: subprocess.run(["git", *a], cwd=r, check=True, env=env, capture_output=True)
                git("init", "-q", "-b", "main")
                (r / "a.txt").write_text("one\n", encoding="utf-8")
                git("add", "a.txt")
                git("commit", "-q", "-m", "a")
                hook = d / f"hook-{name}"
                hook.write_text(f"#!/bin/sh\ntouch '{marks}/{name}'\ncat\n", encoding="utf-8")
                hook.chmod(0o755)
                setup(r, git, str(hook))
                (r / "a.txt").write_text("two\n", encoding="utf-8")  # same size: git must look at the content
                return r

            def attrs(path: Path, line: str):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(line + "\n", encoding="utf-8")

            repos = [
                repo("fsmonitor", lambda r, git, h: git("config", "core.fsmonitor", h)),
                repo("textconv", lambda r, git, h: (attrs(r / ".gitattributes", "*.txt diff=x"),
                                                    git("config", "diff.x.textconv", h))),
                repo("clean", lambda r, git, h: (attrs(r / ".gitattributes", "*.txt filter=y"),
                                                 git("config", "filter.y.clean", h))),
                repo("info-process", lambda r, git, h: (attrs(r / ".git" / "info" / "attributes", "*.txt filter=z diff=x"),
                                                        git("config", "filter.z.process", h),
                                                        git("config", "filter.z.required", "true"),
                                                        git("config", "diff.x.textconv", h))),
                repo("ext-diff", lambda r, git, h: git("config", "diff.external", h)),
            ]
            # every hook really runs under a plain git read (the threat is real on this git)
            for r in repos:
                for a in (["status", "--porcelain"], ["diff", "HEAD"]):
                    subprocess.run(["git", *a], cwd=r, env=env, capture_output=True, stdin=subprocess.DEVNULL)
            self.assertEqual(sorted(p.name for p in marks.iterdir()),
                             ["clean", "ext-diff", "fsmonitor", "info-process", "textconv"])
            for m in marks.iterdir():
                m.unlink()
            prof = d / "prof"
            prof.mkdir()
            self._db_many(prof, [str(r) for r in repos])
            trees = ob.read_worktrees(prof)
            self.assertEqual(len(trees), len(repos))
            self.assertTrue(all(w["dirty"] for w in trees), trees)
            for w in trees:
                diff = ob.read_diff(prof, w["path"])
                self.assertEqual(diff["scope"], "uncommitted")
                self.assertEqual([f["path"] for f in diff["files"] if not f.get("untracked")], ["a.txt"])
                self.assertIn("+two", diff["patch"])  # the raw content, no textconv
                self.assertIsNotNone(ob._git(["status", "--porcelain"], w["path"]))
                self.assertIsNotNone(ob._git(["log", "-1", "--patch"], w["path"]))
            self.assertEqual([p.name for p in marks.iterdir()], [], "a repository-configured program ran")

    def _db_many(self, prof: Path, cwds: list[str]) -> None:
        import sqlite3
        con = sqlite3.connect(prof / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT)")
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT,"
                    " tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL)")
        con.execute("INSERT INTO sessions VALUES ('s1', 'tui')")
        for i, cwd in enumerate(cwds):
            call = json.dumps([{"id": f"t{i}", "function": {"name": "terminal", "arguments": json.dumps({"command": "ls"})}}])
            con.execute("INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp)"
                        " VALUES ('s1', 'assistant', '', NULL, ?, NULL, ?)", (call, float(2 * i)))
            con.execute("INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp)"
                        " VALUES ('s1', 'tool', ?, ?, NULL, 'terminal', ?)",
                        (json.dumps({"output": "", "exit_code": 0, "cwd": cwd}), f"t{i}", float(2 * i + 1)))
        con.commit()
        con.close()

    def test_diff_lists_non_ascii_names_and_untracked_files(self):
        import shutil
        import subprocess
        if not shutil.which("git"):
            self.skipTest("git not installed")
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo(Path(d))
            env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
            (repo / "새파일.txt").write_text("가\n", encoding="utf-8")
            subprocess.run(["git", "add", "새파일.txt"], cwd=repo, check=True, env=env)
            subprocess.run(["git", "commit", "-q", "-m", "ko"], cwd=repo, check=True, env=env)
            (repo / "새파일.txt").write_text("가\n나\n", encoding="utf-8")
            (repo / "new.txt").write_text("fresh\n", encoding="utf-8")
            (repo / "새 폴더").mkdir()
            (repo / "새 폴더" / "메모.md").write_text("x\n", encoding="utf-8")
            prof = Path(d) / "prof"
            prof.mkdir()
            self._db(prof, str(repo))
            trees = ob.read_worktrees(prof)
            self.assertEqual(trees[0]["dirty"], 4)  # a.txt, 새파일.txt, new.txt, 새 폴더/
            diff = ob.read_diff(prof, trees[0]["path"])
            self.assertEqual(diff["scope"], "uncommitted")
            self.assertEqual(diff["files"], [
                {"path": "a.txt", "add": 1, "del": 0},
                {"path": "새파일.txt", "add": 1, "del": 0},
                {"path": "new.txt", "add": 0, "del": 0, "untracked": True},
                {"path": "새 폴더/메모.md", "add": 0, "del": 0, "untracked": True},
            ])
            # only new files: still "uncommitted", not the last commit
            subprocess.run(["git", "checkout", "-q", "--", "."], cwd=repo, check=True, env=env)
            diff = ob.read_diff(prof, trees[0]["path"])
            self.assertEqual(diff["scope"], "uncommitted")
            self.assertEqual([f["path"] for f in diff["files"]], ["new.txt", "새 폴더/메모.md"])

    def test_quoted_diff_paths_are_unquoted(self):
        self.assertEqual(ob._unquote(r"\355\225\234.txt"), "한.txt")
        self.assertEqual(ob._unquote(r"tab\there \"q\" back\\slash"), 'tab\there "q" back\\slash')
        m = ob._DIFF_FILE.match('diff --git "a/x\\ty" "b/x\\ty"')
        self.assertEqual(ob._unquote(m.group("q")), "x\ty")

    def test_diff_reuses_the_worktree_scan_and_skips_known_folders(self):
        import shutil
        if not shutil.which("git"):
            self.skipTest("git not installed")
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo(Path(d))
            (repo / "sub").mkdir()
            prof = Path(d) / "prof"
            prof.mkdir()
            self._db_many(prof, [str(repo), str(repo / "sub"), str(repo)])
            calls = []
            real = ob._git

            def spy(args, cwd, timeout=ob.GIT_TIMEOUT, hardened=None):
                calls.append(args[0])
                return real(args, cwd, timeout, hardened)
            with mock.patch.object(ob, "_git", spy):
                trees = ob.read_worktrees(prof)
                self.assertEqual(calls.count("rev-parse"), 1, calls)  # repo/sub is inside a known worktree
                calls.clear()
                ob.read_diff(prof, trees[0]["path"])
                self.assertNotIn("rev-parse", calls)  # the kept scan, not a rescan
                self.assertNotIn("worktree", calls)
                calls.clear()
                with mock.patch.object(ob.time, "monotonic", return_value=time.monotonic() + ob.WORKTREES_TTL + 1):
                    ob.read_diff(prof, trees[0]["path"])
                self.assertIn("rev-parse", calls)  # stale: scanned again

    def test_branch_diff_combines_commits_and_reports_source_and_uncommitted(self):
        import shutil
        import subprocess
        if not shutil.which("git"):
            self.skipTest("git not installed")
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        run = lambda cwd, *a: subprocess.run(["git", *a], cwd=cwd, check=True, env=env, capture_output=True, text=True)
        with tempfile.TemporaryDirectory() as d:
            bare = Path(d) / "origin.git"
            run(Path(d), "init", "-q", "--bare", "-b", "main", str(bare))
            repo = Path(d) / "work"
            run(Path(d), "clone", "-q", str(bare), str(repo))
            (repo / "base.txt").write_text("base\n", encoding="utf-8")
            run(repo, "add", "base.txt")
            run(repo, "commit", "-q", "-m", "init")
            run(repo, "push", "-q", "-u", "origin", "main")
            run(repo, "remote", "set-head", "origin", "main")
            base_sha = run(repo, "rev-parse", "HEAD").stdout.strip()

            # Feature branch with three commits
            run(repo, "checkout", "-q", "-b", "feat/three")
            for idx, name in enumerate(("one.txt", "two.txt", "three.txt"), 1):
                (repo / name).write_text(f"v{idx}\n", encoding="utf-8")
                run(repo, "add", name)
                run(repo, "commit", "-q", "-m", f"commit {idx}")
            head_sha = run(repo, "rev-parse", "HEAD").stdout.strip()

            prof = Path(d) / "prof"
            prof.mkdir()
            self._db(prof, str(repo))
            trees = ob.read_worktrees(prof)

            # Clean tree: Branch shows all three commits; Uncommitted still falls back to last commit
            uncomm = ob.read_diff(prof, trees[0]["path"])
            self.assertEqual(uncomm["scope"], "last commit")
            self.assertEqual([f["path"] for f in uncomm["files"]], ["three.txt"])

            br = ob.read_diff(prof, trees[0]["path"], scope="branch")
            self.assertEqual(br["scope"], "branch")
            self.assertEqual(br["base"], base_sha)
            self.assertEqual(br["head"], head_sha)
            self.assertEqual(br["baseRef"], "origin/main")
            self.assertEqual(br["baseSource"], "remote_head")
            self.assertEqual(br["uncommittedCount"], 0)
            self.assertNotIn("unavailable", br)
            self.assertEqual([f["path"] for f in br["files"]], ["one.txt", "three.txt", "two.txt"])

            # Uncommitted changes are excluded from Branch and counted
            (repo / "one.txt").write_text("v1\ndirty\n", encoding="utf-8")
            (repo / "scratch.txt").write_text("untracked\n", encoding="utf-8")
            br_dirty = ob.read_diff(prof, trees[0]["path"], scope="branch")
            self.assertEqual(br_dirty["uncommittedCount"], 2)
            self.assertNotIn("dirty", br_dirty["patch"])
            self.assertNotIn("scratch.txt", [f["path"] for f in br_dirty["files"]])

            # Removing refs/remotes/origin/HEAD falls back to origin/main and labels it as fallback
            run(repo, "symbolic-ref", "-d", "refs/remotes/origin/HEAD")
            br_fb = ob.read_diff(prof, trees[0]["path"], scope="branch")
            self.assertEqual(br_fb["baseRef"], "origin/main")
            self.assertEqual(br_fb["baseSource"], "fallback")
            self.assertEqual(br_fb["base"], base_sha)

            # Truncation cap applies to Branch scope
            with mock.patch.object(ob, "DIFF_MAX", 40):
                br_cut = ob.read_diff(prof, trees[0]["path"], scope="branch")
                self.assertTrue(br_cut["truncated"])
                self.assertEqual(len(br_cut["patch"]), 40)

    def test_branch_diff_unavailable_states_and_invalid_scope(self):
        import shutil
        import subprocess
        if not shutil.which("git"):
            self.skipTest("git not installed")
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        run = lambda cwd, *a: subprocess.run(["git", *a], cwd=cwd, check=True, env=env, capture_output=True, text=True)
        with tempfile.TemporaryDirectory() as d:
            bare = Path(d) / "origin.git"
            run(Path(d), "init", "-q", "--bare", "-b", "main", str(bare))
            repo = Path(d) / "work"
            run(Path(d), "clone", "-q", str(bare), str(repo))
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            run(repo, "add", "a.txt")
            run(repo, "commit", "-q", "-m", "init")
            run(repo, "push", "-q", "-u", "origin", "main")
            run(repo, "remote", "set-head", "origin", "main")
            prof = Path(d) / "prof"
            prof.mkdir()
            self._db(prof, str(repo))
            trees = ob.read_worktrees(prof)

            # On comparison branch itself (main)
            on_base = ob.read_diff(prof, trees[0]["path"], scope="branch")
            self.assertEqual(on_base["unavailable"], "on_base")
            self.assertEqual(on_base["baseRef"], "origin/main")
            self.assertEqual(on_base["files"], [])

            # Detached HEAD
            run(repo, "checkout", "-q", "--detach", "HEAD")
            detached = ob.read_diff(prof, trees[0]["path"], scope="branch")
            self.assertEqual(detached["unavailable"], "detached")

            # Orphan branch (no merge base with origin/main)
            run(repo, "checkout", "-q", "--orphan", "orphan-branch")
            run(repo, "rm", "-rf", "-q", ".")
            (repo / "o.txt").write_text("orphan\n", encoding="utf-8")
            run(repo, "add", "o.txt")
            run(repo, "commit", "-q", "-m", "orphan")
            no_mb = ob.read_diff(prof, trees[0]["path"], scope="branch")
            self.assertEqual(no_mb["unavailable"], "no_merge_base")

            # Local repo with no remote comparison refs at all
            local_dir = Path(d) / "local"
            local_dir.mkdir()
            local_only = self._repo(local_dir)
            run(local_only, "checkout", "-q", "-b", "feat/local")
            prof2 = Path(d) / "prof2"
            prof2.mkdir()
            self._db(prof2, str(local_only))
            trees2 = ob.read_worktrees(prof2)
            no_ref = ob.read_diff(prof2, trees2[0]["path"], scope="branch")
            self.assertEqual(no_ref["unavailable"], "no_ref")

            # Invalid scope rejected
            with self.assertRaises(ob.BridgeError) as cm:
                ob.read_diff(prof, trees[0]["path"], scope="bogus")
            self.assertEqual(cm.exception.code, "bad_request")



class Media(BridgeCase):
    """media.read: only files the bot named in a MEDIA: line of its main chat or an elsewhere session."""

    def _db(self, prof: Path, rows: list[tuple[str, str, str]]):
        import sqlite3
        con = sqlite3.connect(prof / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT)")
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT)")
        con.executemany("INSERT INTO sessions VALUES (?, ?, ?)",
                        [("main", "tui", ob.BOT_CHAT_TITLE), ("sl", "slack", None), ("cli", "cli", "scratch"),
                         ("sub", "subagent", None), ("th", "tui", ob.THREAD_PREFIX + "Render the clip"),
                         ("fake", "cli", "omher  Render the clip"), ("like", "cli", "omher _ x")])
        con.executemany("INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)", rows)
        con.commit()
        con.close()

    def _files(self, d: Path) -> dict[str, Path]:
        out = d / "out"
        out.mkdir()
        f = {"png": out / "a.png", "slack": out / "s.mp4", "user": out / "u.png", "cli": out / "c.png",
             "sub": out / "sub.png", "prose": out / "p.png", "secret": d / "secret.txt", "thread": out / "t.mp4",
             "fake": out / "fake.png", "like": out / "like.png"}
        for p in f.values():
            p.write_bytes(b"\x89PNG-ish")
        if CAN_SYMLINK:
            (out / "link.png").symlink_to(f["secret"])
            (out / "inner.png").symlink_to(f["png"])
        (out / "dir.png").mkdir()
        return f

    async def test_serves_only_named_files(self):
        async with Env() as env:
            prof = env.home / "profiles" / "kami"
            f = self._files(prof)
            out = f["png"].parent
            self._db(prof, [
                ("main", "assistant", f"Here.\n\nMEDIA:{f['png']}\nMEDIA:{out / 'link.png'}\nMEDIA:{out / 'inner.png'}"
                                      f"\nMEDIA:{out / 'dir.png'}"),
                ("sl", "assistant", f"MEDIA:{f['slack']}"),
                ("main", "user", f"MEDIA:{f['user']}"),
                ("cli", "assistant", f"MEDIA:{f['cli']}"),
                ("sub", "assistant", f"MEDIA:{f['sub']}"),
                ("main", "assistant", f"see MEDIA:{f['prose']} and\n```\nMEDIA:{f['secret']}\n```"),
                ("th", "assistant", f"Rendered.\n\nMEDIA:{f['thread']}"),
                ("fake", "assistant", f"MEDIA:{f['fake']}"),
                ("like", "assistant", f"MEDIA:{f['like']}"),
            ])
            s = await self.open(env)
            r = await s.req("media.read", bot="kami", path=str(f["png"]))
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"]["mime"], "image/png")
            self.assertEqual(r["result"]["size"], 8)
            self.assertEqual(r["result"]["name"], "a.png")
            import base64
            self.assertEqual(base64.b64decode(r["result"]["data_base64"]), b"\x89PNG-ish")
            info = await s.req("media.read", bot="kami", path=str(f["png"]), info=True)
            self.assertNotIn("data_base64", info["result"])
            self.assertEqual(info["result"]["size"], 8)
            self.assertTrue((await s.req("media.read", bot="kami", path=str(f["slack"])))["ok"], "elsewhere session")
            if CAN_SYMLINK:
                self.assertTrue((await s.req("media.read", bot="kami", path=str(out / "inner.png")))["ok"],
                                "a symlink inside its own folder")
            # a thread (or folder chat) omher made is the bot's own chat too: what it sends there plays in the thread
            self.assertTrue((await s.req("media.read", bot="kami", path=str(f["thread"])))["ok"], "a thread's answer")
            for path, why in [(f["user"], "a user message"), (f["cli"], "a cli session"), (f["sub"], "a subagent"),
                              (f["prose"], "not a whole line"), (f["secret"], "fenced code"),
                              (out / "link.png", "symlink escape"), (out / "dir.png", "a directory"),
                              (out / "never.png", "never named"), (Path("/etc/hosts"), "never named"),
                              (f["fake"], "a cli session titled like a thread"),
                              (f["like"], "a LIKE wildcard in the prefix")]:
                r = await s.req("media.read", bot="kami", path=str(path))
                self.assertFalse(r["ok"], why)
                self.assertEqual(r["error"]["code"], "not_found", why)
            r = await s.req("media.read", bot="kami", path="")
            self.assertEqual(r["error"]["code"], "bad_request")

    async def test_a_thread_png_under_the_profile_workspace_is_served_as_an_image(self):
        """A thread as Hermes files it today (`source='local'`, titled `omher · …`) answering with a MEDIA line of an
        absolute png under the profile's workspace: `media.read` serves it as an image, as the Bubble asks for it."""
        import base64
        import sqlite3
        async with Env() as env:
            prof = env.home / "profiles" / "kami"
            png = prof / "workspace" / "media" / "imagen" / "chart_1.png"
            png.parent.mkdir(parents=True)
            png.write_bytes(b"\x89PNG\r\n\x1a\n")
            con = sqlite3.connect(prof / "state.db")
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT)")
            con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT)")
            con.execute("INSERT INTO sessions VALUES (?, ?, ?)", ("local-th", "local", ob.THREAD_PREFIX + "Draw it"))
            con.execute("INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)",
                        ("local-th", "assistant", f"Here it is.\n\nMEDIA:{png}"))
            con.commit()
            con.close()
            s = await self.open(env)
            r = await s.req("media.read", bot="kami", path=str(png))
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"]["mime"], "image/png")
            self.assertEqual(base64.b64decode(r["result"]["data_base64"]), b"\x89PNG\r\n\x1a\n")

    def test_too_big_is_never_read(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            prof = Path(d)
            big = prof / "big.mp4"
            with open(big, "wb") as fh:  # sparse: 25 MB + 1 without writing it
                fh.truncate(ob.MEDIA_MAX + 1)
            self._db(prof, [("main", "assistant", f"MEDIA:{big}")])
            real_open = open
            opened = []

            def spy(path, *a, **kw):
                opened.append(str(path))
                return real_open(path, *a, **kw)

            with mock.patch("builtins.open", spy):
                r = ob.read_media(prof, str(big))
            self.assertEqual(r["too_big"], True)
            self.assertEqual(r["size"], ob.MEDIA_MAX + 1)
            self.assertNotIn("data_base64", r)
            self.assertNotIn(os.path.realpath(big), [os.path.realpath(p) for p in opened])

    def test_a_file_named_long_ago_is_still_found_past_the_newest_rows(self):
        """media_named reads the newest rows first; a file named further back is still served, one never named is not."""
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            prof = Path(d)
            old, new = prof / "old.png", prof / "new.png"
            old.write_bytes(b"o")
            new.write_bytes(b"n")
            filler = [("main", "user", f"filler {i}") for i in range(30)]
            self._db(prof, [("main", "assistant", f"MEDIA:{old}"), *filler, ("main", "assistant", f"MEDIA:{new}")])
            with mock.patch.object(ob, "MEDIA_RECENT", 5):
                self.assertTrue(ob.media_named(prof, str(new)), "in the newest rows")
                self.assertTrue(ob.media_named(prof, str(old)), "older than the newest rows")
                self.assertFalse(ob.media_named(prof, str(prof / "never.png")))
                self.assertEqual(ob.read_media(prof, str(old))["size"], 1)

    def test_state_db_is_opened_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            prof = Path(d)
            (prof / "a.png").write_bytes(b"x")
            self._db(prof, [("main", "assistant", f"MEDIA:{prof / 'a.png'}")])
            before = (prof / "state.db").stat().st_mtime_ns
            self.assertEqual(ob.read_media(prof, str(prof / "a.png"))["size"], 1)
            self.assertEqual((prof / "state.db").stat().st_mtime_ns, before)

    def test_media_lines_match_the_ui_parser(self):
        text = "Done.\nMEDIA:/w/a.png\n  MEDIA: `/w/b c.mp4`\nsee MEDIA:/w/x.png\nMEDIA:rel.png\n```\nMEDIA:/w/f.png\n```"
        self.assertEqual(ob.media_paths(text), ["/w/a.png", "/w/b c.mp4"])

DAG_FIXTURES = HERE / "fixtures" / "dag"
FAN, CANCELLED, SMALL = (
    "20261102_235818_fcfb1bdd-96bc7f91f27a766c", "20261026_134438_3ae70257-dac2fb5045223e90",
    "20261028_093610_1b12a114-ba5ac497c940e83f")


def _runs_profile(root: Path, sessions, dag_src: Path = DAG_FIXTURES) -> tuple[Path, Path]:
    """A profile whose config points OMH at `root/omh`, a copy of the dag dir there, and a state.db holding
    `sessions`. Returns (profile dir, dag dir)."""
    import shutil
    import sqlite3
    prof, dag = root / "prof", root / "omh" / "runtime" / "dag"
    prof.mkdir(parents=True)
    shutil.copytree(dag_src, dag, symlinks=True)
    (prof / "config.yaml").write_text(
        f"plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: '{root / 'omh'}'\n", encoding="utf-8")
    con = sqlite3.connect(prof / "state.db")
    con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT)")
    con.executemany("INSERT INTO sessions VALUES (?, 'discord')", [(s,) for s in sessions])
    con.commit()
    con.close()
    return prof, dag


def _mtimes(*roots: Path) -> dict:
    return {p: p.lstat().st_mtime_ns for r in roots for p in ([r] if r.is_file() else r.rglob("*"))}


class Runs(unittest.TestCase):
    """runs.list / runs.get over OMH dag records: read-only, owned by the bot through its state.db sessions."""

    def test_list_and_get_only_the_bots_runs_and_write_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), ["20261102_235818_fcfb1bdd", "20261026_134438_3ae70257"])
            before = _mtimes(dag, prof)
            runs = ob.DagRuns().list("kami", prof)
            self.assertEqual([r["id"] for r in runs], ["dag:20261102_235818_fcfb1bdd/codex-coexist",
                                                       "dag:20261026_134438_3ae70257/omh-dap"])  # newest first
            fan, cancelled = runs
            # the failed discovery node was fixed by its two repairs: repaired, not an open failure
            self.assertEqual((fan["state"], fan["counts"]), ("done", {"nodes": 6, "done": 5, "running": 0, "failed": 0,
                                                                      "repaired": 1}))
            self.assertEqual(cancelled["state"], "cancelled")
            self.assertNotIn("nodes", fan)
            got = ob.DagRuns().get("kami", prof, fan["id"])
            nodes = {n["id"]: n for n in got["run"]["nodes"]}
            self.assertEqual(nodes["t1-discovery"]["state"], "failed")
            self.assertEqual(nodes["t5-verify"]["layer"], 2)
            self.assertEqual(sum(len(n["deps"]) for n in nodes.values()), 4)
            self.assertEqual(sorted(got["handoffs"]), ["t1-hermes", "t2-status-update", "t3-doctor", "t4-fence", "t5-verify"])
            self.assertNotIn("handoff", nodes["t1-discovery"])
            self.assertTrue(all(len(t) <= ob.HANDOFF_MAX for t in got["handoffs"].values()))
            self.assertEqual(len(got["handoffs"]["t5-verify"]), ob.HANDOFF_MAX)  # 12.5k on disk, clipped
            with self.assertRaises(ob.BridgeError) as e:  # a run of another bot's session
                ob.DagRuns().get("kami", prof, "dag:20261028_093610_1b12a114/route-hint-dedup")
            self.assertEqual(e.exception.code, "not_found")
            self.assertEqual(_mtimes(dag, prof), before, "a runs read wrote something")

    def test_each_dag_run_says_where_it_was_started(self):
        # the session that started the run, read in one batched read-only query: a bot room, an automation, a
        # subagent the bot's chat spawned (followed up to that chat), a subagent with no known parent and a thread
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), [])
            (prof / "state.db").unlink()
            con = sqlite3.connect(prof / "state.db")
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, parent_session_id TEXT)")
            con.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?)", [
                ("20261026_134438_3ae70257", "bot_room", "Release triage", None),
                ("20261028_093610_1b12a114", "cron", "Morning brief", None),
                ("main", "local", "Bot Chat", None),
                ("20261102_235818_fcfb1bdd", "subagent", "codex helper", "main"),
                ("20261108_213859_c9a97486", "omher", "omher · Fix the login page", None)])
            con.commit()
            con.close()
            before = _mtimes(dag, prof)
            got = {r["id"].split("/")[0]: r.get("origin") for r in ob.DagRuns().list("kami", prof)}
            self.assertEqual(_mtimes(dag, prof), before, "the origin read wrote something")
            self.assertEqual(got["dag:20261026_134438_3ae70257"], {"session": "20261026_134438_3ae70257", "kind": "room",
                                                                    "source": "bot_room", "title": "Release triage"})
            self.assertEqual(got["dag:20261028_093610_1b12a114"]["kind"], "cron")
            self.assertEqual(got["dag:20261102_235818_fcfb1bdd"], {"session": "main", "kind": "main"})
            # a subagent whose parent Hermes did not keep stays a subagent, also when the parent row is gone
            self.assertEqual(ob.origin_of("sa", {"sa": {"source": "subagent", "title": "h", "up": "gone"}, "gone": {}}),
                             {"session": "sa", "kind": "subagent", "title": "h"})
            self.assertEqual(ob.origin_of("sa", {"sa": {"source": "subagent", "title": "lost helper"}}),
                             {"session": "sa", "kind": "subagent", "title": "lost helper"})
            self.assertEqual(got["dag:20261108_213859_c9a97486"]["kind"], "thread")

    def test_a_state_db_without_session_facts_leaves_runs_without_an_origin(self):
        # the sessions table has no title column: the runs list as before, with no origin and no error
        with tempfile.TemporaryDirectory() as d:
            prof, _ = _runs_profile(Path(d), ["20261028_093610_1b12a114"])
            runs = ob.DagRuns().list("kami", prof)
            self.assertEqual([r["state"] for r in runs], ["done"])
            self.assertNotIn("origin", runs[0])

    def test_a_record_cut_mid_write_keeps_the_last_good_parse(self):
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), ["20261028_093610_1b12a114"])
            reader = ob.DagRuns()
            first = reader.list("kami", prof)
            self.assertEqual([r["state"] for r in first], ["done"])
            rec = dag / SMALL / "route-hint-dedup.json"
            rec.write_text((HERE / "fixtures" / "dag-truncated.json").read_text(encoding="utf-8"), encoding="utf-8")
            st = rec.stat()
            os.utime(rec, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
            self.assertEqual(reader.list("kami", prof), first)
            self.assertEqual(reader.get("kami", prof, first[0]["id"])["run"]["state"], "done")
            # a fresh reader that never saw it whole skips it rather than raising
            self.assertEqual(ob.DagRuns().list("kami", prof), [])

    def test_a_runs_goal_criteria_are_its_done_means(self):
        """OMH's `criteria` (the goal split into checkable outcomes) ride on the run as id + one line: a malformed one,
        one with no text or a bad id is dropped, token-like text is masked, at most 12, a run without them has no key."""
        rec = {"run": "r", "session_id": "s", "goal": "g", "nodes": [{"id": "a"}], "criteria": [
            {"id": "c1", "text": "  The tool is\n opt-in  "}, {"id": "Bad Id", "text": "x"}, {"id": "c2", "text": " "},
            "c3", {"id": "c4", "text": "key sk-abcdefghijklmnopqrstuvwxyz0123 stays out"},
            *({"id": f"n{i}", "text": "y" * 300} for i in range(20))]}
        run = ob.dag_to_run(rec, "kami")
        self.assertEqual([c["id"] for c in run["criteria"]][:3], ["c1", "c4", "n0"])
        self.assertEqual(run["criteria"][0]["text"], "The tool is opt-in")
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz0123", run["criteria"][1]["text"])
        self.assertEqual(len(run["criteria"]), ob.DAG_CRITERIA_MAX)
        self.assertTrue(all(len(c["text"]) <= ob.DAG_CRITERION_CHARS for c in run["criteria"]))
        # no verify attempt was read: each one says so, and names no node
        self.assertEqual(set(run["criteria"][0]), {"id", "text", "status"})
        self.assertEqual({c["status"] for c in run["criteria"]}, {"unchecked"})
        self.assertEqual(run["criteriaCount"], {"met": 0, "total": ob.DAG_CRITERIA_MAX})
        for bare in (ob.dag_to_run({**rec, "criteria": []}, "kami"),
                     ob.dag_to_run({k: v for k, v in rec.items() if k != "criteria"}, "kami")):
            self.assertNotIn("criteria", bare)
            self.assertNotIn("criteriaCount", bare)
        # the summary `runs.list` sends carries them too (only the nodes are left out)
        self.assertEqual(ob.run_summary(run)["criteria"], run["criteria"])
        self.assertEqual(ob.run_summary(run)["criteriaCount"], run["criteriaCount"])

    @staticmethod
    def _criteria_run(nodes, criteria=("api", "docs"), **more):
        """A dag record with `criteria` and `nodes`; a node is (id, role, attempts) and an attempt is
        (outcome, settled_at, criteria read or None)."""
        return {"run": "r", "session_id": "s", "criteria": [{"id": c, "text": f"The {c} holds"} for c in criteria],
                "nodes": [{"id": i, "label": f"Node {i}", **({"role": role} if role else {}), "attempts": [
                    {"n": k + 1, "outcome": outcome, "settled_at": at, **({"criteria": read} if read is not None else {})}
                    for k, (outcome, at, read) in enumerate(attempts)]} for i, role, attempts in nodes], **more}

    @staticmethod
    def _said(run):
        return {c["id"]: (c["status"], c.get("node"), c.get("attempt")) for c in run["criteria"]}

    def test_each_criterion_says_what_the_verify_node_read(self):
        """OMH's `criteria_view`, kept by `dag_criterion_reads`: `met`, `unmet`, `unobserved` as the verify node's
        read marks them, with that node and attempt; `unchecked`, with neither, for one no read names."""
        rec = self._criteria_run(
            [("build", "build", [("accepted", 5.0, {"api": "met", "docs": "met", "perf": "met", "ux": "met"})]),
             ("check", "verify", [("failed", 20.0, {"api": "met", "docs": "unmet", "perf": "unobserved", "ux": "passed",
                                                    "gone": "met"})])],
            criteria=("api", "docs", "perf", "ux"))
        rec["criteria"][0]["text"] = "  The key sk-abcdefghijklmnopqrstuvwxyz0123\n stays out  " + "y" * 300
        run = ob.dag_to_run(rec, "kami")
        # a build node's `criteria` is no read, a word that is no status is no status, an id the run lacks is dropped
        self.assertEqual(self._said(run), {"api": ("met", "check", 1), "docs": ("unmet", "check", 1),
                                           "perf": ("unobserved", "check", 1), "ux": ("unchecked", None, None)})
        self.assertEqual(set(run["criteria"][3]), {"id", "text", "status"})
        self.assertEqual(run["criteriaCount"], {"met": 1, "total": 4})
        # the text is still one clipped line with token-like text masked
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz0123", run["criteria"][0]["text"])
        self.assertNotIn("\n", run["criteria"][0]["text"])
        self.assertEqual(len(run["criteria"][0]["text"]), ob.DAG_CRITERION_CHARS)
        # the verify node's attempt carries what it read, in the criteria's order: the status words only
        build, check = run["nodes"]
        self.assertNotIn("criteria", build["attempts"][0])
        self.assertEqual(check["attempts"][0]["criteria"], [{"id": "api", "status": "met"}, {"id": "docs", "status": "unmet"},
                                                           {"id": "perf", "status": "unobserved"}])
        # no verdict is derived: the run says nothing beyond the record's own words
        self.assertFalse({"verdict", "goal_verdict", "verdict_reasons"} & set(run))

    def test_only_a_verify_nodes_last_attempt_is_read(self):
        # the re-run marked docs unmet: the earlier attempt's `met` is never shown
        rec = self._criteria_run([("check", "verify", [("failed", 10.0, {"api": "met", "docs": "met"}),
                                                       ("failed", 30.0, {"api": "met", "docs": "unmet"})])])
        run = ob.dag_to_run(rec, "kami")
        self.assertEqual(self._said(run), {"api": ("met", "check", 2), "docs": ("unmet", "check", 2)})
        self.assertEqual([a.get("criteria") for a in run["nodes"][0]["attempts"]],
                         [[{"id": "api", "status": "met"}, {"id": "docs", "status": "met"}],
                          [{"id": "api", "status": "met"}, {"id": "docs", "status": "unmet"}]])
        # a last attempt with no read (its handoff was not read, or it is still out) leaves nothing checked
        for last in (("accepted", 30.0, None), ("", None, None)):
            rec = self._criteria_run([("check", "verify", [("failed", 10.0, {"api": "met", "docs": "met"}), last])])
            run = ob.dag_to_run(rec, "kami")
            self.assertEqual(self._said(run), {"api": ("unchecked", None, None), "docs": ("unchecked", None, None)})
            self.assertEqual(run["criteriaCount"], {"met": 0, "total": 2})

    def test_a_superseded_check_counts_for_nothing(self):
        # `reverify` sits in an older repair group of `build` and was not accepted: OMH calls it superseded
        nodes = [("build", "build", [("failed", 5.0, None)]),
                 ("reverify", "verify", [("failed", 20.0, {"api": "met", "docs": "met"})]),
                 ("fix2", "build", [("accepted", 30.0, None)])]
        run = ob.dag_to_run(self._criteria_run(nodes, repairs={"build": [["reverify"], ["fix2"]]}), "kami")
        self.assertEqual(self._said(run), {"api": ("unchecked", None, None), "docs": ("unchecked", None, None)})
        # its own attempt still says what it read (the node's drawer shows it)
        self.assertEqual(run["nodes"][1]["attempts"][0]["criteria"], [{"id": "api", "status": "met"}, {"id": "docs", "status": "met"}])
        # in the latest group, accepted in an older one, or under a root the record does not hold: it counts
        for repairs in ({"build": [["reverify"]]}, {"build": [["fix2"], ["reverify"]]}, {"gone": [["reverify"], ["fix2"]]}, {}):
            run = ob.dag_to_run(self._criteria_run(nodes, repairs=repairs), "kami")
            self.assertEqual(self._said(run)["api"], ("met", "reverify", 1), repairs)
        nodes[1] = ("reverify", "verify", [("accepted", 20.0, {"api": "met", "docs": "met"})])
        run = ob.dag_to_run(self._criteria_run(nodes, repairs={"build": [["reverify"], ["fix2"]]}), "kami")
        self.assertEqual(self._said(run)["api"], ("met", "reverify", 1))

    def test_the_newest_read_naming_a_criterion_wins(self):
        # by settle time, whatever the record's order; a read that does not name a criterion leaves the older one
        rec = self._criteria_run([("late", "verify", [("failed", 40.0, {"api": "unmet"})]),
                                  ("early", "verify", [("failed", 20.0, {"api": "met", "docs": "unobserved"})])])
        self.assertEqual(self._said(ob.dag_to_run(rec, "kami")), {"api": ("unmet", "late", 1), "docs": ("unobserved", "early", 1)})
        # the same moment (or no usable time): the later node in the record wins
        for at in (20.0, None, True, float("nan"), float("inf")):
            rec = self._criteria_run([("first", "verify", [("failed", at, {"api": "met"})]),
                                      ("second", "verify", [("blocked", at, {"api": "unobserved"})])])
            self.assertEqual(self._said(ob.dag_to_run(rec, "kami"))["api"], ("unobserved", "second", 1), at)

    def test_a_node_stored_without_a_role_is_a_check_when_it_reads_like_one(self):
        # OMH's `node_role`: a declared role stands; without one the id and label decide, a baseline word first
        read = {"api": "met", "docs": "met"}
        for node_id, label, role, counts in (
                ("check", "Node check", "verify", True), ("verify-export", "Verify the export", "build", False),
                ("verify-export", "Node x", None, True), ("t5", "Independent audit", None, True),
                ("t5", "QA pass", "tester", True), ("t5", "Validate the docs", None, True),
                ("baseline-audit", "Audit the baseline", None, False), ("t5", "Reverify", None, False),
                ("check", "Node check", None, False), ("t5", "Review the diff", None, False)):
            rec = self._criteria_run([(node_id, role, [("failed", 10.0, read)])])
            rec["nodes"][0]["label"] = label
            run = ob.dag_to_run(rec, "kami")
            self.assertEqual(run["criteriaCount"]["met"], 2 if counts else 0, (node_id, label, role))
            self.assertEqual("criteria" in run["nodes"][0]["attempts"][0], counts, (node_id, label, role))

    def test_symlinked_handoffs_and_folders_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), ["20261028_093610_1b12a114", "20261026_134438_3ae70257"])
            secret = Path(d) / "outside.md"
            secret.write_text("outside the dag dir", encoding="utf-8")
            small = dag / SMALL / "route-hint-dedup"
            (small / "verify.md").unlink()
            try:
                (small / "verify.md").symlink_to(secret)
            except OSError:
                self.skipTest("this system cannot make symlinks (Windows without the privilege)")
            folder = dag / CANCELLED / "omh-dap"
            import shutil
            shutil.move(str(folder), str(Path(d) / "moved"))
            folder.symlink_to(Path(d) / "moved", target_is_directory=True)
            reader = ob.DagRuns()
            got = reader.get("kami", prof, "dag:20261028_093610_1b12a114/route-hint-dedup")
            self.assertEqual(sorted(got["handoffs"]), ["implement"])
            self.assertNotIn("handoff", got["run"]["nodes"][1])
            got = reader.get("kami", prof, "dag:20261026_134438_3ae70257/omh-dap")
            self.assertEqual(got["handoffs"], {})
            self.assertFalse(any("outside the dag dir" in t for t in got["handoffs"].values()))

    def test_a_running_run_quiet_for_a_day_with_no_helper_reporting_is_stale_not_live(self):
        from datetime import datetime, timezone
        v02 = "dag:20261108_213859_c9a97486/omher-v02"
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), ["20261108_213859_c9a97486"])
            rec = next(dag.glob("*/omher-v02.json"))
            updated = json.loads(rec.read_text(encoding="utf-8"))["updated_at"]
            os.utime(rec, (updated, updated))  # the file changed when the record says it did
            reader = ob.DagRuns(ob.Delegations(tz=timezone.utc))
            one = lambda now: next(r for r in reader.list("kami", prof, now=now) if r["id"] == v02)
            # ten minutes after its last change it is live
            self.assertEqual((one(updated + 600)["state"], one(updated + 600).get("stale")), ("running", None))
            # a day and a bit with no change: still "running" as the record says, but stale, and listed after
            # every live run (a run settled since sorts by its own time as before)
            quiet = one(updated + ob.QUIET_RUN + 60)
            self.assertEqual((quiet["state"], quiet["stale"]), ("running", True))
            self.assertEqual(quiet["counts"]["running"], 3)
            # runs.get marks it the same way runs.list does
            self.assertEqual(reader.get("kami", prof, v02)["run"].get("stale"), one(time.time()).get("stale"))
            # the file itself changed since (a newer write than its updated_at): live again
            os.utime(rec, (updated + ob.QUIET_RUN, updated + ob.QUIET_RUN))
            self.assertNotIn("stale", one(updated + ob.QUIET_RUN + 60))
            os.utime(rec, (updated, updated))
            # a helper of one of its nodes still writing its log: live, however old the record
            folder = prof / "cache" / "delegation" / "live" / "deleg_00aa11cc"
            folder.mkdir(parents=True)
            now = updated + 3 * ob.QUIET_RUN
            started = datetime.fromtimestamp(now - 7200, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            (folder / "manifest.json").write_text(json.dumps({"started": started, "tasks": [
                {"index": 0, "goal": "[dag:omher-v02/t2-attach] attach", "status": "running"}]}), encoding="utf-8")
            (folder / "task-0.log").write_text(f"goal: attach\nstarted: {started}\n", encoding="utf-8")
            for f in folder.iterdir():
                os.utime(f, (now - 120, now - 120))
            self.assertNotIn("stale", one(now))
            # the same helper silent for over an hour (stalled): stale
            for f in folder.iterdir():
                os.utime(f, (now - ob.STALE_AFTER - 60, now - ob.STALE_AFTER - 60))
            self.assertTrue(one(now)["stale"])

    def test_only_running_dag_runs_can_be_stale(self):
        run = {"id": "dag:s/x", "state": "done", "updated": 0.0, "nodes": []}
        self.assertNotIn("stale", ob.mark_stale(dict(run), None, [], 10 * ob.QUIET_RUN))
        self.assertTrue(ob.mark_stale(dict(run, state="running"), None, [], 10 * ob.QUIET_RUN)["stale"])
        self.assertNotIn("stale", ob.mark_stale(dict(run, state="running"), None, [], ob.QUIET_RUN - 1))

    def test_no_dag_dir_or_no_state_db_means_no_runs(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ob.DagRuns().list("kami", Path(d)), [])

    def test_a_cyclic_record_is_skipped_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), ["20261028_093610_1b12a114"])
            rec = dag / SMALL / "route-hint-dedup.json"
            data = json.loads(rec.read_text(encoding="utf-8"))
            data["nodes"][0]["depends_on"] = ["verify"]
            rec.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(ob.DagRuns().list("kami", prof), [])
            with self.assertRaises(ValueError):
                ob.layer_of([{"id": "a", "deps": ["b"]}, {"id": "b", "deps": ["a"]}])

    def test_a_copy_of_the_real_dag_dir_lists_runs(self):
        """Real `~/.omh/runtime/dag`, copied to a temp dir, owned through the real sessions it names."""
        real = Path.home() / ".omh" / "runtime" / "dag"
        if not real.is_dir() or not any(real.glob("*/*.json")):
            self.skipTest("no real dag runs on this machine")
        sids = set()
        for f in real.glob("*/*.json"):
            try:
                sids.add(json.loads(f.read_text(encoding="utf-8"))["session_id"])
            except (ValueError, KeyError, OSError):
                continue
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), sorted(sids), dag_src=real)
            runs = ob.DagRuns().list("kami", prof)
            self.assertGreaterEqual(len(runs), 1)
            live = [r["state"] == "running" and not r.get("stale") for r in runs]
            self.assertEqual(live, sorted(live, reverse=True))  # live runs first (a stale one sorts by its time)
            got = ob.DagRuns().get("kami", prof, runs[0]["id"])
            self.assertEqual(len(got["run"]["nodes"]), runs[0]["counts"]["nodes"])


FIX = HERE / "fixtures"


class RunsJoin(unittest.TestCase):
    """T5: who ran each node. Delegation folders give the helper's model, OMH's route records the category it went
    out under, a run's fanout unit files the agent CLI (codex) that took a fanout node. Read-only."""

    def test_route_table_keeps_the_newest_record_per_category_from_the_bots_sessions(self):
        records = ob.load_route_records(FIX)
        self.assertGreater(len(records), 5)
        table = ob.route_table(records, {"20261108_213859_c9a97486"})
        self.assertEqual(table["unspecified-high"]["model"], "claude-opus-5-5")
        self.assertEqual(table["review"], {"model": "claude-opus-5-5", "provider": "claude-proxy", "effort": "high"})
        # another session's records are not this bot's
        self.assertEqual(ob.route_table(records, {"nobody"}), {})

    def test_fanout_owners_name_the_agent_cli_and_skip_anything_else(self):
        folder = FIX / "dag" / "20261102_235818_fcfb1bdd-96bc7f91f27a766c" / "codex-coexist"
        owners = ob.fanout_owners(folder)
        self.assertEqual(owners, {"t1-discovery": "codex", "t2-status-update": "codex", "t3-doctor": "codex",
                                  "t1-hermes": "codex", "t4-fence": "codex"})
        with tempfile.TemporaryDirectory() as d:
            f = Path(d)
            (f / "fanout-abc123-units.json").write_text("{not json", encoding="utf-8")
            (f / "notes-units.json").write_text('{"units": [{"unit_id": "x", "owner": "codex"}]}', encoding="utf-8")
            self.assertEqual(ob.fanout_owners(f), {})
            self.assertEqual(ob.fanout_owners(f / "missing"), {})

    def test_every_node_of_the_live_fanout_gets_a_model_to_show(self):
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), ["20261102_235818_fcfb1bdd"])
            (Path(d) / "omh" / "routing").mkdir(parents=True)
            (Path(d) / "omh" / "routing" / "route-provenance.json").write_text(
                (FIX / "routing" / "route-provenance.json").read_text(encoding="utf-8"), encoding="utf-8")
            before = _mtimes(dag, Path(d) / "omh" / "routing")
            got = ob.DagRuns().get("kami", prof, "dag:20261102_235818_fcfb1bdd/codex-coexist")
            by = {n["id"]: n for n in got["run"]["nodes"]}
            self.assertEqual(by["t1-discovery"]["executor"], "codex")
            self.assertEqual(by["t5-verify"]["role"], "verify")
            self.assertEqual(_mtimes(dag, Path(d) / "omh" / "routing"), before, "a runs read wrote something")

    def test_a_finished_task_of_a_running_fan_out_ends_at_its_own_final_line(self):
        # two helpers: one finished after 120.5s, one still working; the manifest has no `completed` yet
        from datetime import timezone
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "cache" / "delegation" / "live" / "deleg_00aa11bb"
            folder.mkdir(parents=True)
            (folder / "manifest.json").write_text(json.dumps({
                "started": "2026-11-10 06:00:00", "model": "claude-opus-5-5",
                "tasks": [{"index": 0, "goal": "A", "status": "running"}, {"index": 1, "goal": "B", "status": "running"}]}),
                encoding="utf-8")
            head = "=== Hermes subagent live transcript ===\ngoal: {g}\nstarted: 2026-11-10 06:00:0{s}\n"
            (folder / "task-0.log").write_text(head.format(g="A", s=0) + "06:02:00 final    | status=completed duration=120.5s "
                                               "summary: Done.\n06:02:00 final    | end status=completed exit_reason=completed\n",
                                               encoding="utf-8")
            (folder / "task-1.log").write_text(head.format(g="B", s=2) + "06:01:00 tool     | -> terminal(ls)\n", encoding="utf-8")
            now = ob._local_ts("2026-11-10 06:05:00", timezone.utc)
            for f in folder.iterdir():
                os.utime(f, (now - 60, now - 60))  # the logs moved a minute ago: nothing has stalled
            delegs = ob.Delegations(tz=timezone.utc).list(Path(d), now=now)
            run = ob.delegation_to_run(delegs[0], "kami")
            a, b = run["nodes"]
            self.assertEqual((a["state"], b["state"], run["state"]), ("done", "running", "running"))
            self.assertEqual(a["ended"] - a["started"], 120.5)
            self.assertEqual(a["attempts"][0]["ended"], a["ended"])
            self.assertNotIn("ended", b)
            self.assertNotIn("ended", run)

    def test_a_helper_quiet_for_an_hour_is_quiet_not_failed(self):
        # a helper whose log has not moved for an hour: still running as Hermes says, with its last log time; the
        # fan-out is stale (not live) and nothing reads as a failure or carries an English reason
        from datetime import timezone
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "cache" / "delegation" / "live" / "deleg_00aa11dd"
            folder.mkdir(parents=True)
            (folder / "manifest.json").write_text(json.dumps({
                "started": "2026-11-10 06:00:00", "tasks": [{"index": 0, "goal": "A", "status": "running"}]}),
                encoding="utf-8")
            (folder / "task-0.log").write_text("goal: A\nstarted: 2026-11-10 06:00:00\n", encoding="utf-8")
            now = ob._local_ts("2026-11-10 08:00:00", timezone.utc)
            last = now - ob.STALE_AFTER - 600
            for f in folder.iterdir():
                os.utime(f, (last, last))
            delegs = ob.Delegations(tz=timezone.utc).list(Path(d), now=now)
            task = delegs[0]["tasks"][0]
            self.assertEqual((task["status"], task["quiet"]), ("running", round(last, 3)))
            self.assertNotIn("error", task)
            run = ob.delegation_to_run(delegs[0], "kami", now)
            node = run["nodes"][0]
            self.assertEqual((node["state"], node["quiet"], run["state"], run["stale"]), ("running", round(last, 3), "running", True))
            self.assertNotIn("reason", node["attempts"][0])
            self.assertEqual(ob.run_summary(run)["counts"]["failed"], 0)
            # 23 minutes quiet: the node says when it last wrote, and the fan-out is still live
            last = now - 23 * 60
            for f in folder.iterdir():
                os.utime(f, (last, last))
            run = ob.delegation_to_run(ob.Delegations(tz=timezone.utc).list(Path(d), now=now)[0], "kami", now)
            self.assertEqual((run["nodes"][0]["quiet"], run.get("stale")), (round(last, 3), None))
            # the log moved a minute ago: no quiet mark
            for f in folder.iterdir():
                os.utime(f, (now - 60, now - 60))
            run = ob.delegation_to_run(ob.Delegations(tz=timezone.utc).list(Path(d), now=now)[0], "kami", now)
            self.assertNotIn("quiet", run["nodes"][0])
            self.assertNotIn("stale", run)

    def test_each_run_names_where_it_came_from_read_only(self):
        # Hermes keeps a delegation's parent session (async_delegations, else a child's parent through
        # resumable_subagents); the parent's source and title say main chat, thread, automation or another channel
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            prof = Path(d) / "prof"
            live = prof / "cache" / "delegation" / "live"
            prof.mkdir()
            db = prof / "state.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, parent_session_id TEXT)")
            con.execute("CREATE TABLE async_delegations (delegation_id TEXT PRIMARY KEY, parent_session_id TEXT)")
            con.execute("CREATE TABLE resumable_subagents (subagent_id TEXT PRIMARY KEY, record_json TEXT)")
            con.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?)", [
                ("main", "local", "Bot Chat", None), ("th", "local", "omher · Fix the login page", None),
                ("cr", "cron", "Morning brief", None), ("dc", "discord", "#general thread", None),
                ("kid", "subagent", "child", "th"), ("kid2", "subagent", "grandchild", "kid")])
            con.executemany("INSERT INTO async_delegations VALUES (?, ?)", [
                ("deleg_000000a1", "main"), ("deleg_000000a2", "cr"), ("deleg_000000a3", "dc"), ("deleg_000000a5", "kid2")])
            con.execute("INSERT INTO resumable_subagents VALUES ('s1', ?)",
                        (json.dumps({"delegation_id": "deleg_000000a4", "session_id": "kid"}),))
            con.commit()
            con.close()
            ids = ["deleg_000000a1", "deleg_000000a2", "deleg_000000a3", "deleg_000000a4", "deleg_000000a5", "deleg_000000a6"]
            before = db.stat().st_mtime_ns
            parents, facts = ob.read_run_origins(prof, ids, [])
            self.assertEqual(db.stat().st_mtime_ns, before, "the origin read wrote state.db")
            self.assertNotIn("deleg_000000a6", parents)
            got = {i: ob.origin_of(parents[i], facts) for i in ids if i in parents}
            self.assertEqual(got["deleg_000000a1"], {"session": "main", "kind": "main"})
            self.assertEqual(got["deleg_000000a2"], {"session": "cr", "kind": "cron", "title": "Morning brief"})
            self.assertEqual(got["deleg_000000a3"], {"session": "dc", "kind": "other", "source": "discord", "title": "#general thread"})
            # through resumable_subagents (no async row): the child's parent, the thread, named without its prefix
            self.assertEqual(got["deleg_000000a4"], {"session": "th", "kind": "thread", "title": "Fix the login page"})
            # a subagent parent is followed up to the session that is no subagent
            self.assertEqual(got["deleg_000000a5"], {"session": "th", "kind": "thread", "title": "Fix the login page"})
            # no state.db: no origin, no error
            self.assertEqual(ob.read_run_origins(Path(d) / "none", ids, []), ({}, {}))
            # the whole read through runs.list: each fan-out carries its origin
            live.mkdir(parents=True)
            for i in ids[:4]:
                (live / i).mkdir()
                (live / i / "manifest.json").write_text(json.dumps({"started": "2026-11-10 06:00:00", "completed": "2026-11-10 06:01:00",
                    "tasks": [{"index": 0, "goal": i, "status": "completed"}]}), encoding="utf-8")
            runs = {r["id"]: r for r in ob.DagRuns().list("kami", prof)}
            self.assertEqual(runs["delegate:deleg_000000a1"]["origin"]["kind"], "main")
            self.assertEqual(runs["delegate:deleg_000000a4"]["origin"]["title"], "Fix the login page")

    def test_a_compressed_thread_or_main_chat_is_one_origin_across_its_sessions(self):
        # Hermes' compression carries a session's title to the child that continues it and clears it on the parent:
        # a run started before the compression (th-old) and one after it (th-new) came from the same thread, and the
        # thread the person has open may be either id; a branch of it (`_branched_from`) is a conversation of its own
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            prof = Path(d) / "prof"
            prof.mkdir()
            db = prof / "state.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, parent_session_id TEXT,"
                        " end_reason TEXT, model_config TEXT)")
            con.execute("CREATE TABLE async_delegations (delegation_id TEXT PRIMARY KEY, parent_session_id TEXT)")
            con.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)", [
                ("th-old", "omher", None, None, "compression", None),
                ("th-new", "omher", "omher · Fix the login page", "th-old", None, None),
                ("br", "omher", "omher · A branch", "th-old", None, json.dumps({"_branched_from": "th-old"})),
                ("m-old", "tui", None, None, "compression", None),
                ("m-new", "tui", "Bot Chat", "m-old", None, None)])
            con.executemany("INSERT INTO async_delegations VALUES (?, ?)", [
                ("deleg_000000b1", "th-old"), ("deleg_000000b2", "th-new"), ("deleg_000000b3", "m-old"),
                ("deleg_000000b4", "br")])
            con.commit()
            con.close()
            ids = ["deleg_000000b1", "deleg_000000b2", "deleg_000000b3", "deleg_000000b4"]
            before = db.stat().st_mtime_ns
            parents, facts = ob.read_run_origins(prof, ids, [])
            self.assertEqual(db.stat().st_mtime_ns, before, "the origin read wrote state.db")
            got = {i: ob.origin_of(parents[i], facts) for i in ids}
            conv = lambda o: set(o.get("lineage") or [o["session"]])  # noqa: E731
            for i in ("deleg_000000b1", "deleg_000000b2"):
                self.assertEqual((got[i]["kind"], got[i].get("title")), ("thread", "Fix the login page"), got[i])
                self.assertEqual(conv(got[i]), {"th-old", "th-new"}, got[i])
            self.assertEqual(got["deleg_000000b3"]["kind"], "main", got["deleg_000000b3"])
            self.assertEqual(conv(got["deleg_000000b3"]), {"m-old", "m-new"})
            self.assertEqual((got["deleg_000000b4"]["title"], conv(got["deleg_000000b4"])), ("A branch", {"br"}))

    def test_a_quiet_helper_of_a_dag_node_marks_the_graph_node_quiet(self):
        # the real join: a task log that has not moved for 23 minutes (Delegations), paired to its dag node by the
        # `[dag:<run>/<node>]` marker (attach_delegations); the running node carries the quiet time, a done one not
        from datetime import timezone
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "cache" / "delegation" / "live" / "deleg_00aa11ee"
            folder.mkdir(parents=True)
            (folder / "manifest.json").write_text(json.dumps({"started": "2026-11-10 06:00:00", "tasks": [
                {"index": 0, "goal": "[dag:quiet-run/n1] Build it", "status": "running"},
                {"index": 1, "goal": "[dag:quiet-run/n2] Check it", "status": "completed"}]}), encoding="utf-8")
            for i, g in ((0, "Build it"), (1, "Check it")):
                (folder / f"task-{i}.log").write_text(f"goal: {g}\nstarted: 2026-11-10 06:00:00\n", encoding="utf-8")
            now = ob._local_ts("2026-11-10 08:00:00", timezone.utc)
            last = now - 23 * 60
            for f in folder.iterdir():
                os.utime(f, (last, last))
            delegs = ob.Delegations(tz=timezone.utc).list(Path(d), now=now)
            self.assertEqual(delegs[0]["tasks"][0]["quiet"], round(last, 3))
            start = ob._local_ts("2026-11-10 06:00:00", timezone.utc)
            run = {"id": "dag:20261110_060000_aaaa1111/quiet-run", "started": start, "nodes": [
                {"id": "n1", "state": "running", "attempts": [{"n": 1, "started": start}]},
                {"id": "n2", "state": "done", "attempts": [{"n": 1, "started": start}]}]}
            by = {n["id"]: n for n in ob.attach_delegations(run, delegs)["nodes"]}
            self.assertEqual(by["n1"].get("quiet"), round(last, 3), by["n1"])
            self.assertNotIn("quiet", by["n2"])

    def _returned_profile(self, root, tasks, attempts, goals=None):
        """A profile with one dag run (`build` accepted, `check` still open) and one delegation folder per task of
        `check`: (id, started, status, seconds it took)."""
        from datetime import datetime, timezone
        sid, run = "20261110_060000_aaaa1111", "docs-run"
        prof, dag = _runs_profile(root, [sid])
        folder = dag / f"{sid}-0000000000000000"
        folder.mkdir(parents=True, exist_ok=True)
        t0 = attempts[0][0]
        rec = {"schema_version": "omh_dag/v1", "run": run, "name": "Docs", "session_id": sid, "defined_at": t0 - 100,
               "updated_at": attempts[-1][0], "nodes": [
                   {"id": "build", "label": "Build", "depends_on": [], "attempts": [
                       {"n": 1, "handed_out_at": t0 - 90, "settled_at": t0 - 10, "outcome": "accepted"}]},
                   {"id": "check", "label": "Check", "role": "verify", "depends_on": ["build"], "attempts": [
                       {"n": i + 1, "handed_out_at": at, **({"outcome": out, "settled_at": at + 60} if out else {})}
                       for i, (at, out) in enumerate(attempts)]}]}
        path = folder / f"{run}.json"
        path.write_text(json.dumps(rec), encoding="utf-8")
        os.utime(path, (rec["updated_at"], rec["updated_at"]))
        say = lambda at: datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
        for did, started, status, took in tasks:
            live = prof / "cache" / "delegation" / "live" / did
            live.mkdir(parents=True)
            man = {"started": say(started), "tasks": [{"index": 0, "goal": f"[dag:{run}/check] Check it", "status": status}]}
            log = f"goal: Check it\nstarted: {say(started)}\n"
            if status != "running":
                man["completed"] = say(started + took)
                log += f"{say(started + took)[11:]} final | end status={status} exit_reason=error error: Error code: 429\n"
            (live / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
            (live / "task-0.log").write_text(log, encoding="utf-8")
            for f in live.iterdir():
                os.utime(f, (started + took, started + took))
        reader = ob.DagRuns(ob.Delegations(tz=timezone.utc))
        rid = f"dag:{sid}/{run}"

        def at(now):
            run_ = next(r for _, _, r in reader._owned("kami", prof, now=now) if r["id"] == rid)
            return run_, {n["id"]: n for n in run_["nodes"]}["check"], next(
                r for r in reader.list("kami", prof, now=now) if r["id"] == rid)
        return prof, at

    def test_an_open_node_whose_helper_ended_is_not_shown_at_work(self):
        # the report: a check's helper failed on its first request, nothing settled the node, and the graph said
        # "Running 1d 1h" with a clock that went on
        t0 = 1_797_900_000.0
        for status, outcome in (("failed", "failed"), ("completed", "done"), ("interrupted", "cancelled")):
            with self.subTest(status), tempfile.TemporaryDirectory() as d:
                _, at = self._returned_profile(Path(d), [("deleg_00aa22bb", t0 + 1, status, 30)], [(t0, None)])
                run, node, row = at(t0 + 600)
                self.assertEqual((node["state"], node["returned"]), ("running", {"outcome": outcome, "at": t0 + 31}))
                self.assertEqual((row["counts"]["running"], row["counts"]["done"], row["returned"]), (0, 1, {"check": outcome}))
                self.assertNotIn("stale", run)
                # an hour after the helper ended nothing about the plan is live, a day is not waited for
                run, _, row = at(t0 + 31 + ob.STALE_AFTER + 1)
                self.assertEqual((row["state"], row["stale"], row["updated"]), ("running", True, t0 + 31))

    def test_an_open_node_with_a_helper_at_work_stays_running(self):
        t0 = 1_797_900_000.0
        with tempfile.TemporaryDirectory() as d:
            _, at = self._returned_profile(Path(d), [("deleg_00aa22bb", t0 + 1, "running", 30)], [(t0, None)])
            _, node, row = at(t0 + 60)
            self.assertNotIn("returned", node)
            self.assertEqual(row["counts"]["running"], 1)
        # an earlier attempt's helper ended; the open attempt has its own, at work, or none seen yet
        first = ("deleg_00aa22bb", t0 + 1, "failed", 30)
        for tasks in ([first, ("deleg_00aa22cc", t0 + 901, "running", 30)], [first]):
            with tempfile.TemporaryDirectory() as d:
                _, at = self._returned_profile(Path(d), tasks, [(t0, "failed"), (t0 + 900, None)])
                self.assertNotIn("returned", at(t0 + 960)[1], len(tasks))
        # one helper of the attempt failed and the node went out again under the same attempt
        with tempfile.TemporaryDirectory() as d:
            _, at = self._returned_profile(Path(d), [first, ("deleg_00aa22cc", t0 + 300, "running", 30)], [(t0, None)])
            self.assertNotIn("returned", at(t0 + 360)[1])

    def _edit_record(self, prof, change):
        path = next((prof.parent / "omh" / "runtime" / "dag").rglob("docs-run.json"))
        rec, was = json.loads(path.read_text(encoding="utf-8")), path.stat().st_mtime
        change(rec)
        path.write_text(json.dumps(rec), encoding="utf-8")
        os.utime(path, (was, was))

    def test_a_paused_run_stays_paused_when_its_children_stop_and_never_goes_stale(self):
        t0 = 1_797_900_000.0
        with tempfile.TemporaryDirectory() as d:
            prof, at = self._returned_profile(Path(d), [("deleg_00aa22bb", t0 + 1, "interrupted", 30)], [(t0, None)])
            self._edit_record(prof, lambda rec: rec.update(paused_at=t0 + 20))
            for now in (t0 + 60, t0 + 31 + ob.STALE_AFTER + 1, t0 + 3 * ob.QUIET_RUN):
                run, node, row = at(now)
                self.assertEqual((row["state"], row["counts"]["running"]), ("paused", 0), now)
                self.assertEqual(node["returned"]["outcome"], "cancelled")
                self.assertNotIn("stale", run)
                self.assertNotIn("ended", run)

    def test_a_replaced_repair_whose_helper_still_writes_keeps_the_run_running(self):
        # `check` is a member of an older repair group; the newer group's fix passed, so the record alone reads as over
        t0 = 1_797_900_000.0

        def replaced(rec):
            rec["nodes"][0]["attempts"][0]["outcome"] = "failed"
            rec["nodes"].append({"id": "fix2", "label": "Fix", "role": "build", "depends_on": [], "repairs": "build",
                                 "attempts": [{"n": 1, "handed_out_at": t0, "settled_at": t0 + 5, "outcome": "accepted"}]})
            rec["nodes"][1].update(role="build", repairs="build", depends_on=[])
            rec["repairs"] = {"build": [["check"], ["fix2"]]}

        for status, paused_at, state in (("running", None, "running"), ("running", t0 + 20, "paused"),
                                         ("completed", None, "done"), ("completed", t0 + 20, "done")):
            with self.subTest(status, paused_at=paused_at), tempfile.TemporaryDirectory() as d:
                prof, at = self._returned_profile(Path(d), [("deleg_00aa22bb", t0 + 1, status, 30)], [(t0, None)])
                self._edit_record(prof, replaced)
                self._edit_record(prof, lambda rec: rec.update(paused_at=paused_at))
                run, _, row = at(t0 + 60)
                self.assertEqual(row["state"], state)
                self.assertEqual("ended" in run, state == "done")
                self.assertEqual(at(t0 + 31 + ob.STALE_AFTER + 1)[2]["state"], "done")  # nothing writes any more

    def test_a_helper_hermes_goes_on_with_keeps_its_node_running(self):
        import sqlite3
        t0 = 1_797_900_000.0
        now = t0 + 600
        rows = [("running", {}, None, True), ("claimed", {}, None, True), ("resumable", {"auto_promised": True}, None, True),
                ("resumable", {"auto_promised": True}, now - 1, False), ("resumable", {"auto_promised": True, "auto_gave_up": "x"}, None, False),
                ("resumable", {"auto_promised": False}, None, False), ("completed", {}, None, False)]
        for state, extra, expires, goes_on in rows:
            with self.subTest(state=state, extra=extra, expires=expires), tempfile.TemporaryDirectory() as d:
                prof, at = self._returned_profile(Path(d), [("deleg_00aa22bb", t0 + 1, "failed", 30)], [(t0, None)])
                con = sqlite3.connect(prof / "state.db")
                con.execute("CREATE TABLE resumable_subagents (subagent_id TEXT, state TEXT, record_json TEXT, expires_at REAL)")
                con.execute("INSERT INTO resumable_subagents VALUES ('sa', ?, ?, ?)",
                            (state, json.dumps({"goal": "[dag:docs-run/check] Check it", **extra}), expires))
                con.commit()
                con.close()
                self.assertEqual("returned" in at(now)[1], not goes_on)

    def test_a_helper_going_quiet_or_back_changes_the_runs_summary(self):
        # nothing else of the summary moves when a helper goes quiet (no time, no count): the open graph re-reads on
        # this mark
        base = {"id": "delegate:deleg_00aa11ff", "state": "running", "updated": 100.0,
                "nodes": [{"id": "task-0", "state": "running"}, {"id": "task-1", "state": "done", "quiet": 9.0}]}
        quiet = json.loads(json.dumps(base))
        quiet["nodes"][0]["quiet"] = 50.0
        self.assertNotEqual(ob.run_summary(quiet), ob.run_summary(base))
        self.assertEqual(ob.run_summary(quiet)["quiet"], {"task-0": 50.0})
        self.assertNotIn("quiet", ob.run_summary(base))

    def test_a_failure_its_repairs_fixed_counts_as_repaired(self):
        nodes = [{"id": "a", "state": "failed"}, {"id": "b", "state": "done", "repairOf": "a"},
                 {"id": "c", "state": "failed"}, {"id": "d", "state": "running", "repairOf": "c"}]
        self.assertEqual(ob.repaired_ids(nodes), {"a"})
        self.assertEqual(ob.run_summary({"id": "x", "nodes": nodes})["counts"],
                         {"nodes": 4, "done": 1, "running": 1, "failed": 1, "repaired": 1})


class RunsOps(BridgeCase):
    async def test_runs_ops_over_the_socket(self):
        async with Env() as env:
            kami = env.home / "profiles" / "kami"
            (kami / "config.yaml").unlink()
            _runs_profile(env.home / "r", ["20261028_093610_1b12a114"])
            import shutil
            for f in (env.home / "r" / "prof").iterdir():
                shutil.move(str(f), str(kami / f.name))
            s = await self.open(env)
            r = await s.req("runs.list", bot="kami")
            self.assertTrue(r["ok"], r)
            self.assertEqual([x["title"] for x in r["result"]["runs"]], ["Route hint dedup"])
            run_id = r["result"]["runs"][0]["id"]
            r = await s.req("runs.get", bot="kami", run=run_id)
            self.assertEqual(sorted(r["result"]["handoffs"]), ["implement", "verify"])
            self.assertEqual((await s.req("runs.get", bot="kami"))["error"]["code"], "bad_request")
            self.assertEqual((await s.req("runs.get", bot="kami", run="dag:x/y"))["error"]["code"], "not_found")
            self.assertEqual((await s.req("runs.list", bot="nobody"))["error"]["code"], "unknown_bot")


class RunsPr(unittest.TestCase):
    """The PR a node produced: parsed from its attempts' reasons, summary and handoff; its state from the person's own
    `gh` (stubbed here), cached, with a hard timeout, and `unknown` whenever gh cannot say."""

    def test_the_newest_reference_wins_and_a_url_names_its_repo(self):
        self.assertIsNone(ob.find_pr(["no pull request here", None, "issue #12", "#99 alone"]))
        self.assertEqual(ob.find_pr(["opened PR #2746"]), {"number": 2746})
        self.assertEqual(ob.find_pr(["PR #2746 open", "merged https://github.com/rlaope/oh-my-hermes/pull/2750 as 4e68fd8b4"]),
                         {"number": 2750, "repo": "rlaope/oh-my-hermes", "url": "https://github.com/rlaope/oh-my-hermes/pull/2750"})
        # a bare number later in the texts is newer than an earlier URL; it takes the repo of the one repo named
        self.assertEqual(ob.find_pr(["see https://github.com/rlaope/deepseek-bot/pull/87", "PR #88 open, gh pr checks green"]),
                         {"number": 88, "repo": "rlaope/deepseek-bot", "url": "https://github.com/rlaope/deepseek-bot/pull/88"})
        # two repos and a bare number that neither names: no repo is guessed
        self.assertEqual(ob.find_pr(["https://github.com/a/b/pull/1 https://github.com/c/d/pull/2", "pull request #3"]), {"number": 3})
        self.assertEqual(ob.find_pr(["PRs: #5"]), {"number": 5})
        self.assertIsNone(ob.find_pr(["https://github.com/a/b/issues/4", "PR#"]))

    def test_attach_prs_reads_reasons_summary_and_the_whole_handoff(self):
        run = {"nodes": [
            {"id": "a", "attempts": [{"reason": "PR #2712 + 6cb284636"}, {"reason": "opened https://github.com/o/r/pull/2713"}]},
            {"id": "b", "attempts": [], "summary": "Opened PR #2714"},
            {"id": "c", "attempts": [{"reason": "tests pass"}]},
        ]}
        ob.attach_prs(run, {"c": "x" * 9000 + "\nPR: https://github.com/o/r/pull/2715\n"})
        prs = {n["id"]: n.get("pr") for n in run["nodes"]}
        self.assertEqual(prs["a"], {"number": 2713, "repo": "o/r", "url": "https://github.com/o/r/pull/2713"})
        self.assertEqual(prs["b"], {"number": 2714, "repo": "o/r", "url": "https://github.com/o/r/pull/2714"})  # the run's one repo
        self.assertEqual(prs["c"]["number"], 2715)

    def test_runs_get_carries_the_pr_and_reads_nothing_new(self):
        with tempfile.TemporaryDirectory() as d:
            prof, dag = _runs_profile(Path(d), ["20261028_093610_1b12a114"])
            (dag / SMALL / "route-hint-dedup" / "verify.md").write_text(
                "## Verify\n- gates green\n- opened https://github.com/rlaope/oh-my-hermes/pull/2341\n", encoding="utf-8")
            before = _mtimes(dag, prof)
            got = ob.DagRuns().get("kami", prof, "dag:20261028_093610_1b12a114/route-hint-dedup")
            nodes = {n["id"]: n for n in got["run"]["nodes"]}
            self.assertEqual(nodes["verify"]["pr"], {"number": 2341, "repo": "rlaope/oh-my-hermes",
                                                     "url": "https://github.com/rlaope/oh-my-hermes/pull/2341"})
            self.assertNotIn("pr", nodes["implement"])
            # the list carries no node, so no PR either: it never waits on one
            self.assertNotIn("nodes", ob.DagRuns().list("kami", prof)[0])
            self.assertEqual(_mtimes(dag, prof), before)

    def test_state_comes_from_github_not_from_words(self):
        for view, want in (({"state": "OPEN", "isDraft": False}, "open"), ({"state": "OPEN", "isDraft": True}, "draft"),
                           ({"state": "MERGED", "mergedAt": "2026-11-10T01:00:00Z"}, "merged"),
                           ({"state": "CLOSED", "mergedAt": None}, "closed"), ({"state": "CLOSED", "mergedAt": "x"}, "merged"),
                           ({}, "unknown"), ({"state": "WAT"}, "unknown")):
            self.assertEqual(ob.pr_state_of(view), want, view)

    def test_states_are_cached_for_five_minutes_and_a_miss_for_one(self):
        calls, now = [], [1000.0]
        answers = {101: {"state": "MERGED", "mergedAt": "t", "url": "https://github.com/o/r/pull/101"}, 102: None}

        def view(repo, n):
            calls.append((repo, n))
            return answers[n]

        prs = ob.PrStates(view=view, clock=lambda: now[0])
        run = {"nodes": [{"id": "a", "pr": {"number": 101, "repo": "o/r"}}, {"id": "b", "pr": {"number": 102, "repo": "o/r"}},
                         {"id": "c", "pr": {"number": 7}}, {"id": "d"}]}
        got = prs.states(run)
        self.assertEqual(got, {"a": {"number": 101, "repo": "o/r", "state": "merged", "checks": "none",
                                     "url": "https://github.com/o/r/pull/101"},
                               "b": {"number": 102, "repo": "o/r", "state": "unknown", "checks": "none"},
                               "c": {"number": 7, "state": "unknown", "checks": "none"}})  # no repo: not asked
        self.assertEqual(sorted(calls), [("o/r", 101), ("o/r", 102)])
        now[0] += ob.PR_TTL_MISS + 1
        prs.states(run)
        self.assertEqual(sorted(calls), [("o/r", 101), ("o/r", 102), ("o/r", 102)])  # only the miss is asked again
        now[0] += ob.PR_TTL
        prs.states(run)
        self.assertEqual(len(calls), 5)
        self.assertEqual((ob.PR_TTL, ob.PR_TIMEOUT), (300.0, 3.0))

    def test_gh_pr_view_runs_one_fixed_argv_with_a_timeout_and_fails_soft(self):
        seen = {}

        def run(argv, **kw):
            seen.update(argv=argv, timeout=kw["timeout"], env=kw["env"])
            return mock.Mock(returncode=0, stdout='{"state":"OPEN","isDraft":true,"mergedAt":null,"url":"u"}')

        with mock.patch.object(ob.subprocess, "run", run):
            self.assertEqual(ob.gh_pr_view("rlaope/oh-my-hermes", 2360, gh="/bin/gh")["isDraft"], True)
        self.assertEqual(seen["argv"], ["/bin/gh", "pr", "view", "2360", "-R", "rlaope/oh-my-hermes", "--json",
                                        "state,isDraft,mergedAt,url,statusCheckRollup,headRefOid"])
        self.assertEqual(seen["timeout"], ob.PR_TIMEOUT)
        self.assertEqual(seen["env"]["GH_PROMPT_DISABLED"], "1")

        def slow(argv, **kw):
            raise ob.subprocess.TimeoutExpired(argv, kw["timeout"])

        for fake in (slow, lambda a, **k: mock.Mock(returncode=1, stdout=""), lambda a, **k: mock.Mock(returncode=0, stdout="nope")):
            with mock.patch.object(ob.subprocess, "run", fake):
                self.assertIsNone(ob.gh_pr_view("o/r", 1, gh="/bin/gh"))
        with mock.patch.object(ob, "_gh_path", return_value=None):
            self.assertIsNone(ob.gh_pr_view("o/r", 1))  # no gh: no state, nothing run
        for repo, n in (("o/r; rm -rf /", 1), ("-R/x", 1), ("o/r", 0), ("o/r", True), ("o/r", "1"), ("o/..", 1),
                        ("o/.", 1), ("o/r", 10**7), ("o/r/x", 1)):
            with self.assertRaises(ValueError):
                ob.gh_pr_view(repo, n, gh="/bin/gh")


class RunsPrOps(BridgeCase):
    async def test_runs_prs_over_the_socket(self):
        async with Env() as env:
            kami = env.home / "profiles" / "kami"
            (kami / "config.yaml").unlink()
            _runs_profile(env.home / "r", ["20261028_093610_1b12a114"])
            import shutil
            for f in (env.home / "r" / "prof").iterdir():
                shutil.move(str(f), str(kami / f.name))
            dag = env.home / "r" / "omh" / "runtime" / "dag"
            (dag / SMALL / "route-hint-dedup" / "verify.md").write_text("opened PR https://github.com/o/r/pull/9\n", encoding="utf-8")
            env.bridge.prs = ob.PrStates(view=lambda repo, n: {"state": "OPEN", "isDraft": True})
            s = await self.open(env)
            run_id = "dag:20261028_093610_1b12a114/route-hint-dedup"
            r = await s.req("runs.get", bot="kami", run=run_id)
            self.assertEqual({n["id"]: n.get("pr", {}).get("number") for n in r["result"]["run"]["nodes"]}, {"implement": None, "verify": 9})
            r = await s.req("runs.prs", bot="kami", run=run_id)
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"], {"prs": {"verify": {"number": 9, "repo": "o/r", "url": "https://github.com/o/r/pull/9",
                                                              "state": "draft", "checks": "none"}}})
            self.assertEqual((await s.req("runs.prs", bot="kami"))["error"]["code"], "bad_request")
            self.assertEqual((await s.req("runs.prs", bot="kami", run="dag:x/y"))["error"]["code"], "not_found")
            self.assertEqual((await s.req("runs.prs", bot="kami", run="claude:abc"))["result"], {"prs": {}})


CLI_FIX = HERE / "fixtures" / "cli"
CLAUDE_SID = "ec38bc0b-8eb7-936b-b856-daaee28015c4"
CODEX_ROOT = "c5e14c89-54b2-c703-769f-a6207ed501ea"
FIXED_NOW = 1793700000.0  # 2026-11-03, after both fixture sessions; `since=0` keeps them in range


def _cli_home(root: Path) -> dict[str, Path]:
    """A copy of the redacted CLI fixtures as Claude Code and Codex homes; OmO (fixture at cli/omo), pi, omp, grok absent."""
    import shutil
    shutil.copytree(CLI_FIX, root / "cli")
    return {"claude": root / "cli" / "claude-home", "codex": root / "cli" / "codex",
            "omo": root / "none-omo", "pi": root / "none-pi", "omp": root / "none-omp", "grok": root / "none-grok"}


def _claude_layout(root: Path) -> Path:
    """Fixtures keep the project folder at `claude/<slug>`; Claude Code has it at `<home>/projects/<slug>`."""
    import shutil
    home = root / "cli" / "claude-home"
    (home / "projects").mkdir(parents=True)
    shutil.move(str(root / "cli" / "claude" / "-w-web-app"), str(home / "projects" / "-w-web-app"))
    return home / "projects" / "-w-web-app"


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows), encoding="utf-8")


def _age(path: Path, seconds: float, now: float = FIXED_NOW) -> None:
    os.utime(path, (now - seconds, now - seconds))


class CliRunsClaude(unittest.TestCase):
    """Claude Code Agent/Task subagents from a real (redacted) transcript: one run per session, one node per call."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.homes = _cli_home(self.root)
        self.proj = _claude_layout(self.root)
        self.main = self.proj / f"{CLAUDE_SID}.jsonl"
        self.subs = self.proj / CLAUDE_SID / "subagents"

    def cli(self, now: float = FIXED_NOW) -> ob.CliRuns:
        return ob.CliRuns(self.homes, clock=lambda: now)

    def test_the_real_session_is_one_layer_with_each_calls_state_model_and_final_text(self):
        before = _mtimes(self.root / "cli")
        cli = self.cli()
        listed = cli.list("claude", "/w/web-app", 0.0)
        self.assertEqual([r["id"] for r in listed["runs"]], [f"claude:{CLAUDE_SID}"])
        summary = listed["runs"][0]
        self.assertEqual((summary["kind"], summary["agent"], summary["title"], summary["cwd"]),
                         ("claude-task", "claude", "Ship the API fix", "/w/web-app"))
        self.assertEqual(summary["counts"], {"nodes": 3, "done": 2, "running": 0, "failed": 1})
        run = cli.get(summary["id"])["run"]
        self.assertEqual({n["layer"] for n in run["nodes"]}, {0})
        by = {n["label"]: n for n in run["nodes"]}
        # the first call came back as an error: failed, with the tool result as the reason
        bad = by["Review the API change"]
        self.assertEqual((bad["state"], bad["attempts"][0]["reason"]), ("failed", "Agent type not available in this folder."))
        # the two background agents finished through their task notifications, with their final text
        for label, text in (("Check the build on Windows", "The Windows build compiles; one warning about an unused import."),
                            ("Write the release note", "Release note drafted under Unreleased with the PR link.")):
            n = by[label]
            self.assertEqual((n["state"], n["summary"]), ("done", text))
            self.assertLessEqual(len(n["summary"]), ob.SUMMARY_MAX)
            self.assertLess(n["started"], n["ended"])
        # the subagent's own transcript names its model; the call only said "opus"
        self.assertEqual({n["model"] for n in run["nodes"]}, {"claude-opus-5-5"})
        self.assertTrue(all(n["executor"] == "claude" and n["lane"] == "executor" for n in run["nodes"]))
        self.assertEqual(run["state"], "failed")
        self.assertEqual(_mtimes(self.root / "cli"), before, "reading a transcript changed a file")

    def test_two_task_calls_with_results_are_a_done_run_of_two(self):
        rows = _jsonl(self.main)
        call = next(r for r in rows if r["type"] == "assistant")
        bad_id = call["message"]["content"][0]["id"]
        rows = [r for r in rows if r is not call and not any(
            isinstance(c, dict) and c.get("tool_use_id") == bad_id for c in (r.get("message") or {}).get("content") or [])]
        _write_jsonl(self.main, rows)
        run = self.cli().get(f"claude:{CLAUDE_SID}")["run"]
        self.assertEqual([(n["state"], n["layer"]) for n in run["nodes"]], [("done", 0), ("done", 0)])
        self.assertTrue(all(n["summary"] for n in run["nodes"]))
        self.assertEqual(run["state"], "done")
        self.assertEqual(run["ended"], max(n["ended"] for n in run["nodes"]))

    def _drop_notes(self):
        rows = [r for r in _jsonl(self.main) if "task-notification" not in json.dumps(r)]
        _write_jsonl(self.main, rows)
        import shutil
        shutil.rmtree(self.subs)

    def test_a_task_with_no_result_in_a_file_quiet_for_over_10_minutes_failed_no_result(self):
        self._drop_notes()
        _age(self.main, 11 * 60)
        run = self.cli().get(f"claude:{CLAUDE_SID}")["run"]
        quiet = [n for n in run["nodes"] if n["label"] != "Review the API change"]
        self.assertEqual([(n["state"], n["attempts"][0]["reason"]) for n in quiet], [("failed", "no result")] * 2)
        self.assertEqual(quiet[0]["summary"], "no result")

    def test_the_same_task_in_a_file_that_moved_recently_is_still_running(self):
        self._drop_notes()
        _age(self.main, 60)
        run = self.cli().get(f"claude:{CLAUDE_SID}")["run"]
        self.assertEqual(sorted(n["state"] for n in run["nodes"]), ["failed", "running", "running"])
        self.assertEqual(run["state"], "running")
        self.assertNotIn("ended", run)

    def test_a_subagent_still_writing_keeps_a_quiet_session_running(self):
        """The main transcript is quiet while a background agent works: the subagent's own file counts."""
        rows = [r for r in _jsonl(self.main) if "task-notification" not in json.dumps(r)]
        _write_jsonl(self.main, rows)
        for meta in self.subs.glob("*.meta.json"):
            m = json.loads(meta.read_text(encoding="utf-8"))
            m.pop("finished")
            meta.write_text(json.dumps(m), encoding="utf-8")
        _age(self.main, 30 * 60)
        for log in self.subs.glob("*.jsonl"):
            _age(log, 30)
        run = self.cli().get(f"claude:{CLAUDE_SID}")["run"]
        self.assertEqual(sorted(n["state"] for n in run["nodes"]), ["failed", "running", "running"])

    def test_bodies_never_leave_the_reader(self):
        """Prompts and step text stay in the transcript: only labels, the title and final text are sent."""
        rows = _jsonl(self.main)
        for r in rows:
            for c in (r.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    c["input"]["prompt"] = "SECRET-PROMPT " * 50
        _write_jsonl(self.main, rows)
        cli = self.cli()
        out = json.dumps([cli.list(None, None, 0.0), cli.get(f"claude:{CLAUDE_SID}")])
        self.assertNotIn("SECRET-PROMPT", out)
        self.assertNotIn("(step removed)", out)

    def test_appended_lines_are_read_incrementally_and_a_half_written_line_waits(self):
        cli = self.cli()
        self.assertEqual(cli.list("claude", None, 0.0)["runs"][0]["counts"]["nodes"], 3)
        call = {"type": "assistant", "isSidechain": False, "timestamp": "2026-10-27T03:10:00.000Z", "sessionId": CLAUDE_SID,
                "message": {"model": "claude-opus-5-5", "content": [{"type": "tool_use", "id": "toolu_new", "name": "Task",
                                                                     "input": {"description": "Trace the slow query"}}]}}
        line = json.dumps(call) + "\n"
        with open(self.main, "a", encoding="utf-8") as fh:
            fh.write(line[:40])  # mid-write
        self.assertEqual(cli.list("claude", None, 0.0)["runs"][0]["counts"]["nodes"], 3)
        run = cli.get(f"claude:{CLAUDE_SID}")["run"]  # by id too: the half-written line waits
        self.assertEqual(len(run["nodes"]), 3)
        with open(self.main, "a", encoding="utf-8") as fh:
            fh.write(line[40:])
        self.assertEqual(cli.list("claude", None, 0.0)["runs"][0]["counts"]["nodes"], 4)
        self.assertIn("Trace the slow query", [n["label"] for n in cli.get(f"claude:{CLAUDE_SID}")["run"]["nodes"]])
        self.assertEqual(len(run["nodes"]), 3)  # the earlier object is not mutated by the later read

    def test_cwd_and_since_filter_and_request_snapshots_are_not_calls(self):
        cli = self.cli()
        self.assertEqual(cli.list("claude", "/w/other", 0.0)["runs"], [])
        self.assertEqual(cli.list("claude", "/w/web-app", FIXED_NOW)["runs"], [])
        # an api-request snapshot repeats tool names; it must never count as a call
        with open(self.main, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "api-request-shape", "tools": [{"name": "Agent"}],
                                 "message": {"content": [{"type": "tool_use", "id": "x", "name": "Agent"}]}}) + "\n")
        self.assertEqual(cli.list("claude", None, 0.0)["runs"][0]["counts"]["nodes"], 3)

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_a_symlinked_project_folder_is_refused(self):
        import shutil
        outside = self.root / "elsewhere"
        shutil.move(str(self.proj), str(outside))
        self.proj.symlink_to(outside, target_is_directory=True)  # projects/-w-web-app -> a folder outside projects
        cli = self.cli()
        self.assertEqual(cli.list("claude", "/w/web-app", 0.0)["runs"], [])
        self.assertEqual(cli.list("claude", None, 0.0)["runs"], [])


class CliRunsCodex(unittest.TestCase):
    """Codex spawned sub-agents from a real (redacted) parent rollout and its two child rollouts."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.homes = _cli_home(self.root)
        self.day = self.root / "cli" / "codex" / "sessions" / "2026" / "11" / "02"

    def test_codex_titles_keep_unicode_separators_inside_json_strings(self):
        index = self.homes["codex"] / "session_index.jsonl"
        index.write_bytes(
            '{"id":"a","thread_name":"one\u0085two\u2028three\u2029four"}\r'
            'bad\n{"id":"b","thread_name":"next"}\r\n'.encode("utf-8")
        )
        self.assertEqual(ob.CliRuns(self.homes)._codex_titles(), {"a": "one two three four", "b": "next"})

    def test_children_are_nodes_with_their_own_model_effort_and_last_message(self):
        before = _mtimes(self.root / "cli")
        cli = ob.CliRuns(self.homes, clock=lambda: FIXED_NOW)
        listed = cli.list("codex", "/w/api-server", 0.0)
        self.assertEqual([r["id"] for r in listed["runs"]], [f"codex:{CODEX_ROOT}"])
        self.assertEqual(listed["runs"][0]["title"], "Harden the API server")
        self.assertEqual(listed["runs"][0]["counts"], {"nodes": 2, "done": 2, "running": 0, "failed": 0})
        run = cli.get(f"codex:{CODEX_ROOT}")["run"]
        self.assertEqual((run["kind"], run["agent"], run["state"]), ("codex-sub", "codex", "done"))
        self.assertEqual([n["label"] for n in run["nodes"]], ["Review api", "Check build"])
        for n, text in zip(run["nodes"], ("API review done: one missing null check, fixed.",
                                          "Build checked on both targets; no errors.")):
            # the child's own turn (after its copied parent history), never the parent's model
            self.assertEqual((n["model"], n["effort"], n["executor"]), ("gpt-6-astra", "low", "codex"))
            self.assertEqual((n["state"], n["summary"], n["layer"], n["deps"]), ("done", text, 0, []))
            self.assertLess(n["started"], n["ended"])
        self.assertEqual(_mtimes(self.root / "cli"), before)

    def test_an_aborted_child_is_cancelled_and_a_silent_one_fails_no_result(self):
        kid = next(p for p in self.day.glob("*.jsonl") if "dd005c2c" in p.name)
        rows = _jsonl(kid)
        rows = rows[:-1] + [{"timestamp": "2026-11-02T16:38:56.000Z", "ordinal": 9999, "type": "event_msg",
                             "payload": {"type": "turn_aborted", "reason": "interrupted"}}]
        _write_jsonl(kid, rows)
        other = next(p for p in self.day.glob("*.jsonl") if "72893de0" in p.name)
        _write_jsonl(other, _jsonl(other)[:-1])  # no task_complete yet
        _age(other, 20 * 60)
        run = ob.CliRuns(self.homes, clock=lambda: FIXED_NOW).get(f"codex:{CODEX_ROOT}")["run"]
        by = {n["label"]: n for n in run["nodes"]}
        self.assertEqual((by["Review api"]["state"], by["Review api"]["attempts"][0]["reason"]), ("cancelled", "interrupted"))
        self.assertEqual((by["Check build"]["state"], by["Check build"]["attempts"][0]["reason"]), ("failed", "no result"))
        self.assertEqual(run["state"], "failed")

    def test_the_parent_history_copy_is_not_the_childs_turn(self):
        """A child file opens with its parent's turns; before `subagent_history_start_ordinal` nothing counts."""
        kid = next(p for p in self.day.glob("*.jsonl") if "dd005c2c" in p.name)
        rows = _jsonl(kid)
        rows[0]["payload"]["subagent_history_start_ordinal"] = 10_000
        _write_jsonl(kid, rows)
        _age(kid, 60)
        node = next(n for n in ob.CliRuns(self.homes, clock=lambda: FIXED_NOW).get(f"codex:{CODEX_ROOT}")["run"]["nodes"]
                    if n["label"] == "Review api")
        self.assertEqual(node["state"], "running")
        self.assertNotIn("model", node)

    def test_a_session_without_sub_agents_is_not_a_run(self):
        for p in self.day.glob("*.jsonl"):
            if CODEX_ROOT not in p.name:
                p.unlink()
        self.assertEqual(ob.CliRuns(self.homes, clock=lambda: FIXED_NOW).list("codex", None, 0.0)["runs"], [])


class CliRunsOmo(unittest.TestCase):
    """OmO's subagents from its own task records (real, redacted: OmO 5.1.56, two background subagents)."""

    def test_the_real_records_are_one_session_run_with_each_subagents_answer_and_model(self):
        with tempfile.TemporaryDirectory() as d:
            homes = _cli_home(Path(d))
            homes["omo"] = Path(d) / "cli" / "omo"
            before = _mtimes(Path(d) / "cli")
            cli = ob.CliRuns(homes, clock=lambda: FIXED_NOW)
            self.assertEqual(cli.agents()["omo"], "found")
            listed = cli.list("omo", "/w/omo-proj", 0.0)["runs"]
            self.assertEqual([r["id"] for r in listed], ["omo:01a1ca26-77fa-7eeb-a2ba-d23056b97a50"])
            self.assertEqual((listed[0]["owner"], listed[0]["counts"]),
                             ({"type": "session", "id": "01a1ca26-77fa-7eeb-a2ba-d23056b97a50"},
                              {"nodes": 2, "done": 2, "running": 0, "failed": 0}))
            run = cli.get(listed[0]["id"])["run"]
            self.assertEqual([(n["label"], n["state"], n["summary"], n["model"], n["lane"]) for n in run["nodes"]],
                             [("Report the first line of a.txt", "done", "alpha line", "claude-haiku-5-5", "explore"),
                              (run["nodes"][1]["label"], "done", "2", "claude-haiku-5-5", run["nodes"][1]["lane"])])
            self.assertTrue(all(n["started"] < n["ended"] for n in run["nodes"]))
            self.assertEqual(cli.list("omo", "/w/elsewhere", 0.0)["runs"], [])
            self.assertEqual(_mtimes(Path(d) / "cli"), before, "reading OmO's records changed a file")

    def test_the_runs_time_is_its_first_subagents_start_to_its_last_ones_end(self):
        # the chat card's rule (#2800): the fan-out runs from the first subagent's start to the last one's end. On the
        # real records that is 10:28:41.062 -> 10:28:56.701, the span of the two rows the chat shows (9.9 s and
        # 15.5 s by OmO's own duration_ms, starting 0.14 s apart)
        with tempfile.TemporaryDirectory() as d:
            homes = _cli_home(Path(d))
            homes["omo"] = Path(d) / "cli" / "omo"
            run = ob.CliRuns(homes, clock=lambda: FIXED_NOW).get("omo:01a1ca26-77fa-7eeb-a2ba-d23056b97a50")["run"]
            self.assertEqual(run["started"], min(n["started"] for n in run["nodes"]))
            self.assertEqual(run["ended"], max(n["ended"] for n in run["nodes"]))
            self.assertAlmostEqual(run["ended"] - run["started"], 15.639, places=2)
            self.assertEqual([round(n["ended"] - n["started"], 1) for n in run["nodes"]], [9.9, 15.5])

    def test_a_running_record_quiet_for_over_10_minutes_failed_no_result(self):
        with tempfile.TemporaryDirectory() as d:
            homes = _cli_home(Path(d))
            homes["omo"] = Path(d) / "cli" / "omo"
            p = next((homes["omo"] / "agent" / "projects").glob("*/senpi-task/tasks/st_01a1ca28.json"))
            r = json.loads(p.read_text())
            r.update(status="running", terminal_at=None, final_response=None, updated_at="2026-01-01T00:00:00Z")
            p.write_text(json.dumps(r))
            run = ob.CliRuns(homes, clock=lambda: FIXED_NOW).get("omo:01a1ca26-77fa-7eeb-a2ba-d23056b97a50")["run"]
            n = next(x for x in run["nodes"] if x["id"] == "st_01a1ca28")
            self.assertEqual((n["state"], n["attempts"][0]["reason"]), ("failed", "no result"))


class CliRunsOmoFolder(unittest.TestCase):
    """O15: OmO keeps a folder's subagent records in that folder (`<folder>/.omo/senpi-task/tasks/`) when they are
    already there, and OmO 5.0 always does. Real records (redacted: OmO 5.0.0-beta.65, two subagents that failed on
    their first model and the two retries that answered), stored as `dot-omo/` because the repo ignores `.omo/`."""

    SID = "01a1ce7e-2a44-78c8-9e51-05926dd01556"

    def setUp(self):
        import shutil
        self._d = tempfile.TemporaryDirectory()
        root = Path(self._d.name)
        self.homes = _cli_home(root)
        self.homes["omo"] = root / "omo-home"
        (self.homes["omo"] / "agent" / "projects").mkdir(parents=True)
        self.folder = root / "omo-folder"
        shutil.copytree(CLI_FIX / "omo-folder" / "dot-omo", self.folder / ".omo")
        for p in (self.folder / ".omo" / "senpi-task" / "tasks").glob("*.json"):
            r = json.loads(p.read_text(encoding="utf-8"))
            r["spawn_spec"] = {"cwd": str(self.folder)}
            p.write_text(json.dumps(r), encoding="utf-8")

    def tearDown(self):
        self._d.cleanup()

    def test_the_sessions_folder_records_are_its_run_with_each_answer(self):
        before = _mtimes(self.folder)
        cli = ob.CliRuns(self.homes, clock=lambda: FIXED_NOW)
        listed = cli.list("omo", str(self.folder), 0.0)["runs"]
        self.assertEqual([r["id"] for r in listed], [f"omo:{self.SID}"])
        self.assertEqual(listed[0]["counts"], {"nodes": 4, "done": 2, "running": 0, "failed": 2})
        run = cli.get(f"omo:{self.SID}")["run"]
        self.assertEqual([(n["label"], n["state"]) for n in run["nodes"]],
                         [("Report the first line of a.txt", "failed"), ("Report how many lines b.txt has", "failed"),
                          ("Report the first line of a.txt", "done"), ("Report how many lines b.txt has", "done")])
        self.assertIn("alpha line", run["nodes"][2]["summary"])
        self.assertIn("3 lines", run["nodes"][3]["summary"])
        self.assertEqual(_mtimes(self.folder), before, "reading OmO's records changed a file")

    def test_another_folders_records_and_links_are_not_read(self):
        cli = ob.CliRuns(self.homes, clock=lambda: FIXED_NOW)
        # asked for another folder (or for none), the records inside this one are not read
        self.assertEqual(cli.list("omo", str(Path(self._d.name) / "elsewhere"), 0.0)["runs"], [])
        self.assertEqual(cli.list("omo", None, 0.0)["runs"], [])
        if not CAN_SYMLINK:
            self.skipTest(NO_SYMLINK)
        # a linked .omo, or a linked senpi-task inside it, is skipped
        for link in (".omo", "senpi-task"):
            other = Path(self._d.name) / f"linked-{link.strip('.')}"
            other.mkdir()
            if link == ".omo":
                (other / ".omo").symlink_to(self.folder / ".omo", target_is_directory=True)
            else:
                (other / ".omo").mkdir()
                (other / ".omo" / "senpi-task").symlink_to(self.folder / ".omo" / "senpi-task", target_is_directory=True)
            self.assertEqual(ob.CliRuns(self.homes, clock=lambda: FIXED_NOW).list("omo", str(other), 0.0)["runs"], [], link)


class ClaudeAnswer(unittest.TestCase):
    def test_a_subagents_answer_is_its_own_words_not_claude_codes_frame(self):
        # Claude Code 2.1.322: the tool result wraps the subagent's words; toolUseResult.content has them alone
        frame = ("[Subagent hand-back] The subagent finished. The report follows:\n```\nalpha line\n```\n"
                 "agentId: a1 (use SendMessage to continue)")
        self.assertEqual(ob._claude_answer({"content": [{"type": "text", "text": "alpha line"}]}, {"content": frame}), "alpha line")
        self.assertEqual(ob._claude_answer({}, {"content": frame}), "alpha line")
        used = "<tools-used-before-summary>Read a.txt</tools-used-before-summary>\n3 lines"
        self.assertEqual(ob._claude_answer({"content": [{"type": "text", "text": used}]}, {}), "3 lines")


class CliRunsAgents(unittest.TestCase):
    def test_pi_omp_and_grok_have_no_runs_and_say_why(self):
        with tempfile.TemporaryDirectory() as d:
            homes = _cli_home(Path(d))
            (Path(d) / "none-grok").mkdir()
            cli = ob.CliRuns(homes, clock=lambda: FIXED_NOW)
            for agent in ("pi", "omp", "grok"):
                self.assertEqual(cli.list(agent, None, 0.0)["runs"], [])
            self.assertEqual({k: v for k, v in cli.agents().items() if k in ("pi", "omp", "grok")},
                             {"pi": "not_installed", "omp": "not_installed", "grok": "no_adapter"})

    def test_missing_homes_mean_no_runs(self):
        with tempfile.TemporaryDirectory() as d:
            homes = {k: Path(d) / k for k in ob.CLI_AGENTS}
            out = ob.CliRuns(homes).list(None, None, None)
            self.assertEqual(out["runs"], [])
            self.assertEqual(set(out["agents"].values()), {"not_installed"})

    def test_claude_slug_matches_claude_codes_folder_names(self):
        self.assertEqual(ob.claude_slug("/Users/a.b@c.example/Desktop/x_y"), "-Users-a-b-c-example-Desktop-x-y")

    def test_cli_homes_follow_the_tools_own_env_vars(self):
        homes = ob.cli_homes({"CLAUDE_CONFIG_DIR": "/c", "CODEX_HOME": "/x"})
        self.assertEqual((homes["claude"], homes["codex"]), (Path("/c"), Path("/x")))


class CliRunsOps(BridgeCase):
    async def test_runs_cli_over_the_socket_and_runs_get_for_a_cli_run(self):
        async with Env() as env:
            homes = _cli_home(env.home / "r")
            _claude_layout(env.home / "r")
            env.bridge.cli = ob.CliRuns(homes, clock=lambda: FIXED_NOW)
            s = await self.open(env)
            r = await s.req("runs.cli", since=0)
            self.assertTrue(r["ok"], r)
            self.assertEqual(sorted(x["id"] for x in r["result"]["runs"]),
                             sorted([f"claude:{CLAUDE_SID}", f"codex:{CODEX_ROOT}"]))
            self.assertTrue(all("nodes" not in x for x in r["result"]["runs"]))
            r = await s.req("runs.cli", agent="codex", cwd="/w/api-server", since=0)
            self.assertEqual([x["agent"] for x in r["result"]["runs"]], ["codex"])
            r = await s.req("runs.get", bot="kami", run=f"claude:{CLAUDE_SID}")
            self.assertEqual((len(r["result"]["run"]["nodes"]), r["result"]["handoffs"]), (3, {}))
            for bad in ({"agent": "cursor"}, {"cwd": ""}, {"since": "yesterday"}, {"since": True}):
                self.assertEqual((await s.req("runs.cli", **bad))["error"]["code"], "bad_request", bad)
            self.assertEqual((await s.req("runs.get", bot="kami", run="codex:nope"))["error"]["code"], "not_found")
            # a SESSIONS chat asks for its own run with no bot: a CLI run is found by its id alone
            r = await s.req("runs.get", run=f"claude:{CLAUDE_SID}")
            self.assertEqual(len(r["result"]["run"]["nodes"]), 3)


class CliRunById(unittest.TestCase):
    """`runs.get` for a focused conversation: its transcript by its own id, however old and however many newer ones."""

    def test_a_resumed_conversation_outside_the_list_still_has_its_subagents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            homes = _cli_home(root)
            _claude_layout(root)
            later = FIXED_NOW + 60 * 86400  # resumed two months on: outside the list's week
            cli = ob.CliRuns(homes, clock=lambda: later)
            self.assertEqual(cli.list("claude", "/w/web-app")["runs"], [])
            # the newest-files cap leaves it out of any list, too
            with mock.patch.object(ob, "CLI_FILES", 0):
                run = cli.get(f"claude:{CLAUDE_SID}")["run"]
                self.assertEqual((run["id"], len(run["nodes"])), (f"claude:{CLAUDE_SID}", 3))
                with self.assertRaises(ob.BridgeError):
                    cli.get("claude:00000000-0000-4000-8000-000000000000")
                with self.assertRaises(ob.BridgeError):
                    cli.get("claude:../-w-web-app/x")

    def test_follow_up_reads_on_one_reader_see_the_transcript_grow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            homes = _cli_home(root)
            path = _claude_layout(root) / f"{CLAUDE_SID}.jsonl"
            cli = ob.CliRuns(homes, clock=lambda: FIXED_NOW)
            run_id = f"claude:{CLAUDE_SID}"
            self.assertEqual(len(cli.get(run_id)["run"]["nodes"]), 3)
            base = {"isSidechain": False, "cwd": "/w/web-app", "sessionId": CLAUDE_SID, "timestamp": "2026-11-03T00:00:00Z"}
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({**base, "type": "assistant", "message": {"model": "claude-opus-5-5", "content": [{
                    "type": "tool_use", "id": "toolu_grown_subagent", "name": "Agent",
                    "input": {"description": "Subagent started after the first read", "subagent_type": "general-purpose"}}]}}) + "\n")
            os.utime(path, (FIXED_NOW, FIXED_NOW))
            node = next(n for n in cli.get(run_id)["run"]["nodes"] if n["id"].endswith("toolu_grown_subagent"))
            self.assertEqual(node["state"], "running")
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({**base, "type": "user", "message": {"role": "user", "content": [{
                    "tool_use_id": "toolu_grown_subagent", "type": "tool_result",
                    "content": [{"type": "text", "text": "Grown subagent finished."}]}]}}) + "\n")
            nodes = cli.get(run_id)["run"]["nodes"]
            self.assertEqual(len(nodes), 4)
            node = next(n for n in nodes if n["id"].endswith("toolu_grown_subagent"))
            self.assertEqual(node["state"], "done")


class CliTitle(unittest.TestCase):
    """`cli.title`: the name a SESSIONS chat's conversation has in Claude Code's or Codex's own files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.homes = _cli_home(self.root)
        self.proj = _claude_layout(self.root)
        self.main = self.proj / f"{CLAUDE_SID}.jsonl"

    def cli(self) -> ob.CliRuns:
        return ob.CliRuns(self.homes, clock=lambda: FIXED_NOW)

    def test_claude_code_title_by_folder_or_by_id_alone_and_codex_thread_name(self):
        before = _mtimes(self.root / "cli")
        cli = self.cli()
        self.assertEqual(cli.title("claude", CLAUDE_SID, "/w/web-app"), "Ship the API fix")
        # a folder that moved (or none): the transcript is found by its id in any project folder
        self.assertEqual(cli.title("claude", CLAUDE_SID, "/elsewhere"), "Ship the API fix")
        self.assertEqual(cli.title("claude", CLAUDE_SID), "Ship the API fix")
        self.assertEqual(cli.title("codex", CODEX_ROOT), "Harden the API server")
        self.assertEqual(cli.title("claude", "00000000-0000-4000-8000-000000000000", "/w/web-app"), "")
        self.assertEqual(cli.title("codex", "00000000-0000-4000-8000-000000000000"), "")
        self.assertEqual(cli.title("pi", CLAUDE_SID), "")
        self.assertEqual(_mtimes(self.root / "cli"), before)  # read-only

    def test_the_latest_title_wins_and_a_rename_in_claude_code_beats_the_ai_title(self):
        cli = self.cli()
        rows = _jsonl(self.main)
        rows.append({"type": "ai-title", "aiTitle": "  OAuth redirect\nloop  ", "sessionId": CLAUDE_SID})
        _write_jsonl(self.main, rows)
        self.assertEqual(cli.title("claude", CLAUDE_SID, "/w/web-app"), "OAuth redirect loop")
        rows.append({"type": "custom-title", "customTitle": "my name", "sessionId": CLAUDE_SID})
        rows.append({"type": "ai-title", "aiTitle": "later AI title", "sessionId": CLAUDE_SID})
        _write_jsonl(self.main, rows)
        self.assertEqual(cli.title("claude", CLAUDE_SID, "/w/web-app"), "my name")
        # one more title line is read without reading the transcript again (only appended lines)
        with open(self.main, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "custom-title", "customTitle": "x" * 300, "sessionId": CLAUDE_SID}) + "\n")
        self.assertEqual(len(cli.title("claude", CLAUDE_SID, "/w/web-app")), ob.CLI_TITLE)

    def test_the_model_is_the_last_main_thread_reply_s_and_a_subagent_s_or_a_synthetic_one_is_not(self):
        cli = self.cli()
        first = cli.about("claude", CLAUDE_SID, "/w/web-app")
        self.assertTrue(first["model"].startswith("claude-"), first)
        # the transcript's first stamped line (2026-10-27T02:42:56.033Z in the fixture)
        self.assertAlmostEqual(first["started"], 1793068976.033, places=2)
        rows = _jsonl(self.main)
        rows.append({"type": "assistant", "isSidechain": False, "sessionId": CLAUDE_SID,
                     "message": {"model": "claude-opus-5-5", "role": "assistant", "content": [{"type": "text", "text": "hi"}]}})
        rows.append({"type": "assistant", "isSidechain": True, "sessionId": CLAUDE_SID,
                     "message": {"model": "claude-haiku-4-5", "role": "assistant", "content": []}})
        rows.append({"type": "assistant", "isSidechain": False, "sessionId": CLAUDE_SID,
                     "message": {"model": "<synthetic>", "role": "assistant", "content": []}})
        _write_jsonl(self.main, rows)
        self.assertEqual(cli.about("claude", CLAUDE_SID, "/w/web-app"), {"title": "Ship the API fix", "model": "claude-opus-5-5", "started": first["started"]})
        # a reply's text that spells a model is not one: only the message's own head is matched
        rows.append({"type": "user", "sessionId": CLAUDE_SID, "message": {"role": "user", "content": 'say "message":{"model":"fake"}'}})
        _write_jsonl(self.main, rows)
        self.assertEqual(cli.about("claude", CLAUDE_SID, "/w/web-app")["model"], "claude-opus-5-5")
        self.assertEqual(cli.about("codex", CODEX_ROOT), {"title": "Harden the API server", "model": ""})
        self.assertEqual(cli.about("pi", CLAUDE_SID), {"title": "", "model": ""})

    def fold(self, *rows: dict) -> dict:
        st = ob._title_state()
        for r in rows:
            ob._title_fold(st, json.dumps(r, separators=(",", ":")).encode() + b"\n")
        return st

    def test_the_checked_in_transcript_s_model_and_start_are_its_top_level_fields(self):
        rows = _jsonl(self.main)
        model = [r["message"]["model"] for r in rows if r.get("type") == "assistant" and not r.get("isSidechain")
                 and not r["message"]["model"].startswith("<")][-1]
        got = self.cli().about("claude", CLAUDE_SID, "/w/web-app")
        self.assertEqual((got["model"], got["started"]), (model, ob._iso_ts(next(r["timestamp"] for r in rows if "timestamp" in r))))

    def test_a_reply_s_model_is_read_in_any_key_order(self):
        st = self.fold({"type": "assistant", "isSidechain": False,
                        "message": {"id": "msg_1", "type": "message", "model": "claude-opus-5-5", "content": []}})
        self.assertEqual(st["model"], "claude-opus-5-5")

    def test_a_nested_assistant_in_a_tool_result_is_not_a_main_thread_reply(self):
        st = self.fold({"type": "user", "toolUseResult": {"type": "assistant", "message": {"model": "claude-haiku-4-5"}}})
        self.assertEqual(st["model"], "")
        # nor a reply's text that spells one
        st = self.fold({"type": "user", "message": {"role": "user", "content": '{"type":"assistant","message":{"model":"fake"}}'}})
        self.assertEqual(st["model"], "")

    def test_the_start_is_the_line_s_own_timestamp_never_a_nested_one(self):
        st = self.fold({"type": "user", "toolUseResult": {"timestamp": "2020-04-01T00:00:00Z"}, "timestamp": "2026-11-28T00:00:00Z"})
        self.assertEqual(st["started"], ob._iso_ts("2026-11-28T00:00:00Z"))
        # a first line with only a nested stamp gives none; the next line's own does
        st = self.fold({"type": "user", "toolUseResult": {"timestamp": "2020-04-01T00:00:00Z"}}, {"type": "user", "timestamp": "2026-11-28T01:00:00Z"})
        self.assertEqual(st["started"], ob._iso_ts("2026-11-28T01:00:00Z"))

    def test_message_text_that_mentions_a_title_is_not_a_title(self):
        rows = [r for r in _jsonl(self.main) if r.get("type") != "ai-title"]
        rows.append({"type": "user", "message": {"role": "user", "content": 'say {"type":"ai-title","aiTitle":"fake"}'},
                     "sessionId": CLAUDE_SID})
        _write_jsonl(self.main, rows)
        self.assertEqual(self.cli().title("claude", CLAUDE_SID, "/w/web-app"), "")

    def test_symlinked_transcripts_are_not_read(self):
        other = self.root / "outside.jsonl"
        _write_jsonl(other, [{"type": "ai-title", "aiTitle": "secret", "sessionId": CLAUDE_SID}])
        link_dir = self.proj.parent / "-w-linked"
        link_dir.mkdir()
        sid = "11111111-2222-4333-8444-555555555555"
        try:
            (link_dir / f"{sid}.jsonl").symlink_to(other)
        except OSError:
            self.skipTest("no symlinks here")
        self.assertEqual(self.cli().title("claude", sid, "/w/linked"), "")
        self.assertEqual(self.cli().title("claude", sid), "")


class CliTitleOps(BridgeCase):
    async def test_cli_title_over_the_socket_checks_its_params(self):
        async with Env() as env:
            homes = _cli_home(env.home / "r")
            _claude_layout(env.home / "r")
            env.bridge.cli = ob.CliRuns(homes, clock=lambda: FIXED_NOW)
            s = await self.open(env)
            r = await s.req("cli.title", agent="claude", session=CLAUDE_SID, cwd="/w/web-app")
            self.assertEqual(r["result"]["title"], "Ship the API fix", r)
            self.assertTrue(r["result"]["model"].startswith("claude-"), r)
            r = await s.req("cli.title", agent="codex", session=CODEX_ROOT)
            self.assertEqual(r["result"], {"title": "Harden the API server", "model": ""}, r)
            for bad in ({"agent": "pi", "session": CLAUDE_SID}, {"agent": "claude", "session": "../../etc/passwd"},
                        {"agent": "claude", "session": CLAUDE_SID + "/x"}, {"agent": "claude"},
                        {"agent": "claude", "session": CLAUDE_SID, "cwd": ""}):
                self.assertEqual((await s.req("cli.title", **bad))["error"]["code"], "bad_request", bad)


# Lines copied from real session files on the author's Mac, redacted (ids, request ids, cwd, branch removed).
CODEX_LINE = ('{"timestamp":"2026-11-04T02:33:18.543Z","type":"event_msg","payload":{"type":"token_count","info":'
              '{"total_token_usage":{"input_tokens":44192374,"output_tokens":89083},"model_context_window":353400},'
              '"rate_limits":{"limit_id":"codex","limit_name":null,"primary":{"used_percent":15.0,"window_minutes":10080,'
              '"resets_at":1794331456},"secondary":null,"credits":{"has_credits":true,"unlimited":false},'
              '"individual_limit":null,"spend_control_reached":null,"plan_type":"pro","rate_limit_reached_type":null}}}')
CLAUDE_LINE = ('{"type":"assistant","timestamp":"2026-11-09T04:06:43.709Z","message":{"model":"<synthetic>","role":"assistant",'
               '"content":[{"type":"text","text":"You\'ve hit your weekly limit"}]},"apiError":"usage_limit_reached",'
               '"apiErrorParams":{"rate_limit_info":{"status":"rejected","resetsAt":1794211200,"rateLimitType":"seven_day",'
               '"overageStatus":"rejected","overageDisabledReason":"org_level_disabled","isUsingOverage":false}},'
               '"error":"rate_limit","isApiErrorMessage":true,"apiErrorStatus":429,"cwd":"/w/repo"}')


class Usage(unittest.TestCase):
    """usage.read: the CLIs' own session files, tail-read, newest event wins; never a number the source lacks."""

    def home(self) -> Path:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return Path(d.name)

    def write(self, path: Path, *lines: str, mtime: float | None = None) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_codex_weekly_percent_and_plan_from_a_real_line(self):
        h = self.home()
        self.write(h / ".codex/sessions/2026/11/03/rollout-a.jsonl", '{"type":"session_meta"}', CODEX_LINE)
        r = ob.read_usage(h, now=1794300000.0, which=lambda _: None)
        self.assertEqual(r["providers"], [{
            "id": "codex", "plan": "pro", "state": "ok", "source_mtime": (h / ".codex/sessions/2026/11/03/rollout-a.jsonl").stat().st_mtime,
            "windows": [{"label": "Weekly", "used_percent": 15.0, "resets_at": 1794331456.0}]}])

    def test_codex_newest_event_across_files_and_windows_and_near(self):
        h = self.home()
        old = CODEX_LINE.replace("2026-11-04T02:33:18", "2026-11-01T00:00:00")
        new = CODEX_LINE.replace('"primary":{"used_percent":15.0,"window_minutes":10080',
                                 '"primary":{"used_percent":73.0,"window_minutes":300').replace(
            '"secondary":null', '"secondary":{"used_percent":60.0,"window_minutes":10080,"resets_at":1794700000}')
        self.write(h / ".codex/sessions/2026/11/01/rollout-old.jsonl", old, mtime=1794000000)
        self.write(h / ".codex/sessions/2026/11/04/rollout-new.jsonl", new, '{"type":"event_msg","payload":{"type":"agent_message"}}',
                   mtime=1794100000)
        p = ob.read_usage(h, now=1794300000.0, which=lambda _: None)["providers"][0]
        self.assertEqual([(w["label"], w["used_percent"]) for w in p["windows"]], [("5 hours", 73.0), ("Weekly", 60.0)])
        self.assertEqual(p["state"], "near")
        self.assertEqual(ob._window_label(120), "2h")
        self.assertEqual(ob._window_label(2880), "2d")

    def test_claude_rejected_seven_day_is_limited_with_no_percent(self):
        h = self.home()
        self.write(h / ".claude/projects/-w-repo/s1.jsonl", '{"type":"user"}', CLAUDE_LINE)
        p = ob.read_usage(h, now=1794200000.0, which=lambda _: None)["providers"][0]
        self.assertEqual(p["id"], "claude")
        self.assertEqual(p["state"], "limited")
        self.assertEqual(p["windows"], [{"label": "Weekly", "resets_at": 1794211200.0}])
        self.assertNotIn("used_percent", json.dumps(p))
        self.assertNotIn("plan", p)

    def test_a_reset_time_in_the_past_is_stale_and_loses_its_number(self):
        h = self.home()
        self.write(h / ".codex/sessions/2026/11/03/rollout-a.jsonl", CODEX_LINE)
        self.write(h / ".claude/projects/-w-repo/s1.jsonl", CLAUDE_LINE)
        ps = {p["id"]: p for p in ob.read_usage(h, now=1794400000.0, which=lambda _: None)["providers"]}
        self.assertEqual(ps["codex"]["state"], "stale")
        self.assertEqual(ps["codex"]["windows"], [{"label": "Weekly", "resets_at": 1794331456.0, "stale": True}])
        self.assertEqual(ps["claude"]["state"], "stale")

    def test_no_record_is_connected_when_the_cli_is_on_path_else_omitted(self):
        h = self.home()
        on_path = {"grok", "claude"}
        r = ob.read_usage(h, now=1.0, which=lambda c: f"/bin/{c}" if c in on_path else None)
        self.assertEqual([(p["id"], p["state"], p["windows"]) for p in r["providers"]],
                         [("claude", "connected", []), ("grok", "connected", [])])
        self.assertEqual(ob.read_usage(h, now=1.0, which=lambda _: None), {"providers": [], "api_providers": []})

    def test_tail_read_only_reads_the_end_of_a_big_file_and_drops_the_cut_line(self):
        h = self.home()
        early = CODEX_LINE.replace('"used_percent":15.0', '"used_percent":99.0')
        f = self.write(h / ".codex/sessions/2026/11/03/rollout-big.jsonl", early, "x" * 2000, CODEX_LINE)
        lines = ob._tail_lines(f, '"rate_limits"', limit=len(CODEX_LINE) + 200)
        self.assertEqual(len(lines), 1)
        self.assertIn('"used_percent":15.0', lines[0])
        self.assertEqual(ob._tail_lines(h / "missing.jsonl", "x"), [])

    def record(self, h: Path, account: str, at: float, windows: dict, status=None, source="terminal") -> None:
        """omher's own record of what Claude Code reported (the desktop app writes it, claude_usage.rs)."""
        f = h / ".omher/usage/claude" / f"{account}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"at": at, "windows": windows, "status": status, "source": source}), encoding="utf-8")

    def test_claude_percentages_and_reset_times_from_omher_s_record(self):
        h = self.home()
        self.record(h, "default", 1794199000.0, {"seven_day": {"used_percent": 6.0, "resets_at": 1794600000},
                                                "five_hour": {"used_percent": 12.4, "resets_at": 1794210000}})
        p = ob.read_usage(h, now=1794200000.0, which=lambda _: None)["providers"][0]
        self.assertEqual(p, {"id": "claude", "state": "ok", "source_mtime": 1794199000.0, "windows": [
            {"label": "5 hours", "used_percent": 12.4, "resets_at": 1794210000.0},
            {"label": "Weekly", "used_percent": 6.0, "resets_at": 1794600000.0}]})
        # near at 70 %, limited at 100 % or when Claude Code said the request was rejected
        self.record(h, "default", 1794199000.0, {"five_hour": {"used_percent": 73.0, "resets_at": 1794210000}})
        self.assertEqual(ob._claude_usage(h, 1794200000.0)["state"], "near")
        self.record(h, "default", 1794199000.0, {"five_hour": {"used_percent": 40.0, "resets_at": 1794210000}},
                    status="rejected", source="chat")
        self.assertEqual(ob._claude_usage(h, 1794200000.0)["state"], "limited")
        self.record(h, "default", 1794199000.0, {"spend_limit": {"used_percent": 101.0, "resets_at": 1794210000}})
        p = ob._claude_usage(h, 1794200000.0)
        self.assertEqual((p["state"], p["windows"][0]["label"]), ("limited", "Spend limit"))

    def test_claude_newest_of_omher_s_record_and_the_transcript_limit_hit(self):
        h = self.home()
        self.write(h / ".claude/projects/-w-repo/s1.jsonl", '{"type":"user"}', CLAUDE_LINE)  # 2026-11-09T04:06:43Z
        hit = 1794197203.709
        self.record(h, "default", hit - 60, {"seven_day": {"used_percent": 99.0, "resets_at": 1794211200}})
        p = ob._claude_usage(h, 1794200000.0)
        self.assertEqual((p["state"], p["windows"]), ("limited", [{"label": "Weekly", "resets_at": 1794211200.0}]))
        self.record(h, "default", hit + 60, {"seven_day": {"used_percent": 3.0, "resets_at": 1794800000}})
        p = ob._claude_usage(h, 1794200000.0)
        self.assertEqual((p["state"], p["windows"]), ("ok", [{"label": "Weekly", "used_percent": 3.0, "resets_at": 1794800000.0}]))

    def test_claude_limit_hit_is_dropped_once_claude_answers_again(self):
        # `/login` to another account keeps ~/.claude/projects, so the old login's refusal stays in the transcripts
        def answer(at: str, model="claude-opus-4-6", **extra) -> str:
            return json.dumps({"type": "assistant", "timestamp": at, "message": {"model": model, "role": "assistant"}, **extra})

        now = 1794200000.0  # the refusal is at 2026-11-09T04:06:43Z
        limited = ("limited", [{"label": "Weekly", "resets_at": 1794211200.0}])
        for name, lines, dropped in (
                ("answered later", [answer("2026-11-09T04:20:00Z")], True),
                ("already on its way when the other request was refused", [answer("2026-11-09T04:08:00Z")], False),
                ("a time that cannot be read", [answer("soon")], False),
                ("answered before", [answer("2026-11-09T03:00:00Z")], False),
                ("another error", [answer("2026-11-09T04:20:00Z", "<synthetic>", isApiErrorMessage=True)], False),
                ("another provider's model", [answer("2026-11-09T04:20:00Z", "glm-5")], False)):
            for other_file in (False, True):
                with self.subTest(name, other_file=other_file):
                    h = self.home()
                    self.write(h / ".claude/projects/-w-repo/s1.jsonl", CLAUDE_LINE, *([] if other_file else lines))
                    if other_file:
                        self.write(h / ".claude/projects/-w-other/s2.jsonl", *lines)
                    p = ob._claude_usage(h, now)
                    if dropped:
                        self.assertIsNone(p)
                    else:
                        self.assertEqual((p["state"], p["windows"]), limited)
        # one model's own limit stays, and so does a kind omher does not know: another model may have answered
        later = answer("2026-11-09T04:20:00Z", "claude-sonnet-4-6")
        h = self.home()
        self.write(h / ".claude/projects/-w-repo/s1.jsonl", CLAUDE_LINE.replace("seven_day", "seven_day_opus"), later)
        self.assertTrue(ob._claude_usage(h, now)["windows"][0]["limited"])
        h = self.home()
        self.write(h / ".claude/projects/-w-repo/s1.jsonl", CLAUDE_LINE.replace("seven_day", "seven_day_other"), later)
        self.assertEqual(ob._claude_usage(h, now)["state"], "limited")

    def test_claude_limit_that_is_over_takes_the_old_login_s_record_with_it(self):
        hit, reset, other = 1794197203.709, 1794211200, 1794800000  # the refusal in CLAUDE_LINE
        answered = json.dumps({"type": "assistant", "timestamp": "2026-11-09T04:20:00Z", "message": {"model": "claude-opus-4-6"}})
        for name, at, pct, resets_at, status, kept in (
                ("full just before", hit - 2, 100.0, reset, None, False),
                ("refused in a chat", hit - 2, 40.0, reset, "rejected", False),
                ("near a minute before", hit - 60, 97.0, reset, None, False),
                ("another window, before", hit - 60, 97.0, other, None, False),
                ("full just after, the same window", hit + 20, 100.0, reset, None, False),
                ("the new login's, just after", hit + 40, 20.0, other, None, True),
                ("the new login's, later", hit + 900, 20.0, other, None, True),
                ("the same login's after its limit lifted", hit + 900, 5.0, reset, None, True)):
            with self.subTest(name):
                h = self.home()
                self.write(h / ".claude/projects/-w-repo/s1.jsonl", CLAUDE_LINE, answered)
                self.record(h, "default", at, {"seven_day": {"used_percent": pct, "resets_at": resets_at}}, status=status)
                p = ob._claude_usage(h, 1794200000.0)
                self.assertEqual(None if p is None else (p["state"], p["windows"][0]["used_percent"]), ("ok", pct) if kept else None)

    def test_codex_reads_the_shared_codex_limit_never_a_model_s_own_bucket(self):
        h = self.home()
        model = CODEX_LINE.replace("2026-11-04T02:33:18", "2026-11-04T03:00:00").replace(
            '"limit_id":"codex","limit_name":null', '"limit_id":"codex_other","limit_name":"Other model"').replace(
            '"used_percent":15.0', '"used_percent":100.0')
        # the model's bucket is newer, in its own file and later in the same one: the shared one is still what counts
        self.write(h / ".codex/sessions/2026/11/04/rollout-a.jsonl", CODEX_LINE, model, mtime=1794100000)
        self.write(h / ".codex/sessions/2026/11/04/rollout-b.jsonl", model, mtime=1794200000)
        p = ob.read_usage(h, now=1794300000.0, which=lambda _: None)["providers"][0]
        self.assertEqual((p["state"], p["windows"]), ("ok", [{"label": "Weekly", "used_percent": 15.0, "resets_at": 1794331456.0}]))
        # an older Codex writes no limit_id: that is the shared limit
        self.write(h / ".codex/sessions/2026/11/04/rollout-a.jsonl", CODEX_LINE.replace('"limit_id":"codex",', ""), mtime=1794100000)
        p = ob.read_usage(h, now=1794300000.0, which=lambda _: None)["providers"][0]
        self.assertEqual(p["windows"][0]["used_percent"], 15.0)
        # only a model's bucket on record: nothing to show for the account
        (h / ".codex/sessions/2026/11/04/rollout-a.jsonl").unlink()
        self.assertIsNone(ob._codex_usage(h, 1794300000.0))

    def test_a_model_s_weekly_limit_is_kept_with_its_model_and_never_limits_the_account(self):
        h = self.home()
        self.record(h, "default", 1794199000.0, {"seven_day": {"used_percent": 40.0, "resets_at": 1794600000},
                                                "seven_day_opus": {"used_percent": 100.0, "resets_at": 1794500000},
                                                "seven_day_sonnet": {"used_percent": 12.0, "resets_at": 1794500000}})
        p = ob._claude_usage(h, 1794200000.0)
        self.assertEqual(p["state"], "ok")
        self.assertEqual(p["windows"], [
            {"label": "Weekly", "used_percent": 40.0, "resets_at": 1794600000.0},
            {"label": "Weekly (Opus)", "used_percent": 100.0, "resets_at": 1794500000.0, "model": "opus"},
            {"label": "Weekly (Sonnet)", "used_percent": 12.0, "resets_at": 1794500000.0, "model": "sonnet"}])
        # a refusal while only a model's window is full is that model's refusal; with an account-wide window full,
        # or with no window full (which limit refused is unknown), the account is limited
        self.record(h, "default", 1794199000.0, {"seven_day": {"used_percent": 40.0, "resets_at": 1794600000},
                                                "seven_day_opus": {"used_percent": 100.0, "resets_at": 1794500000}},
                    status="rejected", source="chat")
        self.assertEqual(ob._claude_usage(h, 1794200000.0)["state"], "ok")
        self.record(h, "default", 1794199000.0, {"five_hour": {"used_percent": 100.0, "resets_at": 1794210000},
                                                "seven_day_opus": {"used_percent": 100.0, "resets_at": 1794500000}},
                    status="rejected", source="chat")
        self.assertEqual(ob._claude_usage(h, 1794200000.0)["state"], "limited")
        self.record(h, "default", 1794199000.0, {"seven_day_opus": {"used_percent": 60.0, "resets_at": 1794500000}},
                    status="rejected", source="chat")
        self.assertEqual(ob._claude_usage(h, 1794200000.0)["state"], "limited")
        # near counts the account-wide windows only too
        self.record(h, "default", 1794199000.0, {"seven_day": {"used_percent": 10.0, "resets_at": 1794600000},
                                                "seven_day_opus": {"used_percent": 90.0, "resets_at": 1794500000}})
        self.assertEqual(ob._claude_usage(h, 1794200000.0)["state"], "ok")

    def test_a_refused_request_on_a_model_s_window_marks_that_window_not_the_account(self):
        h = self.home()
        line = CLAUDE_LINE.replace('"rateLimitType":"seven_day"', '"rateLimitType":"seven_day_opus"')
        self.write(h / ".claude/projects/-w-repo/s1.jsonl", '{"type":"user"}', line)
        p = ob._claude_usage(h, 1794200000.0)
        self.assertEqual((p["state"], p["windows"]),
                         ("ok", [{"label": "Weekly (Opus)", "resets_at": 1794211200.0, "model": "opus", "limited": True}]))
        # past its reset the window is stale, and no longer says limited
        p = ob._claude_usage(h, 1794300000.0)
        self.assertEqual(p["windows"], [{"label": "Weekly (Opus)", "resets_at": 1794211200.0, "model": "opus", "stale": True}])

    def test_an_account_whose_only_full_window_is_a_model_s_stays_ready(self):
        h = self.home()
        (h / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "me@example.com"}}), encoding="utf-8")
        ob.add_account("claude", "Work", h)
        (h / ".omher/accounts/claude/work/.claude.json").write_text(
            json.dumps({"oauthAccount": {"emailAddress": "work@example.com"}}), encoding="utf-8")
        self.record(h, "work", 1794199000.0, {"seven_day": {"used_percent": 30.0, "resets_at": 1794600000},
                                             "seven_day_opus": {"used_percent": 100.0, "resets_at": 1794500000}})
        rows = {a["id"]: a for a in ob.read_accounts(h, now=1794200000.0, which=lambda _: None)["groups"][0]["accounts"]}
        self.assertEqual(rows["work"]["state"], "ready")
        self.record(h, "work", 1794199000.0, {"five_hour": {"used_percent": 100.0, "resets_at": 1794210000},
                                             "seven_day_opus": {"used_percent": 100.0, "resets_at": 1794500000}})
        rows = {a["id"]: a for a in ob.read_accounts(h, now=1794200000.0, which=lambda _: None)["groups"][0]["accounts"]}
        # limited by the 5-hour window: it lifts when that one resets, not when Opus's does
        self.assertEqual((rows["work"]["state"], rows["work"]["resets_at"]), ("limited", 1794210000.0))

    def test_an_account_row_on_the_meter_counts_its_account_wide_windows_only(self):
        """The meter's account rows say what limits the account: a model's full week neither reads as the account's
        percent nor sets when a limited account lifts."""
        h = self.home()
        (h / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "me@example.com"}}), encoding="utf-8")
        ob.add_account("claude", "Work", h)
        (h / ".omher/accounts/claude/work/.claude.json").write_text(
            json.dumps({"oauthAccount": {"emailAddress": "work@example.com"}}), encoding="utf-8")
        self.record(h, "default", 1794199000.0, {"seven_day": {"used_percent": 6.0, "resets_at": 1794600000}})
        self.record(h, "work", 1794199000.0, {"five_hour": {"used_percent": 20.0, "resets_at": 1794210000},
                                             "seven_day": {"used_percent": 20.0, "resets_at": 1794600000},
                                             "seven_day_opus": {"used_percent": 100.0, "resets_at": 1794500000}})
        work = ob.read_usage(h, now=1794200000.0, which=lambda _: None)["providers"][0]["accounts"][1]
        self.assertEqual((work["state"], work["used_percent"], work["resets_at"]), ("ok", 20.0, 1794210000.0))
        # limited by the 5-hour window: the row's reset is that window's, not the later Opus week's
        self.record(h, "work", 1794199000.0, {"five_hour": {"used_percent": 100.0, "resets_at": 1794210000},
                                             "seven_day_opus": {"used_percent": 100.0, "resets_at": 1794900000}},
                    status="rejected", source="chat")
        work = ob.read_usage(h, now=1794200000.0, which=lambda _: None)["providers"][0]["accounts"][1]
        self.assertEqual((work["state"], work["resets_at"]), ("limited", 1794210000.0))
        # only a model's window on record: no account-wide number to show
        self.record(h, "work", 1794199000.0, {"seven_day_opus": {"used_percent": 100.0, "resets_at": 1794500000}})
        work = ob.read_usage(h, now=1794200000.0, which=lambda _: None)["providers"][0]["accounts"][1]
        self.assertEqual(work["state"], "ok")
        self.assertNotIn("used_percent", work)
        self.assertNotIn("resets_at", work)

    def test_claude_record_past_its_reset_is_stale_and_a_broken_record_is_none(self):
        h = self.home()
        self.record(h, "default", 1794100000.0, {"seven_day": {"used_percent": 60.0, "resets_at": 1794150000}})
        p = ob._claude_usage(h, 1794200000.0)
        self.assertEqual((p["state"], p["windows"]), ("stale", [{"label": "Weekly", "resets_at": 1794150000.0, "stale": True}]))
        (h / ".omher/usage/claude/default.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(ob._claude_usage(h, 1794200000.0))
        self.record(h, "default", 1794100000.0, {})
        self.assertIsNone(ob._claude_usage(h, 1794200000.0))

    def test_each_claude_login_shows_its_own_record_with_its_percent(self):
        h = self.home()
        (h / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "me@example.com"}}), encoding="utf-8")
        ob.add_account("claude", "Work", h)
        (h / ".omher/accounts/claude/work/.claude.json").write_text(
            json.dumps({"oauthAccount": {"emailAddress": "work@example.com"}}), encoding="utf-8")
        self.record(h, "default", 1794199000.0, {"seven_day": {"used_percent": 6.0, "resets_at": 1794600000}})
        self.record(h, "work", 1794199500.0, {"five_hour": {"used_percent": 81.0, "resets_at": 1794210000},
                                             "seven_day": {"used_percent": 30.0, "resets_at": 1794600000}})
        p = ob.read_usage(h, now=1794200000.0, which=lambda _: None)["providers"][0]
        self.assertEqual(p["windows"], [{"label": "Weekly", "used_percent": 6.0, "resets_at": 1794600000.0}])
        self.assertEqual(p["accounts"], [
            {"email": "me@example.com", "label": "", "source": "cli", "in_cpa": False, "state": "ok",
             "used_percent": 6.0, "resets_at": 1794600000.0},
            {"email": "work@example.com", "label": "Work", "source": "omher", "in_cpa": False, "state": "near",
             "used_percent": 81.0, "resets_at": 1794210000.0}])
        # Settings › Accounts: the same windows per row
        rows = {a["id"]: a for a in ob.read_accounts(h, now=1794200000.0, which=lambda _: None)["groups"][0]["accounts"]}
        self.assertEqual([w.get("used_percent") for w in rows["work"]["usage"]["windows"]], [81.0, 30.0])
        # a login whose record is gone has none: no number from the other login
        (h / ".omher/usage/claude/work.json").unlink()
        acc = ob.read_usage(h, now=1794200000.0, which=lambda _: None)["providers"][0]["accounts"]
        self.assertEqual(acc[1]["state"], "no_record")
        self.assertNotIn("used_percent", acc[1])

    def test_usage_read_op_is_read_only_and_names_no_token(self):
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        body = src[src.index("# ---------------------------------------------------------------- usage meters"):
                   src.index("def read_routines(")]
        for bad in ("write_text", "write_bytes", "open(path, \"w", "unlink", "rename(", "auth.json", "token\"", "credentials"):
            self.assertNotIn(bad, body, bad)
        bridge = ob.Bridge(token=TOKEN, hermes_home=Path(tempfile.gettempdir()))
        self.assertIn("usage.read", bridge.ops)

    def _agy_transcript(self, h: Path, conv_id: str, *lines: str, mtime: float | None = None) -> Path:
        return self.write(
            h / ".gemini" / "antigravity-cli" / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl",
            *lines,
            mtime=mtime,
        )

    def _make_state_db(self, path: Path, rows: list[tuple]) -> Path:
        import sqlite3
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path)
        try:
            con.execute("""
                CREATE TABLE session_model_usage (
                    session_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    billing_provider TEXT NOT NULL DEFAULT '',
                    billing_base_url TEXT NOT NULL DEFAULT '',
                    billing_mode TEXT NOT NULL DEFAULT '',
                    task TEXT NOT NULL DEFAULT '',
                    api_call_count INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0,
                    actual_cost_usd REAL NOT NULL DEFAULT 0,
                    last_seen REAL
                )
            """)
            con.executemany(
                "INSERT INTO session_model_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            con.commit()
        finally:
            con.close()
        return path

    def test_agy_usage_aggregates_24h_and_7d_activity_with_no_fake_percent(self):
        h = self.home()
        # 2026-12-06T12:00:00Z = 1796558400
        now = 1796558400.0
        self._agy_transcript(
            h, "conv-a",
            json.dumps({"type": "SYSTEM_MESSAGE", "created_at": "2026-12-06T11:00:00Z", "content": "hi"}),
            json.dumps({
                "type": "PLANNER_RESPONSE", "created_at": "2026-12-06T11:30:00Z", "model": "gemini-4-neon-high",
                "input_tokens": 1000, "output_tokens": 200, "cache_read_tokens": 300,
            }),
            json.dumps({
                "type": "PLANNER_RESPONSE", "created_at": "2026-12-04T10:00:00Z", "model": "gemini-3-pro",
                "input_tokens": 4000, "output_tokens": 500, "cache_read_tokens": 1000,
            }),
            # older than 7d: ignored
            json.dumps({
                "type": "PLANNER_RESPONSE", "created_at": "2026-11-20T10:00:00Z", "model": "old-model",
                "input_tokens": 99999, "output_tokens": 1, "cache_read_tokens": 0,
            }),
            # malformed timestamp & hour-24 & non-numeric tokens: safely ignored without crashing
            json.dumps({"created_at": "not-a-timestamp", "input_tokens": 500}),
            json.dumps({"created_at": "2026-12-06T24:00:00Z", "input_tokens": 500}),
            "{broken json",
            mtime=now - 60,
        )
        r = ob.read_usage(h, now=now, which=lambda _: None)
        self.assertEqual(len(r["providers"]), 1)
        p = r["providers"][0]
        self.assertEqual(p["id"], "agy")
        self.assertEqual(p["state"], "ok")
        self.assertEqual(p["windows"], [])
        self.assertNotIn("used_percent", json.dumps(p))
        self.assertEqual(p["activity"], {
            "day": {"tokens": 1500, "input_tokens": 1000, "output_tokens": 200, "cache_read_tokens": 300, "calls": 1},
            "week": {"tokens": 7000, "input_tokens": 5000, "output_tokens": 700, "cache_read_tokens": 1300, "calls": 2},
            "model": "gemini-4-neon-high",
        })

    def test_agy_connected_when_on_path_without_activity_and_skips_symlinks(self):
        h = self.home()
        now = 1796558400.0
        # Outside secret transcript linked into brain: must be skipped!
        secret_file = self.write(
            h / "outside.jsonl",
            json.dumps({"created_at": "2026-12-06T11:30:00Z", "model": "secret-model", "input_tokens": 9999}),
            mtime=now - 10,
        )
        logs_dir = h / ".gemini" / "antigravity-cli" / "brain" / "conv-link" / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True)
        if CAN_SYMLINK:
            (logs_dir / "transcript.jsonl").symlink_to(secret_file)

        self.assertIsNone(ob._agy_usage(h, now))
        r = ob.read_usage(h, now=now, which=lambda c: "/usr/local/bin/agy" if c == "agy" else None)
        self.assertEqual(r["providers"], [{"id": "agy", "windows": [], "state": "connected", "source_mtime": None}])
        self.assertNotIn("activity", r["providers"][0])

    def test_read_api_usage_aggregates_profiles_excludes_subscriptions_and_honors_unpriced_cost(self):
        h = self.home()
        hermes = h / ".hermes"
        now = 1796558400.0
        # Main state.db: og with actual cost, deepseek with estimated cost, subscription_included excluded,
        # blank provider ignored, 0-token row ignored, >30d row ignored.
        self._make_state_db(hermes / "state.db", [
            ("s1", "deepseek-v4", "og", "https://secret-key@og.internal/v1", "chat_completions", "", 5, 1000, 500, 200, 0.02, 0.05, now - 3600),
            ("s2", "deepseek-chat", "deepseek", "https://api.deepseek.com", "", "", 3, 2000, 1000, 0, 0.015, 0.0, now - 3 * 86400),
            ("s3", "gpt-5", "openai-codex", "", "subscription_included", "", 10, 50000, 5000, 1000, 0.0, 0.0, now - 1000),
            ("s4", "unknown", "", "", "", "", 1, 500, 100, 0, 0.0, 0.0, now - 1000),
            ("s5", "zero", "openrouter", "", "", "", 0, 0, 0, 0, 0.0, 0.0, now - 1000),
            ("s6", "old", "og", "", "", "", 9, 99999, 99999, 0, 9.99, 9.99, now - 35 * 86400),
        ])
        # Profile state.db: custom with NO recorded USD cost (must return cost_usd=None, never 0.0)
        # plus duplicate primary key row for s1 (must not double count)
        self._make_state_db(hermes / "profiles" / "kami" / "state.db", [
            ("s1", "deepseek-v4", "og", "https://secret-key@og.internal/v1", "chat_completions", "", 5, 1000, 500, 200, 0.02, 0.05, now - 3600),
            ("s7", "qwen-max", "custom", "https://custom.local", "", "", 4, 8000, 2000, 5000, 0.0, 0.0, now - 1200),
        ])
        # Symlinked profile state.db: must be skipped
        outside_db = self._make_state_db(h / "outside.db", [
            ("s9", "evil", "evilprov", "", "", "", 1, 1000, 1000, 0, 5.0, 5.0, now - 100),
        ])
        (hermes / "profiles" / "linked").mkdir(parents=True)
        if CAN_SYMLINK:
            (hermes / "profiles" / "linked" / "state.db").symlink_to(outside_db)

        rows = ob.read_api_usage(hermes, now=now)
        self.assertEqual([r["provider"] for r in rows], ["og", "deepseek", "custom"])
        by_p = {r["provider"]: r for r in rows}
        self.assertEqual(by_p["og"], {
            "provider": "og",
            "day": {"calls": 5, "input_tokens": 1000, "output_tokens": 500, "cache_read_tokens": 200, "cost_usd": 0.05},
            "month": {"calls": 5, "input_tokens": 1000, "output_tokens": 500, "cache_read_tokens": 200, "cost_usd": 0.05},
            "models": ["deepseek-v4"],
        })
        self.assertEqual(by_p["deepseek"]["day"], {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cost_usd": None})
        self.assertEqual(by_p["deepseek"]["month"]["cost_usd"], 0.015)
        self.assertIsNone(by_p["custom"]["day"]["cost_usd"])
        self.assertIsNone(by_p["custom"]["month"]["cost_usd"])
        self.assertEqual(by_p["custom"]["month"]["cache_read_tokens"], 5000)
        self.assertNotIn("secret-key", json.dumps(rows))
        self.assertNotIn("og.internal", json.dumps(rows))
        self.assertNotIn("evilprov", json.dumps(rows))
        # Integrated in read_usage
        full = ob.read_usage(h, now=now, which=lambda _: None, hermes_home=hermes)
        self.assertEqual(full["api_providers"], rows)

    def test_oauth_and_claude_code_rows_excluded_from_api_usage_and_routed_to_claude_activity(self):
        import sqlite3
        h = self.home()
        hermes = h / ".hermes"
        now = 1796558400.0
        db = hermes / "state.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db))
        con.execute(
            """CREATE TABLE session_model_usage (
                session_id TEXT, model TEXT, billing_provider TEXT, billing_base_url TEXT,
                billing_mode TEXT, task TEXT, api_call_count INTEGER, input_tokens INTEGER,
                output_tokens INTEGER, cache_read_tokens INTEGER,
                estimated_cost_usd REAL, actual_cost_usd REAL, cost_status TEXT, last_seen REAL
            )"""
        )
        con.executemany(
            "INSERT INTO session_model_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                # Claude Code OAuth turn logged by Hermes as billing_provider='anthropic' with estimated-only cost
                ("s-cc-1", "claude-opus-4-6", "anthropic", "https://api.anthropic.com", "", "", 12, 500000, 10000, 1000000, 477.81, 0.0, "estimated", now - 3600),
                ("s-cc-2", "claude-sonnet-4-6", "anthropic", "https://api.anthropic.com", "", "", 8, 200000, 5000, 300000, 120.0, 0.0, "estimated", now - 3 * 86400),
                # OAuth providers with blank billing_mode must never leak into API usage
                ("s-agy", "gemini-3-pro", "antigravity-oauth", "", "", "", 6, 150000, 5000, 0, 0.0, 0.0, "unpriced", now - 1800),
                ("s-codex", "gpt-5.4", "openai-codex", "", "", "", 4, 80000, 4000, 0, 0.0, 0.0, "unpriced", now - 1800),
                ("s-proxy", "claude-opus-4-6", "claude-proxy", "http://127.0.0.1:8317/v1", "", "", 2, 10000, 1000, 0, 0.0, 0.0, "unpriced", now - 1800),
                # Row marked cost_status='included' must also be excluded
                ("s-inc", "qwen-max", "custom", "", "", "", 3, 20000, 2000, 0, 1.5, 0.0, "included", now - 1800),
                # Real pay-as-you-go API provider stays in API usage
                ("s-og", "deepseek-v4", "og", "https://og.example/v1", "api_key", "", 5, 4000, 1000, 0, 0.05, 0.04, "actual", now - 1800),
            ],
        )
        con.commit()
        con.close()

        # Without Claude Code login: OAuth/included rows excluded, anthropic estimated rows still count as API
        no_cc = ob.read_usage(h, now=now, which=lambda _: None, hermes_home=hermes)
        self.assertEqual([r["provider"] for r in no_cc["api_providers"]], ["anthropic", "og"])

        # With Claude Code OAuth signed in (.claude.json oauthAccount.emailAddress):
        # estimated-only anthropic rows leave API usage and populate Claude Code local activity!
        self.write(h / ".claude.json", json.dumps({"oauthAccount": {"emailAddress": "dev@example.com"}}))
        with_cc = ob.read_usage(
            h,
            now=now,
            which=lambda c: "/usr/local/bin/claude" if c == "claude" else None,
            hermes_home=hermes,
        )
        self.assertEqual([r["provider"] for r in with_cc["api_providers"]], ["og"])
        claude_p = next(p for p in with_cc["providers"] if p["id"] == "claude")
        self.assertEqual(claude_p["state"], "ok")
        self.assertEqual(claude_p["activity"]["model"], "claude-opus-4-6")
        self.assertEqual(claude_p["activity"]["day"]["calls"], 14)  # s-cc-1 (12) + s-proxy (2)
        self.assertEqual(claude_p["activity"]["day"]["tokens"], 1521000)
        self.assertEqual(claude_p["activity"]["week"]["calls"], 22)
        self.assertEqual(claude_p["activity"]["week"]["tokens"], 2026000)
        self.assertTrue(claude_p["activity"]["inferred"])
        # `custom` with cost_status='included' surfaces under `other` (exactly one view, not API)
        other_p = next(p for p in with_cc["providers"] if p["id"] == "other")
        self.assertEqual(other_p["activity"]["day"]["calls"], 3)
        self.assertEqual(other_p["activity"]["day"]["tokens"], 22000)

        # If a user ALSO has a real invoiced Anthropic API call (actual_cost_usd > 0), that row stays in API usage
        con = sqlite3.connect(str(db))
        con.execute(
            "INSERT INTO session_model_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("s-paid", "claude-opus-4-6", "anthropic", "https://api.anthropic.com", "api_key", "", 2, 10000, 2000, 0, 0.5, 0.42, "actual", now - 600),
        )
        con.commit()
        con.close()
        mixed = ob.read_usage(h, now=now, which=lambda _: None, hermes_home=hermes)
        self.assertEqual([r["provider"] for r in mixed["api_providers"]], ["anthropic", "og"])
        self.assertEqual(mixed["api_providers"][0]["month"]["cost_usd"], 0.42)

    def test_anthropic_oauth_per_db_cutoff_and_other_bucket_visibility(self):
        import sqlite3
        h = self.home()
        hermes = h / ".hermes"
        now = 1796558400.0
        self.write(h / ".claude.json", json.dumps({"oauthAccount": {"emailAddress": "dev@example.com"}}))

        def create_db(path: Path, rows: list[tuple]) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(path))
            con.execute(
                """CREATE TABLE session_model_usage (
                    session_id TEXT, model TEXT, billing_provider TEXT, billing_base_url TEXT,
                    billing_mode TEXT, task TEXT, api_call_count INTEGER, input_tokens INTEGER,
                    output_tokens INTEGER, cache_read_tokens INTEGER,
                    estimated_cost_usd REAL, actual_cost_usd REAL, cost_status TEXT, last_seen REAL
                )"""
            )
            con.executemany(
                "INSERT INTO session_model_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            con.commit()
            con.close()

        # Root DB: a legacy unmarked row before the first marked anthropic row (inferred),
        # a marked subscription_included row (positive signal), an unmarked row at/after the cutoff
        # (real API-key spend, stays in api_providers), plus xai-oauth and custom+subscription_included
        # (must appear in `other`, not in api_providers).
        cutoff = now - 3600
        create_db(hermes / "state.db", [
            ("s-legacy", "claude-sonnet-4-6", "anthropic", "https://api.anthropic.com", "", "", 2, 10000, 1000, 0, 1.25, 0.0, "estimated", cutoff - 1800),
            ("s-marked", "claude-opus-4-6", "anthropic", "https://api.anthropic.com", "subscription_included", "", 4, 20000, 2000, 0, 0.0, 0.0, "included", cutoff),
            ("s-api-after", "claude-opus-4-6", "anthropic", "https://api.anthropic.com", "", "", 3, 15000, 1500, 0, 2.50, 0.0, "estimated", cutoff + 600),
            ("s-xai", "grok-4", "xai-oauth", "", "", "", 5, 30000, 3000, 0, 0.0, 0.0, "unpriced", now - 1200),
            ("s-custom-sub", "qwen-max", "custom", "", "subscription_included", "", 6, 40000, 4000, 0, 0.0, 0.0, "included", now - 900),
        ])
        # Second DB whose marked anthropic row is older than the 30-day window: recent unmarked row stays API.
        create_db(hermes / "profiles" / "old-cutoff" / "state.db", [
            ("p-old-marked", "claude-opus-4-6", "anthropic", "", "", "", 1, 1000, 100, 0, 0.0, 0.0, "included", now - 40 * 86400),
            ("p-new-api", "claude-opus-4-6", "anthropic", "", "", "", 2, 5000, 500, 0, 1.00, 0.0, "estimated", now - 1000),
        ])
        # Third DB with NO marked anthropic rows yet: legacy heuristic still applies and marks inferred.
        create_db(hermes / "profiles" / "legacy-only" / "state.db", [
            ("l-only", "claude-sonnet-4-6", "anthropic", "", "", "", 1, 4000, 400, 0, 0.75, 0.0, "estimated", now - 500),
        ])

        res = ob.read_usage(h, now=now, which=lambda _: None, hermes_home=hermes)
        api_by_p = {r["provider"]: r for r in res["api_providers"]}
        self.assertEqual(list(api_by_p), ["anthropic"])
        self.assertEqual(api_by_p["anthropic"]["month"]["calls"], 5)  # s-api-after (3) + p-new-api (2)
        self.assertEqual(api_by_p["anthropic"]["month"]["cost_usd"], 3.5)

        prov_by_id = {p["id"]: p for p in res["providers"]}
        self.assertEqual(prov_by_id["claude"]["activity"]["week"]["calls"], 7)  # s-legacy (2) + s-marked (4) + l-only (1)
        self.assertTrue(prov_by_id["claude"]["activity"]["inferred"])
        self.assertEqual(prov_by_id["other"]["activity"]["week"]["calls"], 11)  # s-xai (5) + s-custom-sub (6)
        self.assertEqual(prov_by_id["other"]["activity"]["week"]["tokens"], 77000)
        self.assertNotIn("inferred", prov_by_id["other"]["activity"])
        self.assertNotIn("xai-oauth", api_by_p)
        self.assertNotIn("custom", api_by_p)

        # Updating `last_seen` on an existing marked subscription row must not shift the cutoff
        # forward over earlier unmarked API-key rows when `first_seen` is present.
        stable_db = hermes / "profiles" / "stable-cutoff" / "state.db"
        stable_db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(stable_db))
        con.execute(
            """CREATE TABLE session_model_usage (
                session_id TEXT, model TEXT, billing_provider TEXT, billing_base_url TEXT,
                billing_mode TEXT, task TEXT, api_call_count INTEGER, input_tokens INTEGER,
                output_tokens INTEGER, cache_read_tokens INTEGER,
                estimated_cost_usd REAL, actual_cost_usd REAL, cost_status TEXT,
                first_seen REAL, last_seen REAL
            )"""
        )
        con.executemany(
            "INSERT INTO session_model_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                ("s-marked-ongoing", "claude-opus-4-6", "anthropic", "https://api.anthropic.com",
                 "subscription_included", "", 4, 20000, 2000, 0, 0.0, 0.0, "included", cutoff, cutoff),
                ("s-api-between", "claude-opus-4-6", "anthropic", "https://api.anthropic.com",
                 "", "", 2, 12000, 1200, 0, 1.80, 0.0, "estimated", cutoff + 300, cutoff + 300),
            ],
        )
        # Ongoing marked session receives more calls, advancing its cumulative `last_seen` past `s-api-between`.
        con.execute(
            "UPDATE session_model_usage SET api_call_count = 6, last_seen = ? WHERE session_id = 's-marked-ongoing'",
            (cutoff + 1800,),
        )
        con.commit()
        con.close()

        after_update = ob.read_usage(h, now=now, which=lambda _: None, hermes_home=hermes)
        api_after = {r["provider"]: r for r in after_update["api_providers"]}
        self.assertEqual(api_after["anthropic"]["month"]["calls"], 7)  # 5 existing + s-api-between (2)
        self.assertAlmostEqual(api_after["anthropic"]["month"]["cost_usd"], 5.3)  # 3.5 + 1.80

    def test_api_usage_keeps_actual_zero_estimate_and_unrecorded_cost_apart(self):
        import sqlite3
        now = 1796558400.0
        final = lambda usd: {"cost_usd": usd}
        estimate = lambda usd: {"cost_usd": usd, "cost_estimated": True}
        # (mode, actual, estimate, status) per row -> the cost fields of the window the rows fall in
        cases = {
            "actual zero beats an older estimate": ([("api_key", 0.0, 1.25, "actual")], final(0.0)),
            "actual zero without an estimate": ([("api_key", 0.0, 0.0, " Actual ")], final(0.0)),
            "actual amount": ([("api_key", 0.42, 1.25, "actual")], final(0.42)),
            "estimated row's unused actual column": ([("api_key", 0.0, 1.25, "estimated")], estimate(1.25)),
            "estimated zero": ([("api_key", 0.0, 0.0, "estimated")], estimate(0.0)),
            "actual status without its amount": ([("api_key", None, 1.25, "actual")], estimate(1.25)),
            "older row without a status": ([("api_key", 0.0, 1.25, "")], estimate(1.25)),
            "default zeros without a status": ([("api_key", 0.0, 0.0, "")], final(None)),
            "nothing recorded": ([("api_key", None, None, "unknown")], final(None)),
            "actual zero beside an estimate": (
                [("api_key", 0.0, 9.0, "actual"), ("api_key", 0.0, 1.25, "estimated")], estimate(1.25)),
            "actual zero beside unrecorded usage": (
                [("api_key", 0.0, 9.0, "actual"), ("api_key", None, None, "unknown")], final(None)),
            "actual zero beside included usage": (
                [("api_key", 0.0, 9.0, "actual"), ("subscription_included", 0.0, 9.0, "included")], final(0.0)),
        }
        for name, (rows, want) in cases.items():
            for age, windows in ((3600, ("day", "month")), (3 * 86400, ("month",))):
                with self.subTest(name, age=age):
                    db = self.home() / "state.db"
                    con = sqlite3.connect(str(db))
                    con.execute(
                        """CREATE TABLE session_model_usage (
                            session_id TEXT, model TEXT, billing_provider TEXT, billing_mode TEXT, api_call_count INTEGER,
                            input_tokens INTEGER, output_tokens INTEGER, actual_cost_usd REAL, estimated_cost_usd REAL,
                            cost_status TEXT, last_seen REAL
                        )"""
                    )
                    con.executemany(
                        "INSERT INTO session_model_usage VALUES (?,'alpha','custom',?,1,900,100,?,?,?,?)",
                        [(f"s{i}", *row, now - age) for i, row in enumerate(rows)],
                    )
                    con.commit()
                    con.close()
                    (got,) = ob.read_api_usage(db.parent, now=now)
                    for window in ("day", "month"):
                        cost = {k: v for k, v in got[window].items() if k.startswith("cost_")}
                        self.assertEqual(cost, want if window in windows else final(None), window)

    def test_agy_parse_hour_24_spellings_tiebreaker_and_huge_ints(self):
        from datetime import datetime as real_datetime, timedelta
        # Simulate Python 3.14 lenient hour-24 parsing so the post-parse guard is exercised on Python 3.11-3.13 too.
        class LenientDatetime(real_datetime):
            @classmethod
            def fromisoformat(cls, s):
                m = re.match(r"^(\d{4}-?\d{2}-?\d{2})[Tt _]24(?::?00(?::?00)?)?(.*)$", s)
                if m:
                    base = real_datetime.fromisoformat(m.group(1) + "T00:00:00" + m.group(2))
                    return base + timedelta(days=1)
                return real_datetime.fromisoformat(s)

        bad_hour_24 = (
            "2026-12-06T24:00:00Z",
            "2026-12-06t24:00:00Z",
            "2026-12-06T24",
            "20261206T240000",
            "2026-12-06_24:00:00Z",
        )
        with mock.patch.object(ob, "datetime", LenientDatetime):
            for stamp in bad_hour_24:
                self.assertIsNone(ob._parse_agy_ts(stamp), stamp)
            # Real midnight is still accepted
            self.assertIsNotNone(ob._parse_agy_ts("2026-12-07T00:00:00Z"))
            self.assertIsNotNone(ob._parse_agy_ts("20261207T000000+00:00"))

        # Huge JSON ints never raise OverflowError in _parse_agy_ts or _nonneg_int
        huge = 10 ** 400
        self.assertIsNone(ob._parse_agy_ts(huge))
        self.assertEqual(ob._nonneg_int(huge), huge)
        self.assertEqual(ob._nonneg_int(-5), 0)
        self.assertEqual(ob._nonneg_int(True), 0)

        # Tie-breaker: two lines with the same timestamp keep the newer (later-in-file) model
        h = self.home()
        now = 1796558400.0
        self._agy_transcript(
            h, "conv-tie",
            json.dumps({"created_at": "2026-12-06T11:30:00Z", "model": "older-model", "input_tokens": 100}),
            json.dumps({"created_at": "2026-12-06T11:30:00Z", "model": "newer-model", "input_tokens": 200}),
            json.dumps({"created_at": huge, "model": "ignored-huge-ts", "input_tokens": 50}),
            mtime=now - 10,
        )
        p = ob._agy_usage(h, now)
        self.assertEqual(p["activity"]["model"], "newer-model")
        self.assertEqual(p["activity"]["day"]["calls"], 2)

    def test_read_api_usage_preserves_tiny_positive_cost_and_skips_symlinked_wal(self):
        h = self.home()
        hermes = h / ".hermes"
        now = 1796558400.0
        # Sub-$0.00005 cost ($0.00003) and tiny sub-microdollar cost (1e-7) must stay positive, never round to 0.0
        self._make_state_db(hermes / "state.db", [
            ("s1", "flash-lite", "og", "", "", "", 1, 500, 100, 0, 0.00003, 0.0, now - 600),
            ("s2", "nano", "deepseek", "", "", "", 1, 50, 10, 0, 1e-7, 0.0, now - 600),
        ])
        # Profile whose -wal sidecar is a symlink: must be skipped cleanly
        if CAN_SYMLINK:
            wal_target = h / "outside-wal"
            wal_target.write_bytes(b"")
            prof_db = self._make_state_db(hermes / "profiles" / "symwal" / "state.db", [
                ("s3", "bad", "symprov", "", "", "", 1, 1000, 1000, 0, 1.0, 1.0, now - 100),
            ])
            Path(f"{prof_db}-wal").symlink_to(wal_target)

        rows = {r["provider"]: r for r in ob.read_api_usage(hermes, now=now)}
        self.assertEqual(set(rows), {"og", "deepseek"})
        self.assertEqual(rows["og"]["day"]["cost_usd"], 0.00003)
        self.assertEqual(rows["og"]["month"]["cost_usd"], 0.00003)
        self.assertGreater(rows["deepseek"]["day"]["cost_usd"], 0.0)
        self.assertAlmostEqual(rows["deepseek"]["month"]["cost_usd"], 1e-7)
        self.assertNotIn("symprov", rows)


TOKEN_KEYS = ("access_token", "refresh_token", "id_token", "api_key", "OPENAI_API_KEY")
SECRET = "sk-ant-oat01-SECRET-never-shown"


class Accounts(unittest.TestCase):
    """accounts.*: the coding-CLI logins on this computer (the CLI's own home first, then omher's added ones) with
    never a token; omher writes only under ~/.omher/accounts/<cli>/<id>/, and remove refuses every other path."""

    def home(self) -> Path:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return Path(d.name)

    def cpa(self, h: Path, n: int = 5) -> None:
        root = h / ".cli-proxy-api"
        root.mkdir(parents=True)
        (root / "config.yaml").write_text('server:\n  port: 8317\nmanagement:\n  secret-key: "k"\n', encoding="utf-8")
        for i in range(n):
            body = {"type": "claude", "email": f"a{i}@example.com", **{k: f"{SECRET}-{k}" for k in TOKEN_KEYS}}
            (root / f"claude-a{i}@example.com.json").write_text(json.dumps(body), encoding="utf-8")
        (root / "codex-x@example.com.json").write_text("{}", encoding="utf-8")

    def assert_no_token(self, payload) -> None:
        text = json.dumps(payload)
        for k in TOKEN_KEYS + (SECRET, "primaryApiKey", "secret-key", "tokens"):
            self.assertNotIn(k, text, k)

    def groups(self, h: Path, which=None, now: float = 1.0) -> dict:
        r = ob.read_accounts(h, now=now, which=which or (lambda c: f"/bin/{c}" if c == "claude" else None))
        self.assert_no_token(r)
        return {g["cli"]: g for g in r["groups"]}

    def test_every_cli_is_listed_with_installed_and_the_this_computer_row_first(self):
        h = self.home()
        (h / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "owner@example.com"}}), encoding="utf-8")
        gs = self.groups(h)
        self.assertEqual(list(gs), ["claude", "codex", "pi", "omp", "grok", "gemini"])
        self.assertEqual([c for c, g in gs.items() if g["installed"]], ["claude"])
        claude = gs["claude"]
        self.assertEqual(claude["active"], "default")
        self.assertEqual([(a["id"], a["email"], a["state"], a["label"]) for a in claude["accounts"]],
                         [("default", "owner@example.com", "active", "")])
        self.assertEqual(set(claude["accounts"][0]), {"id", "label", "email", "state", "dir", "usage"})
        self.assertNotIn("also", claude)
        # not on this computer, no login: one signed-out default row (the page hides the CLI)
        self.assertEqual([(a["id"], a["state"]) for a in gs["pi"]["accounts"]], [("default", "login")])

    def test_this_computer_login_is_a_stat_for_codex_pi_and_omp(self):
        h = self.home()
        for rel in (".codex/auth.json", ".pi/agent/auth.json", ".omp/agent/agent.db"):
            (h / rel).parent.mkdir(parents=True, exist_ok=True)
            (h / rel).write_text(json.dumps({k: SECRET for k in TOKEN_KEYS}), encoding="utf-8")
        gs = self.groups(h, which=lambda c: f"/bin/{c}")
        for cli in ("codex", "pi", "omp"):
            self.assertEqual(gs[cli]["accounts"][0]["state"], "active", cli)
        self.assertEqual(gs["claude"]["accounts"][0]["state"], "login")  # no email in ~/.claude.json
        self.assertEqual(gs["grok"]["accounts"][0]["state"], "login")

    def test_cpa_is_only_counted_and_never_opened(self):
        h = self.home()
        self.cpa(h)
        orig = Path.read_text

        def guard(p, *a, **k):
            self.assertNotIn(".json", Path(p).name if "cli-proxy-api" in str(p) else "", f"opened {p}")
            return orig(p, *a, **k)

        with mock.patch.object(Path, "read_text", guard):
            gs = self.groups(h)
        self.assertEqual(gs["claude"]["also"], {"name": "CLIProxyAPI", "accounts": 5})
        self.assertNotIn("also", gs["codex"])
        self.assertEqual(ob.cpa_count(self.home()), 0)
        # every CLIProxyAPI login is a row, from its file name only: read-only, no folder, no usage
        cpa = [a for a in gs["claude"]["accounts"] if a.get("source") == "cpa"]
        self.assertEqual([(a["id"], a["email"], a["state"], a["dir"], a["usage"]) for a in cpa],
                         [(f"cpa:{i + 1}", f"a{i}@example.com", "ready", None, None) for i in range(5)])
        self.assertEqual(gs["claude"]["active"], "default")

    def test_cpa_logins_join_the_claude_rows_by_email_from_real_file_names(self):
        h = self.home()
        root = h / ".cli-proxy-api"
        root.mkdir()
        (root / "config.yaml").write_text('oauth:\n  auth-dir: "~/.cli-proxy-api"\n', encoding="utf-8")
        for name in ("claude-2065f4ca-one@example.net.json", "claude-5012cc0d-Owner@Example.com.json",
                     "claude-a0538558-me@example.com.json", "claude-nomail.json", "codex-x@example.com.json",
                     "claude-x.json.bak"):
            (root / name).write_text(json.dumps({k: SECRET for k in TOKEN_KEYS}), encoding="utf-8")
        (h / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "owner@example.com"}}), encoding="utf-8")
        claude = self.groups(h)["claude"]
        rows = [(a["id"], a["email"], a.get("source"), a.get("in_cpa")) for a in claude["accounts"]]
        # Claude Code's own login is one of CLIProxyAPI's (case-insensitive): marked, not listed twice
        self.assertEqual(rows, [("default", "owner@example.com", None, True), ("cpa:1", "one@example.net", "cpa", None),
                                ("cpa:3", "me@example.com", "cpa", None), ("cpa:4", "", "cpa", None)])
        self.assertEqual(claude["also"], {"name": "CLIProxyAPI", "accounts": 4})
        self.assertEqual(ob.cpa_email("claude-89345c0d-demo2@example.com.json"), "demo2@example.com")
        self.assertEqual(ob.cpa_email("claude-demo2@example.com.json"), "demo2@example.com")
        self.assertEqual(ob.cpa_email("claude-../../x@y.z.json"), "")
        # a CLIProxyAPI login can never be made the account new sessions use (no folder under ~/.omher)
        with self.assertRaises(ob.BridgeError):
            ob.set_active_account("claude", "cpa:1", h)

    def test_the_claude_meter_lists_every_login_with_only_its_own_record(self):
        h = self.home()
        self.cpa(h, n=3)
        (h / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "a0@example.com"}}), encoding="utf-8")
        (h / ".claude/projects/-w").mkdir(parents=True)
        (h / ".claude/projects/-w/s.jsonl").write_text(CLAUDE_LINE + "\n", encoding="utf-8")
        orig = Path.read_text

        def guard(p, *a, **k):
            self.assertFalse("cli-proxy-api" in str(p) and Path(p).suffix == ".json", f"opened {p}")
            return orig(p, *a, **k)

        with mock.patch.object(Path, "read_text", guard):
            p = {x["id"]: x for x in ob.read_usage(h, now=1794200000.0, which=lambda _: None)["providers"]}["claude"]
        self.assertEqual(p["state"], "limited")
        self.assertEqual(p["accounts"], [
            {"email": "a0@example.com", "label": "", "source": "cli", "in_cpa": True, "state": "limited",
             "resets_at": 1794211200.0},
            {"email": "a1@example.com", "label": "", "source": "cpa", "in_cpa": False, "state": "no_record"},
            {"email": "a2@example.com", "label": "", "source": "cpa", "in_cpa": False, "state": "no_record"}])
        self.assert_no_token(p)
        # CLIProxyAPI logins alone (Claude Code not on PATH, no record) still give a Claude meter, with no number
        h2 = self.home()
        self.cpa(h2, n=2)
        p2 = ob.read_usage(h2, now=1.0, which=lambda _: None)["providers"]
        self.assertEqual([(x["id"], x["state"], x["windows"], len(x["accounts"])) for x in p2], [("claude", "connected", [], 2)])
        # one login: no list (the meter is the login); no CLIProxyAPI, nothing on PATH: no meter at all
        h3 = self.home()
        self.cpa(h3, n=1)
        self.assertNotIn("accounts", ob.read_usage(h3, now=1.0, which=lambda c: f"/bin/{c}")["providers"][0])
        self.assertEqual(ob.read_usage(self.home(), now=1.0, which=lambda _: None), {"providers": [], "api_providers": []})

    def test_fuzzed_token_keys_never_reach_any_payload(self):
        import random
        rnd = random.Random(7)
        for _ in range(20):
            h = self.home()
            self.cpa(h, n=2)
            for cli in ob.ACCOUNT_CLIS:
                folder = h / ".omher/accounts" / cli / "work"
                folder.mkdir(parents=True)
                junk = {rnd.choice(TOKEN_KEYS): SECRET for _ in range(3)}
                junk["label"] = rnd.choice(["Work", {"access_token": SECRET}, 7, None])
                (folder / "account.json").write_text(json.dumps(junk), encoding="utf-8")
                (folder / "auth.json").write_text(json.dumps({k: SECRET for k in TOKEN_KEYS}), encoding="utf-8")
                (folder / ".claude.json").write_text(json.dumps({"oauthAccount": rnd.choice([
                    {"emailAddress": "w@example.com"}, {"emailAddress": {"id_token": SECRET}}, SECRET]),
                    "primaryApiKey": SECRET}), encoding="utf-8")
            (h / ".omher/accounts/labels.json").write_text(json.dumps({"claude": {"refresh_token": SECRET}}),
                                                           encoding="utf-8")
            self.groups(h, which=lambda c: f"/bin/{c}")

    def test_add_label_activate_remove(self):
        h = self.home()
        which = lambda c: "/bin/codex" if c == "codex" else None  # noqa: E731
        a = ob.add_account("codex", "Work", h)
        self.assertEqual(a, {"id": "work", "dir": str(h / ".omher/accounts/codex/work")})
        if os.name != "nt":  # Windows has no POSIX mode bits: stat() reports 0o777 whatever mkdir asked for
            self.assertEqual(oct((h / ".omher/accounts/codex/work").stat().st_mode & 0o777), "0o700")
        self.assertEqual(ob.add_account("codex", "", h)["id"], "account-2")
        with self.assertRaises(ob.BridgeError):
            ob.add_account("codex", "Work", h)
        with self.assertRaises(ob.BridgeError):
            ob.add_account("bash", "x", h)
        g = self.groups(h, which)["codex"]
        self.assertEqual([(x["id"], x["state"], x["label"]) for x in g["accounts"]],
                         [("default", "login", ""), ("account-2", "login", ""), ("work", "login", "Work")])
        (h / ".omher/accounts/codex/work/auth.json").write_text("{}", encoding="utf-8")
        ob.set_active_account("codex", "work", h)
        self.assertEqual(json.loads((h / ".omher/accounts/active.json").read_text()), {"codex": "work"})
        ob.label_account("codex", "work", "  Side   job ", h)
        ob.label_account("codex", "default", "Personal", h)
        g = self.groups(h, which)["codex"]
        self.assertEqual(g["active"], "work")
        self.assertEqual([(x["id"], x["state"], x["label"]) for x in g["accounts"]],
                         [("default", "login", "Personal"), ("account-2", "login", ""), ("work", "active", "Side job")])
        ob.label_account("codex", "default", "", h)
        self.assertEqual(json.loads((h / ".omher/accounts/labels.json").read_text()), {})
        ob.remove_account("codex", "work", h)
        self.assertFalse((h / ".omher/accounts/codex/work").exists())
        self.assertEqual(json.loads((h / ".omher/accounts/active.json").read_text()), {})

    def test_discard_removes_only_an_empty_sign_in(self):
        h = self.home()
        ob.add_account("claude", "Two", h)
        ob.remove_account("claude", "two", h, only_if_empty=True)  # cancelled: nobody signed in
        self.assertFalse((h / ".omher/accounts/claude/two").exists())
        ob.add_account("claude", "Two", h)
        (h / ".omher/accounts/claude/two/.claude.json").write_text(
            json.dumps({"oauthAccount": {"emailAddress": "two@example.com"}}), encoding="utf-8")
        with self.assertRaises(ob.BridgeError) as e:
            ob.remove_account("claude", "two", h, only_if_empty=True)
        self.assertEqual(e.exception.code, "signed_in")
        self.assertTrue((h / ".omher/accounts/claude/two").is_dir())

    def test_remove_refuses_any_other_path(self):
        h = self.home()
        keep = h / "keep"
        keep.mkdir()
        (h / ".omher/accounts/claude").mkdir(parents=True)
        if CAN_SYMLINK:
            (h / ".omher/accounts/claude/link").symlink_to(keep)
        for cli, aid in (("claude", "../../keep"), ("claude", ".."), ("claude", "/tmp"), ("claude", "default"),
                         ("claude", "a/b"), ("claude", ""), ("bash", "x"), ("claude", None), ("claude", "link")):
            with self.assertRaises(ob.BridgeError, msg=(cli, aid)):
                ob.remove_account(cli, aid, h)
            with self.assertRaises(ob.BridgeError, msg=(cli, aid)):
                ob.remove_account(cli, aid, h, only_if_empty=True)
        self.assertTrue(keep.is_dir())
        for aid in ("nope", "../x", "link"):
            with self.assertRaises(ob.BridgeError):
                ob.label_account("claude", aid, "x", h)
        with self.assertRaises(ob.BridgeError):
            ob.set_active_account("claude", "nope", h)

    def test_claude_account_email_and_limited_state_from_its_own_folder(self):
        h = self.home()
        ob.add_account("claude", "Two", h)
        folder = h / ".omher/accounts/claude/two"
        (folder / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "two@example.com"}}))
        (folder / "projects/-w").mkdir(parents=True)
        (folder / "projects/-w/s.jsonl").write_text(CLAUDE_LINE + "\n", encoding="utf-8")
        two = self.groups(h, now=1794200000.0)["claude"]["accounts"][1]
        self.assertEqual((two["email"], two["state"], two["label"]), ("two@example.com", "limited", "Two"))
        self.assertIsNotNone(two["resets_at"])

    def test_two_pages_that_auto_switch_at_once_switch_once(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": tmp, "USERPROFILE": tmp}):
            root = ob.omher_accounts_root()
            for one in ("a", "b", "c"):
                (root / "claude" / one).mkdir(parents=True)
            clock, sent = [100.0], []
            bridge = ob.Bridge(token=TOKEN, hermes_home=Path(tmp) / "hermes")
            bridge.clock = lambda: clock[0]

            async def emit(event, bot, **fields):
                sent.append((event, fields))
            bridge.emit = emit

            async def switch(account, **p):
                try:
                    reply = await bridge.op_accounts_set_active({"cli": "claude", "account": account, **p})
                except ob.BridgeError as e:
                    return e.code
                await reply.after()
                return ob._read_active(root)["claude"]

            async def go():
                self.assertEqual(await switch("a"), "a")
                self.assertEqual(await asyncio.gather(switch("b", auto=True), switch("c", auto=True)), ["b", "switched"])
                clock[0] += ob.AUTO_SWITCH_GAP - 1
                self.assertEqual(await switch("c", auto=True), "switched")
                self.assertEqual(await switch("a"), "a")  # the person is never held
                clock[0] += 1
                self.assertEqual(await switch("a", auto=True), "switched")  # a page that read before it was changed
                self.assertEqual(await switch("nope", auto=True), "not_found")
                self.assertEqual(await switch("c", auto=True), "c")  # a refused one holds nothing
            asyncio.run(go())
            self.assertEqual(sent, [("accounts.update", f) for f in ({}, {"auto": True}, {}, {"auto": True})])

    def test_ops_are_registered_and_accounts_code_runs_no_program_or_http(self):
        bridge = ob.Bridge(token=TOKEN, hermes_home=Path(tempfile.gettempdir()))
        for op in ("accounts.list", "accounts.add", "accounts.remove", "accounts.set_active", "accounts.label",
                   "accounts.discard"):
            self.assertIn(op, bridge.ops)
        self.assertNotIn("accounts.cpa_action", bridge.ops)
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        body = src[src.index("# ---------------------------------------------------------------- accounts"):
                   src.index("# ---------------------------------------------------------------- transcript helpers")]
        for bad in ("subprocess", "urllib", "http.client", ".send(", "sendall", "keyring", "os.environ[", "socket"):
            self.assertNotIn(bad, body, bad)


class VersionTest(unittest.TestCase):
    def test_the_bridge_reports_the_app_version(self):
        # hello's version is the app's: a release bump that misses the bridge fails here
        app = json.loads((HERE.parent.parent / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(ob.VERSION, app["version"])


STUB_HERMES = r"""#!/bin/sh
# omher test stub for `hermes`: records its argv, then answers like Hermes' restart does in $STUB_MODE.
printf '%s\n' "$@" > "$STUB_LOG"
printf 'HERMES_HOME=%s GW=%s\n' "$HERMES_HOME" "${_HERMES_GATEWAY:-}" >> "$STUB_LOG"
case "$STUB_MODE" in
  ok) echo "Profile '$2' restarted by the host gateway."; exit 0 ;;
  refused)
    for a in "$@"; do [ "$a" = "--yes" ] && { echo "⚠ --yes: restart proceeds: 2 live session(s) would be interrupted."; exit 0; }; done
    echo "✗ Refusing to restart the gateway: 3 live session(s) would be interrupted."
    echo "  • chat turn agent:kami:slack:dm:U1 pid 4242, running 3m [model claude-opus-5-5, tool terminal]"
    echo "  • cron job a1b2 (PR digest) in-process, running 40s"
    echo "  • chat turn agent:main:discord:group:C9 pid 4242, running 12s"
    echo "  Let them finish, or interrupt them deliberately:"
    echo "    hermes -p $2 gateway restart --yes   # interrupts 2 live session(s)"
    exit 1 ;;
  unconfirmed) echo "Profile '$2' restart was not confirmed: host control socket did not answer."; exit 0 ;;
  *) echo "Starting gateway..."; echo "✗ Gateway service restart failed."; echo "  Fix the service, then retry"; exit 1 ;;
esac
"""


class RestartArgv(unittest.TestCase):
    """Rule 29: the restart is Hermes' own command with a fixed argv; the bot is one checked element."""

    def test_fixed_argv_and_yes_only_when_asked(self):
        self.assertEqual(ob.restart_argv("/h/hermes", "kami", False), ["/h/hermes", "-p", "kami", "gateway", "restart", "--detach"])
        self.assertEqual(ob.restart_argv("/h/hermes", "kami", True)[-1], "--yes")
        self.assertNotIn("--yes", ob.restart_argv("/h/hermes", "kami", "true"))  # only the boolean True
        self.assertEqual(ob.restart_argv("/h/hermes", "default", False)[2], "default")

    def test_names_hermes_would_refuse_are_refused_here(self):
        for bad in ("Kami", "-p", "--all", "a b", "kami;rm -rf ~", "../x", "", "x" * 65, "kami\n", None, 3):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ob.restart_argv("/h/hermes", bad, False)

    def test_outcomes_read_from_hermes_text(self):
        self.assertEqual(ob.restart_outcome(0, "Profile 'kami' restarted by the host gateway.\n"), {"outcome": "ok"})
        r = ob.restart_outcome(1, "\x1b[31m✗ Refusing to restart the gateway: 1 live session(s) would be interrupted.\x1b[0m\n"
                                  "  • chat turn s1 pid 9, running 2m\n  Let them finish, or interrupt them deliberately:\n")
        self.assertEqual(r, {"outcome": "refused", "work": [{"kind": "chat", "name": None, "secs": 120, "bot": None}]})
        # every shape Hermes' describe_active_work_unit prints, read without ids, pids or brackets
        for line, want in (
            ("chat turn agent:kami:slack:dm:U1 pid 4242, running 3m05s [model claude-opus-5-5, tool terminal]", ("chat", None, 185, "kami")),
            ("chat turn agent:main:discord:group:C9, running 1m", ("chat", None, 60, "default")),
            ("chat turn agent:main~:x pid 1, running 1s", ("chat", None, 1, "main")),
            ("cron job a1b2 (PR digest) in-process, running 40s", ("cron", "PR digest", 40, "friren")),
            ("cron job zz9 in external worker pid 77, running 1m00s", ("cron", None, 60, None)),
            ("background delegation d9 pid 5, running 12s [fix the flaky test]", ("task", None, 12, None)),
            ("tui run 20261112_1, running 2m", ("run", "tui", 120, None)),
            ("webhook run agent:kami:hook:x pid 3, running 5s", ("run", "webhook", 5, "kami")),
            ("something new from Hermes, running 7s", ("work", None, 7, None)),
            # a shape Hermes adds later still says whose it is when it names the session; never from a word inside one
            ("drain wait for agent:main:telegram:dm:9, running 2m", ("work", None, 120, "default")),
            ("note xagent:kami:y", ("work", None, None, None)),
            ("??", ("work", None, None, None)),
        ):
            u = ob.work_unit(line, {"a1b2": "friren"})
            self.assertEqual((u["kind"], u["name"], u["secs"], u["bot"]), want, line)
        r = ob.restart_outcome(0, "Profile 'kami' restart was not confirmed: host operation is still pending.\n")
        self.assertEqual(r["outcome"], "failed")
        self.assertIn("not confirmed", r["line"])
        self.assertEqual(ob.restart_outcome(None, "")["outcome"], "failed")
        self.assertEqual(ob.restart_outcome(78, "✗ The host gateway already serves profile 'kami'.\n  more\n")["line"],
                         "The host gateway already serves profile 'kami'.")

    def test_which_gateway_serves_a_bot_and_who_goes_down_with_it(self):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            (home / "config.yaml").write_text("model: m\n")
            for n, cfg in (("kami", ""), ("solo", "gateway:\n  standalone: true\n"), ("parked", ""), ("friren", ""), ("own", "")):
                (home / "profiles" / n).mkdir(parents=True)
                (home / "profiles" / n / "config.yaml").write_text("model: m\n" + cfg)
            (home / "profiles" / "parked" / "gateway.parked").write_text("")
            own = home / "profiles" / "own"
            # a live gateway of its own, as Hermes' gateway.status.live_gateway_pid_for_home proves it
            with mock.patch.object(ob, "_hermes_gateway_pid", side_effect=lambda h: 4242 if Path(h) == own else None):
                self.assertEqual([ob.gateway_of(home, n) for n in ("kami", "solo", "default", "own", "ghost")],
                                 ["default", "solo", "default", "own", "default"])
                self.assertEqual([o["name"] for o in ob.gateway_bots(home, "default")], ["default", "friren", "kami"])
                self.assertEqual([o["name"] for o in ob.gateway_bots(home, "solo")], ["solo"])
            # a live host's own record of what it serves wins over the reading of configs
            with mock.patch.object(ob, "_hermes_served", return_value=["default", "kami"]):
                self.assertEqual([o["name"] for o in ob.gateway_bots(home, "default")], ["default", "kami"])
            # never `-p <served bot>`: that would be one profile's unserve/serve inside the host
            self.assertEqual(ob.restart_argv("/h/hermes", ob.gateway_of(home, "kami"), False)[2], "default")

    def test_plugin_load_follows_hermes_answer(self):
        self.assertEqual(ob.plugin_load({"restart_required": False, "gateway_reloaded": True}), "live")
        self.assertEqual(ob.plugin_load({"restart_required": True, "gateway_reloaded": False}), "reload")
        self.assertEqual(ob.plugin_load({"restart_required": True, "gateway_reloaded": True,
                                         "activation": {"missing_dependencies": ["numpy"], "missing_in": ["gateway"]}}), "restart")
        self.assertEqual(ob.plugin_load({"restart_required": True, "gateway_reloaded": True,
                                         "activation": {"missing_dependencies": ["numpy"], "missing_in": ["backend"]}}), "live")


@unittest.skipIf(os.name == "nt", "the stub `hermes` is a POSIX shell script")
class RestartThroughStubHermes(BridgeCase):
    """The real `bots.restart` op against a stub `hermes` on a scratch PATH: ok, refused with live work (then
    "Restart anyway"), failed. Never a real Hermes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        stub = d / "hermes"
        stub.write_text(STUB_HERMES)
        stub.chmod(0o755)
        self.log = d / "argv.txt"
        self.env = {"PATH": f"{d}{os.pathsep}/usr/bin{os.pathsep}/bin", "STUB_LOG": str(self.log),
                    "_HERMES_GATEWAY": "1"}

    def argv(self) -> list[str]:
        return self.log.read_text().splitlines()

    async def restart(self, s, mode, **params):
        with mock.patch.dict(os.environ, {**self.env, "STUB_MODE": mode}):
            return await s.req("bots.restart", **params)

    async def test_ok_restarts_the_host_gateway_and_reattaches_every_bot_on_it(self):
        with mock.patch.object(ob, "RESTART_POLL", 0.01):
            async with self.kami_chat(Env(("kami", "friren"))) as (env, s):
                r = await self.restart(s, "ok", bot="kami")
                self.assertEqual(r["result"], {"outcome": "ok", "bots": ["default", "friren", "kami"]})
                argv = self.argv()
                # kami is served by the host: the host gateway's process restarts, never `-p kami` (unserve/serve)
                self.assertEqual(argv[:5], ["-p", "default", "gateway", "restart", "--detach"])  # the stub logs "$@"
                self.assertEqual(len(argv), 6)  # no --yes on the first press
                self.assertEqual(argv[5], f"HERMES_HOME={env.home} GW=")  # Hermes root, no gateway marker
                await s.until(lambda ev: {e["bot"] for e in ev if e["event"] == "bot.restarted"} >= {"default", "friren", "kami"})
                done = sorted(e["bot"] for e in s.events if e["event"] == "bot.restarted" and e["ok"])
                self.assertEqual(done, ["default", "friren", "kami"])
                self.assertEqual(env.connects.count("kami"), 2)  # the old connection dropped, a new one attached

    async def test_a_sticky_active_profile_never_changes_which_gateway_restarts(self):
        # Without -p Hermes follows `<root>/active_profile` (hermes_cli/main.py:525-536); omher names the profile on
        # every call, so a sticky non-default profile cannot turn the host's restart into kami's unserve/serve.
        with mock.patch.object(ob, "RESTART_POLL", 0.01):
            async with Env(("kami", "friren")) as env:
                (env.home / "active_profile").write_text("kami\n")
                s = await self.open(env)
                for bot in ("friren", "default"):
                    r = await self.restart(s, "ok", bot=bot)
                    self.assertEqual(r["result"]["outcome"], "ok")
                    self.assertEqual(self.argv()[:2], ["-p", "default"], bot)
                    await s.until(lambda ev: sum(e["event"] == "bot.restarted" for e in ev) >= 3)
                    s.events.clear()

    async def test_a_standalone_bot_restarts_its_own_gateway_alone(self):
        with mock.patch.object(ob, "RESTART_POLL", 0.01):
            async with Env(("kami", "solo")) as env:
                (env.home / "profiles" / "solo" / "config.yaml").write_text("model: m\ngateway:\n  standalone: true\n")
                s = await self.open(env)
                r = await self.restart(s, "ok", bot="solo")
                self.assertEqual(r["result"], {"outcome": "ok", "bots": ["solo"]})
                self.assertEqual(self.argv()[:5], ["-p", "solo", "gateway", "restart", "--detach"])
                r = await s.req("bots.restart_scope", bot="solo")
                self.assertEqual(r["result"], {"gateway": "solo", "bots": [{"name": "solo", "display_name": "Solo"}]})

    async def test_refused_names_the_live_work_then_restart_anyway_adds_yes(self):
        async with Env(("kami", "friren")) as env:
            (env.home / "profiles" / "friren" / "cron").mkdir()
            (env.home / "profiles" / "friren" / "cron" / "jobs.json").write_text('{"jobs": [{"id": "a1b2", "name": "PR digest"}]}')
            s = await self.open(env)
            r = await s.req("bots.restart", bot="kami", interrupt=True)
            self.assertEqual(r["error"]["code"], "bad_request")  # --yes never comes first
            r = await self.restart(s, "refused", bot="kami")
            self.assertEqual(r["result"]["outcome"], "refused")
            # each line says whose it is: a chat by its session key, a cron run by the jobs.json that holds it
            self.assertEqual(r["result"]["work"], [
                {"kind": "chat", "name": None, "secs": 180, "bot": "kami"},
                {"kind": "cron", "name": "PR digest", "secs": 40, "bot": "friren"},
                {"kind": "chat", "name": None, "secs": 12, "bot": "default"}])
            self.assertNotIn("lines", r["result"])
            self.assertNotIn("--yes", self.argv())
            with mock.patch.object(ob, "RESTART_POLL", 0.01):
                r = await self.restart(s, "refused", bot="kami", interrupt=True)
            self.assertEqual(r["result"]["outcome"], "ok")
            self.assertEqual(self.argv()[5], "--yes")
            r = await s.req("bots.restart", bot="kami", interrupt=True)
            self.assertEqual(r["error"]["code"], "bad_request")  # one refusal, one "anyway"

    async def test_failed_shows_hermes_last_line(self):
        async with self.connected(Env(("kami",))) as (env, s):
            r = await self.restart(s, "broken", bot="kami")
            self.assertEqual(r["result"], {"outcome": "failed", "line": "Gateway service restart failed."})
            r = await self.restart(s, "unconfirmed", bot="kami")
            self.assertEqual(r["result"]["outcome"], "failed")
            self.assertEqual(env.connects, [])  # a failed restart attaches nothing

    async def test_only_known_bots_and_the_default_names_who_goes_down(self):
        async with self.connected(Env(("kami", "friren"))) as (env, s):
            self.assertEqual((await self.restart(s, "ok", bot="ghost"))["error"]["code"], "unknown_bot")
            self.assertFalse(self.log.exists())
            r = await s.req("bots.restart_scope", bot="default")
            self.assertEqual(r["result"]["gateway"], "default")
            self.assertEqual([o["name"] for o in r["result"]["bots"]], ["default", "friren", "kami"])
            r = await s.req("bots.restart_scope", bot="kami")  # a served bot: the same host, the same bots
            self.assertEqual((r["result"]["gateway"], [o["name"] for o in r["result"]["bots"]]), ("default", ["default", "friren", "kami"]))


class PluginReload(BridgeCase):
    async def test_reload_reports_live_restart_or_failed(self):
        answers = {"live": {"reloaded": True, "activations": [{"name": "omh", "key": "omh"}]},
                   "deps": {"reloaded": True, "activations": [{"name": "omh", "key": "omh", "missing_dependencies": ["numpy"]}]},
                   "none": None, "refused": {"reloaded": False, "error": "home is not served by this gateway"}}
        async with self.connected(Env(("kami",))) as (env, s):
            for case, want in (("live", "live"), ("deps", "restart"), ("none", "failed"), ("refused", "failed")):
                with mock.patch.object(ob, "reload_plugins", return_value=answers[case]) as rp:
                    r = (await s.req("plugins.reload", bot="kami", name="omh"))["result"]
                self.assertEqual(r["load"], want, case)
                rp.assert_called_once_with(env.home / "profiles" / "kami", env.home)
            self.assertEqual(env.connects, [])  # a reload never attaches or restarts


class Peers(BridgeCase):
    """BOUNDARY rule 31: a second, real bridge on loopback stands in for the other computer's (its gateway is a
    FakeClient). The local bridge attaches it, lists its bots as `<peer>:<name>`, forwards bot-scoped ops with the
    bare name, passes its events back under the namespaced name and refuses what needs this computer."""

    PEER_TOKEN = "ab" * 16

    async def _two(self, stack):
        local = await stack.enter_async_context(Env(("kami",)))
        remote = Env(("mini", "default-two"))
        remote.bridge = ob.Bridge(token=self.PEER_TOKEN, hermes_home=remote.home, gateway_factory=remote.factory, poll_s=3600)
        await stack.enter_async_context(remote)
        url = f"ws://127.0.0.1:{remote.port}/?token={self.PEER_TOKEN}"
        return local, remote, url

    async def _attach(self, s, url, peer="mac"):
        r = await s.req("peers.attach", peer=peer, label="Mac mini", host="demo@host.example", url=url)
        self.assertTrue(r["ok"], r)
        return r["result"]

    async def test_attach_lists_the_peers_bots_namespaced_with_an_ssh_host(self):
        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            s = await self.open(local)
            probe = await s.req("peers.probe", url=url)
            self.assertTrue(probe["ok"], probe)
            self.assertEqual(sorted(b["name"] for b in probe["result"]["bots"]), ["default", "default-two", "mini"])
            self.assertEqual(remote.connects, [])  # a probe reads hello and bots.list only: no gateway attached
            got = await self._attach(s, url)
            self.assertEqual(sorted(b["name"] for b in got["bots"]), ["mac:default", "mac:default-two", "mac:mini"])
            await s.until(lambda ev: any(e["event"] == "bots.update" for e in ev))
            bots = (await s.req("bots.list"))["result"]["bots"]
            by = {b["name"]: b for b in bots}
            self.assertIn("kami", by)
            self.assertNotIn("host", by["kami"])  # a local bot has no host field
            self.assertEqual(by["mac:mini"]["host"], {"kind": "ssh", "peer": "mac", "label": "Mac mini", "host": "demo@host.example"})
            self.assertEqual(remote.connects, [])  # listing never starts a remote gateway

    async def test_bot_ops_are_forwarded_with_the_bare_name_and_events_come_back_namespaced(self):
        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            s = await self.open(local)
            await self._attach(s, url)
            r = await s.req("chat.open", bot="mac:mini")
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"]["session_id"], MAIN_RUNTIME)
            self.assertEqual(remote.connects, ["mini"])
            self.assertEqual(local.connects, [])  # nothing local attached for a remote bot
            r = await s.req("chat.send", bot="mac:mini", text="hi there")
            self.assertTrue(r["ok"], r)
            sub = remote.clients["mini"].find("prompt.submit")
            self.assertEqual([x["text"] for x in sub], ["hi there"])
            c = remote.clients["mini"]
            c.push("message.start", {})
            c.push("message.delta", {"text": "hel"})
            c.push("message.complete", {"text": "hello", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            ev = [e for e in s.events if e["event"] in ("turn.start", "delta", "message", "turn.end")]
            self.assertEqual([e["event"] for e in ev], ["turn.start", "delta", "message", "turn.end"])
            self.assertTrue(all(e["bot"] == "mac:mini" for e in ev), ev)
            r = await s.req("models.options", bot="mac:mini")
            self.assertTrue(r["ok"], r)
            # a name the peer does not have, or a peer that is not attached
            self.assertEqual((await s.req("chat.open", bot="mac:ghost"))["error"]["code"], "unknown_bot")
            self.assertEqual((await s.req("chat.open", bot="nope:mini"))["error"]["code"], "unknown_bot")
            self.assertEqual((await s.req("chat.open", bot="mac:a:b"))["error"]["code"], "unknown_bot")

    async def test_a_peers_worktrees_come_without_the_repository_folder_beside_them(self):
        """`repoRoot` may name a tree that bot never worked in, and only this computer's shell takes it (rule 116)."""
        from contextlib import AsyncExitStack
        tree = {"path": "/w/app-fix", "branch": "fix", "head": "3f2c1a9e0", "repo": "app", "dirty": 0, "last": 1.0}
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            s = await self.open(local)
            await self._attach(s, url)
            with mock.patch.object(ob, "read_worktrees", lambda *a, **k: [{**tree, "repoRoot": "/w/app"}, dict(tree)]):
                here = (await s.req("panel.worktrees", bot="kami"))["result"]
                there = (await s.req("panel.worktrees", bot="mac:mini"))["result"]
            self.assertEqual(here, {"worktrees": [{**tree, "repoRoot": "/w/app"}, tree]})
            self.assertEqual(there, {"worktrees": [tree, tree]})
            # what a peer answers is another program's word: a shape this bridge does not know shows as no tree
            link = local.bridge.peers["mac"]
            for odd in ({"worktrees": ["/w/app", {**tree, "repoRoot": "/w/app"}]}, {"worktrees": {"repoRoot": "/w/app"}}, {}):
                with mock.patch.object(link, "call", mock.AsyncMock(return_value=odd)):
                    got = (await s.req("panel.worktrees", bot="mac:mini"))["result"]
                self.assertNotIn("repoRoot", json.dumps(got))
                self.assertIsInstance(got["worktrees"], list)

    async def test_ops_that_need_this_computer_are_refused_with_a_reason(self):
        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            s = await self.open(local)
            await self._attach(s, url)
            for op, extra in (("folder.open", {"cwd": "/tmp"}), ("folder.close", {"session": "f1"}),
                              ("bots.restart", {}), ("chat.send", {"text": "x", "session": "f1"})):
                r = await s.req(op, bot="mac:mini", **extra)
                self.assertFalse(r["ok"], op)
                self.assertEqual(r["error"]["code"], "remote_bot", op)
                self.assertIn("Mac mini", r["error"]["message"])
            scope = (await s.req("bots.restart_scope", bot="mac:mini"))["result"]
            self.assertEqual(scope["gateway"], "mac:mini")
            # ops that are not bot-scoped never reach the peer: usage and accounts are this computer's own
            for op in ("usage.read", "accounts.list", "cli.title", "runs.cli"):
                self.assertNotIn(op, ob.PEER_FORWARD)
            self.assertEqual(remote.connects, [])

    async def test_media_comes_as_bytes_over_the_link_and_is_marked_remote(self):
        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            prof = remote.home / "profiles" / "mini"
            pic = prof / "out.png"
            pic.write_bytes(b"\x89PNG-remote")
            import sqlite3
            con = sqlite3.connect(prof / "state.db")
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT)")
            con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT)")
            con.execute("INSERT INTO sessions VALUES ('main', 'tui', ?)", (ob.BOT_CHAT_TITLE,))
            con.execute("INSERT INTO messages (session_id, role, content) VALUES ('main', 'assistant', ?)", (f"MEDIA:{pic}",))
            con.commit()
            con.close()
            s = await self.open(local)
            await self._attach(s, url)
            r = await s.req("media.read", bot="mac:mini", path=str(pic))
            self.assertTrue(r["ok"], r)
            import base64
            self.assertEqual(base64.b64decode(r["result"]["data_base64"]), b"\x89PNG-remote")
            self.assertIs(r["result"]["remote"], True)  # the app must not open that path on this computer

    async def test_a_dropped_link_ends_the_live_turn_as_stopped_and_sends_nothing_again(self):
        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            s = await self.open(local)
            await self._attach(s, url)
            await s.req("chat.open", bot="mac:mini")
            await s.req("chat.send", bot="mac:mini", text="long job")
            remote.clients["mini"].push("message.start", {})
            await s.until(lambda ev: any(e["event"] == "turn.start" and e["bot"] == "mac:mini" for e in ev))
            await remote.bridge.close()  # the other computer's bridge goes away mid-turn
            await s.until(lambda ev: any(e["event"] == "turn.end" and e["bot"] == "mac:mini" for e in ev))
            end = [e for e in s.events if e["event"] == "turn.end" and e["bot"] == "mac:mini"]
            self.assertEqual(len(end), 1)
            self.assertEqual(end[0]["outcome"], "interrupted")
            self.assertIn("Mac mini", end[0]["error"])
            await s.until(lambda ev: any(e["event"] == "bot.status" and e["bot"] == "mac:mini" and e["status"] == "offline" for e in ev))
            self.assertEqual(len(remote.clients["mini"].find("prompt.submit")), 1)  # never resent
            bots = {b["name"]: b for b in (await s.req("bots.list"))["result"]["bots"]}
            self.assertEqual(bots["mac:mini"]["status"], "offline")
            self.assertFalse(bots["mac:mini"]["running"])
            r = await s.req("chat.send", bot="mac:mini", text="again")
            self.assertEqual(r["error"]["code"], "bot_offline")

    async def test_detach_drops_the_bots_and_bad_attach_args_are_refused(self):
        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            s = await self.open(local)
            for bad in ({"peer": "Bad", "label": "x", "host": "h", "url": url},
                        {"peer": "fold", "label": "x", "host": "h", "url": url},
                        {"peer": "mac", "label": "", "host": "h", "url": url},
                        {"peer": "mac", "label": "x", "host": "-oProxyCommand=x", "url": url},
                        {"peer": "mac", "label": "x", "host": "h", "url": "ws://10.0.0.1:1/?token=" + "a" * 32},
                        {"peer": "mac", "label": "x", "host": "h", "url": "wss://127.0.0.1:1/"}):
                r = await s.req("peers.attach", **bad)
                self.assertEqual(r["error"]["code"], "bad_request", bad)
            await self._attach(s, url)
            self.assertFalse([e for e in s.events if e["event"] == "bots.update" and "removed" in e])
            r = await s.req("peers.detach", peer="mac")
            self.assertTrue(r["ok"])
            # pages keep the open chat of a computer that is only not attached, and close a removed one's
            await s.until(lambda ev: any(e["event"] == "bots.update" and e.get("removed") == "mac" for e in ev))
            names = [b["name"] for b in (await s.req("bots.list"))["result"]["bots"]]
            self.assertEqual([n for n in names if ":" in n], [])
            self.assertIn("kami", names)
            dead = "ws://127.0.0.1:1/?token=" + "c" * 32
            r = await s.req("peers.attach", peer="mac", label="Mac mini", host="mini", url=dead)
            self.assertEqual(r["error"]["code"], "peer_unreachable")

    async def test_a_failed_attach_leaves_the_working_link(self):
        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            s = await self.open(local)
            await self._attach(s, url)
            link = local.bridge.peers["mac"]
            for port in (1, local.port):  # a closed port, and one that answers but refuses the token
                r = await s.req("peers.attach", peer="mac", label="Mac mini", host="mini",
                                url=f"ws://127.0.0.1:{port}/?token=" + "c" * 32)
                self.assertFalse(r["ok"], r)
            self.assertIs(local.bridge.peers["mac"], link)
            self.assertTrue((await s.req("chat.open", bot="mac:mini"))["ok"])
            await self._attach(s, url)  # a good one replaces it
            self.assertIsNot(local.bridge.peers["mac"], link)
            self.assertFalse(link.connected)
            self.assertTrue((await s.req("chat.open", bot="mac:mini"))["ok"])

    async def test_automations_of_a_peer_are_listed_under_its_namespace(self):
        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            local, remote, url = await self._two(stack)
            jobs = remote.home / "profiles" / "mini" / "cron"
            jobs.mkdir(parents=True)
            (jobs / "jobs.json").write_text(json.dumps({"jobs": [{"id": "j1", "name": "Nightly", "schedule": {"display": "every 1d"},
                                                                    "prompt": "x", "deliver": "bot-chat:mini", "enabled": True}]}))
            s = await self.open(local)
            await self._attach(s, url)
            autos = (await s.req("automations.list"))["result"]["automations"]
            mine = [a for a in autos if a["bot"].startswith("mac:")]
            self.assertEqual([(a["bot"], a["id"], a["deliver"]) for a in mine], [("mac:mini", "j1", "bot-chat:mac:mini")])


class PeerHint(BridgeCase):
    """A message asking to connect a bot on another computer gets one `[omher]` note so the bot answers with an
    `omher-peer` block; any other message is sent as typed, and the note never shows back as the person's words."""

    def test_which_messages_get_the_note(self):
        yes = ("맥미니 헤르메스 붙여줘", "ssh로 붙여줘", "connect the hermes on my mac mini over ssh",
               "add the bot on another computer", "リモートのHermesを接続して", "把另一台电脑的机器人连接上")
        no = ("오늘 날씨 알려줘", "sshd 설정 봐줘", "원격 서버 로그 봐줘", "ssh 키 만들어줘", "deploy to the server",
              "```omher-peer {\"host\": \"mini\"}``` 이거 맞아?")
        for t in yes:
            self.assertTrue(ob.peer_hint_wanted(t), t)
        for t in no:
            self.assertFalse(ob.peer_hint_wanted(t), t)

    async def test_the_note_rides_the_turn_and_is_stripped_on_read(self):
        async with self.kami_chat(Env()) as (env, s):
            await s.req("chat.send", bot="kami", text="맥미니 헤르메스 붙여줘")
            await s.req("chat.send", bot="kami", text="hello")
            sent = [x["text"] for x in env.clients["kami"].find("prompt.submit")]
            self.assertEqual(sent[0], "맥미니 헤르메스 붙여줘\n\n" + ob.PEER_HINT)
            self.assertEqual(sent[1], "hello")
            self.assertIn("```omher-peer", ob.PEER_HINT)
            rows = ob.chat_messages([{"role": "user", "text": sent[0], "row_id": 9}])
            self.assertEqual(rows[0]["text"], "맥미니 헤르메스 붙여줘")


class TermLinkStatus(BridgeCase):
    """A main-chat message holding an omher terminal link gets that terminal's status (from the file omher keeps,
    `~/.omher/terminals/<id>.json`) as one `[omher]` block; a link to a terminal not here says so; the block never
    shows back as the person's words; only that file is read, never through a link."""

    LID = "abcdefgh23"
    STATUS = {"link": "omher://terminal/abcdefgh23", "title": "checkout build", "agent": "claude",
              "folder": "~/code/web-app", "state": "waiting", "started": 1700000000,
              "last_line": "All 42 tests passed", "updated_at": 1700000100}

    def _omher(self) -> Path:
        d = Path(tempfile.mkdtemp())
        (d / "terminals").mkdir()
        (d / "terminals" / f"{self.LID}.json").write_text(json.dumps(self.STATUS), encoding="utf-8")
        return d

    def test_the_block_names_the_terminal_and_one_not_here(self):
        home = self._omher()
        blocks = ob.term_link_blocks(f"look at omher://terminal/{self.LID} and omher://terminal/zzzzzzzzzz", home)
        self.assertEqual(blocks.split("\n"), [
            f'[omher] Terminal omher://terminal/{self.LID}: "checkout build"; CLI claude; folder ~/code/web-app; '
            f"state waiting; last line: All 42 tests passed. {ob.TERM_LINK_TAIL}",
            "[omher] Terminal omher://terminal/zzzzzzzzzz: not open on this computer.",
        ])
        self.assertEqual(ob.term_link_blocks("no link here, omher://terminal/ABCDEFGH23 or xomher://terminal/abcdefgh23", home), "")
        many = " ".join(f"omher://terminal/{c * 10}" for c in "abcde")
        self.assertEqual(len(ob.term_link_blocks(many, home).split("\n")), ob.TERM_LINK_MAX)

    def test_a_waiting_terminal_says_what_it_waits_for(self):
        block = ob.term_link_block(self.LID, dict(self.STATUS, wait="permission"))
        self.assertIn("state waiting for an approval; last line", block)
        self.assertIn("state waiting for an answer;", ob.term_link_block(self.LID, dict(self.STATUS, wait="question")))
        # any other word, or a wait on a state that is not waiting, adds nothing
        self.assertIn("state waiting; last line", ob.term_link_block(self.LID, dict(self.STATUS, wait="rm -rf /")))
        self.assertNotIn(" for an", ob.term_link_block(self.LID, dict(self.STATUS, state="working", wait="permission")))

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_a_linked_or_oversized_status_file_is_not_read(self):
        home = self._omher()
        f = home / "terminals" / f"{self.LID}.json"
        outside = home / "outside.json"
        f.rename(outside)
        os.symlink(outside, f)
        self.assertIsNone(ob.read_term_status(home, self.LID))
        f.unlink()
        f.write_text("x" * (17 * 1024), encoding="utf-8")
        self.assertIsNone(ob.read_term_status(home, self.LID))
        self.assertIsNone(ob.read_term_status(home, "../../etc"))

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_a_linked_status_file_is_refused_where_os_has_no_o_nofollow(self):
        """Windows has no O_NOFOLLOW, so the open alone would follow a link: the reader refuses it before opening."""
        home = self._omher()
        f = home / "terminals" / f"{self.LID}.json"
        outside = home / "outside.json"
        f.rename(outside)
        os.symlink(outside, f)
        saved = os.O_NOFOLLOW
        del os.O_NOFOLLOW
        try:
            self.assertIsNone(ob.read_term_status(home, self.LID))
        finally:
            os.O_NOFOLLOW = saved
        f.unlink()
        outside.rename(f)
        del os.O_NOFOLLOW
        try:
            self.assertEqual(ob.read_term_status(home, self.LID), self.STATUS)  # a plain file still reads
        finally:
            os.O_NOFOLLOW = saved

    async def test_the_block_rides_a_main_chat_turn_and_is_stripped_on_read(self):
        async with Env() as env:
            env.bridge.omher_home = self._omher()
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            typed = f"what is omher://terminal/{self.LID} doing?"
            await s.req("chat.send", bot="kami", text=typed)
            await s.req("chat.send", bot="kami", text="hello")
            sent = [x["text"] for x in env.clients["kami"].find("prompt.submit")]
            self.assertTrue(sent[0].startswith(typed + "\n\n[omher] Terminal omher://terminal/abcdefgh23: \"checkout build\""), sent[0])
            self.assertIn("last line: All 42 tests passed", sent[0])
            self.assertEqual(sent[1], "hello")
            rows = ob.chat_messages([{"role": "user", "text": sent[0], "row_id": 9}])
            self.assertEqual(rows[0]["text"], typed)


class TasksLinear(unittest.TestCase):
    """`tasks.linear`: the Tasks page's Linear source asks only whether the bot's config has an MCP server whose name
    has `linear` in it; the reader reads the names and that server's `enabled`, never a url, headers, env or auth."""

    def _dir(self, text: str) -> Path:
        d = Path(tempfile.mkdtemp())
        (d / "config.yaml").write_text(text, encoding="utf-8")
        return d

    def test_finds_a_linear_server_by_name_only(self):
        d = self._dir("mcp_servers:\n  notion:\n    url: https://mcp.notion.com/mcp\n  linear:\n    url: https://mcp.linear.app/sse\n"
                      "    headers:\n      Authorization: Bearer ***")
        self.assertEqual(ob.read_linear_mcp(d), {"configured": True, "server": "linear"})
        # a name with linear in it, whatever its url
        d = self._dir("mcp_servers:\n  linear-work:\n    url: https://mcp.example.com/sse\n")
        self.assertEqual(ob.read_linear_mcp(d), {"configured": True, "server": "linear-work"})
        # a Linear url under another name is not detected: the url is never read
        fake = "glpat-" + "X" * 24
        d = self._dir(f"mcp_servers:\n  work:\n    url: https://mcp.linear.app/sse?token={fake}\n    headers:\n      Authorization: {fake}\n")
        self.assertEqual(ob.read_linear_mcp(d), {"configured": False, "server": ""})

    def test_enabled_reads_as_the_config_loader_reads_it(self):
        # the event reader agrees with Hermes on `enabled` for every word: the YAML loader's value, then Hermes'
        # `_parse_boolish` (a bool or number as itself, true/1/yes/on and false/0/no/off in any case); any other value is
        # "?" (Hermes takes its default, on). Under Hermes' own hermes_yaml (ruamel) `y`/`n` are bools, under PyYAML strings
        def hermes(v):
            if isinstance(v, (bool, int, float)):
                return bool(v)
            w = str(v).strip().lower()
            return True if w in ("true", "1", "yes", "on") else False if w in ("false", "0", "no", "off") else "?"
        for word in ("true", "false", "yes", "no", "on", "off", "y", "Y", "n", "N", "Off", "NO", "maybe", "0", "1",
                     "'false'", "'1'", "FaLsE", "2", "0.0"):
            d = self._dir(f"mcp_servers:\n  linear:\n    enabled: {word}\n")
            loaded = ob._load_yaml(d / "config.yaml")["mcp_servers"]["linear"]["enabled"]
            ob._YAML_CACHE.clear()
            self.assertEqual(ob.mcp_server_names(d / "config.yaml")["linear"].get("enabled"), hermes(loaded), word)
            # the Linear source counts a server as on unless Hermes would read it as off
            self.assertEqual(ob.read_linear_mcp(d)["configured"], hermes(loaded) is not False, word)

    def test_reads_only_the_names_and_enabled(self):
        # the verifier's probe (V3 on PR #2908): every value read is recorded; only the Linear server's `enabled` may be
        touched = []

        class Spy(dict):
            def __getitem__(self, k):
                touched.append(k)
                return super().__getitem__(k)

            def get(self, k, default=None):
                touched.append(k)
                return super().get(k, default)

            def values(self):
                raise AssertionError("values() read")

            def items(self):
                raise AssertionError("items() read")

        fake = "glpat-" + "X" * 24
        work = Spy(url="https://mcp.linear.app/sse?token=" + fake, headers=Spy(Authorization=fake), enabled=True)
        lin = Spy(url="https://mcp.example.com/" + fake, env=Spy(LINEAR_API_KEY=fake), enabled=False)
        self.assertEqual(ob.linear_server(Spy(work=work)), {"configured": False, "server": ""})
        self.assertEqual(touched, [])
        self.assertEqual(ob.linear_server(Spy(work=work, my_linear=lin)), {"configured": False, "server": "my_linear"})
        self.assertEqual(touched, ["my_linear", "enabled"])

    def test_no_other_value_is_kept_or_cached(self):
        # the verifier's V5 probe (PR #2908): a fake credential under the Linear server must not be held by anything
        # the reader returns or caches; the config never reaches the shared YAML cache
        fake = "glpat-" + "X" * 24
        for name, url, want in (("linear-work", "https://example.org/sse", True), ("work", "https://mcp.linear.app/sse", False)):
            d = self._dir(f"model: x\nmcp_servers:\n  {name}:\n    url: {url}?token={fake}\n    headers:\n"
                          f"      Authorization: {fake}\n    env: [{fake}, {{K: {fake}}}]\n    enabled: true\n")
            ob._YAML_CACHE.clear()
            result = ob.read_linear_mcp(d)
            self.assertEqual(result, {"configured": want, "server": name if want else ""})
            self.assertNotIn(str(d / "config.yaml"), ob._YAML_CACHE)
            self.assertEqual(ob.mcp_server_names(d / "config.yaml"), {name: {"enabled": True}})
            for held in (result, ob._YAML_CACHE, ob.mcp_server_names(d / "config.yaml")):
                self.assertNotIn(fake, repr(held))

    def test_the_op_returns_caches_and_logs_no_other_value(self):
        # rule 33 as written (the verifier's V5 probe, PR #2908 verify9): fake values in headers, env and args. The
        # bot lookup parses the config whole for every op (`_load_yaml`, discover_bots); the Linear path adds nothing
        # to that cache, returns only the name and `enabled`, logs nothing, and only names / `enabled` leave its parser.
        import logging

        fake = "ghp_" + "Q7" * 18
        for name, enabled, want in (("linear-work", True, True), ("work", True, False), ("linear", False, False)):
            home = Path(tempfile.mkdtemp())
            (home / "config.yaml").write_text(ob._yaml_safe_dump({"mcp_servers": {name: {
                "enabled": enabled, "url": "https://example.org/sse", "headers": {"Authorization": fake},
                "env": {"API_TOKEN": fake}, "args": ["--token", fake]}}}), encoding="utf-8")
            bridge = ob.Bridge(token=TOKEN, hermes_home=home)
            ob._YAML_CACHE.clear()
            ob.discover_bots(home)
            before = repr(ob._YAML_CACHE)
            records: list[logging.LogRecord] = []

            class Keep(logging.Handler):
                def emit(self, record):
                    records.append(record)

            root, keep = logging.getLogger(), Keep(logging.DEBUG)
            level = root.level
            root.addHandler(keep)
            root.setLevel(logging.DEBUG)
            try:
                result = asyncio.run(bridge.op_tasks_linear({"bot": "default"}))
            finally:
                root.removeHandler(keep)
                root.setLevel(level)
            self.assertEqual(result, {"configured": want, "server": name if "linear" in name else ""})
            self.assertNotIn(fake, repr(result))
            self.assertEqual(repr(ob._YAML_CACHE), before)  # the Linear path stores nothing of its own
            self.assertEqual([r.getMessage() for r in records if fake in r.getMessage()], [])
            self.assertEqual(ob.mcp_server_names(home / "config.yaml"), {name: {"enabled": enabled}})

    def test_names_and_enabled_only(self):
        d = self._dir("mcp_servers:\n  notion: {url: x}\n  lin:\n    nested: {enabled: false}\n    enabled: off\n"
                      "  q:\n    enabled: 'false'\nskills:\n  mcp_servers: {linear: {}}\n")
        # a quoted 'false' is off too: Hermes' `_parse_boolish` reads the string "false" as off
        self.assertEqual(ob.mcp_server_names(d / "config.yaml"), {"notion": {}, "lin": {"enabled": False}, "q": {"enabled": False}})
        # a file that does not parse is None (the Apps page says "state unknown"); the Linear source reads it as off
        broken = self._dir("mcp_servers: {linear: {enabled: false}\n")
        self.assertIsNone(ob.mcp_server_names(broken / "config.yaml"))
        self.assertEqual(ob.read_linear_mcp(broken), {"configured": False, "server": ""})
        self.assertEqual(ob.mcp_server_names(broken / "missing.yaml"), {})

    def test_none_off_or_broken(self):
        for text in ("", "mcp_servers: []\n", "mcp_servers:\n  notion:\n    url: https://mcp.notion.com/mcp\n",
                     "mcp_servers:\n  issues:\n    url: https://mcp.linear.app/mcp\n", "model: x\n"):
            self.assertEqual(ob.read_linear_mcp(self._dir(text)), {"configured": False, "server": ""}, text)
        off = self._dir("mcp_servers:\n  linear:\n    url: https://mcp.linear.app/sse\n    enabled: false\n")
        self.assertEqual(ob.read_linear_mcp(off), {"configured": False, "server": "linear"})

    def test_is_an_op(self):
        self.assertIn("tasks.linear", ob.Bridge(token=TOKEN, hermes_home=Path(tempfile.gettempdir())).ops)
        self.assertIn("tasks.linear", ob.PEER_FORWARD)


def hermes_yaml_stand_in():
    """Hermes 0.22 and later's own `hermes_yaml`, as far as the bridge uses it: ruamel.yaml's safe loader in YAML 1.1
    mode, and its safe dumper. Those Hermes releases do not depend on PyYAML."""
    from io import StringIO

    from ruamel.yaml import YAML

    def safe_load(text):
        y = YAML(typ="safe", pure=True)
        y.version = (1, 1)
        return y.load(text)

    def safe_dump(data, *, sort_keys=True):
        y = YAML(typ="safe", pure=True)
        y.default_flow_style, y.allow_unicode, y.sort_base_mapping_type_on_output = False, True, sort_keys
        out = StringIO()
        y.dump(data, out)
        return out.getvalue()

    mod = types.ModuleType("hermes_yaml")
    mod.safe_load, mod.safe_dump = safe_load, safe_dump
    return mod


try:
    import ruamel.yaml  # noqa: F401
    HAVE_RUAMEL = True
except ImportError:
    HAVE_RUAMEL = False


class OnHermesYaml:
    """Run a reader's tests the way the bridge runs on Hermes 0.22 and later: `hermes_yaml` importable, `yaml` not.
    There `import yaml` failed and every config the bridge read answered `{}`: no bot's model, no oh-my-hermes skill
    folder, no Linear server."""

    def setUp(self):
        super().setUp()
        modules = mock.patch.dict(sys.modules, {"yaml": None, "hermes_yaml": hermes_yaml_stand_in()})
        modules.start()
        self.addCleanup(modules.stop)
        ob._YAML_CACHE.clear()
        self.addCleanup(ob._YAML_CACHE.clear)


@unittest.skipUnless(HAVE_RUAMEL, "ruamel.yaml (the YAML library of Hermes 0.22 and later) is not installed")
class DiscoveryOnHermesYaml(OnHermesYaml, Discovery):
    def test_pyyaml_is_not_imported(self):
        with self.assertRaises(ImportError):
            import yaml  # noqa: F401

    def test_skill_roots_and_yaml_1_1_values(self):
        with tempfile.TemporaryDirectory() as t:
            prof, omh = Path(t) / "kami", Path(t) / "omh-skills"
            omh.mkdir()
            prof.mkdir()
            (prof / "config.yaml").write_text(f"skills:\n  external_dirs:\n    - '{omh}'\nagent:\n  reasoning_effort: high\n"
                                              "model:\n  default: m\n  provider: p\nmcp_servers:\n  linear:\n"
                                              "    enabled: off\n", encoding="utf-8")
            self.assertEqual(ob.skill_roots(prof), [prof / "skills", omh])
            bot = ob.discover_bots(prof)[0]
            self.assertEqual((bot["model"], bot["provider"], bot["reasoning"]), ("m", "p", "high"))
            # Hermes' YAML 1.1 reads `off` as false, as PyYAML did
            self.assertIs(ob._load_yaml(prof / "config.yaml")["mcp_servers"]["linear"]["enabled"], False)

    def test_display_name_fallback_writes_with_the_same_library(self):
        with tempfile.TemporaryDirectory() as t:
            prof = Path(t)
            (prof / "profile.yaml").write_text("description: first\n", encoding="utf-8")
            with mock.patch.dict(sys.modules, {"hermes_cli.profiles": None}):  # Hermes' writer is not reachable
                ob.write_display_name(prof, "카미")
            self.assertEqual(ob._load_yaml(prof / "profile.yaml"), {"description": "first", "display_name": "카미"})


@unittest.skipUnless(HAVE_RUAMEL, "ruamel.yaml (the YAML library of Hermes 0.22 and later) is not installed")
class TasksLinearOnHermesYaml(OnHermesYaml, TasksLinear):
    pass


class OneMasker(unittest.TestCase):
    """The bridge's `mask_secrets` is omher's one masker: the same patterns as src/lib/secrets.json (the page and the
    desktop shell read that file)."""

    def test_same_patterns_as_the_shared_file(self):
        spec = json.loads((Path(ob.__file__).parent.parent / "src" / "lib" / "secrets.json").read_text(encoding="utf-8"))
        self.assertEqual((ob.SECRET_TOKENS, ob.SECRET_ASSIGNED, ob.SECRET_MASK), (spec["tokens"], spec["assigned"], spec["mask"]))
        self.assertEqual([list(e) for e in ob.SECRET_SPLIT], spec["split"])

    def test_the_shared_cases(self):
        # src/lib/secrets.cases.json: the same table the page (secrets.test.ts) and the shell (tasks.rs) run
        table = json.loads((Path(ob.__file__).parent.parent / "src" / "lib" / "secrets.cases.json").read_text(encoding="utf-8"))
        self.assertGreater(len(table["cases"]), 10)
        for text, want in table["cases"]:
            self.assertEqual(ob.mask_secrets(text), want, text)

    def test_a_token_broken_by_a_line_break(self):
        # the verifier's V4 (PR #2908): `ghp_XXXX` + newline + 32 X stayed visible
        self.assertEqual(ob.mask_secrets("before ghp_XXXX\n" + "X" * 32 + " after"), "before •••• after")
        self.assertEqual(ob.mask_secrets("ghp_" + "X" * 36 + "\nThe next line"), "••••\nThe next line")

    def test_masks_tokens_and_assigned_values(self):
        fake = "ghp_" + "X" * 36
        self.assertEqual(ob.mask_secrets(f"failure credential={fake}"), "failure credential=••••")
        self.assertEqual(ob.mask_secrets(f"example credential {fake}"), "example credential ••••")
        self.assertEqual(ob.mask_secrets("[d](https://e.com/?token=abc&x=1)"), "[d](https://e.com/?token=••••&x=1)")
        for plain in ("task-management works", "the token is in the vault", "password: see wiki"):
            self.assertEqual(ob.mask_secrets(plain), plain)

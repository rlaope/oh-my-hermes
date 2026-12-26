"""Phone remote-web guard: connections tagged `X-Omher-Client: phone` (added by `remote/server.mjs`)
may ask only for the ops `remote/phone-allow.json` names (`PHONE_OPS`), while desktop connections
remain unchanged."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
import test_peer_threads  # noqa: E402
from test_bridge import BridgeCase, Env, Session, connect  # noqa: E402


class _FakeHeaders:
    def __init__(self, pairs: list[tuple[str, str]]):
        self._pairs = [(k.lower(), v) for k, v in pairs]

    def get_all(self, name: str) -> list[str]:
        low = name.lower()
        return [v for k, v in self._pairs if k == low]

    def get(self, name: str, default: str = "") -> str:
        vals = self.get_all(name)
        return vals[0] if vals else default


class _FakeWs:
    def __init__(self, headers: list[tuple[str, str]] | None = None):
        self.request = SimpleNamespace(headers=_FakeHeaders(headers or []))
        self.sent: list[dict] = []

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))


class _BrokenHeaders:
    def get_all(self, _name: str):
        raise RuntimeError("corrupt headers")


class PhoneBridgeGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.bridge = ob.Bridge(token="test-token", hermes_home=Path(self._tmp.name), eager=False, brief_setup=False)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_phone_ops_are_the_allow_list_and_real_ops(self) -> None:
        allow = json.loads((HERE.parent.parent / "remote" / "phone-allow.json").read_text(encoding="utf-8"))
        self.assertEqual(self.bridge.PHONE_OPS, frozenset(n for g in allow["ops"] for n in g["names"]))
        self.assertEqual(self.bridge.PHONE_OPS - set(self.bridge.ops), frozenset())

    def test_phone_ws_refuses_every_other_op_and_runs_none(self) -> None:
        ws = _FakeWs([("X-Omher-Client", "phone")])
        ran: list[str] = []

        def spy(op):
            async def fn(_frame):
                ran.append(op)
                return {}
            return fn

        self.bridge.ops = {op: spy(op) for op in self.bridge.ops}
        others = sorted(set(self.bridge.ops) - self.bridge.PHONE_OPS)
        for named in ("term.git_status", "term_queue.add", "accounts.add", "panel.terminal", "files.read", "bots.delete",
                      "computer.grant", "device.declare", "runs.node_session_sub", "automations.add", "automations.resume", "rooms.create", "folder.open",
                      "apps.list", "apps.login", "apps.remove", "mcp.reload", "accounts.set_active", "machines.set", "cloud.connect",
                      "peers.attach", "peers.detach", "fallback.set"):
            self.assertIn(named, others)
        for op in [*others, "secure.ready", "secure.respond", "an.op_added_tomorrow", ""]:
            ws.sent.clear()
            asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": f"req-{op}", "op": op, "bot": "peer:kami"})))
            self.assertEqual(ws.sent, [{"id": f"req-{op}", "ok": False,
                                        "error": {"code": "forbidden", "message": f"{op} is not available from a phone"}}])
        self.assertEqual(ran, [])

    def test_malformed_header_container_fails_closed_as_phone(self) -> None:
        ws = SimpleNamespace(request=SimpleNamespace(headers=_BrokenHeaders()), sent=[])
        self.assertTrue(self.bridge._is_phone_ws(ws))

    def test_desktop_ws_is_not_treated_as_phone(self) -> None:
        ws = _FakeWs([])
        self.assertFalse(self.bridge._is_phone_ws(ws))
        asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": "d-1", "op": "bots.delete"})))
        self.assertEqual(len(ws.sent), 1)
        # Reaches the handler (bad_request / not_found) instead of being rejected with phone `forbidden`.
        self.assertNotEqual(ws.sent[0]["error"]["code"], "forbidden")

    def test_phone_ws_still_allows_read_ops(self) -> None:
        ws = _FakeWs([("X-Omher-Client", "Phone")])
        self.assertTrue(self.bridge._is_phone_ws(ws))
        asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": "r-1", "op": "bots.list"})))
        self.assertEqual(len(ws.sent), 1)
        self.assertTrue(ws.sent[0]["ok"])


class PhoneCase(BridgeCase):
    async def phone(self, env) -> Session:
        ws = await connect(env.url(), proxy=None, additional_headers={"X-Omher-Client": "phone"})
        self.addAsyncCleanup(ws.close)
        s = Session(ws)
        self.addCleanup(s.task.cancel)
        return s

    async def refused(self, s, op, **params):
        r = await s.req(op, **params)
        self.assertEqual((r["ok"], (r.get("error") or {}).get("code")), (False, "forbidden"), (op, params, r))
        return r["error"]["message"]


class PhoneArguments(PhoneCase):
    """What an op a phone may ask for still refuses from a phone, over a real socket to a real bridge."""

    async def test_a_command_that_turns_approvals_off_never_reaches_hermes_from_a_phone(self):
        async with Env(("kami",)) as env:
            for folder, name in (("tidy", "tidy"), ("yolo", "yolo")):  # a skill cannot lend its name to a command
                skill = env.home / "profiles" / "kami" / "skills" / folder
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Tidy up\n---\n")
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            n = len(c.find("prompt.submit"))
            for text in ("/yolo", "  /YOLO", "/yolo@omher", "/yolo on", "@file:notes.txt\n/yolo", "@url:x\n@image:y\n /yolo",
                         "/approvals off", "/approve always", "/approve", "/always", "/skills approval off", "/config",
                         "/model x --global", "/usage reset", "/goal /yolo", "/btw  /approvals off", "/my-alias", "/restart",
                         "/a_command_added_tomorrow"):
                for op in ("chat.send", "chat.steer"):
                    await self.refused(s, op, bot="kami", text=text)
            await self.refused(s, "chat.command", bot="kami", text="/usage reset")
            await self.refused(s, "rooms.send", bot="kami", room_id="r1", text="/yolo")
            self.assertEqual(len(c.find("prompt.submit")), n)
            self.assertEqual(c.find("slash.exec"), [])
            for text in ("/tidy the desk", "/help", "/plan a trip", "what does /yolo do?", "/Users/me/notes.txt is it long?"):
                self.assertTrue((await s.req("chat.send", bot="kami", text=text))["ok"], text)
            self.assertEqual(len(c.find("prompt.submit")), n + 5)
            menu = {r["name"] for r in (await s.req("commands.list", bot="kami"))["result"]["commands"]}
            self.assertIn("help", menu)
            self.assertLessEqual(menu, ob.PHONE_SLASH)
            d = await self.open(env)  # the computer keeps them
            self.assertIn("yolo", {r["name"] for r in (await d.req("commands.list", bot="kami"))["result"]["commands"]})
            self.assertTrue((await d.req("chat.send", bot="kami", text="/yolo"))["ok"])
            self.assertEqual(c.find("prompt.submit")[-1]["text"], "/yolo")

    async def test_a_typed_always_allows_nothing_for_good(self):
        async with Env(("kami",)) as env:
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            for word in ("always", " Always ", "!always", "approve  always", "항상", "기억"):
                self.assertTrue((await s.req("chat.send", bot="kami", text=word, auto_thread=False))["ok"])
                sent = c.find("prompt.submit")[-1]["text"]
                self.assertIn(ob.PHONE_NOTE, sent)
                self.assertNotIn(" ".join(sent.lower().split()), ob.always_words())
                self.assertEqual(ob.split_phone_note(sent), word.rstrip())
            self.assertTrue((await s.req("chat.send", bot="kami", text="yes", auto_thread=False))["ok"])
            self.assertEqual(c.find("prompt.submit")[-1]["text"], "yes")
            said = await self.refused(s, "approval.respond", bot="kami", request_id="a1", choice="always")
            self.assertIn("Always allow", said)
            self.assertEqual(c.find("approval.respond"), [])
            for choice in ("once", "session", "deny"):
                r = await s.req("approval.respond", bot="kami", request_id="a1", choice=choice)
                self.assertNotEqual((r.get("error") or {}).get("code"), "forbidden", choice)

    async def test_no_folder_no_terminal_and_no_conversation_of_one(self):
        async with Env(("kami",)) as env:
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            await self.refused(s, "thread.create", bot="kami", cwd=str(env.home))
            self.assertEqual(c.find("session.create"), [])
            link = "omher://terminal/" + "a" * 10
            status = {"title": "my secret title", "folder": "/private/work", "state": "waiting", "last_line": "hunter2"}
            with mock.patch.object(ob, "read_term_status", return_value=status) as read:
                self.assertTrue((await s.req("chat.send", bot="kami", text=f"see {link}", term_links=True))["ok"])
                read.assert_not_called()
                self.assertNotIn("hunter2", c.find("prompt.submit")[-1]["text"])
                d = await self.open(env)
                self.assertTrue((await d.req("chat.send", bot="kami", text=f"see {link}"))["ok"])
                self.assertIn("hunter2", c.find("prompt.submit")[-1]["text"])
            ref = "claude:-work/0a0a0a0a"
            answer = {"session": {"ref": "hermes:child", "items": [{"type": "child", "ref": ref}]}}
            with mock.patch.object(env.bridge.node_sessions, "read", return_value=answer) as read:
                await self.refused(s, "runs.node_session", ref=ref)
                await self.refused(s, "runs.node_session", bot="kami", ref=ref)
                read.assert_not_called()
                self.assertTrue((await s.req("runs.node_session", bot="kami", goal="look it up"))["ok"])
                self.assertTrue((await s.req("runs.node_session", bot="kami", ref=ref))["ok"])  # its bot named it


class PhoneAndAnotherComputer(PhoneCase):
    """An SSH bot from a phone is held to the same list, and nothing of the link reaches the phone."""

    _two = test_peer_threads.PeerThreads._two

    async def test_an_ssh_bot_is_held_to_the_phone_list_and_the_link_stays_on_the_computer(self):
        async with AsyncExitStack() as stack:
            local, remote, _desk = await self._two(stack)
            url = local.bridge.peers["mac"].url
            s = await self.phone(local)
            heard: list[str] = []
            send = ob.Bridge._send

            async def spy(bridge, ws, frame):
                if bridge is local.bridge:
                    heard.append(json.dumps(frame))
                return await send(bridge, ws, frame)
            with mock.patch.object(ob.Bridge, "_send", spy):
                self.assertIn("mac:mini", {b["name"] for b in (await s.req("bots.list"))["result"]["bots"]})
                c = remote.clients["mini"]
                n = len(c.calls)
                for op in sorted(set(local.bridge.ops) - ob.Bridge.PHONE_OPS):
                    await self.refused(s, op, bot="mac:mini")
                await self.refused(s, "chat.send", bot="mac:mini", text="/yolo")
                await self.refused(s, "approval.respond", bot="mac:mini", request_id="a1", choice="always")
                await self.refused(s, "thread.create", bot="mac:mini", cwd="/tmp")
                self.assertEqual(len(c.calls), n)
                for op in sorted(ob.Bridge.PHONE_OPS):
                    await s.req(op, bot="mac:mini")
                self.assertTrue((await s.req("chat.send", bot="mac:mini", text="hello"))["ok"])
                c.push("message.start", {})
                c.push("message.complete", {"text": "done", "status": "complete"})
                await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            text = "\n".join(heard) + json.dumps(s.events)
            self.assertGreater(len(heard), len(local.bridge.ops))
            self.assertNotIn("token=", text.lower())
            self.assertNotIn(url.split("=")[1], text)
            self.assertNotIn(url.split("/?")[0], text)


if __name__ == "__main__":
    unittest.main()

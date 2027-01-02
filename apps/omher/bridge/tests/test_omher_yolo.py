"""Opt into the native default only on human, local omher turns."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bridge import MAIN_RUNTIME, BridgeCase, Env, connect  # noqa: E402


class OmherDefault(BridgeCase):
    async def test_voice_and_stale_sends(self):
        async with Env() as env:
            env.bridge.local_desktop = True
            home = env.bridge.omher_home
            home.mkdir(mode=0o700, exist_ok=True)
            pref = home / "yolo-default.json"
            pref.write_text('{"version":1,"enabled":true}')
            pref.chmod(0o600)
            page = await self.open(env)
            await page.req("chat.open", bot="kami")
            gateway = env.clients["kami"]
            conn = env.bridge.conns["kami"]

            def read(params):
                return {**params, "scope": "session", "value": "1"}

            gateway.answers["config.get"] = read
            for flags in ({"voice_turn": True}, {"surface": "voice-live"}):
                with self.subTest(flags=flags):
                    self.assertTrue((await page.req("chat.send", bot="kami", text="spoken", **flags))["ok"])
                    self.assertNotIn("omher_yolo", gateway.find("prompt.submit")[-1])

            def reset(params):
                conn.reset_epoch += 1
                return read(params)

            gateway.calls.clear()
            gateway.answers["config.get"] = reset
            stale = await page.req("chat.send", bot="kami", text="before reset")
            self.assertFalse(stale["ok"], stale)
            self.assertFalse(gateway.find("prompt.submit"))

    async def test_local_default(self):
        async with Env() as env:
            env.bridge.local_desktop = True
            home = env.bridge.omher_home
            home.mkdir(mode=0o700, exist_ok=True)
            pref = home / "yolo-default.json"
            pref.write_text('{"version":1,"enabled":true}')
            pref.chmod(0o600)
            page = await self.open(env)
            await page.req("chat.open", bot="kami")
            gateway = env.clients["kami"]
            def read(params):
                key = params["key"]
                return {"session_id": params["session_id"], "key": key, "scope": "profile" if key == "approval_mode" else "session",
                        "value": {"yolo": "0", "approval_mode": "smart", "omher_yolo_default": "1"}.get(key)}
            gateway.answers["config.get"] = read
            result = await page.req("chat.approval_mode", bot="kami", session=MAIN_RUNTIME)
            self.assertTrue(result["result"]["yolo"], result)
            self.assertTrue((await page.req("chat.send", bot="kami", text="hello"))["ok"])
            self.assertIs(gateway.find("prompt.submit")[-1]["omher_yolo"], True)
            self.assertFalse(gateway.find("config.set"))

            for message in ("/status", "deny", "!approve"):
                response = await page.req("chat.send", bot="kami", text=message)
                self.assertTrue(response["ok"], response)
                self.assertNotIn("omher_yolo", gateway.find("prompt.submit")[-1])
            conn = env.bridge.conns["kami"]
            gateway.answers["session.create"] = lambda p: {"session_id": "rt", "stored_session_id": "thread1"}
            env.bridge._split_start(conn, "adm1")
            asked = conn.split_asked
            self.assertIsNotNone(asked)
            await env.bridge._end_turn(conn, "complete")
            await env.bridge._split_effects(conn, "answer1", [{"title": "Review", "task": "read"}],
                                            None, asked, aid="adm1")
            self.assertNotIn("yolo", gateway.find("session.create")[-1])
            last = gateway.find("prompt.submit")[-1]
            self.assertEqual(last["session_id"], "rt")
            self.assertIs(last.get("omher_yolo"), True)
            reply = await page.req("chat.send", bot="kami", session="thread1", text="next")
            self.assertTrue(reply["ok"], reply)
            self.assertIs(gateway.find("prompt.submit")[-1].get("omher_yolo"), True)
            await env.bridge.op_chat_send({"bot": "kami", "text": "internal", "desktop_ws": True})
            self.assertNotIn("omher_yolo", gateway.find("prompt.submit")[-1])
            async with connect(env.url(), proxy=None, additional_headers={"x-omher-client": "phone"}) as phone:
                await phone.send(json.dumps({"op": "chat.send", "id": "p", "bot": "kami", "text": "phone",
                                             "desktop_ws": True, "omher_yolo": True}))
                while (response := json.loads(await phone.recv())).get("id") != "p":
                    continue
                self.assertTrue(response["ok"], response)
                self.assertNotIn("omher_yolo", gateway.find("prompt.submit")[-1])
            def disable(params):
                self.assertEqual(params, {"key": "yolo", "session_id": MAIN_RUNTIME, "value": "0"})
                gateway.answers["config.get"] = lambda p: {**read(p), "value": "0"} if p["key"] == "omher_yolo_default" else read(p)
                return {**params, "scope": "session"}

            # A transient missing capability cannot make an explicit OFF a no-op.
            gateway.answers["config.get"] = lambda p: {} if p["key"] == "omher_yolo_default" else read(p)
            gateway.answers["config.set"] = disable
            off = await page.req("chat.approval_mode", bot="kami", session=MAIN_RUNTIME,
                                 conversation=result["result"]["conversation"], yolo=False)
            self.assertFalse(off["result"]["yolo"], off)
            await page.req("chat.send", bot="kami", text="after revocation")
            self.assertNotIn("omher_yolo", gateway.find("prompt.submit")[-1])
            self.assertEqual(len(gateway.find("config.set")), 1)
            gateway.calls.clear()
            for value in ("0", True, None, "1"):
                gateway.answers["config.get"] = lambda p: {**read(p), "value": value,
                                                          "session_id": "wrong" if value == "1" else p["session_id"]}
                await page.req("chat.send", bot="kami", text="ordinary")
                self.assertNotIn("omher_yolo", gateway.find("prompt.submit")[-1])
            gateway.answers["config.get"] = read
            def reset_parent(params):
                if params["session_id"] == "child":
                    conn.reset_epoch += 1
                return read(params)

            gateway.answers["session.create"] = {"session_id": "child", "stored_session_id": "thread2"}
            gateway.answers["config.get"] = reset_parent
            await env.bridge._split_effects(conn, "answer2", [{"title": "Second", "task": "inspect"}],
                                            None, asked, aid="adm1")
            self.assertEqual(gateway.find("prompt.submit")[-1]["session_id"], "child")
            self.assertNotIn("omher_yolo", gateway.find("prompt.submit")[-1])
            gateway.answers["config.get"] = read
            for raw in ('{}', '{"version":true,"enabled":true}', '{"version":1,"enabled":1}',
                        '{"version":1,"enabled":false,"enabled":true}', 'X' * 257, None):
                if raw is None:
                    pref.unlink()
                else:
                    pref.write_text(raw)
                await page.req("chat.send", bot="kami", text="ordinary")
                self.assertNotIn("omher_yolo", gateway.find("prompt.submit")[-1])
            self.assertFalse(gateway.find("config.set"))

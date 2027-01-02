"""Profile settings through the authenticated desktop wire boundary."""
import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from unittest.mock import patch

from test_bridge import BridgeCase, Env, Session, ob
from websockets.asyncio.client import connect


# T1's persistent per-home reader and fake sender, now at Hermes' real capture/predict boundary.
RUNNER = """
import json, sys
from types import SimpleNamespace as NS
from agent import prompt_suggestion as ps, side_question_request as sr
agent = NS(platform='tui', base_url='https://api.example.com',
           _last_turn_usage={'cache_read_tokens': 128})
messages = [{'role': 'assistant', 'content': '첫 단계입니다.'},
            {'role': 'user', 'content': '다음 단계는?'},
            {'role': 'assistant', 'content': '계획을 확인하세요.'}]
sent = []
def fake_send(capture, prompt, **opts):
    assert opts['task'] == ps.TASK
    sent.append(capture.turn_id)
    return '검사를 실행하세요.'
sr.ask_text_only = fake_send
prepared = None
for i, line in enumerate(sys.stdin):
    action = line.strip()
    if action == 'raw':
        from hermes_cli.config import ConfigStore
        config = ConfigStore.active().read('raw', on_error='raise', backup=False)
        print(json.dumps(config.get('display', {}).get('prompt_suggestions')), flush=True)
        continue
    sent.clear()
    if action in ('turn', 'prepare'):
        agent._current_turn_id = str(i)
        ps.capture_after_turn(agent, messages, str(i), capture=NS(turn_id=str(i), messages=messages))
        capture = ps.take_capture(agent)
        if action == 'prepare':
            assert capture is not None
            prepared = capture
            capture = None
    else:
        capture, prepared = prepared, None
    if capture is not None:
        assert ps.predict(capture) == '검사를 실행하세요.'
    print(len(sent), flush=True)
"""


class SuggestionProfile(BridgeCase):
    async def test_local_read_distinguishes_unset_and_preserves_config(self):
        async with Env(("kami", "other")) as env:
            env.bridge.local_desktop = True
            session = await self.open(env)
            path = env.home / "profiles" / "kami" / "config.yaml"
            before = (path.read_bytes(), path.stat().st_mtime_ns)
            reply = await session.req("suggestion.profile.get", bot="kami")
            self.assertTrue(reply["ok"], reply)
            self.assertIsNone(reply["result"]["configured"])
            self.assertIs(reply["result"]["effective"], True)
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    async def open_runner(self, stack, root, home):
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-X", "utf8", "-c", RUNNER, cwd=root,
            env={**os.environ, "HERMES_HOME": str(home), "HOME": str(root), "USERPROFILE": str(root)},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )

        async def close():
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                proc.kill()
                await proc.wait()

        stack.push_async_callback(close)

        async def run(action):
            proc.stdin.write(action.encode() + b"\n")
            await proc.stdin.drain()
            return json.loads(await asyncio.wait_for(proc.stdout.readline(), 10))

        return run

    async def test_switch_affects_new_captures_only_for_target_profile(self):
        async with Env(("kami", "other")) as env, AsyncExitStack() as stack:
            env.bridge.local_desktop = True
            first, second = await self.open(env), await self.open(env)
            a, b = (env.home / "profiles" / name for name in ("kami", "other"))
            run_a = await self.open_runner(stack, env.home, a)
            run_b = await self.open_runner(stack, env.home, b)
            peer = (b / "config.yaml").read_bytes()
            self.assertEqual(await run_a("prepare"), 0)
            self.assertEqual(await run_b("turn"), 1)
            response = await first.req("suggestion.profile.get", bot="kami")
            self.assertTrue(response["ok"], response)
            state = response["result"]
            for enabled in (False, True):
                response = await first.req("suggestion.profile.set", bot="kami", enabled=enabled,
                                           expected=state["revision"], confirmed=True)
                self.assertTrue(response["ok"], response)
                state = response["result"]
                self.assertIs(state["configured"], enabled)
                self.assertIs(state["effective"], enabled)
                self.assertFalse(state["runtime_verified"])
                self.assertIs(await run_a("raw"), enabled)
                self.assertEqual(await run_a("turn"), int(enabled))
                self.assertEqual(await run_b("turn"), 1)
                self.assertIsNone(await run_b("raw"))
                self.assertEqual((b / "config.yaml").read_bytes(), peer)
                await second.until(lambda es: any(e["event"] == "suggestion.profile.changed"
                                                  and e["bot"] == "kami" for e in es))
                second.events.clear()
                if not enabled:
                    self.assertEqual(await run_a("release"), 1)
                    self.assertEqual(await run_a("release"), 0)
            self.assertEqual(env.connects, [])

    async def test_denied_and_unknown_targets_do_not_reach_backend(self):
        async with Env() as env:
            desktop = await self.open(env)
            phone_ws = await connect(env.url(), proxy=None, additional_headers={"x-omher-client": "phone"})
            self.addAsyncCleanup(phone_ws.close)
            phone = Session(phone_ws)
            self.addCleanup(phone.task.cancel)
            get, set_ = "suggestion.profile.get", "suggestion.profile.set"
            env.bridge.local_desktop = True
            with patch.object(ob, "_suggestion_profile_backend", wraps=ob._suggestion_profile_backend) as backend:
                current = await desktop.req(get, bot="kami")
                self.assertTrue(current["ok"], current)
                backend.assert_called_once_with((env.home / "profiles" / "kami").resolve(), None)
                write = {"enabled": False, "expected": current["result"]["revision"]}

                def configs():
                    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in env.home.rglob("config.yaml")}

                before = configs()

                async def denied(window, op, bot, code, **params):
                    with self.subTest(op=op, bot=bot, code=code, phone=window is phone, params=params):
                        backend.reset_mock()
                        reply = await window.req(op, bot=bot, **params)
                        self.assertEqual(reply.get("error", {}).get("code"), code, reply)
                        backend.assert_not_called()
                        self.assertEqual(configs(), before)

                for confirmation in ({}, {"confirmed": False}, {"confirmed": 1}):
                    await denied(desktop, set_, "kami", "bad_request", **write, **confirmation)
                cases = [(desktop, False, "kami", {}, "forbidden"),
                         (phone, True, "kami", {}, "forbidden"),
                         (desktop, True, "missing:kami", {}, "unknown_bot"),
                         (desktop, True, "missing", {}, "unknown_bot"),
                         (desktop, True, "kami", {"host": "missing"}, "bad_request"),
                         (desktop, True, "kami", {"path": str(env.home), "key": "model", "executable": "x"}, "bad_request")]
                for window, authorized, bot, extras, code in cases:
                    env.bridge.local_desktop = authorized
                    await denied(window, get, bot, code, **extras)
                    await denied(window, set_, bot, code, **write, confirmed=True, **extras)
                env.bridge.read_only = True
                await denied(desktop, get, "kami", "real_home_guarded")
                await denied(desktop, set_, "kami", "real_home_guarded", **write, confirmed=True)
            self.assertEqual(env.connects, [])

    async def test_unreadable_config_and_policy_are_not_overwritten(self):
        async with Env() as env:
            env.bridge.local_desktop = True
            client = await self.open(env)
            path = env.home / "profiles" / "kami" / "config.yaml"
            policy = env.home / "policy"
            policy.mkdir()
            policy_file = policy / "config.yaml"
            start = await client.req("suggestion.profile.get", bot="kami")
            self.assertTrue(start["ok"], start)
            rev = start["result"]["revision"]
            with patch.dict(os.environ, {"HERMES_MANAGED_DIR": str(policy)}):
                for body, code in (("display: {prompt_suggestions: true}", "suggestion_locked"),
                                   ("display: [broken", "suggestion_unknown")):
                    policy_file.write_text(body, encoding="utf-8")
                    before = path.read_bytes()
                    reply = await client.req("suggestion.profile.set", bot="kami", enabled=False,
                                             expected=rev, confirmed=True)
                    self.assertEqual(reply.get("error", {}).get("code"), code, reply)
                    self.assertEqual(path.read_bytes(), before)
            path.write_text("display: [broken", encoding="utf-8")
            before = path.read_bytes()
            reply = await client.req("suggestion.profile.set", bot="kami", enabled=False,
                                     expected=rev, confirmed=True)
            self.assertEqual(reply.get("error", {}).get("code"), "suggestion_unknown", reply)
            self.assertEqual(path.read_bytes(), before)

    async def test_conflict_and_lost_reply_recover_by_read_without_replay(self):
        async with Env() as env:
            env.bridge.local_desktop = True
            one, two = await self.open(env), await self.open(env)
            get, set_ = "suggestion.profile.get", "suggestion.profile.set"
            initial = await one.req(get, bot="kami")
            self.assertTrue(initial["ok"], initial)
            expected = initial["result"]["revision"]
            results = await asyncio.gather(*(window.req(set_, bot="kami", enabled=False,
                                                        expected=expected, confirmed=True) for window in (one, two)))
            self.assertEqual(sum(reply["ok"] for reply in results), 1, results)
            self.assertEqual(next(r for r in results if not r["ok"])["error"]["code"], "suggestion_conflict")
            current = (await one.req(get, bot="kami"))["result"]
            self.assertIs(current["effective"], False)
            lost = asyncio.Event()
            send = env.bridge._send

            async def drop_once(ws, result, *, guard=None):
                if isinstance(result, dict) and result.get("id") == "lost":
                    self.assertTrue(result["ok"], result)
                    lost.set()
                    return
                await send(ws, result, guard=guard)

            with patch.object(env.bridge, "_send", side_effect=drop_once):
                await one.ws.send(json.dumps({"id": "lost", "op": set_, "bot": "kami", "enabled": True,
                                              "expected": current["revision"], "confirmed": True}))
                await asyncio.wait_for(lost.wait(), 5)
                recovered = (await two.req(get, bot="kami"))["result"]
            self.assertIs(recovered["configured"], True)
            self.assertIs(recovered["effective"], True)
            self.assertNotEqual(recovered["revision"], current["revision"])

    async def test_unavailable_backend_and_failed_readback_never_report_success(self):
        async with Env() as env:
            env.bridge.local_desktop = True
            client = await self.open(env)
            with patch.object(ob, "_suggestion_profile_backend", return_value={"error": "suggestion_unsupported"}, create=True):
                failure = await client.req("suggestion.profile.get", bot="kami")
            self.assertEqual(failure.get("error", {}).get("code"), "suggestion_unsupported", failure)
            current = (await client.req("suggestion.profile.get", bot="kami"))["result"]
            backend = ob._suggestion_profile_backend
            attempts = []

            def lose_readback(home, payload):
                attempts.append(payload)
                if payload is None:
                    return {"error": "suggestion_unknown"}
                return backend(home, payload)

            with patch.object(ob, "_suggestion_profile_backend", side_effect=lose_readback):
                failure = await client.req("suggestion.profile.set", bot="kami", enabled=False,
                                           expected=current["revision"], confirmed=True)
            self.assertEqual(failure.get("error", {}).get("code"), "suggestion_unverified", failure)
            self.assertEqual(len(attempts), 2)
            self.assertIsNone(attempts[-1])
            current = (await client.req("suggestion.profile.get", bot="kami"))["result"]
            self.assertIs(current["configured"], False)

    async def test_registered_peer_changes_its_profile_and_lost_link_never_writes_locally(self):
        async with Env() as local, AsyncExitStack() as stack:
            remote = Env()
            token = "ab" * 16
            remote.bridge.token = token
            await stack.enter_async_context(remote)
            local.bridge.local_desktop = True
            remote.bridge.suggestion_profile_app = True
            client = await self.open(local)
            result = await client.req("peers.attach", peer="far", label="Far", host="demo@example.test",
                                      url=remote.url(token))
            self.assertTrue(result["ok"], result)
            get, set_ = "suggestion.profile.get", "suggestion.profile.set"
            initial = await client.req(get, bot="far:kami")
            self.assertTrue(initial["ok"], initial)
            self.assertEqual((initial["result"]["host"], initial["result"]["profile"]), ("far", "kami"))
            path = local.home / "profiles" / "kami" / "config.yaml"
            before = path.read_bytes()
            result = await client.req(set_, bot="far:kami", enabled=False,
                                      expected=initial["result"]["revision"], confirmed=True)
            self.assertTrue(result["ok"], result)
            self.assertIs(result["result"]["effective"], False)
            self.assertEqual(path.read_bytes(), before)
            await client.until(lambda es: any(e["event"] == "suggestion.profile.changed" and e["bot"] == "far:kami"
                                              and e["pending"] is False for e in es))
            link = local.bridge.peers["far"]
            with patch.object(link, "call", side_effect=ob.BridgeError("timeout", "lost reply")) as call:
                failed = await client.req(set_, bot="far:kami", enabled=True,
                                          expected=result["result"]["revision"], confirmed=True)
                self.assertEqual(failed.get("error", {}).get("code"), "suggestion_unverified", failed)
                self.assertEqual(call.await_count, 1)
            self.assertEqual(path.read_bytes(), before)
            recovered = await client.req(get, bot="far:kami")
            self.assertIs(recovered["result"]["configured"], False)
            self.assertFalse(local.connects or remote.connects)

"""Stock Hermes capture → idle publisher → bridge; never call a provider."""
import contextvars
import os
import tempfile
import unittest
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import patch

import test_next_prompt as wire

MESSAGES = [
    {"role": "assistant", "content": "처음입니다."},
    {"role": "user", "content": "검사해 주세요."},
    {"role": "assistant", "content": "확인했습니다."},
]


class OfficialProducer(unittest.IsolatedAsyncioTestCase):
    def publish(self, eligible, enabled):
        from agent import prompt_suggestion, side_question_request
        from gateway.session_events import SessionEvents
        from gateway.session_prompt_suggestion import offer_after_idle

        owner = NS(platform="tui", base_url="https://api.example.com",
                   _last_turn_usage={"cache_read_tokens": 128}, _current_turn_id="internal-model-id")
        messages = MESSAGES if eligible else MESSAGES[1:]
        capture = NS(context=contextvars.copy_context(), parent_ref=lambda: owner,
                     turn_id=owner._current_turn_id, messages=messages)
        stream = SessionEvents()
        live = NS(event_stream=stream)
        authority = NS(agent=lambda _: owner, sessions={wire.MAIN_RUNTIME: live})
        frames = []
        ready = Event()

        def record(frame):
            frames.append(frame)
            if len(frames) > 2:
                ready.set()

        stream.observers.add(record)
        execution = {"admission_id": "adm1", "execution_generation": 4}
        stream.publish(wire.MAIN_RUNTIME, {"turn_id": "screen-turn"}, event_type="message.start", execution=execution)
        stream.publish(wire.MAIN_RUNTIME, {"text": MESSAGES[-1]["content"], "status": "complete"},
                       event_type="message.complete", execution=execution)
        stream.settled_turn = (4, NS(turn_id="screen-turn"))
        expected = int(eligible and enabled)
        with patch.object(side_question_request, "ask_text_only", return_value=wire.SUGGEST["text"]) as send, \
                patch.object(stream.fanout, "has_transports", return_value=True):
            prompt_suggestion.capture_after_turn(owner, messages, capture.turn_id, capture=capture)
            offer_after_idle(authority, NS(session_id=wire.MAIN_RUNTIME), live)
            self.assertEqual(ready.wait(5 if expected else 0.15), bool(expected))
            self.assertEqual(send.call_count, expected)
            if expected:
                self.assertEqual(send.call_args.kwargs["task"], prompt_suggestion.TASK)
        for seq, frame in enumerate(frames, 1):
            params = frame["params"]
            self.assertEqual(params["session_id"], wire.MAIN_RUNTIME)
            self.assertEqual((params["replay_epoch"], params["seq"]), (stream.epoch, seq))
        turn, offers = frames[:2], frames[2:]
        self.assertEqual([f["params"]["type"] for f in turn], ["message.start", "message.complete"])
        self.assertEqual(len(offers), expected)
        return turn, offers

    async def test_stock_idle_publisher_only_delivers_to_owner(self):
        from hermes_cli.config import ConfigStore

        with tempfile.TemporaryDirectory() as home:
            store = ConfigStore.for_home(home)
            for eligible, enabled in ((True, True), (True, False), (False, True)):
                with self.subTest(eligible=eligible, enabled=enabled):
                    # Only the independent stock control is seeded outside the bridge.
                    store.patch_keys(set_keys={"display.prompt_suggestions": enabled}, expected_version=store.cas_version())
                    with patch.dict(os.environ, HERMES_HOME=home):
                        _, reference = self.publish(eligible, enabled)
                    async with wire.Env() as env:
                        case = wire.NextPrompt()
                        owner, observer, client = await case.opened(env)
                        try:
                            current = await owner.req("suggestion.profile.get", bot="kami")
                            self.assertTrue(current["ok"], current)
                            changed = await owner.req("suggestion.profile.set", bot="kami", enabled=enabled,
                                                      expected=current["result"]["revision"], confirmed=True)
                            self.assertTrue(changed["ok"], changed)
                            client.answers["prompt.submit"] = {
                                "admission_id": "adm1", "status": "started", "execution_generation": 4,
                            }
                            sent = await owner.req("chat.send", bot="kami", text=MESSAGES[1]["content"], auto_thread=False)
                            self.assertTrue(sent["ok"], sent)
                            profile = env.home / "profiles" / "kami"
                            path = profile / "config.yaml"
                            before = (path.read_bytes(), path.stat().st_mtime_ns)
                            with patch.dict(os.environ, HERMES_HOME=str(profile)):
                                self.assertEqual(ConfigStore.active().config_path.resolve(), path.resolve())
                                turn, frames = self.publish(eligible, enabled)
                            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
                            self.assertEqual(len(frames), len(reference))
                            for frame in frames:
                                params = frame["params"]
                                self.assertEqual(params["type"], "prompt.suggestion")
                                self.assertEqual(params["payload"], wire.SUGGEST)
                            for frame in turn + frames:
                                client.events.put_nowait(frame)
                            await case.barrier(observer, client)
                            self.assertEqual(len(wire.candidates(owner)), len(reference))
                            self.assertEqual(wire.candidates(observer), [])
                            self.assertEqual(len(client.find("prompt.submit")), 1)
                        finally:
                            await owner.ws.close()
                            await observer.ws.close()

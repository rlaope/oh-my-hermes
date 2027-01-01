"""Offline picker admission against the voice suite's loopback Hermes."""
import sys
import types
import unittest
from unittest import mock

import test_voice as voice


class PickerAdmission(unittest.TestCase):
    def setUp(self):
        self.ops = voice.Ops()
        self.ops.setUp()
        self.addCleanup(self.ops.tearDown)
        auth = types.SimpleNamespace(KIND_SUBSCRIPTION="subscription",
                                     AUTH_MODES_WITH_NOUS=("auto", "subscription", "api_key", "nous"),
                                     kinds=lambda mode: (mode,))
        live = types.SimpleNamespace(CHATGPT_LIVE_VOICES=("sol",), GPT_LIVE_VOICES=("cedar", "marin"),
                                     GPT_LIVE_MODELS=("first", "second"))
        modules = mock.patch.dict(sys.modules, {"speech.voice": types.SimpleNamespace(live=live, live_auth=auth)})
        modules.start()
        self.addCleanup(modules.stop)
        self.engine = dict(available=True, auth="subscription", credentials={"api_key": True}, voice="sol")
        self.sessions = []

        def reply(path, body):
            if path.endswith("/status"):
                return voice.answer(200, {"ok": True, "mode": "gpt-live", **self.engine})
            self.sessions.append(body)
            return voice.answer(200, {"ok": True, "session": {"id": "demo"},
                                      "transport": {"type": "webrtc", "sdp": "answer"}})

        self.ops.hermes.reply = reply

    def test_missing_subscription_readiness_is_not_legacy(self):
        self.ops.refused("live_session", "voice_failed", sdp="offer")
        self.assertEqual(self.sessions, [])
        status = self.ops.op("live_status")
        self.assertFalse(status["available"])
        self.assertEqual(status["picker"]["auth"], "subscription")
        self.assertIsNone(status["picker"]["route"])
        self.engine = dict(available=True, voice="marin")
        self.assertNotIn("picker", self.ops.op("live_status"))
        self.assertEqual(self.ops.op("live_session", sdp="offer")["session_id"], "demo")
        self.assertEqual(len(self.sessions), 1)

    def test_readback_must_still_describe_the_edited_route(self):
        for field, value in (("voice", "marin"), ("model", "second")):
            with self.subTest(field=field):
                self.engine.update(auth="api_key", model="first", voice="cedar", credentials={"api_key": True})

                def write(argv, home, timeout):
                    self.engine[field] = argv[-1]
                    del self.engine["credentials"]
                    return 0, ""

                with mock.patch.object(voice.ob, "hermes_path", return_value="/h"), \
                        mock.patch.object(voice.ob, "_run_hermes_argv", side_effect=write):
                    self.ops.refused("set_mode", "voice_failed", mode="gpt-live",
                                     setting=dict(field=field, value=value, route="api_key"))
                self.assertEqual(self.engine[field], value)

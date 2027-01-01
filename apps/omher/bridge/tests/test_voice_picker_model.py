"""A display fallback is not a GPT-Live model readback."""
import json
import sys
import unittest
from unittest import mock

import test_voice_picker_admission as admission


DEFAULT = "gpt-live-1"
INCOMPLETE = ({}, {"model": None}, {"model": ""}, {"model": "  "})


class PickerModel(unittest.TestCase):
    def setUp(self):
        self.gateway = admission.PickerAdmission()
        self.addCleanup(self.gateway.doCleanups)
        self.gateway.setUp()
        self.ops = self.gateway.ops
        self.gateway.engine.update(auth="api_key", voice="cedar")
        sys.modules["speech.voice"].live.GPT_LIVE_MODELS = ("first", DEFAULT)

    def test_model_readback_and_repair(self):
        save = dict(mode="gpt-live", setting=dict(field="model", value=DEFAULT, route="api_key"))
        for reply in INCOMPLETE:
            with self.subTest(reply=reply):
                self.gateway.engine["model"] = "first"

                responses = iter((reply, {"model": DEFAULT}))

                def write(argv, home, timeout):
                    self.gateway.engine.pop("model", None)
                    self.gateway.engine.update(next(responses))
                    return 0, ""

                with mock.patch.object(admission.voice.ob, "hermes_path", return_value="/h"), \
                        mock.patch.object(admission.voice.ob, "_run_hermes_argv", side_effect=write) as cli:
                    self.ops.refused("set_mode", "voice_failed", **save)
                    cli.assert_called_once()
                    result = self.ops.op("set_mode", **save)
                    self.assertEqual(result["model"], DEFAULT)
                    self.assertTrue(result["available"])
                    self.assertEqual(cli.call_count, 2)

    def test_session_requires_an_explicit_model(self):
        expected = dict(auth="api_key", route="api_key", ready=["api_key"], voice="cedar")
        for reply in INCOMPLETE:
            with self.subTest(reply=reply):
                self.gateway.sessions.clear()
                self.gateway.engine.pop("model", None)
                self.gateway.engine.update(reply)
                status = self.ops.op("live_status")
                if reply.get("model") is None:
                    self.assertEqual(status["model"], DEFAULT)
                self.ops.refused("live_session", "voice_failed", sdp="offer",
                                 expected=dict(expected, model=status["model"]))
                self.assertEqual(self.gateway.sessions, [])
                self.assertFalse(status["available"])
        self.gateway.sessions.clear()
        self.gateway.engine["model"] = DEFAULT
        self.ops.op("live_session", sdp="offer", expected=dict(expected, model=DEFAULT))
        self.assertEqual([json.loads(body) for body in self.gateway.sessions], [{"sdp": "offer"}])
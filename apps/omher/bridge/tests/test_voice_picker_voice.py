"""GPT-Live display sanitization must not confirm a different voice."""
import unittest
from unittest import mock

import test_voice_picker_admission as admission


class PickerVoice(unittest.TestCase):
    def setUp(self):
        self.gateway = admission.PickerAdmission()
        self.addCleanup(self.gateway.doCleanups)
        self.gateway.setUp()
        self.ops = self.gateway.ops
        self.gateway.engine.update(auth="api_key", model="first", voice="cedar")

    def test_voice_readback_collision_and_repair(self):
        save = dict(mode="gpt-live", setting=dict(field="voice", value="marin", route="api_key"))
        replies = iter(("ma\u200brin", "marin"))

        def write(argv, home, timeout):
            self.gateway.engine["voice"] = next(replies)
            return 0, ""

        with mock.patch.object(admission.voice.ob, "hermes_path", return_value="/h"), \
                mock.patch.object(admission.voice.ob, "_run_hermes_argv", side_effect=write) as cli:
            self.ops.refused("set_mode", "voice_failed", **save)
            cli.assert_called_once()
            status = self.ops.op("live_status")
            self.assertEqual(status["voice"], "marin")
            self.assertIs(status["picker"]["voice_unconfirmed"], True)
            repaired = self.ops.op("set_mode", **save)
            self.assertEqual(repaired["voice"], "marin")
            self.assertNotIn("voice_unconfirmed", repaired["picker"])
            self.assertTrue(repaired["available"])
            self.assertEqual(cli.call_count, 2)

    def test_unconfirmed_voice_blocks_matching_display_snapshot(self):
        for raw in (None, False, 42, [], {}, "ma\u200brin", "custom  voice", "a" * 81):
            with self.subTest(raw=raw):
                self.gateway.engine["voice"] = raw
                status = self.ops.op("live_status")
                expected = dict(auth="api_key", route="api_key", ready=["api_key"],
                                voice=status["voice"], model="first")
                self.ops.refused("live_session", "voice_failed", sdp="offer", expected=expected)
                self.assertEqual(self.gateway.sessions, [])
                self.assertFalse(status["available"])
                self.assertNotIn("model_unconfirmed", status["picker"])
                self.assertIs(status["picker"].get("voice_unconfirmed"), True)

    def test_default_exact_and_legacy_voices(self):
        del self.gateway.engine["voice"]
        for fields in ({}, {"voice": ""}, {"voice": "  custom voice  "}):
            with self.subTest(fields=fields):
                self.gateway.engine.update(fields)
                status = self.ops.op("live_status")
                self.assertNotIn("voice_unconfirmed", status["picker"])
                expected = dict(auth="api_key", route="api_key", ready=["api_key"],
                                voice=fields.get("voice", "").strip(), model="first")
                self.ops.op("live_session", sdp="offer", expected=expected)
        self.gateway.engine = dict(available=True, voice=None)
        self.assertNotIn("picker", self.ops.op("live_status"))
        self.ops.op("live_session", sdp="offer")
        self.assertEqual(len(self.gateway.sessions), 4)

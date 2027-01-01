"""Exercise GPT-Live display collisions over loopback."""
import unittest

import test_voice_picker_admission as admission


class PickerLoss(unittest.TestCase):
    def setUp(self):
        self.gateway = admission.PickerAdmission()
        self.addCleanup(self.gateway.doCleanups)
        self.gateway.setUp()
        self.gateway.engine.update(auth="api_key")
        self.ops = self.gateway.ops

    def snapshot(self):
        status = self.ops.op("live_status")
        picker = status["picker"]
        return dict(auth=picker["auth"], route=picker["route"], ready=picker["ready"],
                    voice=status["voice"], model=status["model"])

    def test_same_label_does_not_admit_a_different_setting(self):
        prefix = "voice_" + "x" * 80
        for field, old, new in (("voice", prefix + "a", prefix + "b"),
                                ("voice", "voice_a b", "voice_a  b"),
                                ("model", "first", "fi\u200brst")):
            with self.subTest(field=field, new=new):
                self.gateway.engine.update(voice="cedar", model="first")
                self.gateway.engine[field] = old
                expected = self.snapshot()
                self.gateway.engine[field] = new
                self.assertEqual(self.snapshot(), expected)
                self.ops.refused("live_session", "voice_failed", sdp="offer", expected=expected)
                self.assertEqual(self.gateway.sessions, [])

    def test_defaults_and_exact_custom_voice_still_admit(self):
        self.gateway.engine["model"] = "first"
        del self.gateway.engine["voice"]
        for name in (None, "  voice_" + "x" * 74 + "  "):
            with self.subTest(name=name):
                if name is not None:
                    self.gateway.engine["voice"] = name
                result = self.ops.op("live_session", sdp="offer", expected=self.snapshot())
                self.assertEqual(result["session_id"], "demo")
        self.assertEqual(len(self.gateway.sessions), 2)

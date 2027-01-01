"""Admission must use a valid, currently available GPT-Live status envelope."""
import unittest

import test_voice_picker_admission as admission


class LiveEnvelope(unittest.TestCase):
    def setUp(self):
        self.gateway = admission.PickerAdmission()
        self.addCleanup(self.gateway.doCleanups)
        self.gateway.setUp()
        self.ops = self.gateway.ops
        self.live = dict(available=True, auth="subscription", credentials={"subscription": True},
                         model="first", voice="sol")
        self.expected = dict(auth="subscription", route="subscription", ready=["subscription"],
                             model="first", voice="sol")

    def reject_transition(self, status, **params):
        with self.subTest(status=status):
            self.gateway.engine = dict(available=True, voice="marin")
            old = self.ops.op("live_status")
            self.assertTrue(old["available"])
            self.assertNotIn("picker", old)
            self.gateway.engine = status
            before = len(self.gateway.sessions)
            try:
                self.ops.refused("live_session", "voice_failed", sdp="offer", **params)
            finally:
                self.assertEqual(len(self.gateway.sessions), before)
            self.assertFalse(self.ops.op("live_status")["available"])

    def test_malformed_envelopes_cannot_inherit_legacy_admission(self):
        for status in (
            dict(available=True, auth="nous", engines=None),
            {"engines": {"gpt-live": None}},
            {"engines": {}},
            dict(auth="auto", credentials={"api_key": True}, engines={"gpt-live": {"available": True}}),
            {}, {"engines": []}, {"engines": {"gpt-live": {}}}, {"engines": {"gpt-live": []}},
            {"engines": {"gpt-live": "ready"}}, {"engines": {"gpt-live": {"available": True, "engines": {}}}},
            {"session": {"id": "not-a-status"}, "transport": {"sdp": "answer"}},
        ):
            self.reject_transition(status)

    def test_non_object_wire_responses_never_reach_session(self):
        reply = self.ops.hermes.reply
        for value in (None, [], "ready", True):
            with self.subTest(value=value):
                self.ops.hermes.reply = lambda path, body: (
                    admission.voice.answer(200, value) if path.endswith("/status") else reply(path, body))
                self.ops.refused("live_session", "voice_failed", sdp="offer")
                self.assertEqual(self.gateway.sessions, [])

    def test_available_must_be_explicit_true_even_for_legacy(self):
        for value in (False, None, 0, 1, "false", "true", [], {"ready": True}):
            self.reject_transition(dict(available=value))
            self.reject_transition({"engines": {"gpt-live": dict(available=value)}})
            self.reject_transition(dict(self.live, available=value), expected=self.expected)

    def test_outer_picker_fields_must_agree_with_the_active_engine(self):
        for conflict in (dict(auth="auto"), dict(credentials={"api_key": True}),
                         dict(credentials={"subscription": 1}), dict(available="true"), dict(available=False),
                         dict(voice="other"), dict(model="other")):
            self.reject_transition(dict(engines={"gpt-live": self.live}, **conflict), expected=self.expected)
        self.reject_transition(dict(mode="gemini-live", auth="auto", engines={"gpt-live": {"available": True}}))

    def test_genuine_legacy_and_stock_active_engine_mirrors(self):
        other = dict(available=True, auth="api_key", credentials={"api_key": True}, voice="other")
        engines = {"gpt-live": self.live, "gemini-live": other}
        for status, params in (
            (dict(available=True), {}),
            ({"engines": {"gpt-live": dict(available=True)}}, {}),
            (dict(self.live, selected="auto", mode="gpt-live", engines=engines), dict(expected=self.expected)),
            (dict(other, selected="gemini-live", mode="gemini-live", engines=engines), dict(expected=self.expected)),
            (dict(available=False, mode="chained", engines=engines), dict(expected=self.expected)),
        ):
            with self.subTest(status=status):
                self.gateway.engine = status
                before = len(self.gateway.sessions)
                self.assertEqual(self.ops.op("live_session", sdp="offer", **params)["session_id"], "demo")
                self.assertEqual(len(self.gateway.sessions) - before, 1)

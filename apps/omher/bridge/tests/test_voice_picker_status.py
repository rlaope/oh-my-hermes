"""Exercise partial gateway status through the public voice operations."""
import unittest

import test_voice_picker_admission as admission


class PickerStatus(unittest.TestCase):
    def setUp(self):
        self.gateway = admission.PickerAdmission()
        self.addCleanup(self.gateway.doCleanups)
        self.gateway.setUp()
        self.ops = self.gateway.ops

    def check_incomplete(self, fields):
        engine = dict(available=True, voice="sol", model="first", **fields)
        expected = dict(auth="subscription", route="subscription", ready=["subscription"],
                        voice="sol", model="first")
        for nested in (False, True):
            with self.subTest(fields=fields, nested=nested):
                self.gateway.engine = {"engines": {"gpt-live": engine}} if nested else engine
                before = len(self.gateway.sessions)
                try:
                    self.ops.refused("live_session", "voice_failed", sdp="offer")
                    self.ops.refused("live_session", "voice_failed", sdp="offer", expected=expected)
                    self.assertFalse(self.ops.op("live_status")["available"])
                finally:
                    self.assertEqual(len(self.gateway.sessions) - before, 0)

    def test_missing_or_malformed_credentials_never_admit_an_offer(self):
        for auth in ("auto", "nous", "subscription", "api_key"):
            self.check_incomplete(dict(auth=auth))
            for held in (None, [], "invalid", True, {}):
                self.check_incomplete(dict(auth=auth, credentials=held))

    def test_credentials_without_valid_auth_are_not_legacy(self):
        held = {"subscription": True}
        self.check_incomplete(dict(credentials=held))
        for auth in (None, [], "unknown"):
            self.check_incomplete(dict(credentials=held, auth=auth))

    def test_validated_explicit_routes_and_legacy_still_exchange_once(self):
        for auth, voice in (("subscription", "sol"), ("api_key", "cedar"), (None, "marin")):
            for nested in (False, True):
                with self.subTest(auth=auth, nested=nested):
                    engine = dict(available=True, voice=voice, model="first")
                    params = {}
                    if auth:
                        engine.update(auth=auth, credentials={auth: True})
                        params["expected"] = dict(auth=auth, route=auth, ready=[auth], voice=voice, model="first")
                    self.gateway.engine = {"engines": {"gpt-live": engine}} if nested else engine
                    before = len(self.gateway.sessions)
                    status = self.ops.op("live_status")
                    self.assertTrue(status["available"])
                    self.assertEqual("picker" in status, bool(auth))
                    if auth:
                        self.ops.refused("live_session", "voice_failed", sdp="offer")
                    self.assertEqual(self.ops.op("live_session", sdp="offer", **params)["session_id"], "demo")
                    self.assertEqual(len(self.gateway.sessions) - before, 1)

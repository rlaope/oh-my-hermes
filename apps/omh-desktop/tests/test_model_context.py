"""The model picker uses Hermes' exact configured route and its advertised limits."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import protocol


class ModelContextTests(unittest.TestCase):
    def options(self, providers, **current):
        def call(method, params):
            self.assertEqual(method, "model.options")
            self.assertEqual(params, {"include_unconfigured": True, "session_id": "chat"})
            return {"providers": providers, **current}

        return protocol.models(call, "chat", False)["models"]

    def test_account_window_beats_suffix_and_keeps_distinct_routes(self):
        route = "gpt-6-sol-900k"
        direct = {"slug": "openai-codex", "models": ["gpt-6-sol", route],
                  "capabilities": {route: {"context_window": 872_000, "context_length": 900_000,
                                           "reasoning_efforts": ["xhigh", "low", "low", "unknown"]}},
                  "context_lengths": {"gpt-6-sol": 272_000, route: 900_000}}
        other = {"slug": "local", "models": [route],
                 "model_metadata": {route: {"context_length": 128_000}}}
        missing = {"slug": "hidden", "authenticated": False, "models": [route]}
        rows = self.options([direct, other, missing], model=route, provider="openai-codex")
        self.assertEqual([(row["provider"], row["model"], row["context"]) for row in rows], [
            ("openai-codex", "gpt-6-sol", 272_000), ("openai-codex", route, 872_000), ("local", route, 128_000)])
        self.assertTrue(all(row["context_length"] == row["context"] for row in rows))
        self.assertTrue(rows[1]["current"])
        self.assertEqual(rows[1]["efforts"], ["low", "xhigh"])
        self.assertNotIn("efforts", rows[2])

    def test_preserves_raw_bracket_route_without_inventing_a_window(self):
        base = "claude-opus-5-6"
        route = base + "[1m]"
        provider = {"slug": "subscription", "aliases": ["alias"], "models": [base, route],
                    "capabilities": {base: {"context_length": 200_000}},
                    "model_metadata": {route: {"context_window": 1_000_000, "extra": "private"}}}
        base_row, extended = self.options([provider], model=route, provider="alias")
        self.assertEqual((base_row["context"], extended["context"]), (200_000, 1_000_000))
        self.assertEqual(extended["name"], route)
        self.assertEqual(extended["model"], route)
        self.assertTrue(extended["current"])
        self.assertNotIn("private", str(extended))
        synthetic = self.options([], model=route, provider="subscription")[0]
        self.assertEqual((synthetic["context"], synthetic["context_length"]), (0, 0))

    def test_unsafe_contexts_never_reach_the_webview(self):
        for value in (True, False, 0, -1, None, {}, [], "900000", 1.25, 2**53, float("inf"), float("nan")):
            with self.subTest(value=value):
                option = self.options([{"slug": "local", "models": ["x"],
                                        "capabilities": {"x": {"context_window": value, "context_length": value,
                                                               "reasoning_efforts": [None, 5, {}, "bad"]}},
                                        "model_metadata": {"x": []}, "context_lengths": {"x": value}}])[0]
                self.assertEqual((option["context"], option["context_length"]), (0, 0))
                self.assertNotIn("efforts", option)

    def test_invalid_capability_allows_a_valid_legacy_limit(self):
        row = self.options([{"slug": "local", "models": ["x"], "capabilities": {"x": "bad"},
                             "context_lengths": {"x": 65_536.0}, "model_metadata": None}])[0]
        self.assertEqual(row["context"], 65_536)
        self.assertIs(type(row["context_length"]), int)

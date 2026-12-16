"""Exercise local wire controls through the registered request handler."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from _local_package import load_local_package  # noqa: E402

load_local_package()

from omh.plugin_bundle.omh import local_middleware as middleware  # noqa: E402


class LocalRequestControlsTests(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.enterContext(patch.dict(os.environ, OMH_LOCAL_PROFILE="auto", OMH_LOCAL_MIDDLEWARE="auto"))
        self.addCleanup(middleware.reset_local_session, session_id="request-controls", hermes_home=self.home)

    def apply(self, request, **kwargs):
        before = deepcopy(request)
        result = middleware.local_llm_request_middleware(
            request=request, hermes_home=self.home, **{"provider": "vllm", **kwargs},
        )
        self.assertEqual(request, before)
        if result:
            self.assertNotIn("private-value", result["reason"])
            return result["request"]
        return request

    def test_explicit_opt_out_beats_automatic_sampling_and_preservation(self) -> None:
        for control in (
            {"reasoning_effort": "none"}, {"think": False}, {"thinking": False},
            {"enable_thinking": False}, {"thinking": {"type": "disabled"}},
            {"reasoning": {"effort": "none"}}, {"chat_template_kwargs": {"enable_thinking": False}},
            {"chat_template_kwargs": {"thinking": False, "other": 42}},
        ):
            for nested in (True, False):
                with self.subTest(control=control, nested=nested):
                    layer = {"extra_body": control} if nested else control
                    data = {"model": "Qwen/Qwen3-8B", "temperature": 0, **layer}
                    out = self.apply(data)
                    self.assertEqual(out["temperature"], 0)
                    self.assertEqual(out["top_p"], 0.8)
                    self.assertNotIn("preserve_thinking", repr(out))
                    self.assertEqual(self.apply(out), out)

    def test_never_promote_disabled_effort_to_a_positive_rung(self) -> None:
        for model in ("glm-4.7", "deepseek-v4.1-flash", "gemma-4-26b", "gpt-oss:20b"):
            with self.subTest(model=model):
                data = {"model": model, "reasoning_effort": "off", "extra_body": {"reasoning_effort": "none"}}
                out = self.apply(data)
                self.assertEqual(out["reasoning_effort"], "off")
                self.assertEqual(out["extra_body"], data["extra_body"])
                self.assertEqual(self.apply(out), out)
        self.assertEqual(self.apply({"model": "glm-4.7", "thinking": {"type": "disabled"}})["temperature"], 0.5)
        self.assertEqual(self.apply({"model": "deepseek-v4", "thinking": {"type": "disabled"}})["top_p"], 0.9)

    def test_effort_aliases_capped_in_both_locations_without_echoing_arbitrary_values(self) -> None:
        for model, raw, expected in (
            ("gpt-oss:20b", " xHIGH ", "high"), ("gpt-oss:20b", "private-value", "low"),
            ("nemotron-3-super-120b-a12b", "high", "medium"),
            ("nemotron-3-super-120b-a12b", "off", "none"), ("qwen3:8b", "none", "off"),
        ):
            with self.subTest(model=model, raw=raw):
                out = self.apply({"model": model, "reasoning_effort": raw, "extra_body": {"reasoning_effort": raw}})
                self.assertEqual(out["reasoning_effort"], expected)
                self.assertEqual(out["extra_body"]["reasoning_effort"], expected)
        unknown = {"model": "custom-local", "extra_body": {"reasoning_effort": "private-value"}}
        self.assertIs(self.apply(unknown), unknown)

    def test_preserve_native_options_and_do_not_shadow_explicit_sampling(self) -> None:
        native = {"temperature": 0, "top_p": 0.61}
        for controls in (native, {"options": native}):
            req = {"model": "qwen3:8b", "extra_body": {**controls, "think": False}}
            out = self.apply(req, provider="ollama")
            self.assertNotIn("temperature", out)
            self.assertNotIn("top_p", out)
            self.assertEqual(out["extra_body"]["options"]["num_ctx"], 32768)
            self.assertEqual(self.apply(out, provider="ollama"), out)
        explicit = {"model": "glm-4.7", "chat_template_kwargs": {"clear_thinking": True}}
        self.assertEqual(self.apply(explicit), {**explicit, "temperature": 0.6, "top_p": 0.8})
        for value in (None, ["native"], False):
            with self.subTest(value=value):
                data = {"model": "qwen3:8b", "temperature": 0.61, "top_p": 0.9, "extra_body": value}
                self.assertIs(self.apply(data, provider="ollama"), data)
                data["extra_body"] = {"options": value, "chat_template_kwargs": value}
                self.assertIs(self.apply(data, provider="ollama"), data)

    def test_requested_window_drives_context_warning_in_both_directions(self) -> None:
        data = {"model": "devstral:24b", "temperature": 0.2, "top_p": 0.9,
                "messages": [{"role": "user", "content": "x" * 30000}]}
        for configured, requested, warn in (
            (32768, 8192, True), (8192, 32768, False), (32768, True, False),
            (8192, -1, True), (8192, "32768", True), (32768, None, False),
        ):
            (self.home / "config.yaml").write_text(f"model:\n  context_length: {configured}\n", encoding="utf-8")
            for nested in (False, True):
                with self.subTest(requested=requested, configured=configured, nested=nested):
                    options = {"options": {"num_ctx": requested, "num_batch": 16}}
                    req = {**data, **({"extra_body": options} if nested else options)}
                    out = self.apply(req, provider="ollama", session_id="request-controls")
                    self.assertEqual("Context is over" in out["messages"][-1]["content"], warn)
                    self.assertEqual({**out, "messages": data["messages"]}, req)

    def test_port_is_not_inferred_from_path_or_query_and_other_transports_are_untouched(self) -> None:
        data = {"model": "devstral:24b", "temperature": 0.2, "top_p": 0.9}
        for url in ("http://localhost:9000/proxy/:11434", "http://localhost/?url=:11434",
                    "http://localhost:114340", "http://localhost:11434invalid"):
            with self.subTest(url=url):
                self.assertIs(self.apply(data, provider="custom", base_url=url), data)
        out = self.apply(data, provider="custom", base_url="http://[::1]:11434/v1")
        self.assertEqual(out["extra_body"]["options"], {"num_ctx": 32768})
        self.assertIs(self.apply(data, provider="ollama", api_mode="responses"), data)
        cloud = {"model": "gpt-oss:20b", "extra_body": {"reasoning_effort": "xhigh"}}
        self.assertIs(self.apply(cloud, provider="openrouter", base_url="https://example.org"), cloud)
        with patch.dict(os.environ, OMH_LOCAL_MIDDLEWARE="off"):
            self.assertIs(self.apply(cloud), cloud)

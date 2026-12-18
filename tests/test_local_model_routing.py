"""Local serving profiles for Qwen3 releases with distinct chat templates."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from _local_package import load_local_package  # noqa: E402

load_local_package()

from omh.plugin_bundle.omh.local_middleware import local_llm_request_middleware  # noqa: E402
from omh.plugin_bundle.omh.local_model_profiles import engine_launch_recipes, local_model_profile  # noqa: E402


class Qwen3InstructProfileTests(unittest.TestCase):
    def test_only_instruct_2507_uses_the_non_thinking_release_defaults(self) -> None:
        for model in (
            "Qwen/Qwen3-4B-Instruct-2507",
            "Qwen3-30B-A3B-Instruct-2507",
            "vllm/Qwen/Qwen3-235B-A22B-Instruct-2507-FP8",
            "mlx-community/Qwen3-4B-Instruct-2507-4bit",
            "/weights/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
            "hf.co/unsloth/Qwen3-30B-A3B-Instruct-2507-GGUF:Q6_K",
            "ollama/qwen3:4b-instruct",
            "qwen3:30b-instruct",
            "qwen3:235b-instruct",
            "qwen3:30b-a3b-instruct-2507-q4_K_M",
            "qwen3:235b-a22b-instruct-2507-q8_0",
        ):
            with self.subTest(model=model):
                profile = local_model_profile(model)
                self.assertEqual(profile["family"], "qwen")
                self.assertFalse(profile["supports_reasoning_effort"])
                self.assertEqual(profile["allowed_efforts"], ())
                self.assertFalse(profile["preserve_thinking"])
                self.assertIsNone(profile["preserve_thinking_kwarg"])
                self.assertEqual(profile["recommended_sampling"], {
                    "non_thinking": {"temperature": 0.7, "top_p": 0.8, "top_k": 20},
                })
                recipe = engine_launch_recipes(model)["vllm"]
                self.assertIn("--tool-call-parser hermes", recipe)
                self.assertNotIn("--reasoning-parser", recipe)

    def test_nearby_names_keep_their_existing_profiles(self) -> None:
        for model in (
            "qwen3:4b", "Qwen3-4B-Thinking-2507", "Qwen3-30B-A3B",
            "Qwen3-4B-Instruct-25070", "Qwen3-4B-Instruct-2507-thinking",
            "Qwen3-4B-Instruct-2507-GGUF:custom", "Qwen3-8B-Instruct-2507",
            "Qwen3.5-4B-Instruct-2507", "Qwen4-4B-Instruct-2507",
            "qwen3:8b-instruct", "qwen3-4b-instruct", "qwen3:30b-thinking",
        ):
            with self.subTest(model=model):
                profile = local_model_profile(model)
                self.assertTrue(profile["supports_reasoning_effort"])
                self.assertTrue(profile["preserve_thinking"])
                self.assertIn("--reasoning-parser", engine_launch_recipes(model)["vllm"])
        coder = local_model_profile("Qwen/Qwen3-Coder-30B-A3B-Instruct")
        self.assertEqual(coder["recommended_sampling"]["non_thinking"]["temperature"], 0.2)
        self.assertEqual(coder["tool_parsers"]["vllm"], "qwen3_coder")

    @patch.dict(os.environ, {"OMH_LOCAL_MIDDLEWARE": "on"})
    def test_request_defaults_strip_effort_and_leave_explicit_sampling_alone(self) -> None:
        model = "Qwen/Qwen3-4B-Instruct-2507"
        result = local_llm_request_middleware(
            request={"model": model, "reasoning_effort": "high", "extra_body": {"reasoning_effort": "low"}},
            provider="vllm",
        )
        self.assertIsNotNone(result)
        request = result["request"]
        self.assertEqual((request["temperature"], request["top_p"]), (0.7, 0.8))
        self.assertNotIn("reasoning_effort", request)
        self.assertNotIn("reasoning_effort", request.get("extra_body", {}))
        self.assertNotIn("chat_template_kwargs", request.get("extra_body", {}))
        self.assertIsNone(local_llm_request_middleware(
            request={"model": model, "temperature": 0.0, "top_p": 0.9}, provider="vllm",
        ))


class Ministral3InstructProfileTests(unittest.TestCase):
    @patch.dict(os.environ, {"OMH_LOCAL_MIDDLEWARE": "on"})
    def test_instruct_2512_uses_mistral_tools_and_low_temperature(self) -> None:
        for model in (
            "mistralai/Ministral-3-3B-Instruct-2512",
            "Ministral-3-8B-Instruct-2512-BF16",
            "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf",
        ):
            with self.subTest(model=model):
                profile = local_model_profile(model)
                self.assertEqual(profile["family"], "mistral")
                self.assertFalse(profile["supports_reasoning_effort"])
                self.assertFalse(profile["preserve_thinking"])
                recipe = engine_launch_recipes(model)["vllm"]
                self.assertIn("--tool-call-parser mistral", recipe)
                self.assertNotIn("--reasoning-parser", recipe)
                result = local_llm_request_middleware(
                    request={"model": model, "reasoning_effort": "high"}, provider="vllm",
                )
                self.assertIsNotNone(result)
                self.assertEqual(result["request"], {"model": model, "temperature": 0.05, "top_p": 0.95})
                self.assertIsNone(local_llm_request_middleware(
                    request={"model": model, "temperature": 0.4, "top_p": 0.9}, provider="vllm",
                ))

    def test_reasoning_and_unknown_variants_do_not_inherit_instruct_settings(self) -> None:
        for model in (
            "mistralai/Ministral-3-8B-Reasoning-2512", "ministral-3-8b-instruct",
            "ministral-3-8b-instruct-25120", "ministral-3-8b-instruct-2512-reasoning",
            "ministral-3-12b-instruct-2512", "ministral-3:8b",
        ):
            with self.subTest(model=model):
                profile = local_model_profile(model)
                self.assertEqual(profile["family"], "generic")
                self.assertEqual(profile["recommended_sampling"], {})
        mistral = local_model_profile("mistral:7b")
        self.assertEqual(mistral["recommended_sampling"]["non_thinking"]["temperature"], 0.2)

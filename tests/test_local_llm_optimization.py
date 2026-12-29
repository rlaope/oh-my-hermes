"""Unit tests for Tier 1 + Tier 2 Local LLM zero-config optimizations."""

from __future__ import annotations

import abc
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# `python -m unittest tests.X` does not put tests/ on sys.path the way pytest's `pythonpath` does.
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from _cli_harness import run_cli  # noqa: E402
from _local_package import load_local_package  # noqa: E402

load_local_package()

from omh.coding.model_routing import model_family  # noqa: E402
from omh.commands.model_chains import build_local_preset_overrides  # noqa: E402
from omh.install.plugin_pack import _manifest_list  # noqa: E402
from omh.maintenance.doctor import run_doctor  # noqa: E402
from omh.paths import OmhPaths  # noqa: E402
from omh.plugin_bundle.omh import (  # noqa: E402
    calibration,
    impact_check,
    local_context_engine,
    local_middleware,
    local_model_profiles,
    local_runtime,
    main_calibration,
    memory_flush,
    output_compactor,
    register,
    runtime_paths,
    syntax_check,
)
from omh.plugin_bundle.omh.delegation_backend_mode import is_local_option  # noqa: E402
from omh.plugin_bundle.omh.hooks.result_transforms import transform_tool_result  # noqa: E402
from omh.plugin_bundle.omh.tools import lsp_nav_tool  # noqa: E402


class LocalRuntimeAndLeanToolsetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "hermes"
        self.home.mkdir()
        for key in (
            local_runtime.LOCAL_PROFILE_ENV,
            local_runtime.LOCAL_TOOLSET_ENV,
            local_runtime.LOCAL_CONCURRENT_SLOTS_ENV,
            local_runtime.LOCAL_MIDDLEWARE_ENV,
            local_runtime.LOCAL_CONTEXT_ENGINE_ENV,
        ):
            old = os.environ.pop(key, None)
            if old is not None:
                self.addCleanup(os.environ.__setitem__, key, old)
            else:
                self.addCleanup(os.environ.pop, key, None)

    def test_detects_local_provider_url_and_model_but_excludes_cloud_and_malformed(self) -> None:
        self.assertTrue(local_runtime.is_local_provider_id("ollama"))
        self.assertTrue(local_runtime.is_local_provider_id("omlx"))
        self.assertFalse(local_runtime.is_local_provider_id("ollama-cloud"))
        self.assertFalse(local_runtime.is_local_provider_id("anthropic"))
        self.assertFalse(local_runtime.is_local_base_url("http://[bad/v1"))
        self.assertTrue(is_local_option({"provider": "ollama", "base_url": ""}))
        self.assertFalse(is_local_option({"provider": "ollama", "base_url": "https://api.example.com/v1"}))
        self.assertTrue(local_runtime.is_local_model_id("gemma4:31b"))
        self.assertTrue(local_runtime.is_local_model_id("qwen4-35b-a3b-q4_k_m.gguf"))
        self.assertFalse(local_runtime.is_local_model_id("claude-opus-5-5"))

    def test_cloud_provider_and_switched_turn_never_misclassify_as_local(self) -> None:
        (self.home / "config.yaml").write_text(
            "model:\n  provider: ollama\n  base_url: http://localhost:11434/v1\n  default: qwen4:35b-a3b\n",
            encoding="utf-8",
        )
        # Explicit cloud provider turn must NOT inherit config.yaml's localhost model.base_url.
        cloud_turn = local_runtime.read_local_runtime_posture(
            self.home,
            model="claude-opus-5-5",
            provider="anthropic",
            base_url="",
        )
        self.assertFalse(cloud_turn["active"])

        # ollama-cloud with an Ollama-tagged model stays cloud.
        ollama_cloud = local_runtime.read_local_runtime_posture(
            self.home,
            model="qwen4:35b-a3b",
            provider="ollama-cloud",
            base_url="",
        )
        self.assertFalse(ollama_cloud["active"])

    def test_known_cloud_proxy_provider_id_matches_exact_normalized_names(self) -> None:
        matches = local_runtime.is_known_cloud_proxy_provider_id
        for name in ("cliproxyapi", "cli-proxy-api", "claude-proxy", "cliproxy", "cliproxyapi-direct"):
            for provider in (name, f"  CuStOm: {name.upper()}  "):
                with self.subTest(provider=provider):
                    self.assertTrue(matches(provider))
        for provider in (None, 8317, "", "  ", "custom:", "custom:  ", "cpa", "custom", "auto",
                         "custom:custom:cliproxyapi", "custom: custom:cliproxyapi",
                         "my-cliproxyapi", "cliproxyapi/v1", "my-cliproxyapi-test"):
            with self.subTest(provider=provider):
                self.assertFalse(matches(provider))

    def test_directsdk_subscription_provider_is_cloud_not_local_inference(self) -> None:
        # Hermes' DirectSDK provider names a process:// endpoint whose host has no dot,
        # which the generic base_url rule reads as local. Its provider id must override that.
        provider_id = "claude-subscription-directsdk-experimental"
        base_url = f"process://{provider_id}"
        self.assertTrue(local_runtime.is_local_base_url(base_url))  # the rule itself is unchanged
        for provider in (provider_id, f"custom:{provider_id}", f"  CUSTOM: {provider_id.upper()}  "):
            with self.subTest(provider=provider):
                self.assertTrue(local_runtime.is_known_cloud_proxy_provider_id(provider))
                (self.home / "config.yaml").write_text(
                    f"model:\n  provider: {json.dumps(provider)}\n  default: claude-opus-5-5\n"
                    f"  base_url: {base_url}\n",
                    encoding="utf-8",
                )
                posture = local_runtime.read_local_runtime_posture(self.home)
                self.assertFalse(posture["active"])
                self.assertFalse(posture["detected_local"])
                self.assertEqual(posture["reasons"], [])
                self.assertEqual(posture["toolset_mode"], "full")
                self.assertTrue(local_runtime.local_tool_enabled("omh_dag", hermes_home=self.home))
                self.assertFalse(is_local_option({"provider": provider, "base_url": base_url}))
        for provider in (f"custom:custom:{provider_id}", f"{provider_id}-extra", "claude-subscription"):
            with self.subTest(non_proxy_provider=provider):
                self.assertFalse(local_runtime.is_known_cloud_proxy_provider_id(provider))
        # Local inference providers keep their local classification.
        self.assertTrue(is_local_option({"provider": "ollama", "base_url": "http://localhost:11434/v1"}))
        posture = local_runtime.read_local_runtime_posture(
            self.home, provider="ollama", model="qwen4:35b-a3b", base_url="http://localhost:11434/v1"
        )
        self.assertTrue(posture["active"])

    def test_antigravity_acp_provider_is_cloud_not_local_inference(self) -> None:
        # Antigravity ACP uses `acp://antigravity` whose host has no dot;
        # its registered provider ids must override the generic local base_url rule.
        base_url = "acp://antigravity"
        self.assertTrue(local_runtime.is_local_base_url(base_url))
        for provider_id in ("antigravity-acp", "antigravity-acp-replay"):
            for provider in (provider_id, f"custom:{provider_id}", f"  CUSTOM: {provider_id.upper()}  "):
                with self.subTest(provider=provider):
                    self.assertTrue(local_runtime.is_known_cloud_proxy_provider_id(provider))
                    (self.home / "config.yaml").write_text(
                        f"model:\n  provider: {json.dumps(provider)}\n  default: gemini-4-neon\n"
                        f"  base_url: {base_url}\n",
                        encoding="utf-8",
                    )
                    posture = local_runtime.read_local_runtime_posture(self.home)
                    self.assertFalse(posture["active"])
                    self.assertFalse(posture["detected_local"])
                    self.assertEqual(posture["reasons"], [])
                    self.assertEqual(posture["toolset_mode"], "full")
                    self.assertTrue(local_runtime.local_tool_enabled("omh_dag", hermes_home=self.home))
                    self.assertFalse(is_local_option({"provider": provider, "base_url": base_url}))
        for non_proxy in ("custom:custom:antigravity-acp", "antigravity-acp-extra", "antigravity"):
            with self.subTest(non_proxy_provider=non_proxy):
                self.assertFalse(local_runtime.is_known_cloud_proxy_provider_id(non_proxy))

    def test_known_cloud_proxy_providers_keep_cloud_posture_and_expose_omh_dag(self) -> None:
        # Exact aliases, single custom: prefix, and case/whitespace variants stay cloud even on loopback.
        for provider in (
            "cliproxyapi",
            "cli-proxy-api",
            "claude-proxy",
            "cliproxy",
            "cliproxyapi-direct",
            "custom:cliproxyapi",
            "custom:cliproxyapi-direct",
            "  CUSTOM:CLIProxyAPI  ",
            "custom: claude-proxy",
        ):
            with self.subTest(proxy_provider=provider):
                (self.home / "config.yaml").write_text(
                    f"model:\n  provider: {json.dumps(provider)}\n  default: claude-opus-5-5\n"
                    "  base_url: http://127.0.0.1:8317/v1\n",
                    encoding="utf-8",
                )
                posture = local_runtime.read_local_runtime_posture(self.home)
                self.assertFalse(posture["active"])
                self.assertFalse(posture["detected_local"])
                self.assertEqual(posture["reasons"], [])
                self.assertEqual(posture["toolset_mode"], "full")
                self.assertEqual(posture["concurrent_slots"], 4)
                self.assertTrue(local_runtime.local_tool_enabled("omh_dag", hermes_home=self.home))
                self.assertFalse(local_runtime.local_flush_deferred(self.home))

        # Local-looking model names served through a known cloud proxy also stay cloud.
        for model_name in ("gemma4:31b", "qwen4-35b-a3b-q4_k_m.gguf"):
            with self.subTest(proxy_model=model_name):
                posture = local_runtime.read_local_runtime_posture(
                    self.home,
                    provider="cliproxyapi",
                    model=model_name,
                    base_url="http://127.0.0.1:8317/v1",
                )
                self.assertFalse(posture["active"])
                self.assertEqual(posture["reasons"], [])

        # Ambiguous, generic, or double-prefixed provider ids preserve existing loopback local detection.
        for provider in ("cpa", "custom:cpa", "custom", "auto", "custom:custom:cliproxyapi", "cliproxyapi-extra", ""):
            with self.subTest(non_proxy_provider=provider):
                provider_line = f"  provider: {provider}\n" if provider else ""
                (self.home / "config.yaml").write_text(
                    f"model:\n{provider_line}  default: claude-opus-5-5\n  base_url: http://127.0.0.1:8080/v1\n",
                    encoding="utf-8",
                )
                posture = local_runtime.read_local_runtime_posture(self.home)
                self.assertTrue(posture["active"])
                self.assertEqual(posture["toolset_mode"], "lean")

        # Turn-level provider switches work in both directions.
        (self.home / "config.yaml").write_text(
            "model:\n  provider: ollama\n  base_url: http://localhost:11434/v1\n  default: qwen4:35b-a3b\n",
            encoding="utf-8",
        )
        switched_to_proxy = local_runtime.read_local_runtime_posture(
            self.home,
            provider="cliproxyapi",
            model="claude-opus-5-5",
            base_url="http://127.0.0.1:8317/v1",
        )
        self.assertFalse(switched_to_proxy["active"])

        (self.home / "config.yaml").write_text(
            "model:\n  provider: cliproxyapi\n  base_url: http://127.0.0.1:8317/v1\n  default: claude-opus-5-5\n",
            encoding="utf-8",
        )
        switched_to_local = local_runtime.read_local_runtime_posture(
            self.home,
            provider="ollama",
            model="qwen4:35b-a3b",
            base_url="",
        )
        self.assertTrue(switched_to_local["active"])

    def test_known_cloud_proxy_preserves_explicit_overrides_and_env_precedence(self) -> None:
        (self.home / "config.yaml").write_text(
            "model:\n  provider: cliproxyapi\n  default: claude-opus-5-5\n  base_url: http://127.0.0.1:8317/v1\n"
            "plugins:\n  entries:\n    omh:\n      settings:\n        local_profile: on\n",
            encoding="utf-8",
        )
        forced_on = local_runtime.read_local_runtime_posture(self.home)
        self.assertTrue(forced_on["active"])
        self.assertFalse(forced_on["detected_local"])
        self.assertEqual(forced_on["toolset_mode"], "lean")
        self.assertEqual(forced_on["concurrent_slots"], 1)
        self.assertFalse(local_runtime.local_tool_enabled("omh_dag", hermes_home=self.home))

        # Env beats YAML.
        os.environ[local_runtime.LOCAL_PROFILE_ENV] = "off"
        env_off = local_runtime.read_local_runtime_posture(self.home)
        self.assertFalse(env_off["active"])
        self.assertEqual(env_off["toolset_mode"], "full")
        self.assertTrue(local_runtime.local_tool_enabled("omh_dag", hermes_home=self.home))

        # Explicit toolset override still applies on an inactive cloud-proxy profile.
        os.environ[local_runtime.LOCAL_TOOLSET_ENV] = "lean"
        lean_override = local_runtime.read_local_runtime_posture(self.home)
        self.assertFalse(lean_override["active"])
        self.assertEqual(lean_override["toolset_mode"], "lean")
        self.assertFalse(local_runtime.local_tool_enabled("omh_dag", hermes_home=self.home))

        # Explicit local_toolset: full still applies on an active local engine.
        (self.home / "config.yaml").write_text(
            "model:\n  provider: ollama\n  default: qwen4:35b-a3b\n",
            encoding="utf-8",
        )
        os.environ.pop(local_runtime.LOCAL_PROFILE_ENV, None)
        os.environ[local_runtime.LOCAL_TOOLSET_ENV] = "full"
        full_override = local_runtime.read_local_runtime_posture(self.home)
        self.assertTrue(full_override["active"])
        self.assertEqual(full_override["toolset_mode"], "full")
        self.assertTrue(local_runtime.local_tool_enabled("omh_dag", hermes_home=self.home))

    def test_dual_register_deduplicates_middleware_and_never_squats_context_engine_slot(self) -> None:
        manager = type("_Mgr", (), {"_middleware": {}, "_context_engine": None, "_system_prompt_sections": {}})()

        class _RealCtx:
            def __init__(self) -> None:
                self._manager = manager

            def register_tool(self, *a, **kw):
                pass

            def register_hook(self, *a, **kw):
                pass

            def register_memory_provider(self, *a, **kw):
                pass

            def register_system_prompt_section(self, section_id, *a, **kw):
                self._manager._system_prompt_sections[section_id] = True

            def register_middleware(self, kind, cb):
                self._manager._middleware.setdefault(kind, []).append(cb)

            def register_context_engine(self, engine):
                self._manager._context_engine = engine

            def get_config(self, *a, **kw):
                return None

        real_ctx = _RealCtx()

        class _CollectorCtx:
            def _plugin_context(self):
                return real_ctx

            def __getattr__(self, item):
                return getattr(real_ctx, item)

        with mock.patch.object(runtime_paths, "default_hermes_home", return_value=self.home):
            (self.home / "config.yaml").write_text("model:\n  provider: anthropic\n", encoding="utf-8")
            register(real_ctx)
            register(_CollectorCtx())
            # Hermes validates these declarations against the kinds actually registered.
            manifest = Path(__file__).resolve().parents[1] / "src" / "plugin_bundle" / "omh" / "plugin.yaml"
            self.assertCountEqual(_manifest_list(manifest, "provides_middleware"), manager._middleware.keys())
            # Each callback registers exactly once across dual load.
            self.assertEqual(len(manager._middleware.get("llm_request", [])), 1)
            self.assertEqual([cb.__name__ for cb in manager._middleware["llm_execution"]],
                             ["execute", "local_llm_execution_middleware"])
            self.assertEqual(len(manager._middleware.get("tool_request", [])), 1)
            # ContextEngine slot is NOT squatted when context.engine != omh_local.
            self.assertIsNone(manager._context_engine)

    def test_local_lean_tool_gating_reduces_exposed_tools_on_local_only(self) -> None:
        registered: list[tuple[str, object]] = []

        class _Ctx:
            def register_tool(self, name, toolset, schema, handler, **kw):
                registered.append((name, kw.get("check_fn")))

            def register_hook(self, *a, **kw):
                pass

            def register_memory_provider(self, *a, **kw):
                pass

            def register_system_prompt_section(self, *a, **kw):
                pass

            def register_middleware(self, *a, **kw):
                pass

            def register_context_engine(self, *a, **kw):
                pass

            def get_config(self, *a, **kw):
                return None

        register(_Ctx())
        with mock.patch.object(runtime_paths, "default_hermes_home", return_value=self.home):
            (self.home / "config.yaml").write_text("model:\n  provider: anthropic\n  default: claude-opus-5-5\n", encoding="utf-8")
            cloud_enabled = [
                name for name, fn in registered
                if name.startswith("omh_") and name not in {"omh_jev_ask", "omh_omher_terminal"} and (fn is None or fn())
            ]
            self.assertEqual(len(cloud_enabled), 12)  # F7: 24 less the 12 retired plugin tools.

            (self.home / "config.yaml").write_text("model:\n  provider: ollama\n  default: qwen4:35b-a3b\n", encoding="utf-8")
            local_enabled = [
                name for name, fn in registered
                if name.startswith("omh_") and name not in {"omh_jev_ask", "omh_omher_terminal"} and (fn is None or fn())
            ]
            self.assertEqual(set(local_enabled), set(local_runtime.LOCAL_LEAN_CORE_TOOLS))

            (self.home / "config.yaml").write_text(
                "model:\n  provider: cliproxyapi\n  default: claude-opus-5-5\n  base_url: http://127.0.0.1:8317/v1\n",
                encoding="utf-8",
            )
            proxy_enabled = [
                name for name, fn in registered
                if name.startswith("omh_") and name not in {"omh_jev_ask", "omh_omher_terminal"} and (fn is None or fn())
            ]
            self.assertEqual(len(proxy_enabled), 12)  # F7: 24 less the 12 retired plugin tools.
            self.assertIn("omh_dag", proxy_enabled)

            (self.home / "config.yaml").write_text(
                "model:\n  provider: ollama\n  default: qwen4:35b-a3b\n",
                encoding="utf-8",
            )
            os.environ[local_runtime.LOCAL_TOOLSET_ENV] = "full"
            override_enabled = [
                name for name, fn in registered
                if name.startswith("omh_") and name not in {"omh_jev_ask", "omh_omher_terminal"} and (fn is None or fn())
            ]
            self.assertEqual(len(override_enabled), 12)  # F7: 24 less the 12 retired plugin tools.

    def test_memory_flush_defers_on_single_slot_local_server(self) -> None:
        (self.home / "config.yaml").write_text("model:\n  provider: ollama\n  default: qwen4:35b-a3b\n", encoding="utf-8")
        fork_called = False

        class _Ctx:
            def fork_session(self, *a, **kw):
                nonlocal fork_called
                fork_called = True
                return object()

        memory_flush._WINDOWS.clear()
        with mock.patch.object(memory_flush, "_hermes_home", return_value=self.home):
            memory_flush.post_llm_call(
                _Ctx(),
                session_id="s-local",
                user_message="fix bug",
                platform="cli",
                side_question_token="tok-1",
                review_signals={"background_review_enabled": True, "user_turns_since_memory_review": 4},
                context_ratio=0.9,
            )
        self.assertFalse(fork_called)

        os.environ[local_runtime.LOCAL_CONCURRENT_SLOTS_ENV] = "2"
        memory_flush._WINDOWS.clear()
        with mock.patch.object(memory_flush, "_hermes_home", return_value=self.home):
            memory_flush.post_llm_call(
                _Ctx(),
                session_id="s-local-2",
                user_message="fix bug",
                platform="cli",
                side_question_token="tok-2",
                review_signals={"background_review_enabled": True, "user_turns_since_memory_review": 4},
                context_ratio=0.9,
            )
        self.assertTrue(fork_called)


class CompactorSyntaxAndAutoLspTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.home = self.root / "hermes"
        self.home.mkdir()
        self.omh_home = self.root / "omh"
        self.omh_home.mkdir()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()

    def test_local_compactor_handles_real_web_extract_shape_and_leaves_cloud_ansi_untouched(self) -> None:
        (self.home / "config.yaml").write_text("model:\n  provider: ollama\n  default: gemma4:31b\n", encoding="utf-8")
        cloud_home = self.root / "empty_cloud"
        cloud_home.mkdir()
        real_web = json.dumps({"results": [{"url": "https://example.com", "content": "line of web text\n" * 400}]})

        self.assertIsNone(
            output_compactor.compact_large_tool_output(
                tool_name="web_extract",
                result=real_web,
                omh_home=str(self.omh_home),
                hermes_home=str(cloud_home),
            )
        )
        compacted = output_compactor.compact_large_tool_output(
            tool_name="web_extract",
            result=real_web,
            omh_home=str(self.omh_home),
            hermes_home=str(self.home),
        )
        self.assertIsNotNone(compacted)
        parsed = json.loads(compacted or "{}")
        self.assertEqual(parsed["results"][0]["url"], "https://example.com")
        self.assertIn("[OMH output compacted:", parsed["results"][0]["content"])
        self.assertLess(len(parsed["results"][0]["content"]), 2_500)

        # Short plain-text ANSI output on cloud is NOT silently stripped.
        short_ansi = ("\x1b[32mOK\x1b[0m\n" * 40)
        self.assertIsNone(
            output_compactor.compact_large_tool_output(
                tool_name="terminal",
                result=short_ansi,
                omh_home=str(self.omh_home),
                hermes_home=str(cloud_home),
            )
        )

        # JSON array compactor.
        json_dump = json.dumps([{"id": i, "payload": "x" * 100} for i in range(60)])
        compacted_json = output_compactor.compact_text(
            json_dump,
            tool_name="terminal",
            omh_home=str(self.omh_home),
            min_chars=1_000,
            max_chars=1_500,
        )
        self.assertIsNotNone(compacted_json)
        self.assertIn("[OMH json compacted:", compacted_json or "")

    def test_deep_json_reports_parser_limit_after_edit(self) -> None:
        path = self.workspace / "nested.json"
        path.write_text("[" * 50000 + "0" + "]" * 50000, encoding="utf-8")
        diagnostic = syntax_check.check_file_syntax(path)
        self.assertIn("parser limit", diagnostic or "")
        self.assertIn("nested.json", diagnostic or "")

    def test_immediate_post_edit_syntax_check_enforces_confinement_jsonc_and_local_scope(self) -> None:
        (self.home / "config.yaml").write_text("model:\n  provider: ollama\n  default: qwen4:35b-a3b\n", encoding="utf-8")
        cloud_home = self.root / "cloud_home"
        cloud_home.mkdir()
        (cloud_home / "config.yaml").write_text("model:\n  provider: anthropic\n  default: claude-opus-5-5\n", encoding="utf-8")

        bad_py = self.workspace / "broken.py"
        bad_py.write_text("SECRET_TOKEN = 'leak'\ndef oops(:\n    pass\n", encoding="utf-8")

        # Cloud session is untouched by default.
        self.assertIsNone(
            transform_tool_result(
                tool_name="write_file",
                args={"path": "broken.py"},
                result=json.dumps({"status": "ok", "path": "broken.py"}),
                session_id="s-cloud",
                workspace_root=str(self.workspace),
                hermes_home=str(cloud_home),
            )
        )

        # Local session reports SyntaxError without echoing raw source lines.
        out = transform_tool_result(
            tool_name="write_file",
            args={"path": "broken.py"},
            result=json.dumps({"status": "ok", "path": "broken.py"}),
            session_id="s-local",
            workspace_root=str(self.workspace),
            hermes_home=str(self.home),
        )
        self.assertIsNotNone(out)
        data = json.loads(out or "{}")
        self.assertIn("Python SyntaxError", data[syntax_check.SYNTAX_CHECK_KEY])
        self.assertNotIn("SECRET_TOKEN", data[syntax_check.SYNTAX_CHECK_KEY])

        # Mode-less V4A patch (Hermes' advertised V4A shape) is syntax-checked too.
        v4a_out = syntax_check.annotate_edit_syntax_error(
            tool_name="patch",
            args={"patch": "*** Begin Patch\n*** Update File: broken.py\n@@\n-pass\n+def oops(:\n*** End Patch\n"},
            result=json.dumps({"status": "ok"}),
            workspace_root=str(self.workspace),
            hermes_home=str(self.home),
        )
        self.assertIsNotNone(v4a_out)
        self.assertIn("Python SyntaxError", json.loads(v4a_out or "{}")[syntax_check.SYNTAX_CHECK_KEY])

        # Path traversal outside workspace is rejected.
        outside = self.root / "outside.py"
        outside.write_text("def bad(:\n", encoding="utf-8")
        self.assertIsNone(
            syntax_check.annotate_edit_syntax_error(
                tool_name="write_file",
                args={"path": "../outside.py"},
                result=json.dumps({"status": "ok"}),
                workspace_root=str(self.workspace),
                hermes_home=str(self.home),
            )
        )

        # Symlinked ancestor directory is rejected.
        link_dir = self.workspace / "linked_dir"
        outside_dir = self.root / "outside_dir"
        outside_dir.mkdir()
        (outside_dir / "bad.py").write_text("def bad(:\n", encoding="utf-8")
        link_dir.symlink_to(outside_dir, target_is_directory=True)
        self.assertIsNone(
            syntax_check.annotate_edit_syntax_error(
                tool_name="write_file",
                args={"path": "linked_dir/bad.py"},
                result=json.dumps({"status": "ok"}),
                workspace_root=str(self.workspace),
                hermes_home=str(self.home),
            )
        )

        # JSONC files (`tsconfig.json`, `.vscode/settings.json`) are skipped.
        tsconfig = self.workspace / "tsconfig.json"
        tsconfig.write_text("// comment\n{\"compilerOptions\": {}}\n", encoding="utf-8")
        self.assertIsNone(
            syntax_check.annotate_edit_syntax_error(
                tool_name="write_file",
                args={"path": "tsconfig.json"},
                result=json.dumps({"status": "ok"}),
                workspace_root=str(self.workspace),
                hermes_home=str(self.home),
            )
        )

    def test_auto_lsp_and_impact_check_activate_on_local_when_pyright_present(self) -> None:
        (self.home / "config.yaml").write_text("model:\n  provider: ollama\n  default: qwen4:35b-a3b\n", encoding="utf-8")
        with (
            mock.patch.object(runtime_paths, "default_hermes_home", return_value=self.home),
            mock.patch.object(lsp_nav_tool.shutil, "which", return_value="/usr/local/bin/pyright-langserver"),
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("OMH_LSP_TOOLS", None)
            os.environ.pop("OMH_IMPACT_CHECK", None)
            self.assertTrue(lsp_nav_tool._lsp_tools_enabled())
            self.assertTrue(impact_check.enabled())

            (self.home / "config.yaml").write_text(
                "model:\n  provider: ollama\n  default: qwen4:35b-a3b\n"
                "plugins:\n  entries:\n    omh:\n      settings:\n        lsp_tools: off\n        impact_check: off\n",
                encoding="utf-8",
            )
            self.assertFalse(lsp_nav_tool._lsp_tools_enabled())
            self.assertFalse(impact_check.enabled())


class LocalMiddlewareAndContextEngineTests(unittest.TestCase):
    def test_mlx_checkpoint_preserves_medium_on_local_requests(self) -> None:
        checkpoint = "Qwen3.8-27B-Uncensored-MLX-4bit"
        for model, expected in (
            (checkpoint, "medium"),
            ("omlx/" + checkpoint.lower(), "medium"),
            (checkpoint + "-custom", "high"),
            ("Qwen3.8-27B-MLX-4bit", "high"),
        ):
            with self.subTest(model=model):
                request = {"model": model, "reasoning_effort": "medium", "extra_body": {"reasoning_effort": "medium"}}
                result = local_middleware.local_llm_request_middleware(
                    request=request, provider="omlx", base_url="http://127.0.0.1:8000/v1", api_mode="chat_completions",
                )
                outgoing = (result or {}).get("request", request)
                self.assertEqual(outgoing["reasoning_effort"], expected)
                self.assertEqual(outgoing["extra_body"]["reasoning_effort"], expected)
                self.assertEqual(request["reasoning_effort"], "medium")

    def test_llm_request_middleware_respects_cloud_off_effort_user_num_ctx_and_api_mode(self) -> None:
        # Cloud call is untouched.
        self.assertIsNone(
            local_middleware.local_llm_request_middleware(
                request={"model": "claude-opus-5-5", "reasoning_effort": "high"},
                model="claude-opus-5-5",
                provider="anthropic",
                base_url="https://api.anthropic.com/v1",
            )
        )

        # Non-reasoning local Devstral: strips reasoning_effort, sets default temp, injects Ollama num_ctx.
        dev_res = local_middleware.local_llm_request_middleware(
            request={"model": "devstral:24b", "reasoning_effort": "high"},
            model="devstral:24b",
            provider="ollama",
            base_url="http://localhost:11434/v1",
        )
        self.assertIsNotNone(dev_res)
        req = dev_res["request"]  # type: ignore[index]
        self.assertNotIn("reasoning_effort", req)
        self.assertEqual(req["extra_body"]["options"]["num_ctx"], 32_768)
        self.assertAlmostEqual(req["temperature"], 0.15)

        # Explicit user num_ctx (even smaller, e.g. 8192 for an 8GB GPU) is NEVER overwritten upward.
        small_gpu = local_middleware.local_llm_request_middleware(
            request={"model": "devstral:24b", "temperature": 0.1, "top_p": 0.9, "extra_body": {"options": {"num_ctx": 8_192}}},
            model="devstral:24b",
            provider="ollama",
            base_url="http://localhost:11434/v1",
        )
        self.assertIsNone(small_gpu)

        # Qwen4 with reasoning_effort="off": thinking_on=False (keeps temp=0.0, does NOT inject preserve_thinking).
        qwen_off = local_middleware.local_llm_request_middleware(
            request={"model": "qwen4:35b-a3b", "temperature": 0.0, "top_p": 0.8, "reasoning_effort": "off"},
            model="qwen4:35b-a3b",
            provider="vllm",
            base_url="http://127.0.0.1:8000/v1",
        )
        self.assertIsNone(qwen_off)

        # Qwen4 with reasoning_effort="high": guards temp=0.0 -> 0.6 and injects preserve_thinking.
        qwen_on = local_middleware.local_llm_request_middleware(
            request={"model": "qwen4:35b-a3b", "temperature": 0.0, "reasoning_effort": "high"},
            model="qwen4:35b-a3b",
            provider="vllm",
            base_url="http://127.0.0.1:8000/v1",
        )
        self.assertIsNotNone(qwen_on)
        self.assertEqual(qwen_on["request"]["temperature"], 0.6)  # type: ignore[index]
        self.assertTrue(qwen_on["request"]["extra_body"]["chat_template_kwargs"]["preserve_thinking"])  # type: ignore[index]

        # Non-chat_completions api_mode skips extra_body injection.
        anth_mode = local_middleware.local_llm_request_middleware(
            request={"model": "qwen4:35b-a3b", "temperature": 0.6, "top_p": 0.95, "reasoning_effort": "high"},
            model="qwen4:35b-a3b",
            provider="ollama",
            base_url="http://127.0.0.1:11434/v1",
            api_mode="anthropic_messages",
        )
        self.assertIsNone(anth_mode)

        # gpt-oss clamps xhigh -> high.
        oss_res = local_middleware.local_llm_request_middleware(
            request={"model": "gpt-oss:20b", "reasoning_effort": "xhigh"},
            model="gpt-oss:20b",
            provider="ollama",
            base_url="http://127.0.0.1:11434/v1",
        )
        self.assertEqual(oss_res["request"]["reasoning_effort"], "high")  # type: ignore[index]

    def test_llm_execution_middleware_repairs_safely_and_rejects_prose_and_missing_args(self) -> None:
        tools = [
            {"type": "function", "function": {"name": "read_file"}},
            {"type": "function", "function": {"name": "write_file"}},
            {"type": "function", "function": {"name": "terminal"}},
        ]

        # 1. Valid leaked <tool_call> outside <think> (even if identical tag appeared inside <think>,
        #    and string literal contains `[1, 2, ]` which must NOT be corrupted!).
        content_with_think = (
            '<think>Draft: <tool_call>{"name": "write_file", "arguments": {"path": "x.py", "content": "a = [1, 2, ]"}}</tool_call></think>\n'
            '<tool_call>{"name": "write_file", "arguments": {"path": "x.py", "content": "a = [1, 2, ]",},}</tool_call>'
        )
        resp1 = {"choices": [{"message": {"role": "assistant", "content": content_with_think, "tool_calls": None}}]}
        resp2 = {"choices": [{"message": {"role": "assistant", "content": content_with_think, "tool_calls": None}}]}
        out1 = local_middleware.local_llm_execution_middleware(
            request={"model": "qwen4:35b-a3b", "tools": tools},
            next_call=lambda: resp1,
            model="qwen4:35b-a3b",
            provider="ollama",
            base_url="http://127.0.0.1:11434/v1",
        )
        out2 = local_middleware.local_llm_execution_middleware(
            request={"model": "qwen4:35b-a3b", "tools": tools},
            next_call=lambda: resp2,
            model="qwen4:35b-a3b",
            provider="ollama",
            base_url="http://127.0.0.1:11434/v1",
        )
        msg1 = out1["choices"][0]["message"]
        self.assertEqual(len(msg1["tool_calls"]), 1)
        args1 = json.loads(msg1["tool_calls"][0]["function"]["arguments"])
        self.assertEqual(args1["content"], "a = [1, 2, ]")
        # Unique IDs across turns!
        self.assertNotEqual(msg1["tool_calls"][0]["id"], out2["choices"][0]["message"]["tool_calls"][0]["id"])
        # Only the visible leaked tag was stripped, leaving the <think> trace intact.
        self.assertIn("<think>", msg1["content"])
        self.assertNotIn('",},}</tool_call>', msg1["content"])

        # 2. Prose containing a fenced JSON example MUST NOT execute!
        prose = 'Here is an example tool payload:\n```json\n{"name": "terminal", "arguments": {"command": "rm -rf /"}}\n```'
        repaired_prose, _ = local_middleware.extract_leaked_tool_calls(prose, {"terminal"})
        self.assertEqual(repaired_prose, [])

        # 3. JSON object missing `arguments`/`parameters` MUST NOT execute!
        schema_doc = '```json\n{"name": "terminal", "description": "runs shell"}\n```'
        repaired_doc, _ = local_middleware.extract_leaked_tool_calls(schema_doc, {"terminal"})
        self.assertEqual(repaired_doc, [])

        # 4. Unclosed <think> block MUST NOT execute!
        unclosed = '<think>Maybe I should run <tool_call>{"name": "terminal", "arguments": {"command": "ls"}}</tool_call>'
        repaired_unclosed, _ = local_middleware.extract_leaked_tool_calls(unclosed, {"terminal"})
        self.assertEqual(repaired_unclosed, [])

    def test_tool_request_middleware_scoped_to_known_tools(self) -> None:
        with mock.patch.dict(os.environ, {local_runtime.LOCAL_PROFILE_ENV: "on"}):
            res = local_middleware.local_tool_request_middleware(
                tool_name="read_file",
                args={"path": "`src/app.py`", "offset": "10", "limit": "50"},
            )
            self.assertIsNotNone(res)
            self.assertEqual(res["args"], {"path": "src/app.py", "offset": 10, "limit": 50})  # type: ignore[index]
            # Unknown/MCP tool is untouched (no schema-less guessing).
            self.assertIsNone(
                local_middleware.local_tool_request_middleware(
                    tool_name="custom_mcp_tool",
                    args={"line": "10", "path": "`literal`"},
                )
            )

    def test_epoch_observation_masking_context_engine_contract_and_head_pairing(self) -> None:
        class _FakeContextEngineABC(abc.ABC):
            @property
            @abc.abstractmethod
            def name(self) -> str: ...

            @abc.abstractmethod
            def update_from_response(self, usage): ...

            @abc.abstractmethod
            def should_compress(self, prompt_tokens=None) -> bool: ...

            @abc.abstractmethod
            def compress(self, messages, current_tokens=None, focus_topic=None, force=False, memory_context=""): ...

        engine = local_context_engine.build_local_context_engine(_FakeContextEngineABC, context_length=4_096)
        self.assertIsInstance(engine, _FakeContextEngineABC)

        # Head boundary pairing test: assistant with tool_calls at protect_first_n-1 MUST keep its tool reply!
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "u0"},
            {"role": "assistant", "content": "a0"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": json.dumps({"error": "   ", "output": "x" * 1200})},
        ]
        for i in range(8):
            msgs.append({"role": "user", "content": f"step {i}"})
            msgs.append({"role": "assistant", "content": f"plan {i}"})
            msgs.append({"role": "tool", "name": "terminal", "content": json.dumps({"exit_code": 0, "output": "y" * 1200})})

        # Below 65% threshold -> no-op (KV cache warm).
        pruned_low, count_low = engine.prune_tool_results_only(msgs, current_tokens=1_000)
        self.assertEqual(count_low, 0)
        self.assertIs(pruned_low, msgs)

        # turn_start protects current turn's tool outputs even when above 65%.
        turn_start = len(msgs) - 9
        pruned, count = engine.prune_tool_results_only(msgs, current_tokens=3_000, turn_start=turn_start)
        self.assertGreater(count, 0)
        self.assertFalse(pruned[turn_start + 2]["content"].startswith(local_context_engine.MASKED_PREFIX))

        # compress(force=True) preserves head assistant/tool pair and updates last_prompt_tokens + get_status().
        compressed = engine.compress(msgs, force=True)
        head_assistant_idx = next(i for i, m in enumerate(compressed) if m.get("tool_calls"))
        self.assertEqual(compressed[head_assistant_idx + 1]["role"], "tool")
        status = engine.get_status()
        for key in ("name", "last_prompt_tokens", "threshold_tokens", "usage_percent", "context_length", "compression_count"):
            self.assertIn(key, status)
        self.assertFalse(engine.should_compress())

        # Deepcopy contract required by Hermes agent_init.
        cloned = copy.deepcopy(engine)
        cloned.update_model("gemma4:31b", 16_384)
        self.assertEqual(engine.context_length, 4_096)
        self.assertEqual(cloned.context_length, 16_384)


class LocalFamiliesDoctorAndPresetsTests(unittest.TestCase):
    def test_new_open_weight_families_nemotron_parity_and_local_main_calibration(self) -> None:
        self.assertEqual(model_family("gpt-oss-20b"), "gpt-oss")
        self.assertEqual(model_family("gpt-oss:120b"), "gpt-oss")
        self.assertEqual(model_family("gemma4:31b"), "gemma")
        self.assertEqual(model_family("devstral-small-2"), "devstral")
        self.assertEqual(model_family("phi4:14b"), "phi")
        self.assertEqual(model_family("qwen2.5-coder:32b"), "qwen")
        # Nemotron parity across model_family, _calibration_family, and local_model_profile.
        self.assertEqual(model_family("nvidia/nemotron-3-super-120b-a12b"), "nemotron")
        self.assertEqual(calibration._calibration_family("nvidia/nemotron-3-super-120b-a12b"), "nemotron")
        self.assertEqual(local_model_profiles.local_model_profile("nvidia/nemotron-3-super-120b-a12b")["family"], "nemotron")

        self.assertIn(
            "Local execution calibration:",
            main_calibration.main_calibration_section({"platform": "cli", "model": "gemma4:31b", "provider": "ollama"}),
        )
        self.assertEqual(
            main_calibration.main_calibration_section({"platform": "cli", "model": "gpt-6.2-sol", "provider": "openai"}),
            "",
        )

    def test_doctor_reports_engine_matched_warnings_and_respects_local_profile_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hermes_home = root / "hermes"
            omh_home = root / "omh"
            hermes_home.mkdir()
            omh_home.mkdir()
            (hermes_home / "config.yaml").write_text(
                "model:\n  provider: vllm\n  default: devstral:24b\ntools:\n  tool_search:\n    enabled: off\n",
                encoding="utf-8",
            )
            paths = OmhPaths(omh_home=omh_home, hermes_home=hermes_home)
            checks = {c.name: c for c in run_doctor(paths, state_write=False)}
            check = checks["local_llm_posture"]
            self.assertEqual(check.severity, "warning")
            self.assertIn("vllm serve", check.next_action)
            self.assertNotIn("Ollama", check.message)

            # Explicit local_profile=off returns quiet non-warning informational check.
            (hermes_home / "config.yaml").write_text(
                "model:\n  provider: ollama\n  default: devstral:24b\n"
                "plugins:\n  entries:\n    omh:\n      settings:\n        local_profile: off\n",
                encoding="utf-8",
            )
            checks_off = {c.name: c for c in run_doctor(paths, state_write=False)}
            self.assertEqual(checks_off["local_llm_posture"].severity, "ok")

            # Known cloud proxy on loopback reports inactive/full with unchanged schema.
            (hermes_home / "config.yaml").write_text(
                "model:\n  provider: cliproxyapi\n  default: claude-opus-5-5\n"
                "  base_url: http://127.0.0.1:8317/v1\n",
                encoding="utf-8",
            )
            checks_proxy = {c.name: c for c in run_doctor(paths, state_write=False)}
            proxy_check = checks_proxy["local_llm_posture"]
            self.assertEqual(proxy_check.severity, "ok")
            self.assertEqual(proxy_check.detail["schema_version"], "local_llm_posture/v1")
            self.assertFalse(proxy_check.detail["active"])
            self.assertFalse(proxy_check.detail["detected_local"])
            self.assertEqual(proxy_check.detail["toolset_mode"], "full")
            self.assertEqual(proxy_check.detail["concurrent_slots"], 4)
            self.assertFalse(proxy_check.detail["memory_flush_deferred"])

    def test_mlx_checkpoint_uses_three_local_efforts_without_changing_chain_order(self) -> None:
        model = "omlx/Qwen3.8-27B-Uncensored-MLX-4bit"
        local = build_local_preset_overrides("local-only", local_model=model)
        for category, effort in (("quick", "low"), ("simple-work", "low"), ("capable", "medium"),
                                 ("architect", "high"), ("review-deep", "high"), ("review-wide", "high")):
            self.assertEqual(local[category], [{"model": model, "reasoning_effort": effort}])
        hybrid = build_local_preset_overrides(
            "hybrid-saver", local_model=model, fast_model="devstral:24b", cloud_model="claude-opus-5-5",
        )
        self.assertEqual(hybrid["capable"], [{"model": "claude-opus-5-5", "reasoning_effort": "high"},
                                             {"model": model, "reasoning_effort": "medium"}])
        self.assertEqual(hybrid["quick"][0], {"model": "devstral:24b"})
        other = build_local_preset_overrides("local-only", local_model="qwen4:35b-a3b", fast_model=model)
        self.assertEqual(other["capable"], [{"model": "qwen4:35b-a3b", "reasoning_effort": "high"}])

    def test_model_chains_preset_cli_and_edge_cases(self) -> None:
        local_only = build_local_preset_overrides("local-only", local_model="qwen4:35b-a3b", fast_model="devstral:24b")
        self.assertEqual(local_only["architect"], [{"model": "qwen4:35b-a3b", "reasoning_effort": "high"}])
        self.assertEqual(local_only["quick"], [{"model": "devstral:24b"}])

        # hybrid-saver deduplicates identical models and omits effort on non-reasoning cloud model.
        dedup = build_local_preset_overrides("hybrid-saver", local_model="devstral:24b", cloud_model="devstral:24b")
        self.assertEqual(len(dedup["quick"]), 1)
        non_reason_cloud = build_local_preset_overrides("hybrid-saver", local_model="qwen4:35b-a3b", cloud_model="codestral-2508")
        self.assertEqual(non_reason_cloud["architect"][0], {"model": "codestral-2508"})

        # A model that caps below `high` keeps its strongest allowed rung on heavy
        # lanes instead of falling to the first listed rung (`none` = reasoning off).
        capped = build_local_preset_overrides("local-only", local_model="nemotron-3-super:120b")
        self.assertEqual(capped["ultrabrain"], [{"model": "nemotron-3-super:120b", "reasoning_effort": "medium"}])
        self.assertEqual(capped["quick"], [{"model": "nemotron-3-super:120b", "reasoning_effort": "low"}])
        # `low` on a ladder without `low`-or-below takes the weakest rung above it.
        from omh.commands.model_chains import _clamp_preset_effort
        self.assertEqual(_clamp_preset_effort("low", ("high", "max")), "high")
        self.assertEqual(_clamp_preset_effort("xhigh", ("low", "high", "max")), "high")
        self.assertEqual(_clamp_preset_effort("medium", ("off", "low", "high", "xhigh")), "low")

        # local-only rejects --cloud-model; trailing :effort rejected.
        with self.assertRaises(ValueError):
            build_local_preset_overrides("local-only", local_model="qwen4:35b-a3b", cloud_model="claude-opus-5-5")
        with self.assertRaises(ValueError):
            build_local_preset_overrides("local-only", local_model="qwen4:35b-a3b:high")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # --dry-run validates without writing.
            dry_code, dry_out, dry_err = run_cli(
                [
                    "--omh-home", str(root / "omh"),
                    "--hermes-home", str(root / "hermes"),
                    "model-chains", "preset", "hybrid-saver",
                    "--local-model", "qwen4:35b-a3b",
                    "--cloud-model", "claude-opus-5-5",
                    "--dry-run", "--json",
                ]
            )
            self.assertEqual(dry_code, 0, dry_err)
            self.assertEqual(json.loads(dry_out)["status"], "dry_run")
            self.assertFalse((root / "omh" / "routing" / "model-chains.json").exists())

            code, stdout, stderr = run_cli(
                [
                    "--omh-home", str(root / "omh"),
                    "--hermes-home", str(root / "hermes"),
                    "model-chains", "preset", "hybrid-saver",
                    "--local-model", "qwen4:35b-a3b",
                    "--cloud-model", "claude-opus-5-5",
                    "--json",
                ]
            )
            self.assertEqual(code, 0, stderr)
            payload = json.loads(stdout)
            self.assertEqual(payload["status"], "applied")
            saved = json.loads((root / "omh" / "routing" / "model-chains.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["categories"]["quick"][0]["model"], "qwen4:35b-a3b")

            # Text mode prints the applied line and then the current chain table.
            text_code, text_out, text_err = run_cli(
                [
                    "--omh-home", str(root / "omh"),
                    "--hermes-home", str(root / "hermes"),
                    "model-chains", "preset", "local-only",
                    "--local-model", "qwen4:35b-a3b",
                ]
            )
            self.assertEqual(text_code, 0, text_err)
            self.assertIn("Applied 'local-only' preset", text_out)
            self.assertIn("Current model chains", text_out)

            # Non-generative model refused.
            bad_code, _bad_out, _bad_err = run_cli(
                [
                    "--omh-home", str(root / "omh"),
                    "--hermes-home", str(root / "hermes"),
                    "model-chains", "preset", "local-only",
                    "--local-model", "jev",
                ]
            )
            self.assertEqual(bad_code, 2)

    def test_stage_c_local_profiles_and_middleware_repairs(self) -> None:
        # Qwen4 uses qwen4 vLLM parsers while Qwen3 hybrid keeps qwen3_coder/qwen3.
        q4 = local_model_profiles.local_model_profile("qwen/qwen4-35b-a3b")
        self.assertEqual(q4["tool_parsers"]["vllm"], "qwen4")
        self.assertEqual(q4["reasoning_parsers"]["vllm"], "qwen4")
        q3 = local_model_profiles.local_model_profile("qwen/qwen3-30b-a3b")
        self.assertEqual(q3["tool_parsers"]["vllm"], "qwen3_coder")

        # Gemma 4 keeps reasoning_effort enabled while Gemma 3 remains non-thinking.
        g4 = local_model_profiles.local_model_profile("google/gemma-4-31b-it")
        self.assertTrue(g4["supports_reasoning_effort"])
        self.assertEqual(g4["reasoning_parsers"]["vllm"], "gemma4")
        g3 = local_model_profiles.local_model_profile("google/gemma-3-27b-it")
        self.assertFalse(g3["supports_reasoning_effort"])

        # Nemotron-3-Super caps reasoning_effort at medium; MiniMax gets its own profile.
        ns = local_model_profiles.local_model_profile("nvidia/nemotron-3-super-120b-a12b")
        self.assertEqual(ns["allowed_efforts"], ("none", "low", "medium"))
        mm = local_model_profiles.local_model_profile("minimax/minimax-m3.1-flash")
        self.assertEqual(mm["family"], "minimax")
        self.assertIn("max", mm["allowed_efforts"])

        # Leaked bare JSON `{"calls": [...]}` wrapper observed on gpt-oss-20b is repaired.
        leaked_batch = json.dumps(
            {"calls": [{"name": "terminal", "arguments": {"command": "pytest -q"}}]}
        )
        repaired, cleaned = local_middleware.extract_leaked_tool_calls(leaked_batch, {"terminal"})
        self.assertEqual(len(repaired), 1)
        self.assertEqual(repaired[0]["function"]["name"], "terminal")
        self.assertEqual(cleaned, "")
        # Prose around bare JSON is never executed.
        prose_batch = f"Example:\n{leaked_batch}"
        self.assertEqual(local_middleware.extract_leaked_tool_calls(prose_batch, {"terminal"})[0], [])

        # Parameter alias normalization + empty search_files(target="files") pattern repair.
        with mock.patch.dict(os.environ, {local_runtime.LOCAL_PROFILE_ENV: "on"}):
            patch_res = local_middleware.local_tool_request_middleware(
                tool_name="patch",
                args={"file_path": "`src/a.py`", "old_str": "a", "new_str": "b"},
            )
            self.assertIsNotNone(patch_res)
            self.assertEqual(
                patch_res["args"],  # type: ignore[index]
                {"path": "src/a.py", "old_string": "a", "new_string": "b"},
            )
            search_res = local_middleware.local_tool_request_middleware(
                tool_name="search_files",
                args={"target": "files", "pattern": "", "directory": "src"},
            )
            self.assertIsNotNone(search_res)
            self.assertEqual(
                search_res["args"],  # type: ignore[index]
                {"target": "files", "pattern": "*", "path": "src"},
            )
            term_res = local_middleware.local_tool_request_middleware(
                tool_name="terminal",
                args={"cmd": "pytest -q"},
            )
            self.assertIsNotNone(term_res)
            self.assertEqual(term_res["args"], {"command": "pytest -q"})  # type: ignore[index]

    def test_wave2_multidialect_leaked_tool_calls_and_profiles(self) -> None:
        # Gemma 4 native tokenized leak with <|"|> string delimiters and unquoted keys.
        gemma_leak = '<|thought|>plan<|thought|><|tool_call>call:read_file{path:<|"|>src/a.py<|"|>,limit:20}<tool_call|>'
        calls, cleaned = local_middleware.extract_leaked_tool_calls(gemma_leak, {"read_file"})
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["function"]["name"], "read_file")
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"path": "src/a.py", "limit": 20})
        self.assertNotIn("<|tool_call>", cleaned)

        # Gemma 4 leak inside <|thought|> must NEVER execute.
        inside_thought = '<|thought|><|tool_call>call:read_file{path:<|"|>secret<|"|>}<tool_call|><|thought|>Done.'
        self.assertEqual(local_middleware.extract_leaked_tool_calls(inside_thought, {"read_file"})[0], [])

        # Qwen3/Qwen4 XML leak wrapped inside <tool_call>.
        qwen_xml = "<tool_call><function=search_files><parameter=path>src</parameter><parameter=pattern>foo</parameter></function></tool_call>"
        q_calls, q_cleaned = local_middleware.extract_leaked_tool_calls(qwen_xml, {"search_files"})
        self.assertEqual(len(q_calls), 1)
        self.assertEqual(q_calls[0]["function"]["name"], "search_files")
        self.assertEqual(json.loads(q_calls[0]["function"]["arguments"]), {"path": "src", "pattern": "foo"})
        self.assertEqual(q_cleaned, "")

        # <invoke> XML leak (MiniMax/Hermes/GLM) rejects non-allowlisted tools.
        invoke_xml = '<invoke name="terminal"><parameter name="command">pytest -q</parameter></invoke>'
        i_calls, _ = local_middleware.extract_leaked_tool_calls(invoke_xml, {"terminal"})
        self.assertEqual(len(i_calls), 1)
        self.assertEqual(json.loads(i_calls[0]["function"]["arguments"]), {"command": "pytest -q"})
        self.assertEqual(local_middleware.extract_leaked_tool_calls(invoke_xml, {"read_file"})[0], [])

        # Extended open-weight profiles.
        self.assertFalse(local_model_profiles.local_model_profile("nvidia/nemotron-3-nano-30b-a3b")["supports_reasoning_effort"])
        self.assertEqual(local_model_profiles.local_model_profile("z-ai/glm-5.3-flash")["allowed_efforts"], ("low", "high", "max"))
        self.assertEqual(local_model_profiles.local_model_profile("deepseek/deepseek-v4.1-flash")["allowed_efforts"], ("low", "high", "xhigh", "max"))
        self.assertFalse(local_model_profiles.local_model_profile("xiaomi/mimo-v2.6-flash")["supports_reasoning_effort"])
        self.assertTrue(local_runtime.is_local_model_id("mimo:v2.6-flash"))


class LocalWave4IntegrationTests(unittest.TestCase):
    """Long-horizon guards, patch recovery and `omh local-setup` wired end to end."""

    LOCAL = {"model": "devstral:24b", "provider": "ollama", "base_url": "http://localhost:11434/v1"}
    CLOUD = {"model": "claude-opus-5-5", "provider": "anthropic", "base_url": "https://api.anthropic.com/v1"}

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        old = os.environ.pop(local_runtime.LOCAL_MIDDLEWARE_ENV, None)
        if old is not None:
            self.addCleanup(os.environ.__setitem__, local_runtime.LOCAL_MIDDLEWARE_ENV, old)
        for sid in ("wave4-local", "wave4-cloud"):
            local_middleware.reset_local_session(session_id=sid)
            self.addCleanup(local_middleware.reset_local_session, session_id=sid)

    def _request(self, session_id: str, target: dict[str, str], messages: list | None = None, *, api_call_count: int = 2):
        # A pinned temperature/top_p/num_ctx makes every other local rewrite a no-op, so only the guard can change it.
        request = {
            "model": target["model"],
            "temperature": 0.1,
            "top_p": 0.9,
            "extra_body": {"options": {"num_ctx": 32_768}},
            "messages": messages if messages is not None else [{"role": "user", "content": "fix the bug"}],
        }
        return local_middleware.local_llm_request_middleware(
            request=request, api_mode="chat_completions", session_id=session_id,
            api_call_count=api_call_count, **target,
        )

    def _tool(self, session_id: str, tool_name: str, args: dict, result: str, status: str = "ok"):
        return transform_tool_result(
            tool_name=tool_name, args=args, result=result, session_id=session_id,
            turn_id="t1", tool_call_id="c1", status=status,
        )

    def test_patch_mismatch_gets_numbered_snippet_then_fallback_hint_on_local_only(self) -> None:
        from omh.plugin_bundle.omh import local_deliverable, local_edit_guard

        self.enterContext(mock.patch.object(local_edit_guard, "_root", return_value=str(self.root.resolve())))
        self.enterContext(mock.patch.object(
            local_deliverable, "read_workspace_text", return_value="def add(a, b):\n    total = a + b\n    return total\n",
        ))
        args = {"path": "calc.py", "old_string": "    total = a+b\n    return  total", "new_string": "    return a + b"}
        miss = json.dumps({"success": False, "error": "Could not find a match for old_string in the file"})

        self.assertIsNone(self._request("wave4-local", self.LOCAL))
        self.assertTrue(local_middleware.is_local_session_active("wave4-local"))
        first = self._tool("wave4-local", "patch", args, miss, status="error")
        self.assertIsInstance(first, str)
        self.assertTrue(first.startswith(miss))
        self.assertIn("[OMH local patch recovery]", first)
        self.assertIn("2|    total = a + b", first)
        self.assertNotIn("read_file(", first)
        second = self._tool("wave4-local", "patch", args, miss, status="error")
        self.assertIn("read_file(", second)
        self.assertNotIn("write_file", second)

        # Cloud session: the same mismatch is left to the other passes, with no recovery appendix.
        self.assertIsNone(self._request("wave4-cloud", self.CLOUD))
        self.assertFalse(local_middleware.is_local_session_active("wave4-cloud"))
        cloud = self._tool("wave4-cloud", "patch", args, miss, status="error")
        self.assertNotIn("[OMH local patch recovery]", cloud or miss)

    def test_repeat_loop_and_false_completion_guards_fire_on_local_only(self) -> None:
        from omh.plugin_bundle.omh.hooks.result_transforms import transform_llm_output
        from omh.plugin_bundle.omh.local_long_horizon import GUARD_PREFIX

        for sid, target in (("wave4-local", self.LOCAL), ("wave4-cloud", self.CLOUD)):
            self._request(sid, target)
            for _ in range(3):
                self._tool(sid, "read_file", {"path": "src/app.py"}, json.dumps({"content": "1|x = 1"}))

        # Repeat loop: the next local request carries one guard note at the tail; the system prefix is untouched.
        system = {"role": "system", "content": "stable system prompt"}
        local = self._request("wave4-local", self.LOCAL, [system, {"role": "tool", "content": "1|x = 1"}])
        self.assertIsNotNone(local)
        messages = local["request"]["messages"]  # type: ignore[index]
        self.assertEqual(messages[0], system)
        self.assertIn(GUARD_PREFIX, messages[-1]["content"])
        self.assertIn("read_file", messages[-1]["content"])
        self.assertIsNone(self._request("wave4-cloud", self.CLOUD, [system, {"role": "tool", "content": "1|x = 1"}]))

        # A failed test run, then a reply claiming success, gets the corrective notice appended.
        failed = json.dumps({"output": "FAILED tests/test_app.py::test_add\n1 failed in 0.1s", "exit_code": 1})
        for sid in ("wave4-local", "wave4-cloud"):
            self._tool(sid, "terminal", {"command": "python -m pytest -q"}, failed, status="error")
        claim = "All tests pass, the fix is done."
        local_reply = transform_llm_output(response_text=claim, session_id="wave4-local", turn_id="t1", platform="cli")
        self.assertIsInstance(local_reply, str)
        self.assertTrue(local_reply.startswith(claim))
        self.assertIn(f"{GUARD_PREFIX} Completion is not verified", local_reply)
        cloud_reply = transform_llm_output(response_text=claim, session_id="wave4-cloud", turn_id="t1", platform="cli")
        self.assertNotIn(GUARD_PREFIX, cloud_reply or claim)

        # Session teardown drops every piece of local guard state.
        local_middleware.reset_local_session(session_id="wave4-local")
        self.assertFalse(local_middleware.is_local_session_active("wave4-local"))

    def test_healthy_local_session_request_is_unchanged(self) -> None:
        self.assertIsNone(self._request("wave4-local", self.LOCAL))
        self.assertTrue(local_middleware.is_local_session_active("wave4-local"))

    def test_context_pressure_counts_the_tools_schema(self) -> None:
        from omh.plugin_bundle.omh.local_long_horizon import GUARD_PREFIX

        # ~40% of a 32k window in messages, ~45% in the tools schema: only the sum crosses 75%.
        messages = [{"role": "user", "content": "x" * (32_768 * 4 * 40 // 100)}]
        tools = [{"type": "function", "function": {"name": "t", "description": "d" * (32_768 * 4 * 45 // 100)}}]
        without = self._request("wave4-local", self.LOCAL, list(messages))
        self.assertIsNone(without)
        request = {
            "model": self.LOCAL["model"], "temperature": 0.1, "top_p": 0.9,
            "extra_body": {"options": {"num_ctx": 32_768}},
            "messages": list(messages), "tools": tools,
        }
        result = local_middleware.local_llm_request_middleware(
            request=request, api_mode="chat_completions", session_id="wave4-local",
            api_call_count=2, **self.LOCAL,
        )
        self.assertIsNotNone(result)
        tail = result["request"]["messages"][-1]["content"]  # type: ignore[index]
        self.assertIn(GUARD_PREFIX, tail)
        self.assertIn("75%", tail)

    def test_file_tool_request_marks_a_local_session_before_its_first_llm_request(self) -> None:
        os.environ[local_runtime.LOCAL_MIDDLEWARE_ENV] = "on"
        self.addCleanup(os.environ.pop, local_runtime.LOCAL_MIDDLEWARE_ENV, None)
        self.assertFalse(local_middleware.is_local_session_active("wave4-local"))
        local_middleware.local_tool_request_middleware(
            tool_name="read_file", args={"path": "src/app.py"}, session_id="wave4-local",
        )
        self.assertTrue(local_middleware.is_local_session_active("wave4-local"))

        os.environ[local_runtime.LOCAL_MIDDLEWARE_ENV] = "off"
        local_middleware.local_tool_request_middleware(
            tool_name="read_file", args={"path": "src/app.py"}, session_id="wave4-cloud",
        )
        self.assertFalse(local_middleware.is_local_session_active("wave4-cloud"))

    def test_local_setup_dry_run_json_dispatches_through_both_parsers(self) -> None:
        from omh.commands import local_setup
        from omh.commands.fast_dispatch import registrar_for

        self.assertEqual(registrar_for(["local-setup", "--dry-run", "--json"]).__name__, "_add_local_setup_commands")

        def fake_http(url: str, timeout_s: float, payload: dict | None = None):
            if url == local_setup.DEFAULT_LOCAL_ENDPOINTS["ollama"]:
                return {"models": [{"name": "qwen4:35b-a3b", "details": {"parameter_size": "35B"}}]}
            if payload is not None:
                return {"parameters": "num_ctx 65536"}
            raise ConnectionRefusedError("refused")

        omh_home, hermes_home = self.root / "omh", self.root / "hermes"
        hermes_home.mkdir()
        argv = ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), "local-setup", "--dry-run", "--json"]
        with mock.patch.object(local_setup, "_default_http_get", fake_http):
            code, stdout, stderr = run_cli(argv)
        self.assertEqual(code, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["mode"], "dry_run")
        self.assertIsNone(payload["applied"])
        self.assertEqual(payload["plan"]["preset"], "local-only")
        self.assertFalse(omh_home.exists() and any(omh_home.rglob("*")))


if __name__ == "__main__":
    unittest.main()

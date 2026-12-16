"""Local posture reuse must preserve per-call profile and provider decisions."""

from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import local_runtime, runtime_paths  # noqa: E402


class LocalRuntimeEfficiencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.home / "config.yaml"
        self.enterContext(mock.patch.object(local_runtime, "_SCALAR_SPANS", {}))
        self.enterContext(mock.patch.dict(os.environ, {
            local_runtime.LOCAL_PROFILE_ENV: "",
            local_runtime.LOCAL_TOOLSET_ENV: "",
            local_runtime.LOCAL_MIDDLEWARE_ENV: "",
            local_runtime.LOCAL_CONTEXT_ENGINE_ENV: "",
            local_runtime.LOCAL_CONCURRENT_SLOTS_ENV: "",
        }))

    def test_warm_reads_reuse_block_scans_and_keep_only_digests_and_offsets(self) -> None:
        self.config.write_text(
            "# 🪽\r\nmodel:\r\n  provider: my-backend\r\n  default: 'private-model'\r\n"
            "providers:\r\n  my-backend:\r\n    base_url: http://localhost:1234/v1\r\n"
            "    api_key: private-key\r\n    context_length: 8192\r\n",
            encoding="utf-8", newline="",
        )
        with mock.patch.object(runtime_paths, "_scan_block_setting", wraps=runtime_paths._scan_block_setting) as scan:
            cold = local_runtime.read_local_runtime_posture(self.home)
            self.assertGreater(scan.call_count, 0)
            scan.reset_mock()
            warm = local_runtime.read_local_runtime_posture(self.home)
            scan.assert_not_called()
        self.assertEqual(warm, cold)
        self.assertEqual(warm["model"], "private-model")
        self.assertEqual(warm["context_length"], 8192)
        self.assertTrue(warm["active"])
        self.assertIsNot(warm["reasons"], cold["reasons"])
        for digests, span in local_runtime._SCALAR_SPANS.items():
            self.assertTrue(all(isinstance(d, bytes) and len(d) == 32 for d in digests))
            self.assertTrue(all(isinstance(n, int) for n in span))

    def test_same_size_same_mtime_rewrite_unreadable_and_missing_file(self) -> None:
        self.config.write_text("model:\n  provider: ollama\n", encoding="utf-8")
        original = self.config.stat()
        self.assertTrue(local_runtime.is_local_profile_active(self.home))
        self.config.write_text("model:\n  provider: openai\n", encoding="utf-8")
        os.utime(self.config, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.assertFalse(local_runtime.is_local_profile_active(self.home))
        self.config.write_text("model:\n  provider: ollama\n", encoding="utf-8")
        self.assertTrue(local_runtime.is_local_profile_active(self.home))
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError):
            self.assertFalse(local_runtime.is_local_profile_active(self.home))
        self.config.write_bytes(b"model:\n  provider: ollama\n\xff")
        self.assertFalse(local_runtime.is_local_profile_active(self.home))
        self.config.unlink()
        self.assertFalse(local_runtime.is_local_profile_active(self.home))

    def test_warm_config_still_observes_turn_inputs_and_all_overrides(self) -> None:
        self.config.write_text(
            "model:\n  provider: ollama\n  default: qwen3:8b\n  base_url: http://localhost:11434\n"
            "providers:\n  hosted:\n    base_url: https://cloud.example.com\n    context_length: 12800\n",
            encoding="utf-8",
        )
        self.assertTrue(local_runtime.is_local_profile_active(self.home))
        hosted = local_runtime.read_local_runtime_posture(self.home, provider="hosted", model="other")
        self.assertFalse(hosted["active"])
        self.assertEqual(hosted["model"], "other")
        self.assertEqual(hosted["base_url"], "https://cloud.example.com")
        self.assertEqual(hosted["context_length"], 12800)
        self.assertTrue(local_runtime.is_local_profile_active(self.home, provider="hosted", base_url="localhost:1234"))
        os.environ.update({
            local_runtime.LOCAL_PROFILE_ENV: "off",
            local_runtime.LOCAL_TOOLSET_ENV: "lean",
            local_runtime.LOCAL_MIDDLEWARE_ENV: "off",
            local_runtime.LOCAL_CONTEXT_ENGINE_ENV: "on",
            local_runtime.LOCAL_CONCURRENT_SLOTS_ENV: "7",
        })
        overridden = local_runtime.read_local_runtime_posture(self.home)
        self.assertFalse(overridden["active"])
        self.assertEqual(overridden["toolset_mode"], "lean")
        self.assertEqual(overridden["local_middleware_mode"], "off")
        self.assertEqual(overridden["local_context_engine_mode"], "on")
        self.assertEqual(overridden["concurrent_slots"], 7)

    def test_duplicate_null_malformed_and_legacy_parser_semantics(self) -> None:
        self.config.write_text(
            "model:\n  provider: openai\n  provider: 'ollama' # last wins\n  default: 'unterminated\n"
            "  name: local-model\n  num_ctx: 4096\n"
            "plugins:\n  entries:\n    omh:\n      settings:\n        local_profile: null\n"
            "      config:\n        local_profile: off\n        local_middleware: off\n",
            encoding="utf-8",
        )
        for _ in range(2):
            posture = local_runtime.read_local_runtime_posture(self.home)
            self.assertEqual(posture["mode"], "auto")
            self.assertTrue(posture["active"])
            self.assertEqual(posture["model"], "local-model")
            self.assertEqual(posture["context_length"], 4096)
            self.assertEqual(posture["local_middleware_mode"], "off")
        for malformed in ("model:\n\tprovider: ollama", "model: { provider: ollama }", "model: *alias"):
            with self.subTest(malformed=malformed):
                self.config.write_text(malformed, encoding="utf-8")
                self.assertFalse(local_runtime.is_local_profile_active(self.home))

    def test_concurrent_homes_and_provider_churn_stay_isolated_and_bounded(self) -> None:
        other = self.home / "other"
        other.mkdir()
        self.config.write_text("model:\n  provider: ollama\n  default: local\n", encoding="utf-8")
        (other / "config.yaml").write_text("model:\n  provider: openai\n  default: remote\n", encoding="utf-8")

        def read(i: int) -> tuple[str, bool]:
            home = other if i % 2 else self.home
            local_runtime.read_local_runtime_posture(home, provider=f"dynamic-{i}")
            posture = local_runtime.read_local_runtime_posture(home)
            return posture["model"], posture["active"]

        with mock.patch.object(local_runtime, "_SCALAR_SPANS_LIMIT", 32), ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(read, range(40))), [("local", True), ("remote", False)] * 20)
            self.assertLessEqual(len(local_runtime._SCALAR_SPANS), 32)

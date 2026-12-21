from __future__ import annotations

import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()

from test_plugin_distribution import FakeHermesContext, load_installed_plugin


LEGACY_ROLE_ALIASES = {
    "coding-handoff": "handoff-guide",
    "implementation-owner": "builder",
    "planning-lead": "planner",
    "research-lead": "researcher",
    "review-gate": "reviewer",
}


class PluginCapabilitiesTests(unittest.TestCase):
    def test_installed_plugin_registers_decision_gate_without_claiming_host_authentication(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            status, _, stderr = run_cli([
                "--omh-home", str(root / ".omh"),
                "--hermes-home", str(root / ".hermes"),
                "setup", "--with-plugin",
            ])
            self.assertEqual(status, 0, stderr)
            module = load_installed_plugin(root / ".hermes" / "plugins" / "omh")
            ctx = FakeHermesContext()
            module.register(ctx)
            self.assertIn("omh_decision_gate", ctx.tools)
            handler = ctx.tools["omh_decision_gate"]["args"][2]
            payload = json.loads(handler({"gate_id": "gate-opaque", "choice": "approve"}))
            self.assertEqual(payload["status"], "invalid")
            self.assertIn(payload["reason_code"], {"invalid_payload", "untrusted_host_context"})
            self.assertNotIn("authentication_configured", payload)

    def test_plugin_tool_and_hook_can_self_record_host_observation_metadata(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home = root / ".omh"
            hermes_home = root / ".hermes"
            # These explicit standalone operator roots must outrank the
            # environment; native observation metadata is tested separately.
            base = ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home)]
            status, _, stderr = run_cli(base + ["setup", "--with-plugin"])
            self.assertEqual(status, 0, stderr)

            module = load_installed_plugin(hermes_home / "plugins" / "omh")
            ctx = FakeHermesContext()
            module.register(ctx)

            pre_llm = ctx.hooks["pre_llm_call"]
            pre_llm(
                omh_home=str(omh_home),
                hermes_home=str(hermes_home),
                user_message="summarize this without storing secret-token-123",
                observation={
                    "host": "hermes-agent",
                    "session_id": "session-hook-1",
                    "evidence_ref": "host-hook-call:pre_llm_call",
                },
            )

            status, stdout, stderr = run_cli(base + ["plugin", "observations", "--limit", "5"])
            self.assertEqual(status, 0, stderr)
            observations = json.loads(stdout)["observations"]
            latest = observations[0]
            self.assertEqual(latest["event"], "hook_call")
            self.assertEqual(latest["hook"], "pre_llm_call")
            self.assertEqual(latest["host"], "hermes-agent")
            serialized = json.dumps(observations, sort_keys=True)
            self.assertIn("host-hook-call:pre_llm_call", serialized)
            self.assertNotIn("secret-token-123", serialized)


"""Exercise the desktop/worker contract without a live profile or API."""
import asyncio
import json
import os
import time
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "apps/omher/bridge"))
from _module_patch import patch_modules  # noqa: E402
from _local_package import load_local_package  # noqa: E402

load_local_package()
import omher_bridge as ob  # noqa: E402
from omh.plugin_bundle.omh import dag_run, delegated_fast, delegation_ledger as ledger  # noqa: E402

from omh.plugin_bundle.omh.tools.delegate_route_tool import omh_delegate_route_handler  # noqa: E402


class DelegatedFast(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.bot = self.home / "profiles" / "blue"
        self.bot.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, HERMES_HOME=str(self.bot)))
        self.addCleanup(delegated_fast.reset)

    def option(self, scope, value=None, session="a"):
        bridge = ob.Bridge(token="test", hermes_home=self.home)
        bridge._bot = Mock(return_value={"name": "blue", "path": str(self.bot)})
        bridge._conn = AsyncMock()
        bridge._target = AsyncMock(return_value=(session, None))
        bridge.local_desktop = True
        bridge.conns["blue"] = Mock(connected=True, main_stored=session, main_id=session)
        args = {"scope": scope, "bot": "blue", "expected": session}
        if value is not None:
            args["choice"] = value
        return asyncio.run(bridge.op_delegated_fast(args))

    def test_restart_precedence_and_live_inheritance(self):
        self.assertFalse(self.option("global")["enabled"])
        self.option("global", "on")
        self.option("bot", "off")
        self.assertTrue(self.option("session", "on")["enabled"])
        self.assertFalse(self.option("session", session="b")["enabled"])
        self.assertEqual(self.option("session", "inherit")["source"], "bot")
        self.assertTrue(self.option("bot", "inherit")["enabled"])
        self.assertEqual(self.option("session")["source"], "global")
        self.option("global", "off")
        self.assertFalse(self.option("session")["enabled"])

    def prepare(self, source, parent, model):
        omh = self.home / "omh"
        goal = "Check the unit"
        if source == "dag":
            record = dag_run.new_record(parent, "check", "Check", "Test", [
                dict(id="unit", label="Unit", category="quick", role="build", prompt="TASK: test")
            ], time.time())
            dag_run.hand_out(record["nodes"][0], "ready", time.time())
            path = dag_run.record_path(omh, parent, "check")
            path.parent.mkdir(parents=True, exist_ok=True)
            dag_run.write_run(path, record)
            goal += " [dag:check/unit]"
        elif source == "ordinary":
            result = json.loads(omh_delegate_route_handler(
                dict(action="set", model=model, reasoning_effort="high", hermes_home=str(self.bot), omh_home=str(omh)),
                session_id=parent, task_id="probe"))
            self.assertEqual(result["status"], "routed", result)

        return goal

    def spawn(self, child, source="ordinary", parent="a"):
        goal = self.prepare(source, parent, "gpt-5.4")
        omh = self.home / "omh"

        def start(_):
            ledger.observe_subagent_start(dict(hermes_home=self.bot, omh_home=omh,
                parent_session_id=parent, child_session_id=child, child_subagent_id=f"sa-0-{child}", child_goal=goal))

        ledger.delegate_call_middleware("delegate_task", {"goal": goal}, start, parent)
        self.addCleanup(delegated_fast.release, child)

    def send(self, child, main=False, provider="openai", send=None, offered=True):
        request = {"model": "gpt-5.4", "reasoning_effort": "high", "extra_body": {"keep": 1}}
        if main:
            request["service_tier"] = "priority"
            request["extra_body"]["speed"] = "fast"
        original = json.dumps(request)
        models = Mock(resolve_fast_mode_overrides=Mock(return_value={"service_tier": "priority"} if offered else None))
        with patch_modules({"hermes_cli.models": models}):
            wire = delegated_fast.execute(request=request, next_call=send or (lambda x=None: x or request),
                session_id=child, platform="subagent", model="gpt-5.4", provider=provider, base_url="https://api.openai.com/v1")
        self.assertEqual(json.dumps(request), original)
        self.assertEqual(wire["reasoning_effort"], "high")
        self.assertEqual(wire["model"], "gpt-5.4")
        return wire

    def test_four_request_combinations(self):
        for source in ("ordinary", "dag"):
            for main in (False, True):
                for enabled in (True, False):
                    self.option("global", "on" if enabled else "off")
                    child = f"child-{source}-{main}-{enabled}"
                    self.spawn(child, source)
                    wire = self.send(child, main)
                    self.assertEqual(wire.get("service_tier"), "priority" if enabled else None)
                    self.assertEqual(wire["extra_body"], {"keep": 1})

    def test_one_batch_only_and_no_retroactive_switch(self):
        self.option("global", "on")
        self.spawn("old")
        self.option("bot", "off")
        self.spawn("plain", "native")
        self.spawn("new", "dag")
        self.assertEqual(self.send("old")["service_tier"], "priority")
        self.assertNotIn("service_tier", self.send("new", True))
        self.assertNotIn("service_tier", self.send("plain"))
        self.assertEqual(self.send("plain", True)["extra_body"]["speed"], "fast")

    def test_unsupported_and_unknown_routes_are_normal(self):
        self.option("global", "on")
        self.spawn("unsupported")
        self.assertNotIn("service_tier", self.send("unsupported", True, offered=False))
        self.assertNotIn("service_tier", self.send("unsupported", True, provider=""))

    def test_retry_only_speed_validation_before_first_response(self):
        self.option("global", "on")
        for child, param, status in [("speed", "service_tier", 400), ("other", "model", 400),
                                     ("busy", "service_tier", 429), ("started", "service_tier", 400)]:
            self.spawn(child, "dag")
            if child == "started":
                self.send(child)
            error = ValueError("validation")
            error.status_code = status
            error.response = Mock(status_code=status)
            error.body = dict(type="invalid_request_error", code="unsupported_parameter", param=param)
            attempts = []

            def reject(wire):
                attempts.append(wire.get("service_tier"))
                raise error

            for _ in range(3):
                with self.assertRaises(ValueError):
                    self.send(child, True, send=reject)
                if not delegated_fast.classify(error=error):
                    break
            self.assertEqual(attempts, ["priority", None] if child == "speed" else ["priority"])

"""Tests for Track B: OMH deep native Hermes v0.23.6 plugin integration."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from _module_patch import patch_module_stubs

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from omh.plugin_bundle.omh.delegation_provider import (
    OMH_DELEGATION_BACKEND_NAME,
    OMH_ROLES,
    OMH_TIERS,
    DelegationRouteError,
    OmhDelegationProvider,
    _load_hermes_delegation_types,
)
from omh.plugin_bundle.omh.hooks.ecosystem_hooks import (
    bind_ecosystem_context,
    ecosystem_snapshot,
    kanban_task_blocked,
    kanban_task_claimed,
    kanban_task_completed,
    on_human_input_request,
    on_skill_lifecycle,
    post_compaction,
    reset_ecosystem_state,
)
from omh.plugin_bundle.omh.native_surfaces import (
    OMH_AUTOMATION_BLUEPRINTS,
    OmhDecisionReferenceProvider,
    OmhPlanReferenceProvider,
    configured_warm_reviewer_mode,
    maybe_run_warm_reviewer,
    register_omh_native_surfaces,
    run_skill_health_idle_task,
)
from omh.plugin_bundle.omh.rpc_surface import (
    emit_session_update,
    post_omh_card,
    register_omh_rpc_surface,
    reset_rpc_state,
)


class _FakeFullHermesCtx:
    def __init__(self) -> None:
        self.tools: dict[str, object] = {}
        self.hooks: dict[str, list[object]] = {}
        self.memory_providers: list[object] = []
        self.delegation_providers: list[object] = []
        self.rpcs: dict[str, object] = {}
        self.emitted: list[tuple[str, str, dict]] = []
        self.cards: list[tuple[dict, object, object]] = []
        self.idle_tasks: list[tuple[str, object, dict]] = []
        self.blueprints: list[tuple[str, dict]] = []
        self.context_refs: list[object] = []
        self.commands: dict[str, dict] = {}
        self.unload_callbacks: list[object] = []
        self.fork_calls: list[tuple[object, str, dict]] = []

    def register_tool(self, name: str, toolset: str, schema: object, handler: object, **kwargs: object) -> None:
        self.tools[name] = handler

    def register_hook(self, name: str, handler: object) -> None:
        self.hooks.setdefault(name, []).append(handler)

    def register_memory_provider(self, provider: object) -> None:
        self.memory_providers.append(provider)

    def register_delegation_provider(self, provider: object) -> None:
        self.delegation_providers.append(provider)

    def register_rpc(self, name: str, handler: object) -> None:
        self.rpcs[f"plugin.omh.{name}"] = handler

    def emit_to_session(self, session_id: str, event: str, payload: dict | None = None) -> bool:
        self.emitted.append((session_id, event, dict(payload or {})))
        return True

    def post_card(self, card: dict, *, session_key: object = None, origin: object = None) -> dict:
        self.cards.append((card, session_key, origin))
        if card.get("reject"):
            return {"ok": False, "error": "consent_required"}
        return {"ok": True}

    def register_idle_task(self, name: str, fn: object, **kwargs: object) -> object:
        self.idle_tasks.append((name, fn, dict(kwargs)))
        return object()

    def register_automation_blueprint(self, key: str, **kwargs: object) -> object:
        self.blueprints.append((key, dict(kwargs)))
        return object()

    def register_context_reference(self, provider: object) -> None:
        self.context_refs.append(provider)

    def register_command(self, name: str, handler: object, **kwargs: object) -> object:
        self.commands[name] = {"handler": handler, **kwargs}
        return object()

    def on_unload(self, callback: object) -> None:
        self.unload_callbacks.append(callback)

    def fork_session(self, token: object, prompt: str, **kwargs: object) -> object:
        self.fork_calls.append((token, prompt, dict(kwargs)))
        return {"forked": True}


class DelegationProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        environ = patch.dict(os.environ, {"OMH_HOME": str(Path(home.name) / "omh"), "HERMES_HOME": str(Path(home.name) / "hermes")})
        environ.start()
        self.addCleanup(environ.stop)

    @staticmethod
    def _host_types(source: str | None):
        # A real package search distinguishes an absent provider from a
        # dependency that fails while executing an installed provider.
        with TemporaryDirectory() as root:
            agent = ModuleType("agent")
            agent.__path__ = [root]
            if source is not None:
                (Path(root) / "delegation_provider.py").write_text(source, encoding="utf-8")
            with patch_module_stubs({"agent": agent, "agent.delegation_provider": None}):
                del sys.modules["agent.delegation_provider"]
                return _load_hermes_delegation_types()

    def test_older_agent_package_without_a_delegation_module_uses_fallback(self) -> None:
        base, error, keys = self._host_types(None)
        self.assertTrue(base().is_available())
        self.assertTrue(issubclass(error, ValueError))
        self.assertIn("model", keys)

    def test_native_types_and_route_keys_come_from_the_installed_module(self) -> None:
        base, error, keys = self._host_types(
            "class DelegationProvider: pass\n"
            "class DelegationRouteError(ValueError): pass\n"
            "ROUTE_KEYS = ('model', 'native_flag')\n"
        )
        self.assertEqual(base.__module__, "agent.delegation_provider")
        self.assertEqual(error.__module__, "agent.delegation_provider")
        self.assertEqual(keys, frozenset({"model", "native_flag"}))

    def test_broken_installed_provider_does_not_silently_use_fallback(self) -> None:
        with self.assertRaisesRegex(ImportError, "broken provider"):
            self._host_types("raise ImportError('broken provider')\n")
        with self.assertRaises(ModuleNotFoundError) as failure:
            self._host_types("import _missing_omh_provider_dependency\n")
        self.assertEqual(failure.exception.name, "_missing_omh_provider_dependency")

    def test_task_parameters_are_deterministic_and_non_reserved(self) -> None:
        provider = OmhDelegationProvider()
        self.assertEqual(provider.name, OMH_DELEGATION_BACKEND_NAME)
        self.assertTrue(provider.is_available())
        for own in ({}, {"tiers": {}}, {"roles": {}}, {"tiers": {}, "roles": None}):
            self.assertEqual(provider.task_parameters({"backends": {"omh": own}}), {}, "there is no tier or role to pick")
        config = {"backends": {"omh": {"tiers": {"fast": {"model": "gpt-5-nano"}}}}}
        params = provider.task_parameters(config)
        reserved = {
            "goal", "context", "index", "output_schema", "images", "group", "role",
            "toolsets", "acp_command", "acp_args", "provider", "model", "base_url",
            "api_key", "api_mode",
        }
        self.assertTrue(set(params).isdisjoint(reserved))
        self.assertEqual(params["omh_tier"]["enum"], list(OMH_TIERS))
        self.assertEqual(params["omh_role"]["enum"], list(OMH_ROLES))
        self.assertEqual(params, provider.task_parameters(config))

    def test_route_task_resolves_tier_role_and_profile_overrides(self) -> None:
        provider = OmhDelegationProvider()
        config = {
            "backends": {
                "omh": {
                    "default_route": {"provider": "openai", "model": "gpt-5-mini"},
                    "tiers": {
                        "fast": {"model": "gpt-5-nano", "service_tier": "fast", "reasoning_effort": "low"},
                        "deep": {"model": "gpt-5.4", "reasoning_effort": "high"},
                    },
                    "roles": {
                        "architect": {"profile": "architect-bot", "label": "Architect Profile"},
                    },
                }
            }
        }
        fast_route = provider.route_task({"goal": "scan", "omh_role": "explore"}, config)
        self.assertEqual(fast_route["model"], "gpt-5-nano")
        self.assertEqual(fast_route["service_tier"], "fast")
        self.assertEqual(fast_route["reasoning_effort"], "low")
        self.assertEqual(fast_route["label"], "omh:explore:fast")

        arch_route = provider.route_task({"goal": "design", "omh_role": "architect"}, config)
        self.assertEqual(arch_route, {"profile": "architect-bot", "label": "Architect Profile"})

        # Profile in default_route must NOT shadow explicit model override in role/tier
        profile_default_cfg = {
            "backends": {
                "omh": {
                    "default_route": {"profile": "fast-bot"},
                    "roles": {"architect": {"model": "claude-opus-4-6", "reasoning_effort": "max"}},
                }
            }
        }
        overridden = provider.route_task({"goal": "arch", "omh_role": "architect"}, profile_default_cfg)
        self.assertNotIn("profile", overridden)
        self.assertEqual(overridden["model"], "claude-opus-4-6")
        self.assertEqual(overridden["reasoning_effort"], "max")

        empty_route = provider.route_task({"goal": "plain"}, {})
        self.assertEqual(empty_route, {})

    def test_route_task_rejects_unknown_role_tier_and_invalid_route_values(self) -> None:
        provider = OmhDelegationProvider()
        with self.assertRaises(DelegationRouteError):
            provider.route_task({"omh_role": "wizard"}, {})
        with self.assertRaises(DelegationRouteError):
            provider.route_task({"omh_tier": "warp"}, {})
        bad_cfg = {"backends": {"omh": {"tiers": {"fast": {"service_tier": "turbo"}}}}}
        with self.assertRaises(DelegationRouteError):
            provider.route_task({"omh_tier": "fast"}, bad_cfg)


class EcosystemHooksAndRpcTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_ecosystem_state()
        reset_rpc_state()

    def tearDown(self) -> None:
        reset_ecosystem_state()
        reset_rpc_state()

    def test_hooks_record_telemetry_and_emit_kanban_updates(self) -> None:
        ctx = _FakeFullHermesCtx()
        bind_ecosystem_context(ctx)
        registered = register_omh_rpc_surface(ctx)
        self.assertEqual(
            registered,
            ["plugin.omh.status", "plugin.omh.dag_state", "plugin.omh.work_board", "plugin.omh.hooks_status"],
        )

        with TemporaryDirectory() as tmp:
            on_skill_lifecycle(skill_name="omh-plan", action="edited", provenance="local", omh_home=tmp)
            jsonl = Path(tmp) / "telemetry" / "skill-lifecycle.jsonl"
            self.assertTrue(jsonl.is_file())
            row = json.loads(jsonl.read_text(encoding="utf-8").strip())
            self.assertEqual(row["skill_name"], "omh-plan")
            self.assertEqual(row["source"], "local")

        kanban_task_claimed(task_id="T-1", board="B-1", assignee="w1", session_id="sess-42")
        kanban_task_blocked(task_id="T-2", board="B-1", assignee="w2", session_id="sess-42")
        kanban_task_completed(task_id="T-1", board="B-1", assignee="w1", session_id="sess-42")
        on_human_input_request()
        post_compaction()

        self.assertEqual(len(ctx.emitted), 3)
        self.assertEqual(ctx.emitted[-1][0], "sess-42")
        self.assertEqual(ctx.emitted[-1][1], "kanban.changed")

        board = ctx.rpcs["plugin.omh.work_board"]({}, session_id="sess-42")
        self.assertEqual(board["skill_events_count"], 1)
        self.assertEqual(len(board["kanban_tasks"]), 2)
        self.assertEqual(board["kanban_tasks"][0]["worker"], "w2")
        status = ctx.rpcs["plugin.omh.status"]({}, session_id="sess-42")
        self.assertEqual(status["compaction"]["compaction_count"], 1)
        self.assertEqual(status["human_input"]["request_count"], 1)
        dag = ctx.rpcs["plugin.omh.dag_state"]({}, session_id=None)
        self.assertEqual(dag["schema_version"], "omh_plugin_rpc_dag_state/v1")
        self.assertIn("runs", dag["dag"])

        self.assertTrue(emit_session_update(ctx, "sess-42", "test", {"ok": True}))
        self.assertTrue(post_omh_card(ctx, {"text": "OMH status"}, session_key="sess-42"))
        self.assertFalse(post_omh_card(ctx, {"text": "OMH status", "reject": True}, session_key="sess-42"))
        self.assertEqual(len(ctx.cards), 2)


class NativeSurfacesTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_ecosystem_state()

    def tearDown(self) -> None:
        reset_ecosystem_state()

    def test_warm_reviewer_is_opt_in_and_forks_read_only(self) -> None:
        ctx = _FakeFullHermesCtx()
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertEqual(configured_warm_reviewer_mode(home), "off")
            self.assertFalse(maybe_run_warm_reviewer(ctx, side_question_token="tok", hermes_home=home))
            self.assertEqual(ctx.fork_calls, [])

            (home / "config.yaml").write_text(
                "plugins:\n  entries:\n    omh:\n      settings:\n        warm_reviewer: on\n",
                encoding="utf-8",
            )
            self.assertEqual(configured_warm_reviewer_mode(home), "on")
            self.assertTrue(maybe_run_warm_reviewer(ctx, side_question_token="tok", hermes_home=home))
            self.assertEqual(len(ctx.fork_calls), 1)
            self.assertEqual(ctx.fork_calls[0][2]["tools"], ())
            self.assertEqual(ctx.fork_calls[0][2]["max_iterations"], 1)

    def test_context_references_expand_safely_and_reject_traversal(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plans = root / ".omh" / "plans"
            decisions = root / ".omh" / "decisions"
            plans.mkdir(parents=True)
            decisions.mkdir(parents=True)
            (plans / "roadmap.md").write_text("# Roadmap\nTrack B", encoding="utf-8")
            (decisions / "adr-01.md").write_text("# ADR 01\nUse stdlib", encoding="utf-8")
            (root / "secret.txt").write_text("top-secret", encoding="utf-8")

            plan_ref = OmhPlanReferenceProvider(base_dir=root)
            dec_ref = OmhDecisionReferenceProvider(base_dir=root)

            items = asyncio.run(plan_ref.autocomplete("road"))
            # Hermes prepends `@plan:` itself, so providers return bare stem.
            self.assertEqual([i.text for i in items], ["roadmap"])
            expanded = asyncio.run(plan_ref.expand("roadmap"))
            self.assertIn("Track B", expanded or "")
            self.assertIsNone(asyncio.run(plan_ref.expand("../secret.txt")))

            dec_expanded = asyncio.run(dec_ref.expand("adr-01"))
            self.assertIn("Use stdlib", dec_expanded or "")

            # Symlinked .omh directory must be rejected outright
            escape_ws = root / "escape_ws"
            escape_ws.mkdir()
            (escape_ws / ".omh").symlink_to(root / ".omh", target_is_directory=True)
            sym_ref = OmhPlanReferenceProvider(base_dir=escape_ws)
            self.assertEqual(asyncio.run(sym_ref.autocomplete("")), [])
            self.assertIsNone(asyncio.run(sym_ref.expand("roadmap")))

    def test_register_omh_native_surfaces_registers_all_four_categories(self) -> None:
        ctx = _FakeFullHermesCtx()
        summary = register_omh_native_surfaces(ctx)
        self.assertEqual(summary["idle_tasks"], ["omh_skill_health"])
        self.assertEqual(summary["blueprints"], [bp["key"] for bp in OMH_AUTOMATION_BLUEPRINTS])
        self.assertEqual(summary["context_references"], ["plan", "decision"])
        self.assertEqual(summary["commands"], ["omh-status", "omh-board", "persistent"])
        self.assertEqual(ctx.commands["omh-status"]["busy_policy"], "dispatch")
        self.assertIn("OMH plugin active", ctx.commands["omh-status"]["handler"](""))
        self.assertIn("omh skill_health", run_skill_health_idle_task())

    def test_persistent_fallback_leaves_an_existing_plugin_command_in_place(self) -> None:
        ctx = _FakeFullHermesCtx()
        ctx._manager = SimpleNamespace(_plugin_commands={"persistent": {"plugin_key": "another-plugin"}})
        summary = register_omh_native_surfaces(ctx)
        self.assertNotIn("persistent", ctx.commands)
        self.assertNotIn("persistent", summary["commands"])
        self.assertIn("omh-status", ctx.commands)

    def test_persistent_external_command_prepares_a_goal_without_echoing_the_request(self) -> None:
        ctx = _FakeFullHermesCtx()
        register_omh_native_surfaces(ctx)
        command = ctx.commands["persistent"]
        self.assertEqual(command["busy_policy"], "dispatch")
        self.assertIn("objective", command["args_hint"])
        handler = command["handler"]
        result = handler("start pause the job with PRIVATE_VALUE\n/goal clear", session_id="private-session")
        self.assertIn("/goal -- <objective>", result)
        self.assertIn("/goal status", result)
        self.assertIn("replace", result)
        self.assertNotIn("PRIVATE_VALUE", result)
        self.assertNotIn("/goal clear", result)
        self.assertNotIn("private-session", result)
        self.assertFalse(ctx.emitted)
        self.assertFalse(ctx.fork_calls)

    def test_persistent_external_controls_offer_only_user_issued_native_commands(self) -> None:
        ctx = _FakeFullHermesCtx()
        register_omh_native_surfaces(ctx)
        handler = ctx.commands["persistent"]["handler"]
        for action, command in (("status", "status"), ("pause", "pause"), ("resume", "resume"), ("stop", "clear")):
            with self.subTest(action=action):
                result = handler(action)
                self.assertIn(f"/goal {command}", result)
                self.assertIn("/goal status", result)
                self.assertIn("Hermes goal", result)
        for args in ("", "help", "start", "unknown", "stop something", "resume 999"):
            with self.subTest(args=args):
                result = handler(args)
                self.assertIn("/persistent start", result)
                self.assertNotIn("/goal clear", result)
                self.assertNotIn("/goal resume", result)
        self.assertFalse(ctx.emitted)
        self.assertFalse(ctx.fork_calls)


class FullRegisterIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_ecosystem_state()
        reset_rpc_state()

    def tearDown(self) -> None:
        reset_ecosystem_state()
        reset_rpc_state()

    def test_host_without_registration_capability_does_not_import_delegation(self) -> None:
        from omh.plugin_bundle.omh import register

        ctx = _FakeFullHermesCtx()
        ctx.register_delegation_provider = None
        with patch_module_stubs({"omh.plugin_bundle.omh.delegation_provider": None}):
            register(ctx)
        self.addCleanup(ctx.unload_callbacks[0])
        self.assertEqual(ctx.delegation_providers, [])
        self.assertIn("pre_llm_call", ctx.hooks)
        self.assertIn("plugin.omh.status", ctx.rpcs)

    def test_register_wires_track_b_surfaces_and_unload_resets_state(self) -> None:
        from omh.plugin_bundle.omh import register

        ctx = _FakeFullHermesCtx()
        register(ctx)
        self.assertEqual(len(ctx.delegation_providers), 1)
        self.assertEqual(ctx.delegation_providers[0].name, "omh")
        self.assertIn("plugin.omh.status", ctx.rpcs)
        self.assertIn("on_skill_lifecycle", ctx.hooks)
        self.assertIn("kanban_task_claimed", ctx.hooks)
        self.assertIn("post_compaction", ctx.hooks)
        self.assertEqual(len(ctx.unload_callbacks), 1)

        post_compaction()
        self.assertEqual(ecosystem_snapshot()["compaction"]["compaction_count"], 1)
        ctx.unload_callbacks[0]()
        self.assertEqual(ecosystem_snapshot()["compaction"]["compaction_count"], 0)

    def test_secondary_memory_collector_does_not_overwrite_plugin_surfaces(self) -> None:
        from omh.plugin_bundle.omh import register

        class _FakeManager:
            def __init__(self) -> None:
                self._plugins = {"omh": type("_Loaded", (), {"enabled": True})()}

        class _FakeMemoryCollector:
            def __init__(self, mgr: _FakeManager) -> None:
                self._manager = mgr
                self.memory_providers: list[object] = []
                self.rpcs: dict[str, object] = {}
                self.commands: dict[str, object] = {}

            def _plugin_context(self) -> object:
                return self

            def register_tool(self, *_a: object, **_kw: object) -> None:
                pass

            def register_hook(self, *_a: object, **_kw: object) -> None:
                pass

            def register_memory_provider(self, provider: object) -> None:
                self.memory_providers.append(provider)

            def register_delegation_provider(self, provider: object) -> None:
                raise AssertionError("secondary collector must not register delegation")

            def register_rpc(self, name: str, handler: object) -> None:
                self.rpcs[name] = handler

            def register_command(self, name: str, handler: object, **_kw: object) -> None:
                self.commands[name] = handler

        collector = _FakeMemoryCollector(_FakeManager())
        with patch_module_stubs({"omh.plugin_bundle.omh.delegation_provider": None}):
            register(collector)  # type: ignore[arg-type]
        self.assertEqual(len(collector.memory_providers), 1)
        self.assertEqual(collector.rpcs, {})
        self.assertEqual(collector.commands, {})


if __name__ == "__main__":
    unittest.main()

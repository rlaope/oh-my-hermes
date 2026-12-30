"""Wire regression: run in a disposable Hermes process, never against a provider."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class FastContract(unittest.TestCase):
    def setUp(self):
        from unittest.mock import Mock
        self.enterContext(unittest.mock.patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]))
        import test_omh_delegated_fast_mode as base
        self.fast = base.delegated_fast
        self.enterContext(unittest.mock.patch.dict(os.environ, HERMES_HOME=str(Path.cwd())))
        self.addCleanup(self.fast.reset)
        self.enterContext(unittest.mock.patch.object(self.fast, "_custom_beta", return_value=False))
        self.beta = "fast-mode-2026-02-01"
        self.request = {"model": "supported", "speed": "fast", "extra_body": {"speed": "fast", "keep": 1},
                        "extra_headers": {"Anthropic-Beta": "other, " + self.beta, "x-test": "kept"}}
        models = Mock(resolve_fast_mode_overrides=Mock(return_value={"speed": "fast"}))
        modules = base.patch_modules({"hermes_cli.models": models,
                                      "agent.anthropic_adapter": Mock(_FAST_MODE_BETA=self.beta)})
        self.enterContext(modules)
        self.route = dict(platform="subagent", api_mode="anthropic_messages", model="supported",
                          provider="anthropic", base_url="https://api.anthropic.com")

    def bind(self, sid, enabled=True):
        self.fast.bind(Path.cwd(), "a", sid, dict(session="a", spawn=True, speed=enabled, routed=True), True)
        self.addCleanup(self.fast.release, sid)

    def test_strip_only_fast_without_changing_caller(self):
        from copy import deepcopy
        original = deepcopy(self.request)
        for index, route in enumerate(({}, {"api_mode": "chat_completions"}, {"provider": "custom"},
                                       {"base_url": ""}, {"model": ""}, {"base_url": "http://api.anthropic.com"})):
            self.bind(str(index), bool(index))
            wire = self.fast.execute(self.request, lambda x: x, session_id=str(index), **(self.route | route))
            self.assertNotIn("speed", wire)
            self.assertEqual(wire["extra_body"], {"keep": 1})
            self.assertEqual({k.lower(): v for k, v in wire["extra_headers"].items()},
                             {"anthropic-beta": "other", "x-test": "kept"})
        self.assertEqual(self.request, original)

    def test_refusal_is_specific_and_single_use(self):
        from types import SimpleNamespace
        for sid in ("speed", "ambiguous", "other", "mixed", "timeout", "busy", "started"):
            self.bind(sid)
            if sid == "started":
                self.fast.execute(self.request, lambda x: x, session_id=sid, **self.route)
            error = TimeoutError() if sid == "timeout" else ValueError()
            if sid != "timeout":
                error.status_code = 429 if sid == "busy" else 400
                error.response = SimpleNamespace(status_code=error.status_code)
                error.body = dict(type="invalid_request_error", param="speed", code="unsupported_value")
                if sid == "ambiguous":
                    error.body.pop("code")
                if sid == "other":
                    error.body["param"] = "model"
                if sid == "mixed":
                    error.body["errors"] = [{"param": "model"}]

            def reject(wire):
                self.assertEqual(wire["extra_body"], {"keep": 1, "speed": "fast"})
                raise error

            with self.assertRaises(type(error)):
                self.fast.execute(self.request, reject, session_id=sid, **self.route)
            self.assertEqual(bool(self.fast.classify(error=error)), sid == "speed", sid)
            self.assertIsNone(self.fast.classify(error=error))


class MessagesWire(unittest.TestCase):
    @unittest.skipUnless(all(importlib.util.find_spec(name) for name in
                             ("hermes_cli", "anthropic", "openai")), "requires Hermes with both SDKs")
    def test_default_children(self):
        with tempfile.TemporaryDirectory() as home:
            home = str(Path(home).resolve())
            result = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--isolated-probe"], cwd=home,
                env={"HOME": home, "USERPROFILE": home, "HERMES_HOME": home, "TMPDIR": home,
                     "TMP": home, "TEMP": home, "HERMES_DISABLE_LAZY_INSTALLS": "1", "UV_OFFLINE": "1",
                     "PATH": os.defpath, "PYTHONIOENCODING": "utf-8"},
                capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-3000:])
            print(result.stdout, end="")


def probe():
    import json
    import socket
    from types import SimpleNamespace
    from unittest.mock import patch

    def deny(*args, **kwargs):
        raise AssertionError("No external connections")

    socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = deny
    # Some editable Hermes installs expose packages but not their adjacent modules.
    host = importlib.util.find_spec("hermes_cli")
    if host and host.origin:
        sys.path.insert(0, str(Path(host.origin).resolve().parents[1]))
    import httpx
    import test_omh_delegated_fast_mode as base
    from omh.plugin_bundle.omh.local_middleware import local_llm_execution_middleware
    from agent.subagents.spawn import _build_child_agent
    from agent.chat_completion_helpers import build_api_kwargs
    from agent.error_classifier import classify_api_error
    from hermes_cli.middleware import run_llm_execution_middleware
    from hermes_cli.plugins import _delivery_manager
    from agent import anthropic_adapter as adapter

    from itertools import product
    from hermes_cli.models import resolve_fast_mode_overrides

    def exercise(provider, source, main, enabled, oauth=False, *, endpoint=None, model=None, supported=True, zero=False, custom=False):
        case = base.DelegatedFast()
        case.setUp()
        os.environ["HERMES_HOME"] = str(case.bot)
        case.option("global", "on" if enabled else "off")
        if custom:
            from hermes_cli import config
            case.enterContext(patch.object(config, "get_custom_provider_extra_headers", return_value={
                "anthropic-beta": "client-only", "X-Transport-Test": "present"}))
        native = provider == "anthropic"
        mode = "anthropic_messages" if native else "chat_completions"
        endpoint = endpoint or ("https://api.anthropic.com" if native else "https://api.openai.com/v1")
        model = model or ("claude-fable-5-2" if native else "gpt-5.4")
        param, value = ("speed", "fast") if native else ("service_tier", "priority")
        if supported:
            case.assertEqual(resolve_fast_mode_overrides(model, provider=provider, base_url=endpoint,
                                                        tier="priority"), {param: value})
        parent = SimpleNamespace(session_id="a", model=model, provider=provider, api_mode=mode,
                                 base_url=endpoint, api_key="sk-ant-oat01-synthetic" if oauth else "synthetic",
                                 request_overrides={param: value} if main else {}, max_tokens=1024)
        starts = []
        goal = case.prepare(source, "a", model if supported else "gpt-5.4")

        def observe(**data):
            starts.append(data["child_session_id"])
            base.ledger.observe_subagent_start(dict(data, hermes_home=case.bot, omh_home=case.home / "omh"))

        # This process has its own plugin manager and a new home for each child.
        manager = _delivery_manager()
        manager._hooks["subagent_start"] = [observe]
        manager._hooks["transform_api_error_classification"] = [base.delegated_fast.classify]
        manager._middleware["llm_execution"] = [base.delegated_fast.execute, local_llm_execution_middleware]

        def build(args):
            return _build_child_agent(0, args["goal"], None, ["file"], None, 2, 1, parent,
                                      override_reasoning_effort="high")

        with patch.object(adapter, "_get_claude_code_version", return_value="2.1.332"):
            child = base.ledger.delegate_call_middleware("delegate_task", {"goal": goal}, build, "a")
        case.addCleanup(child.close)
        case.addCleanup(base.delegated_fast.release, child.session_id)
        case.assertEqual(starts, [child.session_id])
        case.assertEqual((child.provider, child.model, child.api_mode), (provider, model, mode))
        request = build_api_kwargs(child, [{"role": "user", "content": "test"}], [])
        if supported and native:
            case.assertEqual(request.get("extra_body", {}).get("speed"), "fast" if main else None)
        if custom:
            headers = request["extra_headers"]
            headers["AnThRoPiC-BeTa"] = headers.pop("anthropic-beta") + ",request-only"
        original = json.dumps(request)
        seen = []
        attempts = []
        beta = adapter._FAST_MODE_BETA

        def capture(client, req, **kwargs):
            body = json.loads(req.content)
            tokens = [part.strip() for part in req.headers.get("anthropic-beta", "").split(",")]
            seen.append((body.pop(param, None), tokens.count(beta)))
            case.assertNotIn("service_tier" if native else "speed", body)
            case.assertEqual(body["model"], request["model"])
            for key in ("thinking", "output_config", "reasoning_effort", "max_tokens"):
                case.assertEqual(body.get(key), request.get(key))
            if native:
                case.assertEqual(len(req.headers.get_list("anthropic-beta")), 1)
                expected = adapter._common_betas_for_base_url(endpoint)
                if oauth:
                    expected += adapter._OAUTH_ONLY_BETAS
                if custom:
                    case.assertEqual(req.headers["x-transport-test"], "present")
                    expected = [*expected, "client-only", "request-only"]
                case.assertCountEqual([item for item in tokens if item != beta], expected)
                case.assertEqual("authorization" in req.headers, oauth)
                case.assertEqual("x-api-key" in req.headers, not oauth)
                case.assertEqual("x-app" in req.headers, oauth)
            if zero and seen[-1][0] == "fast":
                return httpx.Response(429, request=req, headers={"anthropic-fast-input-tokens-limit": "0",
                    "retry-after-ms": "1"}, json={"type": "error", "error": {"type": "rate_limit_error"}})
            if native:
                return httpx.Response(400, request=req, json={"type": "error", "error": {
                    "type": "invalid_request_error", "message": "Fast mode is not supported for this model."}})
            return httpx.Response(400, request=req, json={"error": {"type": "invalid_request_error",
                                  "param": param, "code": "unsupported_parameter"}})

        def send(wire):
            attempts.append((wire.get("extra_body") or {}).get("speed"))
            if native:
                return child._anthropic_client.messages.create(**wire)
            return child.client.chat.completions.create(**wire)

        with patch.object(httpx.HTTPTransport, "handle_request", capture):
            for _ in range(3):
                try:
                    run_llm_execution_middleware(request, send, session_id=child.session_id,
                                                 platform=child.platform, model=child.model, provider=child.provider,
                                                 api_mode=child.api_mode, base_url=child.base_url)
                except Exception as exc:
                    if zero and getattr(exc, "status_code", None) == 429:
                        from agent.turn_recovery import recover_before_classification
                        case.assertIsNone(base.delegated_fast.classify(error=exc))
                        recovered, _ = recover_before_classification(child, exc, messages=[], api_messages=[],
                            api_kwargs=request, active_system_prompt="")
                        case.assertTrue(recovered)
                        request = build_api_kwargs(child, [{"role": "user", "content": "test"}], [])
                        case.assertNotIn("speed", request.get("extra_body", {}))
                        continue
                    if getattr(exc, "status_code", None) != 400:
                        raise
                    verdict = classify_api_error(exc, model=child.model, provider=provider, base_url=endpoint)
                    if not verdict.retryable:
                        break
        print(provider, source, "oauth" if oauth else "key", "main", main, "delegated", enabled,
              "supported", supported, "children", len(starts), param, "and fast beta count", seen)
        # A normal Anthropic child has no request-level beta list. The SDK client
        # may have OAuth or custom defaults which the execution hook cannot see.
        can_send = enabled and supported and (not native or main) and not custom
        if zero:
            case.assertEqual(attempts, ["fast", None])
            case.assertGreaterEqual(len(seen), 2)
            case.assertEqual(seen, [("fast", 1)] * (len(seen) - 1) + [(None, 0)])
            print("native 429 host attempts", len(attempts), "SDK sends", len(seen))
        else:
            case.assertEqual(seen, ([(value, int(native))] if can_send else []) + [(None, 0)])
            case.assertEqual(original, json.dumps(request))
        case.assertEqual(parent.request_overrides, {param: value} if main else {})
        case.doCleanups()

    def backend_probe():
        from agent import delegation_registry
        from agent.subagents.routes import resolve_task_routes
        from agent.subagents.spawn import _build_children
        from omh.plugin_bundle.omh.delegation_provider import OmhDelegationProvider
        delegation_registry.register_provider(OmhDelegationProvider())
        case = base.DelegatedFast()
        case.setUp()
        os.environ["HERMES_HOME"] = str(case.bot)
        case.option("global", "on")
        manager = _delivery_manager()
        manager._hooks["subagent_start"] = [lambda **data: base.ledger.observe_subagent_start(
            dict(data, hermes_home=case.bot, omh_home=case.home / "omh"))]
        parent = SimpleNamespace(session_id="a", model="gpt-5.4", provider="openai", api_mode="chat_completions",
            base_url="https://api.openai.com/v1", api_key="synthetic", request_overrides={}, max_tokens=1024)
        for layer, params in (("default_route", {}), ("tiers", {"omh_tier": "deep"}), ("roles", {"omh_role": "executor"})):
            task = {"goal": "Test configured route", **params}
            route = {"model": parent.model, "reasoning_effort": "high"}
            cfg = {"backend": "omh", "backends": {"omh": {layer: {next(iter(params.values())): route} if params else route}}}

            def spawn(_):
                routes, error = resolve_task_routes([task], cfg, parent)
                case.assertIsNone(error)
                case.assertFalse(routes[0].error)
                children, error = _build_children([task], [None], routes, top_role="", max_iterations=2,
                    parent_agent=parent, live_deleg_id=None, live_writers=[])
                case.assertIsNone(error)
                child = children[0][2]
                case.addCleanup(child.close)
                case.assertTrue(base.delegated_fast._children[case.bot, child.session_id].enabled)
                base.delegated_fast.release(child.session_id)
                return routes, child.session_id, child._subagent_id

            routes, session_id, subagent_id = base.ledger.delegate_call_middleware("delegate_task", task, spawn, "a")
            case.option("global", "off")

            def resume(_):
                children, error = _build_children([task], [None], routes, top_role="leaf", max_iterations=2,
                    parent_agent=parent, live_deleg_id=None, live_writers=[], rebuild=[{
                        "model": parent.model, "subagent_id": subagent_id, "session_id": session_id, "toolsets": ["file"]}])
                case.assertIsNone(error)
                child = children[0][2]
                case.addCleanup(child.close)
                case.assertEqual(child.session_id, session_id)
                case.assertTrue(base.delegated_fast._children[case.bot, session_id].enabled)
                base.delegated_fast.release(session_id)

            base.ledger.delegate_call_middleware("delegate_task", {"action": "continue", "subagent_id": subagent_id}, resume, "a")
            case.option("global", "on")
            print("Hermes backend", layer, "bound")
        atexit.register(case.doCleanups)

    # Hermes logging keeps the first profile's handler until this probe exits.
    # Keep that directory alive for the entire isolated process, not just one case.
    import atexit
    backend_probe()
    for provider, oauth in (("anthropic", False), ("anthropic", True), ("openai", False)):
        for source, main, enabled in product(("ordinary", "dag"), (False, True), (True, False)):
            exercise(provider, source, main, enabled, oauth)
    for oauth in (True, False):
        exercise("anthropic", "ordinary", True, True, oauth, custom=True)
    exercise("anthropic", "ordinary", True, True, zero=True)
    exercise("anthropic", "dag", True, True, endpoint="https://compatible.invalid", supported=False)
    exercise("anthropic", "dag", True, True, model="claude-sonnet-4-5", supported=False)


if __name__ == "__main__":
    if sys.argv[1:] == ["--isolated-probe"] and Path.home() == Path.cwd() == Path(os.environ["HERMES_HOME"]):
        probe()
    else:
        unittest.main()

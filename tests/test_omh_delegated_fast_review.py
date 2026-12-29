"""Regression cases for delegated Fast review; no network or profile needed."""
import asyncio
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from apps.omher.bridge.tests.symlink_support import CAN_SYMLINK, NO_SYMLINK
from tests.test_omh_delegated_fast_mode import delegated_fast as fast, ob


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.addCleanup(fast.reset)
        self.enterContext(patch.dict(os.environ, HERMES_HOME=str(self.home)))
        self.enterContext(patch.object(fast, "_custom_beta", return_value=False))
        self.bridge = ob.Bridge(token="test", hermes_home=self.home)
        self.bridge.local_desktop = True
        self.bridge._bot = Mock(return_value={"name": "blue", "path": str(self.home)})

    def op(self, **params):
        return asyncio.run(self.bridge.op_delegated_fast(params))

    def test_offline_is_not_a_connect_request(self):
        self.bridge._conn = AsyncMock(side_effect=AssertionError("boot"))
        self.bridge._target = AsyncMock(side_effect=AssertionError("attach"))
        with self.assertRaises(ob.BridgeError):
            self.op(scope="session", bot="blue")
        self.bridge._conn.assert_not_called()
        self.bridge._target.assert_not_called()

    def test_malformed_storage(self):
        self.op(scope="global", choice="on")
        path = self.home / ".omher" / "delegated-fast.json"
        self.assertTrue(path.is_file())
        for raw in ("[", "null", "[]", "{}", "x" * 200000):
            path.write_text(raw)
            with self.assertRaises(ob.BridgeError) as caught:
                self.op(scope="global")
            self.assertEqual(caught.exception.code, "bad_request")

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_linked_file_is_never_replaced(self):
        path = self.home / ".omher" / "delegated-fast.json"
        path.parent.mkdir()
        target = self.home / "target"
        target.write_text("unchanged")
        path.symlink_to(target)
        for choice in (None, "on", "off"):
            with self.assertRaises(ob.BridgeError):
                self.op(scope="global", choice=choice)
        self.assertEqual(target.read_text(), "unchanged")

    def test_refusal_after_server_error_and_native_recovery(self):
        from _module_patch import patch_modules
        try:
            from agent.fast_mode import fast_mode_unprovisioned  # noqa: F401
        except ImportError:
            # Standalone packaging has no Hermes; the wire probe exercises the real helper.
            self.enterContext(patch_modules({"agent.fast_mode": SimpleNamespace(
                fast_mode_unprovisioned=lambda e, req: req["extra_body"].get("speed") == "fast"
                and e.response.headers.get("anthropic-fast-input-tokens-limit") == "0")}))
        for status in (400, 422, 429):
            for nested in (True, False):
                fast.bind(self.home, "p", "c", dict(session="p", spawn=True, speed=True), True)
                self.addCleanup(fast.release, "c")
                calls = []
                for code in (503, status):
                    error = ValueError()
                    error.__cause__ = RuntimeError()
                    error.status_code = code
                    error.response = SimpleNamespace(status_code=code, headers={"anthropic-fast-input-tokens-limit": "0"})
                    body = dict(type="invalid_request_error", message="Fast mode is not supported for this model.")
                    error.body = dict(type="error", error=body) if nested else body
                    request = {"extra_body": {"speed": "fast"}, "extra_headers": {"anthropic-beta": "other,fast-mode-test"}}

                    def send(wire):
                        calls.append(wire)
                        raise error

                    with patch.object(fast, "_option", return_value={"speed": "fast"}), self.assertRaises(ValueError):
                        fast.execute(request, send, "m", "anthropic", "https://api.anthropic.com",
                                     session_id="c", platform="subagent", api_mode="anthropic_messages")
                    self.assertEqual(request["extra_body"]["speed"], "fast")
                    self.assertEqual(bool(fast.classify(error=error)), code in (400, 422))
                    self.assertIsNone(fast.classify(error=error))
                self.assertEqual(len(calls), 2)
                result = fast.execute(request, lambda wire: wire, "m", "anthropic", "https://api.anthropic.com",
                                      session_id="c", platform="subagent", api_mode="anthropic_messages")
                self.assertNotIn("speed", result["extra_body"])
                self.assertEqual(result["extra_headers"], {"anthropic-beta": "other"})

    def test_compaction_and_thread_identity(self):
        import sqlite3
        from contextlib import closing
        self.bridge.conns["blue"] = conn = SimpleNamespace(
            main_id="runtime", main_stored="first", connected=True, folders={})
        with closing(sqlite3.connect(self.home / "state.db")) as db:
            db.executescript("""
                CREATE TABLE sessions(id TEXT, source TEXT, parent_session_id TEXT,
                                      model_config TEXT, ended_at INTEGER, end_reason TEXT);
                INSERT INTO sessions VALUES ('first','cli',NULL,'{}',1,'compression'),
                  ('manual','cli','first','{}',2,'compression'),('auto','cli','manual','{}',NULL,NULL),
                  ('fresh','cli',NULL,'{}',NULL,NULL), ('thread-id','cli',NULL,'{}',NULL,NULL);
            """)
        args = dict(scope="session", bot="blue", expected="runtime")
        self.op(**args, choice="on")
        for sid in ("manual", "auto", "fresh"):
            conn.main_stored = sid
            self.assertEqual(self.op(**args)["enabled"], sid != "fresh")
            self.assertEqual(fast.enabled(self.home, sid), sid != "fresh")
        conn.main_id = "changed"
        with self.assertRaises(ob.BridgeError):
            self.op(**args, choice="on")
        self.assertFalse(fast.enabled(self.home, "fresh"))
        args["expected"] = "thread"
        conn.folders["thread"] = SimpleNamespace(kind="thread", runtime_id="r", stored_id="thread-id")
        self.assertFalse(self.op(**args, session="thread")["enabled"])
        conn.folders["thread"].kind = "folder"
        with self.assertRaises(ob.BridgeError):
            self.op(**args, session="thread", choice="on")

    def test_backend_config_and_continuation(self):
        from omh.plugin_bundle.omh import delegation_provider as provider, delegation_ledger as ledger
        self.enterContext(patch.object(provider.runtime_paths, "plugin_home", return_value=self.home))
        router = provider.build_omh_delegation_provider()
        for layer, task in (("default_route", {}), ("tiers", {"omh_tier": "deep"}), ("roles", {"omh_role": "executor"})):
            for tier in (None, "normal", "fast", "ultrafast"):
                self.op(scope="global", choice="on")
                route = {"model": "any"}
                if tier:
                    route["service_tier"] = tier
                config = {layer: {next(iter(task.values())): route} if task else route}

                def spawn(_):
                    picked = router.route_task({"index": 0, **task}, {"backends": {"omh": config}})
                    self.assertEqual(picked.get("service_tier"), tier)
                    fast.bind(self.home, "p", "c", ledger.current_call(), False, "sa-0-a")

                ledger.delegate_call_middleware("delegate_task", {}, spawn, "p")
                self.assertEqual((self.home, "c") in fast._children, tier is None)
                fast.release("c")
                if not tier:
                    self.op(scope="global", choice="off")
                    ledger.delegate_call_middleware("delegate_task", {"action": "continue", "subagent_id": "sa-0-a"},
                        lambda _: fast.bind(self.home, "p", "c", ledger.current_call(), False, "sa-0-a"), "p")
                    self.assertTrue(fast._children[self.home, "c"].enabled)
                    fast.release("c")
                fast.reset()

    def test_unload_and_caps(self):
        for i in range(1050):
            fast.arm(self.home, str(i), True)
            fast.bind(self.home, "p", str(i), dict(spawn=True, session="p", speed=True), True)
        self.assertLessEqual(len(fast._pending), 1024)
        self.assertLessEqual(len(fast._children), 1024)
        fast.reset()
        self.assertFalse(fast._children or fast._pending or fast._stopped)

    def test_omitted_beta_and_duplicate_casing(self):
        wire = {"extra_headers": {"Anthropic-Beta": "request,fast-mode-x"}}
        self.assertFalse(fast._messages_headers(wire, True, ("client,request",)))
        self.assertEqual(wire["extra_headers"], {"anthropic-beta": "request,client"})
        sentinel = object()
        wire = {"extra_headers": {"ANTHROPIC-BETA": sentinel, "anthropic-beta": "fast-mode-a", "other": "x"}}
        self.assertFalse(fast._messages_headers(wire, True))
        self.assertEqual(wire["extra_headers"], {"anthropic-beta": sentinel, "other": "x"})
        wire = {"extra_headers": {"ANTHROPIC-BETA": "a,fast-mode-x", "anthropic-beta": "a,b,fast-mode-x"}}
        self.assertTrue(fast._messages_headers(wire, True))
        self.assertEqual(wire["extra_headers"], {"anthropic-beta": "a,b,fast-mode-x"})

    def test_desktop_and_peer_refusals(self):
        self.bridge.peers["peer"] = SimpleNamespace(label="other")
        with self.assertRaises(ob.BridgeError) as caught:
            asyncio.run(self.bridge._peer_op({"op": "omh.delegated_fast", "bot": "peer:blue"}))
        self.assertEqual(caught.exception.code, "remote_bot")
        for desktop, read_only, phone in [(False, False, False), (True, True, False), (True, False, True)]:
            self.bridge.local_desktop = desktop
            self.bridge.read_only = read_only
            with self.assertRaises(ob.BridgeError):
                self.op(scope="global", phone=phone, choice="on")
        self.assertFalse((self.home / ".omher").exists())

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_linked_parent_is_rejected(self):
        target = self.home / "real"
        target.mkdir()
        link = self.home / "link"
        link.symlink_to(target, target_is_directory=True)
        self.bridge.home = link
        with self.assertRaises(ob.BridgeError):
            self.op(scope="global", choice="on")
        self.assertFalse(list(target.iterdir()))

    def test_directory_instead_of_preferences_is_rejected(self):
        (self.home / ".omher" / "delegated-fast.json").mkdir(parents=True)
        with self.assertRaises(ob.BridgeError):
            self.op(scope="global", choice="off")

    def test_immutable_exception_and_unrelated_child(self):
        class FrozenError(Exception):
            status_code = 422
            response = SimpleNamespace(status_code=422)
            body = dict(type="invalid_request_error", code="unsupported_parameter", param="service_tier")

            def __setattr__(self, key, value):
                raise AttributeError(key)

        error = FrozenError()
        with patch.object(fast, "_option", return_value={"service_tier": "priority"}):
            for sid in ("one", "two"):
                fast.bind(self.home, "p", sid, dict(spawn=True, session="p", speed=True), True)
            with self.assertRaises(FrozenError):
                fast.execute({}, Mock(side_effect=error), "m", "openai", "https://api.openai.com/v1",
                             session_id="one", platform="subagent")
            self.assertIsNone(fast.classify(error=FrozenError()))
            self.assertTrue(fast.classify(error=error))
            self.assertFalse(fast._children[self.home, "one"].enabled)
            self.assertTrue(fast._children[self.home, "two"].enabled)

    def test_same_child_id_never_crosses_homes_even_on_release_or_refusal(self):
        other = self.home / "other"
        other.mkdir()
        url = "https://api.openai.com/v1"

        def send(callback=lambda wire=None: wire or {}):
            return fast.execute({}, callback, "m", "openai", url, session_id="same", platform="subagent",
                                api_mode="chat_completions")

        error = ValueError()
        error.status_code = 400
        error.response = SimpleNamespace(status_code=400)
        error.body = dict(type="invalid_request_error", code="unsupported_parameter", param="service_tier")
        with patch.object(fast, "_option", return_value={"service_tier": "priority"}):
            fast.bind(self.home, "p", "same", dict(spawn=True, session="p", speed=True), True)
            with patch.dict(os.environ, HERMES_HOME=str(other)):
                self.assertEqual(send(), {})
                fast.bind(other, "p", "same", dict(spawn=True, session="p", speed=False), True)
                self.assertEqual(send(), {})
            with self.assertRaises(ValueError):
                send(Mock(side_effect=error))
            with patch.dict(os.environ, HERMES_HOME=str(other)):
                self.assertIsNone(fast.classify(error=error))
                fast.release("same")
            self.assertTrue(fast.classify(error=error))
            self.assertEqual(send(), {})

    def test_supported_fallback_is_not_the_approved_route(self):
        url = "https://api.openai.com/v1"
        call = dict(session="p", spawn=True, speed=True)
        with patch.object(fast, "_option", return_value={"service_tier": "priority"}):
            fast.configured_route(self.home, call, 0, dict(model="approved", provider="openai", base_url=url))
            fast.bind(self.home, "p", "c", call, False, "sa-0-123")

            def send(model="approved", provider="openai", endpoint=url, **body):
                return fast.execute(body, lambda wire: wire, model, provider, endpoint, session_id="c",
                                    platform="subagent", api_mode="chat_completions")

            self.assertNotIn("service_tier", send("fallback"))
            self.assertEqual(send().get("service_tier"), "priority")
            for result in (send("fallback"), send(provider="openai-api"), send(endpoint=url + "/other"),
                           send(extra_body={"model": "fallback"})):
                self.assertNotIn("service_tier", result)
            fast.release("c")
            resume = {"session": "p", "continue": "sa-0-123"}
            fast.bind(self.home, "p", "other-child", resume, False, "sa-0-123")
            self.assertIsNone(fast.execute({}, lambda wire=None: wire, "approved", "openai", url,
                                           session_id="other-child", platform="subagent"))
            fast.bind(self.home, "p", "c", resume, False, "sa-0-123")
            self.assertNotIn("service_tier", send("fallback"))
            self.assertEqual(send().get("service_tier"), "priority")

    def test_partial_output_never_reopens_a_refusal_window(self):
        for marker in ({"output_started": True}, {"partial_response": {}}):
            for status in (400, 503):
                fast.bind(self.home, "p", "c", dict(spawn=True, session="p", speed=True), True)
                for number, code in enumerate((status, 400)):
                    error = ValueError()
                    error.status_code = code
                    error.response = SimpleNamespace(status_code=code)
                    error.body = dict(type="invalid_request_error", param="service_tier", code="unsupported_value")
                    if not number:
                        vars(error).update(marker)
                    with patch.object(fast, "_option", return_value={"service_tier": "priority"}), self.assertRaises(ValueError):
                        fast.execute({}, Mock(side_effect=error), "m", "openai", "https://api.openai.com/v1",
                                     session_id="c", platform="subagent")
                    self.assertIsNone(fast.classify(error=error))
                fast.release("c")

    def test_mismatched_refusal_and_route_hints_do_not_authorize_retries(self):
        error = ValueError()
        error.status_code = 400
        error.response = SimpleNamespace(status_code=400)
        error.body = dict(type="invalid_request_error", code="unsupported_parameter", param="service_tier")
        fast.bind(self.home, "p", "c", dict(spawn=True, session="p", speed=True), True)
        with patch.object(fast, "_option", return_value={"service_tier": "priority"}), self.assertRaises(ValueError):
            fast.execute({}, Mock(side_effect=error), "m", "openai", "https://api.openai.com/v1",
                         session_id="c", platform="subagent", api_mode="chat_completions")
        self.assertIsNone(fast.classify(error=error, model="fallback", provider="openai"))
        self.assertIsNone(fast.classify(error=error, model="m", provider="other"))
        self.assertTrue(fast.classify(error=error, model="m", provider="openai"))

    def test_an_explicit_native_override_is_never_replaced(self):
        for configured in ({"service_tier": "ultrafast"}, {"extra_body": {"speed": "fast"}}):
            call = dict(session="p", spawn=True, speed=False)
            route = dict(model="m", request_overrides=configured)
            self.assertIs(fast.configured_route(self.home, call, 0, route), route)
            fast.bind(self.home, "p", "c", call, True, "sa-0-123")
            self.assertNotIn((self.home, "c"), fast._children)

    def test_partial_429_cannot_become_a_zero_limit_replay(self):
        error = ValueError()
        error.status_code = 429
        error.response = SimpleNamespace(status_code=429, headers={"anthropic-fast-input-tokens-limit": "0"})
        error.output_started = True
        fast.bind(self.home, "p", "c", dict(spawn=True, session="p", speed=True), True)
        original = {"speed": "fast", "unrelated": True}
        request = {"extra_body": original, "extra_headers": {"anthropic-beta": "host,fast-mode-test"}}
        with patch.object(fast, "_option", return_value={"speed": "fast"}), self.assertRaises(ValueError):
            fast.execute(request, Mock(side_effect=error), "m", "anthropic", "https://api.anthropic.com",
                         session_id="c", platform="subagent", api_mode="anthropic_messages")
        self.assertEqual(request["extra_body"], {"unrelated": True})
        self.assertEqual(original, {"speed": "fast", "unrelated": True})
        self.assertIsNone(fast.classify(error=error))

    def test_duplicate_preference_cannot_enable_fast(self):
        self.op(scope="global", choice="off")
        path = self.home / ".omher" / "delegated-fast.json"
        path.write_text('{"schema":"omh_fast/v2","values":{"global":false,"global":true}}')
        self.assertFalse(fast.enabled(self.home, "p"))
        with self.assertRaises(ob.BridgeError):
            self.op(scope="global")

    def test_windows_storage_contract_with_pinned_directories(self):
        from contextlib import contextmanager
        from omh.plugin_bundle.omh import fast_preferences as store
        opened = []

        @contextmanager
        def pin(path, *, writing=False):
            if path.is_symlink() or not path.is_dir():
                raise ValueError("linked directory")
            opened.append((path, writing))
            yield path

        with patch.object(store, "_windows", True), patch.object(store, "_pin_windows", pin):
            self.assertFalse(self.op(scope="global")["enabled"])
            self.assertFalse((self.home / ".omher").exists())
            self.assertTrue(self.op(scope="global", choice="on")["enabled"])
            self.assertFalse(self.op(scope="bot", bot="blue", choice="off")["enabled"])
            self.assertTrue(self.op(scope="bot", bot="blue", choice="inherit")["enabled"])
            self.assertIn((self.home / ".omher", True), opened)

    def test_windows_unc_rejected_before_open_and_swapped_file_not_read(self):
        from pathlib import PureWindowsPath
        from omh.plugin_bundle.omh import fast_preferences as store

        with patch.object(store, "_windows", True), patch.object(store, "_pin_windows") as pin:
            with self.assertRaises(ValueError):
                store.preference(PureWindowsPath(r"\\server\share\home"), choice="on")
            pin.assert_not_called()
            path = self.home / "delegated-fast.json"
            path.write_text('{"schema":"omh_fast/v2","values":{"global":true}}', encoding="utf-8")
            with patch.object(os.path, "samestat", return_value=False), patch.object(os, "read") as read:
                with self.assertRaises(ValueError):
                    store._read(self.home)
                read.assert_not_called()

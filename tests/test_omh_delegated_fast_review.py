"""Regression cases for delegated Fast review; no network or profile needed."""
import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tests.test_omh_delegated_fast_mode import delegated_fast as fast, ob


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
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

    def test_malformed_storage_and_links(self):
        self.op(scope="global", choice="on")
        path = self.home / ".omher" / "delegated-fast.json"
        self.assertTrue(path.is_file())
        for raw in ("[", "null", "[]", "{}", "x" * 200000):
            path.write_text(raw)
            with self.assertRaises(ob.BridgeError) as caught:
                self.op(scope="global")
            self.assertEqual(caught.exception.code, "bad_request")
        path.unlink()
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
        self.addCleanup(fast.reset)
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
                self.assertEqual("c" in fast._children, tier is None)
                fast.release("c")
                if not tier:
                    self.op(scope="global", choice="off")
                    ledger.delegate_call_middleware("delegate_task", {"action": "continue", "subagent_id": "sa-0-a"},
                        lambda _: fast.bind(self.home, "p", "c", ledger.current_call(), False, "sa-0-a"), "p")
                    self.assertTrue(fast._children["c"].enabled)
                    fast.release("c")
                fast.reset()

    def test_unload_and_caps(self):
        self.addCleanup(fast.reset)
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

    def test_linked_parent_and_directory_are_rejected(self):
        target = self.home / "real"
        target.mkdir()
        link = self.home / "link"
        link.symlink_to(target, target_is_directory=True)
        self.bridge.home = link
        with self.assertRaises(ob.BridgeError):
            self.op(scope="global", choice="on")
        self.assertFalse(list(target.iterdir()))
        self.bridge.home = self.home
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

        self.addCleanup(fast.reset)
        error = FrozenError()
        with patch.object(fast, "_option", return_value={"service_tier": "priority"}):
            for sid in ("one", "two"):
                fast.bind(self.home, "p", sid, dict(spawn=True, session="p", speed=True), True)
            with self.assertRaises(FrozenError):
                fast.execute({}, Mock(side_effect=error), "m", "openai", "https://api.openai.com/v1",
                             session_id="one", platform="subagent")
            self.assertIsNone(fast.classify(error=FrozenError()))
            self.assertTrue(fast.classify(error=error))
            self.assertFalse(fast._children["one"].enabled)
            self.assertTrue(fast._children["two"].enabled)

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

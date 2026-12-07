"""Regression tests for HERMES_HOME scoping, per-bot provider_ids cache, and atomic locked account writes."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
BRIDGE_DIR = TESTS_DIR.parent
for _p in (str(BRIDGE_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase, Env, TOKEN  # noqa: E402


class TestHermesHomeAndProviderIds(BridgeCase):
    async def test_default_connect_restores_hermes_home_on_success_and_error(self):
        seen_homes: list[str | None] = []
        fail_next = False

        @contextlib.asynccontextmanager
        async def fake_connect_gateway(endpoint=None):
            seen_homes.append(os.environ.get("HERMES_HOME"))
            if fail_next:
                raise RuntimeError("boom")
            yield object()

        fake_mod = types.SimpleNamespace(connect_gateway=fake_connect_gateway)
        fake_pkg = types.ModuleType("hermes_cli")
        with mock.patch.dict(sys.modules, {"hermes_cli": fake_pkg, "hermes_cli.gateway_client": fake_mod}):
            bridge = ob.Bridge(token=TOKEN, hermes_home=Path(tempfile.gettempdir()))
            target = Path("/tmp/fake-bot-home")

            # Previously absent: must be absent again after connect
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HERMES_HOME", None)
                async with contextlib.AsyncExitStack() as stack:
                    await bridge._default_connect(stack, target)
                self.assertNotIn("HERMES_HOME", os.environ)

            # Previously set: must be restored to original value
            with mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/original-home"}, clear=False):
                async with contextlib.AsyncExitStack() as stack:
                    await bridge._default_connect(stack, target)
                self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/original-home")

                # Error inside connect_gateway: must still restore original value
                fail_next = True
                with self.assertRaises(RuntimeError):
                    async with contextlib.AsyncExitStack() as stack:
                        await bridge._default_connect(stack, target)
                self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/original-home")

        self.assertEqual(seen_homes, [str(target), str(target), str(target)])

    async def test_provider_ids_isolated_per_bot_and_invalidated_on_config_mtime_change(self):
        seen: list[tuple[str, str | None]] = []

        def fake_lookup(slug: str) -> tuple[str, bool]:
            home = os.environ.get("HERMES_HOME")
            seen.append((slug, home))
            if home and home.endswith("friren"):
                return "friren-canonical", True
            cfg = Path(home) / "config.yaml" if home else None
            if cfg and cfg.exists() and "v2" in cfg.read_text(encoding="utf-8"):
                return "kami-v2", True
            return "kami-v1", True

        with mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/orig-root"}, clear=False), \
             mock.patch.object(ob, "provider_lookup", fake_lookup):
            async with Env(profiles=("kami", "friren")) as env:
                s = await self.open(env)
                r_kami = (await s.req("models.options", bot="kami"))["result"]
                r_friren = (await s.req("models.options", bot="friren"))["result"]
                self.assertEqual(r_kami["providers"][0]["id"], "kami-v1")
                self.assertEqual(r_friren["providers"][0]["id"], "friren-canonical")
                self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/orig-root")

                # Cached on repeated call with unchanged config.yaml
                before_calls = len(seen)
                r_kami_cached = (await s.req("models.options", bot="kami"))["result"]
                self.assertEqual(r_kami_cached["providers"][0]["id"], "kami-v1")
                self.assertEqual(len(seen), before_calls)

                # Mutating kami's config.yaml with a new mtime invalidates kami's cache entry only
                cfg = env.home / "profiles" / "kami" / "config.yaml"
                old_mtime = cfg.stat().st_mtime_ns
                cfg.write_text(cfg.read_text(encoding="utf-8") + "\n# v2\n", encoding="utf-8")
                os.utime(cfg, ns=(old_mtime + 2_000_000_000, old_mtime + 2_000_000_000))

                r_kami_v2 = (await s.req("models.options", bot="kami"))["result"]
                self.assertEqual(r_kami_v2["providers"][0]["id"], "kami-v2")
                self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/orig-root")

    async def test_fallback_read_and_set_scope_hermes_home(self):
        seen_homes: list[str | None] = []

        def fake_lookup(slug: str) -> tuple[str, bool]:
            seen_homes.append(os.environ.get("HERMES_HOME"))
            return slug.lower(), True

        with mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/orig-root"}, clear=False), \
             mock.patch.object(ob, "provider_lookup", fake_lookup), \
             mock.patch.object(ob, "hermes_path", lambda *a, **k: "/stub/hermes"):
            async with Env(profiles=("kami", "friren")) as env:
                kami_dir = env.home / "profiles" / "kami"
                friren_dir = env.home / "profiles" / "friren"
                got_kami = await env.bridge.op_fallback_get({"bot": "kami"})
                got_friren = await env.bridge.op_fallback_get({"bot": "friren"})
                self.assertEqual(got_kami["chain"], [])
                self.assertEqual(got_friren["chain"], [])
                self.assertIn(str(kami_dir), seen_homes)
                self.assertIn(str(friren_dir), seen_homes)
                self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/orig-root")

                seen_homes.clear()
                def fake_set(hermes, bot, chain, home, timeout):
                    cfg = env.home / "profiles" / bot / "config.yaml"
                    body = "".join(f"  - provider: {e['provider']}\n    model: {e['model']}\n" for e in chain)
                    cfg.write_text(cfg.read_text(encoding="utf-8") + f"fallback_providers:\n{body}", encoding="utf-8")
                    return 0, "ok"

                with mock.patch.object(ob, "run_hermes_fallback", fake_set):
                    res = await env.bridge.op_fallback_set({
                        "bot": "kami",
                        "chain": [{"provider": "openrouter", "model": "x-ai/grok-4.7"}],
                        "base": [],
                    })
                self.assertEqual(res["outcome"], "ok")
                self.assertTrue(seen_homes)
                self.assertTrue(all(h == str(kami_dir) for h in seen_homes))
                self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/orig-root")

    async def test_with_bot_home_waits_for_worker_on_cancellation_before_restoring_env(self):
        started = threading.Event()
        release = threading.Event()
        observed_after_cancel: list[str | None] = []

        def slow_worker():
            started.set()
            release.wait(5)
            observed_after_cancel.append(os.environ.get("HERMES_HOME"))
            return "done"

        with mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/orig-root"}, clear=False):
            bridge = ob.Bridge(token=TOKEN, hermes_home=Path(tempfile.gettempdir()))
            bot_home = Path("/tmp/bot-cancel-home")
            task = asyncio.ensure_future(bridge._with_bot_home(bot_home, slow_worker))
            while not started.is_set():
                await asyncio.sleep(0.01)

            task.cancel()
            await asyncio.sleep(0.03)
            # Worker is still running: _env_lock must remain held and HERMES_HOME must not be restored yet
            self.assertTrue(bridge._env_lock.locked())
            self.assertEqual(os.environ.get("HERMES_HOME"), str(bot_home))

            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(observed_after_cancel, [str(bot_home)])
            self.assertFalse(bridge._env_lock.locked())
            self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/orig-root")


class TestAtomicLockedAccounts(unittest.TestCase):
    def test_write_json_sets_0600_and_cleans_up_temp_file_on_error(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ob._write_json(root, "active.json", {"codex": "work"})
            target = root / "active.json"
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"codex": "work"})
            if os.name != "nt":
                self.assertEqual(oct(target.stat().st_mode & 0o777), "0o600")
            # No leftover temp files
            self.assertEqual([p.name for p in root.iterdir()], ["active.json"])

            # Error during replace cleans up temp file and leaves original untouched
            with mock.patch.object(ob.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    ob._write_json(root, "active.json", {"codex": "other"})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"codex": "work"})
            self.assertEqual([p.name for p in root.iterdir()], ["active.json"])

    def test_concurrent_account_mutations_are_serialized_and_atomic(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            errors: list[BaseException] = []
            created: list[str] = []
            guard = threading.Lock()

            def add_worker():
                try:
                    res = ob.add_account("codex", "", home)
                    with guard:
                        created.append(res["id"])
                except BaseException as exc:  # noqa: BLE001
                    with guard:
                        errors.append(exc)

            threads = [threading.Thread(target=add_worker) for _ in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            self.assertEqual(len(created), 12)
            self.assertEqual(len(set(created)), 12)

            # Concurrent set_active + label_account on shared JSON files
            def mutate_worker(idx: int):
                try:
                    aid = created[idx % len(created)]
                    ob.set_active_account("codex", aid, home)
                    ob.label_account("codex", aid, f"Account {idx}", home)
                    ob.label_account("codex", "default", f"Default {idx}", home)
                except BaseException as exc:  # noqa: BLE001
                    with guard:
                        errors.append(exc)

            mthreads = [threading.Thread(target=mutate_worker, args=(i,)) for i in range(16)]
            for t in mthreads:
                t.start()
            for t in mthreads:
                t.join()

            self.assertEqual(errors, [])
            root = ob.omher_accounts_root(home)
            active = json.loads((root / "active.json").read_text(encoding="utf-8"))
            self.assertIn(active["codex"], created)
            labels = json.loads((root / "labels.json").read_text(encoding="utf-8"))
            self.assertTrue(labels["codex"].startswith("Default "))
            # Verify account.json files are valid JSON and 0600 on POSIX
            for aid in created:
                acc_file = root / "codex" / aid / "account.json"
                data = json.loads(acc_file.read_text(encoding="utf-8"))
                self.assertIn("label", data)
                if os.name != "nt":
                    self.assertEqual(oct(acc_file.stat().st_mode & 0o777), "0o600")


if __name__ == "__main__":
    unittest.main()

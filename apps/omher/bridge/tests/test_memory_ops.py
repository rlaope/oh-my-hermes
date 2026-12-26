"""Unit tests for the bridge's OMH memory RPCs and Discord application emoji sync.

Zero live network calls: every Discord API interaction is mocked via an injected request stub,
and all store/config/export operations run inside isolated temporary directories.
"""
from __future__ import annotations

import asyncio
import base64
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from symlink_support import CAN_SYMLINK, NO_SYMLINK  # noqa: E402

ob._ensure_omh_importable()
from omh.memory import approve_project_memory_candidate, capture_project_memory_candidate  # noqa: E402
from omh.plugin_bundle.omh.memory_drawer import write_drawer  # noqa: E402
from omh.plugin_bundle.omh.memory_recall_settings import read_recall_glyph_setting  # noqa: E402
from omh.system.paths import OmhPaths  # noqa: E402

FAKE_TOKEN = "MTIzNDU2Nzg5MDEyMzQ1Njc4.FAKE_SECRET_TOKEN_NEVER_ECHO.abcdefgh1234567890"
APP_ID = "123456789012345678"
EMOJI_ID = "987654321098765432"


def _capture_approved(paths: OmhPaths, summary: str, *, wing: str, room: str) -> str:
    captured = capture_project_memory_candidate(
        paths,
        summary,
        record_type="fact",
        scope_kind="user-global",
        scope_ref="default",
        wing=wing,
        room=room,
    )
    if isinstance(captured.get("record"), dict) and captured["record"].get("record_id"):
        return str(captured["record"]["record_id"])
    approved = approve_project_memory_candidate(
        paths,
        captured["candidate"]["candidate_id"],
        approved_by="test",
    )
    return str(approved["record"]["record_id"])


def _seed_memory_store(hermes_home: Path, omh_home: Path) -> list[str]:
    paths = OmhPaths(omh_home=omh_home, hermes_home=hermes_home)
    r1_id = _capture_approved(
        paths,
        "omher uses SQLite for local memory indexing",
        wing="architecture",
        room="storage",
    )
    r2_id = _capture_approved(
        paths,
        "omher uses SQLite for local memory index queries",
        wing="architecture",
        room="storage",
    )
    write_drawer(omh_home, r1_id, "SQLite WAL mode keeps local reads fast and atomic.", source_label="design-note")
    return [r1_id, r2_id]


class MemoryBridgeOpsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.hermes_home = self.root / "hermes"
        self.omh_home = self.root / "omh"
        self.hermes_home.mkdir()
        self.omh_home.mkdir()
        (self.hermes_home / "config.yaml").write_text(
            f"model: test-model\nplugins:\n  entries:\n    omh:\n      enabled: true\n      settings:\n        omh_home: {self.omh_home}\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_bridge(self, *, discord_req=None) -> ob.Bridge:
        return ob.Bridge(
            token="test-token",
            hermes_home=self.hermes_home,
            discord_emoji_request=discord_req,
        )

    def test_memory_summary_and_reflect_end_to_end(self) -> None:
        _seed_memory_store(self.hermes_home, self.omh_home)
        bridge = self._make_bridge()

        before = asyncio.run(bridge.op_memory_summary({}))
        self.assertEqual(before["bot"], "default")
        self.assertEqual(before["approved_count"], 2)
        self.assertEqual(before["drawer_count"], 1)
        self.assertEqual(before["wing_count"], 1)
        self.assertEqual(before["graph_entities"], 0)
        self.assertEqual(before["graph_edges"], 0)
        self.assertFalse(before["discord_connected"])
        self.assertFalse(before["discord_emoji_synced"])
        self.assertEqual(before["recall_glyphs"]["discord"], "◫")

        reflected = asyncio.run(bridge.op_memory_reflect({}))
        self.assertTrue(reflected["ok"])
        self.assertGreater(reflected["entities"], 0)
        self.assertGreaterEqual(reflected["edges"], 1)
        self.assertIsInstance(reflected["duplicate_clusters"], int)
        self.assertIsInstance(reflected["contradiction_candidates"], int)

        after = asyncio.run(bridge.op_memory_summary({}))
        self.assertEqual(after["graph_entities"], reflected["entities"])
        self.assertEqual(after["graph_edges"], reflected["edges"])

    def test_memory_export_wiki_and_path_safety(self) -> None:
        _seed_memory_store(self.hermes_home, self.omh_home)
        bridge = self._make_bridge()
        vault = self.root / "obsidian-vault"

        res = asyncio.run(bridge.op_memory_export_wiki({"output_dir": str(vault), "include_drawers": True}))
        self.assertTrue(res["ok"])
        self.assertEqual(res["record_count"], 2)
        self.assertGreaterEqual(res["files_written"], 3)
        self.assertTrue((vault / "INDEX.md").is_file())
        storage_md = (vault / "architecture" / "storage.md").read_text(encoding="utf-8")
        self.assertIn("SQLite WAL mode keeps local reads fast and atomic.", storage_md)

        # Refuses blank, NUL, and symlinked output_dir
        for bad in ("", "   ", f"{vault}\x00evil"):
            with self.assertRaises(ob.BridgeError) as ctx:
                asyncio.run(bridge.op_memory_export_wiki({"output_dir": bad}))
            self.assertEqual(ctx.exception.code, "bad_request")

        if not CAN_SYMLINK:
            self.skipTest(NO_SYMLINK)
        real_dir = self.root / "real-vault"
        real_dir.mkdir()
        link_dir = self.root / "link-vault"
        link_dir.symlink_to(real_dir)
        with self.assertRaises(ob.BridgeError) as ctx:
            asyncio.run(bridge.op_memory_export_wiki({"output_dir": str(link_dir)}))
        self.assertEqual(ctx.exception.code, "unsafe_path")

    def test_memory_export_icons_atomic_and_symlink_safe(self) -> None:
        bridge = self._make_bridge()
        out_dir = self.root / "icons-out"

        res = asyncio.run(bridge.op_memory_export_icons({"output_dir": str(out_dir)}))
        self.assertTrue(res["ok"])
        svg_path = Path(res["svg"])
        png_path = Path(res["png"])
        self.assertTrue(svg_path.is_file())
        self.assertTrue(png_path.is_file())

        assets = ob._memory_icon_assets()
        self.assertEqual(svg_path.read_bytes(), assets["svg"].read_bytes())
        self.assertEqual(png_path.read_bytes(), assets["png"].read_bytes())
        self.assertTrue(png_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

        if not CAN_SYMLINK:
            self.skipTest(NO_SYMLINK)
        # Refuses symlinked target file
        victim = self.root / "victim.png"
        victim.write_bytes(b"original")
        bad_dir = self.root / "bad-icons"
        bad_dir.mkdir()
        (bad_dir / "omh-memory-book.png").symlink_to(victim)
        with self.assertRaises(ob.BridgeError) as ctx:
            asyncio.run(bridge.op_memory_export_icons({"output_dir": str(bad_dir)}))
        self.assertEqual(ctx.exception.code, "unsafe_path")
        self.assertEqual(victim.read_bytes(), b"original")

        # Refuses symlinked directory
        link_dir = self.root / "icons-link"
        link_dir.symlink_to(out_dir)
        with self.assertRaises(ob.BridgeError) as ctx:
            asyncio.run(bridge.op_memory_export_icons({"output_dir": str(link_dir)}))
        self.assertEqual(ctx.exception.code, "unsafe_path")

    def test_sync_discord_emoji_uploads_new_and_writes_config(self) -> None:
        (self.hermes_home / ".env").write_text(f"DISCORD_BOT_TOKEN='{FAKE_TOKEN}'\n", encoding="utf-8")
        calls: list[tuple[str, str, dict | None]] = []

        def fake_discord(method: str, path: str, token: str, payload: dict | None = None):
            self.assertEqual(token, FAKE_TOKEN)
            calls.append((method, path, payload))
            if method == "GET" and path == "/api/v10/applications/@me":
                return 200, {"id": APP_ID, "name": "Hermes"}
            if method == "GET" and path == f"/api/v10/applications/{APP_ID}/emojis":
                return 200, {"items": [{"id": "111111111111111111", "name": "other_icon"}]}
            if method == "POST" and path == f"/api/v10/applications/{APP_ID}/emojis":
                self.assertEqual(payload["name"], "omh_book")
                self.assertTrue(payload["image"].startswith("data:image/png;base64,"))
                decoded = base64.b64decode(payload["image"].split(",", 1)[1])
                self.assertEqual(decoded, ob._memory_icon_assets()["png"].read_bytes())
                return 201, {"id": EMOJI_ID, "name": "omh_book"}
            raise AssertionError(f"unexpected call: {method} {path}")

        bridge = self._make_bridge(discord_req=fake_discord)
        res = asyncio.run(bridge.op_memory_sync_discord_emoji({}))
        self.assertTrue(res["ok"])
        self.assertTrue(res["created"])
        self.assertEqual(res["emoji_name"], "omh_book")
        self.assertEqual(res["emoji_id"], EMOJI_ID)
        self.assertEqual(res["glyph"], f"<:omh_book:{EMOJI_ID}>")
        self.assertEqual([c[:2] for c in calls], [
            ("GET", "/api/v10/applications/@me"),
            ("GET", f"/api/v10/applications/{APP_ID}/emojis"),
            ("POST", f"/api/v10/applications/{APP_ID}/emojis"),
        ])

        # Config persisted and summary now reports synced
        read = read_recall_glyph_setting(self.hermes_home, "discord")
        self.assertEqual(read["value"], f"<:omh_book:{EMOJI_ID}>")
        self.assertEqual(read["source"], "recall_glyph_discord")
        summary = asyncio.run(bridge.op_memory_summary({}))
        self.assertTrue(summary["discord_connected"])
        self.assertTrue(summary["discord_emoji_synced"])
        self.assertEqual(summary["recall_glyphs"]["discord"], f"<:omh_book:{EMOJI_ID}>")

    def test_sync_discord_emoji_reuses_existing_idempotently(self) -> None:
        (self.hermes_home / ".env").write_text(f"export DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")
        calls: list[tuple[str, str]] = []

        def fake_discord(method: str, path: str, token: str, payload: dict | None = None):
            calls.append((method, path))
            if method == "GET" and path == "/api/v10/applications/@me":
                return 200, {"id": APP_ID}
            if method == "GET" and path == f"/api/v10/applications/{APP_ID}/emojis":
                return 200, {"items": [{"id": EMOJI_ID, "name": "omh_book"}]}
            raise AssertionError(f"POST must not be called when omh_book exists: {method} {path}")

        bridge = self._make_bridge(discord_req=fake_discord)
        res = asyncio.run(bridge.op_memory_sync_discord_emoji({}))
        self.assertTrue(res["ok"])
        self.assertFalse(res["created"])
        self.assertEqual(res["glyph"], f"<:omh_book:{EMOJI_ID}>")
        self.assertEqual(calls, [
            ("GET", "/api/v10/applications/@me"),
            ("GET", f"/api/v10/applications/{APP_ID}/emojis"),
        ])
        self.assertEqual(read_recall_glyph_setting(self.hermes_home, "discord")["value"], f"<:omh_book:{EMOJI_ID}>")

    def test_sync_discord_emoji_never_echoes_token_on_error(self) -> None:
        (self.hermes_home / ".env").write_text(f"DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")

        def fake_unauthorized(method: str, path: str, token: str, payload: dict | None = None):
            return 401, {"message": f"401: Unauthorized for {token}"}

        bridge = self._make_bridge(discord_req=fake_unauthorized)
        with self.assertRaises(ob.BridgeError) as ctx:
            asyncio.run(bridge.op_memory_sync_discord_emoji({}))
        self.assertEqual(ctx.exception.code, "discord_auth_failed")
        self.assertNotIn(FAKE_TOKEN, ctx.exception.message)
        self.assertNotIn("FAKE_SECRET_TOKEN", ctx.exception.message)

    def test_discord_emoji_request_refuses_non_emoji_endpoints(self) -> None:
        for method, path in (
            ("POST", "/api/v10/channels/123456789012345678/messages"),
            ("POST", "/api/v10/applications/@me"),
            ("DELETE", f"/api/v10/applications/{APP_ID}/emojis"),
            ("GET", "/api/v10/users/@me/guilds"),
        ):
            with self.assertRaises(ob.BridgeError) as ctx:
                ob.discord_emoji_request(method, path, FAKE_TOKEN)
            self.assertEqual(ctx.exception.code, "discord_sync_refused")
            self.assertNotIn(FAKE_TOKEN, ctx.exception.message)

        # Invalid token containing CR/LF is refused before opening any connection and never echoed
        bad_token = f"{FAKE_TOKEN}\r\nX-Injected: 1"
        with self.assertRaises(ob.BridgeError) as ctx:
            ob.discord_emoji_request("GET", "/api/v10/applications/@me", bad_token)
        self.assertEqual(ctx.exception.code, "discord_sync_failed")
        self.assertNotIn(FAKE_TOKEN, ctx.exception.message)

    def test_bot_connect_never_auto_syncs_discord_emoji_or_modifies_config(self) -> None:
        (self.hermes_home / ".env").write_text(f"DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")
        default_cfg = self.hermes_home / "config.yaml"
        default_bytes = (
            f"# 한국어 주석\r\n"
            f"model: test-model\r\n"
            f"plugins:\r\n"
            f"  entries:\r\n"
            f"    omh:\r\n"
            f"      enabled: true\r\n"
            f"      settings:\r\n"
            f"        omh_home: {self.omh_home}\r\n"
        ).encode("utf-8")
        default_cfg.write_bytes(default_bytes)
        kami_dir = self.hermes_home / "profiles" / "kami"
        kami_dir.mkdir(parents=True)
        kami_cfg = kami_dir / "config.yaml"
        kami_bytes = b"model: test-model\r\nplugins:\r\n  entries: {}\r\n"
        kami_cfg.write_bytes(kami_bytes)
        before_mtimes = (default_cfg.stat().st_mtime_ns, kami_cfg.stat().st_mtime_ns)
        calls: list[tuple[str, str]] = []

        def fake_discord(method: str, path: str, token: str, payload: dict | None = None):
            calls.append((method, path))
            raise AssertionError(f"Discord API must not be called on connect: {method} {path}")

        class _MinimalClient:
            def __init__(self) -> None:
                self.events: asyncio.Queue = asyncio.Queue()

        async def _fake_factory(_stack, _path, endpoint=None):
            return _MinimalClient()

        bridge = ob.Bridge(
            token="test-token",
            hermes_home=self.hermes_home,
            discord_emoji_request=fake_discord,
            gateway_factory=_fake_factory,
        )

        async def _connect_both() -> None:
            try:
                await bridge._conn("default")
                await bridge._conn("kami")
                await asyncio.sleep(0.05)
            finally:
                await bridge.close()

        asyncio.run(_connect_both())
        self.assertEqual(calls, [])
        self.assertEqual(default_cfg.read_bytes(), default_bytes)
        self.assertEqual(kami_cfg.read_bytes(), kami_bytes)
        self.assertEqual((default_cfg.stat().st_mtime_ns, kami_cfg.stat().st_mtime_ns), before_mtimes)
        self.assertFalse(hasattr(bridge, "_maybe_schedule_discord_emoji_sync"))
        self.assertFalse(hasattr(ob, "auto_sync_discord_emoji_if_needed"))

    def test_manual_sync_preserves_line_endings_and_handles_edge_cases(self) -> None:
        (self.hermes_home / ".env").write_text(f"DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")
        cfg = self.hermes_home / "config.yaml"

        def fake_discord(method: str, path: str, token: str, payload: dict | None = None):
            if method == "GET" and path == "/api/v10/applications/@me":
                return 200, {"id": APP_ID}
            if method == "GET" and path == f"/api/v10/applications/{APP_ID}/emojis":
                return 200, {"items": [{"id": EMOJI_ID, "name": "omh_book"}]}
            raise AssertionError(f"unexpected: {method} {path}")

        bridge = self._make_bridge(discord_req=fake_discord)

        # 1) CRLF + non-ASCII comment survives manual sync with zero bare LF or double CR
        crlf_original = (
            f"# 설정 메모 · 日本語\r\n"
            f"model: test-model\r\n"
            f"plugins:\r\n"
            f"  entries:\r\n"
            f"    omh:\r\n"
            f"      enabled: true\r\n"
            f"      settings:\r\n"
            f"        omh_home: {self.omh_home}\r\n"
        ).encode("utf-8")
        cfg.write_bytes(crlf_original)
        res = asyncio.run(bridge.op_memory_sync_discord_emoji({}))
        self.assertTrue(res["ok"])
        after_crlf = cfg.read_bytes()
        self.assertIn(f"recall_glyph_discord: '<:omh_book:{EMOJI_ID}>'".encode("utf-8"), after_crlf)
        self.assertIn("# 설정 메모 · 日本語".encode("utf-8"), after_crlf)
        self.assertTrue(after_crlf.endswith(b"\r\n"))
        self.assertNotIn(b"\r\r\n", after_crlf)
        self.assertEqual(after_crlf.replace(b"\r\n", b"").count(b"\n"), 0)

        # 2) Repeated manual sync is idempotent and leaves bytes unchanged
        res2 = asyncio.run(bridge.op_memory_sync_discord_emoji({}))
        self.assertTrue(res2["ok"])
        self.assertFalse(res2["created"])
        self.assertEqual(cfg.read_bytes(), after_crlf)

        # 3) Belt-and-suspenders: simulates older OMH (5.0.4-6.0.1) update_config writing mutator output directly
        from omh.install import config_adapter
        from omh.system.local_store import atomic_write_text

        cfg.write_bytes(crlf_original)

        def _legacy_update_config(path: Path, mutate, *, omh_home=None):
            raw = path.read_bytes().decode("utf-8")
            change = mutate(raw.replace("\r\n", "\n").replace("\r", "\n"))
            if change.changed:
                atomic_write_text(path, change.text)
            return config_adapter.ConfigUpdate(change.changed, change.changed, change.message, change.text, 1, True)

        with mock.patch.object(config_adapter, "update_config", side_effect=_legacy_update_config):
            res_legacy = asyncio.run(bridge.op_memory_sync_discord_emoji({}))
        self.assertTrue(res_legacy["ok"])
        after_legacy = cfg.read_bytes()
        self.assertTrue(after_legacy.endswith(b"\r\n"))
        self.assertNotIn(b"\r\r\n", after_legacy)
        self.assertEqual(after_legacy.replace(b"\r\n", b"").count(b"\n"), 0)

        # 4) LF stays LF and absent trailing newline stays absent
        lf_original = crlf_original.replace(b"\r\n", b"\n").rstrip(b"\n")
        cfg.write_bytes(lf_original)
        asyncio.run(bridge.op_memory_sync_discord_emoji({}))
        after_lf = cfg.read_bytes()
        self.assertNotIn(b"\r", after_lf)
        self.assertFalse(after_lf.endswith(b"\n"))

        # 5) Missing token refuses with no_discord_token and zero HTTP calls
        (self.hermes_home / ".env").unlink()
        with self.assertRaises(ob.BridgeError) as no_tok:
            asyncio.run(bridge.op_memory_sync_discord_emoji({}))
        self.assertEqual(no_tok.exception.code, "no_discord_token")

        # 6) Symlinked config.yaml is refused without modifying target
        if CAN_SYMLINK:
            (self.hermes_home / ".env").write_text(f"DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")
            target = self.root / "real-config.yaml"
            target.write_bytes(b"model: keep-me\r\n")
            cfg.unlink()
            cfg.symlink_to(target)
            with self.assertRaises(ob.BridgeError) as sym_err:
                asyncio.run(bridge.op_memory_sync_discord_emoji({}))
            self.assertEqual(sym_err.exception.code, "config_write_failed")
            self.assertEqual(target.read_bytes(), b"model: keep-me\r\n")

    def test_sync_discord_emoji_catches_omh_error_and_unpersisted_update(self) -> None:
        (self.hermes_home / ".env").write_text(f"DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")

        def fake_discord(method: str, path: str, token: str, payload: dict | None = None):
            if method == "GET" and path == "/api/v10/applications/@me":
                return 200, {"id": APP_ID}
            if method == "GET" and path == f"/api/v10/applications/{APP_ID}/emojis":
                return 200, {"items": [{"id": EMOJI_ID, "name": "omh_book"}]}
            raise AssertionError(f"unexpected: {method} {path}")

        bridge = self._make_bridge(discord_req=fake_discord)
        from omh.install import config_adapter
        from omh.installer import OmhError

        # 1) ConfigWriteRefused / OmhError -> BridgeError("config_write_failed") without leaking token
        with mock.patch.object(config_adapter, "update_config", side_effect=OmhError("refused")):
            with self.assertRaises(ob.BridgeError) as ctx:
                asyncio.run(bridge.op_memory_sync_discord_emoji({}))
            self.assertEqual(ctx.exception.code, "config_write_failed")
            self.assertNotIn(FAKE_TOKEN, ctx.exception.message)

        # 2) written=False when config readback does NOT have the glyph -> BridgeError("config_write_failed")
        unwritten = config_adapter.ConfigUpdate(
            changed=False, written=False, message="unchanged", text="", attempts=1, lock_enforced=True
        )
        with mock.patch.object(config_adapter, "update_config", return_value=unwritten):
            with self.assertRaises(ob.BridgeError) as ctx:
                asyncio.run(bridge.op_memory_sync_discord_emoji({}))
            self.assertEqual(ctx.exception.code, "config_write_failed")

    def test_manual_sync_serializes_under_memory_lock(self) -> None:
        (self.hermes_home / ".env").write_text(f"DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")
        active = 0
        max_active = 0
        guard = threading.Lock()
        entered = threading.Event()
        release = threading.Event()

        def slow_discord(method: str, path: str, token: str, payload: dict | None = None):
            nonlocal active, max_active
            with guard:
                active += 1
                max_active = max(max_active, active)
            try:
                if method == "GET" and path == "/api/v10/applications/@me":
                    entered.set()
                    release.wait(timeout=2.0)
                    return 200, {"id": APP_ID}
                if method == "GET" and path == f"/api/v10/applications/{APP_ID}/emojis":
                    return 200, {"items": [{"id": EMOJI_ID, "name": "omh_book"}]}
                raise AssertionError(f"unexpected: {method} {path}")
            finally:
                with guard:
                    active -= 1

        bridge = self._make_bridge(discord_req=slow_discord)

        async def _run_serialized():
            t_first = asyncio.create_task(bridge.op_memory_sync_discord_emoji({}))
            await asyncio.to_thread(entered.wait, 2.0)
            t_second = asyncio.create_task(bridge.op_memory_sync_discord_emoji({}))
            await asyncio.sleep(0.05)
            self.assertFalse(t_second.done())
            release.set()
            await asyncio.gather(t_first, t_second)

        asyncio.run(_run_serialized())
        self.assertEqual(max_active, 1)

    def test_env_reader_refuses_symlink_and_fifo_and_export_icons_wraps_oserror(self) -> None:
        if CAN_SYMLINK:
            secret_file = self.root / "real-secret.env"
            secret_file.write_text(f"DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")
            env_link = self.hermes_home / ".env"
            env_link.symlink_to(secret_file)
            self.assertIsNone(ob._read_discord_bot_token(self.hermes_home))
            env_link.unlink()

        if hasattr(os, "mkfifo"):
            fifo_path = self.hermes_home / ".env"
            os.mkfifo(fifo_path)
            try:
                self.assertIsNone(ob._read_env_file_no_follow(fifo_path))
            finally:
                fifo_path.unlink()

        out_dir = self.root / "icons-oserror"
        with mock.patch.object(ob, "_atomic_write_icon_file", side_effect=PermissionError("denied")):
            with self.assertRaises(ob.BridgeError) as ctx:
                ob.export_memory_icons(str(out_dir))
            self.assertEqual(ctx.exception.code, "memory_export_failed")

    def test_memory_summary_resilient_when_older_omh_lacks_memory_drawer(self) -> None:
        _seed_memory_store(self.hermes_home, self.omh_home)
        blocked = {
            "omh.plugin_bundle.omh.memory_drawer",
            "omh.plugin_bundle.omh.memory_graph",
            "omh.plugin_bundle.omh.memory_recall_settings",
            "omh.plugin_bundle.omh.memory_recall_support",
            "omh.plugin_bundle.omh.memory_store_io",
        }
        real_import = __import__

        def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name in blocked:
                raise ModuleNotFoundError(f"No module named {name!r}", name=name)
            return real_import(name, globals, locals, fromlist, level)

        with mock.patch.object(ob, "_ensure_omh_importable", return_value=None):
            with mock.patch("builtins.__import__", side_effect=fake_import):
                summary = ob.read_memory_summary(self.hermes_home, self.omh_home)

        self.assertEqual(summary["approved_count"], 2)
        self.assertEqual(summary["drawer_count"], 1)
        self.assertEqual(summary["wing_count"], 1)
        self.assertEqual(summary["recall_glyphs"]["discord"], "◫")

    def test_memory_actions_raise_clean_omh_update_required_when_older_omh(self) -> None:
        blocked = {
            "omh.workflows.memory_reflect",
            "omh.workflows.memory_wiki_export",
        }
        real_import = __import__

        def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name in blocked:
                raise ModuleNotFoundError(f"No module named {name!r}", name=name)
            return real_import(name, globals, locals, fromlist, level)

        with mock.patch.object(ob, "_ensure_omh_importable", return_value=None):
            with mock.patch("builtins.__import__", side_effect=fake_import):
                with self.assertRaises(ob.BridgeError) as ctx_reflect:
                    ob.run_bridge_memory_reflect(self.hermes_home, self.omh_home)
                self.assertEqual(ctx_reflect.exception.code, "omh_update_required")

                export_dir = self.root / "wiki-out"
                export_dir.mkdir()
                with self.assertRaises(ob.BridgeError) as ctx_wiki:
                    ob.run_bridge_memory_export_wiki(self.hermes_home, self.omh_home, str(export_dir))
                self.assertEqual(ctx_wiki.exception.code, "omh_update_required")

    def test_discord_sync_makes_zero_http_calls_when_older_omh(self) -> None:
        (self.hermes_home / ".env").write_text(f"DISCORD_BOT_TOKEN={FAKE_TOKEN}\n", encoding="utf-8")
        http_calls: list[tuple[str, str]] = []

        def spy_req(method, path, token, body):
            http_calls.append((method, path))
            raise AssertionError("Discord API must not be called when omh is too old")

        real_import = __import__

        def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "omh.plugin_bundle.omh.memory_recall_settings":
                raise ModuleNotFoundError(f"No module named {name!r}", name=name)
            return real_import(name, globals, locals, fromlist, level)

        with mock.patch.object(ob, "_ensure_omh_importable", return_value=None):
            with mock.patch("builtins.__import__", side_effect=fake_import):
                with self.assertRaises(ob.BridgeError) as ctx:
                    ob.sync_discord_emoji(self.hermes_home, self.omh_home, request_fn=spy_req)
                self.assertEqual(ctx.exception.code, "omh_update_required")

        self.assertEqual(http_calls, [])

    def test_ensure_omh_importable_prefers_candidate_with_memory_drawer(self) -> None:
        old_pkg = self.root / "old-site"
        (old_pkg / "omh").mkdir(parents=True)
        (old_pkg / "omh" / "__init__.py").write_text("OLD = True\n", encoding="utf-8")
        new_pkg = self.root / "new-site"
        (new_pkg / "omh" / "plugin_bundle" / "omh").mkdir(parents=True)
        (new_pkg / "omh" / "__init__.py").write_text("NEW = True\n", encoding="utf-8")
        (new_pkg / "omh" / "plugin_bundle" / "__init__.py").write_text("", encoding="utf-8")
        (new_pkg / "omh" / "plugin_bundle" / "omh" / "__init__.py").write_text("", encoding="utf-8")
        (new_pkg / "omh" / "plugin_bundle" / "omh" / "memory_drawer.py").write_text(
            "MARKER = 'v5.0.4'\n", encoding="utf-8"
        )
        (new_pkg / "omh" / "plugin_bundle" / "omh" / "memory_recall_settings.py").write_text(
            "RECALL_GLYPH_SURFACES = ('default', 'console', 'discord', 'slack', 'telegram')\n",
            encoding="utf-8",
        )
        self.assertFalse(ob._has_memory_drawer(old_pkg))
        self.assertTrue(ob._has_memory_drawer(new_pkg))

    def test_memory_summary_works_when_recall_glyph_surfaces_missing_but_reader_exists(self) -> None:
        import types

        _seed_memory_store(self.hermes_home, self.omh_home)
        partial_mod = types.ModuleType("omh.plugin_bundle.omh.memory_recall_settings")
        partial_mod.read_recall_glyph_setting = lambda _pdir, surface="": {
            "value": "<:omh_book:987654321098765432>" if surface == "discord" else "◫",
            "source": "recall_glyph_discord" if surface == "discord" else "default",
        }
        with mock.patch.object(ob, "_ensure_omh_importable", return_value=None):
            with mock.patch.dict(sys.modules, {"omh.plugin_bundle.omh.memory_recall_settings": partial_mod}):
                summary = ob.read_memory_summary(self.hermes_home, self.omh_home)

        self.assertEqual(summary["approved_count"], 2)
        self.assertEqual(summary["recall_glyphs"]["discord"], "<:omh_book:987654321098765432>")
        self.assertTrue(summary["discord_emoji_synced"])
        self.assertIn("console", summary["recall_glyphs"])

    def test_memory_list_approve_reject_pin_and_lineage(self) -> None:
        record_ids = _seed_memory_store(self.hermes_home, self.omh_home)
        paths = OmhPaths(omh_home=self.omh_home, hermes_home=self.hermes_home)
        pending1 = capture_project_memory_candidate(
            paths,
            "Exports handle empty rows without crashing",
            record_type="lesson",
            scope_kind="project",
            scope_ref="default",
            wing="engineering",
            room="csv",
            derived_from=[record_ids[0]],
            force_review=True,
        )
        cand1_id = str(pending1["candidate"]["candidate_id"])
        pending2 = capture_project_memory_candidate(
            paths,
            "Transient throwaway hypothesis to reject",
            record_type="lesson",
            scope_kind="project",
            scope_ref="default",
            wing="engineering",
            room="csv",
            force_review=True,
        )
        cand2_id = str(pending2["candidate"]["candidate_id"])
        bridge = self._make_bridge()

        listed = asyncio.run(bridge.op_memory_list({}))
        self.assertEqual(listed["bot"], "default")
        self.assertEqual(listed["counts"]["approved"], 2)
        self.assertEqual(listed["counts"]["pending"], 2)
        self.assertEqual({c["id"] for c in listed["candidates"]}, {cand1_id, cand2_id})

        approved = asyncio.run(bridge.op_memory_approve({"candidate_id": cand1_id}))
        self.assertTrue(approved["ok"])
        new_rec_id = approved["record_id"]
        self.assertTrue(new_rec_id)

        rejected = asyncio.run(bridge.op_memory_reject({"candidate_id": cand2_id, "reason": "noise"}))
        self.assertTrue(rejected["ok"])

        pinned = asyncio.run(bridge.op_memory_pin({"record_id": new_rec_id, "pinned": True}))
        self.assertTrue(pinned["ok"])
        self.assertTrue(pinned["pinned"])

        after = asyncio.run(bridge.op_memory_list({}))
        self.assertEqual(after["counts"]["approved"], 3)
        self.assertEqual(after["counts"]["pending"], 0)
        self.assertEqual(after["counts"]["pinned"], 1)
        self.assertEqual(after["records"][0]["id"], new_rec_id)
        self.assertTrue(after["records"][0]["pinned"])
        self.assertNotIn(cand1_id, {c["id"] for c in after["candidates"]})
        self.assertNotIn(cand2_id, {c["id"] for c in after["candidates"]})

        lineage = asyncio.run(bridge.op_memory_lineage({"record_id": new_rec_id}))
        self.assertTrue(lineage["found"])
        self.assertEqual(lineage["record_id"], new_rec_id)
        self.assertIn(record_ids[0], {a["record_id"] for a in lineage["ancestors"]})

        with self.assertRaises(ob.BridgeError) as bad_id:
            asyncio.run(bridge.op_memory_lineage({"record_id": "../etc/passwd"}))
        self.assertEqual(bad_id.exception.code, "bad_request")

    def test_named_kanban_board_validates_slug_and_reads_safely(self) -> None:
        bridge = self._make_bridge()
        with self.assertRaises(ob.BridgeError) as bad_slug:
            asyncio.run(bridge.op_bots_kanban_board_named({"board": "../escape"}))
        self.assertEqual(bad_slug.exception.code, "bad_request")

        res = asyncio.run(bridge.op_bots_kanban_board_named({"board": "default"}))
        self.assertEqual(res["omh"], "ok")
        self.assertIn(res["board"]["state"], ("no_board", "ok"))


if __name__ == "__main__":
    unittest.main()

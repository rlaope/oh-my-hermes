"""Unit tests for Track D bridge ops (rule 87: rooms, inbox, display, plugin audit, skills detail)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

import omher_bridge as ob


class _FakeConn:
    main_id = "sess-main-1"


class TrackDBridgeOpsTests(unittest.TestCase):
    def _bridge(self, rpc_results: dict[str, dict], bot_dir: Path | None = None) -> tuple[ob.Bridge, list[tuple[str, dict]]]:
        bridge = ob.Bridge(token="test")
        calls: list[tuple[str, dict]] = []
        conn = _FakeConn()

        async def _conn(_bot):
            return conn

        async def _call(_c, method, **kwargs):
            calls.append((method, kwargs))
            return rpc_results.get(method, {})

        bridge._conn = _conn  # type: ignore[method-assign]
        bridge._call = _call  # type: ignore[method-assign]
        if bot_dir is not None:
            bridge._bot = lambda _name: {"name": "default", "path": bot_dir}  # type: ignore[method-assign]
        return bridge, calls

    def test_rooms_inbox_and_display_ops_match_hermes_v0236(self) -> None:
        member_objs = [
            {"member_id": "alpha", "profile": "alpha", "handle": "alpha", "display_name": "Alpha"},
            {"member_id": "beta", "profile": "beta", "handle": "beta", "display_name": "Beta"},
        ]
        bridge, calls = self._bridge({
            "inbox.list": {"items": [{"session_id": "s1", "job_id": "j1", "job_name": "daily", "unread": True}], "unread_count": 1},
            "inbox.read": {"ok": True},
            "groups.list": {"rooms": [{"room_id": "r1", "name": "Ops", "members": member_objs, "disbanded_at": None}]},
            "groups.capabilities": {"seatable_profiles": ["alpha", "beta"]},
            "groups.create": {"room": {"room_id": "r2", "name": "New", "members": member_objs}},
            "groups.state": {
                "room": {"room_id": "r1", "name": "Ops", "members": member_objs},
                "driver_status": {"running": True, "working": True, "blocked": False},
            },
            "groups.log": {
                "events": [{"seq": 1, "kind": "message.member", "actor": {"kind": "member", "id": "alpha", "display_name": "Alpha"}, "payload": {"text": "hello"}}],
                "latest_seq": 1,
            },
            "groups.send": {"accepted": True, "driver_started": True},
            "groups.stop": {"cancelled": True},
            "display.status": {"supported": True, "installed": True, "running": True, "geometry": "1280x800"},
            "display.thumbnail": {"data_url": "data:image/png;base64,AAAA", "suppressed": False},
        })
        inbox = asyncio.run(bridge.op_inbox_list({"bot": "default"}))
        self.assertEqual(inbox["unread_count"], 1)
        self.assertTrue(asyncio.run(bridge.op_inbox_read({"bot": "default", "session_id": "s1"}))["ok"])

        rooms = asyncio.run(bridge.op_rooms_list({"bot": "default"}))
        self.assertEqual(rooms["rooms"][0]["room_id"], "r1")
        self.assertEqual(rooms["rooms"][0]["members"], ["Alpha", "Beta"])
        self.assertEqual(rooms["seatable"], ["alpha", "beta"])
        self.assertFalse(rooms["rooms"][0]["disbanded"])

        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_rooms_create({"bot": "default", "name": "TooSmall", "members": ["alpha"]}))

        created = asyncio.run(bridge.op_rooms_create({"bot": "default", "name": "New", "members": ["alpha", "beta"]}))
        self.assertEqual(created["name"], "New")
        self.assertEqual(created["members"], ["Alpha", "Beta"])
        create_call = next(kw for m, kw in calls if m == "groups.create")
        self.assertEqual(
            create_call["members"],
            [
                {"member_id": "alpha", "profile": "alpha", "handle": "alpha"},
                {"member_id": "beta", "profile": "beta", "handle": "beta"},
            ],
        )

        self.assertEqual(asyncio.run(bridge.op_rooms_state({"bot": "default", "room_id": "r1"}))["driver_status"], "working")
        log = asyncio.run(bridge.op_rooms_log({"bot": "default", "room_id": "r1"}))
        self.assertEqual(log["events"][0]["sender"], "Alpha")
        self.assertEqual(log["events"][0]["text"], "hello")

        self.assertTrue(asyncio.run(bridge.op_rooms_send({"bot": "default", "room_id": "r1", "text": "go"}))["accepted"])
        send_call = next(kw for m, kw in calls if m == "groups.send")
        self.assertTrue(send_call["event_id"].startswith("omher-"))
        self.assertEqual(send_call["payload"], {"text": "go", "thread_id": "main"})

        self.assertTrue(asyncio.run(bridge.op_rooms_stop({"bot": "default", "room_id": "r1"}))["cancelled"])

        ds = asyncio.run(bridge.op_display_status({"bot": "default"}))
        self.assertTrue(ds["running"])
        dt = asyncio.run(bridge.op_display_thumbnail({"bot": "default"}))
        self.assertTrue(dt["data_url"].startswith("data:image/png;"))
        self.assertEqual(len(calls), 11)
        self.assertNotIn("automations.run_now", bridge.ops)

    def test_plugins_audit_and_skills_detail_local_reads(self) -> None:
        with TemporaryDirectory() as tmp:
            bot_dir = Path(tmp)
            pdir = bot_dir / "plugins" / "sample"
            pdir.mkdir(parents=True)
            (pdir / "plugin.yaml").write_text("name: sample\nversion: '1.0.0'\n", encoding="utf-8")
            (pdir / "__init__.py").write_text("def register(ctx):\n    pass\n", encoding="utf-8")
            (bot_dir / "config.yaml").write_text("plugins:\n  isolation: host\n", encoding="utf-8")

            sdir = bot_dir / "skills" / "coding" / "demo-skill"
            sdir.mkdir(parents=True)
            (sdir / "SKILL.md").write_text("# Demo\n" + "x" * 400, encoding="utf-8")
            (bot_dir / "skills" / ".usage.json").write_text(
                json.dumps({"demo-skill": {"locked": True, "pinned": False}}),
                encoding="utf-8",
            )

            bridge, _ = self._bridge({}, bot_dir=bot_dir)

            async def _skills_list(_p):
                return {"skills": [{"name": "demo-skill", "description": "demo", "source": "profile"}]}

            bridge.op_skills_list = _skills_list  # type: ignore[method-assign]

            if sys.platform == "win32":
                with self.assertRaises(ob.BridgeError) as ctx:
                    asyncio.run(bridge.op_plugins_audit({"bot": "default", "name": "sample"}))
                self.assertEqual(ctx.exception.code, "unsupported")
            else:
                audit = asyncio.run(bridge.op_plugins_audit({"bot": "default", "name": "sample"}))
                self.assertEqual(audit["name"], "sample")
                self.assertEqual(audit["isolation"], "host")

            skills = asyncio.run(bridge.op_skills_detail({"bot": "default"}))
            self.assertEqual(len(skills["skills"]), 1)
            self.assertTrue(skills["skills"][0]["locked"])
            self.assertGreaterEqual(skills["skills"][0]["est_tokens"], 100)


if __name__ == "__main__":
    unittest.main()

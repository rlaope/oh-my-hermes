"""omher's record of the hosted rooms it made (BOUNDARY rule 98) and the elsewhere rows of disbanded rooms."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import stat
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

MEMBERS = [
    {"member_id": "alpha", "profile": "alpha", "handle": "alpha"},
    {"member_id": "beta", "profile": "beta", "handle": "beta"},
]


class _FakeConn:
    main_id = "sess-main-1"
    main_ids: set[str] = set()
    bot = {"name": "default", "path": None}  # no owner-forward link: `_call` answers


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class RoomOriginTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".omher"
        self.record = self.home / "rooms" / "created.json"

    def _bridge(self, rpc: dict, *, read_only: bool = False, clock=None) -> tuple[ob.Bridge, list[tuple[str, dict]]]:
        kw = {"clock": clock} if clock is not None else {}
        bridge = ob.Bridge(token="t", hermes_home=self.home.parent / "hermes", omher_home=self.home,
                           read_only=read_only, **kw)
        calls: list[tuple[str, dict]] = []
        conn = _FakeConn()

        async def _conn(_bot):
            return conn

        async def _call(_c, method, **kwargs):
            calls.append((method, kwargs))
            val = rpc.get(method)
            if callable(val):
                val = val(**kwargs)
            if isinstance(val, BaseException):
                raise val
            return val if val is not None else {}

        bridge._conn = _conn  # type: ignore[method-assign]
        bridge._call = _call  # type: ignore[method-assign]
        return bridge, calls

    def _create(self, bridge: ob.Bridge, name: str = "Ops") -> dict:
        return asyncio.run(bridge.op_rooms_create({"bot": "default", "name": name, "members": ["alpha", "beta"]}))

    def test_a_create_is_recorded_privately_and_list_marks_origin(self) -> None:
        bridge, _ = self._bridge({
            "groups.create": lambda **kw: {"room": {"room_id": kw["room_id"], "name": kw["name"], "members": MEMBERS}},
        })
        made = self._create(bridge)
        rows = json.loads(self.record.read_text())["rooms"]
        self.assertEqual([r["room_id"] for r in rows], [made["room_id"]])
        self.assertEqual((rows[0]["name"], rows[0]["bot"]), ("Ops", "default"))
        self.assertIsInstance(rows[0]["created_at"], float)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.record.stat().st_mode), 0o600)

        later = rows[0]["created_at"] + 5  # Hermes lists every room with its creation time
        listing, _ = self._bridge({"groups.list": {"rooms": [
            {"room_id": made["room_id"], "name": "Ops", "members": MEMBERS, "created_at": later},
            {"room_id": "room-script", "name": "Script", "members": MEMBERS, "created_at": later},
        ]}})
        rooms = asyncio.run(listing.op_rooms_list({"bot": "default"}))["rooms"]
        self.assertEqual([r["origin"] for r in rooms], ["omher", "elsewhere"])

    def test_rooms_from_before_the_record_began_stay_unknown(self) -> None:
        # an omher from before rule 98 made rooms it never recorded: the first recorded create must not turn every
        # older room (the person's own included) into "made elsewhere"
        bridge, _ = self._bridge({
            "groups.create": lambda **kw: {"room": {"room_id": kw["room_id"], "name": kw["name"], "members": MEMBERS}},
        })
        made = self._create(bridge)
        began = ob.created_rooms_since(self.home)
        assert began is not None
        since: float = began
        listing, _ = self._bridge({"groups.list": {"rooms": [
            {"room_id": "room-old", "name": "Old", "members": MEMBERS, "created_at": since - 3600},
            {"room_id": made["room_id"], "name": "Ops", "members": MEMBERS, "created_at": since + 60},
            {"room_id": "room-script", "name": "Script", "members": MEMBERS, "created_at": since + 120},
            {"room_id": "room-no-time", "name": "NoTime", "members": MEMBERS},
        ]}})
        rooms = {r["room_id"]: r for r in asyncio.run(listing.op_rooms_list({"bot": "default"}))["rooms"]}
        self.assertNotIn("origin", rooms["room-old"])
        self.assertEqual(rooms[made["room_id"]]["origin"], "omher")
        self.assertEqual(rooms["room-script"]["origin"], "elsewhere")
        self.assertNotIn("origin", rooms["room-no-time"])  # no time from Hermes: unknown, shown as before
        # disbanding keeps the record's start
        asyncio.run(bridge.op_rooms_disband({"bot": "default", "room_id": made["room_id"]}))
        self.assertEqual(ob.created_rooms_since(self.home), since)

    def test_no_record_or_an_unreadable_one_marks_no_origin(self) -> None:
        listing, _ = self._bridge({"groups.list": {"rooms": [{"room_id": "r1", "name": "A", "members": MEMBERS}]}})
        self.assertNotIn("origin", asyncio.run(listing.op_rooms_list({"bot": "default"}))["rooms"][0])
        self.record.parent.mkdir(parents=True)
        self.record.write_text("{not json")
        self.assertNotIn("origin", asyncio.run(listing.op_rooms_list({"bot": "default"}))["rooms"][0])
        # a create does not overwrite the unreadable record (that would turn every other room into "elsewhere")
        bridge, _ = self._bridge({"groups.create": {"room": {"room_id": "r2", "name": "B", "members": MEMBERS}}})
        with self.assertLogs("omher.bridge", level="ERROR"):
            self.assertEqual(self._create(bridge, "B")["room_id"], "r2")
        self.assertEqual(self.record.read_text(), "{not json")

    def test_a_failed_write_does_not_fail_the_create(self) -> None:
        self.home.mkdir(parents=True)
        (self.home / "rooms").write_text("a file where the folder goes")
        bridge, _ = self._bridge({"groups.create": {"room": {"room_id": "r9", "name": "Ops", "members": MEMBERS}}})
        with self.assertLogs("omher.bridge", level="ERROR") as logs:
            self.assertEqual(self._create(bridge)["room_id"], "r9")
        self.assertIn("r9 NOT recorded", logs.output[0])

    def test_a_read_only_bridge_writes_no_record(self) -> None:
        bridge, _ = self._bridge({"groups.create": {"room": {"room_id": "r1", "name": "Ops", "members": MEMBERS}}},
                                 read_only=True)
        self._create(bridge)
        self.assertFalse(self.home.exists())

    def test_the_record_keeps_the_newest_500_and_disband_drops_the_id(self) -> None:
        ob._write_created_rooms(self.home, [{"room_id": f"r{i}", "name": "x", "bot": "d", "created_at": 1.0}
                                            for i in range(500)], 0.0)
        bridge, _ = self._bridge({"groups.create": {"room": {"room_id": "r-new", "name": "N", "members": MEMBERS}},
                                  "groups.disband": {}})
        self._create(bridge, "N")
        ids = [r["room_id"] for r in ob.read_created_rooms(self.home)]
        self.assertEqual(len(ids), ob.ROOMS_CREATED_MAX)
        self.assertEqual((ids[0], ids[-1]), ("r1", "r-new"))
        asyncio.run(bridge.op_rooms_disband({"bot": "default", "room_id": "r-new"}))
        self.assertNotIn("r-new", [r["room_id"] for r in ob.read_created_rooms(self.home)])


class ElsewhereDisbandedRoomTests(unittest.TestCase):
    SESSIONS = [
        {"id": "s-live", "source": "bot_room", "title": "Group: room-live", "started_at": 3.0},
        {"id": "s-gone", "source": "bot_room", "title": "Group: room-gone", "started_at": 2.0},
        {"id": "s-tg", "source": "telegram", "title": "Group: room-gone", "started_at": 1.0},
    ]

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.clock = _Clock()
        self.bridge = ob.Bridge(token="t", hermes_home=Path(tmp.name) / "hermes", omher_home=Path(tmp.name) / ".omher",
                                clock=self.clock)
        self.lists = 0
        self.fail = False

        async def _list(_conn, **_kw):
            return [dict(r) for r in self.SESSIONS]

        async def _call(_conn, method, **kw):
            if method == "groups.list":
                self.lists += 1
                self.assertIs(kw.get("include_disbanded"), True)
                if self.fail:
                    raise RuntimeError("gateway down")
                return {"rooms": [{"room_id": "room-live"}, {"room_id": "room-gone", "disbanded_at": 5.0}]}
            return {"sessions": []}

        self.bridge._list = _list  # type: ignore[method-assign]
        self.bridge._call = _call  # type: ignore[method-assign]
        ob_read = ob.read_session_facts
        ob.read_session_facts = lambda _p, _ids: {}
        self.addCleanup(setattr, ob, "read_session_facts", ob_read)

    def _ids(self) -> list[str]:
        return [a["id"] for a in asyncio.run(self.bridge._elsewhere(_FakeConn()))]

    def test_a_disbanded_rooms_bot_room_row_is_hidden_and_the_list_is_cached(self) -> None:
        self.assertEqual(self._ids(), ["s-live", "s-tg"])
        self.clock.now += 20
        self.assertEqual(self._ids(), ["s-live", "s-tg"])
        self.assertEqual(self.lists, 1)
        self.clock.now += ob.DISBANDED_ROOMS_TTL
        self._ids()
        self.assertEqual(self.lists, 2)

    def test_a_failed_groups_list_hides_nothing(self) -> None:
        self.fail = True
        self.assertEqual(self._ids(), ["s-live", "s-gone", "s-tg"])


if __name__ == "__main__":
    unittest.main()

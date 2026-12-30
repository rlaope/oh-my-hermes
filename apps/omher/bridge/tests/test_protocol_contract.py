"""The published UI <-> bridge surface (apps/omher/api/protocol.json, generated from src/lib/protocol.ts) is served:
every op a client may call there is one the bridge registers in ``Bridge.ops``. Ops the bridge serves beyond it are
the window's ops typed outside protocol.ts, listed here so a new one is a decision, not an accident.
Builds a Bridge on a temp Hermes home: no real profile, no gateway."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

SCHEMA = HERE.parent.parent / "api" / "protocol.json"

# UI ops a real bridge does not serve on purpose (the mock bridge has them): op -> why. None today.
MOCK_ONLY: dict[str, str] = {}

# Ops the bridge serves that are not in protocol.json: op -> where the window types it.
BRIDGE_EXTRAS: dict[str, str] = {
    "projects.list": "src/threads/types.ts ThreadOps",
    "thread.create": "src/threads/types.ts ThreadOps",
    "thread.list": "src/threads/types.ts ThreadOps",
    "thread.handover": "src/threads/types.ts ThreadOps",
    "thread.move": "src/threads/types.ts ThreadOps",
    "thread.open": "src/threads/types.ts ThreadOps",
    "thread.project": "src/threads/types.ts ThreadOps",
    "thread.prs": "src/threads/types.ts ThreadOps",
    "thread.remove": "src/threads/types.ts ThreadOps",
    "kanban.list": "src/items/client.ts",
    "kanban.show": "src/items/client.ts",
    "kanban.comment": "src/items/client.ts",
    "kanban.unblock": "src/items/client.ts",
    "runs.node_session": "src/harness/client.ts",
    "memory.summary": "src/settings/memory/client.ts",
    "memory.list": "src/settings/memory/client.ts",
    "memory.lineage": "src/settings/memory/client.ts",
    "memory.approve": "src/settings/memory/client.ts",
    "memory.reject": "src/settings/memory/client.ts",
    "memory.pin": "src/settings/memory/client.ts",
    "memory.reflect": "src/settings/memory/client.ts",
    "memory.export_wiki": "src/settings/memory/client.ts",
    "memory.export_icons": "src/settings/memory/client.ts",
    "memory.sync_discord_emoji": "src/settings/memory/client.ts",
    "bots.kanban_board_named": "src/items/board.ts",
}


class ProtocolContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        home = Path(cls._tmp.name) / "hermes"
        home.mkdir()
        (home / "config.yaml").write_text("model: x\n", encoding="utf-8")
        cls.bridge_ops = set(ob.Bridge(token="t", hermes_home=home).ops)
        cls.schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        cls.ui_ops = set(cls.schema["ops"])

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_the_schema_lists_ops(self):
        self.assertEqual(self.schema["version"], 1)
        self.assertIn("chat.send", self.ui_ops)
        self.assertGreater(len(self.ui_ops), 50)

    def test_every_published_op_is_served_by_the_bridge(self):
        missing = sorted(self.ui_ops - self.bridge_ops - set(MOCK_ONLY))
        self.assertEqual(missing, [], "ops in api/protocol.json the bridge does not register in Bridge.ops")

    def test_mock_only_ops_are_really_absent_and_published(self):
        for op in MOCK_ONLY:
            self.assertIn(op, self.ui_ops, op)
            self.assertNotIn(op, self.bridge_ops, f"{op} is served now: drop it from MOCK_ONLY")

    def test_bridge_only_ops_are_the_listed_extras(self):
        extras = sorted(self.bridge_ops - self.ui_ops)
        self.assertEqual(extras, sorted(BRIDGE_EXTRAS),
                         "a bridge op outside api/protocol.json: add it to protocol.ts' OpMap, or to BRIDGE_EXTRAS "
                         "with where the window types it")


if __name__ == "__main__":
    unittest.main()

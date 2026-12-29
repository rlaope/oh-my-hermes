"""GenUI cards read the same stored revision as the Hermes Desktop plugin."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402


class _FakeHeaders:
    def __init__(self, pairs):
        self._pairs = [(k.lower(), v) for k, v in pairs]

    def get_all(self, name: str) -> list[str]:
        low = name.lower()
        return [v for k, v in self._pairs if k == low]

    def get(self, name: str, default: str = "") -> str:
        vals = self.get_all(name)
        return vals[0] if vals else default

    def raw_items(self):
        return list(self._pairs)


class _FakeWs:
    def __init__(self, headers=()):
        self.request = SimpleNamespace(headers=_FakeHeaders(headers))
        self.sent: list[dict] = []

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))


KEY = "fedcba9876543210"


class GenuiTaskCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.path = self.home / "plugin-data" / "genui" / "components" / f"{KEY}.json"
        self.path.parent.mkdir(parents=True)

    def save(self, record):
        replacement = self.path.with_suffix(".tmp")
        replacement.write_text(json.dumps(record), encoding="utf-8")
        replacement.replace(self.path)

    def test_reads_new_revision_and_only_the_task_text(self):
        record = {"key": KEY, "id": "live-ops-board", "type": "task_card", "rev": 1,
                  "document": "<script>throw 1</script>", "props": {"title": "Live Ops board read", "status": "running",
                   "steps": [{"label": "Trace", "state": "running"}], "actions": [{"url": "https://example.org"}]}}
        self.save(record)
        first = ob.read_genui_task_card(self.home, KEY)
        self.assertEqual(first, {"rev": 1, "title": "Live Ops board read", "status": "running", "status_text": "",
                                 "explanation": "", "steps": [{"label": "Trace", "state": "running", "detail": ""}]})
        record["rev"] = 2
        record["props"]["status"] = "done"
        self.save(record)
        self.assertEqual(ob.read_genui_task_card(self.home, KEY), {**first, "rev": 2, "status": "done"})

    def test_rejects_malformed_key_mismatched_record_or_unsupported_type(self):
        with self.assertRaises(ob.BridgeError):
            ob.read_genui_task_card(self.home, "../private")
        for key, kind, rev in [("0123456789abcdef", "task_card", 1), (KEY, "pr_card", 1), (KEY, "task_card", True)]:
            self.save({"key": key, "type": kind, "rev": rev, "props": {}})
            self.assertIsNone(ob.read_genui_task_card(self.home, KEY))

    def test_bounds_steps_replaces_lone_surrogates_and_rejects_duplicates_or_oversized(self):
        # Lone UTF-16 surrogates in JSON are replaced rather than breaking UTF-8 bridge encoding; >32 steps are capped.
        self.path.write_text(
            '{"key":"' + KEY + '","type":"task_card","rev":1,"props":{"title":"bad\\ud800title",'
            '"steps":' + json.dumps([{"label": f"s{i}", "state": "done"} for i in range(40)]) + "}}",
            encoding="utf-8",
        )
        card = ob.read_genui_task_card(self.home, KEY)
        self.assertIsNotNone(card)
        self.assertEqual(card["title"], "bad?title")
        self.assertEqual(len(card["steps"]), 32)
        # Duplicate JSON keys are refused by _local_json.
        self.path.write_text('{"key":"' + KEY + '","key":"' + KEY + '","type":"task_card","rev":1,"props":{}}', encoding="utf-8")
        self.assertIsNone(ob.read_genui_task_card(self.home, KEY))
        # Files over 1 MiB are refused unread by read_page_file.
        self.path.write_text(" " * (ob.MEMORY_FILE_BYTES + 16), encoding="utf-8")
        self.assertIsNone(ob.read_genui_task_card(self.home, KEY))

    def test_bridge_handle_frame_guards_phone_peer_and_read_only(self):
        self.save({"key": KEY, "type": "task_card", "rev": 1, "props": {"title": "Local"}})
        bridge = ob.Bridge(token="t", hermes_home=self.home)
        desktop = _FakeWs()
        asyncio.run(bridge._handle_frame(desktop, json.dumps({"id": "1", "op": "genui.component", "bot": "default", "key": KEY})))
        self.assertTrue(desktop.sent[-1]["ok"], desktop.sent[-1])
        self.assertEqual(desktop.sent[-1]["result"]["card"]["title"], "Local")
        # Phone WebSocket is refused with forbidden.
        phone = _FakeWs([("X-Omher-Client", "phone")])
        asyncio.run(bridge._handle_frame(phone, json.dumps({"id": "2", "op": "genui.component", "bot": "default", "key": KEY})))
        self.assertEqual(phone.sent[-1]["error"]["code"], "forbidden")
        # Unattached colon bot is rejected with unknown_bot; attached peer bot is refused with remote_bot.
        asyncio.run(bridge._handle_frame(desktop, json.dumps({"id": "3a", "op": "genui.component", "bot": "mac:mini", "key": KEY})))
        self.assertEqual(desktop.sent[-1]["error"]["code"], "unknown_bot")
        bridge.peers["mac"] = SimpleNamespace(label="Mac")
        asyncio.run(bridge._handle_frame(desktop, json.dumps({"id": "3b", "op": "genui.component", "bot": "mac:mini", "key": KEY})))
        self.assertEqual(desktop.sent[-1]["error"]["code"], "remote_bot")
        self.assertIn("GenUI task cards are read on the computer", desktop.sent[-1]["error"]["message"])
        # Read-only real-home bridge refuses genui.component with real_home_guarded.
        guarded = ob.Bridge(token="t", hermes_home=self.home, read_only=True)
        asyncio.run(guarded._handle_frame(desktop, json.dumps({"id": "4", "op": "genui.component", "bot": "default", "key": KEY})))
        self.assertEqual(desktop.sent[-1]["error"]["code"], "real_home_guarded")

    def test_missing_and_linked_records_fall_back(self):
        self.assertIsNone(ob.read_genui_task_card(self.home, KEY))
        self.save({"key": KEY, "type": "task_card", "rev": 1, "props": {}})
        other = self.home / "other.json"
        self.path.replace(other)
        try:
            self.path.symlink_to(other)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        self.assertIsNone(ob.read_genui_task_card(self.home, KEY))
        self.path.unlink()
        self.path.parent.rmdir()
        other_dir = self.home / "other-dir"
        other_dir.mkdir()
        other.replace(other_dir / self.path.name)
        self.path.parent.symlink_to(other_dir, target_is_directory=True)
        self.assertIsNone(ob.read_genui_task_card(self.home, KEY))

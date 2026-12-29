"""GenUI cards read the same stored revision as the Hermes Desktop plugin."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402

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

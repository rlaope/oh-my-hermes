"""Only live session workspace captures and inline Hermes frames can be rendered."""

import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

DESKTOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESKTOP / "adapter"))

from chat_media import Media

PNG = (DESKTOP / "src-tauri/icons/32x32.png").read_bytes()
SECOND = (DESKTOP / "src-tauri/icons/128x128.png").read_bytes()
URI = "data:image/png;base64," + base64.b64encode(PNG).decode("ascii")


class BrowserFrameTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        home = root / ".hermes"
        home.mkdir()
        tag = hashlib.sha256(os.path.normcase(str(home)).encode()).hexdigest()[:12]
        self.shared = root / ".config/browser-harness/tmp" / f"p-{tag}" / "shot.png"
        self.shared.parent.mkdir(parents=True)
        self.workspace = home / "cache/browser-use/workspace/live"
        self.workspace.mkdir(parents=True)
        self.path = self.workspace / "review-1.png"
        self.media = Media(home)
        self.call = {"name": "browser_exec", "args": {"session": "desk", "code": "print(capture_screenshot())"},
                     "session_id": "live", "tool_id": "call-a", "admission_id": "turn-a"}

    def start(self, **fields):
        # A filesystem may round timestamps down to the previous clock tick.
        with patch("time.time_ns", return_value=time.time_ns() - 2_000_000_000):
            self.media.event("live", "tool.start", {**self.call, **fields})

    def complete(self, path=None, **fields):
        shot = str(path or self.path)
        result = {"session": "desk", "exit_code": 0, "success": True, "output": shot + "\n",
                  "workspace": str(self.workspace), "screenshot_path": shot, **fields.pop("result", {})}
        return self.media.event("live", "tool.complete", {
            **self.call, "image_path": shot, "result": result, "is_error": False, "duration_s": 60, **fields,
        })

    def test_path_only_capture_is_frozen_at_completion_and_bound_to_its_session(self):
        self.start()
        self.path.write_bytes(PNG)
        payload = self.complete()
        image, = payload["images"]
        ref = image["ref"]
        self.assertNotIn(str(self.path), ref)
        self.assertNotIn(URI, json.dumps(payload))
        for sid, key in (("other", ref), ("live", str(self.path))):
            with self.assertRaises(ValueError):
                self.media.read(sid, key)
        with self.assertRaises(ValueError):
            self.media.read("live", self.path.name, cwd=str(self.workspace))
        self.start(tool_id="next")
        self.path.write_bytes(SECOND)
        new, = self.complete(tool_id="next")["images"]
        self.assertEqual(self.media.read("live", ref)["src"], URI)
        self.assertEqual(self.media.read("live", new["ref"])["size"], len(SECOND))
        self.assertFalse(self.complete(tool_id="next").get("images"))
        self.path.unlink()
        self.assertEqual(self.media.read("live", ref)["src"], URI)

    def test_an_unobserved_writer_can_replace_the_shared_screenshot_before_completion(self):
        self.start()
        self.shared.write_bytes(PNG)
        self.shared.write_bytes(SECOND)
        self.assertFalse(self.complete(path=self.shared).get("images"))
        for key in (str(self.shared), self.shared.name):
            with self.assertRaises(ValueError):
                self.media.read("live", key, cwd=str(self.shared.parent))
        self.start(tool_id="native")
        result = {"_multimodal": True, "meta": {"screenshot_path": str(self.shared), "native_vision": True},
                  "content": [{"type": "image_url", "image_url": {"url": URI}}]}
        image, = self.complete(path=self.shared, result=result, tool_id="native")["images"]
        self.assertEqual(self.media.read("live", image["ref"])["src"], URI)

    def test_history_replay_and_unmatched_completions_cannot_reopen_the_workspace_file(self):
        self.path.write_bytes(PNG)
        payload = self.complete()
        self.assertFalse(payload.get("images"))
        images, _ = self.media.project("live", {**payload, "role": "tool"}, payload["result"])
        self.assertFalse(images)
        self.start(replay=True)
        self.path.write_bytes(PNG)
        self.assertFalse(self.complete().get("images"))
        self.media.event("live", "message.complete", {})
        for fields in ({"replayed": True}, {"tool_id": "different"}, {"admission_id": "different"},
                       {"is_error": True}, {"status": "cancelled"}, {"result": {"success": False}},
                       {"image_path": str(self.path.with_name("other.png"))}, {"result": {"session": "other"}},
                       {"result": {"workspace": str(self.workspace.parent / "other")}}):
            with self.subTest(fields=fields):
                self.start()
                self.path.write_bytes(PNG)
                self.assertFalse(self.complete(**fields).get("images"))
                self.media.event("live", "message.complete", {})

    def test_late_completion_cannot_freeze_a_newer_capture_from_the_same_session(self):
        for duration in (0.1, 0, None, "2", float("nan"), float("inf")):
            with self.subTest(duration=duration):
                self.start()
                self.path.write_bytes(SECOND)
                self.assertFalse(self.complete(duration_s=duration).get("images"))

    def test_stale_file_and_ambiguous_simultaneous_writers_are_rejected(self):
        self.path.write_bytes(PNG)
        os.utime(self.path, (1_000_000_000, 1_000_000_000))
        self.start()
        self.assertFalse(self.complete().get("images"))
        self.start()
        self.start(tool_id="call-b")
        self.path.write_bytes(SECOND)
        self.assertFalse(self.complete().get("images"))
        self.assertFalse(self.complete(tool_id="call-b").get("images"))
        self.media.event("live", "message.complete", {})
        self.start(tool_id="fresh", admission_id="next")
        self.path.write_bytes(PNG)
        self.assertTrue(self.complete(tool_id="fresh", admission_id="next").get("images"))

    def test_only_direct_files_in_the_active_workspace_are_eligible(self):
        for path in (self.workspace.parent / "other/shot.png", self.workspace / "nested/shot.png"):
            self.start()
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(PNG)
            self.assertFalse(self.complete(path=path, result={"workspace": str(path.parent)}).get("images"))
        self.start()
        another = self.workspace / "chart.png"
        another.write_bytes(SECOND)
        image, = self.complete(path=another)["images"]
        self.assertEqual(self.media.read("live", image["ref"])["size"], len(SECOND))

    def test_linked_or_changing_files_are_rejected(self):
        target = self.path.with_name("target.png")
        for link in (os.symlink, os.link):
            with self.subTest(link=link):
                self.start()
                target.write_bytes(PNG)
                link(target, self.path)
                try:
                    self.assertFalse(self.complete().get("images"))
                finally:
                    self.path.unlink()

        self.start()
        self.path.write_bytes(PNG)
        fstat = os.fstat

        def overwrite_after_stat(fd):
            stamp = fstat(fd)
            self.path.write_bytes(SECOND)
            return stamp

        with patch("os.fstat", side_effect=overwrite_after_stat):
            self.assertFalse(self.complete().get("images"))
